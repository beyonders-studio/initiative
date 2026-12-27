"""Integration tests for calendar-event endpoints.

Events live inside a calendar (the shareable container) and carry no grants of
their own — read/write access is inherited from the parent calendar, the way
tasks inherit project access. These tests cover event creation (which requires
write on the target calendar), the attendee/RSVP notification flows, tag
serialization on the event summary, and the calendar-entries reads' DAC filter
(which keys off calendar sharing, not per-event grants).
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import col, delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import (
    CalendarEventMessages,
    CommonMessages,
    TagMessages,
)
from app.core.tools import Tool
from app.db.schema_provisioning import guild_schema_name
from app.models.platform.guild import CommunityRole
from app.models.platform.notification import Notification, NotificationType
from app.models.tenant.calendar_event import (
    CalendarEvent,
    CalendarEventAnswer,
    CalendarEventAttendee,
    RSVPStatus,
)
from app.models.tenant.property import PropertyType, PropertyValue
from app.models.tenant.resource_grant import ResourceAccessLevel, ResourceGrant
from app.models.tenant.tag import TagValue
from app.testing import (
    assign_tag,
    create_calendar,
    create_calendar_event,
    create_guild_calendar,
    create_initiative,
    create_property_definition,
    create_property_value,
    create_resource_grant,
    create_tag,
    drain_notices,
    get_auth_headers,
    refusal_body,
    route_session_to_guild,
    switch_tools,
)


def _around_now(**params: Any) -> dict[str, Any]:
    """A calendar-entries read of the events around now, where the factory
    puts them, without task markers."""
    now = datetime.now(UTC)
    return {
        "start_after": (now - timedelta(days=1)).isoformat(),
        "start_before": (now + timedelta(days=1)).isoformat(),
        "include_tasks": "false",
        **params,
    }


async def _drop_all_members_grant(session: AsyncSession, guild, calendar) -> None:
    """Strip the all-initiative-members read grant, leaving only the creator's
    owner grant — a calendar shared with nobody else."""
    schema = guild_schema_name(guild.id)
    await session.exec(text(f'SET search_path TO "{schema}", public'))
    await session.exec(
        delete(ResourceGrant).where(
            ResourceGrant.resource_type == "calendar",
            ResourceGrant.resource_id == calendar.id,
            ResourceGrant.all_initiative_members == True,
        )
    )
    await session.exec(text("SET search_path TO public"))
    await session.commit()


async def _notifications_for(
    session: AsyncSession, user_id: int, ntype: NotificationType
) -> list[Notification]:
    await drain_notices()
    result = await session.exec(
        select(Notification).where(
            Notification.user_id == user_id,
            Notification.type == ntype,
        )
    )
    return list(result.all())


async def _enable_calendars(session: AsyncSession, initiative, creator):
    """Turn the calendars tool on and return a calendar owned by ``creator``.

    ``create_calendar`` seeds the creator-owner grant + an all-initiative-members
    read grant, mirroring the create endpoint's default sharing."""
    await switch_tools(session, initiative, {Tool.calendar: True})
    return await create_calendar(session, initiative, creator)


async def _setup_organizer_and_attendee(session, acting_user):
    """Calendars-enabled initiative with an admin organizer and a member
    attendee, plus a calendar owned by the organizer.

    Returns ``(organizer, attendee, guild, initiative, calendar)`` where
    organizer and attendee are ``Actor`` instances (``.user``/``.headers``)."""
    organizer = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    attendee = await acting_user(
        guild_role=CommunityRole.member,
        guild=organizer.guild,
        initiative=organizer.initiative,
        initiative_role="member",
    )
    calendar = await _enable_calendars(session, organizer.initiative, organizer.user)
    return organizer, attendee, organizer.guild, organizer.initiative, calendar


async def _setup_event(session, acting_user):
    """admin user, guild, calendars-enabled initiative, calendar, event.

    Returns ``(actor, guild, initiative, calendar, event)``."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    calendar = await _enable_calendars(session, a.initiative, a.user)
    event = await create_calendar_event(session, calendar, a.user, title="E")
    return a, a.guild, a.initiative, calendar, event


NAIVE = "2099-10-20T12:00:00"
AWARE = "2099-10-20T13:00:00Z"

#: Every route that takes a time, given one without an offset.
NAIVE_TIMES = [
    *(
        ("POST", "", {"title": "Timed", "start_at": s, "end_at": e}, None)
        for s, e in ((NAIVE, NAIVE), (AWARE, NAIVE), (NAIVE, AWARE))
    ),
    ("PATCH", "/{event}", {"start_at": NAIVE}, None),
    *(
        ("POST", f"/{{event}}/occurrences{path}", {"start": NAIVE}, None)
        for path in ("", "/detach", "/restore", "/add")
    ),
    ("PATCH", "/{event}/rsvp", {"rsvp_status": "accepted", "occurrence": NAIVE}, None),
    *(
        (method, f"/{{event}}{path}", payload, {"occurrence": NAIVE})
        for method, path, payload in (
            ("GET", "", None),
            ("POST", "/duplicate", None),
            ("DELETE", "", None),
            ("PUT", "/attendees", []),
        )
    ),
]


async def test_a_time_is_taken_only_with_its_offset(client, session, acting_user):
    """A time without an offset is refused wherever one is taken; an explicit
    offset is kept as the instant it names."""
    actor, _, _, calendar, event = await _setup_event(session, acting_user)
    for method, path, payload, params in NAIVE_TIMES:
        if method == "POST" and not path:
            payload = {**payload, "calendar_id": calendar.id}
        response = await client.request(
            method,
            actor.g(f"/calendar-events{path.format(event=event.id)}"),
            headers=actor.headers,
            params=params,
            json=payload,
        )
        assert response.status_code == 422, (method, path, payload, response.text)

    for offset in ("Z", "+02:00"):
        response = await client.post(
            actor.g("/calendar-events"),
            headers=actor.headers,
            json={
                "title": "Timed",
                "calendar_id": calendar.id,
                "start_at": f"2099-10-20T12:00:00{offset}",
                "end_at": f"2099-10-20T13:00:00{offset}",
            },
        )
        assert response.status_code == 201, (offset, response.text)
        assert datetime.fromisoformat(
            response.json()["start_at"]
        ) == datetime.fromisoformat(f"2099-10-20T12:00:00{offset}"), offset


async def test_an_event_is_written_by_its_calendar_s_writers_and_checked(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A member with only read on the calendar can't create events in it. An
    end before the start is refused on create and on an update that moves only
    one end, and a required field is omitted to keep it, never nulled. Tags set
    by the event's own PATCH show on the summary (``tags: []`` when none), and
    a description written over one since changed is refused."""
    (
        organizer,
        attendee,
        guild,
        initiative,
        calendar,
    ) = await _setup_organizer_and_attendee(session, acting_user)

    # The default all-members grant is read-only, so the member attendee has
    # read but not write.
    sneaky = await client.post(
        attendee.g("/calendar-events"),
        headers=attendee.headers,
        json={
            "calendar_id": calendar.id,
            "title": "Sneaky",
            "start_at": "2026-07-01T15:00:00Z",
            "end_at": "2026-07-01T16:00:00Z",
            "all_day": False,
        },
    )
    assert sneaky.status_code == 403
    assert sneaky.json() == refusal_body(Tool.calendar.write_required())

    backwards = await client.post(
        organizer.g("/calendar-events"),
        headers=organizer.headers,
        json={
            "calendar_id": calendar.id,
            "title": "Backwards",
            "start_at": "2026-07-03T16:00:00Z",
            "end_at": "2026-07-01T14:00:00Z",
            "all_day": False,
        },
    )
    assert backwards.status_code == 422

    event = await create_calendar_event(session, calendar, organizer.user, title="E")
    url = organizer.g(f"/calendar-events/{event.id}")
    response = await client.patch(
        url, headers=organizer.headers, json={"end_at": "2000-01-01T00:00:00Z"}
    )
    assert response.status_code == 400
    assert response.json()["code"] == CalendarEventMessages.ENDS_BEFORE_START

    for field in ("title", "start_at", "end_at", "all_day", "rsvp_open"):
        response = await client.patch(
            url, headers=organizer.headers, json={field: None}
        )
        assert response.status_code == 422, field
        assert "FIELD_CANNOT_BE_NULL" in response.text, field

    # Events are content-level extras (like tasks), not tools, so their tags
    # are set by the event's own PATCH rather than the generic /tools route.
    untagged = await create_calendar_event(session, calendar, organizer.user, title="U")
    tag = await create_tag(session, guild, name="Priority", color="#ff0000")
    assign = await client.patch(
        url, headers=organizer.headers, json={"tags": [{"tag_id": tag.id}]}
    )
    assert assign.status_code == 200
    response = await client.get(
        organizer.g("/calendar-entries"),
        headers=organizer.headers,
        params=_around_now(initiative_id=initiative.id),
    )
    assert response.status_code == 200, response.text
    items = {item["id"]: item for item in response.json()["events"]}
    tags = items[event.id]["tags"]
    assert [t["id"] for t in tags] == [tag.id]
    assert tags[0]["name"] == "Priority"
    assert items[untagged.id]["tags"] == []

    theirs = await client.patch(
        url, headers=organizer.headers, json={"description": "Theirs"}
    )
    assert theirs.status_code == 200
    stale = await client.patch(
        url,
        headers=organizer.headers,
        json={"description": "Mine", "description_base": None},
    )
    current = await client.patch(
        url,
        headers=organizer.headers,
        json={"description": "Mine", "description_base": "Theirs"},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == CommonMessages.DESCRIPTION_CHANGED
    assert current.status_code == 200
    assert current.json()["description"] == "Mine"


async def test_attendees_hear_of_their_events_and_the_organizer_of_answers(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Creating an event tells its attendees, not its creator. An answer tells
    the organizer; open, a reader who was never invited answers and so joins,
    and closed only those on the list answer. Deleting an event tells its
    attendees except one who declined, and ending a series at an occurrence of
    its own the attendee declined cancels only that one, so they are not
    told."""
    (
        organizer,
        attendee,
        guild,
        initiative,
        calendar,
    ) = await _setup_organizer_and_attendee(session, acting_user)

    response = await client.post(
        organizer.g("/calendar-events"),
        headers=organizer.headers,
        json={
            "calendar_id": calendar.id,
            "title": "Kickoff",
            "start_at": "2026-07-01T14:00:00Z",
            "end_at": "2026-07-03T16:00:00Z",
            "all_day": False,
            "attendee_ids": [attendee.user.id],
        },
    )
    assert response.status_code == 201
    # A timed (non-all-day) event may span more than 24 hours / cross days.
    assert response.json()["start_at"].startswith("2026-07-01")
    assert response.json()["end_at"].startswith("2026-07-03")

    invites = await _notifications_for(
        session, attendee.user.id, NotificationType.event_invitation
    )
    assert len(invites) == 1
    # The line carries the reference, not the title: the bell reads the
    # title back from the calendar when it renders.
    assert "event_title" not in invites[0].data
    assert invites[0].data["event_id"] == response.json()["id"]
    # The creator should not be notified about their own event.
    assert (
        await _notifications_for(
            session, organizer.user.id, NotificationType.event_invitation
        )
        == []
    )

    event = await create_calendar_event(session, calendar, organizer.user, title="Demo")
    await client.put(
        organizer.g(f"/calendar-events/{event.id}/attendees"),
        headers=organizer.headers,
        json=[attendee.user.id],
    )
    response = await client.patch(
        organizer.g(f"/calendar-events/{event.id}/rsvp"),
        headers=attendee.headers,
        json={"rsvp_status": "accepted"},
    )
    assert response.status_code == 200
    rsvps = await _notifications_for(
        session, organizer.user.id, NotificationType.event_rsvp
    )
    assert len(rsvps) == 1
    assert rsvps[0].data["rsvp_status"] == "accepted"

    async def reader():
        return await acting_user(
            guild_role=CommunityRole.member,
            guild=guild,
            initiative=initiative,
            initiative_role="member",
        )

    def answers(response) -> dict:
        return {a["user_id"]: a["rsvp_status"] for a in response.json()["attendees"]}

    # Open, a reader who was never invited answers and so joins.
    joiner = await reader()
    joined = await client.patch(
        organizer.g(f"/calendar-events/{event.id}/rsvp"),
        headers=joiner.headers,
        json={"rsvp_status": "tentative"},
    )
    assert joined.status_code == 200, joined.text
    assert answers(joined)[joiner.user.id] == "tentative"

    # Closed, those on the list still answer and anyone else is refused; an
    # editor still adds people.
    closed = await client.patch(
        organizer.g(f"/calendar-events/{event.id}"),
        headers=organizer.headers,
        json={"rsvp_open": False},
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["rsvp_open"] is False
    newcomer = await reader()
    refused = await client.patch(
        organizer.g(f"/calendar-events/{event.id}/rsvp"),
        headers=newcomer.headers,
        json={"rsvp_status": "accepted"},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == CalendarEventMessages.RSVP_CLOSED
    answered = await client.patch(
        organizer.g(f"/calendar-events/{event.id}/rsvp"),
        headers=joiner.headers,
        json={"rsvp_status": "declined"},
    )
    assert answered.status_code == 200, answered.text
    assert answers(answered)[joiner.user.id] == "declined"
    added = await client.put(
        organizer.g(f"/calendar-events/{event.id}/attendees"),
        headers=organizer.headers,
        json=[attendee.user.id, joiner.user.id, newcomer.user.id],
    )
    assert added.status_code == 200, added.text
    assert answers(added)[newcomer.user.id] == "pending"

    # The first deletion tells the attendee; the second, which they
    # declined, adds nothing.
    for declines in (False, True):
        retro = await create_calendar_event(
            session, calendar, organizer.user, title="Retro"
        )
        await client.put(
            organizer.g(f"/calendar-events/{retro.id}/attendees"),
            headers=organizer.headers,
            json=[attendee.user.id],
        )
        if declines:
            declined = await client.patch(
                organizer.g(f"/calendar-events/{retro.id}/rsvp"),
                headers=attendee.headers,
                json={"rsvp_status": "declined"},
            )
            assert declined.status_code == 200
        response = await client.delete(
            organizer.g(f"/calendar-events/{retro.id}"), headers=organizer.headers
        )
        assert response.status_code == 204
        cancels = await _notifications_for(
            session, attendee.user.id, NotificationType.event_cancelled
        )
        assert len(cancels) == 1, declines

    # Twice, a week apart; the second has its own row and the attendee
    # declined it.
    created = await client.post(
        organizer.g("/calendar-events"),
        headers=organizer.headers,
        json={
            "calendar_id": calendar.id,
            "title": "Standup",
            "start_at": "2026-10-05T09:00:00Z",
            "end_at": "2026-10-05T09:30:00Z",
            "recurrence": "FREQ=WEEKLY;COUNT=2",
            "attendee_ids": [attendee.user.id],
        },
    )
    series = created.json()["id"]
    second = "2026-10-12T09:00:00Z"
    opened = await client.post(
        organizer.g(f"/calendar-events/{series}/occurrences"),
        headers=organizer.headers,
        json={"start": second},
    )
    await client.patch(
        attendee.g(f"/calendar-events/{series}/rsvp"),
        headers=attendee.headers,
        json={"rsvp_status": "declined", "occurrence": second},
    )
    ended = await client.delete(
        organizer.g(f"/calendar-events/{opened.json()['id']}"),
        headers=organizer.headers,
        params={"scope": "following"},
    )
    assert ended.status_code == 204
    cancels = await _notifications_for(
        session, attendee.user.id, NotificationType.event_cancelled
    )
    assert len(cancels) == 1


async def test_one_occurrence_changes_alone(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Mondays at 09:00 UTC from 5 October. One occurrence is moved and
    renamed, and still follows the series where it didn't change; one is
    skipped and brought back; an attendee who can't edit the calendar declines
    one; and the series is renamed from a later one on, then deleted."""
    (
        organizer,
        attendee,
        guild,
        _initiative,
        calendar,
    ) = await _setup_organizer_and_attendee(session, acting_user)
    standup = {
        "calendar_id": calendar.id,
        "title": "Standup",
        "start_at": "2026-10-05T09:00:00Z",
        "end_at": "2026-10-05T09:30:00Z",
        "recurrence": "FREQ=WEEKLY;BYDAY=MO",
        "attendee_ids": [attendee.user.id],
    }
    # Every seventh day from a Monday is never a Tuesday.
    never = await client.post(
        organizer.g("/calendar-events"),
        headers=organizer.headers,
        json={**standup, "recurrence": "FREQ=DAILY;INTERVAL=7;BYDAY=TU"},
    )
    assert never.status_code == 422
    assert never.json()["code"] == "RECURRENCE_INVALID"
    created = await client.post(
        organizer.g("/calendar-events"), headers=organizer.headers, json=standup
    )
    assert created.status_code == 201, created.text
    series = created.json()["id"]
    second, third, fourth = (
        "2026-10-12T09:00:00Z",
        "2026-10-19T09:00:00Z",
        "2026-10-26T09:00:00Z",
    )

    def at(path: str) -> str:
        return organizer.g(f"/calendar-events/{series}{path}")

    async def month() -> list[tuple[str, str, str | None]]:
        entries = await client.get(
            organizer.g("/calendar-entries"),
            headers=organizer.headers,
            params={
                "start_after": "2026-10-01T00:00:00Z",
                "start_before": "2026-11-01T00:00:00Z",
                "include_tasks": "false",
            },
        )
        assert entries.status_code == 200, entries.text
        return [
            (e["title"], e["start_at"], e["location"]) for e in entries.json()["events"]
        ]

    moved = await client.patch(
        at(""),
        headers=organizer.headers,
        json={
            "scope": "this",
            "occurrence": second,
            "title": "Standup (moved)",
            "start_at": "2026-10-12T10:00:00Z",
            "end_at": "2026-10-12T10:30:00Z",
        },
    )
    assert moved.status_code == 200, moved.text
    assert (
        moved.json()["series_id"],
        moved.json()["original_start"],
        moved.json()["overridden_fields"],
    ) == (series, second, ["all_day", "end_at", "start_at", "title"])
    override = moved.json()["id"]
    # A change to the series reaches the occurrence where it didn't change,
    # and saving it again with that value doesn't make the value its own.
    await client.patch(at(""), headers=organizer.headers, json={"location": "Room 2"})
    resaved = await client.patch(
        organizer.g(f"/calendar-events/{override}"),
        headers=organizer.headers,
        json={"title": "Standup (moved)", "location": "Room 2"},
    )
    assert resaved.json()["overridden_fields"] == [
        "all_day",
        "end_at",
        "start_at",
        "title",
    ]
    assert await month() == [
        ("Standup", "2026-10-05T09:00:00Z", "Room 2"),
        ("Standup (moved)", "2026-10-12T10:00:00Z", "Room 2"),
        ("Standup", third, "Room 2"),
        ("Standup", fourth, "Room 2"),
    ]

    # Tags put on the series reach the occurrence; put on the occurrence,
    # they are its own.
    async def tagged(event: int, tag_id: int) -> tuple[list[int], list[str]]:
        put = await client.put(
            organizer.g(f"/tags/values/calendar_event/{event}"),
            headers=organizer.headers,
            json={"tags": [{"tag_id": tag_id}]},
        )
        assert put.status_code == 200, put.text
        read = await client.get(
            organizer.g(f"/calendar-events/{override}"), headers=organizer.headers
        )
        return [on["id"] for on in read.json()["tags"]], read.json()[
            "overridden_fields"
        ]

    weekly = await create_tag(session, guild, name="Weekly")
    moved_tag = await create_tag(session, guild, name="Moved")
    times = ["all_day", "end_at", "start_at"]
    assert await tagged(series, weekly.id) == ([weekly.id], [*times, "title"])
    assert await tagged(override, moved_tag.id) == (
        [moved_tag.id],
        [*times, "tags", "title"],
    )
    assert await tagged(series, weekly.id) == (
        [moved_tag.id],
        [*times, "tags", "title"],
    )

    # Deleting the moved one skips it, and tells its attendees; bringing it
    # back brings back what it changed.
    skipped = await client.delete(
        organizer.g(f"/calendar-events/{override}"), headers=organizer.headers
    )
    assert skipped.status_code == 204
    read = await client.get(at(""), headers=organizer.headers)
    assert read.json()["skipped_starts"] == [second]
    cancels = await _notifications_for(
        session, attendee.user.id, NotificationType.event_cancelled
    )
    assert [notice.data["start_at"] for notice in cancels] == [
        "2026-10-12T09:00:00+00:00"
    ]
    restored = await client.post(
        at("/occurrences/restore"), headers=organizer.headers, json={"start": second}
    )
    assert restored.json()["skipped_starts"] == []
    assert "Standup (moved)" in [title for title, _start, _location in await month()]

    # Answering takes read access, so one occurrence's answer needs no row.
    declined = await client.patch(
        attendee.g(f"/calendar-events/{series}/rsvp"),
        headers=attendee.headers,
        json={"rsvp_status": "declined", "occurrence": fourth},
    )
    assert declined.status_code == 200, declined.text
    # An answer is for one event, so a repeating one names its occurrence.
    unnamed = await client.patch(
        attendee.g(f"/calendar-events/{series}/rsvp"),
        headers=attendee.headers,
        json={"rsvp_status": "accepted"},
    )
    assert unnamed.json()["code"] == "CALENDAR_EVENT_OCCURRENCE_REQUIRED"

    async def answer(event_id: int, occurrence: str | None = None) -> str:
        read = await client.get(
            organizer.g(f"/calendar-events/{event_id}"),
            headers=organizer.headers,
            params={"occurrence": occurrence} if occurrence else {},
        )
        return read.json()["attendees"][0]["rsvp_status"]

    assert (await answer(series, fourth), await answer(series)) == (
        "declined",
        "pending",
    )
    # One with a row of its own is answered, and read back, on that row.
    await client.patch(
        attendee.g(f"/calendar-events/{series}/rsvp"),
        headers=attendee.headers,
        json={"rsvp_status": "tentative", "occurrence": second},
    )
    assert (await answer(series, second), await answer(override)) == (
        "tentative",
        "tentative",
    )

    retro = await client.patch(
        at(""),
        headers=organizer.headers,
        json={"scope": "following", "occurrence": fourth, "title": "Retro"},
    )
    assert retro.status_code == 200, retro.text
    rest = retro.json()["id"]
    assert rest != series
    assert (await client.get(at(""), headers=organizer.headers)).json()[
        "recurrence"
    ] == "RRULE:FREQ=WEEKLY;UNTIL=20261026T085959Z;BYDAY=MO"
    assert [title for title, _start, _location in await month()] == [
        "Standup",
        "Standup (moved)",
        "Standup",
        "Retro",
    ]
    # The answer went with its occurrence.
    assert await answer(rest, fourth) == "declined"

    deleted = await client.delete(
        at(""), headers=organizer.headers, params={"scope": "all"}
    )
    assert deleted.status_code == 204
    assert [title for title, _start, _location in await month()] == ["Retro"]


async def test_a_repeat_is_stored_as_picked_and_a_copy_takes_its_series_changes(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A repeat is stored as picked, with the shift from the zone it was picked
    in and the latest start it can have; an all-day event's days are UTC dates,
    so its shift is none. The repeat moves with a start that moves, and an
    all-day event is found by its date.

    A copied series' changed occurrences follow its new title unless they
    changed their own; a changed occurrence, or one date of the series, copied
    alone is an event of its own. Invitees come along, invited afresh."""
    (
        organizer,
        attendee,
        guild,
        _initiative,
        calendar,
    ) = await _setup_organizer_and_attendee(session, acting_user)
    created = {}
    for title, extra, rule in (
        # Mondays at 00:30 in Berlin, which are Sundays in UTC.
        (
            "Standup",
            {"start_at": "2026-10-04T22:30:00Z"},
            "FREQ=WEEKLY;BYDAY=MO;COUNT=3",
        ),
        (
            "Market day",
            {"start_at": "2026-10-05T00:00:00Z", "all_day": True},
            "FREQ=WEEKLY;BYDAY=MO;COUNT=3",
        ),
    ):
        response = await client.post(
            organizer.g("/calendar-events"),
            headers=organizer.headers,
            json={
                "calendar_id": calendar.id,
                "title": title,
                "end_at": "2026-10-05T23:59:59Z",
                "recurrence": rule,
                "tz": "Europe/Berlin",
                **extra,
            },
        )
        assert response.status_code == 201
        created[title] = response.json()
    stored_rule = "RRULE:FREQ=WEEKLY;COUNT=3;BYDAY=MO"
    assert {
        title: (event["recurrence"], event["recurrence_shift"])
        for title, event in created.items()
    } == {"Standup": (stored_rule, 1440), "Market day": (stored_rule, 0)}

    await route_session_to_guild(session, guild.id)
    standup = await session.get(CalendarEvent, created["Standup"]["id"])
    assert standup is not None
    assert standup.recurrence_until == datetime(2026, 10, 18, 22, 30, tzinfo=UTC)

    # Moved to noon, still Mondays in Berlin, and now Mondays in UTC too.
    noon = await client.patch(
        organizer.g(f"/calendar-events/{created['Standup']['id']}"),
        headers=organizer.headers,
        json={
            "start_at": "2026-10-05T10:00:00Z",
            "end_at": "2026-10-05T11:00:00Z",
            "tz": "Europe/Berlin",
        },
    )
    assert (noon.json()["recurrence"], noon.json()["recurrence_shift"]) == (
        stored_rule,
        0,
    )

    # Monday asked for from Los Angeles begins after the all-day event's UTC
    # midnight, and from Auckland it ends before noon UTC; either way the event
    # is Monday's.
    listing = await client.get(
        organizer.g("/calendar-entries"),
        headers=organizer.headers,
        params={
            "start_after": "2026-10-05T07:00:00Z",
            "start_before": "2026-10-06T06:59:59Z",
            "include_tasks": False,
        },
    )
    assert "Market day" in {event["title"] for event in listing.json()["events"]}
    entries = await client.get(
        organizer.g("/calendar-entries"),
        headers=organizer.headers,
        params={
            "start_after": "2026-10-04T11:00:00Z",
            "start_before": "2026-10-05T10:59:59Z",
            "tz": "Pacific/Auckland",
            "include_events": True,
            "include_tasks": False,
        },
    )
    assert "Market day" in {event["title"] for event in entries.json()["events"]}

    start = datetime(2026, 10, 5, 10, tzinfo=UTC)
    weekly = await create_calendar_event(
        session,
        calendar,
        organizer.user,
        title="Standup",
        recurrence="RRULE:FREQ=WEEKLY",
        start_at=start,
        end_at=start + timedelta(hours=1),
    )
    week = timedelta(days=7)
    moved, _renamed = [
        await create_calendar_event(
            session,
            calendar,
            organizer.user,
            title=title,
            series_id=weekly.id,
            original_start=weekly.start_at + n * week,
            start_at=weekly.start_at + n * week + timedelta(hours=2),
            end_at=weekly.start_at + n * week + timedelta(hours=3),
            overridden_fields=fields,
        )
        for n, title, fields in (
            (1, "Standup", ["all_day", "end_at", "start_at"]),
            (2, "Retro", ["title"]),
        )
    ]
    session.add(
        CalendarEventAttendee(calendar_event_id=weekly.id, user_id=attendee.user.id)
    )
    session.add(
        CalendarEventAnswer(
            calendar_event_id=weekly.id,
            user_id=attendee.user.id,
            rsvp_status=RSVPStatus.accepted,
        )
    )
    await session.commit()

    series = await client.post(
        organizer.g(f"/calendar-events/{weekly.id}/duplicate"),
        headers=organizer.headers,
    )
    alone = await client.post(
        organizer.g(f"/calendar-events/{moved.id}/duplicate"),
        headers=organizer.headers,
    )
    week_four = weekly.start_at + 3 * week
    one_date = await client.post(
        organizer.g(f"/calendar-events/{weekly.id}/duplicate"),
        headers=organizer.headers,
        params={"occurrence": week_four.isoformat()},
    )

    assert series.status_code == 201, series.text
    assert alone.status_code == 201, alone.text
    series, alone = series.json(), alone.json()
    await route_session_to_guild(session, organizer.guild.id)
    assert (series["title"], series["recurrence"]) == (
        "Standup (Copy)",
        "RRULE:FREQ=WEEKLY",
    )
    assert [(a["user_id"], a["rsvp_status"]) for a in series["attendees"]] == [
        (attendee.user.id, "pending")
    ]
    changed = (
        await session.exec(
            select(CalendarEvent.title).where(CalendarEvent.series_id == series["id"])
        )
    ).all()
    assert sorted(changed) == ["Retro", "Standup (Copy)"]
    assert (alone["title"], alone["series_id"], alone["original_start"]) == (
        "Standup (Copy)",
        None,
        None,
    )
    assert datetime.fromisoformat(alone["start_at"]) == moved.start_at
    assert one_date.status_code == 201, one_date.text
    one_date = one_date.json()
    assert (one_date["recurrence"], one_date["series_id"]) == (None, None)
    assert datetime.fromisoformat(one_date["start_at"]) == week_four
    invites = await _notifications_for(
        session, attendee.user.id, NotificationType.event_invitation
    )
    assert {invite.data["event_id"] for invite in invites} == {
        series["id"],
        one_date["id"],
    }


async def test_a_move_needs_write_on_both_calendars_and_leaves_values_behind(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Moving an event to another calendar (PATCH calendar_id) needs write on
    the destination too — a member with read-only there is refused.

    An initiative's tags stay behind, so their values go with a move into
    another initiative, the series' overrides' too. A move inside the
    initiative keeps them. A calendar's properties go onto the destination's
    of the same name and type, the overrides' too, and the rest are dropped.
    Values sent with the move reach every override, one
    that had its own included, since its own are gone."""
    a, guild, initiative, source, event = await _setup_event(session, acting_user)

    # A second calendar the actor (guild admin) owns → the move succeeds.
    dest = await create_calendar(session, initiative, a.user, name="Dest")
    to_dest = await client.patch(
        a.g(f"/calendar-events/{event.id}"),
        headers=a.headers,
        json={"calendar_id": dest.id},
    )
    assert to_dest.status_code == 200
    assert to_dest.json()["calendar_id"] == dest.id

    # A member with only read on the destination cannot move an event into it.
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=guild,
        initiative=initiative,
        initiative_role="member",
    )
    # Give the member write on the source so the block is clearly the
    # destination gate, not the source.
    grant = await client.put(
        a.g(f"/calendars/{source.id}/grants"),
        headers=a.headers,
        json=[
            {"all_initiative_members": True, "level": "read"},
            {"user_id": member.user.id, "level": "write"},
        ],
    )
    assert grant.status_code == 200
    member_event = await create_calendar_event(session, source, a.user, title="Mine")
    denied = await client.patch(
        member.g(f"/calendar-events/{member_event.id}"),
        headers=member.headers,
        json={"calendar_id": dest.id},
    )
    assert denied.status_code == 403

    start = datetime(2026, 10, 5, 18, tzinfo=UTC)
    series = await create_calendar_event(
        session,
        source,
        a.user,
        start_at=start,
        end_at=start + timedelta(hours=1),
        recurrence="RRULE:FREQ=WEEKLY",
    )
    override = await create_calendar_event(
        session,
        source,
        a.user,
        start_at=start + timedelta(days=7, hours=1),
        end_at=start + timedelta(days=7, hours=2),
        series_id=series.id,
        original_start=start + timedelta(days=7),
        overridden_fields=["tags"],
    )
    table = await create_tag(
        session, guild, initiative=initiative, name="Table", type=PropertyType.text
    )
    for occurrence in (series, override):
        await assign_tag(session, occurrence, table, commit=True, value_text="3")
    nearby = await create_calendar(session, initiative, a.user, name="Nearby")
    other = await create_initiative(session, guild, a.user)
    elsewhere = await _enable_calendars(session, other, a.user)
    seat = await create_tag(
        session, guild, initiative=other, name="Seat", type=PropertyType.text
    )

    async def holding_values(tag_id: int | None) -> list[int]:
        await route_session_to_guild(session, guild.id)
        rows = await session.exec(
            select(TagValue.entity_id).where(
                TagValue.entity_type == "calendar_event",
                col(TagValue.entity_id).in_([series.id, override.id]),
                TagValue.tag_id == tag_id,
            )
        )
        return sorted(rows.all())

    room, notes = [
        await create_property_definition(
            session, initiative, name=name, tool=(Tool.calendar.value, source.id)
        )
        for name in ("Room", "Notes")
    ]
    there = await create_property_definition(
        session, initiative, name="room", tool=(Tool.calendar.value, nearby.id)
    )
    for occurrence in (series, override):
        await create_property_value(session, occurrence, room, value_text="Hall")
        await create_property_value(session, occurrence, notes, value_text="Chairs")

    kept = await client.patch(
        a.g(f"/calendar-events/{series.id}"),
        headers=a.headers,
        json={"calendar_id": nearby.id},
    )
    assert kept.status_code == 200
    assert await holding_values(table.id) == sorted([series.id, override.id])
    await route_session_to_guild(session, guild.id)
    values = await session.exec(
        select(
            PropertyValue.entity_id, PropertyValue.property_id, PropertyValue.value_text
        )
        .where(
            PropertyValue.entity_type == "calendar_event",
            col(PropertyValue.entity_id).in_([series.id, override.id]),
        )
        .order_by(col(PropertyValue.entity_id))
    )
    assert values.all() == [
        (series.id, there.id, "Hall"),
        (override.id, there.id, "Hall"),
    ]
    # Values sent with a move are the series' there, and its override's,
    # which follows them; none carried comes back beside them.
    for sent in ([{"property_id": room.id, "value": "Annex"}], []):
        back = await client.patch(
            a.g(f"/calendar-events/{series.id}"),
            headers=a.headers,
            json={"calendar_id": source.id if sent else nearby.id, "properties": sent},
        )
        assert back.status_code == 200, back.text
        await route_session_to_guild(session, guild.id)
        assert (
            await session.exec(
                select(PropertyValue.entity_id, PropertyValue.value_text)
                .where(
                    PropertyValue.entity_type == "calendar_event",
                    col(PropertyValue.entity_id).in_([series.id, override.id]),
                )
                .order_by(col(PropertyValue.entity_id))
            )
        ).all() == ([(series.id, "Annex"), (override.id, "Annex")] if sent else [])

    # An initiative that keeps its content in keeps its events.
    initiative.keep_content_in = True
    session.add(initiative)
    await session.commit()
    kept_in = await client.patch(
        a.g(f"/calendar-events/{series.id}"),
        headers=a.headers,
        json={"calendar_id": elsewhere.id},
    )
    assert kept_in.json()["code"] == "INITIATIVE_CONTENT_KEPT_IN", kept_in.text
    initiative.keep_content_in = False
    session.add(initiative)
    await session.commit()

    moved = await client.patch(
        a.g(f"/calendar-events/{series.id}"),
        headers=a.headers,
        json={
            "calendar_id": elsewhere.id,
            "tags": [{"tag_id": seat.id, "value": "7"}],
        },
    )
    assert moved.status_code == 200, moved.text
    assert [t["id"] for t in moved.json()["tags"]] == [seat.id]
    assert await holding_values(table.id) == []
    assert await holding_values(seat.id) == sorted([series.id, override.id])


async def test_answers_stay_with_their_occurrences_and_are_their_members_to_give(
    client: AsyncClient, session: AsyncSession, acting_user, reading_as
):
    """An hourly series moved an hour later takes every answer to its new
    start, a neighbour's included; and an occurrence changed on its own lists
    whoever answered it without being invited, with what they said.

    In the database, someone who can edit the event and the community's admin
    can invite, and clear an answer, but neither gives one in another person's
    name nor changes what they said; the member changes their own."""
    (
        organizer,
        attendee,
        guild,
        initiative,
        calendar,
    ) = await _setup_organizer_and_attendee(session, acting_user)
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=guild,
        initiative=initiative,
        initiative_role="member",
    )
    created = await client.post(
        organizer.g("/calendar-events"),
        headers=organizer.headers,
        json={
            "calendar_id": calendar.id,
            "title": "Office hours",
            "start_at": "2026-10-05T10:00:00Z",
            "end_at": "2026-10-05T10:30:00Z",
            "recurrence": "FREQ=HOURLY;COUNT=4",
            "rsvp_open": True,
            "attendee_ids": [attendee.user.id],
        },
    )
    assert created.status_code == 201, created.text
    series = created.json()["id"]

    def hour(h: int) -> str:
        return f"2026-10-05T{h:02d}:00:00Z"

    for who, at, status in (
        (attendee, 10, "accepted"),
        (attendee, 11, "declined"),
        (reader, 12, "tentative"),
    ):
        answered = await client.patch(
            who.g(f"/calendar-events/{series}/rsvp"),
            headers=who.headers,
            json={"rsvp_status": status, "occurrence": hour(at)},
        )
        assert answered.status_code == 200, answered.text

    async def answers(event_id: int, at: int | None = None) -> dict[int, str]:
        read = await client.get(
            organizer.g(f"/calendar-events/{event_id}"),
            headers=organizer.headers,
            params={"occurrence": hour(at)} if at is not None else {},
        )
        assert read.status_code == 200, read.text
        return {a["user_id"]: a["rsvp_status"] for a in read.json()["attendees"]}

    moved = await client.patch(
        organizer.g(f"/calendar-events/{series}"),
        headers=organizer.headers,
        json={"start_at": hour(11), "end_at": "2026-10-05T11:30:00Z"},
    )
    assert moved.status_code == 200, moved.text
    assert (await answers(series, 11))[attendee.user.id] == "accepted"
    assert (await answers(series, 12))[attendee.user.id] == "declined"

    changed = await client.patch(
        organizer.g(f"/calendar-events/{series}"),
        headers=organizer.headers,
        json={"scope": "this", "occurrence": hour(13), "title": "Office hours, moved"},
    )
    assert changed.status_code == 200, changed.text
    assert (await answers(changed.json()["id"]))[reader.user.id] == "tentative"

    editor = await acting_user(
        guild_role=CommunityRole.member,
        guild=guild,
        initiative=initiative,
        initiative_role="member",
    )
    await create_resource_grant(
        session, calendar, user=editor.user, level=ResourceAccessLevel.write
    )
    event = await create_calendar_event(session, calendar, organizer.user, title="Demo")
    invited = await client.put(
        organizer.g(f"/calendar-events/{event.id}/attendees"),
        headers=editor.headers,
        json=[attendee.user.id],
    )
    assert invited.status_code == 200, invited.text
    answered = await client.patch(
        organizer.g(f"/calendar-events/{event.id}/rsvp"),
        headers=attendee.headers,
        json={"rsvp_status": "accepted"},
    )
    assert answered.status_code == 200, answered.text
    params = {"event": event.id, "member": attendee.user.id}
    change = text(
        "UPDATE calendar_event_answers SET rsvp_status = 'declined'"
        " WHERE calendar_event_id = :event AND user_id = :member"
    )
    clear = text(
        "DELETE FROM calendar_event_answers"
        " WHERE calendar_event_id = :event AND user_id = :member"
    )
    give = text(
        "INSERT INTO calendar_event_answers (calendar_event_id, user_id, rsvp_status)"
        " VALUES (:event, :member, 'declined')"
    )

    for other in (editor, organizer):
        asking = await reading_as(other.user.id, guild.id)
        with pytest.raises(DBAPIError, match="only its member changes an answer"):
            await asking.exec(change, params=params)
        await asking.rollback()
        assert (await asking.exec(clear, params=params)).rowcount == 1
        with pytest.raises(DBAPIError, match="row-level security"):
            await asking.exec(give, params=params)
        await asking.rollback()
    asking = await reading_as(attendee.user.id, guild.id)
    assert (await asking.exec(change, params=params)).rowcount == 1


async def test_calendar_entries_follow_calendar_sharing(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The per-guild read resolves an event through its calendar's sharing.

    Events carry no grants of their own, so calendar sharing is what decides,
    though the member is in the initiative and RLS shows the row.
    ``calendar_ids`` narrows the result; it is not how access is resolved.

    The /me aggregate spans initiatives, so it answers what reaches the reader
    rather than what their standing could reach: a guild admin's leaves out an
    initiative they are not in, which still answers in full when named.
    """
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    calendar = await _enable_calendars(session, admin.initiative, admin.user)
    event = await create_calendar_event(session, calendar, admin.user, title="NoGrant")
    await _drop_all_members_grant(session, admin.guild, calendar)

    path = admin.g("/calendar-entries")
    resp = await client.get(
        path, params=_around_now(), headers=get_auth_headers(member.user)
    )
    assert resp.status_code == 200, resp.text
    assert event.id not in {item["id"] for item in resp.json()["events"]}

    # Naming the calendar narrows the result; it does not change the answer.
    resp = await client.get(
        path,
        params=_around_now(calendar_ids=[calendar.id]),
        headers=get_auth_headers(member.user),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["events"] == []

    # The admin reaches it, as they do every calendar in their guild — and the
    # cross-guild /me read applies the same calendar filter.
    for read in (path, "/api/v1/me/calendar-entries"):
        for reader, seen in ((admin, True), (member, False)):
            resp = await client.get(
                read, params=_around_now(), headers=get_auth_headers(reader.user)
            )
            assert resp.status_code == 200, resp.text
            ids = {item["id"] for item in resp.json()["events"]}
            assert (event.id in ids) is seen, (read, seen)

    # `other` owns an initiative the admin is NOT a member of.
    other = await acting_user(
        guild_role=CommunityRole.member, guild=admin.guild, initiative=True
    )
    foreign_calendar = await _enable_calendars(session, other.initiative, other.user)
    foreign = await create_calendar_event(
        session, foreign_calendar, other.user, title="Foreign"
    )
    resp = await client.get(
        "/api/v1/me/calendar-entries",
        params=_around_now(),
        headers=get_auth_headers(admin.user),
    )
    assert resp.status_code == 200, resp.text
    assert foreign.id not in {item["id"] for item in resp.json()["events"]}

    # Named directly, the initiative answers in full — this moved navigation,
    # not authority.
    within = await client.get(
        path,
        params=_around_now(initiative_id=other.initiative.id),
        headers=get_auth_headers(admin.user),
    )
    assert within.status_code == 200, within.text
    assert foreign.id in {item["id"] for item in within.json()["events"]}


async def test_a_guild_calendar_s_events_reach_the_guild_and_no_initiative(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A guild calendar holds its own events and reaches into no initiative.

    Someone in none of the guild's initiatives still has the guild's own
    calendar, and asked for one initiative's events a guild calendar has
    nothing to contribute. What an event borrows from an initiative it has no
    initiative to borrow from: the guild is who can attend (nobody outside it),
    an initiative's tags are refused (clearing its tags is still a write it
    takes), and a move across the scope line is refused both ways.
    """
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    # Off by default — and a guild calendar answers to this switch not at all.
    await switch_tools(session, a.initiative, {Tool.calendar: True})
    guild_calendar = await create_guild_calendar(session, a.guild, a.user)
    guild_event = await create_calendar_event(
        session, guild_calendar, a.user, title="Club night"
    )
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)

    response = await client.get(
        member.g("/calendar-entries"), headers=member.headers, params=_around_now()
    )
    assert response.status_code == 200, response.text
    assert [e["title"] for e in response.json()["events"]] == ["Club night"]

    team_calendar = await create_calendar(session, a.initiative, a.user)
    team_event = await create_calendar_event(
        session, team_calendar, a.user, title="Sprint review"
    )
    response = await client.get(
        a.g("/calendar-entries"),
        headers=a.headers,
        params=_around_now(initiative_id=a.initiative.id),
    )
    assert response.status_code == 200, response.text
    assert [e["title"] for e in response.json()["events"]] == ["Sprint review"]

    stranger = await acting_user(guild_role=CommunityRole.admin)

    async def invite(user_id: int):
        return await client.post(
            a.g("/calendar-events"),
            headers=a.headers,
            json={
                "calendar_id": guild_calendar.id,
                "title": "Club night",
                "start_at": "2026-09-01T18:00:00Z",
                "end_at": "2026-09-01T20:00:00Z",
                "attendee_ids": [user_id],
            },
        )

    response = await invite(member.user.id)
    assert response.status_code == 201, response.text
    assert [at["user"]["id"] for at in response.json()["attendees"]] == [member.user.id]
    response = await invite(stranger.user.id)
    assert response.status_code == 422
    assert response.json()["code"] == CommonMessages.PERSON_CANNOT_READ

    theirs = await create_tag(
        session, a.guild, initiative=a.initiative, type=PropertyType.text
    )
    route = a.g(f"/tags/values/calendar_event/{guild_event.id}")
    response = await client.put(
        route,
        headers=a.headers,
        json={"tags": [{"tag_id": theirs.id, "value": "anything"}]},
    )
    assert response.status_code == 400
    assert response.json()["code"] == TagMessages.INVALID_TAG_IDS
    cleared = await client.put(route, headers=a.headers, json={"tags": []})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["items"] == []

    for moving, into in ((guild_event, team_calendar), (team_event, guild_calendar)):
        crossed = await client.patch(
            a.g(f"/calendar-events/{moving.id}"),
            headers=a.headers,
            json={"calendar_id": into.id},
        )
        assert crossed.status_code == 400, moving.title
        assert crossed.json()["code"] == CalendarEventMessages.CANNOT_CROSS_SCOPE
