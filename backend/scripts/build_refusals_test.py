"""The refusals read from the code (``build_refusals.py``), on routes whose own
are known."""

import build_refusals
import pytest

pytestmark = pytest.mark.always

_ITEM = "/api/v1/c/{community_id}/tasks/{task_id}/checklist/{item_id}"


def test_a_route_lists_what_it_reaches_and_no_other_branch():
    where = f"PATCH {_ITEM}"
    routes = [route for route in build_refusals.documented() if route[0] == where]
    found = build_refusals.refusals(build_refusals.Reader(), routes)
    codes = found["routes"][where]["codes"]
    # Raised in a function the handler calls, and by one that is handed the code.
    assert "CHECKLIST_ITEM_NOT_FOUND" in codes["404"]
    assert "WRITE_ACCESS_REQUIRED" in codes["403"]
    # The same function's answer for an export, which this route doesn't ask for.
    assert "EXPORT_OWNER_REQUIRED" not in codes["403"]
    assert "INVALID_TOKEN" in found["dependencies"]["get_actor_user"]["401"]
