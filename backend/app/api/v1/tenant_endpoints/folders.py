"""Folders: where the files of an initiative's Files are kept.

A folder has no sharing. A person is shown the folders holding a file they can
open, at any depth, and the empty ones; any other is not found on every route
here (``app.services.tenant.folders``). Making, renaming, moving and deleting
one takes the initiative role's right to create files, and moving a file into
or out of one the right to edit that file besides. What is in a folder is
listed by the Files list itself (``GET /files?folder_id=``).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import col, select

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    CurrentUser,
    GuildContextDep,
    RLSSessionDep,
    plugin_scope,
)
from app.core.messages import FolderMessages
from app.core.tools import Tool
from app.db.query import ids_in
from app.models.tenant.file import File
from app.schemas.kinds import BulkResponse
from app.schemas.query import ItemList
from app.schemas.tenant.folder import (
    FolderCreate,
    FolderFilesMove,
    FolderRead,
    FolderUpdate,
)
from app.services.tenant import files as files_service
from app.services.tenant import folders as folders_service

router = APIRouter(route_class=ActorRoute)

#: A folder is part of Files, so a plug-in reaches it with the files scopes.
FilesRead = Annotated[ActorContext, Depends(plugin_scope("files:read"))]
FilesWrite = Annotated[ActorContext, Depends(plugin_scope("files:write"))]


@router.get("", response_model=ItemList[FolderRead])
async def list_folders(
    session: ActorSessionDep,
    guild_context: FilesRead,
    initiative_id: int = Query(),
) -> ItemList[FolderRead]:
    """The initiative's folders the caller is shown, by name: those with a
    file they can open in them or in a folder under them, and the empty ones.
    One flat list, each naming the folder it is in."""
    rows = await folders_service.list_folders(session, initiative_id)
    return ItemList(items=[FolderRead.model_validate(row) for row in rows])


@router.post("", response_model=FolderRead, status_code=status.HTTP_201_CREATED)
async def create_folder(
    payload: FolderCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> FolderRead:
    """Make an empty folder. Takes the initiative role's right to create
    files."""
    initiative = await resource_access.prepare_create(
        session, Tool.file, payload.initiative_id, current_user, guild_context
    )
    folder = await folders_service.create_folder(
        session, initiative.id, payload.name.strip(), payload.parent_id
    )
    await session.commit()
    return FolderRead.model_validate(folder)


# Before the folder's own routes, so ``files`` is never read as a folder's id.
@router.put("/files", response_model=BulkResponse)
async def move_files_to_folder(
    payload: FolderFilesMove,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> BulkResponse:
    """Put files in a folder of their initiative, or in none. A file is in one
    folder at most, so it leaves the one it was in. One moved beside a file of
    the same name is numbered: ``Notes (1)``."""
    ids = list(dict.fromkeys(payload.file_ids))
    files = (
        await session.exec(
            select(File)
            .where(ids_in(col(File.id), ids))
            .options(*files_service.list_loader_options())
        )
    ).all()
    if len(files) != len(ids):
        raise Tool.file.not_found()
    for file in files:
        resource_access.authorize(
            Tool.file, file, current_user, access="write", context=guild_context
        )
    initiative_id, *others = {file.initiative_id for file in files}
    if others:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=FolderMessages.ONE_INITIATIVE,
        )
    await resource_access.prepare_create(
        session, Tool.file, initiative_id, current_user, guild_context
    )
    await folders_service.move_files(session, files, initiative_id, payload.folder_id)
    await session.commit()
    return BulkResponse(updated_count=len(files))


@router.patch("/{folder_id}", response_model=FolderRead)
async def update_folder(
    folder_id: int,
    payload: FolderUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> FolderRead:
    """Rename a folder, or move it with everything in it. A folder goes
    neither into itself nor into one under it."""
    folder = await folders_service.get_folder(session, folder_id)
    await resource_access.prepare_create(
        session, Tool.file, folder.initiative_id, current_user, guild_context
    )
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("name") is not None:
        changes["name"] = changes["name"].strip()
    await folders_service.update_folder(session, folder, changes)
    await session.commit()
    return FolderRead.model_validate(folder)


@router.delete("/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_folder(
    folder_id: int,
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: GuildContextDep,
) -> None:
    """Send a folder to the trash with the folders and files in it. A file the
    caller may not delete stays in Files, in the folder this one was in.
    Restoring the folder brings back what went with it. A person's to do, not
    an installed plug-in's."""
    folder = await folders_service.get_folder(session, folder_id)
    await resource_access.prepare_create(
        session, Tool.file, folder.initiative_id, current_user, guild_context
    )
    await folders_service.delete_folder(session, folder, context=guild_context)
    await session.commit()
