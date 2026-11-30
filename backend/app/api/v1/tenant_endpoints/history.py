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
from app.api.deps import GuildContextDep, RLSSessionDep, get_current_active_user
from app.core.messages import HistoryMessages
from app.core.search import SearchEntityType
from app.models.platform.user import User
from app.schemas.kinds import require_kind
from app.schemas.tenant.revision import (
    CellChange,
    RevisionBody,
    RevisionNameUpdate,
    RevisionPage,
    RevisionRead,
)
from app.services.tenant import body_history
from app.services.tenant import revisions as revisions_service
from app.services.tenant.collaborative_resources import registered_types

router = APIRouter()

#: Revisions a page holds unless asked for fewer, and the most it holds.
PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


@router.get("/{kind}/{item_id}", response_model=RevisionPage)
async def read_history(
    kind: str,
    item_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    before: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = PAGE_SIZE,
) -> RevisionPage:
    """An item's history, newest first, a page at a time: ``before`` is the
    page before's ``next_before``. For whoever can edit the item."""
    tools = guild_context.tools
    require_kind(tools, kind, tools.content_kinds)
    await resource_access.load_kind(
        session, kind, item_id, current_user, guild_context, access="write"
    )
    items, next_before = await revisions_service.page(
        session, tools, kind, item_id, before=before, limit=limit
    )
    return RevisionPage(items=items, next_before=next_before)


@router.get("/{kind}/{item_id}/cell", response_model=list[CellChange])
async def read_cell_history(
    kind: str,
    item_id: int,
    sheet: str,
    cell: str,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> list[CellChange]:
    """Each change to one cell of a spreadsheet, newest first, with what the
    cell held after it. Nothing for an item that is no spreadsheet."""
    tools = guild_context.tools
    require_kind(tools, kind, tools.content_kinds)
    await resource_access.load_kind(
        session, kind, item_id, current_user, guild_context, access="write"
    )
    if kind != SearchEntityType.file.value:
        return []
    return [
        CellChange.model_validate(
            {
                "id": row.id,
                "occurred_at": row.occurred_at,
                "editors": row.editors,
                "install_id": row.install_id,
                "value": value,
            }
        )
        for row, value in await body_history.cell_history(session, item_id, sheet, cell)
    ]


@router.get("/{kind}/{item_id}/{revision_id}/body", response_model=RevisionBody)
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


@router.patch("/{kind}/{item_id}/{revision_id}", response_model=RevisionRead)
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
