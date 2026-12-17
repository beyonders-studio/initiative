"""What each kind says about still being in the way.

:data:`~app.db.blocking.OPEN_WHEN` is a set of judgement calls, so these pin the
calls themselves rather than the mechanism: a recurring event never blocks
however it is dated, a counter with no target has no finish line to reach, and a
kind nobody wrote a rule for says nothing at all rather than saying "no".

The registry names columns as strings, which is the only way a table-keyed
registry can name them. The unit half is what fails on a rename instead of a
request failing at runtime.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from httpx2 import AsyncClient
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.relationships import RelationshipType
from app.core.search import SearchEntityType
from app.core.tool_set import BUILTIN_TOOLS
from app.db.blocking import OPEN_FOR, OPEN_WHEN, UNSTARTED_WHEN, open_expr
from app.db.plugin_tools import DECLARED
from app.db.reference_targets import resolve_many
from app.models.platform.guild import CommunityRole
from app.models.tenant.task import TaskStatusCategory
from app.testing import add_counter, install_tool_plugin
from app.testing.factories import (
    create_calendar,
    create_calendar_event,
    create_file,
    create_project,
    create_task,
)
from app.testing.schema_harness import route_session_to_guild

# ---------------------------------------------------------------------------
# The registry itself
# ---------------------------------------------------------------------------


def test_every_rule_names_columns_that_exist_and_an_edge_may_reach_it():
    """Building the expression is the check: a renamed column raises here. A
    rule for a kind no relationship can reach would never be consulted. A
    kind with no rule has no opinion: NULL, not false — "this never finishes"
    is not the same claim as "this is finished", and only one of them should
    keep a blocker off a count."""
    tables = {
        key.split(".")[-1]: table for key, table in SQLModel.metadata.tables.items()
    }
    for rules, start in ((OPEN_WHEN, False), (OPEN_FOR, False), (UNSTARTED_WHEN, True)):
        for table_name in rules:
            assert table_name in tables, f"{table_name} is not a table"
            assert open_expr(tables[table_name], start=start) is not None
            kind = BUILTIN_TOOLS.table_kinds[table_name]
            assert kind in BUILTIN_TOOLS.endpoint_codes, kind
    assert "files" not in OPEN_WHEN
    assert open_expr(tables["files"]).compile().string == "NULL"


def _declared_item(open_while: dict[str, Any]) -> sa.Table:
    """An item table of a tool plug-in, as ``app.db.plugin_tools`` builds one:
    a column per declared field, its kind in the column's ``info``."""
    return sa.Table(
        "p_uid_item",
        sa.MetaData(),
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("count", sa.Numeric, info={"field": "counter"}),
        sa.Column("max", sa.Numeric, info={"field": "number"}),
        sa.Column("done", sa.Boolean, info={"field": "checkbox"}),
        sa.Column("stage", sa.Text, info={"field": "select"}),
        sa.Column("due", sa.Date, info={"field": "date"}),
        sa.Column("ends", sa.DateTime(timezone=True), info={"field": "datetime"}),
        info={DECLARED: {"key": "item", "open_while": open_while}},
    )


def test_a_declared_open_while_reads_as_its_condition():
    """A tool plug-in's item says when it is still outstanding, one condition
    on one field, and every value it compares with is a bound parameter. An
    item that declares nothing has no opinion."""
    wrong = []
    for open_while, sql, params in [
        ({"field": "count", "below": {"field": "max"}}, "count < max", {}),
        (
            {"field": "count", "at_least": 5},
            "count >= :count_1",
            {"count_1": 5},
        ),
        ({"field": "max", "not_equals": 0}, "max != :max_1", {"max_1": 0}),
        ({"field": "done", "is": False}, "done IS NOT true", {}),
        ({"field": "done", "is": True}, "done IS true", {}),
        (
            {"field": "stage", "in": ["todo", "doing"]},
            "stage IN (:stage_1_1, :stage_1_2)",
            {"stage_1_1": "todo", "stage_1_2": "doing"},
        ),
        ({"field": "due", "not_passed": True}, "due >= CURRENT_DATE", {}),
        ({"field": "ends", "not_passed": True}, "ends > now()", {}),
    ]:
        compiled = open_expr(_declared_item(open_while)).compile(
            compile_kwargs={"render_postcompile": True}
        )
        got = (compiled.string.replace("p_uid_item.", ""), compiled.params)
        if got != (sql, params):
            wrong.append((open_while, got))
    assert not wrong, wrong

    table = _declared_item({})
    table.info[DECLARED].pop("open_while")
    assert open_expr(table).compile().string == "NULL"


# ---------------------------------------------------------------------------
# What the wire actually carries
# ---------------------------------------------------------------------------


async def _is_open(
    session: AsyncSession, kind: SearchEntityType, entity_id: int, user_id: int
):
    """What the resolver reports, which is what ``RelatedEnd.is_open`` carries:
    for what waits on it to finish, and for what waits on it to start."""
    return tuple(
        [
            (
                await resolve_many(
                    session, kind, [entity_id], user_id=user_id, start=start
                )
            )[entity_id].is_open
            for start in (False, True)
        ]
    )


async def test_what_each_built_in_kind_says_about_being_in_the_way(
    session: AsyncSession, acting_user
):
    """A task is open until it is done. An event blocks until it has passed;
    a recurring one has no last occurrence for an end date to be the end of,
    so it has no opinion — NULL rather than "finished", so a surface that dims
    a dealt-with blocker does not strike through an event that recurs
    forever. A project is open until every task in it is done; an empty one
    has not finished ("all of them are done" is vacuously true of no tasks),
    and an archived task neither holds it open nor closes it. Nothing on a
    file says when it stops holding something up.

    What waits on one to start is held up for less long: until the task is in
    progress, the event begins, or any task of the project's has started."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    todo = await create_task(
        session, a.project, status_category=TaskStatusCategory.todo
    )
    review = await create_task(
        session, a.project, status_category=TaskStatusCategory.in_progress
    )
    finished = await create_project(session, a.initiative, a.user)
    done = await create_task(session, finished, status_category=TaskStatusCategory.done)
    await create_task(session, finished, status_category=TaskStatusCategory.done)
    empty = await create_project(session, a.initiative, a.user)
    planned = await create_project(session, a.initiative, a.user)
    await create_task(session, planned, status_category=TaskStatusCategory.backlog)
    shelving = await create_project(session, a.initiative, a.user)
    shelved_done = await create_task(
        session, shelving, status_category=TaskStatusCategory.done
    )
    shelved = await create_task(
        session, shelving, status_category=TaskStatusCategory.todo
    )
    calendar = await create_calendar(session, a.initiative, a.user)
    now = datetime.now(UTC)
    upcoming = await create_calendar_event(
        session,
        calendar,
        a.user,
        start_at=now + timedelta(hours=1),
        end_at=now + timedelta(hours=2),
    )
    under_way = await create_calendar_event(
        session,
        calendar,
        a.user,
        start_at=now - timedelta(hours=1),
        end_at=now + timedelta(hours=1),
    )
    past = await create_calendar_event(
        session,
        calendar,
        a.user,
        start_at=now - timedelta(hours=2),
        end_at=now - timedelta(hours=1),
    )
    recurring = await create_calendar_event(
        session,
        calendar,
        a.user,
        start_at=now + timedelta(hours=1),
        end_at=now + timedelta(hours=2),
        recurrence="FREQ=WEEKLY",
    )
    doc = await create_file(session, a.initiative, a.user)

    await route_session_to_guild(session, a.guild.id)
    shelved.archived_at = datetime.now(UTC)
    session.add(shelved)
    await session.commit()
    assert shelved_done.completed_at is not None

    wrong = []
    for kind, entity_id, is_open in [
        (SearchEntityType.task, todo.id, (True, True)),
        (SearchEntityType.task, review.id, (True, False)),
        (SearchEntityType.task, done.id, (False, False)),
        (SearchEntityType.calendar_event, upcoming.id, (True, True)),
        (SearchEntityType.calendar_event, under_way.id, (True, False)),
        (SearchEntityType.calendar_event, past.id, (False, False)),
        (SearchEntityType.calendar_event, recurring.id, (None, None)),
        (SearchEntityType.project, a.project.id, (True, False)),
        (SearchEntityType.project, finished.id, (False, False)),
        (SearchEntityType.project, empty.id, (True, True)),
        (SearchEntityType.project, planned.id, (True, True)),
        (SearchEntityType.project, shelving.id, (False, False)),
        (SearchEntityType.file, doc.id, (None, None)),
    ]:
        got = await _is_open(session, kind, entity_id, a.user.id)
        if got != is_open:
            wrong.append((kind, entity_id, got))
    assert not wrong, wrong


async def test_a_tool_plugins_item_blocks_while_its_declaration_holds(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Counters declares a counter open while its count is below its maximum,
    so a task depending on one is held up until the count reaches it."""
    seat = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    await install_tool_plugin(client, session, seat)
    tools, _group, counter = await add_counter(
        session, seat.guild.id, seat.initiative.id, count=3, max=5
    )
    (tool,) = tools.installed
    item = tool.items[0]
    item_kind = tools.table_kinds[item.name]
    task = await create_task(session, seat.project)
    response = await client.post(
        seat.g("/relationships"),
        headers=seat.headers,
        json={
            "source": {"type": "task", "id": task.id},
            "relationship_type": RelationshipType.depends_on.value,
            "target": {"type": item_kind, "id": counter},
        },
    )
    assert response.status_code == 201, response.text

    response = await client.get(seat.g(f"/tasks/{task.id}"), headers=seat.headers)
    assert response.json()["blocked_by_open_count"] == 1, response.text

    await route_session_to_guild(session, seat.guild.id)
    await session.exec(sa.update(item).where(item.c.id == counter).values(count=5))
    await session.commit()
    response = await client.get(seat.g(f"/tasks/{task.id}"), headers=seat.headers)
    assert response.json()["blocked_by_open_count"] == 0, response.text
    links = await client.get(
        seat.g("/relationships"),
        headers=seat.headers,
        params={"entity": f"task:{task.id}"},
    )
    assert [link["other"]["is_open"] for link in links.json()["items"]] == [False]
