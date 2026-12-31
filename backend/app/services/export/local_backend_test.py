"""Unit tests for the local Typst render backend."""

import pytest

from app.services.export.contract import RenderItem, RenderRequest
from app.services.export.local_backend import (
    LocalRenderBackend,
    UnknownTemplateError,
    resolve_template,
)


def _request(format: str = "pdf", **data) -> RenderRequest:
    payload = {
        "title": "Tasks",
        "subtitle": "unit test",
        "footer": "Tasks export",
        "columns": [
            {"key": "title", "label": "Task"},
            {"key": "status", "label": "Status"},
        ],
        "rows": [
            {
                "title": "A task",
                "project": "P",
                "status": "To Do",
                "priority": "high",
                "due": "2026-07-12",
                "assignees": "Alice",
            }
        ],
    }
    payload.update(data)
    return RenderRequest(
        guild_id=1,
        template_id="data-table",
        format=format,
        batch=(RenderItem(key="tasks", data=payload),),
    )


async def test_renders_pdf_bytes():
    artifacts = await LocalRenderBackend().render(_request())
    assert len(artifacts) == 1
    artifact = artifacts[0]
    assert artifact.key == "tasks"
    assert artifact.content_type == "application/pdf"
    assert artifact.content.startswith(b"%PDF")


async def test_user_text_is_data_not_markup():
    """Typst markup / code syntax in user strings must render as literal text,
    not execute — the sys.inputs guard. A successful compile of hostile
    strings (unbalanced markup would otherwise be a compile error) is the
    signal."""
    hostile = {
        "title": '#import "x.typ"; *bold* #sys.inputs [',
        "rows": [
            {
                "title": "#eval(1+1) ]] #footnote[x] $ broken math",
                "project": "*",
                "status": "_",
                "priority": "#",
                "due": "[",
                "assignees": "]",
            }
        ],
    }
    artifacts = await LocalRenderBackend().render(_request(**hostile))
    assert artifacts[0].content.startswith(b"%PDF")


async def test_empty_rows_renders():
    artifacts = await LocalRenderBackend().render(_request(rows=[]))
    assert artifacts[0].content.startswith(b"%PDF")


def test_template_id_is_whitelisted():
    assert resolve_template("data-table").name == "data-table.typ"
    for bad in (
        "../secrets",
        "data table",
        "no-such-template",
        "DATA-TABLE",
        "_common",
        "",
    ):
        with pytest.raises(UnknownTemplateError):
            resolve_template(bad)


async def test_renders_csv_with_formula_neutralization():
    """CSV rides the platform exporter's safety: BOM prefix and a leading
    formula trigger prefixed so spreadsheets treat the cell as text."""
    artifacts = await LocalRenderBackend().render(
        _request(
            format="csv",
            rows=[{"title": "=HYPERLINK(evil)", "status": "To Do"}],
        )
    )
    artifact = artifacts[0]
    assert artifact.content_type.startswith("text/csv")
    text = artifact.content.decode("utf-8")
    assert text.startswith("﻿")
    assert "Task,Status" in text
    assert "'=HYPERLINK(evil)" in text


async def test_renders_xlsx_with_formula_neutralization():
    from io import BytesIO

    from openpyxl import load_workbook

    artifacts = await LocalRenderBackend().render(
        _request(
            format="xlsx",
            rows=[{"title": "=CMD|dangerous", "status": "Done"}],
        )
    )
    artifact = artifacts[0]
    assert artifact.content.startswith(b"PK")  # zip container
    sheet = load_workbook(BytesIO(artifact.content)).active
    assert [c.value for c in sheet[1]] == ["Task", "Status"]
    row = [c.value for c in sheet[2]]
    assert row == ["'=CMD|dangerous", "Done"]
    # Neutralized: stored as a string cell, not an inferred formula.
    assert sheet.cell(row=2, column=1).data_type == "s"


async def test_renders_markdown_table_with_escaped_cells():
    """Pipes and newlines in user text must not break the GFM table."""
    artifacts = await LocalRenderBackend().render(
        _request(
            format="md",
            rows=[{"title": "a | b\nmultiline", "status": "To Do"}],
        )
    )
    artifact = artifacts[0]
    assert artifact.content_type.startswith("text/markdown")
    text = artifact.content.decode("utf-8")
    lines = text.splitlines()
    assert lines[0] == "# Tasks"
    assert "| Task | Status |" in lines
    assert "| --- | --- |" in lines
    assert "| a \\| b multiline | To Do |" in lines


async def test_renders_markdown_checklist_layout():
    """layout=checklist renders GitHub-style task items — checked from the
    row's done flag, details from the non-title columns, empties skipped."""
    artifacts = await LocalRenderBackend().render(
        _request(
            format="md",
            layout="checklist",
            rows=[
                {"title": "Open item", "status": "To Do", "done": False},
                {"title": "Shipped | piped", "status": "Done", "done": True},
                {"title": "", "status": "", "done": False},
            ],
        )
    )
    text = artifacts[0].content.decode("utf-8")
    lines = text.splitlines()
    assert "- [ ] Open item (To Do)" in lines
    assert "- [x] Shipped \\| piped (Done)" in lines
    assert "- [ ] (untitled)" in lines
    assert not any("---" in line for line in lines)  # no table separator


async def test_xlsx_sanitizes_sheet_title():
    """openpyxl raises InvalidSheetTitle on []:*?/\\ — a title carrying user
    text (e.g. a guild named "My App: Dev") must render, not crash."""
    from io import BytesIO

    from openpyxl import load_workbook

    artifacts = await LocalRenderBackend().render(
        _request(format="xlsx", title="Tasks — My App: Dev [beta] a/b\\c *?")
    )
    sheet = load_workbook(BytesIO(artifacts[0].content)).active
    assert sheet.title == "Tasks — My App Dev beta abc"
    assert len(sheet.title) <= 31

    # A title reduced to nothing falls back to the item key.
    artifacts = await LocalRenderBackend().render(_request(format="xlsx", title=":::"))
    sheet = load_workbook(BytesIO(artifacts[0].content)).active
    assert sheet.title == "tasks"


async def test_xlsx_preserves_numeric_cells():
    """Neutralization must not coerce numbers to strings: ``-5`` looks like a
    formula trigger as text, but openpyxl can't infer a formula from an int,
    and a string cell would break sorting/arithmetic in the sheet."""
    from io import BytesIO

    from openpyxl import load_workbook

    artifacts = await LocalRenderBackend().render(
        _request(
            format="xlsx",
            columns=[
                {"key": "title", "label": "Task"},
                {"key": "count", "label": "Count"},
            ],
            rows=[{"title": "-starts with trigger", "count": -5}],
        )
    )
    sheet = load_workbook(BytesIO(artifacts[0].content)).active
    assert sheet.cell(row=2, column=1).value == "'-starts with trigger"
    assert sheet.cell(row=2, column=2).value == -5
    assert sheet.cell(row=2, column=2).data_type == "n"


async def test_file_template_interleaves_nested_lists():
    """A nested list must render directly beneath its parent item, not after
    all siblings — and the parent numbering must continue past the detour and
    an indented item, in the format the list chose."""
    import io

    from pypdf import PdfReader

    request = RenderRequest(
        guild_id=1,
        template_id="document",
        format="pdf",
        batch=(
            RenderItem(
                key="doc",
                data={
                    "title": "T",
                    "blocks": [
                        {
                            "type": "list",
                            "ordered": True,
                            "checklist": False,
                            "number_format": "upper-alpha",
                            "items": [
                                {"runs": [{"text": "ALPHA"}]},
                                {
                                    "runs": [{"text": "BRAVO"}],
                                    "children": [
                                        {
                                            "type": "list",
                                            "ordered": False,
                                            "checklist": False,
                                            "items": [
                                                {"runs": [{"text": "NESTEDBRAVO"}]}
                                            ],
                                        }
                                    ],
                                },
                                {
                                    "runs": [{"text": "CHARLIE"}],
                                    "spacing": {"left": 40},
                                },
                            ],
                        }
                    ],
                },
            ),
        ),
    )
    artifacts = await LocalRenderBackend().render(request)
    text = PdfReader(io.BytesIO(artifacts[0].content)).pages[0].extract_text()
    assert text.index("ALPHA") < text.index("BRAVO")
    assert text.index("BRAVO") < text.index("NESTEDBRAVO")
    assert text.index("NESTEDBRAVO") < text.index("CHARLIE")
    # Numbering survives the nested detour, in the letters the list chose.
    assert "C. CHARLIE" in text


async def test_file_pdf_prints_on_the_documents_page():
    """Its paper and margins, its page breaks, and its tables and indents
    measured against them, its margins equal on every side too; with none of
    its own, US Letter."""
    import io

    from pypdf import PdfReader

    def paragraph(text, **own):
        return {"type": "paragraph", "runs": [{"text": text}], **own}

    table = {"type": "table", "rows": [[[{"text": "L"}], [{"text": "R"}]]]}
    blocks = [
        paragraph("PLAIN"),
        paragraph("INDENTED", spacing={"left": 80}),
        {**table, "auto_fit": "contents"},
        {**table, "auto_fit": "window"},
        {"type": "pagebreak"},
        paragraph("NEXT"),
    ]
    page = {
        "pgSz": {"w": 16_838, "h": 11_906, "orient": "landscape"},
        "pgMar": {"top": 1440, "right": 720, "bottom": 720, "left": 720},
        "autoHyphenation": True,
    }

    async def pages(content=blocks, **data):
        request = RenderRequest(
            guild_id=1,
            template_id="document",
            format="pdf",
            batch=(
                RenderItem(key="doc", data={"title": "T", "blocks": content, **data}),
            ),
        )
        artifacts = await LocalRenderBackend().render(request)
        return PdfReader(io.BytesIO(artifacts[0].content)).pages

    def left(page) -> dict[str, list[float]]:
        """Where each word starts, in points from the page's left edge."""
        found: dict[str, list[float]] = {}

        def visit(text, cm, tm, _font, _size):
            if text.strip():
                x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                found.setdefault(text.strip(), []).append(round(x, 1))

        page.extract_text(visitor_text=visit)
        return found

    first, second = await pages(page=page, lang="en")
    assert [round(side) for side in first.mediabox[2:]] == [842, 595]
    at = left(first)
    assert at["PLAIN"] == [36]
    assert at["INDENTED"] == [36 + 55]
    # As narrow as what it holds, then two columns over the whole width.
    contents, window = at["R"]
    assert contents < 100 and window > 842 / 2
    # Too wide for the page, its columns share it as their longest lines do.
    row = [[{"text": first + " word" * n}] for first, n in (("ONE", 40), ("TWO", 120))]
    (wide,) = await pages([{"type": "table", "rows": [row], "auto_fit": "contents"}])
    two = min(x for words, at in left(wide).items() if "TWO" in words for x in at)
    # A quarter of it, and the space at the cell's edge.
    assert two - 72 == pytest.approx(468 / 4 + 11, abs=8)
    assert "NEXT" in second.extract_text()
    assert [round(s) for s in (await pages())[0].mediabox[2:]] == [612, 792]
    # Equal on every side, the page gives its margins back as one length,
    # which a resized table, like a picture, is measured against.
    inch = dict.fromkeys(("top", "right", "bottom", "left"), 1440)
    resized = {**table, "col_widths": [40, 40]}
    (even,) = await pages([paragraph("PLAIN"), resized], page={**page, "pgMar": inch})
    assert left(even)["PLAIN"] == [72]


async def test_file_pdf_degrades_missing_asset(monkeypatch, tmp_path):
    """Typst fails a compile on a missing image file, so an asset gone from
    storage must degrade its block, or its picture in a table cell, to alt
    text — not fail the export."""
    import io

    from pypdf import PdfReader

    from app.core.config import settings

    monkeypatch.setattr(settings, "UPLOADS_DIR", str(tmp_path))
    request = RenderRequest(
        guild_id=1,
        template_id="document",
        format="pdf",
        batch=(
            RenderItem(
                key="doc",
                data={
                    "title": "T",
                    "blocks": [
                        {"type": "image", "asset": "gone.png", "alt": "GONEALT"},
                        {
                            "type": "table",
                            "rows": [
                                [[{"picture": {"asset": "gone.png", "alt": "CELLALT"}}]]
                            ],
                        },
                        {
                            "type": "callout",
                            "variant": "note",
                            "color": "#64748b",
                            "blocks": [
                                {
                                    "type": "list",
                                    "bullet": {"symbol": "➢"},
                                    "items": [
                                        {
                                            "runs": [{"text": "OUTER"}],
                                            "children": [
                                                {
                                                    "type": "list",
                                                    "bullet": {"asset": "gone.png"},
                                                    "items": [
                                                        {"runs": [{"text": "INNER"}]}
                                                    ],
                                                }
                                            ],
                                        }
                                    ],
                                }
                            ],
                        },
                        {"type": "paragraph", "runs": [{"text": "AFTERWARDS"}]},
                    ],
                    "assets": [{"key": "gone.png", "name": "gone.png"}],
                },
            ),
        ),
    )
    artifacts = await LocalRenderBackend().render(request)
    text = PdfReader(io.BytesIO(artifacts[0].content)).pages[0].extract_text()
    assert "GONEALT" in text  # degraded to alt text
    assert "CELLALT" in text
    # A list's own bullet: one there is drawn, one gone is the usual one.
    assert "➢" in text and "INNER" in text
    assert "AFTERWARDS" in text  # rest of the file survived


async def test_word_shows_a_webp_and_its_bullet(monkeypatch, tmp_path, caplog):
    """Word holds no WebP: one in the page, and one a list has for its bullet,
    go in as a picture it can show; bytes that are no picture leave the alt
    text."""
    import io

    import docx
    from PIL import Image

    from app.core.config import settings
    from app.services.export.lexical import blocks_from_editor_state
    from app.services.storage import get_guild_storage
    from app.services.tenant import thumbnails

    monkeypatch.setattr(settings, "UPLOADS_DIR", str(tmp_path))
    webp = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(webp, format="WEBP")
    stored = {"pic.webp": webp.getvalue(), "broken.webp": webp.getvalue()[:40]}
    for name, data in stored.items():
        get_guild_storage(1).write(name, data, content_type="image/webp")
    images = [
        {"type": "image", "src": f"/uploads/1/{name}", "altText": name}
        for name in stored
    ]
    bulleted = {
        "type": "list",
        "listType": "bullet",
        "$": {"bullet": {"src": "/uploads/1/pic.webp"}},
        "children": [{"type": "listitem", "children": []}],
    }
    blocks, assets = blocks_from_editor_state(
        {"root": {"type": "root", "children": [*images, bulleted]}}, guild_id=1
    )
    request = RenderRequest(
        guild_id=1,
        template_id="document",
        format="docx",
        batch=(
            RenderItem(
                key="doc", data={"title": "", "blocks": blocks, "assets": assets}
            ),
        ),
    )
    try:
        (artifact,) = await LocalRenderBackend().render(request)
    finally:
        thumbnails.shutdown()
    document = docx.Document(io.BytesIO(artifact.content))
    shown, broken, _listed = document.paragraphs
    assert len(shown._p.xpath(".//pic:pic")) == 1
    assert broken.text == "broken.webp"
    assert "picture_not_drawn_for_word broken.webp" in caplog.text
    types = [
        image.content_type
        for part in (document.part, document.part.numbering_part)
        for image in part.related_parts.values()
        if image.content_type.startswith("image/")
    ]
    assert types == ["image/jpeg", "image/jpeg"]


def _in_a_table_cell(picture: dict) -> dict:
    """``picture`` in a table's one cell, its column 100px wide."""
    cell = {
        "type": "tablecell",
        "children": [{"type": "paragraph", "children": [picture]}],
    }
    row = {"type": "tablerow", "children": [cell]}
    return {"type": "table", "colWidths": [100], "children": [row]}


async def test_file_pdf_draws_a_formatted_picture():
    """A picture bordered, see-through, shadowed, turned and flipped compiles
    as its picture inside the SVG frame drawn around it, in a table cell
    too; and one a list has for its bullet, beside its item."""
    import io

    from PIL import Image
    from pypdf import PdfReader

    from app.services.export.lexical import blocks_from_editor_state

    picture, bullet = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(picture, format="PNG")
    Image.new("RGB", (20, 20), "blue").save(bullet, format="PNG")
    look = {"outline": "#00ff00", "dash": "dash", "fillOpacity": 0.5}
    turn = {"rotation": 45, "flipHorizontal": True}
    blocks, _assets = blocks_from_editor_state(
        {
            "root": {
                "type": "root",
                "children": [
                    *(
                        {"type": "image", "src": "/uploads/1/pic.png", "$": state}
                        for state in (look | {"shadow": True}, turn)
                    ),
                    _in_a_table_cell(
                        {"type": "image", "src": "/uploads/1/pic.png", "$": look | turn}
                    ),
                    {
                        "type": "list",
                        "listType": "bullet",
                        "$": {"bullet": {"src": "/uploads/1/dot.png"}},
                        "children": [{"type": "listitem", "children": []}],
                    },
                ],
            }
        },
        guild_id=1,
    )
    assert blocks[0]["frame"] and blocks[1]["frame"] is None
    request = RenderRequest(
        guild_id=1,
        template_id="document",
        format="pdf",
        batch=(
            RenderItem(
                key="doc",
                data={"title": "T", "blocks": blocks},
                assets_inline={
                    "pic.png": picture.getvalue(),
                    "dot.png": bullet.getvalue(),
                },
            ),
        ),
    )
    artifacts = await LocalRenderBackend().render(request)
    assert len(PdfReader(io.BytesIO(artifacts[0].content)).pages[0].images) == 4


async def test_file_pdf_stretches_only_an_unlocked_picture():
    """Unlocked, a picture is drawn at the width and height it was given; a
    locked one at its width, its height from its proportions, whatever
    height it still keeps; one in a table cell no wider than the cell."""
    import io
    import re

    from PIL import Image
    from pypdf import PdfReader

    from app.services.export.lexical import blocks_from_editor_state

    picture = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(picture, format="PNG")
    sized = {"type": "image", "src": "/uploads/1/pic.png", "width": 200, "height": 50}
    unlocked = sized | {"$": {"lockAspect": False}}
    blocks, _assets = blocks_from_editor_state(
        {
            "root": {
                "type": "root",
                "children": [unlocked, sized, _in_a_table_cell(unlocked)],
            }
        },
        guild_id=1,
    )
    request = RenderRequest(
        guild_id=1,
        template_id="document",
        format="pdf",
        batch=(
            RenderItem(
                key="doc",
                data={"title": "T", "blocks": blocks},
                assets_inline={"pic.png": picture.getvalue()},
            ),
        ),
    )
    artifacts = await LocalRenderBackend().render(request)
    page = PdfReader(io.BytesIO(artifacts[0].content)).pages[0]
    drawn = re.findall(
        r"(\S+) 0 0 (\S+) \S+ \S+ cm\s*/\S+ Do", page.get_contents().get_data().decode()
    )
    # 200 by 50 px at the page's 11pt for 16px; locked, the picture's 2:1; in
    # the cell, as wide as its 100px less 16.5px a side, at 4:1.
    sizes = [tuple(float(side) * 16 / 11 for side in size) for size in drawn]
    assert sizes == [
        pytest.approx(size, abs=0.01) for size in ((200, 50), (200, 100), (67, 16.75))
    ]


async def test_file_pdf_sets_lines_as_the_page_does():
    """A paragraph's lines are 28px apart and 24px over the next, at 11pt for
    16px, and one with no words is a blank line."""
    import io

    from pypdf import PdfReader

    words = [
        [{"text": "ONE"}, {"text": "\n"}, {"text": "TWO"}],
        [],
        [{"text": "THREE"}],
    ]
    blocks = [{"type": "paragraph", "runs": runs} for runs in words]
    request = RenderRequest(
        guild_id=1,
        template_id="document",
        format="pdf",
        batch=(RenderItem(key="doc", data={"title": "T", "blocks": blocks}),),
    )
    artifacts = await LocalRenderBackend().render(request)
    down: dict[str, float] = {}

    def visit(text, cm, tm, _font, _size):
        down.setdefault(text.strip(), tm[5] * cm[3] + cm[5])

    PdfReader(io.BytesIO(artifacts[0].content)).pages[0].extract_text(
        visitor_text=visit
    )
    assert down["ONE"] - down["TWO"] == pytest.approx(28 * 11 / 16, abs=0.01)
    assert down["TWO"] - down["THREE"] == pytest.approx(2 * 52 * 11 / 16, abs=0.01)


async def test_file_pdf_carries_a_tall_widget_over_pages():
    """A widget's picture fills the text's width; one taller than a page goes
    on over the next, a page's height at a time."""
    import io
    import re

    from PIL import Image
    from pypdf import PdfReader

    from app.services.export.lexical import blocks_from_editor_state

    picture = io.BytesIO()
    Image.new("RGB", (100, 500), "red").save(picture, format="PNG")
    widget = {"type": "widget", "widget": {"id": "w1", "title": "Tall"}}
    blocks, _assets = blocks_from_editor_state(
        {"root": {"type": "root", "children": [widget]}},
        guild_id=1,
        pictures={"w1": "/uploads/1/tall.png"},
    )
    page = {
        "pgSz": {"w": 12_240, "h": 15_840},
        "pgMar": dict.fromkeys(("top", "right", "bottom", "left"), 1440),
    }
    request = RenderRequest(
        guild_id=1,
        template_id="document",
        format="pdf",
        batch=(
            RenderItem(
                key="doc",
                data={"title": "", "blocks": blocks, "page": page},
                assets_inline={"tall.png": picture.getvalue()},
            ),
        ),
    )
    artifacts = await LocalRenderBackend().render(request)
    drawn = [
        re.findall(
            r"(\S+) 0 0 (\S+) 72 (\S+) cm\s*/\S+ Do",
            p.get_contents().get_data().decode(),
        )
        for p in PdfReader(io.BytesIO(artifacts[0].content)).pages
    ]
    # 100 by 500 px across 6.5 inches is 32.5 inches tall: its top at the top
    # of the text on the first page, and 9 inches higher on each after.
    assert drawn == [[("468", "2340", str(720 + 648 * k - 2340))] for k in range(4)]


async def test_file_pdf_repeats_a_table_widgets_header_on_each_page():
    """A table widget is a table under its title, its header row heading each
    page it runs onto."""
    import io

    from pypdf import PdfReader

    from app.services.export.lexical import blocks_from_editor_state

    widget = {"type": "widget", "widget": {"id": "w1", "title": "Orders"}}
    table = {
        "columns": [{"label": "Order", "end": False}, {"label": "Total", "end": True}],
        "rows": [[f"Order {n}", f"{n}.00"] for n in range(120)],
    }
    blocks, _assets = blocks_from_editor_state(
        {"root": {"type": "root", "children": [widget]}},
        guild_id=1,
        tables={"w1": table},
    )
    request = RenderRequest(
        guild_id=1,
        template_id="document",
        format="pdf",
        batch=(RenderItem(key="doc", data={"title": "", "blocks": blocks}),),
    )
    artifacts = await LocalRenderBackend().render(request)
    # Spaces left out: a reader of the PDF's text puts some inside words.
    pages = [
        ["".join(line.split()) for line in page.extract_text().split("\n")]
        for page in PdfReader(io.BytesIO(artifacts[0].content)).pages
    ]
    assert len(pages) > 1
    assert pages[0][:2] == ["Orders", "OrderTotal"]
    assert all(lines[0] == "OrderTotal" for lines in pages[1:])


async def test_tabular_formats_skip_template_resolution():
    """A csv/xlsx render must not require a .typ template — the payload's
    columns/rows are the whole input."""
    req = RenderRequest(
        guild_id=1,
        template_id="no-such-template",
        format="csv",
        batch=(
            RenderItem(
                key="tasks",
                data={"columns": [{"key": "title", "label": "Task"}], "rows": []},
            ),
        ),
    )
    artifacts = await LocalRenderBackend().render(req)
    assert artifacts[0].content_type.startswith("text/csv")


async def test_data_table_template_renders_payload_columns():
    """The generic template's whole point: the column set (labels, order,
    numeric cells) comes from the payload, no bespoke .typ per source."""
    import io

    from pypdf import PdfReader

    request = RenderRequest(
        guild_id=1,
        template_id="data-table",
        format="pdf",
        batch=(
            RenderItem(
                key="counters",
                data={
                    "title": "Party Resources",
                    "subtitle": "unit test",
                    "footer": "counters export",
                    "description": "Session 12 snapshot",
                    "columns": [
                        {"key": "title", "label": "Counter", "width": "2fr"},
                        {"key": "count", "label": "Count"},
                        {"key": "max", "label": "Max"},
                    ],
                    "rows": [
                        {"title": "Torches", "count": 5, "max": 10},
                        {"title": "Rations", "count": 2.5, "max": ""},
                    ],
                },
            ),
        ),
    )
    artifacts = await LocalRenderBackend().render(request)
    assert artifacts[0].content.startswith(b"%PDF")
    # Compare space-insensitively: pypdf's naive extraction inserts a space at
    # Outfit-kerned pairs (``Torches`` -> ``T orches``); the render is correct.
    text = PdfReader(io.BytesIO(artifacts[0].content)).pages[0].extract_text()
    packed = text.replace(" ", "")
    assert "PartyResources" in packed
    assert "Session12snapshot" in packed
    assert "Counter" in packed and "Torches" in packed
    assert "2.5" in packed  # numeric cells render as text


async def test_data_table_template_survives_hostile_text_and_empty_rows():
    """sys.inputs guard holds for the generic template too: Typst markup in
    user strings stays data, and zero rows still compile."""
    hostile = RenderRequest(
        guild_id=1,
        template_id="data-table",
        format="pdf",
        batch=(
            RenderItem(
                key="q",
                data={
                    "title": '#import "x.typ"; *bold* [',
                    "description": "#eval(1+1) ]] $ broken math",
                    "columns": [{"key": "title", "label": "*"}],
                    "rows": [{"title": "#sys.inputs ["}],
                },
            ),
        ),
    )
    artifacts = await LocalRenderBackend().render(hostile)
    assert artifacts[0].content.startswith(b"%PDF")

    empty = RenderRequest(
        guild_id=1,
        template_id="data-table",
        format="pdf",
        batch=(RenderItem(key="q", data={"title": "T", "columns": [], "rows": []}),),
    )
    artifacts = await LocalRenderBackend().render(empty)
    assert artifacts[0].content.startswith(b"%PDF")


async def test_report_pdf_embeds_outfit_font():
    """Reports render in Outfit (the web UI's typeface), bundled and staged via
    font_paths — so the PDF matches the app and doesn't depend on host fonts.
    A subset per weight is embedded as ``<TAG>+Outfit-<Weight>``."""
    import re

    artifacts = await LocalRenderBackend().render(_request())
    base_fonts = re.findall(rb"/BaseFont\s*/([A-Za-z0-9+\-]+)", artifacts[0].content)
    families = {name.decode().split("+", 1)[-1] for name in base_fonts}
    # Regular body + bold headers/labels both come from the bundled Outfit cuts.
    assert "Outfit-Regular" in families
    assert "Outfit-Bold" in families


async def test_document_pdf_draws_its_fonts_in_their_stand_ins():
    """A document's theme fonts, a run's font and a table cell's are drawn
    in the bundled fonts that stand in for them, with paragraphs in their own
    spacing and alignment, a table cell's too; the page's band stays Outfit."""
    import re

    spacing = {"line": 2, "before": 16, "after": 8}
    request = RenderRequest(
        guild_id=1,
        template_id="document",
        format="pdf",
        batch=(
            RenderItem(
                key="doc",
                data={
                    "title": "T",
                    "theme": {
                        "name": "Classic",
                        "colors": {"primary": "#1f3a5f"},
                        "fonts": {"heading": "Georgia", "body": "Times New Roman"},
                    },
                    "blocks": [
                        {
                            "type": "heading",
                            "level": 2,
                            "runs": [{"text": "H"}],
                            "align": "center",
                        },
                        {
                            "type": "paragraph",
                            "runs": [{"text": "Body"}],
                            "spacing": spacing,
                            "align": "justify",
                        },
                        {
                            "type": "paragraph",
                            "runs": [
                                {"text": "Sans", "font": "Arial"},
                                {"text": "Wide", "font": "Verdana"},
                                {"text": "Humanist", "font": "Trebuchet MS"},
                                {"text": "Office", "font": "Calibri"},
                                {"text": "Bookish", "font": "Cambria"},
                                {"text": "Geometric", "font": "Century Gothic"},
                                {"text": "Offered", "font": "Lora"},
                            ],
                        },
                        {
                            "type": "list",
                            "checklist": True,
                            "items": [{"runs": [{"text": "Box"}], "spacing": spacing}],
                        },
                        {
                            "type": "table",
                            "rows": [
                                [
                                    [
                                        {"text": "Cell"},
                                        {"text": "\n", "paragraph": True},
                                        {"text": "Spaced"},
                                    ]
                                ]
                            ],
                            "styles": [[{"fontFamily": "Courier New"}]],
                            "cell_paragraphs": [
                                [[{}, {"spacing": spacing, "align": "right"}]]
                            ],
                        },
                    ],
                },
            ),
        ),
    )
    artifacts = await LocalRenderBackend().render(request)
    base_fonts = re.findall(rb"/BaseFont\s*/([A-Za-z0-9+\-]+)", artifacts[0].content)
    families = {name.decode().split("+", 1)[-1].split("-")[0] for name in base_fonts}
    assert {
        "Gelasio",
        "Tinos",
        "Arimo",
        "Cousine",
        "DejaVuSans",
        "FiraSans",
        "Carlito",
        "Caladea",
        "TeXGyreAdventorUnkerned",
        "Lora",
    } <= families


async def test_file_pdf_draws_callouts_columns_and_merged_cells(monkeypatch):
    """The two block shapes that nest — a callout holding blocks, a table
    whose cells span — a table whose cells are formatted, and a shape in a
    column compile, and their words are all on the page."""
    import io

    from pypdf import PdfReader

    from app.services import editor_engine

    monkeypatch.setattr(
        editor_engine,
        "draw_shapes",
        lambda shapes: [
            {
                "shape": "star5",
                "open": False,
                "ink": "#FFFFFF",
                "paths": [{"d": "M0 0L120 0L60 80Z", "fill": "norm", "stroke": True}],
                "markers": [],
                "text": {"left": 0, "top": 0, "right": 120, "bottom": 80},
                "bounds": {"x": -1, "y": -1, "width": 122, "height": 82},
            }
        ],
    )

    request = RenderRequest(
        guild_id=1,
        template_id="document",
        format="pdf",
        batch=(
            RenderItem(
                key="doc",
                data={
                    "title": "T",
                    "blocks": [
                        {
                            "type": "callout",
                            "variant": "warning",
                            "blocks": [
                                {
                                    "type": "paragraph",
                                    "runs": [{"text": "CALLOUTBODY"}],
                                },
                                {
                                    "type": "callout",
                                    "variant": "tip",
                                    "blocks": [
                                        {
                                            "type": "paragraph",
                                            "runs": [{"text": "INNERTIP"}],
                                        }
                                    ],
                                },
                            ],
                        },
                        {
                            "type": "table",
                            "rows": [
                                [[{"text": "WIDEHEAD"}]],
                                [[{"text": "LEFTCELL"}], [{"text": "RIGHTCELL"}]],
                            ],
                            "spans": [[[2, 1]], [[1, 1], [1, 1]]],
                            "width": 2,
                        },
                        {
                            "type": "table",
                            "rows": [
                                [[{"text": "HEADCELL"}], [{"text": "PLAIN"}]],
                                [
                                    [{"text": "STYLED"}],
                                    [
                                        {"text": "☑ ", "checked": True},
                                        {"text": "WIDE"},
                                    ],
                                ],
                            ],
                            "styles": [
                                [{"bold": True, "fill": "#f2f3f5"}, {}],
                                [
                                    {
                                        "italic": True,
                                        "underline": True,
                                        "color": "#123456",
                                        "fill": "#fff7cc",
                                        "align": "right",
                                        "valign": "middle",
                                        "fontSize": 18,
                                        "border": {
                                            "top": {
                                                "style": "dashed",
                                                "color": "#ff0000",
                                            },
                                            "left": {
                                                "style": "double",
                                                "color": "#000000",
                                            },
                                            "right": {
                                                "style": "none",
                                                "color": "#000000",
                                            },
                                        },
                                    },
                                    {},
                                ],
                            ],
                            "header_rows": 1,
                            "col_widths": [120, 900],
                        },
                        {"type": "drawing", "data": '{"elements":[]}'},
                        {
                            "type": "columns",
                            "widths": [25, 75],
                            "columns": [
                                [
                                    {
                                        "type": "paragraph",
                                        "runs": [{"text": "NARROWCOL"}],
                                    }
                                ],
                                [
                                    {
                                        "type": "paragraph",
                                        "runs": [{"text": "WIDECOL"}],
                                    },
                                    {
                                        "type": "shape",
                                        "shape": "star5",
                                        "width": 120,
                                        "height": 80,
                                        "fill": "#155dfc",
                                        "outline": None,
                                        # Turned, dashed and shadowed.
                                        "outlineWidth": 1.5,
                                        "dash": "dash",
                                        "dashes": "6 4.5",
                                        "rotation": 30,
                                        "flipHorizontal": False,
                                        "flipVertical": False,
                                        "fillOpacity": 0.5,
                                        "shadow": {
                                            "x": 3,
                                            "y": 3,
                                            "blur": 4,
                                            "opacity": 0.4,
                                        },
                                        "alt": "",
                                        "blocks": [
                                            {
                                                "type": "paragraph",
                                                "runs": [{"text": "SHAPEWORDS"}],
                                            }
                                        ],
                                    },
                                ],
                            ],
                        },
                    ],
                },
            ),
        ),
    )
    artifacts = await LocalRenderBackend().render(request)
    page = PdfReader(io.BytesIO(artifacts[0].content)).pages[0]
    left: dict[str, float] = {}
    text = page.extract_text(
        visitor_text=lambda words, cm, tm, *_: left.setdefault(
            words.strip(), tm[4] * cm[0] + cm[4]
        )
    )
    # Columns nobody resized share the page evenly, as the editor draws them,
    # their words 16.5px in.
    middle = float(page.mediabox.width) / 2
    assert left["RIGHTCELL"] == pytest.approx(middle + 16.5 * 11 / 16, abs=0.1)
    for word in (
        "CALLOUTBODY",
        "INNERTIP",
        "WIDEHEAD",
        "LEFTCELL",
        "RIGHTCELL",
        "HEADCELL",
        "STYLED",
        "SHAPEWORDS",
    ):
        assert word in text


async def test_brand_fonts_draw_in_a_pdf_and_embed_in_word(monkeypatch):
    """A brand's uploaded font, a WOFF2 here, draws the PDF's text set in it
    and is embedded in the Word file under its brand name, beside the app's
    own Outfit; an upload that is not a font leaves its text in Outfit."""
    import io
    import re
    import zipfile

    from docx.oxml import parse_xml
    from fontTools.ttLib import TTFont

    from app.services.export import local_backend

    upload = io.BytesIO()
    font = TTFont(local_backend.FONTS_DIR / "Cousine-Regular.ttf")
    font.flavor = "woff2"
    font.save(upload)
    blobs = {"brand-font-a.woff2": upload.getvalue(), "brand-font-b.ttf": b"no font"}
    monkeypatch.setattr(
        local_backend, "_blob_reader", lambda guild_id: blobs.__getitem__
    )
    data = {
        "title": "T",
        "blocks": [
            {
                "type": "paragraph",
                "runs": [
                    {"text": "Mono ", "font": "Acme Mono"},
                    {"text": "App ", "font": "Outfit"},
                    {"text": "Broken", "font": "Acme Broken"},
                ],
            }
        ],
        "fonts": [
            {"name": "Acme Mono", "key": "brand-font-a.woff2"},
            {"name": "Acme Broken", "key": "brand-font-b.ttf"},
        ],
    }
    pdf, word = await LocalRenderBackend().render(
        RenderRequest(
            guild_id=1,
            template_id="document",
            format="pdf",
            batch=(
                RenderItem(key="pdf", data=data),
                RenderItem(key="word", data=data, format="docx"),
            ),
        )
    )
    base_fonts = re.findall(rb"/BaseFont\s*/([A-Za-z0-9+\-]+)", pdf.content)
    assert any(b"Cousine" in name for name in base_fonts)

    package = zipfile.ZipFile(io.BytesIO(word.content))
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    table = parse_xml(package.read("word/fontTable.xml"))
    embeds = {
        entry.get(f"{{{ns['w']}}}name"): [e.tag.split("}")[1] for e in entry]
        for entry in table.findall("w:font", ns)
        if entry.find("w:embedRegular", ns) is not None
    }
    assert embeds == {
        "Acme Mono": ["embedRegular"],
        "Outfit": ["embedRegular", "embedBold"],
    }
    assert b"embedTrueTypeFonts" in package.read("word/settings.xml")
    # Read back as Word does: the key's bytes in reverse undo the first 32.
    rels = parse_xml(package.read("word/_rels/fontTable.xml.rels"))
    targets = {rel.get("Id"): rel.get("Target") for rel in rels}
    mono = table.find("w:font[@w:name='Acme Mono']/w:embedRegular", ns)
    rid = mono.get(
        "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    )
    key = bytes.fromhex(mono.get(f"{{{ns['w']}}}fontKey").strip("{}").replace("-", ""))
    data = package.read(f"word/{targets[rid]}")
    font = bytes(b ^ key[::-1][i % 16] for i, b in enumerate(data[:32])) + data[32:]
    assert TTFont(io.BytesIO(font))["name"].getDebugName(1) == "Acme Mono"


def _wrapping(lines: int) -> RenderRequest:
    """``lines`` short paragraphs, then a picture at the left edge with the
    text beside it, and one behind the text."""
    import io

    from PIL import Image

    from app.services.export.lexical import blocks_from_editor_state

    pictures = {}
    for name, color in (("beside.png", "red"), ("behind.png", "blue")):
        picture = io.BytesIO()
        Image.new("RGB", (200, 300), color).save(picture, format="PNG")
        pictures[name] = picture.getvalue()

    def paragraph(*children):
        return {"type": "paragraph", "children": list(children)}

    def text(words):
        return {"type": "text", "text": words}

    def wrapped(name, wrap):
        src = f"/uploads/1/{name}"
        return {"type": "image", "src": src, "width": 200, "$": {"wrap": wrap}}

    words = "Lorem ipsum dolor sit amet, consectetur adipiscing elit. " * 12
    blocks, _assets = blocks_from_editor_state(
        {
            "root": {
                "type": "root",
                "children": [
                    *(paragraph(text(f"Line {n}")) for n in range(lines)),
                    paragraph(
                        wrapped("beside.png", {"mode": "left"}),
                        text("BESIDE " + words),
                    ),
                    paragraph(text("AFTER")),
                    paragraph(
                        wrapped("behind.png", {"mode": "behind", "x": 20, "y": 0}),
                        text("OVER"),
                    ),
                ],
            }
        },
        guild_id=1,
    )
    return RenderRequest(
        guild_id=1,
        template_id="document",
        format="pdf",
        batch=(
            RenderItem(
                key="doc",
                data={"title": "T", "blocks": blocks},
                assets_inline=pictures,
            ),
        ),
    )


async def test_file_pdf_wraps_text_with_the_vendored_package_alone():
    """The wrap is drawn by the package under templates/packages, which
    never loads another: Typst's package cache stays empty. The worker that
    renders has no environment, so its cache is under the account's home."""
    import io
    import os
    import pwd
    from pathlib import Path

    from pypdf import PdfReader

    cache = Path(pwd.getpwuid(os.getuid()).pw_dir, ".cache", "typst", "packages")
    if cache.exists():
        pytest.skip("Typst's package cache is not empty to begin with")
    artifacts = await LocalRenderBackend().render(_wrapping(0))
    (page,) = PdfReader(io.BytesIO(artifacts[0].content)).pages
    text = page.extract_text()
    assert text.index("BESIDE") < text.index("AFTER") < text.index("OVER")
    assert len(page.images) == 2
    assert not cache.exists()


async def test_file_pdf_starts_a_wrap_on_the_next_page_when_it_lacks_room():
    import io

    from pypdf import PdfReader

    artifacts = await LocalRenderBackend().render(_wrapping(19))
    first, second = PdfReader(io.BytesIO(artifacts[0].content)).pages
    assert "Line 18" in first.extract_text()
    assert "BESIDE" not in first.extract_text()
    assert (len(first.images), len(second.images)) == (0, 2)
    assert "BESIDE" in second.extract_text()


async def test_file_pdf_carries_a_list_on_under_the_picture_beside_it():
    import io

    from pypdf import PdfReader

    request = _wrapping(0)
    data = request.batch[0].data
    picture = next(b for b in data["blocks"] if b.get("wrap", {}).get("mode") == "left")
    items = [{"runs": [{"text": f"Item {n}"}]} for n in range(30)]
    data["blocks"] = [{**picture, "count": 1}, {"type": "list", "items": items}]
    artifacts = await LocalRenderBackend().render(request)
    (page,) = PdfReader(io.BytesIO(artifacts[0].content)).pages
    lefts = []

    def visit(text, cm, tm, _font, _size):
        if "Item" in text:
            lefts.append(tm[4] * cm[0] + cm[4])

    page.extract_text(visitor_text=visit)
    assert len(lefts) == 30
    assert lefts[0] > lefts[-1]


async def test_word_embeds_the_copy_of_a_photo_turned_upright(monkeypatch, tmp_path):
    """A photo kept with an upright copy goes into a Word file as that copy:
    Word lays a picture out by its pixels and never turns it as its camera
    said to. One without a copy goes in as it was sent."""
    import io
    import zipfile

    from PIL import Image

    from app.core.config import settings
    from app.services.export.lexical import blocks_from_editor_state
    from app.services.storage import get_guild_storage
    from app.services.tenant.attachments import picture_copies

    monkeypatch.setattr(settings, "UPLOADS_DIR", str(tmp_path))
    storage = get_guild_storage(1)
    for key, size in (
        ("photo.jpg", (300, 100)),
        (picture_copies("photo.jpg")[0], (100, 300)),
        ("plain.jpg", (200, 100)),
    ):
        out = io.BytesIO()
        Image.new("RGB", size).save(out, format="JPEG")
        storage.write(key, out.getvalue())
    blocks, assets = blocks_from_editor_state(
        {
            "root": {
                "type": "root",
                "children": [
                    {"type": "image", "src": f"/uploads/1/{name}"}
                    for name in ("photo.jpg", "plain.jpg")
                ],
            }
        },
        guild_id=1,
    )
    data = {"title": "T", "blocks": blocks, "assets": assets}

    [word] = await LocalRenderBackend().render(
        RenderRequest(
            guild_id=1,
            template_id="document",
            format="pdf",
            batch=(RenderItem(key="word", data=data, format="docx"),),
        )
    )

    package = zipfile.ZipFile(io.BytesIO(word.content))
    sizes = {
        Image.open(io.BytesIO(package.read(name))).size
        for name in package.namelist()
        if name.startswith("word/media/")
    }
    assert sizes == {(100, 300), (200, 100)}


def _part(part, pages, *runs):
    return {
        "type": "headerfooter",
        "part": part,
        "pages": pages,
        "blocks": [{"type": "paragraph", "runs": list(runs)}],
    }


async def test_file_pdf_prints_its_own_headers_and_footers():
    """Each page has the header and the footer that are for it, and the app
    adds none of its own; a tall one takes its room from the text."""
    import io

    from pypdf import PdfReader

    lines = [{"type": "paragraph", "runs": [{"text": f"Line{n}."}]} for n in range(60)]
    number = ({"text": "", "field": "PAGE"}, {"text": "/"})
    parts = [
        _part("header", "default", {"text": "ODD"}),
        _part("header", "even", {"text": "EVEN"}),
        _part("header", "first", *[{"text": "\n"}] * 9, {"text": "COVER"}),
        _part("footer", "default", *number, {"text": "", "field": "NUMPAGES"}),
        # A picture stays in the line; one gone from storage is its alt text.
        _part(
            "footer",
            "even",
            {"picture": {"type": "image", "asset": "gone.png", "alt": "Logo"}},
            {"text": "", "field": "FILENAME"},
        ),
    ]
    page = {"titlePg": True, "evenAndOddHeaders": True, "pgNumType": {"start": 5}}

    async def pages(blocks):
        data = {
            "title": "Plan",
            "footer": "X",
            "brand": {"name": "Acme"},
            "assets": [{"key": "gone.png", "name": "gone.png"}],
        }
        artifacts = await LocalRenderBackend().render(
            RenderRequest(
                guild_id=1,
                template_id="document",
                format="pdf",
                batch=(
                    RenderItem(
                        key="doc", data={**data, "page": page, "blocks": blocks}
                    ),
                ),
            )
        )
        reader = PdfReader(io.BytesIO(artifacts[0].content))
        return ["".join(each.extract_text().split()) for each in reader.pages]

    bare = await pages(lines)
    assert bare[0].startswith("Line0.") and bare[0].endswith(".")
    cover, even, odd, *_ = drawn = await pages([*lines, *parts])
    assert "COVER" in cover and "ODD" not in cover
    assert cover.count("Line") < bare[0].count("Line") == even.count("Line")
    assert "EVEN" in even and "LogoPlan" in even and "ODD" not in even
    assert "ODD" in odd and f"7/{len(drawn)}" in odd
    assert "Acme" not in "".join(drawn)


@pytest.mark.parametrize(
    "spacing",
    [{}, {"before": 0, "after": 11, "line": 1.1}, {"before": 30, "left": 40}],
)
async def test_file_pdf_puts_a_footnote_at_the_foot_of_its_numbers_page(spacing):
    """Wherever on the page the line with its number falls, the last of the
    page too, and in the first lines of a paragraph kept with the next."""
    import io

    from pypdf import PdfReader

    blocks = []
    for n in range(150):
        note = {
            "type": "paragraph",
            "runs": [{"text": f"Note{n}. " * (n % 4 * 12 + 1)}],
        }
        runs = [
            {"text": f"Text{n}. "},
            {"text": "", "footnote": [note]},
            {"text": "word " * (n * 37 % 90)},
        ]
        blocks.append({"type": "paragraph", "runs": runs, "spacing": spacing})
    artifacts = await LocalRenderBackend().render(
        RenderRequest(
            guild_id=1,
            template_id="document",
            format="pdf",
            batch=(RenderItem(key="doc", data={"title": "Plan", "blocks": blocks}),),
        )
    )
    pages = [
        page.extract_text()
        for page in PdfReader(io.BytesIO(artifacts[0].content)).pages
    ]
    for n in range(150):
        (page,) = [page for page in pages if f"Text{n}." in page]
        assert page.count(f"Note{n}.") == n % 4 * 12 + 1
        assert page.index(f"Text{n}.") < page.index(f"Note{n}.")


async def test_file_pdf_keeps_a_paragraphs_space_after_out_of_its_other_pages():
    """It comes after the last line, and takes no room from a page before."""
    import io

    from pypdf import PdfReader

    async def first_page(spacing: dict) -> str:
        runs = [{"text": "word " * 1500}]
        blocks = [{"type": "paragraph", "runs": runs, "spacing": spacing}]
        artifacts = await LocalRenderBackend().render(
            RenderRequest(
                guild_id=1,
                template_id="document",
                format="pdf",
                batch=(
                    RenderItem(key="doc", data={"title": "Plan", "blocks": blocks}),
                ),
            )
        )
        return PdfReader(io.BytesIO(artifacts[0].content)).pages[0].extract_text()

    assert await first_page({"after": 300}) == await first_page({})
