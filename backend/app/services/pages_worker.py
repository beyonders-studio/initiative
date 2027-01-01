"""Reading a Pages file, in a worker process, for :mod:`worker_host`.

The host loads this module by path and calls :func:`start` with ``<file bytes>
<cells> <address space bytes>``; this imports the standard library and docling
and nothing of Initiative.

A request is ``{"path"}``: a ``.pages`` file on disk, of any version. The
answer is ``{"blocks": [...]}``, the body in reading order, each block one of

- ``{"runs", "heading", "list"}``: a paragraph. A run is ``[text, look,
  link]``, its look as :data:`_Look` describes, or what stands in the text,
  with its ``look``: ``{"field"}``, a page number (``PAGE``) or how many there
  are (``NUMPAGES``), or ``{"note"}``, a footnote by its number. ``heading`` is
  its level or ``None``; ``list`` is ``[depth, whether it is numbered]`` or
  ``None``;
- ``{"rows", "widths"}``: a table, each cell ``[text, whether it is a header,
  rows it covers, columns it covers, look]``. Its text is a list of blocks where
  it has a look, which is its ``fill`` and its words' ``side`` and ``valign``.
  ``widths``, where the file says them, are its columns', in points;
- ``{"picture"}``: a picture, by its path in the file;
- ``{"shape", "blocks"}``: a text box, as :meth:`_Reader._shape` describes it;
- ``{"group", "blocks"}``: several drawn as one, the last over the others, each
  ``{"at", "blocks"}``: its left, top, width and height within the group, in
  points, and what it is;
- ``{"note", "blocks"}``: a footnote's words;
- ``{"part", "pages", "place", "blocks"}``: what a ``header`` or ``footer``
  says at its ``left``, ``center`` or ``right``, on the pages it is for
  (``default``, ``first``, ``even``);
- ``{"page"}``: which of those the document has, named as Word names them;
- ``{"comment", "said"}``: a comment by its name, and what was said in it, first
  to last, each ``[text, author or None, seconds since 2001 or None]``. The
  words it is on have its name in their look's ``comments``.

It is ``{"too_large": true}`` for a file that decompresses to more than ``<file
bytes>`` or whose tables hold more than ``<cells>`` cells, and ``{"error"}`` for
one that cannot be read. The process's address space is bounded where the
platform allows it; a read that runs out of memory is answered as too large,
with ``"replace": true``, and the worker exits.
"""

from __future__ import annotations

import math
import re
import zipfile
from collections.abc import Callable, Iterator
from copy import deepcopy
from functools import cache
from typing import Any
from xml.etree.ElementTree import Element, SubElement

from docling.backend.iwork import archives, legacy, pages_iwa, pages_xml
from docling.backend.iwork.content import (
    Block,
    Paragraph,
    Picture,
    Run,
    StorageRuns,
)
from docling.backend.iwork.iwa import IWAObject
from docling_core.types.doc import DocItemLabel, TableData
from google.protobuf.message import DecodeError
from numbers_parser.generated.TSCEArchives_pb2 import ASTNodeArrayArchive
from numbers_parser.generated.TSDArchives_pb2 import (
    CommentStorageArchive,
    ScalarPathSourceArchive,
    StrokePatternArchive,
)
from numbers_parser.generated.TSKArchives_pb2 import AnnotationAuthorArchive
from numbers_parser.generated.TSPMessages_pb2 import Path
from numbers_parser.generated.TSTArchives_pb2 import (
    CellStyleArchive,
    HeaderStorageBucket,
    MergeRegionMapArchive,
    TableModelArchive,
    TableStyleArchive,
    Tile,
)
from numbers_parser.generated.TSWPArchives_pb2 import (
    CharacterStyleArchive,
    HighlightArchive,
    NumberAttachmentArchive,
    ParagraphStyleArchive,
    ShapeInfoArchive,
    ShapeStyleArchive,
    StorageArchive,
    TextualAttachmentArchive,
)

#: What a style says of its text: ``bold``, ``italic``, ``underline``,
#: ``strikethrough``, ``sub`` and ``super``, on or off; ``font``, its family's
#: name; ``size``, in points; ``color`` and ``fill``, as ``#rrggbb`` or empty.
#: The reader keeps the first six of a character style, and nothing of a
#: paragraph's, so a run's look is read here and travels as its formatting.
_Look = dict[str, Any]

#: About how wide a letter of a header is, in points.
_POINTS_PER_LETTER = 5

_CAMEL_CASE = re.compile("(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


class _TooLarge(Exception):
    pass


# What the reader has no place for travels as text it carries: a mark, one
# private character, that says what stands there (a note, a page number) or
# where a group of blocks starts and ends (a text box, a note's words).

_FIRST_MARK, _LAST_MARK = 0xF0000, 0xFFFFD
_MARK = re.compile(f"([{chr(_FIRST_MARK)}-{chr(_LAST_MARK)}])")
_CLOSE = "close"
#: What each mark in the file being read says. A process reads one at a time.
_marks: list[dict[str, Any]] = []
#: What is said in each comment of that file, by its name.
_said: dict[str, list[list[Any]]] = {}
#: The most the text's looks name its comments, all told.
_MAX_COMMENTED = 1_000_000


def _mark(**says: Any) -> str:
    if _FIRST_MARK + len(_marks) > _LAST_MARK:
        raise _TooLarge
    _marks.append(says)
    return chr(_FIRST_MARK + len(_marks) - 1)


def _note() -> tuple[str, str]:
    """The mark a footnote's number stands as, and the one its words open with."""
    number = len(_marks)
    return _mark(note=number), _mark(opens={"note": number})


def _group(opens: str, blocks: list[Block]) -> list[Block]:
    """``blocks``, from the mark that ``opens`` their group to its end."""
    first, last = (
        Paragraph((Run(mark, None),), DocItemLabel.TEXT, None)
        for mark in (opens, _mark(**{_CLOSE: True}))
    )
    return [first, *blocks, last]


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


def _layered(layers: Iterator[_Look]) -> _Look:
    """What a style and those it builds on say together, given nearest first."""
    return {key: on for layer in reversed(list(layers)) for key, on in layer.items()}


def _iwa_styles(
    payload: bytes, kind: int, message: Any, objects: dict[int, IWAObject]
) -> Iterator[Any]:
    """A style, and each one it builds on."""
    followed: set[int] = set()
    while True:
        try:
            style = message.FromString(payload)
        except DecodeError:
            return
        yield style
        parent = getattr(style.super, "super", style.super).parent.identifier
        above = objects.get(parent)
        if parent in followed or above is None or above.message_type != kind:
            return
        followed.add(parent)
        payload = above.payload


def _iwa_comments(
    fields: dict[int, list[int | bytes]], objects: dict[int, IWAObject]
) -> list[tuple[int, _Look]]:
    """The comments the text is on from each place, where they change: those
    in the table of highlights, each on the text up to the next, and those in
    the table of ones that overlap."""
    storage = StorageArchive()
    try:
        for number, table in (
            (archives.STORAGE_COMMENT_FIELD, storage.table_highlight),
            (_OVERLAPPING, storage.table_overlapping_highlight),
        ):
            for raw in fields.get(number, ()):
                if isinstance(raw, bytes):
                    table.MergeFromString(raw)
    except DecodeError:
        return []
    entries = sorted(storage.table_highlight.entries, key=lambda e: e.character_index)
    ends = [*(entry.character_index for entry in entries[1:]), 2**32]
    spans = {
        (entry.character_index, end, entry.object.identifier)
        for entry, end in zip(entries, ends, strict=False)
    } | {
        (
            each.range.location,
            each.range.location + each.range.length,
            each.field.identifier,
        )
        for each in storage.table_overlapping_highlight.entries
    }
    changes: dict[int, list[tuple[bool, str]]] = {}
    for start, end, highlight in sorted(spans):
        if start < end and _heard(highlight, objects):
            changes.setdefault(start, []).append((True, str(highlight)))
            changes.setdefault(end, []).append((False, str(highlight)))
    on: dict[str, None] = {}
    looks: list[tuple[int, _Look]] = []
    room = _MAX_COMMENTED
    for at, change in sorted(changes.items()):
        # What ends here does before anything starts.
        for starts, name in sorted(change):
            if starts:
                on[name] = None
            else:
                on.pop(name, None)
        room -= len(on)
        if room < 0:
            raise _TooLarge
        looks.append((at, {"comments": list(on)} if on else {}))
    return looks


def _heard(identifier: int, objects: dict[int, IWAObject]) -> bool:
    """Whether a highlight has a comment, whose words and replies' it keeps in
    :data:`_said`. One without is only a color."""

    def read(identifier: int, kind: int, message: Any) -> Any:
        found = objects.get(identifier)
        if found is None or found.message_type != kind:
            return None
        try:
            return message.FromString(found.payload)
        except DecodeError:
            return None

    name = str(identifier)
    if name in _said:
        return True
    highlight = read(identifier, archives.TSWP_COMMENT_FIELD, HighlightArchive)
    if highlight is None:
        return False
    said: list[list[Any]] = []
    ahead, seen = [highlight.commentStorage.identifier], set()
    while ahead:
        current = ahead.pop(0)
        comment = read(current, archives.TSD_COMMENT_STORAGE, CommentStorageArchive)
        if comment is None or current in seen:
            continue
        seen.add(current)
        ahead += [reply.identifier for reply in comment.replies]
        if comment.text.strip():
            author = read(
                comment.author.identifier,
                archives.TSK_ANNOTATION_AUTHOR,
                AnnotationAuthorArchive,
            )
            at = comment.creation_date.seconds
            # The years 2001 to 9000: outside them it is no time.
            timed = 0 < at < 2.2e11
            said.append(
                [comment.text, author.name if author else None, at if timed else None]
            )
    if said:
        _said[name] = said
    return bool(said)


def _iwa_storage_runs(
    fields: dict[int, list[int | bytes]], objects: dict[int, archives.IWAObject]
) -> StorageRuns:
    """The reader's own, with each run's look, its paragraph's included, in
    place of its formatting."""

    def looks(field: int, kind: int, message: Any) -> list[tuple[int, _Look | None]]:
        def look(payload: bytes) -> _Look:
            styles = _iwa_styles(payload, kind, message, objects)
            return _layered(_iwa_look(style.char_properties) for style in styles)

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
    layers: list[_Look] = [{}, {}, {}]
    runs = [
        (at, layer, look)
        for layer, table in enumerate(
            (paragraphs, characters, _iwa_comments(fields, objects))
        )
        for at, look in table
    ]
    for at, layer, look in sorted(runs, key=lambda run: run[0]):
        # A paragraph that names no style goes on in the one before it.
        if look is not None or layer:
            layers[layer] = look or {}
        both.append((at, layers[0] | layers[1] | layers[2]))
    return _read_storage_runs(fields, objects)._replace(characters=both)


#: ``TSWP.ShapeStyleArchive``, and the messages a number the page writes is.
_SHAPE_STYLE = 2025
_NUMBER = 2043
_TEXTUAL = (2004, 2007, 2009)
#: The field of ``TSWP.StorageArchive`` with the comments on words others are on.
_OVERLAPPING = StorageArchive.DESCRIPTOR.fields_by_name[
    "table_overlapping_highlight"
].number
_FIELDS = {
    TextualAttachmentArchive.kKindPageNumber: "PAGE",
    TextualAttachmentArchive.kKindPageCount: "NUMPAGES",
}
#: Fields of ``TP.PageMasterArchive``: whether the first page has headers of its
#: own or none, and whether even pages have their own.
_FIRST_DIFFERENT, _FIRST_HIDDEN, _EVEN_DIFFERENT = 18, 28, 19
_PLACES = ("left", "center", "right")


def _iwa_box(shape: Any, objects: dict[int, IWAObject]) -> dict[str, Any]:
    """A text box: its ``width`` and ``height`` in points, its ``angle`` in
    degrees counterclockwise, its ``preset``, as Word names it, its
    ``fill`` and ``outline`` as ``#rrggbb`` or empty, and its outline's
    ``weight`` in points."""

    def look(says: Any) -> _Look:
        found: _Look = {}
        if says.HasField("fill"):
            found["fill"] = _iwa_paint(says.fill)
        if says.HasField("stroke"):
            stroke = says.stroke
            none = stroke.pattern.type == StrokePatternArchive.TSDEmptyPattern
            found["outline"] = "" if none else _iwa_color(stroke.color)
            found["weight"] = _points(stroke.width)
        return found

    geometry, path = shape.super.geometry, shape.pathsource
    drawn = {element.type for element in path.bezier_path_source.path.elements}
    preset = "rect"
    if path.HasField("scalar_path_source"):
        if path.scalar_path_source.type == ScalarPathSourceArchive.kTSDRoundedRectangle:
            preset = "roundRect"
    elif Path.curveTo in drawn and Path.lineTo not in drawn:
        preset = "ellipse"
    box = {
        "width": _points(geometry.size.width),
        "height": _points(geometry.size.height),
        "angle": _points(geometry.angle),
        "preset": preset,
    }
    style = objects.get(shape.style.identifier)
    if style is None or style.message_type != _SHAPE_STYLE:
        return box
    styles = _iwa_styles(style.payload, _SHAPE_STYLE, ShapeStyleArchive, objects)
    return box | _layered(look(each.super.shape_properties) for each in styles)


#: ``TST.TableStyleArchive`` and ``TST.CellStyleArchive``.
_TABLE_STYLE, _CELL_STYLE = 6003, 6004
#: Fields of a table's data store and of an entry of its lists.
_STORE_STYLES, _ENTRY_STYLE = 5, 4
#: What a cell has, by the version of its storage: where its flags are, and each
#: flag up to the last one read, with its field's size and name.
_CELL_FIELDS = {
    4: (
        4,
        (
            (0x2, 4, "cell"),
            (0x80, 4, "text"),
            (0x400, 4, ""),
            (0x800, 4, ""),
            (0x4, 4, ""),
            (0x8, 4, ""),
            (0x100, 4, ""),
            (0x200, 4, "rich"),
        ),
    ),
    5: (
        8,
        (
            (0x1, 16, ""),
            (0x2, 8, ""),
            (0x4, 8, ""),
            (0x8, 4, ""),
            (0x10, 4, "rich"),
            (0x20, 4, "cell"),
            (0x40, 4, "text"),
        ),
    ),
}
#: The cells whose words Pages puts at the right unless told otherwise: a
#: number, a date, a duration and an amount.
_RIGHT = (2, 5, 7, 10)
_SIDES = {0: "left", 1: "right", 2: "center", 3: "justify"}
_VALIGNS = ("top", "middle", "bottom")
#: How many rows a part of a table holds where the file doesn't say.
_TILE_ROWS = 256


def _iwa_side(says: Any) -> _Look:
    """Which side a paragraph style puts its words at; empty for the one they
    read from."""
    known = says.HasField("alignment")
    return {"side": _SIDES.get(says.alignment, "")} if known else {}


def _iwa_cell_look(says: Any) -> _Look:
    look: _Look = {}
    if says.HasField("cell_fill"):
        look["fill"] = _iwa_paint(says.cell_fill)
    if says.HasField("vertical_alignment") and says.vertical_alignment < 3:
        look["valign"] = _VALIGNS[says.vertical_alignment]
    return look


def _iwa_stripe(says: Any) -> _Look:
    look: _Look = {}
    if says.HasField("banded_rows"):
        look["banded"] = says.banded_rows
    if says.HasField("banded_fill"):
        look["fill"] = _iwa_paint(says.banded_fill)
    return look


def _iwa_paint(fill: Any) -> str:
    """A fill as ``#rrggbb``, a gradient's first, or empty for none."""
    stops = fill.gradient.stops
    painted = stops or fill.HasField("color")
    return _iwa_color(stops[0].color if stops else fill.color) if painted else ""


def _iwa_cells(
    store: Any, objects: dict[int, IWAObject]
) -> Iterator[tuple[int, int, bytes, int]]:
    """Each cell a table stores: its row, its column, and where it is in the
    bytes that hold its row's."""
    firsts = {node.value: node.key for node in store.rowTileTree.nodes}
    size = store.tiles.tile_size or _TILE_ROWS
    for each in store.tiles.tiles:
        held = objects.get(each.tile.identifier)
        if held is None or held.message_type != archives.TST_TILE:
            continue
        first = firsts.get(each.tileid, each.tileid * size)
        for row in Tile.FromString(held.payload).rowInfos:
            packed, starts = row.cell_storage_buffer, row.cell_offsets
            wide = 4 if row.has_wide_offsets else 1
            if not packed or not starts:
                packed, starts = (
                    row.cell_storage_buffer_pre_bnc,
                    row.cell_offsets_pre_bnc,
                )
                wide = 1
            for col in range(len(starts) // 2):
                at = int.from_bytes(
                    starts[2 * col : 2 * col + 2], "little", signed=True
                )
                if at >= 0:
                    yield first + row.tile_row_index, col, packed, at * wide


def _iwa_cell_keys(packed: bytes, start: int) -> dict[str, int]:
    """The keys of a cell's ``cell`` and ``text`` styles and of its ``rich``
    text, in the table's lists."""
    flags_at, fields = _CELL_FIELDS[packed[start]]
    flags = int.from_bytes(packed[start + flags_at :][:4], "little")
    keys, at = {}, start + 12
    for flag, size, name in fields:
        if flags & flag:
            if name:
                keys[name] = int.from_bytes(packed[at : at + size], "little")
            at += size
    return keys


def _iwa_merges(
    table: Any, objects: dict[int, IWAObject]
) -> Iterator[tuple[int, int, int, int]]:
    """A table's merged blocks: the first and last row and column of each."""
    for each in table.merge_owner.formula_store.formulas:
        nodes = each.formula.AST_node_array.AST_node
        if not nodes:
            continue
        first = nodes[0]
        if first.AST_node_type == ASTNodeArrayArchive.COLON_TRACT_NODE:
            tract = first.AST_colon_tract
            (down,), (across,) = tract.absolute_row[:1], tract.absolute_column[:1]
            yield (
                down.range_begin,
                across.range_begin,
                down.range_end if down.HasField("range_end") else down.range_begin,
                across.range_end
                if across.HasField("range_end")
                else across.range_begin,
            )
        elif (
            len(nodes) > 2 and nodes[2].AST_node_type == ASTNodeArrayArchive.COLON_NODE
        ):
            # As files saved until 2017 write one.
            last = nodes[1]
            yield (
                first.AST_row.row,
                first.AST_column.column,
                last.AST_row.row,
                last.AST_column.column,
            )
    regions = objects.get(table.base_data_store.merge_region_map.identifier)
    if regions is not None:
        for each in MergeRegionMapArchive.FromString(regions.payload).cell_range:
            left, top = divmod(each.origin.packedData, 1 << 16)
            across, down = divmod(each.size.packedData, 1 << 16)
            yield top, left, top + down - 1, left + across - 1


def _points(number: float) -> float:
    return number if math.isfinite(number) else 0


class _Reader(pages_iwa.PagesReader):
    """The reader, with text boxes, footnotes and page numbers where they
    stand, headers and footers by the pages and the places they are for, and
    tables with the looks of their cells."""

    #: How many cells the file's tables may have.
    room = 0

    def __init__(self, *arguments: Any) -> None:
        super().__init__(*arguments)
        #: The footnotes read so far.
        self._apart: list[Block] = []

    def storage_blocks(self, storage: IWAObject) -> list[Block]:
        try:
            read = StorageArchive.FromString(storage.payload)
        except DecodeError:
            return super().storage_blocks(storage)
        marks: dict[int, str] = {}
        for entry in read.table_attachment.entries:
            if field := self._field(entry.object.identifier):
                marks[entry.character_index] = _mark(field=field)
        notes: list[tuple[str, IWAObject]] = []
        for entry in read.table_footnote.entries:
            note = self._note_words(entry.object.identifier)
            if note is not None:
                marks[entry.character_index], opens = _note()
                notes.append((opens, note))
        # Each takes the place of the one character it is anchored at, which
        # the file counts in UTF-16.
        text = "".join(read.text).encode("utf-16-le")

        def words(start: int, end: int | None = None) -> str:
            return _MARK.sub("\ufffd", text[start:end].decode("utf-16-le", "replace"))

        pieces: list[str] = []
        reached = 0
        for at, mark in sorted(marks.items()):
            pieces += words(reached, 2 * at), mark
            reached = 2 * at + 2
        pieces.append(words(reached))
        read.text[:] = ["".join(pieces)]
        blocks = super().storage_blocks(
            storage._replace(payload=read.SerializePartialToString())
        )
        for opens, note in notes:
            self._apart += _group(opens, self.storage_blocks(note))
        return blocks

    def _field(self, identifier: int) -> str | None:
        """The page number or count an attachment writes, as Word names it."""
        attached = self._objects.get(identifier)
        if attached is None:
            return None
        try:
            if attached.message_type == _NUMBER:
                number = NumberAttachmentArchive.FromString(attached.payload)
                return _FIELDS.get(number.super.kind)
            if attached.message_type in _TEXTUAL:
                written = TextualAttachmentArchive.FromString(attached.payload)
                return _FIELDS.get(written.kind) if written.HasField("kind") else None
        except DecodeError:
            pass
        return None

    def _note_words(self, identifier: int) -> IWAObject | None:
        """A footnote's text, the first time it is asked for."""
        note = self._objects.get(identifier)
        if note is None or note.message_type != archives.TSWP_NOTE:
            return None
        named = archives.iwa_reference_field(note.payload, archives.NOTE_STORAGE_FIELD)
        return self._text(named)

    def _text(self, identifier: int | None) -> IWAObject | None:
        text = self._objects.get(identifier) if identifier is not None else None
        if (
            text is None
            or text.message_type != archives.TSWP_STORAGE_ARCHIVE
            or text.identifier in self._emitted
        ):
            return None
        self._emitted.add(text.identifier)
        return text

    def floating_blocks(self, document: IWAObject) -> list[Block]:
        """What stands on the pages and not in the text, in the order the file
        lists it, the lowest first; the reader's own goes by its numbers."""
        named = archives.iwa_reference_field(
            document.payload, pages_iwa.DOCUMENT_DRAWABLES_FIELD
        )
        listed = self._objects.get(named) if named is not None else None
        blocks: list[Block] = []
        if listed is not None:
            for identifier in archives.iwa_reference_list(listed.payload, 1):
                blocks += self._drawable_blocks(identifier)
        return blocks + super().floating_blocks(document)

    def _parts(
        self, group: IWAObject, left: float = 0, top: float = 0
    ) -> Iterator[list[Block]]:
        """The parts of a group and of the groups in it, each marked with where
        it is, its corner from ``left`` and ``top``."""
        for identifier in archives.iwa_reference_list(
            group.payload, archives.GROUP_CHILDREN_FIELD
        ):
            part = self._objects.get(identifier)
            box = archives.drawable_geometry(part.payload) if part else None
            if part is None or identifier in self._emitted:
                continue
            x, y, width, height = map(_points, box) if box else (0, 0, 0, 0)
            if part.message_type == archives.TSD_GROUP:
                self._emitted.add(identifier)
                yield from self._parts(part, left + x, top + y)
            else:
                at = [left + x, top + y, width, height]
                held = self._drawable_blocks(identifier, part=True)
                yield _group(_mark(opens={"at": at}), held)

    def _drawable_blocks(self, identifier: int, part: bool = False) -> list[Block]:
        drawable = self._objects.get(identifier)
        if (
            drawable is not None
            and drawable.message_type == archives.TSD_GROUP
            and identifier not in self._emitted
        ):
            self._emitted.add(identifier)
            parts = [block for held in self._parts(drawable) for block in held]
            return _group(_mark(opens={"group": True}), parts) if parts else []
        new = identifier not in self._emitted
        blocks = super()._drawable_blocks(identifier)
        if drawable is not None and drawable.message_type == archives.TST_TABULAR_INFO:
            try:
                return self._grid(drawable) if new else blocks
            except _TooLarge, MemoryError:
                raise
            except Exception:
                # Its words alone, as the reader has them.
                return blocks
        if (
            not (blocks or part)
            or drawable is None
            or drawable.message_type != archives.TSWP_SHAPE_INFO
        ):
            return blocks
        try:
            shape = ShapeInfoArchive.FromString(drawable.payload).super
        except DecodeError:
            return blocks
        return _group(_mark(opens={"shape": _iwa_box(shape, self._objects)}), blocks)

    def _grid(self, drawable: IWAObject) -> list[Block]:
        """A table with its cells' looks, as the mark that says it."""
        objects = self._objects
        named = archives.iwa_reference_field(
            drawable.payload, archives.TABULAR_INFO_MODEL_FIELD
        )
        payload = objects[named or 0].payload
        table = TableModelArchive.FromString(payload)
        height, width = table.number_of_rows, table.number_of_columns
        self.room -= height * width
        if self.room < 0:
            raise _TooLarge
        store = table.base_data_store
        (raw,) = archives.safe_fields(payload)[archives.TABLE_DATA_STORE_FIELD]
        fields = archives.safe_fields(raw)
        values = archives.iwa_cell_values(fields, objects)

        def listed(field: int, entry: int) -> dict[int, int]:
            return archives.iwa_value_list(
                fields,
                field,
                objects,
                lambda says, _: (
                    archives.read_reference(says[entry][0]) if entry in says else None
                ),
            )

        styles = listed(_STORE_STYLES, _ENTRY_STYLE)
        rich = listed(archives.STORE_RICH_TEXT_FIELD, archives.ENTRY_RICH_TEXT_FIELD)

        def layers(name: int, kind: int, message: Any) -> Iterator[Any]:
            style = objects.get(name)
            if style is None or style.message_type != kind:
                return iter(())
            return _iwa_styles(style.payload, kind, message, objects)

        def says(name: int) -> _Look:
            """A paragraph style's look, with the side it puts its words at."""
            return _layered(
                _iwa_look(style.char_properties) | _iwa_side(style.para_properties)
                for style in layers(
                    name, archives.TSWP_PARAGRAPH_STYLE, ParagraphStyleArchive
                )
            )

        stripe = _layered(
            _iwa_stripe(style.table_properties)
            for style in layers(
                table.table_style.identifier, _TABLE_STYLE, TableStyleArchive
            )
        )
        banded = stripe.get("fill", "") if stripe.get("banded") else ""

        @cache
        def worn(part: str, striped: bool, cell: int, text: int) -> tuple[_Look, _Look]:
            """The looks of a cell and of its words, in a ``part`` of the
            table, by the keys of the styles it has of its own."""
            plain = f"{part}_cell_style" if part == "body" else f"{part}_style"
            own = styles.get(cell, 0)
            chain = [
                _iwa_cell_look(style.cell_properties)
                for style in layers(
                    own or getattr(table, plain).identifier,
                    _CELL_STYLE,
                    CellStyleArchive,
                )
            ]
            look = _layered(iter(chain))
            if striped and banded and not (own and chain and "fill" in chain[0]):
                look["fill"] = banded
            named = getattr(table, f"{part}_text_style").identifier
            return look, says(styles.get(text, 0) or named)

        @cache
        def written(key: int) -> tuple[list[Block], str]:
            """Text with looks of its own, and the side its first line is at."""
            held = objects[rich[key]]
            named = archives.iwa_reference_field(held.payload, 1)
            storage = objects[named or 0]
            if storage.message_type != archives.TSWP_STORAGE_ARCHIVE:
                return [], ""
            self._emitted.add(storage.identifier)
            entries = StorageArchive.FromString(storage.payload).table_para_style
            sides = [
                says(entry.object.identifier).get("side", "")
                for entry in entries.entries[:1]
            ]
            return self.storage_blocks(storage), "".join(sides)

        stored = {
            (row, col): (packed, at)
            for row, col, packed, at in _iwa_cells(store, objects)
            if row < height and col < width
        }
        covered: set[tuple[int, int]] = set()
        merged: dict[tuple[int, int], tuple[int, int]] = {}
        for top, left, bottom, right in _iwa_merges(table, objects):
            if not (top <= bottom < height and left <= right < width):
                continue
            block = {
                (row, col)
                for row in range(top, bottom + 1)
                for col in range(left, right + 1)
            }
            if covered.isdisjoint(block):
                covered |= block
                merged[top, left] = bottom - top + 1, right - left + 1
        footer = height - table.number_of_footer_rows
        rows: list[list[Any]] = []
        for row in range(height):
            line: list[Any] = []
            rows.append(line)
            body = row - table.number_of_header_rows
            for col in range(width):
                at = row, col
                if at in covered and at not in merged:
                    continue
                down, across = merged.get(at, (1, 1))
                packed, start = stored.get(at, (b"", 0))
                keys = _iwa_cell_keys(packed, start) if packed else {}
                part = (
                    "header_row"
                    if body < 0
                    else "footer_row"
                    if row >= footer
                    else "header_column"
                    if col < table.number_of_header_columns
                    else "body"
                )
                striped = part == "body" and body % 2 == 1
                look, text = worn(
                    part, striped, keys.get("cell", 0), keys.get("text", 0)
                )
                side = text.get("side") or (
                    "right" if packed and packed[start + 1] in _RIGHT else ""
                )
                words: list[Block] = []
                if "rich" in keys:
                    words, own = written(keys["rich"])
                    side = own or side
                elif packed:
                    said = archives.iwa_cell_text(packed, start, values) or ""
                    run = Run(_MARK.sub("\ufffd", said), text)
                    words = [Paragraph((run,), DocItemLabel.TEXT, None)]
                line.append([words, body < 0, down, across, look | {"side": side}])
        headers = objects.get(store.columnHeaders.identifier)
        sizes = (
            {
                each.index: each.size
                for each in HeaderStorageBucket.FromString(headers.payload).headers
            }
            if headers
            else {}
        )
        widths = [
            _points(sizes.get(col, 0) or table.default_column_width)
            for col in range(width)
        ]
        mark = _mark(table={"rows": rows, "widths": widths})
        return [Paragraph((Run(mark, None),), DocItemLabel.TEXT, None)]

    def footnotes(self, storage: IWAObject) -> list[Any]:
        return self._apart

    def page_furniture(self, storage: IWAObject) -> tuple[list[Any], list[Any]]:
        """The headers and footers of the first section that says something in
        one: a document here has one set."""
        fields = archives.safe_fields(storage.payload)
        for _, identifier in archives.iwa_attachment_runs(
            fields, archives.STORAGE_PAGE_MASTER_FIELD
        ):
            master = self._objects.get(identifier)
            if master is None or master.message_type != pages_iwa.TP_PAGE_MASTER:
                continue
            says = archives.safe_fields(master.payload)
            different, hidden, even = (
                says.get(field) == [1]
                for field in (_FIRST_DIFFERENT, _FIRST_HIDDEN, _EVEN_DIFFERENT)
            )
            blocks: list[Block] = []
            for field, pages, has in zip(
                pages_iwa.PAGE_MASTER_HEADER_FOOTER_FIELDS,
                ("first", "even", "default"),
                (different and not hidden, even, True),
                strict=True,
            ):
                named = archives.iwa_reference_field(master.payload, field)
                both = self._objects.get(named) if named is not None else None
                if not has or both is None:
                    continue
                for part, source in (
                    ("header", pages_iwa.HEADERS_FIELD),
                    ("footer", pages_iwa.FOOTERS_FIELD),
                ):
                    texts = archives.iwa_reference_list(both.payload, source)
                    for place, name in zip(_PLACES, texts, strict=False):
                        text = self._text(name)
                        if text is not None and (read := self.storage_blocks(text)):
                            opens = {"part": part, "pages": pages, "place": place}
                            blocks += _group(_mark(opens=opens), read)
            if blocks:
                return blocks + _page(different or hidden, even), []
        return [], []


def _page(first: bool, even: bool) -> list[Block]:
    says = {"titlePg": first, "evenAndOddHeaders": even}
    return _group(_mark(opens={"page": says}), [])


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


def _xml_styles(
    root: Element, kind: str, read: Callable[[Element], _Look]
) -> dict[str | None, _Look]:
    """Every style of a ``kind`` as ``read`` says, on those it builds on."""
    styles = _read_legacy_styles(root, kind, lambda style: style)

    def layers(style: Element | None) -> Iterator[_Look]:
        followed: set[int] = set()
        while style is not None and id(style) not in followed:
            followed.add(id(style))
            yield read(style)
            style = styles.get(style.get(legacy.SF_ATTR_PARENT_IDENT))

    return {name: _layered(layers(style)) for name, style in styles.items()}


def _legacy_styles(root: Element, tag: str, decode: Callable[[Element], Any]) -> Any:
    """The reader's own, with looks as what a character style is read as."""
    if tag != legacy.SF_CHARACTER_STYLE:
        return _read_legacy_styles(root, tag, decode)
    characters = _XmlLooks(_xml_styles(root, tag, _xml_look))
    characters.paragraphs = _xml_styles(root, legacy.SF_PARAGRAPH_STYLE, _xml_look)
    return characters


def _legacy_runs(paragraph: Element, styles: Any) -> tuple[Run, ...]:
    """The reader's own, each on its paragraph's look."""
    named = paragraph.get(legacy.SF_ATTR_STYLE)
    look = getattr(styles, "paragraphs", {}).get(named) or {}
    return tuple(
        run._replace(formatting=look | (run.formatting or {}))
        for run in _read_legacy_runs(paragraph, styles)
    )


_SL = "{http://developer.apple.com/namespaces/sl}"


def _xml_group(into: Element, says: str, paragraphs: list[Element]) -> None:
    """``paragraphs`` at the end of ``into``, in the group the mark ``says``."""
    SubElement(into, legacy.SF_PARAGRAPH).text = says
    into.extend(paragraphs)
    SubElement(into, legacy.SF_PARAGRAPH).text = _mark(**{_CLOSE: True})


def _xml_box(shape: Element, looks: dict[str | None, _Look]) -> dict[str, Any]:
    """A text box, as :func:`_iwa_box` describes one."""
    named = shape.find(f"{_sf('style')}/{_sf('graphic-style-ref')}")
    geometry = shape.find(_sf("geometry"))
    size = geometry.find(_sf("size")) if geometry is not None else None

    def number(of: Element | None, name: str) -> float:
        return _points(float(of.get(name) or 0)) if of is not None else 0

    path = shape.find(f"{_sf('path')}//{_sf('bezier')}")
    drawn = (_sfa(path, "path") or "") if path is not None else ""
    return {
        "preset": "ellipse" if "C" in drawn and "L" not in drawn else "rect",
        "width": number(size, f"{{{legacy.SFA_NAMESPACE}}}w"),
        "height": number(size, f"{{{legacy.SFA_NAMESPACE}}}h"),
        "angle": number(geometry, _sf("angle")),
        **looks.get(_sfa(named, "IDREF") if named is not None else None, {}),
    }


def _xml_paint(style: Element) -> _Look:
    """What a graphic style fills a shape with, and its outline."""
    look: _Look = {}
    fill = style.find(f"{_sf('property-map')}/{_sf('fill')}")
    if fill is not None and len(fill):
        color = next(fill.iter(_sf("color")), None)
        look["fill"] = _xml_color(color) if color is not None else ""
    line = style.find(f"{_sf('property-map')}/{_sf('stroke')}")
    if line is not None and len(line):
        color, pattern = (
            line.find(f".//{_sf('color')}"),
            line.find(f"*/{_sf('pattern')}"),
        )
        none = pattern is not None and pattern.get(_sf("type")) == "empty"
        look["outline"] = "" if none or color is None else _xml_color(color)
        look["weight"] = _points(float(line[0].get(_sf("width")) or 0))
    return look


def _xml_masters(style: Element) -> _Look:
    """What a section's style says of its headers and footers: each by its
    pages, and which pages have their own."""
    look: _Look = {}
    for said in style.find(_sf("property-map")) or ():
        value = next(iter(said), None)
        if value is None:
            continue
        if value.tag == _sf("pagemaster"):
            look[said.tag] = {
                part: value.get(f"{_SL}{part}") for part in ("header", "footer")
            }
        elif value.tag == _sf("number"):
            look[said.tag] = _sfa(value, "number") == "1"
    return look


def _xml_line(style: Element) -> _Look:
    """Where a paragraph style puts a line's words: its side, and its tab
    stops, each how far along it is and its side."""
    look: _Look = {}
    for said in style.find(_sf("property-map")) or ():
        value = next(iter(said), None)
        if value is None:
            continue
        if said.tag == _sf("alignment"):
            look["side"] = {"1": "right", "2": "center"}.get(
                _sfa(value, "number") or "", "left"
            )
        elif said.tag == _sf("tabs"):
            look["stops"] = sorted(
                (float(stop.get(_sf("pos")) or 0), stop.get(_sf("align")) or "left")
                for stop in value.iter(_sf("tabstop"))
            )
    return look


def _xml_at(place: str, paragraph: Element, line: _Look) -> Element:
    """A header's ``paragraph`` with only the words its tabs put at ``place``."""
    own = deepcopy(paragraph)
    at = line.get("side", "left")
    ahead = list(line.get("stops", ()))
    reached = 0.0

    def keep(words: str | None) -> str | None:
        nonlocal reached
        reached += len(words or "") * _POINTS_PER_LETTER
        return words if at == place else None

    def walk(element: Element) -> None:
        nonlocal at
        if element.tag == _sf("tab"):
            # Words that reach past a stop go on to the next.
            while ahead and at == "left" and ahead[0][0] < reached:
                ahead.pop(0)
            side = ahead.pop(0)[1] if ahead else ""
            if side in ("center", "right"):
                at = side
                element.text = None
        element.text = keep(element.text)
        for child in list(element):
            walk(child)
            child.tail = keep(child.tail)
            if at != place and not len(child) and not (child.text or child.tail):
                element.remove(child)

    walk(own)
    return own


def _xml_headers(root: Element, into: Element) -> None:
    """Moves the headers and footers of the first section that says something
    in one ``into`` the text, each in its group."""
    parts = {
        (part, each.get(_sf("name"))): each
        for part in ("header", "footer")
        for each in root.iter(_sf(part))
    }
    styled = legacy.SF_ATTR_STYLE
    styles = _xml_styles(root, _sf("sectionstyle"), _xml_masters)
    lines = _xml_styles(root, legacy.SF_PARAGRAPH_STYLE, _xml_line)
    for section in root.iterfind(f"{_sf('text-storage')}//{_sf('section')}"):
        says = styles.get(section.get(styled), {})
        first = says.get(_sf("pageMasterFirstPageDifferent"), False)
        even = says.get(_sf("pageMasterLeftRightPagesDifferent"), False)
        said = False
        for pages, kind, has in (
            ("default", "Odd", True),
            ("first", "First", first),
            ("even", "Even", even),
        ):
            named = says.get(_sf(f"{kind.lower()}PageMaster"), {})
            for part in ("header", "footer"):
                # The file's own, for a section that names none.
                default = f"SFWPDefault{kind}{part.title()}Identifier"
                holder = parts.get((part, named.get(part) or default)) if has else None
                if holder is None or not "".join(holder.itertext()).strip():
                    continue
                for place in _PLACES:
                    opens = {"part": part, "pages": pages, "place": place}
                    paragraphs = [
                        _xml_at(place, paragraph, lines.get(paragraph.get(styled), {}))
                        for paragraph in holder.iter(legacy.SF_PARAGRAPH)
                    ]
                    if any("".join(each.itertext()).strip() for each in paragraphs):
                        _xml_group(into, _mark(opens=opens), paragraphs)
                said = True
        if said:
            page = {"titlePg": first, "evenAndOddHeaders": even}
            _xml_group(into, _mark(opens={"page": page}), [])
            break
    for each in parts.values():
        each.clear()


def _xml_notes(root: Element, into: Element) -> None:
    """Moves the footnotes ``into`` the text, each in its group, and marks
    where each is; one that is nowhere goes in as text."""
    notes: list[list[Element]] = []
    for holder in root.iter(pages_xml.SF_FOOTNOTES):
        for paragraph in list(holder.iter(legacy.SF_PARAGRAPH)):
            if not notes or paragraph.find(f".//{_sf('footnote-mark')}") is not None:
                notes.append([])
            notes[-1].append(paragraph)
        holder.clear()
    places = list(root.iter(_sf("footnote")))
    for place, words in zip(places, notes, strict=False):
        place.text, opens = _note()
        _xml_group(into, opens, words)
    for words in notes[len(places) :]:
        into.extend(words)


def _legacy_index(*arguments: Any) -> Element:
    """The reader's own, with marks in the text and the groups they name."""
    root = _parse_index(*arguments)
    written = {
        _sf("tab"): lambda: "\t",
        _sf("page-number"): lambda: _mark(field="PAGE"),
        _sf("page-count"): lambda: _mark(field="NUMPAGES"),
    }
    for element in root.iter():
        for words in ("text", "tail"):
            if said := getattr(element, words):
                setattr(element, words, _MARK.sub("\ufffd", said))
        if element.tag in written:
            element.text = written[element.tag]()
        elif element.tag == pages_xml.SF_ANNOTATION_FIELD:
            name = _sfa(element, "ID")
            element.text = _mark(comment=name, on=True) + (element.text or "")
            element.tail = _mark(comment=name, on=False) + (element.tail or "")
    looks = _xml_styles(root, _sf("graphic-style"), _xml_paint)
    for shape in root.iter(_sf("drawable-shape")):
        body = shape.find(f"{_sf('text')}/{_sf('text-storage')}/{_sf('text-body')}")
        if body is not None:
            held = list(body)
            body[:] = []
            _xml_group(body, _mark(opens={"shape": _xml_box(shape, looks)}), held)
    apart = Element(_sf("text-body"))
    _xml_notes(root, apart)
    _xml_headers(root, apart)
    root.append(apart)
    return root


_parse_index = pages_xml.parse_index
_read_storage_runs = archives.iwa_storage_runs
_read_legacy_styles = legacy.legacy_styles
_read_legacy_runs = legacy.legacy_runs
archives.iwa_storage_runs = _iwa_storage_runs  # ty: ignore[invalid-assignment]
pages_iwa.PagesReader = _Reader  # ty: ignore[invalid-assignment]
pages_xml.parse_index = _legacy_index  # ty: ignore[invalid-assignment]
pages_xml.legacy_styles = _legacy_styles  # ty: ignore[invalid-assignment]
pages_xml.legacy_runs = _legacy_runs  # ty: ignore[invalid-assignment]


def _paragraph(paragraph: Paragraph) -> dict[str, Any]:
    listed = paragraph.list_label
    runs: list[Any] = []
    # The comments the words being read are on.
    on: dict[str, None] = {}
    for run in paragraph.runs:
        for piece in filter(None, _MARK.split(run.text)):
            look = run.formatting
            if not _MARK.match(piece):
                if on:
                    look = (look or {}) | {"comments": list(on)}
                runs.append([piece, look, run.hyperlink])
                continue
            says = _marks[ord(piece) - _FIRST_MARK]
            if "comment" not in says:
                runs.append(says | {"look": look})
            elif says["on"]:
                on[says["comment"]] = None
            else:
                on.pop(says["comment"], None)
    return {
        "runs": runs,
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


def _read(given: list[Any], cells: int) -> list[dict[str, Any]]:
    """Blocks as the answer has them, of tables with at most ``cells``."""
    blocks: list[dict[str, Any]] = []
    # The groups the block being read is in, the innermost last.
    within = [blocks]
    for block in given:
        blocks = within[-1]
        if isinstance(block, Paragraph):
            read = _paragraph(block)
            says = read["runs"][0] if len(read["runs"]) == 1 else None
            if isinstance(says, dict) and "table" in says:
                table = says["table"]
                blocks.append(
                    table
                    | {
                        "rows": [
                            [[_read(words, cells), *rest] for words, *rest in row]
                            for row in table["rows"]
                        ]
                    }
                )
            elif not isinstance(says, dict) or not {"opens", _CLOSE} & says.keys():
                blocks.append(read)
            elif _CLOSE in says:
                within.pop()
            else:
                within.append([])
                blocks.append(says["opens"] | {"blocks": within[-1]})
        elif isinstance(block, TableData):
            blocks.append(_table(block, cells))
            cells -= block.num_rows * block.num_cols
        elif isinstance(block, Picture) and block.data is not None:
            blocks.append({"picture": block.name})
    return within[0]


def _blocks(path: str, limit: int, cells: int) -> list[dict[str, Any]]:
    _marks.clear()
    _said.clear()
    _Reader.room = cells
    with zipfile.ZipFile(path) as package:
        index = next(
            (name for name in package.namelist() if name.startswith("index.xml")), None
        )
        content = (
            pages_iwa.read_content(package, package.infolist(), limit, limit, "")
            if index is None
            else pages_xml.read_content(package, index, limit, "")
        )
    blocks = _read([*content.blocks, *content.headers, *content.footnotes], cells)
    if index is not None:
        for comment in content.comments:
            _said.setdefault(comment.anchor, []).append([comment.text, None, None])
    return blocks + [{"comment": name, "said": said} for name, said in _said.items()]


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
