"""Archiving and unarchiving, with the cascade that makes it mean something.

Archiving says *this is finished with*. What is inside a finished thing is
finished too, so archiving an initiative archives the tools in it, and archiving
a project archives its tasks — the same shape the trash can already has, and for
the same reason: a surface that lists live work reads one column, and a project
inside an archived initiative that still reads as live would be shown as live.

The stamp is shared. Every row a cascade touches gets the SAME ``archived_at``
as the row that started it, which is what lets unarchiving put back exactly what
this archiving took: a child archived earlier, on its own, carries a different
timestamp and keeps it. That mirrors ``soft_delete``'s ``deleted_at`` rule.

The tree is derived — the trash can's tree narrowed to the tables that can be
archived — so a tool that becomes archivable joins the cascade by declaring
the mixin, and the two lifecycles cannot disagree about what is inside what.
An entity is a model's instance or a tool plug-in's row
(``app.db.tool_rows.ToolRow``).

Both walks go a level at a time, shallowest first, with a flush between: a row
may not clear a stamp the thing above it still carries, so a child written
before its parent was brought back would be refused. The unit of work orders
UPDATEs by mapper rather than by the order they were added, so the levels are
flushed explicitly rather than assumed.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from sqlalchemy import Table
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.tool_set import KEPT_TOOL_SETS, ToolSet
from app.db.session import routed_tools
from app.models.tenant._mixins import ArchiveMixin
from app.services.tenant.lifecycle_tree import (
    Edge,
    Level,
    cascade_children,
    record_lifecycle,
    set_columns,
    subtree_levels,
)


@lru_cache(KEPT_TOOL_SETS)
def archive_children(tools: ToolSet) -> dict[Table, list[Edge]]:
    """The trash can's tree in a community with ``tools``, narrowed to what
    can be archived: the tables that carry the stamp."""
    tree: dict[Table, list[Edge]] = {}
    for parent, children in cascade_children(tools).items():
        if "archived_at" not in parent.c:
            continue
        archivable = [edge for edge in children if "archived_at" in edge.table.c]
        if archivable:
            tree[parent] = archivable
    return tree


async def _levels(
    session: AsyncSession,
    entities: Sequence[Any],
    *,
    matching: datetime | None,
) -> list[Level]:
    """The entities and every archivable descendant, grouped by depth.

    ``matching`` picks the set: ``None`` takes the ones still live (what
    archiving stamps), a timestamp takes the ones this archiving stamped (what
    unarchiving brings back).
    """

    def where(table: Table) -> Any:
        column = table.c.archived_at
        if matching is not None:
            return column == matching
        # A held row is left as it is when what it sits in is archived.
        if "held_at" in table.c:
            return column.is_(None) & table.c.held_at.is_(None)
        return column.is_(None)

    tree = archive_children(routed_tools(session))
    return await subtree_levels(session, entities, tree=tree, where=where)


async def _write(
    session: AsyncSession, levels: list[Level], archived_at: datetime | None
) -> None:
    for level in levels:
        for table, ids in level.items():
            await set_columns(session, table, ids, {"archived_at": archived_at})
        await session.flush()


async def archive_entity(session: AsyncSession, entity: Any) -> datetime:
    """Archive it and everything inside it. Idempotent: an already-archived row
    keeps the stamp it has, so the date says when it was archived rather than
    when it was last asked about. The caller commits."""
    if entity.archived_at is not None:
        return entity.archived_at
    return await archive_entities(session, [entity])


async def archive_entities(session: AsyncSession, entities: Sequence[Any]) -> datetime:
    """Archive live rows and everything inside them, all under one stamp, so
    each one's unarchive puts back what this took. Rows already archived keep
    the stamp they have. The caller commits."""
    archived_at = datetime.now(UTC)
    live = [entity for entity in entities if entity.archived_at is None]
    if live:
        await session.flush()
        await _write(session, await _levels(session, live, matching=None), archived_at)
        await record_lifecycle(session, AuditEventType.CONTENT_ARCHIVED, live)
    return archived_at


async def unarchive_entities(session: AsyncSession, entities: Sequence[Any]) -> None:
    """Put each back, and with it everything its archiving took. Rows already
    live are left as they are. The caller commits."""
    archived = [entity for entity in entities if entity.archived_at is not None]
    if not archived:
        return
    await session.flush()
    # What an archiving took is what carries its stamp, so the rows go back a
    # stamp at a time, and every set is collected before anything is cleared.
    stamps: dict[datetime, list[Any]] = {}
    for entity in archived:
        stamps.setdefault(entity.archived_at, []).append(entity)
    levels = [
        level
        for stamp, rows in stamps.items()
        for level in await _levels(session, rows, matching=stamp)
    ]
    await _write(session, levels, None)
    await record_lifecycle(session, AuditEventType.CONTENT_UNARCHIVED, archived)


#: What the ``archived`` query parameter says, written once for every tool's
#: list rather than reworded on each.
ARCHIVED_QUERY_DESCRIPTION = (
    "true lists what has been archived instead of what is live. Omit for the "
    "live list, which is what every other view shows."
)


def archive_filter_clause(model: type[ArchiveMixin], archived: bool | None):
    """The WHERE clause a tool's list needs to answer ``archived``.

    A list shows live rows unless it is asked for the archive. That is what
    makes archiving mean anything on a list — the default view is the work in
    front of you — and it is why the archive view has to exist: a row nobody can
    find is a row nobody can take back out.

    ``None`` and ``false`` mean the same thing here, the way they do for the
    project list this generalises.
    """
    return model.archived_at.isnot(None) if archived else model.archived_at.is_(None)
