from app.core.editor_nodes import nodes_in, with_nodes


def test_a_nodes_slots_are_walked_with_its_children() -> None:
    note = {"type": "footnotetext", "children": [{"type": "text", "text": "a"}]}
    node = {"$slots": {"note": note}, "children": [{"type": "text", "text": "b"}]}
    assert nodes_in(node) == [note, {"type": "text", "text": "b"}]
    assert nodes_in({"$slots": None, "children": "x"}) == []

    shouted = with_nodes(node, lambda held: {**held, "seen": True})
    assert shouted["$slots"]["note"]["seen"] and shouted["children"][0]["seen"]
    assert "seen" not in note
    assert with_nodes(node, lambda held: None) == {"$slots": {}, "children": []}
