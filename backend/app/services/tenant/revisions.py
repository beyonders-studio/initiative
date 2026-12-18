"""An item's history: reading it, naming a version, and letting it go.

The capture trigger writes every revision (``app.db.event_capture``); nothing
here does. A revision is read under its own policies, which admit whoever can
edit its item now, could reach where the change was made, and can read what it
names (``app.db.initiative_rls.revisions_path``), so a page lists exactly what
its reader may see.

History is kept for the community's window: the figure its plan gives it
(``history_days``, a community rule only the deployment writes), or the
deployment's. A revision of an item the platform holds waits out the hold,
whatever its age, and purging an item takes its history with it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, exists, false, not_, or_
from sqlmodel import col, delete, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.rules import MIN_GUILD_RETENTION_DAYS, SetBy
from app.core.tool_set import ToolSet
from app.db.query import ids_in
from app.db.session import session_tools
from app.db.soft_delete_filter import select_including_deleted
from app.models.platform.rule import CommunityRule
from app.models.tenant.revision import Revision
from app.schemas.tenant.revision import RevisionRead

if TYPE_CHECKING:
    from app.services.tenant.expiry import Expiring

#: The community and deployment rule that says how long history is kept.
RULE = "history_days"

#: The soonest history comes due after it is written: the shortest window a
#: community may keep it for. The expiry visit reads each community's own.
SOONEST_DUE = timedelta(days=MIN_GUILD_RETENTION_DAYS)


@dataclass(frozen=True)
class Windows:
    """How long each community keeps history, read once for a pass."""

    default: int
    #: The communities whose plan gives a figure of its own.
    by_guild: dict[int, int]

    def days(self, guild_id: int) -> int:
        return self.by_guild.get(guild_id, self.default)


async def windows(session: AsyncSession) -> Windows:
    """Every community's window, from the rules it and the deployment keep.
    Read outside any community, where the rules are."""
    from app.services.platform import rules

    default = (await rules.platform_values(session))[RULE]
    rows = await session.exec(
        select(CommunityRule.guild_id, CommunityRule.amount).where(
            col(CommunityRule.key) == RULE,
            col(CommunityRule.user_id).is_(None),
            col(CommunityRule.set_by) == SetBy.deployment.value,
            col(CommunityRule.amount).is_not(None),
        )
    )
    return Windows(default=default, by_guild={g: int(d) for g, d in rows.all()})


def _readable(revision: Revision, tools: ToolSet) -> RevisionRead | None:
    """A revision as its item reads today: only the columns its table still
    has, and nothing at all where none of what it changed is left."""
    table = tools.tables.get(revision.source)
    if table is None:
        return None

    def current(values: dict | None) -> dict | None:
        if values is None:
            return None
        return {key: value for key, value in values.items() if key in table.c}

    changes = current(revision.changes)
    if revision.changes and not changes:
        return None
    read = RevisionRead.model_validate(revision)
    read.changes = changes
    read.source_row = current(revision.source_row)
    return read


async def page(
    session: AsyncSession,
    tools: ToolSet,
    kind: str,
    item_id: int,
    *,
    before: int | None,
    limit: int,
) -> tuple[list[RevisionRead], int | None]:
    """One page of an item's history, newest first, and where the next page
    starts (``None`` at the end). A revision whose every change names a
    column the item no longer has is passed over."""
    query = (
        select(Revision)
        .where(col(Revision.item_kind) == kind, col(Revision.item_id) == item_id)
        .order_by(col(Revision.id).desc())
        .limit(limit + 1)
    )
    if before is not None:
        query = query.where(col(Revision.id) < before)
    rows = list((await session.exec(query)).all())
    readable = [
        read for row in rows[:limit] if (read := _readable(row, tools)) is not None
    ]
    return readable, (rows[limit - 1].id if len(rows) > limit else None)


async def name(
    session: AsyncSession,
    kind: str,
    item_id: int,
    revision_id: int,
    value: str | None,
) -> Revision | None:
    """Name the version ending at ``revision_id``, or clear its name. ``None``
    where the item has no such revision its reader may see."""
    revision = (
        await session.exec(
            select(Revision).where(
                col(Revision.id) == revision_id,
                col(Revision.item_kind) == kind,
                col(Revision.item_id) == item_id,
            )
        )
    ).one_or_none()
    if revision is None:
        return None
    revision.name = value
    session.add(revision)
    await session.flush()
    return revision


async def purge_for_entities(
    session: AsyncSession, kind: str, item_ids: Sequence[int]
) -> None:
    """Purging items takes their history: a purge still means gone."""
    if not item_ids:
        return
    await session.exec(
        delete(Revision).where(
            col(Revision.item_kind) == kind,
            ids_in(col(Revision.item_id), item_ids),
        )
    )


def _not_held(tools: ToolSet) -> ColumnElement[bool]:
    """Whether a revision's item is free of a platform hold, asked of each
    kind whose table can be held."""
    held = [
        (col(Revision.item_kind) == kind)
        & exists().where(
            table.c.id == col(Revision.item_id), table.c.held_at.is_not(None)
        )
        for kind, name in sorted(tools.kind_tables.items())
        if "held_at" in (table := tools.tables[name]).c
    ]
    return not_(or_(false(), *held))


async def expire(session: AsyncSession, expiring: Expiring) -> None:
    """Let go of what is older than the community's window, except an item
    the platform holds, whose history waits out the hold. A body's oldest
    revision kept becomes its whole state first, so it still reads."""
    from app.services.tenant import body_history

    tools = await session_tools(session)
    cutoff = expiring.now - timedelta(days=expiring.history_days)
    await body_history.keep_whole(session, cutoff)
    await session.exec(
        delete(Revision).where(
            col(Revision.occurred_at) < cutoff,
            _not_held(tools),
        )
    )


async def next_due(session: AsyncSession, expiring: Expiring) -> datetime | None:
    """When the community's oldest history that is not held passes its
    window."""
    tools = await session_tools(session)
    oldest = (
        await session.exec(
            # A held item in the trash still holds its history.
            select_including_deleted(func.min(Revision.occurred_at)).where(
                _not_held(tools)
            )
        )
    ).first()
    return None if oldest is None else oldest + timedelta(days=expiring.history_days)
