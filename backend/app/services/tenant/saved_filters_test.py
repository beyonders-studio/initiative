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
    naming_tags,
    property_remap,
    remapped_property_filters,
    tag_remap,
)

DEVICE, SERVICE, SIZE = 5, 7, 55
LASER = {"property_id": DEVICE, "op": "eq", "value": "laser"}
DUE = {"property_id": SERVICE, "op": "lt", "value": "2026-11-29"}
LARGE = {"property_id": SIZE, "op": "gt", "value": 10}

#: Next service deleted.
DELETED = property_remap({SERVICE: None})


def test_a_deleted_or_merged_propertys_conditions_leave_a_filter():
    """A deleted property's conditions leave a filter, and one made a tag's
    become conditions on the tag."""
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
        # Left exactly as it is when it names none of them.
        (
            {"properties": [LASER], "tag_ids": [3]},
            {"properties": [LASER], "tag_ids": [3]},
        ),
        ({"tag_ids": [3]}, {"tag_ids": [3]}),
        # What is not a condition on a property id is not this to change.
        ({"properties": [{"op": "eq"}, "x", DUE]}, {"properties": [{"op": "eq"}, "x"]}),
    ]
    for kept, left in cases:
        got = remapped_property_filters(kept, DELETED)
        assert got == left, (kept, got)

    merged = property_remap({SERVICE: 9})
    due = {key: value for key, value in DUE.items() if key != "property_id"}
    assert remapped_property_filters({"properties": [LASER, DUE]}, merged) == {
        "properties": [LASER],
        "tag_values": [{"tag_id": 9, **due}],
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
            "gantt": {"layout": "weeks"},
        },
    }
    moved_view, parts = _moved_view(view, DELETED)
    assert parts == 1
    assert moved_view == {
        "layout": "board",
        "parts": {
            "board": {"filters": {"properties": []}, "sorting": []},
            "table": {"filters": {"properties": [LASER]}},
            "gantt": {"layout": "weeks"},
        },
    }
    assert _moved_view({"layout": "table"}, DELETED) == ({"layout": "table"}, 0)


async def test_a_column_names_a_property(session: AsyncSession):
    cases: list[tuple[dict[str, Any], list[int], bool, bool]] = [
        ({"properties": [DUE]}, [SERVICE], False, True),
        ({"properties": [LARGE]}, [DEVICE], False, False),
        ({"properties": [LASER]}, [SIZE], False, False),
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


def test_a_merged_tags_filters_name_what_it_was_merged_into():
    merged = tag_remap({3: 9})
    assert remapped_property_filters(
        {
            "tag_ids": [3, 4],
            "tag_values": [{"tag_id": 3, "op": "eq", "value": "draft"}],
            "properties": [LASER],
        },
        merged,
    ) == {
        "tag_ids": [9, 4],
        "tag_values": [{"tag_id": 9, "op": "eq", "value": "draft"}],
        "properties": [LASER],
    }


async def test_a_column_names_a_tag(session: AsyncSession):
    cases: list[tuple[Any, list[int], bool, bool]] = [
        ({"tag_ids": [3, 7]}, [7], False, True),
        ({"tag_ids": [37]}, [7], False, False),
        ({"tag_values": [{"tag_id": 7, "op": "eq"}]}, [7], False, True),
        ({"tag_values": [{"tag_id": 8, "op": "eq"}]}, [7], False, False),
        ({"grouping": {"field": "tag_ids", "hidden": ["7"]}}, [7], False, True),
        # A list keeps its filters as text inside the JSON.
        (json.dumps({"tag_ids": [7]}), [7], False, True),
        ({"columns": ["tag:7"]}, [7], False, False),
        ({"columns": ["tag:7"]}, [7], True, True),
        ({"columns": ["tag:17"]}, [7], True, False),
    ]
    wrong = []
    for stored, ids, as_fields, names in cases:
        column = cast(literal(json.dumps(stored)), JSONB)
        answer = await session.scalar(
            select(naming_tags(column, ids, as_fields=as_fields))
        )
        if answer is not names:
            wrong.append((stored, ids, as_fields, answer))
    assert not wrong, wrong
