"""The change log, fanned out to the sockets watching it.

Every write to guild content already lands in ``event_outbox``, stamped by the
capture trigger with the initiative it belongs to and the resources around it.
This reads that log and pokes the initiative rooms — which is the same signal
the endpoints used to raise by hand, from a source that cannot forget.

Three things follow from taking it off the log rather than off the call sites:

* **A write signals once, wherever it happened.** An endpoint, a background
  job, a cascade, a migration: if it changed a content row it is in the log,
  so it reaches the room. Nothing has to remember to announce itself, and a
  new tool is live the day its table is captured.
* **Fan-out is not this process's own.** The hint arrives over
  ``LISTEN``/``NOTIFY``, so every worker holding a socket for that guild reads
  the same committed rows. A signal raised on one worker no longer stops there.
* **The envelope is the log's.** ``resource``, ``parents``, ``action`` — ids
  and names, never a value, exactly as a webhook subscriber receives them,
  a tool plug-in's tables named by their kinds as its routes address them. The
  client refetches through the RLS-gated REST path, which stays the only
  authorization decision point.

Two paths in, on purpose. The **hint** is what makes it prompt: the capture
raises ``pg_notify`` at commit, naming the schema and the transaction, and this
reads exactly that transaction's rows. The **sweep** is what makes it durable:
notifications reach only whoever is listening at the time, so a worker whose
bus connection was rebuilding missed whatever went past. Both are at-least-once
and neither needs to be exact — a signal delivered twice costs one refetch.

The sweep runs as often as the hints can be missed. While the bus is down
nothing is heard, and it reads the log every :data:`ROOM_SWEEP_SECONDS`. While
the bus is up every hint arrives, and the two ways one can still go astray each
start a sweep at once: the bus coming back up, and a hint whose rows could not
be read. Otherwise the sweep looks every :data:`ROOM_SWEEP_IDLE_SECONDS`, for a
hint lost on a connection the bus has not yet seen drop, which is why the
window it reads is that long.

The sweep reads **a window of the log by time**, not everything above the
highest id it has sent. Outbox ids are handed out at insert and published at
commit, so a transaction that began earlier can become visible after a later
one has already gone out; a mark that only moved forward by id would step over
it, and where that transaction's hint was one a reconnect missed, nothing would
ever go back for it. Reading by time and skipping what has already been sent
has no such hole. What reading a window cannot reach is a transaction that
takes longer than the window to commit — its rows are stamped when it began —
and that one is delivered by its hint.

So the hint is load-bearing for exactly one case, and the case where hints go
missing is knowable: they reach only whoever is listening, and the bus says so
when it comes up. A sweep that hears that knows it was deaf for a while and
cannot know for how long, so it says the one honest thing — that more happened
than it can name — and the room reads the guild again. Rare, coarse, and the
only part of this that is.

Both are scoped to the guilds this process actually holds a socket for, so a
deployment with nobody connected reads nothing. What a guild's sockets have
been sent is remembered per guild, and the record is begun as the first socket
for a guild arrives: the register asks for a sweep, which marks what is already
in the window as seen, since whoever just connected fetched as they mounted.
Until that sweep has run there is nothing to tell a missed row from one that
came before them, so a hint that goes astray in that moment, or the bus coming
back up, leaves the room told that more happened than this process can name —
never marked as having seen it.

A socket that has just come back asks the log one more question, of the rooms
it was just seated in: whether anything happened in them in the gap it was gone
for. Neither path above covers that — a hint reaches whoever is
listening at the time, and the sweep sends to rooms, not to arrivals.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tool_set import ToolSet
from app.core.webhook_events import resource_name
from app.db import cohorts
from app.db.event_capture import OUTBOX_CHANNEL
from app.db.plugin_tools import tool_set
from app.db.query import ids_in
from app.db.request_context import SystemGuild
from app.db.schema_provisioning import schema_stamp, stamp_tools
from app.db.session import set_rls_context
from app.models.tenant.event_outbox import EventOutbox
from app.models.tenant.initiative import InitiativeMember
from app.services.background_tasks import Loop
from app.services.content_sockets import RoomKey, guild_room, initiative_room, sockets

logger = logging.getLogger(__name__)

#: The channel the capture raises. One declaration, in the module that renders
#: the trigger raising it.
CHANNEL = OUTBOX_CHANNEL

#: How often the log is read for guilds a hint might have missed, while the
#: bus is down and no hint reaches this process.
ROOM_SWEEP_SECONDS = 15

#: How often it is read while the bus is up, when hints arrive and the ways one
#: can go astray that this process can see each start a sweep of their own.
ROOM_SWEEP_IDLE_SECONDS = 300

#: How long a transaction may take to commit and still be found by a sweep.
#: Its rows are stamped when it began, so a sweep reads back this much further
#: than the one before it.
COMMIT_SLACK_SECONDS = 45

#: How much of the log a sweep reads: back to the sweep before at the longest
#: the sweeps are apart, and the slack beyond. Every row inside it is either
#: already sent or about to be, so this also bounds what has to be remembered:
#: the ids in the window, per guild this process holds a socket for.
SWEEP_WINDOW_SECONDS = ROOM_SWEEP_IDLE_SECONDS + COMMIT_SLACK_SECONDS

#: What a frame says when it cannot name what changed: a bulk write past the
#: cap below, or a gap in the hints. The room reads the guild again.
EVERYTHING = {"changes": [], "more": True}

#: Changes one frame will carry. A bulk write — an import, a purge — can put
#: thousands of rows in one transaction, and naming every one of them would
#: send a large frame to every socket in the room to say what its last few
#: entries already say. Past this the frame says so instead, and the client
#: refetches the guild rather than a list of ids.
MAX_CHANGES = 500

#: How far past its gap a returning socket asks about. A row is stamped when
#: the transaction inserted it and becomes readable when that transaction
#: commits, so a change can surface inside the gap having been stamped just
#: before it.
CATCHUP_SLACK_SECONDS = 10

#: The longest gap answered by reading the log. Past it the answer is yes
#: without asking: a tab that has been without a socket for an hour is behind
#: whatever the log still holds.
CATCHUP_MAX_SECONDS = 3600

_SCHEMA_PREFIX = "guild_"

#: What an initiative's roster reports as. A membership row has no id of its
#: own — its primary key is (initiative, user) — so the capture reports it as
#: the initiative it is a facet of, which is where the rule below reads it.
_INITIATIVES = "initiatives"
_MEMBERS_FACET = "members"

#: Set when the bus comes up, cleared by the sweep that acts on it. True means
#: hints went missing for some unknown stretch before it.
_missed_hints = False


#: Guilds a hint went astray for here: its rows could not be read, so they were
#: not sent. Where the guild already has a record the sweep finds those rows in
#: the window, unsent, and sends them; where it has none yet, nothing in the
#: window can be told apart from what came before whoever arrived, so the room
#: is told it missed something instead. Cleared, guild by guild, once a sweep
#: has read the guild and written its record.
_failed_hints: set[int] = set()


async def on_bus_connected() -> None:
    """The bus is up, so it was down: the rooms are told now rather than at the
    next sweep. Registered in the app's lifespan."""
    global _missed_hints
    _missed_hints = True
    loop.wake()


#: guild_id -> the outbox ids this process has already sent for it, pruned to
#: the sweep window. In memory and per process: it says what THIS process's
#: sockets have been told, which is not a fact about the guild and not one
#: worth keeping across a restart. A guild absent here has never been read,
#: which is not the same as having been read and found empty.
_delivered: dict[int, set[int]] = {}


def schema_guild_id(schema: str) -> int | None:
    """The guild a schema name addresses, or None if it addresses none."""
    if not schema.startswith(_SCHEMA_PREFIX):
        return None
    tail = schema[len(_SCHEMA_PREFIX) :]
    return int(tail) if tail.isdigit() else None


def _change(row: EventOutbox, changed: set[str], tools: ToolSet) -> dict[str, Any]:
    """One log row as the client reads it: what moved, what it sits in, the
    initiative it belongs to (``None`` for the guild's own), and which of its
    columns an update touched — names, never values. The columns are what
    tells a client whether a rename can have moved anything it counts."""
    return {
        "resource": {
            "type": resource_name(row.resource_type, tools),
            "id": row.resource_id,
        },
        "parents": [
            {**parent, "type": resource_name(parent["type"], tools)}
            for parent in row.parents
        ],
        "initiative_id": row.initiative_id,
        "action": row.action,
        "changed": sorted(changed),
    }


def _frame(rows: list[EventOutbox], tools: ToolSet) -> dict[str, Any]:
    """One room's share of a batch.

    Repeats collapse: a row written three times in one transaction is one thing
    to refetch, and the client would do the same work three times over. Their
    changed columns are pooled, so the one change says everything the three
    did.
    """
    seen: dict[tuple[str, int, str], tuple[EventOutbox, set[str]]] = {}
    for row in rows:
        _first, changed = seen.setdefault(
            (row.resource_type, row.resource_id, row.action), (row, set())
        )
        changed.update(row.changed)
    if len(seen) > MAX_CHANGES:
        return dict(EVERYTHING)
    return {"changes": [_change(row, changed, tools) for row, changed in seen.values()]}


async def _open_new_rooms(
    session: AsyncSession, guild_id: int, rows: list[EventOutbox]
) -> None:
    """Re-seat anybody newly in an initiative, without a reconnect.

    A tab that was already open when its person joined an initiative is in no
    room for it, and nothing about that person's own session changed to prompt
    a reconnect — but the roster moving is in the log like everything else, and
    every worker reads the log. Their sockets are re-checked, which recomputes
    their rooms from the same rule that seated them. Here only: every process
    holding a socket in the guild reads the same rows and re-checks its own.
    """
    moved = {
        row.resource_id
        for row in rows
        if row.resource_type == _INITIATIVES and _MEMBERS_FACET in row.changed
    }
    if not moved:
        return
    watching = sockets.users_in_guild(guild_id)
    if not watching:
        return
    members = set(
        await session.exec(
            select(InitiativeMember.user_id).where(
                ids_in(InitiativeMember.initiative_id, moved)
            )
        )
    )
    await sockets.refresh_users(guild_id, watching & members, announce=False)


async def _fan_out(
    session: AsyncSession, guild_id: int, rows: list[EventOutbox]
) -> None:
    """Send each initiative its own changes, and the guild's to everyone.

    A row with no initiative belongs to none — a tag, an installed plug-in — and is
    something every member of the guild can already read, so it goes to every
    socket rather than to a room.
    """
    if not rows:
        return
    # The set this process keeps for the schema's stamp, built where it has none.
    stamp = await session.scalar(select(schema_stamp(guild_id)))
    tools = await tool_set(session, stamp_tools(stamp))
    by_room: dict[int | None, list[EventOutbox]] = {}
    for row in rows:
        by_room.setdefault(row.initiative_id, []).append(row)
    for initiative_id, batch in by_room.items():
        message = _frame(batch, tools)
        if initiative_id is None:
            sockets.emit_json(guild_room(guild_id), message)
        else:
            sockets.emit_json(initiative_room(guild_id, initiative_id), message)
    # Added to a record already begun, never the start of one: a record is
    # begun by reading the window, and a hint's rows say nothing of the rest
    # of it — least of all one that went astray before them.
    sent = _delivered.get(guild_id)
    if sent is not None:
        sent.update(_ids(rows))


def _ids(rows: list[EventOutbox]) -> set[int]:
    return {row.id for row in rows if row.id is not None}


async def _rows_in_window(session: AsyncSession) -> list[EventOutbox]:
    cutoff = datetime.now(UTC) - timedelta(seconds=SWEEP_WINDOW_SECONDS)
    return list(
        await session.exec(
            select(EventOutbox)
            .where(EventOutbox.occurred_at > cutoff)
            .order_by(EventOutbox.id.asc())
        )
    )


async def _rows_of_transaction(session: AsyncSession, txn_id: int) -> list[EventOutbox]:
    return list(
        await session.exec(
            select(EventOutbox)
            .where(EventOutbox.txn_id == txn_id)
            .order_by(EventOutbox.id.asc())
        )
    )


async def missed_while_away(
    guild_id: int, rooms: frozenset[RoomKey], away_seconds: float
) -> bool:
    """Whether the rooms a socket has just been seated in were sent anything
    during its gap.

    Asked by a socket that has just come back, of the log as the fan-out reads
    it: the guild's own rows, and those of the initiatives among its rooms. So a
    change the socket's person can no longer open, such as the one that ended
    their sharing, still says it is behind. The answer is one bit because that
    is all the question has: a reconnect carries no record of which rows went
    past, and the frame it turns into says as much.
    """
    if away_seconds > CATCHUP_MAX_SECONDS:
        return True
    cutoff = datetime.now(UTC) - timedelta(seconds=away_seconds + CATCHUP_SLACK_SECONDS)
    initiatives = [key[2] for key in rooms if key == initiative_room(guild_id, key[2])]
    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, SystemGuild(guild_id))
        rows = await session.exec(
            select(EventOutbox.id)
            .where(
                EventOutbox.occurred_at > cutoff,
                or_(
                    col(EventOutbox.initiative_id).is_(None),
                    ids_in(col(EventOutbox.initiative_id), initiatives),
                ),
            )
            .limit(1)
        )
        return rows.first() is not None


async def deliver(payload: str) -> None:
    """One committed transaction, off the hint the capture raised for it.

    The hint arrives at COMMIT and names the transaction, so there is no
    watermark to reason about here: these are exactly the rows that just became
    visible, whatever ids they were given while in flight.
    """
    schema, _, txn = payload.partition(":")
    guild_id = schema_guild_id(schema)
    if guild_id is None or not txn.isdigit():
        logger.warning("room sink: unreadable hint on %s", CHANNEL)
        return
    if guild_id not in set(sockets.guild_ids()):
        # Nobody here is watching it, so the next socket to arrive is brought
        # up to the log's end rather than told about this.
        _delivered.pop(guild_id, None)
        return
    try:
        async with cohorts.system_session(guild_id) as session:
            await set_rls_context(session, SystemGuild(guild_id))
            rows = await _rows_of_transaction(session, int(txn))
            if guild_id not in _delivered and guild_id not in _failed_hints:
                # First read of this guild here. Everything else already in the
                # window belongs to before whoever just connected, who fetched
                # as they mounted — so that is marked seen rather than sent,
                # and this transaction, which is news, is not. Unless a hint
                # for it has already gone astray: then the window holds a row
                # nobody was sent, and marking it seen would lose it for good.
                # That one is left to the sweep, which says so.
                _delivered[guild_id] = _ids(await _rows_in_window(session)) - _ids(rows)
            await _open_new_rooms(session, guild_id, rows)
            await _fan_out(session, guild_id, rows)
    except Exception:
        logger.exception("room sink: fan-out failed for guild %s", guild_id)
        # Its rows are in the window, unsent: the sweep finds them, or, where
        # it failed before the guild had a record, says that it cannot.
        _failed_hints.add(guild_id)
        loop.wake()


async def process_room_sweep() -> datetime | None:
    """Read the log for every guild this process is holding sockets for.

    The backstop to the hints, which reach only whoever is listening when they
    are raised — and, by reading a window rather than everything above a mark,
    the answer to a transaction becoming visible after a later one has already
    gone out.

    Answers now when a guild could not be read, so the loop reads again after
    its interval rather than after its idle wait.
    """
    global _missed_hints
    deaf, _missed_hints = _missed_hints, False

    failed = False
    watched = sockets.guild_ids()
    for guild_id in set(_delivered) - set(watched):
        # Nobody here is watching it any more. Dropping the mark means the next
        # socket to arrive is brought up to the log's current end rather than
        # told everything that happened while nobody was looking.
        _delivered.pop(guild_id, None)
    # Nor is a hint that went astray for a guild nobody here watches owed to
    # anyone: whoever arrives next fetches as they mount.
    _failed_hints.intersection_update(watched)
    for guild_id in watched:
        async with cohorts.system_session(guild_id) as session:
            try:
                await set_rls_context(session, SystemGuild(guild_id))
                rows = await _rows_in_window(session)
                await _open_new_rooms(session, guild_id, rows)
                sent = _delivered.get(guild_id)
                if sent is None and not (deaf or guild_id in _failed_hints):
                    # First sight of this guild. Mark what is there and send
                    # nothing: whoever just connected fetched as they mounted.
                    _delivered[guild_id] = _ids(rows)
                    continue
                if deaf or sent is None:
                    # Whatever the hints carried while the bus was rebuilding
                    # reached nobody, and a transaction that began before this
                    # window cannot be found by reading it. A guild read for
                    # the first time after a hint for it went astray is no
                    # better off: with no record, the row that was missed
                    # cannot be told from one that came before whoever is
                    # watching. Either way what was missed is not knowable,
                    # so the room is told that much.
                    sockets.emit_json(guild_room(guild_id), EVERYTHING)
                else:
                    await _fan_out(
                        session, guild_id, [r for r in rows if r.id not in sent]
                    )
                # Everything in the window has now been sent, and anything that
                # has fallen out of it will not be read again — so this is both
                # the record and the pruning of it. A hint that goes astray
                # from here on leaves its rows outside the record, where the
                # next sweep finds them, so none is owed any more.
                _delivered[guild_id] = _ids(rows)
                _failed_hints.discard(guild_id)
            except Exception:
                logger.exception("room sink: sweep failed for guild %s", guild_id)
                failed = True
                if deaf:
                    # What the deaf pass owed this guild is still owed, and the
                    # next pass will not be deaf: without its record, and
                    # counted as a hint gone astray, it is told the same.
                    _delivered.pop(guild_id, None)
                    _failed_hints.add(guild_id)
    return datetime.now(UTC) if failed else None


#: The sweep's loop: every :data:`ROOM_SWEEP_SECONDS` while the bus is down,
#: every :data:`ROOM_SWEEP_IDLE_SECONDS` while it is up, and at once when a hint
#: went astray in a way this process can see. Woken passes settle a moment, so
#: a run of failed hints is served by one.
loop = Loop(
    "room-sweep",
    interval=ROOM_SWEEP_SECONDS,
    idle=ROOM_SWEEP_IDLE_SECONDS,
    settle=1.0,
)


def _first_socket_in(_guild_id: int) -> None:
    """Somebody has arrived in a guild nobody here was watching: begin its
    record now rather than at the next look, which may be minutes off. The
    sweep settles a moment first, so a page opening several guilds at once is
    served by one pass."""
    loop.wake()


# Registered as the module loads rather than in the app's lifespan: anything
# that imports the sink to deliver hints has the record begun on arrival, and
# nothing has to remember to wire it.
sockets.on_first_in_guild(_first_socket_in)
