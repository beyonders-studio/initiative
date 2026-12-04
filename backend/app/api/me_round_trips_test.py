"""What a cross-community ``/me`` read spends, in statements.

On a database that plans every statement under its policies, a request costs
what it sends, and a ``/me`` view sends its reads once per community it draws
from: entering one is a lookup, a routing and the reader's standing before the
first read. These hold the counts that matter, each where it was measured:

- a property value is read with its definition, and no install is read for
  rows no plug-in has a value on;
- the task list enters each community at most twice — once to order, once to
  load the page — and reads the accounts once for both;

Counted on the request's own logins only, so the fixtures' superuser setup is
left out, and from the second of two identical requests, so the process's own
first-use reads are too. A total is held as a ceiling: a change that lowers it
lowers the ceiling with it.
"""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from httpx2 import AsyncClient
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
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
COMMUNITIES = 3

#: The request path's logins.
_REQUEST_LOGINS = ("app_user", "app_admin")


@contextmanager
def _statements() -> Generator[list[str]]:
    """Every statement the request path sends while the block runs."""
    seen: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany) -> None:
        if conn.engine.url.username in _REQUEST_LOGINS:
            seen.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(Engine, "before_cursor_execute", record)


async def _sent(client: AsyncClient, url: str, headers: dict, **kw) -> list[str]:
    """The statements the second of two identical requests sends."""
    first = await client.get(url, headers=headers, **kw)
    assert first.status_code == 200, first.text
    with _statements() as sent:
        again = await client.get(url, headers=headers, **kw)
        assert again.status_code == 200, again.text
    return sent


def _visits(sent: list[str]) -> int:
    """How many times a community was entered: each entry opens its own
    read-only transaction."""
    return sum(stmt == "SET TRANSACTION READ ONLY" for stmt in sent)


def _account_reads(sent: list[str]) -> int:
    return sum(stmt.startswith("SELECT users.id, users.username") for stmt in sent)


async def _member_of_three(session: AsyncSession):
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
):
    """A task's property values come with their definitions joined onto them,
    and the plug-ins' installs are read only when a plug-in has a value there:
    a list of tasks with plain properties reads neither again."""
    user = await _member_of_three(session)
    guild = await create_guild(session, name="Round trips, with a property")
    await create_guild_membership(
        session, user=user, guild=guild, role=CommunityRole.member
    )
    initiative = await create_initiative(session, guild, user)
    stage = await create_property_definition(session, initiative, name="Stage")
    project = await create_project(session, initiative, user)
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
    assert sum(s.startswith("SELECT metadata_definitions") for s in sent) == (
        COMMUNITIES + 1
    )


@pytest.mark.parametrize(("page_size", "ceiling"), [(1, 37), (20, 57)])
async def test_the_task_list_reads_the_accounts_once(
    client: AsyncClient, session: AsyncSession, page_size: int, ceiling: int
):
    """A page across communities orders on one visit to each and loads on a
    second to those it draws from; one reading of the accounts serves both."""
    user = await _member_of_three(session)
    sent = await _sent(
        client,
        "/api/v1/me/tasks",
        get_auth_headers(user),
        params={"page_size": page_size},
    )
    assert COMMUNITIES < _visits(sent) <= 2 * COMMUNITIES
    assert _account_reads(sent) == 2
    assert not any(s.startswith("SELECT guilds.id, guilds.name") for s in sent)
    # The status rides on the task's own row.
    assert not any(s.startswith("SELECT task_statuses") for s in sent)
    # 89 for four communities and a page of twenty before (2026-12-04).
    assert len(sent) <= ceiling, "\n".join(sent)
