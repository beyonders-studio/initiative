"""A community's brand: its colors and fonts, each under a design role.

Color pickers and font menus in the community offer them first, and the
community home sets its name in the Heading font. Text set in a brand font
stores the role, not the font, so changing the font restyles it.
"""

from __future__ import annotations

from string import hexdigits
from typing import Literal

from pydantic import field_validator

from app.schemas.base import SanitizedBaseModel

BrandColorRole = Literal["primary", "secondary", "accent", "text", "background"]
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


class BrandFont(SanitizedBaseModel):
    """One brand font: its name, and the uploaded file it is drawn from where
    it is one. Without a file, the name is a font the reader's device or the
    app draws, as the font menu offers it."""

    name: str
    url: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not is_font_name(value):
            raise ValueError("not a font name")
        return value


class Brand(SanitizedBaseModel):
    """The colors and fonts the community set, by role; a role it left
    unset is absent. Replaced whole."""

    colors: dict[BrandColorRole, str] = {}
    fonts: dict[BrandFontRole, BrandFont] = {}

    @field_validator("colors")
    @classmethod
    def _colors(cls, value: dict[str, str]) -> dict[str, str]:
        for color in value.values():
            if not (
                len(color) == 7
                and color[0] == "#"
                and all(ch in hexdigits for ch in color[1:])
            ):
                raise ValueError("a color is #RRGGBB")
        return {role: color.lower() for role, color in value.items()}
