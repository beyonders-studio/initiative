"""What a community's own surfaces write down.

Every record here is staged on the session that performs the action, inside the
transaction that performs it, and carries the guild it happened in — which is
the column an operator reads the log by. The negatives matter as much: a
request that was refused, and a write that changed nothing, leave no record.
"""

from __future__ import annotations

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.models.platform.guild import CommunityRole
from app.testing import emitted
from app.testing.factories import (
    create_auth_provider,
    create_guild,
    create_guild_membership,
    create_guild_provider_connection,
    create_user,
    get_auth_token,
)


def _where(row) -> tuple:
    """The four columns every record is read by."""
    return (
        row["actor_user_id"],
        row["target_user_id"],
        row["guild_id"],
        row["target"],
    )


async def _guild_with_admin(
    session: AsyncSession, *, role: CommunityRole = CommunityRole.admin, **overrides
):
    admin = await create_user(session)
    guild = await create_guild(session, creator=admin, **overrides)
    await create_guild_membership(session, user=admin, guild=guild, role=role)
    return admin, guild


# --- settings ---------------------------------------------------------------


async def test_each_settings_area_and_the_sign_in_requirement_is_recorded(
    client: AsyncClient, session: AsyncSession, capfd
):
    """Retention is its own area and, a number, carries both sides of it; the
    seat's own switches are recorded area by area; setting and clearing a
    sign-in requirement is recorded. Restating any of them records nothing."""
    admin, guild = await _guild_with_admin(session, role=CommunityRole.superadmin)
    admin_id, guild_id = admin.id, guild.id
    provider = await create_auth_provider(session, slug="corp")
    provider_id = provider.id
    await create_guild_provider_connection(session, guild=guild, provider=provider)
    headers = {
        "Authorization": "Bearer "
        + get_auth_token(admin, satisfied_providers=[provider_id])
    }
    where = (admin_id, None, guild_id, {"type": "guild", "id": guild_id})
    capfd.readouterr()

    response = await client.patch(
        f"/api/v1/communities/{guild_id}",
        headers=headers,
        json={"retention_days": 30},
    )
    assert response.status_code == 200, response.text
    push = await client.patch(
        f"/api/v1/communities/{guild_id}/auth-settings",
        headers=headers,
        json={"allow_push_notifications": False},
    )
    assert push.status_code == 200, push.text
    session_limit = await client.patch(
        f"/api/v1/communities/{guild_id}/auth-settings",
        headers=headers,
        json={"enforce_compliance_session": True},
    )
    assert session_limit.status_code == 200, session_limit.text

    rows = emitted(capfd, AuditEventType.GUILD_SETTINGS_CHANGED)
    assert [_where(row) for row in rows] == [where] * 3
    assert [row["detail"] for row in rows] == [
        {
            "area": "retention",
            "changed": ["retention_days"],
            "values": {"retention_days": {"from": 90, "to": 30}},
        },
        {
            "area": "notifications",
            "changed": ["allow_push_notifications"],
            "values": {"allow_push_notifications": {"from": True, "to": False}},
        },
        {
            "area": "session_limit",
            "changed": ["enforce_compliance_session"],
            "values": {"enforce_compliance_session": {"from": False, "to": True}},
        },
    ]

    again = await client.patch(
        f"/api/v1/communities/{guild_id}/auth-settings",
        headers=headers,
        json={"allow_push_notifications": False},
    )
    assert again.status_code == 200, again.text
    assert emitted(capfd, AuditEventType.GUILD_SETTINGS_CHANGED) == []

    body = {"policy": "required", "provider_id": provider_id}
    required = await client.patch(
        f"/api/v1/communities/{guild_id}/auth-settings",
        headers=headers,
        json={"auth_policy": body},
    )
    assert required.status_code == 200, required.text
    rows = emitted(capfd, AuditEventType.GUILD_AUTH_POLICY_CHANGED)
    assert [_where(row) for row in rows] == [where]
    assert rows[0]["detail"] == {
        "from": "open",
        "to": "required",
        "provider_id": provider_id,
        "require_methods": [],
    }

    restated = await client.patch(
        f"/api/v1/communities/{guild_id}/auth-settings",
        headers=headers,
        json={"auth_policy": body},
    )
    assert restated.status_code == 200, restated.text
    assert emitted(capfd, AuditEventType.GUILD_AUTH_POLICY_CHANGED) == []

    cleared = await client.patch(
        f"/api/v1/communities/{guild_id}/auth-settings",
        headers=headers,
        json={"auth_policy": {"policy": "open"}},
    )
    assert cleared.status_code == 200, cleared.text
    rows = emitted(capfd, AuditEventType.GUILD_AUTH_POLICY_CHANGED)
    assert rows[-1]["detail"] == {
        "from": "required",
        "to": "open",
        "provider_id": None,
        "require_methods": [],
    }
