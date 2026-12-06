"""What a registration does to an installed plug-in.

Three statements only an operator can make, and this file is about what each one
does to a guild that never asked.

**Mandatory.** The deployment installs the plug-in into every guild, at creation and
by the boot sweep, and a guild admin can neither remove nor disable it. The
refusal is by name because the affordance is absent in the UI — a request that
arrives anyway is answered, not accepted.

**Its state.** Suspending a registration stops the plug-in in every guild, and
staff suspend, hold or delete it in one: suspended, on hold or deleted, the
community sees nothing of it, and it comes back as it was once it is active
again. It outranks ``mandatory``, because mandatory constrains guild admins
rather than the operator. A plug-in this server has not set up stays listed,
unavailable, which a community admin can act on.

**Clearing the flag.** Non-destructive by construction: whether an install is
mandatory is read from the registration every time, so a plug-in that stops being
compulsory becomes an ordinary one with the same row, the same configuration,
and nothing migrated.

The handoff mint is here too, because who may open a plug-in's surface is settled
by where the seat placed the plug-in and which roles it allowed there, under the
caller's real session — before any token exists — and because a deployment with
no signing key must fail closed rather than mint something no plug-in can verify.
So are the seat's own routes for placement and scopes.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.messages import (
    GuildMessages,
    GuildPluginMessages,
    InitiativeMessages,
    PluginServiceMessages,
)
from app.models.platform.guild import CommunityRole, CommunityStatus
from app.models.platform.publisher import Publisher
from app.models.tenant.custom_role import (
    CustomRole,
    CustomRoleMember,
    CustomRolePluginPermission,
)
from app.models.tenant.initiative import InitiativeRule
from app.services.marketplace.plugin_refs import (
    ensure_plugin_guild_ref,
    ensure_plugin_ref,
)
from app.services.marketplace.registration_lookup import invalidate_registrations
from app.services.tenant.guild_plugins import (
    placed_initiative_ids,
    set_placed_initiatives,
)
from app.services.tenant.initiatives import get_role_by_name
from app.testing import (
    create_guild_plugin,
    create_plugin_service_registration,
    create_webhook_subscription,
    marketplace_uid,
    route_session_to_guild,
    sealed_vendor_values,
    set_install_state,
)

SERVICE_ID = "tests.widgetco"
SERVICE_UID = marketplace_uid("widgetco")

# Generated once for this module: the mint needs a real Ed25519 key, and a
# deployment's own keypair is the one thing it will not improvise.
_SIGNING_KEY_PEM = (
    ed25519.Ed25519PrivateKey.generate()
    .private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    .decode("ascii")
)


def _service_definition(**overrides) -> dict:
    """A service plug-in declaring one surface for each case the handoff decides."""
    definition = {
        "plugin_kind": "service",
        "service": {
            "public_id": SERVICE_ID,
            "protocol": 1,
            "scopes": ["comments:read", "projects:read", "projects:write"],
        },
        "features": ["pages"],
        "pages": [
            {
                "id": "board",
                "path": "/embed/board",
                "name": {"en": "Board"},
            },
            {
                "id": "console",
                "path": "/embed/console",
                "permission": "console",
                "name": {"en": "Console"},
            },
            {
                "id": "runs",
                "path": "/embed/runs",
                "scopes": ["community", "initiative"],
                "name": {"en": "Runs"},
            },
            {
                "id": "inside",
                "path": "/embed/inside",
                "scopes": ["initiative"],
                "name": {"en": "Inside"},
            },
            {
                "id": "settings",
                "path": "/embed/settings",
                "scopes": ["initiative"],
                "permission": "settings",
                "name": {"en": "Settings"},
            },
        ],
        "permissions": [
            {"id": "console", "level": "community", "name": {"en": "Console"}},
            {"id": "settings", "level": "initiative", "name": {"en": "Settings"}},
        ],
        "default_name": "WidgetCo",
    }
    definition.update(overrides)
    return definition


@pytest.fixture(autouse=True)
def signing_key(monkeypatch):
    monkeypatch.setattr(
        settings, "PLUGIN_PLATFORM_SIGNING_PRIVATE_KEY_PEM", _SIGNING_KEY_PEM
    )
    monkeypatch.setattr(settings, "PLUGIN_PLATFORM_SIGNING_KEY_ID", "test-key")


@pytest.fixture
async def registration(session: AsyncSession):
    return await create_plugin_service_registration(
        session,
        public_id=SERVICE_ID,
        base_url="https://widgetco.example.test",
        allowed_origins=["https://widgetco.example.test"],
        listing_uid=SERVICE_UID,
    )


async def _installed(session: AsyncSession, actor, *, placed: Sequence[int] = ()):
    """The install, placed in ``placed`` the way the seat places it."""
    plugin = await create_guild_plugin(
        session,
        actor.guild,
        actor.user,
        definition=_service_definition(),
        listing_uid=SERVICE_UID,
        name="WidgetCo",
    )
    if placed:
        await route_session_to_guild(session, actor.guild.id)
        await set_placed_initiatives(session, plugin, set(placed))
        await session.commit()
    return plugin


async def _role_id(session: AsyncSession, actor, initiative_id: int, name: str) -> int:
    """One built-in role of one initiative, by name."""
    await route_session_to_guild(session, actor.guild.id)
    role = await get_role_by_name(session, initiative_id=initiative_id, role_name=name)
    assert role is not None and role.id is not None
    return role.id


async def _allow(session: AsyncSession, actor, plugin, initiative_id: int, *names: str):
    """Place ``plug-in`` in one initiative, where exactly the named roles hold
    its ``use`` by a rule of their own."""
    role_ids = [await _role_id(session, actor, initiative_id, name) for name in names]
    await route_session_to_guild(session, actor.guild.id)
    placed = await placed_initiative_ids(session, plugin.id)
    await set_placed_initiatives(session, plugin, placed | {initiative_id})
    for role_id in role_ids:
        session.add(
            InitiativeRule(
                initiative_id=initiative_id,
                initiative_role_id=role_id,
                install_id=plugin.id,
                key="use",
                enabled=True,
            )
        )
    await session.commit()


async def _mark(session: AsyncSession, row, **fields):
    """Change what the operator declared, and drop the cached snapshot."""
    for key, value in fields.items():
        setattr(row, key, value)
    session.add(row)
    await session.commit()
    invalidate_registrations()


#: Two ways a registration that is not suspended is still not live.
NOT_LIVE = ("no key set", "publisher off")


async def _take_out_of_service(session: AsyncSession, registration, how: str):
    """Leave ``registration`` not suspended but not live, ``how`` names."""
    if how == "no key set":
        await _mark(session, registration, jwks=None)
        return
    publisher = await session.get(Publisher, registration.publisher_id)
    await _mark(session, publisher, enabled=False)


# ---------------------------------------------------------------------------
# What an install reports about its registration
# ---------------------------------------------------------------------------


async def test_a_plugin_out_of_service_here_is_invisible_until_it_is_back(
    client: AsyncClient, acting_user, session: AsyncSession, registration
):
    """Suspended everywhere, or suspended, on hold or deleted here: its list,
    its read and its page, settings included. The install stays — this is a
    stop, not a teardown — and comes back as it was. A read-only one is shown as
    read-only. Availability is the one definition of live: not suspended, its
    publisher switched on, and a key set to verify against; the mint reads the
    same definition as the data plane."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _installed(session, a)

    for how in ("everywhere", "suspended", "on_hold", "deleted"):
        if how == "everywhere":
            await _mark(session, registration, suspended_at=datetime.now(UTC))
        else:
            await set_install_state(
                session,
                a.guild.id,
                plugin.id,
                **({"suspended": True} if how == "suspended" else {"status": how}),
            )

        items = (await client.get(a.g("/plugins/"), headers=a.headers)).json()["items"]
        assert items == [], how
        read = await client.get(a.g(f"/plugins/{plugin.id}"), headers=a.headers)
        assert read.status_code == 404, how
        assert read.json()["detail"] == GuildPluginMessages.NOT_FOUND
        opened = await client.post(
            a.g(f"/plugins/{plugin.id}/handoff/board"), headers=a.headers
        )
        assert opened.status_code == 404, how

        if how == "everywhere":
            await _mark(session, registration, suspended_at=None)
        else:
            await set_install_state(
                session, a.guild.id, plugin.id, suspended=False, status="active"
            )
        items = (await client.get(a.g("/plugins/"), headers=a.headers)).json()["items"]
        assert [
            (item["id"], item["name"], item["available"], item["mandatory"])
            for item in items
        ] == [(plugin.id, "WidgetCo", True, False)], how

    await set_install_state(session, a.guild.id, plugin.id, status="read_only")
    items = (await client.get(a.g("/plugins/"), headers=a.headers)).json()["items"]
    assert [(item["read_only"], item["available"]) for item in items] == [(True, True)]
    await set_install_state(session, a.guild.id, plugin.id, status="active")

    jwks = registration.jwks
    for how in NOT_LIVE:
        await _take_out_of_service(session, registration, how)
        items = (await client.get(a.g("/plugins/"), headers=a.headers)).json()["items"]
        assert [item["available"] for item in items] == [False], how
        response = await client.post(
            a.g(f"/plugins/{plugin.id}/handoff/board"), headers=a.headers
        )
        assert response.status_code == 409, how
        assert response.json()["detail"] == GuildPluginMessages.SERVICE_NOT_REGISTERED

        await _mark(session, registration, jwks=jwks)
        publisher = await session.get(Publisher, registration.publisher_id)
        await _mark(session, publisher, enabled=True)


async def test_an_unregistered_service_plugin_is_unavailable_and_mints_nothing(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """Installed here, wired up nowhere: nothing it offers can be reached, and
    the read says so rather than showing a working plug-in, with nothing
    grantable. A state staff gave it holds all the same."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _installed(session, a)

    items = (await client.get(a.g("/plugins/"), headers=a.headers)).json()["items"]
    assert [item["available"] for item in items] == [False]
    read = (await client.get(a.g(f"/plugins/{plugin.id}"), headers=a.headers)).json()
    assert read["requested_scopes"] == [
        "projects:read",
        "projects:write",
        "comments:read",
    ]
    assert read["grantable_scopes"] == []
    response = await client.post(
        a.g(f"/plugins/{plugin.id}/handoff/board"), headers=a.headers
    )
    assert response.status_code == 409
    assert response.json()["detail"] == GuildPluginMessages.SERVICE_NOT_REGISTERED

    await set_install_state(session, a.guild.id, plugin.id, status="on_hold")
    items = (await client.get(a.g("/plugins/"), headers=a.headers)).json()["items"]
    assert items == []


# ---------------------------------------------------------------------------
# Mandatory plug-ins
# ---------------------------------------------------------------------------


async def test_a_mandatory_plugin_is_renamed_but_stays_until_the_flag_is_cleared(
    client: AsyncClient, acting_user, session: AsyncSession, registration
):
    """A guild may call it whatever it likes; what it cannot do is make it go
    away. Mandatory constrains guild admins, not the operator: a suspended
    registration stops a mandatory plug-in exactly like any other. Nothing is
    deleted when a plug-in stops being compulsory: the same install becomes an
    ordinary one a guild admin may now remove, and removing it switches off the
    webhook subscriptions it registered, and only those."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _installed(session, a)
    await _mark(session, registration, mandatory=True)

    response = await client.delete(a.g(f"/plugins/{plugin.id}"), headers=a.headers)
    assert response.status_code == 409
    assert response.json()["detail"] == GuildPluginMessages.MANDATORY
    response = await client.patch(
        a.g(f"/plugins/{plugin.id}"), headers=a.headers, json={"enabled": False}
    )
    assert response.status_code == 409
    assert response.json()["detail"] == GuildPluginMessages.MANDATORY
    response = await client.patch(
        a.g(f"/plugins/{plugin.id}"), headers=a.headers, json={"name": "Ours"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Ours"
    assert response.json()["mandatory"] is True
    assert response.json()["enabled"] is True

    await _mark(session, registration, suspended_at=datetime.now(UTC))
    read = await client.get(a.g(f"/plugins/{plugin.id}"), headers=a.headers)
    assert read.status_code == 404
    opened = await client.post(
        a.g(f"/plugins/{plugin.id}/handoff/board"), headers=a.headers
    )
    assert opened.status_code == 404

    await _mark(session, registration, suspended_at=None, mandatory=False)
    read = (await client.get(a.g(f"/plugins/{plugin.id}"), headers=a.headers)).json()
    assert read["mandatory"] is False
    assert read["name"] == "Ours"

    theirs = await create_webhook_subscription(
        session, a.guild, a.user, plugin_install_id=plugin.id
    )
    # A member's own, registered against a URL of their own: nothing to do with
    # this install, and untouched by its removal.
    mine = await create_webhook_subscription(session, a.guild, a.user)
    removed = await client.delete(a.g(f"/plugins/{plugin.id}"), headers=a.headers)
    assert removed.status_code == 204, removed.text
    await session.refresh(theirs)
    await session.refresh(mine)
    assert theirs.active is False
    assert mine.active is True


# ---------------------------------------------------------------------------
# The page handoff
# ---------------------------------------------------------------------------


async def test_who_opens_a_community_level_surface_and_what_its_token_says(
    client: AsyncClient,
    acting_user,
    session: AsyncSession,
    registration,
    monkeypatch,
):
    """At the community level a surface's permission is held as an admin
    surface is: a member holds none, the admin rung holds every one, and a
    custom role on it keeps the ones it lists. This route names no initiative,
    so a surface declared only for one is not found here, and no initiative
    role reaches the ones it does render. The token names the guild, the
    install and the surface, and nothing else about the person; the iframe is
    built from the address the operator published; and a deployment with no
    signing key refuses rather than minting a token no plug-in can verify."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _installed(session, a)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    narrowed = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    pm = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=True
    )
    await route_session_to_guild(session, a.guild.id)
    role = CustomRole(name="Boards", base_rung="admin", surfaces=[])
    session.add(role)
    await session.flush()
    session.add(CustomRoleMember(user_id=narrowed.user.id, role_id=role.id))
    session.add(
        CustomRolePluginPermission(
            role_id=role.id, install_id=plugin.id, permission="use"
        )
    )
    await session.commit()

    for surface in ("board", "console"):
        response = await client.post(
            member.g(f"/plugins/{plugin.id}/handoff/{surface}"), headers=member.headers
        )
        assert response.status_code == 403, surface
        assert response.json()["detail"] == (
            GuildPluginMessages.SURFACE_PERMISSION_REQUIRED
        )

    response = await client.post(
        a.g(f"/plugins/{plugin.id}/handoff/board"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["page_url"] == "https://widgetco.example.test/embed/board"
    assert body["allowed_origins"] == ["https://widgetco.example.test"]
    assert body["audience"] == f"initiative-plugin:{SERVICE_ID}"
    assert body["expires_in_seconds"] == 60
    assert body["handoff_token"]
    claims = jwt.decode(
        body["handoff_token"],
        options={"verify_signature": False},
        audience=body["audience"],
    )
    # The guild by reference for the same reason as the subject below: an index
    # names a row to us, not an entity to somebody else.
    assert claims["community_ref"] == await ensure_plugin_guild_ref(
        guild_id=a.guild.id, public_id=plugin.definition["service"]["public_id"]
    )
    assert "guild_id" not in claims
    # Where the community stands, which every token carries.
    assert claims["community_status"] == "active"
    assert claims["plugin_install_id"] == plugin.id
    assert claims["surface_id"] == "board"
    assert claims["jti"]
    assert "email" not in claims and "guild_role" not in claims
    assert jwt.get_unverified_header(body["handoff_token"])["typ"] == (
        "initiative-handoff+jwt"
    )
    # Whether the viewer administers the community, and no other role.
    assert claims["community_admin"] is True
    # Opened at community level, there is no initiative to moderate.
    assert "initiative_id" not in claims
    assert "initiative_moderator" not in claims
    # The subject is pairwise (OIDC Core §8.1): it names the member to this
    # install and is not the row id, so a plug-in storing `sub` as its key for a
    # person is not storing something another plug-in would recognize.
    assert claims["sub"] != str(a.user.id)
    assert claims["sub"] == await ensure_plugin_ref(
        guild_id=a.guild.id,
        public_id=plugin.definition["service"]["public_id"],
        user_id=a.user.id,
    )

    response = await client.post(
        a.g(f"/plugins/{plugin.id}/handoff/console"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    for surface, status in (("board", 200), ("console", 403)):
        response = await client.post(
            narrowed.g(f"/plugins/{plugin.id}/handoff/{surface}"),
            headers=narrowed.headers,
        )
        assert response.status_code == status, surface

    for actor, surface in ((member, "inside"), (a, "inside"), (a, "nope")):
        response = await client.post(
            actor.g(f"/plugins/{plugin.id}/handoff/{surface}"), headers=actor.headers
        )
        assert response.status_code == 404, response.text
        assert response.json()["detail"] == GuildPluginMessages.SURFACE_NOT_FOUND

    # The surface renders in both scopes. Inside an initiative the initiative's
    # roles decide; out here the community's.
    response = await client.post(
        pm.g(f"/plugins/{plugin.id}/handoff/runs"), headers=pm.headers
    )
    assert response.status_code == 403
    assert response.json()["detail"] == GuildPluginMessages.SURFACE_PERMISSION_REQUIRED
    # The guild admin opens it, and the token names no initiative: absent
    # rather than null, so "which initiative is this?" has one answer.
    response = await client.post(
        a.g(f"/plugins/{plugin.id}/handoff/runs"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "initiative_id" not in jwt.decode(
        body["handoff_token"],
        options={"verify_signature": False},
        audience=body["audience"],
    )

    # A deployment may call a plug-in somewhere a browser cannot reach.
    await _mark(
        session,
        registration,
        base_url="http://widgetco.internal:8200",
        page_origin="https://widgetco.example.test",
    )
    response = await client.post(
        a.g(f"/plugins/{plugin.id}/handoff/board"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["page_url"] == "https://widgetco.example.test/embed/board"

    monkeypatch.setattr(settings, "PLUGIN_PLATFORM_SIGNING_PRIVATE_KEY_PEM", None)
    response = await client.post(
        a.g(f"/plugins/{plugin.id}/handoff/board"), headers=a.headers
    )
    assert response.status_code == 503
    assert response.json()["detail"] == PluginServiceMessages.SIGNING_NOT_CONFIGURED
    monkeypatch.setattr(
        settings, "PLUGIN_PLATFORM_SIGNING_PRIVATE_KEY_PEM", _SIGNING_KEY_PEM
    )

    # The community's standing is read at each mint.
    a.guild.status = CommunityStatus.read_only.value
    session.add(a.guild)
    await session.commit()
    body = (
        await client.post(a.g(f"/plugins/{plugin.id}/handoff/board"), headers=a.headers)
    ).json()
    claims = jwt.decode(
        body["handoff_token"],
        options={"verify_signature": False},
        audience=body["audience"],
    )
    assert claims["community_status"] == "read_only"


class TestInitiativeHandoff:
    """The same install, opened from inside one initiative.

    The gates stack here: the initiative has to be one the caller can reach,
    the surface has to have asked to render in an initiative, the seat has to
    have placed the plug-in there, and the caller's role there has to hold the
    permission the surface names, as a manager's always does — or the caller
    be a guild admin.
    """

    @staticmethod
    def _claims(body: dict) -> dict:
        return jwt.decode(
            body["handoff_token"],
            options={"verify_signature": False},
            audience=body["audience"],
        )

    @staticmethod
    def _path(actor, initiative_id: int, plugin_id: int, surface: str) -> str:
        return actor.g(
            f"/initiatives/{initiative_id}/plugins/{plugin_id}/handoff/{surface}"
        )

    async def _member(self, acting_user, a, role: str = "member"):
        return await acting_user(
            guild_role=CommunityRole.member,
            guild=a.guild,
            initiative=a.initiative,
            initiative_role=role,
        )

    async def test_the_gates_stack_inside_an_initiative(
        self, client: AsyncClient, acting_user, session: AsyncSession, registration
    ):
        a = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
        plugin = await _installed(session, a)
        member = await self._member(acting_user, a)
        moderator = await self._member(acting_user, a, "moderator")
        manager = await self._member(acting_user, a, "project_manager")
        # An admin rung below the seat, holding only a member's role here.
        admin = await acting_user(
            guild_role=CommunityRole.admin,
            guild=a.guild,
            initiative=a.initiative,
            initiative_role="member",
        )
        outside_admin = await acting_user(
            guild_role=CommunityRole.superadmin, guild=a.guild
        )
        outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
        elsewhere = await acting_user(
            guild_role=CommunityRole.member, guild=a.guild, initiative=True
        )

        # Not placed is not found, for the admin as much as for anyone: the
        # seat's answer to where the plug-in belongs, not a rule about who.
        for actor in (member, a):
            response = await client.post(
                self._path(a, a.initiative.id, plugin.id, "inside"),
                headers=actor.headers,
            )
            assert response.status_code == 404, response.text
            assert response.json()["detail"] == GuildPluginMessages.SURFACE_NOT_FOUND

        await _allow(session, a, plugin, a.initiative.id)

        # No rule says, and the plug-in starts members without ``use``, so a
        # plain member is refused — and told it is their role, not the plug-in.
        for surface in ("inside", "runs"):
            response = await client.post(
                self._path(a, a.initiative.id, plugin.id, surface),
                headers=member.headers,
            )
            assert response.status_code == 403, surface
            assert response.json()["detail"] == (
                GuildPluginMessages.SURFACE_PERMISSION_REQUIRED
            )
        # An initiative's managers and admins always hold it.
        for actor, status in ((moderator, 200), (a, 200), (member, 403)):
            response = await client.post(
                self._path(a, a.initiative.id, plugin.id, "settings"),
                headers=actor.headers,
            )
            assert response.status_code == status, response.text

        response = await client.post(
            self._path(a, a.initiative.id, plugin.id, "inside"),
            headers=moderator.headers,
        )
        assert response.status_code == 200, response.text
        claims = self._claims(response.json())
        assert claims["initiative_moderator"] is True
        assert claims["community_admin"] is False
        assert claims["permissions"] == ["use", "settings"]

        # The claim is the standing's admin leg, not the seat.
        response = await client.post(
            self._path(a, a.initiative.id, plugin.id, "runs"), headers=admin.headers
        )
        assert response.status_code == 200, response.text
        assert self._claims(response.json())["community_admin"] is True

        # The route's answer, not the caller's — so a plug-in can scope what it
        # shows without trusting a parameter or asking a second question.
        response = await client.post(
            self._path(a, a.initiative.id, plugin.id, "runs"), headers=a.headers
        )
        assert response.status_code == 200, response.text
        claims = self._claims(response.json())
        assert claims["initiative_id"] == a.initiative.id
        assert claims["community_ref"] == await ensure_plugin_guild_ref(
            guild_id=a.guild.id, public_id=plugin.definition["service"]["public_id"]
        )
        assert "guild_id" not in claims
        assert claims["plugin_install_id"] == plugin.id
        assert claims["surface_id"] == "runs"

        # A surface that never asked to render in an initiative must not pick
        # one up as a claim.
        for surface in ("board", "console"):
            response = await client.post(
                self._path(a, a.initiative.id, plugin.id, surface), headers=a.headers
            )
            assert response.status_code == 404, response.text
            assert response.json()["detail"] == GuildPluginMessages.SURFACE_NOT_FOUND

        # Nothing blocks a guild admin inside their own guild — not initiative
        # membership, and not the roles a placement allows.
        response = await client.post(
            self._path(a, a.initiative.id, plugin.id, "runs"),
            headers=outside_admin.headers,
        )
        assert response.status_code == 200, response.text

        # Opening a surface in an initiative means reaching the initiative,
        # under the same scope rule that governs its content; a role in another
        # initiative says nothing about this one.
        for actor, surface in ((outsider, "inside"), (elsewhere, "runs")):
            response = await client.post(
                self._path(a, a.initiative.id, plugin.id, surface),
                headers=actor.headers,
            )
            assert response.status_code == 404
            assert response.json()["detail"] == InitiativeMessages.NOT_FOUND

        await _allow(session, a, plugin, a.initiative.id, "member")
        response = await client.post(
            self._path(a, a.initiative.id, plugin.id, "inside"), headers=member.headers
        )
        assert response.status_code == 200, response.text
        claims = self._claims(response.json())
        assert claims["initiative_id"] == a.initiative.id
        # A member opening it by their role does not administer the community
        # or moderate the initiative, and the token says so, with what they
        # hold of the plug-in here.
        assert claims["community_admin"] is False
        assert claims["initiative_moderator"] is False
        assert claims["permissions"] == ["use"]
        # Holding ``use`` is not holding the permission a surface names.
        response = await client.post(
            self._path(a, a.initiative.id, plugin.id, "settings"),
            headers=member.headers,
        )
        assert response.status_code == 403
        assert response.json()["detail"] == (
            GuildPluginMessages.SURFACE_PERMISSION_REQUIRED
        )

        # A project manager manages the initiative without "Full access", and
        # moderating takes both.
        await _allow(session, a, plugin, a.initiative.id, "project_manager")
        response = await client.post(
            self._path(a, a.initiative.id, plugin.id, "inside"), headers=manager.headers
        )
        assert response.status_code == 200, response.text
        assert self._claims(response.json())["initiative_moderator"] is False


async def test_the_read_says_where_each_surface_opens_as_the_handoff_decides(
    client: AsyncClient, acting_user, session: AsyncSession, registration
):
    """Computed by the same decision the handoff makes, so each answer is
    checked against the handoff for the same viewer; a member is offered only
    the placements they hold a role in."""
    a = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
    plugin = await _installed(session, a)
    await _allow(session, a, plugin, a.initiative.id, "member")
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    surfaces = ("board", "console", "runs", "inside", "settings")

    for actor in (member, a):
        read = (
            await client.get(actor.g(f"/plugins/{plugin.id}"), headers=actor.headers)
        ).json()
        access = {one["surface_id"]: one for one in read["surface_access"]}
        assert set(access) == set(surfaces)
        if actor is member:
            assert access["inside"]["openable_initiatives"] == [a.initiative.id]
            assert access["runs"]["openable_initiatives"] == [a.initiative.id]
            assert access["runs"]["openable_community_wide"] is False
            assert access["settings"]["openable_initiatives"] == []
            assert access["board"]["openable_community_wide"] is False
        else:
            assert access["settings"]["openable_initiatives"] == [a.initiative.id]
            assert access["board"]["openable_community_wide"] is True
        for surface in surfaces:
            guild_wide = await client.post(
                actor.g(f"/plugins/{plugin.id}/handoff/{surface}"),
                headers=actor.headers,
            )
            assert (guild_wide.status_code == 200) is access[surface][
                "openable_community_wide"
            ], (surface, guild_wide.text)
            inside = await client.post(
                actor.g(
                    f"/initiatives/{a.initiative.id}/plugins/{plugin.id}/handoff/{surface}"
                ),
                headers=actor.headers,
            )
            assert (inside.status_code == 200) is (
                a.initiative.id in access[surface]["openable_initiatives"]
            ), (surface, inside.text)


async def test_the_seat_places_it_in_initiatives_this_guild_has(
    client: AsyncClient, acting_user, session: AsyncSession, registration
):
    """Placement is the seat's answer to where a plug-in belongs, not an
    audience rule — so unlike the roles a placement allows, it reads the same
    for a guild admin as for anyone else, the admin who placed it included. It
    leaves the guild-wide surface alone.

    An initiative it names is stated as an id this guild has no initiative for,
    rather than one borrowed from another guild: initiative ids are per-guild,
    so the two guilds' numbering can coincide and a borrowed id would only be
    refused when the numbers happened to differ."""
    a = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
    other = await acting_user(
        guild_role=CommunityRole.superadmin, guild=a.guild, initiative=True
    )
    plugin = await _installed(session, a)
    url = a.g(f"/plugins/{plugin.id}")

    response = await client.patch(
        url,
        headers=a.headers,
        json={"placed_initiative_ids": [a.initiative.id + 10_000]},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == GuildPluginMessages.PLACEMENT_INVALID

    response = await client.patch(
        url, headers=a.headers, json={"placed_initiative_ids": [a.initiative.id]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["placed_initiative_ids"] == [a.initiative.id]
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    detail = (
        await client.get(admin.g(f"/plugins/{plugin.id}"), headers=admin.headers)
    ).json()
    assert detail["placed_initiative_ids"] == [a.initiative.id]
    # A change that leaves placement out leaves it alone.
    response = await client.patch(url, headers=a.headers, json={"name": "Renamed"})
    assert response.status_code == 200, response.text
    assert response.json()["placed_initiative_ids"] == [a.initiative.id]

    response = await client.patch(
        url, headers=a.headers, json={"placed_initiative_ids": [other.initiative.id]}
    )
    assert response.status_code == 200, response.text
    placed = await client.post(
        a.g(f"/initiatives/{other.initiative.id}/plugins/{plugin.id}/handoff/runs"),
        headers=a.headers,
    )
    assert placed.status_code == 200, placed.text
    elsewhere = await client.post(
        a.g(f"/initiatives/{a.initiative.id}/plugins/{plugin.id}/handoff/runs"),
        headers=a.headers,
    )
    assert elsewhere.status_code == 404
    assert elsewhere.json()["detail"] == GuildPluginMessages.SURFACE_NOT_FOUND

    await client.patch(url, headers=a.headers, json={"placed_initiative_ids": []})
    response = await client.post(
        a.g(f"/plugins/{plugin.id}/handoff/runs"), headers=a.headers
    )
    assert response.status_code == 200, response.text

    # Every initiative takes in each new one; a list, even of every one,
    # does not.
    async def placed_in_new(name: str) -> bool:
        made = await client.post(
            a.g("/initiatives/"), headers=a.headers, json={"name": name}
        )
        assert made.status_code == 201, made.text
        detail = (await client.get(url, headers=a.headers)).json()
        return made.json()["id"] in detail["placed_initiative_ids"]

    response = await client.patch(
        url, headers=a.headers, json={"placed_initiative_ids": "all"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["every_initiative"] is True
    assert {a.initiative.id, other.initiative.id} <= set(
        response.json()["placed_initiative_ids"]
    )
    assert await placed_in_new("Later")

    everything = (await client.get(url, headers=a.headers)).json()
    response = await client.patch(
        url,
        headers=a.headers,
        json={"placed_initiative_ids": everything["placed_initiative_ids"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["every_initiative"] is False
    assert not await placed_in_new("Later still")


async def test_the_seat_grants_a_subset_of_what_is_requested_and_allowed(
    client: AsyncClient, acting_user, session: AsyncSession, registration
):
    """Within what the deployment allows it. ``projects:write`` is requested
    and above the ceiling, so it is requested but not grantable; ``tags:read``
    is allowed but never asked for, so it is neither."""
    a = await acting_user(guild_role=CommunityRole.superadmin)
    plugin = await _installed(session, a)
    await _mark(
        session,
        registration,
        scope_ceiling=["comments:read", "projects:read", "tags:read"],
    )
    url = f"/plugins/{plugin.id}/scopes"

    read = (await client.get(a.g(f"/plugins/{plugin.id}"), headers=a.headers)).json()
    assert read["requested_scopes"] == [
        "projects:read",
        "projects:write",
        "comments:read",
    ]
    assert read["grantable_scopes"] == ["projects:read", "comments:read"]
    # The list read stays without them.
    listed = (await client.get(a.g("/plugins/"), headers=a.headers)).json()
    assert "requested_scopes" not in listed["items"][0]

    for role in (CommunityRole.admin, CommunityRole.member):
        actor = await acting_user(guild_role=role, guild=a.guild)
        response = await client.put(
            actor.g(url), headers=actor.headers, json={"granted": ["projects:read"]}
        )
        assert response.status_code == 403, role
        assert response.json()["detail"] == GuildMessages.COMMUNITY_SUPERADMIN_REQUIRED

    for granted, code in (
        # Within the ceiling, but the plug-in never asked.
        ("tags:read", GuildPluginMessages.SCOPE_NOT_REQUESTED),
        # Requested, but the deployment does not allow it.
        ("projects:write", GuildPluginMessages.SCOPE_ABOVE_CEILING),
    ):
        response = await client.put(
            a.g(url), headers=a.headers, json={"granted": [granted]}
        )
        assert response.status_code == 422, granted
        assert response.json()["detail"] == code

    response = await client.put(
        a.g(url),
        headers=a.headers,
        json={"granted": ["projects:read", "comments:read"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["granted_scopes"] == ["comments:read", "projects:read"]
    withdrawn = await client.put(a.g(url), headers=a.headers, json={"granted": []})
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["granted_scopes"] == []


# ---------------------------------------------------------------------------
# Starting a member's vendor flow
# ---------------------------------------------------------------------------

#: A plug-in with one connection a member makes through the vendor.
CONNECT_DEFINITION: dict[str, Any] = {
    "plugin_kind": "service",
    "service": {"public_id": SERVICE_ID, "protocol": 1},
    "features": [],
    "connections": [
        {
            "id": "github",
            "scope": "interactive",
            "label": {"en": "GitHub"},
            "fields": [
                {
                    "key": "login",
                    "type": "string",
                    "label": {"en": "Login"},
                    "managed": True,
                }
            ],
            "flow": {
                "type": "oauth2",
                "authorize_url": "https://github.test/login/oauth/authorize",
                "token_url": "https://github.test/login/oauth/access_token",
                "client_id": "{vendor.client_id}",
                "client_secret": "{vendor.client_secret}",
                "after_connect": True,
            },
        }
    ],
}


async def test_only_a_live_registration_sends_a_member_to_the_vendor(
    client: AsyncClient, acting_user, session: AsyncSession, registration
):
    """A member is sent to the vendor only while the plug-in's service is
    registered and live here. The address itself is pinned in
    ``guild_plugin_connections_test`` and the whole trip in
    ``plugin_connection_flows_test``."""
    await _mark(
        session,
        registration,
        vendor_values=sealed_vendor_values(
            {"client_id": "client-123", "client_secret": "client-secret-456"}
        ),
    )
    a = await acting_user(guild_role=CommunityRole.superadmin)
    nowhere = await create_guild_plugin(
        session,
        a.guild,
        a.user,
        definition={
            **CONNECT_DEFINITION,
            "service": {"public_id": "tests.nowhere", "protocol": 1},
        },
        listing_uid=marketplace_uid("nowhere"),
    )
    response = await client.post(
        a.g(f"/plugins/{nowhere.id}/connections/github/connect"), headers=a.headers
    )
    assert response.status_code == 409
    assert response.json()["detail"] == GuildPluginMessages.SERVICE_NOT_REGISTERED

    plugin = await create_guild_plugin(
        session,
        a.guild,
        a.user,
        definition=CONNECT_DEFINITION,
        listing_uid=SERVICE_UID,
    )
    await _mark(session, registration, suspended_at=datetime.now(UTC))
    response = await client.post(
        a.g(f"/plugins/{plugin.id}/connections/github/connect"), headers=a.headers
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# A plug-in's minimum age, per person
# ---------------------------------------------------------------------------


class TestMinimumAge:
    """Who may use an age-limited plug-in is decided per person, against their
    kept date of birth and the country their request comes from. Installs are
    never refused for it."""

    @pytest.fixture(autouse=True)
    def country_header(self, monkeypatch):
        monkeypatch.setattr(settings, "CLIENT_COUNTRY_HEADER", "CF-IPCountry")

    async def _aged(self, session: AsyncSession, actor, years: int | None):
        """An age-limited install, and ``actor`` with a date of birth ``years``
        ago (or none)."""
        from datetime import datetime

        from app.db.session import SystemSessionLocal
        from app.services.platform import users as users_service

        plugin = await create_guild_plugin(
            session,
            actor.guild,
            actor.user,
            definition=_service_definition(minimum_age={"default": 16, "US": 13}),
            listing_uid=SERVICE_UID,
            name="WidgetCo",
        )
        if years is not None:
            today = datetime.now(UTC).date()
            async with SystemSessionLocal() as system_session:
                await users_service.keep_birthdate(
                    system_session,
                    user_id=actor.user.id,
                    birthdate=today.replace(year=today.year - years),
                )
                await system_session.commit()
        return plugin

    async def _open(self, client: AsyncClient, actor, plugin, country: str | None):
        headers = dict(actor.headers)
        if country is not None:
            headers["CF-IPCountry"] = country
        return await client.post(
            actor.g(f"/plugins/{plugin.id}/handoff/board"), headers=headers
        )

    async def test_it_opens_for_who_is_old_enough_where_they_are(
        self, client: AsyncClient, acting_user, session: AsyncSession, registration
    ):
        """An admin too, since an age limit is about the person; where the
        country is not known, the plug-in's highest age applies, and no date on
        file is refused. The read does not offer what the handoff refuses. A
        plug-in declaring no age, or a deployment with no age check, opens with
        no date on file."""
        a = await acting_user(guild_role=CommunityRole.superadmin)
        plugin = await self._aged(session, a, 14)

        response = await self._open(client, a, plugin, "US")
        assert response.status_code == 200, response.text
        # A stricter country, no header, and an unknown one.
        for country in ("DE", None, "XX"):
            response = await self._open(client, a, plugin, country)
            assert response.status_code == 403, country
            assert response.json()["detail"] == GuildPluginMessages.AGE_RESTRICTED
        headers = {**a.headers, "CF-IPCountry": "DE"}
        read = (await client.get(a.g(f"/plugins/{plugin.id}"), headers=headers)).json()
        board = next(s for s in read["surface_access"] if s["surface_id"] == "board")
        assert board["openable_community_wide"] is False

        undated = await acting_user(guild_role=CommunityRole.superadmin)
        limited = await self._aged(session, undated, None)
        response = await self._open(client, undated, limited, "US")
        assert response.status_code == 403
        assert response.json()["detail"] == GuildPluginMessages.AGE_RESTRICTED

        plain = await acting_user(guild_role=CommunityRole.superadmin)
        response = await self._open(
            client, plain, await _installed(session, plain), None
        )
        assert response.status_code == 200, response.text

        from app.services.platform import rules

        await rules.put(session, "community_directory_enabled", False)
        await rules.put(session, "community_age_gate_enabled", False)
        await session.commit()
        response = await self._open(client, undated, limited, None)
        assert response.status_code == 200, response.text
