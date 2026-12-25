"""Folders in an initiative's Files.

A folder has no sharing. A person is shown the ones they can open a file in,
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
from sqlalchemy import Select, and_, delete, exists, func, or_, update
from sqlalchemy import select as sa_select
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import FolderMessages
from app.core.tools import Tool
from app.db import gucs, post_commit
from app.db.advisory_locks import LockNamespace, advisory_lock
from app.db.guild_standing import ActorContext
from app.db.query import ids_in
from app.db.session import raise_flag, routed_guild_id
from app.db.soft_delete_filter import select_including_deleted
from app.models.tenant.file import File
from app.models.tenant.folder import Folder, FolderFile
from app.services.content_sockets import sockets
from app.services.permissions import Action
from app.services.tenant.names import ensure_name_free, numbered_names
from app.services.tenant.soft_delete import trash

#: How many folders deep a folder can be.
MAX_DEPTH = 100

_FOLDERS = Folder.__table__  # type: ignore[attr-defined]
_FILES = File.__table__  # type: ignore[attr-defined]
_PLACED = FolderFile.__table__  # type: ignore[attr-defined]


def visible_ids(initiative_id: int | None = None) -> Select:
    """The ids of the live folders the reader is shown, in one initiative or
    in every one they reach: a folder with a file in it they can open, a
    folder with nothing in it, and every folder above one of those.

    A file its reader can't open still counts as something in the folder, one
    in the trash included, so a folder of them is not shown as empty.
    """
    folder, child, above = (_FOLDERS.alias() for _ in range(3))
    holds = _PLACED.c.folder_id == folder.c.id
    shown = (
        sa_select(folder.c.id, folder.c.parent_id)
        .where(
            folder.c.deleted_at.is_(None),
            or_(
                exists().where(holds, _FILES.c.id == _PLACED.c.file_id),
                and_(
                    ~exists().where(holds),
                    ~exists().where(
                        child.c.parent_id == folder.c.id, child.c.deleted_at.is_(None)
                    ),
                ),
            ),
        )
        .where(
            *(
                []
                if initiative_id is None
                else [folder.c.initiative_id == initiative_id]
            )
        )
        .cte("shown_folders", recursive=True)
    )
    shown = shown.union(
        sa_select(above.c.id, above.c.parent_id).where(
            above.c.id == shown.c.parent_id, above.c.deleted_at.is_(None)
        )
    )
    return sa_select(shown.c.id)


def files_under(folder_id: int) -> Select:
    """The ids of the files in the folder and in every folder under it."""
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
    return sa_select(_PLACED.c.file_id).where(
        _PLACED.c.folder_id.in_(sa_select(under.c.id))
    )


def unfiled() -> Any:
    """A file in no folder."""
    return ~exists().where(_PLACED.c.file_id == File.id)


def beside(initiative_id: int, folder_id: int | None) -> tuple[Any, ...]:
    """The files in one place: a folder, or the initiative's in none. A file's
    name is unique among them."""
    if folder_id is None:
        return File.initiative_id == initiative_id, unfiled()
    return (
        File.initiative_id == initiative_id,
        col(File.id).in_(
            sa_select(_PLACED.c.file_id).where(_PLACED.c.folder_id == folder_id)
        ),
    )


async def folder_of(session: AsyncSession, file_id: int) -> int | None:
    """The folder a file is in."""
    return (
        await session.exec(
            select(FolderFile.folder_id).where(FolderFile.file_id == file_id)
        )
    ).first()


async def list_folders(session: AsyncSession, initiative_id: int) -> list[Folder]:
    """The initiative's folders the reader is shown, by name."""
    return list(
        (
            await session.exec(
                select(Folder)
                .where(
                    Folder.initiative_id == initiative_id,
                    col(Folder.id).in_(visible_ids(initiative_id)),
                )
                .order_by(func.lower(Folder.name), col(Folder.id))
            )
        ).all()
    )


def parents_first(folders: Mapping[int, Folder]) -> list[Folder]:
    """``folders``, by id, with each after the one it is in."""
    tree = _Tree({i: folder.parent_id for i, folder in folders.items()})
    return sorted(folders.values(), key=lambda f: (tree.depth(f.id), f.id))


async def get_folder(
    session: AsyncSession, folder_id: int, *, initiative_id: int | None = None
) -> Folder:
    """One folder the reader is shown, of ``initiative_id`` where given. Any
    other is not found, whether or not it is there."""
    folder = (
        await session.exec(
            select(Folder)
            .where(Folder.id == folder_id)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if (
        folder is None
        or initiative_id not in (None, folder.initiative_id)
        or folder.id not in await _shown(session, folder.initiative_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=FolderMessages.NOT_FOUND
        )
    return folder


async def _shown(session: AsyncSession, initiative_id: int) -> set[int]:
    return set((await session.exec(visible_ids(initiative_id))).scalars())


async def _take_turns(session: AsyncSession, initiative_id: int) -> None:
    await advisory_lock(
        session, LockNamespace.FOLDERS, f"{routed_guild_id(session)}:{initiative_id}"
    )


@dataclass(frozen=True)
class _Tree:
    """An initiative's live folders, the ones the reader is not shown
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


async def _tree(session: AsyncSession, initiative_id: int) -> _Tree:
    rows = await session.exec(
        select(Folder.id, Folder.parent_id).where(Folder.initiative_id == initiative_id)
    )
    return _Tree(dict(rows.all()))


def _siblings(initiative_id: int, parent_id: int | None) -> tuple[Any, ...]:
    """The folders the reader is shown in one place."""
    return (
        Folder.initiative_id == initiative_id,
        Folder.parent_id == parent_id,
        col(Folder.id).in_(visible_ids(initiative_id)),
    )


def _too_deep() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=FolderMessages.TOO_DEEP,
    )


async def create_folder(
    session: AsyncSession, initiative_id: int, name: str, parent_id: int | None
) -> Folder:
    """Make a folder, which the caller commits."""
    await _take_turns(session, initiative_id)
    if parent_id is not None:
        await get_folder(session, parent_id, initiative_id=initiative_id)
        if (await _tree(session, initiative_id)).depth(parent_id) >= MAX_DEPTH:
            raise _too_deep()
    await ensure_name_free(
        session,
        Folder.name,
        name,
        *_siblings(initiative_id, parent_id),
        detail=FolderMessages.NAME_ALREADY_EXISTS,
    )
    folder = Folder(initiative_id=initiative_id, parent_id=parent_id, name=name)
    session.add(folder)
    await session.flush()
    return folder


async def update_folder(
    session: AsyncSession, folder: Folder, changes: dict[str, Any]
) -> None:
    """Rename a folder, move it into another (``None`` for the top), or both.
    A name typed is refused where a folder beside it has it; one that only
    moved is numbered."""
    initiative_id = folder.initiative_id
    await _take_turns(session, initiative_id)
    await get_folder(session, folder.id)
    parent_id = changes.get("parent_id", folder.parent_id)
    moved = parent_id != folder.parent_id
    if moved and parent_id is not None:
        await get_folder(session, parent_id, initiative_id=initiative_id)
        tree = await _tree(session, initiative_id)
        levels = tree.levels(folder.id)
        if any(parent_id in level for level in levels):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=FolderMessages.INSIDE_ITSELF,
            )
        if tree.depth(parent_id) + len(levels) > MAX_DEPTH:
            raise _too_deep()
    there = (*_siblings(initiative_id, parent_id), Folder.id != folder.id)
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
    file_ids: Sequence[int],
    initiative_id: int,
    folder_id: int | None,
) -> None:
    """Put files of the initiative in a folder, or in none."""
    if not file_ids:
        return
    if folder_id is None:
        await session.exec(
            delete(FolderFile).where(ids_in(col(FolderFile.file_id), file_ids))
        )
        return
    placing = insert(FolderFile).values(
        [
            {"file_id": i, "folder_id": folder_id, "initiative_id": initiative_id}
            for i in file_ids
        ]
    )
    await session.exec(
        placing.on_conflict_do_update(
            index_elements=["file_id"], set_={"folder_id": folder_id}
        )
    )


async def place_new(session: AsyncSession, file: File, folder_id: int | None) -> None:
    """Put a file just made in the folder it was made in. A folder gone by
    then leaves it in none, rather than losing it."""
    if folder_id is None:
        return
    await _take_turns(session, file.initiative_id)
    if folder_id in (await _tree(session, file.initiative_id)).parents:
        await _put(session, [file.id], file.initiative_id, folder_id)


async def restore_folder(session: AsyncSession, folder: Folder) -> Folder:
    """Make a folder a backup holds, numbered where its name is taken."""
    await _take_turns(session, folder.initiative_id)
    if (await _tree(session, folder.initiative_id)).depth(
        folder.parent_id
    ) >= MAX_DEPTH:
        raise _too_deep()
    (folder.name,) = await numbered_names(
        session,
        Folder.name,
        [folder.name],
        *_siblings(folder.initiative_id, folder.parent_id),
    )
    session.add(folder)
    await session.flush()
    return folder


async def _number(session: AsyncSession, files: Sequence[File], *there: Any) -> None:
    """Rename those of ``files`` whose name a file ``there`` has, as a move
    into a folder on a desktop does."""
    names = await numbered_names(session, File.name, [f.name for f in files], *there)
    for file, name in zip(files, names):
        if file.name != name:
            file.name = name
            file.updated_at = datetime.now(UTC)
            session.add(file)


async def move_files(
    session: AsyncSession,
    files: Iterable[File],
    initiative_id: int,
    folder_id: int | None,
) -> None:
    """Move files of the initiative, which the caller has checked may be
    edited, into a folder, or out of the one they are in."""
    await _take_turns(session, initiative_id)
    if folder_id is not None:
        await get_folder(session, folder_id, initiative_id=initiative_id)
    by_id = {file.id: file for file in files}
    held = dict(
        (
            await session.exec(
                select(FolderFile.file_id, FolderFile.folder_id).where(
                    ids_in(col(FolderFile.file_id), list(by_id))
                )
            )
        ).all()
    )
    moving = [file for i, file in by_id.items() if held.get(i) != folder_id]
    await _number(session, moving, *beside(initiative_id, folder_id))
    await session.flush()
    await _put(session, [file.id for file in moving], initiative_id, folder_id)


async def delete_folder(
    session: AsyncSession, folder: Folder, *, context: ActorContext
) -> None:
    """Send a folder to the trash with everything in it the deleter may
    delete. What they may not (a file that is not theirs to delete, one the
    platform holds, a folder they are not shown) moves up to where the folder
    was first, and stays."""
    initiative_id, parent_id = folder.initiative_id, folder.parent_id
    await _take_turns(session, initiative_id)
    await get_folder(session, folder.id)
    tree = await _tree(session, initiative_id)
    shown = await _shown(session, initiative_id)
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

    placed = ids_in(col(FolderFile.folder_id), going)
    rows = (
        await session.exec(
            select(File.id, File.actions).where(  # type: ignore[attr-defined]
                col(File.id).in_(select(FolderFile.file_id).where(placed))
            )
        )
    ).all()
    deletable = [i for i, actions in rows if Action.delete.value in (actions or ())]
    editable = [
        i
        for i, actions in rows
        if i not in set(deletable) and Action.edit.value in (actions or ())
    ]
    if editable:
        files = await session.exec(select(File).where(ids_in(col(File.id), editable)))
        await _number(session, files.all(), *beside(initiative_id, parent_id))
        await session.flush()
    # A file already in the trash keeps its place, to be put back in.
    up = and_(
        placed,
        ~ids_in(col(FolderFile.file_id), deletable),
        ~exists().where(
            _FILES.c.id == FolderFile.file_id, _FILES.c.deleted_at.is_not(None)
        ),
    )
    await session.exec(
        delete(FolderFile).where(up)
        if parent_id is None
        else update(FolderFile).where(up).values(folder_id=parent_id)
    )
    await trash(session, folder, deleted_by_user_id=context.user_id)
    for file_id in deletable:
        post_commit.after_commit(
            session,
            partial(sockets.signal, context.guild_id, Tool.file, file_id, "deleted"),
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


async def rehome(session: AsyncSession, row: File | Folder) -> None:
    """Before a file or a folder comes out of the trash on its own: put it in
    the folder it was in, or the nearest one above still there, numbered where
    its name was taken since."""
    initiative_id = row.initiative_id
    await _take_turns(session, initiative_id)
    if isinstance(row, File):
        held = await folder_of(session, row.id)
        live = await _nearest_live(session, initiative_id, held)
        if live != held:
            await _put(session, [row.id], initiative_id, live)
        there = (*beside(initiative_id, live), File.id != row.id)
    else:
        held = row.parent_id
        live = await _nearest_live(session, initiative_id, held)
        there = (*_siblings(initiative_id, live), Folder.id != row.id)
    (name,) = await numbered_names(session, type(row).name, [row.name], *there)
    if name == row.name and (live == held or isinstance(row, File)):
        return
    # A row in the trash takes no writes but the ones that restore it.
    await raise_flag(session, gucs.RESTRUCTURING)
    row.name = name
    if isinstance(row, Folder):
        row.parent_id = live
    session.add(row)
    await session.flush()
    await raise_flag(session, gucs.RESTRUCTURING, False)
