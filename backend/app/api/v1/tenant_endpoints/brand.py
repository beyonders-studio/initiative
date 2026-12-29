"""The community's brand: its colors and fonts (``app.services.tenant.brand``).

Every member reads it, for the color pickers and font menus that offer it
first. Holders of the ``profile`` surface set it, beside the community's name
and pictures, where its plan includes branding; without it they may still
remove what it has.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from app.api.deps import (
    SettingsContextDep,
    SettingsRLSSessionDep,
    require_surface,
)
from app.api.refusals import refuses
from app.core.file_types import FileKind, spec_of, type_of_media
from app.core.messages import AttachmentMessages, FileMessages, GuildMessages
from app.db.guild_standing import GuildContext
from app.models.platform.guild import AdminSurface
from app.schemas.tenant.brand import Brand, BrandFont, BrandFontRole
from app.services import storage_config
from app.services.platform import rules
from app.services.tenant import brand as brand_service
from app.services.tenant.attachments import (
    BRAND_FONT_PREFIX,
    FileTooLargeError,
    enforce_storage_quota,
    new_upload_filename,
    read_upload_bounded,
    store_upload,
    validate_file,
)

router = APIRouter()

ProfileWrite = Annotated[
    GuildContext,
    Depends(require_surface(AdminSurface.profile, settings=True, write=True)),
]


def _font_invalid() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST, detail=GuildMessages.BRAND_FONT_INVALID
    )


async def _require_branding(session, guild_id: int) -> None:
    if not await rules.community_value(session, guild_id, "branding"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=GuildMessages.BRANDING_NOT_ENTITLED,
        )


@router.get("", response_model=Brand)
async def read_community_brand(
    session: SettingsRLSSessionDep, guild_context: SettingsContextDep
) -> Brand:
    """The community's brand colors and fonts, by role. Read on the
    configuration surface, so whoever may change it can always see it."""
    return brand_service.read(await brand_service.settings_row(session))


@router.put(
    "",
    response_model=Brand,
    responses=refuses(
        {
            400: [GuildMessages.BRAND_FONT_INVALID],
            403: [GuildMessages.BRANDING_NOT_ENTITLED],
        }
    ),
)
async def set_community_brand(
    brand_in: Brand, session: SettingsRLSSessionDep, guild_context: ProfileWrite
) -> Brand:
    """Replace the community's brand. A font file arrives by upload
    (``PUT /fonts/{role}``); here a font names one the role already has, or
    one the font menu offers by its name alone."""
    settings = await brand_service.settings_row(session, lock=True)
    old = brand_service.read(settings)
    if not brand_service.keeps_files(old, brand_in):
        raise _font_invalid()
    if brand_service.adds(old, brand_in):
        await _require_branding(session, guild_context.guild_id)
    await brand_service.write(
        session, settings, brand_in, guild_id=guild_context.guild_id
    )
    await session.commit()
    return brand_service.read(settings)


@router.put(
    "/fonts/{role}",
    response_model=Brand,
    responses=refuses(
        {
            400: [FileMessages.REFUSED_BY_SCAN, GuildMessages.BRAND_FONT_INVALID],
            403: [GuildMessages.BRANDING_NOT_ENTITLED],
            413: [GuildMessages.BRAND_FONT_TOO_LARGE],
            503: [FileMessages.SCANNER_UNAVAILABLE],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def set_community_brand_font(
    role: BrandFontRole,
    session: SettingsRLSSessionDep,
    guild_context: ProfileWrite,
    file: Annotated[UploadFile, File()],
    name: Annotated[str, Form()],
) -> Brand:
    """Upload the font for one role, a woff2, woff, ttf or otf file of at most
    2 MB, under the name people pick it by. Replaces the role's font."""
    guild_id = guild_context.guild_id
    await _require_branding(session, guild_id)
    try:
        font = BrandFont(name=name)
        contents = await read_upload_bounded(file, brand_service.MAX_FONT_BYTES)
        content_type, extension = validate_file(contents, file.filename)
    except FileTooLargeError:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=GuildMessages.BRAND_FONT_TOO_LARGE,
        )
    except ValueError:
        raise _font_invalid()
    if spec_of(type_of_media(content_type)).kind is not FileKind.font:
        raise _font_invalid()
    await storage_config.ensure_storage_config_fresh(session)
    font.url = await store_upload(
        session,
        guild_id=guild_id,
        filename=new_upload_filename(extension, prefix=BRAND_FONT_PREFIX),
        data=contents,
        content_type=content_type,
    )
    await enforce_storage_quota(
        session, guild_id=guild_id, incoming_bytes=len(contents)
    )
    settings = await brand_service.settings_row(session, lock=True)
    brand = brand_service.read(settings)
    brand.fonts[role] = font
    await brand_service.write(session, settings, brand, guild_id=guild_id)
    await session.commit()
    return brand_service.read(settings)
