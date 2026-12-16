"""The install dialog is the seat's consent.

``POST /plugins`` carries what the seat answered: the scopes it grants, where the
plug-in appears, and which built-in roles open it there. All of it lands with the
install in one transaction, under the same checks the separate scope and
placement routes apply, and anything refused leaves no install behind.
"""

import pytest
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import GuildMessages, GuildPluginMessages
from app.models.platform.guild import CommunityRole
from app.models.tenant.guild_plugin import GuildPlugin
from app.testing import (
    create_initiative,
    create_marketplace_listing,
    create_plugin_service_registration,
    marketplace_uid,
    route_session_to_guild,
    run_release,
)

SERVICE_ID = "tests.consentco"
SERVICE_UID = marketplace_uid("consentco")
CEILING = ["comments:read", "projects:read", "tags:read"]


def _definition(*, inside: bool = True) -> dict:
    """A service plug-in asking for three scopes, one of them above the ceiling,
    with a surface inside initiatives when ``inside``."""
    pages = [
        {
            "id": "board",
            "path": "/page/board",
            "scopes": ["initiative"] if inside else ["guild"],
            "name": {"en": "Board"},
        }
    ]
    return {
        "plugin_kind": "service",
        "service": {
            "public_id": SERVICE_ID,
            "protocol": 1,
            "scopes": ["comments:read", "projects:read", "projects:write"],
        },
        "features": ["pages"],
        "pages": pages,
        "default_name": "ConsentCo",
    }


@pytest.fixture
async def listing(session: AsyncSession):
    await create_plugin_service_registration(
        session,
        public_id=SERVICE_ID,
        base_url="https://consentco.example.test",
        listing_uid=SERVICE_UID,
        scope_ceiling=CEILING,
    )
    return await create_marketplace_listing(
        session,
        uid=SERVICE_UID,
        public_id=SERVICE_ID,
        kind="plugin",
        name="ConsentCo",
        definition=_definition(),
    )


async def _install(client: AsyncClient, actor, **body):
    return await client.post(
        actor.g("/plugins/"),
        headers=actor.headers,
        json={"listing_uid": SERVICE_UID, **body},
    )


async def _installs(session: AsyncSession, guild_id: int) -> list[GuildPlugin]:
    session.expunge_all()
    await route_session_to_guild(session, guild_id)
    return list((await session.exec(select(GuildPlugin))).all())


async def test_the_install_dialogs_answers_land_with_the_install_or_nothing_does(
    client: AsyncClient, acting_user, session: AsyncSession, listing
):
    """The listing says what the dialog asks, from the release its service
    runs rather than a newer one published. Granted scopes and placements
    land with the install; a scope not requested or above the ceiling, or an
    unknown initiative, is 422 and leaves no install. Only the seat installs."""
    a = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
    # Published, asking for tags:read too, but not rolled out to the service.
    await create_marketplace_listing(
        session,
        uid=SERVICE_UID,
        public_id=SERVICE_ID,
        kind="plugin",
        name="ConsentCo",
        version="1.1.0",
        definition=_wider(),
    )
    detail = await client.get(
        a.g(f"/marketplace/listings/by-uid/{SERVICE_UID}"), headers=a.headers
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["latest_version"]["version"] == "1.0.0"
    assert body["requested_scopes"] == [
        "projects:read",
        "projects:write",
        "comments:read",
    ]
    assert body["grantable_scopes"] == ["projects:read", "comments:read"]
    assert body["has_initiative_surfaces"] is True
    shelf = await client.get(
        a.g("/marketplace/listings"), params={"kind": "plugin"}, headers=a.headers
    )
    [card] = [item for item in shelf.json()["items"] if item["uid"] == SERVICE_UID]
    assert card["latest_version"]["version"] == "1.0.0"

    for answer, code in (
        ({"granted_scopes": ["tags:read"]}, GuildPluginMessages.SCOPE_NOT_REQUESTED),
        (
            {"granted_scopes": ["projects:write"]},
            GuildPluginMessages.SCOPE_ABOVE_CEILING,
        ),
        ({"placements": [987654]}, GuildPluginMessages.PLACEMENT_INVALID),
    ):
        response = await _install(client, a, **answer)
        assert response.status_code == 422, (answer, response.text)
        assert response.json()["code"] == code
    assert await _installs(session, a.guild.id) == []

    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    response = await _install(client, admin, granted_scopes=["projects:read"])
    assert response.status_code == 403
    assert response.json()["code"] == GuildMessages.COMMUNITY_SUPERADMIN_REQUIRED

    response = await _install(client, a)
    assert response.status_code == 201, response.text
    assert response.json()["granted_scopes"] == []
    assert response.json()["placed_initiative_ids"] == []

    b = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
    second = await create_initiative(session, b.guild, b.user, name="Second")
    response = await _install(
        client, b, granted_scopes=["projects:read", "comments:read"], placements="all"
    )
    assert response.status_code == 201, response.text
    assert response.json()["granted_scopes"] == ["comments:read", "projects:read"]
    assert response.json()["placed_initiative_ids"] == sorted(
        [b.initiative.id, second.id]
    )

    c = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
    await create_initiative(session, c.guild, c.user, name="Left out")
    response = await _install(client, c, placements=[c.initiative.id])
    assert response.status_code == 201, response.text
    assert response.json()["placed_initiative_ids"] == [c.initiative.id]
    assert response.json()["granted_scopes"] == []


#: What a plug-in adds to items: each is placed for roles like a page is.
ITEM_BLOCKS = {
    "field": {
        "features": ["fields"],
        "fields": [
            {
                "key": "estimate",
                "name": {"en": "Estimate"},
                "kind": "text",
                "on": ["task"],
            }
        ],
    },
    "part": {
        "features": ["parts"],
        "parts": [
            {
                "id": "summary",
                "name": {"en": "Summary"},
                "on": ["task"],
                "tree": {"type": "stack"},
            }
        ],
    },
    "action": {
        "features": ["actions"],
        "actions": [
            {
                "id": "ping",
                "name": {"en": "Ping"},
                "on": ["task"],
                "write": '{"set": {"pinged": now}}',
            }
        ],
    },
}


async def test_a_declarative_plugin_asks_at_the_top_of_its_manifest(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """A declarative plug-in asks for its read scopes at the top of its
    manifest, within the ceiling of the registration its listing applied. A
    plug-in with fields, sections or actions on items and no page has
    initiative surfaces, so the dialog asks about roles."""
    declared = {
        "declaredco": {
            "features": [],
            "hosts": ["api.declared.test"],
            "scopes": ["comments:read", "projects:read"],
        },
        **{
            f"fieldco{kind}": {
                "hosts": ["api.field.test"],
                "scopes": ["projects:read"],
                **block,
            }
            for kind, block in ITEM_BLOCKS.items()
        },
    }
    for label, definition in declared.items():
        await create_plugin_service_registration(
            session,
            public_id=f"tests.{label}",
            listing_uid=marketplace_uid(label),
            base_url=None,
            allowed_origins=[],
            jwks={},
            kind="declarative",
            scope_ceiling=["projects:read"],
        )
        await create_marketplace_listing(
            session,
            uid=marketplace_uid(label),
            public_id=f"tests.{label}",
            kind="plugin",
            name=label,
            definition={"plugin_kind": "service", **definition},
        )
    a = await acting_user(guild_role=CommunityRole.superadmin)
    uid = marketplace_uid("declaredco")

    detail = await client.get(
        a.g(f"/marketplace/listings/by-uid/{uid}"), headers=a.headers
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["requested_scopes"] == ["projects:read", "comments:read"]
    assert detail.json()["grantable_scopes"] == ["projects:read"]
    installed = await _install(
        client, a, listing_uid=uid, granted_scopes=["projects:read"]
    )
    assert installed.status_code == 201, installed.text
    assert installed.json()["granted_scopes"] == ["projects:read"]

    offenders = []
    for kind in ITEM_BLOCKS:
        detail = await client.get(
            a.g(f"/marketplace/listings/by-uid/{marketplace_uid(f'fieldco{kind}')}"),
            headers=a.headers,
        )
        if detail.status_code != 200 or not detail.json()["has_initiative_surfaces"]:
            offenders.append((kind, detail.status_code, detail.text))
    assert not offenders, offenders


async def test_the_seat_is_asked_when_the_plugin_it_uses_arrives(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """``plugins:<public_id>`` is asked when that plug-in is installed, not
    before, and removing it takes the grant back."""
    target_uid = marketplace_uid("gitco")
    caller_uid = marketplace_uid("callerco")
    await create_plugin_service_registration(
        session,
        public_id="tests.gitco",
        base_url="https://gitco.example.test",
        listing_uid=target_uid,
    )
    await create_marketplace_listing(
        session,
        uid=target_uid,
        public_id="tests.gitco",
        kind="plugin",
        name="GitCo",
        definition={
            "plugin_kind": "service",
            "service": {"public_id": "tests.gitco", "protocol": 1},
            "features": [],
        },
    )
    await create_plugin_service_registration(
        session,
        public_id="tests.callerco",
        base_url="https://callerco.example.test",
        listing_uid=caller_uid,
        scope_ceiling=["plugins:tests.gitco", "tags:read"],
    )
    await create_marketplace_listing(
        session,
        uid=caller_uid,
        public_id="tests.callerco",
        kind="plugin",
        name="CallerCo",
        definition={
            "plugin_kind": "service",
            "service": {
                "public_id": "tests.callerco",
                "protocol": 1,
                "scopes": [
                    "plugins:tests.gitco",
                    "plugins:tests.nameless",
                    "tags:read",
                ],
            },
            "features": [],
        },
    )
    a = await acting_user(guild_role=CommunityRole.superadmin)

    # Neither plug-in it uses is here, so neither is asked about.
    detail = await client.get(
        a.g(f"/marketplace/listings/by-uid/{caller_uid}"), headers=a.headers
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["requested_scopes"] == ["tags:read"]
    assert detail.json()["grantable_scopes"] == ["tags:read"]
    refused = await client.post(
        a.g("/plugins/"),
        headers=a.headers,
        json={"listing_uid": caller_uid, "granted_scopes": ["plugins:tests.gitco"]},
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == GuildPluginMessages.SCOPE_TARGET_NOT_INSTALLED
    installed = await client.post(
        a.g("/plugins/"),
        headers=a.headers,
        json={"listing_uid": caller_uid, "granted_scopes": ["tags:read"]},
    )
    assert installed.status_code == 201, installed.text
    caller_id = installed.json()["id"]

    # Installing GitCo asks whether CallerCo may use it.
    target = await client.get(
        a.g(f"/marketplace/listings/by-uid/{target_uid}"), headers=a.headers
    )
    assert target.json()["callers"] == [{"id": caller_id, "name": "CallerCo"}]
    target_install = await client.post(
        a.g("/plugins/"),
        headers=a.headers,
        json={"listing_uid": target_uid, "callers": [caller_id]},
    )
    assert target_install.status_code == 201, target_install.text
    read = await client.get(a.g(f"/plugins/{caller_id}"), headers=a.headers)
    assert read.json()["granted_scopes"] == ["plugins:tests.gitco", "tags:read"]
    assert read.json()["requested_scopes"] == ["tags:read", "plugins:tests.gitco"]
    assert read.json()["plugin_names"]["tests.gitco"] == "GitCo"

    # Removing GitCo takes it back, so installing it again asks again.
    removed = await client.delete(
        a.g(f"/plugins/{target_install.json()['id']}"), headers=a.headers
    )
    assert removed.status_code == 204, removed.text
    read = await client.get(a.g(f"/plugins/{caller_id}"), headers=a.headers)
    assert read.json()["granted_scopes"] == ["tags:read"]
    assert read.json()["requested_scopes"] == ["tags:read"]


def _wider(*, surfaces: bool = False) -> dict:
    """Version 1.1.0: asks for ``tags:read`` too, and a second surface inside
    initiatives when ``surfaces``."""
    definition = _definition()
    definition["service"]["scopes"] = [
        "comments:read",
        "projects:read",
        "projects:write",
        "tags:read",
    ]
    if surfaces:
        definition["pages"] = [
            *definition["pages"],
            {
                "id": "planner",
                "path": "/page/planner",
                "scopes": ["initiative"],
                "name": {"en": "Planner"},
            },
        ]
    return definition


async def test_the_detail_says_what_the_version_asks_for_or_why_it_cannot_run(
    client: AsyncClient, acting_user, session: AsyncSession, listing
):
    """A newer version its service runs is its pending update, with the scopes
    and surfaces it adds; one its service does not run yet, such as a version
    needing a plug-in API not served here, is neither offered nor refused."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    response = await _install(client, a, granted_scopes=["projects:read"])
    assert response.status_code == 201, response.text
    plugin_id = response.json()["id"]
    await create_marketplace_listing(
        session,
        uid=SERVICE_UID,
        public_id=SERVICE_ID,
        kind="plugin",
        name="ConsentCo",
        version="1.1.0",
        definition=_wider(surfaces=True),
    )
    await run_release(session, SERVICE_ID, "1.1.0")

    read = (await client.get(a.g(f"/plugins/{plugin_id}"), headers=a.headers)).json()

    assert read["update_version"] == "1.1.0"
    assert read["pending_update"] == {
        "version": "1.1.0",
        "added_scopes": ["tags:read"],
        "added_surfaces": [{"id": "planner", "name": {"en": "Planner"}}],
        "added_tables": [],
        "added_fields": [],
        "added_options": [],
        "added_actions": [],
        "dropped_fields": [],
        "dropped_options": [],
        "declined": False,
    }
    assert read["update_refused"] is None

    await create_marketplace_listing(
        session,
        uid=SERVICE_UID,
        public_id=SERVICE_ID,
        kind="plugin",
        name="ConsentCo",
        version="1.2.0",
        definition=_wider(surfaces=True),
        min_plugin_api="99.0",
    )
    read = (await client.get(a.g(f"/plugins/{plugin_id}"), headers=a.headers)).json()

    assert read["update_version"] == "1.1.0"
    assert read["update_refused"] is None


async def test_an_upgrade_asking_for_more_applies_only_with_the_seats_consent(
    client: AsyncClient, acting_user, session: AsyncSession, listing
):
    """Without consent the upgrade is 409 with what it asks and nothing
    changes; consent to another version is 409 and consent above the ceiling
    422. Consent applies the version and its grants. Declining keeps the
    version and is recorded; only the seat declines."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    b = await acting_user(guild_role=CommunityRole.superadmin)
    ids = {}
    for actor in (a, b):
        response = await _install(client, actor, granted_scopes=["projects:read"])
        assert response.status_code == 201, response.text
        ids[actor.guild.id] = response.json()["id"]
    await create_marketplace_listing(
        session,
        uid=SERVICE_UID,
        public_id=SERVICE_ID,
        kind="plugin",
        name="ConsentCo",
        version="1.1.0",
        definition=_wider(),
    )
    await run_release(session, SERVICE_ID, "1.1.0")
    upgrade = a.g(f"/plugins/{ids[a.guild.id]}/upgrade")

    response = await client.post(upgrade, headers=a.headers)
    assert response.status_code == 409, response.text
    refused = response.json()
    assert refused["code"] == GuildPluginMessages.UPGRADE_NEEDS_CONSENT
    assert refused["pending_update"] == {
        "version": "1.1.0",
        "added_scopes": ["tags:read"],
        "added_surfaces": [],
        "added_tables": [],
        "added_fields": [],
        "added_options": [],
        "added_actions": [],
        "dropped_fields": [],
        "dropped_options": [],
        "declined": False,
    }
    (plugin,) = await _installs(session, a.guild.id)
    assert plugin.listing_version == "1.0.0"

    response = await client.post(
        upgrade, headers=a.headers, json={"version": "1.0.5", "add_scopes": []}
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == (GuildPluginMessages.UPGRADE_VERSION_MOVED)
    response = await client.post(
        upgrade,
        headers=a.headers,
        json={"version": "1.1.0", "add_scopes": ["projects:write"]},
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == GuildPluginMessages.SCOPE_ABOVE_CEILING

    response = await client.post(
        upgrade,
        headers=a.headers,
        json={"version": "1.1.0", "add_scopes": ["tags:read"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["listing_version"] == "1.1.0"
    assert body["granted_scopes"] == ["projects:read", "tags:read"]
    assert body["pending_update"] is None

    decline = b.g(f"/plugins/{ids[b.guild.id]}/upgrade/decline")
    admin = await acting_user(guild_role=CommunityRole.admin, guild=b.guild)
    response = await client.post(
        decline, headers=admin.headers, json={"version": "1.1.0"}
    )
    assert response.status_code == 403

    response = await client.post(decline, headers=b.headers, json={"version": "1.1.0"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["listing_version"] == "1.0.0"
    assert body["pending_update"]["declined"] is True
    (plugin,) = await _installs(session, b.guild.id)
    assert plugin.declined_version == "1.1.0"
    moved = await client.post(decline, headers=b.headers, json={"version": "1.0.9"})
    assert moved.status_code == 409
    assert moved.json()["code"] == GuildPluginMessages.UPGRADE_VERSION_MOVED
