"""The poll row is the lock its ballots and its edits queue on.

Editing the question, casting a ballot and retracting one each decide what to
write by reading what has already been answered, so each holds the poll's row
for the whole of its transaction and one poll's writes proceed in turn.

These cases hold the two properties that rests on: the lock is really taken — a
second transaction waits for it, and a free row does not — and whether the poll
still takes votes is decided by the database's clock in the statement that takes
the row, rather than from whatever the caller had loaded.
"""

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.tenant.post_poll import PostPoll
from app.services.tenant import post_polls as post_polls_service
from app.testing import (
    create_guild,
    create_initiative,
    create_post,
    create_post_poll,
    create_user,
)
from app.testing.schema_harness import route_session_to_guild

#: Long enough that a lock genuinely held is still held when the second
#: transaction gives up, short enough that the case is not a pause.
_LOCK_TIMEOUT = "400ms"


async def _poll(session: AsyncSession) -> tuple[int | None, PostPoll]:
    creator = await create_user(session)
    guild = await create_guild(session, creator=creator)
    initiative = await create_initiative(session, guild=guild, creator=creator)
    post = await create_post(session, initiative, creator)
    poll = await create_post_poll(session, post)
    return guild.id, poll


async def test_the_poll_row_is_locked_and_its_deadline_read_by_the_wall_clock(
    session: AsyncSession, engine
):
    """A free row is not a wait, and a second transaction cannot have the row
    while the first holds it: asserted by waiting for it with a timeout, since
    what matters is that the database queues the two. A ballot is measured by
    the deadline in force as it is about to be written, not by when its
    transaction began, which Postgres fixes ``now()`` to."""
    guild_id, poll = await _poll(session)
    await session.commit()
    maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async with maker() as other:
        await route_session_to_guild(other, guild_id)
        await other.exec(text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
        await asyncio.wait_for(
            post_polls_service.lock_poll(other, poll, guild_id=guild_id), timeout=5
        )
        await other.rollback()

    await post_polls_service.lock_poll(session, poll, guild_id=guild_id)
    async with maker() as other:
        await route_session_to_guild(other, guild_id)
        await other.exec(text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
        with pytest.raises(Exception) as blocked:
            await post_polls_service.lock_poll(other, poll, guild_id=guild_id)
        assert "lock" in str(blocked.value).lower()
        await other.rollback()

    # Still inside the transaction holding the row: a deadline a moment away,
    # then wait past it.
    await session.exec(
        text(
            "UPDATE post_polls SET closes_at = clock_timestamp() + interval '150 milliseconds' "
            "WHERE id = :i"
        ).bindparams(i=poll.id)
    )
    await asyncio.sleep(0.5)

    # `now()` here is this transaction's start — earlier than the deadline that
    # was just written, so a transaction-time comparison would still say open.
    still_open_by_transaction_time = (
        await session.exec(
            text("SELECT closes_at > now() FROM post_polls WHERE id = :i").bindparams(
                i=poll.id
            )
        )
    ).one()
    assert still_open_by_transaction_time[0] is True

    assert (
        await post_polls_service.lock_open_poll(session, poll, guild_id=guild_id)
        is False
    )

    await session.rollback()
