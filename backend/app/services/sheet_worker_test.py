"""The spreadsheet worker's reading of OpenDocument formulas, Numbers references
and xlsx number formats."""

from types import SimpleNamespace

import pytest

from app.services.sheet_worker import _format_of, _numbers_reference, grid_formula


@pytest.mark.parametrize(
    ("written", "read"),
    [
        ("of:=SUM([.A1:.A3])", "=SUM(A1:A3)"),
        ("of:=[.$A$1]*2", "=$A$1*2"),
        ('of:=IF([.B2]>0;"yes";"no")', '=IF(B2>0,"yes","no")'),
        ('of:="a;[.b]""c"', '="a;[.b]""c"'),
        ("of:=[Data.A1]+[$Data.B1]", "=Data!A1+Data!B1"),
        ("of:=SUM(['Q1 Actuals'.C2:.C9])", "=SUM('Q1 Actuals'!C2:C9)"),
        ("of:=SUM([.A:.A])", "=SUM(A:A)"),
        ("of:=COM.MICROSOFT.IFERROR([.A1];0)", "=IFERROR(A1,0)"),
        ("msoxl:=SUM(A1:A2)", "=SUM(A1:A2)"),
        ('of:="COM.MICROSOFT.X"', '="COM.MICROSOFT.X"'),
        ("of:=['COM.MICROSOFT.Data'.A1]", "=COM.MICROSOFT.Data!A1"),
    ],
)
def test_an_opendocument_formula_is_written_as_the_grid_writes_one(written, read):
    assert grid_formula(written) == read


@pytest.mark.parametrize(
    "written",
    [
        "of:=['file:///budget.ods'#$Sheet1.A1]",
        "of:=[.#REF!]",
        "of:=SUM([Jan.A1:Feb.A1])",
        "=SUM(A1)",
    ],
    ids=["another-file", "an-error", "across-sheets", "no-namespace"],
)
def test_a_formula_the_grid_cannot_write_is_left_to_its_value(written):
    assert grid_formula(written) is None


def test_a_repeated_cell_moves_its_references_as_a_filled_one_does():
    assert grid_formula("of:=[.A1]*[.$B$1]+SUM([.C$1:.$C2])", 2, 1) == (
        "=B3*$B$1+SUM(D$1:$C4)"
    )


@pytest.mark.parametrize(
    ("number_format", "read"),
    [
        ("General", None),
        ("@", None),
        ("h:mm AM/PM", None),
        ("[h]:mm:ss", None),
        ("0.00", {"type": "fixed", "decimals": 2, "grouping": False}),
        ('0.0 "kg"', {"type": "fixed", "decimals": 1, "grouping": False}),
        ("0.0%", {"type": "percent", "decimals": 1}),
        ("yyyy-mm-dd h:mm", {"type": "date", "pattern": "iso"}),
        ("[$-409]m/d/yy h:mm AM/PM;@", {"type": "date", "pattern": "us"}),
        ("d-mmm-yy", {"type": "date", "pattern": "eu"}),
        (
            "[$€-407] #,##0.00",
            {"type": "currency", "currency": "EUR", "decimals": 2, "grouping": True},
        ),
        (
            "#,##0.00 [$CHF]",
            {"type": "currency", "currency": "CHF", "decimals": 2, "grouping": True},
        ),
        (
            '"$"#,##0.00_);[Red]("$"#,##0.00)',
            {
                "type": "currency",
                "currency": "USD",
                "decimals": 2,
                "grouping": True,
                "negatives": "redParens",
            },
        ),
        (
            "£#,##0;[Red]-£#,##0",
            {
                "type": "currency",
                "currency": "GBP",
                "decimals": 0,
                "grouping": True,
                "negatives": "red",
            },
        ),
        (
            '"NZ$"0.00;("NZ$"0.00)',
            {
                "type": "currency",
                "currency": "NZD",
                "decimals": 2,
                "grouping": False,
                "negatives": "parens",
            },
        ),
    ],
)
def test_a_number_format_reads_as_the_grids_own(number_format, read):
    assert _format_of(number_format) == read


@pytest.mark.parametrize(
    ("reference", "read"),
    [
        ({"row_start": 1, "col_start": 1}, "B2"),
        ({"row_start": 1, "col_start": 1, "col_start_is_abs": True}, "$B2"),
        ({"row_start": 1, "col_start": 1, "row_end": 2, "col_end": 3}, "B2:D3"),
        ({"col_start": 1}, "B$2:B$9"),
        ({"row_start": 3}, "$B4:$E4"),
        ({"row_start": 0, "col_start": 0, "to_table_id": 2}, "'Q1-Costs'!A1"),
    ],
)
def test_a_numbers_reference_is_written_as_the_grid_writes_one(reference, read):
    """A whole column or row is the cells between its headers and footers."""
    table = SimpleNamespace(
        number_of_header_rows=1,
        number_of_footer_rows=1,
        number_of_rows=10,
        number_of_header_columns=1,
        number_of_columns=5,
    )
    given = {
        "from_table_id": 1,
        "to_table_id": 1,
        **dict.fromkeys(("row_start", "row_end", "col_start", "col_end")),
        **dict.fromkeys(
            (
                "row_start_is_abs",
                "row_end_is_abs",
                "col_start_is_abs",
                "col_end_is_abs",
            ),
            False,
        ),
        **reference,
    }
    tables = {1: ("Budget", table), 2: ("Q1-Costs", table)}
    assert _numbers_reference(SimpleNamespace(**given), tables) == read
