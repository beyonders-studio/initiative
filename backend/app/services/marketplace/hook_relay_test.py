"""Telling the relay which routes this deployment's installs hold.

The relay is stood in for by an ``httpx2.MockTransport``; the installs and the
relay credential are stored for real.
"""

from __future__ import annotations

import json

import httpx2
import pytest
from sqlalchemy import update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings as app_config
from app.db.request_context import Unattributed
from app.db.session import set_rls_context
from app.models.platform.plugin_install import PluginInstall
from app.services.marketplace import hook_relay
from app.services.platform import app_settings as app_settings_service
from app.services.platform import push_relay
from app.testing import create_guild, create_guild_plugin, create_user

RELAY = "https://relay.test"
RELAYED = "VMKDKVZJYVEWYS"
OTHER = "OTHERLISTING01"


class FakeRelay:
    """The relay's registration and hook routes, for one server."""

    def __init__(self, held: set[str]) -> None:
        self.url: str | None = None
        self.routes = {RELAYED: set(held)}
        self.refused: set[str] = set()
        self.calls: list[tuple[str, str]] = []
        self.registrations = 0

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path == "/v1/servers":
            self.registrations += 1
            if self.registrations > 1:
                # A new server, holding nothing.
                self.url, self.routes = None, {RELAYED: set()}
            server_id = f"srv_{self.registrations}"
            return httpx2.Response(
                201, json={"server_id": server_id, "server_key": "k"}
            )
        self.calls.append((request.method, path))
        if path == "/v1/hooks":
            return httpx2.Response(200, json={"listings": [RELAYED], "url": self.url})
        if path == "/v1/hooks/url":
            self.url = json.loads(request.content)["url"]
            return httpx2.Response(204)
        if path == f"/v1/hooks/{RELAYED}/routes":
            return httpx2.Response(200, json={"routes": sorted(self.routes[RELAYED])})
        route = path.rsplit("/", 1)[-1]
        if route in self.refused:
            return httpx2.Response(
                409, json={"error": {"message": "RELAY_HOOK_ROUTES_FULL"}}
            )
        if request.method == "PUT":
            self.routes[RELAYED].add(route)
        else:
            self.routes[RELAYED].discard(route)
        return httpx2.Response(204)


@pytest.fixture(autouse=True)
def _relay(monkeypatch):
    monkeypatch.setattr(push_relay, "PUSH_RELAY_URL", RELAY)
    push_relay.reset_for_tests()
    hook_relay.reset()
    yield
    push_relay.reset_for_tests()
    hook_relay.reset()


def _serve(monkeypatch, relay: FakeRelay) -> None:
    original_init = httpx2.AsyncClient.__init__

    def init_with_transport(self, *args, **kwargs):
        kwargs["transport"] = httpx2.MockTransport(relay.handler)
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx2.AsyncClient, "__init__", init_with_transport)


@pytest.mark.parametrize(
    ("app_url", "address"),
    [
        ("https://initiativetasks.com", "https://initiativetasks.com"),
        ("https://Demo.InitiativeTasks.com/", "https://demo.initiativetasks.com"),
        ("http://initiativetasks.com", None),
        ("https://initiativetasks.com:8443", None),
        ("https://notinitiativetasks.com", None),
        ("https://initiativetasks.com.example.org", None),
        ("https://tasks.example.org", None),
    ],
)
def test_only_a_deployment_at_the_relay_domain_takes_part(
    monkeypatch, app_url, address
):
    monkeypatch.setattr(app_config, "APP_URL", app_url)
    assert hook_relay.address() == address


async def test_a_deployment_elsewhere_sends_the_relay_nothing(monkeypatch):
    relay = FakeRelay(set())
    _serve(monkeypatch, relay)
    monkeypatch.setattr(app_config, "APP_URL", "https://tasks.example.org")
    await hook_relay.sync()
    assert relay.calls == []


async def test_the_relay_is_told_the_routes_installs_hold(
    session: AsyncSession, monkeypatch
):
    await app_settings_service.seed_app_settings(session)
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    shopify = await create_guild_plugin(
        session, guild, user, definition={"plugin_kind": "service"}, listing_uid=RELAYED
    )
    await create_guild_plugin(
        session, guild, user, definition={"plugin_kind": "service"}, listing_uid=OTHER
    )
    await set_rls_context(session, Unattributed())
    await session.exec(update(PluginInstall).values(hook_route="shop.myshopify.com"))
    await session.commit()

    relay = FakeRelay({"gone.myshopify.com"})
    _serve(monkeypatch, relay)
    monkeypatch.setattr(app_config, "APP_URL", "https://initiativetasks.com")

    await hook_relay.sync()
    assert relay.url == "https://initiativetasks.com"
    assert relay.routes == {RELAYED: {"shop.myshopify.com"}}
    assert not any(OTHER in path for _, path in relay.calls)

    relay.calls.clear()
    await hook_relay.sync()
    assert relay.calls == []

    # Registered again, as push does after a refused key: the new server is
    # told the address and the store.
    await push_relay.forget("srv_1")
    await hook_relay.sync()
    assert relay.registrations == 2
    assert relay.url == "https://initiativetasks.com"
    assert relay.routes == {RELAYED: {"shop.myshopify.com"}}

    await set_rls_context(session, Unattributed())
    await session.exec(
        update(PluginInstall)
        .where(
            PluginInstall.guild_id == guild.id,
            PluginInstall.install_id == shopify.id,
        )
        .values(hook_route=None)
    )
    await session.commit()
    await hook_relay.sync()
    assert relay.routes == {RELAYED: set()}


async def test_a_refused_route_leaves_the_others_told(
    session: AsyncSession, monkeypatch
):
    await app_settings_service.seed_app_settings(session)
    user = await create_user(session)
    for shop in ("a", "b"):
        guild = await create_guild(session, creator=user)
        plugin = await create_guild_plugin(
            session,
            guild,
            user,
            definition={"plugin_kind": "service"},
            listing_uid=RELAYED,
        )
        await set_rls_context(session, Unattributed())
        await session.exec(
            update(PluginInstall)
            .where(
                PluginInstall.guild_id == guild.id,
                PluginInstall.install_id == plugin.id,
            )
            .values(hook_route=f"{shop}.myshopify.com")
        )
        await session.commit()

    relay = FakeRelay(set())
    relay.refused = {"a.myshopify.com"}
    _serve(monkeypatch, relay)
    monkeypatch.setattr(app_config, "APP_URL", "https://initiativetasks.com")

    await hook_relay.sync()
    assert relay.routes == {RELAYED: {"b.myshopify.com"}}

    relay.refused.clear()
    relay.calls.clear()
    await hook_relay.sync()
    assert ("GET", "/v1/hooks") in relay.calls
    assert relay.routes == {RELAYED: {"a.myshopify.com", "b.myshopify.com"}}
