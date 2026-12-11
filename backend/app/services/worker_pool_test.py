"""The worker pool, as JSONata evaluation uses it: started on first use,
small, gone when idle or shut down, and one worker at a time to a holder."""

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.services import jsonata_worker
from app.services.worker_pool import Pool, PoolError


def _pool(**overrides) -> Pool:
    # time ms, depth, output bytes, address space bytes
    arguments = ["1000", "500", "1024", str(256 * 1024 * 1024)]
    return Pool(
        **{
            "handler": Path(jsonata_worker.__file__),
            "arguments": arguments,
            "size": 2,
            "time_ms": 1000,
            "idle_seconds": 300,
            **overrides,
        }
    )


def _running(pool: Pool) -> list[int]:
    return [w.process.pid for w in pool._idle if w.process.poll() is None]


def _until_waiting(pool: Pool, count: int) -> None:
    for _ in range(100):
        if len(pool._waiting) == count:
            return
        time.sleep(0.01)


def test_nothing_runs_until_the_first_evaluation_and_shutdown_stops_it():
    pool = _pool()
    assert pool._live == 0

    assert pool.ask({"expression": "1 + 1"}) == {"value": 2}
    (worker,) = pool._idle
    pool.shutdown()

    assert worker.process.poll() is not None
    assert pool._live == 0


def test_an_idle_worker_exits_and_the_next_evaluation_starts_another():
    pool = _pool(idle_seconds=1)
    pool.ask({"expression": "1"})
    (first,) = pool._idle

    first.process.wait(timeout=5)
    assert pool.ask({"expression": '"again"'}) == {"value": "again"}
    assert _running(pool) and first.process.pid not in _running(pool)
    pool.shutdown()


def test_an_answer_past_the_output_bound_is_an_error():
    pool = _pool()
    started = time.monotonic()
    assert "over 1024 bytes" in pool.ask({"expression": '$pad("", 2000, "x")'})["error"]
    assert time.monotonic() - started < 2
    pool.shutdown()


def test_an_evaluation_that_runs_out_of_memory_is_an_error_and_its_worker_goes():
    pool = _pool()
    pool.ask({"expression": "1"})
    (worker,) = pool._idle

    reply = pool.ask({"expression": '$pad("", 2000000000, "x")'})

    assert reply["error"] == "the evaluation ran out of memory"
    worker.process.wait(timeout=5)
    assert pool._idle == [] and pool._live == 0
    assert pool.ask({"expression": "2"}) == {"value": 2}
    pool.shutdown()


def test_a_holder_has_one_worker_and_one_request_waiting():
    pool = _pool(time_ms=100)
    held, _ = pool._take(time.monotonic() + 1, frozenset({"a"}))

    # It waits for its own worker, however many are free.
    with pytest.raises(PoolError, match="no worker came free in time"):
        pool.ask({"expression": "1"}, frozenset({"a", "b"}))
    assert pool.ask({"expression": "2"}, frozenset({"b"})) == {"value": 2}

    # While one waits, another is refused at once; the one waiting is
    # answered as the holder's worker comes back.
    with ThreadPoolExecutor(1) as thread:
        waiting = thread.submit(pool.ask, {"expression": "3"}, frozenset({"a"}))
        _until_waiting(pool, 1)
        with pytest.raises(PoolError, match="has a request waiting"):
            pool.ask({"expression": "4"}, frozenset({"a"}))
        pool._release(held, frozenset({"a"}))
        assert waiting.result() == {"value": 3}

    # With every worker answering, as many holders wait as there are workers
    # and a further one is refused at once; a request with none waits instead.
    held = [pool._take(time.monotonic() + 1, frozenset({h}))[0] for h in "ab"]
    with ThreadPoolExecutor(2) as threads:
        waiting = [
            threads.submit(pool.ask, {"expression": n}, frozenset({h}))
            for n, h in (("5", "c"), ("6", "d"))
        ]
        _until_waiting(pool, 2)
        with pytest.raises(PoolError, match="as many requests wait"):
            pool.ask({"expression": "7"}, frozenset({"e"}))
        with pytest.raises(PoolError, match="no worker came free in time"):
            pool._take(time.monotonic() + 0.05, frozenset())
        for worker, h in zip(held, "ab", strict=True):
            pool._release(worker, frozenset({h}))
        assert [w.result()["value"] for w in waiting] == [5, 6]
    pool.shutdown()
