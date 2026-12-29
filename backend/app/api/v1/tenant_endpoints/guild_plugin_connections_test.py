"""Configuring a plug-in, connecting to it, and every way that access ends.

Four things carry the weight here.

**A credential goes in and does not come back.** Every read of an install
reports which fields hold a value and never the value, for the member who typed
it and the guild admin who governs the install alike. The tests read the whole
payload and assert the plaintext is nowhere in it, rather than checking the one
field somebody remembered to hide.

**A personal connection is the member's, and the seat's to govern.** One member
must not see another's row; the seat that decides what the community hands
outward sees every one. That is a database policy rather than an endpoint
branch, so the tests exercise it through real roles: the ``client`` fixture
executes as ``app_user`` under the guild role it routes into.

**Installation never waits on a person.** A plug-in whose credentials are supplied
per member installs with none present and reports itself as needing no
configuration — connecting is something members do afterwards, if they want
what it unlocks.

**Access ends when the relationship does.** Leaving, being removed, being
revoked or blocked, closing an account, uninstalling and deleting the guild each
delete the stored values, and each queues the revocation that tells the plug-in to
let go at the vendor. The teardown tests assert on the rows *and* on the
recorded revocations, because deleting our copy is only half of it.
"""

import asyncio
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.encryption import SALT_PLUGIN_CONFIG, encrypt_field
from app.core.messages import GuildMessages, GuildPluginMessages, MarketplaceMessages
from app.models.platform.guild import CommunityRole
from app.models.platform.plugin_install import PluginInstallClaim
from app.models.tenant.guild_plugin_user_connection import GuildPluginUserConnection
from app.models.tenant.plugin_connection_secret import PluginConnectionSecret
from app.services import sweep_timers
from app.services.marketplace import plugin_installs
from app.services.marketplace.registration_lookup import invalidate_registrations
from app.services.tenant import plugin_connection_flows as flows
from app.services.tenant import plugin_revocation
from app.services.tenant.plugin_connection_flows import HookAnswer, callback_url
from app.services.tenant.plugin_connections import load_connection_secrets
from app.testing import (
    create_guild,
    create_guild_membership,
    create_guild_plugin,
    create_marketplace_listing,
    create_plugin_service_registration,
    create_plugin_user_connection,
    emitted,
    marketplace_uid,
    route_session_to_guild,
    sealed_vendor_values,
    signed_in_headers,
)


def _field(key: str, field_type: str, **extra) -> dict:
    return {"key": key, "type": field_type, "label": {"en": key}, **extra}


ADMIN_CONNECTION = {
    "id": "admin",
    "scope": "static",
    "label": {"en": "Admin API"},
    "access_hint": {"api": "Admin", "scopes": ["read_orders"]},
    "fields": [
        _field("shop_domain", "string", required=True),
        _field("admin_token", "secret", required=True),
    ],
}

#: The vendor's own client, as a flow names it.
VENDOR_FLOW = {
    "type": "oauth2",
    "authorize_url": "https://github.test/login/oauth/authorize",
    "token_url": "https://github.test/login/oauth/access_token",
    "client_id": "{vendor.client_id}",
    "client_secret": "{vendor.client_secret}",
    "scopes": [],
    "pkce": True,
    "after_connect": True,
}

GITHUB_CONNECTION = {
    "id": "github",
    "scope": "interactive",
    "label": {"en": "GitHub"},
    "fields": [_field("login", "string", managed=True)],
    "flow": {**VENDOR_FLOW, "revoke": "hook"},
}

#: A guild-wide credential obtained rather than typed.
#:
#: The case this exists for is the one no text box can express: a vendor whose
#: organization-wide install is a page of its own, where somebody who owns the
#: account chooses what the plug-in may see. The person signs in, and the plug-in's
#: after_connect hook says which installation they control (or that the install
#: page comes next) — so every field is ``managed``.
WORKSPACE_CONNECTION = {
    "id": "workspace",
    "scope": "static",
    "label": {"en": "Organization"},
    "fields": [_field("owner", "string", managed=True)],
    "flow": {
        **VENDOR_FLOW,
        "install_url": "https://github.test/apps/{vendor.app_slug}/installations/new",
    },
}

#: What the manifest asks the operator for.
VENDOR_BLOCK = {
    "fields": [
        {"key": key, "type": "string", "label": {"en": key}}
        for key in ("client_id", "client_secret", "app_slug")
    ]
}

#: What the operator supplied for the vendor client.
VENDOR_VALUES = {
    "client_id": "client-123",
    "client_secret": "client-secret-456",
    "app_slug": "initiative-test",
}

SERVICE_DEFINITION = {
    "plugin_kind": "service",
    "vendor": VENDOR_BLOCK,
    "service": {"public_id": "tests.shop", "protocol": 1},
    "features": [],
    "connections": [ADMIN_CONNECTION, GITHUB_CONNECTION],
}

#: The same plug-in, where the guild-wide half is obtained rather than typed.
#:
#: Kept apart from ``SERVICE_DEFINITION`` on purpose: an unsatisfied static
#: connection is an install that needs configuring, and every test about
#: something else would start asserting around one.
WORKSPACE_DEFINITION = {
    "plugin_kind": "service",
    "vendor": VENDOR_BLOCK,
    "service": {"public_id": "tests.shop", "protocol": 1},
    "features": [],
    "connections": [WORKSPACE_CONNECTION, GITHUB_CONNECTION],
}

MEMBER_ONLY_DEFINITION = {
    "plugin_kind": "service",
    "vendor": VENDOR_BLOCK,
    "service": {"public_id": "tests.gh", "protocol": 1},
    "features": [],
    "connections": [GITHUB_CONNECTION],
}

SECRET = "shpat_supersecret"
VALID_ADMIN_VALUES = {"shop_domain": "example.test", "admin_token": SECRET}


async def _install(session: AsyncSession, actor, definition=SERVICE_DEFINITION):
    return await create_guild_plugin(
        session, actor.guild, actor.user, definition=definition
    )


async def _rows(session: AsyncSession, guild_id: int) -> list:
    """The connection rows as stored, read past RLS via the setup session."""
    await route_session_to_guild(session, guild_id)
    return list((await session.exec(select(GuildPluginUserConnection))).all())


@pytest.fixture(autouse=True)
async def wired_plugin_services(session: AsyncSession):
    """The deployment has both test plug-ins wired up.

    Starting a member's vendor flow sends them to the plug-in's own URL, which
    comes from a registration — so a guild whose plug-in service is not registered
    here has nowhere to send anyone. Every test in this file assumes the
    ordinary case: the operator wired the plug-in up, and it is switched on.
    """
    return [
        await create_plugin_service_registration(
            session,
            public_id=public_id,
            base_url=f"https://{slug}.example.test",
            vendor_values=sealed_vendor_values(VENDOR_VALUES),
        )
        for public_id, slug in (("tests.shop", "shop"), ("tests.gh", "github"))
    ]


async def _connected(
    session: AsyncSession, actor, plugin, connection_id: str = "github"
) -> GuildPluginUserConnection:
    """A member connection as a completed flow leaves it."""
    return await create_plugin_user_connection(
        session,
        plugin,
        actor.user,
        connection_id=connection_id,
        config={"login": "someone"},
        secrets={"access_token": encrypt_field("gho_member", SALT_PLUGIN_CONFIG)},
    )


@pytest.fixture
def recorded_revocations(monkeypatch):
    """Capture what each teardown asked the plug-ins to revoke.

    The transport itself belongs to the plug-in protocol; what this phase owes is
    that an intent is raised for every credential it deletes, addressed by the
    handle the plug-in knows it by. Recorded as the commit hands them over.
    """
    captured: list = []

    def _capture(intents):
        captured.extend(intents)
        return asyncio.sleep(0)

    monkeypatch.setattr(plugin_revocation, "dispatch_revocations", _capture)
    return captured


async def _connected_member(client, acting_user, session, admin):
    plugin = await _install(session, admin)
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    await _connected(session, member, plugin)
    return plugin, member


# ---------------------------------------------------------------------------
# Installing a service plug-in, and its guild-scoped configuration
# ---------------------------------------------------------------------------


async def test_a_service_listing_installs_without_waiting_on_a_connection(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """Installing through the endpoint is what makes this whole file reachable
    in production: the row pins the listing's definition, and the form a guild
    fills in is read straight off it. A guild credential is reported as
    outstanding; a plug-in with only member connections needs no configuration,
    because nobody has to connect for the install to be valid."""
    uid = marketplace_uid("servicelisting")
    await create_marketplace_listing(
        session,
        uid=uid,
        public_id="tests.service",
        kind="plugin",
        definition=SERVICE_DEFINITION,
    )
    a = await acting_user(guild_role=CommunityRole.superadmin)
    response = await client.post(
        a.g("/plugins"), headers=a.headers, json={"listing_uid": uid}
    )
    assert response.status_code == 201, response.text
    plugin_id = response.json()["id"]

    detail = (await client.get(a.g(f"/plugins/{plugin_id}"), headers=a.headers)).json()
    assert [c["id"] for c in detail["connections"]] == ["admin", "github"]
    assert detail["needs_config"] is True

    plugin = await _install(session, a, MEMBER_ONLY_DEFINITION)
    response = await client.get(a.g(f"/plugins/{plugin.id}"), headers=a.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["needs_config"] is False
    assert body["config_state"] == "unverified"
    assert [c["id"] for c in body["connections"]] == ["github"]
    assert body["connections"][0]["satisfied"] is False


async def test_the_seat_configures_a_credential_that_reads_back_only_as_presence(
    client: AsyncClient, acting_user, session: AsyncSession, recorded_revocations
):
    """Values are validated against the pinned schema, and writing them resets
    whatever the plug-in said about the old ones. The seat reads back what it
    set, to edit it; an administrator below the seat and a member are told only
    that it is there, and the secret is in no payload. Clearing it revokes it."""
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await create_guild_plugin(
        session,
        seat.guild,
        seat.user,
        definition=SERVICE_DEFINITION,
        config_state="ok",
    )
    admin = await acting_user(guild_role=CommunityRole.admin, guild=seat.guild)
    member = await acting_user(guild_role=CommunityRole.member, guild=seat.guild)
    url = f"/plugins/{plugin.id}/config"

    for actor, values, status, code in (
        (
            member,
            {"admin": VALID_ADMIN_VALUES},
            403,
            GuildMessages.COMMUNITY_SUPERADMIN_REQUIRED,
        ),
        (
            seat,
            {"admin": {**VALID_ADMIN_VALUES, "nope": "x"}},
            400,
            GuildPluginMessages.CONFIG_UNKNOWN_FIELD,
        ),
        (
            seat,
            {"stripe": {"key": "x"}},
            400,
            GuildPluginMessages.CONFIG_UNKNOWN_CONNECTION,
        ),
        # A per-member connection is that member's to make, and the plug-in
        # writes the result.
        (
            seat,
            {"github": {"access_token": "gho_x"}},
            400,
            GuildPluginMessages.CONNECTION_NOT_STATIC,
        ),
        (
            seat,
            {"admin": {"shop_domain": "example.test"}},
            400,
            GuildPluginMessages.CONFIG_REQUIRED_FIELD,
        ),
    ):
        response = await client.put(
            actor.g(url), headers=actor.headers, json={"values": values}
        )
        assert response.status_code == status, values
        assert response.json()["code"] == code
    detail = (
        await client.get(seat.g(f"/plugins/{plugin.id}"), headers=seat.headers)
    ).json()
    assert detail["config_state"] == "ok"

    response = await client.put(
        seat.g(url),
        headers=seat.headers,
        json={"values": {"admin": VALID_ADMIN_VALUES}},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    block = next(c for c in body["connections"] if c["id"] == "admin")
    assert block["has_value"] == {"shop_domain": True, "admin_token": True}
    assert block["satisfied"] is True
    assert body["needs_config"] is False
    assert body["config_state"] == "unverified"
    # The whole payload, not just the field somebody remembered to hide.
    assert SECRET not in response.text

    for viewer, values in (
        (seat, {"shop_domain": "example.test"}),
        (admin, {}),
        (member, {}),
    ):
        read = await client.get(
            viewer.g(f"/plugins/{plugin.id}"), headers=viewer.headers
        )
        block = next(c for c in read.json()["connections"] if c["id"] == "admin")
        assert block["values"] == values
        assert block["has_value"] == {"shop_domain": True, "admin_token": True}
        assert SECRET not in read.text
        listed = await client.get(viewer.g("/plugins"), headers=viewer.headers)
        assert SECRET not in listed.text

    response = await client.delete(
        seat.g(f"/plugins/{plugin.id}/connections/admin"), headers=seat.headers
    )
    assert response.status_code == 204
    assert [i.connection_id for i in recorded_revocations] == ["admin"]
    body = (
        await client.get(seat.g(f"/plugins/{plugin.id}"), headers=seat.headers)
    ).json()
    assert body["needs_config"] is True


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

#: A unique setting Initiative assigns from the community's name.
PREFIX_SETTING = {
    "key": "task_prefix",
    "type": "string",
    "label": {"en": "Task prefix"},
    "unique": True,
    "assigned": "community_name",
}

SETTINGS_DEFINITION = {
    **MEMBER_ONLY_DEFINITION,
    "settings": [
        PREFIX_SETTING,
        {"key": "team", "type": "string", "label": {"en": "Team"}},
    ],
}

SETTINGS_UID = marketplace_uid("prefixed")


async def _seat(acting_user, session: AsyncSession, name: str):
    """The seat of a community called ``name``."""
    return await acting_user(
        guild_role=CommunityRole.superadmin,
        guild=await create_guild(session, name=name),
    )


def _setting(body: dict, key: str) -> tuple:
    """A setting's value and earlier values, as the detail reports them."""
    setting = next(one for one in body["settings"] if one["key"] == key)
    return setting["value"], setting["aliases"]


async def _claims(session: AsyncSession) -> set[tuple]:
    """Every claimed value, read past RLS by the setup session."""
    rows = (await session.exec(select(PluginInstallClaim))).all()
    return {(row.guild_id, row.install_id, row.value) for row in rows}


@pytest.fixture
def drawn(monkeypatch):
    """Random letters and digits, drawn the same every time: ``zqzq…``."""
    monkeypatch.setattr(
        plugin_installs, "_random", lambda alphabet, length: ("zq" * 8)[:length]
    )


class TestSettings:
    async def test_installing_assigns_a_value_from_the_communitys_name(
        self, client: AsyncClient, acting_user, session: AsyncSession, drawn
    ):
        """Its letters and digits, without accents, in lowercase, from its
        first letter, cut to 16; random letters for a name that gives fewer
        than two. The value is claimed for the install, and one another
        community holds gets a random suffix, never the next number."""
        await create_marketplace_listing(
            session,
            uid=SETTINGS_UID,
            public_id="tests.gh",
            kind="plugin",
            definition=SETTINGS_DEFINITION,
        )
        claims = set()
        for name, assigned in (
            ("Acme Studio", "acmestudio"),
            ("3M Café Society International", "mcafesocietyinte"),
            ("42", "zqzq"),
        ):
            seat = await _seat(acting_user, session, name)
            response = await client.post(
                seat.g("/plugins"),
                headers=seat.headers,
                json={"listing_uid": SETTINGS_UID},
            )
            assert response.status_code == 201, response.text
            plugin_id = response.json()["id"]

            body = (
                await client.get(seat.g(f"/plugins/{plugin_id}"), headers=seat.headers)
            ).json()
            assert body["settings"] == [
                {
                    "key": "task_prefix",
                    "label": {"en": "Task prefix"},
                    "description": {},
                    "suffix": {},
                    "unique": True,
                    "value": assigned,
                    "aliases": [],
                },
                {
                    "key": "team",
                    "label": {"en": "Team"},
                    "description": {},
                    "suffix": {},
                    "unique": False,
                    "value": None,
                    "aliases": [],
                },
            ], name
            claims.add((seat.guild.id, plugin_id, assigned))
            assert await _claims(session) == claims

        first = await _seat(acting_user, session, "Acme")
        second = await _seat(acting_user, session, "ACME!")
        held = await create_guild_plugin(
            session, first.guild, first.user, definition=SETTINGS_DEFINITION
        )
        suffixed = await create_guild_plugin(
            session, second.guild, second.user, definition=SETTINGS_DEFINITION
        )
        assert suffixed.settings == {"task_prefix": "acmezq"}
        assert await _claims(session) == claims | {
            (first.guild.id, held.id, "acme"),
            (second.guild.id, suffixed.id, "acmezq"),
        }

    async def test_the_seat_changes_a_setting_and_removal_gives_its_values_back(
        self, client: AsyncClient, acting_user, session: AsyncSession
    ):
        """A rename keeps the value it replaces as an earlier one, which stays
        the community's, and renaming back makes it current again; a unique
        value is kept in lowercase. A setting that is not unique holds a line
        and clears. One another community holds, now or as an earlier value,
        whatever its case, is refused with one code that says nothing more; a
        unique value not of its form, or none, with another, and the install
        keeps its own. Removing the plug-in gives every value it held back."""
        other = await _seat(acting_user, session, "Acme")
        held = await create_guild_plugin(
            session, other.guild, other.user, definition=SETTINGS_DEFINITION
        )
        url = other.g(f"/plugins/{held.id}/settings/task_prefix")

        renamed = await client.put(url, headers=other.headers, json={"value": "AcmeCo"})
        assert renamed.status_code == 200, renamed.text
        assert _setting(renamed.json(), "task_prefix") == ("acmeco", ["acme"])
        back = await client.put(url, headers=other.headers, json={"value": "acme"})
        assert back.status_code == 200, back.text
        assert _setting(back.json(), "task_prefix") == ("acme", ["acmeco"])
        assert await _claims(session) == {
            (other.guild.id, held.id, "acme"),
            (other.guild.id, held.id, "acmeco"),
        }

        team = other.g(f"/plugins/{held.id}/settings/team")
        typed = await client.put(team, headers=other.headers, json={"value": " Web "})
        assert _setting(typed.json(), "team") == ("Web", [])
        cleared = await client.put(team, headers=other.headers, json={"value": None})
        assert _setting(cleared.json(), "team") == (None, [])

        seat = await _seat(acting_user, session, "Beta")
        plugin = await create_guild_plugin(
            session, seat.guild, seat.user, definition=SETTINGS_DEFINITION
        )
        for key, value, status, code in (
            ("task_prefix", "acme", 409, GuildPluginMessages.SETTING_UNAVAILABLE),
            ("task_prefix", "ACMECO", 409, GuildPluginMessages.SETTING_UNAVAILABLE),
            ("task_prefix", "acme-1", 400, GuildPluginMessages.SETTING_INVALID),
            ("task_prefix", None, 400, GuildPluginMessages.SETTING_INVALID),
            ("nope", "x", 404, GuildPluginMessages.SETTING_NOT_FOUND),
        ):
            response = await client.put(
                seat.g(f"/plugins/{plugin.id}/settings/{key}"),
                headers=seat.headers,
                json={"value": value},
            )
            assert response.status_code == status, (key, value)
            assert response.json()["code"] == code, (key, value)
        body = (
            await client.get(seat.g(f"/plugins/{plugin.id}"), headers=seat.headers)
        ).json()
        assert _setting(body, "task_prefix") == ("beta", [])

        removed = await client.delete(
            other.g(f"/plugins/{held.id}"), headers=other.headers
        )
        assert removed.status_code == 204, removed.text
        assert await _claims(session) == {(seat.guild.id, plugin.id, "beta")}
        again = await _seat(acting_user, session, "Acme")
        reinstalled = await create_guild_plugin(
            session, again.guild, again.user, definition=SETTINGS_DEFINITION
        )
        assert reinstalled.settings == {"task_prefix": "acme"}

    async def test_an_update_assigns_and_claims_what_a_unique_setting_holds(
        self, client: AsyncClient, acting_user, session: AsyncSession
    ):
        """An update that declares an assigned setting assigns it. One that
        makes a setting unique claims what each install holds: the first
        community to update keeps its value and claims it, one whose value
        another community claimed first is given a value of its own. A value
        claimed when the setting was unique before is the install's own when
        an update makes it unique again."""
        plain = {
            **MEMBER_ONLY_DEFINITION,
            "settings": [
                {"key": "task_prefix", "type": "string", "label": {"en": "P"}}
            ],
        }
        await create_marketplace_listing(
            session,
            uid=SETTINGS_UID,
            public_id="tests.gh",
            kind="plugin",
            version="1.0.0",
            definition=MEMBER_ONLY_DEFINITION,
        )
        xeno = await _seat(acting_user, session, "Xeno")
        installed = await client.post(
            xeno.g("/plugins"),
            headers=xeno.headers,
            json={"listing_uid": SETTINGS_UID},
        )
        installs = [(xeno, installed.json()["id"])]

        await create_marketplace_listing(
            session,
            uid=SETTINGS_UID,
            public_id="tests.gh",
            kind="plugin",
            version="1.1.0",
            definition=plain,
        )
        for name in ("Acme", "Beta"):
            seat = await _seat(acting_user, session, name)
            installed = await client.post(
                seat.g("/plugins"),
                headers=seat.headers,
                json={"listing_uid": SETTINGS_UID},
            )
            plugin_id = installed.json()["id"]
            typed = await client.put(
                seat.g(f"/plugins/{plugin_id}/settings/task_prefix"),
                headers=seat.headers,
                json={"value": "acme"},
            )
            assert typed.status_code == 200, typed.text
            installs.append((seat, plugin_id))
        assert await _claims(session) == set()

        await create_marketplace_listing(
            session,
            uid=SETTINGS_UID,
            public_id="tests.gh",
            kind="plugin",
            version="1.2.0",
            definition=SETTINGS_DEFINITION,
        )
        upgraded = [
            await client.post(
                seat.g(f"/plugins/{plugin_id}/upgrade"), headers=seat.headers
            )
            for seat, plugin_id in installs
        ]
        assert [_setting(one.json(), "task_prefix") for one in upgraded] == [
            ("xeno", []),
            ("acme", []),
            ("beta", []),
        ]
        claimed = {
            (seat.guild.id, plugin_id, value)
            for (seat, plugin_id), value in zip(
                installs, ("xeno", "acme", "beta"), strict=True
            )
        }
        assert await _claims(session) == claimed

        (first, first_id) = installs[1]
        for version, definition in (("1.3.0", plain), ("1.4.0", SETTINGS_DEFINITION)):
            await create_marketplace_listing(
                session,
                uid=SETTINGS_UID,
                public_id="tests.gh",
                kind="plugin",
                version=version,
                definition=definition,
            )
            again = await client.post(
                first.g(f"/plugins/{first_id}/upgrade"), headers=first.headers
            )
            assert again.status_code == 200, again.text
        assert _setting(again.json(), "task_prefix") == ("acme", [])
        assert await _claims(session) == claimed


# ---------------------------------------------------------------------------
# A member's own connection, and what each viewer sees of it
# ---------------------------------------------------------------------------


async def test_a_member_connects_their_own_account_and_sees_only_their_own(
    client: AsyncClient, acting_user, session: AsyncSession, recorded_revocations
):
    """The vendor is going to authorize *them*: what the credential reaches is
    what they already reach, so this is not an admin's decision. Initiative
    runs the flow, so the address is the vendor's authorization endpoint with
    this deployment's client and callback, and nothing is stored until the
    vendor sends the member back.

    One member's vendor account is not another member's business. The gate is
    the table's own-row policy, so there is no endpoint branch that could be
    forgotten."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _install(session, a)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    second = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    stranger = await acting_user(guild_role=CommunityRole.admin)

    response = await client.post(
        member.g(f"/plugins/{plugin.id}/connections/github/connect"),
        headers=member.headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "pending"
    assert "connection_ref" not in body
    connect = urlparse(body["connect_url"])
    assert f"{connect.scheme}://{connect.netloc}{connect.path}" == (
        "https://github.test/login/oauth/authorize"
    )
    query = parse_qs(connect.query)
    # Pinned exactly, so anything added to this URL is added deliberately.
    assert set(query) == {
        "response_type",
        "client_id",
        "redirect_uri",
        "state",
        "code_challenge",
        "code_challenge_method",
    }
    assert query["client_id"] == ["client-123"]
    assert query["redirect_uri"] == [callback_url()]
    assert query["response_type"] == ["code"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["state"][0]
    # The client's secret is the deployment's, and never in an address.
    for smell in ("client-secret-456", "Bearer", "iat_"):
        assert smell not in body["connect_url"]
    assert await _rows(session, a.guild.id) == []

    # A typed connection declares no ``flow``, so there is no vendor to send
    # anybody to; the scope is not what decides this.
    for connection_id, status, code in (
        ("admin", 409, GuildPluginMessages.CONNECTION_NOT_INTERACTIVE),
        ("nope", 404, GuildPluginMessages.CONNECTION_NOT_FOUND),
    ):
        response = await client.post(
            a.g(f"/plugins/{plugin.id}/connections/{connection_id}/connect"),
            headers=a.headers,
        )
        assert response.status_code == status, connection_id
        assert response.json()["code"] == code

    await _connected(session, member, plugin)
    body = (
        await client.get(member.g(f"/plugins/{plugin.id}"), headers=member.headers)
    ).json()
    github = next(c for c in body["connections"] if c["id"] == "github")
    assert github["status"] == "connected"
    assert github["values"] == {"login": "someone"}
    assert "gho_member" not in str(body)

    body = (
        await client.get(second.g(f"/plugins/{plugin.id}"), headers=second.headers)
    ).json()
    github = next(c for c in body["connections"] if c["id"] == "github")
    assert github["status"] is None
    assert github["satisfied"] is False
    assert github["blocked"] is False

    response = await client.get(
        member.g(f"/plugins/{plugin.id}/members"), headers=member.headers
    )
    assert response.status_code == 403
    assert response.json()["code"] == GuildMessages.COMMUNITY_SUPERADMIN_REQUIRED
    response = await client.get(
        stranger.g(f"/plugins/{plugin.id}"), headers=stranger.headers
    )
    assert response.status_code == 404

    response = await client.delete(
        member.g(f"/plugins/{plugin.id}/connections/github"), headers=member.headers
    )
    assert response.status_code == 204
    assert await _rows(session, a.guild.id) == []
    assert [i.reason for i in recorded_revocations] == ["disconnected"]

    await client.patch(
        a.g(f"/plugins/{plugin.id}"), headers=a.headers, json={"enabled": False}
    )
    response = await client.post(
        a.g(f"/plugins/{plugin.id}/connections/github/connect"), headers=a.headers
    )
    assert response.status_code == 409
    assert response.json()["code"] == GuildPluginMessages.DISABLED


async def test_the_guilds_own_vendor_flow_is_the_seats_and_needs_the_vendor_values(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """One credential for everybody, obtained rather than typed: the seat signs
    in at the vendor first, installation-style or not. The install it produces
    is the guild's boundary, which is the seat's to decide, exactly as typing
    the same connection would be. A flow names the operator's client values;
    without them there is no address to send anybody to."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _install(session, a, definition=WORKSPACE_DEFINITION)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)

    response = await client.post(
        member.g(f"/plugins/{plugin.id}/connections/workspace/connect"),
        headers=member.headers,
    )
    assert response.status_code == 403
    assert response.json()["code"] == GuildMessages.COMMUNITY_SUPERADMIN_REQUIRED

    response = await client.post(
        a.g(f"/plugins/{plugin.id}/connections/workspace/connect"),
        headers=a.headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "pending"
    connect = urlparse(body["connect_url"])
    assert f"{connect.scheme}://{connect.netloc}{connect.path}" == (
        "https://github.test/login/oauth/authorize"
    )
    assert parse_qs(connect.query)["state"][0]
    # Nothing is stored while the flow is in progress.
    await route_session_to_guild(session, a.guild.id)
    await session.refresh(plugin)
    assert plugin.connection_refs == {}
    assert await _rows(session, a.guild.id) == []

    await create_plugin_service_registration(
        session,
        public_id="tests.bare",
        base_url="https://bare.example.test",
    )
    bare = await create_guild_plugin(
        session,
        a.guild,
        a.user,
        definition={**MEMBER_ONLY_DEFINITION, "service": {"public_id": "tests.bare"}},
        listing_uid=marketplace_uid("bare"),
    )
    response = await client.post(
        a.g(f"/plugins/{bare.id}/connections/github/connect"), headers=a.headers
    )
    assert response.status_code == 409
    assert (
        response.json()["code"] == GuildPluginMessages.CONNECTION_VENDOR_NOT_CONFIGURED
    )


# ---------------------------------------------------------------------------
# The seat's governance
# ---------------------------------------------------------------------------


async def test_the_seat_sees_every_members_connection_and_only_its_member_its_values(
    client: AsyncClient, acting_user, session: AsyncSession, reading_as
):
    """Admins have full authority over their guild, and knowing who reaches an
    outside system through it is part of that. Revoking beats reading: no admin
    workflow needs the bytes, and the handle is between the platform and the
    plug-in, so the view carries neither. The member reads what their connection
    holds; the seat sees that they connected; a plain admin and another member
    see nothing, and a member governs nobody's."""
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _install(session, seat)
    first = await acting_user(guild_role=CommunityRole.member, guild=seat.guild)
    second = await acting_user(guild_role=CommunityRole.member, guild=seat.guild)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=seat.guild)
    refs = [(await _connected(session, first, plugin)).connection_ref]

    for reader, values, rows in (
        (first, 1, 1),
        (seat, 0, 1),
        (admin, 0, 0),
        (second, 0, 0),
    ):
        asking = await reading_as(reader.user.id, seat.guild.id)
        held = (await asking.exec(select(PluginConnectionSecret))).all()
        seen = (await asking.exec(select(GuildPluginUserConnection))).all()
        assert (len(held), len(seen)) == (values, rows), reader

    refs.append((await _connected(session, second, plugin)).connection_ref)
    response = await client.get(
        seat.g(f"/plugins/{plugin.id}/members"), headers=seat.headers
    )
    assert response.status_code == 200, response.text
    for ref in refs:
        assert ref not in response.text
    assert "config_secrets" not in response.text
    assert "gho_member" not in response.text
    body = response.json()
    assert sorted(item["user_id"] for item in body["items"]) == sorted(
        [first.user.id, second.user.id]
    )
    github = next(s for s in body["summary"] if s["connection_id"] == "github")
    assert github["connected_count"] == 2
    assert github["blocked_count"] == 0
    # Four members in the guild: the seat, the admin and the two who connected.
    assert github["member_count"] == 4

    # A page holds some of the members; the counts still cover everyone.
    paged = (
        await client.get(
            seat.g(f"/plugins/{plugin.id}/members"),
            params={"page_size": 1, "page": 2},
            headers=seat.headers,
        )
    ).json()
    assert paged["total_count"] == 2
    assert [item["user_id"] for item in paged["items"]] == [
        max(first.user.id, second.user.id)
    ]
    github = next(s for s in paged["summary"] if s["connection_id"] == "github")
    assert github["connected_count"] == 2

    base = f"/plugins/{plugin.id}/members/{first.user.id}/connections/github"
    assert (
        await client.delete(second.g(base), headers=second.headers)
    ).status_code == 403
    assert (
        await client.post(second.g(f"{base}/block"), headers=second.headers)
    ).status_code == 403
    assert (
        await client.post(
            second.g(f"/plugins/{plugin.id}/revoke-all"), headers=second.headers
        )
    ).status_code == 403


async def test_the_seat_revokes_blocks_and_lifts_a_block(
    client: AsyncClient, acting_user, session: AsyncSession, recorded_revocations
):
    """A revoke is not a block: they may connect again. Blocking revokes and
    refuses the next attempt, and a member can be blocked before ever
    connecting. Revoking everyone's is for a suspected compromise: reacting
    fast should not cost the guild its configuration."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _install(session, a)
    revoked, blocked, later = [
        await acting_user(guild_role=CommunityRole.member, guild=a.guild)
        for _ in range(3)
    ]
    members = f"/plugins/{plugin.id}/members"
    connect = f"/plugins/{plugin.id}/connections/github/connect"

    await _connected(session, revoked, plugin)
    response = await client.delete(
        a.g(f"{members}/{revoked.user.id}/connections/github"), headers=a.headers
    )
    assert response.status_code == 204
    assert await _rows(session, a.guild.id) == []
    assert [i.reason for i in recorded_revocations] == ["admin_revoked"]
    again = await client.post(revoked.g(connect), headers=revoked.headers)
    assert again.status_code == 200

    await client.put(
        a.g(f"/plugins/{plugin.id}/config"),
        headers=a.headers,
        json={"values": {"admin": VALID_ADMIN_VALUES}},
    )
    for member in (revoked, blocked):
        await _connected(session, member, plugin)
    recorded_revocations.clear()
    response = await client.post(
        a.g(f"/plugins/{plugin.id}/revoke-all"), headers=a.headers
    )
    assert response.status_code == 204
    assert await _rows(session, a.guild.id) == []
    assert len(recorded_revocations) == 2
    # The install and its guild credential are still standing.
    body = (await client.get(a.g(f"/plugins/{plugin.id}"), headers=a.headers)).json()
    assert body["needs_config"] is False

    await _connected(session, blocked, plugin)
    recorded_revocations.clear()
    response = await client.post(
        a.g(f"{members}/{blocked.user.id}/connections/github/block"),
        headers=a.headers,
    )
    assert response.status_code == 204
    assert [i.reason for i in recorded_revocations] == ["blocked"]
    (row,) = await _rows(session, a.guild.id)
    assert row.blocked_at is not None
    assert row.blocked_by_id == a.user.id
    assert row.secret_fields == {}
    assert await load_connection_secrets(session, row) == {}
    assert row.status == "blocked"
    retry = await client.post(blocked.g(connect), headers=blocked.headers)
    assert retry.status_code == 403
    assert retry.json()["code"] == GuildPluginMessages.CONNECTION_BLOCKED

    block = a.g(f"{members}/{later.user.id}/connections/github/block")
    response = await client.post(block, headers=a.headers)
    assert response.status_code == 204
    refused = await client.post(later.g(connect), headers=later.headers)
    assert refused.status_code == 403
    lifted = await client.delete(block, headers=a.headers)
    assert lifted.status_code == 204
    retry = await client.post(later.g(connect), headers=later.headers)
    assert retry.status_code == 200


# ---------------------------------------------------------------------------
# Upgrade
# ---------------------------------------------------------------------------


UPGRADE_UID = marketplace_uid("upgradeable")


def _tool_definition() -> dict:
    return {"plugin_kind": "tool_instance", "tool": "calendar", "default_name": "Cal"}


async def test_the_seat_upgrades_an_install_to_the_current_version(
    client: AsyncClient,
    acting_user,
    session: AsyncSession,
    wired_plugin_services,
    capfd,
):
    """Re-pinned, once, and recorded. Whether this deployment runs a service
    decides whether a guild may *take* the plug-in; the install this guild
    already has stays theirs and keeps following the versions its publisher
    ships, so putting the service back in service finds it current rather than
    a version behind."""
    service_uid = marketplace_uid("offbutinstalled")
    for uid, public_id, definition in (
        (UPGRADE_UID, "tests.upgradeable", _tool_definition()),
        (service_uid, "tests.offbutinstalled", SERVICE_DEFINITION),
    ):
        await create_marketplace_listing(
            session,
            uid=uid,
            public_id=public_id,
            kind="plugin",
            version="1.0.0",
            definition=definition,
        )
    a = await acting_user(guild_role=CommunityRole.superadmin)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    installed = await client.post(
        a.g("/plugins"), headers=a.headers, json={"listing_uid": UPGRADE_UID}
    )
    plugin_id = installed.json()["id"]
    assert installed.json()["listing_version"] == "1.0.0"
    service_id = (
        await client.post(
            a.g("/plugins"), headers=a.headers, json={"listing_uid": service_uid}
        )
    ).json()["id"]

    shop, _ = wired_plugin_services
    shop.jwks = None
    session.add(shop)
    await session.commit()
    invalidate_registrations()

    for uid, public_id, definition in (
        (
            UPGRADE_UID,
            "tests.upgradeable",
            {**_tool_definition(), "default_name": "Cal v2"},
        ),
        (service_uid, "tests.offbutinstalled", SERVICE_DEFINITION),
    ):
        await create_marketplace_listing(
            session,
            uid=uid,
            public_id=public_id,
            kind="plugin",
            version="1.1.0",
            definition=definition,
        )

    # What the settings page draws its Update button from.
    offered = await client.get(a.g(f"/plugins/{plugin_id}"), headers=a.headers)
    assert offered.json()["update_version"] == "1.1.0"
    refused = await client.post(
        member.g(f"/plugins/{plugin_id}/upgrade"), headers=member.headers
    )
    assert refused.status_code == 403

    capfd.readouterr()
    response = await client.post(
        a.g(f"/plugins/{plugin_id}/upgrade"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["listing_version"] == "1.1.0"
    # And the button goes away rather than offering the version just taken.
    assert response.json()["update_version"] is None
    (row,) = emitted(capfd, AuditEventType.PLUGIN_UPDATED)
    assert row["actor_user_id"] == a.user.id
    assert row["target"] == {"type": "plugin", "id": plugin_id}
    assert row["detail"] == {"area": "version", "from": "1.0.0", "to": "1.1.0"}

    again = await client.post(a.g(f"/plugins/{plugin_id}/upgrade"), headers=a.headers)
    assert again.status_code == 409
    assert again.json()["code"] == MarketplaceMessages.ALREADY_LATEST_VERSION

    detail = await client.get(a.g(f"/plugins/{service_id}"), headers=a.headers)
    assert detail.json()["update_version"] == "1.1.0"
    assert detail.json()["available"] is False
    response = await client.post(
        a.g(f"/plugins/{service_id}/upgrade"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["listing_version"] == "1.1.0"


# ---------------------------------------------------------------------------
# Teardown: access ends when the relationship does
# ---------------------------------------------------------------------------


async def test_uninstalling_deletes_every_members_connection(
    client: AsyncClient, acting_user, session: AsyncSession, recorded_revocations
):
    """An uninstalled plug-in still receiving a guild's data is the thing this
    prevents — so the values go, and the plug-in is told."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    plugin, _member = await _connected_member(client, acting_user, session, a)
    await client.put(
        a.g(f"/plugins/{plugin.id}/config"),
        headers=a.headers,
        json={"values": {"admin": VALID_ADMIN_VALUES}},
    )
    # A block on a plug-in that is no longer installed constrains nothing, so
    # its tombstone goes too.
    blocked = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    await client.post(
        a.g(f"/plugins/{plugin.id}/members/{blocked.user.id}/connections/github/block"),
        headers=a.headers,
    )
    recorded_revocations.clear()

    response = await client.delete(a.g(f"/plugins/{plugin.id}"), headers=a.headers)
    assert response.status_code == 204
    assert await _rows(session, a.guild.id) == []
    reasons = {i.reason for i in recorded_revocations}
    assert reasons == {"uninstalled"}
    # Both halves: the member's handle, and the guild-scoped credential.
    assert any(i.connection_ref for i in recorded_revocations)
    assert any(i.connection_ref is None for i in recorded_revocations)


async def test_leaving_or_being_removed_ends_a_members_connections_but_not_a_block(
    client: AsyncClient, acting_user, session: AsyncSession, recorded_revocations
):
    """Their access in another guild is a relationship that has not ended. A
    plain admin never reads the member's values; the platform hands the vendor
    the token all the same. Somebody removed and later re-invited must not come
    back with the block quietly lifted."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    b = await acting_user(guild_role=CommunityRole.admin)
    plugin, leaver = await _connected_member(client, acting_user, session, a)
    removed, blocked = [
        await acting_user(guild_role=CommunityRole.member, guild=a.guild)
        for _ in range(2)
    ]
    for member in (removed, blocked):
        await _connected(session, member, plugin)
    plugin_b = await _install(session, b)
    await _connected(session, b, plugin_b)
    await client.post(
        a.g(f"/plugins/{plugin.id}/members/{blocked.user.id}/connections/github/block"),
        headers=a.headers,
    )
    recorded_revocations.clear()

    response = await client.delete(
        f"/api/v1/communities/{a.guild.id}/leave", headers=leaver.headers
    )
    assert response.status_code == 204, response.text
    await sweep_timers.process_due_timers()
    assert {row.user_id for row in await _rows(session, a.guild.id)} == {
        removed.user.id,
        blocked.user.id,
    }
    assert [i.reason for i in recorded_revocations] == ["departed"]
    assert len(await _rows(session, b.guild.id)) == 1

    recorded_revocations.clear()
    response = await client.delete(
        admin.g(f"/users/{removed.user.id}"), headers=admin.headers
    )
    assert response.status_code == 204, response.text
    await sweep_timers.process_due_timers()
    assert {row.user_id for row in await _rows(session, a.guild.id)} == {
        blocked.user.id
    }
    assert [i.reason for i in recorded_revocations] == ["departed"]
    assert set(recorded_revocations[0].sealed_tokens) == {"access_token"}

    await client.delete(
        f"/api/v1/communities/{a.guild.id}/leave", headers=blocked.headers
    )
    await sweep_timers.process_due_timers()
    (row,) = await _rows(session, a.guild.id)
    assert row.user_id == blocked.user.id
    assert row.blocked_at is not None


async def test_closing_an_account_or_deleting_the_guild_revokes_what_it_ends(
    client: AsyncClient, acting_user, session: AsyncSession, recorded_revocations
):
    """Closing an account is one sweep across all their memberships, not a
    per-guild chore. Deleting a guild revokes before the schema goes: the DROP
    would take the rows silently, leaving vendor grants outliving the guild that
    authorized them."""
    # Deleting a community belongs to the seat.
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    admin_b = await acting_user(guild_role=CommunityRole.admin)
    plugin, member = await _connected_member(client, acting_user, session, seat)
    staying = await acting_user(guild_role=CommunityRole.member, guild=seat.guild)
    await _connected(session, staying, plugin)

    # The same person, in a second guild, connected there too.
    plugin_b = await _install(session, admin_b)
    await create_guild_membership(session, user=member.user, guild=admin_b.guild)
    await _connected(
        session, SimpleNamespace(guild=admin_b.guild, user=member.user), plugin_b
    )

    response = await client.post(
        "/api/v1/me/delete-account",
        headers=await signed_in_headers(session, member.user, proved_with=["pwd"]),
        json={"action": "soft_delete", "confirmation_text": "DELETE MY ACCOUNT"},
    )
    assert response.status_code == 200, response.text
    assert {row.user_id for row in await _rows(session, seat.guild.id)} == {
        staying.user.id
    }
    assert await _rows(session, admin_b.guild.id) == []
    assert [i.reason for i in recorded_revocations] == [
        "account_closed",
        "account_closed",
    ]

    recorded_revocations.clear()
    response = await client.request(
        "DELETE",
        f"/api/v1/communities/{seat.guild.id}",
        headers=await signed_in_headers(session, seat.user, proved_with=["pwd"]),
        json={"confirmation_text": f"DELETE COMMUNITY {seat.guild.name.upper()}"},
    )
    assert response.status_code == 204, response.text
    assert [i.reason for i in recorded_revocations] == ["guild_deleted"]


# ---------------------------------------------------------------------------
# A connection's setup, which its plug-in walks the seat through
# ---------------------------------------------------------------------------

#: The same plug-in, whose community connection has a setup once it is made.
SETUP_DEFINITION = {
    **SERVICE_DEFINITION,
    "connections": [
        {**ADMIN_CONNECTION, "setup": {"label": {"en": "Sync the store"}}},
        GITHUB_CONNECTION,
    ],
}

#: What the plug-in asks while the store has not synced.
WIZARD = {
    "steps": [
        {"title": {"en": "What syncing does"}, "text": {"en": "It syncs."}},
        {
            "title": {"en": "Locations"},
            "questions": [
                {
                    "key": "main",
                    "label": {"en": "Main Street"},
                    "options": [
                        {"value": "new", "label": {"en": "A new location"}},
                        {"value": "none", "label": {"en": "Nothing"}},
                    ],
                    "value": "new",
                }
            ],
        },
    ],
    "submit": {"en": "Sync now"},
}


@pytest.fixture
def setup_hook(monkeypatch):
    """The plug-in's ``setup`` hook: what it was sent, and what it answers
    asked (``ask``) and answered (``act``)."""
    hook = SimpleNamespace(calls=[], ask=WIZARD, act={})

    async def call_hook(name, *, body, **_kwargs):
        hook.calls.append((name, dict(body)))
        return HookAnswer(200, hook.act if "answers" in body else hook.ask)

    monkeypatch.setattr(flows, "call_hook", call_hook)
    return hook


async def test_the_seat_goes_through_a_connections_setup(
    client: AsyncClient, acting_user, session: AsyncSession, setup_hook
):
    """Once the community's connection is made, the plug-in's setup hook is
    sent the connection and its values, secrets opened, and says what to ask.
    The seat's answers go back only when they are what it asks, and a refusal
    comes back with what the plug-in said."""
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _install(session, seat, SETUP_DEFINITION)
    setup = seat.g(f"/plugins/{plugin.id}/connections/admin/setup")

    # Not made yet: nothing to ask, and the plug-in is not asked.
    response = await client.get(setup, headers=seat.headers)
    assert response.status_code == 409
    assert response.json()["code"] == GuildPluginMessages.SETUP_NOT_CONNECTED
    assert setup_hook.calls == []

    response = await client.put(
        seat.g(f"/plugins/{plugin.id}/config"),
        headers=seat.headers,
        json={"values": {"admin": VALID_ADMIN_VALUES}},
    )
    assert response.status_code == 200, response.text
    block = next(c for c in response.json()["connections"] if c["id"] == "admin")
    assert block["setup"] == {"label": {"en": "Sync the store"}}

    response = await client.get(setup, headers=seat.headers)
    assert response.status_code == 200, response.text
    asked = response.json()
    assert asked["submit"] == {"en": "Sync now"}
    assert [step["title"]["en"] for step in asked["steps"]] == [
        "What syncing does",
        "Locations",
    ]
    assert asked["steps"][1]["questions"][0]["value"] == "new"
    [(name, body)] = setup_hook.calls
    assert name == "setup"
    assert body == {"connection": "admin", "values": VALID_ADMIN_VALUES}

    # Only a question it asks, with one of its options, goes back.
    setup_hook.calls.clear()
    for answers in ({"main": "elsewhere"}, {"other": "new"}):
        response = await client.post(
            setup, headers=seat.headers, json={"answers": answers}
        )
        assert response.status_code == 422, answers
        assert response.json()["code"] == GuildPluginMessages.SETUP_ANSWERS_INVALID
    assert all("answers" not in body for _, body in setup_hook.calls)

    setup_hook.calls.clear()
    response = await client.post(
        setup, headers=seat.headers, json={"answers": {"main": "none"}}
    )
    assert response.status_code == 204, response.text
    assert [body.get("answers") for _, body in setup_hook.calls] == [
        None,
        {"main": "none"},
    ]

    setup_hook.act = {"refuse": True, "message": {"en": "Choose a location."}}
    response = await client.post(
        setup, headers=seat.headers, json={"answers": {"main": "new"}}
    )
    assert response.status_code == 422
    assert response.json()["code"] == GuildPluginMessages.SETUP_REFUSED
    assert json.loads(response.json()["params"]["message"]) == {
        "en": "Choose a location."
    }

    # Asking what cannot be drawn is the plug-in not answering.
    setup_hook.ask = {
        "steps": [{"title": {"en": "Odd"}, "questions": [{"key": "main"}]}],
        "submit": {"en": "Go"},
    }
    response = await client.get(setup, headers=seat.headers)
    assert response.status_code == 502
    assert response.json()["code"] == GuildPluginMessages.SETUP_NOT_ANSWERED

    # Nothing left to set up.
    setup_hook.ask = {"steps": []}
    response = await client.get(setup, headers=seat.headers)
    assert response.json() == {"steps": [], "submit": None}


async def test_only_the_seat_sees_or_answers_a_connections_setup(
    client: AsyncClient, acting_user, session: AsyncSession, setup_hook
):
    """The community's connection is the seat's to manage, and so is its
    setup: nobody below it is shown the setup or reaches the hook, and a
    member's own connection has none."""
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _install(session, seat, SETUP_DEFINITION)
    response = await client.put(
        seat.g(f"/plugins/{plugin.id}/config"),
        headers=seat.headers,
        json={"values": {"admin": VALID_ADMIN_VALUES}},
    )
    assert response.status_code == 200, response.text
    admin = await acting_user(guild_role=CommunityRole.admin, guild=seat.guild)
    member = await acting_user(guild_role=CommunityRole.member, guild=seat.guild)
    setup = f"/plugins/{plugin.id}/connections/admin/setup"

    for actor in (admin, member):
        read = await client.get(actor.g(f"/plugins/{plugin.id}"), headers=actor.headers)
        block = next(c for c in read.json()["connections"] if c["id"] == "admin")
        assert block["setup"] is None
        asked = await client.get(actor.g(setup), headers=actor.headers)
        answered = await client.post(
            actor.g(setup), headers=actor.headers, json={"answers": {"main": "new"}}
        )
        for response in (asked, answered):
            assert response.status_code == 403
            assert (
                response.json()["code"] == GuildMessages.COMMUNITY_SUPERADMIN_REQUIRED
            )
    assert setup_hook.calls == []

    response = await client.get(
        seat.g(f"/plugins/{plugin.id}/connections/github/setup"), headers=seat.headers
    )
    assert response.status_code == 404
    assert response.json()["code"] == GuildPluginMessages.SETUP_NOT_FOUND
