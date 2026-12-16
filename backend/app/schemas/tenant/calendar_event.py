from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pydantic import (
    AliasChoices,
    AwareDatetime,
    ConfigDict,
    Field,
    PrivateAttr,
    model_validator,
)

from app.core import recurrence
from app.core.identity_boundary import GuildId, PersonId
from app.core.user_display import display_name
from app.models.tenant.calendar_event import RSVPStatus
from app.schemas.base import (
    MentionStr,
    RichMentionStr,
    SanitizedBaseModel,
    TitleStr,
    reject_null,
)
from app.schemas.platform.user import PersonShape, PluginPerson, UserPublic
from app.schemas.recurrence import EventRule, OccurrenceScope
from app.schemas.tenant.archive import ContentCan
from app.schemas.tenant.created_by import CreatedByRead
from app.schemas.tenant.property import (
    PropertiesOnCreate,
    PropertiesOnUpdate,
    PropertySummary,
    annotated_properties,
)
from app.schemas.tenant.tag import TagSummary, annotated_tags
from app.schemas.tenant.tool import from_row

if TYPE_CHECKING:  # pragma: no cover
    from app.db.guild_standing import ActorContext
    from app.models.tenant.calendar_event import CalendarEvent


# ---------------------------------------------------------------------------
# Attendee schemas
# ---------------------------------------------------------------------------


class CalendarEventAttendeeRead(SanitizedBaseModel):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    user_id: PersonId
    """Who was asked."""
    user: UserPublic | None = None
    """The person, to show."""
    rsvp_status: RSVPStatus
    """Their answer."""
    created_at: datetime


class CalendarEventRSVPUpdate(SanitizedBaseModel):
    rsvp_status: RSVPStatus
    occurrence: AwareDatetime | None = None
    """On a repeating event, the occurrence the answer is for, by its start in the
    series."""


class OccurrenceRequest(SanitizedBaseModel):
    start: AwareDatetime
    """The occurrence, by its start in the series, or the extra start to add."""


# ---------------------------------------------------------------------------
# Calendar event schemas
# ---------------------------------------------------------------------------


class CalendarEventBase(SanitizedBaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    description: RichMentionStr | None = None
    location: MentionStr | None = Field(default=None, max_length=500)
    """Where it is."""
    start_at: datetime
    """When it starts."""
    end_at: datetime
    """When it ends."""
    all_day: bool = False
    """Whether it takes whole days. Its start and end are then UTC midnights."""
    rsvp_open: bool = True
    """Whether anyone who can read the event may answer it and so join it. Closed, only
    those already on its list answer, and only someone who may edit it adds people."""
    recurrence: str | None = None
    """How it repeats, as RFC 5545 lines; ``null`` for one that doesn't."""

    @model_validator(mode="after")
    def validate_dates(self) -> CalendarEventBase:
        if self.end_at < self.start_at:
            raise ValueError("end_at must be after start_at")
        return self


class CalendarEventCreate(CalendarEventBase, PropertiesOnCreate):
    title: TitleStr = Field(..., min_length=1, max_length=255)
    # HTTP writes name instants. Floating iCalendar values are resolved by the
    # import service in their declared zone before they reach persistence.
    start_at: AwareDatetime
    """When it starts."""
    end_at: AwareDatetime
    """When it ends."""
    calendar_id: int
    """The calendar to put it in."""
    recurrence: EventRule | None = None
    """How it repeats."""
    tz: str | None = Field(default=None, max_length=64)
    """The zone ``recurrence``'s days were picked in, and ``recurrence_shift`` is taken
    from it; an all-day event's days are UTC dates already. Omitted, the rule's days are
    UTC days."""
    attendee_ids: list[PersonId] | None = None
    """The people to ask."""
    tag_ids: list[int] | None = None


class CalendarEventUpdate(PropertiesOnUpdate):
    title: TitleStr | None = Field(default=None, min_length=1, max_length=255)
    description: RichMentionStr | None = None
    description_base: RichMentionStr | None = None
    """The description this ``description`` was written over. When it is no longer the
    stored one, the update is refused with ``DESCRIPTION_CHANGED``."""
    location: MentionStr | None = Field(default=None, max_length=500)
    """Where it is."""
    start_at: AwareDatetime | None = None
    """When it starts."""
    end_at: AwareDatetime | None = None
    """When it ends."""
    all_day: bool | None = None
    """Whether it takes whole days."""
    rsvp_open: bool | None = None
    """Whether anyone who can read it may answer it."""
    recurrence: EventRule | None = None
    """How it repeats."""
    tz: str | None = Field(default=None, max_length=64)
    """The zone ``recurrence``'s days were picked in, and ``recurrence_shift`` is taken
    from it; an all-day event's days are UTC dates already. Omitted, the rule's days are
    UTC days."""
    calendar_id: int | None = None
    """Move the event to another calendar. Requires write access to both."""
    tag_ids: list[int] | None = Field(default=None, max_length=100)
    """Replaces every tag on the event; omitted leaves them as they are."""
    scope: OccurrenceScope | None = None
    """For a repeating event: change one occurrence, it and every later one (a new
    series from there), or all of them. Omitted, the event addressed."""
    occurrence: AwareDatetime | None = None
    """The occurrence, by its start in the series. Its new times for "all" move every
    occurrence by as much."""

    _required = reject_null(
        "title", "start_at", "end_at", "all_day", "rsvp_open", "calendar_id"
    )


class CalendarEventAttendeePreview(PersonShape):
    """Compact per-attendee snapshot for list responses.

    Carries the id + avatar fields the SPA needs to render tinted,
    image-backed avatars on the calendar list view. The full
    ``CalendarEventAttendeeRead`` (with RSVP status + timestamps) is
    still exposed on the detail endpoint.
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    user_id: PersonId
    name: str
    avatar_url: str | None = None
    #: The person ``name`` was drawn from, for an installed plug-in's response.
    _person: PluginPerson | None = PrivateAttr(default=None)

    @classmethod
    def of(cls, user: Any) -> CalendarEventAttendeePreview:
        """The preview of ``user``, an attendee's person row."""
        preview = cls(
            user_id=user.id, name=display_name(user), avatar_url=user.avatar_url
        )
        preview._person = PluginPerson.model_validate(user, from_attributes=True)
        return preview

    def plugin_person(self) -> PluginPerson:
        return self._person or PluginPerson(id=self.user_id)


class CalendarEventFields(CalendarEventBase, CreatedByRead):
    """What every read of an event carries."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    recurrence_shift: int = 0
    """How many minutes the start is moved by to land on the rule's days."""
    original_start: datetime | None = None
    """The occurrence of a repeating event this is, by the start it has in the series;
    ``null`` for an event that does not repeat, and for the series itself."""
    series_id: int | None = None
    """The series this occurrence belongs to, where it was changed on its own."""
    calendar_id: int
    """The calendar it is in."""
    initiative_id: int | None = None
    """The initiative its calendar is in; ``null`` for a calendar of the whole
    community."""
    community_id: GuildId = Field(
        validation_alias=AliasChoices("community_id", "guild_id")
    )
    properties: list[PropertySummary] = Field(default_factory=list)
    tags: list[TagSummary] = Field(default_factory=list)
    can: ContentCan = Field(default_factory=ContentCan)
    """What the caller may do to this event, which follows its calendar."""
    created_at: datetime
    updated_at: datetime


class CalendarEventSummary(CalendarEventFields):
    attendee_previews: list[CalendarEventAttendeePreview] = Field(default_factory=list)
    """The first few people asked."""
    part_of_calendar_ids: list[int] = Field(default_factory=list)
    """The other calendars it is part of, which show it too."""


class CalendarEventRead(CalendarEventFields):
    attendees: list[CalendarEventAttendeeRead] = Field(default_factory=list)
    """The people asked, with their answers."""
    overridden_fields: list[str] = Field(default_factory=list)
    """What an occurrence changed; the rest follows its series."""
    skipped_starts: list[datetime] = Field(default_factory=list)
    """A series' skipped starts and extra starts."""
    extra_starts: list[datetime] = Field(default_factory=list)
    """The starts added to a repeating event beside its rule's."""
    next_start: datetime | None = None
    """When a repeating event next starts; ``null`` for an event that does not repeat,
    and once none is still to come."""
    next_occurrence: datetime | None = None
    """That event by its start in the series, which ``occurrence`` takes to name it."""


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _event_fields(
    event: CalendarEvent, *, context: ActorContext, user_id: int | None
) -> dict[str, Any]:
    """What every read of ``event`` works out rather than reads off it by name.
    Access is inherited from the parent calendar, eager-loaded with its level;
    an installed plug-in has no user id and is answered its own level, as
    ``client_access`` answers it on a calendar."""
    # Local import avoids a schema -> service import cycle.
    from app.db.guild_standing import InstallContext
    from app.services.permissions import Action, allows

    calendar = event.calendar
    reader = user_id is not None or isinstance(context, InstallContext)
    return {
        "initiative_id": calendar.initiative_id,
        "properties": annotated_properties(event),
        "tags": annotated_tags(event),
        "can": ContentCan(edit=reader and allows(calendar, Action.contribute)),
    }


def serialize_calendar_event_summary(
    event: CalendarEvent,
    *,
    context: ActorContext,
    user_id: int | None = None,
    guild_id: int | None = None,
) -> CalendarEventSummary:
    return from_row(
        CalendarEventSummary,
        event,
        **_event_fields(event, context=context, user_id=user_id),
        guild_id=guild_id if guild_id is not None else context.guild_id,
        attendee_previews=[
            CalendarEventAttendeePreview.of(attendee.user)
            for attendee in event.attendees
            if attendee.user
        ],
    )


def serialize_calendar_event(
    event: CalendarEvent,
    *,
    context: ActorContext,
    user_id: int | None = None,
    answers: Mapping[int, RSVPStatus],
    upcoming: tuple[datetime, datetime] | None = None,
) -> CalendarEventRead:
    """``answers`` are what was answered to the event, or to the one
    occurrence shown; someone with none is still to answer. ``upcoming`` is a
    repeating event's next event, as ``(start, occurrence)``."""
    skipped, extra = (
        recurrence.exception_starts(
            event.recurrence, event.start_at, event.recurrence_shift
        )
        if event.recurrence
        else ([], [])
    )
    return from_row(
        CalendarEventRead,
        event,
        **_event_fields(event, context=context, user_id=user_id),
        guild_id=context.guild_id,
        attendees=[
            from_row(
                CalendarEventAttendeeRead,
                attendee,
                rsvp_status=answers.get(attendee.user_id, RSVPStatus.pending),
            )
            for attendee in event.attendees
        ],
        overridden_fields=list(event.overridden_fields or []),
        skipped_starts=skipped,
        extra_starts=extra,
        next_start=upcoming[0] if upcoming else None,
        next_occurrence=upcoming[1] if upcoming else None,
    )
