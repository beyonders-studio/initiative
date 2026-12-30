"""End-to-end tests for the break-glass path (Phase 3).

``data.bypass`` is the right to self-issue a scoped, time-bound, audited PAM
grant. These tests state what that grant is and what it permits:

* an operator/owner issues one in a single step (created and approved), and the
  row records that they were both the requester and the approver;
* a tier without ``data.bypass`` uses the request->approve flow instead;
* reach into a community comes from the grant, so the same request answers
  differently either side of clicking through;
* the pair it issues — a ``read_write`` content grant and a ``superadmin``
  settings grant — permits editing existing content and reading the
  community's configuration, and is short-lived, non-stacking and capped;
* the second factor it asks of an account that holds one, or that the
  deployment's requirement covers, proved at the prompt with an authenticator
  code, a recovery code or one of the account's own passkeys.
"""

from datetime import UTC, datetime, timedelta

import pytest
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import auth_context
from app.core.audit_events import AuditEventType
from app.core.login_methods import SecondFactorRequirement
from app.models.platform.guild import CommunityRole, Guild
from app.models.platform.user import UserRole
from app.services.auth import totp as totp_service
from app.services.platform import access_grants as access_grants_service
from app.services.platform import rules
from app.testing import (
    Actor,
    create_guild,
    create_guild_membership,
    create_passkey,
    signed_in_headers,
)
from app.testing.audit import emitted

BREAK_GLASS = "/api/v1/access-grants/break-glass"
MINE = "/api/v1/access-grants"

#: What breaking glass issues, as (purpose, access level) pairs.
THE_PAIR = {("content", "read_write"), ("settings", "superadmin")}


@pytest.fixture
async def outsider(acting_user, session: AsyncSession):
    """An account at ``tier`` plus a community it does not belong to.

    The community's creator is an account of its own, so the caller is a
    stranger to it — which is the position break-glass is about.
    """

    async def _make(tier: str = "operator") -> tuple[Actor, Guild]:
        actor = await acting_user(tier)
        return actor, await create_guild(session)

    return _make


async def _break_glass(
    client: AsyncClient,
    actor: Actor,
    guild: Guild,
    *,
    headers: dict[str, str] | None = None,
    **body,
) -> object:
    """Click through with ``reason``, on ``headers`` when the session matters."""
    return await client.post(
        BREAK_GLASS,
        json={"community_id": guild.id, "reason": "prod incident #42", **body},
        headers=headers or actor.headers,
    )


async def _live_pair(client: AsyncClient, actor: Actor) -> set[tuple[str, str]]:
    """The (purpose, access level) pairs the caller holds right now."""
    listed = await client.get(MINE, headers=actor.headers)
    assert listed.status_code == 200, listed.text
    return {
        (g["purpose"], g["access_level"])
        for g in listed.json()["items"]
        if g["is_live"]
    }


async def test_admin_reaches_guild_only_after_clicking_through(
    client: AsyncClient, session: AsyncSession, acting_user, outsider, capfd
):
    """THE Phase 3 smoke test: reach into a community comes from the grant, so
    the same request answers 403 before clicking through and 200 after, scoped
    to that one community. The grant is issued in one step: created AND
    approved, live immediately, with requester == approver as the record of
    who took it. Support and moderator hold ``access.request`` rather than
    ``data.bypass``, so the request->approve flow is their way in.

    Breaking glass issues two grants and no special authority. The content
    grant is ``read_write`` and means what it means for support: existing
    content, not authoring and not access management. The settings grant is
    what carries a community's configuration, and it is recorded separately so
    the log says which was exercised.

    Clicking through settles whatever the same person had asked for: the
    pending request is denied. Re-issuing is how the window is extended, so a
    second one replaces the first rather than being refused; nothing stacks.
    A self-approved grant is capped at the (short) break-glass ceiling, and a
    member of the community already has standing access, so break-glass is
    rejected as redundant."""
    a, guild = await outsider()
    host = await acting_user(
        guild_role=CommunityRole.admin, guild=guild, initiative=True, project=True
    )
    target = await acting_user()

    support, _ = await outsider("support")
    refused = await _break_glass(client, support, guild, reason="no bypass")
    assert refused.status_code == 403, refused.text

    before = await client.get(f"/api/v1/c/{guild.id}/initiatives", headers=a.headers)
    assert before.status_code == 403

    # 24h is inside an operator's request->approve cap and over break-glass's 4h.
    capped = await _break_glass(
        client, a, guild, reason="too long", requested_duration_minutes=1440
    )
    assert capped.status_code == 400, capped.text
    assert capped.json()["code"] == "ACCESS_GRANT_DURATION_TOO_LONG"

    requested = await client.post(
        "/api/v1/access-grants",
        headers=a.headers,
        json={
            "community_id": guild.id,
            "access_level": "read",
            "reason": "ordinary content work",
        },
    )
    assert requested.status_code == 201, requested.text

    issued = await _break_glass(client, a, guild, reason="investigate")
    assert issued.status_code == 201, issued.text
    grant = issued.json()
    assert grant["status"] == "approved"
    assert grant["is_live"] is True
    assert grant["access_level"] == "read_write"
    assert grant["expires_at"] is not None
    assert grant["user_id"] == a.user.id
    assert grant["requested_by_id"] == a.user.id
    assert grant["approved_by_id"] == a.user.id

    listed = await client.get(MINE, headers=a.headers)
    prior = next(g for g in listed.json()["items"] if g["id"] == requested.json()["id"])
    assert prior["status"] == "denied"
    # Both rows are there, each naming what it is for.
    assert await _live_pair(client, a) == THE_PAIR

    after = await client.get(f"/api/v1/c/{guild.id}/initiatives", headers=a.headers)
    assert after.status_code == 200, after.text
    assert any(i["name"] == host.initiative.name for i in after.json()["items"])

    # Authoring is not what a content grant is: no new project.
    authored = await client.post(
        f"/api/v1/c/{guild.id}/projects",
        json={"name": "New Front", "initiative_id": host.initiative.id},
        headers=a.headers,
    )
    assert authored.status_code == 403, authored.text

    # Nor is handing access out.
    shared = await client.put(
        f"/api/v1/c/{guild.id}/projects/{host.project.id}/grants",
        json=[{"user_id": target.user.id, "level": "write"}],
        headers=a.headers,
    )
    assert shared.status_code == 403, shared.text

    # What the settings grant carries: the community's own configuration.
    sign_in_rules = await client.get(
        f"/api/v1/communities/{guild.id}/auth-settings", headers=a.headers
    )
    assert sign_in_rules.status_code == 200, sign_in_rules.text

    again = await _break_glass(client, a, guild, reason="second")
    assert again.status_code == 201, again.text
    assert await _live_pair(client, a) == THE_PAIR
    listed = await client.get(MINE, headers=a.headers)
    assert sum(1 for g in listed.json()["items"] if g["status"] == "revoked") == 2

    # Each grant's ending says it was break glass, replaced or revoked alike;
    # the settled request, which was never issued, says it was not.
    live = next(g for g in listed.json()["items"] if g["status"] == "approved")
    ended = await client.post(f"{MINE}/{live['id']}/revoke", headers=a.headers)
    assert ended.status_code == 200, ended.text
    decided = emitted(capfd, AuditEventType.ACCESS_GRANT_DECIDED)
    assert [(e["detail"]["decision"], e["detail"]["break_glass"]) for e in decided] == [
        ("denied", False),
        ("revoked", True),
        ("revoked", True),
        ("revoked", True),
    ]

    joined = await create_guild(session)
    await create_guild_membership(
        session, user=a.user, guild=joined, role=CommunityRole.member
    )
    redundant = await _break_glass(client, a, joined, reason="already in")
    assert redundant.status_code == 400, redundant.text
    assert redundant.json()["code"] == "ACCESS_GRANT_ALREADY_MEMBER"


# ---------------------------------------------------------------------------
# The second factor (D9)
#
# Breaking glass carries the account's own factor when the account holds one,
# or when the deployment requires one of its rung. What other accounts hold
# asks nothing of it.
# ---------------------------------------------------------------------------


def _next_code(secret: str) -> str:
    """The code for the interval after this one.

    Confirming an enrolment takes the interval its code came from, so breaking
    glass in the same thirty seconds cannot present that code again — which is
    the rule working, and the reason the code proves presence at all. One
    interval ahead is inside the drift a clock is allowed.
    """
    import pyotp

    at = datetime.now(UTC) + timedelta(seconds=totp_service.TOTP_PERIOD)
    return pyotp.TOTP(secret).at(at)


async def _enrol_factor(
    client: AsyncClient, session: AsyncSession, actor: Actor
) -> tuple[str, list[str]]:
    """Give ``actor`` a confirmed factor, returning (secret, recovery codes)."""
    import pyotp

    headers = await signed_in_headers(session, actor.user, proved_with=["pwd"])
    started = await client.post("/api/v1/auth/totp/enroll", headers=headers)
    assert started.status_code == 200, started.text
    secret = started.json()["secret"]
    confirmed = await client.post(
        "/api/v1/auth/totp/confirm",
        json={"code": pyotp.TOTP(secret).now()},
        headers=headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    await session.refresh(actor.user)
    return secret, confirmed.json()["codes"]


async def _stepped_up(
    client: AsyncClient, session: AsyncSession, actor: Actor, **answer: str
) -> dict[str, str]:
    """A session that answered the prompt with the authenticator."""
    signed_in = await signed_in_headers(session, actor.user)
    stepped = await client.post(
        "/api/v1/auth/step-up/totp", json=answer, headers=signed_in
    )
    assert stepped.status_code == 200, stepped.text
    return {"Authorization": f"Bearer {stepped.json()['access_token']}"}


async def test_an_enrolled_holder_is_asked_for_their_own_factor(
    client: AsyncClient, session: AsyncSession, acting_user, outsider
):
    """The ask is the caller's own: another ``data.bypass`` holder setting up
    an authenticator or a passkey does not ask anything of an account that has
    not. An account that holds a factor proves it at the prompt, and only its
    own factor answers — the authenticator code, a recovery code, since the
    phone is the thing most likely to be missing in the hour somebody needs
    this, or a passkey — not a password or a provider. The proof is spent by
    the grant it was made for. The form is told what the account holds, and
    only a method the deployment still offers is asked for."""
    from app.core.login_methods import LoginMethod
    from app.services.platform import auth_posture

    a, guild = await outsider()
    window = access_grants_service.break_glass_max_minutes(UserRole.operator)

    async def form() -> dict:
        read = await client.get(BREAK_GLASS, headers=a.headers)
        assert read.status_code == 200, read.text
        return read.json()

    assert await form() == {
        "second_factor_required": False,
        "max_duration_minutes": window,
        "totp_enrolled": False,
        "passkey_enrolled": False,
    }

    colleague = await acting_user("operator")
    await _enrol_factor(client, session, colleague)
    await create_passkey(session, colleague.user, credential_id="colleague-key")
    unasked = await _break_glass(client, a, guild, reason="incident")
    assert unasked.status_code == 201, unasked.text

    secret, codes = await _enrol_factor(client, session, a)
    await create_passkey(session, a.user)
    assert await form() == {
        "second_factor_required": True,
        "max_duration_minutes": window,
        "totp_enrolled": True,
        "passkey_enrolled": True,
    }
    by_code = await _stepped_up(client, session, a, code=_next_code(secret))
    for case, headers, expected in (
        ("nothing proved", await signed_in_headers(session, a.user), 403),
        (
            "a password",
            await signed_in_headers(session, a.user, proved_with=["pwd"]),
            403,
        ),
        (
            "a provider",
            await signed_in_headers(session, a.user, proved_with=["mfa", "oidc:corp"]),
            403,
        ),
        ("the authenticator code", by_code, 201),
        ("the same proof again", by_code, 403),
        (
            "a recovery code",
            await _stepped_up(client, session, a, recovery_code=codes[0]),
            201,
        ),
        (
            "a passkey",
            await signed_in_headers(session, a.user, proved_with=["hwk", "mfa"]),
            201,
        ),
    ):
        resp = await _break_glass(client, a, guild, reason="incident", headers=headers)
        assert resp.status_code == expected, (case, resp.text)
        if expected == 403:
            assert resp.json()["code"] == "PROOF_FACTOR_REQUIRED", case
        else:
            assert resp.json()["status"] == "approved", case

    holder, held = await outsider()
    owner = await acting_user("owner")
    await _enrol_factor(client, session, holder)
    unproved = await signed_in_headers(session, holder.user)
    # While it is offered, the holder is asked for its code.
    asked = await _break_glass(client, holder, held, reason="x", headers=unproved)
    assert asked.status_code == 403, asked.text
    await auth_posture.change(
        auth_posture.RuleContext.platform(session, owner.user),
        {"login_methods": frozenset([LoginMethod.password, LoginMethod.sso])},
    )
    resp = await _break_glass(client, holder, held, reason="x", headers=unproved)
    assert resp.status_code == 201, resp.text


async def test_the_deployments_requirement_asks_an_account_without_one(
    session: AsyncSession, acting_user
):
    """Where the deployment requires a factor of the caller's rung, breaking
    glass asks for one even of an account that holds none, and the refusal
    sends it to enrol — unless its identity provider carried the factor at
    sign-in, which answers the deployment's requirement everywhere else too.
    Asked of the rule directly: the deployment's own gate turns an account
    with neither away sooner."""
    a = await acting_user("operator")
    for level, signed_in_with, asked in (
        (SecondFactorRequirement.nobody, frozenset(), False),
        (SecondFactorRequirement.platform_roles, frozenset(), True),
        (SecondFactorRequirement.everyone, frozenset(), True),
        (SecondFactorRequirement.everyone, frozenset({"mfa"}), False),
    ):
        await rules.put(session, "second_factor_requirement", level)
        await session.commit()

        auth_context.record(session_amr=signed_in_with)
        try:
            demanded = await access_grants_service.demands_second_factor(
                session, actor=a.user
            )
        finally:
            auth_context.reset()
        assert demanded is asked, (level, signed_in_with)
