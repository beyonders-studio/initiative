"""Tests for the platform settings endpoints.

The page is several surfaces behind one router: the SMTP test-email path
(a failed delivery answers with a machine-readable code and
keeps the mail host in the server log), the OIDC claim-mapping editor, the
operator's Guilds tab (caps, lifecycle status, sign-in entitlements, the
billing handoff), object storage, the community directory and how long a
session lasts. One table at the end states the tier every route answers to.
"""

from __future__ import annotations

import logging

import pytest
from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.intake import IntakeStream
from app.core.messages import GuildMessages
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.platform.access_grant import AccessLevel
from app.models.platform.guild import CommunityRole, CommunityStatus
from app.models.platform.user import UserRole
from app.models.tenant.intake import IntakeBinding
from app.services import email as email_service
from app.testing import (
    community_plan,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_project,
    create_user,
    drain_notices,
    guild_administration,
    make_operations_community,
)

GUILDS = "/api/v1/settings/communities"


@pytest.fixture
async def owner(acting_user):
    """An account holding ``config.manage`` — the deployment's own settings."""
    return await acting_user("owner")


@pytest.fixture
async def operator(acting_user):
    """An account holding ``communities.manage`` and not ``config.manage`` — the
    Guilds tab is theirs, the configuration pages are not."""
    return await acting_user("operator")


async def test_the_smtp_password_is_kept_apart_and_a_failed_test_says_little(
    client: AsyncClient,
    session: AsyncSession,
    owner,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The SMTP password is written to ``app_setting_secrets`` and reported only
    as ``has_password``; a save that omits it keeps it, and an empty one clears
    it. A failed test email answers with the generic machine-readable code and
    nothing about the mail host; the server log names the failure by its
    type."""
    from app.core.encryption import SALT_SMTP_PASSWORD, decrypt_field
    from app.services.platform.app_settings import get_app_setting_secrets

    email = {
        "host": "smtp.example.com",
        "port": 587,
        "secure": False,
        "reject_unauthorized": True,
        "username": "mailer",
        "from_address": "noreply@example.com",
    }
    put = await client.put(
        "/api/v1/settings/email",
        json={**email, "password": "smtp-pa55word"},
        headers=owner.headers,
    )
    assert put.status_code == 200, put.text
    assert put.json()["has_password"] is True
    assert "smtp-pa55word" not in put.text

    row = await get_app_setting_secrets(session)
    assert row.smtp_password_encrypted
    assert (
        decrypt_field(row.smtp_password_encrypted, SALT_SMTP_PASSWORD)
        == "smtp-pa55word"
    )

    kept = await client.put(
        "/api/v1/settings/email",
        json={**email, "host": "mail.example.com"},
        headers=owner.headers,
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["host"] == "mail.example.com"
    assert kept.json()["has_password"] is True

    get = await client.get("/api/v1/settings/email", headers=owner.headers)
    assert get.status_code == 200
    assert get.json()["has_password"] is True

    cleared = await client.put(
        "/api/v1/settings/email",
        json={**email, "password": ""},
        headers=owner.headers,
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["has_password"] is False

    sensitive = "SMTPConnectError to smtp.internal.example.com:587 (535 auth failed)"

    async def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError(sensitive)

    monkeypatch.setattr(email_service, "send_test_email", _boom)

    with caplog.at_level(
        logging.WARNING, logger="app.api.v1.platform_endpoints.settings"
    ):
        resp = await client.post(
            "/api/v1/settings/email/test",
            json={"recipient": "dest@example.com"},
            headers=owner.headers,
        )

    assert resp.status_code == 502
    assert resp.json()["detail"] == "SETTINGS_EMAIL_SEND_FAILED"
    assert sensitive not in resp.text
    assert "smtp.internal.example.com" not in resp.text
    assert "Test email delivery failed (RuntimeError)" in caplog.text
    assert sensitive not in caplog.text


# --- The Guilds tab: the operator's dials -----------------------------------
#
# The caps, the lifecycle status and the entitlements are one PATCH with
# omit-to-skip semantics, so they are one table: what a dial is set to, what it
# reads when nobody has touched it, and a value the schema refuses.

_GUILD_DIALS = {
    "max_storage_bytes": (5_000_000, None, -1),
    "max_users": (25, None, 0),
    # 0 is a setting here: the community takes no new guests.
    "max_guests": (0, None, -1),
    "status": (
        CommunityStatus.suspended.value,
        CommunityStatus.active.value,
        "nope",
    ),
}


async def test_the_guilds_tab_lists_every_guild_with_its_dials(
    client: AsyncClient, session: AsyncSession, operator
) -> None:
    """The tab lists every guild — not just the reader's own — with its member
    count, each dial and the plan label read verbatim off the administration
    row. An unset cap reads null, a guild nobody has moved reads active with no
    transition stamped, and a guild with no membership rows reports 0 members.
    It is paged and searched. Read here by an operator (``communities.manage``),
    which is the tier the tab is for."""
    theirs = await create_guild(
        session,
        name="Dialled Guild",
        tier_name="Bespoke Plan",
        **{dial: value for dial, (value, _, _) in _GUILD_DIALS.items()},
    )
    await create_guild_membership(
        session, user=operator.user, guild=theirs, role=CommunityRole.admin
    )
    untouched_guild = await create_guild(session, name="Untouched Guild")
    alpha = await create_guild(session, name="Alpha Lodge")
    await create_guild(session, name="Beta Lodge")

    resp = await client.get(GUILDS, headers=operator.headers)
    assert resp.status_code == 200
    rows = {row["name"]: row for row in resp.json()["items"]}

    assert rows["Dialled Guild"]["id"] == theirs.id
    assert rows["Dialled Guild"]["member_count"] == 1
    assert rows["Dialled Guild"]["tier_name"] == "Bespoke Plan"
    assert rows["Untouched Guild"]["id"] == untouched_guild.id
    assert rows["Untouched Guild"]["member_count"] == 0
    assert rows["Untouched Guild"]["status_changed_at"] is None
    for dial, (value, untouched, _refused) in _GUILD_DIALS.items():
        assert rows["Dialled Guild"][dial] == value, dial
        assert rows["Untouched Guild"][dial] == untouched, dial

    searched = await client.get(
        GUILDS,
        params={"search": "lodge", "page_size": 1},
        headers=operator.headers,
    )
    assert searched.status_code == 200, searched.text
    page = searched.json()
    assert page["total_count"] == 2
    assert page["has_next"] is True
    assert [row["id"] for row in page["items"]] == [alpha.id]


async def test_an_operator_sets_each_dial_on_its_own_and_puts_it_back(
    client: AsyncClient, session: AsyncSession, operator, acting_user
) -> None:
    """Omit-to-skip: a PATCH carrying one dial leaves the others exactly as they
    were (the endpoint keys off ``model_fields_set``). A cap goes on and back to
    unlimited (null); a suspended guild is reactivated, and a real transition
    is stamped. Negative bytes, a guild with no seats at all (``ge=1`` — a
    guild always has at least its creator) and a status that is not one of the
    three are refused by validation, and a guild that is not there is a 404.

    The sign-in options are granted one at a time or together and withdrawn; a
    sent list replaces the set outright, and an explicit null is a no-op rather
    than a withdrawal (a sibling field in the same PATCH still applies). They
    are operator fields: the community's own admin cannot grant itself one
    through the guild-facing PATCH. A transition into on_hold tells the
    community's seat holder, once. (Where billing manages plans, it reads every
    transition from its change log: ``billing_changes_test``.)"""
    from app.models.platform.notification import Notification, NotificationType

    current = {
        "max_storage_bytes": 2048,
        "max_users": 5,
        "max_guests": 2,
        "status": CommunityStatus.read_only.value,
    }
    guild = await create_guild(session, **current)
    seat = await create_user(session)
    await create_guild_membership(
        session, user=seat, guild=guild, role=CommunityRole.superadmin
    )
    admin = await acting_user(guild_role=CommunityRole.admin, guild=guild)
    guild_id, guild_name, seat_id = guild.id, guild.name, seat.id
    url = f"{GUILDS}/{guild_id}"

    for dial, (value, untouched, refused) in _GUILD_DIALS.items():
        bad = await client.patch(url, json={dial: refused}, headers=operator.headers)
        assert bad.status_code == 422, (dial, bad.text)
        for wanted in (value, untouched):
            resp = await client.patch(
                url, json={dial: wanted}, headers=operator.headers
            )
            assert resp.status_code == 200, resp.text
            current[dial] = wanted
            assert {field: resp.json()[field] for field in current} == current, dial
            if dial == "status":
                assert resp.json()["status_changed_at"] is not None, wanted

    missing = await client.patch(
        f"{GUILDS}/999999", json={"max_storage_bytes": 1024}, headers=operator.headers
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "COMMUNITY_NOT_FOUND"

    null = await client.patch(
        url, json={"auth_options": None, "max_users": 5}, headers=operator.headers
    )
    assert null.status_code == 200, null.text
    assert null.json()["auth_options"] == ["providers", "restrictions"]
    assert null.json()["max_users"] == 5

    # One switch without the other: neither needs the other to count.
    for sent in (["providers"], ["providers", "restrictions"], []):
        resp = await client.patch(
            url, json={"auth_options": sent}, headers=operator.headers
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["auth_options"] == sent
    listed = await client.get(GUILDS, headers=operator.headers)
    assert listed.status_code == 200
    assert {r["id"]: r for r in listed.json()["items"]}[guild_id]["auth_options"] == []

    # The guild-admin schema ignores unknown fields; the set stays empty.
    own = await client.patch(
        f"/api/v1/communities/{guild_id}",
        json={"auth_options": ["providers"]},
        headers=admin.headers,
    )
    assert own.status_code == 200, own.text
    session.expire_all()
    plan = await community_plan(session, guild_id)
    assert not (plan["community_sign_in"] or plan["security_standards"])

    held = await client.patch(
        url, json={"status": CommunityStatus.on_hold.value}, headers=operator.headers
    )
    assert held.status_code == 200, held.text
    assert held.json()["status"] == CommunityStatus.on_hold.value

    session.expire_all()
    await drain_notices()
    notices = (
        await session.exec(
            select(Notification).where(
                Notification.user_id == seat_id,
                Notification.type == NotificationType.community_on_hold,
            )
        )
    ).all()
    assert len(notices) == 1
    assert notices[0].data["community"] == guild_name


async def test_the_user_cap_governs_the_next_join_and_removes_nobody(
    client: AsyncClient, session: AsyncSession, acting_user, operator
) -> None:
    """A full guild blocks joins; raising the cap lets the same invite through.
    A cap under the current headcount is accepted and removes nobody: what it
    governs is the next join, which is
    ``services/platform/guilds_test.py::test_ensure_membership_enforces_max_users``.
    """
    from app.services.platform import guilds as guild_service

    guild = await create_guild(session, max_users=1)
    invitee = await acting_user()
    # Minted while the seat is still free, redeemed after it is taken —
    # minting itself is capacity-gated, so the order here is the scenario.
    _invite, invite_code = await guild_service.create_guild_invite(
        session, guild_id=guild.id, created_by=operator.user.id, max_uses=5
    )
    await guild_service.ensure_membership(
        session, guild_id=guild.id, user_id=operator.user.id, role=CommunityRole.admin
    )
    await session.commit()

    # Full (1/1) — the invite is refused, and it is NOT consumed (the cap check
    # runs before the invite's use count is incremented).
    blocked = await client.post(
        "/api/v1/communities/invite/accept",
        headers=invitee.headers,
        json={"code": invite_code},
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "COMMUNITY_USER_LIMIT_REACHED"

    patched = await client.patch(
        f"{GUILDS}/{guild.id}", json={"max_users": 5}, headers=operator.headers
    )
    assert patched.status_code == 200

    accepted = await client.post(
        "/api/v1/communities/invite/accept",
        headers=invitee.headers,
        json={"code": invite_code},
    )
    assert accepted.status_code == 200
    # The cap itself is an admin-only field, and the invitee joins as a plain
    # member, so their own payload withholds it (``_serialize_guild``). What
    # proves the raise landed is the join that was refused a moment ago.
    assert accepted.json()["max_users"] is None
    assert accepted.json()["member_count"] == 2

    # And it reads back as 5 for somebody entitled to see it.
    listed = await client.get(GUILDS, headers=operator.headers)
    assert listed.status_code == 200
    assert {row["id"]: row for row in listed.json()["items"]}[guild.id][
        "max_users"
    ] == 5

    lowered = await client.patch(
        f"{GUILDS}/{guild.id}", json={"max_users": 1}, headers=operator.headers
    )
    assert lowered.status_code == 200
    assert lowered.json()["max_users"] == 1
    assert lowered.json()["member_count"] == 2


# --- Object storage (platform settings → Storage tab) ----------------------


@pytest.fixture
def reset_storage_cache():
    """Keep the process-wide storage-config snapshot from leaking across tests:
    a test that saves an ``s3`` backend would otherwise route a later upload
    test's writes at a non-existent bucket."""
    from app.services import storage_config

    storage_config.reset_for_tests()
    yield
    storage_config.reset_for_tests()


_S3_PAYLOAD = {
    "backend": "s3",
    "s3_bucket": "my-bucket",
    "s3_region": "eu-west-1",
    "s3_endpoint_url": "https://s3.example.com",
    "s3_access_key_id": "GKEXAMPLE",
    "s3_secret_access_key": "super-secret-value",
    "s3_use_path_style": True,
    "s3_local_fallback": True,
}


async def test_storage_settings_round_trip_and_never_return_the_secret(
    client: AsyncClient,
    session: AsyncSession,
    owner,
    monkeypatch: pytest.MonkeyPatch,
    reset_storage_cache: None,
) -> None:
    """The backfill status is the shared UNLOGGED-table row (idle by default),
    so every worker reports the same thing; the backfill itself copies into the
    bucket the server is saved to use, so no bucket, or a bucket saved while
    the backend stays local, is refused up front.

    PUT saves S3 config and refreshes the live process snapshot; GET reflects
    it but never echoes the secret (only a ``has_secret_access_key`` flag),
    which is persisted encrypted. Re-saving without the secret keeps it, and a
    field an owner clears stays cleared even with the matching ``S3_*`` env var
    still set — env only seeds the first-run row, never re-seeds on read."""
    from app.core.config import settings as app_config
    from app.core.encryption import SALT_S3_SECRET_KEY, decrypt_field
    from app.services import storage_backfill, storage_config
    from app.services.platform.app_settings import get_app_setting_secrets

    # The UNLOGGED status row persists across tests within a worker; clear it so a
    # prior test's terminal status doesn't bleed into this fresh-state assertion.
    await storage_backfill._ensure_table()
    await session.exec(text("DELETE FROM storage_backfill_state"))
    await session.commit()
    status = await client.get(
        "/api/v1/settings/storage/backfill", headers=owner.headers
    )
    assert status.status_code == 200
    assert status.json()["status"] == "idle"
    assert status.json()["copied"] == 0

    for saved in (None, {**_S3_PAYLOAD, "backend": "local"}):
        if saved is not None:
            put = await client.put(
                "/api/v1/settings/storage", json=saved, headers=owner.headers
            )
            assert put.status_code == 200, put.text
        refused = await client.post(
            "/api/v1/settings/storage/backfill", headers=owner.headers
        )
        assert refused.status_code == 400
        assert refused.json()["detail"] == "SETTINGS_STORAGE_BACKFILL_NOT_CONFIGURED"

    monkeypatch.setattr(app_config, "S3_BUCKET", "env-bucket", raising=False)

    put = await client.put(
        "/api/v1/settings/storage", json=_S3_PAYLOAD, headers=owner.headers
    )
    assert put.status_code == 200, put.text
    body = put.json()
    assert body["backend"] == "s3"
    assert body["s3_bucket"] == "my-bucket"
    assert body["s3_region"] == "eu-west-1"
    assert body["s3_use_path_style"] is True
    assert body["s3_local_fallback"] is True
    assert body["has_secret_access_key"] is True
    assert body["secret_access_key_hint"] == "••••••••alue"
    # The plaintext secret must never appear in any response.
    assert "super-secret-value" not in put.text
    assert "s3_secret_access_key" not in body

    get = await client.get("/api/v1/settings/storage", headers=owner.headers)
    assert get.status_code == 200
    assert get.json()["s3_bucket"] == "my-bucket"
    assert get.json()["has_secret_access_key"] is True
    assert "super-secret-value" not in get.text

    cfg = storage_config.current_storage_config()
    assert cfg.backend == "s3"
    assert cfg.bucket == "my-bucket"
    assert cfg.secret_access_key == "super-secret-value"
    assert cfg.use_path_style is True

    no_secret = {k: v for k, v in _S3_PAYLOAD.items() if k != "s3_secret_access_key"}
    no_secret["s3_bucket"] = "renamed-bucket"
    resp = await client.put(
        "/api/v1/settings/storage", json=no_secret, headers=owner.headers
    )
    assert resp.status_code == 200
    assert resp.json()["s3_bucket"] == "renamed-bucket"
    assert resp.json()["has_secret_access_key"] is True

    # Stored encrypted on the credentials row, and decrypts back to the original.
    row = await get_app_setting_secrets(session)
    assert row.s3_secret_access_key_encrypted
    assert row.s3_secret_access_key_encrypted != "super-secret-value"
    assert (
        decrypt_field(row.s3_secret_access_key_encrypted, SALT_S3_SECRET_KEY)
        == "super-secret-value"
    )

    cleared = {**_S3_PAYLOAD, "s3_bucket": None}
    resp = await client.put(
        "/api/v1/settings/storage", json=cleared, headers=owner.headers
    )
    assert resp.status_code == 200
    assert resp.json()["s3_bucket"] is None  # NOT re-seeded to "env-bucket"

    get = await client.get("/api/v1/settings/storage", headers=owner.headers)
    assert get.json()["s3_bucket"] is None


# --- Guilds tab: billing portal operator handoff ---


def _configure_billing(monkeypatch) -> str:
    """A billing portal, and the handoff key; returns the key's public PEM."""
    from app.core.config import settings as app_settings
    from app.testing.billing_boundary import use_handoff_key

    monkeypatch.setattr(app_settings, "BILLING_URL", "https://billing.example.com")
    return use_handoff_key(monkeypatch)


def _handoff(guild_id: int) -> str:
    return f"{GUILDS}/{guild_id}/billing/service-handoff"


async def test_the_billing_handoff_self_issues_one_grant_and_names_it(
    client: AsyncClient,
    session: AsyncSession,
    owner,
    acting_user,
    monkeypatch,
    capfd,
):
    """A deployment with no portal has nowhere to hand off to; one with a portal
    and no signing material cannot say who is arriving; a guild that is not
    there is a 404.

    The token verifies against the handoff key's public half (Ed25519, as every
    handoff into billing) and carries the claim set the receiver requires,
    naming the grant it just self-issued. That grant is recorded like breaking
    glass — once, when it is issued — and a second click inside the window
    names the same grant in a new one-shot token. It authorises billing and
    nothing else: a non-member holding one still reads the guild as a
    stranger. Belonging to the guild is content access, not billing authority,
    so a member is still issued one."""
    import jwt

    from app.core.audit_events import AuditEventType
    from app.core.config import settings as app_settings
    from app.core.security import (
        BILLING_SUPPORT_HANDOFF_AUDIENCE,
        TOKEN_ISSUER,
    )
    from app.models.platform.access_grant import AccessGrant
    from app.testing.audit import emitted

    public_pem = _configure_billing(monkeypatch)
    guild = await create_guild(session)  # the owner is deliberately not a member
    member = await acting_user("owner", guild_role=CommunityRole.admin)

    # Asked of the member's guild, where nothing below reads the owner's grants.
    for name, expected, detail in (
        ("BILLING_URL", 404, "BILLING_PORTAL_NOT_CONFIGURED"),
        (
            "HANDOFF_SIGNING_PRIVATE_KEY_PEM",
            503,
            "BILLING_PORTAL_SIGNING_NOT_CONFIGURED",
        ),
    ):
        configured = getattr(app_settings, name)
        monkeypatch.setattr(app_settings, name, None)
        resp = await client.post(_handoff(member.guild.id), headers=owner.headers)
        assert resp.status_code == expected, name
        assert resp.json()["detail"] == detail
        monkeypatch.setattr(app_settings, name, configured)

    absent = await client.post(_handoff(999999), headers=owner.headers)
    assert absent.status_code == 404
    assert absent.json()["detail"] == "COMMUNITY_NOT_FOUND"

    before = await client.get(
        f"/api/v1/c/{guild.id}/initiatives/", headers=owner.headers
    )
    assert before.status_code == 403

    capfd.readouterr()
    first = await client.post(_handoff(guild.id), headers=owner.headers)
    second = await client.post(_handoff(guild.id), headers=owner.headers)
    assert first.status_code == second.status_code == 200

    issued = emitted(capfd, AuditEventType.ACCESS_GRANT_SELF_ISSUED)
    assert len(issued) == 1
    assert issued[0]["actor_user_id"] == owner.user.id
    assert issued[0]["guild_id"] == guild.id
    assert issued[0]["detail"] == {
        "purpose": "billing",
        "level": "read",
        "self_approved": True,
    }

    body = first.json()
    assert 0 < body["expires_in_seconds"] <= 300
    header = jwt.get_unverified_header(body["handoff_token"])
    assert (header["alg"], header["kid"]) == ("EdDSA", "test-handoff-key")
    payload = jwt.decode(
        body["handoff_token"],
        public_pem,
        algorithms=["EdDSA"],
        audience=BILLING_SUPPORT_HANDOFF_AUDIENCE,
        issuer=TOKEN_ISSUER,
    )
    # Everyone on the token is named by reference, `sub` included; no row id
    # of ours is in the claims at all.
    assert payload["sub"] == payload["user_ref"]
    assert payload["user_ref"].startswith("ubil_")
    assert payload["community_ref"].startswith("gbil_")
    assert "guild_id" not in payload
    assert "guild_name" not in payload
    assert payload["jti"]
    # Lifetime stays inside the receiver's ceiling.
    assert payload["exp"] - payload["iat"] <= 300

    grant = (
        await session.exec(
            select(AccessGrant).where(
                AccessGrant.user_id == owner.user.id,
                AccessGrant.guild_id == guild.id,
            )
        )
    ).one()
    assert payload["grant_id"] == str(grant.id)
    # The approver too — it names a person, so it is a reference like the rest.
    assert payload["approver"] == payload["user_ref"]
    assert grant.access_level == "read"
    assert grant.status == "approved"

    again = jwt.decode(
        second.json()["handoff_token"], options={"verify_signature": False}
    )
    assert again["grant_id"] == payload["grant_id"]
    # ...and each click is a distinct one-shot token.
    assert first.json()["handoff_token"] != second.json()["handoff_token"]

    # Still refused: the live grant is a billing one, so the guild resolver
    # does not accept it.
    after = await client.get(
        f"/api/v1/c/{guild.id}/initiatives/", headers=owner.headers
    )
    assert after.status_code == 403

    resp = await client.post(_handoff(member.guild.id), headers=member.headers)
    assert resp.status_code == 200
    theirs = (
        await session.exec(
            select(AccessGrant).where(
                AccessGrant.user_id == member.user.id,
                AccessGrant.guild_id == member.guild.id,
            )
        )
    ).one()
    claims = jwt.decode(
        resp.json()["handoff_token"], options={"verify_signature": False}
    )
    assert claims["grant_id"] == str(theirs.id)
    assert theirs.access_level == "read"


async def test_a_billing_grant_blocks_neither_content_path(
    session: AsyncSession, owner, acting_user
):
    """The two purposes stack independently — holding a billing grant must not
    make the ordinary break-glass path, or the request->approve flow, report an
    overlap, and each purpose resolves only its own row."""
    from app.models.platform.access_grant import AccessGrantPurpose
    from app.schemas.platform.access_grant import AccessGrantCreate, BreakGlassCreate
    from app.services.platform import access_grants as service

    support = await acting_user("support")
    guild = await create_guild(session)

    billing = await service.break_glass(
        session,
        actor=owner.user,
        payload=BreakGlassCreate(community_id=guild.id, reason="billing portal"),
        purpose=AccessGrantPurpose.billing,
        level=AccessLevel.read.value,
    )
    content = await service.break_glass(
        session,
        actor=owner.user,
        payload=BreakGlassCreate(community_id=guild.id, reason="incident"),
        level=AccessLevel.read_write.value,
    )
    assert billing.purpose == "billing"
    assert content.purpose == "content"

    assert (
        await service.get_live_grant(session, user_id=owner.user.id, guild_id=guild.id)
    ).id == content.id
    assert (
        await service.get_live_grant(
            session,
            user_id=owner.user.id,
            guild_id=guild.id,
            purpose=AccessGrantPurpose.billing,
        )
    ).id == billing.id

    await service.break_glass(
        session,
        actor=support.user,
        payload=BreakGlassCreate(community_id=guild.id, reason="billing portal"),
        purpose=AccessGrantPurpose.billing,
        level=AccessLevel.read.value,
    )
    requested = (
        await service.request_grants(
            session,
            asks=[("content", AccessLevel.read.value)],
            requester=support.user,
            payload=AccessGrantCreate(
                community_id=guild.id,
                reason="investigating a ticket",
                access_level=AccessLevel.read,
            ),
        )
    )[0]
    assert requested.purpose == "content"


# ---------------------------------------------------------------------------
# The community-directory switch and ranking by engagement
# ---------------------------------------------------------------------------


async def test_an_owner_answers_the_community_switches(
    client: AsyncClient, session: AsyncSession, owner, acting_user
) -> None:
    """The directory value the write sets is read back from /config, which is
    where the SPA learns whether to offer the directory at all. Engagement
    ranking is answered by the owner for the deployment and by the seat for its
    community, and the community's page is told the deployment's answer beside
    its own."""
    assert (await client.get("/api/v1/config")).json()[
        "community_directory_enabled"
    ] is False

    for wanted in (True, False):
        resp = await client.put(
            "/api/v1/settings/community",
            json={"community_directory_enabled": wanted},
            headers=owner.headers,
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["community_directory_enabled"] is wanted
        assert (await client.get("/api/v1/config")).json()[
            "community_directory_enabled"
        ] is wanted

    seat = await acting_user(guild_role=CommunityRole.superadmin)
    await guild_administration(session, seat.guild, auth_options=["restrictions"])
    community = f"/api/v1/communities/{seat.guild.id}/auth-settings"

    written = await client.patch(
        community, json={"allow_engagement_ranking": False}, headers=seat.headers
    )
    assert written.status_code == 200, written.text
    assert written.json()["allow_engagement_ranking"] is False
    assert written.json()["engagement_ranking_allowed_by_platform"] is True

    resp = await client.put(
        "/api/v1/settings/community",
        json={
            "community_directory_enabled": False,
            "engagement_ranking_enabled": False,
        },
        headers=owner.headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["engagement_ranking_enabled"] is False

    body = (await client.get(community, headers=seat.headers)).json()
    assert body["engagement_ranking_allowed_by_platform"] is False
    assert body["allow_engagement_ranking"] is False


# ---------------------------------------------------------------------------
# How long somebody stays signed in, and the cookie banner
# ---------------------------------------------------------------------------

INTERFACE = "/api/v1/settings/interface"

_COLOURS = {"light_accent_color": "#123456", "dark_accent_color": "#abcdef"}


async def test_an_owner_sets_the_session_limit_and_the_cookie_banner(
    client: AsyncClient, owner, operator
):
    """A self-hosted deployment is not answering to anybody, so it asks for no
    session limit until somebody sets one; a zero-hour limit is refused. The
    accent colours share the interface page and payload with cookie consent but
    are a separate decision: saving them leaves the answer alone. An accent is
    a hex, never a preset's name. Cookie consent is the owner's alone."""
    platform = "/api/v1/settings/auth/platform"
    response = await client.get(platform, headers=owner.headers)
    assert response.status_code == 200, response.text
    assert response.json()["session_max_hours"] is None

    zero = await client.patch(
        platform, json={"session_max_hours": 0}, headers=owner.headers
    )
    assert zero.status_code == 422

    set_it = await client.patch(
        platform, json={"session_max_hours": 12}, headers=owner.headers
    )
    assert set_it.status_code == 200, set_it.text
    assert set_it.json()["session_max_hours"] == 12

    cleared = await client.patch(
        platform, json={"session_max_hours": None}, headers=owner.headers
    )
    assert cleared.json()["session_max_hours"] is None

    refused = await client.put(
        INTERFACE,
        json={**_COLOURS, "cookie_consent_enabled": True},
        headers=operator.headers,
    )
    assert refused.status_code == 403

    on = await client.put(
        INTERFACE,
        json={**_COLOURS, "cookie_consent_enabled": True},
        headers=owner.headers,
    )
    assert on.status_code == 200, on.text
    assert on.json()["cookie_consent_enabled"] is True

    colours = await client.put(INTERFACE, json=_COLOURS, headers=owner.headers)
    assert colours.status_code == 200, colours.text
    assert colours.json()["cookie_consent_enabled"] is True
    named = await client.put(
        INTERFACE,
        json={**_COLOURS, "light_accent_color": "blue"},
        headers=owner.headers,
    )
    assert named.status_code == 422

    off = await client.put(
        INTERFACE,
        json={**_COLOURS, "cookie_consent_enabled": False},
        headers=owner.headers,
    )
    assert off.status_code == 200, off.text
    assert off.json()["cookie_consent_enabled"] is False


# ---------------------------------------------------------------------------
# Which tier each route answers to
#
# These handlers read and write through the system engine, so the
# capability gate is what each one is scoped by. Every route is listed here
# per-endpoint, stated rather than derived from ``capabilities.py``, so that a
# change to the ladder has to be made here too.
# ---------------------------------------------------------------------------

_CONFIG_MANAGE = "config.manage"  # owner only
_GUILDS_MANAGE = "communities.manage"  # operator and owner
_GUILDS_READ = "communities.read"  # support and above
_BILLING_INSIGHTS = "billing.insights"  # operator and owner
_BILLING_CONTRACTS = "billing.contracts"  # operator and owner
_BILLING_DIRECTORY = "billing.directory"  # owner only
_BILLING_CONTROL = "billing.control"  # owner only

#: (capability, method, path — ``{community_id}`` is filled in, json body or None)
_ROUTES: list[tuple[str, str, str, dict | None]] = [
    (_CONFIG_MANAGE, "get", "/api/v1/settings/storage", None),
    (_CONFIG_MANAGE, "put", "/api/v1/settings/storage", {"backend": "local"}),
    (_CONFIG_MANAGE, "post", "/api/v1/settings/storage/test", {"backend": "local"}),
    (_CONFIG_MANAGE, "post", "/api/v1/settings/storage/backfill", None),
    (_CONFIG_MANAGE, "get", "/api/v1/settings/storage/backfill", None),
    (
        _CONFIG_MANAGE,
        "put",
        "/api/v1/settings/community",
        {"community_directory_enabled": True},
    ),
    (
        _CONFIG_MANAGE,
        "patch",
        "/api/v1/settings/auth/platform",
        {"session_max_hours": 12},
    ),
    (_CONFIG_MANAGE, "get", "/api/v1/settings/intake", None),
    (_CONFIG_MANAGE, "get", "/api/v1/settings/intake/options", None),
    (
        _CONFIG_MANAGE,
        "put",
        "/api/v1/settings/intake/community",
        {"community_id": 1},
    ),
    (
        _CONFIG_MANAGE,
        "put",
        "/api/v1/settings/intake/contact",
        {"email": "ops@example.com"},
    ),
    (_GUILDS_READ, "get", GUILDS, None),
    (_GUILDS_MANAGE, "patch", GUILDS + "/{community_id}", {"max_storage_bytes": 1024}),
    (_GUILDS_MANAGE, "patch", GUILDS + "/{community_id}", {"status": "suspended"}),
    (
        _GUILDS_MANAGE,
        "post",
        GUILDS + "/{community_id}/billing/service-handoff?console=operator",
        None,
    ),
    (_BILLING_INSIGHTS, "post", "/api/v1/settings/billing/insights-handoff", None),
    (_BILLING_CONTRACTS, "post", "/api/v1/settings/billing/contracts-handoff", None),
    (_BILLING_DIRECTORY, "post", "/api/v1/settings/billing/directory-handoff", None),
    (_BILLING_CONTROL, "post", "/api/v1/settings/billing/control-handoff", None),
]

#: The tiers each capability sits above.
_BELOW_THE_BAR: dict[str, list[UserRole]] = {
    _CONFIG_MANAGE: [
        UserRole.member,
        UserRole.support,
        UserRole.moderator,
        UserRole.operator,
    ],
    _GUILDS_MANAGE: [UserRole.member, UserRole.support, UserRole.moderator],
    _GUILDS_READ: [UserRole.member],
    _BILLING_INSIGHTS: [UserRole.member, UserRole.support, UserRole.moderator],
    _BILLING_CONTRACTS: [UserRole.member, UserRole.support, UserRole.moderator],
    _BILLING_DIRECTORY: [
        UserRole.member,
        UserRole.support,
        UserRole.moderator,
        UserRole.operator,
    ],
    _BILLING_CONTROL: [
        UserRole.member,
        UserRole.support,
        UserRole.moderator,
        UserRole.operator,
    ],
}


async def test_every_route_answers_only_to_its_tier(
    client: AsyncClient, acting_user, monkeypatch
) -> None:
    """Unauthenticated callers are rejected outright (401), never reaching the
    system-engine handlers. Each route answers 403 to every tier under its
    capability, before any handler logic runs — never a 200/201/204, and never
    the 400/404 that would say the request reached the handler. Each caller is
    the target guild's own admin, which is a guild role and so changes nothing
    here."""
    _configure_billing(monkeypatch)
    offenders = []

    for _gate, method, path, body in _ROUTES:
        resp = await getattr(client, method)(
            path.format(community_id=1), **({"json": body} if body is not None else {})
        )
        if resp.status_code != 401:
            offenders.append(("signed out", method, path, resp.status_code))

    tiers = dict.fromkeys(tier for below in _BELOW_THE_BAR.values() for tier in below)
    for tier in tiers:
        a = await acting_user(tier, guild_role=CommunityRole.admin)
        for gate, method, path, body in _ROUTES:
            if tier not in _BELOW_THE_BAR[gate]:
                continue
            resp = await getattr(client, method)(
                path.format(community_id=a.guild.id),
                headers=a.headers,
                **({"json": body} if body is not None else {}),
            )
            if (
                resp.status_code != 403
                or resp.json()["detail"] != "INSUFFICIENT_PRIVILEGES"
            ):
                offenders.append((tier.value, method, path, resp.status_code))

    assert not offenders, offenders


# --- help requests need somewhere to land -----------------------------------


async def _bind_support_stream(session: AsyncSession) -> None:
    """Give the deployment an operations guild with the support stream bound.

    The same two halves the operator's Intake page writes: the pointer on the
    settings singleton, and a binding inside the guild it names.
    """
    staff_user = await create_user(session)
    staff = await create_guild(session, creator=staff_user)
    initiative = await create_initiative(session, staff, staff_user)
    project = await create_project(session, initiative, staff_user)

    await make_operations_community(session, staff.id)

    await set_rls_context(session, SystemGuild(staff.id))
    session.add(IntakeBinding(stream=IntakeStream.support, project_id=project.id))
    await session.commit()
    await set_rls_context(session, Unattributed())


async def test_help_requests_switch_on_only_with_somewhere_to_go(
    client, session, owner, operator
):
    """A deployment that has stopped staffing help can always stop offering it,
    whatever became of the binding. Switching the entitlement on offers a form,
    refused while the deployment has bound no support stream: the form would
    have nowhere to send what somebody writes in it. The operator flipping it
    reads that from the list they flip it on — not from the intake settings,
    which are the owner's. With somewhere to receive them, the same call goes
    through."""
    guild = await create_guild(session)
    offered = await create_guild(session)
    await guild_administration(session, offered, support_enabled=True)
    guild_id, offered_id = guild.id, offered.id

    off = await client.patch(
        f"{GUILDS}/{offered_id}",
        json={"support_enabled": False},
        headers=owner.headers,
    )
    assert off.status_code == 200, off.text
    assert (await community_plan(session, offered_id))["help_requests"] is False

    before = await client.get(GUILDS, headers=operator.headers)
    assert before.status_code == 200, before.text
    assert before.json()["support_bound"] is False

    refused = await client.patch(
        f"{GUILDS}/{guild_id}",
        json={"support_enabled": True},
        headers=owner.headers,
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == GuildMessages.SUPPORT_INTAKE_NOT_CONFIGURED
    assert (await community_plan(session, guild_id))["help_requests"] is False

    await _bind_support_stream(session)

    after = await client.get(GUILDS, headers=operator.headers)
    assert after.status_code == 200, after.text
    assert after.json()["support_bound"] is True

    on = await client.patch(
        f"{GUILDS}/{guild_id}",
        json={"support_enabled": True},
        headers=owner.headers,
    )
    assert on.status_code == 200, on.text
    assert (await community_plan(session, guild_id))["help_requests"] is True


# --- Operator dashboard: the billing insights page ---

_INSIGHTS = "/api/v1/settings/billing/insights-handoff"
_CONTRACTS = "/api/v1/settings/billing/contracts-handoff"
_DIRECTORY = "/api/v1/settings/billing/directory-handoff"
_CONTROL = "/api/v1/settings/billing/control-handoff"


async def test_the_billing_pages_open_with_a_portal_and_a_key(
    client: AsyncClient,
    operator,
    owner,
    acting_user,
    monkeypatch,
    handoff_signing_key,
) -> None:
    """EdDSA under the portal's key, each door its own audience, and nothing
    about any community or grant — none of these pages is about one. The
    account is told on its own record whether the pages can open: to an
    account holding a billing capability on a deployment that can sign the
    handoff into billing. With no signing key the button says so (503), and
    with no portal there is nowhere to go (404)."""
    import jwt

    from app.core.config import settings as app_settings

    member = await acting_user("member")
    monkeypatch.setattr(app_settings, "BILLING_URL", "https://billing.example.com")

    for path, audience, acting in (
        (_INSIGHTS, "initiative:billing-insights", operator),
        (_CONTRACTS, "initiative:billing-contracts", operator),
        (_DIRECTORY, "initiative:billing-directory", owner),
        (_CONTROL, "initiative:billing-control", owner),
    ):
        resp = await client.post(path, headers=acting.headers)
        assert resp.status_code == 200, (path, resp.text)
        payload = jwt.decode(
            resp.json()["handoff_token"],
            handoff_signing_key,
            algorithms=["EdDSA"],
            audience=audience,
            issuer="initiative",
        )
        assert payload["sub"].startswith("ubil_")
        for absent in ("guild_ref", "guild_id", "community_ref", "grant_id", "user_id"):
            assert absent not in payload, (path, absent)

    signing = app_settings.HANDOFF_SIGNING_PRIVATE_KEY_PEM
    for signed in (True, False):
        if not signed:
            monkeypatch.setattr(app_settings, "HANDOFF_SIGNING_PRIVATE_KEY_PEM", None)
        for reader, holds_billing in ((operator, True), (member, False)):
            me = await client.get("/api/v1/me", headers=reader.headers)
            assert me.status_code == 200, me.text
            assert me.json()["can_open_billing"] is (signed and holds_billing)

    unsigned = await client.post(_INSIGHTS, headers=operator.headers)
    assert unsigned.status_code == 503
    assert unsigned.json()["detail"] == "BILLING_PORTAL_SIGNING_NOT_CONFIGURED"

    monkeypatch.setattr(app_settings, "HANDOFF_SIGNING_PRIVATE_KEY_PEM", signing)
    monkeypatch.setattr(app_settings, "BILLING_URL", None)
    no_portal = await client.post(_INSIGHTS, headers=operator.headers)
    assert no_portal.status_code == 404
    assert no_portal.json()["detail"] == "BILLING_PORTAL_NOT_CONFIGURED"
