"""A file's theme as an Office file holds one: the theme part of a Word or an
Excel file, and a color that refers to it, which changes with it there."""

from __future__ import annotations

from typing import Any

from lxml import etree  # ty: ignore[missing-module-member]

from app.schemas.color import THEME_SLOTS, theme_slot

_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"

#: What Word's own markup calls the slots it names in its own way
#: (``w:ST_ThemeColor``); the accents are named alike.
WORD_NAMES = {
    "dk1": "text1",
    "lt1": "background1",
    "dk2": "text2",
    "lt2": "background2",
    "hlink": "hyperlink",
    "folHlink": "followedHyperlink",
}
#: The slots in the order a workbook's colors number them, which has each
#: light before its dark, unlike the theme part itself.
EXCEL_ORDER = (
    "lt1",
    "dk1",
    "lt2",
    "dk2",
    *(f"accent{number}" for number in range(1, 7)),
    "hlink",
    "folHlink",
)


def with_theme(part: bytes, theme: dict) -> bytes:
    """``part``, a library's own theme part, holding ``theme``'s name, colors
    and fonts in place of its own."""
    root = etree.fromstring(part)
    root.set("name", theme["name"])
    scheme = root.find(f".//{_A}clrScheme")
    scheme.set("name", theme["name"])
    for slot in THEME_SLOTS:
        color = scheme.find(f"{_A}{slot.office}")
        for old in list(color):
            color.remove(old)
        etree.SubElement(
            color, f"{_A}srgbClr", val=theme["colors"][slot.role][1:].upper()
        )
    root.find(f".//{_A}fontScheme").set("name", theme["name"])
    for kind, role in (("majorFont", "heading"), ("minorFont", "body")):
        root.find(f".//{_A}{kind}/{_A}latin").set("typeface", theme["fonts"][role])
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def word_theme_color(kept: str | None, prefix: str = "theme") -> dict[str, str]:
    """The attributes, without their namespace, that make a Word color
    ``kept``'s theme color: ``themeColor`` and its tint or shade, or with the
    prefix ``themeFill`` a shade's. Empty for a color that is not a theme's."""
    found = theme_slot(kept or "")
    if found is None:
        return {}
    slot, share = found
    named = "themeColor" if prefix == "theme" else prefix
    said = {named: WORD_NAMES.get(slot.office, slot.office)}
    if share:
        # How much of the color is left, in 255ths.
        said[f"{prefix}{'Tint' if share > 0 else 'Shade'}"] = (
            f"{round((1 - abs(share)) * 255):02X}"
        )
    return said


def drawing_color(kept: str | None, color: str, inner: str = "") -> str:
    """DrawingML's color: ``kept``'s theme color where it is one, else the hex
    ``color``, with ``inner`` in it."""
    found = theme_slot(kept or "")
    if found is None:
        return f'<a:srgbClr val="{color[1:]}">{inner}</a:srgbClr>'
    slot, share = found
    moved = f'<a:lumMod val="{round((1 - abs(share)) * 100_000)}"/>' if share else ""
    if share > 0:
        moved += f'<a:lumOff val="{round(share * 100_000)}"/>'
    return f'<a:schemeClr val="{slot.office}">{moved}{inner}</a:schemeClr>'


def excel_theme_color(kept: Any) -> dict[str, Any] | None:
    """openpyxl's ``Color`` arguments for a theme color; ``None`` for a color
    that is not one."""
    found = theme_slot(kept) if isinstance(kept, str) else None
    if found is None:
        return None
    slot, share = found
    return {"theme": EXCEL_ORDER.index(slot.office), "tint": share}
