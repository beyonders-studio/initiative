"""The change log reaching the rooms watching it.

The sink is the only thing that puts a frame on the ``/events/updates`` bus, so
these pin what it will and will not send: the tenancy boundary it inherits from
the room key, the envelope staying identifiers-only, and the two ways it reads
the log covering for each other, the sweep looking as often as a hint can be
missed.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Self

from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tool_set import BUILTIN_TOOLS
from app.db.request_context import SystemGuild
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityRole
from app.models.tenant.event_outbox import EventOutbox
from app.services.content_sockets import RoomKey, guild_room, initiative_room, sockets
from app.services.tenant import room_sink
from app.testing import (
    add_counter,
    create_comment,
    create_file,
    create_initiative_member,
    create_tag,
    create_task,
    install_tool_plugin,
)
from app.testing.sockets import FakeWebSocket, settle, watch_events_bus

#: A socket belonging to nobody in particular. Rooms are otherwise recomputed
#: for whoever holds the socket when a roster they are on moves, so a test that
#: means "only the rooms I was constructed with" holds a socket no roster names.
NOBODY = 0


class _Watcher:
    """A socket in one room, brought up to the log on entry."""

    def __init__(
        self, guild_id: int, *initiative_ids: int, user_id: int = NOBODY
    ) -> None:
        self._guild_id = guild_id
        self._initiative_ids = initiative_ids
        self._user_id = user_id
        self.socket = FakeWebSocket()

    async def __aenter__(self) -> Self:
        room_sink._missed_hints = False
        watch_events_bus(
            self._guild_id,
            self._initiative_ids,
            self.socket,
            user_id=self._user_id,
        )
        await room_sink.process_room_sweep()
        await settle()
        return self

    async def __aexit__(self, *exc) -> None:
        sockets.leave(self.socket)  # type: ignore[arg-type]
        room_sink._delivered.pop(self._guild_id, None)

    async def catch_up(self) -> None:
        await room_sink.process_room_sweep()
        await settle()

    @property
    def changes(self) -> list[dict]:
        return [c for frame in self.socket.sent for c in frame.get("changes", [])]

    def named(self, resource_type: str) -> list[dict]:
        return [c for c in self.changes if c["resource"]["type"] == resource_type]


async def test_a_room_hears_each_change_once_by_its_identifiers(session, acting_user):
    """A write reaches the room it belongs to, named by identifiers, an action
    and the columns it touched, once. Nothing is read for a guild nobody is
    watching; whoever just arrived fetched as they mounted, so the log before
    that is not theirs to hear; and leaving drops the mark, so the next socket
    to arrive is brought up to the log's end."""
    from sqlmodel import select

    from app.db.session import set_rls_context

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    await create_task(session, a.project)
    await create_file(session, a.initiative, a.user)

    room_sink._delivered.pop(a.guild.id, None)
    await room_sink.process_room_sweep()
    assert a.guild.id not in room_sink._delivered

    async with _Watcher(a.guild.id, a.initiative.id) as watcher:
        assert watcher.changes == []
        assert a.guild.id in room_sink._delivered

        task = await create_task(session, a.project, title="Move the session")
        await watcher.catch_up()
        tasks = watcher.named("tasks")
        assert [c["resource"] for c in tasks] == [{"type": "tasks", "id": task.id}]
        assert tasks[-1]["parents"] == [{"type": "projects", "id": a.project.id}]
        # No gap, so the frame is precise.
        assert all(not frame.get("more") for frame in watcher.socket.sent)

        comment = await create_comment(
            session, a.user, task=task, content="secret text"
        )
        await watcher.catch_up()
        comments = watcher.named("comments")
        assert comments, f"no comment change; got {watcher.changes}"
        assert comments[-1]["resource"]["id"] == comment.id
        assert comments[-1]["parents"] == [
            {"type": "tasks", "id": task.id},
            {"type": "projects", "id": a.project.id},
        ]
        for change in watcher.changes:
            assert set(change) == {
                "resource",
                "parents",
                "initiative_id",
                "action",
                "changed",
            }
            assert change["initiative_id"] == a.initiative.id
            assert set(change["resource"]) == {"type", "id"}
            assert all(set(p) == {"type", "id"} for p in change["parents"])

        # The record of what has been sent is the window, so it cannot grow.
        await set_rls_context(session, SystemGuild(a.guild.id))
        in_window = {
            row.id
            for row in await session.exec(
                select(EventOutbox).where(
                    EventOutbox.occurred_at
                    > datetime.now(UTC)
                    - timedelta(seconds=room_sink.SWEEP_WINDOW_SECONDS)
                )
            )
        }
        assert room_sink._delivered[a.guild.id] == in_window

        heard = len(watcher.changes)
        await watcher.catch_up()
        assert len(watcher.changes) == heard, "the sweep sent a change twice"

        # Outbox ids are handed out before commit, so "everything above the
        # highest id sent" would step over a transaction that became visible
        # late. The later change is delivered by its hint, which names only the
        # rows that transaction wrote, and the earlier one's hint is never
        # raised — the reconnect case: the sweep goes back for it, and does not
        # repeat the one already sent.
        seen = len(watcher.named("tasks"))
        earlier = await create_task(session, a.project)
        later = await create_task(session, a.project)
        await room_sink.deliver(
            f"guild_{a.guild.id}:{await _txn_of(session, a.guild.id, 'tasks', later.id)}"
        )
        assert [c["resource"]["id"] for c in watcher.named("tasks")[seen:]] == [
            later.id
        ]
        await watcher.catch_up()
        sent = [c["resource"]["id"] for c in watcher.named("tasks")[seen:]]
        assert earlier.id in sent, f"the earlier change was stepped over; got {sent}"
        assert sent.count(later.id) == 1, f"the announced change repeated; got {sent}"

        # Hints reach only whoever is listening. When the bus has come up again
        # since the last pass, the room is told that much rather than a list of
        # ids, and the ids are not also sent: the guild is being read again whole.
        seen = len(watcher.named("tasks"))
        await create_task(session, a.project)
        await room_sink.on_bus_connected()
        await watcher.catch_up()
        assert watcher.socket.sent[-1] == {"changes": [], "more": True}
        assert watcher.named("tasks")[seen:] == []

    await room_sink.process_room_sweep()
    assert a.guild.id not in room_sink._delivered


async def test_a_tool_plugins_rows_are_named_by_their_kinds(
    client, session, acting_user
):
    """A tool plug-in's tables, the row's and the one it sits under, are named
    by their kinds, as its routes address them."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    seat = await acting_user(guild=a.guild, guild_role=CommunityRole.superadmin)
    await install_tool_plugin(client, session, seat)

    async with _Watcher(a.guild.id, a.initiative.id) as watcher:
        tools, group, counter = await add_counter(session, a.guild.id, a.initiative.id)
        await watcher.catch_up()
        (tool,) = tools.installed
        (item,) = tool.children

        counters = watcher.named(item.value)
        assert counters, f"no counter change; got {watcher.changes}"
        assert counters[-1]["resource"] == {"type": item.value, "id": counter}
        assert counters[-1]["parents"] == [{"type": tool.kind, "id": group}]
        assert watcher.named(tool.kind)[-1]["resource"]["id"] == group


async def test_another_initiatives_room_hears_nothing_but_the_guilds_own(
    session, acting_user
):
    """The room key is (guild, initiative), and the sink routes by it. A tag
    belongs to no initiative and every member can already read it, so it goes
    to the guild's sockets, a member of no initiative's included."""
    from app.testing import create_initiative

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    elsewhere = await create_initiative(session, a.guild, a.user)

    async with _Watcher(a.guild.id, elsewhere.id) as watcher:
        await create_task(session, a.project)
        await watcher.catch_up()
        assert watcher.named("tasks") == []

    async with _Watcher(a.guild.id) as watcher:
        tag = await create_tag(session, a.guild)
        await watcher.catch_up()
        tags = watcher.named("tags")
        assert tags, f"the guild heard nothing; got {watcher.changes}"
        assert tags[-1]["resource"] == {"type": "tags", "id": tag.id}


async def test_unreadable_hints_are_dropped_and_frames_stay_small() -> None:
    """Nothing on the bus is load-bearing enough to raise over. One row written
    repeatedly is one change, naming every column any of the writes touched,
    and a bulk write says it is too large to name rather than sending every id
    it touched to every socket."""
    await room_sink.deliver("not-a-schema")
    await room_sink.deliver("guild_x:1")
    await room_sink.deliver("guild_1:not-a-txn")

    rows = [
        EventOutbox(
            id=i,
            txn_id=1,
            actor_user_id=None,
            initiative_id=1,
            resource_type="tasks",
            resource_id=4,
            action="updated",
            changed=changed,
            parents=[{"type": "projects", "id": 7}],
        )
        for i, changed in enumerate((["title"], ["status_id"], ["title"]), start=1)
    ]
    assert room_sink._frame(rows, BUILTIN_TOOLS)["changes"] == [
        {
            "resource": {"type": "tasks", "id": 4},
            "parents": [{"type": "projects", "id": 7}],
            "initiative_id": 1,
            "action": "updated",
            "changed": ["status_id", "title"],
        }
    ]

    rows = [
        EventOutbox(
            id=i,
            txn_id=1,
            actor_user_id=None,
            initiative_id=1,
            resource_type="tasks",
            resource_id=i,
            action="created",
            changed=[],
            parents=[],
        )
        for i in range(room_sink.MAX_CHANGES + 1)
    ]
    assert room_sink._frame(rows, BUILTIN_TOOLS) == {"changes": [], "more": True}


async def _txn_of(session, guild_id: int, resource_type: str, resource_id: int) -> int:
    """The transaction the log recorded one change under."""
    from sqlmodel import select

    from app.db.session import set_rls_context

    await set_rls_context(session, SystemGuild(guild_id))
    row = (
        await session.exec(
            select(EventOutbox)
            .where(EventOutbox.resource_type == resource_type)
            .where(EventOutbox.resource_id == resource_id)
            .order_by(EventOutbox.id.asc())
        )
    ).first()
    assert row is not None, f"nothing was logged for {resource_type} {resource_id}"
    return row.txn_id


async def _age_the_log(session: AsyncSession, guild_id: int) -> None:
    """Push everything already in the log out of any reasonable gap."""
    from sqlalchemy import text

    from app.db.session import set_rls_context

    await set_rls_context(session, SystemGuild(guild_id))
    await session.exec(
        text("UPDATE event_outbox SET occurred_at = occurred_at - interval '1 day'")
    )
    await session.commit()


def _seated(guild_id: int, *initiative_ids: int) -> frozenset[RoomKey]:
    """The rooms an events-bus socket is given: its guild's, and each initiative's."""
    return frozenset(
        {guild_room(guild_id), *(initiative_room(guild_id, i) for i in initiative_ids)}
    )


async def test_a_socket_that_missed_something_is_told_so(session, acting_user):
    """The one question a reconnect asks: whether its rooms were sent anything.

    Asked of the rooms rather than of what the person may open, so a change the
    room would have carried says so even where the person's sharing has gone.
    Somebody outside the initiative hears only the guild's own. A tab away for
    a moment is not told about the hour before it; past the bound the log
    cannot say, so the answer is the honest one.
    """
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    member, outside = _seated(a.guild.id, a.initiative.id), _seated(a.guild.id)
    await create_task(session, a.project)
    await _age_the_log(session, a.guild.id)

    assert await room_sink.missed_while_away(a.guild.id, member, 5) is False
    away = room_sink.CATCHUP_MAX_SECONDS + 1
    assert await room_sink.missed_while_away(a.guild.id, member, away) is True

    await create_task(session, a.project)

    assert await room_sink.missed_while_away(a.guild.id, member, 5) is True
    assert await room_sink.missed_while_away(a.guild.id, outside, 5) is False

    await create_tag(session, a.guild)

    assert await room_sink.missed_while_away(a.guild.id, outside, 5) is True


async def test_a_roster_change_reaches_the_newcomer_and_evicts_nobody(
    session, acting_user
):
    """A socket resolves its rooms once, at connect. Being added to an
    initiative is the one thing that changes what those rooms should be without
    anything about the session itself moving, so the newcomer hears it without
    reconnecting. A socket can be in a room for a reason the roster does not
    show: a guild admin reaches every initiative without being on any roster,
    and the roster moving does not close the room it did not open."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    b = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)

    # In the guild with a tab open, and in no initiative: no rooms at all.
    async with (
        _Watcher(a.guild.id, user_id=b.user.id) as newcomer,
        _Watcher(a.guild.id, a.initiative.id, user_id=admin.user.id) as watcher,
    ):
        await create_task(session, a.project)
        await newcomer.catch_up()
        assert not newcomer.named("tasks"), "heard an initiative it is not in"

        await create_initiative_member(session, a.initiative, b.user)
        await newcomer.catch_up()
        admin_heard = len(watcher.named("tasks"))

        await create_task(session, a.project)
        await newcomer.catch_up()
        assert newcomer.named("tasks"), (
            f"heard nothing after joining; {newcomer.changes}"
        )
        assert len(watcher.named("tasks")) > admin_heard, (
            "the roster moving closed a room it did not open"
        )


async def test_the_sweep_waits_only_as_long_as_a_lost_hint_can_go_unseen(
    session, acting_user, bus, monkeypatch
):
    """While the bus is up the sweep looks rarely, so the ways a hint can go
    astray that this process can see start one at once: the bus coming back
    up, and a hint whose rows could not be read. The window reaches back past
    the longest wait, so a hint lost where nothing here saw it is still found
    by the next look; while the bus is down the sweep looks every interval,
    and one that could not read a guild looks again after the interval."""
    loop = room_sink.loop
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    assert loop._longest() == room_sink.ROOM_SWEEP_SECONDS

    async def _not_heard(_payload: str) -> None:
        """The hints themselves are left out: these are the ones that went
        astray."""

    async with _Watcher(a.guild.id, a.initiative.id) as watcher:
        bus.register(
            room_sink.CHANNEL, _not_heard, on_connect=room_sink.on_bus_connected
        )
        loop._woken.clear()
        await bus.come_up()
        assert loop._woken.is_set()
        assert loop._longest() == room_sink.ROOM_SWEEP_IDLE_SECONDS
        await watcher.catch_up()
        assert watcher.socket.sent[-1] == room_sink.EVERYTHING

        # A hint whose rows could not be read: the sweep goes for them.
        lost = await create_task(session, a.project)
        txn = await _txn_of(session, a.guild.id, "tasks", lost.id)
        read = room_sink._rows_of_transaction

        async def _unreadable(*_args):
            raise RuntimeError("the database went away")

        monkeypatch.setattr(room_sink, "_rows_of_transaction", _unreadable)
        loop._woken.clear()
        await room_sink.deliver(f"guild_{a.guild.id}:{txn}")
        monkeypatch.setattr(room_sink, "_rows_of_transaction", read)
        assert loop._woken.is_set()
        assert lost.id not in [c["resource"]["id"] for c in watcher.named("tasks")]
        await watcher.catch_up()
        assert lost.id in [c["resource"]["id"] for c in watcher.named("tasks")]

        # A hint lost where nothing here saw it, as long ago as the longest
        # wait between two looks: still in the window.
        unseen = await create_task(session, a.project)
        await set_rls_context(session, SystemGuild(a.guild.id))
        await session.exec(
            text(
                "UPDATE event_outbox SET occurred_at = occurred_at - make_interval("
                "secs => :ago) WHERE resource_type = 'tasks' AND resource_id = :id"
            ).bindparams(ago=room_sink.ROOM_SWEEP_IDLE_SECONDS, id=unseen.id)
        )
        await session.commit()
        await watcher.catch_up()
        assert unseen.id in [c["resource"]["id"] for c in watcher.named("tasks")]

        # A guild the sweep could not read is read again after the interval.
        async def _no_window(*_args):
            raise RuntimeError("the database went away")

        assert await room_sink.process_room_sweep() is None
        monkeypatch.setattr(room_sink, "_rows_in_window", _no_window)
        answered = await room_sink.process_room_sweep()
        assert answered is not None and answered <= datetime.now(UTC)

    await bus.stop()
    assert loop._longest() == room_sink.ROOM_SWEEP_SECONDS


async def test_a_hint_for_a_guild_nobody_here_watches_drops_its_mark(
    session, acting_user
):
    """The sweep that drops the mark of a guild nobody watches any more may be
    minutes off, so a hint for it drops the mark too: the next socket to arrive
    is brought up to the log's end rather than told what happened while nobody
    here was looking."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    async with _Watcher(a.guild.id, a.initiative.id):
        pass
    room_sink._delivered[a.guild.id] = {0}

    task = await create_task(session, a.project)
    await room_sink.deliver(
        f"guild_{a.guild.id}:{await _txn_of(session, a.guild.id, 'tasks', task.id)}"
    )

    assert a.guild.id not in room_sink._delivered


@contextmanager
def _arrived(guild_id: int, *initiative_ids: int) -> Generator[FakeWebSocket]:
    """A socket seated in a guild nobody here watched, before any sweep has
    read it: the moment between somebody arriving and the record beginning."""
    room_sink._missed_hints = False
    room_sink._delivered.pop(guild_id, None)
    socket = FakeWebSocket()
    watch_events_bus(guild_id, initiative_ids, socket, user_id=NOBODY)
    try:
        yield socket
    finally:
        sockets.leave(socket)  # type: ignore[arg-type]
        room_sink._delivered.pop(guild_id, None)
        room_sink._failed_hints.discard(guild_id)


async def test_the_first_socket_in_a_guild_begins_its_record_at_once(
    session, acting_user
):
    """The sweep may be minutes off, and until it has read a guild nothing
    tells a missed row from one that came before whoever arrived. So the first
    socket in a guild asks for one; another tab in a guild already watched
    does not, and the sweep it asked for marks what was there as seen."""
    loop = room_sink.loop
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    await create_task(session, a.project)

    loop._woken.clear()
    with _arrived(a.guild.id, a.initiative.id) as first:
        assert loop._woken.is_set(), "the first socket in a guild asked for no sweep"

        loop._woken.clear()
        second = FakeWebSocket()
        watch_events_bus(a.guild.id, (a.initiative.id,), second, user_id=NOBODY)
        try:
            assert not loop._woken.is_set(), "a guild already watched asked again"
        finally:
            sockets.leave(second)  # type: ignore[arg-type]

        await room_sink.process_room_sweep()
        await settle()
        assert a.guild.id in room_sink._delivered
        assert first.sent == [], "told a tab what it fetched as it mounted"


async def test_a_hint_lost_before_the_record_begins_is_owned_up_to(
    session, acting_user, monkeypatch
):
    """A hint whose rows could not be read, for a guild with no record yet:
    the sweep cannot tell its rows from the ones that came before whoever
    arrived, so instead of marking them all seen it tells the room it missed
    something. A hint that succeeds in between does not mark the window seen
    either, and once the record is begun the room is not told again."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)

    with _arrived(a.guild.id, a.initiative.id) as socket:
        lost = await create_task(session, a.project)
        txn = await _txn_of(session, a.guild.id, "tasks", lost.id)
        read = room_sink._rows_of_transaction

        async def _unreadable(*_args):
            raise RuntimeError("the database went away")

        monkeypatch.setattr(room_sink, "_rows_of_transaction", _unreadable)
        await room_sink.deliver(f"guild_{a.guild.id}:{txn}")
        monkeypatch.setattr(room_sink, "_rows_of_transaction", read)
        assert a.guild.id not in room_sink._delivered
        assert a.guild.id in room_sink._failed_hints

        heard = await create_task(session, a.project)
        await room_sink.deliver(
            f"guild_{a.guild.id}:{await _txn_of(session, a.guild.id, 'tasks', heard.id)}"
        )
        await settle()
        assert a.guild.id not in room_sink._delivered, "marked a lost row as seen"
        tasks = [
            c["resource"]["id"]
            for frame in socket.sent
            for c in frame.get("changes", [])
            if c["resource"]["type"] == "tasks"
        ]
        assert tasks == [heard.id]

        await room_sink.process_room_sweep()
        await settle()
        assert socket.sent[-1] == room_sink.EVERYTHING
        assert a.guild.id in room_sink._delivered
        assert a.guild.id not in room_sink._failed_hints

        told = len(socket.sent)
        await room_sink.process_room_sweep()
        await settle()
        assert len(socket.sent) == told, "told the room again"


async def test_a_deaf_sweep_never_takes_a_guild_for_a_first_sight(
    session, acting_user, monkeypatch
):
    """The bus coming back up means hints went missing for a stretch nobody
    can measure. A guild the sweep then reads for the first time is told so
    rather than marked seen, and one the deaf sweep could not read at all is
    told so by the next, which is not deaf itself."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    await create_task(session, a.project)

    with _arrived(a.guild.id, a.initiative.id) as socket:
        room_sink._missed_hints = True
        await room_sink.process_room_sweep()
        await settle()
        assert socket.sent == [room_sink.EVERYTHING]
        assert a.guild.id in room_sink._delivered

        # The deaf pass cannot read the guild; the one after it is not deaf.
        window = room_sink._rows_in_window

        async def _no_window(*_args):
            raise RuntimeError("the database went away")

        room_sink._missed_hints = True
        monkeypatch.setattr(room_sink, "_rows_in_window", _no_window)
        await room_sink.process_room_sweep()
        monkeypatch.setattr(room_sink, "_rows_in_window", window)
        assert not room_sink._missed_hints
        await room_sink.process_room_sweep()
        await settle()
        assert socket.sent == [room_sink.EVERYTHING, room_sink.EVERYTHING]
        assert a.guild.id in room_sink._delivered
