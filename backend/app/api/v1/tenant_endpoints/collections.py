"""Collections: groups of files in an initiative's Files.

A collection has no sharing. It is seen by whoever can open a file in it, and
changed — renamed, described, tagged, filled, emptied, trashed — by whoever's
role creates files in its initiative. Adding a file also takes being able to
open it. What is in a collection is listed by the Files list itself
(``GET /collections/{id}/files``, in ``tool_lists``).

A collection's metadata is defined at ``/property-definitions`` with
``collection_id``; its values on the collection's files are written here, by
whoever may change the collection.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import selectinload
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    GuildContext,
    GuildContextDep,
    InstallContext,
    RLSSessionDep,
    plugin_scope,
)
from app.api.refusals import (
    refuses,
)
from app.core.collection_shapes import SHAPES_BY_KEY
from app.core.errors import CodedError
from app.core.messages import (
    CollectionMessages,
    CommonMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    PropertyMessages,
    TagMessages,
    ToolLayoutMessages,
)
from app.core.tools import KINDS, Tool
from app.db.frozen import row_is_frozen
from app.db.query import ids_in
from app.models.tenant.collection import Collection
from app.models.tenant.file import File
from app.models.tenant.initiative import Initiative
from app.schemas.kinds import BulkResponse
from app.schemas.query import ItemList
from app.schemas.tenant.collection import (
    MAX_FILES_PER_CHANGE,
    CollectionCan,
    CollectionCreate,
    CollectionFileMove,
    CollectionFilesAdd,
    CollectionListResponse,
    CollectionMetadataBulkSetRequest,
    CollectionRead,
    CollectionShapeGroup,
    CollectionUpdate,
    serialize_collection,
)
from app.schemas.tenant.property import PropertySummary, PropertyValuesSetRequest
from app.schemas.tenant.share_request import HiddenFiles
from app.services.permissions import Action
from app.services.tenant import archive as archive_service
from app.services.tenant import collections as collections_service
from app.services.tenant import metadata as metadata_service
from app.services.tenant import required_fields
from app.services.tenant import share_requests as share_requests_service
from app.services.tenant import tags as tags_service
from app.services.tenant.initiative_tools import tool_on_sql
from app.services.tenant.soft_delete import trash

router = APIRouter(route_class=ActorRoute)

#: A collection is part of Files, so a plug-in reaches it with the files scopes.
FilesRead = Annotated[ActorContext, Depends(plugin_scope("files:read"))]
FilesWrite = Annotated[ActorContext, Depends(plugin_scope("files:write"))]

_TAGS = tags_service.TAG_LINKS["collection"]


async def _require_readable(
    session: AsyncSession, initiative_id: int, file_ids: list[int]
) -> None:
    """A 422 unless every file is a live one of the initiative the reader can
    open."""
    found = await collections_service.readable_file_ids(
        session, initiative_id, file_ids
    )
    if found != set(file_ids):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=CollectionMessages.FILE_NOT_AVAILABLE,
        )


async def _serialize(
    session: AsyncSession, rows: list[Collection], context: ActorContext
) -> list[CollectionRead]:
    cards = await collections_service.annotate(session, rows)
    # A plug-in knows of nothing it can't read, so it is asked nothing.
    hidden = (
        await share_requests_service.hidden_file_counts(
            session, user_id=context.user_id, collection_ids=[row.id for row in rows]
        )
        if isinstance(context, GuildContext)
        else {}
    )
    # The answer is the initiative's, and whether the row is put away: asked
    # once for each. Taking one out of the archive asks only after what is
    # above it, the initiative.
    editable: dict[tuple[int, bool], bool] = {}
    restorable: dict[int, bool] = {}
    reads: list[CollectionRead] = []
    for row in rows:
        key = (row.initiative_id, row_is_frozen(row))
        if key not in editable:
            editable[key] = await resource_access.may_change(session, row, context)
        archived = row.archived_at is not None
        if archived and row.initiative_id not in restorable:
            restorable[row.initiative_id] = await resource_access.may_change(
                session, row, context, action=Action.unarchive
            )
        reads.append(
            serialize_collection(
                row,
                context=context,
                file_count=cards[row.id].file_count,
                hidden_files=HiddenFiles(
                    count=hidden.get(row.id, (0, 0))[0],
                    requested=hidden.get(row.id, (0, 0))[1],
                ),
                cover=cards[row.id].cover,
                can=CollectionCan(
                    edit=editable[key],
                    unarchive=archived and restorable[row.initiative_id],
                ),
            )
        )
    return reads


async def _read(
    session: AsyncSession, collection_id: int, context: ActorContext
) -> CollectionRead:
    row = await collections_service.get_collection(
        session, collection_id, populate_existing=True
    )
    if row is None:
        raise KINDS["collection"].not_found()
    (read,) = await _serialize(session, [row], context)
    return read


@router.get("/shapes", response_model=ItemList[CollectionShapeGroup])
async def list_collection_shapes(
    current_user: ActorUserDep,
    guild_context: FilesRead,
) -> ItemList[CollectionShapeGroup]:
    """The ready-made shapes a new collection can start as, grouped, in the
    reader's language: the lists each shows and opens on, and its metadata."""
    return ItemList(
        items=collections_service.shapes(getattr(current_user, "locale", None) or "en")
    )


@router.get("", response_model=CollectionListResponse)
async def list_collections(
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesRead,
    initiative_id: int = Query(),
    archived: bool | None = Query(
        default=None, description=archive_service.ARCHIVED_QUERY_DESCRIPTION
    ),
) -> CollectionListResponse:
    """The initiative's collections the reader can see — those holding a file
    they can open — most recently changed first, each with how many of its
    files they can see and a cover they can open."""
    rows = list(
        (
            await session.exec(
                select(Collection)
                .join(Initiative, col(Initiative.id) == Collection.initiative_id)
                .where(
                    Collection.initiative_id == initiative_id,
                    archive_service.archive_filter_clause(Collection, archived),
                    tool_on_sql(Tool.file),
                )
                .options(selectinload(Collection.initiative))
                .order_by(col(Collection.updated_at).desc(), col(Collection.id).desc())
            )
        ).all()
    )
    return CollectionListResponse(items=await _serialize(session, rows, guild_context))


@router.post(
    "",
    response_model=CollectionRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
                ToolLayoutMessages.KIND_NOT_ALLOWED,
                ToolLayoutMessages.TOO_LARGE,
                ToolLayoutMessages.TOO_MANY_PLUGIN_PARTS,
            ],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
            ],
            422: [
                CollectionMessages.FILE_NOT_AVAILABLE,
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
        }
    ),
)
async def create_collection(
    payload: CollectionCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> CollectionRead:
    """Make a collection of files. It starts with the files named, each one a
    file of the initiative the reader can open. Takes the initiative role's
    right to create files. It starts blank, as a ready-made ``shape`` with
    its words in the maker's language, or with the metadata and lists of
    ``shape_from``, a collection of the same initiative the maker sees."""
    initiative = await resource_access.prepare_create(
        session, Tool.file, payload.initiative_id, current_user, guild_context
    )
    await _require_readable(session, initiative.id, payload.file_ids)
    source = None
    if payload.shape_from is not None:
        source = await resource_access.load_child(
            session, Collection, payload.shape_from
        )
        if source.initiative_id != initiative.id:
            raise KINDS["collection"].not_found()
    collection = Collection(
        initiative_id=initiative.id,
        name=payload.name.strip(),
        description=(payload.description or "").strip() or None,
    )
    session.add(collection)
    await session.flush()
    await collections_service.add_files(
        session, collection, payload.file_ids, added_by=guild_context.user_id
    )
    if payload.shape is not None:
        await collections_service.apply_shape(
            session,
            collection,
            SHAPES_BY_KEY[payload.shape.value],
            locale=getattr(current_user, "locale", None) or "en",
        )
    elif source is not None:
        await collections_service.copy_shape(session, source, collection)
    if payload.tag_ids:
        await tags_service.set_entity_tags(
            session,
            _TAGS,
            guild_id=guild_context.guild_id,
            entity_id=collection.id,
            tag_ids=payload.tag_ids,
        )
    await metadata_service.write_on_create(session, collection, payload.properties)
    await session.commit()
    return await _read(session, collection.id, guild_context)


@router.get(
    "/{collection_id}",
    response_model=CollectionRead,
    responses=refuses({404: [KindMessages.NOT_FOUND]}),
)
async def read_collection(
    collection_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesRead,
) -> CollectionRead:
    """One collection."""
    await resource_access.load_child(session, Collection, collection_id)
    return await _read(session, collection_id, guild_context)


@router.patch(
    "/{collection_id}",
    response_model=CollectionRead,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
            ],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
            422: [
                CollectionMessages.COVER_NOT_IN_COLLECTION,
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
        }
    ),
)
async def update_collection(
    collection_id: int,
    payload: CollectionUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> CollectionRead:
    """Rename, describe, tag, set the cover of, or switch the comments of a
    collection."""
    collection = await resource_access.load_child(
        session, Collection, collection_id, access="write"
    )
    await collections_service.update_collection(
        session, collection, payload, user=current_user, context=guild_context
    )
    await session.commit()
    return await _read(session, collection_id, guild_context)


@router.delete(
    "/{collection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def delete_collection(
    collection_id: int,
    session: RLSSessionDep,
    guild_context: GuildContextDep,
) -> None:
    """Send a collection to the trash. Its files stay where they are. A
    person's to do: an installed plug-in archives one instead."""
    collection = await resource_access.load_child(
        session, Collection, collection_id, access="write"
    )
    await trash(session, collection, deleted_by_user_id=guild_context.user_id)
    await session.commit()


@router.post(
    "/{collection_id}/files",
    response_model=CollectionRead,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
            422: [
                CollectionMessages.FILE_NOT_AVAILABLE,
                CommonMessages.PERSON_CANNOT_READ,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
        }
    ),
)
async def add_collection_files(
    collection_id: int,
    payload: CollectionFilesAdd,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> CollectionRead:
    """Put files in a collection: each a file of its initiative the reader can
    open, starting with ``metadata``'s values of the collection's metadata.
    They go at the top of its order, as listed here. One already in it stays
    as it is. A person gives each value the collection's file page requires."""
    collection = await resource_access.load_child(
        session, Collection, collection_id, access="write"
    )
    await _require_readable(session, collection.initiative_id, payload.file_ids)
    added = await collections_service.add_files(
        session, collection, payload.file_ids, added_by=guild_context.user_id
    )
    files = (await session.exec(select(File).where(ids_in(col(File.id), added)))).all()
    try:
        for file in files:
            await metadata_service.set_values(
                session,
                file,
                payload.metadata,
                initiative_id=collection.initiative_id,
                removed=[],
                collection_id=collection.id,
            )
        await required_fields.refuse_missing(
            session, guild_context, *files, collection_id=collection.id
        )
    except HTTPException, CodedError:
        await session.rollback()
        raise
    await session.commit()
    return await _read(session, collection_id, guild_context)


@router.post(
    "/{collection_id}/files/{file_id}/move",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            422: [CollectionMessages.FILE_NOT_IN_COLLECTION],
        }
    ),
)
async def move_collection_file(
    collection_id: int,
    file_id: int,
    payload: CollectionFileMove,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> None:
    """Move a file in its collection's order, which everybody who sees the
    collection shares: right before or right after another file in it. Both
    are files the reader can open."""
    collection = await resource_access.load_child(
        session, Collection, collection_id, access="write"
    )
    after = payload.after_file_id is not None
    beside = payload.after_file_id if after else payload.before_file_id
    await collections_service.move_file(
        session, collection, file_id, beside=beside, after=after
    )
    await session.commit()


@router.get(
    "/{collection_id}/files/{file_id}/metadata",
    response_model=ItemList[PropertySummary],
    responses=refuses({404: [KindMessages.NOT_FOUND]}),
)
async def get_collection_file_metadata(
    collection_id: int,
    file_id: int,
    session: ActorSessionDep,
    guild_context: FilesRead,
) -> ItemList[PropertySummary]:
    """One file's values of the collection's metadata, for a file in the
    collection the reader can open."""
    collection = await resource_access.load_child(session, Collection, collection_id)
    if not await collections_service.holds(session, collection.id, file_id):
        raise Tool.file.not_found()
    summaries = await metadata_service.summaries_by_id(
        session, Tool.file.value, [file_id], collection_id=collection.id
    )
    return ItemList(items=summaries.get(file_id, []))


async def _write_metadata(
    session: AsyncSession,
    collection_id: int,
    file_ids: list[int],
    payload: PropertyValuesSetRequest,
    guild_context: ActorContext,
) -> None:
    """Write ``payload`` as the collection's metadata on each file named and
    commit, or roll every one back when any one is refused. Each file is one
    in the collection the reader can open, and the values are the
    collection's: they take the right to change the collection, not to edit
    the file."""
    collection = await resource_access.load_child(
        session, Collection, collection_id, access="write"
    )
    try:
        for file_id in dict.fromkeys(file_ids):
            file = None
            if await collections_service.holds(session, collection.id, file_id):
                file = (
                    await session.exec(select(File).where(File.id == file_id))
                ).first()
            if file is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=CollectionMessages.FILE_NOT_IN_COLLECTION,
                )
            required = await required_fields.required_of(
                session, guild_context, file, collection_id=collection.id
            )
            await metadata_service.set_values(
                session,
                file,
                payload.values,
                initiative_id=collection.initiative_id,
                removed=payload.removed if payload.merge else None,
                options=payload.options,
                steps=payload.steps,
                collection_id=collection.id,
            )
            await required_fields.refuse_emptied(session, required)
    except HTTPException, CodedError:
        await session.rollback()
        raise
    await session.commit()


# Before the single form, so ``metadata`` is never read as a file's id.
@router.put(
    "/{collection_id}/files/metadata",
    response_model=BulkResponse,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
            422: [
                CollectionMessages.FILE_NOT_IN_COLLECTION,
                CommonMessages.PERSON_CANNOT_READ,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
        }
    ),
)
async def set_collection_metadata_in_bulk(
    collection_id: int,
    payload: CollectionMetadataBulkSetRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> BulkResponse:
    """What ``PUT /collections/{collection_id}/files/{file_id}/metadata`` does,
    to each of many files in the collection: every one of them, or none when
    any one is refused. With ``merge``, each keeps the values the request
    does not name."""
    await _write_metadata(
        session, collection_id, payload.file_ids, payload, guild_context
    )
    return BulkResponse(updated_count=len(set(payload.file_ids)))


@router.put(
    "/{collection_id}/files/{file_id}/metadata",
    response_model=ItemList[PropertySummary],
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
            422: [
                CollectionMessages.FILE_NOT_IN_COLLECTION,
                CommonMessages.PERSON_CANNOT_READ,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
        }
    ),
)
async def set_collection_file_metadata(
    collection_id: int,
    file_id: int,
    payload: PropertyValuesSetRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
) -> ItemList[PropertySummary]:
    """Replace one file's values of the collection's metadata, or with
    ``merge`` write only the ones named, as ``PUT /properties`` does for a
    property. The file is one in the collection the reader can open, and the
    values are the collection's: they take the right to change the
    collection, not to edit the file. An empty list clears them all."""
    await _write_metadata(session, collection_id, [file_id], payload, guild_context)
    summaries = await metadata_service.summaries_by_id(
        session, Tool.file.value, [file_id], collection_id=collection_id
    )
    return ItemList(items=summaries.get(file_id, []))


@router.delete(
    "/{collection_id}/files",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            409: [CollectionMessages.LAST_FILE_STAYS],
        }
    ),
)
async def remove_collection_files(
    collection_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FilesWrite,
    file_ids: Annotated[
        list[int],
        Query(
            min_length=1,
            max_length=MAX_FILES_PER_CHANGE,
            description="The files to take out.",
        ),
    ],
) -> None:
    """Take files out of a collection. The files stay where they are. A
    collection left with no file goes to the trash, so an installed plug-in
    may not take out the last file it can open: it archives the collection
    instead."""
    collection = await resource_access.load_child(
        session, Collection, collection_id, access="write"
    )
    await collections_service.remove_files(session, collection, file_ids)
    if isinstance(
        guild_context, InstallContext
    ) and not await collections_service.holds(session, collection.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=CollectionMessages.LAST_FILE_STAYS,
        )
    await session.commit()
