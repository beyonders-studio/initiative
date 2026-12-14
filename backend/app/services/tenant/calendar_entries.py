"""The reader's own calendar across their communities: the events and the
task dates in a window, read on one visit to each community.

The ``/me`` calendar and the phone's coming-up widget both draw it. Events and
tasks are two reads of one community, so they are made on the same visit:
entering a community is a lookup, a routing and the reader's standing, and
paying it once per leg doubled what the page cost for nothing it showed.
Each leg is still read as ``/me/tasks`` and the event list read it — the same
statement, under the same routing, as the same reader — so what each shows is
unchanged (:class:`events_service.WindowEvents`,
:class:`task_queries.WindowTasks`).
"""

from collections.abc import Sequence
from datetime import datetime

from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.user import User
from app.schemas.tenant.calendar_event import CalendarEventSummary
from app.schemas.tenant.task import TaskListRead
from app.services.cross_guild import gather_across_guilds, member_guild_names
from app.services.tenant import calendar_events as events_service
from app.services.tenant import task_queries


def _among(ids: Sequence[int], restrict_to: Sequence[int] | None) -> set[int]:
    """``ids``, narrowed to ``restrict_to`` when it names any (an empty list
    narrows to nothing, as ``member_guild_ids`` reads it)."""
    if restrict_to is None:
        return set(ids)
    return set(ids) & set(restrict_to)


async def read_my_calendar_entries(
    session: AsyncSession,
    current_user: User,
    *,
    start_after: datetime,
    start_before: datetime,
    tz: str | None = None,
    guild_ids: list[int] | None = None,
    conditions: str | None = None,
    include_events: bool = True,
    include_tasks: bool = True,
    slim: bool = False,
) -> tuple[list[CalendarEventSummary], list[TaskListRead]]:
    """The events starting in the window and the tasks assigned to the reader
    whose dates fall in it, across their communities, each in its own order.

    ``guild_ids`` narrows the events to those communities, and a
    ``community_ids`` entry in ``conditions`` (the ``/me/tasks`` filter) the
    tasks, each as its own list read it. ``conditions`` is checked before any
    community is entered. ``slim`` reads both without what their rows do not
    carry: tags, properties, and a task's assignees, counts and parent.
    """
    q = (
        await task_queries.parse_task_list_query(
            session, conditions, None, tz, across_guilds_for=current_user
        )
        if include_tasks
        else None
    )
    names = await member_guild_names(session, current_user.id)
    event_guilds = _among(list(names), guild_ids) if include_events else set()
    task_guilds = _among(list(names), q.guild_ids) if q is not None else set()

    events = events_service.WindowEvents(
        current_user,
        start_after=start_after,
        start_before=start_before,
        tz=tz,
        slim=slim,
    )
    tasks = (
        task_queries.WindowTasks(
            current_user,
            q,
            start_after=start_after,
            start_before=start_before,
            guild_names=names,
            slim=slim,
        )
        if q is not None
        else None
    )

    async def _visit(guild_session: AsyncSession, guild_id: int) -> list[None]:
        if guild_id in event_guilds:
            await events.read(guild_session, guild_id)
        if tasks is not None and guild_id in task_guilds:
            await tasks.read(guild_session, guild_id)
        return []

    await gather_across_guilds(
        session, {current_user.id: sorted(event_guilds | task_guilds)}, _visit
    )
    return events.merged(), tasks.merged() if tasks is not None else []
