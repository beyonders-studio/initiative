"""Reading a workbook, in a worker process, for :mod:`worker_host`.

The host loads this module by path and calls :func:`start` with ``<cells>
<rows> <cols> <scan> <address space bytes>``; this imports the standard library,
openpyxl, python-calamine and defusedxml, for a Numbers file numbers-parser and
docling, and nothing of Initiative.

A request is ``{"path", "theme_slots"}``: an ``.xlsx``/``.xlsm``, ``.xls``, ``.ods`` or
``.numbers`` workbook on disk. The answer is ``{"sheets": [...]}``, each sheet in the shape a
spreadsheet file holds one (``name``, ``hidden``, ``cells`` keyed ``"row:col"``
from zero, ``cellStyles``, and for an ``.xlsx`` or ``.numbers`` its ``cached`` formula results,
``columns``, ``rows``, ``frozen`` panes, ``merges`` and ``tables``) with ``extent``, the
``[rows, cols]`` its content reaches, in place of its dimensions;
``{"too_large": true}`` for a workbook past the bounds (more cells, rows or
columns than ``<cells>``, ``<rows>`` and ``<cols>``, or, for one calamine reads,
a filled area of more than ``<scan>`` cells across its sheets); or ``{"error"}``
for one that cannot be read.

An ``.xlsx`` is read a cell at a time (:class:`_Cells`), so one holding more
than the bounds is refused as soon as it passes them. Calamine reads values and
no formatting or formulas, so an ``.ods`` file's formulas are read from its
``content.xml`` and written as the grid writes one (:func:`grid_formula`); a
cell whose formula can't be written so, and every ``.xls`` formula, holds its
last result. A date is a serial number under a date format, and text that would
read as a formula, or that Excel marked as typed with a leading apostrophe,
keeps one. A Numbers sheet is a canvas of tables, and each table is a sheet
here (:func:`_numbers`). An ``.xlsx`` file's theme colors are kept as the slots
the request names, ``[Office's name, role, {step: share}]`` in the order a
workbook numbers them, and its theme comes beside the sheets as ``theme`` where
a cell uses it (:class:`_Theme`). A sheet marked ``"text": true`` holds every cell as the
text it showed. The process's address space is bounded where the platform allows it;
a read that runs out of memory is answered as too large, with ``"replace":
true``, and the worker exits.
"""

from __future__ import annotations

import colorsys
import re
import warnings
import zipfile
from collections.abc import Callable, Iterator
from datetime import date, datetime, time, timedelta
from functools import partial
from itertools import product
from typing import Any, NamedTuple

from defusedxml.ElementTree import fromstring, iterparse
from openpyxl import load_workbook
from openpyxl.cell.read_only import ReadOnlyCell
from openpyxl.packaging.relationship import get_dependents, get_rels_path
from openpyxl.utils.cell import get_column_letter, range_boundaries
from openpyxl.utils.datetime import MAC_EPOCH, to_excel
from openpyxl.utils.escape import unescape
from openpyxl.worksheet._read_only import ReadOnlyWorksheet
from openpyxl.worksheet._reader import VALUE_TAG, WorkSheetParser
from openpyxl.worksheet.formula import ArrayFormula
from python_calamine import CalamineWorkbook, SheetTypeEnum, SheetVisibleEnum


class _TooLarge(Exception):
    pass


#: Day zero of the serial numbers the grid holds dates as.
_EPOCH = datetime(1899, 12, 30)
#: The format a date read without one is shown in.
_DATE = {"format": {"type": "date", "pattern": "iso"}}


def _number(value: float) -> int | float:
    return int(value) if value.is_integer() else value


def _serial(value: date | time | timedelta) -> int | float:
    """A date or a time as the serial number the grid holds it as: the days
    since :data:`_EPOCH`, the time of day the fraction."""
    if isinstance(value, timedelta):
        return _number(value.total_seconds() / 86400)
    if isinstance(value, time):
        value = datetime.combine(_EPOCH, value)
    elif not isinstance(value, datetime):
        value = datetime.combine(value, time())
    # Excel's own count, which has a 29 February 1900 the calendar doesn't.
    return _number(to_excel(value))


def _text(value: str, *, typed_as_text: bool = False) -> str:
    """Text as the grid holds it: with a leading apostrophe when it was typed
    with one, or would otherwise read as a formula or lose its own."""
    return f"'{value}" if typed_as_text or value.startswith(("=", "'")) else value


def _value(value: Any) -> Any:
    """A value calamine read as the grid holds one, or ``None`` for an empty
    cell."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return _number(value)
    if isinstance(value, int):
        return value
    if isinstance(value, (date, datetime)):
        return _serial(value)
    if isinstance(value, time):
        return value.isoformat()
    return _text(str(value))


# ── OpenFormula ──────────────────────────────────────────────────────────────
# An OpenDocument formula (ISO/IEC 26300-2) names cells in brackets —
# ``[.A1]``, ``[.A1:.B2]``, ``[Sheet2.A1]``, ``['Q1 Actuals'.A1]`` — and
# separates arguments with ``;``. The grid writes ``A1``, ``Sheet2!A1`` and
# ``'Q1 Actuals'!A1``, and separates them with ``,``.

#: One end of a bracketed reference: a sheet (``$`` marks it absolute), a dot,
#: then a cell, a column or a row, each part ``$`` when it stays put.
_END = re.compile(
    r"^\$?(?P<sheet>'(?:[^']|'')*'|[^.']*)\."
    r"(?P<fixed_col>\$?)(?P<col>[A-Za-z]*)(?P<fixed_row>\$?)(?P<row>[0-9]*)$"
)
#: A sheet name the grid writes without quotes; anything else is quoted.
_BARE = re.compile(r"^[A-Za-z_\u007F-\U0010FFFF][A-Za-z0-9_.\u007F-\U0010FFFF]*$")
_LOOKS_LIKE_REFERENCE = re.compile(
    r"^(?:\$?[A-Za-z]{1,3}\$?[1-9][0-9]*|[Rr][0-9]*[Cc][0-9]*|TRUE|FALSE)$",
    re.IGNORECASE,
)
#: Prefixes OpenDocument puts on functions it borrowed from other suites.
_FUNCTION_PREFIXES = re.compile(
    r"\b(?:COM\.MICROSOFT|ORG\.OPENOFFICE|ORG\.LIBREOFFICE)\."
)


def sheet_prefix(name: str) -> str:
    """``Sheet2!`` or ``'Q1 Actuals'!``: a sheet as a formula names it, quoted
    when it has to be (``quoteSheetName`` in ``lib/spreadsheet/sheets.ts``)."""
    if _BARE.match(name) and not _LOOKS_LIKE_REFERENCE.match(name):
        return f"{name}!"
    return "'{}'!".format(name.replace("'", "''"))


def _ends(inner: str) -> Iterator[str]:
    """The ends of a reference, split at ``:`` outside quoted sheet names."""
    start, quoted = 0, False
    for index, char in enumerate(inner):
        if char == "'":
            quoted = not quoted
        elif char == ":" and not quoted:
            yield inner[start:index]
            start = index + 1
    yield inner[start:]


def _column_number(letters: str) -> int:
    number = 0
    for letter in letters.upper():
        number = number * 26 + ord(letter) - ord("A") + 1
    return number


def _column_letters(number: int) -> str:
    letters = ""
    while number:
        number, rest = divmod(number - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return letters


def _end(match: re.Match[str], down: int, right: int) -> str | None:
    """One end of a reference, moved ``down`` rows and ``right`` columns
    unless it is fixed; ``None`` for one moved off the sheet or naming
    neither a column nor a row."""
    col, row = match["col"], match["row"]
    if not col and not row:
        return None
    if col and not match["fixed_col"]:
        moved = _column_number(col) + right
        if moved < 1:
            return None
        col = _column_letters(moved)
    if row and not match["fixed_row"]:
        moved = int(row) + down
        if moved < 1:
            return None
        row = str(moved)
    return f"{match['fixed_col']}{col.upper()}{match['fixed_row']}{row}"


def _reference(inner: str, down: int, right: int) -> str | None:
    """A bracketed reference as the grid writes it, moved for a repeated
    cell; ``None`` for one it has no way to write: another file's, an error,
    a range across sheets."""
    sheets, cells = [], []
    for end in _ends(inner):
        match = _END.match(end)
        cell = _end(match, down, right) if match is not None else None
        if match is None or cell is None:
            return None
        sheets.append(match["sheet"])
        cells.append(cell)
    if len(cells) > 2 or any(sheet and sheet != sheets[0] for sheet in sheets[1:]):
        return None
    sheet = sheets[0]
    if sheet.startswith("'") and sheet.endswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    prefix = sheet_prefix(sheet) if sheet else ""
    return prefix + ":".join(cells)


def grid_formula(formula: str, down: int = 0, right: int = 0) -> str | None:
    """An OpenDocument cell's ``table:formula`` as the grid writes one, or
    ``None`` for one it can't. A cell repeated ``down`` rows and ``right``
    columns from the one that spells it moves its references as a filled cell
    does: all but the parts marked ``$``."""
    namespace, _, body = formula.partition(":")
    if namespace == "msoxl" and body.startswith("="):
        return body
    if namespace not in ("of", "oooc") or not body.startswith("="):
        return None
    out: list[str] = []
    # What lies outside strings and references, where function names are.
    plain: list[str] = []

    def flush() -> None:
        out.append(_FUNCTION_PREFIXES.sub("", "".join(plain)))
        plain.clear()

    index = 0
    while index < len(body):
        char = body[index]
        if char == '"':
            flush()
            # A string, copied as it is, ``""`` and all.
            end = index + 1
            while end < len(body) and not (
                body[end] == '"' and body[end + 1 : end + 2] != '"'
            ):
                end += 2 if body[end] == '"' else 1
            out.append(body[index : end + 1])
            index = end + 1
        elif char == "[":
            flush()
            end = body.find("]", index)
            reference = (
                _reference(body[index + 1 : end], down, right) if end > 0 else None
            )
            if reference is None:
                return None
            out.append(reference)
            index = end + 1
        else:
            plain.append("," if char == ";" else char)
            index += 1
    flush()
    return "".join(out)


_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_ROW = f"{_TABLE}table-row"
_CELLS = (f"{_TABLE}table-cell", f"{_TABLE}covered-table-cell")


def _ods_formulas(
    path: str, cells: int, rows: int, cols: int
) -> dict[str, dict[str, str | None]]:
    """Each sheet's formulas by ``"row:col"``, as the grid writes them, read
    from the workbook's ``content.xml``; within ``rows`` and ``cols``, and no
    more than ``cells`` of them. A repeated row or cell spells its formula
    once, for the first; each repeat has it moved to where it sits. A cell an
    array formula's results fill is ``None``: its saved value would stand in
    the formula's way here."""
    found: dict[str, dict[str, str | None]] = {}
    sheet: dict[str, str | None] | None = None
    row = col = 0
    # The current row's formulas: where each starts, how often it repeats, and
    # how many rows and columns its results fill.
    spelled: list[tuple[int, int, str, int, int]] = []
    with zipfile.ZipFile(path) as package, package.open("content.xml") as content:
        for event, element in iterparse(content, events=("start", "end")):
            tag = element.tag
            if event == "start":
                if tag == f"{_TABLE}table":
                    sheet = found.setdefault(element.get(f"{_TABLE}name", ""), {})
                    row = 0
                elif tag == _ROW:
                    col, spelled = 0, []
                continue
            if tag in _CELLS:
                repeat = int(element.get(f"{_TABLE}number-columns-repeated", "1"))
                formula = element.get(f"{_TABLE}formula")
                # One that can't be written where it is spelled is left to its
                # value in every repeat too.
                if formula and col < cols and grid_formula(formula) is not None:
                    high, wide = (
                        int(element.get(f"{_TABLE}number-matrix-{side}-spanned", "1"))
                        for side in ("rows", "columns")
                    )
                    spelled.append((col, repeat, formula, high, wide))
                col += repeat
                element.clear()
            elif tag == _ROW:
                repeat = int(element.get(f"{_TABLE}number-rows-repeated", "1"))
                for down in range(min(repeat, max(rows - row, 0))):
                    for start, across, formula, high, wide in spelled:
                        for right in range(min(across, cols - start)):
                            # Counted before it is written, so a repeat that
                            # writes nothing still costs its share.
                            cells -= 1
                            if cells < 0:
                                raise _TooLarge
                            written = grid_formula(formula, down, right)
                            if written is None or sheet is None:
                                continue
                            top, left = row + down, start + right
                            sheet[f"{top}:{left}"] = written
                            below = range(top, min(top + high, rows))
                            beside = range(left, min(left + wide, cols))
                            cells -= len(below) * len(beside) - 1
                            if cells < 0:
                                raise _TooLarge
                            for r, c in product(below, beside):
                                sheet.setdefault(f"{r}:{c}", None)
                row += repeat
                element.clear()
    return found


# ── XLSX ─────────────────────────────────────────────────────────────────────
# The inverse of the renderer (:mod:`app.services.export.spreadsheet`): the two
# have to agree about how a fill, a border or a currency is spelled.

# The renderer's conversions, read the other way.
_PX_TO_POINTS = 0.75
_PX_PER_WIDTH_UNIT = 7.0
_VALIGN = {"top": "top", "center": "middle", "bottom": "bottom"}
_ALIGN = {"left", "center", "right"}
#: Excel's lines the grid has none of, as the nearest it has.
_LINES = {
    "hair": "thin",
    "mediumDashed": "dashed",
    "dashDot": "dashed",
    "mediumDashDot": "dashed",
    "dashDotDot": "dashed",
    "mediumDashDotDot": "dashed",
    "slantDashDot": "dashed",
}
#: The size Excel gives a font that names none.
_DEFAULT_FONT_PT = 11.0
#: How far the 1904 date system's serial numbers are behind the grid's.
_DAYS_FROM_1904 = 1462

#: Each currency's symbol as English writes it, which is how the grid shows
#: it; any other currency is written as its code.
CURRENCY_SYMBOLS = {
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "JPY": "¥",
    "INR": "₹",
    "KRW": "₩",
    "ILS": "₪",
    "VND": "₫",
    "CNY": "CN¥",
    "CAD": "CA$",
    "AUD": "A$",
    "NZD": "NZ$",
    "HKD": "HK$",
    "MXN": "MX$",
    "BRL": "R$",
    "TWD": "NT$",
}
#: The other way round, the longest symbol first, so ``NZ$`` is not read as
#: ``$``.
_CURRENCY_OF = {
    symbol: code
    for code, symbol in sorted(CURRENCY_SYMBOLS.items(), key=lambda item: -len(item[1]))
}


class _Cells(WorkSheetParser):
    """A sheet's cells, one row at a time, each as openpyxl reads it with a
    formula's last result beside it (``"cached"``). It is told of no date
    formats, so a date stays the serial number the file holds it as."""

    def parse_cell(self, element: Any) -> dict[str, Any]:
        cell = super().parse_cell(element)
        if cell["data_type"] == "f":
            cell["cached"] = self._result(
                element.get("t", "n"), element.findtext(VALUE_TAG)
            )
        return cell

    def _result(self, kind: str, text: str | None) -> Any:
        if text is None or (text == "" and kind != "str"):
            return None
        if kind in ("str", "e"):
            return text
        if kind == "b":
            return text == "1"
        if kind == "s":
            return self.shared_strings[int(text)]
        return _number(float(text))


def _hex(value: Any) -> str | None:
    """openpyxl's ``AARRGGBB`` as ``#rrggbb``; ``None`` for a theme or indexed
    colour, which has no literal one."""
    if not isinstance(value, str) or len(value) != 8:
        return None
    body = value[2:].lower()
    return f"#{body}" if all(ch in "0123456789abcdef" for ch in body) else None


_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


#: The main namespace of a workbook's parts.
_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
#: Excel numbers its table styles in sevens, each seven one look in gray and
#: the theme's six accents: the grid's look nearest each.
_EXCEL_TABLE_STYLE = re.compile(
    r"TableStyle(?P<family>Light|Medium|Dark)(?P<number>[1-9][0-9]?)"
)
_TABLE_LOOKS = {
    "Light": ("lines", "header", "grid"),
    "Medium": ("header", "filled", "header", "grid"),
    "Dark": ("filled", "filled"),
}
_TABLE_COLORS = (
    "gray",
    "primary",
    "secondary",
    "accent",
    "accent4",
    "accent5",
    "accent6",
)


#: Excel's names for the parts of a table style the grid draws, and for the
#: lines between its cells.
_TABLE_PARTS = {
    "wholeTable": "whole",
    "firstColumnStripe": "columnStripe",
    "firstRowStripe": "rowStripe",
    "headerRow": "headerRow",
    "totalRow": "totalRow",
    "firstColumn": "firstColumn",
    "lastColumn": "lastColumn",
}
_INSIDE = {"horizontal": "insideH", "vertical": "insideV"}
#: The longest formula Excel takes.
_MAX_FORMULA = 8192


class _Theme:
    """A workbook's theme, and the colors cells take from it."""

    def __init__(
        self, part: bytes | None, slots: list[Any], palette: list[Any]
    ) -> None:
        self.slots = slots
        #: The workbook's numbered colors.
        self.palette = palette
        self.name = ""
        self.fonts: dict[str, str] = {}
        #: Its colors, by Office's names for them.
        self.colors: dict[str, str] = {}
        #: Whether a cell is in one of its colors or its heading font.
        self.used = False
        if not (part and slots):
            return
        root = fromstring(part)
        self.name = root.get("name") or ""
        for color in root.iterfind(f".//{_A}clrScheme/*"):
            given = next(iter(color), None)
            raw = "" if given is None else given.get("lastClr") or given.get("val")
            if hexed := _hex(f"FF{raw}"):
                self.colors[color.tag.removeprefix(_A)] = hexed
        for role, kind in (("heading", "majorFont"), ("body", "minorFont")):
            latin = root.find(f".//{_A}{kind}/{_A}latin")
            self.fonts[role] = "" if latin is None else latin.get("typeface") or ""

    def font(self, font: Any) -> str | None:
        """The font a cell's names: the theme's, where it is set in one of the
        theme's two, whatever name is saved beside it."""
        role = {"major": "heading", "minor": "body"}.get(
            getattr(font, "scheme", None) or ""
        )
        return self.fonts.get(role or "") or getattr(font, "name", None)

    def color(self, color: Any, *, default: str = "") -> str | None:
        """A cell's color as the grid keeps it: ``theme:<role>`` or a step of
        it, or its hex; ``None`` for none, for one with no literal color, and
        for the theme's own color ``default`` names, which is the page's."""
        if getattr(color, "type", None) == "indexed":
            known = color.indexed < len(self.palette)
            return _hex(self.palette[color.indexed]) if known else None
        if getattr(color, "type", None) != "theme":
            return _hex(getattr(color, "rgb", None))
        if not 0 <= color.theme < len(self.slots):
            return None
        office, role, steps = self.slots[color.theme]
        share = color.tint or 0.0
        # A theme with a color missing is none to keep a color of.
        whole = all(name in self.colors for name, _, _ in self.slots)
        if not whole or (office == default and not share):
            return None
        step = next((s for s, by in steps.items() if abs(by - share) < 0.01), None)
        if step or not share:
            self.used = True
            return f"theme:{role}-{step}" if step else f"theme:{role}"
        # Between the steps, it is the color it draws.
        own = self.colors[office]
        hue, light, saturation = colorsys.rgb_to_hls(
            *(int(own[i : i + 2], 16) / 255 for i in (1, 3, 5))
        )
        light = light + (1 - light) * share if share > 0 else light * (1 + share)
        drawn = colorsys.hls_to_rgb(hue, min(max(light, 0), 1), saturation)
        return "#" + "".join(f"{round(part * 255):02x}" for part in drawn)


def _sections(text: str) -> list[str]:
    """A number format's sections, split at the ``;`` outside its quoted
    text, escapes and brackets."""
    sections, start, index = [], 0, 0
    while index < len(text):
        char = text[index]
        if char == '"':
            end = text.find('"', index + 1)
            index = len(text) if end < 0 else end
        elif char == "[":
            end = text.find("]", index + 1)
            index = len(text) if end < 0 else end
        elif char == "\\":
            index += 1
        elif char == ";":
            sections.append(text[start:index])
            start = index + 1
        index += 1
    return [*sections, text[start:]]


#: What a number format section shows rather than formats: quoted text,
#: escaped and padded characters, and bracketed codes.
_SHOWN = re.compile(r'"[^"]*"?|\\.|[_*].|\[[^\]]*\]?')


def _currency_of(section: str) -> str | None:
    """The code of the currency a number format section shows, when it shows
    one: ``[$€-407]``, ``[$CHF]``, ``"$"`` or a bare ``$``."""
    named = re.search(r"\[\$([^\]-]+)", section)
    quoted = re.findall(r'"([^"]*)"', section)
    for candidate in (
        *([named.group(1).strip()] if named else []),
        *(text.strip() for text in quoted),
    ):
        if candidate in _CURRENCY_OF:
            return _CURRENCY_OF[candidate]
        if len(candidate) == 3 and candidate.isascii() and candidate.isalpha():
            return candidate.upper()
    bare = re.sub(r'"[^"]*"?|\[[^\]]*\]?', "", section)
    return next((code for symbol, code in _CURRENCY_OF.items() if symbol in bare), None)


def _format_of(number_format: Any) -> dict[str, Any] | None:
    """A number format as the grid's format object: the inverse of the
    renderer's ``_number_format``. One it has no name for is left plain."""
    if not isinstance(number_format, str) or number_format.lower() == "general":
        return None
    sections = _sections(number_format)
    head = _SHOWN.sub("", sections[0]).lower()
    if "y" in head or "d" in head:
        # Ordered as the parts are: year first, day first, or month first.
        first = next(char for char in head if char in "ymd")
        return {"type": "date", "pattern": {"y": "iso", "d": "eu"}.get(first, "us")}
    # A time, or no digits at all, is nothing the grid has a format for.
    if "h" in head or "s" in head or ("0" not in head and "#" not in head):
        return None
    fraction = re.match(r"[0#]*", head.split(".", 1)[1]) if "." in head else None
    decimals = min(len(fraction.group(0)) if fraction else 0, 10)
    if "%" in head:
        return {"type": "percent", "decimals": decimals}
    currency = _currency_of(sections[0])
    out: dict[str, Any] = {
        **(
            {"type": "currency", "currency": currency}
            if currency
            else {"type": "fixed"}
        ),
        "decimals": decimals,
        "grouping": "," in head.split(".", 1)[0],
    }
    if len(sections) > 1:
        red = "[red]" in sections[1].lower()
        parens = "(" in _SHOWN.sub("", sections[1])
        if red or parens:
            out["negatives"] = (
                "redParens" if red and parens else "red" if red else "parens"
            )
    return out


def _shows_time(number_format: Any) -> bool:
    """Whether a number format shows a time of day and no date: a clock, not
    a count of hours (``[h]:mm``)."""
    if not isinstance(number_format, str):
        return False
    section = _sections(number_format)[0].lower()
    head = _SHOWN.sub("", section)
    elapsed = any(code in section for code in ("[h", "[m", "[s"))
    return (
        not elapsed
        and ("h" in head or "s" in head)
        and not ("y" in head or "d" in head)
    )


def _clock(value: float) -> str:
    """The time of day a serial number holds, as text: ``18:00:00``."""
    seconds = round(value * 86400) % 86400
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"


def _look(
    cell: ReadOnlyCell, default_font: Any, theme: _Theme
) -> tuple[dict[str, Any] | None, str | None, bool]:
    """What a cell's style is to the grid: its entry in ``cellStyles`` (its
    look under ``style``, its number format under ``format``), ``None`` when
    it wears the default; whether it shows a ``"date"`` or a ``"time"`` of
    day; and whether it marks text as typed with a leading apostrophe. ``default_font`` is the
    workbook's own, which Excel writes on every cell, so a cell in it is in
    no font of its own."""
    style: dict[str, Any] = {}
    font = cell.font
    for key in ("bold", "italic", "underline", "strike"):
        if getattr(font, key, None):
            style[key] = True
    color = theme.color(font.color, default="dk1")
    # Excel writes the default text colour on every cell; carrying it over
    # would pin each one to black and defeat the theme.
    if color and color != "#000000":
        style["color"] = color
    default_size = getattr(default_font, "sz", None) or _DEFAULT_FONT_PT
    if isinstance(font.size, (int, float)) and abs(font.size - default_size) > 0.01:
        style["fontSize"] = round(font.size / _PX_TO_POINTS)
    if font.scheme == "major" and theme.fonts.get("heading"):
        style["fontFamily"] = "brand:heading"
        theme.used = True
    elif (name := theme.font(font)) and name != theme.font(default_font):
        style["fontFamily"] = name
    fill = cell.fill
    if getattr(fill, "fill_type", None) == "solid":
        # White is Excel's "no fill" as often as it is a choice of one.
        white = theme.colors.get("lt1") == "#ffffff"
        rgb = theme.color(fill.start_color, default="lt1" if white else "")
        if rgb and rgb != "#ffffff":
            style["fill"] = rgb
    alignment = cell.alignment
    if alignment.horizontal in _ALIGN:
        style["align"] = alignment.horizontal
    if alignment.vertical in _VALIGN:
        style["valign"] = _VALIGN[alignment.vertical]
    border = {}
    for edge in ("top", "right", "bottom", "left"):
        side = getattr(cell.border, edge, None)
        if side is not None and side.style:
            border[edge] = {
                "style": _LINES.get(side.style, side.style),
                # A line with no colour of its own is drawn in Excel's black.
                "color": theme.color(side.color) or "#000000",
            }
    if border:
        style["border"] = border
    number_format = _format_of(cell.number_format)
    entry = {
        **({"style": style} if style else {}),
        **({"format": number_format} if number_format else {}),
    }
    shows = (
        "date"
        if number_format and number_format["type"] == "date"
        else "time"
        if _shows_time(cell.number_format)
        else None
    )
    return entry or None, shows, bool(cell.style_array.quotePrefix)


def _table_parts(ws: ReadOnlyWorksheet) -> Iterator[Any]:
    """Each of a worksheet's tables, which a workbook read a row at a time
    leaves in parts of their own."""
    package = ws.parent._archive
    links = get_rels_path(ws._worksheet_path)
    if links not in package.NameToInfo:
        return
    for link in get_dependents(package, links):
        if link.Type.endswith("/table") and link.target in package.NameToInfo:
            yield fromstring(package.read(link.target))


def _own_look(workbook: Any, name: str | None, theme: _Theme) -> dict[str, Any] | None:
    """What a table style made in the workbook sets on each part of a table;
    ``None`` for one that isn't there, as Excel's own are not."""
    styles = getattr(workbook._table_styles, "tableStyle", None) or []
    style = next((style for style in styles if style.name == name), None)
    if style is None:
        return None
    kept = getattr(workbook._differential_styles, "styles", None) or []
    return {
        _TABLE_PARTS[element.type]: _part_look(kept[element.dxfId], theme)
        for element in style.tableStyleElement or ()
        if element.type in _TABLE_PARTS
        and element.dxfId is not None
        and element.dxfId < len(kept)
    }


def _part_look(drawn: Any, theme: _Theme) -> dict[str, Any]:
    """What a table style sets on one part of a table."""
    look: dict[str, Any] = {}
    font, fill, border = drawn.font, drawn.fill, drawn.border
    for key in ("bold", "italic", "underline", "strike"):
        if font is not None and getattr(font, key, None) not in (None, False, "none"):
            look[key] = True
    color = theme.color(font.color, default="dk1") if font is not None else None
    if color and color != "#000000":
        look["color"] = color
    if getattr(fill, "fill_type", "none") in (None, "solid"):
        # A table style's solid fill is its background; one never set is clear.
        for side in (fill.bgColor, fill.fgColor) if fill is not None else ():
            if getattr(side, "rgb", None) == "00000000":
                continue
            if color := theme.color(side):
                look["fill"] = color
                break
    sides = {}
    for edge in ("top", "right", "bottom", "left", "horizontal", "vertical"):
        side = getattr(border, edge, None)
        if side is not None and side.style and side.style != "none":
            sides[_INSIDE.get(edge, edge)] = {
                "style": _LINES.get(side.style, side.style),
                "color": theme.color(side.color) or "#000000",
            }
    if sides:
        look["border"] = sides
    return look


class _Table(NamedTuple):
    """Where a table is, in rows and columns from one."""

    sheet: str
    left: int
    top: int
    right: int
    bottom: int
    #: Its first and last row under the header and above the total.
    first: int
    last: int
    columns: dict[str, int]


#: A table's part as a formula names it, and the parts of a formula that may be
#: a name: a string and a quoted sheet are passed over whole. Every repeat takes
#: all it can and gives none back, so a formula is read once.
_ITEM = r"\[(?:'.|[^'\[\]])*+\]"
_SPECIFIER = rf"\[(?:\s*+{_ITEM}(?:\s*+[,:]\s*+{_ITEM})*+\s*+|(?:'.|[^'\[\]])*+)\]"
_NAMED = re.compile(
    r""""[^"]*+(?:""[^"]*+)*+"?|'[^']*+(?:''[^']*+)*+'?!?"""
    r"|(?<![\w.!$\\\]])(?P<name>[^\W\d][\w.\\?]*+)"
    rf"(?P<within>{_SPECIFIER})?+(?P<then>[(!])?+",
    re.DOTALL,
)
_ITEMS = re.compile(r"([,:]?)\s*+\[((?:'.|[^'\[\]])*+)\]", re.DOTALL)
#: What a name may stand for here: cells that stay put, a number or a text.
_FIXED = re.compile(
    r"(?:(?P<sheet>'(?:[^']|'')++'|[\w.]++)!)?"
    r"(?P<cells>\$[A-Z]{1,3}\$\d+(?::\$[A-Z]{1,3}\$\d+)?"
    r"|\$[A-Z]{1,3}:\$[A-Z]{1,3}|\$\d+:\$\d+)"
    r'''|-?\d+(?:\.\d+)?|"(?:[^"]|"")*+"'''
)


class _Names:
    """What a workbook's formulas name rather than point at: its defined names
    and its tables' columns, neither of which the grid has."""

    def __init__(self, workbook: Any) -> None:
        self.tables: dict[str, _Table] = {}
        #: By the sheet whose formulas alone see them, ``None`` for every one's.
        self.defined = {
            title: {name.lower(): named.value for name, named in names.items()}
            for title, names in (
                (None, workbook.defined_names),
                *((ws.title, ws.defined_names) for ws in workbook.worksheets),
            )
        }

    def add_table(self, sheet: str, part: Any, ref: tuple[int, int, int, int]) -> None:
        left, top, right, bottom = ref
        columns = part.iterfind(f"{_MAIN}tableColumns/{_MAIN}tableColumn")
        self.tables[(part.get("displayName") or "").lower()] = _Table(
            sheet,
            left,
            top,
            right,
            bottom,
            top + int(part.get("headerRowCount", "1")),
            bottom - int(part.get("totalsRowCount", "0")),
            {
                unescape(column.get("name") or "").lower(): left + index
                for index, column in enumerate(columns)
            },
        )

    def spell_out(self, sheets: list[dict[str, Any]]) -> None:
        """Each sheet's formulas with the cells their names stand for. A name
        for anything else is left as it is."""
        if not self.tables and not any(self.defined.values()):
            return
        for sheet in sheets:
            title = sheet["name"]
            for key, value in sheet["cells"].items():
                if not isinstance(value, str) or not value.startswith("="):
                    continue
                row = int(key.partition(":")[0]) + 1
                spelled = _NAMED.sub(partial(self._cells, title, row), value)
                if len(spelled) <= _MAX_FORMULA:
                    sheet["cells"][key] = spelled

    def _cells(self, sheet: str, row: int, part: re.Match[str]) -> str:
        """The cells a part of a formula on ``row`` of ``sheet`` names, or the
        part as it is."""
        name = (part["name"] or "").lower()
        value = None if part["within"] else self._defined(sheet, name)
        if not name or part["then"]:
            return part.group()
        # A name may stand for a table's cells too.
        named = (value and _NAMED.fullmatch(value)) or part
        if table := self.tables.get((named["name"] or "").lower()):
            cells = self._within(table, named["within"] or "[]", sheet, row)
            return cells or part.group()
        fixed = value and _FIXED.fullmatch(value)
        if not fixed:
            return part.group()
        on = (fixed["sheet"] or "").strip("'").replace("''", "'")
        return fixed["cells"] if on == sheet else fixed.group()

    def _defined(self, sheet: str, name: str) -> str | None:
        return self.defined.get(sheet, {}).get(name) or self.defined[None].get(name)

    def _within(self, table: _Table, within: str, sheet: str, row: int) -> str | None:
        """The cells a formula on ``row`` names in a table, ``Table[Column]`` or
        ``Table[[#Headers],[First]:[Last]]``; ``None`` where it has none."""
        inner = within[1:-1]
        items = _ITEMS.findall(inner) if inner.strip()[:1] == "[" else [("", inner)]
        rows: list[tuple[int, int]] = []
        columns: list[int] = []
        this_row = False
        for joined, item in items:
            if item.startswith("#"):
                this_row = this_row or item.lower() == "#this row"
                span = {
                    "#all": (table.top, table.bottom),
                    "#headers": (table.top, table.first - 1),
                    "#data": (table.first, table.last),
                    "#totals": (table.last + 1, table.bottom),
                    "#this row": (row, row),
                }.get(item.lower())
                if span is None or span[0] > span[1]:
                    return None
                rows.append(span)
            elif item:
                column = table.columns.get(re.sub(r"'(.)", r"\1", item).lower())
                if column is None or (columns and joined != ":"):
                    return None
                columns.append(column)
        top = min((first for first, _ in rows), default=table.first)
        bottom = max((last for _, last in rows), default=table.last)
        if top > bottom or (this_row and not table.first <= row <= table.last):
            return None
        left, right = (
            min(columns, default=table.left),
            max(columns, default=table.right),
        )
        # A row of its own moves with the formula; the rest stays put.
        fixed = "" if this_row else "$"
        first, last = (
            f"${get_column_letter(col)}{fixed}{line}"
            for col, line in ((left, top), (right, bottom))
        )
        prefix = "" if table.sheet == sheet else sheet_prefix(table.sheet)
        return f"{prefix}{first}" if first == last else f"{prefix}{first}:{last}"


def _table_style(name: str | None, theme: _Theme) -> str | None:
    """A table's style as the grid names it: one written by an export is under
    that name, and one of Excel's own is the nearest look in the same color.
    Another is left to the server, which drops a name it does not have."""
    own = _EXCEL_TABLE_STYLE.fullmatch(name or "")
    if own is None:
        if (name or "").rpartition("-")[2] in _TABLE_COLORS[1:]:
            theme.used = theme.used or "body" in theme.fonts
        return name
    number = int(own["number"]) - 1
    family, color = divmod(number, 7)
    looks = _TABLE_LOOKS[own["family"]]
    if family >= len(looks):
        return None
    if color and "body" in theme.fonts:
        theme.used = True
    return f"{looks[family]}-{_TABLE_COLORS[color]}"


def _xlsx_sheet(
    ws: ReadOnlyWorksheet,
    budget: int,
    rows: int,
    cols: int,
    look: Callable[[int], tuple[dict[str, Any] | None, str | None, bool]],
    days_behind: int,
    theme: _Theme,
    names: _Names,
) -> tuple[dict[str, Any], int]:
    """One worksheet, read a row at a time, and the budget it leaves."""
    found: dict[str, Any] = {}
    styles: dict[str, Any] = {}
    cached: dict[str, Any] = {}
    #: The last row a formula's results fill, by column: the file saves them as
    #: values, which would stand in the formula's way here.
    filled_to: dict[int, int] = {}
    bottom = right = -1
    with ws._get_source() as source:
        parser = _Cells(source, ws._shared_strings)
        for lines, (_, line) in enumerate(parser.parse(), start=1):
            if lines > rows:
                raise _TooLarge
            for cell in line:
                budget -= 1
                r, c = cell["row"] - 1, cell["column"] - 1
                if budget < 0 or r >= rows or c >= cols:
                    raise _TooLarge
                entry, shows, typed_as_text = look(cell["style_id"])
                value, kind = cell["value"], cell["data_type"]
                key = f"{r}:{c}"
                if kind == "f":
                    formula = value
                    if isinstance(value, ArrayFormula):
                        formula = value.text
                        _, _, last_col, last_row = range_boundaries(value.ref)
                        for col in range(c, min(last_col, cols)):
                            filled_to[col] = last_row - 1
                    result = cell["cached"]
                    if shows == "date" and type(result) in (int, float):
                        result += days_behind
                    if isinstance(formula, str) and formula != "=":
                        value = formula
                        if result is not None:
                            cached[key] = result
                    else:
                        # A data table's cells keep the results they showed.
                        value = result
                elif r <= filled_to.get(c, -1):
                    value = None
                elif isinstance(value, (date, time, timedelta)):
                    value = _serial(value)
                elif isinstance(value, str):
                    value = _text(value, typed_as_text=typed_as_text) if value else None
                elif shows == "date" and type(value) in (int, float):
                    value += days_behind
                elif shows == "time" and type(value) in (int, float):
                    # The grid has no format for a time of day: it is kept as
                    # the clock it showed.
                    value = _clock(value)
                if value is not None:
                    found[key] = value
                if entry is not None:
                    styles[key] = entry
                if value is not None or entry is not None:
                    bottom, right = max(bottom, r), max(right, c)

    columns: dict[str, Any] = {}
    for attrs in parser.column_dimensions.values():
        width = float(attrs.get("width") or 0)
        # A column's look and number format, which its cells show until they
        # have their own.
        worn = look(int(attrs["style"]))[0] if attrs.get("style") else None
        column = {
            **({"width": round(width * _PX_PER_WIDTH_UNIT)} if width else {}),
            **({"hidden": True} if attrs.get("hidden") in ("1", "true") else {}),
            **(worn or {}),
        }
        if column:
            # One ``<col>`` covers the columns from ``min`` to ``max``.
            first = int(attrs["min"])
            for index in range(first - 1, min(int(attrs.get("max", first)), cols)):
                columns[str(index)] = column
    heights: dict[str, Any] = {}
    for number, attrs in parser.row_dimensions.items():
        height = float(attrs.get("ht") or 0)
        # A row's look counts only where it says it has one; a row carries
        # no number format in the grid.
        worn = (
            look(int(attrs["s"]))[0]
            if attrs.get("customFormat") in ("1", "true") and attrs.get("s")
            else None
        )
        line = {
            **({"height": round(height / _PX_TO_POINTS)} if height else {}),
            **({"hidden": True} if attrs.get("hidden") in ("1", "true") else {}),
            **({"style": worn["style"]} if worn and "style" in worn else {}),
        }
        if line and 0 < int(number) <= rows:
            heights[str(int(number) - 1)] = line
    views = getattr(parser, "views", None)
    pane = views.sheetView[0].pane if views is not None and views.sheetView else None
    frozen = (
        {"rows": int(pane.ySplit or 0), "cols": int(pane.xSplit or 0)}
        if pane is not None and pane.state in ("frozen", "frozenSplit")
        else {"rows": 0, "cols": 0}
    )
    merges: dict[str, Any] = {}
    for block in parser.merged_cells.mergeCell if parser.merged_cells else ():
        budget -= 1
        if budget < 0:
            raise _TooLarge
        left, top, last_col, last_row = range_boundaries(block.ref)
        # One reaching past the grid, as across a whole row, isn't kept.
        if last_row > rows or last_col > cols:
            continue
        merges[f"{top - 1}:{left - 1}"] = {
            "rows": last_row - top + 1,
            "cols": last_col - left + 1,
        }
        bottom, right = max(bottom, last_row - 1), max(right, last_col - 1)
    tables: dict[str, Any] = {}
    for part in _table_parts(ws):
        budget -= 1
        if budget < 0:
            raise _TooLarge
        left, top, last_col, last_row = range_boundaries(part.get("ref"))
        if last_row > rows or last_col > cols:
            continue
        info = part.find(f"{_MAIN}tableStyleInfo")
        on = {} if info is None else info.attrib
        switches = {
            "headerRow": part.get("headerRowCount", "1") != "0",
            "totalRow": part.get("totalsRowCount", "0") != "0",
            "firstColumn": on.get("showFirstColumn") in ("1", "true"),
            "lastColumn": on.get("showLastColumn") in ("1", "true"),
            "rowStripes": on.get("showRowStripes") in ("1", "true"),
            "columnStripes": on.get("showColumnStripes") in ("1", "true"),
        }
        tables[f"t{len(tables) + 1}"] = {
            "cell": f"{top - 1}:{left - 1}",
            "rows": last_row - top + 1,
            "cols": last_col - left + 1,
            "style": _table_style(on.get("name"), theme),
            # For the server, which draws it on the cells of a style that
            # isn't the grid's.
            "look": _own_look(ws.parent, on.get("name"), theme),
            **{part: True for part, is_on in switches.items() if is_on},
        }
        bottom, right = max(bottom, last_row - 1), max(right, last_col - 1)
        names.add_table(ws.title, part, (left, top, last_col, last_row))
    sheet = {
        "name": ws.title,
        "hidden": ws.sheet_state != "visible",
        "cells": found,
        "cellStyles": styles,
        "cached": cached,
        "columns": columns,
        "rows": heights,
        "frozen": frozen,
        "merges": merges,
        "tables": tables,
        "extent": [
            max(bottom + 1, frozen["rows"] + 1),
            max(right + 1, frozen["cols"] + 1),
        ],
    }
    return sheet, budget


def _xlsx(
    path: str, budget: int, rows: int, cols: int, slots: list[Any]
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """The workbook's sheets, and its theme where a cell uses it."""
    workbook = load_workbook(path, read_only=True, keep_links=False)
    try:
        default_font = workbook._fonts[0] if workbook._fonts else None
        days_behind = _DAYS_FROM_1904 if workbook.epoch == MAC_EPOCH else 0
        theme = _Theme(workbook.loaded_theme, slots, list(workbook._colors))
        names = _Names(workbook)
        # Styles belong to the workbook, and most cells share a few of them.
        looks: dict[int, tuple[dict[str, Any] | None, str | None, bool]] = {}

        def look(style_id: int) -> tuple[dict[str, Any] | None, str | None, bool]:
            if style_id not in looks:
                cell = ReadOnlyCell(
                    workbook.worksheets[0], 1, 1, None, style_id=style_id
                )
                looks[style_id] = _look(cell, default_font, theme)
            return looks[style_id]

        sheets = []
        for ws in workbook.worksheets:
            sheet, budget = _xlsx_sheet(
                ws, budget, rows, cols, look, days_behind, theme, names
            )
            sheets.append(sheet)
        names.spell_out(sheets)
        if not theme.used:
            return sheets, None
        # A cell in no font of its own is in the workbook's, which may not be
        # its theme's.
        body = theme.font(default_font) or theme.fonts["body"]
        return sheets, {
            "name": theme.name,
            "colors": theme.colors,
            "fonts": {**theme.fonts, "body": body},
        }
    finally:
        workbook.close()


# ── XLS and ODS ──────────────────────────────────────────────────────────────


def _calamine(
    path: str, cells: int, rows: int, cols: int, scan: int
) -> list[dict[str, Any]]:
    formulas = (
        _ods_formulas(path, cells, rows, cols) if path.lower().endswith(".ods") else {}
    )
    workbook = CalamineWorkbook.from_path(path)
    try:
        budget = cells
        sheets = []
        for meta in workbook.sheets_metadata:
            # Charts, dialogs and macros hold no grid.
            if meta.typ != SheetTypeEnum.WorkSheet:
                continue
            sheet = workbook.get_sheet_by_name(meta.name)
            # The last filled cell, so the grid reaches it.
            bottom, right = sheet.end or (-1, -1)
            if bottom + 1 > rows or right + 1 > cols:
                raise _TooLarge
            scan -= sheet.height * sheet.width
            if scan < 0:
                raise _TooLarge
            # The filled area, from its first filled cell.
            top, left = sheet.start or (0, 0)
            found: dict[str, Any] = {}
            styles: dict[str, Any] = {}
            for r, row in enumerate(sheet.to_python(), start=top):
                for c, raw in enumerate(row, start=left):
                    value = _value(raw)
                    if value is not None:
                        found[f"{r}:{c}"] = value
                        if isinstance(raw, date):
                            styles[f"{r}:{c}"] = _DATE
            # A formula takes the place of the value it showed, keeping the
            # date format a date it showed was given, and one with no value
            # saved still widens the grid to reach it.
            for key, formula in formulas.get(meta.name, {}).items():
                if formula is None:
                    found.pop(key, None)
                    continue
                found[key] = formula
                r, c = (int(part) for part in key.split(":"))
                bottom, right = max(bottom, r), max(right, c)
            budget -= len(found)
            if budget < 0:
                raise _TooLarge
            sheets.append(
                {
                    "name": meta.name,
                    "hidden": meta.visible != SheetVisibleEnum.Visible,
                    "cells": found,
                    "cellStyles": styles,
                    "extent": [bottom + 1, right + 1],
                }
            )
        return sheets
    finally:
        workbook.close()


# ── Numbers ──────────────────────────────────────────────────────────────────
# numbers-parser reads the files Numbers writes now, with their formulas and
# formats; docling reads older ones too, as the text their cells show. Both are
# imported when a Numbers file comes, so other workbooks don't pay for them.

#: The most docling decompresses of an older file.
_NUMBERS_BYTES = 200 * 1024 * 1024
#: ``FormatStructArchive.decimal_places`` from which Numbers shows as many as a
#: number needs.
_AUTO_DECIMALS = 253
_NEGATIVES = {1: "red", 2: "parens", 3: "redParens"}
_NUMBERS_OPERATORS = {
    "add": "+",
    "sub": "-",
    "mul": "*",
    "div": "/",
    "power": "^",
    "concat": "&",
    "equals": "=",
    "not_equals": "<>",
    "less_than": "<",
    "less_than_or_equal": "<=",
    "greater_than": ">",
    "greater_than_or_equal": ">=",
}


class _Unwritable(Exception):
    """A formula the grid has no way to write."""


class _Line(str):
    """A reference to whole columns or rows, as text."""

    __slots__ = ()


def _numbers_reference(ref: Any, tables: dict[int, tuple[str, Any]]) -> str:
    """A reference (numbers-parser's ``CellRange``) as the grid writes it.
    ``tables`` holds each table's sheet name here and its model. Numbers leaves
    the header and footer out of a whole column or row, so one is written as
    the cells between them."""
    name, model = tables[ref.to_table_id]
    prefix = "" if ref.to_table_id == ref.from_table_id else sheet_prefix(name)
    top, bottom, left, right = ref.row_start, ref.row_end, ref.col_start, ref.col_end
    if (top is not None and top < 0) or (left is not None and left < 0):
        raise _Unwritable
    fixed = [
        "$" if on else ""
        for on in (
            ref.col_start_is_abs,
            ref.row_start_is_abs,
            ref.col_end_is_abs,
            ref.row_end_is_abs,
        )
    ]
    whole = top is None or left is None
    if top is None:
        top = model.number_of_header_rows
        bottom = model.number_of_rows - model.number_of_footer_rows - 1
        right = left if right is None else right
        fixed[1] = fixed[3] = "$"
    elif left is None:
        left = model.number_of_header_columns
        right = model.number_of_columns - 1
        bottom = top if bottom is None else bottom
        fixed[0] = fixed[2] = "$"
    first = f"{prefix}{fixed[0]}{_column_letters(left + 1)}{fixed[1]}{top + 1}"
    if bottom is None or right is None:
        return first
    if bottom < top or right < left:
        raise _Unwritable
    written = f"{first}:{fixed[2]}{_column_letters(right + 1)}{fixed[3]}{bottom + 1}"
    return _Line(written) if whole else written


def _write_numbers_formulas(tables: dict[int, tuple[str, Any]]) -> None:
    """Have numbers-parser spell formulas as the grid does: ``*`` for ``×``,
    and ``'Sheet-Table'!A1`` for ``Sheet::Table::A1`` or a header's name."""
    from numbers_parser.formula import Formula
    from numbers_parser.xrefs import CellRange

    def binary(operator: str) -> Callable[..., None]:
        def write(self: Any, *_: Any) -> None:
            right, left = self.popn(2)
            # Numbers takes a line's cell beside the formula here; the grid
            # takes its first.
            if isinstance(left, _Line) or isinstance(right, _Line):
                raise _Unwritable
            self.push(f"{left}{operator}{right}")

        return write

    def spell(self: Any, row: int, col: int, node: Any) -> None:
        ref = self._model.node_to_ref(self._table_id, row, col, node)
        self.push(_numbers_reference(ref, tables))

    def span(self: Any, _row: int, _col: int, _node: Any) -> None:
        end, start = self.popn(2)
        # The sheet is named once, by the first end.
        self.push(f"{start}:{end.rpartition('!')[2]}")

    def whole(self: Any) -> str:
        if any(isinstance(part, _Line) for part in self._stack):
            raise _Unwritable
        return "".join(self._stack)

    for name, operator in _NUMBERS_OPERATORS.items():
        setattr(Formula, name, binary(operator))
    Formula.xref = spell
    Formula.range = span
    Formula.__str__ = whole
    # It looks up every table's name for each reference, to spell it as Numbers
    # does; nothing here reads that.
    CellRange.__post_init__ = lambda self: None


def _numbers_formula(cell: Any) -> str | None:
    """A cell's formula as the grid writes it, or ``None`` for one it can't."""
    with warnings.catch_warnings():
        # How numbers-parser reports a part it doesn't know.
        warnings.simplefilter("error")
        try:
            formula = cell.formula
        except MemoryError:
            raise
        except Exception:
            return None
    return f"={formula}" if formula and "#REF!" not in formula else None


def _rgb(color: Any) -> str | None:
    """A Numbers colour as ``#rrggbb``; a gradient is its first."""
    if isinstance(color, list):
        color = color[0] if color else None
    return None if color is None else "#{:02x}{:02x}{:02x}".format(*color)


def _numbers_look(cell: Any, model: Any) -> dict[str, Any]:
    """A cell's entry in ``cellStyles``; empty when it wears the default."""
    style: dict[str, Any] = {
        key: True
        for key, on in (
            ("bold", model.cell_is_bold(cell)),
            ("italic", model.cell_is_italic(cell)),
            ("underline", model.cell_is_underline(cell)),
            ("strike", model.cell_is_strikethrough(cell)),
        )
        if on
    }
    # Black and white are what Numbers gives a cell nobody coloured.
    color, fill = (
        _rgb(model.cell_font_color(cell)),
        _rgb(model.cell_bg_color(cell)),
    )
    if color and color != "#000000":
        style["color"] = color
    if fill and fill != "#ffffff":
        style["fill"] = fill
    align = model.cell_alignment(cell).horizontal.name.lower()
    if align in _ALIGN:
        style["align"] = align
    number_format = _numbers_format(cell, model)
    return {
        **({"style": style} if style else {}),
        **({"format": number_format} if number_format else {}),
    }


def _numbers_format(cell: Any, model: Any) -> dict[str, Any] | None:
    """A cell's number format as the grid's; one it has none for is left
    plain."""
    from numbers_parser.constants import FormatType

    if isinstance(cell.value, datetime):
        return _format_of(
            model.table_format(cell._table_id, cell._date_format_id).date_time_format
            if cell._date_format_id is not None
            else ""
        ) or dict(_DATE["format"])
    key = cell._currency_format_id
    key = cell._num_format_id if key is None else key
    if key is None or not isinstance(cell.value, float):
        return None
    given = model.table_format(cell._table_id, key)
    auto = given.decimal_places >= _AUTO_DECIMALS
    decimals = min(given.decimal_places, 10)
    if given.format_type == FormatType.PERCENT:
        return {"type": "percent", "decimals": 0 if auto else decimals}
    if given.format_type == FormatType.CURRENCY and given.currency_code:
        out = {"type": "currency", "currency": given.currency_code}
        decimals = 2 if auto else decimals
    elif given.format_type == FormatType.DECIMAL and not auto:
        out = {"type": "fixed"}
    else:
        return None
    return {
        **out,
        "decimals": decimals,
        "grouping": given.show_thousands_separator,
        **(
            {"negatives": _NEGATIVES[given.negative_style]}
            if given.negative_style in _NEGATIVES
            else {}
        ),
    }


def _numbers_value(cell: Any) -> Any:
    """A cell's value as the grid holds one. A duration, or a time without a
    date, has no format there and is kept as the text it showed."""
    value = cell.value
    if isinstance(value, datetime) and cell._date_format_id is not None:
        shown = cell._model.table_format(cell._table_id, cell._date_format_id)
        pattern = shown.date_time_format.lower()
        if pattern and "y" not in pattern and "d" not in pattern:
            return cell.formatted_value
    if isinstance(value, timedelta):
        return cell.formatted_value
    return _value(value)


def _numbers_names(sheets: list[tuple[str, list[str]]]) -> list[str]:
    """What each table is called as a sheet: its sheet's name when it is the
    only one there, else both, as Numbers names them in an Excel export."""
    return [
        sheet if len(tables) == 1 else f"{sheet}-{table}"
        for sheet, tables in sheets
        for table in tables
    ]


def _numbers(
    path: str, budget: int, rows: int, cols: int, scan: int
) -> list[dict[str, Any]]:
    from numbers_parser import Document, UnsupportedError
    from numbers_parser.exceptions import FileFormatError

    with zipfile.ZipFile(path) as package:
        if any(name.startswith("index.xml") for name in package.namelist()):
            return _numbers_text(package, budget, rows, cols)
        try:
            with warnings.catch_warnings():
                # A version it hasn't seen is still read.
                warnings.simplefilter("ignore")
                document = Document(path)
        except UnsupportedError, FileFormatError:
            return _numbers_text(package, budget, rows, cols)
    placed = [
        (sheet.name, sorted(sheet.tables, key=lambda table: table.coordinates[::-1]))
        for sheet in document.sheets
    ]
    names = _numbers_names([(name, [t.name for t in ts]) for name, ts in placed])
    tables = [table for _, on_sheet in placed for table in on_sheet]
    model = document._model
    archives = {table._table_id: model.objects[table._table_id] for table in tables}
    _write_numbers_formulas(
        {
            table._table_id: (name, archives[table._table_id])
            for name, table in zip(names, tables, strict=True)
        }
    )
    # Styles are a table's, and most of its cells share a few of them.
    looks: dict[tuple[Any, ...], dict[str, Any]] = {}
    sheets = []
    for name, table in zip(names, tables, strict=True):
        archive = archives[table._table_id]
        footer = table.num_rows - archive.number_of_footer_rows
        scan -= table.num_rows * table.num_cols
        if table.num_rows > rows or table.num_cols > cols or scan < 0:
            raise _TooLarge
        found: dict[str, Any] = {}
        styles: dict[str, Any] = {}
        cached: dict[str, Any] = {}
        merges: dict[str, Any] = {}
        for line in table.iter_rows():
            for cell in line:
                # Covered by a merged one.
                if cell.size is None:
                    continue
                key = f"{cell.row}:{cell.col}"
                if cell.is_merged:
                    merges[key] = {"rows": cell.size[0], "cols": cell.size[1]}
                value = _numbers_value(cell)
                formula = _numbers_formula(cell) if cell.is_formula else None
                if formula is not None:
                    found[key] = formula
                    if value is not None:
                        cached[key] = value
                elif value is not None:
                    found[key] = value
                if value is not None or cell._cell_style_id is not None:
                    worn = (
                        table._table_id,
                        cell._text_style_id,
                        cell._cell_style_id,
                        cell.row < archive.number_of_header_rows,
                        cell.col < archive.number_of_header_columns,
                        cell.row >= footer,
                        type(value),
                        cell._date_format_id,
                        cell._currency_format_id,
                        cell._num_format_id,
                    )
                    if worn not in looks:
                        looks[worn] = _numbers_look(cell, model)
                    if looks[worn]:
                        styles[key] = looks[worn]
                budget -= key in found or key in styles
                if budget < 0:
                    raise _TooLarge
        sheets.append(
            {
                "name": name,
                "hidden": False,
                "cells": found,
                "cellStyles": styles,
                "cached": cached,
                "columns": {
                    str(col): {"width": round(table.col_width(col) / _PX_TO_POINTS)}
                    for col in range(table.num_cols)
                },
                "frozen": {
                    "rows": archive.number_of_header_rows
                    if archive.header_rows_frozen
                    else 0,
                    "cols": archive.number_of_header_columns
                    if archive.header_columns_frozen
                    else 0,
                },
                "merges": merges,
                "extent": [table.num_rows, table.num_cols],
            }
        )
    return sheets


def _numbers_text(
    package: zipfile.ZipFile, budget: int, rows: int, cols: int
) -> list[dict[str, Any]]:
    """An older Numbers file's tables, each cell as the text it shows."""
    from docling.backend.iwork import numbers_iwa, numbers_xml

    index = next((n for n in package.namelist() if n.startswith("index.xml")), None)
    read = (
        numbers_iwa.read_content(
            package, package.infolist(), _NUMBERS_BYTES, _NUMBERS_BYTES, ""
        )
        if index is None
        else numbers_xml.read_content(
            package, index, _NUMBERS_BYTES, _NUMBERS_BYTES, ""
        )
    )
    names = _numbers_names([(s.name, [t.name for t in s.tables]) for s in read])
    sheets = []
    for name, table in zip(names, (t for s in read for t in s.tables), strict=True):
        budget -= len(table.cells)
        if table.num_rows > rows or table.num_cols > cols or budget < 0:
            raise _TooLarge
        sheets.append(
            {
                "name": name,
                "hidden": False,
                "text": True,
                "cells": {f"{c.row}:{c.col}": c.text for c in table.cells if c.text},
                "frozen": {"rows": table.header_rows, "cols": table.header_cols},
                "merges": {
                    f"{c.row}:{c.col}": {"rows": 1, "cols": c.col_span}
                    for c in table.cells
                    if c.col_span > 1
                },
                "extent": [table.num_rows, table.num_cols],
            }
        )
    return sheets


# ── the workbook ─────────────────────────────────────────────────────────────


def answer(
    request: dict[str, Any], cells: int, rows: int, cols: int, scan: int
) -> dict[str, Any]:
    """The sheets a workbook holds, or why it can't be read."""
    path, theme = request["path"], None
    try:
        if path.lower().endswith((".xlsx", ".xlsm")):
            sheets, theme = _xlsx(
                path, cells, rows, cols, request.get("theme_slots") or []
            )
        elif path.lower().endswith(".numbers"):
            sheets = _numbers(path, cells, rows, cols, scan)
        else:
            sheets = _calamine(path, cells, rows, cols, scan)
    except _TooLarge:
        return {"too_large": True}
    except MemoryError:
        return {"too_large": True, "replace": True}
    except Exception as error:  # every read failure is one answer
        return {"error": str(error) or type(error).__name__}
    return {"sheets": sheets, **({"theme": theme} if theme else {})}


def start(arguments: list[str]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Set the process's bounds, and answer requests within them."""
    cells, rows, cols, scan, address_space = (int(value) for value in arguments)
    # A sheet's cells are read as they come (``_xlsx_sheet``). openpyxl would
    # otherwise look ahead for the size of each sheet, which, for one that
    # does not state its size up front, reads the whole sheet first.
    ReadOnlyWorksheet._get_size = lambda self: None
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (address_space, address_space))
    except ImportError, ValueError, OSError:
        pass
    return lambda request: answer(request, cells, rows, cols, scan)
