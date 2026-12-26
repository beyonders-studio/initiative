"""Generic per-tool endpoints — a tool's kind is the path parameter.

One route serves every tool in the community's tool set, built-in or a tool
plug-in's, so a new tool gets the surface with no per-tool endpoint: loading
+ authorization go through the unified resource-access loader, tag assignment
through the tag-link registry, and the comment switch through the column
every tool carries.
Only tasks keep hand-written tag routes — they are a tool's sub-resources,
not tools themselves.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlmodel import select

from app.api import resource_access
from app.api.deps import (
    GuildContextDep,
    RLSSessionDep,
    get_current_active_user,
)
from app.api.refusals import refuses
from app.api.v1.tenant_endpoints import tool_lists
from app.core.messages import (
    FolderMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    QueryMessages,
    TagMessages,
    ToolLayoutMessages,
)
from app.core.tools import Tool, kind_refusal
from app.db.query import ids_in
from app.db.tool_rows import table_of
from app.models.platform.user import User
from app.models.tenant.tag import Tag
from app.schemas.kinds import require_kind
from app.schemas.query import ItemList
from app.schemas.tenant.comment import ToolCommentSettings
from app.schemas.tenant.tag import TagSetRequest, TagSummary
from app.schemas.tenant.tool import ToolReorderRequest
from app.services.content_sockets import sockets
from app.services.tenant import personal_items as personal_items_service
from app.services.tenant import required_fields
from app.services.tenant import tags as tags_service
from app.services.tenant.lifecycle_tree import set_columns

router = APIRouter()


@router.post(
    "/{tool}/reorder",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            400: [QueryMessages.INVALID_CONDITIONS],
            404: [FolderMessages.NOT_FOUND, KindMessages.NOT_FOUND],
            422: [PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def reorder_tool(
    tool: str,
    reorder_in: ToolReorderRequest,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> Response:
    """Put the reader's own list of a tool in an order of their own: the rows
    given first, in that order, then the rest of the list where it stood. Ids
    the reader cannot see are ignored. The list follows it, and so do the
    tool's pins in the reader's sidebar."""
    kind = Tool._value2member_map_.get(tool)
    if kind not in tool_lists.READER_ORDERED:
        raise kind_refusal(tool, KindMessages.NOT_FOUND, 404)
    kind = Tool(tool)
    current = await tool_lists.reader_order(session, guild_context, kind)
    visible = set(current)
    order = list(dict.fromkeys([i for i in reorder_in.ids if i in visible] + current))
    if order != current:
        await personal_items_service.place_tools(
            session, user_id=current_user.id, kind=kind.value, order=order
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put(
    "/{tool}/{tool_id}/tags",
    response_model=ItemList[TagSummary],
    responses=refuses(
        {
            400: [
                TagMessages.INVALID_TAG_IDS,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [InitiativeMessages.NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
)
async def set_tool_tags(
    tool: str,
    tool_id: int,
    tags_in: TagSetRequest,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> ItemList[TagSummary]:
    """Set tags on any tool entity. Replaces all existing tags with the
    provided list and returns the entity's new tags. Requires write access."""
    tools = guild_context.tools
    require_kind(tools, tool, Tool, items=False)
    row = await resource_access.load_kind(
        session, tool, tool_id, current_user, guild_context, access="write"
    )
    required = await required_fields.required_of(session, guild_context, row)
    tag_ids = await tags_service.set_entity_tags(
        session,
        tags_service.tag_links(tools)[tool],
        guild_id=guild_context.guild_id,
        entity_id=row.id,
        tag_ids=tags_in.tag_ids,
    )
    await set_columns(
        session, table_of(row), [row.id], {"updated_at": datetime.now(UTC)}
    )
    await required_fields.refuse_emptied(session, required)
    await session.commit()

    sockets.signal(guild_context.guild_id, tools.by_kind[tool], row.id, "updated")

    if not tag_ids:
        return ItemList(items=[])
    # Re-read under the session-wide soft-delete filter. A tag trashed by a
    # concurrent request between the write above and this read is filtered out
    # here — skip it rather than KeyError (the tag service drops an assignment
    # whose tag is gone the same way), so the race returns a clean list, never
    # a 500.
    tags_by_id = {
        tag.id: tag
        for tag in (
            await session.exec(select(Tag).where(ids_in(Tag.id, tag_ids)))
        ).all()
    }
    return ItemList(
        items=[
            TagSummary(id=tag.id, name=tag.name, color=tag.color)
            for tag_id in tag_ids
            if (tag := tags_by_id.get(tag_id)) is not None
        ]
    )


@router.put(
    "/{tool}/{tool_id}/comments",
    response_model=ToolCommentSettings,
    responses=refuses(
        {
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [InitiativeMessages.NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
)
async def set_tool_comment_settings(
    tool: str,
    tool_id: int,
    settings_in: ToolCommentSettings,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> ToolCommentSettings:
    """Turn the comment thread on any tool entity on or off. Requires write
    access, the same level that posting to the thread takes.

    Turning it off keeps the comments that are already there — nothing is
    deleted; the thread stops being readable or writable until it is turned
    back on. A task's thread is its own and is never affected by its project's
    switch.
    """
    require_kind(guild_context.tools, tool, Tool, items=False)
    row = await resource_access.load_kind(
        session, tool, tool_id, current_user, guild_context, access="write"
    )
    await set_columns(
        session,
        table_of(row),
        [row.id],
        {
            "comments_enabled": settings_in.comments_enabled,
            "updated_at": datetime.now(UTC),
        },
    )
    await session.commit()

    sockets.signal(
        guild_context.guild_id, guild_context.tools.by_kind[tool], row.id, "updated"
    )

    return ToolCommentSettings(comments_enabled=settings_in.comments_enabled)
