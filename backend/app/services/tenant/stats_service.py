"""A person's task statistics, per community and summed across them."""

from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.user_input_validators import resolve_zone
from app.models.platform.user import User
from app.models.tenant.task import Task, TaskAssignee, TaskStatus, TaskStatusCategory
from app.schemas.tenant.stats import (
    CommunityTaskBreakdown,
    HeatmapDayData,
    UserStatsResponse,
    VelocityWeekData,
)

#: The velocity chart's weeks, this one last.
VELOCITY_WEEKS = 12
#: How far back the heatmap reaches, in days before today.
HEATMAP_DAYS = 365


def _get_week_start(dt: date, week_starts_on: int) -> date:
    """
    Calculate the start date of the week for a given date.

    Args:
        dt: The date to calculate week start for
        week_starts_on: 0=Sunday, 1=Monday, ..., 6=Saturday

    Returns:
        The date of the week start
    """
    days_since_week_start = (dt.weekday() + 1 - week_starts_on) % 7
    return dt - timedelta(days=days_since_week_start)


def _streak(active: set[date], today: date) -> int:
    """Consecutive work days (Monday to Friday) with activity, counted back
    from today, or from the Friday before on a weekend. Weekends neither count
    nor break it, and it looks back a year at most."""
    current = today - timedelta(days=max(today.weekday() - 4, 0))
    streak = 0
    while (today - current).days <= 365:
        if current.weekday() < 5:
            if current not in active:
                break
            streak += 1
        current -= timedelta(days=1)
    return streak


async def _assigned_tasks(session: AsyncSession, user_id: int) -> Sequence[Any]:
    """The reader's assigned tasks in the routed community, one row each, with
    the dates every figure reads and whether the task's status is a done one.

    One read for all of them: each further statement is planned under the
    community's policies, which costs far more than these rows."""
    return (
        await session.exec(
            select(
                Task.created_at,
                Task.updated_at,
                Task.completed_at,
                Task.due_date,
                Task.start_date,
                (TaskStatus.category == TaskStatusCategory.done).label("done"),
            )
            .join(TaskAssignee, TaskAssignee.task_id == Task.id)
            .join(TaskStatus, TaskStatus.id == Task.task_status_id)
            .where(TaskAssignee.user_id == user_id)
        )
    ).all()


def _community_stats(
    rows: Sequence[Any], user: User, community_id: int, community_name: str
) -> UserStatsResponse:
    """Every figure for one community, from :func:`_assigned_tasks`' rows.

    Days and weeks are the reader's own, in their time zone and with their
    first day of the week. A task counts as assigned in the week it was made,
    since nothing dates an assignment, and as completed in the week of its
    ``completed_at`` while its status is a done one. Making and editing a task
    are both activity, each on its own day.
    """
    zone = resolve_zone(user.timezone)
    today = datetime.now(zone).date()

    def week(moment: datetime) -> date:
        return _get_week_start(moment.astimezone(zone).date(), user.week_starts_on)

    done = [row for row in rows if row.done]
    activity = Counter(
        moment.astimezone(zone).date()
        for row in rows
        for moment in (row.created_at, row.updated_at)
        if moment is not None
    )
    assigned = Counter(week(row.created_at) for row in rows)
    completed = Counter(
        week(row.completed_at) for row in done if row.completed_at is not None
    )
    this_week = _get_week_start(today, user.week_starts_on)

    due = [row for row in done if row.due_date is not None]
    on_time = sum(
        1 for row in due if row.completed_at and row.completed_at <= row.due_date
    )
    spans = [
        (row.completed_at - row.start_date).total_seconds() / 86400
        for row in done
        if row.start_date is not None and row.completed_at is not None
    ]
    days_back = (today - timedelta(days=n) for n in range(HEATMAP_DAYS, -1, -1))
    return UserStatsResponse(
        streak=_streak(set(activity), today),
        on_time_rate=round(on_time / len(due) * 100.0, 1) if due else 0.0,
        avg_completion_days=round(sum(spans) / len(spans), 1) if spans else None,
        tasks_completed_total=len(done),
        tasks_completed_this_week=completed[this_week],
        backlog_trend=(
            "Growing" if assigned[this_week] > completed[this_week] else "Shrinking"
        ),
        velocity_data=[
            VelocityWeekData(
                week_start=start, assigned=assigned[start], completed=completed[start]
            )
            for start in (
                this_week - timedelta(weeks=n)
                for n in range(VELOCITY_WEEKS - 1, -1, -1)
            )
        ],
        heatmap_data=[
            HeatmapDayData(day=day, activity_count=activity[day]) for day in days_back
        ],
        community_breakdown=[
            CommunityTaskBreakdown(
                community_id=community_id,
                community_name=community_name,
                completed_count=len(done),
            )
        ]
        if done
        else [],
    )


def _merge_stats(parts: list[UserStatsResponse]) -> UserStatsResponse:
    """Merge per-guild stats for the cross-guild ("all guilds") view. Additive
    metrics sum exactly; rate-style metrics are weighted by completed volume."""
    total_completed = sum(p.tasks_completed_total for p in parts)
    weight = total_completed or 1

    # Velocity: same week boundaries across guilds (derived from the user's tz/
    # week start, not the guild), so sum by week_start.
    vel: dict = {}
    for p in parts:
        for w in p.velocity_data:
            cur = vel.get(w.week_start)
            if cur is None:
                vel[w.week_start] = VelocityWeekData(
                    week_start=w.week_start,
                    assigned=w.assigned,
                    completed=w.completed,
                )
            else:
                cur.assigned += w.assigned
                cur.completed += w.completed
    velocity_data = [vel[k] for k in sorted(vel)]

    heat: dict = {}
    for p in parts:
        for h in p.heatmap_data:
            cur = heat.get(h.day)
            if cur is None:
                heat[h.day] = HeatmapDayData(day=h.day, activity_count=h.activity_count)
            else:
                cur.activity_count += h.activity_count
    heatmap_data = [heat[k] for k in sorted(heat)]

    acd_pairs = [
        (p.avg_completion_days, p.tasks_completed_total)
        for p in parts
        if p.avg_completion_days is not None and p.tasks_completed_total
    ]
    avg_completion_days = (
        round(sum(v * w for v, w in acd_pairs) / sum(w for _, w in acd_pairs), 1)
        if acd_pairs
        else None
    )

    # This week's, as one community's is: the last of the velocity weeks.
    this_week = velocity_data[-1]

    return UserStatsResponse(
        # Best-effort across guilds; exact when a single guild is selected.
        streak=max(p.streak for p in parts),
        on_time_rate=round(
            sum(p.on_time_rate * p.tasks_completed_total for p in parts) / weight, 1
        ),
        avg_completion_days=avg_completion_days,
        tasks_completed_total=total_completed,
        tasks_completed_this_week=sum(p.tasks_completed_this_week for p in parts),
        backlog_trend=(
            "Growing" if this_week.assigned > this_week.completed else "Shrinking"
        ),
        velocity_data=velocity_data,
        heatmap_data=heatmap_data,
        community_breakdown=[g for p in parts for g in p.community_breakdown],
    )


async def get_user_stats(
    session: AsyncSession,
    user: User,
    guild_id: int | None = None,
    days: int = 90,
) -> UserStatsResponse:
    """Get comprehensive user statistics, routed per guild.

    Tasks/projects/initiatives live in per-guild schemas, so no single query
    can span them. Each target guild is entered through the seam
    (``gather_across_guilds``) and computed there: one guild when
    ``guild_id`` is given (exact), otherwise every guild the user belongs to,
    merged. These numbers count what a request to that community would have
    shown this reader and nothing else.
    """
    from app.services.cross_guild import gather_across_guilds, member_guild_names

    # Always restrict to the user's own guilds (membership is the access gate);
    # a guild_id the user isn't in yields no stats rather than routing into a
    # foreign schema.
    names = await member_guild_names(
        session, user.id, restrict_to=[guild_id] if guild_id is not None else None
    )

    async def fetch(routed: AsyncSession, gid: int) -> list[UserStatsResponse]:
        rows = await _assigned_tasks(routed, user.id)
        return [_community_stats(rows, user, gid, names[gid])]

    parts = await gather_across_guilds(session, {user.id: list(names)}, fetch)

    if not parts:
        return UserStatsResponse(
            streak=0,
            on_time_rate=0.0,
            avg_completion_days=None,
            tasks_completed_total=0,
            tasks_completed_this_week=0,
            backlog_trend="Shrinking",
            velocity_data=[],
            heatmap_data=[],
            community_breakdown=[],
        )
    if len(parts) == 1:
        return parts[0]
    return _merge_stats(parts)
