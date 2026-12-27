"""Calendar container service — loaders and helpers for the calendar tool.

A calendar is the shareable DAC anchor for its events (``resource_type=
'calendar'``); events inherit access from it the way tasks inherit from their
project, so the loaders here eager-load ``grants`` and the level the request
holds on the calendar.

Two kinds of calendar live here. Nearly all of them belong to an initiative. A
**guild calendar** — the one the calendar plug-in installs — belongs to none, and
that is the whole of what it is: a set of its own events, holding nothing from
any initiative and reaching into none. Its ``initiative_id`` is NULL, so
anything derived from an initiative has nothing to derive from and refuses.
"""

from datetime import UTC, datetime
from typing import cast

from sqlalchemy.orm import selectinload, undefer
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import Tool
from app.db.guild_standing import ActorContext
from app.models.platform.user import User
from app.models.tenant.calendar import Calendar
from app.models.tenant.calendar_event import (
    CalendarEvent,
    CalendarEventAttendee,
)
from app.schemas.tenant.calendar import CalendarUpdate
from app.services.tenant import attachments as attachments_service
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service
from app.services.tenant.tool_listing import initiative_switch_clause


def calendar_loader_options() -> list:
    """Eager-load everything calendar serialization + authorization needs."""
    return [
        selectinload(Calendar.grants),
        selectinload(Calendar.initiative),
        undefer(Calendar.actions),
    ]


async def get_calendar(
    session: AsyncSession,
    calendar_id: int,
    *,
    populate_existing: bool = False,
    with_events: bool = False,
) -> Calendar | None:
    """Fetch a calendar with the relationships authorization + serialization
    need, and with ``with_events`` its events as an export serializes them.
    RLS scopes the row to the request's guild."""
    stmt = (
        select(Calendar)
        .where(Calendar.id == calendar_id)
        .options(
            *calendar_loader_options(),
            *(_event_export_loader_options() if with_events else ()),
        )
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    result = await session.exec(stmt)
    calendar = result.one_or_none()
    if calendar is not None:
        await tags_service.annotate_tags(session, [calendar])
        await properties_service.annotate_properties(session, [calendar])
        if with_events:
            await tags_service.annotate_tags(session, calendar.events or [])
            await properties_service.annotate_properties(session, calendar.events or [])
    return calendar


async def update_calendar(
    session: AsyncSession,
    calendar: Calendar,
    changes: CalendarUpdate,
    *,
    user: User | None,
    context: ActorContext,
) -> Calendar:
    """Write ``changes`` to ``calendar``, which the caller commits."""
    data = changes.model_dump(exclude_unset=True)
    if data:
        for field, value in data.items():
            setattr(calendar, field, value)
        calendar.updated_at = datetime.now(UTC)
        session.add(calendar)
        await attachments_service.claim_uploads(session, calendar)
    return calendar


def _event_export_loader_options() -> list:
    """Eager-load each event's relationships that export serialization reads —
    ``event_export_dict`` walks attendees, tags, linked files, and property
    values, and async SQLAlchemy forbids the lazy loads those would otherwise
    trigger on the worker's render-time replay."""
    return [
        selectinload(Calendar.events)
        .selectinload(CalendarEvent.attendees)
        .selectinload(CalendarEventAttendee.user),
    ]


async def list_calendar_ids_for_export(
    session: AsyncSession, *, initiative_id: int | None = None
) -> list[int]:
    """Ids of every calendar the user may export — the enumeration behind
    "export my calendars": calendars whose tool is on, DAC-visible to the user
    (a request that reaches the whole guild sees all), optionally narrowed to one
    initiative. Deterministic order for stable output.

    Narrowed to an initiative, a guild calendar is not among them: it belongs to
    no initiative, so it is in no initiative's export either. The tool switch
    applies in both shapes — the narrowing composes with it rather than
    replacing it, so a disabled initiative exports nothing here just as it
    lists nothing everywhere else."""

    conditions = [initiative_switch_clause(Tool.calendar, Calendar)]
    if initiative_id is not None:
        conditions.append(Calendar.initiative_id == initiative_id)

    statement = (
        select(Calendar.id)
        .where(*conditions)
        .order_by(Calendar.name.asc(), Calendar.id.asc())
    )
    return cast(list[int], list(await session.exec(statement)))
