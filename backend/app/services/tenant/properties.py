"""Properties — every custom value but a tag's, whoever owns its definition — the
one seam.

A definition (``properties``) is owned by a tool, a collection, an installed
plug-in or a form version, and its values live in one table,
``property_values``, addressed by ``(entity_type, entity_id)``. A task carries
its project's properties, an event its calendar's, a file in a collection that
collection's, and an item
(``ITEM_KINDS``) or an install itself the values an install keeps. This module
is the only code that turns a target or an owner into behaviour.
:data:`PROPERTY_LINKS` holds one :class:`PropertyLinkSpec` per target, derived
from the registries the policies are rendered from, and every surface — the
write route, the read field, list filters, copying and moving — reads it.

Responsibilities:
* Validate raw input values against a definition's type and return the typed
  columns to store.
* Replace-all and partial writes, the annotation every serializer reads, and
  the copy and drop a duplicate, an occurrence, a move or a purge asks for.
* List filter predicates over the value table.
* What an installed plug-in keeps (the last part of this module): its values
  by key, held to the plug-in kit's contract.

The caller owns session lifecycle (commit) — these functions only issue the
in-transaction statements; RLS context replays automatically on each
transaction.
"""

import json
import time
from collections import defaultdict
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import (
    Any,
)

from fastapi import HTTPException, status
from pydantic import AnyHttpUrl, TypeAdapter, ValidationError
from pydantic_core import PydanticCustomError
from sqlalchemy import (
    Boolean,
    Integer,
    Table,
    and_,
    any_,
    bindparam,
    cast,
    column,
    exists,
    false,
    func,
    insert,
    literal,
    literal_column,
    not_,
    null,
    or_,
    true,
    tuple_,
    update,
    values,
)
from sqlalchemy.dialects.postgresql import ARRAY, distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import aliased, joinedload, selectinload
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import SQLModel, col, delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.errors import PluginChannelError
from app.core.identity_boundary import current_install_boundary
from app.core.messages import (
    PluginChannelMessages,
    PluginMessages,
    PropertyMessages,
    TagMessages,
)
from app.core.plugin_scopes import tool_resource
from app.core.tool_set import BUILTIN_TOOLS, ToolRecord, ToolSet
from app.core.tools import (
    INSTALL_PROPERTY_KIND,
    ITEM_KINDS,
    KINDS,
    PROPERTY_TARGETS,
    Tool,
)
from app.db import cohorts
from app.db.advisory_locks import LockNamespace, advisory_lock
from app.db.authorization import standing_arg
from app.db.base import MODELS_BY_TABLE
from app.db.guild_standing import GuildContext, InstallContext
from app.db.initiative_rls import entity_tables, governing_path
from app.db.query import ids_in, iter_leaf_conditions, relative_date
from app.db.request_context import SystemGuild
from app.db.session import (
    RLS_CONTEXT_MAX_AGE_SECONDS,
    guild_context,
    routed_guild_id,
    routed_tools,
    set_rls_context,
)
from app.db.tool_rows import ToolRow, locate
from app.models.platform.identity_ref import IdentityEntity
from app.models.platform.user import User
from app.models.platform.user_profile_view import MemberProfile
from app.models.tenant.file import File
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.plugin_placement import PluginPlacement
from app.models.tenant.project import Project
from app.models.tenant.property import (
    CHOICE_TYPES,
    PERSON_TYPES,
    REF_LENGTH,
    VALUE_COLUMNS,
    PropertyDefinition,
    PropertyType,
    PropertyValue,
)
from app.models.tenant.tag import Tag, TagValue
from app.models.tenant.task import Task
from app.schemas.query import FilterOp
from app.schemas.tenant.property import (
    MAX_PROPERTY_FILTERS,
    CounterSettings,
    PropertyOption,
    PropertyOptionsChange,
    PropertyStep,
    PropertySummary,
    PropertyValueInput,
)
from app.schemas.tenant.tag import TagOptionsChange, TagStep
from app.services import audit as audit_service
from app.services.marketplace import contract
from app.services.marketplace.expressions import UNDEFINED
from app.services.marketplace.manifest_values import is_identifier, is_property_key
from app.services.marketplace.registration_lookup import RegistrationSnapshot
from app.services.marketplace.widget_meta import in_language
from app.services.tenant import named_people, saved_filters

_HTTP_URL_ADAPTER = TypeAdapter(AnyHttpUrl)


# ---------------------------------------------------------------------------
# The seam
# ---------------------------------------------------------------------------


#: Run after a target's values changed, for a target whose own shape reacts:
#: ``(session, row)``.
ValuesChanged = Callable[[AsyncSession, Any], Awaitable[None]]


@dataclass(frozen=True)
class PropertyLinkSpec:
    """How one target carries properties.

    Three facts, all read from registries that already hold them: the row's
    model (from its table), the tool whose sharing governs it, and the column
    on the row naming that tool's row — ``None`` where the row IS the tool row.
    ``shared`` is false for a row no sharing governs (a collection), which
    answers to its tool in its initiative alone. A tool plug-in's row
    (:func:`link_for` a ``ToolRow``) has its table for a model and its tool's
    record, and carries its tool's row with it.
    """

    target: str
    model: type[SQLModel] | Table
    tool: Tool | ToolRecord
    via: str | None
    changed: ValuesChanged | None = None
    shared: bool = True

    def governing_id(self, row: Any) -> int:
        if isinstance(row, ToolRow):
            return row.tool["id"]
        return row.id if self.via is None else getattr(row, self.via)

    def governing(self, row: Any, initiative_id: int | None) -> Any:
        """What decides who may be named on ``row``."""
        if not self.shared:
            return named_people.Governing.of_collection(row)
        return named_people.Governing(self.tool, self.governing_id(row), initiative_id)


async def _occurrences_follow(session: AsyncSession, row: Any) -> None:
    """A series' values carry to the occurrences that follow it."""
    from app.services.tenant import calendar_occurrences

    await calendar_occurrences.followed(session, row, "properties")


#: What a target does when its values change, beyond the write itself.
_CHANGED: dict[str, ValuesChanged] = {"calendar_event": _occurrences_follow}


def _link(target: str, models: dict[str, type[SQLModel]]) -> PropertyLinkSpec:
    table = entity_tables(BUILTIN_TOOLS)[target]
    kind = KINDS[target]
    if kind.standalone:
        return PropertyLinkSpec(
            target=target, model=models[table], tool=kind.tool, via=None, shared=False
        )
    governed = governing_path(table)
    if governed is None:  # pragma: no cover - every target has a tool
        raise RuntimeError(f"no single tool governs {table!r}")
    tool, hops = governed
    if len(hops) > 1:  # pragma: no cover - a target is a tool or one hop under it
        raise RuntimeError(f"{table!r} is more than one hop from its tool")
    return PropertyLinkSpec(
        target=target,
        model=models[table],
        tool=tool,
        via=hops[0][0] if hops else None,
        changed=_CHANGED.get(target),
    )


def _links() -> dict[str, PropertyLinkSpec]:
    return {target: _link(target, MODELS_BY_TABLE) for target in PROPERTY_TARGETS}


#: One spec per ``PROPERTY_TARGETS`` entry, keyed by the wire name.
PROPERTY_LINKS: dict[str, PropertyLinkSpec] = _links()

#: The same registry keyed by model, so a caller holding rows need not also say
#: what they are. Derived, never a second list.
PROPERTY_LINKS_BY_MODEL: dict[type[SQLModel] | Table, PropertyLinkSpec] = {
    spec.model: spec for spec in PROPERTY_LINKS.values()
}


def link_for(entity: Any, tools: ToolSet = BUILTIN_TOOLS) -> PropertyLinkSpec:
    """The spec for a row or its model, or for a tool plug-in's row, one of
    ``tools``'. Raises for a type that carries none."""
    if isinstance(entity, ToolRow):
        kind = tools.table_kinds[entity.table.name]
        located = locate(tools, kind)
        if located is None:  # pragma: no cover - a row of a table no tool has
            raise KeyError(f"{kind} is no installed tool's")
        return PropertyLinkSpec(
            target=kind, model=entity.table, tool=located.tool, via=None
        )
    model = entity if isinstance(entity, type) else type(entity)
    try:
        return PROPERTY_LINKS_BY_MODEL[model]
    except KeyError:  # pragma: no cover - a programming error, not a request
        raise KeyError(f"{model.__name__} carries no properties") from None


@dataclass(frozen=True)
class ValueTable:
    """A table values are kept in by type (:class:`TypedValues`), and the
    column naming what each value is of: a field's, or a tag's."""

    model: Any
    key: str

    def column(self, name: str) -> Any:
        return getattr(self.model, name)


#: A field's values, by property.
FIELD_VALUES = ValueTable(PropertyValue, "property_id")


def _of(target: str, entity_ids: Iterable[int]) -> Any:
    """The value rows on these ``target`` rows."""
    return (PropertyValue.entity_type == target) & ids_in(
        PropertyValue.entity_id, entity_ids
    )


def _carried(owner: tuple[str, int, bool] | None, form_version_id: int | None) -> Any:
    """The definitions people write on a row together: its ``owner``'s
    properties (:func:`owner_of`), or with ``form_version_id`` that version's
    questions, on a response to it. Anything else holds none people write."""
    if form_version_id is not None:
        return PropertyDefinition.form_version_id == form_version_id
    if owner is not None:
        return owned_by(*owner)
    return false()


def owned_by(owner: str, owner_id: Any, own: bool = False) -> Any:
    """The properties of the tool or collection ``(owner, owner_id)``: those of
    the items inside it, or with ``own`` the tool's own."""
    return (
        (col(PropertyDefinition.owner) == owner)
        & (PropertyDefinition.owner_id == owner_id)
        & (col(PropertyDefinition.own).is_(own))
    )


def owner_of(
    row: Any, collection_id: int | None = None, tools: ToolSet = BUILTIN_TOOLS
) -> tuple[str, int, bool] | None:
    """Whose properties ``row`` carries, and whether they are that owner's
    own: with ``collection_id`` that collection's, on a file in it; the tool
    it is inside, for a kind of
    :attr:`~app.core.tool_set.ToolSet.property_items` (a task its project's);
    and a tool its own. Anything else carries none."""
    if collection_id is not None:
        return "collection", collection_id, False
    target = link_for(row, tools).target
    if (held := tools.property_items.get(target)) is not None:
        return held[0], getattr(row, held[2]), False
    return (target, row.id, True) if target in tools.by_kind else None


def _values_of(definitions: Any) -> Any:
    """The value rows of the definitions ``definitions`` selects."""
    return col(PropertyValue.property_id).in_(
        select(PropertyDefinition.id).where(definitions)
    )


#: The types whose value is ``value_number``.
_NUMBER_TYPES = frozenset(
    {
        PropertyType.number,
        PropertyType.currency,
        PropertyType.scale,
        PropertyType.counter,
    }
)

#: The range of a scale.
SCALE_RANGE = range(101)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _empty_columns() -> dict[str, Any]:
    """Return all typed value columns set to None (baseline for an update)."""
    return {col: None for col in VALUE_COLUMNS}


def _bad_value(code: str = PropertyMessages.INVALID_VALUE_FOR_TYPE) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=code)


def _coerce_text(raw: Any) -> str:
    if not isinstance(raw, str):
        raise _bad_value()
    stripped = raw.strip()
    if not stripped:
        raise _bad_value()
    return stripped


def _coerce_number(raw: Any) -> Decimal:
    if isinstance(raw, bool):
        raise _bad_value()
    try:
        if isinstance(raw, Decimal):
            return raw
        if isinstance(raw, (int, float)):
            return Decimal(str(raw))
        if isinstance(raw, str):
            return Decimal(raw.strip())
    except (InvalidOperation, ValueError) as exc:
        raise _bad_value() from exc
    raise _bad_value()


def _coerce_scale(raw: Any) -> Decimal:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw not in SCALE_RANGE:
        raise _bad_value()
    return Decimal(raw)


def _within(defn: PropertyDefinition | Tag, number: Decimal) -> Decimal:
    """``number`` held to a counter's bounds."""
    settings = CounterSettings.model_validate(defn.counter or {})
    if settings.min is not None:
        number = max(number, Decimal(str(settings.min)))
    if settings.max is not None:
        number = min(number, Decimal(str(settings.max)))
    return number


def _coerce_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    raise _bad_value()


def _coerce_date(raw: Any) -> date:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    if isinstance(raw, str):
        try:
            return date.fromisoformat(raw)
        except ValueError as exc:
            raise _bad_value() from exc
    raise _bad_value()


def _coerce_datetime(raw: Any) -> datetime:
    if isinstance(raw, datetime):
        return raw
    if isinstance(raw, str):
        try:
            return datetime.fromisoformat(raw)
        except ValueError as exc:
            raise _bad_value() from exc
    raise _bad_value()


def _coerce_url(raw: Any) -> str:
    if not isinstance(raw, str):
        raise _bad_value()
    candidate = raw.strip()
    if not candidate:
        raise _bad_value()
    try:
        _HTTP_URL_ADAPTER.validate_python(candidate)
    except ValidationError as exc:
        raise _bad_value() from exc
    return candidate


def _option_slugs(defn: PropertyDefinition | Tag) -> set[str]:
    options = defn.options or []
    slugs: set[str] = set()
    for opt in options:
        slug = (
            opt.get("value") if isinstance(opt, dict) else getattr(opt, "value", None)
        )
        if slug:
            slugs.add(slug)
    return slugs


def _parsed_options(
    defn: PropertyDefinition, language: str = "en"
) -> list[PropertyOption]:
    """``defn``'s options, each labelled in ``language`` where it is labelled
    in several (a plug-in's, :func:`_option`)."""
    if not defn.options:
        return []
    parsed: list[PropertyOption] = []
    for raw in defn.options:
        if isinstance(raw, PropertyOption):
            parsed.append(raw)
            continue
        if isinstance(raw, dict):
            labelled = in_language(raw.get("labels"), language)
            try:
                parsed.append(
                    PropertyOption(
                        **{**raw, **({"label": labelled} if labelled else {})}
                    )
                )
            except ValidationError:
                # Options in the DB that fail schema validation are ignored
                # at serialize time — they can't be produced through the API.
                continue
    return parsed


def is_empty_value(raw_value: Any) -> bool:
    """Return True when ``raw_value`` represents "attached but no value".

    Attached-but-empty property rows are allowed so a user can add a
    property definition to anything without being forced to
    enter a value — the row persists (all typed columns null) and the "is
    empty" filter can match it.
    """
    if raw_value is None:
        return True
    if isinstance(raw_value, str) and not raw_value.strip():
        return True
    return isinstance(raw_value, (list, tuple)) and len(raw_value) == 0


def _validate_value_for_type(
    defn: PropertyDefinition, raw_value: Any
) -> dict[str, Any]:
    """Return the typed-column dict for ``raw_value`` under ``defn``.

    When ``raw_value`` is "empty" (None, blank string, empty list) the
    returned dict has every typed column set to None — the row still
    persists as an attached-but-empty record.

    Raises ``HTTPException`` 400 on type mismatches or select/option
    issues. Who a ``user_reference`` may name, and which file a ``file`` may,
    is asked of the whole set by :func:`write_values`, which also signs a
    ``signature``: its value here is the name the signer typed.
    """
    cols = _empty_columns()

    if is_empty_value(raw_value):
        return cols

    ptype = defn.type

    if ptype in (PropertyType.text, PropertyType.signature):
        cols["value_text"] = _coerce_text(raw_value)
    elif ptype is PropertyType.number:
        cols["value_number"] = _coerce_number(raw_value)
    elif ptype is PropertyType.currency:
        amount = _coerce_number(raw_value)
        if not amount.is_finite():
            raise _bad_value()
        cols["value_number"] = amount
    elif ptype is PropertyType.scale:
        cols["value_number"] = _coerce_scale(raw_value)
    elif ptype is PropertyType.counter:
        count = _coerce_number(raw_value)
        if not count.is_finite():
            raise _bad_value()
        cols["value_number"] = _within(defn, count)
    elif ptype is PropertyType.checkbox:
        cols["value_boolean"] = _coerce_bool(raw_value)
    elif ptype is PropertyType.date:
        cols["value_date"] = _coerce_date(raw_value)
    elif ptype is PropertyType.datetime:
        cols["value_datetime"] = _coerce_datetime(raw_value)
    elif ptype is PropertyType.url:
        cols["value_text"] = _coerce_url(raw_value)
    elif ptype is PropertyType.select:
        slug = _coerce_text(raw_value)
        if slug not in _option_slugs(defn):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=PropertyMessages.OPTION_NOT_IN_DEFINITION,
            )
        cols["value_text"] = slug
    elif ptype is PropertyType.multi_select:
        if not isinstance(raw_value, (list, tuple)):
            raise _bad_value()
        valid = _option_slugs(defn)
        slugs: list[str] = []
        seen: set[str] = set()
        for entry in raw_value:
            slug = _coerce_text(entry)
            if slug not in valid:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=PropertyMessages.OPTION_NOT_IN_DEFINITION,
                )
            if slug not in seen:
                seen.add(slug)
                slugs.append(slug)
        cols["value_json"] = slugs
    elif ptype in (PropertyType.user_reference, PropertyType.file):
        if not isinstance(raw_value, int) or isinstance(raw_value, bool):
            raise _bad_value()
        cols[typed_column_for_property(ptype).key] = raw_value
    else:  # pragma: no cover - defensive; PropertyType is closed
        raise _bad_value()

    return cols


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


async def write_values(
    session: AsyncSession,
    row: Any,
    values: Sequence[PropertyValueInput],
    *,
    initiative_id: int | None,
    removed: Sequence[int] | None = None,
    options: Sequence[PropertyOptionsChange] = (),
    steps: Sequence[PropertyStep] = (),
    collection_id: int | None = None,
    form_version_id: int | None = None,
) -> bool:
    """Replace every property value on ``row`` with ``values``, but the
    signatures ``values`` doesn't name. Given ``removed``, write only the
    properties ``values`` names and take off the ones ``removed`` names,
    leaving every other value as it is, so two writes of different properties
    both stand. ``options`` (with ``removed``) changes options of multi-select
    values, and ``steps`` steps counters, against what each holds when it is
    written, so two changes of the same value both stand too.

    Each value's definition must belong to ``initiative_id`` — the row's own
    initiative — a person a value names must be able to open the tool row
    that governs ``row``, and a file a value names must be one of that
    initiative's that the writer reads. A signature's value is the name its
    signer types: the writer signs it, now, and only a person writing as
    themselves may, which a plug-in, an import or a sweep is not. The values
    are the properties of the tool ``row`` is inside (a task's project's), or
    of a tool its own;
    with ``collection_id`` that collection's properties on ``row``, a file in
    it; or with ``form_version_id`` that version's questions on ``row``, a
    response to it, whose form may belong to no initiative. No write touches
    another's, nor a plug-in's values. The caller has authorized the write
    and owns the commit.

    Answers whether the write changes ``row`` beyond its signatures, which a
    replace of every value always does.
    """
    tools = routed_tools(session)
    spec = link_for(row, tools)
    owner = None if form_version_id else owner_of(row, collection_id, tools)
    held = _of(spec.target, [row.id]) & _values_of(_carried(owner, form_version_id))
    named_ids = [
        *(removed or ()),
        *(entry.property_id for entry in values),
        *(change.property_id for change in options),
        *(step.property_id for step in steps),
    ]
    stored = await in_turn(
        session,
        spec.target,
        row.id,
        named_ids,
        [*(change.property_id for change in options), *(s.property_id for s in steps)],
    )
    if removed is None:
        await session.exec(
            delete(PropertyValue).where(
                held,
                ~_values_of(PropertyDefinition.type == PropertyType.signature)
                | ids_in(col(PropertyValue.property_id), named_ids),
            )
        )
    elif named_ids:
        await session.exec(
            delete(PropertyValue).where(
                held,
                ids_in(PropertyValue.property_id, named_ids),
            )
        )
    changed = removed is None or bool(removed or options or steps)
    if not values and not options and not steps:
        return changed

    requested_ids = [v.property_id for v in values]
    if len(requested_ids) != len(set(requested_ids)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=PropertyMessages.INVALID_VALUE_FOR_TYPE,
        )

    definitions = await load_definitions_by_ids(
        session,
        [
            *requested_ids,
            *(change.property_id for change in options),
            *(step.property_id for step in steps),
        ],
    )

    def definition(property_id: int) -> PropertyDefinition:
        defn = definitions.get(property_id)
        if (
            defn is None
            or defn.install_id is not None
            or defn.form_version_id != form_version_id
            or (defn.owner, defn.owner_id, defn.own) != (owner or (None, None, False))
            or (form_version_id is None and defn.initiative_id != initiative_id)
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=PropertyMessages.DEFINITION_NOT_FOUND,
            )
        return defn

    rows = [
        PropertyValue(
            entity_type=spec.target,
            entity_id=row.id,
            property_id=change.property_id,
            **options_changed(
                definition(change.property_id),
                list(held.value_json or [])
                if (held := stored.get(change.property_id))
                else [],
                change,
            ),
        )
        for change in options
    ]
    rows += [
        PropertyValue(
            entity_type=spec.target,
            entity_id=row.id,
            property_id=step.property_id,
            **stepped(
                definition(step.property_id),
                held.value_number if (held := stored.get(step.property_id)) else None,
                step,
            ),
        )
        for step in steps
    ]
    stored, wrote = await stored_columns(
        session,
        row,
        [(definition(entry.property_id), entry.value) for entry in values],
        initiative_id=initiative_id,
    )
    rows += [
        PropertyValue(
            entity_type=spec.target, entity_id=row.id, property_id=defn.id, **cols
        )
        for defn, cols in stored
    ]
    session.add_all(rows)
    return changed or wrote


async def stored_columns(
    session: AsyncSession,
    row: Any,
    entries: Sequence[tuple[Any, Any]],
    *,
    initiative_id: int | None,
    named_by: str = "property_id",
) -> tuple[list[tuple[Any, dict[str, Any]]], bool]:
    """Each ``(definition, raw value)`` of ``entries`` as the typed columns it
    keeps on ``row``, a field's or a tag's alike: held to its type
    (:func:`_validate_value_for_type`), each person it names one who can open
    what governs ``row``, each file one of ``initiative_id``'s that the
    writer reads, and a signature signed by the writer, now, which only a
    person writing as themselves may, which a plug-in, an import or a sweep
    is not. Answers too whether any of them but a signature changes ``row``.
    ``named_by`` is what the signing's audit names the definition by."""
    spec = link_for(row, routed_tools(session))
    named: set[int] = set()
    files: set[int] = set()
    stored: list[tuple[Any, dict[str, Any]]] = []
    changed = False
    signer = guild_context(session)
    for defn, raw in entries:
        cols = _validate_value_for_type(defn, raw)
        if cols["value_user_id"] is not None:
            named.add(cols["value_user_id"])
        if cols["value_file_id"] is not None:
            files.add(cols["value_file_id"])
        if defn.type is not PropertyType.signature:
            changed = True
        elif cols["value_text"] is not None:
            if signer is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=PropertyMessages.SIGNER_ONLY,
                )
            cols["value_user_id"] = signer.user_id
            cols["value_datetime"] = datetime.now(UTC)
            await audit_service.record(
                session,
                event_type=AuditEventType.SIGNATURE_SIGNED,
                actor_user_id=signer.user_id,
                guild_id=signer.guild_id,
                target_type=spec.target,
                target_id=row.id,
                detail={named_by: defn.id},
            )
        stored.append((defn, cols))
    await named_people.require_readers(
        session, spec.governing(row, initiative_id), named
    )
    if files:
        readable = await session.exec(
            select(File.id).where(
                ids_in(col(File.id), files), File.initiative_id == initiative_id
            )
        )
        if files - set(readable.all()):
            raise _bad_value()
    return stored, changed


async def in_turn(
    session: AsyncSession,
    target: str,
    entity_id: int,
    named: Sequence[int],
    changed: Sequence[int],
    *,
    model: type[PropertyValue | TagValue] = PropertyValue,
) -> dict[int, Any]:
    """Take this write's turn at every value it names, then read the values
    ``changed`` names, which a change or a step is applied to: a write of the
    same value made meanwhile is the one it is applied to, and none lands
    between the read and this write's own. ``model`` is the values' table, a
    field's or a tag's."""
    named_by = (
        col(PropertyValue.property_id)
        if model is PropertyValue
        else col(TagValue.tag_id)
    )
    place = "" if model is PropertyValue else "tag:"
    for named_id in sorted(set(named)):
        await advisory_lock(
            session,
            LockNamespace.PROPERTY_VALUE,
            f"{routed_guild_id(session)}:{target}:{entity_id}:{place}{named_id}",
        )
    if not changed:
        return {}
    held = await session.exec(
        select(named_by.label("id"), model.value_json, model.value_number).where(
            model.entity_type == target,
            model.entity_id == entity_id,
            ids_in(named_by, changed),
        )
    )
    return {value.id: value for value in held.all()}


def options_changed(
    defn: PropertyDefinition | Tag,
    stored: list[str],
    change: PropertyOptionsChange | TagOptionsChange,
) -> dict[str, Any]:
    """The typed columns of a multi-select value once ``change`` is applied to
    the options it holds. What it holds stays, in its order, an option the
    definition has since dropped included; only what ``change`` adds is held
    to the definition."""
    if defn.type is not PropertyType.multi_select:
        raise _bad_value()
    valid = _option_slugs(defn)
    if any(slug not in valid for slug in change.add):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=PropertyMessages.OPTION_NOT_IN_DEFINITION,
        )
    kept = [slug for slug in stored if slug not in change.remove]
    slugs = kept + [slug for slug in dict.fromkeys(change.add) if slug not in kept]
    cols = _empty_columns()
    if slugs:
        cols["value_json"] = slugs
    return cols


def stepped(
    defn: PropertyDefinition | Tag, stored: Decimal | None, step: PropertyStep | TagStep
) -> dict[str, Any]:
    """The typed columns of a counter once ``step`` is taken from what it
    holds, or from its initial value where it holds none, within its
    bounds."""
    if defn.type is not PropertyType.counter:
        raise _bad_value()
    settings = CounterSettings.model_validate(defn.counter or {})
    count = Decimal(str(settings.initial)) if stored is None else stored
    by = Decimal(str(settings.step))
    cols = _empty_columns()
    cols["value_number"] = _within(defn, count + by if step.up else count - by)
    return cols


async def set_values(
    session: AsyncSession,
    row: Any,
    values: Sequence[PropertyValueInput],
    *,
    initiative_id: int | None,
    removed: Sequence[int] | None = None,
    options: Sequence[PropertyOptionsChange] = (),
    steps: Sequence[PropertyStep] = (),
    collection_id: int | None = None,
) -> None:
    """The whole write a person or a plug-in makes: resolve a plug-in's person
    references, write the values (all of them, or with ``removed`` only those
    named, as :func:`write_values`; a collection's properties with
    ``collection_id``), mark the row changed, and let a target whose own shape
    reacts (a repeating event) do so. Authorization is the caller's."""
    changed = await write_values(
        session,
        row,
        await property_values_by_row_id(session, values),
        initiative_id=initiative_id,
        removed=removed,
        options=options,
        steps=steps,
        collection_id=collection_id,
    )
    # A collection's properties are the collection's, so they leave the file as
    # it was; and signing the row leaves it as it was, so a later signature
    # doesn't read as a change since an earlier one.
    if changed and collection_id is None and isinstance(row, ToolRow):
        await session.exec(
            update(row.table)
            .where(row.table.c.id == row.id)
            .values(updated_at=datetime.now(UTC))
        )
    elif changed and collection_id is None and hasattr(row, "updated_at"):
        row.updated_at = datetime.now(UTC)
        session.add(row)
    await session.flush()
    spec = link_for(row, routed_tools(session))
    if spec.changed is not None:
        await spec.changed(session, row)


async def write_on_create(
    session: AsyncSession,
    row: Any,
    values: Sequence[PropertyValueInput],
) -> None:
    """The values a create sent with its row, written in the same transaction,
    so the row and its values land together or not at all.

    Held to the row's own initiative, read the way the policies read it
    (``entity_initiative``), so a row that belongs to none carries none.
    """
    if values:
        await _write_in_place(session, row, values)


async def write_on_update(
    session: AsyncSession,
    row: Any,
    values: Sequence[PropertyValueInput] | None,
    *,
    merge: bool = False,
) -> None:
    """The values an update sent with its row, replacing the ones it holds in
    the same transaction, or with ``merge`` only those it names. ``None``
    leaves them as they are."""
    if values is not None:
        await _write_in_place(session, row, values, removed=[] if merge else None)


async def _write_in_place(
    session: AsyncSession,
    row: Any,
    values: Sequence[PropertyValueInput],
    *,
    removed: Sequence[int] | None = None,
) -> None:
    """``values`` onto ``row`` in the caller's transaction, held to the row's
    own initiative as the policies read it."""
    await session.flush()
    target = link_for(row, routed_tools(session)).target
    initiative_id = (
        await session.exec(select(func.entity_initiative(target, row.id)))
    ).one()
    await write_values(
        session,
        row,
        await property_values_by_row_id(session, values),
        initiative_id=initiative_id,
        removed=removed,
    )


async def copy_values(
    session: AsyncSession, entity: Any, copies: Mapping[int, int]
) -> None:
    """Give each copy of an item the values of its source's tool's properties
    (``{source_id: copy_id}``), on the properties of the copy's tool with the
    same name and type (its own, for a copy beside it), replacing its own.
    Two statements however many rows; a copy of anything else carries none,
    since only a tool defines its items' values. A signature stays: the copy
    was never signed. ``entity`` is the rows' kind: a model, or a row.
    """
    if not copies:
        return
    tools = routed_tools(session)
    target = link_for(entity, tools).target
    if (inside := tools.property_items.get(target)) is None:
        return
    owner, table_name, tool_column = inside
    item = tools.tables[table_name]
    # The copies' pending changes first, so their values are held to where
    # they now sit.
    await session.flush()
    pairs = values(
        column("source_id", Integer), column("copy_id", Integer), name="pairs"
    ).data(list(copies.items()))
    now = datetime.now(UTC)
    names = ["entity_type", "entity_id", "property_id", *VALUE_COLUMNS]
    held = [getattr(PropertyValue, c) for c in VALUE_COLUMNS]
    unsigned = PropertyDefinition.type != PropertyType.signature
    tools_own = (col(PropertyDefinition.owner) == owner) & unsigned
    await session.exec(
        delete(PropertyValue).where(_of(target, copies.values()), _values_of(tools_own))
    )
    source, there = aliased(PropertyDefinition), aliased(PropertyDefinition)
    await session.exec(
        insert(PropertyValue).from_select(
            [*names, "created_at", "updated_at"],
            select(
                literal(target),
                pairs.c.copy_id,
                there.id,
                *held,
                literal(now),
                literal(now),
            )
            .join(pairs, PropertyValue.entity_id == pairs.c.source_id)
            .join(source, source.id == PropertyValue.property_id)
            .join(item, item.c.id == pairs.c.copy_id)
            .join(
                there,
                and_(
                    col(there.owner) == owner,
                    there.owner_id == item.c[tool_column],
                    # Not the tool's own of that name, which no item holds.
                    col(there.own).is_(False),
                    func.lower(there.name) == func.lower(source.name),
                    there.type == source.type,
                ),
            )
            .where(
                _of(target, copies.keys()),
                col(source.owner) == owner,
                source.type != PropertyType.signature,
            ),
        )
    )


async def copy_definitions(
    session: AsyncSession,
    definitions: Sequence[PropertyDefinition],
    *,
    initiative_id: int | None,
    owner: str,
    owner_id: int,
) -> dict[int, int]:
    """Give a tool or a collection made in this transaction copies of
    ``definitions``, none of their values. Answers the copy of each, by the
    id of the one it copies, for the layouts that place them."""
    made = [
        PropertyDefinition(
            initiative_id=initiative_id,
            owner=owner,
            owner_id=owner_id,
            own=defn.own,
            name=defn.name,
            type=defn.type,
            position=defn.position,
            color=defn.color,
            options=defn.options,
            currency=defn.currency,
            counter=defn.counter,
        )
        for defn in definitions
    ]
    session.add_all(made)
    await session.flush()
    return {
        int(defn.id or 0): int(copy.id or 0) for defn, copy in zip(definitions, made)
    }


async def copy_owned(
    session: AsyncSession, owner: str, source_id: int, copy: Any
) -> dict[int, int]:
    """Give ``copy``, a tool or a collection made in this transaction from
    ``source_id``, copies of its properties, none of their values, for the
    items copied into it to carry theirs on (:func:`copy_values`). Answers
    the copy of each, by the id of the one it copies."""
    return await copy_definitions(
        session,
        (
            await session.exec(
                select(PropertyDefinition)
                .where(owned_by(owner, source_id))
                .order_by(col(PropertyDefinition.position), col(PropertyDefinition.id))
            )
        ).all(),
        initiative_id=copy.initiative_id,
        owner=owner,
        owner_id=int(copy.id),
    )


async def copy_own(
    session: AsyncSession, owner: str, source_id: int, copy: Any, *, beside: bool
) -> None:
    """Give ``copy``, a tool made in this transaction from ``source_id``, copies
    of the tool's own properties, and their values when it stays in its
    initiative, whose files and people they may name. A signature stays: the
    copy was never signed."""
    sources = (
        await session.exec(
            select(PropertyDefinition)
            .where(owned_by(owner, source_id, own=True))
            .order_by(col(PropertyDefinition.position), col(PropertyDefinition.id))
        )
    ).all()
    if not sources:
        return
    made = await copy_definitions(
        session,
        sources,
        initiative_id=copy.initiative_id,
        owner=owner,
        owner_id=int(copy.id),
    )
    signed = {defn.id for defn in sources if defn.type == PropertyType.signature}
    if not beside or not (carried := made.keys() - signed):
        return
    pairs = values(
        column("source_id", Integer), column("copy_id", Integer), name="pairs"
    ).data([(source, made[source]) for source in carried])
    now = datetime.now(UTC)
    await session.exec(
        insert(PropertyValue).from_select(
            [
                "entity_type",
                "entity_id",
                "property_id",
                *VALUE_COLUMNS,
                "created_at",
                "updated_at",
            ],
            select(
                literal(owner),
                literal(int(copy.id)),
                pairs.c.copy_id,
                *(getattr(PropertyValue, c) for c in VALUE_COLUMNS),
                literal(now),
                literal(now),
            )
            .join(pairs, PropertyValue.property_id == pairs.c.source_id)
            .where(_of(owner, [source_id])),
        )
    )


async def every_value_editable(
    session: AsyncSession,
    model: type[PropertyValue | TagValue],
    condition: ColumnElement[bool],
) -> bool:
    """Whether the request may edit every thing holding one of the values of
    ``model`` that ``condition`` picks, so a merge moves every value or none
    and none is lost with what it leaves behind. Those it may edit are
    counted under its own policies, and all of them by the community's
    system session: a number and nothing else."""
    movable = (
        await session.exec(
            select(func.count())
            .select_from(model)
            .where(
                condition,
                func.entity_access(
                    model.entity_type, model.entity_id, True, True, standing_arg()
                ),
            )
        )
    ).one()
    guild_id = routed_guild_id(session)
    async with cohorts.system_session(guild_id) as system:
        await set_rls_context(system, SystemGuild(int(guild_id or 0), read_only=True))
        held = (
            await system.exec(select(func.count()).select_from(model).where(condition))
        ).one()
    return held == movable


async def promote(
    session: AsyncSession, sources: Sequence[PropertyDefinition], *, name: str
) -> Tag:
    """Make ``sources``, properties of one initiative's projects and
    collections, one of the initiative's tags named ``name``: its tag of that
    name and type if there is one, otherwise a new one.

    Its options gain theirs, by value. Their values move to it, and where an
    item holds several (a file in two of the collections, or a value of the
    tag already), the most recently updated stands. Every layout of theirs
    shows the tag in their place, every saved filter on one of them filters on
    it (``saved_filters.follow``), and they are deleted. The caller commits,
    so all of it happens or none does, and then settles
    (``post_commit.settle``) for the filters it could not write itself.

    Every statement runs under the request's own policies: a value moves only
    onto an item the request may edit. Any value the request may not move,
    on an item it may not edit or not see, refuses the whole merge first."""
    from app.services.tenant.tags import flush_named

    first = sources[0]
    shape = (first.type, first.currency)
    if any((source.type, source.currency) != shape for source in sources):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=PropertyMessages.PROMOTE_TYPES_DIFFER,
        )
    ids = [int(source.id or 0) for source in sources]
    if not await every_value_editable(
        session, PropertyValue, ids_in(col(PropertyValue.property_id), ids)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=PropertyMessages.PROMOTE_VALUE_NOT_EDITABLE,
        )

    initiative_id = first.initiative_id
    of_initiative = Tag.initiative_id == initiative_id
    target = (
        await session.exec(
            select(Tag)
            .where(of_initiative, func.lower(Tag.name) == name.lower())
            .with_for_update()
        )
    ).one_or_none()
    if target is None:
        last = (
            await session.exec(select(func.max(Tag.position)).where(of_initiative))
        ).one()
        target = Tag(
            initiative_id=initiative_id,
            name=name,
            type=first.type,
            position=0 if last is None else last + 1,
            currency=first.currency,
            counter=first.counter,
            **({"color": first.color} if first.color else {}),
        )
    elif (target.type, target.currency) != shape:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=TagMessages.NAME_ALREADY_EXISTS,
        )
    if target.type in CHOICE_TYPES:
        options = list(target.options or [])
        offered = {option.get("value") for option in options}
        for source in sources:
            for option in source.options or []:
                if option.get("value") not in offered:
                    offered.add(option.get("value"))
                    options.append(option)
        target.options = options
    target.updated_at = datetime.now(UTC)
    session.add(target)
    await flush_named(session)

    source = PropertyValue.__table__
    table = TagValue.__table__
    key = ["entity_type", "entity_id", "tag_id"]
    kept = [*VALUE_COLUMNS, "updated_at"]
    newest = (
        select(
            source.c.entity_type,
            source.c.entity_id,
            literal(target.id),
            *(source.c[column_name] for column_name in kept),
            source.c.created_at,
        )
        .where(ids_in(source.c.property_id, ids))
        .ext(distinct_on(source.c.entity_type, source.c.entity_id))
        .order_by(source.c.entity_type, source.c.entity_id, source.c.updated_at.desc())
    )
    moved = pg_insert(table).from_select([*key, *kept, "created_at"], newest)
    await session.exec(
        moved.on_conflict_do_update(
            index_elements=key,
            set_={column_name: moved.excluded[column_name] for column_name in kept},
            where=table.c.updated_at < moved.excluded.updated_at,
        )
    )
    await session.exec(
        delete(PropertyDefinition).where(ids_in(col(PropertyDefinition.id), ids))
    )
    await saved_filters.follow(
        session, initiative_id, dict.fromkeys(ids, int(target.id or 0))
    )
    return target


#: Any project's properties.
async def lift_values(
    session: AsyncSession, target: str, entity_ids: list[int], tool: str, tool_id: int
) -> list[PropertyValue]:
    """Take the properties of ``tool`` off these items before they move to the
    one ``tool_id`` names, answering what to put back once they have moved:
    each value on the property there with its name and type. The rest is
    dropped.

    Taken off first and put back after, because a tool's property is written
    only on an item inside that tool."""
    owned = col(PropertyDefinition.owner) == tool
    held = (
        await session.exec(
            select(PropertyValue, PropertyDefinition)
            .join(
                PropertyDefinition,
                PropertyDefinition.id == PropertyValue.property_id,
            )
            .where(_of(target, entity_ids), owned)
        )
    ).all()
    if not held:
        return []
    there = {
        (defn.name.lower(), defn.type): defn.id
        for defn in await session.exec(
            select(PropertyDefinition).where(owned_by(tool, tool_id))
        )
    }
    await session.exec(
        delete(PropertyValue).where(_of(target, entity_ids), _values_of(owned))
    )
    return [
        PropertyValue(
            entity_type=target,
            entity_id=value.entity_id,
            property_id=there[key],
            **{c: getattr(value, c) for c in VALUE_COLUMNS},
        )
        for value, defn in held
        if (key := (defn.name.lower(), defn.type)) in there
    ]


async def drop_values(
    session: AsyncSession,
    target: str,
    entity_ids: Iterable[int],
    *,
    moved: bool = False,
) -> None:
    """Remove every value on these rows, as they are purged; or once they
    have ``moved`` to another initiative, whose definitions are not theirs,
    every value but a plug-in's, whose definitions are no initiative's, and a
    tool's own properties, made in the initiative it left."""
    ids = list(entity_ids)
    if ids and moved:
        # Their values go first (``tr_properties_values_first``).
        await session.exec(
            delete(PropertyDefinition)
            .where(
                col(PropertyDefinition.owner) == target,
                ids_in(col(PropertyDefinition.owner_id), ids),
                col(PropertyDefinition.own),
            )
            .execution_options(synchronize_session=False)
        )
    if ids:
        await session.exec(
            delete(PropertyValue).where(
                _of(target, ids),
                _values_of(col(PropertyDefinition.install_id).is_(None))
                if moved
                else true(),
            )
        )


async def drop_collection_values(
    session: AsyncSession, collection_id: int, file_ids: Iterable[int]
) -> None:
    """Remove the values of a collection's properties on these files, which are
    leaving it."""
    ids = list(file_ids)
    if ids:
        await session.exec(
            delete(PropertyValue).where(
                _of(Tool.file.value, ids),
                _values_of(owned_by("collection", collection_id)),
            )
        )


async def property_values_by_row_id(
    session: AsyncSession, values: Sequence[PropertyValueInput]
) -> list[PropertyValueInput]:
    """``values`` with each person a ``user_reference`` value names as a row
    id.

    Unchanged for a person. An installed plug-in names a person by the reference
    it was given for them, which is resolved here the way a ``PersonId`` field
    is; anything else in that place is a 422 (``PLUGIN_REFERENCE_UNKNOWN``). Only
    a person-valued property's value is read this way, since which values
    name a person depends on each value's definition.
    """
    boundary = current_install_boundary()
    if boundary is None or not values:
        return list(values)
    definitions = await load_definitions_by_ids(
        session, [entry.property_id for entry in values]
    )
    resolved: list[PropertyValueInput] = []
    for entry in values:
        defn = definitions.get(entry.property_id)
        if (
            defn is not None
            and defn.type is PropertyType.user_reference
            and entry.value is not None
        ):
            try:
                row_id = boundary.resolve(entry.value, IdentityEntity.user)
            except PydanticCustomError:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=PluginMessages.REFERENCE_UNKNOWN,
                )
            entry = entry.model_copy(update={"value": row_id})
        resolved.append(entry)
    return resolved


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def _number_to_json(v: Decimal | None) -> float | None:
    if v is None:
        return None
    # Represent as float for JSON serialization; callers needing exact
    # arithmetic should hit the raw value directly.
    return float(v)


def rehydrate_value(defn: Any, row: Any, user: MemberProfile | None) -> Any:
    """A field's or a tag's value as a reader is shown it, by its type; none
    for a tag that holds none."""
    ptype = defn.type
    if ptype is None:
        return None
    if ptype in {PropertyType.text, PropertyType.url, PropertyType.select}:
        return row.value_text
    if ptype in {PropertyType.number, PropertyType.currency, PropertyType.counter}:
        return _number_to_json(row.value_number)
    if ptype is PropertyType.scale:
        return int(row.value_number) if row.value_number is not None else None
    if ptype is PropertyType.checkbox:
        return row.value_boolean
    if ptype is PropertyType.date:
        return row.value_date
    if ptype is PropertyType.datetime:
        return row.value_datetime
    if ptype is PropertyType.multi_select:
        return list(row.value_json) if row.value_json is not None else []
    if ptype is PropertyType.user_reference:
        return _person(row.value_user_id, user)
    if ptype is PropertyType.file:
        return _file(row.value_file_id, row.value_file)
    if ptype is PropertyType.signature:
        # Signed while it holds a time, whoever the signer is now: one whose
        # account is gone reads as nobody.
        if row.value_datetime is None:
            return None
        return {
            "user": _person(row.value_user_id, user),
            "name": row.value_text,
            "signed_at": row.value_datetime,
        }
    return None  # pragma: no cover


def _person(user_id: int | None, user: MemberProfile | None) -> Any:
    """The person a value names, as a reader is shown them: the same person
    shape the rest of the API ships, from the guild projection, so the name
    is the one set in this guild; their id alone where it is not read."""
    if user is None:
        return {"id": user_id} if user_id else None
    return {
        "id": user.id,
        "username": user.username,
        "discriminator": user.discriminator,
        "display_name": user.display_name,
        "avatar_url": user.avatar_url,
    }


def _file(file_id: int | None, file: File | None) -> Any:
    """The file a value names, as a reader is shown it: what draws its icon
    and, for a link, where it points; its id alone where it is not read, or
    is in the trash."""
    if file is None:
        return {"id": file_id} if file_id else None
    return {
        "id": file.id,
        "name": file.name,
        "file_type": file.file_type,
        "smart_link_url": file.smart_link_url,
    }


def summaries_from_rows(rows: Iterable[PropertyValue]) -> list[PropertySummary]:
    """:class:`PropertySummary` list from value rows with ``definition``
    (and ``value_user`` and ``value_file`` where they apply) loaded, sorted by
    name."""
    summaries: list[PropertySummary] = []
    for row in rows:
        defn = row.definition
        if defn is None:
            continue
        summaries.append(
            PropertySummary(
                property_id=defn.id,
                name=defn.name,
                type=defn.type,
                owner=defn.owner,
                owner_id=defn.owner_id,
                own=defn.own,
                options=_parsed_options(defn) or None,
                currency=defn.currency,
                counter=defn.counter,
                value=rehydrate_value(defn, row, row.value_user),
            )
        )
    summaries.sort(key=lambda s: s.name.lower())
    return summaries


async def summaries_by_id(
    session: AsyncSession,
    target: str,
    entity_ids: Iterable[int],
    *,
    collection_id: int | None = None,
    answers: bool = False,
) -> dict[int, list[PropertySummary]]:
    """Every value the reader reads on these ``target`` rows, as summaries, by
    row id: a task's project properties, a file's properties of each
    collection it is in, and the values plug-ins show on an
    item (:func:`_plugin_summaries`). With ``collection_id``, only that
    collection's properties; with ``answers``, only the answers on a response,
    the values of its version's questions."""
    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}
    if collection_id is not None:
        owned = owned_by("collection", collection_id)
    elif answers:
        owned = col(PropertyDefinition.form_version_id).is_not(None)
    else:
        owned = and_(
            col(PropertyDefinition.install_id).is_(None),
            col(PropertyDefinition.form_version_id).is_(None),
        )
    # A value is read with its definition joined onto it: each row has one,
    # and a list pays per statement rather than per row.
    rows = (
        await session.exec(
            select(PropertyValue)
            .where(_of(target, ids), _values_of(owned))
            .options(
                joinedload(PropertyValue.definition),
                selectinload(PropertyValue.value_user),
                selectinload(PropertyValue.value_file).undefer(File.smart_link_url),
            )
        )
    ).all()
    grouped: dict[int, list[PropertyValue]] = defaultdict(list)
    for row in rows:
        grouped[row.entity_id].append(row)
    found = {
        entity_id: summaries_from_rows(values) for entity_id, values in grouped.items()
    }
    if collection_id is None and not answers:
        for entity_id, shown in (await _plugin_summaries(session, target, ids)).items():
            found[entity_id] = sorted(
                [*found.get(entity_id, []), *shown], key=lambda s: s.name.lower()
            )
    return found


async def annotate_properties(session: AsyncSession, entities: Iterable[Any]) -> None:
    """Set ``.properties`` on every row — the single serialization path.

    The target comes from the rows themselves, so a caller never states twice
    what it is already holding. One query for the whole page.
    """
    rows = [entity for entity in entities if entity is not None]
    if not rows:
        return
    by_id = await summaries_by_id(
        session, link_for(rows[0], routed_tools(session)).target, [r.id for r in rows]
    )
    for row in rows:
        object.__setattr__(row, "properties", by_id.get(row.id, []))


async def count_orphaned_values(
    session: AsyncSession,
    defn_id: int,
    valid_slugs: set[str],
) -> int:
    """Count attached values whose option slug is no longer valid.

    Used on PATCH of a select/multi_select definition when the option list
    changes — the SPA surfaces the count as a warning. Orphaned values are
    preserved (not cleared) by design.

    Two ``COUNT`` queries (one for value_text, one for value_json) rather than
    pulling rows into Python. For multi_select the JSONB ``<@`` operator asks
    Postgres whether every stored slug is contained in the valid-slug set —
    rows that fail that check (i.e. contain at least one slug outside the new
    option list) count as orphans.
    """
    valid_list = list(valid_slugs)
    # value_text (single select): NOT IN the new slug list counts.
    stmt_text = select(func.count()).where(
        PropertyValue.property_id == defn_id,
        PropertyValue.value_text.is_not(None),
        ~ids_in(PropertyValue.value_text, valid_list) if valid_list else true(),
    )
    # value_json (multi_select): not fully contained in the valid set means
    # at least one element is orphaned.
    stmt_json = select(func.count()).where(
        PropertyValue.property_id == defn_id,
        PropertyValue.value_json.is_not(None),
        not_(PropertyValue.value_json.contained_by(valid_list)),
    )
    return (await session.exec(stmt_text)).one() + (await session.exec(stmt_json)).one()


# ---------------------------------------------------------------------------
# List filters
# ---------------------------------------------------------------------------


def typed_column_for_property(
    property_type: PropertyType | None, values: ValueTable = FIELD_VALUES
) -> Any:
    """The value column a property or a tag of this type is stored in, of
    ``values``; a tag that holds no value is ``value_boolean``."""
    if property_type in {
        PropertyType.text,
        PropertyType.url,
        PropertyType.select,
        PropertyType.link,
        PropertyType.badge,
    }:
        return values.column("value_text")
    if property_type in _NUMBER_TYPES:
        return values.column("value_number")
    if property_type is PropertyType.checkbox or property_type is None:
        return values.column("value_boolean")
    if property_type is PropertyType.date:
        return values.column("value_date")
    if property_type is PropertyType.datetime:
        return values.column("value_datetime")
    if property_type in PERSON_TYPES:
        return values.column("value_user_id")
    if property_type is PropertyType.file:
        return values.column("value_file_id")
    if property_type is PropertyType.multi_select:
        return values.column("value_json")
    raise ValueError(f"Unsupported property type: {property_type!r}")


def _coerce_filter_scalar(property_type: PropertyType, raw: Any) -> Any:
    """Coerce a raw filter value to the Python type matching the column.

    Filter values arrive as JSON scalars (string / number / bool). Postgres
    refuses to compare a DATE column to a VARCHAR literal, so we convert
    before building the predicate. Returns the coerced value on success;
    returns ``None`` when coercion is impossible (the caller skips the
    filter rather than 500-ing on a bad value).
    """
    if raw is None:
        return None
    try:
        if property_type in _NUMBER_TYPES:
            if isinstance(raw, bool):
                return None
            if isinstance(raw, Decimal):
                return raw
            if isinstance(raw, (int, float)):
                return Decimal(str(raw))
            if isinstance(raw, str):
                return Decimal(raw.strip())
            return None
        if property_type is PropertyType.checkbox:
            if isinstance(raw, bool):
                return raw
            if isinstance(raw, str):
                lowered = raw.strip().lower()
                if lowered in {"true", "1", "yes"}:
                    return True
                if lowered in {"false", "0", "no"}:
                    return False
            return None
        if property_type in (PropertyType.date, PropertyType.datetime):
            relative = relative_date(raw)
            if relative is not None:
                return relative
        if property_type is PropertyType.date:
            if isinstance(raw, datetime):
                return raw.date()
            if isinstance(raw, date):
                return raw
            if isinstance(raw, str):
                return date.fromisoformat(raw.strip())
            return None
        if property_type is PropertyType.datetime:
            if isinstance(raw, datetime):
                return raw
            if isinstance(raw, str):
                return datetime.fromisoformat(raw.strip())
            return None
        if property_type in PERSON_TYPES or property_type is PropertyType.file:
            if isinstance(raw, bool):
                return None
            if isinstance(raw, int):
                return raw
            if isinstance(raw, str):
                return int(raw.strip())
            return None
        # text, url, select — use raw string comparison.
        if isinstance(raw, str):
            return raw
        return str(raw)
    except InvalidOperation, ValueError, TypeError:
        return None


def _coerce_filter_value(property_type: PropertyType, op: Any, raw: Any) -> Any:
    """Coerce either a scalar or a list (for ``in_``) for a typed column."""
    from app.schemas.query import FilterOp  # noqa: WPS433 - local to avoid cycles

    if op == FilterOp.in_:
        if not isinstance(raw, (list, tuple)):
            return None
        coerced = [_coerce_filter_scalar(property_type, entry) for entry in raw]
        coerced = [c for c in coerced if c is not None]
        return coerced or None
    if op == FilterOp.ilike:
        # ilike only applies to text-like columns; keep the string as-is.
        return raw if isinstance(raw, str) else None
    return _coerce_filter_scalar(property_type, raw)


def build_property_value_predicate(
    column: Any,
    property_type: PropertyType,
    op: Any,
    value: Any,
) -> Any:
    """Build a single WHERE clause on a property-value typed column.

    ``op`` is a :class:`app.schemas.query.FilterOp`. For ``multi_select``
    the predicate uses the JSONB containment operator so that a value of
    ``["alpha"]`` matches rows whose ``value_json`` array contains that
    slug. All other types use the generic column comparisons after
    coercing ``value`` to the Python type that matches the typed column
    (see :func:`_coerce_filter_value`).

    Callers must handle :attr:`FilterOp.is_null` separately via
    :func:`property_value_presence_predicate` — "empty" needs to match
    entities that lack a row entirely, not just rows with a null value.
    """
    # Import locally to avoid circular dependency: query.py depends on
    # nothing app-specific but this service module is imported from
    # endpoints that also depend on query.py.
    from app.schemas.query import FilterOp  # noqa: WPS433 - intentional local import

    if op == FilterOp.is_null:
        # Presence vs. absence needs the parent-entity id column to
        # compose a NOT IN / IN subquery — delegate to
        # ``property_value_presence_predicate``.
        return None

    if property_type is PropertyType.multi_select:
        # Only ``contains-any`` semantics are meaningful for multi_select.
        # Coerce the incoming value into a JSONB array literal. Accept
        # either a single slug or a list of slugs.
        if isinstance(value, (list, tuple)):
            payload = [entry for entry in value if isinstance(entry, str)]
        elif isinstance(value, str):
            payload = [value]
        else:
            payload = []
        if not payload:
            return None
        return column.op("@>")(payload)

    coerced = _coerce_filter_value(property_type, op, value)
    if coerced is None:
        return None

    if op == FilterOp.eq:
        return column == coerced
    if op == FilterOp.lt:
        return column < coerced
    if op == FilterOp.lte:
        return column <= coerced
    if op == FilterOp.gt:
        return column > coerced
    if op == FilterOp.gte:
        return column >= coerced
    if op == FilterOp.in_:
        return ids_in(column, coerced)
    if op == FilterOp.ilike:
        return column.ilike(f"%{coerced}%")
    return None


def _value_on(
    target: str,
    parent_id: Any,
    property_id: int,
    predicate: Any,
    values: ValueTable = FIELD_VALUES,
) -> Any:
    """Whether the row ``parent_id`` names holds a value for ``property_id``,
    a field's or with ``values`` a tag's, that ``predicate`` accepts.

    Correlated to the row rather than ``parent.id IN (…)``: the planner can
    start from the rows the list has already narrowed to, and the negation is
    an anti-join, where ``NOT IN`` would read every value of the property.
    """
    return (
        exists()
        .where(
            values.column("entity_type") == target,
            values.column("entity_id") == parent_id,
            values.column(values.key) == property_id,
            predicate,
        )
        # Named, so a query that does not select the row's table fails
        # rather than reading every value as one row's.
        .correlate(parent_id.expression.table)
    )


def property_value_presence_predicate(
    target: str,
    parent_id_column: Any,
    property_id: int,
    property_type: PropertyType | None,
    is_empty: bool,
    values: ValueTable = FIELD_VALUES,
) -> Any:
    """Match rows by whether they hold a value for the property.

    - ``is_empty=True`` → match rows that either have no value row OR have one
      whose typed column is NULL (multi_select: empty / null JSON array).
    - ``is_empty=False`` → match rows that have a non-empty value.

    ``parent_id_column`` is the target's own id column (``Task.id``, …).
    """
    held = _value_on(
        target,
        parent_id_column,
        property_id,
        value_present(property_type, values),
        values,
    )
    return ~held if is_empty else held


def value_present(
    property_type: PropertyType | None, values: ValueTable = FIELD_VALUES
) -> Any:
    """A value row of a property or a tag of this type that holds a value:
    its typed column set, and for a multi-select at least one pick, as the UI
    reads an empty one."""
    typed = typed_column_for_property(property_type, values)
    if property_type is PropertyType.multi_select:
        return typed.is_not(None) & (func.jsonb_array_length(typed) > 0)
    return typed.is_not(None)


def build_single_property_clause(
    target: str,
    property_id: int,
    op: Any,
    value: Any,
    defn: Any,
    values: ValueTable = FIELD_VALUES,
    parent_id: Any = None,
) -> Any:
    """Compile one property filter condition on ``target`` rows into a single
    WHERE clause: ``EXISTS (SELECT 1 FROM property_values …)`` on the row,
    whose id column is ``parent_id``, or the target's model's.

    Returns ``None`` when the condition is unsupported (unknown type,
    malformed value) — callers skip it.
    """
    from app.schemas.query import FilterOp  # noqa: WPS433 - local to avoid cycles

    if parent_id is None:
        parent_id = PROPERTY_LINKS[target].model.id

    if op == FilterOp.is_null:
        # Callers using the parsed-filter API have already normalized
        # ``value`` to a bool. The tasks inline handler hands us the raw
        # value, so normalize defensively here too.
        try:
            is_empty = (
                normalize_is_null_value(value) if not isinstance(value, bool) else value
            )
        except ValueError:
            return None
        return property_value_presence_predicate(
            target, parent_id, property_id, defn.type, is_empty=is_empty, values=values
        )

    try:
        column = typed_column_for_property(defn.type, values)
    except ValueError:
        return None
    predicate = build_property_value_predicate(column, defn.type, op, value)
    if predicate is None:
        return None
    return _value_on(target, parent_id, property_id, predicate, values)


def unknown_property_clause() -> Any:
    """What a condition on a property the reader cannot see, or one that does
    not exist, compiles to: SQL's unknown, which no row satisfies, negated or
    not.

    A list keeps a row only when its filter holds whatever that condition would
    say, so an all-of filter holding one returns nothing, and an any-of filter
    still returns what its other conditions match. The two cases read the same:
    which definitions a reader is shown is decided when they are loaded, by the
    table's policies, and a filter answers alike for every id it cannot use.
    """
    return cast(null(), Boolean)


def normalize_is_null_value(raw: Any) -> bool:
    """Coerce an ``is_null`` filter's ``value`` into an explicit bool.

    ``is_null`` semantics: ``True`` means "is empty" (no row / null
    value), ``False`` means "is not empty". A missing ``value`` key
    defaults to ``True`` — reading the op name literally, the natural
    meaning of ``is_null`` without a value is "is null". Explicit
    booleans pass through. Explicit non-booleans (strings, numbers,
    arrays) raise :class:`ValueError` so callers don't silently fall
    back to ``bool()`` coercion that would treat ``"false"`` as truthy.
    """
    if raw is None:
        return True
    if isinstance(raw, bool):
        return raw
    raise ValueError(
        "is_null filter value must be a boolean (True = is empty, False = is not empty)"
    )


def condition_values(conditions: list) -> tuple[list[int], list[str]]:
    """The properties (``property_values``) and plug-in fields
    (``plugin_values``) a list's ``conditions`` filter by, wherever they sit,
    a linked or named_in condition's included, for
    :func:`load_definitions_by_ids` and :func:`filter_fields` to read once.
    Raises ``ValueError`` past :data:`MAX_PROPERTY_FILTERS` of them and of
    tags' values (``tag_values``) together, as each compiles to a lookup of
    its own, and on an ``is_null`` whose value says neither."""
    leaves = [
        cond
        for cond in iter_leaf_conditions(conditions, joined=True)
        if cond.field in ("property_values", "plugin_values", "tag_values")
    ]
    if len(leaves) > MAX_PROPERTY_FILTERS:
        raise ValueError("too many property filters")
    properties: list[int] = []
    plugin_fields: list[str] = []
    for cond in leaves:
        if not isinstance(cond.value, dict):
            continue
        if cond.op is FilterOp.is_null:
            normalize_is_null_value(cond.value.get("value"))
        if cond.field == "plugin_values":
            plugin_fields.append(str(cond.value.get("field")))
            continue
        if cond.field == "tag_values":
            continue
        try:
            properties.append(int(cond.value.get("property_id")))
        except TypeError, ValueError:
            continue
    return properties, plugin_fields


async def load_definitions_by_ids(
    session: AsyncSession,
    definition_ids: Iterable[int],
) -> dict[int, PropertyDefinition]:
    """Load property definitions by id: the initiative's properties and a
    project's or a collection's properties, never a plug-in's, whose values a
    list filters and groups by through its plug-in fields alone
    (:func:`filter_fields`).

    Used by list filters so the endpoint can resolve the correct typed
    column per condition without issuing one query per condition. RLS
    constrains visibility to the caller's accessible initiatives.
    """
    ids = list({did for did in definition_ids if did is not None})
    if not ids:
        return {}
    stmt = select(PropertyDefinition).where(
        ids_in(PropertyDefinition.id, ids), col(PropertyDefinition.install_id).is_(None)
    )
    result = await session.exec(stmt)
    return {defn.id: defn for defn in result.all() if defn.id is not None}


# ---------------------------------------------------------------------------
# What an installed plug-in keeps
# ---------------------------------------------------------------------------
#
# An install keeps values by key, on the items it can read and on itself. Each
# key is one of the install's definitions (``install_id`` and ``key``), made the
# first time the install writes it and typed from the field its pinned version
# declares for it, ``json`` where none does. Every function here that takes an
# :class:`InstallContext` runs on the request's session, routed as the install
# by the install seam, so the table's policies decide which rows it reaches:
# its own, on an item it can read, with the read scope of the item's tool. The
# checks here answer the same questions first, so a refusal names its reason
# instead of surfacing as a policy violation.
#
# A container plug-in writes its values through the installation API. A
# declarative plug-in's are the changes its expressions answer, which
# :func:`apply_changes` makes on a session of its own, routed as the install
# through the same seam.
#
# A value on an item is shown where the install's pinned version declares its
# key as a field on the item's kind (``shown_on``): whoever can read the item
# reads it then, and it comes back with the item (:func:`summaries_by_id`).
# :func:`sync_definitions` brings the definitions up to date when the install
# moves to another version.
#
# A list field's key holds a list of elements, a row each, which a change adds
# to, merges into and takes from by their refs (:func:`write`). Every read
# answers the list as an array, newest first (:func:`assembled`).
#
# The caps are the plug-in kit's (``propertyValueBytes`` and the rest), read
# from the vendored contract.

#: The most one value may take, as JSON.
VALUE_BYTES = contract.cap("propertyValueBytes")
#: What one install may keep on one item.
ITEM_KEYS = contract.cap("propertyKeysPerObject")
ITEM_BYTES = contract.cap("propertyBytesPerObject")
#: What an install may keep on itself.
INSTALL_KEYS = contract.cap("installPropertyKeys")
INSTALL_BYTES = contract.cap("installPropertyBytes")
#: The most items one read may name.
READ_IDS = 500
#: The most items one look-up answers.
FIND_LIMIT = 100
#: The most targeted changes one of a declarative plug-in's ``write``
#: expressions may answer.
WRITE_TARGETS = contract.cap("writeTargets")
#: How long one routing as the install serves a run of changes before it is
#: established again, well inside the age a routing may reach.
_REROUTE_SECONDS = RLS_CONTEXT_MAX_AGE_SECONDS / 2
#: The largest id an item's row holds: a change naming one past it names an
#: item that is not there.
_MAX_ITEM_ID = 2**31 - 1
#: How a list's elements are read: newest first, then by ref.
NEWEST_FIRST = (
    col(PropertyValue.updated_at).desc(),
    col(PropertyValue.ref).collate("C"),
)
#: The tones a badge, and a list's element, may take.
_TONES = contract.enum("tone")
#: The type a field's ``kind`` is kept as.
_KIND_TYPES: dict[str, PropertyType] = {kind.value: kind for kind in PropertyType}
#: The types a value is kept in ``value_json`` with its words in
#: ``value_text``.
_OBJECT_TYPES = frozenset({PropertyType.link, PropertyType.badge})


def _table(kind: str) -> Table:
    return SQLModel.metadata.tables[KINDS[kind].table]


def _read_scope(kind: str) -> str:
    """The scope an install reads ``kind`` with: its tool's read scope."""
    governed = governing_path(KINDS[kind].table)
    assert governed is not None, kind
    return f"{tool_resource(governed[0]).value}:read"


def _check_key(key: str) -> None:
    if not is_property_key(key):
        raise PluginChannelError(PluginChannelMessages.PROPERTY_KEY_INVALID)


def _size(value: Any) -> int:
    """``value``'s size as compact JSON, in bytes."""
    return len(
        json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )


def _invalid() -> PluginChannelError:
    return PluginChannelError(PluginChannelMessages.PROPERTY_VALUE_INVALID)


def _json_number(number: Decimal) -> int | float:
    """A kept number as JSON writes it: whole numbers without a fraction."""
    return int(number) if number == number.to_integral_value() else float(number)


#: How a person a plug-in names comes in and goes out: as the install's own
#: reference for them through the request's boundary, and as a row id where
#: Initiative itself moves a value (:func:`sync_definitions`).
@dataclass(frozen=True)
class _People:
    takes: Callable[[Any], int]
    gives: Callable[[int], Any]


async def _install_people(
    session: AsyncSession,
    context: InstallContext,
    rows: Iterable[Any],
    *,
    commit: bool = True,
) -> _People:
    """People as the install names them: by the references its request named,
    which its standing resolved (``named_refs``), coming in; and going out, by
    its own reference for each person these value rows name, minted where it
    has none (``plugin_refs.install_refs``). A reference minted is committed
    here, or with ``commit`` False by the caller's own commit, which holds
    its locks until then."""
    from app.services.marketplace import plugin_refs

    named = {
        ref: entity_id
        for ref, entity_type, entity_id in context.named_refs
        if entity_type == IdentityEntity.user.value
    }
    refs = {entity_id: ref for ref, entity_id in named.items()}
    wanted = {row.value_user_id for row in rows if row.value_user_id} - set(refs)
    if wanted:
        found, minted = await plugin_refs.install_refs(
            session,
            guild_id=context.guild_id,
            install_id=context.install_id,
            wanted=[(IdentityEntity.user, user_id) for user_id in wanted],
        )
        refs.update({user_id: ref for (_, user_id), ref in found.items()})
        if minted and commit:
            await session.commit()

    # The people the request names, and those the rows already hold, which
    # an element merged into keeps.
    known = {**{ref: user_id for user_id, ref in refs.items()}, **named}

    def takes(value: Any) -> int:
        if not isinstance(value, str) or value not in known:
            raise _invalid()
        return known[value]

    return _People(takes, lambda user_id: refs.get(user_id, user_id))


_ROW_IDS = _People(takes=lambda value: value, gives=lambda user_id: user_id)


async def _shown_people(session: AsyncSession, rows: Iterable[Any]) -> _People:
    """People as a person reading these value rows is shown them
    (:func:`_person`), each read once for the rows."""
    named = sorted({row.value_user_id for row in rows if row.value_user_id})
    profiles = (
        {
            profile.id: profile
            for profile in await session.exec(
                select(MemberProfile).where(ids_in(col(MemberProfile.id), named))
            )
        }
        if named
        else {}
    )
    return _People(
        takes=_ROW_IDS.takes,
        gives=lambda user_id: _person(user_id, profiles.get(user_id)),
    )


def _is_state(value: Any) -> bool:
    return isinstance(value, dict) and all(
        is_identifier(facet) and is_identifier(key) for facet, key in value.items()
    )


def _stored(
    defn: PropertyDefinition, value: Any, people: _People, *, element: bool = False
) -> dict[str, Any]:
    """The columns that keep ``value`` under a plug-in's ``defn``: its typed
    column, ``value_json`` and ``value_text`` for a link or a badge, and its
    ``state``. ``element`` is one element of a list field's value, its ``ref``
    already taken. Raises for a value that is not one of the type's."""
    cols: dict[str, Any] = {**_empty_columns(), "state": None}
    kind = defn.type
    if kind is PropertyType.json:
        cols["value_json"] = (
            {name: held for name, held in value.items() if name != "ref"}
            if element
            else value
        )
        return cols
    figure, whole = value, None
    if isinstance(value, dict):
        rest = {name: held for name, held in value.items() if name != "ref"}
        if "state" in rest:
            if not _is_state(rest["state"]):
                raise _invalid()
            cols["state"] = rest.pop("state")
        if kind in _OBJECT_TYPES:
            figure = rest
        elif set(rest) <= {"value", "max"} and "value" in rest:
            figure, whole = rest["value"], rest.get("max")
        else:
            raise _invalid()
    if (whole is not None and kind is not PropertyType.scale) or (
        kind in _OBJECT_TYPES and not isinstance(figure, dict)
    ):
        raise _invalid()
    if kind is PropertyType.link:
        url, words = figure.get("url"), figure.get("text")
        if (
            set(figure) - {"url", "text"}
            or not isinstance(url, str)
            or not (words is None or isinstance(words, str))
        ):
            raise _invalid()
        cols["value_json"] = figure
        cols["value_text"] = words or url
    elif kind is PropertyType.badge:
        words, tone = figure.get("text"), figure.get("tone")
        if (
            set(figure) - {"text", "tone"}
            or not isinstance(words, str)
            or not (tone is None or tone in _TONES)
        ):
            raise _invalid()
        cols["value_json"] = figure
        cols["value_text"] = words
    elif kind is PropertyType.scale:
        number = _plugin_number(figure)
        if whole is not None:
            parts = _plugin_number(whole)
            if parts <= 0:
                raise _invalid()
            number = number / parts * 100
        if not 0 <= number <= 100:
            raise _invalid()
        cols["value_number"] = number
    elif kind in (PropertyType.number, PropertyType.currency):
        cols["value_number"] = _plugin_number(figure)
    elif kind in (PropertyType.text, PropertyType.select):
        if not isinstance(figure, str) or (
            kind is PropertyType.select and figure not in _option_slugs(defn)
        ):
            raise _invalid()
        cols["value_text"] = figure
    elif kind is PropertyType.url:
        cols["value_text"] = _plugin_coerced(_coerce_url, figure)
    elif kind is PropertyType.checkbox:
        cols["value_boolean"] = _plugin_coerced(_coerce_bool, figure)
    elif kind is PropertyType.date:
        if not isinstance(figure, str):
            raise _invalid()
        cols["value_date"] = _plugin_coerced(_coerce_date, figure)
    elif kind is PropertyType.datetime:
        if not isinstance(figure, str):
            raise _invalid()
        moment = _plugin_coerced(_coerce_datetime, figure)
        cols["value_datetime"] = moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    elif kind is PropertyType.multi_select:
        valid = _option_slugs(defn)
        if not isinstance(figure, list) or not all(
            isinstance(slug, str) and slug in valid for slug in figure
        ):
            raise _invalid()
        cols["value_json"] = list(dict.fromkeys(figure))
    elif kind is PropertyType.user_reference:
        cols["value_user_id"] = people.takes(figure)
    return cols


def _plugin_number(raw: Any) -> Decimal:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise _invalid()
    number = _plugin_coerced(_coerce_number, raw)
    if not number.is_finite():
        raise _invalid()
    return number


def _plugin_coerced(coerce: Callable[[Any], Any], raw: Any) -> Any:
    """``coerce``'s answer for ``raw``, its refusal a plug-in's."""
    try:
        return coerce(raw)
    except HTTPException:
        raise _invalid() from None


def _told(defn: PropertyDefinition, row: Any, people: _People) -> Any:
    """A kept value as the plug-in wrote it: under a list field, an element
    with its ``ref``; with a ``state``, the state beside it."""
    kind = defn.type
    if kind is PropertyType.json:
        return {"ref": row.ref, **(row.value_json or {})} if row.ref else row.value_json
    if kind in _OBJECT_TYPES:
        parts = dict(row.value_json or {})
    else:
        if kind is PropertyType.multi_select:
            figure = row.value_json
        elif kind in _NUMBER_TYPES:
            figure = (
                None if row.value_number is None else _json_number(row.value_number)
            )
        elif kind is PropertyType.checkbox:
            figure = row.value_boolean
        elif kind is PropertyType.date:
            figure = row.value_date and row.value_date.isoformat()
        elif kind is PropertyType.datetime:
            figure = row.value_datetime and row.value_datetime.isoformat()
        elif kind is PropertyType.user_reference:
            figure = (
                None if row.value_user_id is None else people.gives(row.value_user_id)
            )
        else:
            figure = row.value_text
        if not row.ref and not row.state:
            return figure
        parts = {"value": figure}
    if row.state:
        parts["state"] = row.state
    return {"ref": row.ref, **parts} if row.ref else parts


def assembled(rows: Iterable[tuple[str, str, Any]]) -> dict[str, Any]:
    """Values by key, from ``(key, ref, value)`` rows read
    :data:`NEWEST_FIRST`: a value as it is kept, and a list's elements as an
    array in the rows' order."""
    values: dict[str, Any] = {}
    lists: set[str] = set()
    for key, ref, value in rows:
        if ref:
            if key not in lists:
                lists.add(key)
                values[key] = []
            values[key].append(value)
        elif key not in lists:
            values[key] = value
    return values


async def _installed(
    session: AsyncSession, install_id: int, keys: Collection[str] | None = None
) -> dict[str, PropertyDefinition]:
    """The install's definitions by key: every one, or those of ``keys``."""
    query = select(PropertyDefinition).where(
        PropertyDefinition.install_id == install_id
    )
    if keys is not None:
        query = query.where(ids_in(col(PropertyDefinition.key), keys))
    return {str(defn.key): defn for defn in await session.exec(query) if defn.key}


async def _kept(
    session: AsyncSession, install_id: int, where: Sequence[Any]
) -> list[tuple[PropertyDefinition, PropertyValue]]:
    """The install's value rows ``where`` names, each with its definition,
    :data:`NEWEST_FIRST`."""
    return list(
        (
            await session.exec(
                select(PropertyDefinition, PropertyValue)
                .join(PropertyValue, PropertyValue.property_id == PropertyDefinition.id)
                .where(PropertyDefinition.install_id == install_id, *where)
                .order_by(*NEWEST_FIRST)
            )
        ).all()
    )


def _grouped(
    rows: Iterable[tuple[PropertyDefinition, PropertyValue]], people: _People
) -> dict[tuple[str, int], dict[str, Any]]:
    """Each item's values (:func:`assembled`), from its rows read
    :data:`NEWEST_FIRST`."""
    held: dict[tuple[str, int], list[tuple[str, str, Any]]] = defaultdict(list)
    for defn, row in rows:
        held[(row.entity_type, row.entity_id)].append(
            (str(defn.key), row.ref, _told(defn, row, people))
        )
    return {item: assembled(values) for item, values in held.items()}


async def _readable(session: AsyncSession, kind: str, entity_id: int) -> bool:
    """Whether the routed install can read the item. Its table's policies
    decide, as they do for every read of it."""
    table = _table(kind)
    return bool(await session.scalar(exists().where(table.c.id == entity_id).select()))


def _fields_on(declared: Any, kind: str | None = None) -> list[dict[str, Any]]:
    """The fields a pinned definition, or its ``fields`` alone, declares: on
    ``kind``, or on any."""
    fields = declared.get("fields") if isinstance(declared, dict) else declared
    return [
        field
        for field in (fields if isinstance(fields, list) else [])
        if isinstance(field, dict)
        and isinstance(field.get("key"), str)
        and (kind is None or kind in (field.get("on") or ()))
    ]


def _declared(field: Mapping[str, Any] | None, key: str) -> dict[str, Any]:
    """What a definition of ``key`` is under the pinned ``field`` declaring
    it, or under none."""
    if field is None:
        return {
            "name": key,
            "type": PropertyType.json,
            "list": False,
            "shown_on": [],
            "options": None,
            "currency": None,
        }
    kind = _KIND_TYPES.get(str(field.get("kind")), PropertyType.json)
    return {
        "name": key,
        "type": kind,
        "list": field.get("list") is True,
        "shown_on": sorted(field.get("on") or ()),
        "options": (
            [_option(option) for option in field.get("options") or ()]
            if kind in CHOICE_TYPES
            else None
        ),
        "currency": field.get("currency") if kind is PropertyType.currency else None,
    }


#: The longest label an option keeps (``PropertyOption``).
_OPTION_LABEL_LENGTH = 100


def _option(declared: Mapping[str, Any]) -> dict[str, Any]:
    """A manifest field's option as a definition keeps one: a property's
    option (``PropertyOption``), labelled as English reads it, with every
    language the manifest labels it in beside, by tag (``labels``), which a
    reader's read picks from (:func:`_plugin_summaries`)."""
    labels = {
        str(tag): str(text)[:_OPTION_LABEL_LENGTH]
        for tag, text in (declared.get("label") or {}).items()
    }
    option: dict[str, Any] = {
        "value": declared.get("value"),
        "label": in_language(labels, "en") or str(declared.get("value")),
        "labels": labels,
    }
    if declared.get("color"):
        option["color"] = declared["color"]
    return option


async def _defined(
    session: AsyncSession, install_id: int, keys: Collection[str], fields: Any
) -> dict[str, PropertyDefinition]:
    """The install's definitions of ``keys``, each made as the pinned
    ``fields`` declare it the first time the install writes it."""
    found = await _installed(session, install_id, keys)
    missing = [key for key in keys if key not in found]
    if missing:
        declared = {field["key"]: field for field in _fields_on(fields)}
        now = datetime.now(UTC)
        statement = pg_insert(PropertyDefinition).values(
            [
                {
                    "install_id": install_id,
                    "key": key,
                    "created_at": now,
                    "updated_at": now,
                    **_declared(declared.get(key), key),
                }
                for key in missing
            ]
        )
        await session.exec(
            statement.on_conflict_do_nothing(
                index_elements=["install_id", "key"],
                index_where=col(PropertyDefinition.install_id).is_not(None),
            )
        )
        found.update(await _installed(session, install_id, missing))
    return found


async def read(
    session: AsyncSession,
    context: InstallContext,
    kind: str,
    entity_ids: Sequence[int],
) -> list[tuple[str, int, dict[str, Any]]]:
    """The install's values on each item it can read, by item. An item holding
    none, or one it cannot read, is left out. For the install's own values,
    ``entity_ids`` is not read."""
    if kind == INSTALL_PROPERTY_KIND:
        entity_ids = [context.install_id]
    elif len(entity_ids) > READ_IDS:
        raise PluginChannelError(PluginChannelMessages.INVALID_PAYLOAD)
    if not entity_ids:
        return []
    rows = await _kept(session, context.install_id, [_of(kind, set(entity_ids))])
    grouped = _grouped(
        rows, await _install_people(session, context, (row for _, row in rows))
    )
    return [
        (entity_type, entity_id, values)
        for (entity_type, entity_id), values in sorted(grouped.items())
    ]


def is_ref(value: Any) -> bool:
    """Whether ``value`` is a list element's ``ref``: 1 to :data:`REF_LENGTH`
    characters."""
    return isinstance(value, str) and 0 < len(value) <= REF_LENGTH


#: What a list's element may hold, and what each takes (the contract's
#: ``listElement``).
_ELEMENT_TERMS: dict[str, Callable[[Any], bool]] = {
    "ref": is_ref,
    "value": lambda value: isinstance(value, (str, int, float)),
    "url": lambda value: isinstance(value, str),
    "text": lambda value: isinstance(value, str),
    "tone": lambda value: isinstance(value, str) and value in _TONES,
    "max": lambda value: (
        isinstance(value, (int, float)) and not isinstance(value, bool)
    ),
    "state": _is_state,
}


def _is_element(value: Any) -> bool:
    """Whether ``value`` is one element of a list field's value: an object with
    a ``ref``, holding only :data:`_ELEMENT_TERMS`, each what it takes."""
    return (
        isinstance(value, dict)
        and "ref" in value
        and all(
            name in _ELEMENT_TERMS and _ELEMENT_TERMS[name](held)
            for name, held in value.items()
        )
    )


@dataclass(frozen=True)
class Change:
    """A change to the install's values on one item, or on itself, held to the
    contract's ``change`` (:func:`change`): ``values`` sets them by key, a
    ``None`` removing its key, and ``upsert`` and ``remove`` change a list
    field's elements by their refs (:func:`write`)."""

    values: Mapping[str, Any]
    upsert: Mapping[str, Sequence[Mapping[str, Any]]]
    remove: Mapping[str, Sequence[str]]


def change(*, values: Any = None, upsert: Any = None, remove: Any = None) -> Change:
    """``values``, ``upsert`` and ``remove`` held to the contract's ``change``:
    at least one of the three, each an object by property key, and each key in
    one of them; ``upsert`` gives a list of elements under each key, and
    ``remove`` a list of refs. Each element, and each value that is not an
    array, is at most :data:`VALUE_BYTES` as JSON. Whether an array is a list's
    elements or one value is the key's definition's to say, and :func:`write`
    measures it then."""
    given = [ops for ops in (values, upsert, remove) if ops is not None]
    if not given or not all(isinstance(ops, dict) for ops in given):
        raise PluginChannelError(PluginChannelMessages.INVALID_PAYLOAD)
    keys = [key for ops in given for key in ops]
    for key in keys:
        _check_key(key)
    if len(set(keys)) < len(keys):
        raise PluginChannelError(PluginChannelMessages.INVALID_PAYLOAD)
    for elements in (upsert or {}).values():
        if not isinstance(elements, list) or not all(map(_is_element, elements)):
            raise PluginChannelError(PluginChannelMessages.INVALID_PAYLOAD)
    measured = [
        *(element for elements in (upsert or {}).values() for element in elements),
        *(
            one
            for value in (values or {}).values()
            if value is not None
            for one in (value if isinstance(value, list) else [value])
        ),
    ]
    if any(_size(one) > VALUE_BYTES for one in measured):
        raise PluginChannelError(
            PluginChannelMessages.PROPERTY_VALUE_TOO_LARGE, status_code=413
        )
    for refs in (remove or {}).values():
        if not isinstance(refs, list) or not all(map(is_ref, refs)):
            raise PluginChannelError(PluginChannelMessages.INVALID_PAYLOAD)
    return Change(values=values or {}, upsert=upsert or {}, remove=remove or {})


def _merged(held: Any, given: Mapping[str, Any]) -> dict[str, Any]:
    """An upserted element over the one with its ref: the properties given
    replace its own, the rest stay, and its ``state`` merges facet by facet."""
    if not isinstance(held, dict):
        return dict(given)
    merged = {**held, **given}
    if isinstance(held.get("state"), dict) and "state" in given:
        merged["state"] = {**held["state"], **given["state"]}
    return merged


async def write(
    session: AsyncSession,
    context: InstallContext,
    kind: str,
    entity_id: int | None,
    changes: Sequence[Change],
    pinned: Callable[[], Awaitable[Any]],
    *,
    made: Callable[[dict[str, Any]], Awaitable[Sequence[Change]]] | None = None,
) -> dict[str, Any]:
    """Make ``changes``, in turn, to the install's values on one item, or on
    itself. Answers every value it keeps there now (:func:`assembled`).

    A key whose definition is a list field holds a list of elements, a row
    each: ``values`` replaces them with a list of elements, or with none for a
    ``None``; ``upsert`` adds an element with a ref the list does not hold,
    and merges into the one it does (the properties given replace its own, the
    rest stay, and its ``state`` merges facet by facet); ``remove`` takes the
    elements with those refs, and a ref the list does not hold changes
    nothing. Any other key holds one value, which ``values`` sets and a
    ``None`` removes. Each value is held to its definition's type, and each
    value, and each element, is at most :data:`VALUE_BYTES` as JSON; a list
    counts as one key, and its elements' bytes add up.

    A key the install writes for the first time is defined then, as its
    pinned definition declares it (``pinned``, :func:`pinned_fields`), or as
    ``json`` where it declares no field for it.

    With ``made``, the changes made are those it answers when given what the
    install holds there (:func:`assembled`), under the item's lock, so writes
    made at once each read what the one before left.

    On an item, the install needs its tool's read scope and to be able to read
    it: the values are the install's own, and writing them changes nothing on
    the item. Nothing is written while the community's content is on hold.
    """
    if context.content_hold:
        raise PluginChannelError(PluginChannelMessages.GUILD_READ_ONLY, status_code=409)
    if kind == INSTALL_PROPERTY_KIND:
        entity_id = context.install_id
        max_keys, max_bytes = INSTALL_KEYS, INSTALL_BYTES
    else:
        if entity_id is None:
            raise PluginChannelError(PluginChannelMessages.INVALID_PAYLOAD)
        if not context.holds(_read_scope(kind)):
            raise PluginChannelError(PluginMessages.SCOPE_REQUIRED, status_code=403)
        if not await _readable(session, kind, entity_id):
            raise PluginChannelError(
                PluginChannelMessages.PROPERTY_ITEM_NOT_FOUND, status_code=404
            )
        max_keys, max_bytes = ITEM_KEYS, ITEM_BYTES

    # Lock order: the install's fields lock (shared here), then the item's
    # lock. Holding the first while the definitions are read, to the commit,
    # means a sync to a new version (which takes it exclusively) runs either
    # before this read, which then sees the definitions it left, or after this
    # commit, and corrects what it wrote.
    await _lock_fields(session, context.guild_id, context.install_id, shared=True)
    # Writes to one item take turns, so the caps hold across them.
    await advisory_lock(
        session,
        LockNamespace.PLUGIN_PROPERTIES,
        f"{context.guild_id}:{context.install_id}:{kind}:{entity_id}",
    )
    where = [_of(kind, [entity_id])]
    kept_rows = await _kept(session, context.install_id, where)
    people = await _install_people(
        session, context, (row for _, row in kept_rows), commit=False
    )
    stored = {
        (str(defn.key), row.ref): (_told(defn, row, people), row.updated_at)
        for defn, row in kept_rows
    }
    if made is not None:
        changes = await made(
            assembled((key, ref, value) for (key, ref), (value, _) in stored.items())
        )
    # The keys an item ends up with are counted below; a write may remove every
    # key it holds and set as many again, and no more.
    named = {
        key
        for each in changes
        for ops in (each.values, each.upsert, each.remove)
        for key in ops
    }
    if len(named) > 2 * max_keys:
        raise PluginChannelError(
            PluginChannelMessages.PROPERTY_LIMIT_REACHED, status_code=409
        )
    # Every key the item ends up holding has its definition; one only
    # removed needs none.
    needed = {key for key, _ in stored} | {
        key
        for each in changes
        for key in (*each.upsert, *(k for k, v in each.values.items() if v is not None))
    }
    definitions = await _defined(
        session, context.install_id, sorted(needed), await pinned()
    )
    lists = {key for key, defn in definitions.items() if defn.list}
    # What the item holds as each change is made, by key: its value under the
    # ref '', or its list's elements by their refs.
    held: dict[str, dict[str, Any]] = defaultdict(dict)
    for (key, ref), (value, _) in stored.items():
        held[key][ref] = value
    written: set[tuple[str, str]] = set()
    for each in changes:
        for key, value in each.values.items():
            if key not in lists:
                held[key] = {} if value is None else {"": value}
            elif value is None or (
                isinstance(value, list) and all(map(_is_element, value))
            ):
                held[key] = {element["ref"]: element for element in value or ()}
            else:
                raise PluginChannelError(PluginChannelMessages.PROPERTY_LIST_MISMATCH)
            written.update((key, ref) for ref in held[key])
        for key in (*each.upsert, *each.remove):
            if key not in lists:
                raise PluginChannelError(PluginChannelMessages.PROPERTY_LIST_MISMATCH)
        for key, elements in each.upsert.items():
            held[key].pop("", None)
            for element in elements:
                ref = element["ref"]
                held[key][ref] = _merged(held[key].get(ref), element)
                written.add((key, ref))
        for key, refs in each.remove.items():
            for ref in refs:
                held[key].pop(ref, None)

    sizes = {
        (key, ref): _size(value)
        for key, elements in held.items()
        for ref, value in elements.items()
    }
    if any(sizes[item] > VALUE_BYTES for item in written if item in sizes):
        raise PluginChannelError(
            PluginChannelMessages.PROPERTY_VALUE_TOO_LARGE, status_code=413
        )
    if (
        sum(1 for values in held.values() if values) > max_keys
        or sum(sizes.values()) > max_bytes
    ):
        raise PluginChannelError(
            PluginChannelMessages.PROPERTY_LIMIT_REACHED, status_code=409
        )

    now = datetime.now(UTC)
    kept: dict[tuple[str, str], tuple[Any, dict[str, Any]]] = {}
    for key, elements in held.items():
        for ref, value in elements.items():
            if (key, ref) not in written:
                kept[(key, ref)] = (value, {})
                continue
            cols = _stored(definitions[key], value, people, element=bool(ref))
            kept[(key, ref)] = (
                _told(definitions[key], SimpleNamespace(ref=ref, **cols), people),
                cols,
            )
    gone = [item for item in stored if item not in kept]
    if gone:
        await session.exec(
            delete(PropertyValue).where(
                *where,
                ids_in(
                    tuple_(PropertyValue.property_id, PropertyValue.ref),
                    [(definitions[key].id, ref) for key, ref in gone],
                ),
            )
        )
    fresh = [
        {
            "entity_type": kind,
            "entity_id": entity_id,
            "property_id": definitions[key].id,
            "ref": ref,
            **cols,
            "created_at": now,
            "updated_at": now,
        }
        for (key, ref), (_, cols) in kept.items()
        if (key, ref) in written
    ]
    if fresh:
        statement = _inserted(fresh)
        await session.exec(
            statement.on_conflict_do_update(
                index_elements=["entity_type", "entity_id", "property_id", "ref"],
                set_={
                    name: getattr(statement.excluded, name)
                    for name in (*VALUE_COLUMNS, "state", "updated_at")
                },
            )
        )
    await session.commit()
    # Newest first, then by ref, as a read answers them.
    rows = [(key, ref, told) for (key, ref), (told, _) in kept.items()]
    rows.sort(key=lambda row: row[1])
    rows.sort(
        key=lambda row: now if row[:2] in written else stored[row[:2]][1],
        reverse=True,
    )
    return assembled(rows)


def _inserted(rows: Sequence[dict[str, Any]]) -> Any:
    """An insert of ``rows`` into ``property_values`` that binds each column as
    one array, so the statement reads the same whatever the count and a
    connection plans it once, not once for every count it writes."""
    names = list(rows[0])
    given = (
        func.unnest(
            *(
                bindparam(
                    f"each_{name}",
                    [row[name] for row in rows],
                    # One dimension: a JSON value that is itself an array
                    # is one element, not a row of them.
                    type_=ARRAY(PropertyValue.__table__.c[name].type, dimensions=1),
                )
                for name in names
            )
        )
        .table_valued(*names)
        .render_derived(name="given")
    )
    return pg_insert(PropertyValue).from_select(names, given.select())


async def kept_on(
    session: AsyncSession,
    install_ids: Collection[int],
    items: Mapping[str, Collection[int]],
    handle: Callable[[int], str | None],
) -> dict[int, dict[str, dict[int, dict[str, Any]]]]:
    """What each install keeps on ``items`` (ids by item kind), as it wrote
    them (:func:`assembled`), by install, kind and item: what a backup
    carries. A person a value names is given by ``handle``."""

    people = _People(takes=_ROW_IDS.takes, gives=handle)
    kept: dict[int, dict[str, dict[int, dict[str, Any]]]] = {}
    for kind in ITEM_KINDS:
        ids = items.get(kind)
        if not ids or not install_ids:
            continue
        rows = await session.exec(
            select(PropertyDefinition, PropertyValue)
            .join(PropertyValue, PropertyValue.property_id == PropertyDefinition.id)
            .where(
                ids_in(col(PropertyDefinition.install_id), install_ids),
                PropertyValue.entity_type == kind,
                ids_in(PropertyValue.entity_id, ids),
            )
            .order_by(*NEWEST_FIRST)
        )
        held: dict[int, list[tuple[PropertyDefinition, PropertyValue]]] = defaultdict(
            list
        )
        for defn, row in rows.all():
            held[int(defn.install_id or 0)].append((defn, row))
        for install_id, found in held.items():
            kept.setdefault(install_id, {})[kind] = {
                entity_id: values
                for (_, entity_id), values in sorted(_grouped(found, people).items())
            }
    return kept


async def restore_kept(
    session: AsyncSession,
    install_id: int,
    kind: str,
    entity_id: int,
    values: Any,
    *,
    fields: Any,
    person: Callable[[str], int | None],
) -> int:
    """Put back what a backup carried of the install's values on one item a
    restore wrote (:func:`kept_on`), on the community's system session: the
    item held to its caps and each value to its definition, as the install's
    pinned ``fields`` declare it, as :func:`write` holds them. ``person``
    places a handle a value names. A value its definition refuses, or naming
    nobody here, is left out. Answers how many keys were written."""
    if kind not in ITEM_KINDS or not isinstance(values, dict):
        return 0
    try:
        given = change(values=values).values
    except PluginChannelError:
        return 0
    keys = sorted(key for key, value in given.items() if value is not None)
    size = sum(
        _size(one)
        for key in keys
        for one in (given[key] if isinstance(given[key], list) else [given[key]])
    )
    if not keys or len(keys) > ITEM_KEYS or size > ITEM_BYTES:
        return 0

    def takes(value: Any) -> int:
        user_id = person(value) if isinstance(value, str) else None
        if user_id is None:
            raise _invalid()
        return user_id

    people = _People(takes=takes, gives=_ROW_IDS.gives)
    definitions = await _defined(session, install_id, keys, fields)
    now = datetime.now(UTC)
    rows: list[dict[str, Any]] = []
    for key in keys:
        defn, value = definitions[key], given[key]
        if defn.list and not (isinstance(value, list) and all(map(_is_element, value))):
            continue
        try:
            made = (
                [
                    (element["ref"], _stored(defn, element, people, element=True))
                    for element in value
                ]
                if defn.list
                else [("", _stored(defn, value, people))]
            )
        except PluginChannelError:
            continue
        rows.extend(
            {
                "entity_type": kind,
                "entity_id": entity_id,
                "property_id": defn.id,
                "ref": ref,
                **cols,
                "created_at": now,
                "updated_at": now,
            }
            for ref, cols in made
        )
    if rows:
        await session.exec(_inserted(rows).on_conflict_do_nothing())
    return len({row["property_id"] for row in rows})


def _matching(defn: PropertyDefinition, value: str) -> Any:
    """The rows of ``defn`` that hold ``value``: a list's element by its
    ``ref``, and any other value by its text, a number or a boolean as JSON
    writes it. ``None`` when no value of the definition can be ``value``."""
    if defn.list:
        return PropertyValue.ref == value
    kind = defn.type
    if kind is PropertyType.json:
        return and_(
            func.jsonb_typeof(PropertyValue.value_json).in_(
                ("string", "number", "boolean")
            ),
            col(PropertyValue.value_json).op("#>>")(literal_column("'{}'::text[]"))
            == value,
        )
    if kind in (PropertyType.multi_select, PropertyType.user_reference):
        return None
    compared = _coerce_filter_scalar(kind, value)
    column = typed_column_for_property(kind)
    return None if compared is None else column == compared


async def holders(
    session: AsyncSession,
    context: InstallContext,
    key: str,
    value: str,
    *,
    limit: int | None = None,
) -> list[tuple[str, int]]:
    """The items the install can read holding ``value`` under ``key``, a list
    holding it as an element's ref, in kind and id order: every one, or the
    first ``limit``. The install's own values are not an item."""
    _check_key(key)
    defn = (await _installed(session, context.install_id, [key])).get(key)
    held = None if defn is None or len(value) > REF_LENGTH else _matching(defn, value)
    if held is None:
        return []
    return [
        (entity_type, entity_id)
        for entity_type, entity_id in await session.exec(
            select(PropertyValue.entity_type, PropertyValue.entity_id)
            .where(
                PropertyValue.property_id == defn.id,
                held,
                PropertyValue.entity_type != INSTALL_PROPERTY_KIND,
            )
            .order_by(PropertyValue.entity_type, PropertyValue.entity_id)
            .limit(limit)
        )
    ]


async def find(
    session: AsyncSession,
    context: InstallContext,
    key: str,
    value: str,
    *,
    limit: int = FIND_LIMIT,
) -> list[tuple[str, int, dict[str, Any]]]:
    """The first ``limit`` items holding ``value`` under ``key``
    (:func:`holders`), with the values the install keeps on each: the lookup
    route's page."""
    matches = await holders(session, context, key, value, limit=limit)
    if not matches:
        return []
    by_kind: dict[str, list[int]] = defaultdict(list)
    for entity_type, entity_id in matches:
        by_kind[entity_type].append(entity_id)
    rows = await _kept(
        session,
        context.install_id,
        [or_(*(_of(entity_type, ids) for entity_type, ids in by_kind.items()))],
    )
    grouped = _grouped(
        rows, await _install_people(session, context, (row for _, row in rows))
    )
    return [
        (entity_type, entity_id, grouped.get((entity_type, entity_id), {}))
        for entity_type, entity_id in matches
    ]


async def shown_values(
    session: AsyncSession, install_id: int, kind: str, entity_id: int
) -> dict[str, Any]:
    """The values an install shows on one item, by key, as the plug-in wrote
    them but a person as the reader is shown one, read on the reader's
    session."""
    rows = await _kept(
        session,
        install_id,
        [
            _of(kind, [entity_id]),
            PropertyValue.entity_type == any_(PropertyDefinition.shown_on),
        ],
    )
    people = await _shown_people(session, (row for _, row in rows))
    return _grouped(rows, people).get((kind, entity_id), {})


def _is_target(target: Any) -> bool:
    """Whether ``target`` is one of the contract's ``changeTarget`` shapes: an
    item, the install, or the items the install holds a value on."""
    if not isinstance(target, dict):
        return False
    if set(target) == {"kind", "id"}:
        kind, entity_id = target["kind"], target["id"]
        return (
            isinstance(kind, str)
            and kind in ITEM_KINDS
            and isinstance(entity_id, int)
            and not isinstance(entity_id, bool)
            and entity_id >= 1
        )
    if set(target) == {"install"}:
        return target["install"] is True
    holding = target.get("holding") if set(target) == {"holding"} else None
    return (
        isinstance(holding, dict)
        and set(holding) == {"key", "value"}
        and is_property_key(holding["key"])
        and isinstance(holding["value"], str)
        and len(holding["value"]) <= REF_LENGTH
    )


def _targeted(answer: Any) -> list[tuple[dict[str, Any], Change]]:
    """What a declarative plug-in's ``write`` answered, held to the contract's
    ``targetedChange``: a list of at most :data:`WRITE_TARGETS`, each a target
    and a change (:func:`change`). Nothing answered is no change. An answer
    that is not that is refused whole, before anything is written."""
    if answer is UNDEFINED:
        return []
    if not isinstance(answer, list) or len(answer) > WRITE_TARGETS:
        raise PluginChannelError(PluginChannelMessages.INVALID_PAYLOAD)
    changes: list[tuple[dict[str, Any], Change]] = []
    for raw in answer:
        if not (
            isinstance(raw, dict)
            and set(raw) <= {"target", "set", "upsert", "remove"}
            and _is_target(raw.get("target"))
        ):
            raise PluginChannelError(PluginChannelMessages.INVALID_PAYLOAD)
        changes.append(
            (
                raw["target"],
                change(
                    values=raw.get("set"),
                    upsert=raw.get("upsert"),
                    remove=raw.get("remove"),
                ),
            )
        )
    return changes


@asynccontextmanager
async def _as_install(
    plugin: GuildPlugin, registration: RegistrationSnapshot, guild_id: int
) -> AsyncGenerator[
    tuple[
        AsyncSession,
        Callable[[], Awaitable[InstallContext]],
        Callable[[], Awaitable[Any]],
    ]
]:
    """A session of its own routed as the install, through the install seam
    with the scopes the install holds (:func:`guild_plugins.install_scopes`):
    the session, what routes it again, and what reads the install's pinned
    definition."""
    from app.api.deps import (
        InstallAccessError,
        VerifiedInstall,
        establish_install_access,
    )
    from app.services.tenant import guild_plugins

    install = VerifiedInstall(
        guild_id=guild_id,
        install_id=int(plugin.id or 0),
        client_id=registration.public_id,
        scopes=guild_plugins.install_scopes(plugin, registration),
    )
    async with cohorts.request_sessionmaker(guild_id)() as session:

        async def route() -> InstallContext:
            try:
                return await establish_install_access(session, install)
            except InstallAccessError as exc:
                raise PluginChannelError(
                    PluginChannelMessages.INSTALL_NOT_FOUND, status_code=404
                ) from exc

        async def pinned() -> Any:
            return await pinned_fields(session, install.install_id)

        yield session, route, pinned


async def pinned_fields(session: AsyncSession, install_id: int) -> Any:
    """The fields an install's pinned definition declares, read on a session
    routed as the install (the plug-in's role reads that column)."""
    return await session.scalar(
        select(GuildPlugin.definition["fields"]).where(GuildPlugin.id == install_id)
    )


async def apply_changes(
    plugin: GuildPlugin,
    registration: RegistrationSnapshot,
    answer: Any,
    *,
    guild_id: int,
) -> None:
    """Make the changes a declarative plug-in's ``write`` answered, as its
    install, on a session of its own routed through the install seam with the
    scopes the install holds (:func:`guild_plugins.install_scopes`).

    ``answer`` is held to the contract first (:func:`_targeted`). Each target
    is then found as the install: one item, the install itself, or every item
    the install holds a value on, at most :data:`FIND_LIMIT` (:func:`find`).
    An item more than one change reaches is written once, its changes made in
    the order they were answered. Each item is written by :func:`write`, under
    its checks, caps and locks, and committed; one the install cannot read, or
    that is not there, is skipped.

    Raises :class:`PluginChannelError` for an answer that is not targeted
    changes, an install that may not act, and a write refused for any other
    reason. The items written before a refusal keep what was written: every
    change sets, merges or removes values, so making the same changes again
    leaves the same values.
    """
    changes = _targeted(answer)
    if not changes:
        return
    async with _as_install(plugin, registration, guild_id) as (session, route, pinned):
        context = await route()
        routed = time.monotonic()
        targets: dict[tuple[str, int], list[Change]] = {}
        for target, made in changes:
            if "holding" in target:
                found = await holders(
                    session,
                    context,
                    target["holding"]["key"],
                    target["holding"]["value"],
                )
            elif "install" in target:
                found = [(INSTALL_PROPERTY_KIND, context.install_id)]
            elif target["id"] <= _MAX_ITEM_ID:
                found = [(target["kind"], target["id"])]
            else:
                found = []
            for item in found:
                targets.setdefault(item, []).append(made)

        for (kind, entity_id), made in targets.items():
            if time.monotonic() - routed > _REROUTE_SECONDS:
                context = await route()
                routed = time.monotonic()
            try:
                await write(session, context, kind, entity_id, made, pinned)
            except PluginChannelError as exc:
                if exc.code not in (
                    PluginMessages.SCOPE_REQUIRED,
                    PluginChannelMessages.PROPERTY_ITEM_NOT_FOUND,
                ):
                    raise


async def change_item(
    plugin: GuildPlugin,
    registration: RegistrationSnapshot,
    kind: str,
    entity_id: int,
    made: Callable[[dict[str, Any]], Awaitable[Any]],
    *,
    guild_id: int,
) -> None:
    """Make the change ``made`` answers on one item, as :func:`apply_changes`
    makes a change, from what the install holds there: ``made`` is given those
    values, by key, under the item's lock (:func:`write`), so changes made at
    once each start from what the one before left. It answers one change,
    held to the contract's ``change``, or ``None`` for none. An item the
    install cannot read, or that is not there, is refused rather than
    skipped."""

    async def changes(held: dict[str, Any]) -> list[Change]:
        answer = await made(held)
        if answer is None:
            return []
        ((_, changed),) = _targeted(
            [{**answer, "target": {"kind": kind, "id": entity_id}}]
        )
        return [changed]

    async with _as_install(plugin, registration, guild_id) as (session, route, pinned):
        await write(session, await route(), kind, entity_id, [], pinned, made=changes)


async def _lock_fields(
    session: AsyncSession, guild_id: int, install_id: int, *, shared: bool
) -> None:
    """The lock that orders writing an install's values against bringing its
    definitions up to date with a new version."""
    await advisory_lock(
        session, LockNamespace.PLUGIN_FIELDS, f"{guild_id}:{install_id}", shared=shared
    )


async def sync_definitions(
    guild_id: int, install_id: int, *, session: AsyncSession | None = None
) -> None:
    """Bring the install's definitions up to date with its pinned version,
    after it moves to another: each key's type, list field, options and
    currency as the field declaring it says, or ``json`` where none does, and
    the kinds it is shown on. A definition whose type changes keeps each value
    that is one of the new type's, and loses the rest; one that becomes, or
    stops being, a list field loses its values.

    The definition is read once no write is between reading it and committing
    (:func:`write`), so what a write read before the move is corrected here.

    ``session`` is the community's system session, routed, whose caller
    commits; without one the rows are written and committed on a system
    session of their own."""
    if session is None:
        async with cohorts.system_session(guild_id) as own:
            await set_rls_context(own, SystemGuild(guild_id))
            await sync_definitions(guild_id, install_id, session=own)
            await own.commit()
        return
    await _lock_fields(session, guild_id, install_id, shared=False)
    fields = await session.scalar(
        select(GuildPlugin.definition["fields"]).where(GuildPlugin.id == install_id)
    )
    declared = {field["key"]: field for field in _fields_on(fields)}
    for key, defn in (await _installed(session, install_id)).items():
        wanted = _declared(declared.get(key), key)
        was = (defn.type, defn.list)
        for name, value in wanted.items():
            setattr(defn, name, value)
        if was == (defn.type, defn.list):
            continue
        values = (
            await session.exec(
                select(PropertyValue).where(PropertyValue.property_id == defn.id)
            )
        ).all()
        old = SimpleNamespace(type=was[0])
        for row in values:
            try:
                if was[1] != defn.list:
                    raise _invalid()
                cols = _stored(
                    defn, _told(old, row, _ROW_IDS), _ROW_IDS, element=bool(row.ref)
                )
            except PluginChannelError:
                await session.delete(row)
                continue
            for name, value in cols.items():
                setattr(row, name, value)
        defn.updated_at = datetime.now(UTC)
    await session.flush()


class _Offered:
    """Whether a reader is drawn an install's field in an initiative it is
    placed in: the reader holds the field's permission there
    (:meth:`GuildContext.holds_plugin_permission`) and is old enough for the
    plug-in. Each install's age is decided once, and the reader's age read
    only if a plug-in asks for one."""

    def __init__(self, context: GuildContext) -> None:
        self._context = context
        self._viewer: Any = None
        self._old_enough: dict[int, bool] = {}

    async def __call__(
        self,
        install_id: int,
        initiative_id: int,
        field: Any,
        permissions: Any,
        minimum: Any,
    ) -> bool:
        from app.services.marketplace.service_plugins import (
            members_hold,
            surface_permission,
        )
        from app.services.tenant import plugin_age

        if install_id not in self._old_enough:
            old_enough = True
            if minimum is not None:
                self._viewer = self._viewer or await plugin_age.current_viewer(
                    self._context.user_id
                )
                old_enough = plugin_age.age_allows(
                    {"minimum_age": minimum}, self._viewer
                )
            self._old_enough[install_id] = old_enough
        permission = surface_permission(field)
        return self._old_enough[install_id] and self._context.holds_plugin_permission(
            install_id,
            permission,
            initiative_id=initiative_id,
            members=members_hold({"permissions": permissions}, permission),
        )


async def _plugin_summaries(
    session: AsyncSession, target: str, ids: Sequence[int]
) -> dict[int, list[PropertySummary]]:
    """The shown plug-in values on items of one kind, by item id, a list's as
    an array (:func:`assembled`): those of installs that are on and placed in
    the item's initiative, whose field's permission the reader holds there and
    whose plug-in they are old enough for (:class:`_Offered`). One query for
    the page, and one for its installs' declarations when any of them has a
    value on it.

    ``session`` is the reader's, so which values it reads is the table's
    policies' answer; which installs' values are drawn is decided here. An
    item no initiative holds is drawn none, nor is an installed plug-in reading
    items: it reads its own values through its properties routes. Nor is a
    guest, who runs no plug-in."""
    context = guild_context(session)
    if target not in ITEM_KINDS or context is None or context.guest:
        return {}
    initiative = func.entity_initiative(target, PropertyValue.entity_id)
    rows = (
        await session.exec(
            select(
                PropertyDefinition,
                PropertyValue,
                PluginPlacement.initiative_id,
            )
            .join(PropertyValue, PropertyValue.property_id == PropertyDefinition.id)
            .join(GuildPlugin, GuildPlugin.id == PropertyDefinition.install_id)
            .join(
                PluginPlacement,
                and_(
                    PluginPlacement.install_id == PropertyDefinition.install_id,
                    PluginPlacement.initiative_id == initiative,
                ),
            )
            .where(
                _of(target, ids),
                PropertyValue.entity_type == any_(PropertyDefinition.shown_on),
                GuildPlugin.enabled.is_(True),
            )
            .order_by(PropertyDefinition.id, *NEWEST_FIRST)
        )
    ).all()
    if not rows:
        # No plug-in has a value here, so no install has anything to declare.
        return {}
    # Each install's fields, permissions and minimum age, read once each.
    declares = {
        install_id: (fields, permissions, minimum)
        for install_id, fields, permissions, minimum in await session.exec(
            select(
                GuildPlugin.id,
                GuildPlugin.definition["fields"],
                GuildPlugin.definition["permissions"],
                GuildPlugin.definition["minimum_age"],
            ).where(
                ids_in(
                    col(GuildPlugin.id),
                    {int(defn.install_id or 0) for defn, _, _ in rows},
                )
            )
        )
    }
    offered = _Offered(context)
    definitions: dict[int, PropertyDefinition] = {}
    held: dict[tuple[int, int], list[Any]] = defaultdict(list)
    for defn, row, initiative_id in rows:
        install_id = int(defn.install_id or 0)
        fields, permissions, minimum = declares[install_id]
        field = next(
            (
                entry
                for entry in (fields if isinstance(fields, list) else ())
                if isinstance(entry, dict) and entry.get("key") == defn.key
            ),
            None,
        )
        if await offered(install_id, initiative_id, field, permissions, minimum):
            definitions[int(defn.id or 0)] = defn
            held[(row.entity_id, int(defn.id or 0))].append(row)
    # A select's options in the reader's language, read once for the page.
    language = "en"
    if any(
        "labels" in option
        for defn in definitions.values()
        for option in defn.options or ()
    ):
        # Read when it is needed, as the session factory then stands.
        from app.db.session import SystemSessionLocal

        async with SystemSessionLocal() as system_session:
            language = (
                await system_session.scalar(
                    select(User.locale).where(User.id == context.user_id)
                )
                or language
            )
    people = await _shown_people(
        session, (row for kept in held.values() for row in kept)
    )
    found: dict[int, list[PropertySummary]] = defaultdict(list)
    for (item_id, defn_id), kept in held.items():
        defn = definitions[defn_id]
        told = [_told(defn, row, people) for row in kept]
        found[item_id].append(
            PropertySummary(
                property_id=defn.id,
                name=defn.name,
                type=defn.type,
                install_id=defn.install_id,
                key=defn.key,
                options=_parsed_options(defn, language) or None,
                currency=defn.currency,
                value=told if defn.list else told[0],
            )
        )
    return found


@dataclass(frozen=True)
class FilterField:
    """A plug-in field a reader may filter tasks by: its definition, the
    facets of its states, and the initiatives where they are drawn it."""

    definition: PropertyDefinition
    facets: frozenset[str]
    initiatives: frozenset[int]


async def filter_fields(
    session: AsyncSession, field_ids: Collection[str]
) -> dict[str, FilterField]:
    """Of these ``plugin:<install>:<key>`` ids, the fields the reader may filter
    tasks by: those declared on tasks by an install that is on, where
    :func:`summaries_by_id` would draw them. A filter on any other matches no
    task, as one on a property the reader cannot see does
    (:func:`unknown_property_clause`), so it tells nobody which tasks hold a
    value they are not drawn. An installed plug-in and a guest are drawn none."""
    from app.schemas.tenant.tool_layout import PLUGIN_FIELD_PREFIX

    context = guild_context(session)
    wanted: dict[tuple[int, str], str] = {}
    for field_id in field_ids:
        install, _, key = field_id.removeprefix(PLUGIN_FIELD_PREFIX).partition(":")
        if field_id.startswith(PLUGIN_FIELD_PREFIX) and install.isdigit() and key:
            wanted[(int(install), key)] = field_id
    if not wanted or context is None or context.guest:
        return {}
    installs = sorted({install for install, _ in wanted})
    # Each install's fields, permissions and minimum age, read once each.
    declares = {
        install_id: (fields, permissions, minimum)
        for install_id, fields, permissions, minimum in await session.exec(
            select(
                GuildPlugin.id,
                GuildPlugin.definition["fields"],
                GuildPlugin.definition["permissions"],
                GuildPlugin.definition["minimum_age"],
            ).where(
                GuildPlugin.enabled.is_(True), ids_in(col(GuildPlugin.id), installs)
            )
        )
    }
    definitions = {
        (int(defn.install_id or 0), str(defn.key)): defn
        for defn in await session.exec(
            select(PropertyDefinition).where(
                ids_in(col(PropertyDefinition.install_id), declares),
                ids_in(col(PropertyDefinition.key), [key for _, key in wanted]),
            )
        )
    }
    placements = await session.exec(
        select(PluginPlacement.install_id, PluginPlacement.initiative_id).where(
            ids_in(col(PluginPlacement.install_id), declares)
        )
    )
    offered = _Offered(context)
    reach: dict[tuple[int, str], set[int]] = defaultdict(set)
    # The facets of each field's states.
    facets: dict[tuple[int, str], frozenset[str]] = {}
    for install_id, initiative_id in placements.all():
        fields, permissions, minimum = declares[install_id]
        for field in _fields_on(fields, "task"):
            pair = (install_id, field["key"])
            if pair not in wanted or pair not in definitions:
                continue
            states = field.get("states")
            facets[pair] = frozenset(
                map(str, states if isinstance(states, dict) else ())
            )
            if await offered(install_id, initiative_id, field, permissions, minimum):
                reach[pair].add(initiative_id)
    return {
        wanted[pair]: FilterField(definitions[pair], facets[pair], frozenset(found))
        for pair, found in reach.items()
    }


def filter_clause(
    field: FilterField, op: FilterOp, value: Any, facet: Any = None
) -> Any:
    """A task list's condition on one plug-in field: one probe of the task's
    rows of its definition, which a list's element each answers alone, on a
    task in an initiative where the reader is drawn the field. With
    ``facet``, one of the facets of the field's states, a value is compared by
    the key it names for that facet. A facet the field does not declare
    matches nothing, as an unknown field does; ``None`` when the value cannot
    be compared."""
    defn = field.definition
    form: Any
    by = defn.type
    if facet is None:
        try:
            form = typed_column_for_property(by)
        except ValueError:
            return None
    elif isinstance(facet, str) and facet in field.facets:
        form, by = col(PropertyValue.state)[facet].astext, PropertyType.text
    else:
        return unknown_property_clause()

    def held(*where: Any) -> Any:
        return and_(
            exists().where(
                PropertyValue.property_id == defn.id,
                PropertyValue.entity_type == "task",
                PropertyValue.entity_id == Task.id,
                *where,
            ),
            col(Task.project_id).in_(
                select(Project.id).where(
                    ids_in(col(Project.initiative_id), field.initiatives)
                )
            ),
        )

    if op == FilterOp.is_null:
        try:
            empty = value if isinstance(value, bool) else normalize_is_null_value(value)
        except ValueError:
            return None
        present = held(form.is_not(None))
        return ~present if empty else present
    predicate = build_property_value_predicate(form, by, op, value)
    return None if predicate is None else held(predicate)
