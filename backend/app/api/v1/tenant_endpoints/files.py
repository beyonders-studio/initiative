import asyncio
import logging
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
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from pydantic import TypeAdapter, ValidationError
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
    GuildContext,
    GuildContextDep,
    IncludeDeletedDep,
    RLSSessionDep,
    SessionDep,
    UploadUserDep,
    establish_guild_access,
    get_current_active_user,
    plugin_scope,
)
from app.api.refusals import (
    AI_PROVIDER_CODES,
    AI_SETUP_CODES,
    refuses,
)
from app.core.body_limit import max_document_body
from app.core.file_types import (
    FileKind,
    FileType,
    is_stored,
    spec_of,
    type_of_media,
    type_of_name,
    types_of_kind,
)
from app.core.image_headers import read_image_header
from app.core.messages import (
    AIMessages,
    AttachmentMessages,
    CommonMessages,
    FileMessages,
    FolderMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    PropertyMessages,
    QueryMessages,
    ResumableMessages,
    SharingMessages,
)
from app.core.rate_limit import limiter
from app.core.search import SearchEntityType
from app.core.tools import Tool
from app.db import post_commit
from app.db.query import ids_in
from app.db.session import require_actor_context
from app.models.platform.notification import NotificationType
from app.models.platform.user import User
from app.models.tenant.collection import CollectionFile
from app.models.tenant.file import (
    File,
    FileVersion,
)
from app.schemas.ai_generation import AIStreamEvent
from app.schemas.query import ItemList
from app.schemas.tenant.file import (
    FileConversionRead,
    FileConvert,
    FileCreate,
    FilePreviewRead,
    FileRead,
    FileSummary,
    FileUpdate,
    FileUploadSharing,
    FileVersionRead,
    SpreadsheetImportRead,
    serialize_file,
)
from app.schemas.tenant.resource_grant import ResourceGrantSchema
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
from app.services.tenant import comments as comments_service
from app.services.tenant import (
    content_references,
    file_conversion,
    file_versions,
    message_preview,
    spreadsheet_import,
    thumbnails,
    tool_listing,
)
from app.services.tenant import files as files_service
from app.services.tenant import folders as folders_service
from app.services.tenant import initiatives as initiatives_service
from app.services.tenant import ownership as ownership_service
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service
from app.services.tenant.collaboration import (
    current_content,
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
        raise Tool.file.not_found()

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
        blob,
        media_type=content_type,
        filename=original_filename or filename,
        headers=headers,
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
        conditions.append(
            ids_in(File.file_type, [t.value for t in types_of_kind(kind)])
        )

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
    await properties_service.annotate_properties(session, files)
    await comments_service.annotate_comment_counts(session, files, kind="file")
    await ownership_service.annotate_owner_plugins(session, files)
    context = require_actor_context(session)
    return [
        serialize_tool(schema, file, context=context, user_id=user_id) for file in files
    ]


@router.post(
    "",
    response_model=FileRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                FileMessages.NAME_REQUIRED,
                FileMessages.SMART_LINK_URL_INVALID,
                FileMessages.SMART_LINK_URL_REQUIRED,
                FileMessages.SPREADSHEET_INVALID_PAYLOAD,
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
            ],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                PluginMessages.SHARING_NOT_AVAILABLE,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [
                FolderMessages.NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
            ],
            409: [FileMessages.NAME_ALREADY_EXISTS],
            422: [
                CommonMessages.PERSON_CANNOT_READ,
                KindMessages.GRANTEE_LACKS_ACCESS,
                PluginMessages.REFERENCE_UNKNOWN,
                QueryMessages.SHEET_UNREADABLE,
                SharingMessages.PLUGIN_INSTALL_GRANT_NOT_SET_HERE,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
@max_document_body
async def create_file(
    file_in: FileCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> FileRead:
    """Create a file written in Initiative, with ``content`` as what it holds.
    ``POST /files/upload`` makes one from an uploaded file."""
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

    if file_in.folder_id is not None:
        await folders_service.get_folder(
            session,
            file_in.folder_id,
            tool=Tool.file,
            initiative_id=initiative.id,
        )
    await ensure_name_free(
        session,
        File.name,
        name,
        *folders_service.beside(initiative.id, file_in.folder_id),
        detail=FileMessages.NAME_ALREADY_EXISTS,
    )

    normalized_content = await asyncio.to_thread(
        files_service.normalize_file_content,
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

    await folders_service.place_new(
        session, Tool.file, file.id, file.initiative_id, file_in.folder_id
    )
    await session.commit()
    return await read_after_write(session, file.id, current_user, guild_context)


_GRANTS = TypeAdapter(list[ResourceGrantSchema])


async def _upload_sharing(
    grants: str | None = Form(
        None,
        description="Who it is shared with, as ``PUT …/grants`` takes it, in "
        "JSON. Left out, the initiative's members may read it.",
    ),
) -> FileUploadSharing:
    """An upload's sharing, read with its request as a body is: a person an
    installed plug-in names in it is its reference, resolved here, before the
    route runs."""
    if grants is None:
        return FileUploadSharing()
    try:
        return FileUploadSharing(grants=_GRANTS.validate_json(grants))
    except ValidationError as exc:
        raise RequestValidationError(
            [
                {**error, "loc": ("body", "grants", *error["loc"])}
                for error in exc.errors()
            ]
        ) from exc


@router.post(
    "/upload",
    response_model=FileRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                FileMessages.INVALID_FILE,
                FileMessages.NAME_REQUIRED,
                FileMessages.REFUSED_BY_SCAN,
                FileMessages.TYPE_NOT_ALLOWED,
            ],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                PluginMessages.SHARING_NOT_AVAILABLE,
            ],
            404: [
                FolderMessages.NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
                ResumableMessages.NOT_FOUND,
            ],
            410: [ResumableMessages.EXPIRED],
            413: [FileMessages.FILE_TOO_LARGE],
            422: [
                KindMessages.GRANTEE_LACKS_ACCESS,
                PluginMessages.REFERENCE_UNKNOWN,
                SharingMessages.PLUGIN_INSTALL_GRANT_NOT_SET_HERE,
            ],
            503: [FileMessages.SCANNER_UNAVAILABLE],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def upload_file(
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
    # After the install's scope, which resolves the references it names.
    sharing: Annotated[FileUploadSharing, Depends(_upload_sharing)],
    name: str = Form(...),
    initiative_id: int = Form(...),
    folder_id: int | None = Form(
        None, description="The folder of the initiative to put it in."
    ),
    upload: UploadFile | None = FormFile(
        None, alias="file", description="The file. Not with ``upload_id``."
    ),
    upload_id: str | None = Form(
        None, description="A finished resumable upload, in place of ``file``."
    ),
) -> FileRead:
    """Upload a file: sent with the request as ``file``, or sent in pieces
    before it as a resumable upload, named by ``upload_id``. A name a file in
    its folder has already is numbered, as a move numbers it: "photo (1)"."""
    resource_access.refuse_plugin_sharing(guild_context, sharing, "grants")
    initiative = await resource_access.prepare_create(
        session, Tool.file, initiative_id, current_user, guild_context
    )
    name = name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.NAME_REQUIRED,
        )
    if folder_id is not None:
        await folders_service.get_folder(
            session, folder_id, tool=Tool.file, initiative_id=initiative.id
        )
    stored = await _store_file(
        session, guild_context, upload, upload_id, initiative_id=initiative.id
    )
    # Named once the bytes are in, so the folders' turn is held only from
    # here to the commit.
    name = await folders_service.free_file_name(session, name, initiative.id, folder_id)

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
        payload=sharing,
        grants=sharing.grants,
    )
    # The grants land before the version row: writing a version is the
    # file owner's to do, and the uploader is its owner only once the
    # grant exists.
    await session.flush()

    version = await file_versions.add_version(session, file, **stored)
    await folders_service.place_new(
        session, Tool.file, file.id, file.initiative_id, folder_id
    )
    await file_versions.commit_version(session, guild_context.guild_id, version)
    return await read_after_write(session, file.id, current_user, guild_context)


async def _store_file(
    session: AsyncSession,
    guild_context: ActorContext,
    upload: UploadFile | None,
    upload_id: str | None,
    *,
    initiative_id: int,
    keep_kinds: set[FileKind] | None = None,
) -> dict[str, Any]:
    """Store the file sent with the request, or take the one sent in pieces
    before it (``upload_id``, ``app.services.resumable``); check it, and
    return the version columns it was stored as. ``keep_kinds`` refuses a file
    of any other kind."""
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
    kind = spec_of(type_of_media(mime_type)).kind
    if keep_kinds is not None and kind not in keep_kinds:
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
        file_url = await attachments_service.store_upload(
            session,
            guild_id=guild_id,
            filename=attachments_service.new_upload_filename(extension),
            data=contents,
            content_type=mime_type,
            initiative_id=initiative_id,
        )
        await attachments_service.enforce_storage_quota(
            session, guild_id=guild_id, incoming_bytes=size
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
    responses=refuses(
        {
            400: [
                FileMessages.INVALID_FILE,
                FileMessages.NOT_AN_UPLOADED_FILE,
                FileMessages.REFUSED_BY_SCAN,
                FileMessages.TYPE_NOT_ALLOWED,
                FileMessages.VERSION_TYPE_MISMATCH,
            ],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND, ResumableMessages.NOT_FOUND],
            409: [CommonMessages.VERSION_CONFLICT],
            410: [ResumableMessages.EXPIRED],
            413: [FileMessages.FILE_TOO_LARGE],
            503: [FileMessages.SCANNER_UNAVAILABLE],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def upload_file_version(
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
    file_id: int,
    upload: UploadFile | None = FormFile(
        None, alias="file", description="The file. Not with ``upload_id``."
    ),
    upload_id: str | None = Form(
        None, description="A finished resumable upload, in place of ``file``."
    ),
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
    # picture, though a PNG may become a JPEG. One uploaded before its format had
    # a type was kept as what its bytes read as, and takes the kind its name
    # says now.
    kinds = {spec_of(file.file_type).kind}
    current = file.current_version
    if current and (named_type := type_of_name(current.original_filename)):
        named = spec_of(named_type)
        if current.file_content_type in named.media_types + named.containers:
            kinds.add(named.kind)
    stored = await _store_file(
        session,
        guild_context,
        upload,
        upload_id,
        initiative_id=file.initiative_id,
        keep_kinds=kinds,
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


async def _matches_people(
    session: AsyncSession, file: File, user: User, guild_context: GuildContext
) -> bool:
    """Whether ``user`` may say who a file's comments are by: whoever may read
    the roster of the initiative it is in."""
    return (
        guild_context.is_admin
        or guild_context.is_pam
        or await initiatives_service.get_initiative_membership(
            session, initiative_id=file.initiative_id, user_id=user.id
        )
        is not None
    )


@router.get(
    "/{file_id}/convert",
    response_model=FileConversionRead,
    responses=refuses(
        {
            400: [
                FileMessages.INVALID_FILE,
                FileMessages.NOT_CONVERTIBLE,
                FileMessages.PASSWORD_PROTECTED,
            ],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            413: [FileMessages.TOO_LARGE_TO_CONVERT],
        }
    ),
)
async def read_file_conversion(
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    file_id: int,
) -> FileConversionRead:
    """What converting an uploaded file asks first: who said the comments it
    would bring. Empty for a file without any. Requires write access."""
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context, access="write"
    )
    if not await _matches_people(session, file, current_user, guild_context):
        return FileConversionRead(people=[])
    return FileConversionRead(
        people=await file_conversion.comment_people(
            session, guild_context.guild_id, file
        )
    )


@router.post(
    "/{file_id}/convert",
    response_model=FileRead,
    responses=refuses(
        {
            400: [
                FileMessages.INVALID_FILE,
                FileMessages.NOT_CONVERTIBLE,
                FileMessages.PASSWORD_PROTECTED,
                FileMessages.REFUSED_BY_SCAN,
                FileMessages.SPREADSHEET_FILE_TOO_LARGE,
                FileMessages.SPREADSHEET_INVALID_PAYLOAD,
                FileMessages.SPREADSHEET_UNREADABLE_FILE,
                FileMessages.UNREADABLE_TEXT,
            ],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            413: [FileMessages.TOO_LARGE_TO_CONVERT],
            503: [FileMessages.SCANNER_UNAVAILABLE],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def convert_file(
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    file_id: int,
    payload: FileConvert | None = None,
) -> FileRead:
    """Convert an uploaded file to edit it: it becomes the editor's own type
    its type converts to (``converts_to``), keeping its id, name, sharing,
    tags, comments and links, and its uploaded versions go. The comments in it
    come too, by whoever ``people`` says each name is. Requires write access."""
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context, access="write"
    )
    people = payload.people if payload is not None else {}
    if people and not await _matches_people(session, file, current_user, guild_context):
        people = {}
    gone, pictures = await file_conversion.convert(
        session, guild_context.guild_id, file, current_user.id, people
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
    responses=refuses(
        {
            400: [FileMessages.INVALID_FILE, FileMessages.REFUSED_BY_SCAN],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [CommonMessages.VERSION_NOT_FOUND, KindMessages.NOT_FOUND],
            409: [FileMessages.THUMBNAIL_NOT_WANTED],
            413: [FileMessages.FILE_TOO_LARGE],
            503: [FileMessages.SCANNER_UNAVAILABLE],
        }
    ),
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


@router.get(
    "/{file_id}/versions",
    response_model=ItemList[FileVersionRead],
    responses=refuses(
        {
            400: [FileMessages.NOT_AN_UPLOADED_FILE],
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def list_file_versions(
    file_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> ItemList[FileVersionRead]:
    """List all stored versions of an uploaded file, newest first. Read access."""
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context
    )
    if not is_stored(file.file_type):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=FileMessages.NOT_AN_UPLOADED_FILE,
        )

    return ItemList(
        items=[
            file_versions.read(FileVersionRead, version, file)
            for version in await file_versions.versions_newest_first(session, file)
        ]
    )


@router.get(
    "/{file_id}/versions/{version_id}/preview",
    response_model=FilePreviewRead,
    responses=refuses(
        {
            400: [FileMessages.INVALID_FILE],
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [CommonMessages.VERSION_NOT_FOUND, KindMessages.NOT_FOUND],
            413: [FileMessages.FILE_TOO_LARGE],
        }
    ),
)
@limiter.limit("30/minute")
async def read_file_preview(
    request: Request,
    file_id: int,
    version_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> FilePreviewRead:
    """What a version of a saved email or web page shows. Read access."""
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context
    )
    version = (
        await session.exec(
            select(FileVersion).where(
                FileVersion.id == version_id, FileVersion.file_id == file.id
            )
        )
    ).one_or_none()
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=CommonMessages.VERSION_NOT_FOUND,
        )
    file_type = type_of_media(version.file_content_type)
    if file_type not in message_preview.PREVIEWED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=FileMessages.INVALID_FILE
        )
    await storage_config.ensure_storage_config_fresh(session)
    return await asyncio.to_thread(
        message_preview.read,
        guild_context.guild_id,
        current_user.id,
        file_type,
        version,
    )


@router.delete(
    "/{file_id}/versions/{version_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            400: [
                CommonMessages.CANNOT_DELETE_LAST_VERSION,
                FileMessages.NOT_AN_UPLOADED_FILE,
            ],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.OWNER_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [CommonMessages.VERSION_NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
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


@router.get(
    "/{file_id}",
    response_model=FileRead,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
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
                "Include the file body. Pass false to leave it out —"
                " a file's body is the largest thing this API returns, and a"
                " caller reacting to a change (a name, a tag, a property) does"
                " not need it. Everything else is unchanged."
            )
        ),
    ] = True,
) -> FileRead:
    """One file, with its content unless ``include_content`` is false."""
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


@router.patch(
    "/{file_id}",
    response_model=FileRead,
    responses=refuses(
        {
            400: [
                FileMessages.NAME_REQUIRED,
                FileMessages.NOT_AN_UPLOADED_FILE,
                FileMessages.SMART_LINK_URL_INVALID,
                FileMessages.SMART_LINK_URL_REQUIRED,
                FileMessages.SPREADSHEET_INVALID_PAYLOAD,
            ],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [CommonMessages.VERSION_NOT_FOUND, KindMessages.NOT_FOUND],
            409: [
                CommonMessages.CONTENT_CHANGED,
                CommonMessages.LIVE_SESSION_OWNS_CONTENT,
                FileMessages.NAME_ALREADY_EXISTS,
            ],
            422: [
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
                QueryMessages.SHEET_UNREADABLE,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
@max_document_body
async def update_file(
    file_id: int,
    file_in: FileUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> FileRead:
    """Change a file. A field left out stays as it is. Requires write access."""
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context, access="write"
    )
    await files_service.update_file(
        session, file, file_in, user=current_user, context=guild_context
    )
    await session.commit()
    await post_commit.settle(session)
    return await read_after_write(session, file.id, current_user, guild_context)


@router.post(
    "/{file_id}/mentions",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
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
    responses={
        200: {"model": AIStreamEvent},
        **refuses(
            {
                400: [
                    *AI_SETUP_CODES,
                    AIMessages.DOCUMENT_EMPTY,
                    FileMessages.AI_NATIVE_ONLY,
                ],
                402: [AIMessages.NO_CREDITS],
                403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
                404: [KindMessages.NOT_FOUND],
                429: [AIMessages.BUSY],
                502: AI_PROVIDER_CODES,
            }
        ),
    },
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
    responses=refuses(
        {
            400: [
                FileMessages.SPREADSHEET_FILE_TOO_LARGE,
                FileMessages.SPREADSHEET_INVALID_PAYLOAD,
                FileMessages.SPREADSHEET_UNREADABLE_FILE,
            ],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            413: [FileMessages.FILE_TOO_LARGE],
        }
    ),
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
    content = await asyncio.to_thread(
        spreadsheet_import.parse_spreadsheet_file, upload.filename or "", contents
    )

    return SpreadsheetImportRead(
        sheets=content["sheets"], table_styles=content.get("tableStyles", {})
    )
