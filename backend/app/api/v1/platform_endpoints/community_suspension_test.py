"""Staff on the communities list: who reads it, what each row offers them,
and a moderator suspending a community, or one of its plug-ins, under a
``moderate`` grant; an operator setting a plug-in's status."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from httpx2 import AsyncClient, Response
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import AuthMessages, GuildMessages, PluginServiceMessages
from app.core.tools import Tool
from app.db.request_context import Unattributed
from app.db.session import set_rls_context
from app.models.platform.access_grant import AccessGrant
from app.models.platform.guild import CommunityRole, CommunityStatus, Guild
from app.models.platform.plugin_community_hook import PluginCommunityHook
from app.models.platform.user import User, UserRole
from app.models.tenant.guild_plugin import GuildPlugin
from app.services.platform import guild_purge
from app.services.platform.retention import PLUGIN_INSTALL_DELETION_DAYS
from app.testing import (
    create_guild,
    create_guild_plugin,
    create_user,
    get_auth_headers,
    route_session_to_guild,
)

COMMUNITIES = "/api/v1/settings/communities"


async def _moderate_grant(
    session: AsyncSession, *, user: User, guild: Guild
) -> AccessGrant:
    """A live ``moderate`` grant on ``guild``, approved by somebody else."""
    approver = await create_user(session, role=UserRole.operator)
    now = datetime.now(UTC)
    grant = AccessGrant(
        user_id=user.id,
        guild_id=guild.id,
        access_level="moderate",
        status="approved",
        reason="case",
        requested_duration_minutes=60,
        requested_by_id=user.id,
        approved_by_id=approver.id,
        decided_at=now,
        expires_at=now + timedelta(hours=1),
    )
    session.add(grant)
    await session.commit()
    return grant


async def _row(client: AsyncClient, user: User, guild: Guild) -> dict:
    response = await client.get(
        COMMUNITIES,
        params={"search": guild.name},
        headers=get_auth_headers(user),
    )
    assert response.status_code == 200, response.text
    (row,) = [r for r in response.json()["items"] if r["id"] == guild.id]
    return row


async def _set_status(
    session: AsyncSession,
    guild: Guild,
    status: CommunityStatus,
    *,
    at: datetime | None = None,
) -> None:
    guild.status = status.value
    guild.status_changed_at = at or datetime.now(UTC)
    session.add(guild)
    await session.commit()


async def _suspend(
    client: AsyncClient, user: User, guild: Guild, suspended: bool = True
) -> Response:
    return await client.post(
        f"{COMMUNITIES}/{guild.id}/suspension",
        json={"suspended": suspended},
        headers=get_auth_headers(user),
    )


# ── Reading the list ─────────────────────────────────────────────────────────


async def test_staff_read_the_list_and_each_row_offers_their_rung(client, session):
    """Support reads the list and sets nothing; a member reads no list. Deleted
    and suspended communities are listed, and a community is found by its
    number, while what is not an id is searched as a name. An operator is
    offered everything but suspending, an owner breaks glass rather than
    asking, and support may open the support billing console but not the
    operator's."""
    support = await create_user(session, role=UserRole.support)
    guild = await create_guild(session)

    row = await _row(client, support, guild)
    assert row["status"] == "active"
    assert row["status_choices"] == []
    assert row["allowed_actions"] == ["billing_support", "request_access"]

    refused = await client.patch(
        f"{COMMUNITIES}/{guild.id}",
        json={"status": "read_only"},
        headers=get_auth_headers(support),
    )
    assert refused.status_code == 403, refused.text

    member = await create_user(session)
    response = await client.get(COMMUNITIES, headers=get_auth_headers(member))
    assert response.status_code == 403, response.text

    for term in (str(guild.id), f"#{guild.id}"):
        response = await client.get(
            COMMUNITIES, params={"search": term}, headers=get_auth_headers(support)
        )
        assert response.status_code == 200, response.text
        assert guild.id in [row["id"] for row in response.json()["items"]], term
    for term in ("²", "#٣", "99999999999999999999"):
        response = await client.get(
            COMMUNITIES, params={"search": term}, headers=get_auth_headers(support)
        )
        assert response.status_code == 200, (term, response.text)

    response = await client.post(
        f"{COMMUNITIES}/{guild.id}/billing/service-handoff",
        params={"console": "operator"},
        headers=get_auth_headers(support),
    )
    assert response.status_code == 403, response.text
    assert response.json()["code"] == AuthMessages.INSUFFICIENT_PRIVILEGES
    # The support console is theirs; this deployment just has no billing.
    response = await client.post(
        f"{COMMUNITIES}/{guild.id}/billing/service-handoff",
        params={"console": "support"},
        headers=get_auth_headers(support),
    )
    assert response.status_code != 403, response.text

    operator = await create_user(session, role=UserRole.operator)
    row = await _row(client, operator, guild)
    assert row["allowed_actions"] == [
        "manage",
        "set_status",
        "billing_support",
        "billing_operator",
        "request_access",
        "break_glass",
    ]
    assert row["status_choices"]

    owner = await create_user(session, role=UserRole.owner)
    actions = (await _row(client, owner, guild))["allowed_actions"]
    assert "request_access" not in actions
    assert "break_glass" in actions

    deleted = await create_guild(session)
    await _set_status(session, deleted, CommunityStatus.deleted)
    suspended = await create_guild(session)
    await _set_status(session, suspended, CommunityStatus.suspended)
    assert (await _row(client, support, deleted))["status"] == "deleted"
    assert (await _row(client, support, suspended))["status"] == "suspended"


# ── Suspending ───────────────────────────────────────────────────────────────


async def test_a_moderator_suspends_and_lifts_only_under_a_grant(
    client, session, acting_user
):
    """Suspending needs a ``moderate`` grant and the capability both, and
    lifting what is not suspended is refused. A suspension lifts back to the
    status it began at, an operator's as well. A moderator looks before
    deciding, whatever the community's status.

    The answer to a community deleting itself to destroy evidence: it is
    held as suspended, and lifting puts it back into deletion with the whole
    window ahead of it rather than what was left."""
    from app.services.platform.guild_purge import purge_due_guilds

    moderator = await create_user(session, role=UserRole.moderator)
    guild = await create_guild(session)

    assert "suspend" not in (await _row(client, moderator, guild))["allowed_actions"]
    refused = await _suspend(client, moderator, guild)
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == GuildMessages.COMMUNITY_SUSPENSION_NEEDS_GRANT

    member = await create_user(session)
    await _moderate_grant(session, user=member, guild=guild)
    assert (await _suspend(client, member, guild)).status_code == 403

    await _moderate_grant(session, user=moderator, guild=guild)
    refused = await _suspend(client, moderator, guild, suspended=False)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == GuildMessages.COMMUNITY_NOT_SUSPENDED

    await _set_status(session, guild, CommunityStatus.read_only)
    assert "suspend" in (await _row(client, moderator, guild))["allowed_actions"]
    suspended = await _suspend(client, moderator, guild)
    assert suspended.status_code == 200, suspended.text
    body = suspended.json()
    assert body["status"] == "suspended"
    assert body["lifts_to"] == "read_only"
    assert "lift" in body["allowed_actions"]

    lifted = await _suspend(client, moderator, guild, suspended=False)
    assert lifted.status_code == 200, lifted.text
    assert lifted.json()["status"] == "read_only"

    operator = await create_user(session, role=UserRole.operator)
    held = await create_guild(session)
    await _set_status(session, held, CommunityStatus.on_hold)
    response = await client.patch(
        f"{COMMUNITIES}/{held.id}",
        json={"status": "suspended"},
        headers=get_auth_headers(operator),
    )
    assert response.status_code == 200, response.text
    assert response.json()["lifts_to"] == "on_hold"
    await _moderate_grant(session, user=moderator, guild=held)
    lifted = await _suspend(client, moderator, held, suspended=False)
    assert lifted.status_code == 200, lifted.text
    assert lifted.json()["status"] == "on_hold"

    owner = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _moderate_grant(session, user=moderator, guild=owner.guild)
    for status in (CommunityStatus.deleted, CommunityStatus.suspended):
        await _set_status(session, owner.guild, status)
        response = await client.get(
            owner.g("/initiatives"), headers=get_auth_headers(moderator)
        )
        assert response.status_code == 200, (status, response.text)

    deleting = await create_guild(session)
    deleting_id = deleting.id
    long_ago = datetime.now(UTC) - timedelta(days=3650)
    await _set_status(session, deleting, CommunityStatus.deleted, at=long_ago)
    await _moderate_grant(session, user=moderator, guild=deleting)

    row = await _row(client, moderator, deleting)
    assert "suspend" in row["allowed_actions"]
    suspended = await _suspend(client, moderator, deleting)
    assert suspended.status_code == 200, suspended.text
    assert suspended.json()["lifts_to"] == "deleted"

    await set_rls_context(session, Unattributed())
    assert await purge_due_guilds(session, now=datetime.now(UTC)) == 0
    session.expire_all()
    kept = (await session.exec(select(Guild).where(Guild.id == deleting_id))).one()
    assert kept.status == CommunityStatus.suspended.value
    await session.refresh(moderator)

    lifted = await _suspend(client, moderator, kept, suspended=False)
    assert lifted.status_code == 200, lifted.text
    assert lifted.json()["status"] == "deleted"
    session.expire_all()
    back = (await session.exec(select(Guild).where(Guild.id == deleting_id))).one()
    assert back.status_changed_at > long_ago + timedelta(days=3000)


# ── A community's plug-ins ───────────────────────────────────────────────────

PLUGIN_UID = "STAFFAPP000001"


async def _plugin(session: AsyncSession, guild: Guild) -> int:
    owner = await create_user(session)
    plugin = await create_guild_plugin(
        session,
        guild,
        owner,
        definition={"plugin_kind": "service", "service": {"public_id": "t.board"}},
        listing_uid=PLUGIN_UID,
        name="Board",
    )
    assert plugin.id is not None
    return plugin.id


def _plugin_url(guild: Guild, install_id: int, what: str) -> str:
    return f"{COMMUNITIES}/{guild.id}/plugins/{install_id}/{what}"


async def test_who_sets_a_plugins_state(client, session, monkeypatch):
    """A moderator suspends and lifts a plug-in only under a grant, and never
    sets its status: that is the operator's, or billing's where billing sets
    plans. A suspension placed over a status leaves it as it was, and lifting
    returns the install to it. One of this build's tools mounted in the
    community is left out, and neither suspended nor given a status."""
    moderator = await create_user(session, role=UserRole.moderator)
    guild = await create_guild(session)
    tool = await create_guild_plugin(
        session,
        guild,
        moderator,
        definition={"plugin_kind": "tool_instance", "tool": Tool.contact.value},
        listing_uid="TOOLAPP0000001",
        name="Contacts",
    )
    tool_id = tool.id
    install_id = await _plugin(session, guild)
    headers = get_auth_headers(moderator)

    listed = await client.get(f"{COMMUNITIES}/{guild.id}/plugins", headers=headers)
    assert listed.status_code == 403, listed.text
    assert listed.json()["code"] == GuildMessages.COMMUNITY_SUSPENSION_NEEDS_GRANT
    refused = await client.post(
        _plugin_url(guild, install_id, "suspension"),
        json={"suspended": True},
        headers=headers,
    )
    assert refused.status_code == 403, refused.text
    assert "plugins" not in (await _row(client, moderator, guild))["allowed_actions"]

    await _moderate_grant(session, user=moderator, guild=guild)
    assert "plugins" in (await _row(client, moderator, guild))["allowed_actions"]
    listed = await client.get(f"{COMMUNITIES}/{guild.id}/plugins", headers=headers)
    assert listed.status_code == 200, listed.text
    [plugin] = listed.json()["items"]
    assert (plugin["install_id"], plugin["name"], plugin["state"]) == (
        install_id,
        "Board",
        "active",
    )
    assert plugin["allowed_actions"] == ["suspend"]

    suspended = await client.post(
        _plugin_url(guild, install_id, "suspension"),
        json={"suspended": True},
        headers=headers,
    )
    assert suspended.status_code == 200, suspended.text
    body = suspended.json()
    assert (body["status"], body["state"]) == ("active", "suspended")
    assert body["suspended_at"] is not None
    assert body["allowed_actions"] == ["lift"]

    # Never a status: that is the operator's, or billing's.
    status_set = await client.put(
        _plugin_url(guild, install_id, "status"),
        json={"status": "on_hold"},
        headers=headers,
    )
    assert status_set.status_code == 403, status_set.text

    lifted = await client.post(
        _plugin_url(guild, install_id, "suspension"),
        json={"suspended": False},
        headers=headers,
    )
    assert lifted.status_code == 200, lifted.text
    assert (lifted.json()["state"], lifted.json()["suspended_at"]) == ("active", None)

    operator = await create_user(session, role=UserRole.operator)
    headers = get_auth_headers(operator)
    listed = await client.get(f"{COMMUNITIES}/{guild.id}/plugins", headers=headers)
    assert [plugin["install_id"] for plugin in listed.json()["items"]] == [install_id]
    assert listed.json()["items"][0]["allowed_actions"] == ["suspend", "set_status"]
    for method, what, body in (
        ("POST", "suspension", {"suspended": True}),
        ("PUT", "status", {"status": "on_hold"}),
    ):
        refused = await client.request(
            method, _plugin_url(guild, tool_id, what), json=body, headers=headers
        )
        assert refused.status_code == 404, refused.text
        assert refused.json()["code"] == PluginServiceMessages.INSTALL_NOT_FOUND

    await client.post(
        _plugin_url(guild, install_id, "suspension"),
        json={"suspended": True},
        headers=headers,
    )
    held = await client.put(
        _plugin_url(guild, install_id, "status"),
        json={"status": "read_only"},
        headers=headers,
    )
    assert held.status_code == 200, held.text
    assert (held.json()["status"], held.json()["state"]) == ("read_only", "suspended")
    lifted = await client.post(
        _plugin_url(guild, install_id, "suspension"),
        json={"suspended": False},
        headers=headers,
    )
    assert lifted.json()["state"] == "read_only"

    from app.core.config import settings

    billed = await create_guild(session)
    billed_install = await _plugin(session, billed)
    monkeypatch.setattr(settings, "BILLING_URL", "https://billing.example.com")
    monkeypatch.setattr(settings, "BILLING_PUBLIC_KEY_PEM", "test-public-key")
    monkeypatch.setattr(
        settings, "BILLING_STATEMENT_PUBLIC_KEY_PEM", "test-statement-key"
    )
    [plugin] = (
        await client.get(f"{COMMUNITIES}/{billed.id}/plugins", headers=headers)
    ).json()["items"]
    assert plugin["allowed_actions"] == ["suspend"]
    refused = await client.put(
        _plugin_url(billed, billed_install, "status"),
        json={"status": "on_hold"},
        headers=headers,
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == PluginServiceMessages.STATUS_IS_BILLINGS
    # Suspending stays Initiative's.
    suspended = await client.post(
        _plugin_url(billed, billed_install, "suspension"),
        json={"suspended": True},
        headers=headers,
    )
    assert suspended.status_code == 200, suspended.text


async def test_a_deleted_plugin_comes_back_within_its_window_and_goes_after(
    client, session
):
    """Set back within the window, it is as it was. Left deleted past it, the
    hourly sweep uninstalls it in its community, telling the plug-in
    ``uninstalled`` and never ``erase``. Uninstalled by the sweep while
    suspended, it is sent nothing: no ``uninstalled``, no revocation, and what
    waited for it is discarded."""
    from app.services.marketplace import community_hooks

    operator = await create_user(session, role=UserRole.operator)
    headers = get_auth_headers(operator)

    async def hooks_of(guild: Guild) -> list[str]:
        await set_rls_context(session, Unattributed())
        return list(
            (
                await session.exec(
                    select(PluginCommunityHook.hook).where(
                        PluginCommunityHook.guild_id == guild.id
                    )
                )
            ).all()
        )

    guild = await create_guild(session)
    install_id = await _plugin(session, guild)

    async def set_status(status: str) -> dict:
        response = await client.put(
            _plugin_url(guild, install_id, "status"),
            json={"status": status},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return response.json()

    deleted = await set_status("deleted")
    changed = datetime.fromisoformat(deleted["status_changed_at"])
    assert datetime.fromisoformat(deleted["uninstall_at"]) == changed + timedelta(
        days=PLUGIN_INSTALL_DELETION_DAYS
    )

    within = changed + timedelta(days=PLUGIN_INSTALL_DELETION_DAYS - 1)
    assert await guild_purge.uninstall_deleted_plugins(session, now=within) == 0
    assert (await set_status("active"))["uninstall_at"] is None

    await set_status("deleted")
    past = datetime.now(UTC) + timedelta(days=PLUGIN_INSTALL_DELETION_DAYS + 1)
    assert await guild_purge.uninstall_deleted_plugins(session, now=past) == 1

    listed = await client.get(f"{COMMUNITIES}/{guild.id}/plugins", headers=headers)
    assert listed.json()["items"] == []
    await route_session_to_guild(session, guild.id)
    assert await session.get(GuildPlugin, install_id) is None
    assert await hooks_of(guild) == ["uninstalled"]

    quiet = await create_guild(session)
    quiet_install = await _plugin(session, quiet)
    await community_hooks.deliver_community_hook(
        guild_id=quiet.id, public_id="t.board", hook="installed"
    )
    for method, what, body in (
        ("POST", "suspension", {"suspended": True}),
        ("PUT", "status", {"status": "deleted"}),
    ):
        response = await client.request(
            method,
            _plugin_url(quiet, quiet_install, what),
            json=body,
            headers=headers,
        )
        assert response.status_code == 200, response.text

    assert await guild_purge.uninstall_deleted_plugins(session, now=past) == 1
    await route_session_to_guild(session, quiet.id)
    assert await session.get(GuildPlugin, quiet_install) is None
    assert await hooks_of(quiet) == []
