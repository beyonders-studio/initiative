"""Migration 20261129_0623 turns ``ai_config_mode`` into the ``ai_enabled``
switch. Loaded by path and run on the session's connection, as
``credits_tenths_migration_test`` runs its revision: down to the mode, the
deployment's rows set as a community's were, then up again, with billing
setting plans and without.

Where billing sets plans, ``community_rule_follows_billing`` refuses any
deployment row not written by billing. 0.81.0's revision wrote one for each
community under ``community`` and so could not start there; this keeps a
deployment under each mode, billing or not, starting and serving what it did.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from app.db.billing_managed import billing_managed_sql
from app.testing import create_guild
from app.testing.later_revisions import load_revision

REVISION = "20261129_0623_ai_is_a_switch"
OWN = "surface.ai_connections"
WRITERS = {
    ("use_platform_ai", "community"),
    ("use_platform_ai", "deployment"),
    ("surface.platform_ai", "deployment"),
}


@pytest.mark.parametrize("billing", [False, True], ids=["billing-off", "billing-on"])
@pytest.mark.parametrize("mode", ["disabled", "platform", "community"])
async def test_each_mode_upgrades_and_back_with_billing_and_without(
    session, mode: str, billing: bool
) -> None:
    # A community its plan opened, one its plan closed, and one with no row,
    # open by the old default.
    opened, closed, unset = [(await create_guild(session)).id for _ in range(3)]
    ours = (opened, closed, unset)
    revision = load_revision(REVISION)

    async def run(sql: str, **params) -> list[tuple]:
        connection = await session.connection()
        result = await connection.execute(text(sql), params)
        return [tuple(row) for row in result.all()] if result.returns_rows else []

    async def step(migrate: Callable[[], None]) -> None:
        def apply(sync_session) -> None:
            with Operations.context(
                MigrationContext.configure(sync_session.connection())
            ):
                migrate()

        await session.run_sync(apply)

    async def own_rows() -> dict[int, tuple[str, bool]]:
        rows = await run(
            "SELECT guild_id, set_by, enabled FROM public.community_rules"
            " WHERE key = :key AND user_id IS NULL AND guild_id = ANY(:ours)",
            key=OWN,
            ours=list(ours),
        )
        return {guild_id: (set_by, enabled) for guild_id, set_by, enabled in rows}

    try:
        # Down to the mode, as a deployment on 0.80 stood. The deployment's
        # rows are written while billing is not yet the only writer, as
        # billing's own sync wrote them.
        await step(revision.downgrade)
        await run("DELETE FROM public.platform_rules WHERE key = 'ai_config_mode'")
        if mode != "disabled":
            await run(
                "INSERT INTO public.platform_rules (key, choice, updated_at)"
                " VALUES ('ai_config_mode', :mode, now())",
                mode=mode,
            )
        await run(
            "DELETE FROM public.community_rules WHERE key = :key"
            " AND guild_id = ANY(:ours)",
            key=OWN,
            ours=list(ours),
        )
        for guild_id, enabled in ((opened, True), (closed, False)):
            await run(
                "INSERT INTO public.community_rules"
                " (guild_id, key, user_id, set_by, enabled, updated_at)"
                " VALUES (:guild_id, :key, NULL, 'deployment', :enabled, now())",
                guild_id=guild_id,
                key=OWN,
                enabled=enabled,
            )
        await run(billing_managed_sql(billing))

        await step(revision.upgrade)

        assert (
            await run(
                "SELECT key FROM public.platform_rules WHERE key = 'ai_config_mode'"
            )
            == []
        )
        assert (
            await run(
                "SELECT key FROM public.rule_choices WHERE key = 'ai_config_mode'"
            )
            == []
        )
        assert await run(
            "SELECT enabled FROM public.platform_rules WHERE key = 'ai_enabled'"
        ) == ([] if mode == "disabled" else [(True,)])
        assert WRITERS <= set(
            await run("SELECT key, set_by FROM public.rule_key_writers")
        )
        if billing:
            # Billing's rows are billing's: kept as its plans set them, and
            # none written for the community billing has not synced.
            assert await own_rows() == {
                opened: ("deployment", True),
                closed: ("deployment", False),
            }
        elif mode == "community":
            # What each community served stays: open where it was not closed.
            assert await own_rows() == {
                opened: ("deployment", True),
                unset: ("deployment", True),
            }
        else:
            # Closed is the default now, so a closed row is gone.
            assert await own_rows() == {opened: ("deployment", True)}

        # And back down, billing's rows and their writers still standing.
        await step(revision.downgrade)
        assert (
            await run("SELECT key FROM public.platform_rules WHERE key = 'ai_enabled'")
            == []
        )
        if billing:
            assert await own_rows() == {
                opened: ("deployment", True),
                closed: ("deployment", False),
            }
    finally:
        # Nothing here was committed but the communities, which the fixture
        # clears: the revision's rows and billing's answer go back with it.
        await session.rollback()
