"""A list's ``conditions``: what one kind of item is narrowed by, and the WHERE
they add.

One reading of the parameter for every list that takes it and for what is drawn
from one (its counts, its export, its timeline). The task list has its own
(``task_queries``), which also narrows by what a task alone has.
"""

from collections.abc import Callable, Container
from typing import Any

from sqlalchemy import false, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import CodedError
from app.core.messages import QueryMessages
from app.db.guild_standing import ActorContext
from app.db.query import (
    apply_filters,
    build_filter_clause,
    check_ops,
    parse_conditions,
)
from app.schemas.query import ConditionItem, FilterCondition, FilterGroup, FilterOp
from app.services.fields import registry as fields_registry
from app.services.fields.derive import PROPERTY_VALUES, TAG_VALUES
from app.services.fields.spec import FieldContext, FieldSpec
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service


def condition_fields(
    dataset_name: str, returned: Container[str]
) -> dict[str, FieldSpec]:
    """What a list of ``dataset_name`` may be narrowed by, and ordered by: the
    columns it returns, each with the operators its type takes and ordering
    where it orders, and the values of the item's custom properties and tags.
    Derived, so a column the list starts returning is one its conditions
    take."""
    return {
        spec.name: spec
        for spec in fields_registry.dataset(dataset_name).fields
        if spec.filterable
        and (
            spec.name in (PROPERTY_VALUES, TAG_VALUES)
            or (spec.column is not None and spec.name in returned)
        )
    }


def read_conditions(raw: str | None) -> list[ConditionItem]:
    """``conditions`` as sent, or a 400."""
    try:
        return parse_conditions(raw)
    except ValueError:
        raise CodedError(QueryMessages.INVALID_CONDITIONS)


def on_properties(conditions: list[ConditionItem]) -> list[ConditionItem]:
    """The conditions on the values of custom properties and tags alone, for
    what is listed beside the kind they were written for. A group counts when
    all of it is."""

    def counts(cond: ConditionItem) -> bool:
        if isinstance(cond, FilterGroup):
            return all(counts(inner) for inner in cond.conditions)
        return isinstance(cond, FilterCondition) and cond.field in (
            PROPERTY_VALUES,
            TAG_VALUES,
        )

    return [cond for cond in conditions if counts(cond)]


async def condition_clauses(
    session: AsyncSession,
    dataset_name: str,
    fields: dict[str, FieldSpec],
    conditions: list[ConditionItem],
    context: ActorContext,
) -> list:
    """The WHERE ``conditions`` add to a list of ``dataset_name`` that takes
    ``fields``, with its linked and named_in conditions read through the field
    registry, and the custom fields they name loaded as the task list loads its
    own. A field the list does not take, or an operator its type does not, is a
    400. An installed plug-in names a person by its own reference, as it does in
    every field typed as one."""
    if not conditions:
        return []
    try:
        check_ops(conditions, {name: field.ops for name, field in fields.items()})
        property_ids, plugin_field_ids = properties_service.condition_values(conditions)
    except ValueError:
        raise CodedError(QueryMessages.INVALID_CONDITIONS)
    ctx = FieldContext(
        guild_id=context.guild_id,
        user_id=context.user_id,
        property_definitions=await properties_service.load_definitions_by_ids(
            session, property_ids
        ),
        plugin_fields=await properties_service.filter_fields(session, plugin_field_ids),
        tags=await tags_service.condition_tags(session, conditions),
        tools=context.tools,
    )
    if context.user_id is None:
        fields_registry.read_people(
            dataset_name, conditions, ctx.property_definitions, ctx.tools
        )
    resolved = fields_registry.allowed_fields(dataset_name, ctx)
    model = fields_registry.dataset(dataset_name).model
    # The list's WHERE is a list of clauses, so the filters are read back off
    # the statement they narrow.
    narrowed = apply_filters(
        select(model.id),
        model,
        conditions,
        allowed_fields={
            name: resolved[name] if field.column is None else _matching(field.column)
            for name, field in fields.items()
        },
        joins=fields_registry.joins(dataset_name, ctx),
    ).whereclause
    return [] if narrowed is None else [narrowed]


def _matching(column: Any) -> Callable[[FilterOp, Any], Any]:
    """One column's clause for a condition: an empty ``in_`` matches no row."""

    def clause(op: FilterOp, value: Any) -> Any:
        if op is FilterOp.in_ and not value:
            return false()
        return build_filter_clause(column, op, value)

    return clause
