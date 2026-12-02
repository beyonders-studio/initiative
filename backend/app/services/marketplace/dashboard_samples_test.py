"""A dashboard listing previews on rows shaped like its queries' answers."""

import pytest

from app.core.tools import Tool
from app.models.platform.marketplace import MarketplaceListingVersion
from app.services.marketplace.dashboard_samples import (
    SAMPLE_NOW,
    generate_dashboard_sample,
    normalize_dashboard_sample,
)
from app.services.marketplace.manifest_values import ListingDefinitionError
from app.services.marketplace.tool_listings import (
    installable_body,
    listing_example,
    normalize_tool_listing,
)


def _listing(*widgets: dict) -> dict:
    return normalize_tool_listing(Tool.dashboard, {"widgets": list(widgets)})


def _query(widget_id: str, sql: str, widget_type: str = "table") -> dict:
    return {
        "id": widget_id,
        "type": widget_type,
        "binding": {"source": "query", "sql": sql},
    }


def test_the_shape_is_the_querys():
    # Columns are named and typed as the statement returns them.
    envelope = _listing(
        _query(
            "w1",
            "SELECT priority, count(*) AS n FROM tasks GROUP BY priority",
        )
    )
    sample = generate_dashboard_sample(envelope, seed="x")["w1"]
    assert sample["columns"] == [
        {"name": "priority", "type": "enum"},
        {"name": "n", "type": "number"},
    ]
    # One row per group, drawn from the field's own vocabulary.
    labels = [row[0] for row in sample["rows"]]
    assert len(labels) == len(set(labels)) == 4
    assert set(labels) <= {"low", "medium", "high", "urgent"}
    assert all(isinstance(row[1], int) for row in sample["rows"])

    # A lone aggregate is one row.
    envelope = _listing(_query("w1", "SELECT count(*) AS n FROM tasks", "stat"))
    assert len(generate_dashboard_sample(envelope, seed="x")["w1"]["rows"]) == 1

    # Dates are moments around the sample day, and the same listing draws the
    # same rows every time.
    envelope = _listing(_query("w1", "SELECT title, due_date FROM tasks"))
    rows = generate_dashboard_sample(envelope, seed="x")["w1"]["rows"]
    now_ms = int(SAMPLE_NOW.timestamp() * 1000)
    day = 86_400_000
    assert all(now_ms - 14 * day <= row[1] <= now_ms + 21 * day for row in rows)
    assert generate_dashboard_sample(envelope, seed="a") == (
        generate_dashboard_sample(envelope, seed="a")
    )

    # A widget it cannot describe has no sample.
    envelope = _listing({"id": "w1", "type": "table", "binding": {"source": "query"}})
    assert generate_dashboard_sample(envelope, seed="x") == {}


def test_a_sample_is_shown_and_never_installed():
    envelope = _listing(_query("w1", "SELECT count(*) AS n FROM tasks", "stat"))
    # A listing with no sample of its own is never shown empty.
    version = MarketplaceListingVersion(
        listing_id=1, version="1.0.0", definition=envelope
    )
    example = listing_example(Tool.dashboard, "UID", version)
    assert example is not None and "w1" in example

    version = MarketplaceListingVersion(
        listing_id=1,
        version="1.0.0",
        definition=envelope,
        example={"w1": {"columns": [], "rows": []}},
    )
    assert installable_body(version, "example") is None

    # The publisher's own sample is kept when it fits the listing.
    sample = {"w1": {"columns": [{"name": "n", "type": "number"}], "rows": [[7]]}}
    assert normalize_dashboard_sample(envelope, sample)["w1"]["rows"] == [[7]]
    for sample, problem in [
        # It answers another widget.
        ({"w9": {"columns": [], "rows": []}}, "no widget"),
        # A row wider than its columns.
        (
            {"w1": {"columns": [{"name": "n", "type": "number"}], "rows": [[1, 2]]}},
            "fit",
        ),
    ]:
        with pytest.raises(ListingDefinitionError, match=problem):
            normalize_dashboard_sample(envelope, sample)
