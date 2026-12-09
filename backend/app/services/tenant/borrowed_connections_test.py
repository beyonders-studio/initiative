"""A plug-in using another plug-in's connection, through the routes a browser
and a plug-in use.

The lender makes and keeps its connection; the borrower is sent its account
and token to check, and is handed its token afterwards only while the lender
still holds the grant it checked.
"""

from __future__ import annotations

import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.encryption import SALT_PLUGIN_CONFIG, encrypt_field
from app.core.messages import GuildPluginMessages, PluginChannelMessages
from app.core.plugin_access_token import seal_install_token
from app.models.platform.guild import CommunityRole
from app.models.tenant.guild_plugin import GuildPlugin
from app.services.tenant import plugin_connection_flows, plugin_revocation
from app.services.tenant.plugin_config import GRANT
from app.testing import (
    create_guild_plugin,
    create_plugin_service_registration,
    route_session_to_guild,
    sealed_vendor_values,
)
from app.testing.fake_vendor import FakeVendor

LENDER_ID = "tests.store"
LENDER_UID = "TESTAPP0000031"
BORROWER_ID = "tests.stock"
BORROWER_UID = "TESTAPP0000032"
TOKEN_ROUTE = "/api/v1/plugin-platform/installation/connections/{ref}/token"

VENDOR_VALUES = {"client_id": "client-123", "client_secret": "client-secret-456"}


def _managed(key: str) -> dict:
    return {"key": key, "type": "string", "label": {"en": key}, "managed": True}


#: The store's OAuth connection, which its plug-in lends.
LENT = {
    "id": "store",
    "scope": "static",
    "label": {"en": "Store"},
    "fields": [_managed("domain")],
    "flow": {
        "type": "oauth2",
        "authorize_url": "https://github.test/login/oauth/authorize",
        "token_url": "https://github.test/login/oauth/access_token",
        "client_id": "{vendor.client_id}",
        "client_secret": "{vendor.client_secret}",
        "after_connect": True,
    },
    "lend": True,
}

LENDER = {
    "plugin_kind": "service",
    "service": {"public_id": LENDER_ID, "protocol": 1},
    "features": [],
    "vendor": {
        "fields": [
            {"key": key, "type": "string", "label": {"en": key}}
            for key in VENDOR_VALUES
        ]
    },
    "connections": [LENT],
}

BORROWER = {
    "plugin_kind": "service",
    "service": {
        "public_id": BORROWER_ID,
        "protocol": 1,
        "scopes": [f"plugins:{LENDER_ID}"],
    },
    "features": [],
    "connections": [
        {
            "id": "store",
            "scope": "static",
            "label": {"en": "Store"},
            "fields": [_managed("shop")],
            "after_connect": True,
            "borrow": {"plugin": LENDER_ID, "connection": "store"},
        }
    ],
}


#: What Initiative signs its hook calls with.
PLATFORM_KEY_PEM = (
    ed25519.Ed25519PrivateKey.generate()
    .private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    .decode()
)


@pytest.fixture(autouse=True)
def _signing_key(monkeypatch):
    monkeypatch.setattr(
        settings, "PLUGIN_PLATFORM_SIGNING_PRIVATE_KEY_PEM", PLATFORM_KEY_PEM
    )
    monkeypatch.setattr(settings, "PLUGIN_PLATFORM_SIGNING_KEY_ID", "plugin-platform-1")


@pytest.fixture
def vendor(monkeypatch) -> FakeVendor:
    fake = FakeVendor()
    fake.install(monkeypatch)
    plugin_connection_flows.clear_token_cache()
    monkeypatch.setattr(plugin_revocation, "retry_delays", (0.0, 0.0))
    fake.after_connect_answer = {
        "values": {"shop": "shop-1.example"},
        "account_label": "Shop one",
    }
    return fake


@pytest.fixture(autouse=True)
async def registrations(session: AsyncSession):
    for public_id, uid, host in (
        (LENDER_ID, LENDER_UID, "store"),
        (BORROWER_ID, BORROWER_UID, "stock"),
    ):
        await create_plugin_service_registration(
            session,
            public_id=public_id,
            listing_uid=uid,
            base_url=f"https://{host}.example.test",
            vendor_values=sealed_vendor_values(VENDOR_VALUES),
        )


async def _lender(
    session: AsyncSession, seat, *, connected: bool = True, definition=LENDER
) -> GuildPlugin:
    held = (
        {
            "config": {
                "store": {
                    "domain": "shop-1.example",
                    "expires_at": int(time.time()) + 3600,
                    GRANT: "grant-1",
                }
            },
            "connection_refs": {"store": "gcr_store"},
            "secrets": {
                "store": {
                    "access_token": encrypt_field("tok-lent", SALT_PLUGIN_CONFIG),
                    "refresh_token": encrypt_field("ref-lent", SALT_PLUGIN_CONFIG),
                }
            },
        }
        if connected
        else {}
    )
    return await create_guild_plugin(
        session,
        seat.guild,
        seat.user,
        definition=definition,
        listing_uid=LENDER_UID,
        **held,
    )


async def _borrower(session: AsyncSession, seat, *, allowed: bool = True):
    return await create_guild_plugin(
        session,
        seat.guild,
        seat.user,
        definition=BORROWER,
        listing_uid=BORROWER_UID,
        granted_scopes=[f"plugins:{LENDER_ID}"] if allowed else [],
    )


async def _reload(session: AsyncSession, guild_id: int, plugin_id: int) -> GuildPlugin:
    await route_session_to_guild(session, guild_id)
    session.expunge_all()
    return (
        await session.exec(select(GuildPlugin).where(GuildPlugin.id == plugin_id))
    ).one()


async def _hold(session: AsyncSession, guild_id: int, plugin_id: int, **values):
    """The lender's connection holding ``values`` now, beside what it held."""
    lender = await _reload(session, guild_id, plugin_id)
    lender.config = {"store": {**(lender.config or {})["store"], **values}}
    session.add(lender)
    await session.commit()


async def _lend_another_account(session: AsyncSession, guild_id: int, plugin_id: int):
    """The lender's connection made again, with another store."""
    await _hold(
        session, guild_id, plugin_id, domain="shop-2.example", **{GRANT: "grant-2"}
    )


def _install_headers(guild, plugin) -> dict[str, str]:
    token, _ = seal_install_token(
        guild_id=guild.id,
        install_id=plugin.id,
        client_id=BORROWER_ID,
        scopes=frozenset(),
        initiative_id=None,
        user_id=None,
        purpose=None,
    )
    return {"Authorization": f"Bearer {token}"}


async def _connection(client: AsyncClient, seat, plugin) -> dict:
    response = await client.get(seat.g(f"/plugins/{plugin.id}"), headers=seat.headers)
    assert response.status_code == 200, response.text
    [connection] = response.json()["connections"]
    return connection


async def test_a_borrowed_connection_acts_with_the_lent_account_only(
    client: AsyncClient, acting_user, session: AsyncSession, vendor
):
    """Connecting sends the borrower the lent account's values and token, and
    stores what it answers. Its token is then the lender's, until the lender
    holds another account: refused, until the seat connects it again."""
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    lender = await _lender(session, seat)
    borrower = await _borrower(session, seat)

    connection = await _connection(client, seat, borrower)
    assert connection["borrow"] == {
        "plugin": LENDER_ID,
        "name": LENDER_ID,
        "connection": "store",
        "install_id": lender.id,
        "listing_uid": LENDER_UID,
        "state": "ready",
    }
    assert connection["satisfied"] is False

    borrow = seat.g(f"/plugins/{borrower.id}/connections/store/borrow")
    response = await client.post(borrow, headers=seat.headers)

    assert response.status_code == 200, response.text
    [connection] = response.json()["connections"]
    assert connection["satisfied"] is True
    assert connection["account_label"] == "Shop one"
    assert connection["values"] == {"shop": "shop-1.example"}
    [(name, call, _)] = vendor.hooks
    assert name == "after_connect"
    assert call["connection"] == "store"
    assert call["access_token"] == "tok-lent"
    assert call["values"] == {"domain": "shop-1.example"}

    stored = await _reload(session, seat.guild.id, borrower.id)
    token_route = TOKEN_ROUTE.format(ref=(stored.connection_refs or {})["store"])
    headers = _install_headers(seat.guild, borrower)
    token = await client.post(token_route, headers=headers)
    assert token.status_code == 200, token.text
    assert token.json()["access_token"] == "tok-lent"

    await _lend_another_account(session, seat.guild.id, lender.id)

    refused = await client.post(token_route, headers=headers)
    assert refused.status_code == 409
    assert refused.json()["detail"] == PluginChannelMessages.CONNECTION_NOT_LENT
    assert (await _connection(client, seat, borrower))["borrow"]["state"] == "changed"

    vendor.after_connect_answer = {"values": {"shop": "shop-2.example"}}
    response = await client.post(borrow, headers=seat.headers)
    assert response.status_code == 200, response.text
    assert call_values(vendor) == {"domain": "shop-2.example"}
    token = await client.post(token_route, headers=headers)
    assert token.status_code == 200, token.text


def call_values(vendor: FakeVendor) -> dict:
    return vendor.hooks[-1][1]["values"]


async def test_a_lender_connected_again_is_checked_again(
    client: AsyncClient, acting_user, session: AsyncSession, vendor, monkeypatch
):
    """A lender whose token is renewed still lends. One connected again, even
    to the same account with the same values, or connected again while its
    token was read, lends only once the seat connects the borrower again."""
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    lender = await _lender(session, seat)
    borrower = await _borrower(session, seat)
    borrow = seat.g(f"/plugins/{borrower.id}/connections/store/borrow")
    assert (await client.post(borrow, headers=seat.headers)).status_code == 200
    stored = await _reload(session, seat.guild.id, borrower.id)
    token_route = TOKEN_ROUTE.format(ref=(stored.connection_refs or {})["store"])
    headers = _install_headers(seat.guild, borrower)

    await _hold(session, seat.guild.id, lender.id, expires_at=int(time.time()) - 10)
    renewed = await client.post(token_route, headers=headers)
    assert renewed.status_code == 200, renewed.text
    assert (vendor.refreshes, renewed.json()["access_token"]) == (1, "gho_access_1")
    held = await _reload(session, seat.guild.id, lender.id)
    assert (held.config or {})["store"][GRANT] == "grant-1"

    await _hold(session, seat.guild.id, lender.id, **{GRANT: "grant-2"})
    refused = await client.post(token_route, headers=headers)
    assert refused.status_code == 409
    assert (await _connection(client, seat, borrower))["borrow"]["state"] == "changed"

    assert (await client.post(borrow, headers=seat.headers)).status_code == 200
    assert (await client.post(token_route, headers=headers)).status_code == 200
    read = plugin_connection_flows.community_token_held

    async def connected_meanwhile(session: AsyncSession, **kwargs):
        plugin = kwargs["plugin"]
        plugin.config = {"store": {**plugin.config["store"], GRANT: "grant-3"}}
        session.add(plugin)
        await session.commit()
        return await read(session, **kwargs)

    monkeypatch.setattr(
        plugin_connection_flows, "community_token_held", connected_meanwhile
    )
    raced = await client.post(token_route, headers=headers)
    assert raced.status_code == 409
    assert raced.json()["detail"] == PluginChannelMessages.CONNECTION_NOT_LENT


async def test_a_borrowed_connection_waits_on_its_lender(
    client: AsyncClient, acting_user, session: AsyncSession, vendor
):
    """Not installed, a version that does not lend, not allowed to be called,
    or not connected: the read says which, and connecting is refused without
    asking the borrower. Only the seat connects it, and a refusal stores
    nothing."""
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    borrower = await _borrower(session, seat, allowed=False)
    borrow = seat.g(f"/plugins/{borrower.id}/connections/store/borrow")

    async def state() -> str:
        return (await _connection(client, seat, borrower))["borrow"]["state"]

    assert await state() == "not_installed"
    lender = await _lender(
        session,
        seat,
        connected=False,
        definition={**LENDER, "connections": [{**LENT, "lend": False}]},
    )
    assert await state() == "not_lent"
    lender = await _reload(session, seat.guild.id, lender.id)
    lender.definition = LENDER
    session.add(lender)
    await session.commit()
    assert await state() == "not_allowed"

    stored = await _reload(session, seat.guild.id, borrower.id)
    stored.granted_scopes = [f"plugins:{LENDER_ID}"]
    session.add(stored)
    await session.commit()
    assert await state() == "not_connected"

    response = await client.post(borrow, headers=seat.headers)
    assert response.status_code == 409
    assert response.json()["detail"] == GuildPluginMessages.CONNECTION_NOT_LENT
    assert vendor.hooks == []

    await session.delete(await _reload(session, seat.guild.id, lender.id))
    await session.commit()
    await _lender(session, seat)
    member = await acting_user(guild_role=CommunityRole.member, guild=seat.guild)
    refused = await client.post(
        member.g(f"/plugins/{borrower.id}/connections/store/borrow"),
        headers=member.headers,
    )
    assert refused.status_code == 403

    vendor.after_connect_answer = {"refuse": True, "message": {"en": "Wrong store."}}
    response = await client.post(borrow, headers=seat.headers)
    assert response.status_code == 422
    assert response.json()["detail"] == GuildPluginMessages.CONNECTION_REFUSED
    connection = await _connection(client, seat, borrower)
    assert connection["satisfied"] is False
    assert connection["borrow"]["state"] == "ready"
