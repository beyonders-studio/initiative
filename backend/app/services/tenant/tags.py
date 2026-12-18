"""One code path for tag assignment across every taggable surface.

:func:`tag_links` is the registry, read from a community's tool set:
**every** tool is taggable, the content-level extras (``TAGGABLE_EXTRAS``:
tasks, calendar events, wiki pages, collections) are, and so is every kind
inside a tool plug-in's tool, as a task is. ``TAG_LINKS`` is the built-in
tools' (``TOOL_TAG_LINKS`` by tool, ``EXTRA_TAG_LINKS`` the extras).
Everything an assignment surface needs — validation, replace-all, copy, bulk
add/remove, serialization — lives here, so per-entity endpoints are wiring
only.

A tag assignment is stored as one ``tagged_with`` edge in ``relationships``:
the tagged thing is the source, the tag is the target. So a spec is no longer a
junction class and a foreign key — it is the kind's table and the kind that
names it in an edge, and every query below is one query against one table
whatever is being tagged.

Validation runs under the session-wide soft-delete filter
(``app.db.soft_delete_filter``): a trashed tag id is indistinguishable from a
nonexistent one and rejects with ``INVALID_TAG_IDS``. Reads join ``tags`` for
the same reason — an edge to a trashed tag is not an assignment anyone can see,
and every count and filter here agrees on that.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import (
    Table,
    and_,
    exists,
)
from sqlalchemy import (
    delete as sa_delete,
)
from sqlalchemy.sql import Select
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import SQLModel, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import TagMessages
from app.core.relationships import (
    Provenance,
    RelationshipType,
    node_id,
    node_of,
)
from app.core.search import SearchEntityType
from app.core.tool_set import BUILTIN_TOOLS, KEPT_TOOL_SETS, ToolSet
from app.core.tools import KINDS, TAGGABLE_EXTRAS, Tool
from app.db.base import MODELS_BY_TABLE
from app.db.guild_standing import ActorContext
from app.db.query import ids_in
from app.models.platform.user import User
from app.models.tenant.relationship import EntityRelationship
from app.models.tenant.tag import Tag
from app.schemas.tenant.tag import TagUpdate, tag_summaries
from app.services.tenant.lifecycle_tree import set_columns
from app.services.tenant.names import ensure_name_free

__all__ = [
    "EXTRA_TAG_LINKS",
    "TAG_LINKS",
    "TOOL_TAG_LINKS",
    "TagLinkSpec",
    "active_tag_ids",
    "annotate_tags",
    "bulk_edit_tags",
    "copy_entity_tags",
    "first_tag_name",
    "replace_entity_tags",
    "set_entity_tags",
    "spec_for",
    "tag_counts_for",
    "tag_edge",
    "tag_links",
    "tag_summaries",
    "tagged_entity_ids",
    "tags_of",
    "untagged_clause",
    "validate_guild_tag_ids",
]

#: The one relation every function here reads and writes.
_TAGGED = RelationshipType.tagged_with


@dataclass(frozen=True)
class TagLinkSpec:
    """How one taggable kind binds to tags.

    Three facts, and everything else derives: the kind's table, the kind an
    edge names it by, and that kind's code, which addresses its rows in an
    edge. There is no junction to declare because there is no junction — a
    tag assignment is a ``tagged_with`` edge like any other, and what varies
    between a project's tags and a task's is one string.
    """

    table: Table
    kind: str
    code: int

    @property
    def entity(self) -> type[SQLModel]:
        """The model of a built-in kind's table."""
        return MODELS_BY_TABLE[self.table.name]

    def node_of(self, entity_id: int) -> int:
        return node_of(self.code, entity_id)


@lru_cache(KEPT_TOOL_SETS)
def tag_links(tools: ToolSet) -> dict[str, TagLinkSpec]:
    """Every taggable kind of a community with ``tools``, by the name the
    bulk endpoint's ``target_type`` takes: every tool, the content-level
    extras (sub-resources of a built-in tool that also carry tags), and every
    kind inside a tool plug-in's tool."""
    tables = tools.kind_tables
    kinds = (
        *(tool.kind for tool in tools),
        *TAGGABLE_EXTRAS,
        *(child.value for tool in tools.installed for child in tool.children),
    )
    return {
        kind: TagLinkSpec(tools.tables[tables[kind]], kind, tools.kind_codes[kind])
        for kind in kinds
    }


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
    """The spec for an entity or its model. Raises for an untaggable type."""
    model = entity if isinstance(entity, type) else type(entity)
    try:
        return _SPEC_BY_MODEL[model]
    except KeyError:  # pragma: no cover - a programming error, not a request
        raise KeyError(f"{model.__name__} carries no tags") from None


# ---------------------------------------------------------------------------
# The edge, as a query
# ---------------------------------------------------------------------------


def _live_tag_edge(spec: TagLinkSpec) -> list[Any]:
    """What makes a row one of this kind's live tag assignments."""
    return [
        EntityRelationship.relationship_type == _TAGGED.value,
        EntityRelationship.source_type == spec.kind,
        EntityRelationship.target_type == SearchEntityType.tag.value,
        EntityRelationship.removed_at.is_(None),  # type: ignore[union-attr]
    ]


def _live_tag_edges_of(spec: TagLinkSpec, entity_id: ColumnElement[int]) -> list[Any]:
    """The live tag assignments of the row ``entity_id`` names in an outer query.

    Matched on ``source_id`` itself, a plain comparison of two ids that
    Postgres looks up in ``ix_relationships_source``, so only this row's own
    edges are read. A node id built from the outer column (``base + id``) is
    arithmetic it cannot look up, and it then reads every tag edge in the
    community for each outer row.
    """
    return [EntityRelationship.source_id == entity_id, *_live_tag_edge(spec)]


def tagged_entity_ids(
    spec: TagLinkSpec, tag_ids: Sequence[int], *, guild_id: int | None = None
) -> Select:
    """Ids of this kind carrying any of ``tag_ids``.

    Driven from the tag end, which is the indexed one for this direction, and
    joined to ``tags`` so a trashed tag matches nothing. ``guild_id`` adds the
    guild leg where the caller has one — a second answer to a question the
    schema boundary already answers, kept because a filter takes its ids from
    the request.
    """
    conditions = [
        ids_in(
            EntityRelationship.target_node,
            [node_id(SearchEntityType.tag, tag_id) for tag_id in tag_ids],
        ),
        *_live_tag_edge(spec),
    ]
    return (
        select(EntityRelationship.source_id)
        .join(Tag, Tag.id == EntityRelationship.target_id)
        .where(*conditions)
        .distinct()
    )


def untagged_clause(
    spec: TagLinkSpec, entity_id: ColumnElement[int]
) -> ColumnElement[bool]:
    """True for a row of this kind carrying no live tag.

    Correlated on the id column the caller hands in — the entity table itself in
    a list filter, a subquery's column in a counts query — so one definition
    serves both and they cannot disagree about what "untagged" means.
    """
    return ~exists(
        select(EntityRelationship.id)
        .join(Tag, Tag.id == EntityRelationship.target_id)
        .where(*_live_tag_edges_of(spec, entity_id))
    )


def tag_counts_for(spec: TagLinkSpec, entity_ids: Select) -> Select:
    """``(tag_id, count)`` over the rows of this kind that ``entity_ids`` names."""
    return (
        select(EntityRelationship.target_id, func.count(EntityRelationship.source_id))
        .join(Tag, Tag.id == EntityRelationship.target_id)
        .where(
            EntityRelationship.source_id.in_(entity_ids),
            *_live_tag_edge(spec),
        )
        .group_by(EntityRelationship.target_id)
    )


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


async def tags_for(
    session: AsyncSession, spec: TagLinkSpec, entity_ids: Sequence[int]
) -> dict[int, list[Tag]]:
    """Live tags of many entities of one kind, in two queries whatever the page.

    One seek on the edge table's source index for the pairs, one ``IN`` for the
    tags themselves — flat in the number of entities, because this is what every
    list page goes through.
    """
    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}
    nodes = {spec.node_of(entity_id): entity_id for entity_id in ids}
    rows = (
        await session.exec(
            select(EntityRelationship.source_node, EntityRelationship.target_id).where(
                ids_in(EntityRelationship.source_node, nodes),
                *_live_tag_edge(spec),
            )
        )
    ).all()
    grouped = await tags_of(session, [(nodes[node], tag_id) for node, tag_id in rows])
    return {entity_id: grouped.get(entity_id, []) for entity_id in ids}


async def tags_of(
    session: AsyncSession, pairs: Sequence[tuple[int, int]]
) -> dict[int, list[Tag]]:
    """The tags ``(entity id, tag id)`` pairs name, by entity, in one query.

    A tag the reader cannot see — trashed, and so filtered by the session-wide
    rule — is not an assignment, exactly as the junction era decided by joining
    tags on every read.
    """
    if not pairs:
        return {}
    found = (
        await session.exec(
            select(Tag).where(ids_in(Tag.id, {tag_id for _, tag_id in pairs}))
        )
    ).all()
    by_id = {tag.id: tag for tag in found}
    grouped: dict[int, list[Tag]] = {}
    for entity_id, tag_id in pairs:
        if (tag := by_id.get(tag_id)) is not None:
            grouped.setdefault(entity_id, []).append(tag)
    return grouped


async def annotate_tags(session: AsyncSession, entities: Iterable[SQLModel]) -> None:
    """Set ``.tags`` on every entity — the single serialization path.

    The kind comes from the entities themselves, so a caller never states twice
    what it is already holding. Entities whose Read schema uses
    ``from_attributes`` pick the annotation up directly.
    """
    rows = [entity for entity in entities if entity is not None]
    if not rows:
        return
    spec = spec_for(rows[0])
    grouped = await tags_for(session, spec, [row.id for row in rows])
    for row in rows:
        object.__setattr__(row, "tags", tag_summaries(grouped.get(row.id, [])))


async def active_tag_ids(
    session: AsyncSession, spec: TagLinkSpec, entity_id: int
) -> list[int]:
    """Tag ids assigned to the entity whose tag is still active."""
    grouped = await tags_for(session, spec, [entity_id])
    return [tag.id for tag in grouped.get(entity_id, []) if tag.id is not None]


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


async def validate_guild_tag_ids(
    session: AsyncSession, guild_id: int, tag_ids: Sequence[int]
) -> list[int]:
    """Dedup (order-preserving) and require every id to be an active tag of
    this guild; raises 400 ``INVALID_TAG_IDS`` otherwise."""
    unique = list(dict.fromkeys(tag_ids))
    if not unique:
        return []
    result = await session.exec(select(Tag.id).where(ids_in(Tag.id, unique)))
    if len(set(result.all())) != len(unique):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=TagMessages.INVALID_TAG_IDS,
        )
    return unique


def _new_edge(spec: TagLinkSpec, entity_id: int, tag_id: int) -> EntityRelationship:
    """One assignment. ``tagged_with`` is directional — a tag is a label, so the
    edge describes the thing carrying it — which is why the tagged entity is
    always the source and no ordering question arises."""
    return EntityRelationship(
        source_type=spec.kind,
        source_id=entity_id,
        relationship_type=_TAGGED.value,
        target_type=SearchEntityType.tag.value,
        target_id=tag_id,
        provenance=Provenance.manual.value,
        created_at=datetime.now(UTC),
    )


def first_tag_name(spec: TagLinkSpec, entity_id: ColumnElement[int]) -> Any:
    """The name of the entity's first live tag, alphabetically and ignoring
    case, or NULL for one with none: what a list orders by when sorted by tag."""
    return (
        select(func.min(func.lower(Tag.name)))
        .select_from(EntityRelationship)
        .join(Tag, Tag.id == EntityRelationship.target_id)
        .where(*_live_tag_edges_of(spec, entity_id))
        .scalar_subquery()
    )


def tag_edge(spec: TagLinkSpec, entity_id: int, tag_id: int) -> EntityRelationship:
    """One assignment, for a caller adding it to the session itself.

    What an import does: the entity is new, so there is nothing to deduplicate
    against and the round-trip a replace would pay for buys nothing.
    """
    return _new_edge(spec, entity_id, tag_id)


def _drop(spec: TagLinkSpec, entity_ids: Sequence[int], tag_ids: Sequence[int] | None):
    """DELETE for assignments of these entities, optionally narrowed to tags.

    A replace or a bulk remove is the UI restating a set, not a person pointing
    at one link and taking it back, so these rows go rather than tombstone —
    reading every dropped assignment as a considered negative would bury the
    signal a tombstone exists to keep.
    """
    conditions = [
        ids_in(EntityRelationship.source_node, [spec.node_of(i) for i in entity_ids]),
        *_live_tag_edge(spec),
    ]
    if tag_ids is not None:
        conditions.append(
            ids_in(
                EntityRelationship.target_node,
                [node_id(SearchEntityType.tag, tag_id) for tag_id in tag_ids],
            )
        )
    return sa_delete(EntityRelationship).where(and_(*conditions))


async def replace_entity_tags(
    session: AsyncSession, spec: TagLinkSpec, entity_id: int, tag_ids: Sequence[int]
) -> None:
    """Replace the entity's assignments with ``tag_ids`` (already validated
    + deduped). Does not commit."""
    await session.exec(_drop(spec, [entity_id], None))
    for tag_id in tag_ids:
        session.add(_new_edge(spec, entity_id, tag_id))


async def set_entity_tags(
    session: AsyncSession,
    spec: TagLinkSpec,
    *,
    guild_id: int,
    entity_id: int,
    tag_ids: Sequence[int],
) -> list[int]:
    """Validate then replace — the whole single-entity write in one call.
    Returns the deduped ids. Does not commit."""
    unique = await validate_guild_tag_ids(session, guild_id, tag_ids)
    await replace_entity_tags(session, spec, entity_id, unique)
    return unique


async def copy_entity_tags(
    session: AsyncSession, spec: TagLinkSpec, copies: Mapping[int, int]
) -> None:
    """Copy assignments from each source entity to its copy
    (``{source_id: target_id}``), dropping any whose tag has been trashed. Two
    queries however many entities are copied. Does not commit."""
    grouped = await tags_for(session, spec, list(copies))
    session.add_all(
        _new_edge(spec, copies[source_id], tag.id)
        for source_id, tags in grouped.items()
        for tag in tags
        if tag.id is not None
    )


async def bulk_edit_tags(
    session: AsyncSession,
    spec: TagLinkSpec,
    *,
    entity_ids: Sequence[int],
    add_tag_ids: Sequence[int],
    remove_tag_ids: Sequence[int],
) -> None:
    """Set-based add/remove across many entities in the current transaction.

    The caller authorizes every entity and validates ``add_tag_ids`` first.
    Adds are idempotent (existing assignments are skipped); removes are a single
    DELETE. Also bumps each entity's ``updated_at`` when its table has one.
    Does not commit.
    """
    if not entity_ids:
        return
    if remove_tag_ids:
        await session.exec(_drop(spec, entity_ids, remove_tag_ids))
    if add_tag_ids:
        existing = await session.exec(
            select(EntityRelationship.source_id, EntityRelationship.target_id).where(
                ids_in(
                    EntityRelationship.source_node,
                    [spec.node_of(i) for i in entity_ids],
                ),
                ids_in(
                    EntityRelationship.target_node,
                    [node_id(SearchEntityType.tag, t) for t in add_tag_ids],
                ),
                *_live_tag_edge(spec),
            )
        )
        have = set(existing.all())
        session.add_all(
            [
                _new_edge(spec, entity_id, tag_id)
                for entity_id in entity_ids
                for tag_id in add_tag_ids
                if (entity_id, tag_id) not in have
            ]
        )
    if "updated_at" in spec.table.c:
        await set_columns(
            session, spec.table, entity_ids, {"updated_at": datetime.now(UTC)}
        )


async def get_tag(session: AsyncSession, tag_id: int) -> Tag:
    """The community's tag ``tag_id``, or not found."""
    tag = (await session.exec(select(Tag).where(Tag.id == tag_id))).one_or_none()
    if tag is None:
        raise KINDS["tag"].not_found()
    return tag


async def update_tag(
    session: AsyncSession,
    tag: Tag,
    changes: TagUpdate,
    *,
    user: User | None,
    context: ActorContext,
) -> Tag:
    """Write ``changes`` to ``tag``, its name or color, which the caller
    commits. Its name stays the community's alone."""
    update_data = changes.model_dump(exclude_unset=True)
    if "name" in update_data and update_data["name"] is not None:
        await ensure_name_free(
            session,
            Tag.name,
            update_data["name"],
            Tag.id != tag.id,
            detail=TagMessages.NAME_ALREADY_EXISTS,
        )
        tag.name = update_data["name"].strip()

    if "color" in update_data and update_data["color"] is not None:
        tag.color = update_data["color"]

    tag.updated_at = datetime.now(UTC)
    session.add(tag)
    return tag
