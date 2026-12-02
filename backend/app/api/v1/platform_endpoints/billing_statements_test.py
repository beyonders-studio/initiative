"""The statements verb on the billing boundary: ``POST /billing/statements``.

* only a statement signed by billing's statement key is taken, never one
  signed by its boundary key;
* only a listing whose package names terms for it takes a statement, and only
  under the shipped root;
* a higher version replaces the one held, and an equal or lower one changes
  nothing; the answer is the version held;
* a statement that lands is kept and handed, exactly as sent, to the
  installed plug-in as its ``entitlement`` hook, and one for a plug-in not
  installed waits for it;
* a statement without the statement header, the issuer's ``iss`` or every
  claim with its type is refused (``INVALID_STATEMENT``), and each statement
  in a batch is answered on its own;
* a statement is taken only when its ``sub`` is the listing's plug-in's name
  for the community: another name, or none, is refused
  (``STATEMENT_SUBJECT_MISMATCH``) and nothing is stored.
"""

from __future__ import annotations

import base64
import json

import jwt
import pytest
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import BillingMessages
from app.db import post_commit
from app.models.platform.plugin_entitlement import PluginEntitlement
from app.services import sweep_timers
from app.services.marketplace import plugin_entitlements, tuf_registry
from app.services.marketplace.plugin_refs import ensure_plugin_guild_refs
from app.services.tenant import plugin_connection_flows as flows
from app.testing import (
    billing_boundary,
    billing_guild_ref,
    create_guild,
    create_guild_plugin,
    create_listing_with_terms,
    create_marketplace_listing,
    create_plugin_service_registration,
    create_user,
    entitlement_statement,
)

PAID_UID = "PAYDAPP0000001"
PAID_ID = "tests.paid"
OTHER_UID = "PAYDAPP0000002"
OTHER_ID = "tests.other-paid"
UNSPOKEN_UID = "PAYDAPP0000003"
UNSPOKEN_ID = "tests.unspoken"


@pytest.fixture(autouse=True)
def _configure_billing(monkeypatch):
    billing_boundary.configure(monkeypatch)


@pytest.fixture
def shipped_root(monkeypatch):
    """The registry these listings came from verified under the shipped root."""
    monkeypatch.setattr(tuf_registry, "configured_root_is_builtin", lambda: True)


@pytest.fixture
def hooks(monkeypatch) -> list[tuple[str, int, dict]]:
    """Every entitlement hook delivered, as (name, install id, body), once the
    community-hook queue has been drained (:func:`_drained`)."""
    delivered: list[tuple[str, int, dict]] = []

    async def call_hook(name, *, install_id, body, **_kwargs):
        if name == plugin_entitlements.ENTITLEMENT_HOOK:
            delivered.append((name, install_id, dict(body)))

    monkeypatch.setattr(flows, "call_hook", call_hook)
    return delivered


class _Answer:
    """One statement's answer in a batch, shaped like the response it was."""

    def __init__(self, response):
        self.status_code = response.status_code
        self.text = response.text
        self._body = response.json()

    def json(self) -> dict:
        if "results" not in self._body:
            return self._body
        (result,) = self._body["results"]
        return {k: v for k, v in result.items() if k != "community_ref"}


async def _send(client: AsyncClient, payload: dict) -> _Answer:
    response = await billing_boundary.post(
        client, "statements", {"statements": [payload["statement"]]}
    )
    await _drained()
    return _Answer(response)


async def _drained() -> None:
    """Every step a commit started, and every hook it queued, sent."""
    await post_commit.settle_all()
    await sweep_timers.process_due_timers(outward=True)


async def _jws(guild_id: int, *, named: bool = True, **changes) -> str:
    """A statement for ``guild_id`` and the paid listing, ``changes`` applied,
    naming the community as the paid plug-in does unless ``named`` is false."""
    claims = {
        "community_ref": await billing_guild_ref(guild_id),
        "listing_uid": PAID_UID,
        **({"sub": await _named(guild_id)} if named else {}),
        **changes,
    }
    return entitlement_statement(**claims)


async def _statement(
    guild_id: int, *, version: int, values: dict, named: bool = True, **changes
):
    return {
        "statement": await _jws(
            guild_id, version=version, values=values, named=named, **changes
        )
    }


async def _install(session: AsyncSession, guild, user):
    """The paid plug-in installed in ``guild``; its registration is
    :func:`_paid_listing`'s."""
    return await create_guild_plugin(
        session,
        guild,
        user,
        definition={"plugin_kind": "service", "service": {"public_id": PAID_ID}},
        listing_uid=PAID_UID,
    )


async def _held(
    session: AsyncSession, guild_id: int, listing_uid: str = PAID_UID
) -> PluginEntitlement | None:
    session.expunge_all()
    return (
        await session.exec(
            select(PluginEntitlement).where(
                PluginEntitlement.guild_id == guild_id,
                PluginEntitlement.listing_uid == listing_uid,
            )
        )
    ).first()


async def _paid_listing(
    session: AsyncSession, uid: str = PAID_UID, public_id: str = PAID_ID
) -> None:
    """A listing with terms, and the registration speaking for it."""
    await create_listing_with_terms(
        session, uid=uid, public_id=public_id, access="entitled"
    )
    await create_plugin_service_registration(
        session, public_id=public_id, listing_uid=uid
    )


async def _named(guild_id: int, public_id: str = PAID_ID) -> str:
    """The plug-in's name for the community, as ``plugin-refs/read`` gives it."""
    named = await ensure_plugin_guild_refs(
        [(guild_id, public_id)], require_install=False
    )
    return named[(guild_id, public_id)]


async def test_only_terms_under_the_shipped_root_take_a_statement(
    client: AsyncClient, session: AsyncSession, shipped_root, monkeypatch
):
    guild = await create_guild(session)
    await create_marketplace_listing(
        session,
        uid=PAID_UID,
        public_id=PAID_ID,
        kind="plugin",
        definition={"plugin_kind": "service", "service": {"public_id": PAID_ID}},
    )

    response = await _send(
        client, await _statement(guild.id, version=1, values={"active": True})
    )

    assert response.status_code == 200
    assert response.json() == {
        "listing_uid": PAID_UID,
        "error": BillingMessages.LISTING_HAS_NO_TERMS,
    }
    assert await _held(session, guild.id) is None

    # Terms under another root are no terms.
    monkeypatch.setattr(tuf_registry, "configured_root_is_builtin", lambda: False)
    await _paid_listing(session, uid=OTHER_UID, public_id=OTHER_ID)
    response = await _send(
        client,
        await _statement(
            guild.id,
            version=1,
            values={"active": True},
            listing_uid=OTHER_UID,
            sub=await _named(guild.id, OTHER_ID),
        ),
    )

    assert response.json()["error"] == BillingMessages.LISTING_HAS_NO_TERMS
    assert await _held(session, guild.id, OTHER_UID) is None


async def test_versions_only_move_forward_and_each_reaches_the_plugin_once(
    client: AsyncClient, session: AsyncSession, shipped_root, hooks
):
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    await _paid_listing(session)
    plugin = await _install(session, guild, user)
    statement = await _jws(guild.id, version=2, values={"plan": "pro"})

    first = await _send(client, {"statement": statement})
    assert first.status_code == 200, first.text
    assert first.json() == {"listing_uid": PAID_UID, "version": 2}

    # A replay, an older version and the same version again change nothing,
    # and deliver nothing more.
    for payload in (
        {"statement": statement},
        await _statement(guild.id, version=1, values={"plan": "basic"}),
        await _statement(guild.id, version=2, values={"plan": "basic"}),
    ):
        response = await _send(client, payload)
        assert response.status_code == 200
        assert response.json() == {"listing_uid": PAID_UID, "version": 2}
    held = await _held(session, guild.id)
    assert held is not None
    assert (held.version, held.values, held.statement) == (
        2,
        {"plan": "pro"},
        statement,
    )
    assert hooks == [("entitlement", plugin.id, {"statement": statement})]

    newer = await _jws(guild.id, version=3, values={"plan": "team"})
    assert (await _send(client, {"statement": newer})).json()["version"] == 3
    held = await _held(session, guild.id)
    assert held is not None and (held.version, held.values) == (3, {"plan": "team"})
    assert hooks == [
        ("entitlement", plugin.id, {"statement": statement}),
        ("entitlement", plugin.id, {"statement": newer}),
    ]


async def test_a_plugin_installed_later_is_handed_the_statement(
    session: AsyncSession, shipped_root, hooks, client: AsyncClient
):
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    await _paid_listing(session)
    statement = await _jws(guild.id, version=4, values={"active": True})
    await _send(client, {"statement": statement})
    assert hooks == []

    plugin = await _install(session, guild, user)
    assert await plugin_entitlements.deliver_entitlement(guild.id, PAID_UID) is True
    # The same version is not handed to the same install twice.
    assert await plugin_entitlements.deliver_entitlement(guild.id, PAID_UID) is False
    await _drained()

    assert hooks == [("entitlement", plugin.id, {"statement": statement})]


#: Claim and header changes that each make a statement malformed.
MALFORMED = [
    {"header": {"typ": "JWT"}},
    {"header": {"typ": None}},
    {"header": {"alg": "HS256"}},
    {"header": {"alg": "none"}},
    {"iss": "initiative"},
    {"drop": ["iss"]},
    {"drop": ["version"]},
    {"drop": ["values"]},
    {"drop": ["listing_uid"]},
    {"drop": ["community_ref"]},
    {"version": 0},
    {"version": "2"},
    {"version": True},
    {"version": 1.5},
    {"values": []},
    {"community_ref": ""},
    {"listing_uid": 7},
    {"sub": ""},
    {"sub": 7},
]


async def test_a_malformed_or_forged_statement_is_refused(
    client: AsyncClient, session: AsyncSession, shipped_root
):
    """Each statement is answered on its own, so a malformed one leaves its
    neighbours applied. The boundary key signs requests, never entitlements: a
    statement it signed is refused however well formed."""
    guild = await create_guild(session)
    await _paid_listing(session)

    for body in ({}, {"statements": []}, {"statements": ["x"], "version": 2}):
        response = await billing_boundary.post(client, "statements", body)
        assert response.status_code == 422, body
        assert response.json()["detail"] == BillingMessages.INVALID_PAYLOAD

    good = await _jws(guild.id, version=1, values={"active": True})
    _header, claims, _signature = good.split(".")
    forged = jwt.encode(
        json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4))),
        billing_boundary.PRIVATE_PEM,
        algorithm="EdDSA",
        headers={"typ": "initiative-entitlement+jwt", "kid": "test-statement-key"},
    )
    refused = {
        **{
            json.dumps(change): await _jws(
                guild.id, **{"version": 1, "values": {}, **change}
            )
            for change in MALFORMED
        },
        **{case: case for case in ("not-a-jws", "a.b", "a.b.c.d", "!!.!!.!!")},
        "cut-signature": good[:-8],
        "boundary-key": forged,
    }
    for case, statement in refused.items():
        response = await _send(client, {"statement": statement})
        assert response.status_code == 200, case
        assert response.json() == {"error": BillingMessages.INVALID_STATEMENT}, case

    unknown = await _send(
        client,
        {
            "statement": entitlement_statement(
                community_ref="gbil_nobody",
                listing_uid=PAID_UID,
                version=1,
                values={},
            )
        },
    )
    assert unknown.json() == {
        "listing_uid": PAID_UID,
        "error": BillingMessages.COMMUNITY_NOT_FOUND,
    }
    assert await _held(session, guild.id) is None

    response = await billing_boundary.post(
        client, "statements", {"statements": [1, good]}
    )
    await _drained()

    assert response.status_code == 200
    first, second = response.json()["results"]
    assert first["error"] == BillingMessages.INVALID_STATEMENT
    assert second["version"] == 1
    assert await _held(session, guild.id) is not None


async def test_a_statement_naming_another_community_is_refused(
    client: AsyncClient, session: AsyncSession, shipped_root, hooks
):
    """No name, another community's name for the plug-in, the community's
    name for another plug-in, and a name nobody was given are all refused, and
    none replaces what is held; nor is any name taken for a listing no
    registration speaks for."""
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    elsewhere = await create_guild(session)
    await _paid_listing(session)
    await _paid_listing(session, uid=OTHER_UID, public_id=OTHER_ID)
    await create_listing_with_terms(
        session, uid=UNSPOKEN_UID, public_id=UNSPOKEN_ID, access="entitled"
    )
    await _install(session, guild, user)
    first = await _jws(guild.id, version=1, values={"active": True})
    await _send(client, {"statement": first})
    hooks.clear()

    later = {"version": 2, "values": {"active": False}}
    for payload in (
        await _statement(guild.id, **later, named=False),
        await _statement(guild.id, **later, sub=await _named(elsewhere.id)),
        await _statement(guild.id, **later, sub=await _named(guild.id, OTHER_ID)),
        await _statement(guild.id, **later, sub="gplg_nobody"),
    ):
        response = await _send(client, payload)
        assert response.json() == {
            "listing_uid": PAID_UID,
            "error": BillingMessages.STATEMENT_SUBJECT_MISMATCH,
        }

    held = await _held(session, guild.id)
    assert held is not None and (held.version, held.statement) == (1, first)
    assert hooks == []

    unspoken = await _send(
        client,
        await _statement(
            guild.id,
            version=1,
            values={},
            listing_uid=UNSPOKEN_UID,
            sub="gplg_anything",
        ),
    )
    assert unspoken.json()["error"] == BillingMessages.STATEMENT_SUBJECT_MISMATCH
    assert await _held(session, guild.id, UNSPOKEN_UID) is None


async def test_a_held_statement_naming_no_community_is_not_delivered(
    session: AsyncSession, shipped_root, hooks
):
    """A statement held from before statements named the plug-in's community
    still counts for this deployment's gate, but is never handed on."""
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    await _paid_listing(session)
    await _install(session, guild, user)
    values = {"active": True}
    await plugin_entitlements.store_statement(
        guild.id,
        PAID_UID,
        statement=await _jws(guild.id, version=1, values=values, named=False),
        version=1,
        values=values,
    )

    assert await plugin_entitlements.deliver_entitlement(guild.id, PAID_UID) is False
    await _drained()
    assert hooks == []
    held = await plugin_entitlements.read_statement(guild.id, PAID_UID)
    assert held is not None and plugin_entitlements.statement_active(held.values)
