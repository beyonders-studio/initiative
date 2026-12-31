"""A community's brand (``app.schemas.tenant.brand``), kept on its settings row.

An uploaded font is a community upload: in its blob store, claimed for the
whole community, which every member reads. Its stored name says it is a brand
font (``BRAND_FONT_PREFIX``), so only the brand lets go of it: replaced or
removed here, it is released, and its file deleted once that commits.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from functools import partial
from typing import get_args

from pydantic import ValidationError
from sqlalchemy import update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import post_commit
from app.db.query import ids_in
from app.models.tenant.guild_setting import GuildSetting
from app.models.tenant.upload import Upload
from app.schemas.color import THEME_SLOTS, ColorRole
from app.schemas.tenant.brand import (
    MAX_THEME_NAME,
    Brand,
    BrandFont,
    BrandFontRole,
    Theme,
    ThemeColors,
    ThemeFonts,
    is_font_name,
)
from app.services.tenant.attachments import (
    delete_blobs,
    drop_upload_rows,
    upload_names,
)

#: The largest font file kept: every member downloads it on entering.
MAX_FONT_BYTES = 2 * 1024 * 1024

#: The colors a community's brand starts with, by role: a role it has not set
#: is its default, so a brand always has every color.
DEFAULT_COLORS: dict[str, str] = {
    "primary": "#2563eb",
    "secondary": "#64748b",
    "accent": "#f59e0b",
}
#: The font a role the brand has not set draws in: the app's own.
DEFAULT_FONT = "Outfit"


async def settings_row(session: AsyncSession, *, lock: bool = False) -> GuildSetting:
    """The community's settings row, which every community is made with;
    ``lock`` holds it until the transaction ends, for a write that reads the
    brand it replaces."""
    statement = select(GuildSetting).execution_options(populate_existing=True)
    if lock:
        statement = statement.with_for_update()
    return (await session.exec(statement)).first() or GuildSetting()


def read(settings: GuildSetting) -> Brand:
    """The stored brand, in role order (a JSONB object keeps no order of its
    own), each color it has not set its default."""
    stored = dict(settings.brand or {})
    # Only the roles a brand has now: a color kept under another is passed over.
    stored["colors"] = {
        role: color
        for role, color in (stored.get("colors") or {}).items()
        if role in DEFAULT_COLORS
    }
    brand = Brand.model_validate(stored)
    return Brand(
        colors={r: brand.colors.get(r, DEFAULT_COLORS[r]) for r in get_args(ColorRole)},
        fonts={r: brand.fonts[r] for r in get_args(BrandFontRole) if r in brand.fonts},
    )


async def _stored(session: AsyncSession) -> Brand:
    """The brand, from its column alone, which is all of the settings row an
    installed plug-in's exports may read."""
    stored = (await session.exec(select(GuildSetting.brand))).first()
    return read(GuildSetting(brand=stored or {}))


async def font_files(session: AsyncSession) -> list[dict[str, str]]:
    """The brand's uploaded fonts, each by its name and its stored file, for
    an export to draw the text set in one."""
    brand = await _stored(session)
    files = {
        key: font.name
        for font in brand.fonts.values()
        for key in upload_names([font.url])
    }
    return [{"name": name, "key": key} for key, name in files.items()]


async def theme(session: AsyncSession) -> Theme:
    """The brand as a file's theme, which a file with none of its own is drawn
    in: each color it has not set its default, and each font it has not set
    the app's own."""
    brand = await _stored(session)
    return Theme(
        name="Brand",
        colors=ThemeColors.model_validate(brand.colors),
        fonts=ThemeFonts.model_validate(
            {
                role: font.name if (font := brand.fonts.get(role)) else DEFAULT_FONT
                for role in get_args(BrandFontRole)
            }
        ),
    )


def office_theme(
    name: str, colors: Mapping[str, str], fonts: Mapping[str, str]
) -> Theme | None:
    """The theme an Office file holds, its ``colors`` by Office's names for
    them; ``None`` where it has not enough to be one. A font it names that is
    no font's name is the app's own."""
    try:
        return Theme.model_validate(
            {
                "name": name.strip()[:MAX_THEME_NAME] or "Office",
                "colors": {
                    slot.role: colors[slot.office]
                    for slot in THEME_SLOTS
                    if slot.office in colors
                },
                "fonts": {
                    role: font
                    if is_font_name(font := fonts.get(role, ""))
                    else DEFAULT_FONT
                    for role in get_args(BrandFontRole)
                },
            }
        )
    except ValidationError:
        return None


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
    session: AsyncSession, settings: GuildSetting, brand: Brand, *, guild_id: int
) -> None:
    """Store ``brand`` and claim its fonts for the whole community. The fonts
    it lets go are released, and their files deleted once the write commits."""
    old = read(settings)
    settings.brand = brand.model_dump(mode="json", exclude_none=True)
    settings.updated_at = datetime.now(UTC)
    session.add(settings)
    shown = upload_names(font.url for font in brand.fonts.values())
    if shown:
        # A font uploaded in this request is written before it is claimed.
        await session.flush()
        await session.exec(
            update(Upload)
            .where(ids_in(Upload.filename, shown), Upload.claimed_at.is_(None))  # type: ignore[union-attr]
            .values(claimed_at=datetime.now(UTC), initiative_id=None)
        )
    gone = upload_names(font.url for font in old.fonts.values()) - shown
    released = await drop_upload_rows(session, gone)
    if released:
        post_commit.after_commit(session, partial(delete_blobs, guild_id, released))
