"""What the operator surfaces write down.

An operator reaches accounts and communities they are not in, so what they do
is recorded with the community it touched.
"""

from __future__ import annotations

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.models.platform.guild import CommunityRole
from app.models.platform.user import UserRole
from app.testing import emitted
from app.testing.factories import (
    create_guild,
    create_guild_membership,
    create_user,
    get_auth_headers,
)


def _where(row) -> tuple:
    return (
        row["actor_user_id"],
        row["target_user_id"],
        row["guild_id"],
        row["target"],
    )


async def test_closing_someone_elses_account_is_recorded_against_them(
    client: AsyncClient, session: AsyncSession, capfd
):
    """Deleting yourself from here is refused and records nothing. Closing
    another account is recorded against it, and deactivating or deleting it
    also records every community it left."""
    operator = await create_user(session, role=UserRole.operator)
    operator_id = operator.id
    headers = get_auth_headers(operator)
    owner = await create_user(session)
    guild = await create_guild(session, creator=owner)
    guild_id = guild.id
    await create_guild_membership(
        session, user=owner, guild=guild, role=CommunityRole.superadmin
    )
    capfd.readouterr()

    refused = await client.request(
        "DELETE",
        f"/api/v1/operator/users/{operator_id}",
        headers=headers,
        json={"action": "deactivate"},
    )
    assert refused.status_code == 400
    assert emitted(capfd, AuditEventType.USER_DEACTIVATED) == []

    for action, event_type, leaves in (
        ("deactivate", AuditEventType.USER_DEACTIVATED, True),
        ("soft_delete", AuditEventType.USER_DELETION_SCHEDULED, False),
        ("hard_delete", AuditEventType.USER_DELETED, True),
    ):
        target = await create_user(session)
        target_id = target.id
        if leaves:
            await create_guild_membership(
                session, user=target, guild=guild, role=CommunityRole.member
            )
        capfd.readouterr()

        response = await client.request(
            "DELETE",
            f"/api/v1/operator/users/{target_id}",
            headers=headers,
            json={"action": action},
        )
        assert response.status_code == 200, (action, response.text)

        rows = emitted(capfd)
        closed = [row for row in rows if row["event_type"] == event_type.value]
        assert [_where(row) for row in closed] == [
            (operator_id, target_id, None, {"type": "user", "id": target_id})
        ], action
        assert closed[0]["detail"] == {"self": False}, action
        if not leaves:
            continue
        left = [
            row
            for row in rows
            if row["event_type"] == AuditEventType.GUILD_MEMBER_REMOVED.value
        ]
        assert [_where(row) for row in left] == [
            (operator_id, target_id, guild_id, {"type": "guild", "id": guild_id})
        ], action
        assert left[0]["detail"] == {"role": "member", "via": "account_closed"}
