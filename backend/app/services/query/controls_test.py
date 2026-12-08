"""How a request spells what a dashboard's controls are set to."""

from datetime import date

import pytest

from app.schemas.query import DateBucket
from app.schemas.sql_query import ControlPicks
from app.services.query.controls import (
    DayRange,
    PickError,
    parse_compare,
    parse_filter,
    parse_range,
    settle,
)

#: A Sunday, the last day of a month and a quarter's third month.
TODAY = date(2026, 12, 6)


def _days(first: str, last: str) -> tuple[date, date]:
    return date.fromisoformat(first), date.fromisoformat(last)


def test_a_range_means_what_sqls_defaults_mean():
    """Counted from today, which is in it; a week starts on Monday."""
    cases = {
        "today": ("2026-12-06", "2026-12-06"),
        "yesterday": ("2026-12-05", "2026-12-05"),
        "last-30-days": ("2026-11-06", "2026-12-06"),
        "last-6-months": ("2026-06-06", "2026-12-06"),
        "previous-week": ("2026-11-23", "2026-11-29"),
        "previous-month": ("2026-11-01", "2026-11-30"),
        "previous-quarter": ("2026-07-01", "2026-09-30"),
        "week-to-date": ("2026-11-30", "2026-12-06"),
        "quarter-to-date": ("2026-10-01", "2026-12-06"),
        "2026-q1": ("2026-01-01", "2026-03-31"),
        "2026-10-01..2026-12-06": ("2026-10-01", "2026-12-06"),
        # Ahead, over what is already dated there: today is in it as it is
        # in last-30-days, and a whole period has its days to come.
        "next-30-days": ("2026-12-06", "2027-01-05"),
        "next-2-weeks": ("2026-12-06", "2026-12-20"),
        "this-week": ("2026-11-30", "2026-12-06"),
        "this-month": ("2026-12-01", "2026-12-31"),
        "this-quarter": ("2026-10-01", "2026-12-31"),
        "next-week": ("2026-12-07", "2026-12-13"),
        "next-month": ("2027-01-01", "2027-01-31"),
        "next-quarter": ("2027-01-01", "2027-03-31"),
        "next-year": ("2027-01-01", "2027-12-31"),
    }
    wrong = {
        spelled: (days.first, days.last)
        for spelled, expected in cases.items()
        if ((days := parse_range(spelled, TODAY)).first, days.last) != _days(*expected)
    }
    assert not wrong, wrong
    assert parse_range("2026-10-01..2026-10-31", TODAY).bounds == (
        date(2026, 10, 1),
        date(2026, 11, 1),
    )


def test_a_comparison_compares_like_for_like():
    month_to_date = parse_range("month-to-date", TODAY)
    before = parse_compare("previous-period", month_to_date)
    assert (before.first, before.last) == _days("2026-11-01", "2026-11-06")

    whole = parse_compare("previous-period", parse_range("previous-month", TODAY))
    assert (whole.first, whole.last) == _days("2026-10-01", "2026-10-31")

    days = parse_compare(
        "previous-period", DayRange(*_days("2026-12-01", "2026-12-10"))
    )
    assert (days.first, days.last) == _days("2026-11-21", "2026-11-30")

    weekday = parse_compare("previous-year-weekday", month_to_date)
    assert weekday.first.weekday() == month_to_date.first.weekday()
    assert parse_compare("none", month_to_date) is None


def test_a_spelling_no_control_takes_is_refused():
    for spelled in (
        "last-0-days",
        "last-9999-days",
        "next-0-days",
        "next-9999-days",
        "this-day",
        "coming-week",
        "2026-q5",
        "2026-1-1..2026-02-01",
        "2026-03-01..2026-02-01",
        "2026-01-01..9999-12-31",
        "9999-q4",
    ):
        with pytest.raises(PickError):
            parse_range(spelled, TODAY)
    for spelled in ("project", "project:", "project:a", "project:١", ":1"):
        with pytest.raises(PickError):
            parse_filter(spelled)
    assert parse_filter("project:12,14") == ("project", (12, 14))
    assert parse_filter("priority:high") == ("priority", ("high",))


def test_settling_starts_on_the_saved_values_and_ignores_strangers():
    saved = {"date_range": {"range": "previous-month", "compare": "previous-year"}}
    settled = settle(saved, {"project"}, ControlPicks(), TODAY)
    assert settled.controls.dates == (date(2026, 11, 1), date(2026, 12, 1))
    assert settled.compare_days.first == date(2025, 11, 1)
    assert settled.controls.grain is None

    picks = ControlPicks(
        range="today", grain=DateBucket.month, filter=["project:3", "member:4"]
    )
    settled = settle(saved, {"project"}, picks, TODAY)
    assert settled.controls.dates == (TODAY, date(2026, 12, 7))
    assert settled.filters == {"project": (3,)}
    # No Date grouping on this dashboard, so its pick is ignored.
    assert settled.controls.grain is None
    assert settle({"date_grouping": {}}, (), picks, TODAY).controls.grain == "month"


def test_a_range_reaching_past_today_is_compared_with_nothing():
    """Its days to come hold nothing yet to set beside another's."""
    saved = {"date_range": {"range": "next-30-days", "compare": "previous-year"}}
    settled = settle(saved, (), ControlPicks(), TODAY)
    assert (settled.compare, settled.compare_days, settled.comparable) == (
        "none",
        None,
        False,
    )

    this_month = settle(saved, (), ControlPicks(range="this-month"), TODAY)
    assert not this_month.comparable and this_month.compare_days is None

    # A week to date is this week once its last day is today.
    this_week = settle(saved, (), ControlPicks(range="this-week"), TODAY)
    assert this_week.comparable and this_week.compare == "previous-year"
