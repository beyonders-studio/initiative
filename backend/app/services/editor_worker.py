"""The document editor in a worker process, for :mod:`worker_host`.

The host loads this module by path and calls :func:`start` with ``<editor
script> <heap bytes>``: the server build of the editor
(``frontend/src/lib/yjs/serverEditor.ts``, built by ``pnpm
build:editor-server``), run in an embedded V8 held to that much heap. This
imports the standard library and ``mini-racer`` and nothing of Initiative.

A request is one of:

- ``{"op": "bootstrap", "content": <editor JSON or null>, "client": <Yjs
  client id>}``, answered ``{"state": <base64>}``;
- ``{"op": "render", "state": <base64>}``, answered ``{"content": <editor
  JSON>}``;
- ``{"op": "apply", "state": <base64>, "content": <editor JSON>, "client":
  <Yjs client id>}``, answered ``{"update": <base64>}``, the update that makes
  the state read as the content;
- ``{"op": "markdown", "text": <text>, "plain": <bool>}``, answered
  ``{"content": <editor JSON>}``: the text read as Markdown, as the editor's
  own Markdown view reads it, or, ``plain``, as paragraphs;
- ``{"op": "sheet_normalize", "content": <JSON text>}``, answered
  ``{"normalized": <JSON text>}``: a spreadsheet's content as it is saved, its
  widgets still to be checked and counted, as ``{"content"}``, or
  ``{"refused"}``, the error for content that is no workbook. Both are text, so
  that a large workbook is read and written once;
- ``{"op": "sheet", "content": <spreadsheet content>, "range": <A1 range or
  null>}``, answered ``{"columns", "rows", "sheets"}``: the range as a
  dashboard statement reads it, or ``{"refused", "sheets"}`` naming what the
  range got wrong;
- ``{"op": "sheet_values", "content": <spreadsheet content>, "only": <sheet
  index or null>}``, answered ``{"sheets": [...]}``: per sheet, ``cells``,
  what each formula cell shows, ``{"value"}`` or ``{"error"}`` by ``"r:c"`` key,
  and ``hidden``, the rows its filters hide;
- ``{"op": "sheet_without_tables", "content": <spreadsheet content>, "tables":
  [<name>, ...]}``, answered ``{"sheets": [...]}``: per sheet, the formulas that
  name one of ``tables``, by ``"r:c"`` key, with the cells it stands for;
- ``{"op": "draw_shapes", "shapes": [...]}``, answered ``{"shapes": [...]}``:
  each document shape drawn as the page draws it;
- ``{"op": "table_looks", "table": {"parts", "shape", "cells"}}``, answered
  ``{"looks": [...], "cells": [...]}``: what a table's style draws on each of
  ``cells``, as an index into the different looks;
- ``{"op": "write_dates", "dates": [...], "now": <a wall clock's ISO time>}``,
  answered ``{"dates": [...]}``: each date field as the page writes it.
- ``{"op": "widget_tables", "tables": [...], "locale": <language tag>,
  "zone": <IANA zone>}``, answered ``{"tables": [...]}``: each table widget's
  answer drawn as the page draws it, its cells as text.
- ``{"op": "task_embeds", "embeds": [...], "days": [...]}``, answered
  ``{"embeds": [...]}``: what each task embed asks the task list for.
- ``{"op": "smart_chips", "chips": [...], "locale": <language tag>, "zone":
  <IANA zone>, "none": <text>}``, answered ``{"chips": [...]}``: the words the
  page writes on each smart chip.

``bootstrap``, ``render`` and ``apply`` with ``"sheet": true`` do the same for
a spreadsheet: its Yjs state and its saved content. ``render`` answers as
``sheet_normalize`` does, its text ``null`` for a state holding no workbook.

A request the editor refuses is answered ``{"error"}``; one that runs out of
heap also carries ``"replace": true``, and the worker exits. So does one that
stops the formula engine, which can't go on from there.

The formula engine is ``formulas.wasm`` beside the script, started for the first
spreadsheet whose formulas are read.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from py_mini_racer import (
    JSEvalException,
    JSFunction,
    JSOOMException,
    MiniRacer,
)

_FORMULA_OPS = ("sheet", "sheet_values", "sheet_without_tables")


def answer(engine: MiniRacer, request: dict[str, Any]) -> dict[str, Any]:
    """What one request answers: a state, a document, or an error."""
    try:
        if request.get("sheet") and request["op"] in ("bootstrap", "apply"):
            written = engine.call(
                "serverEditor.sheetWrite",
                base64.b64decode(request["state"]).hex()
                if "state" in request
                else None,
                json.dumps(request["content"]),
                request["client"],
            )
            key = "update" if "state" in request else "state"
            return {key: base64.b64encode(bytes.fromhex(written)).decode("ascii")}
        if request.get("sheet") and request["op"] == "render":
            rendered = engine.call(
                "serverEditor.sheetRender", base64.b64decode(request["state"]).hex()
            )
            return {"normalized": rendered}
        if request["op"] == "bootstrap":
            content = request.get("content")
            state = engine.call(
                "serverEditor.bootstrap",
                None if content is None else json.dumps(content),
                request["client"],
            )
            return {"state": base64.b64encode(bytes.fromhex(state)).decode("ascii")}
        if request["op"] == "apply":
            update = engine.call(
                "serverEditor.apply",
                base64.b64decode(request["state"]).hex(),
                json.dumps(request["content"]),
                request["client"],
                bool(request.get("replaces")),
            )
            return {"update": base64.b64encode(bytes.fromhex(update)).decode("ascii")}
        if request["op"] == "render":
            state = base64.b64decode(request["state"]).hex()
            rendered = engine.call(
                "serverEditor.render", state, bool(request.get("suggestions"))
            )
            return {"content": json.loads(rendered)}
        if request["op"] == "markdown":
            return {
                "content": json.loads(
                    engine.call(
                        "serverEditor.fromMarkdown",
                        request["text"],
                        bool(request["plain"]),
                    )
                )
            }
        if request["op"] == "sheet_normalize":
            # Called as a function: ``engine.call`` writes its arguments into a
            # script to run, which takes seconds for a large workbook.
            normalize = cast(JSFunction, engine.eval("serverEditor.sheetNormalize"))
            return {"normalized": cast(str, normalize(request["content"]))}
        if request["op"] == "sheet":
            return json.loads(
                engine.call(
                    "serverEditor.sheetRange",
                    json.dumps(request["content"]),
                    request["range"],
                )
            )
        if request["op"] == "sheet_values":
            return {
                "sheets": json.loads(
                    engine.call(
                        "serverEditor.sheetValues",
                        json.dumps(request["content"]),
                        request.get("only"),
                    )
                )
            }
        if request["op"] == "sheet_without_tables":
            return {
                "sheets": json.loads(
                    engine.call(
                        "serverEditor.sheetWithoutTables",
                        json.dumps(request["content"]),
                        json.dumps(request["tables"]),
                    )
                )
            }
        if request["op"] == "draw_shapes":
            return {
                "shapes": json.loads(
                    engine.call(
                        "serverEditor.drawShapes", json.dumps(request["shapes"])
                    )
                )
            }
        if request["op"] == "table_looks":
            return json.loads(
                engine.call("serverEditor.tableLooks", json.dumps(request["table"]))
            )
        if request["op"] == "write_dates":
            return {
                "dates": json.loads(
                    engine.call(
                        "serverEditor.writeDates",
                        json.dumps({key: request[key] for key in ("dates", "now")}),
                    )
                )
            }
        if request["op"] == "widget_tables":
            return {
                "tables": json.loads(
                    engine.call(
                        "serverEditor.widgetTables",
                        json.dumps(
                            {key: request[key] for key in ("tables", "locale", "zone")}
                        ),
                    )
                )
            }
        if request["op"] == "task_embeds":
            return {
                "embeds": json.loads(
                    engine.call(
                        "serverEditor.taskEmbeds",
                        json.dumps({key: request[key] for key in ("embeds", "days")}),
                    )
                )
            }
        if request["op"] == "smart_chips":
            return {
                "chips": json.loads(
                    engine.call(
                        "serverEditor.smartChips",
                        json.dumps(
                            {
                                key: request[key]
                                for key in ("chips", "locale", "zone", "none")
                            }
                        ),
                    )
                )
            }
        return {"error": f"no such operation: {request['op']}"}
    except JSOOMException:
        return {"error": "the editor ran out of memory", "replace": True}
    except JSEvalException as error:
        refused: dict[str, Any] = {"error": str(error).splitlines()[0]}
        if request["op"] in _FORMULA_OPS:
            refused["replace"] = True
        return refused


def start(arguments: list[str]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Load the editor into a fresh engine, and answer requests with it."""
    script, heap_bytes = arguments
    engine = MiniRacer()
    engine.set_hard_memory_limit(int(heap_bytes))
    engine.eval(Path(script).read_text(encoding="utf-8"))
    formulas: Path | None = Path(script).with_name("formulas.wasm")

    def reply(request: dict[str, Any]) -> dict[str, Any]:
        nonlocal formulas
        if formulas is not None and request["op"] in _FORMULA_OPS:
            wasm = base64.b64encode(formulas.read_bytes()).decode("ascii")
            engine.call("serverEditor.startFormulas", wasm)
            formulas = None
        return answer(engine, request)

    return reply
