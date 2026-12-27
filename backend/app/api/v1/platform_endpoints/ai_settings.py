"""Platform-level AI config endpoints.

App-wide AI config gated on ``config.manage`` (owner only), mounted top-level
under ``/settings`` — NOT guild-scoped. This owns the deployment's **switch**
(the rule ``ai_enabled``) and the operator's AI **connections** (the
destinations the communities they are offered to use). A community's own
connections and the member surface live in ``tenant_endpoints/ai_settings.py``.
"""

from fastapi import APIRouter, status

from app.api.deps import UserSessionDep
from app.api.refusals import refuses
from app.api.v1.platform_endpoints.operator import ConfigManageDep
from app.core.messages import AIMessages, GuildMessages
from app.schemas.ai_settings import (
    AIConnectionCreate,
    AIConnectionResponse,
    AIConnectionTestResponse,
    AIConnectionUpdate,
    AIModelsResponse,
    PlatformAISettings,
)
from app.schemas.query import ItemList
from app.services import ai_settings as ai_settings_service
from app.services.platform import auth_posture

platform_router = APIRouter()


# --- The switch --------------------------------------------------------------
@platform_router.get("/ai/platform/settings", response_model=PlatformAISettings)
async def get_platform_ai_settings(
    session: UserSessionDep,
    _owner: ConfigManageDep,
) -> PlatformAISettings:
    """Whether AI features run on this deployment (``config.manage`` — owner
    only)."""
    return await ai_settings_service.get_platform_ai_settings(session)


@platform_router.put("/ai/platform/settings", response_model=PlatformAISettings)
async def update_platform_ai_settings(
    payload: PlatformAISettings,
    session: UserSessionDep,
    owner: ConfigManageDep,
) -> PlatformAISettings:
    """Switch AI features on or off (``config.manage`` — owner only). Every
    connection is kept either way."""
    await auth_posture.change(
        auth_posture.RuleContext.platform(session, owner),
        {"ai_enabled": payload.enabled},
    )
    return await ai_settings_service.get_platform_ai_settings(session)


# --- Operator connections ----------------------------------------------------
@platform_router.get(
    "/ai/platform/connections", response_model=ItemList[AIConnectionResponse]
)
async def list_platform_connections(
    session: UserSessionDep,
    _owner: ConfigManageDep,
) -> ItemList[AIConnectionResponse]:
    """List the AI connections this server gives its communities. Their API keys
    are never returned."""
    return ItemList(items=await ai_settings_service.list_platform_connections(session))


@platform_router.post(
    "/ai/platform/connections",
    response_model=AIConnectionResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {400: [AIMessages.INVALID_BASE_URL], 404: [GuildMessages.COMMUNITY_NOT_FOUND]}
    ),
)
async def create_platform_connection(
    payload: AIConnectionCreate,
    session: UserSessionDep,
    owner: ConfigManageDep,
) -> AIConnectionResponse:
    """Add an AI connection for communities to use: the ones in
    ``community_ids``, or with none named, every community no other connection is
    given to."""
    return await ai_settings_service.create_platform_connection(
        session, payload, actor_user_id=owner.id
    )


@platform_router.patch(
    "/ai/platform/connections/{connection_id}",
    response_model=AIConnectionResponse,
    responses=refuses(
        {
            400: [AIMessages.INVALID_BASE_URL],
            404: [AIMessages.CONNECTION_NOT_FOUND, GuildMessages.COMMUNITY_NOT_FOUND],
        }
    ),
)
async def update_platform_connection(
    connection_id: int,
    payload: AIConnectionUpdate,
    session: UserSessionDep,
    owner: ConfigManageDep,
) -> AIConnectionResponse:
    """Change one of the server's AI connections. A field left out stays as it
    is."""
    return await ai_settings_service.update_platform_connection(
        session, connection_id, payload, actor_user_id=owner.id
    )


@platform_router.delete(
    "/ai/platform/connections/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses({404: [AIMessages.CONNECTION_NOT_FOUND]}),
)
async def delete_platform_connection(
    connection_id: int,
    session: UserSessionDep,
    owner: ConfigManageDep,
) -> None:
    """Delete one of the server's AI connections."""
    await ai_settings_service.delete_platform_connection(
        session, connection_id, actor_user_id=owner.id
    )


@platform_router.post(
    "/ai/platform/connections/{connection_id}/test",
    response_model=AIConnectionTestResponse,
    responses=refuses({404: [AIMessages.CONNECTION_NOT_FOUND]}),
)
async def test_platform_connection(
    connection_id: int,
    session: UserSessionDep,
    _owner: ConfigManageDep,
) -> AIConnectionTestResponse:
    """Test a stored operator connection (uses its stored key + destination —
    never a request body destination)."""
    return await ai_settings_service.test_platform_connection(session, connection_id)


@platform_router.post(
    "/ai/platform/connections/{connection_id}/models",
    response_model=AIModelsResponse,
    responses=refuses({404: [AIMessages.CONNECTION_NOT_FOUND]}),
)
async def fetch_platform_connection_models(
    connection_id: int,
    session: UserSessionDep,
    _owner: ConfigManageDep,
) -> AIModelsResponse:
    """The models the connection's provider offers. When the provider refuses or
    can't be reached, the list is empty and ``error`` says why."""
    return await ai_settings_service.fetch_platform_connection_models(
        session, connection_id
    )
