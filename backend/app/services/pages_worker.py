"""Reading a Pages file, in a worker process, for :mod:`worker_host`.

The host loads this module by path and calls :func:`start` with ``<file bytes>
<cells> <address space bytes>``; this imports the standard library and docling
and nothing of Initiative.

A request is ``{"path"}``: a ``.pages`` file on disk, of any version. The
answer is ``{"blocks": [...]}``, the body in reading order, each block one of

- ``{"runs", "heading", "list"}``: a paragraph. A run is ``[text, look,
  link]``, its look as :data:`_Look` describes; ``heading`` is its level or
  ``None``; ``list`` is ``[depth, whether it is numbered]`` or ``None``;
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

import re
import zipfile
from collections.abc import Callable
from typing import Any
from xml.etree.ElementTree import Element

from docling.backend.iwork import archives, legacy, pages_iwa, pages_xml
from docling.backend.iwork.content import Paragraph, Picture, Run, StorageRuns
from docling_core.types.doc import DocItemLabel, TableData
from google.protobuf.message import DecodeError
from numbers_parser.generated.TSWPArchives_pb2 import (
    CharacterStyleArchive,
    ParagraphStyleArchive,
)

#: What a style says of its text: ``bold``, ``italic``, ``underline``,
#: ``strikethrough``, ``sub`` and ``super``, on or off; ``font``, its family's
#: name; ``size``, in points; ``color`` and ``fill``, as ``#rrggbb`` or empty.
#: The reader keeps the first six of a character style, and nothing of a
#: paragraph's, so a run's look is read here and travels as its formatting.
_Look = dict[str, Any]

_CAMEL_CASE = re.compile("(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


class _TooLarge(Exception):
    pass


def _font(name: str) -> _Look:
    """A font by its PostScript name (``TimesNewRomanPS-BoldMT``): its family,
    and the formats its face has."""
    family, _, face = name.partition("-")
    look: _Look = {}
    if "Bold" in face:
        look["bold"] = True
    if "Italic" in face or "Oblique" in face:
        look["italic"] = True
    # A system font's name starts with a dot, and is not one to ask for.
    named = "" if family.startswith(".") else re.sub("(PSMT|PS|MT)$", "", family)
    return look | {"font": _CAMEL_CASE.sub(" ", named)}


def _hex(*channels: float) -> str:
    return "#" + "".join(f"{round(min(max(c, 0), 1) * 255):02x}" for c in channels)


def _script(number: int) -> _Look:
    script = archives.SCRIPTS.get(number)
    return {name: script is not None and script.value == name for name in _SCRIPTS}


_SCRIPTS = ("sub", "super")


# A file since 2013: Apple's own messages, as numbers-parser has them.


def _iwa_color(color: Any) -> str:
    if color.HasField("a") and not color.a:
        return ""
    if color.model == color.white:
        return _hex(color.w, color.w, color.w)
    if color.model == color.cmyk:
        return _hex(*((1 - ink) * (1 - color.k) for ink in (color.c, color.m, color.y)))
    return _hex(color.r, color.g, color.b)


def _iwa_look(says: Any) -> _Look:
    look: _Look = {}
    for name, key in (
        ("bold", "bold"),
        ("italic", "italic"),
        ("underline", "underline"),
        ("strikethru", "strikethrough"),
    ):
        if says.HasField(name):
            look[key] = bool(getattr(says, name))
    if says.HasField("superscript"):
        look |= _script(says.superscript)
    if says.HasField("font_name"):
        look |= _font(says.font_name)
    if says.HasField("font_size"):
        look["size"] = says.font_size
    for name, key in (("font_color", "color"), ("background_color", "fill")):
        if says.HasField(name):
            look[key] = _iwa_color(getattr(says, name))
        elif getattr(says, f"{name}_null"):
            look[key] = ""
    return look


def _iwa_storage_runs(
    fields: dict[int, list[int | bytes]], objects: dict[int, archives.IWAObject]
) -> StorageRuns:
    """The reader's own, with each run's look, its paragraph's included, in
    place of its formatting."""

    def looks(field: int, kind: int, message: Any) -> list[tuple[int, _Look | None]]:
        def look(payload: bytes) -> _Look:
            layers: list[_Look] = []
            followed: set[int] = set()
            while True:
                try:
                    style = message.FromString(payload)
                except DecodeError:
                    break
                layers.append(_iwa_look(style.char_properties))
                parent = style.super.parent.identifier
                above = objects.get(parent)
                if parent in followed or above is None or above.message_type != kind:
                    break
                followed.add(parent)
                payload = above.payload
            return {key: on for layer in reversed(layers) for key, on in layer.items()}

        return archives.iwa_object_runs(fields, field, objects, kind, look)

    paragraphs = looks(
        archives.STORAGE_PARAGRAPH_STYLE_FIELD,
        archives.TSWP_PARAGRAPH_STYLE,
        ParagraphStyleArchive,
    )
    characters = looks(
        archives.STORAGE_CHARACTER_STYLE_FIELD,
        archives.TSWP_CHARACTER_STYLE,
        CharacterStyleArchive,
    )
    both: list[Any] = []
    paragraph: _Look = {}
    character: _Look = {}
    runs = [(at, True, look) for at, look in paragraphs]
    runs += [(at, False, look) for at, look in characters]
    for at, starts, look in sorted(runs, key=lambda run: run[0]):
        if starts:
            paragraph = look or {}
        else:
            character = look or {}
        both.append((at, paragraph | character))
    return _read_storage_runs(fields, objects)._replace(characters=both)


# A file from iWork '09: XML.


def _sf(name: str) -> str:
    return f"{{{legacy.SF_NAMESPACE}}}{name}"


def _sfa(element: Element, name: str) -> str | None:
    return element.get(f"{{{legacy.SFA_NAMESPACE}}}{name}")


def _xml_color(color: Element) -> str:
    def channels(names: str) -> list[float]:
        return [float(_sfa(color, name) or 0) for name in names]

    if _sfa(color, "a") and not channels("a")[0]:
        return ""
    if _sfa(color, "w"):
        return _hex(*channels("www"))
    if _sfa(color, "c"):
        *inks, black = channels("cmyk")
        return _hex(*((1 - ink) * (1 - black) for ink in inks))
    return _hex(*channels("rgb"))


def _xml_look(style: Element) -> _Look:
    look: _Look = {}
    font: _Look = {}
    properties = style.find(_sf("property-map"))
    for said in style if properties is None else properties:
        # One with nothing in it is its parent's.
        value = next(iter(said), None)
        if value is None:
            continue
        number = float(_sfa(value, "number") or 0)
        if said.tag in legacy.SF_PROPERTY_LABELS:
            look[legacy.SF_PROPERTY_LABELS[said.tag]] = bool(number)
        elif said.tag == legacy.SF_SUPERSCRIPT:
            look |= _script(int(number))
        elif said.tag == _sf("fontName"):
            font = _font(_sfa(value, "string") or "")
        elif said.tag == _sf("fontSize") and number:
            look["size"] = number
        elif said.tag in (_sf("fontColor"), _sf("textBackground")):
            key = "color" if said.tag == _sf("fontColor") else "fill"
            look[key] = _xml_color(value) if value.tag == _sf("color") else ""
    return look | font


class _XmlLooks(dict[str | None, _Look]):
    """The looks of a file's character styles, with its paragraph styles'."""

    paragraphs: dict[str | None, _Look]


def _legacy_styles(root: Element, tag: str, decode: Callable[[Element], Any]) -> Any:
    """The reader's own, with looks as what a character style is read as."""
    if tag != legacy.SF_CHARACTER_STYLE:
        return _read_legacy_styles(root, tag, decode)

    def looks(kind: str) -> dict[str | None, _Look]:
        styles = _read_legacy_styles(root, kind, lambda style: style)

        def look(style: Element | None) -> _Look:
            layers: list[_Look] = []
            followed: set[int] = set()
            while style is not None and id(style) not in followed:
                followed.add(id(style))
                layers.append(_xml_look(style))
                style = styles.get(style.get(legacy.SF_ATTR_PARENT_IDENT))
            return {key: on for layer in reversed(layers) for key, on in layer.items()}

        return {name: look(style) for name, style in styles.items()}

    characters = _XmlLooks(looks(tag))
    characters.paragraphs = looks(legacy.SF_PARAGRAPH_STYLE)
    return characters


def _legacy_runs(paragraph: Element, styles: Any) -> tuple[Run, ...]:
    """The reader's own, each on its paragraph's look."""
    named = paragraph.get(legacy.SF_ATTR_STYLE)
    look = getattr(styles, "paragraphs", {}).get(named) or {}
    return tuple(
        run._replace(formatting=look | (run.formatting or {}))
        for run in _read_legacy_runs(paragraph, styles)
    )


_read_storage_runs = archives.iwa_storage_runs
_read_legacy_styles = legacy.legacy_styles
_read_legacy_runs = legacy.legacy_runs
archives.iwa_storage_runs = _iwa_storage_runs  # ty: ignore[invalid-assignment]
pages_xml.legacy_styles = _legacy_styles  # ty: ignore[invalid-assignment]
pages_xml.legacy_runs = _legacy_runs  # ty: ignore[invalid-assignment]


def _paragraph(paragraph: Paragraph) -> dict[str, Any]:
    listed = paragraph.list_label
    return {
        "runs": [[run.text, run.formatting, run.hyperlink] for run in paragraph.runs],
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
