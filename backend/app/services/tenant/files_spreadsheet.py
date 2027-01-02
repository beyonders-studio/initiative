"""A spreadsheet's content, checked before it is stored.

What a workbook may hold is written once, in the editor's own code
(``frontend/src/lib/spreadsheet/``), which the server runs
(:func:`app.services.editor_engine.sheet_normalize`): it answers a payload in
its canonical shape, or refuses it. That shape is ``{schema_version: 3, kind,
tableStyles?, sheets: [...]}``, each sheet a sparse map of cells by
``"row:col"`` with its formatting, tables and widgets beside it. Formulas are
text, and worked out where they are shown.

What is checked here is the widgets over a sheet's cells, by
:mod:`dashboard_definition`, which decides what a widget is wherever one is
placed.

:func:`_normalize_style` is how a cell is styled outside a spreadsheet: a
document's table exported, and one read from Confluence.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from app.core.cell_styles import CELL_STYLE_NAMES
from app.core.errors import CodedError
from app.core.messages import FileMessages, QueryMessages
from app.schemas.color import stored_color
from app.schemas.tenant.brand import is_font_name
from app.services import editor_engine
from app.services.tenant.dashboard_definition import (
    MAX_WIDGETS,
    DashboardDefinitionError,
    normalize_placed_widget,
)
from app.services.tenant.files import FileContentError

logger = logging.getLogger(__name__)

#: The grid's limits, which a file is held to as it is read, before the
#: editor's code sees it (``lib/spreadsheet/content.ts``).
MAX_ROWS = 100_000
MAX_COLS = 1_000
MAX_SHEETS = 64

MIN_FONT_SIZE = 6
MAX_FONT_SIZE = 96
MAX_TABLE_NAME = 255

_ALIGN_VALUES = frozenset({"left", "center", "right"})
_VALIGN_VALUES = frozenset({"top", "middle", "bottom"})
# "none" is a side with its line taken off: a document's table has a grid to
# take it off.
_BORDER_STYLES = frozenset(
    {"thin", "medium", "thick", "dashed", "dotted", "double", "none"}
)
_BORDER_EDGES = ("top", "right", "bottom", "left")


class UncheckedSpreadsheetError(CodedError):
    """The editor gave no answer on a workbook, so it is not stored."""

    status_code = 422

    def __init__(self) -> None:
        super().__init__(QueryMessages.SHEET_UNREADABLE)


def normalize_spreadsheet_content(payload: Any) -> dict[str, Any]:
    """``payload`` as the canonical workbook that is stored. Anything that is
    not an object is an empty one.

    Raises :class:`FileContentError` for one the rules refuse, and
    :class:`UncheckedSpreadsheetError` where the editor gives no answer. Blocks:
    for a caller off the event loop.
    """
    try:
        try:
            answer = editor_engine.sheet_normalize(payload)
        except editor_engine.EditorError:
            # Python writes a NaN or an infinity, which no JSON reader takes.
            # Looked for only now, so a workbook is written out once.
            json.dumps(payload, allow_nan=False)
            raise
    except ValueError as exc:
        # One of those, or half a character, which the database refuses too.
        raise FileContentError(FileMessages.SPREADSHEET_INVALID_PAYLOAD) from exc
    except editor_engine.EditorError as exc:
        logger.warning("The editor could not check a spreadsheet", exc_info=True)
        raise UncheckedSpreadsheetError from exc
    if "refused" in answer:
        raise FileContentError(answer["refused"])
    return check_widgets(answer["content"])


def check_widgets(content: dict[str, Any]) -> dict[str, Any]:
    """``content``, a canonical workbook, with each widget over its cells
    checked as a dashboard's is. One that is refused is dropped, so it never
    stops the cells being saved; so is one whose id another sheet already took,
    and everything past :data:`MAX_WIDGETS` in the workbook. A widget's
    statement is resolved when it is read."""
    taken: set[str] = set()
    for sheet in content["sheets"]:
        kept = {}
        for widget_id, entry in sheet.pop("widgets", {}).items():
            if len(taken) >= MAX_WIDGETS:
                break
            widget = entry.get("widget")
            if widget_id in taken or not isinstance(widget, dict):
                continue
            try:
                placed = normalize_placed_widget({**widget, "id": widget_id}, None)
            except DashboardDefinitionError:
                continue
            placed.pop("id")
            taken.add(widget_id)
            kept[widget_id] = {**entry, "widget": placed}
        if kept:
            sheet["widgets"] = kept
    return content


def _clamp_int(value: Any, lo: int, hi: int) -> int | None:
    """Clamp an int into ``[lo, hi]``. Non-ints (and bools, which are
    int subclasses) return ``None`` so the caller can drop the key."""
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    return max(lo, min(value, hi))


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
