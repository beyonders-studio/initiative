"""Putting the archive stamps an import carries on what it wrote, last.

Archived content takes no writes, down through everything inside it
(``app.db.frozen``). An import writes an archived project's tasks, a wiki's
pages, an item's comments and sharing after the item itself, so the stamp
cannot go on as the row does: each importer records it
(``ImportContext.archive_later``) and the job puts every one on once nothing
is left to write, the things inside an item before the item, and an
initiative after everything in it.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db.session import routed_tools

#: The kind an initiative's own stamp is recorded under.
INITIATIVE = "initiative"


async def stamp_archives(
    session: AsyncSession, archives: Iterable[tuple[str, int, datetime]]
) -> int:
    """Archive each ``(kind, id, archived_at)`` row that is not archived
    already, innermost first. Returns how many were stamped. A kind this
    community has no table for is passed over."""
    tools = routed_tools(session)

    def depth(kind: str) -> int:
        if kind == INITIATIVE:
            return 2
        return 1 if kind in tools.by_kind else 0

    stamped = 0
    for kind, entity_id, when in sorted(archives, key=lambda a: depth(a[0])):
        name = "initiatives" if kind == INITIATIVE else tools.kind_tables.get(kind)
        table = tools.tables.get(name) if name is not None else None
        if table is None or "archived_at" not in table.c:
            continue
        result = await session.exec(
            update(table)
            .where(table.c.id == entity_id, table.c.archived_at.is_(None))
            .values(archived_at=when)
        )
        stamped += int(result.rowcount or 0)
    return stamped
