"""
Integration tests for the assigned-tasks /me view.

Tests GET /api/v1/me/tasks, which returns tasks ASSIGNED to the current user
across all guilds they belong to, or with ``created=true`` the tasks they
created.
"""

import json
from datetime import UTC, datetime, timedelta

from httpx2 import AsyncClient
from sqlalchemy import update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.guild import CommunityRole
from app.models.tenant._mixins import ActorKind
from app.models.tenant.metadata import MetadataType
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.task import Task, TaskAssignee, TaskPriority, TaskStatusCategory
from app.services.tenant import task_statuses as task_statuses_service
from app.services.tenant.task_types import get_default_type
from app.testing import guild_of, route_as
from app.testing.factories import (
    create_comment,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_initiative_member,
    create_project,
    create_property_definition,
    create_property_value,
    create_resource_grant,
    create_task,
    create_user,
    get_auth_headers,
)


async def _create_task(
    session,
    project,
    title="Test Task",
    *,
    created_by=None,
    due_date=None,
    start_date=None,
    priority=TaskPriority.medium,
):
    """Create a task in ``project``'s guild schema."""
    # Route status setup + the task into the project's guild schema; a prior
    # setup may have left the search_path on a different guild.
    await route_as(session, user_id=created_by, guild_id=guild_of(project))
    await task_statuses_service.ensure_default_statuses(
        session, project.id, locale="en"
    )
    status = await task_statuses_service.get_default_status(session, project.id)

    task = Task(
        title=title,
        project_id=project.id,
        task_status_id=status.id,
        task_type_id=(await get_default_type(session, project.id)).id,
        created_by=created_by,
        created_by_kind=ActorKind.member,
        due_date=due_date,
        start_date=start_date,
        priority=priority,
    )
    session.add(task)
    await session.commit()
    await session.refresh(task)
    return task


async def _assign(session, task, user_id):
    """Assign ``task`` to ``user_id``. Route the write as the task's creator (a
    member with initiative write access) — the task_assignees RLS checks the
    ACTOR's access, and the assignee need not be an initiative member."""

    await route_as(session, user_id=task.created_by, guild_id=guild_of(task))
    session.add(TaskAssignee(task_id=task.id, user_id=user_id))
    await session.commit()


async def test_my_tasks_span_guilds_with_their_filters_sorts_and_pages(
    client: AsyncClient, session: AsyncSession
):
    """GET /me/tasks across two guilds, each scenario with a user of its own:
    assigned versus created tasks, a guild admin's task in an initiative they
    are not in, the due-date, community, priority, property and nested OR
    filters, per-row comment counts, sorting by date group and by priority,
    and pages cut from the merge of both guilds."""
    founder = await create_user(session, email="founder@example.com")
    guild1 = await create_guild(session, creator=founder, name="Guild 1")
    guild2 = await create_guild(session, creator=founder, name="Guild 2")
    initiatives = []
    for guild in (guild1, guild2):
        await create_guild_membership(
            session, user=founder, guild=guild, role=CommunityRole.admin
        )
        initiatives.append(
            await create_initiative(session, guild, founder, name="Initiative")
        )
    initiative1, initiative2 = initiatives

    async def person(email: str, role: CommunityRole = CommunityRole.admin):
        """A user in both guilds and both initiatives, with a project in each.

        Every row and route_as below waits until all of them exist: a route_as
        leaves the session in one guild's role."""
        user = await create_user(session, email=email)
        projects = []
        for guild, initiative in zip((guild1, guild2), initiatives, strict=True):
            await create_guild_membership(session, user=user, guild=guild, role=role)
            await create_initiative_member(
                session, initiative, user, role_name="project_manager"
            )
            projects.append(
                await create_project(session, initiative, user, name="Project")
            )
        return user, get_auth_headers(user), *projects

    creator, creator_headers, creator_project, _ = await person("user@example.com")
    filtered, filtered_headers, filtered1, filtered2 = await person("due@example.com")
    talker, talker_headers, talker_project, _ = await person("talk@example.com")
    pager, pager_headers, pager1, pager2 = await person("pages@example.com")
    sorter, sorter_headers, sorter1, sorter2 = await person("sorts@example.com")
    holder, holder_headers, holder1, holder2 = await person("props@example.com")
    focused, focused_headers, focused_project, _ = await person(
        "focus@example.com", CommunityRole.member
    )

    other = await create_user(session, email="other@example.com")
    await create_guild_membership(session, user=other, guild=guild1)
    await create_initiative_member(session, initiative1, other)
    await create_resource_grant(
        session, creator_project, level=ResourceAccessLevel.write, user=other
    )

    admin = await create_user(session, email="admin@example.com")
    member = await create_user(session, email="member@example.com")
    await create_guild_membership(
        session, user=admin, guild=guild1, role=CommunityRole.admin
    )
    await create_guild_membership(
        session, user=member, guild=guild1, role=CommunityRole.member
    )
    # Initiative + project owned by the member; the admin is NOT a member of it.
    member_initiative = await create_initiative(
        session, guild1, member, name="Member Initiative"
    )
    member_project = await create_project(
        session, member_initiative, member, name="Member Project"
    )

    def1 = await create_property_definition(
        session, initiative1, name="Note", type=MetadataType.text
    )
    def2 = await create_property_definition(
        session, initiative2, name="Note", type=MetadataType.text
    )
    # Per-schema sequences: the first definition in each guild shares an id. The
    # filter carries one property_id, so this collision is what makes a single
    # cross-guild filter meaningful (and exercises the first-id-wins merge).
    assert def1.id == def2.id

    now = datetime.now(UTC)

    def keyed(response) -> set[tuple[int, int]]:
        # Task ids are per-guild (per-schema); key by (guild_id, id).
        return {(t["community_id"], t["id"]) for t in response.json()["items"]}

    # The Focus section's nested OR group: open and due soon, open and urgent,
    # or done since this morning. Its wire format is held here.
    for title, overrides in (
        ("Due soon", {"due_date": now + timedelta(hours=6)}),
        ("Urgent but undated", {"priority": TaskPriority.urgent}),
        ("Finished today", {"status_category": TaskStatusCategory.done}),
        # Neither urgent nor due soon: must not be swept in.
        ("Someday", {"due_date": now + timedelta(days=90)}),
    ):
        await create_task(
            session, focused_project, title=title, assignees=[focused], **overrides
        )
    still_open = {
        "field": "status_category",
        "op": "in_",
        "value": ["todo", "in_progress"],
    }
    # Two group levels, not three: the parser caps nesting at
    # ``_MAX_GROUP_DEPTH``, so "open AND (due OR urgent)" is distributed into
    # separate AND legs rather than nesting an OR inside the AND.
    conditions = [
        {
            "logic": "or",
            "conditions": [
                {
                    "logic": "and",
                    "conditions": [
                        still_open,
                        {
                            "field": "due_date",
                            "op": "lte",
                            "value": (now + timedelta(days=2)).isoformat(),
                        },
                    ],
                },
                {
                    "logic": "and",
                    "conditions": [
                        still_open,
                        {"field": "priority", "op": "in_", "value": ["urgent", "high"]},
                    ],
                },
                {
                    "logic": "and",
                    "conditions": [
                        {"field": "status_category", "op": "in_", "value": ["done"]},
                        {
                            "field": "completed_at",
                            "op": "gte",
                            "value": (now - timedelta(hours=12)).isoformat(),
                        },
                    ],
                },
            ],
        }
    ]
    response = await client.get(
        "/api/v1/me/tasks",
        params={"conditions": json.dumps(conditions), "page_size": 100},
        headers=focused_headers,
    )
    assert response.status_code == 200, response.text
    items = {item["title"]: item for item in response.json()["items"]}
    assert set(items) == {"Due soon", "Urgent but undated", "Finished today"}
    # The section reads completed_at off the list payload to decide what
    # counts as finished today.
    assert items["Finished today"]["completed_at"] is not None

    # Assigned by default; created=true lists what the caller created, whoever
    # it is assigned to.
    mine = await _create_task(session, creator_project, "Mine", created_by=creator.id)
    await _assign(session, mine, creator.id)
    created_not_assigned = await _create_task(
        session, creator_project, "Created not assigned", created_by=creator.id
    )
    assigned_to_other = await _create_task(
        session, creator_project, "Assigned to other", created_by=creator.id
    )
    await _assign(session, assigned_to_other, other.id)
    from_other = await _create_task(
        session, creator_project, "From other", created_by=other.id
    )
    await _assign(session, from_other, creator.id)
    # A row from before ``created_by`` existed belongs to nobody's created view.
    legacy = await _create_task(
        session, creator_project, "Legacy", created_by=creator.id
    )
    await session.exec(
        update(Task)
        .where(Task.id == legacy.id)
        .values(created_by=None, created_by_kind=ActorKind.system)
    )
    await session.commit()
    assigned = await client.get("/api/v1/me/tasks", headers=creator_headers)
    assert assigned.status_code == 200, assigned.text
    assert {t["id"] for t in assigned.json()["items"]} == {mine.id, from_other.id}
    created = await client.get("/api/v1/me/tasks?created=true", headers=creator_headers)
    assert created.status_code == 200, created.text
    assert {t["id"] for t in created.json()["items"]} == {
        mine.id,
        created_not_assigned.id,
        assigned_to_other.id,
    }

    # A guild admin sees a task assigned to them in an initiative they were
    # never added to.
    task = await _create_task(
        session, member_project, "Assigned to admin", created_by=member.id
    )
    await _assign(session, task, admin.id)
    response = await client.get("/api/v1/me/tasks", headers=get_auth_headers(admin))
    assert response.status_code == 200, response.text
    assert task.id in {t["id"] for t in response.json()["items"]}

    # A due_date condition applies in every guild, and community_ids narrows
    # the merge to the guilds named.
    overdue, upcoming = now - timedelta(days=2), now + timedelta(days=10)
    g1_overdue = await _create_task(
        session, filtered1, "g1 overdue", created_by=filtered.id, due_date=overdue
    )
    g1_upcoming = await _create_task(
        session, filtered1, "g1 upcoming", created_by=filtered.id, due_date=upcoming
    )
    g2_overdue = await _create_task(
        session, filtered2, "g2 overdue", created_by=filtered.id, due_date=overdue
    )
    g2_upcoming = await _create_task(
        session, filtered2, "g2 upcoming", created_by=filtered.id, due_date=upcoming
    )
    for task in (g1_overdue, g1_upcoming, g2_overdue, g2_upcoming):
        await _assign(session, task, filtered.id)
    # Pass via params so httpx URL-encodes the "+" in the ISO offset.
    response = await client.get(
        "/api/v1/me/tasks",
        params={
            "conditions": json.dumps(
                [{"field": "due_date", "op": "lt", "value": now.isoformat()}]
            )
        },
        headers=filtered_headers,
    )
    assert response.status_code == 200, response.text
    assert keyed(response) == {(guild1.id, g1_overdue.id), (guild2.id, g2_overdue.id)}
    response = await client.get("/api/v1/me/tasks", headers=filtered_headers)
    assert response.status_code == 200, response.text
    found = keyed(response)
    assert (guild1.id, g1_overdue.id) in found
    assert (guild2.id, g2_overdue.id) in found
    response = await client.get(
        "/api/v1/me/tasks",
        params={
            "conditions": json.dumps(
                [{"field": "community_ids", "op": "in_", "value": [guild1.id]}]
            )
        },
        headers=filtered_headers,
    )
    assert response.status_code == 200, response.text
    found = keyed(response)
    assert (guild1.id, g1_overdue.id) in found
    assert (guild2.id, g2_overdue.id) not in found

    # Each row carries its own comment count, a zero included.
    talked_about = await _create_task(
        session, talker_project, "talked about", created_by=talker.id
    )
    quiet = await _create_task(session, talker_project, "quiet", created_by=talker.id)
    for task in (talked_about, quiet):
        await _assign(session, task, talker.id)
    for _ in range(3):
        await create_comment(session, talker, task=talked_about)
    response = await client.get("/api/v1/me/tasks", headers=talker_headers)
    assert response.status_code == 200, response.text
    counts = {t["title"]: t["comment_count"] for t in response.json()["items"]}
    assert counts == {"talked about": 3, "quiet": 0}

    # Pages come back in the sort's order across guilds: guild 2 holds days 1
    # and 3, guild 1 days 2 and 4. A guild off the requested page is still
    # counted.
    for project, title, days in (
        (pager2, "first", 1),
        (pager1, "second", 2),
        (pager2, "third", 3),
        (pager1, "fourth", 4),
    ):
        task = await _create_task(
            session,
            project,
            title,
            created_by=pager.id,
            due_date=now + timedelta(days=days),
        )
        await _assign(session, task, pager.id)
    by_due = json.dumps([{"field": "due_date", "dir": "asc"}])

    async def page(number: int, size: int) -> dict:
        response = await client.get(
            f"/api/v1/me/tasks?sorting={by_due}&page={number}&page_size={size}&tz=UTC",
            headers=pager_headers,
        )
        assert response.status_code == 200, response.text
        return response.json()

    first = await page(1, 2)
    assert [t["title"] for t in first["items"]] == ["first", "second"]
    assert first["total_count"] == 4
    assert first["has_next"] is True
    second = await page(2, 2)
    assert [t["title"] for t in second["items"]] == ["third", "fourth"]
    assert second["total_count"] == 4
    assert second["has_next"] is False
    # The hydrated rows carry everything the list shape promises, including the
    # relationship-backed fields the second pass is responsible for loading.
    row = second["items"][0]
    assert row["project_id"] == pager2.id
    assert row["task_status"]["id"] is not None
    assert row["community_name"] == "Guild 2"
    only_guild2 = await page(1, 1)
    assert [t["title"] for t in only_guild2["items"]] == ["first"]
    assert {t["community_name"] for t in only_guild2["items"]} == {"Guild 2"}
    assert only_guild2["total_count"] == 4
    assert only_guild2["has_next"] is True

    # date_group then due_date sorts the merge, not each guild in turn; and
    # priority sorts in enum order (urgent first descending), not by name.
    overdue_low = await _create_task(
        session,
        sorter1,
        "g1 overdue",
        created_by=sorter.id,
        due_date=overdue,
        priority=TaskPriority.low,
    )
    later_high = await _create_task(
        session,
        sorter1,
        "g1 later",
        created_by=sorter.id,
        due_date=now + timedelta(days=60),
        priority=TaskPriority.high,
    )
    # "Today" via start_date (start <= today → group 1) rather than a narrow
    # future due_date, so the classification is stable at any time of day —
    # including right around midnight UTC.
    today_medium = await _create_task(
        session,
        sorter2,
        "g2 today",
        created_by=sorter.id,
        start_date=now,
        priority=TaskPriority.medium,
    )
    week_urgent = await _create_task(
        session,
        sorter2,
        "g2 this week",
        created_by=sorter.id,
        due_date=now + timedelta(days=3),
        priority=TaskPriority.urgent,
    )
    for task in (overdue_low, later_high, today_medium, week_urgent):
        await _assign(session, task, sorter.id)
    for sorting, want in (
        (
            [
                {"field": "date_group", "dir": "asc"},
                {"field": "due_date", "dir": "asc"},
            ],
            ["g1 overdue", "g2 today", "g2 this week", "g1 later"],
        ),
        (
            [{"field": "priority", "dir": "desc"}],
            ["g2 this week", "g1 later", "g2 today", "g1 overdue"],
        ),
    ):
        response = await client.get(
            f"/api/v1/me/tasks?sorting={json.dumps(sorting)}&tz=UTC",
            headers=sorter_headers,
        )
        assert response.status_code == 200, response.text
        titles = [t["title"] for t in response.json()["items"]]
        assert titles == want, (sorting, titles)
    response = await client.get(
        "/api/v1/me/tasks",
        params={
            "conditions": json.dumps(
                [{"field": "priority", "op": "in_", "value": ["high"]}]
            )
        },
        headers=sorter_headers,
    )
    assert response.status_code == 200, response.text
    assert [t["id"] for t in response.json()["items"]] == [later_high.id]

    # A property_values filter resolves its definition in every guild. Each
    # guild's rows are built in full before the next: the assign and value
    # writes route the session's role into that guild.
    g1_has = await _create_task(session, holder1, "g1 has", created_by=holder.id)
    g1_empty = await _create_task(session, holder1, "g1 empty", created_by=holder.id)
    await _assign(session, g1_has, holder.id)
    await _assign(session, g1_empty, holder.id)
    await create_property_value(session, g1_has, def1, value_text="x")
    g2_has = await _create_task(session, holder2, "g2 has", created_by=holder.id)
    g2_empty = await _create_task(session, holder2, "g2 empty", created_by=holder.id)
    await _assign(session, g2_has, holder.id)
    await _assign(session, g2_empty, holder.id)
    await create_property_value(session, g2_has, def2, value_text="y")
    response = await client.get(
        "/api/v1/me/tasks",
        params={
            "conditions": json.dumps(
                [
                    {
                        "field": "property_values",
                        "op": "is_null",
                        "value": {"property_id": def1.id, "value": True},
                    }
                ]
            )
        },
        headers=holder_headers,
    )
    assert response.status_code == 200, response.text
    found = keyed(response)
    assert (guild1.id, g1_empty.id) in found
    assert (guild2.id, g2_empty.id) in found
    assert (guild1.id, g1_has.id) not in found
    assert (guild2.id, g2_has.id) not in found
