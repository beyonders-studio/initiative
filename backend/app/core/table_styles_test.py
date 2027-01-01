"""The table styles draw a cell as the editors do."""

import json
from pathlib import Path

import pytest

from app.core.table_styles import (
    TABLE_PARTS,
    TABLE_STYLES,
    TABLE_STYLES_BY_NAME,
    TableShape,
    TableStyleSpec,
    table_cell_look,
)

FIXTURE = json.loads(
    (Path(__file__).parents[3] / "frontend/src/ui/table-style.fixture.json").read_text()
)
CASES = FIXTURE["cases"]
STYLES = TABLE_STYLES_BY_NAME | {
    name: TableStyleSpec(name, "", "", parts) for name, parts in FIXTURE["own"].items()
}


# The cases are the frontend's file, which picking tests by what changed
# doesn't see.
@pytest.mark.always
@pytest.mark.parametrize("case", CASES, ids=[case["note"] for case in CASES])
def test_a_cell_looks_as_the_editors_draw_it(case: dict) -> None:
    look = table_cell_look(
        STYLES[case["style"]],
        TableShape(**case["shape"]),
        *case["spot"],
        row_span=case.get("row_span", 1),
        stripe=case.get("stripe"),
    )

    assert look == case["look"]


def test_each_style_has_its_own_name_and_known_parts() -> None:
    assert len(TABLE_STYLES_BY_NAME) == len(TABLE_STYLES)
    for spec in TABLE_STYLES:
        assert set(spec.parts) <= set(TABLE_PARTS)
