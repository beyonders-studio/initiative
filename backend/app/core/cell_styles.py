"""The cell styles a spreadsheet offers: Excel's standard ones, by its groups.

Each style sets a look in ``CellStyle``'s own terms. Its colors are hexes, or
theme colors (``theme:accent-lighter-80``) and its fonts a theme role
(``brand:heading``), so a themed style follows the file's theme. Picking one
copies its look into the cell, row or column, which keeps the style's name
(``CellStyle.style``), as Excel's cells keep theirs: a later change to the
formatting changes that cell alone. The frontend reads them from ``tools.json``
(``scripts/build_tool_records.py``); the Excel export writes them as named
styles.

Number Format is left out: number formats have their own control.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CellStyleSpec:
    name: str
    group: str
    look: dict[str, Any] = field(default_factory=dict)


def _box(color: str, style: str = "thin") -> dict[str, dict[str, str]]:
    edge = {"style": style, "color": color}
    return {"top": edge, "right": edge, "bottom": edge, "left": edge}


def _under(color: str, style: str) -> dict[str, dict[str, str]]:
    return {"bottom": {"style": style, "color": color}}


def _themed(role: str) -> tuple[CellStyleSpec, ...]:
    """A theme color's four themed styles: its 20%, 40% and 60% tints with
    dark text, and the color itself with light text, as Excel draws them."""
    return (
        CellStyleSpec(f"{role}-20", "themed", {"fill": f"theme:{role}-lighter-80"}),
        CellStyleSpec(f"{role}-40", "themed", {"fill": f"theme:{role}-lighter-60"}),
        CellStyleSpec(
            f"{role}-60",
            "themed",
            {"fill": f"theme:{role}-lighter-40", "color": "#ffffff"},
        ),
        CellStyleSpec(role, "themed", {"fill": f"theme:{role}", "color": "#ffffff"}),
    )


#: Every cell style, in the order the gallery shows them.
CELL_STYLES: tuple[CellStyleSpec, ...] = (
    CellStyleSpec("normal", "good-bad-neutral"),
    CellStyleSpec("good", "good-bad-neutral", {"fill": "#c6efce", "color": "#006100"}),
    CellStyleSpec("bad", "good-bad-neutral", {"fill": "#ffc7ce", "color": "#9c0006"}),
    CellStyleSpec(
        "neutral", "good-bad-neutral", {"fill": "#ffeb9c", "color": "#9c5700"}
    ),
    CellStyleSpec(
        "input",
        "data-and-model",
        {"fill": "#ffcc99", "color": "#3f3f76", "border": _box("#7f7f7f")},
    ),
    CellStyleSpec(
        "output",
        "data-and-model",
        {
            "fill": "#f2f2f2",
            "color": "#3f3f3f",
            "bold": True,
            "border": _box("#3f3f3f"),
        },
    ),
    CellStyleSpec(
        "calculation",
        "data-and-model",
        {
            "fill": "#f2f2f2",
            "color": "#fa7d00",
            "bold": True,
            "border": _box("#7f7f7f"),
        },
    ),
    CellStyleSpec(
        "check-cell",
        "data-and-model",
        {
            "fill": "#a5a5a5",
            "color": "#ffffff",
            "bold": True,
            "border": _box("#3f3f3f", "double"),
        },
    ),
    CellStyleSpec(
        "linked-cell",
        "data-and-model",
        {"color": "#fa7d00", "border": _under("#ff8001", "double")},
    ),
    CellStyleSpec(
        "note", "data-and-model", {"fill": "#ffffcc", "border": _box("#b2b2b2")}
    ),
    CellStyleSpec("warning-text", "data-and-model", {"color": "#ff0000"}),
    CellStyleSpec(
        "explanatory-text", "data-and-model", {"color": "#7f7f7f", "italic": True}
    ),
    CellStyleSpec(
        "title",
        "titles-and-headings",
        {"fontFamily": "brand:heading", "fontSize": 24, "color": "theme:primary"},
    ),
    CellStyleSpec(
        "heading-1",
        "titles-and-headings",
        {
            "fontFamily": "brand:heading",
            "fontSize": 20,
            "bold": True,
            "color": "theme:primary",
            "border": _under("theme:primary", "thick"),
        },
    ),
    CellStyleSpec(
        "heading-2",
        "titles-and-headings",
        {
            "fontFamily": "brand:heading",
            "fontSize": 17,
            "bold": True,
            "color": "theme:primary",
            "border": _under("theme:primary-lighter-40", "thick"),
        },
    ),
    CellStyleSpec(
        "heading-3",
        "titles-and-headings",
        {
            "fontFamily": "brand:heading",
            "bold": True,
            "border": _under("theme:primary-lighter-60", "medium"),
        },
    ),
    CellStyleSpec(
        "heading-4",
        "titles-and-headings",
        {"fontFamily": "brand:heading", "bold": True},
    ),
    CellStyleSpec(
        "total",
        "titles-and-headings",
        {
            "bold": True,
            "border": {
                "top": {"style": "thin", "color": "theme:primary"},
                "bottom": {"style": "double", "color": "theme:primary"},
            },
        },
    ),
    *(
        style
        for role in ("primary", "secondary", "accent", "accent4", "accent5", "accent6")
        for style in _themed(role)
    ),
)

CELL_STYLE_NAMES: frozenset[str] = frozenset(style.name for style in CELL_STYLES)
