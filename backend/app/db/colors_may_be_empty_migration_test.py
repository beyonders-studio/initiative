"""Migration 20261202_0642 lets a tag's, a task status's, a task type's and a
calendar's color be NULL.

Loaded by path and run on a guild the test builds: down, which gives a
colorless row its default back, and up again."""

from __future__ import annotations

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from app.testing import create_guild, create_tag, create_user
from app.testing.later_revisions import load_revision


async def test_a_colorless_row_takes_its_default_back_on_the_way_down(
    session,
) -> None:
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    schema = f"guild_{guild.id}"
    tag = await create_tag(session, guild, color=None)
    migration = load_revision("20261202_0642_colors_may_be_empty")

    def run(step):
        def apply(sync_session) -> None:
            bind = sync_session.connection()
            bind.execute(
                text("SELECT set_config('search_path', :sp, true)"),
                {"sp": f"{schema}, public"},
            )
            with Operations.context(MigrationContext.configure(bind)):
                step()

        return apply

    async def stored() -> tuple[str | None, str]:
        connection = await session.connection()
        color = (
            await connection.execute(
                text(f"SELECT color FROM {schema}.tags WHERE id = :id"), {"id": tag.id}
            )
        ).scalar()
        nullable = (
            await connection.execute(
                text(
                    "SELECT is_nullable FROM information_schema.columns WHERE"
                    " table_schema = :s AND table_name = 'tags' AND column_name"
                    " = 'color'"
                ),
                {"s": schema},
            )
        ).scalar()
        return color, nullable

    assert await stored() == (None, "YES")
    await session.run_sync(run(migration._apply_downgrade))
    assert await stored() == ("#6366F1", "NO")
    await session.run_sync(run(migration._apply_upgrade))
    assert await stored() == ("#6366F1", "YES")
