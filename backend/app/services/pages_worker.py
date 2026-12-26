"""Reading a Pages file, in a worker process, for :mod:`worker_host`.

The host loads this module by path and calls :func:`start` with ``<file bytes>
<cells> <address space bytes>``; this imports the standard library and docling
and nothing of Initiative.

A request is ``{"path"}``: a ``.pages`` file on disk, of any version. The
answer is ``{"blocks": [...]}``, the body in reading order, each block one of

- ``{"runs", "heading", "list"}``: a paragraph. A run is ``[text, formats,
  link]``, its formats as :data:`_FORMATS` names them; ``heading`` is its level
  or ``None``; ``list`` is ``[depth, whether it is numbered]`` or ``None``;
- ``{"rows"}``: a table, each cell ``[text, whether it is a header, rows it
  covers, columns it covers]``;
- ``{"picture"}``: a picture, by its path in the file.

It is ``{"too_large": true}`` for a file that decompresses to more than ``<file
bytes>`` or whose tables hold more than ``<cells>`` cells, and ``{"error"}`` for
one that cannot be read. The process's address space is bounded where the
platform allows it; a read that runs out of memory is answered as too large,
with ``"replace": true``, and the worker exits.
"""

from __future__ import annotations

import zipfile
from collections.abc import Callable
from typing import Any

from docling.backend.iwork import pages_iwa, pages_xml
from docling.backend.iwork.content import Paragraph, Picture, Run
from docling_core.types.doc import DocItemLabel, Script, TableData

_FORMATS = ("bold", "italic", "underline", "strikethrough")


class _TooLarge(Exception):
    pass


def _run(run: Run) -> list[Any]:
    look = run.formatting
    formats = [name for name in _FORMATS if look and getattr(look, name)]
    if look and look.script != Script.BASELINE:
        formats.append(look.script.value)
    return [run.text, formats, run.hyperlink]


def _paragraph(paragraph: Paragraph) -> dict[str, Any]:
    listed = paragraph.list_label
    return {
        "runs": [_run(run) for run in paragraph.runs],
        "heading": 1 if paragraph.label == DocItemLabel.TITLE else paragraph.level,
        "list": [listed.depth, listed.enumerated] if listed else None,
    }


def _table(table: TableData, cells: int) -> dict[str, Any]:
    """The table's rows, with the empty cells it leaves out put back."""
    if table.num_rows * table.num_cols > cells:
        raise _TooLarge
    grid: list[list[list[Any] | None]] = [
        [["", False, 1, 1] for _ in range(table.num_cols)]
        for _ in range(table.num_rows)
    ]
    for cell in table.table_cells:
        top, left = cell.start_row_offset_idx, cell.start_col_offset_idx
        bottom = min(cell.end_row_offset_idx, table.num_rows)
        right = min(cell.end_col_offset_idx, table.num_cols)
        for row in range(top, bottom):
            grid[row][left:right] = [None] * (right - left)
        grid[top][left] = [cell.text, cell.column_header, bottom - top, right - left]
    return {"rows": [[cell for cell in row if cell is not None] for row in grid]}


def _blocks(path: str, limit: int, cells: int) -> list[dict[str, Any]]:
    with zipfile.ZipFile(path) as package:
        index = next(
            (name for name in package.namelist() if name.startswith("index.xml")), None
        )
        content = (
            pages_iwa.read_content(package, package.infolist(), limit, limit, "")
            if index is None
            else pages_xml.read_content(package, index, limit, "")
        )
    blocks: list[dict[str, Any]] = []
    for block in content.blocks:
        if isinstance(block, Paragraph):
            blocks.append(_paragraph(block))
        elif isinstance(block, TableData):
            blocks.append(_table(block, cells))
            cells -= block.num_rows * block.num_cols
        elif isinstance(block, Picture) and block.data is not None:
            blocks.append({"picture": block.name})
    return blocks


def answer(request: dict[str, Any], limit: int, cells: int) -> dict[str, Any]:
    """The blocks a Pages file holds, or why it can't be read."""
    try:
        return {"blocks": _blocks(request["path"], limit, cells)}
    except _TooLarge:
        return {"too_large": True}
    except MemoryError:
        return {"too_large": True, "replace": True}
    except Exception as error:  # every read failure is one answer
        return {"error": str(error) or type(error).__name__}


def start(arguments: list[str]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Set the process's bounds, and answer requests within them."""
    limit, cells, address_space = (int(value) for value in arguments)
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (address_space, address_space))
    except ImportError, ValueError, OSError:
        pass
    return lambda request: answer(request, limit, cells)
