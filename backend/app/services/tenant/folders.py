"""The folders of an initiative's tools.

Each tool in :data:`~app.core.tools.FOLDER_TOOLS` has folders of its own, and a
row of it is in one of them or in none (``folder_items``, whose key is the row).
A folder has no sharing. A person is shown the ones they can open something in,
at any depth, and the ones holding nothing, and nothing says the others are
there: :func:`visible_ids` is the one place that decides it, and every read of
a folder asks it. The database shows a member every folder row, which is what
lets a move see a loop through a hidden folder and a delete step around one.

Everything that changes the tree or what is in it takes one lock per
initiative first (:func:`_take_turns`), so a loop, a depth and a name are
checked against what is there.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import Select, and_, delete, exists, func, or_, tuple_, update
from sqlalchemy import select as sa_select
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import FolderMessages
from app.core.search import SearchEntityType
from app.core.tools import FOLDER_TOOLS, Tool
from app.db import gucs, post_commit
from app.db.advisory_locks import LockNamespace, advisory_lock
from app.db.base import MODELS_BY_TABLE
from app.db.guild_standing import ActorContext
from app.db.query import ids_in
from app.db.session import raise_flag, routed_guild_id
from app.db.soft_delete_filter import select_including_deleted
from app.models.tenant.file import File
from app.models.tenant.folder import Folder, FolderItem
from app.services.content_sockets import sockets
from app.services.permissions import Action
from app.services.tenant.names import ensure_name_free, numbered_names
from app.services.tenant.soft_delete import trash

#: How many folders deep a folder can be.
MAX_DEPTH = 100

_FOLDERS = Folder.__table__  # type: ignore[attr-defined]
_PLACED = FolderItem.__table__  # type: ignore[attr-defined]

#: The model of each tool that has folders.
MODELS: dict[Tool, Any] = {tool: MODELS_BY_TABLE[tool.plural] for tool in FOLDER_TOOLS}
_TOOLS_BY_MODEL: dict[Any, Tool] = {model: tool for tool, model in MODELS.items()}
#: The kinds a folder holds: a tool's rows, each indexed under its tool's name.
_ROW_KINDS = frozenset(tool.value for tool in FOLDER_TOOLS)


def visible_ids(initiative_id: int | None = None, tool: Tool | None = None) -> Select:
    """The ids of the live folders the reader is shown, of one initiative and
    one tool or of every one they reach: a folder with something in it they
    can open, a folder with nothing in it, and every folder above one of those.

    What its reader can't open still counts as something in the folder, a thing
    in the trash included, so a folder of them is not shown as empty.
    """
    folder, child, above = (_FOLDERS.alias() for _ in range(3))
    holds = _PLACED.c.folder_id == folder.c.id
    # The OFFSET keeps Postgres looking in one folder at a time and stopping at
    # the first thing that opens, where it would check every one there is.
    opens = [
        and_(
            folder.c.tool == each.value,
            exists(
                sa_select(_PLACED.c.item_id)
                .where(holds, MODELS[each].__table__.c.id == _PLACED.c.item_id)
                .offset(0)
            ),
        )
        for each in (FOLDER_TOOLS if tool is None else (tool,))
    ]
    shown = sa_select(folder.c.id, folder.c.parent_id).where(
        folder.c.deleted_at.is_(None),
        or_(
            *opens,
            and_(
                ~exists().where(holds),
                ~exists().where(
                    child.c.parent_id == folder.c.id, child.c.deleted_at.is_(None)
                ),
            ),
        ),
    )
    if initiative_id is not None:
        shown = shown.where(folder.c.initiative_id == initiative_id)
    if tool is not None:
        shown = shown.where(folder.c.tool == tool.value)
    shown = shown.cte("shown_folders", recursive=True)
    shown = shown.union(
        sa_select(above.c.id, above.c.parent_id).where(
            above.c.id == shown.c.parent_id, above.c.deleted_at.is_(None)
        )
    )
    return sa_select(shown.c.id)


def items_under(folder_id: int) -> Select:
    """The ids of what is in the folder and in every folder under it."""
    child = _FOLDERS.alias()
    under = (
        sa_select(_FOLDERS.c.id)
        .where(_FOLDERS.c.id == folder_id, _FOLDERS.c.deleted_at.is_(None))
        .cte("folders_under", recursive=True)
    )
    under = under.union(
        sa_select(child.c.id).where(
            child.c.parent_id == under.c.id, child.c.deleted_at.is_(None)
        )
    )
    return sa_select(_PLACED.c.item_id).where(
        _PLACED.c.folder_id.in_(sa_select(under.c.id))
    )


def unfiled(tool: Tool) -> Any:
    """A row of ``tool`` in no folder."""
    return ~exists().where(
        _PLACED.c.tool == tool.value, _PLACED.c.item_id == MODELS[tool].id
    )


async def list_clauses(
    session: AsyncSession, tool: Tool, values: Mapping[str, Any]
) -> list[Any]:
    """What a tool's list is narrowed to by its ``folder_id`` and ``unfiled``
    filters. A folder the reader is not shown is not found."""
    clauses: list[Any] = []
    if (folder_id := values.get("folder_id")) is not None:
        await get_folder(
            session, folder_id, tool=tool, initiative_id=values.get("initiative_id")
        )
        clauses.append(MODELS[tool].id.in_(items_under(folder_id)))
    if values.get("unfiled"):
        clauses.append(unfiled(tool))
    return clauses


async def counts(
    session: AsyncSession, tool: Tool, item_ids: Select
) -> dict[int | None, int]:
    """How many of the tool's rows ``item_ids`` names each folder holds
    itself, and under ``None`` how many are in none."""
    rows = item_ids.subquery()
    found = await session.exec(
        sa_select(_PLACED.c.folder_id, func.count())
        .select_from(rows)
        .outerjoin(
            _PLACED, and_(_PLACED.c.tool == tool.value, _PLACED.c.item_id == rows.c.id)
        )
        .group_by(_PLACED.c.folder_id)
    )
    return dict(found.all())


def beside(initiative_id: int, folder_id: int | None) -> tuple[Any, ...]:
    """The files in one place: a folder, or the initiative's in none. A file's
    name is unique among them, as no other tool's row's is."""
    if folder_id is None:
        return File.initiative_id == initiative_id, unfiled(Tool.file)
    return (
        File.initiative_id == initiative_id,
        col(File.id).in_(
            sa_select(_PLACED.c.item_id).where(_PLACED.c.folder_id == folder_id)
        ),
    )


async def folder_of(session: AsyncSession, tool: Tool, item_id: int) -> int | None:
    """The folder a tool's row is in."""
    return (
        await session.exec(
            select(FolderItem.folder_id).where(
                FolderItem.tool == tool, FolderItem.item_id == item_id
            )
        )
    ).first()


async def paths_of(
    session: AsyncSession, found: Iterable[tuple[str, int]]
) -> dict[tuple[str, int], list[str]]:
    """The names of the folders each of ``found``, a kind and an id, is in,
    the top one first: a tool's row, or a folder inside another. One in none
    is left out.

    Every folder above something its reader can open is one they are shown
    (:func:`visible_ids`), so the names tell them nothing new.
    """
    found = list(found)
    rows = [(kind, i) for kind, i in found if kind in _ROW_KINDS]
    folders = [i for kind, i in found if kind == SearchEntityType.folder.value]
    starts: list[tuple[tuple[str, int], int]] = []
    if rows:
        placed = await session.exec(
            sa_select(_PLACED.c.tool, _PLACED.c.item_id, _PLACED.c.folder_id).where(
                ids_in(tuple_(_PLACED.c.tool, _PLACED.c.item_id), rows)
            )
        )
        starts += [((kind, i), folder) for kind, i, folder in placed.all()]
    if folders:
        inside = await session.exec(
            sa_select(_FOLDERS.c.id, _FOLDERS.c.parent_id).where(
                ids_in(_FOLDERS.c.id, folders), _FOLDERS.c.parent_id.is_not(None)
            )
        )
        starts += [
            ((SearchEntityType.folder.value, i), parent) for i, parent in inside.all()
        ]
    if not starts:
        return {}
    above = (
        sa_select(_FOLDERS.c.id, _FOLDERS.c.parent_id, _FOLDERS.c.name)
        .where(
            ids_in(_FOLDERS.c.id, {folder for _, folder in starts}),
            _FOLDERS.c.deleted_at.is_(None),
        )
        .cte("folders_above", recursive=True)
    )
    parent = _FOLDERS.alias()
    above = above.union(
        sa_select(parent.c.id, parent.c.parent_id, parent.c.name).where(
            parent.c.id == above.c.parent_id, parent.c.deleted_at.is_(None)
        )
    )
    named = {
        i: (up, name) for i, up, name in (await session.exec(sa_select(above))).all()
    }
    paths: dict[tuple[str, int], list[str]] = {}
    for key, at in starts:
        path: list[str] = []
        # Bounded by the depth a folder may have, whatever the rows say.
        while at in named and len(path) < MAX_DEPTH:
            at, name = named[at]
            path.append(name)
        if path:
            paths[key] = path[::-1]
    return paths


async def list_folders(
    session: AsyncSession, initiative_id: int, tool: Tool | None = None
) -> list[Folder]:
    """The initiative's folders the reader is shown, of ``tool`` or of every
    tool, by name."""
    statement = select(Folder).where(
        Folder.initiative_id == initiative_id,
        col(Folder.id).in_(visible_ids(initiative_id, tool)),
    )
    return list(
        (
            await session.exec(
                statement.order_by(func.lower(Folder.name), col(Folder.id))
            )
        ).all()
    )


def parents_first(folders: Mapping[int, Folder]) -> list[Folder]:
    """``folders``, by id, with each after the one it is in."""
    tree = _Tree({i: folder.parent_id for i, folder in folders.items()})
    return sorted(folders.values(), key=lambda f: (tree.depth(f.id), f.id))


async def get_folder(
    session: AsyncSession,
    folder_id: int,
    *,
    tool: Tool | None = None,
    initiative_id: int | None = None,
) -> Folder:
    """One folder the reader is shown, of ``tool`` and ``initiative_id`` where
    given. Any other is not found, whether or not it is there."""
    folder = (
        await session.exec(
            select(Folder)
            .where(Folder.id == folder_id)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if (
        folder is None
        or tool not in (None, folder.tool)
        or initiative_id not in (None, folder.initiative_id)
        or folder.id not in await _shown(session, folder)
    ):
        raise _not_found()
    return folder


async def _shown(session: AsyncSession, folder: Folder) -> set[int]:
    """The folders of ``folder``'s tool and initiative the reader is shown."""
    shown = visible_ids(folder.initiative_id, Tool(folder.tool))
    return set((await session.exec(shown)).scalars())


async def _take_turns(session: AsyncSession, initiative_id: int) -> None:
    await advisory_lock(
        session, LockNamespace.FOLDERS, f"{routed_guild_id(session)}:{initiative_id}"
    )


@dataclass(frozen=True)
class _Tree:
    """One tool's live folders in an initiative, the ones the reader is not shown
    included."""

    #: folder -> the one it is in
    parents: dict[int, int | None]

    def depth(self, folder_id: int | None) -> int:
        depth = 0
        while folder_id is not None:
            depth, folder_id = depth + 1, self.parents.get(folder_id)
        return depth

    def levels(self, folder_id: int) -> list[list[int]]:
        """The folder, then everything in it, then everything in that."""
        inside: dict[int, list[int]] = {}
        for child, parent in self.parents.items():
            if parent is not None:
                inside.setdefault(parent, []).append(child)
        levels = [[folder_id]]
        while below := [c for f in levels[-1] for c in inside.get(f, ())]:
            levels.append(below)
        return levels


async def _tree(session: AsyncSession, initiative_id: int, tool: Tool) -> _Tree:
    rows = await session.exec(
        select(Folder.id, Folder.parent_id).where(
            Folder.initiative_id == initiative_id, Folder.tool == tool
        )
    )
    return _Tree(dict(rows.all()))


def _siblings(initiative_id: int, tool: Tool, parent_id: int | None) -> tuple[Any, ...]:
    """The folders the reader is shown in one place."""
    return (
        Folder.initiative_id == initiative_id,
        Folder.tool == tool,
        Folder.parent_id == parent_id,
        col(Folder.id).in_(visible_ids(initiative_id, tool)),
    )


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail=FolderMessages.NOT_FOUND
    )


def _too_deep() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=FolderMessages.TOO_DEEP,
    )


async def create_folder(
    session: AsyncSession,
    initiative_id: int,
    tool: Tool,
    name: str,
    parent_id: int | None,
) -> Folder:
    """Make a folder, which the caller commits."""
    await _take_turns(session, initiative_id)
    if parent_id is not None:
        await get_folder(session, parent_id, tool=tool, initiative_id=initiative_id)
        if (await _tree(session, initiative_id, tool)).depth(parent_id) >= MAX_DEPTH:
            raise _too_deep()
    await ensure_name_free(
        session,
        Folder.name,
        name,
        *_siblings(initiative_id, tool, parent_id),
        detail=FolderMessages.NAME_ALREADY_EXISTS,
    )
    folder = Folder(
        initiative_id=initiative_id, tool=tool, parent_id=parent_id, name=name
    )
    session.add(folder)
    await session.flush()
    return folder


async def update_folder(
    session: AsyncSession, folder: Folder, changes: dict[str, Any]
) -> None:
    """Rename a folder, move it into another (``None`` for the top), or both.
    A name typed is refused where a folder beside it has it; one that only
    moved is numbered."""
    initiative_id, tool = folder.initiative_id, Tool(folder.tool)
    await _take_turns(session, initiative_id)
    await get_folder(session, folder.id)
    parent_id = changes.get("parent_id", folder.parent_id)
    moved = parent_id != folder.parent_id
    if moved and parent_id is not None:
        await get_folder(session, parent_id, tool=tool, initiative_id=initiative_id)
        tree = await _tree(session, initiative_id, tool)
        levels = tree.levels(folder.id)
        if any(parent_id in level for level in levels):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=FolderMessages.INSIDE_ITSELF,
            )
        if tree.depth(parent_id) + len(levels) > MAX_DEPTH:
            raise _too_deep()
    there = (*_siblings(initiative_id, tool, parent_id), Folder.id != folder.id)
    if changes.get("name") is not None:
        await ensure_name_free(
            session,
            Folder.name,
            changes["name"],
            *there,
            detail=FolderMessages.NAME_ALREADY_EXISTS,
        )
        folder.name = changes["name"]
    elif moved:
        names = await numbered_names(session, Folder.name, [folder.name], *there)
        folder.name = names[0]
    folder.parent_id = parent_id
    folder.updated_at = datetime.now(UTC)
    session.add(folder)
    await session.flush()


async def _put(
    session: AsyncSession,
    tool: Tool,
    item_ids: Sequence[int],
    initiative_id: int,
    folder_id: int | None,
) -> None:
    """Put the tool's rows, of the initiative, in a folder, or in none."""
    if not item_ids:
        return
    if folder_id is None:
        await purge_for_entities(session, tool.value, item_ids)
        return
    placing = insert(FolderItem).values(
        [
            {
                "tool": tool.value,
                "item_id": i,
                "folder_id": folder_id,
                "initiative_id": initiative_id,
            }
            for i in item_ids
        ]
    )
    await session.exec(
        placing.on_conflict_do_update(
            index_elements=["tool", "item_id"], set_={"folder_id": folder_id}
        )
    )


async def purge_for_entities(
    session: AsyncSession, kind: str, entity_ids: Sequence[int]
) -> None:
    """Take rows of a kind out of the folder each is in, before they go."""
    await session.exec(
        delete(FolderItem).where(
            col(FolderItem.tool) == kind, ids_in(col(FolderItem.item_id), entity_ids)
        )
    )


async def place_new(
    session: AsyncSession,
    tool: Tool,
    item_id: int,
    initiative_id: int | None,
    folder_id: int | None,
) -> None:
    """Put a tool's row just made in the folder it was made in, which the
    caller has checked. A folder gone by then leaves it in none, rather than
    losing it."""
    if folder_id is None or initiative_id is None:
        return
    await _take_turns(session, initiative_id)
    if folder_id in (await _tree(session, initiative_id, tool)).parents:
        await _put(session, tool, [item_id], initiative_id, folder_id)


async def write_on_create(
    session: AsyncSession, row: Any, folder_id: int | None
) -> None:
    """The folder a create sent with its row. One the reader is not shown, or
    of another tool or initiative, is not found, and so is any for a row that
    belongs to the community."""
    if folder_id is None:
        return
    tool = _TOOLS_BY_MODEL[type(row)]
    folder = await get_folder(session, folder_id, tool=tool)
    if folder.initiative_id != row.initiative_id:
        raise _not_found()
    await place_new(session, tool, row.id, row.initiative_id, folder_id)


async def restore_folder(session: AsyncSession, folder: Folder) -> Folder:
    """Make a folder a backup holds, numbered where its name is taken."""
    initiative_id, tool = folder.initiative_id, Tool(folder.tool)
    await _take_turns(session, initiative_id)
    if (await _tree(session, initiative_id, tool)).depth(folder.parent_id) >= MAX_DEPTH:
        raise _too_deep()
    (folder.name,) = await numbered_names(
        session,
        Folder.name,
        [folder.name],
        *_siblings(initiative_id, tool, folder.parent_id),
    )
    session.add(folder)
    await session.flush()
    return folder


async def _number(
    session: AsyncSession,
    tool: Tool,
    rows: Sequence[Any],
    initiative_id: int,
    folder_id: int | None,
) -> None:
    """Rename those of ``rows`` whose name a file in the folder has, as a move
    into a folder on a desktop does. Only a file's name is unique in its
    place."""
    if tool is not Tool.file:
        return
    names = await numbered_names(
        session, File.name, [f.name for f in rows], *beside(initiative_id, folder_id)
    )
    for file, name in zip(rows, names):
        if file.name != name:
            file.name = name
            file.updated_at = datetime.now(UTC)
            session.add(file)
    await session.flush()


async def free_file_name(
    session: AsyncSession, name: str, initiative_id: int, folder_id: int | None
) -> str:
    """The name a file uploaded into a place takes: its own, or numbered where a
    file there has it, as one moved there is. Asked in the folders' turn, held
    until the commit, so two uploads of one name at once are numbered apart."""
    await _take_turns(session, initiative_id)
    (free,) = await numbered_names(
        session, File.name, [name], *beside(initiative_id, folder_id)
    )
    return free


async def move_items(
    session: AsyncSession,
    tool: Tool,
    rows: Iterable[Any],
    initiative_id: int,
    folder_id: int | None,
) -> None:
    """Move the tool's rows of the initiative, which the caller has checked may
    be edited, into a folder, or out of the one they are in."""
    await _take_turns(session, initiative_id)
    if folder_id is not None:
        await get_folder(session, folder_id, tool=tool, initiative_id=initiative_id)
    by_id = {row.id: row for row in rows}
    held = dict(
        (
            await session.exec(
                select(FolderItem.item_id, FolderItem.folder_id).where(
                    FolderItem.tool == tool,
                    ids_in(col(FolderItem.item_id), list(by_id)),
                )
            )
        ).all()
    )
    moving = [row for i, row in by_id.items() if held.get(i) != folder_id]
    await _number(session, tool, moving, initiative_id, folder_id)
    await _put(session, tool, [row.id for row in moving], initiative_id, folder_id)


async def delete_folder(
    session: AsyncSession, folder: Folder, *, context: ActorContext
) -> None:
    """Send a folder to the trash with everything in it the deleter may
    delete. What they may not (a thing that is not theirs to delete, one the
    platform holds, a folder they are not shown) moves up to where the folder
    was first, and stays."""
    initiative_id, parent_id = folder.initiative_id, folder.parent_id
    tool = Tool(folder.tool)
    model = MODELS[tool]
    await _take_turns(session, initiative_id)
    await get_folder(session, folder.id)
    tree = await _tree(session, initiative_id, tool)
    shown = await _shown(session, folder)
    under = [f for level in tree.levels(folder.id) for f in level]
    going = [f for f in under if f in shown]
    # The top of each hidden branch: what is under a hidden folder is hidden.
    staying = [f for f in under if f not in shown and tree.parents[f] in shown]
    if staying:
        await session.exec(
            update(Folder)
            .where(ids_in(col(Folder.id), staying))
            .values(parent_id=parent_id)
        )

    placed = ids_in(col(FolderItem.folder_id), going)
    rows = (
        await session.exec(
            select(model.id, model.actions).where(
                model.id.in_(select(FolderItem.item_id).where(placed))
            )
        )
    ).all()
    deletable = [i for i, actions in rows if Action.delete.value in (actions or ())]
    editable = [
        i
        for i, actions in rows
        if i not in set(deletable) and Action.edit.value in (actions or ())
    ]
    if editable and tool is Tool.file:
        files = await session.exec(select(File).where(ids_in(col(File.id), editable)))
        await _number(session, tool, files.all(), initiative_id, parent_id)
    # What is already in the trash keeps its place, to be put back in.
    items = model.__table__
    up = and_(
        placed,
        ~ids_in(col(FolderItem.item_id), deletable),
        ~exists().where(
            items.c.id == FolderItem.item_id, items.c.deleted_at.is_not(None)
        ),
    )
    await session.exec(
        delete(FolderItem).where(up)
        if parent_id is None
        else update(FolderItem).where(up).values(folder_id=parent_id)
    )
    await trash(session, folder, deleted_by_user_id=context.user_id)
    for item_id in deletable:
        post_commit.after_commit(
            session,
            partial(sockets.signal, context.guild_id, tool, item_id, "deleted"),
        )


async def _nearest_live(
    session: AsyncSession, initiative_id: int, folder_id: int | None
) -> int | None:
    """``folder_id`` while it is out of the trash, or the nearest folder above
    it that is; none where there is none, or where the trash it is in is
    somebody else's."""
    rows = {
        row.id: row
        for row in (
            await session.exec(
                select_including_deleted(
                    Folder.id, Folder.parent_id, Folder.deleted_at
                ).where(Folder.initiative_id == initiative_id)
            )
        ).all()
    }
    while folder_id is not None:
        row = rows.get(folder_id)
        if row is None:
            return None
        if row.deleted_at is None:
            return folder_id
        folder_id = row.parent_id
    return None


async def rehome(session: AsyncSession, row: Any) -> None:
    """Before a folder, or a row of a tool that has them, comes out of the
    trash on its own: put it in the folder it was in, or the nearest one above
    still there, numbered where its name was taken since. Anything else is in
    no folder."""
    tool = _TOOLS_BY_MODEL.get(type(row))
    if (tool is None and not isinstance(row, Folder)) or row.initiative_id is None:
        return
    initiative_id = row.initiative_id
    await _take_turns(session, initiative_id)
    if tool is None:
        held = row.parent_id
        live = await _nearest_live(session, initiative_id, held)
        there = (
            *_siblings(initiative_id, Tool(row.tool), live),
            Folder.id != row.id,
        )
    else:
        held = await folder_of(session, tool, row.id)
        live = await _nearest_live(session, initiative_id, held)
        if live != held:
            await _put(session, tool, [row.id], initiative_id, live)
        if tool is not Tool.file:
            return
        there = (*beside(initiative_id, live), File.id != row.id)
    (name,) = await numbered_names(session, type(row).name, [row.name], *there)
    if name == row.name and (live == held or tool is not None):
        return
    # A row in the trash takes no writes but the ones that restore it.
    await raise_flag(session, gucs.RESTRUCTURING)
    row.name = name
    if tool is None:
        row.parent_id = live
    session.add(row)
    await session.flush()
    await raise_flag(session, gucs.RESTRUCTURING, False)
