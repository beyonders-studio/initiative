"""A community's brand (``app.schemas.tenant.brand``), kept on its settings row.

An uploaded font is a community upload: in its blob store, claimed for the
whole community, which every member reads. A font replaced or removed is
released once nothing shows it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import get_args

from sqlmodel import select

from app.models.tenant.guild_setting import GuildSetting
from app.schemas.tenant.brand import Brand, BrandColorRole, BrandFont, BrandFontRole
from app.services.tenant.attachments import claim_uploads, release_uploads

#: The largest font file kept: every member downloads it on entering.
MAX_FONT_BYTES = 2 * 1024 * 1024


async def settings_row(session) -> GuildSetting:
    """The community's settings row, which every community is made with."""
    return (await session.exec(select(GuildSetting))).first() or GuildSetting()


def read(settings: GuildSetting) -> Brand:
    """The stored brand, in role order: a JSONB object keeps no order of its
    own."""
    brand = Brand.model_validate(settings.brand or {})
    return Brand(
        colors={
            r: brand.colors[r] for r in get_args(BrandColorRole) if r in brand.colors
        },
        fonts={r: brand.fonts[r] for r in get_args(BrandFontRole) if r in brand.fonts},
    )


async def font_names(session) -> dict[str, str]:
    """Each brand font's name, by role."""
    brand = read(await settings_row(session))
    return {role: font.name for role, font in brand.fonts.items()}


def _same_font(had: BrandFont | None, font: BrandFont) -> bool:
    """The same file, under whatever name; or the same offered font."""
    if had is None or had.url != font.url:
        return False
    return font.url is not None or had.name == font.name


def adds(old: Brand, new: Brand) -> bool:
    """Whether ``new`` sets a color or font ``old`` does not have. Removing
    one, or renaming an uploaded font, adds nothing."""
    return any(
        old.colors.get(role) != color for role, color in new.colors.items()
    ) or any(
        not _same_font(old.fonts.get(role), font) for role, font in new.fonts.items()
    )


def keeps_files(old: Brand, new: Brand) -> bool:
    """Whether every uploaded font ``new`` names is the one its role has: a
    font file arrives only by upload."""
    return all(
        font.url is None
        or ((had := old.fonts.get(role)) is not None and had.url == font.url)
        for role, font in new.fonts.items()
    )


async def write(session, settings: GuildSetting, brand: Brand) -> set[str]:
    """Store ``brand`` and claim its fonts for the community. Returns the
    stored names of the fonts it let go, released, whose blobs the caller
    deletes after its commit."""
    old = read(settings)
    settings.brand = brand.model_dump(mode="json", exclude_none=True)
    settings.updated_at = datetime.now(UTC)
    session.add(settings)
    await claim_uploads(session, settings)
    shown = {font.url for font in brand.fonts.values()}
    return await release_uploads(
        session, [font.url for font in old.fonts.values() if font.url not in shown]
    )
