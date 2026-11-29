"""How a scope's sharing and activity are cut into parts an import reads
whole (``backup_extras.bounded_parts``)."""

from app.services.export.backup_extras import _size, bounded_parts


def _comment(n: int) -> dict:
    return {"body": f"comment {n} " + "x" * 40, "author_handle": "cook#0001"}


def _held(part: tuple[dict, list]) -> int:
    items, edges = part
    return sum(_size({ref: entry}) for ref, entry in items.items()) + sum(
        _size(edge) for edge in edges
    )


def test_nothing_makes_no_part_and_what_fits_makes_one():
    assert bounded_parts({}, []) == []
    items = {"post:1": {"created_at": "2026-01-01"}}
    edges = [{"source": "task:1", "type": "related_to", "target": "task:2"}]
    assert bounded_parts(items, edges, budget=10_000) == [(items, edges)]


def test_items_and_edges_go_on_across_parts_in_order_each_under_budget():
    items = {f"post:{n}": {"comments": [_comment(n)]} for n in range(1, 11)}
    edges = [
        {"source": f"task:{n}", "type": "related_to", "target": f"task:{n + 1}"}
        for n in range(1, 6)
    ]
    budget = 400
    parts = bounded_parts(items, edges, budget=budget)
    assert len(parts) > 2
    assert all(_held(part) <= budget for part in parts)
    assert [ref for held, _ in parts for ref in held] == list(items)
    assert [edge for _, held in parts for edge in held] == edges


def test_an_item_too_big_for_a_part_goes_on_by_its_lists_its_history_first():
    entry = {
        "created_at": "2026-01-01",
        "author_handle": "planner#0001",
        "comments": [_comment(n) for n in range(1, 9)],
        "reactions": [{"handle": "cook#0001", "emoji": "\N{FIRE}"}],
    }
    parts = bounded_parts({"post:1": entry, "post:2": {"x": 1}}, budget=300)
    pieces = [held["post:1"] for held, _ in parts if "post:1" in held]
    assert len(pieces) > 2
    assert pieces[0]["created_at"] == "2026-01-01"
    assert all("created_at" not in piece for piece in pieces[1:])
    assert [c for piece in pieces for c in piece.get("comments", [])] == entry[
        "comments"
    ]
    assert [r for piece in pieces for r in piece.get("reactions", [])] == entry[
        "reactions"
    ]
    assert "post:2" in parts[-1][0]


def test_an_item_with_no_splittable_lists_stays_whole():
    grants = {"project:1": [{"handle": "cook#0001", "level": "read"}] * 20}
    assert bounded_parts(grants, splittable=(), budget=100) == [(grants, [])]
