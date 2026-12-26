"""Registering, naming and removing the account's passkeys — and signing in.

Mounted under ``/auth`` beside the second factor. Two surfaces in one file
because they are two halves of one thing: the managing routes give an account
something to sign in *with*, and the two ``authenticate`` routes are where it
is presented.

The sign-in pair is unauthenticated and names nobody. The authenticator offers
what it holds for this deployment's domain, the assertion says which credential
answered, and the account is read off that credential — so the challenge the
ceremony begins with belongs to no account at all.

Every route runs on the system engine: ``user_passkeys`` is app_admin-only,
because a credential is presented while signing in, before there is anybody to
scope a policy to.
"""

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from webauthn.helpers import bytes_to_base64url

from app.api.deps import (
    CurrentUser,
    FactorExemptUser,
    SystemSessionDep,
    require_first_party_session,
)
from app.api.refusals import refuses
from app.api.v1.platform_endpoints.change_assessment import is_risky
from app.api.v1.platform_endpoints.held_changes import (
    HELD_OUTCOME,
    held_response,
    hold_change,
)
from app.api.v1.platform_endpoints.proof import ProofMode, require_proof
from app.api.v1.platform_endpoints.session_opening import (
    open_session,
    record_sign_in_failure,
    require_passkeys_allowed,
    require_session_row,
    upgrade_session,
)
from app.core.audit_events import AuditEventType
from app.core.login_methods import LoginMethod
from app.core.messages import AuthMessages, CommonMessages, SettingsMessages
from app.core.rate_limit import limiter
from app.core.user_display import handle_of
from app.db.session import get_session
from app.models.platform.account_change_hold import HeldChangeKind
from app.models.platform.user import User, may_sign_in
from app.models.platform.user_passkey import UserPasskey
from app.schemas.platform.passkey import (
    PasskeyAuthenticationOptions,
    PasskeyList,
    PasskeyRead,
    PasskeyRegisterFinish,
    PasskeyRegisterStart,
    PasskeyRegistrationOptions,
    PasskeyRename,
    PasskeySignInFinish,
    PasskeySignInStart,
    PasskeyStepUpFinish,
)
from app.schemas.platform.token import Token
from app.schemas.platform.user import HeldChangeOutcome
from app.services import audit as audit_service
from app.services import email as email_service
from app.services.auth import account_changes, addresses, held_changes
from app.services.auth import challenges as challenge_service
from app.services.auth import identity as identity_service
from app.services.auth import passkeys as passkey_service
from app.services.auth.assurance import passkey_amr
from app.services.platform import auth_posture

logger = logging.getLogger(__name__)

router = APIRouter()

SessionDep = Annotated[AsyncSession, Depends(get_session)]
#: Adding and removing a way in are done by the person in a session of their
#: own rather than through a standing credential.
FirstPartyOnly = Depends(require_first_party_session)

#: The purposes each finish route will answer for. Kept apart so a ceremony
#: begun for one cannot be finished as the other.
_REGISTER_PURPOSES = (challenge_service.ChallengePurpose.passkey_register,)
_SIGN_IN_PURPOSES = (challenge_service.ChallengePurpose.passkey_sign_in,)
_STEP_UP_PURPOSES = (challenge_service.ChallengePurpose.passkey_step_up,)


def _read(row: UserPasskey) -> PasskeyRead:
    return PasskeyRead.model_validate(row, from_attributes=True)


def _registration_invalid() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=AuthMessages.PASSKEY_REGISTRATION_INVALID,
    )


def _sign_in_invalid() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=AuthMessages.PASSKEY_SIGN_IN_INVALID,
    )


def _limit_reached() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=AuthMessages.PASSKEY_LIMIT_REACHED,
    )


@router.get("/passkeys", response_model=PasskeyList)
async def list_passkeys(
    current_user: FactorExemptUser,
    session: SessionDep,
    system_session: SystemSessionDep,
) -> PasskeyList:
    """The account's passkeys, oldest first."""
    rows = await passkey_service.list_for_user(system_session, user_id=current_user.id)
    return PasskeyList(
        passkeys=[_read(row) for row in rows],
        limit=passkey_service.MAX_PASSKEYS_PER_USER,
        site_supported=passkey_service.site_refusal() is None,
        offered=await auth_posture.login_method_allowed(session, LoginMethod.passkey),
    )


@router.post(
    "/passkeys/register/begin",
    response_model=PasskeyRegistrationOptions,
    responses=refuses(
        {
            400: [AuthMessages.PASSKEY_SITE_UNSUPPORTED],
            403: [
                AuthMessages.RECENT_PROOF_REQUIRED,
                SettingsMessages.LOGIN_METHOD_NOT_PERMITTED,
            ],
            409: [AuthMessages.PASSKEY_LIMIT_REACHED],
            422: [CommonMessages.RESERVED_SIGIL_IN_NAME],
        }
    ),
)
@limiter.limit("10/15minutes")
async def begin_passkey_registration(
    request: Request,
    current_user: FactorExemptUser,
    session: SessionDep,
    system_session: SystemSessionDep,
    payload: PasskeyRegisterStart,
    _first_party: str = FirstPartyOnly,
) -> PasskeyRegistrationOptions:
    """Options for the browser to make a new credential with.

    The challenge inside them stands for a few minutes and is spent when the
    credential comes back. Beginning again issues another.

    The name arrives here as well as on the finish route, so a name this
    deployment will not keep is answered before the browser makes anything.
    The one stored is the one finish carries.
    """
    await require_passkeys_allowed(session)
    await require_proof(request, system_session, current_user, mode=ProofMode.STAMP)

    # What the credential manager lists the account under. The address the
    # person signs in with where there is one, so two entries for the same
    # deployment are told apart; the handle otherwise.
    account_name = (
        await addresses.primary_address(system_session, user_id=current_user.id)
        or current_user.username
    )

    try:
        ceremony = await passkey_service.begin_registration(
            system_session,
            user_id=current_user.id,
            account_name=account_name,
            display_name=handle_of(current_user),
        )
    except passkey_service.PasskeyLimitReached:
        raise _limit_reached() from None

    # The challenge is stored as the browser will write it back — the same
    # unpadded base64url the options carry — so the finish route can look the
    # row up by what it reads out of the signed client data.
    await challenge_service.create(
        system_session,
        user_id=current_user.id,
        purpose=challenge_service.ChallengePurpose.passkey_register,
        value=bytes_to_base64url(ceremony.challenge),
    )
    await system_session.commit()
    return PasskeyRegistrationOptions(options=ceremony.options)


@router.post(
    "/passkeys/register/finish",
    response_model=PasskeyRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                AuthMessages.PASSKEY_REGISTRATION_INVALID,
                AuthMessages.PASSKEY_SITE_UNSUPPORTED,
            ],
            403: [SettingsMessages.LOGIN_METHOD_NOT_PERMITTED],
            409: [AuthMessages.PASSKEY_LIMIT_REACHED],
            422: [CommonMessages.RESERVED_SIGIL_IN_NAME],
        }
    ),
)
@limiter.limit("10/15minutes")
async def finish_passkey_registration(
    request: Request,
    current_user: FactorExemptUser,
    session: SessionDep,
    system_session: SystemSessionDep,
    payload: PasskeyRegisterFinish,
    _first_party: str = FirstPartyOnly,
) -> PasskeyRead:
    """Keep the credential the browser made, under the name given."""
    await require_passkeys_allowed(session)

    registered = await passkey_service.register_against_challenge(
        system_session,
        user_id=current_user.id,
        credential=payload.credential,
        purposes=_REGISTER_PURPOSES,
    )
    if isinstance(registered, passkey_service.PresentationRefused):
        await registered.settle(system_session)
        raise _registration_invalid()

    try:
        row = await passkey_service.store(
            system_session,
            user_id=current_user.id,
            registered=registered,
            name=payload.name,
        )
    except passkey_service.PasskeyLimitReached:
        await system_session.rollback()
        raise _limit_reached() from None

    read = _read(row)
    risky = await is_risky(request, system_session, current_user)
    await audit_service.record(
        system_session,
        event_type=AuditEventType.AUTH_PASSKEY_REGISTERED,
        actor_user_id=current_user.id,
        detail={
            "passkey_id": str(row.id),
            "backed_up": registered.backed_up,
            "user_verified": registered.user_verified,
        },
    )
    await system_session.commit()
    await email_service.announce_passkey_change(
        system_session,
        current_user,
        added=True,
        name=read.name,
        record=await account_changes.change_record(
            system_session,
            user_id=current_user.id,
            risky=risky,
            undo={"kind": "passkey", "passkey_id": str(read.id)},
            any_address=True,
        ),
    )
    return read


@router.patch(
    "/passkeys/{passkey_id}",
    response_model=PasskeyRead,
    responses=refuses(
        {
            404: [AuthMessages.PASSKEY_NOT_FOUND],
            422: [CommonMessages.RESERVED_SIGIL_IN_NAME],
        }
    ),
)
@limiter.limit("30/15minutes")
async def rename_passkey(
    request: Request,
    passkey_id: uuid.UUID,
    current_user: CurrentUser,
    system_session: SystemSessionDep,
    payload: PasskeyRename,
    _first_party: str = FirstPartyOnly,
) -> PasskeyRead:
    """Give the credential another name. Nothing about signing in changes."""
    row = await passkey_service.rename(
        system_session,
        user_id=current_user.id,
        passkey_id=passkey_id,
        name=payload.name,
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=AuthMessages.PASSKEY_NOT_FOUND,
        )
    read = _read(row)
    await system_session.commit()
    return read


@router.post(
    "/passkeys/{passkey_id}/remove",
    response_model=HeldChangeOutcome,
    responses={
        **HELD_OUTCOME,
        **refuses(
            {
                403: [AuthMessages.RECENT_PROOF_REQUIRED],
                404: [AuthMessages.PASSKEY_NOT_FOUND],
                409: [
                    AuthMessages.ACCOUNT_CHANGE_PENDING,
                    AuthMessages.PASSKEY_IS_LAST_METHOD,
                ],
            }
        ),
    },
)
@limiter.limit("10/15minutes")
async def remove_passkey(
    request: Request,
    passkey_id: uuid.UUID,
    current_user: CurrentUser,
    system_session: SystemSessionDep,
    _first_party: str = FirstPartyOnly,
) -> HeldChangeOutcome | JSONResponse:
    """Forget the credential, once the person proves it is them, because a way
    in is being taken away. The account's last passkey, removed from somewhere
    the account does not yet know, waits two days (``202``)."""

    # A credential is allowed to go while something else still opens a session
    # — another passkey, a password, a provider the deployment answers for.
    # Where it is the whole of that, it stays. A deployment that has withdrawn
    # passkeys leaves such an account with nothing at all, which is the same
    # answer.
    async def refuse_the_last() -> None:
        if await identity_service.passkey_is_last_way_in(
            system_session, user_id=current_user.id
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=AuthMessages.PASSKEY_IS_LAST_METHOD,
            )

    await refuse_the_last()
    await require_proof(request, system_session, current_user, mode=ProofMode.ONCE)
    # The proof committed, letting the account go; asked again under its hold,
    # which keeps it until the passkey is gone or the change is held.
    await refuse_the_last()

    existing = await system_session.get(UserPasskey, passkey_id)
    if (
        existing is not None
        and existing.user_id == current_user.id
        and await passkey_service.count_for_user(
            system_session, user_id=current_user.id
        )
        == 1
        and await is_risky(request, system_session, current_user)
    ):
        held = await hold_change(
            request,
            system_session,
            current_user,
            kind=HeldChangeKind.last_passkey,
            passkey_id=passkey_id,
        )
        return held_response(HeldChangeOutcome(held=held))
    # Sessions are left alone: the person is where they are and has just
    # proved it.
    if not await held_changes.remove_passkey(
        system_session, current_user, passkey_id=passkey_id
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=AuthMessages.PASSKEY_NOT_FOUND,
        )
    return HeldChangeOutcome()


@router.post(
    "/passkeys/authenticate/begin",
    response_model=PasskeyAuthenticationOptions,
    responses=refuses(
        {
            400: [AuthMessages.PASSKEY_SITE_UNSUPPORTED],
            403: [SettingsMessages.LOGIN_METHOD_NOT_PERMITTED],
        }
    ),
)
# Asked on every load of a sign-in page on a browser that offers a passkey in
# its autofill, as well as by the button. It has no limit of its own: the
# server-wide default applies.
async def begin_passkey_sign_in(
    request: Request,
    session: SessionDep,
    system_session: SystemSessionDep,
    payload: PasskeySignInStart,
) -> PasskeyAuthenticationOptions:
    """Options for signing in with a passkey. Nobody is named yet: the
    authenticator offers what it holds for this site, and the assertion that
    comes back says which credential answered."""
    await require_passkeys_allowed(session)

    ceremony = passkey_service.begin_authentication()
    # No account on the row, because none is known: the challenge stands for
    # the ceremony rather than for a person, and the assertion that answers it
    # is what names one. Stored as the browser will write it back — the same
    # unpadded base64url the options carry — so the finish route can look the
    # row up by what it reads out of the signed client data. An app's sign-in
    # is bound to the app's challenge, so only the app can finish it.
    await challenge_service.create(
        system_session,
        user_id=None,
        purpose=challenge_service.ChallengePurpose.passkey_sign_in,
        value=bytes_to_base64url(ceremony.challenge),
        answer=payload.code_challenge or None,
    )
    await system_session.commit()
    return PasskeyAuthenticationOptions(options=ceremony.options)


@router.post(
    "/passkeys/authenticate/finish",
    response_model=Token,
    responses=refuses(
        {
            400: [
                AuthMessages.INACTIVE_USER,
                AuthMessages.PASSKEY_SIGN_IN_INVALID,
                AuthMessages.PASSKEY_SITE_UNSUPPORTED,
            ],
            403: [
                AuthMessages.ACCOUNT_LIMIT_REACHED,
                SettingsMessages.LOGIN_METHOD_NOT_PERMITTED,
            ],
            503: [AuthMessages.SESSION_STORE_UNAVAILABLE],
        }
    ),
)
async def finish_passkey_sign_in(
    request: Request,
    response: Response,
    session: SessionDep,
    system_session: SystemSessionDep,
    payload: PasskeySignInFinish,
) -> Token:
    """Open the session a passkey earned.

    Every ceremony verifies the person as well as the device, so an assertion
    is a multi-factor authentication on its own and no code is asked for after
    it. What answered is recorded in the session's ``amr``.
    """
    await require_passkeys_allowed(session)

    presented = await passkey_service.present_against_challenge(
        system_session,
        user_id=None,
        credential=payload.credential,
        purposes=_SIGN_IN_PURPOSES,
        code_verifier=payload.code_verifier,
    )
    if isinstance(presented, passkey_service.PresentationRefused):
        if presented.reason is not None:
            # Recorded against the account the credential belongs to where the
            # id named a row, and against nobody where it named none — the
            # credential is the only thing that would have said who. The client
            # is answered the same either way. The record commits on its own,
            # with the attempt the claim counted. A credential this deployment
            # holds no row for, and one made under another domain, say nothing
            # about the account the record names, so neither counts toward the
            # repeated-refusal rule.
            await record_sign_in_failure(
                system_session,
                (
                    await system_session.get(User, presented.user_id)
                    if presented.user_id is not None
                    else None
                ),
                method="passkey",
                reason=presented.reason,
            )
        else:
            await presented.settle(system_session)
        raise _sign_in_invalid()

    user = await system_session.get(User, presented.user_id)
    # See SIGN_IN_STATUSES: a deletion is called off by its holder signing in,
    # unless the account's own age answer closed it (may_sign_in).
    if user is None or not may_sign_in(user):
        # No session to open, so the spent challenge and the counter the
        # assertion moved go back with the transaction and the refusal is
        # recorded on its own. The account is read again because the rollback
        # expired the row. The attempt the claim counted goes back with it; the
        # server-wide default rate limit applies to this path.
        await system_session.rollback()
        await record_sign_in_failure(
            system_session,
            await system_session.get(User, presented.user_id),
            method="passkey",
            reason="inactive",
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=AuthMessages.INACTIVE_USER
        )
    user_id, token_version = user.id, user.token_version

    # The spent challenge and the credential's counter commit with the session.
    return await open_session(
        request,
        response,
        system_session,
        user_id=user_id,
        token_version=token_version,
        amr=passkey_amr(backed_up=presented.backed_up),
        audit_detail={"method": "passkey", "passkey_id": presented.passkey_id},
        device_name=payload.device_name.strip() or None,
    )


@router.post(
    "/step-up/passkey/begin",
    response_model=PasskeyAuthenticationOptions,
    responses=refuses(
        {
            400: [
                AuthMessages.PASSKEY_NOT_FOUND,
                AuthMessages.PASSKEY_SITE_UNSUPPORTED,
            ],
            403: [SettingsMessages.LOGIN_METHOD_NOT_PERMITTED],
        }
    ),
)
@limiter.limit("10/15minutes")
async def begin_passkey_step_up(
    request: Request,
    session: SessionDep,
    current_user: FactorExemptUser,
    system_session: SystemSessionDep,
    _first_party: str = FirstPartyOnly,
) -> PasskeyAuthenticationOptions:
    """Options for presenting one of this account's passkeys against the
    session already open — the allow-list names the account's own."""
    await require_passkeys_allowed(session)
    # What the ceremony would be added to, asked for before it is begun: the
    # finish route ends in an upgrade, which has nothing to upgrade unless this
    # request is on a session of its own.
    require_session_row(request)

    # Unlike a sign-in, which names nobody, there is already an account here:
    # the browser is asked for one of its credentials rather than for whatever
    # the authenticator holds for this domain. Read once and handed on, so the
    # allow-list and the answer below come from the same read.
    credentials = await passkey_service.list_for_user(
        system_session, user_id=current_user.id
    )
    if not credentials:
        # Nothing to present. The dialog sends the person to the security page
        # to add one rather than opening a prompt that can only fail.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=AuthMessages.PASSKEY_NOT_FOUND,
        )

    ceremony = passkey_service.begin_authentication(credentials=credentials)
    # Bound to the account, the way a registration's challenge is: this
    # ceremony is about a session that already names somebody. Stored as the
    # browser will write it back, so the finish route can look the row up by
    # what it reads out of the signed client data.
    await challenge_service.create(
        system_session,
        user_id=current_user.id,
        purpose=challenge_service.ChallengePurpose.passkey_step_up,
        value=bytes_to_base64url(ceremony.challenge),
    )
    await system_session.commit()
    return PasskeyAuthenticationOptions(options=ceremony.options)


@router.post(
    "/step-up/passkey/finish",
    response_model=Token,
    responses=refuses(
        {
            400: [
                AuthMessages.PASSKEY_SIGN_IN_INVALID,
                AuthMessages.PASSKEY_SITE_UNSUPPORTED,
            ],
            403: [
                AuthMessages.ACCOUNT_LIMIT_REACHED,
                SettingsMessages.LOGIN_METHOD_NOT_PERMITTED,
            ],
            503: [AuthMessages.SESSION_STORE_UNAVAILABLE],
        }
    ),
)
@limiter.limit("10/15minutes")
async def finish_passkey_step_up(
    request: Request,
    response: Response,
    session: SessionDep,
    current_user: FactorExemptUser,
    system_session: SystemSessionDep,
    payload: PasskeyStepUpFinish,
    _first_party: str = FirstPartyOnly,
) -> Token:
    """Add the passkey to the session already signed in.

    A community that asks for one refuses a session that was not opened with
    one, and signing out to sign back in would be a strange way to answer that.
    The session is upgraded rather than replaced from nothing: what it had
    proved carries forward and the old row is retired, the shape the other
    step-ups take.
    """
    await require_passkeys_allowed(session)

    presented = await passkey_service.present_against_challenge(
        system_session,
        user_id=current_user.id,
        credential=payload.credential,
        purposes=_STEP_UP_PURPOSES,
    )
    if isinstance(presented, passkey_service.PresentationRefused):
        if presented.reason is not None:
            await audit_service.record(
                system_session,
                event_type=AuditEventType.AUTH_SECOND_FACTOR_FAILED,
                actor_user_id=current_user.id,
                detail={
                    "method": "passkey",
                    "during": "step_up",
                    "reason": presented.reason,
                },
            )
        await presented.settle(system_session)
        raise _sign_in_invalid()

    # The spent challenge and the credential's counter commit with the session.
    return await upgrade_session(
        request,
        response,
        system_session,
        user=current_user,
        add_amr=passkey_amr(backed_up=presented.backed_up),
    )
