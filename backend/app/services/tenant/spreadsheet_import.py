"""Read a CSV, XLSX, XLS, ODS or Numbers file into the shape a spreadsheet file holds.

A text table is read here. A workbook is read in a worker process of its own
(:mod:`app.services.sheet_worker`), held to a memory bound and a time limit
and refused as soon as it passes the cell budget: the xlsx reading there is the
inverse of :mod:`app.services.export.spreadsheet`, and the two have to agree
about how a fill, a border or a currency format is spelled.

The result goes through ``normalize_spreadsheet_content``, so an imported
sheet arrives in exactly the shape a created one does rather than in a second
shape that has to be kept in step with the first. A sheet the normalizer
renames, because its name collides with another's or is not one the grid can
hold, takes the workbook's formulas with it.
"""

from __future__ import annotations

import atexit
import codecs
import csv
import io
import math
import re
import tempfile
import threading
import zipfile
from itertools import product
from pathlib import Path
from typing import Any

from app.core.messages import FileMessages
from app.core.table_styles import (
    TABLE_STYLES_BY_NAME,
    TableShape,
    TableStyleSpec,
    over_table,
    table_cell_look,
)
from app.schemas.color import SLOTS_BY_OFFICE
from app.schemas.tenant.brand import Theme
from app.services.export.office_theme import EXCEL_ORDER
from app.services.sheet_worker import sheet_prefix
from app.services.tenant import brand
from app.services.tenant.files_spreadsheet import (
    MAX_COLS,
    MAX_ROWS,
    MAX_SHEETS,
    FileContentError,
    normalize_spreadsheet_content,
)
from app.services.worker_pool import Pool, PoolError

# The grid a new sheet comes with. An imported sheet is at least this big, so
# a three-row CSV opens as something there is room to work in rather than as a
# three-row grid.
_FLOOR_ROWS = 100
_FLOOR_COLS = 26

# The point past which a file is not a spreadsheet somebody is editing by
# hand. Reached, the import is refused rather than trimmed: a workbook that
# came back missing the rows past some line, reported as imported, is worse
# than one that did not come back at all.
MAX_IMPORT_CELLS: int = 500_000

# The most coordinates one ``.xls`` or ``.ods`` import will look at. A sheet
# declares the rectangle it covers, and that rectangle can be enormously
# larger than the cells it actually holds — every coordinate inside one still
# costs a read. Measured from the declared rectangle before anything is read,
# so a sheet that would take too long never starts.
MAX_IMPORT_SCAN: int = 2_000_000

# The most a workbook's parts may add up to once decompressed, read from the
# sizes its zip directory declares before the workbook is opened.
MAX_IMPORT_XLSX_BYTES: int = 100 * 1024 * 1024

#: At most this many of a sheet's cells are given their table's look.
_MAX_DRAWN_CELLS = 200_000

#: A table of text, read as one sheet. Such a file becomes a spreadsheet
#: rather than an uploaded file, which cannot hold it.
TEXT_TABLE_SUFFIXES = (".csv", ".tsv")

#: Workbooks, read by the worker.
WORKBOOK_SUFFIXES = (".xlsx", ".xlsm", ".xls", ".ods", ".numbers")


def parse_spreadsheet_file(
    filename: str, data: bytes, *, strict: bool = False
) -> list[dict[str, Any]]:
    """:func:`parse_workbook`'s sheets, for a spreadsheet with a theme of its
    own, which a color of the file's theme then follows, as in Excel."""
    return parse_workbook(filename, data, strict=strict)[0]


def parse_workbook(
    filename: str, data: bytes, *, strict: bool = False
) -> tuple[list[dict[str, Any]], Theme | None]:
    """The sheets a file holds, in canonical workbook form, and its theme
    where a cell uses it. ``strict``
    refuses a text table whose encoding isn't read whole, rather than
    reading what it can of it.

    Raises :class:`FileContentError` for anything that is not a
    spreadsheet this can read.
    """
    name = (filename or "").strip()
    lower = name.lower()
    base = name.rsplit("/", 1)[-1].rsplit(".", 1)[0] or "Imported"

    theme = None
    if lower.endswith(TEXT_TABLE_SUFFIXES):
        raw = [_parse_csv(data, base, tab=lower.endswith(".tsv"), strict=strict)]
    elif lower.endswith(WORKBOOK_SUFFIXES):
        raw, theme = _parse_workbook(data, suffix=lower[lower.rindex(".") :])
    else:
        raise FileContentError(FileMessages.SPREADSHEET_UNREADABLE_FILE)

    if not raw:
        raise FileContentError(FileMessages.SPREADSHEET_UNREADABLE_FILE)

    for sheet in raw:
        _draw_tables(sheet)
    # One trip through the normalizer the create/patch paths use, so an
    # imported sheet is the same kind of object as any other.
    sheets = normalize_spreadsheet_content(
        {"schema_version": 3, "kind": "spreadsheet", "sheets": raw}
    )["sheets"]
    renamed = _Renamed([sheet["name"] for sheet in raw], sheets)
    for sheet in sheets:
        for key, value in sheet["cells"].items():
            if isinstance(value, str) and value.startswith("="):
                sheet["cells"][key] = _FORMULA_PARTS.sub(renamed.rewrite, value)
    return sheets, theme


def _draw_tables(sheet: dict[str, Any]) -> None:
    """A sheet's cells in the look of the tables around them whose style was
    made in the workbook, each under its own format: the grid keeps a table in
    one of its own styles alone."""
    room = _MAX_DRAWN_CELLS
    for table in (sheet.get("tables") or {}).values():
        look = table.pop("look", None)
        rows, cols = table["rows"], table["cols"]
        if not look or table["style"] in TABLE_STYLES_BY_NAME or rows * cols > room:
            continue
        room -= rows * cols
        spec = TableStyleSpec(table["style"], "", "", look)
        shape = TableShape(
            rows=rows,
            cols=cols,
            header_rows=int("headerRow" in table),
            total_row="totalRow" in table,
            first_column="firstColumn" in table,
            last_column="lastColumn" in table,
            row_stripes="rowStripes" in table,
            column_stripes="columnStripes" in table,
        )
        top, left = (int(at) for at in table["cell"].split(":"))
        for row, col in product(range(rows), range(cols)):
            entry = sheet["cellStyles"].setdefault(f"{top + row}:{left + col}", {})
            entry["style"] = over_table(
                table_cell_look(spec, shape, row, col), entry.get("style") or {}
            )


# ── formulas ─────────────────────────────────────────────────────────────────

#: The parts of a formula an import may rewrite: a string, which it leaves as
#: it is; a quoted sheet name or a bare name, either followed by ``!`` when it
#: names a sheet. Each always takes the whole run it starts, and a bare name
#: starts only where no name was already running, so every character is
#: looked at once.
_FORMULA_PARTS = re.compile(
    r'"[^"]*+(?:""[^"]*+)*+"?'
    r"|'[^']*+(?:''[^']*+)*+'?!?"
    r"|(?<![A-Za-z0-9_.\u007f-\U0010ffff])"
    r"[A-Za-z_\u007f-\U0010ffff][A-Za-z0-9_.\u007f-\U0010ffff]*+!?"
)
#: Excel's mark on a function newer than its file format, and on a name a LET
#: or LAMBDA makes up, which the grid does not spell.
_FUNCTION_PREFIXES = re.compile(r"^(?:_xl(?:fn|ws|pm|op|eta)\.)+")


class _Renamed:
    """The names a workbook's sheets were given on import, by the names they
    had: ``rewrite`` points a formula's references at them and drops
    Excel's prefixes from its names."""

    def __init__(self, names: list[str], sheets: list[dict[str, Any]]) -> None:
        self.exact: dict[str, str] = {}
        self.folded: dict[str, str] = {}
        for name, sheet in zip(names, sheets, strict=False):
            self.exact.setdefault(name, sheet["name"])
            self.folded.setdefault(name.lower(), sheet["name"])

    def rewrite(self, match: re.Match[str]) -> str:
        part = match.group()
        if part.startswith('"'):
            return part
        if not part.endswith("!"):
            return part if part.startswith("'") else _FUNCTION_PREFIXES.sub("", part)
        spelled = part[:-1]
        if spelled.startswith("'"):
            spelled = spelled[1:-1].replace("''", "'")
        # A name another app told apart by case alone is the one it spelled.
        now = self.exact.get(spelled) or self.folded.get(spelled.lower())
        return (
            part if now is None or now.lower() == spelled.lower() else sheet_prefix(now)
        )


# ── CSV ──────────────────────────────────────────────────────────────────────


def decode_text(data: bytes) -> str | None:
    """Text from bytes in an encoding read whole: UTF-8, UTF-16 where the
    file starts with its mark, or cp1252, which a file exported by an older
    tool often is. ``None`` for bytes none of them reads as text."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encodings: tuple[str, ...] = ("utf-16",)
    else:
        encodings = ("utf-8-sig", "cp1252")
    for encoding in encodings:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        return None if "\x00" in text else text
    return None


def _parse_csv(data: bytes, name: str, *, tab: bool, strict: bool) -> dict[str, Any]:
    text = decode_text(data)
    if text is None:
        # Into a workbook that keeps the original, a mangled accent is a
        # better outcome than a refused import; a conversion keeps nothing
        # else, so it refuses.
        if strict:
            raise FileContentError(FileMessages.SPREADSHEET_UNREADABLE_FILE)
        text = data.decode("utf-8", errors="replace")
    delimiter = "\t" if tab else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    cells: dict[str, Any] = {}
    rows = 0
    cols = 0
    for r, record in enumerate(reader):
        if r >= MAX_ROWS:
            raise FileContentError(FileMessages.SPREADSHEET_FILE_TOO_LARGE)
        rows = r + 1
        for c, value in enumerate(record):
            if c >= MAX_COLS:
                raise FileContentError(FileMessages.SPREADSHEET_FILE_TOO_LARGE)
            cols = max(cols, c + 1)
            if value == "":
                continue
            if len(cells) >= MAX_IMPORT_CELLS:
                raise FileContentError(FileMessages.SPREADSHEET_FILE_TOO_LARGE)
            cells[f"{r}:{c}"] = _scalar(value)
    return {
        "name": name,
        "cells": cells,
        "dimensions": _dimensions(rows, cols),
    }


# What a plain number looks like, matching ``parseCellInput`` in
# ``frontend/src/lib/spreadsheet/csv.ts``. A number pasted from the clipboard
# and the same number read from a file have to become the same value.
_NUMERIC_RE = re.compile(r"^-?\d*\.?\d+([eE][-+]?\d+)?$")


def _scalar(text: str) -> Any:
    """A CSV field as the value it spells.

    A field is data, not a formula: one starting with ``=`` is kept as the
    text it is, behind the leading apostrophe that marks text in the grid, as
    is one already starting with an apostrophe, which would otherwise lose
    it. A leading zero also keeps the field as text: ``00123`` is a part
    number, a postcode or an extension far more often than it is the number
    123, and turning it into one cannot be undone.
    """
    trimmed = text.strip()
    if trimmed == "":
        return ""
    if text.startswith(("=", "'")):
        return f"'{text}"
    lower = trimmed.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if _NUMERIC_RE.match(trimmed):
        if trimmed.startswith("0") and not trimmed.startswith("0.") and trimmed != "0":
            return trimmed
        try:
            number = float(trimmed)
        except ValueError:
            return text
        if not math.isfinite(number):
            return text
        if number == int(number) and "." not in trimmed and "e" not in lower:
            return int(number)
        return number
    return text


# ── workbooks, in a worker ───────────────────────────────────────────────────

_HANDLER = Path(__file__).parent.parent / "sheet_worker.py"
#: How long one workbook may take to read.
_TIME_MS = 60_000
_IDLE_SECONDS = 300
#: A theme's colors as the worker is told them.
_THEME_SLOTS = [
    [office, slot.role, dict(slot.steps)]
    for office in EXCEL_ORDER
    for slot in (SLOTS_BY_OFFICE[office],)
]
_ADDRESS_SPACE_BYTES = 1536 * 1024 * 1024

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
                arguments=[
                    str(MAX_IMPORT_CELLS),
                    str(MAX_ROWS),
                    str(MAX_COLS),
                    str(MAX_IMPORT_SCAN),
                    str(_ADDRESS_SPACE_BYTES),
                ],
                size=1,
                time_ms=_TIME_MS,
                idle_seconds=_IDLE_SECONDS,
            )
        return _pool


def shutdown() -> None:
    """Stop the pool's worker; the next workbook starts a new pool."""
    global _pool
    with _pool_lock:
        pool, _pool = _pool, None
    if pool is not None:
        pool.shutdown()


def _refuse_oversized_package(data: bytes) -> None:
    """Refuse a zipped workbook whose parts declare more than one import
    reads."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            declared = sum(info.file_size for info in package.infolist())
    except zipfile.BadZipFile as exc:
        raise FileContentError(FileMessages.SPREADSHEET_UNREADABLE_FILE) from exc
    if declared > MAX_IMPORT_XLSX_BYTES:
        raise FileContentError(FileMessages.SPREADSHEET_FILE_TOO_LARGE)


def _parse_workbook(
    data: bytes, *, suffix: str
) -> tuple[list[dict[str, Any]], Theme | None]:
    """The sheets of a workbook and its theme, read by the worker."""
    if suffix != ".xls":
        _refuse_oversized_package(data)
    if len(data) > MAX_IMPORT_XLSX_BYTES:
        raise FileContentError(FileMessages.SPREADSHEET_FILE_TOO_LARGE)
    with tempfile.NamedTemporaryFile(suffix=suffix) as copy:
        copy.write(data)
        copy.flush()
        try:
            read = _the_pool().ask({"path": copy.name, "theme_slots": _THEME_SLOTS})
        except PoolError as exc:
            raise FileContentError(FileMessages.SPREADSHEET_FILE_TOO_LARGE) from exc
    if read.get("too_large"):
        raise FileContentError(FileMessages.SPREADSHEET_FILE_TOO_LARGE)
    if "sheets" not in read:
        raise FileContentError(FileMessages.SPREADSHEET_UNREADABLE_FILE)
    if len(read["sheets"]) > MAX_SHEETS:
        raise FileContentError(FileMessages.SPREADSHEET_FILE_TOO_LARGE)
    given = read.get("theme")
    theme = given and brand.office_theme(given["name"], given["colors"], given["fonts"])
    return [
        {
            **sheet,
            "dimensions": _dimensions(*sheet["extent"]),
            # Cells read as the text they showed are read as a text table's are.
            **(
                {"cells": {key: _scalar(raw) for key, raw in sheet["cells"].items()}}
                if sheet.get("text")
                else {}
            ),
        }
        for sheet in read["sheets"]
    ], theme


def _dimensions(rows: int, cols: int) -> dict[str, int]:
    """A grid big enough for the content and big enough to work in."""
    return {
        "rows": min(max(rows, _FLOOR_ROWS), MAX_ROWS),
        "cols": min(max(cols, _FLOOR_COLS), MAX_COLS),
    }
