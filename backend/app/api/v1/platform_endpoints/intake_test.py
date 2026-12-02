"""The owner's intake settings, and who can read what lands through them."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlmodel import select

from app.api.v1.platform_endpoints.tickets_feedback_test import cloud  # noqa: F401
from app.core.intake import IntakeStream, offered_streams
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.platform.app_setting import AppSetting
from app.models.platform.guild import CommunityRole, Guild
from app.models.platform.user import User
from app.models.tenant.initiative import Initiative
from app.models.tenant.project import Project
from app.models.tenant.task import Task
from app.services.platform import intake as intake_service
from app.testing import (
    create_guild,
    create_guild_membership,
    create_initiative,
    create_project,
    create_user,
    get_auth_headers,
    route_session_to_guild,
)


@pytest.fixture
async def owner(session, acting_user):
    """A platform owner, and a guild they can point operations at.

    Ids rather than ORM rows: these endpoints run on the system session, which
    in tests IS this session, and routing it into a guild schema expunges the
    identity map. A detached row refreshed afterwards would read against the
    wrong search_path.
    """
    actor = await acting_user("owner")
    guild_owner = await create_user(session)
    guild = await create_guild(session, creator=guild_owner)
    initiative = await create_initiative(session, guild, guild_owner)
    ids = {
        "actor": actor,
        "guild_id": guild.id,
        "initiative_id": initiative.id,
        "guild_owner_id": guild_owner.id,
    }
    await set_rls_context(session, Unattributed())
    return ids


async def _point(client, owner) -> None:
    response = await client.put(
        "/api/v1/settings/intake/community",
        json={"community_id": owner["guild_id"]},
        headers=owner["actor"].headers,
    )
    assert response.status_code == 200, response.text


async def _blueprint(client, owner, stream: str):
    return await client.post(
        f"/api/v1/settings/intake/{stream}/blueprint",
        json={"initiative_id": owner["initiative_id"]},
        headers=owner["actor"].headers,
    )


async def _statuses(client, owner, project_id: int) -> dict[int, str]:
    """The project's statuses by id, as the options offer them."""
    options = (
        await client.get(
            "/api/v1/settings/intake/options", headers=owner["actor"].headers
        )
    ).json()
    return {
        status["id"]: status["name"]
        for initiative in options["initiatives"]
        for project in initiative["projects"]
        if project["id"] == project_id
        for status in project["statuses"]
    }


async def test_nothing_binds_until_a_community_is_named(client, session, owner):
    """Every stream is listed, off, and nothing is offered before a community
    is named; once one is, ``ON DELETE SET NULL`` leaves nothing naming it
    after it goes."""
    headers = owner["actor"].headers
    response = await client.get("/api/v1/settings/intake", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["operations_community_id"] is None
    assert {b["stream"] for b in body["bindings"]} == {
        s.value for s in offered_streams()
    }
    assert all(b["enabled"] is False for b in body["bindings"])
    options = await client.get("/api/v1/settings/intake/options", headers=headers)
    assert options.status_code == 200
    assert options.json()["initiatives"] == []

    for path, json, status, detail in (
        ("community", {"community_id": 99_999}, 404, "COMMUNITY_NOT_FOUND"),
        ("support", {"project_id": 1}, 400, "INTAKE_NO_OPERATIONS_COMMUNITY"),
        ("rumours", {"project_id": 1}, 404, "INTAKE_UNKNOWN_STREAM"),
    ):
        response = await client.put(
            f"/api/v1/settings/intake/{path}", json=json, headers=headers
        )
        assert response.status_code == status, path
        assert response.json()["detail"] == detail

    await _point(client, owner)
    await set_rls_context(session, Unattributed())
    await session.exec(
        text("DELETE FROM public.guilds WHERE id = :gid").bindparams(
            gid=owner["guild_id"]
        )
    )
    await session.commit()

    row = (await session.exec(select(AppSetting).where(AppSetting.id == 1))).one()
    assert row.operations_guild_id is None


async def test_contacts_fall_back_to_the_general_one_and_never_to_another(
    client, session, owner
):
    """Contacts need no community named. A stream without a conversation, set
    up from its blueprint, names no status that waits on its filer."""
    headers = owner["actor"].headers
    body = (await client.get("/api/v1/settings/intake", headers=headers)).json()
    assert body["general_contact_email"] is None
    assert body["contact_emails"] == {}
    invalid = await client.put(
        "/api/v1/settings/intake/contact",
        headers=headers,
        json={"email": "not an address"},
    )
    assert invalid.status_code == 422
    unknown = await client.put(
        "/api/v1/settings/intake/billing/contact",
        headers=headers,
        json={"email": "ops@example.com"},
    )
    assert unknown.status_code == 404

    await set_rls_context(session, Unattributed())
    assert await intake_service.contact_for(session, IntakeStream.moderation) is None

    await client.put(
        "/api/v1/settings/intake/support/contact",
        headers=headers,
        json={"email": "help@example.com"},
    )
    await set_rls_context(session, Unattributed())
    session.expire_all()
    assert await intake_service.contact_for(session, IntakeStream.moderation) is None
    assert (
        await intake_service.contact_for(session, IntakeStream.support)
        == "help@example.com"
    )

    response = await client.put(
        "/api/v1/settings/intake/contact",
        headers=headers,
        json={"email": "ops@example.com"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["general_contact_email"] == "ops@example.com"
    await set_rls_context(session, Unattributed())
    session.expire_all()
    assert (
        await intake_service.contact_for(session, IntakeStream.moderation)
        == "ops@example.com"
    )
    assert (
        await intake_service.contact_for(session, IntakeStream.support)
        == "help@example.com"
    )

    response = await client.put(
        "/api/v1/settings/intake/moderation/contact",
        headers=headers,
        json={"email": "trust@example.com"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["contact_emails"] == {
        "moderation": "trust@example.com",
        "support": "help@example.com",
    }
    response = await client.put(
        "/api/v1/settings/intake/moderation/contact",
        headers=headers,
        json={"email": None},
    )
    assert response.json()["contact_emails"] == {"support": "help@example.com"}
    assert response.json()["general_contact_email"] == "ops@example.com"
    response = await client.put(
        "/api/v1/settings/intake/contact", headers=headers, json={"email": None}
    )
    assert response.json()["general_contact_email"] is None

    await _point(client, owner)
    bound = (await _blueprint(client, owner, "moderation")).json()
    assert bound["awaiting_filer_status_id"] is None
    assert bound["active_status_id"] is None


async def test_a_security_case_is_read_only_by_its_initiative(client, session, owner):
    """Set up from its blueprint, a stream that holds a conversation names a
    status for each role, so its filers can be told a case is waiting on them
    from the start. A case filed now lands in what the blueprint produced, and
    gate 2 is unchanged: the bound project's initiative is who reads it."""
    await _point(client, owner)
    response = await _blueprint(client, owner, "security")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stream"] == "security"
    assert body["project_name"] == "Security"
    assert body["enabled"] is True
    assert body["initiative_id"] == owner["initiative_id"]
    statuses = await _statuses(client, owner, body["project_id"])
    assert statuses[body["awaiting_filer_status_id"]] == "Waiting on requester"
    assert statuses[body["active_status_id"]] == "Requester replied"

    outcome = await intake_service.open_case(
        IntakeStream.security, title="Refused sign-ins", body="Ten in fifteen minutes."
    )
    assert outcome is not None
    await set_rls_context(session, SystemGuild(owner["guild_id"]))
    task = (await session.exec(select(Task).where(Task.id == outcome.task_id))).one()
    assert task.project_id == body["project_id"]

    await set_rls_context(session, Unattributed())
    outsider = await create_user(session)
    guild = (
        await session.exec(select(Guild).where(Guild.id == owner["guild_id"]))
    ).one()
    await create_guild_membership(
        session, user=outsider, guild=guild, role=CommunityRole.member
    )
    response = await client.get(
        f"/api/v1/c/{owner['guild_id']}/tasks/{outcome.task_id}",
        headers=get_auth_headers(outsider),
    )
    assert response.status_code == 404


async def test_a_binding_takes_only_a_live_project_and_its_own_statuses_and_types(
    client, session, owner
):
    """Feedback goes to Initiative Cloud from every other server, which lists
    no Feedback board, binds none and keeps no address for one. Security keeps
    to itself, in either order: neither beside support, nor support beside it.
    Archived content takes no writes, so a case could never land there."""
    headers = owner["actor"].headers
    await _point(client, owner)
    listed = await client.get("/api/v1/settings/intake", headers=headers)
    assert "feedback" not in {b["stream"] for b in listed.json()["bindings"]}
    assert listed.json()["feedback_enabled"] is True
    for method, path, body in (
        ("POST", "feedback/blueprint", {"initiative_id": owner["initiative_id"]}),
        ("PUT", "feedback", {"project_id": 1}),
        ("PUT", "feedback/contact", {"email": "ideas@example.org"}),
    ):
        response = await client.request(
            method, f"/api/v1/settings/intake/{path}", json=body, headers=headers
        )
        assert response.status_code == 404, path

    created = await _blueprint(client, owner, "support")
    assert created.status_code == 200, created.text
    bound = created.json()
    project_id = bound["project_id"]
    statuses = await _statuses(client, owner, project_id)
    assert statuses[bound["awaiting_filer_status_id"]] == "Waiting on requester"
    assert statuses[bound["active_status_id"]] == "Requester replied"
    options = await client.get("/api/v1/settings/intake/options", headers=headers)
    mine = next(
        i for i in options.json()["initiatives"] if i["id"] == owner["initiative_id"]
    )
    project = next(p for p in mine["projects"] if p["id"] == project_id)
    # The blueprint's columns, so the landing-status picker has something to
    # offer, and its types, for the type a case is.
    assert [s["name"] for s in project["statuses"]] == [
        "Triage",
        "Investigating",
        "Waiting on requester",
        "Requester replied",
        "Resolved",
    ]
    assert [t["name"] for t in project["task_types"]] == [
        "Task",
        "Bug",
        "Idea",
        "Milestone",
    ]

    refused = await _blueprint(client, owner, "security")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "INTAKE_INITIATIVE_SHARED"
    refused = await client.put(
        "/api/v1/settings/intake/moderation",
        json={"project_id": project_id},
        headers=headers,
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == "INTAKE_INITIATIVE_SHARED"

    from app.models.tenant.task import TaskStatus
    from app.services.tenant import task_statuses as task_statuses_service
    from app.services.tenant import task_types as task_types_service

    await route_session_to_guild(session, owner["guild_id"])
    initiative = (
        await session.exec(
            select(Initiative).where(Initiative.id == owner["initiative_id"])
        )
    ).one()
    guild_owner = (
        await session.exec(select(User).where(User.id == owner["guild_owner_id"]))
    ).one()
    elsewhere = await create_project(session, initiative, guild_owner)
    shelved = await create_project(
        session, initiative, guild_owner, archived_at=datetime.now(UTC)
    )
    shelved_id = shelved.id
    await task_statuses_service.ensure_default_statuses(
        session, elsewhere.id, locale="en"
    )
    foreign_type = (
        await task_types_service.ensure_default_types(
            session, elsewhere.id, locale="en"
        )
    )[1]
    bug = (
        await task_types_service.ensure_default_types(session, project_id, locale="en")
    )[1]
    await session.commit()
    foreign_status = (
        await session.exec(
            select(TaskStatus).where(TaskStatus.project_id == elsewhere.id)
        )
    ).first()
    assert foreign_status is not None
    foreign_status_id, foreign_type_id = foreign_status.id, foreign_type.id
    bug_id, bug_name = bug.id, bug.name
    await set_rls_context(session, Unattributed())

    for body, detail in (
        (
            {"project_id": project_id, "default_status_id": foreign_status_id},
            "INTAKE_STATUS_NOT_IN_PROJECT",
        ),
        (
            {"project_id": project_id, "task_type_id": foreign_type_id},
            "INTAKE_TYPE_NOT_IN_PROJECT",
        ),
        ({"project_id": shelved_id}, "INTAKE_PROJECT_NOT_LIVE"),
    ):
        response = await client.put(
            "/api/v1/settings/intake/support", json=body, headers=headers
        )
        assert response.status_code == 400, body
        assert response.json()["detail"] == detail

    typed = await client.put(
        "/api/v1/settings/intake/support",
        json={"project_id": project_id, "task_type_id": bug_id},
        headers=headers,
    )
    assert typed.status_code == 200, typed.text
    assert (typed.json()["task_type_id"], typed.json()["task_type_name"]) == (
        bug_id,
        bug_name,
    )


async def test_cases_follow_the_binding(client, session, owner):
    """Cases are keyed by project. Unbinding keeps the history, so rebinding
    the same project finds the open case; repointing starts fresh in the new
    project; clearing the community stops every stream, and pointing back
    restores what was there; a project archived later shows as archived and
    takes no case."""
    headers = owner["actor"].headers
    await _point(client, owner)
    created = await _blueprint(client, owner, "support")
    assert created.json()["project_name"] == "Support"
    assert created.json()["project_archived"] is False
    project_id = created.json()["project_id"]
    opened = await intake_service.open_case(
        IntakeStream.support, title="Refused", dedupe_key="refused:42"
    )
    assert opened is not None

    await client.delete("/api/v1/settings/intake/support", headers=headers)
    rebound = await client.put(
        "/api/v1/settings/intake/support",
        json={"project_id": project_id},
        headers=headers,
    )
    assert rebound.status_code == 200
    again = await intake_service.open_case(
        IntakeStream.support, title="Refused", dedupe_key="refused:42"
    )
    assert again is not None
    assert again.opened is False
    assert again.task_id == opened.task_id

    await route_session_to_guild(session, owner["guild_id"])
    initiative = (
        await session.exec(
            select(Initiative).where(Initiative.id == owner["initiative_id"])
        )
    ).one()
    guild_owner = (
        await session.exec(select(User).where(User.id == owner["guild_owner_id"]))
    ).one()
    elsewhere = await create_project(session, initiative, guild_owner)
    elsewhere_id, elsewhere_name = elsewhere.id, elsewhere.name
    await set_rls_context(session, Unattributed())
    repointed = await client.put(
        "/api/v1/settings/intake/support",
        json={"project_id": elsewhere_id},
        headers=headers,
    )
    assert repointed.status_code == 200, repointed.text
    assert repointed.json()["project_id"] == elsewhere_id
    fresh = await intake_service.open_case(
        IntakeStream.support, title="Refused", dedupe_key="refused:42"
    )
    assert fresh is not None
    assert fresh.opened is True
    assert fresh.task_id != opened.task_id
    await set_rls_context(session, SystemGuild(owner["guild_id"]))
    landed = (await session.exec(select(Task).where(Task.id == fresh.task_id))).one()
    assert landed.project_id == elsewhere_id
    await set_rls_context(session, Unattributed())

    assert (
        await intake_service.open_case(IntakeStream.support, title="Help") is not None
    )
    cleared = await client.put(
        "/api/v1/settings/intake/community",
        json={"community_id": None},
        headers=headers,
    )
    assert cleared.status_code == 200
    assert await intake_service.open_case(IntakeStream.support, title="Help") is None
    await _point(client, owner)
    assert (
        await intake_service.open_case(IntakeStream.support, title="Help") is not None
    )

    await set_rls_context(session, SystemGuild(owner["guild_id"]))
    project = (
        await session.exec(select(Project).where(Project.id == elsewhere_id))
    ).one()
    project.archived_at = datetime.now(UTC)
    session.add(project)
    await session.commit()
    await set_rls_context(session, Unattributed())
    listed = await client.get("/api/v1/settings/intake", headers=headers)
    support = next(b for b in listed.json()["bindings"] if b["stream"] == "support")
    assert support["project_archived"] is True
    assert support["project_name"] == elsewhere_name
    # Nothing lands there while it is archived, rather than the database
    # refusing the write.
    assert await intake_service.open_case(IntakeStream.support, title="Help") is None


@pytest.mark.usefixtures("cloud")
async def test_streams_that_do_not_keep_to_themselves_share_an_initiative(
    client, session, owner
):
    """Support, feedback and ideas share freely. The ideas board publishes its
    Published tasks, a blueprint's seed task is not a case, unbinding keeps
    the project, and a shared initiative bound before the rule is left working
    and flagged."""
    headers = owner["actor"].headers
    await _point(client, owner)
    boards = {}
    for stream in ("support", "feedback"):
        response = await _blueprint(client, owner, stream)
        assert response.status_code == 200, response.text
        assert response.json()["shares_initiative"] is False
        boards[stream] = response.json()
    assert boards["feedback"]["last_case_at"] is None

    refused = await client.put(
        "/api/v1/settings/intake/support",
        json={
            "project_id": boards["support"]["project_id"],
            "awaiting_filer_status_id": boards["feedback"]["awaiting_filer_status_id"],
        },
        headers=headers,
    )
    assert refused.status_code == 400
    assert refused.json()["detail"] == "INTAKE_STATUS_NOT_IN_PROJECT"

    await intake_service.open_case(IntakeStream.feedback, title="An idea")
    listed = await client.get("/api/v1/settings/intake", headers=headers)
    feedback = next(b for b in listed.json()["bindings"] if b["stream"] == "feedback")
    assert feedback["last_case_at"] is not None

    ideas = await _blueprint(client, owner, "ideas")
    assert ideas.status_code == 200, ideas.text
    assert ideas.json()["task_type_name"] == "Published"

    unbound = await client.delete("/api/v1/settings/intake/feedback", headers=headers)
    assert unbound.status_code == 204
    assert await intake_service.open_case(IntakeStream.feedback, title="Idea") is None
    await set_rls_context(session, SystemGuild(owner["guild_id"]))
    assert (
        await session.exec(
            select(Project).where(Project.id == boards["feedback"]["project_id"])
        )
    ).one_or_none() is not None

    from app.models.tenant.intake import IntakeBinding

    session.add(
        IntakeBinding(
            stream=IntakeStream.security, project_id=boards["support"]["project_id"]
        )
    )
    await session.commit()
    await set_rls_context(session, Unattributed())

    bindings = {
        b["stream"]: b
        for b in (await client.get("/api/v1/settings/intake", headers=headers)).json()[
            "bindings"
        ]
    }
    assert bindings["security"]["isolated"] is True
    assert bindings["security"]["shares_initiative"] is True
    assert bindings["support"]["shares_initiative"] is True
    assert bindings["feedback"]["shares_initiative"] is False
