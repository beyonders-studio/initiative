"""Reporting something, who can read the report, and settling it."""

from __future__ import annotations

import json

import pytest
from httpx2 import AsyncClient, Response
from sqlmodel import select

from app.core.intake import CaseField, IntakeStream
from app.core.moderation import ReportOutcome, ReportVenue
from app.core.tools import Tool
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityRole
from app.models.tenant.comment import Comment
from app.models.tenant.intake import IntakeBinding, IntakeCase
from app.models.tenant.metadata import MetadataDefinition, MetadataValue
from app.models.tenant.moderation import ModerationReport, ModerationReportReporter
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.task import Task
from app.testing import (
    create_comment,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_marketplace_listing,
    create_project,
    create_resource_grant,
    create_task,
    create_user,
    emitted,
    get_auth_headers,
    make_operations_community,
)


async def _report(client: AsyncClient, actor, **body) -> Response:
    """File a report the way every surface does: as a moderation ticket."""
    return await client.post(
        "/api/v1/me/tickets",
        data={"payload": json.dumps({"stream": "moderation", **body})},
        headers=actor.headers,
    )


def _reports_url(scene: dict) -> str:
    """Where an initiative's moderators read what has been reported."""
    return f"/api/v1/c/{scene['guild'].id}/initiatives/{scene['initiative'].id}/reports"


def _sharing_url(scene: dict) -> str:
    """Where they read what the initiative has shared."""
    return f"/api/v1/c/{scene['guild'].id}/initiatives/{scene['initiative'].id}/sharing"


async def _report_comment(client: AsyncClient, scene: dict, **body) -> Response:
    """The fixture's ordinary member reporting the fixture's comment.

    The reason is a closed enum that decides no venue and is asserted nowhere,
    so it has a default; anything a test does read back — ``detail``, a
    different ``target_type`` — it passes itself.
    """
    return await _report(
        client,
        scene["member"],
        **{
            "target_type": "comment",
            "target_id": scene["comment"].id,
            "reason": "spam",
            "community_id": scene["guild"].id,
            **body,
        },
    )


async def _filed_report_id(client: AsyncClient, session, scene: dict, **body) -> int:
    """File a report about the fixture's comment; the id it was recorded as."""
    filed = await _report_comment(client, scene, **body)
    assert filed.status_code == 202, filed.text

    await set_rls_context(session, SystemGuild(scene["guild"].id))
    report_id = (await session.exec(select(ModerationReport))).one().id
    await set_rls_context(session, Unattributed())
    return report_id


@pytest.fixture
async def scene(session, acting_user):
    """A moderator, an ordinary member, and a comment to report.

    The moderator is not the initiative's creator: the standing that opens this
    surface is the role's "Full access" flag, not having made the place.
    """
    owner = await acting_user(
        guild_role=CommunityRole.admin, initiative=True, project=True
    )
    mod = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="moderator",
    )
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    # Shared with the initiative, which is what makes the comment something an
    # ordinary member can see — and therefore something they can report. A
    # report is only ever about a thing the reporter could reach.
    await create_resource_grant(
        session,
        owner.project,
        all_initiative_members=True,
        level=ResourceAccessLevel.write,
    )

    task = await create_task(session, owner.project)
    comment = await create_comment(session, member.user, task=task)
    await set_rls_context(session, Unattributed())
    return {
        "guild": owner.guild,
        "initiative": owner.initiative,
        "admin": owner,
        "mod": mod,
        "member": member,
        "task": task,
        "comment": comment,
    }


@pytest.fixture
async def operations(session):
    """A deployment with somewhere for platform reports to go.

    A separate community, as it would be: the operations guild is an ordinary
    one that happens to be pointed at.
    """
    staff = await create_user(session)
    ops_guild = await create_guild(session, creator=staff)
    ops_initiative = await create_initiative(session, ops_guild, staff)
    ops_project = await create_project(session, ops_initiative, staff)

    await make_operations_community(session, ops_guild.id)

    await set_rls_context(session, SystemGuild(ops_guild.id))
    session.add(
        IntakeBinding(stream=IntakeStream.moderation, project_id=ops_project.id)
    )
    await session.commit()
    await set_rls_context(session, Unattributed())
    return {"guild": ops_guild, "project": ops_project}


async def test_a_report_lands_in_its_initiative_for_its_moderators(
    client, session, scene, acting_user
):
    """A report about community content lands in its initiative. Filing gains
    nothing: reading stays with the initiative's moderators, who read the
    comment on the card, linked on the thing it was said on, and how many
    distinct people reported it — never who. The reporters are held for dedupe
    and for an escalation to carry, so a second reporter joins the open report
    and the same person reporting again does not raise the count. Escalating it
    with nowhere to send leaves it open, rather than recording a handover that
    never happened. A report that cannot be filed is refused. The sharing
    overview is for moderators. A deleted target leaves the report standing,
    with nothing left to show or link to."""
    response = await _report_comment(
        client, scene, reason="harassment", detail="Nonsense."
    )
    assert response.status_code == 202, response.text
    assert response.json()["venue"] == ReportVenue.initiative.value

    await set_rls_context(session, SystemGuild(scene["guild"].id))
    report = (await session.exec(select(ModerationReport))).one()
    assert report.initiative_id == scene["initiative"].id
    assert report.target_type == "comment"
    assert report.outcome is None
    rows = (await session.exec(select(ModerationReportReporter))).all()
    assert [row.reporter_id for row in rows] == [scene["member"].user.id]
    await set_rls_context(session, Unattributed())

    listed = await client.get(_reports_url(scene), headers=scene["member"].headers)
    assert listed.status_code == 200
    assert listed.json()["items"] == []

    listed = await client.get(
        _reports_url(scene),
        params={"limit": 1, "offset": 0},
        headers=scene["mod"].headers,
    )
    assert listed.status_code == 200, listed.text
    (item,) = listed.json()["items"]
    assert listed.json()["total_count"] == 1
    assert item["reporter_count"] == 1
    assert item["details"] == ["Nonsense."]
    assert "reporter_id" not in item
    assert "reporters" not in item
    assert item["target_excerpt"] == scene["comment"].content
    # A comment is read on the thing it was said on, so the link opens that —
    # the task itself, not the project the task is shared as part of.
    assert item["target_link"] == {
        "entity_type": "task",
        "entity_id": scene["task"].id,
        "tool": Tool.project.value,
        "tool_id": scene["task"].project_id,
    }

    another = await acting_user(
        guild_role=CommunityRole.member,
        guild=scene["guild"],
        initiative=scene["initiative"],
        initiative_role="member",
    )
    await set_rls_context(session, Unattributed())
    for actor in (scene["member"], scene["member"], another):
        response = await _report(
            client,
            actor,
            target_type="comment",
            target_id=scene["comment"].id,
            reason="spam",
            community_id=scene["guild"].id,
        )
        assert response.status_code == 202

    listed = await client.get(_reports_url(scene), headers=scene["mod"].headers)
    items = listed.json()["items"]
    assert len(items) == 1, "two people reporting one thing is one thing to decide"
    assert items[0]["reporter_count"] == 2

    report_id = await _filed_report_id(client, session, scene, reason="harassment")
    response = await client.post(
        f"/api/v1/c/{scene['guild'].id}/reports/{report_id}/settle",
        json={"outcome": "escalated"},
        headers=scene["mod"].headers,
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "MODERATION_NOWHERE_TO_SEND"
    await set_rls_context(session, SystemGuild(scene["guild"].id))
    still = (
        await session.exec(
            select(ModerationReport).where(ModerationReport.id == report_id)
        )
    ).one()
    await session.refresh(still)
    assert still.outcome is None
    assert still.decided_at is None
    await set_rls_context(session, Unattributed())

    for target_type, target_id, status_code, detail in (
        ("the_vibes", 1, 400, "MODERATION_UNKNOWN_TARGET_TYPE"),
        # Every install starts with no moderation project bound.
        ("username", None, 503, "MODERATION_NOWHERE_TO_SEND"),
        # Checked before it becomes work, so no task names a row that is not
        # there.
        ("username", 999_999, 404, "MODERATION_TARGET_NOT_FOUND"),
    ):
        response = await _report(
            client,
            scene["member"],
            target_type=target_type,
            target_id=target_id or scene["member"].user.id,
            reason="hate",
        )
        assert response.status_code == status_code, (target_type, target_id)
        assert response.json()["detail"] == detail, (target_type, target_id)

    # A listing the catalog holds resolves, and only then does the report go
    # looking for somewhere to land; one it does not hold is refused first.
    listing = await create_marketplace_listing(
        session, uid="RPRTMKT0000002", public_id="acme.real"
    )
    await set_rls_context(session, Unattributed())
    real = await _report(
        client,
        scene["member"],
        target_type="marketplace_listing",
        target_id=listing.id,
        reason="spam",
    )
    missing = await _report(
        client,
        scene["member"],
        target_type="marketplace_listing",
        target_id=999_999,
        reason="spam",
    )
    assert real.status_code == 503, real.text
    assert missing.status_code == 404, missing.text

    # Grants on every resource is a wider question than grants on one: the
    # aggregate asks about resources the reader may not reach at all, so it
    # takes the standing the moderation tables take — which a guild admin
    # holds without being in the initiative.
    url = _sharing_url(scene)
    assert (await client.get(url, headers=scene["member"].headers)).status_code == 404
    response = await client.get(url, headers=scene["mod"].headers)
    assert response.status_code == 200
    # The fixture shares its project with the whole initiative.
    project = next(
        i for i in response.json()["items"] if i["resource_type"] == "project"
    )
    assert project["all_initiative_members"] is True
    assert project["name"]
    admin = await create_user(session)
    await create_guild_membership(
        session, user=admin, guild=scene["guild"], role=CommunityRole.admin
    )
    await set_rls_context(session, Unattributed())
    response = await client.get(url, headers=get_auth_headers(admin))
    assert response.status_code == 200

    await _report_comment(client, scene, reason="harassment")
    await set_rls_context(session, SystemGuild(scene["guild"].id))
    comment = await session.get(Comment, scene["comment"].id)
    await session.delete(comment)
    await session.commit()
    await set_rls_context(session, Unattributed())
    listed = await client.get(_reports_url(scene), headers=scene["mod"].headers)
    item = listed.json()["items"][0]
    assert item["target_excerpt"] is None
    assert item["target_link"] is None


async def test_settling_closes_it_and_answers_with_the_whole_card(
    client, session, scene
):
    """The page replaces the card with this reply, so it carries everything the
    card did — the decision, the reporters behind it, and the reported thing.
    Only a moderator settles it, and only once; to an ordinary member RLS hides
    the row, so it is not there to settle. A reported task is addressed by its
    project, as every kind is."""
    report_id = await _filed_report_id(client, session, scene, detail="Nonsense.")
    url = f"/api/v1/c/{scene['guild'].id}/reports/{report_id}/settle"

    response = await client.post(
        url, json={"outcome": "dismissed"}, headers=scene["member"].headers
    )
    assert response.status_code == 404

    response = await client.post(
        url,
        json={"outcome": ReportOutcome.dismissed.value, "note": "Looked; fine."},
        headers=scene["mod"].headers,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "dismissed"
    assert body["decided_by"] == scene["mod"].user.id
    assert body["decided_at"] is not None
    assert body["reporter_count"] == 1
    assert body["details"] == ["Nonsense."]
    assert body["target_excerpt"] == scene["comment"].content

    second = await client.post(
        url, json={"outcome": "content_removed"}, headers=scene["mod"].headers
    )
    assert second.status_code == 400
    assert second.json()["detail"] == "MODERATION_REPORT_ALREADY_SETTLED"

    filed = await _report_comment(
        client, scene, target_type="task", target_id=scene["task"].id
    )
    assert filed.status_code == 202, filed.text
    listed = await client.get(_reports_url(scene), headers=scene["mod"].headers)
    (item,) = listed.json()["items"]
    assert item["target_excerpt"] == scene["task"].title
    assert item["target_link"] == {
        "entity_type": "task",
        "entity_id": scene["task"].id,
        "tool": Tool.project.value,
        "tool_id": scene["task"].project_id,
    }


async def test_what_no_community_owns_goes_to_the_platform(
    client, session, scene, operations, capfd
):
    """A reporter who cannot see the thing in a named community cannot report
    it there (ids are unique only within a schema). A community's own
    moderation decisions are not the platform's record: filing a report and
    settling it adds nothing to the audit stream — asserted against the stream
    rather than the event registry, so a decision that started writing one
    would fail here whichever it chose. What no community owns — a username,
    any account's profile (everyone's to read, so everyone's to report), a
    listing in the server's catalog, a community itself — lands as an ordinary
    intake case in the operations community, naming what it is about. A
    community the reporter cannot see answers as a missing one does."""
    outsider = await create_user(session)
    await set_rls_context(session, Unattributed())
    response = await client.post(
        "/api/v1/me/tickets",
        data={
            "payload": json.dumps(
                {
                    "stream": "moderation",
                    "target_type": "comment",
                    "target_id": scene["comment"].id,
                    "reason": "spam",
                    "community_id": scene["guild"].id,
                }
            )
        },
        headers=get_auth_headers(outsider),
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "MODERATION_TARGET_NOT_FOUND"
    await set_rls_context(session, SystemGuild(scene["guild"].id))
    assert (await session.exec(select(ModerationReport))).all() == []
    await set_rls_context(session, Unattributed())

    capfd.readouterr()
    report_id = await _filed_report_id(
        client, session, scene, reason="harassment", detail="This is abusive."
    )
    settle = await client.post(
        f"/api/v1/c/{scene['guild'].id}/reports/{report_id}/settle",
        json={"outcome": "content_removed", "note": "Taken down."},
        headers=scene["mod"].headers,
    )
    assert settle.status_code == 200, settle.text
    added = emitted(capfd)
    assert added == [], (
        "a community's moderation wrote to the platform audit log: "
        f"{[row['event_type'] for row in added]}"
    )

    async def cases() -> dict[int, tuple[str, str]]:
        await set_rls_context(session, SystemGuild(operations["guild"].id))
        found = (
            await session.exec(
                select(Task.id, Task.title, Task.description).where(
                    Task.project_id == operations["project"].id
                )
            )
        ).all()
        await set_rls_context(session, Unattributed())
        return {key: (title, description or "") for key, title, description in found}

    async def report_to_platform(**body) -> tuple[int, str, str]:
        """File a report and return the one case it opened."""
        before = await cases()
        response = await _report(client, scene["member"], **body)
        assert response.status_code == 202, response.text
        assert response.json()["venue"] == ReportVenue.platform.value
        (opened,) = [
            (key, *case) for key, case in (await cases()).items() if key not in before
        ]
        return opened

    _, title, _ = await report_to_platform(
        target_type="username", target_id=scene["member"].user.id, reason="hate"
    )
    assert "username" in title

    stranger = await create_user(session)
    await set_rls_context(session, Unattributed())
    for target in (scene["mod"].user, stranger):
        await report_to_platform(
            target_type="user_profile", target_id=target.id, reason="harassment"
        )

    listing = await create_marketplace_listing(
        session,
        uid="RPRTMKT0000001",
        public_id="acme.reported",
        publisher="Acme",
    )
    await set_rls_context(session, Unattributed())
    _, title, description = await report_to_platform(
        target_type="marketplace_listing",
        target_id=listing.id,
        reason="spam",
        detail="Not what it says it is.",
        community_id=scene["guild"].id,
    )
    assert "marketplace_listing" in title
    assert "acme.reported" in description
    assert "Acme" in description

    task_id, _, _ = await report_to_platform(
        target_type="guild", target_id=scene["guild"].id, reason="hate"
    )
    await set_rls_context(session, SystemGuild(operations["guild"].id))
    subject_guild = (
        await session.exec(
            select(MetadataValue.value_number)
            .join(
                MetadataDefinition,
                MetadataDefinition.id == MetadataValue.property_id,
            )
            .where(MetadataValue.entity_type == "task")
            .where(MetadataValue.entity_id == task_id)
            .where(MetadataDefinition.name == CaseField.subject_guild.value)
        )
    ).one()
    assert int(subject_guild) == scene["guild"].id

    await set_rls_context(session, Unattributed())
    hidden = await create_guild(session, creator=stranger)
    await set_rls_context(session, Unattributed())
    hidden_response = await _report(
        client,
        scene["member"],
        target_type="guild",
        target_id=hidden.id,
        reason="hate",
    )
    missing_response = await _report(
        client,
        scene["member"],
        target_type="guild",
        target_id=999_999,
        reason="hate",
    )
    assert hidden_response.status_code == missing_response.status_code == 404
    assert hidden_response.json() == missing_response.json()


async def test_escalating_opens_a_platform_case(client, session, scene, operations):
    """The one crossing between the two shapes, carrying the reporters."""
    report_id = await _filed_report_id(
        client, session, scene, reason="harassment", detail="They posted my address."
    )

    response = await client.post(
        f"/api/v1/c/{scene['guild'].id}/reports/{report_id}/settle",
        json={"outcome": "escalated", "note": "Not ours to settle."},
        headers=scene["mod"].headers,
    )
    assert response.status_code == 200
    assert response.json()["outcome"] == "escalated"

    await set_rls_context(session, SystemGuild(operations["guild"].id))
    task = (
        await session.exec(
            select(Task).where(Task.project_id == operations["project"].id)
        )
    ).one()
    assert "comment" in task.title
    # The reporters travel with an escalation: the platform is where good
    # faith is judged.
    assert str(scene["member"].user.id) in (task.description or "")
    # And so do their own words, which are what the platform judges.
    assert "They posted my address." in (task.description or "")
    # Named with its community, since content ids are numbered per community.
    case = (await session.exec(select(IntakeCase))).one()
    assert case.dedupe_key == (
        f"report:{scene['guild'].id}:comment:{scene['comment'].id}"
    )
