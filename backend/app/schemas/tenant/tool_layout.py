"""Schemas for how an instance of a tool draws its items: its layouts.

A target has one layout of each kind its tool draws: how it lists its items (a
project's table, board and calendar), and how it shows one of them (its task).
A layout says how things are drawn; what a person narrows a list to and how
they sort it are theirs, not the layout's. A list can offer them presets: named
filters (and, for a table, a sort) that a person picks to start from.

A layout is a tree of registered parts: a ``card`` holds what an item shows, a
``stack`` lays its children out, a ``field`` draws one field, ``properties``
draws every property the item carries and ``plugin`` draws one of an installed
plug-in's parts. A detail layout adds ``section`` and the detail's own parts
(a task's status, dates, comments and the rest). The parts, their props, the kinds
and the built-in field ids are ``Literal``s or enums, so the generated client
carries the same vocabulary the renderer keys by. A property's field is named
``property:<definition id>``, so renaming it keeps every layout that shows it;
a plug-in's is ``plugin:<install id>:<metadata key>``.

A tool plug-in declares its tables' layouts in this same grammar, which the
plug-in contract mirrors (``toolLayouts``), and names its own fields by key.
Validated with ``{TOOL_FIELDS: <the table's field ids>}`` as context, a layout
names those fields in place of a built-in tool's.

A preset holds its tool's filter shape: ``TaskFilterSpec`` on a project's
lists, ``CalendarFilterSpec`` on the initiative's calendar. Each mirrors what
that list's filter controls show rather than the ``conditions`` DSL its
endpoint accepts, so a preset reads back as controls and a copied project can
remap its status ids.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from enum import Enum
from typing import Annotated, Any, Literal, get_args

from pydantic import (
    AfterValidator,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    ValidationInfo,
    ValidatorFunctionWrapHandler,
    WrapValidator,
    field_validator,
    model_validator,
)

from app.core.collection_shapes import FieldDisplay
from app.core.tools import Tool
from app.models.tenant.task import TaskPriority, TaskStatusCategory
from app.schemas.base import SanitizedBaseModel
from app.schemas.query import DateBucket, FilterOp, SortDir
from app.schemas.tenant.property import MAX_PROPERTY_FILTERS
from app.services.marketplace import contract
from app.services.marketplace.manifest_values import (
    IDENTIFIER_CHARS,
    MAX_IDENTIFIER_LENGTH,
    MAX_METADATA_KEY_LENGTH,
    is_metadata_key,
)

#: What one layout may hold. Every part of a tree counts as a
#: node, as does every column.
MAX_NODES = contract.cap("layoutNodes")
MAX_DEPTH = contract.cap("layoutDepth")
MAX_DEFINITION_BYTES = contract.cap("layoutBytes")
MAX_SECTION_TITLE_LENGTH = contract.cap("layoutTitleLength")
#: One plug-in's parts on one task: on a card, or across its detail.
MAX_PLUGIN_PARTS = contract.cap("partsPlacedPerItem")
#: Presets on one list.
MAX_PRESETS = 20
#: Groupings one list offers, and the groups one leaves out.
MAX_GROUPINGS = 50
MAX_HIDDEN_GROUPS = 200
#: The most a board column may be limited to, and columns one board limits.
MAX_COLUMN_LIMIT = 10_000
MAX_LIMITED_COLUMNS = 100

# An assignee list holds user ids as strings beside two tokens that mean
# something only when the list is read: "me" is whoever reads it, "none" a task
# with no assignee. That is what makes a preset, and a link to it, mean the
# same for everyone.
ASSIGNEE_ME = "me"
ASSIGNEE_NONE = "none"

#: The tokens the due filter uses; ``None`` is any date.
DueToken = Literal["overdue", "today", "7_days", "30_days"]

MAX_STATUS_IDS = 50
MAX_ASSIGNEES = 25
MAX_TAG_IDS = 25
MAX_COMMUNITY_IDS = 50

SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
MAX_SLUG_LENGTH = 64
#: What an ``items`` part previews of a row's items.
MAX_PREVIEW_ITEMS = contract.cap("previewItems")
MAX_PREVIEW_FIELDS = contract.cap("previewFields")


class _Strict(SanitizedBaseModel):
    model_config = ConfigDict(extra="forbid")


# -- Filters ------------------------------------------------------------------


class PresetPropertyFilter(_Strict):
    property_id: int
    op: FilterOp = FilterOp.eq
    value: Any = None


class PresetTagFilter(_Strict):
    """A filter on the value of a tag that holds one."""

    tag_id: int
    op: FilterOp = FilterOp.eq
    value: Any = None


class PresetPluginFilter(_Strict):
    """A filter on a plug-in's field, ``plugin:<install id>:<key>``."""

    field: str
    op: FilterOp = FilterOp.eq
    value: Any = None

    @field_validator("field")
    @classmethod
    def _plugin_field(cls, value: str) -> str:
        if not value.startswith(PLUGIN_FIELD_PREFIX):
            raise ValueError("a plug-in field is 'plugin:<id>:<key>'")
        return _named_field(value)


class TaskFilterSpec(_Strict):
    """The task filters a preset holds, the shape every task list filters by.
    Unknown keys are refused."""

    status_ids: list[int] = Field(default_factory=list, max_length=MAX_STATUS_IDS)
    status_categories: list[TaskStatusCategory] = Field(default_factory=list)
    type_ids: list[int] = Field(default_factory=list, max_length=MAX_STATUS_IDS)
    """The project's task types, by id."""
    priorities: list[TaskPriority] = Field(default_factory=list)
    community_ids: list[int] = Field(default_factory=list, max_length=MAX_COMMUNITY_IDS)
    """The communities, for a list that holds several communities' tasks."""
    assignees: list[str] = Field(default_factory=list, max_length=MAX_ASSIGNEES)
    tag_ids: list[int] = Field(default_factory=list, max_length=MAX_TAG_IDS)
    """Only the ones carrying any of these tags."""
    properties: list[PresetPropertyFilter] = Field(
        default_factory=list, max_length=MAX_PROPERTY_FILTERS
    )
    tag_values: list[PresetTagFilter] = Field(
        default_factory=list, max_length=MAX_PROPERTY_FILTERS
    )
    plugins: list[PresetPluginFilter] = Field(
        default_factory=list, max_length=MAX_PROPERTY_FILTERS
    )
    due: DueToken | None = None
    include_archived: bool = False

    @field_validator("assignees")
    @classmethod
    def _validate_assignees(cls, value: list[str]) -> list[str]:
        for entry in value:
            if entry not in (ASSIGNEE_ME, ASSIGNEE_NONE) and not entry.isdigit():
                raise ValueError("assignees entries must be a user id, 'me', or 'none'")
        return value

    @field_validator("status_categories", "priorities")
    @classmethod
    def _dedupe(cls, value: list[Any]) -> list[Any]:
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _field_filters_within_limit(self) -> TaskFilterSpec:
        # Property, tag and plug-in filters share one limit, as a task list
        # does.
        if (
            len(self.properties) + len(self.tag_values) + len(self.plugins)
            > MAX_PROPERTY_FILTERS
        ):
            raise ValueError(
                f"at most {MAX_PROPERTY_FILTERS} property, tag and plug-in filters"
            )
        return self


class CalendarFilterSpec(_Strict):
    """The filters a preset on the initiative's calendar holds: what its tasks
    are, and the properties and tags its events and tasks carry."""

    status_categories: list[TaskStatusCategory] = Field(default_factory=list)
    priorities: list[TaskPriority] = Field(default_factory=list)
    properties: list[PresetPropertyFilter] = Field(
        default_factory=list, max_length=MAX_PROPERTY_FILTERS
    )
    tag_values: list[PresetTagFilter] = Field(
        default_factory=list, max_length=MAX_PROPERTY_FILTERS
    )

    @field_validator("status_categories", "priorities")
    @classmethod
    def _dedupe(cls, value: list[Any]) -> list[Any]:
        return list(dict.fromkeys(value))


# -- Fields -------------------------------------------------------------------


class TaskFieldId(str, Enum):
    """A task's built-in fields, by the ids the renderer keys them by. An enum
    rather than a ``Literal`` so the generated client names the set."""

    title = "title"
    #: Which of the project's task types it is: its icon, or its icon and name.
    type = "type"
    description = "description"
    assignees = "assignees"
    startDate = "startDate"
    dueDate = "dueDate"
    recurrence = "recurrence"
    checklist = "checklist"
    priority = "priority"
    comments = "comments"
    blockers = "blockers"
    tags = "tags"
    #: Who it asks to approve it, and their answers.
    approvals = "approvals"


class FileFieldId(str, Enum):
    """A file's own fields, as a collection's lists and its file detail show
    them."""

    name = "name"
    #: What kind of file it is.
    type = "type"
    size = "size"
    #: When it was added to the collection.
    added = "added"
    created = "created"


class EventDetailFieldId(str, Enum):
    """What an event's detail edits as a field. Its dates, its properties and
    your answer are parts of their own."""

    title = "title"
    description = "description"
    location = "location"
    recurrence = "recurrence"
    attendees = "attendees"
    tags = "tags"


class PostDetailFieldId(str, Enum):
    """What a notice's detail draws as a field. Its title, tags and properties
    are its tool's, in its header; what it says, asks and answers, and when it
    goes up, are parts of their own."""

    tags = "tags"


PROPERTY_FIELD_PREFIX = "property:"
#: A tag's field, by the tag's id: one that holds a value is a field as a
#: property is.
TAG_FIELD_PREFIX = "tag:"
#: The fields named by a row's id: a property's and a tag's.
VALUED_FIELD_PREFIXES = (PROPERTY_FIELD_PREFIX, TAG_FIELD_PREFIX)
PLUGIN_FIELD_PREFIX = "plugin:"
#: The characters a row id is written in.
_DIGITS = frozenset("0123456789")
#: A row id is a Postgres ``integer``: at most ten digits.
_MAX_ID_DIGITS = 10
#: The longest field id a layout names: a plug-in's, ``plugin:<install>:<key>``.
MAX_FIELD_ID_LENGTH = (
    len(PLUGIN_FIELD_PREFIX) + _MAX_ID_DIGITS + 1 + MAX_METADATA_KEY_LENGTH
)


def _is_row_id(value: str) -> bool:
    return (
        0 < len(value) <= _MAX_ID_DIGITS
        and set(value) <= _DIGITS
        and not value.startswith("0")
    )


def valued_field_id(value: Any) -> int | None:
    """The row id a ``property:<id>`` or ``tag:<id>`` field names, else
    None."""
    if isinstance(value, str):
        for prefix in VALUED_FIELD_PREFIXES:
            if value.startswith(prefix) and _is_row_id(
                raw := value.removeprefix(prefix)
            ):
                return int(raw)
    return None


def _named_field(value: str) -> str:
    """``property:<definition id>``, ``tag:<tag id>`` or ``plugin:<install
    id>:<metadata key>``. By id rather than by name, so renaming a property
    or a tag keeps every layout that shows it."""
    if valued_field_id(value) is not None:
        return value
    if value.startswith(PLUGIN_FIELD_PREFIX):
        install, _, key = value.removeprefix(PLUGIN_FIELD_PREFIX).partition(":")
        if _is_row_id(install) and is_metadata_key(key):
            return value
    raise ValueError(
        "a field is a built-in field id, 'property:<id>', 'tag:<id>' or"
        " 'plugin:<id>:<key>'"
    )


def _property_field(value: str) -> str:
    """``property:<definition id>`` or ``tag:<tag id>``."""
    if valued_field_id(value) is not None:
        return value
    raise ValueError("a property's field is 'property:<id>', a tag's 'tag:<id>'")


#: The validation context key that names the fields a tool plug-in's table
#: has: given, a layout names those and nothing else.
TOOL_FIELDS = "tool_fields"


def _tool_field(
    value: Any, handler: ValidatorFunctionWrapHandler, info: ValidationInfo
) -> Any:
    """A field a tool plug-in's table has, where the context names them;
    otherwise the id the type itself takes."""
    fields = (info.context or {}).get(TOOL_FIELDS)
    if fields is None:
        return handler(value)
    if isinstance(value, str) and value in fields:
        return value
    raise ValueError(f"{value!r} is not a field of this table")


#: A field id that is a tool plug-in's field where the context names them.
_ToolField = WrapValidator(_tool_field)

NamedFieldId = Annotated[str, AfterValidator(_named_field)]
PropertyFieldId = Annotated[str, AfterValidator(_property_field)]
CardFieldId = Annotated[TaskFieldId | FileFieldId | NamedFieldId, _ToolField]


#: The characters a built-in field's name is written in.
_FIELD_NAME = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_")


def _grouping_field(value: str) -> str:
    """A built-in field's name, ``property:<id>`` or ``tag:<id>``. Whether
    the list's items can be grouped by it is the field registry's answer,
    asked when the layout is written."""
    if valued_field_id(value) is not None:
        return value
    if 0 < len(value) <= 64 and set(value) <= _FIELD_NAME:
        return value
    raise ValueError("a grouping is a field's name, 'property:<id>' or 'tag:<id>'")


#: What a list is grouped by: a field of what it lists, a custom property or
#: a tag.
GroupingField = Annotated[str, AfterValidator(_grouping_field)]


# The built-in fields each place draws, named for the generated client.
_COLUMNS = {
    "title",
    "type",
    "assignees",
    "startDate",
    "dueDate",
    "priority",
    "tags",
    "comments",
    "approvals",
}
_PAGE = {
    "title",
    "type",
    "description",
    "assignees",
    "checklist",
    "priority",
    "recurrence",
    "tags",
    "approvals",
}

#: What a table draws as a column: the rest of a task (its checklist, how it
#: repeats) sits in the title's cell.
TaskColumnFieldId = Enum(
    "TaskColumnFieldId",
    {f.name: f.value for f in TaskFieldId if f.value in _COLUMNS},
    type=str,
)
#: What a task's layout edits as a field, beside a property or a plug-in's.
#: Its status and its dates are parts of their own, and its counts are a
#: card's.
TaskDetailFieldId = Enum(
    "TaskDetailFieldId",
    {f.name: f.value for f in TaskFieldId if f.value in _PAGE},
    type=str,
)
ColumnFieldId = Annotated[TaskColumnFieldId | FileFieldId | NamedFieldId, _ToolField]
DetailFieldId = Annotated[
    TaskDetailFieldId
    | EventDetailFieldId
    | PostDetailFieldId
    | FileFieldId
    | NamedFieldId,
    _ToolField,
]
#: The field a list's look is for.
DisplayFieldId = Annotated[PropertyFieldId, _ToolField]
#: The colour field a card is drawn in.
TintFieldId = Annotated[NamedFieldId, _ToolField]


def _part_id(value: str) -> str:
    """One of a plug-in's parts, by the id its manifest gives it."""
    if not 0 < len(value) <= MAX_IDENTIFIER_LENGTH or not set(value) <= set(
        IDENTIFIER_CHARS
    ):
        raise ValueError("a part is named by its manifest id")
    return value


# -- Parts --------------------------------------------------------------------


def _unset(value: Any) -> bool:
    return value is None


class StackProps(_Strict):
    direction: Literal["column", "row"] | None = None
    gap: Literal["xs", "sm"] | None = None
    wrap: bool | None = None
    align: Literal["start", "center"] | None = None
    """Items keep their own width rather than filling the column: along its start, or
    centered in it with their text centered too."""
    tone: Literal["muted"] | None = None


class FieldProps(_Strict):
    field: CardFieldId


class CardProps(_Strict):
    tint: TintFieldId | None = None
    """A color field of the row, which the card is drawn in. A row with no color draws
    plain."""


class CardPart(_Strict):
    type: Literal["card"]
    props: CardProps | None = Field(default=None, exclude_if=_unset)
    children: list[CardChild] = Field(default_factory=list)


class StackPart(_Strict):
    type: Literal["stack"]
    props: StackProps | None = None
    children: list[CardChild] = Field(default_factory=list)


class FieldPart(_Strict):
    type: Literal["field"]
    props: FieldProps


class PropertiesPart(_Strict):
    """Every property the item carries, in its own order."""

    type: Literal["properties"]


class PluginPartProps(_Strict):
    plugin: int = Field(gt=0)
    """The install, as the community's plug-in routes name it."""
    part: Annotated[str, AfterValidator(_part_id)]


class PluginPart(_Strict):
    """One of an installed plug-in's parts, drawn as its manifest builds it.
    A part the install no longer declares draws nothing."""

    type: Literal["plugin"]
    props: PluginPartProps


#: What an item part names in the item table it previews: that table's
#: fields, which the card's own table does not hold.
_ItemKey = Annotated[str, Field(min_length=1, max_length=MAX_FIELD_ID_LENGTH)]


class ItemsProps(_Strict):
    item: _ItemKey
    """The item table directly under the row's, by its key."""
    fields: list[_ItemKey] = Field(min_length=1, max_length=MAX_PREVIEW_FIELDS)
    """Its fields each preview shows, in order."""
    limit: int = Field(ge=1, le=MAX_PREVIEW_ITEMS)
    """How many of the row's items it shows at most."""
    tint: _ItemKey | None = None
    """A colour field of the item table, which each preview is drawn in."""


class ItemsPart(_Strict):
    """The row's first items of one item table, in their own order, each drawn
    small with the fields ``fields`` names."""

    type: Literal["items"]
    props: ItemsProps


CardChild = Annotated[
    CardPart | StackPart | FieldPart | PropertiesPart | PluginPart | ItemsPart,
    Field(discriminator="type"),
]

CardPart.model_rebuild()
StackPart.model_rebuild()


class DetailFieldProps(_Strict):
    field: DetailFieldId
    required: bool | None = Field(default=None, exclude_if=_unset)
    """Whether a person must fill it in to add the item, and can't empty
    it afterwards."""


class DetailFieldPart(_Strict):
    type: Literal["field"]
    props: DetailFieldProps


class SectionProps(_Strict):
    title: str | None = Field(default=None, max_length=MAX_SECTION_TITLE_LENGTH)
    """The initiative's own words, drawn as written."""
    collapsed: bool | None = None
    """Drawn folded until the reader opens it."""


class SectionPart(_Strict):
    """A bordered group of a detail layout's parts."""

    type: Literal["section"]
    props: SectionProps | None = None
    children: list[DetailPart] = Field(default_factory=list)


class DetailStackPart(_Strict):
    type: Literal["stack"]
    props: StackProps | None = None
    children: list[DetailPart] = Field(default_factory=list)


#: The parts a detail draws as its own, which edit or show more than one
#: field: a task's status, who made it, its read-only notice, its case and its
#: comments; an event's answer; a picture itself, where it came from and its
#: versions; a notice's body, schedule, reactions and poll;
#: and any item's dates, menu and relations. Which of them a kind of
#: detail draws is ``app.services.tenant.tool_layouts.DETAIL_PARTS``.
OwnPartType = Literal[
    "status",
    "dates",
    "byline",
    "notice",
    "actions",
    "relations",
    "case",
    "comments",
    "rsvp",
    "body",
    "schedule",
    "reactions",
    "poll",
]


class OwnPartProps(_Strict):
    required: bool | None = Field(default=None, exclude_if=_unset)
    """As a field's: a part that edits a value a person fills in (a task's dates) can be
    required."""


class OwnPart(_Strict):
    """One of a detail's own parts."""

    type: OwnPartType
    props: OwnPartProps | None = Field(default=None, exclude_if=_unset)


#: How a form part names its form among the keys a layout requires.
FORM_PART_PREFIX = "form:"


class FormPartProps(_Strict):
    form: int = Field(gt=0)
    """The form the item's people fill in about it."""
    required: bool | None = Field(default=None, exclude_if=_unset)
    """A person adding the item fills the form in, and the item shows it as missing
    until it has a response that counts."""


class FormPart(_Strict):
    """A form, filled in about the item: the item's responses to it, and Fill
    in for a reader of the form."""

    type: Literal["form"]
    props: FormPartProps


DetailPart = Annotated[
    DetailStackPart
    | SectionPart
    | DetailFieldPart
    | PropertiesPart
    | PluginPart
    | OwnPart
    | FormPart,
    Field(discriminator="type"),
]

SectionPart.model_rebuild()
DetailStackPart.model_rebuild()


def parts_of(part: Any, depth: int = 1) -> Iterable[tuple[Any, int]]:
    """Every part in a tree, with its depth."""
    yield part, depth
    if isinstance(part, (CardPart, StackPart, DetailStackPart, SectionPart)):
        for child in part.children:
            yield from parts_of(child, depth + 1)


def too_large(stored: dict[str, Any], roots: list[Any], loose: int) -> bool:
    """Whether a layout holds more nodes, nests deeper or takes more bytes
    than one may. ``loose`` is the nodes outside any tree (columns)."""
    found = [each for root in roots for each in parts_of(root)]
    return (
        len(found) + loose > MAX_NODES
        or max((depth for _, depth in found), default=0) > MAX_DEPTH
        or len(json.dumps(stored).encode()) > MAX_DEFINITION_BYTES
    )


# -- Definitions --------------------------------------------------------------

#: Every way a layout can list a tool's items; which of them a tool draws is
#: ``app.core.tools.LIST_LAYOUTS``.
ListLayoutKind = Literal[
    "table", "board", "gantt", "calendar", "masonry", "grid", "rows", "timeline"
]
#: Every kind of thing a detail layout shows one of; which a tool holds is
#: ``app.core.tools.DETAIL_LAYOUTS``.
DetailLayoutKind = Literal["task", "calendar_event", "post", "file"]


#: What a table can be sorted by, as the task list takes it.
TaskSortField = Literal[
    "title",
    "due_date",
    "start_date",
    "date_group",
    "priority",
    "status_position",
    "tag_name",
]


class PresetSort(_Strict):
    field: Annotated[TaskSortField, _ToolField]
    """The field to sort by."""
    dir: SortDir = SortDir.asc


#: A preset's name in each language a tool plug-in ships it in.
_PresetNames = dict[
    Annotated[str, Field(min_length=1, max_length=35)],
    Annotated[str, Field(min_length=1, max_length=100)],
]


class LayoutPreset(_Strict):
    """Filters, and for a table a sort, that a person can pick to start from.
    Picking one makes them that person's own."""

    name: Annotated[str, Field(min_length=1, max_length=100)] | _PresetNames | None = (
        None
    )
    """Its name. Absent for one shipped with the app that nobody renamed."""
    slug: str = Field(min_length=1, max_length=MAX_SLUG_LENGTH, pattern=SLUG_PATTERN)
    """What a link to the preset carries; kept when it is renamed."""
    filters: TaskFilterSpec | CalendarFilterSpec = Field(default_factory=TaskFilterSpec)
    """What it narrows the list to, as the tool's own list takes it."""
    sort: list[PresetSort] = Field(
        default_factory=list, max_length=len(get_args(TaskSortField))
    )


class LayoutGrouping(_Strict):
    """One way a list offers to group its tasks, and the groups it leaves out
    while grouped by it."""

    field: GroupingField
    bucket: DateBucket | None = None
    """For a date, the bucket of the calendar it groups by."""
    hidden: list[Annotated[str, Field(max_length=MAX_SLUG_LENGTH)]] = Field(
        default_factory=list, max_length=MAX_HIDDEN_GROUPS
    )
    """Each by its key: a status's, a person's or a tag's id, an option, a bucket's
    first day, or "" for the tasks with none."""


class DisplayFrom(_Strict):
    """A look read from the row: a select field of it, each of whose options
    is a look the drawn field has, so each row keeps its own."""

    model_config = ConfigDict(
        extra="forbid", validate_by_name=True, serialize_by_alias=True
    )

    from_: Annotated[NamedFieldId, _ToolField] = Field(alias="from")


class ColumnLimit(_Strict):
    """How many open tasks one board column takes from a person."""

    status_id: int
    limit: int = Field(ge=1, le=MAX_COLUMN_LIMIT)


class ListLayoutDefinition(_Strict):
    """How a list draws its items, and the presets and groupings it offers.
    What it leaves out is drawn as shipped: a board with no ``card`` draws the
    shipped card, a table with no ``columns`` the shipped columns, a list with
    no ``presets`` the shipped presets and none with no ``groupings`` every
    field of what it lists that groups without a bucket."""

    card: CardPart | None = None
    columns: list[ColumnFieldId] | None = None
    presets: list[LayoutPreset] | None = Field(default=None, max_length=MAX_PRESETS)
    groupings: list[LayoutGrouping] | None = Field(
        default=None, max_length=MAX_GROUPINGS
    )
    group_by: GroupingField | None = None
    """What everyone starts grouped by, one of the groupings the list offers; none
    starts ungrouped. A person's own choice is kept over it."""
    limits: list[ColumnLimit] | None = Field(
        default=None, max_length=MAX_LIMITED_COLUMNS
    )
    """A board's columns that take at most so many open tasks."""
    hidden: bool | None = None
    """Left out of the list's menu; none keeps what its tool ships."""
    displays: dict[DisplayFieldId, FieldDisplay | DisplayFrom] | None = Field(
        default=None, max_length=MAX_NODES
    )
    """How each scale or counter it shows is drawn, by the field's ``property:<id>``, or
    the select field of the row that names its look. One with none is drawn as a number.
    """

    @model_validator(mode="after")
    def _offers_what_it_starts_on(self) -> ListLayoutDefinition:
        # With no groupings of its own, what a list offers is the registry's
        # answer, which the write checks against.
        offered = [grouping.field for grouping in self.groupings or ()]
        if len(set(offered)) != len(offered):
            raise ValueError("each grouping is offered once")
        if (
            self.groupings is not None
            and self.group_by is not None
            and self.group_by not in offered
        ):
            raise ValueError("a list starts grouped by a grouping it offers")
        limited = [entry.status_id for entry in self.limits or ()]
        if len(set(limited)) != len(limited):
            raise ValueError("each column is limited once")
        return self

    @field_validator("presets")
    @classmethod
    def _one_preset_per_slug(
        cls, value: list[LayoutPreset] | None
    ) -> list[LayoutPreset] | None:
        slugs = [preset.slug for preset in value or ()]
        if len(set(slugs)) != len(slugs):
            raise ValueError("each preset needs its own slug")
        return value


class DetailLayoutDefinition(_Strict):
    """How one task (or event) is shown on its own, in three regions, each its
    parts in order. A region it leaves out is drawn as shipped; what it places
    nowhere is not shown."""

    header: list[DetailPart] | None = None
    main: list[DetailPart] | None = None
    side: list[DetailPart] | None = None


# -- Requests -----------------------------------------------------------------


class ListLayoutWrite(_Strict):
    kind: ListLayoutKind
    definition: ListLayoutDefinition


class DetailLayoutWrite(_Strict):
    kind: DetailLayoutKind
    task_type_id: int | None = Field(default=None, gt=0)
    """The type of task a project's task page is for; required there, and
    nowhere else."""
    definition: DetailLayoutDefinition


#: One layout as it is changed.
ToolLayoutWrite = Annotated[
    ListLayoutWrite | DetailLayoutWrite, Field(discriminator="kind")
]


def _plugin_kind(value: str) -> str:
    """A tool plug-in's kind: its key, ``.`` and its uid in lower case."""
    from app.db.plugin_tools import is_plugin_kind

    if not is_plugin_kind(value):
        raise ValueError("not a tool plug-in's kind")
    return value


#: The kind of a tool plug-in's table: what its rows' page is laid out as.
ToolPluginKind = Annotated[str, AfterValidator(_plugin_kind)]


class ToolPluginLayoutWrite(_Strict):
    """One of a tool plug-in's table's layouts as it is changed: a list by its
    kind, or its rows' page by the table's. It names the table's own fields,
    so the table's declaration checks it, where the target is known."""

    kind: ListLayoutKind | ToolPluginKind
    definition: dict[str, Any]


#: A layout as a request changes it: an Initiative tool's, or a tool
#: plug-in's.
LayoutWrite = ToolLayoutWrite | ToolPluginLayoutWrite


class ToolLayoutDefaultWrite(_Strict):
    """The list a target opens on."""

    kind: ListLayoutKind


# -- Responses ----------------------------------------------------------------


class ListLayoutRead(SanitizedBaseModel):
    """One way a target lists its items: as shipped until it is changed."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    kind: ListLayoutKind
    is_default: bool
    """Whether the list opens on it."""
    hidden: bool = False
    """Whether its menu leaves it out."""
    definition: ListLayoutDefinition
    updated_at: datetime | None = None
    """When it was last changed; ``null`` as shipped."""


class DetailLayoutRead(SanitizedBaseModel):
    """How a target shows one of its items: as shipped until it is changed."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    kind: DetailLayoutKind
    task_type_id: int | None = None
    """The type of task a project's task page is for; ``null`` for every other page."""
    task_type_name: str | None = None
    definition: DetailLayoutDefinition
    updated_at: datetime | None = None
    """When it was last changed; None as shipped."""


class ToolPluginDetailLayoutRead(SanitizedBaseModel):
    """How a tool plug-in's table shows one of its rows, named by the table's
    kind: as its plug-in ships it until it is changed."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    kind: ToolPluginKind
    definition: DetailLayoutDefinition
    updated_at: datetime | None = None
    """When it was last changed; None as shipped."""


_LIST_KINDS = frozenset(get_args(ListLayoutKind))


def _layout_shape(value: Any) -> str:
    """Which of a target's layouts ``value`` is: a list, an Initiative
    tool's item's page, or a tool plug-in's table's rows' page."""
    kind = (
        value.get("kind") if isinstance(value, dict) else getattr(value, "kind", None)
    )
    if kind in _LIST_KINDS:
        return "list"
    return "plugin" if isinstance(kind, str) and "." in kind else "detail"


#: One of a target's layouts.
ToolLayoutRead = Annotated[
    Annotated[ListLayoutRead, Tag("list")]
    | Annotated[DetailLayoutRead, Tag("detail")]
    | Annotated[ToolPluginDetailLayoutRead, Tag("plugin")],
    Discriminator(_layout_shape),
]


class ToolLayoutSetRead(SanitizedBaseModel):
    """A target's layouts, one of each kind its tool draws: its lists, then its
    items, in the order the tool names them."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    layouts: list[ToolLayoutRead]
    can_configure: bool
    """Whether the reader may change them."""


class InitiativeToolLayoutsRead(ToolLayoutSetRead):
    """One instance's layouts, as its initiative's list of them shows them."""

    tool: Tool
    tool_id: int
    name: str
    """The instance's own name."""
