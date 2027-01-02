"""The table styles documents and spreadsheets offer, and how one draws a cell.

Each is a look in gray or one of the theme's accents: what it sets on each part
of a table, in ``CellStyle``'s own terms. A table keeps a style's name and which
parts are on; its cells are not written to, so stripes follow its rows and a
cell's own formatting draws over them. The frontend reads the styles from
``tools.json`` (``scripts/build_tool_records.py``) and works out how each cell
looks (``frontend/src/ui/table-style.ts``), for exports too
(:func:`app.services.editor_engine.table_looks`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: A table's parts in the order they draw, later ones over earlier, as Word
#: orders them. The second of a pair of stripes is only in a workbook's own
#: styles.
TABLE_PARTS = (
    "whole",
    "columnStripe",
    "columnStripe2",
    "rowStripe",
    "rowStripe2",
    "headerRow",
    "totalRow",
    "firstColumn",
    "lastColumn",
)

#: The sides a part of a style can draw: those of the block it covers, and
#: between its cells.
PART_SIDES = ("top", "right", "bottom", "left", "insideH", "insideV")

#: The parts a table turns on or off, as it keeps them.
TABLE_SWITCHES = (
    "headerRow",
    "totalRow",
    "firstColumn",
    "lastColumn",
    "rowStripes",
    "columnStripes",
)


@dataclass(frozen=True)
class TableStyleSpec:
    """``parts`` is each part's look. A part's ``border`` has the sides of the
    block it covers, and ``insideH`` and ``insideV`` between its cells. A
    stripe's ``size`` is how many rows or columns it takes, one where it says
    none."""

    name: str
    look: str
    role: str
    parts: dict[str, dict[str, Any]]


def _styles(
    role: str, color: str, line: str, pale: str, mid: str
) -> tuple[TableStyleSpec, ...]:
    """The looks in one color: ``color`` itself, a line in it, and the two
    tints its cells are filled with."""

    def edge(style: str, tone: str) -> dict[str, str]:
        return {"style": style, "color": tone}

    none = edge("none", "#000000")
    thin, medium = edge("thin", line), edge("medium", color)
    bold: dict[str, Any] = {"bold": True}
    filled = {"bold": True, "fill": color}
    total = {"bold": True, "border": {"top": edge("double", color)}}
    stripes = {"columnStripe": {"fill": pale}, "rowStripe": {"fill": pale}}
    ends = {"firstColumn": bold, "lastColumn": bold}
    open_sides = {"left": none, "right": none, "insideV": none}
    box = dict.fromkeys(("top", "right", "bottom", "left"), thin)
    return (
        TableStyleSpec(
            f"lines-{role}",
            "lines",
            role,
            {
                "whole": {
                    "border": {
                        **open_sides,
                        "top": medium,
                        "bottom": medium,
                        "insideH": none,
                    }
                },
                **stripes,
                "headerRow": {"bold": True, "border": {"bottom": thin}},
                "totalRow": {"bold": True, "border": {"top": thin}},
                **ends,
            },
        ),
        TableStyleSpec(
            f"header-{role}",
            "header",
            role,
            {
                "whole": {"border": {**box, "insideH": thin, "insideV": none}},
                **stripes,
                "headerRow": filled,
                "totalRow": total,
                **ends,
            },
        ),
        TableStyleSpec(
            f"grid-{role}",
            "grid",
            role,
            {
                "whole": {"border": {**box, "insideH": thin, "insideV": thin}},
                **stripes,
                "headerRow": {"bold": True, "border": {"bottom": medium}},
                "totalRow": total,
                **ends,
            },
        ),
        TableStyleSpec(
            f"filled-{role}",
            "filled",
            role,
            {
                "whole": {
                    "fill": pale,
                    "border": {
                        **open_sides,
                        "top": none,
                        "bottom": none,
                        "insideH": none,
                    },
                },
                "columnStripe": {"fill": mid},
                "rowStripe": {"fill": mid},
                "headerRow": filled,
                "totalRow": filled,
                **ends,
            },
        ),
    )


#: Every table style, a color at a time.
TABLE_STYLES: tuple[TableStyleSpec, ...] = (
    *_styles("gray", "#595959", "#a6a6a6", "#f2f2f2", "#d9d9d9"),
    *(
        style
        for role in ("primary", "secondary", "accent", "accent4", "accent5", "accent6")
        for style in _styles(
            role,
            f"theme:{role}",
            f"theme:{role}-lighter-40",
            f"theme:{role}-lighter-80",
            f"theme:{role}-lighter-60",
        )
    ),
)

TABLE_STYLES_BY_NAME = {style.name: style for style in TABLE_STYLES}


def table_shape(
    kept: dict[str, Any], rows: int, cols: int, header_rows: int, **on: bool
) -> dict[str, Any]:
    """A table as its style sees it (``TableShape``, ``table-style.ts``):
    how big it is, how many header rows it has, and which of its other parts
    are on, as the table has ``kept`` them, or ``on``."""
    return {
        "rows": rows,
        "cols": cols,
        "headerRows": header_rows,
        **{part: kept.get(part) is True for part in TABLE_SWITCHES[1:]},
        **on,
    }


def over_table(look: dict[str, Any], own: dict[str, Any]) -> dict[str, Any]:
    """A cell's own formatting over its table's look: each of its sides, and
    everything else it sets, wins."""
    border = {**look.get("border", {}), **(own.get("border") or {})}
    return {**look, **own, **({"border": border} if border else {})}
