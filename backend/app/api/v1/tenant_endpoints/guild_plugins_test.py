"""Installing a plug-in, and what that gives the guild.

Two things carry the weight.

A plug-in mounts an *existing* tool at guild scope — installing the guild calendar
creates an ordinary `calendars` row with no initiative, not a parallel thing. So
the tests assert on the calendar: that it exists, that it belongs to no
initiative, and that a plain member of the guild — who is in no initiative at
all — can actually read it. That last one is the whole point of guild scope, and
it is the assertion that would fail if any layer still assumed a row must name
an initiative.

The other is who may do this. Installing mounts a guild-wide surface, so it is a
guild-admin action; reading the list is not, because the sidebar has to know
what is there.
"""

import pytest
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import GuildPluginMessages, MarketplaceMessages
from app.models.platform.guild import CommunityRole
from app.models.tenant.calendar import Calendar
from app.testing import (
    create_marketplace_listing,
    create_plugin_service_registration,
    marketplace_uid,
    route_session_to_guild,
)

CALENDAR_PLUGIN_UID = marketplace_uid("guildcalendar")


def _plugin_definition(tool: str = "calendar") -> dict:
    return {
        "plugin_kind": "tool_instance",
        "tool": tool,
        "default_name": "Community calendar",
    }


@pytest.fixture
async def calendar_plugin(session):
    return await create_marketplace_listing(
        session,
        uid=CALENDAR_PLUGIN_UID,
        public_id="core.guild-calendar",
        kind="plugin",
        name="Community calendar",
        definition=_plugin_definition(),
    )


async def _read_calendar(
    session: AsyncSession,
    guild_id: int,
    calendar_id: int,
    *,
    include_deleted: bool = False,
):
    """Read the calendar the install created, directly.

    Two things a request would do for us: the test session is not routed by
    itself (guild content lives in that guild's schema), and soft-deleted rows
    are filtered out of ordinary queries — so asserting that uninstalling
    *trashed* rather than deleted has to opt back in.
    """
    await route_session_to_guild(session, guild_id)
    statement = select(Calendar).where(Calendar.id == calendar_id)
    if include_deleted:
        statement = statement.execution_options(include_deleted=True)
    return (await session.exec(statement)).first()


async def _install(client: AsyncClient, actor, **body) -> dict:
    response = await client.post(
        actor.g("/plugins/"),
        headers=actor.headers,
        json={"listing_uid": CALENDAR_PLUGIN_UID, **body},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _artifact_id(plugin: dict, artifact_type: str = "calendar") -> int:
    """The id of what the install produced.

    An install may produce several things, so what it produced is a list rather
    than a well-known key on ``config``; a caller says which type it wants.
    """
    matching = [a["id"] for a in plugin["artifacts"] if a["type"] == artifact_type]
    assert matching, f"no {artifact_type} artifact on {plugin['artifacts']}"
    return matching[0]


async def test_a_calendar_plugin_mounts_a_guild_calendar_every_member_reads(
    client: AsyncClient, acting_user, session: AsyncSession, calendar_plugin
):
    """Installing creates a calendar with no initiative, which a member in no
    initiative reads. The detail names the listing and has no
    ``update_version`` on the newest version. A second install in the same
    guild is 409; another guild installs its own, in its own schema, so the
    calendar ids are not compared."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _install(client, a, name="Club nights")
    assert plugin["name"] == "Club nights"
    assert plugin["auto_update"] is True
    assert plugin["plugin_kind"] == "tool_instance"
    assert plugin["tool"] == "calendar"
    assert plugin["listing_version"] == "1.0.0"
    assert plugin["enabled"] is True
    calendar = await _read_calendar(session, a.guild.id, _artifact_id(plugin))
    assert calendar is not None
    assert calendar.name == "Club nights"
    assert calendar.initiative_id is None

    response = await client.get(a.g(f"/plugins/{plugin['id']}"), headers=a.headers)
    assert response.status_code == 200, response.text
    assert response.json()["listing"] == {
        "id": calendar_plugin.id,
        "source": "builtin",
        "publisher": "Tests",
        "first_party": True,
    }
    assert response.json()["update_version"] is None

    again = await client.post(
        a.g("/plugins/"), headers=a.headers, json={"listing_uid": CALENDAR_PLUGIN_UID}
    )
    assert again.status_code == 409
    assert again.json()["detail"] == GuildPluginMessages.ALREADY_INSTALLED

    # A member lists the installs, each with its listing's picture.
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    response = await client.get(
        member.g(f"/calendars/{_artifact_id(plugin)}"), headers=member.headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["initiative_id"] is None
    response = await client.get(member.g("/plugins/"), headers=member.headers)
    assert response.status_code == 200
    (item,) = response.json()["items"]
    assert item["tool"] == "calendar"
    assert item["avatar_url"] == "/marketplace/test.svg"

    b = await acting_user(guild_role=CommunityRole.superadmin)
    assert (await client.get(b.g("/plugins/"), headers=b.headers)).json()["items"] == []
    theirs = await _install(client, b)
    assert await _read_calendar(session, b.guild.id, _artifact_id(theirs)) is not None


async def test_only_the_seat_manages_a_plugin_and_removal_trashes_its_calendars(
    client: AsyncClient, acting_user, session: AsyncSession, calendar_plugin
):
    """Only the seat changes or removes a plug-in; an admin or member gets 403.
    Removal trashes every calendar in it, one added after the install
    included, and the listing installs again afterwards. Renaming and
    disabling leave its calendar readable."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _install(client, a)
    mounted_id = _artifact_id(plugin)
    for role in (CommunityRole.admin, CommunityRole.member):
        other = await acting_user(guild_role=role, guild=a.guild)
        patched = await client.patch(
            other.g(f"/plugins/{plugin['id']}"),
            headers=other.headers,
            json={"name": "no"},
        )
        assert patched.status_code == 403, role
        removed = await client.delete(
            other.g(f"/plugins/{plugin['id']}"), headers=other.headers
        )
        assert removed.status_code == 403, role

    response = await client.patch(
        a.g(f"/plugins/{plugin['id']}"), headers=a.headers, json={"auto_update": False}
    )
    assert response.status_code == 200, response.text
    assert response.json()["auto_update"] is False
    # And it is what the next reader sees, not just what the write echoed.
    (listed,) = (await client.get(a.g("/plugins/"), headers=a.headers)).json()["items"]
    assert listed["auto_update"] is False

    added = await client.post(
        a.g("/calendars/"), headers=a.headers, json={"name": "Holidays"}
    )
    assert added.status_code == 201, added.text
    response = await client.delete(a.g(f"/plugins/{plugin['id']}"), headers=a.headers)
    assert response.status_code == 204
    assert (await client.get(a.g("/plugins/"), headers=a.headers)).json()["items"] == []
    for calendar_id in (mounted_id, added.json()["id"]):
        trashed = await _read_calendar(
            session, a.guild.id, calendar_id, include_deleted=True
        )
        assert trashed is not None and trashed.deleted_at is not None, calendar_id
        assert await _read_calendar(session, a.guild.id, calendar_id) is None

    again = await _install(client, a)
    assert _artifact_id(again) != mounted_id
    response = await client.patch(
        a.g(f"/plugins/{again['id']}"),
        headers=a.headers,
        json={"name": "Renamed", "enabled": False},
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Renamed"
    assert response.json()["enabled"] is False
    response = await client.get(
        a.g(f"/calendars/{_artifact_id(again)}"), headers=a.headers
    )
    assert response.status_code == 200


async def test_a_service_plugin_installs_only_where_its_service_is_registered(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """A listing that is not a plug-in, and a service plug-in with no
    registration, are 404. Once registered, the service plug-in installs and
    creates no artifact."""
    service_uid = marketplace_uid("servicekind")
    await create_marketplace_listing(
        session,
        uid=service_uid,
        public_id="tests.service-kind",
        kind="plugin",
        name="A service plug-in",
        definition={
            "plugin_kind": "service",
            "service": {"public_id": "tests.service-kind"},
            "features": [],
        },
    )
    await create_marketplace_listing(
        session, uid=marketplace_uid("dashnotapp"), public_id="tests.dash"
    )
    a = await acting_user(guild_role=CommunityRole.superadmin)
    for uid in (marketplace_uid("dashnotapp"), service_uid):
        response = await client.post(
            a.g("/plugins/"), headers=a.headers, json={"listing_uid": uid}
        )
        assert response.status_code == 404, (uid, response.text)
        assert response.json()["detail"] == MarketplaceMessages.LISTING_NOT_FOUND

    await create_plugin_service_registration(session, public_id="tests.service-kind")
    response = await client.post(
        a.g("/plugins/"), headers=a.headers, json={"listing_uid": service_uid}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["plugin_kind"] == "service"
    assert body["artifacts"] == []
    assert body["available"] is True
    assert body["mandatory"] is False
