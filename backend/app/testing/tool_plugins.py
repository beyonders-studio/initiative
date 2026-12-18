"""Counters, the tool plug-in an upgrade installs from the version frozen
beside the revision that converts it, as the registry lists it, and the
helpers that list and install it."""

from __future__ import annotations

import copy
import json
from contextlib import asynccontextmanager
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    from httpx import AsyncClient
    from sqlalchemy.ext.asyncio import AsyncConnection
    from sqlmodel.ext.asyncio.session import AsyncSession

    from app.core.tool_set import ToolSet
    from app.models.platform.marketplace import MarketplaceListing
    from app.testing.actor import Actor

__all__ = [
    "COUNTERS_UID",
    "add_counter",
    "convert_counters",
    "counters_conversion",
    "counters_follow_up",
    "counters_listing",
    "counters_tool_manifest",
    "counters_tool_set",
    "for_served_plugin_api",
    "install_counters",
    "install_tool_plugin",
    "list_counters",
    "provisioning_login",
    "run_as_a_revision",
]

#: The uid Counters is published under.
COUNTERS_UID = "TSJVTCM0S7GV2X"

#: The revision that turns the built-in Counters into its plug-in, and the one
#: that writes what it left behind.
_CONVERSION = "20261119_0619_counters_become_a_plug_in.py"
_FOLLOW_UP = "20261120_0621_counter_subscriptions_and_switches_follow_the_plug_in.py"
_VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"


@cache
def _frozen() -> dict[str, Any]:
    with (_VERSIONS / _CONVERSION).with_suffix(".json").open(encoding="utf-8") as f:
        return json.load(f)


def counters_tool_manifest() -> dict[str, Any]:
    """A fresh copy of the Counters tool plug-in's definition, as the
    conversion froze it: the version an upgraded community has installed."""
    return copy.deepcopy(_frozen()["definition"])


def for_served_plugin_api(definition: dict[str, Any]) -> dict[str, Any]:
    """``definition`` built for the plug-in API this server serves, as a
    release made for it is: the frozen one needs 11.1, which a server serving
    another major refuses to install."""
    from app.services.marketplace.plugin_api import PLUGIN_API_VERSION

    served = ".".join(PLUGIN_API_VERSION.split(".")[:2])
    return {**definition, "min_plugin_api": served}


def counters_listing(
    definition: dict[str, Any] | None = None, *, version: str | None = None
) -> dict[str, Any]:
    """Counters' listing as the registry publishes it: under its uid and this
    project's publisher, at the version the conversion froze unless
    ``version`` says otherwise, declaring ``definition`` (the frozen one
    unless given) built for the plug-in API this server serves, as the
    registry's release is (:func:`for_served_plugin_api`)."""
    from app.models.platform.publisher import (
        FIRST_PARTY_PUBLISHER_NAME,
        FIRST_PARTY_PUBLISHER_PREFIX,
    )

    definition = for_served_plugin_api(definition or counters_tool_manifest())
    return {
        "uid": COUNTERS_UID,
        "public_id": f"{FIRST_PARTY_PUBLISHER_PREFIX}.counters",
        "kind": "plugin",
        "name": definition["default_name"],
        "publisher": FIRST_PARTY_PUBLISHER_NAME,
        "description": (
            "Numbers that move: tallies, totals, scores, seats left, hit points."
        ),
        "version": version or _frozen()["version"],
        "definition": definition,
    }


async def list_counters(
    session: AsyncSession,
    definition: dict[str, Any] | None = None,
    *,
    version: str | None = None,
) -> MarketplaceListing:
    """List Counters (:func:`counters_listing`) on ``session``, a system
    session, as a registry refresh writes it. Flushed, not committed."""
    from app.services.marketplace.catalog import REGISTRY_SOURCE, upsert_listing

    return await upsert_listing(
        session, counters_listing(definition, version=version), source=REGISTRY_SOURCE
    )


def counters_tool_set(
    definition: dict[str, Any] | None = None, *, uid: str = COUNTERS_UID
) -> ToolSet:
    """The built-in tools and Counters, as a community that installed it has
    them, for a test of what is built or rendered from a tool set.
    ``definition`` is a declaration of it as stored (0619's frozen one unless
    given), held to no check here, so a builder's own refusal can be tested.
    Its kinds have the codes a server gives them: Counters' own the codes
    its built-in kinds had (``ADOPTED_KIND_CODES``), any other the next from
    ``FIRST_PLUGIN_KIND_CODE`` up."""
    from app.db.plugin_tools import InstalledTool, community_tool_set
    from app.models.platform.plugin_kind_code import (
        ADOPTED_KIND_CODES,
        FIRST_PLUGIN_KIND_CODE,
    )
    from app.services.marketplace.tool_plugins import normalize_tool_plugin_definition

    if definition is None:
        definition = normalize_tool_plugin_definition(counters_tool_manifest())
    tool = definition["tool"]
    keys = [tool["key"], *(item["key"] for item in tool.get("items", []))]
    kinds = [f"{key}.{str(uid).lower()}" for key in keys]
    fresh = iter(range(FIRST_PLUGIN_KIND_CODE, FIRST_PLUGIN_KIND_CODE + len(kinds)))
    codes = {kind: ADOPTED_KIND_CODES.get(kind) or next(fresh) for kind in kinds}
    return community_tool_set([InstalledTool(uid, definition)], codes)


async def install_tool_plugin(
    client: AsyncClient,
    session: AsyncSession,
    seat: Actor,
    *,
    uid: str = COUNTERS_UID,
    definition: dict[str, Any] | None = None,
    placements: str | list[int] = "all",
) -> dict[str, Any]:
    """List a tool plug-in, which gives its kinds their codes, and install it
    as ``seat``, the community's seat, placed in ``placements`` (every
    initiative there is, as the install dialog offers first). Counters, under
    its uid, is listed as the registry brings it (:func:`list_counters`),
    declaring ``definition`` where one is given; under another uid, a test's
    own plug-in declaring ``definition`` (Counters' unless given). Returns the
    install as the API reads it. ``session`` is committed first, so it holds
    nothing the provisioning of the tool's tables waits on."""
    from app.db import post_commit
    from app.services.marketplace.tool_plugins import normalize_tool_plugin_definition
    from app.testing.factories import create_marketplace_listing

    declared = normalize_tool_plugin_definition(definition or counters_tool_manifest())
    if uid == COUNTERS_UID:
        await list_counters(session, declared)
        await session.commit()
    else:
        await create_marketplace_listing(
            session,
            uid=uid,
            public_id=f"test.{uid.lower()}",
            kind="plugin",
            name=declared["default_name"],
            definition=for_served_plugin_api(declared),
        )
    await post_commit.settle(session)
    response = await client.post(
        seat.g("/plugins"),
        headers=seat.headers,
        json={"listing_uid": uid, "placements": placements},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def install_counters(
    session: AsyncSession, guild_id: int, installer_id: int, placements: set[int]
) -> ToolSet:
    """List Counters (:func:`list_counters`) where the server does not list
    it yet, and install it in ``guild_id`` as ``installer_id``, its seat,
    through the service the marketplace's install calls, placed in
    ``placements``; then make its tables and switch it on in every
    initiative, as the install route does once the install commits. A
    database a release's own seed filled may list it already, and a registry
    publish does not replace another source's listing. Where the version it
    lists was built for another plug-in API, it is listed again at the next
    major, as the registry's release built for this server is. Returns the
    community's tools. Committed."""
    from app.db.schema_provisioning import provision_community_tools
    from app.services.marketplace.catalog import (
        get_listing_by_uid,
        get_listing_version,
        version_runs_here,
    )
    from app.services.marketplace.installs import resolve_listing_install
    from app.services.tenant import guild_plugins as guild_plugins_service
    from app.services.tenant.initiative_tools import write_installed_tools
    from app.testing.schema_harness import route_session_to_guild

    listed = await get_listing_by_uid(session, COUNTERS_UID)
    if listed is None:
        await list_counters(session)
    else:
        latest = await get_listing_version(session, listed.latest_version_id)
        if latest is not None and not version_runs_here(latest):
            major = int(latest.version.split(".", 1)[0])
            await list_counters(session, version=f"{major + 1}.0.0")
    await route_session_to_guild(session, guild_id)
    listing, version = await resolve_listing_install(
        session, COUNTERS_UID, kind="plugin"
    )
    definition = dict(version.definition)
    plugin = await guild_plugins_service.install_plugin(
        session,
        listing_uid=listing.uid,
        listing_version=version.version,
        definition=definition,
        guild_id=guild_id,
        name=definition["default_name"],
        created_by=installer_id,
        actor_user_id=installer_id,
    )
    await guild_plugins_service.set_placed_initiatives(session, plugin, placements)
    await session.commit()
    tools = await provision_community_tools(guild_id)
    await route_session_to_guild(session, guild_id)
    await write_installed_tools(session, tools)
    await session.commit()
    return tools


async def add_counter(
    session: AsyncSession, guild_id: int, initiative_id: int, **counter: Any
) -> tuple[ToolSet, int, int]:
    """A counter group of the installed Counters in ``initiative_id``, and a
    counter in it with ``counter``'s columns: the community's tool set, the
    group's id and the counter's id. Added on ``session`` as it is routed (a
    request's, whose person then makes and owns them), or routed into the
    community where it is not. Committed."""
    from app.db.plugin_tools import provisioned_tools
    from app.db.session import routed_guild_id
    from app.services.tenant.plugin_tool_rows import insert
    from app.testing.schema_harness import route_session_to_guild

    tools = await provisioned_tools(guild_id)
    (tool,) = tools.installed
    if routed_guild_id(session) is None:
        await route_session_to_guild(session, guild_id)
    group = await insert(
        session, tool.table, {"initiative_id": initiative_id, "name": "Scores"}
    )
    row = await insert(
        session,
        tool.items[0],
        {"counter_group_id": group, "name": "Laps", **counter},
    )
    await session.commit()
    return tools, group, row


def _revision(name: str) -> Any:
    import importlib.util

    path = _VERSIONS / name
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def counters_conversion() -> Any:
    """The revision that turns the built-in Counters into its plug-in,
    loaded by path."""
    return _revision(_CONVERSION)


def counters_follow_up() -> Any:
    """The revision that writes what the conversion left behind, loaded by
    path."""
    return _revision(_FOLLOW_UP)


@asynccontextmanager
async def provisioning_login() -> AsyncGenerator[AsyncConnection]:
    """A connection on the provisioning login, in a transaction committed on
    leaving: the login a revision runs as, which owns the app's tables and is
    neither a superuser nor exempt from row security. The suite's own
    engines connect as its superuser."""
    import sqlalchemy as sa
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from app.core.config import settings
    from app.db import session as db_session

    engine = create_async_engine(
        make_url(settings.DATABASE_URL).set(
            database=db_session.provisioning_engine.url.database
        ),
        poolclass=NullPool,
    )
    try:
        async with engine.begin() as conn:
            assert await conn.scalar(
                sa.text(
                    "SELECT NOT rolsuper AND NOT rolbypassrls"
                    " FROM pg_roles WHERE rolname = current_user"
                )
            )
            yield conn
    finally:
        await engine.dispose()


async def run_as_a_revision(
    session: AsyncSession, guild_id: int, step: Callable[[], None]
) -> None:
    """``step``, a revision's work in ``guild_id``'s schema alone, as a
    revision runs it: on the provisioning login (:func:`provisioning_login`),
    so a table it reads with row security forced hides what its policies
    hide. The suite builds a community's schema on its superuser, so the
    schema and what is in it are handed to that login first. ``session`` is
    committed first."""
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy.engine import make_url

    from app.core.config import settings
    from app.db.schema_provisioning import guild_schema_name

    schema = guild_schema_name(guild_id)
    login = make_url(settings.DATABASE_URL)
    assert login.username is not None
    owner = session.get_bind().dialect.identifier_preparer.quote(login.username)
    await session.commit()
    connection = await session.connection()
    await connection.execute(sa.text(f'ALTER SCHEMA "{schema}" OWNER TO {owner}'))
    relations = await connection.execute(
        sa.text(
            "SELECT relname, CASE relkind WHEN 'v' THEN 'VIEW' ELSE 'TABLE' END"
            " FROM pg_class WHERE relkind IN ('r', 'p', 'v')"
            " AND relnamespace = CAST(:s AS regnamespace)"
        ),
        {"s": schema},
    )
    for name, what in relations.all():
        await connection.execute(
            sa.text(f'ALTER {what} "{schema}"."{name}" OWNER TO {owner}')
        )
    await session.commit()

    def apply(bind: Any) -> None:
        bind.execute(
            sa.text("SELECT set_config('search_path', :sp, true)"),
            {"sp": f"{schema}, public"},
        )
        with Operations.context(MigrationContext.configure(bind)):
            step()

    async with provisioning_login() as conn:
        await conn.run_sync(apply)


async def convert_counters(
    session: AsyncSession, guild_id: int, *, between: Any = None
) -> int | None:
    """Turn ``guild_id``'s Counters back into the built-in tool and convert it
    again, as an upgrade does in each community (the conversion, then the
    revision writing what it left behind, each as a revision runs), then
    provision what a start renders for it. ``between`` is awaited with
    ``session`` while the built-in tool is back, before the conversion.
    Returns the install's id afterwards, None where the community has none.
    ``session`` is committed."""
    from sqlmodel import select

    from app.db.kind_codes import ensure_kind_codes
    from app.db.schema_provisioning import provision_community_tools
    from app.models.tenant.guild_plugin import GuildPlugin
    from app.testing.schema_harness import route_session_to_guild

    conversion, follow_up = counters_conversion(), counters_follow_up()
    await run_as_a_revision(session, guild_id, follow_up._apply_downgrade)
    await run_as_a_revision(session, guild_id, conversion._apply_downgrade)
    if between is not None:
        await between(session)
        await session.commit()
    await run_as_a_revision(session, guild_id, conversion._apply_upgrade)
    await run_as_a_revision(session, guild_id, follow_up._apply_upgrade)
    await ensure_kind_codes()
    await provision_community_tools(guild_id)
    await route_session_to_guild(session, guild_id)
    found = await session.exec(
        select(GuildPlugin.id).where(GuildPlugin.listing_uid == COUNTERS_UID)
    )
    return found.first()
