"""Calendar event endpoints — CRUD, attendees and tags.

Events live inside a calendar and carry no grants of their own: read access is
read on the parent calendar, and every write is write on the parent calendar —
exactly the way tasks inherit project access. Sharing is managed on the
calendar (``PUT /calendars/{id}/grants``), never per event.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import AwareDatetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.api import resource_access, tool_copy
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    GuildContextDep,
    IncludeDeletedDep,
    RLSSessionDep,
    get_current_active_user,
    plugin_scope,
)
from app.api.refusals import (
    refuses,
    refusing,
)
from app.core import recurrence
from app.core.identity_boundary import PersonId
from app.core.messages import (
    AttachmentMessages,
    CalendarEventMessages,
    CommonMessages,
    FormMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    PropertyMessages,
    QueryMessages,
    TagMessages,
    ToolLayoutMessages,
)
from app.core.tools import Tool
from app.models.platform.notification import NotificationType
from app.models.platform.user import User
from app.models.tenant.calendar_event import (
    CalendarEvent,
    CalendarEventAttendee,
    RSVPStatus,
)
from app.schemas.query import ItemList
from app.schemas.recurrence import OccurrenceScope
from app.schemas.tenant.calendar_event import (
    CalendarEventCreate,
    CalendarEventRead,
    CalendarEventRSVPUpdate,
    CalendarEventSummary,
    CalendarEventUpdate,
    OccurrenceRequest,
    serialize_calendar_event,
    serialize_calendar_event_summary,
)
from app.schemas.tenant.ical import (
    ICalImportError,
    ICalImportProblem,
    ICalImportRequest,
    ICalImportResult,
    ICalParseRequest,
    ICalParseResult,
)
from app.services import notifications as notifications_service
from app.services import permissions as permissions_service
from app.services.permissions import Action
from app.services.tenant import attachments as attachments_service
from app.services.tenant import calendar_event_changes as event_changes
from app.services.tenant import calendar_events as events_service
from app.services.tenant import calendar_occurrences as occurrences_service
from app.services.tenant import forms as forms_service
from app.services.tenant import (
    ical_service,
    personal_items,
    required_fields,
)
from app.services.tenant import metadata as metadata_service
from app.services.tenant import tags as tags_service

router = APIRouter(route_class=ActorRoute)

logger = logging.getLogger(__name__)

#: The routes an installed plug-in may call. An event answers to its calendar, so
#: they name the calendars scopes.
CalendarsRead = Annotated[ActorContext, Depends(plugin_scope("calendars:read"))]
CalendarsWrite = Annotated[ActorContext, Depends(plugin_scope("calendars:write"))]


#: The widest date window a calendar read may ask for: the year view plus
#: margin for time-zone offsets.
MAX_CALENDAR_WINDOW = timedelta(days=400)


@dataclass(frozen=True)
class CalendarWindow:
    start_after: datetime
    start_before: datetime


@refusing({422: [CalendarEventMessages.WINDOW_INVALID]})
def calendar_window(
    start_after: datetime = Query(
        description="Where the window starts. UTC without a zone."
    ),
    start_before: datetime = Query(description="Where it ends."),
) -> CalendarWindow:
    """The date window a calendar read covers, required and bounded.

    A bound without a zone is read as UTC. The window must not end before it
    starts, nor span more than ``MAX_CALENDAR_WINDOW``.
    """
    if start_after.tzinfo is None:
        start_after = start_after.replace(tzinfo=UTC)
    if start_before.tzinfo is None:
        start_before = start_before.replace(tzinfo=UTC)
    if not timedelta(0) <= start_before - start_after <= MAX_CALENDAR_WINDOW:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=CalendarEventMessages.WINDOW_INVALID,
        )
    return CalendarWindow(start_after=start_after, start_before=start_before)


CalendarWindowDep = Annotated[CalendarWindow, Depends(calendar_window)]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _refetch_event(session: ActorSessionDep, event_id: int) -> CalendarEvent:
    return await resource_access.reload_child(session, CalendarEvent, event_id)


async def _notify_invited(
    session: ActorSessionDep,
    event: CalendarEvent,
    user_ids: list[int],
    current_user: User | None,
    guild_context: ActorContext,
) -> None:
    """Tell each of ``user_ids`` they were invited to ``event``."""
    await event_changes.notify_about_event(
        session,
        NotificationType.event_invitation,
        list(user_ids),
        event,
        key="event.invitation",
        actor=await notifications_service.author_of(
            session, guild_context, current_user
        ),
        role="organizer",
    )


# ---------------------------------------------------------------------------
# iCal import
# ---------------------------------------------------------------------------


@router.post(
    "/import/parse",
    response_model=ICalParseResult,
    responses=refuses(
        {
            400: [
                CalendarEventMessages.ICAL_NO_EVENTS,
                CalendarEventMessages.ICAL_PARSE_FAILED,
            ]
        }
    ),
)
async def parse_ical_file(
    current_user: Annotated[User, Depends(get_current_active_user)],
    body: ICalParseRequest,
    _guild_context: GuildContextDep,
) -> ICalParseResult:
    """Parse an .ics file and return a preview of found events."""
    try:
        result = ical_service.parse_ical(body.ics_content, body.tz)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=CalendarEventMessages.ICAL_PARSE_FAILED,
        )
    if result.event_count == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=CalendarEventMessages.ICAL_NO_EVENTS,
        )
    return result


@router.post(
    "/import",
    response_model=ICalImportResult,
    responses=refuses(
        {
            400: [CalendarEventMessages.ICAL_PARSE_FAILED],
            403: [
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def import_ical_events(
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    body: ICalImportRequest,
) -> ICalImportResult:
    """Import events from an .ics file into a calendar. Requires write access
    on the target calendar."""
    calendar = await event_changes.writable_calendar(
        session, body.calendar_id, current_user, guild_context
    )

    try:
        events, errors, skipped = ical_service.build_calendar_events(
            content=body.ics_content,
            calendar_id=calendar.id,
            guild_id=guild_context.guild_id,
            tz=body.tz,
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=CalendarEventMessages.ICAL_PARSE_FAILED,
        )

    created = 0
    for position, event in enumerate(events, start=1):
        try:
            async with session.begin_nested():
                session.add(event)
                await session.flush()
            created += 1
        except Exception as exc:
            logger.warning(
                "iCal import into calendar %s could not save event %s of %s (%s)",
                calendar.id,
                position,
                len(events),
                type(exc).__name__,
            )
            errors.append(
                ICalImportError(problem=ICalImportProblem.not_saved, title=event.title)
            )

    if created > 0:
        await session.commit()

    return ICalImportResult(
        events_created=created,
        events_failed=len(events) - created + skipped,
        errors=errors,
    )


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


async def _serialized_event(
    session: AsyncSession,
    event: CalendarEvent,
    *,
    context: ActorContext,
    occurrence: datetime | None = None,
) -> CalendarEventRead:
    """``occurrence`` shows that one's answers in place of the series'."""
    return serialize_calendar_event(
        event,
        context=context,
        user_id=context.user_id,
        answers=(
            await occurrences_service.answers_for(session, event.id, occurrence)
            if occurrence is not None
            else await occurrences_service.answers_on(session, event)
        ),
        upcoming=occurrences_service.next_event(
            event,
            await occurrences_service.overrides(session, event),
            datetime.now(UTC),
        )
        if event.recurrence
        else None,
    )


async def _event_committed(
    session: AsyncSession,
    event_id: int,
    *,
    context: ActorContext,
    occurrence: datetime | None = None,
) -> CalendarEventRead:
    """Commit a write, and answer with the event re-read after it."""
    await session.commit()
    return await _serialized_event(
        session,
        await _refetch_event(session, event_id),
        context=context,
        occurrence=occurrence,
    )


@router.get(
    "/{event_id}",
    response_model=CalendarEventRead,
    responses=refuses(
        {403: [KindMessages.TOOL_NOT_ENABLED], 404: [KindMessages.NOT_FOUND]}
    ),
)
async def read_calendar_event(
    event_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CalendarsRead,
    include_deleted: IncludeDeletedDep = False,
    occurrence: AwareDatetime | None = Query(
        default=None,
        description="One occurrence of a repeating event, whose answers to show.",
    ),
) -> CalendarEventRead:
    """One event. For one that repeats, ``occurrence`` names the date to read."""
    event = await resource_access.load_child(session, CalendarEvent, event_id)
    return await _serialized_event(
        session,
        event,
        context=guild_context,
        occurrence=occurrence if event.recurrence else None,
    )


@router.get(
    "",
    response_model=ItemList[CalendarEventSummary],
    responses=refuses(
        {
            400: [QueryMessages.INVALID_CONDITIONS],
            422: [
                CalendarEventMessages.WINDOW_TOO_FULL,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
        }
    ),
)
async def list_calendar_events(
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CalendarsRead,
    window: CalendarWindowDep,
    initiative_id: int | None = Query(default=None),
    calendar_ids: list[int] | None = Query(
        default=None, description="Only the events in these calendars."
    ),
    tz: str | None = Query(default=None),
) -> ItemList[CalendarEventSummary]:
    """The events starting in the window, by start: a repeating one once for
    each of its occurrences there, ``original_start`` naming it, and one
    moved on its own at its new time. The calendar's entries list draws the
    same events beside tasks and projects for a person; this is the events
    alone, for an installed plug-in too.

    ``start_after``/``start_before`` are required; the window may span at most
    ``MAX_CALENDAR_WINDOW``. ``calendar_ids`` and ``initiative_id`` narrow it."""
    events = await events_service.query_guild_calendar_events(
        session,
        current_user,
        guild_context,
        initiative_id=initiative_id,
        calendar_ids=calendar_ids,
        start_after=window.start_after,
        start_before=window.start_before,
        tz=tz,
    )
    return ItemList(
        items=events_service.occurrences(
            [
                serialize_calendar_event_summary(
                    event,
                    user_id=current_user.id if current_user is not None else None,
                    context=guild_context,
                )
                for event in events
            ],
            window.start_after,
            window.start_before,
            tz,
            await occurrences_service.changed_starts(
                session, [event.id for event in events if event.recurrence]
            ),
        )
    )


@router.post(
    "",
    response_model=CalendarEventRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
            422: [
                CalendarEventMessages.RECURRENCE_INVALID,
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def create_calendar_event(
    event_in: CalendarEventCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CalendarsWrite,
) -> CalendarEventRead:
    """Create a calendar event. Requires write access on the calendar.

    The attendees it names are invited by whoever created it: the person, or
    an installed plug-in by its name. An installed plug-in's event has no creator.
    """
    calendar = await event_changes.writable_calendar(
        session, event_in.calendar_id, current_user, guild_context
    )

    # An all-day event's days are UTC dates, whatever zone it was made in.
    repeat, shift = (
        recurrence.stored(
            event_in.recurrence,
            event_in.start_at,
            None if event_in.all_day else event_in.tz,
            kind="event",
        )
        if event_in.recurrence
        else (None, 0)
    )
    event = CalendarEvent(
        calendar_id=event_in.calendar_id,
        title=event_in.title.strip(),
        description=event_in.description,
        location=event_in.location,
        start_at=event_in.start_at,
        end_at=event_in.end_at,
        all_day=event_in.all_day,
        rsvp_open=event_in.rsvp_open,
        recurrence=repeat,
        recurrence_shift=shift,
    )
    session.add(event)
    await session.flush()

    if event_in.attendee_ids:
        await events_service.set_event_attendees(
            session, event, event_in.attendee_ids, calendar=calendar
        )
    if event_in.tag_ids:
        await tags_service.set_entity_tags(
            session,
            tags_service.EXTRA_TAG_LINKS["calendar_event"],
            guild_id=guild_context.guild_id,
            entity_id=event.id,
            tag_ids=event_in.tag_ids,
        )

    await _notify_invited(
        session, event, event_in.attendee_ids or [], current_user, guild_context
    )

    await attachments_service.claim_uploads(session, event)
    await metadata_service.write_on_create(session, event, event_in.properties)
    await required_fields.refuse_missing(session, guild_context, event)
    return await _event_committed(session, event.id, context=guild_context)


@router.post(
    "/{event_id}/duplicate",
    response_model=CalendarEventRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            422: [
                CalendarEventMessages.NOT_AN_OCCURRENCE,
                CalendarEventMessages.OCCURRENCE_REQUIRED,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def duplicate_calendar_event(
    event_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CalendarsWrite,
    occurrence: AwareDatetime | None = Query(
        default=None,
        description="One date of a repeating event, copied as an event of its own.",
    ),
) -> CalendarEventRead:
    """Copy the event beside itself as "<title> (Copy)", with its invitees,
    who are invited to it as to a new event, its tags, links and properties. A
    repeating event comes with its occurrences changed on their own; one
    changed occurrence, or the ``occurrence`` named, is copied as an event of
    its own."""
    event = await resource_access.load_child(
        session, CalendarEvent, event_id, action=Action.contribute
    )
    copy = await tool_copy.duplicate_event(session, event, event.calendar, occurrence)
    invited = (
        await session.exec(
            select(CalendarEventAttendee.user_id).where(
                CalendarEventAttendee.calendar_event_id == copy.id
            )
        )
    ).all()
    await _notify_invited(session, copy, list(invited), current_user, guild_context)
    return await _event_committed(session, copy.id, context=guild_context)


@router.patch(
    "/{event_id}",
    response_model=CalendarEventRead,
    responses=refuses(
        {
            400: [
                CalendarEventMessages.CANNOT_CROSS_SCOPE,
                CalendarEventMessages.ENDS_BEFORE_START,
                CalendarEventMessages.OCCURRENCE_FOLLOWS_SERIES,
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                InitiativeMessages.CONTENT_KEPT_IN,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
            409: [CommonMessages.DESCRIPTION_CHANGED],
            422: [
                CalendarEventMessages.NOT_AN_OCCURRENCE,
                CalendarEventMessages.OCCURRENCE_REQUIRED,
                CalendarEventMessages.RECURRENCE_INVALID,
                CommonMessages.FIELD_CANNOT_BE_NULL,
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def update_calendar_event(
    event_id: int,
    event_in: CalendarEventUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CalendarsWrite,
) -> CalendarEventRead:
    """Update a calendar event. Requires write access on the calendar (and on
    the target calendar when moving the event).

    For a repeating event, ``scope`` says which occurrences: ``this`` one
    (named by ``occurrence``) becomes a row of its own, ``following`` ends the
    series before it and starts a new one there, and ``all`` changes the
    series, its times moving every occurrence by as much as they move the one
    named. Changing an occurrence that has a row of its own changes that row,
    unless the scope says otherwise."""
    event = await resource_access.load_child(
        session, CalendarEvent, event_id, action=Action.contribute
    )
    written = await event_changes.update_event(
        session, event, event_in, user=current_user, context=guild_context
    )
    return await _event_committed(session, written.id, context=guild_context)


@router.delete(
    "/{event_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            422: [
                CalendarEventMessages.NOT_AN_OCCURRENCE,
                CalendarEventMessages.OCCURRENCE_REQUIRED,
            ],
        }
    ),
)
async def delete_calendar_event(
    event_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    scope: OccurrenceScope | None = Query(
        default=None,
        description="For a repeating event: one occurrence, it and every later one, or all.",
    ),
    occurrence: AwareDatetime | None = Query(
        default=None, description="That occurrence, by its start in the series."
    ),
) -> None:
    """Soft-delete a calendar event. Requires write access on the calendar.

    For a repeating event, ``scope`` says which occurrences: ``this`` one
    (named by ``occurrence``) is skipped, ``following`` ends the series before
    it, and ``all`` bins the series with every occurrence of it. Deleting an
    occurrence that has a row of its own skips it, unless the scope says
    otherwise."""
    event = await resource_access.load_child(
        session, CalendarEvent, event_id, action=Action.contribute
    )
    await event_changes.delete_event(
        session,
        event,
        user=current_user,
        context=guild_context,
        scope=scope,
        occurrence=occurrence,
    )
    await session.commit()


async def _scoped_list_target(
    session: AsyncSession,
    event: CalendarEvent,
    field: str,
    scope: OccurrenceScope | None,
    at: datetime | None,
) -> CalendarEvent:
    """The row a list change (attendees) is written to, as an update's scope
    picks it: the occurrence's own row, a new series from it, or the series."""
    if event.series_id is not None:
        if scope in (None, "this"):
            return event
        occurrences_service.unmark(event, [field])
        session.add(event)
        at = event.original_start
        event = await resource_access.load_child(
            session, CalendarEvent, event.series_id, action=Action.contribute
        )
    if event.recurrence and scope == "this":
        target = await occurrences_service.occurrence(
            session, event, occurrences_service.require_occurrence(event, at)
        )
        return await _refetch_event(session, target.id)
    if event.recurrence and scope == "following":
        at = occurrences_service.require_occurrence(event, at)
        if at != event.start_at.astimezone(UTC):
            rest = await occurrences_service.split(session, event, at)
            return await _refetch_event(session, rest.id)
    return event


async def _repeating_or_404(session: AsyncSession, event_id: int) -> CalendarEvent:
    event = await resource_access.load_child(
        session, CalendarEvent, event_id, action=Action.contribute
    )
    if not event.recurrence:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=CalendarEventMessages.NOT_AN_OCCURRENCE,
        )
    return event


@router.post(
    "/{event_id}/occurrences",
    response_model=CalendarEventRead,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            422: [
                CalendarEventMessages.NOT_AN_OCCURRENCE,
                CalendarEventMessages.OCCURRENCE_REQUIRED,
            ],
        }
    ),
)
async def open_occurrence(
    event_id: int,
    body: OccurrenceRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CalendarsWrite,
) -> CalendarEventRead:
    """The occurrence starting at ``start`` as a row of its own, made from the
    series the first time it is asked for, so it can change, carry its own
    attendees or be linked to alone. Requires write access on the calendar."""
    series = await _repeating_or_404(session, event_id)
    override = await occurrences_service.occurrence(session, series, body.start)
    return await _event_committed(session, override.id, context=guild_context)


@router.post(
    "/{event_id}/occurrences/detach",
    response_model=CalendarEventRead,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            422: [
                CalendarEventMessages.NOT_AN_OCCURRENCE,
                CalendarEventMessages.OCCURRENCE_REQUIRED,
            ],
        }
    ),
)
async def detach_occurrence(
    event_id: int,
    body: OccurrenceRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CalendarsWrite,
) -> CalendarEventRead:
    """Copy the occurrence at ``start`` out into an event of its own, which
    the series then skips."""
    series = await _repeating_or_404(session, event_id)
    event = await occurrences_service.detach(session, series, body.start)
    return await _event_committed(session, event.id, context=guild_context)


@router.post(
    "/{event_id}/occurrences/skip",
    response_model=CalendarEventRead,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            422: [
                CalendarEventMessages.NOT_AN_OCCURRENCE,
                CalendarEventMessages.OCCURRENCE_REQUIRED,
            ],
        }
    ),
)
async def skip_occurrence(
    event_id: int,
    body: OccurrenceRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CalendarsWrite,
) -> CalendarEventRead:
    """Skip the series' occurrence at ``start``, as deleting just that one
    does: its attendees hear it is cancelled, and restoring it brings it
    back. Requires write access on the calendar."""
    series = await _repeating_or_404(session, event_id)
    at = occurrences_service.require_occurrence(series, body.start)
    # Whose attendees hear of it: the date's own row's, or the series'.
    own = [
        override.id
        for override in await occurrences_service.overrides(session, series)
        if override.original_start is not None
        and override.original_start.astimezone(UTC) == at
    ]
    cancel_ids = await event_changes.attending(session, own or [series.id])
    await occurrences_service.skip(
        session,
        series,
        at,
        deleted_by=current_user.id if current_user is not None else None,
    )
    await event_changes.tell_cancelled(
        session,
        series,
        cancel_ids,
        await notifications_service.author_of(session, guild_context, current_user),
        at,
    )
    series.updated_at = datetime.now(UTC)
    session.add(series)
    return await _event_committed(session, series.id, context=guild_context)


@router.post(
    "/{event_id}/occurrences/restore",
    response_model=CalendarEventRead,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            422: [CalendarEventMessages.NOT_AN_OCCURRENCE],
        }
    ),
)
async def restore_occurrence(
    event_id: int,
    body: OccurrenceRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CalendarsWrite,
) -> CalendarEventRead:
    """Bring back a skipped occurrence of the series."""
    series = await _repeating_or_404(session, event_id)
    await occurrences_service.bring_back(session, series, body.start)
    series.updated_at = datetime.now(UTC)
    session.add(series)
    return await _event_committed(session, series.id, context=guild_context)


@router.post(
    "/{event_id}/occurrences/add",
    response_model=CalendarEventRead,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            422: [CalendarEventMessages.NOT_AN_OCCURRENCE],
        }
    ),
)
async def add_occurrence(
    event_id: int,
    body: OccurrenceRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CalendarsWrite,
) -> CalendarEventRead:
    """Give the series an extra occurrence at ``start``."""
    series = await _repeating_or_404(session, event_id)
    series.recurrence = recurrence.with_extra(
        series.recurrence or "", series.recurrence_shift, body.start
    )
    series.updated_at = datetime.now(UTC)
    session.add(series)
    return await _event_committed(session, series.id, context=guild_context)


# ---------------------------------------------------------------------------
# Attendees
# ---------------------------------------------------------------------------


@router.put(
    "/{event_id}/attendees",
    response_model=CalendarEventRead,
    responses=refuses(
        {
            400: [ToolLayoutMessages.REQUIRED_FIELDS_MISSING],
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            422: [
                CalendarEventMessages.NOT_AN_OCCURRENCE,
                CalendarEventMessages.OCCURRENCE_REQUIRED,
                CommonMessages.PERSON_CANNOT_READ,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
        }
    ),
)
async def set_attendees(
    event_id: int,
    attendee_ids: list[PersonId],
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CalendarsWrite,
    scope: OccurrenceScope | None = Query(
        default=None,
        description="For a repeating event: one occurrence, it and every later one, or all.",
    ),
    occurrence: AwareDatetime | None = Query(
        default=None, description="That occurrence, by its start in the series."
    ),
) -> CalendarEventRead:
    """Set attendees. Requires write access on the calendar.

    Everyone newly on the list is invited by whoever set it: the person, or an
    installed plug-in by its name. ``scope`` works as it does on an update.
    """
    event = await resource_access.load_child(
        session, CalendarEvent, event_id, action=Action.contribute
    )
    event = await _scoped_list_target(session, event, "attendees", scope, occurrence)
    required = await required_fields.required_of(session, guild_context, event)
    old_ids = {a.user_id for a in event.attendees}
    await events_service.set_event_attendees(
        session, event, attendee_ids, calendar=event.calendar
    )

    await _notify_invited(
        session, event, list(set(attendee_ids) - old_ids), current_user, guild_context
    )
    await session.flush()
    await event_changes.followed(session, event, "attendees")
    await required_fields.refuse_emptied(session, required)
    return await _event_committed(session, event.id, context=guild_context)


@router.patch(
    "/{event_id}/rsvp",
    response_model=CalendarEventRead,
    responses=refuses(
        {
            403: [CalendarEventMessages.RSVP_CLOSED, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
            409: [FormMessages.REQUIRED_TO_RSVP],
            422: [
                CalendarEventMessages.NOT_AN_OCCURRENCE,
                CalendarEventMessages.OCCURRENCE_REQUIRED,
            ],
        }
    ),
)
async def update_rsvp(
    event_id: int,
    rsvp_in: CalendarEventRSVPUpdate,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> CalendarEventRead:
    """Update the current user's RSVP status. Read access on the calendar
    suffices — RSVPing is answering an invitation, not editing the event.

    On an event whose RSVP is open, answering puts the reader on its list.
    Closed, only someone already on it answers, besides those who may edit
    the event. An occurrence's own row carries its series' setting.

    An answer is for one event: a repeating event is answered one occurrence
    at a time, named by ``occurrence``. Going or maybe going to an event that
    depends on a form takes the reader's own answer to it first."""
    event = await resource_access.load_child(session, CalendarEvent, event_id)
    answer = rsvp_in.rsvp_status
    if answer in (RSVPStatus.accepted, RSVPStatus.tentative):
        await forms_service.require_answered_before_rsvp(
            session,
            [cast(int, event.id), cast(int, event.series_id or event.id)],
        )
    join = event.rsvp_open or permissions_service.allows(
        event.calendar, Action.contribute
    )
    if event.recurrence:
        await occurrences_service.answer_occurrence(
            session, event, rsvp_in.occurrence, current_user.id, answer, join=join
        )
    else:
        await occurrences_service.answer_on(
            session, event, current_user.id, answer, join=join
        )

    # To whoever made the event or follows it. Going to it doesn't make every
    # other answer news: each attendee answers for themselves.
    about = ("calendar_event", cast(int, event.id))
    subscribed = await personal_items.subscribers_of(
        session, {about: (Tool.calendar.value, event.calendar_id)}
    )
    await event_changes.notify_about_event(
        session,
        NotificationType.event_rsvp,
        sorted(
            person
            for person, subscriber in subscribed[about].items()
            if subscriber.follows
        ),
        event,
        key="event.rsvp",
        actor=current_user,
        role="responder",
        data={"rsvp_status": RSVPStatus(rsvp_in.rsvp_status).value},
        values={"status": RSVPStatus(rsvp_in.rsvp_status).value},
    )

    return await _event_committed(
        session,
        event.id,
        context=guild_context,
        occurrence=rsvp_in.occurrence if event.recurrence else None,
    )
