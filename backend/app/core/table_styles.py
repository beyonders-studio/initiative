"""The table styles documents and spreadsheets offer, and how one draws a cell.

Each is a look in gray or one of the theme's accents: what it sets on each part
of a table, in ``CellStyle``'s own terms. A table keeps a style's name and which
parts are on; its cells are not written to, so stripes follow its rows and a
cell's own formatting draws over them. The frontend reads the styles from
``tools.json`` (``scripts/build_tool_records.py``) and draws them by the same
rules (``frontend/src/ui/table-style.ts``); the two are held to one set of cases
(``table-style.fixture.json``).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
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


@dataclass(frozen=True)
class TableShape:
    """A table as its style sees it: how big it is, how many header rows it
    has, and which of its other parts are on."""

    rows: int
    cols: int
    header_rows: int = 0
    total_row: bool = False
    first_column: bool = False
    last_column: bool = False
    row_stripes: bool = False
    column_stripes: bool = False


@dataclass(frozen=True)
class _Cell:
    """A cell by the rows and columns it covers, merged ones all of theirs."""

    top: int
    left: int
    bottom: int
    right: int


def _stripe(spec: TableStyleSpec, kind: str, at: int) -> tuple[str, int, int]:
    """Which of two stripes, taking turns, a row or column is in, and how many
    more of it come before and after."""
    first = spec.parts.get(kind, {}).get("size", 1)
    second = spec.parts.get(f"{kind}2", {}).get("size", 1)
    into = at % (first + second) - first
    if into < 0:
        return kind, into + first, -into - 1
    return f"{kind}2", into, second - into - 1


def _parts(
    spec: TableStyleSpec, shape: TableShape, at: _Cell, stripe: int
) -> list[tuple[str, tuple[int, int, int, int]]]:
    """The parts a cell is in, in the order they draw, each with the block the
    part covers: its first row and column, and its last."""
    last_row, last_col = shape.rows - 1, shape.cols - 1
    header = at.top < shape.header_rows
    total = shape.total_row and not header and at.bottom == last_row
    body = not header and not total
    first = shape.first_column and at.left == 0
    column = at.left - shape.first_column
    across, left, right = _stripe(spec, "columnStripe", column)
    down, above, below = _stripe(spec, "rowStripe", stripe)
    found = [
        ("whole", True, (0, 0, last_row, last_col)),
        (
            across,
            shape.column_stripes and body and not first,
            (0, at.left - left, last_row, at.right + right),
        ),
        (
            down,
            shape.row_stripes and body,
            (at.top - above, 0, at.bottom + below, last_col),
        ),
        ("headerRow", header, (0, 0, shape.header_rows - 1, last_col)),
        ("totalRow", total, (at.top, 0, last_row, last_col)),
        ("firstColumn", first, (0, 0, last_row, at.right)),
        (
            "lastColumn",
            shape.last_column and at.right == last_col,
            (0, at.left, last_row, last_col),
        ),
    ]
    return [(part, block) for part, on, block in found if on]


def _edges(
    spec: TableStyleSpec, shape: TableShape, at: _Cell, stripe: int
) -> dict[str, tuple[int, dict[str, str]]]:
    """Each side's line as the parts the cell is in draw it, with the rank of
    the part it came from."""
    out: dict[str, tuple[int, dict[str, str]]] = {}
    for part, (top, left, bottom, right) in _parts(spec, shape, at, stripe):
        border = spec.parts.get(part, {}).get("border")
        if not border:
            continue
        for side, name in (
            ("top", "top" if at.top == top else "insideH"),
            ("right", "right" if at.right == right else "insideV"),
            ("bottom", "bottom" if at.bottom == bottom else "insideH"),
            ("left", "left" if at.left == left else "insideV"),
        ):
            if name in border:
                out[side] = (TABLE_PARTS.index(part), border[name])
    return out


def over_table(look: dict[str, Any], own: dict[str, Any]) -> dict[str, Any]:
    """A cell's own formatting over its table's look: each of its sides, and
    everything else it sets, wins."""
    border = {**look.get("border", {}), **(own.get("border") or {})}
    return {**look, **own, **({"border": border} if border else {})}


def table_cell_look(
    spec: TableStyleSpec,
    shape: TableShape,
    row: int,
    col: int,
    *,
    row_span: int = 1,
    col_span: int = 1,
    stripe: int | None = None,
) -> dict[str, Any]:
    """What a table's style draws on the cell at ``row`` and ``col``, as a
    ``CellStyle``. ``stripe`` is its row's place among the rows shown under the
    header, where some are hidden. The line between two cells is one line: each
    has it as the later of their parts draws it."""
    at = _Cell(row, col, row + row_span - 1, col + col_span - 1)
    if stripe is None:
        stripe = row - shape.header_rows
    look: dict[str, Any] = {}
    for part, _ in _parts(spec, shape, at, stripe):
        look |= {
            k: v
            for k, v in spec.parts.get(part, {}).items()
            if k not in ("border", "size")
        }
    edges = _edges(spec, shape, at, stripe)
    for side, facing, inside, across in (
        ("top", "bottom", at.top > 0, replace(at, top=row - 1, bottom=row - 1)),
        (
            "right",
            "left",
            at.right < shape.cols - 1,
            replace(at, left=at.right + 1, right=at.right + 1),
        ),
        (
            "bottom",
            "top",
            at.bottom < shape.rows - 1,
            replace(at, top=at.bottom + 1, bottom=at.bottom + 1),
        ),
        ("left", "right", at.left > 0, replace(at, left=col - 1, right=col - 1)),
    ):
        beside = stripe + {"top": -1, "bottom": 1}.get(side, 0)
        other = _edges(spec, shape, across, beside).get(facing) if inside else None
        if other and (side not in edges or other[0] > edges[side][0]):
            edges[side] = other
    if edges:
        look["border"] = {
            side: dict(edges[side][1])
            for side in ("top", "right", "bottom", "left")
            if side in edges
        }
    return look
