"""An item's history — a tool's or anything inside one, by its kind.

These routes serve every kind in the community's tool set, built-in or a tool
plug-in's. Each asks the item at write: history is for whoever can edit it, and
its own policies narrow each revision further
(``app.db.initiative_rls.revisions_path``). Restoring a version is an edit,
made through the item's own routes, so it has no route here.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api import resource_access
from app.api.deps import (
    AIRequestDep,
    GuildContextDep,
    RLSSessionDep,
    get_current_active_user,
)
from app.api.refusals import AI_PROVIDER_CODES, AI_SETUP_CODES, refuses
from app.core.messages import (
    AIMessages,
    CommonMessages,
    FileMessages,
    HistoryMessages,
    KindMessages,
)
from app.core.search import SearchEntityType
from app.models.platform.user import User
from app.schemas.ai_generation import AIStreamEvent
from app.schemas.kinds import require_kind
from app.schemas.query import ItemList
from app.schemas.tenant.revision import (
    CellChange,
    ChangeSummaryRequest,
    RevisionBody,
    RevisionNameUpdate,
    RevisionPage,
    RevisionRead,
)
from app.services import ai_generation
from app.services.tenant import body_history, body_states
from app.services.tenant import revisions as revisions_service
from app.services.tenant.collaboration import current_content
from app.services.tenant.collaborative_resources import (
    registered_types,
    resource_for,
)

router = APIRouter()

#: Revisions a page holds unless asked for fewer, and the most it holds.
PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


@router.get(
    "/{kind}/{item_id}",
    response_model=RevisionPage,
    responses=refuses(
        {
            403: [
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            409: [CommonMessages.CONTENT_IS_FROZEN],
        }
    ),
)
async def read_history(
    kind: str,
    item_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    cursor: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = PAGE_SIZE,
) -> RevisionPage:
    """An item's history, newest first, a page at a time: ``cursor`` is the
    last page's ``next_cursor``. For whoever can edit the item."""
    tools = guild_context.tools
    require_kind(tools, kind, tools.content_kinds)
    await resource_access.load_kind(
        session, kind, item_id, current_user, guild_context, access="write"
    )
    items, next_cursor = await revisions_service.page(
        session, tools, kind, item_id, before=cursor, limit=limit
    )
    return RevisionPage(items=items, next_cursor=next_cursor)


@router.get(
    "/{kind}/{item_id}/cell",
    response_model=ItemList[CellChange],
    responses=refuses(
        {
            403: [
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            409: [CommonMessages.CONTENT_IS_FROZEN],
        }
    ),
)
async def read_cell_history(
    kind: str,
    item_id: int,
    sheet: str,
    cell: str,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> ItemList[CellChange]:
    """Each change to one cell of a spreadsheet, newest first, with what the
    cell held after it. Nothing for an item that is no spreadsheet."""
    tools = guild_context.tools
    require_kind(tools, kind, tools.content_kinds)
    await resource_access.load_kind(
        session, kind, item_id, current_user, guild_context, access="write"
    )
    if kind != SearchEntityType.file.value:
        return ItemList(items=[])
    return ItemList(
        items=[
            CellChange.model_validate(
                {
                    "id": row.id,
                    "occurred_at": row.occurred_at,
                    "editors": row.editors,
                    "install_id": row.install_id,
                    "value": value,
                }
            )
            for row, value in await body_history.cell_history(
                session, item_id, sheet, cell
            )
        ]
    )


@router.get(
    "/{kind}/{item_id}/{revision_id}/body",
    response_model=RevisionBody,
    responses=refuses(
        {
            403: [
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [HistoryMessages.REVISION_NOT_FOUND, KindMessages.NOT_FOUND],
            409: [CommonMessages.CONTENT_IS_FROZEN],
        }
    ),
)
async def read_version_body(
    kind: str,
    item_id: int,
    revision_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> RevisionBody:
    """The item's body as it was at ``revision_id``, one of its body's
    revisions (``edited``)."""
    tools = guild_context.tools
    require_kind(tools, kind, tools.content_kinds)
    await resource_access.load_kind(
        session, kind, item_id, current_user, guild_context, access="write"
    )
    content = (
        await body_history.body_at(session, kind, item_id, revision_id)
        if kind in registered_types()
        else None
    )
    if content is None:
        raise HTTPException(status_code=404, detail=HistoryMessages.REVISION_NOT_FOUND)
    return RevisionBody(content=content)


@router.post(
    "/{kind}/{item_id}/ai/summary",
    response_class=ai_generation.AIStreamResponse,
    dependencies=[AIRequestDep],
    responses={
        200: {"model": AIStreamEvent},
        **refuses(
            {
                400: [
                    *AI_SETUP_CODES,
                    AIMessages.NOTHING_CHANGED,
                    FileMessages.AI_NATIVE_ONLY,
                ],
                402: [AIMessages.NO_CREDITS],
                403: [
                    KindMessages.NOT_FOUND,
                    KindMessages.TOOL_NOT_ENABLED,
                    KindMessages.WRITE_ACCESS_REQUIRED,
                ],
                404: [HistoryMessages.REVISION_NOT_FOUND, KindMessages.NOT_FOUND],
                429: [AIMessages.BUSY],
                502: AI_PROVIDER_CODES,
            }
        ),
    },
)
async def summarize_changes(
    kind: str,
    item_id: int,
    payload: ChangeSummaryRequest,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    fresh: ai_generation.FreshDep,
) -> ai_generation.AIStreamResponse:
    """A summary of what changed in a document's body from its revision
    ``since`` to ``until``, or to now, streamed as it is written. For whoever
    can edit it, and only for a body the editor writes."""
    tools = guild_context.tools
    require_kind(tools, kind, tools.content_kinds)
    await resource_access.load_kind(
        session, kind, item_id, current_user, guild_context, access="write"
    )
    if kind not in registered_types():
        raise HTTPException(status_code=404, detail=HistoryMessages.REVISION_NOT_FOUND)
    spec = resource_for(kind)
    found = await spec.load(session, item_id, guild_context.guild_id)
    if found is None:
        raise HTTPException(status_code=404, detail=HistoryMessages.REVISION_NOT_FOUND)
    if body_states.for_row(found.body) is not body_states.LEXICAL:
        raise HTTPException(status_code=400, detail=FileMessages.AI_NATIVE_ONLY)
    before = await body_history.body_at(session, kind, item_id, payload.since)
    if payload.until is None:
        await session.refresh(found.body, [spec.content_column])
        after = await current_content(
            guild_context.guild_id,
            kind,
            item_id,
            getattr(found.body, spec.content_column),
        )
    else:
        after = await body_history.body_at(session, kind, item_id, payload.until)
    if before is None or after is None:
        raise HTTPException(status_code=404, detail=HistoryMessages.REVISION_NOT_FOUND)
    return ai_generation.AIStreamResponse(
        await ai_generation.summarize_changes(
            session,
            current_user,
            guild_context.guild_id,
            before=before,
            after=after,
            editors=await body_history.editors_between(
                session, kind, item_id, payload.since, payload.until
            ),
            target_type=kind,
            target_id=item_id,
            initiative_id=found.initiative_id,
            fresh=fresh,
        )
    )


@router.patch(
    "/{kind}/{item_id}/{revision_id}",
    response_model=RevisionRead,
    responses=refuses(
        {
            403: [
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [HistoryMessages.REVISION_NOT_FOUND, KindMessages.NOT_FOUND],
            422: [CommonMessages.RESERVED_SIGIL_IN_NAME],
        }
    ),
)
async def name_version(
    kind: str,
    item_id: int,
    revision_id: int,
    payload: RevisionNameUpdate,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> RevisionRead:
    """Name the version ending at ``revision_id``, or clear its name."""
    tools = guild_context.tools
    require_kind(tools, kind, tools.content_kinds)
    await resource_access.load_kind(
        session, kind, item_id, current_user, guild_context, access="write"
    )
    revision = await revisions_service.name(
        session, kind, item_id, revision_id, payload.name
    )
    if revision is None:
        raise HTTPException(status_code=404, detail=HistoryMessages.REVISION_NOT_FOUND)
    read = RevisionRead.model_validate(revision)
    await session.commit()
    return read
