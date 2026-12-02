"""What the deployment asks of an account, and what answers it.

A community asks what *this session* proved. The deployment asks what the
*account* holds — so a credential that cannot present anything, the app on a
phone or a personal API key, answers by its owner holding a factor rather than
by being refused for good.

The rule is decided twice, here and in ``public.platform_factor_satisfied()``,
and the two have to agree; the last section asks the database directly.
"""

from datetime import UTC, datetime

import pytest
from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.login_methods import SecondFactorRequirement
from app.models.platform.api_key import UserApiKey
from app.models.platform.guild import CommunityRole
from app.models.platform.user import UserRole
from app.models.platform.user_totp import UserTotp
from app.services.platform import api_keys as api_keys_service
from app.services.platform import rules
from app.testing.factories import (
    create_guild,
    create_guild_membership,
    create_user,
    get_auth_headers,
    get_auth_token,
)

ME_URL = "/api/v1/me"
GUILDS_URL = "/api/v1/communities/"


async def _ask(session: AsyncSession, level: SecondFactorRequirement) -> None:
    """Make the deployment ask this of its accounts."""
    await rules.put(session, "second_factor_requirement", level)
    await session.commit()


async def _enrol(session: AsyncSession, user) -> None:
    """Give the account an authenticator it has proved."""
    session.add(UserTotp(user_id=user.id, confirmed_at=datetime.now(UTC)))
    await session.commit()


def _refused(response) -> None:
    assert response.status_code == 401, response.text
    assert response.json()["detail"] == "PLATFORM_AUTH_FACTOR_REQUIRED"
    assert "insufficient_user_authentication" in response.headers["WWW-Authenticate"]


# ── Who is asked ───────────────────────────────────────────────────────────


async def test_who_is_asked(client: AsyncClient, session: AsyncSession):
    """Nobody by default, which is what an upgrade finds. The narrower of the
    two forms leaves out a member of the platform, who is not one of the
    people it is about."""
    for level, role, asked in (
        (SecondFactorRequirement.nobody, UserRole.member, False),
        (SecondFactorRequirement.everyone, UserRole.member, True),
        (SecondFactorRequirement.platform_roles, UserRole.member, False),
        (SecondFactorRequirement.platform_roles, UserRole.support, True),
    ):
        user = await create_user(session, role=role)
        await _ask(session, level)

        answered = await client.get(GUILDS_URL, headers=get_auth_headers(user))

        if asked:
            _refused(answered)
        else:
            assert answered.status_code == 200, (level, role, answered.text)


# ── What answers it ────────────────────────────────────────────────────────


async def test_what_the_account_holds_or_the_session_presented_answers_it(
    client: AsyncClient, session: AsyncSession
):
    """Holding an authenticator or a passkey answers the deployment, whatever
    this session presented: the question is about the account, and it asks for
    one, not for which. A row appears when somebody starts enrolling; until it
    is confirmed the authenticator is not known to produce codes this account
    accepts, and sign-in does not ask for it — so neither does this. An account
    whose identity provider carries out the second factor holds nothing here,
    and the session says it was used. That answers."""
    from app.services.auth import passkeys as passkey_service

    await _ask(session, SecondFactorRequirement.everyone)

    enrolling = await create_user(session)
    factor = UserTotp(user_id=enrolling.id, confirmed_at=None)
    session.add(factor)
    await session.commit()

    _refused(await client.get(GUILDS_URL, headers=get_auth_headers(enrolling)))

    factor.confirmed_at = datetime.now(UTC)
    session.add(factor)
    await session.commit()
    answered = await client.get(GUILDS_URL, headers=get_auth_headers(enrolling))
    assert answered.status_code == 200, answered.text

    keyholder = await create_user(session)
    await passkey_service.store(
        session,
        user_id=keyholder.id,
        registered=passkey_service.RegisteredCredential(
            credential_id=b"credential-bytes",
            public_key=b"public-key-bytes",
            sign_count=0,
            aaguid=None,
            user_verified=True,
            backed_up=False,
            transports=["internal"],
        ),
        name="Key",
    )
    await session.commit()
    answered = await client.get(GUILDS_URL, headers=get_auth_headers(keyholder))
    assert answered.status_code == 200, answered.text

    federated = await create_user(session)
    token = get_auth_token(federated, amr=["pwd", "otp", "mfa"])
    answered = await client.get(
        GUILDS_URL, headers={"Authorization": f"Bearer {token}"}
    )
    assert answered.status_code == 200, answered.text


# ── The credentials that cannot present anything ───────────────────────────


async def _api_key_headers(session: AsyncSession, user, secret: str) -> dict[str, str]:
    session.add(
        UserApiKey(
            user_id=user.id,
            name="key",
            token_prefix=secret[:8],
            token_hash=api_keys_service._hash_token(secret),
        )
    )
    await session.commit()
    return {"Authorization": f"Bearer {secret}"}


async def test_enrolling_answers_the_rule_for_what_the_account_already_holds(
    client: AsyncClient, session: AsyncSession
):
    """The whole loop, as somebody meets it: refused, enrol, admitted — with
    the session they already had. Reading who you are, and the two pages that
    hand out a factor, stay reachable: without these an account the rule
    covers could not act on it. A personal API key carries nothing about a
    sign-in, so it answers by its owner holding a factor — refused until they
    do, and working once they do."""
    user = await create_user(session)
    headers = get_auth_headers(user)
    keyed = await create_user(session)
    key_headers = await _api_key_headers(session, keyed, "ppk_waiting-for-a-factor")
    await _ask(session, SecondFactorRequirement.everyone)

    _refused(await client.get(GUILDS_URL, headers=headers))
    _refused(await client.get(GUILDS_URL, headers=key_headers))

    for url in (ME_URL, "/api/v1/auth/totp", "/api/v1/auth/passkeys"):
        answered = await client.get(url, headers=headers)
        assert answered.status_code == 200, (url, answered.text)

    begun = await client.post(
        "/api/v1/auth/totp/enroll", headers=headers, json={"current_password": None}
    )
    assert begun.status_code != 401, begun.text

    await _enrol(session, user)
    answered = await client.get(GUILDS_URL, headers=headers)
    assert answered.status_code == 200, answered.text

    await _enrol(session, keyed)
    answered = await client.get(GUILDS_URL, headers=key_headers)
    assert answered.status_code == 200, answered.text


# ── Guild content, and the socket that serves it ───────────────────────────


async def test_a_community_and_its_socket_are_out_of_reach_until_it_is_answered(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """The sockets resolve their guild through the loader rather than the
    dependency, so the question is asked there too."""
    from app.api import deps
    from app.api.deps import GuildAccessError, establish_guild_access
    from app.services.platform.ws_auth import authenticate_ws_token

    user = await create_user(session)
    guild = await create_guild(session)
    await create_guild_membership(
        session, user=user, guild=guild, role=CommunityRole.member
    )
    listener = await create_user(session)
    await create_guild_membership(
        session, user=listener, guild=guild, role=CommunityRole.member
    )
    await _ask(session, SecondFactorRequirement.everyone)
    url = f"/api/v1/c/{guild.id}/initiatives/"

    _refused(await client.get(url, headers=get_auth_headers(user)))

    # Answered, the request asks the credential stores once: the seam behind
    # the account dependency does not put the question again.
    await _enrol(session, user)
    asked: list[int] = []
    holds = deps._account_holds_factor

    async def counted(account, guild_id):
        asked.append(account.id)
        return await holds(account, guild_id)

    monkeypatch.setattr(deps, "_account_holds_factor", counted)
    answered = await client.get(url, headers=get_auth_headers(user))
    assert answered.status_code == 200, answered.text
    assert asked == [user.id]

    resolved = await authenticate_ws_token(get_auth_token(listener), session)
    assert resolved is not None
    with pytest.raises(GuildAccessError) as refusal:
        await establish_guild_access(session, resolved, guild.id)
    assert refusal.value.detail == "PLATFORM_AUTH_FACTOR_REQUIRED"


# ── And the database, which decides it for itself ──────────────────────────


async def _database_admits(
    session: AsyncSession, *, platform_role: str, platform_factor: bool
) -> bool:
    """What ``public.platform_factor_satisfied()`` says, given the GUCs a
    request with this standing would have set."""
    verdict = (
        await session.exec(
            text(
                "SELECT set_config('app.platform_role', :prole, true), "
                "set_config('app.platform_factor', :pfac, true), "
                "public.platform_factor_satisfied() AS verdict"
            ),
            params={
                "prole": platform_role,
                "pfac": "true" if platform_factor else "false",
            },
        )
    ).one()
    return bool(verdict.verdict)


async def test_the_database_decides_the_same_rule(session: AsyncSession):
    """Nothing recorded about the rung is not a member, and nothing recorded
    about the standing is not answered."""
    offenders = []
    for level, platform_role, platform_factor, admitted in (
        (SecondFactorRequirement.nobody, "member", False, True),
        (SecondFactorRequirement.nobody, "owner", False, True),
        (SecondFactorRequirement.platform_roles, "member", False, True),
        (SecondFactorRequirement.platform_roles, "support", False, False),
        (SecondFactorRequirement.platform_roles, "support", True, True),
        (SecondFactorRequirement.everyone, "member", False, False),
        (SecondFactorRequirement.everyone, "member", True, True),
        (SecondFactorRequirement.platform_roles, "", False, False),
        (SecondFactorRequirement.everyone, "", True, True),
    ):
        await _ask(session, level)
        got = await _database_admits(
            session, platform_role=platform_role, platform_factor=platform_factor
        )
        if got is not admitted:
            offenders.append((level, platform_role, platform_factor, got))
    assert not offenders, offenders
