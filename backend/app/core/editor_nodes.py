"""Walking the nodes of a Lexical editor state.

A node holds others in two places: its ``children``, and its ``$slots``, by
name, where a footnote keeps its words beside the text it is in.
"""

from collections.abc import Callable
from typing import Any


def nodes_in(node: dict[str, Any]) -> list[Any]:
    """The nodes ``node`` holds, its slots' first."""
    slots, children = node.get("$slots"), node.get("children")
    return [
        *(slots.values() if isinstance(slots, dict) else ()),
        *(children if isinstance(children, list) else ()),
    ]


def with_nodes(node: dict[str, Any], walk: Callable[[Any], Any]) -> dict[str, Any]:
    """``node`` with each node it holds as ``walk`` gives it back, and without
    those it gives nothing for. Never edits ``node``."""
    slots, children = node.get("$slots"), node.get("children")
    if isinstance(slots, dict):
        walked = {name: walk(held) for name, held in slots.items()}
        node = {**node, "$slots": {k: v for k, v in walked.items() if v is not None}}
    if isinstance(children, list):
        kept = [walk(child) for child in children]
        node = {**node, "children": [child for child in kept if child is not None]}
    return node
