"""A community's brand: its colors and fonts, each under a design role; and a
document's or a spreadsheet's theme, which has the same roles and the rest of
an Office theme's colors.

Color pickers and font menus in the community offer them first, and the
community home sets its name in the Heading font. Text set in a brand font
stores the role, not the font, so changing the font restyles it. In a file,
the roles are its theme's: the brand's when it has none.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, get_args

from pydantic import AfterValidator, ConfigDict, Field, model_validator

from app.schemas.base import SanitizedBaseModel, TitleStr
from app.schemas.color import (
    THEME_PREFIX,
    THEME_SLOTS,
    ColorRole,
    HexColorStr,
    theme_hex,
)

BrandFontRole = Literal["heading", "body"]

#: The longest font name kept: a brand font's, or a spreadsheet cell's.
MAX_FONT_NAME = 64


def is_font_name(name: str) -> bool:
    """Whether ``name`` can name a font where a page or a grid quotes it: not
    blank, short, and holding nothing that would end the quoted name."""
    return (
        bool(name.strip())
        and len(name) <= MAX_FONT_NAME
        and not any(ch < " " or ch in '"\\\x7f' for ch in name)
    )


def _font_name(value: str) -> str:
    value = value.strip()
    if not is_font_name(value):
        raise ValueError("not a font name")
    return value


#: A font's name, as :func:`is_font_name` holds it.
FontName = Annotated[str, AfterValidator(_font_name)]


class BrandFont(SanitizedBaseModel):
    """One brand font: its name, and the uploaded file it is drawn from where
    it is one. Without a file, the name is a font the reader's device or the
    app draws, as the font menu offers it."""

    name: FontName
    url: str | None = None


class Brand(SanitizedBaseModel):
    """The colors and fonts the community set, by role; a role it left
    unset is absent. Replaced whole."""

    colors: dict[ColorRole, HexColorStr] = {}
    """The brand's colors, as hex colors."""
    fonts: dict[BrandFontRole, BrandFont] = {}


#: The longest name a theme keeps.
MAX_THEME_NAME = 64


class ThemeColors(SanitizedBaseModel):
    """The twelve colors an Office theme has. ``primary``, ``secondary`` and
    ``accent`` are its first three accents. One given with those three alone,
    as a theme was before it had twelve, has the rest worked out from them."""

    dark1: HexColorStr
    """The dark text color."""
    light1: HexColorStr
    """The light background color."""
    dark2: HexColorStr
    """The second dark color."""
    light2: HexColorStr
    """The second light color."""
    primary: HexColorStr
    """The primary color: Accent 1."""
    secondary: HexColorStr
    """The secondary color: Accent 2."""
    accent: HexColorStr
    """The accent color: Accent 3."""
    accent4: HexColorStr
    """Accent 4."""
    accent5: HexColorStr
    """Accent 5."""
    accent6: HexColorStr
    """Accent 6."""
    hyperlink: HexColorStr
    """The color of a link."""
    followed: HexColorStr
    """The color of a link already followed."""

    @model_validator(mode="before")
    @classmethod
    def _fill(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        given = {
            role: color.strip().lower()
            for role, color in value.items()
            if isinstance(color, str)
        }
        worked_out = {
            slot.role: color
            for slot in THEME_SLOTS
            if slot.brand and (color := theme_hex(slot.brand, given) or slot.brand)
            # A step of a color that is missing or no hex stays missing.
            if not color.startswith(THEME_PREFIX)
        }
        return worked_out | value


class ThemeColorsWrite(ThemeColors):
    model_config = ConfigDict(
        json_schema_extra={"required": list(get_args(ColorRole))},
    )


class ThemeFonts(SanitizedBaseModel):
    """Each by its name: a font the app offers, not an uploaded one."""

    heading: FontName
    """The font of titles and headings."""
    body: FontName
    """The font of everything else."""


class Theme(SanitizedBaseModel):
    """A document's or a spreadsheet's colors and fonts, under its name. A file keeps a copy of its own, of a
    built-in theme or of one somebody made; a person keeps the ones they made
    on their account."""

    name: str
    colors: ThemeColors
    """Its colors."""
    fonts: ThemeFonts
    """Its fonts."""


class ThemeWrite(Theme):
    """A theme as somebody sends it, its name held to the rules for a name a
    person types. What is read back is a ``Theme``, so a theme saved before a
    rule changed stays readable."""

    name: TitleStr = Field(max_length=MAX_THEME_NAME)
    colors: ThemeColorsWrite  # ty: ignore[incompatible-mutable-override]
    """Its colors. Only the first three accents have to be sent: the rest are
    worked out from them where they are left out."""


#: The most themes a person keeps.
MAX_CUSTOM_THEMES = 50
