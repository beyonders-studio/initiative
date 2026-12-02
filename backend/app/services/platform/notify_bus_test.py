"""The cross-worker half, and what happens when it is not there.

Two properties carry the design: a worker never delivers its own echo twice,
and a bus that cannot be reached costs cross-process delivery and nothing else.
"""

import asyncio
import json

import pytest

from app.core.config import settings
from app.services.platform import notify_bus, user_stream
from app.testing.sockets import settle
from conftest import TEST_DATABASE_URL


class _Worker:
    """This worker's bus on the suite's database, wired for the user stream as
    the app wires it, and every notice that reached the stream's channel.

    It stays down until ``come_up``, so every frame sent before then is
    refused, as it is while a deployment's bus is away.
    """

    def __init__(self) -> None:
        self.bus = notify_bus.NotifyBus()
        self.heard: list[dict] = []
        self._up = asyncio.Event()
        self.bus.register(
            user_stream.CHANNEL,
            user_stream.deliver_remote,
            on_connect=user_stream.on_bus_connected,
        )
        # Connect hooks run in the order they were registered, so this one
        # runs once the stream's own has.
        self.bus.register(user_stream.CHANNEL, self._hear, on_connect=self._came_up)

    async def _hear(self, payload: str) -> None:
        self.heard.append(json.loads(payload))

    async def _came_up(self) -> None:
        self._up.set()

    async def come_up(self) -> None:
        """Connect, and return once what the stream sends on connecting has
        been heard."""
        await self.bus.start()
        await asyncio.wait_for(self._up.wait(), timeout=10)
        await settle()


@pytest.fixture
async def worker(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL_LISTEN", TEST_DATABASE_URL)
    worker = _Worker()
    monkeypatch.setattr(notify_bus, "bus", worker.bus)
    yield worker
    await worker.bus.stop()


def _wire_frame(origin: str, user_id: int, action: str = "membership") -> str:
    return json.dumps(
        {
            "origin": origin,
            "user_ids": [user_id],
            "frame": user_stream.build_frame("account", action),
        }
    )


async def test_an_unreadable_frame_is_dropped_not_raised(account_socket) -> None:
    """Anything on the channel that is not ours must not take the reader down."""
    tab = account_socket(7)

    await user_stream.deliver_remote("not json at all")
    await user_stream.deliver_remote(json.dumps({"origin": "x"}))
    await settle()

    assert tab.sent == []


@pytest.mark.parametrize(
    ("listen", "database"),
    [
        # asyncpg is handed a plain postgresql:// URL, not SQLAlchemy's spelling.
        ("postgresql+asyncpg://a:b@localhost:5432/x", "postgresql+asyncpg://c:d@db/y"),
        # Unset is the ordinary case: an app talking to Postgres directly.
        (None, "postgresql+asyncpg://a:b@localhost:5432/x"),
    ],
)
def test_the_listen_address_is_a_libpq_dsn(monkeypatch, listen, database) -> None:
    monkeypatch.setattr(settings, "DATABASE_URL_LISTEN", listen)
    monkeypatch.setattr(settings, "DATABASE_URL", database)
    assert notify_bus._dsn() == "postgresql://a:b@localhost:5432/x"


async def test_notify_refuses_when_there_is_no_connection() -> None:
    """The caller treats this as 'no cross-process delivery', never a failure."""
    bus = notify_bus.NotifyBus()
    assert not bus.running
    with pytest.raises(RuntimeError):
        await bus.notify(user_stream.CHANNEL, "{}")


# ---------------------------------------------------------------------------
# Coming back up
# ---------------------------------------------------------------------------
#
# Delivery is at-most-once, so a bus that was down is a gap in both directions:
# what this process tried to send was refused, and what it would have heard went
# past with nobody listening. Coming up is the only notice of either.


async def test_subscribers_are_told_when_the_bus_comes_up() -> None:
    bus = notify_bus.NotifyBus()
    calls: list[str] = []

    async def _woke() -> None:
        calls.append("up")

    bus.register("a-channel", lambda _payload: _noop(), on_connect=_woke)
    await bus._announce_connected()

    assert calls == ["up"]


async def test_one_subscriber_failing_does_not_silence_the_rest() -> None:
    """A subscriber's own catch-up is its business; the bus is up either way."""
    bus = notify_bus.NotifyBus()
    calls: list[str] = []

    async def _raises() -> None:
        raise RuntimeError("catch-up failed")

    async def _works() -> None:
        calls.append("up")

    bus.register("first", lambda _payload: _noop(), on_connect=_raises)
    bus.register("second", lambda _payload: _noop(), on_connect=_works)
    await bus._announce_connected()

    assert calls == ["up"]


async def _noop() -> None:
    return None


async def test_a_refused_frame_is_sent_when_the_bus_returns(
    worker, monkeypatch
) -> None:
    """The far side is waiting on a signal that was dropped, not delayed."""
    user_stream._pending_remote.clear()
    monkeypatch.setattr(user_stream, "_dropped_remote", False)

    await user_stream.publish([7], user_stream.build_frame("notification", "created"))
    assert len(user_stream._pending_remote) == 1

    await worker.come_up()

    assert [notice["user_ids"] for notice in worker.heard] == [[7]]
    assert user_stream._pending_remote == {}


async def test_repeat_frames_for_one_reader_collapse(worker) -> None:
    """They carry no content, so "your inbox changed" twice is once."""
    user_stream._pending_remote.clear()

    for _ in range(5):
        await user_stream.publish(
            [7], user_stream.build_frame("notification", "created")
        )

    assert len(user_stream._pending_remote) == 1
    user_stream._pending_remote.clear()


async def test_this_process_own_sockets_are_told_to_re_read(
    account_socket, monkeypatch
) -> None:
    """It heard nothing while it was away and cannot know what, so it says so."""
    user_stream._pending_remote.clear()
    tab = account_socket(7)

    await user_stream.on_bus_connected()
    await settle()

    assert [frame["resource"] for frame in tab.sent] == [user_stream.RESOURCE_RESYNC]
    assert tab.sent[0]["ids"] == {}


async def test_more_refused_than_can_be_held_tells_everybody(
    worker, monkeypatch
) -> None:
    """Past the bound the frames were never kept, so whose they were cannot be
    said — and a reader on another worker has no timer behind it any more."""
    user_stream._pending_remote.clear()
    monkeypatch.setattr(user_stream, "_dropped_remote", False)
    monkeypatch.setattr(user_stream, "MAX_PENDING_REMOTE", 2)

    for reader in range(5):
        await user_stream.publish(
            [reader], user_stream.build_frame("notification", "created")
        )

    await worker.come_up()

    addressed_to_everyone = [
        message for message in worker.heard if message["user_ids"] is None
    ]
    assert len(addressed_to_everyone) == 1
    assert addressed_to_everyone[0]["frame"]["resource"] == user_stream.RESOURCE_RESYNC
    user_stream._pending_remote.clear()


async def test_a_frame_for_everybody_reaches_every_socket_here(
    account_socket,
) -> None:
    first, second = account_socket(7), account_socket(8)

    await user_stream.deliver_remote(
        json.dumps(
            {
                "origin": "another-worker",
                "user_ids": None,
                "frame": user_stream.build_frame(
                    user_stream.RESOURCE_RESYNC, "changed"
                ),
            }
        )
    )
    await settle()

    assert len(first.sent) == 1
    assert len(second.sent) == 1


async def test_the_mark_stands_until_the_broad_frame_goes(worker, monkeypatch) -> None:
    """A bus that fails again while this is recovering must not consume it.

    The refused frames survive that by re-queueing; the mark that says frames
    were dropped has nowhere to be re-queued, so it is cleared on success only.
    """
    user_stream._pending_remote.clear()
    monkeypatch.setattr(user_stream, "_dropped_remote", True)

    # The recovery runs with the bus gone again: its broad frame is refused.
    await user_stream.on_bus_connected()

    assert user_stream._dropped_remote is True

    await worker.come_up()

    assert [message["user_ids"] for message in worker.heard] == [None]
    assert user_stream._dropped_remote is False
