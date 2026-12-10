"""Proving it is you at the prompt, and the actions that ask for it.

Every route behind ``require_proof`` refuses a session that has proved
nothing, however fresh its sign-in, and answers one that proved it at the
prompt. A ``once`` action spends the proof; a ``stamp`` one leaves it for two
hours. The password's own step-up shares the sign-in's lock.
"""

from datetime import UTC, datetime, timedelta

from httpx2 import AsyncClient, Response
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.v1.platform_endpoints.proof import ProofMode
from app.core.login_methods import LoginMethod
from app.core.security import get_password_hash
from app.models.platform.auth_session import AuthSession
from app.models.platform.guild import CommunityRole
from app.models.platform.user import User
from app.models.platform.user_email import UserEmail
from app.services.auth import addresses, sign_in_locks
from app.services.auth import sessions as session_service
from app.services.auth import totp as totp_service
from app.services.platform import app_settings as app_settings_service
from app.services.platform import rules
from app.testing import (
    create_guild,
    create_guild_membership,
    create_passkey,
    create_user,
    get_auth_token,
    signed_in_headers,
)

PASSWORD = "correct-horse-battery-staple"
NEW_PASSWORD = "a-different-horse-entirely"
STEP_UP = "/api/v1/auth/step-up/password"
ENROL = "/api/v1/auth/totp/enroll"
REGENERATE = "/api/v1/auth/recovery-codes/regenerate"
#: What a passkey answered at the prompt records.
PASSKEY_PROOF = ["hwk", "mfa"]


async def _account(
    session: AsyncSession, email: str, *, password: str | None = None
) -> User:
    return await create_user(
        session,
        email=email,
        hashed_password=get_password_hash(password) if password else None,
        email_verified=True,
    )


async def _headers(
    session: AsyncSession, user: User, *, minutes_ago: float | None = 0.0
) -> dict[str, str]:
    """Headers naming a real session row, signed into just now, whose proof at
    the prompt was made ``minutes_ago`` minutes back, or never (``None``)."""
    return await signed_in_headers(
        session,
        user,
        amr=["webauthn"],
        proved_with=None if minutes_ago is None else PASSKEY_PROOF,
        proved_at=None
        if minutes_ago is None
        else datetime.now(UTC) - timedelta(minutes=minutes_ago),
    )


def _bearer(response: Response) -> dict[str, str]:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


# ---------------------------------------------------------------------------
# The routes behind the gate
# ---------------------------------------------------------------------------


async def _delete_account(
    client: AsyncClient, session: AsyncSession, user: User, headers: dict[str, str]
) -> Response:
    await create_passkey(session, user, credential_id=f"delete-{user.id}")
    return await client.post(
        "/api/v1/me/delete-account",
        headers=headers,
        json={"action": "soft_delete", "confirmation_text": "DELETE MY ACCOUNT"},
    )


async def _delete_guild(
    client: AsyncClient, session: AsyncSession, user: User, headers: dict[str, str]
) -> Response:
    guild = await create_guild(session, name="Winding Down")
    # Deleting a community belongs to the seat, so this is what reaches the
    # gate at all.
    await create_guild_membership(
        session, user=user, guild=guild, role=CommunityRole.superadmin
    )
    return await client.request(
        "DELETE",
        f"/api/v1/communities/{guild.id}",
        headers=headers,
        json={"confirmation_text": "DELETE COMMUNITY WINDING DOWN"},
    )


async def _begin_registration(
    client: AsyncClient, session: AsyncSession, user: User, headers: dict[str, str]
) -> Response:
    return await client.post(
        "/api/v1/auth/passkeys/register/begin", headers=headers, json={"name": "Laptop"}
    )


async def _remove_passkey(
    client: AsyncClient, session: AsyncSession, user: User, headers: dict[str, str]
) -> Response:
    row = await create_passkey(session, user, credential_id=f"one-{user.id}")
    await create_passkey(session, user, credential_id=f"two-{user.id}")
    return await client.post(f"/api/v1/auth/passkeys/{row.id}/remove", headers=headers)


async def _regenerate_codes(
    client: AsyncClient, session: AsyncSession, user: User, headers: dict[str, str]
) -> Response:
    return await client.post(REGENERATE, headers=headers)


async def _enrol_a_factor(
    client: AsyncClient, session: AsyncSession, user: User, headers: dict[str, str]
) -> Response:
    return await client.post(ENROL, headers=headers)


async def _set_a_password(
    client: AsyncClient, session: AsyncSession, user: User, headers: dict[str, str]
) -> Response:
    return await client.patch(
        "/api/v1/me", headers=headers, json={"password": NEW_PASSWORD}
    )


async def _remove_the_password(
    client: AsyncClient, session: AsyncSession, user: User, headers: dict[str, str]
) -> Response:
    user.hashed_password = get_password_hash(PASSWORD)
    session.add(user)
    await session.commit()
    await create_passkey(session, user, credential_id=f"remains-{user.id}")
    return await client.post("/api/v1/auth/password/remove", headers=headers)


async def _turn_off_the_factor(
    client: AsyncClient, session: AsyncSession, user: User, headers: dict[str, str]
) -> Response:
    from app.models.platform.user_totp import UserTotp

    session.add(UserTotp(user_id=user.id, confirmed_at=datetime.now(UTC)))
    await session.commit()
    codes = await totp_service.issue_recovery_codes(session, user_id=user.id)
    await session.commit()
    return await client.post(
        "/api/v1/auth/totp/disable", headers=headers, json={"recovery_code": codes[0]}
    )


async def _spare_address(session: AsyncSession, user: User) -> UserEmail:
    row = addresses.record_address(
        session,
        user_id=user.id,
        email=f"spare-{user.id}@example.com",
        source=addresses.SOURCE_ADDED,
        proved_by=addresses.ProvedBy.HOLDER,
        is_primary=False,
    )
    await session.commit()
    return row


async def _add_an_address(
    client: AsyncClient, session: AsyncSession, user: User, headers: dict[str, str]
) -> Response:
    settings_row = await app_settings_service.get_app_settings(session)
    settings_row.smtp_host = "smtp.example.com"
    settings_row.smtp_from_address = "noreply@example.com"
    session.add(settings_row)
    await session.commit()
    return await client.post(
        "/api/v1/me/emails",
        headers=headers,
        json={"email": f"added-{user.id}@example.com"},
    )


async def _make_an_address_primary(
    client: AsyncClient, session: AsyncSession, user: User, headers: dict[str, str]
) -> Response:
    spare = await _spare_address(session, user)
    return await client.put(f"/api/v1/me/emails/{spare.id}/primary", headers=headers)


async def _remove_an_address(
    client: AsyncClient, session: AsyncSession, user: User, headers: dict[str, str]
) -> Response:
    spare = await _spare_address(session, user)
    return await client.post(f"/api/v1/me/emails/{spare.id}/remove", headers=headers)


# Each route, what it answers once proved (the changes that wait for a new
# sign-in are held, 202), and how much one proof covers.
_GATED = [
    ("add-an-address", _add_an_address, 202, ProofMode.STAMP),
    ("make-an-address-primary", _make_an_address_primary, 202, ProofMode.ONCE),
    ("remove-an-address", _remove_an_address, 202, ProofMode.ONCE),
    ("delete-account", _delete_account, 200, ProofMode.ONCE),
    ("enrol-a-factor", _enrol_a_factor, 200, ProofMode.STAMP),
    ("delete-guild", _delete_guild, 204, ProofMode.ONCE),
    ("register-a-passkey", _begin_registration, 200, ProofMode.STAMP),
    ("remove-a-passkey", _remove_passkey, 200, ProofMode.ONCE),
    ("re-issue-the-codes", _regenerate_codes, 200, ProofMode.ONCE),
    ("set-a-password", _set_a_password, 200, ProofMode.ONCE),
    ("remove-the-password", _remove_the_password, 200, ProofMode.ONCE),
    ("turn-off-the-factor", _turn_off_the_factor, 202, ProofMode.ONCE),
]


async def test_a_sign_in_is_not_a_proof_and_a_proof_at_the_prompt_is(
    client: AsyncClient, session: AsyncSession
):
    """Every gated route refuses a session that proved nothing, signed into a
    moment ago or not, and answers one that proved it at the prompt. A
    ``once`` route spends the proof, so the session is asked again."""
    for slug, route, ok, mode in _GATED:
        client.cookies.clear()
        proved = await _account(session, f"pf-proved-{slug}@example.com")
        proved_id = proved.id
        unproved = await _account(session, f"pf-unproved-{slug}@example.com")

        answered = await route(client, session, proved, await _headers(session, proved))
        refused = await route(
            client,
            session,
            unproved,
            await _headers(session, unproved, minutes_ago=None),
        )

        assert answered.status_code == ok, (slug, answered.text)
        assert refused.status_code == 403, (slug, refused.text)
        assert refused.json()["detail"] == "RECENT_PROOF_REQUIRED", slug

        session.expire_all()
        rows = (
            await session.exec(
                select(AuthSession).where(AuthSession.user_id == proved_id)
            )
        ).all()
        spent = [row.proof_spent_at is not None for row in rows if row.proved_at]
        assert any(spent) == (mode is ProofMode.ONCE), slug
        if slug == "set-a-password":
            # The new password starts the session over, claiming only what was
            # proved at the prompt.
            live = [row.amr for row in rows if row.revoked_at is None]
            assert live == [PASSKEY_PROOF]


async def test_a_once_proof_answers_one_action_within_ten_minutes(
    client: AsyncClient, session: AsyncSession
):
    user = await _account(session, "pf-once@example.com")
    headers = await _headers(session, user, minutes_ago=9)

    assert (await client.post(REGENERATE, headers=headers)).status_code == 200
    again = await client.post(REGENERATE, headers=headers)
    assert again.status_code == 403
    assert again.json()["detail"] == "RECENT_PROOF_REQUIRED"

    stale = await _headers(session, user, minutes_ago=11)
    refused = await client.post(REGENERATE, headers=stale)
    assert refused.status_code == 403
    assert refused.json()["detail"] == "RECENT_PROOF_REQUIRED"


async def test_a_stamp_covers_two_hours_and_a_renewal_neither_ends_nor_makes_one(
    client: AsyncClient, session: AsyncSession
):
    user = await _account(session, "pf-stamp@example.com")
    user_id = user.id
    headers = await _headers(session, user, minutes_ago=119)
    for _ in range(2):
        response = await client.post(ENROL, headers=headers)
        assert response.status_code == 200, response.text

    refused = await client.post(
        ENROL, headers=await _headers(session, user, minutes_ago=121)
    )
    assert refused.status_code == 403
    assert refused.json()["detail"] == "RECENT_PROOF_REQUIRED"

    for proved, ok in ((True, 200), (False, 403)):
        issued = await session_service.create_session(
            session, user_id=user_id, amr=["webauthn"], satisfied_providers=[]
        )
        if proved:
            issued.session.proved_at = datetime.now(UTC)
            issued.session.proved_with = PASSKEY_PROOF
        await session.commit()
        rotated = await session_service.rotate_session(
            session, raw_refresh_token=issued.refresh_token
        )
        await session.commit()
        renewed = {
            "Authorization": "Bearer "
            + get_auth_token(
                user, session_id=rotated.issued.session.id, amr=["webauthn"]
            )
        }
        response = await client.post(ENROL, headers=renewed)
        assert response.status_code == ok, (proved, response.text)


async def test_the_password_proves_it_and_shares_the_sign_in_lock(
    client: AsyncClient, session: AsyncSession
):
    """Wrong answers count against the account, as they do at sign-in: once it
    is locked, the right password is refused too. Wrong answers either side of
    a right one do not add up to a lock. The right one proves it on a session
    of its own, and the session it replaced is gone."""
    user = await _account(session, "pf-locked@example.com", password=PASSWORD)
    headers = await signed_in_headers(session, user)
    for _ in range(sign_in_locks.LOCK_AFTER_FAILURES):
        response = await client.post(
            STEP_UP, json={"password": "not-it"}, headers=headers
        )
        assert response.status_code == 400
        assert response.json()["detail"] == "USER_CURRENT_PASSWORD_INCORRECT"
    response = await client.post(STEP_UP, json={"password": PASSWORD}, headers=headers)
    assert response.status_code == 429
    assert response.json()["detail"] == "SIGN_IN_LOCKED"

    recount = await _account(session, "pf-recount@example.com", password=PASSWORD)
    recount_id = recount.id
    headers = await signed_in_headers(session, recount)
    for _ in range(2):
        client.cookies.clear()
        for _ in range(sign_in_locks.LOCK_AFTER_FAILURES - 1):
            response = await client.post(
                STEP_UP, json={"password": "not-it"}, headers=headers
            )
            assert response.json()["detail"] == "USER_CURRENT_PASSWORD_INCORRECT"
        response = await client.post(
            STEP_UP, json={"password": PASSWORD}, headers=headers
        )
        assert response.status_code == 200, response.text
        headers = _bearer(response)

    client.cookies.clear()
    assert (await client.post(ENROL, headers=headers)).status_code == 200
    session.expire_all()
    live = (
        await session.exec(
            select(AuthSession).where(
                AuthSession.user_id == recount_id, AuthSession.revoked_at.is_(None)
            )
        )
    ).all()
    assert [row.proved_with for row in live] == [["pwd"]]


async def test_a_password_nobody_signs_in_with_proves_nothing(
    client: AsyncClient, session: AsyncSession
):
    """The account says whether its password is a way to prove it, which the
    prompt reads to decide whether to offer it. Where the deployment takes no
    password, one the account still holds is not a way in, and neither is an
    account with none."""
    user = await _account(session, "pf-withdrawn@example.com", password=PASSWORD)
    headers = await signed_in_headers(session, user)
    nobody = await _account(session, "pf-nopassword@example.com")

    before = await client.get("/api/v1/me", headers=headers)
    assert before.json()["password_confirms"] is True
    refused = await client.post(
        STEP_UP,
        json={"password": PASSWORD},
        headers=await signed_in_headers(session, nobody),
    )
    assert refused.status_code == 400
    assert refused.json()["detail"] == "PASSWORD_NOT_HELD"

    await rules.put(
        session,
        "login_methods",
        frozenset({LoginMethod.sso, LoginMethod.totp, LoginMethod.passkey}),
    )
    await session.commit()
    after = await client.get("/api/v1/me", headers=headers)
    assert after.json()["has_password"] is True
    assert after.json()["password_confirms"] is False
    refused = await client.post(STEP_UP, json={"password": PASSWORD}, headers=headers)
    assert refused.status_code == 400
    assert refused.json()["detail"] == "PASSWORD_NOT_HELD"
