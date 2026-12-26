"""What a dashboard's controls are set to, read from how a request spells it.

A dashboard may hold three kinds of control (``definition.controls``): a Date
range with its comparison, a Filter for each kind of thing it picks (a person,
a project, a closed list), and a Date grouping. A widget follows one because its
statement names it (:mod:`app.services.query.resolve`): ``in_date_range(col)``,
``in_filter(col)`` and ``date_trunc(grain, col)``. What they are set to reaches
the statement as parameters, or for the grouping as one of five units, so
nothing a reader sends is ever written into SQL as they wrote it.

One spelling serves the saved starting value, the address bar and the API:
``last-30-days``, ``quarter-to-date``, ``2026-q3``, ``2026-10-01..2026-12-06``.
A range means what SQL's defaults mean: ``last-30-days`` is
``col >= current_date - 30`` through today, and a week starts on Monday as
``date_trunc('week', …)`` counts one.

A range may reach ahead of today, over what is already dated there: tasks
due, events coming. ``next-30-days`` is today through 30 days on, as
``last-30-days`` mirrors it back; ``this-month`` is the whole month, the days
to come with the days gone; ``next-month`` the whole month after this one.
Nothing has happened in those days yet, so a range reaching past today is
compared with nothing.
"""

from __future__ import annotations

import calendar
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from app.core.errors import CodedError
from app.core.messages import QueryMessages
from app.core.user_input_validators import resolve_zone
from app.schemas.query import DateBucket
from app.schemas.sql_query import ControlPicks
from app.services.fields.spec import FILTER_ID_KINDS

#: The types of control, as a definition stores them.
DATE_RANGE_CONTROL = "date_range"
FILTER_CONTROL = "filter"
DATE_GROUPING_CONTROL = "date_grouping"
CONTROL_TYPES = (DATE_RANGE_CONTROL, FILTER_CONTROL, DATE_GROUPING_CONTROL)

#: The words a statement follows the controls by.
IN_DATE_RANGE = "in_date_range"
IN_FILTER = "in_filter"
GRAIN = "grain"
#: What a statement that names ``in_date_range`` follows, as
#: :attr:`ResolvedQuery.follows` says it; the Date grouping is ``grain`` and a
#: Filter ``filter:<key>``.
DATES = "dates"

#: The units a Date grouping takes, as ``date_trunc`` spells them.
GRAINS = tuple(bucket.value for bucket in DateBucket)
#: What ``grain`` reads as with no Date grouping to follow, and what one
#: starts on when its author chose none.
DEFAULT_GRAIN = "week"
#: The range a Date range starts on when its author chose none.
DEFAULT_RANGE = "last-30-days"

_ID_KEYS = frozenset(kind.value for kind in FILTER_ID_KINDS)

#: The most values one Filter picks at once.
MAX_FILTER_VALUES = 100
#: The longest value of a closed list a Filter picks.
_MAX_FILTER_VALUE_LENGTH = 100

#: The calendar periods a range may be a whole or a to-date part of.
_PERIODS = ("week", "month", "quarter", "year")
#: How many months each period after a week is.
_PERIOD_MONTHS = {"month": 1, "quarter": 3, "year": 12}
#: The units ``last-<n>-<unit>`` and ``next-<n>-<unit>`` count in, by their
#: plural.
_UNITS = {"days": "day", **{f"{period}s": period for period in _PERIODS}}
#: The most of a unit ``last-<n>-<unit>`` reaches back, or ``next-<n>-<unit>``
#: ahead.
_MAX_UNITS = 1000

#: What a comparison may be, beside a custom range.
COMPARISONS = ("none", "previous-period", "previous-year", "previous-year-weekday")


class PickError(CodedError):
    """A pick none of the spellings above say."""

    def __init__(self, spelled: str) -> None:
        super().__init__(QueryMessages.CONTROL_PICK_INVALID, 422, detail=spelled)


@dataclass(frozen=True)
class Controls:
    """What a dashboard's controls are set to, for the statements on it."""

    #: The days the Date range covers: its first, and the day after its last.
    #: ``None`` where there is no Date range.
    dates: tuple[date, date] | None = None
    #: What each Filter picked, by its key. A Filter at All is absent.
    filters: tuple[tuple[str, tuple[Any, ...]], ...] = ()
    #: The Date grouping's unit, or ``None`` where there is none.
    grain: str | None = None

    def picked(self, key: str) -> tuple[Any, ...] | None:
        return dict(self.filters).get(key)


#: Nothing set: every word reads as if there were no control to follow.
NO_CONTROLS = Controls()


@dataclass(frozen=True)
class DayRange:
    """A run of whole days, both ends included."""

    first: date
    last: date
    #: The calendar period it is a whole or a to-date part of, which its
    #: previous period steps back by.
    period: str | None = None

    @property
    def bounds(self) -> tuple[date, date]:
        """Its first day, and the day after its last."""
        return self.first, self.last + timedelta(days=1)


def _months_back(day: date, months: int) -> date:
    """*day*, *months* months earlier; the 31st of March a month back is the
    last of February."""
    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _step_back(day: date, period: str, count: int = 1) -> date:
    if period == "day":
        return day - timedelta(days=count)
    if period == "week":
        return day - timedelta(weeks=count)
    return _months_back(day, _PERIOD_MONTHS[period] * count)


def _period_start(day: date, period: str) -> date:
    if period == "week":
        return day - timedelta(days=day.weekday())
    if period == "year":
        return date(day.year, 1, 1)
    if period == "quarter":
        return date(day.year, (day.month - 1) // 3 * 3 + 1, 1)
    return date(day.year, day.month, 1)


def _day(text: str) -> date:
    """A day written ``YYYY-MM-DD`` and in no other form."""
    try:
        day = date.fromisoformat(text)
    except ValueError as err:
        raise PickError(text) from err
    if day.isoformat() != text:
        raise PickError(text)
    return day


def _custom(text: str) -> DayRange | None:
    """``first..last``, or ``None`` when *text* is not one. Its last day
    has a day after it, which its bounds end on."""
    first, separator, last = text.partition("..")
    if not separator:
        return None
    days = DayRange(_day(first), _day(last))
    if days.first > days.last or days.last == date.max:
        raise PickError(text)
    return days


def _quarter(text: str) -> DayRange | None:
    """``2026-q3``, or ``None`` when *text* is not one."""
    year, separator, quarter = text.partition("-q")
    if not separator or len(year) != 4 or not year.isdigit():
        return None
    if quarter not in ("1", "2", "3", "4"):
        raise PickError(text)
    first = date(int(year), int(quarter) * 3 - 2, 1)
    next_quarter = _months_back(first, -3)
    return DayRange(first, next_quarter - timedelta(days=1), "quarter")


def parse_range(text: str, today: date) -> DayRange:
    """The days a range spelling covers, counted from *today*."""
    try:
        return _parse_range(text, today)
    except (OverflowError, ValueError) as err:
        raise PickError(text) from err


def _parse_range(text: str, today: date) -> DayRange:
    if text == "today":
        return DayRange(today, today)
    if text == "yesterday":
        yesterday = today - timedelta(days=1)
        return DayRange(yesterday, yesterday)
    found = _custom(text) or _quarter(text)
    if found is not None:
        return found
    words = text.split("-")
    if (
        len(words) == 3
        and words[0] in ("last", "next")
        and words[1].isdigit()
        and words[2] in _UNITS
        and 0 < int(words[1]) <= _MAX_UNITS
    ):
        count = int(words[1])
        if words[0] == "next":
            return DayRange(today, _step_back(today, _UNITS[words[2]], -count))
        return DayRange(_step_back(today, _UNITS[words[2]], count), today)
    if len(words) == 2 and words[1] in _PERIODS:
        period = words[1]
        start = _period_start(today, period)
        # The period the word names: the one before this, this one, or the
        # one after it, each whole.
        steps = {"previous": 1, "this": 0, "next": -1}.get(words[0])
        if steps is not None:
            first = _step_back(start, period, steps)
            following = _step_back(first, period, -1)
            return DayRange(first, following - timedelta(days=1), period)
    if len(words) == 3 and words[1:] == ["to", "date"] and words[0] in _PERIODS:
        return DayRange(_period_start(today, words[0]), today, words[0])
    raise PickError(text)


def parse_compare(text: str, current: DayRange) -> DayRange | None:
    """The days a comparison spelling covers beside *current*, or ``None`` for
    no comparison.

    The previous period of a calendar period steps back by that period: the
    month before a whole month, and the same days of the month before for a
    month to date (Dec 1–6 against Nov 1–6), so the change compares like for
    like. Any other range is compared with as many days just before it.
    """
    try:
        return _parse_compare(text, current)
    except (OverflowError, ValueError) as err:
        raise PickError(text) from err


def _parse_compare(text: str, current: DayRange) -> DayRange | None:
    first, last, period = current.first, current.last, current.period
    if text == "none":
        return None
    if text == "previous-period":
        if period is None:
            length = timedelta(days=(last - first).days + 1)
            return DayRange(first - length, first - timedelta(days=1))
        before = first - timedelta(days=1)
        whole = _period_start(last + timedelta(days=1), period) == last + timedelta(
            days=1
        )
        return DayRange(
            _step_back(first, period),
            before if whole else min(_step_back(last, period), before),
        )
    if text == "previous-year":
        return DayRange(_months_back(first, 12), _months_back(last, 12))
    if text == "previous-year-weekday":
        # 52 weeks back, so each day is compared with the same weekday.
        return DayRange(first - timedelta(weeks=52), last - timedelta(weeks=52))
    found = _custom(text)
    if found is None:
        raise PickError(text)
    return found


def parse_filter(text: str) -> tuple[str, tuple[Any, ...]]:
    """``key:value,value``: a Filter's key and the values picked, each an id
    for a thing picked by id and a closed list's own value otherwise."""
    key, separator, listed = text.partition(":")
    values = tuple(value for value in listed.split(",") if value)
    if not separator or not key or not values or len(values) > MAX_FILTER_VALUES:
        raise PickError(text)
    if key not in _ID_KEYS:
        if any(len(value) > _MAX_FILTER_VALUE_LENGTH for value in values):
            raise PickError(text)
        return key, values
    if not all(value.isascii() and value.isdigit() for value in values):
        raise PickError(text)
    return key, tuple(int(value) for value in values)


@dataclass(frozen=True)
class Settled:
    """A dashboard's controls, settled from its starting values and what a
    request picked: what its statements are resolved with, and what to tell
    the reader they read."""

    controls: Controls = NO_CONTROLS
    #: The range as spelled, and the days it covers.
    range: str | None = None
    days: DayRange | None = None
    #: The comparison as spelled, and its days where there is one.
    compare: str | None = None
    compare_days: DayRange | None = None
    #: Whether the range may be compared: it ends today or before.
    comparable: bool = True
    filters: Mapping[str, tuple[Any, ...]] = field(default_factory=dict)


def settle(
    saved: Mapping[str, Mapping[str, str]],
    filter_keys: Collection[str],
    picks: ControlPicks,
    today: date,
) -> Settled:
    """What a dashboard's controls are set to.

    *saved* holds the starting values of its Date range (``range``,
    ``compare``) and its Date grouping (``grain``), by control type, and
    *filter_keys* the key of each of its Filters. A pick for a control the
    dashboard does not have is ignored; one that is no spelling a control takes
    is refused (:class:`PickError`).
    """
    filters = dict(parse_filter(text) for text in picks.filter)
    filters = {key: values for key, values in filters.items() if key in filter_keys}
    grain = None
    if DATE_GROUPING_CONTROL in saved:
        grain = (
            (picks.grain.value if picks.grain else None)
            or saved[DATE_GROUPING_CONTROL].get("grain")
            or DEFAULT_GRAIN
        )
    if DATE_RANGE_CONTROL not in saved:
        return Settled(
            controls=Controls(filters=tuple(filters.items()), grain=grain),
            filters=filters,
        )
    starting = saved[DATE_RANGE_CONTROL]
    spelled = picks.range or starting.get("range") or DEFAULT_RANGE
    days = parse_range(spelled, today)
    # A range reaching past today holds days nothing has happened in yet, so
    # beside any other it would set what is to come against what was.
    comparable = days.last <= today
    compare = (
        (picks.compare or starting.get("compare") or "none") if comparable else "none"
    )
    return Settled(
        controls=Controls(
            dates=days.bounds, filters=tuple(filters.items()), grain=grain
        ),
        range=spelled,
        days=days,
        compare=compare,
        compare_days=parse_compare(compare, days),
        comparable=comparable,
        filters=filters,
    )


def today_in(zone: str) -> date:
    """Today in *zone*, an IANA name; a stale one reads as UTC."""
    return datetime.now(resolve_zone(zone)).date()


def preview(picks: ControlPicks | None, zone: str) -> Controls:
    """What a statement previewed in the editor follows: the picks its
    dashboard shows, sent by the editor, with no starting values behind them.
    A word with nothing picked for it reads as it would with no control."""
    if picks is None:
        return NO_CONTROLS
    saved = {
        control: {}
        for control, picked in (
            (DATE_RANGE_CONTROL, picks.range),
            (DATE_GROUPING_CONTROL, picks.grain),
        )
        if picked
    }
    keys = {text.partition(":")[0] for text in picks.filter}
    return settle(saved, keys, picks, today_in(zone)).controls
