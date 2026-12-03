"""What a backup carries about its items beyond their envelopes.

An envelope is an item's content, written so it reads the same wherever it is
imported. Three things about the item are not content, and a backup carries
them beside the envelopes, keyed by each item's ref (``project:5``,
``wiki_page:12``, ``comment:40``), for the import to put back on whatever the
ref became:

* **its sharing** — who held it, who could write it and who could read it,
  by handle, by initiative role name, as everyone in the initiative, or as a
  plug-in by its listing (``sharing.json``). Like the roster in
  ``structure.json`` it is the access structure the content sat inside,
  which no envelope carries;
* **its history** — who wrote it and when, when it was last changed or went
  up, whether it was archived, and whether its thread was open
  (``activity.json``);
* **what was said and done about it** — the comments on it (a task's ride in
  its project's envelope already), the reactions to it and to its comments,
  and the edges between it and the other items of the archive, from the end
  each one is stored at (``activity.json``).

People are named by handle, as everywhere in an archive, and their handles are
handed back so the manifest's people list asks about them.

A scope's sharing and activity can outgrow what an import reads from one JSON
member (``import_limits.IMPORT_MAX_ENVELOPE_BYTES``): an initiative with years
of comments says more than any one of its envelopes. So each is written in
parts (``bounded_parts``), each well under that, ``activity.json`` then
``activity-2.json`` and on, every part the same entry type. An import applies
them in turn, and nothing in one part needs another: a reply whose comment
came in an earlier part finds it through the job's ref map, and a reaction
whose comment comes later waits for the end of the job.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import or_
from sqlalchemy import select as sa_select
from sqlalchemy.orm import aliased
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.relationships import node_of
from app.core.user_display import handle_of
from app.db.query import ids_in
from app.db.session import routed_tools
from app.services.import_engine.limits import IMPORT_MAX_ENVELOPE_BYTES

#: The columns an item's history is read from, where its table has them.
HISTORY_COLUMNS = ("created_at", "updated_at", "published_at", "archived_at")

#: The most one part of a scope's sharing or activity is written to hold:
#: half what an import reads from one JSON member, which leaves room for the
#: indentation the part is written with at its depth and for its own keys.
PART_BUDGET_BYTES = IMPORT_MAX_ENVELOPE_BYTES // 2

#: The lists of one item's activity that may go on in the next part when the
#: item alone outgrows one: its comments, oldest first, then its reactions.
SPLITTABLE = ("comments", "reactions")


def _size(value: Any) -> int:
    """``value``'s bytes as the export writes JSON (``local_backend``)."""
    return len(
        json.dumps(value, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    )


def bounded_parts(
    items: Mapping[str, Any],
    edges: Iterable[Any] = (),
    *,
    budget: int | None = None,
    splittable: Iterable[str] = SPLITTABLE,
) -> list[tuple[dict[str, Any], list[Any]]]:
    """``items`` (by ref) and then ``edges``, packed in order into parts of
    at most ``budget`` bytes each. An item that outgrows a part alone goes on
    across the next ones by its ``splittable`` lists, its other keys in its
    first part; only a single list element bigger than ``budget`` makes a
    part bigger than it. Always at least one part where there is anything."""
    limit = PART_BUDGET_BYTES if budget is None else budget
    lists = tuple(splittable)
    parts: list[tuple[dict[str, Any], list[Any]]] = []
    held: dict[str, Any] = {}
    held_edges: list[Any] = []
    used = 0

    def close() -> None:
        nonlocal held, held_edges, used
        if held or held_edges:
            parts.append((held, held_edges))
        held, held_edges, used = {}, [], 0

    for ref, entry in items.items():
        size = _size({ref: entry})
        if size <= limit or not isinstance(entry, dict):
            if used + size > limit:
                close()
            held[ref] = entry
            used += size
            continue
        # Too big for a part of its own: its lists go on across parts, in
        # order, each part starting afresh.
        close()
        piece = {key: value for key, value in entry.items() if key not in lists}
        piece_size = _size({ref: piece})
        for key in lists:
            for element in entry.get(key) or []:
                element_size = _size(element)
                if piece_size + element_size > limit and any(
                    piece.get(name) for name in lists
                ):
                    held[ref] = piece
                    close()
                    piece, piece_size = {}, _size({ref: {}})
                piece.setdefault(key, []).append(element)
                piece_size += element_size
        held[ref] = piece
        used = piece_size
    for edge in edges:
        size = _size(edge)
        if used + size > limit:
            close()
        held_edges.append(edge)
        used += size
    close()
    return parts


#: The kinds a reaction may be on (``app.core.reactions``), by their refs'.
_REACTION_KINDS = ("post", "comment")


def ref_of(kind: str, entity_id: int) -> str:
    return f"{kind}:{entity_id}"


def parse(ref: Any) -> tuple[str, int] | None:
    """``(kind, id)`` of a ref an envelope wrote, or ``None``."""
    if not isinstance(ref, str):
        return None
    kind, separator, raw = ref.rpartition(":")
    if not separator or not kind or not raw.isascii() or not raw.isdigit():
        return None
    return kind, int(raw)


def collect_refs(data: Any, refs: dict[str, set[int]], comments: set[int]) -> None:
    """Note every item an envelope names by ``external_ref`` — a task, an
    event, a page, a tool plug-in's row or item — and every comment, in
    ``refs`` by kind and in ``comments``."""
    if isinstance(data, dict):
        found = parse(data.get("external_ref"))
        if found is not None:
            kind, entity_id = found
            if kind == "comment":
                comments.add(entity_id)
            else:
                refs.setdefault(kind, set()).add(entity_id)
        for value in data.values():
            collect_refs(value, refs, comments)
    elif isinstance(data, list):
        for value in data:
            collect_refs(value, refs, comments)


async def sharing_record(
    session: AsyncSession,
    refs: Mapping[str, Iterable[int]],
    *,
    handles: Mapping[int, str],
) -> dict[str, list[dict[str, Any]]]:
    """Each shared item's grants, by its ref: ``level`` and one grantee — a
    person's ``handle``, an initiative role's ``role`` name, ``all_members``,
    or a plug-in's ``plugin`` listing. A person nobody here can name (they
    left the community) is left out, which leaves the item narrower, never
    wider."""
    from app.models.tenant.guild_plugin import GuildPlugin
    from app.models.tenant.initiative import InitiativeRoleModel
    from app.models.tenant.resource_grant import ResourceGrant

    tools = routed_tools(session)
    record: dict[str, list[dict[str, Any]]] = {}
    role = aliased(InitiativeRoleModel)
    for kind, ids in refs.items():
        ids = sorted(ids)
        if kind not in tools.by_kind or not ids:
            continue
        rows = await session.exec(
            select(ResourceGrant, role.name, GuildPlugin.listing_uid)
            .outerjoin(role, col(role.id) == ResourceGrant.role_id)
            .outerjoin(
                GuildPlugin, col(GuildPlugin.id) == ResourceGrant.plugin_install_id
            )
            .where(
                ResourceGrant.resource_type == kind,
                ids_in(col(ResourceGrant.resource_id), ids),
            )
            .order_by(col(ResourceGrant.resource_id), col(ResourceGrant.id))
        )
        for grant, role_name, listing in rows.all():
            level = getattr(grant.level, "value", grant.level)
            if grant.all_initiative_members:
                grantee: dict[str, Any] = {"all_members": True}
            elif grant.user_id is not None:
                if grant.user_id not in handles:
                    continue
                grantee = {"handle": handles[grant.user_id]}
            elif grant.role_id is not None and role_name:
                grantee = {"role": role_name}
            elif grant.plugin_install_id is not None and listing:
                grantee = {"plugin": listing}
            else:
                continue
            record.setdefault(ref_of(kind, grant.resource_id), []).append(
                {"level": level, **grantee}
            )
    return record


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


async def history_record(
    session: AsyncSession,
    refs: Mapping[str, Iterable[int]],
    *,
    profiles: Mapping[int, Any],
) -> dict[str, dict[str, Any]]:
    """Each item's history, by its ref: its author by handle and name, the
    dates its table keeps, and its thread switch where it is off."""
    tools = routed_tools(session)
    record: dict[str, dict[str, Any]] = {}
    for kind, ids in refs.items():
        ids = sorted(ids)
        name = tools.kind_tables.get(kind)
        table = tools.tables.get(name) if name is not None else None
        if table is None or not ids:
            continue
        columns = [
            table.c[column]
            for column in (
                "created_by",
                "created_by_kind",
                *HISTORY_COLUMNS,
                "comments_enabled",
            )
            if column in table.c
        ]
        if not columns:
            continue
        rows = await session.exec(
            sa_select(table.c.id, *columns).where(ids_in(table.c.id, ids))
        )
        for row in rows.all():
            values = row._mapping
            entry: dict[str, Any] = {}
            author = values.get("created_by")
            kind_of_author = getattr(
                values.get("created_by_kind"), "value", values.get("created_by_kind")
            )
            if author in profiles and kind_of_author in (None, "member"):
                entry["author_handle"] = handle_of(profiles[author])
                # The name they set, where they set one: the handle says the
                # rest.
                if name := getattr(profiles[author], "display_name", None):
                    entry["author_name"] = name
            for column in HISTORY_COLUMNS:
                if values.get(column) is not None:
                    entry[column] = _iso(values[column])
            if values.get("comments_enabled") is False:
                entry["comments_enabled"] = False
            if entry:
                record[ref_of(kind, values["id"])] = entry
    return record


async def comments_record(
    session: AsyncSession, refs: Mapping[str, Iterable[int]], *, skip: Iterable[str]
) -> tuple[dict[str, list[dict[str, Any]]], set[int]]:
    """What was said on each item that takes comments, by its ref, oldest
    first — but on the kinds in ``skip``, whose envelopes carry their own —
    and the ids of every comment written."""
    from app.services.tenant.project_export import portable_comments

    tools = routed_tools(session)
    commentable = set(tools.comment_targets) - set(skip)
    record: dict[str, list[dict[str, Any]]] = {}
    written: set[int] = set()
    for kind, ids in refs.items():
        if kind not in commentable:
            continue
        for entity_id, comments in (
            await portable_comments(session, kind, sorted(ids))
        ).items():
            record[ref_of(kind, entity_id)] = [
                comment.model_dump(mode="json", exclude_none=True)
                for comment in comments
            ]
            written.update(
                found[1]
                for comment in comments
                if (found := parse(comment.external_ref)) is not None
            )
    return record, written


async def reactions_record(
    session: AsyncSession,
    refs: Mapping[str, Iterable[int]],
    comment_ids: Iterable[int],
    *,
    handles: Mapping[int, str],
) -> dict[str, list[dict[str, Any]]]:
    """Who reacted to each post and comment, and with what, by its ref."""
    from app.models.tenant.reaction import Reaction

    targets = {
        "post": sorted(refs.get("post", ())),
        "comment": sorted(comment_ids),
    }
    legs = [
        (col(Reaction.target_type) == kind) & ids_in(col(Reaction.target_id), ids)
        for kind, ids in targets.items()
        if ids and kind in _REACTION_KINDS
    ]
    if not legs:
        return {}
    record: dict[str, list[dict[str, Any]]] = {}
    for reaction in await session.exec(
        select(Reaction).where(or_(*legs)).order_by(col(Reaction.id))
    ):
        handle = handles.get(reaction.created_by or 0)
        if handle is None:
            continue
        record.setdefault(ref_of(reaction.target_type, reaction.target_id), []).append(
            {
                "emoji": reaction.emoji,
                "handle": handle,
                "created_at": _iso(reaction.created_at),
            }
        )
    return record


async def relationships_record(
    session: AsyncSession, refs: Mapping[str, Iterable[int]]
) -> list[dict[str, str]]:
    """Every edge stored at one of these items, far end by its ref, except
    those an envelope already carries: a task's to a task or an event, and a
    tool plug-in's row's. A symmetric edge is stored at one end only, so each
    edge between two items of an archive is written once, by the end it is
    stored at; one whose far end did not come is counted on import."""
    from app.models.tenant.relationship import EntityRelationship
    from app.services.tenant.project_export import EXPORTED_LINK_TYPES

    tools = routed_tools(session)
    codes = tools.endpoint_codes
    nodes = [
        node_of(codes[kind], entity_id)
        for kind, ids in refs.items()
        if kind in codes
        for entity_id in ids
    ]
    if not nodes:
        return []

    def carried(source: str, target: str) -> bool:
        installed = tools.tool_of.get(source)
        return (source == "task" and target in ("task", "calendar_event")) or (
            installed is not None and installed.installed
        )

    edges: list[dict[str, str]] = []
    for edge in await session.exec(
        select(EntityRelationship)
        .where(
            ids_in(col(EntityRelationship.source_node), nodes),
            col(EntityRelationship.relationship_type).in_(
                [t.value for t in EXPORTED_LINK_TYPES]
            ),
            col(EntityRelationship.removed_at).is_(None),
        )
        .order_by(col(EntityRelationship.id))
    ):
        if edge.target_type not in codes or edge.target_type == "user":
            continue
        if carried(edge.source_type, edge.target_type):
            continue
        edges.append(
            {
                "source": ref_of(edge.source_type, edge.source_id),
                "type": getattr(
                    edge.relationship_type, "value", edge.relationship_type
                ),
                "target": ref_of(edge.target_type, edge.target_id),
            }
        )
    return edges
