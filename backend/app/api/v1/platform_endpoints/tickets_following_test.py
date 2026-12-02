"""Following a filed ticket: the filer's list and view, their answers, what the
team says to them, and being told when the case moves.

The filer's routes read through the operations community's filer role, so
every fixture here provisions it the way choosing the community does.
"""

from __future__ import annotations

import pytest
from sqlmodel import select

from app.core.intake import IntakeStream
from app.core.messages import CommentMessages, TaskMessages, TicketMessages
from app.db import operations_schema
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityRole
from app.models.platform.notice_outbox import NoticeOutboxItem
from app.models.platform.notification import NotificationType
from app.models.tenant.comment import Comment, CommentAudience, said_on
from app.models.tenant.intake import IntakeBinding, IntakeCase
from app.models.tenant.task import Task, TaskAssignee, TaskStatus, TaskStatusCategory
from app.services.platform.intake import CaseFiler, open_case
from app.services.platform.ticket_notices import notify_filers
from app.services.tenant import task_statuses as task_statuses_service
from app.testing import make_operations_community, thread_path

TICKETS = "/api/v1/me/tickets"


async def _statuses(session, project_id: int) -> dict[TaskStatusCategory, int]:
    rows = (
        await session.exec(
            select(TaskStatus).where(TaskStatus.project_id == project_id)
        )
    ).all()
    by_category: dict[TaskStatusCategory, int] = {}
    for row in sorted(rows, key=lambda r: r.position):
        by_category.setdefault(TaskStatusCategory(row.category), int(row.id))
    return by_category


@pytest.fixture
async def desk(session, acting_user):
    """An operations community whose staff work support and feedback, with
    each stream's "waiting on you" and "being worked" statuses named."""
    staff = await acting_user(
        guild_role=CommunityRole.admin, initiative=True, project=True
    )
    guild_id = staff.guild.id
    project_id = staff.project.id

    await make_operations_community(session, guild_id)

    await set_rls_context(session, SystemGuild(guild_id))
    await task_statuses_service.ensure_default_statuses(
        session, project_id, locale="en"
    )
    statuses = await _statuses(session, project_id)
    awaiting = TaskStatus(
        project_id=project_id,
        name="Waiting on requester",
        category=TaskStatusCategory.in_progress,
        position=99,
    )
    session.add(awaiting)
    await session.flush()
    for stream in (IntakeStream.support, IntakeStream.feedback):
        session.add(
            IntakeBinding(
                stream=stream,
                project_id=project_id,
                awaiting_filer_status_id=awaiting.id,
                active_status_id=statuses[TaskStatusCategory.in_progress],
            )
        )
    await session.commit()
    await set_rls_context(session, Unattributed())

    yield {
        "staff": staff,
        "guild_id": guild_id,
        "project_id": project_id,
        "awaiting": int(awaiting.id),
        "active": statuses[TaskStatusCategory.in_progress],
        "done": statuses[TaskStatusCategory.done],
    }
    # Dropping the policies waits on every open reader of those tables.
    await session.rollback()
    await operations_schema.deprovision_operations(guild_id)


@pytest.fixture
def bus_off(monkeypatch):
    """Only this worker's sockets: the cross-process half is additive."""

    async def _unavailable(_channel: str, _payload: str) -> None:
        raise RuntimeError("bus not connected")

    from app.services.platform import notify_bus

    monkeypatch.setattr(notify_bus, "notify", _unavailable)


async def _file(
    user, stream=IntakeStream.support, subject: str | None = "Lost my phone"
) -> int:
    outcome = await open_case(
        stream,
        title=f"Staff title for {subject}",
        filer=CaseFiler(user_id=user.id, subject=subject, words="Help."),
    )
    assert outcome is not None
    return outcome.task_id


async def _say(client, desk, task_id: int, content: str, audience="filer"):
    staff = desk["staff"]
    return await client.post(
        staff.g("/comments/"),
        json={
            "subject_type": "task",
            "subject_id": task_id,
            "content": content,
            "audience": audience,
        },
        headers=staff.headers,
    )


async def _move(session, desk, task_id: int, status_id: int) -> None:
    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    task = (await session.exec(select(Task).where(Task.id == task_id))).one()
    task.task_status_id = status_id
    session.add(task)
    await session.commit()
    await set_rls_context(session, Unattributed())


async def _notices(session, user_id: int, kind: NotificationType) -> list[dict]:
    await set_rls_context(session, Unattributed())
    rows = (
        await session.exec(
            select(NoticeOutboxItem)
            .where(NoticeOutboxItem.user_id == user_id)
            .where(NoticeOutboxItem.type == kind.value)
            .order_by(NoticeOutboxItem.id)
        )
    ).all()
    return [{**row.data, "rollup_key": row.rollup_key} for row in rows]


async def _colleague(session, acting_user, desk, *, shared: bool):
    """A member of the operations community's initiative, with the cases'
    project shared with them or not."""
    from app.models.tenant.resource_grant import ResourceAccessLevel
    from app.testing import create_resource_grant

    staff = desk["staff"]
    colleague = await acting_user(
        guild_role=CommunityRole.member,
        guild=staff.guild,
        initiative=staff.initiative,
        initiative_role="member",
    )
    if shared:
        await create_resource_grant(
            session, staff.project, level=ResourceAccessLevel.write, user=colleague.user
        )
    await set_rls_context(session, Unattributed())
    return colleague


async def _take(client, actor, task_id: int):
    return await client.post(
        actor.g(f"/tasks/{task_id}/case/take"), headers=actor.headers
    )


def _ticket_frames(tab) -> list[dict]:
    return [frame for frame in tab.sent if frame.get("resource") == "tickets"]


async def _offers_cases(client, actor) -> bool:
    response = await client.get(
        "/api/v1/me/notification-preferences", headers=actor.headers
    )
    assert response.status_code == 200, response.text
    return "cases" in {row["category"] for row in response.json()["categories"]}


async def test_a_filer_and_the_team_follow_a_case_until_it_closes(
    client, session, acting_user, desk, account_socket, bus_off, capfd
):
    """The filer lists and reads their own tickets and nobody else's. The team
    reads how a case was filed, and what is said with the requester is read on
    the case, apart from the task's own thread. An answer moves a case that
    waits on the filer; a closed case, or one closed since the page read it,
    takes none. Filing and answering are written down without what was said,
    and the requester's socket hears the conversation move without hearing
    what was said."""
    import json

    from app.core.audit_events import AuditEventType
    from app.services.platform import tickets as tickets_service
    from app.services.platform.intake import add_filer_reply
    from app.testing.audit import emitted
    from app.testing.sockets import settle

    staff = desk["staff"]
    filer = await acting_user("member")
    other = await acting_user("member")
    response = await client.get(TICKETS, headers=filer.headers)
    assert response.status_code == 200
    assert response.json()["items"] == []

    emitted(capfd)
    filed = await client.post(
        TICKETS,
        data={
            "payload": json.dumps(
                {
                    "stream": "support",
                    "type": "account",
                    "subject": "Locked out of my account",
                    "body": "Secret details about my account.",
                }
            )
        },
        headers=other.headers,
    )
    assert filed.status_code == 202, filed.text
    (line,) = emitted(capfd, AuditEventType.TICKET_FILED)
    assert line["actor_user_id"] == other.user.id
    assert line["detail"] == {"stream": "support", "topic": "account", "attachments": 0}
    theirs = (await client.get(TICKETS, headers=other.headers)).json()["items"][0][
        "task_id"
    ]
    emitted(capfd)
    answered = await client.post(
        f"{TICKETS}/{theirs}/replies",
        data={"body": "More secret details."},
        headers=other.headers,
    )
    assert answered.status_code == 201, answered.text
    (line,) = emitted(capfd, AuditEventType.TICKET_REPLIED)
    assert line["target"] == {"type": "task", "id": theirs}
    assert "Secret" not in json.dumps(line)

    mine = await _file(filer.user)
    response = await client.get(TICKETS, headers=filer.headers)
    assert response.status_code == 200, response.text
    (ticket,) = response.json()["items"]
    assert ticket["task_id"] == mine
    assert ticket["subject"] == "Lost my phone"
    assert ticket["state"] == "received"

    # Someone else's ticket reads as missing, and the writer reads the case
    # again rather than trusting the id it was handed.
    for response in (
        await client.get(f"{TICKETS}/{theirs}", headers=filer.headers),
        await client.post(
            f"{TICKETS}/{theirs}/replies", data={"body": "Hi"}, headers=filer.headers
        ),
    ):
        assert response.status_code == 404
        assert response.json()["detail"] == TicketMessages.NOT_FOUND
    taken = await add_filer_reply(
        guild_id=desk["guild_id"],
        task_id=theirs,
        filer=filer.user,
        words="Hello",
        stream=IntakeStream.support,
    )
    assert taken is False
    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    on_theirs = (
        await session.exec(select(Comment.content).where(said_on("task", theirs)))
    ).all()
    assert "Hello" not in on_theirs
    await set_rls_context(session, Unattributed())

    response = await client.get(staff.g(f"/tasks/{mine}/case"), headers=staff.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stream"] == "support"
    assert body["filer"]["id"] == filer.user.id
    assert body["filer_subject"] == "Lost my phone"
    assert body["conversation"] == "open"
    assert body["awaiting_filer_status_id"] == desk["awaiting"]
    assert body["active_status_id"] == desk["active"]

    # The requester's socket says nothing for what the team says among
    # themselves, and names nothing when the team answers them.
    tab = account_socket(filer.user.id)
    assert (await _say(client, desk, mine, "Internal.", "members")).status_code == 201
    await settle()
    assert _ticket_frames(tab) == []
    to_filer = await _say(client, desk, mine, "Try a recovery code.")
    assert to_filer.status_code == 201, to_filer.text
    assert to_filer.json()["audience"] == "filer"
    await settle()
    (frame,) = _ticket_frames(tab)
    assert frame["ids"] == {}
    assert "recovery" not in str(frame)

    response = await client.get(f"{TICKETS}/{mine}", headers=filer.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [(m["mine"], m["content"]) for m in body["messages"]] == [
        (True, "Help."),
        (False, "Try a recovery code."),
    ]
    assert body["conversation"] == "open"
    assert body["can_reply"] is True

    case = (
        await client.get(staff.g(f"/tasks/{mine}/case"), headers=staff.headers)
    ).json()
    assert [
        (m["from_requester"], m["content"], m["author"]["id"]) for m in case["messages"]
    ] == [
        (True, "Help.", filer.user.id),
        (False, "Try a recovery code.", staff.user.id),
    ]
    thread = await client.get(staff.g(thread_path("task", mine)), headers=staff.headers)
    assert thread.status_code == 200, thread.text
    assert [c["content"] for c in thread.json()["comments"]] == ["Internal."]
    read = (await client.get(staff.g(f"/tasks/{mine}"), headers=staff.headers)).json()
    assert read["comment_count"] == 1

    # A note among the team cannot hang under something said to the
    # requester, where neither the thread nor the conversation would show it.
    response = await client.post(
        staff.g("/comments/"),
        json={
            "subject_type": "task",
            "subject_id": mine,
            "content": "Internal aside.",
            "parent_comment_id": to_filer.json()["id"],
        },
        headers=staff.headers,
    )
    assert response.status_code == 400
    assert response.json()["detail"] == CommentMessages.AUDIENCE_MISMATCH

    await _move(session, desk, mine, desk["awaiting"])
    listed = (await client.get(TICKETS, headers=filer.headers)).json()["items"]
    assert listed[0]["state"] == "waiting_on_you"
    frames = len(_ticket_frames(tab))
    response = await client.post(
        f"{TICKETS}/{mine}/replies",
        data={"body": "It was in my other bag."},
        headers=filer.headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["state"] == "in_progress"
    assert body["messages"][-1] == {
        **body["messages"][-1],
        "mine": True,
        "content": "It was in my other bag.",
    }
    # The requester's other tabs hear their own answer.
    await settle()
    assert len(_ticket_frames(tab)) == frames + 1

    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    task = (await session.exec(select(Task).where(Task.id == mine))).one()
    assert task.task_status_id == desk["active"]
    reply = (
        await session.exec(
            select(Comment).where(said_on("task", mine)).order_by(Comment.id.desc())
        )
    ).first()
    assert reply.created_by == filer.user.id
    assert reply.audience == CommentAudience.filer
    await set_rls_context(session, Unattributed())

    # The page said it took an answer; the case closed before it was sent.
    await _move(session, desk, mine, desk["awaiting"])
    page = await tickets_service.read_filed(filer.user, mine)
    assert page.can_reply
    await _move(session, desk, mine, desk["done"])
    with pytest.raises(tickets_service.ReplyRefused):
        await tickets_service.reply(filer.user, page, "Still there?")
    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    task = (await session.exec(select(Task).where(Task.id == mine))).one()
    assert task.task_status_id == desk["done"]
    on_mine = (
        await session.exec(select(Comment.content).where(said_on("task", mine)))
    ).all()
    assert "Still there?" not in on_mine
    await set_rls_context(session, Unattributed())

    detail = (await client.get(f"{TICKETS}/{mine}", headers=filer.headers)).json()
    assert detail["state"] == "closed"
    assert detail["can_reply"] is False
    response = await client.post(
        f"{TICKETS}/{mine}/replies", data={"body": "Hello?"}, headers=filer.headers
    )
    assert response.status_code == 409
    assert response.json()["detail"] == TicketMessages.REPLY_NOT_TAKEN


async def test_only_a_filed_case_in_the_operations_community_is_a_case(
    client, session, acting_user, desk
):
    """A task nobody filed has no case to read, take, or say anything to a
    filer on; only the operations community has cases, and every task page
    asks. Taking also needs write."""
    staff = desk["staff"]
    created = await client.post(
        staff.g("/tasks/"),
        json={"title": "Plain", "project_id": desk["project_id"]},
        headers=staff.headers,
    )
    assert created.status_code == 201, created.text
    plain = created.json()["id"]
    unfiled = await open_case(IntakeStream.support, title="Claimed claim values")
    assert unfiled is not None

    for response in (
        await client.get(staff.g(f"/tasks/{plain}/case"), headers=staff.headers),
        await _take(client, staff, plain),
    ):
        assert response.status_code == 404
        assert response.json()["detail"] == TaskMessages.NOT_A_CASE
    for task_id in (plain, unfiled.task_id):
        said = await _say(client, desk, task_id, "To nobody.")
        assert said.status_code == 400
        assert said.json()["detail"] == CommentMessages.NOT_SAID_TO_A_FILER

    outsider = await _colleague(session, acting_user, desk, shared=False)
    filer = await acting_user("member")
    assert (await _take(client, outsider, await _file(filer.user))).status_code == 404

    member = await acting_user(
        guild_role=CommunityRole.admin, initiative=True, project=True
    )
    created = await client.post(
        member.g("/tasks/"),
        json={"title": "Plain", "project_id": member.project.id},
        headers=member.headers,
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]
    for response in (
        await client.get(member.g(f"/tasks/{task_id}/case"), headers=member.headers),
        await _take(client, member, task_id),
    ):
        assert response.status_code == 404
        assert response.json()["detail"] == TaskMessages.NOT_A_CASE


async def test_a_new_case_is_told_once_to_everyone_who_works_cases(
    client, session, acting_user, desk
):
    """Everyone who can read a new case hears of it, once, except whoever
    filed it. The email and the push say a case opened, never which: its title
    is read in the app, by whoever can still read it then. The cases setting
    shows only to people who work cases, and to nobody while every stream is
    paused, since a paused stream lands nothing."""
    staff = desk["staff"]
    sharer = await _colleague(session, acting_user, desk, shared=True)
    outsider = await _colleague(session, acting_user, desk, shared=False)
    filer = await acting_user("member")
    stranger = await acting_user("member")
    opened = NotificationType.case_opened
    task_id = await _file(filer.user, subject="Secret subject")

    for reader in (staff, sharer):
        (told,) = await _notices(session, reader.user.id, opened)
        assert told["task_id"] == task_id
        assert told["stream"] == "support"
        assert told["target_path"] == f"/go/task/{task_id}"
    assert await _notices(session, outsider.user.id, opened) == []
    assert await _notices(session, filer.user.id, opened) == []

    (row,) = (
        await session.exec(
            select(NoticeOutboxItem)
            .where(NoticeOutboxItem.user_id == staff.user.id)
            .where(NoticeOutboxItem.type == opened.value)
        )
    ).all()
    leaving = [row.push_title, row.push_body, row.email_subject, row.email_headline]
    leaving += [row.email_body]
    assert any(leaving), "nothing would leave the app to check"
    for text in filter(None, leaving):
        assert "Staff title" not in text
        assert "Secret subject" not in text

    # A filer who works cases is not told of their own.
    await _file(sharer.user)
    sharer_told = await _notices(session, sharer.user.id, opened)
    assert [n["task_id"] for n in sharer_told] == [task_id]
    assert len(await _notices(session, staff.user.id, opened)) == 2
    # A repeat of an open case tells nobody again.
    for _ in range(2):
        outcome = await open_case(
            IntakeStream.support, title="A thing went wrong", dedupe_key="same:1"
        )
        assert outcome is not None
    assert len(await _notices(session, staff.user.id, opened)) == 3

    assert await _offers_cases(client, staff)
    assert await _offers_cases(client, sharer)
    assert not await _offers_cases(client, outsider)
    assert not await _offers_cases(client, stranger)

    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    for binding in (await session.exec(select(IntakeBinding))).all():
        binding.enabled = False
        session.add(binding)
    await session.commit()
    await set_rls_context(session, Unattributed())
    assert not await _offers_cases(client, staff)


async def test_the_filers_answer_reaches_who_works_the_case_and_taking_assigns(
    client, session, acting_user, desk
):
    """An answer on a taken case reaches its assignees, as any comment on the
    task would. On one nobody has taken, the people who can read it hear
    instead — once, rolled into one line for the case. Taking a case assigns
    you and puts it to work; a second person joins rather than replacing."""
    staff_id = desk["staff"].user.id
    filer = await acting_user("member")
    taken = await _file(filer.user)
    untaken = await _file(filer.user)
    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    session.add(TaskAssignee(task_id=taken, user_id=staff_id))
    await session.commit()
    await set_rls_context(session, Unattributed())

    for task_id, words in (
        (taken, "It was in my other bag."),
        (untaken, "Anyone there?"),
        (untaken, "Still stuck."),
    ):
        response = await client.post(
            f"{TICKETS}/{task_id}/replies", data={"body": words}, headers=filer.headers
        )
        assert response.status_code == 201, response.text

    commented = NotificationType.comment_on_task
    (told,) = await _notices(session, staff_id, commented)
    assert told["task_id"] == taken
    assert told["commenter_id"] == filer.user.id
    assert await _notices(session, filer.user.id, commented) == []
    replied = await _notices(session, staff_id, NotificationType.case_replied)
    assert [notice["task_id"] for notice in replied] == [untaken, untaken]
    assert {notice["rollup_key"] for notice in replied} == {f"case:{untaken}"}
    assert await _notices(session, filer.user.id, NotificationType.case_replied) == []

    sharer = await _colleague(session, acting_user, desk, shared=True)
    task_id = await _file(filer.user)
    response = await _take(client, sharer, task_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [a["id"] for a in body["assignees"]] == [sharer.user.id]
    assert body["task_status_id"] == desk["active"]

    # A second person taking it joins rather than replacing; the status, no
    # longer waiting to be picked up, stays.
    await _move(session, desk, task_id, desk["awaiting"])
    response = await _take(client, desk["staff"], task_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert {a["id"] for a in body["assignees"]} == {sharer.user.id, staff_id}
    assert body["task_status_id"] == desk["awaiting"]

    # Taking it again changes nothing.
    response = await _take(client, sharer, task_id)
    assert response.status_code == 200
    assert len(response.json()["assignees"]) == 2


async def test_two_people_taking_a_case_at_once_are_both_assigned(
    session, acting_user, desk, monkeypatch
):
    """Each on a session of their own, as two requests would be. The second
    asks while the first has taken it and not yet committed; it must read who
    has the case only once the first is done, or it writes the first out."""
    import asyncio

    from sqlalchemy.orm import selectinload

    from app.services.platform.grant_cases import _as_reader
    from app.services.tenant import cases as cases_service
    from app.services.tenant import task_creation

    sharer = await _colleague(session, acting_user, desk, shared=True)
    filer = await acting_user("member")
    task_id = await _file(filer.user)
    taken = asyncio.Event()
    committed = asyncio.Event()
    replace = task_creation.set_task_assignees

    async def after_the_first(own, task, assignee_ids, **kwargs):
        # The second writes only after the first has committed, so a stale
        # read of who had it would replace them.
        if desk["staff"].user.id in assignee_ids:
            await committed.wait()
        return await replace(own, task, assignee_ids, **kwargs)

    monkeypatch.setattr(task_creation, "set_task_assignees", after_the_first)

    async def take(user, *, first: bool) -> None:
        own, _guild_id = await _as_reader(user)
        assert own is not None
        try:
            task = (
                await own.exec(
                    select(Task)
                    .where(Task.id == task_id)
                    .options(selectinload(Task.project))
                )
            ).one()
            if not first:
                await taken.wait()
            await cases_service.take(own, task, user.id)
            if first:
                taken.set()
                # Long enough for the second to ask.
                await asyncio.sleep(0.3)
            await own.commit()
            if first:
                committed.set()
        finally:
            await own.close()

    await asyncio.gather(
        take(sharer.user, first=True), take(desk["staff"].user, first=False)
    )

    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    held = set(
        (
            await session.exec(
                select(TaskAssignee.user_id).where(TaskAssignee.task_id == task_id)
            )
        ).all()
    )
    await set_rls_context(session, Unattributed())
    assert held == {sharer.user.id, desk["staff"].user.id}


async def test_a_filer_is_told_when_their_case_moves_and_only_then(
    client, session, acting_user, desk, account_socket, bus_off
):
    """A filed case records where it starts, so the sweep tells its filer of a
    move, a move made before its first pass included, or of something said to
    them — and not of a staff note or of nothing new. Feedback whose sender may
    be contacted is the team's to take up: until somebody writes to them it is
    not among their tickets and moving it tells them nothing. A status change
    is the team's own write; the sweep that notices it is what tells the
    requester's socket."""
    from app.testing.sockets import settle

    told_of = NotificationType.ticket_updated
    filer = await acting_user("member")
    noted = await acting_user("member")
    moved_early = await acting_user("member")
    sender = await acting_user("member")
    watching = await acting_user("member")
    task_id = await _file(filer.user)
    noted_id = await _file(noted.user)
    early_id = await _file(moved_early.user)
    watched_id = await _file(watching.user)
    feedback_id = await _file(sender.user, IntakeStream.feedback, subject=None)

    assert (await client.get(TICKETS, headers=sender.headers)).json()["items"] == []
    hidden = await client.get(f"{TICKETS}/{feedback_id}", headers=sender.headers)
    assert hidden.status_code == 404

    await _move(session, desk, early_id, desk["awaiting"])
    await notify_filers()
    (told,) = await _notices(session, moved_early.user.id, told_of)
    assert told["state"] == "waiting_on_you"
    # Otherwise the first pass only records where each case starts; they
    # filed it and know.
    for person in (filer, noted, sender, watching):
        assert await _notices(session, person.user.id, told_of) == []

    await _move(session, desk, feedback_id, desk["active"])
    await notify_filers()
    assert await _notices(session, sender.user.id, told_of) == []

    assert (
        await _say(client, desk, noted_id, "Internal.", "members")
    ).status_code == 201
    assert (
        await _say(client, desk, task_id, "Try a recovery code.")
    ).status_code == 201
    assert (await _say(client, desk, feedback_id, "Which screens?")).status_code == 201
    await _move(session, desk, task_id, desk["awaiting"])
    tab = account_socket(watching.user.id)
    await _move(session, desk, watched_id, desk["awaiting"])
    await notify_filers()
    await settle()

    (told,) = await _notices(session, filer.user.id, told_of)
    assert told["task_id"] == task_id
    assert told["state"] == "waiting_on_you"
    assert told["replied"] is True
    assert told["subject"] == "Lost my phone"
    assert told["target_path"] == f"/my-tickets/{task_id}"
    assert "Try a recovery code." not in str(told)
    assert len(_ticket_frames(tab)) == 1

    assert await _notices(session, noted.user.id, told_of) == []
    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    case = (
        await session.exec(select(IntakeCase).where(IntakeCase.task_id == noted_id))
    ).one()
    assert case.filer_notified_state == "received"

    (told,) = await _notices(session, sender.user.id, told_of)
    assert told["task_id"] == feedback_id and told["replied"] is True
    (listed,) = (await client.get(TICKETS, headers=sender.headers)).json()["items"]
    assert listed["task_id"] == feedback_id
    detail = (
        await client.get(f"{TICKETS}/{feedback_id}", headers=sender.headers)
    ).json()
    assert detail["conversation"] == "staff_first"
    assert detail["can_reply"] is True

    # Nothing moved since: nothing more to say, or to hear.
    await notify_filers()
    await settle()
    assert len(await _notices(session, filer.user.id, told_of)) == 1
    assert len(_ticket_frames(tab)) == 1

    await _move(session, desk, task_id, desk["done"])
    await notify_filers()
    notices = await _notices(session, filer.user.id, told_of)
    assert [n["state"] for n in notices] == ["waiting_on_you", "closed"]
    assert notices[-1]["replied"] is False
