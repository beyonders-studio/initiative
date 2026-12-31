"""An installed plug-in's standing, computed from rows and read by the gates.

``establish_install_access`` routes a session as ``guild_<id>_plugin`` and runs
the install standing statement. These tests set an install up the way a
community does — placed in initiatives, granted scopes by its seat, registered
by the operator — route a real request login through the seam, and check two
things: that what the statement returned is what the rows say, and that the
existing gates answer from it.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlmodel import select

from app.api.deps import InstallAccessError, VerifiedInstall, establish_install_access
from app.core.plugin_scopes import ALL_SCOPES
from app.core.tools import Tool
from app.db.guild_standing import InstallContext
from app.db.request_context import ContextShapeError, Install
from app.db.schema_provisioning import GuildRoleKind, guild_role_name, guild_schema_name
from app.db.session import (
    _RLS_ESTABLISHED_INFO_KEY,
    RLS_CONTEXT_MAX_AGE_SECONDS,
    StaleAuthorizationContext,
    install_context,
)
from app.models.platform.guild import CommunityRole, CommunityStatus
from app.models.platform.identity_ref import IdentityEntity, IdentityPurpose
from app.models.platform.plugin_service_registration import (
    PluginAvailability,
    RegistrationKind,
)
from app.models.tenant.file import File
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.initiative import Initiative, PermissionKey
from app.models.tenant.plugin_placement import PluginPlacement
from app.services.platform.identity_refs import ensure_ref
from app.services.platform.intake_setup import set_operations_guild
from app.services.tenant.initiative_tools import own_switch
from app.testing import (
    create_file,
    create_guild_plugin,
    create_initiative,
    create_plugin_service_registration,
    create_resource_grant,
    route_as,
    route_as_install,
    route_session_to_guild,
    set_beta_communities,
    set_install_state,
)

CLIENT = "tests.install-standing"
LISTING = "INSTALLSTAND01"
_PLUGIN_DEFINITION = {
    "plugin_kind": "service",
    "service": {"public_id": CLIENT, "protocol": 1},
}


# ---------------------------------------------------------------------------
# Setting an install up
# ---------------------------------------------------------------------------


class _Install:
    """What a test needs to name: the community, the install, and the two
    initiatives it may be placed in."""

    def __init__(self, seat, plugin: GuildPlugin, second) -> None:
        self.seat = seat
        self.guild = seat.guild
        self.plugin = plugin
        self.a = seat.initiative
        self.b = second


async def _install(
    session,
    acting_user,
    role_session,
    *,
    granted: list[str],
    placed: str = "ab",
    requested: tuple[str, ...] = ALL_SCOPES,
    declarative: bool = False,
) -> _Install:
    """An install placed in ``placed`` (of initiatives A and B), granted
    ``granted`` by the community's seat, with a live registration and a pinned
    manifest requesting ``requested``: a container's, or a declarative plug-in's
    when ``declarative``."""
    seat = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
    second = await create_initiative(session, seat.guild, seat.user, name="B")
    definition = (
        {"plugin_kind": "service", "hosts": ["api.test"], "scopes": list(requested)}
        if declarative
        else {
            **_PLUGIN_DEFINITION,
            "service": {**_PLUGIN_DEFINITION["service"], "scopes": list(requested)},
        }
    )
    plugin = await create_guild_plugin(
        session, seat.guild, seat.user, definition=definition, listing_uid=LISTING
    )
    await create_plugin_service_registration(
        session,
        public_id=CLIENT,
        listing_uid=LISTING,
        **(
            {
                "kind": RegistrationKind.DECLARATIVE,
                "base_url": None,
                "allowed_origins": [],
                "jwks": {},
            }
            if declarative
            else {}
        ),
    )
    install = _Install(seat, plugin, second)

    await route_session_to_guild(session, seat.guild.id)
    for key, initiative in (("a", install.a), ("b", install.b)):
        if key in placed:
            session.add(
                PluginPlacement(install_id=plugin.id, initiative_id=initiative.id)
            )
    await session.commit()

    if granted:
        await _grant(role_session, install, granted)
    return install


async def _grant(role_session, install: _Install, granted: list[str]) -> None:
    """Grant ``granted`` the way a community grants it: by its seat."""
    s = await role_session("app_user")
    await route_as(s, user_id=install.seat.user.id, guild_id=install.guild.id)
    row = (
        await s.exec(select(GuildPlugin).where(GuildPlugin.id == install.plugin.id))
    ).one()
    row.granted_scopes = granted
    s.add(row)
    await s.commit()


async def _route(role_session, install: _Install, scopes, *, initiative_id=None):
    s = await role_session("app_user")
    context = await route_as_install(
        s,
        guild_id=install.guild.id,
        install_id=install.plugin.id,
        client_id=CLIENT,
        scopes=scopes,
        initiative_id=initiative_id,
    )
    return s, context


def _keys(initiative_ids, keys) -> set[str]:
    return {f"{i}:{k}" for i in initiative_ids for k in keys}


_ALL_KEYS = {key.value for key in PermissionKey}


# ---------------------------------------------------------------------------
# The standing is what the rows say
# ---------------------------------------------------------------------------


async def test_the_standing_is_what_the_rows_say(session, acting_user, role_session):
    install = await _install(
        session,
        acting_user,
        role_session,
        granted=["files:write", "comments:read"],
    )
    s, context = await _route(role_session, install, ["files:write", "comments:read"])

    # What a superuser reads from the same rows.
    await route_session_to_guild(session, install.guild.id)
    placed = sorted(
        (
            await session.exec(
                select(PluginPlacement.initiative_id).where(
                    PluginPlacement.install_id == install.plugin.id
                )
            )
        ).all()
    )
    assert placed == sorted([install.a.id, install.b.id])

    granted = _keys(placed, {"files_enabled", "create_files"})
    assert context.live
    assert context.standing_guild_id == install.guild.id
    assert sorted(context.member_initiatives) == placed
    assert set(context.role_grants) == granted
    assert set(context.role_denies) == _keys(placed, _ALL_KEYS) - granted
    assert f"{install.a.id}:projects_enabled" in context.role_denies
    assert set(context.install_read) == {"files", "comments"}
    assert set(context.install_write) == {"files"}
    switched_on = {
        f"{initiative.id}:{tool.value}"
        for initiative in (
            await session.exec(select(Initiative).where(Initiative.id.in_(placed)))
        ).all()
        for tool in Tool
        if own_switch(initiative, tool)
    }
    assert set(context.enabled_tools) == switched_on

    # And what the policies will read is the same thing.
    values = (
        await s.exec(
            text(
                "SELECT current_user, "
                "current_setting('app.current_user_id', true), "
                "current_setting('app.current_install_id', true), "
                "current_setting('app.member_initiatives', true), "
                "current_setting('app.guild_admin', true), "
                "current_setting('app.guild_auth_ok', true), "
                "current_setting('app.install_write', true), "
                "(current_standing()).install_id"
            )
        )
    ).one()
    assert values[0] == guild_role_name(install.guild.id, GuildRoleKind.plugin)
    assert values[1] == ""
    assert values[2] == str(install.plugin.id)
    assert values[3] == ",".join(str(i) for i in placed)
    assert values[4] == "false"
    assert values[5] == "true"
    assert values[6] == "files"
    assert values[7] == install.plugin.id
    assert install_context(s) == context
    await s.rollback()
    # A token narrowed to one initiative stands in that one alone.
    s, context = await _route(
        role_session, install, ["files:write"], initiative_id=install.a.id
    )
    assert context.member_initiatives == (install.a.id,)
    assert set(context.role_grants) == _keys(
        [install.a.id], {"files_enabled", "create_files"}
    )
    assert {pair.split(":")[0] for pair in context.role_denies} == {str(install.a.id)}
    await s.rollback()

    # What an install uses is the grant and the token together.
    for granted, token, read, write in [
        # The token asks for less than the seat granted.
        (["files:write", "projects:write"], ["files:read"], {"files"}, set()),
        # The seat granted less than the token asks for: what both name is
        # used, at the lower of the two levels.
        (["files:read"], ["files:write", "projects:write"], {"files"}, set()),
        (
            ["files:read", "projects:write"],
            ["files:write", "projects:write"],
            {"files", "projects"},
            {"projects"},
        ),
    ]:
        await _grant(role_session, install, granted)
        s, context = await _route(role_session, install, token)
        got = (set(context.install_read), set(context.install_write))
        assert got == (read, write), (granted, token, got)
        await s.rollback()


async def test_a_token_carries_no_scope_its_pinned_version_stopped_requesting(
    session, acting_user, role_session
):
    """A token issued before the pinned version stopped requesting a scope
    carries it, and it is used no more."""
    install = await _install(
        session,
        acting_user,
        role_session,
        granted=["files:write", "projects:write"],
        requested=("files:write",),
    )
    s, context = await _route(role_session, install, ["files:write", "projects:write"])
    assert set(context.install_read) == {"files"}
    assert set(context.install_write) == {"files"}
    await s.rollback()


# ---------------------------------------------------------------------------
# When an install may not act
# ---------------------------------------------------------------------------


async def _set_install_enabled(session, install: _Install, enabled: bool) -> None:
    await route_session_to_guild(session, install.guild.id)
    await session.exec(
        text("UPDATE guild_plugins SET enabled = :on WHERE id = :id").bindparams(
            on=enabled, id=install.plugin.id
        )
    )
    await session.commit()


async def _set_registration(session, column: str, value) -> None:
    await session.exec(
        text(
            f"UPDATE public.plugin_service_registrations SET {column} = :v "
            "WHERE public_id = :pid"
        ).bindparams(v=value, pid=CLIENT)
    )
    await session.commit()


async def _set_publisher_enabled(session, enabled: bool) -> None:
    await session.exec(
        text(
            "UPDATE public.publishers SET enabled = :on WHERE id = "
            "(SELECT publisher_id FROM public.plugin_service_registrations "
            "WHERE public_id = :c)"
        ).bindparams(on=enabled, c=CLIENT)
    )
    await session.commit()


async def _set_guild_status(
    session, install: _Install, status: CommunityStatus
) -> None:
    await session.exec(
        text("UPDATE public.guilds SET status = :s WHERE id = :id").bindparams(
            s=status.value, id=install.guild.id
        )
    )
    await session.commit()


async def test_an_install_acts_only_while_it_may(session, acting_user, role_session):
    """Each thing that stops an install refuses it with an empty standing, and
    putting it back lets it act again. Read-only, the community's status or
    the install's own, it reads what it may and writes nothing."""
    install = await _install(
        session, acting_user, role_session, granted=["files:write"]
    )
    shared = await create_file(session, install.a, install.seat.user, name="Shared")
    await create_resource_grant(session, shared, all_initiative_members=True)
    other = await acting_user(guild_role=CommunityRole.member)
    jwks = (
        await session.exec(
            text(
                "SELECT jwks FROM public.plugin_service_registrations "
                "WHERE public_id = :c"
            ).bindparams(c=CLIENT)
        )
    ).one()[0]
    guild_id, install_id = install.guild.id, install.plugin.id

    async def refused(client=CLIENT, scopes=("files:read",), guild=guild_id):
        """Route as the install, expect the refusal, and return the role and
        standing values the gates read after it."""
        s = await role_session("app_user")
        try:
            with pytest.raises(InstallAccessError):
                await route_as_install(
                    s,
                    guild_id=guild,
                    install_id=install_id,
                    client_id=client,
                    scopes=scopes,
                )
            values = (
                await s.exec(
                    text(
                        "SELECT current_user, "
                        "current_setting('app.member_initiatives', true), "
                        "current_setting('app.role_grants', true), "
                        "current_setting('app.install_read', true), "
                        "current_setting('app.guild_auth_ok', true)"
                    )
                )
            ).one()
            await s.rollback()
        finally:
            await s.close()
            await s.bind.dispose()
        return tuple(values)

    async def acts(scopes=("files:read",)):
        s, context = await _route(role_session, install, scopes)
        try:
            assert context.live
            return context, (await s.exec(select(File.name))).all()
        finally:
            await s.rollback()
            await s.close()
            await s.bind.dispose()

    async def restore_keys():
        await session.exec(
            text(
                "UPDATE public.plugin_service_registrations "
                "SET jwks = CAST(:v AS jsonb) WHERE public_id = :pid"
            ).bindparams(v=json.dumps(jwks), pid=CLIENT)
        )
        await session.commit()

    plugin_role = guild_role_name(guild_id, GuildRoleKind.plugin)
    empty = (plugin_role, "", "", "", "false")
    assert await refused(client="tests.someone-else") == empty
    # An unknown scope is refused before anything is routed.
    s = await role_session("app_user")
    with pytest.raises(InstallAccessError):
        await route_as_install(
            s,
            guild_id=guild_id,
            install_id=install_id,
            client_id=CLIENT,
            scopes=["files:read", "everything:write"],
        )
    # No role to assume is the same refusal, and it leaves the session
    # unrouted.
    gone = await refused(guild=987_654_321)
    assert gone[0] != guild_role_name(987_654_321, GuildRoleKind.plugin)

    # Each stop is undone by the step after it, and the install acts again
    # in between: the operations community, a community on the beta list and
    # every community of a beta opened to them all are in its reach.
    for reason, stop, restore in [
        (
            "install disabled",
            lambda: _set_install_enabled(session, install, False),
            lambda: _set_install_enabled(session, install, True),
        ),
        (
            "registration suspended",
            lambda: _set_registration(session, "suspended_at", datetime.now(UTC)),
            lambda: _set_registration(session, "suspended_at", None),
        ),
        (
            "install suspended",
            lambda: set_install_state(session, guild_id, install_id, suspended=True),
            lambda: set_install_state(session, guild_id, install_id, suspended=False),
        ),
        (
            "install on hold",
            lambda: set_install_state(session, guild_id, install_id, status="on_hold"),
            lambda: set_install_state(session, guild_id, install_id, status="active"),
        ),
        (
            "install deleted",
            lambda: set_install_state(session, guild_id, install_id, status="deleted"),
            lambda: set_install_state(session, guild_id, install_id, status="active"),
        ),
        (
            "registration keyless",
            lambda: _set_registration(session, "jwks", None),
            restore_keys,
        ),
        # A declarative plug-in's registration stands only for an install
        # pinned to a declarative version, and this one is a container's.
        (
            "registration declarative",
            lambda: _set_registration(session, "kind", RegistrationKind.DECLARATIVE),
            lambda: _set_registration(session, "kind", RegistrationKind.CONTAINER),
        ),
        (
            "publisher disabled",
            lambda: _set_publisher_enabled(session, False),
            lambda: _set_publisher_enabled(session, True),
        ),
        (
            "operations elsewhere",
            lambda: _set_registration(
                session, "availability", PluginAvailability.operations.value
            ),
            lambda: set_operations_guild(session, guild_id),
        ),
        (
            "beta, an empty list",
            lambda: _set_registration(
                session, "availability", PluginAvailability.beta.value
            ),
            lambda: set_beta_communities(session, LISTING, guild_id),
        ),
        (
            "beta, off the list",
            lambda: set_beta_communities(session, LISTING, other.guild.id),
            lambda: _set_registration(session, "beta_everywhere", True),
        ),
        (
            "beta, held to its list again",
            lambda: _set_registration(session, "beta_everywhere", False),
            lambda: _set_registration(
                session, "availability", PluginAvailability.none.value
            ),
        ),
        (
            "community suspended",
            lambda: _set_guild_status(session, install, CommunityStatus.suspended),
            lambda: _set_guild_status(session, install, CommunityStatus.active),
        ),
        (
            "community on hold",
            lambda: _set_guild_status(session, install, CommunityStatus.on_hold),
            lambda: _set_guild_status(session, install, CommunityStatus.active),
        ),
    ]:
        await stop()
        assert await refused() == empty, reason
        await restore()
        context, _names = await acts()
        assert not context.content_hold, reason

    for hold, restore in [
        (
            lambda: _set_guild_status(session, install, CommunityStatus.read_only),
            lambda: _set_guild_status(session, install, CommunityStatus.active),
        ),
        (
            lambda: set_install_state(
                session, guild_id, install_id, status="read_only"
            ),
            lambda: set_install_state(session, guild_id, install_id, status="active"),
        ),
    ]:
        await hold()
        context, names = await acts(["files:write"])
        assert context.content_hold
        assert set(context.install_read) == {"files"}
        assert context.install_write == ()
        assert not any(pair.endswith(":create_files") for pair in context.role_grants)
        assert names == ["Shared"]
        await restore()


# ---------------------------------------------------------------------------
# The gates answer from it
# ---------------------------------------------------------------------------


async def test_the_gates_answer_for_an_install(session, acting_user, role_session):
    """Placement is gate 2, the role keys its scopes give are gate 3, and a
    share with every member of an initiative it is placed in is gate 4. A
    file shared with one person is not the install's. The plug-in role reads
    no setting but how long the bin keeps a row; a standing the seat never
    granted is not the token's to carry; and the seam routes in two
    statements and replays the install on a new transaction."""
    install = await _install(session, acting_user, role_session, granted=["files:read"])
    shared_a = await create_file(session, install.a, install.seat.user, name="Shared A")
    await create_resource_grant(session, shared_a, all_initiative_members=True)
    await create_file(session, install.a, install.seat.user, name="Private A")
    shared_b = await create_file(session, install.b, install.seat.user, name="Shared B")
    await create_resource_grant(session, shared_b, all_initiative_members=True)

    narrowed, _context = await _route(
        role_session, install, ["files:read"], initiative_id=install.a.id
    )
    assert set((await narrowed.exec(select(File.name))).all()) == {"Shared A"}
    await narrowed.rollback()

    # The token carries a standing the seat never granted.
    for token, initiative_id in [
        (["files:read", "initiatives:moderate"], install.a.id),
        (["files:read", "community:admin"], None),
    ]:
        s, context = await _route(
            role_session, install, token, initiative_id=initiative_id
        )
        assert context.live
        got = (context.manager_initiatives, context.override_initiatives)
        assert got == ((), ()), token
        assert not context.is_admin, token
        await s.rollback()

    s = await role_session("app_user")
    await s.connection()
    statements: list[str] = []

    def count(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement)

    engine = s.bind.sync_engine
    event.listen(engine, "before_cursor_execute", count)
    try:
        context = await route_as_install(
            s,
            guild_id=install.guild.id,
            install_id=install.plugin.id,
            client_id=CLIENT,
            scopes=["files:read"],
        )
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert len(statements) == 2, statements

    assert set((await s.exec(select(File.name))).all()) == {"Shared A", "Shared B"}
    await s.commit()
    values = (
        await s.exec(
            text(
                "SELECT current_user, "
                "current_setting('app.member_initiatives', true), "
                "current_setting('app.install_read', true), "
                "current_setting('app.guild_auth_ok', true)"
            )
        )
    ).one()
    assert tuple(values) == (
        guild_role_name(install.guild.id, GuildRoleKind.plugin),
        ",".join(str(i) for i in context.member_initiatives),
        "files",
        "true",
    )

    settings = f'"{guild_schema_name(install.guild.id)}".guild_settings'
    rows = (await s.exec(text(f"SELECT id, retention_days FROM {settings}"))).all()
    assert len(rows) == 1
    with pytest.raises(DBAPIError, match="permission denied"):
        await s.exec(text(f"SELECT * FROM {settings}"))
    await s.rollback()

    s.info[_RLS_ESTABLISHED_INFO_KEY] -= RLS_CONTEXT_MAX_AGE_SECONDS + 1
    with pytest.raises(StaleAuthorizationContext):
        await s.exec(text("SELECT 1"))


async def test_initiative_acts_as_a_declarative_install(
    session, acting_user, role_session
):
    """A declarative plug-in is issued no token: Initiative routes as its
    install, naming the client its registration is, with the read scopes its
    manifest asks for at the top. The gates answer for it as for any install."""
    install = await _install(
        session,
        acting_user,
        role_session,
        granted=["files:read"],
        requested=("files:read",),
        declarative=True,
    )
    shared = await create_file(session, install.a, install.seat.user, name="Shared A")
    await create_resource_grant(session, shared, all_initiative_members=True)
    await create_file(session, install.a, install.seat.user, name="Private A")

    s, context = await _route(role_session, install, ["files:read"])
    assert context.live
    assert (set(context.install_read), context.install_write) == ({"files"}, ())
    assert (await s.exec(select(File.name))).all() == ["Shared A"]
    await s.rollback()


# ---------------------------------------------------------------------------
# A standing its token asked for
# ---------------------------------------------------------------------------


async def _files(session, install: _Install, third=None) -> None:
    """One file shared with every member and one shared with nobody, in
    each initiative, and in ``third`` when given."""
    for initiative in (install.a, install.b, *((third,) if third else ())):
        shared = await create_file(
            session, initiative, install.seat.user, name=f"Shared {initiative.name}"
        )
        await create_resource_grant(session, shared, all_initiative_members=True)
        await create_file(
            session, initiative, install.seat.user, name=f"Private {initiative.name}"
        )


async def test_a_standing_needs_the_grant_and_the_token(
    session, acting_user, role_session
):
    """The seat grants both standings; each token stands as what it asks for.
    A moderator token is manager with "Full access" in the initiative it
    names, as a moderator is: every file there, whoever it is shared with,
    and nothing in the other. A guild admin's reaches every initiative,
    placed in or not, unless its token is narrowed to one. Neither reaches a
    tool its scopes do not."""
    granted = ["files:read", "comments:read", "initiatives:moderate", "community:admin"]
    install = await _install(session, acting_user, role_session, granted=granted)
    unplaced = await create_initiative(
        session, install.guild, install.seat.user, name="C"
    )
    await _files(session, install, unplaced)
    a, b, c = install.a.name, install.b.name, unplaced.name

    async def route(token, initiative_id=None):
        s, context = await _route(
            role_session, install, token, initiative_id=initiative_id
        )
        names = set((await s.exec(select(File.name))).all())
        admin = (
            await s.exec(text("SELECT current_setting('app.guild_admin', true)"))
        ).one()[0]
        await s.rollback()
        return context, names, admin

    # The seat granted it and the token did not ask.
    for initiative_id in (install.a.id, None):
        context, names, admin = await route(["files:read"], initiative_id)
        assert context.live
        assert (context.manager_initiatives, context.override_initiatives) == ((), ())
        assert not context.is_admin
        assert admin == "false"

    context, names, _admin = await route(
        ["files:read", "initiatives:moderate"], install.a.id
    )
    assert context.manager_initiatives == (install.a.id,)
    assert context.override_initiatives == (install.a.id,)
    assert context.overrides_sharing(install.a.id)
    assert not context.is_admin
    assert names == {f"Shared {a}", f"Private {a}"}

    # A moderator scope does nothing on a token naming no initiative.
    context, names, _admin = await route(["files:read", "initiatives:moderate"])
    assert (context.manager_initiatives, context.override_initiatives) == ((), ())
    assert names == {f"Shared {a}", f"Shared {b}"}

    context, names, admin = await route(["files:read", "community:admin"])
    assert context.is_admin
    assert context.manager_initiatives == ()
    assert admin == "true"
    assert names == {
        f"{kind} {name}" for kind in ("Shared", "Private") for name in (a, b, c)
    }

    context, names, _admin = await route(
        ["files:read", "community:admin"], install.a.id
    )
    assert context.is_admin
    assert names == {f"Shared {a}", f"Private {a}"}

    # Without a tool's scope, no standing reads any of it.
    context, names, _admin = await route(["comments:read"])
    assert f"{install.a.id}:files_enabled" in context.role_denies
    assert names == set()
    for token, initiative_id in [
        (["comments:read", "initiatives:moderate"], install.a.id),
        (["comments:read", "community:admin"], None),
    ]:
        context, names, _admin = await route(token, initiative_id)
        assert context.is_admin or context.manager_initiatives, token
        assert names == set(), token
        assert set(context.install_read) == {"comments"}, token


# ---------------------------------------------------------------------------
# What the install floor holds in public
# ---------------------------------------------------------------------------


async def test_the_install_floor_reads_only_what_its_standing_needs(session):
    offenders = {}
    for table, readable in [
        # ``units`` is the paper its exports are on.
        ("guilds", {"id", "status", "units"}),
        (
            "plugin_service_registrations",
            {
                "public_id",
                "listing_uid",
                "suspended_at",
                "publisher_id",
                "jwks",
                "jwks_uri",
                "base_url",
                "vendor_ready",
                # Whether it is a declarative plug-in's, which needs no location
                # or keys to be live.
                "kind",
                # Which communities it reaches.
                "availability",
                "beta_everywhere",
                # Whether its service runs a release this deployment holds.
                "running_version_id",
            },
        ),
        # Whether the registration's publisher is on.
        ("publishers", {"id", "enabled"}),
        # Whether its community is on its beta list.
        ("plugin_beta_communities", {"listing_uid", "community_id"}),
        # Its own install's status and suspension.
        (
            "plugin_installs",
            {"guild_id", "install_id", "listing_uid", "status", "suspended_at"},
        ),
        # A member token's standing: the member's own membership row, whether
        # it is live (a guest's ends), the surfaces it holds, and whether their
        # account is active.
        (
            "guild_memberships",
            {"guild_id", "user_id", "guest_until", "role", "joined_at"},
        ),
        ("users", {"id", "status"}),
    ]:
        rows = (
            await session.exec(
                text(
                    "SELECT column_name, "
                    "has_column_privilege('plugin_install_base', "
                    "CAST(:t AS text), column_name, 'SELECT') "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = :name"
                ).bindparams(t=f"public.{table}", name=table)
            )
        ).all()
        held = {name for name, held in rows if held}
        if held != readable:
            offenders[table] = held
    assert not offenders, offenders


async def _sector_refs(session, install: _Install) -> dict[str, str]:
    """References in and around the install's sector, minted as the system
    engine would: the seat's and the community's in its own plug-in's sector,
    the seat's for another plug-in, and the seat's for billing."""
    guild_id, user_id = install.guild.id, install.seat.user.id
    refs = {
        "own": await ensure_ref(
            session,
            entity_type=IdentityEntity.user,
            entity_id=user_id,
            purpose=IdentityPurpose.plugin,
            sector_guild_id=guild_id,
            sector_plugin=CLIENT,
        ),
        "guild": await ensure_ref(
            session,
            entity_type=IdentityEntity.guild,
            entity_id=guild_id,
            purpose=IdentityPurpose.plugin,
            sector_guild_id=guild_id,
            sector_plugin=CLIENT,
        ),
        "other_install": await ensure_ref(
            session,
            entity_type=IdentityEntity.user,
            entity_id=user_id,
            purpose=IdentityPurpose.plugin,
            sector_guild_id=guild_id,
            sector_plugin="someone.else",
        ),
        "billing": await ensure_ref(
            session,
            entity_type=IdentityEntity.user,
            entity_id=user_id,
            purpose=IdentityPurpose.billing,
        ),
    }
    await session.commit()
    return refs


async def test_an_install_reads_and_mints_references_in_its_own_sector_only(
    session, acting_user, role_session
):
    install = await _install(session, acting_user, role_session, granted=["files:read"])
    refs = await _sector_refs(session, install)

    s = await role_session("app_user")
    context = await establish_install_access(
        s,
        VerifiedInstall(
            guild_id=install.guild.id,
            install_id=install.plugin.id,
            client_id=CLIENT,
            scopes=frozenset({"files:read"}),
        ),
        [*refs.values(), "uplu_nobody-at-all", "plain text"],
    )

    assert context.guild_ref == refs["guild"]
    assert context.named_refs == tuple(
        sorted(
            [
                (refs["own"], IdentityEntity.user.value, install.seat.user.id),
                (refs["guild"], IdentityEntity.guild.value, install.guild.id),
            ]
        )
    )
    await s.rollback()

    s, _context = await _route(role_session, install, ["files:read"])

    visible = set(
        (await s.exec(text("SELECT ref FROM public.identity_refs"))).scalars().all()
    )
    assert visible == {refs["own"], refs["guild"]}

    insert = text(
        "INSERT INTO public.identity_refs "
        "(ref, entity_type, entity_id, purpose, sector_guild_id, sector_plugin, "
        "created_at) "
        "VALUES (:ref, :kind, :entity, :purpose, :g, :i, now())"
    )
    own_sector = {
        "kind": "user",
        "entity": install.seat.user.id + 1,
        "purpose": "plugin",
        "g": install.guild.id,
        "i": CLIENT,
    }

    async def attempt(sql, **values) -> bool:
        try:
            async with s.begin_nested():
                await s.exec(sql.bindparams(**values))
        except DBAPIError:
            return False
        return True

    assert await attempt(insert, ref="uplu_minted-here", **own_sector)
    for n, refused in enumerate(
        (
            {"i": "someone.else"},
            {"g": install.guild.id + 1000},
            {"purpose": "billing"},
            {"kind": "guild", "entity": install.guild.id + 1000},
        )
    ):
        assert not await attempt(
            insert, ref=f"uplu_refused-{n}", **{**own_sector, **refused}
        ), refused
    assert not await attempt(
        text("UPDATE public.identity_refs SET created_at = now() WHERE ref = :r"),
        r=refs["own"],
    )
    assert not await attempt(
        text("DELETE FROM public.identity_refs WHERE ref = :r"), r=refs["own"]
    )
    await s.rollback()


# ---------------------------------------------------------------------------
# The routing shape
# ---------------------------------------------------------------------------


def _pending(**overrides) -> InstallContext:
    fields = {
        "guild_id": 3,
        "install_id": 5,
        "client_id": CLIENT,
        "token_scopes": frozenset(),
    }
    fields.update(overrides)
    return InstallContext(**fields)


def test_an_install_routing_refuses_what_is_not_its_own():
    accepted = []
    for overrides in [
        # A context for another install.
        {"install_id": 6},
        # No context.
        {"standing": None},
        # No client.
        {"token_client_id": ""},
        # A purpose without the member who consented to it.
        {"token_purpose": "sync"},
        # A member the context does not name.
        {"member_user_id": 7},
    ]:
        try:
            Install(
                **{
                    "guild_id": 3,
                    "install_id": 5,
                    "standing": _pending(),
                    "token_client_id": CLIENT,
                    **overrides,
                }
            )
        except ContextShapeError:
            continue
        accepted.append(overrides)
    assert not accepted, accepted
