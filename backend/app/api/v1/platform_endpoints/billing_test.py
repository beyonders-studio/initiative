"""The billing boundary's envelope, and the sync and read verbs.

Pinned:

* the v2 envelope — a compact EdDSA JWS binding method, path and body hash,
  ``typ`` pinned, at most 60 seconds, used once — with a refusal test for
  every claim, the key bundle's rotation, and the self-host default (503);
* ``communities/sync``: a community takes billing's whole state at a version
  only when it's newer, and is answered with the version it holds; each item
  stands alone; a capability package replaces rather than merges; the
  deployment's custom roles are its own; the pushed storage cap is the one
  uploads are held to; a suspension is never lifted; a hold tells the seat
  once; the plug-ins' statuses are set whole, never their suspension; the
  community's credits land beside the plan, and stay when left out;
* ``communities/read``: status, usage, members, guests, name, the version
  held and each statement's version, and nothing for a community that isn't
  there.
"""

from __future__ import annotations

import time

import pytest
from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import config as config_module
from app.core.login_methods import LoginMethod
from app.models.platform.billing import BillingAccess, BillingJti
from app.models.platform.guild import CommunityRole, CommunityStatus, Guild
from app.models.platform.guild_administration import GuildAdministration
from app.models.platform.identity_ref import IdentityEntity
from app.models.platform.plugin_install import PluginInstall
from app.models.platform.user import User, UserStatus
from app.services.marketplace import plugin_entitlements
from app.services.platform import rules
from app.services.platform.identity_refs import billing_ref
from app.services.tenant.attachments import (
    StorageQuotaExceededError,
    enforce_storage_quota,
)
from app.testing import (
    billing_boundary,
    billing_guild_ref,
    community_plan,
    create_guest,
    create_guild,
    create_guild_membership,
    create_guild_plugin,
    create_upload,
    create_user,
    drain_notices,
    set_install_state,
)
from app.testing.schema_harness import route_session_to_guild
from app.testing.sockets import settle

LISTING = "PAYDAPP0000001"


@pytest.fixture(autouse=True)
def _configure_billing(monkeypatch):
    billing_boundary.configure(monkeypatch)


def _fields(**over) -> dict:
    return {
        "tier_name": "Gold",
        "max_storage_bytes": 10 * 1024**3,
        "max_users": 50,
        "max_guests": 5,
        "feature_keys": [],
        "status": "active",
        **over,
    }


async def _sync(client: AsyncClient, *items: tuple[int, int, dict]):
    """Sync (guild id, version, fields) items; the response."""
    return await billing_boundary.post(
        client,
        "communities/sync",
        {
            "communities": [
                {
                    "community_ref": await billing_guild_ref(guild_id),
                    "version": version,
                    "fields": fields,
                }
                for guild_id, version, fields in items
            ]
        },
    )


async def _administration(session: AsyncSession, guild_id: int) -> GuildAdministration:
    session.expire_all()
    return (
        await session.exec(
            select(GuildAdministration).where(GuildAdministration.guild_id == guild_id)
        )
    ).one()


# --- the envelope --------------------------------------------------------------


async def test_the_envelope_holds_every_claim_and_both_keys(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """Every claim is checked, a ``jti`` is used once, the batch is read only
    after verification, both keys verify while billing rotates, and an
    unreadable key answers 503, not 403."""
    unsigned = await client.post("/api/v1/billing/changes", json={})
    assert unsigned.status_code == 403
    assert unsigned.json()["code"] == "BILLING_MISSING_SIGNATURE"

    now = int(time.time())
    for claims, detail in (
        (
            {"private_pem": billing_boundary.OTHER_PRIVATE_PEM},
            "BILLING_BOUNDARY_INVALID",
        ),
        ({"typ": "JWT"}, "BILLING_BOUNDARY_WRONG_TYPE"),
        ({"aud": "initiative:billing"}, "BILLING_BOUNDARY_INVALID"),
        ({"iss": "initiative"}, "BILLING_BOUNDARY_INVALID"),
        ({"htp": "/api/v1/billing/communities/read"}, "BILLING_BOUNDARY_WRONG_REQUEST"),
        ({"htm": "GET"}, "BILLING_BOUNDARY_WRONG_REQUEST"),
        ({"bsh": "not-the-body"}, "BILLING_BOUNDARY_WRONG_BODY"),
        ({"exp": now + 3600}, "BILLING_BOUNDARY_LIFETIME"),
        ({"iat": now - 600, "exp": now - 540}, "BILLING_BOUNDARY_EXPIRED"),
        ({"jti": None}, "BILLING_BOUNDARY_INVALID"),
        ({"jti": "j" * 65}, "BILLING_BOUNDARY_INVALID"),
    ):
        response = await billing_boundary.post(client, "changes", {}, **claims)
        assert response.status_code == 403, (claims, response.text)
        assert response.json()["code"] == detail, claims

    first = await billing_boundary.post(client, "changes", {}, jti="once")
    again = await billing_boundary.post(client, "changes", {}, jti="once")
    assert first.status_code == 200, first.text
    assert again.status_code == 403
    assert again.json()["code"] == "BILLING_REPLAYED_TOKEN"
    assert (
        await session.exec(select(BillingJti.jti).where(BillingJti.jti == "once"))
    ).all() == ["once"]

    malformed = await billing_boundary.post(
        client, "communities/sync", {"communities": []}
    )
    assert malformed.status_code == 422
    assert malformed.json()["code"] == "BILLING_INVALID_PAYLOAD"

    monkeypatch.setattr(
        config_module.settings,
        "BILLING_PUBLIC_KEY_PEM",
        billing_boundary.PUBLIC_PEM + billing_boundary.OTHER_PUBLIC_PEM,
    )
    for pem in (billing_boundary.PRIVATE_PEM, billing_boundary.OTHER_PRIVATE_PEM):
        response = await billing_boundary.post(client, "changes", {}, private_pem=pem)
        assert response.status_code == 200, response.text

    monkeypatch.setattr(config_module.settings, "BILLING_PUBLIC_KEY_PEM", "garbage")
    response = await billing_boundary.post(client, "changes", {})
    assert response.status_code == 503
    assert response.json()["code"] == "BILLING_NOT_CONFIGURED"


# --- communities/sync and communities/read -------------------------------------


async def test_a_community_takes_billings_newer_state_whole_and_billing_reads_it(
    client: AsyncClient, session: AsyncSession, account_socket
):
    """A newer version lands and an older one changes nothing; the credits
    land beside the plan and stay when left out; a capability package replaces
    rather than merges, and a name this build can't enforce is ignored; each
    item in a batch stands alone. Billing reads back status, usage, members,
    guests, name, the version held and each statement's version, and nothing
    for a community that isn't there."""
    guild = await create_guild(session, name="Acme")
    guild_id = guild.id
    member = await create_user(session)
    member_id = member.id
    await create_guild_membership(session, user=member, guild=guild)
    await session.commit()
    ref = await billing_guild_ref(guild_id)
    tab = account_socket(member_id)

    first = await _sync(client, (guild_id, 5, _fields(tier_name="Gold")))
    assert first.status_code == 200, first.text
    assert first.json() == {"results": [{"community_ref": ref, "version": 5}]}
    await settle()
    # The plan is on the member's community list, so their open tab reads it again.
    assert [(frame["resource"], frame["action"]) for frame in tab.sent] == [
        ("account", "community")
    ]
    older = await _sync(client, (guild_id, 4, _fields(tier_name="Silver")))
    same = await _sync(client, (guild_id, 5, _fields(tier_name="Silver")))
    assert older.json() == same.json() == first.json()
    await settle()
    assert len(tab.sent) == 1

    administration = await _administration(session, guild_id)
    assert (administration.tier_name, administration.billing_version) == ("Gold", 5)
    plan = await community_plan(session, guild_id)
    assert (plan["max_users"], plan["max_guests"]) == (50, 5)

    newer = await _sync(
        client, (guild_id, 9, _fields(tier_name="Silver", max_users=None))
    )
    assert newer.json()["results"] == [{"community_ref": ref, "version": 9}]
    administration = await _administration(session, guild_id)
    assert administration.tier_name == "Silver"
    assert (await community_plan(session, guild_id))["max_users"] is None

    async def credits() -> tuple:
        administration = await _administration(session, guild_id)
        return (administration.credit_allowance, administration.extra_credits)

    totals = {"monthly_allowance": 120, "extra_credits": 7}
    await _sync(client, (guild_id, 10, _fields(credits=totals)))
    assert await credits() == (120, 7)
    # A sender that leaves them out leaves them as they are.
    await _sync(client, (guild_id, 11, _fields()))
    assert await credits() == (120, 7)
    unlimited = {"monthly_allowance": None, "extra_credits": 0}
    await _sync(client, (guild_id, 12, _fields(credits=unlimited)))
    assert await credits() == (None, 0)
    for bad in (
        {"monthly_allowance": -1, "extra_credits": 0},
        {"monthly_allowance": 1, "extra_credits": "2"},
        {"monthly_allowance": 1},
        {"monthly_allowance": 1, "extra_credits": 0, "other": 1},
    ):
        refused = await _sync(client, (guild_id, 13, _fields(credits=bad)))
        assert refused.json()["results"][0]["error"] == "BILLING_INVALID_PAYLOAD"
    assert await credits() == (None, 0)

    every = [
        "branding",
        "help_requests",
        "community_sign_in",
        "security_standards",
        "audit_export",
    ]
    await _sync(client, (guild_id, 13, _fields(feature_keys=every)))
    plan = await community_plan(session, guild_id)
    assert all(plan[key] is True for key in every)
    await _sync(
        client, (guild_id, 14, _fields(feature_keys=["branding", "teleportation"]))
    )
    plan = await community_plan(session, guild_id)
    assert plan["branding"] is True
    assert not any(plan[key] for key in every if key != "branding")

    response = await billing_boundary.post(
        client,
        "communities/sync",
        {
            "communities": [
                None,
                {"community_ref": "gbil_nobody", "version": 1, "fields": _fields()},
                {
                    "community_ref": ref,
                    "version": 15,
                    "fields": _fields(status="suspended"),
                },
                {"community_ref": ref, "version": 15, "fields": {"tier_name": "x"}},
                {"community_ref": ref, "version": 16, "fields": _fields()},
            ]
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["results"] == [
        {"community_ref": None, "error": "BILLING_INVALID_PAYLOAD"},
        {"community_ref": "gbil_nobody", "error": "BILLING_COMMUNITY_NOT_FOUND"},
        {"community_ref": ref, "error": "BILLING_INVALID_PAYLOAD"},
        {"community_ref": ref, "error": "BILLING_INVALID_PAYLOAD"},
        {"community_ref": ref, "version": 16},
    ]

    guild = await session.get(Guild, guild_id, populate_existing=True)
    member = await session.get(User, member_id, populate_existing=True)
    assert guild is not None and member is not None
    await create_guest(session, guild=guild)
    await route_session_to_guild(session, guild_id)
    await create_upload(session, guild, member, size_bytes=1234)
    await plugin_entitlements.store_statement(
        guild_id, LISTING, statement="x.y.z", version=3, values={"active": True}
    )

    response = await billing_boundary.post(
        client, "communities/read", {"community_refs": [ref, "gbil_nobody", ref]}
    )

    assert response.status_code == 200, response.text
    (read,) = response.json()["communities"]
    assert read == {
        "community_ref": ref,
        "status": "active",
        "usage_bytes": 1234,
        "members": read["members"],
        "guests": 1,
        "name": "Acme",
        "version": 16,
        "statements": {LISTING: 3},
    }
    assert read["members"] >= 1


async def _hold_notices(session: AsyncSession, user_id: int) -> int:
    from app.models.platform.notification import Notification, NotificationType

    session.expire_all()
    await drain_notices()
    rows = await session.exec(
        select(Notification).where(
            Notification.user_id == user_id,
            Notification.type == NotificationType.community_on_hold,
        )
    )
    return len(rows.all())


async def test_billings_status_reaches_the_seat_the_plugins_and_the_uploads(
    client: AsyncClient, session: AsyncSession
):
    """A hold tells the seat once. The plug-ins' list is the community's whole
    state: one left out is active, one not installed is ignored, and a
    suspension is never billing's to set or lift; left out altogether, every
    status stays as it is. A status write never lifts the operator's time out,
    while the caps still land and the status is recorded for when it lifts.
    The pushed storage cap is the one uploads are held to."""
    seat = await create_user(session)
    admin = await create_user(session)
    guild = await create_guild(session, creator=seat)
    await create_guild_membership(
        session, user=admin, guild=guild, role=CommunityRole.admin
    )
    guild_id, seat_id, admin_id = guild.id, seat.id, admin.id
    held_id, kept_id = [
        (
            await create_guild_plugin(
                session,
                guild,
                seat,
                definition={"plugin_kind": "service", "service": {"public_id": n}},
                listing_uid=uid,
            )
        ).id
        for n, uid in (("t.held", "HELDAPP0000001"), ("t.kept", "KEPTAPP0000001"))
    ]
    await set_install_state(
        session, guild_id, kept_id, status="read_only", suspended=True
    )
    await route_session_to_guild(session, guild_id)
    await create_upload(session, guild, seat, size_bytes=900)

    async def statuses() -> dict[int, tuple[str, bool]]:
        session.expire_all()
        rows = await session.exec(
            select(PluginInstall).where(PluginInstall.guild_id == guild_id)
        )
        return {r.install_id: (r.status, r.suspended_at is not None) for r in rows}

    synced = await _sync(
        client,
        (
            guild_id,
            1,
            _fields(
                status="on_hold",
                plugins=[
                    {"listing_uid": "HELDAPP0000001", "status": "on_hold"},
                    {"listing_uid": "NOTINSTALLED01", "status": "deleted"},
                ],
            ),
        ),
    )
    assert synced.json()["results"] == [
        {"community_ref": await billing_guild_ref(guild_id), "version": 1}
    ]
    assert await _hold_notices(session, seat_id) == 1
    assert await _hold_notices(session, admin_id) == 0
    expected = {held_id: ("on_hold", False), kept_id: ("active", True)}
    assert await statuses() == expected

    await _sync(client, (guild_id, 2, _fields(status="on_hold", max_users=60)))
    assert await _hold_notices(session, seat_id) == 1
    assert await statuses() == expected

    refused = await _sync(
        client,
        (
            guild_id,
            3,
            _fields(plugins=[{"listing_uid": "HELDAPP0000001", "status": "suspended"}]),
        ),
    )
    assert "error" in refused.json()["results"][0]
    assert await statuses() == expected

    await session.exec(
        text("UPDATE public.guilds SET status = :s WHERE id = :g").bindparams(
            s=CommunityStatus.suspended.value, g=guild_id
        )
    )
    await session.commit()
    response = await _sync(
        client, (guild_id, 4, _fields(status="on_hold", max_storage_bytes=2048))
    )
    assert response.status_code == 200, response.text
    administration = await _administration(session, guild_id)
    assert administration.billing_status == "on_hold"
    assert (await community_plan(session, guild_id))["max_storage_bytes"] == 2048
    read = await billing_boundary.post(
        client,
        "communities/read",
        {"community_refs": [await billing_guild_ref(guild_id)]},
    )
    assert read.json()["communities"][0]["status"] == "suspended"

    # Cleared: no ceiling to hit.
    await _sync(client, (guild_id, 5, _fields(max_storage_bytes=None)))
    await route_session_to_guild(session, guild_id)
    await enforce_storage_quota(session, guild_id=guild_id, incoming_bytes=200)

    await _sync(client, (guild_id, 6, _fields(max_storage_bytes=1000)))
    await route_session_to_guild(session, guild_id)
    with pytest.raises(StorageQuotaExceededError):
        await enforce_storage_quota(session, guild_id=guild_id, incoming_bytes=200)


async def test_the_deployments_rules_stand_over_the_seat_until_withdrawn(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A rule the sync sets wins over the community's own, is shown to its
    seat and refused from it; a sync without it gives the community back its
    own answer. A key this build doesn't know is ignored; one the plan's
    fields carry, a value its rule doesn't take, or a rule the deployment
    offers nothing to meet refuses the item."""
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    guild_id = seat.guild.id
    settings_url = f"/api/v1/communities/{guild_id}/auth-settings"

    async def read() -> dict:
        response = await client.get(settings_url, headers=seat.headers)
        assert response.status_code == 200, response.text
        return response.json()

    restricted = _fields(feature_keys=["security_standards"])
    await _sync(client, (guild_id, 1, restricted))
    own = await client.patch(
        settings_url, headers=seat.headers, json={"allow_ai": False}
    )
    assert own.status_code == 200, own.text

    control = [{"key": "allow_ai", "value": True}, {"key": "teleport", "value": 1}]
    synced = await _sync(client, (guild_id, 2, {**restricted, "rules": control}))
    assert synced.json()["results"] == [
        {"community_ref": await billing_guild_ref(guild_id), "version": 2}
    ]
    held = await read()
    assert held["allow_ai"] is True
    # With the initiatives the rule holds.
    assert held["set_by_deployment"] == ["allow_ai", "allow_ai_initiatives"]
    refused = await client.patch(
        settings_url, headers=seat.headers, json={"allow_ai": False}
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "COMMUNITY_RULE_SET_BY_DEPLOYMENT"

    await _sync(client, (guild_id, 3, restricted))
    released = await read()
    assert released["allow_ai"] is False
    assert released["set_by_deployment"] == []

    for bad in (
        [{"key": "max_users", "value": 3}],
        [{"key": "allow_ai", "value": 3}],
        [{"key": "guest_max_days", "value": True}],
        [{"key": "allow_ai", "value": True}, {"key": "allow_ai", "value": False}],
    ):
        refused_item = await _sync(client, (guild_id, 4, {**restricted, "rules": bad}))
        assert refused_item.json()["results"][0]["error"] == "BILLING_INVALID_PAYLOAD"

    # A row under a key this build no longer has, as a renamed rule leaves on
    # a billed deployment, goes with the next sync.
    await session.exec(
        text(
            "INSERT INTO public.rule_key_writers (key, set_by)"
            " VALUES ('banner_image', 'deployment') ON CONFLICT DO NOTHING"
        )
    )
    await session.exec(
        text(
            "INSERT INTO public.community_rules"
            " (guild_id, key, user_id, set_by, enabled, updated_at)"
            " VALUES (:guild_id, 'banner_image', NULL, 'deployment', true, now())"
        ),
        params={"guild_id": guild_id},
    )
    await session.commit()
    await _sync(client, (guild_id, 6, restricted))
    stale = await session.exec(
        text(
            "SELECT count(*) FROM public.community_rules"
            " WHERE guild_id = :guild_id AND key = 'banner_image'"
        ),
        params={"guild_id": guild_id},
    )
    assert stale.scalar() == 0
    # The old key's writer goes too, as the migration drops it, so the
    # catalog's writers stand as they were for the tests after this one.
    await session.exec(
        text("DELETE FROM public.rule_key_writers WHERE key = 'banner_image'")
    )
    await session.commit()

    # A rule the deployment offers nothing to meet refuses the item.
    await rules.put(session, "login_methods", frozenset({LoginMethod.password}))
    await session.commit()
    factor = [{"key": "require_second_factor", "value": True}]
    response = await _sync(client, (guild_id, 7, _fields(rules=factor)))
    assert response.json()["results"][0]["error"] == "BILLING_RULE_NOT_OFFERED"


async def test_the_deployments_custom_roles_are_set_by_its_sync(
    client: AsyncClient, acting_user
):
    """The sync's custom roles land in the community, set by the deployment:
    its admins give one and change or delete none, and its name is reserved,
    so a role of the community's own with it is renamed as the community's.
    The same roles again change nothing; one whose rung moved is made anew,
    and one left out goes, with its holders."""
    admin = await acting_user(guild_role=CommunityRole.admin)
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    gid = admin.guild.id
    base = admin.g("/custom-roles")

    async def listed() -> dict[str, dict]:
        response = await client.get(base, headers=admin.headers)
        return {role["name"]: role for role in response.json()["items"]}

    own = await client.post(
        base,
        headers=admin.headers,
        json={"name": "Door", "base_rung": "member", "surfaces": ["invites"]},
    )
    assert own.status_code == 201, own.text
    doors = [
        {"name": "door", "base_rung": "member", "surfaces": ["members", "invites"]}
    ]
    synced = await _sync(client, (gid, 1, _fields(custom_roles=doors)))
    assert synced.json()["results"][0]["version"] == 1, synced.text
    roles = await listed()
    assert roles["Door (community)"]["set_by"] == "community"
    deployed = roles["door"]
    assert deployed["set_by"] == "deployment"
    assert deployed["surfaces"] == ["invites", "members"]

    given = await client.put(
        admin.g(f"/custom-roles/holders/{member.user.id}"),
        headers=admin.headers,
        json={"role_id": deployed["id"]},
    )
    assert given.status_code == 204, given.text
    for refused in (
        await client.patch(
            admin.g(f"/custom-roles/{deployed['id']}"),
            headers=admin.headers,
            json={"name": "Gate"},
        ),
        await client.delete(
            admin.g(f"/custom-roles/{deployed['id']}"), headers=admin.headers
        ),
    ):
        assert refused.status_code == 409
        assert refused.json()["code"] == "CUSTOM_ROLE_SET_BY_DEPLOYMENT"
    taken = await client.post(
        base,
        headers=admin.headers,
        json={"name": "DOOR", "base_rung": "member", "surfaces": []},
    )
    assert taken.status_code == 409
    assert taken.json()["code"] == "CUSTOM_ROLE_NAME_RESERVED"

    await _sync(client, (gid, 2, _fields(custom_roles=doors)))
    assert (await listed())["door"] == deployed
    moved = [{"name": "door", "base_rung": "admin", "surfaces": ["invites"]}]
    await _sync(client, (gid, 3, _fields(custom_roles=moved)))
    anew = (await listed())["door"]
    assert anew["id"] != deployed["id"] and anew["base_rung"] == "admin"
    holders = await client.get(admin.g("/custom-roles/holders"), headers=admin.headers)
    assert holders.json()["items"] == []

    await _sync(client, (gid, 4, _fields()))
    assert set(await listed()) == {"Door (community)"}

    for bad in (
        [*doors, {**doors[0], "name": "DOOR"}],
        [{"name": "Bins", "base_rung": "member", "surfaces": ["trash"]}],
        [{"name": "Seat", "base_rung": "superadmin", "surfaces": []}],
    ):
        refused_item = await _sync(client, (gid, 5, _fields(custom_roles=bad)))
        assert refused_item.json()["results"][0]["error"] == "BILLING_INVALID_PAYLOAD"


async def test_billing_names_a_person_by_their_handle_or_reference(
    client: AsyncClient, session: AsyncSession
):
    """A whole handle, or billing's reference, names the active account that
    holds it, with both; a partial handle, or one naming nobody active, names
    nobody."""
    person = await create_user(session)
    name, handle = person.username, f"{person.username}#{person.discriminator:04d}"
    ref = await billing_ref(IdentityEntity.user, person.id)
    away = await create_user(session, status=UserStatus.suspended)
    away_handle = f"{away.username}#{away.discriminator:04d}"
    away_ref = await billing_ref(IdentityEntity.user, away.id)
    response = await billing_boundary.post(
        client,
        "people/read",
        {"handles": [handle.upper(), name, f"{name}#1", away_handle, 7]},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"people": [{"handle": handle, "user_ref": ref}]}
    response = await billing_boundary.post(
        client, "people/read", {"user_refs": [ref, away_ref, "ubil_nobody", 7]}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"people": [{"handle": handle, "user_ref": ref}]}


async def test_billing_says_who_may_open_it_at_a_version(
    client: AsyncClient, session: AsyncSession
):
    """A person's yes or no is taken only at a newer version, and a no is kept
    so an older yes arriving late is refused. A reference naming nobody here
    refuses its item alone."""
    person = await create_user(session)
    person_id = person.id
    ref = await billing_ref(IdentityEntity.user, person_id)

    async def sync(*items: dict) -> list[dict]:
        response = await billing_boundary.post(
            client, "people/sync", {"people": list(items)}
        )
        assert response.status_code == 200, response.text
        return response.json()["results"]

    async def held() -> tuple[bool, int]:
        session.expire_all()
        row = await session.get(BillingAccess, person_id)
        assert row is not None
        return row.opens_billing, row.billing_version

    assert await sync(
        {"user_ref": ref, "version": 2, "opens_billing": True},
        {"user_ref": "ubil_nobody", "version": 1, "opens_billing": True},
        {"user_ref": ref, "version": 3},
    ) == [
        {"user_ref": ref, "version": 2},
        {"user_ref": "ubil_nobody", "error": "BILLING_USER_NOT_FOUND"},
        {"user_ref": ref, "error": "BILLING_INVALID_PAYLOAD"},
    ]
    assert await held() == (True, 2)
    assert await sync({"user_ref": ref, "version": 4, "opens_billing": False}) == [
        {"user_ref": ref, "version": 4}
    ]
    assert await sync({"user_ref": ref, "version": 3, "opens_billing": True}) == [
        {"user_ref": ref, "version": 4}
    ]
    assert await held() == (False, 4)
