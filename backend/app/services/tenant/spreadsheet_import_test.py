"""Tests for reading a spreadsheet file into the workbook shape.

The ones that matter most go out through the renderer and back in, because
import and export only stay agreed about how a fill or a currency is spelled
while something checks that they do.
"""

import io
import struct
import zipfile
from datetime import datetime
from typing import Any

import numbers_parser
import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import DataBarRule
from openpyxl.styles import Color, Font, PatternFill
from openpyxl.styles.differential import DifferentialStyle
from openpyxl.styles.table import TableStyle, TableStyleElement
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.filters import (
    AutoFilter,
    CustomFilter,
    CustomFilters,
    FilterColumn,
    Filters,
    Top10,
)
from openpyxl.worksheet.table import Table, TableStyleInfo

from app.core.messages import FileMessages
from app.services.export.spreadsheet import render_xlsx
from app.services.tenant.files_spreadsheet import (
    FileContentError,
    normalize_spreadsheet_content,
)
from app.services.tenant.spreadsheet_import import decode_text, parse_spreadsheet_file


def _sheets(filename: str, data: bytes, **kwargs: Any) -> list[dict[str, Any]]:
    return parse_spreadsheet_file(filename, data, **kwargs)["sheets"]


def workbook(**sheet) -> dict:
    """A canonical one-sheet workbook, normalized the way a stored one is."""
    base = {
        "id": "s1",
        "name": "Budget",
        "dimensions": {"rows": 5, "cols": 3},
        "cells": {},
        "columns": {},
        "rows": {},
        "cellStyles": {},
        "frozen": {"rows": 0, "cols": 0},
    }
    base.update(sheet)
    return normalize_spreadsheet_content(
        {"schema_version": 3, "kind": "spreadsheet", "sheets": [base]}
    )


# ── CSV and text ─────────────────────────────────────────────────────────────


def test_csv_and_text_read_as_what_they_say() -> None:
    for case, filename, data, cells in [
        ("empty-fields", "x.csv", b"a,,c\n", {"0:0": "a", "0:2": "c"}),
        ("tsv", "x.tsv", b"a\tb\n", {"0:0": "a", "0:1": "b"}),
        # ``00123`` is a part number or a postcode far more often than it is
        # the number 123, and making it one cannot be undone.
        (
            "leading-zero",
            "x.csv",
            b"00123,0,0.5,123\n",
            {"0:0": "00123", "0:1": 0, "0:2": 0.5, "0:3": 123},
        ),
        (
            "booleans",
            "x.csv",
            b"TRUE,false,Maybe\n",
            {"0:0": True, "0:1": False, "0:2": "Maybe"},
        ),
        # The rule lives twice — here and in ``parseCellInput`` on the client —
        # so this is the check that the two still say the same thing.
        (
            "clipboard-rule",
            "x.csv",
            b" 42 ,1e3,-7,.7,-.25,1e309\n",
            {
                "0:0": 42,
                "0:1": 1000.0,
                "0:2": -7,
                "0:3": 0.7,
                "0:4": -0.25,
                "0:5": "1e309",
            },
        ),
        # A field is data: one that would read as a formula stays the text it
        # is, behind the apostrophe that marks text, and one that starts with
        # an apostrophe keeps it.
        (
            "formula-text",
            "x.csv",
            b"=A1,=1+1,'quoted, =A1\n",
            {"0:0": "'=A1", "0:1": "'=1+1", "0:2": "''quoted", "0:3": " =A1"},
        ),
    ]:
        got = _sheets(filename, data)[0]["cells"]
        assert got == cells, (case, got)

    # A file from an older tool is worth a mangled accent, not a refusal.
    sheets = _sheets("x.csv", "café".encode("cp1252"))
    assert sheets[0]["cells"]["0:0"].startswith("caf")

    # A three-row CSV should not open as a three-row grid.
    sheets = _sheets("x.csv", b"a\nb\nc\n")
    assert sheets[0]["dimensions"]["rows"] >= 100
    assert sheets[0]["dimensions"]["cols"] >= 26

    # Text is read whole or not at all.
    for case, data, text in [
        ("utf-8", "café".encode(), "café"),
        ("cp1252", "café".encode("cp1252"), "café"),
        ("utf-16", "café".encode("utf-16"), "café"),
        ("no-encoding", b"caf\x81", None),
        ("binary", b"a\x00b", None),
    ]:
        assert decode_text(data) == text, case


# ── XLSX, through the renderer and back ──────────────────────────────────────


def test_an_xlsx_round_trip_keeps_values_looks_formats_panes_and_tabs() -> None:
    content = workbook(
        cells={"0:0": "Item", "1:0": "Widget", "1:1": 12.5, "2:1": "=B2*2"}
    )
    back = _sheets("b.xlsx", render_xlsx(content, title="Budget"))
    assert back[0]["cells"] == content["sheets"][0]["cells"]

    look = {
        "bold": True,
        "italic": True,
        "fill": "#ffee88",
        "color": "#223344",
        "align": "center",
        "valign": "middle",
        "fontFamily": "Georgia",
    }
    content = workbook(cells={"0:0": "Item"}, cellStyles={"0:0": {"style": look}})
    back = _sheets("b.xlsx", render_xlsx(content, title="Budget"))
    assert back[0]["cellStyles"]["0:0"]["style"] == look

    content = workbook(
        cells={"0:0": 12.5},
        cellStyles={
            "0:0": {"format": {"type": "currency", "currency": "USD", "decimals": 2}}
        },
    )
    back = _sheets("b.xlsx", render_xlsx(content, title="Budget"))
    fmt = back[0]["cellStyles"]["0:0"]["format"]
    assert fmt["type"] == "currency"
    assert fmt["currency"] == "USD"
    assert fmt["decimals"] == 2

    # A percent keeps its decimals.
    content = workbook(
        cells={"0:0": 0.25},
        cellStyles={"0:0": {"format": {"type": "percent", "decimals": 1}}},
    )
    back = _sheets("b.xlsx", render_xlsx(content, title="Budget"))
    assert back[0]["cellStyles"]["0:0"]["format"] == {
        "type": "percent",
        "decimals": 1,
    }

    # A column's and a row's own look and format come back on the line, for
    # the cells nobody wrote in yet.
    amount = {"type": "currency", "currency": "EUR", "decimals": 2}
    content = workbook(
        cells={"0:0": "Item"},
        columns={"0": {"width": 140}, "2": {"format": amount, "style": {"bold": True}}},
        rows={"3": {"style": {"fill": "#ffee88"}}},
        frozen={"rows": 1, "cols": 2},
    )
    back = _sheets("b.xlsx", render_xlsx(content, title="Budget"))
    assert back[0]["frozen"] == {"rows": 1, "cols": 2}
    assert back[0]["columns"]["0"]["width"] == 140
    assert back[0]["columns"]["2"]["style"] == {"bold": True}
    assert back[0]["columns"]["2"]["format"]["currency"] == "EUR"
    assert back[0]["rows"]["3"]["style"] == {"fill": "#ffee88"}

    # Excel writes a font on every cell; carrying that over would pin a whole
    # imported sheet to one size and colour.
    content = workbook(cells={"0:0": "plain", "1:1": 3})
    back = _sheets("b.xlsx", render_xlsx(content, title="Budget"))
    assert back[0]["cellStyles"] == {}

    # Every tab of a workbook arrives.
    content = normalize_spreadsheet_content(
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                {"id": "a", "name": "Q1", "cells": {"0:0": "one"}},
                {"id": "b", "name": "Q2", "cells": {"0:0": "two"}},
            ],
        }
    )
    back = _sheets("y.xlsx", render_xlsx(content, title="Year"))
    assert [s["name"] for s in back] == ["Q1", "Q2"]
    assert [s["cells"]["0:0"] for s in back] == ["one", "two"]


def test_an_xlsx_keeps_what_another_app_wrote_into_it() -> None:
    """Formulas with their last results and without Excel's prefixes, an
    array formula's text on its first cell, dates as serial numbers, locale
    currencies, text that only looks like a formula, lines with no colour of
    their own, column ranges, merged cells, and a sheet renamed on the way in
    taking the formulas that name it along."""
    import io
    from datetime import datetime

    from openpyxl import Workbook
    from openpyxl.styles import Border, Side
    from openpyxl.worksheet.dimensions import ColumnDimension
    from openpyxl.worksheet.formula import ArrayFormula

    from app.services.export.spreadsheet import _completed

    book = Workbook()
    ws = book.active
    ws.title = "A  B"  # two spaces, which a sheet name collapses to one
    book.create_sheet("A B")  # so this one has to give way
    ws["A1"] = 2
    ws["B1"] = '=_xlfn.CONCAT("_xlfn.",A1)'
    ws["C1"] = ArrayFormula("C1:C2", "=_xlfn.LET(_xlpm.x,A1:A2,_xlpm.x*2)")
    ws["D1"] = "='A B'!A1+'A  B'!A1+A1"
    ws["E1"] = datetime(2026, 1, 5)
    ws["E1"].number_format = "yyyy-mm-dd"
    for cell, number_format in [
        ("F1", "[$€-407] #,##0.00"),
        ("G1", "#,##0.00 [$CHF]"),
        ("H1", '"$"#,##0.00_);[Red]("$"#,##0.00)'),
        ("I1", "#,##0.0_);(#,##0.0)"),
    ]:
        ws[cell] = -1234.5
        ws[cell].number_format = number_format
    for cell, text, typed in [("J1", "=not", True), ("J2", "'kept", False)]:
        ws[cell] = text
        ws[cell].data_type = "s"
        ws[cell].quotePrefix = typed
    ws["K1"].border = Border(
        left=Side(style="thin"), top=Side(style="hair", color="FF0000FF")
    )
    ws.column_dimensions["L"] = ColumnDimension(ws, min=12, max=14, width=20)
    for cell, value, number_format in [("O1", 0.75, "h:mm"), ("P1", 1.25, "[h]:mm")]:
        ws[cell] = value
        ws[cell].number_format = number_format
    ws.merge_cells("A3:B4")
    # Across the whole row, past the last column a sheet has.
    ws.merged_cells.add("A20:XFD20")
    out = io.BytesIO()
    book.save(out)
    package = _completed(
        out.getvalue(), [{"0:1": {"value": "_xlfn.2"}, "0:2": {"value": 4}}], []
    )

    first, second = _sheets("b.xlsx", package)
    assert (first["name"], second["name"]) == ("A B", "A B 2")
    cells = first["cells"]
    assert cells["0:1"] == '=CONCAT("_xlfn.",A1)'
    assert cells["0:2"] == "=LET(x,A1:A2,x*2)"
    assert cells["0:3"] == "='A B 2'!A1+'A B'!A1+A1"
    assert first["cached"] == {"0:1": "_xlfn.2", "0:2": 4}
    assert cells["0:4"] == (datetime(2026, 1, 5) - datetime(1899, 12, 30)).days
    assert (cells["0:9"], cells["1:9"]) == ("'=not", "''kept")
    formats = {key: entry.get("format") for key, entry in first["cellStyles"].items()}
    assert formats["0:4"] == {"type": "date", "pattern": "iso"}
    assert formats["0:5"] == {
        "type": "currency",
        "currency": "EUR",
        "decimals": 2,
        "grouping": True,
    }
    assert formats["0:6"]["currency"] == "CHF"
    assert formats["0:7"] == {
        "type": "currency",
        "currency": "USD",
        "decimals": 2,
        "grouping": True,
        "negatives": "redParens",
    }
    assert formats["0:8"] == {
        "type": "fixed",
        "decimals": 1,
        "grouping": True,
        "negatives": "parens",
    }
    assert first["cellStyles"]["0:10"]["style"]["border"] == {
        "left": {"style": "thin", "color": "#000000"},
        "top": {"style": "thin", "color": "#0000ff"},
    }
    assert [first["columns"][str(index)]["width"] for index in (11, 12, 13)] == [
        140
    ] * 3
    assert first["merges"] == {"2:0": {"rows": 2, "cols": 2}}
    # A time of day is kept as the clock it showed; a count of hours stays a
    # number.
    assert (cells["0:14"], cells["0:15"]) == ("18:00:00", 1.25)


# ── refusing what cannot be carried whole ────────────────────────────────────


def test_what_cannot_be_read_or_carried_whole_is_refused(monkeypatch) -> None:
    """A workbook that came back missing everything past some line, reported
    as imported, is worse than one that did not come back. The shape is judged
    from what the file declares, before anything in it is read."""
    import io
    import zipfile

    from openpyxl import Workbook

    from app.services.tenant import spreadsheet_import

    def xlsx(book: Workbook) -> bytes:
        buffer = io.BytesIO()
        book.save(buffer)
        return buffer.getvalue()

    with pytest.raises(FileContentError):
        _sheets("broken.xlsx", b"not a zip at all")
    for filename, data, kwargs in [
        ("broken.xls", b"not a workbook", {}),
        ("broken.csv", b"a,b\nc\x00,d\n", {"strict": True}),
    ]:
        with pytest.raises(FileContentError) as refused:
            _sheets(filename, data, **kwargs)
        assert refused.value.code == FileMessages.SPREADSHEET_UNREADABLE_FILE, filename

    too_many_tabs = Workbook()
    for index in range(70):
        too_many_tabs.create_sheet(f"S{index}")
    past_the_grid = Workbook()
    past_the_grid.active["A200000"] = 1  # one cell, a rectangle past the grid
    for case, book in [
        ("too-many-tabs", too_many_tabs),
        ("past-the-grid", past_the_grid),
    ]:
        with pytest.raises(FileContentError) as refused:
            _sheets("big.xlsx", xlsx(book))
        assert refused.value.code == FileMessages.SPREADSHEET_FILE_TOO_LARGE, case

    with monkeypatch.context() as patch:
        # A budget small enough to trip on a file this test can afford to build.
        patch.setattr(spreadsheet_import, "MAX_IMPORT_CELLS", 500)
        row = b",".join(b"x" for _ in range(50)) + b"\n"
        with pytest.raises(FileContentError) as refused:
            _sheets("big.csv", row * 40)
        assert refused.value.code == FileMessages.SPREADSHEET_FILE_TOO_LARGE

    # Judged from the sizes the package declares, before the workbook opens.
    with monkeypatch.context() as patch:
        patch.setattr(spreadsheet_import, "MAX_IMPORT_XLSX_BYTES", 1024)
        patch.setattr(
            spreadsheet_import,
            "_the_pool",
            lambda: pytest.fail("the workbook was opened"),
        )
        with pytest.raises(FileContentError) as refused:
            _sheets("big.xlsx", xlsx(Workbook()))
        assert refused.value.code == FileMessages.SPREADSHEET_FILE_TOO_LARGE

    # A small file can declare a sheet of more cells than an import takes. It
    # is read a cell at a time and refused once past the budget, without
    # reading the rest: what follows here is not even finished XML, which
    # reading on would have found.
    cells = "<c><v>1</v></c>" * 12
    sheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        + "".join(f'<row r="{r}">{cells}</row>' for r in range(1, 50_001))
        + "<row"
    )
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(xlsx(Workbook()))) as small,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as declaring,
    ):
        for info in small.infolist():
            declaring.writestr(
                info.filename,
                sheet
                if info.filename == "xl/worksheets/sheet1.xml"
                else small.read(info),
            )
    assert len(out.getvalue()) < 200_000 < len(sheet) // 40
    with pytest.raises(FileContentError) as refused:
        _sheets("declaring.xlsx", out.getvalue())
    assert refused.value.code == FileMessages.SPREADSHEET_FILE_TOO_LARGE


def _ods(rows: list[list[str]], *, name: str = "Budget", repeat_last: int = 1) -> bytes:
    """An OpenDocument spreadsheet holding ``rows`` of text, numbers and
    formulas (``of:=…``, or ``of:=…@yyyy-mm-dd`` for one that showed that
    date, or ``of:=…|2`` for one that filled two rows), its last row repeated ``repeat_last`` times."""
    import io
    import zipfile

    def cell(value: str) -> str:
        if value.startswith("of:="):
            formula, _, day = value.partition("@")
            formula, _, high = formula.partition("|")
            result = (
                f'office:value-type="date" office:date-value="{day}"'
                if day
                else 'office:value-type="float" office:value="0"'
            )
            return (
                f'<table:table-cell table:number-matrix-rows-spanned="{high or 1}" '
                f'table:formula="{formula}" {result}>'
                f"<text:p>{day or 0}</text:p></table:table-cell>"
            )
        if value == "":
            return '<table:table-cell table:number-columns-repeated="2"/>'
        if value.replace(".", "", 1).isdigit():
            return (
                f'<table:table-cell office:value-type="float" '
                f'office:value="{value}"><text:p>{value}</text:p></table:table-cell>'
            )
        return (
            '<table:table-cell office:value-type="string">'
            f"<text:p>{value}</text:p></table:table-cell>"
        )

    body = "".join(
        (
            f'<table:table-row table:number-rows-repeated="{repeat_last}">'
            if index == len(rows) - 1
            else "<table:table-row>"
        )
        + "".join(cell(v) for v in row)
        + "</table:table-row>"
        for index, row in enumerate(rows)
    )
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2">'
        f'<office:body><office:spreadsheet><table:table table:name="{name}">'
        f"{body}</table:table></office:spreadsheet></office:body>"
        "</office:document-content>"
    )
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">'
        '<manifest:file-entry manifest:full-path="/" '
        'manifest:media-type="application/vnd.oasis.opendocument.spreadsheet"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
        "</manifest:manifest>"
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as package:
        package.writestr(
            "mimetype",
            "application/vnd.oasis.opendocument.spreadsheet",
            compress_type=zipfile.ZIP_STORED,
        )
        package.writestr("content.xml", content)
        package.writestr("META-INF/manifest.xml", manifest)
    return out.getvalue()


def test_an_ods_is_read_in_a_worker_as_its_values_and_formulas(monkeypatch) -> None:
    (sheet,) = _sheets("budget.ods", _ods([["Item", "Cost", "=text"], ["Tea", "3"]]))
    assert sheet["name"] == "Budget"
    # Text that would read as a formula stays text.
    assert sheet["cells"] == {
        "0:0": "Item",
        "0:1": "Cost",
        "0:2": "'=text",
        "1:0": "Tea",
        "1:1": 3,
    }

    # Two empty cells, written as one repeated, put the formula in column C.
    rows = [["2", "3"], ["", "of:=SUM([.A1:.B1])"]]
    (sheet,) = _sheets("budget.ods", _ods(rows))
    assert sheet["cells"]["1:2"] == "=SUM(A1:B1)"

    # A repeated row keeps its formula, moved to each row.
    rows = [["1", "of:=[.A1]*2"]]
    (sheet,) = _sheets("budget.ods", _ods(rows, repeat_last=3))
    assert [sheet["cells"][f"{r}:1"] for r in range(3)] == [
        "=A1*2",
        "=A2*2",
        "=A3*2",
    ]

    # The values an array formula filled the cells below with are left to it.
    rows = [["3", "of:=SORT([.A1:.A2])|2"], ["1", "3"], ["9", "8"]]
    (sheet,) = _sheets("budget.ods", _ods(rows))
    assert (sheet["cells"]["0:1"], sheet["cells"]["2:1"]) == ("=SORT(A1:A2)", 8)
    assert "1:1" not in sheet["cells"]

    # A formula that showed a date keeps the date format it showed it in.
    (sheet,) = _sheets("budget.ods", _ods([["of:=TODAY()@2026-05-01"]]))
    assert sheet["cells"]["0:0"] == "=TODAY()"
    assert sheet["cellStyles"]["0:0"]["format"]["type"] == "date"

    # Repeated formulas past the cell budget are refused.
    from app.services.tenant import spreadsheet_import

    monkeypatch.setattr(spreadsheet_import, "MAX_IMPORT_CELLS", 2)
    spreadsheet_import.shutdown()
    try:
        with pytest.raises(FileContentError) as refused:
            rows = [["1", "of:=[.A1]*2"]]
            _sheets("budget.ods", _ods(rows, repeat_last=5))
    finally:
        # The next test's worker starts with the real budget.
        spreadsheet_import.shutdown()

    assert refused.value.code == FileMessages.SPREADSHEET_FILE_TOO_LARGE


def _with_formulas(model: Any, *formulas: tuple[Any, str]) -> None:
    """Give each cell its formula, written as the syntax tree Numbers keeps:
    numbers-parser writes values alone."""
    from google.protobuf import text_format

    for key, (cell, tree) in enumerate(formulas, start=1):
        store = model.objects[cell._table_id].base_data_store.formula_table
        entry = model.objects[store.identifier].entries.add(key=key, refcount=1)
        text_format.Parse(tree, entry.formula.AST_node_array)
        cell._formula_id = key


def test_a_numbers_file_is_read_as_a_sheet_for_each_table(tmp_path) -> None:
    """Values, formulas, looks, formats, headers and merged cells. A sheet with
    one table keeps its name, and one with several adds the table's."""
    document = numbers_parser.Document(
        sheet_name="Budget",
        table_name="Costs",
        num_header_rows=1,
        num_header_cols=0,
        num_rows=4,
        num_cols=3,
    )
    (budget,) = document.sheets
    costs = budget.tables[0]
    rows = [["Item", "Cost", "Share"], ["Tea", 4.35, 0.07]]
    rows.append(["Milk", 1234567890123456, 0.75])
    for row, values in enumerate(rows):
        for col, value in enumerate(values):
            costs.write(row, col, value)
    costs.set_cell_formatting(1, 1, "currency", currency_code="EUR", decimal_places=2)
    costs.set_cell_formatting(1, 2, "percentage", decimal_places=1)
    yellow = document.add_style(bold=True, bg_color=numbers_parser.RGB(255, 238, 0))
    costs.write(3, 0, "Total", style=yellow)
    costs.write(3, 1, 5.0)
    costs.write(3, 2, 7.0)
    notes = budget.add_table(
        "Notes", num_rows=2, num_cols=2, num_header_rows=0, num_header_cols=0
    )
    notes.write(0, 0, "=not a formula")
    notes.merge_cells("A1:B1")
    document.add_sheet("Plan", "Table 1", num_rows=2, num_cols=2)
    document.sheets[1].tables[0].write(1, 1, datetime(2026, 5, 1))
    _with_formulas(
        document._model,
        (
            # Column B, whose header isn't part of it.
            costs.cell(3, 1),
            """
                AST_node {
                  AST_node_type: COLON_TRACT_NODE
                  AST_sticky_bits {
                    begin_row_is_absolute: false begin_column_is_absolute: false
                    end_row_is_absolute: false end_column_is_absolute: false
                  }
                  AST_colon_tract {
                    relative_column { range_begin: 0 }
                    relative_row { range_begin: -2 range_end: -1 }
                    preserve_rectangular: true
                  }
                }
                AST_node {
                  AST_node_type: FUNCTION_NODE
                  AST_function_node_index: 168
                  AST_function_node_numArgs: 1
                }""",
        ),
        (
            costs.cell(3, 2),
            """
                AST_node {
                  AST_node_type: CELL_REFERENCE_NODE
                  AST_column { column: 1 absolute: true }
                  AST_row { row: -2 absolute: false }
                }
                AST_node {
                  AST_node_type: NUMBER_NODE
                  AST_number_node_number: 2
                  AST_number_node_decimal_low: 2
                  AST_number_node_decimal_high: 3476778912330022912
                }
                AST_node { AST_node_type: MULTIPLICATION_NODE }""",
        ),
    )
    path = tmp_path / "budget.numbers"
    document.save(path)

    costs, notes, plan = _sheets("budget.numbers", path.read_bytes())

    assert [costs["name"], notes["name"], plan["name"]] == [
        "Budget-Costs",
        "Budget-Notes",
        "Plan",
    ]
    assert costs["cells"] == {
        "0:0": "Item",
        "0:1": "Cost",
        "0:2": "Share",
        "1:0": "Tea",
        "1:1": 4.35,
        "1:2": 0.07,
        "2:0": "Milk",
        "2:1": 1234567890123456,
        "2:2": 0.75,
        "3:0": "Total",
        "3:1": "=SUM(B2:B3)",
        "3:2": "=$B2*2",
    }
    assert costs["frozen"] == {"rows": 1, "cols": 0}
    looks = costs["cellStyles"]
    assert looks["1:1"]["format"] == {
        "type": "currency",
        "currency": "EUR",
        "decimals": 2,
        "grouping": False,
    }
    assert looks["1:2"]["format"] == {"type": "percent", "decimals": 1}
    assert looks["3:0"]["style"] == {"bold": True, "fill": "#ffee00"}
    # Text that would read as a formula stays text.
    assert notes["cells"] == {"0:0": "'=not a formula"}
    assert notes["merges"] == {"0:0": {"rows": 1, "cols": 2}}
    assert plan["cellStyles"]["1:1"]["format"]["type"] == "date"


def _as_numbers_stored_it_until_2017(model: Any, table: Any) -> None:
    """Stores a saved table as Numbers 4 and earlier did: cells in the older
    layout, rows counted from where their tile starts, a merged block as its
    first and last cell, and formats in a list of their own."""
    store = model.objects[table._table_id].base_data_store
    (held,) = store.tiles.tiles
    tile = model.objects[held.tile.identifier]
    held.tileid = 3
    store.rowTileTree.ClearField("nodes")
    store.rowTileTree.nodes.add(key=0, value=3)
    store.format_table_pre_bnc.CopyFrom(store.format_table)
    store.ClearField("format_table")
    for info, row in zip(tile.rowInfos, table.iter_rows(), strict=True):
        packed, starts = b"", []
        for cell in row:
            if not cell._buffer:
                starts.append(-1)
                continue
            fields = (
                (0x2, "<I", cell._cell_style_id),
                (0x80, "<I", cell._text_style_id),
                (0x4, "<I", cell._num_format_id or cell._date_format_id),
                (0x8, "<I", cell._formula_id),
                (0x10, "<I", cell._string_id),
                (0x20, "<d", cell._d128),
                (0x40, "<d", cell._seconds),
            )
            has = [field for field in fields if field[2] is not None]
            starts.append(len(packed))
            packed += struct.pack(
                "<BBHII", 4, cell._buffer[1], 0, sum(f[0] for f in has), 0
            )
            packed += b"".join(struct.pack(kind, held) for _, kind, held in has)
        info.cell_storage_buffer_pre_bnc = packed
        info.cell_offsets_pre_bnc = struct.pack(f"<{len(starts)}h", *starts)
        for name in ("cell_storage_buffer", "cell_offsets", "has_wide_offsets"):
            info.ClearField(name)
    tile.last_saved_in_BNC = False


def test_a_numbers_file_from_before_2017_keeps_its_looks(tmp_path) -> None:
    from google.protobuf import text_format

    document = numbers_parser.Document(num_rows=4, num_cols=2, num_header_cols=0)
    table = document.sheets[0].tables[0]
    yellow = document.add_style(
        bold=True, bg_color=numbers_parser.RGB(255, 238, 0), font_name="Calibri"
    )
    table.write(0, 0, "Item", style=yellow)
    table.write(1, 0, "Tea")
    table.write(1, 1, 3.3)
    table.write(2, 0, datetime(2016, 5, 1))
    table.write(2, 1, -0.25)
    table.set_cell_formatting(2, 1, "percentage", decimal_places=1)
    table.set_cell_border(1, 0, "top", numbers_parser.Border(1.0, (255, 0, 0), "solid"))
    path = tmp_path / "old.numbers"
    document.save(path)
    document = numbers_parser.Document(path)
    model, table = document._model, document.sheets[0].tables[0]
    blocks = model.objects[table._table_id].merge_owner.formula_store
    merged = blocks.formulas.add(formula_index=0)
    text_format.Parse(
        "".join(
            f"AST_node {{ AST_node_type: CELL_REFERENCE_NODE"
            f" AST_column {{ column: {col} absolute: true }}"
            f" AST_row {{ row: 3 absolute: true }} }}"
            for col in (0, 1)
        )
        + "AST_node { AST_node_type: COLON_NODE }",
        merged.formula.AST_node_array,
    )
    style = model.objects[model.objects[table._table_id].table_style.identifier]
    style.table_properties.banded_rows = True
    banded = style.table_properties.banded_fill.color
    banded.model, banded.r, banded.g, banded.b = banded.rgb, 0, 0, 1
    _as_numbers_stored_it_until_2017(model, table)
    model.save(path, False, None)

    (sheet,) = _sheets("old.numbers", path.read_bytes())

    assert sheet["cells"] == {
        "0:0": "Item",
        "1:0": "Tea",
        "1:1": 3.3,
        "2:0": 42491,
        "2:1": -0.25,
    }
    assert sheet["merges"] == {"3:0": {"rows": 1, "cols": 2}}
    looks = sheet["cellStyles"]
    worn = looks["0:0"]["style"]
    assert (worn["bold"], worn["fill"], worn["fontFamily"]) == (
        True,
        "#ffee00",
        "Calibri",
    )
    assert looks["1:0"]["style"]["border"]["top"] == {
        "style": "thin",
        "color": "#ff0000",
    }
    assert looks["2:1"]["format"] == {"type": "percent", "decimals": 1}
    assert looks["2:0"]["style"]["fill"] == "#0000ff"
    assert "fill" not in looks["1:0"]["style"]


def test_a_numbers_file_from_before_2013_is_read_as_its_values() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as package:
        package.writestr(
            "index.xml",
            """<ls:document xmlns:ls="http://developer.apple.com/namespaces/ls"
              xmlns:sf="http://developer.apple.com/namespaces/sf"
              xmlns:sfa="http://developer.apple.com/namespaces/sfa">
              <ls:workspace-array><ls:workspace ls:workspace-name="Budget">
              <sf:tabular-info><sf:tabular-model sf:name="Costs"
                sf:num-header-rows="1"><sf:grid sf:numcols="2" sf:numrows="2">
              <sf:rows><sf:grid-row sf:nc="2"/><sf:grid-row sf:nc="2"/></sf:rows>
              <sf:datasource>
                <sf:t><sf:ct sfa:s="Item"/></sf:t><sf:t><sf:ct sfa:s="Cost"/></sf:t>
                <sf:t><sf:ct sfa:s="Tea"/></sf:t><sf:n sf:v="3.5"/>
              </sf:datasource></sf:grid></sf:tabular-model></sf:tabular-info>
              </ls:workspace></ls:workspace-array></ls:document>""",
        )
    (sheet,) = _sheets("old.numbers", out.getvalue())
    assert sheet["name"] == "Budget"
    assert sheet["cells"] == {"0:0": "Item", "0:1": "Cost", "1:0": "Tea", "1:1": 3.5}


def _bank_book() -> bytes:
    """A workbook as Excel's own templates are made: a table in a style of the
    workbook's, formulas that name its columns and other cells, and colors
    numbered in the workbook's palette."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Deposits"
    for row in (
        ["No.", "Amount", "Note"],
        ["=ROW()-ROW(Deposits[[#Headers],[No.]])", 1500, "Amount"],
        ["=Deposits[[#This Row],[Amount]]*2", 1200, None],
        ["Total", "=SUBTOTAL(109,Deposits[Amount])", None],
    ):
        sheet.append(row)
    table = Table(displayName="Deposits", ref="A1:C4", totalsRowCount=1)
    table._initialise_columns()
    for column, name in zip(table.tableColumns, ("No.", "Amount", "Note"), strict=True):
        column.name = name
    table.tableStyleInfo = TableStyleInfo(name="Bank teal")
    sheet.add_table(table)
    red = Color(indexed=10)
    parts = {
        "wholeTable": DifferentialStyle(
            font=Font(b=True), fill=PatternFill("solid", bgColor="FFCCEEEE")
        ),
        "headerRow": DifferentialStyle(fill=PatternFill("solid", bgColor="FF88CCCC")),
        "secondRowStripe": DifferentialStyle(fill=PatternFill("solid", bgColor=red)),
    }
    book._table_styles.tableStyle = [
        TableStyle(
            name="Bank teal",
            tableStyleElement=[
                TableStyleElement(
                    type=part,
                    size=2 if "Stripe" in part else None,
                    dxfId=book._differential_styles.add(look),
                )
                for part, look in parts.items()
            ],
        )
    ]
    other = book.create_sheet("Summary")
    other["A1"] = 100
    other["A2"] = '=IFERROR(Opening+Total_in-Offset_name,"Opening")'
    other["A3"] = "=SUM(deposits[[No.]:[Amount]])+COUNTA(Deposits[#All])+Opening(1)"
    other["A4"] = "=Deposits!Rate+'Deposits'!Rate+SUM(B:B)+Rate"
    sheet.defined_names["Rate"] = DefinedName("Rate", attr_text="Summary!$A$1")
    other.defined_names["Rate"] = DefinedName("Rate", attr_text="Deposits!$B$2")
    for name, value in (
        ("Opening", "Summary!$A$1"),
        ("Total_in", "Deposits[[#Totals],[Amount]]"),
        ("Offset_name", "OFFSET(Summary!A1,1,0)"),
        ("B", "Summary!$A$1"),
    ):
        book.defined_names[name] = DefinedName(name, attr_text=value)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_a_workbooks_names_are_kept_for_tables_and_read_as_cells_for_others() -> None:
    """A name for anything but cells is left, as are a text and a function that
    are spelled like one, and a column that is. A sheet's own name is the one
    its formulas mean, and another's can be asked for by the sheet's."""
    deposits, summary = _sheets("bank.xlsx", _bank_book())

    assert deposits["cells"]["1:0"] == "=ROW()-ROW(Deposits[[#Headers],[No.]])"
    assert deposits["cells"]["2:0"] == "=Deposits[@Amount]*2"
    assert deposits["cells"]["3:1"] == "=SUBTOTAL(109,Deposits[Amount])"
    assert summary["cells"]["1:0"] == (
        '=IFERROR($A$1+Deposits[[#Totals],[Amount]]-Offset_name,"Opening")'
    )
    assert summary["cells"]["2:0"] == (
        "=SUM(deposits[[No.]:[Amount]])+COUNTA(Deposits[#All])+Opening(1)"
    )
    assert summary["cells"]["3:0"] == "=$A$1+$A$1+SUM(B:B)+Deposits!$B$2"


def test_a_style_made_in_the_workbook_comes_with_it() -> None:
    """A numbered color is the one the palette has."""
    read = parse_spreadsheet_file("bank.xlsx", _bank_book())

    assert read["tableStyles"] == {
        "Bank teal": {
            "whole": {"bold": True, "fill": "#cceeee"},
            "headerRow": {"fill": "#88cccc"},
            "rowStripe2": {"fill": "#ff0000", "size": 2},
        }
    }
    (table,) = read["sheets"][0]["tables"].values()
    assert (table["name"], table["style"]) == ("Deposits", "Bank teal")
    assert (table["rows"], table["totalRow"]) == (4, True)


def _filtered(sheet: Any, ref: str, column: FilterColumn, *hidden: int) -> bytes:
    sheet.auto_filter = AutoFilter(ref=ref, filterColumn=[column])
    for row in hidden:
        sheet.row_dimensions[row].hidden = True
    out = io.BytesIO()
    sheet.parent.save(out)
    return out.getvalue()


@pytest.mark.parametrize(
    ("column", "hidden", "expected"),
    [
        (
            FilterColumn(0, filters=Filters(filter=["tea"])),
            (3, 4),
            {"values": ["Tea"]},
        ),
        (
            FilterColumn(
                1,
                customFilters=CustomFilters(
                    _and=True,
                    customFilter=[
                        CustomFilter("greaterThan", "2"),
                        CustomFilter("lessThanOrEqual", "9.5"),
                    ],
                ),
            ),
            (4,),
            {
                "conditions": [
                    {"test": "greater", "value": 2},
                    {"test": "lessOrEqual", "value": 9.5},
                ]
            },
        ),
        (
            FilterColumn(
                0,
                customFilters=CustomFilters(
                    customFilter=[
                        CustomFilter("equal", "*e~**"),
                        CustomFilter("notEqual", "*x*"),
                    ]
                ),
            ),
            (),
            {
                "conditions": [
                    {"test": "contains", "value": "e*"},
                    {"test": "notContains", "value": "x"},
                ],
                "any": True,
            },
        ),
        # One the grid has no name for is the values it left showing.
        (
            FilterColumn(1, top10=Top10(val=1)),
            (2, 4),
            {"values": [7]},
        ),
    ],
    ids=["values", "both-conditions", "either-text", "top-ten"],
)
def test_filters_on_a_block_of_cells_are_a_table_with_no_look(
    column, hidden, expected
) -> None:
    """The rows they hide are not hidden by hand, and come back with them."""
    sheet = Workbook().active
    for row in (["Item", "Cost"], ["Tea", 3], ["Coffee", 7], [None, 1]):
        sheet.append(row)

    (read,) = _sheets("f.xlsx", _filtered(sheet, "A1:B4", column, *hidden))

    (table,) = read["tables"].values()
    assert table == {
        "cell": "0:0",
        "rows": 4,
        "cols": 2,
        "name": "Table1",
        "headerRow": True,
        "filterButtons": True,
        "filters": {str(column.colId): expected},
    }
    assert not any(row.get("hidden") for row in read["rows"].values())


@pytest.mark.filterwarnings("ignore:Unknown extension", "ignore:Conditional Form")
def test_names_filters_bars_and_styles_come_back_from_an_export() -> None:
    """The rows a filter hides are hidden in the file, and a value listed for
    a row another column hides stays listed."""
    look = {"fill": "#cceeee", "size": 2}
    sheet = workbook(
        cells={
            "0:0": "Day",
            "0:1": "Net Amount",
            "0:2": "Half",
            "1:0": 46388,
            "1:1": 10,
            "1:2": "=[@[Net Amount]]/2",
            "2:0": 46389,
            "2:1": 20,
            "2:2": "=Sales[@[Net Amount]]/2",
            "3:0": 46390,
            "3:1": 30,
            "4:1": "=SUBTOTAL(109,Sales[Net Amount])",
        },
        columns={"0": {"format": {"type": "date", "pattern": "iso"}}},
        tables={
            "t1": {
                "cell": "0:0",
                "rows": 5,
                "cols": 3,
                "name": "Sales",
                "headerRow": True,
                "totalRow": True,
                "filterButtons": True,
                "filters": {
                    "0": {"values": [46388, 46389]},
                    "1": {"conditions": [{"test": "greater", "value": 10}]},
                },
            }
        },
        dataBars={
            "b1": {"cell": "1:1", "rows": 3, "cols": 1, "color": "#88cccc"},
            "b2": {
                "cell": "1:2",
                "rows": 3,
                "cols": 1,
                "color": "#ff0000",
                "gradient": True,
                "min": 0,
                "max": 15.5,
            },
        },
    )["sheets"][0]
    sheet["tables"]["t1"]["style"] = "Ours"
    content = normalize_spreadsheet_content(
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "tableStyles": {"Ours": {"rowStripe": look, "rowStripe2": look}},
            "sheets": [sheet],
        }
    )

    data = render_xlsx(content, title="Budget")

    written = load_workbook(io.BytesIO(data)).active
    assert [row for row in range(1, 6) if written.row_dimensions[row].hidden] == [2, 4]
    assert written["C2"].value == "=Sales[[#This Row],[Net Amount]]/2"
    assert written["B5"].value == "=SUBTOTAL(109,Sales[Net Amount])"
    back = parse_spreadsheet_file("b.xlsx", data)
    (read,) = back["sheets"]
    assert back["tableStyles"] == content["tableStyles"]
    assert read["tables"] == sheet["tables"]
    assert read["dataBars"] == sheet["dataBars"]
    assert read["cells"]["1:2"] == "=Sales[@[Net Amount]]/2"
    assert read["cached"]["4:1"] == 20
    assert not any(row.get("hidden") for row in read["rows"].values())


def test_data_bars_cover_the_blank_cells_of_their_rule() -> None:
    sheet = Workbook().active
    sheet["B2"] = 5
    bar = DataBarRule("min", None, "max", None, color="FF638EC6")
    for cells in ("B2:B400", "D1:D1048576"):
        sheet.conditional_formatting.add(cells, bar)
    out = io.BytesIO()
    sheet.parent.save(out)

    (read,) = _sheets("b.xlsx", out.getvalue())

    bars = [(bar["cell"], bar["rows"]) for bar in read["dataBars"].values()]
    assert bars == [("1:1", 399), ("0:3", 100_000)]
    assert read["dimensions"]["rows"] < 400


def test_excels_slicer_is_a_filter_panel() -> None:
    sheet = Workbook().active
    for row in (["Item", "Cost"], ["Tea", 3], ["Coffee", 7]):
        sheet.append(row)
    table = Table(displayName="Costs", ref="A1:B3")
    sheet.add_table(table)
    out = io.BytesIO()
    sheet.parent.save(out)
    main = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
    office = "http://schemas.openxmlformats.org"
    links = "xl/worksheets/_rels/sheet1.xml.rels"
    with zipfile.ZipFile(out) as package:
        parts = {name: package.read(name).decode() for name in package.namelist()}
    parts |= {
        links: parts[links].replace(
            "</Relationships>",
            f'<Relationship Id="d" Type="{office}/officeDocument/2006/'
            'relationships/drawing" Target="/xl/drawings/drawing1.xml"/>'
            '<Relationship Id="s" Type="http://schemas.microsoft.com/office/2007/'
            'relationships/slicer" Target="/xl/slicers/slicer1.xml"/>'
            "</Relationships>",
        ),
        "xl/slicers/slicer1.xml": f'<slicers xmlns="{main}"><slicer name="item 1"'
        ' cache="Slicer_item" caption="Pick one"/></slicers>',
        "xl/slicerCaches/slicerCache1.xml": f'<slicerCacheDefinition xmlns="{main}"'
        ' name="Slicer_item"><extLst><ext xmlns:x15="http://schemas.microsoft.com/'
        'office/spreadsheetml/2010/11/main"><x15:tableSlicerCache tableId="1"'
        ' column="1"/></ext></extLst></slicerCacheDefinition>',
        "xl/drawings/drawing1.xml": f'<d:wsDr xmlns:d="{office}/drawingml/2006/'
        'spreadsheetDrawing"><d:twoCellAnchor><d:from><d:col>3</d:col><d:colOff>0'
        "</d:colOff><d:row>1</d:row><d:rowOff>0</d:rowOff></d:from><d:to><d:col>5"
        "</d:col><d:colOff>3175</d:colOff><d:row>6</d:row><d:rowOff>90000"
        '</d:rowOff></d:to><s:slicer xmlns:s="http://schemas.microsoft.com/office/'
        'drawing/2010/slicer" name="item 1"/></d:twoCellAnchor></d:wsDr>',
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as package:
        for name, text in parts.items():
            package.writestr(name, text)

    (read,) = _sheets("s.xlsx", out.getvalue())

    (key,) = read["tables"]
    assert read["tables"][key]["filterButtons"] is True
    assert list(read["filterPanels"].values()) == [
        {
            "cell": "1:3",
            "rows": 6,
            "cols": 2,
            "table": key,
            "column": 0,
            "title": "Pick one",
        }
    ]
