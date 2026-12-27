"""What an installed plug-in may read and report about its own installation.

Every route here takes an installation token and reaches the install the token
names; no route names a community or an install in its path. Four things carry
the weight.

**The token is the only statement of which install.** A token the install seam
will not stand up — a member token, one whose registration or publisher is
off, one naming an install the guild turned off or another listing's install —
reaches nothing, and the answer is the same 401 however it failed.

**A plug-in sees its own install and nothing else.** An install carrying this
registration's listing but pinning another plug-in's definition is not this
plug-in's, and neither is a connection handle minted in another community.

**Plaintext leaves on two routes.** The config route returns decrypted
values to the plug-in that uses them, and never a flow's tokens; the token route
hands out one access token by reference (``plugin_connection_flows_test``). The
connections route reports which handles are live and carries no value at all.
Each is asserted against the whole response body.

**The plug-in is the only party that can say whether credentials work.** Nothing
else in this build moves ``config_state`` off ``unverified``.
"""

import json
from datetime import UTC, date, datetime

import pytest
from httpx2 import AsyncClient
from sqlalchemy import any_, delete, literal, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import selectinload
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.encryption import SALT_PLUGIN_CONFIG, encrypt_field
from app.core.messages import PluginChannelMessages, PluginMessages
from app.core.plugin_access_token import seal_install_token
from app.models.platform.guild import CommunityRole
from app.models.platform.plugin_service_registration import PluginServiceRegistration
from app.models.platform.publisher import Publisher
from app.models.platform.user import User
from app.models.tenant.event_outbox import EventOutbox
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.guild_plugin_user_connection import GuildPluginUserConnection
from app.models.tenant.initiative import InitiativeMember, InitiativeRule
from app.models.tenant.plugin_event_outbox import PluginEventOutbox
from app.models.tenant.plugin_placement import PluginPlacement
from app.models.tenant.project import Project
from app.models.tenant.property import PropertyDefinition, PropertyType, PropertyValue
from app.models.tenant.task import Task
from app.services.marketplace import plugin_refs
from app.services.marketplace.registration_lookup import invalidate_registrations
from app.services.tenant import plugin_channels as channels_service
from app.services.tenant import properties as properties_service
from app.services.tenant.initiatives import create_custom_role
from app.testing import (
    create_calendar,
    create_calendar_event,
    create_guild,
    create_guild_plugin,
    create_plugin_service_registration,
    create_plugin_user_connection,
    create_project,
    create_property_definition,
    create_property_value,
    create_resource_grant,
    create_task,
    create_user,
    guild_url,
    route_as,
    route_as_install,
    route_session_to_guild,
)
from app.testing.plugin_clients import CLIENT, install_headers, install_plugin

BASE = "/api/v1/plugin-platform/installation"
SHOP = "tests.shop"
SHOP_UID = "TESTAPP0000001"
OTHER_UID = "TESTAPP0000002"
ORDER_CREATED = "plugin.tests.shop.order_created"

GUILD_TOKEN = "shpat_the_guilds_own_token"
MEMBER_TOKEN = "gho_one_members_own_token"


def _field(key: str, field_type: str, **extra) -> dict:
    return {"key": key, "type": field_type, "label": {"en": key}, **extra}


ADMIN_CONNECTION = {
    "id": "admin",
    "scope": "static",
    "label": {"en": "Admin API"},
    "fields": [
        _field("shop_domain", "string", required=True),
        _field("admin_token", "secret", required=True),
    ],
}

FLOW = {
    "type": "oauth2",
    "authorize_url": "https://github.test/login/oauth/authorize",
    "token_url": "https://github.test/login/oauth/access_token",
    "client_id": "{vendor.client_id}",
    "after_connect": True,
}

MEMBER_CONNECTION = {
    "id": "github",
    "scope": "interactive",
    "label": {"en": "GitHub"},
    "fields": [_field("login", "string", managed=True)],
    "flow": FLOW,
}


def _definition(public_id: str = SHOP) -> dict:
    return {
        "plugin_kind": "service",
        "service": {"public_id": public_id, "protocol": 1},
        "features": ["endpoints"],
        "connections": [ADMIN_CONNECTION, MEMBER_CONNECTION],
        "endpoints": [{"id": ORDER_CREATED, "direction": "emit"}],
    }


async def _register(session: AsyncSession, **overrides) -> PluginServiceRegistration:
    return await create_plugin_service_registration(
        session, public_id=SHOP, listing_uid=SHOP_UID, **overrides
    )


async def _install(
    session: AsyncSession,
    *,
    definition: dict | None = None,
    listing_uid: str = SHOP_UID,
    with_values: bool = False,
    **overrides,
):
    """A guild with a service plug-in installed, optionally already configured."""
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    if with_values:
        overrides.setdefault("config", {"admin": {"shop_domain": "example.test"}})
        overrides.setdefault(
            "secrets",
            {"admin": {"admin_token": encrypt_field(GUILD_TOKEN, SALT_PLUGIN_CONFIG)}},
        )
    plugin = await create_guild_plugin(
        session,
        guild,
        user,
        definition=definition or _definition(),
        listing_uid=listing_uid,
        **overrides,
    )
    return guild, user, plugin


async def _member_connection(
    session: AsyncSession,
    *,
    plugin,
    user,
    connection_ref: str = "cr_member_one",
    blocked: bool = False,
) -> GuildPluginUserConnection:
    return await create_plugin_user_connection(
        session,
        plugin,
        user,
        connection_id="github",
        connection_ref=connection_ref,
        config={} if blocked else {"login": "alice"},
        secrets=(
            None
            if blocked
            else {"access_token": encrypt_field(MEMBER_TOKEN, SALT_PLUGIN_CONFIG)}
        ),
        status="blocked" if blocked else "connected",
        blocked_at=datetime.now(UTC) if blocked else None,
    )


def _headers(
    guild,
    plugin,
    *,
    initiative_id: int | None = None,
    user_id: int | None = None,
) -> dict[str, str]:
    """An installation token for ``plug-in`` in ``guild``, as the token endpoint
    would issue one."""
    token, _exp = seal_install_token(
        guild_id=guild.id,
        install_id=plugin.id,
        client_id=SHOP,
        scopes=frozenset(),
        initiative_id=initiative_id,
        user_id=user_id,
        purpose=None,
    )
    return {"Authorization": f"Bearer {token}"}


async def _reload(session: AsyncSession, guild_id: int, plugin_id: int) -> GuildPlugin:
    await route_session_to_guild(session, guild_id)
    session.expunge_all()
    return (
        await session.exec(select(GuildPlugin).where(GuildPlugin.id == plugin_id))
    ).one()


# ---------------------------------------------------------------------------
# The token
# ---------------------------------------------------------------------------


class TestTheToken:
    async def test_a_token_reaches_its_own_installation_and_nothing_else(
        self, client: AsyncClient, session: AsyncSession
    ):
        """These calls are about the install, not an initiative's content, so
        a token narrowed to one initiative reaches them too. No token; a member
        token, which acts for somebody and not for the install's own
        configuration; a token naming another listing's install; a
        registration with no keys; and the owner's suspension, the publisher's
        switch or the guild's turned off, ending the install's calls at the
        next request: every call gets the same answer, which says nothing about
        what is there. Both statements have to agree: a row carrying this
        registration's catalog uid but pinning a definition that names a
        different service is not an install this caller may reach."""
        registration = await _register(session)
        guild, user, plugin = await _install(session, with_values=True)
        another_listing = await create_guild_plugin(
            session,
            guild,
            user,
            definition=_definition("tests.other"),
            listing_uid=OTHER_UID,
        )
        publisher = await session.get(Publisher, registration.publisher_id)
        assert publisher is not None
        headers = _headers(guild, plugin)

        async def refused(headers: dict[str, str]) -> None:
            for method, path in (
                ("GET", "/config"),
                ("GET", "/connections"),
                ("POST", "/config-status"),
            ):
                response = await client.request(
                    method,
                    f"{BASE}{path}",
                    headers=headers,
                    json={"state": "ok"} if method == "POST" else None,
                )
                assert response.status_code == 401, (path, response.text)
                assert GUILD_TOKEN not in response.text

        async def put(row, **values) -> None:
            for name, value in values.items():
                setattr(row, name, value)
            session.add(row)
            await session.commit()
            invalidate_registrations()

        narrowed = await client.get(
            f"{BASE}/config", headers=_headers(guild, plugin, initiative_id=12345)
        )
        assert narrowed.status_code == 200, narrowed.text

        await refused({})
        await refused(_headers(guild, plugin, user_id=user.id))
        await refused(_headers(guild, another_listing))
        for row, off, on in (
            (registration, {"jwks": None}, {"jwks": registration.jwks}),
            (registration, {"suspended_at": datetime.now(UTC)}, {"suspended_at": None}),
            (publisher, {"enabled": False}, {"enabled": True}),
        ):
            await put(row, **off)
            await refused(headers)
            await put(row, **on)
            back = await client.get(f"{BASE}/config", headers=headers)
            assert back.status_code == 200, (off, back.text)
        await route_session_to_guild(session, guild.id)
        await put(plugin, enabled=False)
        await refused(headers)

        elsewhere, _, pinned = await _install(
            session, definition=_definition("tests.someone-else"), with_values=True
        )
        response = await client.get(
            f"{BASE}/config", headers=_headers(elsewhere, pinned)
        )
        assert response.status_code == 404
        assert response.json()["code"] == PluginChannelMessages.INSTALL_NOT_FOUND
        assert GUILD_TOKEN not in response.text


# ---------------------------------------------------------------------------
# The custody route, who connected, and the plug-in's own verdict
# ---------------------------------------------------------------------------


class TestConfig:
    async def test_config_returns_the_values_and_connections_only_their_state(
        self, client: AsyncClient, session: AsyncSession
    ):
        """A blocked member's values are not served: a block ends that member's
        access, and the tombstone it leaves must not keep handing the plug-in a
        credential to act with. The connections route reports each handle's
        state, a blocked one as blocked, and never a value."""
        await _register(session)
        guild, user, plugin = await _install(session, with_values=True)
        blocked = await create_user(session)
        await _member_connection(session, plugin=plugin, user=user)
        await _member_connection(
            session,
            plugin=plugin,
            user=blocked,
            connection_ref="cr_member_two",
            blocked=True,
        )
        headers = _headers(guild, plugin)

        response = await client.get(f"{BASE}/config", headers=headers)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["connections"]["admin"] == {
            "shop_domain": "example.test",
            "admin_token": GUILD_TOKEN,
        }
        (member,) = body["member_connections"]
        assert member["connection_ref"] == "cr_member_one"
        # A flow's token is asked for by reference, never handed over here.
        assert member["values"] == {"login": "alice"}
        assert MEMBER_TOKEN not in response.text
        # The plug-in is told which member by handle, and by nothing else.
        assert "user_id" not in member
        assert user.seeded_address not in response.text

        listed = await client.get(f"{BASE}/connections", headers=headers)

        assert listed.status_code == 200, listed.text
        items = {item["connection_ref"]: item for item in listed.json()["items"]}
        assert items.keys() == {"cr_member_one", "cr_member_two"}
        connected = items["cr_member_one"]
        assert connected["connection_id"] == "github"
        assert connected["status"] == "connected"
        assert connected["blocked"] is False
        assert items["cr_member_two"]["blocked"] is True
        assert MEMBER_TOKEN not in listed.text
        assert GUILD_TOKEN not in listed.text
        assert all("values" not in item for item in items.values())
        # The member is never named.
        assert "user_id" not in listed.text
        assert user.seeded_address not in listed.text

    async def test_the_plugin_reports_whether_its_config_works(
        self, client: AsyncClient, session: AsyncSession
    ):
        """An install that needed configuring says so; the plug-in's verdict is
        kept with its reason, and a state outside the vocabulary is refused."""
        await _register(session)
        guild, _, plugin = await _install(session)
        assert plugin.config_state == "unverified"
        headers = _headers(guild, plugin)

        config = await client.get(f"{BASE}/config", headers=headers)
        assert config.status_code == 200, config.text
        assert config.json()["needs_config"] is True

        wonderful = await client.post(
            f"{BASE}/config-status", headers=headers, json={"state": "wonderful"}
        )
        assert wonderful.status_code == 422
        stored = await _reload(session, guild.id, plugin.id)
        assert stored.config_state == "unverified"

        reported = await client.post(
            f"{BASE}/config-status",
            headers=headers,
            json={"state": "invalid", "detail": "missing_read_orders"},
        )
        assert reported.status_code == 200, reported.text
        assert reported.json()["config_state"] == "invalid"
        stored = await _reload(session, guild.id, plugin.id)
        assert stored.config_state == "invalid"
        assert stored.config_state_detail == "missing_read_orders"


# ---------------------------------------------------------------------------
# Events a plug-in emits
# ---------------------------------------------------------------------------


async def _kept(session: AsyncSession, guild_id: int) -> list[dict]:
    """The events kept in the community for the poller to deliver."""
    await route_session_to_guild(session, guild_id)
    session.expunge_all()
    rows = (await session.exec(select(PluginEventOutbox))).all()
    return [
        {
            "install_id": row.install_id,
            "event_type": row.event_type,
            "initiative_id": row.initiative_id,
            "payload": row.payload,
        }
        for row in rows
    ]


class TestEvents:
    async def test_a_declared_event_is_kept_and_one_the_route_will_not_carry_refused(
        self, client: AsyncClient, session: AsyncSession
    ):
        await _register(session)
        definition = _definition()
        definition["endpoints"].append(
            {"id": "plugin.tests.other.order_created", "direction": "emit"}
        )
        guild, _, plugin = await _install(session, definition=definition)
        headers = _headers(guild, plugin)

        for case, event, status, detail in (
            (
                "an event type the plug-in never declared",
                {"event_type": "plugin.tests.shop.never_declared", "payload": {}},
                400,
                PluginChannelMessages.UNKNOWN_EVENT_TYPE,
            ),
            (
                "another plug-in's namespace, though declared",
                {"event_type": "plugin.tests.other.order_created", "payload": {}},
                400,
                PluginChannelMessages.UNKNOWN_EVENT_TYPE,
            ),
            (
                "a payload over the event cap",
                {
                    "event_type": ORDER_CREATED,
                    "payload": {
                        "note": "x" * (channels_service.MAX_EVENT_PAYLOAD_BYTES + 1_000)
                    },
                },
                413,
                PluginChannelMessages.EVENT_TOO_LARGE,
            ),
            (
                "a body over the request bound",
                {"event_type": ORDER_CREATED, "payload": {"note": "x" * (128 * 1024)}},
                413,
                PluginChannelMessages.EVENT_TOO_LARGE,
            ),
            (
                "an initiative the plug-in is not placed in",
                {"event_type": ORDER_CREATED, "payload": {}, "initiative_id": 999},
                403,
                PluginChannelMessages.INITIATIVE_NOT_PLACED,
            ),
        ):
            response = await client.post(f"{BASE}/events", headers=headers, json=event)
            assert response.status_code == status, (case, response.text)
            assert response.json()["code"] == detail, case
        assert await _kept(session, guild.id) == []

        response = await client.post(
            f"{BASE}/events",
            headers=headers,
            json={"event_type": ORDER_CREATED, "payload": {"order_id": "1001"}},
        )

        assert response.status_code == 202, response.text
        assert await _kept(session, guild.id) == [
            {
                "install_id": plugin.id,
                "event_type": ORDER_CREATED,
                "initiative_id": None,
                "payload": {"order_id": "1001"},
            }
        ]


# ---------------------------------------------------------------------------
# Properties
# ---------------------------------------------------------------------------

PROJECTS = ["projects:read", "projects:write"]

#: A list field on tasks, whose elements are in two facets of state.
PULLS = "github.pulls"
PULLS_FIELD = {
    "key": PULLS,
    "name": {"en": "Pull requests"},
    "kind": "link",
    "list": True,
    "on": ["task"],
    "states": {
        "status": {
            "name": {"en": "Status"},
            "values": {
                "open": {"label": {"en": "Open"}},
                "merged": {"label": {"en": "Merged"}},
            },
        },
        "review": {
            "name": {"en": "Review"},
            "values": {"required": {"label": {"en": "Review required"}}},
        },
    },
}


async def _with_task(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """An install placed in one initiative, holding the projects scopes and
    declaring :data:`PULLS_FIELD`, and a task it made there."""
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=PROJECTS,
        declares={"fields": [PULLS_FIELD]},
    )
    headers = install_headers(installed, PROJECTS)
    project = await client.post(
        guild_url(installed.guild.id, "/projects"),
        headers=headers,
        json={"name": "The plug-in's", "initiative_id": installed.placed.id},
    )
    assert project.status_code == 201, project.text
    task = await client.post(
        guild_url(installed.guild.id, "/tasks"),
        headers=headers,
        json={"project_id": project.json()["id"], "title": "The plug-in's"},
    )
    assert task.status_code == 201, task.text
    return installed, task.json()["id"]


async def _stored(session: AsyncSession, guild_id: int) -> list[PropertyValue]:
    """Every plug-in's values in the community, each with its definition."""
    await route_session_to_guild(session, guild_id)
    session.expunge_all()
    return list(
        await session.exec(
            select(PropertyValue)
            .join(
                PropertyDefinition, PropertyDefinition.id == PropertyValue.property_id
            )
            .where(col(PropertyDefinition.install_id).is_not(None))
            .options(selectinload(PropertyValue.definition))
        )
    )


class TestProperties:
    async def test_values_are_kept_read_found_and_removed_with_the_read_scope(
        self, client: AsyncClient, session: AsyncSession, acting_user, role_session
    ):
        """Keeping values changes nothing on the item, so the tool's read
        scope is enough to write them.

        A list field keeps its elements by ref: an upsert adds an element for a
        ref the list does not hold, and merges into the one it does, property
        by property and its state facet by facet; a remove takes the refs it
        holds and passes over the rest; a set replaces the whole list, and a
        null clears it. Every answer, read and look-up gives the list as an
        array, newest first, and an element is a shown row of its own, found by
        its ref.

        Purging the item takes its values. The install keeps values of its own,
        on itself, with no scope and on a token narrowed to an initiative too,
        and they go with the install."""
        installed, task_id = await _with_task(
            client, session, acting_user, role_session
        )
        headers = install_headers(installed, ["projects:read"])

        async def change(**body) -> list:
            response = await client.put(
                f"{BASE}/properties",
                headers=headers,
                json={"entity_type": "task", "entity_id": task_id, **body},
            )
            assert response.status_code == 200, response.text
            return response.json()["values"].get(PULLS, [])

        opened = {
            "ref": "812",
            "url": "https://github.test/pull/812",
            "state": {"status": "open", "review": "required"},
        }
        draft = {"ref": "813", "url": "https://github.test/pull/813"}
        # Written together, so in ref order.
        assert await change(upsert={PULLS: [draft, opened]}) == [opened, draft]
        named = {**draft, "text": "#813"}
        assert await change(upsert={PULLS: [{"ref": "813", "text": "#813"}]}) == [
            named,
            opened,
        ]
        merged = {**opened, "state": {"status": "merged", "review": "required"}}
        assert await change(
            upsert={PULLS: [{"ref": "812", "state": {"status": "merged"}}]}
        ) == [merged, named]
        assert await change(remove={PULLS: ["813", "999"]}) == [merged]

        read = await client.get(
            f"{BASE}/properties",
            headers=headers,
            params={"entity_type": "task", "entity_ids": [task_id]},
        )
        found = await client.get(
            f"{BASE}/properties/lookup",
            headers=headers,
            params={"key": PULLS, "value": "812"},
        )
        assert (
            read.json()["items"]
            == found.json()["items"]
            == [
                {
                    "entity_type": "task",
                    "entity_id": task_id,
                    "values": {PULLS: [merged]},
                }
            ]
        )

        assert await change(values={PULLS: [draft]}) == [draft]
        assert [
            (row.ref, row.value_text, row.value_json)
            for row in await _stored(session, installed.guild.id)
        ] == [("813", "https://github.test/pull/813", {"url": draft["url"]})]
        assert await change(values={PULLS: None}) == []
        assert await _stored(session, installed.guild.id) == []

        written = await client.put(
            f"{BASE}/properties",
            headers=headers,
            json={
                "entity_type": "task",
                "entity_id": task_id,
                "values": {
                    "labels": [["bug"], [], {"p": 1}],
                    "github.issue": 123,
                    "repo": "acme/web",
                    "state": {"open": True},
                },
            },
        )
        assert written.status_code == 200, written.text
        labels = [["bug"], [], {"p": 1}]
        assert written.json() == {
            "values": {
                "labels": labels,
                "github.issue": 123,
                "repo": "acme/web",
                "state": {"open": True},
            }
        }

        removed = await client.put(
            f"{BASE}/properties",
            headers=headers,
            json={
                "entity_type": "task",
                "entity_id": task_id,
                "values": {"state": None},
            },
        )
        kept = {"labels": labels, "github.issue": 123, "repo": "acme/web"}
        assert removed.json() == {"values": kept}

        read = await client.get(
            f"{BASE}/properties",
            headers=headers,
            params={"entity_type": "task", "entity_ids": [task_id, 987654]},
        )
        assert read.status_code == 200, read.text
        item = {"entity_type": "task", "entity_id": task_id, "values": kept}
        assert read.json() == {"items": [item]}

        # An item is found by a value.
        async def find(key: str, value: str) -> list:
            response = await client.get(
                f"{BASE}/properties/lookup",
                headers=headers,
                params={"key": key, "value": value},
            )
            assert response.status_code == 200, response.text
            return response.json()["items"]

        assert await find("github.issue", "123") == [item]
        assert [i["entity_id"] for i in await find("repo", "acme/web")] == [task_id]
        assert await find("github.issue", "124") == []

        seat = installed.seat
        trashed = await client.delete(seat.g(f"/tasks/{task_id}"), headers=seat.headers)
        assert trashed.status_code == 204, trashed.text
        assert {
            row.definition.key for row in await _stored(session, installed.guild.id)
        } == set(kept)
        purged = await client.delete(
            seat.g(f"/trash/task/{task_id}/purge"), headers=seat.headers
        )
        assert purged.status_code == 204, purged.text
        assert await _stored(session, installed.guild.id) == []

        own = install_headers(installed, [], initiative_id=installed.placed.id)
        written = await client.put(
            f"{BASE}/properties",
            headers=own,
            json={"entity_type": "plugin", "values": {"sync.cursor": "abc"}},
        )
        assert written.status_code == 200, written.text
        read = await client.get(
            f"{BASE}/properties", headers=own, params={"entity_type": "plugin"}
        )
        assert read.json() == {
            "items": [
                {
                    "entity_type": "plugin",
                    "entity_id": installed.plugin.id,
                    "values": {"sync.cursor": "abc"},
                }
            ]
        }

        await route_session_to_guild(session, installed.guild.id)
        await session.delete(await session.get(GuildPlugin, installed.plugin.id))
        await session.commit()
        assert await _stored(session, installed.guild.id) == []

    async def test_a_write_past_the_caps_or_out_of_reach_is_refused(
        self, client: AsyncClient, session: AsyncSession, acting_user, role_session
    ):
        """Each value, and each element of a list, is measured alone; a list
        counts as one key, and its elements' bytes add up. A write that
        replaces a full item is measured after. An item in an initiative the
        install is not placed in, and an item of a tool whose scope the token
        does not carry, is refused and left out."""
        installed, task_id = await _with_task(
            client, session, acting_user, role_session
        )

        async def put(task: int, scopes: list[str], **body):
            return await client.put(
                f"{BASE}/properties",
                headers=install_headers(installed, scopes),
                json={"entity_type": "task", "entity_id": task, **body},
            )

        invalid_key = (400, PluginChannelMessages.PROPERTY_KEY_INVALID)
        too_large = (413, PluginChannelMessages.PROPERTY_VALUE_TOO_LARGE)
        limit = (409, PluginChannelMessages.PROPERTY_LIMIT_REACHED)
        invalid = (400, PluginChannelMessages.INVALID_PAYLOAD)
        mismatch = (400, PluginChannelMessages.PROPERTY_LIST_MISMATCH)
        for case, body, want in (
            ("uppercase", {"values": {"Github": 1}}, invalid_key),
            ("leading-digit", {"values": {"1st": 1}}, invalid_key),
            ("dash", {"values": {"a-b": 1}}, invalid_key),
            ("long-key", {"values": {"a" * 65: 1}}, invalid_key),
            ("large-value", {"values": {"note": "x" * 8200}}, too_large),
            ("too-many-keys", {"values": {f"k{i}": i for i in range(33)}}, limit),
            (
                "too-many-bytes",
                {"values": {f"k{i}": "x" * 8000 for i in range(9)}},
                limit,
            ),
            ("no-change", {}, invalid),
            (
                "a-key-changed-twice",
                {"values": {PULLS: None}, "remove": {PULLS: ["812"]}},
                invalid,
            ),
            (
                "elements-of-a-key-not-a-list",
                {"upsert": {"state": [{"ref": "812"}]}},
                mismatch,
            ),
            ("a-list-set-to-one-value", {"values": {PULLS: {"ref": "812"}}}, mismatch),
            (
                "an-element-without-a-ref",
                {"upsert": {PULLS: [{"url": "https://github.test/pull/812"}]}},
                invalid,
            ),
            (
                "a-large-element",
                {"upsert": {PULLS: [{"ref": "812", "text": "x" * 8200}]}},
                too_large,
            ),
            (
                "a-list-past-the-item",
                {
                    "values": {
                        PULLS: [{"ref": f"{i}", "text": "x" * 8000} for i in range(9)]
                    }
                },
                limit,
            ),
        ):
            response = await put(task_id, ["projects:read"], **body)
            got = (response.status_code, response.json()["code"])
            assert got == want, (case, response.text)

        project = await create_project(session, installed.unplaced, installed.seat.user)
        elsewhere = await create_task(session, project)
        unplaced = await put(elsewhere.id, ["projects:read"], values={"k": 1})
        assert unplaced.status_code == 404, unplaced.text
        assert unplaced.json()["code"] == PluginChannelMessages.PROPERTY_ITEM_NOT_FOUND
        unscoped = await put(task_id, [], values={"k": 1})
        assert unscoped.status_code == 403, unscoped.text
        assert unscoped.json()["code"] == PluginMessages.SCOPE_REQUIRED
        assert await _stored(session, installed.guild.id) == []

        full = {f"k{i}": i for i in range(32)}
        assert (await put(task_id, ["projects:read"], values=full)).status_code == 200
        replaced = await put(
            task_id, ["projects:read"], values={**dict.fromkeys(full), "fresh": 1}
        )
        assert replaced.status_code == 200, replaced.text
        assert replaced.json()["values"] == {"fresh": 1}

        # Kept while the scope was held, and out of sight without it.
        assert (
            await put(task_id, ["projects:read"], values={"k": 1})
        ).status_code == 200
        read = await client.get(
            f"{BASE}/properties",
            headers=install_headers(installed, []),
            params={"entity_type": "task", "entity_ids": [task_id]},
        )
        assert read.json() == {"items": []}

    async def test_another_install_neither_reads_nor_writes_the_rows(
        self, client: AsyncClient, session: AsyncSession, acting_user, role_session
    ):
        """Held by the table's policies, not by the routes: routed as one
        install, another install's rows on the same item are out of reach."""
        installed, task_id = await _with_task(
            client, session, acting_user, role_session
        )
        other = await create_guild_plugin(
            session,
            installed.guild,
            installed.seat.user,
            definition={
                "plugin_kind": "service",
                "service": {"public_id": "tests.other"},
            },
            listing_uid="OTHERLISTING01",
        )
        task = await session.get(Task, task_id)
        mine, theirs = [
            await create_property_definition(
                session, None, plugin=plugin, key="k", type=PropertyType.json
            )
            for plugin in (installed.plugin, other)
        ]
        for definition in (mine, theirs):
            await create_property_value(session, task, definition, value_json=1)

        s = await role_session("app_user")
        await route_as_install(
            s,
            guild_id=installed.guild.id,
            install_id=installed.plugin.id,
            client_id=CLIENT,
            scopes=["projects:read"],
        )
        seen = await s.exec(select(PropertyValue.property_id))
        assert seen.all() == [mine.id]
        moved = await s.exec(
            update(PropertyValue)
            .where(col(PropertyValue.property_id) == theirs.id)
            .values(value_json=2)
        )
        assert moved.rowcount == 0
        s.add(
            PropertyValue(
                entity_type="task",
                entity_id=task_id,
                property_id=theirs.id,
                ref="j",
                value_json=1,
            )
        )
        with pytest.raises(DBAPIError, match="row-level security"):
            await s.commit()
        await s.rollback()

        assert [
            (row.definition.key, row.value_json)
            for row in await _stored(session, installed.guild.id)
            if row.definition.install_id == other.id
        ] == [("k", 1)]


#: A field on tasks, one on events only, and a list on tasks.
_FIELDS = {
    "fields": [
        {
            "key": "github.issue",
            "name": {"en": "Issue"},
            "kind": "number",
            "on": ["task"],
        },
        {
            "key": "lane",
            "name": {"en": "Lane"},
            "kind": "text",
            "on": ["calendar_event"],
        },
        PULLS_FIELD,
    ]
}


async def _shown_board(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """An install declaring :data:`_FIELDS`, placed for its initiative's
    ``member`` role, a task its members and the install read, a member there,
    and the install's values on the task: a declared key and private ones."""
    installed = await install_plugin(
        session, acting_user, role_session, granted=["projects:read"], declares=_FIELDS
    )
    project = await create_project(session, installed.placed, installed.seat.user)
    await create_resource_grant(session, project, all_initiative_members=True)
    task = await create_task(session, project)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=installed.guild,
        initiative=installed.placed,
        initiative_role="member",
    )
    await route_session_to_guild(session, installed.guild.id)
    role_id = (
        await session.exec(
            select(InitiativeMember.role_id).where(
                InitiativeMember.initiative_id == installed.placed.id,
                InitiativeMember.user_id == member.user.id,
            )
        )
    ).one()
    session.add(
        InitiativeRule(
            initiative_id=installed.placed.id,
            initiative_role_id=role_id,
            install_id=installed.plugin.id,
            key="use",
            enabled=True,
        )
    )
    await session.commit()
    written = await client.put(
        f"{BASE}/properties",
        headers=install_headers(installed, ["projects:read"]),
        json={
            "entity_type": "task",
            "entity_id": task.id,
            "values": {"github.issue": 123, "lane": "a", "sync.etag": "x"},
        },
    )
    assert written.status_code == 200, written.text
    return installed, member, task


async def _viewer(session: AsyncSession, acting_user, installed):
    """A reader in the placed initiative whose role is no manager's and was
    not given the install's ``use``."""
    await route_session_to_guild(session, installed.guild.id)
    await create_custom_role(
        session, initiative_id=installed.placed.id, name="viewer", display_name="Viewer"
    )
    await session.commit()
    return await acting_user(
        guild_role=CommunityRole.member,
        guild=installed.guild,
        initiative=installed.placed,
        initiative_role="viewer",
    )


def _shown(rows: list[PropertyValue]) -> dict[str, bool]:
    return {
        str(row.definition.key): row.entity_type in row.definition.shown_on
        for row in rows
        if row.definition is not None
    }


def _drawn(values: list[dict]) -> list[tuple]:
    """The plug-ins' values among an item's, as ``(install, key, value)``."""
    return [(v["install_id"], v["key"], v["value"]) for v in values if v["install_id"]]


class TestShownValues:
    async def test_a_value_is_shown_where_declared_to_whom_the_plugins_actions_reach(
        self, client: AsyncClient, session: AsyncSession, acting_user, role_session
    ):
        """A value is shown where its key is a field on the item's kind: on
        every write, and again when the install moves to a version that
        declares other fields; the install's own values never.

        It reaches whom the plug-in's actions would: the install on, placed in
        the task's initiative, the reader's role given its ``use`` (or the
        reader a manager there, or its admin), and the reader old enough.
        Through the task's read and its list, and through the table's policies:
        a member reads the shown row alone, and a member of another initiative
        reads none."""
        installed, member, task = await _shown_board(
            client, session, acting_user, role_session
        )
        await client.put(
            f"{BASE}/properties",
            headers=install_headers(installed, []),
            json={"entity_type": "plugin", "values": {"github.issue": 1}},
        )
        stored = await _stored(session, installed.guild.id)
        assert _shown([r for r in stored if r.entity_type == "task"]) == {
            "github.issue": True,
            "lane": False,
            "sync.etag": False,
        }
        assert _shown([r for r in stored if r.entity_type == "plugin"]) == {
            "github.issue": False
        }

        manager = await acting_user(
            guild_role=CommunityRole.member,
            guild=installed.guild,
            initiative=installed.placed,
            initiative_role="project_manager",
        )
        viewer = await _viewer(session, acting_user, installed)
        shown = [(installed.plugin.id, "github.issue", 123)]

        async def drawn(actor=member) -> list:
            read = await client.get(actor.g(f"/tasks/{task.id}"), headers=actor.headers)
            assert read.status_code == 200, read.text
            return _drawn(read.json()["properties"])

        async def change(**values) -> None:
            await route_session_to_guild(session, installed.guild.id)
            await session.exec(
                update(GuildPlugin)
                .where(GuildPlugin.id == installed.plugin.id)
                .values(**values)
            )
            await session.commit()

        assert await drawn() == shown
        conditions = json.dumps(
            [{"field": "project_id", "op": "eq", "value": task.project_id}]
        )
        listed = await client.get(
            member.g(f"/tasks?conditions={conditions}"), headers=member.headers
        )
        assert [_drawn(row["properties"]) for row in listed.json()["items"]] == [shown]
        outsider = await acting_user(
            guild_role=CommunityRole.member,
            guild=installed.guild,
            initiative=installed.unplaced,
            initiative_role="member",
        )
        for actor, keys in ((member, ["github.issue"]), (outsider, [])):
            s = await role_session("app_user")
            await route_as(s, user_id=actor.user.id, guild_id=installed.guild.id)
            seen = await s.exec(
                select(PropertyDefinition.key).join(
                    PropertyValue, PropertyValue.property_id == PropertyDefinition.id
                )
            )
            assert seen.all() == keys
            await s.rollback()
        assert await drawn(installed.seat) == shown
        assert await drawn(manager) == shown
        assert await drawn(viewer) == [], "a role not given the install's use"

        await change(
            definition={**installed.plugin.definition, "minimum_age": {"default": 16}}
        )
        assert await drawn() == [], "a reader too young for the plug-in"
        await change(definition=installed.plugin.definition)

        await change(enabled=False)
        assert await drawn() == [], "an install turned off"
        await change(enabled=True)

        await route_session_to_guild(session, installed.guild.id)
        await session.exec(
            delete(PluginPlacement).where(
                PluginPlacement.install_id == installed.plugin.id
            )
        )
        await session.commit()
        assert await drawn() == [], "an install not placed there"

        # The new version is read from the install, as it stands when no
        # write is between reading the old one and committing.
        await change(
            definition={
                **installed.plugin.definition,
                "fields": [
                    {**_FIELDS["fields"][1], "key": "sync.etag", "on": ["task"]},
                    {**_FIELDS["fields"][1], "on": ["calendar_event", "task"]},
                ],
            }
        )
        await properties_service.sync_definitions(
            installed.guild.id, installed.plugin.id
        )
        stored = await _stored(session, installed.guild.id)
        assert _shown([r for r in stored if r.entity_type == "task"]) == {
            "github.issue": False,
            "lane": True,
            "sync.etag": True,
        }
        assert _shown([r for r in stored if r.entity_type == "plugin"]) == {
            "github.issue": False
        }

    async def test_only_a_shown_value_is_heard_and_a_task_list_filters_by_it(
        self, client: AsyncClient, session: AsyncSession, acting_user, role_session
    ):
        """Only a shown value is heard as a change to the task. A task list
        filters by a field where it is drawn: by the value's number, and by
        whether there is one; by any element of a list, and by the key an
        element names for a facet of the field's states. For a reader not
        drawn the field, and by a facet the field does not declare, the filter
        matches nothing, as one on a property the reader cannot see does."""
        installed, member, task = await _shown_board(
            client, session, acting_user, role_session
        )
        headers = install_headers(installed, ["projects:read"])

        async def heard() -> list:
            await route_session_to_guild(session, installed.guild.id)
            session.expunge_all()
            rows = await session.exec(
                select(EventOutbox).where(
                    literal("plugin_values") == any_(EventOutbox.changed)
                )
            )
            return [
                (e.resource_type, e.resource_id, e.action, e.actor_install_id)
                for e in rows
            ]

        async def write(**body) -> None:
            response = await client.put(
                f"{BASE}/properties",
                headers=headers,
                json={"entity_type": "task", "entity_id": task.id, **body},
            )
            assert response.status_code == 200, response.text

        event = ("tasks", task.id, "updated", installed.plugin.id)
        # Of the board's three keys, one is shown.
        assert await heard() == [event]
        await write(values={"sync.etag": "y", "lane": None})
        assert await heard() == [event]
        await write(values={"github.issue": 124})
        assert await heard() == [event, event]
        await write(values={"github.issue": 123})
        assert await heard() == [event, event, event]

        pulls = [
            {"ref": "812", "url": "https://github.test/pull/812"},
            {
                "ref": "813",
                "url": "https://github.test/pull/813",
                "state": {"status": "merged"},
            },
        ]
        await write(upsert={PULLS: pulls})
        read = await client.get(member.g(f"/tasks/{task.id}"), headers=member.headers)
        assert (installed.plugin.id, PULLS, pulls) in _drawn(read.json()["properties"])
        await route_session_to_guild(session, installed.guild.id)
        project = await session.get(Project, task.project_id)
        assert project is not None
        other = await create_task(session, project)
        viewer = await _viewer(session, acting_user, installed)
        issue = f"plugin:{installed.plugin.id}:github.issue"
        listing = f"plugin:{installed.plugin.id}:{PULLS}"

        async def listed(
            op: str, value, actor=member, field: str = issue, **facet
        ) -> set[int]:
            conditions = json.dumps(
                [
                    {"field": "project_id", "op": "eq", "value": task.project_id},
                    {
                        "field": "plugin_values",
                        "op": op,
                        "value": {"field": field, "value": value, **facet},
                    },
                ]
            )
            got = await client.get(
                actor.g(f"/tasks?conditions={conditions}"), headers=actor.headers
            )
            assert got.status_code == 200, got.text
            return {row["id"] for row in got.json()["items"]}

        assert await listed("eq", 123) == {task.id}
        assert await listed("gt", 200) == set()
        assert await listed("is_null", True) == {other.id}
        assert await listed("is_null", False) == {task.id}
        assert await listed("eq", 123, viewer) == set()
        assert await listed("is_null", True, viewer) == set()
        assert await listed("eq", pulls[0]["url"], field=listing) == {task.id}
        assert await listed("eq", "merged", field=listing, facet="status") == {task.id}
        assert await listed("in_", ["open"], field=listing, facet="status") == set()
        assert await listed("is_null", True, field=listing, facet="status") == {
            other.id
        }
        assert await listed("eq", "merged", field=listing, facet="colour") == set()
        # Nor does an ordinary property filter reach the plug-in's values: to
        # it the plug-in's field is a property it does not know.
        issue_id = (
            await session.exec(
                select(PropertyDefinition.id).where(
                    PropertyDefinition.install_id == installed.plugin.id,
                    PropertyDefinition.key == "github.issue",
                )
            )
        ).one()
        conditions = json.dumps(
            [
                {"field": "project_id", "op": "eq", "value": task.project_id},
                {
                    "field": "property_values",
                    "op": "eq",
                    "value": {"property_id": issue_id, "value": 124},
                },
            ]
        )
        unreached = await client.get(
            member.g(f"/tasks?conditions={conditions}"), headers=member.headers
        )
        assert unreached.status_code == 200, unreached.text
        assert unreached.json()["items"] == []

    async def test_a_value_is_kept_in_its_types_column(
        self, client: AsyncClient, session: AsyncSession, acting_user, role_session
    ):
        """Each declared kind in its column, a scale out of its ``max`` as a
        figure out of 100, a value beside its state with the state kept apart,
        and a value that is not one of its kind's refused. A select's options
        and money's currency come with the values a reader is shown. On an
        event as on a task: whoever reads it reads the values of the fields the
        install declares on events, and none of its private ones."""
        kinds = {"when": "date", "health": "badge", "done": "scale", "count": "number"}
        stage = {
            "key": "stage",
            "name": {"en": "Stage"},
            "kind": "select",
            "on": ["task"],
            "options": [
                {
                    "value": "won",
                    "label": {"de": "Gewonnen", "en": "Won"},
                    "color": "#22aa55",
                }
            ],
        }
        price = {
            "key": "price",
            "name": {"en": "Price"},
            "kind": "currency",
            "on": ["task"],
            "currency": "EUR",
        }
        owner = {
            "key": "owner",
            "name": {"en": "Owner"},
            "kind": "user_reference",
            "on": ["task"],
        }
        reviewers = {
            "key": "reviewers",
            "name": {"en": "Reviewers"},
            "kind": "user_reference",
            "list": True,
            "on": ["task"],
        }
        room = {
            "key": "venue.room",
            "name": {"en": "Room"},
            "kind": "text",
            "on": ["calendar_event"],
        }
        installed = await install_plugin(
            session,
            acting_user,
            role_session,
            granted=["projects:read", "calendars:read"],
            declares={
                "fields": [
                    *(
                        {"key": key, "name": {"en": key}, "kind": kind, "on": ["task"]}
                        for key, kind in kinds.items()
                    ),
                    stage,
                    price,
                    owner,
                    reviewers,
                    room,
                ]
            },
        )
        seat = installed.seat
        project = await create_project(session, installed.placed, seat.user)
        await create_resource_grant(session, project, all_initiative_members=True)
        task = await create_task(session, project)

        async def put(values: dict):
            return await client.put(
                f"{BASE}/properties",
                headers=install_headers(installed, ["projects:read"]),
                json={"entity_type": "task", "entity_id": task.id, "values": values},
            )

        written = await put(
            {
                "when": "2026-10-11",
                "health": {"text": "passing", "tone": "positive"},
                "done": {"value": 3, "max": 4},
                "count": {"value": 5, "state": {"status": "open"}},
            }
        )
        assert written.status_code == 200, written.text
        assert written.json()["values"] == {
            "when": "2026-10-11",
            "health": {"text": "passing", "tone": "positive"},
            "done": 75,
            "count": {"value": 5, "state": {"status": "open"}},
        }
        stored = {
            row.definition.key: (
                row.value_date,
                row.value_text,
                row.value_number,
                row.state,
            )
            for row in await _stored(session, installed.guild.id)
        }
        assert stored == {
            "when": (date(2026, 10, 11), None, None, None),
            "health": (None, "passing", None, None),
            "done": (None, None, 75, None),
            "count": (None, None, 5, {"status": "open"}),
        }
        # The seat, as this install knows them.
        seat_ref = await plugin_refs.ensure_plugin_ref(
            guild_id=installed.guild.id,
            public_id=CLIENT,
            user_id=seat.user.id,
        )
        chosen = await put({"stage": "won", "price": 12.5, "owner": seat_ref})
        assert chosen.status_code == 200, chosen.text
        assert chosen.json()["values"]["owner"] == seat_ref
        # A person a list's element holds stays when a later change, naming
        # nobody, merges only a state into it.
        listed = await client.put(
            f"{BASE}/properties",
            headers=install_headers(installed, ["projects:read"]),
            json={
                "entity_type": "task",
                "entity_id": task.id,
                "upsert": {"reviewers": [{"ref": "a", "value": seat_ref}]},
            },
        )
        assert listed.status_code == 200, listed.text
        merged = await client.put(
            f"{BASE}/properties",
            headers=install_headers(installed, ["projects:read"]),
            json={
                "entity_type": "task",
                "entity_id": task.id,
                "upsert": {"reviewers": [{"ref": "a", "state": {"review": "done"}}]},
            },
        )
        assert merged.status_code == 200, merged.text
        assert merged.json()["values"]["reviewers"] == [
            {"ref": "a", "value": seat_ref, "state": {"review": "done"}}
        ]

        async def shown_to(locale: str) -> dict:
            await session.exec(
                update(User).where(User.id == seat.user.id).values(locale=locale)
            )
            await session.commit()
            read = await client.get(seat.g(f"/tasks/{task.id}"), headers=seat.headers)
            return {v["key"]: v for v in read.json()["properties"] if v["install_id"]}

        shown = await shown_to("en")
        assert (shown["stage"]["value"], shown["stage"]["options"]) == (
            "won",
            [{"value": "won", "label": "Won", "color": "#22aa55"}],
        )
        assert (shown["price"]["value"], shown["price"]["currency"]) == (12.5, "EUR")
        # A person reads the person a plug-in names as a property's is read.
        assert shown["owner"]["value"]["id"] == seat.user.id
        assert shown["owner"]["value"]["username"] == seat.user.username
        # The same value, read by somebody reading German.
        assert (await shown_to("de"))["stage"]["options"] == [
            {"value": "won", "label": "Gewonnen", "color": "#22aa55"}
        ]
        for refused in (
            {"done": 101},
            {"when": 3},
            {"health": "passing"},
            {"stage": "lost"},
        ):
            response = await put(refused)
            assert response.status_code == 400, response.text
            assert (
                response.json()["code"] == PluginChannelMessages.PROPERTY_VALUE_INVALID
            )

        calendar = await create_calendar(session, installed.placed, seat.user)
        event = await create_calendar_event(session, calendar, seat.user)
        written = await client.put(
            f"{BASE}/properties",
            headers=install_headers(installed, ["calendars:read"]),
            json={
                "entity_type": "calendar_event",
                "entity_id": event.id,
                "values": {"venue.room": "B2", "sync.etag": "x"},
            },
        )
        assert written.status_code == 200, written.text
        read = await client.get(
            seat.g(f"/calendar-events/{event.id}"), headers=seat.headers
        )
        assert read.status_code == 200, read.text
        assert _drawn(read.json()["properties"]) == [
            (installed.plugin.id, "venue.room", "B2")
        ]
