"""Unit tests for the Lexical editor-state converters."""

import io
import json
import re
import zipfile

from app.core.file_types import FileType
from app.core.palette import PRESET_HEX
from app.schemas.color import theme_hex
from app.schemas.tenant.brand import Theme
from app.services import editor_engine
from app.services.export import lexical
from app.services.export.lexical import (
    blocks_from_editor_state,
    draw_shapes,
    editor_markdown,
    live_refs,
    page_setup,
    render_docx,
    render_markdown,
    style_tables,
    task_embeds,
    write_dates,
)
from app.services.import_engine.confluence_storage import storage_to_lexical
from app.services.tenant.document_import import read_document

GUILD = 7
THEME = Theme.model_validate(
    {
        "name": "Classic",
        "colors": {"primary": "#1f4e79", "secondary": "#7f6000", "accent": "#c55a11"},
        "fonts": {"heading": "Acme Grotesk", "body": "Verdana"},
    }
)


def _text(text, fmt=0):
    return {"type": "text", "text": text, "format": fmt}


def _state(children):
    return {"root": {"type": "root", "children": children}}


FIXTURE = _state(
    [
        {"type": "heading", "tag": "h2", "children": [_text("Overview")]},
        {
            "type": "paragraph",
            "children": [
                _text("plain "),
                _text("bold", 1),
                _text(" italic", 2),
                _text(" code", 16),
                {
                    "type": "link",
                    "url": "https://example.com",
                    "children": [_text("a link")],
                },
                {"type": "mention", "text": "@alice", "mentionName": "alice"},
            ],
        },
        {"type": "quote", "children": [_text("wisdom")]},
        {
            "type": "code",
            "language": "python",
            "children": [_text("x = 1"), {"type": "linebreak"}, _text("y = 2")],
        },
        {
            "type": "list",
            "listType": "check",
            "children": [
                {"type": "listitem", "checked": True, "children": [_text("done")]},
                {
                    "type": "listitem",
                    "checked": False,
                    "children": [
                        _text("todo"),
                        {
                            "type": "list",
                            "listType": "bullet",
                            "children": [
                                {"type": "listitem", "children": [_text("nested")]}
                            ],
                        },
                    ],
                },
            ],
        },
        {"type": "image", "src": f"/uploads/{GUILD}/img-abc.png", "altText": "our pic"},
        {"type": "image", "src": "https://elsewhere.example/x.png", "altText": "ext"},
        {"type": "horizontalrule"},
        {"type": "youtube", "videoID": "dQw4w9WgXcQ"},
        {
            "type": "unknown-future-node",
            "children": [{"type": "paragraph", "children": [_text("still exported")]}],
        },
    ]
)


def test_parser_blocks_and_assets():
    blocks, assets = blocks_from_editor_state(FIXTURE, guild_id=GUILD)
    types = [b["type"] for b in blocks]
    assert types == [
        "heading",
        "paragraph",
        "quote",
        "code",
        "list",
        "image",
        "image",
        "hr",
        "paragraph",  # youtube degrades to a link paragraph
        "paragraph",  # unknown container's child
    ]
    # Same-guild upload collected as an asset; external stays a URL.
    assert assets == [{"key": "img-abc.png", "name": "img-abc.png"}]
    assert blocks[5]["asset"] == "img-abc.png"
    assert blocks[6]["asset"] is None
    assert blocks[6]["url"] == "https://elsewhere.example/x.png"
    # Format bitmask decoded; mention degraded to its text.
    para = blocks[1]["runs"]
    assert {"text": "bold", "bold": True} in para
    assert {"text": " code", "code": True} in para
    assert {"text": "a link", "link": "https://example.com"} in para
    assert {"text": "@alice"} in para
    # Code block joins its lines.
    assert blocks[3]["text"] == "x = 1\ny = 2"
    # Checklist with nesting.
    items = blocks[4]["items"]
    assert items[0]["checked"] is True
    assert items[1]["children"][0]["items"][0]["runs"] == [{"text": "nested"}]


def test_nested_list_belongs_to_the_item_above_it():
    """Lexical keeps a nested list in a marker-less item of its own; it
    exports under the item before it, not as an empty item."""
    nested = {
        "type": "list",
        "listType": "bullet",
        "children": [{"type": "listitem", "children": [_text("inner")]}],
    }
    state = _state(
        [
            {
                "type": "list",
                "listType": "bullet",
                "children": [
                    {"type": "listitem", "children": [_text("outer")]},
                    {"type": "listitem", "children": [nested]},
                    {"type": "listitem", "children": [_text("next")]},
                ],
            }
        ]
    )
    [block], _ = blocks_from_editor_state(state, guild_id=GUILD)
    outer, following = block["items"]
    assert outer["runs"] == [{"text": "outer"}]
    assert outer["children"][0]["items"][0]["runs"] == [{"text": "inner"}]
    assert following["runs"] == [{"text": "next"}]


def test_widget_picture_fills_the_text_width():
    """In Word too, where one taller than the page goes on over the next, a
    page's height at a time, cropped to each part."""
    import docx
    from docx.oxml.ns import qn
    from PIL import Image

    widget = {"type": "widget", "widget": {"id": "w1", "title": "Summary"}}
    [block], assets = blocks_from_editor_state(
        _state([widget]),
        guild_id=GUILD,
        pictures={"w1": f"/uploads/{GUILD}/widget.png"},
    )
    assert {
        "type": "image",
        "asset": "widget.png",
        "alt": "Summary",
        "fill": True,
        "frame": None,
    }.items() <= block.items()
    assert assets == [{"key": "widget.png", "name": "widget.png"}]
    picture = io.BytesIO()
    Image.new("RGB", (100, 500)).save(picture, format="PNG")
    out = render_docx(
        {"title": "", "blocks": [block], "assets": assets},
        lambda key: picture.getvalue(),
    )
    document = docx.Document(io.BytesIO(out))
    # 100 by 500 px across python-docx's 6 inches is 30 inches tall, on pages
    # 9 inches tall.
    inch = 914_400
    assert [(s.width, s.height) for s in document.inline_shapes] == [
        (6 * inch, 9 * inch),
        (6 * inch, 9 * inch),
        (6 * inch, 9 * inch),
        (6 * inch, 3 * inch),
    ]
    assert [
        (crop.get("t"), crop.get("b"))
        for crop in document.element.body.iter(qn("a:srcRect"))
    ] == [("0", "70000"), ("30000", "40000"), ("60000", "10000"), ("90000", "0")]


def test_markdown_zips_when_assets_present():
    blocks, assets = blocks_from_editor_state(FIXTURE, guild_id=GUILD)
    data = {"title": "Notes", "stem": "notes", "blocks": blocks, "assets": assets}
    content, content_type, filename = render_markdown(
        data, lambda key: b"png-bytes-" + key.encode()
    )
    assert content_type == "application/zip"
    assert filename == "notes.zip"
    archive = zipfile.ZipFile(io.BytesIO(content))
    assert set(archive.namelist()) == {"notes.md", "assets/img-abc.png"}
    assert archive.read("assets/img-abc.png") == b"png-bytes-img-abc.png"
    md = archive.read("notes.md").decode("utf-8")
    assert "# Notes" in md
    assert "### Overview" in md  # content h2 shifted below the title
    assert "**bold**" in md and "` code`" in md
    assert "[a link](<https://example.com>)" in md
    assert "> wisdom" in md
    assert "```python" in md
    assert "- [x] done" in md and "- [ ] todo" in md
    assert "  - nested" in md
    assert "![our pic](assets/img-abc.png)" in md
    assert "![ext](<https://elsewhere.example/x.png>)" in md
    assert "https://www.youtube.com/watch?v=dQw4w9WgXcQ" in md
    assert "still exported" in md


def test_markdown_table_escapes_pipes():
    state = _state(
        [
            {
                "type": "table",
                "children": [
                    {
                        "type": "tablerow",
                        "children": [
                            {
                                "type": "tablecell",
                                "children": [
                                    {
                                        "type": "paragraph",
                                        "children": [_text("a | b")],
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    )
    blocks, assets = blocks_from_editor_state(state, guild_id=GUILD)
    content, _, _ = render_markdown(
        {"title": "", "blocks": blocks, "assets": assets}, lambda key: b""
    )
    md = content.decode("utf-8")
    assert "| a \\| b |" in md  # a raw pipe would split the column


def test_asset_names_deduped_on_sanitize_collision():
    """Two distinct storage keys can sanitize to one archive name — each must
    keep its own entry or one image silently replaces the other."""
    state = _state(
        [
            {"type": "image", "src": f"/uploads/{GUILD}/a img.png", "altText": "one"},
            {"type": "image", "src": f"/uploads/{GUILD}/a_img.png", "altText": "two"},
        ]
    )
    blocks, assets = blocks_from_editor_state(state, guild_id=GUILD)
    names = [a["name"] for a in assets]
    assert len(assets) == 2
    assert len(set(names)) == 2  # unique archive names
    # Blocks reference their own (deduped) names.
    assert {b["asset"] for b in blocks} == set(names)
    content, _content_type, _ = render_markdown(
        {"title": "", "stem": "d", "blocks": blocks, "assets": assets},
        lambda key: key.encode(),
    )
    archive = zipfile.ZipFile(io.BytesIO(content))
    stored = {n: archive.read(n) for n in archive.namelist() if n.startswith("assets/")}
    assert len(stored) == 2
    assert set(stored.values()) == {b"a img.png", b"a_img.png"}  # both survive


def test_markdown_zip_survives_missing_asset():
    """An image gone from storage skips its archive entry; the export (and
    the other assets) still ship."""
    state = _state(
        [
            {"type": "image", "src": f"/uploads/{GUILD}/gone.png", "altText": "gone"},
            {"type": "image", "src": f"/uploads/{GUILD}/here.png", "altText": "here"},
        ]
    )
    blocks, assets = blocks_from_editor_state(state, guild_id=GUILD)

    def read(key: str) -> bytes:
        if key == "gone.png":
            raise FileNotFoundError(key)
        return b"bytes"

    content, content_type, _ = render_markdown(
        {"title": "", "stem": "d", "blocks": blocks, "assets": assets}, read
    )
    assert content_type == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(content))
    assert "assets/here.png" in archive.namelist()
    assert "assets/gone.png" not in archive.namelist()


def test_markdown_inline_code_with_backticks():
    state = _state(
        [
            {
                "type": "paragraph",
                "children": [_text("use `backticks` here", 16)],  # code format
            }
        ]
    )
    blocks, assets = blocks_from_editor_state(state, guild_id=GUILD)
    content, _, _ = render_markdown(
        {"title": "", "blocks": blocks, "assets": assets}, lambda key: b""
    )
    # Double-backtick spaced form keeps the inner backticks literal.
    assert "`` use `backticks` here ``" in content.decode("utf-8")


def test_markdown_plain_without_assets():
    state = _state([{"type": "paragraph", "children": [_text("hello")]}])
    blocks, assets = blocks_from_editor_state(state, guild_id=GUILD)
    content, content_type, filename = render_markdown(
        {"title": "T", "stem": "t", "blocks": blocks, "assets": assets},
        lambda key: b"",
    )
    assert content_type.startswith("text/markdown")
    assert filename is None
    assert "hello" in content.decode("utf-8")


def test_docx_renders_and_embeds_image():
    import struct
    import zlib

    def make_png():
        def chunk(tag, data):
            c = tag + data
            return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c))

        ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
            + chunk(b"IEND", b"")
        )

    import docx

    blocks, assets = blocks_from_editor_state(FIXTURE, guild_id=GUILD)
    data = {"title": "Notes", "stem": "notes", "blocks": blocks, "assets": assets}
    content = render_docx(data, lambda key: make_png())
    assert content.startswith(b"PK")
    document = docx.Document(io.BytesIO(content))
    texts = [p.text for p in document.paragraphs]
    assert "Notes" in texts  # title
    assert any("wisdom" in t for t in texts)
    assert any("still exported" in t for t in texts)
    assert any("☑ done" in t for t in texts)
    assert len(document.inline_shapes) == 1  # the embedded upload image


def test_a_pictures_caption_is_under_it_where_it_shows_one():
    caption = _state([{"type": "paragraph", "children": [_text("The hall")]}])
    image = {
        "type": "image",
        "src": f"/uploads/{GUILD}/hall.png",
        "altText": "",
        "caption": {"editorState": caption},
        "showCaption": True,
    }
    words = {"text": "The hall", "italic": True}

    def exported(node: dict) -> list[dict]:
        paragraph = {"type": "paragraph", "format": "center", "children": [node]}
        return blocks_from_editor_state(_state([paragraph]), guild_id=GUILD)[0]

    picture, under = exported(image)[:2]
    assert picture["type"] == "image"
    assert under == {"type": "paragraph", "runs": [words], "align": "center"}
    assert words not in [
        run
        for b in exported({**image, "showCaption": False})
        for run in b.get("runs", [])
    ]

    cell = {
        "type": "tablecell",
        "children": [{"type": "paragraph", "children": [image]}],
    }
    table = {"type": "table", "children": [{"type": "tablerow", "children": [cell]}]}
    (block,) = blocks_from_editor_state(_state([table]), guild_id=GUILD)[0]
    assert block["rows"][0][0][1:] == [{"text": "\n"}, words]


def test_image_resize_carried_and_honored_in_docx():
    """The editor's resize (width px on the node) must survive into the
    block and set the DOCX picture width — not the fixed 6-inch default."""
    import struct
    import zlib

    import docx
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt

    def make_png():
        def chunk(tag, data):
            c = tag + data
            return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c))

        ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
            + chunk(b"IEND", b"")
        )

    state = _state(
        [
            {
                "type": "image",
                "src": f"/uploads/{GUILD}/pic.png",
                "altText": "sized",
                "width": 192,  # 2 inches at 96 dpi
                "height": 120,
                "$": {
                    "outline": "#ff0000",
                    "dash": "dot",
                    "rotation": 90,
                    "flipHorizontal": True,
                    "fillOpacity": 0.25,
                    "shadow": True,
                },
            },
            {
                "type": "image",
                "src": f"/uploads/{GUILD}/pic.png",
                "altText": "untouched",
                "width": "inherit",  # editor default: no resize stored
                "height": 900,  # stored alone, as an imported page's may be
            },
            {
                "type": "image",
                "src": f"/uploads/{GUILD}/pic.png",
                "altText": "stretched",
                "width": 192,
                "height": 48,
                "$": {"lockAspect": False},
            },
        ]
    )
    blocks, assets = blocks_from_editor_state(state, guild_id=GUILD)
    assert blocks[0]["width"] == 192  # width wins; stale height not carried
    assert "height" not in blocks[0]
    # "inherit" and a lone height ignored, as the editor ignores them.
    assert blocks[1].keys().isdisjoint({"width", "height"})
    # Unlocked, it keeps both sides it was given.
    assert (blocks[2]["width"], blocks[2]["height"]) == (192, 48)

    content = render_docx(
        {"title": "", "blocks": blocks, "assets": assets}, lambda key: make_png()
    )
    document = docx.Document(io.BytesIO(content))
    shapes = document.inline_shapes
    assert len(shapes) == 3
    # Resized: the editor's pixels at the scale of Word's 11pt text (16px).
    assert (shapes[0].width, shapes[0].height) == (Pt(192 * 11 / 16),) * 2
    assert shapes[1].width == Inches(6 * 0.8)  # untouched: 80% of the text width
    assert (shapes[2].width, shapes[2].height) == (Pt(192 * 11 / 16), Pt(48 * 11 / 16))

    # Formatted as the page draws it: named, turned, flipped, bordered,
    # see-through and shadowed; the untouched one is none of these.
    sized, untouched, _stretched = (shape._inline for shape in shapes)
    assert sized.docPr.get("descr") == "sized"
    assert sized.find(f".//{qn('a:xfrm')}").attrib == {"rot": "5400000", "flipH": "1"}
    (line,) = sized.iter(qn("a:ln"))
    assert line.find(qn("a:prstDash")).get("val") == "dot"
    assert next(sized.iter(qn("a:alphaModFix"))).get("amt") == "25000"
    assert next(sized.iter(qn("a:outerShdw"))) is not None
    for tag in ("a:ln", "a:alphaModFix", "a:outerShdw"):
        assert next(untouched.iter(qn(tag)), None) is None
    assert untouched.find(f".//{qn('a:xfrm')}").attrib == {}


def test_a_list_in_a_table_cell_keeps_a_line_for_each_item():
    import docx

    def items(*each, kind="bullet", **more):
        return {"type": "list", "listType": kind, "children": list(each), **more}

    def item(*children, **more):
        return {"type": "listitem", "children": list(children), **more}

    cell = {
        "type": "tablecell",
        "children": [
            items(
                item(_text("open"), checked=False),
                item(_text("done"), checked=True),
                item(items(item(_text("inner")))),
                kind="check",
            ),
            items(item(_text("third")), item(_text("fourth")), kind="number", start=3),
        ],
    }
    state = _state(
        [{"type": "table", "children": [{"type": "tablerow", "children": [cell]}]}]
    )
    (table,), assets = blocks_from_editor_state(state, guild_id=GUILD)
    lines = ["☐ open", "☑ done", "• inner", "3. third", "4. fourth"]

    runs = table["rows"][0][0]
    assert [run["checked"] for run in runs if "checked" in run] == [False, True]
    assert "".join(run["text"] for run in runs).split("\n") == lines
    owns = table["cell_paragraphs"][0][0]
    lefts = [own.get("spacing", {}).get("left") for own in owns]
    assert lefts == [None, None, 32, None, None]

    content = render_docx({"title": "", "blocks": [table], "assets": assets}, bytes)
    written = docx.Document(io.BytesIO(content)).tables[0].cell(0, 0)
    assert [paragraph.text for paragraph in written.paragraphs] == lines


def test_a_picture_in_a_table_cell_stays_in_the_cell():
    """Kept among the cell's runs, its file among the assets, a picture is
    drawn in its cell: in Word no wider than the cell holds, stretched as it
    was unlocked and formatted as the page draws it."""
    import docx
    import pytest
    from docx.oxml.ns import qn
    from docx.shared import Pt
    from PIL import Image

    picture = {
        "type": "image",
        "src": f"/uploads/{GUILD}/pic.png",
        "altText": "cell",
        "width": 192,
        "height": 48,
        "$": {"lockAspect": False, "rotation": 90, "outline": "#ff0000"},
    }
    words = [_text("before "), picture, _text(" after")]
    cell = {"type": "tablecell", "children": [{"type": "paragraph", "children": words}]}
    state = _state(
        [
            {
                "type": "table",
                "colWidths": [100, 300],
                "children": [_row(cell, _cell(""))],
            }
        ]
    )

    (table,), assets = blocks_from_editor_state(state, guild_id=GUILD)
    runs = table["rows"][0][0]
    assert [run.get("text") for run in runs] == ["before ", None, " after"]
    assert runs[1]["picture"]["asset"] == "pic.png"
    assert assets == [{"key": "pic.png", "name": "pic.png"}]
    assert "| before ![cell](</uploads/7/pic.png>) after |" in editor_markdown(state)

    png = io.BytesIO()
    Image.new("RGB", (4, 1), "red").save(png, format="PNG")
    content = render_docx(
        {"title": "", "blocks": [table], "assets": assets}, lambda key: png.getvalue()
    )
    document = docx.Document(io.BytesIO(content))
    (shape,) = document.inline_shapes
    (inline,) = document.tables[0].cell(0, 0)._tc.iter(qn("wp:inline"))
    assert inline is shape._inline
    # The 100px column at Word's 11pt a 16px, inside its 5.4pt a side.
    assert shape.width == pytest.approx(Pt(100 * 11 / 16 - 10.8), abs=1)
    assert shape.height == pytest.approx(shape.width / 4, abs=1)
    assert inline.find(f".//{qn('a:xfrm')}").get("rot") == "5400000"
    assert next(inline.iter(qn("a:ln")), None) is not None


def test_docx_degrades_unreadable_image_to_alt_text():
    state = _state(
        [{"type": "image", "src": f"/uploads/{GUILD}/bad.png", "altText": "broken"}]
    )
    import docx

    blocks, assets = blocks_from_editor_state(state, guild_id=GUILD)
    content = render_docx(
        {"title": "", "blocks": blocks, "assets": assets},
        lambda key: b"not-an-image",
    )
    document = docx.Document(io.BytesIO(content))
    assert any("broken" in p.text for p in document.paragraphs)


def _cell(text, colspan=1, rowspan=1, header=0):
    return {
        "type": "tablecell",
        "colSpan": colspan,
        "rowSpan": rowspan,
        "headerState": header,
        "children": [{"type": "paragraph", "children": [_text(text)]}],
    }


def _row(*cells):
    return {"type": "tablerow", "children": list(cells)}


MERGED = _state(
    [
        {
            "type": "table",
            "children": [
                _row(_cell("Name", header=1), _cell("Detail", colspan=2, header=1)),
                _row(_cell("Tall", rowspan=2), _cell("a"), _cell("b")),
                _row(_cell("c"), _cell("d")),
            ],
        }
    ]
)


def test_a_table_with_merged_cells_carries_its_spans_and_grid():
    (table,) = blocks_from_editor_state(MERGED, guild_id=GUILD)[0]
    assert table["width"] == 3
    assert table["spans"] == [
        [[1, 1], [2, 1]],
        [[1, 2], [1, 1], [1, 1]],
        [[1, 1], [1, 1]],
    ]


def test_a_table_without_merges_is_unchanged():
    plain = _state([{"type": "table", "children": [_row(_cell("a"), _cell("b"))]}])
    (table,) = blocks_from_editor_state(plain, guild_id=GUILD)[0]
    assert "spans" not in table and "width" not in table


EDGE = {"style": "dashed", "color": "#ff0000"}
NO_LINE = {"style": "none", "color": "#000000"}

FORMATTED = _state(
    [
        {
            "type": "table",
            "colWidths": [120, 80],
            "children": [
                _row(_cell("Name", header=3), _cell("Amount", header=1)),
                _row(
                    {
                        **_cell("Tea"),
                        "backgroundColor": "rgb(255, 247, 204)",
                        "verticalAlign": "middle",
                        "$": {
                            "bold": True,
                            "color": "#123456",
                            "align": "center",
                            "fontSize": 18,
                            "border": {
                                "top": EDGE,
                                "right": NO_LINE,
                                "left": {"style": "x"},
                            },
                            "fill": "#000000",
                        },
                    },
                    {**_cell("3"), "$": {"fontFamily": 'Bad"Name', "italic": "yes"}},
                ),
            ],
        }
    ]
)


def test_a_cell_in_preset_colors_exports_them_as_they_look_on_white():
    cell = {
        **_cell("Tea"),
        "backgroundColor": "#0000ff80",
        "$": {"color": "red", "border": {"top": {"style": "thin", "color": "blue"}}},
    }
    state = _state([{"type": "table", "children": [_row(cell)]}])
    (table,) = blocks_from_editor_state(state, guild_id=GUILD)[0]
    assert table["styles"] == [
        [
            {
                "color": PRESET_HEX["red"],
                "fill": "#7f7fff",
                "border": {"top": {"style": "thin", "color": PRESET_HEX["blue"]}},
            }
        ]
    ]


def test_a_formatted_table_carries_its_format_header_and_widths():
    (table,) = blocks_from_editor_state(FORMATTED, guild_id=GUILD)[0]
    header = {"bold": True, "fill": "#f2f3f5"}
    assert table["styles"] == [
        [header, header],
        [
            {
                "bold": True,
                "color": "#123456",
                "fill": "#fff7cc",
                "align": "center",
                "valign": "middle",
                "fontSize": 18,
                "border": {"top": EDGE, "right": NO_LINE},
            },
            {},
        ],
    ]
    assert table["header_rows"] == 1
    assert table["col_widths"] == [120, 80]
    # A header row whose cell reaches below it is no header at the top; widths
    # that do not fit the grid are left out.
    tall = _state(
        [
            {
                "type": "table",
                "colWidths": [100],
                "children": [
                    _row(_cell("a", rowspan=2, header=1), _cell("b", header=1)),
                    _row(_cell("c")),
                ],
            }
        ]
    )
    (table,) = blocks_from_editor_state(tall, guild_id=GUILD)[0]
    assert "header_rows" not in table and "col_widths" not in table


def test_markdown_takes_its_header_row_from_the_table():
    def lines(state: dict) -> list[str]:
        blocks = blocks_from_editor_state(state, guild_id=GUILD)[0]
        content = render_markdown({"title": "", "blocks": blocks}, lambda key: b"")[0]
        return content.decode().strip().splitlines()

    # A column whose cells below the header are aligned alike keeps it, by
    # the paragraphs that hold words: one left empty under them is no say.
    assert lines(FORMATTED) == ["| Name | Amount |", "| :---: | --- |", "| Tea | 3 |"]
    right = {"type": "paragraph", "format": "right", "children": [_text("4")]}
    trailing = {**_cell(""), "children": [right, {"type": "paragraph", "children": []}]}
    ragged = _state([{"type": "table", "children": [_row(trailing), _row(_cell("5"))]}])
    assert lines(ragged)[1] == "| --- |"
    ragged["root"]["children"][0]["children"][1] = _row(
        {**_cell(""), "children": [right]}
    )
    assert lines(ragged)[1] == "| ---: |"
    plain = _state(
        [
            {
                "type": "table",
                "children": [_row(_cell("a"), _cell("b")), _row(_cell("c"))],
            }
        ]
    )
    assert lines(plain) == ["|  |  |", "| --- | --- |", "| a | b |", "| c |  |"]


def test_a_formatted_table_reaches_word():
    import docx
    from docx.enum.table import WD_ALIGN_VERTICAL
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    out = render_docx(
        {"title": "", "blocks": blocks_from_editor_state(FORMATTED, guild_id=GUILD)[0]},
        lambda key: b"",
    )
    table = docx.Document(io.BytesIO(out)).tables[0]
    assert table.rows[0]._tr.trPr.find(qn("w:tblHeader")) is not None
    assert table.rows[0].cells[0].paragraphs[0].runs[0].bold
    cell = table.cell(1, 0)
    run = cell.paragraphs[0].runs[0]
    # 18px at Word's 16px-to-11pt, in its whole half-points.
    assert (run.bold, str(run.font.color.rgb), run.font.size.pt) == (
        True,
        "123456",
        12.0,
    )
    assert cell.paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert cell.vertical_alignment == WD_ALIGN_VERTICAL.CENTER
    tc_pr = cell._tc.tcPr
    assert tc_pr.find(qn("w:shd")).get(qn("w:fill")) == "fff7cc"
    top, right = tc_pr.find(qn("w:tcBorders"))
    assert (top.get(qn("w:val")), top.get(qn("w:color"))) == ("dashed", "ff0000")
    # A line taken off, which Table Grid would otherwise draw.
    assert (right.tag, right.get(qn("w:val"))) == (qn("w:right"), "nil")
    assert [round(column.width.pt) for column in table.columns] == [82, 55]
    assert table.cell(1, 1).paragraphs[0].runs[0].font.name is None


def _styled_blocks(state: dict) -> list[dict]:
    blocks = blocks_from_editor_state(state, guild_id=GUILD)[0]
    style_tables(blocks)
    return blocks


def _styled(**state) -> dict:
    """A table of a header, two rows and a cell of its own fill, in a style."""
    own = {**_cell("own"), "backgroundColor": "#ff0000"}
    return _state(
        [
            {
                "type": "table",
                "$": {"tableStyle": "header-gray", "rowStripes": True, **state},
                "children": [
                    _row(_cell("a", header=1), _cell("b", header=1)),
                    _row(_cell("c"), _cell("d")),
                    _row(_cell("e"), own),
                ],
            }
        ]
    )


def test_a_table_style_draws_under_each_cells_own_format():
    (table,) = _styled_blocks(_styled())

    header, stripe, plain = table["styles"]
    assert header[0]["bold"] and header[0]["color"] == "#ffffff"
    assert stripe[0]["fill"] == stripe[1]["fill"] != header[0]["fill"]
    assert "fill" not in plain[0]
    assert plain[1]["fill"] == "#ff0000"
    assert plain[1]["border"] == plain[0]["border"] | plain[1]["border"]


def test_a_table_keeps_its_cells_own_format_when_the_editor_gives_no_answer(
    monkeypatch,
):
    def refused(request):
        raise editor_engine.EditorError("the editor ran out of memory")

    monkeypatch.setattr(editor_engine, "_answer", refused)
    (table,) = _styled_blocks(_styled())

    assert table["styles"] == table["own_styles"]
    assert table["styles"][2][1]["fill"] == "#ff0000"


def test_a_cells_own_format_is_over_its_table_style_in_word():
    """One side of its own leaves the style's others; a white fill in the dark
    header has dark text; and bold turned off is off."""
    import docx

    state = _styled()
    header, body, _ = state["root"]["children"][0]["children"]
    header["children"][0] |= {"backgroundColor": "#ffffff", "$": {"bold": False}}
    red = {"style": "thin", "color": "#ff0000"}
    body["children"][0]["$"] = {"border": {"top": red}}
    blocks = _styled_blocks(state)

    (table,) = blocks
    (white, _), (lined, _), _ = table["styles"]
    assert (white["color"], white["bold"]) == ("#000000", False)
    assert lined["border"]["top"] == red
    assert lined["border"]["left"] == lined["border"]["bottom"] != red
    out = render_docx({"title": "", "blocks": blocks}, lambda key: b"")
    (drawn,) = docx.Document(io.BytesIO(out)).tables
    run = drawn.cell(0, 0).paragraphs[0].runs[0]
    assert run.bold is False and str(run.font.color.rgb) == "000000"


def test_a_table_style_is_words_own():
    import docx
    from docx.oxml.ns import qn

    state = _styled(totalRow=True)
    state["root"]["children"] *= 2
    out = render_docx({"title": "", "blocks": _styled_blocks(state)}, lambda key: b"")
    document = docx.Document(io.BytesIO(out))
    table, again = document.tables
    assert table.style.name == again.style.name == "Header gray"
    uses = table._tbl.tblPr.find(qn("w:tblLook"))
    assert {
        name: uses.get(qn(f"w:{name}"))
        for name in ("firstRow", "lastRow", "firstColumn", "noHBand", "noVBand")
    } == {
        "firstRow": "1",
        "lastRow": "1",
        "firstColumn": "0",
        "noHBand": "0",
        "noVBand": "1",
    }
    # Only a cell's own format is on the cell.
    assert table.cell(1, 0)._tc.tcPr.find(qn("w:shd")) is None
    assert table.cell(2, 1)._tc.tcPr.find(qn("w:shd")).get(qn("w:fill")) == "ff0000"
    parts = {
        part.get(qn("w:type")): part
        for part in table.style.element.findall(qn("w:tblStylePr"))
    }
    shading = parts["firstRow"].find(f"{qn('w:tcPr')}/{qn('w:shd')}")
    assert shading.get(qn("w:fill")) == "595959"
    assert parts["firstRow"].find(f"{qn('w:rPr')}/{qn('w:color')}") is not None


def test_text_set_in_a_colour_or_size_wins_over_its_cell_in_word():
    import docx

    red = {**_text("red"), "style": "color: rgb(255, 0, 0); font-size: 12pt"}
    cell = {**_cell(""), "$": {"color": "#0000ff", "fontSize": 18}}
    cell["children"] = [{"type": "paragraph", "children": [red, _text(" blue")]}]
    state = _state([{"type": "table", "children": [_row(cell)]}])
    out = render_docx(
        {"title": "", "blocks": blocks_from_editor_state(state, guild_id=GUILD)[0]},
        lambda key: b"",
    )
    runs = docx.Document(io.BytesIO(out)).tables[0].cell(0, 0).paragraphs[0].runs
    assert [(str(r.font.color.rgb), r.font.size.pt) for r in runs] == [
        ("FF0000", 11.0),
        ("0000FF", 12.0),
    ]


def test_merged_cells_export_as_multimarkdown():
    content, _ctype, _name = render_markdown(
        {"title": "", "blocks": blocks_from_editor_state(MERGED, guild_id=GUILD)[0]},
        lambda key: b"",
    )
    lines = content.decode().strip().splitlines()
    assert lines == [
        "| Name | Detail ||",
        "| --- | --- | --- |",
        "| Tall | a | b |",
        "| ^^ | c | d |",
    ]


def test_merged_cells_are_merged_in_word():
    import docx

    out = render_docx(
        {"title": "", "blocks": blocks_from_editor_state(MERGED, guild_id=GUILD)[0]},
        lambda key: b"",
    )
    table = docx.Document(io.BytesIO(out)).tables[0]
    # The merged header cell is one cell reached from both of its columns.
    assert table.cell(0, 1)._tc is table.cell(0, 2)._tc
    assert table.cell(1, 0)._tc is table.cell(2, 0)._tc
    assert table.cell(2, 1).text == "c"


def test_a_chosen_font_reaches_word():
    import docx

    serif = {**_text("Serif"), "style": 'font-family: "Times New Roman", Tinos, serif;'}
    # A theme font by its role: the document's theme's.
    heading = {**_text("Heading"), "style": "font-family: var(--brand-heading);"}
    body = {**_text("Body"), "style": "font-family: var(--brand-body);"}
    state = _state(
        [{"type": "paragraph", "children": [serif, _text(" plain"), heading, body]}]
    )
    blocks = blocks_from_editor_state(state, guild_id=GUILD, theme=THEME)[0]
    out = render_docx({"title": "", "blocks": blocks}, lambda key: b"")
    runs = {
        run.text: run.font.name
        for paragraph in docx.Document(io.BytesIO(out)).paragraphs
        for run in paragraph.runs
    }
    assert runs["Serif"] == "Times New Roman"
    assert runs[" plain"] is None
    assert runs["Heading"] == "Acme Grotesk"
    assert runs["Body"] == "Verdana"


def test_subscript_and_superscript_reach_word_and_a_markdown_file():
    """Lexical's format bits for them, which reach a Word heading as they do a
    paragraph; a Markdown file writes HTML's tags, and the words given to a
    reader of their own stay plain."""
    import docx

    words = [_text("H"), _text("2", 32), _text("O, x"), _text("2", 64)]
    state = _state(
        [
            {"type": "heading", "tag": "h2", "children": words},
            {"type": "paragraph", "children": words},
        ]
    )
    blocks = blocks_from_editor_state(state, guild_id=GUILD)[0]
    assert blocks[1]["runs"][1] == {"text": "2", "subscript": True}
    assert blocks[1]["runs"][3] == {"text": "2", "superscript": True}
    out = render_docx({"title": "", "blocks": blocks}, lambda key: b"")
    for paragraph in docx.Document(io.BytesIO(out)).paragraphs:
        assert [(r.font.subscript, r.font.superscript) for r in paragraph.runs] == [
            (None, None),
            (True, False),
            (None, None),
            (False, True),
        ]
    content, _, _ = render_markdown({"title": "", "blocks": blocks}, lambda key: b"")
    marked = "H<sub>2</sub>O, x<sup>2</sup>"
    assert content.decode().strip() == f"### {marked}\n\n{marked}"
    assert editor_markdown(state) == "### H2O, x2\n\nH2O, x2"


def test_a_paragraphs_spacing_indents_and_alignment_reach_word():
    """A paragraph's line spacing, space before and after and indents, kept as
    node state, reach Word as a multiple and in points, and its alignment as
    Word's; a value no page could hold is left out, and the paragraph keeps
    its style's. A step of the editor's own indent adds to a paragraph's left
    one; a list item's is on top of its list's."""
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    spaced = {"lineSpacing": 1.5, "spaceBefore": 16, "spaceAfter": 0}
    state = _state(
        [
            {
                "type": "paragraph",
                "children": [_text("Spaced")],
                "$": spaced,
                "format": "center",
            },
            {
                "type": "heading",
                "tag": "h2",
                "children": [_text("Heading")],
                "$": {"spaceAfter": 32, "indentLeft": 16, "indentRight": 32},
                "indent": 2,
                "format": "justify",
            },
            {
                "type": "list",
                "listType": "bullet",
                "children": [
                    {
                        "type": "listitem",
                        "children": [_text("Item")],
                        "$": {"lineSpacing": 2, "indentLeft": 16},
                        "indent": 1,
                    }
                ],
            },
            {
                "type": "paragraph",
                "children": [_text("Odd")],
                "$": {
                    "lineSpacing": "2",
                    "spaceBefore": -4,
                    "spaceAfter": True,
                    "indentLeft": 1001,
                    "indentRight": "8",
                },
                "indent": -1,
                "format": "middle",
            },
            {
                "type": "paragraph",
                "children": [
                    _text("Above"),
                    {"type": "image", "src": f"/uploads/{GUILD}/split.png"},
                    _text("Below"),
                ],
                "$": spaced,
                "format": "right",
            },
            {
                "type": "table",
                "children": [
                    {
                        "type": "tablerow",
                        "children": [
                            {
                                "type": "tablecell",
                                "children": [
                                    {"type": "paragraph", "children": []},
                                    {"type": "paragraph", "children": [_text("One")]},
                                    {
                                        "type": "paragraph",
                                        "children": [_text("Two")],
                                        "$": {"spaceBefore": 8},
                                        "format": "end",
                                    },
                                ],
                            }
                        ],
                    }
                ],
            },
        ]
    )
    blocks = blocks_from_editor_state(state, guild_id=GUILD)[0]
    assert blocks[0]["spacing"] == {"line": 1.5, "before": 16, "after": 0}
    assert blocks[0]["align"] == "center"
    assert blocks[1]["spacing"] == {"after": 32, "left": 96, "right": 32}
    assert blocks[2]["items"][0]["spacing"] == {"line": 2, "left": 16}
    assert "spacing" not in blocks[3] and "align" not in blocks[3]
    # An image splits a paragraph: each piece keeps its line spacing and its
    # alignment, the first its space before and the last its space after.
    above, _, below = blocks[4:7]
    assert above["spacing"] == {"line": 1.5, "before": 16}
    assert below["spacing"] == {"line": 1.5, "after": 0}
    assert above["align"] == below["align"] == "right"
    # A table cell's paragraphs keep theirs, the empty one before its words
    # part of its first.
    table = blocks[7]
    assert table["cell_paragraphs"] == [
        [[{}, {"spacing": {"before": 8}, "align": "right"}]]
    ]
    assert [r["text"] for r in table["rows"][0][0]] == ["One", "\n", "Two"]

    out = render_docx({"title": "", "blocks": blocks}, lambda key: b"")
    document = docx.Document(io.BytesIO(out))
    formats = {
        paragraph.text: paragraph.paragraph_format
        for paragraph in document.paragraphs + document.tables[0].cell(0, 0).paragraphs
    }
    assert formats["One"].space_before is None
    assert formats["Two"].space_before.pt == 5.5
    assert formats["Spaced"].line_spacing == 1.5
    assert formats["Spaced"].space_before.pt == 11
    assert formats["Spaced"].space_after.pt == 0
    assert formats["Heading"].space_after.pt == 22
    assert formats["Heading"].left_indent.pt == 66
    assert formats["Heading"].right_indent.pt == 22
    assert formats["Item"].line_spacing == 2
    # A quarter inch is the list's own.
    assert formats["Item"].left_indent.pt == 18 + 11
    assert formats["Odd"].line_spacing is None
    assert formats["Odd"].space_before is None
    assert formats["Spaced"].alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert formats["Heading"].alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
    assert formats["Below"].alignment == WD_ALIGN_PARAGRAPH.RIGHT
    assert formats["Two"].alignment == WD_ALIGN_PARAGRAPH.RIGHT
    assert formats["One"].alignment is None
    assert formats["Odd"].alignment is None


def test_a_document_keeps_only_a_page_there_can_be():
    size = {"w": 15_840, "h": 12_240, "orient": "landscape"}
    margins = {"top": 720, "right": 720, "bottom": 720, "left": 720}
    page = {"pgSz": size, "pgMar": margins, "autoHyphenation": True}
    assert page_setup(page) == page
    assert page_setup({"pgMar": margins}) == {"pgMar": margins}
    for odd in (
        None,
        [],
        {"pgSz": [12_240, 15_840], "pgMar": 720, "autoHyphenation": 1},
        {"pgSz": {"w": 12_240}, "pgMar": {"left": 720}},
        {"pgSz": {"w": 12_240, "h": 1439}},
        {"pgSz": {"w": True, "h": 10**400}},
        # No room between them for a line of text, on either default paper.
        {"pgMar": {**margins, "left": 11_186}},
    ):
        assert page_setup(odd) == {}, odd
    # Margins are held to the document's own paper.
    wide = {**margins, "left": 11_186}
    assert page_setup({"pgSz": size, "pgMar": wide})["pgMar"] == wide
    assert "pgMar" not in page_setup({"pgSz": size, "pgMar": {**wide, "top": 11_520}})


def test_a_documents_page_reaches_word():
    """Its paper, margins, hyphenation, page breaks and how its tables fit;
    a page break inside another block is left out."""
    import docx
    from docx.enum.section import WD_ORIENT

    def table(**own):
        cells = _row(_cell("a"), _cell("b"))
        return {"type": "table", "children": [cells], "colWidths": [100, 300], **own}

    state = _state(
        [
            {"type": "paragraph", "children": [_text("One")]},
            {"type": "pagebreak", "version": 1},
            {"type": "quote", "children": [{"type": "pagebreak", "version": 1}]},
            table(),
            table(**{"$": {"autoFit": "window"}}),
            table(**{"$": {"autoFit": "contents"}}),
            table(**{"$": {"autoFit": "sideways"}}),
        ]
    )
    blocks = blocks_from_editor_state(state, guild_id=GUILD)[0]
    assert [b["type"] for b in blocks].count("pagebreak") == 1
    assert [b.get("auto_fit") for b in blocks if b["type"] == "table"] == [
        None,
        "window",
        "contents",
        None,
    ]

    page = {
        "pgSz": {"w": 15_840, "h": 12_240, "orient": "landscape"},
        "pgMar": {"top": 720, "right": 1440, "bottom": 360, "left": 0},
        "autoHyphenation": True,
    }
    data = {"title": "", "blocks": blocks, "page": page, "lang": "de"}
    document = docx.Document(io.BytesIO(render_docx(data, lambda key: b"")))
    (section,) = document.sections
    assert section.orientation == WD_ORIENT.LANDSCAPE
    assert (section.page_width.twips, section.page_height.twips) == (15_840, 12_240)
    assert section.top_margin.twips == 720 and section.right_margin.twips == 1440
    assert section.bottom_margin.twips == 360 and section.left_margin.twips == 0
    assert "<w:autoHyphenation/>" in document.settings.element.xml
    assert '<w:lang w:val="de"' in document.styles.element.xml
    assert document.element.xml.count('<w:br w:type="page"/>') == 1

    resized, window, contents, _ = document.tables
    assert [round(c.width.pt) for c in resized.columns] == [69, 206]
    assert [round(c.width.pt) for c in window.columns] == [180, 540]
    assert 'w:type="pct" w:w="5000"' in window._tbl.tblPr.xml
    assert not resized.autofit and window.autofit and contents.autofit
    assert 'w:type="dxa"' not in contents._tbl.xml


def test_a_presets_color_reaches_word_as_its_hex():
    """Word has no themes: a preset is its light value, and its soft version
    behind text a pale tint of it. A hex is itself."""
    import docx
    from docx.oxml.ns import qn

    preset = {**_text("Red"), "style": "color: var(--preset-red);"}
    soft = {**_text("Lit"), "style": "background-color: var(--preset-blue-soft);"}
    plain = {**_text("Hex"), "style": "color: #336699;"}
    state = _state([{"type": "paragraph", "children": [preset, soft, plain]}])
    blocks = blocks_from_editor_state(state, guild_id=GUILD)[0]
    out = render_docx({"title": "", "blocks": blocks}, lambda key: b"")
    runs = {
        run.text: run
        for paragraph in docx.Document(io.BytesIO(out)).paragraphs
        for run in paragraph.runs
    }
    assert str(runs["Red"].font.color.rgb) == PRESET_HEX["red"][1:].upper()
    assert str(runs["Hex"].font.color.rgb) == "336699"
    shade = runs["Lit"]._r.rPr.find(qn("w:shd"))
    assert shade.get(qn("w:fill")) == "D0DFFE"


def test_a_theme_color_reaches_word_as_its_hex_in_the_documents_theme():
    import docx
    from docx.oxml.ns import qn

    primary = {**_text("Primary"), "style": "color: var(--theme-primary);"}
    tint = {
        **_text("Tint"),
        "style": "background-color: var(--theme-accent-lighter-80);",
    }
    state = _state([{"type": "paragraph", "children": [primary, tint]}])
    blocks = blocks_from_editor_state(state, guild_id=GUILD, theme=THEME)[0]
    out = render_docx({"title": "", "blocks": blocks}, lambda key: b"")
    runs = {
        run.text: run
        for paragraph in docx.Document(io.BytesIO(out)).paragraphs
        for run in paragraph.runs
    }
    assert str(runs["Primary"].font.color.rgb) == "1F4E79"
    shade = runs["Tint"]._r.rPr.find(qn("w:shd"))
    tinted = theme_hex("theme:accent-lighter-80", THEME.colors.model_dump())
    assert tinted is not None
    assert shade.get(qn("w:fill")) == tinted[1:].upper()


def test_a_word_file_holds_the_theme_and_reads_back_in_it():
    from app.core.file_types import FileType
    from app.services.tenant.document_import import read_document

    light = {**_text("Light"), "style": "color: var(--theme-accent4-darker-25);"}
    filled = {
        **_cell("Cell"),
        "backgroundColor": "theme:accent-lighter-80",
        "$": {
            "border": {"top": {"style": "thin", "color": "theme:dark2-darker-50"}},
        },
    }
    state = _state(
        [
            {"type": "paragraph", "children": [light]},
            {"type": "table", "children": [_row(filled)]},
        ]
    )
    blocks = blocks_from_editor_state(state, guild_id=GUILD, theme=THEME)[0]
    out = render_docx(
        {"title": "", "blocks": blocks, "theme": THEME.model_dump(mode="json")},
        lambda key: b"",
    )
    read = read_document(FileType.docx, out)
    assert read.theme == THEME
    for kept in (
        "color: theme:accent4-darker-25",
        "background-color: theme:accent-lighter-80",
        "solid theme:dark2-darker-50",
    ):
        assert kept in read.xhtml

    # Word draws the theme color a run names, however old the hex beside it.
    stale = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(out)) as old, zipfile.ZipFile(stale, "w") as new:
        for name in old.namelist():
            part = old.read(name)
            if name == "word/document.xml":
                part, changed = re.subn(
                    rb'(<w:color w:val=")\w+(" w:themeColor="accent4")',
                    rb"\g<1>000000\2",
                    part,
                )
                assert changed == 1
            new.writestr(name, part)
    read = read_document(FileType.docx, stale.getvalue())
    assert "color: theme:accent4-darker-25" in read.xhtml


def test_word_styles_the_title_subtitle_and_headings_from_the_theme():
    import docx

    state = _state(
        [
            {"type": "title", "children": [_text("Big")]},
            {"type": "subtitle", "children": [_text("Small")]},
            {"type": "heading", "tag": "h1", "children": [_text("One")]},
            {"type": "heading", "tag": "h3", "children": [_text("Three")]},
        ]
    )
    blocks = blocks_from_editor_state(state, guild_id=GUILD, theme=THEME)[0]
    assert [block["type"] for block in blocks] == [
        "title",
        "subtitle",
        "heading",
        "heading",
    ]
    out = render_docx(
        {"title": "", "blocks": blocks, "theme": THEME.model_dump(mode="json")},
        lambda key: b"",
    )
    document = docx.Document(io.BytesIO(out))
    assert [(p.text, p.style.name) for p in document.paragraphs] == [
        ("Big", "Title"),
        ("Small", "Subtitle"),
        ("One", "Heading 1"),
        ("Three", "Heading 3"),
    ]
    looks = {
        name: (
            document.styles[name].font.name,
            str(document.styles[name].font.color.rgb),
        )
        for name in ("Normal", "Title", "Subtitle", "Heading 1", "Heading 3")
    }
    assert looks == {
        "Normal": ("Verdana", "None"),
        "Title": ("Acme Grotesk", "1F4E79"),
        "Subtitle": ("Verdana", "7F6000"),
        "Heading 1": ("Acme Grotesk", "1F4E79"),
        "Heading 3": ("Acme Grotesk", "None"),
    }


def test_markdown_writes_a_title_as_a_heading_and_a_subtitle_as_a_line():
    state = _state(
        [
            {"type": "title", "children": [_text("Big")]},
            {"type": "subtitle", "children": [_text("Small")]},
        ]
    )
    assert editor_markdown(state) == "# Big\n\nSmall"


def _numbered(*words):
    return {
        "type": "list",
        "listType": "number",
        "children": [{"type": "listitem", "children": [_text(w)]} for w in words],
    }


def test_downloaded_markdown_reads_back_as_the_document():
    """The file's name heads it unless the document opens with a title; a
    list in a numbered item starts where the item's words do; words that look
    like Markdown stay words; and a fence outlasts the backticks it holds."""
    inner = {
        "type": "list",
        "listType": "bullet",
        "children": [{"type": "listitem", "children": [_text("inner")]}],
    }
    state = _state(
        [
            {"type": "title", "children": [_text("Minutes")]},
            {
                "type": "list",
                "listType": "number",
                "children": [
                    {"type": "listitem", "children": [_text("outer")]},
                    {"type": "listitem", "children": [inner]},
                ],
            },
            {"type": "paragraph", "children": [_text("1. not a list, *not* bold")]},
            {"type": "code", "children": [_text("```")]},
        ]
    )
    blocks, _ = blocks_from_editor_state(state, guild_id=GUILD)
    content, _, _ = render_markdown(
        {"title": "minutes", "blocks": blocks}, lambda key: b""
    )
    assert content.decode().splitlines() == [
        "# Minutes",
        "",
        "1. outer",
        "   - inner",
        "",
        r"1\. not a list, \*not\* bold",
        "",
        "````",
        "```",
        "````",
    ]


def test_word_lists_count_from_one_box_their_checks_and_link_their_words():
    import docx
    from docx.oxml.ns import qn

    link = {"type": "link", "url": "https://example.com", "children": [_text("site")]}
    check = {"type": "listitem", "checked": True, "children": [_text("done")]}
    state = _state(
        [
            _numbered("a", "b"),
            {"type": "paragraph", "children": [link]},
            {**_numbered("c"), "start": 3, "$": {"numberFormat": "lower-alpha"}},
            {"type": "list", "listType": "check", "children": [check]},
        ]
    )
    blocks, _ = blocks_from_editor_state(state, guild_id=GUILD)
    assert blocks[2]["number_format"] == "lower-alpha"
    # Two in a row are numbered apart, or Markdown reads them as one.
    row = _state([{**_numbered("x"), "start": 3}, {**_numbered("y"), "start": 7}])
    apart, _ = blocks_from_editor_state(row, guild_id=GUILD)
    markdown, _, _ = render_markdown({"title": "", "blocks": apart}, lambda key: b"")
    assert markdown.decode() == "3. x\n\n7) y\n"
    markdown, _, _ = render_markdown({"title": "", "blocks": blocks}, lambda key: b"")
    assert "3. c" in markdown.decode().splitlines()
    out = render_docx({"title": "", "blocks": blocks}, lambda key: b"")
    document = docx.Document(io.BytesIO(out))
    a, b, linked, c, done = document.paragraphs
    # Each list its own count, so the second starts at one again.
    counts = [p._p.pPr.numPr.numId.val for p in (a, b, c)]
    assert counts[0] == counts[1] != counts[2]
    # The second counts in the letters it chose; the first as its style does.
    numbering = document.part.numbering_part.element
    formats = [
        [
            f.get(qn("w:val"))
            for f in numbering.xpath(f'./w:num[@w:numId="{count}"]//w:numFmt')
        ]
        for count in (counts[0], counts[2])
    ]
    assert formats == [[], ["lowerLetter"]]
    starts = [
        numbering.xpath(f'./w:num[@w:numId="{count}"]//w:startOverride/@w:val')
        for count in (counts[0], counts[2])
    ]
    assert starts == [["1"], ["3"]]
    target = linked._p.find(qn("w:hyperlink")).get(qn("r:id"))
    assert document.part.rels[target].target_ref == "https://example.com"
    assert (done.style.name, done.text) == ("List Paragraph", "☑ done")


def test_word_draws_a_lists_own_bullets():
    """A character in the list's level, a picture among the file's picture
    bullets, once however many lists it marks; a picture it can't read, one
    from elsewhere and anything else leave the usual bullet."""
    import docx
    from docx.oxml.ns import qn
    from PIL import Image

    def bulleted(bullet):
        listed = {**_numbered("x"), "listType": "bullet"}
        return {**listed, "$": {"bullet": bullet}}

    raven, gone = (f"/uploads/{GUILD}/{name}.png" for name in ("raven", "gone"))
    bullets = [
        "➢",
        {"src": raven},
        {"src": raven},
        {"src": gone},
        {"src": "https://example.com/a.png"},
        "words",
    ]
    blocks, assets = blocks_from_editor_state(
        _state([bulleted(bullet) for bullet in bullets]), guild_id=GUILD
    )
    assert [block.get("bullet") for block in blocks] == [
        {"symbol": "➢"},
        {"asset": "raven.png"},
        {"asset": "raven.png"},
        {"asset": "gone.png"},
        None,
        None,
    ]
    picture = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(picture, format="PNG")
    out = render_docx(
        {"title": "", "blocks": blocks, "assets": assets},
        lambda key: {"raven.png": picture.getvalue()}[key],
    )
    document = docx.Document(io.BytesIO(out))
    numbering = document.part.numbering_part.element
    # They come before every list, as the format has them.
    assert numbering[0].tag == qn("w:numPicBullet")
    assert len(numbering.findall(qn("w:numPicBullet"))) == 1
    (relation,) = (
        image.get(qn("r:id")) for image in numbering[0].iter() if image.get(qn("r:id"))
    )
    assert (
        document.part.numbering_part.related_parts[relation].blob == picture.getvalue()
    )

    def level(paragraph):
        num_pr = paragraph._p.pPr.numPr
        if num_pr is None:
            return None
        (found,) = numbering.xpath(
            f'./w:num[@w:numId="{num_pr.numId.val}"]/w:lvlOverride/w:lvl'
        )
        return (
            found.find(qn("w:lvlText")).get(qn("w:val")),
            [i.get(qn("w:val")) for i in found.findall(qn("w:lvlPicBulletId"))],
        )

    # Markdown has one bullet, so there is no picture to send along.
    _, content_type, _ = render_markdown(
        {"blocks": blocks, "assets": assets}, lambda key: b""
    )
    assert content_type.startswith("text/markdown")

    first, second, third, *usual = map(level, document.paragraphs)
    assert first == ("➢", [])
    assert second[1] == third[1] == ["0"]
    assert usual == [None, None, None]


def test_a_table_cells_cell_style_reaches_word_in_the_theme():
    """Heading 1 as picked, then recolored: its look in the theme, without
    its name."""
    edge = {"style": "thick", "color": "theme:primary"}
    look = {
        "style": "heading-1",
        "fontFamily": "brand:heading",
        "fontSize": 20,
        "bold": True,
        "color": "#ff0000",
        "border": {"bottom": edge},
    }
    cell = {**_cell("Total"), "$": look}
    state = _state([{"type": "table", "children": [_row(cell)]}])
    (table,) = blocks_from_editor_state(state, guild_id=GUILD, theme=THEME)[0]
    assert table["styles"] == [
        [
            {
                "fontFamily": "Acme Grotesk",
                "fontSize": 20,
                "bold": True,
                "color": "#ff0000",
                "border": {
                    "bottom": {
                        "style": "thick",
                        "color": "#1f4e79",
                        "colorTheme": "theme:primary",
                    }
                },
            }
        ]
    ]


CALLOUT = _state(
    [
        {
            "type": "callout",
            "variant": "warning",
            "children": [
                {"type": "paragraph", "children": [_text("Careful")]},
                {
                    "type": "list",
                    "listType": "bullet",
                    "children": [{"type": "listitem", "children": [_text("one")]}],
                },
                {
                    "type": "image",
                    "src": f"/uploads/{GUILD}/in-callout.png",
                    "altText": "pic",
                },
            ],
        },
        {"type": "paragraph", "children": [_text("after")]},
    ]
)


def test_a_callout_keeps_its_kind_and_blocks():
    blocks, assets = blocks_from_editor_state(CALLOUT, guild_id=GUILD)
    callout, after = blocks
    assert callout["type"] == "callout" and callout["variant"] == "warning"
    assert [b["type"] for b in callout["blocks"]] == ["paragraph", "list", "image"]
    # An image inside a callout still travels with the document.
    assert [a["key"] for a in assets] == ["in-callout.png"]
    assert after["runs"][0]["text"] == "after"


def test_a_callout_exports_as_obsidian_markdown():
    blocks, _assets = blocks_from_editor_state(CALLOUT, guild_id=GUILD)
    content, _ctype, _name = render_markdown(
        {"title": "", "blocks": blocks[:1]}, lambda key: b""
    )
    lines = content.decode().strip().splitlines()
    assert lines[:4] == ["> [!warning]", "> Careful", ">", "> - one"]


def test_a_folded_callout_exports_with_obsidians_fold_marker():
    folded = _state([{**CALLOUT["root"]["children"][0], "collapsed": True}])
    blocks, _assets = blocks_from_editor_state(folded, guild_id=GUILD)
    content, _ctype, _name = render_markdown(
        {"title": "", "blocks": blocks}, lambda key: b""
    )
    assert content.decode().strip().splitlines()[:2] == ["> [!warning]-", "> Careful"]


def test_an_embed_exports_as_a_callout_holding_its_name():
    state = _state(
        [
            {
                "type": "reference-embed",
                "entityType": "task",
                "entityId": 12,
                "text": "Roll call",
            }
        ]
    )
    blocks, _assets = blocks_from_editor_state(state, guild_id=GUILD)
    content, _ctype, _name = render_markdown(
        {"title": "", "blocks": blocks}, lambda key: b""
    )
    assert content.decode().strip().splitlines() == ["> [!note]", "> Roll call"]


def test_a_callout_in_word_is_a_panel_of_its_blocks_in_its_color():
    import docx
    from docx.oxml.ns import qn

    blocks, _assets = blocks_from_editor_state(CALLOUT, guild_id=GUILD)
    out = render_docx({"title": "", "blocks": blocks}, lambda key: b"")
    shown = [p for p in docx.Document(io.BytesIO(out)).paragraphs if p.text]
    assert [p.text for p in shown[:2]] == ["Careful", "one"]
    # The warning's amber, as a pale wash.
    shading = shown[0]._p.pPr.find(qn("w:shd"))
    assert shading.get(qn("w:fill")) == "FBF1E6"


COLUMNS = _state(
    [
        {
            "type": "layout-container",
            "templateColumns": "1fr 3fr",
            "children": [
                {
                    "type": "layout-item",
                    "children": [{"type": "paragraph", "children": [_text("narrow")]}],
                },
                {
                    "type": "layout-item",
                    "children": [
                        {"type": "paragraph", "children": [_text("wide")]},
                        {"type": "paragraph", "children": [_text("more")]},
                    ],
                },
            ],
        }
    ]
)


def test_columns_keep_their_widths_and_blocks():
    (columns,) = blocks_from_editor_state(COLUMNS, guild_id=GUILD)[0]
    assert columns["type"] == "columns"
    assert columns["widths"] == [25, 75]
    assert [[b["runs"][0]["text"] for b in col] for col in columns["columns"]] == [
        ["narrow"],
        ["wide", "more"],
    ]


def test_columns_export_as_pandoc_fenced_divs():
    content, _ctype, _name = render_markdown(
        {"title": "", "blocks": blocks_from_editor_state(COLUMNS, guild_id=GUILD)[0]},
        lambda key: b"",
    )
    assert content.decode().strip().splitlines() == [
        ":::: {.columns}",
        '::: {.column width="25%"}',
        "narrow",
        ":::",
        '::: {.column width="75%"}',
        "wide",
        "",
        "more",
        ":::",
        "::::",
    ]


def test_columns_in_word_are_word_columns():
    import docx
    from docx.oxml.ns import qn

    out = render_docx(
        {"title": "", "blocks": blocks_from_editor_state(COLUMNS, guild_id=GUILD)[0]},
        lambda key: b"",
    )
    document = docx.Document(io.BytesIO(out))
    texts = [p.text for p in document.paragraphs if p.text]
    assert texts == ["narrow", "wide", "more"]
    # A section in two columns at the page's widths, then one column again.
    layouts = []
    for section in document.sections:
        (cols,) = section._sectPr.findall(qn("w:cols"))
        widths = [int(c.get(qn("w:w"))) for c in cols.findall(qn("w:col"))]
        layouts.append((cols.get(qn("w:num")), widths))
    two = [layout for layout in layouts if layout[0] == "2"]
    assert len(two) == 1
    narrow, wide = two[0][1]
    assert 2.9 < wide / narrow < 3.1
    assert layouts[-1][0] == "1"
    # Each column ends where the next begins.
    breaks = [
        br
        for p in document.paragraphs
        for br in p._p.iter(qn("w:br"))
        if br.get(qn("w:type")) == "column"
    ]
    assert len(breaks) == 1


DRAWING_DATA = (
    '{"elements":[{"id":"t","type":"text","text":"```"}],"appState":{},"files":{}}'
)
DRAWING = _state(
    [
        {
            "type": "paragraph",
            "children": [
                _text("before "),
                {"type": "excalidraw", "data": DRAWING_DATA, "width": 0},
                _text(" after"),
            ],
        }
    ]
)


def test_a_drawing_exports_to_markdown_as_its_fenced_scene():
    blocks, _assets = blocks_from_editor_state(DRAWING, guild_id=GUILD)
    assert [b["type"] for b in blocks] == ["paragraph", "drawing", "paragraph"]
    content, _ctype, _name = render_markdown(
        {"title": "", "blocks": blocks}, lambda k: b""
    )
    assert "````excalidraw\n" + DRAWING_DATA + "\n````" in content.decode()


def test_a_drawing_is_left_out_of_word():
    import docx

    blocks, _assets = blocks_from_editor_state(DRAWING, guild_id=GUILD)
    out = render_docx({"title": "", "blocks": blocks}, lambda key: b"")
    texts = [p.text for p in docx.Document(io.BytesIO(out)).paragraphs if p.text]
    assert [text.strip() for text in texts] == ["before", "after"]


SHAPE = _state(
    [
        {
            "type": "paragraph",
            "children": [
                _text("before "),
                {
                    "type": "shape",
                    "shape": "star5",
                    "width": 120,
                    "height": 80,
                    "fill": "blue",
                    "$": {
                        "outline": "theme:primary",
                        "outlineWidth": 3,
                        "dash": "dash",
                        "rotation": -30,
                        "flipHorizontal": True,
                        "fillOpacity": 0.5,
                        "shadow": True,
                        "adjustments": {"adj": 25000},
                    },
                    "textBody": {
                        "editorState": _state(
                            [{"type": "paragraph", "children": [_text("Hi")]}]
                        )
                    },
                },
                _text(" after"),
            ],
        }
    ]
)
#: What the server's editor answers for the shape above.
DRAWN = {
    "shape": "star5",
    "open": False,
    "ink": "#FFFFFF",
    "paths": [{"d": "M0 0L120 0L60 80Z", "fill": "darken", "stroke": True}],
    "markers": [],
    "text": {"left": 30, "top": 20, "right": 90, "bottom": 60},
    "bounds": {"x": -1.5, "y": -1.5, "width": 123, "height": 83},
    "adjustments": {"adj": 25000},
    "headEnd": None,
    "tailEnd": {"type": "triangle", "width": "med", "length": "lg"},
}


def test_a_shape_exports_as_its_colors_and_words():
    blocks, _assets = blocks_from_editor_state(SHAPE, guild_id=GUILD, theme=THEME)

    assert [b["type"] for b in blocks] == ["paragraph", "shape", "paragraph"]
    assert (blocks[1]["fill"], blocks[1]["outline"]) == (PRESET_HEX["blue"], "#1f4e79")
    assert {
        "outlineWidth": 3,
        "dash": "dash",
        "rotation": 330,
        "flipHorizontal": True,
        "flipVertical": False,
        "fillOpacity": 0.5,
        "shadow": {"x": 3, "y": 3, "blur": 4, "opacity": 0.4},
    }.items() <= blocks[1].items()
    assert editor_markdown(SHAPE) == "before \n\nHi\n\n after"


def test_a_shape_reads_a_format_it_cannot_use_as_its_defaults():
    kept = {"outlineWidth": -1, "dash": ["dash"], "rotation": "x", "fillOpacity": 2}
    line = {"type": "shape", "shape": "line", "$": {**kept, "altText": "An arrow"}}
    blocks, _assets = blocks_from_editor_state(
        _state([{"type": "paragraph", "children": [line]}]), guild_id=GUILD
    )

    assert {key: blocks[0][key] for key in (*kept, "alt")} == {
        "outlineWidth": 1.5,
        "dash": "solid",
        "rotation": 0,
        "fillOpacity": 1,
        "alt": "An arrow",
    }
    # With no words, its alt text stands in for it.
    assert (
        editor_markdown(_state([{"type": "paragraph", "children": [line]}]))
        == "An arrow"
    )


def test_a_drawn_shape_is_an_svg_and_a_word_preset(monkeypatch):
    import docx
    from docx.oxml.ns import qn

    monkeypatch.setattr(editor_engine, "draw_shapes", lambda shapes: [dict(DRAWN)])
    blocks, _assets = blocks_from_editor_state(SHAPE, guild_id=GUILD, theme=THEME)
    draw_shapes(blocks)

    # The page's darker side: three fifths of the blue, half see-through,
    # outlined dashed in the theme, with its shadow down and to the right.
    svg = blocks[1]["svg"]
    assert (
        '<path d="M0 0L120 0L60 80Z" fill="#0d3897" fill-opacity="0.5" stroke="#1f4e79"'
        ' stroke-width="3" stroke-linejoin="round" stroke-dasharray="12 9"/>'
    ) in svg["data"]
    assert '<g filter="url(#shadow)">' in svg["data"]
    assert (svg["left"], svg["top"], svg["width"], svg["height"]) == (
        -1.5,
        -1.5,
        130,
        90,
    )
    body = docx.Document(
        io.BytesIO(render_docx({"title": "", "blocks": blocks}, lambda key: b""))
    ).element.body
    (geometry,) = body.iter(qn("a:prstGeom"))
    assert geometry.get("prst") == "star5"
    assert [(gd.get("name"), gd.get("fmla")) for gd in geometry.iter(qn("a:gd"))] == [
        ("adj", "val 25000")
    ]
    (frame,) = body.iter(qn("a:xfrm"))
    assert (frame.get("rot"), frame.get("flipH"), frame.get("flipV")) == (
        "19800000",
        "1",
        None,
    )
    # Its fill half see-through, its shadow two fifths.
    assert [alpha.get("val") for alpha in body.iter(qn("a:alpha"))] == [
        "50000",
        "40000",
    ]
    (outline,) = body.iter(qn("a:ln"))
    assert outline.get("w") == str(round(3 * 11 / 16 * 12_700))
    assert outline.find(qn("a:prstDash")).get("val") == "dash"
    assert outline.find(qn("a:tailEnd")).attrib == {
        "type": "triangle",
        "w": "med",
        "len": "lg",
    }
    assert len(list(body.iter(qn("a:outerShdw")))) == 1
    (words,) = body.iter(qn("w:txbxContent"))
    assert [text.text for text in words.iter(qn("w:t"))] == ["Hi"]
    # Centered, unless they say otherwise.
    assert [jc.get(qn("w:val")) for jc in words.iter(qn("w:jc"))] == ["center"]
    (shape,) = [block for block in blocks if block["type"] == "shape"]
    shape["blocks"][0] |= {"align": "left", "spacing": {"line": 1}}
    out = render_docx({"title": "", "blocks": blocks}, lambda key: b"")
    (words,) = docx.Document(io.BytesIO(out)).element.body.iter(qn("w:txbxContent"))
    assert [jc.get(qn("w:val")) for jc in words.iter(qn("w:jc"))] == ["left"]
    assert [each.get(qn("w:line")) for each in words.iter(qn("w:spacing"))] == ["240"]


def test_a_shape_the_editor_cannot_draw_is_its_words(monkeypatch):
    import docx

    def refused(shapes):
        raise editor_engine.EditorError("no build")

    monkeypatch.setattr(editor_engine, "draw_shapes", refused)
    blocks, _assets = blocks_from_editor_state(SHAPE, guild_id=GUILD)
    draw_shapes(blocks)

    out = render_docx({"title": "", "blocks": blocks}, lambda key: b"")
    texts = [p.text for p in docx.Document(io.BytesIO(out)).paragraphs if p.text]
    assert [text.strip() for text in texts] == ["before", "Hi", "after"]


def test_a_shape_in_a_table_cell_keeps_its_words_in_the_cell():
    cell = {"type": "tablecell", "children": SHAPE["root"]["children"]}
    state = _state([{"type": "table", "children": [_row(cell)]}])

    (table,) = blocks_from_editor_state(state, guild_id=GUILD)[0]
    assert [run["text"] for run in table["rows"][0][0]] == ["before ", "Hi", " after"]


def test_reading_order_keeps_callouts_and_reads_columns_in_line():
    assert editor_markdown(CALLOUT, reading=True).splitlines() == [
        "> [!warning]",
        "> Careful",
        ">",
        "> - one",
        ">",
        f"> ![pic](</uploads/{GUILD}/in-callout.png>)",
        "",
        "after",
    ]
    assert editor_markdown(COLUMNS, reading=True) == "narrow\n\nwide\n\nmore"
    assert editor_markdown(DRAWING, reading=True) == "before \n\n after"


def test_a_status_exports_as_its_word_set_apart():
    state = _state(
        [
            {
                "type": "paragraph",
                "children": [
                    _text("State: "),
                    {"type": "status", "text": "In progress", "color": "blue"},
                ],
            }
        ]
    )
    (paragraph,) = blocks_from_editor_state(state, guild_id=GUILD)[0]
    assert paragraph["runs"][-1] == {"text": "IN PROGRESS", "bold": True}


def _wrapped(kind: str, wrap: object) -> dict:
    """A picture or a shape kept with ``wrap`` as how text wraps around it."""
    node = (
        {"type": "image", "src": f"/uploads/{GUILD}/{kind}.png", "width": 40}
        if kind != "shape"
        else {"type": "shape", "shape": "star5", "width": 120, "height": 80}
    )
    return {**node, "$": {"wrap": wrap}}


WRAPPED = _state(
    [
        {
            "type": "paragraph",
            "children": [_wrapped("left", {"mode": "left"}), _text("beside")],
        },
        {"type": "heading", "tag": "h2", "children": [_text("heading")]},
        {"type": "paragraph", "children": [_text("more")]},
        {"type": "code", "children": [_text("below")]},
        {
            "type": "paragraph",
            "children": [
                _wrapped("shape", {"mode": "behind", "x": 20, "y": -8}),
                _wrapped("front", {"mode": "front", "x": 0, "y": 0}),
                _text("over"),
            ],
        },
        # Only where its paragraph is at the top level, as on the page.
        {
            "type": "list",
            "listType": "bullet",
            "children": [
                {
                    "type": "listitem",
                    "children": [_wrapped("listed", {"mode": "right"})],
                }
            ],
        },
        {
            "type": "paragraph",
            "children": [
                {
                    "type": "link",
                    "url": "https://example.com",
                    "children": [_wrapped("linked", {"mode": "right"})],
                },
                _wrapped("half", {"mode": "front", "x": 1.5, "y": 0}),
                _wrapped("far", {"mode": "front", "x": 0, "y": 10_001}),
            ],
        },
    ]
)


def test_text_wraps_only_around_a_top_level_picture_or_shape():
    blocks, _assets = blocks_from_editor_state(WRAPPED, guild_id=GUILD)

    assert [(b["type"], b.get("wrap"), b.get("count")) for b in blocks] == [
        ("image", {"mode": "left", **lexical._DISTANCES}, 3),
        ("paragraph", None, None),
        ("heading", None, None),
        ("paragraph", None, None),
        ("code", None, None),
        ("shape", {"mode": "behind", "x": 20, "y": -8}, None),
        ("image", {"mode": "front", "x": 0, "y": 0}, None),
        ("paragraph", None, None),
        ("image", None, None),
        ("list", None, None),
        ("image", None, None),
        ("image", None, None),
        ("image", None, None),
    ]
    # Markdown has no layout: each is written where it sits.
    in_line = json.loads(json.dumps(WRAPPED).replace('"wrap"', '"unknown"'))
    assert editor_markdown(WRAPPED) == editor_markdown(in_line)


def test_word_lays_a_wrapped_picture_or_shape_out_of_the_line(monkeypatch):
    import docx
    from docx.oxml.ns import qn
    from PIL import Image

    monkeypatch.setattr(editor_engine, "draw_shapes", lambda shapes: [dict(DRAWN)])
    picture = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(picture, format="PNG")
    blocks, assets = blocks_from_editor_state(WRAPPED, guild_id=GUILD)
    draw_shapes(blocks)
    out = render_docx(
        {"title": "", "blocks": blocks[:8], "assets": assets[:2]},
        lambda key: picture.getvalue(),
    )
    body = docx.Document(io.BytesIO(out)).element.body
    paragraphs = [p for p in body.iter(qn("w:p")) if p.getparent() is body]
    texts = ["".join(t.text for t in p.iter(qn("w:t"))) for p in paragraphs]

    assert not list(body.iter(qn("wp:inline")))
    left, behind, front = body.iter(qn("wp:anchor"))
    # Each at the start of the paragraph after it, two in a row both there,
    # in the schema's order.
    for anchors, text in (([left], "beside"), ([behind, front], "over")):
        holder = next(p for p in paragraphs if anchors[0] in p.iter())
        assert texts[paragraphs.index(holder)] == text
        runs = holder.findall(qn("w:r"))[: len(anchors)]
        assert [run.find(f".//{qn('wp:anchor')}") for run in runs] == anchors
    for anchor in (left, behind, front):
        assert [child.tag.split("}")[1] for child in anchor][:6] == [
            "simplePos",
            "positionH",
            "positionV",
            "extent",
            "wrapSquare" if anchor is left else "wrapNone",
            "docPr",
        ]
    assert [a.get("behindDoc") for a in (left, behind, front)] == ["0", "1", "0"]
    assert left.find(qn("wp:wrapSquare")).get("wrapText") == "bothSides"
    assert left.find(qn("wp:positionH")).findtext(qn("wp:align")) == "left"
    assert (left.get("distR"), left.get("distB")) == (
        str(round(16 * 11 / 16 * 12_700)),
    ) * 2
    assert [
        behind.find(qn(f"wp:position{axis}")).findtext(qn("wp:posOffset"))
        for axis in "HV"
    ] == [str(round(20 * 11 / 16 * 12_700)), str(round(-8 * 11 / 16 * 12_700))]
    # What follows the last paragraph it holds starts below it.
    breaks = [
        (texts[paragraphs.index(p)], br.get(qn("w:type")), br.get(qn("w:clear")))
        for p in paragraphs
        for br in p.iter(qn("w:br"))
    ]
    assert breaks == [("more", "textWrapping", "all")]
    assert texts[: texts.index("below") + 1] == ["beside", "heading", "more", "below"]


def test_a_picture_on_its_own_line_goes_to_word_and_back():
    """Among its words, which go on under it, and the last of its paragraph,
    each as far from the text as it was set."""
    import docx
    from docx.oxml.ns import qn
    from PIL import Image

    picture = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(picture, format="PNG")
    among = {"mode": "topAndBottom", "x": 48, "distT": 8, "distB": 24}
    # Past the column's right edge, it is at it.
    last = {"mode": "topAndBottom", "x": 9000}
    state = _state(
        [
            {
                "type": "paragraph",
                "$": {"spaceBefore": 4, "spaceAfter": 6},
                "children": [
                    _text("over"),
                    _wrapped("a", among),
                    _text("under"),
                    _wrapped("b", last),
                ],
            },
            {
                "type": "paragraph",
                "$": {"spaceBefore": 30, "spaceAfter": 40},
                "children": [_wrapped("c", among)],
            },
            {"type": "paragraph", "children": [_text("next")]},
        ]
    )
    blocks, assets = blocks_from_editor_state(state, guild_id=GUILD)
    # The paragraph's space is around it all, and none between its pieces.
    assert [(b["type"], b.get("spacing")) for b in blocks] == [
        ("paragraph", {"before": 4, "after": 0}),
        ("image", {"before": 0, "after": 0}),
        ("paragraph", {"before": 0, "after": 0}),
        ("image", {"before": 0, "after": 6}),
        ("image", {"before": 30, "after": 40}),
        ("paragraph", None),
    ]

    out = render_docx(
        {"title": "", "blocks": blocks, "assets": assets}, lambda _: picture.getvalue()
    )
    body = docx.Document(io.BytesIO(out)).element.body
    held = [
        "".join(t.text for t in p.iter(qn("w:t")))
        for p in body.iter(qn("w:p"))
        if p.find(f".//{qn('wp:wrapTopAndBottom')}") is not None
    ]
    # With no words under it in its paragraph, it keeps that, and its space.
    assert held == ["under", "", ""]
    alone = [p for p in docx.Document(io.BytesIO(out)).paragraphs if not p.text]
    assert [
        (round(f.space_before.pt / 11 * 16), round(f.space_after.pt / 11 * 16))
        for f in (p.paragraph_format for p in alone)
    ] == [(0, 6), (30, 40)]
    assert {p.paragraph_format.line_spacing.pt for p in alone} == {1}

    read = read_document(FileType.docx, out).xhtml
    tags = re.findall(r"<ac:image [^>]*>", read)
    assert [
        {key: int(value) for key, value in re.findall(r'data-(x|dist-.)="(\d+)"', tag)}
        for tag in tags
    ] == [
        {"x": 48, "dist-t": 8, "dist-r": 16, "dist-b": 24, "dist-l": 16},
        {"x": 588, "dist-t": 0, "dist-r": 16, "dist-b": 16, "dist-l": 16},
        {"x": 48, "dist-t": 8, "dist-r": 16, "dist-b": 24, "dist-l": 16},
    ]


def test_layers_keep_their_order_and_groups_and_hidden_ones_are_left_out(monkeypatch):
    """In the order the editor's layers have them, a group one Word group, and
    read back from Word as they were."""
    import docx
    from docx.oxml.ns import qn
    from PIL import Image

    monkeypatch.setattr(editor_engine, "draw_shapes", lambda shapes: [dict(DRAWN)])
    picture = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(picture, format="PNG")

    def layer(kind: str, x: int, **format_: object) -> dict:
        node = _wrapped(kind, {"mode": "front", "x": x, "y": 10})
        node["$"] |= format_
        return node | {"fill": "#ff0000"}

    badge = {"id": "badge", "name": "Badge"}
    children = [
        layer("top", 0, order=3),
        layer("shape", 50, order=2, group=badge, altText="A star"),
        layer("low", 80, order=1, group=badge),
        layer("hidden", 0, hidden=True),
        _text("over"),
    ]
    state = _state(
        [{"type": "paragraph", "children": children, "$": {"spaceBefore": 4}}]
    )
    alone = {"type": "paragraph", "children": [layer("shape", 0)]}
    assert blocks_from_editor_state(_state([alone]), guild_id=GUILD)[0][-1] == {
        "type": "paragraph",
        "runs": [],
    }
    blocks, assets = blocks_from_editor_state(state, guild_id=GUILD)
    assert [(b["type"], b.get("wrap")) for b in blocks] == [
        ("image", {"mode": "front", "x": 0, "y": 10, "order": 3}),
        ("shape", {"mode": "front", "x": 50, "y": 10, "order": 2, "group": "badge"}),
        ("image", {"mode": "front", "x": 80, "y": 10, "order": 1, "group": "badge"}),
        ("paragraph", None),
    ]
    assert blocks[-1]["spacing"] == {"before": 4}
    assert "hidden" not in editor_markdown(state)

    draw_shapes(blocks)
    out = render_docx(
        {"title": "", "blocks": blocks, "assets": assets}, lambda _: picture.getvalue()
    )
    body = docx.Document(io.BytesIO(out)).element.body
    top, group = body.iter(qn("wp:anchor"))
    assert int(top.get("relativeHeight")) > int(group.get("relativeHeight"))
    parts = group.find(f".//{{{lexical._WPG}}}wgp")[2:]
    assert [part.tag for part in parts] == [qn("pic:pic"), f"{{{lexical._WPS}}}wsp"]
    assert parts[1][0].get("descr") == "A star"

    read = read_document(FileType.docx, out).xhtml
    found = re.findall(r"<ac:(image|shape) [^>]*?data-wrap[^>]*>", read)
    places = [
        tuple(
            (re.search(rf'data-{key}="([^"]*)"', tag) or [None, None])[1]
            for key in ("x", "y", "group", "order")
        )
        for tag in re.findall(r"<ac:(?:image|shape) [^>]*>", read)
    ]
    assert found == ["image", "image", "shape"]
    assert places == [
        ("0", "10", None, "3072"),
        ("80", "10", "g1", "1024"),
        ("50", "10", "g1", "2048"),
    ]


def test_a_wrapped_pictures_caption_goes_with_it():
    """Out of the line, the two of them go in a text box in Word; without the
    picture, the caption is there still."""
    import docx
    from docx.oxml.ns import qn
    from PIL import Image

    line = {"type": "paragraph", "children": [_text("The mill")]}
    caption = {"editorState": {"root": {"type": "root", "children": [line]}}}
    captioned = {"caption": caption, "showCaption": True}
    picture = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(picture, format="PNG")

    def missing(key: str) -> bytes:
        raise FileNotFoundError(key)

    for wrap in ({"mode": "left"}, {"mode": "front", "x": 5, "y": 5}):
        children = [_wrapped("a", wrap) | captioned, _text("beside")]
        state = _state([{"type": "paragraph", "children": children}])
        blocks, assets = blocks_from_editor_state(state, guild_id=GUILD)
        assert [(b["type"], b.get("caption")) for b in blocks] == [
            ("image", "The mill"),
            ("paragraph", None),
        ]
        assert "*The mill*" in editor_markdown(state)

        data = {"title": "", "blocks": blocks, "assets": assets}
        out = render_docx(data, lambda key: picture.getvalue())
        body = docx.Document(io.BytesIO(out)).element.body
        (anchor,) = body.iter(qn("wp:anchor"))
        (inside,) = anchor.iter(qn("w:txbxContent"))
        assert [p.find(f".//{qn('pic:pic')}") is not None for p in inside] == [
            True,
            False,
        ]
        assert "".join(t.text for t in inside.iter(qn("w:t"))) == "The mill"
        # It is at the start of the paragraph beside it.
        assert len(body.findall(qn("w:p"))) == 1

        out = render_docx(data, missing)
        paragraphs = docx.Document(io.BytesIO(out)).paragraphs
        assert [p.text.strip() for p in paragraphs][-2:] == ["The mill", "beside"]


def test_headers_and_footers_are_words_own_fields():
    """A document's headers and footers, with the page numbers and dates in
    them, go to Word as its own and come back as they were; Markdown, which
    has no pages, leaves them out."""
    import docx

    def field(name, **more):
        text = _text("\u200b", 1)
        return {**text, "type": "field", "$": {"field": name, **more}}

    def part(which, pages, *children):
        paragraph = {"type": "paragraph", "children": list(children)}
        state = {"part": which, "pages": pages}
        return {"type": "headerfooter", "$": state, "children": [paragraph]}

    date = field("DATE", date={"format": "d. MMMM yyyy", "lang": "de"})
    state = _state(
        [
            # A state's defaults are not written: this is every page's header,
            # and its field a page number.
            {**part("", "", {**field(""), "$": {}}), "$": {}},
            part("footer", "first", date, _text(" of "), field("NUMPAGES")),
            {"type": "paragraph", "children": [_text("Body")]},
        ]
    )
    setup = {"titlePg": True, "evenAndOddHeaders": True, "pgNumType": {"start": 3}}
    assert page_setup(setup) == setup
    assert page_setup({"titlePg": 1, "pgNumType": {"start": -1}}) == {}

    blocks, _ = blocks_from_editor_state(state, guild_id=GUILD)
    write_dates(blocks, "2026-12-05T09:00:00")
    assert [block["type"] for block in blocks] == ["paragraph", *["headerfooter"] * 2]
    assert blocks[2]["blocks"][0]["runs"][0]["text"] == "5. Dezember 2026"
    assert editor_markdown(state) == "Body"

    columns = {"type": "columns", "widths": [50, 50], "columns": [[], []]}
    made = render_docx({"blocks": [columns, *blocks], "page": setup}, lambda key: b"")
    first, *rest = docx.Document(io.BytesIO(made)).sections
    assert first.different_first_page_header_footer
    # Columns lay out on the same page, so they start no pages of their own.
    assert rest and not any(each.different_first_page_header_footer for each in rest)

    read = read_document(FileType.docx, made)
    spaced = "margin-top: 0px; margin-bottom: 14.55px; line-height: 115%"
    assert read.page.items() >= setup.items()
    assert read.headers == [
        (
            "header",
            "default",
            f'<div><p style="{spaced}"><strong><span data-field="PAGE" /></strong></p></div>',
        ),
        (
            "footer",
            "first",
            (
                f'<div><p style="{spaced}"><strong><span data-field="DATE"'
                ' data-format="d. MMMM yyyy" lang="de" /></strong> of <strong><span data-field="NUMPAGES" />'
                "</strong></p></div>"
            ),
        ),
    ]


def test_a_footnote_goes_out_and_comes_back_with_its_words():
    """Its words are Markdown's own footnote and Word's, whichever block its
    number is in, and are read back from the Word file."""

    def note(*lines):
        paragraphs = [{"type": "paragraph", "children": [_text(x)]} for x in lines]
        held = {"type": "footnotetext", "children": paragraphs}
        return {"type": "footnote", "$slots": {"note": held}}

    cell = {"type": "paragraph", "children": [_text("Cell"), note("Third.")]}
    state = _state(
        [
            {
                "type": "paragraph",
                "children": [_text("One"), note("First.", "More."), _text(" and on.")],
            },
            {"type": "heading", "tag": "h2", "children": [_text("Two"), note("Next.")]},
            {
                "type": "table",
                "children": [
                    {
                        "type": "tablerow",
                        "children": [{"type": "tablecell", "children": [cell]}],
                    }
                ],
            },
        ]
    )
    written = editor_markdown(state)
    assert "One[^1] and on.\n\n### Two[^2]" in written and "| Cell[^3] |" in written
    assert written.endswith("[^1]: First.\n\n    More.\n\n[^2]: Next.\n\n[^3]: Third.")

    blocks, _ = blocks_from_editor_state(state, guild_id=GUILD)
    made = render_docx({"blocks": blocks}, lambda key: b"")
    read = storage_to_lexical(read_document(FileType.docx, made).xhtml).content
    assert editor_markdown(read) == written


def test_a_footnotes_lines_stay_under_it_in_markdown():
    words = [
        {
            "type": "paragraph",
            "children": [_text("One"), {"type": "linebreak"}, _text("two")],
        },
        {
            "type": "code",
            "children": [_text("a"), {"type": "linebreak"}, _text("b")],
        },
    ]
    held = {"type": "footnotetext", "children": words}
    note = {"type": "footnote", "$slots": {"note": held}}
    written = editor_markdown(
        _state([{"type": "paragraph", "children": [_text("Text"), note]}])
    )
    first, *rest = written.split("[^1]: ")[1].split("\n")
    assert first == "One  " and "    two" in rest and "    b" in rest
    assert all(not line or line.startswith("    ") for line in rest)


def test_embeds_and_widgets_in_a_table_cell_print_a_line_at_a_time():
    """A cell holds no blocks, so each prints in its lines, in a callout too:
    a link, a name and what is under it, a table's rows, or a picture."""
    query = {"initiative_id": 1}
    embed = {"type": "reference-embed", "text": "Open", "query": query}
    count = {**embed, "text": "", "collapsed": True, "display": {"mode": "count"}}
    folded = {**embed, "text": "", "collapsed": True}
    nodes = [
        {"type": "tweet", "id": "20"},
        {"type": "callout", "children": [embed]},
        count,
        folded,
        {"type": "widget", "widget": {"id": "t", "type": "table", "title": "Rows"}},
        {"type": "widget", "widget": {"id": "p", "type": "chart", "title": "Chart"}},
        {"type": "widget", "widget": {"id": "x", "type": "chart"}},
    ]
    cell = {"type": "tablecell", "children": nodes}
    state = _state([{"type": "table", "children": [_row(cell)]}])
    items = [{"runs": [{"text": "Bake"}]}, {"runs": [{"text": "Ship"}]}]
    listed = {"type": "list", "ordered": False, "checklist": False, "items": items}
    # Folded, a count still counts.
    (open_key, _), (count_key, _) = task_embeds(state)
    (table,), assets = blocks_from_editor_state(
        state,
        guild_id=7,
        tables={
            "t": {
                "columns": [
                    {"label": "Task", "end": False},
                    {"label": "N", "end": True},
                ],
                "rows": [["Bake", "2"]],
            }
        },
        pictures={"p": "/uploads/7/chart.png"},
        tasks={
            open_key: [listed],
            count_key: [{"type": "paragraph", "runs": [{"text": "2"}]}],
        },
        locale="en",
    )
    runs = table["rows"][0][0]
    assert "".join(run.get("text", "") for run in runs).split("\n") == [
        "https://x.com/i/status/20",
        "Open",
        "• Bake",
        "• Ship",
        "Tasks",
        "2",
        "Tasks",
        "Rows",
        "Task · N",
        "Bake · 2",
        "",
        "Untitled widget",
    ]
    assert [run["picture"]["alt"] for run in runs if "picture" in run] == ["Chart"]
    assert [asset["key"] for asset in assets] == ["chart.png"]


def test_chips_links_and_embeds_print_what_they_read_as_now():
    """Each prints the runs it is given, a link's and a table cell's too, and
    the words it was saved with where it is given none. An open embed lists its
    chosen details, a folded one its name alone. A mention keeps its @."""
    chip = {"type": "smart-chip", "chipKind": "task:status", "entityId": 1}
    box = {**chip, "chipKind": "task:checklist"}
    link = {"type": "entity-mention", "entityType": "task", "entityId": 1}
    gone = {**link, "entityId": 2, "text": "Old name"}
    embed = {
        **link,
        "type": "reference-embed",
        "text": "Was",
        "display": {"mode": "fields", "fields": ["task:status", "task:due"]},
    }
    people = [{"type": t, "text": "Ada"} for t in ("mention", "custom-mention")]
    words = [chip, link, gone, *people]
    linked = {"type": "link", "url": "https://x.test", "children": [chip]}
    state = _state(
        [
            {"type": "paragraph", "children": [*words, box, linked]},
            embed,
            {**embed, "collapsed": True},
            {
                "type": "table",
                "children": [_row({"type": "tablecell", "children": [embed]})],
            },
        ]
    )
    assert live_refs(state) == [
        "task:1:status",
        "task:1",
        "task:2",
        "task:1:checklist",
        "task:1:due",
    ]
    done = [{"text": "☑ ", "checked": True}, {"text": "Bake"}]
    chips = {
        "task:1": [{"text": "Bake"}],
        "task:1:status": [{"text": "Done"}],
        "task:1:due": [{"text": "Dec 3"}],
        "task:1:checklist": done,
    }
    (line, opened, folded, table), _ = blocks_from_editor_state(
        state, guild_id=1, chips=chips
    )
    assert [run["text"] for run in line["runs"][:5]] == [
        "Done",
        "Bake",
        "Old name",
        "@Ada",
        "@Ada",
    ]
    assert line["runs"][5:] == [*done, {"text": "Done", "link": "https://x.test"}]

    def said(block: dict) -> list[str]:
        return ["".join(run["text"] for run in b["runs"]) for b in block["blocks"]]

    assert said(opened) == ["Bake", "Done · Dec 3"]
    assert said(folded) == ["Bake"]
    cell = "".join(run["text"] for run in table["rows"][0][0])
    assert cell == "Bake\nDone · Dec 3"
