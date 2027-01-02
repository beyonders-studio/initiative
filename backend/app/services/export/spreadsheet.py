"""Spreadsheet-file renderers: the sparse cell map as CSV or styled XLSX.

Input is the canonical v3 snapshot ``files_spreadsheet`` persists:
``{sheets: [{id, name, dimensions, cells, columns, rows, cellStyles,
frozen, merges?, tables?, dataBars?, cached?}, ...], tableStyles?}`` with ``"r:c"`` keys.

XLSX maps the workbook one-to-one: a worksheet per sheet, in tab order,
carrying the formatting model (fonts, colors, alignment, borders, number
formats, column widths, row heights, frozen panes, merged cells, tables with
their names and filters, data bars). Its reader
is :mod:`app.services.sheet_worker`, and the two have to agree about how a
fill, a border or a currency format is spelled. A formula is written as a
formula, with the value the grid shows for it as its last result, as every
spreadsheet app writes one, so a reader that does not calculate still shows
it. Formula values come from the grid's own evaluator, in the editor's
server build (:func:`app.services.editor_engine.sheet_values`).

CSV has no way to express more than one sheet, so it carries the first one on
show, which is what Excel's own "Save as CSV" does; it holds what each cell
shows rather than its formula, and a date as the text the grid shows for it.
Text a spreadsheet app would read as a formula is neutralized
(:func:`app.services.platform.csv_export.neutralize_cell`).

Text stored with a leading apostrophe is literal text: the apostrophe is not
part of it, and xlsx marks such a cell as typed with one (``quotePrefix``).

Style precedence mirrors the editor's ``resolveCellStyle``: row, then column,
then the cell's own style, later layers winning per key; the number format is
the cell's, else its column's. A look that names a cell style
(``app.core.cell_styles``) is written as a named style of the workbook, as
Excel keeps its own, with the look itself over it. The workbook's theme is
the file's, and a theme color or font refers to it.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Iterator
from copy import copy
from datetime import datetime, timedelta
from functools import partial
from itertools import count
from typing import Any, NamedTuple
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.formatting.rule import DataBarRule
from openpyxl.styles import (
    Alignment,
    Border,
    Color,
    Font,
    NamedStyle,
    PatternFill,
    Side,
)
from openpyxl.styles.differential import DifferentialStyle
from openpyxl.styles.table import TableStyle, TableStyleElement
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.utils.datetime import from_excel, to_excel
from openpyxl.worksheet.cell_range import CellRange
from openpyxl.worksheet.filters import (
    AutoFilter,
    CustomFilter,
    CustomFilters,
    DateGroupItem,
    FilterColumn,
    Filters,
)
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.table import (
    Table,
    TableColumn,
    TableFormula,
    TableStyleInfo,
)
from openpyxl.worksheet.worksheet import Worksheet
from openpyxl.writer.theme import theme_xml

from app.core.cell_styles import CELL_STYLES, CellStyleSpec
from app.core.table_styles import (
    TABLE_STYLES_BY_NAME,
    TableStyleSpec,
    over_table,
    table_shape,
)
from app.schemas.color import (
    SLOTS_BY_ROLE,
    hex_on_white,
    theme_hex,
    white_reads_on,
)
from app.services import editor_engine
from app.services.export.office_theme import excel_theme_color, with_theme
from app.services.export.stamp import stamp_workbook
from app.services.platform.csv_export import neutralize_cell
from app.services.sheet_worker import (
    CURRENCY_SYMBOLS,
    FILTER_COMPARISONS,
    FILTER_TEXTS,
)

# Frontend sizes are CSS pixels; Excel wants points (rows) and its own
# character-width unit (columns, ~7px per unit at the default font).
_PX_TO_POINTS = 0.75
_PX_PER_WIDTH_UNIT = 7.0

_VALIGN_MAP = {"top": "top", "middle": "center", "bottom": "bottom"}

_DATE_FORMATS = {"iso": "yyyy-mm-dd", "us": "mm/dd/yyyy", "eu": "dd/mm/yyyy"}

#: Each cell style, by the name a sheet keeps it under.
_CELL_STYLES = {style.name: style for style in CELL_STYLES}
#: Excel's id for each of its own cell styles, so Excel takes the style as
#: its own.
_EXCEL_STYLE_IDS = {
    "note": 10,
    "warning-text": 11,
    "title": 15,
    "heading-1": 16,
    "heading-2": 17,
    "heading-3": 18,
    "heading-4": 19,
    "input": 20,
    "output": 21,
    "calculation": 22,
    "check-cell": 23,
    "linked-cell": 24,
    "total": 25,
    "good": 26,
    "bad": 27,
    "neutral": 28,
    "explanatory-text": 53,
}
#: Excel's id for each accent's own style; its 20%, 40% and 60% ones follow it.
_ACCENT_STYLE_IDS = {f"Accent{n}": 29 + 4 * (n - 1) for n in range(1, 7)}


#: The serial number after the last day Excel has.
_PAST_LAST_DAY = 2_958_466
#: At most this many cells of a sheet are drawn in their tables' styles one by
#: one, where Excel takes no table for them.
_MAX_DRAWN_CELLS = 200_000

#: What Excel calls each part of a table style, and the lines between its cells.
_EXCEL_TABLE_PARTS = {
    "whole": "wholeTable",
    "columnStripe": "firstColumnStripe",
    "columnStripe2": "secondColumnStripe",
    "rowStripe": "firstRowStripe",
    "rowStripe2": "secondRowStripe",
    "headerRow": "headerRow",
    "totalRow": "totalRow",
    "firstColumn": "firstColumn",
    "lastColumn": "lastColumn",
}
_EXCEL_SIDES = {"insideH": "horizontal", "insideV": "vertical"}
#: What Excel calls each test of a filter, with the text around its value.
_EXCEL_TESTS = {
    **{test: (operator, "", "") for operator, test in FILTER_COMPARISONS.items()},
    **{test: how for how, test in FILTER_TEXTS.items()},
}

#: Functions Excel's file format names with a ``_xlfn.`` prefix, as newer than
#: the format itself ([MS-XLSX] 2.2.2, "Future Functions"). Import strips the
#: prefix from every function, so export puts it back on every one, those the
#: grid can't evaluate included, or Excel reads them as unknown names.
_FUTURE_FUNCTIONS = frozenset(
    """
    AGGREGATE HSTACK LAMBDA LET MAXIFS MINIFS MODE.MULT MODE.SNGL
    NETWORKDAYS.INTL PERCENTILE.EXC PERCENTILE.INC QUARTILE.EXC QUARTILE.INC
    RANDARRAY RANK.AVG RANK.EQ SEQUENCE SORTBY STDEV.P STDEV.S TEXTAFTER
    TEXTBEFORE TEXTSPLIT UNIQUE VAR.P VAR.S VSTACK WORKDAY.INTL XLOOKUP XMATCH
    ACOT ACOTH ARABIC BASE BETA.DIST BETA.INV BINOM.DIST BINOM.DIST.RANGE
    BINOM.INV BITAND BITLSHIFT BITOR BITRSHIFT BITXOR CEILING.MATH
    CEILING.PRECISE CHISQ.DIST CHISQ.DIST.RT CHISQ.INV CHISQ.INV.RT CHISQ.TEST
    COMBINA CONCAT CONFIDENCE.NORM CONFIDENCE.T COT COTH COVARIANCE.P
    COVARIANCE.S CSC CSCH DAYS DECIMAL EXPON.DIST F.DIST F.DIST.RT F.INV
    F.INV.RT F.TEST FLOOR.MATH FLOOR.PRECISE FORECAST.LINEAR GAMMA GAMMA.DIST
    GAMMA.INV GAMMALN.PRECISE GAUSS HYPGEOM.DIST IFNA IFS IMCOSH IMCOT IMCSC
    IMCSCH IMSEC IMSECH IMSINH IMTAN ISOWEEKNUM LOGNORM.DIST LOGNORM.INV MUNIT
    NEGBINOM.DIST NORM.DIST NORM.INV NORM.S.DIST NORM.S.INV NUMBERVALUE PHI
    POISSON.DIST SEC SECH SWITCH T.DIST T.DIST.2T T.DIST.RT T.INV T.INV.2T
    TEXTJOIN UNICHAR UNICODE WEIBULL.DIST XOR
    ANCHORARRAY ARRAYTOTEXT BYCOL BYROW CHOOSECOLS CHOOSEROWS DROP ENCODEURL
    ERF.PRECISE ERFC.PRECISE EXPAND FIELDVALUE FILTERXML FORECAST.ETS
    FORECAST.ETS.CONFINT FORECAST.ETS.SEASONALITY FORECAST.ETS.STAT FORMULATEXT
    GROUPBY IMAGE ISFORMULA ISOMITTED MAKEARRAY MAP PDURATION PERCENTOF
    PERCENTRANK.EXC PERCENTRANK.INC PERMUTATIONA PIVOTBY REDUCE REGEXEXTRACT
    REGEXREPLACE REGEXTEST RRI SCAN SHEET SHEETS SINGLE SKEW.P T.TEST TAKE TOCOL
    TOROW TRIMRANGE VALUETOTEXT WEBSERVICE WRAPCOLS WRAPROWS Z.TEST
    """.split()  # noqa: SIM905
)
#: Future functions that also take Excel's worksheet prefix.
_WORKSHEET_FUNCTIONS = frozenset(("FILTER", "SORT"))
#: Functions whose results can fill more cells or fewer as their inputs change.
_FILLING_FUNCTIONS = _WORKSHEET_FUNCTIONS | frozenset(
    """
    ANCHORARRAY BYCOL BYROW CHOOSECOLS CHOOSEROWS DROP EXPAND GROUPBY HSTACK
    MAKEARRAY MAP PIVOTBY RANDARRAY SCAN SEQUENCE SORTBY TAKE TEXTSPLIT TOCOL
    TOROW UNIQUE VSTACK WRAPCOLS WRAPROWS
    """.split()  # noqa: SIM905
)
_NAME = r"[A-Za-z_\u007f-\U0010ffff][A-Za-z0-9_.\u007f-\U0010ffff]*+"
_CELL = r"\$?[A-Za-z]{1,3}\$?[0-9]{1,7}"
#: A table's name and what is in its brackets, or brackets alone that name the
#: formula's own row; each bracket in them is taken whole.
_BRACKETS = r"\[(?:'.|[^'\[\]]|\[(?:'.|[^'\[\]])*+\])*+\]"
_TABLE_REF = (
    r"(?<![A-Za-z0-9_.$\u007f-\U0010ffff])(?P<table>" + _NAME + r")?+"
    r"(?P<within>(?(table)|(?=\[(?:@|\[?\#)))" + _BRACKETS + r")"
)
#: A formula's strings, which are left as they are; its tables; its references with a ``#``
#: (all a formula there fills) or an ``@`` (the one cell in line), with the
#: sheet they name; and its names, a function's with its bracket. Each part is
#: taken whole, and a name starts only where none was already running, so every
#: character is looked at once.
_FORMULA_PARTS = re.compile(
    r'"[^"]*+(?:""[^"]*+)*+"?'
    r"|"
    + _TABLE_REF
    + r"|(?P<at>@)?(?P<sheet>'[^']*+(?:''[^']*+)*+'!?+|(?<![A-Za-z0-9_.$])"
    + _NAME
    + r"!)?"
    r"(?P<ref>(?<![A-Za-z0-9_.])" + _CELL + r"(?::" + _CELL + r")?)"
    r"(?P<all>\#)?(?![A-Za-z0-9_.(!])"
    r"|'[^']*+(?:''[^']*+)*+'?"
    r"|(?<![A-Za-z0-9_.$\u007f-\U0010ffff])(?P<name>" + _NAME + r")(?P<call>[(!])?"
    r"|(?P<mark>@)",
    re.DOTALL,
)
#: The steps through a formula that find the names its LET and LAMBDA make up:
#: strings, names, and every other character but a space.
_FORMULA_STEPS = re.compile(
    r'"[^"]*+(?:""[^"]*+)*+"?'
    r"|'[^']*+(?:''[^']*+)*+'?"
    r"|(?P<name>" + _NAME + r")(?P<call>\()?(?P<ends>\s*+[,\]])?"
    r"|\S"
)
#: The errors xlsx can hold as a result; the grid's own others are text.
_EXCEL_ERRORS = frozenset(
    ("#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A")
)
#: A formula cell as openpyxl writes one, with no result.
_FORMULA_CELL = re.compile(
    r'<c r="(?P<col>[A-Z]+)(?P<row>[0-9]+)"(?P<attrs>[^>]*)>'
    r"(?P<formula><f[^>]*>[^<]*</f>)<v\s*(?:/>|></v>)"
)
#: An array formula's cell, before and after where its mark goes.
_ARRAY_CELL = re.compile(r'(<c r="[A-Z]+[0-9]+"[^>]*)(><f [^>]*t="array")')
#: A data bar's rule, up to where what was added to it goes.
_BAR_RULE = re.compile(
    r'(<cfRule (?=[^>]*type="dataBar")[^>]*priority="([0-9]+)"[^>]*>'
    r"<dataBar.*?</dataBar>)</cfRule>"
)
#: The part an array formula's mark points into, saying that it resizes.
_RESIZING = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<metadata xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    ' xmlns:xda="http://schemas.microsoft.com/office/spreadsheetml/2017/dynamicarray">'
    '<metadataTypes count="1"><metadataType name="XLDAPR" minSupportedVersion="120000"'
    ' copy="1" pasteAll="1" pasteValues="1" merge="1" splitFirst="1" rowColShift="1"'
    ' clearFormats="1" clearComments="1" assign="1" coerce="1" cellMeta="1"/>'
    '</metadataTypes><futureMetadata name="XLDAPR" count="1"><bk><extLst>'
    '<ext uri="{bdbb8cdc-fa1e-496e-a857-3c3f30c029c3}">'
    '<xda:dynamicArrayProperties fDynamic="1" fCollapsed="0"/></ext></extLst></bk>'
    '</futureMetadata><cellMetadata count="1"><bk><rc t="1" v="0"/></bk></cellMetadata>'
    "</metadata>"
)
#: The parts that name it, each with its closing tag and the line it gains.
_RESIZING_LINKS = {
    "[Content_Types].xml": (
        b"</Types>",
        (
            b'<Override PartName="/xl/metadata.xml" ContentType="application/'
            b'vnd.openxmlformats-officedocument.spreadsheetml.sheetMetadata+xml"/>'
        ),
    ),
    "xl/_rels/workbook.xml.rels": (
        b"</Relationships>",
        (
            b'<Relationship Id="rIdResizing" Target="/xl/metadata.xml" Type="http://'
            b"schemas.openxmlformats.org/officeDocument/2006/relationships/"
            b'sheetMetadata"/>'
        ),
    ),
}


def _cell_coords(key: str) -> tuple[int, int] | None:
    """Parse an ``"r:c"`` cell key; None for anything malformed. The
    normalizer enforces the shape on write, but a renderer must not 500 on a
    corrupted snapshot — bad keys are simply skipped."""
    parts = key.split(":") if isinstance(key, str) else []
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    return int(parts[0]), int(parts[1])


def sheets_of(content: dict) -> list[dict]:
    """The workbook's sheets in tab order; one empty sheet for a file that
    holds none."""
    sheets = content.get("sheets") if isinstance(content, dict) else None
    if not isinstance(sheets, list):
        return [{}]
    return [sheet for sheet in sheets if isinstance(sheet, dict)] or [{}]


def _layer(layers: Any, key: str) -> dict:
    """One entry of a sheet's map (``cells``, ``columns``, a row's…), or
    ``{}`` for a missing or malformed one."""
    entry = layers.get(key) if isinstance(layers, dict) else None
    return entry if isinstance(entry, dict) else {}


def _number_format_at(sheet: dict, r: int, c: int) -> dict | None:
    """The number format a cell shows its value in: its own, else its
    column's."""
    for layer in (
        _layer(sheet.get("cellStyles"), f"{r}:{c}"),
        _layer(sheet.get("columns"), str(c)),
    ):
        if isinstance(layer.get("format"), dict):
            return layer["format"]
    return None


def _has_formulas(sheet: dict) -> bool:
    return any(
        isinstance(value, str) and value.startswith("=")
        for value in _layer(sheet, "cells").values()
    )


def _serial(value: Any) -> float | None:
    """A date's serial number: the number itself, or one an older snapshot
    held as ISO text; ``None`` for anything else."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.strip()).replace(tzinfo=None)
    except ValueError:
        return None
    return to_excel(moment)


def _date_text(serial: float, pattern: Any) -> str | None:
    """A serial date as the grid shows it: the date in ``pattern``, and its
    time of day when it has one (``formatCellValue``)."""
    try:
        moment = from_excel(serial)
    except OverflowError, ValueError:
        return None
    if not isinstance(moment, datetime):
        return None
    moment = (moment + timedelta(microseconds=500_000)).replace(microsecond=0)
    y, m, d = moment.year, f"{moment.month:02}", f"{moment.day:02}"
    day = (
        f"{m}/{d}/{y}"
        if pattern == "us"
        else f"{d}/{m}/{y}"
        if pattern == "eu"
        else f"{y}-{m}-{d}"
    )
    if moment.time() == datetime.min.time():
        return day
    seconds = f":{moment.second:02}" if moment.second else ""
    return f"{day} {moment.hour:02}:{moment.minute:02}{seconds}"


def cell_count(content: dict) -> int:
    """How many cells an export of ``content`` writes: each holding a value
    or a look of its own, and each where a styled row crosses a styled
    column."""

    def styled(sheet: dict, part: str) -> int:
        return sum(
            1
            for entry in _layer(sheet, part).values()
            if isinstance(entry, dict) and entry.get("style")
        )

    return sum(
        len(_layer(sheet, "cells"))
        + len(_layer(sheet, "cellStyles"))
        + styled(sheet, "rows") * styled(sheet, "columns")
        for sheet in sheets_of(content)
    )


# ── CSV ──────────────────────────────────────────────────────────────────────


def render_csv(content: dict) -> bytes:
    """The first sheet on show as CSV, each cell as the grid shows its value.
    See the module docstring: the format cannot carry a workbook, so xlsx and
    json are the lossless exports."""
    sheets = sheets_of(content)
    index = next(
        (at for at, sheet in enumerate(sheets) if sheet.get("hidden") is not True), 0
    )
    sheet = sheets[index]
    cells = _layer(sheet, "cells")
    shown: dict = {}
    if _has_formulas(sheet):
        try:
            shown = editor_engine.sheet_values({"sheets": sheets}, only=index)[index][
                "cells"
            ]
        except editor_engine.EditorError:
            # Each formula is written as its text.
            pass
    filled = [
        coords for key in (*cells, *shown) if (coords := _cell_coords(key)) is not None
    ]
    rows = max((r for r, _ in filled), default=-1) + 1
    cols = max((c for _, c in filled), default=-1) + 1
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    for r in range(rows):
        writer.writerow(
            [_csv_value(sheet, shown, r, c, cells.get(f"{r}:{c}")) for c in range(cols)]
        )
    return ("﻿" + buffer.getvalue()).encode("utf-8")


def _csv_value(sheet: dict, shown: dict, r: int, c: int, value: Any) -> object:
    """What a cell shows, as CSV holds it."""
    if value is None or (isinstance(value, str) and value.startswith("=")):
        # An empty cell shows what a formula's results fill it with.
        result = _layer(shown, f"{r}:{c}")
        if not result:
            return neutralize_cell(value)
        value = result.get("error", result.get("value"))
    elif isinstance(value, str) and value.startswith("'"):
        # Text as typed, whatever it reads as.
        return neutralize_cell(value[1:])
    number_format = _number_format_at(sheet, r, c)
    if number_format is not None and number_format.get("type") == "date":
        serial = _serial(value)
        shown_as = (
            None if serial is None else _date_text(serial, number_format.get("pattern"))
        )
        if shown_as is not None:
            value = shown_as
    elif (
        number_format is not None
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
        and (text := _number_text(value, number_format)) is not None
    ):
        # A number as the grid shows it is never read as a formula, whatever
        # its sign.
        return text
    return neutralize_cell(value)


def _number_text(value: float, fmt: dict) -> str | None:
    """A number in a percent, fixed or currency format, as the grid shows it
    (``formatCellValue``); ``None`` for any other format."""
    kind = fmt.get("type")
    decimals = fmt.get("decimals")
    places = (
        min(decimals, 10)
        if isinstance(decimals, int) and not isinstance(decimals, bool) and decimals > 0
        else 0
    )
    if kind == "percent":
        return f"{value * 100:.{places}f}%"
    if kind not in ("fixed", "currency"):
        return None
    grouped = fmt.get("grouping", kind == "currency")
    body = f"{abs(value):,.{places}f}" if grouped else f"{abs(value):.{places}f}"
    if kind == "currency":
        code = str(fmt.get("currency") or "USD")
        symbol = CURRENCY_SYMBOLS.get(code)
        body = f"{symbol}{body}" if symbol else f"{code} {body}"
    if value >= 0:
        return body
    return (
        f"({body})" if fmt.get("negatives") in ("parens", "redParens") else f"-{body}"
    )


# ── XLSX ─────────────────────────────────────────────────────────────────────


def render_xlsx(content: dict, *, title: str, data: dict | None = None) -> bytes:
    """The whole workbook: one worksheet per sheet, in tab order.

    ``title`` is the *file's* name, used only to title a worksheet whose
    sheet has no name. ``data`` is the export item's payload, read for its
    stamp and the file's theme.
    """
    sheets = [
        {**sheet, "tables": dict(_layer(sheet, "tables"))}
        for sheet in sheets_of(content)
    ]
    # One saved before tables had names is given a free one, as the grid does.
    held = {
        table["name"].casefold()
        for sheet in sheets
        for table in sheet["tables"].values()
        if table.get("name")
    }
    free = (name for n in count(1) if (name := f"Table{n}").casefold() not in held)
    for sheet in sheets:
        for key, table in sheet["tables"].items():
            if not table.get("name"):
                sheet["tables"][key] = {**table, "name": next(free)}
    shown: list[dict] | None = None
    if any(
        _has_formulas(sheet)
        or any(table.get("filters") for table in sheet["tables"].values())
        for sheet in sheets
    ):
        try:
            shown = editor_engine.sheet_values({"sheets": sheets})
        except editor_engine.EditorError:
            # The formulas are the content: a reader that calculates still has
            # every one of them.
            shown = None
    workbook = Workbook()
    theme = (data or {}).get("theme") or {}
    if theme:
        workbook.loaded_theme = with_theme(theme_xml.encode(), theme)
    own_styles = {
        name: TableStyleSpec(name, "", "", parts)
        for name, parts in _layer(content, "tableStyles").items()
        if isinstance(parts, dict) and name not in TABLE_STYLES_BY_NAME
    }
    for spec in own_styles.values():
        _excel_table_style(workbook, spec, theme)
    results = [each["cells"] for each in shown] if shown else [{} for _ in sheets]
    taken: set[str] = set()
    left: list[str] = []
    for sheet, values in zip(sheets, results, strict=True):
        blocks = _merges(sheet)
        for table in sheet["tables"].values():
            if _column_names(sheet, values, blocks, table) is None:
                left.append(table["name"])
            else:
                taken.add(table["name"].casefold())
    if left:
        # A formula that names a table Excel doesn't take gets its cells.
        try:
            plain = editor_engine.sheet_without_tables({"sheets": sheets}, left)
        except editor_engine.EditorError:
            plain = []
        for sheet, formulas in zip(sheets, plain, strict=False):
            sheet["cells"] = {**_layer(sheet, "cells"), **formulas}
    tables = _Tables({**TABLE_STYLES_BY_NAME, **own_styles}, frozenset(taken))
    used_titles: set[str] = set()
    for index, sheet_content in enumerate(sheets):
        name = sheet_content.get("name")
        worksheet = workbook.active if index == 0 else workbook.create_sheet()
        worksheet.title = _unique_title(
            _sheet_title(name if isinstance(name, str) and name else title),
            used_titles,
        )
        _render_sheet(
            worksheet,
            sheet_content,
            theme,
            results[index],
            tables,
            set(shown[index]["hidden"]) if shown else set(),
        )

    # xlsx has no way to express a workbook with nothing on show, and
    # openpyxl refuses to write one. The normalizer keeps a sheet visible on
    # save; this covers a snapshot stored before it did.
    if all(ws.sheet_state == "hidden" for ws in workbook.worksheets):
        workbook.worksheets[0].sheet_state = "visible"

    stamp_workbook(workbook, data or {})
    out = io.BytesIO()
    workbook.save(out)
    bars = [list(_data_bars(sheet)) for sheet in sheets]
    if not any(bars) and not any(_has_formulas(sheet) for sheet in sheets):
        return out.getvalue()
    return _completed(out.getvalue(), results, bars)


def _time_format(serial: Any) -> str:
    """What a date's number format adds for its time of day: nothing at
    midnight, else hours and minutes, and seconds where it has some."""
    if not isinstance(serial, (int, float)) or isinstance(serial, bool):
        return ""
    seconds = round(serial % 1 * 86400) % 86400
    return "" if not seconds else " hh:mm:ss" if seconds % 60 else " hh:mm"


def _completed(package: bytes, shown: list[dict], bars: list[list[dict]]) -> bytes:
    """The written workbook with what openpyxl leaves out: each formula's
    result in its cell, how a sheet's data bars are drawn, and that the results of an array formula may fill more
    cells or fewer, which Excel keeps in a part of its own ([MS-XLSX] 2.4.2)."""
    out = io.BytesIO()
    resizes = False
    with (
        zipfile.ZipFile(io.BytesIO(package)) as written,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as rewritten,
    ):
        # The worksheets come before the two parts that name the new one.
        for info in sorted(
            written.infolist(), key=lambda info: info.filename in _RESIZING_LINKS
        ):
            part = written.read(info)
            # openpyxl writes the worksheets as sheet1.xml onward, in order.
            match = re.fullmatch(r"xl/worksheets/sheet([0-9]+)\.xml", info.filename)
            if match:
                index = int(match.group(1)) - 1
                results = shown[index] if index < len(shown) else {}
                text = _FORMULA_CELL.sub(
                    partial(_with_result, results=results), part.decode("utf-8")
                )
                text, arrays = _ARRAY_CELL.subn(r'\1 cm="1"\2', text)
                resizes = resizes or arrays > 0
                if index < len(bars) and bars[index]:
                    text = _with_bars(text, bars[index])
                part = text.encode("utf-8")
            elif resizes and info.filename in _RESIZING_LINKS:
                end, link = _RESIZING_LINKS[info.filename]
                part = part.replace(end, link + end)
            rewritten.writestr(info, part)
        if resizes:
            rewritten.writestr("xl/metadata.xml", _RESIZING)
    return out.getvalue()


def _data_bars(sheet: dict) -> Iterator[dict]:
    """A sheet's data bars, each with the cells it is ``over`` as Excel names
    them."""
    for entry in _layer(sheet, "dataBars").values():
        at = _cell_coords(entry.get("cell")) if isinstance(entry, dict) else None
        if at is None:
            continue
        first = f"{get_column_letter(at[1] + 1)}{at[0] + 1}"
        last = f"{get_column_letter(at[1] + entry['cols'])}{at[0] + entry['rows']}"
        yield {**entry, "over": f"{first}:{last}"}


def _with_bars(text: str, bars: list[dict]) -> str:
    """A worksheet with what Excel has added to data bars since it first had
    them: one plain color, and ends that take zero in ([MS-XLSX] 2.6.30).
    openpyxl numbers the rules in the order they were added."""

    def ident(number: int) -> str:
        return f"{{00000000-0000-4000-8000-{number:012X}}}"

    def linked(rule: re.Match[str]) -> str:
        return (
            f"{rule[1]}<extLst><ext uri="
            '"{B025F937-C7B1-47D3-B67F-A62EFF666E3E}" xmlns:x14="http://schemas.'
            'microsoft.com/office/spreadsheetml/2009/9/main">'
            f"<x14:id>{ident(int(rule[2]))}</x14:id></ext></extLst></cfRule>"
        )

    def end(bar: dict, which: str) -> str:
        value = bar.get(which)
        return (
            f'<x14:cfvo type="auto{which.title()}"/>'
            if value is None
            else f'<x14:cfvo type="num"><xm:f>{value!r}</xm:f></x14:cfvo>'
        )

    drawn = "".join(
        '<x14:conditionalFormatting xmlns:xm="http://schemas.microsoft.com/office/'
        f'excel/2006/main"><x14:cfRule type="dataBar" id="{ident(number)}">'
        '<x14:dataBar minLength="0" maxLength="100" '
        f'gradient="{int(bar.get("gradient") is True)}">'
        f"{end(bar, 'min')}{end(bar, 'max')}"
        '<x14:negativeFillColor rgb="FFFF0000"/><x14:axisColor rgb="FF000000"/>'
        f"</x14:dataBar></x14:cfRule><xm:sqref>{bar['over']}</xm:sqref>"
        "</x14:conditionalFormatting>"
        for number, bar in enumerate(bars, start=1)
    )
    return _BAR_RULE.sub(linked, text).replace(
        "</worksheet>",
        '<extLst><ext uri="{78C0D931-6437-407d-A8EE-F0AAD7539E65}" xmlns:x14="http://'
        'schemas.microsoft.com/office/spreadsheetml/2009/9/main">'
        f"<x14:conditionalFormattings>{drawn}</x14:conditionalFormattings></ext>"
        "</extLst></worksheet>",
    )


def _with_result(cell: re.Match[str], results: dict) -> str:
    """A formula cell with its result: a number, text, a truth value or an
    error, each as xlsx types it."""
    key = f"{int(cell['row']) - 1}:{column_index_from_string(cell['col']) - 1}"
    result = results.get(key)
    if not isinstance(result, dict):
        return cell.group()
    error, value = result.get("error"), result.get("value")
    if error in _EXCEL_ERRORS:
        kind, text = "e", error
    elif error is not None:
        kind, text = "str", str(error)
    elif isinstance(value, bool):
        kind, text = "b", "1" if value else "0"
    elif isinstance(value, (int, float)):
        kind, text = "n", repr(value)
    else:
        kind, text = "str", "" if value is None else str(value)
    return (
        f'<c r="{cell["col"]}{cell["row"]}"{cell["attrs"]} t="{kind}">'
        f"{cell['formula']}<v>{escape(text)}</v>"
    )


def _made_up_names(formula: str) -> set[str]:
    """The names a formula's LET and LAMBDA give to values, in capitals."""
    found: set[str] = set()
    #: The brackets open around each step: the function, and the argument.
    inside: list[tuple[str, int]] = []
    starts = False
    for step in _FORMULA_STEPS.finditer(formula):
        text, name = step.group(), step["name"]
        function, argument = inside[-1] if inside else ("", 0)
        if name and step["call"]:
            inside.append((name.upper(), 0))
            starts = True
            continue
        if name:
            names = function == "LAMBDA" or (function == "LET" and argument % 2 == 0)
            if starts and step["ends"] and names:
                found.add(name.upper())
            starts = False
            text = (step["ends"] or "").strip()
        if text in ("(", "{"):
            inside.append(("", 0))
            starts = True
        elif text in (")", "}") and inside:
            inside.pop()
            starts = False
        elif text == "," and inside:
            inside[-1] = (inside[-1][0], inside[-1][1] + 1)
            starts = True
        elif text != "[":  # around a LAMBDA's optional name
            starts = False
    return found


class _Tables(NamedTuple):
    """A workbook's tables, as its formulas and its sheets need them."""

    styles: dict[str, TableStyleSpec]
    #: The names, lower-cased, of those Excel takes.
    taken: frozenset[str]

    def spelled(self, content: dict, key: str, formula: str) -> tuple[str, bool]:
        """A cell's formula as Excel's file format spells it."""
        own = ""
        if "[@" in formula or "[#" in formula:
            at = _cell_coords(key) or (-1, -1)
            own = next(
                (
                    table["name"]
                    for table in content["tables"].values()
                    if (corner := _cell_coords(table.get("cell")))
                    and corner[0] <= at[0] < corner[0] + table["rows"]
                    and corner[1] <= at[1] < corner[1] + table["cols"]
                ),
                "",
            )
        return _excel_formula(formula, own, self.taken)


def _in_file(within: str) -> str:
    """What is in a table's brackets as the file format says it: ``[@Amount]``
    is ``[[#This Row],[Amount]]``."""
    if not within.startswith("[@"):
        return within
    columns = within[2:-1].strip()
    if not columns:
        return "[#This Row]"
    return f"[[#This Row],{columns if columns[0] == '[' else f'[{columns}]'}]"


def _excel_formula(
    formula: str, table: str = "", tables: frozenset[str] = frozenset()
) -> tuple[str, bool]:
    """A formula as Excel's file format spells it, and whether how many cells
    its results fill can change.

    A function newer than the format takes an ``_xlfn.`` prefix
    (``_xlfn._xlws.`` for the two that take both) and a name made up by LET or
    LAMBDA ``_xlpm.``; ``A1#`` and ``@A1:A9`` are written as functions. ``table`` is the
    one the formula is in, and a name in brackets that is none of ``tables`` is
    a reference to nothing, as Excel refuses a file with one."""
    upper = formula.upper()
    own = _made_up_names(formula) if "LET(" in upper or "LAMBDA(" in upper else set()
    fills = False

    def spelled(part: re.Match[str]) -> str:
        nonlocal fills
        if part["within"]:
            named = part["table"] or table
            known = named.casefold() in tables
            return f"{named}{_in_file(part['within'])}" if known else "#REF!"
        if part["ref"]:
            ref = f"{part['sheet'] or ''}{part['ref']}"
            if part["all"]:
                fills = True
                ref = f"_xlfn.ANCHORARRAY({ref})"
            return f"_xlfn.SINGLE({ref})" if part["at"] else ref
        if part["mark"]:
            return ""  # what a formula in one cell does by itself
        name, call = part["name"], part["call"] or ""
        if name is None or call == "!":
            return part.group()
        if name.upper() in own:
            optional = formula[part.start() - 1] == "["
            return f"{'_xlop.' if optional else '_xlpm.'}{name}{call}"
        if not call:
            return name
        fills = fills or name.upper() in _FILLING_FUNCTIONS
        if name.upper() in _WORKSHEET_FUNCTIONS:
            return f"_xlfn._xlws.{name}("
        return f"_xlfn.{name}(" if name.upper() in _FUTURE_FUNCTIONS else f"{name}("

    return _FORMULA_PARTS.sub(spelled, formula), fills


def _merges(content: dict) -> list[tuple[int, int, int, int]]:
    """A sheet's merged blocks: where each starts, and its rows and columns."""
    return [
        (*coords, block["rows"], block["cols"])
        for key, block in _layer(content, "merges").items()
        if (coords := _cell_coords(key)) is not None
        and isinstance(block, dict)
        and isinstance(block.get("rows"), int)
        and isinstance(block.get("cols"), int)
        and block["rows"] * block["cols"] > 1
    ]


def _render_sheet(
    sheet: Worksheet,
    content: dict,
    theme: dict,
    results: dict,
    tables: _Tables,
    hidden: set[int],
) -> None:
    """One worksheet; ``results`` is what each formula cell shows, and
    ``hidden`` the rows its filters hide
    (:func:`app.services.editor_engine.sheet_values`)."""
    cells = _layer(content, "cells")
    columns = _layer(content, "columns")
    lines = _layer(content, "rows")
    cell_styles = _layer(content, "cellStyles")
    merges = _merges(content)

    # A row's or a column's look is put on the line, so a cell nobody wrote
    # in shows it. A cell is written where it holds a value or a look of its
    # own, and where a styled row crosses a styled column inside the range in
    # use, which shows the two together rather than the row's alone.
    own = [coords for key in (*cells, *cell_styles) if (coords := _cell_coords(key))]
    corners = [(r + height - 1, c + width - 1) for r, c, height, width in merges]
    last_row = max((r for r, _ in own + corners), default=-1)
    last_col = max((c for _, c in own + corners), default=-1)
    styled_rows = [
        int(key)
        for key in lines
        if str(key).isdigit() and _layer(lines, key).get("style")
    ]
    styled_columns = [
        int(key)
        for key in columns
        if str(key).isdigit() and _layer(columns, key).get("style")
    ]
    crossings = [
        (r, c)
        for r in styled_rows
        if r <= last_row
        for c in styled_columns
        if c <= last_col
    ]

    table_looks = _render_tables(
        sheet, content, theme, results, merges, (last_row, last_col), tables, hidden
    )
    for row in hidden:
        sheet.row_dimensions[row + 1].hidden = True
    for bar in _data_bars(content):
        low, high = bar.get("min"), bar.get("max")
        sheet.conditional_formatting.add(
            bar["over"],
            DataBarRule(
                start_type="min" if low is None else "num",
                start_value=low,
                end_type="max" if high is None else "num",
                end_value=high,
                color=_color(bar.get("color"), theme.get("colors") or {}) or "FF638EC6",
            ),
        )

    # What a formula's results fill, as Excel saves it: the value alone.
    for key, result in results.items():
        if cells.get(key) is None and (coords := _cell_coords(key)) is not None:
            filled = sheet.cell(row=coords[0] + 1, column=coords[1] + 1)
            filled.value = result.get("error", result.get("value"))
            if isinstance(filled.value, str) and "error" not in result:
                filled.data_type = "s"

    for r, c in dict.fromkeys([*own, *crossings, *table_looks]):
        cell = sheet.cell(row=r + 1, column=c + 1)
        value = cells.get(f"{r}:{c}")
        number_format = _number_format_at(content, r, c)
        if (
            number_format is not None
            and number_format.get("type") == "date"
            and isinstance(value, str)
            and not value.startswith(("=", "'"))
            and (serial := _serial(value)) is not None
        ):
            value = serial
        if isinstance(value, str) and value.startswith("'"):
            # Text, whatever it reads as; openpyxl would take ``=`` for a
            # formula.
            cell.value = value[1:]
            cell.data_type = "s"
            cell.quotePrefix = True
        elif isinstance(value, str) and value.startswith("="):
            cell.value, can_fill = tables.spelled(content, f"{r}:{c}", value)
            if fills := _layer(results, f"{r}:{c}").get("fills") or can_fill and (1, 1):
                corner = f"{get_column_letter(c + fills[1])}{r + fills[0]}"
                cell.value = ArrayFormula(f"{cell.coordinate}:{corner}", cell.value)
        elif value is not None:
            cell.value = value
        look = over_table(
            table_looks.get((r, c), {}),
            _effective_style(columns, lines, cell_styles, r, c),
        )
        if number_format is not None:
            look["format"] = number_format
        _apply_style(cell, look, theme)
        if number_format is not None and number_format.get("type") == "date":
            # A date with a time of day shows it, as the grid does.
            formula = isinstance(value, str) and value.startswith("=")
            at = _layer(results, f"{r}:{c}").get("value") if formula else value
            cell.number_format += _time_format(at)

    for key, entry in columns.items():
        if not isinstance(entry, dict) or not str(key).isdigit():
            continue
        dimension = sheet.column_dimensions[get_column_letter(int(key) + 1)]
        width = entry.get("width")
        if isinstance(width, (int, float)):
            dimension.width = width / _PX_PER_WIDTH_UNIT
        if entry.get("hidden") is True:
            dimension.hidden = True
        look = dict(_layer(entry, "style"))
        if isinstance(entry.get("format"), dict):
            look["format"] = entry["format"]
        _apply_style(dimension, look, theme)
    for key, entry in lines.items():
        if not isinstance(entry, dict) or not str(key).isdigit():
            continue
        dimension = sheet.row_dimensions[int(key) + 1]
        height = entry.get("height")
        if isinstance(height, (int, float)):
            dimension.height = height * _PX_TO_POINTS
        if entry.get("hidden") is True:
            dimension.hidden = True
        _apply_style(dimension, _layer(entry, "style"), theme)

    # The block is recorded as a range rather than through ``merge_cells``,
    # which makes an object for every cell it covers.
    for r, c, height, width in merges:
        sheet.merged_cells.add(
            CellRange(
                min_row=r + 1, min_col=c + 1, max_row=r + height, max_col=c + width
            )
        )

    frozen = _layer(content, "frozen")
    frozen_rows = int(frozen.get("rows") or 0)
    frozen_cols = int(frozen.get("cols") or 0)
    if frozen_rows or frozen_cols:
        sheet.freeze_panes = sheet.cell(row=frozen_rows + 1, column=frozen_cols + 1)

    if content.get("hidden") is True:
        sheet.sheet_state = "hidden"


def _render_tables(
    sheet: Worksheet,
    content: dict,
    theme: dict,
    results: dict,
    merges: list[tuple[int, int, int, int]],
    used: tuple[int, int],
    tables: _Tables,
    hidden: set[int],
) -> dict[tuple[int, int], dict[str, Any]]:
    """A sheet's tables as Excel's own, each in a table style of the workbook,
    once its cells are written. One Excel takes no table for is left as cells:
    the look its style gives each is returned, for those in the range in
    ``used`` where there are too many; for the others, the text color a cell's
    own fill needs."""
    drawn: dict[tuple[int, int], dict[str, Any]] = {}
    room = _MAX_DRAWN_CELLS
    lines = _layer(content, "rows")
    for entry in _layer(content, "tables").values():
        if not isinstance(entry, dict):
            continue
        at = _cell_coords(entry.get("cell"))
        rows, cols = entry.get("rows"), entry.get("cols")
        if at is None or not isinstance(rows, int) or not isinstance(cols, int):
            continue
        top, left = at
        spec = tables.styles.get(str(entry.get("style")))
        header_rows = 1 if entry.get("headerRow") else 0
        shape = table_shape(entry, rows, cols, header_rows)
        auto = None
        if header_rows and entry.get("filterButtons"):
            auto = AutoFilter(
                ref=f"{get_column_letter(left + 1)}{top + 1}"
                f":{get_column_letter(left + cols)}{top + rows - shape['totalRow']}",
                filterColumn=[
                    _filter_column(content, int(offset), (top + 1, left), kept)
                    for offset, kept in _layer(entry, "filters").items()
                ],
            )
        if entry["name"].casefold() in tables.taken:
            corner = f"{get_column_letter(left + cols)}{top + rows}"
            table = Table(
                id=1,
                displayName=entry["name"],
                ref=f"{get_column_letter(left + 1)}{top + 1}:{corner}",
                headerRowCount=1 if entry.get("headerRow") else 0,
                totalsRowCount=1 if entry.get("totalRow") else None,
                tableColumns=_table_columns(content, results, merges, entry, tables),
            )
            table.autoFilter = auto
            table.tableStyleInfo = TableStyleInfo(
                name=_excel_table_style(sheet.parent, spec, theme) if spec else None,
                showFirstColumn=entry.get("firstColumn") is True,
                showLastColumn=entry.get("lastColumn") is True,
                showRowStripes=entry.get("rowStripes") is True,
                showColumnStripes=entry.get("columnStripes") is True,
            )
            sheet.add_table(table)
            # The style's white text is for the style's dark fill, which only
            # its header, total, first and last column have.
            edges = {
                *((row, col) for row in (0, rows - 1) for col in range(cols)),
                *((row, col) for row in range(rows) for col in (0, cols - 1)),
            }
            filled = []
            for row, col in edges if spec else ():
                here = (top + row, left + col)
                own = _effective_style(
                    _layer(content, "columns"),
                    lines,
                    _layer(content, "cellStyles"),
                    *here,
                )
                if own.get("fill") and not own.get("color") and not _ink(own, theme):
                    filled.append((row, col, 1, 1, row - header_rows))
            if spec:
                looks = editor_engine.table_looks(spec.parts, shape, filled)
                for (row, col, *_), look in zip(filled, looks, strict=True):
                    if _ink(look, theme):
                        drawn[top + row, left + col] = {"color": "#000000"}
            continue
        # A sheet has room for one filter outside its tables.
        if auto and not sheet.auto_filter.ref:
            sheet.auto_filter = auto
        # Its blank cells too, where there is room for them all.
        height, width = rows, cols
        if height * width > room:
            height = min(rows, used[0] - top + 1)
            width = min(cols, used[1] - left + 1)
        room -= max(height, 0) * max(width, 0)
        if spec is None or room < 0:
            continue
        blocks = {(r, c): (h, w) for r, c, h, w in merges}
        stripe = -header_rows
        asked = []
        for row in range(height):
            for col in range(width):
                row_span, col_span = blocks.get((top + row, left + col), (1, 1))
                spans = min(row_span, rows - row), min(col_span, cols - col)
                asked.append((row, col, *spans, stripe))
            # A hidden row isn't counted toward the stripes.
            is_shown = (
                top + row not in hidden
                and _layer(lines, str(top + row)).get("hidden") is not True
            )
            stripe += is_shown or row < header_rows
        looks = editor_engine.table_looks(spec.parts, shape, asked)
        for (row, col, *_), look in zip(asked, looks, strict=True):
            drawn[top + row, left + col] = look
    return drawn


def _column_names(
    content: dict,
    results: dict,
    merges: list[tuple[int, int, int, int]],
    entry: dict,
) -> list[str] | None:
    """The names of an Excel table's columns, or ``None`` where Excel takes no
    table for these cells: it has no merged cells or results that fill several
    in one, a row at least under its header, and a header of different words,
    which name its columns."""
    cells = _layer(content, "cells")
    at = _cell_coords(entry.get("cell"))
    rows, cols = entry.get("rows"), entry.get("cols")
    if at is None or not isinstance(rows, int) or not isinstance(cols, int):
        return None
    top, left = at
    header, total = entry.get("headerRow") is True, entry.get("totalRow") is True
    if rows < 1 + header + total:
        return None
    blocks = [
        *merges,
        *(
            (*coords, *result["fills"])
            for key, result in results.items()
            if result.get("fills") and (coords := _cell_coords(key)) is not None
        ),
    ]
    if any(
        r < top + rows and top < r + h and c < left + cols and left < c + w
        for r, c, h, w in blocks
    ):
        return None
    names: dict[str, str] = {}
    for index in range(cols):
        name: Any = f"Column{index + 1}"
        if header:
            name = cells.get(f"{top}:{left + index}")
            if not isinstance(name, str) or name.startswith("="):
                return None
            name = name.removeprefix("'")
        if not name.strip() or len(name) > 255 or not name.isprintable():
            return None
        if name.casefold() in names:
            return None
        names[name.casefold()] = name
    return list(names.values())


def _table_columns(
    content: dict,
    results: dict,
    merges: list[tuple[int, int, int, int]],
    entry: dict,
    tables: _Tables,
) -> list[TableColumn]:
    """An Excel table's columns, each with what the total row's cell under it
    holds, which Excel keeps here too."""
    top, left = _cell_coords(entry["cell"]) or (0, 0)
    columns = []
    for index, name in enumerate(_column_names(content, results, merges, entry) or ()):
        column = TableColumn(id=index + 1, name=name)
        key = f"{top + entry['rows'] - 1}:{left + index}"
        last = _layer(content, "cells").get(key) if entry.get("totalRow") else None
        if isinstance(last, str) and last.startswith("="):
            column.totalsRowFunction = "custom"
            formula, _ = tables.spelled(content, key, last)
            column.totalsRowFormula = TableFormula(attr_text=formula.removeprefix("="))
        elif isinstance(last, str):
            column.totalsRowLabel = last.removeprefix("'")
        columns.append(column)
    return columns


def _filter_column(
    content: dict, offset: int, body: tuple[int, int], kept: dict
) -> FilterColumn:
    """A column's filter as Excel keeps one: the values it shows as the cells
    in the table's ``body`` show them, dates by their day, or conditions."""
    if conditions := kept.get("conditions"):
        tests = []
        for condition in conditions:
            operator, before, after = _EXCEL_TESTS[condition["test"]]
            value = condition["value"]
            text = re.sub(r"([~*?])", r"~\1", _plain_text(value))
            tests.append(CustomFilter(operator=operator, val=f"{before}{text}{after}"))
        together = len(tests) > 1 and kept.get("any") is not True
        return FilterColumn(
            colId=offset,
            customFilters=CustomFilters(_and=together or None, customFilter=tests),
        )
    number_format = _number_format_at(content, body[0], body[1] + offset) or {}
    texts: list[str] = []
    days: list[DateGroupItem] = []
    for value in kept.get("values", ()):
        number = not isinstance(value, (str, bool))
        when = (
            from_excel(value)
            if number
            and number_format.get("type") == "date"
            and 0 <= value < _PAST_LAST_DAY
            else None
        )
        if isinstance(when, datetime):
            parts = ("year", "month", "day", "hour", "minute", "second")
            size = 3 if when.time() == datetime.min.time() else 6
            days.append(
                DateGroupItem(
                    **{part: getattr(when, part) for part in parts[:size]},
                    dateTimeGrouping=parts[size - 1],
                )
            )
        else:
            shown = _number_text(value, number_format) if number else None
            texts.append(shown or _plain_text(value))
    return FilterColumn(
        colId=offset,
        filters=Filters(
            blank=kept.get("blanks") or None, filter=texts, dateGroupItem=days
        ),
    )


def _plain_text(value: str | float) -> str:
    """A value with no number format, as a filter writes it."""
    if isinstance(value, bool):
        return str(value).upper()
    return value if isinstance(value, str) else f"{value:.15g}"


def _excel_table_style(workbook: Workbook, spec: TableStyleSpec, theme: dict) -> str:
    """A table style as one of the workbook's own, under its name here, which
    the reader knows it by; added the first time a table is in it."""
    styles: Any = workbook._table_styles
    if all(style.name != spec.name for style in styles.tableStyle):
        elements = []
        for part, look in spec.parts.items():
            sides = {
                _EXCEL_SIDES.get(side, side): _side(edge, theme)
                for side, edge in look.get("border", {}).items()
                if edge["style"] != "none"
            }
            colors = theme.get("colors") or {}
            fill = _color(look.get("fill"), colors)
            ink = _color(look.get("color"), colors) or _ink(look, theme)
            marks = [look.get(key) for key in ("bold", "italic", "underline", "strike")]
            drawn = DifferentialStyle(
                font=Font(
                    name=None,
                    sz=None,
                    family=None,
                    scheme=None,
                    b=look.get("bold"),
                    i=look.get("italic"),
                    u="single" if look.get("underline") else None,
                    strike=look.get("strike"),
                    color=ink,
                )
                if any(marks) or ink
                else None,
                # A table style's solid fill is its background.
                fill=PatternFill(fill_type="solid", bgColor=fill, fgColor=fill)
                if fill
                else None,
                border=Border(**sides) if sides else None,
            )
            elements.append(
                TableStyleElement(
                    type=_EXCEL_TABLE_PARTS[part],
                    size=look.get("size"),
                    dxfId=workbook._differential_styles.add(drawn),
                )
            )
        styles.tableStyle = [
            *styles.tableStyle,
            TableStyle(
                name=spec.name,
                pivot=False,
                count=len(elements),
                tableStyleElement=elements,
            ),
        ]
    return spec.name


def _sheet_title(title: str) -> str:
    cleaned = title.translate(str.maketrans("", "", "[]:*?/\\")).strip()
    return cleaned[:31] or "Sheet1"


def _unique_title(title: str, used: set[str]) -> str:
    """Worksheet titles must be unique within a workbook. Names are already
    de-duplicated on write, but a hand-edited payload can still collide, and
    openpyxl would raise."""
    candidate = title
    counter = 1
    while candidate.casefold() in used:
        counter += 1
        suffix = f" {counter}"
        candidate = f"{title[: 31 - len(suffix)].strip()}{suffix}"
    used.add(candidate.casefold())
    return candidate


def _effective_style(
    columns: dict, lines: dict, cell_styles: dict, r: int, c: int
) -> dict[str, Any]:
    """A cell's look: its row's, then its column's, then its own, later
    layers winning per key (``resolveCellStyle``)."""
    merged: dict[str, Any] = {}
    for layer in (
        _layer(lines, str(r)),
        _layer(columns, str(c)),
        _layer(cell_styles, f"{r}:{c}"),
    ):
        if isinstance(layer.get("style"), dict):
            merged.update(layer["style"])
    return merged


def _apply_style(target: Any, style: dict[str, Any], theme: dict) -> None:
    """Put a look on a cell, or on a row or a column, whose look a cell in it
    shows until it has one of its own. A look that names a cell style is
    written as that named style, and drawn as the look says: picking the style
    copied its look in, and what was changed since is the cell's own."""
    name = style.get("style")
    cell_style = _CELL_STYLES.get(name) if isinstance(name, str) else None
    if cell_style is not None:
        # Set as openpyxl's ``cell.style`` sets a named style, which a row or
        # a column does not offer.
        named = _named_style(target.parent.parent, cell_style, theme)
        target._style = copy(named.as_tuple())
    colors = theme.get("colors") or {}
    font_kwargs: dict[str, Any] = {}
    if style.get("bold"):
        font_kwargs["bold"] = True
    if style.get("italic"):
        font_kwargs["italic"] = True
    if style.get("underline"):
        font_kwargs["underline"] = "single"
    if style.get("strike"):
        font_kwargs["strike"] = True
    color = _color(style.get("color"), colors) or _ink(style, theme)
    if color:
        font_kwargs["color"] = color
    font_size = style.get("fontSize")
    if isinstance(font_size, (int, float)):
        font_kwargs["size"] = round(font_size * _PX_TO_POINTS, 1)
    font_name = style.get("fontFamily")
    if isinstance(font_name, str) and font_name.startswith("brand:"):
        # A theme font is named by its role, and follows the workbook's theme.
        role = font_name.removeprefix("brand:")
        font_name = (theme.get("fonts") or {}).get(role)
        if font_name:
            font_kwargs["scheme"] = "major" if role == "heading" else "minor"
    if isinstance(font_name, str):
        font_kwargs["name"] = font_name
    # Over a named style, what the look leaves out is taken off too.
    if font_kwargs or cell_style is not None:
        target.font = Font(**font_kwargs)

    fill = _color(style.get("fill"), colors)
    if fill:
        target.fill = PatternFill(start_color=fill, end_color=fill, fill_type="solid")
    elif cell_style is not None:
        target.fill = PatternFill()

    align = style.get("align")
    valign = _VALIGN_MAP.get(style.get("valign") or "")
    if align or valign:
        target.alignment = Alignment(horizontal=align, vertical=valign)

    border = style.get("border")
    sides: dict[str, Side] = {}
    for edge in ("top", "right", "bottom", "left"):
        spec = border.get(edge) if isinstance(border, dict) else None
        if isinstance(spec, dict):
            sides[edge] = _side(spec, theme)
    if sides or cell_style is not None:
        target.border = Border(**sides)

    fmt = style.get("format")
    if isinstance(fmt, dict):
        number_format = _number_format(fmt)
        if number_format:
            target.number_format = number_format


def _named_style(workbook: Workbook, spec: CellStyleSpec, theme: dict) -> NamedStyle:
    """A cell style as the workbook's named style, under the name Excel shows
    it by, in the theme's values; added the first time a sheet uses it."""
    if spec.group == "themed":
        role, _, share = spec.name.partition("-")
        accent = SLOTS_BY_ROLE[role].office.title()
        name = f"{share}% - {accent}" if share else accent
        builtin = _ACCENT_STYLE_IDS[accent] + (int(share) // 20 if share else 0)
    else:
        name = spec.name.replace("-", " ").title()
        builtin = _EXCEL_STYLE_IDS.get(spec.name)
    if name not in workbook.named_styles:
        named = NamedStyle(name=name, builtinId=builtin)
        _apply_style(named, spec.look, theme)
        workbook.add_named_style(named)
    return workbook._named_styles[name]


def _side(edge: dict[str, Any], theme: dict) -> Side:
    color = _color(edge.get("color"), theme.get("colors") or {})
    return Side(style=edge.get("style", "thin"), color=color or "FF000000")


def _ink(style: dict[str, Any], theme: dict) -> str | None:
    """White, for text on a dark fill that says no color, as the grid draws
    it."""
    fill = style.get("fill")
    if style.get("color") or not isinstance(fill, str):
        return None
    drawn = theme_hex(fill, theme.get("colors") or {}) or hex_on_white(fill)
    return "FFFFFFFF" if drawn and white_reads_on(drawn) else None


def _color(value: Any, colors: dict[str, str]) -> Color | str | None:
    """A kept color for openpyxl: a theme color as the workbook's own, where it
    has the file's theme (``colors``); any other as an 8-char ARGB, as it looks
    on a white sheet (:func:`~app.schemas.color.hex_on_white`). openpyxl raises on any other length, and a renderer
    must not 500 over one bad formatting entry — invalid colors are simply
    dropped."""
    if colors and (themed := excel_theme_color(value)):
        return Color(**themed)
    if isinstance(value, str) and len(value) == 4 and value.startswith("#"):
        # A sheet stored before styles were held to #rrggbb may say #rgb.
        value = "#" + "".join(digit * 2 for digit in value[1:])
    color = hex_on_white(value) if isinstance(value, str) else None
    return None if color is None else f"FF{color[1:].upper()}"


def _number_format(fmt: dict[str, Any]) -> str | None:
    """A format object as the xlsx number format that shows a value the way
    the grid does (``formatCellValue``): a plain number ungrouped unless it
    asks for grouping, a currency grouped unless it asks not to be, and a
    negative in red, in parentheses or both, as a second section."""
    kind = fmt.get("type")
    if kind == "date":
        return _DATE_FORMATS.get(fmt.get("pattern") or "iso", "yyyy-mm-dd")
    decimals = fmt.get("decimals")
    places = (
        f".{'0' * min(decimals, 10)}"
        if isinstance(decimals, int) and not isinstance(decimals, bool) and decimals > 0
        else ""
    )
    if kind == "percent":
        return f"0{places}%"
    if kind not in ("fixed", "currency"):
        return None  # "plain" and unknowns: leave the default General format
    body = ("#,##0" if fmt.get("grouping", kind == "currency") else "0") + places
    if kind == "currency":
        code = str(fmt.get("currency") or "USD")
        symbol = CURRENCY_SYMBOLS.get(code)
        body = f"[${symbol}]{body}" if symbol else f"[${code}] {body}"
    negatives = fmt.get("negatives")
    negative = {
        "parens": f"({body})",
        "red": f"[Red]-{body}",
        "redParens": f"[Red]({body})",
    }.get(negatives if isinstance(negatives, str) else "")
    return f"{body};{negative}" if negative else body
