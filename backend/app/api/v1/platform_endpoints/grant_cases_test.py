"""An access grant and the operations case it serves: naming the case,
what the case is told, what a grant did, and the case's list of grants."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.intake import IntakeStream
from app.core.messages import AccessGrantMessages
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.platform.access_grant import AccessGrant
from app.models.platform.access_grant_activity import AccessGrantActivity
from app.models.platform.guild import CommunityRole
from app.models.platform.user import User, UserRole, UserStatus
from app.models.tenant.case_grant import CaseGrant
from app.models.tenant.comment import Comment, said_on
from app.models.tenant.intake import IntakeBinding
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.task import Task, TaskStatus, TaskStatusCategory
from app.services.platform import grant_cases
from app.services.platform.intake import CaseRefs, open_case
from app.services.tenant import task_statuses as task_statuses_service
from app.services.tenant.soft_delete import hard_purge_entity
from app.testing import (
    Actor,
    create_access_grant,
    create_guild,
    create_resource_grant,
    create_user,
    get_auth_headers,
    make_operations_community,
)

GRANTS = "/api/v1/access-grants/"


async def _statuses(session: AsyncSession, project_id: int) -> dict:
    rows = (
        await session.exec(
            select(TaskStatus).where(TaskStatus.project_id == project_id)
        )
    ).all()
    by_category: dict = {}
    for row in sorted(rows, key=lambda r: r.position):
        by_category.setdefault(TaskStatusCategory(row.category), int(row.id))
    return by_category


@pytest.fixture
async def desk(session: AsyncSession, acting_user):
    """An operations community taking support and feedback cases, with a
    support agent who works them."""
    staff = await acting_user(
        guild_role=CommunityRole.admin, initiative=True, project=True
    )
    guild_id = staff.guild.id
    await make_operations_community(session, guild_id)

    await set_rls_context(session, SystemGuild(guild_id))
    await task_statuses_service.ensure_default_statuses(
        session, staff.project.id, locale="en"
    )
    statuses = await _statuses(session, staff.project.id)
    for stream in (IntakeStream.support, IntakeStream.feedback):
        session.add(
            IntakeBinding(
                stream=stream,
                project_id=staff.project.id,
                active_status_id=statuses[TaskStatusCategory.in_progress],
            )
        )
    await session.commit()
    await set_rls_context(session, Unattributed())

    agent = await acting_user(
        "support",
        guild_role=CommunityRole.member,
        guild=staff.guild,
        initiative=staff.initiative,
        initiative_role="member",
    )
    # The project the cases land in is shared with the staff who work them.
    await create_resource_grant(
        session, staff.project, level=ResourceAccessLevel.write, user=agent.user
    )
    await set_rls_context(session, Unattributed())
    return {"staff": staff, "agent": agent, "statuses": statuses, "guild_id": guild_id}


async def _case(stream=IntakeStream.support, subject_guild=None) -> int:
    outcome = await open_case(
        stream,
        title="Cannot open a project",
        refs=CaseRefs(subject_guild=subject_guild) if subject_guild else None,
    )
    assert outcome is not None
    return outcome.task_id


async def _request(client: AsyncClient, agent: Actor, guild_id: int, **body):
    return await client.post(
        GRANTS,
        json={"community_id": guild_id, "reason": "the case", **body},
        headers=agent.headers,
    )


async def _live_grant(session: AsyncSession, *, user, guild, case: int, ago, **extra):
    now = datetime.now(UTC)
    return await create_access_grant(
        session,
        user=user,
        guild=guild,
        minutes=240,
        case_task_id=case,
        reason="the case",
        decided_at=now - ago,
        expires_at=now + timedelta(hours=2),
        **extra,
    )


async def _letters(session: AsyncSession, user_id: int) -> list:
    from app.models.platform.email_outbox import EmailOutboxItem

    session.expire_all()
    return list(
        (
            await session.exec(
                select(EmailOutboxItem).where(EmailOutboxItem.user_id == user_id)
            )
        ).all()
    )


@pytest.fixture
def mail_on(monkeypatch):
    from unittest.mock import AsyncMock

    from app.services import email as email_service

    monkeypatch.setattr(email_service, "email_configured", AsyncMock(return_value=True))


async def _notes(session: AsyncSession, desk: dict, task_id: int) -> list[Comment]:
    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    notes = (
        await session.exec(
            select(Comment)
            .where(said_on("task", task_id))
            .where(Comment.system_kind.is_not(None))
            .order_by(Comment.id)
        )
    ).all()
    await set_rls_context(session, Unattributed())
    return list(notes)


# ── Naming the case ──────────────────────────────────────────────────────────


async def test_a_request_names_an_open_support_case_its_requester_reads(
    client: AsyncClient, session: AsyncSession, desk, acting_user
):
    """The picker lists the open cases the reader can read, found by title or
    number, and only staff have one. Where cases are taken a request must name
    one: an open support case about the community asked for, which the
    requester can read. A refused request settles nothing on its case, and
    two requests for one unnamed case settle one community — a release keeps
    a name another grant rests on."""
    agent = desk["agent"]
    task_id = await _case()
    for term in ("open a project", f"#{task_id}", str(task_id)):
        response = await client.get(
            f"{GRANTS}cases", params={"search": term}, headers=agent.headers
        )
        assert response.status_code == 200, response.text
        assert [c["task_id"] for c in response.json()["items"]] == [task_id], term
    response = await client.get(
        f"{GRANTS}cases", params={"search": "nothing like it"}, headers=agent.headers
    )
    assert response.json()["items"] == []

    feedback_case = await _case(IntakeStream.feedback)
    response = await client.get(f"{GRANTS}cases", headers=agent.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["required"] is True
    listed = {case["task_id"]: case for case in body["items"]}
    assert listed[task_id]["community_notice"] == "always"
    assert feedback_case not in listed

    member = await create_user(session)
    response = await client.get(f"{GRANTS}cases", headers=get_auth_headers(member))
    assert response.status_code == 403, response.text

    target = await create_guild(session)
    other = await create_guild(session)
    closed_case = await _case()
    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    task = (await session.exec(select(Task).where(Task.id == closed_case))).one()
    task.task_status_id = desk["statuses"][TaskStatusCategory.done]
    session.add(task)
    await session.commit()
    await set_rls_context(session, Unattributed())
    outsider = await acting_user("support")
    for case, requester, case_id, want in (
        ("no case named", agent, None, (400, AccessGrantMessages.CASE_REQUIRED)),
        (
            "a case about another community",
            agent,
            await _case(subject_guild=other.id),
            (400, AccessGrantMessages.CASE_OTHER_COMMUNITY),
        ),
        (
            "feedback",
            agent,
            feedback_case,
            (400, AccessGrantMessages.CASE_NOT_LINKABLE),
        ),
        ("a closed case", agent, closed_case, (409, AccessGrantMessages.CASE_CLOSED)),
        (
            "a case the requester cannot read",
            outsider,
            task_id,
            (404, AccessGrantMessages.CASE_NOT_FOUND),
        ),
    ):
        named = {} if case_id is None else {"case_task_id": case_id}
        response = await _request(client, requester, target.id, **named)
        got = (response.status_code, response.json()["detail"])
        assert got == want, (case, got)

    refused = await _request(client, agent, 999_999, case_task_id=task_id)
    assert refused.status_code == 404, refused.text
    assert await grant_cases.claim(task_id, guild_id=other.id) == "named"

    unnamed = await _case()
    assert await grant_cases.claim(unnamed, guild_id=target.id) == "named"
    assert await grant_cases.claim(unnamed, guild_id=other.id) == "other"
    assert await grant_cases.claim(unnamed, guild_id=target.id) == "held"
    # A grant that then fails to be made gives the case back unnamed.
    await grant_cases.unclaim(unnamed, guild_id=target.id)
    assert await grant_cases.claim(unnamed, guild_id=other.id) == "named"

    resting = await _case()
    assert await grant_cases.claim(resting, guild_id=target.id) == "named"
    # A second request found it named so, and its grant was made.
    await _live_grant(
        session, user=agent.user, guild=target, case=resting, ago=timedelta(0)
    )
    # The first one's grant then failed: its release leaves the name.
    await grant_cases.unclaim(resting, guild_id=target.id)
    assert await grant_cases.claim(resting, guild_id=other.id) == "other"


# ── Deciding ─────────────────────────────────────────────────────────────────


async def test_a_request_for_a_case_tells_the_case_and_its_community(
    client: AsyncClient, session: AsyncSession, desk, acting_user, capfd, mail_on
):
    """A request names its case and is told to it; the case lists its grants.
    Approving tells the case and puts it to work. Support access always tells
    the community when it starts, whatever the request asked for, and asked
    for is not yet given: nothing is said until it is. The case is then about
    that community, so a grant for another is refused."""
    from app.core.audit_events import AuditEventType
    from app.testing.audit import emitted

    agent = desk["agent"]
    seat_id = (await create_user(session)).id
    target = await create_guild(
        session, creator=await session.get(User, seat_id), name="Lantern Club"
    )
    target_id = target.id
    task_id = await _case()

    emitted(capfd)
    response = await _request(
        client, agent, target_id, case_task_id=task_id, community_notice="none"
    )
    assert response.status_code == 201, response.text
    grant_id = response.json()["id"]
    assert response.json()["case_task_id"] == task_id
    assert response.json()["community_notice"] == "when_granted"
    (linked,) = emitted(capfd, AuditEventType.ACCESS_GRANT_CASE_LINKED)
    assert linked["target"] == {"type": "access_grant", "id": grant_id}
    assert linked["detail"]["case_task_id"] == task_id

    # The link is kept in the operations community, and the listing reads it.
    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    links = (await session.exec(select(CaseGrant.grant_id, CaseGrant.task_id))).all()
    assert list(links) == [(grant_id, task_id)]
    await set_rls_context(session, Unattributed())
    listed = await client.get(GRANTS, headers=agent.headers)
    assert [g["case_task_id"] for g in listed.json()["items"]] == [task_id]

    (requested,) = await _notes(session, desk, task_id)
    assert requested.system_kind == "grant_requested"
    assert agent.user.username in requested.content
    assert f"#{target_id}" in requested.content

    staff = desk["staff"]
    response = await client.get(
        staff.g(f"/tasks/{task_id}/case"), headers=staff.headers
    )
    assert response.status_code == 200, response.text
    (grant,) = response.json()["grants"]
    assert grant["community_id"] == target_id
    assert grant["user"]["id"] == agent.user.id
    assert grant["status"] == "pending"

    owner = await acting_user("owner")
    # Asked for is not yet given: nothing is said until it is.
    assert await _letters(session, seat_id) == []
    approved = await client.post(
        f"{GRANTS}{grant_id}/approve", json={}, headers=owner.headers
    )
    assert approved.status_code == 200, approved.text

    kinds = [note.system_kind for note in await _notes(session, desk, task_id)]
    assert kinds == ["grant_requested", "grant_decided"]
    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    task = (await session.exec(select(Task).where(Task.id == task_id))).one()
    assert task.task_status_id == desk["statuses"][TaskStatusCategory.in_progress]
    await set_rls_context(session, Unattributed())

    (letter,) = await _letters(session, seat_id)
    assert letter.security is True
    assert letter.subject == "Platform staff have access to Lantern Club"
    assert "read-only" in letter.body
    assert "support case" in letter.body

    other = await create_guild(session)
    refused = await _request(client, agent, other.id, case_task_id=task_id)
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == AccessGrantMessages.CASE_OTHER_COMMUNITY


# ── What a grant did ─────────────────────────────────────────────────────────


async def test_a_grant_reports_hourly_and_in_full_once_it_ends(
    session: AsyncSession, desk, monkeypatch
):
    """A live grant reports hourly and an ended one in full. The full account
    waits for requests the grant let in that may finish just after it ends,
    is tried again when it could not be written, and a request finishing
    after close-out is told on its own, once. A digest lists only so many
    changes."""
    target = await create_guild(session)
    task_id = await _case()
    grant = await _live_grant(
        session,
        user=desk["agent"].user,
        guild=target,
        case=task_id,
        ago=timedelta(minutes=90),
    )
    grant_id = grant.id
    ended_at = grant.expires_at
    now = datetime.now(UTC)
    for minutes, method, target_type in (
        (60, "GET", "task"),
        (50, "GET", "task"),
        (40, "PATCH", "task"),
    ):
        session.add(
            AccessGrantActivity(
                grant_id=grant_id,
                occurred_at=now - timedelta(minutes=minutes),
                method=method,
                route="/api/v1/c/{community_id}/tasks/{task_id}",
                status=200,
                is_write=method != "GET",
                target_type=target_type,
                target_id=12,
            )
        )
    await session.commit()

    await set_rls_context(session, Unattributed())
    assert await grant_cases.report_activity(session, now=now) == 1
    (interim,) = await _notes(session, desk, task_id)
    assert interim.system_kind == "grant_digest"
    assert "task ×2" in interim.content
    assert "PATCH /api/v1/c/{community_id}/tasks/{task_id} (task 12)" in interim.content

    # Nothing new within the hour: nothing told.
    await set_rls_context(session, Unattributed())
    assert await grant_cases.report_activity(session, now=now) == 0

    # Ended, but a request it let in may still be finishing.
    await set_rls_context(session, Unattributed())
    assert (
        await grant_cases.report_activity(
            session, now=ended_at + grant_cases.ENDED_GRACE / 2
        )
        == 0
    )

    async def unwritable(*_args, **_kwargs) -> bool:
        return False

    closed_at = ended_at + grant_cases.ENDED_GRACE * 2
    with monkeypatch.context() as patched:
        patched.setattr(grant_cases, "note", unwritable)
        await set_rls_context(session, Unattributed())
        assert await grant_cases.report_activity(session, now=closed_at) == 0
    await set_rls_context(session, Unattributed())
    session.expire_all()
    pending = (
        await session.exec(select(AccessGrant).where(AccessGrant.id == grant_id))
    ).one()
    assert pending.closed_out_at is None

    await set_rls_context(session, Unattributed())
    assert await grant_cases.report_activity(session, now=closed_at) == 1
    final = (await _notes(session, desk, task_id))[-1]
    assert "has ended" in final.content
    assert "Changed 1 times" in final.content
    await set_rls_context(session, Unattributed())
    session.expire_all()
    closed = (
        await session.exec(select(AccessGrant).where(AccessGrant.id == grant_id))
    ).one()
    assert closed.closed_out_at is not None

    session.add(
        AccessGrantActivity(
            grant_id=grant_id,
            occurred_at=closed_at + timedelta(minutes=1),
            method="PATCH",
            route="/api/v1/c/{community_id}/tasks/{task_id}",
            status=200,
            is_write=True,
            target_type="task",
            target_id=12,
        )
    )
    await session.commit()
    await set_rls_context(session, Unattributed())
    later = closed_at + timedelta(minutes=5)
    assert await grant_cases.report_activity(session, now=later) == 1
    final = (await _notes(session, desk, task_id))[-1]
    assert "requests it had let in finished" in final.content
    assert "(task 12)" in final.content
    # Told once.
    await set_rls_context(session, Unattributed())
    assert await grant_cases.report_activity(session, now=later) == 0

    shown = [
        AccessGrantActivity(
            grant_id=1,
            occurred_at=now,
            method="POST",
            route="/x",
            status=201,
            is_write=True,
        )
        for _ in range(grant_cases.WRITES_LISTED)
    ]
    summary = grant_cases.ActivitySummary(
        reads={"task": 3}, write_count=grant_cases.WRITES_LISTED + 5, writes=shown
    )
    text = grant_cases.digest_text(summary, heading="Heading")
    assert "Read 3 times: task ×3." in text
    assert "…and 5 more." in text


# ── Acts on an account or a community ────────────────────────────────────────


async def test_an_act_is_told_to_a_case_its_actor_reads(
    client: AsyncClient, session: AsyncSession, desk, acting_user
):
    """A request through a grant is recorded. An account act names only a
    case its actor reads, and is refused before it acts otherwise. An act
    without a case tells nothing, and nor does suspending an account already
    suspended. A suspension made under a grant is told to the grant's case."""
    owner_of = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    recorded = await _live_grant(
        session,
        user=desk["agent"].user,
        guild=owner_of.guild,
        case=await _case(),
        ago=timedelta(minutes=5),
    )
    response = await client.get(
        owner_of.g(f"/initiatives/{owner_of.initiative.id}"),
        headers=desk["agent"].headers,
    )
    assert response.status_code == 200, response.text
    await set_rls_context(session, Unattributed())
    (row,) = (
        await session.exec(
            select(AccessGrantActivity).where(
                AccessGrantActivity.grant_id == recorded.id
            )
        )
    ).all()
    assert row.method == "GET"
    assert row.is_write is False
    assert "{initiative_id}" in row.route

    outsider = await create_user(session, role=UserRole.moderator)
    member = await create_user(session)
    unread = await _case()
    response = await client.post(
        f"/api/v1/operator/users/{member.id}/suspension",
        params={"case_task_id": unread},
        json={"suspended": True},
        headers=get_auth_headers(outsider),
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == AccessGrantMessages.CASE_NOT_FOUND
    # Refused before it acted.
    await session.refresh(member)
    assert member.status == UserStatus.active
    assert await _notes(session, desk, unread) == []

    support = await create_user(session, role=UserRole.support)
    uncased = await _case()
    response = await client.delete(
        f"/api/v1/operator/users/{member.id}/sessions",
        headers=get_auth_headers(support),
    )
    assert response.status_code == 200, response.text
    assert await _notes(session, desk, uncased) == []

    moderator = await acting_user(
        "moderator",
        guild_role=CommunityRole.member,
        guild=desk["staff"].guild,
        initiative=desk["staff"].initiative,
        initiative_role="member",
    )
    await create_resource_grant(
        session,
        desk["staff"].project,
        level=ResourceAccessLevel.write,
        user=moderator.user,
    )
    await set_rls_context(session, Unattributed())
    told = await _case()
    response = await client.post(
        f"/api/v1/operator/users/{member.id}/suspension",
        params={"case_task_id": told},
        json={"suspended": True, "reason": "spam"},
        headers=moderator.headers,
    )
    assert response.status_code == 200, response.text
    (note,) = await _notes(session, desk, told)
    assert note.system_kind == "account_act"
    assert note.content == (
        f"{moderator.user.username}#{moderator.user.discriminator:04d} suspended "
        f"account {member.username}#{member.discriminator:04d} (#{member.id})."
    )

    again = await _case()
    response = await client.post(
        f"/api/v1/operator/users/{member.id}/suspension",
        params={"case_task_id": again},
        json={"suspended": True},
        headers=moderator.headers,
    )
    assert response.status_code == 200, response.text
    assert await _notes(session, desk, again) == []

    target = await create_guild(session)
    granted = await _case()
    await _live_grant(
        session,
        user=outsider,
        guild=target,
        case=granted,
        ago=timedelta(0),
        access_level="moderate",
    )
    response = await client.post(
        f"/api/v1/settings/communities/{target.id}/suspension",
        json={"suspended": True},
        headers=get_auth_headers(outsider),
    )
    assert response.status_code == 200, response.text
    (note,) = await _notes(session, desk, granted)
    assert note.system_kind == "guild_act"
    assert "suspended community" in note.content


# ── Telling the community ────────────────────────────────────────────────────


async def test_the_community_is_told_where_telling_it_is_offered(
    client: AsyncClient, session: AsyncSession, desk, acting_user, mail_on
):
    """Telling the community is chosen only where offered. Purging a case
    takes its links with it: a grant that owes its community a letter once it
    ends is still closed out, with nothing told on the case, and the community
    still gets its letter. A security case may tell the community once access
    ends, for both halves of a break-glass pair."""
    staff = desk["staff"]
    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    session.add(
        IntakeBinding(stream=IntakeStream.security, project_id=staff.project.id)
    )
    await session.commit()
    await set_rls_context(session, Unattributed())
    responder = await acting_user(
        "operator",
        guild_role=CommunityRole.member,
        guild=staff.guild,
        initiative=staff.initiative,
        initiative_role="member",
    )
    await create_resource_grant(
        session, staff.project, level=ResourceAccessLevel.write, user=responder.user
    )
    await set_rls_context(session, Unattributed())
    operator = await acting_user("operator")
    elsewhere = await create_guild(session)
    response = await client.post(
        f"{GRANTS}break-glass",
        json={
            "community_id": elsewhere.id,
            "reason": "an emergency",
            "community_notice": "when_granted",
        },
        headers=operator.headers,
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == AccessGrantMessages.COMMUNITY_NOTICE_NOT_OFFERED

    gone_seat_id = (await create_user(session)).id
    gone_target = await create_guild(
        session, creator=await session.get(User, gone_seat_id)
    )
    task_id = await _case()
    grant = await _live_grant(
        session,
        user=desk["agent"].user,
        guild=gone_target,
        case=task_id,
        ago=timedelta(minutes=30),
        community_notice="when_ended",
    )
    grant_id = grant.id
    ended = grant.expires_at + grant_cases.ENDED_GRACE * 2
    # One in the trash may be restored, so it is still there, and still
    # served.
    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    trashed = (await session.exec(select(Task).where(Task.id == task_id))).one()
    trashed.deleted_at = datetime.now(UTC)
    session.add(trashed)
    await session.commit()
    await set_rls_context(session, Unattributed())
    assert await grant_cases.case_exists(task_id)
    assert await grant_cases.cases_of([grant_id]) == {grant_id: task_id}

    await set_rls_context(session, SystemGuild(desk["guild_id"]))
    await hard_purge_entity(session, trashed)
    await session.commit()
    await set_rls_context(session, Unattributed())
    assert not await grant_cases.case_exists(task_id)
    assert await grant_cases.cases_of([grant_id]) == {}

    assert await grant_cases.report_activity(session, now=ended) == 0
    await set_rls_context(session, Unattributed())
    session.expire_all()
    closed = (
        await session.exec(select(AccessGrant).where(AccessGrant.id == grant_id))
    ).one()
    assert closed.closed_out_at is not None
    assert len(await _letters(session, gone_seat_id)) == 1

    seat_id = (await create_user(session)).id
    target = await create_guild(session, creator=await session.get(User, seat_id))
    security_case = await _case(IntakeStream.security)

    broke = await client.post(
        f"{GRANTS}break-glass",
        json={
            "community_id": target.id,
            "reason": "an incident",
            "case_task_id": security_case,
            "community_notice": "when_ended",
        },
        headers=responder.headers,
    )
    assert broke.status_code == 201, broke.text
    assert await _letters(session, seat_id) == []

    # Both halves of the pair serve the case, and have since ended.
    now = datetime.now(UTC)
    grants = (
        await session.exec(
            select(AccessGrant).where(AccessGrant.user_id == broke.json()["user_id"])
        )
    ).all()
    assert set(
        (await grant_cases.cases_of([grant.id for grant in grants])).values()
    ) == {security_case}
    assert {grant.community_notice for grant in grants} == {"when_ended"}
    for grant in grants:
        grant.expires_at = now - timedelta(hours=1)
        session.add(grant)
    await session.commit()

    await set_rls_context(session, Unattributed())
    await grant_cases.report_activity(session, now=now)
    (letter,) = await _letters(session, seat_id)
    assert letter.subject.startswith("Platform staff had access to")
    assert "read-write" in letter.body
    assert "community-settings (superadmin)" in letter.body
    assert "security case" in letter.body
