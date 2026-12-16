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
from app.testing import create_file, create_task, create_wiki, emitted, refusal_body


def _targets(capfd, event_type: AuditEventType) -> list[dict]:
    return [line["target"] for line in emitted(capfd, event_type)]


async def test_archiving_puts_a_row_away_and_takes_it_back_out(
    client: AsyncClient, session: AsyncSession, acting_user, capfd
):
    """A tool that could not be archived before this existed leaves the live
    list for the archived one, and goes back. Archiving twice answers with the
    stamp it has: the second call is a repeat, not a conflict — an archived
    row is read-only, and this is the write that made it so — and unarchiving
    something live is a repeat too; only the call that changed something is
    on the audit stream.

    A task cannot be taken out from under an archived project: otherwise it
    is live inside a finished thing, and a live row is not asked about its
    ancestry again. The way out is the parent, and it still works — the
    cascade clears the parent before the children. Archiving a project's done
    tasks is one stamp for the batch, the live work left alone, each task an
    entry of its own on the audit stream and taken back out on its own. A
    bulk archive takes many of one kind under one stamp, refused whole when
    any one is not there; taking them back out brings each back with what its
    own archiving took, whichever archiving that was."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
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

    task = await create_task(session, a.project)
    await client.post(a.g(f"/archive/project/{a.project.id}"), headers=a.headers)
    response = await client.post(a.g(f"/unarchive/task/{task.id}"), headers=a.headers)
    assert response.status_code == 409
    assert response.json()["code"] == "PARENT_IS_FROZEN"
    await session.refresh(task)
    assert task.archived_at is not None
    # One that is not there is refused as a task, not as its project.
    missing = await client.post(
        a.g(f"/unarchive/task/{task.id + 1000}"), headers=a.headers
    )
    assert missing.status_code == 404
    assert missing.json() == refusal_body(KINDS["task"].not_found())
    back = await client.post(
        a.g(f"/unarchive/project/{a.project.id}"), headers=a.headers
    )
    assert back.status_code == 200
    await session.refresh(task)
    assert task.archived_at is None

    done_one = await create_task(
        session, a.project, status_category=TaskStatusCategory.done
    )
    done_two = await create_task(
        session, a.project, status_category=TaskStatusCategory.done
    )
    capfd.readouterr()
    response = await client.post(
        a.g("/tasks/archive-done"),
        params={"project_id": a.project.id},
        headers=a.headers,
    )
    assert response.json() == {"archived_count": 2}
    assert sorted(
        t["id"] for t in _targets(capfd, AuditEventType.CONTENT_ARCHIVED)
    ) == sorted([done_one.id, done_two.id])
    for row in (done_one, done_two, task):
        await session.refresh(row)
    assert done_one.archived_at is not None
    assert done_one.archived_at == done_two.archived_at
    assert task.archived_at is None
    back = await client.post(a.g(f"/unarchive/task/{done_one.id}"), headers=a.headers)
    assert back.status_code == 200
    await session.refresh(done_one)
    await session.refresh(done_two)
    assert done_one.archived_at is None
    assert done_two.archived_at is not None

    one, two, earlier = [await create_task(session, a.project) for _ in range(3)]
    await client.post(a.g(f"/archive/task/{earlier.id}"), headers=a.headers)
    missing = await client.post(
        a.g("/archive/task/bulk"),
        json={"entity_ids": [one.id, one.id + 1000]},
        headers=a.headers,
    )
    assert missing.status_code == 404
    assert missing.json() == refusal_body(KINDS["task"].not_found())
    await session.refresh(one)
    assert one.archived_at is None
    response = await client.post(
        a.g("/archive/task/bulk"),
        json={"entity_ids": [one.id, two.id, earlier.id]},
        headers=a.headers,
    )
    assert response.json() == {"updated_count": 3}
    for row in (one, two, earlier):
        await session.refresh(row)
    assert one.archived_at is not None
    assert one.archived_at == two.archived_at != earlier.archived_at
    back = await client.post(
        a.g("/unarchive/task/bulk"),
        json={"entity_ids": [one.id, earlier.id]},
        headers=a.headers,
    )
    assert back.json() == {"updated_count": 2}
    for row in (one, two, earlier):
        await session.refresh(row)
    assert one.archived_at is None
    assert earlier.archived_at is None
    assert two.archived_at is not None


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
