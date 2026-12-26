"""Proving it is you again before an action that changes how the account is
signed into, ends something for good, or issues a grant.

One gate for every such route. A sign-in is never the proof: the person proves
it at the prompt, with any way in the account holds (its password, a passkey,
its authenticator, an emailed code, or its identity provider), each of which is
a step-up that records the proof on the session
(``session_opening.upgrade_session``). The route names how much a proof covers:

- :attr:`ProofMode.STAMP` for :data:`PROOF_STAMP` after the proof, for every
  such action, without spending it;
- :attr:`ProofMode.ONCE` for the one action that spends it, taken within
  :data:`PROOF_ONCE` of the proof.

Refused, the answer is ``RECENT_PROOF_REQUIRED``, or ``PROOF_FACTOR_REQUIRED``
where only the account's own second factor answers. The app raises the prompt
on either and sends the refused request again once it is answered.

The password's step-up is here rather than beside the others: a password
proves the person for these actions and satisfies nothing else.
"""

from datetime import UTC, datetime, timedelta
from enum import StrEnum

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import FactorExemptUser, SystemSessionDep, require_first_party_session
from app.api.refusals import refuses
from app.api.v1.platform_endpoints.session_opening import (
    PASSWORD_LEG,
    count_wrong_answer,
    refuse_if_locked,
    require_session_row,
    upgrade_session,
)
from app.core.messages import AuthMessages, UserMessages
from app.core.rate_limit import limiter
from app.core.security import verify_password
from app.models.platform.auth_session import AuthSession
from app.models.platform.user import User
from app.schemas.platform.auth import PasswordStepUp
from app.schemas.platform.token import Token
from app.services.auth.assurance import PROVIDER_AMR_PREFIX, SECOND_FACTOR_AMR
from app.services.platform import auth_posture

router = APIRouter()

#: How long a proof covers the actions that take it as a stamp.
PROOF_STAMP = timedelta(hours=2)
#: How long a proof waits for the one action that spends it: long enough to go
#: to an identity provider's page and come back.
PROOF_ONCE = timedelta(minutes=10)


class ProofMode(StrEnum):
    """How much one proof covers."""

    STAMP = "stamp"
    ONCE = "once"


def _answered_by_a_factor(proved_with: list[str]) -> bool:
    """Whether the proof was the account's own second factor: a passkey, an
    authenticator code or a recovery code. A provider's say-so does not count,
    whatever it asserts."""
    return SECOND_FACTOR_AMR in proved_with and not any(
        value.startswith(PROVIDER_AMR_PREFIX) for value in proved_with
    )


async def require_proof(
    request: Request,
    system_session: AsyncSession,
    user: User,
    *,
    mode: ProofMode,
    factor_only: bool = False,
) -> None:
    """Refuse unless the session the request is on holds a proof for this.

    The session is the one the request's own access token names, live and the
    caller's. A :attr:`ProofMode.ONCE` action spends the proof and commits that
    before the action runs, so a proof answers one action even where the
    action then fails.
    """
    session_id = require_session_row(request)
    now = datetime.now(UTC)
    window = PROOF_STAMP if mode is ProofMode.STAMP else PROOF_ONCE
    row = await system_session.get(
        AuthSession,
        session_id,
        with_for_update=mode is ProofMode.ONCE,
        populate_existing=True,
    )
    proved = (
        row is not None
        and row.user_id == user.id
        and row.revoked_at is None
        and row.proved_at is not None
        and now - row.proved_at <= window
        and (mode is ProofMode.STAMP or row.proof_spent_at is None)
        and (not factor_only or _answered_by_a_factor(row.proved_with or []))
    )
    if not proved:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                AuthMessages.PROOF_FACTOR_REQUIRED
                if factor_only
                else AuthMessages.RECENT_PROOF_REQUIRED
            ),
        )
    if mode is ProofMode.ONCE:
        assert row is not None
        row.proof_spent_at = now
        await system_session.commit()


@router.post(
    "/step-up/password",
    response_model=Token,
    responses=refuses(
        {
            400: [
                AuthMessages.PASSWORD_NOT_HELD,
                UserMessages.CURRENT_PASSWORD_INCORRECT,
            ],
            403: [AuthMessages.ACCOUNT_LIMIT_REACHED],
            429: [AuthMessages.SIGN_IN_LOCKED],
            503: [AuthMessages.SESSION_STORE_UNAVAILABLE],
        }
    ),
)
@limiter.limit("10/15minutes")
async def step_up_with_password(
    request: Request,
    response: Response,
    current_user: FactorExemptUser,
    system_session: SystemSessionDep,
    payload: PasswordStepUp,
    _first_party: str = Depends(require_first_party_session),
) -> Token:
    """Prove it is you with the account's password.

    Only where the password is a way in (``auth_posture.password_confirms``).
    It shares the sign-in's lock: a locked account is refused, a wrong password
    counts toward the lock, and the right one starts the count over.
    """
    if not await auth_posture.password_confirms(system_session, current_user):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=AuthMessages.PASSWORD_NOT_HELD,
        )
    await refuse_if_locked(system_session, current_user.id)
    if not verify_password(payload.password, current_user.hashed_password):
        await count_wrong_answer(system_session, current_user.id)
        # 400 rather than 401: the person is signed in, and a 401 reads to the
        # app as a session that ended.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=UserMessages.CURRENT_PASSWORD_INCORRECT,
        )
    return await upgrade_session(
        request,
        response,
        system_session,
        user=current_user,
        add_amr=PASSWORD_LEG.amr,
    )
