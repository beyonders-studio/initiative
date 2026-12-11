"""PDF exports, compiled by Typst in worker processes
(:mod:`app.services.typst_worker`, through :mod:`app.services.worker_pool`),
never in the server's own.

A render has a time limit and a memory bound, and a server process runs a
render for each export job it can run at once (``EXPORT_RENDER_SLOTS``) and
one more for exports rendered in a request. An export rendered in a request
takes its turn as its community and its member: each has one render at a time
on a server process and one more waiting, no more wait than the process runs
at once, and another is refused. A job's renders are bounded by the job path's
own limits instead. The pool starts on the first render, a worker keeps its
fonts loaded between renders, and one idle for ``_IDLE_SECONDS`` exits.
"""

from __future__ import annotations

import atexit
import tempfile
import threading
from pathlib import Path
from typing import Any

from app.core.messages import ExportMessages
from app.services.export import limits as export_limits
from app.services.worker_pool import Pool, PoolError

_HANDLER = Path(__file__).parents[1] / "typst_worker.py"
#: How long one render may take. Measured on 16 cores: the largest export the
#: row ceiling allows, 10,000 tasks one to a page, renders in 25 s; 10,000
#: table rows in 6 s; a document of 300 pictures (365 MB) in 7 s. A slower
#: server or longer tasks take several times as long.
TIME_MS = 120_000
#: The address space one render may use. Measured: those 10,000 tasks reach
#: 5.5 GB, the 300 pictures 3.5 GB.
ADDRESS_SPACE_BYTES = 8 * 1024**3
#: Threads Typst lays a document out on.
_THREADS = 2
_IDLE_SECONDS = 300

_pool: Pool | None = None
_pool_lock = threading.Lock()


def _the_pool() -> Pool:
    global _pool
    with _pool_lock:
        if _pool is None:
            # The app's lifespan stops it; a process that has none stops it
            # on its way out.
            atexit.register(shutdown)
            _pool = Pool(
                handler=_HANDLER,
                arguments=[str(_THREADS), str(ADDRESS_SPACE_BYTES)],
                size=export_limits.EXPORT_RENDER_SLOTS + 1,
                time_ms=TIME_MS,
                idle_seconds=_IDLE_SECONDS,
            )
        return _pool


def shutdown() -> None:
    """Stop the pool's workers; the next render starts a new pool."""
    global _pool
    with _pool_lock:
        pool, _pool = _pool, None
    if pool is not None:
        pool.shutdown()


def compile(input: str, *, guild_id: int, user_id: int | None, **options: Any) -> bytes:
    """The PDF ``typst.compile`` makes of ``input`` with ``options``. Blocks.
    Rendered in a request for ``user_id``, it takes its turn as that member
    and as ``guild_id``'s community; a job's render (``user_id`` None) waits
    for a worker only.

    A render stopped at its time limit or memory bound, one that found no
    worker free in time, or one that came while its community or member had
    another waiting, or while as many waited as the pool has workers, raises
    ``ExportError`` with ``EXPORT_RENDER_FAILED``.
    """
    holders = (
        frozenset()
        if user_id is None
        else frozenset({("community", guild_id), ("user", user_id)})
    )
    with tempfile.TemporaryDirectory(prefix="export-pdf-") as out:
        output = Path(out) / "export.pdf"
        try:
            reply = _the_pool().ask(
                {"input": input, "output": str(output), **options}, holders
            )
        except PoolError as exc:
            reply = {"error": str(exc), "replace": True}
        if reply.get("replace"):
            from app.services.export.engine import ExportError

            raise ExportError(
                ExportMessages.EXPORT_RENDER_FAILED,
                status_code=503,
                detail=f"PDF render stopped: {reply['error']}",
            )
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return output.read_bytes()
