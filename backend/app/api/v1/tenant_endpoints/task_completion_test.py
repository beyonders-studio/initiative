"""Integration tests for the ``completed_at`` invariant.

A task carries a completion timestamp exactly when its status sits in the
``done`` category. These cover every endpoint that can move a task across that
boundary — including recategorising a status, which flips done-ness for a whole
column without writing a single task row.

The rule's unresolved-status case is unit-tested in
``app/services/tenant/task_completion_test.py``.
"""

import json

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import TaskMessages
from app.models.platform.guild import CommunityRole
from app.models.platform.notification import Notification, NotificationType
from app.models.tenant.project import Project
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.task import TaskStatus, TaskStatusCategory
from app.services.tenant import task_statuses as task_statuses_service
from app.testing import Actor, create_resource_grant, drain_notices
from app.testing.factories import create_project


async def _statuses(
    session: AsyncSession, project: Project
) -> dict[TaskStatusCategory, TaskStatus]:
    """``{category: status}`` for the project's seeded default statuses."""
    await task_statuses_service.ensure_default_statuses(
        session, project.id, locale="en"
    )
    statuses = await task_statuses_service.list_statuses(session, project.id)
    await session.commit()
    return {s.category: s for s in statuses}


async def _create_task(
    client: AsyncClient, a: Actor, *, status_id: int, title: str = "Task"
) -> dict:
    response = await client.post(
        a.g("/tasks"),
        headers=a.headers,
        json={"project_id": a.project.id, "title": title, "task_status_id": status_id},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _get_task(client: AsyncClient, a: Actor, task_id: int) -> dict:
    response = await client.get(a.g(f"/tasks/{task_id}"), headers=a.headers)
    assert response.status_code == 200, response.text
    return response.json()


async def _set_status(
    client: AsyncClient, a: Actor, task_id: int, status_id: int
) -> dict:
    response = await client.patch(
        a.g(f"/tasks/{task_id}"),
        headers=a.headers,
        json={"task_status_id": status_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_task_is_complete_exactly_while_its_status_is_done(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Created into a status, the task keeps it; moving into done stamps it,
    and reopening it un-completes it so the timestamp does not linger. Moving
    between done statuses keeps the original time; a drag on the board (the
    reorder endpoint carries a status per item) stamps and clears it. A move
    to another project lands in its open default status and clears it; a
    duplicate keeps the source's status and so its stamp. Recategorising a
    column stamps or reopens its tasks without touching other columns."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    statuses = await _statuses(session, a.project)
    done, todo = statuses[TaskStatusCategory.done], statuses[TaskStatusCategory.todo]

    finished = await _create_task(client, a, status_id=done.id)
    assert finished["task_status_id"] == done.id
    assert finished["completed_at"] is not None
    task = await _create_task(client, a, status_id=todo.id)
    assert task["completed_at"] is None
    updated = await _set_status(client, a, task["id"], done.id)
    assert updated["completed_at"] is not None
    reopened = await _set_status(
        client, a, task["id"], statuses[TaskStatusCategory.in_progress].id
    )
    assert reopened["completed_at"] is None

    shipped = await client.post(
        a.g(f"/projects/{a.project.id}/task-statuses"),
        headers=a.headers,
        json={"name": "Shipped", "category": "done"},
    )
    assert shipped.status_code == 201, shipped.text
    updated = await _set_status(client, a, finished["id"], shipped.json()["id"])
    assert updated["completed_at"] == finished["completed_at"]

    dragged = await _create_task(client, a, status_id=todo.id)
    for category, completed in (
        (TaskStatusCategory.done, True),
        (TaskStatusCategory.todo, False),
    ):
        response = await client.post(
            a.g("/tasks/reorder"),
            headers=a.headers,
            json={
                "project_id": a.project.id,
                "items": [
                    {
                        "id": dragged["id"],
                        "task_status_id": statuses[category].id,
                        "position": 0,
                    }
                ],
            },
        )
        assert response.status_code == 200, response.text
        stamped = (await _get_task(client, a, dragged["id"]))["completed_at"]
        assert (stamped is not None) is completed

    target = await create_project(session, a.initiative, a.user, name="Target")
    await _statuses(session, target)
    leaving = await _create_task(client, a, status_id=done.id)
    assert leaving["completed_at"] is not None
    response = await client.post(
        a.g(f"/tasks/{leaving['id']}/move"),
        headers=a.headers,
        json={"target_project_id": target.id},
    )
    assert response.status_code == 200, response.text
    assert response.json()["completed_at"] is None

    copied = await _create_task(client, a, status_id=done.id)
    response = await client.post(
        a.g(f"/tasks/{copied['id']}/duplicate"), headers=a.headers, json={}
    )
    assert response.status_code == 201, response.text
    assert response.json()["completed_at"] is not None

    # Flipping the Done column reopens what is in it and leaves Shipped alone.
    untouched = await _create_task(
        client, a, status_id=shipped.json()["id"], title="Shipped task"
    )
    flipped = await _create_task(client, a, status_id=done.id, title="Done task")
    response = await client.patch(
        a.g(f"/projects/{a.project.id}/task-statuses/{done.id}"),
        headers=a.headers,
        json={"category": "todo"},
    )
    assert response.status_code == 200, response.text
    assert (await _get_task(client, a, flipped["id"]))["completed_at"] is None
    assert (await _get_task(client, a, untouched["id"]))["completed_at"] == untouched[
        "completed_at"
    ]

    waiting = await _create_task(client, a, status_id=todo.id)
    assert waiting["completed_at"] is None
    response = await client.patch(
        a.g(f"/projects/{a.project.id}/task-statuses/{todo.id}"),
        headers=a.headers,
        json={"category": "done"},
    )
    assert response.status_code == 200, response.text
    assert (await _get_task(client, a, waiting["id"]))["completed_at"] is not None


async def test_a_task_waiting_on_an_approval_stays_out_of_done(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """However a task would reach done, a drag or its column turned done, one
    waiting on an approval stays out. Its duplicate asks the same people,
    unanswered and asked by whoever copied it, and a duplicate that is done
    asks nobody; the next task of its series asks them too, as they were
    asked before. Each tells them, since each waits on them."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    approver, copier = [
        await acting_user(
            guild_role=CommunityRole.member,
            guild=a.guild,
            initiative=a.initiative,
            initiative_role="member",
        )
        for _ in range(2)
    ]
    await create_resource_grant(session, a.project, user=approver.user)
    await create_resource_grant(
        session, a.project, user=copier.user, level=ResourceAccessLevel.write
    )
    statuses = await _statuses(session, a.project)
    done, todo = statuses[TaskStatusCategory.done], statuses[TaskStatusCategory.todo]
    created = await client.post(
        a.g("/tasks"),
        headers=a.headers,
        json={
            "project_id": a.project.id,
            "title": "Waits",
            "task_status_id": todo.id,
            "approver_ids": [approver.user.id],
            "due_date": "2026-12-01T09:00:00Z",
            "recurrence": "RRULE:FREQ=WEEKLY",
        },
    )
    assert created.status_code == 201, created.text
    task = created.json()

    dragged = await client.post(
        a.g("/tasks/reorder"),
        headers=a.headers,
        json={
            "project_id": a.project.id,
            "items": [{"id": task["id"], "task_status_id": done.id, "position": 0}],
        },
    )
    turned = await client.patch(
        a.g(f"/projects/{a.project.id}/task-statuses/{todo.id}"),
        headers=a.headers,
        json={"category": "done"},
    )
    for refused in (dragged, turned):
        assert refused.status_code == 409, refused.text
        assert refused.json()["code"] == TaskMessages.AWAITING_APPROVAL
    assert (await _get_task(client, a, task["id"]))["completed_at"] is None

    copy = await client.post(
        a.g(f"/tasks/{task['id']}/duplicate"), headers=copier.headers, json={}
    )
    assert copy.status_code == 201, copy.text
    [copied] = copy.json()["approvals"]
    assert (copied["approver"]["id"], copied["answer"]) == (approver.user.id, None)
    assert copied["created_by"] == copier.user.id

    async def told() -> int:
        await drain_notices()
        notices = await session.exec(
            select(Notification.id).where(
                Notification.user_id == approver.user.id,
                Notification.type == NotificationType.task_approval_requested,
            )
        )
        return len(notices.all())

    assert await told() == 2

    answered = await client.put(
        a.g(f"/tasks/{task['id']}/approval"),
        headers=approver.headers,
        json={"answer": "approved"},
    )
    assert answered.status_code == 200, answered.text
    finished = await _set_status(client, a, task["id"], done.id)
    assert finished["completed_at"] is not None
    listing = await client.get(
        a.g("/tasks"),
        params={
            "conditions": json.dumps(
                [{"field": "project_id", "op": "eq", "value": a.project.id}]
            )
        },
        headers=a.headers,
    )
    [following] = [
        t
        for t in listing.json()["items"]
        if t["id"] not in {task["id"], copy.json()["id"]}
    ]
    [asked_again] = following["approvals"]
    assert (asked_again["answer"], asked_again["created_by"]) == (None, a.user.id)
    assert await told() == 3

    done_copy = await client.post(
        a.g(f"/tasks/{task['id']}/duplicate"), headers=a.headers, json={}
    )
    assert done_copy.status_code == 201, done_copy.text
    assert done_copy.json()["approvals"] == []


async def test_an_archived_task_waiting_on_an_approval_moves_with_its_column(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """An archived task holds its column back from done no more than a trashed
    one does: frozen, it moves with the column, waiting on an approval or not."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    approver = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await create_resource_grant(session, a.project, user=approver.user)
    todo = (await _statuses(session, a.project))[TaskStatusCategory.todo]
    created = await client.post(
        a.g("/tasks"),
        headers=a.headers,
        json={
            "project_id": a.project.id,
            "title": "Shelved",
            "task_status_id": todo.id,
            "approver_ids": [approver.user.id],
        },
    )
    assert created.status_code == 201, created.text
    archived = await client.post(
        a.g(f"/archive/task/{created.json()['id']}"), headers=a.headers
    )
    assert archived.status_code == 200, archived.text

    turned = await client.patch(
        a.g(f"/projects/{a.project.id}/task-statuses/{todo.id}"),
        headers=a.headers,
        json={"category": "done"},
    )
    assert turned.status_code == 200, turned.text
