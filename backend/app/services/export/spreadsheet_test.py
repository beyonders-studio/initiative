"""Unit tests for the spreadsheet-file renderers.

Focus: the workbook shape. A snapshot has to reach xlsx as one worksheet
per sheet, and CSV — which cannot express a workbook — has to make its
single-sheet choice explicit and predictable.
"""

import csv
import io
import zipfile
from datetime import datetime
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table, TableStyleInfo

from app.core.palette import PRESET_HEX
from app.schemas.tenant.brand import Theme
from app.services import editor_engine
from app.services.export.spreadsheet import (
    _excel_formula,
    render_csv,
    render_xlsx,
    sheets_of,
)
from app.services.tenant.spreadsheet_import import (
    parse_spreadsheet_file,
    parse_workbook,
)


def _sheet(name: str, cells: dict, **extra: Any) -> dict:
    return {
        "id": name.lower(),
        "name": name,
        "dimensions": {"rows": 3, "cols": 2},
        "cells": cells,
        "columns": {},
        "rows": {},
        "cellStyles": {},
        "frozen": {"rows": 0, "cols": 0},
        **extra,
    }


def _workbook(*sheets: dict) -> dict:
    return {"schema_version": 3, "kind": "spreadsheet", "sheets": list(sheets)}


def test_sheets_of_reads_a_v3_workbook():
    content = _workbook(_sheet("One", {}), _sheet("Two", {}))
    assert [s["name"] for s in sheets_of(content)] == ["One", "Two"]


def test_xlsx_renders_one_worksheet_per_sheet():
    content = _workbook(
        _sheet("Summary", {"0:0": "total", "0:1": "=SUM(Data!A1:A2)"}),
        _sheet("Data", {"0:0": 1, "1:0": 2}),
    )
    book = load_workbook(io.BytesIO(render_xlsx(content, title="Doc")))
    assert book.sheetnames == ["Summary", "Data"]
    # The cross-sheet formula travels verbatim; Excel re-evaluates it.
    assert book["Summary"]["B1"].value == "=SUM(Data!A1:A2)"
    assert book["Data"]["A1"].value == 1
    assert book["Data"]["A2"].value == 2


def test_xlsx_titles_a_nameless_sheet_from_the_file_name():
    nameless = _workbook(_sheet("", {"0:0": "x"}))
    book = load_workbook(io.BytesIO(render_xlsx(nameless, title="Q2: Numbers/Plan")))
    # Forbidden characters stripped, capped at Excel's 31.
    assert book.sheetnames == ["Q2 NumbersPlan"]


def test_xlsx_breaks_colliding_worksheet_titles():
    """openpyxl raises on a duplicate title, and a hand-edited payload can
    still carry one even though names are de-duplicated on write."""
    content = _workbook(_sheet("Data", {}), {**_sheet("Data", {}), "id": "other"})
    book = load_workbook(io.BytesIO(render_xlsx(content, title="Doc")))
    assert book.sheetnames == ["Data", "Data 2"]


def test_xlsx_keeps_per_sheet_frozen_panes():
    content = _workbook(
        _sheet("A", {}, frozen={"rows": 1, "cols": 0}),
        _sheet("B", {}, frozen={"rows": 0, "cols": 2}),
    )
    book = load_workbook(io.BytesIO(render_xlsx(content, title="Doc")))
    assert book["A"].freeze_panes == "A2"
    assert book["B"].freeze_panes == "C1"


def test_csv_renders_the_first_sheet_only():
    content = _workbook(
        _sheet("First", {"0:0": "a", "0:1": "b"}),
        _sheet("Second", {"0:0": "should not appear"}),
    )
    text = render_csv(content).decode("utf-8")
    assert "a,b" in text
    assert "should not appear" not in text


def test_all_hidden_workbook_still_renders() -> None:
    """xlsx cannot express a workbook with nothing on show — openpyxl
    refuses to write one — so the renderer shows the first sheet rather
    than failing the export of a snapshot stored before the normalizer
    enforced it."""
    content = {
        "schema_version": 3,
        "kind": "spreadsheet",
        "sheets": [
            _sheet("One", {"0:0": 1}, hidden=True),
            _sheet("Two", {"0:0": 2}, hidden=True),
        ],
    }
    book = load_workbook(io.BytesIO(render_xlsx(content, title="doc")))
    assert [ws.sheet_state for ws in book.worksheets] == ["visible", "hidden"]


def test_a_hidden_sheet_exports_hidden() -> None:
    content = {
        "schema_version": 3,
        "kind": "spreadsheet",
        "sheets": [
            _sheet("Shown", {"0:0": 1}),
            _sheet("Working", {"0:0": 2}, hidden=True),
        ],
    }
    book = load_workbook(io.BytesIO(render_xlsx(content, title="doc")))
    assert [ws.sheet_state for ws in book.worksheets] == ["visible", "hidden"]


def test_hidden_rows_and_columns_export_hidden() -> None:
    content = {
        "schema_version": 3,
        "kind": "spreadsheet",
        "sheets": [
            _sheet(
                "S",
                {"0:0": 1},
                columns={"2": {"hidden": True}},
                rows={"4": {"hidden": True}},
            )
        ],
    }
    book = load_workbook(io.BytesIO(render_xlsx(content, title="doc")))
    sheet = book.worksheets[0]
    assert sheet.column_dimensions["C"].hidden is True
    assert sheet.row_dimensions[5].hidden is True


# ── per-cell formatting, in both shapes a file has had ───────────────────


THEME = Theme.model_validate(
    {
        "name": "Classic",
        "colors": {"primary": "#1f4e79", "secondary": "#7f6000", "accent": "#c55a11"},
        "fonts": {"heading": "Acme Grotesk", "body": "Verdana"},
    }
).model_dump(mode="json")


def _rendered(content: dict, theme: dict | None = None):
    data = {"theme": theme or {}}
    return load_workbook(io.BytesIO(render_xlsx(content, title="B", data=data))).active


def test_a_cells_own_look_reaches_the_workbook() -> None:
    """A cell entry keeps its look under ``style``, beside its ``format`` —
    the same wrapper the column and row layers use. Reading the entry as
    though it were the look finds neither."""
    sheet = _rendered(
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                _sheet(
                    "S",
                    {"0:0": 1},
                    cellStyles={
                        "0:0": {
                            "style": {"bold": True, "fill": "#ff0000"},
                            "format": {"type": "percent", "decimals": 1},
                        }
                    },
                )
            ],
        }
    )

    cell = sheet.cell(row=1, column=1)
    assert cell.font.bold is True
    assert cell.fill.start_color.rgb == "FFFF0000"
    assert cell.number_format == "0.0%"


def test_a_column_look_still_reaches_the_workbook() -> None:
    """Column and row layers have always used the wrapper; a cell layer that
    does must not cost them theirs."""
    sheet = _rendered(
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                _sheet("S", {"0:0": 1}, columns={"0": {"style": {"italic": True}}})
            ],
        }
    )

    assert sheet.cell(row=1, column=1).font.italic is True


def test_a_look_is_the_rows_then_the_columns_then_the_cells_own() -> None:
    """``resolveCellStyle``'s order: a column's look wins over its row's, and a
    cell's own over both. Where a styled row crosses a styled column, an
    empty cell shows the two together; elsewhere a line carries its look."""
    sheet = _rendered(
        _workbook(
            _sheet(
                "S",
                {"0:0": 1, "2:2": 2},
                rows={"0": {"style": {"bold": True, "fill": "#ff0000"}}},
                columns={
                    "0": {
                        "style": {"fill": "#0000ff"},
                        "format": {"type": "percent", "decimals": 0},
                    }
                },
                cellStyles={"2:0": {"style": {"italic": True}}},
            )
        )
    )
    corner = sheet.cell(row=1, column=1)
    assert (corner.font.bold, corner.fill.start_color.rgb) == (True, "FF0000FF")
    assert corner.number_format == "0%"
    assert sheet.cell(row=3, column=1).font.italic is True
    assert sheet.cell(row=3, column=1).fill.start_color.rgb == "FF0000FF"
    assert sheet.column_dimensions["A"].fill.start_color.rgb == "FF0000FF"
    assert sheet.row_dimensions[1].font.bold is True
    # Only the range in use is written, not the grid's whole canvas.
    assert (sheet.max_row, sheet.max_column) == (3, 3)


def test_a_number_format_shows_a_value_as_the_grid_does() -> None:
    formats = {
        "0:0": {"type": "fixed", "decimals": 2},
        "0:1": {
            "type": "fixed",
            "decimals": 0,
            "grouping": True,
            "negatives": "parens",
        },
        "0:2": {"type": "currency", "currency": "USD", "decimals": 2},
        "0:3": {
            "type": "currency",
            "currency": "EUR",
            "decimals": 2,
            "grouping": False,
            "negatives": "red",
        },
        "0:4": {
            "type": "currency",
            "currency": "CHF",
            "decimals": 0,
            "negatives": "redParens",
        },
        "0:5": {"type": "date", "pattern": "eu"},
        "0:6": {"type": "date", "pattern": "us"},
    }
    sheet = _rendered(
        _workbook(
            _sheet(
                "S",
                {
                    "0:0": -1,
                    "0:1": -1,
                    "0:2": 1,
                    "0:3": -1,
                    "0:4": -1,
                    "0:5": 46027,
                    "0:6": "2026-01-05",
                },
                cellStyles={key: {"format": fmt} for key, fmt in formats.items()},
            )
        )
    )
    assert [sheet.cell(row=1, column=c).number_format for c in range(1, 8)] == [
        "0.00",
        "#,##0;(#,##0)",
        "[$$]#,##0.00",
        "[$€]0.00;[Red]-[$€]0.00",
        "[$CHF] #,##0;[Red]([$CHF] #,##0)",
        "dd/mm/yyyy",
        "mm/dd/yyyy",
    ]
    # A date is the serial number it is, which a reader shows as a date; one
    # an older file held as text is written as one too.
    assert sheet["F1"].value == sheet["G1"].value == datetime(2026, 1, 5)


def test_xlsx_keeps_each_formula_with_the_value_the_grid_shows_for_it() -> None:
    content = _workbook(
        _sheet(
            "S",
            {
                "0:0": 2,
                "0:1": "=A1*2",
                "0:2": "=1/0",
                "0:3": '=CONCAT("CONCAT(", A1)',
                "0:4": "=A1>1",
                "0:5": "'=A1",
                "0:6": "'quoted",
                "0:7": "=H1",
                "0:8": "=XLOOKUP(A1,B:B,C:C)+SUM(FILTER(A:A,B:B))",
            },
            merges={"2:0": {"rows": 2, "cols": 3}},
        )
    )
    rendered = render_xlsx(content, title="B")
    formulas = load_workbook(io.BytesIO(rendered)).active
    values = load_workbook(io.BytesIO(rendered), data_only=True).active
    # An error xlsx has no name for is kept as the text the grid shows.
    assert [values.cell(row=1, column=c).value for c in (2, 3, 4, 5, 8)] == [
        4,
        "#DIV/0!",
        "CONCAT(2",
        True,
        "#CYCLE!",
    ]
    assert values["H1"].data_type == "s"
    # A function newer than the file format carries Excel's prefix; the same
    # word inside text does not.
    assert formulas["D1"].value == '=_xlfn.CONCAT("CONCAT(", A1)'
    # So does one the grid can't evaluate, which an import stripped it from.
    assert formulas["I1"].value.text == (
        "=_xlfn.XLOOKUP(A1,B:B,C:C)+SUM(_xlfn._xlws.FILTER(A:A,B:B))"
    )
    assert formulas["B1"].value == "=A1*2"
    # Text that starts with an apostrophe is written as typed with one.
    assert (formulas["F1"].value, formulas["F1"].data_type) == ("=A1", "s")
    assert formulas["F1"].quotePrefix is True
    assert formulas["G1"].value == "quoted"
    assert [str(block) for block in formulas.merged_cells.ranges] == ["A3:C4"]


def test_results_that_fill_several_cells_survive_both_formats() -> None:
    content = _workbook(
        _sheet("S", {"0:0": 3, "1:0": 1, "2:0": 2, "0:1": "=SORT(A1:A3)"})
    )
    rendered = render_xlsx(content, title="B")
    values = load_workbook(io.BytesIO(rendered), data_only=True).active
    assert [values.cell(row=r, column=2).value for r in (1, 2, 3)] == [1, 2, 3]
    formula = load_workbook(io.BytesIO(rendered)).active["B1"].value
    assert (formula.ref, formula.text) == ("B1:B3", "=_xlfn._xlws.SORT(A1:A3)")
    # Excel is told that it may fill more or fewer.
    with zipfile.ZipFile(io.BytesIO(rendered)) as package:
        assert package.read("xl/worksheets/sheet1.xml").count(b' cm="1"') == 1
        assert b"XLDAPR" in package.read("xl/metadata.xml")
        for part in ("[Content_Types].xml", "xl/_rels/workbook.xml.rels"):
            assert package.read(part).count(b"/xl/metadata.xml") == 1
    # Read back, the formula has nothing in its way.
    (read,) = parse_spreadsheet_file("b.xlsx", rendered)["sheets"]
    assert read["cells"] == content["sheets"][0]["cells"]

    rows = list(csv.reader(io.StringIO(render_csv(content).decode("utf-8-sig"))))
    assert rows == [["3", "1"], ["1", "2"], ["2", "3"]]


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        (
            "=LET(x,A1,y,x*2,x+y)",
            "=_xlfn.LET(_xlpm.x,A1,_xlpm.y,_xlpm.x*2,_xlpm.x+_xlpm.y)",
        ),
        (
            '=LAMBDA(a,[b],a&"a")(A1)',
            '=_xlfn.LAMBDA(_xlpm.a,[_xlop.b],_xlpm.a&"a")(A1)',
        ),
        (
            "=LET(f,LAMBDA(q,q+1),f(2))",
            "=_xlfn.LET(_xlpm.f,_xlfn.LAMBDA(_xlpm.q,_xlpm.q+1),_xlpm.f(2))",
        ),
        ("=SUM(IF(x,1,x),'x y'!A1,x!B2)", "=SUM(IF(x,1,x),'x y'!A1,x!B2)"),
        ("=SUM('My sheet'!$D$1#)", "=SUM(_xlfn.ANCHORARRAY('My sheet'!$D$1))"),
        ("=@A1:A9+@SUM(B:B)", "=_xlfn.SINGLE(A1:A9)+SUM(B:B)"),
        (
            "=SKEW.P(TAKE(A1:B9,2))&LOG10(A1)",
            "=_xlfn.SKEW.P(_xlfn.TAKE(A1:B9,2))&LOG10(A1)",
        ),
        ('=IF(A1#REF!,"D1#","@")', '=IF(A1#REF!,"D1#","@")'),
    ],
)
def test_a_formula_is_spelled_as_excels_format_does(typed: str, stored: str) -> None:
    assert _excel_formula(typed)[0] == stored


def test_csv_holds_what_each_cell_of_the_first_sheet_on_show_shows() -> None:
    content = _workbook(
        _sheet("Hidden", {"0:0": "not this one"}, hidden=True),
        _sheet(
            "Shown",
            {
                "0:0": 2,
                "0:1": "=A1*-3",
                "0:2": "=1/0",
                "0:3": 46027,
                "0:4": "'=A1",
                "0:5": "'quoted",
                "0:6": "-text",
                "1:0": "2026-01-05",
                "1:1": 46143.75,
                "1:2": 1,
                "2:0": 0.125,
                "2:1": -1234.5,
                "2:2": "'2026-05-01",
            },
            cellStyles={
                "0:3": {"format": {"type": "date", "pattern": "us"}},
                "1:0": {"format": {"type": "date", "pattern": "iso"}},
                "1:1": {"format": {"type": "date", "pattern": "iso"}},
                "1:2": {"format": {"type": "date", "pattern": "iso"}},
                "2:0": {"format": {"type": "percent", "decimals": 1}},
                "2:1": {
                    "format": {
                        "type": "currency",
                        "currency": "USD",
                        "decimals": 2,
                        "negatives": "parens",
                    }
                },
                "2:2": {"format": {"type": "date", "pattern": "us"}},
            },
        ),
    )
    rows = list(csv.reader(io.StringIO(render_csv(content).decode("utf-8-sig"))))
    # A date shows its time of day when it has one, and Excel's count of days
    # (serial 1 is 1 January 1900).
    assert rows == [
        ["2", "-6", "#DIV/0!", "01/05/2026", "'=A1", "quoted", "'-text"],
        ["2026-01-05", "2026-05-01 18:00", "1900-01-01", "", "", "", ""],
        # Amounts as the grid shows them; text typed as text stays as typed.
        ["12.5%", "($1,234.50)", "2026-05-01", "", "", "", ""],
    ]


def test_an_xlsx_date_with_a_time_of_day_shows_it() -> None:
    iso = {"format": {"type": "date", "pattern": "iso"}}
    sheet = _rendered(
        _workbook(
            _sheet(
                "S",
                {"0:0": 46143.75, "0:1": "=A1", "0:2": 46143},
                cellStyles={"0:0": iso, "0:1": iso, "0:2": iso},
            )
        )
    )
    assert [sheet.cell(row=1, column=c).number_format for c in (1, 2, 3)] == [
        "yyyy-mm-dd hh:mm",
        "yyyy-mm-dd hh:mm",
        "yyyy-mm-dd",
    ]


def test_csv_writes_a_formula_as_text_when_its_value_cannot_be_worked_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*_: Any, **__: Any) -> Any:
        raise editor_engine.EditorError("the editor ran out of memory")

    monkeypatch.setattr(editor_engine, "sheet_values", refuse)
    content = _workbook(_sheet("S", {"0:0": 2, "0:1": "=A1*2"}))
    rows = list(csv.reader(io.StringIO(render_csv(content).decode("utf-8-sig"))))
    assert rows == [["2", "'=A1*2"]]


def test_a_theme_font_reaches_the_workbook_by_its_name() -> None:
    """A cell set in a theme font names its role; Excel is given the font."""
    styles = {
        "0:0": {"style": {"fontFamily": "brand:heading"}},
        "0:1": {"style": {"fontFamily": "brand:body", "bold": True}},
    }
    sheet = _rendered(
        _workbook(_sheet("S", {"0:0": 1, "0:1": 2}, cellStyles=styles)), THEME
    )

    assert sheet.cell(row=1, column=1).font.name == "Acme Grotesk"
    assert sheet.cell(row=1, column=2).font.name == "Verdana"


def test_a_theme_color_reaches_the_workbook_as_its_themes() -> None:
    edge = {"style": "thin", "color": "theme:secondary"}
    styles = {
        "0:0": {
            "style": {
                "color": "theme:primary",
                "fill": "theme:accent-lighter-80",
                "border": {"top": edge},
            }
        }
    }
    content = _workbook(_sheet("S", {"0:0": 1}, cellStyles=styles))
    cell = _rendered(content, THEME).cell(row=1, column=1)
    assert (cell.font.color.theme, cell.font.color.tint) == (4, 0)
    assert (cell.fill.start_color.theme, cell.fill.start_color.tint) == (6, 0.8)
    assert cell.border.top.color.theme == 5

    # Read back, the cells are in the same colors and the file in the same
    # theme: its body font, and a fill in a Light 1 that is not white.
    styles["0:1"] = {"style": {"fill": "theme:light1"}}
    kept = {**THEME, "colors": {**THEME["colors"], "light1": "#fff8e7"}}
    content = _workbook(_sheet("S", {"0:0": 1, "0:1": 2}, cellStyles=styles))
    out = render_xlsx(content, title="B", data={"theme": kept})
    read, theme = parse_workbook("b.xlsx", out)
    (sheet,) = read["sheets"]
    assert sheet["cellStyles"] == styles
    assert theme is not None
    assert theme.model_dump(mode="json") == kept


def test_a_cell_style_is_a_named_style_under_the_cells_own_look() -> None:
    """The style is the workbook's, under Excel's name for it and in the
    theme's values; the cell is drawn as its look says, which picking the
    style copied in, so what was taken off since stays off."""
    rule = {"style": "thin", "color": "theme:primary"}
    styles = {
        "0:0": {"style": {"style": "good", "fill": "#c6efce", "color": "#006100"}},
        "0:1": {
            "style": {
                "style": "primary-20",
                "fill": "theme:primary-lighter-80",
                "bold": True,
            }
        },
        # Total, with its bold turned off.
        "0:2": {"style": {"style": "total", "bold": False, "border": {"top": rule}}},
    }
    sheet = _rendered(
        _workbook(_sheet("S", {"0:0": 1, "0:1": 2, "0:2": 3}, cellStyles=styles)),
        THEME,
    )

    good, themed = sheet.cell(row=1, column=1), sheet.cell(row=1, column=2)
    total = sheet.cell(row=1, column=3)
    assert (total.style, total.font.bold) == ("Total", False)
    assert total.border.top.color.theme == 4
    assert total.border.bottom is None
    assert (good.style, good.fill.start_color.rgb) == ("Good", "FFC6EFCE")
    assert themed.style == "20% - Accent1"
    assert themed.fill.start_color.tint == 0.8
    assert themed.font.bold is True
    assert {"Good", "20% - Accent1"} <= set(sheet.parent.named_styles)


def test_a_preset_reaches_the_workbook_as_its_hex() -> None:
    """Excel has no themes: a preset is its light value, and a see-through
    fill is laid over the white sheet."""
    styles = {"0:0": {"style": {"color": "red", "fill": "#0000ff80"}}}
    sheet = _rendered(
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [_sheet("S", {"0:0": 1}, cellStyles=styles)],
        }
    )

    cell = sheet.cell(row=1, column=1)
    assert cell.font.color.rgb == f"FF{PRESET_HEX['red'][1:].upper()}"
    assert cell.fill.start_color.rgb == "FF7F7FFF"


LOOT = {"0:0": "Item", "0:1": "Gold", "1:0": "Dagger", "1:1": 50, "2:0": "Total"}
TABLE = {
    "cell": "0:0",
    "name": "Loot",
    "rows": 3,
    "cols": 2,
    "style": "header-primary",
    "headerRow": True,
    "totalRow": True,
    "rowStripes": True,
}


def _with_table(cells: dict, **extra: Any) -> dict:
    return _workbook(_sheet("Loot", cells, tables={"t1": TABLE}, **extra))


def test_a_table_is_excels_own_and_comes_back_as_it_was() -> None:
    content = _with_table({**LOOT, "2:1": "=SUM(B2:B2)"})

    sheet = _rendered(content, THEME)
    (table,) = sheet.tables.values()
    assert (table.ref, table.headerRowCount, table.totalsRowCount) == ("A1:B3", 1, 1)
    assert [column.name for column in table.tableColumns] == ["Item", "Gold"]
    assert table.autoFilter is None
    # The style draws the header, not the cells.
    assert sheet["A1"].fill.fill_type is None
    (style,) = sheet.parent._table_styles.tableStyle
    assert style.name == table.tableStyleInfo.name == "header-primary"
    header = next(e for e in style.tableStyleElement if e.type == "headerRow")
    drawn = sheet.parent._differential_styles.styles[header.dxfId]
    assert drawn.font.b and drawn.fill.bgColor.type == "theme"

    data = render_xlsx(content, title="B", data={"theme": THEME})
    (read,) = parse_workbook("b.xlsx", data)[0]["sheets"]
    assert list(read["tables"].values()) == [TABLE]


def test_a_table_saved_without_a_name_is_given_a_free_one() -> None:
    unnamed = {key: value for key, value in TABLE.items() if key != "name"}
    content = _workbook(
        _sheet("Loot", LOOT, tables={"t1": unnamed}),
        _sheet("More", LOOT, tables={"t2": {**TABLE, "name": "table1"}}),
    )

    data = render_xlsx(content, title="B", data={"theme": THEME})

    book = load_workbook(io.BytesIO(data))
    assert [name for sheet in book for name in sheet.tables] == ["Table2", "table1"]


def test_a_table_keeps_a_number_for_its_total_and_its_theme_alone() -> None:
    """The workbook's theme comes back where only a table is in its colors. A
    cell filled white in the style's dark header has dark text."""
    white = {"0:1": {"style": {"fill": "#ffffff"}}}
    content = _with_table({**LOOT, "2:1": 500}, cellStyles=white)

    sheet = _rendered(content, THEME)
    assert len(sheet.tables) == 1 and sheet["B3"].value == 500
    assert sheet["B1"].font.color.rgb == "FF000000"

    data = render_xlsx(_with_table(LOOT), title="B", data={"theme": THEME})
    _, theme = parse_workbook("b.xlsx", data)
    assert theme is not None


def test_a_table_drawn_as_cells_has_its_blank_rows() -> None:
    table = {**TABLE, "rows": 6, "totalRow": False}
    cells = {"0:0": "Item", "0:1": "Item", "1:0": "Dagger"}

    sheet = _rendered(_workbook(_sheet("Loot", cells, tables={"t1": table})), THEME)

    assert sheet["B6"].fill.fill_type == "solid"


@pytest.mark.parametrize(
    ("cells", "extra"),
    [
        ({**LOOT, "0:1": "item"}, {}),
        ({**LOOT, "0:1": 2027}, {}),
        ({**LOOT}, {"merges": {"1:0": {"rows": 1, "cols": 2}}}),
    ],
    ids=["the-same-header-twice", "a-number-in-the-header", "merged-cells"],
)
def test_cells_excel_takes_no_table_for_are_drawn_as_one(cells, extra) -> None:
    """A formula that names the table has its cells instead."""
    cells = {**cells, "4:0": "=ROWS(Loot[#Data])"}
    red = {"cellStyles": {"1:0": {"style": {"fill": "#ff0000"}}}}

    sheet = _rendered(_with_table(cells, **extra, **red), THEME)

    assert not sheet.tables
    assert sheet["A5"].value == "=ROWS($A$2:$B$2)"
    assert sheet["A1"].fill.fill_type == "solid" and sheet["A1"].font.b
    assert sheet["A2"].fill.start_color.rgb == "FFFF0000"
    assert sheet["B3"].border.top.style == "double"


def test_a_table_drawn_as_cells_keeps_its_filter_and_others_their_names() -> None:
    """``Loot`` has a number for a heading; a name that only starts as its does
    is another table's."""
    left = {
        **TABLE,
        "rows": 4,
        "totalRow": False,
        "filterButtons": True,
        "filters": {"0": {"values": ["Dagger"]}},
    }
    cells = {"0:0": "Item", "0:1": 2027, "1:0": "Dagger", "2:0": "Rope", "3:0": "Map"}
    cells |= {"0:4": "Gold", "1:4": 5, "5:0": "=SUM(Loots[Gold])+ROWS(Loot[2027])"}
    kept = {"cell": "0:4", "rows": 2, "cols": 1, "name": "Loots", "headerRow": True}

    sheet = _rendered(
        _workbook(_sheet("Loot", cells, tables={"t1": left, "t2": kept})), THEME
    )

    assert list(sheet.tables) == ["Loots"]
    assert sheet["A6"].value == "=SUM(Loots[Gold])+ROWS($B$2:$B$4)"
    assert sheet.auto_filter.ref == "A1:B4"
    assert [sheet.row_dimensions[row].hidden for row in (2, 3, 4)] == [
        False,
        True,
        True,
    ]


def test_excels_own_table_styles_come_in_as_the_nearest_here() -> None:
    workbook = Workbook()
    sheet = workbook.active
    for row in (["Item", "Gold"], ["Dagger", 50]):
        sheet.append(row)
    table = Table(displayName="Loot", ref="A1:B2")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium9", showRowStripes=True)
    sheet.add_table(table)
    out = io.BytesIO()
    workbook.save(out)

    (read,) = parse_workbook("loot.xlsx", out.getvalue())[0]["sheets"]

    assert list(read["tables"].values()) == [
        {
            "cell": "0:0",
            "rows": 2,
            "cols": 2,
            "name": "Loot",
            "style": "filled-primary",
            "headerRow": True,
            "filterButtons": True,
            "rowStripes": True,
        }
    ]
