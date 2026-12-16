"""What the per-guild query role can and cannot do.

These assertions *attempt* each operation and require an error, rather than
reading a grant — a grant can be read correctly and still not be the whole
answer, because ownership, defaults and PUBLIC all grant on their own.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.schema_provisioning import (
    GuildRoleKind,
    drop_guild_schema,
    guild_role_name,
    guild_schema_name,
    provision_guild_schema,
)

_GID = 990_140
_GID_OTHER = 990_141


@pytest.fixture
async def provisioned(engine):
    """Two provisioned guilds, so "another guild's schema" is a real place."""
    async with engine.begin() as conn:
        await provision_guild_schema(conn, _GID)
        await provision_guild_schema(conn, _GID_OTHER)
    try:
        yield guild_schema_name(_GID), guild_schema_name(_GID_OTHER)
    finally:
        async with engine.begin() as conn:
            await drop_guild_schema(conn, _GID)
            await drop_guild_schema(conn, _GID_OTHER)


async def _as_query_role(conn, statement: str):
    """Run one statement as the query role, routed as a request would be.

    The search path is the guild's schema alone, as a query's is: the
    initiative-RLS policies defer to ``initiative_access``, whose body names
    ``initiative_members`` without a schema, so it resolves against the
    caller's path — the guild's own membership table.
    """
    schema = guild_schema_name(_GID)
    await conn.exec_driver_sql(
        f'SET ROLE "{guild_role_name(_GID, GuildRoleKind.query)}"'
    )
    await conn.exec_driver_sql(f'SET search_path = "{schema}"')
    try:
        return await conn.execute(text(statement))
    finally:
        await conn.rollback()
        await conn.exec_driver_sql("RESET ROLE")
        await conn.exec_driver_sql("RESET search_path")


async def test_the_query_role_reads_its_own_community_and_writes_nothing(
    engine, provisioned
):
    """It reads its own schema, the system catalogs PostgreSQL grants to
    PUBLIC (recorded because the opposite is easy to assume), and in
    ``public`` only its community's members. Every write, every creation,
    another guild's schema, every other shared table and the parts
    PostgreSQL keeps for a superuser are refused by the role, before any
    policy is consulted; ``pg_stats`` reports only columns it may select. And
    initiative RLS still applies: the policies read the request's identity,
    not its role."""
    schema, other = provisioned
    role = guild_role_name(_GID, GuildRoleKind.query)
    async with engine.connect() as conn:
        result = await _as_query_role(conn, f"SELECT count(*) FROM {schema}.tasks")
        assert result.scalar() == 0
        result = await _as_query_role(conn, "SELECT count(*) FROM pg_catalog.pg_class")
        assert result.scalar() > 0
        result = await _as_query_role(
            conn, f"SELECT count(*) FROM pg_stats WHERE schemaname = '{other}'"
        )
        assert result.scalar() == 0
        await conn.exec_driver_sql(
            f"SELECT set_config('app.current_guild_id', '{_GID}', false)"
        )
        try:
            result = await _as_query_role(
                conn, "SELECT count(*) FROM public.current_guild_members"
            )
            assert result.scalar() == 0
        finally:
            await conn.exec_driver_sql("RESET app.current_guild_id")

        # Membership is granted WITH INHERIT FALSE, so reaching the schema
        # takes an explicit SET ROLE rather than merely being the app. Asked
        # separately because one implies the other: ``USAGE`` must be false
        # and ``MEMBER`` true.
        standing, may_assume = (
            await conn.execute(
                text(
                    "SELECT pg_has_role(:login, :role, 'USAGE'), "
                    "pg_has_role(:login, :role, 'MEMBER')"
                ),
                {"login": "app_user", "role": role},
            )
        ).one()
        assert standing is False, "privileges should not arrive by inheritance"
        assert may_assume is True, "the login role should still be able to SET ROLE"

        # It inherits no shared floor to write through.
        granted = []
        for table in (
            "public.user_view_preferences",
            "public.user_tokens",
            "public.guilds",
        ):
            for verb in ("INSERT", "UPDATE", "DELETE"):
                if await conn.scalar(
                    text("SELECT has_table_privilege(:r, :t, :p)"),
                    {"r": role, "t": table, "p": verb},
                ):
                    granted.append((verb, table))
        assert not granted, granted
        # Nor ``set_config``, which would let a statement rewrite the
        # request's identity; its floor, ``query_base``, holds nothing.
        assert not await conn.scalar(
            text(
                "SELECT has_function_privilege(:r,"
                " 'pg_catalog.set_config(text, text, boolean)', 'EXECUTE')"
            ),
            {"r": role},
        )

        allowed = []
        for statement in [
            f"INSERT INTO {schema}.tasks (title) VALUES ('x')",
            f"UPDATE {schema}.tasks SET title = 'x'",
            f"DELETE FROM {schema}.tasks",
            f"TRUNCATE {schema}.tasks",
            f"CREATE TABLE {schema}.evil (id int)",
            f"SELECT count(*) FROM {other}.tasks",
            *(
                f"SELECT count(*) FROM public.{table}"
                for table in (
                    "community_rules",
                    "access_grants",
                    "app_settings",
                    "guild_memberships",
                    "guilds",
                    "users",
                )
            ),
            # Password hashes, raw column statistics and the filesystem.
            "SELECT count(*) FROM pg_catalog.pg_authid",
            "SELECT count(*) FROM pg_catalog.pg_statistic",
            "SELECT pg_read_file('/etc/hostname')",
        ]:
            try:
                await _as_query_role(conn, statement)
            except DBAPIError as exc:
                if " public." in statement and "permission denied" not in str(exc):
                    allowed.append((statement, str(exc)))
            else:
                allowed.append(statement)
        assert not allowed, allowed

    # ``projects`` is initiative-scoped; ``initiatives`` itself is not. With
    # no identity set the row-level answer is none — and the owning role
    # seeing the row shows the difference is the policy, not an empty table.
    async with engine.begin() as conn:
        initiative_id = await conn.scalar(
            text(
                f"INSERT INTO {schema}.initiatives (name, created_at, updated_at) "
                "VALUES ('i', now(), now()) RETURNING id"
            ),
        )
        await conn.execute(
            text(
                f"INSERT INTO {schema}.projects (name, initiative_id, "
                "archived_at, is_template, comments_enabled, "
                "created_at, updated_at) "
                "VALUES ('p', :i, NULL, false, true, now(), now())"
            ),
            {"i": initiative_id},
        )
    async with engine.connect() as conn:
        owner_sees = await conn.scalar(text(f"SELECT count(*) FROM {schema}.projects"))
        result = await _as_query_role(conn, f"SELECT count(*) FROM {schema}.projects")
        assert owner_sees == 1
        assert result.scalar() == 0
