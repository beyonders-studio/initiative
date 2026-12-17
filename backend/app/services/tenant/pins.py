"""An initiative's pins: the tools it lists in its sidebar, each beneath its
own tool's row.

What is pinned is the initiative's, the same for everyone in it. Each pin is
read only by whoever can read the tool it names, so the routed session's reads
are the filter: a reader is never shown a pin, or a tool, they cannot open
(``app.db.initiative_rls``). Whoever manages the initiative pins and unpins; a
new tool is pinned as it is made where the initiative's auto-pin for its kind
is on, and a tool moved elsewhere is unpinned (``app.db.pins``). The order is
each reader's own, as they keep the tool's list (``tool_lists.reader_order``).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import (
    Boolean,
    Integer,
    Text,
    case,
    column,
    delete,
    func,
    literal_column,
    select,
    values,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tool_set import ToolRecord
from app.db import reference_targets
from app.db.initiative_rls import paths_for, write_standing
from app.db.query import ids_in
from app.db.reference_targets import Resolved
from app.db.session import routed_tools
from app.models.platform.guild import AdminSurface
from app.models.tenant.initiative import InitiativeRule
from app.models.tenant.initiative_pin import InitiativePin

#: The most pins one initiative is set to at once.
MAX_PINS = 200

#: The attribute :func:`annotate_pinned` sets on a row: when it was pinned, or
#: None.
PINNED_AT = "pinned_at"


@dataclass(frozen=True)
class Pinned:
    """A pin, with what its tool shows of itself, and whether the reader may
    change the tool."""

    pin: InitiativePin
    target: Resolved
    writable: bool = False


async def list_pins(
    session: AsyncSession, *, user_id: int | None, initiative_id: int | None = None
) -> list[Pinned]:
    """The pins the reader can read: of one initiative, or of every initiative
    they read, by initiative, kind and id. A pin whose tool is in the trash is
    left out, as the tool is."""
    statement = select(InitiativePin).order_by(
        col(InitiativePin.initiative_id),
        col(InitiativePin.entity_type),
        col(InitiativePin.entity_id),
    )
    if initiative_id is not None:
        statement = statement.where(col(InitiativePin.initiative_id) == initiative_id)
    pins = list((await session.exec(statement)).scalars().all())
    by_kind: dict[str, list[int]] = defaultdict(list)
    for pin in pins:
        by_kind[pin.entity_type].append(pin.entity_id)
    resolved: dict[tuple[str, int], Resolved] = {}
    for kind, ids in by_kind.items():
        found = await reference_targets.resolve_many(
            session, kind, ids, user_id=user_id
        )
        resolved.update({(kind, entity_id): row for entity_id, row in found.items()})
    writable = await _writable(session, resolved.values())
    return [
        Pinned(
            pin=pin,
            target=target,
            writable=(target.entity_type, target.initiative_id) in writable,
        )
        for pin in pins
        if (target := resolved.get((pin.entity_type, pin.entity_id))) is not None
    ]


async def _writable(
    session: AsyncSession, targets: Iterable[Resolved]
) -> set[tuple[str, int | None]]:
    """Each ``(kind, initiative)`` of ``targets`` whose tools the reader may
    change: what ``entity_access`` asks at write standing of a row the reader
    can read (``initiative_rls.write_standing``). Those legs read only the
    row's kind and initiative, so they are asked once a pair rather than once
    a pin; a leg that read more of the row would name a column the pair does
    not have, and fail."""
    pairs = {(target.entity_type, target.initiative_id) for target in targets}
    if not pairs:
        return set()
    tools = routed_tools(session)
    paths = paths_for(tools)
    pair = values(
        column("kind", Text), column("initiative_id", Integer), name="pair"
    ).data(list(pairs))
    legs = case(
        *(
            (
                pair.c.kind == kind,
                literal_column(
                    " AND ".join(
                        write_standing(paths[tools.kind_tables[kind]], pair.name)
                    ),
                    Boolean,
                ),
            )
            for kind in {kind for kind, _ in pairs}
        ),
        else_=False,
    )
    rows = await session.exec(select(pair.c.kind, pair.c.initiative_id).where(legs))
    return {(kind, initiative_id) for kind, initiative_id in rows.all()}


async def entity_initiative(
    session: AsyncSession, kind: str, entity_id: int
) -> int | None:
    """The initiative a tool lives in, as its row security resolves it: None
    for one in no initiative, or one the reader cannot see."""
    return await session.scalar(select(func.entity_initiative(kind, entity_id)))


def manages(context: Any, initiative_id: int | None) -> bool:
    """Whether the request may arrange ``initiative_id``'s pins: it manages
    the initiative, while its content is open."""
    if initiative_id is None or getattr(context, "content_read_only", False):
        return False
    return context.holds_surface(AdminSurface.initiatives) or (
        initiative_id in context.manager_initiatives
    )


async def annotate_pinned(
    session: AsyncSession, kind: str, rows: Sequence[Any]
) -> None:
    """Set when each of ``rows`` of ``kind`` was pinned, or None, for its
    serializer (:data:`PINNED_AT`). One query for the lot."""
    ids = [row.id for row in rows if row is not None and row.id is not None]
    pinned: dict[int, Any] = {}
    if ids:
        pinned = dict(
            (
                await session.exec(
                    select(InitiativePin.entity_id, InitiativePin.created_at).where(
                        col(InitiativePin.entity_type) == kind,
                        ids_in(col(InitiativePin.entity_id), ids),
                    )
                )
            ).all()
        )
    for row in rows:
        if row is not None:
            object.__setattr__(row, PINNED_AT, pinned.get(row.id))


async def pin(
    session: AsyncSession, *, initiative_id: int, kind: str, entity_id: int
) -> None:
    """Pin a tool of ``initiative_id``. Pinning one already pinned changes
    nothing."""
    await session.exec(
        pg_insert(InitiativePin)
        .values(initiative_id=initiative_id, entity_type=kind, entity_id=entity_id)
        .on_conflict_do_nothing(constraint="uq_initiative_pins_entity")
    )


async def unpin(session: AsyncSession, *, kind: str, entity_id: int) -> None:
    """Unpin a tool, wherever it is pinned."""
    await session.exec(
        delete(InitiativePin).where(
            col(InitiativePin.entity_type) == kind,
            col(InitiativePin.entity_id) == entity_id,
        )
    )


async def set_pins(
    session: AsyncSession, *, initiative_id: int, pins: Sequence[tuple[str, int]]
) -> None:
    """Make ``pins`` what the initiative pins: each one listed is pinned, and
    each pin the writer can read that the list leaves out is unpinned. A pin
    the writer cannot read is neither seen nor changed."""
    wanted = set(pins)
    existing = (
        await session.exec(
            select(InitiativePin).where(
                col(InitiativePin.initiative_id) == initiative_id
            )
        )
    ).scalars()
    for row in existing:
        if (row.entity_type, row.entity_id) in wanted:
            wanted.discard((row.entity_type, row.entity_id))
        else:
            await session.delete(row)
    await session.flush()
    for kind, entity_id in wanted:
        await pin(session, initiative_id=initiative_id, kind=kind, entity_id=entity_id)


async def write_auto_pins(
    session: AsyncSession,
    initiative_id: int,
    tools: Mapping[ToolRecord, bool],
) -> None:
    """Set whether ``initiative_id`` pins each tool in ``tools`` as it is made,
    leaving the others as they are."""
    if not tools:
        return
    statement = pg_insert(InitiativeRule).values(
        [
            {"initiative_id": initiative_id, "key": tool.pin_key, "enabled": enabled}
            for tool, enabled in tools.items()
        ]
    )
    await session.exec(
        statement.on_conflict_do_update(  # type: ignore[call-overload]
            constraint="uq_initiative_rules_subject",
            set_={"enabled": statement.excluded.enabled},
        )
    )


def default_auto_pins(tools: Iterable[ToolRecord]) -> dict[ToolRecord, bool]:
    """What a new initiative pins as it is made: each tool its record pins
    (``ToolSpec.pinned_by_default``)."""
    return {tool: True for tool in tools if tool.spec.pinned_by_default}


def auto_pins(initiative: object, tools: Sequence[ToolRecord]) -> dict[str, bool]:
    """Whether ``initiative`` pins each of ``tools`` as it is made, by kind:
    its row with no role, on, as ``Initiative.switched_on`` lists them."""
    on = getattr(initiative, "switched_on", None) or ()
    return {tool.kind: tool.pin_key in on for tool in tools}


async def purge_for_entities(
    session: AsyncSession, kind: str, entity_ids: Sequence[int]
) -> None:
    """Unpin tools that are gone for good."""
    if not entity_ids:
        return
    await session.exec(
        delete(InitiativePin).where(
            col(InitiativePin.entity_type) == kind,
            ids_in(col(InitiativePin.entity_id), entity_ids),
        )
    )


async def forget_kinds(session: AsyncSession, kinds: Sequence[str]) -> None:
    """Unpin every row of a tool plug-in's kinds, as its tables go."""
    if kinds:
        await session.exec(
            delete(InitiativePin).where(ids_in(col(InitiativePin.entity_type), kinds))
        )
