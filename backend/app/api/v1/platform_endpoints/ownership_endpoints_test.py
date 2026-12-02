"""The guild-admin ownership screens, over HTTP.

Handing content to somebody is the one place ownership moves by hand, so the
request runs inside the guild's own schema, as that guild's admin. Everything
it reads has to be readable from there — a guild session reads people through
``guild_member_profiles``, not ``users`` — and the service-level tests for
``app.services.tenant.ownership`` run on the setup session, which sees more
than a request does.
"""

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.platform.user import UserStatus
from app.services.tenant import archive as archive_service
from app.services.tenant import ownership as ownership_service
from app.testing import (
    TOOL_FACTORIES,
    create_resource_grant,
    route_session_to_guild,
)


async def _released_project(session: AsyncSession, actor):
    """A project in ``actor``'s initiative that nobody owns."""
    project = await TOOL_FACTORIES[Tool.project](session, actor.initiative, actor.user)
    await route_session_to_guild(session, actor.guild.id)
    await ownership_service.set_resource_owner(
        session, tool=Tool.project, row=project, new_owner=None
    )
    await session.commit()
    return project


async def test_content_is_handed_only_to_an_admin_of_this_community(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The recipient check reads the membership row the query joins to, scoped
    to this community by that table's own policy and named again by the query,
    and the roster view for ``status``, the one thing the membership row
    cannot supply. An ordinary member, an admin of another community and a
    suspended admin are refused alike; an admin of this one claims the unowned
    content, and another admin of it is handed an admin's."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    receiver = await acting_user(
        guild_role=CommunityRole.admin,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="project_manager",
    )
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    elsewhere = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    assert elsewhere.guild.id != admin.guild.id
    frozen = await acting_user(guild_role=CommunityRole.admin, guild=admin.guild)
    frozen.user.status = UserStatus.suspended
    session.add(frozen.user)
    await session.commit()
    project = await _released_project(session, admin)
    claim = f"/api/v1/c/{admin.guild.id}/users/unowned-content/claim"

    for refused in (member, elsewhere, frozen):
        response = await client.post(
            claim, headers=admin.headers, json={"new_owner_id": refused.user.id}
        )
        assert response.status_code == 400, response.text
        assert response.json()["detail"] == "OWNER_MUST_BE_COMMUNITY_ADMIN"

    response = await client.post(
        claim, headers=admin.headers, json={"new_owner_id": admin.user.id}
    )
    assert response.status_code == 200, response.text
    assert response.json()["total"] >= 1, response.text

    await route_session_to_guild(session, admin.guild.id)
    owners = await ownership_service.summarize_unowned_content(
        session, guild_id=admin.guild.id
    )
    assert (Tool.project, project.id) not in {(i.tool.kind, i.id) for i in owners}

    response = await client.post(
        f"/api/v1/c/{admin.guild.id}/users/{admin.user.id}/transfer-ownership",
        headers=admin.headers,
        json={"new_owner_id": receiver.user.id},
    )
    assert response.status_code == 200, response.text
    assert response.json()["total"] >= 1, response.text


async def test_ownership_moves_on_archived_tools(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Who owns a tool is administration, not an edit, so an archive does not
    hold it: every tool can be handed on and claimed while it is archived —
    including to somebody it was already shared with, whose own grant gives way
    to the owner's."""
    owner = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    receiver = await acting_user(
        guild_role=CommunityRole.admin,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="project_manager",
    )
    rows = {
        tool: await TOOL_FACTORIES[tool](session, owner.initiative, owner.user)
        for tool in Tool
    }
    for row in rows.values():
        await create_resource_grant(session, row, user=receiver.user)
    await archive_service.archive_entity(session, owner.initiative)
    await session.commit()

    response = await client.post(
        f"/api/v1/c/{owner.guild.id}/users/{owner.user.id}/transfer-ownership",
        headers=owner.headers,
        json={"new_owner_id": receiver.user.id},
    )
    assert response.status_code == 200, response.text
    assert response.json()["total"] == len(Tool), response.text

    await route_session_to_guild(session, owner.guild.id)
    for tool, row in rows.items():
        await ownership_service.set_resource_owner(
            session, tool=tool, row=row, new_owner=None
        )
    await session.commit()
    response = await client.post(
        f"/api/v1/c/{owner.guild.id}/users/unowned-content/claim",
        headers=owner.headers,
        json={"new_owner_id": owner.user.id},
    )
    assert response.status_code == 200, response.text
    assert response.json()["total"] == len(Tool), response.text
