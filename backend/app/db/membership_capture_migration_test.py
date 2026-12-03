"""Migration 20261203_0645 gives a community's roster a writer into its log.

Stepped down and up again on a guild the test builds, in one transaction
rolled back at the end: stepped down, a member joining writes nothing; up
again, with the writer's read policy applied as a boot applies it, one does.
"""

from __future__ import annotations

from types import ModuleType

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from app.db.public_rls import SHARED_TABLE_REGISTRY, render_policy
from app.testing import create_guild, create_guild_membership, create_user
from app.testing.later_revisions import load_revision


def _step(migration: ModuleType, forward: bool):
    def apply(sync_session) -> None:
        with Operations.context(MigrationContext.configure(sync_session.connection())):
            (migration.upgrade if forward else migration.downgrade)()

    return apply


async def test_the_writer_comes_and_goes_with_the_revision(session) -> None:
    founder = await create_user(session)
    guild = await create_guild(session, creator=founder)
    first, second = await create_user(session), await create_user(session)
    migration = load_revision("20261203_0645_a_community_says_who_joined_or_left")

    async def _joined() -> list[int]:
        result = await (await session.connection()).execute(
            text(
                f'SELECT person_user_id FROM "guild_{guild.id}".event_outbox'
                " WHERE resource_type = 'communities' ORDER BY id"
            )
        )
        return [row[0] for row in result.all()]

    before = await _joined()
    await session.run_sync(_step(migration, forward=False))
    await create_guild_membership(session, user=first, guild=guild, commit=False)
    await session.flush()
    assert await _joined() == before

    await session.run_sync(_step(migration, forward=True))
    (policy,) = (
        p
        for p in SHARED_TABLE_REGISTRY["guilds"].rls.policies
        if p.name == "membership_log_read"
    )
    for statement in render_policy("guilds", policy).split(";"):
        if statement.strip():
            await (await session.connection()).execute(text(statement))
    await create_guild_membership(session, user=second, guild=guild, commit=False)
    await session.flush()
    assert await _joined() == [*before, second.id]
    await session.rollback()
