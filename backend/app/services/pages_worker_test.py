"""The looks of a Pages file since 2013, whose styles are Apple's messages."""

from __future__ import annotations

from docling.backend.iwork import archives
from docling.backend.iwork.archives import IWAObject, safe_fields
from numbers_parser.generated.TSWPArchives_pb2 import (
    CharacterStyleArchive,
    ParagraphStyleArchive,
    StorageArchive,
)

from app.services import pages_worker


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
