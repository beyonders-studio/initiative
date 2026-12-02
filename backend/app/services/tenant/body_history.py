"""A body's history: each save keeps what it changed, and any version reads back.

A body (a document, a spreadsheet, a whiteboard, a wiki page) is a Yjs
document, which the capture trigger cannot compare, so its saves write its
revisions: a room's save in the transaction that stores the room's state
(``collaboration.CollaborationManager``), and a write outside any room once it
commits (``collaboration.record_save``). Each keeps the Yjs update between what
the body's history already holds and what the body holds now. A change no save
kept (a save that failed to record, a rewrite by the community itself) is in
the next one rather than lost.

A revision holds the body's whole state where nothing kept before it can be
read with it: the first one kept, and one where the updates since the last
whole state add up to more than the state. Reading a version
merges the revisions from the last whole state up to it, so it costs at most
about twice the body. Expiry makes the oldest one it keeps whole first
(:func:`keep_whole`).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from pycrdt import Doc, Snapshot, get_state, get_update, merge_updates
from sqlalchemy import Row, func, insert, update
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.search import SearchEntityType
from app.db.soft_delete_filter import select_including_deleted
from app.models.tenant.revision import Revision
from app.services.tenant import body_states
from app.services.tenant.collaborative_resources import resource_for

#: What a body's revision records happened to it.
EDITED = "edited"


def _of_body(kind: str, item_id: int) -> list[Any]:
    """The revisions of one item's body, and only those."""
    return [
        col(Revision.item_kind) == kind,
        col(Revision.item_id) == item_id,
        col(Revision.source) == resource_for(kind).model.__tablename__,
        col(Revision.body).is_not(None),
    ]


async def _chain(
    session: AsyncSession, kind: str, item_id: int, upto: int | None = None
) -> list[tuple[int, bytes]]:
    """The body revisions from the last whole state at or before ``upto`` (the
    newest, without it) up to ``upto``, oldest first: what merges into the
    body as it was there. Empty where no whole state comes before it."""
    where = _of_body(kind, item_id)
    if upto is not None:
        where.append(col(Revision.id) <= upto)
    start = select(func.max(Revision.id)).where(*where, col(Revision.whole))
    return [
        (revision_id, body)
        for revision_id, body in (
            await session.exec(
                select(Revision.id, Revision.body)
                .where(*where, col(Revision.id) >= start.scalar_subquery())
                .order_by(col(Revision.id))
            )
        ).all()
    ]


async def record(
    session: AsyncSession,
    guild_id: int,
    kind: str,
    item_id: int,
    state: bytes,
    *,
    editors: Iterable[int],
    install_id: int | None = None,
) -> None:
    """Keep a save of the body of ``kind`` ``item_id``, which now holds
    ``state``, made by ``editors`` (none for the community's own rewrite).

    Called with the body's row locked, so two saves of one body record in
    the order they stored. Nothing is kept for a body that is gone, or for a
    save that holds nothing its history does not."""
    spec = resource_for(kind)
    found = await spec.load(session, item_id, guild_id)
    if found is None:
        return
    chain = await _chain(session, kind, item_id)
    body, whole = state, True
    if chain:
        held = merge_updates(*(body for _, body in chain))
        if _snapshot(merge_updates(held, state)) == _snapshot(held):
            # What it holds is kept already: a later save recorded first.
            return
        change = get_update(state, get_state(held))
        if sum(len(body) for _, body in chain[1:]) + len(change) <= len(state):
            body, whole = change, False
    await session.exec(
        insert(Revision).values(
            txn_id=func.txid_current(),
            occurred_at=func.now(),
            editors=sorted(editors),
            install_id=install_id,
            item_kind=kind,
            item_id=item_id,
            source=spec.model.__tablename__,
            source_id=item_id,
            action=EDITED,
            body=body,
            whole=whole,
            # Where the change was made, as the change log stamps it.
            initiative_id=found.initiative_id,
            dac_tool=spec.tool.value,
            dac_id=found.governing.id,
        )
    )


async def _render(session: AsyncSession, kind: str, item_id: int, state: bytes) -> Any:
    spec = resource_for(kind)
    body_kind = (
        await session.exec(select(spec.body_kind()).where(spec.model.id == item_id))
    ).one_or_none()
    body = body_states.for_kind(body_kind)
    # Only editors read history, and a version shows the suggestions it held.
    return None if body is None else await body.render(state, suggestions=True)


async def body_at(
    session: AsyncSession, kind: str, item_id: int, revision_id: int
) -> dict | None:
    """The body of ``kind`` ``item_id`` as it was at ``revision_id``, or
    ``None`` where that is no body revision its reader may see, or nothing
    they may see reads it back."""
    chain = await _chain(session, kind, item_id, revision_id)
    if not chain or chain[-1][0] != revision_id:
        return None
    return await _render(
        session, kind, item_id, merge_updates(*(body for _, body in chain))
    )


async def editors_between(
    session: AsyncSession, kind: str, item_id: int, since: int, until: int | None
) -> list[int]:
    """Who saved ``kind`` ``item_id``'s body after revision ``since``, up to
    ``until`` or to now, each once, in the order they first did."""
    query = select(Revision.editors).where(
        *_of_body(kind, item_id), col(Revision.id) > since
    )
    if until is not None:
        query = query.where(col(Revision.id) <= until)
    first: dict[int, None] = {}
    for editors in (await session.exec(query.order_by(col(Revision.id)))).all():
        first.update(dict.fromkeys(editors))
    return list(first)


async def cell_history(
    session: AsyncSession, item_id: int, sheet_id: str, cell: str
) -> list[tuple[Row[Any], Any]]:
    """Each body revision of spreadsheet ``item_id`` that changed one cell,
    newest first, with what the cell held after it. Replays every revision
    its reader may see, from the oldest whole state, only when asked."""
    spec = resource_for(SearchEntityType.file.value)
    body_kind = (
        await session.exec(select(spec.body_kind()).where(spec.model.id == item_id))
    ).one_or_none()
    if body_states.for_kind(body_kind) is not body_states.SPREADSHEET:
        return []
    where = _of_body(spec.resource_type, item_id)
    first = select(func.min(Revision.id)).where(*where, col(Revision.whole))
    rows = (
        await session.exec(
            select(
                Revision.id,
                Revision.occurred_at,
                Revision.editors,
                Revision.install_id,
                Revision.body,
            )
            .where(*where, col(Revision.id) >= first.scalar_subquery())
            .order_by(col(Revision.id))
        )
    ).all()
    doc = Doc()
    held: Any = None
    changes: list[tuple[Row[Any], Any]] = []
    for row in rows:
        doc.apply_update(row.body)
        value = body_states.cell_of(doc, sheet_id, cell)
        if value != held:
            changes.append((row, value))
            held = value
    return changes[::-1]


async def keep_whole(session: AsyncSession, cutoff: datetime) -> None:
    """Make each body's oldest revision kept past ``cutoff`` its whole state,
    so it still reads once the ones before it are let go.

    Each body's row is held while its revision is chosen, as a save holds it
    while it records, and stays held until the sweep commits, having let the
    older ones go: no save records against revisions about to go."""
    expiring = (
        await session.exec(
            select(Revision.item_kind, Revision.item_id)
            .where(col(Revision.body).is_not(None), col(Revision.occurred_at) < cutoff)
            .distinct()
            .order_by(col(Revision.item_kind), col(Revision.item_id))
        )
    ).all()
    for kind, item_id in expiring:
        spec = resource_for(kind)
        await session.exec(
            select_including_deleted(spec.model.id)
            .where(spec.model.id == item_id)
            .with_for_update()
        )
        oldest = (
            await session.exec(
                select(Revision.id, Revision.whole)
                .where(*_of_body(kind, item_id), col(Revision.occurred_at) >= cutoff)
                .order_by(col(Revision.id))
                .limit(1)
            )
        ).first()
        if oldest is None or oldest[1]:
            continue
        chain = await _chain(session, kind, item_id, oldest[0])
        if chain:
            await session.exec(
                update(Revision)
                .where(col(Revision.id) == oldest[0])
                .values(body=merge_updates(*(body for _, body in chain)), whole=True)
            )


def _snapshot(update: bytes) -> bytes:
    """What a Yjs update holds, its items and its deletions, comparably."""
    doc = Doc()
    doc.apply_update(update)
    return Snapshot.from_doc(doc).encode()
