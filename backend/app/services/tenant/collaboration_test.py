"""Unit tests for the collaboration room registry.

The rooms themselves are exercised through the WebSocket endpoint; what is
covered here is how they are *addressed*. Ids are per-guild-schema sequences,
so the id alone does not name a body — the key has to carry the guild — and two
kinds number independently, so it has to carry the kind too.
"""

import asyncio
from types import SimpleNamespace

import pytest

from app.core.search import SearchEntityType
from app.services.content_sockets import RoomMember
from app.services.tenant import collaboration as collaboration_module
from app.services.tenant.collaboration import (
    CollaborationManager,
    CollaborationRoom,
    room_roster,
    user_has_connection,
)

#: The kind most of these use. Which kind a room is for does not change how it
#: is addressed, so one stands for all of them except where two are the point.
DOC = SearchEntityType.file.value
PAGE = SearchEntityType.wiki_page.value


class FakeResult:
    def __init__(self, value):
        self._value = value

    def one_or_none(self):
        return self._value


class SlowSession:
    """A session whose read takes as long as the test says it does.

    Standing in for the database lets a test say what the registry does *while*
    a room is being read in, which is the whole point of doing that read outside
    the registry's lock.
    """

    def __init__(self, file=None, delay: float = 0.05):
        self.file = file
        self.delay = delay
        self.reads = 0

    async def exec(self, _statement):
        self.reads += 1
        await asyncio.sleep(self.delay)
        return FakeResult(self.file)


def loaded_room(
    guild_id: int, resource_id: int, resource_type: str = DOC
) -> CollaborationRoom:
    """A room as it stands once its one read of the database is done."""
    room = CollaborationRoom(guild_id, resource_type, resource_id)
    room._loaded = True
    return room


async def test_a_room_is_addressed_by_guild_and_kind_and_read_once() -> None:
    """File 5 in another guild and wiki page 5 in the same one are other
    rooms: retiring one leaves them alone. Two callers on the same new room
    make one read between them, and a later arrival does not read again."""
    manager = CollaborationManager()
    manager._rooms[(1, DOC, 5)] = loaded_room(1, 5)
    manager._rooms[(2, DOC, 5)] = loaded_room(2, 5)
    manager._rooms[(1, PAGE, 5)] = loaded_room(1, 5, PAGE)

    # All are empty of collaborators, so all are removable — only the one
    # named should go.
    await manager.remove_room(1, DOC, 5)
    assert set(manager._rooms) == {(2, DOC, 5), (1, PAGE, 5)}
    assert manager.live_room(1, DOC, 5) is None

    assert await manager.invalidate_room_if_empty(2, DOC, 5) is True
    assert set(manager._rooms) == {(1, PAGE, 5)}

    session = SlowSession(delay=0.05)
    first, second = await asyncio.gather(
        manager.get_or_create_room(1, DOC, 5, session),
        manager.get_or_create_room(1, DOC, 5, session),
    )
    assert first is second
    assert session.reads == 1
    await manager.get_or_create_room(1, DOC, 5, session)
    assert session.reads == 1


async def test_a_room_being_read_in_stalls_nothing_and_is_not_idle() -> None:
    """The registry lock is not held across the read, so a slow file in one
    guild does not hold up a room in another. An unread room is empty because
    nobody has arrived, not because they left, so it is not collected."""
    manager = CollaborationManager()
    slow = SlowSession(delay=0.2)
    quick = SlowSession(delay=0.0)

    opening = asyncio.create_task(manager.get_or_create_room(1, DOC, 5, slow))
    await asyncio.sleep(0.01)  # let it get as far as the read

    # While that one is still reading, another room opens and returns.
    await asyncio.wait_for(manager.get_or_create_room(2, DOC, 9, quick), timeout=0.1)

    await manager.remove_room(1, DOC, 5)
    assert await manager.invalidate_room_if_empty(1, DOC, 5) is False
    assert manager._rooms.get((1, DOC, 5)) is not None

    room = await opening
    assert room is manager._rooms.get((1, DOC, 5))
    assert set(manager._rooms) == {(1, DOC, 5), (2, DOC, 9)}

    # Once it has been read in, an empty room is collectable as before.
    assert await manager.invalidate_room_if_empty(1, DOC, 5) is True
    assert manager._rooms.get((1, DOC, 5)) is None


# ── the connection register is the only register ─────────────────────────────


class FakeRegister:
    """Stands in for the socket register, holding connections per room."""

    def __init__(self) -> None:
        self.rooms: dict[tuple, list[RoomMember]] = {}

    def add(self, guild_id, file_id, member) -> None:
        self.rooms.setdefault((guild_id, "file", file_id), []).append(member)

    def room_size(self, room) -> int:
        return len(self.rooms.get(room, []))

    def room_members(self, room):
        return list(self.rooms.get(room, []))


def member(user_id: int, *, name: str = "Ada", can_write: bool = True) -> RoomMember:
    return RoomMember(
        user=SimpleNamespace(id=user_id),
        meta={"name": name, "can_write": can_write, "avatar_url": None},
    )


@pytest.fixture
def authority(monkeypatch):
    fake = FakeRegister()
    monkeypatch.setattr(collaboration_module, "sockets", fake)
    return fake


async def test_the_roster_is_of_people_and_delivery_of_connections(
    authority,
) -> None:
    """Two tabs of one account are one collaborator, who can write if any tab
    can, and is still here while one of their tabs remains."""
    authority.add(1, 5, member(7, can_write=False))
    authority.add(1, 5, member(7, can_write=True))
    authority.add(1, 5, member(9, name="Grace"))

    roster = {entry["user_id"]: entry for entry in room_roster(1, DOC, 5)}

    assert sorted(roster) == [7, 9]
    assert roster[7]["can_write"] is True
    assert user_has_connection(1, DOC, 5, 7) is True
    assert user_has_connection(1, DOC, 5, 11) is False


async def test_a_room_is_kept_while_anybody_holds_it_or_it_owes_a_save(
    authority,
) -> None:
    """A room is retired on its connections, one per socket, so one tab
    closing leaves a room another tab is still holding. A connection is handed
    its room before it reaches the register, and the room is held across that
    gap. Nothing is dropped while it still owes the database something. The
    sweep and external invalidation hold the same line as retirement."""
    manager = CollaborationManager()
    occupied, joining, unsaved = loaded_room(1, 5), loaded_room(1, 6), loaded_room(1, 7)
    manager._rooms[(1, DOC, 5)] = occupied
    manager._rooms[(1, DOC, 6)] = joining
    authority.add(1, 5, member(7))
    joining.hold()

    await manager.persist_dirty_rooms()
    assert set(manager._rooms) == {(1, DOC, 5), (1, DOC, 6)}

    manager._rooms[(1, DOC, 7)] = unsaved
    unsaved.apply_update(_an_update())
    for room in (occupied, joining, unsaved):
        key = (1, DOC, room.resource_id)
        await manager.remove_room(*key)
        assert manager._rooms.get(key) is room, key
        assert await manager.invalidate_room_if_empty(*key) is False, key
        assert manager._rooms.get(key) is room, key
    assert unsaved.detached is False

    joining.release()
    await manager.remove_room(1, DOC, 6)
    assert manager._rooms.get((1, DOC, 6)) is None


# ── persistence ──────────────────────────────────────────────────────────────


class FakeExecResult:
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount

    def one_or_none(self) -> None:
        # Nothing stored since the room read it.
        return None


class RecordingSession:
    def __init__(self, rowcount: int = 1) -> None:
        self.rowcount = rowcount
        self.statements: list = []
        self.commits = 0
        self.rollbacks = 0

    async def exec(self, statement):
        self.statements.append(statement)
        return FakeExecResult(self.rowcount)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


async def test_a_room_is_clean_only_on_what_was_written(monkeypatch) -> None:
    """A save that matched no row is not a save. The revision saved is the one
    that was serialized, so an edit during a write survives it, and an edit
    landing while a sweep reads the row is the room's own, and is written. A
    sweep and a disconnect reaching one room take its write lock in turn. A
    save keeps the writers of what it holds: whoever writes while it is being
    stored is the next save's, and so are its own if it keeps no history."""
    manager = CollaborationManager()
    unmatched = loaded_room(1, 5)
    manager._rooms[(1, DOC, 5)] = unmatched
    unmatched.apply_update(_an_update())
    await manager._write_room(unmatched, RecordingSession(rowcount=0))
    assert unmatched.is_dirty is True

    in_flight = loaded_room(1, 6)
    revision, _state = in_flight.snapshot()
    in_flight.apply_update(_an_update())  # lands while the write is in flight
    in_flight.mark_persisted(revision)
    assert in_flight.is_dirty is True

    swept = loaded_room(1, 7)
    manager._rooms[(1, DOC, 7)] = swept

    class EditedMeanwhile(RecordingSession):
        async def exec(self, statement):
            if not self.statements:
                swept.apply_update(_an_update())
            return await super().exec(statement)

    reading = EditedMeanwhile()
    await manager._write_room(swept, reading)
    assert len(reading.statements) == 2  # the read, then the write
    assert swept.is_dirty is False

    contended = loaded_room(1, 8)
    manager._rooms[(1, DOC, 8)] = contended
    contended.apply_update(_an_update())
    concurrent: list[int] = []
    active = {"n": 0}

    class SlowWriteSession:
        async def exec(self, _statement):
            active["n"] += 1
            concurrent.append(active["n"])
            await asyncio.sleep(0.02)
            active["n"] -= 1
            return FakeExecResult(1)

        async def commit(self) -> None:
            return None

        async def rollback(self) -> None:
            return None

    await asyncio.gather(
        manager._write_room(contended, SlowWriteSession()),
        manager._write_room(contended, SlowWriteSession()),
    )
    assert max(concurrent) == 1
    assert contended.is_dirty is False

    storing = CollaborationManager()
    room = loaded_room(1, 5)
    room.apply_update(_an_update(), user_id=1)
    outcome = {"kept": True, "writer": 2}

    async def store(*_args, **_kwargs) -> bool:
        room.apply_update(_an_update(), user_id=outcome["writer"])
        return bool(outcome["kept"])

    monkeypatch.setattr(storing, "_store", store)
    await storing._write_room(room, RecordingSession())
    assert room.editors == {2}

    outcome.update(kept=False, writer=3)
    await storing._write_room(room, RecordingSession())
    assert room.editors == {2, 3}


async def test_the_sweep_and_leaving_save_then_retire(monkeypatch) -> None:
    """Idle files cost nothing to keep open: an unchanged room is not
    rewritten. Leaving saves, then retires an empty room; a save that fails on
    leaving keeps the room for the sweep."""
    manager = CollaborationManager()
    clean = loaded_room(1, 5)
    dirty = loaded_room(1, 6)
    dirty.apply_update(_an_update())
    manager._rooms[(1, DOC, 5)] = clean
    manager._rooms[(1, DOC, 6)] = dirty
    written: list[int] = []

    async def fake_save(room):
        written.append(room.resource_id)
        room.mark_persisted(room._revision)

    monkeypatch.setattr(manager, "save", fake_save)

    assert await manager.persist_dirty_rooms() == 1
    assert written == [6]
    # Nobody is in either, and both are saved: the sweep retires them.
    assert manager._rooms == {}

    leaving = loaded_room(1, 5)
    manager._rooms[(1, DOC, 5)] = leaving
    leaving.apply_update(_an_update())
    await manager.leave(1, DOC, 5)
    assert written == [6, 5]
    assert manager._rooms == {}

    failing = CollaborationManager()
    kept = loaded_room(1, 5)
    failing._rooms[(1, DOC, 5)] = kept
    kept.apply_update(_an_update())

    async def failing_save(_room):
        raise RuntimeError("database away")

    monkeypatch.setattr(failing, "save", failing_save)
    await failing.leave(1, DOC, 5)
    assert failing._rooms.get((1, DOC, 5)) is kept


def _an_update() -> bytes:
    """A real Yjs update, so the room's document genuinely moves."""
    from pycrdt import Doc, Map

    doc = Doc()
    doc["cells"] = Map()
    doc["cells"]["A1"] = "value"
    return bytes(doc.get_update())
