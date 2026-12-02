"""An installed plug-in's entitlement statement and its community's credits.

* ``GET /installation/entitlement`` answers the signed statement held for
  the install's community and listing, exactly as the issuer sent it, or 404
  ``NO_ENTITLEMENT``;
* ``GET /installation/credits`` answers where the community's credits stand,
  whether the install's statement is active, and the listing's rates;
* ``POST /installation/credits/spends`` records work done at the listing's
  rates, exact to a tenth and once per key, and answers the community's status
  and the statement as the read does; it refuses a listing that may not spend
  (403 ``CREDITS_NOT_ALLOWED``), a meter its terms don't rate (403
  ``METER_NOT_ALLOWED``) and a malformed spend, or one past the most units a
  meter may count (422).
"""

from __future__ import annotations

import pytest
from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import PluginChannelMessages
from app.services.marketplace import plugin_entitlements, tuf_registry
from app.testing import (
    billing_boundary,
    billing_guild_ref,
    create_listing_with_terms,
    entitlement_statement,
)
from app.testing.plugin_clients import CLIENT, install_headers, install_plugin

BASE = "/api/v1/plugin-platform/installation"
#: The install's listing, as the catalog spells a uid.
LISTING = "TKNCMETER00001"


@pytest.fixture
def shipped_root(monkeypatch):
    monkeypatch.setattr(tuf_registry, "configured_root_is_builtin", lambda: True)


async def _installed(session, acting_user, role_session):
    return await install_plugin(
        session, acting_user, role_session, granted=[], listing_uid=LISTING
    )


def _headers(installed):
    return install_headers(installed, [], client_id=CLIENT)


async def test_the_statement_held_is_answered(
    client: AsyncClient, session: AsyncSession, acting_user, role_session, shipped_root
):
    installed = await _installed(session, acting_user, role_session)
    await create_listing_with_terms(
        session, uid=LISTING, public_id=CLIENT, access="entitled"
    )
    values = {"active": True, "plan": "pro"}
    statement = entitlement_statement(
        community_ref=await billing_guild_ref(installed.guild.id),
        listing_uid=LISTING,
        version=7,
        values=values,
        sub="gplg_named",
    )
    await plugin_entitlements.store_statement(
        installed.guild.id, LISTING, statement=statement, version=7, values=values
    )

    response = await client.get(f"{BASE}/entitlement", headers=_headers(installed))

    assert response.status_code == 200, response.text
    assert response.json() == {"statement": statement}


async def test_a_statement_naming_no_community_is_not_handed_on(
    client: AsyncClient, session: AsyncSession, acting_user, role_session, shipped_root
):
    installed = await _installed(session, acting_user, role_session)
    await create_listing_with_terms(
        session, uid=LISTING, public_id=CLIENT, access="entitled"
    )
    values = {"active": True}
    statement = entitlement_statement(
        community_ref=await billing_guild_ref(installed.guild.id),
        listing_uid=LISTING,
        version=7,
        values=values,
    )
    await plugin_entitlements.store_statement(
        installed.guild.id, LISTING, statement=statement, version=7, values=values
    )

    response = await client.get(f"{BASE}/entitlement", headers=_headers(installed))

    assert response.status_code == 404, response.text


async def test_no_statement_is_404(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    installed = await _installed(session, acting_user, role_session)

    response = await client.get(f"{BASE}/entitlement", headers=_headers(installed))

    assert response.status_code == 404
    assert response.json()["detail"] == PluginChannelMessages.NO_ENTITLEMENT


async def test_entitlement_needs_an_installation_token(client: AsyncClient):
    response = await client.get(f"{BASE}/entitlement")

    assert response.status_code == 401


#: The listing's rates: credits per unit of each meter.
RATES = {"step": 1, "call": 2.5}


async def _spender(session, acting_user, role_session, *, mandatory=True):
    installed = await _installed(session, acting_user, role_session)
    await create_listing_with_terms(
        session,
        uid=LISTING,
        public_id=CLIENT,
        access="open" if mandatory else "entitled",
        mandatory=mandatory,
        meters=RATES if mandatory else None,
    )
    return installed


async def _allowance(session, guild_id: int, allowance, extras: int = 0) -> None:
    await session.exec(
        text(
            "UPDATE guild_administration SET credit_allowance = :a,"
            " extra_credits = :e WHERE guild_id = :g"
        ),
        params={"a": allowance, "e": extras, "g": guild_id},
    )
    await session.commit()


async def _spend(client, installed, key="spend-1", **units):
    return await client.post(
        f"{BASE}/credits/spends",
        json={"key": key, "units": units or {"step": 1}},
        headers=_headers(installed),
    )


async def test_the_pool_and_the_rates_are_answered(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    shipped_root,
    monkeypatch,
):
    billing_boundary.configure(monkeypatch, managed=True)
    installed = await _spender(session, acting_user, role_session)
    await _allowance(session, installed.guild.id, 100, extras=20)
    values = {"active": False}
    await plugin_entitlements.store_statement(
        installed.guild.id, LISTING, statement="s", version=1, values=values
    )

    response = await client.get(f"{BASE}/credits", headers=_headers(installed))
    spent = await _spend(client, installed, call=1)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "active",
        "statement_active": False,
        "allowance": 100,
        "used": 0,
        "extras_left": 20,
        "remaining": 120,
        "rates": {"step": 1.0, "call": 2.5},
    }
    # The spend answers the status and the statement as the read does.
    assert spent.json() == {
        "credits": 2.5,
        "from_allowance": 2.5,
        "from_extras": 0,
        "uncovered": 0,
        "remaining": 117.5,
        "status": "active",
        "statement_active": False,
    }


async def test_a_spend_is_priced_drawn_and_kept_once(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    shipped_root,
    monkeypatch,
):
    billing_boundary.configure(monkeypatch, managed=True)
    installed = await _spender(session, acting_user, role_session)
    await _allowance(session, installed.guild.id, 4, extras=1)

    # One step and one call come to exactly 3.5 credits.
    first = await _spend(client, installed, step=1, call=1)
    again = await _spend(client, installed, step=9)
    over = await _spend(client, installed, key="spend-2", call=1)

    standing = {"status": "active", "statement_active": True}
    assert first.status_code == 200, first.text
    assert first.json() == {
        "credits": 3.5,
        "from_allowance": 3.5,
        "from_extras": 0,
        "uncovered": 0,
        "remaining": 1.5,
        **standing,
    }
    assert again.json() == first.json()
    assert over.json() == {
        "credits": 2.5,
        "from_allowance": 0.5,
        "from_extras": 1,
        "uncovered": 1,
        "remaining": 0,
        **standing,
    }
    pool = (await client.get(f"{BASE}/credits", headers=_headers(installed))).json()
    assert (pool["used"], pool["extras_left"]) == (4, 0)


async def test_without_billing_nothing_is_recorded(
    client: AsyncClient, session: AsyncSession, acting_user, role_session, shipped_root
):
    installed = await _spender(session, acting_user, role_session)

    spent = await _spend(client, installed, call=2)
    pool = await client.get(f"{BASE}/credits", headers=_headers(installed))

    assert spent.json() == {
        "credits": 5,
        "from_allowance": 0,
        "from_extras": 0,
        "uncovered": 0,
        "remaining": None,
        "status": "active",
        "statement_active": True,
    }
    assert (pool.json()["allowance"], pool.json()["used"]) == (None, 0)


async def test_a_meter_the_terms_do_not_rate_is_refused(
    client: AsyncClient, session: AsyncSession, acting_user, role_session, shipped_root
):
    installed = await _spender(session, acting_user, role_session)

    response = await _spend(client, installed, step=1, seats=1)

    assert response.status_code == 403
    assert response.json()["detail"] == PluginChannelMessages.METER_NOT_ALLOWED


async def test_a_listing_that_is_not_mandatory_may_not_spend(
    client: AsyncClient, session: AsyncSession, acting_user, role_session, shipped_root
):
    installed = await _spender(session, acting_user, role_session, mandatory=False)

    spend = await _spend(client, installed)
    read = await client.get(f"{BASE}/credits", headers=_headers(installed))

    for response in (spend, read):
        assert response.status_code == 403
        assert response.json()["detail"] == PluginChannelMessages.CREDITS_NOT_ALLOWED


async def test_no_listing_may_spend_without_terms(
    client: AsyncClient, session: AsyncSession, acting_user, role_session, monkeypatch
):
    monkeypatch.setattr(tuf_registry, "configured_root_is_builtin", lambda: False)
    installed = await _spender(session, acting_user, role_session)

    response = await _spend(client, installed)

    assert response.status_code == 403
    assert response.json()["detail"] == PluginChannelMessages.CREDITS_NOT_ALLOWED


@pytest.mark.parametrize(
    "body",
    [
        {"key": "", "units": {"step": 1}},
        {"key": "k" * 129, "units": {"step": 1}},
        {"key": "k", "units": {}},
        {"key": "k", "units": {"Step!": 1}},
        {"key": "k", "units": {"step": -1}},
        {"key": "k", "units": {"step": 1.5}},
        {"key": "k", "units": {"step": "3"}},
        {"key": "k", "units": {"step": 1_000_001}},
        {"key": "k", "units": {"step": 1}, "credits": 1},
    ],
)
async def test_a_malformed_spend_is_refused(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    shipped_root,
    body,
):
    installed = await _spender(session, acting_user, role_session)

    response = await client.post(
        f"{BASE}/credits/spends", json=body, headers=_headers(installed)
    )

    assert response.status_code == 422


async def test_credits_need_an_installation_token(client: AsyncClient):
    assert (await client.get(f"{BASE}/credits")).status_code == 401
