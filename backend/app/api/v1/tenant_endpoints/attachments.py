from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.api.deps import (
    GuildContextDep,
    RLSSessionDep,
    get_current_active_user,
)
from app.api.refusals import refuses
from app.core.image_headers import MAX_IMAGE_PIXELS, read_image_header
from app.core.messages import AttachmentMessages, FileMessages, ImageMessages
from app.models.platform.user import User
from app.schemas.tenant.attachment import AttachmentUploadResponse
from app.services import storage_config
from app.services.tenant import attachments as attachments_service
from app.services.tenant import thumbnails
from app.services.tenant.attachments import (
    IMAGE_SUFFIXES,
    MAX_IMAGE_BYTES,
    PASTED_IMAGE_PREFIX,
    FileTooLargeError,
    delete_blobs,
    detect_document_image_type,
    enforce_storage_quota,
    new_upload_filename,
    read_upload_bounded,
    store_upload,
)

router = APIRouter()


ImageUploadUser = Annotated[User, Depends(get_current_active_user)]


async def _store_image(
    *,
    session: RLSSessionDep,
    guild_id: int,
    file: UploadFile,
    prefix: str = "",
) -> AttachmentUploadResponse:
    """Check, store and record one pasted or chosen image, as it was sent,
    with the copies drawn of it (``thumbnails.keep_copies``).

    ``prefix`` leads the stored name, which the server alone chooses — so it
    can say what the image was uploaded for, and nothing a client sends can
    make an image claim to be one.
    """
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=AttachmentMessages.IMAGE_ONLY,
        )

    try:
        contents = await read_upload_bounded(file, MAX_IMAGE_BYTES)
    except FileTooLargeError:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=AttachmentMessages.TOO_LARGE,
        )
    if not contents:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ImageMessages.IMAGE_EMPTY,
        )

    content_type = detect_document_image_type(contents)
    if content_type is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=AttachmentMessages.INVALID_IMAGE,
        )

    header = read_image_header(contents)
    if header is not None and header.width * header.height > MAX_IMAGE_PIXELS:
        # Refused before anything decodes it, here or in a reader's browser.
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=ImageMessages.IMAGE_TOO_LARGE,
        )

    # The stored name carries the detected format, so the suffix the serve path
    # reads and the type recorded on the row describe the same bytes.
    filename = new_upload_filename(IMAGE_SUFFIXES[content_type], prefix=prefix)

    # Pick up a backend/credential change saved in another worker before writing,
    # so the blob lands in the configured store (TTL-gated; usually a no-op).
    await storage_config.ensure_storage_config_fresh(session)
    url = await store_upload(
        session,
        guild_id=guild_id,
        filename=filename,
        data=contents,
        content_type=content_type,
    )
    await enforce_storage_quota(
        session, guild_id=guild_id, incoming_bytes=len(contents)
    )
    await session.commit()
    # Drawn once the picture is stored, so from bytes any upload scanner has
    # passed, and after the commit that lets go of the quota check's lock. Its
    # address reaches nobody before this answers, so nothing claims it between.
    await thumbnails.keep_copies(session, guild_id, contents, content_type, filename)

    return AttachmentUploadResponse(
        filename=file.filename or filename,
        # Guild in the path so the served media self-describes its guild.
        url=url,
        content_type=content_type,
        size=len(contents),
    )


@router.post(
    "",
    response_model=AttachmentUploadResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                AttachmentMessages.IMAGE_ONLY,
                AttachmentMessages.INVALID_IMAGE,
                FileMessages.REFUSED_BY_SCAN,
                ImageMessages.IMAGE_EMPTY,
            ],
            413: [AttachmentMessages.TOO_LARGE, ImageMessages.IMAGE_TOO_LARGE],
            503: [FileMessages.SCANNER_UNAVAILABLE],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def upload_attachment(
    current_user: ImageUploadUser,
    session: RLSSessionDep,
    guild_context: GuildContextDep,
    file: UploadFile = File(...),
) -> AttachmentUploadResponse:
    """Upload a picture to show in a description, a comment or another text. The
    answer holds its address."""
    return await _store_image(
        session=session,
        guild_id=guild_context.guild_id,
        file=file,
    )


@router.post(
    "/pasted",
    response_model=AttachmentUploadResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                AttachmentMessages.IMAGE_ONLY,
                AttachmentMessages.INVALID_IMAGE,
                FileMessages.REFUSED_BY_SCAN,
                ImageMessages.IMAGE_EMPTY,
            ],
            413: [AttachmentMessages.TOO_LARGE, ImageMessages.IMAGE_TOO_LARGE],
            503: [FileMessages.SCANNER_UNAVAILABLE],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def upload_pasted_image(
    current_user: ImageUploadUser,
    session: RLSSessionDep,
    guild_context: GuildContextDep,
    file: UploadFile = File(...),
) -> AttachmentUploadResponse:
    """Store a picture pasted into markdown — a task's description, a comment.

    The picture belongs to the text it is written into: taking it back out, or
    purging what it is in, deletes it once nothing else shows it.
    """
    return await _store_image(
        session=session,
        guild_id=guild_context.guild_id,
        file=file,
        prefix=PASTED_IMAGE_PREFIX,
    )


@router.delete("/pasted/{filename}", status_code=status.HTTP_204_NO_CONTENT)
async def discard_pasted_image(
    filename: str,
    current_user: ImageUploadUser,
    session: RLSSessionDep,
    guild_context: GuildContextDep,
) -> None:
    """Discard a picture that was pasted and never saved.

    Asked by the page that pasted it, as it is left. A picture something saved
    shows, or that somebody else uploaded, stays — and says so no differently,
    so the answer is the same whatever the name.
    """
    discarded = await attachments_service.discard_pasted_image(
        session, filename, user_id=current_user.id
    )
    await session.commit()
    delete_blobs(guild_context.guild_id, discarded)
