"""Reading a workbook, in a worker process, for :mod:`worker_host`.

The host loads this module by path and calls :func:`start` with ``<cells>
<rows> <cols> <scan> <address space bytes>``; this imports the standard library,
openpyxl, python-calamine and defusedxml, for a Numbers file numbers-parser and
docling, and nothing of Initiative.

A request is ``{"path", "theme_slots"}``: an ``.xlsx``/``.xlsm``, ``.xls``, ``.ods`` or
``.numbers`` workbook on disk. The answer is ``{"sheets": [...]}``, each sheet in the shape a
spreadsheet file holds one (``name``, ``hidden``, ``cells`` keyed ``"row:col"``
from zero, ``cellStyles``, and for an ``.xlsx`` or ``.numbers`` its ``cached`` formula results,
``columns``, ``rows``, ``frozen`` panes, ``merges``, ``tables``, ``filterPanels`` and ``dataBars``) with ``extent``, the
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
a cell uses it (:class:`_Theme`), as do the table styles made in the workbook
that its tables wear, by name, as ``table_styles``. A sheet marked ``"text": true`` holds every cell as the
text it showed. The process's address space is bounded where the platform allows it;
a read that runs out of memory is answered as too large, with ``"replace":
true``, and the worker exits.
"""

from __future__ import annotations

import colorsys
import re
import struct
import warnings
import zipfile
from collections.abc import Callable, Iterator
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import cache, partial
from itertools import accumulate, product
from typing import Any, NamedTuple

from defusedxml.ElementTree import fromstring, iterparse
from openpyxl import load_workbook
from openpyxl.cell.read_only import ReadOnlyCell
from openpyxl.packaging.relationship import get_dependents, get_rels_path
from openpyxl.utils.cell import get_column_letter, range_boundaries
from openpyxl.utils.datetime import MAC_EPOCH, from_excel, to_excel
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

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        #: The cells, as the file writes them, whose data bars are one color.
        self.solid_bars: set[frozenset[str]] = set()

    def parse_extensions(self, element: Any) -> None:
        for block in element.iter(f"{_X14}conditionalFormatting"):
            if block.find(f"{_X14}cfRule/{_X14}dataBar[@gradient='0']") is not None:
                cells = block.findtext(f"{_XM}sqref") or ""
                self.solid_bars.add(frozenset(cells.split()))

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
#: Those of what Excel added to them since.
_X14 = "{http://schemas.microsoft.com/office/spreadsheetml/2009/9/main}"
_X15 = "{http://schemas.microsoft.com/office/spreadsheetml/2010/11/main}"
_XM = "{http://schemas.microsoft.com/office/excel/2006/main}"
#: A drawing on a sheet, and the filter panel one may hold.
_XDR = "{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}"
_SLICER = "{http://schemas.microsoft.com/office/drawing/2010/slicer}slicer"
#: How far into a row or column, in EMUs, a drawing reaches to be in it.
_MIN_OVERLAP = 50_000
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
    "secondColumnStripe": "columnStripe2",
    "firstRowStripe": "rowStripe",
    "secondRowStripe": "rowStripe2",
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


def _linked(ws: ReadOnlyWorksheet, kind: str) -> Iterator[Any]:
    """Each of a worksheet's parts of a ``kind``, such as its tables, which a
    workbook read a row at a time leaves unread."""
    package = ws.parent._archive
    links = get_rels_path(ws._worksheet_path)
    if links not in package.NameToInfo:
        return
    for link in get_dependents(package, links):
        if link.Type.endswith(f"/{kind}") and link.target in package.NameToInfo:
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
        _TABLE_PARTS[element.type]: {
            **_part_look(kept[element.dxfId], theme),
            **({"size": element.size} if element.size else {}),
        }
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
    #: Whether the grid's formulas can name it: one without a header row has
    #: column names nobody sees.
    named: bool


#: A table's part as a formula names it, and the parts of a formula that may be
#: a name: a string and a quoted sheet are passed over whole. Every repeat takes
#: all it can and gives none back, so a formula is read once.
_ITEM = r"\[(?:'.|[^'\[\]])*+\]"
_SPECIFIER = rf"\[(?:\s*+@?{_ITEM}(?:\s*+[,:]\s*+{_ITEM})*+\s*+|(?:'.|[^'\[\]])*+)\]"
_NAMED = re.compile(
    r""""[^"]*+(?:""[^"]*+)*+"?"""
    r"""|(?:(?P<sheet>'[^']*+(?:''[^']*+)*+'|(?<![\w.!$\\\]])[\w.]++)!)?+"""
    r"(?(sheet)|(?<![\w.!$\\\]]))(?P<name>[^\W\d][\w.\\?]*+)"
    rf"(?P<within>{_SPECIFIER})?+(?P<then>[(!])?+"
    r"""|'[^']*+(?:''[^']*+)*+'?!?""",
    re.DOTALL,
)
#: A table's own row as a file writes it, which a formula shows as ``[@Amount]``.
_THIS_ROW = re.compile(
    rf"\[\[#This Row\](?:\s*+,\s*+(?P<columns>{_ITEM}(?:\s*+:\s*+{_ITEM})?+))?+\s*+\]",
    re.DOTALL | re.IGNORECASE,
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
    """What a workbook's formulas name rather than point at: its defined names,
    which the grid has none of, and its tables' columns."""

    def __init__(self, workbook: Any) -> None:
        self.tables: dict[str, _Table] = {}
        #: By the sheet whose formulas alone see them, ``None`` for every one's.
        self.defined = {
            title and title.lower(): {
                name.lower(): named.value for name, named in names.items()
            }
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
            part.get("headerRowCount", "1") != "0",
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
        scope = (part["sheet"] or sheet).strip("'").replace("''", "'")
        value = None if part["within"] else self._defined(scope, name)
        if not name or part["then"] or _is_column(part):
            return part.group()
        # A name may stand for a table's cells too.
        named = (value and _NAMED.fullmatch(value)) or part
        if table := self.tables.get((named["name"] or "").lower()):
            if table.named:
                return _THIS_ROW.sub(_this_row, named.group())
            cells = self._within(table, named["within"] or "[]", sheet, row)
            return cells or part.group()
        fixed = value and _FIXED.fullmatch(value)
        if not fixed:
            return part.group()
        on = (fixed["sheet"] or "").strip("'").replace("''", "'")
        return fixed["cells"] if on == sheet else fixed.group()

    def _defined(self, sheet: str, name: str) -> str | None:
        own = self.defined.get(sheet.lower(), {})
        return own.get(name) or self.defined[None].get(name)

    def _within(self, table: _Table, within: str, sheet: str, row: int) -> str | None:
        """The cells a formula on ``row`` names in a table, ``Table[Column]`` or
        ``Table[[#Headers],[First]:[Last]]``; ``None`` where it has none."""
        inner = within[1:-1].strip()
        this_row = inner.startswith("@")
        inner = inner.removeprefix("@")
        items = _ITEMS.findall(inner) if inner.startswith("[") else [("", inner)]
        rows = [(row, row)] if this_row else []
        columns: list[int] = []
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


def _is_column(part: re.Match[str]) -> bool:
    """Whether a name is a side of ``A:A``, which is a column before it is one
    of the workbook's names."""
    beside = (
        part.string[part.end() : part.end() + 1],
        part.string[part.start() - 1 : part.start()],
    )
    name = part["name"]
    return (
        ":" in beside
        and len(name) <= 3
        and name.isascii()
        and name.isalpha()
        and name.upper().rjust(3) <= "XFD"
    )


def _this_row(match: re.Match[str]) -> str:
    columns = match["columns"] or ""
    plain = re.fullmatch(r"\[(\w+)\]", columns)
    return f"[@{plain[1] if plain else columns}]"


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


#: Excel's conditions on a column by what the grid calls each: those on a
#: number or a date.
FILTER_COMPARISONS = {
    "greaterThan": "greater",
    "greaterThanOrEqual": "greaterOrEqual",
    "lessThan": "less",
    "lessThanOrEqual": "lessOrEqual",
}
#: And those on text, by what stands before and after it.
FILTER_TEXTS = {
    ("equal", "", ""): "equals",
    ("equal", "", "*"): "beginsWith",
    ("equal", "*", ""): "endsWith",
    ("equal", "*", "*"): "contains",
    ("notEqual", "", ""): "notEquals",
    ("notEqual", "*", "*"): "notContains",
}


def _condition(custom: Any) -> dict[str, Any] | None:
    """One of Excel's conditions on a column, ``None`` for one the grid has
    no test for."""
    operator, value = custom.get("operator", "equal"), custom.get("val") or ""
    if test := FILTER_COMPARISONS.get(operator):
        try:
            return {"test": test, "value": _number(float(value))}
        except ValueError:
            return {"test": test, "value": value}
    # ``*`` is any text, and ``~*`` an asterisk.
    parts = re.fullmatch(r"(\*?)((?:~.|[^*?~])*+)(\*?)", value, re.DOTALL)
    test = parts and FILTER_TEXTS.get((operator, parts[1], parts[3]))
    if not test or not parts[2].strip():
        return None
    return {"test": test, "value": re.sub(r"~(.)", r"\1", parts[2], flags=re.DOTALL)}


def _in_group(value: Any, group: Any) -> bool:
    """Whether a date is in the year, month or day a filter lists."""
    if type(value) not in (int, float) or not 0 <= value < 2_958_466:
        return False
    when = from_excel(value)
    return all(
        getattr(when, part, None) == int(group.get(part))
        for part in ("year", "month", "day", "hour", "minute", "second")
        if group.get(part)
    )


def _filters(
    auto: Any,
    body: tuple[int, int],
    left: int,
    shown: Callable[[int, int], Any],
    heights: dict[str, Any],
    days_behind: int,
) -> dict[str, Any]:
    """What an ``autoFilter`` shows of a table whose rows are those of ``body``,
    by column. A file keeps what it filters by as the text a cell shows, and
    some kinds the grid has no name for: each is the values of the rows it
    left showing, which are then hidden by the filter alone."""
    rows = range(body[0], body[1] + 1)
    hidden = {row for row in rows if heights.get(str(row), {}).get("hidden")}
    out: dict[str, Any] = {}
    for column in auto.iter():
        if not column.tag.endswith("filterColumn"):
            continue
        at = int(column.get("colId"))
        kinds = {kind.tag.rpartition("}")[2]: kind for kind in column}
        custom = kinds.get("customFilters")
        conditions = [_condition(each) for each in custom] if custom is not None else []
        if conditions and all(conditions) and not days_behind:
            out[str(at)] = {
                "conditions": conditions,
                **(
                    {"any": True}
                    if len(conditions) > 1 and custom.get("and") not in ("1", "true")
                    else {}
                ),
            }
            continue
        if not kinds:
            continue
        listed = list(kinds.get("filters", ()))
        texts = {(each.get("val") or "").lower() for each in listed} - {""}
        groups = [each for each in listed if each.tag.endswith("dateGroupItem")]
        values: dict[Any, None] = {}
        blanks = False
        for row in rows:
            value = shown(row, left + at)
            # A row another column hides is one this column's list may show.
            if row in hidden and not (
                str(value).lower() in texts
                or any(_in_group(value, group) for group in groups)
            ):
                continue
            if value in (None, ""):
                blanks = True
            else:
                values[value] = None
        filters = kinds.get("filters")
        blanks = blanks or (
            filters is not None and filters.get("blank") in ("1", "true")
        )
        out[str(at)] = {
            "values": list(values),
            **({"blanks": True} if blanks else {}),
        }
    if out:
        for row in hidden:
            heights[str(row)].pop("hidden")
    return out


def _data_bars(
    parser: _Cells, theme: _Theme, rows: int, cols: int
) -> Iterator[dict[str, Any]]:
    """The bars drawn across a sheet's cells, blank ones too, in the ``rows``
    and ``cols`` a sheet can have here. An end set by a formula or a share of the values is the
    lowest or highest of them."""
    for block in parser.formatting:
        for rule in block.rules:
            color = rule.dataBar and theme.color(rule.dataBar.color)
            if not color:
                continue
            areas = frozenset(str(area.coord) for area in block.sqref.ranges)
            ends = {}
            for end, given in zip(("min", "max"), rule.dataBar.cfvo, strict=False):
                if given.type == "num" and isinstance(given.val, (int, float)):
                    ends[end] = given.val
            for area in block.sqref.ranges:
                last_row, last_col = min(area.max_row, rows), min(area.max_col, cols)
                if area.min_row > last_row or area.min_col > last_col:
                    continue
                yield {
                    "cell": f"{area.min_row - 1}:{area.min_col - 1}",
                    "rows": last_row - area.min_row + 1,
                    "cols": last_col - area.min_col + 1,
                    "color": color,
                    **({} if areas in parser.solid_bars else {"gradient": True}),
                    **ends,
                }


def _filter_panels(
    ws: ReadOnlyWorksheet, tables: dict[str, tuple[str, list[Any]]]
) -> Iterator[dict[str, Any]]:
    """Excel's slicers on a sheet: a box of buttons for a column of one of its
    ``tables``, given by the number a slicer knows each by. What a slicer
    filters is in a part of its own, its cache."""
    slicers = {
        slicer.get("name"): slicer
        for part in _linked(ws, "slicer")
        for slicer in part.iter(f"{_X14}slicer")
    }
    if not slicers:
        return
    package = ws.parent._archive
    caches = {}
    for name in package.namelist():
        if name.startswith("xl/slicerCaches/") and name.endswith(".xml"):
            part = fromstring(package.read(name))
            caches[part.get("name")] = part.find(f".//{_X15}tableSlicerCache")
    for drawing in _linked(ws, "drawing"):
        for anchor in drawing.iter(f"{_XDR}twoCellAnchor"):
            held = anchor.find(f".//{_SLICER}")
            slicer = None if held is None else slicers.get(held.get("name"))
            cache = None if slicer is None else caches.get(slicer.get("cache"))
            # One with no such cache filters a pivot table.
            key, columns = tables.get(
                "" if cache is None else cache.get("tableId"), ("", [])
            )
            ids = [column.get("id") for column in columns]
            if not key or cache.get("column") not in ids:
                continue
            (top, left), (bottom, right) = (
                [
                    int(anchor.findtext(f"{_XDR}{end}/{_XDR}{line}") or 0)
                    - (
                        end == "to"
                        and int(anchor.findtext(f"{_XDR}{end}/{_XDR}{line}Off") or 0)
                        < _MIN_OVERLAP
                    )
                    for line in ("row", "col")
                ]
                for end in ("from", "to")
            )
            column = ids.index(cache.get("column"))
            title = slicer.get("caption") or ""
            own = unescape(columns[column].get("name") or "")
            yield {
                "cell": f"{top}:{left}",
                "rows": max(bottom - top + 1, 1),
                "cols": max(right - left + 1, 1),
                "table": key,
                "column": column,
                **({"title": title} if title.lower() != own.lower() else {}),
            }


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

    def shown(row: int, col: int) -> Any:
        key = f"{row}:{col}"
        value = cached.get(key, found.get(key))
        return value.removeprefix("'") if isinstance(value, str) else value

    def filtered(
        auto: Any, ref: tuple[int, int, int, int], total: bool
    ) -> dict[str, Any]:
        """A table's filter buttons, and what they filter by."""
        left, top, _, last_row = ref
        body = top, last_row - 1 - total
        kept = _filters(auto, body, left - 1, shown, heights, days_behind)
        return {"filterButtons": True, **({"filters": kept} if kept else {})}

    tables: dict[str, Any] = {}
    #: A table's key and columns, by the number its slicers know it by.
    numbered: dict[str, tuple[str, list[Any]]] = {}
    for part in _linked(ws, "table"):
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
        auto = part.find(f"{_MAIN}autoFilter")
        key = f"t{len(tables) + 1}"
        numbered[part.get("id")] = (
            key,
            part.findall(f"{_MAIN}tableColumns/{_MAIN}tableColumn"),
        )
        ref = (left, top, last_col, last_row)
        tables[key] = {
            "cell": f"{top - 1}:{left - 1}",
            "rows": last_row - top + 1,
            "cols": last_col - left + 1,
            "name": part.get("displayName"),
            "style": _table_style(on.get("name"), theme),
            **{part: True for part, is_on in switches.items() if is_on},
            **(
                filtered(auto, ref, switches["totalRow"])
                if auto is not None and switches["headerRow"]
                else {}
            ),
        }
        bottom, right = max(bottom, last_row - 1), max(right, last_col - 1)
        names.add_table(ws.title, part, ref)
    # Filters on a block of cells that is no table in the file are a table with
    # no look here.
    own = getattr(parser, "auto_filter", None)
    if own is not None and own.ref:
        ref = range_boundaries(own.ref)
        left, top, last_col, last_row = ref
        if top < last_row <= rows and last_col <= cols:
            tables[f"t{len(tables) + 1}"] = {
                "cell": f"{top - 1}:{left - 1}",
                "rows": last_row - top + 1,
                "cols": last_col - left + 1,
                "headerRow": True,
                **filtered(own.to_tree(), ref, False),
            }
    panels: dict[str, Any] = {}
    for panel in _filter_panels(ws, numbered):
        if "headerRow" not in tables[panel["table"]]:
            continue
        panels[f"p{len(panels) + 1}"] = panel
        tables[panel["table"]]["filterButtons"] = True
        top, left = (int(at) for at in panel["cell"].split(":"))
        if top + panel["rows"] <= rows and left + panel["cols"] <= cols:
            bottom = max(bottom, top + panel["rows"] - 1)
            right = max(right, left + panel["cols"] - 1)
    bars: dict[str, Any] = {}
    for bar in _data_bars(parser, theme, rows, cols):
        budget -= 1
        if budget < 0:
            raise _TooLarge
        bars[f"b{len(bars) + 1}"] = bar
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
        "filterPanels": panels,
        "dataBars": bars,
        "extent": [
            max(bottom + 1, frozen["rows"] + 1),
            max(right + 1, frozen["cols"] + 1),
        ],
    }
    return sheet, budget


def _xlsx(
    path: str, budget: int, rows: int, cols: int, slots: list[Any]
) -> dict[str, Any]:
    """The workbook's sheets, the table styles made in it that they use, and
    its theme where a cell uses it."""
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
        worn = {
            table.get("style") for sheet in sheets for table in sheet["tables"].values()
        }
        read = {
            "sheets": sheets,
            "table_styles": {
                name: look
                for name in sorted(worn - {None})
                if (look := _own_look(workbook, name, theme)) is not None
            },
        }
        if not theme.used:
            return read
        # A cell in no font of its own is in the workbook's, which may not be
        # its theme's.
        body = theme.font(default_font) or theme.fonts["body"]
        return {
            **read,
            "theme": {
                "name": theme.name,
                "colors": theme.colors,
                "fonts": {**theme.fonts, "body": body},
            },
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
# numbers-parser reads the files Numbers has written since 2013, with their
# formulas and formats; docling reads older ones, and any it can't, as the text
# their cells show. Both are imported when a Numbers file comes, so other
# workbooks don't pay for them.

#: The most docling decompresses of an older file.
_NUMBERS_BYTES = 200 * 1024 * 1024
#: ``FormatStructArchive.decimal_places`` from which Numbers shows as many as a
#: number needs.
_AUTO_DECIMALS = 253
#: The fonts and sizes in points its templates give text nobody set.
_NUMBERS_FONTS = ("Helvetica", "Helvetica Neue")
_NUMBERS_FONT_PTS = (0, 10, 11)
_NUMBERS_LINES = {"dashes": "dashed", "dots": "dotted"}
#: The most empty cells a workbook's lines and stripes are drawn on.
_MAX_DRAWN = 200_000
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


#: A cell as Numbers stored one until 2017: after twelve bytes, each of these
#: its flags say it has, in this order, with the flag of the field it is now.
#: What a format is for depends on the cell, and a comment or a warning is not
#: read.
_OLD_CELL = (
    (0x2, 4, 0x20),  # its cell style
    (0x80, 4, 0x40),  # its text style
    (0x400, 4, 0x80),  # its conditional style, and the rule of it that applies
    (0x800, 4, 0x100),
    (0x4, 4, None),  # its format
    (0x8, 4, 0x200),  # its formula, and the error that gives
    (0x100, 4, 0x800),
    (0x200, 4, 0x10),  # its rich text
    (0x1000, 4, 0),  # its comment
    (0x2000, 4, 0),  # its import warning
    (0x10, 4, 0x8),  # its string
    (0x20, 8, 0x2),  # its number
    (0x40, 8, 0x4),  # its date
)
#: The flag of the format a cell has now, by the cell's type.
_CELL_FORMATS = {2: 0x2000, 5: 0x8000, 7: 0x10000, 3: 0x20000, 6: 0x40000}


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
    family, size = model.cell_font_family(cell), model.cell_font_size(cell)
    if family and family not in _NUMBERS_FONTS:
        style["fontFamily"] = family
    if size not in _NUMBERS_FONT_PTS:
        style["fontSize"] = round(size / _PX_TO_POINTS)
    alignment = model.cell_alignment(cell)
    align, valign = (
        alignment.horizontal.name.lower(),
        alignment.vertical.name.lower(),
    )
    if align in _ALIGN:
        style["align"] = align
    # The top is where Numbers puts a cell's words unless told otherwise.
    if valign != "top":
        style["valign"] = valign
    number_format = _numbers_format(cell, model)
    return {
        **({"style": style} if style else {}),
        **({"format": number_format} if number_format else {}),
    }


def _numbers_border(cell: Any) -> dict[str, Any]:
    """The lines drawn round a cell."""
    border = {}
    for edge in ("top", "right", "bottom", "left"):
        line = getattr(cell.border, edge)
        kind = line.style.name.lower() if line is not None else "none"
        if kind != "none" and line.width > 0:
            solid = (
                "thin" if line.width < 2 else "medium" if line.width < 3 else "thick"
            )
            border[edge] = {
                "style": _NUMBERS_LINES.get(kind, solid),
                "color": _rgb(line.color),
            }
    return border


def _numbers_stripe(archive: Any, model: Any) -> str | None:
    """The color a table gives every other row under its header."""
    from numbers_parser.model import rgb

    banded = fill = None
    named, followed = archive.table_style.identifier, set()
    while named in model.objects and named not in followed:
        followed.add(named)
        style = model.objects[named]
        says = style.table_properties
        if banded is None and says.HasField("banded_rows"):
            banded = says.banded_rows
        if fill is None and says.HasField("banded_fill"):
            fill = says.banded_fill
        named = style.super.parent.identifier
    if not banded or fill is None or not fill.HasField("color"):
        return None
    color = _rgb(rgb(fill.color))
    return None if color == "#ffffff" else color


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


def _current_cell(old: bytes) -> bytes:
    """A cell stored as Numbers did until 2017, as it stores one now."""
    if old[0] != 4:
        raise ValueError("unknown cell storage")
    kind, flags = old[1], int.from_bytes(old[4:8], "little")
    fields: dict[int, bytes] = {}
    at = 12
    for flag, size, now in _OLD_CELL:
        if not flags & flag:
            continue
        if at + size > len(old):
            raise ValueError("cell cut short")
        now = _CELL_FORMATS.get(kind, 0) if now is None else now
        fields[now] = old[at : at + size]
        at += size
    fields.pop(0, None)
    if kind == 2 and 0x2 in fields:
        # A number is kept in decimal now: its digits and their exponent.
        (number,) = struct.unpack("<d", fields.pop(0x2))
        sign, digits, exponent = Decimal(repr(number)).as_tuple()
        decimal = int("".join(map(str, digits))) | (int(exponent) + 6176) << 113
        fields[0x1] = (decimal | sign << 127).to_bytes(16, "little")
    return (
        bytes((5, kind, 0, 0, 0, 0, 0, 0))
        + sum(fields).to_bytes(4, "little")
        + b"".join(held for _, held in sorted(fields.items()))
    )


def _current_merge(nodes: Any) -> None:
    """Write a merged block that names its first and last cell, as files saved
    until 2017 do, as the one range numbers-parser looks for."""
    from numbers_parser.generated.TSCEArchives_pb2 import ASTNodeArrayArchive

    if len(nodes) < 3 or nodes[2].AST_node_type != ASTNodeArrayArchive.COLON_NODE:
        return
    first, last = nodes[0], nodes[1]
    for end in (first, last):
        if not (end.AST_row.absolute and end.AST_column.absolute):
            return
    tract = first.AST_colon_tract
    tract.absolute_row.add(range_begin=first.AST_row.row, range_end=last.AST_row.row)
    tract.absolute_column.add(
        range_begin=first.AST_column.column, range_end=last.AST_column.column
    )
    first.AST_node_type = ASTNodeArrayArchive.COLON_TRACT_NODE


@cache
def _read_exact_numbers() -> None:
    """Have numbers-parser read a stored decimal as the number nearest to it:
    it works it out in binary, a digit off at the end."""
    from numbers_parser import cell
    from numbers_parser.constants import DECIMAL128_BIAS

    def unpack(buffer: bytes) -> float:
        bits = int.from_bytes(buffer[:16], "little")
        digits, power = bits & ((1 << 113) - 1), (bits >> 113) & 0x3FFF
        return float(f"{'-' if bits >> 127 else ''}{digits}e{power - DECIMAL128_BIAS}")

    reader: Any = cell
    reader._unpack_decimal128 = unpack


@cache
def _read_old_cells() -> None:
    """Have numbers-parser read the cells of files saved until 2017, which it
    refuses, by writing them as Numbers does now before it gets to them."""
    from numbers_parser import model
    from numbers_parser.generated.TSTArchives_pb2 import Tile

    start = model.NumbersModel.set_table_data

    # The first it asks of a table, before its merged blocks and its cells.
    def set_table_data(self: Any, table_id: int, data: Any) -> None:
        store = self.table_model(table_id).base_data_store
        firsts = {node.value: node.key for node in store.rowTileTree.nodes}
        for each in store.tiles.tiles:
            tile = self.get_object(each.tile.identifier, Tile)
            if tile.last_saved_in_BNC:
                continue
            if store.HasField("format_table_pre_bnc"):
                store.format_table.CopyFrom(store.format_table_pre_bnc)
            for row in tile.rowInfos:
                found = model.get_storage_buffers_for_row(
                    row.cell_storage_buffer_pre_bnc,
                    row.cell_offsets_pre_bnc,
                    self.number_of_columns(table_id),
                    False,
                )
                cells = [_current_cell(cell) if cell else b"" for cell in found]
                starts = accumulate(map(len, cells), initial=0)
                # Offsets are counted in fours, as every field's size is.
                row.cell_offsets = struct.pack(
                    f"<{len(cells)}h",
                    *(
                        start // 4 if cell else -1
                        for start, cell in zip(starts, cells, strict=False)
                    ),
                )
                row.cell_storage_buffer = b"".join(cells)
                row.has_wide_offsets = True
                # A tile held as many rows as it had room for, and where each
                # starts is listed; now they all hold the same number.
                row.tile_row_index += firsts.get(each.tileid, each.tileid * 256)
            each.tileid = 0
            tile.last_saved_in_BNC = True
        for each in self.table_model(table_id).merge_owner.formula_store.formulas:
            _current_merge(each.formula.AST_node_array.AST_node)
        start(self, table_id, data)

    model.NumbersModel.set_table_data = set_table_data


def _numbers(
    path: str, budget: int, rows: int, cols: int, scan: int
) -> list[dict[str, Any]]:
    with zipfile.ZipFile(path) as package:
        if not any(name.startswith("index.xml") for name in package.namelist()):
            try:
                return _numbers_tables(path, budget, rows, cols, scan)
            except _TooLarge, MemoryError:
                raise
            except Exception:
                # Its text is worth having where the rest can't be read.
                pass
        return _numbers_text(package, budget, rows, cols)


def _numbers_tables(
    path: str, budget: int, rows: int, cols: int, scan: int
) -> list[dict[str, Any]]:
    from numbers_parser import Document

    _read_exact_numbers()
    _read_old_cells()
    with warnings.catch_warnings():
        # A version it hasn't seen is still read.
        warnings.simplefilter("ignore")
        document = Document(path)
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
    drawn = _MAX_DRAWN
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
        stripe = _numbers_stripe(archive, model)
        lined = archive.stroke_sidecar.identifier in model.objects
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
                under: dict[str, Any] = {}
                body = cell.row - archive.number_of_header_rows
                if (
                    stripe
                    and body % 2 == 1
                    and body > 0
                    and cell.row < footer
                    and cell.col >= archive.number_of_header_columns
                    and model.cell_bg_color(cell) is None
                ):
                    under["fill"] = stripe
                if lined and (border := _numbers_border(cell)):
                    under["border"] = border
                full = key in found or key in styles
                if under and (full or drawn > 0):
                    drawn -= not full
                    own = styles.get(key, {})
                    styles[key] = own | {"style": under | own.get("style", {})}
                budget -= full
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
    """A Numbers file's tables, each cell as the text it shows."""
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
    path = request["path"]
    try:
        if path.lower().endswith((".xlsx", ".xlsm")):
            return _xlsx(path, cells, rows, cols, request.get("theme_slots") or [])
        if path.lower().endswith(".numbers"):
            sheets = _numbers(path, cells, rows, cols, scan)
        else:
            sheets = _calamine(path, cells, rows, cols, scan)
    except _TooLarge:
        return {"too_large": True}
    except MemoryError:
        return {"too_large": True, "replace": True}
    except Exception as error:  # every read failure is one answer
        return {"error": str(error) or type(error).__name__}
    return {"sheets": sheets}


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
