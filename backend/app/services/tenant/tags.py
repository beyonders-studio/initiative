"""One code path for tags on things across every surface that carries them.

:func:`tag_links` is the registry, read from a community's tool set:
**every** tool carries tags, the content-level extras (``TAGGABLE_EXTRAS``:
tasks, calendar events, wiki pages, collections) do, and so does every kind
inside a tool plug-in's tool, as a task does. ``TAG_LINKS`` is the built-in
tools' (``TOOL_TAG_LINKS`` by tool, ``EXTRA_TAG_LINKS`` the extras).
Everything a surface needs — validation, replace-all, copy, bulk add and
remove, the move between initiatives, serialization — lives here, so
per-entity endpoints are wiring only.

A tag on a thing is one row of ``tag_values``: the thing by ``(entity_type,
entity_id)``, the tag, and its value there in the typed column its type keeps
it in, as a field's value is kept (``properties_service.stored_columns`` holds
it to the type); a tag with no type is ``value_boolean = true``. A tag is the
community's or one initiative's, and reaches only things of its place: the row
carries its thing's initiative, which a trigger stamps from the thing, and the
row's policy refuses a tag of another initiative (``guild_ddl._TAGS_SECTION``).

Validation runs under the session-wide soft-delete filter
(``app.db.soft_delete_filter``): a trashed tag id is indistinguishable from a
nonexistent one and rejects with ``INVALID_TAG_IDS``, as one the reader does
not see does. Reads join ``tags`` for the same reason, and every count and
filter here agrees on that.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import Table, case, delete, exists, literal, or_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from sqlalchemy.sql import Select
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import SQLModel, col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import TagMessages
from app.core.tool_set import BUILTIN_TOOLS, KEPT_TOOL_SETS, ToolSet
from app.core.tools import KINDS, TAGGABLE_EXTRAS, Tool
from app.db import gucs
from app.db.base import MODELS_BY_TABLE
from app.db.query import ids_in
from app.db.session import raise_flag, routed_tools
from app.db.tool_rows import load_row, locate
from app.models.tenant.file import File
from app.models.tenant.property import CHOICE_TYPES, VALUE_COLUMNS, PropertyType
from app.models.tenant.tag import Tag, TagValue
from app.schemas.tenant.tag import (
    TagOptionsChange,
    TagStep,
    TagSummary,
    TagUpdate,
    TagValueInput,
)
from app.services.tenant import properties as properties_service
from app.services.tenant import saved_filters, tool_layouts
from app.services.tenant.lifecycle_tree import set_columns

__all__ = [
    "EXTRA_TAG_LINKS",
    "TAG_LINKS",
    "TAG_VALUES",
    "TOOL_TAG_LINKS",
    "TagLinkSpec",
    "active_tag_ids",
    "annotate_tags",
    "bulk_edit_tags",
    "carry_tags",
    "choice_counts_for",
    "condition_tag_ids",
    "condition_tags",
    "copy_entity_tags",
    "first_tag_name",
    "flush_named",
    "held_values",
    "kept_tag_ids",
    "leaving_count",
    "merge",
    "moved",
    "purge_for_entities",
    "replace_entity_tags",
    "set_entity_tags",
    "spec_for",
    "tag_counts_for",
    "tag_links",
    "tag_summary",
    "tag_value",
    "tagged_entity_ids",
    "tagged_row",
    "tags_for",
    "untagged_clause",
    "update_tag",
    "validate_guild_tag_ids",
]

#: The tags' values, by tag, for the value machinery fields and tags share.
TAG_VALUES = properties_service.ValueTable(TagValue, "tag_id")

#: The index holding a tag's name unique in its place.
_NAME_INDEX = "ix_tags_name_unique"


@dataclass(frozen=True)
class TagLinkSpec:
    """How one kind carries tags: its table, and the kind its tags' rows name
    it by."""

    table: Table
    kind: str

    @property
    def entity(self) -> type[SQLModel]:
        """The model of a built-in kind's table."""
        return MODELS_BY_TABLE[self.table.name]


@lru_cache(KEPT_TOOL_SETS)
def tag_links(tools: ToolSet) -> dict[str, TagLinkSpec]:
    """Every kind that carries tags in a community with ``tools``, by the name
    the bulk endpoint's ``target_type`` takes: every tool, the content-level
    extras (sub-resources of a built-in tool that also carry tags), and every
    kind inside a tool plug-in's tool."""
    tables = tools.kind_tables
    kinds = (
        *(tool.kind for tool in tools),
        *TAGGABLE_EXTRAS,
        *(child.value for tool in tools.installed for child in tool.children),
    )
    return {kind: TagLinkSpec(tools.tables[tables[kind]], kind) for kind in kinds}


#: :func:`tag_links` of the built-in tools.
TAG_LINKS: dict[str, TagLinkSpec] = tag_links(BUILTIN_TOOLS)

#: Every Tool's, by the tool.
TOOL_TAG_LINKS: dict[Tool, TagLinkSpec] = {tool: TAG_LINKS[tool.value] for tool in Tool}

#: The content-level extras'.
EXTRA_TAG_LINKS: dict[str, TagLinkSpec] = {
    name: TAG_LINKS[name] for name in TAGGABLE_EXTRAS
}

#: The same registry keyed by model, so a caller holding entities need not also
#: say what they are. Derived, never a second list.
_SPEC_BY_MODEL: dict[type[SQLModel], TagLinkSpec] = {
    spec.entity: spec for spec in TAG_LINKS.values()
}


def spec_for(entity: Any) -> TagLinkSpec:
    """The spec for an entity or its model. Raises for a type that carries
    none."""
    model = entity if isinstance(entity, type) else type(entity)
    try:
        return _SPEC_BY_MODEL[model]
    except KeyError:  # pragma: no cover - a programming error, not a request
        raise KeyError(f"{model.__name__} carries no tags") from None


# ---------------------------------------------------------------------------
# The rows, as a query
# ---------------------------------------------------------------------------


def _on(spec: TagLinkSpec, entity_id: Any) -> list[Any]:
    """The tags' rows on the thing ``entity_id`` names: an id, or a column of
    an outer query, matched on the key's own columns, which it looks up."""
    return [TagValue.entity_type == spec.kind, TagValue.entity_id == entity_id]


def _joined(*columns: Any) -> Select:
    """``columns`` of the rows of tags the reader sees: joined to ``tags``,
    so a trashed tag's rows match nothing."""
    return (
        select(*columns).select_from(TagValue).join(Tag, col(Tag.id) == TagValue.tag_id)
    )


def tagged_entity_ids(
    spec: TagLinkSpec, tag_ids: Sequence[int], choice: str | None = None
) -> Select:
    """Ids of this kind carrying any of ``tag_ids``, whatever their values or
    with a value holding the option ``choice``, read from the tag's end of
    the key."""
    statement = _joined(TagValue.entity_id).where(
        TagValue.entity_type == spec.kind, ids_in(TagValue.tag_id, tag_ids)
    )
    if choice is not None:
        statement = statement.where(
            or_(
                TagValue.value_text == choice,
                col(TagValue.value_json).contains([choice]),
            )
        )
    return statement.distinct()


def untagged_clause(
    spec: TagLinkSpec, entity_id: ColumnElement[int]
) -> ColumnElement[bool]:
    """True for a row of this kind carrying no tag.

    Correlated on the id column the caller hands in — the entity table itself in
    a list filter, a subquery's column in a counts query — so one definition
    serves both and they cannot disagree about what "untagged" means.
    """
    return ~exists(_joined(TagValue.tag_id).where(*_on(spec, entity_id)))


def tag_counts_for(spec: TagLinkSpec, entity_ids: Select) -> Select:
    """``(tag_id, count)`` over the rows of this kind that ``entity_ids`` names."""
    return (
        _joined(TagValue.tag_id, func.count(TagValue.entity_id))
        .where(
            TagValue.entity_type == spec.kind,
            col(TagValue.entity_id).in_(entity_ids),
        )
        .group_by(TagValue.tag_id)
    )


def choice_counts_for(spec: TagLinkSpec, entity_ids: Select) -> Select:
    """``(tag_id, option, count)`` over the rows of this kind that
    ``entity_ids`` names: how many hold each option of a dropdown tag, for the
    rows the tag tree lists under it."""
    held = (
        _joined(
            TagValue.tag_id,
            func.jsonb_array_elements_text(
                case(
                    (
                        func.jsonb_typeof(TagValue.value_json) == "array",
                        TagValue.value_json,
                    ),
                    else_=func.jsonb_build_array(TagValue.value_text),
                )
            ).label("option"),
        )
        .where(
            TagValue.entity_type == spec.kind,
            col(TagValue.entity_id).in_(entity_ids),
            col(Tag.type).in_(CHOICE_TYPES),
        )
        .subquery()
    )
    return (
        select(held.c.tag_id, held.c.option, func.count())
        .where(held.c.option.is_not(None))
        .group_by(held.c.tag_id, held.c.option)
    )


def first_tag_name(spec: TagLinkSpec, entity_id: ColumnElement[int]) -> Any:
    """The name of the entity's first tag, alphabetically and ignoring case,
    or NULL for one with none: what a list orders by when sorted by tag."""
    return (
        _joined(func.min(func.lower(Tag.name)))
        .where(*_on(spec, entity_id))
        .scalar_subquery()
    )


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def tag_summary(tag: Tag, value: TagValue | None = None) -> TagSummary:
    """``tag`` as a thing carries it, with its ``value`` there."""
    return TagSummary(
        id=tag.id or 0,
        name=tag.name,
        color=tag.color,
        initiative_id=tag.initiative_id,
        type=tag.type,
        options=tag.options or None,
        currency=tag.currency,
        counter=tag.counter,
        value=None
        if value is None
        else properties_service.rehydrate_value(tag, value, value.value_user),
    )


async def tags_for(
    session: AsyncSession, spec: TagLinkSpec, entity_ids: Sequence[int]
) -> dict[int, list[TagSummary]]:
    """The tags of many entities of one kind, with their values, by name, in
    one query whatever the page, since every list page goes through it."""
    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}
    rows = (
        await session.exec(
            _joined(TagValue, Tag)
            .where(TagValue.entity_type == spec.kind, ids_in(TagValue.entity_id, ids))
            .options(
                selectinload(TagValue.value_user),
                selectinload(TagValue.value_file).undefer(File.smart_link_url),
            )
        )
    ).all()
    grouped: dict[int, list[TagSummary]] = defaultdict(list)
    for value, tag in sorted(rows, key=lambda pair: pair[1].name.lower()):
        grouped[value.entity_id].append(tag_summary(tag, value))
    return {entity_id: grouped.get(entity_id, []) for entity_id in ids}


async def annotate_tags(session: AsyncSession, entities: Iterable[SQLModel]) -> None:
    """Set ``.tags`` on every entity — the single serialization path.

    The kind comes from the entities themselves, so a caller never states twice
    what it is already holding. Entities whose Read schema uses
    ``from_attributes`` pick the annotation up directly.
    """
    rows = [entity for entity in entities if entity is not None]
    if not rows:
        return
    grouped = await tags_for(session, spec_for(rows[0]), [row.id for row in rows])
    for row in rows:
        object.__setattr__(row, "tags", grouped.get(row.id, []))


def condition_tag_ids(conditions: Sequence[Any]) -> list[int]:
    """The tags a list's ``tag_values`` conditions name, wherever they sit."""
    from app.db.query import iter_leaf_conditions

    ids = []
    for cond in iter_leaf_conditions(conditions, joined=True):
        if cond.field == "tag_values" and isinstance(cond.value, dict):
            try:
                ids.append(int(cond.value.get("tag_id")))
            except TypeError, ValueError:
                continue
    return ids


async def condition_tags(
    session: AsyncSession, conditions: Sequence[Any]
) -> dict[int, Tag]:
    """The tags a list's ``tag_values`` conditions name, each one the reader
    sees, by id: what the filter compares each value to."""
    ids = condition_tag_ids(conditions)
    if not ids:
        return {}
    found = await session.exec(select(Tag).where(ids_in(Tag.id, ids)))
    return {tag.id: tag for tag in found if tag.id is not None}


async def active_tag_ids(
    session: AsyncSession, spec: TagLinkSpec, entity_id: int
) -> list[int]:
    """The ids of the tags the entity carries."""
    found = await session.exec(_joined(TagValue.tag_id).where(*_on(spec, entity_id)))
    return list(found.all())


async def kept_tag_ids(
    session: AsyncSession, spec: TagLinkSpec, entity_id: int, named: Sequence[int]
) -> list[int]:
    """The ids of the tags the entity carries once a write names ``named``:
    those, and its signatures ``named`` leaves out, which stay."""
    signed = await session.exec(
        _joined(TagValue.tag_id).where(
            *_on(spec, entity_id), Tag.type == PropertyType.signature
        )
    )
    return list(dict.fromkeys([*named, *signed.all()]))


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def _invalid() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST, detail=TagMessages.INVALID_TAG_IDS
    )


async def _named(session: AsyncSession, tag_ids: Iterable[int]) -> dict[int, Tag]:
    """The tags ``tag_ids`` name, each one the reader sees; raises 400
    ``INVALID_TAG_IDS`` otherwise."""
    unique = list(dict.fromkeys(tag_ids))
    if not unique:
        return {}
    found = (await session.exec(select(Tag).where(ids_in(Tag.id, unique)))).all()
    by_id = {tag.id: tag for tag in found if tag.id is not None}
    if len(by_id) != len(unique):
        raise _invalid()
    return {tag_id: by_id[tag_id] for tag_id in unique}


async def validate_guild_tag_ids(
    session: AsyncSession, guild_id: int, tag_ids: Sequence[int]
) -> list[int]:
    """Dedup (order-preserving) and require every id to be a tag the reader
    sees; raises 400 ``INVALID_TAG_IDS`` otherwise."""
    return list(await _named(session, tag_ids))


async def tagged_row(session: AsyncSession, spec: TagLinkSpec, entity_id: int) -> Any:
    """The thing a value is written on, which a person's, a file's or a
    signature's value is held to."""
    tools = routed_tools(session)
    located = locate(tools, spec.kind)
    if located is not None:
        found = await load_row(session, located, tools, entity_id, trashed=True)
    else:
        found = await session.get(spec.entity, entity_id)
    if found is None:
        raise _invalid()
    return found


async def _values(
    session: AsyncSession,
    spec: TagLinkSpec,
    entity_id: int,
    entries: Sequence[TagValueInput],
    *,
    options: Sequence[TagOptionsChange] = (),
    steps: Sequence[TagStep] = (),
    row: Any = None,
) -> tuple[list[TagValue], bool]:
    """The rows ``entries`` put on the thing, and ``options`` and ``steps``
    change from what it holds, in this write's turn at each: each tag one the
    reader sees that reaches it, the community's or its initiative's, and
    each value held to its tag's type. Where a tag is named twice, the last
    one stands. Answers too whether they change the thing beyond its
    signatures."""
    given = {entry.tag_id: entry.value for entry in entries}
    changes = {change.tag_id: change for change in options}
    stepping = {step.tag_id: step for step in steps}
    tags = await _named(session, [*given, *changes, *stepping])
    if not tags:
        return [], False
    initiative_id = await session.scalar(
        select(func.entity_initiative(spec.kind, entity_id))
    )
    if any(tag.initiative_id not in (None, initiative_id) for tag in tags.values()):
        raise _invalid()
    held = await properties_service.in_turn(
        session,
        spec.kind,
        entity_id,
        [*changes, *stepping],
        [*changes, *stepping],
        model=TagValue,
    )
    rows = [
        tag_value(spec, entity_id, tag_id)
        for tag_id in given
        if tags[tag_id].type is None
    ]
    changed = bool(rows or changes or stepping)
    rows += [
        TagValue(
            entity_type=spec.kind,
            entity_id=entity_id,
            tag_id=tag_id,
            **properties_service.options_changed(
                tags[tag_id],
                list(stored.value_json or []) if (stored := held.get(tag_id)) else [],
                change,
            ),
        )
        for tag_id, change in changes.items()
    ]
    rows += [
        TagValue(
            entity_type=spec.kind,
            entity_id=entity_id,
            tag_id=tag_id,
            **properties_service.stepped(
                tags[tag_id],
                stored.value_number if (stored := held.get(tag_id)) else None,
                step,
            ),
        )
        for tag_id, step in stepping.items()
    ]
    valued = [
        (tags[tag_id], value) for tag_id, value in given.items() if tags[tag_id].type
    ]
    if valued:
        stored, wrote = await properties_service.stored_columns(
            session,
            row if row is not None else await tagged_row(session, spec, entity_id),
            valued,
            initiative_id=initiative_id,
            named_by="tag_id",
        )
        rows += [
            TagValue(entity_type=spec.kind, entity_id=entity_id, tag_id=tag.id, **cols)
            for tag, cols in stored
        ]
        changed = changed or wrote
    return rows, changed


def tag_value(spec: TagLinkSpec, entity_id: int, tag_id: int) -> TagValue:
    """A tag that holds no value on a thing, for a caller adding it to the
    session itself: what an import does for a new thing, with nothing to
    deduplicate against."""
    return TagValue(
        entity_type=spec.kind, entity_id=entity_id, tag_id=tag_id, value_boolean=True
    )


#: The signature tags, whose values are their signer's alone to write.
_SIGNATURES = select(Tag.id).where(Tag.type == PropertyType.signature)


def _drop(spec: TagLinkSpec, entity_ids: Sequence[int], tag_ids: Sequence[int] | None):
    """DELETE for the tags on these entities, optionally narrowed to some."""
    statement = delete(TagValue).where(
        col(TagValue.entity_type) == spec.kind, ids_in(TagValue.entity_id, entity_ids)
    )
    if tag_ids is not None:
        statement = statement.where(ids_in(TagValue.tag_id, tag_ids))
    return statement


async def purge_for_entities(
    session: AsyncSession, spec: TagLinkSpec, entity_ids: Sequence[int]
) -> None:
    """Remove every tag on these things, as they are purged: nothing carries
    a tag's row out with the thing it names."""
    await session.exec(_drop(spec, entity_ids, None))


async def replace_entity_tags(
    session: AsyncSession,
    spec: TagLinkSpec,
    entity_id: int,
    tags: Sequence[TagValueInput],
    *,
    row: Any = None,
) -> None:
    """Replace the entity's tags with ``tags``, but the signatures ``tags``
    doesn't name. Does not commit."""
    rows, _ = await _values(session, spec, entity_id, tags, row=row)
    named = [entry.tag_id for entry in tags]
    await session.exec(
        _drop(spec, [entity_id], None).where(
            col(TagValue.tag_id).not_in(_SIGNATURES) | ids_in(TagValue.tag_id, named)
        )
    )
    session.add_all(rows)


async def set_entity_tags(
    session: AsyncSession,
    spec: TagLinkSpec,
    *,
    guild_id: int,
    entity_id: int,
    tags: Sequence[TagValueInput],
    row: Any = None,
) -> list[int]:
    """Validate then replace — the whole single-entity write in one call.
    Returns the ids of the tags it carries. Does not commit."""
    await replace_entity_tags(session, spec, entity_id, tags, row=row)
    return list(dict.fromkeys(entry.tag_id for entry in tags))


async def copy_entity_tags(
    session: AsyncSession,
    spec: TagLinkSpec,
    copies: Mapping[int, int],
    *,
    beside: bool = True,
) -> None:
    """Copy the tags and their values from each source entity to its copy
    (``{source_id: target_id}``), but a trashed tag's and a signature, which
    the copy was never given; an initiative's tags only where the copy stays
    ``beside`` its source, in its initiative. Two queries however many
    entities are copied. Does not commit."""
    if not copies:
        return
    rows = (
        await session.exec(
            _joined(TagValue).where(
                TagValue.entity_type == spec.kind,
                ids_in(TagValue.entity_id, list(copies)),
                col(Tag.type).is_distinct_from(PropertyType.signature),
                *(() if beside else (col(Tag.initiative_id).is_(None),)),
            )
        )
    ).all()
    session.add_all(
        TagValue(
            **{
                **value.model_dump(
                    exclude={"initiative_id", "created_at", "updated_at"}
                ),
                "entity_id": copies[value.entity_id],
            }
        )
        for value in rows
    )


#: A tag value's columns that are not what it holds.
_NOT_THE_VALUE = {"entity_id", "initiative_id", "created_at", "updated_at"}


async def held_values(
    session: AsyncSession, spec: TagLinkSpec, entity_id: int
) -> dict[int, dict[str, Any]]:
    """What each tag on the entity holds there, by tag id."""
    rows = await session.exec(select(TagValue).where(*_on(spec, entity_id)))
    return {row.tag_id: row.model_dump(exclude=_NOT_THE_VALUE) for row in rows}


async def carry_tags(
    session: AsyncSession,
    spec: TagLinkSpec,
    source_id: int,
    target_ids: Sequence[int],
    tag_ids: Sequence[int] | None,
    restated: Collection[int] = (),
) -> None:
    """Give each of ``target_ids`` exactly the tags of ``tag_ids`` the reader
    still sees that reach it: what a series of tasks shares. A value a target
    has stays, but for the tags of ``restated``, whose value an edit of them
    all changed; one it lacks comes from ``source_id``, or goes on empty, as a
    signature always does: a target's signatures are its own, and stay. With
    ``tag_ids`` None the targets keep the tags they have, and take the tags
    of ``restated`` alone. Does not commit."""
    named = list(restated) if tag_ids is None else tag_ids
    live = {
        tag.id: tag
        for tag in (await session.exec(select(Tag).where(ids_in(Tag.id, named))))
    }
    targets = list(dict.fromkeys(target_ids))
    dropped = ids_in(TagValue.tag_id, list(restated))
    if tag_ids is not None:
        dropped = col(TagValue.tag_id).not_in(list(live)) | dropped
    await session.exec(
        _drop(spec, targets, None).where(
            dropped, col(TagValue.tag_id).not_in(_SIGNATURES)
        )
    )
    have = set(
        (
            await session.exec(
                select(TagValue.entity_id, TagValue.tag_id).where(
                    TagValue.entity_type == spec.kind,
                    ids_in(TagValue.entity_id, targets),
                )
            )
        ).all()
    )
    source = {
        value.tag_id: value
        for value in (
            await session.exec(
                select(TagValue).where(
                    *_on(spec, source_id), ids_in(TagValue.tag_id, list(live))
                )
            )
        )
    }
    places = dict(
        (
            await session.exec(
                select(
                    spec.table.c.id, func.entity_initiative(spec.kind, spec.table.c.id)
                ).where(ids_in(spec.table.c.id, targets))
            )
        ).all()
    )
    for target in targets:
        for tag_id, tag in live.items():
            if (target, tag_id) in have or tag.initiative_id not in (
                None,
                places.get(target),
            ):
                continue
            found = source.get(tag_id)
            if found is not None and tag.type != PropertyType.signature:
                columns = found.model_dump(exclude=_NOT_THE_VALUE)
                session.add(TagValue(**columns, entity_id=target))
            else:
                session.add(
                    TagValue(
                        entity_type=spec.kind,
                        entity_id=target,
                        tag_id=tag_id,
                        value_boolean=True if tag.type is None else None,
                    )
                )


async def bulk_edit_tags(
    session: AsyncSession,
    spec: TagLinkSpec,
    *,
    entity_ids: Sequence[int],
    add: Sequence[TagValueInput],
    remove_tag_ids: Sequence[int],
    options: Sequence[TagOptionsChange] = (),
    steps: Sequence[TagStep] = (),
) -> None:
    """Put tags on and take them off many entities in the current transaction.

    The caller authorizes every entity. A tag put on with a value replaces
    the one an entity has; one put on without a value is added where it is
    not, and left as it is where it is; ``options`` and ``steps`` change
    multi-select values and step counters from what each holds; removes are a
    single DELETE. Also bumps each entity's ``updated_at`` when its table has one,
    unless only signatures were written, so a signing doesn't read as a
    change. Does not commit.
    """
    if not entity_ids:
        return
    bare = {entry.tag_id for entry in add if "value" not in entry.model_fields_set}
    held: set[tuple[int, int]] = set()
    if bare:
        result = await session.exec(
            select(TagValue.entity_id, TagValue.tag_id).where(
                col(TagValue.entity_type) == spec.kind,
                ids_in(TagValue.entity_id, entity_ids),
                ids_in(TagValue.tag_id, bare),
            )
        )
        held = {(entity_id, tag_id) for entity_id, tag_id in result.all()}
    rows: list[TagValue] = []
    changed = bool(remove_tag_ids)
    for entity_id in entity_ids:
        written, wrote = await _values(
            session,
            spec,
            entity_id,
            [entry for entry in add if (entity_id, entry.tag_id) not in held],
            options=options,
            steps=steps,
        )
        rows += written
        changed = changed or wrote
    dropped = [
        *remove_tag_ids,
        *(entry.tag_id for entry in add if entry.tag_id not in bare),
        *(change.tag_id for change in options),
        *(step.tag_id for step in steps),
    ]
    await session.exec(_drop(spec, entity_ids, dropped))
    session.add_all(rows)
    if changed and "updated_at" in spec.table.c:
        await set_columns(
            session, spec.table, entity_ids, {"updated_at": datetime.now(UTC)}
        )


async def moved(session: AsyncSession, kind: str, entity_ids: Sequence[int]) -> None:
    """Once these things of ``kind`` have moved to another initiative, or out
    of any: the tags of an initiative they left come off them, and the rest
    take their new initiative, which the trigger stamps from each thing.
    Flushes the move first."""
    if not entity_ids:
        return
    await session.flush()
    there = func.entity_initiative(TagValue.entity_type, TagValue.entity_id)
    await session.exec(
        delete(TagValue).where(
            col(TagValue.entity_type) == kind,
            ids_in(TagValue.entity_id, entity_ids),
            col(TagValue.tag_id).in_(
                select(Tag.id).where(
                    col(Tag.initiative_id).is_not(None),
                    col(Tag.initiative_id).is_distinct_from(there),
                )
            ),
        )
    )
    await session.exec(
        update(TagValue)
        .where(
            col(TagValue.entity_type) == kind, ids_in(TagValue.entity_id, entity_ids)
        )
        .values(initiative_id=None)
    )


async def flush_named(session: AsyncSession) -> None:
    """Flush what is pending, refusing with 409 ``TAG_NAME_ALREADY_EXISTS`` a
    tag named as another in its place is. Asked of the index, which counts the
    tags the writer does not see too, so a taken name answers the same
    whoever holds it."""
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as error:
        if _NAME_INDEX not in str(error.orig):
            raise
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=TagMessages.NAME_ALREADY_EXISTS,
        ) from None


async def get_tag(session: AsyncSession, tag_id: int) -> Tag:
    """The tag ``tag_id`` the reader sees, or not found."""
    tag = (await session.exec(select(Tag).where(Tag.id == tag_id))).one_or_none()
    if tag is None:
        raise KINDS["tag"].not_found()
    return tag


def place_of(tag: Tag, changes: TagUpdate) -> int | None:
    """Where ``changes`` put ``tag``: an initiative, or none for the
    community."""
    if changes.to_community:
        return None
    if changes.initiative_id is not None:
        return changes.initiative_id
    return tag.initiative_id


async def update_tag(session: AsyncSession, tag: Tag, changes: TagUpdate) -> Tag:
    """Write ``changes`` to ``tag`` and flush it, which the caller commits:
    its name, unique in its place, its color and position, its place, and
    what its type takes. The database refuses anybody but whoever sets the
    tag's place up, unless the change only adds options
    (``guild_ddl._TAGS_SECTION``)."""
    data = changes.model_dump(exclude_unset=True)
    if data.get("name") is not None:
        tag.name = data["name"].strip()
    if data.get("color") is not None:
        tag.color = data["color"]
    if data.get("position") is not None:
        tag.position = data["position"]
    if tag.type in CHOICE_TYPES and changes.options is not None:
        tag.options = [option.model_dump() for option in changes.options]
    if tag.type is PropertyType.currency and changes.currency is not None:
        tag.currency = changes.currency.value
    if tag.type is PropertyType.counter and changes.counter is not None:
        tag.counter = changes.counter.model_dump()
    place = place_of(tag, changes)
    if place != tag.initiative_id:
        # A tag moving into an initiative comes off what that one does not
        # reach, the ground moving under archived and trashed things too.
        if place is not None:
            await raise_flag(session, gucs.RESTRUCTURING)
            await session.exec(_leaving(tag, place))
        tag.initiative_id = place
    tag.updated_at = datetime.now(UTC)
    session.add(tag)
    await flush_named(session)
    return tag


def _leaving(tag: Tag, place: int) -> Any:
    """The rows of ``tag`` on things ``place``, an initiative, does not
    reach."""
    return delete(TagValue).where(
        col(TagValue.tag_id) == tag.id,
        col(TagValue.initiative_id).is_distinct_from(place),
    )


async def leaving_count(session: AsyncSession, tag: Tag, place: int | None) -> int:
    """How many things moving ``tag`` to ``place`` takes it off: none for
    the community, which reaches them all."""
    if place is None or place == tag.initiative_id:
        return 0
    found = await session.scalar(
        select(func.count())
        .select_from(TagValue)
        .where(
            col(TagValue.tag_id) == tag.id,
            col(TagValue.initiative_id).is_distinct_from(place),
        )
    )
    return found or 0


async def merge(session: AsyncSession, source: Tag, target: Tag) -> None:
    """Merge ``source`` into ``target``, which the caller has checked the
    request sets up at both ends, then trashes ``source`` and commits.

    ``target`` gains its options, by value, and its values on what ``target``
    reaches; where a thing carries both, the most recently updated stands.
    Its values on things ``target`` does not reach go, as moving it there
    would take them off (:func:`leaving_count`). Every saved filter and
    layout naming it names ``target`` (``saved_filters.follow``). Two tags
    merge only of one type, and money in one currency, and only when the
    request may edit everything ``source`` is on, so none of its values is
    lost unasked."""
    if source.id == target.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=TagMessages.MERGE_INTO_ITSELF,
        )
    if (source.type, source.currency) != (target.type, target.currency):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=TagMessages.MERGE_TYPES_DIFFER,
        )
    of_source = col(TagValue.tag_id) == source.id
    if not await properties_service.every_value_editable(session, TagValue, of_source):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=TagMessages.MERGE_VALUE_NOT_EDITABLE,
        )
    # Locked and read again, so options another request adds meanwhile stay.
    await session.refresh(target, with_for_update=True)
    if target.type in CHOICE_TYPES:
        offered = {option.get("value") for option in target.options or ()}
        target.options = [
            *(target.options or ()),
            *(o for o in source.options or () if o.get("value") not in offered),
        ]
    target.updated_at = datetime.now(UTC)
    session.add(target)

    table = TagValue.__table__
    key = ["entity_type", "entity_id", "tag_id"]
    kept = [*VALUE_COLUMNS, "updated_at"]
    moving = select(
        table.c.entity_type,
        table.c.entity_id,
        literal(target.id),
        *(table.c[column_name] for column_name in kept),
        table.c.created_at,
    ).where(table.c.tag_id == source.id)
    if target.initiative_id is not None:
        moving = moving.where(table.c.initiative_id == target.initiative_id)
    moved = pg_insert(table).from_select([*key, *kept, "created_at"], moving)
    await session.exec(
        moved.on_conflict_do_update(
            index_elements=key,
            set_={column_name: moved.excluded[column_name] for column_name in kept},
            where=table.c.updated_at < moved.excluded.updated_at,
        )
    )
    await session.exec(delete(TagValue).where(of_source))
    await saved_filters.follow(
        session,
        source.initiative_id,
        {int(source.id or 0): int(target.id or 0)},
        tool_layouts.TAGS,
    )
