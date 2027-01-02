"""Every tool plug-in's tool and items: one set of routes, by kind.

A tool plug-in declares a tool, and its community serves it as it serves its
own (``history/tool-plugins-design.md``). Its rows are the tool's and its
items', each table a kind (``<key>.<uid>``), and these routes take the kind as
a path parameter, so no tool plug-in adds a route:

* ``GET /{kind}``: the tool as its plug-in declares it, its fields, items and
  actions, where it is on in an initiative the reader reaches;
* ``GET /{kind}/``: a page of the tool's rows in an initiative
  (``initiative_id``), or an item's under the row it sits in (``parent_id``);
* ``POST /{kind}/``: a new one there;
* ``GET``, ``PATCH`` and ``DELETE /{kind}/{row_id}``: one row, of the tool
  or an item, the delete putting it in the trash;
* ``POST /{kind}/{row_id}/duplicate``: a copy of a row with the items under
  it, as a built-in tool's duplicate makes one;
* ``POST /{kind}/{row_id}/step``: move one of a row's counter fields;
* ``POST /{kind}/{row_id}/actions/{action_id}``: run one of its actions;
* ``/{kind}/{row_id}/ws``: the tool's row's change signal.

Restoring from the trash, archive, comments, links and sharing are the
universal routes'.
Every write tells the tool's room that it changed, and nothing else.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, WebSocket, status

from app.api import resource_access, tool_copy
from app.api.actor_route import ActorRoute
from app.api.content_socket import serve_tool_stream
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    CommunityIdPath,
    GuildContextDep,
    RLSSessionDep,
    get_current_active_user,
    plugin_tool_scope,
)
from app.api.refusals import (
    refuses,
)
from app.core.messages import (
    AttachmentMessages,
    CommonMessages,
    FileMessages,
    GuildMessages,
    InitiativeMessages,
    KindMessages,
    PluginDataMessages,
    PluginMessages,
    QueryMessages,
    SharingMessages,
    TagMessages,
    ToolPluginMessages,
)
from app.core.plugin_scopes import PluginScopeAccess
from app.db.query import build_paginated_response, paginated_query
from app.db.session import routed_guild_id, routed_tools
from app.db.tool_rows import Located, ToolRow, load_row, row_of
from app.models.platform.user import User
from app.schemas.query import SORT_FORM
from app.schemas.tenant.plugin_tool import (
    PluginToolActionRun,
    PluginToolRead,
    PluginToolRowCreate,
    PluginToolRowList,
    PluginToolRowRead,
    PluginToolRowUpdate,
    PluginToolStep,
)
from app.schemas.tenant.tool import ToolDuplicateRequest
from app.services.content_sockets import sockets
from app.services.tenant import plugin_tool_rows as rows_service

router = APIRouter(route_class=ActorRoute)

ToolRead = Annotated[ActorContext, Depends(plugin_tool_scope(PluginScopeAccess.read))]
ToolWrite = Annotated[ActorContext, Depends(plugin_tool_scope(PluginScopeAccess.write))]


async def _read(
    session: ActorSessionDep, context: ActorContext, located: Located, row_id: int
) -> PluginToolRowRead:
    """One row as a read returns it, read afresh after a write."""
    row = await load_row(session, located, routed_tools(session), row_id)
    if row is None:
        raise located.tool.not_found()
    (read,) = await rows_service.serialize(session, context, located, [row])
    return read


async def _committed(
    session: ActorSessionDep,
    context: ActorContext,
    located: Located,
    row_id: int,
    tool_id: int,
    event: str,
) -> PluginToolRowRead:
    """Commit a write, tell the tool's room ``event``, and answer with the
    row."""
    await session.commit()
    sockets.signal(routed_guild_id(session), located.tool, tool_id, event)
    return await _read(session, context, located, row_id)


def _tool_id(row: ToolRow) -> int:
    return int(row.tool["id"])


@router.get(
    "/{kind}/declaration", response_model=PluginToolRead, name="read_plugin_tool"
)
async def read_plugin_tool(
    kind: str, session: ActorSessionDep, context: ToolRead
) -> PluginToolRead:
    """A tool plug-in's tool as it declares it, by its kind or one of its
    items': its names, the fields of its rows and of each item with their
    kinds and options, which item sits under which, and its actions with the
    fields they ask for. Not found where it is on in no initiative the
    caller reaches."""
    located = rows_service.located_kind(routed_tools(session), kind)
    if not await rows_service.placed_anywhere(session, context, located):
        raise located.tool.not_found()
    return rows_service.declaration(located)


@router.get(
    "/{kind}",
    response_model=PluginToolRowList,
    name="list_plugin_tool_rows",
    responses=refuses(
        {
            400: [QueryMessages.INVALID_SORT_FIELDS],
            403: [KindMessages.TOOL_NOT_ENABLED],
            404: [InitiativeMessages.NOT_FOUND],
            422: [ToolPluginMessages.PLACEMENT_INVALID],
        }
    ),
)
async def list_plugin_tool_rows(
    kind: str,
    session: ActorSessionDep,
    context: ToolRead,
    initiative_id: int | None = Query(
        default=None, description="The initiative whose tool rows to list"
    ),
    parent_id: int | None = Query(
        default=None, description="The row whose items to list, for an item's kind"
    ),
    archived: bool = Query(default=False, description="List archived rows instead"),
    search: str | None = Query(
        default=None,
        description=(
            "Only rows whose text matches, read from the index the search page reads."
        ),
    ),
    tag_ids: list[int] | None = Query(
        default=None, description="Only rows carrying any of these tags"
    ),
    sort: str | None = Query(
        default=None,
        description=(
            "What to order by: name, created_at, updated_at or a declared field. "
            f"{SORT_FORM} Without it, their own order."
        ),
    ),
    include_preview: bool = Query(
        default=False,
        description=(
            "Also send each row's first items of each item table under it, read "
            "for the whole page at once."
        ),
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=0, le=100),
) -> PluginToolRowList:
    """A page of a tool plug-in's rows: its tool's in an initiative, or an
    item's under the row it sits in, in their order, each with what its card
    previews of its items where ``include_preview`` asks. After a row's own items
    come those part of it, whose ``parent_id`` names the row they sit in."""
    tools = routed_tools(session)
    located = rows_service.located_kind(tools, kind)
    under = rows_service.placed(located, initiative_id, parent_id)
    if under is None:
        raise rows_service.refuse_placement()
    if rows_service.parent_column(located) is None:
        await rows_service.require_on(session, located, under)
    else:
        await rows_service.load_authorized(
            session, context, rows_service.parent_of(located, tools), tools, under
        )
    found, total, page = await paginated_query(
        session,
        *rows_service.listed(
            located,
            tools,
            under,
            archived=archived,
            context=context,
            search=search,
            tag_ids=tag_ids or (),
            sort=sort,
            part_of=True,
        ),
        page,
        page_size,
    )
    rows = [row_of(located.table, row) for row in found]
    previews = (
        await rows_service.previews(session, context, located, tools, rows)
        if include_preview
        else {}
    )
    items = await rows_service.serialize(session, context, located, rows)
    for item in items:
        item.preview = previews.get(item.id)
    return PluginToolRowList(**build_paginated_response(items, total, page, page_size))


@router.post(
    "/{kind}",
    response_model=PluginToolRowRead,
    status_code=status.HTTP_201_CREATED,
    name="create_plugin_tool_row",
    responses=refuses(
        {
            400: [TagMessages.INVALID_TAG_IDS],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PluginMessages.SHARING_NOT_AVAILABLE,
            ],
            404: [InitiativeMessages.NOT_FOUND],
            422: [
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                KindMessages.GRANTEE_LACKS_ACCESS,
                PluginMessages.REFERENCE_UNKNOWN,
                SharingMessages.PLUGIN_INSTALL_GRANT_NOT_SET_HERE,
                ToolPluginMessages.FIELD_INVALID,
                ToolPluginMessages.PLACEMENT_INVALID,
            ],
        }
    ),
)
async def create_plugin_tool_row(
    kind: str,
    body: PluginToolRowCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    context: ToolWrite,
) -> PluginToolRowRead:
    """Add a row: of the tool, in an initiative where its switch is on and the
    caller's role may create it, shared as ``grants`` says; or of an item,
    under a row of the tool the caller may change, tagged with ``tag_ids``.
    Fields left out start at their defaults."""
    tools = routed_tools(session)
    located = rows_service.located_kind(tools, kind)
    under = rows_service.placed(located, body.initiative_id, body.parent_id)
    if under is None:
        raise rows_service.refuse_placement()
    parent = rows_service.parent_column(located)
    if parent is None:
        resource_access.refuse_plugin_sharing(context, body, "grants")
        initiative = await resource_access.prepare_create(
            session, located.tool, under, current_user, context
        )
        placed = {"initiative_id": initiative.id}
    else:
        above = await rows_service.load_authorized(
            session,
            context,
            rows_service.parent_of(located, tools),
            tools,
            under,
            action=rows_service.writing(located),
        )
        placed = {parent: above.id}
    values = rows_service.given_values(located, body)
    await rows_service.require_members(session, context, located, values)
    columns = {
        **rows_service.column_values(located, values, current=None),
        **placed,
        "name": body.name,
        "position": (
            body.position
            if body.position is not None
            else await rows_service.next_position(session, located, under)
        ),
    }
    row_id = await rows_service.insert(session, located.table, columns)
    if parent is None:
        await resource_access.grant_initial_sharing(
            session,
            context,
            located.tool,
            user=current_user,
            resource_id=row_id,
            initiative_id=placed["initiative_id"],
            payload=body,
            grants=body.grants,
        )
        await session.flush()
    if body.tags:
        await rows_service.set_tags(session, context, kind, row_id, body.tags)
    await rows_service.text_saved(
        session,
        located,
        row_id,
        name=body.name,
        before=None,
        after=columns,
        author=current_user,
    )
    if parent is None:
        await session.commit()
        return await _read(session, context, located, row_id)
    return await _committed(
        session, context, located, row_id, _tool_id(above), "item_added"
    )


@router.get(
    "/{kind}/{row_id}",
    response_model=PluginToolRowRead,
    name="read_plugin_tool_row",
    responses=refuses(
        {403: [KindMessages.TOOL_NOT_ENABLED], 404: [InitiativeMessages.NOT_FOUND]}
    ),
)
async def read_plugin_tool_row(
    kind: str, row_id: int, session: ActorSessionDep, context: ToolRead
) -> PluginToolRowRead:
    """One row of a tool plug-in's tool or of one of its items."""
    tools = routed_tools(session)
    located = rows_service.located_kind(tools, kind)
    row = await rows_service.load_authorized(session, context, located, tools, row_id)
    (read,) = await rows_service.serialize(session, context, located, [row])
    return read


@router.patch(
    "/{kind}/{row_id}",
    response_model=PluginToolRowRead,
    name="update_plugin_tool_row",
    responses=refuses(
        {
            400: [TagMessages.INVALID_TAG_IDS],
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [InitiativeMessages.NOT_FOUND],
            422: [
                CommonMessages.FIELD_CANNOT_BE_NULL,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
                ToolPluginMessages.FIELD_INVALID,
            ],
        }
    ),
)
async def update_plugin_tool_row(
    kind: str,
    row_id: int,
    body: PluginToolRowUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    context: ToolWrite,
) -> PluginToolRowRead:
    """Change a row: its name, its place, its tags and the fields sent. A
    counter is held to its bounds."""
    tools = routed_tools(session)
    located = rows_service.located_kind(tools, kind)
    row = await rows_service.load_authorized(
        session, context, located, tools, row_id, action=rows_service.writing(located)
    )
    await rows_service.update_row(
        session, located, row, body, user=current_user, context=context
    )
    await session.commit()
    return await _read(session, context, located, row_id)


@router.delete(
    "/{kind}/{row_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    name="delete_plugin_tool_row",
    responses=refuses(
        {
            403: [
                KindMessages.OWNER_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [InitiativeMessages.NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
)
async def delete_plugin_tool_row(
    kind: str,
    row_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    context: GuildContextDep,
) -> None:
    """Move a row to the trash with the items under it, as a built-in tool's
    delete does. A tool's row asks the delete right on it, and an item what
    changing one asks of its tool, as a task asks of its project."""
    tools = routed_tools(session)
    located = rows_service.located_kind(tools, kind)
    row = await rows_service.load_authorized(
        session, context, located, tools, row_id, action=rows_service.deleting(located)
    )
    await rows_service.delete_row(
        session, located, row, user=current_user, context=context
    )
    await session.commit()


@router.post(
    "/{kind}/{row_id}/duplicate",
    response_model=PluginToolRowRead,
    status_code=status.HTTP_201_CREATED,
    name="duplicate_plugin_tool_row",
    responses=refuses(
        {
            400: [
                FileMessages.SMART_LINK_URL_INVALID,
                FileMessages.SMART_LINK_URL_REQUIRED,
                FileMessages.SPREADSHEET_INVALID_PAYLOAD,
            ],
            403: [
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                InitiativeMessages.CONTENT_KEPT_IN,
                KindMessages.COMMUNITY_PLUGIN_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PluginMessages.SHARING_NOT_AVAILABLE,
            ],
            404: [InitiativeMessages.NOT_FOUND],
            409: [FileMessages.NAME_ALREADY_EXISTS],
            422: [
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                KindMessages.GRANTEE_LACKS_ACCESS,
                QueryMessages.SHEET_UNREADABLE,
                SharingMessages.PLUGIN_INSTALL_GRANT_NOT_SET_HERE,
                ToolPluginMessages.FIELD_INVALID,
                ToolPluginMessages.PLACEMENT_INVALID,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def duplicate_plugin_tool_row(
    kind: str,
    row_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    context: ToolWrite,
    body: ToolDuplicateRequest | None = None,
) -> PluginToolRowRead:
    """Copy a row with every item under it, as a built-in tool's duplicate
    does: a tool's row into an initiative, its own unless the body names
    another, shared as its source is while it stays there; an item beside
    itself. Beside its source the copy is called "<name> (Copy)" unless the
    body names it."""
    body = body or ToolDuplicateRequest()
    tools = routed_tools(session)
    located = rows_service.located_kind(tools, kind)
    source = await rows_service.load_authorized(
        session, context, located, tools, row_id, action=rows_service.writing(located)
    )
    if rows_service.parent_column(located) is None:
        copy = await tool_copy.duplicate(
            session,
            located.tool,
            source,
            initiative_id=body.target_initiative_id,
            name=body.name,
            user=current_user,
            actor=context,
            payload=body,
        )
        await session.commit()
        return await _read(session, context, located, copy.id)
    if body.target_initiative_id not in (None, source.tool["initiative_id"]):
        raise rows_service.refuse_placement()
    copy = await tool_copy.duplicate_item(session, located, source, name=body.name)
    return await _committed(
        session, context, located, copy.id, _tool_id(source), "item_added"
    )


@router.post(
    "/{kind}/{row_id}/step",
    response_model=PluginToolRowRead,
    name="step_plugin_tool_row",
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [InitiativeMessages.NOT_FOUND],
            422: [ToolPluginMessages.FIELD_INVALID],
        }
    ),
)
async def step_plugin_tool_row(
    kind: str,
    row_id: int,
    body: PluginToolStep,
    session: ActorSessionDep,
    context: ToolWrite,
) -> PluginToolRowRead:
    """Move one counter field of a row, named by its key: by ``by``, signed,
    or by the field's own step, up or ``down``, held within its bounds. Two
    steps landing together each count. Answers the row as it now stands."""
    tools = routed_tools(session)
    located = rows_service.located_kind(tools, kind)
    row = await rows_service.load_authorized(
        session, context, located, tools, row_id, action=rows_service.writing(located)
    )
    await rows_service.step(
        session, located, row.id, body.field, by=body.by, down=body.down
    )
    return await _committed(session, context, located, row_id, _tool_id(row), "updated")


@router.post(
    "/{kind}/{row_id}/actions/{action_id}",
    response_model=PluginToolRowRead,
    name="run_plugin_tool_action",
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [InitiativeMessages.NOT_FOUND, ToolPluginMessages.ACTION_NOT_FOUND],
            422: [PluginMessages.REFERENCE_UNKNOWN, ToolPluginMessages.FIELD_INVALID],
            502: [PluginDataMessages.SERVICE_UNAVAILABLE],
        }
    ),
)
async def run_plugin_tool_action(
    kind: str,
    row_id: int,
    action_id: str,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    context: ToolWrite,
    body: PluginToolActionRun | None = None,
) -> PluginToolRowRead:
    """Run one of the tool's actions on a row, with the answers to its
    ``params``. Its change is made as the caller would make it by hand, all of
    it or none, and the row is answered as it now stands."""
    tools = routed_tools(session)
    located = rows_service.located_kind(tools, kind)
    row = await rows_service.load_authorized(
        session, context, located, tools, row_id, action=rows_service.writing(located)
    )
    await rows_service.run_action(
        session,
        context,
        located,
        tools,
        row,
        action_id,
        body or PluginToolActionRun(),
        author=current_user,
    )
    return await _committed(session, context, located, row_id, _tool_id(row), "updated")


@router.websocket("/{kind}/{row_id}/ws")
async def plugin_tool_stream(
    websocket: WebSocket, guild_id: CommunityIdPath, kind: str, row_id: int
) -> None:
    """Change signals for one row of a tool plug-in's tool: ``{type, id,
    timestamp}`` frames and a heartbeat. The client refetches on each; see
    ``serve_tool_stream``."""
    await serve_tool_stream(websocket, guild_id, kind, row_id)
