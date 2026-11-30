"""How a saved filter's conditions on properties are told, and rewritten,
wherever a filter is kept."""

import json
from typing import Any

import pytest
from sqlalchemy import cast, literal, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.tenant.saved_filters import _moved_body, _moved_view
from app.services.tenant.tool_layouts import (
    naming_properties,
    property_remap,
    remapped_property_filters,
)

DEVICE, SERVICE, SIZE = 5, 7, 55
LASER = {"property_id": DEVICE, "op": "eq", "value": "laser"}
DUE = {"property_id": SERVICE, "op": "lt", "value": "2026-11-29"}
LARGE = {"property_id": SIZE, "op": "gt", "value": 10}

#: Next service deleted.
DELETED = property_remap({SERVICE: None})


@pytest.mark.parametrize(
    ("kept", "left"),
    [
        # The other conditions stay, in their order, with the rest of it.
        (
            {"priorities": ["high"], "properties": [LASER, DUE, LARGE]},
            {"priorities": ["high"], "properties": [LASER, LARGE]},
        ),
        # All-of with none left asks nothing of a property, as an empty list
        # always has; nothing else of the filter goes with it.
        (
            {"status_categories": ["todo"], "properties": [DUE]},
            {"status_categories": ["todo"], "properties": []},
        ),
        # The same list as text, as a tool's list keeps it: rewritten as the
        # app writes it, and dropped once it holds none.
        (
            {"property_filters": json.dumps([DUE, LASER])},
            {"property_filters": json.dumps([LASER], separators=(",", ":"))},
        ),
        ({"property_filters": json.dumps([DUE]), "tag_ids": [3]}, {"tag_ids": [3]}),
        # Left exactly as it is when it names none of them.
        (
            {"property_filters": json.dumps([LASER], indent=2)},
            {"property_filters": json.dumps([LASER], indent=2)},
        ),
        # What is not a condition on a property id is not this to change.
        (
            {"properties": [{"op": "eq"}, "x", DUE], "property_filters": "not json"},
            {"properties": [{"op": "eq"}, "x"], "property_filters": "not json"},
        ),
    ],
)
def test_a_deleted_propertys_conditions_leave_a_filter(
    kept: dict[str, Any], left: dict[str, Any]
):
    assert remapped_property_filters(kept, DELETED) == left


def test_a_merged_propertys_conditions_name_what_it_was_merged_into():
    merged = property_remap({SERVICE: 9})
    assert remapped_property_filters(
        {"properties": [DUE], "property_filters": json.dumps([LASER, DUE])}, merged
    ) == {
        "properties": [{**DUE, "property_id": 9}],
        "property_filters": json.dumps(
            [LASER, {**DUE, "property_id": 9}], separators=(",", ":")
        ),
    }


def test_only_an_embedded_task_lists_filters_are_rewritten_at_any_depth():
    embed = {
        "type": "reference-embed",
        "entityType": "task",
        "entityId": 0,
        "display": {"mode": "table", "columns": [f"property:{SERVICE}"]},
        "query": {"initiative_id": 1, "filters": {"properties": [LASER, DUE]}},
    }
    # A node of any other type is not an embed, whatever it holds.
    lookalike = {"type": "paragraph", "query": {"filters": {"properties": [DUE]}}}
    card = {"type": "reference-embed", "entityType": "task", "entityId": 4}
    body = {"root": {"children": [{"children": [embed, lookalike, card]}, embed]}}

    moved, count = _moved_body(body, DELETED)

    rewritten = {
        **embed,
        "query": {"initiative_id": 1, "filters": {"properties": [LASER]}},
    }
    assert count == 2
    assert moved == {
        "root": {"children": [{"children": [rewritten, lookalike, card]}, rewritten]}
    }
    assert _moved_body(moved, DELETED) == (moved, 0)


def test_a_view_counts_once_however_many_of_its_parts_change():
    view = {
        "layout": "board",
        "parts": {
            "board": {"filters": {"properties": [DUE]}, "sorting": []},
            "table": {"filters": {"properties": [LASER]}},
            "gantt": {"filters": {"property_filters": json.dumps([DUE])}},
        },
    }
    moved, parts = _moved_view(view, DELETED)
    assert parts == 2
    assert moved == {
        "layout": "board",
        "parts": {
            "board": {"filters": {"properties": []}, "sorting": []},
            "table": {"filters": {"properties": [LASER]}},
            "gantt": {"filters": {}},
        },
    }
    assert _moved_view({"layout": "table"}, DELETED) == ({"layout": "table"}, 0)


@pytest.mark.parametrize(
    ("stored", "ids", "as_fields", "names"),
    [
        ({"properties": [DUE]}, [SERVICE], False, True),
        ({"properties": [LARGE]}, [DEVICE], False, False),
        ({"properties": [LASER]}, [SIZE], False, False),
        ({"property_filters": json.dumps([LARGE])}, [SIZE], False, True),
        ({"property_filters": json.dumps([LARGE])}, [DEVICE], False, False),
        ({"a": {"b": [{"property_id": SERVICE}]}}, [DEVICE, SERVICE], False, True),
        ({"columns": [f"property:{SERVICE}"]}, [SERVICE], False, False),
        ({"columns": [f"property:{SERVICE}"]}, [SERVICE], True, True),
        ({"columns": [f"property:{SIZE}"]}, [DEVICE], True, False),
    ],
)
async def test_a_column_names_a_property_in_either_spelling(
    session: AsyncSession,
    stored: dict[str, Any],
    ids: list[int],
    as_fields: bool,
    names: bool,
):
    column = cast(literal(json.dumps(stored)), JSONB)
    answer = await session.scalar(
        select(naming_properties(column, ids, as_fields=as_fields))
    )
    assert answer is names
