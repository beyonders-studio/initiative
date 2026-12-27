"""Archiving: one pair of endpoints for everything that can be finished with.

Archiving says *this is done, leave it alone*. Everything an initiative offers
can reach that point, and so can a task and an initiative itself, so the set of
things this serves is derived (``ARCHIVE_TARGETS``) rather than listed — a new
tool becomes archivable by joining the ``Tool`` enum.

Which is why this is one polymorphic pair and not ten near-identical routes on
ten routers, the same shape the trash can already uses for restore and purge.

What archiving *does* is one column, ``archived_at``, on the thing named and on
everything inside it — see ``services.tenant.archive`` for the cascade. The
consequence is the database's: an archived row and everything under it stops
taking writes (``app.db.frozen``). So these handlers decide who may ask, and
both rules live in one place rather than in each of them.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import selectinload, undefer
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    plugin_scope_by,
)
from app.api.refusals import refuses
from app.core.errors import CodedError
from app.core.messages import (
    GuildMessages,
    InitiativeMessages,
    KindMessages,
    TaskMessages,
)
from app.core.plugin_scopes import PluginScopeAccess, scope_name, tool_resource
from app.core.tools import ARCHIVE_TARGETS, KINDS, Tool, kind_refusal, plural_of
from app.db.base import MODELS_BY_TABLE
from app.db.query import ids_in
from app.db.session import routed_tools
from app.db.tool_rows import ToolRow, load_row, locate
from app.models.platform.guild import AdminSurface
from app.models.platform.user import User
from app.models.tenant._mixins import archive_models
from app.models.tenant.task import Task
from app.schemas.kinds import BulkResponse
from app.schemas.tenant.archive import (
    ArchivableType,
    ArchiveBulkRequest,
    ArchiveResponse,
)
from app.services.permissions import Action, DacResource, require_access
from app.services.tenant import archive as archive_service
from app.services.tenant import column_limits

router = APIRouter(route_class=ActorRoute)


def _governing(entity_type: str) -> Tool:
    """The tool whose sharing answers for this kind: its own, or the one it
    lives in."""
    return KINDS[entity_type].parent or Tool(entity_type)


#: What an installed plug-in needs to archive each kind: the write scope of the tool
#: whose sharing governs it. An initiative is the guild admins' to archive, so
#: no plug-in may ask for one.
_ARCHIVE_SCOPES: dict[str, str] = {
    target: scope_name(tool_resource(_governing(target)), PluginScopeAccess.write)
    for target in ARCHIVE_TARGETS
    if target != "initiative"
}
ArchiveWrite = Annotated[
    ActorContext, Depends(plugin_scope_by("entity_type", _ARCHIVE_SCOPES))
]

#: Wire name -> the model it addresses. Derived from the mixin: the archivable
#: models are the ones carrying ``ArchiveMixin``, and a target's table is its
#: own plural, so neither half is written down twice. A target with no
#: archivable model behind it fails at import rather than at request time.


def _archivable(target: str) -> type:
    model = MODELS_BY_TABLE[plural_of(target)]
    if model not in archive_models():  # pragma: no cover — a registry mistake
        raise RuntimeError(f"{target} names no model that can be archived")
    return model


ARCHIVE_REGISTRY: dict[str, type] = {
    target.value: _archivable(target.value) for target in ArchivableType
}


def _read_together(entity_type: str) -> bool:
    """Whether rows of this kind are read by one query, with what the access
    decision needs already on them: every built-in kind but one in no one
    instance of its tool (a collection), which answers for itself."""
    return entity_type in ARCHIVE_REGISTRY and (
        entity_type == "initiative" or not KINDS[entity_type].standalone
    )


def _query(entity_type: str) -> Any:
    """Rows of a kind :func:`_read_together` reads. Every tool carries
    ``initiative`` and ``grants``, so one query serves them all, and a row
    inside a tool is read with its tool's; an initiative is read for its own
    check below."""
    model = ARCHIVE_REGISTRY[entity_type]
    stmt = select(model)
    inside = KINDS[entity_type].parent if entity_type != "initiative" else None
    if inside is not None:
        tool = ARCHIVE_REGISTRY[inside.value]
        via = getattr(model, inside.value)
        return stmt.options(
            selectinload(via).selectinload(tool.grants),
            selectinload(via).selectinload(tool.initiative),
            selectinload(via).undefer(tool.actions),
        )
    if entity_type != "initiative":
        return stmt.options(
            selectinload(model.initiative),
            selectinload(model.grants),
            undefer(model.actions),
        )
    return stmt


def _not_found(entity_type: str) -> HTTPException | CodedError:
    if entity_type == "initiative":
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=InitiativeMessages.NOT_FOUND,
        )
    return KINDS[entity_type].not_found()


async def _load(session: AsyncSession, entity_type: str, entity_id: int) -> Any:
    """The row, with what the access decision needs already on it.

    A tool plug-in's row is read with what the request may do to its tool, and
    a collection by its own rule. RLS has already decided whether the row is
    visible at all, so a miss here is a 404 in the ordinary way, as is a kind
    the community does not have.
    """
    tools = routed_tools(session)
    located = locate(tools, entity_type)
    if located is not None:
        found = await load_row(session, located, tools, entity_id)
        if found is None:
            raise kind_refusal(entity_type, KindMessages.NOT_FOUND, 404)
        return found
    if entity_type not in ARCHIVE_REGISTRY:
        raise kind_refusal(entity_type, KindMessages.NOT_FOUND, 404)
    model = ARCHIVE_REGISTRY[entity_type]
    if not _read_together(entity_type):
        # In no one instance of its tool: it answers for itself.
        return await resource_access.load_child(session, model, entity_id)
    row = (
        await session.exec(_query(entity_type).where(model.id == entity_id))
    ).one_or_none()
    if row is None:
        raise _not_found(entity_type)
    return row


async def _load_many(
    session: AsyncSession, entity_type: str, entity_ids: list[int]
) -> list[Any]:
    """Every row named, each as :func:`_load` reads it, and refused as it
    refuses one: a built-in kind's in one query, the rest one at a time."""
    ids = list(dict.fromkeys(entity_ids))
    if not _read_together(entity_type):
        return [await _load(session, entity_type, entity_id) for entity_id in ids]
    model = ARCHIVE_REGISTRY[entity_type]
    rows = (await session.exec(_query(entity_type).where(ids_in(model.id, ids)))).all()
    found = {row.id: row for row in rows}
    if len(found) != len(ids):
        raise _not_found(entity_type)
    return [found[entity_id] for entity_id in ids]


async def _authorize(
    session: AsyncSession,
    entity_type: str,
    row: Any,
    user: User | None,
    guild_context: ActorContext,
) -> None:
    """Who may put this away, and who may take it back out.

    A tool answers to its own sharing, like any other write to it. A row inside
    a tool, like a task, answers to the tool it is in, and one in no instance
    of its tool (a collection) to its own rule for changing it. An initiative
    answers to the guild admins:
    archiving one hides it from every member's sidebar and freezes everything
    inside it, which is a guild-wide act rather than one initiative's.

    Either direction asks for the change the row's state allows: an edit
    while it is live, taking it back out once it is archived — so archiving
    one that is already archived answers with the stamp it has rather than
    refusing. The write itself is a lifecycle column, which is all the database
    will accept here either way.
    """
    if entity_type == "initiative":
        if not guild_context.holds_surface(AdminSurface.initiatives):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=GuildMessages.COMMUNITY_ADMIN_REQUIRED,
            )
        return
    if isinstance(row, ToolRow):
        # A tool plug-in's row answers to its tool's sharing, as a task does.
        located = locate(routed_tools(session), entity_type)
        assert located is not None
        archived = row.tool["archived_at"] is not None
        action = Action.unarchive if archived else Action.edit
        require_access(
            DacResource(located.tool), row, context=guild_context, action=action
        )
        return
    standalone = KINDS[entity_type].standalone
    governing = _governing(entity_type)
    subject = (
        row
        if standalone or governing.value == entity_type
        else getattr(row, governing.value)
    )
    action = Action.unarchive if subject.archived_at is not None else Action.edit
    if standalone:
        await resource_access.require_may_change(
            session, row, user, guild_context, action=action
        )
        return
    resource_access.authorize(
        governing, subject, user, action=action, context=guild_context
    )


# The bulk routes come first: their last segment would otherwise be read as
# an id.
@router.post(
    "/archive/{entity_type}/bulk",
    response_model=BulkResponse,
    responses=refuses(
        {
            403: [
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [InitiativeMessages.NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
)
async def archive_entities(
    entity_type: str,
    payload: ArchiveBulkRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ArchiveWrite,
) -> BulkResponse:
    """Archive many things of one kind, and everything inside each, under one
    stamp: all of them, or none when any one may not be. One already archived
    keeps the stamp it has."""
    rows = await _load_many(session, entity_type, payload.entity_ids)
    for row in rows:
        await _authorize(session, entity_type, row, current_user, guild_context)
    await archive_service.archive_entities(session, rows)
    await session.commit()
    return BulkResponse(updated_count=len(rows))


@router.post(
    "/unarchive/{entity_type}/bulk",
    response_model=BulkResponse,
    responses=refuses(
        {
            403: [
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [InitiativeMessages.NOT_FOUND, KindMessages.NOT_FOUND],
            409: [TaskMessages.STATUS_AT_LIMIT],
        }
    ),
)
async def unarchive_entities(
    entity_type: str,
    payload: ArchiveBulkRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ArchiveWrite,
) -> BulkResponse:
    """Take many things of one kind back out, each with everything its
    archiving took: all of them, or none when any one may not be. One already
    live is left as it is."""
    rows = await _load_many(session, entity_type, payload.entity_ids)
    for row in rows:
        await _authorize(session, entity_type, row, current_user, guild_context)
    await _unarchive(session, rows, guild_context)
    await session.commit()
    return BulkResponse(updated_count=len(rows))


async def _unarchive(
    session: AsyncSession, rows: list[Any], guild_context: ActorContext
) -> None:
    """Take ``rows`` back out. A task back out of the archive goes back into
    its column, which has to have space for it."""
    returning: dict[int, list[Task]] = {}
    for row in rows:
        if isinstance(row, Task) and row.archived_at is not None:
            returning.setdefault(row.project_id, []).append(row)
    await archive_service.unarchive_entities(session, rows)
    for project_id, tasks in returning.items():
        await column_limits.refuse_full_columns(
            session, guild_context, project_id, tasks
        )


@router.post(
    "/archive/{entity_type}/{entity_id}",
    response_model=ArchiveResponse,
    responses=refuses(
        {
            403: [
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [InitiativeMessages.NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
)
async def archive_entity(
    entity_type: str,
    entity_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ArchiveWrite,
) -> ArchiveResponse:
    """Mark a thing finished with, and everything inside it. Idempotent: an
    already-archived row keeps the stamp it has, so the date means when it was
    archived, not when it was last asked about."""
    row = await _load(session, entity_type, entity_id)
    await _authorize(session, entity_type, row, current_user, guild_context)
    # Read the stamp back from the service, not off the row: committing expires
    # the instance, and reaching for the column afterwards would be a lazy load
    # with no async context to run in.
    stamp = await archive_service.archive_entity(session, row)
    await session.commit()
    return ArchiveResponse(
        entity_type=entity_type, entity_id=entity_id, archived_at=stamp
    )


@router.post(
    "/unarchive/{entity_type}/{entity_id}",
    response_model=ArchiveResponse,
    responses=refuses(
        {
            403: [
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [InitiativeMessages.NOT_FOUND, KindMessages.NOT_FOUND],
            409: [TaskMessages.STATUS_AT_LIMIT],
        }
    ),
)
async def unarchive_entity(
    entity_type: str,
    entity_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ArchiveWrite,
) -> ArchiveResponse:
    """Take it back out, and with it everything that archiving took. Anything
    inside that was archived on its own occasion stays archived. Idempotent on a
    live row."""
    row = await _load(session, entity_type, entity_id)
    await _authorize(session, entity_type, row, current_user, guild_context)
    await _unarchive(session, [row], guild_context)
    await session.commit()
    return ArchiveResponse(
        entity_type=entity_type, entity_id=entity_id, archived_at=None
    )
