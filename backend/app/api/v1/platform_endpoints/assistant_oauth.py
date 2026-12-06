"""An AI assistant's side of Sign in with Initiative's OAuth.

``POST /oauth/register`` registers an assistant (RFC 7591), stateless: the
client id it answers with is the registration, sealed. Offered while the MCP
server is (``ENABLE_MCP``).

``POST /oauth/revoke`` ends an assistant's sign-in (RFC 7009), named by its
refresh token or its access token. It answers 200 whatever it was given, as
the RFC asks.

The assistant's code and refresh grants are answered at the token endpoint
plug-ins use (``POST /plugin-platform/oauth/token``): a request that names an
assistant's client id and carries no client assertion comes here
(:func:`issue_assistant_token`). Every refusal is counted against the address
it came from (:func:`~app.services.marketplace.plugin_oauth.refuse_unverified`),
as a request no plug-in was verified as making is.

All of it runs on the system engine: ``auth_sessions`` and ``auth_challenges``
are reached nowhere else. See :mod:`app.services.auth.assistant_sign_in`.
"""

from __future__ import annotations

import uuid

import jwt
from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse

from app.api.deps import SystemSessionDep
from app.api.v1.platform_endpoints.session_opening import (
    issue_session,
    renew_session,
    session_store,
)
from app.core.audit_events import AuditEventType
from app.core.config import settings
from app.core.rate_limit import client_address_key
from app.core.security import decode_session_token
from app.models.platform.auth_session import AuthSession
from app.models.platform.user import LOGIN_STATUSES, User
from app.schemas.platform.plugin_oauth import PluginAccessTokenResponse
from app.schemas.platform.token import TokenPayload
from app.services import audit as audit_service
from app.services.auth import assistant_sign_in
from app.services.auth import sessions as session_service
from app.services.marketplace import plugin_oauth
from app.services.marketplace.plugin_sign_in import (
    GRANT_AUTHORIZATION_CODE,
    GRANT_REFRESH_TOKEN,
)

router = APIRouter()

#: RFC 6749 §5.1: a token response is never cached.
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _error(error: str, description: str, status_code: int = 400) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": error, "error_description": description},
        headers=_NO_STORE,
    )


@router.post("/register", status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def register_assistant(request: Request) -> JSONResponse:
    """Register an assistant; see the module docstring."""
    if not settings.ENABLE_MCP:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    try:
        metadata = await request.json()
    except ValueError:
        return _error("invalid_client_metadata", "the body must be JSON")
    if not isinstance(metadata, dict):
        return _error("invalid_client_metadata", "the body must be a JSON object")
    try:
        client = assistant_sign_in.register(metadata)
    except assistant_sign_in.RegistrationRefused as exc:
        return _error(exc.error, exc.description)
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content={
            "client_id": client.client_id,
            "client_name": client.name,
            "redirect_uris": list(client.redirect_uris),
            "grant_types": [GRANT_AUTHORIZATION_CODE, GRANT_REFRESH_TOKEN],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
        headers=_NO_STORE,
    )


async def _open(
    request: Request,
    system_session: SystemSessionDep,
    client: assistant_sign_in.AssistantClient,
    *,
    code: str | None,
    redirect_uri: str | None,
    code_verifier: str | None,
) -> PluginAccessTokenResponse:
    """Spend a code for a sign-in of the assistant's own, which copies what
    the browser's sign-in that allowed it proved and ends by the time that
    one must."""
    refused = plugin_oauth.Unverified("invalid_grant", "the code does not redeem")
    redeemed = await assistant_sign_in.redeem_code(
        system_session,
        client=client,
        code=code,
        redirect_uri=redirect_uri,
        code_verifier=code_verifier,
    )
    # The attempt the code took stands, right or wrong.
    await system_session.commit()
    if redeemed is None or redirect_uri is None:
        raise refused
    tip = (
        await session_service.live_chain_tips(
            system_session, session_ids=[redeemed.session_id]
        )
    ).get(redeemed.session_id)
    allowed_by = None if tip is None else await system_session.get(AuthSession, tip)
    user = await system_session.get(User, redeemed.user_id)
    if (
        allowed_by is None
        or allowed_by.user_id != redeemed.user_id
        or user is None
        or user.status not in LOGIN_STATUSES
    ):
        raise refused
    async with session_store(system_session, user_id=user.id):
        await audit_service.record(
            system_session,
            event_type=AuditEventType.AUTH_SIGNED_IN,
            actor_user_id=user.id,
            detail={"method": "assistant", "client": client.name},
        )
        opened = await issue_session(
            request,
            system_session,
            user_id=user.id,
            token_version=user.token_version,
            amr=allowed_by.amr,
            satisfied_providers=allowed_by.satisfied_providers,
            provider_auth=allowed_by.provider_auth,
            client=assistant_sign_in.client_record(client, redirect_uri),
            # No longer than the sign-in that allowed it may last.
            ends_by=allowed_by.chain_expires_at,
        )
    return PluginAccessTokenResponse(
        access_token=opened.access_token,
        expires_in=opened.access_max_age,
        scope="",
        refresh_token=opened.refresh_token,
    )


async def issue_assistant_token(
    request: Request, system_session: SystemSessionDep, params: dict[str, str | None]
) -> JSONResponse:
    """Answer an assistant's ``authorization_code`` or ``refresh_token``
    request at the token endpoint."""
    try:
        client = assistant_sign_in.read_client(params["client_id"])
        if client is None:
            raise plugin_oauth.Unverified(
                "invalid_client", "unknown client", status_code=401
            )
        if not assistant_sign_in.names_mcp(params["resource"]):
            raise plugin_oauth.Unverified("invalid_target", "unknown resource")
        grant_type = params["grant_type"]
        if grant_type == GRANT_AUTHORIZATION_CODE:
            body = await _open(
                request,
                system_session,
                client,
                code=params["code"],
                redirect_uri=params["redirect_uri"],
                code_verifier=params["code_verifier"],
            )
        elif grant_type == GRANT_REFRESH_TOKEN:
            renewed = (
                await renew_session(
                    system_session,
                    raw_refresh_token=params["refresh_token"] or "",
                    client=client.digest,
                )
                if params["refresh_token"]
                else None
            )
            if renewed is None:
                raise plugin_oauth.Unverified(
                    "invalid_grant", "the refresh token does not renew"
                )
            body = PluginAccessTokenResponse(
                access_token=renewed.access_token,
                expires_in=renewed.access_max_age,
                scope="",
                refresh_token=renewed.refresh_token,
            )
        else:
            raise plugin_oauth.Unverified(
                "unsupported_grant_type", "use authorization_code or refresh_token"
            )
    except plugin_oauth.OAuthError as exc:
        if isinstance(exc, plugin_oauth.Unverified):
            exc = await plugin_oauth.refuse_unverified(exc, client_address_key())
        return _error(exc.error, exc.description, exc.status_code)
    return JSONResponse(content=body.model_dump(exclude_none=True), headers=_NO_STORE)


async def _session_of(
    system_session: SystemSessionDep, token: str
) -> AuthSession | None:
    """The sign-in a refresh token or an access token names, while it is an
    assistant's."""
    row = await session_service.get_live_session_by_refresh_token(system_session, token)
    if row is None:
        try:
            payload = TokenPayload(**decode_session_token(token))
        except jwt.PyJWTError:
            return None
        if not payload.cli or not payload.sid:
            return None
        try:
            row = await system_session.get(AuthSession, uuid.UUID(payload.sid))
        except ValueError:
            return None
    return row if row is not None and row.client is not None else None


@router.post("/revoke", include_in_schema=False)
async def revoke_assistant(
    request: Request, system_session: SystemSessionDep
) -> JSONResponse:
    """End an assistant's sign-in; see the module docstring."""
    form = await request.form()
    token = form.get("token")
    client = assistant_sign_in.read_client(
        value if isinstance(value := form.get("client_id"), str) else None
    )
    if isinstance(token, str) and token and client is not None:
        row = await _session_of(system_session, token)
        if row is not None and (row.client or {}).get("id") == client.digest:
            await session_service.revoke_chain(system_session, session_id=row.id)
            await audit_service.record(
                system_session,
                event_type=AuditEventType.AUTH_SESSION_REVOKED,
                actor_user_id=row.user_id,
                target_user_id=row.user_id,
                target_type="auth_session",
                detail={"scope": "assistant"},
            )
            await system_session.commit()
    return JSONResponse(content={}, headers=_NO_STORE)
