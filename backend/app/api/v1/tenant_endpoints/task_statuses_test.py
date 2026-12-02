"""
Integration tests for task status endpoints.

Covers the color/icon fields added for customizable status appearance,
including category-driven defaults and PATCH behavior around category changes.
"""

from datetime import UTC, datetime

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db.soft_delete_filter import select_including_deleted
from app.models.platform.guild import CommunityRole
from app.models.tenant.initiative import InitiativeMember, InitiativeRoleModel
from app.models.tenant.task import Task, TaskStatusCategory
from app.services.tenant import archive as archive_service
from app.services.tenant import task_statuses as task_statuses_service
from app.services.tenant.soft_delete import soft_delete_entity
from app.testing import guild_of, route_session_to_guild
from app.testing.factories import (
    create_initiative,
    create_project,
    create_task,
    create_task_status,
)


async def test_a_project_starts_with_its_categories_looks(
    client: AsyncClient, acting_user
):
    """A new project's statuses wear their category's colour and icon, and so
    does a status added without its own; one given its own keeps it, a
    preset's name or none among them, and a colour that is neither a preset
    nor a hex is refused. Changing only a status's category keeps its colour
    and icon, and a null colour takes it off."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    created = await client.post(
        a.g("/projects/"),
        headers=a.headers,
        json={"name": "Seed Project", "initiative_id": a.initiative.id},
    )
    assert created.status_code == 201, created.text
    url = a.g(f"/projects/{created.json()['id']}/task-statuses/")

    seeded = await client.get(url, headers=a.headers)
    assert [
        (s["name"], s["category"], s["is_default"], s["color"], s["icon"])
        for s in seeded.json()
    ] == [
        ("To Do", "todo", True, "#94A3B8", "circle"),
        ("In Progress", "in_progress", False, "#60A5FA", "circle-play"),
        ("Done", "done", False, "#34D399", "circle-check"),
    ]

    async def add(**body) -> dict:
        response = await client.post(url, json=body, headers=a.headers)
        assert response.status_code == 201, response.text
        return response.json()

    review = await add(name="Review", category="backlog")
    assert (review["color"], review["icon"]) == ("#94A3B8", "circle-dashed")
    shipping = await add(
        name="Shipping", category="in_progress", color="#FF00AA", icon="rocket"
    )
    assert (shipping["color"], shipping["icon"]) == ("#ff00aa", "rocket")
    assert (await add(name="Green", category="done", color="green"))["color"] == "green"
    assert (await add(name="Plain", category="todo", color=""))["color"] is None

    for color in ("notcolor", "#ff00aa80"):
        bad = await client.post(
            url,
            json={"name": "Bad color", "category": "todo", "color": color},
            headers=a.headers,
        )
        assert bad.status_code == 422, color

    todo_url = f"{url}{seeded.json()[0]['id']}"
    first = await client.patch(
        todo_url, json={"color": "#ABCDEF", "icon": "flag"}, headers=a.headers
    )
    assert first.status_code == 200
    assert (first.json()["color"], first.json()["icon"]) == ("#abcdef", "flag")
    second = await client.patch(
        todo_url, json={"category": "in_progress"}, headers=a.headers
    )
    assert second.status_code == 200
    body = second.json()
    assert body["category"] == "in_progress"
    assert body["color"] == "#abcdef"
    assert body["icon"] == "flag"
    cleared = await client.patch(todo_url, json={"color": None}, headers=a.headers)
    assert cleared.json()["color"] is None


# ---------------------------------------------------------------------------
# GET /initiatives/{initiative_id}/task-statuses/ — the columns an initiative
# offers, aggregated over the projects the caller can read.
# ---------------------------------------------------------------------------


async def _grant_full_access(session: AsyncSession, initiative, user) -> None:
    """Turn on "Full access" for the role ``user`` holds in ``initiative``."""
    await route_session_to_guild(session, guild_of(initiative))
    membership = (
        await session.exec(
            select(InitiativeMember).where(
                InitiativeMember.initiative_id == initiative.id,
                InitiativeMember.user_id == user.id,
            )
        )
    ).one()
    role = await session.get(InitiativeRoleModel, membership.role_id)
    assert role is not None
    role.override_share_restrictions = True
    session.add(role)
    await session.commit()


async def test_an_initiatives_columns_collapse_over_its_readable_live_projects(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Columns of the same name and category collapse across projects, in
    board order, counted against the projects read. Archived and template
    projects, and projects the reader holds no grant on, add nothing; a guild
    admin and a role with full access read every project; an initiative the
    reader is not in, or that does not exist, is a 404."""
    owner = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )

    def url_of(initiative) -> str:
        return owner.g(f"/initiatives/{initiative.id}/task-statuses/")

    async def columns(actor, initiative) -> list[dict]:
        response = await client.get(url_of(initiative), headers=actor.headers)
        assert response.status_code == 200, response.text
        return response.json()

    # Collapsing, in an initiative of two projects.
    collapsing = await create_initiative(session, owner.guild, owner.user)
    first = await create_project(session, collapsing, owner.user, name="First")
    second = await create_project(session, collapsing, owner.user, name="Second")
    for project in (first, second):
        await create_task_status(
            session,
            project,
            name="Backlog",
            category=TaskStatusCategory.backlog,
            position=0,
        )
    await create_task_status(
        session,
        first,
        name="Blocked",
        category=TaskStatusCategory.todo,
        position=1,
        color="#FBBF24",
        icon="circle-pause",
    )
    # The same name in another category is its own column.
    reviews = (
        (TaskStatusCategory.todo, "#94A3B8", "circle"),
        (TaskStatusCategory.done, "#34D399", "circle-check"),
    )
    for position, (category, color, icon) in enumerate(reviews, start=2):
        await create_task_status(
            session,
            first,
            name="Review",
            category=category,
            position=position,
            color=color,
            icon=icon,
        )
    body = await columns(owner, collapsing)
    # Ordered by board position: the shared Backlog column, then Blocked.
    assert body[2:] == [
        {
            "name": "Review",
            "category": category,
            "color": color,
            "icon": icon,
            "project_count": 1,
            "projects_total": 2,
        }
        for category, color, icon in reviews
    ]
    assert body[:2] == [
        {
            "name": "Backlog",
            "category": "backlog",
            "color": "#94A3B8",
            "icon": "circle-dashed",
            "project_count": 2,
            "projects_total": 2,
        },
        {
            "name": "Blocked",
            "category": "todo",
            "color": "#FBBF24",
            "icon": "circle-pause",
            "project_count": 1,
            "projects_total": 2,
        },
    ]

    # An initiative with no readable project offers no columns, and archived
    # and template projects add none.
    skipping = await create_initiative(session, owner.guild, owner.user)
    assert await columns(owner, skipping) == []
    active = await create_project(session, skipping, owner.user, name="Active")
    await create_task_status(
        session, active, name="Active", category=TaskStatusCategory.todo
    )
    archived = await create_project(
        session, skipping, owner.user, name="Archived", archived_at=datetime.now(UTC)
    )
    await create_task_status(
        session, archived, name="Archived Only", category=TaskStatusCategory.todo
    )
    template = await create_project(
        session, skipping, owner.user, name="Template", is_template=True
    )
    await create_task_status(
        session, template, name="Template Only", category=TaskStatusCategory.todo
    )
    body = await columns(owner, skipping)
    assert [entry["name"] for entry in body] == ["Active"]
    assert body[0]["projects_total"] == 1

    # Who reads the owner's unshared project.
    await create_task_status(
        session, owner.project, name="Unshared", category=TaskStatusCategory.todo
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=owner.guild)
    for initiative_id in (owner.initiative.id, 999999):
        response = await client.get(
            outsider.g(f"/initiatives/{initiative_id}/task-statuses/"),
            headers=outsider.headers,
        )
        assert response.status_code == 404
        assert response.json()["detail"] == "INITIATIVE_NOT_FOUND"

    admin = await acting_user(guild_role=CommunityRole.admin, guild=owner.guild)
    body = await columns(admin, owner.initiative)
    assert [entry["name"] for entry in body] == ["Unshared"]
    assert body[0]["projects_total"] == 1

    manager = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="project_manager",
    )
    await _grant_full_access(session, owner.initiative, manager.user)
    body = await columns(manager, owner.initiative)
    assert [entry["name"] for entry in body] == ["Unshared"]
    assert body[0]["project_count"] == 1
    assert body[0]["projects_total"] == 1

    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    theirs = await create_project(session, owner.initiative, member.user, name="Theirs")
    await create_task_status(
        session, theirs, name="Shared", category=TaskStatusCategory.todo
    )
    body = await columns(member, owner.initiative)
    # The project they hold no grant on contributes neither a column nor a
    # project to the total.
    assert [entry["name"] for entry in body] == ["Shared"]
    assert body[0]["projects_total"] == 1


# ---------------------------------------------------------------------------
# DELETE /projects/{project_id}/task-statuses/{status_id} — a column can be
# retired without another column in its own category to catch its tasks.
# ---------------------------------------------------------------------------


async def _tasks_by_title(session: AsyncSession, project_id: int) -> dict[str, Task]:
    session.expunge_all()
    rows = await session.exec(
        select_including_deleted(Task).where(Task.project_id == project_id)
    )
    return {task.title: task for task in rows}


async def test_deleting_a_column_moves_its_tasks_to_another(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Without a fallback its tasks go to the default column; a fallback may be
    in another category, and moving into done completes a task and advances a
    repeating one. The last column of a category can go, a project's only
    column cannot, deleting the default promotes the next entry column, and a
    project with Backlog before a todo Blocked column starts tasks in
    Backlog."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)

    async def project_with_defaults():
        project = await create_project(session, a.initiative, a.user)
        statuses = await task_statuses_service.ensure_default_statuses(
            session, project.id, locale="en"
        )
        await session.commit()
        return project, statuses

    async def delete(project, status, body: dict):
        return await client.request(
            "DELETE",
            a.g(f"/projects/{project.id}/task-statuses/{status.id}"),
            headers=a.headers,
            json=body,
        )

    async def add_task(project, status, title: str) -> int:
        created = await client.post(
            a.g("/tasks/"),
            headers=a.headers,
            json={
                "project_id": project.id,
                "title": title,
                "task_status_id": status.id,
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["completed_at"] is None
        return created.json()["id"]

    async def remaining(project) -> list[dict]:
        response = await client.get(
            a.g(f"/projects/{project.id}/task-statuses/"), headers=a.headers
        )
        return response.json()

    # No todo sibling to name as a fallback: the task goes to the default.
    project, statuses = await project_with_defaults()
    default_status = next(s for s in statuses if s.is_default)
    blocked = await create_task_status(
        session, project, name="Blocked", category=TaskStatusCategory.todo, position=9
    )
    waiting = await add_task(project, blocked, "Waiting on legal")
    response = await delete(project, blocked, {})
    assert response.status_code == 204, response.text
    task = await client.get(a.g(f"/tasks/{waiting}"), headers=a.headers)
    assert task.json()["task_status_id"] == default_status.id

    # The last status of a category can go.
    done = next(s for s in statuses if s.category == TaskStatusCategory.done)
    response = await delete(project, done, {})
    assert response.status_code == 204, response.text
    assert [s["category"] for s in await remaining(project)] == ["todo", "in_progress"]

    # Crossing the done boundary stamps completed_at, as a task move would.
    project, statuses = await project_with_defaults()
    todo = next(s for s in statuses if s.category == TaskStatusCategory.todo)
    done = next(s for s in statuses if s.category == TaskStatusCategory.done)
    shipped = await add_task(project, todo, "Shipped after all")
    response = await delete(project, todo, {"fallback_status_id": done.id})
    assert response.status_code == 204, response.text
    task = await client.get(a.g(f"/tasks/{shipped}"), headers=a.headers)
    assert task.json()["task_status_id"] == done.id
    assert task.json()["completed_at"] is not None

    # A repeating task moved into done advances to its next occurrence.
    project, statuses = await project_with_defaults()
    default_status = next(status for status in statuses if status.is_default)
    remaining_statuses = [
        status for status in statuses if status.id != default_status.id
    ]
    successor_status = (
        task_statuses_service.first_by_category_preference(remaining_statuses)
        or remaining_statuses[0]
    )
    done = next(
        status for status in statuses if status.category == TaskStatusCategory.done
    )
    recurring = await create_task(
        session,
        project,
        title="Daily check",
        task_status_id=default_status.id,
        due_date=datetime(2026, 9, 16, 12, 0, tzinfo=UTC),
        recurrence="RRULE:FREQ=DAILY",
        recurrence_strategy="fixed",
    )
    response = await delete(project, default_status, {"fallback_status_id": done.id})
    assert response.status_code == 204, response.text
    session.expunge_all()
    tasks = list(
        await session.exec(
            select(Task).where(
                Task.project_id == project.id,
                Task.title == "Daily check",
            )
        )
    )
    assert len(tasks) == 2
    completed = next(task for task in tasks if task.id == recurring.id)
    successor = next(task for task in tasks if task.id != recurring.id)
    assert completed.completed_at is not None
    assert completed.recurrence is None
    assert successor.task_status_id == successor_status.id
    assert successor.due_date == datetime(2026, 9, 17, 12, 0, tzinfo=UTC)
    assert successor.recurrence == "RRULE:FREQ=DAILY"

    # Deleting the default promotes the next entry column.
    project, statuses = await project_with_defaults()
    todo = next(s for s in statuses if s.category == TaskStatusCategory.todo)
    await create_task_status(
        session,
        project,
        name="Someday",
        category=TaskStatusCategory.backlog,
        position=9,
    )
    response = await delete(project, todo, {})
    assert response.status_code == 204, response.text
    default = next(s for s in await remaining(project) if s["is_default"])
    assert default["name"] == "Someday"

    # A project's only status cannot go.
    lone = await create_project(session, a.initiative, a.user)
    only = await create_task_status(
        session, lone, name="Everything", category=TaskStatusCategory.todo
    )
    response = await delete(lone, only, {})
    assert response.status_code == 400
    assert response.json()["detail"] == "TASK_STATUS_CANNOT_REMOVE_LAST"

    # Backlog before a todo Blocked column is where work starts.
    seeded_early = await create_project(session, a.initiative, a.user)
    for name, category, position in (
        ("Backlog", TaskStatusCategory.backlog, 0),
        ("In Progress", TaskStatusCategory.in_progress, 1),
        ("Blocked", TaskStatusCategory.todo, 2),
        ("Done", TaskStatusCategory.done, 3),
    ):
        await create_task_status(
            session, seeded_early, name=name, category=category, position=position
        )
    created = await client.post(
        a.g("/tasks/"),
        headers=a.headers,
        json={"project_id": seeded_early.id, "title": "Where does it start"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["task_status"]["name"] == "Backlog"


# ---------------------------------------------------------------------------
# A column is retired or recategorised as a whole: the archived and trashed
# tasks in it follow the live ones.
# ---------------------------------------------------------------------------


async def test_archived_and_trashed_tasks_follow_their_column(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Deleting a column moves its archived and trashed tasks with the live
    ones, retires a column that holds only trashed tasks, and completes a
    finished repeating task moved into done without starting it over;
    recategorising a column realigns its archived and trashed tasks."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)

    async def blocked_column():
        project = await create_project(session, a.initiative, a.user)
        statuses = await task_statuses_service.ensure_default_statuses(
            session, project.id, locale="en"
        )
        await session.commit()
        blocked = await create_task_status(
            session,
            project,
            name="Blocked",
            category=TaskStatusCategory.todo,
            position=9,
        )
        return project, statuses, blocked

    async def frozen_tasks(project, blocked) -> None:
        await create_task(session, project, title="Live", task_status_id=blocked.id)
        archived = await create_task(
            session, project, title="Archived", task_status_id=blocked.id
        )
        trashed = await create_task(
            session, project, title="Trashed", task_status_id=blocked.id
        )
        await archive_service.archive_entity(session, archived)
        await soft_delete_entity(
            session, trashed, deleted_by_user_id=a.user.id, retention_days=30
        )
        await session.commit()

    async def delete(project, status, body: dict):
        return await client.request(
            "DELETE",
            a.g(f"/projects/{project.id}/task-statuses/{status.id}"),
            headers=a.headers,
            json=body,
        )

    project, statuses, blocked = await blocked_column()
    await frozen_tasks(project, blocked)
    in_progress = next(
        s for s in statuses if s.category == TaskStatusCategory.in_progress
    )
    response = await delete(project, blocked, {"fallback_status_id": in_progress.id})
    assert response.status_code == 204, response.text
    tasks = await _tasks_by_title(session, project.id)
    assert {t.task_status_id for t in tasks.values()} == {in_progress.id}
    assert tasks["Archived"].archived_at is not None
    assert tasks["Trashed"].deleted_at is not None
    assert tasks["Live"].archived_at is None and tasks["Live"].deleted_at is None

    # The trash filter hides a trashed task from a count, but not from the
    # foreign key.
    project, statuses, blocked = await blocked_column()
    default_status = next(s for s in statuses if s.is_default)
    trashed = await create_task(
        session, project, title="Trashed", task_status_id=blocked.id
    )
    await soft_delete_entity(
        session, trashed, deleted_by_user_id=a.user.id, retention_days=30
    )
    await session.commit()
    response = await delete(project, blocked, {})
    assert response.status_code == 204, response.text
    tasks = await _tasks_by_title(session, project.id)
    assert tasks["Trashed"].task_status_id == default_status.id
    assert tasks["Trashed"].deleted_at is not None

    project, statuses, blocked = await blocked_column()
    done = next(s for s in statuses if s.category == TaskStatusCategory.done)
    archived = await create_task(
        session,
        project,
        title="Archived weekly",
        task_status_id=blocked.id,
        due_date=datetime(2026, 9, 16, 12, 0, tzinfo=UTC),
        recurrence="RRULE:FREQ=WEEKLY",
        recurrence_strategy="fixed",
    )
    await archive_service.archive_entity(session, archived)
    await session.commit()
    response = await delete(project, blocked, {"fallback_status_id": done.id})
    assert response.status_code == 204, response.text
    tasks = await _tasks_by_title(session, project.id)
    assert list(tasks) == ["Archived weekly"]
    moved = tasks["Archived weekly"]
    assert moved.task_status_id == done.id
    assert moved.completed_at is not None
    assert moved.archived_at is not None
    assert moved.recurrence is not None

    project, _statuses, blocked = await blocked_column()
    await frozen_tasks(project, blocked)
    response = await client.patch(
        a.g(f"/projects/{project.id}/task-statuses/{blocked.id}"),
        headers=a.headers,
        json={"category": "done"},
    )
    assert response.status_code == 200, response.text
    tasks = await _tasks_by_title(session, project.id)
    assert all(t.completed_at is not None for t in tasks.values())
    assert tasks["Archived"].archived_at is not None
    assert tasks["Trashed"].deleted_at is not None
