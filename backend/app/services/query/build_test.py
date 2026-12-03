"""What a builder describes, and the statement it becomes.

A builder writes the parse tree rather than text, so quoting and spelling are
the deparser's. Each statement built here is checked to resolve as one
statement the surface runs.
"""

from __future__ import annotations

import pytest

from app.core.messages import QueryMessages
from app.schemas.query import FilterOp
from app.services.query import QueryError
from app.services.query.build import (
    Column,
    Condition,
    Group,
    QuerySpec,
    build,
)
from app.services.query.resolve import PluginCall, ResolvedQuery, SheetCall, resolve

COUNT = Column(field="*", aggregate="count", alias="n")


def build_and_resolve(spec: QuerySpec) -> tuple[str, ResolvedQuery]:
    """The statement, and proof that the surface will run it."""
    sql = build(spec)
    return sql, resolve(sql)


def refusal(spec: QuerySpec) -> str | None:
    """The code building *spec* is refused with, or None where it builds."""
    try:
        build(spec)
    except QueryError as error:
        return error.code
    return None


def where(*nodes) -> str:
    """The WHERE clause a count of tasks narrowed by *nodes* is written with."""
    sql = build(QuerySpec(dataset="tasks", columns=(COUNT,), where=nodes))
    return sql.split("FROM tasks", 1)[1].strip()


def test_columns_and_groupings_are_written_as_described():
    # A bare column is not aliased to itself.
    assert build(QuerySpec(dataset="tasks", columns=(Column(field="priority"),))) == (
        "SELECT priority FROM tasks"
    )

    # A date is rounded before it is grouped.
    sql, _ = build_and_resolve(
        QuerySpec(
            dataset="tasks",
            columns=(
                Column(field="completed_at", bucket="day", alias="day"),
                Column(field="*", aggregate="count", alias="done"),
            ),
            where=(Condition(field="completed_at", op=FilterOp.is_null, value=False),),
            group_by=("day",),
        )
    )
    assert "date_trunc('day', completed_at) AS day" in sql
    assert "completed_at IS NOT NULL" in sql

    # A grouped series is ordered by what it is grouped by, at every grain.
    for bucket in ("day", "week", "month", "quarter", "year"):
        sql, _ = build_and_resolve(
            QuerySpec(
                dataset="tasks",
                columns=(
                    Column(field="due_date", bucket=bucket),
                    Column(field="*", aggregate="count"),
                ),
                group_by=("due_date",),
            )
        )
        assert f"date_trunc('{bucket}', due_date) AS due_date" in sql, bucket
        assert "GROUP BY 1 ORDER BY 1 ASC" in sql, bucket

    # Two roundings of one date share its name, and both are grouped.
    sql, _ = build_and_resolve(
        QuerySpec(
            dataset="tasks",
            columns=(
                Column(field="due_date", bucket="month"),
                Column(field="due_date", bucket="day"),
                Column(field="*", aggregate="count"),
            ),
            group_by=("due_date",),
        )
    )
    assert "GROUP BY 1, 2 ORDER BY 1 ASC NULLS LAST, 2 ASC NULLS LAST" in sql

    # A count sharing a column's name is not grouped.
    sql, _ = build_and_resolve(
        QuerySpec(
            dataset="tasks",
            columns=(
                Column(field="priority", alias="bucket"),
                Column(field="*", aggregate="count", alias="bucket"),
            ),
            group_by=("bucket",),
        )
    )
    assert "GROUP BY 1 ORDER BY 1 ASC NULLS LAST" in sql

    sql, _ = build_and_resolve(
        QuerySpec(
            dataset="tasks",
            columns=(Column(field="project_id", aggregate="count_distinct"),),
        )
    )
    assert sql == (
        "SELECT count(DISTINCT project_id) AS project_id_count_distinct FROM tasks"
    )


def test_a_running_total_adds_up_along_the_grouping():
    sql, _ = build_and_resolve(
        QuerySpec(
            dataset="tasks",
            columns=(
                Column(field="completed_at", bucket="week"),
                Column(field="*", aggregate="count", running=True),
            ),
            group_by=("completed_at",),
        )
    )
    assert (
        "sum(count(*)) OVER (ORDER BY date_trunc('week', completed_at) ASC NULLS LAST)"
        " AS running_count" in sql
    )

    # The first grouped column is the axis and the rest split the series, so
    # each series adds up on its own.
    sql, _ = build_and_resolve(
        QuerySpec(
            dataset="tasks",
            columns=(
                Column(field="due_date", bucket="month"),
                Column(field="priority"),
                Column(field="*", aggregate="count", running=True),
            ),
            group_by=("due_date", "priority"),
        )
    )
    assert "OVER (PARTITION BY priority ORDER BY date_trunc('month', due_date)" in sql

    # It needs a grouping to add up along, and a total to add.
    for columns, code in (
        ((Column(field="*", aggregate="count", running=True),), "UNSUPPORTED_SYNTAX"),
        (
            (
                Column(field="priority"),
                Column(field="*", aggregate="avg", running=True),
            ),
            "UNSUPPORTED_FUNCTION",
        ),
    ):
        got = refusal(
            QuerySpec(
                dataset="tasks",
                columns=columns,
                group_by=tuple(c.field for c in columns if not c.aggregate),
            )
        )
        assert got == getattr(QueryMessages, code), (columns, got)


def test_a_condition_on_a_group_repeats_its_aggregate():
    """A condition on a count or total is asked of each group, so it repeats
    the aggregate rather than naming the column."""

    def spec(*having) -> QuerySpec:
        return QuerySpec(
            dataset="tasks",
            columns=(
                Column(field="priority"),
                Column(field="*", aggregate="count"),
                Column(
                    field="project_id", aggregate="count_distinct", alias="projects"
                ),
            ),
            group_by=("priority",),
            having=having,
        )

    sql, _ = build_and_resolve(spec(Condition(field="count", op=FilterOp.gt, value=5)))
    assert sql.endswith("GROUP BY 1 HAVING count(*) > 5 ORDER BY 1 ASC NULLS LAST")

    sql, _ = build_and_resolve(
        spec(
            Group(
                logic="or",
                conditions=(
                    Condition(field="count", op=FilterOp.lt, value=2, negate=True),
                    Condition(field="projects", op=FilterOp.gte, value=3),
                ),
            )
        )
    )
    assert "HAVING NOT count(*) < 2 OR count(DISTINCT project_id) >= 3" in sql

    # A count compared with no value yet asks nothing, and the statement
    # still builds.
    for value in ("", None):
        sql, _ = build_and_resolve(
            spec(Condition(field="count", op=FilterOp.gt, value=value))
        )
        assert "HAVING" not in sql, value

    # Only a count or total is asked of a group: not a grouped column, a field
    # outside the statement, or a running total.
    for field in ("priority", "title"):
        got = refusal(spec(Condition(field=field, value=1)))
        assert got == QueryMessages.UNKNOWN_FIELD, (field, got)
    assert (
        refusal(
            QuerySpec(
                dataset="tasks",
                columns=(
                    Column(field="due_date", bucket="month"),
                    Column(field="*", aggregate="count", running=True),
                ),
                group_by=("due_date",),
                having=(Condition(field="running_count", value=1),),
            )
        )
        == QueryMessages.UNKNOWN_FIELD
    )


def test_a_value_or_an_alias_stays_one_value():
    """Each value is written into the tree and bound as one parameter of one
    statement; an alias is quoted as one name."""
    for value in (
        "it's",
        "'; DROP TABLE tasks; --",
        "'''",
        "line\nbreak",
        "trailing backslash \\",
    ):
        sql, resolved = build_and_resolve(
            QuerySpec(
                dataset="tasks",
                columns=(Column(field="title"),),
                where=(Condition(field="title", op=FilterOp.ilike, value=value),),
            )
        )
        assert sql.startswith("SELECT title FROM tasks WHERE"), value
        assert resolved.parameters == (value,), value

    sql, _ = build_and_resolve(
        QuerySpec(
            dataset="tasks",
            columns=(Column(field="title", alias='weird" name'),),
        )
    )
    assert sql.count("SELECT") == 1
    assert '"weird"" name"' in sql


def test_a_description_it_cannot_build_is_refused_by_name():
    cases = [
        (
            QuerySpec(dataset="pg_shadow", columns=(Column(field="usename"),)),
            QueryMessages.UNKNOWN_RELATION,
        ),
        (
            QuerySpec(dataset="tasks", columns=(Column(field="nope"),)),
            QueryMessages.UNKNOWN_FIELD,
        ),
        (
            QuerySpec(
                dataset="tasks", columns=(Column(field="title", aggregate="pg_sleep"),)
            ),
            QueryMessages.UNSUPPORTED_FUNCTION,
        ),
        (
            QuerySpec(
                dataset="tasks", columns=(Column(field="due_date", bucket="fortnight"),)
            ),
            QueryMessages.UNSUPPORTED_SYNTAX,
        ),
        # Grouped by something the statement does not return.
        (
            QuerySpec(
                dataset="tasks",
                columns=(Column(field="title"),),
                group_by=("priority",),
            ),
            QueryMessages.UNKNOWN_FIELD,
        ),
        # Count unique with nothing to count.
        (
            QuerySpec(
                dataset="tasks",
                columns=(Column(field="*", aggregate="count_distinct"),),
            ),
            QueryMessages.UNSUPPORTED_SYNTAX,
        ),
        # A description reads one dataset, range or plug-in endpoint.
        (
            QuerySpec(columns=(Column(field="*", aggregate="count"),)),
            QueryMessages.MISSING_RELATION,
        ),
        (
            QuerySpec(
                dataset="tasks",
                sheet=SheetCall(42),
                columns=(Column(field="*", aggregate="count"),),
            ),
            QueryMessages.MISSING_RELATION,
        ),
        (
            QuerySpec(
                sheet=SheetCall(42),
                plugin=PluginCall("acme.shop", "orders"),
                columns=(Column(field="*", aggregate="count"),),
            ),
            QueryMessages.MISSING_RELATION,
        ),
    ]
    offenders = [(spec, got) for spec, code in cases if (got := refusal(spec)) != code]
    assert not offenders, offenders

    with pytest.raises(QueryError):
        build(QuerySpec(dataset="tasks", columns=()))


def test_a_related_field_writes_its_joins_from_the_declaration():
    """A dataset declares what it can be read alongside; a column or a filter
    reaching through it writes the joins, once, and the validator reads them."""
    sql, resolved = build_and_resolve(
        QuerySpec(
            dataset="tasks",
            columns=(Column(field="assignee.display_name", alias="person"), COUNT),
            group_by=("person",),
        )
    )
    assert "JOIN task_assignees" in sql
    assert "JOIN members AS assignee" in sql
    assert "assignee.display_name AS person" in sql
    assert set(resolved.relations) == {"tasks", "task_assignees", "members"}

    assert (
        build(
            QuerySpec(
                dataset="tasks",
                columns=(
                    Column(field="assignee.display_name", alias="person"),
                    Column(field="assignee.username", alias="handle"),
                ),
            )
        ).count("JOIN members AS assignee")
        == 1
    )

    filtered = build(
        QuerySpec(
            dataset="tasks",
            columns=(Column(field="title"),),
            where=(Condition(field="status.category", value="done"),),
        )
    )
    assert "JOIN task_statuses AS status" in filtered
    assert "status.category" in filtered

    for field, code in (
        ("nowhere.name", QueryMessages.UNKNOWN_RELATION),
        ("assignee.nonsense", QueryMessages.UNKNOWN_FIELD),
    ):
        got = refusal(QuerySpec(dataset="tasks", columns=(Column(field=field),)))
        assert got == code, (field, got)


def test_a_joined_statement_says_which_side_a_column_is_on():
    """Beside a related field, the base's columns are qualified with its name;
    with one table in scope they are not."""
    sql = build(
        QuerySpec(
            dataset="tasks",
            columns=(COUNT,),
            where=(
                Condition(field="archived_at", op=FilterOp.is_null, value=True),
                Condition(field="project.is_template", value=False),
            ),
        )
    )
    assert "tasks.archived_at IS NULL" in sql
    assert resolve(sql).relations == ("projects", "tasks")

    sql = build(
        QuerySpec(
            dataset="tasks",
            columns=(
                Column(field="created_at"),
                Column(field="assignee.display_name", alias="person"),
            ),
        )
    )
    assert "tasks.created_at" in sql
    resolve(sql)

    sql = build(
        QuerySpec(
            dataset="tasks",
            columns=(Column(field="title"),),
            where=(Condition(field="archived_at", op=FilterOp.is_null, value=True),),
        )
    )
    assert sql == "SELECT title FROM tasks WHERE archived_at IS NULL"


def test_picking_yourself_builds_the_reader_token():
    """Picking yourself on a person field writes ``me`` rather than a value,
    so the tile answers for whoever reads it."""
    for field, op, value, clause in (
        ("created_by", FilterOp.eq, "me", "created_by = me"),
        ("assignee.id", FilterOp.eq, "me", "assignee.id = me"),
        ("created_by", FilterOp.in_, ["me", 7], "created_by IN (me, 7)"),
        # On a text field "me" is compared as text.
        ("title", FilterOp.eq, "me", "title = 'me'"),
    ):
        sql = build(
            QuerySpec(
                dataset="tasks",
                columns=(COUNT,),
                where=(Condition(field=field, op=op, value=value),),
            )
        )
        assert sql.endswith(f"WHERE {clause}"), (field, sql)

    _, resolved = build_and_resolve(
        QuerySpec(
            dataset="tasks",
            columns=(COUNT,),
            where=(Condition(field="created_by", op=FilterOp.eq, value="me"),),
        )
    )
    assert "app.current_user_id" in resolved.sql
    assert resolved.parameters == ()


def test_conditions_bracket_as_described():
    """Lines beside each other are all required, and a group joins its own
    conditions with its own word."""
    sql, _ = build_and_resolve(
        QuerySpec(
            dataset="tasks",
            columns=(Column(field="title"),),
            where=(
                Condition(field="archived_at", op=FilterOp.is_null, value=True),
                Condition(field="priority", op=FilterOp.in_, value=["high", "urgent"]),
            ),
        )
    )
    assert "AND" in sql
    assert "IN" in sql

    high = Condition(field="priority", op=FilterOp.eq, value="high")
    for nodes, clause in (
        (
            (
                Group(
                    logic="or",
                    conditions=(
                        high,
                        Condition(field="priority", op=FilterOp.eq, value="urgent"),
                    ),
                ),
                Condition(field="created_by", op=FilterOp.eq, value="me"),
            ),
            "WHERE (priority = 'high' OR priority = 'urgent') AND created_by = me",
        ),
        (
            (high, Condition(field="archived_at", op=FilterOp.is_null, value=True)),
            "WHERE priority = 'high' AND archived_at IS NULL",
        ),
        (
            (Condition(field="priority", op=FilterOp.eq, value="high", negate=True),),
            "WHERE NOT priority = 'high'",
        ),
        # An empty bracket asks nothing, so half-written work saves.
        ((Group(logic="or", conditions=()),), ""),
        # A bracket around one condition is written as that condition.
        ((Group(logic="or", conditions=(high,)),), "WHERE priority = 'high'"),
    ):
        assert where(*nodes) == clause, nodes

    # A relation reached from inside a bracket is joined.
    assert "INNER JOIN" in where(
        Group(conditions=(Condition(field="assignee.id", op=FilterOp.eq, value="me"),))
    )

    # A field inside a bracket is checked like any other.
    with pytest.raises(QueryError) as refused:
        where(Group(conditions=(Condition(field="nope", op=FilterOp.eq, value=1),)))
    assert refused.value.code == QueryMessages.UNKNOWN_FIELD

    # Bracketing has a maximum depth, checked before fields and relations are
    # read, so the depth is what is refused.
    node = high
    for _ in range(6):
        node = Group(conditions=(node,))
    with pytest.raises(QueryError) as refused:
        where(node)
    assert refused.value.code == QueryMessages.UNSUPPORTED_SYNTAX

    node = Condition(field="nope", op=FilterOp.eq, value=1)
    for _ in range(200):
        node = Group(conditions=(node,))
    with pytest.raises(QueryError) as refused:
        where(node)
    assert refused.value.code == QueryMessages.UNSUPPORTED_SYNTAX
    assert refused.value.subject == "group depth"


def test_a_date_is_written_as_a_distance_from_now():
    """ "Due in the next 30 days" is written as the distance from now, so it
    keeps meaning that; a distance that is not a whole number of days is
    refused rather than rounded."""
    for days, op, clause in (
        (30, FilterOp.lte, "due_date <= now() + CAST('30 days' AS interval)"),
        (-30, FilterOp.gte, "due_date >= now() - CAST('30 days' AS interval)"),
        (0, FilterOp.lte, "due_date <= now() + CAST('0 days' AS interval)"),
    ):
        got = where(Condition(field="due_date", op=op, value={"relative": days}))
        assert got == f"WHERE {clause}", (days, got)

    for value in ("soon", None, 1.9, True, [1]):
        with pytest.raises(QueryError) as refused:
            where(
                Condition(field="due_date", op=FilterOp.lte, value={"relative": value})
            )
        assert refused.value.code == QueryMessages.UNSUPPORTED_SYNTAX, value


def test_a_range_or_a_plugin_endpoint_is_built_as_a_call():
    """A range's headers are column names even with a dot in them; the range,
    and an endpoint's parameters by name, are constants of the call."""
    sql, resolved = build_and_resolve(
        QuerySpec(
            sheet=SheetCall(42, "Q3 Actuals!A1:D"),
            columns=(Column(field="Region"), Column(field="No. sold", aggregate="sum")),
            where=(Condition(field="Region", op=FilterOp.ilike, value="%no%"),),
            group_by=("Region",),
        )
    )
    assert sql.startswith(
        """SELECT "Region", sum("No. sold") AS "No. sold_sum" """
        """FROM sheet(42, 'Q3 Actuals!A1:D') WHERE "Region" ~~* '%no%'"""
    )
    assert resolved.unread == (SheetCall(42, "Q3 Actuals!A1:D"),)

    orders = PluginCall("acme.shop", "orders", (("range", "30d"), ("tags", ("a", "b"))))
    sql, resolved = build_and_resolve(
        QuerySpec(
            plugin=orders,
            columns=(Column(field="status"), Column(field="total", aggregate="sum")),
            group_by=("status",),
        )
    )
    assert sql.startswith(
        "SELECT status, sum(total) AS total_sum FROM plugin('acme.shop', 'orders', "
        "range => '30d', tags => ARRAY['a', 'b'])"
    )
    assert resolved.unread == (orders,)
