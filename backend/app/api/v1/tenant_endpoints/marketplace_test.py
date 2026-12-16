"""The marketplace, read from inside a guild.

The catalog is platform data — no listing carries a guild — but *which* of it a
guild is offered is a guild question, so the shelf and a listing's page are
addressed like every other guild surface and answered on the guild-routed
session.

The case that makes them one is the bundled dashboard: a dashboard a plug-in ships
with itself draws that plug-in's widgets, so it belongs where the plug-in is installed
and nowhere else. All three surfaces read the guild's installs the same way, so
a card that appears opens a page that offers it and an install that takes it —
and one that does not appear is refused the same way at each step.
"""

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlmodel import col, select, update

from app.core.messages import MarketplaceMessages
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.platform.plugin_service_registration import PluginServiceRegistration
from app.models.platform.publisher import Publisher
from app.models.tenant.dashboard import Dashboard
from app.models.tenant.wiki import Wiki, WikiPage
from app.services.marketplace import catalog as catalog_service
from app.services.marketplace.registration_lookup import invalidate_registrations
from app.services.platform.intake_setup import set_operations_guild
from app.testing import (
    create_guild_plugin,
    create_marketplace_listing,
    create_plugin_service_registration,
    marketplace_uid,
    route_session_to_guild,
    set_beta_communities,
    switch_tools,
)
from app.testing.fake_vendor import declarative_plugin

PLUGIN_UID = "TYG4VVZKAWRMBZ"
BUNDLED_UID = "J9H7S9T7GP7FAG"
STANDALONE_UID = "P3R9WT5HZ2NM6D"

#: The read a bundled tile draws, namespaced under the plug-in's own service id.
OPEN_ITEMS = "plugin.tests.tracker.open-items"


@pytest.fixture
async def listing(session):
    return await create_marketplace_listing(
        session,
        uid="BRWSE000000001",
        public_id="tests.browse",
        name="Sprint health",
        publisher="Tests",
        description="How the sprint is going.",
        long_description="A longer page for the detail view.",
    )


def _tracker_manifest(with_dashboard: bool = True) -> dict:
    """A plug-in that ships one dashboard with itself."""
    definition: dict[str, Any] = {
        "plugin_kind": "service",
        "service": {"public_id": "tests.tracker", "protocol": 1},
        "features": ["endpoints", "widgets"],
        "endpoints": [{"id": OPEN_ITEMS, "direction": "read"}],
        "widgets": [
            {
                "id": "open-items",
                "meta": {"name": {"en": "Open items"}},
                "module_source": "export default () => ({});",
                "endpoints": [OPEN_ITEMS],
            }
        ],
    }
    if with_dashboard:
        definition["features"] = [*definition["features"], "dashboards"]
        definition["dashboards"] = [
            {
                "uid": BUNDLED_UID,
                "public_id": "tests.tracker-overview",
                "name": "Tracker overview",
                "description": "At a glance.",
                "widgets": [
                    {
                        "type": "open-items",
                        "title": "Open",
                        "binding": {"endpoint_id": OPEN_ITEMS},
                    }
                ],
            }
        ]
    return {
        "uid": PLUGIN_UID,
        "public_id": "tests.tracker",
        "kind": "plugin",
        "name": "Tracker",
        "publisher": "Tests",
        "description": "Track the things.",
        "avatar_url": "/marketplace/tracker.svg",
        "version": "1.0.0",
        "definition": definition,
    }


async def _shelf(client, actor, **params) -> list[str]:
    response = await client.get(
        actor.g("/marketplace/listings"), params=params, headers=actor.headers
    )
    assert response.status_code == 200, response.text
    return [item["public_id"] for item in response.json()["items"]]


async def test_any_member_browses_searches_and_pages_the_shelf(
    client, acting_user, session, listing
):
    """A guild member reads the shelf; a card carries its id, publisher,
    source and installable version and no guild field. Signed out is 401, a
    non-member 403, and every write method 405."""
    actor = await acting_user(guild_role=CommunityRole.member)
    response = await client.get(actor.g("/marketplace/listings"), headers=actor.headers)
    card = next(
        item for item in response.json()["items"] if item["public_id"] == "tests.browse"
    )
    assert not any("guild" in key for key in card)
    assert card["installs_count"] == 0
    assert card["id"] == listing.id
    assert card["first_party"] is True
    assert card["publisher"] == "Tests"
    assert card["source"] == "builtin"
    assert card["latest_version"]["version"] == "1.0.0"
    assert card["installable"] is True

    assert (await client.get(actor.g("/marketplace/listings"))).status_code == 401
    outsider = await acting_user(guild_role=CommunityRole.member)
    response = await client.get(
        actor.g("/marketplace/listings"), headers=outsider.headers
    )
    assert response.status_code == 403

    # The shelf has no write route, so an admin gets 405.
    admin = await acting_user(guild_role=CommunityRole.admin, guild=actor.guild)
    for method in ("post", "put", "patch", "delete"):
        # httpx's delete() takes no body, so go through request() uniformly.
        response = await client.request(
            method, admin.g("/marketplace/listings"), headers=admin.headers, json={}
        )
        assert response.status_code == 405, method

    assert await _shelf(client, actor, search="sprint") == ["tests.browse"]
    miss = await client.get(
        actor.g("/marketplace/listings"),
        params={"search": "nothing-matches"},
        headers=actor.headers,
    )
    assert miss.json()["items"] == []
    assert miss.json()["total_count"] == 0

    # ``source`` narrows the shelf to the sources named.
    operator_listing = await create_marketplace_listing(
        session,
        uid="PRTR000000001A",
        public_id="tests.operator",
        name="From the operator",
    )
    operator_listing.source = "operator"
    session.add(operator_listing)
    await session.commit()
    assert {"tests.browse", "tests.operator"} <= set(await _shelf(client, actor))
    curated = await _shelf(client, actor, source=["builtin", "registry"])
    assert "tests.browse" in curated
    assert "tests.operator" not in curated

    for index in range(3):
        await create_marketplace_listing(
            session,
            uid=f"PAGE000000000{index}",
            public_id=f"tests.page{index}",
            name=f"Paged {index}",
        )
    response = await client.get(
        actor.g("/marketplace/listings"),
        params={"search": "Paged", "page": 2, "page_size": 2},
        headers=actor.headers,
    )
    assert response.json()["total_count"] == 3
    assert len(response.json()["items"]) == 1


async def test_a_bundled_dashboard_is_offered_only_where_its_plugin_is(
    client, acting_user, session
):
    """A bundled dashboard is on the shelf, its page and its by-uid lookup only
    in a guild where its plug-in is installed and on; elsewhere they answer
    404 and the install 409. A standalone dashboard is offered everywhere."""
    await catalog_service.upsert_listing(
        session, _tracker_manifest(), source="operator"
    )
    await create_plugin_service_registration(session, public_id="tests.tracker")
    await create_marketplace_listing(
        session, uid=STANDALONE_UID, public_id="tests.shared-board", name="Shared board"
    )
    haves = await acting_user(guild_role=CommunityRole.admin)
    have_nots = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await switch_tools(session, have_nots.initiative, {Tool.dashboard: True})
    plugin = await create_guild_plugin(
        session,
        haves.guild,
        haves.user,
        definition={
            "plugin_kind": "service",
            "service": {"public_id": "tests.tracker"},
        },
        listing_uid=PLUGIN_UID,
    )

    shelf = await _shelf(client, have_nots, kind="dashboard")
    assert "tests.tracker-overview" not in shelf
    assert "tests.shared-board" in shelf
    for url in (
        "/marketplace/listings/tests.tracker-overview",
        f"/marketplace/listings/by-uid/{BUNDLED_UID}",
    ):
        response = await client.get(have_nots.g(url), headers=have_nots.headers)
        assert response.status_code == 404, url
        assert response.json()["detail"] == MarketplaceMessages.LISTING_NOT_FOUND
    response = await client.post(
        have_nots.g("/dashboards/"),
        json={
            "name": "Tracker overview",
            "initiative_id": have_nots.initiative.id,
            "listing_uid": BUNDLED_UID,
        },
        headers=have_nots.headers,
    )
    assert response.status_code == 409
    assert response.json()["detail"] == MarketplaceMessages.LISTING_NEEDS_PLUGIN

    by_uid = haves.g(f"/marketplace/listings/by-uid/{BUNDLED_UID}")
    shelf = await _shelf(client, haves, kind="dashboard")
    assert {"tests.tracker-overview", "tests.shared-board"} <= set(shelf)
    page = await client.get(
        haves.g("/marketplace/listings/tests.tracker-overview"), headers=haves.headers
    )
    assert page.status_code == 200
    assert page.json()["installable"] is True
    assert (await client.get(by_uid, headers=haves.headers)).status_code == 200

    plugin.enabled = False
    session.add(plugin)
    await session.commit()

    assert "tests.tracker-overview" not in await _shelf(client, haves, kind="dashboard")
    assert (await client.get(by_uid, headers=haves.headers)).status_code == 404


async def test_a_plugin_is_offered_once_its_service_is_registered_and_live(
    client, acting_user, session
):
    """A service or declarative plug-in is on the shelf only with a live
    registration: unregistered, suspended or under a switched-off publisher it
    is left out and its page answers 404. A plug-in that mounts a built-in
    tool needs no registration."""
    service_uid = marketplace_uid("serviceapp")
    await create_marketplace_listing(
        session,
        uid=service_uid,
        public_id="tests.shop",
        kind="plugin",
        name="Shop",
        definition={
            "plugin_kind": "service",
            "service": {"public_id": "tests.shop", "protocol": 1},
            "features": [],
        },
    )
    declarative_uid = marketplace_uid("declarative")
    await create_marketplace_listing(
        session,
        uid=declarative_uid,
        public_id="tests.issues",
        kind="plugin",
        name="Issues",
        definition=declarative_plugin("tests.issues"),
    )
    await create_marketplace_listing(
        session,
        uid=marketplace_uid("toolapp"),
        public_id="tests.guild-calendar",
        kind="plugin",
        name="Community calendar",
        definition={"plugin_kind": "tool_instance", "tool": "calendar"},
    )
    actor = await acting_user(guild_role=CommunityRole.member)

    shelf = await _shelf(client, actor, kind="plugin")
    assert "tests.shop" not in shelf
    assert "tests.issues" not in shelf
    assert "tests.guild-calendar" in shelf
    for url in (
        "/marketplace/listings/tests.shop",
        f"/marketplace/listings/by-uid/{service_uid}",
    ):
        response = await client.get(actor.g(url), headers=actor.headers)
        assert response.status_code == 404, url
        assert response.json()["detail"] == MarketplaceMessages.LISTING_NOT_FOUND

    registration = await create_plugin_service_registration(
        session, public_id="tests.shop"
    )
    await create_plugin_service_registration(
        session,
        public_id="tests.issues",
        listing_uid=declarative_uid,
        base_url=None,
        allowed_origins=[],
        jwks={},
        kind="declarative",
    )
    assert {"tests.shop", "tests.issues"} <= set(
        await _shelf(client, actor, kind="plugin")
    )
    for public_id in ("tests.shop", "tests.issues"):
        response = await client.get(
            actor.g(f"/marketplace/listings/{public_id}"), headers=actor.headers
        )
        assert response.status_code == 200, public_id
        assert response.json()["installable"] is True, public_id

    # A suspended registration leaves the shelf; lifting it puts it back.
    registration.suspended_at = datetime.now(UTC)
    session.add(registration)
    await session.commit()
    invalidate_registrations()
    assert "tests.shop" not in await _shelf(client, actor, kind="plugin")

    registration.suspended_at = None
    session.add(registration)
    await session.commit()
    invalidate_registrations()
    assert "tests.shop" in await _shelf(client, actor, kind="plugin")

    # A disabled publisher takes every plug-in under its prefix off the shelf.
    publisher = await session.get(Publisher, registration.publisher_id)
    publisher.enabled = False
    session.add(publisher)
    await session.commit()
    invalidate_registrations()
    assert "tests.shop" not in await _shelf(client, actor, kind="plugin")


async def test_a_plugin_is_offered_only_in_its_reach(client, acting_user, session):
    """An ``operations`` plug-in is offered in the operations community and a
    ``beta`` one in the communities on its beta list; every other community
    gets it off the shelf, its page 404 and its install 404."""
    reach = {}
    for availability in ("operations", "beta"):
        uid = marketplace_uid(f"{availability}app")
        public_id = f"tests.{availability}-shop"
        await create_marketplace_listing(
            session,
            uid=uid,
            public_id=public_id,
            kind="plugin",
            name="Shop",
            definition={
                "plugin_kind": "service",
                "service": {"public_id": public_id, "protocol": 1},
                "features": [],
                "availability": availability,
            },
        )
        await create_plugin_service_registration(
            session, public_id=public_id, listing_uid=uid, availability=availability
        )
        inside = await acting_user(guild_role=CommunityRole.superadmin)
        reach[availability] = (uid, public_id, inside)
    other = await acting_user(guild_role=CommunityRole.superadmin)
    await set_operations_guild(session, reach["operations"][2].guild.id)
    await set_beta_communities(session, reach["beta"][0], reach["beta"][2].guild.id)

    for availability, (uid, public_id, inside) in reach.items():
        assert public_id in await _shelf(client, inside, kind="plugin"), availability
        assert public_id not in await _shelf(client, other, kind="plugin"), availability
        opened = await client.get(
            inside.g(f"/marketplace/listings/{public_id}"), headers=inside.headers
        )
        assert opened.json()["beta"] is (availability == "beta")
        page = await client.get(
            other.g(f"/marketplace/listings/{public_id}"), headers=other.headers
        )
        assert page.status_code == 404, availability
        assert page.json()["detail"] == MarketplaceMessages.LISTING_NOT_FOUND
        install = await client.post(
            other.g("/plugins/"), json={"listing_uid": uid}, headers=other.headers
        )
        assert install.status_code == 404, availability
        assert install.json()["detail"] == MarketplaceMessages.LISTING_NOT_FOUND

    # Opened to every community, it is out here: one made later has it too,
    # and none reads it as a beta.
    _, public_id, _ = reach["beta"]
    await session.exec(
        update(PluginServiceRegistration)
        .where(col(PluginServiceRegistration.public_id) == public_id)
        .values(beta_everywhere=True)
    )
    await session.commit()
    invalidate_registrations()
    later = await acting_user(guild_role=CommunityRole.superadmin)
    for actor in (other, later):
        assert public_id in await _shelf(client, actor, kind="plugin")
        opened = await client.get(
            actor.g(f"/marketplace/listings/{public_id}"), headers=actor.headers
        )
        assert opened.json()["beta"] is False


async def test_a_listings_page_carries_what_would_be_installed(
    client, acting_user, session, listing
):
    """The page is read by public id or by uid, and carries a dashboard's
    sample for each widget. An unknown listing is 404; one needing a newer app
    or plug-in API is shown as not installable."""
    actor = await acting_user(guild_role=CommunityRole.member)
    response = await client.get(
        actor.g("/marketplace/listings/tests.browse"), headers=actor.headers
    )
    assert response.status_code == 200
    body = response.json()
    assert body["long_description"] == "A longer page for the detail view."
    # The dashboard's export envelope, around the canvas it installs.
    assert body["definition"]["type"] == "initiative-dashboard"
    assert body["definition"]["definition"]["kind"] == "dashboard"
    # One plug-in, one current version. The shelf offers the latest and
    # nothing else; which version an install is running, and upgrading it,
    # belong to guild settings.
    assert body["latest_version"]["version"] == "1.0.0"
    assert "versions" not in body
    assert body["installable"] is True
    # The page where the install decision is made reads the same two fields as
    # the card does on the shelf, so they cannot disagree.
    assert body["publisher"] == "Tests"
    assert body["source"] == "builtin"
    # One required name, not a person and a distributor kept apart.
    assert not [key for key in body if key.startswith("author")]

    response = await client.get(
        actor.g("/marketplace/listings/by-uid/BRWSE000000001"), headers=actor.headers
    )
    assert response.status_code == 200
    assert response.json()["public_id"] == "tests.browse"
    assert response.json()["latest_version"]["version"] == "1.0.0"
    sample = response.json()["example"]["w1"]
    assert sample["columns"] == [{"name": "n", "type": "number"}]
    assert len(sample["rows"]) == 1

    for path in (
        "/marketplace/listings/by-uid/NTHERE00000001",
        # ``by-uid`` is a literal segment, not a listing called 'by-uid'.
        "/marketplace/listings/by-uid",
        "/marketplace/listings/tests.nothing",
    ):
        response = await client.get(actor.g(path), headers=actor.headers)
        assert response.status_code == 404, path
        assert response.json()["detail"] == MarketplaceMessages.LISTING_NOT_FOUND

    await create_marketplace_listing(
        session,
        uid="TNEW0000000001",
        public_id="tests.toonew",
        min_app_version="999.0.0",
    )
    await create_marketplace_listing(
        session,
        uid=marketplace_uid("otherapi"),
        public_id="tests.otherapi",
        min_plugin_api="99.0",
    )
    for public_id in ("tests.toonew", "tests.otherapi"):
        body = (
            await client.get(
                actor.g(f"/marketplace/listings/{public_id}"), headers=actor.headers
            )
        ).json()
        assert body["installable"] is False, public_id
        assert body["latest_version"]["compatible"] is False, public_id


#: A wiki a publisher shares: the blank template installs with its one page,
#: the example the way they filled it in.
WIKI_UID = "WHANDB00K00001"
BARE_WIKI_UID = "WHANDB00K00002"


def _wiki_envelope(*titles: str) -> dict:
    return {
        "type": "initiative-wiki",
        "name": "Whatever the file called it",
        "description": "Rules of the party.",
        "pages": [
            {
                "title": title,
                "slug": title.lower().replace(" ", "-"),
                "position": i,
                "content": {},
            }
            for i, title in enumerate(titles)
        ],
    }


async def _read_wiki(session, guild_id: int, wiki_id: int):
    await route_session_to_guild(session, guild_id)
    wiki = (await session.exec(select(Wiki).where(Wiki.id == wiki_id))).one()
    titles = sorted(
        (
            await session.exec(
                select(WikiPage.title).where(WikiPage.wiki_id == wiki_id)
            )
        ).all()
    )
    return wiki, titles


async def test_a_tool_listing_installs_through_that_tools_importer(
    client, acting_user, session, listing
):
    """A member who may create the tool in the initiative installs a copy,
    blank or from the example. A switched-off tool is 400, an initiative the
    member is not in 404, a plug-in's listing 404, and starting from an
    example a version lacks, or a dashboard's sample, 409."""
    owner = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member, guild=owner.guild, initiative=True
    )
    await switch_tools(
        session, owner.initiative, {Tool.wiki: True, Tool.dashboard: True}
    )
    await switch_tools(session, member.initiative, {Tool.wiki: False})
    await create_marketplace_listing(
        session,
        uid=WIKI_UID,
        public_id="tests.party-handbook",
        kind="wiki",
        name="Party handbook",
        definition=_wiki_envelope("Rules"),
        example=_wiki_envelope("Rules", "Spell slots"),
    )
    await create_marketplace_listing(
        session,
        uid=BARE_WIKI_UID,
        public_id="tests.bare-handbook",
        kind="wiki",
        name="Bare handbook",
        definition=_wiki_envelope("Rules"),
    )
    install = member.g(f"/marketplace/listings/by-uid/{WIKI_UID}/install")
    blank = {"initiative_id": member.initiative.id}
    from_example = {**blank, "start_from": "example"}

    response = await client.post(install, json=blank, headers=member.headers)
    assert response.status_code == 400
    assert response.json()["detail"] == "IMPORT_TOOL_DISABLED"
    await switch_tools(session, member.initiative, {Tool.wiki: True})

    response = await client.post(install, json=blank, headers=member.headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["kind"] == "wiki"
    assert body["listing_version"] == "1.0.0"
    wiki, titles = await _read_wiki(
        session, member.guild.id, body["result"]["entity_id"]
    )
    # Called what the listing is called, and it remembers where it came from.
    assert wiki.name == "Party handbook"
    assert (wiki.listing_uid, wiki.listing_version) == (WIKI_UID, "1.0.0")
    assert titles == ["Rules"]

    response = await client.post(install, json=from_example, headers=member.headers)
    assert response.status_code == 201, response.text
    _, titles = await _read_wiki(
        session, member.guild.id, response.json()["result"]["entity_id"]
    )
    assert titles == ["Rules", "Spell slots"]

    detail = await client.get(
        member.g(f"/marketplace/listings/by-uid/{WIKI_UID}"), headers=member.headers
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["kind"] == "wiki"
    assert [p["title"] for p in detail.json()["example"]["pages"]] == [
        "Rules",
        "Spell slots",
    ]

    response = await client.post(
        member.g(f"/marketplace/listings/by-uid/{BARE_WIKI_UID}/install"),
        json=from_example,
        headers=member.headers,
    )
    assert response.status_code == 409
    assert response.json()["detail"] == MarketplaceMessages.LISTING_HAS_NO_EXAMPLE

    # A private initiative reads as absent to a member outside it.
    response = await client.post(
        install, json={"initiative_id": owner.initiative.id}, headers=member.headers
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "IMPORT_INVALID_PARAMS"

    await catalog_service.upsert_listing(
        session, _tracker_manifest(with_dashboard=False), source="builtin"
    )
    await session.commit()
    response = await client.post(
        owner.g(f"/marketplace/listings/by-uid/{PLUGIN_UID}/install"),
        json={"initiative_id": owner.initiative.id},
        headers=owner.headers,
    )
    assert response.status_code == 404
    assert response.json()["detail"] == MarketplaceMessages.LISTING_NOT_FOUND

    dashboard_install = owner.g(f"/marketplace/listings/by-uid/{listing.uid}/install")
    response = await client.post(
        dashboard_install,
        json={"initiative_id": owner.initiative.id, "start_from": "example"},
        headers=owner.headers,
    )
    assert response.status_code == 409
    assert response.json()["detail"] == MarketplaceMessages.LISTING_HAS_NO_EXAMPLE

    response = await client.post(
        dashboard_install,
        json={"initiative_id": owner.initiative.id},
        headers=owner.headers,
    )
    assert response.status_code == 201, response.text
    await route_session_to_guild(session, owner.guild.id)
    dashboard = (
        await session.exec(
            select(Dashboard).where(
                Dashboard.id == response.json()["result"]["entity_id"]
            )
        )
    ).one()
    assert dashboard.name == "Sprint health"
    assert dashboard.listing_uid == listing.uid
    assert dashboard.definition["widgets"][0]["type"] == "stat"
