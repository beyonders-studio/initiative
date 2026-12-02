"""What a guild admin's member screens write down.

A roster leaving as a spreadsheet, somebody being taken off it, and content
changing hands are all guild-scoped, so each record carries the guild it
happened in and runs on the guild-routed session that performs it.
"""

from __future__ import annotations

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.services.tenant import ownership as ownership_service
from app.testing import TOOL_FACTORIES, emitted, route_session_to_guild


def _where(row) -> tuple:
    return (
        row["actor_user_id"],
        row["target_user_id"],
        row["guild_id"],
        row["target"],
    )


async def test_each_member_screen_action_is_recorded_once(
    client: AsyncClient, session: AsyncSession, acting_user, capfd
):
    """Exporting a roster changes nothing, so the record is the whole write the
    request makes, with its count. A transfer records one move counted by
    tool, and a claim the same move with no previous owner to name. Removing a
    member is recorded against the admin who did it. An export that matched
    nobody, a transfer that moved nothing and removing someone who is no
    longer a member record nothing."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    admin_id, member_id, guild_id = admin.user.id, member.user.id, admin.guild.id
    guild_target = {"type": "guild", "id": guild_id}
    await TOOL_FACTORIES[Tool.project](session, admin.initiative, member.user)
    capfd.readouterr()

    # --- the roster leaving as a spreadsheet --------------------------------

    response = await client.get(admin.g("/users/export.csv"), headers=admin.headers)
    assert response.status_code == 200, response.text

    rows = emitted(capfd, AuditEventType.GUILD_MEMBERS_EXPORTED)
    assert [_where(row) for row in rows] == [(admin_id, None, guild_id, guild_target)]
    assert rows[0]["detail"] == {"count": 2}
    assert rows[0]["is_write"] is False

    response = await client.get(
        admin.g("/users/export.csv?user_id=9999999"), headers=admin.headers
    )
    assert response.status_code == 404
    assert emitted(capfd, AuditEventType.GUILD_MEMBERS_EXPORTED) == []

    # --- ownership ----------------------------------------------------------

    for moved in (1, 0):
        response = await client.post(
            admin.g(f"/users/{member_id}/transfer-ownership"),
            headers=admin.headers,
            json={"new_owner_id": admin_id},
        )
        assert response.status_code == 200, response.text
        rows = emitted(capfd, AuditEventType.CONTENT_OWNERSHIP_TRANSFERRED)
        if not moved:
            assert response.json()["total"] == 0
            assert rows == []
            continue
        assert [_where(row) for row in rows] == [(admin_id, member_id, guild_id, None)]
        detail = rows[0]["detail"]
        assert detail["from_user_id"] == member_id
        assert detail["to_user_id"] == admin_id
        assert detail["counts"][Tool.project.value] == 1

    project = await TOOL_FACTORIES[Tool.project](session, admin.initiative, admin.user)
    await route_session_to_guild(session, guild_id)
    await ownership_service.set_resource_owner(
        session, tool=Tool.project, row=project, new_owner=None
    )
    await session.commit()
    capfd.readouterr()

    response = await client.post(
        admin.g("/users/unowned-content/claim"),
        headers=admin.headers,
        json={"new_owner_id": admin_id},
    )
    assert response.status_code == 200, response.text

    rows = emitted(capfd, AuditEventType.CONTENT_OWNERSHIP_TRANSFERRED)
    assert [_where(row) for row in rows] == [
        # Nobody held it, so there is no previous owner to name.
        (admin_id, None, guild_id, None)
    ]
    detail = rows[0]["detail"]
    assert detail["from_user_id"] is None
    assert detail["to_user_id"] == admin_id
    assert detail["counts"][Tool.project.value] == 1

    # --- somebody being taken off the roster --------------------------------

    for present in (True, False):
        response = await client.delete(
            admin.g(f"/users/{member_id}"), headers=admin.headers
        )
        rows = emitted(capfd, AuditEventType.GUILD_MEMBER_REMOVED)
        if not present:
            assert response.status_code == 404
            assert rows == []
            continue
        assert response.status_code == 204, response.text
        assert [_where(row) for row in rows] == [
            (admin_id, member_id, guild_id, guild_target)
        ]
        assert rows[0]["detail"] == {"role": "member", "via": "admin"}
