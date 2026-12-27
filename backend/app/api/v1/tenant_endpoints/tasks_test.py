"""
Integration tests for task endpoints.

Tests the task API endpoints at /api/v1/tasks including:
- Listing tasks
- Creating tasks
- Updating tasks
- Deleting tasks
- Moving tasks
- Duplicating tasks
- Managing a task's checklist
- Task reordering
"""

import json
import math
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from httpx2 import AsyncClient
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import CommonMessages, TaskMessages
from app.core.relationships import RelationshipType
from app.core.search import SearchEntityType
from app.models.platform.guild import CommunityRole
from app.models.platform.notification import Notification, NotificationType
from app.models.tenant.batched_notice import BatchedNotice
from app.models.tenant.comment import Comment, said_on
from app.models.tenant.property import PropertyType
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.task import Task, TaskAssignee, TaskStatusCategory
from app.schemas.tenant.task import MAX_CHECKLIST_ITEMS, TaskReorderItem
from app.services.tenant import task_statuses as task_statuses_service
from app.services.tenant import task_types as task_types_service
from app.services.tenant.task_series import advance_recurrence_if_needed
from app.testing import create_resource_grant, drain_notices, guild_of
from app.testing.factories import (
    assign_tag,
    checklist_items,
    create_calendar,
    create_calendar_event,
    create_file,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_project,
    create_property_definition,
    create_relationship,
    create_tag,
    create_task,
    create_task_status,
    create_user,
)
from app.testing.schema_harness import route_session_to_guild

LOS_ANGELES = ZoneInfo("America/Los_Angeles")


def _in_project(project) -> dict:
    """The condition that narrows the task list to one project."""
    return {"field": "project_id", "op": "eq", "value": project.id}


async def test_the_task_list_filters_sorts_groups_and_excerpts(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The task list's assignee filters, groups, sorting, status filter,
    description excerpts, date window, refused conditions and archived
    projects."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )

    async def listed(*conditions: dict, path: str | None = None, **params) -> set[int]:
        response = await client.get(
            path or a.g("/tasks"),
            params={"conditions": json.dumps(list(conditions)), **params},
            headers=a.headers,
        )
        assert response.status_code == 200, response.text
        return {t["id"] for t in response.json()["items"]}

    # Assignees, while these are the only tasks in the community: "me" is the
    # reader, is_null is nobody, negate inverts it, and an OR group combines
    # them. /me/tasks answers an unassigned filter with nothing.
    other_user = await create_user(session, email="someone-else@example.com")
    await create_guild_membership(session, user=other_user, guild=a.guild)
    mine = await create_task(session, a.project, assignees=[a.user])
    unassigned = await create_task(session, a.project)
    theirs = await create_task(session, a.project, assignees=[other_user])

    nobody = {"field": "assignee_ids", "op": "is_null", "value": True}
    me = {"field": "assignee_ids", "op": "in_", "value": ["me"]}
    assert await listed(me) == {mine.id}
    assert await listed(nobody) == {unassigned.id}
    assert await listed({**nobody, "negate": True}) == {mine.id, theirs.id}
    assert await listed({"logic": "or", "conditions": [nobody, me]}) == {
        mine.id,
        unassigned.id,
    }
    assert await listed(nobody, path="/api/v1/me/tasks") == set()

    # Groups in the order the list shows them, a closed vocabulary's in full,
    # and each task under each of its tags (an untagged one under none).
    both = await create_task(session, a.project, title="Both")
    beta = await create_tag(session, a.guild, name="Beta")
    alpha = await create_tag(session, a.guild, name="alpha")
    for tag in (beta, alpha):
        await assign_tag(session, both, tag)
    await session.commit()

    async def groups(**params) -> dict:
        response = await client.get(
            a.g("/tasks/groups"), params=params, headers=a.headers
        )
        assert response.status_code == 200, response.text
        return response.json()

    by_tag = await groups(group_by="tag_ids")
    assert by_tag["groups"] == [
        {"key": str(alpha.id), "label": "alpha"},
        {"key": str(beta.id), "label": "Beta"},
        {"key": "", "label": None},
    ]
    assert by_tag["rows"] == {str(both.id): [str(alpha.id), str(beta.id)]}
    assert str(unassigned.id) not in by_tag["rows"]

    by_priority = await groups(group_by="priority")
    assert [g["key"] for g in by_priority["groups"]] == [
        "urgent",
        "high",
        "medium",
        "low",
    ]

    by_week = await groups(group_by="created_at", bucket="week")
    assert len(by_week["groups"]) == 1  # all made this week

    for refused in ({"group_by": "title"}, {"group_by": "created_at"}):
        response = await client.get(
            a.g("/tasks/groups"), params=refused, headers=a.headers
        )
        assert response.status_code == 400
        assert response.json()["code"] == "QUERY_INVALID_GROUPING"

    # A status sorts in board order and tags by the first tag's name ignoring
    # case, untagged last either way; a status filter keeps its tasks.
    sorted_project = await create_project(session, a.initiative, a.user)
    done = await create_task(
        session, sorted_project, title="Done", status_category=TaskStatusCategory.done
    )
    backlog = await create_task(
        session,
        sorted_project,
        title="Backlog",
        status_category=TaskStatusCategory.backlog,
    )
    untagged = await create_task(session, sorted_project, title="Untagged")
    # "Beta" sorts before "alpha" when case counts.
    for task, tag in ((done, beta), (backlog, alpha)):
        await assign_tag(session, task, tag)
    await session.commit()

    async def titles(*conditions: dict, sort: str | None = None) -> list[str]:
        response = await client.get(
            a.g("/tasks"),
            params={
                "conditions": json.dumps([_in_project(sorted_project), *conditions]),
                **({"sort": sort} if sort else {}),
            },
            headers=a.headers,
        )
        assert response.status_code == 200, response.text
        return [row["title"] for row in response.json()["items"]]

    for sort, want in (
        ("status_position", ["Backlog", "Untagged", "Done"]),
        ("tag_name", ["Backlog", "Done", "Untagged"]),
        ("-tag_name", ["Done", "Backlog", "Untagged"]),
    ):
        got = await titles(sort=sort)
        assert got == want, (sort, got)
    assert await titles(
        {"field": "task_status_id", "op": "in_", "value": [untagged.task_status_id]}
    ) == ["Untagged"]

    # A row carries a plain-text excerpt of its description and a flag, never
    # the whole text.
    long = await create_task(
        session,
        a.project,
        description="## [WIP] Plan\n\n"
        + "Draft the **budget**, then share it with everyone. " * 15,
    )
    short = await create_task(
        session,
        a.project,
        description=f"Ask @[Mel]({a.user.id}) about [the budget](https://example.com).",
    )
    linked = await create_task(
        session,
        a.project,
        description="Read [the brief](https://example.com/" + "a" * 700 + ")",
    )
    bare = await create_task(session, a.project)
    response = await client.get(
        a.g("/tasks"),
        params={"conditions": json.dumps([_in_project(a.project)])},
        headers=a.headers,
    )
    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()["items"]}
    assert {
        task.id: (
            rows[task.id]["description_excerpt"],
            rows[task.id]["has_description"],
        )
        for task in (long, short, linked, bare)
    } == {
        long.id: (
            (
                "[WIP] Plan Draft the budget, then share it with everyone. Draft the"
                " budget, then share it with everyone. Draft the budget, then share it"
                " with everyone. Draft…"
            ),
            True,
        ),
        short.id: (f"Ask @[]({a.user.id}) about the budget.", True),
        linked.id: ("Read…", True),
        bare.id: (None, False),
    }
    assert not any("description" in row for row in rows.values())

    # An OR group windows tasks by start_date OR due_date, as the calendar
    # sends it.
    async def _dated(title, start, due):
        task = await create_task(session, a.project, title=title)
        task.start_date = start
        task.due_date = due
        session.add(task)
        await session.commit()
        return task

    def _at(day):
        return datetime(2026, 6, day, 12, 0, tzinfo=UTC)

    # Window is June 2026; each task is named for why it should/shouldn't match.
    both_inside = await _dated("both inside", _at(10), _at(11))
    due_only = await _dated("due only", None, _at(12))
    start_only = await _dated("start only", _at(13), None)
    # Starts in May, due in June: the due marker is on screen.
    straddles = await _dated(
        "straddles", datetime(2026, 5, 20, 12, 0, tzinfo=UTC), _at(14)
    )
    outside = await _dated(
        "outside",
        datetime(2026, 8, 1, 12, 0, tzinfo=UTC),
        datetime(2026, 8, 2, 12, 0, tzinfo=UTC),
    )
    undated = await create_task(session, a.project, title="undated")
    window_start = "2026-06-01T00:00:00+00:00"
    window_end = "2026-06-30T23:59:59+00:00"
    window = {
        "logic": "or",
        "conditions": [
            {
                "logic": "and",
                "conditions": [
                    {"field": field, "op": "gte", "value": window_start},
                    {"field": field, "op": "lte", "value": window_end},
                ],
            }
            for field in ("start_date", "due_date")
        ],
    }
    # params= rather than an f-string URL: the "+" in a UTC offset is a space
    # once the query string is decoded.
    returned = await listed(window, page_size=0)
    assert returned == {both_inside.id, due_only.id, start_only.id, straddles.id}
    assert outside.id not in returned
    assert undated.id not in returned

    # Conditions nested too deeply, or naming a field tasks do not have, are
    # a 400.
    for conditions in (
        [
            {
                "conditions": [
                    {"conditions": [{"conditions": [{"field": "id", "value": 1}]}]}
                ]
            }
        ],
        [{"field": "nope", "op": "eq", "value": 1}],
    ):
        response = await client.get(
            a.g("/tasks"),
            params={"conditions": json.dumps(conditions)},
            headers=a.headers,
        )
        assert response.status_code == 400, conditions
        assert response.json()["code"] == "QUERY_INVALID_CONDITIONS"

    # An archived project still lists the tasks archived with it; a task
    # archived earlier on its own shows only with include_archived; a list
    # across every project leaves the archived project out.
    archived_project = await create_project(session, a.initiative, a.user)
    earlier = await create_task(session, archived_project, title="Archived earlier")
    await client.post(a.g(f"/archive/task/{earlier.id}"), headers=a.headers)
    with_project = await create_task(
        session, archived_project, title="Archived with project"
    )
    archived = await client.post(
        a.g(f"/archive/project/{archived_project.id}"), headers=a.headers
    )
    assert archived.status_code == 200
    assert await listed(_in_project(archived_project)) == {with_project.id}
    assert await listed(_in_project(archived_project), include_archived="true") == {
        with_project.id,
        earlier.id,
    }
    response = await client.get(
        a.g("/tasks"), params={"page_size": 0}, headers=a.headers
    )
    assert response.status_code == 200
    assert with_project.id not in {t["id"] for t in response.json()["items"]}


async def test_conditions_reach_linked_and_naming_items(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """``linked`` matches a task with a live link of its type, at either end
    or the one its direction names, to an item matching that item's own
    conditions, whatever project the task is in; ``named_in`` a task whose
    id is a number field's value on one, from another initiative too. The far
    item is read as the reader reads it, so one they cannot read matches
    nothing. A relative date is counted from now, on a timestamp and on a date
    field. A malformed one, or a join inside a join, is a 400."""
    owner = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    admin = await acting_user(guild_role=CommunityRole.admin, guild=owner.guild)
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
        project=True,
    )
    blocked = await create_task(session, reader.project, title="blocked")
    done = await create_task(
        session, reader.project, title="done", status_category=TaskStatusCategory.done
    )
    related = await create_task(session, reader.project, title="related")
    beside_hidden = await create_task(session, reader.project, title="beside")
    hidden = await create_task(session, owner.project, title="hidden")
    for source, kind, target in (
        (blocked, RelationshipType.depends_on, done),
        (related, RelationshipType.related_to, done),
        (beside_hidden, RelationshipType.related_to, hidden),
    ):
        await create_relationship(
            session,
            owner.guild,
            source=("task", source.id),
            target=("task", target.id),
            relationship_type=kind,
        )

    async def listed(actor, *conditions: dict) -> set[int]:
        response = await client.get(
            owner.g("/tasks"),
            params={
                "conditions": json.dumps([_in_project(reader.project), *conditions])
            },
            headers=actor.headers,
        )
        assert response.status_code == 200, response.text
        return {t["id"] for t in response.json()["items"]}

    def linked(
        link: str, *conditions: dict, negate: bool = False, **reads: str
    ) -> dict:
        other = {"kind": "task", "type": link, "conditions": list(conditions)}
        return {"linked": {**other, **reads}, "negate": negate}

    is_done = {"field": "status_category", "op": "in_", "value": ["done"]}
    assert await listed(reader, linked("depends_on", is_done)) == {blocked.id}
    titled_blocked = {"field": "title", "op": "eq", "value": "blocked"}
    assert await listed(reader, linked("depends_on", titled_blocked)) == {done.id}
    assert await listed(reader, linked("depends_on", is_done, negate=True)) == {
        done.id,
        related.id,
        beside_hidden.id,
    }
    assert await listed(reader, linked("related_to")) == {related.id, done.id}
    assert await listed(admin, linked("related_to")) == {
        related.id,
        done.id,
        beside_hidden.id,
    }

    assert await listed(reader, linked("depends_on", direction="outbound")) == {
        blocked.id
    }
    assert await listed(reader, linked("depends_on", direction="inbound")) == {done.id}

    # Every task that is part of a project, from the projects shared with the
    # reader.
    for task in (hidden, related):
        await create_relationship(
            session,
            owner.guild,
            source=("task", task.id),
            target=("project", owner.project.id),
            relationship_type=RelationshipType.part_of,
        )
    part_of_project = linked(
        "part_of",
        {"field": "id", "op": "eq", "value": owner.project.id},
        kind="project",
        direction="outbound",
    )
    for actor, expected in ((owner, {hidden.id}), (reader, set())):
        response = await client.get(
            owner.g("/tasks"),
            params={"conditions": json.dumps([part_of_project])},
            headers=actor.headers,
        )
        assert {t["id"] for t in response.json()["items"]} == expected

    # An engineering task in another initiative names the idea it builds.
    engineering = await create_initiative(session, owner.guild, admin.user)
    building = await create_project(session, engineering, admin.user)
    idea = await create_tag(
        session,
        owner.guild,
        initiative=engineering,
        name="Idea",
        type=PropertyType.number,
    )
    build_it = await create_task(session, building, title="build it")
    await assign_tag(session, build_it, idea, commit=True, value_number=related.id)

    def named_in(*conditions: dict, negate: bool = False) -> dict:
        other = {"kind": "task", "tag_id": idea.id}
        return {"named_in": {**other, "conditions": list(conditions)}, "negate": negate}

    in_engineering = {"field": "initiative_ids", "op": "in_", "value": [engineering.id]}
    assert await listed(admin, named_in(in_engineering)) == {related.id}
    assert await listed(admin, named_in(is_done)) == set()
    assert await listed(admin, named_in(negate=True)) == {
        blocked.id,
        done.id,
        beside_hidden.id,
    }
    assert await listed(reader, named_in()) == set()

    # Relative dates: a due date, and a date field.
    now = datetime.now(UTC)
    late = await create_task(
        session, reader.project, title="late", due_date=now - timedelta(days=40)
    )
    await create_task(
        session, reader.project, title="soon", due_date=now + timedelta(days=5)
    )
    started = await create_tag(
        session,
        owner.guild,
        initiative=owner.initiative,
        name="Started",
        type=PropertyType.date,
    )
    await assign_tag(
        session,
        late,
        started,
        commit=True,
        value_date=(now - timedelta(days=40)).date(),
    )
    assert await listed(
        reader, {"field": "due_date", "op": "lt", "value": {"relative": -30}}
    ) == {late.id}
    started_before = {"tag_id": started.id, "value": {"relative": -30}}
    assert await listed(
        reader, {"field": "tag_values", "op": "lt", "value": started_before}
    ) == {late.id}

    for conditions in (
        [{"field": "due_date", "op": "lt", "value": {"relative": 1.5}}],
        [{"field": "title", "op": "eq", "value": {"relative": 1}}],
        [linked("depends_on", {"field": "nope", "op": "eq", "value": 1})],
        [linked("depends_on", {"conditions": [named_in()]})],
        [{"named_in": {"kind": "nothing", "tag_id": idea.id}}],
        [{"named_in": {"kind": "task", "tag_id": idea.id, "property_id": 1}}],
    ):
        response = await client.get(
            owner.g("/tasks"),
            params={"conditions": json.dumps(conditions)},
            headers=reader.headers,
        )
        assert (response.status_code, response.json()["code"]) == (
            400,
            "QUERY_INVALID_CONDITIONS",
        ), conditions


async def test_a_task_reaches_only_who_its_project_reaches(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Who lists, reads and changes a project's tasks: a member it is not
    shared with, a guild admin outside the initiative, another community's
    context, and a guild member outside the initiative."""
    owner = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    # Same initiative; create_project seeds only the owner's grant.
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    admin = await acting_user(guild_role=CommunityRole.admin, guild=owner.guild)
    outsider = await acting_user(guild_role=CommunityRole.member, guild=owner.guild)
    task = await create_task(session, owner.project, title="Hidden Task 1")
    second = await create_task(session, owner.project, title="Hidden Task 2")

    async def listed(actor, *conditions: dict) -> set[int]:
        response = await client.get(
            owner.g("/tasks"),
            params={"conditions": json.dumps(list(conditions))},
            headers=actor.headers,
        )
        assert response.status_code == 200, response.text
        return {t["id"] for t in response.json()["items"]}

    # A member the project is not shared with sees none of it, filtered by
    # the project or not.
    assert await listed(member, _in_project(owner.project)) == set()
    assert task.id not in await listed(member)

    # A guild admin who never joined lists the project's tasks when naming the
    # project, and not through a negated or empty project filter.
    assert {task.id, second.id} <= await listed(admin, _in_project(owner.project))
    negated = {**_in_project(owner.project), "negate": True}
    negated["value"] = owner.project.id + 1000
    assert task.id not in await listed(admin, negated)
    nothing = {"field": "project_id", "op": "in_", "value": [], "negate": True}
    assert task.id not in await listed(admin, nothing)

    # Another community of the owner's answers 404 for this one's task.
    guild2 = await create_guild(session, name="Guild 2")
    await create_guild_membership(
        session, user=owner.user, guild=guild2, role=CommunityRole.admin
    )
    response = await client.get(
        f"/api/v1/c/{guild2.id}/tasks/{task.id}", headers=owner.headers
    )
    assert response.status_code == 404

    # A blocker in an initiative the reader is not in is not counted.
    elsewhere = await create_initiative(session, owner.guild, owner.user)
    hidden_project = await create_project(session, elsewhere, owner.user)
    hidden = await create_task(session, hidden_project)
    await create_relationship(
        session,
        owner.guild,
        source=(SearchEntityType.task, task.id),
        target=(SearchEntityType.task, hidden.id),
        relationship_type=RelationshipType.depends_on,
        created_by=owner.user.id,
    )
    await create_resource_grant(session, owner.project, all_initiative_members=True)
    response = await client.get(owner.g(f"/tasks/{task.id}"), headers=member.headers)
    assert response.status_code == 200
    assert response.json()["blocked_by_open_count"] == 0

    # A guild member outside the initiative gets 404 for every verb.
    created = await client.post(
        outsider.g("/tasks"),
        headers=outsider.headers,
        json={"title": "Forbidden Task", "project_id": owner.project.id},
    )
    assert created.status_code == 404
    for method, payload in (("PATCH", {"title": "Renamed"}), ("DELETE", None)):
        response = await client.request(
            method,
            outsider.g(f"/tasks/{task.id}"),
            headers=outsider.headers,
            json=payload,
        )
        assert response.status_code == 404, method

    missing = await client.get(owner.g("/tasks/99999"), headers=owner.headers)
    assert missing.status_code == 404
    deleted = await client.delete(owner.g(f"/tasks/{second.id}"), headers=owner.headers)
    assert deleted.status_code == 204


async def test_a_task_is_written_with_its_tags_checklist_and_description(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Creating and changing a task: its creator summary, repeat, checklist,
    tags, property values, required fields and description."""
    a = await acting_user(
        guild_role=CommunityRole.member,
        initiative=True,
        project=True,
        username="ada-c",
    )
    await create_guild_membership(
        session, user=a.user, guild=a.guild, display_name="Ada C."
    )

    # The read embeds a creator summary: the handle, and the guild name.
    authored = await client.post(
        a.g("/tasks"),
        headers=a.headers,
        json={"title": "Authored Task", "project_id": a.project.id},
    )
    assert authored.status_code == 201
    response = await client.get(
        a.g(f"/tasks/{authored.json()['id']}"), headers=a.headers
    )
    assert response.status_code == 200
    body = response.json()
    assert body["created_by"] == a.user.id
    assert body["creator"] is not None
    assert body["creator"]["id"] == a.user.id
    assert body["creator"]["username"] == "ada-c"
    assert body["creator"]["display_name"] == "Ada C."

    # A repeat is stored as picked, with the shift from the zone it was picked
    # in; one a task can't have is a 422.
    payload = {
        "title": "New Task",
        "description": "Task description",
        "project_id": a.project.id,
        "priority": "high",
        # Mondays at midnight in Berlin are Sundays in UTC.
        "due_date": "2026-10-04T22:00:00Z",
        "recurrence": "FREQ=WEEKLY;BYDAY=MO",
        "tz": "Europe/Berlin",
    }
    response = await client.post(a.g("/tasks"), headers=a.headers, json=payload)
    assert response.status_code == 201
    data = response.json()
    assert data["title"] == "New Task"
    assert data["description"] == "Task description"
    assert data["priority"] == "high"
    assert (data["recurrence"], data["recurrence_shift"]) == (
        "RRULE:FREQ=WEEKLY;BYDAY=MO",
        1440,
    )
    hourly = await client.post(
        a.g("/tasks"), headers=a.headers, json={**payload, "recurrence": "FREQ=HOURLY"}
    )
    assert hourly.status_code == 422

    # Created with a checklist up to the cap; the list carries its progress.
    response = await client.post(
        a.g("/tasks"),
        headers=a.headers,
        json={
            "title": "Ship the redesign",
            "project_id": a.project.id,
            "checklist": [
                {"id": "aaa111", "text": "Draft the copy", "done": True},
                {"text": "Get it reviewed"},
            ],
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert [item["text"] for item in data["checklist"]] == [
        "Draft the copy",
        "Get it reviewed",
    ]
    # An item that arrived without an id is given one, so it is addressable.
    assert data["checklist"][0]["id"] == "aaa111"
    assert data["checklist"][1]["id"]
    assert data["checklist_progress"] == {"completed": 1, "total": 2}
    listing = await client.get(
        a.g("/tasks"),
        params={"conditions": json.dumps([_in_project(a.project)])},
        headers=a.headers,
    )
    listed = next(item for item in listing.json()["items"] if item["id"] == data["id"])
    assert listed["checklist_progress"] == {"completed": 1, "total": 2}
    too_long = await client.post(
        a.g("/tasks"),
        headers=a.headers,
        json={
            "title": "Too much",
            "project_id": a.project.id,
            "checklist": [
                {"text": f"Step {index}"} for index in range(MAX_CHECKLIST_ITEMS + 1)
            ],
        },
    )
    assert too_long.status_code == 400
    assert too_long.json()["code"] == "CHECKLIST_TOO_LONG"

    # tags on create attaches them; an unknown tag refuses the whole
    # create and leaves no task.
    tag1 = await create_tag(session, a.guild, name="urgent")
    tag2 = await create_tag(session, a.guild, name="backend")
    response = await client.post(
        a.g("/tasks"),
        headers=a.headers,
        json={
            "title": "Tagged Task",
            "project_id": a.project.id,
            "tags": [{"tag_id": tag1.id}, {"tag_id": tag2.id}],
        },
    )
    assert response.status_code == 201
    assert {t["id"] for t in response.json()["tags"]} == {tag1.id, tag2.id}
    response = await client.post(
        a.g("/tasks"),
        headers=a.headers,
        json={
            "title": "Should Not Exist",
            "project_id": a.project.id,
            "tags": [{"tag_id": 999999}],
        },
    )
    assert response.status_code in (400, 404)
    count = (
        await session.exec(
            select(func.count())
            .select_from(Task)
            .where(Task.title == "Should Not Exist")
        )
    ).one()
    assert count == 0

    # PATCH replaces tags; omitting the key keeps tags and property values;
    # a required field can't be nulled; an empty list clears the tags.
    task = await create_task(session, a.project)
    tag = await create_tag(session, a.guild, name="review")
    defn = await create_property_definition(
        session, a.initiative, name="Estimate", project=a.project
    )
    response = await client.patch(
        a.g(f"/tasks/{task.id}"), headers=a.headers, json={"tags": [{"tag_id": tag.id}]}
    )
    assert response.status_code == 200
    assert {t["id"] for t in response.json()["tags"]} == {tag.id}
    response = await client.put(
        a.g(f"/properties/task/{task.id}"),
        headers=a.headers,
        json={"values": [{"property_id": defn.id, "value": "later"}]},
    )
    assert response.status_code == 200, response.text
    response = await client.patch(
        a.g(f"/tasks/{task.id}"), headers=a.headers, json={"title": "Renamed"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Renamed"
    assert {t["id"] for t in body["tags"]} == {tag.id}
    assert {p["property_id"]: p["value"] for p in body["properties"]} == {
        defn.id: "later"
    }
    for field in ("title", "priority"):
        response = await client.patch(
            a.g(f"/tasks/{task.id}"), headers=a.headers, json={field: None}
        )
        assert response.status_code == 422, field
        assert "FIELD_CANNOT_BE_NULL" in response.text, field
    response = await client.patch(
        a.g(f"/tasks/{task.id}"), headers=a.headers, json={"tags": []}
    )
    assert response.status_code == 200
    assert response.json()["tags"] == []

    # A description written over a base that is no longer stored is a 409.
    described = await create_task(session, a.project, description="First")

    def write(base: str | None):
        return client.patch(
            a.g(f"/tasks/{described.id}"),
            headers=a.headers,
            json={"description": "Mine", "description_base": base},
        )

    stale = await write("Older")
    assert stale.status_code == 409
    assert stale.json()["code"] == CommonMessages.DESCRIPTION_CHANGED
    saved = await write("First")
    assert saved.status_code == 200
    assert saved.json()["description"] == "Mine"

    # A checklist PATCH replaces the whole list, taking new items at their
    # word; a PATCH without it leaves it unchanged.
    listed_task = await create_task(session, a.project)
    first = await client.patch(
        a.g(f"/tasks/{listed_task.id}"),
        headers=a.headers,
        json={
            "checklist": [
                {"id": "one", "text": "First"},
                {"id": "two", "text": "Second"},
            ]
        },
    )
    assert first.status_code == 200
    # Reordered, one renamed, one dropped, one added already done.
    second = await client.patch(
        a.g(f"/tasks/{listed_task.id}"),
        headers=a.headers,
        json={
            "checklist": [
                {"id": "two", "text": "Second, renamed"},
                {"id": "three", "text": "Third", "done": True},
            ]
        },
    )
    assert second.status_code == 200
    expected = [("two", "Second, renamed", False), ("three", "Third", True)]
    assert [(i["id"], i["text"], i["done"]) for i in second.json()["checklist"]] == (
        expected
    )
    renamed = await client.patch(
        a.g(f"/tasks/{listed_task.id}"), headers=a.headers, json={"title": "Renamed"}
    )
    assert renamed.status_code == 200
    assert [(i["id"], i["text"], i["done"]) for i in renamed.json()["checklist"]] == (
        expected
    )

    # A whole-list write keeps a tick made on an existing item in between.
    ticked = await create_task(session, a.project)
    await client.patch(
        a.g(f"/tasks/{ticked.id}"),
        headers=a.headers,
        json={
            "checklist": [
                {"id": "one", "text": "First"},
                {"id": "two", "text": "Second"},
            ]
        },
    )
    await client.patch(
        a.g(f"/tasks/{ticked.id}/checklist/two"), headers=a.headers, json={"done": True}
    )
    # A rename sent from a view taken before that tick, still saying done=False.
    response = await client.patch(
        a.g(f"/tasks/{ticked.id}"),
        headers=a.headers,
        json={
            "checklist": [
                {"id": "one", "text": "First, renamed", "done": False},
                {"id": "two", "text": "Second", "done": False},
            ]
        },
    )
    assert response.status_code == 200
    assert [(i["id"], i["text"], i["done"]) for i in response.json()["checklist"]] == [
        ("one", "First, renamed", False),
        ("two", "Second", True),
    ]

    # The cap stops a list growing, not shrinking.
    oversized = checklist_items(
        *[f"Step {index}" for index in range(MAX_CHECKLIST_ITEMS + 20)]
    )
    # Straight onto the row: a list this long is what a migration or an import
    # leaves behind, and neither goes through the API.
    long_task = await create_task(session, a.project, checklist=oversized)
    shorter = await client.patch(
        a.g(f"/tasks/{long_task.id}"),
        headers=a.headers,
        json={"checklist": oversized[1:]},
    )
    assert shorter.status_code == 200
    assert len(shorter.json()["checklist"]) == MAX_CHECKLIST_ITEMS + 19
    longer = await client.patch(
        a.g(f"/tasks/{long_task.id}"),
        headers=a.headers,
        json={"checklist": [*oversized, {"id": "extra", "text": "One more"}]},
    )
    assert longer.status_code == 400
    assert longer.json()["code"] == "CHECKLIST_TOO_LONG"

    # A tick names one item and leaves the rest; an unknown id is a 404.
    toggled = await create_task(
        session,
        a.project,
        checklist=[
            {"id": "one", "text": "First", "done": False},
            {"id": "two", "text": "Second", "done": False},
            {"id": "three", "text": "Third", "done": False},
        ],
    )

    async def tick(item: str, done: bool) -> list[tuple[str, bool]]:
        response = await client.patch(
            a.g(f"/tasks/{toggled.id}/checklist/{item}"),
            headers=a.headers,
            json={"done": done},
        )
        assert response.status_code == 200, response.text
        return [(i["id"], i["done"]) for i in response.json()["items"]]

    assert await tick("two", True) == [("one", False), ("two", True), ("three", False)]
    assert await tick("one", True) == [("one", True), ("two", True), ("three", False)]
    assert await tick("two", False) == [("one", True), ("two", False), ("three", False)]
    response = await client.patch(
        a.g(f"/tasks/{toggled.id}/checklist/nosuchitem"),
        headers=a.headers,
        json={"done": True},
    )
    assert response.status_code == 404
    assert response.json()["code"] == "CHECKLIST_ITEM_NOT_FOUND"


async def test_assignees_are_people_the_project_reaches(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Assigning, unassigning, adding and removing assignees, and which
    assignees a moved task keeps."""
    user = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    other = await acting_user(
        guild_role=CommunityRole.member,
        guild=user.guild,
        initiative=user.initiative,
        initiative_role="member",
    )
    # The assignment notice names the task, so the assignee has to reach it.
    await create_resource_grant(
        session,
        user.project,
        all_initiative_members=True,
        level=ResourceAccessLevel.write,
    )

    async def pending_notices() -> list:
        await route_session_to_guild(session, user.guild.id)
        return list(
            (
                await session.exec(
                    select(BatchedNotice).where(
                        BatchedNotice.user_id == other.user.id,
                        BatchedNotice.processed_at.is_(None),
                    )
                )
            ).all()
        )

    # An assignment undone before the digest goes out withdraws its notice.
    announced = await create_task(session, user.project)
    assign = await client.patch(
        user.g(f"/tasks/{announced.id}"),
        headers=user.headers,
        json={"assignee_ids": [other.user.id]},
    )
    assert assign.status_code == 200
    assert len(await pending_notices()) == 1
    unassign = await client.patch(
        user.g(f"/tasks/{announced.id}"),
        headers=user.headers,
        json={"assignee_ids": []},
    )
    assert unassign.status_code == 200
    assert await pending_notices() == []

    # Someone the project is not shared with can't be assigned until it is.
    unshared = await create_project(session, user.initiative, user.user)
    task = await create_task(session, unshared)
    payload = {"assignee_ids": [other.user.id]}
    refused = await client.patch(
        user.g(f"/tasks/{task.id}"), headers=user.headers, json=payload
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "PERSON_CANNOT_READ"
    await create_resource_grant(session, unshared, user=other.user)
    response = await client.patch(
        user.g(f"/tasks/{task.id}"), headers=user.headers, json=payload
    )
    assert response.status_code == 200
    assert other.user.id in {a["id"] for a in response.json()["assignees"]}

    # Adding and removing work against whoever is on the task; a whole list
    # is not combined with either.
    shared = await create_task(session, user.project)
    url = user.g(f"/tasks/{shared.id}")

    async def assignees(payload: dict) -> set[int]:
        response = await client.patch(url, headers=user.headers, json=payload)
        assert response.status_code == 200, response.text
        return {a["id"] for a in response.json()["assignees"]}

    assert await assignees({"add_assignee_ids": [other.user.id]}) == {other.user.id}
    # Added beside the one already on it, rather than in their place.
    assert await assignees({"add_assignee_ids": [user.user.id]}) == {
        user.user.id,
        other.user.id,
    }
    # Adding someone already on it changes nothing.
    assert await assignees({"add_assignee_ids": [user.user.id]}) == {
        user.user.id,
        other.user.id,
    }
    assert await assignees({"remove_assignee_ids": [user.user.id]}) == {other.user.id}
    # Someone both added and removed is removed.
    assert await assignees(
        {
            "add_assignee_ids": [other.user.id, user.user.id],
            "remove_assignee_ids": [user.user.id],
        }
    ) == {other.user.id}
    combined = await client.patch(
        url,
        headers=user.headers,
        json={"assignee_ids": [], "add_assignee_ids": [user.user.id]},
    )
    assert combined.status_code == 422

    # A moved task keeps the assignees who can open the destination.
    destination = await create_project(
        session, user.initiative, user.user, name="Project 2"
    )
    moving = await create_task(session, user.project, assignees=[user.user, other.user])
    await task_statuses_service.ensure_default_statuses(
        session, destination.id, locale="en"
    )
    target_status = await task_statuses_service.get_default_status(
        session, destination.id
    )
    await session.commit()
    response = await client.post(
        user.g(f"/tasks/{moving.id}/move"),
        headers=user.headers,
        json={
            "target_project_id": destination.id,
            "target_status_id": target_status.id,
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["project_id"] == destination.id
    assert [assignee["id"] for assignee in data["assignees"]] == [user.user.id]


async def test_a_task_moves_to_a_category_and_only_where_its_content_may_go(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A status category moves a task to the project's column of it, and a
    task already in that category stays put; a task in an initiative that
    keeps its content in moves only inside it."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    task = await create_task(session, a.project)

    async def move(category: str) -> dict:
        response = await client.patch(
            a.g(f"/tasks/{task.id}"),
            headers=a.headers,
            json={"status_category": category},
        )
        assert response.status_code == 200, response.text
        return response.json()["task_status"]

    done = await move("done")
    assert done["category"] == "done"
    assert (await move("done"))["id"] == done["id"]
    assert (await move("in_progress"))["category"] == "in_progress"

    a.initiative.keep_content_in = True
    session.add(a.initiative)
    nearby = await create_project(session, a.initiative, a.user)
    elsewhere = await create_project(
        session, await create_initiative(session, a.guild, a.user), a.user
    )
    await session.commit()
    refused = await client.post(
        a.g(f"/tasks/{task.id}/move"),
        headers=a.headers,
        json={"target_project_id": elsewhere.id},
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == "INITIATIVE_CONTENT_KEPT_IN"
    moved = await client.post(
        a.g(f"/tasks/{task.id}/move"),
        headers=a.headers,
        json={"target_project_id": nearby.id},
    )
    assert moved.status_code == 200, moved.text


async def _project_types(session: AsyncSession, project) -> dict:
    await route_session_to_guild(session, guild_of(project))
    types = await task_types_service.ensure_default_types(
        session, project.id, locale="en"
    )
    await session.commit()
    return {task_type.name: task_type for task_type in types}


async def test_a_tasks_type_is_its_projects_and_starts_it(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Duplicating a task, and a task's type: its project's default, kept on a
    change and on a move, and the starting values it fills in."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    here = await _project_types(session, a.project)

    # A copy goes at the end of its project, linked as the original is, of its
    # type, with its checklist lines undone under fresh ids, naming only
    # assignees who can open the project, and leaving other tasks' assignees.
    task = await create_task(
        session,
        a.project,
        title="Original Task",
        assignees=[a.user, outsider.user],
        task_type_id=here["Milestone"].id,
        checklist=[{"id": "one", "text": "First", "done": True}],
    )
    other = await create_task(session, a.project, assignees=[outsider.user])
    blocker = await create_task(session, a.project, title="Blocker")
    await create_relationship(
        session,
        a.guild,
        source=(SearchEntityType.task, task.id),
        target=(SearchEntityType.task, blocker.id),
        relationship_type=RelationshipType.depends_on,
    )
    response = await client.post(
        a.g(f"/tasks/{task.id}/duplicate"), headers=a.headers, json={}
    )
    assert response.status_code == 201
    data = response.json()
    assert data["title"] == "Original Task (Copy)"
    assert data["project_id"] == task.project_id
    assert data["position"] > blocker.position
    assert data["blocked_by_open_count"] == 1
    assert data["task_type_id"] == here["Milestone"].id
    assert [(i["text"], i["done"]) for i in data["checklist"]] == [("First", False)]
    assert data["checklist"][0]["id"] != "one"
    assert [assignee["id"] for assignee in data["assignees"]] == [a.user.id]
    still = await session.exec(
        select(TaskAssignee.user_id).where(TaskAssignee.task_id == other.id)
    )
    assert still.all() == [outsider.user.id]

    # A new task is the project's default type unless it names one of the
    # project's own.
    elsewhere = await create_project(session, a.initiative, a.user, name="Elsewhere")
    there = await _project_types(session, elsewhere)

    async def make(**body: Any):
        return await client.post(
            a.g("/tasks"),
            json={"title": "Water the plants", "project_id": a.project.id, **body},
            headers=a.headers,
        )

    plain = await make()
    bug = await make(task_type_id=here["Bug"].id)
    lost = await make(task_type_id=there["Bug"].id)
    assert plain.status_code == 201, plain.text
    assert plain.json()["task_type_id"] == here["Task"].id
    assert bug.status_code == 201, bug.text
    assert bug.json()["task_type_id"] == here["Bug"].id
    assert lost.status_code == 400
    assert lost.json()["code"] == "TASK_TYPE_NOT_FOUND_FOR_PROJECT"

    # Changing the type keeps the due date and checklist.
    packed = await create_task(
        session,
        a.project,
        due_date=datetime(2026, 11, 2, tzinfo=UTC),
        checklist=[{"id": "a", "text": "Pack", "done": False}],
    )
    await session.commit()
    response = await client.patch(
        a.g(f"/tasks/{packed.id}"),
        json={"task_type_id": here["Idea"].id},
        headers=a.headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["task_type_id"] == here["Idea"].id
    assert body["due_date"].startswith("2026-11-02")
    assert [item["text"] for item in body["checklist"]] == ["Pack"]

    # A moved task takes the type of the same name, or the default.
    a_bug = await create_task(session, a.project, task_type_id=here["Bug"].id)
    renamed = await create_task(session, a.project, task_type_id=here["Idea"].id)
    here["Idea"].name = "Einfall"
    session.add(here["Idea"])
    await session.commit()
    for moving, expected in ((a_bug, there["Bug"]), (renamed, there["Task"])):
        response = await client.post(
            a.g(f"/tasks/{moving.id}/move"),
            json={"target_project_id": elsewhere.id},
            headers=a.headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["task_type_id"] == expected.id

    # A type fills the fields a new task left empty, keeps what was given or
    # sent empty, and starts a repeat only once there is a date.
    chore = (
        await client.post(
            a.g(f"/projects/{a.project.id}/task-types"),
            json={
                "name": "Chore",
                "starting_values": {
                    "description": "**Where**\n\n",
                    "checklist": ["Gloves"],
                    "priority": "low",
                    "recurrence": "RRULE:FREQ=WEEKLY",
                    "recurrence_strategy": "rolling",
                },
            },
            headers=a.headers,
        )
    ).json()

    async def make_chore(**body: Any) -> dict[str, Any]:
        response = await client.post(
            a.g("/tasks"),
            headers=a.headers,
            json={"project_id": a.project.id, "task_type_id": chore["id"], **body},
        )
        assert response.status_code == 201, response.text
        return response.json()

    blank = await make_chore(title="Gutters", due_date="2026-11-02T09:00:00Z")
    assert blank["description"].startswith("**Where**")
    assert [item["text"] for item in blank["checklist"]] == ["Gloves"]
    assert blank["priority"] == "low"
    assert blank["recurrence"].endswith("FREQ=WEEKLY")
    assert blank["recurrence_strategy"] == "rolling"
    response = await client.patch(
        a.g(f"/projects/{a.project.id}/task-types/{chore['id']}"),
        json={
            "starting_values": {
                **chore["starting_values"],
                "recurrence": "RRULE:FREQ=HOURLY",
                "recurrence_limit": 2,
            }
        },
        headers=a.headers,
    )
    assert response.status_code == 200, response.text
    hourly = await make_chore(title="Plants", due_date="2026-11-02T09:00:00Z")
    assert hourly["recurrence"].endswith("FREQ=HOURLY")
    assert hourly["recurrence_limit"] == 2
    given = await make_chore(
        title="Lawn",
        description="Front only",
        checklist=[{"text": "Mower"}],
        priority="urgent",
    )
    assert given["description"] == "Front only"
    assert [item["text"] for item in given["checklist"]] == ["Mower"]
    assert given["priority"] == "urgent"
    assert given["recurrence"] is None
    cleared = await make_chore(
        title="Hedge",
        description=None,
        checklist=[],
        recurrence=None,
        due_date="2026-11-02T09:00:00Z",
    )
    assert cleared["description"] in (None, "")
    assert cleared["checklist"] == []
    assert cleared["recurrence"] is None
    as_given = await client.post(
        a.g("/tasks"),
        headers=a.headers,
        json={"project_id": a.project.id, "title": "Plain"},
    )
    assert as_given.json()["description"] in (None, "")
    assert as_given.json()["checklist"] == []


# ---------------------------------------------------------------------------
# What is still holding a task up
# ---------------------------------------------------------------------------


async def test_a_list_row_carries_its_relations(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A list row carries its dependencies and part-of links to other tasks,
    either way, where the reader can open the other task, and a link between
    two listed tasks is on both rows. Its parent, parts, tags and blockers are
    read from the same links."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    first, second, part = [await create_task(session, a.project) for _ in range(3)]
    other_project = await create_project(session, a.initiative, a.user, name="Other")
    elsewhere = await create_task(session, other_project, title="Elsewhere")
    # Shared with the initiative, where the reader is; the closed initiative's
    # project is not, whatever its sharing says.
    for project in (a.project, other_project):
        await create_resource_grant(session, project, all_initiative_members=True)
    closed = await create_initiative(session, a.guild, a.user, name="Closed")
    unseen = await create_task(
        session, await create_project(session, closed, a.user, name="Unseen")
    )
    doc = await create_file(session, a.initiative, a.user)
    tag = await create_tag(session, a.guild)
    await assign_tag(session, first, tag, commit=True)
    for source, kind, target in (
        (first, RelationshipType.depends_on, ("task", second.id)),
        (part, RelationshipType.part_of, ("task", first.id)),
        (first, RelationshipType.depends_on, ("task", elsewhere.id)),
        (second, RelationshipType.depends_on, ("task", unseen.id)),
        (second, RelationshipType.attached, ("file", doc.id)),
    ):
        await create_relationship(
            session,
            a.guild,
            source=("task", source.id),
            target=target,
            relationship_type=kind,
        )
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )

    response = await client.get(
        b.g("/tasks"),
        headers=b.headers,
        params={"conditions": json.dumps([_in_project(a.project)])},
    )
    assert response.status_code == 200, response.text
    rows = {row["id"]: row for row in response.json()["items"]}

    def held(task) -> set[tuple[int, str, int]]:
        return {
            (each["source_id"], each["relationship_type"], each["target_id"])
            for each in rows[task.id]["relations"]
        }

    waits = (first.id, "depends_on", second.id)
    whole = (part.id, "part_of", first.id)
    outside = (first.id, "depends_on", elsewhere.id)
    assert held(first) == {waits, whole, outside}
    assert (held(second), held(part)) == ({waits}, {whole})
    assert rows[part.id]["parent"] == {"id": first.id, "title": first.title}
    assert rows[first.id]["subtask_progress"] == {"completed": 0, "total": 1}
    assert [each["id"] for each in rows[first.id]["tags"]] == [tag.id]
    assert [rows[task.id]["blocked_by_open_count"] for task in (first, second)] == [
        2,
        0,
    ]

    # Named by id, as a Gantt asks for its far ends, a task is read as it is on
    # its own: in an archived project too, and never where it can't be opened.
    other_project.archived_at = datetime.now(UTC)
    session.add(other_project)
    await session.commit()
    named = {"field": "id", "op": "in_", "value": [elsewhere.id, unseen.id]}
    response = await client.get(
        b.g("/tasks"), headers=b.headers, params={"conditions": json.dumps([named])}
    )
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["items"]] == [elsewhere.id]


async def test_blocked_by_open_count_counts_only_what_is_unfinished(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """An open task, a coming event and a project with open work count; a done
    task, a file and a task waiting on this one do not; a project stops
    counting once its work is done."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project, assignees=[a.user])
    still_going = await create_task(session, a.project)
    finished = await create_task(
        session, a.project, status_category=TaskStatusCategory.done
    )
    waiting_on_us = await create_task(session, a.project)
    calendar = await create_calendar(session, a.initiative, a.user)
    soon = datetime.now(UTC) + timedelta(days=2)
    coming = await create_calendar_event(
        session, calendar, a.user, start_at=soon, end_at=soon + timedelta(hours=1)
    )
    doc = await create_file(session, a.initiative, a.user)
    waits_on_project = await create_task(session, a.project)
    blocking_project = await create_project(session, a.initiative, a.user)
    todo = await create_task(
        session, blocking_project, status_category=TaskStatusCategory.todo
    )

    for source, target in (
        (task.id, (SearchEntityType.task, still_going.id)),
        (task.id, (SearchEntityType.task, finished.id)),
        (task.id, (SearchEntityType.calendar_event, coming.id)),
        (task.id, (SearchEntityType.file, doc.id)),
        (waiting_on_us.id, (SearchEntityType.task, task.id)),
        (waits_on_project.id, (SearchEntityType.project, blocking_project.id)),
    ):
        await create_relationship(
            session,
            a.guild,
            source=(SearchEntityType.task, source),
            target=target,
            relationship_type=RelationshipType.depends_on,
            created_by=a.user.id,
        )

    async def open_count(of: Task) -> int:
        response = await client.get(a.g(f"/tasks/{of.id}"), headers=a.headers)
        assert response.status_code == 200
        return response.json()["blocked_by_open_count"]

    # The open task and the coming event.
    assert await open_count(task) == 2
    assert await open_count(waits_on_project) == 1
    # A list counts them as a task's own read does, and nothing for a task
    # that waits on nothing; so does My Tasks.
    listed = await client.get(a.g("/tasks"), headers=a.headers)
    assert listed.status_code == 200, listed.text
    counts = {t["id"]: t["blocked_by_open_count"] for t in listed.json()["items"]}
    assert (counts[task.id], counts[waits_on_project.id], counts[still_going.id]) == (
        2,
        1,
        0,
    )
    mine = await client.get("/api/v1/me/tasks", headers=a.headers)
    assert mine.status_code == 200, mine.text
    assert [t["blocked_by_open_count"] for t in mine.json()["items"]] == [2]

    await route_session_to_guild(session, a.guild.id)
    done = await create_task_status(
        session, blocking_project, category=TaskStatusCategory.done
    )
    todo.task_status_id = done.id  # ty: ignore[invalid-assignment] — persisted row, id is set
    todo.completed_at = datetime.now(UTC)
    session.add(todo)
    await session.commit()
    assert await open_count(waits_on_project) == 0

    # A link that names its ends counts by the end it waits for: a task that
    # has started holds up only what waits for it to finish.
    started = await create_task(
        session, a.project, status_category=TaskStatusCategory.in_progress
    )
    waits = await create_task(session, a.project)
    for target, starts, finishes in (
        ((SearchEntityType.task, started.id), 0, 1),
        ((SearchEntityType.task, still_going.id), 1, 1),
        ((SearchEntityType.calendar_event, coming.id), 2, 2),
    ):
        for kind, count in (
            (RelationshipType.starts_after_finish, finishes),
            (RelationshipType.finishes_after_finish, finishes),
            (RelationshipType.starts_after_start, starts),
            (RelationshipType.finishes_after_start, starts),
        ):
            await create_relationship(
                session,
                a.guild,
                source=(SearchEntityType.task, waits.id),
                target=target,
                relationship_type=kind,
                created_by=a.user.id,
            )
            assert await open_count(waits) == count, (target, kind)


# ---------------------------------------------------------------------------
# Column limits and order
# ---------------------------------------------------------------------------


async def test_a_board_keeps_its_column_limits_and_order(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A column at its limit takes no task moved or added into it, while a
    task in it still changes and moves within it, and the limit reads to those
    who can open the project. A reorder takes finite positions, returns only
    the moved tasks, and renumbers the project when positions collide without
    touching the renumbered tasks' updated_at."""
    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValidationError):
            TaskReorderItem(id=1, task_status_id=1, position=bad)
    assert TaskReorderItem(id=1, task_status_id=1, position=1.5).position == 1.5
    assert TaskReorderItem(id=1, task_status_id=1, position=-0.5).position == -0.5

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    held = await create_task(
        session, a.project, status_category=TaskStatusCategory.in_progress
    )
    waiting = await create_task(session, a.project)
    await session.commit()
    full = held.task_status_id
    limited = await client.put(
        a.g("/layouts"),
        params={"tool": "project", "tool_id": a.project.id},
        json={
            "kind": "board",
            "definition": {"limits": [{"status_id": full, "limit": 1}]},
        },
        headers=a.headers,
    )
    assert limited.status_code == 200, limited.text

    moved = await client.patch(
        a.g(f"/tasks/{waiting.id}"), headers=a.headers, json={"task_status_id": full}
    )
    added = await client.post(
        a.g("/tasks"),
        headers=a.headers,
        json={"title": "One more", "project_id": a.project.id, "task_status_id": full},
    )
    changed = await client.patch(
        a.g(f"/tasks/{held.id}"), headers=a.headers, json={"title": "Still here"}
    )
    within = await client.post(
        a.g("/tasks/reorder"),
        headers=a.headers,
        json={
            "project_id": a.project.id,
            "items": [{"id": held.id, "task_status_id": full, "position": 5}],
        },
    )
    outsider = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    fills = [
        await client.get(
            a.g("/tasks/column-limits"),
            params={"project_id": a.project.id},
            headers=reader.headers,
        )
        for reader in (a, outsider)
    ]
    for refused in (moved, added):
        assert refused.status_code == 409, refused.text
        assert refused.json()["code"] == TaskMessages.STATUS_AT_LIMIT
    assert changed.status_code == 200, changed.text
    assert within.status_code == 200, within.text
    assert [fill.json() for fill in fills] == [
        {
            "items": [
                {"project_id": a.project.id, "status_id": full, "limit": 1, "count": 1}
            ]
        },
        {"items": []},
    ]

    async def three_tasks(*positions: float):
        project = await create_project(session, a.initiative, a.user)
        tasks = [
            await create_task(session, project, title=f"Task {index}")
            for index in (1, 2, 3)
        ]
        for task, position in zip(tasks, positions, strict=True):
            task.position = position
        session.add_all(tasks)
        await session.commit()
        return project, tasks

    # Anchor task1/task2 at 1 and 2 so task3 can drop between them.
    project, (task1, _task2, task3) = await three_tasks(1.0, 2.0, 3.0)
    response = await client.post(
        a.g("/tasks/reorder"),
        headers=a.headers,
        json={
            "project_id": project.id,
            "items": [
                {
                    "id": task3.id,
                    "task_status_id": task3.task_status_id,
                    "position": 1.5,
                },
                {
                    "id": task1.id,
                    "task_status_id": task1.task_status_id,
                    "position": 2.5,
                },
            ],
        },
    )
    assert response.status_code == 200
    assert [(t["id"], t["position"]) for t in response.json()["items"]] == [
        (task3.id, 1.5),
        (task1.id, 2.5),
    ]

    # task1/task2 sit one representable step apart, so a midpoint between them
    # rounds onto a neighbor.
    project, (_task1, task2, task3) = await three_tasks(1.0, 1.0000000001, 5.0)
    task2_updated_before = task2.updated_at
    response = await client.post(
        a.g("/tasks/reorder"),
        headers=a.headers,
        json={
            "project_id": project.id,
            # task3's position collides with task2's.
            "items": [
                {
                    "id": task3.id,
                    "task_status_id": task3.task_status_id,
                    "position": 1.0000000001,
                },
            ],
        },
    )
    assert response.status_code == 200
    data = {t["id"]: t for t in response.json()["items"]}
    assert data[task2.id]["position"] == 2.0
    assert data[task3.id]["position"] == 3.0
    assert datetime.fromisoformat(data[task2.id]["updated_at"]) == task2_updated_before
    assert datetime.fromisoformat(data[task3.id]["updated_at"]) > task2_updated_before


# ---------------------------------------------------------------------------
# Approvals
# ---------------------------------------------------------------------------


async def test_a_task_waits_on_everyone_it_asks_to_approve_it(
    client: AsyncClient, session: AsyncSession, acting_user, reading_as
):
    """A task asks people who can open its project to approve it, and tells
    each. It is not done, nor moved, until each has approved, nor moved where
    one of them can't open it, and one who has left holds it too. Only the approver answers, with a comment posted on the
    task, until it is done; whoever asked, or whoever may share the project,
    takes one off. The table holds the same."""
    owner = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )

    async def member():
        return await acting_user(
            guild_role=CommunityRole.member,
            guild=owner.guild,
            initiative=owner.initiative,
            initiative_role="member",
        )

    editor, approver, outsider = await member(), await member(), await member()
    await create_resource_grant(
        session, owner.project, user=editor.user, level=ResourceAccessLevel.write
    )
    await create_resource_grant(session, owner.project, user=approver.user)
    elsewhere = await create_project(session, owner.initiative, owner.user)
    statuses = await task_statuses_service.ensure_default_statuses(
        session, owner.project.id, locale="en"
    )
    await session.commit()
    done = next(s for s in statuses if s.category == TaskStatusCategory.done)

    def asking(**body) -> dict:
        return {"title": "Launch", "project_id": owner.project.id, **body}

    unreadable = await client.post(
        owner.g("/tasks"),
        headers=owner.headers,
        json=asking(approver_ids=[outsider.user.id]),
    )
    assert unreadable.status_code == 422, unreadable.text
    done_already = await client.post(
        owner.g("/tasks"),
        headers=owner.headers,
        json=asking(approver_ids=[approver.user.id], task_status_id=done.id),
    )
    assert done_already.status_code == 409, done_already.text
    created = await client.post(
        owner.g("/tasks"),
        headers=owner.headers,
        json=asking(approver_ids=[approver.user.id]),
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]
    [asked] = created.json()["approvals"]
    assert asked["approver"]["id"] == approver.user.id
    assert (asked["answer"], asked["created_by"]) == (None, owner.user.id)
    await drain_notices()
    told = await session.exec(
        select(Notification.user_id).where(
            Notification.type == NotificationType.task_approval_requested
        )
    )
    assert told.all() == [approver.user.id]
    name = asked["approver"]["display_name"] or asked["approver"]["username"]

    async def patch(who, **body):
        return await client.patch(
            owner.g(f"/tasks/{task_id}"), headers=who.headers, json=body
        )

    async def answer(who, given: str, comment: str | None = None):
        return await client.put(
            owner.g(f"/tasks/{task_id}/approval"),
            headers=who.headers,
            json={"answer": given, "comment": comment},
        )

    def refused_for(response, names: str) -> None:
        assert response.status_code == 409, response.text
        body = response.json()
        assert body["code"] == TaskMessages.AWAITING_APPROVAL
        assert body["params"]["names"] == names

    # An editor asks and takes off their own ask, but not another's.
    added = await patch(editor, add_approver_ids=[editor.user.id])
    assert added.status_code == 200, added.text
    mine = next(
        a["id"] for a in added.json()["approvals"] if a["created_by"] == editor.user.id
    )
    assert (await patch(editor, remove_approval_ids=[mine])).status_code == 200
    assert (await patch(editor, remove_approval_ids=[asked["id"]])).status_code == 403
    refused_for(await patch(owner, status_category="done"), name)
    moving = await client.post(
        owner.g(f"/tasks/{task_id}/move"),
        headers=owner.headers,
        json={"target_project_id": elsewhere.id},
    )
    refused_for(moving, name)

    assert (await answer(editor, "approved")).status_code == 403
    changes = await answer(approver, "changes_requested", "Fix the copy")
    assert changes.status_code == 200, changes.text
    assert changes.json()["approvals"][0]["answer"] == "changes_requested"
    said = await session.exec(select(Comment.content).where(said_on("task", task_id)))
    assert said.all() == ["Fix the copy"]
    refused_for(await patch(owner, status_category="done"), name)

    # The table: nobody else answers, empties an approver, takes off what they
    # did not ask, or asks with an answer already given.
    params = {"id": asked["id"], "task": task_id, "member": editor.user.id}
    as_editor = await reading_as(editor.user.id, owner.guild.id)
    for change in ("answer = 'approved'", "user_id = NULL"):
        with pytest.raises(DBAPIError, match="only its approver answers an approval"):
            await as_editor.exec(
                text(f"UPDATE task_approvals SET {change} WHERE id = :id"),
                params=params,
            )
        await as_editor.rollback()
    taken = await as_editor.exec(
        text("DELETE FROM task_approvals WHERE id = :id"), params=params
    )
    assert taken.rowcount == 0
    with pytest.raises(DBAPIError, match="row-level security"):
        await as_editor.exec(
            text(
                "INSERT INTO task_approvals (task_id, user_id, answer, created_at)"
                " VALUES (:task, :member, 'approved', now())"
            ),
            params=params,
        )
    await as_editor.rollback()

    assert (await answer(approver, "approved")).status_code == 200
    moving = await client.post(
        owner.g(f"/tasks/{task_id}/move"),
        headers=owner.headers,
        json={"target_project_id": elsewhere.id},
    )
    assert moving.status_code == 422, moving.text
    assert moving.json()["code"] == CommonMessages.PERSON_CANNOT_READ
    finished = await patch(editor, status_category="done")
    assert finished.status_code == 200, finished.text
    assert finished.json()["completed_at"] is not None
    assert (await answer(approver, "changes_requested")).status_code == 403

    # One who has left still holds the task, until somebody asks another. Their
    # leaving empties the approval as the departure does.
    reopened = await patch(owner, status_category="todo")
    assert reopened.status_code == 200, reopened.text
    await route_session_to_guild(session, owner.guild.id)
    await session.exec(
        text("SELECT set_config('app.departing_user', :leaving, true)"),
        params={"leaving": str(approver.user.id)},
    )
    await session.exec(
        text("UPDATE task_approvals SET user_id = NULL WHERE id = :id"),
        params=params,
    )
    await session.commit()
    refused_for(await patch(owner, status_category="done"), "")
    replaced = await patch(owner, remove_approval_ids=[asked["id"]])
    assert replaced.status_code == 200, replaced.text
    assert (await patch(owner, status_category="done")).status_code == 200


# ---------------------------------------------------------------------------
# Repeating tasks
# ---------------------------------------------------------------------------


@pytest.fixture
async def recurring_task_env(session: AsyncSession, acting_user):
    """An actor, and a function that makes them a project with its default
    statuses and returns it with its default and Done statuses."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)

    async def _project():
        project = await create_project(session, a.initiative, a.user)
        statuses = await task_statuses_service.ensure_default_statuses(
            session, project.id, locale="en"
        )
        todo = next(status for status in statuses if status.is_default)
        done = next(status for status in statuses if status.name == "Done")
        await session.commit()
        return project, todo, done

    return a, _project


async def test_completing_a_recurring_task_opens_the_next_occurrence(
    client: AsyncClient, session: AsyncSession, recurring_task_env
):
    """Completing a repeating task makes the next one at the same time of day:
    fixed counts from the original due date, rolling from the user's local
    calendar day of completion."""
    a, new_project = recurring_task_env

    for strategy, due, recurrence, next_time, next_date in (
        # Rolling keeps the due time.
        (
            "rolling",
            datetime(2026, 1, 20, 17, 0, 0, tzinfo=UTC),
            "RRULE:FREQ=DAILY;INTERVAL=3",
            time(17, 0),
            None,
        ),
        # Fixed counts from the original due date.
        (
            "fixed",
            datetime(2026, 1, 20, 9, 30, 0, tzinfo=UTC),
            "RRULE:FREQ=DAILY;INTERVAL=2",
            time(9, 30),
            date(2026, 1, 22),
        ),
        # Rolling keeps midnight.
        (
            "rolling",
            datetime(2026, 1, 20, 0, 0, 0, tzinfo=UTC),
            "RRULE:FREQ=WEEKLY;BYDAY=MO",
            time(0, 0),
            None,
        ),
    ):
        case = (strategy, recurrence)
        project, _todo, done = await new_project()
        task = await create_task(
            session,
            project,
            title="Recurring Task",
            due_date=due,
            recurrence=recurrence,
            recurrence_strategy=strategy,
        )
        response = await client.patch(
            a.g(f"/tasks/{task.id}"),
            headers=a.headers,
            json={"task_status_id": done.id},
        )
        assert response.status_code == 200, case
        listing = await client.get(
            a.g("/tasks"),
            params={"conditions": json.dumps([_in_project(project)])},
            headers=a.headers,
        )
        assert listing.status_code == 200, case
        tasks = listing.json()["items"]
        # The original, now completed, and the occurrence that replaces it.
        assert len(tasks) == 2, case
        successor = next(t for t in tasks if t["id"] != task.id)
        assert successor["title"] == "Recurring Task", case
        next_due = datetime.fromisoformat(successor["due_date"])
        assert next_due.time() == next_time, case
        if next_date is not None:
            assert next_due.date() == next_date, case

    for due, recurrence, completed_at, next_local in (
        # The completion day is the user's, not UTC's: 5pm Los Angeles on
        # Sunday 2026-05-03, which is already the 4th in UTC, completed at 9pm
        # the same Sunday.
        (
            datetime(2026, 5, 4, 0, 0, 0, tzinfo=UTC),
            "RRULE:FREQ=DAILY;INTERVAL=3",
            datetime(2026, 5, 4, 4, 0, 0, tzinfo=UTC),
            datetime(2026, 5, 6, 17, 0, 0, tzinfo=LOS_ANGELES),
        ),
        # 2:30 AM Los Angeles, completed on the US spring-forward day. 2:30 AM
        # does not exist that night, so the day's time is 3:30, and the next
        # occurrence is a day on from it.
        (
            datetime(2026, 1, 15, 10, 30, 0, tzinfo=UTC),
            "RRULE:FREQ=DAILY",
            datetime(2026, 3, 8, 18, 0, 0, tzinfo=UTC),
            datetime(2026, 3, 9, 3, 30, 0, tzinfo=LOS_ANGELES),
        ),
    ):
        project, _todo, done = await new_project()
        task = await create_task(
            session,
            project,
            title="Feed frogs",
            due_date=due,
            recurrence=recurrence,
            recurrence_strategy="rolling",
        )
        # Eager-load every relationship the helper touches, so the call below
        # doesn't trip SQLAlchemy's async-greenlet guard on a lazy load.
        await session.refresh(task, attribute_names=["task_status", "assignees"])
        task.task_status_id = done.id
        task.task_status = done
        advanced = await advance_recurrence_if_needed(
            session,
            task,
            previous_status_category=TaskStatusCategory.todo,
            now=completed_at,
            user_timezone="America/Los_Angeles",
        )
        assert advanced is True, completed_at
        await session.commit()
        successor = (
            await session.exec(
                select(Task).where(Task.project_id == project.id, Task.id != task.id)
            )
        ).first()
        assert successor is not None, completed_at
        assert successor.due_date is not None, completed_at
        assert successor.due_date.astimezone(LOS_ANGELES) == next_local, completed_at


async def test_a_task_changes_alone_or_with_its_series(
    client: AsyncClient, session: AsyncSession, recurring_task_env
):
    """Edits, type changes, skips and deletes scoped to one task or to its
    whole series, and the next task made after each."""
    a, new_project = recurring_task_env

    async def patch(task_id: int, **body):
        response = await client.patch(
            a.g(f"/tasks/{task_id}"), headers=a.headers, json=body
        )
        assert response.status_code == 200, response.text
        return response.json()

    async def live(project) -> dict[int, dict]:
        listing = await client.get(
            a.g("/tasks"),
            params={"conditions": json.dumps([_in_project(project)])},
            headers=a.headers,
        )
        return {task["id"]: task for task in listing.json()["items"]}

    async def first_of_series(project, todo, **overrides):
        task = await create_task(
            session,
            project,
            task_status_id=todo.id,
            due_date=datetime(2026, 5, 4, 12, 0, tzinfo=UTC),
            recurrence="RRULE:FREQ=DAILY",
            **overrides,
        )
        await session.commit()
        return task

    # Completing a tagged task makes the next one with its tags; an edit of
    # this task stays on it; an edit of all reaches the series; a skip moves
    # the task on; a delete is this task (a skip) or the whole series.
    project, todo, done = await new_project()
    tag = await create_tag(session, a.guild, name="garden")
    first = await first_of_series(project, todo, title="Water plants")
    await patch(first.id, task_status_id=done.id, tags=[{"tag_id": tag.id}])
    (second_id,) = set(await live(project)) - {first.id}
    assert [t["id"] for t in (await live(project))[second_id]["tags"]] == [tag.id]
    second = await patch(
        second_id,
        title="Water ferns",
        due_date="2026-05-05T15:00:00Z",
        scope="this",
    )
    assert (second["series_id"], second["series_size"]) == (first.id, 2)
    await patch(second_id, task_status_id=done.id)
    (third_id,) = set(await live(project)) - {first.id, second_id}
    third = (await live(project))[third_id]
    assert third["title"] == "Water plants"
    assert third["due_date"].startswith("2026-05-06T12:00")
    third = await patch(third_id, title="Water everything", scope="all")
    assert third["series_size"] == 3
    assert {task["title"] for task in (await live(project)).values()} == {
        "Water everything"
    }
    # Tags edited on all reach the series, but a task's signature is its own:
    # one that lacks it is given it unsigned, and one not named stays.
    approved = await create_tag(
        session, a.guild, name="Approved", type=PropertyType.signature
    )
    signed = await client.put(
        a.g(f"/tags/values/task/{second_id}"),
        headers=a.headers,
        json={"tags": [{"tag_id": tag.id}, {"tag_id": approved.id, "value": "Grace"}]},
    )
    assert signed.status_code == 200, signed.text
    for tags in ([tag.id, approved.id], [tag.id]):
        await patch(
            third_id,
            tags=[
                {"tag_id": tag_id, "value": "Ada"}
                if tag_id == approved.id
                else {"tag_id": tag_id}
                for tag_id in tags
            ],
            scope="all",
        )
    series = await live(project)
    held = [
        {on["id"]: on["value"] for on in series[i]["tags"]}
        for i in (first.id, second_id, third_id)
    ]
    assert [set(values) for values in held] == [{tag.id, approved.id}] * 3
    assert [values[approved.id] and values[approved.id]["name"] for values in held] == [
        None,
        "Grace",
        "Ada",
    ]
    # A value edited on all reaches the series though each task has the tag,
    # and a task's own tag stays.
    stage = await create_tag(session, a.guild, name="Stage", type=PropertyType.text)
    lore = await create_tag(session, a.guild, name="Lore")
    for value in ("Draft", "Done"):
        await patch(
            third_id,
            tags=[{"tag_id": tag.id}, {"tag_id": stage.id, "value": value}],
            scope="all",
        )
        if value == "Draft":
            own = await client.put(
                a.g(f"/tags/values/task/{first.id}"),
                headers=a.headers,
                json={
                    "tags": [
                        {"tag_id": tag.id},
                        {"tag_id": stage.id, "value": "Draft"},
                        {"tag_id": lore.id},
                    ]
                },
            )
            assert own.status_code == 200, own.text
    series = await live(project)
    assert {
        next(on["value"] for on in task["tags"] if on["id"] == stage.id)
        for task in series.values()
    } == {"Done"}
    assert lore.id in {on["id"] for on in series[first.id]["tags"]}
    skipped = await client.post(a.g(f"/tasks/{third_id}/skip"), headers=a.headers)
    assert skipped.json()["due_date"].startswith("2026-05-07T12:00")
    refused = await client.post(a.g(f"/tasks/{first.id}/skip"), headers=a.headers)
    assert refused.json()["code"] == TaskMessages.NOT_REPEATING
    await client.delete(a.g(f"/tasks/{third_id}?scope=this"), headers=a.headers)
    assert (await live(project))[third_id]["due_date"].startswith("2026-05-08T12:00")
    await client.delete(a.g(f"/tasks/{third_id}?scope=all"), headers=a.headers)
    assert await live(project) == {}

    # A type changed on this task stays on it and the next task is the
    # series' type; changed on all, the whole series takes it.
    project, todo, done = await new_project()
    task_type, bug, idea = (await task_types_service.list_types(session, project.id))[
        :3
    ]
    first = await first_of_series(project, todo, title="Water plants")
    await patch(first.id, task_type_id=bug.id, scope="this")
    await patch(first.id, task_status_id=done.id)
    types = {i: t["task_type_id"] for i, t in (await live(project)).items()}
    (second_id,) = set(types) - {first.id}
    assert types == {first.id: bug.id, second_id: task_type.id}
    await patch(second_id, task_type_id=idea.id, scope="all")
    assert {t["task_type_id"] for t in (await live(project)).values()} == {idea.id}

    # When the series' type has since been deleted, the next task keeps the
    # task's own type.
    project, todo, done = await new_project()
    task_type, bug, idea = (await task_types_service.list_types(session, project.id))[
        :3
    ]
    first = await first_of_series(project, todo)
    await patch(first.id, task_type_id=bug.id, scope="this")
    gone = await client.request(
        "DELETE",
        a.g(f"/projects/{project.id}/task-types/{task_type.id}"),
        headers=a.headers,
        json={"fallback_type_id": idea.id},
    )
    assert gone.status_code == 204, gone.text
    await patch(first.id, task_status_id=done.id)
    following = (
        await session.exec(
            select(Task).where(Task.project_id == project.id, Task.id != first.id)
        )
    ).one()
    assert following.task_type_id == bug.id
