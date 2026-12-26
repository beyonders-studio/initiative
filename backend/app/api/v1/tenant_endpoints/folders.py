"""Folders: where what an initiative's tools list is kept.

Every tool but calendars and posts has folders of its own in an initiative. A
folder has no sharing. A person is shown the folders holding something they can
open, at any depth, and the empty ones; any other is not found on every route
here (``app.services.tenant.folders``). Making, renaming, moving and deleting
one takes the initiative role's right to create in the tool, and moving a thing
into or out of one the right to edit that thing besides. What is in a folder is
listed by its tool's own list (``GET /files?folder_id=``).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import selectinload, undefer
from sqlmodel import select

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    CurrentUser,
    GuildContextDep,
    RLSSessionDep,
    plugin_scope_checked,
)
from app.api.refusals import refuses
from app.core.messages import (
    CommonMessages,
    FolderMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
)
from app.core.plugin_scopes import PluginScopeAccess, scope_name, tool_resource
from app.core.tools import FOLDER_TOOLS, Tool
from app.db.guild_standing import InstallContext
from app.db.query import ids_in
from app.schemas.kinds import BulkResponse
from app.schemas.query import ItemList
from app.schemas.tenant.folder import (
    FolderCreate,
    FolderItemsMove,
    FolderRead,
    FolderTool,
    FolderUpdate,
)
from app.services.tenant import folders as folders_service

router = APIRouter(route_class=ActorRoute)


def _scope(tool: Tool, access: PluginScopeAccess) -> str:
    return scope_name(tool_resource(tool), access)


def _scoped(access: PluginScopeAccess) -> object:
    """An installed plug-in reaches a tool's folders with the tool's scope."""
    scopes = [_scope(tool, access) for tool in FOLDER_TOOLS]
    return Depends(plugin_scope_checked(scopes, per="tool"))


FoldersRead = Annotated[ActorContext, _scoped(PluginScopeAccess.read)]
FoldersWrite = Annotated[ActorContext, _scoped(PluginScopeAccess.write)]


def _require_scope(
    context: ActorContext, access: PluginScopeAccess, *tools: Tool
) -> None:
    """A 403 for an installed plug-in without the scope of each of ``tools``."""
    if isinstance(context, InstallContext) and not all(
        context.holds(_scope(tool, access)) for tool in tools
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=PluginMessages.SCOPE_REQUIRED,
        )


@router.get("", response_model=ItemList[FolderRead])
async def list_folders(
    session: ActorSessionDep,
    guild_context: FoldersRead,
    initiative_id: int = Query(),
    tool: FolderTool | None = Query(
        default=None, description="Only this tool's folders; left out, every tool's."
    ),
) -> ItemList[FolderRead]:
    """The initiative's folders the caller is shown, by name: those with
    something they can open in them or in a folder under them, and the empty
    ones. One flat list, each naming the folder it is in. An installed plug-in
    needs the read scope of the tool, or of every one when none is named."""
    asked = FOLDER_TOOLS if tool is None else (tool,)
    _require_scope(guild_context, PluginScopeAccess.read, *asked)
    rows = await folders_service.list_folders(session, initiative_id, tool)
    return ItemList(items=[FolderRead.model_validate(row) for row in rows])


@router.post(
    "",
    response_model=FolderRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [FolderMessages.NOT_FOUND, InitiativeMessages.NOT_FOUND],
            409: [FolderMessages.NAME_ALREADY_EXISTS],
            422: [CommonMessages.RESERVED_SIGIL_IN_NAME, FolderMessages.TOO_DEEP],
        }
    ),
)
async def create_folder(
    payload: FolderCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FoldersWrite,
) -> FolderRead:
    """Make an empty folder. Takes the initiative role's right to create in
    the tool."""
    _require_scope(guild_context, PluginScopeAccess.write, payload.tool)
    initiative = await resource_access.prepare_create(
        session, payload.tool, payload.initiative_id, current_user, guild_context
    )
    folder = await folders_service.create_folder(
        session, initiative.id, payload.tool, payload.name.strip(), payload.parent_id
    )
    await session.commit()
    return FolderRead.model_validate(folder)


# Before the folder's own routes, so ``items`` is never read as a folder's id.
@router.put(
    "/items",
    response_model=BulkResponse,
    responses=refuses(
        {
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [
                FolderMessages.NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
            ],
            422: [FolderMessages.ONE_INITIATIVE],
        }
    ),
)
async def move_items_to_folder(
    payload: FolderItemsMove,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FoldersWrite,
) -> BulkResponse:
    """Put what a tool lists in a folder of its initiative, or in none. A thing
    is in one folder at most, so it leaves the one it was in. A file moved
    beside one of the same name is numbered: ``Notes (1)``."""
    tool = payload.tool
    _require_scope(guild_context, PluginScopeAccess.write, tool)
    model = folders_service.MODELS[tool]
    ids = list(dict.fromkeys(payload.item_ids))
    rows = (
        await session.exec(
            select(model)
            .where(ids_in(model.id, ids))
            .options(selectinload(model.initiative), undefer(model.actions))
        )
    ).all()
    if len(rows) != len(ids):
        raise tool.not_found()
    for row in rows:
        resource_access.authorize(
            tool, row, current_user, access="write", context=guild_context
        )
    initiative_id, *others = {row.initiative_id for row in rows}
    if others or initiative_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=FolderMessages.ONE_INITIATIVE,
        )
    await resource_access.prepare_create(
        session, tool, initiative_id, current_user, guild_context
    )
    await folders_service.move_items(
        session, tool, rows, initiative_id, payload.folder_id
    )
    await session.commit()
    return BulkResponse(updated_count=len(rows))


@router.patch(
    "/{folder_id}",
    response_model=FolderRead,
    responses=refuses(
        {
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [FolderMessages.NOT_FOUND, InitiativeMessages.NOT_FOUND],
            409: [FolderMessages.NAME_ALREADY_EXISTS],
            422: [
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                FolderMessages.INSIDE_ITSELF,
                FolderMessages.TOO_DEEP,
            ],
        }
    ),
)
async def update_folder(
    folder_id: int,
    payload: FolderUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FoldersWrite,
) -> FolderRead:
    """Rename a folder, or move it with everything in it. A folder goes
    neither into itself nor into one under it."""
    folder = await folders_service.get_folder(session, folder_id)
    tool = Tool(folder.tool)
    _require_scope(guild_context, PluginScopeAccess.write, tool)
    await resource_access.prepare_create(
        session, tool, folder.initiative_id, current_user, guild_context
    )
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("name") is not None:
        changes["name"] = changes["name"].strip()
    await folders_service.update_folder(session, folder, changes)
    await session.commit()
    return FolderRead.model_validate(folder)


@router.delete(
    "/{folder_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [FolderMessages.NOT_FOUND, InitiativeMessages.NOT_FOUND],
        }
    ),
)
async def delete_folder(
    folder_id: int,
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: GuildContextDep,
) -> None:
    """Send a folder to the trash with everything in it. What the caller may
    not delete stays in its tool, in the folder this one was in. Restoring the
    folder brings back what went with it. A person's to do, not an installed
    plug-in's."""
    folder = await folders_service.get_folder(session, folder_id)
    await resource_access.prepare_create(
        session,
        Tool(folder.tool),
        folder.initiative_id,
        current_user,
        guild_context,
    )
    await folders_service.delete_folder(session, folder, context=guild_context)
    await session.commit()
