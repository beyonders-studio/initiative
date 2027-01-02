"""The document editor, as the server runs it.

A document's Yjs state and its editor JSON are two views of one document, and
only the editor knows how one maps to the other. So the server runs the same
editor the browser does: its server build (``frontend/src/lib/yjs/serverEditor.ts``,
built by ``pnpm build:editor-server``), in an embedded V8 in worker processes
(:mod:`app.services.editor_worker`, through :mod:`app.services.worker_pool`).

The pool starts on the first call, holds one worker per process, and a worker
idle for ``_IDLE_SECONDS`` exits, so a server where nobody edits a document
never starts the engine.
"""

from __future__ import annotations

import asyncio
import atexit
import base64
import json
import secrets
import threading
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

from app.services.worker_pool import Pool, PoolError

__all__ = [
    "EditorError",
    "apply",
    "bootstrap",
    "draw_shapes",
    "render",
    "sheet_normalize",
    "sheet_range",
    "sheet_values",
    "sheet_without_tables",
    "shutdown",
    "smart_chips",
    "table_looks",
    "task_embeds",
    "widget_tables",
    "write_dates",
]

_BACKEND = Path(__file__).resolve().parents[2]
#: Where the editor's server build is: copied beside the backend in the image,
#: built into the frontend in a checkout.
_SCRIPTS = (
    _BACKEND / "editor" / "editor.js",
    _BACKEND.parent / "frontend" / "dist-editor" / "editor.js",
)
_HANDLER = Path(__file__).with_name("editor_worker.py")
#: Measured: a 411 KB document is bootstrapped or rendered in about 0.3 s.
_TIME_MS = 10_000
_HEAP_BYTES = 512 * 1024 * 1024
_IDLE_SECONDS = 300


class EditorError(Exception):
    """The editor gave no answer: it refused the document, or did not run."""


_pool: Pool | None = None
_pool_lock = threading.Lock()


def _script() -> Path:
    for script in _SCRIPTS:
        if script.is_file():
            return script
    raise EditorError(
        "the editor's server build is missing: run `pnpm build:editor-server` "
        "in frontend/"
    )


def _the_pool() -> Pool:
    global _pool
    with _pool_lock:
        if _pool is None:
            script = _script()
            # The app's lifespan stops it; a process that has none stops it
            # on its way out.
            atexit.register(shutdown)
            _pool = Pool(
                handler=_HANDLER,
                arguments=[str(script), str(_HEAP_BYTES)],
                size=1,
                time_ms=_TIME_MS,
                idle_seconds=_IDLE_SECONDS,
            )
        return _pool


def shutdown() -> None:
    """Stop the pool's worker; the next call starts a new pool."""
    global _pool
    with _pool_lock:
        pool, _pool = _pool, None
    if pool is not None:
        pool.shutdown()


def _answer(request: dict[str, Any]) -> dict[str, Any]:
    try:
        reply = _the_pool().ask(request)
    except PoolError as exc:
        raise EditorError(str(exc)) from exc
    if "error" in reply:
        raise EditorError(reply["error"])
    return reply


async def _ask(request: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(_answer, request)


async def bootstrap(content: dict | None, *, sheet: bool = False) -> bytes:
    """A document's Yjs state, from its editor JSON, or the state of an empty
    document when it has none; with ``sheet``, a spreadsheet's, from its saved
    content. Written as a Yjs client of its own."""
    reply = await _ask(
        {
            "op": "bootstrap",
            "content": content,
            "client": secrets.randbits(32),
            "sheet": sheet,
        }
    )
    return base64.b64decode(reply["state"])


async def render(
    state: bytes, *, suggestions: bool = False, sheet: bool = False
) -> Any:
    """The editor JSON a Yjs state reads as: as it stands, every suggestion in
    it left out, or, with ``suggestions``, as the live editor holds it. With
    ``sheet``, what :func:`sheet_normalize` answers for the spreadsheet, or
    ``None`` where the state holds no workbook."""
    reply = await _ask(
        {
            "op": "render",
            "state": base64.b64encode(state).decode("ascii"),
            "suggestions": suggestions,
            "sheet": sheet,
        }
    )
    return json.loads(reply["normalized"]) if sheet else reply["content"]


async def from_markdown(text: str, *, plain: bool = False) -> dict:
    """The editor JSON ``text`` reads as: as Markdown, through the editor's
    own Markdown reading, or, ``plain``, as paragraphs."""
    reply = await _ask({"op": "markdown", "text": text, "plain": plain})
    return reply["content"]


async def apply(
    state: bytes,
    content: dict,
    *,
    replaces_suggestions: bool = False,
    sheet: bool = False,
) -> bytes:
    """The Yjs update that makes ``state`` read as ``content``, rewriting only
    what changed. Written as a Yjs client of its own. A block ``content``
    leaves alone keeps the suggestions in it, unless it
    ``replaces_suggestions``, as a version put back from history does. With
    ``sheet``, a spreadsheet's state and saved content."""
    reply = await _ask(
        {
            "op": "apply",
            "state": base64.b64encode(state).decode("ascii"),
            "content": content,
            "client": secrets.randbits(32),
            "replaces": replaces_suggestions,
            "sheet": sheet,
        }
    )
    return base64.b64decode(reply["update"])


async def sheet_range(content: dict, range_: str | None) -> dict:
    """``range_`` of a spreadsheet's stored content, read as the grid reads it:
    ``{"columns", "rows", "sheets"}``, or ``{"refused", "sheets"}`` naming what
    the range got wrong (``lib/spreadsheet/range.ts``)."""
    return await _ask({"op": "sheet", "content": content, "range": range_})


def sheet_normalize(content: Any) -> dict[str, Any]:
    """A spreadsheet's content as it is saved: ``{"content"}``, the workbook with
    what is malformed in it dropped or repaired, or ``{"refused"}``, the
    :class:`~app.core.messages.FileMessages` code for content that is no
    workbook (``lib/spreadsheet/content.ts``). Only the shape and the place of
    its widgets are checked: each sheet has up to 1,000, and two sheets may have
    one of the same id. Blocks, as :func:`sheet_values` does."""
    request = {"op": "sheet_normalize", "content": json.dumps(content)}
    return json.loads(_answer(request)["normalized"])


def sheet_values(content: dict, *, only: int | None = None) -> list[dict[str, Any]]:
    """What each formula cell of a spreadsheet's stored content shows, as the
    grid shows it: per sheet, in the content's order, ``cells``, ``{"value"}`` or
    ``{"error"}`` by ``"r:c"`` key, with the value the workbook's own app last
    computed where the grid does not know a function; and ``hidden``, the rows
    its tables' filters hide. ``only`` is the index of the one sheet whose cells
    are wanted. Blocks: for a caller already off the event loop, as a renderer
    is."""
    return _answer({"op": "sheet_values", "content": content, "only": only})["sheets"]


def sheet_without_tables(content: dict, tables: list[str]) -> list[dict[str, str]]:
    """The formulas of a spreadsheet's stored content that name one of
    ``tables``, each with the cells the name stands for: per sheet, by ``"r:c"``
    key. Blocks, as :func:`sheet_values` does."""
    return _answer(
        {"op": "sheet_without_tables", "content": content, "tables": tables}
    )["sheets"]


def draw_shapes(shapes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Document shapes drawn as the page draws them, for an export: for each
    ``{"shape", "width", "height", "fill"}`` (the fill as hex or ``None``),
    ``{"shape", "open", "ink", "paths", "text"}``: the preset drawn, a
    rectangle for a name the editor does not know (``serverEditor.ts``).
    Blocks: for a caller already off the event loop, as a renderer is."""
    return _answer({"op": "draw_shapes", "shapes": shapes})["shapes"]


def table_looks(
    parts: dict[str, Any], shape: dict[str, Any], cells: list[tuple[int, ...]]
) -> list[dict[str, Any]]:
    """What a table's style, by its ``parts``, draws on ``cells``, each
    ``(row, column, rows, columns, stripe)``, its stripe its row's place among
    those shown under the header: a ``CellStyle`` each, shared by the cells
    that look alike, or nothing on any where the editor gave no answer. Blocks,
    as :func:`draw_shapes` does."""
    if not cells:
        return []
    table = {"parts": parts, "shape": shape, "cells": cells}
    try:
        drawn = _answer({"op": "table_looks", "table": table})
    except EditorError:
        return [{}] * len(cells)
    return [drawn["looks"][index] for index in drawn["cells"]]


def write_dates(dates: list[dict[str, str]], now: str) -> list[str]:
    """Date fields as the page writes them, for an export: each
    ``{"format", "lang"}`` at ``now``, the ISO time on its reader's clock.
    Blocks, as :func:`draw_shapes` does."""
    return _answer({"op": "write_dates", "dates": dates, "now": now})["dates"]


#: How many days on from today a due window reaches, and the day after it ends.
_DUE_DAYS = 32


async def task_embeds(
    embeds: list[dict[str, Any]], *, now: datetime
) -> list[dict[str, Any] | None]:
    """What document embeds of tasks ask the task list for, as the page reads
    them: for each ``{"query", "display"}`` as its node keeps them,
    ``{"mode", "columns", "initiative_id", "project_id", "params"}``, or
    ``None`` for one that names no tasks. Due windows count from ``now``, on
    its zone's days."""
    days = [
        datetime.combine(now.date() + timedelta(days=day), time.min, now.tzinfo)
        .astimezone(UTC)
        .isoformat()
        for day in range(_DUE_DAYS)
    ]
    reply = await _ask({"op": "task_embeds", "embeds": embeds, "days": days})
    return reply["embeds"]


async def smart_chips(
    chips: list[dict[str, Any]], *, locale: str, zone: str, none: str
) -> list[str]:
    """What the page writes on each smart chip, from its state as the API
    answers it: a date in ``locale`` on ``zone``'s clock, and ``none`` where
    there is nothing to say."""
    reply = await _ask(
        {
            "op": "smart_chips",
            "chips": chips,
            "locale": locale,
            "zone": zone,
            "none": none,
        }
    )
    return reply["chips"]


async def widget_tables(
    tables: list[dict[str, Any]], *, locale: str, zone: str
) -> list[dict[str, Any] | None]:
    """Table widgets drawn as the page draws them, for an export: for each
    ``{"columns", "rows", "truncated", "options"}``, a statement's answer and
    the widget's options, ``{"columns": [{"label", "end"}], "rows": [[text]]}``,
    with ``"capped"``, the count of rows read, when more matched;
    ``{"empty"}``, the line the widget shows when it has nothing to; or
    ``None`` for one it could not draw. Read in ``locale``, its moments in
    ``zone``."""
    reply = await _ask(
        {"op": "widget_tables", "tables": tables, "locale": locale, "zone": zone}
    )
    return reply["tables"]
