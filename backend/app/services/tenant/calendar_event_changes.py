"""Changing a calendar event and putting one in the trash: what its single
routes and the bulk ones write, row by row, with the notices that go with it.

For a repeating event the change names which occurrences it is for, as the
single routes take it. Nothing here commits, so a caller can write many events
in one transaction.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import HTTPException, status
from pydantic import AwareDatetime
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import resource_access
from app.core.messages import CalendarEventMessages
from app.core.tools import Tool
from app.db.guild_standing import ActorContext
from app.models.platform.notification import NotificationType
from app.models.platform.user import User
from app.models.tenant.calendar import Calendar
from app.models.tenant.calendar_event import CalendarEvent, RSVPStatus
from app.models.tenant.property import PropertyValue
from app.schemas.recurrence import OccurrenceScope
from app.schemas.tenant.calendar_event import CalendarEventUpdate
from app.services import notifications as notifications_service
from app.services.permissions import Action
from app.services.tenant import attachments as attachments_service
from app.services.tenant import calendar_events as events_service
from app.services.tenant import calendar_occurrences as occurrences_service
from app.services.tenant import overwrites, required_fields
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service
from app.services.tenant.soft_delete import trash


async def writable_calendar(
    session: AsyncSession,
    calendar_id: int,
    user: User | None,
    context: ActorContext,
) -> Calendar:
    """Load a calendar the request may write events into — the gate for
    creating or moving events into it."""
    return await resource_access.load_authorized(
        session,
        Tool.calendar,
        calendar_id,
        user,
        context,
        action=Action.contribute,
    )


async def notify_about_event(
    session: AsyncSession,
    notification_type: NotificationType,
    user_ids: list[int | None],
    event: CalendarEvent,
    *,
    key: str,
    actor: User | notifications_service.PluginAuthor,
    role: str,
    data: dict[str, Any] | None = None,
    values: dict[str, str] | None = None,
    at: datetime | None = None,
) -> None:
    """Tell ``user_ids`` something about ``event``, naming whoever did it in
    ``role`` (organizer, editor, …): the person, or an installed plug-in by its
    name. The time is each reader's own, and ``at`` names one occurrence."""
    name = await notifications_service.actor_name(session, actor)
    await notifications_service.notify(
        session,
        notification_type,
        user_ids,
        about=("calendar_event", cast(int, event.id)),
        key=key,
        values={
            "event": event.title,
            role: name,
            "when": lambda reader: notifications_service.event_when(event, reader, at),
            **(values or {}),
        },
        data={
            "event_id": event.id,
            "start_at": (at or event.start_at).isoformat(),
            f"{role}_name": name,
            **(data or {}),
        },
        actor=actor,
    )


async def attending(session: AsyncSession, told_ids: list[int]) -> list[int | None]:
    """Everyone attending the rows ``told_ids``, read before they go. A
    declined attendee already isn't attending, so is not told it is cancelled
    (as for updates and reminders)."""
    return [
        user_id
        for user_id, answer in (
            await occurrences_service.attendees_of(session, told_ids)
        ).items()
        if answer != RSVPStatus.declined
    ]


async def tell_cancelled(
    session: AsyncSession,
    event: CalendarEvent,
    cancel_ids: list[int | None],
    actor: User | notifications_service.PluginAuthor,
    at: datetime | None = None,
) -> None:
    """Tell ``cancel_ids`` that ``event``, or its occurrence at ``at``, is
    cancelled."""
    await notify_about_event(
        session,
        NotificationType.event_cancelled,
        cancel_ids,
        event,
        key="event.cancelled",
        actor=actor,
        role="canceller",
        at=at,
    )


async def followed(session: AsyncSession, event: CalendarEvent, field: str) -> None:
    """After a list changed on ``event``: an occurrence's own row now holds its
    own, and a series' overrides that didn't change it follow."""
    if event.series_id is None and event.recurrence:
        event = await resource_access.reload_child(session, CalendarEvent, event.id)
    await occurrences_service.followed(session, event, field)


async def written(session: AsyncSession, event_ids: Sequence[int], field: str) -> None:
    """After a list was written on these events by a route of its own, as the
    tags' and the properties': what :func:`followed` does for each."""
    await session.flush()
    for event_id in event_ids:
        event = await session.get(CalendarEvent, event_id)
        if event is not None:
            await followed(session, event, field)


async def update_event(
    session: AsyncSession,
    event: CalendarEvent,
    changes_in: CalendarEventUpdate,
    *,
    user: User | None,
    context: ActorContext,
) -> CalendarEvent:
    """Write ``changes_in`` to ``event``, and return the row it was written
    to: for a repeating event, ``scope`` says which occurrences, ``this`` one
    (named by ``occurrence``) becoming a row of its own, ``following`` ending
    the series before it and starting a new one there, and ``all`` changing
    the series, its times moving every occurrence by as much as they move the
    one named. Changing an occurrence that has a row of its own changes that
    row, unless the scope says otherwise."""
    if "description_base" in changes_in.model_fields_set:
        # Checked against the event as its reader saw it, whichever
        # occurrences the change is then for.
        await overwrites.refuse_written_over(
            session, event, "description", changes_in.description_base
        )
    changes = changes_in.model_dump(
        exclude_unset=True,
        exclude={"scope", "occurrence", "tz", "description_base"},
    )
    scope, at = changes_in.scope, changes_in.occurrence
    alone = {"recurrence", "calendar_id", "rsvp_open"}

    if event.series_id is not None:
        if scope in (None, "this"):
            if alone & set(changes):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=CalendarEventMessages.OCCURRENCE_FOLLOWS_SERIES,
                )
            return await _apply_update(
                session, event, changes, changes_in, user, context
            )
        # From this occurrence on, or every one: its series, from its start,
        # and the fields changed follow the series again here.
        occurrences_service.unmark(event, changes)
        session.add(event)
        at = event.original_start
        event = await resource_access.load_child(
            session, CalendarEvent, event.series_id, action=Action.contribute
        )

    if event.recurrence and scope == "this":
        if alone & set(changes):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=CalendarEventMessages.OCCURRENCE_FOLLOWS_SERIES,
            )
        made = await occurrences_service.occurrence(
            session, event, occurrences_service.require_occurrence(event, at)
        )
        await session.flush()
        target = await resource_access.reload_child(session, CalendarEvent, made.id)
        return await _apply_update(session, target, changes, changes_in, user, context)

    if event.recurrence and scope == "following":
        at = occurrences_service.require_occurrence(event, at)
        if at != event.start_at.astimezone(UTC):
            rest = await occurrences_service.split(session, event, at)
            event = await resource_access.reload_child(session, CalendarEvent, rest.id)
        # The times sent are this occurrence's, which starts the new series.
        return await _apply_update(session, event, changes, changes_in, user, context)

    if event.recurrence and at is not None and {"start_at", "end_at"} & set(changes):
        # Every occurrence moves as the one named does.
        at = occurrences_service.require_occurrence(event, at)
        length = event.end_at - event.start_at
        new_start = changes.get("start_at") or at
        new_end = changes.get("end_at") or new_start + length
        changes["start_at"] = event.start_at + (new_start - at)
        changes["end_at"] = changes["start_at"] + (new_end - new_start)
    return await _apply_update(session, event, changes, changes_in, user, context)


async def _apply_update(
    session: AsyncSession,
    event: CalendarEvent,
    update_data: dict,
    event_in: CalendarEventUpdate,
    user: User | None,
    context: ActorContext,
) -> CalendarEvent:
    """Write ``update_data`` to one event row, and to a series' overrides
    what they follow of it."""
    required = await required_fields.required_of(session, context, event)
    # Snapshot fields that drive the "updated"/"rescheduled" notification before
    # the in-place mutation below.
    old_title = event.title
    old_rsvp_open = event.rsvp_open
    old_location = event.location
    old_all_day = event.all_day
    old_start = event.start_at
    old_end = event.end_at
    old_description = event.description
    old_shift = event.recurrence_shift
    old_recurrence = event.recurrence
    old_calendar = event.calendar_id

    updated = False
    # The events leaving their initiative, the series' overrides with it.
    leaving: list[int] = []
    # Their values of the destination calendar's properties, put back once
    # they are in it.
    carried: list[PropertyValue] = []

    if "calendar_id" in update_data and update_data["calendar_id"] != event.calendar_id:
        # Moving between calendars needs write on the destination too.
        destination = await writable_calendar(
            session, update_data["calendar_id"], user, context
        )
        # And the move may not cross the guild/initiative line in either
        # direction: an event carries its attendees, property values and
        # links, all of which belong to one side of it.
        if (destination.initiative_id is None) != (
            event.calendar.initiative_id is None
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=CalendarEventMessages.CANNOT_CROSS_SCOPE,
            )
        await resource_access.require_may_move(session, event, destination)
        # Its calendar's properties go onto the destination's of the same
        # name and type, and the rest is dropped, as a task's do. The series'
        # overrides move with it, so theirs too. Taken off before the move,
        # while the values still resolve.
        overrides = await occurrences_service.overrides(session, event)
        moving = [int(e.id or 0) for e in (event, *overrides)]
        carried = await properties_service.lift_values(
            session, "calendar_event", moving, Tool.calendar.value, destination.id
        )
        if destination.initiative_id != event.calendar.initiative_id:
            leaving = moving
            # The overrides follow the series' tags, whose initiative's ones
            # go.
            for override in overrides:
                occurrences_service.unmark(override, ["tags"])
                session.add(override)
        event.calendar_id = update_data["calendar_id"]
        # Tags given with the move are held to where it now sits.
        await session.flush()
        # Only those who can open the destination stay on the list.
        await events_service.set_event_attendees(
            session,
            event,
            [attendee.user_id for attendee in event.attendees],
            calendar=destination,
            carried=True,
        )
        updated = True

    previous_start, previous_all_day = event.start_at, event.all_day
    for field in (
        "title",
        "description",
        "location",
        "start_at",
        "end_at",
        "all_day",
        "rsvp_open",
    ):
        if field in update_data:
            value = update_data[field]
            setattr(event, field, value.strip() if field == "title" else value)
            updated = True

    occurrences_service.repeat_edited(
        event,
        update_data.get("recurrence", ...),
        old_recurrence=old_recurrence,
        previous_start=previous_start,
        previous_all_day=previous_all_day,
        tz=event_in.tz,
    )
    if "recurrence" in update_data:
        updated = True

    if update_data.get("tags") is not None and event_in.tags is not None:
        await tags_service.set_entity_tags(
            session,
            tags_service.EXTRA_TAG_LINKS["calendar_event"],
            guild_id=context.guild_id,
            entity_id=event.id,
            tags=event_in.tags,
        )
        await session.flush()
        # An occurrence's own tags stay its own; a series' reach its
        # occurrences that kept the series' tags.
        await followed(session, event, "tags")
        updated = True
    if event_in.properties is not None:
        # What it sends are the event's values in the calendar it may be
        # moving to, and those of the overrides that follow it: only an
        # override's own are put back.
        own = {
            int(override.id or 0)
            for override in await occurrences_service.overrides(session, event)
            if "properties" in override.overridden_fields
        }
        carried = [value for value in carried if value.entity_id in own]
        await properties_service.write_on_update(session, event, event_in.properties)
        await session.flush()
        # The same for its properties.
        await followed(session, event, "properties")
        updated = True

    # Validate dates after applying partial updates
    if updated:
        if event.end_at < event.start_at:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=CalendarEventMessages.ENDS_BEFORE_START,
            )
        event.updated_at = datetime.now(UTC)
        session.add(event)
        if event.series_id is not None:
            # What this occurrence now says differently from its series.
            await occurrences_service.remark(session, event)

        time_changed = event.start_at != old_start or event.end_at != old_end
        if event.series_id is None and (old_recurrence or event.recurrence):
            # What the series' overrides follow of it.
            if (
                time_changed
                or event.all_day != old_all_day
                or event.recurrence != old_recurrence
            ):
                await occurrences_service.rehome(
                    session,
                    event,
                    old_shift=old_shift,
                    old_start=old_start,
                    deleted_by=context.user_id,
                )
            changed = {
                name
                for name, before in (
                    ("title", old_title),
                    ("description", old_description),
                    ("location", old_location),
                    ("rsvp_open", old_rsvp_open),
                )
                if getattr(event, name) != before
            }
            if time_changed or event.all_day != old_all_day:
                changed |= set(occurrences_service.TIMES)
            if event.calendar_id != old_calendar:
                changed.add("attendees")
            await occurrences_service.follow(session, event, changed)
        # Once the overrides have followed it there too.
        session.add_all(carried)
        await session.flush()
        await tags_service.moved(session, "calendar_event", leaving)

        # Attendees hear of the change from the change log, as everyone
        # subscribed to the event does (``subscription_notices``).

        # A move that writes nothing a file shows from carries the event's own.
        await attachments_service.claim_uploads(
            session,
            event,
            carried="calendar_id" in update_data
            and not attachments_service.shows_files(CalendarEvent, update_data),
        )
    session.add(event)
    await required_fields.refuse_emptied(session, required)
    return event


async def delete_event(
    session: AsyncSession,
    event: CalendarEvent,
    *,
    user: User | None,
    context: ActorContext,
    scope: OccurrenceScope | None = None,
    occurrence: AwareDatetime | None = None,
) -> None:
    """Put ``event`` in the trash, its attendees told it is cancelled. For a
    repeating event, ``scope`` says which occurrences: ``this`` one (named by
    ``occurrence``) is skipped, ``following`` ends the series before it, and
    ``all`` bins the series with every occurrence of it. Deleting an
    occurrence that has a row of its own skips it, unless the scope says
    otherwise."""
    # Whose attendees hear of it: an occurrence's own row's, or the event's.
    told = event
    if event.series_id is not None:
        at = event.original_start
        event = await resource_access.load_child(
            session, CalendarEvent, event.series_id, action=Action.contribute
        )
        scope = scope or "this"
    else:
        at = occurrence
    if scope in ("following", "all") and event.recurrence:
        # Everyone attending an occurrence that goes: each one's own row from
        # the one named on (every one, for all), and the series' attendees if
        # any occurrence that goes has no row of its own.
        since = event.start_at if scope == "all" or at is None else at.astimezone(UTC)
        rows = [
            override
            for override in await occurrences_service.overrides(session, event)
            if override.original_start is not None
        ]
        told_ids = [
            override.id
            for override in rows
            if cast(datetime, override.original_start).astimezone(UTC)
            >= since.astimezone(UTC)
        ]
        if occurrences_service.has_plain_from(
            event, since, [cast(datetime, override.original_start) for override in rows]
        ):
            told_ids.append(event.id)
    else:
        told_ids = [told.id]
    cancel_ids = await attending(session, told_ids)
    actor = await notifications_service.author_of(session, context, user)

    async def tell(when: datetime | None = None) -> None:
        await tell_cancelled(session, event, cancel_ids, actor, when)

    if event.recurrence and scope == "this":
        at = occurrences_service.require_occurrence(event, at)
        await occurrences_service.skip(session, event, at, deleted_by=context.user_id)
        await tell(at)
        return
    if event.recurrence and scope == "following":
        at = occurrences_service.require_occurrence(event, at)
        if await occurrences_service.end_before(
            session, event, at, deleted_by=context.user_id
        ):
            # Named by the first occurrence that no longer happens.
            await tell(at)
            return
    await tell()
    await trash(
        session,
        event,
        deleted_by_user_id=context.user_id,
    )
