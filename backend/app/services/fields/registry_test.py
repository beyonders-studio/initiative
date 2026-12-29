"""The registry expresses what the task filter path already did.

This phase re-points an existing surface at a new declaration, so the only
interesting question is whether anything changed. Two halves answer it: the set
of filterable names has to match what the endpoint's builder produced, and each
virtual field has to compile to the same clause it always did.

The endpoint tests are the other half — they exercise these fields through real
requests, and they were not touched.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from app.core.tools import Tool
from app.models.tenant.task import Task, TaskAssignee
from app.schemas.query import FilterOp
from app.services.fields import (
    FieldContext,
    allowed_fields,
    allowed_ops,
    dataset,
    default_filters,
    describe,
    sort_fields,
)
from app.services.fields.derive import derive_fields
from app.services.fields.grouping import groupable
from app.services.fields.registry import dataset_names
from app.services.fields.spec import ControlKind, FieldType
from app.services.query.resolve import QueryError, resolve

pytestmark = pytest.mark.always


def _ctx(
    *,
    guild_id: int = 7,
    user_id: int = 42,
    property_definitions: dict | None = None,
    tz: str | None = None,
) -> FieldContext:
    """Named explicitly rather than **kwargs: a context this helper does not
    know about should be a TypeError, not a silently dropped argument."""
    return FieldContext(
        guild_id=guild_id,
        user_id=user_id,
        property_definitions=property_definitions or {},
        tz=tz,
    )


def _sql(clause) -> str:
    return str(
        clause.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


#: The fields beyond the model's own columns.
VIRTUAL_FIELDS = {
    "status_category",
    "assignee_ids",
    "tag_ids",
    "initiative_ids",
    "property_values",
    "tag_values",
    "plugin_values",
}


#: Columns a comparison cannot be built against, and why. Everything else on
#: the model becomes a field without anybody listing it.
NOT_FILTERABLE = {
    "checklist": "a JSON list of steps — no operator means anything against it",
    "recurrence_carry": "a JSON object of values kept for the next task in a "
    "series — no operator means anything against it",
    "guild_id": "references a table no picker browses, and a request is "
    "already scoped to one guild",
}


#: The orderings a caller relies on. Ordering is read off the column's type,
#: which admits a few more; none of these may go.
SORTABLE_FIELDS = {
    "position",
    "title",
    "due_date",
    "start_date",
    "priority",
    "created_at",
    "updated_at",
    "date_group",
}


def test_a_task_field_is_a_column_or_a_computation_used_as_it_can_be():
    """Derived from the model, so a column added tomorrow is filterable the day
    it is added — including a decorated ``str`` column — and a field nobody
    asked for is as much a change as a missing one. A column resolves to
    itself, a virtual field to its resolver; a taggable model gets its tag
    filter from the tag registry without asking. A field is a column or a
    computation, never both, and claims no use it cannot perform. A foreign key
    or a body of prose does not order; ``date_group`` orders without
    narrowing."""
    resolved = allowed_fields("tasks", _ctx())
    columns = {c.name for c in Task.__table__.columns} - set(NOT_FILTERABLE)
    assert set(resolved) == columns | VIRTUAL_FIELDS
    assert resolved["title"] is Task.title
    assert all(callable(resolved[name]) for name in VIRTUAL_FIELDS)

    assert "tag_ids" in {spec.name for spec in derive_fields(Task)}
    assert "tag_ids" not in {spec.name for spec in derive_fields(TaskAssignee)}

    for spec in dataset("tasks").fields:
        assert not (spec.column is not None and spec.resolve is not None)
        assert spec.filterable or spec.sortable or spec.groups is not None
        if spec.filterable:
            assert spec.column is not None or spec.resolve is not None
        if spec.sortable:
            assert spec.column is not None or spec.sort is not None

    sortable = sort_fields("tasks", _ctx())
    assert SORTABLE_FIELDS <= set(sortable)
    assert set(sortable).isdisjoint(
        {"project_id", "task_status_id", "created_by", "description"}
    )
    assert sortable["title"] is Task.title
    assert SORTABLE_FIELDS - {"date_group"} < set(resolved)
    assert "date_group" not in resolved


def test_each_virtual_field_compiles_to_the_clause_it_always_did():
    """A tag id names a row in the routed schema and nothing else, so its clause
    reads the tags' values and carries no guild leg. An unknown or
    malformed property, or a plug-in field the reader is not drawn, is SQL's
    unknown, which holds for no row, negated or not. ``date_group`` is a CASE
    over two dates, grouping the same row by whose day it is."""
    fields = allowed_fields("tasks", _ctx())

    status = _sql(fields["status_category"](FilterOp.in_, ["done"]))
    assert "task_status_id IN" in status and "'done'" in status
    assert fields["status_category"](FilterOp.in_, []) is None

    assignee = allowed_fields("tasks", _ctx(user_id=99))["assignee_ids"]
    assert "99" in _sql(assignee(FilterOp.in_, ["me"]))
    mixed = _sql(assignee(FilterOp.in_, ["me", "5"]))
    assert "99" in mixed and "5" in mixed
    assert "NOT" in _sql(assignee(FilterOp.is_null, True)).upper()
    assert "NOT" not in _sql(assignee(FilterOp.is_null, False)).upper()
    with pytest.raises(HTTPException) as excinfo:
        assignee(FilterOp.in_, ["nope"])
    assert excinfo.value.status_code == 400

    tags = _sql(
        allowed_fields("tasks", _ctx(guild_id=1234))["tag_ids"](FilterOp.in_, [1])
    )
    assert "tag_values" in tags and "tags" in tags
    assert "1234" not in tags

    initiatives = _sql(fields["initiative_ids"](FilterOp.in_, [3]))
    assert "project_id IN" in initiatives and "initiative_id = ANY" in initiatives

    for field, op, value in (
        ("property_values", FilterOp.eq, {"property_id": 1, "value": "x"}),
        ("property_values", FilterOp.is_null, {"property_id": 1, "value": True}),
        ("property_values", FilterOp.eq, "not a dict"),
        ("property_values", FilterOp.eq, {"property_id": "abc"}),
        ("plugin_values", FilterOp.eq, {"field": "plugin:1:key", "value": "x"}),
        ("plugin_values", FilterOp.eq, "not a dict"),
    ):
        got = _sql(fields[field](op, value))
        assert got == "CAST(NULL AS BOOLEAN)", (field, op, value, got)

    naive = _sql(sort_fields("tasks", _ctx())["date_group"])
    aware = _sql(sort_fields("tasks", _ctx(tz="America/New_York"))["date_group"])
    assert "CASE" in naive
    assert "AT TIME ZONE" not in naive
    assert "America/New_York" in aware


#: What a filter control is offered for tasks: operators, whether it takes
#: several values, its control and its type. Bookkeeping (``id``, the tenant
#: key, ``position``, the trash columns) is hidden, and so is a field no control
#: can supply a value for (``property_values``), which a stored definition can
#: still use.
OFFERED = {
    "status_category": (["in_"], True, "select", "enum"),
    "task_status_id": (["in_"], True, "task_status", "reference"),
    "task_type_id": (["in_"], True, "task_type", "reference"),
    "priority": (["in_"], True, "select", "enum"),
    "assignee_ids": (["in_", "is_null"], True, "member", "reference"),
    "created_by": (["in_", "is_null"], True, "member", "reference"),
    "tag_ids": (["in_"], True, "tag", "reference"),
    "project_id": (["eq"], False, "project", "reference"),
    "due_date": (["gt", "gte", "is_null", "lt", "lte"], False, "date", "date"),
    "start_date": (["gt", "gte", "is_null", "lt", "lte"], False, "date", "date"),
    "completed_at": (["gt", "gte", "is_null", "lt", "lte"], False, "date", "date"),
    "archived_at": (["gt", "gte", "is_null", "lt", "lte"], False, "date", "date"),
    "created_at": (["gt", "gte", "lt", "lte"], False, "date", "date"),
    "updated_at": (["gt", "gte", "lt", "lte"], False, "date", "date"),
    "title": (["ilike"], False, "text", "text"),
    "description": (["ilike", "is_null"], False, "text", "text"),
}


def test_a_control_is_offered_only_what_the_engine_performs():
    """A reference takes its control from the table its foreign key points at,
    or, on a view, which records no foreign keys, from its declaration; a
    closed vocabulary carries its values straight off the column, so a client
    keeps no copy; nothing else carries options, and no entry carries a
    resolver. A resolver building an ``IN`` answers only ``in_``, and a control
    never offers an operator the engine refuses."""
    entries = describe(dataset("tasks"))
    by_name = {entry["name"]: entry for entry in entries}
    assert {
        name: (e["ops"], e["multiple"], e["kind"], e["type"])
        for name, e in by_name.items()
    } == OFFERED
    assert by_name["priority"]["options"] == list(
        Task.__table__.columns["priority"].type.enums
    )
    assert by_name["status_category"]["options"] == [
        "backlog",
        "todo",
        "in_progress",
        "done",
    ]
    assert by_name["due_date"]["options"] == []
    assert by_name["assignee_ids"]["options"] == []
    assert not [e["name"] for e in entries if any(map(callable, e.values()))]

    engine = allowed_ops("tasks")
    assert engine["status_category"] == {FilterOp.in_}
    assert engine["tag_ids"] == {FilterOp.in_}
    assert FilterOp.is_null in engine["assignee_ids"]
    over_offered = [
        e["name"]
        for e in entries
        if not {FilterOp(op) for op in e["ops"]} <= engine[e["name"]]
    ]
    assert not over_offered, over_offered

    # ``created_by`` is read only where its kind is ``member``, and still
    # groups by the member it names.
    tasks = dataset("tasks")
    assert groupable(tasks, tasks.by_name["created_by"])
    assert tasks.tool is Tool.project
    member = dataset("members").by_name["id"]
    assert (member.kind, member.type) == (ControlKind.member, FieldType.reference)


def test_every_tool_has_a_dataset_that_reads_and_reaches_its_relations():
    """A tool nobody can ask about is a tool a dashboard cannot draw. Derived
    from the ``Tool`` enum and the registry rather than a list here, so a new
    tool or dataset is held to it the day it exists. A dataset is read naming a
    field it declares (a join table has no id); a relation names a dataset that
    exists and a field on each side of every hop, and its join is one the
    validator accepts."""
    names = dataset_names()
    governed = {dataset(name).tool for name in names if dataset(name).tool}
    assert governed == set(Tool), f"no dataset for {set(Tool) - governed}"

    def a_column_of(name: str) -> str:
        return next(
            spec.name for spec in dataset(name).fields if spec.column is not None
        )

    offenders: list[str] = []
    for name in sorted(names):
        try:
            resolve(f"SELECT {a_column_of(name)} FROM {name}")
        except QueryError as error:
            offenders.append(f"{name}: {error.code}")
        for relation in dataset(name).relations:
            label, previous, broken = f"{name}.{relation.name}", name, []
            for hop in relation.hops:
                if hop.dataset not in names:
                    broken.append(f"{label}: no dataset {hop.dataset}")
                    break
                if hop.left not in dataset(previous).by_name:
                    broken.append(f"{label}: {previous} has no {hop.left}")
                if hop.right not in dataset(hop.dataset).by_name:
                    broken.append(f"{label}: {hop.dataset} has no {hop.right}")
                previous = hop.dataset
            if broken:
                offenders += broken
                continue
            field = a_column_of(relation.dataset)
            try:
                resolve(f"SELECT {relation.name}.{field} AS v FROM {name}")
            except QueryError as error:
                offenders.append(f"{label}: {error.code}")
    assert not offenders, offenders


def test_a_new_statement_starts_with_each_datasets_lifecycle_flags():
    """Archived rows are left out wherever a dataset is archivable; a template
    flag is read directly where a dataset has its own, and through the project
    that governs a task — never through a relation to something governed by
    nothing, like a task's assignee. A dataset with neither lifecycle starts
    clean, and the trash is never one of them: it is removed in the database,
    not offered as a filter to delete. Each is an ordinary condition, so it
    compiles."""
    from app.db.frozen import ARCHIVABLE_TABLES
    from app.services.query.build import Column, Condition, QuerySpec, build

    tasks = default_filters("tasks")
    assert {"field": "archived_at", "op": "is_null", "value": True} in tasks
    assert {"field": "project.is_template", "op": "eq", "value": False} in tasks
    assert not any(c["field"].startswith("assignee.") for c in tasks)
    assert {"field": "is_template", "op": "eq", "value": False} in (
        default_filters("projects")
    )
    assert default_filters("members") == []

    offenders = []
    for name in dataset_names():
        fields = [condition["field"] for condition in default_filters(name)]
        if any("deleted_at" in field for field in fields):
            offenders.append((name, "filters the trash"))
        table = getattr(dataset(name).model, "__tablename__", None)
        archivable = table is not None and str(table) in ARCHIVABLE_TABLES
        if archivable and "archived_at" not in fields:
            offenders.append((name, "keeps archived rows"))
    assert not offenders, offenders

    for name in ("tasks", "projects", "files"):
        spec = QuerySpec(
            dataset=name,
            columns=(Column(field="*", aggregate="count", alias="count"),),
            where=tuple(
                Condition(
                    field=condition["field"],
                    op=FilterOp(condition["op"]),
                    value=condition["value"],
                )
                for condition in default_filters(name)
            ),
        )
        assert build(spec).startswith("SELECT count(*) AS count FROM "), name


def test_a_tool_plugins_tables_are_its_communitys_datasets():
    """A community's installed tool and its items are datasets of their own
    tables, their fields the declared ones beside every tool's, an item
    reaching its tool as a counter reaches its group; a community without the
    plug-in has none of them, and a statement naming one resolves only where
    it is installed."""
    from app.services.marketplace.tool_plugins import (
        normalize_tool_plugin_definition,
    )
    from app.testing.tool_plugins import counters_tool_manifest, counters_tool_set

    manifest = counters_tool_manifest()
    # A declared person, which no foreign key marks as one.
    manifest["tool"]["items"][0]["fields"].append(
        {"key": "keeper", "name": {"en": "Keeper"}, "kind": "user_reference"}
    )
    tools = counters_tool_set(normalize_tool_plugin_definition(manifest))
    (tool,) = tools.installed
    (counters,) = tool.items

    assert {tool.table.name, counters.name} <= set(dataset_names(tools))
    assert counters.name not in dataset_names()
    items = dataset(counters.name, tools)
    assert {"count", "max", "view_mode", "name", "created_by", "archived_at"} <= set(
        items.by_name
    )
    assert items.by_relation["counter_group"].dataset == tool.table.name
    assert items.by_name["keeper"].kind is ControlKind.member
    assert items.by_name["tag_ids"].kind is ControlKind.tag
    statement = resolve(
        f"SELECT c.name, counter_group.description FROM {counters.name} AS c",
        tools=tools,
    )
    assert statement.relations == tuple(sorted({counters.name, tool.table.name}))
    with pytest.raises(QueryError):
        resolve(f"SELECT name FROM {counters.name}")
