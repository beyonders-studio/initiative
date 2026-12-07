"""
Integration tests for guild endpoints.

Tests the guild API endpoints at /api/v1/communities including:
- Listing guilds
- Creating guilds
- Updating guilds
- Deleting guilds
- Reordering guilds
- Creating and managing invites
- Accepting invites
- Leaving a guild
"""

from datetime import UTC

import pytest
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.messages import InitiativeMessages
from app.models.platform.guild import (
    CommunityRole,
    Guild,
    GuildInvite,
    GuildMembership,
)
from app.models.platform.notification import Notification, NotificationType
from app.models.platform.user import User, UserRole, UserStatus
from app.models.platform.user_passkey import UserPasskey
from app.models.tenant.initiative import (
    Initiative,
    InitiativeMember,
    InitiativeRoleModel,
)
from app.models.tenant.invite_grant import InviteGrant
from app.services.platform import rules
from app.testing import drain_notices, emitted
from app.testing.factories import (
    create_access_grant,
    create_federated_identity,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_user,
    get_auth_headers,
    get_auth_token,
    guild_administration,
)
from app.testing.schema_harness import route_session_to_guild


def _where(row) -> tuple:
    """The four columns every audit record is read by."""
    return (
        row["actor_user_id"],
        row["target_user_id"],
        row["guild_id"],
        row["target"],
    )


def _of_type(written: list[dict], event_type: AuditEventType) -> list[dict]:
    return [row for row in written if row["event_type"] == event_type.value]


async def _just_signed_in(session: AsyncSession, user: User) -> dict[str, str]:
    """Headers naming a session row opened a moment ago — what an account with
    no password to re-check answers a confirmation with."""
    from app.services.auth import sessions as session_service

    issued = await session_service.create_session(
        session, user_id=user.id, amr=["webauthn"], satisfied_providers=[]
    )
    await session.commit()
    return {
        "Authorization": "Bearer "
        + get_auth_token(user, session_id=issued.session.id, amr=["webauthn"])
    }


#: The administration half of ``CommunityRead`` — caps, plan label, retention
#: window, lifecycle status, sign-in entitlement. Each backs an admin-only
#: surface, so a plain member's entry carries ``None`` for all of them.
ADMIN_ONLY_GUILD_FIELDS = (
    "retention_days",
    "max_storage_bytes",
    "max_users",
    "tier_name",
    "status",
    "auth_options",
)


async def test_the_guild_list_is_the_callers_memberships_with_their_roles(
    client: AsyncClient, session: AsyncSession, acting_user
) -> None:
    """Every guild the caller belongs to, each carrying the role they hold
    there — and nothing they do not belong to, whether it is somebody else's or
    nobody's; an account in none gets an empty list. Which guild is open is the
    client's business, so no entry says. Every member gets the guild's
    identity, their own membership and the roster size; only guild admins get
    the administration fields."""
    nobody = await acting_user("member")
    empty = await client.get("/api/v1/communities/", headers=nobody.headers)
    assert empty.status_code == 200
    assert empty.json() == []

    admin_guild = await create_guild(session, name="Admin Guild")
    a = await acting_user(guild_role=CommunityRole.admin, guild=admin_guild)
    member = await acting_user(guild_role=CommunityRole.member, guild=admin_guild)
    member_guild = await create_guild(session, name="Member Guild")
    await create_guild_membership(
        session, user=a.user, guild=member_guild, role=CommunityRole.member
    )
    await create_guild(session, name="Nobody's Guild")
    elsewhere = await create_guild(session, name="Somebody Else's Guild")
    await acting_user(guild_role=CommunityRole.admin, guild=elsewhere)
    await guild_administration(
        session,
        admin_guild,
        max_storage_bytes=5_000_000,
        max_users=25,
        tier_name="Bespoke Plan",
        # Both switches, so every administration field has a value to show.
        auth_options=["restrictions", "providers"],
    )

    response = await client.get("/api/v1/communities/", headers=a.headers)

    assert response.status_code == 200
    data = response.json()
    assert {entry["name"]: entry["role"] for entry in data} == {
        "Admin Guild": "admin",
        "Member Guild": "member",
    }
    assert all("is_active" not in entry for entry in data)

    async def entry(headers: dict[str, str]) -> dict:
        resp = await client.get("/api/v1/communities/", headers=headers)
        assert resp.status_code == 200, resp.text
        return next(g for g in resp.json() if g["id"] == admin_guild.id)

    member_row = await entry(member.headers)
    for field in ADMIN_ONLY_GUILD_FIELDS:
        assert member_row[field] is None, f"{field} must not reach a plain member"
    # What a member does get: the guild itself, their membership, the roster
    # size, and whether content is frozen.
    assert member_row["name"] == "Admin Guild"
    assert member_row["role"] == "member"
    assert member_row["member_count"] == 2
    assert member_row["content_read_only"] is False

    admin_row = await entry(a.headers)
    for field in ADMIN_ONLY_GUILD_FIELDS:
        assert admin_row[field] is not None, f"{field} must reach the guild admin"
    assert admin_row["max_storage_bytes"] == 5_000_000
    assert admin_row["max_users"] == 25
    assert admin_row["tier_name"] == "Bespoke Plan"
    assert admin_row["retention_days"] == 90
    assert admin_row["auth_options"] == ["providers", "restrictions"]


async def test_an_invite_is_minted_read_and_redeemed_into_the_member_tier_guild(
    client: AsyncClient, session: AsyncSession, acting_user, capfd
):
    """Minting is recorded with the invite's terms, never its code. Anybody may
    read a code's status, and one nobody minted reads as invalid. Redeeming it
    hands back the guild the caller has just joined, in the same member-tier
    payload the list serves, and is recorded. An invite with no use limit takes
    any number of people."""
    from app.services.platform import guilds as guilds_service

    guild = await create_guild(session, name="Test Guild")
    admin = await acting_user(guild_role=CommunityRole.admin, guild=guild)
    await guild_administration(session, guild, max_users=25, tier_name="Bespoke Plan")

    capfd.readouterr()
    invite = await client.post(
        f"/api/v1/communities/{guild.id}/invites",
        headers=admin.headers,
        json={"max_uses": 3},
    )
    assert invite.status_code == 201, invite.text
    invite_id = invite.json()["id"]
    code = invite.json()["code"]
    (minted,) = emitted(capfd, AuditEventType.GUILD_INVITE_CREATED)
    assert _where(minted) == (
        admin.user.id,
        None,
        guild.id,
        {"type": "guild_invite", "id": invite_id},
    )
    assert minted["detail"]["max_uses"] == 3
    assert minted["detail"]["addressed"] is False
    assert "code" not in minted["detail"]

    status = await client.get(f"/api/v1/communities/invite/{code}")
    assert status.status_code == 200
    assert {
        key: status.json()[key]
        for key in (
            "code",
            "community_id",
            "community_name",
            "is_valid",
            "max_uses",
            "uses",
        )
    } == {
        "code": code,
        "community_id": guild.id,
        "community_name": "Test Guild",
        "is_valid": True,
        "max_uses": 3,
        "uses": 0,
    }
    unknown = await client.get("/api/v1/communities/invite/invalidcode123")
    assert unknown.status_code == 200
    assert unknown.json()["is_valid"] is False
    assert unknown.json()["reason"] is not None

    joiner = await acting_user("member")
    resp = await client.post(
        "/api/v1/communities/invite/accept",
        headers=joiner.headers,
        json={"code": code},
    )

    assert resp.status_code == 200, resp.text
    (added,) = emitted(capfd, AuditEventType.GUILD_MEMBER_ADDED)
    assert _where(added) == (
        joiner.user.id,
        joiner.user.id,
        guild.id,
        {"type": "guild", "id": guild.id},
    )
    assert added["detail"] == {
        "role": "member",
        "via": "invite",
        "invite_id": invite_id,
    }
    body = resp.json()
    assert body["id"] == guild.id
    assert body["name"] == "Test Guild"
    assert body["role"] == "member"
    for field in ADMIN_ONLY_GUILD_FIELDS:
        assert body[field] is None, f"{field} must not reach a plain member"
    status = await client.get(f"/api/v1/communities/invite/{code}")
    assert status.json()["uses"] == 1

    _, unlimited = await guilds_service.create_guild_invite(
        session, guild_id=guild.id, created_by=admin.user.id, max_uses=None
    )
    await session.commit()
    for _ in range(2):
        joiner = await acting_user("member")
        resp = await client.post(
            "/api/v1/communities/invite/accept",
            headers=joiner.headers,
            json={"code": unlimited},
        )
        assert resp.status_code == 200, resp.text


async def test_creating_a_guild_seats_its_creator_and_leaves_it_empty(
    client: AsyncClient, session: AsyncSession, acting_user, capfd
):
    """Whoever makes a community holds its seat, and both are recorded; naming
    yourself as its owner is the same ordinary path. An icon is a picture
    rather than a field, so a new guild has none until
    ``PUT /communities/{id}/icon``. A new guild holds no initiative at all:
    naming a body of work is the owner's first decision, and the guild home
    offers them the empty state. A blank name is refused."""
    a = await acting_user("member")
    blank = await client.post(
        "/api/v1/communities/",
        headers=a.headers,
        json={"name": "   ", "description": "No name"},
    )
    assert blank.status_code == 422
    capfd.readouterr()

    response = await client.post(
        "/api/v1/communities/",
        headers=a.headers,
        json={"name": "New Guild", "description": "A test guild"},
    )

    assert response.status_code == 201, response.text
    data = response.json()
    assert data["name"] == "New Guild"
    assert data["description"] == "A test guild"
    assert data["role"] == "superadmin"
    assert data["icon_url"] is None

    written = emitted(capfd)
    where = (a.user.id, a.user.id, data["id"], {"type": "guild", "id": data["id"]})
    (created,) = _of_type(written, AuditEventType.GUILD_CREATED)
    assert _where(created) == where
    assert created["detail"] == {"owner_is_actor": True}
    (added,) = _of_type(written, AuditEventType.GUILD_MEMBER_ADDED)
    assert _where(added) == where
    assert added["detail"] == {"role": "superadmin", "via": "created"}

    await route_session_to_guild(session, data["id"])
    assert (await session.exec(select(Initiative))).all() == []
    assert (await session.exec(select(InitiativeMember))).all() == []

    mine = await client.post(
        "/api/v1/communities/",
        headers=a.headers,
        json={"name": "Mine", "owner_user_id": a.user.id},
    )
    assert mine.status_code == 201, mine.text
    assert mine.json()["role"] == "superadmin"


# --- how many communities one account makes ---------------------------------


@pytest.fixture
def billed(monkeypatch):
    """A deployment with a billing service behind it."""
    from app.core import config as config_module

    monkeypatch.setattr(config_module.settings, "BILLING_PUBLIC_KEY_PEM", "a-key")
    monkeypatch.setattr(
        config_module.settings, "BILLING_STATEMENT_PUBLIC_KEY_PEM", "a-statement-key"
    )


async def test_an_account_creates_only_its_daily_allowance_of_guilds(
    client: AsyncClient, session: AsyncSession, acting_user, billed
):
    """One account makes as many communities as it likes, on a billed
    deployment too; the only limit is the daily allowance. Past the allowance
    the request is refused before anything is made, and deleting a community
    does not give the allowance back; the staff who stand communities up for
    others are not counted."""
    from app.services.platform import guilds as guilds_service

    a = await acting_user("member")
    for name in ("My notebook", "One more"):
        created = await client.post(
            "/api/v1/communities/", headers=a.headers, json={"name": name}
        )
        assert created.status_code == 201, created.text

    await rules.put(session, "community_creation_daily_limit", 1)
    await session.commit()
    b = await acting_user("member")
    first = await client.post(
        "/api/v1/communities/", headers=b.headers, json={"name": "First"}
    )
    assert first.status_code == 201, first.text
    await guilds_service.soft_delete_guild(
        session, await session.get(Guild, first.json()["id"])
    )
    await session.commit()

    second = await client.post(
        "/api/v1/communities/", headers=b.headers, json={"name": "Second"}
    )
    assert second.status_code == 429
    assert second.json()["detail"] == "COMMUNITY_CREATION_LIMIT_REACHED"
    made = (await session.exec(select(Guild).where(Guild.name == "Second"))).all()
    assert made == []

    staff = await acting_user(UserRole.owner)
    for name in ("Staff one", "Staff two"):
        created = await client.post(
            "/api/v1/communities/", headers=staff.headers, json={"name": name}
        )
        assert created.status_code == 201, created.text


# --- creating a guild for another account ----------------------------------


async def test_creating_a_guild_for_another_account_seats_them_and_records_both(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """The named account holds the seat and the creator holds nothing in it,
    nor in its content, which has no initiative. Who did it and who it was for
    are both in the row, not only in a log line. Where billing sets plans, the
    owner — not the creator — is welcomed and invited to set one up; elsewhere
    nobody is. Naming another owner takes a capability and is refused rather
    than ignored, and an owner who does not exist or cannot sign in is refused:
    this never creates an account."""
    from unittest.mock import AsyncMock

    from app.core.config import settings as app_settings
    from app.models.platform.email_outbox import EmailOutboxItem
    from app.services import email as email_service

    monkeypatch.setattr(email_service, "email_configured", AsyncMock(return_value=True))
    staff = await acting_user(UserRole.owner)
    customer = await acting_user("member")

    not_yours = await client.post(
        "/api/v1/communities/",
        headers=customer.headers,
        json={"name": "Not yours", "owner_user_id": staff.user.id},
    )
    assert not_yours.status_code == 403
    assert not_yours.json()["detail"] == "COMMUNITY_OWNER_REQUIRES_CAPABILITY"
    assert (
        await session.exec(select(Guild).where(Guild.name == "Not yours"))
    ).all() == []

    deactivated = await create_user(session, status=UserStatus.deactivated)
    for owner_id in (999_999_999, deactivated.id):
        unusable = await client.post(
            "/api/v1/communities/",
            headers=staff.headers,
            json={"name": "Acme", "owner_user_id": owner_id},
        )
        assert unusable.status_code == 404, owner_id
        assert unusable.json()["detail"] == "COMMUNITY_OWNER_NOT_FOUND"

    for billing_url in (None, "https://billing.example.com"):
        monkeypatch.setattr(app_settings, "BILLING_URL", billing_url)

        response = await client.post(
            "/api/v1/communities/",
            headers=staff.headers,
            json={"name": "Acme", "owner_user_id": customer.user.id},
        )

        assert response.status_code == 201, response.text
        guild = await session.get(Guild, response.json()["id"])
        assert guild.created_by == staff.user.id
        memberships = (
            await session.exec(
                select(GuildMembership).where(GuildMembership.guild_id == guild.id)
            )
        ).all()
        assert [(m.user_id, m.role) for m in memberships] == [
            (customer.user.id, CommunityRole.superadmin)
        ]
        await route_session_to_guild(session, guild.id)
        assert (await session.exec(select(Initiative))).all() == []
        assert (await session.exec(select(InitiativeMember))).all() == []

        await drain_notices()
        welcomed = [
            n
            for n in (
                await session.exec(
                    select(Notification).where(
                        Notification.type == NotificationType.community_welcome
                    )
                )
            ).all()
            if n.data.get("community_id") == guild.id
        ]
        letters = (await session.exec(select(EmailOutboxItem))).all()
        if billing_url is None:
            assert welcomed == [] and letters == []
            continue
        (line,) = welcomed
        assert line.user_id == customer.user.id
        assert line.data == {
            "community": "Acme",
            "community_id": guild.id,
            "target_path": "/settings/usage",
        }
        (letter,) = letters
        assert (letter.user_id, letter.notification_id) == (customer.user.id, line.id)
        assert letter.subject == "Acme is ready"
        assert letter.link is not None
        assert letter.link.endswith(f"/c/{guild.id}/billing?page=upgrade")


async def test_an_admin_edits_the_profile_but_only_the_seat_deletes_the_community(
    client: AsyncClient, session: AsyncSession, acting_user, capfd
):
    """An admin edits the profile. The record names the fields that moved and,
    both holding free text, copies neither; a restatement records nothing.
    Deleting the community is the seat's, not an admin's.

    The seat confirms with its password and the phrase, both right — a linked
    identity does not change that for an account holding a password. A refusal
    is 400 rather than 401, which is the status the SPA reads as a session
    ending, and records nothing. An account that signs in another way holds no
    password to ask for, so the phrase and a sign-in from a moment ago are the
    whole confirmation."""
    guild = await create_guild(session, name="Old Name", description="Old description")
    admin = await acting_user(guild_role=CommunityRole.admin, guild=guild)
    capfd.readouterr()

    response = await client.patch(
        f"/api/v1/communities/{guild.id}",
        headers=admin.headers,
        json={"name": "New Name", "description": "New description"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["name"] == "New Name"
    assert data["description"] == "New description"
    (row,) = emitted(capfd, AuditEventType.GUILD_SETTINGS_CHANGED)
    assert _where(row) == (
        admin.user.id,
        None,
        guild.id,
        {"type": "guild", "id": guild.id},
    )
    assert row["detail"] == {
        "area": "profile",
        "changed": ["description", "name"],
        "values": {},
    }
    unchanged = await client.patch(
        f"/api/v1/communities/{guild.id}",
        headers=admin.headers,
        json={"name": "New Name"},
    )
    assert unchanged.status_code == 200, unchanged.text
    assert emitted(capfd, AuditEventType.GUILD_SETTINGS_CHANGED) == []

    not_the_seat = await client.request(
        "DELETE",
        f"/api/v1/communities/{guild.id}",
        headers=admin.headers,
        json={"password": "testpassword123", "confirmation_text": "DELETE NEW NAME"},
    )
    assert not_the_seat.status_code == 403, not_the_seat.text

    doomed = await create_guild(session, name="To Delete")
    seat = await acting_user(guild_role=CommunityRole.superadmin, guild=doomed)
    await create_federated_identity(session, seat.user, subject="linked-admin-1")
    url = f"/api/v1/communities/{doomed.id}"
    capfd.readouterr()
    for password, confirmation, detail in (
        ("wrongpassword", "DELETE COMMUNITY TO DELETE", "COMMUNITY_INVALID_PASSWORD"),
        ("testpassword123", "To Delete", "COMMUNITY_CONFIRMATION_MISMATCH"),
    ):
        refused = await client.request(
            "DELETE",
            url,
            headers=seat.headers,
            json={"password": password, "confirmation_text": confirmation},
        )
        assert refused.status_code == 400, refused.text
        assert refused.json()["detail"] == detail
    assert emitted(capfd, AuditEventType.GUILD_DELETED) == []

    deleted = await client.request(
        "DELETE",
        url,
        headers=seat.headers,
        json={
            "password": "testpassword123",
            "confirmation_text": "DELETE COMMUNITY TO DELETE",
        },
    )
    assert deleted.status_code == 204, deleted.text
    (row,) = emitted(capfd, AuditEventType.GUILD_DELETED)
    assert _where(row) == (
        seat.user.id,
        None,
        doomed.id,
        {"type": "guild", "id": doomed.id},
    )
    # One member, so the roster is the person deleting it and goes with it.
    assert row["detail"] == {"via": "admin", "roster_cleared": True}

    for credential in ("federated identity", "passkey"):
        guild = await create_guild(session, name="To Delete")
        holder = await acting_user(
            guild_role=CommunityRole.superadmin, guild=guild, hashed_password=None
        )
        if credential == "federated identity":
            await create_federated_identity(session, holder.user, subject="sso-123")
        else:
            session.add(
                UserPasskey(
                    user_id=holder.user.id,
                    credential_id=b"delete-guild-key",
                    public_key=b"public-key-bytes",
                    rp_id="localhost",
                    sign_count=0,
                    transports=["internal"],
                    name="Laptop",
                )
            )
            await session.commit()

        response = await client.request(
            "DELETE",
            f"/api/v1/communities/{guild.id}",
            headers=await _just_signed_in(session, holder.user),
            json={"confirmation_text": "DELETE COMMUNITY TO DELETE"},
        )

        assert response.status_code == 204, (credential, response.text)


async def test_every_platform_tier_reorders_its_own_guilds(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """EVERY platform tier can reorder their own guilds in personal mode.

    The request runs as ``platform_<role>`` with no guild context, and the write
    is an ordinary UPDATE of the caller's own ``position`` values —
    ``guild_memberships_update`` matches on ``user_id`` (migration 0266), so no
    role relies on a standing all-guild bypass. Run across the whole ladder so
    a member (lowest) and an owner (highest) are both proven to work the same
    way, and through ``client`` rather than the superuser session so the policy
    is the thing being exercised.
    """
    for role in ("member", "support", "moderator", "operator", "owner"):
        a = await acting_user(role, guild_role=CommunityRole.member)
        guild2 = await create_guild(session, name="Guild 2")
        guild3 = await create_guild(session, name="Guild 3")
        for guild in (guild2, guild3):
            await create_guild_membership(session, user=a.user, guild=guild)

        wanted = [guild3.id, a.guild.id, guild2.id]
        response = await client.put(
            "/api/v1/communities/order",
            headers=a.headers,
            json={"community_ids": wanted},
        )

        assert response.status_code == 204, role
        listing = await client.get("/api/v1/communities/", headers=a.headers)
        assert [g["id"] for g in listing.json()] == wanted, role


async def test_a_member_names_themselves_and_an_admin_names_a_member(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The member's own row, on the routed session: set, read back on the
    community, and cleared by a blank, while another community keeps no name.
    An admin names a member on the roster, and nobody outside it."""
    admin = await acting_user(guild_role=CommunityRole.admin)
    a = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    other = await create_guild(session, name="Elsewhere")
    await create_guild_membership(session, user=a.user, guild=other)
    route = f"/api/v1/communities/{a.guild.id}/membership/display-name"

    async def names() -> dict[int, str | None]:
        listing = await client.get("/api/v1/communities/", headers=a.headers)
        return {g["id"]: g["display_name"] for g in listing.json()}

    named = await client.put(route, headers=a.headers, json={"display_name": " Ana "})
    assert named.status_code == 204, named.text
    assert await names() == {a.guild.id: "Ana", other.id: None}

    cleared = await client.put(route, headers=a.headers, json={"display_name": "  "})
    assert cleared.status_code == 204, cleared.text
    assert await names() == {a.guild.id: None, other.id: None}

    by_admin = await client.put(
        f"/api/v1/communities/{admin.guild.id}/members/{a.user.id}/display-name",
        headers=admin.headers,
        json={"display_name": "Bo"},
    )
    assert by_admin.status_code == 204, by_admin.text
    roster = await client.get(
        f"/api/v1/c/{admin.guild.id}/users/", headers=admin.headers
    )
    rows = {row["id"]: row for row in roster.json()["items"]}
    assert rows[a.user.id]["display_name"] == "Bo"

    stranger = await create_user(session)
    missing = await client.put(
        f"/api/v1/communities/{admin.guild.id}/members/{stranger.id}/display-name",
        headers=admin.headers,
        json={"display_name": "Nobody"},
    )
    assert missing.status_code == 404, missing.text


async def test_an_admin_mints_an_invite_while_a_seat_is_free(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """An admin mints an invite with a use count, an address and an expiry it
    chooses. A guild whose membership has reached ``max_users`` mints no new
    invite; a free seat leaves minting untouched, and a ``NULL`` cap is
    unlimited however many members the guild already has."""
    for max_users, extra_members, expected_status in (
        (1, 0, 403),
        (2, 0, 201),
        (None, 3, 201),
    ):
        case = (max_users, extra_members)
        guild = await create_guild(session, max_users=max_users)
        admin = await acting_user(guild_role=CommunityRole.admin, guild=guild)
        for _ in range(extra_members):
            await acting_user(guild_role=CommunityRole.member, guild=guild)

        response = await client.post(
            f"/api/v1/communities/{guild.id}/invites",
            headers=admin.headers,
            json={
                "max_uses": 5,
                "invitee_email": "invitee@example.com",
                "expires_at": "2025-12-31T23:59:59Z",
            },
        )

        assert response.status_code == expected_status, (case, response.text)
        if expected_status == 403:
            assert response.json()["detail"] == "COMMUNITY_USER_LIMIT_REACHED"
            continue
        data = response.json()
        assert data["community_id"] == guild.id, case
        assert data["max_uses"] == 5, case
        assert data["uses"] == 0, case
        assert len(data["code"]) == 22, case
        assert "2025-12-31" in data["expires_at"], case
        # Read back masked: whoever typed the address already has it, and a
        # guild's other admins never did. Redemption still matches the whole
        # address, from the ciphertext. The domain is elided too — a bare domain
        # narrows an address to one organisation.
        assert data["invitee_email"] == "i***e@e***m", case
        # Only a hash of the code is kept.
        row = await session.get(GuildInvite, data["id"])
        assert data["code"] not in row.code_hash, case


async def test_an_admin_lists_and_revokes_the_guilds_invites(
    client: AsyncClient, session: AsyncSession, acting_user, capfd
):
    """The two halves of running a guild's invites: see them all, drop one.
    Dropping one is recorded; dropping one that is not there records nothing."""
    from app.services.platform import guilds as guild_service

    admin = await acting_user(guild_role=CommunityRole.admin)
    invites = [
        (
            await guild_service.create_guild_invite(
                session,
                guild_id=admin.guild.id,
                created_by=admin.user.id,
                max_uses=max_uses,
            )
        )[0]
        for max_uses in (1, 2)
    ]
    await session.commit()
    url = f"/api/v1/communities/{admin.guild.id}/invites"

    listed = await client.get(url, headers=admin.headers)
    assert listed.status_code == 200
    assert {row["id"] for row in listed.json()} == {i.id for i in invites}

    capfd.readouterr()
    revoked = await client.delete(f"{url}/{invites[0].id}", headers=admin.headers)
    assert revoked.status_code == 204
    assert [
        _where(row) for row in emitted(capfd, AuditEventType.GUILD_INVITE_REVOKED)
    ] == [
        (
            admin.user.id,
            None,
            admin.guild.id,
            {"type": "guild_invite", "id": invites[0].id},
        )
    ]
    again = await client.delete(f"{url}/{invites[0].id}", headers=admin.headers)
    assert again.status_code == 204
    assert emitted(capfd, AuditEventType.GUILD_INVITE_REVOKED) == []

    remaining = await client.get(url, headers=admin.headers)
    assert [row["id"] for row in remaining.json()] == [invites[1].id]


async def test_a_member_invite_joins_the_initiatives_it_names_with_their_roles(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A role is one of the initiative's own, and only on a whole initiative.
    The invite's initiatives are joined before the auto-join ones, so an
    auto-join initiative it names takes its role; one named without a role
    joins at the member role."""
    from app.services.tenant import initiatives as initiatives_service

    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    plain = await create_initiative(session, admin.guild, admin.user)
    other = await create_initiative(session, admin.guild, admin.user)
    guild_id, auto_id, plain_id = admin.guild.id, admin.initiative.id, plain.id
    await route_session_to_guild(session, guild_id)
    admin.initiative.join_policy, admin.initiative.auto_join = "open", True
    session.add(admin.initiative)
    lead_id, stranger_id = [
        (
            await initiatives_service.get_role_by_name(
                session, initiative_id=initiative_id, role_name="project_manager"
            )
        ).id
        for initiative_id in (auto_id, other.id)
    ]
    await session.commit()
    url = f"/api/v1/communities/{guild_id}/invites"

    def invite(*grants: dict) -> dict:
        return {"grants": list(grants)}

    elsewhere = await client.post(
        url,
        headers=admin.headers,
        json=invite({"initiative_id": auto_id, "role_id": stranger_id}),
    )
    assert elsewhere.status_code == 404, elsewhere.text
    assert elsewhere.json()["detail"] == InitiativeMessages.ROLE_NOT_FOUND
    item = await client.post(
        url,
        headers=admin.headers,
        json=invite(
            {
                "initiative_id": auto_id,
                "resource_type": "project",
                "resource_id": 1,
                "level": "read",
            }
        ),
    )
    assert item.status_code == 422, item.text

    made = await client.post(
        url,
        headers=admin.headers,
        json=invite(
            {"initiative_id": auto_id, "role_id": lead_id}, {"initiative_id": plain_id}
        ),
    )
    assert made.status_code == 201, made.text
    listed = await client.get(url, headers=admin.headers)
    assert [
        (grant["initiative_id"], grant["role_id"])
        for grant in listed.json()[0]["grants"]
    ] == [(auto_id, lead_id), (plain_id, None)]

    joiner = await acting_user()
    joined = await client.post(
        "/api/v1/communities/invite/accept",
        json={"code": made.json()["code"]},
        headers=joiner.headers,
    )
    assert joined.status_code == 200, joined.text
    await route_session_to_guild(session, guild_id)
    held = await session.exec(
        select(InitiativeMember.initiative_id, InitiativeRoleModel.name)
        .join(InitiativeRoleModel, InitiativeRoleModel.id == InitiativeMember.role_id)
        .where(InitiativeMember.user_id == joiner.user.id)
    )
    assert sorted(held.all()) == sorted(
        [(auto_id, "project_manager"), (plain_id, "member")]
    )


async def test_a_manager_who_makes_invites_names_only_their_own_initiatives(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Somebody who may make invites names an initiative they manage, at any
    of its roles but one with Full access; withdrawing an invite takes all it
    gives, whoever withdraws it."""
    from app.services.tenant import initiatives as initiatives_service

    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    other = await create_initiative(session, admin.guild, admin.user)
    lead = await acting_user(
        guild_role=CommunityRole.member, guild=admin.guild, initiative=admin.initiative
    )
    bystander = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    guild_id, own_id, other_id = admin.guild.id, admin.initiative.id, other.id
    await route_session_to_guild(session, guild_id)
    full_id = (
        await initiatives_service.get_moderator_role(session, initiative_id=own_id)
    ).id
    await session.commit()
    doors = await client.post(
        admin.g("/custom-roles/"),
        headers=admin.headers,
        json={"name": "Doors", "base_rung": "member", "surfaces": ["invites"]},
    )
    assert doors.status_code == 201, doors.text
    for person in (lead, bystander):
        given = await client.put(
            admin.g(f"/custom-roles/holders/{person.user.id}"),
            headers=admin.headers,
            json={"role_id": doors.json()["id"]},
        )
        assert given.status_code == 204, given.text
    url = f"/api/v1/communities/{guild_id}/invites"

    async def naming(actor, *grants: dict):
        return await client.post(
            url, headers=actor.headers, json={"grants": list(grants)}
        )

    own = await naming(lead, {"initiative_id": own_id})
    assert own.status_code == 201, own.text
    for actor, grant, code in (
        (lead, {"initiative_id": other_id}, InitiativeMessages.MANAGER_REQUIRED),
        (
            lead,
            {"initiative_id": own_id, "role_id": full_id},
            InitiativeMessages.OVERRIDE_REQUIRES_GUILD_ADMIN,
        ),
        (bystander, {"initiative_id": own_id}, InitiativeMessages.MANAGER_REQUIRED),
    ):
        refused = await naming(actor, grant)
        assert (refused.status_code, refused.json()["detail"]) == (403, code)

    both = await naming(admin, {"initiative_id": own_id}, {"initiative_id": other_id})
    assert both.status_code == 201, both.text
    withdrawn = await client.delete(f"{url}/{both.json()['id']}", headers=lead.headers)
    assert withdrawn.status_code == 204
    await route_session_to_guild(session, guild_id)
    left = await session.exec(
        select(InviteGrant).where(InviteGrant.invite_id == both.json()["id"])
    )
    assert left.all() == []


async def test_an_invite_that_cannot_be_redeemed_is_refused(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A code nobody minted, one past its date and one used up are each 400,
    naming which it was. One into a guild whose last seat was taken after it
    was minted is refused as the guild being full."""
    from datetime import datetime, timedelta

    from app.services.platform import guilds as guild_service

    invitee = await acting_user("member")
    admin = await acting_user(guild_role=CommunityRole.admin)
    _expired, expired_code = await guild_service.create_guild_invite(
        session,
        guild_id=admin.guild.id,
        created_by=admin.user.id,
        max_uses=1,
        expires_at=datetime.now(UTC) - timedelta(days=1),
    )
    used, used_code = await guild_service.create_guild_invite(
        session, guild_id=admin.guild.id, created_by=admin.user.id, max_uses=1
    )
    used.uses = 1
    await session.commit()

    for code, detail in (
        ("invalidcode123", "INVITE_NOT_FOUND"),
        (expired_code, "INVITE_EXPIRED_OR_USED"),
        (used_code, "INVITE_EXPIRED_OR_USED"),
    ):
        response = await client.post(
            "/api/v1/communities/invite/accept",
            headers=invitee.headers,
            json={"code": code},
        )
        assert response.status_code == 400, detail
        assert response.json()["detail"] == detail

    # Minted while the seat is still free, redeemed after it is taken — minting
    # itself is capacity-gated, so the order here is the scenario.
    full = await create_guild(session, name="Full Guild", max_users=1)
    creator = await create_user(session)
    _invite, full_code = await guild_service.create_guild_invite(
        session, guild_id=full.id, created_by=creator.id, max_uses=5
    )
    await acting_user(guild_role=CommunityRole.member, guild=full)
    await session.commit()

    response = await client.post(
        "/api/v1/communities/invite/accept",
        headers=invitee.headers,
        json={"code": full_code},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "COMMUNITY_USER_LIMIT_REACHED"


async def test_an_addressed_invite_admits_only_the_account_holding_the_address(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """An invite sent to an address is for whoever holds it, by any of their
    proven addresses and in any case; a claim in progress holds nothing. An
    unaddressed invite is a shareable link, and a billing grant the redeemer
    holds in the guild does not hold them back."""
    from app.services.auth import addresses
    from app.services.platform import guilds as guild_service

    admin = await acting_user(guild_role=CommunityRole.admin)
    for invitee_email, account_email, added, expected_detail in (
        # A verified second address.
        (
            "at-work@example.com",
            "personal@example.com",
            ("at-work@example.com", True),
            None,
        ),
        # An address still being claimed.
        (
            "unproven@example.com",
            "claimer@example.com",
            ("unproven@example.com", False),
            "INVITE_EMAIL_MISMATCH",
        ),
        # Another account.
        (
            "invitee@example.com",
            "someone-else@example.com",
            None,
            "INVITE_EMAIL_MISMATCH",
        ),
        # The address in another case.
        ("Invitee@Example.com", "invitee@example.com", None, None),
        # An unaddressed link.
        (None, "random@example.com", None, None),
    ):
        case = (invitee_email, account_email)
        account = await create_user(session, email=account_email)
        if added is not None:
            addresses.record_address(
                session,
                user_id=account.id,
                email=added[0],
                source=addresses.SOURCE_ADDED,
                verified=added[1],
                is_primary=False,
            )
        if invitee_email is None:
            await create_access_grant(
                session, user=account, guild=admin.guild, purpose="billing"
            )
        invite, code = await guild_service.create_guild_invite(
            session,
            guild_id=admin.guild.id,
            created_by=admin.user.id,
            invitee_email=invitee_email,
            max_uses=5,
        )
        await session.commit()

        response = await client.post(
            "/api/v1/communities/invite/accept",
            headers=get_auth_headers(account),
            json={"code": code},
        )

        await session.refresh(invite)
        membership = await session.get(GuildMembership, (admin.guild.id, account.id))
        if expected_detail is None:
            assert response.status_code == 200, (case, response.text)
            assert response.json()["role"] == "member", case
            assert invite.uses == 1, case
        else:
            assert response.status_code == 400, case
            assert response.json()["detail"] == expected_detail, case
            assert membership is None, case
            assert invite.uses == 0, case


# --- who each guild-router surface answers --------------------------------


#: Surfaces only a guild's own administrators reach. The body is the one a
#: well-formed request carries, so the status is the gate's answer rather than
#: the schema's.
ADMIN_ONLY_ROUTES = (
    ("PATCH", "/api/v1/communities/{guild}", {"name": "Renamed"}),
    (
        "DELETE",
        "/api/v1/communities/{guild}",
        {"password": "testpassword123", "confirmation_text": "DELETE COMMUNITY X"},
    ),
    ("POST", "/api/v1/communities/{guild}/invites", {"max_uses": 1}),
    ("GET", "/api/v1/communities/{guild}/invites", None),
    ("DELETE", "/api/v1/communities/{guild}/invites/{invite}", None),
    ("POST", "/api/v1/communities/{guild}/billing/handoff", None),
    (
        "PUT",
        "/api/v1/communities/{guild}/members/{admin}/display-name",
        {"display_name": "Renamed"},
    ),
)

#: Surfaces any signed-in account may call, listed here for the one caller they
#: all turn away.
SIGNED_IN_ROUTES = (
    ("GET", "/api/v1/communities/", None),
    ("POST", "/api/v1/communities/", {"name": "Fresh"}),
    ("PUT", "/api/v1/communities/order", {"community_ids": []}),
    ("POST", "/api/v1/communities/invite/accept", {"code": "notarealcode000000"}),
    ("GET", "/api/v1/communities/{guild}/leave/eligibility", None),
    ("DELETE", "/api/v1/communities/{guild}/leave", None),
    (
        "PUT",
        "/api/v1/communities/{guild}/membership/display-name",
        {"display_name": "Me"},
    ),
)

#: Leaving is about a membership, so an account holding none in this guild is
#: told there is none rather than refused.
MEMBERSHIP_ROUTES = (
    ("GET", "/api/v1/communities/{guild}/leave/eligibility", None),
    ("DELETE", "/api/v1/communities/{guild}/leave", None),
)


async def test_each_guild_surface_answers_by_what_the_caller_holds(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """Every guild-router surface these tests reach, against every caller who
    is not the guild's administrator — a plain member of it, an admin of a
    different guild, and nobody at all: administration is refused, an unsigned
    request is unauthenticated, and leaving a guild you are not in is missing.
    ``BILLING_URL`` is configured so the billing surface is reached rather than
    answering "no portal here"."""
    from app.core.config import settings as app_settings
    from app.services.platform import guilds as guild_service

    monkeypatch.setattr(app_settings, "BILLING_URL", "https://billing.example.com")
    admin = await acting_user(guild_role=CommunityRole.admin)
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    stranger = await acting_user(guild_role=CommunityRole.admin)
    invite, _invite_code = await guild_service.create_guild_invite(
        session, guild_id=admin.guild.id, created_by=admin.user.id
    )
    await session.commit()
    callers = {
        "member": member.headers,
        "stranger": stranger.headers,
        "anonymous": None,
    }
    cases = [
        *(
            (method, path, body, caller, expected)
            for method, path, body in ADMIN_ONLY_ROUTES
            for caller, expected in (
                ("member", 403),
                ("stranger", 403),
                ("anonymous", 401),
            )
        ),
        *(
            (method, path, body, "anonymous", 401)
            for method, path, body in SIGNED_IN_ROUTES
        ),
        *(
            (method, path, body, "stranger", 404)
            for method, path, body in MEMBERSHIP_ROUTES
        ),
    ]

    offenders = []
    for method, path, body, caller, expected in cases:
        response = await client.request(
            method,
            path.format(guild=admin.guild.id, invite=invite.id, admin=admin.user.id),
            headers=callers[caller],
            json=body,
        )
        if response.status_code != expected:
            offenders.append(
                (method, path, caller, expected, response.status_code, response.text)
            )
    assert not offenders, offenders


# --- Billing-portal handoff endpoint --------------------------------------


async def test_the_billing_handoff_needs_a_portal_and_a_signing_key(
    client: AsyncClient, acting_user, monkeypatch, handoff_signing_key
):
    """Each half of the configuration is reported as its own answer. With
    both, the seat gets an EdDSA token with the billing-portal audience and
    role, naming the pair by reference only."""
    import jwt

    from app.core.config import settings as app_settings
    from app.core.security import BILLING_PORTAL_AUDIENCE

    seat = await acting_user(guild_role=CommunityRole.superadmin)
    url = f"/api/v1/communities/{seat.guild.id}/billing/handoff"

    monkeypatch.setattr(app_settings, "BILLING_URL", None)
    no_portal = await client.post(url, headers=seat.headers)
    assert no_portal.status_code == 404, no_portal.text
    assert no_portal.json()["detail"] == "BILLING_PORTAL_NOT_CONFIGURED"

    monkeypatch.setattr(app_settings, "BILLING_URL", "https://billing.example.com")
    response = await client.post(url, headers=seat.headers)
    assert response.status_code == 200
    body = response.json()
    assert body["expires_in_seconds"] > 0
    assert jwt.get_unverified_header(body["handoff_token"])["alg"] == "EdDSA"
    payload = jwt.decode(body["handoff_token"], options={"verify_signature": False})
    assert payload["aud"] == BILLING_PORTAL_AUDIENCE
    assert payload["iss"] == "initiative"
    assert payload["community_role"] == "admin"
    # The pair is named by reference and by nothing else, `sub` included.
    assert payload["sub"] == payload["user_ref"]
    assert payload["user_ref"].startswith("ubil_")
    assert payload["community_ref"].startswith("gbil_")
    assert "guild_id" not in payload

    monkeypatch.setattr(app_settings, "HANDOFF_SIGNING_PRIVATE_KEY_PEM", None)
    unsigned = await client.post(url, headers=seat.headers)
    assert unsigned.status_code == 503, unsigned.text
    assert unsigned.json()["detail"] == "BILLING_PORTAL_SIGNING_NOT_CONFIGURED"


# --- Leave guild: the seat a community keeps ------------------------------


async def test_a_departure_is_counted_against_the_communitys_last_seat(
    client: AsyncClient, acting_user, capfd
):
    """Holding a community's only superadmin seat is the one thing that stops a
    departure, and only while somebody is left behind. Being its last *admin*
    stops nobody — the seat is still there to appoint another. The eligibility
    read answers the same question ahead of time. A departure is recorded
    against the leaver, who is both actor and subject."""
    for leaver_role, other_roles, can_leave, expected_detail in (
        # An ordinary admin, the seat still held.
        (CommunityRole.admin, (CommunityRole.superadmin,), True, None),
        # The only seat, with somebody to strand.
        (
            CommunityRole.superadmin,
            (CommunityRole.member,),
            False,
            "CANNOT_VACATE_LAST_SUPERADMIN",
        ),
        # The only member there is.
        (CommunityRole.superadmin, (), True, None),
    ):
        case = (leaver_role, other_roles)
        leaver = await acting_user(guild_role=leaver_role)
        for role in other_roles:
            await acting_user(guild_role=role, guild=leaver.guild)

        eligibility = await client.get(
            f"/api/v1/communities/{leaver.guild.id}/leave/eligibility",
            headers=leaver.headers,
        )
        assert eligibility.status_code == 200, (case, eligibility.text)
        assert eligibility.json() == {
            "can_leave": can_leave,
            "is_last_superadmin": not can_leave,
        }, case

        capfd.readouterr()
        response = await client.delete(
            f"/api/v1/communities/{leaver.guild.id}/leave", headers=leaver.headers
        )
        assert response.status_code == (204 if can_leave else 400), (
            case,
            response.text,
        )
        removed = emitted(capfd, AuditEventType.GUILD_MEMBER_REMOVED)
        if expected_detail is not None:
            assert response.json()["detail"] == expected_detail
            assert removed == [], case
            continue
        guild_id = leaver.guild.id
        assert [(_where(row), row["detail"]) for row in removed] == [
            (
                (
                    leaver.user.id,
                    leaver.user.id,
                    guild_id,
                    {"type": "guild", "id": guild_id},
                ),
                {"role": leaver_role.value, "via": "left"},
            )
        ], case


async def test_a_second_seat_frees_the_first_and_leaving_locks_before_counting(
    client: AsyncClient, acting_user, monkeypatch
):
    """Two seats, so either may go; the one left behind then stays. A
    departure's guard asks how many seats a community has left, and that
    answer has to still be true when the departure is written, so the lock
    comes first — pinned as an order because that is what the invariant is."""
    from app.services.platform import guilds as guilds_service

    order: list[str] = []
    real_lock = guilds_service.lock_guild_seats
    real_seat = guilds_service.stranded_seats

    async def record(name, fn, *args, **kwargs):
        order.append(name)
        return await fn(*args, **kwargs)

    monkeypatch.setattr(
        guilds_service,
        "lock_guild_seats",
        lambda *a, **k: record("lock", real_lock, *a, **k),
    )
    monkeypatch.setattr(
        guilds_service,
        "stranded_seats",
        lambda *a, **k: record("last seat", real_seat, *a, **k),
    )
    first = await acting_user(guild_role=CommunityRole.superadmin)
    second = await acting_user(guild_role=CommunityRole.superadmin, guild=first.guild)
    await acting_user(guild_role=CommunityRole.member, guild=first.guild)

    left = await client.delete(
        f"/api/v1/communities/{first.guild.id}/leave", headers=second.headers
    )
    assert left.status_code == 204, left.text
    assert order == ["lock", "last seat"]

    refused = await client.delete(
        f"/api/v1/communities/{first.guild.id}/leave", headers=first.headers
    )
    assert refused.status_code == 400
    assert refused.json()["detail"] == "CANNOT_VACATE_LAST_SUPERADMIN"
