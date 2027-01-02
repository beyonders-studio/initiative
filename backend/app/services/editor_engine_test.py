"""The document editor on the server: a state read back is the document
written, and a room can hold it."""

import copy
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from pycrdt import Doc, Map

from app.core.messages import FileMessages
from app.services import editor_engine
from app.services.editor_engine import EditorError

# The editor is built from frontend/, which test selection cannot see.
pytestmark = pytest.mark.always

_ELEMENT = {"direction": "ltr", "format": "", "indent": 0, "version": 1}


def _text(text: str, format: int = 0) -> dict:
    return {"type": "text", "text": text, "format": format, "version": 1}


def _paragraph(*children: dict) -> dict:
    return {"type": "paragraph", "children": list(children), **_ELEMENT}


def _document(*blocks: dict) -> dict:
    return {"root": {"type": "root", "children": list(blocks), **_ELEMENT}}


def _without_defaults(value):
    """A document as it reads, whichever way it spells a default."""
    if isinstance(value, dict):
        return {
            key: _without_defaults(item)
            for key, item in value.items()
            if item not in (0, "", None, False, "normal") or item is True
        }
    if isinstance(value, list):
        return [_without_defaults(item) for item in value]
    return value


DOCUMENT = _document(
    {"type": "heading", "tag": "h1", "children": [_text("Title")], **_ELEMENT},
    _paragraph(
        _text("Plain, "),
        _text("bold", 1),
        {
            "type": "link",
            "url": "https://example.com",
            "children": [_text("a link")],
            **_ELEMENT,
        },
    ),
    {
        "type": "list",
        "listType": "check",
        "start": 1,
        "tag": "ul",
        "children": [
            {
                "type": "listitem",
                "value": 1,
                "checked": True,
                "children": [_text("done")],
                **_ELEMENT,
            }
        ],
        **_ELEMENT,
    },
    {
        "type": "callout",
        "variant": "info",
        "collapsed": False,
        "children": [_paragraph(_text("Inside a callout"))],
        **_ELEMENT,
    },
    _paragraph({"type": "mention", "mentionUserId": 7, "version": 1}),
    {"type": "quote", "children": [_text("A quote")], **_ELEMENT},
    # Highlighted into tokens, as the browser stores it.
    {
        "type": "code",
        "language": "python",
        "children": [
            {**_text("print"), "type": "code-highlight", "highlightType": "keyword"},
            {**_text("("), "type": "code-highlight", "highlightType": "punctuation"},
            {**_text(")"), "type": "code-highlight", "highlightType": "punctuation"},
        ],
        **_ELEMENT,
    },
    {
        "type": "table",
        "children": [
            {
                "type": "tablerow",
                "children": [
                    {
                        "type": "tablecell",
                        "headerState": 1,
                        "colSpan": 1,
                        "rowSpan": 1,
                        "children": [_paragraph(_text("cell"))],
                        **_ELEMENT,
                    }
                ],
                **_ELEMENT,
            }
        ],
        **_ELEMENT,
    },
    {"type": "horizontalrule", "version": 1},
    _paragraph(
        {
            "type": "image",
            "src": "/uploads/picture.png",
            "altText": "a picture",
            "width": 0,
            "height": 0,
            "maxWidth": 500,
            "showCaption": True,
            "caption": {"editorState": _document(_paragraph(_text("A caption")))},
            # Its format, as node state (`format-state.ts`).
            "$": {
                "outline": "#ff0000",
                "fillOpacity": 0.5,
                "rotation": 90,
                "flipHorizontal": True,
            },
            "version": 1,
        },
        {"type": "excalidraw", "data": "[]", "width": 0, "version": 1},
        {
            "type": "shape",
            "shape": "star5",
            "width": 120,
            "height": 80,
            "fill": "theme:primary",
            "$": {"outline": "theme:accent", "shadow": True},
            "textBody": {"editorState": _document(_paragraph(_text("In a star")))},
            "version": 1,
        },
    ),
    {"type": "youtube", "videoID": "dQw4w9WgXcQ", "format": "", "version": 1},
    {"type": "tweet", "id": "20", "format": "", "version": 1},
)


async def test_a_state_reads_back_as_the_document_it_was_made_from():
    state = await editor_engine.bootstrap(DOCUMENT)

    assert _without_defaults(await editor_engine.render(state)) == _without_defaults(
        DOCUMENT
    )


async def test_a_post_an_earlier_confluence_import_wrote_keeps_its_id():
    state = await editor_engine.bootstrap(
        _document({"type": "tweet", "tweetID": "20", "format": "", "version": 1})
    )
    (post,) = (await editor_engine.render(state))["root"]["children"]
    assert post["id"] == "20"


async def test_a_room_holds_the_state_as_the_browser_would_send_it():
    room = Doc()
    room.apply_update(await editor_engine.bootstrap(DOCUMENT))

    rendered = await editor_engine.render(bytes(room.get_update()))
    assert _without_defaults(rendered) == _without_defaults(DOCUMENT)


async def test_a_document_with_no_content_starts_with_an_empty_paragraph():
    rendered = await editor_engine.render(await editor_engine.bootstrap(None))

    assert [block["type"] for block in rendered["root"]["children"]] == ["paragraph"]
    assert rendered["root"]["children"][0]["children"] == []


def _merged(*updates: bytes) -> bytes:
    doc = Doc()
    for update in updates:
        doc.apply_update(update)
    return bytes(doc.get_update())


async def test_writing_what_a_state_already_reads_as_changes_nothing():
    state = await editor_engine.bootstrap(DOCUMENT)

    update = await editor_engine.apply(state, await editor_engine.render(state))

    assert update == bytes(Doc().get_update())


async def test_an_applied_edit_reads_back_as_written():
    state = await editor_engine.bootstrap(DOCUMENT)
    edited = await editor_engine.render(state)
    edited["root"]["children"][1] = _paragraph(_text("Rewritten"))

    update = await editor_engine.apply(state, edited)

    rendered = await editor_engine.render(_merged(state, update))
    assert _without_defaults(rendered) == _without_defaults(edited)


async def test_a_pages_setup_reads_back_as_written():
    """The paper and margins sit on the document itself, not on a block."""
    state = await editor_engine.bootstrap(DOCUMENT)
    set_up = copy.deepcopy(DOCUMENT)
    set_up["root"]["$"] = {
        "pgSz": {"w": 15840, "h": 12240, "orient": "landscape"},
        "pgMar": {"top": 720, "right": 720, "bottom": 720, "left": 720},
    }

    rendered = await editor_engine.render(
        _merged(state, await editor_engine.apply(state, set_up))
    )

    assert _without_defaults(rendered) == _without_defaults(set_up)


def _list(*words: str) -> dict:
    return {
        "type": "list",
        "listType": "bullet",
        "start": 1,
        "tag": "ul",
        "children": [
            {"type": "listitem", "value": n, "children": [_text(w)], **_ELEMENT}
            for n, w in enumerate(words, start=1)
        ],
        **_ELEMENT,
    }


async def test_a_list_whose_items_all_change_reads_back_as_written():
    """No item is kept and one is added, so the list is emptied on the way to
    its new items."""
    state = await editor_engine.bootstrap(_document(_list("a", "b")))
    rewritten = _document(_list("x", "y", "z"))

    update = await editor_engine.apply(state, rewritten)

    rendered = await editor_engine.render(_merged(state, update))
    assert _without_defaults(rendered) == _without_defaults(rewritten)


async def test_an_edited_caption_reads_back_as_written():
    """A caption is part of the image, and a shape's words part of the shape,
    not documents of their own: written into a state, they are there when the
    state is read."""
    state = await editor_engine.bootstrap(DOCUMENT)
    recaptioned = copy.deepcopy(DOCUMENT)
    image, _drawing, shape = recaptioned["root"]["children"][9]["children"]
    image["caption"] = {"editorState": _document(_paragraph(_text("Renamed")))}
    shape["textBody"] = {"editorState": _document(_paragraph(_text("Rewritten")))}

    rendered = await editor_engine.render(
        _merged(state, await editor_engine.apply(state, recaptioned))
    )

    assert _without_defaults(rendered) == _without_defaults(recaptioned)


async def test_two_edits_to_one_paragraph_keep_each_others_words():
    """Each write changes only its own characters, so two made from the same
    state merge as two people typing would."""
    state = await editor_engine.bootstrap(_document(_paragraph(_text("hello world"))))

    async def written(words: str) -> bytes:
        return await editor_engine.apply(state, _document(_paragraph(_text(words))))

    merged = _merged(
        state, await written("hello brave world"), await written("hello world!")
    )

    rendered = await editor_engine.render(merged)
    (paragraph,) = rendered["root"]["children"]
    assert [node["text"] for node in paragraph["children"]] == ["hello brave world!"]


def _paragraphs(*words: str) -> dict:
    return _document(*(_paragraph(_text(w)) for w in words))


async def _words_of(state: bytes) -> list[str]:
    rendered = await editor_engine.render(state)
    return [
        "".join(node["text"] for node in block["children"])
        for block in rendered["root"]["children"]
    ]


async def test_blocks_written_before_the_first_keep_their_order():
    state = await editor_engine.bootstrap(_paragraphs("Z"))

    update = await editor_engine.apply(state, _paragraphs("A", "B", "Z"))

    assert await _words_of(_merged(state, update)) == ["A", "B", "Z"]


async def test_a_block_a_write_kept_takes_edits_made_to_it_elsewhere():
    """Removing B and adding D leaves C as it was, so an edit made to C from
    the same state still lands on C."""
    state = await editor_engine.bootstrap(_paragraphs("A", "B", "C"))

    rewritten = await editor_engine.apply(state, _paragraphs("A", "C", "D"))
    edited = await editor_engine.apply(state, _paragraphs("A", "B", "C!"))

    assert await _words_of(_merged(state, rewritten, edited)) == ["A", "C!", "D"]


async def test_a_long_document_keeps_its_blocks_when_one_is_added():
    """Past the size where moved blocks are searched for, the unchanged ends
    are still kept, so an edit made elsewhere to the first block lands."""
    words = [f"block {n}" for n in range(1200)]
    state = await editor_engine.bootstrap(_paragraphs(*words))

    appended = await editor_engine.apply(state, _paragraphs(*words, "the end"))
    edited = await editor_engine.apply(state, _paragraphs("block 0!", *words[1:]))

    merged = await _words_of(_merged(state, appended, edited))
    assert merged == ["block 0!", *words[1:], "the end"]


async def test_content_the_editor_refuses_is_an_error():
    # The error names what the editor refused, not something it lacked.
    with pytest.raises(EditorError, match="no-such-node"):
        await editor_engine.bootstrap(_document({"type": "no-such-node", "version": 1}))


async def test_an_edit_the_editor_refuses_is_an_error():
    state = await editor_engine.bootstrap(_paragraphs("A"))

    with pytest.raises(EditorError, match="no-such-node"):
        await editor_engine.apply(
            state, _document({"type": "no-such-node", "version": 1})
        )


def _suggested(text: str, kind: str) -> dict:
    """Words someone suggested adding or taking away."""
    suggestion = {"id": kind, "kind": kind, "by": 7, "at": "2026-12-01T00:00:00Z"}
    return {**_text(text), "$": {"suggestion": suggestion}}


SUGGESTED = _document(
    _paragraph(_text("The "), _suggested("big ", "insert"), _text("cat")),
    _paragraph(_text("sat "), _suggested("down", "delete")),
)


async def test_content_reads_as_the_document_stands():
    """The content a state saves leaves out the suggestions in it, which its
    history still reads."""
    state = await editor_engine.bootstrap(SUGGESTED)

    assert _without_defaults(await editor_engine.render(state)) == _without_defaults(
        _document(_paragraph(_text("The cat")), _paragraph(_text("sat down")))
    )
    assert _without_defaults(
        await editor_engine.render(state, suggestions=True)
    ) == _without_defaults(SUGGESTED)


def _listed() -> dict:
    """SUGGESTED's words as the items of a list."""
    listed = _list("", "")
    for item, block in zip(listed["children"], SUGGESTED["root"]["children"]):
        item["children"] = block["children"]
    return _document(listed)


@pytest.mark.parametrize(
    ("document", "rewritten"),
    [(SUGGESTED, (1,)), (_listed(), (0, 1))],
    ids=["a block", "an item of a list"],
)
async def test_a_write_keeps_the_suggestions_in_blocks_it_leaves_alone(
    document, rewritten
):
    """A write made from the content changes the block it rewrites and
    nothing else, the suggestions in the other block included, however deep
    the block sits."""
    state = await editor_engine.bootstrap(document)
    written = await editor_engine.render(state)
    expected = copy.deepcopy(document)
    for root in (written, expected):
        block = root["root"]
        for index in rewritten:
            block = block["children"][index]
        block["children"] = [_text("stood up")]

    update = await editor_engine.apply(state, written)

    rendered = await editor_engine.render(_merged(state, update), suggestions=True)
    assert _without_defaults(rendered) == _without_defaults(expected)


async def test_a_write_keeps_a_suggested_list_it_reads_as_paragraphs():
    """Two paragraphs suggested to be a list read as paragraphs, and a write
    that leaves them alone leaves the suggestion."""
    listed = _list("One", "Two")
    for item in listed["children"]:
        item["$"] = {
            "restyled": {
                "id": "s",
                "by": 7,
                "at": "2026-12-01T00:00:00Z",
                "was": {"type": "paragraph"},
            }
        }
    state = await editor_engine.bootstrap(_document(listed, _paragraph(_text("Three"))))

    written = await editor_engine.render(state)
    assert [block["type"] for block in written["root"]["children"]] == ["paragraph"] * 3
    written["root"]["children"][2]["children"] = [_text("Four")]
    update = await editor_engine.apply(state, written)

    rendered = await editor_engine.render(_merged(state, update), suggestions=True)
    assert _without_defaults(rendered) == _without_defaults(
        _document(listed, _paragraph(_text("Four")))
    )


async def test_a_version_put_back_replaces_the_suggestions_too():
    """A version from before anybody suggested anything reads as it did, the
    suggestions made since gone with the rest of what changed."""
    state = await editor_engine.bootstrap(SUGGESTED)
    earlier = _document(_paragraph(_text("The cat")), _paragraph(_text("sat down")))

    update = await editor_engine.apply(state, earlier, replaces_suggestions=True)

    rendered = await editor_engine.render(_merged(state, update), suggestions=True)
    assert _without_defaults(rendered) == _without_defaults(earlier)


def test_a_spreadsheets_content_is_answered_as_it_is_saved():
    """What is malformed is dropped or repaired, and a widget's own content is
    left as it came for the caller to check. What is no object is an empty
    workbook."""
    widget = {"type": "stat", "binding": {"source": "nowhere"}, "odd": [1, None]}
    answered = editor_engine.sheet_normalize(
        {
            "schema_version": 3,
            "sheets": [
                {
                    "name": "Q1/Q2",
                    "cells": {"01:0": "é", "1:1": None},
                    "columns": {"0": {"width": 5}, "x": {"width": 50}},
                    "widgets": {
                        "w": {"cell": "0:0", "rows": 1, "cols": 2, "widget": widget}
                    },
                }
            ],
        }
    )
    assert answered == {
        "content": {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                {
                    "id": "s1",
                    "name": "Q1Q2",
                    "dimensions": {"rows": 100, "cols": 26},
                    "cells": {"1:0": "é"},
                    "columns": {"0": {"width": 24}},
                    "rows": {},
                    "cellStyles": {},
                    "frozen": {"rows": 0, "cols": 0},
                    "widgets": {
                        "w": {"cell": "0:0", "rows": 1, "cols": 2, "widget": widget}
                    },
                }
            ],
        }
    }
    # Half of an escaped pair is no text a database takes; a backslash is.
    [odd] = editor_engine.sheet_normalize(
        {"sheets": [{"cells": {"0:0": "a\ud800b", "0:1": "😀\\ud800"}}]}
    )["content"]["sheets"]
    assert odd["cells"] == {"0:0": "a\ufffdb", "0:1": "😀\\ud800"}
    [empty] = editor_engine.sheet_normalize(None)["content"]["sheets"]
    assert (empty["id"], empty["name"], empty["cells"]) == ("s1", "Sheet1", {})


async def test_a_live_spreadsheet_is_read_by_the_rules_a_saved_one_is():
    """Its state is its clients' to write."""
    content = {"sheets": [{"cells": {"0:0": "a"}, "merges": {}}]}
    room = Doc()
    room.apply_update(await editor_engine.bootstrap(content, sheet=True))
    sheet = room.get("sheets", type=Map)["s1"]
    sheet["cells"]["1:0"] = {"nested": 1}
    sheet["columns"]["0"] = {"width": 99_999, "other": 1}
    expected = {"sheets": [{"cells": {"0:0": "a"}, "columns": {"0": {"width": 2000}}}]}
    assert await editor_engine.render(
        bytes(room.get_update()), sheet=True
    ) == editor_engine.sheet_normalize(expected)
    empty = bytes(Doc().get_update())
    assert await editor_engine.render(empty, sheet=True) is None


@pytest.mark.parametrize(
    "content",
    [
        {"schema_version": 2, "sheets": []},
        {"sheets": {}},
        {"sheets": [{"cells": {"0:0": [1]}}]},
        # Python writes it, and it is no JSON.
        {"sheets": [{"cells": {"0:0": float("nan")}}]},
    ],
)
def test_content_that_is_no_workbook_is_refused_by_its_error(content):
    assert editor_engine.sheet_normalize(content) == {
        "refused": FileMessages.SPREADSHEET_INVALID_PAYLOAD
    }


def test_a_workbooks_formulas_read_as_the_grid_shows_them():
    """By sheet: a value, an error, a reference across sheets, and the value
    the workbook's own app computed where the grid does not know the
    function. Only the sheet asked for is read when one is."""
    content = {
        "schema_version": 3,
        "kind": "spreadsheet",
        "sheets": [
            {
                "id": "s1",
                "name": "Sums",
                "cells": {
                    "0:0": 2,
                    "0:1": "=A1*3",
                    "0:2": "=1/0",
                    "0:3": "=Data!A1+A1",
                    "0:4": "=NOSUCHLOOKUP(1)",
                    "0:5": "=NOSUCHTHING()",
                    "0:6": "'=A1",
                    "2:0": "=SORT(Data!A3:A4)",
                },
                "cached": {"0:4": "found"},
            },
            {
                "id": "s2",
                "name": "Data",
                "cells": {"0:0": 5, "1:0": "=A1", "2:0": 9, "3:0": 8},
            },
        ],
    }

    values = editor_engine.sheet_values(content)
    assert [sheet["cells"] for sheet in values] == [
        {
            "0:1": {"value": 6},
            "0:2": {"error": "#DIV/0!"},
            "0:3": {"value": 7},
            "0:4": {"value": "found"},
            "0:5": {"error": "#NAME?"},
            "2:0": {"value": 8, "fills": [2, 1]},
            "3:0": {"value": 9},
        },
        {"1:0": {"value": 5}},
    ]
    assert editor_engine.sheet_values(content, only=1) == [
        {"cells": {}, "hidden": []},
        {"cells": {"1:0": {"value": 5}}, "hidden": []},
    ]


def test_a_table_gives_the_rows_its_filters_hide_and_its_formulas_in_cells():
    table = {"cell": "0:0", "rows": 3, "cols": 1, "name": "Sales", "headerRow": True}
    filters = {"0": {"values": [2]}}
    sheet = {
        "cells": {"0:0": "Paid", "1:0": 1, "2:0": 2, "4:0": "=SUBTOTAL(9,Sales[Paid])"},
        "tables": {"t1": {**table, "filterButtons": True, "filters": filters}},
    }

    assert editor_engine.sheet_values({"sheets": [sheet]}) == [
        {
            "cells": {"4:0": {"value": 2}},
            "hidden": [1],
        }
    ]
    assert editor_engine.sheet_without_tables({"sheets": [sheet]}, ["sales"]) == [
        {"4:0": "=SUBTOTAL(9,$A$2:$A$3)"}
    ]
    assert editor_engine.sheet_without_tables({"sheets": [sheet]}, ["Sale"]) == [{}]


def test_formulas_that_fill_the_memory_cost_one_answer():
    """The engine is held to 512 MB and can't go on once it runs out, so the
    next spreadsheet gets a fresh one."""
    greedy = {f"{row}:0": f'=REPT("x",32000)&{row}' for row in range(25_000)}
    with pytest.raises(editor_engine.EditorError):
        editor_engine.sheet_values({"sheets": [{"cells": greedy}]})
    assert editor_engine.sheet_values({"sheets": [{"cells": {"0:0": "=1+1"}}]}) == [
        {"cells": {"0:0": {"value": 2}}, "hidden": []}
    ]


def test_shapes_are_drawn_as_the_page_draws_them():
    """A name the page does not know draws as a rectangle, a form it does not
    have left out; a line is open, with no text color, its arrowheads drawn
    and given back; the words on a light fill are dark."""
    rect, line = editor_engine.draw_shapes(
        [
            {
                "shape": "nonsense",
                "width": 100,
                "height": 50,
                "fill": "#ffffff",
                "adjustments": {"adj": 5000},
                "tailEnd": {"type": "triangle"},
            },
            {
                "shape": "line",
                "width": 100,
                "height": 50,
                "fill": "#ffffff",
                "outlineWidth": 2,
                "tailEnd": {"type": "triangle", "width": "lg"},
            },
        ]
    )

    assert rect == {
        "shape": "rect",
        "open": False,
        "ink": "#0F172A",
        "paths": [{"d": "M0 0L100 0L100 50L0 50Z", "fill": "norm", "stroke": True}],
        "markers": [],
        "text": {"left": 0, "top": 0, "right": 100, "bottom": 50},
        "bounds": {"x": -0.75, "y": -0.75, "width": 101.5, "height": 51.5},
        "adjustments": {},
        "headEnd": None,
        "tailEnd": None,
    }
    assert (line["shape"], line["open"], line["ink"]) == ("line", True, None)
    assert line["tailEnd"] == {"type": "triangle", "width": "lg", "length": "med"}
    assert [marker["paint"] for marker in line["markers"]] == ["fill"]


async def test_table_widgets_are_drawn_as_the_page_draws_them():
    """In the reader's language, a moment on its day in their zone and a date
    on its own; the widget's first five columns, or all of them, a number's to
    the right, and its totals; the widget's own line for no rows."""
    columns = [
        {"name": "Task", "type": "text"},
        {"name": "Due", "type": "date"},
        {"name": "Day", "type": "date", "date_only": True},
        {"name": "Hours", "type": "number"},
        *({"name": name, "type": "text"} for name in "abc"),
    ]
    # 2026-12-19 at midnight UTC, and an hour before it.
    day = 1_797_638_400_000
    # Longer than a cell on the page shows: a printed cell takes all of it.
    note = " ".join(["word"] * 50)
    rows = [["Bake", day - 3_600_000, day, 1234.5, note, "y", "z"]]
    tables = [
        {"columns": columns, "rows": rows, "options": {"totals": "on"}},
        {"columns": columns, "rows": rows, "options": {"columns": "detailed"}},
        {"columns": columns, "rows": [], "options": {}},
    ]

    standard, detailed, empty = await editor_engine.widget_tables(
        tables, locale="de", zone="Pacific/Auckland"
    )
    (american,) = await editor_engine.widget_tables(
        [{**tables[0], "truncated": True}], locale="en", zone="America/Los_Angeles"
    )

    assert standard == {
        "columns": [
            {"label": "Task", "end": False},
            {"label": "Due", "end": False},
            {"label": "Day", "end": False},
            {"label": "Hours", "end": True},
            {"label": "a", "end": False},
        ],
        "rows": [
            ["Bake", "19. Dez. 2026", "19. Dez. 2026", "1.234,5", note],
            ["Gesamt", "—", "—", "1.234,5", "—"],
        ],
    }
    assert american and detailed
    assert american["rows"][0][1:3] == ["Dec 18, 2026", "Dec 19, 2026"]
    assert american["capped"] == "1"
    assert [column["label"] for column in detailed["columns"]][4:] == ["a", "b", "c"]
    assert empty == {"empty": "Nichts anzuzeigen"}


async def test_a_task_embed_asks_for_the_tasks_its_page_shows():
    """Its due window counts whole days on the zone's clock, across a change
    of it; one that names no tasks asks for none."""
    now = datetime(2026, 11, 1, 20, tzinfo=ZoneInfo("America/New_York"))
    query = {"initiative_id": 3, "project_id": None, "filters": {"due": "today"}}
    asked, nothing = await editor_engine.task_embeds(
        [
            {"query": query, "display": {"mode": "table", "columns": ["title"]}},
            {"query": {}, "display": None},
        ],
        now=now,
    )
    assert nothing is None and asked is not None
    assert (asked["mode"], asked["columns"]) == ("table", ["title"])
    assert asked["params"]["conditions"] == [
        {"field": "initiative_ids", "op": "in_", "value": [3]},
        {
            "logic": "and",
            "conditions": [
                {
                    "field": "due_date",
                    "op": "gte",
                    "value": "2026-11-01T04:00:00+00:00",
                },
                {
                    "field": "due_date",
                    "op": "lt",
                    "value": "2026-11-02T05:00:00+00:00",
                },
            ],
        },
    ]


async def test_a_smart_chip_is_written_as_its_page_writes_it():
    """A date in the reader's language on their clock, and a word of its own
    for a fact with nothing in it."""
    due = {"text": "2026-12-04", "tone": "neutral", "date": "2026-12-04T03:00:00Z"}
    empty = {"text": "", "tone": "muted"}
    said = {"text": "2 / 5", "tone": "neutral", "number": "2"}
    assert await editor_engine.smart_chips(
        [due, empty, said], locale="de", zone="America/New_York", none="Keine"
    ) == ["3. Dez.", "Keine", "2 / 5"]
