"""What a community makes of a sign-in it did not serve.

There is one sign-in, at the deployment. A community says which arrivals count
as its own and whether they join on sight, and both are applied afterwards —
the first on every request, the second once, when somebody arrives.

Runs against the same fake IdP harness as the operator flow tests.
"""

from urllib.parse import parse_qs, urlsplit

import httpx2
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.v1.platform_endpoints.auth_test import _wire_fake_idp
from app.core.login_methods import LoginMethod
from app.core.rules import SignInRequirement
from app.models.platform.auth_session import AuthSession
from app.models.platform.guild import (
    CommunityCategory,
    CommunityJoinPolicy,
    CommunityRole,
    GuildMembership,
)
from app.models.platform.platform_provider_default import PlatformProviderDefault
from app.services.platform import rules
from app.testing.factories import (
    NARROWED_CLAIM,
    NARROWED_VALUE,
    create_auth_provider,
    create_federated_identity,
    create_guild,
    create_guild_auth_policy,
    create_guild_membership,
    create_guild_provider_connection,
    create_user,
    get_auth_token,
    guild_administration,
)
from app.testing.oidc import ISSUER as OIDC_ISSUER
from app.testing.oidc import FakeIdp, mint_id_token

# ── Arriving ───────────────────────────────────────────────────────────────


async def _begin_login(client: AsyncClient, slug: str = "corp") -> tuple[str, str]:
    response = await client.get(f"/api/v1/auth/{slug}/login", follow_redirects=False)
    assert response.status_code in (302, 307), response.text
    location = response.headers["location"]
    assert location.startswith(f"{OIDC_ISSUER}/authorize?")
    query = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
    return query["state"], query["nonce"]


async def _sign_in(
    client: AsyncClient,
    idp: FakeIdp,
    *,
    slug: str = "corp",
    id_token_claims: dict | None = None,
):
    """One sign-in at the deployment, through ``slug``."""
    state, nonce = await _begin_login(client, slug)
    idp.token_response = httpx2.Response(
        200,
        json={
            "access_token": "at-1",
            "refresh_token": "rt-1",
            "id_token": mint_id_token(nonce=nonce, **(id_token_claims or {})),
            "token_type": "Bearer",
        },
    )
    return await client.get(
        f"/api/v1/auth/{slug}/callback",
        params={"code": "code-1", "state": state},
        follow_redirects=False,
    )


async def _is_member(session: AsyncSession, *, guild_id: int, user_id: int) -> bool:
    session.expire_all()
    row = (
        await session.exec(
            select(GuildMembership).where(
                GuildMembership.guild_id == guild_id,
                GuildMembership.user_id == user_id,
            )
        )
    ).first()
    return row is not None


async def _who_just_signed_in(session: AsyncSession) -> int | None:
    """The account behind the newest session, as a plain id — the rows are
    written on another session, so nothing here holds a loaded copy."""
    session.expire_all()
    rows = (
        await session.exec(
            select(AuthSession.user_id).order_by(AuthSession.created_at.desc())
        )
    ).all()
    return rows[0] if rows else None


# ── The community's own page ───────────────────────────────────────────────


async def test_a_communitys_page_offers_the_deployments_sign_in(
    client: AsyncClient, session: AsyncSession
):
    """A community lists the ways in it counts as its own, and not a provider
    it does not connect to. They are the deployment's ways in, so the buttons
    lead there. The page is titled with the community's name only when the
    community is listed. With a deployment default every id lists it, and a
    private community's answer and an unknown id's are the same."""
    provider = await create_auth_provider(session, slug="corp")
    private = await create_guild(session)
    listed = await create_guild(
        session,
        join_policy=CommunityJoinPolicy.request.value,
        categories=[CommunityCategory.other.value],
        has_adult_content=False,
    )
    unconnected = await create_guild(session)

    response = await client.get(f"/api/v1/auth/c/{unconnected.id}/providers")
    assert response.status_code == 200
    assert response.json()["providers"] == []

    for guild in (private, listed):
        await create_guild_provider_connection(session, guild=guild, provider=provider)
    response = await client.get(f"/api/v1/auth/c/{private.id}/providers")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [row["slug"] for row in body["providers"]] == ["corp"]
    assert body["providers"][0]["login_url"] == "/api/v1/auth/corp/login"
    assert body["community_name"] is None
    response = await client.get(f"/api/v1/auth/c/{listed.id}/providers")
    assert response.json()["community_name"] == listed.name

    session.add(PlatformProviderDefault(provider_id=provider.id, enabled=True))
    await session.commit()
    known = await client.get(f"/api/v1/auth/c/{unconnected.id}/providers")
    unknown = await client.get(f"/api/v1/auth/c/{2_147_483_000}/providers")
    assert known.status_code == unknown.status_code == 200
    assert [row["slug"] for row in known.json()["providers"]] == ["corp"]
    assert known.json() == unknown.json()


# ── Joining on arrival ─────────────────────────────────────────────────────


async def test_arriving_joins_where_the_community_said_so(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """A community can say that people it counts as its own join on sight,
    which is how somebody reaches a community nobody invited them to. A
    community that wants to choose who joins leaves it off, and a sign-in
    through its provider is only a sign-in. The narrowing — "our workspace,
    not everyone this provider vouches for" — is applied to the arrival before
    the community takes anybody in. One community being full is that
    community's business: the person signed in to the deployment, and keeps
    the account they signed in with."""
    fake_idp = FakeIdp()
    _wire_fake_idp(monkeypatch, fake_idp)
    provider = await create_auth_provider(session, slug="corp", allow_jit=True)
    joins = await create_guild(session)
    await create_guild_provider_connection(
        session, guild=joins, provider=provider, auto_join=True
    )
    chooses = await create_guild(session)
    await create_guild_provider_connection(session, guild=chooses, provider=provider)
    narrowed = await create_guild(session)
    await create_guild_provider_connection(
        session,
        guild=narrowed,
        provider=provider,
        claim="hd",
        claim_values=["acme.com"],
        auto_join=True,
    )
    full = await create_guild(session)
    await guild_administration(session, full, max_users=0)
    await create_guild_provider_connection(
        session, guild=full, provider=provider, auto_join=True
    )
    ids = {
        "joins": joins.id,
        "chooses": chooses.id,
        "narrowed": narrowed.id,
        "full": full.id,
    }

    for claims, joined in (
        (
            {
                "sub": "idp-one",
                "email": "one@example.com",
                NARROWED_CLAIM: NARROWED_VALUE,
            },
            {"joins"},
        ),
        (
            {"sub": "idp-two", "email": "two@example.com", "hd": "acme.com"},
            {"narrowed"},
        ),
    ):
        response = await _sign_in(client, fake_idp, id_token_claims=claims)
        assert response.status_code in (302, 307), response.text
        arrived = await _who_just_signed_in(session)
        assert arrived is not None
        member_of = {
            name
            for name, guild_id in ids.items()
            if await _is_member(session, guild_id=guild_id, user_id=arrived)
        }
        assert member_of == joined, (claims, member_of)


# ── The gate ───────────────────────────────────────────────────────────────


def _arrived_as(user, provider_id: int, asserted: dict[str, list[str]] | None):
    token = get_auth_token(
        user,
        satisfied_providers=[provider_id],
        asserted_claims={provider_id: asserted} if asserted else None,
    )
    return {"Authorization": f"Bearer {token}"}


async def test_coming_in_the_named_way_and_counted_as_theirs_admits(
    client: AsyncClient, session: AsyncSession
):
    """The requirement names a provider that vouches for more than this
    community, so what the community asked about is the rest of the answer: a
    session from that provider without the community's claim, or that asserted
    nothing, is turned away.

    The session records what the provider asserted; the community records
    which values count. Change the second and the answer changes, without
    anybody signing in again — which is the point of reading it here rather
    than deciding it at sign-in. A connection is what makes a provider one of a
    community's own, so a session that satisfied it stops satisfying it once
    it is gone. "Come in through one of ours, we do not mind which" is read
    from what the community connects to rather than from a marker on the
    session."""
    member = await create_user(session)
    guild = await create_guild(session)
    await create_guild_membership(
        session, user=member, guild=guild, role=CommunityRole.member
    )
    provider = await create_auth_provider(session, slug="corp")
    await create_federated_identity(session, user=member, provider=provider)
    connection = await create_guild_provider_connection(
        session,
        guild=guild,
        provider=provider,
        claim="hd",
        claim_values=["acme.com"],
    )
    await create_guild_auth_policy(session, guild, provider)
    initiatives = f"/api/v1/c/{guild.id}/initiatives/"
    headers = _arrived_as(member, provider.id, {"hd": ["acme.com"]})

    allowed = await client.get(initiatives, headers=headers)
    assert allowed.status_code == 200, allowed.text

    blocked = await client.get(
        initiatives, headers=_arrived_as(member, provider.id, {"hd": ["elsewhere.com"]})
    )
    assert blocked.status_code == 401, blocked.text
    assert blocked.json()["detail"] == "COMMUNITY_AUTH_STEP_UP_REQUIRED"

    blocked = await client.get(
        initiatives, headers=_arrived_as(member, provider.id, None)
    )
    assert blocked.status_code == 401, blocked.text

    connection.enabled = False
    session.add(connection)
    await session.commit()
    assert (await client.get(initiatives, headers=headers)).status_code == 401

    connection.enabled = True
    session.add(connection)
    await session.commit()
    assert (await client.get(initiatives, headers=headers)).status_code == 200
    connection.claim_values = ["someone-else.com"]
    session.add(connection)
    await session.commit()
    assert (await client.get(initiatives, headers=headers)).status_code == 401

    ours_guild = await create_guild(session)
    await create_guild_membership(
        session, user=member, guild=ours_guild, role=CommunityRole.member
    )
    ours = await create_auth_provider(session, slug="ours")
    await create_guild_provider_connection(session, guild=ours_guild, provider=ours)
    theirs = await create_auth_provider(session, slug="other-corp")
    await rules.put(
        session,
        "auth_policy",
        SignInRequirement("required", None, frozenset({LoginMethod.sso})),
        guild_id=ours_guild.id,
    )
    await session.commit()
    allowed = await client.get(
        f"/api/v1/c/{ours_guild.id}/initiatives/",
        headers=_arrived_as(member, ours.id, {NARROWED_CLAIM: [NARROWED_VALUE]}),
    )
    blocked = await client.get(
        f"/api/v1/c/{ours_guild.id}/initiatives/",
        headers=_arrived_as(member, theirs.id, None),
    )
    assert allowed.status_code == 200, allowed.text
    assert blocked.status_code == 401, blocked.text
