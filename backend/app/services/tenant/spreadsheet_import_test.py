"""Tests for reading a spreadsheet file into the workbook shape.

The ones that matter most go out through the renderer and back in, because
import and export only stay agreed about how a fill or a currency is spelled
while something checks that they do.
"""

import io
import zipfile
from datetime import datetime
from typing import Any

import numbers_parser
import pytest
from openpyxl import Workbook
from openpyxl.styles import Color, Font, PatternFill
from openpyxl.styles.differential import DifferentialStyle
from openpyxl.styles.table import TableStyle, TableStyleElement
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.table import Table, TableStyleInfo

from app.core.messages import FileMessages
from app.services.export.spreadsheet import render_xlsx
from app.services.tenant.files_spreadsheet import (
    FileContentError,
    normalize_spreadsheet_content,
)
from app.services.tenant.spreadsheet_import import decode_text, parse_spreadsheet_file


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
        got = parse_spreadsheet_file(filename, data)[0]["cells"]
        assert got == cells, (case, got)

    # A file from an older tool is worth a mangled accent, not a refusal.
    sheets = parse_spreadsheet_file("x.csv", "café".encode("cp1252"))
    assert sheets[0]["cells"]["0:0"].startswith("caf")

    # A three-row CSV should not open as a three-row grid.
    sheets = parse_spreadsheet_file("x.csv", b"a\nb\nc\n")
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
    back = parse_spreadsheet_file("b.xlsx", render_xlsx(content, title="Budget"))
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
    back = parse_spreadsheet_file("b.xlsx", render_xlsx(content, title="Budget"))
    assert back[0]["cellStyles"]["0:0"]["style"] == look

    content = workbook(
        cells={"0:0": 12.5},
        cellStyles={
            "0:0": {"format": {"type": "currency", "currency": "USD", "decimals": 2}}
        },
    )
    back = parse_spreadsheet_file("b.xlsx", render_xlsx(content, title="Budget"))
    fmt = back[0]["cellStyles"]["0:0"]["format"]
    assert fmt["type"] == "currency"
    assert fmt["currency"] == "USD"
    assert fmt["decimals"] == 2

    # A percent keeps its decimals.
    content = workbook(
        cells={"0:0": 0.25},
        cellStyles={"0:0": {"format": {"type": "percent", "decimals": 1}}},
    )
    back = parse_spreadsheet_file("b.xlsx", render_xlsx(content, title="Budget"))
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
    back = parse_spreadsheet_file("b.xlsx", render_xlsx(content, title="Budget"))
    assert back[0]["frozen"] == {"rows": 1, "cols": 2}
    assert back[0]["columns"]["0"]["width"] == 140
    assert back[0]["columns"]["2"]["style"] == {"bold": True}
    assert back[0]["columns"]["2"]["format"]["currency"] == "EUR"
    assert back[0]["rows"]["3"]["style"] == {"fill": "#ffee88"}

    # Excel writes a font on every cell; carrying that over would pin a whole
    # imported sheet to one size and colour.
    content = workbook(cells={"0:0": "plain", "1:1": 3})
    back = parse_spreadsheet_file("b.xlsx", render_xlsx(content, title="Budget"))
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
    back = parse_spreadsheet_file("y.xlsx", render_xlsx(content, title="Year"))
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

    from app.services.export.spreadsheet import _with_results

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
    package = _with_results(
        out.getvalue(), [{"0:1": {"value": "_xlfn.2"}, "0:2": {"value": 4}}]
    )

    first, second = parse_spreadsheet_file("b.xlsx", package)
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
        parse_spreadsheet_file("broken.xlsx", b"not a zip at all")
    for filename, data, kwargs in [
        ("broken.xls", b"not a workbook", {}),
        ("broken.csv", b"a,b\nc\x00,d\n", {"strict": True}),
    ]:
        with pytest.raises(FileContentError) as refused:
            parse_spreadsheet_file(filename, data, **kwargs)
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
            parse_spreadsheet_file("big.xlsx", xlsx(book))
        assert refused.value.code == FileMessages.SPREADSHEET_FILE_TOO_LARGE, case

    with monkeypatch.context() as patch:
        # A budget small enough to trip on a file this test can afford to build.
        patch.setattr(spreadsheet_import, "MAX_IMPORT_CELLS", 500)
        row = b",".join(b"x" for _ in range(50)) + b"\n"
        with pytest.raises(FileContentError) as refused:
            parse_spreadsheet_file("big.csv", row * 40)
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
            parse_spreadsheet_file("big.xlsx", xlsx(Workbook()))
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
        parse_spreadsheet_file("declaring.xlsx", out.getvalue())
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
    (sheet,) = parse_spreadsheet_file(
        "budget.ods", _ods([["Item", "Cost", "=text"], ["Tea", "3"]])
    )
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
    (sheet,) = parse_spreadsheet_file("budget.ods", _ods(rows))
    assert sheet["cells"]["1:2"] == "=SUM(A1:B1)"

    # A repeated row keeps its formula, moved to each row.
    rows = [["1", "of:=[.A1]*2"]]
    (sheet,) = parse_spreadsheet_file("budget.ods", _ods(rows, repeat_last=3))
    assert [sheet["cells"][f"{r}:1"] for r in range(3)] == [
        "=A1*2",
        "=A2*2",
        "=A3*2",
    ]

    # The values an array formula filled the cells below with are left to it.
    rows = [["3", "of:=SORT([.A1:.A2])|2"], ["1", "3"], ["9", "8"]]
    (sheet,) = parse_spreadsheet_file("budget.ods", _ods(rows))
    assert (sheet["cells"]["0:1"], sheet["cells"]["2:1"]) == ("=SORT(A1:A2)", 8)
    assert "1:1" not in sheet["cells"]

    # A formula that showed a date keeps the date format it showed it in.
    (sheet,) = parse_spreadsheet_file("budget.ods", _ods([["of:=TODAY()@2026-05-01"]]))
    assert sheet["cells"]["0:0"] == "=TODAY()"
    assert sheet["cellStyles"]["0:0"]["format"]["type"] == "date"

    # Repeated formulas past the cell budget are refused.
    from app.services.tenant import spreadsheet_import

    monkeypatch.setattr(spreadsheet_import, "MAX_IMPORT_CELLS", 2)
    spreadsheet_import.shutdown()
    try:
        with pytest.raises(FileContentError) as refused:
            rows = [["1", "of:=[.A1]*2"]]
            parse_spreadsheet_file("budget.ods", _ods(rows, repeat_last=5))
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
    rows = [["Item", "Cost", "Share"], ["Tea", 3.5, 0.25], ["Milk", 1.5, 0.75]]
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

    costs, notes, plan = parse_spreadsheet_file("budget.numbers", path.read_bytes())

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
        "1:1": 3.5,
        "1:2": 0.25,
        "2:0": "Milk",
        "2:1": 1.5,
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
    (sheet,) = parse_spreadsheet_file("old.numbers", out.getvalue())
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
    parts = {
        "wholeTable": DifferentialStyle(
            font=Font(b=True), fill=PatternFill("solid", bgColor="FFCCEEEE")
        ),
        "headerRow": DifferentialStyle(fill=PatternFill("solid", bgColor="FF88CCCC")),
    }
    book._table_styles.tableStyle = [
        TableStyle(
            name="Bank teal",
            tableStyleElement=[
                TableStyleElement(type=part, dxfId=book._differential_styles.add(look))
                for part, look in parts.items()
            ],
        )
    ]
    sheet["B3"].fill = PatternFill("solid", fgColor=Color(indexed=10))
    other = book.create_sheet("Summary")
    other["A1"] = 100
    other["A2"] = '=IFERROR(Opening+Total_in-Offset_name,"Opening")'
    other["A3"] = "=SUM(deposits[[No.]:[Amount]])+COUNTA(Deposits[#All])+Opening(1)"
    for name, value in (
        ("Opening", "Summary!$A$1"),
        ("Total_in", "Deposits[[#Totals],[Amount]]"),
        ("Offset_name", "OFFSET(Summary!A1,1,0)"),
    ):
        book.defined_names[name] = DefinedName(name, attr_text=value)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_a_workbooks_names_are_read_as_the_cells_they_stand_for() -> None:
    """A name for anything but cells is left, as are a text and a function that
    are spelled like one."""
    deposits, summary = parse_spreadsheet_file("bank.xlsx", _bank_book())

    assert deposits["cells"]["1:0"] == "=ROW()-ROW($A$1)"
    assert deposits["cells"]["2:0"] == "=$B3*2"
    assert deposits["cells"]["3:1"] == "=SUBTOTAL(109,$B$2:$B$3)"
    assert summary["cells"]["1:0"] == (
        '=IFERROR($A$1+Deposits!$B$4-Offset_name,"Opening")'
    )
    assert summary["cells"]["2:0"] == (
        "=SUM(Deposits!$A$2:$B$3)+COUNTA(Deposits!$A$1:$C$4)+Opening(1)"
    )


def test_a_style_made_in_the_workbook_is_drawn_on_its_tables_cells() -> None:
    """Blank ones too, each cell's own format over it; a numbered color is the
    one the palette has."""
    deposits, _ = parse_spreadsheet_file("bank.xlsx", _bank_book())

    looks = {key: entry["style"] for key, entry in deposits["cellStyles"].items()}
    assert looks["0:0"] == {"bold": True, "fill": "#88cccc"}
    assert looks["2:2"] == {"bold": True, "fill": "#cceeee"}
    assert looks["2:1"] == {"bold": True, "fill": "#ff0000"}
    (table,) = deposits["tables"].values()
    assert (table["rows"], table["totalRow"]) == (4, True)
    assert "style" not in table and "look" not in table
