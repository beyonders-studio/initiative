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


async def test_a_new_initiative_pins_its_projects_and_nothing_else(
    client: AsyncClient, acting_user
):
    admin = await acting_user(guild_role=CommunityRole.admin)
    response = await client.post(
        admin.g("/initiatives/"), json={"name": "Fresh"}, headers=admin.headers
    )
    assert response.status_code == 201, response.text
    auto_pin = response.json()["auto_pin"]
    assert auto_pin[Tool.project.value] is True
    assert {kind for kind, on in auto_pin.items() if on} == {Tool.project.value}


async def test_a_tool_made_where_its_kind_pins_is_pinned_but_not_a_template(
    client: AsyncClient, acting_user
):
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    body = await _auto_pin(client, manager, Tool.project.value, True)
    assert body["auto_pin"][Tool.project.value] is True
    made = await client.post(
        manager.g("/projects/"),
        json={"name": "Pinned", "initiative_id": manager.initiative.id},
        headers=manager.headers,
    )
    assert made.status_code == 201, made.text
    template = await client.post(
        manager.g("/projects/"),
        json={
            "name": "Blueprint",
            "initiative_id": manager.initiative.id,
            "is_template": True,
        },
        headers=manager.headers,
    )
    assert template.status_code == 201, template.text

    assert await _pins(client, manager) == [(Tool.project.value, made.json()["id"])]


async def test_nothing_is_pinned_where_the_initiative_does_not_pin_its_kind(
    client: AsyncClient, acting_user
):
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    body = await _auto_pin(client, manager, Tool.project.value, False)
    assert body["auto_pin"][Tool.project.value] is False
    made = await client.post(
        manager.g("/projects/"),
        json={"name": "Unpinned", "initiative_id": manager.initiative.id},
        headers=manager.headers,
    )
    assert made.status_code == 201, made.text

    assert await _pins(client, manager) == []


async def test_a_pin_shows_only_to_whoever_can_read_its_tool(
    client: AsyncClient, session: AsyncSession, acting_user
):
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    member = await acting_user(
        guild=manager.guild, initiative=manager.initiative, initiative_role="member"
    )
    private = await create_project(session, manager.initiative, manager.user)
    shared = await create_project(session, manager.initiative, manager.user)
    await create_resource_grant(session, shared, all_initiative_members=True)
    for project in (private, shared):
        response = await _pin(
            client, manager, manager.initiative.id, Tool.project.value, project.id
        )
        assert response.status_code == 200, response.text

    assert await _pins(client, manager) == [
        (Tool.project.value, private.id),
        (Tool.project.value, shared.id),
    ]
    assert await _pins(client, member) == [(Tool.project.value, shared.id)]


async def test_only_whoever_manages_the_initiative_pins(
    client: AsyncClient, session: AsyncSession, acting_user
):
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    member = await acting_user(
        guild=manager.guild, initiative=manager.initiative, initiative_role="member"
    )
    project = await create_project(session, manager.initiative, member.user)

    response = await _pin(
        client, member, manager.initiative.id, Tool.project.value, project.id
    )
    assert response.status_code == 403
    assert response.json()["detail"] == InitiativeMessages.MANAGER_REQUIRED
    assert await _pins(client, member) == []


async def test_a_tool_of_another_initiative_is_not_pinned_here(
    client: AsyncClient, session: AsyncSession, acting_user
):
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    elsewhere = await create_initiative(session, manager.guild, manager.user)
    project = await create_project(session, elsewhere, manager.user)

    response = await _pin(
        client, manager, manager.initiative.id, Tool.project.value, project.id
    )
    assert response.status_code == 400
    assert response.json()["detail"] == InitiativeMessages.PIN_OTHER_INITIATIVE


async def test_unpinning_takes_a_tool_off_the_list(
    client: AsyncClient, session: AsyncSession, acting_user
):
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    project = await create_project(session, manager.initiative, manager.user)
    await _pin(client, manager, manager.initiative.id, Tool.project.value, project.id)

    response = await client.delete(
        manager.g(f"/initiatives/{manager.initiative.id}/pins/project/{project.id}"),
        headers=manager.headers,
    )
    assert response.status_code == 200, response.text
    assert response.json() == []


async def test_setting_the_list_pins_what_it_names_and_unpins_the_rest(
    client: AsyncClient, session: AsyncSession, acting_user
):
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    first, second, third = [
        await create_project(session, manager.initiative, manager.user)
        for _ in range(3)
    ]
    await _pin(client, manager, manager.initiative.id, Tool.project.value, first.id)
    await _pin(client, manager, manager.initiative.id, Tool.project.value, second.id)

    response = await client.put(
        manager.g(f"/initiatives/{manager.initiative.id}/pins"),
        json={
            "pins": [
                {"entity_type": Tool.project.value, "entity_id": third.id},
                {"entity_type": Tool.project.value, "entity_id": first.id},
            ]
        },
        headers=manager.headers,
    )
    assert response.status_code == 200, response.text
    assert await _pins(client, manager) == [
        (Tool.project.value, first.id),
        (Tool.project.value, third.id),
    ]


async def test_each_reader_sees_pins_in_their_own_order_of_the_tool(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """What is pinned is the initiative's; the order is each reader's, the one
    they dragged the tool's list into, as projects always were."""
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


async def test_any_tool_keeps_the_readers_own_order(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Dragging a tool's cards puts its list in the reader's order, as a
    project's always did."""
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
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


async def test_setting_the_list_leaves_a_pin_the_writer_cannot_read(
    client: AsyncClient, session: AsyncSession, acting_user
):
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    other = await acting_user(guild=manager.guild, initiative=manager.initiative)
    private = await create_project(session, manager.initiative, manager.user)
    await _pin(client, manager, manager.initiative.id, Tool.project.value, private.id)

    response = await client.put(
        other.g(f"/initiatives/{manager.initiative.id}/pins"),
        json={"pins": []},
        headers=other.headers,
    )
    assert response.status_code == 200, response.text
    assert await _pins(client, manager) == [(Tool.project.value, private.id)]


async def test_a_tool_moved_to_another_initiative_loses_its_pin(
    client: AsyncClient, session: AsyncSession, acting_user
):
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    elsewhere = await create_initiative(session, manager.guild, manager.user)
    project = await create_project(session, manager.initiative, manager.user)
    await _pin(client, manager, manager.initiative.id, Tool.project.value, project.id)

    await route_session_to_guild(session, manager.guild.id)
    await session.exec(
        update(Project)
        .where(col(Project.id) == project.id)
        .values(initiative_id=elsewhere.id)
    )
    await session.commit()

    await route_session_to_guild(session, manager.guild.id)
    left = (
        await session.exec(
            select(InitiativePin).where(col(InitiativePin.entity_id) == project.id)
        )
    ).all()
    assert left == []


async def test_the_project_api_pins_through_the_initiative(
    client: AsyncClient, session: AsyncSession, acting_user
):
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    project = await create_project(session, manager.initiative, manager.user)
    url = manager.g(f"/projects/{project.id}")

    response = await client.patch(url, json={"pinned": True}, headers=manager.headers)
    assert response.status_code == 200, response.text
    assert response.json()["pinned_at"] is not None
    assert await _pins(client, manager) == [(Tool.project.value, project.id)]

    response = await client.patch(url, json={"pinned": False}, headers=manager.headers)
    assert response.status_code == 200, response.text
    assert response.json()["pinned_at"] is None
    assert await _pins(client, manager) == []


async def test_a_tool_made_a_template_is_unpinned_and_a_template_is_not_pinned(
    client: AsyncClient, session: AsyncSession, acting_user
):
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    project = await create_project(session, manager.initiative, manager.user)
    await _pin(client, manager, manager.initiative.id, Tool.project.value, project.id)

    await route_session_to_guild(session, manager.guild.id)
    await session.exec(
        update(Project).where(col(Project.id) == project.id).values(is_template=True)
    )
    await session.commit()
    assert await _pins(client, manager) == []

    response = await _pin(
        client, manager, manager.initiative.id, Tool.project.value, project.id
    )
    assert response.status_code == 400
    assert response.json()["detail"] == InitiativeMessages.PIN_TEMPLATE


async def test_a_tool_whose_list_keeps_no_reader_order_is_not_reordered(
    client: AsyncClient, acting_user
):
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    response = await client.post(
        manager.g("/tools/post/reorder"), json={"ids": []}, headers=manager.headers
    )
    assert response.status_code == 404


def test_every_tool_a_reader_orders_reads_their_order_first():
    """A tool that takes a reader's order is one whose list reads it."""
    from app.api.v1.tenant_endpoints.tool_lists import READER_ORDERED, TOOL_LISTS

    for tool in READER_ORDERED:
        assert TOOL_LISTS[tool].refine is not None, tool
