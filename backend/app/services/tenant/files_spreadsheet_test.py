"""What the server adds to the editor's spreadsheet rules, which have their own
tests beside them (``frontend/src/lib/spreadsheet/``): it stores what they
answer, raises what they refuse, and checks the widgets."""

import json
import math
import re
from pathlib import Path
from typing import Any

import pytest

from app.core.messages import FileMessages, QueryMessages
from app.services import editor_engine
from app.services.import_engine.contract import ImportEngineError
from app.services.import_engine.importers.file import FileImporter
from app.services.tenant.dashboard_definition import MAX_WIDGETS
from app.services.tenant.files_spreadsheet import (
    FileContentError,
    UncheckedSpreadsheetError,
    check_widgets,
    normalize_spreadsheet_content,
)
from app.services.tenant.spreadsheet_import import parse_spreadsheet_file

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
def test_a_sheet_comes_back_whole_without_the_widgets_a_dashboard_refuses() -> None:
    """Every field the shared fixture defines is kept, through the editor's
    rules and the widget check; a widget of no known type is dropped, and its
    sheet saves."""
    if not FIXTURE.exists():  # a backend-only checkout has no frontend tree
        pytest.skip("frontend tree not present")

    sheet = json.loads(FIXTURE.read_text())["sheet"]
    [[widget_id, placed]] = sheet["widgets"].items()
    refused = {**placed, "widget": {**placed["widget"], "type": "no-such-widget"}}
    visible = {"id": "visible", "name": "Visible", "widgets": {"w-refused": refused}}

    first, second = normalize_spreadsheet_content(
        {"schema_version": 3, "kind": "spreadsheet", "sheets": [visible, sheet]}
    )["sheets"]

    assert "widgets" not in first
    assert list(second["widgets"]) == [widget_id]
    assert _leaf_paths(sheet) - _leaf_paths(second) == set()


def test_widgets_are_counted_and_told_apart_once_they_are_checked() -> None:
    """A refused widget takes no id and no place, a repeated id is the first
    good one's, and a workbook holds as many as a dashboard."""
    good = {"type": "stat", "binding": {"source": "query", "sql": "SELECT 1 AS n"}}

    def widgets(prefix: str, count: int, widget: dict[str, Any]) -> dict[str, Any]:
        block = {"cell": "0:0", "rows": 1, "cols": 1, "widget": widget}
        return {f"{prefix}{index}": block for index in range(count)}

    content = {
        "sheets": [
            {"widgets": widgets("a", MAX_WIDGETS, {"type": "no-such-widget"})},
            {"widgets": widgets("a", 2, good)},
            {"widgets": widgets("a", 3, good)},
            {"widgets": widgets("b", MAX_WIDGETS, good)},
        ]
    }

    kept = [list(s.get("widgets", {})) for s in check_widgets(content)["sheets"]]

    assert kept[:3] == [[], ["a0", "a1"], ["a2"]]
    assert len(kept[3]) == MAX_WIDGETS - 3


@pytest.mark.parametrize(
    "payload",
    [
        {"schema_version": 2, "cells": {"0:0": "x"}},
        {"sheets": [{"cells": {"0:0": math.nan}}]},
        {"sheets": [{"cells": {"0:0": math.inf}}]},
        {"sheets": [{"cells": {"0:0": "\ud83d"}}]},
    ],
)
def test_a_payload_that_cannot_be_stored_is_refused(payload: dict[str, Any]) -> None:
    with pytest.raises(FileContentError) as refused:
        normalize_spreadsheet_content(payload)
    assert refused.value.code == FileMessages.SPREADSHEET_INVALID_PAYLOAD


def test_a_workbook_the_editor_gives_no_answer_on_is_not_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A save says to try again, and so does the one envelope of a backup that
    holds it, leaving the rest; a file being read is too large, as where the
    worker reading it gives no answer."""

    def no_answer(content: Any) -> dict[str, Any]:
        raise editor_engine.EditorError("timeout")

    monkeypatch.setattr(editor_engine, "sheet_normalize", no_answer)
    with pytest.raises(UncheckedSpreadsheetError) as unchecked:
        normalize_spreadsheet_content({"sheets": []})
    assert unchecked.value.code == QueryMessages.SHEET_UNREADABLE
    with pytest.raises(ImportEngineError) as left_out:
        FileImporter().validate(
            {
                "type": "initiative-file",
                "file_type": "sheet",
                "name": "Budget",
            }
        )
    assert left_out.value.code == QueryMessages.SHEET_UNREADABLE
    with pytest.raises(FileContentError) as too_large:
        parse_spreadsheet_file("a.csv", b"a,b\n")
    assert too_large.value.code == FileMessages.SPREADSHEET_FILE_TOO_LARGE
