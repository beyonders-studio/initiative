"""Shared query schemas for filtering, sorting, and pagination."""

from __future__ import annotations

from collections.abc import Sequence
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal

from pydantic import (
    ConfigDict,
    PrivateAttr,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from app.core.identity_boundary import (
    current_install_boundary,
    names_withheld,
    responding_to_install,
)
from app.core.relationships import Direction, RelationshipType
from app.core.tools import CONTENT_KINDS
from app.models.platform.identity_ref import IdentityEntity
from app.schemas.base import SanitizedBaseModel

if TYPE_CHECKING:
    from app.services.fields.grouping import Grouping


class FilterOp(str, Enum):
    """Comparison operators for filter conditions.

    Negation is handled by the ``negate`` flag on FilterCondition,
    not by separate operators.
    """

    eq = "eq"
    lt = "lt"
    lte = "lte"
    gt = "gt"
    gte = "gte"
    in_ = "in_"
    ilike = "ilike"
    is_null = "is_null"


class DateBucket(str, Enum):
    """What a date is grouped by: the calendar's day, week, month, quarter or year it
    falls in. A week starts on Monday."""

    day = "day"
    week = "week"
    month = "month"
    quarter = "quarter"
    year = "year"


class GroupRead(SanitizedBaseModel):
    """One group of a grouped list."""

    key: str
    """What names it: a row id (a status's, a tag's, a person's), an option, a bucket's
    first day, or ``""`` for the rows with no value."""
    label: str | None = None
    """What it is called, where that is somebody's text, such as a tag's name; ``null``
    for one whose name depends on the reader's language."""


class GroupsResponse(SanitizedBaseModel):
    """A list's groups by one field, and the groups each row is in.

    Grouped by a person, a key is their id. An installed plug-in reads its own
    reference for them instead, in ``groups`` and ``rows`` alike, and their
    name only where it reads people's names, as wherever else it reads a
    person.
    """

    groups: list[GroupRead]
    """Every group, in the order the list shows them: the ones a row is in, and the ones
    a closed vocabulary has whether or not one is."""
    rows: dict[int, list[str]]
    """The keys of the groups each row is in, by row id. A row that is in none is in the
    ``""`` group."""
    #: Whether each key but ``""`` is a person's id.
    _people: bool = PrivateAttr(default=False)

    @classmethod
    def of(cls, grouping: Grouping) -> GroupsResponse:
        """The groups ``grouping`` lists, and those each of its rows is in."""
        response = cls(
            groups=[GroupRead(key=g.key, label=g.label) for g in grouping.listed()],
            rows={
                row_id: [group.key for group in held]
                for row_id, held in grouping.groups.items()
                if held
            },
        )
        response._people = grouping.people
        return response

    # Left unannotated, so the published schema stays the fields'.
    @model_serializer(mode="wrap")
    def _people_for_install(self, handler: SerializerFunctionWrapHandler):
        served = handler(self)
        boundary = current_install_boundary() if responding_to_install() else None
        if not self._people or boundary is None:
            return served

        def told(key: str) -> str:
            return key and boundary.mark(IdentityEntity.user, int(key))

        withheld = names_withheld()
        served["groups"] = [
            {**group, "key": told(group["key"])} | ({"label": None} if withheld else {})
            for group in served["groups"]
        ]
        served["rows"] = {
            row_id: [told(key) for key in keys]
            for row_id, keys in served["rows"].items()
        }
        return served


class SortDir(str, Enum):
    asc = "asc"
    desc = "desc"


class FilterCondition(SanitizedBaseModel):
    """A single field comparison.

    Set ``negate=True`` to invert the result::

        # name != 'bob'
        FilterCondition(field="name", value="bob", negate=True)

        # priority NOT IN ('low', 'medium')
        FilterCondition(field="priority", op=FilterOp.in_, value=["low", "medium"], negate=True)
    """

    field: str
    """The field to compare. ``GET /fields/{dataset}`` lists them."""
    op: FilterOp = FilterOp.eq
    """How to compare."""
    value: Any = None
    """What to compare with: a list for ``in_``, true or false for ``is_null``."""
    negate: bool = False
    """Match what this leaves out instead."""


class FilterGroup(SanitizedBaseModel):
    """Group of conditions combined with AND or OR logic.

    Set ``negate=True`` to invert the entire group::

        # NOT (status = 'archived' OR status = 'deleted')
        FilterGroup(
            logic="or",
            negate=True,
            conditions=[
                FilterCondition(field="status", value="archived"),
                FilterCondition(field="status", value="deleted"),
            ],
        )

    Groups can be nested::

        # is_active = true AND (role = 'operator' OR role = 'owner')
        FilterGroup(
            logic="and",
            conditions=[
                FilterCondition(field="is_active", value=True),
                FilterGroup(
                    logic="or",
                    conditions=[
                        FilterCondition(field="role", value="operator"),
                        FilterCondition(field="role", value="owner"),
                    ],
                ),
            ],
        )
    """

    logic: Literal["and", "or"] = "and"
    """Whether all of them have to match, or any."""
    negate: bool = False
    """Match what this leaves out instead."""
    conditions: list[FilterCondition | FilterGroup | FilterLinked | FilterNamedIn]
    """The conditions, groups included."""


class LinkedItems(SanitizedBaseModel):
    """The items a ``linked`` condition reaches: those of ``kind`` that match
    ``conditions``, which name that kind's own fields."""

    kind: str
    """The kind of the linked items."""
    type: RelationshipType
    """The kind of link."""
    direction: Direction = "both"
    """Which end the row is at: ``outbound`` where the link runs from it (the
    row is part of the item), ``inbound`` where it runs to it, or either."""
    conditions: list[FilterCondition | FilterGroup] = []
    """What the linked items have to match, all of it."""


class FilterLinked(SanitizedBaseModel):
    """A row with a live link of ``type``, at either end unless a
    ``direction`` says which, to an item that matches its own conditions::

        # depends on, or is depended on by, a task in project 4
        FilterLinked(
            linked=LinkedItems(
                kind="task",
                type=RelationshipType.depends_on,
                conditions=[FilterCondition(field="project_id", value=4)],
            )
        )
    """

    linked: LinkedItems
    """What it is linked to."""
    negate: bool = False
    """Match what this leaves out instead."""

    @property
    def other(self) -> LinkedItems:
        return self.linked


class NamingItems(SanitizedBaseModel):
    """The items a ``named_in`` condition reads: those of ``kind`` that match
    ``conditions``, whose number tag ``tag_id`` or number property
    ``property_id`` holds a row's id."""

    kind: str
    """The kind of the items that name it."""
    tag_id: int | None = None
    """Their number tag that holds the id."""
    property_id: int | None = None
    """Or their number property that holds it."""
    conditions: list[FilterCondition | FilterGroup] = []
    """What those items have to match, all of it."""

    @model_validator(mode="after")
    def _one_field(self) -> NamingItems:
        if (self.tag_id is None) == (self.property_id is None):
            raise ValueError("named_in names a tag_id or a property_id")
        return self


class FilterNamedIn(SanitizedBaseModel):
    """A row whose id is the value of a number tag or property on an item
    that matches its own conditions::

        # tasks an "Idea" tag (tag 31) names on a task in initiative 7
        FilterNamedIn(
            named_in=NamingItems(
                kind="task",
                tag_id=31,
                conditions=[
                    FilterCondition(field="initiative_ids", op=FilterOp.in_, value=[7])
                ],
            )
        )
    """

    named_in: NamingItems
    """What names it."""
    negate: bool = False
    """Match what this leaves out instead."""

    @property
    def other(self) -> NamingItems:
        return self.named_in


#: A condition on another kind's items: one join, read as the reader.
JoinCondition = FilterLinked | FilterNamedIn
#: One item of a list's ``conditions``.
ConditionItem = FilterCondition | FilterGroup | FilterLinked | FilterNamedIn

FilterGroup.model_rebuild()


#: What every list's ``conditions`` takes beyond fields and groups, for each
#: description of the parameter.
CONDITION_FORMS = (
    'A tag\'s value is {"field": "tag_values", "op": "eq", "value": {"tag_id": '
    '<id>, "value": <value>}}, and a property\'s {"field": "property_values", '
    '"op": "eq", "value": {"property_id": <id>, "value": <value>}}, five of '
    "them at most. "
    'A date value may be {"relative": <days>}: whole days from now, negative '
    'for the past. {"linked": {"kind": <kind>, "type": <link type>, '
    '"conditions": [...]}} matches a row with a live link of that type, at '
    "either end, to an item of that kind matching those conditions, and "
    '"direction": "outbound" beside "type" only where the link runs from the '
    'row (it is part_of the item), "inbound" only where it runs to it; '
    '{"named_in": {"kind": <kind>, "tag_id": <id>, "conditions": [...]}}, or '
    '"property_id" for a property, matches a row whose id is that number tag\'s '
    "or property's value on an item of that "
    'kind matching them. Both take "negate"; their conditions name the other '
    "kind's fields and hold no linked or named_in. A kind is one of "
    f"{', '.join(CONTENT_KINDS)} or an installed tool's; a link type one of "
    f"{', '.join(t.value for t in RelationshipType)}."
)


#: How a list's ``sort`` is written, for a parameter's description.
SORT_FORM = (
    "Several are separated by commas, first to last; a minus orders one descending "
    "(`-updated_at`)."
)


class SortField(SanitizedBaseModel):
    field: str
    dir: SortDir = SortDir.asc


class ItemList[T](SanitizedBaseModel):
    """A whole list. One that comes in pages is a :class:`PageMeta`."""

    items: Sequence[T]


class PageMeta(SanitizedBaseModel):
    """The page fields of every paginated list response — the keys
    ``app.db.query.build_paginated_response`` fills. A subclass declares its
    ``items`` and any extras."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    total_count: int
    """How many there are on every page together."""
    page: int
    """This page, from 1."""
    page_size: int
    """The most a page holds."""
    has_next: bool
    """Whether there is a page after this one."""
    has_prev: bool
    """Whether there is a page before this one."""
