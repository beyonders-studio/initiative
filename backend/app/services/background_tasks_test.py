"""A background loop's heartbeat: each pass it starts, and each step it beats,
counts as it coming round, against the bound it declares."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from types import SimpleNamespace

import pytest
from prometheus_client import REGISTRY

from app.core import metrics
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
