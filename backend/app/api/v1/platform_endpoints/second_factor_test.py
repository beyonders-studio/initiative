"""Enrolling a factor, and signing in against it."""

from datetime import UTC, datetime, timedelta

import pyotp
from httpx2 import AsyncClient, Response
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.login_methods import LoginMethod
from app.core.security import get_password_hash
from app.models.platform.user import User, UserStatus
from app.services.auth import totp as totp_service
from app.testing import (
    create_user,
    get_auth_headers,
    get_auth_token,
)

PASSWORD = "correct-horse-battery-staple"


def _next_code(secret: str) -> str:
    """The code for the interval after this one.

    Confirming an enrolment takes the interval its code came from, so a sign-in
    in the same thirty seconds cannot present that code again — which is the
    rule working, not a problem to route around. One interval ahead is inside
    the drift a clock is allowed and is still ahead of the recorded one.
    """
    at = datetime.now(UTC) + timedelta(seconds=totp_service.TOTP_PERIOD)
    return pyotp.TOTP(secret).at(at)


async def _account(session: AsyncSession, email: str) -> User:
    return await create_user(
        session,
        email=email,
        hashed_password=get_password_hash(PASSWORD),
        status=UserStatus.active,
        email_verified=True,
    )


async def _sign_in(
    client: AsyncClient, email: str, password: str = PASSWORD
) -> Response:
    return await client.post(
        "/api/v1/auth/token", data={"username": email, "password": password}
    )


async def _enrol(
    client: AsyncClient, session: AsyncSession, email: str
) -> tuple[User, str, list[str]]:
    """Enrol and confirm, returning (user, secret, recovery codes)."""
    user = await _account(session, email)
    headers = get_auth_headers(user)
    started = await client.post(
        "/api/v1/auth/totp/enroll",
        json={"current_password": PASSWORD},
        headers=headers,
    )
    assert started.status_code == 200, started.text
    secret = started.json()["secret"]
    confirmed = await client.post(
        "/api/v1/auth/totp/confirm",
        json={"code": pyotp.TOTP(secret).now()},
        headers=headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    return user, secret, confirmed.json()["codes"]


async def test_enrolling_re_checks_the_password_and_hands_over_a_seed(
    client: AsyncClient, session: AsyncSession
):
    """The URI carries what an authenticator reads. Started and abandoned
    costs the account nothing — the sign-in is unchanged. Confirming returns
    the recovery codes, and the status reports them."""
    user = await _account(session, "enrol@example.com")
    refused = await client.post(
        "/api/v1/auth/totp/enroll",
        json={"current_password": "not-it"},
        headers=get_auth_headers(user),
    )
    assert refused.status_code == 400
    assert refused.json()["detail"] == "USER_CURRENT_PASSWORD_INCORRECT"

    response = await client.post(
        "/api/v1/auth/totp/enroll",
        json={"current_password": PASSWORD},
        headers=get_auth_headers(user),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["secret"]
    uri = body["otpauth_uri"]
    assert uri.startswith("otpauth://totp/")
    assert f"secret={body['secret']}" in uri
    for part in ("issuer=", "digits=6", "period=30"):
        assert part in uri

    signed_in = await _sign_in(client, "enrol@example.com")
    assert signed_in.status_code == 200
    assert "access_token" in signed_in.json()

    enrolled, _secret, codes = await _enrol(client, session, "status@example.com")
    assert len(codes) == totp_service.RECOVERY_CODE_COUNT

    response = await client.get("/api/v1/auth/totp", headers=get_auth_headers(enrolled))
    assert response.status_code == 200
    body = response.json()
    assert body["enrolled"] is True
    assert body["confirmed_at"]
    assert body["recovery_codes_remaining"] == totp_service.RECOVERY_CODE_COUNT


async def test_a_password_is_asked_for_only_where_the_account_holds_one(
    client: AsyncClient, session: AsyncSession
):
    """The form cannot work this out for itself: holding a federated identity
    is a different question from holding a password, and an account can have
    both. An account provisioned through an identity provider has no hash to
    re-check, so a sign-in just made answers instead. A 0152 downgrade fills
    NULL hashes with ``'!'``, which nothing can verify, so it is no password
    either. An account with both is asked for the one it has."""
    from app.models.platform.federated_identity import FederatedIdentity
    from app.services.auth import identity as identity_service
    from app.testing import create_auth_provider

    with_password = await _account(session, "haspw@example.com")
    without = await create_user(
        session,
        email="nopw@example.com",
        hashed_password=None,
        status=UserStatus.active,
        email_verified=True,
    )
    marker = await create_user(
        session,
        email="marker-status@example.com",
        hashed_password="!",
        status=UserStatus.active,
        email_verified=True,
    )

    for user, expected in ((with_password, True), (without, False), (marker, False)):
        response = await client.get("/api/v1/auth/totp", headers=get_auth_headers(user))
        assert response.status_code == 200, response.text
        assert response.json()["password_required"] is expected

    for user in (without, marker):
        response = await client.post(
            "/api/v1/auth/totp/enroll",
            json={},
            headers=await _session_headers(session, user),
        )
        assert response.status_code == 200, response.text
        assert response.json()["secret"]

    both = await _account(session, "both@example.com")
    provider = await create_auth_provider(session, slug="corp-both")
    session.add(
        FederatedIdentity(
            user_id=both.id,
            provider_id=provider.id,
            subject="subject-both",
            email_verified=True,
        )
    )
    await session.commit()
    assert await identity_service.has_federated_identity(session, user_id=both.id)
    assert both.hashed_password is not None

    response = await client.post(
        "/api/v1/auth/totp/enroll",
        json={},
        headers=get_auth_headers(both),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "USER_CURRENT_PASSWORD_REQUIRED"


async def test_signing_in_asks_for_the_code(client: AsyncClient, session: AsyncSession):
    """The password answers with a challenge rather than a session. A wrong
    code leaves the challenge standing; the right one finishes the sign-in
    and spends it, and a recovery code finishes it too. A challenge nobody
    issued is refused. Deactivated between the password and the code, the
    answer is refused and the recovery code it offered is still good. The app
    is asked for the code too: a browser reads its refresh token from a cookie
    it never sees, and the app, which presents its own origin, is handed one."""
    unknown = await client.post(
        "/api/v1/auth/token/totp",
        json={"challenge": "not-a-challenge", "code": "000000"},
    )
    assert unknown.status_code == 400
    assert unknown.json()["detail"] == "TOTP_CHALLENGE_INVALID"

    _user, secret, _codes = await _enrol(client, session, "signin@example.com")
    response = await _sign_in(client, "signin@example.com")

    assert response.status_code == 401
    body = response.json()
    assert body["detail"] == "TOTP_REQUIRED"
    assert body["challenge"]
    assert "access_token" not in body
    challenge = body["challenge"]

    refused = await _wrong_code(client, challenge)
    assert refused.status_code == 400
    assert refused.json()["detail"] == "TOTP_INVALID"

    code = _next_code(secret)
    accepted = await client.post(
        "/api/v1/auth/token/totp", json={"challenge": challenge, "code": code}
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["access_token"]
    # A browser keeps its refresh token in a cookie, not the body.
    assert accepted.json()["refresh_token"] is None

    again = await client.post(
        "/api/v1/auth/token/totp", json={"challenge": challenge, "code": code}
    )
    assert again.status_code == 400
    assert again.json()["detail"] == "TOTP_CHALLENGE_INVALID"

    client.cookies.clear()
    _user, _secret, codes = await _enrol(client, session, "recover@example.com")
    challenge = (await _sign_in(client, "recover@example.com")).json()["challenge"]
    response = await client.post(
        "/api/v1/auth/token/totp",
        json={"challenge": challenge, "recovery_code": codes[0]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["access_token"]

    client.cookies.clear()
    gone, _secret, codes = await _enrol(client, session, "gone@example.com")
    challenge = (await _sign_in(client, "gone@example.com")).json()["challenge"]
    gone.status = UserStatus.deactivated
    session.add(gone)
    await session.commit()

    refused = await client.post(
        "/api/v1/auth/token/totp",
        json={"challenge": challenge, "recovery_code": codes[0]},
    )
    assert refused.status_code == 400
    assert refused.json()["detail"] == "INACTIVE_USER"
    assert (
        await totp_service.remaining_recovery_codes(session, user_id=gone.id)
        == totp_service.RECOVERY_CODE_COUNT
    )

    client.cookies.clear()
    _user, secret, _codes = await _enrol(client, session, "native@example.com")
    app = {"Origin": "https://studio.beyonders.initiative"}
    response = await client.post(
        "/api/v1/auth/token",
        data={
            "username": "native@example.com",
            "password": PASSWORD,
            "device_name": "Phone",
        },
        headers=app,
    )
    assert response.status_code == 401, response.text
    body = response.json()
    assert body["detail"] == "TOTP_REQUIRED"
    assert body["challenge"]
    assert "refresh_token" not in body

    answered = await client.post(
        "/api/v1/auth/token/totp",
        json={"challenge": body["challenge"], "code": _next_code(secret)},
        headers=app,
    )
    assert answered.status_code == 200, answered.text
    assert answered.json()["access_token"]
    assert answered.json()["refresh_token"]


async def _wrong_code(client: AsyncClient, challenge: str) -> Response:
    return await client.post(
        "/api/v1/auth/token/totp", json={"challenge": challenge, "code": "000000"}
    )


async def test_wrong_codes_lock_the_password_too(
    client: AsyncClient, session: AsyncSession
):
    """Five wrong codes lock the sign-in. Only a session opening starts the
    count over: the right password alone is half a sign-in here."""
    await _enrol(client, session, "fivecodes@example.com")
    challenge = (await _sign_in(client, "fivecodes@example.com")).json()["challenge"]
    for _ in range(5):
        assert (await _wrong_code(client, challenge)).status_code == 400

    locked = await _sign_in(client, "fivecodes@example.com")
    assert locked.status_code == 429
    assert locked.json() == {"detail": "SIGN_IN_LOCKED"}

    _user, secret, _codes = await _enrol(client, session, "halfway@example.com")
    first = (await _sign_in(client, "halfway@example.com")).json()["challenge"]
    for _ in range(4):
        assert (await _wrong_code(client, first)).status_code == 400

    second = (await _sign_in(client, "halfway@example.com")).json()["challenge"]
    assert (await _wrong_code(client, second)).status_code == 400

    refused = await client.post(
        "/api/v1/auth/token/totp",
        json={"challenge": second, "code": _next_code(secret)},
    )
    assert refused.status_code == 429
    assert refused.json() == {"detail": "SIGN_IN_LOCKED"}


async def test_removing_it_asks_for_the_factor_and_keeps_this_session(
    client: AsyncClient, session: AsyncSession
):
    """Removing it asks for the password and the factor. The change is made
    from a settings page, which should still be signed in when it finishes —
    every other session goes — and the sign-in stops asking."""
    from app.models.platform.auth_session import AuthSession
    from app.services.auth import sessions as session_service

    user, secret, _codes = await _enrol(client, session, "remove@example.com")
    mine = await session_service.create_session(
        session, user_id=user.id, amr=["hwk"], satisfied_providers=[]
    )
    elsewhere = await session_service.create_session(
        session, user_id=user.id, amr=["pwd"], satisfied_providers=[]
    )
    await session.commit()
    mine_id, elsewhere_id = mine.session.id, elsewhere.session.id
    token = get_auth_token(user, session_id=mine_id, amr=["hwk"])
    headers = {"Authorization": f"Bearer {token}"}

    no_factor = await client.post(
        "/api/v1/auth/totp/disable",
        json={"current_password": PASSWORD, "code": "000000"},
        headers=headers,
    )
    assert no_factor.status_code == 400
    assert no_factor.json()["detail"] == "TOTP_INVALID"

    removed = await client.post(
        "/api/v1/auth/totp/disable",
        json={"current_password": PASSWORD, "code": _next_code(secret)},
        headers=headers,
    )
    assert removed.status_code == 200, removed.text

    session.expire_all()
    assert (await session.get(AuthSession, mine_id)).revoked_at is None
    assert (await session.get(AuthSession, elsewhere_id)).revoked_at is not None

    response = await _sign_in(client, "remove@example.com")
    assert response.status_code == 200


async def test_the_recovery_set_is_re_issued_where_it_answers_for_the_account(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """An account with a password and no factor has nothing to re-issue. For a
    passwordless account the recovery set answers for the account rather than
    for a factor, so it is reported, and re-issued, whether or not the
    authenticator is enrolled; with no password to re-check, what it answers
    with is the sign-in. Re-issuing retires the previous codes, and their
    holder is told, with the way to say it wasn't them."""
    from unittest.mock import AsyncMock

    from sqlmodel import select

    from app.core.email_i18n import email_t
    from app.models.platform.email_outbox import EmailOutboxItem
    from app.services import email as email_service

    plain = await _account(session, "sf-regenerate-none@example.com")
    response = await client.post(
        "/api/v1/auth/recovery-codes/regenerate",
        json={"current_password": PASSWORD},
        headers=get_auth_headers(plain),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "TOTP_NOT_ENROLLED"

    passwordless = await _passwordless(session, "sf-regenerate@example.com")
    first = await totp_service.issue_recovery_codes(session, user_id=passwordless.id)
    await session.commit()

    response = await client.get(
        "/api/v1/auth/totp", headers=get_auth_headers(passwordless)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["passwordless"] is True
    assert body["enrolled"] is False
    assert body["recovery_codes_remaining"] == totp_service.RECOVERY_CODE_COUNT

    response = await client.post(
        "/api/v1/auth/recovery-codes/regenerate",
        json={},
        headers=await _session_headers(session, passwordless),
    )
    assert response.status_code == 200, response.text
    codes = response.json()["codes"]
    assert len(codes) == totp_service.RECOVERY_CODE_COUNT
    assert set(codes).isdisjoint(first)

    user, _secret, codes = await _enrol(client, session, "regen@example.com")
    monkeypatch.setattr(email_service, "email_configured", AsyncMock(return_value=True))

    fresh = await client.post(
        "/api/v1/auth/recovery-codes/regenerate",
        json={"current_password": PASSWORD},
        headers=get_auth_headers(user),
    )
    assert fresh.status_code == 200
    assert set(fresh.json()["codes"]).isdisjoint(codes)
    # One letter, to the account's one address.
    letters = (
        await session.exec(
            select(EmailOutboxItem).where(EmailOutboxItem.security.is_(True))
        )
    ).all()
    assert [(letter.user_id, letter.subject) for letter in letters] == [
        (
            user.id,
            email_t("secondFactor.recoveryRegenerated.subject", "en", escape=False),
        )
    ]

    challenge = (await _sign_in(client, "regen@example.com")).json()["challenge"]
    stale = await client.post(
        "/api/v1/auth/token/totp",
        json={"challenge": challenge, "recovery_code": codes[0]},
    )
    assert stale.status_code == 400
    assert stale.json()["detail"] == "RECOVERY_CODE_INVALID"


async def test_support_can_clear_a_lost_factor(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The lost-phone path: somebody with the run of platform accounts takes
    the factor off, and the account signs in with its password again. Clearing
    a factor is not for everybody."""
    user, _secret, _codes = await _enrol(client, session, "lostphone@example.com")
    bystander = await acting_user("moderator")

    response = await client.delete(
        f"/api/v1/operator/users/{user.id}/second-factor", headers=bystander.headers
    )
    assert response.status_code == 403
    # And the factor is still being asked for.
    assert (await _sign_in(client, "lostphone@example.com")).status_code == 401

    staff = await acting_user("support")

    async def roster_says_enrolled() -> bool:
        roster = await client.get(
            "/api/v1/operator/users",
            params={"search": user.username},
            headers=staff.headers,
        )
        assert roster.status_code == 200, roster.text
        (row,) = [r for r in roster.json()["items"] if r["id"] == user.id]
        return row["second_factor_enrolled"]

    # The roster is where staff find it to clear.
    assert await roster_says_enrolled()

    response = await client.delete(
        f"/api/v1/operator/users/{user.id}/second-factor", headers=staff.headers
    )
    assert response.status_code == 204, response.text
    assert not await roster_says_enrolled()

    signed_in = await _sign_in(client, "lostphone@example.com")
    assert signed_in.status_code == 200
    assert signed_in.json()["access_token"]


async def _withdraw_totp(session: AsyncSession) -> None:
    """Leave the deployment permitting the two that can begin a session."""
    from app.services.platform import rules

    await rules.put(
        session, "login_methods", frozenset({LoginMethod.password, LoginMethod.sso})
    )
    await session.commit()


async def test_withdrawing_it_stops_the_factor_being_asked_for(
    client: AsyncClient, session: AsyncSession
):
    """The status says whether it is offered. Withdrawn, enrolment is refused;
    an enrolment already made is left alone — re-offering it asks for the
    code again — but while the deployment does not offer it, the sign-in does
    not ask."""
    user, _secret, _codes = await _enrol(client, session, "stillenrolled@example.com")
    headers = get_auth_headers(user)
    assert (await client.get("/api/v1/auth/totp", headers=headers)).json()[
        "offered"
    ] is True

    await _withdraw_totp(session)
    assert (await client.get("/api/v1/auth/totp", headers=headers)).json()[
        "offered"
    ] is False
    response = await client.post(
        "/api/v1/auth/totp/enroll",
        json={"current_password": PASSWORD},
        headers=headers,
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "TOTP_NOT_PERMITTED"

    signed_in = await _sign_in(client, "stillenrolled@example.com")
    assert signed_in.status_code == 200
    assert signed_in.json()["access_token"]


async def _session_headers(session: AsyncSession, user):
    """A token naming a real session row, which is what the step-up upgrades."""
    from app.services.auth import sessions as session_service

    issued = await session_service.create_session(
        session, user_id=user.id, amr=["pwd"], satisfied_providers=[]
    )
    await session.commit()
    return {
        "Authorization": "Bearer "
        + get_auth_token(user, session_id=issued.session.id, amr=["pwd"])
    }


async def test_stepping_up_keeps_what_the_session_already_proved(
    client: AsyncClient, session: AsyncSession
):
    """A community asking for a factor refuses a session that never presented
    one, so the code goes against the live session rather than a sign-out and
    back in — and satisfying one community's requirement never un-satisfies
    another's. The chain goes, not just the one row: after stepping up, the
    session it issued is the only live one for that account. The step-up
    offers the same two answers the sign-in does, so somebody whose phone is
    not to hand reaches the community with a recovery code."""
    from sqlmodel import select

    from app.core.security import decode_session_token
    from app.models.platform.auth_session import AuthSession
    from app.services.auth import sessions as session_service

    user, secret, _codes = await _enrol(client, session, "keepsat@example.com")
    issued = await session_service.create_session(
        session, user_id=user.id, amr=["pwd", "oidc:corp"], satisfied_providers=[9]
    )
    await session.commit()

    # No refresh cookie: the app sends only its access token, and the session it
    # names is what has to be carried forward.
    response = await client.post(
        "/api/v1/auth/step-up/totp",
        json={"code": _next_code(secret)},
        headers={
            "Authorization": "Bearer "
            + get_auth_token(
                user,
                session_id=issued.session.id,
                amr=["pwd", "oidc:corp"],
                satisfied_providers=[9],
            )
        },
    )
    assert response.status_code == 200, response.text
    claims = decode_session_token(response.json()["access_token"])
    assert set(claims["amr"]) >= {"pwd", "oidc:corp", "otp", "mfa"}
    assert claims["sat"] == [9]

    chained, secret, _codes = await _enrol(client, session, "chain@example.com")
    first = await session_service.create_session(
        session, user_id=chained.id, amr=["pwd"], satisfied_providers=[]
    )
    await session.commit()
    rotated = await session_service.rotate_session(
        session, raw_refresh_token=first.refresh_token
    )
    await session.commit()
    child_id = rotated.issued.session.id
    first_id = first.session.id
    chained_id = chained.id

    response = await client.post(
        "/api/v1/auth/step-up/totp",
        json={"code": _next_code(secret)},
        headers={
            "Authorization": "Bearer "
            + get_auth_token(chained, session_id=child_id, amr=["pwd"])
        },
    )
    assert response.status_code == 200, response.text

    session.expire_all()
    live = (
        await session.exec(
            select(AuthSession).where(
                AuthSession.user_id == chained_id, AuthSession.revoked_at.is_(None)
            )
        )
    ).all()
    assert len(live) == 1, f"expected one live session, found {len(live)}"
    assert live[0].id not in {first_id, child_id}

    recovering, _secret, codes = await _enrol(
        client, session, "recoverystep@example.com"
    )
    response = await client.post(
        "/api/v1/auth/step-up/totp",
        json={"recovery_code": codes[0]},
        headers=await _session_headers(session, recovering),
    )
    assert response.status_code == 200, response.text
    claims = decode_session_token(response.json()["access_token"])
    assert "mfa" in claims["amr"]
    # A recovery code is not the authenticator, and the session says so.
    assert "otp" not in claims["amr"]


async def test_a_step_up_needs_a_factor_a_session_and_the_right_code(
    client: AsyncClient, session: AsyncSession
):
    """An account with no factor cannot step up. The step-up hands back an
    interactive session, so it is made by the person in one of their own — not
    by an API key acting for them. Wrong codes count against the account as
    they do at sign-in: a right code starts the count over, and enough wrong
    ones turn the right one away too."""
    from app.models.platform.sign_in_lock import SignInLock

    nofactor = await _account(session, "nofactor@example.com")
    response = await client.post(
        "/api/v1/auth/step-up/totp",
        json={"code": "123456"},
        headers=await _session_headers(session, nofactor),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "TOTP_NOT_ENROLLED"

    keyed, secret, _codes = await _enrol(client, session, "apikey@example.com")
    response = await client.post(
        "/api/v1/auth/step-up/totp",
        json={"code": _next_code(secret)},
        headers=get_auth_headers(keyed),
    )
    assert response.status_code in (400, 403)
    assert response.json()["detail"] in (
        "SESSION_REQUIRED",
        "TOTP_INVALID",
    )

    user, secret, _codes = await _enrol(client, session, "badstepup@example.com")
    user_id = user.id
    headers = await _session_headers(session, user)

    async def wrong(times: int) -> None:
        for _ in range(times):
            response = await client.post(
                "/api/v1/auth/step-up/totp", json={"code": "000000"}, headers=headers
            )
            assert response.status_code == 400
            assert response.json()["detail"] == "TOTP_INVALID"

    await wrong(4)
    stepped = await client.post(
        "/api/v1/auth/step-up/totp",
        json={"code": _next_code(secret)},
        headers=headers,
    )
    assert stepped.status_code == 200, stepped.text
    session.expire_all()
    row = await session.get(SignInLock, user_id)
    assert row is None or row.failures == 0

    headers = {
        "Authorization": f"Bearer {stepped.json()['access_token']}",
    }
    await wrong(5)
    locked = await client.post(
        "/api/v1/auth/step-up/totp",
        json={"code": _next_code(secret)},
        headers=headers,
    )
    assert locked.status_code == 429
    assert locked.json() == {"detail": "SIGN_IN_LOCKED"}


# ---------------------------------------------------------------------------
# An account that signs in without a password
# ---------------------------------------------------------------------------


async def _passwordless(session: AsyncSession, email: str) -> User:
    return await create_user(
        session,
        email=email,
        hashed_password=None,
        status=UserStatus.active,
        email_verified=True,
    )


async def test_turning_it_off_from_a_new_sign_in_waits(
    client: AsyncClient, session: AsyncSession
):
    """Held, the factor stays. Made once due, it goes, and every other session
    goes with it but the one that asked. A factor confirmed after the request
    is not the one it asked about, and stays."""
    from app.models.platform.auth_session import AuthSession
    from app.services.auth import held_changes
    from app.services.auth import sessions as session_service
    from app.services.auth import totp as totp_service

    user, secret, codes = await _enrol(client, session, "held-off@example.com")
    user_id = user.id
    mine = await session_service.create_session(
        session, user_id=user_id, amr=["pwd"], satisfied_providers=[]
    )
    elsewhere = await session_service.create_session(
        session, user_id=user_id, amr=["pwd"], satisfied_providers=[]
    )
    await session.commit()
    mine_id, elsewhere_id = mine.session.id, elsewhere.session.id
    headers = {"Authorization": f"Bearer {get_auth_token(user, session_id=mine_id)}"}

    held = await client.post(
        "/api/v1/auth/totp/disable",
        json={"current_password": PASSWORD, "code": _next_code(secret)},
        headers=headers,
    )
    assert held.status_code == 202, held.text
    assert held.json()["held"]["kind"] == "second_factor_off"
    assert await totp_service.is_enrolled(session, user_id=user_id)

    factor = await totp_service.get_factor(session, user_id=user_id)
    assert factor is not None
    factor.confirmed_at = datetime.now(UTC)
    session.add(factor)
    await session.commit()
    due = datetime.now(UTC) + held_changes.HOLD_FOR
    assert await held_changes.apply_due(session, now=due) == 0
    assert await totp_service.is_enrolled(session, user_id=user_id)

    held = await client.post(
        "/api/v1/auth/totp/disable",
        json={"current_password": PASSWORD, "recovery_code": codes[0]},
        headers=headers,
    )
    assert held.status_code == 202, held.text
    due = datetime.now(UTC) + held_changes.HOLD_FOR
    assert await held_changes.apply_due(session, now=due) == 1
    session.expire_all()
    assert not await totp_service.is_enrolled(session, user_id=user_id)
    assert (await session.get(AuthSession, mine_id)).revoked_at is None
    assert (await session.get(AuthSession, elsewhere_id)).revoked_at is not None
