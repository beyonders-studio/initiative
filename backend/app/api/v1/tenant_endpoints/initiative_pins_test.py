"""An initiative's pins: the tools its sidebar lists beneath each tool's row.

Covers ``GET /initiatives/pins``, pinning and unpinning one tool, setting what
is pinned, each initiative's auto-pin, the project API's ``pinned``, which the
pins now back, and each reader's own order of a tool (``POST
/tools/{tool}/reorder``), which their pins follow. What a reader is shown is
what they can open: a pin is read through the tool it names.
"""

from httpx2 import AsyncClient
from sqlmodel import col, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import InitiativeMessages
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant.initiative_pin import InitiativePin
from app.models.tenant.project import Project
from app.testing import (
    create_initiative,
    create_project,
    create_resource_grant,
    create_wiki,
    route_session_to_guild,
)

PINS = "/initiatives/pins"


async def _auto_pin(client: AsyncClient, manager, kind: str, on: bool) -> dict:
    response = await client.patch(
        manager.g(f"/initiatives/{manager.initiative.id}"),
        json={"auto_pin": {kind: on}},
        headers=manager.headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _pins(client: AsyncClient, actor, initiative_id: int | None = None):
    query = f"?initiative_id={initiative_id}" if initiative_id is not None else ""
    response = await client.get(actor.g(PINS + query), headers=actor.headers)
    assert response.status_code == 200, response.text
    return [(pin["entity_type"], pin["entity_id"]) for pin in response.json()]


async def _pin(
    client: AsyncClient, actor, initiative_id: int, kind: str, entity_id: int
):
    return await client.put(
        actor.g(f"/initiatives/{initiative_id}/pins/{kind}/{entity_id}"),
        headers=actor.headers,
    )


async def test_an_initiative_pins_what_it_makes_where_its_kind_pins(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A new initiative pins its projects and nothing else. A tool made where
    its kind pins is pinned, a template is not, and nothing is pinned where the
    initiative does not pin its kind. The project API's ``pinned`` pins through
    the initiative, and a tool made a template is unpinned and cannot be pinned
    again."""
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=manager.guild)
    fresh = await client.post(
        admin.g("/initiatives/"), json={"name": "Fresh"}, headers=admin.headers
    )
    assert fresh.status_code == 201, fresh.text
    auto_pin = fresh.json()["auto_pin"]
    assert auto_pin[Tool.project.value] is True
    assert {kind for kind, on in auto_pin.items() if on} == {Tool.project.value}

    async def make(name: str, **extra):
        made = await client.post(
            manager.g("/projects/"),
            json={"name": name, "initiative_id": manager.initiative.id, **extra},
            headers=manager.headers,
        )
        assert made.status_code == 201, made.text
        return made.json()["id"]

    body = await _auto_pin(client, manager, Tool.project.value, True)
    assert body["auto_pin"][Tool.project.value] is True
    pinned = await make("Pinned")
    await make("Blueprint", is_template=True)
    assert await _pins(client, manager) == [(Tool.project.value, pinned)]
    body = await _auto_pin(client, manager, Tool.project.value, False)
    assert body["auto_pin"][Tool.project.value] is False
    await make("Unpinned")
    assert await _pins(client, manager) == [(Tool.project.value, pinned)]

    url = manager.g(f"/projects/{pinned}")
    response = await client.patch(url, json={"pinned": False}, headers=manager.headers)
    assert response.status_code == 200, response.text
    assert response.json()["pinned_at"] is None
    assert await _pins(client, manager) == []
    response = await client.patch(url, json={"pinned": True}, headers=manager.headers)
    assert response.status_code == 200, response.text
    assert response.json()["pinned_at"] is not None
    assert await _pins(client, manager) == [(Tool.project.value, pinned)]

    await route_session_to_guild(session, manager.guild.id)
    await session.exec(
        update(Project).where(col(Project.id) == pinned).values(is_template=True)
    )
    await session.commit()
    assert await _pins(client, manager) == []
    response = await _pin(
        client, manager, manager.initiative.id, Tool.project.value, pinned
    )
    assert response.status_code == 400
    assert response.json()["detail"] == InitiativeMessages.PIN_TEMPLATE


async def test_whoever_manages_the_initiative_arranges_its_pins_each_reader_sees_theirs(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Only whoever manages the initiative pins, and only its own tools; a pin
    shows only to whoever can read its tool. Setting the list pins what it
    names and unpins the rest the writer can read, leaving a pin the writer
    cannot read. A tool moved to another initiative loses its pin."""
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    initiative_id = manager.initiative.id
    member = await acting_user(
        guild=manager.guild, initiative=manager.initiative, initiative_role="member"
    )
    other = await acting_user(guild=manager.guild, initiative=manager.initiative)
    elsewhere = await create_initiative(session, manager.guild, manager.user)
    theirs = await create_project(session, manager.initiative, member.user)
    private = await create_project(session, manager.initiative, manager.user)
    shared = await create_project(session, manager.initiative, manager.user)
    third = await create_project(session, manager.initiative, manager.user)
    away = await create_project(session, elsewhere, manager.user)
    await create_resource_grant(session, shared, all_initiative_members=True)
    project = Tool.project.value

    response = await _pin(client, member, initiative_id, project, theirs.id)
    assert response.status_code == 403
    assert response.json()["detail"] == InitiativeMessages.MANAGER_REQUIRED
    assert await _pins(client, member) == []

    for tool in (private, shared):
        response = await _pin(client, manager, initiative_id, project, tool.id)
        assert response.status_code == 200, response.text
    assert await _pins(client, manager) == [(project, private.id), (project, shared.id)]
    assert await _pins(client, member) == [(project, shared.id)]

    response = await _pin(client, manager, initiative_id, project, away.id)
    assert response.status_code == 400
    assert response.json()["detail"] == InitiativeMessages.PIN_OTHER_INITIATIVE

    # Another manager who cannot read the private project clears what they see.
    response = await client.put(
        other.g(f"/initiatives/{initiative_id}/pins"),
        json={"pins": []},
        headers=other.headers,
    )
    assert response.status_code == 200, response.text
    assert await _pins(client, manager) == [(project, private.id)]

    await _pin(client, manager, initiative_id, project, shared.id)
    response = await client.put(
        manager.g(f"/initiatives/{initiative_id}/pins"),
        json={
            "pins": [
                {"entity_type": project, "entity_id": third.id},
                {"entity_type": project, "entity_id": private.id},
            ]
        },
        headers=manager.headers,
    )
    assert response.status_code == 200, response.text
    assert await _pins(client, manager) == [(project, private.id), (project, third.id)]

    response = await client.delete(
        manager.g(f"/initiatives/{initiative_id}/pins/project/{private.id}"),
        headers=manager.headers,
    )
    assert response.status_code == 200, response.text
    assert [(pin["entity_type"], pin["entity_id"]) for pin in response.json()] == [
        (project, third.id)
    ]

    await route_session_to_guild(session, manager.guild.id)
    await session.exec(
        update(Project)
        .where(col(Project.id) == third.id)
        .values(initiative_id=elsewhere.id)
    )
    await session.commit()
    await route_session_to_guild(session, manager.guild.id)
    left = (
        await session.exec(
            select(InitiativePin).where(col(InitiativePin.entity_id) == third.id)
        )
    ).all()
    assert left == []


async def test_each_reader_keeps_their_own_order_of_a_tool_and_its_pins(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """What is pinned is the initiative's; the order is each reader's, the one
    they dragged the tool's list into, as projects always were. Dragging any
    tool's cards puts its list in the reader's order; a tool whose list keeps
    no reader order is not reordered, and every tool that takes a reader's
    order is one whose list reads it."""
    from app.api.v1.tenant_endpoints.tool_lists import READER_ORDERED, TOOL_LISTS

    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    member = await acting_user(
        guild=manager.guild, initiative=manager.initiative, initiative_role="member"
    )
    first, second = [
        await create_project(session, manager.initiative, manager.user)
        for _ in range(2)
    ]
    for project in (first, second):
        await create_resource_grant(session, project, all_initiative_members=True)
        await _pin(
            client, manager, manager.initiative.id, Tool.project.value, project.id
        )

    response = await client.post(
        manager.g("/tools/project/reorder"),
        json={"ids": [second.id, first.id]},
        headers=manager.headers,
    )
    assert response.status_code == 204, response.text
    assert await _pins(client, manager) == [
        (Tool.project.value, second.id),
        (Tool.project.value, first.id),
    ]
    assert await _pins(client, member) == [
        (Tool.project.value, first.id),
        (Tool.project.value, second.id),
    ]

    older = await create_wiki(session, manager.initiative, manager.user, name="Older")
    newer = await create_wiki(session, manager.initiative, manager.user, name="Newer")
    response = await client.post(
        manager.g("/tools/wiki/reorder"),
        json={"ids": [older.id, newer.id]},
        headers=manager.headers,
    )
    assert response.status_code == 204, response.text
    listed = await client.get(
        manager.g(f"/wikis/?initiative_id={manager.initiative.id}"),
        headers=manager.headers,
    )
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()["items"]] == [older.id, newer.id]

    response = await client.post(
        manager.g("/tools/post/reorder"), json={"ids": []}, headers=manager.headers
    )
    assert response.status_code == 404

    unread = [tool for tool in READER_ORDERED if TOOL_LISTS[tool].refine is None]
    assert not unread, unread
