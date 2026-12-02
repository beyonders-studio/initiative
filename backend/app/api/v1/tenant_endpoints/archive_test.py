"""One pair of endpoints, every archivable kind.

The kinds are derived from the mixin, so what is worth testing is not each of
the nine in turn but the things that differ: a tool that could not be archived
before this existed, the two non-tools, and what a repeat of the same call does.
"""

from datetime import datetime

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.tools import KINDS
from app.models.platform.guild import CommunityRole
from app.models.tenant.task import TaskStatusCategory
from app.testing import create_file, create_task, create_wiki, emitted


def _targets(capfd, event_type: AuditEventType) -> list[dict]:
    return [line["target"] for line in emitted(capfd, event_type)]


async def test_a_tool_that_could_not_be_archived_before_can_be_now(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Archived, it leaves the live list for the archived one, and goes back."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    wiki = await create_wiki(session, a.initiative, a.user)

    response = await client.post(a.g(f"/archive/wiki/{wiki.id}"), headers=a.headers)
    assert response.status_code == 200
    assert response.json()["archived_at"] is not None

    live = await client.get(a.g("/wikis/"), headers=a.headers)
    assert [g["id"] for g in live.json()["items"]] == []
    archived = await client.get(a.g("/wikis/?archived=true"), headers=a.headers)
    assert [g["id"] for g in archived.json()["items"]] == [wiki.id]

    back = await client.post(a.g(f"/unarchive/wiki/{wiki.id}"), headers=a.headers)
    assert back.status_code == 200
    assert back.json()["archived_at"] is None


async def test_archiving_twice_answers_with_the_stamp_it_has(
    client: AsyncClient, session: AsyncSession, acting_user, capfd
):
    """The second call is a repeat, not a conflict — an archived row is
    read-only, and this is the write that made it so. Unarchiving something
    live is a repeat too. Only the call that changed something is on the
    audit stream."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    file = await create_file(session, a.initiative, a.user)
    capfd.readouterr()

    live = await client.post(a.g(f"/unarchive/file/{file.id}"), headers=a.headers)
    assert live.status_code == 200
    assert live.json()["archived_at"] is None

    first = await client.post(a.g(f"/archive/file/{file.id}"), headers=a.headers)
    assert first.status_code == 200

    again = await client.post(a.g(f"/archive/file/{file.id}"), headers=a.headers)
    assert again.status_code == 200
    assert again.json()["archived_at"] == first.json()["archived_at"]

    lines = [line for line in emitted(capfd) if line["category"] == "content"]
    assert [
        (line["event_type"], line["actor_user_id"], line["guild_id"], line["target"])
        for line in lines
    ] == [("content.archived", a.user.id, a.guild.id, {"type": "file", "id": file.id})]


async def test_archiving_an_initiative_archives_what_is_inside_it(
    client: AsyncClient, session: AsyncSession, acting_user, capfd
):
    """Finished is finished all the way down, and with one stamp, so a list
    filtering live work reads one column and gets the same answer everywhere.
    The shared stamp is what tells the two apart on the way back: a wiki put
    away earlier carries a different one and keeps it. The audit stream names
    the initiative alone, both ways: what went with it is the cascade's."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    wiki = await create_wiki(session, a.initiative, a.user)
    earlier = await create_wiki(session, a.initiative, a.user)
    task = await create_task(session, a.project)
    await client.post(a.g(f"/archive/wiki/{earlier.id}"), headers=a.headers)
    capfd.readouterr()

    response = await client.post(
        a.g(f"/archive/initiative/{a.initiative.id}"), headers=a.headers
    )
    assert response.status_code == 200
    stamp = response.json()["archived_at"]
    initiative = {"type": "initiative", "id": a.initiative.id}
    assert _targets(capfd, AuditEventType.CONTENT_ARCHIVED) == [initiative]

    for row in (a.project, wiki, task):
        await session.refresh(row)
        assert row.archived_at is not None
    # One stamp, shared — including the one the endpoint answered with.
    assert a.project.archived_at == wiki.archived_at == task.archived_at
    assert a.project.archived_at == datetime.fromisoformat(stamp)

    await client.post(
        a.g(f"/unarchive/initiative/{a.initiative.id}"), headers=a.headers
    )
    assert _targets(capfd, AuditEventType.CONTENT_UNARCHIVED) == [initiative]
    for row in (a.initiative, a.project, earlier):
        await session.refresh(row)
    assert a.initiative.archived_at is None
    assert a.project.archived_at is None
    assert earlier.archived_at is not None


async def test_a_task_cannot_be_taken_out_from_under_an_archived_project(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Otherwise it is live inside a finished thing — and a live row is not
    asked about its ancestry again, so it could then be moved or deleted out.
    The way out is the parent, and it still works — the cascade clears the
    parent before the children, which is the order the guard requires."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project)

    await client.post(a.g(f"/archive/project/{a.project.id}"), headers=a.headers)
    response = await client.post(a.g(f"/unarchive/task/{task.id}"), headers=a.headers)

    assert response.status_code == 409
    assert response.json()["detail"] == "PARENT_IS_FROZEN"
    await session.refresh(task)
    assert task.archived_at is not None

    # One that is not there is refused as a task, not as its project.
    missing = await client.post(
        a.g(f"/unarchive/task/{task.id + 1000}"), headers=a.headers
    )
    assert missing.status_code == 404
    assert missing.json() == KINDS["task"].not_found().body

    back = await client.post(
        a.g(f"/unarchive/project/{a.project.id}"), headers=a.headers
    )
    assert back.status_code == 200
    await session.refresh(task)
    assert task.archived_at is None


async def test_archiving_a_projects_done_tasks_archives_each_as_archiving_it_would(
    client: AsyncClient, session: AsyncSession, acting_user, capfd
):
    """One stamp for the batch, the live work left alone, and each task taken
    back out on its own through the same route as any other. Each task is an
    entry of its own on the audit stream."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    first = await create_task(
        session, a.project, status_category=TaskStatusCategory.done
    )
    second = await create_task(
        session, a.project, status_category=TaskStatusCategory.done
    )
    live = await create_task(session, a.project)
    capfd.readouterr()

    response = await client.post(
        a.g("/tasks/archive-done"),
        params={"project_id": a.project.id},
        headers=a.headers,
    )

    assert response.json() == {"archived_count": 2}
    assert sorted(
        t["id"] for t in _targets(capfd, AuditEventType.CONTENT_ARCHIVED)
    ) == sorted([first.id, second.id])
    for task in (first, second, live):
        await session.refresh(task)
    assert first.archived_at is not None
    assert first.archived_at == second.archived_at
    assert live.archived_at is None

    back = await client.post(a.g(f"/unarchive/task/{first.id}"), headers=a.headers)
    assert back.status_code == 200
    await session.refresh(first)
    await session.refresh(second)
    assert first.archived_at is None
    assert second.archived_at is not None


async def test_a_bulk_archive_takes_each_or_none_and_each_comes_back(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Many of one kind under one stamp, refused whole when any one is not
    there to archive. Taking them back out brings each back with what its own
    archiving took, whichever archiving that was."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    first, second, earlier = [await create_task(session, a.project) for _ in range(3)]
    await client.post(a.g(f"/archive/task/{earlier.id}"), headers=a.headers)

    missing = await client.post(
        a.g("/archive/task/bulk"),
        json={"entity_ids": [first.id, first.id + 1000]},
        headers=a.headers,
    )
    assert missing.status_code == 404
    assert missing.json() == KINDS["task"].not_found().body
    await session.refresh(first)
    assert first.archived_at is None

    response = await client.post(
        a.g("/archive/task/bulk"),
        json={"entity_ids": [first.id, second.id, earlier.id]},
        headers=a.headers,
    )
    assert response.json() == {"updated_count": 3}
    for task in (first, second, earlier):
        await session.refresh(task)
    assert first.archived_at is not None
    assert first.archived_at == second.archived_at != earlier.archived_at

    back = await client.post(
        a.g("/unarchive/task/bulk"),
        json={"entity_ids": [first.id, earlier.id]},
        headers=a.headers,
    )
    assert back.json() == {"updated_count": 2}
    for task in (first, second, earlier):
        await session.refresh(task)
    assert first.archived_at is None
    assert earlier.archived_at is None
    assert second.archived_at is not None
