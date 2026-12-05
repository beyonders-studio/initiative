"""The community's side of a plug-in acting as its members.

A member answers a plug-in's request to act as them on their own consent screen
(``plugin_member_tokens_test``). The community's seat sees every answer an install
holds and can end them, one member's or everybody's, and never give one. And an
answer lasts only as long as the relationship behind it: a member leaving the
community, or the plug-in being uninstalled, takes it with them.

Every answer is in the audit log naming both the person who acted and the
member whose consent it was, with ``via`` telling the member's own withdrawal
from the seat's.
"""

from __future__ import annotations

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.plugin_access_token import seal_install_token
from app.models.platform.guild import CommunityRole
from app.models.tenant.plugin_member_consent import PluginMemberConsent
from app.services.marketplace.plugin_refs import ensure_plugin_ref
from app.testing import emitted, route_session_to_guild
from app.testing.plugin_clients import CLIENT, InstalledPlugin, install_plugin

CONSENT_URL = "/api/v1/plugin-platform/consent-requests"


async def _installed(session, acting_user, role_session) -> InstalledPlugin:
    return await install_plugin(
        session, acting_user, role_session, granted=["files:read"]
    )


async def _member(acting_user, installed: InstalledPlugin):
    return await acting_user(
        guild_role=CommunityRole.member,
        guild=installed.guild,
        initiative=installed.placed,
        initiative_role="member",
    )


async def _asked(client: AsyncClient, installed: InstalledPlugin, member) -> int:
    """The plug-in asks ``member`` for one purpose; returns the request's id, as
    the member's own list shows it."""
    token, _exp = seal_install_token(
        guild_id=installed.guild.id,
        install_id=installed.plugin.id,
        client_id=CLIENT,
        scopes=frozenset(["files:read"]),
        initiative_id=None,
    )
    asked = await client.post(
        CONSENT_URL,
        json={
            "member": await ensure_plugin_ref(
                guild_id=installed.guild.id,
                public_id=installed.public_id,
                user_id=member.user.id,
            ),
            "purpose": "node-1",
            "label": "Comment on the linked issue as you",
            "access": "read",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert asked.status_code in (200, 201), asked.text
    listed = await client.get(
        member.g(f"/plugins/{installed.plugin.id}"), headers=member.headers
    )
    (row,) = listed.json()["consents"]
    return row["id"]


async def _granted(client: AsyncClient, installed: InstalledPlugin, member) -> int:
    consent_id = await _asked(client, installed, member)
    answered = await client.put(
        member.g(f"/plugins/{installed.plugin.id}/consents/{consent_id}"),
        headers=member.headers,
        json={"access": "read"},
    )
    assert answered.status_code == 200, answered.text
    return consent_id


async def _statuses(client: AsyncClient, installed: InstalledPlugin) -> dict[int, str]:
    members = await client.get(
        installed.seat.g(f"/plugins/{installed.plugin.id}/members"),
        headers=installed.seat.headers,
    )
    assert members.status_code == 200, members.text
    return {row["user_id"]: row["status"] for row in members.json()["consents"]}


async def _rows_for(session: AsyncSession, guild_id: int, user_id: int) -> list:
    await route_session_to_guild(session, guild_id)
    return list(
        (
            await session.exec(
                select(PluginMemberConsent).where(
                    PluginMemberConsent.user_id == user_id
                )
            )
        ).all()
    )


async def test_the_seat_sees_and_ends_answers_that_last_as_long_as_the_relationship(
    client: AsyncClient, session: AsyncSession, acting_user, role_session, capfd
):
    """A member allowing a request is recorded with the depth they allowed. The
    seat sees every answer and ends one member's without touching anybody
    else's; a member ends nobody's; declining records nothing, since nothing
    was in force. Leaving the community, and uninstalling, take the answers."""
    installed = await _installed(session, acting_user, role_session)
    answered = await _member(acting_user, installed)
    waiting = await _member(acting_user, installed)
    kept = await _member(acting_user, installed)
    leaver = await _member(acting_user, installed)

    capfd.readouterr()
    consent_id = await _granted(client, installed, answered)
    (row,) = emitted(capfd, AuditEventType.PLUGIN_CONSENT_GRANTED)
    assert row["actor_user_id"] == answered.user.id
    assert row["target_user_id"] == answered.user.id
    assert row["guild_id"] == installed.guild.id
    assert row["target"] == {"type": "plugin", "id": installed.plugin.id}
    assert row["detail"] == {
        "consent_id": consent_id,
        "purpose": "node-1",
        "access": "read",
        "via": "self",
    }
    pending_id = await _asked(client, installed, waiting)

    members = await client.get(
        installed.seat.g(f"/plugins/{installed.plugin.id}/members"),
        headers=installed.seat.headers,
    )
    assert members.status_code == 200, members.text
    rows = {row["user_id"]: row for row in members.json()["consents"]}
    assert rows[answered.user.id]["status"] == "granted"
    assert rows[answered.user.id]["granted_access"] == "read"
    assert rows[answered.user.id]["label"] == "Comment on the linked issue as you"
    assert rows[waiting.user.id]["status"] == "pending"
    assert members.json()["consent_summary"] == {
        "member_count": 2,
        "allowed_count": 1,
        "open_count": 2,
    }

    everyone = await client.post(
        waiting.g(f"/plugins/{installed.plugin.id}/consents/revoke-all"),
        headers=waiting.headers,
    )
    one = await client.delete(
        waiting.g(
            f"/plugins/{installed.plugin.id}/members/{answered.user.id}/consents"
        ),
        headers=waiting.headers,
    )
    assert everyone.status_code == 403
    assert one.status_code == 403
    assert (await _statuses(client, installed))[answered.user.id] == "granted"

    await _granted(client, installed, kept)
    capfd.readouterr()
    response = await client.delete(
        installed.seat.g(
            f"/plugins/{installed.plugin.id}/members/{answered.user.id}/consents"
        ),
        headers=installed.seat.headers,
    )
    assert response.status_code == 204, response.text
    assert await _statuses(client, installed) == {
        answered.user.id: "revoked",
        waiting.user.id: "pending",
        kept.user.id: "granted",
    }
    (row,) = emitted(capfd, AuditEventType.PLUGIN_CONSENT_REVOKED)
    assert row["actor_user_id"] == installed.seat.user.id
    assert row["target_user_id"] == answered.user.id
    assert row["detail"] == {
        "consent_id": consent_id,
        "purpose": "node-1",
        "via": "admin",
    }

    response = await client.delete(
        waiting.g(f"/plugins/{installed.plugin.id}/consents/{pending_id}"),
        headers=waiting.headers,
    )
    assert response.status_code == 204, response.text
    assert emitted(capfd, AuditEventType.PLUGIN_CONSENT_REVOKED) == []

    await _granted(client, installed, leaver)
    left = await client.delete(
        f"/api/v1/communities/{installed.guild.id}/leave", headers=leaver.headers
    )
    assert left.status_code == 204, left.text
    assert await _rows_for(session, installed.guild.id, leaver.user.id) == []

    capfd.readouterr()
    removed = await client.delete(
        installed.seat.g(f"/plugins/{installed.plugin.id}"),
        headers=installed.seat.headers,
    )
    assert removed.status_code == 204, removed.text
    (row,) = emitted(capfd, AuditEventType.PLUGIN_UNINSTALLED)
    # The answered, the declined and the kept: the leaver's went with them.
    assert row["detail"]["consents"] == 3
    assert await _rows_for(session, installed.guild.id, kept.user.id) == []


async def test_a_declined_request_can_still_be_found_and_allowed(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """The community's plug-in list tells a member which installs asked them,
    whatever they answered, so a request declined by mistake leads somewhere
    it can be allowed. Nobody else is told it asked them."""
    installed = await _installed(session, acting_user, role_session)
    asked = await _member(acting_user, installed)
    other = await _member(acting_user, installed)
    consent_id = await _asked(client, installed, asked)

    declined = await client.delete(
        asked.g(f"/plugins/{installed.plugin.id}/consents/{consent_id}"),
        headers=asked.headers,
    )
    assert declined.status_code == 204, declined.text

    async def asks(member) -> bool:
        listed = await client.get(member.g("/plugins/"), headers=member.headers)
        assert listed.status_code == 200, listed.text
        (row,) = [
            item for item in listed.json()["items"] if item["id"] == installed.plugin.id
        ]
        return row["asks_viewer"]

    assert await asks(asked) is True
    assert await asks(other) is False

    allowed = await client.put(
        asked.g(f"/plugins/{installed.plugin.id}/consents/{consent_id}"),
        headers=asked.headers,
        json={"access": "read"},
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["status"] == "granted"
