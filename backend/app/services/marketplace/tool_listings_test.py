"""A tool's listing is its export envelope, held to its own importer."""

import pytest

from app.core.tools import Tool
from app.services.import_engine import limits as import_limits
from app.services.marketplace.definitions import (
    normalize_listing_definition,
    normalize_listing_example,
)
from app.services.marketplace.manifest_values import ListingDefinitionError
from app.services.marketplace.tool_listings import (
    example_is_generated,
    normalize_tool_listing,
)
from app.services.tenant.dashboard_definition import normalize_dashboard_definition

CANVAS = {
    "widgets": [
        {
            "id": "w1",
            "type": "stat",
            "binding": {"source": "query", "sql": "SELECT count(*) AS n FROM tasks"},
        }
    ]
}


def _wiki(count: int = 1, **extra) -> dict:
    return {
        "type": "initiative-wiki",
        "name": "Handbook",
        "pages": [
            {"title": f"Page {i}", "slug": f"page-{i}", "position": i, "content": {}}
            for i in range(count)
        ],
        **extra,
    }


def test_the_envelope_is_stored_as_the_importer_reads_it():
    # A listing is refused unless it is that tool's envelope.
    accepted = []
    for tool in Tool:
        try:
            normalize_tool_listing(tool, {"type": "initiative-something-else"})
        except ListingDefinitionError:
            continue
        accepted.append(tool)
    assert not accepted, accepted

    # Unknown keys, and where it was exported from, are dropped.
    stored = normalize_tool_listing(
        Tool.wiki,
        _wiki(
            stray="not part of the envelope",
            source_instance_url="https://elsewhere",
            source_guild_id=4,
        ),
    )
    assert not {"stray", "source_instance_url", "source_guild_id"} & set(stored)
    assert stored["pages"][0]["title"] == "Page 0"

    # A re-published version is compared against what is stored, so the
    # stored form has to be a fixed point or every re-seed is refused.
    for tool, body in [
        (Tool.wiki, _wiki()),
        (
            Tool.dashboard,
            {"type": "initiative-dashboard", "name": "Board", "definition": CANVAS},
        ),
        (Tool.dashboard, CANVAS),
    ]:
        once = normalize_tool_listing(tool, body)
        assert normalize_tool_listing(tool, once) == once, tool

    # A listing is bounded by the inline import ceiling.
    too_many = _wiki(count=import_limits.IMPORT_INLINE_MAX_ROWS + 1)
    with pytest.raises(ListingDefinitionError, match="rows"):
        normalize_tool_listing(Tool.wiki, too_many)


def test_a_dashboard_listing_is_a_canvas_this_build_draws():
    # A bare canvas is wrapped in the envelope: the exact shape migration
    # 20260923_0370 writes for a stored one, so a listing re-published at the
    # same version still matches.
    assert normalize_listing_definition("dashboard", CANVAS) == {
        "schema_version": 1,
        "type": "initiative-dashboard",
        "name": "",
        "description": None,
        "definition": normalize_dashboard_definition(CANVAS),
        "config": {},
        "tags": [],
        "properties": [],
    }

    # Its configuration is the installer's.
    stored = normalize_tool_listing(
        Tool.dashboard,
        {
            "type": "initiative-dashboard",
            "name": "Board",
            "definition": CANVAS,
            "config": {"widgets": {"w1": {"project_id": 12}}},
        },
    )
    assert stored["config"] == {}

    with pytest.raises(ListingDefinitionError, match="dashboard"):
        normalize_tool_listing(
            Tool.dashboard,
            {"widgets": [{"id": "w1", "type": "hologram", "binding": {}}]},
        )


def test_a_listings_example_is_held_to_its_tools_rules():
    # A content tool takes its publisher's example.
    assert not example_is_generated(Tool.wiki)
    example = normalize_listing_example("wiki", _wiki(count=3), _wiki())
    assert example is not None
    assert len(example["pages"]) == 3
    with pytest.raises(ListingDefinitionError):
        normalize_listing_example("wiki", {"type": "initiative-post"}, _wiki())
    assert normalize_listing_example("wiki", None, _wiki()) is None

    # A dashboard's example is its sample answers, by widget, never another
    # dashboard to install.
    assert example_is_generated(Tool.dashboard)
    definition = normalize_listing_definition("dashboard", CANVAS)
    with pytest.raises(ListingDefinitionError, match="no widget"):
        normalize_listing_example("dashboard", CANVAS, definition)

    # A kind that is no tool carries none.
    with pytest.raises(ListingDefinitionError):
        normalize_listing_example("profile_pack", _wiki(), {})

    # Every tool whose example is generated can draw one.
    from app.services.marketplace.tool_listings import _sample_makers

    generated = {tool for tool in Tool if example_is_generated(tool)}
    assert generated <= set(_sample_makers())
