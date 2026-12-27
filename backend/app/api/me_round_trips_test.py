"""What a cross-community ``/me`` read spends, in statements.

On a database that plans every statement under its policies, a request costs
what it sends, and a ``/me`` view sends its reads once per community it draws
from: entering one is a lookup, a routing and the reader's standing before the
first read. These hold the counts that matter, each where it was measured:

- a property value is read with its definition, and no install is read for
  rows no plug-in has a value on;
- the calendar enters each community once, for its events and its tasks
  together, and reads the communities and the accounts once;
- a list of a tool's rows counts each community where it orders it, and the
  calendars list enters each community once;
- the task list enters each community at most twice — once to order, once to
  load the page — and reads the accounts once for both;
- the account's own record reads the deployment's rules once.

Counted on the request's own logins only, so the fixtures' superuser setup is
left out, and from the second of two identical requests, so the process's own
first-use reads are too. A total is held as a ceiling: a change that lowers it
lowers the ceiling with it.
"""

import json
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.v1.tenant_endpoints import me_tools
from app.core.tools import Tool
from app.db import query as query_module
from app.models.platform.guild import CommunityRole
from app.models.platform.user import User
from app.testing import (
    create_calendar,
    create_calendar_event,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_project,
    create_property_definition,
    create_property_value,
    create_task,
    create_user,
    get_auth_headers,
    switch_tools,
)

NOW = datetime(2026, 12, 1, tzinfo=UTC)
WINDOW = {
    "start_after": (NOW - timedelta(days=5)).isoformat(),
    "start_before": (NOW + timedelta(days=35)).isoformat(),
}
COMMUNITIES = 3

#: The request path's logins.
_REQUEST_LOGINS = ("app_user", "app_admin")


@contextmanager
def _statements() -> Generator[list[str]]:
    """Every statement the request path sends while the block runs."""
    seen: list[str] = []

    def record(
        conn: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        if conn.engine.url.username in _REQUEST_LOGINS:
            seen.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(Engine, "before_cursor_execute", record)


async def _sent(
    client: AsyncClient, url: str, headers: dict[str, str], **kw: Any
) -> list[str]:
    """The statements the second of two identical requests sends."""
    first = await client.get(url, headers=headers, **kw)
    assert first.status_code == 200, first.text
    with _statements() as sent:
        again = await client.get(url, headers=headers, **kw)
        assert again.status_code == 200, again.text
    return sent


def _visits(sent: list[str]) -> int:
    """How many times a community was entered: each entry opens its own
    read-only transaction, in the routing that begins it."""
    return sum(
        stmt.startswith("SELECT set_config('transaction_read_only'") for stmt in sent
    )


def _standings(sent: list[str]) -> int:
    return sum(stmt.lstrip().startswith("WITH my_row") for stmt in sent)


def _account_reads(sent: list[str]) -> int:
    return sum(stmt.startswith("SELECT users.id, users.username") for stmt in sent)


async def _member_of_three(session: AsyncSession) -> User:
    """A member of three communities, each with a calendar holding two events
    in the window and a project holding four of their tasks due in it."""
    user = await create_user(session, email="round-trips@example.com")
    for n in range(COMMUNITIES):
        guild = await create_guild(session, name=f"Round trips {n}")
        await create_guild_membership(
            session, user=user, guild=guild, role=CommunityRole.member
        )
        initiative = await create_initiative(session, guild, user)
        await switch_tools(session, initiative, {Tool.calendar: True})
        calendar = await create_calendar(session, initiative, user)
        for day in (1, 8):
            start = NOW + timedelta(days=day, hours=9)
            await create_calendar_event(
                session,
                calendar,
                user,
                start_at=start,
                end_at=start + timedelta(hours=1),
            )
        project = await create_project(session, initiative, user)
        for i in range(4):
            await create_task(
                session,
                project,
                assignees=[user],
                due_date=NOW + timedelta(days=i * 5),
                position=float(i % 2),
            )
    return user


async def test_a_value_is_read_with_its_definition(
    client: AsyncClient, session: AsyncSession
) -> None:
    """A task's property values come with their definitions joined onto them,
    and the plug-ins' installs are read only when a plug-in has a value there:
    a list of tasks with plain properties reads neither again."""
    user = await _member_of_three(session)
    guild = await create_guild(session, name="Round trips, with a property")
    await create_guild_membership(
        session, user=user, guild=guild, role=CommunityRole.member
    )
    initiative = await create_initiative(session, guild, user)
    project = await create_project(session, initiative, user)
    stage = await create_property_definition(
        session, initiative, name="Stage", project=project
    )
    for n in range(2):
        task = await create_task(session, project, assignees=[user])
        await create_property_value(session, task, stage, value_text=f"stage {n}")
    sent = await _sent(
        client,
        "/api/v1/me/tasks",
        get_auth_headers(user),
        params={"page_size": 0},
    )
    assert not any("FROM guild_plugins" in s.split(" WHERE ")[0] for s in sent)
    # What is left naming the table is the plug-in values' own read, once in
    # each community the page loads.
    assert sum(s.startswith("SELECT properties") for s in sent) == (COMMUNITIES + 1)


@pytest.mark.parametrize(
    ("slim", "ceiling"), [(False, 6 + 18 * COMMUNITIES), (True, 6 + 8 * COMMUNITIES)]
)
async def test_the_calendar_enters_each_community_once(
    client: AsyncClient, session: AsyncSession, slim: bool, ceiling: int
) -> None:
    """Events and tasks are read on one visit to each community, the
    communities named and the accounts read once for both. Slim, neither
    reads its tags or properties, nor an event the calendars it is part of."""
    user = await _member_of_three(session)
    sent = await _sent(
        client,
        "/api/v1/me/calendar-entries",
        get_auth_headers(user),
        params={**WINDOW, "slim": slim},
    )
    assert _visits(sent) == COMMUNITIES
    assert _standings(sent) == COMMUNITIES
    # The communities and their names in one read; the request's own account
    # and the visits' accounts in one each.
    assert sum("FROM guild_memberships JOIN guilds" in s for s in sent) == 1
    assert not any(s.startswith("SELECT guilds.id, guilds.name") for s in sent)
    assert _account_reads(sent) == 2
    # Nothing a plug-in shows is on these rows, so no install is read.
    assert not any("FROM guild_plugins" in s.split(" WHERE ")[0] for s in sent)
    # A value's definition comes with the value rather than in a read of its
    # own: what is left naming the table is the plug-in values' own read.
    assert sum(s.startswith("SELECT properties") for s in sent) == (
        0 if slim else 2 * COMMUNITIES
    )
    assert (
        any(s.startswith(("SELECT tags", "SELECT task_assignees")) for s in sent)
        != slim
    )
    # 145 for four communities before (2026-12-04); 66 and 39 for three
    # before the lookup came with the list (2026-12-14); 57 while tags came
    # with the links, before they had a table of their own (2026-12-24).
    assert len(sent) <= ceiling, "\n".join(sent)


async def test_the_stats_read_the_tasks_once_in_each_community(
    client: AsyncClient, session: AsyncSession
) -> None:
    """Every figure comes from one read of the reader's tasks in each
    community, and the communities' names from the list of them."""
    user = await _member_of_three(session)
    sent = await _sent(client, "/api/v1/me/stats", get_auth_headers(user))
    assert _visits(sent) == COMMUNITIES
    assert sum(s.startswith("SELECT tasks.created_at") for s in sent) == COMMUNITIES
    assert not any(s.startswith("SELECT guilds.name") for s in sent)
    # 117 for three communities before (2026-12-14), and 24 before the lookup
    # came with the list.
    assert len(sent) <= 6 + 3 * COMMUNITIES, "\n".join(sent)


@pytest.mark.parametrize("slim", [False, True])
async def test_the_calendar_reads_the_tasks_the_task_list_reads(
    client: AsyncClient,
    session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    slim: bool,
) -> None:
    """The calendar's one-visit task read answers with what ``/me/tasks``,
    fetching all, answers for the same window: the same rows in the same
    order, cut at the same place when the window holds more than a fetch,
    slim or not."""
    user = await _member_of_three(session)
    headers = get_auth_headers(user)
    window = [
        {"field": "due_date", "op": "gte", "value": WINDOW["start_after"]},
        {"field": "due_date", "op": "lte", "value": WINDOW["start_before"]},
    ]
    for fetch_all in (query_module.FETCH_ALL_WINDOW, 5, 3):
        monkeypatch.setattr(query_module, "FETCH_ALL_WINDOW", fetch_all)
        calendar = await client.get(
            "/api/v1/me/calendar-entries",
            headers=headers,
            params={**WINDOW, "include_events": "false", "slim": slim},
        )
        listed = await client.get(
            "/api/v1/me/tasks",
            headers=headers,
            params={"page_size": 0, "conditions": json.dumps(window), "slim": slim},
        )
        assert calendar.status_code == 200, calendar.text
        assert listed.status_code == 200, listed.text
        on_calendar = calendar.json()["tasks"]
        assert len(on_calendar) == min(fetch_all, 4 * COMMUNITIES)
        assert on_calendar == listed.json()["items"]


async def test_a_tool_list_counts_where_it_orders(
    client: AsyncClient, session: AsyncSession
) -> None:
    """Each community's count comes back beside the keys it orders, not from a
    statement of its own."""
    user = await _member_of_three(session)
    sent = await _sent(client, "/api/v1/me/projects", get_auth_headers(user))
    assert COMMUNITIES < _visits(sent) <= 2 * COMMUNITIES
    assert not any(s.startswith("SELECT count(projects.id)") for s in sent)
    # 66 with a count statement in each community (2026-12-04), 63 before
    # the lookup came with the list (2026-12-14).
    assert len(sent) <= 45, "\n".join(sent)


async def test_the_calendars_list_enters_each_community_once(
    client: AsyncClient, session: AsyncSession
) -> None:
    """The panel's list is read whole, so each community's calendars are
    loaded where they are ordered and counted."""
    user = await _member_of_three(session)
    sent = await _sent(client, "/api/v1/me/calendars", get_auth_headers(user))
    assert _visits(sent) == COMMUNITIES
    assert _account_reads(sent) == 2
    # The order, the cut and the count are one statement.
    assert not any(s.startswith("SELECT count(calendars.id)") for s in sent)
    # 76 for four communities before (2026-12-04), 39 for three before the
    # lookup came with the list (2026-12-14).
    assert len(sent) <= 6 + 7 * COMMUNITIES, "\n".join(sent)


async def test_the_calendars_list_is_the_same_page_read_either_way(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Loading the calendars on the visit that orders them gives the page the
    two passes give."""
    user = await _member_of_three(session)
    headers = get_auth_headers(user)
    for params in ({}, {"sort": "-updated_at", "page_size": 2}):
        whole = await client.get("/api/v1/me/calendars", headers=headers, params=params)
        spec = me_tools.MY_TOOL_LISTS[Tool.calendar]
        with monkeypatch.context() as patched:
            patched.setitem(
                me_tools.MY_TOOL_LISTS, Tool.calendar, replace(spec, whole=False)
            )
            paged = await client.get(
                "/api/v1/me/calendars", headers=headers, params=params
            )
        assert whole.status_code == 200, whole.text
        assert paged.status_code == 200, paged.text
        assert whole.json() == paged.json()


@pytest.mark.parametrize(
    ("page_size", "slim", "ceiling"),
    [(1, False, 24), (20, False, 42), (1, True, 18), (20, True, 24)],
)
async def test_the_task_list_reads_the_accounts_once(
    client: AsyncClient,
    session: AsyncSession,
    page_size: int,
    slim: bool,
    ceiling: int,
) -> None:
    """A page across communities orders on one visit to each and loads on a
    second to those it draws from; one reading of the accounts serves both.
    Slim, the second visit reads the rows alone."""
    user = await _member_of_three(session)
    sent = await _sent(
        client,
        "/api/v1/me/tasks",
        get_auth_headers(user),
        params={"page_size": page_size, "slim": slim},
    )
    assert COMMUNITIES < _visits(sent) <= 2 * COMMUNITIES
    assert _account_reads(sent) == 2
    assert not any(s.startswith("SELECT guilds.id, guilds.name") for s in sent)
    # The status rides on the task's own row.
    assert not any(s.startswith("SELECT task_statuses") for s in sent)
    beside = (
        "SELECT task_assignees",
        "SELECT tags",
        "SELECT properties",
        "SELECT property_values",
    )
    assert any(s.startswith(beside) for s in sent) != slim
    # 89 for four communities and a page of twenty before (2026-12-04); 37,
    # 57, 28 and 36 before the lookup came with the list (2026-12-14); 23 and
    # 39 while tags came with the links, before they had a table of their own
    # (2026-12-24).
    assert len(sent) <= ceiling, "\n".join(sent)


async def test_the_account_reads_the_rules_once(
    client: AsyncClient, session: AsyncSession
) -> None:
    """``/me`` asks three questions of the deployment's rules, and reads the
    table once to answer them."""
    user = await create_user(session, email="rules-once@example.com")
    sent = await _sent(client, "/api/v1/me", get_auth_headers(user))
    assert sum(s.startswith("SELECT platform_rules.key") for s in sent) == 1
