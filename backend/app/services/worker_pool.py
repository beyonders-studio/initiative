"""A small pool of worker processes (:mod:`worker_host`), each running one
handler module: JSONata evaluation (:mod:`jsonata_worker`), the document
editor (:mod:`editor_worker`) or a PDF export (:mod:`typst_worker`).

Each worker answers one request at a time. A worker still busy past a
request's deadline is stopped and replaced, which is what bounds work a
handler cannot interrupt on its own. A request may name who it is for (its
holders, such as a community and a member): each holds one worker at a time
and has one request at most waiting for another, requests waiting this way
never outnumber the workers, and a request past either is refused at once.
Nothing starts until the first request; a worker left idle exits by itself,
and :meth:`Pool.shutdown` stops the rest. A worker whose parent goes away
reads the end of its input and exits.

Calls block, and are made from a thread (``asyncio.to_thread``), so one pool
serves every event loop in the process.
"""

from __future__ import annotations

import json
import os
import select
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Hashable
from pathlib import Path
from typing import Any

__all__ = ["Pool", "PoolError"]

HOST = Path(__file__).with_name("worker_host.py")
_LENGTH = struct.Struct(">I")


class PoolError(Exception):
    """No answer: the deadline passed, or the worker stopped."""


class _Overran(Exception):
    """The deadline passed before the worker answered."""


class _Worker:
    def __init__(self, arguments: list[str]) -> None:
        # ``-I``: the standard library and installed packages only, so the
        # worker imports nothing of the application; and no environment but
        # the loader's preload, so it holds none of the application's
        # settings or secrets. The Alpine package preloads gcompat, which
        # mini-racer's musllinux wheel (a glibc build) needs to load.
        preload = os.environ.get("LD_PRELOAD")
        self.process = subprocess.Popen(
            [sys.executable, "-I", str(HOST), *arguments],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env={"LD_PRELOAD": preload} if preload else {},
        )
        assert self.process.stdin is not None and self.process.stdout is not None
        self.stdin = self.process.stdin.fileno()
        self.stdout = self.process.stdout.fileno()

    def call(self, data: bytes, deadline: float) -> bytes | None:
        """The worker's answer, or ``None`` when it has stopped. Raises
        :class:`_Overran` past ``deadline``."""
        try:
            view = memoryview(_LENGTH.pack(len(data)) + data)
            while view:
                view = view[os.write(self.stdin, view) :]
            header = self._read(_LENGTH.size, deadline)
            if header is None:
                return None
            return self._read(_LENGTH.unpack(header)[0], deadline)
        except BrokenPipeError, OSError:
            return None

    def _read(self, size: int, deadline: float) -> bytes | None:
        chunks = bytearray()
        while len(chunks) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.stdout], [], [], remaining)[0]:
                raise _Overran
            chunk = os.read(self.stdout, size - len(chunks))
            if not chunk:
                return None
            chunks += chunk
        return bytes(chunks)

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        for stream in (self.process.stdin, self.process.stdout):
            if stream is not None:
                stream.close()


class Pool:
    """Up to ``size`` workers running ``handler`` with ``arguments``, each
    answering within ``time_ms`` and a grace period, and exiting after
    ``idle_seconds`` without a request."""

    def __init__(
        self,
        *,
        handler: Path,
        arguments: list[str],
        size: int,
        time_ms: int,
        idle_seconds: int,
        grace_seconds: float = 1.0,
    ) -> None:
        self._size = max(1, size)
        self._time_ms = time_ms
        self._budget = time_ms / 1000 + grace_seconds
        self._arguments = [str(handler), str(idle_seconds), *arguments]
        self._lock = threading.Condition()
        self._idle: list[_Worker] = []
        self._live = 0
        self._closed = False
        #: The holders of the workers answering now, and of each request
        #: waiting for one.
        self._holding: set[Hashable] = set()
        self._waiting: list[frozenset[Hashable]] = []

    def _take(
        self, deadline: float, holders: frozenset[Hashable]
    ) -> tuple[_Worker, bool]:
        """A worker, once one is free and none of ``holders`` holds another,
        and whether it was waiting idle (and so may have exited). A request
        with holders that would wait while another of one of them is waiting,
        or while as many wait as there are workers, is refused at once: a
        holder keeps at most one waiting, and the callers waiting hold no more
        threads than the workers do."""
        with self._lock:
            queued = False
            try:
                while (
                    not self._idle and self._live >= self._size
                ) or not self._holding.isdisjoint(holders):
                    if holders and not queued:
                        if any(
                            not other.isdisjoint(holders) for other in self._waiting
                        ):
                            raise PoolError("one of its holders has a request waiting")
                        if len(self._waiting) >= self._size:
                            raise PoolError(
                                "as many requests wait as there are workers"
                            )
                        self._waiting.append(holders)
                        queued = True
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise PoolError("no worker came free in time")
                    self._lock.wait(remaining)
            finally:
                if queued:
                    self._waiting.remove(holders)
            self._holding |= holders
            if self._idle:
                return self._idle.pop(), True
            self._live += 1
        try:
            return _Worker(self._arguments), False
        except BaseException:
            self._release(None, holders)
            raise

    def _release(self, worker: _Worker | None, holders: frozenset[Hashable]) -> None:
        with self._lock:
            self._holding -= holders
            if worker is not None and not self._closed:
                self._idle.append(worker)
            else:
                self._live -= 1
            # Every waiter looks again: one may be waiting for a worker,
            # another for one of these holders.
            self._lock.notify_all()
        if worker is not None and self._closed:
            worker.stop()

    def ask(
        self, request: dict[str, Any], holders: frozenset[Hashable] = frozenset()
    ) -> dict[str, Any]:
        """One request's answer. Raises :class:`PoolError` when there is none.
        It waits while one of its ``holders`` holds another worker, unless one
        of them has a request waiting already or as many wait as there are
        workers."""
        data = json.dumps(request, ensure_ascii=False).encode("utf-8")
        waited = time.monotonic() + self._budget
        for _ in range(2):
            worker, was_idle = self._take(waited, holders)
            try:
                reply = worker.call(data, time.monotonic() + self._budget)
            except _Overran:
                worker.stop()
                self._release(None, holders)
                raise PoolError(f"timeout after {self._time_ms} milliseconds") from None
            except BaseException:
                worker.stop()
                self._release(None, holders)
                raise
            if reply is not None:
                answered = json.loads(reply)
                if answered.get("replace"):
                    # It ran out of memory, and exits.
                    worker.stop()
                    self._release(None, holders)
                else:
                    self._release(worker, holders)
                return answered
            worker.stop()
            self._release(None, holders)
            if not was_idle:
                break
            # It exited for being idle as it was handed this request: once more
            # on a fresh one.
        raise PoolError("the worker stopped")

    def shutdown(self) -> None:
        """Stop the waiting workers. One still answering is stopped when it
        would have been handed back."""
        with self._lock:
            self._closed = True
            idle, self._idle = self._idle, []
            self._live -= len(idle)
        for worker in idle:
            worker.stop()
