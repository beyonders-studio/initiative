"""Tests for the publication worker — the moment a scheduled notice goes up.

Three things matter here and nothing else does: a notice due now is published
exactly once, a notice not yet due is left alone, and the people it reaches are
the ones it was shared with.
"""

from datetime import UTC, datetime, timedelta
from typing import cast
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import Tool
from app.db import cohorts
from app.models.platform.notification import Notification, NotificationType
from app.models.tenant.post import Post
from app.models.tenant.post_poll import PostPoll
from app.services.tenant.post_publication import publish_due_posts
from app.testing import (
    create_guild,
    create_guild_membership,
    create_initiative,
    create_initiative_member,
    create_post,
    create_post_poll,
    create_user,
    drain_notices,
    guild_of,
    route_session_to_guild,
    route_system,
    switch_tools,
)


async def _board(session: AsyncSession):
    """An author, a reader who shares their initiative, that initiative with
    posts turned on, and the guild holding it."""
    author = await create_user(session)
    guild = await create_guild(session, creator=author)
    reader = await create_user(session)
    await create_guild_membership(session, user=reader, guild=guild)
    initiative = await create_initiative(session, guild, author)
    await create_initiative_member(session, initiative, reader)
    await switch_tools(session, initiative, {Tool.post: True})
    # Ids, not rows: publishing commits (the claim has to be durable before
    # anything is sent), and a commit expires whatever these tests still hold.
    return author, reader, initiative, guild


async def _draft(session, initiative, author, *, due_in: timedelta, **kw) -> int:
    """A scheduled notice, shared with the whole initiative the way the create
    endpoint shares one. Returns its id: publishing commits, and a commit
    expires whatever row a test was still holding.
    """
    post = await create_post(
        session,
        initiative,
        author,
        published_at=None,
        scheduled_for=datetime.now(UTC) + due_in,
        **kw,
    )
    return cast(int, post.id)


async def _publish(guild_id: int, *, now: datetime) -> list[int]:
    """Publish what is due as the sweep does: on a system session of its own,
    routed into the community with nobody behind it."""
    async with cohorts.system_session(guild_id) as system:
        await route_system(system, guild_id=guild_id)
        published = await publish_due_posts(system, now=now)
        await system.commit()
    return published


async def _notifications(session: AsyncSession, user_id: int) -> list[Notification]:
    await drain_notices()
    return list(
        await session.exec(
            select(Notification).where(
                Notification.user_id == user_id,
                Notification.type == NotificationType.post_published,
            )
        )
    )


async def test_a_due_notice_is_published_once_to_the_people_it_was_shared_with(
    session: AsyncSession,
):
    """It goes up once, to the people it was shared with, and a poll whose
    deadline passed while it waited is open. A notice not yet due, or thrown
    away, is left alone; somebody who ignores the author is not told; and a
    failed announcement does not re-publish."""
    import app.services.tenant.post_publication as publication
    from app.models.platform.user_ignore import UserIgnore

    author, reader, initiative, _ = await _board(session)
    author_id, reader_id = author.id, reader.id
    guild_id = guild_of(initiative)
    post_id = await _draft(session, initiative, author, due_in=timedelta(minutes=-1))
    # Its poll's deadline passed while it waited.
    await create_post_poll(
        session,
        await session.get(Post, post_id),
        closes_at=datetime.now(UTC) - timedelta(seconds=30),
    )

    await route_session_to_guild(session, guild_id)
    published = await _publish(guild_id, now=datetime.now(UTC))
    await session.commit()

    assert published == [post_id]
    refreshed = (await session.exec(select(Post).where(Post.id == post_id))).one()
    assert refreshed.published_at is not None
    # The schedule stays: it is the record of when this was meant to land.
    assert refreshed.scheduled_for is not None
    told = [notice.id for notice in await _notifications(session, reader_id)]
    assert len(told) == 1
    assert await _notifications(session, author_id) == []
    poll = (
        await session.exec(select(PostPoll).where(PostPoll.post_id == post_id))
    ).one()
    assert poll.closes_at is None

    later_id = await _draft(session, initiative, author, due_in=timedelta(days=1))
    # A notice somebody threw away must not publish itself on schedule.
    trashed_id = await _draft(session, initiative, author, due_in=timedelta(minutes=-1))
    await route_session_to_guild(session, guild_id)
    row = (await session.exec(select(Post).where(Post.id == trashed_id))).one()
    row.deleted_at = datetime.now(UTC)
    session.add(row)
    await session.commit()

    assert await _publish(guild_id, now=datetime.now(UTC)) == []
    await session.commit()
    await route_session_to_guild(session, guild_id)
    refreshed = (await session.exec(select(Post).where(Post.id == later_id))).one()
    assert refreshed.published_at is None
    assert [notice.id for notice in await _notifications(session, reader_id)] == told

    # Ignoring is about contact: a notice the author writes still reaches the
    # board, and does not reach the bell of somebody who has stopped hearing
    # from them.
    await session.exec(text("SET search_path TO public"))
    session.add(UserIgnore(user_id=reader_id, ignored_user_id=author_id))
    await session.commit()
    ignored_id = await _draft(session, initiative, author, due_in=timedelta(minutes=-1))
    await route_session_to_guild(session, guild_id)
    assert await _publish(guild_id, now=datetime.now(UTC)) == [ignored_id]
    await session.commit()
    assert [notice.id for notice in await _notifications(session, reader_id)] == told

    # Email and push leave the building, and a rollback cannot call them back:
    # the claim is committed before anything is sent, so a crash part-way
    # through the fan-out does not hand the board a second set on the next pass.
    failing_id = await _draft(session, initiative, author, due_in=timedelta(minutes=-1))
    with patch.object(publication, "announce_post", _explode):
        await route_session_to_guild(session, guild_id)
        with pytest.raises(RuntimeError):
            await _publish(guild_id, now=datetime.now(UTC))

    session.expunge_all()
    await route_session_to_guild(session, guild_id)
    refreshed = (await session.exec(select(Post).where(Post.id == failing_id))).one()
    assert refreshed.published_at is not None
    assert await _publish(guild_id, now=datetime.now(UTC)) == []


async def _explode(*_args, **_kwargs):
    raise RuntimeError("the network went away mid-announcement")
