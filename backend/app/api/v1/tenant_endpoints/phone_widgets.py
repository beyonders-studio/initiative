"""What a phone's home-screen widgets show.

A phone widget is one of the reader's Home widgets. The app works out what each
of them asks for from its settings (a window, a filter, a community) and hands
it to the phone, which asks ``GET /me/widgets/{type}`` with it and draws the
answer: a scene (the kit's ``ui/scene``) made of the nodes a phone draws, a
list of cards, metrics, text and empty. What a setting counts from today (a
due window, Focus's horizons) arrives as the setting and is counted here, on
the day it is asked, in the reader's zone.

Read with the device's key and nothing else (``WidgetSessionDep``), on the
reader's own platform session, through the cross-guild aggregates, which leave
out a community whose notifications may not reach a phone or say what they are
about. A community that redacts only what it chose stays in, without the items
its notifications would redact (``Shown``). A deployment whose notifications
may not reach a phone or say anything has phone widgets off, and every widget
says so.

Left out of the API description: only the phone apps ask it.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any

from fastapi import APIRouter, Query
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import SystemSessionDep, WidgetSessionDep, WidgetUser
from app.api.v1.tenant_endpoints.me_tools import MY_TOOL_LISTS, list_across_guilds
from app.api.v1.tenant_endpoints.personal_items import list_my_marked
from app.core.email_i18n import translate
from app.core.tools import Tool
from app.core.user_display import display_name
from app.core.user_input_validators import resolve_zone
from app.db.query import ids_in
from app.models.platform.guild import GuildMembership
from app.models.platform.user import User
from app.schemas.tenant.personal_item import ListedMark
from app.services.cross_guild import gather_across_guilds, member_guild_ids
from app.services.platform import notification_policy
from app.services.tenant import activity_feed, stats_service, task_queries
from app.services.tenant import calendar_entries as my_calendar
from app.services.tenant.tags import TOOL_TAG_LINKS

me_router = APIRouter()

#: The scene version these widgets are written in (``WIDGET_API_VERSION``).
SCENE_VERSION = 2

#: Coming up's windows, as the Home widget offers them.
COMING_UP_DAYS = (3, 7, 14, 30)

#: Work not yet finished: a finished task has nothing coming up.
_STILL_OPEN = {
    "field": "status_category",
    "op": "in_",
    "value": ["backlog", "todo", "in_progress"],
}


class PhoneWidget(str, Enum):
    """The Home widgets a phone draws: those whose content is a list or a few
    numbers, by their Home type."""

    coming_up = "comingUp"
    tasks = "tasks"
    focus = "focus"
    recent = "recent"
    bookmarks = "bookmarks"
    activity = "activity"
    progress = "progress"


Words = Callable[..., str]
Scene = dict[str, Any]
#: Whether a widget may show an item: its community, its initiative and its
#: kind.
Shown = Callable[[int | None, int | None, str], bool]


async def _shown(
    session: AsyncSession, system_session: AsyncSession, user: User
) -> Shown:
    """What the reader's communities let their widgets show: everything but
    what one redacts by choice."""
    ids = await member_guild_ids(session, user.id)
    policies = await notification_policy.resolve_many(system_session, ids)

    def shown(community_id: int | None, initiative_id: int | None, kind: str) -> bool:
        policy = policies.get(community_id)
        return policy is None or not policy.chosen.covers(initiative_id, kind)

    return shown


def _scene(node: Scene) -> Scene:
    return {"v": SCENE_VERSION, "scene": node}


def _empty(message: str) -> Scene:
    return _scene({"kind": "empty", "message": message})


def _list(cards: list[Scene], limit: int, empty: str, total: int = 0) -> Scene:
    """The first ``limit`` cards, and how many there are in all where that is
    more: ``total`` where the query counted further than it loaded."""
    if not cards:
        return _empty(empty)
    node: Scene = {"kind": "list", "items": cards[:limit]}
    if max(total, len(cards)) > limit:
        node["total"] = max(total, len(cards))
    return _scene(node)


def _card(
    title: str,
    community_id: int | None,
    kind: str,
    entity_id: int,
    *,
    at: datetime | None = None,
    date_only: bool = False,
    chips: list[str | None] | None = None,
    caption: str | None = None,
    tone: str | None = None,
) -> Scene:
    """A card naming the item it opens, with the scene's optional parts set
    only where they say something."""
    card: Scene = {"title": title}
    if community_id is not None:
        card["open"] = {"community_id": community_id, "kind": kind, "id": entity_id}
    if at is not None:
        card["date"] = int(at.timestamp() * 1000)
        if date_only:
            card["date_only"] = True
    shown = [chip for chip in chips or [] if chip]
    if shown:
        card["chips"] = shown
    if caption:
        card["caption"] = caption
    if tone:
        card["tone"] = tone
    return card


async def _coming_up(
    session: AsyncSession,
    user: User,
    words: Words,
    shown: Shown,
    *,
    days: int,
    tz: str,
    limit: int,
) -> Scene:
    """Events and task dates from today through the window, soonest first."""
    start = _midnight(tz)
    end = start + timedelta(days=days)
    events, open_tasks = await my_calendar.read_my_calendar_entries(
        session,
        user,
        start_after=start,
        start_before=end,
        tz=tz,
        conditions=json.dumps([_STILL_OPEN]),
        slim=True,
    )
    dated: list[tuple[datetime, Scene]] = [
        (
            event.start_at,
            _card(
                event.title,
                event.community_id,
                "calendar_event",
                event.id,
                at=event.start_at,
                # An all-day event's date is a UTC date, the same for everybody.
                date_only=event.all_day,
                chips=[event.location],
                caption=words("kind.event"),
            ),
        )
        for event in events
        if shown(event.community_id, event.initiative_id, "calendar_event")
    ]
    tasks, occurrences = task_queries.projected_occurrences(open_tasks, start, end)
    for task in [*tasks, *occurrences]:
        if not shown(task.community_id, task.initiative_id, "task"):
            continue
        for kind, date in (("starts", task.start_date), ("due", task.due_date)):
            if date is not None and start <= date < end:
                dated.append(
                    (
                        date,
                        _card(
                            task.title,
                            task.community_id,
                            "task",
                            task.id,
                            at=date,
                            date_only=True,
                            chips=[task.project_name],
                            caption=words(f"kind.{kind}"),
                        ),
                    )
                )
    dated.sort(key=lambda pair: pair[0])
    return _list(
        [card for _, card in dated], limit, words("comingUp.empty", count=days)
    )


def _midnight(tz: str) -> datetime:
    """Today's start where the reader is."""
    return datetime.now(resolve_zone(tz)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )


def _due_conditions(due: str | None, today: datetime) -> list[Scene]:
    """A Tasks widget's due window, counted from today as the table counts it
    (``dueConditions`` in the frontend's task filters): whole days, so it is
    asked afresh each day rather than fixed when the app last ran."""

    def day(offset: int) -> str:
        return (today + timedelta(days=offset)).isoformat()

    def between(first: int, last: int) -> Scene:
        return {
            "logic": "and",
            "conditions": [
                {"field": "due_date", "op": "gte", "value": day(first)},
                {"field": "due_date", "op": "lt", "value": day(last)},
            ],
        }

    windows = {
        "overdue": [{"field": "due_date", "op": "lt", "value": day(0)}],
        "today": [between(0, 1)],
        "7_days": [between(0, 8)],
        "30_days": [between(0, 31)],
    }
    return windows.get(due or "", [])


#: Focus's priorities, highest first, and the horizon that matches a priority
#: whatever its dates say (``FOCUS_HORIZON_ANY`` in the frontend).
_FOCUS_PRIORITIES = ("urgent", "high", "medium", "low")
_FOCUS_ANY = 31


def _focus_conditions(horizons: dict[str, Any], today: datetime) -> list[Scene]:
    """What needs doing now, by the reader's horizon for each priority: open
    work of that priority due or started within it (``buildFocusConditions``
    in the frontend, less the day's finished work, which a phone leaves to the
    app)."""
    by_window: dict[int, list[str]] = {}
    for priority in _FOCUS_PRIORITIES:
        days = horizons.get(priority)
        days = days if isinstance(days, int) and 0 <= days <= _FOCUS_ANY else _FOCUS_ANY
        by_window.setdefault(days, []).append(priority)
    legs: list[Scene] = []
    for days, priorities in sorted(by_window.items()):
        at_priority = {"field": "priority", "op": "in_", "value": priorities}
        if days >= _FOCUS_ANY:
            legs.append({"logic": "and", "conditions": [_STILL_OPEN, at_priority]})
            continue
        horizon = (today + timedelta(days=days + 1, microseconds=-1)).isoformat()
        for field in ("due_date", "start_date"):
            legs.append(
                {
                    "logic": "and",
                    "conditions": [
                        _STILL_OPEN,
                        at_priority,
                        {"field": field, "op": "lte", "value": horizon},
                    ],
                }
            )
    return [{"logic": "or", "conditions": legs}]


async def _tasks(
    session: AsyncSession,
    user: User,
    conditions: list[Any],
    sort: str | None,
    tz: str,
    limit: int,
) -> tuple[list[Any], int]:
    """A page of the reader's tasks as long as the widget shows, and how many
    match in all: the query ``/me/tasks`` runs, slim, as a card shows only the
    task, its status and its project."""
    query = await task_queries.parse_task_list_query(
        session, json.dumps(conditions), sort, tz, across_guilds_for=user
    )
    tasks, total, _ = await task_queries.list_global_tasks(
        session, user, query, page=1, page_size=limit, slim=True
    )
    return tasks, total


def _task_card(task: Any, now: datetime) -> Scene:
    """A task as a card: its due day, status and project, late in the
    negative tone."""
    return _card(
        task.title,
        task.community_id,
        "task",
        task.id,
        at=task.due_date,
        date_only=True,
        chips=[task.task_status.name, task.project_name],
        tone="negative" if task.due_date is not None and task.due_date < now else None,
    )


def _json_list(raw: str | None) -> list[Any]:
    """The ``conditions`` a Tasks widget's filters compile to, without their
    due window; anything else is no conditions."""
    try:
        parsed = json.loads(raw) if raw else []
    except ValueError:
        return []
    return parsed if isinstance(parsed, list) else []


async def _focus(
    session: AsyncSession,
    user: User,
    words: Words,
    shown: Shown,
    *,
    horizons: str | None,
    pins: list[str],
    tz: str,
    limit: int,
) -> Scene:
    """Focus as the reader set it: their pinned tasks still open, then the work
    their horizons reach, soonest due first."""
    try:
        reach = json.loads(horizons) if horizons else {}
    except ValueError:
        reach = {}
    pinned_keys = set()
    for pin in pins:
        community, _, task = pin.partition(":")
        if community.isdigit() and task.isdigit():
            pinned_keys.add((int(community), int(task)))
    rules = _focus_conditions(reach if isinstance(reach, dict) else {}, _midnight(tz))

    async def pins_matching(conditions: list[Any]) -> list[Any]:
        # Task ids repeat across communities: read each pinned id in each
        # pinned community, every one there can be, and keep the pinned pairs.
        ids = sorted({task for _, task in pinned_keys})
        communities = sorted({community for community, _ in pinned_keys})
        found, _ = await _tasks(
            session,
            user,
            [
                {"field": "community_ids", "op": "in_", "value": communities},
                {"field": "id", "op": "in_", "value": ids},
                *conditions,
            ],
            None,
            tz,
            len(ids) * len(communities),
        )
        return [task for task in found if (task.community_id, task.id) in pinned_keys]

    pinned = await pins_matching([_STILL_OPEN]) if pinned_keys else []
    # The pins the rules reach are in their count already.
    counted = len(await pins_matching(rules)) if pinned else 0
    due, total = await _tasks(
        session,
        user,
        rules,
        "due_date",
        tz,
        limit,
    )
    now = datetime.now(UTC)
    listed = pinned + [
        task for task in due if (task.community_id, task.id) not in pinned_keys
    ]
    return _list(
        [
            _task_card(task, now)
            for task in listed
            if shown(task.community_id, task.initiative_id, "task")
        ],
        limit,
        words("focus.empty"),
        total + len(pinned) - counted,
    )


async def _marked(
    session: AsyncSession,
    user: User,
    shown: Shown,
    mark: ListedMark,
    tools: list[Tool],
    limit: int,
    empty: str,
) -> Scene:
    """What the reader opened or bookmarked, of these kinds of tool."""
    kinds = {tool.value for tool in tools}
    items = [
        item
        for item in await list_my_marked(session, user, mark)
        if (not kinds or item.entity_type in kinds)
        and shown(item.community_id, item.initiative_id, item.entity_type)
    ]
    return _list(
        [
            _card(
                item.name,
                item.community_id,
                item.entity_type,
                item.entity_id,
                at=item.viewed_at if mark is ListedMark.view else None,
            )
            for item in items
        ],
        limit,
        empty,
    )


async def _changed(
    session: AsyncSession,
    user: User,
    shown: Shown,
    tools: list[Tool],
    limit: int,
    empty: str,
) -> Scene:
    """What changed lately, across the reader's tools of these kinds."""
    rows: list[tuple[Tool, Any]] = []
    for tool in tools or list(MY_TOOL_LISTS):
        if tool not in MY_TOOL_LISTS:
            continue
        found, _ = await list_across_guilds(
            session,
            user,
            tool,
            guild_ids=None,
            search=None,
            created_by_me=False,
            sort="-updated_at",
            page=1,
            page_size=limit,
        )
        rows.extend(
            (tool, row)
            for row in found
            if shown(row.community_id, row.initiative_id, tool.value)
        )
    rows.sort(key=lambda pair: pair[1].updated_at, reverse=True)
    return _list(
        [
            _card(
                getattr(row, TOOL_TAG_LINKS[tool].entity.display_field()),
                row.community_id,
                tool.value,
                row.id,
                at=row.updated_at,
            )
            for tool, row in rows
        ],
        limit,
        empty,
    )


async def _activity(
    session: AsyncSession,
    user: User,
    words: Words,
    shown: Shown,
    *,
    community_id: int | None,
    view: activity_feed.FeedView,
    limit: int,
) -> Scene:
    """What people changed lately in one community: each item, who changed it
    and when, opening the item."""
    readable = await member_guild_ids(
        session, user.id, restrict_to=None if community_id is None else [community_id]
    )
    if not readable:
        return _empty(words("activity.closed"))
    # A widget that names no community reads the reader's first, in the order
    # Home lists them.
    chosen = (
        await session.exec(
            select(GuildMembership.guild_id)
            .where(
                GuildMembership.user_id == user.id,
                ids_in(col(GuildMembership.guild_id), readable),
            )
            .order_by(
                col(GuildMembership.position).asc(),
                col(GuildMembership.joined_at).asc(),
                col(GuildMembership.guild_id).asc(),
            )
            .limit(1)
        )
    ).one()

    async def _fetch(guild_session: AsyncSession, guild_id: int) -> list[Scene]:
        entries, _ = await activity_feed.feed(
            guild_session,
            reader_id=user.id,
            view=view,
            plugins=False,
            page_size=limit,
        )
        return [
            _card(
                entry.title,
                guild_id,
                entry.entity_type,
                entry.entity_id,
                at=entry.latest,
                chips=[display_name(actor) for actor in entry.actors[:1]],
            )
            for entry in entries
            if shown(guild_id, entry.initiative_id, entry.entity_type)
        ]

    cards = await gather_across_guilds(session, {user.id: [chosen]}, _fetch)
    return _list(cards, limit, words("activity.empty"))


async def _progress(session: AsyncSession, user: User, words: Words) -> Scene:
    """The streak, the week, the share on time and the count, as My progress
    shows them."""
    stats = await stats_service.get_user_stats(session, user=user)
    if stats.tasks_completed_total == 0:
        return _empty(words("progress.first"))
    return _scene(
        {
            "kind": "stack",
            "direction": "row",
            "children": [
                {
                    "kind": "metric",
                    "value": stats.streak,
                    "label": words("progress.streak"),
                },
                {
                    "kind": "metric",
                    "value": stats.tasks_completed_this_week,
                    "label": words("progress.week"),
                },
                {
                    "kind": "metric",
                    "value": stats.on_time_rate / 100,
                    "format": "percent",
                    "label": words("progress.onTime"),
                },
                {
                    "kind": "metric",
                    "value": stats.tasks_completed_total,
                    "label": words("progress.allTime"),
                },
            ],
        }
    )


@me_router.get("/widgets/{widget}", include_in_schema=False)
async def read_phone_widget(
    widget: PhoneWidget,
    session: WidgetSessionDep,
    system_session: SystemSessionDep,
    user: WidgetUser,
    limit: int = Query(default=8, ge=1, le=20),
    tz: str | None = Query(default=None),
    days: int = Query(default=7),
    conditions: str | None = Query(default=None),
    sort: str | None = Query(default=None),
    due: str | None = Query(default=None),
    horizons: str | None = Query(default=None),
    pins: list[str] = Query(default=[]),
    mode: str = Query(default="viewed"),
    tools: list[Tool] = Query(default=[]),
    community_id: int | None = Query(default=None),
    view: activity_feed.FeedView = Query(default=activity_feed.FeedView.all),
) -> Scene:
    """One Home widget's content as a scene a phone draws, asked the way the
    app works it out from the widget's settings."""

    def words(key: str, **values: str | int) -> str:
        return translate(key, user.locale, namespace="widgets", escape=False, **values)

    deployment = await notification_policy.resolve(system_session, None)
    if not deployment.push or deployment.redact:
        return _empty(words("off"))
    shown = await _shown(session, system_session, user)
    zone = resolve_zone(tz or user.timezone).key
    match widget:
        case PhoneWidget.coming_up:
            return await _coming_up(
                session,
                user,
                words,
                shown,
                days=days if days in COMING_UP_DAYS else 7,
                tz=zone,
                limit=limit,
            )
        case PhoneWidget.tasks:
            tasks, total = await _tasks(
                session,
                user,
                _json_list(conditions) + _due_conditions(due, _midnight(zone)),
                sort,
                zone,
                limit,
            )
            now = datetime.now(UTC)
            return _list(
                [
                    _task_card(task, now)
                    for task in tasks
                    if shown(task.community_id, task.initiative_id, "task")
                ],
                limit,
                words("tasks.empty"),
                total,
            )
        case PhoneWidget.focus:
            return await _focus(
                session,
                user,
                words,
                shown,
                horizons=horizons,
                pins=pins,
                tz=zone,
                limit=limit,
            )
        case PhoneWidget.recent if mode == "changed":
            return await _changed(
                session, user, shown, tools, limit, words("recent.empty")
            )
        case PhoneWidget.recent:
            return await _marked(
                session,
                user,
                shown,
                ListedMark.view,
                tools,
                limit,
                words("recent.empty"),
            )
        case PhoneWidget.bookmarks:
            return await _marked(
                session,
                user,
                shown,
                ListedMark.bookmark,
                tools,
                limit,
                words("bookmarks.empty"),
            )
        case PhoneWidget.activity:
            return await _activity(
                session,
                user,
                words,
                shown,
                community_id=community_id,
                view=view,
                limit=limit,
            )
        case PhoneWidget.progress:
            return await _progress(session, user, words)
