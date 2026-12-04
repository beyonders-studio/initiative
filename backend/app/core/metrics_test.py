"""The platform totals, the pool report, the runners and the queues."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from prometheus_client import REGISTRY

from app.core import metrics


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The monotonic clock the runners are read against, set by hand, and no
    runner watched but the test's own."""
    reading = [1000.0]
    monkeypatch.setattr(metrics, "time", SimpleNamespace(monotonic=lambda: reading[0]))
    monkeypatch.setattr(metrics, "_runners", {})
    return reading


def _runner(name: str, runner: str) -> float | None:
    return REGISTRY.get_sample_value(name, {"runner": runner})


def test_a_status_nobody_holds_any_more_stops_being_reported():
    metrics.record_platform_totals(
        users_by_status={"active": 3, "suspended": 1},
        guilds_by_status={"active": 2},
        live_sessions=4,
        active_by_window={"1d": 1},
    )
    metrics.record_platform_totals(
        users_by_status={"active": 4},
        guilds_by_status={"active": 2},
        live_sessions=5,
        active_by_window={"1d": 2},
    )

    assert REGISTRY.get_sample_value("initiative_users", {"status": "active"}) == 4
    assert (
        REGISTRY.get_sample_value("initiative_users", {"status": "suspended"}) is None
    )
    assert REGISTRY.get_sample_value("initiative_sessions_active") == 5
    assert REGISTRY.get_sample_value("initiative_active_users", {"window": "1d"}) == 2


def test_a_page_view_outside_the_route_list_is_counted_as_other():
    before = (
        REGISTRY.get_sample_value(
            "initiative_page_views_total", {"route": metrics.OTHER_PAGE}
        )
        or 0
    )

    metrics.record_page_view("/c/42/projects/913")

    assert (
        REGISTRY.get_sample_value(
            "initiative_page_views_total", {"route": metrics.OTHER_PAGE}
        )
        == before + 1
    )
    assert (
        REGISTRY.get_sample_value(
            "initiative_page_views_total", {"route": "/c/42/projects/913"}
        )
        is None
    )


def test_a_runner_reports_how_long_since_it_came_round_beside_its_bound(
    clock: list[float],
):
    metrics.watch_runner("mail", stale_after=615.0)
    clock[0] += 40
    metrics.runner_passed("mail")
    clock[0] += 25

    assert _runner("initiative_runner_seconds_since_pass", "mail") == 25
    assert _runner("initiative_runner_stale_after_seconds", "mail") == 615


def test_a_runner_that_stops_coming_round_is_still_reported(clock: list[float]):
    """A dead loop is a number that keeps growing, not a series that goes."""
    metrics.watch_runner("mail", stale_after=615.0)
    clock[0] += 7200

    assert _runner("initiative_runner_seconds_since_pass", "mail") == 7200


def test_a_runner_nobody_watches_is_not_reported(clock: list[float]):
    metrics.runner_passed("driven-by-a-test")

    assert _runner("initiative_runner_seconds_since_pass", "driven-by-a-test") is None


def test_a_queue_left_out_of_a_reading_keeps_its_last_age():
    metrics.record_queue_ages({"email_outbox": 30.0, "notice_outbox": 0.0})
    metrics.record_queue_ages({"notice_outbox": 5.0})

    def age(queue: str) -> float | None:
        return REGISTRY.get_sample_value(
            "initiative_queue_oldest_due_seconds", {"queue": queue}
        )

    assert age("email_outbox") == 30
    assert age("notice_outbox") == 5


def test_every_email_outcome_is_reported_before_the_first_send():
    """So a rate over it starts from zero rather than from a missing series."""
    for outcome in metrics.EMAIL_SEND_OUTCOMES:
        assert (
            REGISTRY.get_sample_value(
                "initiative_email_outbox_sends_total", {"outcome": outcome}
            )
            is not None
        ), outcome
