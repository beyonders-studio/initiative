"""One change, or one delete, for many things of one kind.

Each row is the kind's single route over again, so what is worth testing is
what the bulk form adds: every row or none, the cap, the body held to the
kind's own update, and the callers it serves (a person, an installed plug-in,
a tool plug-in's kinds).
"""

from typing import Any

from httpx2 import AsyncClient
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import (
    CommonMessages,
    KindMessages,
    PluginMessages,
    TaskMessages,
)
from app.db.soft_delete_filter import select_including_deleted
from app.models.platform.guild import CommunityRole
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.task import Task, TaskPriority, TaskStatusCategory
from app.schemas.kinds import BULK_IDS_MAX
from app.testing import (
    COUNTERS_UID,
    create_file,
    create_project,
    create_resource_grant,
    create_task,
    create_task_status,
    guild_url,
    install_tool_plugin,
    route_session_to_guild,
)
from app.testing.plugin_clients import (
    install_headers,
    install_plugin,
    lift_person_and_guild_ids,
)

COUNTER = f"counter.{COUNTERS_UID.lower()}"
GROUP = f"counter_group.{COUNTERS_UID.lower()}"


async def _tasks(session: AsyncSession, guild_id: int, ids: list[int]) -> list[Task]:
    """The tasks as the database holds them now, trashed ones included."""
    await route_session_to_guild(session, guild_id)
    rows = await session.exec(
        select_including_deleted(Task)
        .where(col(Task.id).in_(ids))
        .execution_options(populate_existing=True)
    )
    found = {task.id: task for task in rows.all()}
    return [found[i] for i in ids]


async def test_one_change_reaches_every_task_named_or_none_of_them(
    client: AsyncClient, session: AsyncSession, acting_user
) -> None:
    """Every task named takes the change, each checked as its own ``PATCH``
    checks it. One the caller may only read refuses the request, and so does
    a column that is not every task's project's: nothing changes. ``changes``
    is held to the task's update, an unknown kind is not found, more than the
    cap is refused, and so is a document's body, which a live room saves
    outside the request's transaction."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    other = await create_project(session, a.initiative, a.user, name="Other")
    theirs = await create_project(session, a.initiative, b.user, name="Theirs")
    await create_resource_grant(session, theirs, all_initiative_members=True)
    first = await create_task(session, a.project, title="First")
    second = await create_task(session, a.project, title="Second")
    elsewhere = await create_task(session, other, title="Elsewhere")
    read_only = await create_task(session, theirs, title="Read only")
    done = await create_task_status(
        session, a.project, name="Shipped", category=TaskStatusCategory.done
    )
    untouched = (elsewhere.priority, elsewhere.task_status_id)
    url = a.g("/edit/task/bulk")

    async def edit(ids: list[int], changes: dict[str, Any], kind: str = "task"):
        return await client.post(
            a.g(f"/edit/{kind}/bulk"),
            headers=a.headers,
            json={"entity_ids": ids, "changes": changes},
        )

    response = await edit([first.id, second.id, first.id], {"priority": "high"})
    assert response.status_code == 200, response.text
    assert response.json() == {"updated_count": 2}
    tasks = await _tasks(session, a.guild.id, [first.id, second.id, elsewhere.id])
    assert [t.priority for t in tasks] == [
        TaskPriority.high,
        TaskPriority.high,
        untouched[0],
    ]

    refused = await edit([first.id, read_only.id], {"priority": "low"})
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == KindMessages.WRITE_ACCESS_REQUIRED
    across = await edit([first.id, elsewhere.id], {"task_status_id": done.id})
    assert across.status_code == 400, across.text
    assert across.json()["detail"] == TaskMessages.STATUS_NOT_FOUND
    first_now, elsewhere_now = await _tasks(
        session, a.guild.id, [first.id, elsewhere.id]
    )
    assert first_now.priority == TaskPriority.high
    assert first_now.task_status_id != done.id
    assert elsewhere_now.task_status_id == untouched[1]

    malformed = await edit([first.id], {"priority": "whenever"})
    assert malformed.status_code == 422, malformed.text
    assert malformed.json()["detail"][0]["loc"] == ["body", "changes", "priority"]
    unknown = await edit([first.id], {}, kind="nothing")
    assert unknown.status_code == 404, unknown.text
    capped = await client.post(
        url,
        headers=a.headers,
        json={
            "entity_ids": list(range(1, BULK_IDS_MAX + 2)),
            "changes": {"priority": "low"},
        },
    )
    assert capped.status_code == 422, capped.text

    doc = await create_file(session, a.initiative, a.user, name="Doc")
    body = {"root": {"type": "root", "children": []}}
    for changes in ({"content": body}, {"content": body, "name": "Renamed"}):
        bodied = await edit([doc.id], changes, kind="file")
        assert bodied.status_code == 400, bodied.text
        assert bodied.json()["detail"] == CommonMessages.CONTENT_ONE_AT_A_TIME
    renamed = await edit([doc.id], {"name": "Renamed"}, kind="file")
    assert renamed.status_code == 200, renamed.text


async def test_many_go_to_the_trash_together_or_none_do(
    client: AsyncClient, session: AsyncSession, acting_user
) -> None:
    """Every task named goes to the trash, as its own delete puts it there. A
    project the caller may write but does not own refuses a delete of
    projects, and the one they own stays where it is."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    first = await create_task(session, a.project, title="First")
    second = await create_task(session, a.project, title="Second")
    shared = await create_project(session, a.initiative, b.user, name="Shared")
    await create_resource_grant(
        session, shared, user=a.user, level=ResourceAccessLevel.write
    )

    response = await client.post(
        a.g("/delete/task/bulk"),
        headers=a.headers,
        json={"entity_ids": [first.id, second.id]},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"updated_count": 2}
    tasks = await _tasks(session, a.guild.id, [first.id, second.id])
    assert all(t.deleted_at is not None for t in tasks)

    refused = await client.post(
        a.g("/delete/project/bulk"),
        headers=a.headers,
        json={"entity_ids": [a.project.id, shared.id]},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == KindMessages.OWNER_REQUIRED
    kept = await client.get(a.g(f"/projects/{a.project.id}"), headers=a.headers)
    assert kept.status_code == 200, kept.text


async def test_an_installed_plugin_edits_under_its_write_scope_and_deletes_nothing(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
) -> None:
    """An install edits tasks it may write under the projects write scope,
    naming people by its own references, and is refused without the scope. It
    deletes nothing, a collection included: it archives instead."""
    await lift_person_and_guild_ids(session)
    write = ["projects:read", "projects:write", "members:read"]
    installed = await install_plugin(session, acting_user, role_session, granted=write)
    seat = installed.seat
    project = await create_project(session, installed.placed, seat.user, name="P")
    await create_resource_grant(
        session,
        project,
        all_initiative_members=True,
        level=ResourceAccessLevel.write,
    )
    first = await create_task(session, project, title="First")
    second = await create_task(session, project, title="Second")
    headers = install_headers(installed, write)
    gid = installed.guild.id
    read = await client.get(guild_url(gid, f"/projects/{project.id}"), headers=headers)
    assert read.status_code == 200, read.text
    seat_ref = read.json()["owner_id"]
    ids = [first.id, second.id]

    edited = await client.post(
        guild_url(gid, "/edit/task/bulk"),
        headers=headers,
        json={"entity_ids": ids, "changes": {"assignee_ids": [seat_ref]}},
    )
    assert edited.status_code == 200, edited.text
    for task in await _tasks(session, gid, ids):
        await session.refresh(task, ["assignees"])
        assert [u.id for u in task.assignees] == [seat.user.id]

    unscoped = await client.post(
        guild_url(gid, "/edit/task/bulk"),
        headers=install_headers(installed, ["projects:read"]),
        json={"entity_ids": ids, "changes": {"priority": "low"}},
    )
    assert unscoped.status_code == 403, unscoped.text
    assert unscoped.json()["detail"] == PluginMessages.SCOPE_REQUIRED
    for kind, named in (("collection", [1]), ("task", ids)):
        refused = await client.post(
            guild_url(gid, f"/delete/{kind}/bulk"),
            headers=install_headers(installed, [*write, "files:write"]),
            json={"entity_ids": named},
        )
        assert refused.status_code == 401, (kind, refused.text)
    assert all(t.deleted_at is None for t in await _tasks(session, gid, ids))


async def test_a_tool_plugins_rows_are_edited_and_deleted_as_one_at_a_time(
    client: AsyncClient, session: AsyncSession, acting_user
) -> None:
    """A tool plug-in's kind takes the change its own ``PATCH`` takes, held to
    its declaration, and goes to the trash as its own delete puts it."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    seat = await acting_user(guild=a.guild, guild_role=CommunityRole.superadmin)
    await install_tool_plugin(client, session, seat)

    async def made(path: str, body: dict[str, Any]) -> int:
        response = await client.post(
            a.g(f"/plugin-tools/{path}"), headers=a.headers, json=body
        )
        assert response.status_code == 201, (path, response.text)
        return response.json()["id"]

    group = await made(f"{GROUP}/", {"initiative_id": a.initiative.id, "name": "G"})
    ids = [
        await made(f"{COUNTER}/", {"parent_id": group, "name": name})
        for name in ("HP", "MP")
    ]

    edited = await client.post(
        a.g(f"/edit/{COUNTER}/bulk"),
        headers=a.headers,
        json={"entity_ids": ids, "changes": {"name": "Spent"}},
    )
    assert edited.status_code == 200, edited.text
    for row_id in ids:
        read = await client.get(
            a.g(f"/plugin-tools/{COUNTER}/{row_id}"), headers=a.headers
        )
        assert read.json()["name"] == "Spent"
    undeclared = await client.post(
        a.g(f"/edit/{COUNTER}/bulk"),
        headers=a.headers,
        json={"entity_ids": ids, "changes": {"fields": {"nope": 1}}},
    )
    assert undeclared.status_code == 422, undeclared.text

    deleted = await client.post(
        a.g(f"/delete/{COUNTER}/bulk"), headers=a.headers, json={"entity_ids": ids}
    )
    assert deleted.status_code == 200, deleted.text
    gone = await client.get(a.g(f"/plugin-tools/{COUNTER}/{ids[0]}"), headers=a.headers)
    assert gone.status_code == 404, gone.text
