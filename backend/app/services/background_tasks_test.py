"""A background loop's heartbeat: each pass it starts, and each step it beats,
counts as it coming round, against the bound it declares. And how long it
sleeps between passes: until its next work is due, and past its interval only
while the bus can wake it."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from types import SimpleNamespace

import pytest
from prometheus_client import REGISTRY

from app.core import metrics
from app.services import background_tasks
from app.services.background_tasks import BUSY_SECONDS, Loop


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The monotonic clock the runners are read against, set by hand, and no
    runner watched but the test's own."""
    reading = [1000.0]
    monkeypatch.setattr(metrics, "time", SimpleNamespace(monotonic=lambda: reading[0]))
    monkeypatch.setattr(metrics, "_runners", {})
    return reading


def _since(runner: str) -> float | None:
    return REGISTRY.get_sample_value(
        "initiative_runner_seconds_since_pass", {"runner": runner}
    )


@asynccontextmanager
async def _running(
    loop: Loop, work: Callable[[], Awaitable[object]]
) -> AsyncGenerator[None]:
    task = asyncio.create_task(loop.run(work))
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def test_the_bound_is_the_longest_sleep_then_the_longest_step():
    assert Loop("email-outbox", interval=15).stale_after == 15 + BUSY_SECONDS
    assert Loop("timers", interval=60, settle=1, busy=300).stale_after == 361
    # Run only when woken, it may rightly sleep for ever: it has no bound.
    assert Loop("woken").stale_after is None
    assert Loop("timers-outward", interval=60).runner == "timers_outward"


async def test_a_timed_loop_is_watched_from_its_first_pass(clock: list[float]):
    passed = asyncio.Event()

    async def work() -> None:
        passed.set()

    async with _running(Loop("test-loop", interval=3600, busy=5), work):
        await asyncio.wait_for(passed.wait(), timeout=5)

    assert _since("test_loop") == 0
    assert (
        REGISTRY.get_sample_value(
            "initiative_runner_stale_after_seconds", {"runner": "test_loop"}
        )
        == 3605
    )


async def test_a_wedged_pass_keeps_growing_until_it_beats(clock: list[float]):
    loop = Loop("test-loop", interval=3600)
    stuck = asyncio.Event()

    async def work() -> None:
        stuck.set()
        await asyncio.Event().wait()

    async with _running(loop, work):
        await asyncio.wait_for(stuck.wait(), timeout=5)
        clock[0] += 900
        assert _since("test_loop") == 900

        # A long pass working through its list says so at each step.
        loop.beat()
        assert _since("test_loop") == 0


async def test_a_loop_only_woken_is_not_watched(clock: list[float]):
    async def work() -> None:
        return None

    async with _running(Loop("test-woken"), work):
        await asyncio.sleep(0)

    assert _since("test_woken") is None


# ---------------------------------------------------------------------------
# Sleeping until the work is due
# ---------------------------------------------------------------------------
#
# A pass may say when the loop next has work. These run on the real clock with
# short intervals, and wait for what they expect rather than for a set time,
# so a slow machine makes them slower rather than wrong.


@pytest.fixture
def hearing(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Whether the notify bus is up, set by hand: down until the test says."""
    up = [False]
    monkeypatch.setattr(background_tasks, "_hearing", lambda: up[0])
    return up


def _counting(answer: Callable[[], object] = lambda: None):
    """A pass that counts itself and answers ``answer()``."""
    passes: list[float] = []

    async def work() -> object:
        passes.append(asyncio.get_running_loop().time())
        return answer()

    return passes, work


async def _until(passes: list[float], count: int) -> None:
    """Wait for the loop to have made ``count`` passes."""
    async with asyncio.timeout(5):
        while len(passes) < count:
            await asyncio.sleep(0.01)


async def test_a_pass_that_knows_its_next_work_sleeps_until_then(clock, hearing):
    passes, work = _counting(lambda: datetime.now(UTC) + timedelta(seconds=0.1))

    async with _running(Loop("test-due", interval=3600), work):
        await _until(passes, 3)

    # Not an hour apart, and not sooner than each pass's answer.
    assert all(0.09 <= b - a < 5 for a, b in pairwise(passes))


async def test_work_a_pass_left_due_waits_the_interval(clock, hearing):
    """An answer whose moment has come is work still waiting after the pass,
    a retry that keeps failing, say: it is looked at again after the
    interval, not at once and again."""
    passes, work = _counting(lambda: datetime.now(UTC) - timedelta(seconds=1))

    async with _running(Loop("test-left-due", interval=0.2), work):
        await _until(passes, 2)
        await asyncio.sleep(0.1)

    assert len(passes) == 2
    assert passes[1] - passes[0] >= 0.19


async def test_idle_holds_only_while_the_bus_is_up(clock, hearing):
    """With the bus down a loop that is woken over it is not woken at all, so
    it looks every interval, as it would without the bus; with the bus up it
    sleeps until it is woken."""
    loop = Loop("test-idle", interval=0.05, idle=3600)
    passes, work = _counting()

    async with _running(loop, work):
        await _until(passes, 3)

        hearing[0] = True
        await asyncio.sleep(0.1)
        heard = len(passes)
        await asyncio.sleep(0.3)
        assert len(passes) == heard

        loop.wake()
        await _until(passes, heard + 1)


async def test_the_bus_going_down_mid_sleep_ends_the_sleep(clock, hearing):
    """The bus is asked again every interval of a long sleep, so going deaf
    costs no more than an interval."""
    hearing[0] = True
    passes, work = _counting()

    async with _running(Loop("test-deaf", interval=0.1, idle=3600), work):
        await _until(passes, 1)
        await asyncio.sleep(0.25)
        assert len(passes) == 1

        hearing[0] = False
        await _until(passes, 2)


async def test_a_known_due_time_beats_idle(clock, hearing):
    hearing[0] = True
    passes, work = _counting(lambda: datetime.now(UTC) + timedelta(seconds=0.1))

    async with _running(Loop("test-due-idle", interval=60, idle=3600), work):
        await _until(passes, 2)


def test_idle_is_a_longer_sleep_and_bounds_the_watch():
    loop = Loop("notice-outbox", interval=15, idle=300)
    assert loop.stale_after == 300 + BUSY_SECONDS
    with pytest.raises(ValueError):
        Loop("shorter", interval=15, idle=5)
    with pytest.raises(ValueError):
        Loop("woken-only", idle=300)
