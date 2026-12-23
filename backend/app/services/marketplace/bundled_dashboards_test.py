"""Dashboards a plug-in ships with itself.

A publisher who declares widgets otherwise leaves every guild to arrange them.
The point of bundling is that the operator adds one file and the arrangements
come with it — so what these check is mostly about *identity and lifecycle*: the
derived listing is an ordinary one, it is the publisher's own uid rather than
anything invented here, and it lives and dies with the plug-in that supplied it.

The one case worth reading first is the last: a bundled dashboard is offered
only where its plug-in is installed, and that has to be decided at install and not
only in the browse response, because a uid seen in one guild is otherwise just
as installable in the next.
"""

import pytest
from sqlmodel import select

from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.platform.marketplace import MarketplaceListing
from app.services.marketplace import catalog as service
from app.services.marketplace.catalog import CatalogError
from app.services.marketplace.installs import (
    ListingInstallError,
    resolve_listing_install,
)
from app.testing import (
    COUNTERS_UID,
    counters_tool_manifest,
    create_guild,
    create_guild_plugin,
    create_user,
    for_served_plugin_api,
    switch_tools,
)
from app.testing.schema_harness import route_session_to_guild

PLUGIN_UID = "TYG4VVZKAWRMBZ"
DASH_UID = "J9H7S9T7GP7FAG"
OTHER_DASH_UID = "P3R9WT5HZ2NM6D"


#: The read a tile draws, spelled once. Namespaced under the plug-in's own service
#: id, which is what every endpoint id has to be.
OPEN_ITEMS = "plugin.tests.tracker.open-items"


def _dashboard(uid=DASH_UID, public_id="tests.tracker-overview", **overrides):
    entry = {
        "uid": uid,
        "public_id": public_id,
        "name": "Tracker overview",
        "description": "At a glance.",
        "layout": {"columns": 12},
        "widgets": [
            {
                "type": "open-items",
                "title": "Open",
                "grid": {"x": 0, "y": 0, "w": 4, "h": 3},
                "binding": {"endpoint_id": OPEN_ITEMS},
            }
        ],
    }
    entry.update(overrides)
    return entry


def _plugin_manifest(dashboards=None, version="1.0.0"):
    definition = {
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
    if dashboards is not None:
        definition["features"] = [*definition["features"], "dashboards"]
        definition["dashboards"] = dashboards
    return {
        "uid": PLUGIN_UID,
        "public_id": "tests.tracker",
        "kind": "plugin",
        "name": "Tracker",
        "publisher": "Tests",
        "description": "Track the things.",
        "avatar_url": "/marketplace/tracker.svg",
        "version": version,
        "definition": definition,
    }


async def _by_uid(session, uid):
    return (
        await session.exec(
            select(MarketplaceListing).where(MarketplaceListing.uid == uid)
        )
    ).first()


async def test_publishing_the_plugin_publishes_its_dashboards(session):
    """One file for the operator. That is the whole point of the block."""
    # A tile cannot fix a value of no declarable shape, and two dashboards
    # cannot share a uid.
    entry = _dashboard()
    entry["widgets"][0]["binding"] = {
        "endpoint_id": OPEN_ITEMS,
        "params": {"labels": [{"nested": "object"}]},
    }
    for dashboards in (
        [entry],
        [_dashboard(), _dashboard(public_id="tests.tracker-second")],
    ):
        with pytest.raises(CatalogError):
            await service.upsert_listing(
                session, _plugin_manifest(dashboards), source="operator"
            )
        await session.rollback()

    # A plug-in with no dashboards publishes one row.
    await service.upsert_listing(
        session, _plugin_manifest(version="0.1.0"), source="operator"
    )
    await session.commit()
    assert await _by_uid(session, DASH_UID) is None
    assert await _by_uid(session, PLUGIN_UID) is not None

    await service.upsert_listing(
        session, _plugin_manifest([_dashboard()]), source="operator"
    )
    await session.commit()

    dashboard = await _by_uid(session, DASH_UID)
    assert dashboard is not None
    assert dashboard.kind == "dashboard"
    assert dashboard.bundled_with_uid == PLUGIN_UID
    # Inherited, because it *is* the plug-in's publish.
    assert dashboard.publisher == "Tests"
    assert dashboard.source == "operator"
    # The plug-in's icon, and no pictures: it previews by rendering its widgets
    # against their sample data, which cannot go stale the way a picture would.
    assert dashboard.avatar_url == "/marketplace/tracker.svg"
    assert dashboard.images == []

    # Nothing downstream should be able to tell it was derived: a guild
    # installs it with the same call it installs any other dashboard with.
    version = await service.get_listing_version(session, dashboard.latest_version_id)
    # Stored as the dashboard's envelope, around the canvas it installs.
    assert version.definition["type"] == "initiative-dashboard"
    definition = version.definition["definition"]

    assert definition["kind"] == "dashboard"
    assert definition["schema_version"] == 1
    assert definition["layout"] == {"columns": 12}
    widget = definition["widgets"][0]
    # Resolved to the namespaced form here, from the plug-in's own uid — a
    # publisher writes a bare widget id and never a uid, so the two cannot
    # disagree.
    assert widget["type"] == f"plugin:{PLUGIN_UID}:open-items"
    assert widget["binding"] == {
        "source": "plugin",
        "plugin_uid": PLUGIN_UID,
        "endpoint_id": OPEN_ITEMS,
    }

    # A bundled tile may fix several values for one parameter: the same shape
    # a guild's own binding may hold, or the arrangement a publisher bundles
    # could express less than one somebody assembles by hand.
    entry = _dashboard()
    entry["widgets"][0]["binding"] = {
        "endpoint_id": OPEN_ITEMS,
        "params": {"labels": ["bug", "regression"], "state": "open"},
    }
    await service.upsert_listing(
        session, _plugin_manifest([entry], version="1.1.0"), source="operator"
    )
    await session.commit()
    dashboard = await _by_uid(session, DASH_UID)
    version = await service.get_listing_version(session, dashboard.latest_version_id)
    assert version.definition["definition"]["widgets"][0]["binding"]["params"] == {
        "labels": ["bug", "regression"],
        "state": "open",
    }

    # A tile following the dashboard's dates keeps them, beside the Date range
    # it follows, which is published with the range it starts on.
    manifest = _plugin_manifest(version="1.2.0")
    manifest["definition"]["endpoints"][0]["params"] = [
        {"key": key, "type": "date", "label": {"en": key}} for key in ("from", "to")
    ]
    manifest["definition"]["features"].append("dashboards")
    dated = _dashboard(
        controls=[{"type": "date_range", "options": {"range": "next-8-weeks"}}]
    )
    dated["widgets"][0]["binding"]["dates"] = {"first": "from", "last": "to"}
    manifest["definition"]["dashboards"] = [dated]
    await service.upsert_listing(session, manifest, source="operator")
    await session.commit()
    dashboard = await _by_uid(session, DASH_UID)
    version = await service.get_listing_version(session, dashboard.latest_version_id)
    canvas = version.definition["definition"]
    assert canvas["controls"] == [
        {
            "id": "c1",
            "type": "date_range",
            "options": {"range": "next-8-weeks", "compare": "none"},
        }
    ]
    assert canvas["widgets"][0]["binding"]["dates"] == {"first": "from", "last": "to"}

    # A plug-in with no icon of its own leaves its dashboards the app's mark.
    iconless = _plugin_manifest([entry], version="1.1.0")
    del iconless["avatar_url"]
    await service.upsert_listing(session, iconless, source="operator")
    await session.commit()
    dashboard = await _by_uid(session, DASH_UID)
    assert dashboard.avatar_url == service.DEFAULT_AVATAR_URL


def _standalone(uid=DASH_UID, public_id="tests.tracker-overview", **overrides):
    """A dashboard published on its own. Deliberately a *different* version
    from the plug-in's: publishing at the same one would collide on version
    immutability and refuse for a reason that has nothing to do with
    ownership."""
    return {
        **_plugin_manifest(version="0.9.0"),
        "uid": uid,
        "public_id": public_id,
        "kind": "dashboard",
        "name": "Somebody else's board",
        "definition": {"widgets": []},
        **overrides,
    }


async def test_it_cannot_take_over_somebody_elses_listing(session):
    """Both identities matching is what an *update* looks like, so this is the
    one path where a publish reaches an existing row rather than being refused
    by the uniqueness rules. Ownership has to be checked on its own."""
    # A uid another listing holds is refused: a uid names one listing
    # everywhere or it names nothing. And a standalone listing under both of
    # the dashboard's identities is left alone.
    held = "Q4W8E2R6T1Y5H3"
    for standalone, dashboard in [
        (_standalone(held, "tests.something-else"), _dashboard(held)),
        (_standalone(), _dashboard()),
    ]:
        await service.upsert_listing(session, standalone, source="operator")
        await session.commit()
        with pytest.raises(CatalogError):
            await service.upsert_listing(
                session, _plugin_manifest([dashboard]), source="operator"
            )
        await session.rollback()
    untouched = await _by_uid(session, DASH_UID)
    assert untouched.name == "Somebody else's board"
    assert untouched.bundled_with_uid is None

    # A plug-in cannot adopt another plug-in's dashboard. Different versions
    # too, so version immutability cannot be what refuses it.
    bundled = "Z9X7C5V3B1N2M4"
    await service.upsert_listing(
        session,
        _plugin_manifest([_dashboard(bundled, "tests.bundled")]),
        source="operator",
    )
    await session.commit()
    other = _plugin_manifest([_dashboard(bundled, "tests.bundled")], version="2.0.0")
    other["uid"] = "P3R9WT5HZ2NM6D"
    other["public_id"] = "tests.other-plugin"
    other["definition"]["service"]["public_id"] = "tests.other-plugin"
    with pytest.raises(CatalogError):
        await service.upsert_listing(session, other, source="operator")
    await session.rollback()

    # The mirror: an operator dropping a file with a uid a plug-in already
    # bundles must not edit that row, or take it out of the plug-in's
    # lifecycle.
    with pytest.raises(CatalogError):
        await service.upsert_listing(
            session,
            _standalone(bundled, "tests.bundled", version="3.0.0", name="Mine now"),
            source="operator",
        )


async def test_they_live_and_die_with_the_plugin(session):
    await service.upsert_listing(
        session,
        _plugin_manifest([_dashboard(), _dashboard(OTHER_DASH_UID, "tests.second")]),
        source="operator",
    )
    await session.commit()

    # Republishing the same plug-in is not a takeover; dropping one from the
    # manifest withdraws it, not deleted: a guild that installed it keeps
    # what it has.
    await service.upsert_listing(
        session,
        _plugin_manifest([_dashboard()], version="2.0.0"),
        source="operator",
    )
    await session.commit()
    dashboard = await _by_uid(session, DASH_UID)
    assert dashboard.bundled_with_uid == PLUGIN_UID
    assert dashboard.available is True
    version = await service.get_listing_version(session, dashboard.latest_version_id)
    assert version.version == "2.0.0"
    dropped = await _by_uid(session, OTHER_DASH_UID)
    assert dropped is not None and dropped.available is False

    # Withdrawing the dashboard on its own touches nothing else.
    assert await service.withdraw_listing(session, DASH_UID) is True
    await session.commit()
    assert (await _by_uid(session, PLUGIN_UID)).available is True

    # Withdrawing the plug-in withdraws them.
    await service.upsert_listing(
        session,
        _plugin_manifest([_dashboard()], version="3.0.0"),
        source="operator",
    )
    await session.commit()
    assert (await _by_uid(session, DASH_UID)).available is True
    assert await service.withdraw_listing(session, PLUGIN_UID) is True
    await session.commit()
    assert (await _by_uid(session, DASH_UID)).available is False


async def test_a_bundled_dashboard_is_offered_only_where_its_plugin_is(session):
    """The platform-addressed browse has no guild to decide for, so it offers
    nothing bundled rather than offering it to everybody; a standalone
    dashboard is offered either way."""
    await service.upsert_listing(
        session, _plugin_manifest([_dashboard()]), source="operator"
    )
    await service.upsert_listing(
        session,
        {
            **_plugin_manifest(),
            "uid": OTHER_DASH_UID,
            "public_id": "tests.shared-board",
            "kind": "dashboard",
            "definition": {"widgets": []},
        },
        source="operator",
    )
    await session.commit()

    listings, _ = await service.list_listings(session, kind="dashboard")
    assert DASH_UID not in {listing.uid for listing in listings}
    for bundled_with in (None, [PLUGIN_UID]):
        listings, _ = await service.list_listings(
            session, kind="dashboard", bundled_with=bundled_with
        )
        assert OTHER_DASH_UID in {listing.uid for listing in listings}


async def test_only_a_guild_with_the_plugin_may_install_it(session):
    """Decided at install and not only in the browse response, because a uid
    seen in one guild is otherwise just as installable in the next."""
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    plugin = await create_guild_plugin(
        session,
        guild,
        user,
        definition={
            "plugin_kind": "service",
            "service": {"public_id": "tests.tracker"},
        },
        listing_uid=PLUGIN_UID,
    )
    await service.upsert_listing(
        session, _plugin_manifest([_dashboard()]), source="operator"
    )
    await session.commit()
    await route_session_to_guild(session, guild.id)

    listing, version = await resolve_listing_install(
        session, DASH_UID, kind="dashboard"
    )
    assert listing.uid == DASH_UID
    canvas = version.definition["definition"]
    assert canvas["widgets"][0]["binding"]["plugin_uid"] == PLUGIN_UID

    async def refused(why: str) -> None:
        with pytest.raises(ListingInstallError) as caught:
            await resolve_listing_install(session, DASH_UID, kind="dashboard")
        assert caught.value.code == "MARKETPLACE_LISTING_NEEDS_PLUGIN", why
        assert caught.value.status_code == 409, why

    # Not with the plug-in switched off, nor on an older version of it.
    plugin.enabled = False
    session.add(plugin)
    await session.commit()
    await refused("switched off")

    plugin.enabled = True
    session.add(plugin)
    await service.upsert_listing(
        session, _plugin_manifest([_dashboard()], version="1.1.0"), source="operator"
    )
    await session.commit()
    await refused("older version")


# ---------------------------------------------------------------------------
# A tool plug-in's dashboards: built-in widgets over its own tables
# ---------------------------------------------------------------------------

BOARD_UID = "8V57MMR212TEY5"
GROUP = "counter_group.tsjvtcm0s7gv2x"
COUNTER = "counter.tsjvtcm0s7gv2x"
#: Counters' counter table, the one its board reads.
COUNTERS_TABLE = "p_tsjvtcm0s7gv2x_counter"


def _board(
    sql: str = f"SELECT name, count FROM {COUNTERS_TABLE} ORDER BY name", **binding
):
    return {
        "uid": BOARD_UID,
        "public_id": "tests.counter-board",
        "name": "Counter board",
        "layout": {"columns": 12},
        "widgets": [
            {
                "id": "w1",
                "type": "chart",
                "title": "The whole group",
                "grid": {"x": 0, "y": 0, "w": 12, "h": 4},
                "options": {"mark": "bar"},
                "binding": binding or {"source": "query", "sql": sql},
            }
        ],
    }


def _counters_manifest(board):
    return {
        "uid": COUNTERS_UID,
        "public_id": "tests.counters",
        "kind": "plugin",
        "name": "Counters",
        "publisher": "Tests",
        "description": "Numbers that move.",
        "version": "1.1.0",
        "definition": {
            **for_served_plugin_api(counters_tool_manifest()),
            "features": ["dashboards", "tool"],
            "dashboards": [board],
        },
    }


class TestAToolPluginsDashboards:
    async def test_its_tiles_are_published_as_the_queries_they_are(self, session):
        # A query naming another table is refused, and so is an endpoint
        # binding: nothing is written.
        for board, problem in [
            *(
                (_board(sql), "reads only its own tables")
                for sql in (
                    "SELECT title FROM tasks",
                    f"SELECT c.name FROM {COUNTERS_TABLE} c JOIN projects p ON p.id = c.id",
                    "SELECT 1 AS n FROM members",
                )
            ),
            (_board(endpoint_id="plugin.tests.counters.read"), "has no endpoints"),
        ]:
            with pytest.raises(CatalogError, match=problem):
                await service.upsert_listing(
                    session, _counters_manifest(board), source="operator"
                )
            assert await _by_uid(session, COUNTERS_UID) is None
            assert await _by_uid(session, BOARD_UID) is None

        await service.upsert_listing(
            session, _counters_manifest(_board()), source="operator"
        )
        await session.commit()

        board = await _by_uid(session, BOARD_UID)
        assert board is not None and board.bundled_with_uid == COUNTERS_UID
        version = await service.get_listing_version(session, board.latest_version_id)
        (widget,) = version.definition["definition"]["widgets"]
        assert widget["type"] == "chart"
        assert widget["options"] == {"mark": "bar"}
        assert widget["binding"] == {
            "source": "query",
            "sql": f"SELECT name, count FROM {COUNTERS_TABLE} ORDER BY name",
        }

        # Published again unchanged, it is the same version.
        await service.upsert_listing(
            session, _counters_manifest(_board()), source="operator"
        )

    async def test_a_viewer_sees_only_the_counters_they_may_read(
        self, client, session, acting_user
    ):
        """The board runs as whoever opens it: a counter in a group the
        viewer may not read is not on it."""
        member = await acting_user(guild_role=CommunityRole.member, initiative=True)
        manager = await acting_user(
            guild=member.guild,
            guild_role=CommunityRole.admin,
            initiative=member.initiative,
        )
        seat = await acting_user(
            guild=member.guild, guild_role=CommunityRole.superadmin
        )
        await switch_tools(session, member.initiative, {Tool.dashboard: True})
        await service.upsert_listing(
            session, _counters_manifest(_board()), source="operator"
        )
        await session.commit()
        installed = await client.post(
            seat.g("/plugins"),
            headers=seat.headers,
            json={"listing_uid": COUNTERS_UID, "placements": "all"},
        )
        assert installed.status_code == 201, installed.text

        async def counter(actor, group_name: str, name: str) -> int:
            group = await client.post(
                actor.g(f"/plugin-tools/{GROUP}"),
                headers=actor.headers,
                json={"initiative_id": member.initiative.id, "name": group_name},
            )
            assert group.status_code == 201, group.text
            made = await client.post(
                actor.g(f"/plugin-tools/{COUNTER}"),
                headers=actor.headers,
                json={"parent_id": group.json()["id"], "name": name},
            )
            assert made.status_code == 201, made.text
            return group.json()["id"]

        await counter(member, "Mine", "Laps")
        theirs = await counter(manager, "Theirs", "Secret")
        # Kept to its owner: the initiative's members no longer read it.
        kept = await client.put(
            manager.g("/resource-grants/bulk"),
            headers=manager.headers,
            json={
                "items": [{"resource_type": GROUP, "resource_id": theirs, "grants": []}]
            },
        )
        assert kept.status_code == 200, kept.text
        hidden = await client.get(
            member.g(f"/plugin-tools/{GROUP}/{theirs}"), headers=member.headers
        )
        assert hidden.status_code == 404, hidden.text

        added = await client.post(
            member.g(f"/marketplace/listings/by-uid/{BOARD_UID}/install"),
            json={"initiative_id": member.initiative.id, "start_from": "blank"},
            headers=member.headers,
        )
        assert added.status_code == 201, added.text
        dashboard_id = added.json()["result"]["entity_id"]

        async def board_rows(actor) -> list:
            data = await client.get(
                actor.g(f"/dashboards/{dashboard_id}/data"), headers=actor.headers
            )
            assert data.status_code == 200, data.text
            return data.json()["widgets"]["w1"]["result"]["rows"]

        assert [row[0] for row in await board_rows(member)] == ["Laps"]
        assert [row[0] for row in await board_rows(manager)] == ["Laps", "Secret"]
