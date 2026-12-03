"""How a saved filter's conditions on properties are told, and rewritten,
wherever a filter is kept."""

import json
from typing import Any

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


def test_a_deleted_or_merged_propertys_conditions_leave_a_filter():
    """A merged property's conditions name what it was merged into."""
    cases: list[tuple[dict[str, Any], dict[str, Any]]] = [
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
    ]
    for kept, left in cases:
        got = remapped_property_filters(kept, DELETED)
        assert got == left, (kept, got)

    merged = property_remap({SERVICE: 9})
    assert remapped_property_filters(
        {"properties": [DUE], "property_filters": json.dumps([LASER, DUE])}, merged
    ) == {
        "properties": [{**DUE, "property_id": 9}],
        "property_filters": json.dumps(
            [LASER, {**DUE, "property_id": 9}], separators=(",", ":")
        ),
    }


def test_an_embedded_task_list_and_a_view_are_rewritten_and_counted():
    """Only an embedded task list's filters are rewritten, at any depth; a
    view counts once however many of its parts change."""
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

    view = {
        "layout": "board",
        "parts": {
            "board": {"filters": {"properties": [DUE]}, "sorting": []},
            "table": {"filters": {"properties": [LASER]}},
            "gantt": {"filters": {"property_filters": json.dumps([DUE])}},
        },
    }
    moved_view, parts = _moved_view(view, DELETED)
    assert parts == 2
    assert moved_view == {
        "layout": "board",
        "parts": {
            "board": {"filters": {"properties": []}, "sorting": []},
            "table": {"filters": {"properties": [LASER]}},
            "gantt": {"filters": {}},
        },
    }
    assert _moved_view({"layout": "table"}, DELETED) == ({"layout": "table"}, 0)


async def test_a_column_names_a_property_in_either_spelling(session: AsyncSession):
    cases: list[tuple[dict[str, Any], list[int], bool, bool]] = [
        ({"properties": [DUE]}, [SERVICE], False, True),
        ({"properties": [LARGE]}, [DEVICE], False, False),
        ({"properties": [LASER]}, [SIZE], False, False),
        ({"property_filters": json.dumps([LARGE])}, [SIZE], False, True),
        ({"property_filters": json.dumps([LARGE])}, [DEVICE], False, False),
        ({"a": {"b": [{"property_id": SERVICE}]}}, [DEVICE, SERVICE], False, True),
        ({"columns": [f"property:{SERVICE}"]}, [SERVICE], False, False),
        ({"columns": [f"property:{SERVICE}"]}, [SERVICE], True, True),
        ({"columns": [f"property:{SIZE}"]}, [DEVICE], True, False),
    ]
    wrong = []
    for stored, ids, as_fields, names in cases:
        column = cast(literal(json.dumps(stored)), JSONB)
        answer = await session.scalar(
            select(naming_properties(column, ids, as_fields=as_fields))
        )
        if answer is not names:
            wrong.append((stored, ids, as_fields, answer))
    assert not wrong, wrong
