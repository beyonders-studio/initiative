"""How an instance of a tool lists what it holds, and shows one of them: its
layouts, as shipped and as each is changed.

A target is one instance of a tool (a project) or, for a tool the initiative
shares, the initiative itself (its calendar). It has one layout of each kind
its tool draws: each way it lists what it holds, and its detail.
Each is drawn as shipped until it is changed, and stored when it is, on its
own; so is the list the target opens on. A project's lists also hold the
presets they offer.

A tool plug-in's table is laid out the same way: its lists and its rows' page
are the ones its plug-in declares, drawn as shipped until they are changed,
and each change is held to the table's declaration
(``app.services.marketplace.tool_plugins``).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy import Text, cast
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import col, delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import CodedError
from app.core.messages import TaskTypeMessages, ToolLayoutMessages
from app.core.tool_set import BUILTIN_TOOLS, ToolSet
from app.core.tools import (
    DETAIL_LAYOUTS,
    LAYOUT_DEFAULT,
    LAYOUT_KIND_TARGETS,
    LIST_LAYOUTS,
    LISTS_HIDDEN_AS_SHIPPED,
    TYPED_DETAILS,
    Tool,
)
from app.db.advisory_locks import LockNamespace, advisory_lock
from app.db.query import ids_in
from app.db.session import require_guild_context, routed_tools
from app.db.tool_rows import locate
from app.models.tenant.metadata import MetadataDefinition, MetadataType
from app.models.tenant.tag import Tag
from app.models.tenant.task import TaskType
from app.models.tenant.tool_layout import ToolLayout
from app.schemas.tenant.tool_layout import (
    ASSIGNEE_ME,
    ASSIGNEE_NONE,
    FORM_PART_PREFIX,
    MAX_PLUGIN_PARTS,
    PLUGIN_FIELD_PREFIX,
    PROPERTY_FIELD_PREFIX,
    TAG_FIELD_PREFIX,
    TOOL_FIELDS,
    VALUED_FIELD_PREFIXES,
    CalendarFilterSpec,
    CardPart,
    DetailFieldPart,
    DetailLayoutDefinition,
    DetailLayoutRead,
    DetailLayoutWrite,
    DisplayFrom,
    EventDetailFieldId,
    FieldPart,
    FileFieldId,
    ItemsPart,
    ListLayoutDefinition,
    ListLayoutRead,
    ListLayoutWrite,
    PluginPart,
    PostDetailFieldId,
    TaskDetailFieldId,
    TaskFieldId,
    TaskFilterSpec,
    ToolLayoutDefaultWrite,
    ToolLayoutRead,
    ToolLayoutWrite,
    ToolPluginDetailLayoutRead,
    ToolPluginLayoutWrite,
    parts_of,
    too_large,
)
from app.services.marketplace.manifest_values import ListingDefinitionError
from app.services.marketplace.tool_plugins import (
    TOOL_LIST_LAYOUTS,
    TableFields,
    detail_layout,
    list_layout,
    table_fields,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.services.import_engine.context import ImportContext

#: The parts any detail lays out with.
_LAYOUT_PARTS = frozenset({"stack", "section", "field", "properties"})

#: The parts each kind of detail draws. A detail with ``plugin`` draws plug-ins.
DETAIL_PARTS: dict[str, frozenset[str]] = {
    "task": _LAYOUT_PARTS
    | {
        "plugin",
        "form",
        "status",
        "dates",
        "byline",
        "notice",
        "actions",
        "relations",
        "case",
        "comments",
    },
    "calendar_event": _LAYOUT_PARTS
    | {"plugin", "dates", "rsvp", "actions", "relations"},
    "post": _LAYOUT_PARTS
    | {
        "plugin",
        "form",
        "byline",
        "schedule",
        "body",
        "reactions",
        "poll",
        "relations",
        "comments",
    },
    #: A file opened from a collection: its own fields, which it does not
    #: edit, and the collection's fields and the initiative's properties.
    "file": _LAYOUT_PARTS | {"form"},
}

#: The built-in fields each kind of detail edits.
DETAIL_FIELDS: dict[str, frozenset[str]] = {
    "task": frozenset(field.value for field in TaskDetailFieldId),
    "calendar_event": frozenset(field.value for field in EventDetailFieldId),
    "post": frozenset(field.value for field in PostDetailFieldId),
    "file": frozenset(field.value for field in FileFieldId),
}


#: What a person fills in on each kind of detail that can require it: its
#: built-in fields, and its parts that edit one (a task's dates, as one). Any
#: of its properties can be required there too. A title is always required;
#: what is never empty (a task's type, status and priority, an event's dates),
#: what a plug-in fills and what nobody fills (who made it, when) cannot be.
REQUIREABLE: dict[str, frozenset[str]] = {
    "task": frozenset(
        {
            "description",
            "assignees",
            "checklist",
            "recurrence",
            "tags",
            "dates",
            "approvals",
        }
    ),
    "calendar_event": frozenset(
        {"description", "location", "recurrence", "attendees", "tags"}
    ),
    "post": frozenset({"tags"}),
    #: A collection's file page requires the collection's own metadata alone.
    "file": frozenset(),
}


def required_keys(definition: Mapping[str, Any]) -> list[str]:
    """What a stored detail layout requires, in the order it places them: a
    field by its id, a part by its type."""
    found: list[str] = []

    def walk(nodes: Any) -> None:
        for node in nodes or ():
            if not isinstance(node, dict):
                continue
            props = node.get("props") or {}
            if props.get("required"):
                kind = node.get("type")
                found.append(
                    str(props.get("field"))
                    if kind == "field"
                    else f"{FORM_PART_PREFIX}{props.get('form')}"
                    if kind == "form"
                    else str(kind)
                )
            walk(node.get("children"))

    for region in ("header", "main", "side"):
        walk(definition.get(region))
    return list(dict.fromkeys(found))


def _requireable(kind: str, key: str) -> bool:
    if key.startswith(FORM_PART_PREFIX):
        return "form" in DETAIL_PARTS.get(kind, ())
    return kind in REQUIREABLE and (
        key in REQUIREABLE[kind] or key.startswith(VALUED_FIELD_PREFIXES)
    )


@dataclass(frozen=True)
class Target:
    """What a set of layouts is for."""

    #: A ``LAYOUT_TARGETS`` value: a tool, or a kind inside one that lays out
    #: what it holds (a collection).
    tool: str
    #: The instance, or None for the initiative's shared tool.
    tool_id: int | None
    initiative_id: int

    def __post_init__(self) -> None:
        # A Tool member is held as the value it is stored as.
        object.__setattr__(self, "tool", getattr(self.tool, "value", self.tool))


@dataclass(frozen=True)
class Drawn:
    """What a target draws: the ways it lists what it holds, in order, those
    hidden until it shows them, and its details. A tool plug-in's table names
    its own fields (``table``)."""

    lists: tuple[str, ...]
    details: tuple[str, ...]
    hidden_as_shipped: frozenset[str] = frozenset()
    table: TableFields | None = None


def drawn(tool: str, tools: ToolSet = BUILTIN_TOOLS) -> Drawn:
    """What ``tool`` draws in a community with ``tools``: an Initiative tool's
    record, or a tool plug-in's table's declaration (its lists, and its rows'
    page by its kind)."""
    located = locate(tools, tool)
    if located is not None:
        declared = located.declared
        return Drawn(
            lists=tuple(entry["kind"] for entry in declared["layouts"]["lists"]),
            details=(tool,),
            table=table_fields(located.tool.declaration, declared["key"]),
        )
    return Drawn(
        LIST_LAYOUTS.get(tool, ()),
        DETAIL_LAYOUTS.get(tool, ()),
        LISTS_HIDDEN_AS_SHIPPED.get(tool, frozenset()),
    )


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _of(target: Target) -> tuple[Any, ...]:
    return (
        ToolLayout.initiative_id == target.initiative_id,
        ToolLayout.tool == target.tool,
        col(ToolLayout.tool_id).is_not_distinct_from(target.tool_id),
    )


async def list_rows(session: AsyncSession, target: Target) -> list[ToolLayout]:
    rows = await session.exec(select(ToolLayout).where(*_of(target)))
    return list(rows.all())


async def rows_by_instance(
    session: AsyncSession, initiative_id: int, tool: Tool, tool_ids: list[int]
) -> dict[int, list[ToolLayout]]:
    """The stored rows of several instances of one tool, in one read. An
    instance with nothing stored is absent."""
    if not tool_ids:
        return {}
    rows = await session.exec(
        select(ToolLayout).where(
            ToolLayout.initiative_id == initiative_id,
            ToolLayout.tool == tool.value,
            ids_in(col(ToolLayout.tool_id), tool_ids),
        )
    )
    found: dict[int, list[ToolLayout]] = {}
    for row in rows.all():
        if row.tool_id is not None:
            found.setdefault(row.tool_id, []).append(row)
    return found


async def item_types(session: AsyncSession, target: Target) -> list[TaskType]:
    """The types of item the target lays out one page each for: a project's
    task types, in order. None for a target that has one page per kind."""
    if target.tool not in TYPED_DETAILS or target.tool_id is None:
        return []
    from app.services.tenant.task_types import list_types

    return await list_types(session, target.tool_id)


async def item_types_by_instance(
    session: AsyncSession, tool: Tool, tool_ids: list[int]
) -> dict[int, list[TaskType]]:
    """:func:`item_types` for several instances of one tool, in one read."""
    if tool not in TYPED_DETAILS or not tool_ids:
        return {}
    rows = await session.exec(
        select(TaskType)
        .where(ids_in(col(TaskType.project_id), tool_ids))
        .order_by(col(TaskType.position), col(TaskType.id))
    )
    found: dict[int, list[TaskType]] = {}
    for row in rows.all():
        found.setdefault(row.project_id, []).append(row)
    return found


def shown_lists(target: Drawn, stored: Mapping[str, dict[str, Any]]) -> tuple[str, ...]:
    """The lists a target shows, in order, from the definitions it stores by
    kind: each that its own definition does not hide. As shipped, every list
    shows but those ``LISTS_HIDDEN_AS_SHIPPED`` names."""
    return tuple(
        kind
        for kind in target.lists
        if not stored.get(kind, {}).get("hidden", kind in target.hidden_as_shipped)
    )


def _stored_lists(rows: Iterable[ToolLayout]) -> dict[str, dict[str, Any]]:
    return {row.kind: row.definition for row in rows if row.task_type_id is None}


def _require_one_shown(
    target: Drawn, rows: list[ToolLayout], kind: str, definition: dict | None
) -> None:
    """A 400 unless the target still shows a list with ``kind`` stored as
    ``definition`` (None: drawn as shipped)."""
    if kind not in target.lists:
        return
    stored = _stored_lists(rows)
    stored.pop(kind, None)
    if definition is not None:
        stored[kind] = definition
    if not shown_lists(target, stored):
        raise _bad_request(ToolLayoutMessages.ONE_LIST_SHOWN)


def read_set(
    tool: str,
    rows: list[ToolLayout],
    types: Sequence[TaskType] = (),
    tools: ToolSet = BUILTIN_TOOLS,
) -> list[ToolLayoutRead]:
    """Every layout the tool draws, its lists then its details, each as stored
    or as shipped. The target opens on its default list, or on the first. A
    detail laid out per type (:data:`TYPED_DETAILS`) is one per type, in the
    types' order. A tool plug-in's table's are read naming its fields."""
    target = drawn(tool, tools)
    names = {TOOL_FIELDS: target.table.names} if target.table is not None else None
    stored = {row.kind: row for row in rows if row.task_type_id is None}
    typed = {row.task_type_id: row for row in rows if row.task_type_id is not None}
    lists = target.lists
    # A target shows one list at least, whatever was stored.
    shown = shown_lists(target, _stored_lists(rows)) or lists[:1]
    chosen = stored.get(LAYOUT_DEFAULT)
    default = chosen.definition.get("kind") if chosen is not None else None
    if default not in shown:
        default = shown[0] if shown else None

    def definition(kind: str) -> dict[str, Any]:
        row = stored.get(kind)
        return row.definition if row is not None else {}

    def when(kind: str) -> datetime | None:
        row = stored.get(kind)
        return row.updated_at if row is not None else None

    layouts: list[ToolLayoutRead] = [
        ListLayoutRead(
            kind=kind,
            is_default=kind == default,
            hidden=kind not in shown,
            definition=ListLayoutDefinition.model_validate(
                definition(kind), context=names
            ),
            updated_at=when(kind),
        )
        for kind in lists
    ]
    for kind in target.details:
        if TYPED_DETAILS.get(tool) != kind:
            read = ToolPluginDetailLayoutRead if names else DetailLayoutRead
            layouts.append(
                read(
                    kind=kind,
                    definition=DetailLayoutDefinition.model_validate(
                        definition(kind), context=names
                    ),
                    updated_at=when(kind),
                )
            )
            continue
        for task_type in types:
            row = typed.get(task_type.id)
            layouts.append(
                DetailLayoutRead(
                    kind=kind,
                    task_type_id=task_type.id,
                    task_type_name=task_type.name,
                    definition=DetailLayoutDefinition.model_validate(
                        row.definition if row is not None else {}
                    ),
                    updated_at=row.updated_at if row is not None else None,
                )
            )
    return layouts


def _within_limits(stored: dict[str, Any], roots: list[Any], loose: int) -> None:
    """Refuse a layout past the node, depth, size or plug-in part limit.
    ``loose`` is the nodes outside any tree (columns)."""
    if too_large(stored, roots, loose):
        raise _bad_request(ToolLayoutMessages.TOO_LARGE)
    installs = Counter(
        part.props.plugin
        for root in roots
        for part, _ in parts_of(root)
        if isinstance(part, PluginPart)
    )
    if any(count > MAX_PLUGIN_PARTS for count in installs.values()):
        raise CodedError(
            ToolLayoutMessages.TOO_MANY_PLUGIN_PARTS,
            params={"max": str(MAX_PLUGIN_PARTS)},
        )


def _drawn_on(part: Any, kind: str) -> bool:
    """Whether a kind of detail draws the part: one of its own parts, or one of
    its fields. A plug-in's field is drawn where its parts are, and a single
    property where its properties are."""
    if part.type not in DETAIL_PARTS[kind]:
        return False
    if not isinstance(part, DetailFieldPart):
        return True
    field = getattr(part.props.field, "value", part.props.field)
    if field.startswith(PLUGIN_FIELD_PREFIX):
        return "plugin" in DETAIL_PARTS[kind]
    if field.startswith(VALUED_FIELD_PREFIXES):
        return "properties" in DETAIL_PARTS[kind]
    return field in DETAIL_FIELDS[kind]


def _require(kind: str, kinds: tuple[str, ...]) -> None:
    if kind not in kinds:
        raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)


def _typed(target: Target, kind: str) -> bool:
    """Whether the target lays out ``kind`` once per type of item."""
    return TYPED_DETAILS.get(target.tool) == kind


def _check_plugin(target: Drawn, write: ToolPluginLayoutWrite) -> dict[str, Any]:
    """A tool plug-in's table's layout as stored, held to its declaration as
    publishing it was: a list holds what its kind holds, its looks and its
    presets, and may be hidden. What it leaves out is drawn as shipped."""
    assert target.table is not None
    # A null is what a read sends for what a layout leaves out.
    raw = {key: value for key, value in write.definition.items() if value is not None}
    try:
        if write.kind in target.details:
            return detail_layout(raw, table=target.table, what=write.kind)
        _require(write.kind, target.lists)
        held = {TOOL_LIST_LAYOUTS[write.kind], "displays", "presets", "hidden"}
        if set(raw) - held:
            raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
        return list_layout(raw, table=target.table, what=write.kind)
    except ListingDefinitionError:
        raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED) from None


def check(
    target: Target,
    write: ToolLayoutWrite | ToolPluginLayoutWrite,
    tools: ToolSet = BUILTIN_TOOLS,
) -> dict[str, Any]:
    """A layout's definition as stored, or a 400 naming what is wrong with it.
    What it leaves out is left out, so it is drawn as shipped."""
    shape = drawn(target.tool, tools)
    if shape.table is not None:
        if not isinstance(write, ToolPluginLayoutWrite):
            write = ToolPluginLayoutWrite(
                kind=write.kind,
                definition=write.definition.model_dump(mode="json", exclude_unset=True),
            )
        return _check_plugin(shape, write)
    if isinstance(write, ToolPluginLayoutWrite):
        raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
    definition = write.definition
    # A null is what a read sends for what a layout leaves out, so a layout
    # read and sent back leaves it out too.
    stored = {
        key: value
        for key, value in definition.model_dump(mode="json", exclude_unset=True).items()
        if value is not None
    }
    if isinstance(write, DetailLayoutWrite):
        _require(write.kind, shape.details)
        if _typed(target, write.kind) != (write.task_type_id is not None):
            raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
        assert isinstance(definition, DetailLayoutDefinition)
        roots = [
            part
            for region in (definition.header, definition.main, definition.side)
            for part in region or ()
        ]
        _within_limits(stored, roots, 0)
        if not all(
            _drawn_on(part, write.kind) for root in roots for part, _ in parts_of(root)
        ) or not all(_requireable(write.kind, key) for key in required_keys(stored)):
            raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
    else:
        _require(write.kind, shape.lists)
        assert isinstance(definition, ListLayoutDefinition)
        _check_list_fields(target, write.kind, stored, definition)
        _check_presets(target.tool, write.kind, stored.get("presets") or [])
        if write.kind not in GROUPED_LISTS and (
            "groupings" in stored or "group_by" in stored
        ):
            raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
        if write.kind != "board" and "limits" in stored:
            raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
        _check_groupings(write.kind, definition)
        _within_limits(
            stored,
            [definition.card] if definition.card is not None else [],
            len(definition.columns or ()),
        )
    return stored


#: The built-in fields a list may show, by what it lists: a collection's files,
#: and every other list's tasks.
_FILE_FIELDS = frozenset(field.value for field in FileFieldId)
_TASK_FIELDS = frozenset(field.value for field in TaskFieldId)
#: The parts a collection's card is made of. A plug-in's parts and fields are
#: drawn on items, which a file is not.
_FILE_CARD_PARTS = frozenset({"card", "stack", "field", "properties"})


def _check_list_fields(
    target: Target, kind: str, stored: dict[str, Any], definition: ListLayoutDefinition
) -> None:
    """Each built-in field a list shows one of what it lists. A collection's
    list holds whether it is shown and what it shows of each file — its table
    its columns, its other lists a card — and how its scales are drawn."""
    cards = [definition.card] if definition.card is not None else []
    parts = [part for root in cards for part, _ in parts_of(root)]
    # A tint, a preview of items and a look read from the row are a tool
    # plug-in's, whose rows hold the fields they name.
    if any(
        isinstance(part, ItemsPart) or (isinstance(part, CardPart) and part.props)
        for part in parts
    ) or any(
        isinstance(look, DisplayFrom) for look in (definition.displays or {}).values()
    ):
        raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
    shown = [
        getattr(field, "value", field)
        for field in (
            *(definition.columns or ()),
            *(part.props.field for part in parts if isinstance(part, FieldPart)),
        )
    ]
    builtin = {
        field
        for field in shown
        if not field.startswith((*VALUED_FIELD_PREFIXES, PLUGIN_FIELD_PREFIX))
    }
    if target.tool not in LAYOUT_KIND_TARGETS:
        if builtin - _TASK_FIELDS:
            raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
        return
    held = {"hidden", "displays", "columns" if kind == "table" else "card"}
    if (
        set(stored) - held
        or builtin - _FILE_FIELDS
        or any(field.startswith(PLUGIN_FIELD_PREFIX) for field in shown)
        or any(part.type not in _FILE_CARD_PARTS for part in parts)
    ):
        raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)


#: The lists that group their tasks: a project's table, board and Gantt.
GROUPED_LISTS = ("table", "board", "gantt")
#: What a grouped list lists, as the field registry names it.
_GROUPED_DATASET = "tasks"
#: A board's columns are its statuses already, so its bands never are.
_BOARD_COLUMNS = "task_status_id"
#: A task's type, as the field registry names it.
_TYPE_FIELD = "task_type_id"


def _check_groupings(kind: str, definition: ListLayoutDefinition) -> None:
    """Each grouping a field the list's items group by, a date's with its
    bucket and nothing else's with one; a property's or a tag's value is
    held to its type where the groups are worked out."""
    from app.services.fields.grouping import describe_groupings

    groupable = {
        entry["name"]: entry["bucket"] for entry in describe_groupings(_GROUPED_DATASET)
    }
    for grouping in definition.groupings or ():
        if _of_property(grouping.field) or grouping.field.startswith(TAG_FIELD_PREFIX):
            continue
        if grouping.field not in groupable or groupable[grouping.field] != (
            grouping.bucket is not None
        ):
            raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
    offered = (
        [grouping.field for grouping in definition.groupings]
        if definition.groupings is not None
        else [name for name, bucket in groupable.items() if not bucket]
    )
    if definition.group_by is not None and definition.group_by not in offered:
        raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
    explicit = [grouping.field for grouping in definition.groupings or ()]
    if kind == "board" and _BOARD_COLUMNS in [*explicit, definition.group_by]:
        raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)


#: The filters a tool's presets hold: the shape its list filters by.
PRESET_FILTERS: dict[Tool, type[TaskFilterSpec | CalendarFilterSpec]] = {
    Tool.project: TaskFilterSpec,
    Tool.calendar: CalendarFilterSpec,
}


def _check_presets(tool: str, kind: str, presets: list[dict[str, Any]]) -> None:
    """Refuse presets whose filters are not the tool's shape, or a sort on a
    list other than a table, the one a person sorts by its own."""
    shape = PRESET_FILTERS.get(tool)
    for preset in presets:
        if shape is None or (preset.get("sort") and kind != "table"):
            raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
        try:
            shape.model_validate(preset.get("filters", {}))
        except ValidationError:
            raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED) from None


async def _locked_rows(session: AsyncSession, target: Target) -> list[ToolLayout]:
    """The target's rows, read once the changes to it before this one are
    done: changes to one target take turns."""
    guild_id = require_guild_context(session).guild_id
    await advisory_lock(
        session,
        LockNamespace.TOOL_LAYOUTS,
        f"{guild_id}:{target.tool}:{target.tool_id}:{target.initiative_id}",
    )
    return await list_rows(session, target)


async def _require_type(
    session: AsyncSession, target: Target, task_type_id: int | None
) -> None:
    """A 404 unless a type named is one of the target's own."""
    if task_type_id is None:
        return
    if task_type_id not in {t.id for t in await item_types(session, target)}:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=TaskTypeMessages.NOT_FOUND,
        )


async def _keep(
    session: AsyncSession,
    target: Target,
    kind: str,
    definition: dict[str, Any],
    task_type_id: int | None = None,
    *,
    rows: list[ToolLayout] | None = None,
) -> None:
    """Store ``definition`` as the target's ``kind`` (for one type of item,
    when it is laid out per type), marking when it changed. The target's other
    rows are not touched. ``rows`` are the target's, read under its lock by a
    caller that checked them first."""
    if rows is None:
        rows = await _locked_rows(session, target)
    row = next(
        (row for row in rows if row.kind == kind and row.task_type_id == task_type_id),
        None,
    )
    if row is None:
        session.add(
            ToolLayout(
                initiative_id=target.initiative_id,
                tool=target.tool,
                tool_id=target.tool_id,
                kind=kind,
                task_type_id=task_type_id,
                definition=definition,
            )
        )
    elif row.definition != definition:
        row.definition = definition
        row.updated_at = datetime.now(UTC)
        session.add(row)
    await session.flush()


async def start(
    session: AsyncSession,
    target: Target,
    lists: Mapping[str, dict[str, Any]],
    default: str,
) -> None:
    """Lay out a target made in this transaction: each of ``lists`` as its
    definition, held to what a write of it would be, opening on ``default``.
    Nothing else can have laid it out yet, so nothing is read first."""
    for kind, definition in lists.items():
        stored = check(
            target,
            ListLayoutWrite.model_validate({"kind": kind, "definition": definition}),
        )
        session.add(
            ToolLayout(
                initiative_id=target.initiative_id,
                tool=target.tool,
                tool_id=target.tool_id,
                kind=kind,
                definition=stored,
            )
        )
    _require(default, shown_lists(drawn(target.tool), lists))
    session.add(
        ToolLayout(
            initiative_id=target.initiative_id,
            tool=target.tool,
            tool_id=target.tool_id,
            kind=LAYOUT_DEFAULT,
            definition={"kind": default},
        )
    )
    await session.flush()


async def _require_requireable_properties(
    session: AsyncSession, target: Target, kind: str, definition: dict[str, Any]
) -> None:
    """A 400 unless each property or tag the layout requires is one its items
    carry and a person fills in: on a task its project's, on a file the
    collection's own metadata, and a tag of the community's or the
    initiative's that holds a value. A checkbox is never empty, so it is
    never required. One the initiative no longer has requires nothing, as at
    enforcement, so a page that places it still saves."""
    keys = required_keys(definition)
    tag_ids = {
        int(key.removeprefix(TAG_FIELD_PREFIX))
        for key in keys
        if key.startswith(TAG_FIELD_PREFIX)
    }
    if tag_ids:
        tags = await session.exec(
            select(Tag.initiative_id, Tag.type).where(ids_in(col(Tag.id), tag_ids))
        )
        if any(
            place not in (None, target.initiative_id)
            or kind_of in (None, MetadataType.checkbox)
            for place, kind_of in tags.all()
        ):
            raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
    ids = {
        int(key.removeprefix(PROPERTY_FIELD_PREFIX))
        for key in keys
        if key.startswith(PROPERTY_FIELD_PREFIX)
    }
    if not ids:
        return
    # A collection's files show its properties; any other list its tool's.
    owner = ("collection" if kind == "file" else target.tool, target.tool_id)
    held = await session.exec(
        select(
            MetadataDefinition.owner,
            MetadataDefinition.owner_id,
            MetadataDefinition.type,
        ).where(ids_in(col(MetadataDefinition.id), ids))
    )
    if any(
        (kind_owner, owner_id) != owner or kind_of is MetadataType.checkbox
        for kind_owner, owner_id, kind_of in held.all()
    ):
        raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)


async def save(
    session: AsyncSession,
    target: Target,
    write: ToolLayoutWrite | ToolPluginLayoutWrite,
) -> None:
    """Change one of the target's layouts, so long as it still shows a list."""
    tools = routed_tools(session)
    definition = check(target, write, tools)
    task_type_id = getattr(write, "task_type_id", None)
    await _require_type(session, target, task_type_id)
    await _require_requireable_properties(session, target, write.kind, definition)
    rows = await _locked_rows(session, target)
    _require_one_shown(drawn(target.tool, tools), rows, write.kind, definition)
    await _keep(session, target, write.kind, definition, task_type_id, rows=rows)


async def save_default(session: AsyncSession, target: Target, kind: str) -> None:
    """Open the target on its ``kind`` list, one it shows."""
    rows = await _locked_rows(session, target)
    shape = drawn(target.tool, routed_tools(session))
    _require(kind, shown_lists(shape, _stored_lists(rows)))
    await _keep(session, target, LAYOUT_DEFAULT, {"kind": kind}, rows=rows)


async def reset(
    session: AsyncSession,
    target: Target,
    kind: str,
    task_type_id: int | None = None,
) -> None:
    """Draw one of the target's layouts as shipped again: for one type of
    item, when it is laid out per type."""
    shape = drawn(target.tool, routed_tools(session))
    _require(kind, shape.lists + shape.details)
    if _typed(target, kind) != (task_type_id is not None):
        raise _bad_request(ToolLayoutMessages.KIND_NOT_ALLOWED)
    await _require_type(session, target, task_type_id)
    rows = await _locked_rows(session, target)
    _require_one_shown(shape, rows, kind, None)
    for row in rows:
        if row.kind == kind and row.task_type_id == task_type_id:
            await session.delete(row)
    await session.flush()


#: A status's, a property's or a row of a tool's id where a layout is written,
#: or None for one that has no counterpart there and is left out.
IdMap = Callable[[int], int | None]

#: The groupings whose groups are the community's people, tags or projects.
_COMMUNITY_GROUPINGS = frozenset(
    {"assignee_ids", "created_by", "tag_ids", "project_id"}
)
#: The groupings of those whose groups are people, and the one whose groups
#: are tags.
_PEOPLE_GROUPINGS = frozenset({"assignee_ids", "created_by"})
_TAG_GROUPING = "tag_ids"


@dataclass(frozen=True)
class Remap:
    """What a layout's row ids become where it is written. Statuses are the
    instance's own rows and properties the initiative's, so each goes through
    its map, and one with no counterpart is left out; ``properties`` None keeps
    them as they are, beside the instance. People, tags and plug-in installs
    are the community's, so a layout leaving it (``community`` False) keeps
    none of them: their parts, fields, filters and the groups they name, the
    filters and groups of a person property (``people``, by the ids the layout
    names) among them — unless they are carried by a map of their own
    (``tags``, ``users``, ``installs``), as a backup carries them by name:
    then each goes through its map as a status does, whatever ``community``
    says. A form part's form crosses as any reference does, by the id it had
    (``forms``, which an import's references pass places), and stays or goes
    with ``community`` without it."""

    statuses: IdMap
    properties: IdMap | None = None
    #: The instance's task types, as its statuses are; None keeps them.
    types: IdMap | None = None
    community: bool = True
    people: frozenset[int] = frozenset()
    #: The community's tags, people (users) and plug-in installs, each
    #: through its map where it is given.
    tags: IdMap | None = None
    users: IdMap | None = None
    installs: IdMap | None = None
    #: The forms its form parts ask, through this map where it is given.
    forms: IdMap | None = None
    #: Properties that became tags, each to its tag: shown and filtered on
    #: as the tag wherever they were.
    promoted: Mapping[int, int] = dataclass_field(default_factory=dict)

    def community_ids(self, ids: Iterable[Any], rows: IdMap | None) -> list[int]:
        """A list of the community's row ids as this remap has them: through
        ``rows`` where it is given, as they are in the community, and none
        leaving it."""
        if rows is not None:
            return [
                mapped
                for old in ids
                if isinstance(old, int) and (mapped := rows(old)) is not None
            ]
        return list(ids) if self.community else []

    def community_keys(self, keys: Iterable[Any], rows: IdMap | None) -> list[str]:
        """Ids written as text (a group's key, an assignee filter) as
        :meth:`community_ids` has them; anything that is not an id stays."""
        if rows is None:
            return list(keys) if self.community else []
        kept: list[str] = []
        for key in keys:
            if isinstance(key, str) and key.isdigit():
                if (mapped := rows(int(key))) is not None:
                    kept.append(str(mapped))
            else:
                kept.append(key)
        return kept


def _mapped_field(value: Any, remap: Remap) -> Any | None:
    """A field a layout names, as ``remap`` has it: a property's or a plug-in
    install's through its map, ``None`` for one with no counterpart."""
    if _of_property(value):
        property_id = int(value.removeprefix(PROPERTY_FIELD_PREFIX))
        if property_id in remap.promoted:
            return f"{TAG_FIELD_PREFIX}{remap.promoted[property_id]}"
        if remap.properties is None:
            return value
        mapped = remap.properties(property_id)
        return None if mapped is None else f"{PROPERTY_FIELD_PREFIX}{mapped}"
    if isinstance(value, str) and value.startswith(TAG_FIELD_PREFIX):
        tag_id = value.removeprefix(TAG_FIELD_PREFIX)
        kept = remap.community_ids(
            [int(tag_id)] if tag_id.isdigit() else [], remap.tags
        )
        return f"{TAG_FIELD_PREFIX}{kept[0]}" if kept else None
    if isinstance(value, str) and value.startswith(PLUGIN_FIELD_PREFIX):
        install, _, key = value.removeprefix(PLUGIN_FIELD_PREFIX).partition(":")
        if remap.installs is None or not install.isdigit():
            return value if remap.community else None
        placed = remap.installs(int(install))
        return None if placed is None else f"{PLUGIN_FIELD_PREFIX}{placed}:{key}"
    return value


def _person_filter(entry: dict[str, Any], remap: Remap) -> dict[str, Any] | None:
    """A filter on a person property, its people as the remap has them;
    ``None`` when nobody it names has a counterpart."""
    users = remap.users
    if users is None or entry.get("property_id") not in remap.people:
        return entry
    value = entry.get("value")
    if isinstance(value, list):
        people = [
            mapped
            for old in value
            if (mapped := _mapped_person(old, users)) is not None
        ]
        return {**entry, "value": people} if people or not value else None
    if value is None:
        return entry
    mapped = _mapped_person(value, users)
    return None if mapped is None else {**entry, "value": mapped}


def _remapped_conditions(
    entries: list[Any], remap: Remap
) -> tuple[list[Any], list[Any]]:
    """Conditions on properties (``{"property_id", "op", "value"}``), each on
    its property's counterpart, and one with none left out; and apart, those
    on a property that became a tag, as conditions on the tag (``{"tag_id",
    "op", "value"}``). What is not a condition on a property id is not this
    remap's to change, and stays."""
    kept: list[Any] = []
    tagged: list[Any] = []
    for entry in entries:
        property_id = entry.get("property_id") if isinstance(entry, dict) else None
        if not isinstance(property_id, int) or isinstance(property_id, bool):
            kept.append(entry)
            continue
        if not (
            remap.community
            or remap.users is not None
            or property_id not in remap.people
        ):
            continue
        valued = _person_filter(entry, remap)
        mapped = _mapped_field(f"{PROPERTY_FIELD_PREFIX}{property_id}", remap)
        if valued is None or mapped is None:
            continue
        rest = {key: value for key, value in valued.items() if key != "property_id"}
        if mapped.startswith(TAG_FIELD_PREFIX):
            tagged.append(
                {"tag_id": int(mapped.removeprefix(TAG_FIELD_PREFIX)), **rest}
            )
        else:
            kept.append(
                {"property_id": int(mapped.removeprefix(PROPERTY_FIELD_PREFIX)), **rest}
            )
    return kept, tagged


def remapped_property_filters(spec: dict[str, Any], remap: Remap) -> dict[str, Any]:
    """``spec``'s conditions on properties, its ``properties``, as ``remap`` has
    them, and its tags, ``tag_ids`` and the conditions on their values in
    ``tag_values``, as it has the community's tags, and the rest of it as it
    is: a preset's filters, a person's view's, or a task list embedded in a
    document. A condition on a property that became a tag joins
    ``tag_values``. They are all-of, so a condition left out leaves the
    others as they were, and a list with none left asks nothing of a
    property or a tag."""
    tagged: list[Any] = []
    if "tag_ids" in spec:
        spec = {**spec, "tag_ids": remap.community_ids(spec["tag_ids"], remap.tags)}
    if isinstance(spec.get("properties"), list):
        kept, tagged = _remapped_conditions(spec["properties"], remap)
        spec = {**spec, "properties": kept}
    if isinstance(spec.get("tag_values"), list):
        spec = {
            **spec,
            "tag_values": [
                {**entry, "tag_id": mapped[0]}
                for entry in spec["tag_values"]
                if isinstance(entry, dict)
                and (mapped := remap.community_ids([entry.get("tag_id")], remap.tags))
            ],
        }
    if tagged:
        spec = {**spec, "tag_values": [*(spec.get("tag_values") or []), *tagged]}
    return spec


def remapped_definition(definition: dict[str, Any], remap: Remap) -> dict[str, Any]:
    """``definition`` with its row ids as ``remap`` has them. Only what it
    holds is rewritten, so what it leaves out is still drawn as shipped."""

    def field(value: Any) -> Any | None:
        return _mapped_field(value, remap)

    # The parts drawing a plug-in install or a form, each naming it by the prop
    # of its type, and the map it goes through.
    rows_of = {"plugin": remap.installs, "form": remap.forms}

    def mapped_part(node: dict[str, Any]) -> dict[str, Any] | None:
        kind, props = node["type"], node.get("props")
        rows = rows_of[kind]
        if rows is None or not isinstance(props, dict):
            return node if remap.community else None
        row_id = props.get(kind)
        placed = rows(row_id) if isinstance(row_id, int) else None
        return None if placed is None else {**node, "props": {**props, kind: placed}}

    def nodes(parts: list[Any]) -> list[Any]:
        kept: list[Any] = []
        for node in parts:
            if not isinstance(node, dict):
                continue
            if node.get("type") in rows_of:
                node = mapped_part(node)
                if node is None:
                    continue
            node = dict(node)
            if node.get("type") == "field":
                mapped = field((node.get("props") or {}).get("field"))
                if mapped is None:
                    continue
                node["props"] = {**node["props"], "field": mapped}
            if isinstance(node.get("children"), list):
                node["children"] = nodes(node["children"])
            kept.append(node)
        return kept

    def statuses(ids: Iterable[Any]) -> list[int]:
        return [
            mapped
            for old in ids
            if isinstance(old, int) and (mapped := remap.statuses(old)) is not None
        ]

    def filters(spec: dict[str, Any]) -> dict[str, Any]:
        spec = dict(spec)
        if "status_ids" in spec:
            spec["status_ids"] = statuses(spec["status_ids"])
        if "type_ids" in spec and remap.types is not None:
            spec["type_ids"] = [
                mapped
                for old in spec["type_ids"]
                if isinstance(old, int) and (mapped := remap.types(old)) is not None
            ]
        spec = remapped_property_filters(spec, remap)
        if "assignees" in spec:
            spec["assignees"] = [
                who
                for who in remap.community_keys(spec["assignees"], remap.users)
                if who in (ASSIGNEE_ME, ASSIGNEE_NONE)
                or remap.community
                or remap.users is not None
            ]
        if "plugins" in spec:
            spec["plugins"] = [
                {**entry, "field": mapped}
                for entry in spec["plugins"]
                if isinstance(entry, dict) and (mapped := field(entry.get("field")))
            ]
        if not remap.community and "community_ids" in spec:
            spec["community_ids"] = []
        return spec

    def hidden(grouping: dict[str, Any]) -> list[str]:
        keys = grouping.get("hidden", [])
        rows = {_BOARD_COLUMNS: remap.statuses, _TYPE_FIELD: remap.types}.get(
            grouping.get("field")
        )
        if rows is not None:
            return [
                str(mapped)
                for key in keys
                if key.isdigit() and (mapped := rows(int(key))) is not None
            ]
        grouped = grouping.get("field")
        if grouped in _PEOPLE_GROUPINGS or _person_property(grouped, remap.people):
            return remap.community_keys(keys, remap.users)
        if grouped == _TAG_GROUPING:
            return remap.community_keys(keys, remap.tags)
        if not remap.community and grouped in _COMMUNITY_GROUPINGS:
            return []
        return keys

    copy = dict(definition)
    for region in ("header", "main", "side"):
        if isinstance(definition.get(region), list):
            copy[region] = nodes(definition[region])
    if isinstance(definition.get("card"), dict):
        [copy["card"]] = nodes([definition["card"]])
    if isinstance(definition.get("columns"), list):
        copy["columns"] = [
            mapped for column in definition["columns"] if (mapped := field(column))
        ]
    if isinstance(definition.get("displays"), dict):
        copy["displays"] = {
            mapped: display
            for key, display in definition["displays"].items()
            if (mapped := field(key))
        }
    if isinstance(definition.get("limits"), list):
        copy["limits"] = [
            {**entry, "status_id": mapped}
            for entry in definition["limits"]
            if (mapped := remap.statuses(entry.get("status_id"))) is not None
        ]
    if isinstance(definition.get("groupings"), list):
        copy["groupings"] = [
            {**grouping, "field": mapped, "hidden": hidden(grouping)}
            for grouping in definition["groupings"]
            if (mapped := field(grouping.get("field")))
        ]
    if "group_by" in definition:
        mapped = field(definition["group_by"])
        if mapped is None:
            copy.pop("group_by")
        else:
            copy["group_by"] = mapped
    if isinstance(definition.get("presets"), list):
        copy["presets"] = [
            {**preset, "filters": filters(preset.get("filters", {}))}
            for preset in definition["presets"]
        ]
    return copy


def _mapped_person(value: Any, users: IdMap) -> Any | None:
    """One person a filter names, by id or by id as text, through ``users``,
    in the form it was named in."""
    if isinstance(value, int) and not isinstance(value, bool):
        return users(value)
    if isinstance(value, str) and value.isdigit():
        mapped = users(int(value))
        return None if mapped is None else str(mapped)
    return value


def _of_property(field: Any) -> bool:
    return isinstance(field, str) and field.startswith(PROPERTY_FIELD_PREFIX)


def _person_property(field: Any, people: frozenset[int]) -> bool:
    return (
        _of_property(field) and int(field.removeprefix(PROPERTY_FIELD_PREFIX)) in people
    )


async def tags_crossing(
    session: AsyncSession, source_initiative_id: int, initiative_id: int
) -> IdMap | None:
    """How a layout copied from one initiative into another keeps tags: the
    community's as they are, the source initiative's left out. ``None``
    within one initiative, which keeps them all."""
    if source_initiative_id == initiative_id:
        return None
    left = set(
        (
            await session.exec(
                select(Tag.id).where(Tag.initiative_id == source_initiative_id)
            )
        ).all()
    )
    return lambda tag_id: None if tag_id in left else tag_id


async def copy_layouts(
    session: AsyncSession,
    source: Target,
    copy: Target,
    *,
    status_mapping: dict[int, int],
    type_mapping: dict[int, int],
    fields: Mapping[int, int] | None = None,
) -> None:
    """Give ``copy`` what ``source`` stored, its presets' statuses and its
    pages' types its own, and a collection's own fields (``fields``, by the
    source's field id) the copy's. In another initiative, the source
    initiative's tags are left out."""
    same = copy.initiative_id == source.initiative_id
    fields = fields or {}
    tags = await tags_crossing(session, source.initiative_id, copy.initiative_id)
    for row in await list_rows(session, source):
        if row.task_type_id is not None and row.task_type_id not in type_mapping:
            continue
        session.add(
            ToolLayout(
                initiative_id=copy.initiative_id,
                tool=copy.tool,
                tool_id=copy.tool_id,
                kind=row.kind,
                task_type_id=(
                    type_mapping[row.task_type_id]
                    if row.task_type_id is not None
                    else None
                ),
                definition=remapped_definition(
                    row.definition,
                    Remap(
                        statuses=status_mapping.get,
                        properties=lambda property_id: fields.get(
                            property_id, property_id if same else None
                        ),
                        types=type_mapping.get,
                        tags=tags,
                    ),
                ),
            )
        )
    await session.flush()


@dataclass(frozen=True)
class Restored:
    """A layout an import brings: its kind, its definition with the ids the
    instance has, and the type of item it lays out when it is one of a
    kind's per type (a page whose type is not there is ``None``)."""

    kind: str
    definition: dict[str, Any]
    task_type_id: int | None = None


#: What a restored layout holding a form part is noted as, for the job's
#: references pass (``import_engine.references``) to place its forms.
NOTED_AS = "tool_layout"


def form_ids(definition: dict[str, Any]) -> set[int]:
    """The forms ``definition``'s form parts ask, by id."""
    return {
        props["form"]
        for region in ("header", "main", "side")
        for node in _nodes(definition.get(region) or [])
        if node.get("type") == "form"
        and isinstance(props := node.get("props"), dict)
        and isinstance(props.get("form"), int)
    }


def placed_forms(definition: dict[str, Any], forms: IdMap) -> dict[str, Any]:
    """``definition`` with each form part on the form ``forms`` maps its id
    to, and left out where that is none."""
    return remapped_definition(
        definition, Remap(statuses=lambda status_id: status_id, forms=forms)
    )


async def restore_layouts(
    session: AsyncSession,
    target: Target,
    layouts: Iterable[Restored],
    *,
    context: ImportContext | None,
) -> None:
    """Give a new instance the layouts an import brings, each held to what a
    write of it would be. One that is not, that names a kind its tool does
    not draw, or that is one of a kind's per type without its type, is drawn
    as shipped. A form part still names its form by the id it had where it
    was exported: the job (``context``) places it once everything it brings
    is written, and with no job to come back to it is left out."""
    tools = routed_tools(session)
    shape = drawn(target.tool, tools)
    lists = shape.lists
    # Two pages for one type (two of the file's types are one here) keep the
    # first.
    restored: set[tuple[str, int | None]] = set()
    asking: list[ToolLayout] = []
    for layout in layouts:
        kind, definition = layout.kind, layout.definition
        task_type_id = layout.task_type_id if _typed(target, kind) else None
        if (kind, task_type_id) in restored:
            continue
        try:
            if kind == LAYOUT_DEFAULT:
                stored = ToolLayoutDefaultWrite.model_validate(definition).model_dump()
                _require(stored["kind"], lists)
            elif shape.table is not None:
                stored = _check_plugin(
                    shape, ToolPluginLayoutWrite(kind=kind, definition=definition)
                )
            else:
                write = ListLayoutWrite if kind in lists else DetailLayoutWrite
                stored = check(
                    target,
                    write.model_validate(
                        {
                            "kind": kind,
                            "definition": definition,
                            **(
                                {"task_type_id": task_type_id}
                                if write is DetailLayoutWrite
                                else {}
                            ),
                        }
                    ),
                )
        except HTTPException, CodedError, ValidationError:
            continue
        restored.add((kind, task_type_id))
        asks_forms = bool(form_ids(stored))
        if asks_forms and context is None:
            stored = placed_forms(stored, lambda _form_id: None)
        row = ToolLayout(
            initiative_id=target.initiative_id,
            tool=target.tool,
            tool_id=target.tool_id,
            kind=kind,
            task_type_id=task_type_id,
            definition=stored,
        )
        session.add(row)
        if asks_forms:
            asking.append(row)
    await session.flush()
    if context is not None:
        for row in asking:
            assert row.id is not None
            context.links.note_references(NOTED_AS, row.id)


async def drop_for_instances(
    session: AsyncSession, tool: str, tool_ids: Iterable[int]
) -> None:
    """Remove these instances' layouts, as they are purged."""
    ids = list(tool_ids)
    if ids:
        await session.exec(
            delete(ToolLayout).where(
                ToolLayout.tool == tool, ids_in(col(ToolLayout.tool_id), ids)
            )
        )


#: The details that draw plug-ins, each named as the kind of item it shows.
PLUGIN_DETAILS = tuple(
    kind for kind, parts in DETAIL_PARTS.items() if "plugin" in parts
)


async def add_to_saved_details(
    session: AsyncSession,
    kind: str,
    initiative_ids: Iterable[int],
    nodes: list[dict[str, Any]],
    *,
    only: Target | None = None,
) -> None:
    """Add parts to the end of the side of every saved ``kind`` detail in these
    initiatives: what a plug-in shows as it arrives. A detail already holding
    one keeps it where it is, a plug-in's parts stop at its limit, and a detail
    the parts would take past its limits is left as it is. A detail not saved
    draws them as shipped. ``only`` keeps to one target's."""
    ids = sorted(set(initiative_ids))
    if not ids or not nodes:
        return
    rows = await session.exec(
        select(ToolLayout)
        .where(
            ids_in(col(ToolLayout.initiative_id), ids),
            ToolLayout.kind == kind,
            *(_of(only) if only is not None else ()),
        )
        .with_for_update()
    )
    for row in rows.all():
        side = row.definition.get("side")
        if not isinstance(side, list):
            continue
        held = [
            node
            for region in ("header", "main", "side")
            for node in _nodes(row.definition.get(region) or [])
        ]
        placed = {_placed_as(node) for node in held}
        installs = Counter(
            node["props"]["plugin"] for node in held if node.get("type") == "plugin"
        )
        added: list[dict[str, Any]] = []
        for node in nodes:
            if _placed_as(node) in placed:
                continue
            if node["type"] == "plugin":
                install = node["props"]["plugin"]
                if installs[install] >= MAX_PLUGIN_PARTS:
                    continue
                installs[install] += 1
            added.append(node)
        if not added:
            continue
        _rewrite(
            session, row, DetailLayoutWrite, {**row.definition, "side": [*side, *added]}
        )
    await session.flush()


#: The lists that draw a task's fields: a board's card and a table's columns.
TASK_FIELD_LISTS = ("board", "table")


async def add_to_saved_lists(
    session: AsyncSession,
    initiative_ids: Iterable[int],
    fields: list[str],
    *,
    only: Target | None = None,
) -> None:
    """Add a task's fields to the end of every saved board card and table in
    these initiatives: what a plug-in shows as it arrives. A list already
    showing one keeps it where it is, and a list the fields would take past
    its limits is left as it is. A card or columns not saved draw them as
    shipped. ``only`` keeps to one target's."""
    ids = sorted(set(initiative_ids))
    if not ids or not fields:
        return
    rows = await session.exec(
        select(ToolLayout)
        .where(
            ids_in(col(ToolLayout.initiative_id), ids),
            col(ToolLayout.kind).in_(TASK_FIELD_LISTS),
            *(_of(only) if only is not None else ()),
        )
        .with_for_update()
    )
    for row in rows.all():
        if row.kind == "board":
            card = row.definition.get("card")
            if not isinstance(card, dict):
                continue
            shown = {
                (node.get("props") or {}).get("field")
                for node in _nodes([card])
                if node.get("type") == "field"
            }
            added = [
                {"type": "field", "props": {"field": field}}
                for field in fields
                if field not in shown
            ]
            if added:
                children = [*(card.get("children") or []), *added]
                _rewrite(
                    session,
                    row,
                    ListLayoutWrite,
                    {**row.definition, "card": {**card, "children": children}},
                )
        else:
            columns = row.definition.get("columns")
            if not isinstance(columns, list):
                continue
            added_columns = [field for field in fields if field not in columns]
            if added_columns:
                _rewrite(
                    session,
                    row,
                    ListLayoutWrite,
                    {**row.definition, "columns": [*columns, *added_columns]},
                )
    await session.flush()


def naming_properties(
    column: Any, ids: Iterable[int], *, as_fields: bool = False
) -> ColumnElement[bool]:
    """Whether a JSON column's text names one of these properties in a filter
    condition (``"property_id": 7``, or ``\\"property_id\\":7`` inside text a
    list keeps its filters in), and with ``as_fields`` as a field a layout
    shows (``"property:7"``). Read as text, so it finds them at any depth and
    in either spelling; it narrows what is read, and the reader decides."""
    alternatives = "|".join(str(int(property_id)) for property_id in sorted(set(ids)))
    pattern = rf'property_id\\?"\s*:\s*({alternatives})\M'
    if as_fields:
        pattern += rf'|"{PROPERTY_FIELD_PREFIX}({alternatives})"'
    return cast(column, Text).op("~")(pattern)


def naming_tags(
    column: Any, ids: Iterable[int], *, as_fields: bool = False
) -> ColumnElement[bool]:
    """Whether a JSON column's text names one of these tags: in a condition
    on its value (``"tag_id": 7``), among a filter's tags (``"tag_ids": [3,
    7]``) or a grouping's hidden groups (``"hidden": ["7"]``), in either
    spelling, and with ``as_fields`` as a field a layout shows (``"tag:7"``).
    It narrows what is read, and the reader decides."""
    alternatives = "|".join(str(int(tag_id)) for tag_id in sorted(set(ids)))
    pattern = (
        rf'tag_ids?\\?"\s*:\s*(\[[^\]]*\m)?({alternatives})\M'
        rf'|hidden\\?"\s*:\s*\[[^\]]*\\?"({alternatives})\\?"'
    )
    if as_fields:
        pattern += rf'|"{TAG_FIELD_PREFIX}({alternatives})"'
    return cast(column, Text).op("~")(pattern)


def property_remap(moved: Mapping[int, int | None]) -> Remap:
    """Each property ``moved`` names as the tag it became, or as none where it
    maps to ``None``; everything else as it is."""
    return Remap(
        statuses=lambda status_id: status_id,
        properties=lambda property_id: None if property_id in moved else property_id,
        promoted={moved_id: to for moved_id, to in moved.items() if to is not None},
    )


def tag_remap(moved: Mapping[int, int | None]) -> Remap:
    """Each tag ``moved`` names as the one it was merged into, or as none
    where it maps to ``None``; everything else as it is."""
    return Remap(
        statuses=lambda status_id: status_id,
        tags=lambda tag_id: moved.get(tag_id, tag_id),
    )


@dataclass(frozen=True)
class Followed:
    """What the filters and layouts a community keeps follow when it goes:
    properties, made a tag or deleted, or tags, merged into another. Each
    moves to the tag it now is, or to ``None``. ``model`` holds the ones
    still there; ``remap`` says what a stored row becomes, and ``naming``
    finds the rows naming one."""

    model: type[Any]
    remap: Callable[[Mapping[int, int | None]], Remap]
    naming: Callable[..., ColumnElement[bool]]


PROPERTIES = Followed(MetadataDefinition, property_remap, naming_properties)
TAGS = Followed(Tag, tag_remap, naming_tags)


async def repoint_layouts(
    session: AsyncSession,
    followed: Followed,
    initiative_id: int | None,
    moved: Mapping[int, int | None],
) -> None:
    """In every stored layout of the initiative, or of the community for
    none, show each of what ``moved`` names, by id, as the tag it now is, and
    nowhere where it maps to ``None``: what making properties a tag, merging
    a tag or deleting properties leaves behind. A layout that showed two of
    them, or one and the tag, shows it once, where it first did. Only the
    layouts naming one of them are read, and locked."""
    if not moved:
        return
    statement = select(ToolLayout).where(
        followed.naming(ToolLayout.definition, moved, as_fields=True)
    )
    if initiative_id is not None:
        statement = statement.where(ToolLayout.initiative_id == initiative_id)
    rows = await session.exec(statement.with_for_update())
    remap = followed.remap(moved)
    merged = frozenset(
        f"{TAG_FIELD_PREFIX}{to}" for to in moved.values() if to is not None
    )
    for row in rows.all():
        definition = _shown_once(remapped_definition(row.definition, remap), merged)
        if definition == row.definition:
            continue
        write = (
            DetailLayoutWrite
            if row.kind in DETAIL_LAYOUTS.get(row.tool, ())
            else ListLayoutWrite
        )
        _rewrite(session, row, write, definition)
    await session.flush()


def _shown_once(definition: dict[str, Any], fields: frozenset[str]) -> dict[str, Any]:
    """``definition`` showing each of ``fields`` once, where it first did: as
    a part, a column and a grouping."""
    seen: set[str] = set()

    def first(field: Any) -> bool:
        if field not in fields:
            return True
        if field in seen:
            return False
        seen.add(field)
        return True

    def nodes(parts: list[Any]) -> list[Any]:
        kept: list[Any] = []
        for node in parts:
            if isinstance(node, dict):
                if node.get("type") == "field" and not first(
                    (node.get("props") or {}).get("field")
                ):
                    continue
                if isinstance(node.get("children"), list):
                    node = {**node, "children": nodes(node["children"])}
            kept.append(node)
        return kept

    copy = dict(definition)
    for region in ("header", "main", "side"):
        if isinstance(copy.get(region), list):
            copy[region] = nodes(copy[region])
    if isinstance(copy.get("card"), dict):
        [copy["card"]] = nodes([copy["card"]])
    if isinstance(copy.get("columns"), list):
        seen.clear()
        copy["columns"] = [column for column in copy["columns"] if first(column)]
    if isinstance(copy.get("groupings"), list):
        seen.clear()
        copy["groupings"] = [
            grouping for grouping in copy["groupings"] if first(grouping.get("field"))
        ]
    return copy


def _rewrite(
    session: AsyncSession,
    row: ToolLayout,
    write: type[ListLayoutWrite | DetailLayoutWrite],
    definition: dict[str, Any],
) -> None:
    """Store ``definition`` on ``row``, unless it is not a layout it could hold."""
    target = Target(row.tool, row.tool_id, row.initiative_id)
    try:
        typed = {"task_type_id": row.task_type_id} if row.task_type_id else {}
        check(
            target,
            write.model_validate({"kind": row.kind, **typed, "definition": definition}),
        )
    except HTTPException, CodedError, ValidationError:
        return
    row.definition = definition
    row.updated_at = datetime.now(UTC)
    session.add(row)


def _placed_as(node: dict[str, Any]) -> tuple[Any, ...]:
    """What a part is placed as: its kind and what it draws."""
    props = node.get("props") or {}
    return (
        node.get("type"),
        props.get("field"),
        props.get("plugin"),
        props.get("part"),
    )


def _nodes(nodes: list[Any]) -> Iterable[dict[str, Any]]:
    """Every part in stored regions, at any depth."""
    for node in nodes:
        if isinstance(node, dict):
            yield node
            yield from _nodes(node.get("children") or [])
