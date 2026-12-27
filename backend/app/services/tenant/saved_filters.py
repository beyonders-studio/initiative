"""The filters a community keeps that name a property or a tag, and how they
follow it when a property is made a tag or deleted, or a tag is merged into
another.

A filter names a property or a tag by its id, and a condition on one that no
longer exists matches nothing (``properties.unknown_property_clause``), so a
view that kept one would show an empty list. When properties go, every
condition naming one is pointed at the tag it became or, for one deleted, left
out; when a tag is merged, at the tag it was merged into. The rest of each
filter stays as it was. A community keeps them in three places:

- the initiative's layouts: its lists' presets, and the fields its lists and
  pages show (``tool_layouts.repoint_layouts``);
- each person's views of the community's lists (``view_preferences``): the
  filters of every part of each;
- the task lists embedded in the initiative's documents: each
  ``reference-embed`` node's ``query.filters`` in its wiki pages, its Lexical
  files and its posts.

Every condition goes through ``tool_layouts.remapped_property_filters``, so
one is told and rewritten the same way wherever it is kept. Each of those
filters is all-of, so leaving a condition out leaves the others as they were;
a filter left with none asks nothing of a property, as one that never had any.

**Two passes.** In the transaction that promotes or deletes the properties, the
request rewrites what its policies let its person write: their own views, and
the layouts and documents they may change (a community's admin, all of them).
The rest is rewritten on the system engine once that transaction commits:
other people's views, and what the person could not change. It is routed into
the one community, so no other community's rows are in reach; it acts only on
properties it finds gone; and it only points a condition at the tag it
became or leaves it out, never adding one. Content the platform holds
is left as it is held. An installed plug-in reaches no layouts or views, and a
platform grantee is not a member, so for either the system pass does it all.

A person's own lists across communities (``user_view_preferences``: My Tasks,
their calendar) are not rewritten: they name no community, a property id is
the same number in each, so nothing here knows which one such a filter means,
and the system engine has no grant on that table.

**What is read.** Rows whose text names one of them
(``tool_layouts.naming_properties``, ``naming_tags``): the initiative's
layouts, the community's views, and the initiative's documents, or every
initiative's for a community tag. Nothing indexes a body by what it embeds, so
finding the embeds reads the initiative's own bodies, reached by its indexes,
and parses only those naming one; a document in another initiative showing
this one's tasks is not looked at.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import undefer
from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.file_types import FileType
from app.db import cohorts, gucs, post_commit
from app.db.query import ids_in
from app.db.request_context import SystemGuild
from app.db.session import (
    guild_context,
    raise_flag,
    routed_guild_id,
    set_rls_context,
)
from app.db.soft_delete_filter import select_including_deleted
from app.models.tenant.file import File
from app.models.tenant.post import Post
from app.models.tenant.tag import Tag
from app.models.tenant.tool_layout import ToolLayout
from app.models.tenant.view_preference import ViewPreference
from app.models.tenant.wiki import Wiki, WikiPage
from app.services.tenant import body_states, tool_layouts
from app.services.tenant.tool_layouts import (
    PROPERTIES,
    Followed,
    Remap,
    remapped_property_filters,
)

#: The editor node a task list is embedded in a document as.
EMBED_NODE = "reference-embed"

#: Where a property or a tag moves to, by its id: the id of the tag it now
#: is, or ``None`` where it is deleted.
Moves = Mapping[int, int | None]


@dataclass(frozen=True)
class _Bodies:
    """One kind of document: its rows, the column its body is in, and which
    of them are the initiative's."""

    model: type[Any]
    column: str
    of_initiative: Callable[[int], Any]
    #: Only these of its rows carry an editor body.
    only: tuple[Any, ...] = ()
    #: Its deferred columns, read with the body.
    deferred: tuple[Any, ...] = ()


_BODIES: tuple[_Bodies, ...] = (
    _Bodies(
        WikiPage,
        "content",
        lambda initiative_id: col(WikiPage.wiki_id).in_(
            select(Wiki.id).where(Wiki.initiative_id == initiative_id)
        ),
    ),
    _Bodies(
        File,
        "content",
        lambda initiative_id: File.initiative_id == initiative_id,
        only=(File.file_type == FileType.lexical,),
        deferred=(File.content, File.yjs_state),
    ),
    _Bodies(Post, "body", lambda initiative_id: Post.initiative_id == initiative_id),
)


def _moved_view(value: Any, remap: Remap) -> tuple[Any, int]:
    """A person's view of a list with each part's filters as ``remap`` has
    them, and how many parts changed."""
    parts = value.get("parts") if isinstance(value, dict) else None
    if not isinstance(parts, dict):
        return value, 0
    changed = 0
    moved: dict[str, Any] = {}
    for name, part in parts.items():
        filters = part.get("filters") if isinstance(part, dict) else None
        if isinstance(filters, dict):
            rewritten = remapped_property_filters(filters, remap)
            if rewritten != filters:
                changed += 1
                part = {**part, "filters": rewritten}
        moved[name] = part
    return ({**value, "parts": moved}, changed) if changed else (value, 0)


def _moved_body(node: Any, remap: Remap) -> tuple[Any, int]:
    """An editor body with each embedded task list's filters as ``remap`` has
    them, at any depth, and how many embeds changed."""
    if isinstance(node, list):
        changed = 0
        items: list[Any] = []
        for item in node:
            moved, count = _moved_body(item, remap)
            items.append(moved)
            changed += count
        return (items, changed) if changed else (node, 0)
    if not isinstance(node, dict):
        return node, 0
    changed = 0
    copy: dict[str, Any] = {}
    for key, value in node.items():
        moved, count = _moved_body(value, remap)
        copy[key] = moved
        changed += count
    query = copy.get("query")
    filters = query.get("filters") if isinstance(query, dict) else None
    if copy.get("type") == EMBED_NODE and isinstance(filters, dict):
        rewritten = remapped_property_filters(filters, remap)
        if rewritten != filters:
            copy["query"] = {**query, "filters": rewritten}
            changed += 1
    return (copy, changed) if changed else (node, 0)


def _presets_filtering(definition: Any, remap: Remap) -> int:
    """How many of a layout's presets filter on a property ``remap`` moves."""
    presets = definition.get("presets") if isinstance(definition, dict) else None
    return sum(
        1
        for preset in presets or ()
        if isinstance(preset, dict)
        and isinstance(filters := preset.get("filters"), dict)
        and remapped_property_filters(filters, remap) != filters
    )


async def _documents(
    session: AsyncSession,
    followed: Followed,
    initiative_id: int | None,
    moves: Moves,
    *,
    write: bool,
) -> int:
    """How many task lists embedded in the initiative's documents, or the
    community's for none, filter on one of what ``moves`` names; with
    ``write``, rewritten as it has them, and each collaborative body's stored
    state with them, which an open session merges in when it next saves.
    Trashed documents are among them, so one brought back shows what is left
    of its filters."""
    from app.services.tenant.collaboration import written_into

    remap = followed.remap(moves)
    found = 0
    for bodies in _BODIES:
        body = getattr(bodies.model, bodies.column)
        stmt = (
            select_including_deleted(bodies.model)
            .where(
                col(bodies.model.held_at).is_(None),
                *bodies.only,
                followed.naming(body, moves),
            )
            .options(*(undefer(column) for column in bodies.deferred))
        )
        if initiative_id is not None:
            stmt = stmt.where(bodies.of_initiative(initiative_id))
        rows = await session.exec(stmt.with_for_update() if write else stmt)
        for row in rows.all():
            rewritten, embeds = _moved_body(getattr(row, bodies.column), remap)
            found += embeds
            if not write or not embeds:
                continue
            setattr(row, bodies.column, rewritten)
            flag_modified(row, bodies.column)
            if hasattr(row, "yjs_state"):
                row.yjs_state = await written_into(
                    body_states.LEXICAL, row.yjs_state, rewritten
                )
            session.add(row)
    if write:
        await session.flush()
    return found


async def _views(
    session: AsyncSession, followed: Followed, moves: Moves, *, write: bool
) -> int:
    """How many of the community's views in ``session``'s reach filter on
    one of what ``moves`` names; with ``write``, rewritten as it has them."""
    remap = followed.remap(moves)
    stmt = select(ViewPreference).where(followed.naming(ViewPreference.value, moves))
    rows = await session.exec(stmt.with_for_update() if write else stmt)
    found = 0
    now = datetime.now(UTC)
    for row in rows.all():
        value, parts = _moved_view(row.value, remap)
        if not parts:
            continue
        found += 1
        if write:
            row.value = value
            row.updated_at = now
            flag_modified(row, "value")
            session.add(row)
    if write:
        await session.flush()
    return found


async def _rewrite(
    session: AsyncSession, followed: Followed, initiative_id: int | None, moves: Moves
) -> None:
    """Every saved filter in ``session``'s reach naming one of what ``moves``
    names, as it has them."""
    await tool_layouts.repoint_layouts(session, followed, initiative_id, moves)
    await _views(session, followed, moves, write=True)
    await _documents(session, followed, initiative_id, moves, write=True)


async def follow(
    session: AsyncSession,
    initiative_id: int | None,
    moves: Moves,
    followed: Followed = PROPERTIES,
) -> None:
    """Point every saved filter naming one of these properties of the
    initiative, or with ``tool_layouts.TAGS`` these tags of the initiative or
    of the community for none, at the tag each now is, or leave the condition
    out where it was deleted: called in the transaction that promotes,
    merges or deletes them, once every check is behind it. What its person
    may write is rewritten here; the rest once it commits
    (:func:`_rewrite_the_rest`), which the caller waits for with
    ``post_commit.settle`` before it answers.

    A filter on an archived or trashed list or document is rewritten too, so
    one brought back shows what is left of it: the ground moving under frozen
    content, as retiring a status column does (``gucs.RESTRUCTURING``)."""
    if not moves:
        return
    guild_id = routed_guild_id(session)
    if guild_id is None:
        return
    await raise_flag(session, gucs.RESTRUCTURING)
    person = guild_context(session)
    if person is not None and not person.is_pam:
        await _rewrite(session, followed, initiative_id, moves)
    rest = post_commit.after_commit(session, _TheRest(guild_id), key=_TheRest)
    rest.add((followed, initiative_id), moves)


#: What moved and where its filters are kept: properties or tags, of an
#: initiative or, for ``None``, of the community.
_Place = tuple[Followed, int | None]


@dataclass
class _TheRest:
    """What one transaction moved, by what it is and where, rewritten
    together on the system engine once it commits."""

    guild_id: int
    moves: dict[_Place, dict[int, int | None]] = field(default_factory=dict)

    def add(self, place: _Place, moves: Moves) -> None:
        self.moves.setdefault(place, {}).update(moves)

    def join(self, other: _TheRest) -> None:
        for place, moves in other.moves.items():
            self.add(place, moves)

    def __call__(self) -> Any:
        return _rewrite_the_rest(self)


async def _gone(
    session: AsyncSession, followed: Followed, moves: Moves
) -> dict[int, int | None]:
    """Of ``moves``, the ones that no longer exist, each to the tag it now is
    where that still does, and to nothing where it does not."""
    present = set(
        (
            await session.exec(
                select(followed.model.id).where(ids_in(followed.model.id, moves))
            )
        ).all()
    )
    tagged = {to for to in moves.values() if to is not None}
    tags = (
        set(
            (
                await session.exec(select(Tag.id).where(ids_in(col(Tag.id), tagged)))
            ).all()
        )
        if tagged
        else set()
    )
    return {
        moved: to if to in tags else None
        for moved, to in moves.items()
        if moved not in present
    }


async def _rewrite_the_rest(rest: _TheRest) -> None:
    """The saved filters the request could not write, on a system session
    routed into its community, for the properties and tags that are gone."""
    async with cohorts.system_session(rest.guild_id) as system:
        await set_rls_context(system, SystemGuild(rest.guild_id))
        await raise_flag(system, gucs.RESTRUCTURING)
        for (followed, initiative_id), moves in rest.moves.items():
            gone = await _gone(system, followed, moves)
            if gone:
                await _rewrite(system, followed, initiative_id, gone)
        await system.commit()


async def count_filtering(
    session: AsyncSession, initiative_id: int, ids: Collection[int]
) -> int:
    """How many saved views filter on one of these properties of the
    initiative: each preset of its lists, each task list embedded in one of
    its documents the reader can open, and each view anybody in the community
    keeps of one of its lists. Other people's views are counted on the system
    engine and only counted: nothing of them, not their names, is read out."""
    moves: Moves = dict.fromkeys(ids)
    remap = PROPERTIES.remap(moves)
    layouts = await session.exec(
        select(ToolLayout.definition).where(
            ToolLayout.initiative_id == initiative_id,
            PROPERTIES.naming(ToolLayout.definition, moves),
        )
    )
    presets = sum(_presets_filtering(definition, remap) for definition in layouts)
    embeds = await _documents(session, PROPERTIES, initiative_id, moves, write=False)
    return presets + embeds + await _counted_views(session, moves)


async def _counted_views(session: AsyncSession, moves: Moves) -> int:
    """:func:`_views` counted for everybody in the session's community, read
    on a system session routed into it alone and kept to a number."""
    guild_id = routed_guild_id(session)
    if guild_id is None:
        return 0
    async with cohorts.system_session(guild_id) as system:
        await set_rls_context(system, SystemGuild(guild_id, read_only=True))
        counted = await _views(system, PROPERTIES, moves, write=False)
        await system.rollback()
    return counted
