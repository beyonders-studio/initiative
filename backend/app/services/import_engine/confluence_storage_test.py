"""The storage-format walker: what each piece of a Confluence page becomes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.import_engine.confluence_storage import (
    BOLD,
    CODE,
    ITALIC,
    PageTarget,
    StorageResult,
    diagram_files,
    storage_to_lexical,
)


def blocks(xhtml: str, **kw):
    return storage_to_lexical(xhtml, **kw).content["root"]["children"]


def texts(node) -> str:
    """Everything a node says, as one string, line breaks as newlines."""
    if node.get("type") == "linebreak":
        return "\n"
    if "children" in node:
        return "".join(texts(child) for child in node["children"])
    return node.get("text", "")


def runs(block):
    return [(n["text"], n["format"]) for n in block["children"] if n["type"] == "text"]


# --- the basics ------------------------------------------------------------------


def test_text_paragraphs_and_headings_come_across_as_written():
    for body in ("", None, "   \n "):
        (only,) = blocks(body)
        assert only["type"] == "paragraph" and only["children"] == []

    out = blocks("<h1>Title</h1><p>First</p><h3>Sub</h3><p>Second</p>")
    assert [(b["type"], b.get("tag"), texts(b)) for b in out] == [
        ("heading", "h1", "Title"),
        ("paragraph", None, "First"),
        ("heading", "h3", "Sub"),
        ("paragraph", None, "Second"),
    ]

    # Formatting is a bitmask and neighbours merge.
    (p,) = blocks("<p>plain <strong>bold <em>both</em></strong> <code>x()</code></p>")
    assert runs(p) == [
        ("plain ", 0),
        ("bold ", BOLD),
        ("both", BOLD | ITALIC),
        (" ", 0),
        ("x()", CODE),
    ]

    # Markup whitespace is not content, but a non-breaking space is.
    (p,) = blocks("<p>\n   spaced\n   out&nbsp;here  </p>")
    assert texts(p) == "spaced out\xa0here"

    (p,) = blocks("<p>one<br/>two</p>")
    assert [n["type"] for n in p["children"]] == ["text", "linebreak", "text"]

    out = blocks("before<h2>Heading</h2>after")
    assert [b["type"] for b in out] == ["paragraph", "heading", "paragraph"]

    (p,) = blocks("<p>Fish &amp; chips &lt;3 &mdash; &#169;</p>")
    assert texts(p) == "Fish & chips <3 \u2014 \u00a9"

    # Unclosed and stray tags do not lose the rest.
    out = blocks("<p>open <strong>never closed</p></em><p>next</p>")
    assert [texts(b) for b in out] == ["open never closed", "next"]

    # A block inside a line is laid on the line.
    (p,) = blocks("<p>before<div>inside</div>after</p>")
    assert texts(p) == "before\ninside\nafter"

    # A paragraph or heading is aligned as its text-align says.
    out = blocks(
        '<p style="text-align: center;">Mid</p><h2 style="TEXT-ALIGN:justify">Even'
        '</h2><p style="color: red; text-align: inherit">Plain</p>'
    )
    assert [b["format"] for b in out] == ["center", "justify", ""]

    # Its side margins are its indents, and a page break in it parts it.
    out = blocks(
        '<h2 style="margin-left: 30.0px; margin-right: -4px">In</h2>'
        '<p style="margin-left: 2em; margin-right: 1.5px; break-before: page">a'
        '<br style="break-after: page"/>b<br style="break-after: page"/></p>'
        '<ul><li style="margin-left: 8px; text-align: right">c</li><li>d</li></ul>'
    )
    assert [(b["type"], b.get("$"), texts(b)) for b in out if "children" in b] == [
        ("heading", {"indentLeft": 30}, "In"),
        ("paragraph", {"indentRight": 1.5}, "a"),
        ("paragraph", {"indentRight": 1.5}, "b"),
        ("list", None, "cd"),
    ]
    assert [b["type"] for b in out].count("pagebreak") == 3
    first, second = out[-1]["children"]
    assert (first["$"], first["format"]) == ({"indentLeft": 8}, "right")
    assert "$" not in second

    # What breaks after itself comes before the break, and a link that holds
    # one goes on after it.
    out = blocks(
        '<p><span style="break-after: page">a</span><a href="https://example.com">b'
        '<br style="break-after: page"/>c</a></p>'
    )
    assert [texts(b) if "children" in b else b["type"] for b in out] == [
        "a",
        "pagebreak",
        "b",
        "pagebreak",
        "c",
    ]
    assert [b["children"][0]["type"] for b in out[2::2]] == ["link", "link"]


def test_inline_extras_are_their_text():
    (p,) = blocks(
        '<p><ac:emoticon ac:name="smile" ac:emoji-fallback="\U0001f642"/> on '
        '<time datetime="2024-03-04"/></p>'
    )
    assert texts(p) == "\U0001f642 on 2024-03-04"

    (p,) = blocks(
        '<p>Some <ac:inline-comment-marker ac:ref="x">marked</ac:inline-comment-marker>'
        " words</p>"
    )
    assert texts(p) == "Some marked words"

    # An emoticon is its glyph however it was stored.
    (p,) = blocks(
        '<p><ac:emoticon ac:name="tada" ac:emoji-id="1f389" ac:emoji-fallback=":tada:"/>'
        '<ac:emoticon ac:name="warning" ac:emoji-id="atlassian-warning" '
        'ac:emoji-fallback=":warning:"/><ac:emoticon ac:name="thumbs-up"/></p>'
    )
    assert texts(p) == "\U0001f389⚠️\U0001f44d"


# --- lists and tables ------------------------------------------------------------


def test_lists_and_task_lists_nest_the_way_the_editor_stores_them():
    (listed,) = blocks("<ol><li>one<ul><li>inner</li></ul></li><li>two</li></ol>")
    assert listed["type"] == "list" and listed["listType"] == "number"
    first, holder, second = listed["children"]
    assert texts(first) == "one"
    # A nested list sits in a sibling item of its own.
    (inner,) = holder["children"]
    assert inner["type"] == "list" and inner["listType"] == "bullet"
    assert texts(inner) == "inner"
    assert texts(second) == "two"
    assert [first["value"], second["value"]] == [1, 2]

    (listed,) = blocks('<ol start="4"><li>four</li><li>five</li></ol>')
    assert (listed["start"], [i["value"] for i in listed["children"]]) == (4, [4, 5])

    # A paragraph inside a list item is its line.
    (listed,) = blocks("<ul><li><p>a</p><p>b</p></li></ul>")
    (item,) = listed["children"]
    assert texts(item) == "a\nb"

    (listed,) = blocks(
        "<ac:task-list>"
        "<ac:task><ac:task-id>1</ac:task-id><ac:task-status>complete</ac:task-status>"
        "<ac:task-body>Done thing</ac:task-body></ac:task>"
        "<ac:task><ac:task-id>2</ac:task-id><ac:task-status>incomplete</ac:task-status>"
        "<ac:task-body><span>Open <strong>thing</strong></span></ac:task-body></ac:task>"
        "</ac:task-list>"
    )
    assert listed["listType"] == "check"
    done, open_ = listed["children"]
    assert (texts(done), done["checked"]) == ("Done thing", True)
    assert (texts(open_), open_["checked"]) == ("Open thing", False)


def test_a_table_keeps_its_header_row_and_spans_and_flattens_a_nested_one():
    (table,) = blocks(
        "<table><colgroup><col/><col/></colgroup><tbody>"
        "<tr><th><p>Name</p></th><th><p>What</p></th></tr>"
        '<tr><td colspan="2"><p>Wide</p></td></tr>'
        "<tr><th>Row head</th><td></td></tr>"
        "</tbody></table>"
    )
    header, wide, last = table["children"]
    assert [c["headerState"] for c in header["children"]] == [1, 1]
    (cell,) = wide["children"]
    assert cell["colSpan"] == 2 and texts(cell) == "Wide"
    # A header cell below the first row heads its row, not a column.
    assert [c["headerState"] for c in last["children"]] == [2, 0]
    # An empty cell still holds a paragraph for the cursor to land in.
    assert last["children"][1]["children"][0]["type"] == "paragraph"

    # A cell's inline CSS is its format, but for the white fill other apps
    # write on every cell.
    (table,) = blocks(
        '<table><tr><td style="background-color: #FFF2CC; vertical-align: middle;'
        " border-top: 2.00px solid #000000; border-left: 0.67px dashed #ff0000;"
        ' border-bottom: none">a</td>'
        '<td style="background-color: #ffffff; vertical-align: top">b</td>'
        "</tr></table>"
    )
    formatted, plain = table["children"][0]["children"]
    assert formatted["backgroundColor"] == "#fff2cc"
    assert formatted["verticalAlign"] == "middle"
    assert formatted["$"] == {
        "border": {
            "top": {"style": "medium", "color": "#000000"},
            "left": {"style": "dashed", "color": "#ff0000"},
            "bottom": {"style": "none", "color": "#000000"},
        }
    }
    assert plain["backgroundColor"] is None
    assert "verticalAlign" not in plain and "$" not in plain

    # A table inside a table is kept as its text.
    result = storage_to_lexical(
        "<table><tr><td><table><tr><td>a</td><td>b</td></tr></table></td></tr></table>"
    )
    (table,) = result.content["root"]["children"]
    assert texts(table) == "a | b"
    assert result.dropped["nested-table"] == 1


def test_text_keeps_its_color_font_and_size():
    """A color is the preset it is like, which has a shade for light pages and
    one for dark; in a cell with a fill it stays as it is."""

    def style(css: str) -> str:
        (p,) = blocks(f'<p><span style="{css}">x</span></p>')
        return p["children"][0]["style"]

    for css, kept in (
        ("color: rgb(191,38,0)", "color: var(--preset-red);"),
        ("color: #0070c0", "color: var(--preset-blue);"),
        ("color: #7030a0", "color: var(--preset-purple);"),
        ("color: #7f7f7f", "color: var(--preset-gray);"),
        ("color: #843c0c", "color: var(--preset-brown);"),
        ("color: #000000", "color: var(--preset-contrast);"),
        ("color: rgb(23,43,77)", "color: var(--preset-contrast);"),
        ("color: #ffffff", "color: #ffffff;"),
        ("background-color: #ffff00", "background-color: var(--preset-yellow-soft);"),
        ("background-color: #ffffff", ""),
        ("background-color: #000080", "background-color: #000080;"),
        ("font-size: 20px", "font-size: 20px;"),
        ("font-size: 9999px", ""),
        (
            "font-family: &quot;Times New Roman&quot;, serif",
            'font-family: "Times New Roman", Tinos, serif;',
        ),
        ("font-family: Calibri", "font-family: Calibri, Carlito, sans-serif;"),
        (
            "font-family: Century Gothic",
            'font-family: "Century Gothic", "TeX Gyre Adventor Unkerned", sans-serif;',
        ),
        ("font-family: Aptos", 'font-family: "Aptos", var(--theme-body);'),
        ("background-image: url(https://example.com/a.png)", ""),
        ("color: url(x); font-family: ", ""),
    ):
        assert style(css) == kept, css

    # The nearest style wins, and differing neighbours stay apart.
    (p,) = blocks(
        '<p><span style="color: #ff0000; font-size: 20px">a'
        '<span style="color: #0000ff">b</span></span>c</p>'
    )
    assert [n["style"] for n in p["children"]] == [
        "color: var(--preset-red);font-size: 20px;",
        "color: var(--preset-blue);font-size: 20px;",
        "",
    ]

    # So does one set on the block, the list item, the format or the link.
    red = 'style="color: #ff0000"'
    for body in (
        f"<p {red}>x</p>",
        f"<h2 {red}>x</h2>",
        f"<ul><li {red}>x</li></ul>",
        f"<p><strong {red}>x</strong></p>",
        f'<p><a href="https://example.com" {red}>x</a></p>',
    ):
        (block,) = blocks(body)
        while "children" in block:
            (block,) = block["children"]
        assert block["style"] == "color: var(--preset-red);", body

    (table,) = blocks(
        '<table><tr><td data-highlight-colour="#DEEBFF">'
        '<p style="color: #ff0000"><span style="color: #000000">a</span>b</p>'
        "</td></tr></table>"
    )
    (cell,) = table["children"][0]["children"]
    assert cell["backgroundColor"] == "#deebff"
    (p,) = cell["children"]
    assert [n["style"] for n in p["children"]] == ["", "color: #ff0000;"]


def test_layout_widths_and_markers_are_the_editors():
    out = blocks(
        '<p style="margin-top: 0px; margin-bottom: 8.5px; line-height: 115%">a</p>'
        '<ol style="list-style-type: lower-roman"><li>b</li></ol>'
        '<ul style="list-style-type: square"><li>c</li></ul>'
        '<ul style="list-style-type: disc"><li>d</li></ul>'
        '<p/><p data-blank="true"/><p data-style="title">e</p>'
    )
    assert [(b["type"], b.get("$")) for b in out] == [
        ("paragraph", {"lineSpacing": 1.15, "spaceBefore": 0, "spaceAfter": 8.5}),
        ("list", {"numberFormat": "lower-roman"}),
        ("list", {"bullet": "\u25aa"}),
        ("list", None),
        ("paragraph", None),
        ("title", None),
    ]

    def table(columns: str, fit: str = "") -> dict:
        (node,) = blocks(
            f"<table {fit}><colgroup>{columns}</colgroup><tr><td>a</td><td>b</td></tr>"
            "</table>"
        )
        return {key: node[key] for key in ("colWidths", "$") if key in node}

    two = '<col style="width: 100.0px"/><col style="width: 200.4px"/>'
    shares = {"colWidths": [100, 200], "$": {"autoFit": "window"}}
    assert table(two) == shares
    assert table(two, 'data-auto-fit="fixed"') == {"colWidths": [100, 200]}
    # Not without one for every column.
    assert table("<col/><col/>") == table(two + "<col/>") == {}
    assert table('<col style="width: 100px"/>') == {}


def test_links_to_a_heading_and_embeds():
    out = blocks(
        '<h2>Failure  modes?</h2><h3><ac:structured-macro ac:name="anchor">'
        '<ac:parameter ac:name="">spot</ac:parameter></ac:structured-macro>Named</h3>'
        '<p><a href="#Failure-modes%3F">a</a><a href="#Gone">b</a>'
        '<ac:link ac:anchor="spot"><ac:plain-text-link-body><![CDATA[c]]>'
        "</ac:plain-text-link-body></ac:link></p>"
    )
    first, gone, spot = out[-1]["children"]
    assert (first["url"], first["target"]) == ("#failure-modes", None)
    assert (gone["type"], gone["text"]) == ("text", "b")
    assert spot["url"] == "#named"

    def widget(url: str) -> str:
        return (
            '<ac:structured-macro ac:name="widget"><ac:parameter ac:name="url">'
            f'<ri:url ri:value="{url}"/></ac:parameter></ac:structured-macro>'
        )

    result = storage_to_lexical(
        '<a href="https://x.com/jack/status/20" data-card-appearance="embed">x</a>'
        + widget("https://youtu.be/dQw4w9WgXcQ")
        + widget("https://example.com/map")
        + widget("javascript:alert(1)")
    )
    tweet, video, linked = result.content["root"]["children"]
    assert (tweet["type"], tweet["id"]) == ("tweet", "20")
    assert video["videoID"] == "dQw4w9WgXcQ"
    assert linked["children"][0]["url"] == "https://example.com/map"
    assert result.dropped == {"widget": 1}


# --- macros ----------------------------------------------------------------------


def test_a_code_macro_keeps_its_language_and_its_text_verbatim():
    (code,) = blocks(
        '<ac:structured-macro ac:name="code">'
        '<ac:parameter ac:name="language">python</ac:parameter>'
        "<ac:plain-text-body><![CDATA[if a < b:\n    print('&amp;')]]>"
        "</ac:plain-text-body></ac:structured-macro>"
    )
    assert code["type"] == "code" and code["language"] == "python"
    assert [n["type"] for n in code["children"]] == [
        "code-highlight",
        "linebreak",
        "code-highlight",
    ]
    assert texts(code) == "if a < b:\n    print('&amp;')"

    # An escaped CDATA end survives.
    (code,) = blocks(
        '<ac:structured-macro ac:name="code"><ac:plain-text-body>'
        "<![CDATA[a]]]]><![CDATA[>b]]></ac:plain-text-body></ac:structured-macro>"
    )
    assert texts(code) == "a]]>b"


def test_a_mermaid_macro_is_its_source_wherever_it_is_kept():
    def macro(name: str, inside: str) -> str:
        return f'<ac:structured-macro ac:name="{name}">{inside}</ac:structured-macro>'

    source = "<ac:plain-text-body><![CDATA[graph TD; A-->B]]></ac:plain-text-body>"
    filed = '<ac:parameter ac:name="filename">flow</ac:parameter>'
    extension = (
        '<ac:adf-extension><ac:adf-node type="extension">'
        '<ac:adf-attribute key="extension-key">app/mermaid-diagram</ac:adf-attribute>'
        f"<ac:adf-content>{macro('code', source)}</ac:adf-content>"
        "</ac:adf-node></ac:adf-extension>"
    )
    for body in (
        macro("mermaid-macro", source),
        macro("mermaid-cloud", filed),
        extension,
    ):
        (code,) = blocks(body, diagram={"flow": "graph TD; A-->B"}.get)
        assert (code["type"], code["language"]) == ("code", "mermaid"), body
        assert texts(code) == "graph TD; A-->B"
    assert diagram_files(macro("mermaid-cloud", filed) + macro("code", filed)) == {
        "flow"
    }

    # One whose file did not come over is counted, and says which it was.
    result = storage_to_lexical(macro("mermaid-cloud", filed))
    assert result.dropped == {"mermaid-cloud": 1}
    assert texts(result.content["root"]["children"][0]) == "flow"


def test_a_list_marked_with_a_picture_is_marked_with_its_upload():
    body = '<ul data-bullet="b.png"><li>x</li></ul>'
    (marked,) = blocks(body, image=lambda name: f"/uploads/1/{name}")
    assert marked["$"]["bullet"] == {"src": "/uploads/1/b.png"}
    (plain,) = blocks(body)
    assert "bullet" not in plain.get("$", {})


def test_panels_are_callouts_in_their_colour_and_an_expand_is_title_then_body():
    (callout,) = blocks(
        '<ac:structured-macro ac:name="warning">'
        '<ac:parameter ac:name="title">Careful</ac:parameter>'
        "<ac:rich-text-body><p>First</p><ul><li>one</li></ul></ac:rich-text-body>"
        "</ac:structured-macro>"
    )
    assert callout["type"] == "callout"
    # Confluence's "warning" is its red panel.
    assert callout["variant"] == "error"
    title, first, listed = callout["children"]
    assert runs(title) == [("Careful", BOLD)]
    assert texts(first) == "First"
    # Unlike a quote, a callout holds a list as a list.
    assert listed["type"] == "list"

    for macro, variant in (
        ("info", "info"),
        ("note", "warning"),
        ("tip", "tip"),
        ("success", "success"),
        ("error", "error"),
        ("panel", "note"),
    ):
        (callout,) = blocks(
            f'<ac:structured-macro ac:name="{macro}"><ac:rich-text-body><p>x</p>'
            "</ac:rich-text-body></ac:structured-macro>"
        )
        assert callout["variant"] == variant, macro

    # An empty panel is still somewhere to type.
    (callout,) = blocks('<ac:structured-macro ac:name="info"/>')
    assert [child["type"] for child in callout["children"]] == ["paragraph"]

    out = blocks(
        '<ac:structured-macro ac:name="expand">'
        '<ac:parameter ac:name="title">More</ac:parameter>'
        "<ac:rich-text-body><p>Hidden</p></ac:rich-text-body></ac:structured-macro>"
    )
    assert [(b["type"], b.get("tag"), texts(b)) for b in out] == [
        ("heading", "h3", "More"),
        ("paragraph", None, "Hidden"),
    ]


def test_a_macro_with_nothing_to_show_is_dropped_and_an_unknown_one_keeps_its_words():
    result = storage_to_lexical(
        '<ac:structured-macro ac:name="toc"/>'
        "<p>kept</p>"
        '<ac:structured-macro ac:name="children"/>'
        '<ac:structured-macro ac:name="drawio"><ac:parameter ac:name="diagramName">'
        "x</ac:parameter></ac:structured-macro>"
    )
    assert [texts(b) for b in result.content["root"]["children"]] == ["kept"]
    assert result.dropped == {"toc": 1, "children": 1, "drawio": 1}

    out = blocks(
        '<ac:structured-macro ac:name="excerpt"><ac:rich-text-body>'
        "<p>The gist</p></ac:rich-text-body></ac:structured-macro>"
        '<ac:structured-macro ac:name="custom-thing"><ac:plain-text-body>'
        "<![CDATA[raw words]]></ac:plain-text-body></ac:structured-macro>"
    )
    assert [texts(b) for b in out] == ["The gist", "raw words"]

    # An ADF extension it does not know falls back to its rendering, and with no
    # fallback keeps its words, not its settings.
    out = blocks(
        '<ac:adf-extension><ac:adf-node type="something-new">'
        '<ac:adf-attribute key="setting">not words</ac:adf-attribute>'
        "<ac:adf-content><p>new</p></ac:adf-content></ac:adf-node><ac:adf-fallback>"
        "<p>fallback</p></ac:adf-fallback></ac:adf-extension>"
    )
    assert [texts(b) for b in out] == ["fallback"]
    out = blocks(
        '<ac:adf-extension><ac:adf-node type="something-new">'
        '<ac:adf-attribute key="setting">not words</ac:adf-attribute>'
        "<ac:adf-content><p>kept</p></ac:adf-content></ac:adf-node></ac:adf-extension>"
    )
    assert [texts(b) for b in out] == ["kept"]


def test_a_status_lozenge_is_a_status_in_its_colour():
    (p,) = blocks(
        '<p>State: <ac:structured-macro ac:name="status">'
        '<ac:parameter ac:name="colour">Green</ac:parameter>'
        '<ac:parameter ac:name="title">On track</ac:parameter>'
        '</ac:structured-macro> and <ac:structured-macro ac:name="status">'
        '<ac:parameter ac:name="title">Later</ac:parameter></ac:structured-macro></p>'
    )
    _state, green, _and, grey = p["children"]
    assert green == {
        "type": "status",
        "version": 1,
        "text": "On track",
        "color": "green",
    }
    # No colour set is Confluence's grey.
    assert grey["color"] == "neutral"


def test_jira_macros_and_links_point_at_the_issue_or_the_search():
    (p,) = blocks(
        '<p><ac:structured-macro ac:name="jira">'
        '<ac:parameter ac:name="key">SCRUM-2</ac:parameter></ac:structured-macro></p>',
        site_url="https://acme.atlassian.net/",
    )
    mention, space, chip = p["children"]
    assert mention["type"] == "entity-mention" and mention["entityType"] == "task"
    assert mention["importJiraKey"] == "SCRUM-2"
    assert mention["importUrl"] == "https://acme.atlassian.net/browse/SCRUM-2"
    assert space["text"] == " "
    assert chip["type"] == "smart-chip" and chip["chipKind"] == "task:status"
    assert chip["importJiraKey"] == "SCRUM-2"

    # With no key and no site to search, it is dropped and counted.
    result = storage_to_lexical(
        '<p><ac:structured-macro ac:name="jira">'
        '<ac:parameter ac:name="jqlQuery">project = X</ac:parameter>'
        "</ac:structured-macro></p>"
    )
    assert result.dropped["jira"] == 1

    # An issue list is a link to the same search.
    (p,) = blocks(
        '<p><ac:structured-macro ac:name="jira">'
        '<ac:parameter ac:name="jqlQuery">project = SCRUM AND status = Done</ac:parameter>'
        "</ac:structured-macro></p>",
        site_url="https://acme.atlassian.net",
    )
    (link,) = p["children"]
    assert link["type"] == "link"
    assert link["url"] == (
        "https://acme.atlassian.net/issues/?jql=project%20%3D%20SCRUM%20AND%20status%20%3D%20Done"
    )

    # A link to an issue on the site is marked for the apply.
    (p,) = blocks(
        '<p><a href="https://acme.atlassian.net/browse/SCRUM-3?focus=1">SCRUM-3</a> '
        '<a href="https://elsewhere.example/browse/SCRUM-4">other</a></p>',
        site_url="https://acme.atlassian.net",
    )
    ours, _space, theirs = p["children"]
    assert ours["type"] == "link" and ours["importJiraKey"] == "SCRUM-3"
    assert "importJiraKey" not in theirs


def test_a_layout_becomes_the_editors_columns():
    out = blocks(
        "<ac:layout>"
        '<ac:layout-section ac:type="two_left_sidebar">'
        "<ac:layout-cell><p>side</p></ac:layout-cell>"
        "<ac:layout-cell><p>main</p></ac:layout-cell>"
        "</ac:layout-section>"
        '<ac:layout-section ac:type="single"><ac:layout-cell><p>full</p>'
        "</ac:layout-cell></ac:layout-section>"
        "</ac:layout>"
    )
    container, full = out
    assert container["type"] == "layout-container"
    assert container["templateColumns"] == "1fr 3fr"
    assert [texts(item) for item in container["children"]] == ["side", "main"]
    # One column is no layout at all.
    assert full["type"] == "paragraph" and texts(full) == "full"


# --- links, people, pictures ---------------------------------------------------


def test_links_go_to_their_url_their_page_or_the_source():
    (p,) = blocks(
        '<p><a href="https://example.com/x">site</a> and '
        '<a href="javascript:alert(1)">this</a></p>'
    )
    link, rest = p["children"]
    assert link["type"] == "link" and link["url"] == "https://example.com/x"
    assert texts(link) == "site"
    # An unsafe link keeps only its words.
    assert rest == {**rest, "text": " and this"}

    def inside(title, space):
        return (
            PageTarget(slug="database-design") if title == "Database Design" else None
        )

    (p,) = blocks(
        '<p>See <ac:link><ri:page ri:content-title="Database Design"/>'
        "<ac:plain-text-link-body><![CDATA[the design]]></ac:plain-text-link-body>"
        "</ac:link></p>",
        page=inside,
    )
    _see, mention = p["children"]
    assert mention == {
        "type": "entity-mention",
        "version": 1,
        "entityType": "wiki_page",
        "entityId": 0,
        "text": "the design",
        "importSlug": "database-design",
    }

    def outside(title, space):
        return PageTarget(url=f"https://acme.atlassian.net/wiki/display/{space}/X")

    (p,) = blocks(
        '<p><ac:link><ri:page ri:space-key="OTHER" ri:content-title="Elsewhere"/>'
        "</ac:link></p>",
        page=outside,
    )
    (link,) = p["children"]
    assert link["type"] == "link" and link["url"].endswith("/OTHER/X")
    assert texts(link) == "Elsewhere"

    # A page link nobody can place keeps its words.
    (p,) = blocks('<p><ac:link><ri:page ri:content-title="Gone"/></ac:link></p>')
    assert texts(p) == "Gone"


def test_a_mention_names_the_person_and_is_listed_for_the_people_step():
    result = storage_to_lexical(
        '<p><ac:link><ri:user ri:account-id="abc"/></ac:link> and '
        '<ac:link><ri:user ri:account-id="abc"/></ac:link> and '
        '<ac:link><ri:user ri:account-id="nobody"/></ac:link></p>',
        user=lambda account: {"abc": "Jordan Janzen"}.get(account),
    )
    (p,) = result.content["root"]["children"]
    first = p["children"][0]
    assert first["type"] == "mention"
    assert first["mentionName"] == "Jordan Janzen"
    assert first["mentionUserId"] is None
    assert result.mentions == ["Jordan Janzen"]
    assert result.dropped["user"] == 1


def test_attached_images_and_files_go_where_the_fetch_put_them():
    result = storage_to_lexical(
        '<p><ac:image ac:width="320" ac:alt="The chart">'
        '<ri:attachment ri:filename="chart.png"/></ac:image></p>'
        '<ac:image><ri:attachment ri:filename="missing.png"/></ac:image>'
        '<p><ac:image><ri:url ri:value="https://cdn.example.com/a.gif"/></ac:image></p>',
        image=lambda name: "/uploads/7/abc.png" if name == "chart.png" else None,
    )
    placed, missing, remote = result.content["root"]["children"]
    (image,) = placed["children"]
    assert image["type"] == "image"
    assert (image["src"], image["altText"], image["width"]) == (
        "/uploads/7/abc.png",
        "The chart",
        320,
    )
    # Nobody could place it: its name, where it stood, and counted.
    assert texts(missing) == "[missing.png]"
    assert result.dropped["image"] == 1
    # A picture from the web is linked as it is, never fetched.
    assert remote["children"][0]["src"] == "https://cdn.example.com/a.gif"
    assert result.attachments == ["chart.png", "missing.png"]

    # The pictures a page shows are told apart from those it links.
    result = storage_to_lexical(
        '<p><ac:image><ri:attachment ri:filename="shown.png"/></ac:image>'
        '<ac:link><ri:attachment ri:filename="linked.png"/></ac:link></p>'
    )
    assert result.attachments == ["shown.png", "linked.png"]
    assert result.shown == ["shown.png"]

    # A link to an attachment goes where the file went.
    (p,) = blocks(
        '<p><ac:link><ri:attachment ri:filename="spec.pdf"/>'
        "<ac:plain-text-link-body><![CDATA[the spec]]></ac:plain-text-link-body>"
        "</ac:link></p>",
        attachment=lambda name: "/files/12",
    )
    (link,) = p["children"]
    assert link["type"] == "link" and link["url"] == "/files/12"
    assert texts(link) == "the spec"

    # A link to a file that became a file mentions it.
    (p,) = blocks(
        '<p><ac:link><ri:attachment ri:filename="spec.pdf"/>'
        "<ac:plain-text-link-body><![CDATA[the spec]]></ac:plain-text-link-body>"
        '</ac:link> and <ac:link><ri:attachment ri:filename="other.pdf"/></ac:link>'
        '<a href="https://example.com"><ac:link><ri:attachment ri:filename="spec.pdf"/>'
        "</ac:link></a></p>",
        file=lambda name: "entry:assets/abc.pdf" if name == "spec.pdf" else None,
        attachment=lambda name: None,
    )
    mention, words, inside = p["children"]
    assert mention == {
        "type": "entity-mention",
        "version": 1,
        "entityType": "file",
        "entityId": 0,
        "text": "the spec",
        "importRef": "entry:assets/abc.pdf",
    }
    # A file that did not become one keeps its name.
    assert (words["type"], words["text"]) == ("text", " and other.pdf")
    # A mention cannot sit inside a link, so there it is words.
    assert inside["type"] == "link" and texts(inside) == "spec.pdf"

    # A file card mentions its file too.
    (p,) = blocks(
        '<p><ac:structured-macro ac:name="view-file"><ac:parameter ac:name="name">'
        '<ri:attachment ri:filename="deck.pptx"/></ac:parameter>'
        "</ac:structured-macro></p>",
        file=lambda name: f"entry:assets/{name}",
    )
    (mention,) = p["children"]
    assert mention["importRef"] == "entry:assets/deck.pptx"
    assert mention["text"] == "deck.pptx"


# --- real pages ------------------------------------------------------------------

FIXTURES = Path(__file__).parent / "fixtures" / "confluence"

_INLINE = {
    "text",
    "linebreak",
    "link",
    "mention",
    "entity-mention",
    "image",
    "status",
    "smart-chip",
}
_BLOCK = {
    "paragraph",
    "heading",
    "list",
    "quote",
    "code",
    "table",
    "horizontalrule",
    "layout-container",
    "callout",
    "youtube",
}
_CHILDREN: dict[str, set[str]] = {
    "root": _BLOCK,
    "paragraph": _INLINE,
    "heading": _INLINE,
    "quote": _INLINE,
    "link": {"text", "linebreak"},
    "list": {"listitem"},
    "listitem": _INLINE | {"list"},
    "code": {"code-highlight", "linebreak"},
    "table": {"tablerow"},
    "tablerow": {"tablecell"},
    "tablecell": _BLOCK - {"table", "layout-container"},
    "layout-container": {"layout-item"},
    "layout-item": _BLOCK - {"layout-container"},
    "callout": _BLOCK - {"layout-container"},
}


def assert_loadable(node: dict, path: str = "root") -> None:
    """Every node is one the editor registers, where the editor allows it."""
    node_type = node["type"]
    assert node.get("version") == 1, path
    if node_type in ("text", "code-highlight"):
        assert isinstance(node["text"], str) and node["text"], path
        assert isinstance(node["format"], int), path
        return
    if node_type not in _CHILDREN:
        assert "children" not in node, path
        return
    for index, child in enumerate(node["children"]):
        where = f"{path}/{index}:{child['type']}"
        assert child["type"] in _CHILDREN[node_type], where
        assert_loadable(child, where)


def test_every_page_converts_to_a_state_the_editor_can_load():
    result = storage_to_lexical(
        "<h2>Kitchen sink</h2><p>A <strong>bold</strong> "
        '<a href="https://example.com">link</a> and '
        '<ac:link><ri:user ri:account-id="a"/></ac:link><br/>'
        '<ac:image><ri:attachment ri:filename="x.png"/></ac:image></p>'
        "<ul><li>one<ol><li>deep</li></ol></li></ul>"
        "<ac:task-list><ac:task><ac:task-status>complete</ac:task-status>"
        "<ac:task-body>done</ac:task-body></ac:task></ac:task-list>"
        "<table><tr><th>h</th></tr><tr><td><ul><li>in cell</li></ul></td></tr></table>"
        '<ac:structured-macro ac:name="info"><ac:rich-text-body><p>note</p>'
        "</ac:rich-text-body></ac:structured-macro>"
        '<ac:structured-macro ac:name="code"><ac:plain-text-body><![CDATA[x = 1]]>'
        "</ac:plain-text-body></ac:structured-macro><hr/>"
        '<ac:layout><ac:layout-section ac:type="three_equal">'
        "<ac:layout-cell><p>a</p></ac:layout-cell><ac:layout-cell/>"
        "<ac:layout-cell><table><tr><td>t</td></tr></table></ac:layout-cell>"
        "</ac:layout-section></ac:layout><blockquote><p>q</p></blockquote>",
        user=lambda account: "Somebody",
        image=lambda name: f"/uploads/1/{name}",
    )
    assert_loadable(result.content["root"])

    pages = sorted(FIXTURES.glob("*.xml"))
    if not pages:
        pytest.skip("no pages captured")
    for page in pages:
        result = storage_to_lexical(
            page.read_text(encoding="utf-8"),
            page=lambda title, space: PageTarget(slug="x"),
            user=lambda account: "Somebody",
            image=lambda name: f"/uploads/1/{name}",
            attachment=lambda name: "/files/1",
            site_url="https://example.atlassian.net",
        )
        root = result.content["root"]
        assert root["children"], page.name
        assert_loadable(root, page.stem)
        # And it survives the trip to the database as JSON.
        json.loads(json.dumps(result.content))


# --- what the real pages turned up -------------------------------------------------


def real(stem: str) -> StorageResult:
    (path,) = FIXTURES.glob(f"{stem}-*.xml")
    return storage_to_lexical(
        path.read_text(encoding="utf-8"),
        page=lambda title, space: PageTarget(slug=title.lower().replace(" ", "-")),
        user=lambda account: "Somebody",
        image=lambda name: f"/uploads/1/{name}",
        attachment=lambda name: f"/files/{name}",
        site_url="https://morels.atlassian.net",
        children=lambda: {"type": "list", "listType": "bullet", "children": []},
    )


def outline(result: StorageResult) -> list[tuple[str, str]]:
    return [
        (block["type"], texts(block)) for block in result.content["root"]["children"]
    ]


@pytest.mark.skipif(not FIXTURES.exists(), reason="no pages captured")
def test_what_the_real_pages_turned_up():
    # A new-editor panel is a callout of its kind.
    result = real("26247169")
    callouts = [b for b in result.content["root"]["children"] if b["type"] == "callout"]
    assert ("note", "A note panel.") in [(c["variant"], texts(c)) for c in callouts]

    # A decision log is a checklist ticked where decided.
    result = real("26279956")
    decisions = [
        b
        for b in result.content["root"]["children"]
        if b["type"] == "list" and "prod read access" in texts(b)
    ]
    (listed,) = decisions
    assert listed["listType"] == "check"
    assert [item["checked"] for item in listed["children"]] == [True, False]

    # Tabs are a heading over each body and carry no settings.
    result = real("26509330")
    pairs = outline(result)
    assert ("heading", "macOS") in pairs and ("heading", "Linux") in pairs
    assert ("paragraph", "brew install thing") in pairs
    assert not any("native-tabs" in text for _type, text in pairs)

    # An embedded video is the editor's embed and mermaid stays mermaid.
    roots = result.content["root"]["children"]
    (video,) = [b for b in roots if b["type"] == "youtube"]
    assert video["videoID"] == "dQw4w9WgXcQ"
    (mermaid,) = [b for b in roots if b["type"] == "code" and "flowchart" in texts(b)]
    assert mermaid["language"] == "mermaid"

    # An included page is a link to it.
    mentions = [
        node
        for block in result.content["root"]["children"]
        for node in block.get("children") or []
        if node.get("type") == "entity-mention"
    ]
    assert "Database Design" in [m["text"] for m in mentions]
    assert "include" not in result.dropped

    # The children macro is the list of pages beneath.
    result = real("26116204")
    assert "children" not in result.dropped
    assert any(b["type"] == "list" for b in result.content["root"]["children"])

    # An emoticon stored by name is its glyph.
    result = real("26476563")
    line = next(t for kind, t in outline(result) if t.startswith("Emoji nodes"))
    assert ":warning:" not in line and "\u26a0" in line

    # File cards and captions on the attachments page.
    result = real("26378256")
    assert "view-file" not in result.dropped and "viewpdf" not in result.dropped
    assert {"design-spec.pdf", "roadmap-export.csv"} <= set(result.attachments)
    captioned = [
        block
        for block in result.content["root"]["children"]
        if any(n.get("type") == "image" for n in block.get("children") or [])
        and "Architecture diagram (a blue rectangle)" in json.dumps(block)
    ]
    (block,) = captioned
    (image,) = block["children"]
    assert image["showCaption"] is True and block["format"] == "center"
    # Another has the text beside it.
    assert '"wrap": {"mode": "left"}' in json.dumps(result.content)

    # Colors, a cell's too, column widths and a link to a heading.
    everything = "".join(
        json.dumps(real(path.stem.split("-")[0]).content)
        for path in FIXTURES.glob("*.xml")
    )
    for kept in (
        "color: var(--preset-red);",
        "background-color: var(--preset-yellow-soft);",
        '"backgroundColor": "#deebff"',
        '"colWidths": [',
        '"url": "#failure-modes"',
    ):
        assert kept in everything, kept


def test_a_text_box_is_a_shape_whose_words_read_on_its_fill():
    def box(attributes: str) -> dict:
        xhtml = (
            f'<p><ac:shape ac:width="200" ac:height="100" {attributes}><p style="'
            'text-align: left; line-height: 100%"><span style="color: #000000">Hi'
            "</span></p></ac:shape></p>"
        )
        (line,) = storage_to_lexical(xhtml).content["root"]["children"]
        (shape,) = line["children"]
        return shape

    shape = box(
        'data-shape="roundRect" data-fill="#ffff00" data-outline="#000000"'
        ' data-outline-width="1.5" data-rotation="90" data-form="adj: 9000"'
        ' data-wrap="left"'
    )
    (words,) = shape["textBody"]["editorState"]["root"]["children"]
    assert [shape[key] for key in ("type", "shape", "width", "height", "fill")] == [
        *("shape", "roundRect", 200, 100, "#ffff00")
    ]
    assert shape["$"] == {
        "wrap": {"mode": "left"},
        "outline": "contrast",
        "outlineWidth": 1.5,
        "rotation": 90,
        "adjustments": {"adj": 9000},
    }
    assert (words["format"], words["$"]) == ("left", {"lineSpacing": 1})
    # Black is the fill's to pick; on the page it is the page's.
    assert words["children"][0]["style"] == ""

    # White is the page's own, but in front of the text it covers.
    shape = box('data-fill="#ffffff" data-rotation="nan"')
    (words,) = shape["textBody"]["editorState"]["root"]["children"]
    assert (shape["fill"], shape["$"]) == ("", {})
    assert words["children"][0]["style"] == "color: var(--preset-contrast);"
    front = box('data-fill="#ffffff" data-wrap="front" data-x="4" data-y="0"')
    assert front["fill"] == "#ffffff"
