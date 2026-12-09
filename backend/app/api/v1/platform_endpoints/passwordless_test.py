"""Giving the password up, and getting one back with a recovery code.

What these cover is the surface either side of the change: what an account has
to hold before it may let its password go, what happens to the sessions and the
device it was done from, and the one answer every refused recovery gets.
"""

from unittest.mock import AsyncMock

from httpx2 import AsyncClient, Response
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.login_methods import LoginMethod
from app.core.messages import PasswordMessages
from app.core.security import (
    REFRESH_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    get_password_hash,
)
from app.models.platform.auth_session import AuthSession
from app.models.platform.email_outbox import EmailOutboxItem
from app.models.platform.mfa_recovery_code import MfaRecoveryCode
from app.models.platform.sign_in_lock import SignInLock
from app.models.platform.user import User, UserStatus
from app.models.platform.user_passkey import UserPasskey
from app.services import email as email_service
from app.services.auth import sessions as session_service
from app.services.auth import sign_in_locks
from app.services.auth import totp as totp_service
from app.services.platform import rules, user_tokens
from app.testing import (
    create_user,
    emitted,
    get_auth_headers,
    signed_in_headers,
)

PASSWORD = "correct-horse-battery-staple"
NEW_PASSWORD = "a-different-horse-entirely"

REMOVE = "/api/v1/auth/password/remove"
RECOVER = "/api/v1/auth/password/recover"


async def _account(
    session: AsyncSession,
    email: str,
    *,
    password: str | None = PASSWORD,
    status: UserStatus = UserStatus.active,
) -> User:
    return await create_user(
        session,
        email=email,
        hashed_password=get_password_hash(password) if password else None,
        status=status,
        email_verified=True,
    )


async def _seed_passkey(
    session: AsyncSession, user: User, *, credential_id: str = "way-in"
) -> UserPasskey:
    """A registered credential, written straight in.

    The ceremony belongs to the library and is covered where it is run; what
    matters here is only that the account holds one.
    """
    row = UserPasskey(
        user_id=user.id,
        credential_id=f"{credential_id}-{user.id}".encode(),
        public_key=b"public-key-bytes",
        rp_id="localhost",
        sign_count=0,
        transports=["internal"],
        name="Laptop",
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


async def _withdraw_passkeys(session: AsyncSession) -> None:
    """Leave the deployment permitting the other three."""
    await rules.put(
        session,
        "login_methods",
        frozenset({LoginMethod.password, LoginMethod.sso, LoginMethod.totp}),
    )
    await session.commit()


async def _issue_codes(session: AsyncSession, user: User) -> list[str]:
    codes = await totp_service.issue_recovery_codes(session, user_id=user.id)
    await session.commit()
    return codes


async def _another_session(session: AsyncSession, user: User) -> AuthSession:
    issued = await session_service.create_session(
        session, user_id=user.id, amr=["pwd"], satisfied_providers=[]
    )
    await session.commit()
    return issued.session


async def _proved(session: AsyncSession, user: User) -> dict[str, str]:
    """Headers naming a session that proved it is the account at the prompt."""
    return await signed_in_headers(session, user, proved_with=["hwk", "mfa"])


async def _sign_in(
    client: AsyncClient, email: str, password: str = PASSWORD
) -> Response:
    return await client.post(
        "/api/v1/auth/token", data={"username": email, "password": password}
    )


def _events(
    written: list[dict], user_id: int, event_type: AuditEventType
) -> list[dict]:
    """Every record of one kind naming this account, as actor or as target.

    A refused recovery is unauthenticated, so the account it named is the
    target rather than the actor; a change the account made itself is the
    other way round.
    """
    return [
        envelope
        for envelope in written
        if envelope["event_type"] == event_type.value
        and user_id in (envelope["actor_user_id"], envelope["target_user_id"])
    ]


# ---------------------------------------------------------------------------
# Giving the password up
# ---------------------------------------------------------------------------


async def test_the_password_stays_where_it_cannot_go(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """An account with nothing else to sign in with keeps its password — and a
    passkey this deployment stopped accepting is not something else. An
    account holding none has nothing to remove. The answer hands back a
    replacement session in cookies, which the native app does not carry, so
    the route asks for a browser. The password goes in the same transaction as
    the session that replaces this device's, so neither lands without the
    other."""
    only = await _account(session, "pl-only@example.com")
    only_id = only.id
    only_headers = get_auth_headers(only)
    response = await client.post(REMOVE, headers=only_headers)
    assert response.status_code == 409
    assert response.json()["detail"] == "PASSWORD_IS_LAST_METHOD"

    nothing = await _account(session, "pl-nopw@example.com", password=None)
    await _seed_passkey(session, nothing)
    response = await client.post(REMOVE, headers=get_auth_headers(nothing))
    assert response.status_code == 400
    assert response.json()["detail"] == "PASSWORD_NOT_HELD"

    device = await _account(session, "pl-device@example.com")
    device_id = device.id
    await _seed_passkey(session, device)
    response = await client.post(
        REMOVE,
        headers={
            **get_auth_headers(device),
            "Origin": "https://studio.beyonders.initiative",
        },
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "SESSION_REQUIRED"

    session.expire_all()
    account = await session.get(User, device_id)
    assert account is not None
    assert account.hashed_password is not None

    stranded = await _account(session, "pl-nosession@example.com")
    stranded_id = stranded.id
    hash_before = stranded.hashed_password
    await _seed_passkey(session, stranded)
    stranded_headers = await _proved(session, stranded)

    async def fail(*args, **kwargs):
        raise RuntimeError("no session store")

    monkeypatch.setattr(session_service, "create_session", fail)

    response = await client.post(REMOVE, headers=stranded_headers)
    assert response.status_code == 503
    assert response.json()["detail"] == "SESSION_STORE_UNAVAILABLE"

    session.expire_all()
    account = await session.get(User, stranded_id)
    assert account is not None
    assert account.hashed_password == hash_before

    only = await session.get(User, only_id)
    assert only is not None
    await _seed_passkey(session, only)
    await _withdraw_passkeys(session)
    response = await client.post(REMOVE, headers=only_headers)
    assert response.status_code == 409
    assert response.json()["detail"] == "PASSWORD_IS_LAST_METHOD"


async def test_the_allowance_is_the_account_s_not_the_address_s(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """Two accounts behind one address: one running out leaves the other its
    own allowance."""
    from app.core.rate_limit import limiter

    monkeypatch.setattr(limiter, "enabled", True)
    monkeypatch.setattr(limiter, "_default_limits", [])
    limiter.reset()
    spent = await _account(session, "pl-spent@example.com")
    neighbour = await _account(session, "pl-neighbour@example.com")

    try:
        for _ in range(5):
            response = await client.post(
                REMOVE,
                headers=get_auth_headers(spent),
            )
            assert response.status_code == 409
        response = await client.post(REMOVE, headers=get_auth_headers(spent))
        assert response.status_code == 429

        response = await client.post(
            REMOVE,
            headers=get_auth_headers(neighbour),
        )
        assert response.status_code == 409
    finally:
        limiter.reset()


async def test_removing_leaves_a_full_set_and_keeps_this_device_signed_in(
    client: AsyncClient, session: AsyncSession, capfd, monkeypatch
):
    """The set is issued at the moment the account becomes passwordless only if
    it has none: one that is enrolled already has a set, and it is still good.
    A code is how a passwordless account gets a password back, so an account
    down to its last few leaves with a full set rather than those few. The
    device it was done from stays signed in on a replacement session, the
    others are signed out, and the account is told by letter."""
    enrolled = await _account(session, "pl-hascodes@example.com")
    enrolled_id = enrolled.id
    await _seed_passkey(session, enrolled)
    await _issue_codes(session, enrolled)

    response = await client.post(REMOVE, headers=await _proved(session, enrolled))
    assert response.status_code == 200, response.text
    assert response.json()["codes"] == []

    session.expire_all()
    assert (
        await totp_service.remaining_recovery_codes(session, user_id=enrolled_id)
        == totp_service.RECOVERY_CODE_COUNT
    )

    thin = await _account(session, "pl-thin@example.com")
    thin_id = thin.id
    await _seed_passkey(session, thin)
    await _issue_codes(session, thin)
    held = (
        await session.exec(
            select(MfaRecoveryCode).where(MfaRecoveryCode.user_id == thin_id)
        )
    ).all()
    for row in held[totp_service.LOW_ON_RECOVERY_CODES - 1 :]:
        await session.delete(row)
    await session.commit()

    response = await client.post(REMOVE, headers=await _proved(session, thin))
    assert response.status_code == 200, response.text
    assert len(response.json()["codes"]) == totp_service.RECOVERY_CODE_COUNT

    session.expire_all()
    assert (
        await totp_service.remaining_recovery_codes(session, user_id=thin_id)
        == totp_service.RECOVERY_CODE_COUNT
    )

    monkeypatch.setattr(email_service, "email_configured", AsyncMock(return_value=True))
    client.cookies.clear()
    user = await _account(session, "pl-remove@example.com")
    user_id = user.id
    version_before = user.token_version
    await _seed_passkey(session, user)
    elsewhere_id = (await _another_session(session, user)).id

    # A real sign-in, so the session this is done from is one the server wrote,
    # and the password proved at the prompt on it.
    assert (await _sign_in(client, "pl-remove@example.com")).status_code == 200
    proved = await client.post(
        "/api/v1/auth/step-up/password", json={"password": PASSWORD}
    )
    assert proved.status_code == 200, proved.text
    capfd.readouterr()

    response = await client.post(REMOVE)
    assert response.status_code == 200, response.text
    assert len(response.json()["codes"]) == totp_service.RECOVERY_CODE_COUNT
    assert SESSION_COOKIE_NAME in response.cookies
    assert REFRESH_COOKIE_NAME in response.cookies

    # The caller carries on, on the cookies the answer set.
    mine = await client.get("/api/v1/me")
    assert mine.status_code == 200, mine.text
    assert mine.json()["id"] == user_id

    session.expire_all()
    account = await session.get(User, user_id)
    assert account is not None
    assert account.hashed_password is None
    assert account.password_set_at is None
    assert account.token_version == version_before + 1

    rows = (
        await session.exec(select(AuthSession).where(AuthSession.user_id == user_id))
    ).all()
    live = [row for row in rows if row.revoked_at is None]
    assert len(live) == 1
    # What this device had already proved carries into the one that replaces it.
    assert live[0].amr == ["pwd"]
    assert live[0].id != elsewhere_id

    written = emitted(capfd)
    assert len(_events(written, user_id, AuditEventType.AUTH_PASSWORD_REMOVED)) == 1
    assert (
        len(_events(written, user_id, AuditEventType.AUTH_RECOVERY_CODES_ISSUED)) == 1
    )
    # One letter, to the account's one address.
    letters = (
        await session.exec(
            select(EmailOutboxItem).where(EmailOutboxItem.security.is_(True))
        )
    ).all()
    assert [letter.user_id for letter in letters] == [user_id]


# ---------------------------------------------------------------------------
# Getting one back with a recovery code
# ---------------------------------------------------------------------------


async def test_a_refused_recovery_leaves_the_account_as_it_was(
    client: AsyncClient, session: AsyncSession, capfd, monkeypatch
):
    """An account holding a password recovers by mail instead, and a locked one
    answers with the lock first. A code that does not match is refused as an
    address nobody holds is, and written down against the account it named.
    An account that is not active cannot recover, and the password policy runs
    before the code is spent. The password, the spent code and the retired
    sessions share one commit on the system engine, so a write that does not
    land leaves all three."""
    holder = await _account(session, "pl-haspw@example.com")
    holder_id = holder.id
    codes = await _issue_codes(session, holder)
    body = {
        "email": "pl-haspw@example.com",
        "recovery_code": codes[0],
        "password": NEW_PASSWORD,
    }

    response = await client.post(RECOVER, json=body)
    assert response.status_code == 400
    assert response.json()["detail"] == "RECOVERY_CODE_INVALID"

    for _ in range(sign_in_locks.LOCK_AFTER_FAILURES):
        await sign_in_locks.record_failure(session, holder_id)
    await session.commit()
    response = await client.post(RECOVER, json=body)
    assert response.status_code == 429
    assert response.json()["detail"] == "SIGN_IN_LOCKED"

    mistaken = await _account(session, "pl-badcode@example.com", password=None)
    mistaken_id = mistaken.id
    await _issue_codes(session, mistaken)

    nobody = await client.post(
        RECOVER,
        json={
            "email": "nobody@example.com",
            "recovery_code": "aaaaa-bbbbb-ccccc-ddddd",
            "password": NEW_PASSWORD,
        },
    )
    assert nobody.status_code == 400
    assert nobody.json()["detail"] == "RECOVERY_CODE_INVALID"
    capfd.readouterr()

    response = await client.post(
        RECOVER,
        json={
            "email": "pl-badcode@example.com",
            "recovery_code": "aaaaa-bbbbb-ccccc-ddddd",
            "password": NEW_PASSWORD,
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "RECOVERY_CODE_INVALID"

    refusals = _events(
        emitted(capfd), mistaken_id, AuditEventType.AUTH_SECOND_FACTOR_FAILED
    )
    assert len(refusals) == 1
    assert refusals[0]["target_user_id"] == mistaken_id
    assert refusals[0]["detail"] == {
        "method": "recovery_code",
        "during": "recover",
    }

    for email, status, password, code, detail in (
        (
            "pl-inactive@example.com",
            UserStatus.deactivated,
            NEW_PASSWORD,
            400,
            "RECOVERY_CODE_INVALID",
        ),
        (
            "pl-policy@example.com",
            UserStatus.active,
            "short",
            422,
            PasswordMessages.TOO_SHORT,
        ),
    ):
        refused = await _account(session, email, password=None, status=status)
        refused_id = refused.id
        codes = await _issue_codes(session, refused)

        response = await client.post(
            RECOVER,
            json={"email": email, "recovery_code": codes[0], "password": password},
        )
        assert response.status_code == code, email
        assert response.json()["detail"] == detail, email

        session.expire_all()
        # The code was not spent: nothing about the account changed.
        assert (
            await totp_service.remaining_recovery_codes(session, user_id=refused_id)
            == totp_service.RECOVERY_CODE_COUNT
        ), email

    async def fail(*args, **kwargs):
        raise RuntimeError("no system engine")

    monkeypatch.setattr(user_tokens, "revoke_user_sessions", fail)

    unlanded = await _account(session, "pl-norecover@example.com", password=None)
    unlanded_id = unlanded.id
    stamp_before = unlanded.updated_at
    codes = await _issue_codes(session, unlanded)

    response = await client.post(
        RECOVER,
        json={
            "email": "pl-norecover@example.com",
            "recovery_code": codes[0],
            "password": NEW_PASSWORD,
        },
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "SESSION_STORE_UNAVAILABLE"

    session.expire_all()
    account = await session.get(User, unlanded_id)
    assert account is not None
    assert account.hashed_password is None
    assert account.password_set_at is None
    # The stamp is staged with the password rather than written after it, so
    # it rolls back with everything else.
    assert account.updated_at == stamp_before
    # The code it presented is still good, so the same one works on the retry.
    assert (
        await totp_service.remaining_recovery_codes(session, user_id=unlanded_id)
        == totp_service.RECOVERY_CODE_COUNT
    )


async def test_recovering_sets_the_password_and_clears_the_sessions(
    client: AsyncClient, session: AsyncSession, capfd
):
    """The code stands in for the password, as the mailed link does, so the
    wrong answers counted before it start over along with everything else."""
    user = await _account(session, "pl-recover@example.com", password=None)
    user_id = user.id
    codes = await _issue_codes(session, user)
    elsewhere_id = (await _another_session(session, user)).id
    await sign_in_locks.record_failure(session, user_id)
    await session.commit()
    capfd.readouterr()

    response = await client.post(
        RECOVER,
        json={
            "email": "pl-recover@example.com",
            "recovery_code": codes[0],
            "password": NEW_PASSWORD,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "reset"

    session.expire_all()
    assert (
        await totp_service.remaining_recovery_codes(session, user_id=user_id)
        == totp_service.RECOVERY_CODE_COUNT - 1
    )
    retired = await session.get(AuthSession, elsewhere_id)
    assert retired is not None
    assert retired.revoked_at is not None
    assert await session.get(SignInLock, user_id) is None

    written = emitted(capfd)
    used = _events(written, user_id, AuditEventType.AUTH_RECOVERY_CODE_USED)
    assert len(used) == 1
    assert used[0]["detail"]["remaining"] == (totp_service.RECOVERY_CODE_COUNT - 1)
    changed = _events(written, user_id, AuditEventType.AUTH_PASSWORD_CHANGED)
    assert len(changed) == 1
    assert changed[0]["detail"] == {"via": "recovery_code"}

    # No session was opened here; the password is what signs the account in.
    signed_in = await _sign_in(client, "pl-recover@example.com", NEW_PASSWORD)
    assert signed_in.status_code == 200, signed_in.text
