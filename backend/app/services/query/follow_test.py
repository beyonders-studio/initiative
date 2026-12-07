"""Making a widget's statement follow a dashboard's control, or stop."""

from app.core.tool_set import BUILTIN_TOOLS
from app.schemas.sql_query import (
    QueryBuildRequest,
    QueryColumnSpec,
    QueryConditionSpec,
)
from app.services.query import resolve
from app.services.query.follow import follow_spec, follow_sql

SQL = (
    "SELECT date_trunc('week', t.completed_at) AS week, count(*) AS n "
    "FROM tasks t WHERE t.priority = 'high' OR t.priority = 'urgent' GROUP BY 1"
)


def _follow(sql: str, control: str, column: str | None) -> str:
    _, written = follow_sql(
        sql, control, BUILTIN_TOOLS, rewrite=True, column=column, unit="month"
    )
    assert written is not None
    return written


def test_a_written_statement_follows_and_stops_following():
    """Each control is written in at the statement's top level and taken out
    again, and what comes back is a statement the surface runs."""
    following, _ = follow_sql(SQL, "dates", BUILTIN_TOOLS, unit="week")
    assert following.column is None
    assert following.suggested == "t.completed_at"
    assert "t.created_at" in {c.column for c in following.candidates}

    sql = _follow(SQL, "dates", "t.completed_at")
    sql = _follow(sql, "filter:project", "t.project_id")
    sql = _follow(sql, "grain", "t.completed_at")
    assert resolve(sql).follows == ("dates", "filter:project", "grain")
    # The author's own condition keeps its brackets beside the new ones.
    assert resolve(sql).sql.count(" OR ") == 1

    following, _ = follow_sql(sql, "filter:project", BUILTIN_TOOLS, unit="week")
    assert following.column == "t.project_id"

    sql = _follow(sql, "dates", None)
    sql = _follow(sql, "grain", None)
    assert resolve(sql).follows == ("filter:project",)
    assert "date_trunc('month'" in sql


def test_a_builder_statement_follows_in_the_builders_own_words():
    spec = QueryBuildRequest(
        dataset="tasks",
        columns=[
            QueryColumnSpec(field="completed_at", bucket="week", alias="week"),
            QueryColumnSpec(field="*", aggregate="count"),
        ],
        group_by=["week"],
    )
    following, changed = follow_spec(
        spec, "dates", BUILTIN_TOOLS, rewrite=True, column="completed_at", unit="week"
    )
    assert following.suggested == "completed_at"
    assert changed is not None
    assert changed.where == [
        QueryConditionSpec(field="completed_at", value={"control": "dates"})
    ]

    _, grouped = follow_spec(
        changed,
        "grain",
        BUILTIN_TOOLS,
        rewrite=True,
        column="completed_at",
        unit="week",
    )
    assert grouped is not None and grouped.columns[0].bucket == "grain"

    following, cleared = follow_spec(
        grouped, "dates", BUILTIN_TOOLS, rewrite=True, column=None, unit="week"
    )
    assert following.column == "completed_at"
    assert cleared is not None and cleared.where == []


def test_a_field_written_without_its_table_is_the_same_field():
    sql = (
        "SELECT date_trunc('week', completed_at) AS week, count(*) AS n "
        "FROM tasks WHERE in_filter(project_id) GROUP BY 1"
    )
    following, _ = follow_sql(sql, "grain", BUILTIN_TOOLS, unit="week")
    assert following.suggested == "tasks.completed_at"
    assert [c.column for c in following.candidates] == ["tasks.completed_at"]
    following, _ = follow_sql(sql, "filter:project", BUILTIN_TOOLS, unit="week")
    assert following.column == "tasks.project_id"

    grouped = _follow(sql, "grain", "tasks.completed_at")
    assert "date_trunc(grain, completed_at)" in grouped
    assert resolve(_follow(grouped, "filter:project", None)).follows == ("grain",)
