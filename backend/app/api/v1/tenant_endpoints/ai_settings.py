"""Guild-scoped AI config endpoints, mounted under ``/c/{community_id}/settings``.

Two surfaces:
- **The seat** — CRUD of ``guild_ai_connections``, while the deployment lets
  the community have its own (``surface.ai_connections``). A connection's
  ``base_url`` is validated public-only, so a community can never persist a
  private/internal target.
- **Any member** — whether AI is available to them (``/ai/resolved``). Members
  configure nothing.

The deployment's switch + operator connections live in
``platform_endpoints/ai_settings.py``.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import (
    CurrentUser,
    GuildContext,
    RLSSessionDep,
    SettingsRLSSessionDep,
    get_guild_membership,
    get_guild_settings_session,
    require_guild_roles,
    require_surface_open,
)
from app.api.refusals import refuses
from app.core.messages import AIMessages
from app.core.rules import SURFACE_AI_CONNECTIONS
from app.models.platform.guild import CommunityRole
from app.schemas.ai_settings import (
    AIConnectionCreate,
    AIConnectionResponse,
    AIConnectionTestResponse,
    AIConnectionUpdate,
    AIModelsResponse,
    ResolvedAISettingsResponse,
)
from app.schemas.query import ItemList
from app.services import ai_settings as ai_settings_service

router = APIRouter()

#: Configuring this surface, which the deployment may close for one community.
_SURFACE_OPEN = Depends(
    require_surface_open(SURFACE_AI_CONNECTIONS, get_guild_settings_session)
)

# Connecting a community to an AI provider decides what leaves it, and for
# whom — the same kind of question as who may sign in, so it answers to the
# same seat rather than to running the community day to day. A settings grant
# at the superadmin rung stands in for the seat, as it does everywhere else.
GuildSeatContext = Annotated[
    GuildContext, Depends(require_guild_roles(CommunityRole.superadmin, settings=True))
]
# Changing a connection also asks a grantee for a read_write content grant
# beside the rung.
GuildSeatWriteContext = Annotated[
    GuildContext,
    Depends(require_guild_roles(CommunityRole.superadmin, settings=True, write=True)),
]
GuildMemberContext = Annotated[GuildContext, Depends(get_guild_membership)]


# --- The community's own connections (the seat) ------------------------------
@router.get("/ai/connections", response_model=ItemList[AIConnectionResponse])
async def list_community_connections(
    session: SettingsRLSSessionDep,
    _ctx: GuildSeatContext,
) -> ItemList[AIConnectionResponse]:
    """List the community's own AI connections. Their API keys are never
    returned."""
    return ItemList(items=await ai_settings_service.list_guild_connections(session))


@router.post(
    "/ai/connections",
    response_model=AIConnectionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[_SURFACE_OPEN],
    responses=refuses({400: [AIMessages.INVALID_BASE_URL]}),
)
async def create_community_connection(
    payload: AIConnectionCreate,
    session: SettingsRLSSessionDep,
    ctx: GuildSeatWriteContext,
    user: CurrentUser,
) -> AIConnectionResponse:
    """Add an AI connection to the community."""
    return await ai_settings_service.create_guild_connection(
        session, ctx.guild_id, payload, actor_user_id=user.id
    )


@router.patch(
    "/ai/connections/{connection_id}",
    response_model=AIConnectionResponse,
    dependencies=[_SURFACE_OPEN],
    responses=refuses(
        {
            400: [AIMessages.INVALID_BASE_URL],
            404: [AIMessages.CONNECTION_NOT_FOUND],
            409: [AIMessages.NOT_ENABLED],
        }
    ),
)
async def update_community_connection(
    connection_id: int,
    payload: AIConnectionUpdate,
    session: SettingsRLSSessionDep,
    _ctx: GuildSeatWriteContext,
    user: CurrentUser,
) -> AIConnectionResponse:
    """Change one of the community's AI connections. A field left out stays as it
    is."""
    return await ai_settings_service.update_guild_connection(
        session, connection_id, payload, actor_user_id=user.id
    )


@router.delete(
    "/ai/connections/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[_SURFACE_OPEN],
    responses=refuses({404: [AIMessages.CONNECTION_NOT_FOUND]}),
)
async def delete_community_connection(
    connection_id: int,
    session: SettingsRLSSessionDep,
    _ctx: GuildSeatWriteContext,
    user: CurrentUser,
) -> None:
    """Delete one of the community's AI connections."""
    await ai_settings_service.delete_guild_connection(
        session, connection_id, actor_user_id=user.id
    )


@router.post(
    "/ai/connections/{connection_id}/test",
    response_model=AIConnectionTestResponse,
    dependencies=[_SURFACE_OPEN],
    responses=refuses({404: [AIMessages.CONNECTION_NOT_FOUND]}),
)
async def test_community_connection(
    connection_id: int,
    session: SettingsRLSSessionDep,
    _ctx: GuildSeatContext,
) -> AIConnectionTestResponse:
    """Ask the connection's provider for its models, to see that the connection
    works and that it offers the chosen one."""
    return await ai_settings_service.test_guild_connection(session, connection_id)


@router.post(
    "/ai/connections/{connection_id}/models",
    response_model=AIModelsResponse,
    dependencies=[_SURFACE_OPEN],
    responses=refuses({404: [AIMessages.CONNECTION_NOT_FOUND]}),
)
async def fetch_community_connection_models(
    connection_id: int,
    session: SettingsRLSSessionDep,
    _ctx: GuildSeatContext,
) -> AIModelsResponse:
    """The models the connection's provider offers. When the provider refuses or
    can't be reached, the list is empty and ``error`` says why."""
    return await ai_settings_service.fetch_guild_connection_models(
        session, connection_id
    )


# --- Resolved settings (any authenticated guild member) ----------------------
@router.get("/ai/resolved", response_model=ResolvedAISettingsResponse)
async def get_resolved_ai_settings(
    session: RLSSessionDep,
    ctx: GuildMemberContext,
) -> ResolvedAISettingsResponse:
    """Resolved (effective) AI settings for the member, without the API key."""
    return await ai_settings_service.get_resolved_ai_settings_response(
        session, ctx.guild_id
    )
