import asyncio
import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Body,
    Depends,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi import (
    File as FormFile,
)
from fastapi.responses import Response
from sqlalchemy import text
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    AIRequestDep,
    CommunityIdPath,
    GuildAccessError,
    GuildContextDep,
    IncludeDeletedDep,
    RLSSessionDep,
    SessionDep,
    UploadUserDep,
    establish_guild_access,
    get_current_active_user,
    plugin_scope,
)
from app.core.body_limit import max_document_body
from app.core.file_types import (
    FileKind,
    FileType,
    is_stored,
    spec_of,
    type_of_media,
    types_of_kind,
)
from app.core.image_headers import read_image_header
from app.core.messages import (
    CommonMessages,
    FileMessages,
)
from app.core.rate_limit import limiter
from app.core.search import SearchEntityType
from app.core.tools import Tool
from app.db.session import require_actor_context
from app.models.platform.notification import NotificationType
from app.models.platform.user import User
from app.models.tenant.collection import CollectionFile
from app.models.tenant.file import (
    File,
    FileVersion,
)
from app.schemas.ai_generation import AIStreamEvent
from app.schemas.tenant.file import (
    FileCreate,
    FileRead,
    FileSummary,
    FileUpdate,
    FileVersionRead,
    SpreadsheetImportRead,
    serialize_file,
)
from app.schemas.tenant.resource_grant import initiative_readable
from app.schemas.tenant.tool import serialize_tool
from app.services import ai_generation, reachability, resumable, storage_config
from app.services import notifications as notifications_service
from app.services.permissions import Action
from app.services.storage import (
    INLINE_UPLOAD_TYPES,
    USER_CONTENT_CSP,
    build_upload_response,
    get_guild_storage,
    requested_range,
)
from app.services.tenant import attachments as attachments_service
from app.services.tenant import (
    body_states,
    content_references,
    file_conversion,
    file_versions,
    spreadsheet_import,
    thumbnails,
    tool_listing,
)
from app.services.tenant import comments as comments_service
from app.services.tenant import files as files_service
from app.services.tenant import metadata as metadata_service
from app.services.tenant import ownership as ownership_service
from app.services.tenant import tags as tags_service
from app.services.tenant.collaboration import (
    collaboration_manager,
    content_version,
    current_content,
    keep_after_commit,
    saved_state,
    versioned,
)
from app.services.tenant.names import ensure_name_free
from app.services.tenant.relationships import Endpoint

logger = logging.getLogger(__name__)


router = APIRouter(route_class=ActorRoute)

#: The routes an installed plug-in may call, under the files scopes.
FilesRead = Annotated[ActorContext, Depends(plugin_scope("files:read"))]
FilesWrite = Annotated[ActorContext, Depends(plugin_scope("files:write"))]


def _shown_as_is(content_type: str | None) -> bool:
    """Whether the browser draws a file of this type itself, with nothing in
    it acting as a page: a picture, a PDF in its own viewer, audio, video."""
    media = (content_type or "").lower()
    return (
        media in INLINE_UPLOAD_TYPES
        or media == "application/pdf"
        or media.startswith(("audio/", "video/"))
    )


def _file_download_response(
    *, guild_id: int, version: FileVersion, inline: bool, request: Request
) -> Response:
    """Build a hardened download response for one version's stored file.

    Shared by the current-file download and the per-version download so the
    response hardening can't drift between the two endpoints. A type the
    browser would render as a page is sandboxed (:data:`USER_CONTENT_CSP`),
    framed only by the in-app viewer, and downloaded rather than opened when
    its link is followed as a page (``Sec-Fetch-Dest: document``). Serves
    through the guild's storage backend via :func:`build_upload_response`, the
    range of bytes the request asks for where it asks for one.
    """
    fetch_dest = request.headers.get("sec-fetch-dest")
    content_type = version.file_content_type
    original_filename = version.original_filename
    filename = version.file_url.split("/")[-1]
    blob = get_guild_storage(guild_id).open_readable(
        filename, byte_range=requested_range(request.headers.get("range"))
    )
    if blob is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)

    headers: dict[str, str] = {"X-Content-Type-Options": "nosniff"}
    if not _shown_as_is(content_type):
        inline = inline and fetch_dest != "document"
        headers["Content-Security-Policy"] = USER_CONTENT_CSP
        if inline:
            # X-Frame-Options set here overrides the SecurityHeadersMiddleware
            # global DENY (it uses setdefault); frame-ancestors is the CSP
            # equivalent.
            headers["Content-Security-Policy"] += "; frame-ancestors 'self'"
            headers["X-Frame-Options"] = "SAMEORIGIN"

    if inline:
        return build_upload_response(blob, media_type=content_type, headers=headers)
    return build_upload_response(
        blob, filename=original_filename or filename, headers=headers
    )


def visible_file_conditions(
    context: ActorContext,
    user_id: int | None,
    *,
    initiative_id: int | None = None,
    search: str | None = None,
    tag_ids: list[int] | None = None,
    untagged: bool | None = None,
    is_template: bool | None = None,
    file_type: FileType | None = None,
    kind: FileKind | None = None,
    collection_id: int | None = None,
):
    """WHERE conditions for visible-file queries — the list and the tag
    counts beside it, so the sidebar's numbers match the rows under them.

    The guild, the files switch, sharing, the search box and the tag filter
    are the shared set (:func:`tool_listing.base_conditions`); the rest are the
    file list's own. The archive answer is the caller's, since the tag
    counts take their own ``archived`` parameter.
    """
    conditions = tool_listing.base_conditions(
        Tool.file,
        File,
        user_id,
        context=context,
        initiative_id=initiative_id,
        search=search,
        tag_ids=tag_ids,
    )

    if is_template is not None:
        conditions.append(File.is_template == is_template)

    if file_type is not None:
        conditions.append(File.file_type == file_type)

    if kind is not None:
        conditions.append(File.file_type.in_([t.value for t in types_of_kind(kind)]))

    if untagged:
        conditions.append(
            tags_service.untagged_clause(
                tags_service.TOOL_TAG_LINKS[Tool.file], File.id
            )
        )

    if collection_id is not None:
        conditions.append(
            col(File.id).in_(
                select(CollectionFile.file_id).where(
                    CollectionFile.collection_id == collection_id
                )
            )
        )

    return conditions


async def serialize_file_page(
    session: AsyncSession,
    user_id: int | None,
    files: list[File],
    schema: type[FileSummary] = FileSummary,
) -> list[FileSummary]:
    """Serialize one page of files — the rows a file list answers with.

    Everything a card shows beyond the row itself (its tags, its comment count)
    is a grouped query over the whole page, run
    once here rather than per row. The order is already settled by the caller
    and is preserved.

    Both file lists run this: the guild-wide one through
    ``tool_lists.TOOL_LISTS``, and the cross-guild ``/me/files`` through
    ``me_tools.MY_TOOL_LISTS``; a collection's, in its own ``schema``.
    """
    await tags_service.annotate_tags(session, files)
    await metadata_service.annotate_properties(session, files)
    await comments_service.annotate_comment_counts(session, files, kind="file")
    await ownership_service.annotate_owner_plugins(session, files)
    context = require_actor_context(session)
    return [
        serialize_tool(schema, file, context=context, user_id=user_id) for file in files
    ]


@router.post("/", response_model=FileRead, status_code=status.HTTP_201_CREATED)
@max_document_body
async def create_file(
    file_in: FileCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> FileRead:
    resource_access.refuse_plugin_sharing(guild_context, file_in, "grants")
    initiative = await resource_access.prepare_create(
        session, Tool.file, file_in.initiative_id, current_user, guild_context
    )
    name = file_in.name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.NAME_REQUIRED,
        )

    await ensure_name_free(
        session,
        File.name,
        name,
        File.initiative_id == initiative.id,
        detail=FileMessages.NAME_ALREADY_EXISTS,
    )

    normalized_content = files_service.normalize_file_content(
        file_in.content,
        file_type=file_in.file_type,
    )

    file = File(
        name=name,
        initiative_id=initiative.id,
        file_type=file_in.file_type,
        content=normalized_content,
        featured_image_url=file_in.featured_image_url,
        is_template=file_in.is_template,
    )
    session.add(file)
    await session.flush()

    await resource_access.grant_initial_sharing(
        session,
        guild_context,
        Tool.file,
        user=current_user,
        resource_id=file.id,
        initiative_id=initiative.id,
        payload=file_in,
        grants=file_in.grants,
    )

    # What the new body points at becomes `references` edges.
    await content_references.sync_for_entity(
        session,
        Endpoint(SearchEntityType.file, file.id),
        body=file.content,
        author_id=guild_context.user_id,
    )
    await attachments_service.claim_uploads(session, file)

    await metadata_service.write_on_create(session, file, file_in.properties)
    await session.commit()
    return await read_after_write(session, file.id, current_user, guild_context)


@router.post("/upload", response_model=FileRead, status_code=status.HTTP_201_CREATED)
async def upload_file(
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
    name: str = Form(...),
    initiative_id: int = Form(...),
    upload: UploadFile | None = FormFile(None, alias="file"),
    upload_id: str | None = Form(None),
) -> FileRead:
    """Upload a file: sent with the request as ``file``, or sent in pieces
    before it as a resumable upload, named by ``upload_id``."""
    initiative = await resource_access.prepare_create(
        session, Tool.file, initiative_id, current_user, guild_context
    )
    name = name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.NAME_REQUIRED,
        )
    await ensure_name_free(
        session,
        File.name,
        name,
        File.initiative_id == initiative.id,
        detail=FileMessages.NAME_ALREADY_EXISTS,
    )
    stored = await _store_file(
        session, guild_context, upload, upload_id, initiative_id=initiative.id
    )

    file = File(
        name=name,
        initiative_id=initiative.id,
        content={},  # An uploaded file has no content of its own
        file_type=type_of_media(stored["file_content_type"]),
    )
    session.add(file)
    await session.flush()

    await resource_access.grant_initial_sharing(
        session,
        guild_context,
        Tool.file,
        user=current_user,
        resource_id=file.id,
        initiative_id=initiative.id,
        payload=None,
        grants=initiative_readable(),
    )
    # The grants land before the version row: writing a version is the
    # file owner's to do, and the uploader is its owner only once the
    # grant exists.
    await session.flush()

    version = await file_versions.add_version(session, file, **stored)
    await file_versions.commit_version(session, guild_context.guild_id, version)
    return await read_after_write(session, file.id, current_user, guild_context)


async def _store_file(
    session: AsyncSession,
    guild_context: ActorContext,
    upload: UploadFile | None,
    upload_id: str | None,
    *,
    initiative_id: int,
    keep_kind: FileKind | None = None,
) -> dict[str, Any]:
    """Store the file sent with the request, or take the one sent in pieces
    before it (``upload_id``, ``app.services.resumable``); check it, and
    return the version columns it was stored as. ``keep_kind`` refuses a file
    of another kind."""
    if (upload is None) == (upload_id is None):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.INVALID_FILE,
        )
    guild_id = guild_context.guild_id
    # Pick up a backend/credential change saved in another worker before writing.
    await storage_config.ensure_storage_config_fresh(session)
    contents = b""
    try:
        if upload_id is not None:
            staged = await resumable.take(
                session,
                guild_id,
                upload_id,
                purpose="file",
                user_id=guild_context.user_id,
                initiative_id=initiative_id,
            )
            mime_type = await asyncio.to_thread(
                attachments_service.validate_stored,
                guild_id,
                staged.staging_key,
                staged.length,
                staged.filename,
            )
            original_filename, size = staged.filename, staged.length
        else:
            assert upload is not None
            # Read the body with a hard cap so an over-limit upload is
            # rejected before the whole payload is buffered into memory.
            contents = await attachments_service.read_upload_bounded(
                upload, attachments_service.MAX_FILE_SIZE
            )
            mime_type, extension = attachments_service.validate_file(
                content=contents, filename=upload.filename
            )
            original_filename, size = upload.filename, len(contents)
    except attachments_service.FileTooLargeError:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=FileMessages.FILE_TOO_LARGE,
        )
    except attachments_service.RefusedFileTypeError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.TYPE_NOT_ALLOWED,
        )
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.INVALID_FILE,
        )
    if keep_kind is not None and spec_of(type_of_media(mime_type)).kind != keep_kind:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.VERSION_TYPE_MISMATCH,
        )
    if upload_id is not None:
        # Kept where it was staged; its room was held from the moment the
        # upload was created.
        file_url = attachments_service.record_upload(
            session,
            guild_id=guild_id,
            filename=staged.staging_key,
            size=size,
            content_type=mime_type,
            content_hash=None,
            initiative_id=initiative_id,
        )
    else:
        await attachments_service.enforce_storage_quota(
            session, guild_id=guild_id, incoming_bytes=size
        )
        file_url = await attachments_service.store_upload(
            session,
            guild_id=guild_id,
            filename=attachments_service.new_upload_filename(extension),
            data=contents,
            content_type=mime_type,
            initiative_id=initiative_id,
        )
    return {
        "file_url": file_url,
        "file_content_type": mime_type,
        "file_size": size,
        "original_filename": original_filename,
    }


@router.post(
    "/{file_id}/versions",
    response_model=FileVersionRead,
    status_code=status.HTTP_201_CREATED,
)
async def upload_file_version(
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
    file_id: int,
    upload: UploadFile | None = FormFile(None, alias="file"),
    upload_id: str | None = Form(None),
) -> FileVersionRead:
    """Upload a new version of an uploaded file, sent as ``file`` or as a
    resumable upload named by ``upload_id``. Requires write access."""
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context, access="write"
    )
    # Held until the version commits and read fresh once held, so a file
    # converted meanwhile takes no version, and a conversion that starts now
    # waits and converts this one.
    await session.exec(
        select(File)
        .where(File.id == file.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not is_stored(file.file_type):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.NOT_AN_UPLOADED_FILE,
        )
    # A new version keeps the kind of the one it replaces: a picture stays a
    # picture, though a PNG may become a JPEG.
    stored = await _store_file(
        session,
        guild_context,
        upload,
        upload_id,
        initiative_id=file.initiative_id,
        keep_kind=spec_of(file.file_type).kind,
    )
    version = await file_versions.add_version(session, file, **stored)
    await file_versions.commit_version(
        session,
        guild_context.guild_id,
        version,
        conflict=True,
    )
    # Its author is the database's to stamp, so it is read back.
    await session.refresh(version)
    return file_versions.read(FileVersionRead, version, file)


@router.post("/{file_id}/convert", response_model=FileRead)
async def convert_file(
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    file_id: int,
) -> FileRead:
    """Convert an uploaded file to edit it: it becomes the editor's own type
    its type converts to (``converts_to``), keeping its id, name, sharing,
    tags, comments and links, and its uploaded versions go. Requires write
    access."""
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context, access="write"
    )
    gone, pictures = await file_conversion.convert(
        session, guild_context.guild_id, file
    )
    try:
        await session.commit()
    except Exception as failed:
        await session.rollback()
        file_versions.discard_orphans(guild_context.guild_id, pictures, failed)
        raise
    for version in gone:
        await file_versions.release_files(guild_context.guild_id, version)
    return await read_after_write(session, file.id, current_user, guild_context)


#: The largest frame a browser may send as a video's thumbnail.
MAX_FRAME_BYTES = 2 * 1024 * 1024
#: The formats a frame may come in.
_FRAME_TYPES = frozenset({"image/png", "image/jpeg", "image/webp"})


@router.put(
    "/{file_id}/versions/{version_id}/thumbnail",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def put_video_thumbnail(
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    file_id: int,
    version_id: int,
    upload: UploadFile = FormFile(..., alias="file"),
) -> None:
    """Give a video version its thumbnail: a frame the browser drew from it.
    Requires write access. Taken once, for a video version that has none,
    and drawn again on the server like any picture."""
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context, access="write"
    )
    version = (
        await session.exec(
            select(FileVersion)
            .where(FileVersion.id == version_id, FileVersion.file_id == file.id)
            .with_for_update()
            # Read as it stands once the lock is held: a frame another editor
            # sent first counts.
            .execution_options(populate_existing=True)
        )
    ).first()
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=CommonMessages.VERSION_NOT_FOUND,
        )
    if (
        spec_of(type_of_media(version.file_content_type)).kind is not FileKind.video
        or version.thumbnail_url is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=FileMessages.THUMBNAIL_NOT_WANTED,
        )
    try:
        frame = await attachments_service.read_upload_bounded(upload, MAX_FRAME_BYTES)
    except attachments_service.FileTooLargeError:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=FileMessages.FILE_TOO_LARGE,
        )
    header = read_image_header(frame)
    picture_format = (
        spec_of(type_of_media(header.content_type)).picture_format
        if header is not None and header.content_type in _FRAME_TYPES
        else None
    )
    if picture_format is None or not await thumbnails.take_frame(
        session,
        guild_context.guild_id,
        version,
        file.initiative_id,
        frame,
        picture_format,
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.INVALID_FILE,
        )
    await session.commit()


@router.get("/{file_id}/versions", response_model=list[FileVersionRead])
async def list_file_versions(
    file_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> list[FileVersionRead]:
    """List all stored versions of an uploaded file, newest first. Read access."""
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context
    )
    if not is_stored(file.file_type):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.NOT_AN_UPLOADED_FILE,
        )

    return [
        file_versions.read(FileVersionRead, version, file)
        for version in await file_versions.versions_newest_first(session, file)
    ]


@router.delete(
    "/{file_id}/versions/{version_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_file_version(
    file_id: int,
    version_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> None:
    """Delete a version of an uploaded file. Owner only. Deleting the current
    version promotes the previous one; deleting the last version is blocked."""
    file = await resource_access.load_authorized(
        session,
        Tool.file,
        file_id,
        current_user,
        guild_context,
        action=Action.delete,
    )
    if not is_stored(file.file_type):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.NOT_AN_UPLOADED_FILE,
        )
    deleted = await file_versions.delete_version(session, file, version_id)
    await session.commit()
    await file_versions.release_files(guild_context.guild_id, deleted)


@router.get("/{file_id}", response_model=FileRead)
async def read_file(
    file_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesRead,
    include_deleted: IncludeDeletedDep = False,
    include_content: Annotated[
        bool,
        Query(
            description=(
                "Include the file body. Pass false for the metadata alone —"
                " a file's body is the largest thing this API returns, and a"
                " caller reacting to a change (a name, a tag, a property) does"
                " not need it. Everything else is unchanged."
            )
        ),
    ] = True,
) -> FileRead:
    file = await resource_access.load_authorized(
        session,
        Tool.file,
        file_id,
        current_user,
        guild_context,
        access="read",
        hydrated=True,
    )
    read = serialize_file(
        file,
        user_id=guild_context.user_id,
        include_content=include_content,
        context=guild_context,
    )
    if not include_content:
        return read
    return await versioned(read, guild_context.guild_id, SearchEntityType.file.value)


@router.patch("/{file_id}", response_model=FileRead)
@max_document_body
async def update_file(
    file_id: int,
    file_in: FileUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> FileRead:
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context, access="write"
    )
    updated = False
    update_data = file_in.model_dump(exclude_unset=True)
    replaces_suggestions = update_data.pop("replaces_suggestions", False)
    removed_upload_urls: set[str] = set()
    released: set[str] = set()
    previous_featured_url = file.featured_image_url

    if "name" in update_data:
        name = (update_data["name"] or "").strip()
        if not name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=FileMessages.NAME_REQUIRED,
            )
        await ensure_name_free(
            session,
            File.name,
            name,
            File.initiative_id == file.initiative_id,
            File.id != file.id,
            detail=FileMessages.NAME_ALREADY_EXISTS,
        )
        file.name = name
        updated = True

    content_updated = False
    room = (
        collaboration_manager.live_room(
            guild_context.guild_id, SearchEntityType.file.value, file.id
        )
        if "content" in update_data
        else None
    )
    version = update_data.get("content_version")
    if room is not None and (version is None or not room.renders_content):
        # A live room is the writer of both of the file's views. A body
        # that names no version may describe one the session has moved on
        # from, and a body the browser renders is reconciled by its editors,
        # so either is refused rather than taken and reported as saved.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=CommonMessages.LIVE_SESSION_OWNS_CONTENT,
        )
    if room is not None:
        # The writer read what the session holds now: the change goes into
        # it, reaches the open editors, and is saved with their edits.
        live_content = files_service.normalize_file_content(
            update_data["content"], file_type=file.file_type
        )
        if not await room.write(
            live_content,
            version,
            user_id=guild_context.user_id,
            replaces_suggestions=replaces_suggestions,
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=CommonMessages.CONTENT_CHANGED,
            )
        updated = True
    elif "content" in update_data:
        # Locked until this write commits, so a write naming the same version
        # reads this one's content.
        await session.refresh(file, ["content"], with_for_update=True)
        if version is not None and content_version(file.content) != version:
            # The writer says which content it changed. Anything since would
            # be undone by writing this whole body over it, so the write is
            # refused and the writer reads again.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=CommonMessages.CONTENT_CHANGED,
            )
        previous_content_urls = attachments_service.extract_upload_urls(file.content)
        file.content = files_service.normalize_file_content(
            update_data["content"],
            file_type=file.file_type,
        )
        new_content_urls = attachments_service.extract_upload_urls(file.content)
        removed_upload_urls.update(previous_content_urls - new_content_urls)
        # No room is live, so this edit is the newest thing about the
        # file. Its stored Yjs state has it written in, so the next
        # session opens on it with its history.
        body = body_states.for_kind(file.file_type)
        if body is not None:
            await session.refresh(file, ["yjs_state"])
            file.yjs_state = await saved_state(
                body,
                file.yjs_state,
                file.content,
                replaces_suggestions=replaces_suggestions,
            )
            file.content = await body_states.saved_content(
                body, file.yjs_state, file.content
            )
            if file.yjs_state is not None:
                keep_after_commit(
                    session,
                    guild_context.guild_id,
                    SearchEntityType.file.value,
                    file.id,
                    file.yjs_state,
                )
        else:
            file.yjs_state = None
        content_updated = True
        updated = True

    if "featured_image_url" in update_data:
        file.featured_image_url = update_data["featured_image_url"]
        if previous_featured_url and previous_featured_url != file.featured_image_url:
            removed_upload_urls.add(previous_featured_url)
        updated = True

    if "is_template" in update_data:
        file.is_template = bool(update_data["is_template"])
        updated = True

    if "theme" in update_data:
        file.theme = file_in.theme.model_dump() if file_in.theme else None
        updated = True

    if "current_version_id" in update_data:
        if not is_stored(file.file_type):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=FileMessages.NOT_AN_UPLOADED_FILE,
            )
        await file_versions.show_version(
            session, file, update_data["current_version_id"]
        )
        updated = True

    if updated:
        file.updated_at = datetime.now(UTC)
        session.add(file)
        if content_updated:
            await content_references.sync_for_entity(
                session,
                Endpoint(SearchEntityType.file, file.id),
                body=file.content,
                author_id=guild_context.user_id,
            )
        await attachments_service.claim_uploads(session, file)
        # What the edit took out goes once nothing else shows it. An installed
        # plug-in does not manage the community's uploads; what its edit let go of
        # stays for a person to clear.
        await session.commit()
        if current_user is not None and removed_upload_urls:
            released = await attachments_service.release_unshown(
                guild_context.guild_id, removed_upload_urls
            )
        # Invalidate any in-memory collaboration room so the next session
        # loads fresh state from the database. If a room has active
        # collaborators their in-memory state wins until they disconnect.
        if content_updated:
            await collaboration_manager.invalidate_room_if_empty(
                guild_context.guild_id, SearchEntityType.file.value, file.id
            )
    attachments_service.delete_blobs(guild_context.guild_id, released)
    return await read_after_write(session, file.id, current_user, guild_context)


@router.post("/{file_id}/mentions", status_code=status.HTTP_204_NO_CONTENT)
async def notify_mentions(
    file_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    mentioned_user_ids: list[int] = Body(..., embed=True),
) -> None:
    """Notify users that they were mentioned in a file."""
    if not mentioned_user_ids:
        return
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context, access="write"
    )
    name = await notifications_service.actor_name(session, current_user)
    await notifications_service.notify(
        session,
        NotificationType.mention,
        mentioned_user_ids,
        about=(Tool.file.value, file.id),
        key="mention.file",
        values={"actor": name, "file": file.name},
        data={
            "entity_type": Tool.file.value,
            "entity_id": file.id,
            "mentioned_by_name": name,
            "mentioned_by_id": current_user.id,
        },
        actor=current_user,
        # The editor reports mentions as it saves: an unread line absorbs the
        # next report rather than mailing again.
        rollup_key=f"file-body:{file.id}",
    )
    await session.commit()


@router.post(
    "/{file_id}/ai/summary",
    response_class=ai_generation.AIStreamResponse,
    dependencies=[AIRequestDep],
    responses={200: {"model": AIStreamEvent}},
)
async def generate_summary(
    file_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    fresh: ai_generation.FreshDep,
) -> ai_generation.AIStreamResponse:
    """A summary of a file, streamed as it is written.

    Requires read access to the file. Only works for files the editor
    writes (``lexical``).
    """
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context
    )
    if file.file_type != FileType.lexical:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.AI_NATIVE_ONLY,
        )
    await session.refresh(file, ["content"])
    content = await current_content(
        guild_context.guild_id, SearchEntityType.file.value, file.id, file.content
    )
    return ai_generation.AIStreamResponse(
        await ai_generation.summarize(
            session,
            current_user,
            guild_context.guild_id,
            title=file.name,
            content=content,
            target_type="file",
            target_id=file.id,
            initiative_id=file.initiative_id,
            fresh=fresh,
        )
    )


async def read_after_write(
    session: RLSSessionDep,
    file_id: int,
    user: User | None,
    guild_context: ActorContext,
    *,
    populate_existing: bool = False,
) -> FileRead:
    """The file a write answers with: re-read after the commit with
    everything a ``FileRead`` reads, and serialized. ``populate_existing``
    refreshes a copy already in the session.

    Registered in ``tool_lists.TOOL_LISTS`` so the shared sharing route
    (``tool_grants.py``) answers in this tool's own shape.
    """
    file = await files_service.get_file_hydrated(
        session, file_id, populate_existing=populate_existing
    )
    if not file:
        raise await reachability.missing_or_denied(
            Tool.file,
            file_id,
            guild_context.user_id,
            guild_context.guild_id,
        )
    return await versioned(
        serialize_file(file, user_id=guild_context.user_id, context=guild_context),
        guild_context.guild_id,
        SearchEntityType.file.value,
    )


async def _load_download_file(
    session: AsyncSession, current_user, guild_id: int, file_id: int
):
    """Load an uploaded ``File`` by id from the path-addressed guild schema,
    with the eager loads the access check needs.

    Downloads are served via iframe/window.open, which can't send headers, so
    the guild rides in the ``/c/{community_id}`` path segment and names exactly the
    schema to read. Access is re-validated here (membership or live PAM grant).
    Leaves the session routed into the guild so a follow-up version query runs
    in the same schema.

    Returns ``(file, context)`` — the standing the seam computed for this
    reader in that community — or ``(None, None)`` when there's no access, no
    schema, or no such file in the addressed guild. All of those are an
    indistinguishable 404 to the caller, so existence is never confirmed across
    guilds.
    """
    from app.db.schema_provisioning import guild_schema_name

    # If the guild schema/role isn't provisioned, establish_guild_access would
    # fault rather than 404. The catalog answers
    # this for any login.
    schema_exists = (
        await session.exec(
            text("SELECT 1 FROM pg_namespace WHERE nspname = :ns"),
            params={"ns": guild_schema_name(int(guild_id))},
        )
    ).first()
    if schema_exists is None:
        return None, None

    # Route into the guild through the single entry point — same resolution and
    # applied context (membership / live PAM / break-glass, then SET ROLE +
    # standing) as REST and the realtime sockets, on the request login, so the
    # row arrives with the level this reader holds on it.
    try:
        ctx = await establish_guild_access(session, current_user, int(guild_id))
    except GuildAccessError:
        return None, None

    return await files_service.get_file_for_grants(session, file_id), ctx


@router.get("/{file_id}/download", include_in_schema=False)
@limiter.limit("30/minute")
async def download_file(
    request: Request,
    guild_id: CommunityIdPath,
    file_id: int,
    current_user: UploadUserDep,
    # SessionDep (not RLSSessionDep) because the loader routes the session
    # into the path-addressed guild's schema itself after validating access.
    session: SessionDep,
    inline: bool = False,
) -> Response:
    """Download an uploaded file — requires read permission on the file."""
    file, context = await _load_download_file(session, current_user, guild_id, file_id)
    if file is None:
        raise await reachability.missing_or_denied(
            Tool.file,
            file_id,
            int(current_user.id),
            int(guild_id),
        )
    version = file.current_version
    if not is_stored(file.file_type) or version is None:
        raise Tool.file.not_found()

    resource_access.authorize(
        Tool.file, file, current_user, access="read", context=context
    )

    logger.info(
        "file_download file_id=%d user=%d inline=%s",
        file_id,
        current_user.id,
        inline,
    )
    return _file_download_response(
        guild_id=guild_id,
        version=version,
        inline=inline,
        request=request,
    )


@router.get("/{file_id}/versions/{version_id}/download", include_in_schema=False)
@limiter.limit("30/minute")
async def download_file_version(
    request: Request,
    guild_id: CommunityIdPath,
    file_id: int,
    version_id: int,
    current_user: UploadUserDep,
    # Same rationale as download_file: the loader validates access
    # and routes the session into the path-addressed guild's schema.
    session: SessionDep,
    inline: bool = False,
) -> Response:
    """Download a specific stored version of an uploaded file — read permission."""
    file, context = await _load_download_file(session, current_user, guild_id, file_id)
    if file is None:
        raise await reachability.missing_or_denied(
            Tool.file,
            file_id,
            int(current_user.id),
            int(guild_id),
        )
    if not is_stored(file.file_type):
        raise Tool.file.not_found()

    resource_access.authorize(
        Tool.file, file, current_user, access="read", context=context
    )

    version_result = await session.exec(
        select(FileVersion).where(
            FileVersion.id == version_id,
            FileVersion.file_id == file_id,
        )
    )
    version = version_result.one_or_none()
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=CommonMessages.VERSION_NOT_FOUND,
        )

    logger.info(
        "file_version_download file_id=%d version_id=%d user=%d inline=%s",
        file_id,
        version_id,
        current_user.id,
        inline,
    )
    return _file_download_response(
        guild_id=guild_id,
        version=version,
        inline=inline,
        request=request,
    )


@router.post(
    "/{file_id}/spreadsheet/import",
    response_model=SpreadsheetImportRead,
)
async def import_spreadsheet_file(
    file_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    upload: UploadFile = FormFile(..., alias="file"),
) -> SpreadsheetImportRead:
    """Read a CSV/XLSX file into sheets, for the caller to add to this workbook.

    The file is the permission scope rather than the destination — nothing
    here writes to it. The sheets go back to the editor, which adds them to the
    live document in a single transaction, so the whole import is one thing to
    undo and peers receive it as one change.

    Parsing is server-side for the same reason rendering is: the workbook
    libraries are here, and the result goes through the same normalizer a
    created spreadsheet does, so an imported sheet is the same kind of object
    as any other.
    """
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context, access="write"
    )
    if file.file_type != FileType.sheet:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.SPREADSHEET_INVALID_PAYLOAD,
        )

    # Bounded read, so an over-sized file is refused before it is buffered.
    try:
        contents = await attachments_service.read_upload_bounded(
            upload, attachments_service.MAX_FILE_SIZE
        )
    except attachments_service.FileTooLargeError:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=FileMessages.FILE_TOO_LARGE,
        )

    # Parsing a workbook is CPU work, so it runs off the event loop.
    sheets = await asyncio.to_thread(
        spreadsheet_import.parse_spreadsheet_file, upload.filename or "", contents
    )

    return SpreadsheetImportRead(sheets=sheets)
