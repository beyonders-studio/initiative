"""Validation and normalization for spreadsheet-type files.

A spreadsheet file is a *workbook*: an ordered list of sheets, each a
sparse cell map keyed by ``"row:col"`` strings plus a ``dimensions`` hint
and optional formatting structures. The full live state is maintained on
the frontend as a set of Y.Maps synced over the existing collaboration
provider; the JSON shape this module validates is the snapshot persisted
to ``File.content`` whenever the room empties (or the user creates
the file via a non-collab POST/PATCH).

Shape
-----
``{schema_version: 3, kind, sheets: [...]}``, where each sheet carries its
``id``, a user-facing ``name``, ``dimensions``, ``cells``, the ``columns`` /
``rows`` / ``cellStyles`` formatting maps, a ``frozen`` pane hint, and, when
it has any, its ``merges`` (``{"r:c": {rows, cols}}`` from each block's
top-left cell), its ``widgets`` (``{id: {cell: "r:c", rows, cols, widget}}``,
a dashboard widget over the cells from ``cell``), its ``tables``
(``{id: {cell: "r:c", rows, cols, name, style}}``, each part of the style that is
on, and ``filterButtons`` with the ``filters`` set on them by column), its
``filterPanels`` (``{id: {cell, rows, cols, table, column}}``, a box of buttons
for a column of one of its tables), its ``dataBars`` (``{id: {cell, rows, cols,
color}}``) and the ``cached`` values another app last computed for its formula cells. Any other version is refused, as is a payload with no
``sheets`` and something else at its top level, which would otherwise be
dropped.

Beside the sheets, ``tableStyles`` are the table styles made in the workbook, by
name, each ``{part: look}`` as ``app.core.table_styles`` draws one.

Sheet names are load-bearing, not decoration: a formula addresses another
sheet by name (``=Sheet2!A1``). They are therefore sanitized (the
characters Excel forbids are the formula grammar's delimiters), capped at
Excel's 31 characters, and forced unique case-insensitively, compared by the
key the browser uses (``sheetNameKey``: trimmed, then lower-cased) — mirroring
``frontend/src/lib/spreadsheet/sheets.ts``. So are tables' names, which a
formula says as ``Sales[Amount]``: every table gets one, and no two in the
workbook are the same (``table-refs.ts``, ``tables.ts``).

Strictness asymmetry (deliberate)
---------------------------------
A non-scalar value in ``cells`` is a data-integrity bug and is rejected
(422). A malformed *formatting* entry (bad hex, unknown ``align``,
unknown style key) is dropped silently so a presentational glitch never
blocks the user's actual data save. A container-type violation
(``"columns": []``) is still rejected. A bad sheet *name* is repaired
rather than rejected — the cells are what matter, and a name the client
sends is already the sanitized one in the normal case.

Out of scope here: formulas, which are stored as opaque ``=``-prefixed
strings and evaluated client-side.
"""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Any

from app.core.cell_styles import CELL_STYLE_NAMES
from app.core.messages import FileMessages
from app.core.table_styles import (
    PART_SIDES,
    TABLE_PARTS,
    TABLE_STYLES_BY_NAME,
    TABLE_SWITCHES,
)
from app.schemas.color import stored_color
from app.schemas.tenant.brand import is_font_name
from app.services.tenant.dashboard_definition import (
    MAX_WIDGETS,
    DashboardDefinitionError,
    normalize_placed_widget,
)
from app.services.tenant.files import FileContentError

SCHEMA_VERSION = 3
"""Current snapshot shape. Bump on breaking changes."""


MAX_ROWS = 100_000
MAX_COLS = 1_000

MAX_SHEETS = 64
"""Sheets per workbook. Not an Excel limit — a bound on how large a single
``file.content`` blob can get, since the whole workbook is PATCHed as
one payload."""

MAX_SHEET_NAME = 31
"""Excel's sheet-name limit; honoring it means an xlsx export never has to
silently rename a sheet."""

DEFAULT_SHEET_ID = "s1"
"""Id of a workbook's first sheet when it names none. Fixed (not random)
so two editors seeding the same empty file write the same sheet."""

MIN_COL_WIDTH = 24
MAX_COL_WIDTH = 2_000
MIN_ROW_HEIGHT = 16
MAX_ROW_HEIGHT = 1_000
MAX_DECIMALS = 10
MAX_FROZEN = 8
MIN_FONT_SIZE = 6
MAX_FONT_SIZE = 96
MAX_MERGES = 10_000
MAX_TABLES = 1_000
MAX_TABLE_STYLES = 200
MAX_TABLE_NAME = 255
MAX_FILTER_PANELS = 100
MAX_DATA_BARS = 1_000
#: The most rows or columns one stripe of a table style takes, as in Excel.
MAX_STRIPE = 9

_CELL_KEY_RE = re.compile(r"^(\d+):(\d+)$")
_INDEX_KEY_RE = re.compile(r"^\d+$")
_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")
_SCALAR_TYPES = (str, int, float, bool, type(None))

_ALIGN_VALUES = frozenset({"left", "center", "right"})
_VALIGN_VALUES = frozenset({"top", "middle", "bottom"})
_NEGATIVE_STYLES = frozenset({"red", "parens", "redParens"})
_DATE_PATTERNS = frozenset({"iso", "us", "eu"})
_FORMAT_TYPES = frozenset({"currency", "percent", "date", "fixed", "plain"})
# "none" is a side with its line taken off: a document's table has a grid to
# take it off.
_BORDER_STYLES = frozenset(
    {"thin", "medium", "thick", "dashed", "dotted", "double", "none"}
)
_BORDER_EDGES = ("top", "right", "bottom", "left")


def normalize_spreadsheet_content(payload: Any) -> dict[str, Any]:
    """Coerce an inbound payload into the canonical v3 workbook shape.

    Accepts ``None`` / non-dict payloads as the empty spreadsheet (the
    same forgiving behavior whiteboard uses for fresh docs). Otherwise
    walks the payload, rejects anything that violates the cell / container
    invariants, drops malformed formatting entries, and returns a sanitized
    dict.
    """
    if not isinstance(payload, dict):
        return _empty_snapshot()

    schema_version = payload.get("schema_version", SCHEMA_VERSION)
    # ``isinstance(True, int)`` is ``True`` in Python — exclude bools so
    # ``"schema_version": true`` doesn't silently pass the version guard.
    if (
        not isinstance(schema_version, int)
        or isinstance(schema_version, bool)
        or schema_version != SCHEMA_VERSION
    ):
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)

    sheets_in = payload.get("sheets")
    # A workbook is its sheets: cells or formatting at the top would be lost.
    if sheets_in is None and payload.keys() - {"schema_version", "kind"}:
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
    if not isinstance(sheets_in, list | None):
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
    # No sheets, or an empty list, still has to produce a usable file — an
    # editor with no sheet has nothing to render.
    entries: list[Any] = (sheets_in or [])[:MAX_SHEETS] or [{}]

    table_styles = _normalize_table_styles(payload.get("tableStyles", {}))
    sheets_out: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    used_names: set[str] = set()
    widget_ids: set[str] = set()
    for index, entry in enumerate(entries):
        sheets_out.append(
            _normalize_sheet(
                entry, index, used_ids, used_names, widget_ids, table_styles
            )
        )

    name_tables(sheets_out)

    # A workbook with every sheet hidden has nothing to render and cannot be
    # written as xlsx, so the first one is shown regardless of what the
    # payload asked for. The client applies the same rule on read.
    if sheets_out and all(sheet.get("hidden") for sheet in sheets_out):
        sheets_out[0].pop("hidden", None)

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "spreadsheet",
        **({"tableStyles": table_styles} if table_styles else {}),
        "sheets": sheets_out,
    }


def _normalize_sheet(
    payload: Any,
    index: int,
    used_ids: set[str],
    used_names: set[str],
    widget_ids: set[str],
    table_styles: dict[str, Any],
) -> dict[str, Any]:
    """Normalize one ``sheets[i]`` entry."""
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)

    # Use ``.get(...)`` directly (no ``or {}`` shortcut) so falsy non-dict
    # values like ``[]``, ``""``, or ``False`` reach the isinstance guard
    # below instead of being silently coerced to an empty cell map.
    cells_in = payload.get("cells", {})
    if not isinstance(cells_in, dict):
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)

    cells_out: dict[str, Any] = {}
    max_row = -1
    max_col = -1
    for key, value in cells_in.items():
        if not isinstance(key, str):
            raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
        match = _CELL_KEY_RE.match(key)
        if match is None:
            raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
        row = int(match.group(1))
        col = int(match.group(2))
        if row >= MAX_ROWS or col >= MAX_COLS:
            raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
        if not isinstance(value, _SCALAR_TYPES):
            raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
        # ``True``/``False`` are instances of ``int`` in Python, which is
        # fine — they're valid scalar values either way. Empty strings /
        # ``None`` mean "cleared cell"; drop them from the persisted
        # snapshot so the storage stays sparse.
        if value is None or value == "":
            continue
        # Re-emit the key from the parsed integers so non-canonical
        # forms ("01:2", "1:02", "00001:2", …) all collapse to "1:2".
        # JS produces canonical keys via ``String(number)``, so when
        # the snapshot hydrates into a Y.Map and edits round-trip back
        # through the JS layer, mismatched stored / canonical keys would
        # silently lose cells.
        cells_out[f"{row}:{col}"] = value
        max_row = max(max_row, row)
        max_col = max(max_col, col)

    dims_in = payload.get("dimensions", {})
    if not isinstance(dims_in, dict):
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
    rows = _coerce_dim(dims_in.get("rows"), default=max(max_row + 1, 100), cap=MAX_ROWS)
    cols = _coerce_dim(dims_in.get("cols"), default=max(max_col + 1, 26), cap=MAX_COLS)

    # Formatting structures; absent → empty maps. Each container must be a
    # dict (a list / scalar is a real serialization bug → reject);
    # individual malformed entries are dropped, not rejected.
    columns = _normalize_index_map(
        payload.get("columns", {}), cap=MAX_COLS, allow_width=True
    )
    rows_fmt = _normalize_index_map(
        payload.get("rows", {}), cap=MAX_ROWS, allow_width=False
    )
    cell_styles = _normalize_cellstyles(payload.get("cellStyles", {}))
    frozen = _normalize_frozen(payload.get("frozen", {}), rows_dim=rows, cols_dim=cols)

    out: dict[str, Any] = {
        "id": _unique_sheet_id(payload.get("id"), index, used_ids),
        "name": _unique_sheet_name(payload.get("name"), index, used_names),
        "dimensions": {"rows": rows, "cols": cols},
        "cells": cells_out,
        "columns": columns,
        "rows": rows_fmt,
        "cellStyles": cell_styles,
        "frozen": frozen,
    }
    # A hidden sheet is kept out of the tab strip; only the flag being set
    # is meaningful, so a shown sheet stores nothing. Merges and cached values
    # are stored only when there are some, the same way.
    if payload.get("hidden") is True:
        out["hidden"] = True
    merges = _normalize_merges(payload.get("merges", {}))
    if merges:
        out["merges"] = merges
    widgets = _normalize_widgets(payload.get("widgets", {}), widget_ids)
    if widgets:
        out["widgets"] = widgets
    tables = _normalize_tables(payload.get("tables", {}), table_styles)
    if tables:
        out["tables"] = tables
    panels = _normalize_filter_panels(payload.get("filterPanels", {}), tables)
    if panels:
        out["filterPanels"] = panels
    bars = _normalize_data_bars(payload.get("dataBars", {}))
    if bars:
        out["dataBars"] = bars
    cached = _normalize_cached(payload.get("cached", {}), cells_out)
    if cached:
        out["cached"] = cached
    return out


def _empty_snapshot() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "spreadsheet",
        "sheets": [
            {
                "id": DEFAULT_SHEET_ID,
                "name": "Sheet1",
                "dimensions": {"rows": 100, "cols": 26},
                "cells": {},
                "columns": {},
                "rows": {},
                "cellStyles": {},
                "frozen": {"rows": 0, "cols": 0},
            }
        ],
    }


# Characters Excel rejects in a sheet name — the same ones the formula
# grammar uses as delimiters. ``'`` is legal inside a name but not at
# either edge, since it is the quoting character.
_SHEET_NAME_FORBIDDEN = re.compile(r"[\[\]:*?/\\]")
_SHEET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# What the browser's ``\s`` matches, which is not quite what Python's
# ``str.split`` splits on.
_JS_SPACE_RUN = re.compile(
    "[\t\n\v\f\r \xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+"
)


def _unique_sheet_id(value: Any, index: int, used: set[str]) -> str:
    """Keep the client's id when it's well-formed and unshadowed, else mint
    a positional one. Ids are opaque and never shown, so repairing beats
    rejecting — but they must be unique, since each one owns a Yjs
    container on the client."""
    candidate = value if isinstance(value, str) and _SHEET_ID_RE.match(value) else ""
    if not candidate or candidate in used:
        candidate = DEFAULT_SHEET_ID if index == 0 else f"s{index + 1}"
    suffix = 0
    base = candidate
    while candidate in used:
        suffix += 1
        candidate = f"{base}_{suffix}"
    used.add(candidate)
    return candidate


def _sanitize_sheet_name(value: Any) -> str:
    """Drop forbidden characters, collapse whitespace, trim edge quotes,
    and cap the length. ``""`` when nothing usable is left."""
    if not isinstance(value, str):
        return ""
    cleaned = _SHEET_NAME_FORBIDDEN.sub("", value)
    cleaned = _JS_SPACE_RUN.sub(" ", cleaned).strip(" ").strip("'").strip(" ")
    # Slicing can re-expose a trailing space or quote.
    return cleaned[:MAX_SHEET_NAME].rstrip("' ")


def _unique_sheet_name(value: Any, index: int, used: set[str]) -> str:
    """Sanitize, then de-duplicate case-insensitively — a formula resolves
    a sheet name case-insensitively, so two sheets sharing one (in any
    casing) would make ``=Sheet2!A1`` ambiguous. Names are compared as the
    browser compares them, lower-cased (``sheetNameKey``): case folding
    would also equate ``Straße`` and ``STRASSE``, which the browser keeps
    apart. A sanitized name has nothing left to trim."""
    name = _sanitize_sheet_name(value) or f"Sheet{index + 1}"
    if name.lower() not in used:
        used.add(name.lower())
        return name
    counter = 2
    while True:
        suffix = f" {counter}"
        candidate = f"{name[: MAX_SHEET_NAME - len(suffix)].strip(' ')}{suffix}"
        if candidate.lower() not in used:
            used.add(candidate.lower())
            return candidate
        counter += 1


def _coerce_dim(value: Any, *, default: int, cap: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        return min(default, cap)
    if value < 1:
        return min(default, cap)
    return min(value, cap)


def _clamp_int(value: Any, lo: int, hi: int) -> int | None:
    """Clamp an int into ``[lo, hi]``. Non-ints (and bools, which are
    int subclasses) return ``None`` so the caller can drop the key."""
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    return max(lo, min(value, hi))


def _clamp_decimals(value: Any, *, default: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        return default
    return max(0, min(value, MAX_DECIMALS))


def _normalize_style(value: Any) -> dict[str, Any] | None:
    """Sanitize a ``CellStyle``. Unknown keys are stripped; bad values
    drop their key. Explicit ``bold``/``italic`` booleans are preserved
    (including ``False``) so a per-cell override can switch a
    column/row-level style back off via the spread-merge resolution."""
    if not isinstance(value, dict):
        return None
    out: dict[str, Any] = {}
    style = value.get("style")
    if isinstance(style, str) and style in CELL_STYLE_NAMES:
        out["style"] = style
    for key in ("bold", "italic", "underline", "strike"):
        flag = value.get(key)
        if isinstance(flag, bool):
            out[key] = flag
    # Text in a color, and a fill that may be see-through.
    for key, alpha in (("color", False), ("fill", True)):
        color = _style_color(value.get(key), alpha=alpha)
        if color is not None:
            out[key] = color
    align = value.get("align")
    if isinstance(align, str) and align in _ALIGN_VALUES:
        out["align"] = align
    valign = value.get("valign")
    if isinstance(valign, str) and valign in _VALIGN_VALUES:
        out["valign"] = valign
    font_size = _clamp_int(value.get("fontSize"), MIN_FONT_SIZE, MAX_FONT_SIZE)
    if font_size is not None:
        out["fontSize"] = font_size
    font = value.get("fontFamily")
    if isinstance(font, str) and is_font_name(font):
        out["fontFamily"] = font
    border = _normalize_border(value.get("border"))
    if border is not None:
        out["border"] = border
    return out or None


def _normalize_border(value: Any) -> dict[str, Any] | None:
    """Sanitize a per-edge border. Each edge is independent; a bad edge
    is dropped, not the whole border. No valid edge → ``None``."""
    if not isinstance(value, dict):
        return None
    out: dict[str, Any] = {}
    for edge in _BORDER_EDGES:
        spec = value.get(edge)
        if not isinstance(spec, dict):
            continue
        style = spec.get("style")
        color = _style_color(spec.get("color"))
        if style not in _BORDER_STYLES or color is None:
            continue
        out[edge] = {"style": style, "color": color}
    return out or None


def _style_color(value: Any, *, alpha: bool = False) -> str | None:
    """``value`` as a color is kept, or ``None`` for no color and for a value
    that is not one."""
    if not isinstance(value, str):
        return None
    try:
        return stored_color(value, alpha=alpha, theme=True)
    except ValueError:
        return None


def _normalize_format(value: Any) -> dict[str, Any] | None:
    """Sanitize a ``NumberFormat`` preset. Unknown ``type`` → dropped."""
    if not isinstance(value, dict):
        return None
    ftype = value.get("type")
    if ftype not in _FORMAT_TYPES:
        return None
    if ftype == "plain":
        return {"type": "plain"}
    if ftype == "date":
        pattern = value.get("pattern")
        if pattern not in _DATE_PATTERNS:
            pattern = "iso"
        return {"type": "date", "pattern": pattern}
    negatives = value.get("negatives")
    has_negatives = isinstance(negatives, str) and negatives in _NEGATIVE_STYLES
    grouping = value.get("grouping")
    has_grouping = isinstance(grouping, bool)
    if ftype == "currency":
        currency = value.get("currency")
        if isinstance(currency, str) and _CURRENCY_RE.match(currency.strip()):
            currency = currency.strip().upper()
        else:
            currency = "USD"
        out = {
            "type": "currency",
            "currency": currency,
            "decimals": _clamp_decimals(value.get("decimals"), default=2),
        }
        if has_grouping:
            out["grouping"] = grouping
        if has_negatives:
            out["negatives"] = negatives
        return out
    if ftype == "percent":
        return {
            "type": "percent",
            "decimals": _clamp_decimals(value.get("decimals"), default=1),
        }
    # fixed
    out = {
        "type": "fixed",
        "decimals": _clamp_decimals(value.get("decimals"), default=2),
    }
    if has_grouping:
        out["grouping"] = grouping
    if has_negatives:
        out["negatives"] = negatives
    return out


def _normalize_index_map(value: Any, *, cap: int, allow_width: bool) -> dict[str, Any]:
    """Normalize a ``columns`` / ``rows`` map keyed by index strings.

    ``allow_width`` selects the sizing key: ``width`` (columns) clamped
    to ``[MIN_COL_WIDTH, MAX_COL_WIDTH]`` vs ``height`` (rows) clamped to
    ``[MIN_ROW_HEIGHT, MAX_ROW_HEIGHT]``. Bad keys/entries are dropped;
    a non-dict container is a serialization bug → reject.
    """
    if not isinstance(value, dict):
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
    size_key = "width" if allow_width else "height"
    size_lo = MIN_COL_WIDTH if allow_width else MIN_ROW_HEIGHT
    size_hi = MAX_COL_WIDTH if allow_width else MAX_ROW_HEIGHT
    out: dict[str, Any] = {}
    for key, entry in value.items():
        if not isinstance(key, str) or _INDEX_KEY_RE.match(key) is None:
            continue
        idx = int(key)
        if idx >= cap:
            continue
        if not isinstance(entry, dict):
            continue
        norm: dict[str, Any] = {}
        size = _clamp_int(entry.get(size_key), size_lo, size_hi)
        if size is not None:
            norm[size_key] = size
        if allow_width:
            fmt = _normalize_format(entry.get("format"))
            if fmt is not None:
                norm["format"] = fmt
        style = _normalize_style(entry.get("style"))
        if style is not None:
            norm["style"] = style
        # A hidden line is drawn at zero size; only the flag being set is
        # meaningful, so ``false`` is stored as absence.
        if entry.get("hidden") is True:
            norm["hidden"] = True
        if norm:
            # Canonical index key collapses "007" → "7".
            out[str(idx)] = norm
    return out


def _normalize_cellstyles(value: Any) -> dict[str, Any]:
    """Normalize the per-cell override map keyed by ``"row:col"``."""
    if not isinstance(value, dict):
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
    out: dict[str, Any] = {}
    for key, entry in value.items():
        if not isinstance(key, str):
            continue
        match = _CELL_KEY_RE.match(key)
        if match is None:
            continue
        row = int(match.group(1))
        col = int(match.group(2))
        if row >= MAX_ROWS or col >= MAX_COLS:
            continue
        if not isinstance(entry, dict):
            continue
        norm: dict[str, Any] = {}
        style = _normalize_style(entry.get("style"))
        if style is not None:
            norm["style"] = style
        fmt = _normalize_format(entry.get("format"))
        if fmt is not None:
            norm["format"] = fmt
        if norm:
            out[f"{row}:{col}"] = norm
    return out


def _normalize_frozen(value: Any, *, rows_dim: int, cols_dim: int) -> dict[str, int]:
    """Clamp the frozen-pane hint against the final dimensions. A
    non-dict ``frozen`` degrades to ``{0, 0}`` (presentational, lenient)
    rather than rejecting the whole file."""
    rows = 0
    cols = 0
    if isinstance(value, dict):
        rows = _clamp_int(value.get("rows"), 0, min(MAX_FROZEN, rows_dim)) or 0
        cols = _clamp_int(value.get("cols"), 0, min(MAX_FROZEN, cols_dim)) or 0
    return {"rows": rows, "cols": cols}


def _normalize_merges(value: Any) -> dict[str, dict[str, int]]:
    """Normalize the merged blocks keyed by their top-left ``"row:col"``.

    A block spans ``rows`` x ``cols`` cells, at least two of them, inside
    the grid's bounds. Blocks are taken in (row, col) order of their corners,
    and one that overlaps a block already taken is dropped, as is everything
    past :data:`MAX_MERGES`.
    """
    if not isinstance(value, dict):
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
    blocks: list[tuple[int, int, int, int]] = []
    for key, entry in value.items():
        match = _CELL_KEY_RE.match(key) if isinstance(key, str) else None
        if match is None or not isinstance(entry, dict):
            continue
        row, col = int(match.group(1)), int(match.group(2))
        height, width = entry.get("rows"), entry.get("cols")
        if (
            not isinstance(height, int)
            or not isinstance(width, int)
            or isinstance(height, bool)
            or isinstance(width, bool)
            or height < 1
            or width < 1
            or height * width < 2
            or row + height > MAX_ROWS
            or col + width > MAX_COLS
        ):
            continue
        blocks.append((row, col, height, width))
    blocks.sort()
    # The last row each column is covered to by a block already taken. Every
    # block taken starts at or above the one being placed, so the two overlap
    # exactly when a column they share is covered down to its first row.
    covered = [-1] * MAX_COLS
    out: dict[str, dict[str, int]] = {}
    for row, col, height, width in blocks:
        if len(out) >= MAX_MERGES:
            break
        if max(covered[col : col + width]) >= row:
            continue
        covered[col : col + width] = [
            max(bottom, row + height - 1) for bottom in covered[col : col + width]
        ]
        out[f"{row}:{col}"] = {"rows": height, "cols": width}
    return out


def _normalize_widgets(value: Any, taken: set[str]) -> dict[str, dict[str, Any]]:
    """Normalize the widgets over a sheet's cells, keyed by widget id.

    Each covers ``rows`` x ``cols`` cells from ``cell``, inside the grid's
    bounds, and is checked by the dashboard's own widget normalizer, so a sheet
    holds exactly the widgets a dashboard does. Its statement is resolved when
    it is read. A malformed one is dropped, as a formatting entry is, so it
    never blocks saving the cells; so is one whose id another sheet already
    took, and everything past :data:`MAX_WIDGETS` in the workbook.
    """
    if not isinstance(value, dict):
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
    out: dict[str, dict[str, Any]] = {}
    for widget_id, entry in value.items():
        if (
            len(taken) >= MAX_WIDGETS
            or not isinstance(widget_id, str)
            or not _SHEET_ID_RE.match(widget_id)
            or widget_id in taken
            or not isinstance(entry, dict)
        ):
            continue
        block = _placed_block(entry)
        if block is None:
            continue
        widget = entry.get("widget")
        try:
            placed = normalize_placed_widget(
                {**widget, "id": widget_id} if isinstance(widget, dict) else None,
                None,
            )
        except DashboardDefinitionError:
            continue
        placed.pop("id")
        taken.add(widget_id)
        row, col, height, width = block
        out[widget_id] = {
            "cell": f"{row}:{col}",
            "rows": height,
            "cols": width,
            "widget": placed,
        }
    return out


def _placed_block(entry: dict[str, Any]) -> tuple[int, int, int, int] | None:
    """The ``rows`` x ``cols`` cells from ``cell`` a widget or a table covers,
    as its first row and column and its size; ``None`` outside the grid."""
    cell = entry.get("cell")
    match = _CELL_KEY_RE.match(cell) if isinstance(cell, str) else None
    height, width = entry.get("rows"), entry.get("cols")
    if (
        match is None
        or not isinstance(height, int)
        or not isinstance(width, int)
        or isinstance(height, bool)
        or isinstance(width, bool)
        or height < 1
        or width < 1
    ):
        return None
    row, col = int(match.group(1)), int(match.group(2))
    if row + height > MAX_ROWS or col + width > MAX_COLS:
        return None
    return row, col, height, width


def _normalize_tables(value: Any, styles: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Normalize a sheet's tables, keyed by table id: the block each covers,
    its name, its filters, the style it has, one of ours or of the workbook's
    own ``styles``, and the parts of it that are on, a part that is off left
    out. They are taken by row, column, size and id, and one that overlaps a table
    already taken is dropped, as is everything past :data:`MAX_TABLES`."""
    if not isinstance(value, dict):
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
    found = sorted(
        (block, table_id)
        for table_id, entry in value.items()
        if isinstance(table_id, str)
        and _SHEET_ID_RE.match(table_id)
        and isinstance(entry, dict)
        and (block := _placed_block(entry)) is not None
    )
    kept: list[tuple[int, int, int, int]] = []
    out: dict[str, dict[str, Any]] = {}
    for (row, col, height, width), table_id in found:
        if len(kept) >= MAX_TABLES:
            break
        if any(
            row < r + h and r < row + height and col < c + w and c < col + width
            for r, c, h, w in kept
        ):
            continue
        kept.append((row, col, height, width))
        entry = value[table_id]
        style = entry.get("style")
        known = isinstance(style, str) and (
            style in TABLE_STYLES_BY_NAME or style in styles
        )
        name = entry.get("name")
        buttons = entry.get("filterButtons") is True
        filters = (
            _normalize_filters(entry.get("filters"), width)
            if buttons and entry.get("headerRow") is True
            else {}
        )
        out[table_id] = {
            "cell": f"{row}:{col}",
            "rows": height,
            "cols": width,
            **({"style": style} if known else {}),
            **{part: True for part in TABLE_SWITCHES if entry.get(part) is True},
            **({"name": name} if _is_table_name(name) else {}),
            **({"filterButtons": True} if buttons else {}),
            **({"filters": filters} if filters else {}),
        }
    return out


#: A name a formula would read as a cell: ``Q1``, or ``R1C1`` as Excel's other
#: notation writes one.
_READS_AS_CELL = re.compile(
    r"(?P<col>[a-z]{1,3})(?P<row>\d+)", re.IGNORECASE | re.ASCII
)
_READS_AS_R1C1 = re.compile(r"r\d*|c\d*|r\d*c\d*|true|false", re.IGNORECASE | re.ASCII)


def _is_table_name(name: Any) -> bool:
    """Whether a formula can name a table this (``isTableName``)."""
    if not isinstance(name, str) or not 0 < len(name) <= MAX_TABLE_NAME:
        return False
    if not (name[0].isalpha() or name[0] in "_\\"):
        return False
    if not all(
        char.isalpha() or char in "_.\\" or unicodedata.category(char)[0] == "N"
        for char in name
    ):
        return False
    if cell := _READS_AS_CELL.fullmatch(name):
        # Past Excel's last column or row, it is a name again.
        return cell["col"].upper().rjust(3) > "XFD" or int(cell["row"]) > 1_048_576
    return _READS_AS_R1C1.fullmatch(name) is None


def name_tables(sheets: list[dict[str, Any]]) -> None:
    """Give each table a name no other in the workbook has, compared
    lower-cased, as the browser does (``nameTables``)."""
    tables = [table for sheet in sheets for table in sheet.get("tables", {}).values()]
    taken: set[str] = set()
    for table in tables:
        if not (name := table.get("name")):
            continue
        free, number = name, 2
        while free.lower() in taken:
            free = f"{name[: MAX_TABLE_NAME - 6]}_{number}"
            number += 1
        taken.add(free.lower())
        table["name"] = free
    number = 1
    for table in tables:
        if "name" in table:
            continue
        while f"table{number}" in taken:
            number += 1
        taken.add(f"table{number}")
        table["name"] = f"Table{number}"


_FILTER_TESTS = frozenset(
    (
        "equals",
        "notEquals",
        "contains",
        "notContains",
        "beginsWith",
        "endsWith",
        "greater",
        "greaterOrEqual",
        "less",
        "lessOrEqual",
    )
)


def _normalize_filters(value: Any, cols: int) -> dict[str, dict[str, Any]]:
    """What each column of a table ``cols`` wide shows, by its place in it
    (``sanitizeFilters``); a malformed filter is dropped."""
    out: dict[str, dict[str, Any]] = {}
    for key, entry in value.items() if isinstance(value, dict) else ():
        if (
            isinstance(key, str)
            and _INDEX_KEY_RE.match(key)
            and int(key) < cols
            and (kept := _normalize_filter(entry)) is not None
        ):
            out[str(int(key))] = kept
    return out


def _normalize_filter(value: Any) -> dict[str, Any] | None:
    """One column's filter: the values it shows, or up to two conditions."""
    if not isinstance(value, dict):
        return None
    if isinstance(conditions := value.get("conditions"), list):
        kept = [
            {"test": entry["test"], "value": entry["value"]}
            for entry in conditions
            if isinstance(entry, dict)
            and entry.get("test") in _FILTER_TESTS
            and isinstance(entry.get("value"), (str, int, float))
            and not isinstance(entry["value"], bool)
        ][:2]
        if not kept:
            return None
        return {
            "conditions": kept,
            **({"any": True} if value.get("any") is True else {}),
        }
    if not isinstance(values := value.get("values"), list):
        return None
    return {
        "values": [
            each
            for each in values
            if isinstance(each, (str, int, float)) and each != ""
        ],
        **({"blanks": True} if value.get("blanks") is True else {}),
    }


def _normalize_filter_panels(
    value: Any, tables: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """A sheet's filter panels, each for a column of one of its ``tables`` that
    has filter buttons (``sanitizeFilterPanels``)."""
    out: dict[str, dict[str, Any]] = {}
    for panel_id, entry in value.items() if isinstance(value, dict) else ():
        if len(out) >= MAX_FILTER_PANELS:
            break
        if (
            not isinstance(panel_id, str)
            or not _SHEET_ID_RE.match(panel_id)
            or not isinstance(entry, dict)
            or (block := _placed_block(entry)) is None
            or not isinstance(entry.get("table"), str)
            or (table := tables.get(entry["table"])) is None
            or not (table.get("headerRow") and table.get("filterButtons"))
        ):
            continue
        column, title = entry.get("column"), entry.get("title")
        if (
            not isinstance(column, int)
            or isinstance(column, bool)
            or not 0 <= column < table["cols"]
        ):
            continue
        row, col, height, width = block
        out[panel_id] = {
            "cell": f"{row}:{col}",
            "rows": height,
            "cols": width,
            "table": entry["table"],
            "column": column,
            **(
                {"title": title}
                if isinstance(title, str) and title.strip() and len(title) <= 255
                else {}
            ),
        }
    return out


def _normalize_data_bars(value: Any) -> dict[str, dict[str, Any]]:
    """A sheet's data bars, by id (``sanitizeDataBars``)."""
    out: dict[str, dict[str, Any]] = {}
    for bars_id, entry in value.items() if isinstance(value, dict) else ():
        if len(out) >= MAX_DATA_BARS:
            break
        if (
            not isinstance(bars_id, str)
            or not _SHEET_ID_RE.match(bars_id)
            or not isinstance(entry, dict)
            or (block := _placed_block(entry)) is None
            or (color := _style_color(entry.get("color"))) is None
        ):
            continue
        row, col, height, width = block
        out[bars_id] = {
            "cell": f"{row}:{col}",
            "rows": height,
            "cols": width,
            "color": color,
            **({"gradient": True} if entry.get("gradient") is True else {}),
            **{
                end: entry[end]
                for end in ("min", "max")
                if isinstance(entry.get(end), (int, float))
                and not isinstance(entry[end], bool)
                and math.isfinite(entry[end])
            },
        }
    return out


def _normalize_table_styles(value: Any) -> dict[str, dict[str, Any]]:
    """The table styles made in the workbook, by name
    (``sanitizeTableStyles``)."""
    out: dict[str, dict[str, Any]] = {}
    for name, given in value.items() if isinstance(value, dict) else ():
        if len(out) >= MAX_TABLE_STYLES:
            break
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name) > MAX_TABLE_NAME
            or not isinstance(given, dict)
        ):
            continue
        parts: dict[str, Any] = {}
        for part in TABLE_PARTS:
            look = given.get(part)
            if not isinstance(look, dict):
                continue
            kept = _normalize_style(look) or {}
            kept.pop("border", None)
            lines = look.get("border")
            border = {
                side: edge["top"]
                for side in PART_SIDES
                if isinstance(lines, dict)
                and (edge := _normalize_border({"top": lines.get(side)}))
            }
            if border:
                kept["border"] = border
            size = _clamp_int(look.get("size"), 1, MAX_STRIPE)
            if "Stripe" in part and size and size > 1:
                kept["size"] = size
            if kept:
                parts[part] = kept
        out[name] = parts
    return out


def _normalize_cached(value: Any, cells: dict[str, Any]) -> dict[str, Any]:
    """Normalize the values another app last computed, keyed ``"row:col"``:
    a scalar, kept only where ``cells`` holds a formula at that key."""
    if not isinstance(value, dict):
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD)
    out: dict[str, Any] = {}
    for key, entry in value.items():
        match = _CELL_KEY_RE.match(key) if isinstance(key, str) else None
        if match is None or entry is None or not isinstance(entry, _SCALAR_TYPES):
            continue
        canonical = f"{int(match.group(1))}:{int(match.group(2))}"
        formula = cells.get(canonical)
        if isinstance(formula, str) and formula.startswith("="):
            out[canonical] = entry
    return out
