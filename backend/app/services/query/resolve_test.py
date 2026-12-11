"""What the query surface accepts, and what it refuses.

The interesting assertion is never "this query works" — it is that everything
else is refused *by name*, so a construct nobody considered cannot arrive by
being unconsidered. Each refusal is checked for its code, because the code is
what a client shows the person who has to change the query.
"""

from __future__ import annotations

import json
from datetime import date

import pytest
from pglast import ast, parse_sql

from app.core.messages import QueryMessages
from app.core.search import SearchEntityType
from app.services.fields.spec import FieldType
from app.services.query import QueryError, resolve
from app.services.query.controls import Controls
from app.services.query.resolve import (
    PluginCall,
    PluginRows,
    Sheet,
    SheetCall,
    remap_ids,
)

#: The function spellings this surface supports, as a reader writes them.
#: Postgres reports the name it resolved, so a spelling that is really a node
#: of its own (``coalesce``) or that arrives qualified (``extract``) is still
#: covered here — the assertion is that the spelling works, not what it
#: becomes.
SUPPORTED_CALLS = (
    "count(1)",
    "sum(1)",
    "avg(1)",
    "min(1)",
    "max(1)",
    "coalesce(1, 2)",
    "nullif(1, 2)",
    "greatest(1, 2)",
    "least(1, 2)",
    "abs(1)",
    "round(1)",
    "length('a')",
    "lower('a')",
    "upper('a')",
    "concat('a', 'b')",
    "date_trunc('day', now())",
    "extract(year from now())",
    "now()",
)


def refusal(sql: str, read=None) -> str | None:
    """The code *sql* is refused with, or None where it resolves."""
    try:
        resolve(sql, read)
    except QueryError as error:
        return error.code
    return None


def test_only_one_read_is_admitted():
    """The surface takes one SELECT; a trailing semicolon is allowed."""
    command = {QueryMessages.READ_ONLY, QueryMessages.UNPARSEABLE}
    subquery = {QueryMessages.UNSUPPORTED_SYNTAX, QueryMessages.UNKNOWN_RELATION}
    cases = [
        *(
            (sql, {QueryMessages.READ_ONLY})
            for sql in (
                "DROP TABLE tasks",
                "DELETE FROM tasks",
                "UPDATE tasks SET title = 'x'",
                "INSERT INTO tasks (title) VALUES ('x')",
                "TRUNCATE tasks",
                "CREATE TABLE evil (id int)",
                "ALTER TABLE tasks ADD COLUMN evil int",
                "GRANT SELECT ON tasks TO PUBLIC",
            )
        ),
        (
            "SELECT title FROM tasks; DROP TABLE tasks",
            {QueryMessages.ONE_STATEMENT_ONLY},
        ),
        (
            "SELECT title FROM tasks; SELECT title FROM tasks",
            {QueryMessages.ONE_STATEMENT_ONLY},
        ),
        ("COPY tasks TO '/tmp/out'", command),
        ("SET work_mem = '1GB'", command),
        ("BEGIN", command),
        ("SELECT title FROM tasks FOR UPDATE", {QueryMessages.UNSUPPORTED_SYNTAX}),
        ("SELECT 1 UNION SELECT 2", {QueryMessages.UNSUPPORTED_SYNTAX}),
        # Subqueries are not accepted yet.
        ("SELECT title FROM tasks WHERE id IN (SELECT id FROM projects)", subquery),
        ("WITH t AS (SELECT id FROM tasks) SELECT id FROM t", subquery),
        ("SELECT (SELECT count(*) FROM tasks) AS n FROM projects", subquery),
    ]
    offenders = [
        (sql, got) for sql, codes in cases if (got := refusal(sql)) not in codes
    ]
    assert not offenders, offenders
    assert resolve("SELECT title FROM tasks;").sql


def test_a_name_the_registry_does_not_offer_is_refused_by_name():
    cases = [
        ("SELECT id FROM users", QueryMessages.UNKNOWN_RELATION),
        ("SELECT nowhere.x FROM tasks", QueryMessages.UNKNOWN_RELATION),
        # A relation is named without a schema; the search path supplies it.
        ("SELECT usename FROM pg_catalog.pg_user", QueryMessages.QUALIFIED_RELATION),
        ("SELECT id FROM public.users", QueryMessages.QUALIFIED_RELATION),
        ("SELECT nope FROM tasks", QueryMessages.UNKNOWN_FIELD),
        ("SELECT nowhere FROM tasks", QueryMessages.UNKNOWN_FIELD),
        # ``status_category`` is computed by the filter path, not a column.
        ("SELECT status_category FROM tasks", QueryMessages.FIELD_NOT_SELECTABLE),
        (
            "SELECT id FROM tasks JOIN projects ON tasks.project_id = projects.id",
            QueryMessages.AMBIGUOUS_FIELD,
        ),
        # Two aliases of one dataset are two relations in scope.
        (
            "SELECT title FROM tasks a JOIN tasks b ON a.id = b.id",
            QueryMessages.AMBIGUOUS_FIELD,
        ),
        (
            "SELECT t.id FROM tasks t JOIN projects t ON true",
            QueryMessages.DUPLICATE_ALIAS,
        ),
        # A saved tile names its columns.
        ("SELECT * FROM tasks", QueryMessages.STAR_NOT_ALLOWED),
        ("SELECT t.* FROM tasks t", QueryMessages.STAR_NOT_ALLOWED),
        # Inside an expression or a window, an output alias is read as a column.
        (
            "SELECT name AS content FROM files ORDER BY lower(content)",
            QueryMessages.UNKNOWN_FIELD,
        ),
        (
            "SELECT name AS content, count(*) AS n FROM files GROUP BY lower(content)",
            QueryMessages.UNKNOWN_FIELD,
        ),
        (
            (
                "SELECT count(*) AS n, sum(count(*)) OVER (ORDER BY n) AS t "
                "FROM tasks GROUP BY title"
            ),
            QueryMessages.UNKNOWN_FIELD,
        ),
        (
            "SELECT title AS a, priority AS a FROM tasks ORDER BY a",
            QueryMessages.AMBIGUOUS_FIELD,
        ),
        # In WHERE and HAVING an output alias is read as a column.
        ("SELECT title AS n FROM tasks WHERE n = 'x'", QueryMessages.UNKNOWN_FIELD),
        (
            "SELECT count(*) AS n FROM tasks GROUP BY title HAVING n > 1",
            QueryMessages.UNKNOWN_FIELD,
        ),
    ]
    offenders = [(sql, got) for sql, code in cases if (got := refusal(sql)) != code]
    assert not offenders, offenders


def test_names_resolve_through_the_registry():
    assert "title" in resolve("SELECT title FROM tasks").sql
    assert (
        "a.title"
        in resolve("SELECT a.title FROM tasks a JOIN tasks b ON a.id = b.id").sql
    )
    assert resolve("SELECT count(*) AS n FROM tasks").sql

    # ``created_by`` reads as the member who made the row, and as nothing for
    # a plug-in or Initiative; the kind it is compared with is not a parameter.
    resolved = resolve("SELECT t.created_by FROM tasks t WHERE t.title = 'x'")
    assert (
        "CASE WHEN t.created_by_kind = 'member' THEN t.created_by END AS created_by"
        in resolved.sql
    )
    assert resolved.parameters == ("x",)

    # ``ORDER BY n`` names the count, and is written as its position.
    assert (
        "ORDER BY 1"
        in resolve("SELECT count(*) AS n FROM tasks GROUP BY title ORDER BY n").sql
    )
    # A grouping names an output only where no field has the name.
    assert (
        "GROUP BY 1"
        in resolve("SELECT name AS label, count(*) AS n FROM files GROUP BY label").sql
    )
    assert (
        "GROUP BY priority, title"
        in resolve(
            "SELECT title AS priority, count(*) AS n FROM tasks GROUP BY priority, title"
        ).sql
    )

    # The relations read are reported to the caller.
    sql = "SELECT p.name FROM projects p JOIN tasks k ON k.project_id = p.id"
    assert resolve(sql).relations == ("projects", "tasks")


def test_a_join_has_to_pair_rows():
    """Each join's condition relates the relation it adds to one already in
    scope, and a statement names at most so many relations."""
    cross = {QueryMessages.JOIN_WITHOUT_CONDITION, QueryMessages.UNSUPPORTED_SYNTAX}
    unpaired = {QueryMessages.JOIN_WITHOUT_CONDITION}
    using = {QueryMessages.UNSUPPORTED_SYNTAX}
    joins = " ".join(f"JOIN tasks t{i} ON t{i}.project_id = p.id" for i in range(1, 6))
    cases = [
        ("SELECT tasks.id FROM tasks, projects", cross),
        ("SELECT tasks.id FROM tasks CROSS JOIN projects", cross),
        ("SELECT tasks.id FROM tasks JOIN projects ON true", unpaired),
        ("SELECT tasks.id FROM tasks JOIN projects ON tasks.id > 0", unpaired),
        (
            "SELECT t.id FROM tasks t JOIN projects p ON t.id > 0 AND p.id > 0",
            unpaired,
        ),
        (
            (
                "SELECT a.id FROM tasks a JOIN tasks b ON a.id = b.id "
                "JOIN tasks c ON a.id = b.id"
            ),
            unpaired,
        ),
        # A join is written with ON; USING is not accepted.
        ("SELECT a.title FROM tasks a JOIN tasks b USING (id)", using),
        ("SELECT a.title FROM tasks a JOIN tasks b USING (nope)", using),
        ("SELECT a.title FROM tasks a JOIN tasks b USING (status_category)", using),
        (f"SELECT p.name FROM projects p {joins}", {QueryMessages.TOO_MANY_RELATIONS}),
    ]
    offenders = [
        (sql, got) for sql, codes in cases if (got := refusal(sql)) not in codes
    ]
    assert not offenders, offenders

    for sql in (
        "SELECT p.name FROM projects p JOIN tasks k ON k.project_id = p.id",
        (
            "SELECT t.id FROM tasks t JOIN projects p "
            "ON t.project_id = p.id AND p.archived_at IS NULL"
        ),
        (
            "SELECT a.id FROM tasks a JOIN tasks b ON a.project_id = b.project_id "
            "JOIN projects c ON b.project_id = c.id"
        ),
    ):
        assert resolve(sql).relations == ("projects", "tasks"), sql
    assert resolve(
        "SELECT a.title FROM tasks a JOIN tasks b ON a.project_id = b.project_id"
    ).sql


def test_the_statement_is_generated_not_forwarded():
    """Physical names, literals as parameters, and no comments."""
    resolved = resolve("SELECT title FROM tasks WHERE priority = 'urgent'")
    assert resolved.sql == "SELECT title FROM tasks WHERE priority = $1"
    assert resolved.parameters == ("urgent",)

    resolved = resolve("SELECT title /* a note */ FROM tasks -- trailing\n")
    assert "note" not in resolved.sql
    assert "trailing" not in resolved.sql

    # Block comments nest, as Postgres reads them.
    for sql in (
        "SELECT title /* /* x */ */ FROM tasks",
        "SELECT title /* /* */ , evil */ FROM tasks",
    ):
        assert resolve(sql).sql == "SELECT title FROM tasks", sql

    resolved = resolve("SELECT title FROM tasks WHERE title = 'x' AND id > 3")
    assert resolved.parameters == ("x", 3)
    assert "'x'" not in resolved.sql

    resolved = resolve("SELECT title FROM tasks WHERE title = 'it''s; DROP--'")
    assert "DROP" not in resolved.sql
    assert resolved.parameters == ("it's; DROP--",)

    # A constant alone in the select list stays a constant.
    resolved = resolve("SELECT 1 AS a FROM tasks")
    assert "1 AS a" in resolved.sql
    assert not resolved.parameters

    # An ordinal stays an ordinal.
    resolved = resolve("SELECT title, count(*) AS n FROM tasks GROUP BY 1")
    assert "GROUP BY 1" in resolved.sql
    assert not resolved.parameters

    # A function argument stays a constant; a value compared with a column
    # beside it is still bound.
    resolved = resolve(
        "SELECT concat(title, ' · ', priority) AS card FROM tasks "
        "WHERE priority = 'high'"
    )
    assert "concat(title, ' · ', priority)" in resolved.sql
    assert resolved.parameters == ("high",)


def test_only_the_listed_functions_are_accepted():
    """Every supported spelling resolves, any other function is refused, and
    ``AND`` and ``CASE`` are accepted as structure."""
    refused = [
        call
        for call in (
            "pg_read_file('/etc/passwd')",
            "pg_sleep(10)",
            "current_setting('app.current_user_id')",
            "pg_ls_dir('.')",
            "dblink('', '')",
            "query_to_xml('SELECT 1', true, true, '')",
            "lo_import('/etc/passwd')",
            "pg_notify('content_sockets', '')",
            "pg_catalog.pg_notify('content_sockets', '')",
        )
        if refusal(f"SELECT {call} FROM tasks") != QueryMessages.UNSUPPORTED_FUNCTION
    ]
    assert not refused, refused

    unaccepted = [
        (call, got)
        for call in SUPPORTED_CALLS
        if (got := refusal(f"SELECT {call} AS v FROM tasks")) is not None
    ]
    assert not unaccepted, unaccepted

    assert resolve(
        "SELECT CASE WHEN archived_at IS NOT NULL THEN 'old' ELSE 'live' END AS bucket "
        "FROM projects WHERE archived_at IS NULL AND is_template = false"
    ).sql


def test_the_shapes_a_tile_asks_resolve():
    shapes = (
        "SELECT count(*) AS n FROM tasks",
        "SELECT title, due_date FROM tasks WHERE due_date < now() ORDER BY due_date",
        (
            "SELECT date_trunc('month', created_at) AS m, count(*) AS n "
            "FROM tasks GROUP BY m ORDER BY m"
        ),
        (
            "SELECT p.name, count(*) AS n FROM projects p "
            "JOIN tasks k ON k.project_id = p.id "
            "WHERE p.archived_at IS NULL GROUP BY p.name ORDER BY n DESC LIMIT 10"
        ),
        "SELECT title FROM tasks WHERE title ILIKE '%bug%' LIMIT 50",
        (
            "SELECT count(*) AS n FROM tasks "
            "WHERE due_date BETWEEN '2026-01-01' AND '2026-12-31'"
        ),
        (
            "SELECT date_trunc('week', completed_at) AS week, "
            "sum(count(*)) OVER (ORDER BY date_trunc('week', completed_at)) AS total "
            "FROM tasks GROUP BY 1"
        ),
        (
            "SELECT title, row_number() OVER (PARTITION BY priority ORDER BY due_date) "
            "AS r FROM tasks"
        ),
        (
            "SELECT title, lag(title, 1) OVER w AS prev FROM tasks "
            "WINDOW w AS (ORDER BY due_date)"
        ),
    )
    unresolved = [(sql, got) for sql in shapes if (got := refusal(sql)) is not None]
    assert not unresolved, unresolved


def test_a_grouped_expression_keeps_its_shape():
    """A constant inside a grouped or windowed expression is written as it
    was, so each copy of the expression matches the others."""
    resolved = resolve(
        "SELECT date_trunc('day', completed_at) AS day, count(*) AS n "
        "FROM tasks GROUP BY date_trunc('day', completed_at) "
        "ORDER BY date_trunc('day', completed_at)"
    )
    assert resolved.parameters == ()
    assert resolved.sql.count("date_trunc('day', completed_at)") == 3

    # A value compared with a column is still bound.
    resolved = resolve(
        "SELECT date_trunc('day', completed_at) AS day, count(*) AS n "
        "FROM tasks WHERE priority = 'high' "
        "GROUP BY date_trunc('day', completed_at)"
    )
    assert resolved.parameters == ("high",)
    assert "priority = $1" in resolved.sql

    resolved = resolve(
        "SELECT date_trunc('month', due_date) AS m, count(*) AS n "
        "FROM tasks GROUP BY 1 ORDER BY 1"
    )
    assert resolved.parameters == ()
    assert "date_trunc('month', due_date)" in resolved.sql
    assert "GROUP BY 1" in resolved.sql

    resolved = resolve(
        "SELECT priority = 'high' AS hot, "
        "sum(count(*)) OVER (ORDER BY priority = 'high' "
        "RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS t "
        "FROM tasks GROUP BY priority = 'high'"
    )
    assert resolved.parameters == ()
    assert "OVER (ORDER BY priority = 'high'" in resolved.sql

    for grouping in ("hot", "1"):
        resolved = resolve(
            "SELECT priority = 'high' AS hot, "
            "sum(count(*)) OVER (ORDER BY priority = 'high') AS t "
            f"FROM tasks GROUP BY {grouping}"
        )
        assert resolved.parameters == (), grouping
        assert "SELECT priority = 'high' AS hot" in resolved.sql, grouping

    # A window reads only declared fields.
    assert (
        refusal("SELECT row_number() OVER (ORDER BY yjs_state) AS r FROM wiki_pages")
        == QueryMessages.UNKNOWN_FIELD
    )


def test_a_declared_relation_is_a_join_nobody_wrote():
    resolved = resolve(
        "SELECT assignee.display_name AS person, count(*) AS n FROM tasks GROUP BY 1"
    )
    assert set(resolved.relations) == {"tasks", "task_assignees", "members"}
    assert "INNER JOIN" in resolved.sql

    assert resolve("SELECT status.name AS s FROM tasks").sql.count("INNER JOIN") == 1

    # A column of the dataset still reads without a qualifier.
    assert "title" in resolve("SELECT title, status.name AS stage FROM tasks").sql


def test_an_output_carries_the_registrys_type_only_where_it_is_a_field():
    assert resolve("SELECT project_id, title FROM tasks").column_types == (
        FieldType.reference,
        FieldType.text,
    )
    assert resolve("SELECT t.priority FROM tasks t").column_types == (FieldType.enum,)
    assert resolve(
        "SELECT lower(title) AS t, length(title) AS n FROM tasks"
    ).column_types == (None, None)


def test_asking_for_the_plan_wraps_exactly_the_statement():
    """``explain()`` yields one EXPLAIN of one SELECT, whatever text the
    reader's constants and aliases carry."""
    for sql in (
        "SELECT '''; DROP TABLE tasks; --' AS c FROM tasks",
        'SELECT title AS "a"" ; DROP TABLE x; --" FROM tasks',
        "SELECT count(*) AS n FROM tasks GROUP BY '''; DROP --'",
        r"SELECT E'trailing backslash \\' AS c FROM tasks",
    ):
        statements = parse_sql(resolve(sql).explain())
        assert len(statements) == 1, sql
        root = statements[0].stmt
        assert isinstance(root, ast.ExplainStmt), sql
        assert isinstance(root.query, ast.SelectStmt), sql

    assert "format json" in resolve("SELECT title FROM tasks").explain().lower()


def test_me_is_the_reader_wherever_a_person_is_compared():
    """``me`` becomes the requesting user, is never bound, and is refused
    anywhere it is not compared with a person."""
    resolved = resolve("SELECT count(*) AS n FROM tasks WHERE created_by = me")
    assert "app.current_user_id" in resolved.sql
    assert (
        "me" not in resolved.sql.split("WHERE")[1].split("current_setting")[0].split()
    )

    assert resolve("SELECT title FROM tasks WHERE created_by = me").parameters == ()

    resolved = resolve(
        "SELECT title FROM tasks WHERE created_by = me AND priority = 'high'"
    )
    assert resolved.parameters == ("high",)
    assert "'app.current_user_id'" in resolved.sql

    resolved = resolve("SELECT count(*) AS n FROM tasks WHERE assignee.id = me")
    assert "app.current_user_id" in resolved.sql
    assert "task_assignees" in resolved.sql

    resolved = resolve(
        "SELECT count(*) AS n FROM tasks WHERE created_by = me OR assignee.id = me"
    )
    assert resolved.sql.count("app.current_user_id") == 2

    for sql in (
        "SELECT count(*) AS n FROM tasks WHERE me = created_by",
        "SELECT count(*) AS n FROM tasks WHERE created_by IN (me, 3)",
        (
            "SELECT CASE WHEN created_by = me THEN 'mine' ELSE 'theirs' END AS whose, "
            "count(*) AS n FROM tasks GROUP BY 1"
        ),
    ):
        assert "app.current_user_id" in resolve(sql).sql, sql

    person = QueryMessages.VIEWER_NEEDS_A_PERSON
    cases = [
        ("SELECT count(*) AS n FROM tasks WHERE title = me", person),
        ("SELECT me FROM tasks", person),
        ("SELECT count(me) AS n FROM tasks", person),
        ("SELECT count(*) AS n FROM tasks GROUP BY me", person),
        ("SELECT count(*) AS n FROM tasks WHERE me IS NULL", person),
        # No output column or relation may be called ``me``.
        ("SELECT count(*) AS me FROM tasks", QueryMessages.RESERVED_NAME),
        ("SELECT me.title FROM tasks me", QueryMessages.RESERVED_NAME),
    ]
    offenders = [(sql, got) for sql, code in cases if (got := refusal(sql)) != code]
    assert not offenders, offenders


def test_a_constant_a_cast_names_the_type_of_is_written_through():
    """A cast constant is written into the statement, not bound; a constant
    compared with a column is still bound beside it."""
    statement = resolve(
        "SELECT count(*) AS n FROM tasks "
        "WHERE completed_at >= now() - CAST('30 days' AS interval)"
    )
    assert "'30 days'" in statement.sql
    assert "30 days" not in [str(value) for value in statement.parameters]

    statement = resolve(
        "SELECT title FROM tasks WHERE priority = 'high' "
        "AND completed_at >= now() - CAST('7 days' AS interval)"
    )
    assert statement.parameters == ("high",)
    assert "'7 days'" in statement.sql


def test_a_rounded_date_says_what_it_is_rounded_to():
    for sql, grains in (
        (
            (
                "SELECT date_trunc('month', due_date) AS m, count(*) AS n "
                "FROM tasks GROUP BY 1"
            ),
            ("month", None),
        ),
        ("SELECT DATE_TRUNC('Quarter', due_date) FROM tasks", ("quarter",)),
        (
            (
                "SELECT date_trunc('month', due_date)::date AS month, count(*) AS n "
                "FROM tasks GROUP BY 1"
            ),
            ("month", None),
        ),
        ("SELECT CAST(date_trunc('week', due_date) AS date) FROM tasks", ("week",)),
        ("SELECT due_date, title FROM tasks", (None, None)),
        ("SELECT date_trunc('hour', due_date) FROM tasks", (None,)),
    ):
        got = resolve(sql).column_grains
        assert got == grains, (sql, got)


def test_a_rounded_column_keeps_the_zone_it_is_rounded_in():
    named = resolve(
        "SELECT date_trunc('day', created_at, 'UTC'), date_trunc('week', created_at), "
        "date_trunc('month'::text, created_at, 'Pacific/Auckland'::text) FROM tasks"
    )
    assert named.column_grains == ("day", "week", "month")
    assert named.column_zones == ("UTC", None, "Pacific/Auckland")
    # A zone read from each row, or one only Postgres reads, names no one day.
    unnamed = resolve(
        "SELECT date_trunc('day', created_at, title), "
        "date_trunc('day', created_at, 'UTC+5') FROM tasks"
    )
    assert unnamed.column_grains == (None, None)


_BUDGET = SheetCall("Budget", "Q3!A1:C")
_READ = {
    _BUDGET: Sheet.from_range(
        _BUDGET,
        {
            "columns": [
                {"name": "Region", "type": "text"},
                {"name": "Amount", "type": "number"},
                {"name": "Due", "type": "date"},
            ],
            "rows": [["North", 10, "2026-01-05"], ["South", 20, None]],
            "sheets": ["Q3"],
        },
    )
}


def test_a_sheet_is_read_like_a_dataset_once_its_cells_are():
    """Before its cells are read a sheet holds any name and the statement is not
    runnable; once read, its header names its columns ignoring case, the cells
    are one bound parameter, and an output keeps the header it named."""
    sql = (
        "SELECT region, sum(amount) AS total, date_trunc('month', s.due) AS m "
        "FROM sheet('Budget', 'Q3!A1:C') AS s GROUP BY region, m"
    )
    unread = resolve(sql)
    assert unread.unread == (_BUDGET,)
    assert unread.relations == ("files",)

    read = resolve(sql, _READ)
    assert read.unread == ()
    assert "json_to_recordset($1) AS s(c1 text, c2 numeric, c3 date)" in read.sql
    assert 's.c1 AS "Region"' in read.sql
    assert json.loads(read.parameters[-1])[0] == {
        "c1": "North",
        "c2": 10,
        "c3": "2026-01-05",
    }
    assert read.column_types[0] is FieldType.text
    assert read.column_grains[2] == "month"


def test_a_sheet_call_says_what_it_got_wrong():
    cases = [
        ("SELECT a FROM sheet('Budget', 'Q3!A1:C', 3)", QueryMessages.SHEET_ARGUMENTS),
        ("SELECT a FROM sheet(1.5)", QueryMessages.SHEET_ARGUMENTS),
        ("SELECT a FROM sheet(region)", QueryMessages.SHEET_ARGUMENTS),
        ("SELECT a FROM sheet('Budget', 7)", QueryMessages.SHEET_ARGUMENTS),
        ("SELECT a FROM generate_series(1, 2)", QueryMessages.UNSUPPORTED_FUNCTION),
        ("SELECT a FROM LATERAL sheet('Budget')", QueryMessages.UNSUPPORTED_SYNTAX),
        (
            "SELECT a FROM sheet('Budget') WITH ORDINALITY",
            QueryMessages.UNSUPPORTED_SYNTAX,
        ),
        ("SELECT a FROM sheet('Budget') AS s(a, b)", QueryMessages.UNSUPPORTED_SYNTAX),
        ("SELECT nope FROM sheet('Budget', 'Q3!A1:C')", QueryMessages.UNKNOWN_FIELD),
        (
            (
                "SELECT region FROM sheet('Budget', 'Q3!A1:C') AS a "
                "JOIN sheet('Budget', 'Q3!A1:C') AS b ON a.region = b.region"
            ),
            QueryMessages.AMBIGUOUS_FIELD,
        ),
        (
            "SELECT a FROM sheet('Budget'), sheet('Budget')",
            QueryMessages.JOIN_WITHOUT_CONDITION,
        ),
    ]
    offenders = [
        (sql, got) for sql, code in cases if (got := refusal(sql, _READ)) != code
    ]
    assert not offenders, offenders

    # A name both a dataset and a read sheet hold is ambiguous.
    titled = Sheet.from_range(
        _BUDGET,
        {
            "columns": [
                {"name": "title", "type": "text"},
                {"name": "region", "type": "text"},
            ]
        },
    )
    assert (
        refusal(
            "SELECT title FROM sheet('Budget', 'Q3!A1:C') AS s "
            "JOIN tasks AS t ON t.title = s.region",
            {_BUDGET: titled},
        )
        == QueryMessages.AMBIGUOUS_FIELD
    )


_ORDERS = PluginCall("acme.shop", "orders", (("range", "30d"), ("tags", ("a", "b"))))


def test_a_plugin_endpoint_is_read_like_a_dataset_once_it_answers():
    """Its parameters are constants passed by name; its rows are one bound
    parameter under the columns the endpoint declares, a value of another type
    read as nothing; and it joins what any relation joins."""
    sql = (
        "SELECT t.title, o.status, sum(o.total) AS total "
        "FROM plugin('acme.shop', 'orders', tags => ARRAY['a', 'b'], range => '30d') AS o "
        "JOIN tasks AS t ON t.title = o.status GROUP BY t.title, o.status"
    )
    unread = resolve(sql)
    assert unread.unread == (_ORDERS,)
    assert unread.relations == ("plugins", "tasks")

    rows = PluginRows.from_rows(
        _ORDERS,
        (
            ("status", "string"),
            ("total", "int"),
            ("at", "datetime"),
            ("ok", "bool"),
            ("on", "date"),
        ),
        [
            {
                "status": "open",
                "total": 4,
                "at": "2026-11-01T10:00:00Z",
                "ok": True,
                "on": "2026-11-01",
            },
            {"status": "shut", "total": "four", "at": "soon", "ok": "yes", "on": ""},
            {"status": "shut", "on": "2026-02-30"},
            {"status": "shut", "on": "20261101"},
        ],
    )
    read = resolve(sql, {_ORDERS: rows})
    assert read.unread == ()
    assert (
        "json_to_recordset($1) AS o(c1 text, c2 numeric, c3 timestamptz, c4 boolean, "
        "c5 date)" in read.sql
    )
    nothing = {"c2": None, "c3": None, "c4": None, "c5": None}
    assert json.loads(read.parameters[-1]) == [
        {
            "c1": "open",
            "c2": 4,
            "c3": "2026-11-01T10:00:00Z",
            "c4": True,
            "c5": "2026-11-01",
        },
        {"c1": "shut", **nothing},
        {"c1": "shut", **nothing},
        {"c1": "shut", **nothing},
    ]

    offenders = [
        (call, got)
        for call in (
            "SELECT a FROM plugin('acme.shop')",
            "SELECT a FROM plugin('acme.shop', 'orders', 'positional')",
            "SELECT a FROM plugin('acme.shop', range => '30d', 'orders')",
            "SELECT a FROM plugin('acme.shop', 'orders', range => status)",
            "SELECT a FROM plugin('acme.shop', 'orders', range => NULL)",
            "SELECT a FROM plugin('acme.shop', 'orders', tags => ARRAY[ARRAY['a']])",
            "SELECT a FROM plugin(1, 'orders')",
        )
        if (got := refusal(call)) != QueryMessages.PLUGIN_ARGUMENTS
    ]
    assert not offenders, offenders


def test_a_statement_names_rows_by_id_where_a_column_holds_one():
    """Each constant a key column is compared with, and the file ``sheet()``
    reads, is put through the mapping in place; a person, a constant in a
    shape it does not read, and a statement that does not resolve are left
    as they were."""
    moved = {
        (SearchEntityType.project, 12): 120,
        (SearchEntityType.task, 7): 70,
        (SearchEntityType.file, 42): 420,
    }

    def remap(kind: SearchEntityType, entity_id: int) -> int:
        return moved.get((kind, entity_id), 0)

    for sql, expected in (
        (
            "SELECT count(*) AS n FROM tasks WHERE project_id = 12 AND created_by = 12",
            "SELECT count(*) AS n FROM tasks WHERE project_id = 120 AND created_by = 12",
        ),
        (
            "SELECT t.title FROM tasks t WHERE t.id IN (7, 8) LIMIT 12",
            "SELECT t.title FROM tasks t WHERE t.id IN (70, 0) LIMIT 12",
        ),
        (
            "SELECT title FROM tasks WHERE project.id <> 12 -- the old one",
            "SELECT title FROM tasks WHERE project.id <> 120 -- the old one",
        ),
        (
            "SELECT b.x FROM sheet(42, 'Q3!A1:D') AS b JOIN projects p ON p.name = b.x",
            "SELECT b.x FROM sheet(420, 'Q3!A1:D') AS b JOIN projects p ON p.name = b.x",
        ),
        (
            "SELECT title FROM tasks WHERE project_id = CAST(12 AS integer)",
            "SELECT title FROM tasks WHERE project_id = CAST(12 AS integer)",
        ),
        (
            "SELECT title FROM tasks WHERE project_id IN (1 + 12, NULL, 12)",
            "SELECT title FROM tasks WHERE project_id IN (1 + 12, NULL, 120)",
        ),
        ("SELECT a FROM nowhere WHERE id = 12", "SELECT a FROM nowhere WHERE id = 12"),
    ):
        assert remap_ids(sql, remap) == expected, sql


def test_a_statement_follows_the_controls_by_naming_them():
    """``in_date_range``, ``in_filter`` and ``grain`` read the controls'
    values as parameters (the unit as a constant), read as if there were no
    control when there is none, and are refused where they mean nothing."""
    sql = (
        "SELECT date_trunc(grain, t.completed_at) AS week, count(*) AS n "
        "FROM tasks t WHERE in_date_range(t.completed_at) "
        "AND in_filter(t.project_id) AND priority = 'high' GROUP BY 1"
    )
    bare = resolve(sql)
    assert bare.follows == ("dates", "filter:project", "grain")
    assert "'week'" in bare.sql and "TRUE AND TRUE" in bare.sql
    assert bare.parameters == ("high",)

    days = (date(2026, 10, 1), date(2026, 12, 7))
    controls = Controls(dates=days, filters=(("project", (3, 5)),), grain="month")
    picked = resolve(sql, controls=controls)
    assert "'month'" in picked.sql
    assert "= ANY(" in picked.sql
    assert picked.parameters == ("high", *days, [3, 5])
    assert picked.bounds == ((1, 2),)

    earlier = (date(2025, 10, 1), date(2025, 12, 7))
    compared = picked.compared(earlier)
    assert compared.sql == picked.sql
    assert compared.parameters == ("high", *earlier, [3, 5])

    cases = [
        (
            "SELECT count(*) AS n FROM tasks WHERE in_date_range(title)",
            QueryMessages.DATE_RANGE_NEEDS_A_DATE,
        ),
        (
            "SELECT count(*) AS n FROM tasks WHERE in_filter(title)",
            QueryMessages.FILTER_NEEDS_A_KIND,
        ),
        ("SELECT grain FROM tasks", QueryMessages.GRAIN_NEEDS_DATE_TRUNC),
    ]
    offenders = [(sql, got) for sql, code in cases if (got := refusal(sql)) != code]
    assert not offenders, offenders

    with pytest.raises(QueryError) as refused:
        resolve(
            "SELECT count(*) AS n FROM tasks WHERE in_filter(priority)",
            controls=Controls(filters=(("priority", ("nonsense",)),)),
        )
    assert refused.value.code == QueryMessages.CONTROL_PICK_INVALID
