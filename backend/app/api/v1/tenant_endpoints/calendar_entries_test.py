"""Integration tests for the calendar-entries aggregate endpoints.

``GET /c/{community_id}/calendar-entries`` and ``GET /me/calendar-entries`` return a
union of calendar events + task markers over a date window. They must be a union
*under the existing gates* — the same events/tasks the separate list endpoints
would return for the same actor, never more.
"""

import json
from datetime import UTC, datetime, timedelta

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import recurrence
from app.core.messages import CalendarEventMessages
from app.core.relationships import RelationshipType
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant.metadata import MetadataType
from app.testing import (
    assign_tag,
    create_calendar,
    create_calendar_event,
    create_guild_calendar,
    create_post,
    create_post_poll,
    create_project,
    create_task,
    get_auth_headers,
    switch_tools,
)
from app.testing.factories import (
    create_guild,
    create_guild_membership,
    create_initiative,
    create_relationship,
    create_tag,
    create_user,
)

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
WINDOW_START = (NOW - timedelta(days=30)).isoformat()
WINDOW_END = (NOW + timedelta(days=30)).isoformat()


async def _enable_events(session: AsyncSession, initiative, creator):
    """Enable the calendars tool and return a calendar to hang events off."""
    await switch_tools(session, initiative, {Tool.calendar: True})
    return await create_calendar(session, initiative, creator)


async def test_a_group_on_tags_narrows_the_events_too(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Either of two values, as a group. One that also asks about a field only
    a task has is the tasks' alone."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    calendar = await _enable_events(session, a.initiative, a.user)
    table = await create_tag(
        session, a.guild, initiative=a.initiative, name="Table", type=MetadataType.text
    )
    events = {}
    for value in ("3", "4", "5"):
        event = await create_calendar_event(session, calendar, a.user, start_at=NOW)
        await assign_tag(session, event, table, commit=True, value_text=value)
        events[value] = event.id

    def on_table(value: str) -> dict:
        return {
            "field": "tag_values",
            "op": "eq",
            "value": {"tag_id": table.id, "value": value},
        }

    urgent = {"field": "priority", "op": "eq", "value": "urgent"}
    for inner, seen in (
        ([on_table("3"), on_table("4")], {"3", "4"}),
        ([on_table("3"), urgent], {"3", "4", "5"}),
    ):
        listed = await client.get(
            a.g("/calendar-entries"),
            headers=a.headers,
            params={
                "initiative_id": a.initiative.id,
                "start_after": WINDOW_START,
                "start_before": WINDOW_END,
                "conditions": json.dumps([{"logic": "or", "conditions": inner}]),
            },
        )
        assert listed.status_code == 200, listed.text
        found = {event["id"] for event in listed.json()["events"]}
        assert found == {events[value] for value in seen}


async def test_guild_entries_union_events_and_task_markers_under_the_gates(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """One initiative's read is its events and task markers, and no other
    initiative's. The window bounds the task leg even with no matching date
    filter, is required, may not run backwards, and is bounded. The include
    flags skip legs; projects and polls are asked for by name. ``scope=community``
    asks by kind for every guild calendar's events and no task. A guild member
    who is not in an initiative sees neither its events nor its tasks, and a
    guild admin's spanning read follows what has been shared with them, both
    legs alike. A weekly event that began before the window is there once a
    week, and one that ended before it is not; a repeating task's next
    occurrences come with it, up to its end; and a window whose repeats hold
    more occurrences than a read expands is refused. An event names the other
    calendars it is part of, not what is part of it."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    calendar = await _enable_events(session, a.initiative, a.user)

    event = await create_calendar_event(
        session, calendar, a.user, title="Standup", start_at=NOW
    )
    task = await create_task(
        session, a.project, title="Ship it", due_date=NOW, assignees=[a.user]
    )
    # Another initiative's task, which the reader also sees, is not this one's.
    elsewhere = await create_initiative(session, a.guild, a.user, name="Elsewhere")
    await create_task(
        session,
        await create_project(session, elsewhere, a.user),
        due_date=NOW,
        assignees=[a.user],
    )
    window = {
        "initiative_id": a.initiative.id,
        "start_after": WINDOW_START,
        "start_before": WINDOW_END,
    }
    response = await client.get(
        a.g("/calendar-entries"), headers=a.headers, params=window
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert {e["id"] for e in body["events"]} == {event.id}
    assert {t["id"] for t in body["tasks"]} == {task.id}

    shared, inside = [
        await create_calendar(session, a.initiative, a.user, name=name)
        for name in ("Shared", "Inside")
    ]
    this, its = ("calendar_event", event.id), RelationshipType.part_of
    for source, target in (
        (this, ("calendar", shared.id)),
        (("calendar", inside.id), this),
    ):
        await create_relationship(
            session, a.guild, source=source, target=target, relationship_type=its
        )
    # The calendar it is part of lists it, as its own does.
    for named in ({}, {"calendar_ids": shared.id}, {"calendar_ids": calendar.id}):
        response = await client.get(
            a.g("/calendar-entries"), headers=a.headers, params={**window, **named}
        )
        [linked] = response.json()["events"]
        assert linked["part_of_calendar_ids"] == [shared.id]
    response = await client.get(
        a.g("/calendar-entries"),
        headers=a.headers,
        params={**window, "calendar_ids": inside.id},
    )
    assert response.json()["events"] == []

    # start_after/start_before bound the task leg even when the caller sends
    # no matching date filter in `conditions`.
    in_window = await create_task(
        session, a.project, title="In window", due_date=NOW, assignees=[a.user]
    )
    out_window = await create_task(
        session,
        a.project,
        title="Out of window",
        due_date=NOW + timedelta(days=400),
        assignees=[a.user],
    )
    response = await client.get(
        a.g("/calendar-entries"),
        headers=a.headers,
        params={**window, "include_events": "false"},
    )
    assert response.status_code == 200, response.text
    task_ids = {t["id"] for t in response.json()["tasks"]}
    assert in_window.id in task_ids
    assert out_window.id not in task_ids
    missing = await client.get(
        a.g("/calendar-entries"),
        headers=a.headers,
        params={"initiative_id": a.initiative.id, "start_after": WINDOW_START},
    )
    assert missing.status_code == 422
    for start, end in (
        (WINDOW_END, WINDOW_START),
        (WINDOW_START, (NOW + timedelta(days=400)).isoformat()),
    ):
        refused = await client.get(
            a.g("/calendar-entries"),
            headers=a.headers,
            params={"start_after": start, "start_before": end},
        )
        assert refused.status_code == 422
        assert refused.json()["code"] == CalendarEventMessages.WINDOW_INVALID

    flags = await create_initiative(session, a.guild, a.user, name="Flags")
    flags_calendar = await _enable_events(session, flags, a.user)
    flags_project = await create_project(session, flags, a.user)
    await create_calendar_event(session, flags_calendar, a.user, start_at=NOW)
    await create_task(session, flags_project, due_date=NOW, assignees=[a.user])
    flags_window = {**window, "initiative_id": flags.id}
    only_tasks = await client.get(
        a.g("/calendar-entries"),
        headers=a.headers,
        params={**flags_window, "include_events": "false"},
    )
    assert only_tasks.status_code == 200
    assert only_tasks.json()["events"] == []
    assert len(only_tasks.json()["tasks"]) == 1
    only_events = await client.get(
        a.g("/calendar-entries"),
        headers=a.headers,
        params={**flags_window, "include_tasks": "false"},
    )
    assert only_events.status_code == 200
    assert len(only_events.json()["events"]) == 1
    assert only_events.json()["tasks"] == []
    # Projects and polls are asked for by name.
    assert only_events.json()["projects"] == []
    assert only_events.json()["polls"] == []

    await switch_tools(session, flags, {Tool.post: True})
    ending = await create_project(session, flags, a.user, end_date=NOW.date())
    await create_project(
        session, flags, a.user, start_date=(NOW + timedelta(days=60)).date()
    )
    closing = await create_post(session, flags, a.user)
    await create_post_poll(session, closing, closes_at=NOW + timedelta(days=1))
    later = await create_post(session, flags, a.user)
    await create_post_poll(session, later, closes_at=NOW + timedelta(days=60))
    # A draft's poll is not coming up for anybody yet.
    draft = await create_post(
        session, flags, a.user, published_at=None, scheduled_for=NOW
    )
    await create_post_poll(session, draft, closes_at=NOW + timedelta(days=1))
    dated = await client.get(
        a.g("/calendar-entries"),
        headers=a.headers,
        params={**flags_window, "include_projects": "true", "include_polls": "true"},
    )
    assert dated.status_code == 200, dated.text
    assert [p["id"] for p in dated.json()["projects"]] == [ending.id]
    assert dated.json()["projects"][0]["end_date"] == NOW.date().isoformat()
    assert [p["id"] for p in dated.json()["polls"]] == [closing.id]
    assert dated.json()["polls"][0]["poll"]["closes_at"] is not None

    # Every task is in an initiative's project, so none is the community's;
    # asked by kind, the answer does not depend on the caller first
    # assembling a list of calendar ids.
    titles = []
    for index in range(3):
        guild_calendar = await create_guild_calendar(
            session, a.guild, a.user, name=f"Guild {index}"
        )
        title = f"Guild event {index}"
        titles.append(title)
        await create_calendar_event(
            session, guild_calendar, a.user, title=title, start_at=NOW
        )
    response = await client.get(
        a.g("/calendar-entries"),
        headers=a.headers,
        params={
            "scope": "community",
            "start_after": WINDOW_START,
            "start_before": WINDOW_END,
        },
    )
    assert response.status_code == 200, response.text
    assert sorted(e["title"] for e in response.json()["events"]) == sorted(titles)
    assert response.json()["tasks"] == []

    owner = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=True, project=True
    )
    owner_calendar = await _enable_events(session, owner.initiative, owner.user)
    hidden_event = await create_calendar_event(
        session, owner_calendar, owner.user, start_at=NOW
    )
    hidden_task = await create_task(
        session, owner.project, due_date=NOW, assignees=[owner.user]
    )
    # A guild member deliberately NOT in the initiative, and the guild admin
    # who isn't either.
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    for reader in (outsider, a):
        response = await client.get(
            reader.g("/calendar-entries"),
            headers=reader.headers,
            params={"start_after": WINDOW_START, "start_before": WINDOW_END},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert hidden_event.id not in {e["id"] for e in body["events"]}, reader
        assert hidden_task.id not in {t["id"] for t in body["tasks"]}, reader

    repeats = await create_initiative(session, a.guild, a.user, name="Repeats")
    repeats_calendar = await _enable_events(session, repeats, a.user)
    repeats_project = await create_project(session, repeats, a.user)
    weekly = await create_calendar_event(
        session,
        repeats_calendar,
        a.user,
        start_at=NOW - timedelta(days=60),
        end_at=NOW - timedelta(days=60, minutes=-30),
        recurrence="RRULE:FREQ=WEEKLY",
    )
    await create_calendar_event(
        session,
        repeats_calendar,
        a.user,
        start_at=NOW - timedelta(days=60),
        recurrence="RRULE:FREQ=WEEKLY;COUNT=3",
    )
    repeating = await create_task(
        session,
        repeats_project,
        due_date=NOW - timedelta(days=45),
        recurrence="RRULE:FREQ=WEEKLY;COUNT=5",
        assignees=[a.user],
    )
    repeats_window = {**window, "initiative_id": repeats.id}
    response = await client.get(
        a.g("/calendar-entries"), headers=a.headers, params=repeats_window
    )
    assert response.status_code == 200, response.text
    body = response.json()
    starts = [NOW + timedelta(days=days) for days in (-25, -18, -11, -4, 3, 10, 17, 24)]
    assert [
        (
            e["id"],
            datetime.fromisoformat(e["start_at"]),
            datetime.fromisoformat(e["end_at"]) - datetime.fromisoformat(e["start_at"]),
            datetime.fromisoformat(e["original_start"]),
        )
        for e in body["events"]
    ] == [(weekly.id, start, timedelta(minutes=30), start) for start in starts]
    assert body["tasks"] == []
    assert [
        (t["id"], datetime.fromisoformat(t["due_date"]))
        for t in body["task_occurrences"]
    ] == [
        (repeating.id, NOW - timedelta(days=24)),
        (repeating.id, NOW - timedelta(days=17)),
    ]

    # Exactly eight events or two tasks fit; one fewer must refuse the window.
    for leg, key, budget in (
        ({}, "events", 8),
        ({"include_events": False}, "task_occurrences", 2),
    ):
        monkeypatch.setattr(recurrence, "MAX_EXPANDED", budget)
        accepted = await client.get(
            a.g("/calendar-entries"),
            headers=a.headers,
            params={**repeats_window, **leg},
        )
        assert accepted.status_code == 200, accepted.text
        assert len(accepted.json()[key]) == budget

        monkeypatch.setattr(recurrence, "MAX_EXPANDED", budget - 1)
        refused = await client.get(
            a.g("/calendar-entries"),
            headers=a.headers,
            params={**repeats_window, **leg},
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["code"] == CalendarEventMessages.WINDOW_TOO_FULL


# ---------------------------------------------------------------------------
# Cross-guild /me endpoint
# ---------------------------------------------------------------------------


async def _guild_with_project(session, user, *, name):
    guild = await create_guild(session, creator=user, name=name)
    await create_guild_membership(
        session, user=user, guild=guild, role=CommunityRole.admin
    )
    initiative = await create_initiative(session, guild, user, name=f"{name} Init")
    calendar = await _enable_events(session, initiative, user)
    project = await create_project(session, initiative, user, name=f"{name} Project")
    return guild, initiative, project, calendar


async def test_me_entries_aggregate_across_guilds(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """Entries from every guild in the window, narrowed by ``guild_ids``; the
    guilds share one budget of repeating occurrences."""
    user = await create_user(session, email="cal-me@example.com")
    g1, _i1, p1, cal1 = await _guild_with_project(session, user, name="Alpha")
    g2, _i2, p2, cal2 = await _guild_with_project(session, user, name="Beta")

    weekly = "RRULE:FREQ=WEEKLY"
    event1 = await create_calendar_event(
        session, cal1, user, start_at=NOW, recurrence=weekly
    )
    event2 = await create_calendar_event(
        session, cal2, user, start_at=NOW, recurrence=weekly
    )
    task1 = await create_task(session, p1, due_date=NOW, assignees=[user])
    task2 = await create_task(session, p2, due_date=NOW, assignees=[user])
    # The window travels as start_after/start_before, not as a filter the
    # cross-guild task path would drop.
    out_window = await create_task(
        session, p1, due_date=NOW + timedelta(days=400), assignees=[user]
    )

    headers = get_auth_headers(user)
    response = await client.get(
        "/api/v1/me/calendar-entries",
        headers=headers,
        params={"start_after": WINDOW_START, "start_before": WINDOW_END},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # IDs are per-guild-schema sequences, so a row is only unique as
    # (guild_id, id) once merged across guilds.
    event_keys = {(e["community_id"], e["id"]) for e in body["events"]}
    task_keys = {(t["community_id"], t["id"]) for t in body["tasks"]}
    assert {(g1.id, event1.id), (g2.id, event2.id)} <= event_keys
    assert {(g1.id, task1.id), (g2.id, task2.id)} <= task_keys
    assert (g1.id, out_window.id) not in task_keys

    # The window is required, and bounded.
    missing = await client.get("/api/v1/me/calendar-entries", headers=headers)
    assert missing.status_code == 422
    too_wide = await client.get(
        "/api/v1/me/calendar-entries",
        headers=headers,
        params={
            "start_after": WINDOW_START,
            "start_before": (NOW + timedelta(days=400)).isoformat(),
        },
    )
    assert too_wide.status_code == 422
    assert too_wide.json()["code"] == CalendarEventMessages.WINDOW_INVALID

    # guild_ids narrows to a single guild.
    narrowed = await client.get(
        "/api/v1/me/calendar-entries",
        headers=headers,
        params={
            "start_after": WINDOW_START,
            "start_before": WINDOW_END,
            "community_ids": [g1.id],
        },
    )
    assert narrowed.status_code == 200, narrowed.text
    nbody = narrowed.json()
    narrowed_event_keys = {(e["community_id"], e["id"]) for e in nbody["events"]}
    assert (g1.id, event1.id) in narrowed_event_keys
    assert (g2.id, event2.id) not in narrowed_event_keys

    # Five per guild: ten fit exactly; nine or zero left for the second refuse.
    for budget in (10, 9, 5):
        monkeypatch.setattr(recurrence, "MAX_EXPANDED", budget)
        bounded = await client.get(
            "/api/v1/me/calendar-entries",
            headers=headers,
            params={"start_after": WINDOW_START, "start_before": WINDOW_END},
        )
        if budget == 10:
            assert bounded.status_code == 200, bounded.text
            assert len(bounded.json()["events"]) == 10
        else:
            assert bounded.status_code == 422, bounded.text
            assert bounded.json()["code"] == CalendarEventMessages.WINDOW_TOO_FULL
