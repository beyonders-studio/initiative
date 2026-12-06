"""Plug-ins the deployment places into every guild.

The behaviour is one sentence — a registration marked ``mandatory`` is installed
everywhere — and the tests are about the edges around it, because those are what
make it usable in production:

* **A new guild gets it as it is created**, through the real creation path, so
  nobody has to remember to run anything.
* **An existing guild gets it at boot**, which is the only way a flag set today
  reaches guilds created last year.
* **Twice is once.** The sweep is idempotent; a guild that already has the plug-in
  is left exactly as it was, configuration and all.
* **Nothing here fails a guild creation.** A plug-in whose listing has not arrived
  is a gap the next boot closes, not a reason a guild cannot exist.
* **The kill switch outranks the flag**, and clearing the flag deletes nothing.
"""

from datetime import UTC, datetime

import pytest
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.db import cohorts
from app.db import session as db_session
from app.db.request_context import SystemGuild
from app.models.platform.guild import CommunityRole
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.plugin_placement import PluginPlacement
from app.services.marketplace.registration_lookup import invalidate_registrations
from app.services.platform.intake_setup import set_operations_guild
from app.services.tenant import mandatory_plugins
from app.services.tenant.mandatory_plugins import backfill_mandatory_plugins
from app.testing import (
    create_guild,
    create_guild_membership,
    create_guild_plugin,
    create_initiative,
    create_marketplace_listing,
    create_plugin_service_registration,
    create_user,
    emitted,
    get_auth_headers,
    marketplace_uid,
    route_session_to_guild,
)

PROVIDED_ID = "platform.provided"
PROVIDED_UID = marketplace_uid("provided")

PROVIDED_DEFINITION = {
    "plugin_kind": "service",
    "service": {"public_id": PROVIDED_ID, "protocol": 1},
    "features": [],
    "default_name": "Provided plug-in",
}


#: What the audit log records of a provided install.
PROVIDED_RECORD = {
    "listing_uid": PROVIDED_UID,
    "version": "1.0.0",
    "via": "mandatory",
    "granted_scopes": [],
}


@pytest.fixture
async def provided_listing(session: AsyncSession):
    return await create_marketplace_listing(
        session,
        uid=PROVIDED_UID,
        public_id=PROVIDED_ID,
        kind="plugin",
        name="Provided plug-in",
        definition=PROVIDED_DEFINITION,
    )


@pytest.fixture
async def mandatory_registration(session: AsyncSession, provided_listing):
    return await create_plugin_service_registration(
        session,
        public_id=PROVIDED_ID,
        base_url="https://provided.example.test",
        listing_uid=PROVIDED_UID,
        mandatory=True,
    )


async def _installed_plugins(session: AsyncSession, guild_id: int) -> list[GuildPlugin]:
    await route_session_to_guild(session, guild_id)
    return list(
        (
            await session.exec(
                select(GuildPlugin).execution_options(populate_existing=True)
            )
        ).all()
    )


class TestAtGuildCreation:
    async def test_a_new_guild_gets_the_plugin_until_it_is_suspended(
        self, client: AsyncClient, session: AsyncSession, mandatory_registration, capfd
    ):
        """Through the real creation path: nobody installs it, and nobody was
        offered a choice. The audit record says it was provided (``via``) and
        names the new owner the creation ran as. A plug-in whose listing this
        deployment does not hold yet is a gap the next boot closes, not a reason
        the creation fails."""
        await create_plugin_service_registration(
            session,
            public_id="platform.absent",
            base_url="https://absent.example.test",
            listing_uid=marketplace_uid("absent"),
            mandatory=True,
        )
        user = await create_user(session, email="founder@example.com")
        user_id = user.id
        capfd.readouterr()
        response = await client.post(
            "/api/v1/communities/",
            headers=get_auth_headers(user),
            json={"name": "Fresh guild"},
        )
        assert response.status_code == 201, response.text
        guild_id = response.json()["id"]

        plugins = await _installed_plugins(session, guild_id)
        assert [plugin.listing_uid for plugin in plugins] == [PROVIDED_UID]
        assert plugins[0].name == "Provided plug-in"
        assert plugins[0].plugin_kind == "service"

        (row,) = emitted(capfd, AuditEventType.PLUGIN_INSTALLED)
        assert row["actor_user_id"] == user_id
        assert row["guild_id"] == guild_id
        assert row["target"] == {"type": "plugin", "id": plugins[0].id}
        assert row["detail"] == PROVIDED_RECORD

        mandatory_registration.suspended_at = datetime.now(UTC)
        session.add(mandatory_registration)
        await session.commit()
        invalidate_registrations()

        user = await create_user(session, email="founder2@example.com")
        response = await client.post(
            "/api/v1/communities/",
            headers=get_auth_headers(user),
            json={"name": "Quiet guild"},
        )
        assert response.status_code == 201, response.text
        assert await _installed_plugins(session, response.json()["id"]) == []

    async def test_nothing_mandatory_means_nothing_installed(
        self, client: AsyncClient, session: AsyncSession, provided_listing
    ):
        """A deployment that registered nothing compulsory sees no trace of any
        of this: not at creation, and not even a backfill pass over the guilds."""
        await create_plugin_service_registration(
            session,
            public_id=PROVIDED_ID,
            base_url="https://provided.example.test",
            listing_uid=PROVIDED_UID,
            mandatory=False,
        )
        user = await create_user(session, email="founder4@example.com")

        response = await client.post(
            "/api/v1/communities/",
            headers=get_auth_headers(user),
            json={"name": "Ordinary guild"},
        )
        assert response.status_code == 201, response.text
        guild_id = response.json()["id"]
        assert await _installed_plugins(session, guild_id) == []

        result = await backfill_mandatory_plugins()
        assert (result.guilds, result.installed, result.failed) == (0, 0, 0)
        assert await _installed_plugins(session, guild_id) == []


class TestBackfill:
    async def test_each_guild_that_predates_the_flag_gets_its_own_once(
        self, session: AsyncSession, mandatory_registration, capfd
    ):
        """The only way a decision made today reaches a guild made last year.
        The sweep routes into each guild without an account behind it, so the
        audit record names none; and a second run visits nothing, because the
        install index says every community is settled.

        The sweep walks guild schemas with one session, and ids restart at 1 in
        each of them, so each guild must be answered with its own install. It is
        placed in every initiative, one created afterwards too, until the seat
        chooses otherwise. Clearing the flag later deletes nothing."""
        guilds, creators = [], []
        for index in range(3):
            creator = await create_user(session, email=f"many{index}@example.com")
            guild = await create_guild(session, creator=creator, name=f"Guild {index}")
            await create_guild_membership(
                session, user=creator, guild=guild, role=CommunityRole.admin
            )
            guilds.append(guild)
            creators.append(creator)
        first, first_creator = guilds[0], creators[0]
        before = await create_initiative(session, first, first_creator, name="Before")
        guild_ids = [guild.id for guild in guilds]
        creator_ids = [creator.id for creator in creators]
        capfd.readouterr()

        result = await backfill_mandatory_plugins()
        assert (result.installed, result.failed) == (3, 0)
        rows = emitted(capfd, AuditEventType.PLUGIN_INSTALLED)
        assert sorted(row["guild_id"] for row in rows) == sorted(guild_ids)
        for row in rows:
            assert row["actor_user_id"] is None
            assert row["detail"] == PROVIDED_RECORD
        assert (await backfill_mandatory_plugins()).guilds == 0

        for guild_id, creator_id in zip(guild_ids, creator_ids, strict=True):
            plugins = await _installed_plugins(session, guild_id)
            assert [plugin.listing_uid for plugin in plugins] == [PROVIDED_UID], (
                f"guild {guild_id} did not get its own install"
            )
            # Recorded against a guild admin: a plug-in they did not choose is
            # still one they are responsible for.
            assert plugins[0].created_by == creator_id
            # A manifest asking for nothing is granted nothing.
            assert plugins[0].granted_scopes == []

        [plugin] = await _installed_plugins(session, first.id)
        after = await create_initiative(session, first, first_creator, name="After")
        await route_session_to_guild(session, first.id)
        placements = (
            await session.exec(
                select(PluginPlacement).where(PluginPlacement.install_id == plugin.id)
            )
        ).all()
        assert {row.initiative_id for row in placements} == {before.id, after.id}

        mandatory_registration.mandatory = False
        session.add(mandatory_registration)
        await session.commit()
        invalidate_registrations()
        await backfill_mandatory_plugins()

        assert len(await _installed_plugins(session, first.id)) == 1

    async def test_a_guild_still_erasing_it_waits_for_the_erase(
        self, session: AsyncSession, mandatory_registration
    ):
        """The preprod case: an admin removed the plug-in and asked it to erase
        its data, and the sweep comes round before the plug-in has answered. An
        install now would be handed the names the erase is about to drop, so
        the guild is skipped and gets it on a pass after the erase is done."""
        from datetime import datetime

        from sqlalchemy import update

        from app.db.request_context import Unattributed
        from app.db.session import set_rls_context
        from app.models.platform.plugin_community_hook import PluginCommunityHook
        from app.services.marketplace import community_hooks

        creator = await create_user(session, email="erasing@example.com")
        guild = await create_guild(session, creator=creator, name="Erasing guild")
        await create_guild_membership(
            session, user=creator, guild=guild, role=CommunityRole.admin
        )
        guild_id = guild.id
        await community_hooks.deliver_community_hook(
            guild_id=guild_id, public_id=PROVIDED_ID, hook="erase"
        )

        result = await backfill_mandatory_plugins()
        assert (result.installed, result.failed) == (0, 0)
        assert await _installed_plugins(session, guild_id) == []

        await set_rls_context(session, Unattributed())
        await session.exec(
            update(PluginCommunityHook)
            .where(PluginCommunityHook.guild_id == guild_id)
            .values(done_at=datetime.now(UTC), outcome="delivered")
        )
        await session.commit()

        result = await backfill_mandatory_plugins()
        assert result.installed == 1
        plugins = await _installed_plugins(session, guild_id)
        assert [plugin.listing_uid for plugin in plugins] == [PROVIDED_UID]

    async def test_an_operations_plugin_goes_to_the_operations_community(
        self, session: AsyncSession, mandatory_registration
    ):
        mandatory_registration.availability = "operations"
        session.add(mandatory_registration)
        await session.commit()
        guilds = []
        for index in range(2):
            creator = await create_user(session, email=f"ops{index}@example.com")
            guild = await create_guild(session, creator=creator, name=f"Ops {index}")
            await create_guild_membership(
                session, user=creator, guild=guild, role=CommunityRole.admin
            )
            guilds.append(guild)
        operations, other = guilds
        await set_operations_guild(session, operations.id)

        result = await backfill_mandatory_plugins()

        assert (result.installed, result.failed) == (1, 0)
        plugins = await _installed_plugins(session, operations.id)
        assert [plugin.listing_uid for plugin in plugins] == [PROVIDED_UID]
        assert await _installed_plugins(session, other.id) == []

    async def test_a_guild_whose_install_rolled_back_is_visited_again(
        self, session: AsyncSession, mandatory_registration, monkeypatch
    ):
        creator = await create_user(session, email="rolled-back@example.com")
        guild = await create_guild(session, creator=creator, name="Rolled back")
        await create_guild_membership(
            session, user=creator, guild=guild, role=CommunityRole.admin
        )
        install = mandatory_plugins.install_mandatory_plugins

        async def fails(session, **kwargs):
            await install(session, **kwargs)
            raise RuntimeError("down")

        monkeypatch.setattr(mandatory_plugins, "install_mandatory_plugins", fails)
        await backfill_mandatory_plugins()
        monkeypatch.setattr(mandatory_plugins, "install_mandatory_plugins", install)
        retried = await backfill_mandatory_plugins()

        assert retried.installed == 1
        assert len(await _installed_plugins(session, guild.id)) == 1


class TestScopesAndPlacement:
    async def test_a_new_install_takes_its_scopes_and_one_already_there_is_left_alone(
        self, session: AsyncSession
    ):
        """The operator's registration is the consent a seat would otherwise
        give, so a mandatory install lands holding the manifest's scopes that
        the registration's ceiling allows, and nothing beyond it. An install
        already there when it was marked mandatory keeps the grant and the
        placement the seat set, empty or not."""
        scoped_id, scoped_uid = "platform.scoped", marketplace_uid("scoped")
        await create_marketplace_listing(
            session,
            uid=scoped_uid,
            public_id=scoped_id,
            kind="plugin",
            name="Scoped plug-in",
            definition={
                "plugin_kind": "service",
                "service": {
                    "public_id": scoped_id,
                    "protocol": 1,
                    "scopes": ["comments:read", "projects:read", "projects:write"],
                },
                "features": [],
                "default_name": "Scoped plug-in",
            },
        )
        await create_plugin_service_registration(
            session,
            public_id=scoped_id,
            base_url="https://scoped.example.test",
            listing_uid=scoped_uid,
            mandatory=True,
            scope_ceiling=["projects:read", "projects:write", "tags:read"],
        )
        later_id, later_uid = "platform.scoped-later", marketplace_uid("scopedlater")
        later_definition = {
            "plugin_kind": "service",
            "service": {
                "public_id": later_id,
                "protocol": 1,
                "scopes": ["comments:read", "projects:read"],
            },
            "features": [],
            "default_name": "Scoped later",
        }
        await create_marketplace_listing(
            session,
            uid=later_uid,
            public_id=later_id,
            kind="plugin",
            name="Scoped later",
            definition=later_definition,
        )
        await create_plugin_service_registration(
            session,
            public_id=later_id,
            base_url="https://scoped-later.example.test",
            listing_uid=later_uid,
            mandatory=True,
            scope_ceiling=["comments:read", "projects:read"],
        )

        cases = []
        for granted in ([], ["comments:read"]):
            creator = await create_user(session)
            guild = await create_guild(session, creator=creator)
            await create_guild_membership(
                session, user=creator, guild=guild, role=CommunityRole.admin
            )
            initiative = await create_initiative(session, guild, creator)
            plugin = await create_guild_plugin(
                session,
                guild,
                creator,
                definition=later_definition,
                listing_uid=later_uid,
            )
            if granted:
                # The seat's grant, written on the system engine.
                async with cohorts.system_session(guild.id) as system:
                    await db_session.set_rls_context(system, SystemGuild(guild.id))
                    row = (
                        await system.exec(
                            select(GuildPlugin).where(GuildPlugin.id == plugin.id)
                        )
                    ).one()
                    row.granted_scopes = granted
                    system.add(row)
                    await system.commit()
            cases.append((guild.id, initiative.id, granted))

        await backfill_mandatory_plugins()

        for guild_id, initiative_id, granted in cases:
            installs = {
                plugin.listing_uid: plugin
                for plugin in await _installed_plugins(session, guild_id)
            }
            assert set(installs) == {scoped_uid, later_uid}
            assert installs[scoped_uid].granted_scopes == [
                "projects:read",
                "projects:write",
            ]
            assert installs[later_uid].granted_scopes == granted
            placed = {
                uid: {
                    row.initiative_id
                    for row in (
                        await session.exec(
                            select(PluginPlacement).where(
                                PluginPlacement.install_id == install.id
                            )
                        )
                    ).all()
                }
                for uid, install in installs.items()
            }
            assert placed == {scoped_uid: {initiative_id}, later_uid: set()}
