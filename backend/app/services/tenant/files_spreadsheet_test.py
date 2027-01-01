"""Unit tests for the spreadsheet-content normalizer.

The normalizer decides what a saved workbook contains: it builds its output
from an allow-list of known keys, so anything it doesn't name is discarded.
That makes it the place a schema addition is most easily forgotten, and the
failure is quiet — the live collaborative file keeps carrying the new
field, so the feature works for a whole session and is gone on reload.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from app.services.tenant.files_spreadsheet import (
    FileContentError,
    normalize_spreadsheet_content,
)

FIXTURE = (
    Path(__file__).parents[4]
    / "frontend"
    / "src"
    / "lib"
    / "spreadsheet"
    / "sheet-schema.fixture.json"
)


def _leaf_paths(value: Any, prefix: str = "") -> set[str]:
    """Every leaf in a value, as a dotted path.

    Map keys that are data rather than schema — cell keys, row and column
    indexes — collapse to ``*``, so ``columns.0.width`` and
    ``columns.7.width`` are one path rather than two.
    """
    if not isinstance(value, dict):
        return {prefix} if prefix else set()
    out: set[str] = set()
    for key, child in value.items():
        segment = "*" if re.fullmatch(r"\d+(:\d+)?", str(key)) else str(key)
        out |= _leaf_paths(child, f"{prefix}.{segment}" if prefix else segment)
    return out


@pytest.mark.always
def test_schema_fixture_survives_normalization() -> None:
    """Every field the shared fixture defines comes back out.

    The fixture is one maximal sheet, shared with the client parser, which
    asserts the same thing in ``frontend/src/lib/spreadsheet/content.test.ts``.
    Add a field to the schema and both sides fail until they carry it.
    """
    if not FIXTURE.exists():  # a backend-only checkout has no frontend tree
        pytest.skip("frontend tree not present")

    sheet = json.loads(FIXTURE.read_text())["sheet"]
    # The fixture sheet is hidden, and a workbook with nothing on show has
    # its first sheet revealed — so it needs a companion to stay hidden and
    # prove the flag survives.
    normalized = normalize_spreadsheet_content(
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [{"id": "visible", "name": "Visible"}, sheet],
        }
    )
    kept = _leaf_paths(normalized["sheets"][1])
    assert sorted(path for path in _leaf_paths(sheet) if path not in kept) == []


def test_only_a_set_hidden_flag_is_stored_and_one_sheet_stays_on_show() -> None:
    """Only the flag being set means anything: ``true`` stays on its line, and
    ``false`` leaves nothing behind rather than filling every saved workbook
    with noise. Every sheet hidden leaves nothing to render, and xlsx cannot
    express it at all, so the first sheet is shown regardless of what the
    payload asked for."""
    normalized = normalize_spreadsheet_content(
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                {
                    "id": "s1",
                    "name": "S",
                    "cells": {},
                    "columns": {
                        "0": {"hidden": False},
                        "1": {"hidden": False, "width": 90},
                        "4": {"hidden": True},
                    },
                    "rows": {"9": {"hidden": True, "height": 30}},
                }
            ],
        }
    )
    sheet = normalized["sheets"][0]
    assert sheet["columns"] == {"1": {"width": 90}, "4": {"hidden": True}}
    assert sheet["rows"] == {"9": {"hidden": True, "height": 30}}

    normalized = normalize_spreadsheet_content(
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                {"id": "s1", "name": "One", "hidden": True},
                {"id": "s2", "name": "Two", "hidden": True},
            ],
        }
    )
    states = [sheet.get("hidden") for sheet in normalized["sheets"]]
    assert states == [None, True]


def test_a_font_is_kept_only_as_a_name_the_grid_can_quote() -> None:
    names = {
        "0": "Georgia",
        "1": 'Arial", red',
        "2": "Back\\slash",
        "3": "Line\nbreak",
        "4": "   ",
        "5": "x" * 65,
    }
    normalized = normalize_spreadsheet_content(
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                {
                    "id": "s1",
                    "name": "S",
                    "cells": {},
                    "columns": {
                        key: {"width": 90, "style": {"fontFamily": name}}
                        for key, name in names.items()
                    },
                }
            ],
        }
    )
    columns = normalized["sheets"][0]["columns"]
    assert {key: column.get("style") for key, column in columns.items()} == {
        "0": {"fontFamily": "Georgia"},
        **{key: None for key in "12345"},
    }


def test_a_cell_keeps_a_style_by_name_and_its_theme_colors() -> None:
    """A cell style is kept by a name the list has, and a theme color as its
    role and step; anything else is dropped, as a bad color always is."""
    kept = {"style": "good", "fill": "theme:accent-lighter-80"}
    sheet = _sheet(
        name="S",
        cells={},
        columns={
            "0": {"width": 90, "style": kept},
            "1": {"width": 90, "style": {"style": "shiny", "color": "theme:accent-10"}},
        },
    )
    assert sheet["columns"]["0"]["style"] == kept
    assert "style" not in sheet["columns"]["1"]


def _sheet(**fields: Any) -> dict:
    """One sheet of a workbook built from ``fields``, normalized."""
    return normalize_spreadsheet_content(
        {"schema_version": 3, "kind": "spreadsheet", "sheets": [{"id": "s1", **fields}]}
    )["sheets"][0]


def test_merges_keep_whole_blocks_inside_the_grid_the_first_of_any_overlap_wins():
    sheet = _sheet(
        merges={
            "0:0": {"rows": 2, "cols": 2},
            # Overlaps the block above, which comes first.
            "1:1": {"rows": 2, "cols": 2},
            "00:5": {"rows": 1, "cols": 3},
            # One cell is no merge; nor is a block past the grid's edge.
            "4:4": {"rows": 1, "cols": 1},
            "9:999": {"rows": 1, "cols": 2},
            "99999:0": {"rows": 2, "cols": 1},
            "7:0": {"rows": True, "cols": 2},
            "8:0": {"rows": 2},
            "bad": {"rows": 2, "cols": 2},
            # Starts below the first block, beside the overlap that was dropped.
            "2:0": {"rows": 1, "cols": 2},
            "3:2": {"rows": 2, "cols": 1},
        }
    )
    assert sheet["merges"] == {
        "0:0": {"rows": 2, "cols": 2},
        "0:5": {"rows": 1, "cols": 3},
        "2:0": {"rows": 1, "cols": 2},
        "3:2": {"rows": 2, "cols": 1},
    }
    # A sheet with none stores none.
    assert "merges" not in _sheet(merges={})
    with pytest.raises(FileContentError):
        _sheet(merges=[])


def test_a_cached_value_is_kept_only_for_a_formula():
    sheet = _sheet(
        cells={
            "0:0": "=XLOOKUP(1,B1:B2,C1:C2)",
            "0:1": 3,
            "0:2": "'=1+1",
            "1:0": "=A1",
        },
        cached={"0:0": "hit", "0:1": 3, "0:2": 2, "01:0": True, "2:0": 1, "9:9": [1]},
    )
    assert sheet["cached"] == {"0:0": "hit", "1:0": True}
    assert "cached" not in _sheet(cells={"0:0": 1}, cached={"0:0": 1})


def test_sheet_names_are_told_apart_as_the_browser_tells_them_apart():
    """``sheetNameKey`` lower-cases; case folding would also make ``ß`` and
    ``ss`` one name, which the browser keeps as two."""
    normalized = normalize_spreadsheet_content(
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                {"name": "Straße"},
                {"name": "STRASSE"},
                {"name": "strasse"},
                {"name": "﻿Data　 Two"},
            ],
        }
    )
    assert [sheet["name"] for sheet in normalized["sheets"]] == [
        "Straße",
        "STRASSE",
        "strasse 2",
        "Data Two",
    ]


def test_tables_keep_the_first_of_two_that_overlap_and_only_what_is_on() -> None:
    table = {"cell": "1:1", "rows": 3, "cols": 2, "style": "header-gray"}
    content = {
        "schema_version": 3,
        "sheets": [
            {
                "id": "s1",
                "name": "One",
                "tables": {
                    "b": {**table, "cell": "2:2"},
                    "a": {**table, "headerRow": True, "totalRow": False, "other": 1},
                    "c": {**table, "cell": "4:1", "style": "no-such-style"},
                    "d": {**table, "cell": "9:9", "rows": 0},
                },
            }
        ],
    }

    [sheet] = normalize_spreadsheet_content(content)["sheets"]

    assert sheet["tables"] == {
        "a": {**table, "headerRow": True, "name": "Table1"},
        "c": {"cell": "4:1", "rows": 3, "cols": 2, "name": "Table2"},
    }
