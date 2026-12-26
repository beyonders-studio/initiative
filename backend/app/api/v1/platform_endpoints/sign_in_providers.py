"""The providers an account signs in through, from My Settings → Security:
the ones linked to it, Connect for the others it may use, and Disconnect.

Connect is a provider sign-in that ends in a link code rather than a session
(:mod:`app.services.auth.native_handoff`). A ticket, asked for once the person
has proved it is them, opens the provider's sign-in, and the code that comes
back is redeemed here by the account that asked.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import CurrentUser, SystemSessionDep, require_first_party_session
from app.api.refusals import refuses
from app.api.v1.platform_endpoints.auth import login_entry
from app.api.v1.platform_endpoints.proof import ProofMode, require_proof
from app.core.audit_events import AuditEventType
from app.core.login_methods import LoginMethod
from app.core.messages import AuthMessages, AuthProviderMessages, OidcMessages
from app.core.rate_limit import limiter
from app.models.platform.auth_provider import AuthProvider
from app.models.platform.federated_identity import FederatedIdentity
from app.schemas.platform.auth import (
    LinkedProvider,
    NativeSignInRedeem,
    ProviderLinkTicket,
    SignInProvidersRead,
)
from app.services import audit as audit_service
from app.services import email as email_service
from app.services.auth import identity as identity_service
from app.services.auth import native_handoff
from app.services.auth.guild_provider_connections import connectable_providers
from app.services.platform import auth_posture

me_router = APIRouter()

FirstPartyOnly = Depends(require_first_party_session)


async def _connectable(
    system_session: AsyncSession, user_id: int
) -> list[AuthProvider]:
    """What Connect offers this account: nothing where single sign-on is off."""
    if not await auth_posture.login_method_allowed(system_session, LoginMethod.sso):
        return []
    return await connectable_providers(system_session, user_id=user_id)


async def _read(system_session: AsyncSession, user_id: int) -> SignInProvidersRead:
    linked = (
        await system_session.exec(
            select(FederatedIdentity, AuthProvider)
            .join(AuthProvider, AuthProvider.id == FederatedIdentity.provider_id)
            .where(FederatedIdentity.user_id == user_id)
            .order_by(AuthProvider.display_name, FederatedIdentity.id)
        )
    ).all()
    return SignInProvidersRead(
        linked=[
            LinkedProvider(
                id=identity.id,
                provider=login_entry(provider),
                last_used_at=identity.last_login_at,
            )
            for identity, provider in linked
        ],
        available=[
            login_entry(row) for row in await _connectable(system_session, user_id)
        ],
    )


@me_router.get("/sign-in-providers", response_model=SignInProvidersRead)
async def read_sign_in_providers(
    current_user: CurrentUser, system_session: SystemSessionDep
) -> SignInProvidersRead:
    """The providers linked to the account, and those Connect offers."""
    return await _read(system_session, current_user.id)


@me_router.post(
    "/sign-in-providers/{provider_id}/connect",
    response_model=ProviderLinkTicket,
    responses=refuses(
        {
            403: [AuthMessages.RECENT_PROOF_REQUIRED],
            404: [AuthProviderMessages.NOT_FOUND],
        }
    ),
)
@limiter.limit("10/15minutes")
async def begin_provider_link(
    request: Request,
    provider_id: int,
    current_user: CurrentUser,
    system_session: SystemSessionDep,
    _first_party: str = FirstPartyOnly,
) -> ProviderLinkTicket:
    """A ticket that opens this provider's sign-in to connect it to the
    account, once the person proves it is them."""
    offered = await _connectable(system_session, current_user.id)
    if not any(row.id == provider_id for row in offered):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=AuthProviderMessages.NOT_FOUND
        )
    await require_proof(request, system_session, current_user, mode=ProofMode.ONCE)
    ticket = await native_handoff.issue_ticket(
        system_session, user_id=current_user.id, provider_id=provider_id
    )
    await system_session.commit()
    return ProviderLinkTicket(ticket=ticket)


@me_router.post(
    "/sign-in-providers/link",
    response_model=SignInProvidersRead,
    responses=refuses(
        {
            400: [AuthMessages.INVALID_OR_EXPIRED_TOKEN],
            409: [OidcMessages.IDENTITY_LINKED_ELSEWHERE],
        }
    ),
)
@limiter.limit("10/15minutes")
async def finish_provider_link(
    request: Request,
    payload: NativeSignInRedeem,
    current_user: CurrentUser,
    system_session: SystemSessionDep,
    _first_party: str = FirstPartyOnly,
) -> SignInProvidersRead:
    """Link the identity a Connect sign-in came back with to this account,
    and tell the account."""
    link = await native_handoff.redeem_link(
        system_session,
        code=payload.code,
        code_verifier=payload.code_verifier,
        user_id=current_user.id,
    )
    await system_session.commit()
    provider = (
        await system_session.get(AuthProvider, link.provider_id) if link else None
    )
    if link is None or provider is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=AuthMessages.INVALID_OR_EXPIRED_TOKEN,
        )
    held = await identity_service.find_identity(
        system_session, provider_id=provider.id, subject=link.subject
    )
    if held is not None and held.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=OidcMessages.IDENTITY_LINKED_ELSEWHERE,
        )
    if held is None:
        await audit_service.record(
            system_session,
            event_type=AuditEventType.AUTH_IDENTITY_LINKED,
            actor_user_id=current_user.id,
            target_type="auth_provider",
            target_id=provider.id,
            detail={"provider": provider.slug, "matched_by": "connected"},
        )
        try:
            await identity_service.link_identity(
                system_session,
                user=current_user,
                provider=provider,
                subject=link.subject,
                email_verified=link.email_verified,
            )
        except IntegrityError:
            await system_session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=OidcMessages.IDENTITY_LINKED_ELSEWHERE,
            ) from None
        await email_service.announce_identity_linked(
            system_session, current_user, provider=provider.display_name
        )
    return await _read(system_session, current_user.id)


@me_router.post(
    "/sign-in-providers/{identity_id}/disconnect",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [AuthMessages.RECENT_PROOF_REQUIRED],
            404: [AuthProviderMessages.NOT_FOUND],
            409: [OidcMessages.IDENTITY_IS_LAST_METHOD],
        }
    ),
)
@limiter.limit("10/15minutes")
async def disconnect_provider(
    request: Request,
    identity_id: int,
    current_user: CurrentUser,
    system_session: SystemSessionDep,
    _first_party: str = FirstPartyOnly,
) -> Response:
    """Remove a provider link and its stored refresh token, once the person
    proves it is them. A link that is all that signs the account in stays."""
    identity = await system_session.get(FederatedIdentity, identity_id)
    if identity is None or identity.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=AuthProviderMessages.NOT_FOUND
        )

    async def refuse_the_last() -> None:
        if await identity_service.identity_is_last_way_in(
            system_session, user_id=current_user.id, identity_id=identity_id
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=OidcMessages.IDENTITY_IS_LAST_METHOD,
            )

    await refuse_the_last()
    await require_proof(request, system_session, current_user, mode=ProofMode.ONCE)
    # The proof committed, letting the account go; asked again under its hold,
    # which keeps it until the link is gone.
    await refuse_the_last()
    await audit_service.record(
        system_session,
        event_type=AuditEventType.AUTH_IDENTITY_UNLINKED,
        actor_user_id=current_user.id,
        target_type="auth_provider",
        target_id=identity.provider_id,
        detail={"identity_id": identity_id},
    )
    await identity_service.unlink_identity(system_session, identity)
    await system_session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
