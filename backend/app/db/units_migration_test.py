"""Migration 20261231_0684 keeps metric for an account that had it on and puts
every other on ``auto``, and its downgrade carries metric back.

Loaded by path and run as ``theme_names_migration_test`` runs its revision."""

from __future__ import annotations

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from app.testing import create_user
from app.testing.later_revisions import load_revision


async def test_metric_is_kept_and_the_rest_follow_their_zone(session) -> None:
    users = [
        await create_user(session, units=units)
        for units in ("metric", "imperial", "auto")
    ]
    ids = [user.id for user in users]
    migration = load_revision("20261231_0684_an_account_picks_its_units")

    async def run(step, column: str) -> list:
        def apply(sync_session) -> None:
            with Operations.context(
                MigrationContext.configure(sync_session.connection())
            ):
                step()

        await session.run_sync(apply)
        connection = await session.connection()
        rows = await connection.execute(
            text(f"SELECT id, {column} AS value FROM public.users WHERE id = ANY(:i)"),
            {"i": ids},
        )
        values = {row.id: row.value for row in rows}
        return [values[id_] for id_ in ids]

    assert await run(migration.downgrade, "metric_units") == [True, False, False]
    assert await run(migration.upgrade, "units") == ["metric", "auto", "auto"]
