"""What a listing's package terms change about installing and removing it.

* **Install gating.** An ``entitled`` listing installs only in a community
  holding an active statement for it; the catalog shows it unavailable, with
  where to go about it. A statement is active unless it says ``active: false``.
* **Install pings.** Installing or removing a listing with terms tells
  billing, naming the community by billing's reference; one without terms
  tells nobody. Installing also hands the plug-in the statement already held.
* **The uninstall notice.** The removal dialog asks billing what to say, and
  shows neutral text when billing does not answer in time.
* **The offer.** A listing's page asks billing how this community gets a
  plug-in it can't install, or whose plan has ended, and shows the answer as
  given; with no answer it shows where to go, as before.
"""

from __future__ import annotations

import asyncio
import json
from typing import ClassVar

import httpx2
import pytest
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import config as config_module
from app.core.messages import GuildPluginMessages
from app.db import post_commit
from app.models.platform.guild import CommunityRole
from app.services import sweep_timers
from app.services.marketplace import plugin_entitlements, tuf_registry
from app.services.marketplace.registration_lookup import invalidate_registrations
from app.services.platform import billing_ping
from app.services.tenant import plugin_connection_flows as flows
from app.testing import (
    billing_guild_ref,
    create_listing_with_terms,
    create_marketplace_listing,
    create_plugin_service_registration,
    entitlement_statement,
    marketplace_uid,
    set_install_state,
)
from app.testing.billing_boundary import configure_outbound, served_changes
from app.testing.billing_managed import billing_manages_plans

SERVICE_ID = "tests.paidco"
SERVICE_UID = marketplace_uid("paidco")
BILLING = "https://billing.test"
PORTAL = "https://portal.test"


def _definition() -> dict:
    return {
        "plugin_kind": "service",
        "service": {"public_id": SERVICE_ID, "protocol": 1, "scopes": []},
        "default_name": "PaidCo",
    }


async def _hold(guild_id: int, values: dict, *, version: int = 1) -> str:
    """Keep a statement of ``values`` for the community at ``version``, as the
    billing verb would; the signed statement is returned."""
    statement = entitlement_statement(
        community_ref=await billing_guild_ref(guild_id),
        listing_uid=SERVICE_UID,
        version=version,
        values=values,
        sub="gplg_named",
    )
    await plugin_entitlements.store_statement(
        guild_id, SERVICE_UID, statement=statement, version=version, values=values
    )
    return statement


@pytest.fixture(autouse=True)
def shipped_root(monkeypatch):
    monkeypatch.setattr(tuf_registry, "configured_root_is_builtin", lambda: True)


@pytest.fixture
async def registered(session: AsyncSession):
    await create_plugin_service_registration(
        session,
        public_id=SERVICE_ID,
        base_url="https://paidco.example.test",
        listing_uid=SERVICE_UID,
    )


@pytest.fixture
async def entitled(session: AsyncSession, registered):
    return await create_listing_with_terms(
        session,
        uid=SERVICE_UID,
        public_id=SERVICE_ID,
        access="entitled",
        name="PaidCo",
        definition=_definition(),
    )


@pytest.fixture
def billing(monkeypatch):
    """Billing configured, with its answers scripted; ``sent`` records every
    request this deployment makes to it."""

    class Billing:
        sent: ClassVar[list[tuple[str, dict]]] = []
        answer: dict | None = None
        status: int = 200
        delay: float = 0.0

    configure_outbound(monkeypatch, BILLING)
    monkeypatch.setattr(config_module.settings, "BILLING_URL", PORTAL)
    Billing.sent = []
    Billing.answer = None
    Billing.status = 200
    Billing.delay = 0.0

    async def answer(request: httpx2.Request) -> httpx2.Response:
        Billing.sent.append((str(request.url), json.loads(request.content)))
        if Billing.delay:
            await asyncio.sleep(Billing.delay)
        if Billing.answer is None:
            return httpx2.Response(204)
        return httpx2.Response(Billing.status, json=Billing.answer)

    real = httpx2.AsyncClient

    def client(**kwargs):
        # A real client on a mock transport, so a streamed read is answered
        # the same as a plain one.
        return real(**kwargs, transport=httpx2.MockTransport(answer))

    monkeypatch.setattr(billing_ping.httpx2, "AsyncClient", client)
    return Billing


@pytest.fixture
def hooks(monkeypatch) -> list[tuple[str, dict]]:
    delivered: list[tuple[str, dict]] = []

    async def call_hook(name, *, body, **_kwargs):
        if name == plugin_entitlements.ENTITLEMENT_HOOK:
            delivered.append((name, dict(body)))

    monkeypatch.setattr(flows, "call_hook", call_hook)
    return delivered


async def _settle() -> None:
    # A step started by a commit may start a ping of its own.
    for _ in range(3):
        await post_commit.settle_all()
    # And every hook the commits wrote, sent by the timers they armed.
    await sweep_timers.process_due_timers(outward=True)


async def _install(client: AsyncClient, actor):
    response = await client.post(
        actor.g("/plugins/"), headers=actor.headers, json={"listing_uid": SERVICE_UID}
    )
    await _settle()
    return response


async def _seat(acting_user):
    return await acting_user(guild_role=CommunityRole.superadmin)


async def _page(client: AsyncClient, a, locale: str = "de"):
    return await client.get(
        a.g(f"/marketplace/listings/by-uid/{SERVICE_UID}"),
        headers=a.headers,
        params={"locale": locale},
    )


async def _notice(client: AsyncClient, a, plugin_id: int, locale: str = "de"):
    return await client.get(
        a.g(f"/plugins/{plugin_id}/uninstall-notice"),
        headers=a.headers,
        params={"locale": locale},
    )


_OFFER = {
    "charge": "subscription",
    "way": "buy",
    "upgrade": False,
    "lines": [{"id": "paidco-small", "name": "Klein", "display": "12 $/Monat"}],
}
ACTION_URL = f"{PORTAL}/manage?app={SERVICE_UID}"


async def test_an_entitled_listing_installs_only_on_an_active_statement(
    client: AsyncClient, acting_user, entitled, billing, hooks, monkeypatch
):
    """Under the shipped root an ``entitled`` listing installs only on an
    active statement; a statement without ``active`` counts as active. A full
    term shows as a request and asks billing for no offer. The install's page
    reads the statement held for it, and an ended plan gets the offer again.
    Under another root the install is not gated and billing is not called."""
    monkeypatch.setattr(tuf_registry, "configured_root_is_builtin", lambda: False)
    invalidate_registrations()
    elsewhere = await _seat(acting_user)
    response = await _install(client, elsewhere)
    assert response.status_code == 201, response.text
    assert billing.sent == []
    monkeypatch.setattr(tuf_registry, "configured_root_is_builtin", lambda: True)
    invalidate_registrations()

    a = await _seat(acting_user)
    response = await _install(client, a)
    assert response.status_code == 409
    assert response.json()["detail"] == GuildPluginMessages.ENTITLEMENT_REQUIRED
    await _hold(a.guild.id, {"active": False})
    response = await _install(client, a)
    assert response.status_code == 409
    assert response.json()["detail"] == GuildPluginMessages.ENTITLEMENT_REQUIRED

    await _hold(a.guild.id, {"active": False, "reason": "term_full"}, version=2)
    billing.sent = []
    billing.answer = _OFFER
    detail = await _page(client, a)
    browse = await client.get(
        a.g("/marketplace/listings"), headers=a.headers, params={"kind": "plugin"}
    )
    assert billing.sent == []
    billing.answer = None
    term_full = {"reason": "term_full", "action_url": None, "offer": None}
    assert detail.status_code == 200, detail.text
    assert detail.json()["unavailable"] == term_full
    assert [
        item["unavailable"]
        for item in browse.json()["items"]
        if item["uid"] == SERVICE_UID
    ] == [term_full]
    assert (await _install(client, a)).status_code == 409

    statement = await _hold(a.guild.id, {"active": True}, version=3)
    billing.sent = []
    billing.answer = _OFFER
    detail = await _page(client, a)
    assert detail.json()["unavailable"] is None
    assert billing.sent == []
    billing.answer = None
    installed = await _install(client, a)
    assert installed.status_code == 201, installed.text
    # The statement already held is handed to the plug-in it was for.
    assert hooks == [("entitlement", {"statement": statement})]

    page = a.g(f"/plugins/{installed.json()['id']}")
    working = await client.get(page, headers=a.headers)
    assert working.json()["entitlement"] == {
        "active": True,
        "reason": None,
        "action_url": None,
    }
    await _hold(a.guild.id, {"active": False, "reason": "term_full"}, version=4)
    full = await client.get(page, headers=a.headers)
    assert full.json()["entitlement"] == {
        "active": False,
        "reason": "term_full",
        "action_url": None,
    }

    await _hold(a.guild.id, {"active": False}, version=5)
    billing.sent = []
    billing.answer = _OFFER
    listing_page = await _page(client, a)
    ended = await client.get(page, headers=a.headers)
    assert listing_page.json()["unavailable"]["offer"] == _OFFER
    assert [url for url, _body in billing.sent] == [f"{BILLING}/api/v1/plugin-offer"]
    assert ended.json()["entitlement"] == {
        "active": False,
        "reason": None,
        "action_url": ACTION_URL,
    }

    b = await _seat(acting_user)
    await _hold(b.guild.id, {"owned": ["pack-1"]})
    response = await _install(client, b)
    assert response.status_code == 201, response.text


async def test_the_listing_page_shows_billings_offer_for_a_listing_not_held(
    client: AsyncClient, acting_user, entitled, billing, monkeypatch
):
    """The page asks billing for an offer in the request's locale and shows it
    as given, or none when billing answers nothing or does not sell the
    listing; the shelf asks billing nothing. Without billing there is no offer
    and no action URL. A locale that is not one is 422."""
    a = await _seat(acting_user)
    ref = await billing_guild_ref(a.guild.id)
    expected = {"reason": "entitlement_required", "action_url": ACTION_URL}

    response = await _page(client, a)
    assert response.status_code == 200, response.text
    assert response.json()["unavailable"] == {**expected, "offer": None}

    billing.sent = []
    billing.answer = _OFFER
    browse = await client.get(
        a.g("/marketplace/listings"), headers=a.headers, params={"kind": "plugin"}
    )
    [card] = [i for i in browse.json()["items"] if i["uid"] == SERVICE_UID]
    assert card["unavailable"] == {**expected, "offer": None}
    assert billing.sent == []

    response = await _page(client, a)
    assert response.status_code == 200, response.text
    assert response.json()["unavailable"] == {**expected, "offer": _OFFER}
    [(url, body)] = billing.sent
    assert url == f"{BILLING}/api/v1/plugin-offer"
    assert body == {"community_ref": ref, "listing_uid": SERVICE_UID, "locale": "de"}

    billing.sent = []
    billing.answer = {**_OFFER, "way": "none", "upgrade": True}
    response = await client.get(
        a.g(f"/marketplace/listings/{SERVICE_ID}"),
        headers=a.headers,
        params={"locale": "fr"},
    )
    assert response.status_code == 200, response.text
    offer = response.json()["unavailable"]["offer"]
    assert (offer["way"], offer["upgrade"]) == ("none", True)
    [(_url, body)] = billing.sent
    assert body["locale"] == "fr"

    billing.status = 404
    billing.answer = {"detail": "OFFER_UNKNOWN_LISTING"}
    response = await _page(client, a)
    assert response.status_code == 200, response.text
    assert response.json()["unavailable"] == {**expected, "offer": None}

    assert (await _page(client, a, locale="de; drop")).status_code == 422

    monkeypatch.setattr(config_module.settings, "BILLING_SERVICE_URL", None)
    monkeypatch.setattr(config_module.settings, "BILLING_URL", None)
    response = await _page(client, a)
    assert response.status_code == 200, response.text
    assert response.json()["unavailable"] == {
        "reason": "entitlement_required",
        "action_url": None,
        "offer": None,
    }


async def test_installing_and_removing_tell_billing(
    client: AsyncClient, session: AsyncSession, acting_user, entitled, hooks
):
    """Billing reads installs, statuses and uninstalls from its change log."""
    a = await _seat(acting_user)
    await _hold(a.guild.id, {"active": True})
    ref = await billing_guild_ref(a.guild.id)

    async with billing_manages_plans(session):
        installed = await _install(client, a)
        # The install index follows the installs on its sweep.
        await sweep_timers.process_due_timers()
        removed = await client.delete(
            a.g(f"/plugins/{installed.json()['id']}"), headers=a.headers
        )
        await _settle()
        await sweep_timers.process_due_timers()
        assert removed.status_code == 204, removed.text
        served, _cursor = await served_changes()

    assert [
        (c["kind"], c["community_ref"], c["listing_uid"])
        for c in served
        if c["kind"].startswith("plugin.")
    ] == [
        ("plugin.installed", ref, SERVICE_UID),
        ("plugin.uninstalled", ref, SERVICE_UID),
    ]


async def test_a_listing_without_terms_is_logged_and_has_no_notice(
    client: AsyncClient, acting_user, session: AsyncSession, registered, billing
):
    """A listing without terms is in billing's change log like any other, and
    its removal notice is unmanaged, with nothing asked of billing."""
    await create_marketplace_listing(
        session,
        uid=SERVICE_UID,
        public_id=SERVICE_ID,
        kind="plugin",
        definition=_definition(),
    )
    a = await _seat(acting_user)
    ref = await billing_guild_ref(a.guild.id)

    async with billing_manages_plans(session):
        installed = await _install(client, a)
        assert installed.status_code == 201, installed.text
        install_id = installed.json()["id"]
        notice = await _notice(client, a, install_id)
        assert notice.json() == {"managed": False, "message": None, "action_url": None}
        assert billing.sent == []
        await sweep_timers.process_due_timers()
        await set_install_state(session, a.guild.id, install_id, status="on_hold")
        await set_install_state(session, a.guild.id, install_id, status="active")
        await client.delete(a.g(f"/plugins/{install_id}"), headers=a.headers)
        await _settle()
        await sweep_timers.process_due_timers()
        served, _cursor = await served_changes()

    assert [
        (c["kind"], c["community_ref"], c["listing_uid"], c.get("status"))
        for c in served
        if c["kind"].startswith("plugin.")
    ] == [
        ("plugin.installed", ref, SERVICE_UID, None),
        ("plugin.status", ref, SERVICE_UID, "on_hold"),
        ("plugin.status", ref, SERVICE_UID, "active"),
        ("plugin.uninstalled", ref, SERVICE_UID, None),
    ]


async def test_the_uninstall_notice_shows_billings_words_or_neutral_text(
    client: AsyncClient, acting_user, entitled, billing, hooks, monkeypatch
):
    """The seat reads billing's words as given. An unreadable or late answer,
    or no billing, gives neutral text. A member gets 403."""
    a = await _seat(acting_user)
    await _hold(a.guild.id, {"active": True})
    installed = await _install(client, a)
    assert installed.status_code == 201, installed.text
    plugin_id = installed.json()["id"]

    billing.sent = []
    billing.answer = {
        "message": "Die App läuft bis zum 30. November weiter.",
        "action_url": "https://portal.test/apps/x",
    }
    response = await _notice(client, a, plugin_id)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "managed": True,
        "message": "Die App läuft bis zum 30. November weiter.",
        "action_url": "https://portal.test/apps/x",
    }
    [(url, body)] = billing.sent
    assert url == f"{BILLING}/api/v1/plugin-uninstall-notice"
    assert body == {
        "community_ref": await billing_guild_ref(a.guild.id),
        "listing_uid": SERVICE_UID,
        "locale": "de",
    }

    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    assert (await _notice(client, member, plugin_id)).status_code == 403

    billing.answer = {"message": "", "action_url": "javascript:alert(1)"}
    response = await _notice(client, a, plugin_id)
    assert response.json()["message"] is None
    assert response.json()["action_url"].startswith(PORTAL)

    monkeypatch.setattr(billing_ping, "UNINSTALL_NOTICE_SECONDS", 0.05)
    billing.answer = {"message": "Too late to be read."}
    billing.delay = 1.0
    response = await _notice(client, a, plugin_id)
    assert response.status_code == 200
    assert response.json() == {
        "managed": True,
        "message": None,
        "action_url": ACTION_URL,
    }

    monkeypatch.setattr(config_module.settings, "BILLING_SERVICE_URL", None)
    monkeypatch.setattr(config_module.settings, "BILLING_URL", None)
    response = await _notice(client, a, plugin_id)
    assert response.json() == {"managed": True, "message": None, "action_url": None}
