"""Every repeat a task's title can say is one the server takes.

``frontend/src/lib/smartTitle.repeats.json`` lists the phrases and the RRULE the
title reader writes for each. The frontend's ``smartTitle.test.ts`` holds the
reader to that list; this holds every rule on it to what creating a task runs:
the task rule's validation, its strategy and due date together, and storing it
with the zone it was picked in.
"""

import json
import pathlib
from datetime import UTC, datetime

import pytest

from app.core import recurrence
from app.schemas.recurrence import validate_task_recurrence

pytestmark = pytest.mark.always

_FIXTURE = (
    pathlib.Path(__file__).resolve().parents[3]
    / "frontend"
    / "src"
    / "lib"
    / "smartTitle.repeats.json"
)
_CASES = [case for case in json.loads(_FIXTURE.read_text())["cases"] if case["rrule"]]

#: The end of Thursday 22 October 2026 in Los Angeles, already the 23rd in UTC:
#: the case where the days a rule was picked on and its UTC days differ.
_DUE = datetime(2026, 10, 23, 6, 59, tzinfo=UTC)
_ZONE = "America/Los_Angeles"


def test_every_title_repeat_is_a_task_rule():
    """Normalizing what normalizing wrote changes nothing, the rule passes the
    task validation and stores as written, with the shift the title reader
    shows it with (``shiftFor``). An hourly repeat is counted from completion,
    and refused as a fixed one."""
    assert len(_CASES) >= 20
    assert any("FREQ=HOURLY" in case["rrule"] for case in _CASES)
    offenders = []
    for case in _CASES:
        try:
            rule = recurrence.normalize(case["rrule"], kind="task")
            validate_task_recurrence(
                rule=rule, strategy=case["strategy"], limit=None, due=_DUE
            )
            stored, shift = recurrence.stored(rule, _DUE, _ZONE, kind="task")
        except ValueError as exc:
            offenders.append((case["text"], repr(exc)))
            continue
        hourly = recurrence.parse(rule).rule["FREQ"] == ["HOURLY"]
        if (
            recurrence.normalize(rule, kind="task") != rule
            or stored != rule
            or shift != (-7 * 60 if hourly else -1440)
        ):
            offenders.append((case["text"], rule, stored, shift))
        if "FREQ=HOURLY" in case["rrule"]:
            if case["strategy"] != "rolling":
                offenders.append((case["text"], case["strategy"]))
            try:
                validate_task_recurrence(
                    rule=case["rrule"], strategy="fixed", limit=None, due=_DUE
                )
            except ValueError:
                pass
            else:
                offenders.append((case["text"], "taken as fixed"))
    assert not offenders, offenders


def test_an_interval_from_completion_runs_from_the_day_it_was_done():
    """ "every! 2 weeks" is two weeks after each one is finished, whatever
    weekday that was: the rule carries no day of its own to fall back to."""
    (case,) = [case for case in _CASES if case["text"] == "Mow the lawn every! 2 weeks"]
    assert case["strategy"] == "rolling"
    finished = datetime(2026, 10, 26, 17, 0, tzinfo=UTC)  # a Monday
    assert recurrence.next_start(case["rrule"], finished, 0, count=False) == datetime(
        2026, 11, 9, 17, 0, tzinfo=UTC
    )
