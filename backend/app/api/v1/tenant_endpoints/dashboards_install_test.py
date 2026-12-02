"""Installing a dashboard from the catalog, and taking a later version.

Two properties carry the weight here.

The first is that installing is a *server-side copy*. A client names a listing;
the body comes from the catalog row, so what lands in a guild's schema is the
definition that listing published.

The second is that nothing is ever pushed. A new version sits in the catalog
until someone with write access on that one dashboard asks for it, and applying
it re-pins that instance alone — other installs of the same listing, in this
guild or any other, keep the version they chose.
"""

import pytest
from httpx2 import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import MarketplaceMessages
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.services.marketplace.plugin_api import PLUGIN_API_VERSION
from app.testing import (
    create_marketplace_listing,
    marketplace_uid,
    route_as,
    switch_tools,
)

INSTALL_UID = marketplace_uid("sprinthealth")


def _definition(
    widget_type: str = "stat", sql: str = "SELECT count(*) AS tasks FROM tasks"
) -> dict:
    """A canvas of one widget, bound the only way a binding is bound.

    The statement is checked when a definition is stored, so it has to be one
    the query surface will run — a listing that ships an unreadable one is not
    installable, which is a different test from any of these."""
    return {
        "widgets": [
            {
                "id": "w1",
                "type": widget_type,
                "binding": {"source": "query", "sql": sql},
            }
        ]
    }


async def _enable(session: AsyncSession, initiative) -> None:
    await switch_tools(session, initiative, {Tool.dashboard: True})


async def _install(client, actor, uid: str = INSTALL_UID) -> dict:
    response = await client.post(
        actor.g("/dashboards/"),
        headers=actor.headers,
        json={
            "name": "Installed",
            "initiative_id": actor.initiative.id,
            "listing_uid": uid,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
async def listing(session):
    return await create_marketplace_listing(
        session,
        uid=INSTALL_UID,
        public_id="tests.install",
        name="Sprint health",
        definition=_definition(),
    )


async def test_installing_copies_what_the_listing_published(
    client: AsyncClient, acting_user, session, role_session, listing
):
    """Naming a listing and *also* sending a definition installs the
    listing's: provenance records what the server resolved, not what the
    request contained. Each install counts once, as a number rather than a
    record of who. What a listing needs decides whether it installs, and
    installing still takes the tool's create permission. The installed counts
    are not paged and leave authored dashboards out, and a routed session
    reads the catalog but cannot write it."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _enable(session, a.initiative)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )

    for name in ("First", "Second"):
        response = await client.post(
            a.g("/dashboards/"),
            headers=a.headers,
            json={
                "name": name,
                "initiative_id": a.initiative.id,
                "listing_uid": INSTALL_UID,
                "definition": _definition(widget_type="table"),
            },
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["listing_uid"] == INSTALL_UID
        assert body["listing_version"] == "1.0.0"
        assert body["definition"]["widgets"][0]["type"] == "stat"
        assert body["can"]["delete"] is True

    await session.refresh(listing)
    assert listing.installs_count == 2
    assert not hasattr(listing, "guild_id")

    compatible_uid = None
    for label, listed, status, detail in (
        ("needsa", None, 404, MarketplaceMessages.LISTING_NOT_FOUND),
        ("needsb", {"available": False}, 409, MarketplaceMessages.LISTING_UNAVAILABLE),
        # Refused rather than quietly installing an older version: the guild
        # would get something other than the listing page showed.
        (
            "needsc",
            {"min_app_version": "999.0.0"},
            409,
            MarketplaceMessages.LISTING_VERSION_INCOMPATIBLE,
        ),
        # A plug-in API contract this deployment does not serve, with words of
        # its own; one it serves installs.
        (
            "needsd",
            {"min_plugin_api": "99.0"},
            409,
            MarketplaceMessages.LISTING_PLUGIN_API_INCOMPATIBLE,
        ),
        (
            "needse",
            {"min_plugin_api": ".".join(PLUGIN_API_VERSION.split(".")[:2])},
            201,
            None,
        ),
    ):
        uid = marketplace_uid(label)
        if listed is not None:
            await create_marketplace_listing(
                session, uid=uid, public_id=f"tests.{label}", **listed
            )
        response = await client.post(
            a.g("/dashboards/"),
            headers=a.headers,
            json={
                "name": "Listed",
                "initiative_id": a.initiative.id,
                "listing_uid": uid,
            },
        )
        assert response.status_code == status, (label, response.text)
        if detail:
            assert response.json()["detail"] == detail, label
        if status == 201:
            compatible_uid = uid

    sneaky = await client.post(
        b.g("/dashboards/"),
        headers=b.headers,
        json={
            "name": "Sneaky",
            "initiative_id": a.initiative.id,
            "listing_uid": INSTALL_UID,
        },
    )
    assert sneaky.status_code == 403

    # A third install and an authored dashboard; only installs are counted,
    # and the literal path is not read as a dashboard id.
    await _install(client, a)
    authored = await client.post(
        a.g("/dashboards/"),
        headers=a.headers,
        json={
            "name": "Board",
            "initiative_id": a.initiative.id,
            "definition": _definition(),
        },
    )
    assert authored.status_code == 201, authored.text
    response = await client.get(
        a.g("/dashboards/installed-listings"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["counts"] == {INSTALL_UID: 3, compatible_uid: 1}

    # The install path reads the catalog under whatever role the request
    # already has, and that role's access to the catalog is read-only. Run
    # through the real login role rather than the superuser-backed session.
    routed = await role_session("app_user")
    await route_as(routed, user_id=a.user.id, guild_id=a.guild.id)
    found = (
        await routed.exec(
            text("SELECT public_id FROM public.marketplace_listings WHERE uid = :u"),
            params={"u": INSTALL_UID},
        )
    ).all()
    assert [row[0] for row in found] == ["tests.install"]

    with pytest.raises(DBAPIError):
        await routed.exec(
            text(
                "UPDATE public.marketplace_listings "
                "SET description = 'rewritten' WHERE uid = :u"
            ),
            params={"u": INSTALL_UID},
        )
    await routed.rollback()

    with pytest.raises(DBAPIError):
        await routed.exec(
            text(
                "INSERT INTO public.marketplace_listings "
                "(uid, public_id, kind, source, name, publisher, description, "
                " avatar_url, images, installs_count, available, created_at, "
                " updated_at) "
                "VALUES ('FAKE0000000001', 'tests.unwritable', 'dashboard', "
                "'registry', 'Unwritable', 'Tests', 'x', '/x.svg', '[]', 0, "
                "true, now(), now())"
            )
        )
    await routed.rollback()


async def test_a_new_version_waits_until_someone_who_writes_takes_it(
    client: AsyncClient, acting_user, session, listing
):
    """Upgrading re-pins one instance, only for someone with write on it,
    only from a listing and only to a later version; it re-runs the same
    normalization an edit does, so config never outlives its widget."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _enable(session, a.initiative)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    first = await _install(client, a)
    second = await _install(client, a)
    configured = await _install(client, a)

    current = await client.post(
        a.g(f"/dashboards/{first['id']}/upgrade"), headers=a.headers
    )
    assert current.status_code == 409
    assert current.json()["detail"] == MarketplaceMessages.ALREADY_LATEST_VERSION

    created = await client.post(
        a.g("/dashboards/"),
        headers=a.headers,
        json={
            "name": "Mine",
            "initiative_id": a.initiative.id,
            "definition": _definition(),
        },
    )
    authored = await client.post(
        a.g(f"/dashboards/{created.json()['id']}/upgrade"), headers=a.headers
    )
    assert authored.status_code == 409
    assert authored.json()["detail"] == MarketplaceMessages.NOT_INSTALLED_FROM_LISTING

    await client.patch(
        a.g(f"/dashboards/{configured['id']}"),
        headers=a.headers,
        json={"config": {"widgets": {"w1": {"counter_id": 7}}}},
    )

    await create_marketplace_listing(
        session,
        uid=INSTALL_UID,
        public_id="tests.install",
        version="2.0.0",
        definition=_definition(widget_type="table"),
    )

    # Untouched until someone here asks for it.
    body = (
        await client.get(a.g(f"/dashboards/{first['id']}"), headers=a.headers)
    ).json()
    assert body["listing_version"] == "1.0.0"
    assert body["definition"]["widgets"][0]["type"] == "stat"

    # The default grant is read; re-pinning is authoring.
    refused = await client.post(
        b.g(f"/dashboards/{first['id']}/upgrade"), headers=b.headers
    )
    assert refused.status_code == 403

    response = await client.post(
        a.g(f"/dashboards/{first['id']}/upgrade"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["listing_version"] == "2.0.0"
    assert response.json()["definition"]["widgets"][0]["type"] == "table"
    # The other install of the same listing is untouched — which is what makes
    # "install the new one alongside the old" a real strategy.
    other = await client.get(a.g(f"/dashboards/{second['id']}"), headers=a.headers)
    assert other.json()["listing_version"] == "1.0.0"

    # v3 renames the widget, so w1's config has nothing left to configure.
    await create_marketplace_listing(
        session,
        uid=INSTALL_UID,
        public_id="tests.install",
        version="3.0.0",
        definition={
            "widgets": [
                {
                    "id": "w9",
                    "type": "stat",
                    "binding": {
                        "source": "query",
                        "sql": "SELECT count(*) AS n FROM tasks",
                    },
                }
            ]
        },
    )
    response = await client.post(
        a.g(f"/dashboards/{configured['id']}/upgrade"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["config"]["widgets"] == {}
