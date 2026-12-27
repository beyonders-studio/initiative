"""What an activity card shows of the item itself: the task or event as it is
now, the newest comment on it, and what its latest change took it from.

Read for one page of the feed, on the reader's own session, a query or a few
per kind of thing on the page. Whether an item waits on the reader is worked
out from these by whoever draws the card.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, literal, not_, or_, tuple_
from sqlalchemy.dialects.postgresql import ARRAY, distinct_on
from sqlalchemy.orm import selectinload
from sqlalchemy.types import Text
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.reactions import ReactionTarget
from app.core.search import SearchEntityType
from app.db.query import ids_in
from app.db.session import routed_tools
from app.models.tenant._mixins import ActorKind
from app.models.tenant.calendar_event import (
    CalendarEvent,
    CalendarEventAnswer,
    CalendarEventAttendee,
    RSVPStatus,
)
from app.models.tenant.comment import Comment, in_thread
from app.models.tenant.revision import Revision
from app.models.tenant.task import TaskStatus
from app.schemas.tenant.activity import (
    ActivityComment,
    ActivityEntry,
    ActivityEvent,
    ActivityWas,
)
from app.schemas.tenant.comment import CommentAuthor
from app.schemas.tenant.task_status import TaskStatusRead
from app.services.tenant import activity_feed, calendar_occurrences, task_queries
from app.services.tenant import reactions as reactions_service
from app.services.tenant.activity_feed import FeedEntry, Verb

#: What a card says an item was before, by the table each is a column of.
_WAS_COLUMNS = {
    "tasks": ("task_status_id", "start_date", "due_date"),
    "calendar_events": ("start_at",),
}
#: The verbs whose change may have moved one of them.
_MOVES = {Verb.moved.value, Verb.completed.value, Verb.scheduled.value}


async def _comments(
    session: AsyncSession, entries: list[FeedEntry], *, reader_id: int
) -> dict[tuple[str, int], ActivityComment]:
    """The newest comment somebody else made on each item commented on."""
    items = [
        (entry.entity_type, entry.entity_id)
        for entry in entries
        if Verb.commented.value in entry.verbs
    ]
    if not items:
        return {}
    comments = (
        await session.exec(
            select(Comment)
            .ext(distinct_on(Comment.subject_type, Comment.subject_id))
            .where(
                ids_in(tuple_(Comment.subject_type, Comment.subject_id), items),
                in_thread(),
                col(Comment.removed_at).is_(None),
                col(Comment.held_at).is_(None),
                not_(
                    and_(
                        Comment.created_by_kind == ActorKind.member,
                        Comment.created_by == reader_id,
                    )
                ),
            )
            .options(selectinload(Comment.author))  # type: ignore[arg-type]
            .order_by(
                col(Comment.subject_type),
                col(Comment.subject_id),
                col(Comment.id).desc(),
            )
        )
    ).all()
    reactions = await reactions_service.load_reactions(
        session,
        target=ReactionTarget.comment,
        target_ids=[comment.id for comment in comments],
    )
    return {
        (comment.subject_type, comment.subject_id): ActivityComment(
            id=comment.id,
            content=comment.content,
            author=(
                CommentAuthor.model_validate(comment.author) if comment.author else None
            ),
            reactions=reactions_service.summarize(
                reactions.get(comment.id, []), viewer_id=reader_id
            ),
        )
        for comment in comments
    }


async def _events(
    session: AsyncSession, ids: list[int], *, reader_id: int
) -> dict[int, ActivityEvent]:
    """The events, each with the reader's answer where they are asked. A
    repeating event is answered a date at a time on its own page, so it
    carries none."""
    if not ids:
        return {}
    events = (
        await session.exec(select(CalendarEvent).where(ids_in(CalendarEvent.id, ids)))
    ).all()
    asked = set(
        (
            await session.exec(
                select(CalendarEventAttendee.calendar_event_id).where(
                    ids_in(CalendarEventAttendee.calendar_event_id, ids),
                    CalendarEventAttendee.user_id == reader_id,
                )
            )
        ).all()
    )
    keys = {
        event.id: calendar_occurrences.answer_key(event)
        for event in events
        if event.id in asked and event.recurrence is None
    }
    answers: dict[tuple[int, datetime | None], RSVPStatus] = {}
    if keys:
        answers = {
            (answer.calendar_event_id, answer.occurrence_start): answer.rsvp_status
            for answer in (
                await session.exec(
                    select(CalendarEventAnswer).where(
                        CalendarEventAnswer.user_id == reader_id,
                        or_(
                            *(
                                and_(
                                    CalendarEventAnswer.calendar_event_id == event_id,
                                    col(
                                        CalendarEventAnswer.occurrence_start
                                    ).is_not_distinct_from(start),
                                )
                                for event_id, start in keys.values()
                            )
                        ),
                    )
                )
            ).all()
        }
    return {
        event.id: ActivityEvent(
            start_at=event.start_at,
            end_at=event.end_at,
            all_day=event.all_day,
            rsvp_status=(
                answers.get(keys[event.id], RSVPStatus.pending)
                if event.id in keys
                else None
            ),
        )
        for event in events
        if event.id is not None
    }


async def _was(
    session: AsyncSession, items: list[tuple[str, int]], *, reader_id: int
) -> dict[tuple[str, int], ActivityWas]:
    """What each item's latest move took it from, by its history, which its
    editors alone can read (``items`` are ones the reader can edit). A move the
    reader made since says nothing of anybody else's."""
    if not items:
        return {}
    rows = (
        await session.exec(
            select(
                Revision.item_kind,
                Revision.item_id,
                Revision.source,
                Revision.changes,
                Revision.editors,
            )
            .ext(distinct_on(Revision.item_kind, Revision.item_id))
            .where(
                ids_in(tuple_(Revision.item_kind, Revision.item_id), items),
                or_(
                    *(
                        and_(
                            Revision.source == table,
                            col(Revision.changes).op("?|")(
                                literal(list(columns), ARRAY(Text))
                            ),
                        )
                        for table, columns in _WAS_COLUMNS.items()
                    )
                ),
            )
            .order_by(
                col(Revision.item_kind), col(Revision.item_id), col(Revision.id).desc()
            )
        )
    ).all()
    before = {
        (kind, item_id): {
            column: changes[column][0]
            for column in _WAS_COLUMNS[source]
            if column in changes
        }
        for kind, item_id, source, changes, editors in rows
        if reader_id not in editors
    }
    status_ids = {
        values["task_status_id"]
        for values in before.values()
        if values.get("task_status_id") is not None
    }
    statuses = {
        status.id: TaskStatusRead.model_validate(status)
        for status in (
            (
                await session.exec(
                    select(TaskStatus).where(ids_in(TaskStatus.id, status_ids))
                )
            ).all()
            if status_ids
            else ()
        )
    }
    return {
        item: ActivityWas(
            task_status=statuses.get(values.get("task_status_id")),
            start_date=values.get("start_date"),
            due_date=values.get("due_date"),
            start_at=values.get("start_at"),
        )
        for item, values in before.items()
    }


async def cards(
    session: AsyncSession, entries: list[FeedEntry], *, reader_id: int
) -> list[ActivityEntry]:
    """The feed's entries, each with what its card shows of the item."""
    editable = await activity_feed.editable(session, entries)

    def of(kind: SearchEntityType) -> list[int]:
        return [e.entity_id for e in entries if e.entity_type == kind.value]

    tasks = await task_queries.list_reads_by_id(session, of(SearchEntityType.task))
    events = await _events(
        session, of(SearchEntityType.calendar_event), reader_id=reader_id
    )
    comments = await _comments(session, entries, reader_id=reader_id)
    was = await _was(
        session,
        [
            item
            for entry in entries
            if (item := (entry.entity_type, entry.entity_id)) in editable
            and _MOVES.intersection(entry.verbs)
        ],
        reader_id=reader_id,
    )
    commentable = routed_tools(session).comment_targets
    shown = []
    for entry in entries:
        item = (entry.entity_type, entry.entity_id)
        task = entry.entity_type == SearchEntityType.task.value
        event = entry.entity_type == SearchEntityType.calendar_event.value
        shown.append(
            ActivityEntry.model_validate(entry).model_copy(
                update={
                    "editable": item in editable,
                    "task": tasks.get(entry.entity_id) if task else None,
                    "event": events.get(entry.entity_id) if event else None,
                    "commentable": entry.entity_type in commentable,
                    "comment": comments.get(item),
                    "was": was.get(item),
                }
            )
        )
    return shown
