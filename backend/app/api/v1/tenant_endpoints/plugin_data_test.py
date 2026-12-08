"""External data reaching a widget, and everything that has to be true first.

Five things carry the weight here.

**The gates run before anything else.** A member of the guild who is not in the
dashboard's initiative gets nothing — not a filtered answer, not an empty one.
That is the hard isolation boundary, and it is enforced by loading the dashboard
through the ordinary resource path rather than by a check in the proxy.

**A dashboard is not a skeleton key.** Holding one dashboard lets you fetch the
sources *it displays*. Naming a different source of the same plug-in is refused, so
the surface a viewer can reach is the surface they can see.

**Both kill switches are real.** The guild's install and the operator's
registration each stop the call on their own: the install is re-read per
request, and an operator's write drops the registration snapshot — neither is
something a cached body can outlive.

**The cache key contains every credential the response depended on.** Two members
who connected different vendor accounts must never see each other's rows. That is
the assertion the whole cache exists to survive, so it is tested end to end
through two real sessions rather than by inspecting a key.

**A plug-in that misbehaves costs one tile.** Unreachable, slow, oversized, or
answering in a shape we will not pass on — all of it comes back as a named code
with a 4xx/502, never a server fault.

The seam these tests stub is `_read_answer`: the single point where the decision
ends and the network begins. Everything above it — gates, kill switches,
parameters, credentials, the cache, the in-flight cap, the minted token — runs
for real.
"""

import asyncio
import json
from datetime import UTC, datetime
from urllib.parse import quote

import httpx2
import jwt
import pytest
from sqlmodel import delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.v1.tenant_endpoints.dashboards_test import install_dashboards_plugin
from app.core.config import settings
from app.core.encryption import SALT_PLUGIN_CONFIG, encrypt_field
from app.core.messages import GuildMessages, GuildPluginMessages, PluginDataMessages
from app.core.tools import Tool
from app.models.platform.access_grant import AccessGrantPurpose, SettingsLevel
from app.models.platform.guild import CommunityRole, CommunityStatus, Guild
from app.models.platform.plugin_service_registration import PluginServiceRegistration
from app.models.platform.user import UserRole
from app.models.tenant.dashboard import DashboardViewMode
from app.models.tenant.guild_plugin_user_connection import GuildPluginUserConnection
from app.models.tenant.initiative import InitiativeMember, InitiativeRule
from app.models.tenant.metadata import MetadataDefinition, MetadataType, MetadataValue
from app.models.tenant.plugin_placement import PluginPlacement
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.task import Task
from app.services.marketplace import plugin_data as plugin_data_service
from app.services.marketplace.context_jwt_test import _PRIVATE_PEM
from app.services.marketplace.plugin_refs import (
    ensure_plugin_guild_ref,
    ensure_plugin_ref,
)
from app.services.marketplace.registration_lookup import invalidate_registrations
from app.services.tenant import plugin_connection_flows
from app.services.tenant.dashboard_definition import normalize_dashboard_definition
from app.services.tenant.initiatives import create_custom_role
from app.services.tenant.plugin_connection_flows import TokenSet, seal_tokens
from app.testing import (
    create_access_grant,
    create_dashboard,
    create_guild_plugin,
    create_initiative,
    create_plugin_service_registration,
    create_plugin_user_connection,
    create_project,
    create_property_definition,
    create_property_value,
    create_resource_grant,
    create_task,
    create_user,
    get_auth_headers,
    route_session_to_guild,
    switch_tools,
)
from app.testing.fake_vendor import API_HOST, FakeVendor, declarative_plugin

PLUGIN_UID = "SHPAPP00000001"
PUBLIC_ID = "acme.shop"

#: What the fixture plug-in declares. Namespaced under its own service id, which is
#: what every endpoint id has to be.
ORDERS_SUMMARY = f"plugin.{PUBLIC_ID}.orders-summary"
REVENUE = f"plugin.{PUBLIC_ID}.revenue"
MY_PRS = f"plugin.{PUBLIC_ID}.my-prs"
REFUND = f"plugin.{PUBLIC_ID}.refund"
#: The two reads that exist to fill a menu rather than a tile. Which shops
#: there are is a fact about one install, so it cannot be written into a
#: manifest — the manifest names these instead.
LIST_SHOPS = f"plugin.{PUBLIC_ID}.list-shops"
LIST_AISLES = f"plugin.{PUBLIC_ID}.list-aisles"
BASE_URL = "http://127.0.0.1:9100"

#: A widget module with the characters a plain-text sanitizer would mangle.
MODULE_SOURCE = (
    "export const render = (d) => (d.rows.length < 5 && d.rows[0] ? {} : {});"
)


def _field(key: str, field_type: str, **extra) -> dict:
    return {"key": key, "type": field_type, "label": {"en": key}, **extra}


ADMIN_CONNECTION = {
    "id": "admin",
    "scope": "static",
    "label": {"en": "Admin API"},
    "fields": [_field("admin_token", "secret", required=True)],
}

GITHUB_CONNECTION = {
    "id": "github",
    "scope": "interactive",
    "label": {"en": "GitHub"},
    "flow": {
        "type": "oauth2",
        "authorize_url": "https://github.test/login/oauth/authorize",
        "token_url": "https://github.test/login/oauth/access_token",
        "client_id": "{vendor.client_id}",
        "after_connect": True,
    },
    "fields": [_field("login", "string", managed=True)],
}


def _definition() -> dict:
    """A service plug-in offering several sources: one naming a permission
    members do not hold, one that runs on the caller's own vendor account, and
    ordinary ones."""
    return {
        "plugin_kind": "service",
        "service": {"public_id": PUBLIC_ID, "protocol": 1},
        "features": ["endpoints", "widgets"],
        "connections": [ADMIN_CONNECTION, GITHUB_CONNECTION],
        "permissions": [
            {"id": "manage", "level": "initiative", "name": {"en": "Manage"}}
        ],
        "endpoints": [
            {
                "id": ORDERS_SUMMARY,
                "direction": "read",
                "cache_ttl_seconds": 60,
                "params": [
                    _field("range", "select", options=["7d", "30d"]),
                    _field("limit", "int"),
                    # A menu the plug-in fills, and a second that cannot be filled
                    # until the first has been: an aisle belongs to a shop.
                    _field(
                        "shop",
                        "string",
                        options_from={"endpoint": LIST_SHOPS, "key": "names"},
                    ),
                    _field(
                        "aisle",
                        "string",
                        options_from={
                            "endpoint": LIST_AISLES,
                            "key": "codes",
                            "label_key": "names",
                            "needs": {"shop": "shop"},
                        },
                    ),
                    # Sourced from the admin-only read, so a member asking for
                    # its values is a case rather than a hypothetical.
                    _field(
                        "tier",
                        "string",
                        options_from={"endpoint": REVENUE, "key": "tiers"},
                    ),
                    # Several values rather than one, which is a fact about the
                    # value and the only thing that says so.
                    _field(
                        "tags",
                        "string",
                        list=True,
                        options_from={"endpoint": LIST_SHOPS, "key": "names"},
                    ),
                    # Several of a type that is not a string, so the per-entry
                    # check is about the declared type rather than about text.
                    _field("floors", "int", list=True),
                    # The days a dashboard's Date range fills, for a tile that
                    # names them as its dates.
                    _field("since", "date"),
                    _field("until", "date"),
                ],
                "returns": [
                    {"key": "days", "type": "string", "list": True},
                    {"key": "totals", "type": "int", "list": True},
                    {"key": "total", "type": "int"},
                ],
            },
            {
                "id": REVENUE,
                "direction": "read",
                "permission": "manage",
                "cache_ttl_seconds": 0,
                "returns": [{"key": "tiers", "type": "string", "list": True}],
            },
            {
                "id": LIST_SHOPS,
                "direction": "read",
                "cache_ttl_seconds": 300,
                "returns": [{"key": "names", "type": "string", "list": True}],
            },
            {
                "id": LIST_AISLES,
                "direction": "read",
                "cache_ttl_seconds": 300,
                "params": [_field("shop", "string")],
                "returns": [
                    {"key": "codes", "type": "string", "list": True},
                    {"key": "names", "type": "string", "list": True},
                ],
            },
            {
                "id": MY_PRS,
                "direction": "read",
                "cache_ttl_seconds": 60,
                "requires": {"all_of": ["github"]},
            },
            # A write, so a case can prove a tile cannot reach one. Its
            # parameter's menu is filled from a read, as an action's form is.
            {
                "id": REFUND,
                "direction": "write",
                "actors": ["member"],
                "params": [
                    _field(
                        "shop",
                        "string",
                        options_from={"endpoint": LIST_SHOPS, "key": "names"},
                    )
                ],
            },
        ],
        "widgets": [
            {
                "id": "summary",
                "meta": {"name": {"en": "Summary"}},
                # Carries ``<`` and ``&`` deliberately: a widget module is
                # JavaScript, and a plain-text sanitizer on the way out would
                # rewrite these into something that no longer parses.
                "module_source": MODULE_SOURCE,
                "endpoints": [ORDERS_SUMMARY],
                # What the endpoint would answer with, in its own declared
                # returns — the catalog reads it the way the proxy reads a live
                # answer.
                "sample_data": {
                    ORDERS_SUMMARY: {"days": ["mon"], "totals": [4], "total": 4}
                },
            }
        ],
    }


def _dashboard_definition(*endpoint_ids: str) -> dict:
    return normalize_dashboard_definition(
        {
            "widgets": [
                {
                    "id": f"w{index + 1}",
                    "type": f"plugin:{PLUGIN_UID}:summary",
                    "binding": {
                        "source": "plugin",
                        "plugin_uid": PLUGIN_UID,
                        "endpoint_id": endpoint_id,
                    },
                }
                for index, endpoint_id in enumerate(endpoint_ids)
            ]
        }
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _signing_key(monkeypatch):
    """The plug-in platform needs its own keypair; these tests are about the proxy
    rather than the fail-closed path, so give it a real one."""
    monkeypatch.setattr(
        settings, "PLUGIN_PLATFORM_SIGNING_PRIVATE_KEY_PEM", _PRIVATE_PEM
    )
    monkeypatch.setattr(settings, "PLUGIN_PLATFORM_SIGNING_KEY_ID", "plugin-platform-1")


@pytest.fixture(autouse=True)
def _clean_cache():
    """Per test, both directions: an entry left behind would let one test's
    answer satisfy another's request."""
    plugin_data_service.clear_plugin_data_cache()
    plugin_data_service._inflight.clear()
    yield
    plugin_data_service.clear_plugin_data_cache()
    plugin_data_service._inflight.clear()


@pytest.fixture
def upstream(monkeypatch):
    """Stand in for the plug-in service, recording every call it receives.

    Returns a recorder whose ``calls`` holds the outgoing `httpx2.Request`s — so a
    test can assert on the minted token and the URL — and whose ``rows`` and
    ``values`` are what the plug-in answers with next.
    """

    class Recorder:
        def __init__(self) -> None:
            self.calls: list[httpx2.Request] = []
            self.rows: list = [{"id": 1}]
            self.values: dict = {}
            self.error: Exception | None = None
            #: Holds each call until this many are waiting together.
            self.together: asyncio.Barrier | None = None

        @property
        def count(self) -> int:
            return len(self.calls)

    recorder = Recorder()

    async def _fake_read_answer(request, *, endpoint, transport=None):
        recorder.calls.append(request)
        if recorder.together is not None:
            await asyncio.wait_for(recorder.together.wait(), timeout=2)
        if recorder.error is not None:
            raise recorder.error
        return list(recorder.rows), dict(recorder.values)

    monkeypatch.setattr(plugin_data_service, "_read_answer", _fake_read_answer)
    return recorder


async def _register(
    session: AsyncSession, *, enabled: bool = True
) -> PluginServiceRegistration:
    return await create_plugin_service_registration(
        session,
        public_id=PUBLIC_ID,
        listing_uid=PLUGIN_UID,
        base_url=BASE_URL,
        allowed_origins=[BASE_URL],
        enabled=enabled,
    )


async def _install(session: AsyncSession, actor, **overrides):
    return await create_guild_plugin(
        session,
        actor.guild,
        actor.user,
        definition=_definition(),
        listing_uid=PLUGIN_UID,
        name="Shop",
        **overrides,
    )


async def _workspace(session: AsyncSession, acting_user, *sources: str):
    """A guild admin with a dashboards-enabled initiative, an installed plug-in, a
    live registration, and a dashboard binding the given sources."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await switch_tools(session, a.initiative, {Tool.dashboard: True})

    await _register(session)
    plugin = await _install(session, a)
    dashboard = await create_dashboard(
        session,
        a.initiative,
        a.user,
        definition=_dashboard_definition(*(sources or (ORDERS_SUMMARY,))),
    )
    return a, plugin, dashboard


async def _editor(session: AsyncSession, acting_user, a, dashboard):
    """A member of the dashboard's initiative who may edit it."""
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await create_resource_grant(
        session, dashboard, level=ResourceAccessLevel.write, user=member.user
    )
    return member


def _url(actor, plugin, endpoint_id: str, dashboard, **params) -> str:
    query = f"subject=dashboard:{dashboard.id}"
    for key, value in params.items():
        query = f"{query}&{key}={value}"
    return actor.g(f"/plugins/{plugin.id}/endpoints/{endpoint_id}?{query}")


def _options_url(actor, plugin, endpoint_id: str, param: str, **query) -> str:
    parts = [f"param={param}"]
    for key, value in query.items():
        parts.append(f"{key}={value}")
    return actor.g(
        f"/plugins/{plugin.id}/endpoints/{endpoint_id}/options?{'&'.join(parts)}"
    )


async def _connect(session: AsyncSession, *, plugin, user, ref: str) -> None:
    """Give one member a completed per-member connection."""
    await create_plugin_user_connection(
        session,
        plugin,
        user,
        connection_ref=ref,
        secrets={"access_token": encrypt_field("tok", SALT_PLUGIN_CONFIG)},
    )


def _claims(request: httpx2.Request) -> dict:
    return jwt.decode(
        request.headers["Authorization"].removeprefix("Bearer "),
        options={"verify_signature": False},
        algorithms=["EdDSA"],
    )


#: Parameters the source did not declare, or values its declaration does not
#: describe: each is refused before the plug-in is called.
INVALID_PARAMS = (
    '{"nope":"1"}',  # not declared
    '{"range":"90d"}',  # outside the declared options
    '{"limit":"ten"}',  # wrong type for an int
    '{"limit":true}',  # a bool is not an int
    "not json",
    "[1,2]",  # not an object
    # An array for a single parameter.
    '{"shop":["north"]}',
    # Cardinality is the declaration's, not the caller's: a single value sent
    # bare would be a second encoding of the same thing.
    '{"tags":"red"}',
    # "None of them" is a parameter that is absent. An array with nothing in
    # it is a request nobody meant to make.
    '{"tags":[]}',
    '{"tags":["red",7]}',
    # More values than a request may carry.
    json.dumps(
        {
            "tags": [
                str(index) for index in range(plugin_data_service.MAX_PARAM_VALUES + 1)
            ]
        }
    ),
    # The strings a form's controls read, where integers were declared.
    '{"floors":["1"]}',
    '{"floors":[true]}',
)


# ---------------------------------------------------------------------------
# The gates run first
# ---------------------------------------------------------------------------


async def test_the_gates_refuse_a_source_before_the_plugin_is_called(
    client, acting_user, session, upstream
):
    """The hard isolation boundary, write access for a preview, the sources
    the dashboard displays, a permission held in the dashboard's initiative,
    the declared parameters and the plug-in's minimum age are each settled
    before the plug-in is contacted."""
    a, plugin, dashboard = await _workspace(
        session, acting_user, ORDERS_SUMMARY, REVENUE, "made_up"
    )
    # A member of the guild, but not of the dashboard's initiative: RLS hides
    # the row, so the read is a 404.
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    # Reads the dashboard and its widgets with the canvas, but may not change it.
    viewer = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    editor = await _editor(session, acting_user, a, dashboard)

    response = await client.get(
        _url(outsider, plugin, ORDERS_SUMMARY, dashboard), headers=outsider.headers
    )
    assert response.status_code == 404
    response = await client.get(
        _url(viewer, plugin, ORDERS_SUMMARY, dashboard, params='{"range":"7d"}'),
        headers=viewer.headers,
    )
    assert response.status_code == 403
    # Checked against the caller's role in the dashboard's initiative, on the
    # pinned definition, not against anything the request supplied.
    response = await client.get(
        _url(editor, plugin, REVENUE, dashboard), headers=editor.headers
    )
    assert response.status_code == 403
    assert response.json()["detail"] == PluginDataMessages.PERMISSION_REQUIRED
    # A dashboard is not a key to every source: one the plug-in offers but the
    # dashboard does not display, and one the plug-in does not declare.
    for endpoint_id in (LIST_SHOPS, "made_up"):
        response = await client.get(
            _url(a, plugin, endpoint_id, dashboard), headers=a.headers
        )
        assert response.status_code == 404, endpoint_id
        assert response.json()["detail"] == PluginDataMessages.ENDPOINT_NOT_FOUND
    for params in INVALID_PARAMS:
        response = await client.get(
            _url(a, plugin, ORDERS_SUMMARY, dashboard, params=params),
            headers=a.headers,
        )
        assert response.status_code == 400, params
        assert response.json()["detail"] == PluginDataMessages.INVALID_PARAMS
    assert upstream.count == 0

    # The admin holds the permission, and a source asking for no cache is
    # called each time it is read.
    for _ in range(2):
        response = await client.get(
            _url(a, plugin, REVENUE, dashboard), headers=a.headers
        )
        assert response.status_code == 200, response.text
    assert upstream.count == 2

    # What a tile shows is the plug-in's, so a viewer under its minimum age —
    # or with no date of birth on file — reads none of it.
    await route_session_to_guild(session, a.guild.id)
    plugin.definition = {**plugin.definition, "minimum_age": {"default": 16}}
    session.add(plugin)
    await session.commit()
    response = await client.get(
        _url(a, plugin, ORDERS_SUMMARY, dashboard), headers=a.headers
    )
    assert response.status_code == 403
    assert response.json()["detail"] == GuildPluginMessages.AGE_RESTRICTED
    assert upstream.count == 2


async def test_a_community_dashboard_asks_the_community_level_holders(
    client, acting_user, session, upstream
):
    """A dashboard of the whole community reads in no initiative, so a
    source naming a permission answers to those who hold it at the
    community level: the admin rung holds every one, a member none."""
    a = await acting_user(guild_role=CommunityRole.admin)
    await _register(session)
    await _install(session, a)
    await install_dashboards_plugin(session, a.guild, a.user)
    made = await client.post(
        a.g("/dashboards/"),
        headers=a.headers,
        json={"name": "Revenue", "definition": _dashboard_definition(REVENUE)},
    )
    assert made.status_code == 201, made.text
    data = f"/dashboards/{made.json()['id']}/data"
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)

    refused = await client.get(member.g(data), headers=member.headers)
    assert (
        refused.json()["widgets"]["w1"]["error"]
        == PluginDataMessages.PERMISSION_REQUIRED
    )
    assert upstream.count == 0
    read = await client.get(a.g(data), headers=a.headers)
    assert read.json()["widgets"]["w1"]["plugin"]["rows"] == [{"id": 1}]


async def test_a_plugin_that_cannot_be_called_yet_says_why(
    client, acting_user, session, upstream
):
    """An unregistered plug-in is named rather than guessed at, and a source
    needing the guild's own credential says so rather than calling a plug-in
    that would fail."""
    definition = _definition()
    definition["endpoints"][0]["requires"] = {"all_of": ["admin"]}
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await switch_tools(session, a.initiative, {Tool.dashboard: True})
    plugin = await create_guild_plugin(
        session, a.guild, a.user, definition=definition, listing_uid=PLUGIN_UID
    )
    dashboard = await create_dashboard(
        session,
        a.initiative,
        a.user,
        definition=_dashboard_definition(ORDERS_SUMMARY),
    )
    url = _url(a, plugin, ORDERS_SUMMARY, dashboard)

    unregistered = await client.get(url, headers=a.headers)
    await _register(session)
    unconfigured = await client.get(url, headers=a.headers)

    assert unregistered.status_code == 404
    assert unregistered.json()["detail"] == PluginDataMessages.SERVICE_NOT_REGISTERED
    assert unconfigured.status_code == 409
    assert unconfigured.json()["detail"] == PluginDataMessages.NEEDS_CONFIGURATION
    assert upstream.count == 0


# ---------------------------------------------------------------------------
# The call, the cache, and the switches that stop it
# ---------------------------------------------------------------------------


async def test_a_source_is_read_through_the_cache_until_something_it_depends_on_changes(
    client, acting_user, session, upstream
):
    a, plugin, dashboard = await _workspace(session, acting_user)
    member = await _editor(session, acting_user, a, dashboard)

    # The widget catalog serves the pinned module and its samples.
    catalog = await client.get(a.g("/plugins/widget-catalog"), headers=a.headers)
    assert catalog.status_code == 200, catalog.text
    entry = catalog.json()["items"][0]
    assert entry["plugin_uid"] == PLUGIN_UID
    assert entry["plugin_id"] == plugin.id
    assert entry["public_id"] == PUBLIC_ID
    widget = entry["widgets"][0]
    assert widget["type"] == f"plugin:{PLUGIN_UID}:summary"
    # Byte-for-byte: the module is JavaScript, and anything that rewrote a
    # ``<`` or an ``&`` on the way out would ship a module that cannot parse.
    assert widget["module_source"] == MODULE_SOURCE
    # Projected through the endpoint's returns, so what a preview draws is
    # what a bound tile draws.
    assert widget["sample_data"] == {
        ORDERS_SUMMARY: {
            "rows": [{"days": "mon", "totals": 4}],
            "values": {"total": 4},
        }
    }
    sources = {source["id"]: source for source in entry["endpoints"]}
    assert sources[REVENUE]["permission"] == "manage"
    assert sources[ORDERS_SUMMARY]["permission"] is None
    assert sources[ORDERS_SUMMARY]["cache_ttl_seconds"] == 60

    # An endpoint's ``list`` returns become rows and its single ones stay
    # whole, and the route carries both.
    upstream.rows = [{"days": "mon", "totals": 4}]
    upstream.values = {"total": 4}
    first = await client.get(
        _url(a, plugin, ORDERS_SUMMARY, dashboard, params='{"range":"30d"}'),
        headers=a.headers,
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["rows"] == [{"days": "mon", "totals": 4}]
    assert body["values"] == {"total": 4}
    assert body["cached"] is False
    assert datetime.fromisoformat(body["fetched_at"]).tzinfo is not None
    (call,) = upstream.calls
    # In the body, not the query string: one path serves every endpoint, so
    # which one is being called travels with the parameters.
    sent = json.loads(call.content)
    assert sent["endpoint"] == ORDERS_SUMMARY
    assert sent["params"]["range"] == "30d"
    # The call carries a guild-pinned token with no user.
    assert call.headers["Authorization"].startswith("Bearer ")
    claims = _claims(call)
    # Named the way this install knows the guild, and by nothing else.
    assert claims["community_ref"] == await ensure_plugin_guild_ref(
        guild_id=a.guild.id, public_id=plugin.definition["service"]["public_id"]
    )
    assert "guild_id" not in claims
    assert claims["community_status"] == "active"
    assert claims["plugin_install_id"] == plugin.id
    assert claims["scope"] == "endpoint"
    assert claims["endpoint_id"] == ORDERS_SUMMARY
    assert claims["aud"] == f"initiative-plugin:{PUBLIC_ID}"
    assert claims["exp"] - claims["iat"] == 60
    assert "sub" not in claims
    # A guild-scoped source needs no per-member credential, so the token
    # carries no user-derived claim at all.
    assert "connection_refs" not in claims

    # Two people reading one source are one call to the plug-in.
    second = await client.get(
        _url(member, plugin, ORDERS_SUMMARY, dashboard, params='{"range":"30d"}'),
        headers=member.headers,
    )
    assert second.status_code == 200
    assert second.json()["rows"] == body["rows"]
    assert second.json()["cached"] is True
    assert upstream.count == 1
    # Different parameters are a different entry; several values reach the
    # plug-in as several, each held to and rendered as its declared type.
    await client.get(
        _url(a, plugin, ORDERS_SUMMARY, dashboard, params='{"range":"7d"}'),
        headers=a.headers,
    )
    listed = await client.get(
        _url(
            a,
            plugin,
            ORDERS_SUMMARY,
            dashboard,
            params='{"tags":["red","blue"],"floors":[1,2]}',
        ),
        headers=a.headers,
    )
    assert listed.status_code == 200, listed.text
    assert json.loads(upstream.calls[-1].content)["params"] == {
        "tags": ["red", "blue"],
        "floors": ["1", "2"],
    }
    assert upstream.count == 3

    # A rotated credential retires the answers it produced.
    await route_session_to_guild(session, a.guild.id)
    plugin.config = {"admin": {"shop_domain": "rotated.example"}}
    session.add(plugin)
    await session.commit()
    rotated = await client.get(
        _url(a, plugin, ORDERS_SUMMARY, dashboard, params='{"range":"30d"}'),
        headers=a.headers,
    )
    assert rotated.json()["cached"] is False
    assert upstream.count == 4

    # An unreachable plug-in is a named code, not a server fault, and the
    # failed call is not cached.
    upstream.error = plugin_data_service.PluginDataError(
        PluginDataMessages.SERVICE_UNAVAILABLE, 502, "down"
    )
    limited = _url(a, plugin, ORDERS_SUMMARY, dashboard, params='{"limit":3}')
    failed = await client.get(limited, headers=a.headers)
    assert failed.status_code == 502
    assert failed.json()["detail"] == PluginDataMessages.SERVICE_UNAVAILABLE
    upstream.error = None
    upstream.rows = [{"id": 2}]
    recovered = await client.get(limited, headers=a.headers)
    assert recovered.status_code == 200
    assert recovered.json()["rows"] == [{"id": 2}]

    # The in-flight cap is refused rather than queued: waiting behind a
    # stalled plug-in is the same outage with a longer fuse.
    plugin_data_service._inflight[PUBLIC_ID] = (
        plugin_data_service.MAX_INFLIGHT_PER_PLUGIN
    )
    busy = await client.get(
        _url(a, plugin, ORDERS_SUMMARY, dashboard, params='{"limit":4}'),
        headers=a.headers,
    )
    plugin_data_service._inflight.clear()
    assert busy.status_code == 503
    assert busy.json()["detail"] == PluginDataMessages.BUSY
    assert upstream.count == 6

    # The operator's switch is read before the response cache, so the entry
    # cached a moment ago is not served after it flips.
    registration = (await session.exec(select(PluginServiceRegistration))).first()
    registration.suspended_at = datetime.now(UTC)
    session.add(registration)
    await session.commit()
    invalidate_registrations()
    killed = await client.get(limited, headers=a.headers)
    assert killed.status_code == 409
    assert killed.json()["detail"] == PluginDataMessages.SERVICE_DISABLED
    registration.suspended_at = None
    session.add(registration)
    await session.commit()
    invalidate_registrations()

    # A disabled install stops the call, offers no widgets and fills no menu.
    await route_session_to_guild(session, a.guild.id)
    plugin.enabled = False
    session.add(plugin)
    await session.commit()
    disabled = await client.get(
        _url(a, plugin, ORDERS_SUMMARY, dashboard), headers=a.headers
    )
    assert disabled.status_code == 409
    assert disabled.json()["detail"] == PluginDataMessages.PLUGIN_DISABLED
    catalog = await client.get(a.g("/plugins/widget-catalog"), headers=a.headers)
    assert catalog.status_code == 200
    assert catalog.json()["items"] == []
    menu = await client.get(
        _options_url(a, plugin, ORDERS_SUMMARY, "shop"), headers=a.headers
    )
    assert menu.status_code == 200
    assert menu.json()["unavailable"] == "unresolved"
    assert upstream.count == 6


async def test_a_source_on_each_members_own_connection_answers_for_them_alone(
    client, acting_user, session, upstream
):
    """The assertion the cache exists to survive: two members reading the same
    source of the same install on the same dashboard, whose vendor accounts
    differ, never share an entry."""
    a, plugin, dashboard = await _workspace(session, acting_user, MY_PRS)
    b = await _editor(session, acting_user, a, dashboard)
    blocked = await _editor(session, acting_user, a, dashboard)
    await route_session_to_guild(session, a.guild.id)
    session.add(
        GuildPluginUserConnection(
            plugin_id=plugin.id,
            connection_id="github",
            user_id=blocked.user.id,
            connection_ref="cr_blocked",
            status="blocked",
            blocked_at=datetime.now(UTC),
        )
    )
    await session.commit()

    unconnected = await client.get(
        _url(a, plugin, MY_PRS, dashboard), headers=a.headers
    )
    assert unconnected.status_code == 409
    assert unconnected.json()["detail"] == PluginDataMessages.CONNECTION_REQUIRED
    refused = await client.get(
        _url(blocked, plugin, MY_PRS, dashboard), headers=blocked.headers
    )
    assert refused.status_code == 403
    assert refused.json()["detail"] == GuildPluginMessages.CONNECTION_BLOCKED
    assert upstream.count == 0

    await _connect(session, plugin=plugin, user=a.user, ref="cr_alice")
    await _connect(session, plugin=plugin, user=b.user, ref="cr_bob")
    upstream.rows = [{"pr": "alice"}]
    alice = await client.get(_url(a, plugin, MY_PRS, dashboard), headers=a.headers)
    upstream.rows = [{"pr": "bob"}]
    bob = await client.get(_url(b, plugin, MY_PRS, dashboard), headers=b.headers)

    assert alice.status_code == 200, alice.text
    assert bob.status_code == 200, bob.text
    assert alice.json()["rows"] == [{"pr": "alice"}]
    assert bob.json()["rows"] == [{"pr": "bob"}]
    # The token carries the opaque handle, not the person.
    claims = _claims(upstream.calls[0])
    assert claims["connection_refs"] == {"github": "cr_alice"}
    assert str(a.user.id) not in str(claims.get("connection_refs"))
    assert "sub" not in claims
    # Two calls, because two credentials.
    assert upstream.count == 2
    assert bob.json()["cached"] is False
    # One member's repeated reads still collapse.
    again = await client.get(_url(a, plugin, MY_PRS, dashboard), headers=a.headers)
    assert again.json()["rows"] == [{"pr": "alice"}]
    assert again.json()["cached"] is True
    assert upstream.count == 2

    # A dashboard everyone sees the same way calls as the installation, which
    # holds no member's own connection.
    upstream.rows = [{"pr": "alice"}]
    mine = await client.get(a.g(f"/dashboards/{dashboard.id}/data"), headers=a.headers)
    await route_session_to_guild(session, a.guild.id)
    dashboard.view_mode = DashboardViewMode.initiative.value
    session.add(dashboard)
    await session.commit()
    calls = upstream.count
    everyones = await client.get(
        a.g(f"/dashboards/{dashboard.id}/data"), headers=a.headers
    )
    assert mine.json()["widgets"]["w1"]["plugin"]["rows"] == [{"pr": "alice"}]
    assert (
        everyones.json()["widgets"]["w1"]["error"]
        == PluginDataMessages.CONNECTION_REQUIRED
    )
    assert upstream.count == calls


# ---------------------------------------------------------------------------
# Filling a menu
# ---------------------------------------------------------------------------


async def test_a_parameters_menu_is_filled_from_the_source_its_declaration_names(
    client, acting_user, session, upstream
):
    """The one read here with no dashboard on it: a form is filled in before a
    widget is placed, so the caller never names what gets called — the
    source is read out of the plug-in's own declaration — and the source's
    own visibility is enforced on the caller's own credentials."""
    a, plugin, _ = await _workspace(session, acting_user)
    member = await acting_user(guild=a.guild, guild_role=CommunityRole.member)
    upstream.rows = [
        {"names": "south"},
        {"names": "north"},
        {"names": "south"},
        {"names": None},
    ]

    url = _options_url(a, plugin, ORDERS_SUMMARY, "shop")
    assert "dashboard" not in url
    response = await client.get(url, headers=a.headers)
    assert response.status_code == 200, response.text
    assert response.json()["unavailable"] is None
    # A repeated value is offered once, in the order given.
    assert [o["value"] for o in response.json()["options"]] == ["south", "north"]
    # A list parameter fills its menu the same way, and a write's parameter
    # from the read it names: filling in a form is no way to make a plug-in act.
    for endpoint_id, param in ((ORDERS_SUMMARY, "tags"), (REFUND, "shop")):
        response = await client.get(
            _options_url(a, plugin, endpoint_id, param), headers=a.headers
        )
        assert response.status_code == 200, (param, response.text)
        assert [o["value"] for o in response.json()["options"]] == ["south", "north"]
    assert {json.loads(call.content)["endpoint"] for call in upstream.calls} == {
        LIST_SHOPS
    }

    calls = upstream.count
    # An aisle belongs to a shop, and no shop has been chosen: not an error and
    # not an empty menu, so the parameter stays typeable until it has one.
    for query in ({}, {"params": '{"shop":""}'}):
        response = await client.get(
            _options_url(a, plugin, ORDERS_SUMMARY, "aisle", **query),
            headers=a.headers,
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"options": [], "unavailable": "needs-sibling"}
    response = await client.get(
        _options_url(a, plugin, ORDERS_SUMMARY, "limit"), headers=a.headers
    )
    assert response.status_code == 200
    assert response.json() == {"options": [], "unavailable": "no-source"}
    response = await client.get(
        _options_url(a, plugin, ORDERS_SUMMARY, "nonesuch"), headers=a.headers
    )
    assert response.status_code == 404
    assert response.json()["detail"] == PluginDataMessages.PARAM_NOT_FOUND
    # The source's own ``permission`` decides, exactly as it does for a tile: a
    # member gets the same answer as one whose plug-in is down, and fills in
    # no form for an endpoint they may not read.
    response = await client.get(
        _options_url(member, plugin, ORDERS_SUMMARY, "tier"), headers=member.headers
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"options": [], "unavailable": "unresolved"}
    response = await client.get(
        _options_url(member, plugin, REVENUE, "anything"), headers=member.headers
    )
    assert response.status_code == 403
    assert response.json()["detail"] == PluginDataMessages.PERMISSION_REQUIRED
    assert upstream.count == calls

    # An opaque value carries what a person reads, and the source is told
    # exactly the answers its ``needs`` names.
    upstream.rows = [{"codes": "A1", "names": "Baking"}]
    response = await client.get(
        _options_url(
            a,
            plugin,
            ORDERS_SUMMARY,
            "aisle",
            params='{"shop":"north","range":"30d","limit":5}',
        ),
        headers=a.headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["options"] == [{"value": "A1", "label": "Baking"}]
    assert json.loads(upstream.calls[-1].content)["params"] == {"shop": "north"}

    # A guild admin reads the source naming a permission, where the form is
    # filled in.
    upstream.rows = [{"tiers": "gold"}]
    response = await client.get(
        _options_url(a, plugin, ORDERS_SUMMARY, "tier", initiative_id=a.initiative.id),
        headers=a.headers,
    )
    assert response.status_code == 200, response.text
    assert [o["value"] for o in response.json()["options"]] == ["gold"]

    # A vendor outage must not become a value nobody can enter.
    plugin_data_service.clear_plugin_data_cache()
    upstream.error = plugin_data_service.PluginDataError(
        PluginDataMessages.SERVICE_UNAVAILABLE, 502, "down"
    )
    response = await client.get(
        _options_url(a, plugin, ORDERS_SUMMARY, "shop"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"options": [], "unavailable": "unresolved"}


# ---------------------------------------------------------------------------
# The canvas, and a statement run on its own
# ---------------------------------------------------------------------------


#: A statement naming a plug-in endpoint that declares no permission.
_ORDERS_BY_DAY = (
    f"SELECT o.days AS day, sum(o.totals) AS total "
    f"FROM plugin('{PUBLIC_ID}', 'orders-summary', range => '7d') AS o "
    f"GROUP BY o.days ORDER BY 1"
)


async def test_a_dashboards_widgets_read_the_plugin_together_with_what_they_store(
    client, session, acting_user, upstream
):
    """A plug-in's own widget reads with its binding's parameters and a
    built-in one with a statement naming the endpoint; each widget's call is
    settled first and then every plug-in is called at once. A statement run on
    its own is a widget being written: it reads for somebody who may change
    the dashboard it names."""
    upstream.rows = [
        {"days": "mon", "totals": 3},
        {"days": "mon", "totals": 4},
        {"days": "tue", "totals": 5},
    ]
    upstream.values = {"total": 12}
    upstream.together = asyncio.Barrier(2)
    a, _plugin, dashboard = await _workspace(session, acting_user)
    dashboard.definition = normalize_dashboard_definition(
        {
            "widgets": [
                *(
                    {
                        "id": widget_id,
                        "type": f"plugin:{PLUGIN_UID}:summary",
                        "binding": {
                            "source": "plugin",
                            "plugin_uid": PLUGIN_UID,
                            "endpoint_id": ORDERS_SUMMARY,
                            "params": {"range": days},
                        },
                    }
                    for widget_id, days in (("own", "7d"), ("w30", "30d"))
                ),
                {
                    "id": "chart",
                    "type": "table",
                    "binding": {"source": "query", "sql": _ORDERS_BY_DAY},
                },
            ]
        }
    )
    session.add(dashboard)
    await session.commit()

    response = await client.get(
        a.g(f"/dashboards/{dashboard.id}/data"), headers=a.headers
    )
    upstream.together = None
    assert response.status_code == 200, response.text
    widgets = response.json()["widgets"]
    assert widgets["own"]["plugin"]["rows"] == upstream.rows
    assert widgets["own"]["plugin"]["values"] == {"total": 12}
    assert widgets["w30"]["plugin"]["rows"] == upstream.rows
    assert widgets["chart"]["result"]["rows"] == [["mon", 7], ["tue", 5]]
    # The statement and the widget storing the same parameters read one answer.
    assert sorted(
        (json.loads(call.content)["params"] for call in upstream.calls),
        key=lambda params: params["range"],
    ) == [{"range": "30d"}, {"range": "7d"}]

    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    editor = await _editor(session, acting_user, a, dashboard)
    plugin_data_service.clear_plugin_data_cache()
    calls = upstream.count
    named = await client.post(
        a.g("/query"),
        headers=member.headers,
        json={
            "sql": _ORDERS_BY_DAY,
            "initiative_id": a.initiative.id,
            "subject": f"dashboard:{dashboard.id}",
        },
    )
    unnamed = await client.post(
        a.g("/query"),
        headers=member.headers,
        json={"sql": _ORDERS_BY_DAY, "initiative_id": a.initiative.id},
    )
    assert named.status_code == 403, named.text
    assert unnamed.status_code == 403, unnamed.text
    assert unnamed.json()["detail"] == PluginDataMessages.PERMISSION_REQUIRED
    assert upstream.count == calls

    upstream.rows = [{"days": "mon", "totals": 3}, {"days": "mon", "totals": 4}]
    response = await client.post(
        a.g("/query"),
        headers=editor.headers,
        json={"sql": _ORDERS_BY_DAY, "subject": f"dashboard:{dashboard.id}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["rows"] == [["mon", 7]]
    assert upstream.count == calls + 1


async def test_a_plugin_widget_follows_the_date_range_by_the_dates_it_names(
    client, session, acting_user, upstream
):
    """A tile naming two of its source's date parameters as its dates is
    called with the first and last day of the range the reader picked, ahead
    of today as well as behind it, and follows the Date range; one naming
    none is called with what it stores and pays the range no heed."""
    a, _plugin, dashboard = await _workspace(session, acting_user)
    dashboard.definition = normalize_dashboard_definition(
        {
            "widgets": [
                {
                    "id": widget_id,
                    "type": f"plugin:{PLUGIN_UID}:summary",
                    "binding": {
                        "source": "plugin",
                        "plugin_uid": PLUGIN_UID,
                        "endpoint_id": ORDERS_SUMMARY,
                        "params": {"limit": 5},
                        **extra,
                    },
                }
                for widget_id, extra in (
                    ("dated", {"dates": {"first": "since", "last": "until"}}),
                    ("undated", {}),
                )
            ],
            "controls": [
                {"id": "c1", "type": "date_range", "options": {"range": "next-30-days"}}
            ],
        }
    )
    session.add(dashboard)
    await session.commit()

    response = await client.get(
        a.g(f"/dashboards/{dashboard.id}/data"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    first, last = body["controls"]["first"], body["controls"]["last"]
    assert first < last
    assert sorted(
        (json.loads(call.content)["params"] for call in upstream.calls),
        key=len,
    ) == [{"limit": "5"}, {"limit": "5", "since": first, "until": last}]
    assert body["widgets"]["dated"]["ignores"] == []
    assert body["widgets"]["undated"]["ignores"] == ["c1"]

    upstream.calls.clear()
    picked = await client.get(
        a.g(f"/dashboards/{dashboard.id}/data?range=2026-01-01..2026-01-31"),
        headers=a.headers,
    )
    assert picked.status_code == 200, picked.text
    assert {
        (params.get("since"), params.get("until"))
        for params in (json.loads(call.content)["params"] for call in upstream.calls)
    } == {("2026-01-01", "2026-01-31")}


ISSUES = "plugin.acme.issues.issues"


async def test_a_declarative_endpoint_answers_through_the_plugins_own_mapping(
    client, acting_user, session, monkeypatch
):
    """No container and no context token: the endpoint is the manifest's
    request, sent to the vendor with the community's credential, and its map.
    What reaches the tile is read exactly as a container's answer is."""
    vendor = FakeVendor()
    vendor.install(monkeypatch)
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await switch_tools(session, a.initiative, {Tool.dashboard: True})
    await create_plugin_service_registration(
        session,
        public_id="acme.issues",
        listing_uid=PLUGIN_UID,
        base_url=None,
        allowed_origins=[],
        jwks={},
        kind="declarative",
    )
    config, secrets = seal_tokens(
        TokenSet(access_token="gho_community"), config={}, secrets={}
    )
    plugin = await create_guild_plugin(
        session,
        a.guild,
        a.user,
        definition=declarative_plugin("acme.issues"),
        listing_uid=PLUGIN_UID,
        name="Issues",
        config={"workspace": config},
        secrets={"workspace": secrets},
    )
    dashboard = await create_dashboard(
        session, a.initiative, a.user, definition=_dashboard_definition(ISSUES)
    )

    def url(repo: str) -> str:
        return _url(
            a, plugin, ISSUES, dashboard, params=quote(json.dumps({"repo": repo}))
        )

    vendor.api_answers = [
        {"body": [{"title": "Broken build"}, {"title": "Typo"}]},
        {"status": 404},
        {"status": 503},
    ]
    first = await client.get(url("acme/web"), headers=a.headers)
    again = await client.get(url("acme/web"), headers=a.headers)
    # A vendor refusal is the endpoint's unavailable code; a passing failure
    # is the plug-in being unavailable.
    refused = await client.get(url("acme/gone"), headers=a.headers)
    failing = await client.get(url("acme/down"), headers=a.headers)

    assert first.status_code == 200, first.text
    assert first.json()["rows"] == [{"titles": "Broken build"}, {"titles": "Typo"}]
    assert first.json()["values"] == {"total": 2}
    assert again.json()["cached"] is True
    assert refused.status_code == 200, refused.text
    assert refused.json()["rows"] == []
    assert refused.json()["values"] == {"unavailable": "not-found"}
    assert failing.status_code == 502
    assert failing.json()["detail"] == PluginDataMessages.SERVICE_UNAVAILABLE
    request, _, _ = vendor.api_requests
    assert request["url"] == "https://api.github.test/repos/acme/web/issues"
    assert request["headers"]["authorization"] == "Bearer gho_community"


# ---------------------------------------------------------------------------
# Where the community stands with a plug-in
# ---------------------------------------------------------------------------


async def test_the_community_summary_is_read_by_who_reads_the_usage_tab(
    client, acting_user, session, upstream
):
    """The read a manifest names as its ``community_summary``, for the Usage
    settings tab. The caller names the install; the endpoint is the pinned
    definition's to say."""
    a = await acting_user(guild_role=CommunityRole.admin)
    await _register(session)
    definition = _definition()
    definition["community_summary"] = REVENUE
    plugin = await create_guild_plugin(
        session,
        a.guild,
        a.user,
        definition=definition,
        listing_uid=PLUGIN_UID,
        name="Shop",
    )
    # A second install naming no summary is not listed, and has nothing to draw.
    other = await create_guild_plugin(
        session,
        a.guild,
        a.user,
        definition=_definition(),
        listing_uid="SHPAPP00000002",
        name="Other",
    )
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    # Support lent the seat opens the Usage tab without a content grant.
    support = await create_user(session, role=UserRole.support)
    await create_access_grant(
        session,
        user=support,
        guild=a.guild,
        access_level=SettingsLevel.admin.value,
        purpose=AccessGrantPurpose.settings.value,
    )
    lent = get_auth_headers(support)
    unlent = get_auth_headers(await create_user(session, role=UserRole.support))
    operator = get_auth_headers(await create_user(session, role=UserRole.operator))
    sheet = f"/api/v1/settings/communities/{a.guild.id}/plugin-summaries"

    listed = await client.get(a.g("/plugins/summaries"), headers=a.headers)
    assert listed.status_code == 200, listed.text
    (item,) = listed.json()["items"]
    assert item["plugin_id"] == plugin.id
    assert item["name"] == "Shop"
    assert [value["key"] for value in item["returns"]] == ["tiers"]
    nothing = await client.get(a.g(f"/plugins/{other.id}/summary"), headers=a.headers)
    assert nothing.status_code == 404
    for path in (f"/plugins/{plugin.id}/summary", "/plugins/summaries"):
        response = await client.get(member.g(path), headers=member.headers)
        assert response.status_code == 403, path
    assert (await client.get(sheet, headers=unlent)).status_code == 403
    assert upstream.count == 0

    upstream.rows = []
    upstream.values = {"tiers": None}
    read = await client.get(a.g(f"/plugins/{plugin.id}/summary"), headers=a.headers)
    assert read.status_code == 200, read.text
    assert read.json()["values"] == {"tiers": None}
    (request,) = upstream.calls
    assert json.loads(request.content)["endpoint"] == REVENUE

    # Neither of support's reads may sit behind the content-gated install list.
    listed = await client.get(f"/api/v1/c/{a.guild.id}/plugins/summaries", headers=lent)
    read = await client.get(
        f"/api/v1/c/{a.guild.id}/plugins/{plugin.id}/summary", headers=lent
    )
    assert listed.status_code == 200, listed.text
    assert [item["plugin_id"] for item in listed.json()["items"]] == [plugin.id]
    assert read.status_code == 200, read.text

    # The operator's sheet for the community shows what its Usage tab does,
    # with no membership or grant.
    upstream.values = {"tiers": 3}
    listed = await client.get(sheet, headers=operator)
    read = await client.get(f"{sheet}/{plugin.id}", headers=operator)
    assert listed.status_code == 200, listed.text
    assert [item["plugin_id"] for item in listed.json()["items"]] == [plugin.id]
    assert read.status_code == 200, read.text
    assert read.json()["values"] == {"tiers": 3}

    upstream.error = plugin_data_service.PluginDataError(
        PluginDataMessages.SERVICE_UNAVAILABLE, 502, "down"
    )
    response = await client.get(a.g(f"/plugins/{plugin.id}/summary"), headers=a.headers)
    assert response.status_code == 502
    assert response.json()["detail"] == PluginDataMessages.SERVICE_UNAVAILABLE


async def test_a_connections_summary_is_read_as_the_installation_by_the_seat(
    client, acting_user, session, upstream
):
    """The read a community connection names as its ``summary``, drawn under
    the connection in the plug-in's settings. The connection is the seat's to
    manage, so its summary is the seat's to read: offered to it with what the
    read returns, and to nobody below it. It is read as the installation, so a
    seat's own account is not what answers it, and a member's own connection
    names none."""
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    await _register(session)
    definition = _definition()
    definition["connections"] = [
        {**ADMIN_CONNECTION, "summary": REVENUE},
        {**GITHUB_CONNECTION, "summary": REVENUE},
        {
            "id": "orders",
            "scope": "static",
            "label": {"en": "Orders"},
            "fields": [_field("orders_token", "secret")],
            "summary": MY_PRS,
        },
    ]
    plugin = await create_guild_plugin(
        session,
        seat.guild,
        seat.user,
        definition=definition,
        listing_uid=PLUGIN_UID,
        name="Shop",
    )
    await _connect(session, plugin=plugin, user=seat.user, ref="seat-github")
    admin = await acting_user(guild_role=CommunityRole.admin, guild=seat.guild)
    member = await acting_user(guild_role=CommunityRole.member, guild=seat.guild)

    def summary(actor, connection_id: str) -> str:
        return actor.g(f"/plugins/{plugin.id}/connections/{connection_id}/summary")

    detail = await client.get(seat.g(f"/plugins/{plugin.id}"), headers=seat.headers)
    returns = {c["id"]: c["summary_returns"] for c in detail.json()["connections"]}
    assert [value["key"] for value in returns["admin"]] == ["tiers"]
    assert returns["github"] == []
    for actor in (admin, member):
        detail = await client.get(
            actor.g(f"/plugins/{plugin.id}"), headers=actor.headers
        )
        assert all(c["summary_returns"] == [] for c in detail.json()["connections"])
        response = await client.get(summary(actor, "admin"), headers=actor.headers)
        assert response.status_code == 403
        assert response.json()["detail"] == GuildMessages.COMMUNITY_SUPERADMIN_REQUIRED
    assert upstream.count == 0

    upstream.rows = []
    upstream.values = {"tiers": 2}
    read = await client.get(summary(seat, "admin"), headers=seat.headers)
    assert read.status_code == 200, read.text
    assert read.json()["values"] == {"tiers": 2}
    (request,) = upstream.calls
    assert json.loads(request.content)["endpoint"] == REVENUE

    mine = await client.get(summary(seat, "github"), headers=seat.headers)
    assert mine.status_code == 404
    assert mine.json()["detail"] == PluginDataMessages.ENDPOINT_NOT_FOUND
    theirs = await client.get(summary(seat, "orders"), headers=seat.headers)
    assert theirs.status_code == 409
    assert theirs.json()["detail"] == PluginDataMessages.CONNECTION_REQUIRED
    assert upstream.count == 1


# ---------------------------------------------------------------------------
# Actions on items
# ---------------------------------------------------------------------------

LINK_ISSUE = f"plugin.{PUBLIC_ID}.link-issue"


def _action_definition() -> dict:
    """One field and two actions on tasks, each running a write, the second
    naming a permission members do not hold."""
    return {
        "plugin_kind": "service",
        "service": {"public_id": PUBLIC_ID, "protocol": 1, "scopes": ["projects:read"]},
        "permissions": [
            {"id": "manage", "level": "initiative", "name": {"en": "Manage"}}
        ],
        "endpoints": [{"id": LINK_ISSUE, "direction": "write"}],
        "fields": [
            {"key": "issue", "name": {"en": "Issue"}, "kind": "number", "on": ["task"]}
        ],
        "actions": [
            {
                "id": "link",
                "name": {"en": "Link"},
                "endpoint": LINK_ISSUE,
                "on": ["task"],
                "menu": False,
            },
            {
                "id": "relink",
                "name": {"en": "Link again"},
                "endpoint": LINK_ISSUE,
                "on": ["task"],
                "menu": False,
                "permission": "manage",
            },
        ],
    }


FIND_ISSUE = f"plugin.{PUBLIC_ID}.find-issue"


def _declarative_action_definition() -> dict:
    """:func:`declarative_plugin` keeping an issue on tasks: ``link`` searches
    for the task's title on the community's connection and keeps the number
    found; ``tally`` adds one to it; ``unlink``, for a reader who has
    connected their own account, drops it with no call, keeping what it was;
    ``relink`` names a permission members do not hold; ``label`` makes the label
    write as the reader, on the account its request names for the member,
    once they have connected it, and as the installation, on the community's,
    before; ``garble`` answers a targeted change where a change belongs;
    ``assign`` asks the reader which issue to label and keeps its number;
    ``drop``, offered on each of the ``links`` list's elements, removes the
    one it was run from."""
    definition = declarative_plugin(PUBLIC_ID)
    (workspace,) = definition["connections"]
    definition["connections"].append(
        {**workspace, "id": "github", "scope": "interactive", "fields": []}
    )
    _, label = definition["endpoints"]
    label.update(actors=["member", "installation"], requires={"all_of": ["workspace"]})
    label["request"]["connection"] = {"member": "github", "installation": "workspace"}
    definition["endpoints"].append(
        {
            "id": FIND_ISSUE,
            "direction": "read",
            "actors": ["installation"],
            "returns": [{"key": "number", "type": "int"}],
            "request": {
                "method": "GET",
                "url": f'"https://{API_HOST}/search/issues"',
                "query": {"q": "item.title"},
                "connection": "workspace",
            },
            "map": '{"number": response.body.items[0].number}',
        }
    )
    definition.update(
        scopes=["projects:read"],
        permissions=[{"id": "manage", "level": "initiative", "name": {"en": "Manage"}}],
        fields=[
            {"key": "issue", "name": {"en": "Issue"}, "kind": "number", "on": ["task"]},
            {
                "key": "links",
                "name": {"en": "Links"},
                "kind": "link",
                "list": True,
                "on": ["task"],
                "actions": ["drop"],
            },
        ],
        actions=[
            {"id": action_id, "name": {"en": action_id}, "on": ["task"], **terms}
            for action_id, terms in (
                (
                    "assign",
                    {
                        "endpoint": f"plugin.{PUBLIC_ID}.label",
                        "params": ["repo", "number"],
                        "write": '{"set": {"issue": params.number,'
                        ' "repo": params.repo}}',
                    },
                ),
                ("drop", {"write": '{"remove": {"links": [element]}}'}),
                (
                    "link",
                    {
                        "endpoint": FIND_ISSUE,
                        "write": '{"set": {"issue": result.number, "task": item.id}}',
                    },
                ),
                (
                    "tally",
                    {
                        "endpoint": FIND_ISSUE,
                        "write": '{"set": {"issue": $sum([held.issue, 1])}}',
                    },
                ),
                (
                    "unlink",
                    {
                        "write": '{"set": {"issue": null, "was": held.issue}}',
                        "requires": {"all_of": ["github"]},
                    },
                ),
                ("relink", {"write": '{"set": {"issue": 1}}', "permission": "manage"}),
                ("label", {"endpoint": f"plugin.{PUBLIC_ID}.label"}),
                (
                    "garble",
                    {
                        "write": '{"target": {"kind": "task", "id": item.id},'
                        ' "set": {"issue": 1}}'
                    },
                ),
            )
        ],
    )
    return definition


@pytest.fixture
def plugin_write(monkeypatch):
    """Stand in for the plug-in's write: record each request, run ``then``,
    and answer as the plug-in kit does."""

    class Recorder:
        def __init__(self) -> None:
            self.calls: list[httpx2.Request] = []
            self.then = None

    recorder = Recorder()

    async def _fake_send(request, *, transport=None):
        recorder.calls.append(request)
        if recorder.then is not None:
            await recorder.then()
        return {"endpoint": LINK_ISSUE, "result": {}}

    monkeypatch.setattr(plugin_data_service, "_send", _fake_send)
    return recorder


async def _action_board(
    session: AsyncSession, acting_user, declarative: dict | None = None
):
    """An install placed in one initiative for its members, and tasks called
    "Broken build" each side reads differently: ``shared`` both read,
    ``hidden`` only the install, ``mine`` only the member, ``elsewhere`` in an
    initiative the install is not placed in. The install is
    :func:`_action_definition`'s container, or the ``declarative`` definition
    with the community's workspace connected."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    await create_plugin_service_registration(
        session,
        public_id=PUBLIC_ID,
        listing_uid=PLUGIN_UID,
        scope_ceiling=["projects:read"],
        **(
            {"base_url": None, "allowed_origins": [], "jwks": {}, "kind": "declarative"}
            if declarative
            else {"base_url": BASE_URL, "allowed_origins": [BASE_URL]}
        ),
    )
    config, secrets = seal_tokens(
        TokenSet(access_token="gho_community"), config={}, secrets={}
    )
    plugin = await create_guild_plugin(
        session,
        admin.guild,
        admin.user,
        definition=declarative or _action_definition(),
        listing_uid=PLUGIN_UID,
        granted_scopes=["projects:read"],
        **(
            {"config": {"workspace": config}, "secrets": {"workspace": secrets}}
            if declarative
            else {}
        ),
    )
    await route_session_to_guild(session, admin.guild.id)
    role_id = (
        await session.exec(
            select(InitiativeMember.role_id).where(
                InitiativeMember.initiative_id == admin.initiative.id,
                InitiativeMember.user_id == member.user.id,
            )
        )
    ).one()
    session.add(
        PluginPlacement(install_id=plugin.id, initiative_id=admin.initiative.id)
    )
    session.add(
        InitiativeRule(
            initiative_id=admin.initiative.id,
            initiative_role_id=role_id,
            install_id=plugin.id,
            key="use",
            enabled=True,
        )
    )
    await session.commit()

    async def task_in(initiative, owner, *, members=False, install=False):
        made = await create_project(session, initiative, owner)
        if members:
            await create_resource_grant(session, made, all_initiative_members=True)
        if install:
            await create_resource_grant(session, made, plugin_install_id=plugin.id)
        return (await create_task(session, made, title="Broken build")).id

    other = await create_initiative(session, admin.guild, admin.user, name="B")
    tasks = {
        "shared": await task_in(admin.initiative, admin.user, members=True),
        "hidden": await task_in(admin.initiative, admin.user, install=True),
        "mine": await task_in(admin.initiative, member.user),
        "elsewhere": await task_in(other, admin.user, members=True),
    }
    return admin, member, plugin, tasks


async def _kept(session: AsyncSession) -> dict:
    """The plug-ins' values, by key, each as its column keeps it."""
    rows = await session.exec(
        select(MetadataDefinition.key, MetadataValue)
        .join(MetadataValue, MetadataValue.property_id == MetadataDefinition.id)
        .where(MetadataDefinition.install_id.is_not(None))
    )
    return {
        key: next(
            held
            for held in (row.value_number, row.value_json, row.value_text)
            if held is not None
        )
        for key, row in rows
    }


def _run(actor, plugin, action: str = "link") -> str:
    return actor.g(f"/plugins/{plugin.id}/actions/{action}")


async def test_an_action_calls_the_plugin_for_the_viewer_only_where_it_may(
    client, acting_user, session, plugin_write
):
    admin, member, plugin, tasks = await _action_board(session, acting_user)
    # A role no manager's and not given the install's use.
    await route_session_to_guild(session, admin.guild.id)
    await create_custom_role(
        session,
        initiative_id=admin.initiative.id,
        name="viewer",
        display_name="Viewer",
    )
    await session.commit()
    viewer = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="viewer",
    )
    actors = {"admin": admin, "member": member, "viewer": viewer}

    # (who, task, action, item kind, status, detail): the connection is made
    # only where it may be.
    for who, task, action, kind, status_code, detail in (
        # An undeclared action.
        ("member", "shared", "unlink", "task", 404, "ACTION_NOT_FOUND"),
        # An item kind the action is not on.
        ("member", "shared", "link", "calendar_event", 404, "ACTION_NOT_FOUND"),
        # An item the viewer cannot read.
        ("member", "hidden", "link", "task", 404, None),
        # An initiative the install is not placed in.
        ("admin", "elsewhere", "link", "task", 403, "ACTION_NOT_OFFERED"),
        # A role not given the install's use.
        ("viewer", "shared", "link", "task", 403, "ACTION_NOT_OFFERED"),
        # An action for the community's admins alone.
        ("member", "shared", "relink", "task", 403, "ACTION_NOT_OFFERED"),
        # An item the install cannot read.
        ("member", "mine", "link", "task", 403, "ACTION_NOT_OFFERED"),
    ):
        actor = actors[who]
        response = await client.post(
            _run(actor, plugin, action),
            headers=actor.headers,
            json={"entity_type": kind, "entity_id": tasks[task]},
        )
        assert response.status_code == status_code, (who, task, action, kind)
        if detail is not None:
            assert response.json()["detail"] == getattr(PluginDataMessages, detail)
    assert plugin_write.calls == []

    # The plug-in is called for the viewer and answers fresh values.
    async def the_plugin_writes() -> None:
        await route_session_to_guild(session, member.guild.id)
        task = await session.get(Task, tasks["shared"])
        for key, kind, listed, shown, value in (
            ("issue", MetadataType.number, False, ["task"], {"value_number": 7}),
            ("etag", MetadataType.json, False, [], {"value_json": 7}),
            (
                "pulls",
                MetadataType.json,
                True,
                ["task"],
                {"ref": "812", "value_json": {}},
            ),
        ):
            definition = await create_property_definition(
                session,
                None,
                plugin=plugin,
                key=key,
                type=kind,
                list=listed,
                shown_on=shown,
            )
            await create_property_value(session, task, definition, **value)

    plugin_write.then = the_plugin_writes
    body = {"entity_type": "task", "entity_id": tasks["shared"]}
    response = await client.post(
        _run(member, plugin), headers=member.headers, json=body
    )
    plugin_write.then = None

    assert response.status_code == 200, response.text
    assert response.json() == {"values": {"issue": 7, "pulls": [{"ref": "812"}]}}
    (call,) = plugin_write.calls
    assert json.loads(call.content)["endpoint"] == LINK_ISSUE
    claims = _claims(call)
    assert claims["endpoint_id"] == LINK_ISSUE
    assert claims["subject"] == {"type": "task", "id": tasks["shared"]}
    assert claims["viewer"] == await ensure_plugin_ref(
        guild_id=member.guild.id,
        public_id=plugin.definition["service"]["public_id"],
        user_id=member.user.id,
    )
    assert "act" not in claims and "member" not in claims

    # An unmet connection, or a frozen community, runs nothing.
    await route_session_to_guild(session, admin.guild.id)
    token = {"key": "token", "type": "secret", "required": True}
    plugin.definition = {
        **plugin.definition,
        "connections": [{"id": "admin", "scope": "static", "fields": [token]}],
        "actions": [
            {**plugin.definition["actions"][0], "requires": {"all_of": ["admin"]}}
        ],
    }
    session.add(plugin)
    await session.commit()
    unmet = await client.post(_run(member, plugin), headers=member.headers, json=body)
    guild = await session.get(Guild, admin.guild.id)
    assert guild is not None
    guild.status = CommunityStatus.read_only.value
    session.add(guild)
    await session.commit()
    frozen = await client.post(_run(member, plugin), headers=member.headers, json=body)

    assert unmet.status_code == 409, unmet.text
    assert unmet.json()["detail"] == PluginDataMessages.NEEDS_CONFIGURATION
    assert frozen.status_code == 403, frozen.text
    assert frozen.json()["detail"] == PluginDataMessages.ACTION_NOT_OFFERED
    assert len(plugin_write.calls) == 1


async def test_a_declarative_action_keeps_what_the_vendor_answers_where_it_may_run(
    client, acting_user, session, monkeypatch
):
    """Initiative makes the call on the credential the endpoint's actors say,
    its request reading the item: the community's for a read the installation
    makes, and for a write made as the reader, their own once they have
    connected it, and the community's, as the installation, before. What the
    write makes of the answer is kept as the install. An action naming no
    endpoint calls nothing and reads what the install holds on the item."""
    vendor = FakeVendor()
    vendor.install(monkeypatch)
    admin, member, plugin, tasks = await _action_board(
        session, acting_user, _declarative_action_definition()
    )
    body = {"entity_type": "task", "entity_id": tasks["shared"]}

    # Where it may not run, the vendor is not called and the install keeps
    # nothing.
    for who, task, action, status_code, detail in (
        # An action for the community's admins alone.
        ("member", "shared", "relink", 403, "ACTION_NOT_OFFERED"),
        # An initiative the install is not placed in.
        ("admin", "elsewhere", "link", 403, "ACTION_NOT_OFFERED"),
        # An action needing the reader's own account, which they never connected.
        ("member", "shared", "unlink", 409, "CONNECTION_REQUIRED"),
        # A write answering what is not a change.
        ("member", "shared", "garble", 502, "SERVICE_UNAVAILABLE"),
    ):
        actor = {"admin": admin, "member": member}[who]
        response = await client.post(
            _run(actor, plugin, action),
            headers=actor.headers,
            json={"entity_type": "task", "entity_id": tasks[task]},
        )
        assert response.status_code == status_code, (action, response.text)
        assert response.json()["detail"] == getattr(PluginDataMessages, detail)
    # What an action is given is held to what it asks, refused before anything
    # is called or kept.
    for action, given in (
        # An answer the action did not ask for.
        ("assign", {"params": {"repo": "acme/widgets", "colour": "red"}}),
        # An answer not of the parameter's type.
        ("assign", {"params": {"repo": "acme/widgets", "number": "seven"}}),
        # Answers for an action that asks nothing.
        ("link", {"params": {"repo": "acme/widgets"}}),
        # An element for an action no list offers.
        ("link", {"element": "a"}),
        # An element that is not a ref.
        ("drop", {"element": ""}),
    ):
        response = await client.post(
            _run(member, plugin, action), headers=member.headers, json=body | given
        )
        assert response.status_code == 400, (action, given, response.text)
        assert response.json()["detail"] == PluginDataMessages.INVALID_PARAMS
    assert vendor.api_requests == []
    await route_session_to_guild(session, admin.guild.id)
    assert await _kept(session) == {}

    vendor.api_answers = [
        {"body": {"number": 7}},
        {"body": {"items": [{"number": 12}]}},
        {"body": {"number": 12}},
        {"body": {"number": 12}},
    ]
    # The endpoint's call is made with the reader's answers to the parameters
    # the action asks for, and its ``write`` reads them in their declared types.
    assigned = await client.post(
        _run(member, plugin, "assign"),
        headers=member.headers,
        json=body | {"params": {"repo": "acme/widgets", "number": 7}},
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json() == {"values": {"issue": 7}}
    await route_session_to_guild(session, member.guild.id)
    assert await _kept(session) == {"issue": 7, "repo": "acme/widgets"}

    linked = await client.post(_run(member, plugin), headers=member.headers, json=body)
    unconnected = await client.post(
        _run(member, plugin, "label"), headers=member.headers, json=body
    )
    await _connect(session, plugin=plugin, user=member.user, ref="cr_member")
    labelled = await client.post(
        _run(member, plugin, "label"), headers=member.headers, json=body
    )
    unlinked = await client.post(
        _run(member, plugin, "unlink"), headers=member.headers, json=body
    )

    assert linked.status_code == 200, linked.text
    assert linked.json() == {"values": {"issue": 12}}
    assert unconnected.status_code == 200, unconnected.text
    assert labelled.status_code == 200, labelled.text
    assert unlinked.status_code == 200, unlinked.text
    assert unlinked.json() == {"values": {}}
    assigning, found, by_community, labelling = vendor.api_requests
    assert assigning["url"] == (
        f"https://{API_HOST}/repos/acme/widgets/issues/7/labels"
    )
    assert found["url"] == f"https://{API_HOST}/search/issues?q=Broken+build"
    assert found["headers"]["authorization"] == "Bearer gho_community"
    assert by_community["headers"]["authorization"] == "Bearer gho_community"
    assert labelling["method"] == "PUT"
    assert labelling["headers"]["authorization"] == "Bearer tok"
    await route_session_to_guild(session, member.guild.id)
    assert await _kept(session) == {
        "repo": "acme/widgets",
        "task": tasks["shared"],
        "was": 12,
    }

    # An action a list field offers on its elements reads the ``ref`` of the
    # one it was run from, and the values answered are the list's rest.
    links = await create_property_definition(
        session,
        None,
        plugin=plugin,
        key="links",
        type=MetadataType.link,
        list=True,
        shown_on=["task"],
    )
    for ref in ("a", "b"):
        await create_property_value(
            session,
            await session.get(Task, tasks["shared"]),
            links,
            ref=ref,
            value_json={"url": f"https://x.example/{ref}"},
            value_text=f"https://x.example/{ref}",
        )
    dropped = await client.post(
        _run(member, plugin, "drop"),
        headers=member.headers,
        json=body | {"element": "a"},
    )
    assert dropped.status_code == 200, dropped.text
    assert dropped.json() == {
        "values": {"links": [{"ref": "b", "url": "https://x.example/b"}]}
    }
    assert len(vendor.api_requests) == 4


async def test_a_declarative_action_changes_the_values_once_answered(
    client, acting_user, session, monkeypatch
):
    """``held`` is what the install holds on the item once the vendor has
    answered, so a change made while it worked is built on; an item the
    install no longer reads by then fails the action, which keeps nothing."""
    vendor = FakeVendor()
    vendor.install(monkeypatch)
    vendor.api_answers = [
        {"body": {"items": [{"number": 12}]}},
        {"body": {"items": [{"number": 12}]}},
    ]
    _admin, member, plugin, tasks = await _action_board(
        session, acting_user, _declarative_action_definition()
    )
    meanwhile = ["change"]

    async def answer(request: httpx2.Request) -> httpx2.Response:
        await route_session_to_guild(session, member.guild.id)
        if meanwhile[0] == "unplace":
            await session.exec(
                delete(PluginPlacement).where(PluginPlacement.install_id == plugin.id)
            )
        else:
            await create_property_value(
                session,
                await session.get(Task, tasks["shared"]),
                await create_property_definition(
                    session,
                    None,
                    plugin=plugin,
                    key="issue",
                    type=MetadataType.number,
                    shown_on=["task"],
                ),
                value_number=5,
            )
        await session.commit()
        return vendor.handle(request)

    monkeypatch.setattr(
        plugin_connection_flows, "http_transport", httpx2.MockTransport(answer)
    )
    body = {"entity_type": "task", "entity_id": tasks["shared"]}

    # Another run changed the value meanwhile.
    built_on = await client.post(
        _run(member, plugin, "tally"), headers=member.headers, json=body
    )
    assert built_on.status_code == 200, built_on.text
    await route_session_to_guild(session, member.guild.id)
    assert await _kept(session) == {"issue": 6}

    # The install was taken out of the initiative meanwhile.
    meanwhile[0] = "unplace"
    unplaced = await client.post(
        _run(member, plugin, "tally"), headers=member.headers, json=body
    )
    assert unplaced.status_code == 502, unplaced.text
    await route_session_to_guild(session, member.guild.id)
    assert await _kept(session) == {"issue": 6}
