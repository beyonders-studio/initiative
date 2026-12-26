"""The **field registry** — the datasets this deployment knows, and the bridge
from their declarations to the query engine.

Always the *field* registry, never the bare word: this codebase has several
registries (the initiative-RLS paths, the DAC resources, the auth providers) and
the qualifier is what says which one. It answers a single question — *what
fields does this thing have, and what may I do with them* — for every surface
that asks it.

One lookup for every consumer: the task list endpoint compiles filters through
:func:`allowed_fields` and orders through :func:`sort_fields`, the filter UI is
served :func:`describe`, and the query surface resolves names here rather than
against the physical schema.

Datasets are built on first use rather than at import. A declaration reads model
columns, and reading them at import time would tie this module's import order to
the mappers being configured — a fragility with nothing to gain, since the set
never changes within a process.

A community's datasets are these and its installed tool plug-ins'
(``tool_datasets.build_installed``), read from its tool set: each lookup takes
the set, the built-in tools' where the caller names none.

A list's linked and named_in conditions read another kind's dataset, by the
kind an edge or a value names it by (:func:`joins`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import cache, lru_cache
from typing import Any

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Integer,
    and_,
    any_,
    case,
    exists,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy.orm import aliased

from app.core.errors import CodedError
from app.core.identity_boundary import filter_people
from app.core.messages import QueryMessages
from app.core.relationships import found_by, node_of
from app.core.tool_set import BUILTIN_TOOLS, KEPT_TOOL_SETS, ToolSet
from app.db.query import Joins, apply_filters, iter_joins, iter_leaf_conditions
from app.models.tenant.metadata import PERSON_TYPES, MetadataValue
from app.models.tenant.relationship import EntityRelationship
from app.models.tenant.tag import TagValue
from app.schemas.query import ConditionItem, FilterLinked, FilterOp, JoinCondition
from app.services.fields import calendar_events as calendar_events_dataset
from app.services.fields import members as members_dataset
from app.services.fields import projects as projects_dataset
from app.services.fields import properties as property_datasets
from app.services.fields import relationships as relationships_dataset
from app.services.fields import task_assignees as task_assignees_dataset
from app.services.fields import task_statuses as task_statuses_dataset
from app.services.fields import task_types as task_types_dataset
from app.services.fields import tasks as tasks_dataset
from app.services.fields import tools as tool_datasets
from app.services.fields.spec import (
    ControlKind,
    Dataset,
    FieldContext,
    FieldSpec,
    SortContext,
)

#: Every dataset, by the name a consumer refers to it by. One entry per
#: declaration module; the module owns its fields, this owns the set.
_BUILDERS: dict[str, Callable[[], Dataset]] = {
    "tasks": tasks_dataset.build,
    "projects": projects_dataset.build,
    "calendar_events": calendar_events_dataset.build,
    "task_statuses": task_statuses_dataset.build,
    "task_types": task_types_dataset.build,
    "task_assignees": task_assignees_dataset.build,
    "members": members_dataset.build,
    "metadata_definitions": property_datasets.build_metadata_definitions,
    "metadata_values": property_datasets.build_metadata_values,
    "tags": property_datasets.build_tags,
    "tag_values": property_datasets.build_tag_values,
    "relationships": relationships_dataset.build,
    # The datasets that are simply a tool. Declared together because there is
    # nothing to say about any of them individually (app.services.fields.tools).
    "files": tool_datasets.build_files,
    "file_versions": tool_datasets.build_file_versions,
    "calendars": tool_datasets.build_calendars,
    "dashboards": tool_datasets.build_dashboards,
    "posts": tool_datasets.build_posts,
    "collections": tool_datasets.build_collections,
    "wikis": tool_datasets.build_wikis,
    "wiki_pages": tool_datasets.build_wiki_pages,
    "contacts": tool_datasets.build_contacts,
    "forms": tool_datasets.build_forms,
    "form_responses": tool_datasets.build_form_responses,
}


@cache
def _built() -> dict[str, Dataset]:
    return {name: build() for name, build in _BUILDERS.items()}


@lru_cache(KEPT_TOOL_SETS)
def _community(tools: ToolSet) -> dict[str, Dataset]:
    return {**_built(), **tool_datasets.build_installed(tools)}


def dataset(name: str, tools: ToolSet = BUILTIN_TOOLS) -> Dataset:
    """The named dataset of a community with ``tools``, or ``KeyError`` —
    callers name a constant, not input."""
    return _community(tools)[name]


def dataset_names(tools: ToolSet = BUILTIN_TOOLS) -> tuple[str, ...]:
    """Every dataset a query in a community with ``tools`` may name."""
    return tuple(_community(tools))


def allowed_fields(dataset_name: str, ctx: FieldContext) -> dict[str, Any]:
    """The ``allowed_fields`` mapping ``apply_filters`` consumes.

    A column field passes its column straight through; a computed one is bound
    to *ctx* here, because the engine calls a handler with ``(op, value)`` and
    knows nothing about whose request it is compiling for.

    Unknown fields are skipped by ``apply_filters`` rather than rejected, so a
    field this dataset does not declare simply narrows nothing — the same
    defense-in-depth the engine has always had.
    """
    resolved: dict[str, Any] = {}
    for spec in dataset(dataset_name, ctx.tools).fields:
        if not spec.filterable:
            continue
        if spec.column is not None:
            resolved[spec.name] = spec.column
        else:
            resolved[spec.name] = _bind(spec, ctx)
    return resolved


def _bind(spec: FieldSpec, ctx: FieldContext) -> Callable[[Any, Any], Any]:
    """Bind a resolver to one request's context.

    A named function rather than a lambda so a traceback through a filter says
    which field it was compiling.
    """
    resolver = spec.resolve
    assert resolver is not None  # guaranteed by FieldSpec.__post_init__

    def resolve_field(op: Any, value: Any) -> Any:
        return resolver(op, value, ctx)

    resolve_field.__name__ = f"resolve_{spec.name}"
    return resolve_field


def allowed_ops(
    dataset_name: str, tools: ToolSet = BUILTIN_TOOLS
) -> dict[str, frozenset[FilterOp]]:
    """The operators each field accepts, for ``apply_filters`` to enforce.

    Enforcement rather than description: a filter is applied in full or
    refused, so what a stored definition asks for and what it receives agree.
    """
    return {
        spec.name: spec.ops
        for spec in dataset(dataset_name, tools).fields
        if spec.filterable
    }


def _table(source: Dataset) -> Any:
    """A dataset's table: its model's, or an installed tool's own."""
    return getattr(source.model, "__table__", source.model)


def joins(dataset_name: str, ctx: FieldContext) -> Joins:
    """What ``apply_filters`` compiles a list's linked and named_in conditions
    with, for a list of ``dataset_name`` read by ``ctx``.

    Each is one ``EXISTS``: into ``relationships`` at either end of a live link
    (``ix_relationships_source`` and ``ix_relationships_target`` find a row's
    edges), or into ``tag_values`` or ``metadata_values`` for a number value
    holding the row's id (``ix_tag_values_value_number``,
    ``ix_metadata_values_value_number``). The items at the other end are
    read through their own kind's dataset and table, so like the edge or the
    value they answer to the reader's own policies.
    """
    table = _table(dataset(dataset_name, ctx.tools))
    kind = ctx.tools.table_kinds[table.name]
    row_id = table.c.id
    # This row as an edge's target stores it, packed as ``target_node`` is.
    node = literal(node_of(ctx.tools.endpoint_codes[kind], 0), BigInteger).op("|")(
        row_id
    )

    def compile_join(cond: JoinCondition) -> Any:
        other = cond.other
        ids = _matching_ids(other.kind, other.conditions, ctx)
        if not isinstance(cond, FilterLinked):
            named = cond.named_in
            if named.tag_id is not None:
                tagged = aliased(TagValue)
                value, holding = tagged, tagged.tag_id == named.tag_id
            else:
                held = aliased(MetadataValue)
                value, holding = held, held.property_id == named.property_id
            return exists().where(
                holding,
                value.value_number == row_id,
                value.entity_type == other.kind,
                value.entity_id.in_(ids),
            )
        edge = aliased(EntityRelationship)
        live = and_(
            edge.relationship_type.in_(found_by(cond.linked.type)),
            edge.removed_at.is_(None),  # type: ignore[union-attr]
        )
        if cond.linked.direction != "both":
            row, row_kind, other_node = (
                (edge.source_id, edge.source_type, edge.target_node)
                if cond.linked.direction == "outbound"
                else (edge.target_id, edge.target_type, edge.source_node)
            )
            far = ids.subquery()
            code = ctx.tools.endpoint_codes[other.kind]
            nodes = select(literal(node_of(code, 0), BigInteger).op("|")(far.c.id))
            # Each list is read before what it narrows, so the items' own edges
            # are found by node and the rows by id. Joined instead, every row's
            # edges answer to the policy first, which a large community's list
            # never finishes.
            return row_id == _any_of(
                select(row).where(
                    live, row_kind == kind, other_node == _any_of(nodes, BigInteger)
                )
            )
        outbound = and_(edge.source_id == row_id, edge.source_type == kind)
        # An edge never joins a thing to itself, so the row is at one end.
        far_end = case((outbound, edge.target_id), else_=edge.source_id)
        return exists().where(
            live,
            or_(
                and_(outbound, edge.target_type == other.kind),
                and_(edge.target_node == node, edge.source_type == other.kind),
            ),
            far_end.in_(ids),
        )

    return compile_join


def _any_of(ids: Any, type_: Any = Integer) -> Any:
    """Any of what ``ids`` selects, read once and before what compares with it."""
    return any_(func.array(ids.correlate(None).scalar_subquery(), type_=ARRAY(type_)))


def _matching_ids(kind: str, conditions: list, ctx: FieldContext) -> Any:
    """The ids of the live items of ``kind`` that match ``conditions``, on
    that kind's own fields: a kind the community does not have, or a field or
    operator its dataset does not take, is refused rather than dropped."""
    name = ctx.tools.kind_tables.get(kind)
    if name not in _community(ctx.tools):
        raise CodedError(QueryMessages.INVALID_CONDITIONS)
    source = dataset(name, ctx.tools)
    table = _table(source)
    try:
        statement = apply_filters(
            select(table.c.id),
            source.model,
            conditions,
            allowed_fields=allowed_fields(name, ctx),
            allowed_ops=allowed_ops(name, ctx.tools),
        )
    except ValueError:
        raise CodedError(QueryMessages.INVALID_CONDITIONS)
    if "deleted_at" in table.c:
        statement = statement.where(table.c.deleted_at.is_(None))
    # Not correlated: the list's rows may be this same table, and these are
    # the other end's.
    return statement.correlate(None)


def read_people(
    dataset_name: str,
    conditions: list[ConditionItem],
    definitions: Mapping[int, Any],
    tools: ToolSet,
) -> None:
    """Read, for an installed plug-in, the people a list of ``dataset_name``'s
    conditions name by reference as their row ids: on its own fields, and in
    each linked or named_in condition on that kind's. A kind the community
    does not have is refused when the condition compiles."""
    _read_people(conditions, dataset(dataset_name, tools), definitions)
    for join in iter_joins(conditions):
        name = tools.kind_tables.get(join.other.kind)
        if name in _community(tools):
            _read_people(join.other.conditions, dataset(name, tools), definitions)


def _read_people(
    conditions: list, source: Dataset, definitions: Mapping[int, Any]
) -> None:
    """A person field's value (bar asking whether there is one) and a
    person-valued custom property's, as row ids, in place."""
    people = {spec.name for spec in source.fields if spec.kind is ControlKind.member}
    for cond in iter_leaf_conditions(conditions):
        if cond.op is FilterOp.is_null:
            continue
        if cond.field in people:
            cond.value = filter_people(cond.value)
        elif cond.field == "property_values" and isinstance(cond.value, dict):
            try:
                defn = definitions.get(int(cond.value.get("property_id")))
            except TypeError, ValueError:
                defn = None
            if (
                defn is not None
                and defn.type in PERSON_TYPES
                and cond.value.get("value") is not None
            ):
                cond.value = {**cond.value, "value": filter_people(cond.value["value"])}


def sort_fields(dataset_name: str, ctx: SortContext) -> dict[str, Any]:
    """What a list of ``dataset_name`` orders by, each with its column.

    Sorting lives in the same declaration as filtering because a field's
    orderability is a fact about the field, and because the query surface needs
    both from one place — ``ORDER BY`` is as much a part of SQL as ``WHERE``.

    Unlike filtering, these are plain expressions rather than callables: the
    sort engine takes a column to order by, so a field whose ordering depends on
    the request (a grouping in the reader's own timezone) is resolved here.
    """
    resolved: dict[str, Any] = {}
    for spec in dataset(dataset_name).fields:
        if not spec.sortable:
            continue
        resolved[spec.name] = spec.sort(ctx) if spec.sort is not None else spec.column
    return resolved


def sort_expression(dataset_name: str, field_name: str, ctx: SortContext) -> Any:
    """One field's ordering expression.

    For the caller that selects an ordering as a labelled column rather than
    only ordering by it — a cross-guild merge sorts in Python and needs the
    value carried out of SQL.
    """
    return sort_fields(dataset_name, ctx)[field_name]


def describe(source: Dataset) -> list[dict[str, Any]]:
    """The dataset's fields as a client offers them, in the order it lists them.

    Deliberately not the resolvers: what a field compiles to is ours, and what
    it is called, holds, and is picked with is the client's. The operators here
    are what a *control* offers, which is the control's set narrowed to what the
    engine accepts — never the engine's full set, which includes shapes that are
    correct to compile and pointless to draw.
    """
    return [
        {
            "name": spec.name,
            "type": spec.type.value,
            "kind": spec.kind.value,
            "ops": sorted(op.value for op in spec.offered_ops),
            "multiple": spec.multiple,
            "sortable": spec.sortable,
            "options": list(spec.options),
            "filter_key": spec.filter_key,
        }
        for spec in source.offered
    ]


#: What a statement about live content leaves out, as field names.
#:
#: Archived means *finished with* and a template is a shape rather than work
#: anybody is doing, so neither belongs in the figures a dashboard reports by
#: default. Unlike the trash — which the query surface removes outright, in the
#: database, with no way to ask for it back — these are a **starting point**: a
#: report on what was archived last quarter is a fair question, so the builder
#: writes them as ordinary filter rows the author can see and delete.
_ARCHIVED_FIELD = "archived_at"
_TEMPLATE_FIELD = "is_template"


def default_filters(
    dataset_name: str, tools: ToolSet = BUILTIN_TOOLS
) -> list[dict[str, Any]]:
    """The conditions a new statement about *dataset_name*, in a community
    with ``tools``, starts with.

    Derived rather than listed, so a dataset that gains either lifecycle gets
    the filter without anybody remembering to add it here.

    A dataset that has no template flag of its own may still be *governed* by
    something that has one — a task is a project's, which is the same answer
    the sharing gate reaches for (``Dataset.tool``). Where that governing
    dataset is also one this dataset declares a way to, the filter is written
    through that relation, so ``tasks`` excludes the work inside a template
    project without ``tasks`` having to know what a template is.
    """
    spec = dataset(dataset_name, tools)
    conditions: list[dict[str, Any]] = []
    if _ARCHIVED_FIELD in spec.by_name:
        conditions.append({"field": _ARCHIVED_FIELD, "op": "is_null", "value": True})

    template_field = _template_field(spec, tools)
    if template_field is not None:
        conditions.append({"field": template_field, "op": "eq", "value": False})
    return conditions


def _template_field(spec: Dataset, tools: ToolSet) -> str | None:
    """Where this dataset's template flag is read from, if it has one at all.

    A dataset that has no flag of its own may still be *governed* by something
    that has one — a task is a project's, which is the same answer the sharing
    gate reaches for (``Dataset.tool``). So a relation counts only when it
    reaches a dataset under that same governing tool: ``tasks`` excludes the
    work inside a template project through its ``project`` relation, while its
    relation to a member reaches a dataset governed by nothing and is not a
    place to look for one.
    """
    if _TEMPLATE_FIELD in spec.by_name:
        return _TEMPLATE_FIELD
    if spec.tool is None:
        return None
    for relation in spec.relations:
        related = dataset(relation.dataset, tools)
        if related.tool is spec.tool and _TEMPLATE_FIELD in related.by_name:
            return f"{relation.name}.{_TEMPLATE_FIELD}"
    return None
