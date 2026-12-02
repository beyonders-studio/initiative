"""The plug-in references verb on the billing boundary: ``POST /billing/plugin-refs/read``.

* each item names a community by billing's reference and a listing, and is
  answered with the ``community_ref`` that listing's plug-in is handed in
  that community: the one every token for it there carries;
* a community the plug-in is not installed in yet is named on first ask, and
  an install made later is handed the same name;
* a name already given is answered as it stands, and is never another
  community's or another plug-in's;
* an unknown community, a listing that takes no statements, a listing no
  registration speaks for, or a community being purged is answered with an
  error beside the other items.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import BillingMessages
from app.models.platform.guild import Guild
from app.services.marketplace import tuf_registry
from app.services.marketplace.plugin_refs import (
    ensure_plugin_guild_ref,
    existing_plugin_guild_ref,
)
from app.testing import (
    billing_boundary,
    billing_guild_ref,
    create_guild,
    create_guild_plugin,
    create_listing_with_terms,
    create_marketplace_listing,
    create_plugin_service_registration,
    create_user,
)

PAID_UID = "PAYDAPP0000001"
PAID_ID = "tests.paid"
OTHER_UID = "PAYDAPP0000002"
OTHER_ID = "tests.other-paid"


@pytest.fixture(autouse=True)
def _configure_billing(monkeypatch):
    billing_boundary.configure(monkeypatch)


@pytest.fixture(autouse=True)
def _shipped_root(monkeypatch):
    """The registry these listings came from verified under the shipped root."""
    monkeypatch.setattr(tuf_registry, "configured_root_is_builtin", lambda: True)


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


async def _read(client: AsyncClient, *items) -> list[dict]:
    response = await billing_boundary.post(
        client, "plugin-refs/read", {"items": list(items)}
    )
    assert response.status_code == 200, response.text
    return response.json()["results"]


async def _item(guild_id: int, listing_uid: str = PAID_UID) -> dict[str, str]:
    return {
        "community_ref": await billing_guild_ref(guild_id),
        "listing_uid": listing_uid,
    }


async def test_a_community_is_named_before_the_install_and_the_install_keeps_it(
    client: AsyncClient, session: AsyncSession
):
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    guild_id = guild.id
    await _paid_listing(session)
    item = await _item(guild_id)

    (first,) = await _read(client, item)
    (again,) = await _read(client, item)

    named = first["plugin_community_ref"]
    assert first == {**item, "plugin_community_ref": named}
    assert again == first
    assert named != item["community_ref"]

    # The plug-in installed later: what its tokens carry is the name billing
    # was given.
    await create_guild_plugin(
        session,
        guild,
        user,
        definition={"plugin_kind": "service", "service": {"public_id": PAID_ID}},
        listing_uid=PAID_UID,
    )
    assert await ensure_plugin_guild_ref(guild_id=guild_id, public_id=PAID_ID) == named


async def test_an_installed_plugins_name_is_the_one_its_tokens_carry(
    client: AsyncClient, session: AsyncSession
):
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    guild_id = guild.id
    await _paid_listing(session)
    await create_guild_plugin(
        session,
        guild,
        user,
        definition={"plugin_kind": "service", "service": {"public_id": PAID_ID}},
        listing_uid=PAID_UID,
    )
    carried = await ensure_plugin_guild_ref(guild_id=guild_id, public_id=PAID_ID)

    (answer,) = await _read(client, await _item(guild_id))

    assert answer["plugin_community_ref"] == carried


async def test_each_plugin_and_community_has_a_name_of_its_own(
    client: AsyncClient, session: AsyncSession
):
    first_guild = (await create_guild(session)).id
    second_guild = (await create_guild(session)).id
    await _paid_listing(session)
    await _paid_listing(session, uid=OTHER_UID, public_id=OTHER_ID)

    answers = await _read(
        client,
        await _item(first_guild),
        await _item(second_guild),
        await _item(first_guild, OTHER_UID),
    )

    names = [answer["plugin_community_ref"] for answer in answers]
    assert len(set(names)) == 3
    assert names[2] == await existing_plugin_guild_ref(
        guild_id=first_guild, public_id=OTHER_ID
    )


async def test_each_item_is_answered_on_its_own(
    client: AsyncClient, session: AsyncSession
):
    guild_id = (await create_guild(session)).id
    await _paid_listing(session)
    # Terms, and no registration speaking for the listing.
    await create_listing_with_terms(
        session, uid=OTHER_UID, public_id=OTHER_ID, access="entitled"
    )
    # A registration, and no terms.
    await create_marketplace_listing(
        session,
        uid="FREEAPP0000001",
        public_id="tests.free",
        kind="plugin",
        definition={"plugin_kind": "service", "service": {"public_id": "tests.free"}},
    )
    await create_plugin_service_registration(
        session, public_id="tests.free", listing_uid="FREEAPP0000001"
    )
    good = await _item(guild_id)

    answers = await _read(
        client,
        {"community_ref": good["community_ref"]},
        1,
        {"community_ref": "gbil_nobody", "listing_uid": PAID_UID},
        await _item(guild_id, OTHER_UID),
        await _item(guild_id, "FREEAPP0000001"),
        {**good, "extra": True},
        good,
    )

    assert [answer.get("error") for answer in answers] == [
        BillingMessages.INVALID_PAYLOAD,
        BillingMessages.INVALID_PAYLOAD,
        BillingMessages.COMMUNITY_NOT_FOUND,
        BillingMessages.LISTING_UNKNOWN,
        BillingMessages.LISTING_HAS_NO_TERMS,
        BillingMessages.INVALID_PAYLOAD,
        None,
    ]
    assert answers[0] == {
        "community_ref": good["community_ref"],
        "listing_uid": None,
        "error": BillingMessages.INVALID_PAYLOAD,
    }
    assert answers[2] == {
        "community_ref": "gbil_nobody",
        "listing_uid": PAID_UID,
        "error": BillingMessages.COMMUNITY_NOT_FOUND,
    }
    assert "plugin_community_ref" in answers[-1]
    assert (
        await existing_plugin_guild_ref(guild_id=guild_id, public_id=OTHER_ID) is None
    )


async def test_a_community_being_purged_is_given_no_new_name(
    client: AsyncClient, session: AsyncSession
):
    named_id = (await create_guild(session)).id
    unnamed_id = (await create_guild(session)).id
    await _paid_listing(session)
    (named,) = await _read(client, await _item(named_id))
    for guild_id in (named_id, unnamed_id):
        guild = await session.get(Guild, guild_id)
        assert guild is not None
        guild.purge_started_at = datetime.now(UTC)
        session.add(guild)
    await session.commit()

    answers = await _read(client, await _item(named_id), await _item(unnamed_id))

    assert answers[0]["plugin_community_ref"] == named["plugin_community_ref"]
    assert answers[1]["error"] == BillingMessages.PLUGIN_REF_REFUSED
    assert (
        await existing_plugin_guild_ref(guild_id=unnamed_id, public_id=PAID_ID) is None
    )


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({}, id="no-items"),
        pytest.param({"items": []}, id="none-sent"),
        pytest.param({"items": [{}], "version": 2}, id="extra-field"),
    ],
)
async def test_a_malformed_body_is_refused(client: AsyncClient, body):
    response = await billing_boundary.post(client, "plugin-refs/read", body)

    assert response.status_code == 422
    assert response.json()["detail"] == BillingMessages.INVALID_PAYLOAD
