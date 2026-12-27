"""What a community costs the database, held where it was measured.

Each check is a count or a size Postgres reports, not a time, so it says the
same thing on every run. They are deselected by default and run nightly on the
PostgreSQL the example deployment ships (``pytest -m budget``): a schema's
memory differs between major versions. When a change lowers a number, lower
its budget with it.
"""

import json
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import asyncpg
import pytest
from httpx2 import AsyncClient
from sqlalchemy import event, func, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Connection, Engine
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import establish_guild_access
from app.db.authorization import GUILD_FUNCTION_SIGNATURES, READ_FUNCTIONS
from app.db.request_context import SystemGuild
from app.db.schema_provisioning import guild_role_name, guild_schema_name
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityRole
from app.models.platform.notification import NotificationType
from app.models.tenant.comment import Comment, in_thread, said_on
from app.models.tenant.property import PropertyType
from app.models.tenant.task import Task
from app.schemas.query import FilterOp
from app.services.platform import user_notifications
from app.services.tenant import activity_feed, task_queries
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service
from app.testing import (
    create_calendar,
    create_calendar_event,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_project,
    create_tag,
    create_task,
    create_user,
    get_auth_headers,
    install_tool_plugin,
    route_session_to_guild,
)
from conftest import TEST_DATABASE_URL

pytestmark = pytest.mark.budget

#: Parsed policies, per community, per database connection that has served it.
#: Postgres keeps them until the table changes, so a pooled connection holds one
#: of these for every community it has served. 5.77 MB on 2026-11-20, 232 KB of
#: it the test tool plug-in's two tables; 5.83 MB on 2026-11-29, with 16 KB for
#: ``revisions``, the least a table's policies take, and 8 KB more for a body's
#: save writing its history there on the system engine. 6.39 MB on 2026-12-01,
#: with the forms tool: 432 KB of it its three tables. 6.50 MB on 2026-12-04:
#: 64 KB for ``initiative_pins``, and 48 KB for a content grant reading the
#: trash.
POLICY_MEMORY_PER_COMMUNITY = 6_656 * 1024

#: The same for one table. 272 KB (``property_values``, ``task_assignees``) on
#: 2026-12-01; 264 KB (``property_values``) on 2026-12-04.
POLICY_MEMORY_PER_TABLE = 272 * 1024

_POLICY_MEMORY = (
    "SELECT ident, total_bytes FROM pg_backend_memory_contexts "
    "WHERE name = 'row security descriptor'"
)


async def test_a_communitys_policies_fit_their_memory(
    client, session: AsyncSession, acting_user
):
    """Counted with a tool plug-in installed, whose tables are the
    community's too."""
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    await install_tool_plugin(client, session, seat)
    schema = guild_schema_name(seat.guild.id)

    # A connection of its own, so nothing another test loaded is counted.
    conn = await asyncpg.connect(TEST_DATABASE_URL.replace("+asyncpg", "", 1))
    try:
        tables = await conn.fetch(
            "SELECT c.relname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = $1 AND c.relkind IN ('r', 'p')",
            schema,
        )
        for (table,) in tables:
            await conn.execute(f'SELECT 1 FROM "{schema}"."{table}" LIMIT 0')
        loaded = await conn.fetch(_POLICY_MEMORY)
    finally:
        await conn.close()

    total = sum(row["total_bytes"] for row in loaded)
    assert total <= POLICY_MEMORY_PER_COMMUNITY, (
        f"a community's policies take {total / 1048576:.2f} MB per connection, "
        f"over {POLICY_MEMORY_PER_COMMUNITY / 1048576:.2f} MB"
    )
    heaviest = max(loaded, key=lambda row: row["total_bytes"])
    assert heaviest["total_bytes"] <= POLICY_MEMORY_PER_TABLE, (
        f"{heaviest['ident']}'s policies take {heaviest['total_bytes'] // 1024} KB, "
        f"over {POLICY_MEMORY_PER_TABLE // 1024} KB"
    )


async def test_each_community_keeps_its_own_plans(session: AsyncSession):
    """A statement read in one community, then another, then the first again,
    is prepared once for each community's role and planned once, generically,
    for every reader there: going back to a community plans nothing."""
    one, two = await create_guild(session), await create_guild(session)
    await session.commit()
    read = select(Task.id).where(Task.title == "Nobody's")
    for guild in (one, two, one, two, one):
        await set_rls_context(session, SystemGuild(guild_id=guild.id))
        await session.exec(read)
        await session.commit()

    # The text looked for is a parameter: this query is prepared too, under a
    # community's name, and would find itself.
    rows = await session.exec(
        text(
            "SELECT statement, generic_plans, custom_plans FROM pg_prepared_statements"
            " WHERE statement LIKE :read"
        ),
        params={"read": "%tasks.title = $1%"},
    )
    plans = {
        statement.split(" */", 1)[0].removeprefix("/* "): (generic, custom)
        for statement, generic, custom in rows
    }
    assert plans == {
        guild_role_name(one.id): (3, 0),
        guild_role_name(two.id): (2, 0),
    }


async def test_the_gates_that_read_the_standing_keep_their_plans(
    session: AsyncSession,
):
    """A ``LANGUAGE sql`` function that is not inlined is planned again on every
    query that calls it; a ``plpgsql`` one keeps its plan for the session."""
    guild = await create_guild(session)
    await session.commit()
    schema = guild_schema_name(guild.id)
    gates = [
        f"{schema}.{name}{args}"
        for name, args in GUILD_FUNCTION_SIGNATURES.items()
        if name == "current_standing"
        or name in dict(READ_FUNCTIONS)
        or "public.standing" in args
    ]

    languages = dict(
        (
            await session.exec(
                text(
                    "SELECT p.oid::regprocedure::text, l.lanname "
                    "FROM pg_proc p JOIN pg_language l ON l.oid = p.prolang "
                    "WHERE p.oid = ANY(CAST(:gates AS regprocedure[]))"
                ).bindparams(gates=gates)
            )
        ).all()
    )

    assert len(languages) == len(gates)
    assert {name: lang for name, lang in languages.items() if lang != "plpgsql"} == {}


async def test_the_standing_is_read_once_a_statement(session: AsyncSession):
    """Every gate is passed ``(SELECT current_standing())`` and every other
    policy reads a field as ``(SELECT standing_<field>())``, which Postgres
    runs once for the statement. Called bare, either would run once a row.
    Projects are read through the gates, initiatives through the fields."""
    owner = await create_user(session)
    guild = await create_guild(session, creator=owner)
    rows = 12
    for _ in range(rows):
        await create_project(
            session, await create_initiative(session, guild, owner), owner
        )
    await session.commit()
    schema = guild_schema_name(guild.id)

    for statement in (
        "SET LOCAL track_functions = 'pl'",
        f'SET LOCAL ROLE "{guild_role_name(guild.id)}"',
    ):
        await session.exec(text(statement))
    for table in ("projects", "initiatives"):
        await session.exec(text(f'SELECT count(*) FROM "{schema}".{table}'))
    await session.exec(text("RESET ROLE"))
    calls = dict(
        (
            await session.exec(
                text(
                    "SELECT p.proname, pg_stat_get_xact_function_calls(p.oid)"
                    " FROM pg_proc p WHERE p.pronamespace = CAST(:s AS regnamespace)"
                    " AND p.proname = ANY(:names)"
                ).bindparams(
                    s=schema,
                    names=["current_standing", *dict(READ_FUNCTIONS)],
                )
            )
        ).all()
    )
    await session.rollback()

    ran = {name: n for name, n in calls.items() if n}
    assert "current_standing" in ran and set(ran) - {"current_standing"}, ran
    assert all(n < rows for n in ran.values()), f"reading {rows} projects ran {ran}"


#: Plan nodes a property value's change capture plans for every value an
#: update writes: its trigger's lookups, which ``EXECUTE`` plans again each
#: time. 330 on 2026-11-30; 366 on 2026-12-04, when the trash's read policy
#: let a content grant in, two more sub-selects in each table's read.
CAPTURE_NODES_PER_VALUE = 370

#: The arguments of ``capture_change`` that are expressions over the row, as
#: ``event_capture.CAPTURE_FUNCTION_SQL`` lists them.
_CAPTURE_EXPRESSIONS = (0, 2, 6, 7, 8, 10, 13)
#: The one an update asks of the old row and of the new.
_CAPTURE_QUIET = 8


def _nodes(plan: dict) -> int:
    return 1 + sum(_nodes(child) for child in plan.get("Plans", []))


async def test_a_values_capture_plans_little_per_value(session: AsyncSession):
    """What a value's change capture reads it reads through ``plpgsql``
    functions, which keep their plans, so each value written plans a few
    lookups rather than every policy they reach."""
    guild = await create_guild(session)
    await session.commit()
    schema = guild_schema_name(guild.id)
    (raw,) = (
        await session.exec(
            text(
                "SELECT t.tgargs FROM pg_trigger t"
                " JOIN pg_class c ON c.oid = t.tgrelid"
                " WHERE c.relnamespace = CAST(:s AS regnamespace)"
                " AND t.tgname = 'capture_property_values'"
            ).bindparams(s=schema)
        )
    ).one()
    args = bytes(raw).decode().split("\0")

    for statement in (
        f'SET LOCAL search_path = "{schema}", public',
        f'SET LOCAL ROLE "{guild_role_name(guild.id)}"',
        "SET LOCAL plan_cache_mode = force_generic_plan",
    ):
        await session.exec(text(statement))
    conn = await session.connection()
    planned = {}
    for position in _CAPTURE_EXPRESSIONS:
        if not args[position]:
            continue
        await conn.exec_driver_sql(
            "PREPARE capture_arg(property_values, text)"
            f" AS SELECT ({args[position]})::text"
        )
        (plan,) = (
            await conn.exec_driver_sql(
                "EXPLAIN (FORMAT JSON) EXECUTE capture_arg(NULL, NULL)"
            )
        ).one()
        await conn.exec_driver_sql("DEALLOCATE capture_arg")
        plan = plan if isinstance(plan, list) else json.loads(plan)
        planned[position] = _nodes(plan[0]["Plan"])
    await session.rollback()

    total = sum(planned.values()) + planned.get(_CAPTURE_QUIET, 0)
    assert total <= CAPTURE_NODES_PER_VALUE, (
        f"a value's capture plans {total} nodes per value updated ({planned}), "
        f"over {CAPTURE_NODES_PER_VALUE}"
    )


#: Plan nodes one read of a community's table plans: the table, its policies,
#: and whatever those read under their own. A policy that reads a table of
#: every kind (a view over them, an ``EXISTS`` per kind) plans the whole tool
#: set into each statement that reads its table, once for each time it reads
#: it. The edge table's read planned 730 until 2026-12-03, when it asked the
#: presence view through a function (``app.db.presence``): a count over the
#: fifteen kinds a tag can be on read it fifteen times, and two of those
#: counts at once took more memory to plan than prod's database had. 171
#: (``search_entries``) on 2026-12-03; 115 on 2026-12-04, once a policy's legs
#: that ask nothing of the row read the standing in one sub-select: each read
#: of a standing field is an InitPlan of its own, which Postgres never shares.
TABLE_READ_NODES = 120

#: The tables a read of still plans more, by what it planned. A value's read
#: asks of the thing it is on with an ``EXISTS`` per kind, inline on purpose
#: (``app.db.initiative_rls._entity_readable``), and reads its definition
#: twice, each with that table's own policies: 741 on 2026-12-03, 471 on
#: 2026-12-04; 474 on 2026-12-07, with the three sub-selects of the AI leg
#: (``Legs.ai_reaches``) in the initiative tables it reads. A tag's read asks
#: whether one thing the reader can read carries it, an ``EXISTS`` into
#: ``tag_values`` with that table's own policies (``guild_ddl._tags_seen``):
#: 130 on 2026-12-24.
TABLE_READ_NODES_OVER = {"property_values": 475, "tags": 130}

#: Plan nodes one read of the edge table plans: 20 while every end was a
#: function call; 40 on 2026-12-17, once an end that is a task, an event or a
#: project is read from its own table, which reads the standing once for the
#: statement where the call read it for every end.
LINK_READ_NODES = 40

#: What a link read keeps of its plan, in KB: the policies of the tables its
#: ends are read from are planned into it, and a connection keeps it for as
#: long as it keeps the statement. The read a list makes of its tasks' links
#: (``task_queries._row_links``) kept 268 KB on 2026-12-17.
LINK_READ_PLAN_KB = 300

#: Plan nodes one read of the comments table plans: 5 while it asked
#: ``entity_access`` of every comment; 82 on 2026-12-18, once a comment on a
#: built-in kind is read through its subject's own table.
COMMENT_READ_NODES = 82

#: What a list's comment counts keep of their plan, in KB, as
#: :data:`LINK_READ_PLAN_KB`: 82 while each comment asked the call; 520 on
#: 2026-12-18, once each is read through its subject's own table.
COMMENT_COUNTS_PLAN_KB = 560


async def test_a_read_of_any_table_plans_little(session: AsyncSession):
    """Read once, as the community's member role, each table plans within
    :data:`TABLE_READ_NODES`, the edge table within :data:`LINK_READ_NODES`
    and the comments table within :data:`COMMENT_READ_NODES`."""
    guild = await create_guild(session)
    await session.commit()
    schema = guild_schema_name(guild.id)
    for statement in (
        f'SET LOCAL search_path = "{schema}", public',
        f'SET LOCAL ROLE "{guild_role_name(guild.id)}"',
    ):
        await session.exec(text(statement))
    tables = (
        await session.exec(
            text(
                "SELECT c.relname FROM pg_class c"
                " WHERE c.relnamespace = CAST(:s AS regnamespace)"
                " AND c.relkind IN ('r', 'p')"
                " AND has_table_privilege(c.oid, 'SELECT') ORDER BY c.relname"
            ).bindparams(s=schema)
        )
    ).all()
    planned = {}
    for (table,) in tables:
        (plan,) = (
            await session.exec(
                text(f'EXPLAIN (FORMAT JSON) SELECT count(*) FROM "{schema}"."{table}"')
            )
        ).one()
        plan = plan if isinstance(plan, list) else json.loads(plan)
        planned[table] = _nodes(plan[0]["Plan"])
    await session.rollback()

    assert planned["relationships"] <= LINK_READ_NODES, planned["relationships"]
    assert planned["comments"] <= COMMENT_READ_NODES, planned["comments"]
    over = {
        table: nodes
        for table, nodes in planned.items()
        if nodes > TABLE_READ_NODES_OVER.get(table, TABLE_READ_NODES)
    }
    assert not over, f"one read of each plans {over} nodes, over {TABLE_READ_NODES}"


@pytest.mark.parametrize(
    ("read", "ceiling"),
    [
        (lambda: task_queries._row_links([1]), LINK_READ_PLAN_KB),
        (
            lambda: select(Task.id, task_queries._comment_count_expression()).where(
                Task.id.in_([1])
            ),
            COMMENT_COUNTS_PLAN_KB,
        ),
    ],
    ids=["links", "comment counts"],
)
async def test_a_list_read_keeps_a_small_plan(session: AsyncSession, read, ceiling):
    """What a list reads of its tasks' links and comments, each planned as the
    community's member role plans it, keeps no more than its ceiling."""
    guild = await create_guild(session)
    await session.commit()
    schema = guild_schema_name(guild.id)
    sql = str(
        read().compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    for statement in (
        f'SET LOCAL search_path = "{schema}", public',
        f'SET LOCAL ROLE "{guild_role_name(guild.id)}"',
        "SET LOCAL plan_cache_mode = force_generic_plan",
        f"PREPARE kept AS {sql}",
        "EXPLAIN EXECUTE kept",
        "RESET ROLE",
    ):
        await session.exec(text(statement))
    kept = (
        await session.exec(
            text(
                "SELECT sum(total_bytes) / 1024 FROM pg_backend_memory_contexts"
                " WHERE name = 'CachedPlan' AND ident LIKE 'PREPARE kept AS %'"
            )
        )
    ).scalar()
    await session.exec(text("DEALLOCATE kept"))
    await session.rollback()
    assert kept is not None and kept <= ceiling, kept


def _rows_read(plan: dict, relation: str) -> int:
    """Rows a plan read from ``relation``, kept or filtered out, over every loop."""
    read = 0
    if plan.get("Relation Name") == relation:
        kept = plan.get("Actual Rows", 0) + plan.get("Rows Removed by Filter", 0)
        read += kept * plan.get("Actual Loops", 1)
    for child in plan.get("Plans", []):
        read += _rows_read(child, relation)
    return read


async def _many_tasks(session: AsyncSession, project, count: int) -> None:
    """``count`` tasks in ``project``, copied from one in a statement: a
    planner choosing between scans needs the volume a real community has."""
    seed = await create_task(session, project)
    columns = ", ".join(
        f'"{name}"'
        for (name,) in (
            await session.exec(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'tasks' "
                    "AND column_name <> 'id' AND is_generated = 'NEVER'"
                )
            )
        ).all()
    )
    await session.exec(
        text(
            f"INSERT INTO tasks ({columns}) SELECT {columns} FROM tasks, "
            "generate_series(2, :count) WHERE id = :seed"
        ).bindparams(count=count, seed=seed.id)
    )


async def test_a_property_filter_reads_only_the_listed_rows_values(
    acting_user, session: AsyncSession, role_session
):
    """Filtering one project's tasks by a tag's value reads the values on
    that project's tasks, not every value of the tag in the initiative. Each
    value read is a read the policy authorizes, so a filter that read them all
    would cost a small list as much as the largest one."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    small = await create_project(session, a.initiative, a.user)
    stage = await create_tag(
        session, a.guild, name="Stage", initiative=a.initiative, type=PropertyType.text
    )
    await route_session_to_guild(session, a.guild.id)
    await _many_tasks(session, a.project, 2000)
    await _many_tasks(session, small, 3)
    await session.exec(
        text(
            "INSERT INTO tag_values "
            "(entity_type, entity_id, tag_id, value_text, created_at, updated_at) "
            "SELECT 'task', id, :stage, 'live', now(), now() FROM tasks"
        ).bindparams(stage=stage.id)
    )
    await session.commit()
    await route_session_to_guild(session, a.guild.id)
    for table in ("tasks", "tag_values"):
        await session.exec(text(f"ANALYZE {table}"))
    await session.commit()

    member = await role_session("app_user")
    await establish_guild_access(member, a.user, a.guild.id)
    for op, value in ((FilterOp.eq, "live"), (FilterOp.is_null, True)):
        clause = properties_service.build_single_property_clause(
            "task", stage.id, op, value, stage, values=tags_service.TAG_VALUES
        )
        query = (
            select(func.count())
            .select_from(Task)
            .where(Task.project_id == small.id, clause)
        )
        sql = str(
            query.compile(
                dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
            )
        )
        (plan,) = (
            await member.exec(text(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}"))
        ).one()
        plan = plan if isinstance(plan, list) else json.loads(plan)
        read = _rows_read(plan[0]["Plan"], "tag_values")
        assert read <= 3, f"{op.value} on 3 tasks read {read} values"


async def test_a_list_reads_only_its_own_rows_edges(
    acting_user, session: AsyncSession, role_session
):
    """Sorting three tasks by tag, counting which carry none, or reading the
    links a list row reads reads those tasks' own tags and edges, not every
    one in the community. Each read is one the table's policies pass on, so a
    list that read them all would cost a small list as much as the busiest
    community. A tag read to sort or count by asks, as the tags' policy does,
    whether a thing the reader reads carries it: at most one more row each."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    small = await create_project(session, a.initiative, a.user)
    tag = await create_tag(session, a.guild)
    await route_session_to_guild(session, a.guild.id)
    await _many_tasks(session, a.project, 2000)
    await _many_tasks(session, small, 3)
    await session.exec(
        text(
            "INSERT INTO tag_values (entity_type, entity_id, tag_id, value_boolean, "
            "created_at, updated_at) "
            "SELECT 'task', id, :tag, true, now(), now() FROM tasks"
        ).bindparams(tag=tag.id)
    )
    await session.exec(
        text(
            "INSERT INTO relationships (source_type, source_id, relationship_type, "
            "target_type, target_id, provenance, created_at) "
            "SELECT 'task', id, 'references', 'project', :project, 'manual', now() "
            "FROM tasks"
        ).bindparams(project=a.project.id)
    )
    await session.commit()
    await route_session_to_guild(session, a.guild.id)
    for table in ("tasks", "tag_values", "relationships"):
        await session.exec(text(f"ANALYZE {table}"))
    on_small = Task.project_id == small.id
    small_ids = (await session.exec(select(Task.id).where(on_small))).scalars().all()
    await session.commit()

    member = await role_session("app_user")
    await establish_guild_access(member, a.user, a.guild.id)
    spec = tags_service.TAG_LINKS["task"]
    for name, relation, query, most in (
        (
            "sorting by tag",
            "tag_values",
            select(Task.id)
            .where(on_small)
            .order_by(tags_service.first_tag_name(spec, Task.id)),
            6,
        ),
        (
            "counting the untagged",
            "tag_values",
            select(func.count())
            .select_from(Task)
            .where(on_small, tags_service.untagged_clause(spec, Task.id)),
            6,
        ),
        (
            "reading their links",
            "relationships",
            task_queries._row_links(small_ids),
            3,
        ),
    ):
        sql = str(
            query.compile(
                dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
            )
        )
        (plan,) = (
            await member.exec(text(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}"))
        ).one()
        plan = plan if isinstance(plan, list) else json.loads(plan)
        read = _rows_read(plan[0]["Plan"], relation)
        assert read <= most, f"{name} on 3 tasks read {read} rows of {relation}"


async def test_a_list_and_a_thread_read_only_their_own_comments(
    acting_user, session: AsyncSession, role_session
):
    """A list's comment counts and a thread read the comments said on the
    listed rows, matched by their kind and id through the subject index, not
    every comment in the community. Each comment read is one the comment
    policy asks about, so a read that walked them all would cost a small list
    as much as the busiest community. Comments said on another kind of thing
    with the same ids are there too, so a read that matched the id alone
    would read them."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    small = await create_project(session, a.initiative, a.user)
    await route_session_to_guild(session, a.guild.id)
    await _many_tasks(session, a.project, 2000)
    await _many_tasks(session, small, 3)
    for kind in ("task", "project"):
        await session.exec(
            text(
                "INSERT INTO comments (subject_type, subject_id, content, audience,"
                " created_by, created_by_kind, created_at) "
                "SELECT :kind, id, 'Said', 'members', :author, 'member', now()"
                " FROM tasks"
            ).bindparams(kind=kind, author=a.user.id)
        )
    await session.commit()
    await route_session_to_guild(session, a.guild.id)
    for table in ("tasks", "comments"):
        await session.exec(text(f"ANALYZE {table}"))
    small_ids = list(
        (await session.exec(select(Task.id).where(Task.project_id == small.id)))
        .scalars()
        .all()
    )
    await session.commit()

    member = await role_session("app_user")
    await establish_guild_access(member, a.user, a.guild.id)
    for name, query in (
        (
            "a list's counts, with the rows",
            select(Task.id, task_queries._comment_count_expression()).where(
                Task.project_id == small.id
            ),
        ),
        (
            "a list's counts, for the page",
            select(Comment.subject_id, func.count(Comment.id))
            .where(said_on("task", small_ids), in_thread())
            .group_by(Comment.subject_id),
        ),
        (
            "a thread",
            select(Comment.id).where(said_on("task", small_ids[0]), in_thread()),
        ),
    ):
        sql = str(
            query.compile(
                dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
            )
        )
        (plan,) = (
            await member.exec(text(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}"))
        ).one()
        plan = plan if isinstance(plan, list) else json.loads(plan)
        read = _rows_read(plan[0]["Plan"], "comments")
        assert read <= 3, f"{name} on 3 tasks read {read} comments"


async def _changes(session: AsyncSession, task, actor_id: int, count: int) -> None:
    """``count`` more changes to ``task`` by ``actor_id``, copied from the one
    its creation logged, ten seconds apart."""
    await session.exec(
        text(
            "INSERT INTO event_outbox (txn_id, occurred_at, actor_user_id, "
            "initiative_id, resource_type, resource_id, action, changed, parents, "
            "dac_tool, dac_id) "
            "SELECT o.txn_id, now() - n * interval '10 seconds', :actor, "
            "o.initiative_id, o.resource_type, o.resource_id, 'updated', "
            "'{title}', o.parents, o.dac_tool, o.dac_id "
            "FROM event_outbox o, generate_series(1, :count) n "
            "WHERE o.resource_type = 'tasks' AND o.resource_id = :task "
            "AND o.action = 'created'"
        ).bindparams(actor=actor_id, count=count, task=task.id)
    )


def _scan_of(plan: dict, relation: str) -> dict:
    """The node of a plan that scans ``relation``."""
    if plan.get("Relation Name") == relation:
        return plan
    for child in plan.get("Plans", []):
        if found := _scan_of(child, relation):
            return found
    return {}


async def test_the_feed_asks_sharing_only_of_what_it_can_open(
    acting_user, session: AsyncSession, role_session
):
    """A reader who can open one project of a busy community: the week's
    changes elsewhere, in an initiative they are not in and in a project not
    shared with them, are passed over by a comparison of ids, which the scan
    makes before the sharing check. A feed that asked sharing of the week
    would cost a reader who can see little as much as one who can see it all."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    b = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=True, project=True
    )
    unshared = await create_project(session, a.initiative, b.user)
    seen = await create_task(session, a.project)
    elsewhere = await create_task(session, b.project)
    hidden = await create_task(session, unshared)
    seen_id = seen.id
    await route_session_to_guild(session, a.guild.id)
    for task, count in ((elsewhere, 20_000), (hidden, 20_000), (seen, 500)):
        await _changes(session, task, b.user.id, count)
    await session.commit()
    await route_session_to_guild(session, a.guild.id)
    await session.exec(text("ANALYZE event_outbox"))
    await session.commit()

    member = await role_session("app_user")
    await establish_guild_access(member, a.user, a.guild.id)
    tools = await activity_feed.readable_tools(member)
    statement, params = activity_feed.query(tools, reader_id=a.user.id)
    rows = (await member.exec(statement, params=params)).all()  # type: ignore[call-overload]
    explained = text(f"EXPLAIN (FORMAT JSON) {statement.text}").bindparams(
        *statement._bindparams.values()
    )
    (plan,) = (await member.exec(explained, params=params)).one()  # type: ignore[call-overload]
    plan = plan if isinstance(plan, list) else json.loads(plan)
    scan = _scan_of(plan[0]["Plan"], "event_outbox")
    condition = scan.get("Filter", "") + scan.get("Index Cond", "")

    assert [row.entity_id for row in rows] == [seen_id]
    assert "dac_id = ANY" in condition and "resource_access(" in condition, condition
    assert condition.index("dac_id = ANY") < condition.index("resource_access("), (
        "the scan asks sharing before it compares ids"
    )


#: The request path's logins, whose statements a request's count holds.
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


#: The communities the notifications list below reads titles in.
NOTIFIED_COMMUNITIES = 3

#: Statements the notifications list sends for a page whose lines name a task
#: and an event in each of three communities, each by its id and again as what
#: a comment or a change is on. 39 on 2026-12-07, when a title named both ways
#: was read twice in each community; 33 once it was read once.
NOTIFICATION_LIST_STATEMENTS = 33


async def test_the_notification_list_reads_a_table_once_a_community(
    client: AsyncClient, session: AsyncSession
) -> None:
    """A line names a task by its ``task_id`` and another names the same task
    as what a comment is on, by ``entity_type``; an event is named both ways
    too. A community's titles from one table are one statement however its
    lines name them, and every line still says what it is about. Counted from
    the second of two identical requests, so the process's first-use reads are
    left out."""
    user = await create_user(session)
    expected: dict[tuple[int | None, str], dict[str, str]] = {}
    for _ in range(NOTIFIED_COMMUNITIES):
        guild = await create_guild(session)
        await create_guild_membership(
            session, user=user, guild=guild, role=CommunityRole.member
        )
        initiative = await create_initiative(session, guild, user)
        project = await create_project(session, initiative, user)
        task = await create_task(session, project)
        calendar = await create_calendar(session, initiative, user)
        meeting = await create_calendar_event(session, calendar, user)
        place = {"community_id": guild.id, "initiative_id": initiative.id}
        lines = (
            (
                NotificationType.task_assignment,
                {"task_id": task.id, "project_id": project.id},
                {"task_title": task.title, "project_name": project.name},
            ),
            (
                NotificationType.mention,
                {
                    "mentioned_task_id": task.id,
                    "entity_type": "task",
                    "entity_id": task.id,
                },
                {"mentioned_task_title": task.title, "entity_name": task.title},
            ),
            (
                NotificationType.subscription_activity,
                {
                    "event_id": meeting.id,
                    "entity_type": "calendar_event",
                    "entity_id": meeting.id,
                },
                {"event_title": meeting.title, "entity_name": meeting.title},
            ),
        )
        for kind, data, titles in lines:
            written = await user_notifications.create_notification(
                session, user_id=user.id, notification_type=kind, data={**place, **data}
            )
            assert written is not None
            expected[(guild.id, kind.value)] = {
                **titles,
                "initiative_name": initiative.name,
            }
    await session.commit()
    headers = get_auth_headers(user)

    first = await client.get("/api/v1/notifications", headers=headers)
    assert first.status_code == 200, first.text
    with _statements() as sent:
        again = await client.get("/api/v1/notifications", headers=headers)
    assert again.status_code == 200, again.text

    said = {
        (line["data"]["community_id"], line["type"]): {
            key: line["data"].get(key)
            for key in expected[(line["data"]["community_id"], line["type"])]
        }
        for line in again.json()["notifications"]
    }
    assert said == expected
    for table in ("tasks", "calendar_events"):
        reads = sum(s.startswith(f"SELECT {table}.id, {table}.title") for s in sent)
        assert reads == NOTIFIED_COMMUNITIES, f"{table} read {reads} times"
    assert len(sent) <= NOTIFICATION_LIST_STATEMENTS, "\n".join(sent)
