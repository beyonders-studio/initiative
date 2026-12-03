"""Migration 20261201_0634 makes a community's credits exact to a tenth.
Loaded by path and run on a guild the test builds, as
``file_thumbnails_migration_test`` runs its revision: down to whole credits,
then up again."""

from __future__ import annotations

from decimal import Decimal

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from app.services.tenant import credits
from app.testing import create_guild
from app.testing.later_revisions import load_revision

SPENDER = "SPENDER0000001"


async def test_amounts_round_whole_on_the_way_down_and_keep_on_the_way_up(
    session,
) -> None:
    guild = await create_guild(session)
    schema = f"guild_{guild.id}"
    for key, spender, amount in (
        ("a", SPENDER, "2.5"),
        ("b", SPENDER, "1.5"),
        ("c", credits.PLATFORM_SPENDER, "0.4"),
    ):
        await credits.record(
            guild.id, spender=spender, key=key, units={}, credits=Decimal(amount)
        )
    revision = load_revision("20261201_0634_credits_are_counted_to_a_tenth")

    async def run(step) -> tuple[list, dict]:
        def apply(sync_session) -> None:
            bind = sync_session.connection()
            bind.execute(
                text("SELECT set_config('search_path', :sp, true)"),
                {"sp": f"{schema}, public"},
            )
            with Operations.context(MigrationContext.configure(bind)):
                step()

        await session.run_sync(apply)
        connection = await session.connection()
        spends = (
            await connection.execute(
                text(f"SELECT key, credits FROM {schema}.credit_spends ORDER BY key")
            )
        ).all()
        totals = (
            await connection.execute(
                text(
                    "SELECT e.key, (e.value ->> 'credits')::bigint"
                    f" FROM {schema}.credits, jsonb_each(spent) e"
                )
            )
        ).all()
        return [tuple(row) for row in spends], dict(totals)

    # Each spend rounds to the nearest whole credit, and each spender's total
    # is what its spends add up to, read as whole credits.
    assert await run(revision._apply_downgrade) == (
        [("a", 3), ("b", 2), ("c", 0)],
        {SPENDER: 5, credits.PLATFORM_SPENDER: 0},
    )
    spends, _totals = await run(revision._apply_upgrade)
    assert spends == [("a", Decimal(3)), ("b", Decimal(2)), ("c", Decimal(0))]
