"""A Pages file since 2013, which is Apple's messages."""

from __future__ import annotations

import io
import struct
import zipfile
from pathlib import Path
from typing import Any

import numbers_parser
import pytest
from docling.backend.iwork import archives, pages_iwa
from docling.backend.iwork.archives import IWAObject, safe_fields
from numbers_parser.generated.TSDArchives_pb2 import CommentStorageArchive, GroupArchive
from numbers_parser.generated.TSKArchives_pb2 import AnnotationAuthorArchive
from numbers_parser.generated.TSWPArchives_pb2 import (
    CharacterStyleArchive,
    FootnoteReferenceAttachmentArchive,
    HighlightArchive,
    NumberAttachmentArchive,
    ParagraphStyleArchive,
    ShapeInfoArchive,
    ShapeStyleArchive,
    StorageArchive,
)

from app.core.file_types import FileType
from app.services import pages_worker
from app.services.tenant import document_import


def test_a_run_looks_as_its_paragraphs_style_then_its_own_say() -> None:
    parent = ParagraphStyleArchive()
    says = parent.char_properties
    says.font_name, says.font_size, says.bold = "AvenirNext-DemiBold", 12, False
    says.font_color.model, says.font_color.w = says.font_color.white, 0

    child = ParagraphStyleArchive()
    child.super.parent.identifier = 1
    says = child.char_properties
    says.font_size = 20
    says.font_color.model = says.font_color.cmyk
    says.font_color.c, says.font_color.m = 0, 1
    says.font_color.y, says.font_color.k = 1, 0.5

    own = CharacterStyleArchive()
    says = own.char_properties
    says.bold, says.superscript, says.background_color_null = False, 1, True

    storage = StorageArchive()
    for table, starts in (
        (storage.table_para_style, ((0, 2), (9, 1))),
        (storage.table_char_style, ((4, 3), (6, None))),
    ):
        for at, style in starts:
            entry = table.entries.add(character_index=at)
            if style:
                entry.object.identifier = style

    kinds = (
        (parent, archives.TSWP_PARAGRAPH_STYLE),
        (child, archives.TSWP_PARAGRAPH_STYLE),
        (own, archives.TSWP_CHARACTER_STYLE),
    )
    objects = {
        at: IWAObject(at, kind, style.SerializePartialToString())
        for at, (style, kind) in enumerate(kinds, 1)
    }
    runs = pages_worker._iwa_storage_runs(
        safe_fields(storage.SerializePartialToString()), objects
    )

    base = {"font": "Avenir Next", "bold": True, "size": 12, "color": "#000000"}
    paragraph = base | {"size": 20, "color": "#800000"}
    script = {"bold": False, "super": True, "sub": False, "fill": ""}
    assert runs.characters == [
        (0, paragraph),
        (4, paragraph | script),
        (6, paragraph),
        (9, base),
    ]


def test_text_says_which_comments_it_is_on() -> None:
    """A highlight without one is a color, and says nothing."""
    objects: dict[int, IWAObject] = {}

    def add(kind: int, message: Any) -> int:
        at = len(objects) + 1
        objects[at] = IWAObject(at, kind, message.SerializePartialToString())
        return at

    author = add(archives.TSK_ANNOTATION_AUTHOR, AnnotationAuthorArchive(name="Cy"))

    def comment(words: str, *replies: int) -> int:
        said = CommentStorageArchive(text=words)
        said.author.identifier = author
        said.creation_date.seconds = 60
        for reply in replies:
            said.replies.add(identifier=reply)
        return add(archives.TSD_COMMENT_STORAGE, said)

    def highlight(storage: int) -> int:
        held = HighlightArchive()
        held.commentStorage.identifier = storage
        return add(archives.TSWP_COMMENT_FIELD, held)

    first = highlight(comment("Why?", comment("So")))
    color, second = highlight(comment("")), highlight(comment("Hm"))
    storage = StorageArchive()
    for at, named in ((4, first), (8, None), (20, color), (25, None)):
        entry = storage.table_highlight.entries.add(character_index=at)
        if named:
            entry.object.identifier = named
    over = storage.table_overlapping_highlight.entries.add()
    over.range.location, over.range.length = 6, 4
    over.field.identifier = second

    pages_worker._said.clear()
    runs = pages_worker._iwa_storage_runs(
        safe_fields(storage.SerializePartialToString()), objects
    )

    a, b = str(first), str(second)
    assert runs.characters == [
        (4, {"comments": [a]}),
        (6, {"comments": [a, b]}),
        (8, {"comments": [b]}),
        (10, {}),
    ]
    assert pages_worker._said == {
        a: [["Why?", "Cy", 60], ["So", "Cy", 60]],
        b: [["Hm", "Cy", 60]],
    }


def _field(number: int, value: int | bytes) -> bytes:
    """One field of a message Apple's published definitions leave out."""

    def varint(n: int) -> bytes:
        return bytes([n]) if n < 128 else bytes([n & 127 | 128]) + varint(n >> 7)

    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    return varint(number << 3 | 2) + varint(len(value)) + value


def test_notes_boxes_headers_and_page_numbers_are_where_they_stand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    objects: dict[int, IWAObject] = {}

    def add(kind: int, message: Any) -> bytes:
        """Adds an object, and gives the reference to it."""
        payload = (
            message
            if isinstance(message, bytes)
            else message.SerializePartialToString()
        )
        objects[len(objects) + 1] = IWAObject(len(objects) + 1, kind, payload)
        return _field(1, len(objects))

    def text(words: str, **tables: list[tuple[int, bytes]]) -> bytes:
        storage = StorageArchive(text=[words])
        for table, entries in tables.items():
            for at, reference in entries:
                entry = getattr(storage, table).entries.add(character_index=at)
                entry.object.ParseFromString(reference)
        return add(archives.TSWP_STORAGE_ARCHIVE, storage)

    note = FootnoteReferenceAttachmentArchive()
    note.contained_storage.ParseFromString(text("\ufffc A leaf."))
    page = NumberAttachmentArchive()
    page.super.kind = page.super.kKindPageNumber

    parent, style = ShapeStyleArchive(), ShapeStyleArchive()
    fill = parent.super.shape_properties.fill.color
    fill.model, fill.r = fill.rgb, 1
    style.super.super.parent.ParseFromString(add(2025, parent))
    stroke = style.super.shape_properties.stroke
    stroke.color.model, stroke.width = stroke.color.rgb, 2
    box = ShapeInfoArchive()
    box.owned_storage.ParseFromString(text("Boxed"))
    box.super.style.ParseFromString(add(2025, style))
    box.super.pathsource.scalar_path_source.type = 0
    geometry = box.super.super.geometry
    geometry.size.width, geometry.size.height, geometry.angle = 100, 50, 30

    def both(header: list[bytes], footer: list[bytes]) -> bytes:
        said = [_field(1, each) for each in header] + [_field(2, f) for f in footer]
        return add(pages_iwa.TP_HEADERS_AND_FOOTERS, b"".join(said))

    number = [(0, add(2043, page))]
    master = (
        # Only the first page has its own.
        _field(18, 1)
        + _field(23, both([text("Cover")], []))
        + _field(24, both([text("Unused")], []))
        + _field(
            25, both([text(""), text("Mid")], [text("\ufffc", table_attachment=number)])
        )
    )
    body = text(
        # The file counts an emoji as two, and so a character of its own that
        # looks like a mark.
        "Tea \U0001f375\U000f0000\ufffc is\nhot",
        table_footnote=[(8, add(archives.TSWP_NOTE, note))],
        table_section=[(0, add(pages_iwa.TP_PAGE_MASTER, master))],
    )
    plate = ShapeInfoArchive()
    plate.super.pathsource.scalar_path_source.type = 0
    geometry = plate.super.super.geometry
    geometry.position.x, geometry.position.y = 5, 6
    geometry.size.width, geometry.size.height = 10, 20
    group, outer = GroupArchive(), GroupArchive()
    group.children.add().ParseFromString(add(archives.TSWP_SHAPE_INFO, plate))
    where = group.super.geometry
    where.position.x, where.position.y, where.size.width, where.size.height = 1, 2, 3, 4
    outer.children.add().ParseFromString(add(archives.TSD_GROUP, group))
    # The lowest is first, whatever its number.
    boxed = _field(1, add(archives.TSWP_SHAPE_INFO, box))
    drawables = add(10010, _field(1, add(archives.TSD_GROUP, outer)) + boxed)
    add(pages_iwa.TP_DOCUMENT_ARCHIVE, _field(4, body) + _field(20, drawables))
    monkeypatch.setattr(pages_iwa, "read_objects", lambda *_: objects)
    file = tmp_path / "a.pages"
    with zipfile.ZipFile(file, "w") as package:
        package.writestr("Index/Document.iwa", b"")

    def plain(*runs: object) -> dict[str, object]:
        return {"runs": list(runs), "heading": None, "list": None}

    def part(name: str, pages: str, place: str, *runs: object) -> dict[str, object]:
        blocks = [plain(*runs)]
        return {"part": name, "pages": pages, "place": place, "blocks": blocks}

    [first, *rest] = pages_worker.answer({"path": str(file)}, 10**6, 100)["blocks"]
    noted = first["runs"][1]["note"]
    assert first == plain(
        ["Tea \U0001f375\ufffd", None, None],
        {"note": noted, "look": None},
        [" is", None, None],
    )
    seen = {"width": 10, "height": 20, "angle": 0, "preset": "roundRect"}
    assert rest == [
        plain(["hot", None, None]),
        {
            "group": True,
            "blocks": [
                {"at": [6, 8, 10, 20], "blocks": [{"shape": seen, "blocks": []}]}
            ],
        },
        {
            "shape": {
                "width": 100,
                "height": 50,
                "angle": 30,
                "preset": "roundRect",
                "fill": "#ff0000",
                "outline": "#000000",
                "weight": 2,
            },
            "blocks": [plain(["Boxed", None, None])],
        },
        part("header", "first", "left", ["Cover", None, None]),
        part("header", "default", "center", ["Mid", None, None]),
        part("footer", "default", "left", {"field": "PAGE", "look": None}),
        {"page": {"titlePg": True, "evenAndOddHeaders": False}, "blocks": []},
        {"note": noted, "blocks": [plain(["A leaf.", None, None])]},
    ]


def test_a_tables_cells_keep_their_looks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Numbers keeps a table in the same messages, so one it saved stands in."""
    document = numbers_parser.Document(
        num_rows=4, num_cols=2, num_header_rows=1, num_header_cols=0
    )
    table = document.sheets[0].tables[0]
    yellow = document.add_style(
        bold=True,
        bg_color=numbers_parser.RGB(255, 238, 0),
        font_color=numbers_parser.RGB(255, 0, 0),
        font_name="Calibri",
        alignment=numbers_parser.Alignment("center", "middle"),
    )
    table.write(0, 0, "Item")
    table.write(1, 0, "Tea", style=yellow)
    table.write(1, 1, 3.5)
    table.col_width(0, 150)
    path = tmp_path / "table.numbers"
    document.save(path)
    document = numbers_parser.Document(path)
    model, table = document._model, document.sheets[0].tables[0]
    archive = model.objects[table._table_id]
    merged = archive.merge_owner.formula_store.formulas.add(formula_index=0)
    for col in (0, 1):
        node = merged.formula.AST_node_array.AST_node.add(AST_node_type=36)
        node.AST_column.column, node.AST_column.absolute = col, True
        node.AST_row.row, node.AST_row.absolute = 3, True
    merged.formula.AST_node_array.AST_node.add(AST_node_type=29)
    style = model.objects[archive.table_style.identifier].table_properties
    style.banded_rows = True
    color = style.banded_fill.color
    color.model, color.r, color.g, color.b = color.rgb, 0, 0, 1
    model.save(path, False, None)

    with zipfile.ZipFile(path) as package:
        objects = archives.read_objects(
            package, package.infolist(), 10_000_000, 100_000_000, ""
        )
        reader = pages_worker._Reader(package, objects)
    reader.room = 8
    (info,) = (
        name
        for name, each in objects.items()
        if each.message_type == archives.TST_TABULAR_INFO
    )
    blocks = pages_worker._read(reader._drawable_blocks(info), 8)

    class Worker:
        def ask(self, _: object) -> dict[str, object]:
            return {"blocks": blocks}

    monkeypatch.setattr(document_import, "_the_pages_pool", Worker)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as package:
        package.writestr("Index/Document.iwa", "")
    read = document_import.read_document(FileType.pages, out.getvalue())
    assert '<col style="width: 218.18px" />' in read.xhtml
    assert (
        '<td style="background-color: #ffee00; vertical-align: middle">'
        '<p style="text-align: center"><strong>'
        '<span style="color: #ff0000; font-family: Calibri">Tea</span></strong></p></td>'
    ) in read.xhtml
    # A number is at the right, the second row under the header is striped,
    # and the last is one block.
    assert '<p style="text-align: right"><span' in read.xhtml
    assert read.xhtml.count("background-color: #0000ff") == 2
    assert '<td colspan="2"' in read.xhtml

    with zipfile.ZipFile(path) as package, pytest.raises(pages_worker._TooLarge):
        small = pages_worker._Reader(package, objects)
        small.room = 7
        small._drawable_blocks(info)


def test_an_older_cell_says_its_styles_and_its_text() -> None:
    """The layout of a file saved until 2017, after another cell's bytes."""
    flags = 0x2 | 0x80 | 0x4 | 0x200
    cell = struct.pack("<BBHII4I", 4, 9, 0, flags, 0, 33, 37, 1, 5)
    assert pages_worker._iwa_cell_keys(b"before" + cell, 6) == {
        "cell": 33,
        "text": 37,
        "rich": 5,
    }
