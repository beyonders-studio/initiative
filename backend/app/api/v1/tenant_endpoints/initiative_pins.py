"""An initiative's pins: the tools its sidebar lists beneath each tool's row.

Read by everyone in the initiative, each pin only by whoever can read the tool
it names, in the reader's own order of the tool's list; written by whoever
manages the initiative (``app.services.tenant.pins``). Mounted under
``/initiatives``, ahead of its routes by id, so the list is
``/initiatives/pins``.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status
from sqlmodel import select

from app.api import resource_access
from app.api.deps import CurrentUser, GuildContextDep, RLSSessionDep
from app.api.refusals import refuses
from app.api.v1.tenant_endpoints import tool_lists
from app.core.messages import (
    FolderMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    QueryMessages,
)
from app.core.tools import Tool
from app.db.guild_standing import GuildContext
from app.models.tenant.initiative import Initiative
from app.schemas.kinds import require_kind
from app.schemas.query import ItemList
from app.schemas.tenant.initiative_pin import (
    InitiativePinRead,
    InitiativePinsWrite,
    serialize_pin,
)
from app.services.tenant import pins as service

router = APIRouter()


async def _managed(session, context: GuildContext, initiative_id: int) -> None:
    """The initiative, which the caller manages while its content is open."""
    found = await session.scalar(
        select(Initiative.id).where(Initiative.id == initiative_id)
    )
    if found is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=InitiativeMessages.NOT_FOUND
        )
    if not service.manages(context, initiative_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=InitiativeMessages.MANAGER_REQUIRED,
        )


async def _tool_here(
    session,
    current_user,
    context: GuildContext,
    initiative_id: int,
    kind: str,
    entity_id: int,
) -> int:
    """A tool of ``initiative_id`` the caller can read, by kind and id, that is
    not a template: its id."""
    require_kind(context.tools, kind, Tool, items=False)
    row = await resource_access.load_kind(
        session, kind, entity_id, current_user, context
    )
    if getattr(row, "is_template", False):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=InitiativeMessages.PIN_TEMPLATE,
        )
    if await service.entity_initiative(session, kind, row.id) != initiative_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=InitiativeMessages.PIN_OTHER_INITIATIVE,
        )
    return row.id


async def _listed(
    session, current_user, context: GuildContext, initiative_id: int | None
) -> list[InitiativePinRead]:
    """The pins the caller can read, each tool's in the order the caller keeps
    that tool's list in: the order they dragged it into, then its own. A tool
    plug-in's rows keep no such order, and go by id."""
    pinned = await service.list_pins(
        session, user_id=current_user.id, initiative_id=initiative_id
    )
    kinds = {p.pin.entity_type for p in pinned}
    rank: dict[tuple[str, int], int] = {}
    for kind in kinds & set(Tool._value2member_map_):
        ids = [p.pin.entity_id for p in pinned if p.pin.entity_type == kind]
        ordered = await tool_lists.reader_order(session, context, Tool(kind), ids)
        rank.update(
            {(kind, entity_id): place for place, entity_id in enumerate(ordered)}
        )
    pinned.sort(
        key=lambda p: (
            p.pin.initiative_id,
            p.pin.entity_type,
            rank.get((p.pin.entity_type, p.pin.entity_id), len(rank)),
            p.pin.entity_id,
        )
    )
    return [serialize_pin(p, community_id=context.guild_id) for p in pinned]


@router.get(
    "/pins",
    response_model=ItemList[InitiativePinRead],
    responses=refuses(
        {
            400: [QueryMessages.INVALID_CONDITIONS],
            404: [FolderMessages.NOT_FOUND],
            422: [PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def list_initiative_pins(
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: GuildContextDep,
    initiative_id: int | None = Query(default=None),
) -> ItemList[InitiativePinRead]:
    """The pins the caller can read, of one initiative or of every initiative
    they read: each tool's in the order the caller keeps its list in."""
    return ItemList(
        items=await _listed(session, current_user, guild_context, initiative_id)
    )


@router.put(
    "/{initiative_id}/pins",
    response_model=ItemList[InitiativePinRead],
    responses=refuses(
        {
            400: [
                InitiativeMessages.PIN_OTHER_INITIATIVE,
                InitiativeMessages.PIN_TEMPLATE,
                QueryMessages.INVALID_CONDITIONS,
            ],
            403: [
                InitiativeMessages.MANAGER_REQUIRED,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [
                FolderMessages.NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
            ],
            422: [PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def set_initiative_pins(
    initiative_id: int,
    pins_in: InitiativePinsWrite,
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: GuildContextDep,
) -> ItemList[InitiativePinRead]:
    """Make the listed tools what the initiative pins. A pin the caller cannot
    read is left as it is."""
    await _managed(session, guild_context, initiative_id)
    listed = [
        (
            ref.entity_type,
            await _tool_here(
                session,
                current_user,
                guild_context,
                initiative_id,
                ref.entity_type,
                ref.entity_id,
            ),
        )
        for ref in pins_in.pins
    ]
    await service.set_pins(session, initiative_id=initiative_id, pins=listed)
    await session.commit()
    return ItemList(
        items=await _listed(session, current_user, guild_context, initiative_id)
    )


@router.put(
    "/{initiative_id}/pins/{kind}/{entity_id}",
    response_model=ItemList[InitiativePinRead],
    responses=refuses(
        {
            400: [
                InitiativeMessages.PIN_OTHER_INITIATIVE,
                InitiativeMessages.PIN_TEMPLATE,
                QueryMessages.INVALID_CONDITIONS,
            ],
            403: [
                InitiativeMessages.MANAGER_REQUIRED,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [
                FolderMessages.NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
            ],
            422: [PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def pin_tool(
    initiative_id: int,
    kind: str,
    entity_id: int,
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: GuildContextDep,
) -> ItemList[InitiativePinRead]:
    """Pin one of the initiative's tools. Pinning one already pinned changes
    nothing."""
    await _managed(session, guild_context, initiative_id)
    tool_id = await _tool_here(
        session, current_user, guild_context, initiative_id, kind, entity_id
    )
    await service.pin(
        session, initiative_id=initiative_id, kind=kind, entity_id=tool_id
    )
    await session.commit()
    return ItemList(
        items=await _listed(session, current_user, guild_context, initiative_id)
    )


@router.delete(
    "/{initiative_id}/pins/{kind}/{entity_id}",
    response_model=ItemList[InitiativePinRead],
    responses=refuses(
        {
            400: [
                InitiativeMessages.PIN_OTHER_INITIATIVE,
                InitiativeMessages.PIN_TEMPLATE,
                QueryMessages.INVALID_CONDITIONS,
            ],
            403: [
                InitiativeMessages.MANAGER_REQUIRED,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [
                FolderMessages.NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
            ],
            422: [PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def unpin_tool(
    initiative_id: int,
    kind: str,
    entity_id: int,
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: GuildContextDep,
) -> ItemList[InitiativePinRead]:
    """Unpin one of the initiative's tools. Unpinning one not pinned changes
    nothing."""
    await _managed(session, guild_context, initiative_id)
    tool_id = await _tool_here(
        session, current_user, guild_context, initiative_id, kind, entity_id
    )
    await service.unpin(session, kind=kind, entity_id=tool_id)
    await session.commit()
    return ItemList(
        items=await _listed(session, current_user, guild_context, initiative_id)
    )
