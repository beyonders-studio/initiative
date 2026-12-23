"""Publication of bulletin-board notices — the moment a post goes live.

A post carries two instants: ``scheduled_for``, when its author asked for it to
go up, and ``published_at``, when it did. Everything else keys off the second
one, so "has this been published" is a column test rather than a comparison
against the clock, and the surfaces that list posts cannot disagree with this
worker about what exists.

Two ways in, one fan-out:

* **Posted now** — the endpoint, or an edit that clears the schedule
  (:func:`update_post`), stamps ``published_at`` itself and calls
  :func:`announce_post` before it commits, so the notice and the notices about
  it land together.
* **Scheduled** — the row is written with neither column resolved, and
  :func:`publish_due_posts` stamps it when its time comes. The stamp is an
  ``UPDATE … WHERE published_at IS NULL … RETURNING``, so a row is claimed by
  exactly one worker however many are running, and it is **committed before
  anything is sent**. Email and push leave the building; a rollback cannot
  call them back. Committing the claim first means a crash mid-announce costs
  some notifications, where the other order would send the whole board a
  second set on the next pass. Making delivery exactly-once needs a
  per-recipient ledger, and that is a bar to raise everywhere at once rather
  than for one tool.

Publishing is also what puts a notice into the search index. The index is
maintained by triggers, and no trigger fires on the passage of time — but the
claim above is a real write to the row, and ``published_at`` is one of the
columns the search trigger watches. The statement that publishes is therefore
the statement that indexes.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import cast

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, and_, func, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import PostMessages
from app.core.search import SearchEntityType
from app.core.tools import Tool
from app.db.guild_standing import ActorContext
from app.db.query import ids_in
from app.models.platform.notification import NotificationType
from app.models.platform.user import User
from app.models.tenant._mixins import ActorKind
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.post import Post
from app.schemas.tenant.post import PostUpdate, post_body_too_long
from app.services import notifications as notifications_service
from app.services.notifications import PluginAuthor
from app.services.platform import accounts as accounts_service
from app.services.tenant import attachments as attachments_service
from app.services.tenant import content_references
from app.services.tenant import metadata as metadata_service
from app.services.tenant import post_polls as post_polls_service
from app.services.tenant import posts as posts_service
from app.services.tenant import tags as tags_service
from app.services.tenant.relationships import Endpoint

logger = logging.getLogger(__name__)


def validated_body(body: dict | None) -> dict:
    """A notice's body, or a 422 saying it is too long.

    The rule itself lives with the schema (``post_body_too_long``) because an
    import applies the same one; this only maps it to a status code.
    """
    clean = body or {}
    if post_body_too_long(clean):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=PostMessages.BODY_TOO_LONG,
        )
    return clean


async def update_post(
    session: AsyncSession,
    post: Post,
    changes: PostUpdate,
    *,
    user: User | None,
    context: ActorContext,
) -> Post:
    """Write ``changes`` to ``post``, which the caller commits: its headline,
    its body, or a schedule not yet reached. Clearing the schedule posts it
    now, and holding back one already up is refused."""
    updated = False
    publish_now = False
    now = datetime.now(UTC)
    update_data = changes.model_dump(exclude_unset=True)

    if "name" in update_data and update_data["name"] is not None:
        post.name = update_data["name"].strip()
        updated = True
    body_changed = False
    if "body" in update_data and update_data["body"] is not None:
        post.body = validated_body(update_data["body"])
        body_changed = True
        updated = True
    if "scheduled_for" in update_data:
        when = update_data["scheduled_for"]
        if post.published_at is not None:
            # Already up. "Post it now" (a null) is simply nothing left to do;
            # holding it back again is refused, because the people it was
            # announced to have already been told.
            if when is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=PostMessages.ALREADY_PUBLISHED,
                )
        elif when is not None and when > now:
            post.scheduled_for = when
            updated = True
        else:
            # Cleared, or moved to a moment that has passed: it goes up now.
            post.scheduled_for = None
            post.published_at = now
            publish_now = True
            updated = True

    if updated:
        post.updated_at = now
        session.add(post)
        if body_changed:
            await content_references.sync_for_entity(
                session,
                Endpoint(SearchEntityType.post, post.id),
                body=post.body,
                author_id=context.user_id,
            )
            await attachments_service.claim_uploads(session, post)
        if publish_now:
            await post_polls_service.open_lapsed_polls(session, [post.id], now=now)
            author = await notifications_service.author_of(session, context, user)
            await announce_written(session, post, author)
    return post


async def announce_written(
    session: AsyncSession, post: Post, author: User | PluginAuthor
) -> None:
    """Tell the notice's audience it is up.

    Needs the sharing and the initiative roster loaded, which the row written a
    moment ago does not have — so it is re-read through the post loader before
    the fan-out reads its grants. The session does not autoflush, so the write
    that made it publishable has to reach the database first: without that the
    re-read would replace the pending row with the one still on disk.
    """
    await session.flush()
    hydrated = await posts_service.get_post(session, post.id, populate_existing=True)
    if hydrated is None:  # pragma: no cover — written in this transaction
        return
    await announce_post(session, hydrated, author=author)


async def announce_post(
    session: AsyncSession,
    post: Post,
    *,
    author: User | PluginAuthor,
) -> None:
    """Tell everyone the notice was shared with that it is up.

    The audience is the post's own sharing — :func:`posts.audience_user_ids`,
    which resolves the same grant rows the per-request check reads. A notice
    shared with three people interrupts three people; posting to a subset of a
    large initiative does not ring everyone's bell.

    Delivered through ``notifications.notify``, which is where somebody who
    ignores the author drops out.

    ``author`` is the person who posted it, or the installed plug-in that did,
    named by the plug-in's name and by no account.
    """
    recipient_ids = sorted(
        await posts_service.audience_user_ids(session, post, exclude=author.id)
    )
    author_name = await notifications_service.actor_name(session, author)
    await notifications_service.notify(
        session,
        NotificationType.post_published,
        recipient_ids,
        about=(Tool.post.value, cast(int, post.id)),
        key="post.published",
        values={"actor": author_name, "post": post.name},
        data={"post_id": post.id, "author_name": author_name, "author_id": author.id},
        actor=author,
    )


async def _author_of(session: AsyncSession, post: Post) -> User | PluginAuthor | None:
    """Who posted a notice, for its announcement: the member, or the installed
    plug-in. ``None`` for Initiative's, or when that account or install is gone."""
    if post.created_by is None:
        return None
    if post.created_by_kind == ActorKind.member:
        return await accounts_service.load_one(post.created_by)
    name = (
        await session.exec(
            select(GuildPlugin.name).where(GuildPlugin.id == post.created_by)
        )
    ).first()
    return PluginAuthor(name=name) if name is not None else None


def scheduled() -> ColumnElement[bool]:
    """A notice waiting for its time: scheduled, not yet up, not in the trash."""
    return and_(
        Post.published_at.is_(None),  # type: ignore[union-attr]
        Post.scheduled_for.is_not(None),  # type: ignore[union-attr]
        Post.deleted_at.is_(None),  # type: ignore[union-attr]
    )


def next_due(_now: datetime):
    """When the community's next scheduled notice goes up."""
    return select(func.min(Post.scheduled_for)).where(scheduled())


async def publish_due_posts(session: AsyncSession, *, now: datetime) -> list[int]:
    """Publish every scheduled notice whose time has come, in one guild.

    The session is already routed into that guild's schema. Returns the ids
    published, which is what the tests assert on. Commits: the claim has to be
    durable before anything leaves for an inbox or a device.

    Trashed drafts are left alone: a notice somebody threw away must not go up
    on schedule. Restoring it puts it back in scope, and the next pass sends it.
    """
    claimed = (
        await session.exec(
            update(Post)
            .where(scheduled(), Post.scheduled_for <= now)  # type: ignore[operator]
            .values(published_at=now, updated_at=now)
            .returning(Post.id)
        )
    ).all()
    post_ids = [row[0] for row in claimed]
    if not post_ids:
        return []
    await post_polls_service.open_lapsed_polls(session, post_ids, now=now)

    # The claim is durable before a single email or push goes out. Sending
    # first would mean a failure anywhere below rolls ``published_at`` back
    # while the messages stay sent, and the next pass — seeing NULL again —
    # announces the same notices to the same people.
    await session.commit()

    posts = (
        (
            await session.exec(
                select(Post)
                .where(ids_in(Post.id, post_ids))
                .options(*posts_service.list_loader_options())
            )
        )
        .unique()
        .all()
    )
    await tags_service.annotate_tags(session, posts)
    await metadata_service.annotate_properties(session, posts)
    for post in posts:
        author = await _author_of(session, post)
        if author is None:
            # The account is gone; the notice still goes up, silently.
            logger.warning("Post %s published with no author to attribute", post.id)
            continue
        await announce_post(session, post, author=author)
    return post_ids
