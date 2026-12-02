"""A project's task types: the four it starts with, in its maker's language,
and adding, changing, ordering and deleting them."""

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.task_types import MAX_TASK_TYPES
from app.db.soft_delete_filter import select_including_deleted
from app.models.platform.guild import CommunityRole
from app.models.tenant.task import Task, TaskType
from app.models.tenant.tool_layout import ToolLayout
from app.services.tenant import task_types as task_types_service
from app.services.tenant.soft_delete import soft_delete_entity
from app.testing import guild_of, route_session_to_guild
from app.testing.factories import create_project, create_task

_PAGE = {"main": [{"type": "comments"}]}


def _types_url(a, project_id: int) -> str:
    return a.g(f"/projects/{project_id}/task-types/")


async def _types(session: AsyncSession, project) -> list[TaskType]:
    await route_session_to_guild(session, guild_of(project))
    return await task_types_service.ensure_default_types(
        session, project.id, locale="en"
    )


async def _speaks(session: AsyncSession, user, locale: str) -> None:
    user.locale = locale
    session.add(user)
    await session.commit()


async def test_a_new_project_starts_with_four_types_in_its_makers_language(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A language the app does not speak starts in English."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)

    async def create(locale: str) -> dict:
        await _speaks(session, a.user, locale)
        created = await client.post(
            a.g("/projects/"),
            json={"name": "Umzug", "initiative_id": a.initiative.id},
            headers=a.headers,
        )
        assert created.status_code == 201, created.text
        return created.json()

    body = await create("de")
    assert [t["name"] for t in body["task_types"]] == [
        "Aufgabe",
        "Fehler",
        "Idee",
        "Meilenstein",
    ]
    assert [t["is_default"] for t in body["task_types"]] == [True, False, False, False]
    assert [t["layout_preset"] for t in body["task_types"]] == [
        "plain",
        "fix",
        "discussion",
        "dates",
    ]
    assert [s["name"] for s in body["task_statuses"]] == [
        "Zu erledigen",
        "In Arbeit",
        "Erledigt",
    ]
    # Its Bug starts a task with an outline, in the same language.
    starts = [t["starting_values"] for t in body["task_types"]]
    assert starts[1]["description"].startswith("**Was ist passiert?**")
    assert [starts[0], *starts[2:]] == [None, None, None]

    body = await create("xx")
    assert [t["name"] for t in body["task_types"]] == [
        "Task",
        "Bug",
        "Idea",
        "Milestone",
    ]


async def test_a_projects_types_are_added_changed_ordered_and_deleted(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Adding a type puts it at the end, refuses a name taken in any case, a
    reader and a full project; one started from another takes its look and
    its page. Its colour may be a preset's name, or none. Making a type the default unmarks the old one, a reorder takes
    the order given, and a delete moves every task of the type (trashed ones
    too) to its fallback, takes its page, hands on the default, and keeps the
    last type. A fallback must differ from the type deleted, and another
    project's type is not found."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )

    async def new_project():
        project = await create_project(session, a.initiative, a.user)
        types = await _types(session, project)
        await session.commit()
        return project, types

    async def listed(project) -> list[dict]:
        return (await client.get(_types_url(a, project.id), headers=a.headers)).json()

    async def delete(project, task_type, body: dict):
        return await client.request(
            "DELETE",
            a.g(f"/projects/{project.id}/task-types/{task_type.id}"),
            json=body,
            headers=a.headers,
        )

    types = await _types(session, a.project)
    await session.commit()
    response = await client.post(
        _types_url(a, a.project.id),
        json={"name": "Chore", "icon": "repeat", "layout_preset": "repeat"},
        headers=a.headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["name"], body["position"], body["is_default"]) == ("Chore", 4, False)
    assert (body["icon"], body["layout_preset"]) == ("repeat", "repeat")
    chore = a.g(f"/projects/{a.project.id}/task-types/{body['id']}")
    for color, kept in (("lime", "lime"), ("", None)):
        recolored = await client.patch(chore, json={"color": color}, headers=a.headers)
        assert recolored.json()["color"] == kept
    taken = await client.post(
        _types_url(a, a.project.id), json={"name": " bug "}, headers=a.headers
    )
    assert taken.status_code == 409
    assert taken.json()["detail"] == "TASK_TYPE_NAME_TAKEN"

    own_bug = next(t for t in types if t.name == "Bug")
    saved = await client.put(
        a.g(f"/layouts/?tool=project&tool_id={a.project.id}"),
        json={"kind": "task", "task_type_id": own_bug.id, "definition": _PAGE},
        headers=a.headers,
    )
    assert saved.status_code == 200, saved.text
    response = await client.post(
        _types_url(a, a.project.id),
        json={"name": "Crash", "start_from_type_id": own_bug.id},
        headers=a.headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["icon"], body["color"], body["layout_preset"]) == (
        own_bug.icon,
        own_bug.color,
        "fix",
    )
    page = (
        await session.exec(
            select(ToolLayout).where(ToolLayout.task_type_id == body["id"])
        )
    ).one()
    assert page.definition == _PAGE

    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    response = await client.post(
        _types_url(reader, a.project.id),
        json={"name": "Errand"},
        headers=reader.headers,
    )
    assert response.status_code in (403, 404)

    full, types = await new_project()
    for index in range(MAX_TASK_TYPES - len(types)):
        session.add(TaskType(project_id=full.id, name=f"Kind {index}"))
    await session.commit()
    response = await client.post(
        _types_url(a, full.id), json={"name": "One more"}, headers=a.headers
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "TASK_TYPE_LIMIT_REACHED"

    project, types = await new_project()
    idea = next(t for t in types if t.name == "Idea")
    response = await client.patch(
        a.g(f"/projects/{project.id}/task-types/{idea.id}"),
        json={"is_default": True, "name": "Thought"},
        headers=a.headers,
    )
    assert response.status_code == 200, response.text
    assert [(t["name"], t["is_default"]) for t in await listed(project)] == [
        ("Task", False),
        ("Bug", False),
        ("Thought", True),
        ("Milestone", False),
    ]

    project, (task, _bug, _idea, milestone) = await new_project()
    response = await client.post(
        a.g(f"/projects/{project.id}/task-types/reorder"),
        json={
            "items": [
                {"id": milestone.id, "position": 0},
                {"id": task.id, "position": 1},
            ]
        },
        headers=a.headers,
    )
    assert response.status_code == 200, response.text
    assert [t["name"] for t in response.json()] == [
        "Milestone",
        "Task",
        "Bug",
        "Idea",
    ]

    project, (_task_type, bug, idea, _) = await new_project()
    live = await create_task(session, project, task_type_id=bug.id)
    trashed = await create_task(session, project, task_type_id=bug.id)
    await soft_delete_entity(
        session, trashed, deleted_by_user_id=a.user.id, retention_days=None
    )
    session.add(
        ToolLayout(
            initiative_id=a.initiative.id,
            tool="project",
            tool_id=project.id,
            kind="task",
            task_type_id=bug.id,
            definition=_PAGE,
        )
    )
    await session.commit()
    response = await delete(project, bug, {"fallback_type_id": idea.id})
    assert response.status_code == 204, response.text
    await route_session_to_guild(session, guild_of(project))
    moved = (
        await session.exec(
            select_including_deleted(Task.id, Task.task_type_id).where(
                Task.id.in_([live.id, trashed.id])
            )
        )
    ).all()
    assert {row[1] for row in moved} == {idea.id}
    assert (
        await session.exec(select(ToolLayout).where(ToolLayout.task_type_id == bug.id))
    ).first() is None
    remaining = [
        t.name for t in await task_types_service.list_types(session, project.id)
    ]
    assert remaining == ["Task", "Idea", "Milestone"]

    project, (task_type, bug, _, _) = await new_project()
    await create_task(session, project, task_type_id=task_type.id)
    await session.commit()
    response = await delete(project, task_type, {"fallback_type_id": bug.id})
    assert response.status_code == 204, response.text
    assert [
        (t["name"], t["is_default"], t["position"]) for t in await listed(project)
    ] == [
        ("Bug", True, 0),
        ("Idea", False, 1),
        ("Milestone", False, 2),
    ]

    project, types = await new_project()
    for extra in types[1:]:
        await session.delete(extra)
    await session.commit()
    response = await delete(project, types[0], {})
    assert response.status_code == 400
    assert response.json()["detail"] == "TASK_TYPE_CANNOT_REMOVE_LAST"

    # A type being deleted cannot take its own tasks, and a type of the project
    # just used is not one of a.project's.
    response = await delete(a.project, own_bug, {"fallback_type_id": own_bug.id})
    assert response.status_code == 400
    assert response.json()["detail"] == "TASK_TYPE_FALLBACK_MUST_DIFFER"
    response = await client.patch(
        a.g(f"/projects/{a.project.id}/task-types/{types[0].id}"),
        json={"name": "Stolen"},
        headers=a.headers,
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "TASK_TYPE_NOT_FOUND"
