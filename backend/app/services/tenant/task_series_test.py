"""Fixed anchors and hourly limits preserve each series' recurrence behavior."""

import copy
import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlmodel import select

from app.core.messages import TaskMessages
from app.core.user_display import handle_of
from app.models.platform.guild import CommunityRole
from app.models.tenant.metadata import MetadataType
from app.models.tenant.task import Task, TaskStatusCategory
from app.schemas.tenant.task import TaskListRead
from app.services.tenant import (
    project_export,
    project_import,
    task_series,
    task_statuses,
)
from app.services.tenant.project_grants import get_project_hydrated
from app.services.tenant.task_queries import projected_occurrences
from app.services.tenant.task_series import advance_recurrence_if_needed, next_dates
from app.testing import (
    assign_tag,
    create_project,
    create_property_definition,
    create_property_value,
    create_tag,
    create_task,
    route_as,
)


async def open_tasks(client, a, project_id: int) -> list[dict]:
    """The project's tasks that still carry a repeat."""
    conditions = json.dumps([{"field": "project_id", "op": "eq", "value": project_id}])
    response = await client.get(
        a.g(f"/tasks?conditions={conditions}"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    return [row for row in response.json()["items"] if row["recurrence"]]


async def advance(client, a, project_id: int, task_id: int, operation: str) -> dict:
    """Skip the task, or complete it and read back the series' open task."""
    if operation == "skip":
        response = await client.post(a.g(f"/tasks/{task_id}/skip"), headers=a.headers)
        assert response.status_code == 200, response.text
        return response.json()
    response = await client.patch(
        a.g(f"/tasks/{task_id}"), headers=a.headers, json={"status_category": "done"}
    )
    assert response.status_code == 200, response.text
    (current,) = await open_tasks(client, a, project_id)
    return current


async def test_completing_or_skipping_keeps_a_fixed_series_phase(
    client, session, acting_user
):
    a = await acting_user(guild_role="member", initiative=True, project=True)
    due = datetime(2026, 10, 5, 9, tzinfo=UTC)
    extra_dates = [
        ("RRULE:FREQ=WEEKLY\nRDATE:20261007T090000Z", [7, 12, 19]),
        ("RRULE:FREQ=WEEKLY;COUNT=3\nRDATE:20261007T090000Z", [7, 12, 19]),
        (
            (
                "RRULE:FREQ=DAILY;INTERVAL=3\nRDATE:20261007T090000Z\n"
                "EXDATE:20261008T090000Z"
            ),
            [7, 11, 14],
        ),
    ]
    for operation in ("complete", "skip"):
        for rule, days in extra_dates:
            project = await create_project(session, a.initiative, a.user)
            task_id = (
                await create_task(session, project, due_date=due, recurrence=rule)
            ).id
            for day in days:
                current = await advance(client, a, project.id, task_id, operation)
                task_id = current["id"]
                assert datetime.fromisoformat(current["due_date"]) == datetime(
                    2026, 10, day, 9, tzinfo=UTC
                ), (operation, rule, day)
        # A zero-day span survives the next task.
        project = await create_project(session, a.initiative, a.user)
        first = await create_task(
            session,
            project,
            start_date=due,
            due_date=due,
            recurrence="RRULE:FREQ=DAILY",
        )
        current = await advance(client, a, project.id, first.id, operation)
        assert current["start_date"] == current["due_date"], operation
        assert datetime.fromisoformat(current["due_date"]) == datetime(
            2026, 10, 6, 9, tzinfo=UTC
        ), operation


async def test_the_next_task_carries_its_values(client, session, acting_user):
    """Its initiative's tags' and its project's properties' alike."""
    a = await acting_user(guild_role="member", initiative=True, project=True)
    project = await create_project(session, a.initiative, a.user)
    estimate = await create_tag(
        session,
        a.guild,
        initiative=a.initiative,
        name="Estimate",
        type=MetadataType.text,
    )
    area = await create_property_definition(
        session, a.initiative, project=project, name="Area"
    )
    first = await create_task(
        session,
        project,
        due_date=datetime(2026, 10, 5, 9, tzinfo=UTC),
        recurrence="RRULE:FREQ=DAILY",
    )
    await assign_tag(session, first, estimate, commit=True, value_text="3h")
    await create_property_value(session, first, area, value_text="Backend")
    expected = {("tag", estimate.id): "3h", ("property", area.id): "Backend"}

    async def values_on(task_id: int) -> dict[tuple[str, int], str]:
        response = await client.get(a.g(f"/tasks/{task_id}"), headers=a.headers)
        assert response.status_code == 200, response.text
        read = response.json()
        return {("tag", t["id"]): t["value"] for t in read["tags"]} | {
            ("property", p["property_id"]): p["value"] for p in read["properties"]
        }

    for operation in ("skip", "complete"):
        current = await advance(client, a, project.id, first.id, operation)
        assert await values_on(current["id"]) == expected, operation
    # The completed task keeps its own.
    assert await values_on(first.id) == expected


async def test_task_edits_reanchor_or_keep_the_series_phase(
    client, session, acting_user
):
    a = await acting_user(guild_role="member", initiative=True, project=True)
    due = datetime(2026, 10, 5, 9, tzinfo=UTC)
    edits = [
        # A resubmitted rule with a new date.
        (
            "RRULE:FREQ=WEEKLY",
            None,
            {
                "due_date": "2026-10-06T09:00:00Z",
                "recurrence": "FREQ=WEEKLY",
                "tz": "UTC",
            },
            datetime(2026, 10, 13, 9, tzinfo=UTC),
        ),
        # A date moved for this task only, then a new rule.
        (
            "RRULE:FREQ=DAILY",
            {"due_date": "2026-10-07T09:00:00Z", "scope": "this"},
            {"recurrence": "FREQ=WEEKLY", "tz": "UTC"},
            datetime(2026, 10, 12, 9, tzinfo=UTC),
        ),
    ]
    for operation in ("complete", "skip"):
        for rule, first_edit, payload, expected in edits:
            project = await create_project(session, a.initiative, a.user)
            first = await create_task(session, project, due_date=due, recurrence=rule)
            for body in (first_edit, payload):
                if body is None:
                    continue
                response = await client.patch(
                    a.g(f"/tasks/{first.id}"), headers=a.headers, json=body
                )
                assert response.status_code == 200, response.text
            current = await advance(client, a, project.id, first.id, operation)
            assert datetime.fromisoformat(current["due_date"]) == expected, (
                operation,
                rule,
            )

    # Resubmitting an unchanged repeat keeps the phase and the calendar's
    # projection.
    rule = "RRULE:FREQ=WEEKLY;COUNT=3\nRDATE:20261007T090000Z,20261101T090000Z"
    first = await create_task(session, a.project, due_date=due, recurrence=rule)
    response = await client.post(a.g(f"/tasks/{first.id}/skip"), headers=a.headers)
    assert response.status_code == 200, response.text
    response = await client.patch(
        a.g(f"/tasks/{first.id}"),
        headers=a.headers,
        json={"title": "Renamed", "recurrence": rule, "recurrence_strategy": "fixed"},
    )
    assert response.status_code == 200, response.text
    assert datetime.fromisoformat(response.json()["recurrence_anchor"]) == due
    (current,) = await open_tasks(client, a, a.project.id)
    _, projected = projected_occurrences(
        [TaskListRead.model_validate(current)],
        datetime(2026, 10, 8, tzinfo=UTC),
        datetime(2026, 11, 2, tzinfo=UTC),
    )
    assert [row.due_date for row in projected] == [
        datetime(2026, 10, 12, 9, tzinfo=UTC),
        datetime(2026, 10, 19, 9, tzinfo=UTC),
        datetime(2026, 11, 1, 9, tzinfo=UTC),
    ]
    response = await client.post(a.g(f"/tasks/{first.id}/skip"), headers=a.headers)
    assert response.status_code == 200, response.text
    assert datetime.fromisoformat(response.json()["due_date"]) == datetime(
        2026, 10, 12, 9, tzinfo=UTC
    )


async def test_a_consumed_count_is_kept_by_the_anchor_and_a_switch_to_rolling(
    client, session, acting_user
):
    a = await acting_user(guild_role="member", initiative=True, project=True)
    due = datetime(2026, 10, 5, 9, tzinfo=UTC)
    # A retained anchor does not restart a consumed count.
    task = await create_task(
        session,
        a.project,
        due_date=due,
        recurrence="RRULE:FREQ=DAILY;COUNT=3",
        recurrence_occurrence_count=2,
        recurrence_anchor=due,
        recurrence_anchor_count=2,
    )
    response = await client.post(a.g(f"/tasks/{task.id}/skip"), headers=a.headers)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == TaskMessages.NO_LATER_OCCURRENCE

    # Fixed to rolling keeps the remaining series end.
    project = await create_project(session, a.initiative, a.user)
    first = await create_task(
        session, project, due_date=due, recurrence="RRULE:FREQ=DAILY;COUNT=3"
    )
    response = await client.patch(
        a.g(f"/tasks/{first.id}"),
        headers=a.headers,
        json={"recurrence_strategy": "rolling"},
    )
    assert response.status_code == 200, response.text
    task_id = first.id
    for consumed in (1, 2, 3):
        response = await client.patch(
            a.g(f"/tasks/{task_id}"),
            headers=a.headers,
            json={"status_category": "done"},
        )
        assert response.status_code == 200, response.text
        active = await open_tasks(client, a, project.id)
        if consumed == 3:
            assert active == []
            break
        (current,) = active
        task_id = current["id"]
        assert current["recurrence_occurrence_count"] == consumed
        assert datetime.fromisoformat(current["recurrence_until"]) == (
            datetime.fromisoformat(current["due_date"]) + timedelta(days=2 - consumed)
        )


async def test_a_series_without_a_saved_anchor_keeps_its_original_phase(
    client, session, acting_user
):
    a = await acting_user(guild_role="member", initiative=True, project=True)
    baseline = datetime(2026, 10, 5, 9, tzinfo=UTC)
    expected = datetime(2026, 10, 7, 9, tzinfo=UTC)
    for has_carried_dates in (False, True):
        for operation in ("complete", "skip"):
            case = (has_carried_dates, operation)
            displayed = (
                datetime(2026, 10, 9, 9, tzinfo=UTC) if has_carried_dates else baseline
            )
            project = await create_project(session, a.initiative, a.user)
            task = await create_task(
                session,
                project,
                start_date=displayed,
                due_date=displayed,
                recurrence="RRULE:FREQ=WEEKLY;COUNT=4\nRDATE:20261007T090000Z",
                recurrence_occurrence_count=2,
                recurrence_carry={
                    "due_date": baseline.isoformat(),
                    "start_date": baseline.isoformat(),
                }
                if has_carried_dates
                else None,
            )
            connection = await session.connection()
            await connection.execute(
                text(
                    "UPDATE tasks SET recurrence_anchor = NULL, "
                    "recurrence_anchor_count = 0 WHERE id = :id"
                ),
                {"id": task.id},
            )
            await session.commit()
            await session.refresh(
                task, attribute_names=["recurrence_anchor", "recurrence_anchor_count"]
            )
            assert task not in session.dirty

            # Reading the next dates leaves the ORM task clean.
            before = (task.recurrence_anchor, task.recurrence_anchor_count)
            dates = await next_dates(session, task, now=baseline, user_timezone="UTC")
            assert dates == (expected, expected), case
            assert (task.recurrence_anchor, task.recurrence_anchor_count) == before
            assert task not in session.dirty
            assert not session.is_modified(task, include_collections=False)

            # Advancing keeps the original phase.
            task_id = task.id
            for day in (7, 12):
                current = await advance(client, a, project.id, task_id, operation)
                task_id = current["id"]
                assert datetime.fromisoformat(current["due_date"]) == datetime(
                    2026, 10, day, 9, tzinfo=UTC
                ), (case, day)
                assert current["start_date"] == current["due_date"], case
                assert datetime.fromisoformat(current["recurrence_anchor"]) == baseline
                assert current["recurrence_anchor_count"] == 2, case
            await session.refresh(task)
            if operation == "complete":
                task = await session.get(Task, task_id)
                assert task is not None
            assert (
                await next_dates(session, task, now=baseline, user_timezone="UTC")
                is None
            ), case


def instant(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


async def hourly(session, project):
    """A rolling task every four hours, at most three a day."""
    task = await create_task(
        session,
        project,
        title="Routine check",
        due_date=instant("2026-10-20T08:00"),
        recurrence="RRULE:FREQ=HOURLY;INTERVAL=4",
        recurrence_strategy="rolling",
        recurrence_limit=3,
    )
    await session.refresh(task, attribute_names=["task_status", "assignees"])
    return task


@pytest.fixture
async def hourly_task(session, acting_user):
    actor = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    return actor, await hourly(session, actor.project)


async def history(session, actor, task, *, due: str, completed: str, deleted=False):
    row = await create_task(
        session,
        actor.project,
        series_id=task.series_id or task.id,
        due_date=instant(due),
        status_category=TaskStatusCategory.done,
        completed_at=instant(completed),
    )
    if deleted:
        row.deleted_at = instant(completed) + timedelta(minutes=1)
        await session.commit()
    return row


INTERVAL_4 = "RRULE:FREQ=HOURLY;INTERVAL=4"
UNTIL_DAY = "RRULE:FREQ=HOURLY;INTERVAL=4;UNTIL=20261020"
# rule, due, daily limit, zone, now, next due (None: the series has no more)
HOURLY_CASES = [
    # Counted from the actual completion minute.
    (
        INTERVAL_4,
        "2026-10-20T08:00",
        3,
        "UTC",
        "2026-10-20T10:30:59",
        "2026-10-20T14:30",
    ),
    (INTERVAL_4, "2026-10-20T08:00", 3, "UTC", "2026-10-20T23:00", "2026-10-21T08:00"),
    (
        INTERVAL_4,
        "2026-10-20T08:00",
        None,
        "UTC",
        "2026-10-20T23:00",
        "2026-10-21T03:00",
    ),
    (INTERVAL_4, "2026-10-20T08:00", 3, "UTC", "2026-10-20T01:00", "2026-10-20T05:00"),
    # COUNT and UNTIL also bound the daily rollover.
    (
        "RRULE:FREQ=HOURLY;INTERVAL=4;COUNT=1",
        "2026-10-20T08:00",
        3,
        "UTC",
        "2026-10-20T10:00",
        None,
    ),
    (UNTIL_DAY, "2026-10-20T08:00", 3, "UTC", "2026-10-20T10:00", "2026-10-20T14:00"),
    (UNTIL_DAY, "2026-10-20T08:00", 1, "UTC", "2026-10-20T10:00", None),
    (
        "RRULE:FREQ=HOURLY;INTERVAL=4;UNTIL=20261020T150000Z",
        "2026-10-20T08:00",
        1,
        "UTC",
        "2026-10-20T10:00",
        None,
    ),
    # The daily reset obeys the rule's own filters.
    (
        "RRULE:FREQ=HOURLY;INTERVAL=4;BYDAY=MO",
        "2026-10-19T08:00",
        1,
        "UTC",
        "2026-10-19T18:00",
        "2026-10-26T08:00",
    ),
    (
        "RRULE:FREQ=HOURLY;INTERVAL=7;BYDAY=MO",
        "2026-10-19T08:00",
        1,
        "UTC",
        "2026-10-19T18:00",
        "2026-10-26T08:00",
    ),
    (
        "RRULE:FREQ=HOURLY;INTERVAL=23;BYDAY=MO",
        "2026-10-19T08:00",
        1,
        "UTC",
        "2026-10-19T18:00",
        "2026-10-26T08:00",
    ),
    (
        "RRULE:FREQ=HOURLY;INTERVAL=4\nEXDATE:20261021T080000Z",
        "2026-10-20T08:00",
        1,
        "UTC",
        "2026-10-20T18:00",
        "2026-10-21T12:00",
    ),
]
# DST and overnight never shorten the hourly gap: now, due, zone, interval,
# next due.
HOURLY_GAPS = [
    ("2026-03-29T00:30", "2026-03-29T00:30", "Europe/Amsterdam", 4, "2026-03-29T04:30"),
    ("2026-10-25T00:30", "2026-10-25T00:30", "Europe/Amsterdam", 4, "2026-10-25T04:30"),
    ("2026-10-20T23:00", "2026-10-20T08:00", "UTC", 12, "2026-10-21T11:00"),
]


async def test_hourly_next_dates_follow_the_rule_the_limit_and_the_history(
    hourly_task, session
):
    actor, task = hourly_task
    for rule, due, limit, zone, now, expected in HOURLY_CASES:
        task.recurrence, task.due_date, task.recurrence_limit = (
            rule,
            instant(due),
            limit,
        )
        dates = await task_series.next_dates(
            session, task, now=instant(now), user_timezone=zone
        )
        got = dates[1] if dates else None
        assert got == (instant(expected) if expected else None), (rule, now, got)
    for now, due, zone, interval, expected in HOURLY_GAPS:
        task.recurrence = f"RRULE:FREQ=HOURLY;INTERVAL={interval}"
        task.due_date = instant(due)
        task.recurrence_limit = 1 if interval == 12 else 3
        dates = await task_series.next_dates(
            session, task, now=instant(now), user_timezone=zone
        )
        assert dates is not None
        assert dates[1] == instant(expected), (now, zone)
        assert dates[1] - instant(now) >= timedelta(hours=interval)
    # The filtered daily anchor holds for every supported hourly interval.
    task.recurrence_limit = 1
    task.due_date = instant("2026-10-19T08:00")
    now = instant("2026-10-19T18:00")
    for interval in range(1, 367):
        task.recurrence = f"RRULE:FREQ=HOURLY;INTERVAL={interval};BYDAY=MO"
        earliest = now + timedelta(hours=interval)
        expected = instant("2026-10-26T08:00")
        while expected.date() < earliest.date():
            expected += timedelta(days=7)
        expected = max(expected, earliest)
        dates = await task_series.next_dates(
            session, task, now=now, user_timezone="UTC"
        )
        assert dates is not None
        assert dates[1] == expected, interval

    # The daily count and anchor come from this series' completion history,
    # trashed completions included.
    task = await hourly(session, actor.project)
    await history(
        session,
        actor,
        task,
        due="2026-10-20T08:00",
        completed="2026-10-20T10:00",
        deleted=True,
    )
    await history(
        session, actor, task, due="2026-10-20T14:00", completed="2026-10-20T15:00"
    )
    # An unrelated series does not consume this series' limit.
    await create_task(
        session,
        actor.project,
        status_category=TaskStatusCategory.done,
        completed_at=instant("2026-10-20T16:00"),
    )
    task.due_date = instant("2026-10-20T19:00")
    dates = await task_series.next_dates(
        session, task, now=instant("2026-10-20T20:00"), user_timezone="UTC"
    )
    assert dates is not None
    assert dates[1] == instant("2026-10-21T08:00")

    # The completion day, not the due day, selects the history.
    task = await hourly(session, actor.project)
    task.recurrence_limit = 2
    await history(
        session, actor, task, due="2026-10-19T08:00", completed="2026-10-20T10:00"
    )
    await history(
        session, actor, task, due="2026-10-20T09:00", completed="2026-10-19T22:00"
    )
    dates = await task_series.next_dates(
        session, task, now=instant("2026-10-20T15:00"), user_timezone="UTC"
    )
    assert dates is not None
    assert dates[1] == instant("2026-10-21T08:00")

    # The completer's timezone changes the day and the anchor.
    task = await hourly(session, actor.project)
    task.recurrence_limit = 2
    await history(
        session, actor, task, due="2026-10-20T08:00", completed="2026-10-20T23:00"
    )
    # 23:00 UTC yesterday is 01:00 today in Amsterdam, but yesterday in UTC.
    now = instant("2026-10-21T06:00")
    utc = await task_series.next_dates(session, task, now=now, user_timezone="UTC")
    amsterdam = await task_series.next_dates(
        session, task, now=now, user_timezone="Europe/Amsterdam"
    )
    assert utc is not None and amsterdam is not None
    assert utc[1] == instant("2026-10-21T10:00")
    assert amsterdam[1] == instant("2026-10-22T08:00")


async def test_skipping_and_completing_an_hourly_task(hourly_task, session):
    actor, task = hourly_task
    # A skip uses the future due date without counting a completion.
    task.due_date = instant("2026-10-23T08:00")
    assert await task_series.skip(
        session, task, now=instant("2026-10-20T10:00"), user_timezone="UTC"
    )
    assert task.due_date == instant("2026-10-23T12:00")
    assert task.completed_at is None
    assert task.recurrence_occurrence_count == 1
    assert (
        await session.exec(select(Task).where(Task.project_id == actor.project.id))
    ).all() == [task]

    # A completion copies the limit but never stores the daily state.
    project = await create_project(session, actor.initiative, actor.user)
    task = await hourly(session, project)
    statuses = await task_statuses.list_statuses(session, project.id)
    done = next(
        status for status in statuses if status.category == TaskStatusCategory.done
    )
    task.task_status = done
    task.task_status_id = done.id
    now = instant("2026-10-20T10:00")
    task.completed_at = now
    assert await advance_recurrence_if_needed(
        session,
        task,
        previous_status_category=TaskStatusCategory.todo,
        now=now,
        user_timezone="UTC",
    )
    assert not await advance_recurrence_if_needed(
        session,
        task,
        previous_status_category=TaskStatusCategory.done,
        now=now,
        user_timezone="UTC",
    )
    successor = (
        await session.exec(
            select(Task).where(Task.project_id == project.id, Task.id != task.id)
        )
    ).one()
    assert successor.recurrence_limit == 3
    assert successor.due_date == instant("2026-10-20T14:00")
    assert successor.completed_at is None
    assert task.recurrence is None and task.recurrence_limit is None


async def test_api_create_effective_patch_duplicate_and_disable(
    hourly_task, client, session
):
    actor, task = hourly_task
    payload = {
        "title": "Routine check",
        "project_id": actor.project.id,
        "due_date": "2026-10-20T08:00:00Z",
        "recurrence": "RRULE:FREQ=HOURLY;INTERVAL=4",
        "recurrence_strategy": "rolling",
        "recurrence_limit": 3,
    }
    for changes in (
        {"recurrence_strategy": "fixed"},
        {"recurrence_limit": 0},
        {"recurrence_limit": 25},
        {"recurrence_limit": True},
        {"recurrence": "RRULE:FREQ=DAILY"},
        {"due_date": None},
    ):
        response = await client.post(
            actor.g("/tasks"), headers=actor.headers, json={**payload, **changes}
        )
        assert response.status_code == 422, changes
    response = await client.post(actor.g("/tasks"), headers=actor.headers, json=payload)
    assert response.status_code == 201, response.text
    assert response.json()["recurrence_limit"] == 3
    for update in (
        {"recurrence_strategy": "fixed"},
        {"due_date": None},
        {"recurrence": "RRULE:FREQ=DAILY"},
    ):
        response = await client.patch(
            actor.g(f"/tasks/{task.id}"), headers=actor.headers, json=update
        )
        assert response.status_code == 422, response.text
    response = await client.post(
        actor.g(f"/tasks/{task.id}/duplicate"), headers=actor.headers
    )
    assert response.status_code == 201, response.text
    assert response.json()["recurrence_limit"] == 3
    duplicate = await session.get(Task, response.json()["id"])
    assert duplicate is not None and duplicate.series_id is None
    response = await client.patch(
        actor.g(f"/tasks/{task.id}"),
        headers=actor.headers,
        json={"recurrence_limit": None},
    )
    assert response.status_code == 200, response.text
    assert response.json()["recurrence_limit"] is None
    response = await client.patch(
        actor.g(f"/tasks/{task.id}"), headers=actor.headers, json={"recurrence": None}
    )
    assert response.status_code == 200, response.text
    assert response.json()["recurrence_limit"] is None


async def test_export_import_keeps_a_valid_hourly_series_and_refuses_others(
    hourly_task, session, client
):
    actor, task = hourly_task
    envelope = await project_export.build_project_export(
        session,
        await get_project_hydrated(session, actor.project.id),
        exported_by_handle=handle_of(actor.user),
    )
    exported = envelope.model_dump(mode="json")
    for changes in (
        {"recurrence_strategy": "fixed", "recurrence_limit": None},
        {"recurrence": "RRULE:FREQ=DAILY", "recurrence_limit": 2},
        {"due_date": None},
    ):
        payload = copy.deepcopy(exported)
        payload["tasks"][0].update(changes)
        response = await client.post(
            actor.g("/imports/envelope"),
            headers=actor.headers,
            json={"initiative_id": actor.initiative.id, "envelope": payload},
        )
        assert response.status_code == 400, (changes, response.text)
        assert response.json()["code"] == "IMPORT_INVALID_ENVELOPE"

    # A valid series keeps its rule, its limit and its real history.
    task.series_id = task.id
    await history(
        session, actor, task, due="2026-10-20T08:00", completed="2026-10-20T10:00"
    )
    task.due_date = instant("2026-10-20T14:00")
    await session.commit()
    envelope = await project_export.build_project_export(
        session,
        await get_project_hydrated(session, actor.project.id),
        exported_by_handle=handle_of(actor.user),
    )
    pending = next(item for item in envelope.tasks if item.recurrence is not None)
    assert pending.recurrence_limit == 3
    result = await project_import.import_project(
        session,
        envelope=envelope,
        target_initiative=actor.initiative,
        importer=actor.user,
    )
    imported = (
        await session.exec(
            select(Task).where(
                Task.project_id == result.entity_id, Task.recurrence.isnot(None)
            )
        )
    ).one()
    imported.recurrence_limit = 2
    dates = await task_series.next_dates(
        session, imported, now=instant("2026-10-20T15:00"), user_timezone="UTC"
    )
    assert dates is not None
    assert dates[1] == instant("2026-10-21T08:00")


async def test_rule_patches_reschedule_from_the_last_completion(
    hourly_task, session, client
):
    actor, task = hourly_task
    # A rule patch uses the last completion without counting a new one.
    await history(
        session, actor, task, due="2026-10-20T08:00", completed="2026-10-20T08:00"
    )
    task.due_date = instant("2026-10-20T12:00")
    task.start_date = task.due_date
    await session.commit()
    response = await client.patch(
        actor.g(f"/tasks/{task.id}"),
        headers=actor.headers,
        json={"recurrence": "RRULE:FREQ=HOURLY;INTERVAL=8"},
    )
    assert response.status_code == 200, response.text
    assert datetime.fromisoformat(response.json()["due_date"]) == instant(
        "2026-10-20T16:00"
    )
    assert response.json()["start_date"] == response.json()["due_date"]
    response = await client.patch(
        actor.g(f"/tasks/{task.id}"),
        headers=actor.headers,
        json={"due_date": "2026-10-20T12:00:00Z"},
    )
    assert response.status_code == 422, response.text
    response = await client.patch(
        actor.g(f"/tasks/{task.id}"),
        headers=actor.headers,
        json={"recurrence_limit": 1},
    )
    assert response.status_code == 200, response.text
    assert datetime.fromisoformat(response.json()["due_date"]) == instant(
        "2026-10-21T08:00"
    )

    # A pending day after a skip survives a rule edit.
    task = await hourly(session, actor.project)
    await history(
        session, actor, task, due="2026-10-20T08:00", completed="2026-10-20T08:00"
    )
    task.due_date = instant("2026-10-23T12:00")
    await session.commit()
    response = await client.patch(
        actor.g(f"/tasks/{task.id}"),
        headers=actor.headers,
        json={"recurrence": "RRULE:FREQ=HOURLY;INTERVAL=5"},
    )
    assert response.status_code == 200, response.text
    assert datetime.fromisoformat(response.json()["due_date"]) == instant(
        "2026-10-23T13:00"
    )

    # The last counted pending task can change its interval.
    task = await hourly(session, actor.project)
    await history(
        session, actor, task, due="2026-10-20T08:00", completed="2026-10-20T08:00"
    )
    task.recurrence_occurrence_count = 1
    task.recurrence = "RRULE:FREQ=HOURLY;INTERVAL=4;COUNT=2"
    task.due_date = instant("2026-10-20T12:00")
    await session.commit()
    response = await client.patch(
        actor.g(f"/tasks/{task.id}"),
        headers=actor.headers,
        json={"recurrence": "RRULE:FREQ=HOURLY;INTERVAL=5;COUNT=2"},
    )
    assert response.status_code == 200, response.text
    assert datetime.fromisoformat(response.json()["due_date"]) == instant(
        "2026-10-20T13:00"
    )
    await session.refresh(task)
    assert (
        await task_series.next_dates(
            session, task, now=instant("2026-10-20T13:00"), user_timezone="UTC"
        )
        is None
    )

    # A rule edit obeys its filters after the pending day is clamped.
    for rule in (
        "RRULE:FREQ=HOURLY;INTERVAL=5;BYDAY=MO",
        "RRULE:FREQ=HOURLY;INTERVAL=5\nEXDATE:20261025T130000Z",
    ):
        task = await hourly(session, actor.project)
        await history(
            session, actor, task, due="2026-10-19T08:00", completed="2026-10-19T08:00"
        )
        task.due_date = instant("2026-10-25T12:00")
        await session.commit()
        response = await client.patch(
            actor.g(f"/tasks/{task.id}"),
            headers=actor.headers,
            json={"recurrence": rule},
        )
        assert response.status_code == 200, response.text
        due = datetime.fromisoformat(response.json()["due_date"])
        assert due >= instant("2026-10-25T12:00"), rule
        if "BYDAY" in rule:
            assert due.weekday() == 0
        else:
            assert due == instant("2026-10-25T18:00")

    # A rule patch applies the picked zone before rescheduling.
    task = await hourly(session, actor.project)
    await history(
        session, actor, task, due="2026-10-18T18:00", completed="2026-10-18T21:00"
    )
    task.recurrence_shift = 0
    task.recurrence_limit = None
    task.recurrence = "RRULE:FREQ=HOURLY;INTERVAL=1"
    task.due_date = instant("2026-10-18T22:00")
    await session.commit()
    response = await client.patch(
        actor.g(f"/tasks/{task.id}"),
        headers=actor.headers,
        json={"recurrence": "RRULE:FREQ=HOURLY;BYDAY=MO", "tz": "Europe/Amsterdam"},
    )
    assert response.status_code == 200, response.text
    assert datetime.fromisoformat(response.json()["due_date"]) == instant(
        "2026-10-18T22:00"
    )
    assert response.json()["recurrence_shift"] == 120


async def test_history_stays_in_request_guild_under_rls(
    hourly_task, session, acting_user
):
    actor, task = hourly_task
    source_id = task.id
    user_id, guild_id = actor.user.id, actor.guild.id
    session.expunge_all()
    foreign = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    for hour in (8, 12, 16):
        await create_task(
            session,
            foreign.project,
            series_id=source_id,
            status_category=TaskStatusCategory.done,
            due_date=instant("2026-10-20T02:00"),
            completed_at=instant(f"2026-10-20T{hour:02d}:00"),
        )
    await route_as(session, user_id=user_id, guild_id=guild_id)
    dates = await task_series.next_dates(
        session, task, now=instant("2026-10-20T18:00"), user_timezone="UTC"
    )
    assert dates is not None
    assert dates[1] == instant("2026-10-20T22:00")
