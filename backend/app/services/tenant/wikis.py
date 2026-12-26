"""Wiki pages: the spine, and the slugs that address it.

A wiki's pages form a tree. That tree is two columns — ``parent_page_id`` and
``position`` — and this module owns every operation that has to keep them
coherent: naming a page, filing it, moving it, and reading the tree back.

Two kinds of thing sit in that tree: the pages written in the wiki, and what
is borrowed into it, a file or a page of another wiki that is ``part_of`` this
one. A borrowed file or page keeps its own address and its
own owner, so the wiki cannot write its place onto it — it records where it
put it instead, in ``Wiki.file_positions``: which page it is filed under,
and where among what else is filed there. Both are facts about this wiki, not
about the file, which may sit somewhere else entirely in another wiki. A
borrowed row is filed under a page but never holds anything itself: a page's
sub-pages stay in its own wiki.
:func:`load_list` is the one place pages and files are read as a single
order, and :func:`place_in_list` is the one place that order is rewritten.

A third structure, the headings inside a page, is content rather than filing
and lives in the body.

What is deliberately NOT here: anything a page connects to. A page ``part_of``
a task, a page ``related_to`` another wiki's page, and the ``references`` edges
read out of ``[[ ]]`` links in a body are all rows in ``relationships``,
handled by the services that already own that table. The order is navigation;
the edges are meaning, and they are kept apart on purpose.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from functools import partial
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import cast, func, or_
from sqlalchemy.dialects.postgresql import JSONPATH
from sqlalchemy.orm import defer, selectinload, undefer
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import CommonMessages, WikiMessages
from app.core.search import SearchEntityType
from app.core.tools import KINDS
from app.db import post_commit
from app.db.guild_standing import ActorContext
from app.db.query import ids_in
from app.models.platform.user import User
from app.models.tenant.wiki import Wiki, WikiPage, WikiPageOrder
from app.schemas.tenant.wiki import WikiPageUpdate, WikiUpdate
from app.services.permissions import with_tool
from app.services.tenant import attachments as attachments_service
from app.services.tenant import body_states, content_references
from app.services.tenant import comments as comments_service
from app.services.tenant import metadata as metadata_service
from app.services.tenant import tags as tags_service
from app.services.tenant.collaboration import (
    collaboration_manager,
    content_version,
    keep_after_commit,
    saved_state,
)
from app.services.tenant.names import slugify, unique_slug
from app.services.tenant.relationships import Endpoint


def list_loader_options() -> list:
    """Eager-load what a wiki *list* row needs: its sharing, the level the
    request holds on it, and the page it opens on."""
    return [
        selectinload(Wiki.grants),
        selectinload(Wiki.initiative),
        undefer(Wiki.actions),
        undefer(Wiki.folder_id),
        selectinload(Wiki.home_page),
    ]


async def get_wiki(
    session: AsyncSession,
    wiki_id: int,
    *,
    populate_existing: bool = False,
) -> Wiki | None:
    """Fetch a wiki as a list row carries it: what authorizing it and the
    grant flow read. RLS scopes the row to the request's guild."""
    statement = (
        select(Wiki)
        .where(Wiki.id == wiki_id)
        .options(*list_loader_options())
        .execution_options(populate_existing=populate_existing)
    )
    return (await session.exec(statement)).one_or_none()


async def get_wiki_hydrated(
    session: AsyncSession,
    wiki_id: int,
    *,
    populate_existing: bool = False,
) -> Wiki | None:
    """:func:`get_wiki` plus what a serialized ``WikiRead`` carries beyond its
    columns: its tags, properties and comment count."""
    wiki = await get_wiki(session, wiki_id, populate_existing=populate_existing)
    if wiki is not None:
        await tags_service.annotate_tags(session, [wiki])
        await metadata_service.annotate_properties(session, [wiki])
        await comments_service.annotate_comment_counts(session, [wiki], kind="wiki")
    return wiki


async def get_page(
    session: AsyncSession,
    page_id: int,
    *,
    wiki_id: int | None = None,
    populate_existing: bool = False,
) -> WikiPage | None:
    """One page, with its wiki as authorizing it reads it. ``wiki_id`` makes a
    page of another wiki read as missing rather than as somebody else's."""
    statement = (
        select(WikiPage)
        .where(WikiPage.id == page_id)
        .options(
            selectinload(WikiPage.author),
            with_tool(WikiPage.wiki),
        )
    )
    if wiki_id is not None:
        statement = statement.where(WikiPage.wiki_id == wiki_id)
    statement = statement.execution_options(populate_existing=populate_existing)
    return (await session.exec(statement)).one_or_none()


async def unique_page_slug(
    session: AsyncSession,
    wiki_id: int,
    title: str,
    *,
    exclude_page_id: int | None = None,
) -> str:
    """A slug free among this wiki's live pages, suffixing ``-2``, ``-3``, ….

    ``exclude_page_id`` is the page being renamed, which must not collide with
    itself. Trashed pages hold no slug — the session filter hides them — so a
    page can take the name of one that was thrown away, and restoring that one
    is where the conflict surfaces.
    """
    statement = select(WikiPage.slug).where(WikiPage.wiki_id == wiki_id)
    if exclude_page_id is not None:
        statement = statement.where(WikiPage.id != exclude_page_id)
    taken = set((await session.exec(statement)).all())
    return unique_slug(slugify(title, fallback="page"), taken)


async def next_position(
    session: AsyncSession, wiki: Wiki, parent_page_id: int | None = None
) -> int:
    """Where a new page lands: after the last thing filed beside it.

    Positions are sparse and never renumbered on insert, so this is a read of
    the current maximum rather than a count. At the top level it reads the
    files' places too, because they are filed there and a new page goes
    after them.
    """
    statement = select(WikiPage.position).where(WikiPage.wiki_id == wiki.id)
    statement = (
        statement.where(WikiPage.parent_page_id.is_(None))
        if parent_page_id is None
        else statement.where(WikiPage.parent_page_id == parent_page_id)
    )
    positions = list((await session.exec(statement)).all())
    for spot in (wiki.file_positions or {}).values():
        position, parent = _read_placement(spot)
        if parent == parent_page_id and position != UNPLACED:
            positions.append(position)
    return (max(positions) + 1) if positions else 0


#: How each ordering sorts pages. ``manual`` reads the spine somebody
#: dragged; the others ignore it, which is the point — nobody hand-orders two
#: hundred entries, and a decisions log wants the newest at the top.
_ORDERINGS = {
    WikiPageOrder.manual: lambda: (WikiPage.position, WikiPage.id),
    WikiPageOrder.title: lambda: (func.lower(WikiPage.title), WikiPage.id),
    WikiPageOrder.recently_updated: lambda: (
        WikiPage.updated_at.desc(),
        WikiPage.id.desc(),
    ),
}


async def load_pages(
    session: AsyncSession,
    wiki_id: int,
    *,
    page_order: WikiPageOrder = WikiPageOrder.manual,
) -> list[WikiPage]:
    """Every live page of a wiki the reader can see, in the order the
    navigation draws them. A draft is part of the wiki for the people who write
    it and not for the people who read it (the ``wiki_pages`` read policy)."""
    statement = select(WikiPage).where(WikiPage.wiki_id == wiki_id)
    return list(
        (await session.exec(statement.order_by(*_ORDERINGS[page_order]()))).all()
    )


#: Where something nobody has placed sits: after everything that has been. Far
#: enough out that no real position reaches it, and the same for every one of
#: them, so unplaced files fall back to the tie-break below (their name).
UNPLACED = 1_000_000_000


def _read_placement(recorded: Any) -> tuple[int, int | None]:
    """A recorded place as ``(position, parent page id)``.

    Written as ``{"position": 3, "parent": 12}``; a bare number is a place
    recorded before files could be filed under a page, which is the top.
    """
    if isinstance(recorded, bool):
        return UNPLACED, None
    if isinstance(recorded, int):
        return recorded, None
    if isinstance(recorded, dict):
        position = recorded.get("position")
        parent = recorded.get("parent")
        return (
            position
            if isinstance(position, int) and not isinstance(position, bool)
            else UNPLACED,
            parent
            if isinstance(parent, int) and not isinstance(parent, bool)
            else None,
        )
    return UNPLACED, None


def file_key(item: Any) -> str:
    """What ``file_positions`` keeps a borrowed row's place under: a file's id,
    and for a page its kind as well, since the two have ids of their own."""
    prefix = "wiki_page:" if isinstance(item, WikiPage) else ""
    return f"{prefix}{item.id}"


def is_own_page(wiki: Wiki, item: Any) -> bool:
    """Whether a row of this wiki is a page written in it, not a borrowed one."""
    return isinstance(item, WikiPage) and item.wiki_id == wiki.id


def _placement(wiki: Wiki, key: int | str) -> tuple[int, int | None]:
    return _read_placement((wiki.file_positions or {}).get(str(key)))


def file_parent(wiki: Wiki, key: int | str) -> int | None:
    """The page this wiki files a borrowed row under, or ``None`` for the top.
    ``key`` is its :func:`file_key`, which for a file is its id."""
    return _placement(wiki, key)[1]


def file_position(wiki: Wiki, key: int | str) -> int:
    """Where among its siblings this wiki puts a borrowed row, or the end if it
    has not said."""
    return _placement(wiki, key)[0]


def place_file(
    wiki: Wiki,
    key: int | str,
    *,
    parent_page_id: int | None,
    position: int | None = None,
) -> None:
    """Place a borrowed row under a page (or at the top) — at ``position``, or at
    the end of what is already there. For an import, which places each file
    under the page it was attached to without a drag."""
    placements = dict(wiki.file_positions or {})
    placements[str(key)] = {
        "position": UNPLACED if position is None else position,
        "parent": parent_page_id,
    }
    wiki.file_positions = placements


def _sort_key(wiki: Wiki, item: Any, page_order: WikiPageOrder):
    """One key over both kinds of row, so a list can hold them together.

    A page and a file answer the same three questions in different words —
    a page has a ``title`` and a file a ``name`` — so the key asks each in
    its own terms and the comparison never sees the difference.
    """
    is_page = isinstance(item, WikiPage)
    title = (item.title if is_page else item.name) or ""
    if page_order is WikiPageOrder.title:
        return (title.lower(), item.id)
    if page_order is WikiPageOrder.recently_updated:
        # Negated rather than reversed: the whole list sorts one way, and
        # "recently updated" means the newest first.
        return (-item.updated_at.timestamp(), -item.id)
    own = is_own_page(wiki, item)
    position = item.position if own else file_position(wiki, file_key(item))
    # Ties are ordinary: positions are sparse and a page arrives at 0 before
    # anybody drags anything. Broken by arrival — its own pages first, then
    # what is borrowed in — rather than by name, so a list somebody has not
    # arranged still reads in the order it was written.
    return (position, 0 if own else 1, item.id)


def visible_parent(wiki: Wiki, item: Any, known: set[int]) -> int | None:
    """The page of this wiki a row is filed under, as far as THIS read can see.

    One whose parent is not in ``known``, the wiki's own pages — a draft hidden
    from a reader, a page in the trash — is drawn at the top rather than
    dropped, so a partial read still shows every row it was given.
    """
    parent = (
        item.parent_page_id
        if is_own_page(wiki, item)
        else file_parent(wiki, file_key(item))
    )
    return parent if parent in known else None


async def load_list(
    session: AsyncSession,
    wiki: Wiki,
) -> list[tuple[Any, list]]:
    """A wiki's whole tree — its pages, and the files and pages borrowed into
    it — in reading order, each with the heading nodes of its body.

    Depth-first: each row, then everything filed under it. The navigation draws
    this, and the order it comes back in is the order it reads in. Assembled
    here rather than in SQL because it spans two tables and a wiki's list is
    the size of a table of contents, not of a table.

    No body is read: the navigation draws a row's headings and nothing else of
    it, so the database picks those out (:func:`heading_nodes`).
    """
    from app.models.tenant.file import File

    linked = await _linked_ids(session, wiki.id)
    page_rows = (
        await session.exec(
            select(WikiPage, heading_nodes(WikiPage.content))
            .where(
                or_(
                    WikiPage.wiki_id == wiki.id,
                    ids_in(WikiPage.id, linked.get(SearchEntityType.wiki_page, ())),
                )
            )
            .options(defer(WikiPage.content), defer(WikiPage.yjs_state))
        )
    ).all()
    file_ids = linked.get(SearchEntityType.file)
    file_rows = (
        (
            await session.exec(
                select(File, heading_nodes(File.content))
                .where(ids_in(File.id, file_ids))
                .options(undefer(File.smart_link_url))
            )
        ).all()
        if file_ids
        else []
    )
    nodes_of = {
        (type(item), item.id): nodes for item, nodes in (*page_rows, *file_rows)
    }
    pages = [page for page, _ in page_rows]
    files = [file for file, _ in file_rows]
    known = {page.id for page in pages if is_own_page(wiki, page)}

    filed: dict[int | None, list[Any]] = {}
    for item in (*pages, *files):
        filed.setdefault(visible_parent(wiki, item, known), []).append(item)
    for group in filed.values():
        group.sort(key=lambda item: _sort_key(wiki, item, wiki.page_order))

    ordered: list[Any] = []

    def walk(parent: int | None) -> None:
        for item in filed.get(parent, []):
            ordered.append(item)
            if is_own_page(wiki, item):
                walk(item.id)

    walk(None)
    return [(item, nodes_of[(type(item), item.id)]) for item in ordered]


async def siblings_of(
    session: AsyncSession, wiki: Wiki, parent_page_id: int | None
) -> list[Any]:
    """Everything filed in one place, in order: the pages and what is
    borrowed in, filed there together, since one drag arranges them as one list.

    A borrowed row filed under a page that is gone counts at the top, where the
    tree draws it.
    """
    all_pages = await load_pages(session, wiki.id, page_order=wiki.page_order)
    known = {page.id for page in all_pages}
    group: list[Any] = [
        page for page in all_pages if page.parent_page_id == parent_page_id
    ]
    group.extend(
        item
        for item in (
            *await linked_pages(session, wiki),
            *await linked_files(session, wiki.id),
        )
        if visible_parent(wiki, item, known) == parent_page_id
    )
    group.sort(key=lambda item: _sort_key(wiki, item, wiki.page_order))
    return group


async def place_in_list(
    session: AsyncSession,
    wiki: Wiki,
    moved: Any,
    position: int,
    parent_page_id: int | None = None,
) -> None:
    """File one row somewhere and put it in order there — what a drag is.

    Only the row's new neighbours are renumbered: positions mean something
    among the things filed together and nothing across the tree, so one pass
    over one group leaves no two of them sharing a number. Each is written
    where it can be — a page in its own columns, a borrowed row in the wiki's
    record of where it put things — so that one is filed and reordered
    without being touched.

    Drafts are counted even for a reader who cannot see them: the index comes
    from a list the person dragging was looking at, and they can write here.
    """
    if is_own_page(wiki, moved):
        moved.parent_page_id = parent_page_id
        session.add(moved)
    else:
        # Recorded before the group is read, so the row counts among the
        # things filed where it is going rather than where it was.
        place_file(wiki, file_key(moved), parent_page_id=parent_page_id)

    others = [
        item
        for item in await siblings_of(session, wiki, parent_page_id)
        if not (type(item) is type(moved) and item.id == moved.id)
    ]
    index = min(position, len(others))
    ordered = [*others[:index], moved, *others[index:]]

    placements = dict(wiki.file_positions or {})
    for spot, item in enumerate(ordered):
        if is_own_page(wiki, item):
            item.position = spot
            session.add(item)
        else:
            placements[file_key(item)] = {"position": spot, "parent": parent_page_id}
    # Replaced rather than mutated: SQLAlchemy tracks the attribute, not what
    # the dict does to itself.
    wiki.file_positions = placements
    session.add(wiki)


def descendant_ids(pages: Iterable[WikiPage], root_id: int) -> set[int]:
    """Every page beneath ``root_id``, the root excluded."""
    filed: dict[int | None, list[int]] = {}
    for page in pages:
        filed.setdefault(page.parent_page_id, []).append(page.id)

    found: set[int] = set()
    frontier = list(filed.get(root_id, []))
    while frontier:
        page_id = frontier.pop()
        if page_id in found:
            continue
        found.add(page_id)
        frontier.extend(filed.get(page_id, []))
    return found


async def validate_reparent(
    session: AsyncSession, wiki: Wiki, page: WikiPage, new_parent_id: int | None
) -> None:
    """Refuse a move that would take a branch out of ``wiki``'s tree.

    A page cannot be filed under itself, under one of its own descendants, or
    under a page belonging to another wiki. One from another wiki is filed here
    only while it is part of this one.
    """
    if not is_own_page(wiki, page) and page not in await linked_pages(session, wiki):
        raise KINDS["wiki_page"].not_found()
    if new_parent_id is None:
        return
    if new_parent_id == page.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=WikiMessages.PAGE_PARENT_ITSELF,
        )

    parent = await get_page(session, new_parent_id, wiki_id=wiki.id)
    if parent is None:
        raise KINDS["wiki_page"].not_found()

    pages = await load_pages(session, wiki.id)
    if new_parent_id in descendant_ids(pages, page.id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=WikiMessages.PAGE_PARENT_DESCENDANT,
        )


def forget_file_placement(wiki: Wiki, file_id: int) -> None:
    """Drop a file's place when it leaves the wiki, so it does not come
    back to a spot it was given last time."""
    placements = dict(wiki.file_positions or {})
    if placements.pop(str(file_id), None) is not None:
        wiki.file_positions = placements


#: Where a Lexical body keeps its headings: every node of type ``heading``, at
#: any depth, in the order they appear.
_HEADING_NODES = 'strict $.** ? (@.type == "heading")'


def heading_nodes(content: Any) -> Any:
    """The heading nodes of a body column, picked out by the database, so a
    list reads a page's headings without reading the page."""
    return func.jsonb_path_query_array(content, cast(_HEADING_NODES, JSONPATH))


#: What an anchor keeps. Mirrors ``slugify`` in the frontend, which is what
#: stamps the ``id`` on a rendered heading — the two have to agree or a link
#: from the navigation lands nowhere.
_ANCHOR_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_-")


def anchor_slug(text: str) -> str:
    """A heading's anchor, as the editor stamps it on the rendered element."""
    kept = "".join(
        ch if ch in _ANCHOR_CHARS else "-" if ch.isspace() else ""
        for ch in text.strip().lower()
    )
    while "--" in kept:
        kept = kept.replace("--", "-")
    return kept.strip("-")


def _node_text(node: Any) -> str:
    """Every bit of text under a node, in order."""
    if not isinstance(node, dict):
        return ""
    own = node.get("text")
    parts = [own] if isinstance(own, str) else []
    children = node.get("children")
    if isinstance(children, list):
        parts.extend(_node_text(child) for child in children)
    return "".join(parts)


def page_headings(content: Any) -> list[dict[str, Any]]:
    """The headings written on a page, in the order they appear.

    Read from the stored body rather than from an editor, because the
    navigation draws the headings of every page in a wiki and only one of them
    is ever open. ``content`` is the body, or the nodes :func:`heading_nodes`
    picked out of it. Level comes from the tag, and the anchor is what the
    editor stamps on the heading when it renders it.
    """
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        if node.get("type") == "heading":
            text = _node_text(node).strip()
            tag = node.get("tag")
            level = int(tag[1:]) if isinstance(tag, str) and tag[1:].isdigit() else 2
            if text:
                found.append(
                    {"text": text, "level": level, "anchor": anchor_slug(text)}
                )
        for child in node.get("children") or []:
            walk(child)

    if isinstance(content, dict):
        walk(content.get("root"))
    elif isinstance(content, list):
        for node in content:
            walk(node)
    return found


async def linked_files(session: AsyncSession, wiki_id: int) -> list[Any]:
    """The files somebody has put in this wiki.

    A file joins a wiki by an edge, not by a column: ``file part_of
    wiki`` is exactly the fact being asserted, and ``relationships`` already
    holds facts of that shape. So a file can sit in a wiki without being
    moved, copied, or owned by it — it stays the file it was, in whatever
    else it also belongs to.
    """
    from app.models.tenant.file import File

    file_ids = (await _linked_ids(session, wiki_id)).get(SearchEntityType.file)
    if not file_ids:
        return []

    # RLS is the gate, as everywhere else: a file the reader may not see
    # simply does not come back, and the wiki is shorter by one row.
    rows = (await session.exec(select(File).where(ids_in(File.id, file_ids)))).all()
    return list(rows)


async def linked_pages(session: AsyncSession, wiki: Wiki) -> list[WikiPage]:
    """The pages of other wikis that are part of this one, as
    :func:`linked_files` reads its files."""
    page_ids = (await _linked_ids(session, wiki.id)).get(SearchEntityType.wiki_page)
    if not page_ids:
        return []
    statement = select(WikiPage).where(
        ids_in(WikiPage.id, page_ids), WikiPage.wiki_id != wiki.id
    )
    return list((await session.exec(statement)).all())


async def _linked_ids(session: AsyncSession, wiki_id: int) -> dict[str, list[int]]:
    """The ids of what is part of this wiki, by kind (the live ``part_of``
    edges to it)."""
    from app.core.relationships import RelationshipType, node_id
    from app.models.tenant.relationship import EntityRelationship

    edges = await session.exec(
        select(EntityRelationship.source_type, EntityRelationship.source_id).where(
            EntityRelationship.target_node == node_id(SearchEntityType.wiki, wiki_id),
            EntityRelationship.relationship_type == RelationshipType.part_of,
            EntityRelationship.removed_at.is_(None),
        )
    )
    found: dict[str, list[int]] = {}
    for kind, entity_id in edges.all():
        found.setdefault(kind, []).append(entity_id)
    return found


async def update_wiki(
    session: AsyncSession,
    wiki: Wiki,
    changes: WikiUpdate,
    *,
    user: User | None,
    context: ActorContext,
) -> Wiki:
    """Write ``changes`` to ``wiki``, which the caller commits."""
    data = changes.model_dump(exclude_unset=True)

    if "name" in data and data["name"] is not None:
        wiki.name = data["name"].strip()
    if "description" in data:
        wiki.description = (data["description"] or "").strip() or None
    # Both of these name one of the wiki's own pages, and neither is believed
    # without checking — a page id from another wiki would otherwise point this
    # wiki at somebody else's words.
    for field, refusal in (
        ("home_page_id", WikiMessages.HOME_NOT_IN_WIKI),
        ("template_page_id", WikiMessages.TEMPLATE_NOT_IN_WIKI),
    ):
        if field not in data:
            continue
        page_id = data[field]
        if page_id is not None:
            page = await get_page(session, page_id, wiki_id=wiki.id)
            if page is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail=refusal
                )
        setattr(wiki, field, page_id)

    # The settings proper: each is written exactly when it was sent.
    for field in (
        "page_order",
        "contents_depth",
        "show_connections",
        "show_updated_at",
        "reading_width",
    ):
        if field in data and data[field] is not None:
            setattr(wiki, field, data[field])
    if "accent_color" in data:
        wiki.accent_color = data["accent_color"]
    if "theme" in data:
        wiki.theme = changes.theme.model_dump() if changes.theme else None

    if data:
        wiki.updated_at = datetime.now(UTC)
    session.add(wiki)
    await attachments_service.claim_uploads(session, wiki)
    return wiki


async def update_page(
    session: AsyncSession,
    page: WikiPage,
    changes: WikiPageUpdate,
    *,
    user: User | None,
    context: ActorContext,
) -> WikiPage:
    """Write ``changes`` to ``page``, which the caller commits. A page with a
    live collaboration room has the room write its body, and a body naming
    content that has since moved on is refused."""
    data = changes.model_dump(exclude_unset=True)
    replaces_suggestions = data.pop("replaces_suggestions", False)
    content_updated = "content" in data and data["content"] is not None
    room = (
        collaboration_manager.live_room(
            context.guild_id, SearchEntityType.wiki_page.value, page.id
        )
        if content_updated
        else None
    )
    version = data.get("content_version")
    # A page with a live collaboration room has that room as the writer of its
    # content. A body naming no version may describe a page the session has
    # moved on from, so it is refused rather than saved over. A patch with no
    # body (a rename, a draft flag, tags) still applies.
    if room is not None and version is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=CommonMessages.LIVE_SESSION_OWNS_CONTENT,
        )
    if room is None and content_updated:
        # Locked until this write commits, so a write naming the same version
        # reads this one's content.
        await session.refresh(page, ["content"], with_for_update=True)
        # A page is written over whole, so a write naming the content it
        # changed is refused once that content has moved on: writing it would
        # undo whatever moved it.
        if version is not None and content_version(page.content) != version:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=CommonMessages.CONTENT_CHANGED,
            )

    if "is_draft" in data and data["is_draft"] is not None:
        page.is_draft = data["is_draft"]
    if "title" in data and data["title"] is not None:
        title = data["title"].strip()
        if title != page.title:
            page.title = title
            page.slug = await unique_page_slug(
                session, page.wiki_id, title, exclude_page_id=page.id
            )
    if room is not None:
        # The writer read what the session holds now: the change goes into
        # it, reaches the open editors, and is saved with their edits.
        if not await room.write(
            data["content"],
            version,
            user_id=context.user_id,
            replaces_suggestions=replaces_suggestions,
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=CommonMessages.CONTENT_CHANGED,
            )
        content_updated = False
    elif content_updated:
        page.content = data["content"]
        # No room is live, so this edit is the newest thing about the page:
        # its stored Yjs state has it written in, and the next session opens
        # on it.
        page.yjs_state = await saved_state(
            body_states.LEXICAL,
            page.yjs_state,
            page.content,
            replaces_suggestions=replaces_suggestions,
        )
        page.content = await body_states.saved_content(
            body_states.LEXICAL, page.yjs_state, page.content
        )
        if page.yjs_state is not None:
            keep_after_commit(
                session,
                context.guild_id,
                SearchEntityType.wiki_page.value,
                page.id,
                page.yjs_state,
            )

    if data:
        page.updated_at = datetime.now(UTC)
    session.add(page)
    await session.flush()

    if "tag_ids" in data and data["tag_ids"] is not None:
        await tags_service.set_entity_tags(
            session,
            tags_service.TAG_LINKS["wiki_page"],
            guild_id=context.guild_id,
            entity_id=page.id,
            tag_ids=data["tag_ids"],
        )
    await metadata_service.write_on_update(session, page, changes.properties)
    if "content" in data:
        await content_references.sync_for_entity(
            session,
            Endpoint(SearchEntityType.wiki_page, page.id),
            body=page.content,
            author_id=context.user_id,
        )
    await attachments_service.claim_uploads(session, page)
    if content_updated:
        # A room left in memory would still hold the state from before this
        # edit; dropping it makes the next session load from the database.
        post_commit.after_commit(
            session,
            partial(
                collaboration_manager.invalidate_room_if_empty,
                context.guild_id,
                SearchEntityType.wiki_page.value,
                page.id,
            ),
        )
    return page
