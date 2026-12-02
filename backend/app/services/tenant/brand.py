"""A community's brand (``app.schemas.tenant.brand``), kept on its settings row.

An uploaded font is a community upload: in its blob store, claimed for the
whole community, which every member reads. A font replaced or removed is
released once nothing shows it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from functools import partial
from typing import get_args

from sqlmodel import select

from app.db import post_commit
from app.models.tenant.guild_setting import GuildSetting
from app.schemas.tenant.brand import Brand, BrandColorRole, BrandFont, BrandFontRole
from app.services.tenant.attachments import (
    claim_uploads,
    delete_blobs,
    release_uploads,
)

#: The largest font file kept: every member downloads it on entering.
MAX_FONT_BYTES = 2 * 1024 * 1024


async def settings_row(session, *, lock: bool = False) -> GuildSetting:
    """The community's settings row, which every community is made with;
    ``lock`` holds it until the transaction ends, for a write that reads the
    brand it replaces."""
    statement = select(GuildSetting).execution_options(populate_existing=True)
    if lock:
        statement = statement.with_for_update()
    return (await session.exec(statement)).first() or GuildSetting()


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


async def write(
    session, settings: GuildSetting, brand: Brand, *, guild_id: int
) -> None:
    """Store ``brand`` and claim its fonts for the community. The fonts it
    lets go are released, and their files deleted once the write commits."""
    old = read(settings)
    settings.brand = brand.model_dump(mode="json", exclude_none=True)
    settings.updated_at = datetime.now(UTC)
    session.add(settings)
    await claim_uploads(session, settings)
    shown = {font.url for font in brand.fonts.values()}
    released = await release_uploads(
        session, [font.url for font in old.fonts.values() if font.url not in shown]
    )
    if released:
        post_commit.after_commit(session, partial(delete_blobs, guild_id, released))
