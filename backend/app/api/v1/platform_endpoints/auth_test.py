"""
Integration tests for authentication endpoints.

Tests the auth API endpoints including:
- User registration
- Login/token generation
- Bootstrap status
- Email verification
- Password reset
"""

import json
import secrets
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.config import settings
from app.core.email_i18n import email_t
from app.core.encryption import (
    SALT_EMAIL,
    decrypt_field,
    decrypt_token,
    hash_email,
)
from app.core.login_methods import LoginMethod
from app.core.messages import OidcMessages
from app.core.security import (
    REFRESH_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    create_upload_token,
    get_password_hash,
    verify_upload_token,
)
from app.models.platform.auth_provider import AuthProvider
from app.models.platform.auth_session import AuthSession
from app.models.platform.email_outbox import EmailOutboxItem
from app.models.platform.federated_identity import FederatedIdentity
from app.models.platform.federated_identity_secret import FederatedIdentitySecret
from app.models.platform.user import User, UserStatus
from app.models.platform.user_email import UserEmail
from app.models.platform.user_totp import UserTotp
from app.services import email as email_service
from app.services.auth import addresses
from app.services.auth.oidc.flow_state import s256
from app.services.auth.oidc.provider import OidcClientConfig, OidcProvider
from app.services.auth.platform_provider import (
    PLATFORM_OIDC_SLUG,
    get_platform_provider,
)
from app.services.platform import app_settings as app_settings_service
from app.services.platform import rules
from app.testing.audit import emitted
from app.testing.captcha import captcha_switched_on
from app.testing.factories import (
    create_auth_provider,
    create_federated_identity,
    create_user,
    get_auth_headers,
    get_auth_token,
    signed_in_headers,
)
from app.testing.oidc import (
    CLIENT_ID as OIDC_CLIENT_ID,
)
from app.testing.oidc import (
    ISSUER as OIDC_ISSUER,
)
from app.testing.oidc import (
    OTHER_KEY,
    FakeIdp,
    mint_id_token,
)

APP_ORIGIN = {"Origin": "https://studio.beyonders.initiative"}


async def test_bootstrap_status(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """Says whether anybody has an account yet. Registration reads as open
    where somebody may register without an invite, which community creation
    has no say in. The demo deployment says so."""
    response = await client.get("/api/v1/auth/bootstrap")
    assert response.status_code == 200
    assert response.json()["has_users"] is False
    assert "public_registration_enabled" in response.json()

    await create_user(session)

    response = await client.get("/api/v1/auth/bootstrap")
    assert response.json() == {
        "has_users": True,
        "public_registration_enabled": True,
        "demo": False,
    }

    await rules.put(session, "community_creation_enabled", False)
    await session.commit()
    monkeypatch.setattr(settings, "DEMO_MODE", True)
    response = await client.get("/api/v1/auth/bootstrap")
    assert response.json()["public_registration_enabled"] is True
    assert response.json()["demo"] is True

    await rules.put(session, "public_registration_enabled", False)
    await session.commit()
    response = await client.get("/api/v1/auth/bootstrap")
    assert response.json()["public_registration_enabled"] is False


async def test_register_first_user(client: AsyncClient, session: AsyncSession, capfd):
    """The first registered user becomes owner under its normalized address,
    and the first registration is not asked for a captcha. It keeps the UTC
    default when the caller sends no timezone, records when its password was
    set, and a registration that names no community creates none. The
    account's arrival is recorded without its address."""
    from app.models.platform.guild import GuildMembership

    user_data = {
        "email": "  FIRST@EXAMPLE.COM  ",
        "username": "first",
        "password": "securepassword123",
    }
    capfd.readouterr()

    with captcha_switched_on():
        response = await client.post("/api/v1/auth/register", json=user_data)

    assert response.status_code == 201
    data = response.json()
    assert data["email"] == "first@example.com"
    assert data["status"] == "active"
    assert data["role"] == "owner"  # First user bootstraps as owner
    held = await session.exec(
        select(GuildMembership).where(GuildMembership.user_id == data["id"])
    )
    assert held.all() == []
    user = await session.get(User, data["id"])
    assert user.timezone == "UTC"
    assert user.password_set_at is not None
    # The address is held encrypted, as the account's primary, proved at
    # sign-up.
    address = (
        await session.exec(select(UserEmail).where(UserEmail.user_id == data["id"]))
    ).one()
    assert decrypt_field(address.email_encrypted, SALT_EMAIL) == "first@example.com"
    assert (address.is_primary, address.source) == (True, addresses.SOURCE_SIGNUP)

    rows = emitted(capfd, AuditEventType.USER_CREATED)
    assert [(r["actor_user_id"], r["target_user_id"], r["guild_id"]) for r in rows] == [
        (data["id"], data["id"], None)
    ]
    assert rows[0]["detail"] == {
        "via": "registration",
        "first_user": True,
        "invited": False,
    }
    assert "first@example.com" not in json.dumps(rows[0]).lower()


async def test_register_with_a_community_makes_it(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """A registration that names a community makes it, with the new account as
    its superadmin; one that also carries an invite is refused. A database
    failure while seeding the community rolls the whole registration back,
    leaving neither the account nor the community."""
    from sqlalchemy import text

    from app.models.platform.guild import CommunityRole, Guild, GuildMembership
    from app.services.platform import guilds as guilds_service

    await create_user(session)
    community = {"name": "Book Club", "description": "Monthly reads"}
    response = await client.post(
        "/api/v1/auth/register?invite_code=anything",
        json={
            "email": "both@example.com",
            "username": "both",
            "password": "securepassword123",
            "community": community,
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "REGISTRATION_INVITE_OR_COMMUNITY"

    async def _boom(seed_session, *args, **kwargs):
        # Aborts the transaction the way a failing query would, so the cleanup
        # has to roll back before it can delete anything.
        await seed_session.exec(text("SELECT * FROM does_not_exist_xyz"))

    with monkeypatch.context() as patched:
        patched.setattr(guilds_service, "seed_guild_content", _boom)
        response = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "seedfail@example.com",
                "username": "seedfail",
                "password": "securepassword123",
                "community": {"name": "Seed Fail"},
            },
        )
    assert response.status_code == 500
    assert response.json()["code"] == "UNABLE_TO_CREATE_USER"
    assert await addresses.account_holding(session, "seedfail@example.com") is None
    assert (await session.exec(select(Guild))).all() == []

    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "founder@example.com",
            "username": "founder",
            "password": "securepassword123",
            "community": community,
        },
    )
    assert response.status_code == 201
    held = (
        await session.exec(
            select(Guild, GuildMembership.role)
            .join(GuildMembership, GuildMembership.guild_id == Guild.id)
            .where(GuildMembership.user_id == response.json()["id"])
        )
    ).all()
    assert [(g.name, g.description, role) for g, role in held] == [
        ("Book Club", "Monthly reads", CommunityRole.superadmin)
    ]


def _register_born(client: AsyncClient, name: str, birthdate: date, country=None):
    return client.post(
        "/api/v1/auth/register",
        json={
            "email": f"{name}@example.com",
            "username": name,
            "password": "securepassword123",
            "birthdate": birthdate.isoformat(),
        },
        headers={"CF-IPCountry": country} if country else {},
    )


async def test_register_answers_the_age_question(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """A birthdate given at sign-up answers the directory's age question; under
    16 but old enough for an account where they are is recorded on the account
    rather than refusing it. Anyone under the minimum where they are gets no
    account, and where the country is not known the highest minimum applies. A
    deployment that checks no age asks for none."""
    monkeypatch.setattr(settings, "CLIENT_COUNTRY_HEADER", "CF-IPCountry")
    today = date.today()

    def register(name: str, birthdate: date):
        return _register_born(client, name, birthdate, "US")

    adult = await register("adult", date(today.year - 30, 1, 1))
    assert adult.status_code == 201
    assert adult.json()["age_confirmed_at"] is not None
    # The date is kept beside the answer, and only said to be there.
    assert adult.json()["birthdate_on_file"] is True
    assert str(today.year - 30) not in adult.text

    minor = await register("minor", date(today.year - 14, 1, 1))
    assert minor.status_code == 201
    assert minor.json()["age_confirmed_at"] is None
    assert minor.json()["age_below_minimum_at"] is not None
    assert minor.json()["birthdate_on_file"] is True

    # Two days on, so no time zone the suite runs in reads it as today.
    unborn = await register("unborn", today + timedelta(days=2))
    assert unborn.status_code == 422
    assert unborn.json()["code"] == "USER_AGE_INVALID_BIRTHDATE"

    # Under the US minimum, under the German one, no header, an unknown country.
    for name, years, country in (
        ("young-us", 12, "US"),
        ("young-de", 15, "DE"),
        ("young-none", 15, None),
        ("young-xx", 15, "XX"),
    ):
        response = await _register_born(
            client, name, date(today.year - years, 1, 1), country
        )
        assert (response.status_code, response.json()["code"]) == (
            403,
            "USER_AGE_BELOW_ACCOUNT_MINIMUM",
        ), name
        assert await addresses.account_holding(session, f"{name}@example.com") is None

    await rules.put(session, "community_directory_enabled", False)
    await rules.put(session, "community_age_gate_enabled", False)
    await session.commit()

    response = await _register_born(client, "young", date(today.year - 10, 1, 1))

    assert response.status_code == 201
    # Nothing is owed, so no birthdate screen stands in front of the app.
    no_date = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "nodate@example.com",
            "username": "nodate",
            "password": "securepassword123",
        },
    )
    assert no_date.json()["birthdate_on_file"] is False
    assert no_date.json()["birthdate_required"] is False


async def test_registering_after_the_first_account(
    client: AsyncClient, session: AsyncSession, monkeypatch, capfd
):
    """A held address is refused and no account is recorded. Signing up via an
    invite into a guild at its user cap is refused, the whole registration with
    it. With a captcha configured, the second and later account must send a
    token, and a valid one registers; with none configured no field is asked
    for, and the account is recorded as not the first."""
    from app.services import captcha as captcha_service
    from app.services.platform import guilds as guild_service
    from app.testing.factories import create_guild

    def _register(email: str, params=None, **extra):
        return client.post(
            "/api/v1/auth/register",
            params=params,
            json={
                "email": email,
                "username": email.split("@")[0],
                "password": "password1234",
                **extra,
            },
        )

    guild = await create_guild(session, name="Full Guild", max_users=1)
    seat = await create_user(session, email="reg-seat@example.com")
    # Minted while the seat is still free, redeemed after it is taken —
    # minting itself is capacity-gated, so the order here is the scenario.
    _invite, invite_code = await guild_service.create_guild_invite(
        session, guild_id=guild.id, created_by=seat.id, max_uses=5
    )
    await guild_service.ensure_membership(session, guild_id=guild.id, user_id=seat.id)
    await session.commit()
    capfd.readouterr()

    duplicate = await _register("reg-seat@example.com")
    assert duplicate.status_code == 400
    assert duplicate.json()["code"] == "EMAIL_ALREADY_REGISTERED"
    assert emitted(capfd, AuditEventType.USER_CREATED) == []

    full = await _register(
        "reg-newuser@example.com", params={"invite_code": invite_code}
    )
    assert full.status_code == 403
    assert full.json()["code"] == "COMMUNITY_USER_LIMIT_REACHED"

    async def _ok(*_args, **_kwargs):
        return None

    with captcha_switched_on():
        refused = await _register("needs-captcha@example.com")
        assert refused.status_code == 400
        assert refused.json()["code"] == "CAPTCHA_REQUIRED"

        with monkeypatch.context() as patched:
            patched.setattr(captcha_service, "verify_or_raise", _ok)
            good = await _register(
                "good-token@example.com", captcha_token="stub-valid-token"
            )
        assert good.status_code == 201

    monkeypatch.setattr(settings, "CAPTCHA_PROVIDER", None)
    monkeypatch.setattr(settings, "CAPTCHA_SITE_KEY", None)
    monkeypatch.setattr(settings, "CAPTCHA_SECRET_KEY", None)
    capfd.readouterr()
    response = await _register("no-captcha@example.com")
    assert response.status_code == 201
    rows = emitted(capfd, AuditEventType.USER_CREATED)
    assert [r["detail"]["first_user"] for r in rows] == [False]


async def test_register_with_a_bound_invite_joins_on_confirming(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """With mail on, the address is not proved at sign-up, so an invite bound
    to it waits: confirming the address joins the guild. The binding is still
    checked when the account is made. A letter an operator sends again
    replaces the first once it is delivered, and still carries the invite."""
    from app.models.platform.guild import GuildMembership
    from app.models.platform.user import UserRole
    from app.models.platform.user_token import UserTokenPurpose
    from app.services.platform import guilds as guild_service
    from app.services.platform import user_tokens
    from app.testing.factories import create_guild

    settings_row = await app_settings_service.get_app_settings(session)
    settings_row.smtp_host = "smtp.example.com"
    settings_row.smtp_from_address = "noreply@example.com"
    session.add(settings_row)
    letters: list[str] = []

    async def _capture(session_, user, token):
        letters.append(token)

    monkeypatch.setattr(email_service, "send_verification_email", _capture)
    admin = await create_user(session, email="bound-admin@example.com")
    guild = await create_guild(session, creator=admin)
    _invite, invite_code = await guild_service.create_guild_invite(
        session,
        guild_id=guild.id,
        created_by=admin.id,
        invitee_email="bound-invitee@example.com",
    )
    await session.commit()
    guild_id, code = guild.id, invite_code

    def _register(email: str, username: str):
        return client.post(
            f"/api/v1/auth/register?invite_code={code}",
            json={"email": email, "username": username, "password": "password1234"},
        )

    elsewhere = await _register("someone-else@example.com", "elsewhere")
    assert elsewhere.status_code == 400
    assert elsewhere.json()["code"] == "INVITE_EMAIL_MISMATCH"

    made = await _register("bound-invitee@example.com", "boundinvitee")
    assert made.status_code == 201, made.text
    user_id = made.json()["id"]

    async def _memberships() -> list[int]:
        session.expire_all()
        return list(
            (
                await session.exec(
                    select(GuildMembership.guild_id).where(
                        GuildMembership.user_id == user_id
                    )
                )
            ).all()
        )

    # Neither the invited guild nor one of its own until the address is proved.
    assert await _memberships() == []

    operator_headers = get_auth_headers(
        await create_user(session, role=UserRole.operator)
    )
    resend_path = f"/api/v1/operator/users/{user_id}/verification-email"

    async def _undelivered(session_, user, token):
        raise RuntimeError("Failed to send email")

    monkeypatch.setattr(email_service, "send_verification_email", _undelivered)
    failed = await client.post(resend_path, headers=operator_headers)
    assert failed.status_code == 502
    assert failed.json()["code"] == "SETTINGS_EMAIL_SEND_FAILED"
    assert await user_tokens.get_valid_token(
        session, token=letters[0], purpose=UserTokenPurpose.email_verification
    )

    monkeypatch.setattr(email_service, "send_verification_email", _capture)
    resent = await client.post(resend_path, headers=operator_headers)
    assert resent.status_code == 200, resent.text
    first, second = letters
    replaced = await client.post(
        "/api/v1/auth/verification/confirm", json={"token": first}
    )
    assert replaced.json()["code"] == "INVALID_OR_EXPIRED_TOKEN"

    confirmed = await client.post(
        "/api/v1/auth/verification/confirm", json={"token": second}
    )
    assert confirmed.status_code == 200, confirmed.text
    assert await _memberships() == [guild_id]
    assert await addresses.holds_address(
        session, user_id=user_id, email="bound-invitee@example.com"
    )
    again = await client.post(resend_path, headers=operator_headers)
    assert again.status_code == 409
    assert again.json()["code"] == "OPERATOR_NOTHING_TO_VERIFY"


async def test_closed_registration_says_nothing_about_the_address(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """Where registration needs an invite, a held address and a free one are
    refused the same way, with no invite or with a code no invite has: whether
    one is held is only told to somebody the deployment would register."""

    await rules.put(session, "public_registration_enabled", False)
    await session.commit()
    await create_user(session, email="held-closed@example.com")

    answers = []
    for params in ({}, {"invite_code": "no-such-invite"}):
        for email in ("held-closed@example.com", "free-closed@example.com"):
            response = await client.post(
                "/api/v1/auth/register",
                params=params,
                json={
                    "email": email,
                    "username": "closed",
                    "password": "password1234",
                },
            )
            answers.append((response.status_code, response.json()["code"]))

    assert answers == [(403, "REGISTRATION_REQUIRES_INVITE")] * 4


async def test_register_checks_the_password_and_timezone_it_is_given(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """A password under the 12-character floor is refused by the cheap local
    check, before any breach lookup. One that passes the floor but appears in
    the breach corpus is refused, the lookup receiving the plaintext so it can
    hash it and send only the prefix; a deployment that turns the check off
    accepts it, and a 12-character password passes the policy. A bogus IANA
    timezone is refused with the code the self-update path uses, and the
    browser's own zone is kept on the account, which starts in metric units when
    the zone is somewhere that uses them."""
    from app.services import hibp as hibp_module

    looked_up: list[str] = []

    async def _breached(password: str) -> bool:
        looked_up.append(password)
        return True

    monkeypatch.setattr(hibp_module, "is_password_breached", _breached)

    def _register(name: str, password: str, **extra):
        return client.post(
            "/api/v1/auth/register",
            json={
                "email": f"{name}@example.com",
                "username": name,
                "password": password,
                **extra,
            },
        )

    response = await _register("tooshort", "elevenchars")  # 11 chars
    assert response.status_code == 422
    assert response.json()["code"] == "PASSWORD_TOO_SHORT"
    assert looked_up == []

    response = await _register("breached", "long-enough-but-pwned")
    assert response.status_code == 422
    assert response.json()["code"] == "PASSWORD_BREACHED"
    assert looked_up == ["long-enough-but-pwned"]

    await rules.put(session, "breached_password_check_enabled", False)
    await session.commit()
    response = await _register("breached", "long-enough-but-pwned")
    assert response.status_code == 201, response.text
    response = await _register("ok-user", "twelve-chars")  # exactly 12 chars
    assert response.status_code == 201

    response = await _register("bad-tz", "password1234", timezone="Mars/Olympus_Mons")
    assert response.status_code == 400
    assert response.json()["code"] == "UNKNOWN_TIMEZONE"

    response = await _register(
        "tz-user", "password1234", timezone="America/Los_Angeles"
    )
    assert response.status_code == 201
    user = await session.get(User, response.json()["id"])
    assert user.timezone == "America/Los_Angeles"
    assert user.metric_units is False

    response = await _register("metric-user", "password1234", timezone="Europe/Berlin")
    assert response.status_code == 201
    user = await session.get(User, response.json()["id"])
    assert user.metric_units is True


async def test_login_success(client: AsyncClient, session: AsyncSession, capfd):
    """A sign-in, by an address however it is typed, mints the new-model
    access token: short-lived (AUTH_ACCESS_TTL), carrying the server-side
    session id and satisfied factors (sid/amr/sat), beside the rotating
    refresh cookie. It stamps the address it resolved through and is recorded
    with its method. A hash written before the password policy still signs in,
    since the policy applies only where a password is set; one written under
    weaker argon2 parameters signs in and is rewritten under the current ones,
    and the next sign-in verifies against the new hash."""
    import jwt as pyjwt
    from argon2 import PasswordHasher

    user = await create_user(session, email="login@example.com")
    user_id = user.id
    capfd.readouterr()

    response = await client.post(
        "/api/v1/auth/token",
        data={"username": "  LOGIN@EXAMPLE.COM ", "password": "testpassword123"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["token_type"] == "bearer"
    claims = pyjwt.decode(data["access_token"], options={"verify_signature": False})
    assert claims["amr"] == ["pwd"]
    assert claims["sat"] == []
    assert claims["sid"]
    assert response.cookies.get(REFRESH_COOKIE_NAME)
    set_cookies = response.headers.get_list("set-cookie")
    expected_age = f"Max-Age={settings.AUTH_ACCESS_TTL_MINUTES * 60}"
    assert any(
        c.startswith(f"{SESSION_COOKIE_NAME}=") and expected_age in c
        for c in set_cookies
    ), set_cookies

    rows = emitted(capfd, AuditEventType.AUTH_SIGNED_IN)
    assert [r["actor_user_id"] for r in rows] == [user_id]
    assert rows[0]["detail"] == {"method": "password"}
    session.expire_all()
    address = (
        await session.exec(select(UserEmail).where(UserEmail.user_id == user_id))
    ).one()
    assert address.last_login_at is not None
    assert rows[0]["tier"] == AuditEventType.AUTH_SIGNED_IN.tier

    short_password = "shortpw"  # 7 chars — would fail the policy if applied
    await create_user(
        session,
        email="legacy-short@example.com",
        hashed_password=get_password_hash(short_password),
        status=UserStatus.active,
        email_verified=True,
    )
    response = await _sign_in(client, "legacy-short@example.com", short_password)
    assert response.status_code == 200
    assert "access_token" in response.json()

    password = "outdated-parameters-password"
    outdated = PasswordHasher(time_cost=1, memory_cost=8192).hash(password)
    rehashed = await create_user(
        session,
        email="outdated@example.com",
        hashed_password=outdated,
        status=UserStatus.active,
        email_verified=True,
    )
    await session.refresh(rehashed)
    response = await _sign_in(client, "outdated@example.com", password)
    assert response.status_code == 200
    await session.refresh(rehashed)
    assert rehashed.hashed_password != outdated
    assert not PasswordHasher().check_needs_rehash(rehashed.hashed_password)
    response = await _sign_in(client, "outdated@example.com", password)
    assert response.status_code == 200


async def test_password_sign_in_refusals(
    client: AsyncClient, session: AsyncSession, capfd, monkeypatch
) -> None:
    """Known, unknown, and passwordless (SSO-only) accounts have one public
    refusal shape, from a browser and from the app alike, with no 500 from
    verifying against a missing hash. Each refusal is recorded against the
    account it was made against, with no actor, and the unknown one with no
    identity at all. A deactivated account is refused apart from a wrong
    password and recorded so; an unverified address cannot sign in. A sign-in
    is the session: where the store cannot be written the request says so
    rather than issuing a credential that cannot renew, and records nothing."""
    for origin in (None, APP_ORIGIN):
        endpoint = "app" if origin else "browser"
        known = await create_user(session, email=f"known-{endpoint}@example.com")
        # Built through the factory rather than by hand: an account is more
        # than its row now that addresses are resolved separately, and a test
        # that assembles one itself asserts against a shape it invented.
        sso = await create_user(
            session,
            email=f"sso-{endpoint}@example.com",
            hashed_password=None,
        )
        known_id, sso_id = known.id, sso.id
        capfd.readouterr()

        responses = [
            await client.post(
                "/api/v1/auth/token",
                data={"username": email, "password": "wrong-password"},
                headers=origin,
            )
            for email in (
                f"known-{endpoint}@example.com",
                f"missing-{endpoint}@example.com",
                f"sso-{endpoint}@example.com",
            )
        ]
        fingerprints = [
            (
                response.status_code,
                response.json()["code"],
                response.headers.get("set-cookie"),
            )
            for response in responses
        ]
        assert fingerprints == [
            (400, "INCORRECT_CREDENTIALS", None),
            (400, "INCORRECT_CREDENTIALS", None),
            (400, "INCORRECT_CREDENTIALS", None),
        ], endpoint
        rows = emitted(capfd, AuditEventType.AUTH_SIGN_IN_FAILED)
        assert [(r["actor_user_id"], r["target_user_id"]) for r in rows] == [
            (None, known_id),
            (None, None),
            (None, sso_id),
        ]
        assert rows[1]["target"] is None
        assert [r["detail"] for r in rows] == [
            {"method": "password", "reason": "bad_password"}
        ] * 3
        # A refusal changed nothing, so it is not a write.
        assert [r["is_write"] for r in rows] == [False] * 3

    inactive = await create_user(
        session, email="inactive@example.com", status=UserStatus.deactivated
    )
    inactive_id = inactive.id
    capfd.readouterr()
    response = await _sign_in(client, "inactive@example.com", "testpassword123")
    assert response.status_code == 400
    assert response.json()["code"] == "INACTIVE_USER"
    rows = emitted(capfd, AuditEventType.AUTH_SIGN_IN_FAILED)
    assert [(r["actor_user_id"], r["target_user_id"]) for r in rows] == [
        (None, inactive_id)
    ]
    assert rows[0]["detail"]["reason"] == "inactive"

    await create_user(
        session,
        email="unverified@example.com",
        hashed_password=get_password_hash("testpassword"),
        status=UserStatus.active,
        email_verified=False,
    )
    response = await _sign_in(client, "unverified@example.com", "testpassword")
    assert response.status_code == 400
    assert response.json()["code"] == "EMAIL_NOT_VERIFIED"

    _, password = await _make_login_user(session, "nostore@example.com")

    async def _boom(*args, **kwargs):
        raise RuntimeError("session store down")

    monkeypatch.setattr("app.services.auth.sessions.create_session", _boom)
    capfd.readouterr()
    resp = await _login(client, "nostore@example.com", password)
    assert resp.status_code == 503
    assert resp.json()["code"] == "SESSION_STORE_UNAVAILABLE"
    assert resp.cookies.get(REFRESH_COOKIE_NAME) is None
    assert SESSION_COOKIE_NAME not in resp.cookies
    assert emitted(capfd, AuditEventType.AUTH_SIGNED_IN) == []


@pytest.fixture
def two_per_address(client, monkeypatch):
    """The limiter on, with each address allowed two refusals and two letters.

    Narrow enough that each test stays inside the per-client route limits, so
    what it meets is the address allowance alone. Takes ``client`` for the
    reason ``rate_limit_of_one_per_minute`` does.
    """
    from limits import parse

    from app.core import rate_limit

    monkeypatch.setattr(rate_limit.limiter, "enabled", True)
    monkeypatch.setattr(rate_limit.SIGN_IN_FAILURES, "limit", parse("2/hour"))
    monkeypatch.setattr(rate_limit.MAIL_SENDS, "limit", parse("2/hour"))
    rate_limit.limiter.reset()
    yield
    rate_limit.limiter.reset()


async def _sign_in(client: AsyncClient, email: str, password: str) -> httpx2.Response:
    return await client.post(
        "/api/v1/auth/token", data={"username": email, "password": password}
    )


async def test_each_typed_address_has_its_own_allowance(
    client: AsyncClient, session: AsyncSession, two_per_address
) -> None:
    """An address out of refusals refuses even the right password, while
    another from the same client keeps its own allowance. The browser and the
    app draw on one allowance, and an address nobody holds runs out the same
    way as one somebody does. Everybody in an office signs in from one network
    address, so wrong passwords are counted by account and by address typed in,
    never by the network they came from. Signing in starts the count over, and
    so does lifting a lock by a reset or by support's unlock, whichever of the
    two counts was refusing. Letters are counted by the address typed in, held
    or not, and not by the client."""
    from app.models.platform.user import UserRole
    from app.models.platform.user_token import UserTokenPurpose
    from app.services.auth import sign_in_locks
    from app.services.platform import user_tokens

    async def _account(email: str):
        return await create_user(
            session,
            email=email,
            hashed_password=get_password_hash("right-password"),
            status=UserStatus.active,
            email_verified=True,
        )

    for email in ("held@example.com", "other@example.com", "typo@example.com"):
        await _account(email)

    assert (await _sign_in(client, "held@example.com", "wrong")).status_code == 400
    assert (await _sign_in(client, "held@example.com", "wrong")).status_code == 400
    refused = await _sign_in(client, "held@example.com", "right-password")
    assert refused.status_code == 429
    assert refused.json()["code"] == "SIGN_IN_LOCKED"
    other = await _sign_in(client, "other@example.com", "right-password")
    assert other.status_code == 200

    await _sign_in(client, "Nobody@Example.com ", "wrong")
    await _sign_in(client, "nobody@example.com", "wrong")
    response = await client.post(
        "/api/v1/auth/token",
        data={"username": "nobody@example.com", "password": "wrong"},
        headers=APP_ORIGIN,
    )
    assert response.status_code == 429
    assert response.json()["code"] == "SIGN_IN_LOCKED"

    for n in range(6):
        response = await _sign_in(client, f"person{n}@example.com", "wrong")
        assert response.status_code == 400, response.text
        app_response = await client.post(
            "/api/v1/auth/token",
            data={"username": f"phone{n}@example.com", "password": "wrong"},
            headers=APP_ORIGIN,
        )
        assert app_response.status_code == 400, app_response.text

    for password, status in (
        ("wrong", 400),
        ("right-password", 200),
        ("wrong", 400),
        ("right-password", 200),
    ):
        response = await _sign_in(client, "typo@example.com", password)
        assert response.status_code == status, password

    for recovery in ("reset", "support"):
        user = await _account(f"{recovery.capitalize()}@Example.com")
        user_id = user.id
        for _ in range(2):
            await _sign_in(client, f"{recovery}@example.com", "wrong")
        for _ in range(sign_in_locks.LOCK_AFTER_FAILURES):
            await sign_in_locks.record_failure(session, user_id)
        await session.commit()
        locked = await _sign_in(client, f"{recovery}@example.com", "right-password")
        assert locked.status_code == 429, recovery

        if recovery == "reset":
            password = "brand-new-secret-123"
            reset_token = await user_tokens.create_token(
                session, user_id=user_id, purpose=UserTokenPurpose.password_reset
            )
            lifted = await client.post(
                "/api/v1/auth/password/reset",
                json={"token": reset_token, "password": password},
            )
        else:
            password = "right-password"
            support = await create_user(session, role=UserRole.support)
            lifted = await client.delete(
                f"/api/v1/operator/users/{user_id}/sign-in-lock",
                headers=get_auth_headers(support),
            )
        assert lifted.status_code == 200, lifted.text
        signed_in = await _sign_in(client, f"{recovery}@example.com", password)
        assert signed_in.status_code == 200, signed_in.text

    row = await app_settings_service.get_app_settings(session)
    row.smtp_host = "smtp.example.com"
    row.smtp_from_address = "noreply@example.com"
    session.add(row)
    await session.commit()

    async def _forgot(email: str) -> httpx2.Response:
        return await client.post("/api/v1/auth/password/forgot", json={"email": email})

    for _ in range(2):
        assert (await _forgot("Nobody@Example.com")).status_code == 200
    refused = await _forgot("nobody@example.com")
    assert refused.status_code == 429
    assert refused.json()["code"] == "RATE_LIMITED"
    assert (await _forgot("somebody-else@example.com")).status_code == 200


async def test_five_wrong_passwords_lock_the_account(
    client: AsyncClient, session: AsyncSession
) -> None:
    """Counted by account whatever the client, so with the per-client limits
    off (as the suite runs) the account lock is what refuses. A reset from the
    emailed link ends the lock at once."""
    from app.models.platform.user_token import UserTokenPurpose
    from app.services.platform import user_tokens

    user = await create_user(
        session,
        email="five@example.com",
        hashed_password=get_password_hash("right-password"),
        status=UserStatus.active,
        email_verified=True,
    )
    user_id = user.id
    for _ in range(5):
        assert (await _sign_in(client, "five@example.com", "wrong")).status_code == 400

    refused = await _sign_in(client, "five@example.com", "right-password")
    assert refused.status_code == 429
    assert refused.json()["code"] == "SIGN_IN_LOCKED"

    app_refused = await client.post(
        "/api/v1/auth/token",
        data={"username": "five@example.com", "password": "right-password"},
        headers=APP_ORIGIN,
    )
    assert app_refused.status_code == 429

    reset_token = await user_tokens.create_token(
        session, user_id=user_id, purpose=UserTokenPurpose.password_reset
    )
    reset = await client.post(
        "/api/v1/auth/password/reset",
        json={"token": reset_token, "password": "brand-new-secret-123"},
    )
    assert reset.status_code == 200, reset.text
    signed_in = await _sign_in(client, "five@example.com", "brand-new-secret-123")
    assert signed_in.status_code == 200, signed_in.text


async def test_the_session_path_takes_only_a_live_access_token(
    client: AsyncClient, session: AsyncSession
):
    """A current access token authenticates. A garbage one and an expired one
    (the common case when the lifetime elapses mid-session) are 401 with a
    Bearer challenge, not 403: the SPA's 401 interceptor relies on it to send
    an expired session to /welcome. A scoped upload token carries a different
    audience and is never a session credential, and a token issued before a
    token_version bump (a sign-out everywhere, a password change) is 401."""
    user = await create_user(session)
    token = get_auth_token(user)

    response = await client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    assert response.json()["id"] == user.id

    expired = get_auth_token(user, expires_in=timedelta(seconds=-1))
    for credential in ("not.a.valid.jwt", expired):
        response = await client.get(
            "/api/v1/me", headers={"Authorization": f"Bearer {credential}"}
        )
        assert response.status_code == 401, credential
        assert response.headers.get("WWW-Authenticate") == "Bearer", credential

    upload_token, _ = create_upload_token(user_id=user.id)
    response = await client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {upload_token}"}
    )
    assert response.status_code == 401

    # Bumped out-of-band, as a sign-out in another tab would.
    user.token_version += 1
    session.add(user)
    await session.commit()
    response = await client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 401


async def test_upload_token_copies_what_the_session_satisfied(
    client: AsyncClient, session: AsyncSession
):
    """POST /auth/upload-token mirrors the minting session's ``sat`` claim into
    the scoped token, so native media loads and the collaboration handover pass
    a policy-gated guild exactly when the session itself would — and a session
    that satisfied none mints an empty (fail-closed) set. It copies the
    second-factor markers the same way, narrowed to the ones a rule can be
    written against, so ``pwd`` and the provider's own vocabulary stay out."""
    user = await create_user(session)

    async def _upload_token(**claims):
        response = await client.post(
            "/api/v1/auth/upload-token",
            headers={"Authorization": "Bearer " + get_auth_token(user, **claims)},
        )
        assert response.status_code == 200, response.text
        return verify_upload_token(response.json()["upload_token"])

    upload = await _upload_token(
        satisfied_providers=[7, 3],
        asserted_claims={7: {"hd": ["acme.com"]}},
        amr=["oidc:corp"],
    )
    assert upload.satisfied == frozenset({3, 7})
    # And what those providers asserted, so a community narrowing one reads
    # this token the way it reads that session.
    assert upload.claims == {"7": {"hd": ["acme.com"]}}

    # A session that satisfied no provider hands the upload token an empty set
    # rather than leaving the claim off.
    upload = await _upload_token()
    assert upload.satisfied == frozenset()
    assert upload.claims == {}

    assert (await _upload_token(amr=["pwd", "otp", "mfa"])).markers == {"mfa"}
    assert (await _upload_token(amr=["pwd", "hwk", "mfa"])).markers == {"hwk", "mfa"}
    assert (await _upload_token(amr=["pwd"])).markers == frozenset()


async def test_logout_ends_only_the_signing_out_session(
    client: AsyncClient, session: AsyncSession, capfd
):
    """Signing out is per device, and recorded. ``token_version`` is the
    account-wide switch, so a sign-out leaves it alone and the access token
    every other device holds keeps working; the response expires the session
    cookie so a browser using HttpOnly cookie auth forgets the session. Of two
    sign-ins on one account, the one that signs out can no longer renew and
    the other still can."""
    user, password = await _make_login_user(session, "twodevices@example.com")
    user_id = user.id
    initial_version = user.token_version
    another_device = get_auth_token(user)
    capfd.readouterr()

    response = await client.post("/api/v1/auth/logout", headers=get_auth_headers(user))
    assert response.status_code == 204
    rows = emitted(capfd, AuditEventType.AUTH_SIGNED_OUT)
    assert [r["actor_user_id"] for r in rows] == [user_id]
    set_cookie = response.headers.get("set-cookie", "")
    assert "session_token=" in set_cookie
    # Starlette's delete_cookie sets Max-Age=0 and an expires in the past.
    assert "Max-Age=0" in set_cookie or "1970" in set_cookie
    await session.refresh(user)
    assert user.token_version == initial_version
    elsewhere = await client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {another_device}"}
    )
    assert elsewhere.status_code == 200

    client.cookies.clear()
    first = await _login(client, "twodevices@example.com", password)
    elsewhere = first.cookies.get("refresh_token")
    client.cookies.clear()
    second = await _login(client, "twodevices@example.com", password)
    signing_out = second.cookies.get("refresh_token")

    logout = await client.post("/api/v1/auth/logout")
    assert logout.status_code == 204

    client.cookies.clear()
    client.cookies.set("refresh_token", elsewhere, path="/api/v1/auth")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 200

    client.cookies.clear()
    client.cookies.set("refresh_token", signing_out, path="/api/v1/auth")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401


async def test_logout_ends_the_refresh_token_it_is_handed(
    client: AsyncClient, session: AsyncSession
):
    """A native client keeps its refresh token in secure storage and has no
    cookie to send, so it names the session it is ending in the body; the
    body names the caller's own session or nothing at all. A client whose
    access token has run out, or that sends none, signs out with the refresh
    token it holds: that session stops renewing and the account's other
    sign-ins keep renewing."""
    user, password = await _make_login_user(session, "logout@example.com")

    async def _refresh_token() -> str:
        client.cookies.clear()
        login = await _login(client, "logout@example.com", password)
        token = login.cookies.get("refresh_token")
        client.cookies.clear()
        return token

    async def _renews(token: str) -> bool:
        client.cookies.clear()
        client.cookies.set("refresh_token", token, path="/api/v1/auth")
        response = await client.post("/api/v1/auth/refresh")
        assert response.status_code in (200, 401), response.text
        return response.status_code == 200

    presented = await _refresh_token()
    logout = await client.post(
        "/api/v1/auth/logout",
        headers=get_auth_headers(user),
        json={"refresh_token": presented},
    )
    assert logout.status_code == 204
    assert not await _renews(presented)

    bystander = await _refresh_token()
    other = await create_user(session)
    logout = await client.post(
        "/api/v1/auth/logout",
        headers=get_auth_headers(other),
        json={"refresh_token": bystander},
    )
    assert logout.status_code == 204
    assert await _renews(bystander)

    captured = await _refresh_token()
    expired = get_auth_token(user, expires_in=timedelta(seconds=-1))
    client.cookies.set("refresh_token", captured, path="/api/v1/auth")
    logout = await client.post(
        "/api/v1/auth/logout", headers={"Authorization": f"Bearer {expired}"}
    )
    assert logout.status_code == 204
    assert not await _renews(captured)

    elsewhere = await _refresh_token()
    signing_out = await _refresh_token()
    logout = await client.post(
        "/api/v1/auth/logout", json={"refresh_token": signing_out}
    )
    assert logout.status_code == 204
    assert not await _renews(signing_out)
    assert await _renews(elsewhere)


# --- OIDC login/callback (relying-party flow) --------------------------------
#
# End-to-end against a fake IdP: real signed id_tokens, real discovery/JWKS/
# token/userinfo endpoints behind an httpx2.MockTransport, the real settings→
# provider reconcile, and the real identity-resolution ladder underneath.


def _wire_fake_idp(monkeypatch, idp: FakeIdp) -> None:
    """Point the (single) provider-client builder at the fake IdP's transport.

    Same client configuration the real builder derives from the resolved
    registry row, but every OIDC HTTP call (discovery, JWKS, token, userinfo)
    is routed through the fake — skipping the module-level discovery/JWKS
    caches keeps tests isolated from each other.
    """
    from app.services.auth import provider_registry

    async def _builder(system_session, row):
        return OidcProvider(
            OidcClientConfig(
                issuer=row.issuer,
                client_id=row.client_id,
                redirect_uri=provider_registry.provider_callback_url(row.slug),
                client_secret="s3cret",
                scopes=row.scopes or "openid",
                provider_slug=row.slug,
            ),
            client_factory=idp.client_factory(),
        )

    monkeypatch.setattr(provider_registry, "build_oidc_provider", _builder)


async def _enable_platform_oidc(
    session: AsyncSession,
    *,
    allow_jit: bool = True,
    email_domains: tuple[str, ...] = (),
    **overrides,
) -> None:
    """Configure a live platform OIDC provider — a registry row with the
    platform slug plus its client secret (the row is the source of truth).
    It makes accounts and speaks for ``email_domains``, as its operator would
    set it, unless a test says otherwise."""
    from app.models.platform.auth_provider_domain import AuthProviderDomain
    from app.services.auth.platform_provider import (
        get_platform_provider,
        upsert_platform_provider,
    )

    values = {
        "enabled": True,
        "issuer": OIDC_ISSUER,
        "client_id": OIDC_CLIENT_ID,
        "client_secret": "s3cret",
        "scopes": ["openid", "email", "profile"],
        "provider_name": "Test IdP",
    }
    values.update(overrides)
    await upsert_platform_provider(session, **values)
    row = await get_platform_provider(session)
    assert row is not None
    row.allow_jit = allow_jit
    session.add(row)
    session.add_all(
        AuthProviderDomain(domain=domain, provider_id=row.id)
        for domain in email_domains
    )
    await session.commit()


async def _begin_login(
    client: AsyncClient, login_params: dict | None = None
) -> tuple[str, str]:
    """GET /oidc/login and return the (state, nonce) sent to the IdP."""
    response = await client.get(
        "/api/v1/auth/oidc/login", params=login_params or {}, follow_redirects=False
    )
    assert response.status_code in (302, 307)
    location = response.headers["location"]
    assert location.startswith(f"{OIDC_ISSUER}/authorize?")
    query = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
    return query["state"], query["nonce"]


async def _run_oidc_flow(
    client: AsyncClient,
    idp: FakeIdp,
    *,
    id_token_claims: dict | None = None,
    login_params: dict | None = None,
):
    """The full login → IdP → callback round trip; returns the callback response."""
    state, nonce = await _begin_login(client, login_params)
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
        "/api/v1/auth/oidc/callback",
        params={"code": "code-1", "state": state},
        follow_redirects=False,
    )


async def _federated_identities(session: AsyncSession) -> list[FederatedIdentity]:
    return list((await session.exec(select(FederatedIdentity))).all())


async def test_a_login_begins_only_at_a_ready_provider(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """With nothing configured the login 404s, the callback (which resolves its
    provider the same way) 404s too, and the listing offers none.
    Configuration is the whole of what an operator-global login needs: the
    flow then sends the browser to the IdP with PKCE. A discovery document
    whose authorization endpoint is missing, or is not https, is never used as
    a redirect target (CodeQL py/url-redirection). /auth/providers lists the
    platform provider plus the login-ready registry rows and only those; a
    slug with no row, or a row that is disabled or missing its client config,
    begins no login."""
    response = await client.get("/api/v1/auth/oidc/login", follow_redirects=False)
    assert response.status_code == 404
    assert response.json()["code"] == "OIDC_NOT_ENABLED"
    response = await client.get(
        "/api/v1/auth/oidc/callback",
        params={"code": "c", "state": "s"},
        follow_redirects=False,
    )
    assert response.status_code == 404
    response = await client.get("/api/v1/auth/providers")
    assert response.json()["providers"] == []

    await _enable_platform_oidc(session)
    _wire_fake_idp(monkeypatch, FakeIdp())
    response = await client.get("/api/v1/auth/oidc/login", follow_redirects=False)
    assert response.status_code in (302, 307)
    location = response.headers["location"]
    assert location.startswith(f"{OIDC_ISSUER}/authorize?")
    query = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
    assert query["client_id"] == OIDC_CLIENT_ID
    assert query["response_type"] == "code"
    assert query["code_challenge_method"] == "S256"
    assert query["nonce"]
    assert query["state"]

    for endpoint in ("http://evil.example.com/auth", None):
        idp = FakeIdp()
        if endpoint is None:
            del idp.discovery_doc["authorization_endpoint"]
        else:
            idp.discovery_doc["authorization_endpoint"] = endpoint
        _wire_fake_idp(monkeypatch, idp)
        response = await client.get("/api/v1/auth/oidc/login", follow_redirects=False)
        assert response.status_code == 500, endpoint
        assert response.json()["code"] == "OIDC_METADATA_INCOMPLETE"

    await create_auth_provider(session, slug="corp", display_name="Corp SSO")
    await create_auth_provider(session, slug="off", enabled=False)
    await create_auth_provider(session, slug="bare", issuer=None)
    response = await client.get("/api/v1/auth/providers")
    assert response.status_code == 200
    providers = response.json()["providers"]
    assert [(p["slug"], p["login_url"]) for p in providers] == [
        ("oidc", "/api/v1/auth/oidc/login"),
        ("corp", "/api/v1/auth/corp/login"),
    ]
    assert providers[0]["display_name"] == "Test IdP"
    assert providers[1]["kind"] == "oidc"
    # Registry ids ride along — the guild auth-policy picker stores them.
    corp_row = (
        await session.exec(select(AuthProvider).where(AuthProvider.slug == "corp"))
    ).one()
    assert providers[1]["id"] == corp_row.id

    for slug in ("nope", "off", "bare"):
        response = await client.get(
            f"/api/v1/auth/{slug}/login", follow_redirects=False
        )
        assert response.status_code == 404, slug
        assert response.json()["code"] == "OIDC_NOT_ENABLED"


async def _account_by_email(session: AsyncSession, email: str) -> User | None:
    return (
        await session.exec(
            select(User)
            .join(UserEmail, UserEmail.user_id == User.id)
            .where(UserEmail.email_hash == hash_email(email))
        )
    ).one_or_none()


async def test_oidc_callback_provisions_new_user_and_sets_cookie(
    client: AsyncClient, session: AsyncSession, monkeypatch, capfd
):
    """Happy path: a verified id_token provisions the unknown user, links the
    federated identity, opens a server-side session recording which provider
    satisfied the login (amr/sat), and issues the web session cookie minted
    from it plus the rotating refresh cookie, which rotates into an access
    token that authenticates. An IdP that asserts nothing about the
    authentication records none of it and the token carries no ``satd``. The
    arrival is recorded once, against the provider, and a second sign-in
    creates nobody. A callback whose session cannot be stored goes back to the
    app with a code rather than a credential that cannot renew."""
    import jwt as pyjwt

    await _enable_platform_oidc(session, email_domains=("example.com",))
    idp = FakeIdp()
    _wire_fake_idp(monkeypatch, idp)
    claims = {"email": "new@example.com", "username": "new", "email_verified": True}
    capfd.readouterr()

    response = await _run_oidc_flow(client, idp, id_token_claims=claims)
    assert response.status_code in (302, 307)
    assert response.headers["location"].endswith("/oidc/callback")
    assert SESSION_COOKIE_NAME in response.cookies
    assert response.cookies.get(REFRESH_COOKIE_NAME)

    events = emitted(capfd)
    rows = [r for r in events if r["event_type"] == AuditEventType.USER_CREATED]
    signed_in = [r for r in events if r["event_type"] == AuditEventType.AUTH_SIGNED_IN]
    provider = (
        await session.exec(
            select(AuthProvider).where(AuthProvider.slug == PLATFORM_OIDC_SLUG)
        )
    ).one()
    user = await _account_by_email(session, "new@example.com")
    assert user is not None
    assert [(r["actor_user_id"], r["target_user_id"]) for r in rows] == [
        (user.id, user.id)
    ]
    assert rows[0]["detail"] == {"via": "sso", "provider_id": provider.id}
    assert [(r["actor_user_id"], r["detail"]) for r in signed_in] == [
        (user.id, {"method": "oidc", "provider": PLATFORM_OIDC_SLUG, "step_up": False})
    ]
    assert "new@example.com" not in json.dumps(rows[0])

    assert await addresses.has_proven_address(session, user_id=user.id)
    # SSO-only account: no password hash — the identity link carries the
    # subject, sync stamp, and (companion) refresh token.
    assert user.hashed_password is None
    identities = await _federated_identities(session)
    assert [(i.user_id, i.subject) for i in identities] == [(user.id, "idp-subject-1")]
    identity = identities[0]
    assert identity.last_synced_at is not None
    secret = await session.get(FederatedIdentitySecret, identity.id)
    assert secret is not None
    assert decrypt_token(secret.refresh_token_encrypted) == "rt-1"

    auth_session = (
        await session.exec(select(AuthSession).where(AuthSession.user_id == user.id))
    ).one()
    assert auth_session.amr == [f"oidc:{PLATFORM_OIDC_SLUG}"]
    assert auth_session.satisfied_providers == [provider.id]
    assert auth_session.provider_auth == {}
    token_claims = pyjwt.decode(
        response.cookies[SESSION_COOKIE_NAME], options={"verify_signature": False}
    )
    assert token_claims["sid"] == str(auth_session.id)
    assert token_claims["amr"] == [f"oidc:{PLATFORM_OIDC_SLUG}"]
    assert token_claims["sat"] == [provider.id]
    assert "satd" not in token_claims

    resp = await client.post("/api/v1/auth/refresh")
    assert resp.status_code == 200
    me = await client.get(
        "/api/v1/me",
        headers={"Authorization": f"Bearer {resp.json()['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["email"] == "new@example.com"

    again = await _run_oidc_flow(client, idp, id_token_claims=claims)
    assert again.status_code in (302, 307)
    assert emitted(capfd, AuditEventType.USER_CREATED) == []
    assert len(await _federated_identities(session)) == 1

    async def _boom(*args, **kwargs):
        raise RuntimeError("session store down")

    monkeypatch.setattr("app.services.auth.sessions.create_session", _boom)
    client.cookies.clear()
    response = await _run_oidc_flow(
        client,
        idp,
        id_token_claims={
            "sub": "idp-subject-nostore",
            "email": "sso-nostore@example.com",
            "username": "sso-nostore",
            "email_verified": True,
        },
    )
    assert response.status_code in (302, 307)
    assert "error=OIDC_SESSION_STORE_UNAVAILABLE" in response.headers["location"]
    assert response.cookies.get(REFRESH_COOKIE_NAME) is None
    assert SESSION_COOKIE_NAME not in response.cookies
    nostore = await _account_by_email(session, "sso-nostore@example.com")
    assert nostore is not None
    rows = (
        await session.exec(select(AuthSession).where(AuthSession.user_id == nostore.id))
    ).all()
    assert rows == []


async def test_an_oidc_sign_in_keeps_what_the_idp_said_about_it(
    client: AsyncClient, session: AsyncSession, monkeypatch, capfd
):
    """The id_token's own account of the authentication — which methods, which
    context class, when — is kept against the provider that performed it.

    Its own vocabulary joins the session's ``amr`` too; the markers a rule
    reads (``mfa``, ``hwk``, ``swk``) do so only where the operator has said
    this provider's word counts. The sign-in's audit record carries what the
    provider named. Once the operator says it reports a second factor
    honestly, the marker it names reaches the session."""
    import jwt as pyjwt

    await _enable_platform_oidc(session)
    idp = FakeIdp()
    _wire_fake_idp(monkeypatch, idp)
    capfd.readouterr()

    response = await _run_oidc_flow(
        client,
        idp,
        id_token_claims={
            "email": "sso-assurance@example.com",
            "username": "sso-assurance",
            "email_verified": True,
            "amr": ["pwd", "mfa"],
            "acr": "phr",
            "auth_time": 1757600000,
        },
    )
    assert response.status_code in (302, 307)
    rows = emitted(capfd, AuditEventType.AUTH_SIGNED_IN)
    assert [r["detail"] for r in rows] == [
        {
            "method": "oidc",
            "provider": PLATFORM_OIDC_SLUG,
            "step_up": False,
            "auth_time": 1757600000,
            "amr": ["pwd", "mfa"],
            "acr": "phr",
        }
    ]

    provider = (
        await session.exec(
            select(AuthProvider).where(AuthProvider.slug == PLATFORM_OIDC_SLUG)
        )
    ).one()
    user = await _account_by_email(session, "sso-assurance@example.com")
    assert user is not None
    auth_session = (
        await session.exec(select(AuthSession).where(AuthSession.user_id == user.id))
    ).one()
    assert auth_session.provider_auth == {
        str(provider.id): {
            "auth_time": 1757600000,
            "amr": ["pwd", "mfa"],
            "acr": "phr",
        }
    }
    # The session gains the provider's own vocabulary and the marker naming
    # it — but not ``mfa``, which this provider has not been said to be worth
    # reading for. The record above keeps it either way.
    assert auth_session.amr == [f"oidc:{PLATFORM_OIDC_SLUG}", "pwd"]
    claims = pyjwt.decode(
        response.cookies[SESSION_COOKIE_NAME], options={"verify_signature": False}
    )
    assert claims["satd"] == auth_session.provider_auth

    provider.asserts_second_factor = True
    session.add(provider)
    await session.commit()
    client.cookies.clear()
    response = await _run_oidc_flow(
        client,
        idp,
        id_token_claims={
            "sub": "idp-subject-counted",
            "email": "sso-counted@example.com",
            "username": "sso-counted",
            "email_verified": True,
            "amr": ["pwd", "mfa"],
        },
    )
    assert response.status_code in (302, 307)
    counted = await _account_by_email(session, "sso-counted@example.com")
    assert counted is not None
    auth_session = (
        await session.exec(select(AuthSession).where(AuthSession.user_id == counted.id))
    ).one()
    assert auth_session.amr == ["mfa", f"oidc:{PLATFORM_OIDC_SLUG}", "pwd"]


async def test_oidc_next_returns_browser_only_to_a_page_of_the_app(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """A validated ``next`` path given to /login rides the flow and comes back
    on the frontend callback redirect, so a step-up returns the browser to the
    page it interrupted. Only a rooted relative path is carried: absolute URLs,
    protocol-relative forms, and unrooted strings never set the cookie — and
    such a cookie is dropped at the callback rather than echoed."""
    await _enable_platform_oidc(session)
    idp = FakeIdp()
    _wire_fake_idp(monkeypatch, idp)
    claims = {
        "email": "stepup@example.com",
        "username": "stepup",
        "email_verified": True,
    }

    response = await _run_oidc_flow(
        client, idp, id_token_claims=claims, login_params={"next": "/c/5/projects/3"}
    )
    assert response.status_code in (302, 307)
    assert response.headers["location"].endswith(
        "/oidc/callback?next=%2Fc%2F5%2Fprojects%2F3"
    )

    for bad in ("https://evil.example/x", "//evil.example", "relative", "/a\\b"):
        response = await client.get(
            "/api/v1/auth/oidc/login",
            params={"next": bad},
            follow_redirects=False,
        )
        assert response.status_code in (302, 307)
        assert "oidc_next" not in response.cookies, bad

    # Cookie changed between login and callback: the callback re-validates
    # and redirects without any next parameter.
    client.cookies.clear()
    client.cookies.set("oidc_next", "https://evil.example/x")
    response = await _run_oidc_flow(client, idp, id_token_claims=claims)
    assert response.headers["location"].endswith("/oidc/callback")


async def test_oidc_callback_refuses_a_flow_it_did_not_begin(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """A state begun with one provider does not complete against another: the
    state carries the slug it was minted for. An unknown state is refused, and
    so is a genuine one presented by a browser other than the one the sign-in
    began in. An id_token signed by a key outside the provider's JWKS never
    becomes a session, which proves signature verification is live."""
    await _enable_platform_oidc(session)
    await create_auth_provider(session, slug="corp")
    idp = FakeIdp()
    _wire_fake_idp(monkeypatch, idp)

    state, _nonce = await _begin_login(client)  # begun with the platform slug
    response = await client.get(
        "/api/v1/auth/corp/callback",
        params={"code": "code-1", "state": state},
        follow_redirects=False,
    )
    assert response.status_code in (302, 307)
    assert "invalid_state" in response.headers["location"]
    assert "session_token" not in response.cookies

    genuine, _nonce = await _begin_login(client)
    client.cookies.clear()
    for state in ("forged", genuine):
        response = await client.get(
            "/api/v1/auth/oidc/callback",
            params={"code": "code-1", "state": state},
            follow_redirects=False,
        )
        assert response.status_code in (302, 307)
        assert "invalid_state" in response.headers["location"], state
        assert "session_token" not in response.cookies

    response = await _run_oidc_flow(client, idp, id_token_claims={"priv": OTHER_KEY})
    assert response.status_code in (302, 307)
    assert "id_token_rejected" in response.headers["location"]
    assert "session_token" not in response.cookies
    assert await _federated_identities(session) == []


async def test_row_provider_full_login_flow(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """End-to-end against a registry-managed provider row: begin at the
    per-slug login URL, complete at its callback, and the provisioned identity
    and session belong to THAT provider (not the platform one)."""
    await _enable_platform_oidc(session)
    row = await create_auth_provider(session, slug="corp")
    idp = FakeIdp()
    _wire_fake_idp(monkeypatch, idp)

    begin = await client.get("/api/v1/auth/corp/login", follow_redirects=False)
    assert begin.status_code in (302, 307)
    location = begin.headers["location"]
    assert location.startswith(f"{OIDC_ISSUER}/authorize?")
    query = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
    assert query["redirect_uri"].endswith("/api/v1/auth/corp/callback")

    idp.token_response = httpx2.Response(
        200,
        json={
            "access_token": "at-corp",
            "refresh_token": "rt-corp",
            "id_token": mint_id_token(
                nonce=query["nonce"],
                email="corp-user@example.com",
                email_verified=True,
            ),
            "token_type": "Bearer",
        },
    )
    response = await client.get(
        "/api/v1/auth/corp/callback",
        params={"code": "code-corp", "state": query["state"]},
        follow_redirects=False,
    )
    assert response.status_code in (302, 307)
    assert SESSION_COOKIE_NAME in response.cookies

    user = (
        await session.exec(
            select(User)
            .join(UserEmail, UserEmail.user_id == User.id)
            .where(UserEmail.email_hash == hash_email("corp-user@example.com"))
        )
    ).one()
    identity = (
        await session.exec(
            select(FederatedIdentity).where(FederatedIdentity.user_id == user.id)
        )
    ).one()
    assert identity.provider_id == row.id
    auth_session = (
        await session.exec(select(AuthSession).where(AuthSession.user_id == user.id))
    ).one()
    assert auth_session.amr == ["oidc:corp"]
    assert auth_session.satisfied_providers == [row.id]


async def test_oidc_callback_refuses_accounts_it_may_not_open(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """An OIDC login does not link to or sign into a pre-existing local account
    unless the provider proves the matching address: ``email_verified is True``
    on a domain listed for it. A false claim, an absent one (e.g. Azure AD) and
    a true one on a domain nobody listed are all refused, and the account is
    not promoted to verified. A deactivated account is refused. A new account
    is made only where the provider's own switch says so: the deployment's
    sign-up switches have no say."""
    existing = await create_user(
        session,
        email="victim@example.com",
        email_verified=False,
    )
    existing_id = existing.id
    gone = await create_user(session, email="gone@example.com")
    gone.status = UserStatus.deactivated
    session.add(gone)
    await session.commit()
    await _enable_platform_oidc(session, allow_jit=False)
    idp = FakeIdp()
    _wire_fake_idp(monkeypatch, idp)

    for verified_claim in (False, None, True):
        claims = {"email": "victim@example.com", "name": "Attacker"}
        if verified_claim is not None:
            claims["email_verified"] = verified_claim
        response = await _run_oidc_flow(client, idp, id_token_claims=claims)
        assert response.status_code in (302, 307)
        location = response.headers["location"]
        assert OidcMessages.EMAIL_LINK_NOT_TRUSTED in location, claims
        # No session was issued and no link was written.
        assert "session_token" not in response.cookies
        assert await _federated_identities(session) == []
    assert not await addresses.has_proven_address(session, user_id=existing_id)

    response = await _run_oidc_flow(
        client,
        idp,
        id_token_claims={"email": "gone@example.com", "email_verified": True},
    )
    assert response.status_code in (302, 307)
    assert OidcMessages.ACCOUNT_INACTIVE in response.headers["location"]
    assert "session_token" not in response.cookies
    assert await _federated_identities(session) == []

    response = await _run_oidc_flow(
        client, idp, id_token_claims={"email": "brandnew@example.com"}
    )
    assert response.status_code in (302, 307)
    assert OidcMessages.REGISTRATION_DISABLED in response.headers["location"]
    assert "session_token" not in response.cookies
    assert await _account_by_email(session, "brandnew@example.com") is None

    await rules.put(session, "public_registration_enabled", False)
    await rules.put(session, "community_creation_enabled", False)
    row = await get_platform_provider(session)
    assert row is not None
    row.allow_jit = True
    session.add(row)
    await session.commit()
    response = await _run_oidc_flow(
        client, idp, id_token_claims={"email": "brandnew@example.com"}
    )
    assert SESSION_COOKIE_NAME in response.cookies
    assert await _account_by_email(session, "brandnew@example.com") is not None


async def test_oidc_callback_links_existing_account_when_email_verified(
    client: AsyncClient, session: AsyncSession, monkeypatch, capfd
):
    """A matching email with ``email_verified=true`` logs into the existing
    account and writes the (provider, subject) link so later logins resolve
    by subject. The claim is recorded and its holder told. Where the account
    had not proved the address, the provider's word is its first proof, what
    the account held before it is retired, and the account's open connections
    are rechecked once that commits."""
    from app.db import post_commit
    from app.models.platform.mfa_recovery_code import MfaRecoveryCode
    from app.models.platform.user_passkey import UserPasskey
    from app.services import content_sockets
    from app.services.auth import totp as totp_service

    rechecked: list[int] = []

    async def _recheck(user_id: int) -> None:
        rechecked.append(user_id)

    monkeypatch.setattr(content_sockets.sockets, "revoke_user_everywhere", _recheck)
    monkeypatch.setattr(email_service, "email_configured", AsyncMock(return_value=True))
    await _enable_platform_oidc(session, email_domains=("example.com",))
    idp = FakeIdp()
    _wire_fake_idp(monkeypatch, idp)

    async def _links(user_id: int) -> list[tuple[int, str]]:
        return [
            (i.user_id, i.subject)
            for i in await _federated_identities(session)
            if i.user_id == user_id
        ]

    for proved in (True, False):
        label = "proved" if proved else "unproved"
        email = f"{label}@example.com"
        existing = await create_user(
            session,
            email=email,
            email_verified=proved,
            hashed_password=get_password_hash("set-before-proof"),
        )
        existing_id = existing.id
        session.add(
            UserPasskey(
                user_id=existing_id,
                credential_id=f"set-before-proof-{label}".encode(),
                public_key=b"key",
                rp_id="localhost",
                name="Laptop",
            )
        )
        await totp_service.issue_recovery_codes(session, user_id=existing_id)
        await session.commit()
        claims = {
            "sub": f"subject-{label}",
            "email": email,
            "email_verified": True,
            "name": "Member",
        }
        client.cookies.clear()
        capfd.readouterr()

        response = await _run_oidc_flow(client, idp, id_token_claims=claims)
        assert response.status_code in (302, 307)
        assert OidcMessages.EMAIL_LINK_NOT_TRUSTED not in response.headers["location"]
        assert SESSION_COOKIE_NAME in response.cookies
        await post_commit.settle_all()

        events = emitted(capfd)
        rows = [r for r in events if r["event_type"] == "auth.identity_linked"]
        assert [r["actor_user_id"] for r in rows] == [existing_id]
        assert rows[0]["detail"]["matched_by"] == "verified_email"
        # Its holder is told of the new way in, with the way to say it wasn't them.
        letters = await session.exec(
            select(EmailOutboxItem.subject).where(
                EmailOutboxItem.user_id == existing_id,
                EmailOutboxItem.security.is_(True),
            )
        )
        assert email_t("identity.linked.subject", "en", escape=False) in letters.all()
        retired = [r for r in events if r["event_type"] == "auth.credentials_retired"]
        assert len(retired) == (0 if proved else 1), label
        assert (existing_id in rechecked) is not proved
        session.expire_all()
        row = await session.get(User, existing_id)
        assert row is not None
        assert (row.hashed_password is not None) is proved
        kept = (
            await session.exec(
                select(UserPasskey).where(UserPasskey.user_id == existing_id)
            )
        ).all()
        codes = (
            await session.exec(
                select(MfaRecoveryCode).where(MfaRecoveryCode.user_id == existing_id)
            )
        ).all()
        assert (len(kept), bool(codes)) == ((1, True) if proved else (0, False))
        # Either way the account now holds the address as proved.
        assert await addresses.holds_address(session, user_id=existing_id, email=email)

        assert await _links(existing_id) == [(existing_id, f"subject-{label}")]

        # The second login resolves through the link (and still issues a session).
        again = await _run_oidc_flow(client, idp, id_token_claims=claims)
        assert SESSION_COOKIE_NAME in again.cookies
        assert len(await _links(existing_id)) == 1

    # A proved address on an account holding an authenticator app links
    # nothing: the provider would sign in past the app.
    guarded = await create_user(session, email="guarded@example.com")
    guarded_id = guarded.id
    session.add(UserTotp(user_id=guarded_id, confirmed_at=datetime.now(UTC)))
    await session.commit()
    client.cookies.clear()
    response = await _run_oidc_flow(
        client,
        idp,
        id_token_claims={
            "sub": "subject-guarded",
            "email": "guarded@example.com",
            "email_verified": True,
        },
    )
    assert OidcMessages.EMAIL_LINK_NOT_TRUSTED in response.headers["location"]
    assert SESSION_COOKIE_NAME not in response.cookies
    assert await _links(guarded_id) == []


async def test_a_provider_proving_an_address_tells_the_account(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """An address a provider proves on an account that already had a proved
    one is a new way in, and the account is told; the address an account is
    created with is not news. The assertion names the provider that made it
    and nothing else: an address is claimed by a provider, not by a community,
    and the platform's own route names none. Asserted unverified first, an
    address is held unproved and says nothing; the sign-in that later proves
    it tells the account, as does a provider proving an address the person
    added and had not proved."""
    from app.models.platform.user_email_assertion import UserEmailAssertion

    await _enable_platform_oidc(session, email_domains=("example.com",))
    provider_id = (
        await session.exec(
            select(AuthProvider.id).where(AuthProvider.slug == PLATFORM_OIDC_SLUG)
        )
    ).one()
    idp = FakeIdp()
    _wire_fake_idp(monkeypatch, idp)
    monkeypatch.setattr(email_service, "email_configured", AsyncMock(return_value=True))

    async def _told() -> list[str]:
        """The subject of each account letter written down so far. A letter is
        one row per address, all written at the same moment."""
        rows = await session.exec(
            select(EmailOutboxItem.created_at, EmailOutboxItem.subject)
            .where(EmailOutboxItem.security.is_(True))
            .order_by(EmailOutboxItem.id)
        )
        return list({at: subject for at, subject in rows.all()}.values())

    async def _sign_in_as(email: str, verified: bool = True, **claims):
        response = await _run_oidc_flow(
            client,
            idp,
            id_token_claims={"email": email, "email_verified": verified, **claims},
        )
        assert SESSION_COOKIE_NAME in response.cookies, email

    await _sign_in_as("made-here@example.com")
    assert await _told() == []

    proved = email_t("address.proved.subject", "en", escape=False)
    await _sign_in_as("asserted@example.com")
    assert await _told() == [proved]
    claim = (
        await session.exec(
            select(UserEmailAssertion)
            .join(UserEmail, UserEmail.id == UserEmailAssertion.user_email_id)
            .where(UserEmail.email_hash == hash_email("asserted@example.com"))
        )
    ).one()
    assert claim.provider_id == provider_id

    for verified, expected in ((False, [proved]), (True, [proved, proved])):
        await _sign_in_as("later@example.com", verified)
        assert await _told() == expected

    user = await create_user(session, email="linked@example.com")
    user_id = user.id
    client.cookies.clear()
    await _sign_in_as("linked@example.com", sub="idp-subject-2")
    addresses.record_address(
        session,
        user_id=user_id,
        email="work@example.com",
        source=addresses.SOURCE_ADDED,
        proved_by=None,
        is_primary=False,
    )
    await session.commit()
    before = len(await _told())
    await _sign_in_as("work@example.com", sub="idp-subject-2")
    assert (await _told())[before:] == [proved]


async def test_oidc_callback_mobile_flow_hands_back_a_code(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """The app's sign-in comes back as a one-time code bound to the challenge
    it began with. The verifier behind that challenge opens a session that
    records the provider and is a device's; any answer spends the code. A
    begin with no challenge, from an older app, is asked to update."""
    await _enable_platform_oidc(session)
    idp = FakeIdp()
    _wire_fake_idp(monkeypatch, idp)
    claims = {
        "email": "mobile@example.com",
        "username": "mobile",
        "email_verified": True,
    }

    async def code_for(verifier: str) -> str:
        response = await _run_oidc_flow(
            client,
            idp,
            id_token_claims=claims,
            login_params={
                "mobile": "true",
                "device_name": "Pixel",
                "code_challenge": s256(verifier),
            },
        )
        location = response.headers["location"]
        assert location.startswith("initiative://oidc/callback?")
        query = parse_qs(urlsplit(location).query)
        assert set(query) == {"code"}
        return query["code"][0]

    verifier = secrets.token_urlsafe(48)
    code = await code_for(verifier)
    wrong = await client.post(
        "/api/v1/auth/native/token",
        json={"code": code, "code_verifier": secrets.token_urlsafe(48)},
    )
    assert wrong.status_code == 401
    spent = await client.post(
        "/api/v1/auth/native/token", json={"code": code, "code_verifier": verifier}
    )
    assert spent.status_code == 401

    code = await code_for(verifier)
    redeemed = await client.post(
        "/api/v1/auth/native/token", json={"code": code, "code_verifier": verifier}
    )
    assert redeemed.status_code == 200
    assert redeemed.json()["refresh_token"]
    provider = (
        await session.exec(
            select(AuthProvider).where(AuthProvider.slug == PLATFORM_OIDC_SLUG)
        )
    ).one()
    auth_session = (await session.exec(select(AuthSession))).one()
    assert auth_session.satisfied_providers == [provider.id]
    assert auth_session.device_name == "Pixel"
    assert auth_session.install_id is not None
    assert auth_session.proved_at is None
    first_id, install_id = auth_session.id, auth_session.install_id

    async def proof_code() -> str:
        response = await _run_oidc_flow(
            client,
            idp,
            id_token_claims={**claims, "auth_time": int(time.time())},
            login_params={
                "mobile": "true",
                "device_name": "Pixel",
                "code_challenge": s256(verifier),
                "reauth": "true",
            },
        )
        return parse_qs(urlsplit(response.headers["location"]).query)["code"][0]

    # Begun as a proof, the code is the signed-in session's: redeemed on none,
    # it opens nothing.
    client.cookies.clear()
    unasked = await client.post(
        "/api/v1/auth/native/token",
        json={"code": await proof_code(), "code_verifier": verifier},
    )
    assert unasked.status_code == 403
    assert unasked.json()["code"] == "OIDC_PROOF_ACCOUNT_MISMATCH"

    # Redeemed on the signed-in session, it upgrades that session with the
    # proof rather than opening a second one.
    proved = await client.post(
        "/api/v1/auth/native/token",
        json={"code": await proof_code(), "code_verifier": verifier},
        headers={"Authorization": f"Bearer {redeemed.json()['access_token']}"},
    )
    assert proved.status_code == 200, proved.text
    session.expire_all()
    live = (
        await session.exec(select(AuthSession).where(AuthSession.revoked_at.is_(None)))
    ).one()
    assert live.id != first_id
    assert live.install_id == install_id
    assert live.proved_at is not None
    assert f"oidc:{PLATFORM_OIDC_SLUG}" in live.proved_with

    legacy = await _run_oidc_flow(
        client,
        idp,
        id_token_claims=claims,
        login_params={"mobile": "true", "device_name": "Pixel"},
    )
    location = urlsplit(legacy.headers["location"])
    assert parse_qs(location.query) == {"error": ["NATIVE_APP_UPDATE_REQUIRED"]}


async def test_oidc_callback_reads_userinfo_only_for_its_subject(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """An IdP that keeps email out of the id_token (userinfo-only) still
    provisions with the real address, via verified-sub-matched enrichment. A
    userinfo document for a different subject contributes no claims (OIDC
    Core §5.3.2): the login falls back to the synthetic address."""
    await _enable_platform_oidc(session)
    idp = FakeIdp(
        userinfo_claims={
            "sub": "idp-subject-1",
            "email": "fromuserinfo@example.com",
            "username": "fromuserinfo",
            "email_verified": True,
        }
    )
    _wire_fake_idp(monkeypatch, idp)
    response = await _run_oidc_flow(client, idp, id_token_claims={"email": None})
    assert response.status_code in (302, 307)
    assert await _account_by_email(session, "fromuserinfo@example.com") is not None

    idp = FakeIdp(
        userinfo_claims={"sub": "someone-else", "email": "hijack@example.com"}
    )
    _wire_fake_idp(monkeypatch, idp)
    client.cookies.clear()
    response = await _run_oidc_flow(
        client, idp, id_token_claims={"sub": "idp-subject-2", "email": None}
    )
    assert response.status_code in (302, 307)
    assert await _account_by_email(session, "hijack@example.com") is None
    # Provisioned off the subject instead — never off the mismatched userinfo.
    assert await _account_by_email(session, "idp-subject-2@oidc.local") is not None


# --- New login model: refresh issuance + rotation ------------------------


async def _make_login_user(
    session: AsyncSession,
    email: str = "refresh@example.com",
    password: str = "testpassword123",
) -> tuple[User, str]:
    user = await create_user(
        session,
        email=email,
        hashed_password=get_password_hash(password),
        status=UserStatus.active,
        email_verified=True,
    )
    return user, password


async def _login(client: AsyncClient, email: str, password: str):
    return await client.post(
        "/api/v1/auth/token", data={"username": email, "password": password}
    )


async def test_refresh_rotates_the_cookie_it_is_given(
    client: AsyncClient, session: AsyncSession, monkeypatch, capfd
):
    """No cookie, or one naming no session, is 401, and the refusal clears the
    stale cookie so the browser stops resending it. The refresh cookie rotates
    into a fresh access token that authenticates. Replaying a spent one is 401
    and recorded against the chain's owner. A rotation that cannot finish
    spends nothing, so the presented cookie rotates on the next attempt."""
    from app.api.v1.platform_endpoints import session_opening

    resp = await client.post("/api/v1/auth/refresh")
    assert resp.status_code == 401
    assert resp.json()["code"] == "NOT_AUTHENTICATED"

    client.cookies.set("refresh_token", "not-a-real-token", path="/api/v1/auth")
    resp = await client.post("/api/v1/auth/refresh")
    assert resp.status_code == 401
    assert resp.json()["code"] == "INVALID_REFRESH_TOKEN"
    # The delete header has to ride on the returned response, not a raised
    # exception (FastAPI drops the injected response's cookies on raise).
    set_cookies = resp.headers.get_list("set-cookie")
    assert any("refresh_token=" in c and "Max-Age=0" in c for c in set_cookies), (
        set_cookies
    )

    user, password = await _make_login_user(session, "rot@example.com")
    user_id = user.id
    client.cookies.clear()
    await _login(client, "rot@example.com", password)
    resp = await client.post("/api/v1/auth/refresh")
    assert resp.status_code == 200
    access_token = resp.json()["access_token"]
    assert resp.cookies.get("refresh_token")  # a new (rotated) refresh was set
    me = await client.get(
        "/api/v1/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert me.status_code == 200
    assert me.json()["email"] == "rot@example.com"

    client.cookies.clear()
    login = await _login(client, "rot@example.com", password)
    first_refresh = login.cookies.get("refresh_token")
    ok = await client.post("/api/v1/auth/refresh")
    assert ok.status_code == 200
    capfd.readouterr()
    client.cookies.clear()
    client.cookies.set("refresh_token", first_refresh, path="/api/v1/auth")
    replay = await client.post("/api/v1/auth/refresh")
    assert replay.status_code == 401
    assert replay.json()["code"] == "INVALID_REFRESH_TOKEN"
    rows = emitted(capfd, AuditEventType.AUTH_REFRESH_REUSE_DETECTED)
    # The endpoint is authorised by the cookie alone and has just rejected it,
    # so the owner of the chain is the target, not the one who presented it.
    assert [(r["actor_user_id"], r["target_user_id"]) for r in rows] == [
        (None, user_id)
    ]
    # The same browser, the session its renewal opened never used.
    assert rows[0]["detail"]["lost_reply"] is True

    client.cookies.clear()
    login = await _login(client, "rot@example.com", password)
    presented = login.cookies.get("refresh_token")

    async def _fails(*args, **kwargs):
        raise RuntimeError("no name for you")

    with monkeypatch.context() as patched, pytest.raises(RuntimeError):
        patched.setattr(
            session_opening.subject_service, "subject_for_user", _fails, raising=True
        )
        await client.post("/api/v1/auth/refresh")

    client.cookies.clear()
    client.cookies.set("refresh_token", presented, path="/api/v1/auth")
    retry = await client.post("/api/v1/auth/refresh")
    assert retry.status_code == 200
    assert retry.cookies.get("refresh_token") != presented


async def test_a_new_password_ends_every_session(
    client: AsyncClient, session: AsyncSession, monkeypatch, capfd
):
    """A reset runs the same policy as registration, and a refused candidate
    leaves the link unspent, so a failed attempt does not burn the only one. A
    reset ends the outstanding access token and every session, the app's
    included, records when the password was set on an account carrying a hash
    nobody set, tells the account and is recorded as a reset. A change made
    by the account itself ends the refresh session captured before it, and is
    recorded with how it was made."""
    from app.models.platform.user_token import UserToken, UserTokenPurpose
    from app.services.auth import sessions as session_service
    from app.services.platform import user_tokens
    from app.services.platform.user_tokens import _hash_token

    user = await create_user(session, email="reset@example.com")
    user.password_set_at = None
    session.add(user)
    await session.commit()
    user_id = user.id
    old_jwt = get_auth_token(user)
    phone = await session_service.create_session(
        session,
        user_id=user_id,
        amr=["pwd"],
        satisfied_providers=[],
        install_id=uuid.uuid4(),
    )
    phone_id = phone.session.id
    token = await user_tokens.create_token(
        session, user_id=user_id, purpose=UserTokenPurpose.password_reset
    )
    monkeypatch.setattr(email_service, "email_configured", AsyncMock(return_value=True))

    response = await client.post(
        "/api/v1/auth/password/reset",
        json={"token": token, "password": "elevenchars"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "PASSWORD_TOO_SHORT"
    # Tokens are stored hashed, so look the row up by its hash.
    fresh = (
        await session.exec(
            select(UserToken).where(UserToken.token == _hash_token(token))
        )
    ).one()
    assert fresh.consumed_at is None
    capfd.readouterr()

    response = await client.post(
        "/api/v1/auth/password/reset",
        json={"token": token, "password": "brand-new-secret-123"},
    )
    assert response.status_code == 200, response.text
    # One letter, to the account's one address.
    letters = (
        await session.exec(
            select(EmailOutboxItem).where(EmailOutboxItem.security.is_(True))
        )
    ).all()
    assert [letter.user_id for letter in letters] == [user_id]
    rows = emitted(capfd, AuditEventType.AUTH_PASSWORD_CHANGED)
    assert [r["detail"]["via"] for r in rows] == ["reset"]
    post_jwt = await client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {old_jwt}"}
    )
    assert post_jwt.status_code == 401
    session.expire_all()
    ended = await session.get(AuthSession, phone_id)
    assert ended is not None
    assert ended.revoked_at is not None
    refreshed = await session.get(User, user_id)
    assert refreshed.password_set_at is not None

    changer, password = await _make_login_user(session, "pwchange@example.com")
    changer_id = changer.id
    await _login(client, "pwchange@example.com", password)
    proved = await client.post(
        "/api/v1/auth/step-up/password", json={"password": password}
    )
    assert proved.status_code == 200, proved.text
    captured = proved.cookies.get("refresh_token")
    capfd.readouterr()
    change = await client.patch("/api/v1/me", json={"password": "newpassword456"})
    assert change.status_code == 200
    rows = emitted(capfd, AuditEventType.AUTH_PASSWORD_CHANGED)
    assert [(r["actor_user_id"], r["detail"]) for r in rows] == [
        (changer_id, {"via": "self_service"})
    ]
    client.cookies.clear()
    client.cookies.set("refresh_token", captured, path="/api/v1/auth")
    replay = await client.post("/api/v1/auth/refresh")
    assert replay.status_code == 401


async def _connect(
    client: AsyncClient,
    idp: FakeIdp,
    headers: dict[str, str],
    provider_id: int,
    *,
    subject: str = "connected-subject",
) -> tuple[str, str]:
    """Connect from My Settings up to the callback: the ticket, the provider's
    sign-in, and the link code it hands back. Returns ``(code, verifier)``."""
    response = await client.post(
        f"/api/v1/me/sign-in-providers/{provider_id}/connect", headers=headers
    )
    assert response.status_code == 200, response.text
    verifier = secrets.token_urlsafe(48)
    callback = await _run_oidc_flow(
        client,
        idp,
        # No address at all: Connect links on the sign-in alone.
        id_token_claims={"sub": subject, "email": None},
        login_params={
            "link": response.json()["ticket"],
            "code_challenge": s256(verifier),
        },
    )
    query = parse_qs(urlsplit(callback.headers["location"]).query)
    return query["link_code"][0], verifier


async def test_connect_links_a_provider_only_for_the_account_that_asked(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """The ticket asks for a proof and opens the provider's sign-in once. The
    callback writes no link and makes no session: it hands back a code that
    only the account that asked, with the client's verifier, redeems."""
    idp = FakeIdp()
    _wire_fake_idp(monkeypatch, idp)
    await _enable_platform_oidc(session)
    provider = await get_platform_provider(session)
    assert provider is not None
    user = await create_user(session, email="connect@example.com")
    other = await create_user(session, email="bystander@example.com")

    unproved = await client.post(
        f"/api/v1/me/sign-in-providers/{provider.id}/connect",
        headers=await signed_in_headers(session, user),
    )
    assert unproved.json()["code"] == "RECENT_PROOF_REQUIRED"

    headers = await signed_in_headers(session, user, proved_with=["pwd"])
    code, verifier = await _connect(client, idp, headers, provider.id)
    assert await _federated_identities(session) == []

    redeem = {"code": code, "code_verifier": verifier}
    link_url = "/api/v1/me/sign-in-providers/link"
    response = await client.post(
        link_url, json=redeem, headers=await signed_in_headers(session, other)
    )
    assert response.json()["code"] == "INVALID_OR_EXPIRED_TOKEN"
    response = await client.post(
        link_url,
        json={**redeem, "code_verifier": secrets.token_urlsafe(48)},
        headers=headers,
    )
    assert response.json()["code"] == "INVALID_OR_EXPIRED_TOKEN"

    response = await client.post(link_url, json=redeem, headers=headers)
    assert response.status_code == 200, response.text
    [linked] = response.json()["linked"]
    assert linked["provider"]["id"] == provider.id
    [identity] = await _federated_identities(session)
    assert (identity.user_id, identity.subject) == (user.id, "connected-subject")
    again = await client.post(link_url, json=redeem, headers=headers)
    assert again.json()["code"] == "INVALID_OR_EXPIRED_TOKEN"


async def test_connect_refuses_an_identity_held_elsewhere_and_disconnect_keeps_a_way_in(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """An identity another account holds is not moved. Disconnect asks for a
    proof and refuses to remove an account's only way in."""
    idp = FakeIdp()
    _wire_fake_idp(monkeypatch, idp)
    await _enable_platform_oidc(session)
    await rules.put(
        session, "login_methods", frozenset({LoginMethod.sso, LoginMethod.password})
    )
    await session.commit()
    provider = await get_platform_provider(session)
    assert provider is not None
    holder = await create_user(session, email="holder@example.com", hashed_password="!")
    await create_federated_identity(
        session, holder, provider=provider, subject="taken", email_verified=False
    )

    user = await create_user(session, email="newcomer@example.com")
    headers = await signed_in_headers(session, user, proved_with=["pwd"])
    code, verifier = await _connect(client, idp, headers, provider.id, subject="taken")
    response = await client.post(
        "/api/v1/me/sign-in-providers/link",
        json={"code": code, "code_verifier": verifier},
        headers=headers,
    )
    assert response.json()["code"] == OidcMessages.IDENTITY_LINKED_ELSEWHERE

    holder_headers = await signed_in_headers(session, holder, proved_with=["pwd"])
    listed = await client.get("/api/v1/me/sign-in-providers", headers=holder_headers)
    [linked] = listed.json()["linked"]
    disconnect = f"/api/v1/me/sign-in-providers/{linked['id']}/disconnect"
    response = await client.post(disconnect, headers=holder_headers)
    assert response.json()["code"] == OidcMessages.IDENTITY_IS_LAST_METHOD

    holder.hashed_password = (await create_user(session)).hashed_password
    session.add(holder)
    await session.commit()
    response = await client.post(
        disconnect, headers=await signed_in_headers(session, holder)
    )
    assert response.json()["code"] == "RECENT_PROOF_REQUIRED"
    response = await client.post(disconnect, headers=holder_headers)
    assert response.status_code == 204, response.text
    assert await _federated_identities(session) == []
