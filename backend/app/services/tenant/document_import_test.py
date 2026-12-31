"""Reading Word and OpenDocument text files into the walker's XHTML."""

from __future__ import annotations

import io
import re
import zipfile
from datetime import UTC, datetime

import pytest
from defusedxml.ElementTree import fromstring
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches
from PIL import Image

from app.core.file_types import FileType
from app.core.messages import FileMessages
from app.services.tenant import document_import
from app.services.tenant.document_import import read_document
from app.services.tenant.files import FileContentError


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(out, "PNG")
    return out.getvalue()


def _saved(document) -> bytes:
    """``document``'s file, without the spacing its template's styles give."""
    for spacing in list(document.styles.element.iter(qn("w:spacing"))):
        spacing.getparent().remove(spacing)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _docx(body: str, **parts: str) -> bytes:
    """A package holding only ``body`` as its document's body, and the other
    ``parts`` of it named."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as package:
        package.writestr(
            "word/document.xml",
            f"<w:document {_W}><w:body>{body}</w:body></w:document>",
        )
        for name, part in parts.items():
            package.writestr(f"word/{name}.xml", f"<w:{name} {_W}>{part}</w:{name}>")
    return out.getvalue()


_ODF = " ".join(
    f'xmlns:{prefix}="urn:oasis:names:tc:opendocument:xmlns:{name}"'
    for prefix, name in (
        ("office", "office:1.0"),
        ("style", "style:1.0"),
        ("text", "text:1.0"),
        ("table", "table:1.0"),
        ("draw", "drawing:1.0"),
        ("fo", "xsl-fo-compatible:1.0"),
        ("svg", "svg-compatible:1.0"),
    )
)


def _odt(
    text: str,
    *,
    automatic: str = "",
    pictures: dict[str, bytes] | None = None,
    common: str = "",
    pages: str = "",
) -> bytes:
    """An ``.odt`` as an office suite writes one: its mimetype first and stored,
    common styles and ``pages`` in ``styles.xml``, automatic styles in
    ``content.xml``."""
    if pictures is None:
        pictures = {}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr(
            "mimetype",
            "application/vnd.oasis.opendocument.text",
            compress_type=zipfile.ZIP_STORED,
        )
        package.writestr(
            "content.xml",
            f'<office:document-content {_ODF} xmlns:xlink="http://www.w3.org/1999/xlink">'
            f"<office:automatic-styles>{automatic}</office:automatic-styles>"
            f"<office:body><office:text>{text}</office:text></office:body>"
            "</office:document-content>",
        )
        package.writestr(
            "styles.xml",
            f"<office:document-styles {_ODF}><office:styles>"
            '<style:style style:name="Heading" style:family="paragraph"/>'
            '<style:style style:name="Title" style:family="paragraph"'
            ' style:parent-style-name="Heading">'
            '<style:text-properties fo:font-weight="bold"/></style:style>'
            f"{common}</office:styles>{pages}</office:document-styles>",
        )
        for name, data in pictures.items():
            package.writestr(name, data)
    return out.getvalue()


def _body(read) -> str:
    return read.xhtml.removeprefix("<div>").removesuffix("</div>")


# ── Word ─────────────────────────────────────────────────────────────────────


def _numbered(num_id: str, text: str) -> str:
    return (
        f'<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="{num_id}"/>'
        f"</w:numPr></w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>"
    )


def test_a_words_field_is_the_pages_or_its_last_words() -> None:
    """A page number Word writes in parts is one field, without the number it
    last showed; a field the page has none of keeps its words, and one never
    ended hides nothing after its paragraph."""

    def run(inner: str) -> str:
        return f"<w:r>{inner}</w:r>"

    def char(kind: str) -> str:
        return run(f'<w:fldChar w:fldCharType="{kind}"/>')

    def complex_field(code: str, shown: str, end: str = char("end")) -> str:
        code = run(f"<w:instrText>{code}</w:instrText>")
        shown = run(f"<w:t>{shown}</w:t>")
        return f"{char('begin')}{code}{char('separate')}{shown}{end}"

    read = read_document(
        FileType.docx,
        _docx(
            f"<w:p>{complex_field(' PAGE  \\* roman ', 'iv')}</w:p>"
            f"<w:p>{complex_field(' REF there ', 'Chapter 2')}</w:p>"
            f"<w:p>{complex_field('PAGE', '9', end='')}</w:p>"
            f"<w:p>{run('<w:t>After</w:t>')}</w:p>"
        ),
    )

    field = '<span data-field="PAGE" />'
    assert _body(read) == (f"<p>{field}</p><p>Chapter 2</p><p>{field}</p><p>After</p>")


_W14 = "http://schemas.microsoft.com/office/word/2010/wordml"
_W15 = "http://schemas.microsoft.com/office/word/2012/wordml"


def _on_words(read) -> list[tuple[str, list[str], bool]]:
    """The words each conversation is on, what is said in it, and whether it
    is resolved."""
    root = fromstring(read.xhtml.replace("ac:", "").replace("ri:", ""))
    return [
        (
            "|".join(
                "".join(span.itertext())
                for span in root.iter("span")
                if each.mark in (span.get("data-comments") or "").split()
            ),
            [f"{said.author}: {said.body}" for said in each.said],
            each.resolved,
        )
        for each in read.comments
    ]


def test_a_word_files_comments_are_on_their_words() -> None:
    """With the replies to each and whether it is resolved. One on no words is
    on the line it stands in, and a footnote's words are not on its text's."""

    def says(number: int, words: str, last: str) -> str:
        return (
            f'<w:comment w:id="{number}" w:author="Ann"'
            f' w:date="2024-05-0{number + 1}T10:00:00Z">'
            f"<w:p><w:r><w:annotationRef/></w:r><w:r><w:t>{words}</w:t></w:r></w:p>"
            f'<w:p w14:paraId="{last}" xmlns:w14="{_W14}"><w:r><w:t>so</w:t><w:tab/>'
            "<w:t>there</w:t></w:r></w:p></w:comment>"
        )

    def run(words: str) -> str:
        return f"<w:r><w:t>{words}</w:t></w:r>"

    def mark(at: str, number: int) -> str:
        if at == "Reference":
            return f'<w:r><w:commentReference w:id="{number}"/></w:r>'
        return f'<w:commentRange{at} w:id="{number}"/>'

    body = (
        f"<w:p>{run('One ')}{mark('Start', 0)}{mark('Start', 1)}{run('two')}"
        f'<w:r><w:footnoteReference w:id="7"/></w:r></w:p>'
        f"<w:p>{run('three')}{mark('End', 0)}{mark('Reference', 0)}{mark('End', 1)}"
        f"{mark('Reference', 1)}{run(' four')}</w:p>"
        f"<w:p>{run('A line')}{mark('Reference', 2)}</w:p>"
        f"{mark('Start', 3)}<w:p>{run('Last')}</w:p>{mark('End', 3)}"
    )
    extended = "".join(
        f'<x:commentEx xmlns:x="{_W15}" x:paraId="{own}" {more}/>'
        for own, more in (("A", 'x:done="1"'), ("B", 'x:paraIdParent="A" x:done="1"'))
    )
    read = read_document(
        FileType.docx,
        _docx(
            body,
            comments=says(0, "Why?", "A")
            + says(1, "Because", "B")
            + says(2, "Here", "C")
            + says(3, "End", "D"),
            commentsExtended=extended,
            footnotes=f'<w:footnote w:id="7"><w:p>{run("aside")}</w:p></w:footnote>',
        ),
    )
    assert _on_words(read) == [
        (
            "two|three",
            ["Ann: Why?\n\nso\tthere", "Ann: Because\n\nso\tthere"],
            True,
        ),
        ("A line", ["Ann: Here\n\nso\tthere"], False),
        ("Last", ["Ann: End\n\nso\tthere"], False),
    ]
    assert read.comments[0].said[0].at == datetime(2024, 5, 1, 10, tzinfo=UTC)


def test_comments_past_what_a_document_holds_are_refused(monkeypatch) -> None:
    monkeypatch.setattr(document_import, "MAX_TABLE_BYTES", 400)
    comments = "".join(
        f'<w:comment w:id="{number}"><w:p><w:r><w:t>Hm</w:t></w:r></w:p></w:comment>'
        for number in range(2)
    )
    with pytest.raises(FileContentError, match=FileMessages.TOO_LARGE_TO_CONVERT):
        read_document(FileType.docx, _docx("<w:p/>", comments=comments))


def test_a_words_field_looks_as_what_it_shows() -> None:
    """Its first word's format and language, not those of the marks around it."""

    def char(kind: str) -> str:
        return f'<w:r><w:fldChar w:fldCharType="{kind}"/></w:r>'

    read = read_document(
        FileType.docx,
        _docx(
            f"<w:p>{char('begin')}<w:r><w:instrText>DATE \\@ &quot;d MMMM&quot;"
            f"</w:instrText></w:r>{char('separate')}"
            '<w:r><w:rPr><w:b/><w:lang w:val="de-DE"/></w:rPr><w:t>3</w:t></w:r>'
            f"<w:r><w:t> Mai</w:t></w:r>{char('end')}</w:p>"
        ),
    )
    assert _body(read) == (
        '<p><strong><span data-field="DATE" data-format="d MMMM" lang="de" />'
        "</strong></p>"
    )


def test_a_header_is_found_wherever_its_file_says_it_is() -> None:
    """By a path from the package's root or from the document's folder, with
    the links of its own part."""
    kind = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    rels = "http://schemas.openxmlformats.org/package/2006/relationships"

    def related(name: str, target: str, mode: str = "") -> str:
        return (
            f'<Relationships xmlns="{rels}"><Relationship Id="r1"'
            f' Type="{kind}/{name}" Target="{target}"{mode}/></Relationships>'
        )

    for target, part in (
        ("/word/header1.xml", "word/header1.xml"),
        ("./parts/../parts/header1.xml", "word/parts/header1.xml"),
    ):
        folder, name = part.rsplit("/", 1)
        out = io.BytesIO(
            _docx(
                "<w:p><w:r><w:t>Text</w:t></w:r></w:p><w:sectPr>"
                f'<w:headerReference xmlns:r="{kind}" w:type="default" r:id="r1"/>'
                "</w:sectPr>"
            )
        )
        with zipfile.ZipFile(out, "a") as package:
            package.writestr("word/_rels/document.xml.rels", related("header", target))
            package.writestr(
                part,
                f'<w:hdr {_W} xmlns:r="{kind}"><w:p><w:hyperlink r:id="r1"><w:r>'
                "<w:t>Us</w:t></w:r></w:hyperlink></w:p></w:hdr>",
            )
            package.writestr(
                f"{folder}/_rels/{name}.rels",
                related("hyperlink", "https://a.test/", ' TargetMode="External"'),
            )
        [(_, _, words)] = read_document(FileType.docx, out.getvalue()).headers
        assert words == ('<div><p><a href="https://a.test/">Us</a></p></div>')


def test_a_headers_tabs_put_its_words_at_the_left_center_and_right() -> None:
    """At the stops of its style and its own, past those its words reach; a
    line at one place is aligned there, and a tab to no such stop stays."""
    kind = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    rels = "http://schemas.openxmlformats.org/package/2006/relationships"

    def words(text: str) -> str:
        return f"<w:t>{text}</w:t>"

    def header(*pieces: str, own: str = "") -> str:
        out = io.BytesIO(
            _docx(
                f'<w:sectPr><w:headerReference xmlns:r="{kind}" r:id="r1"/></w:sectPr>',
                styles='<w:style w:type="paragraph" w:styleId="Header"><w:pPr><w:tabs>'
                '<w:tab w:val="center" w:pos="4680"/><w:tab w:val="right" w:pos="9360"/>'
                "</w:tabs></w:pPr></w:style>",
            )
        )
        with zipfile.ZipFile(out, "a") as package:
            package.writestr(
                "word/_rels/document.xml.rels",
                f'<Relationships xmlns="{rels}"><Relationship Id="r1"'
                f' Type="{kind}/header" Target="header1.xml"/></Relationships>',
            )
            package.writestr(
                "word/header1.xml",
                f'<w:hdr {_W}><w:p><w:pPr><w:pStyle w:val="Header"/>'
                f"<w:tabs>{own}</w:tabs></w:pPr><w:r><w:rPr><w:b/></w:rPr>"
                f"{''.join(pieces)}</w:r></w:p></w:hdr>",
            )
        [(_, _, read)] = read_document(FileType.docx, out.getvalue()).headers
        return re.sub(r' style="border[^"]*"', "", read)

    def cells(*texts: str) -> str:
        tds = "".join(
            f'<td><p style="text-align: {side}">{f"<strong>{t}</strong>" if t else ""}</p></td>'
            for side, t in zip(
                ("left", "center", "right") if len(texts) == 3 else ("left", "right"),
                texts,
            )
        )
        return f'<div><table data-auto-fit="window"><tr>{tds}</tr></table></div>'

    tab = "<w:tab/>"
    a, b, c = map(words, "abc")
    assert header(a, tab, b, tab, c) == cells("a", "b", "c")
    assert header(a, tab, tab, c) == cells("a", "c")
    assert header(words("long " * 12), tab, c) == cells("long " * 12, "c")
    assert header(a, '<w:ptab w:alignment="right"/>', c) == cells("a", "c")
    assert header(tab, b) == (
        '<div><p style="text-align: center"><strong>b</strong></p></div>'
    )
    left = '<w:tab w:val="left" w:pos="720"/><w:tab w:val="clear" w:pos="4680"/>'
    assert header(a, tab, b, tab, c, own=left).count("<td>") == 2


def test_a_word_file_reads_as_its_styles_lists_tables_and_pictures_say() -> None:
    """Headings, formatting, lists and links. A paragraph style formats its
    text and a run can undo it; separate lists stay separate; a table keeps its
    merged cells and header row; a picture is named by its part and handed
    back; tracked changes read accepted and a contents table is left out. A
    table nested past the limit is kept as its rows' text."""
    document = Document()
    document.add_heading("Fete plan", 0)
    document.add_heading("Stalls", 2)
    line = document.add_paragraph("Bring ")
    line.add_run("cakes").bold = True
    line.add_run(" and ")
    jam = line.add_run("jam")
    jam.italic = jam.underline = True
    document.add_paragraph("Tombola", style="List Bullet")
    document.add_paragraph("Raffle tickets", style="List Bullet 2")
    document.add_paragraph("Bins", style="List Bullet")
    document.add_paragraph("First", style="List Number")
    document.add_paragraph("Second", style="List Number")
    linked = document.add_paragraph("See ")
    link = OxmlElement("w:hyperlink")
    link.set(
        qn("r:id"),
        linked.part.relate_to(
            "https://example.org/fete", RELATIONSHIP_TYPE.HYPERLINK, is_external=True
        ),
    )
    run = OxmlElement("w:r")
    words = OxmlElement("w:t")
    words.text = "the site"
    run.append(words)
    link.append(run)
    linked._p.append(link)

    styled = Document()
    shout = styled.styles.add_style("Shout", WD_STYLE_TYPE.PARAGRAPH)
    shout.font.bold = True
    shout.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    styled.add_paragraph("Loud ", style="Shout").add_run("quiet").bold = False

    tabled = Document()
    table = tabled.add_table(rows=3, cols=3, style="Table Grid")
    for row in range(3):
        for column in range(3):
            table.cell(row, column).text = f"{row}{column}"
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    table.cell(0, 0).merge(table.cell(0, 1))
    table.cell(1, 2).merge(table.cell(2, 2))

    # Lines between its rows alone, a style that borders some of its rows, then
    # no style named where the default one has every line.
    ruled = Document()
    for style in ("Table Grid", "Light Shading"):
        table = ruled.add_table(rows=2, cols=1, style=style)
        table.cell(0, 0).text = style
    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right"):
        line = OxmlElement(f"w:{side}")
        line.set(qn("w:val"), "none")
        borders.append(line)
    ruled.tables[0]._tbl.tblPr.append(borders)
    ruled.add_table(rows=1, cols=1)
    del ruled.styles["Normal Table"].element.attrib[qn("w:default")]
    ruled.styles["Table Grid"].element.set(qn("w:default"), "1")

    pictured = Document()
    pictured.add_picture(io.BytesIO(_png()), width=Inches(1))

    def widths(columns: int, px: float) -> str:
        column = f'<col style="width: {px}px" />'
        return f'data-auto-fit="fixed"><colgroup>{column * columns}</colgroup>'

    decimal = 'style="list-style-type: decimal"'
    cases: dict[str, tuple[bytes, str, dict[str, bytes]]] = {
        "headings, formatting, lists and links": (
            _saved(document),
            (
                '<p data-style="title"><span style="color: #17365d; font-size: 37.82px">Fete plan</span></p><h2><span style="color: theme:primary; font-size: 18.91px">Stalls</span></h2>'
                "<p>Bring <strong>cakes</strong> and <em><u>jam</u></em></p>"
                "<ul><li><p>Tombola</p><ul><li><p>Raffle tickets</p></li></ul></li>"
                "<li><p>Bins</p></li></ul>"
                f"<ol {decimal}><li><p>First</p></li><li><p>Second</p></li></ol>"
                '<p>See <a href="https://example.org/fete">the site</a></p>'
            ),
            {},
        ),
        "a paragraph style": (
            _saved(styled),
            '<p style="text-align: center"><strong>Loud </strong>quiet</p>',
            {},
        ),
        "separate lists": (
            _docx(_numbered("1", "a") + _numbered("1", "b") + _numbered("2", "c")),
            "<ul><li><p>a</p></li><li><p>b</p></li></ul><ul><li><p>c</p></li></ul>",
            {},
        ),
        "a list counting from 3, on past a paragraph, and one starting over at 7": (
            _docx(
                _numbered("1", "c")
                + _numbered("1", "d")
                + "<w:p><w:r><w:t>aside</w:t></w:r></w:p>"
                + _numbered("1", "e")
                + _numbered("2", "g"),
                numbering=(
                    '<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0">'
                    '<w:start w:val="3"/><w:numFmt w:val="decimal"/></w:lvl>'
                    '</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/>'
                    '</w:num><w:num w:numId="2"><w:abstractNumId w:val="0"/>'
                    '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="7"/>'
                    "</w:lvlOverride></w:num>"
                ),
            ),
            (
                f'<ol start="3" {decimal}><li><p>c</p></li><li><p>d</p></li></ol>'
                f'<p>aside</p><ol start="5" {decimal}><li><p>e</p></li></ol>'
                f'<ol start="7" {decimal}><li><p>g</p></li></ol>'
            ),
            {},
        ),
        "a table": (
            _saved(tabled),
            (
                f"<table {widths(3, 209.45)}"
                '<tr><th colspan="2"><p>00</p><p>01</p></th><th><p>02</p></th></tr>'
                '<tr><td><p>10</p></td><td><p>11</p></td><td rowspan="2"><p>12</p><p>22</p></td></tr>'
                "<tr><td><p>20</p></td><td><p>21</p></td></tr>"
                "</table>"
            ),
            {},
        ),
        "a table's own borders": (
            _saved(ruled),
            (
                f"<table {widths(1, 628.36)}"
                '<tr><td style="border-top: none; border-right: none;'
                ' border-left: none"><p>Table Grid</p></td></tr>'
                '<tr><td style="border-right: none; border-bottom: none;'
                ' border-left: none"><p data-blank="true" /></td></tr></table>'
                f"<table {widths(1, 628.36)}<tr><td><p>Light Shading</p></td></tr>"
                '<tr><td><p data-blank="true" /></td></tr></table>'
                f"<table {widths(1, 628.36)}"
                '<tr><td><p data-blank="true" /></td></tr></table>'
            ),
            {},
        ),
        "a picture": (
            _saved(pictured),
            (
                '<p><ac:image ac:width="105" ac:height="52">'
                '<ri:attachment ri:filename="word/media/image1.png" /></ac:image></p>'
            ),
            {"word/media/image1.png": _png()},
        ),
        "a cell's shading, alignment and borders": (
            _docx(
                '<w:p><w:pPr><w:jc w:val="both"/></w:pPr><w:r><w:t>Even</w:t></w:r>'
                "</w:p><w:tbl><w:tr><w:tc><w:tcPr>"
                '<w:shd w:val="clear" w:color="auto" w:fill="FFF2CC"/>'
                '<w:tcBorders><w:top w:val="single" w:sz="12" w:color="auto"/>'
                '<w:start w:val="dotDash" w:sz="4" w:color="FF0000"/>'
                '<w:bottom w:val="nil"/></w:tcBorders><w:vAlign w:val="center"/>'
                '</w:tcPr><w:p><w:pPr><w:jc w:val="end"/></w:pPr><w:r><w:t>5</w:t>'
                '</w:r></w:p></w:tc><w:tc><w:tcPr><w:shd w:fill="auto"/></w:tcPr>'
                "<w:p><w:r><w:t>plain</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
            ),
            (
                '<p style="text-align: justify">Even</p><table><tr>'
                '<td style="background-color: #fff2cc; vertical-align: middle;'
                " border-top: 2.00px solid #000000; border-right: none;"
                " border-bottom: none;"
                ' border-left: 0.67px dashed #ff0000">'
                '<p style="text-align: right">5</p></td>'
                '<td style="border-top: none; border-right: none;'
                ' border-bottom: none; border-left: none"><p>plain</p></td>'
                "</tr></table>"
            ),
            {},
        ),
        "tracked changes and a contents table": (
            _docx(
                "<w:sdt><w:sdtPr><w:docPartObj><w:docPartGallery"
                ' w:val="Table of Contents"/></w:docPartObj></w:sdtPr>'
                "<w:sdtContent><w:p><w:r><w:t>Contents</w:t></w:r></w:p>"
                "</w:sdtContent></w:sdt>"
                "<w:p><w:r><w:t xml:space='preserve'>Tea </w:t></w:r>"
                "<w:ins><w:r><w:t>at four</w:t></w:r></w:ins>"
                "<w:del><w:r><w:delText>at three</w:delText></w:r></w:del></w:p>"
                '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
                "<w:r><w:t>Outlined</w:t></w:r></w:p>"
            ),
            "<p>Tea at four</p><h1>Outlined</h1>",
            {},
        ),
    }
    for case, (data, body, pictures) in cases.items():
        read = read_document(FileType.docx, data)
        assert (_body(read), read.pictures) == (body, pictures), case

    cell = "<w:tc><w:p><w:r><w:t>deep</w:t></w:r></w:p></w:tc>"
    for _ in range(document_import._MAX_TABLE_DEPTH):
        cell = f"<w:tc><w:tbl><w:tr>{cell}</w:tr></w:tbl></w:tc>"

    read = read_document(FileType.docx, _docx(f"<w:tbl><w:tr>{cell}</w:tr></w:tbl>"))

    assert read.xhtml.count("<table>") == document_import._MAX_TABLE_DEPTH
    assert "<p>deep</p>" in read.xhtml


def test_a_word_file_keeps_its_first_sections_page_breaks_and_indents() -> None:
    """The paper, margins and hyphenation are the first section's; a page
    break between blocks stays one, wherever Word keeps it, and the ones it
    only drew last time do not; a list item's indent is what it adds to its
    list's; a table is fitted only where Word plainly says so."""

    def paragraph(text: str, properties: str = "", before: str = "") -> str:
        return (
            f"<w:p><w:pPr>{properties}</w:pPr>"
            f"<w:r>{before}<w:t>{text}</w:t></w:r></w:p>"
        )

    def section(width: int, height: int, margins: str) -> str:
        return f'<w:sectPr><w:pgSz w:w="{width}" w:h="{height}"/>{margins}</w:sectPr>'

    def table(properties: str, cell: str = "") -> str:
        return (
            f"<w:tbl><w:tblPr>{properties}</w:tblPr><w:tr><w:tc><w:tcPr>{cell}"
            f"</w:tcPr>{paragraph('in', before=page)}</w:tc></w:tr></w:tbl>"
        )

    page = '<w:br w:type="page"/>'
    auto = '<w:tblW w:w="0" w:type="auto"/>'
    margins = '<w:pgMar w:top="-720" w:right="1080" w:bottom="1440" w:left="0"/>'
    body = (
        paragraph("First", '<w:pageBreakBefore/><w:ind w:left="1100"/>')
        + paragraph("Style", '<w:pStyle w:val="Chapter"/>')
        + paragraph(
            "Unstyled",
            '<w:pStyle w:val="Chapter"/><w:pageBreakBefore w:val="0"/>'
            '<w:ind w:start="0" w:hanging="360"/>',
        )
        + paragraph("after", before=f"<w:t>Before</w:t>{page}")
        + paragraph("Drawn", before="<w:lastRenderedPageBreak/>")
        + f"<w:p><w:r>{page}</w:r></w:p>"
        + paragraph("Item", '<w:numPr><w:numId w:val="1"/></w:numPr>', page)
        + paragraph(
            "Further",
            '<w:numPr><w:numId w:val="1"/></w:numPr><w:ind w:left="1270"/>',
        )
        + paragraph("Turned", section(15_840, 12_240, margins))
        + table('<w:tblW w:w="5000" w:type="pct"/>')
        + table(auto)
        + table(auto, '<w:tcW w:w="4000" w:type="dxa"/>')
        + table(f'{auto}<w:tblLayout w:type="fixed"/>')
        + section(11_906, 16_838, "")
    )
    read = read_document(
        FileType.docx,
        _docx(
            body,
            styles=(
                '<w:style w:type="paragraph" w:styleId="Chapter"><w:pPr>'
                '<w:pageBreakBefore/><w:ind w:left="550" w:right="275"/></w:pPr>'
                "</w:style>"
            ),
            numbering=(
                '<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0">'
                '<w:numFmt w:val="bullet"/><w:pPr><w:ind w:left="720"/></w:pPr>'
                '</w:lvl></w:abstractNum><w:num w:numId="1">'
                '<w:abstractNumId w:val="0"/></w:num>'
            ),
            settings="<w:autoHyphenation/>",
        ),
    )

    bare = (
        "border-top: none; border-right: none; border-bottom: none; border-left: none"
    )
    row = f'<tr><td style="{bare}"><p>in</p></td></tr>'
    assert _body(read) == (
        '<p style="margin-left: 80px">First</p>'
        '<p style="margin-left: 40px; margin-right: 20px; break-before: page">'
        "Style</p>"
        '<p style="margin-right: 20px">Unstyled</p>'
        '<p>Before<br style="break-after: page" />after</p>'
        "<p>Drawn</p>"
        '<p><br style="break-after: page" /></p>'
        '<ul><li><p>Item</p></li><li style="margin-left: 40px"><p>Further</p></li></ul>'
        "<p>Turned</p>"
        f'<table data-auto-fit="window">{row}</table>'
        f'<table data-auto-fit="contents">{row}</table>'
        f"<table>{row}</table><table>{row}</table>"
    )
    assert read.page == {
        "pgSz": {"w": 15_840, "h": 12_240, "orient": "landscape"},
        "pgMar": {"top": 720, "right": 1080, "bottom": 1440, "left": 0},
        "autoHyphenation": True,
    }
    assert read_document(FileType.docx, _docx(paragraph("No page"))).page == {}


def test_a_word_file_keeps_its_look() -> None:
    """Colors, highlights, fonts and sizes, but for a theme's font and the
    editor's own size; spacing, with none between paragraphs of a style that
    asks for none; how lists count and are marked, an override's too; column
    widths; blank lines; and a link to a heading."""

    def level(kind: str, text: str) -> str:
        return (
            f'<w:lvl w:ilvl="0"><w:numFmt w:val="{kind}"/><w:lvlText w:val="{text}"/>'
            "</w:lvl>"
        )

    def number(num_id: int, abstract: int, own: str = "") -> str:
        return (
            f'<w:num w:numId="{num_id}"><w:abstractNumId w:val="{abstract}"/>{own}'
            "</w:num>"
        )

    def run(properties: str, text: str) -> str:
        return f"<w:r><w:rPr>{properties}</w:rPr><w:t>{text}</w:t></w:r>"

    space = '<w:spacing w:before="110" w:after="220" w:line="{}" w:lineRule="{}"/>'
    styles = (
        "<w:docDefaults><w:rPrDefault><w:rPr>"
        '<w:rFonts w:asciiTheme="minorHAnsi"/><w:sz w:val="22"/></w:rPr></w:rPrDefault>'
        '<w:pPrDefault><w:pPr><w:spacing w:after="110"/></w:pPr></w:pPrDefault>'
        "</w:docDefaults>"
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
        '<w:name w:val="Normal"/><w:rPr><w:rFonts w:ascii="Georgia"/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Close"><w:pPr><w:contextualSpacing/>'
        f"{space.format(360, 'auto')}</w:pPr></w:style>"
        '<w:style w:type="character" w:styleId="Link"><w:name w:val="Hyperlink"/>'
        '<w:rPr><w:color w:val="0563C1"/></w:rPr></w:style>'
        '<w:style w:type="table" w:styleId="Grid"><w:pPr><w:spacing w:after="0"/>'
        "</w:pPr></w:style>"
    )
    close = (
        '<w:p><w:pPr><w:pStyle w:val="Close"/></w:pPr><w:r><w:t>{}</w:t></w:r></w:p>'
    )
    top = run('<w:sz w:val="22"/>', "Top")
    override = (
        f'<w:lvlOverride w:ilvl="0">{level("bullet", chr(0x2605))}</w:lvlOverride>'
    )
    read = read_document(
        FileType.docx,
        _docx(
            '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
            f'<w:bookmarkStart w:name="_Top"/>{top}</w:p><w:p>'
            + run("", "a")
            + run('<w:rFonts w:asciiTheme="minorHAnsi"/>', "b")
            + run('<w:color w:val="C00000"/><w:sz w:val="40"/>', "c")
            + run('<w:highlight w:val="yellow"/><w:color w:val="auto"/>', "d")
            + '<w:hyperlink w:anchor="_Top">'
            + run('<w:rStyle w:val="Link"/>', "e")
            + "</w:hyperlink></w:p>"
            + close.format("one")
            + close.format("two")
            + f"<w:p><w:pPr>{space.format(480, 'exact')}</w:pPr></w:p>"
            + _numbered("1", "i")
            + _numbered("2", "box")
            + _numbered("3", "own")
            + '<w:tbl><w:tblPr><w:tblStyle w:val="Grid"/></w:tblPr><w:tblGrid>'
            '<w:gridCol w:w="1100"/><w:gridCol w:w="2200"/></w:tblGrid><w:tr>'
            + "<w:tc><w:p><w:r><w:t>x</w:t></w:r></w:p></w:tc>" * 2
            + "</w:tr></w:tbl>",
            styles=styles,
            numbering=(
                f'<w:abstractNum w:abstractNumId="0">{level("lowerRoman", "%1.")}'
                '</w:abstractNum><w:abstractNum w:abstractNumId="1">'
                f"{level('bullet', chr(0xF0A7))}</w:abstractNum>"
                + number(1, 0)
                + number(2, 1)
                + number(3, 1, override)
            ),
        ),
    )

    georgia = "font-family: Georgia"
    after = "margin-top: 0px; margin-bottom: 8px; line-height: 100%"
    bare = "; ".join(f"border-{side}: none" for side in document_import._DOCX_SIDES)
    bare = bare.partition("; border-inside")[0]
    cell = (
        f'<td style="{bare}"><p style="margin-top: 0px; margin-bottom: 0px;'
        f' line-height: 100%"><span style="{georgia}">x</span></p></td>'
    )

    def spaced(before: int, after: int, text: str) -> str:
        return (
            f'<p style="margin-top: {before}px; margin-bottom: {after}px;'
            f' line-height: 150%"><span style="{georgia}">{text}</span></p>'
        )

    def item(tag: str, marker: str, text: str) -> str:
        return (
            f'<{tag} style="list-style-type: {marker}"><li style="{after}"><p>'
            f'<span style="{georgia}">{text}</span></p></li></{tag}>'
        )

    # The style of the two close ones is based on none, so it isn't in Georgia.
    plain = [
        spaced(8, 0, "one").replace(f'<span style="{georgia}">one</span>', "one"),
        spaced(0, 16, "two").replace(f'<span style="{georgia}">two</span>', "two"),
    ]
    assert _body(read) == (
        f'<h1 id="_Top" style="{after}"><span style="{georgia}; font-size: 16px">Top'
        "</span></h1>"
        f'<p style="{after}"><span style="{georgia}">a</span>b'
        f'<span style="color: #c00000; {georgia}; font-size: 29.09px">c</span>'
        f'<span style="background-color: #ffff00; {georgia}">d</span>'
        f'<a href="#_Top"><span style="{georgia}">e</span></a></p>'
        + "".join(plain)
        + '<p style="margin-top: 8px; margin-bottom: 16px; line-height: 181.8%"'
        ' data-blank="true" />'
        + item("ol", "lower-roman", "i")
        + item("ul", "&quot;\u25aa&quot;", "box")
        + item("ul", "&quot;\u2605&quot;", "own")
        + '<table data-auto-fit="fixed"><colgroup><col style="width: 80px" />'
        f'<col style="width: 160px" /></colgroup><tr>{cell}{cell}</tr></table>'
    )


def test_a_word_file_keeps_picture_bullets_line_heights_and_columns() -> None:
    """A height in points is a multiple of the text's own line; a font Word
    couldn't find is the one it drew instead; a section in columns is laid out
    side by side where it says what goes in each."""

    def line(text: str, height: int, rule: str, size: int = 22) -> str:
        return (
            f'<w:p><w:pPr><w:spacing w:line="{height}" w:lineRule="{rule}"/></w:pPr>'
            f'<w:r><w:rPr><w:sz w:val="{size}"/></w:rPr><w:t>{text}</w:t></w:r></w:p>'
        )

    def heading(text: str) -> str:
        return (
            '<w:p><w:pPr><w:outlineLvl w:val="1"/></w:pPr>'
            f"<w:r><w:t>{text}</w:t></w:r></w:p>"
        )

    def section(columns: int) -> str:
        return f'<w:p><w:pPr><w:sectPr><w:cols w:num="{columns}"/></w:sectPr></w:pPr></w:p>'

    relationships = (
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    )
    data = _docx(
        _numbered("1", "dot")
        + line("exact", 528, "exact")
        + line("fits", 100, "atLeast")
        + line("least", 528, "atLeast", 44)
        + '<w:p><w:r><w:rPr><w:rFonts w:ascii="Gone"/></w:rPr><w:t>f</w:t></w:r></w:p>'
        + section(1)
        + heading("One")
        + "<w:p><w:r><w:t>a</w:t></w:r></w:p>"
        + heading("Two")
        + section(2),
        numbering=(
            f'<w:numPicBullet w:numPicBulletId="3" xmlns:r="{relationships}">'
            '<w:pict><v:imagedata xmlns:v="urn:schemas-microsoft-com:vml" r:id="b1"/>'
            '</w:pict></w:numPicBullet><w:abstractNum w:abstractNumId="0">'
            '<w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/><w:lvlPicBulletId w:val="3"/>'
            '</w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        ),
        fontTable='<w:font w:name="Gone"><w:altName w:val="Georgia,Times"/></w:font>',
    )
    out = io.BytesIO(data)
    with zipfile.ZipFile(out, "a") as package:
        package.writestr("word/media/b.png", _png())
        package.writestr(
            "word/_rels/numbering.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            f'relationships"><Relationship Id="b1" Type="{relationships}/image"'
            ' Target="media/b.png"/></Relationships>',
        )
    read = read_document(FileType.docx, out.getvalue())

    height = "margin-top: 0px; margin-bottom: 0px; line-height: {}%"
    assert _body(read) == (
        '<ul data-bullet="word/media/b.png"><li><p>dot</p></li></ul>'
        + f'<p style="{height.format(200)}">exact</p>'
        + f'<p style="{height.format(100)}">fits</p>'
        + f'<p style="{height.format(100)}"><span style="font-size: 32px">least</span></p>'
        + '<p><span style="font-family: Georgia">f</span></p><p data-blank="true" />'
        "<ac:layout><ac:layout-section><ac:layout-cell><h2>One</h2><p>a</p>"
        '</ac:layout-cell><ac:layout-cell><h2>Two</h2><p data-blank="true" />'
        "</ac:layout-cell></ac:layout-section></ac:layout>"
    )
    assert list(read.pictures) == ["word/media/b.png"]


def test_a_word_column_break_ends_a_column_wherever_it_is() -> None:
    """In the middle of a paragraph, at its end, and before its words."""

    def columns(*paragraphs: str) -> str:
        body = "".join(f"<w:p><w:r>{words}</w:r></w:p>" for words in paragraphs)
        section = '<w:sectPr><w:cols w:num="2"/></w:sectPr>'
        return _body(read_document(FileType.docx, _docx(body + section)))

    left, right = "<w:t>Left</w:t>", "<w:t>Right</w:t>"
    gap = '<w:br w:type="column"/>'
    for paragraphs in (
        (left + gap + right,),
        (left + gap, right),
        (left, gap + right),
    ):
        assert columns(*paragraphs) == (
            "<ac:layout><ac:layout-section><ac:layout-cell><p>Left</p></ac:layout-cell>"
            "<ac:layout-cell><p>Right</p></ac:layout-cell></ac:layout-section></ac:layout>"
        ), paragraphs

    # Each part's lines are as high as its own text makes them.
    spacing = '<w:pPr><w:spacing w:line="528" w:lineRule="exact"/></w:pPr>'
    large = '<w:rPr><w:sz w:val="44"/></w:rPr>'
    read = _body(
        read_document(
            FileType.docx,
            _docx(
                f"<w:p>{spacing}<w:r>{left}{gap}</w:r><w:r>{large}{right}</w:r></w:p>"
                '<w:sectPr><w:cols w:num="2"/></w:sectPr>'
            ),
        )
    )
    assert re.findall(r"line-height: (\d+)%", read) == ["200", "100"]


def test_a_word_picture_keeps_how_text_wraps_around_it() -> None:
    """At the side it is nearer, on a line of its own, or behind or in front of
    the text, as far from it as Word has it; in line where text is on both
    sides."""

    def anchor(across: str, wrap: str, *, relative: str = "column") -> str:
        return (
            '<wp:anchor behindDoc="1" distT="0" distB="139700"><wp:positionH relativeFrom="'
            f'{relative}">{across}</wp:positionH><wp:positionV relativeFrom="paragraph">'
            "<wp:posOffset>-139700</wp:posOffset></wp:positionV>"
            f'<wp:extent cx="914400" cy="914400"/><wp:{wrap}/></wp:anchor>'
        )

    def offset(emu: int) -> str:
        return f"<wp:posOffset>{emu}</wp:posOffset>"

    behind = {"wrap": "behind", "x": "16", "y": "-16"}
    near = {"dist-t": "0", "dist-b": "16"}
    namespace = document_import._WP.strip("{}")
    for xml, wrap in (
        (anchor("<wp:align>right</wp:align>", "wrapSquare"), {"wrap": "right"} | near),
        (anchor(offset(0), "wrapTight"), {"wrap": "left"} | near),
        (anchor(offset(4_000_000), "wrapThrough"), {"wrap": "right"} | near),
        (anchor("<wp:align>center</wp:align>", "wrapSquare"), {}),
        (
            anchor(offset(139_700), "wrapTopAndBottom"),
            {"wrap": "topAndBottom", "x": "16"} | near,
        ),
        # What the wrapping says is over what the anchor does.
        (
            anchor(offset(0), 'wrapSquare distB="0" distR="69850"'),
            {"wrap": "left", "dist-t": "0", "dist-b": "0", "dist-r": "8"},
        ),
        (anchor(offset(139_700), "wrapNone"), behind),
        (anchor(offset(1_054_100), "wrapNone", relative="page"), behind),
        ("<wp:inline/>", {}),
    ):
        (frame,) = fromstring(f'<d xmlns:wp="{namespace}">{xml}</d>')
        assert document_import._docx_wrap(frame) == wrap, xml


_TEXT_BOX_NAMESPACES = " ".join(
    f'xmlns:{prefix}="{getattr(document_import, name).strip("{}")}"'
    for prefix, name in (("wp", "_WP"), ("a", "_A"), ("wps", "_WPS"), ("mc", "_MC"))
)


def _text_box(words: str, look: str = "", frame: str = "wp:inline") -> str:
    """A run with a text box two inches wide and an inch tall, and what
    stands in for it in an older Word."""
    return (
        f"<w:r {_TEXT_BOX_NAMESPACES}><mc:AlternateContent><mc:Choice><w:drawing>"
        f'<{frame}><wp:extent cx="1828800" cy="914400"/><a:graphic><a:graphicData>'
        f"<wps:wsp><wps:spPr>{look}</wps:spPr><wps:txbx><w:txbxContent>{words}"
        "</w:txbxContent></wps:txbx></wps:wsp></a:graphicData></a:graphic>"
        f"</{frame.split()[0]}></w:drawing></mc:Choice><mc:Fallback><w:pict>"
        f"<w:txbxContent>{words}</w:txbxContent></w:pict></mc:Fallback>"
        "</mc:AlternateContent></w:r>"
    )


def test_a_word_groups_parts_are_placed_and_sized_by_it() -> None:
    """The parts of a group in it among them, each to the group's own scale;
    turned and flipped with it; one with nothing to show is left out, and those
    of a group in line are in line."""

    def box(off: int, ext: int, inner: str = "", turn: int = 0) -> str:
        return (
            f'<a:xfrm flipH="1" rot="{turn}"><a:off x="{off}" y="0"/><a:ext cx="{ext}" cy="{ext}"/>'
            f"{inner}</a:xfrm>"
        )

    def shape(off: int, ext: int, fill: str) -> str:
        return f"<wps:wsp><wps:spPr>{box(off, ext)}{fill}</wps:spPr></wps:wsp>"

    red = '<a:solidFill><a:srgbClr val="FF0000"/></a:solidFill>'
    px = 11 * 12_700 // 16
    # Drawn at twice the size its parts give, from 100 px in.
    inner = f'<a:chOff x="{100 * px}" y="0"/><a:chExt cx="{100 * px}" cy="{100 * px}"/>'
    own = f'<a:chOff x="0" y="0"/><a:chExt cx="{50 * px}" cy="{50 * px}"/>'
    nested = (
        f"<wpg:grpSp><wpg:grpSpPr>{box(150 * px, 50 * px, own, 90 * 60_000)}</wpg:grpSpPr>"
        f"{shape(10 * px, 10 * px, red)}</wpg:grpSp>"
    )
    group = (
        f'<wp:extent cx="{200 * px}" cy="{200 * px}"/>{{}}<a:graphic><a:graphicData>'
        f"<wpg:wgp><wpg:grpSpPr>{box(0, 200 * px, inner)}</wpg:grpSpPr>"
        f"{shape(110 * px, 20 * px, red)}{shape(0, 20 * px, '')}{nested}"
        "</wpg:wgp></a:graphicData></a:graphic>"
    )
    namespaces = (
        f'{_TEXT_BOX_NAMESPACES} xmlns:wpg="{document_import._WPG.strip("{}")}"'
    )
    out = "<wp:wrapNone/>"
    read = read_document(
        FileType.docx,
        _docx(
            f"<w:p><w:r {namespaces}><w:drawing><wp:anchor>{group.format(out)}"
            f"</wp:anchor></w:drawing><w:drawing><wp:inline>{group.format('')}"
            "</wp:inline></w:drawing></w:r></w:p>"
        ),
    )
    said = [
        [
            (re.search(rf'{key}="([^"]*)"', tag) or [None, None])[1]
            for key in (
                *("ac:width", "data-x", "data-y", "data-group"),
                *("data-flip-h", "data-rotation"),
            )
        ]
        for tag in re.findall("<ac:shape [^>]*>", read.xhtml)
    ]
    assert said == [
        ["40", "140", "0", "g1", None, None],
        ["20", "0", "60", "g1", "true", "270"],
        ["40", None, None, None, None, None],
        ["20", None, None, None, "true", "270"],
    ]


def _line(text: str, properties: str = "", more: str = "") -> str:
    return f"<w:p><w:pPr>{properties}</w:pPr><w:r><w:t>{text}</w:t></w:r>{more}</w:p>"


def test_a_word_text_box_is_a_shape_with_its_words_in_it() -> None:
    """In its form, size and colors, the theme's among them; its words single
    spaced where the file says nothing of it, and room made for them."""
    look = (
        '<a:xfrm rot="-5400000"/><a:prstGeom prst="roundRect"><a:avLst>'
        '<a:gd name="adj" fmla="val 9000"/></a:avLst></a:prstGeom><a:solidFill>'
        '<a:schemeClr val="accent1"><a:lumMod val="40000"/><a:lumOff val="60000"/>'
        '</a:schemeClr></a:solidFill><a:ln w="12700"><a:solidFill>'
        '<a:prstClr val="black"/></a:solidFill></a:ln>'
    )
    data = _docx(
        _line("before", more=_text_box(_line("In", '<w:jc w:val="right"/>'), look))
        + _line("tall", more=_text_box(_line("word " * 100)))
        + _line("empty", more=_text_box("<w:p/>"))
    )
    out = io.BytesIO(data)
    with zipfile.ZipFile(out, "a") as package:
        package.writestr(
            "word/theme/theme1.xml",
            f"<a:theme {_TEXT_BOX_NAMESPACES}><a:themeElements><a:clrScheme>"
            '<a:accent1><a:srgbClr val="4472C4"/></a:accent1></a:clrScheme>'
            "</a:themeElements></a:theme>",
        )
    body = _body(read_document(FileType.docx, out.getvalue()))

    single = "margin-top: 0px; margin-bottom: 0px; line-height: 100%"
    assert body.startswith(
        '<p>before<ac:shape ac:width="209" ac:height="105" data-shape="roundRect"'
        ' data-fill="#b4c7e7" data-outline="#000000" data-outline-width="1.45"'
        f' data-rotation="270" data-form="adj: 9000"><p style="text-align: right;'
        f' {single}">In</p></ac:shape></p><p>tall<ac:shape ac:width="209"'
    )
    assert f'<p style="text-align: left; {single}">word' in body
    # A hundred words need more than an inch.
    tall = body.partition("tall<ac:shape")[2].partition('ac:height="')[2]
    assert int(tall.partition('"')[0]) > 300
    assert body.endswith("<p>empty</p>")


def test_a_word_text_box_a_shape_cannot_hold_goes_after_its_paragraph() -> None:
    """One with a list, a link or a footnote in it, and one in a footnote; a
    text box beside a footnote stays the paragraph's."""
    note = '<w:r><w:footnoteReference w:id="1"/></w:r>'
    link = "<w:hyperlink><w:r><w:t>link</w:t></w:r></w:hyperlink>"
    plain = _text_box(_line("box"))
    parts = {
        "numbering": '<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0">'
        '<w:numFmt w:val="bullet"/></w:lvl></w:abstractNum><w:num w:numId="1">'
        '<w:abstractNumId w:val="0"/></w:num>'
    }
    footnotes = f'<w:footnote w:id="1">{_line("note", more=plain)}</w:footnote>'
    numbered = '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
    for words, after in (
        (_line("item", numbered), "<ul><li><p>item</p></li></ul>"),
        (_line("a ", more=link), "<p>a link</p>"),
    ):
        read = read_document(
            FileType.docx, _docx(_line("one", more=_text_box(words)), **parts)
        )
        assert _body(read) == f"<p>one</p>{after}"

    noted = '<span data-footnote=""><p>note</p><p>box</p></span>'
    read = read_document(
        FileType.docx, _docx(_line("one", more=plain + note), footnotes=footnotes)
    )
    body = _body(read)
    assert body.startswith("<p>one<ac:shape ")
    assert body.endswith(f">box</p></ac:shape>{noted}</p>")
    read = read_document(
        FileType.docx,
        _docx(
            _line("one", more=_text_box(_line("in", more=note))), footnotes=footnotes
        ),
    )
    assert _body(read) == f"<p>one</p><p>in{noted}</p>"


# ── OpenDocument ─────────────────────────────────────────────────────────────


def _repeated_table(rows: int, cells: int) -> str:
    return (
        f'<table:table><table:table-row table:number-rows-repeated="{rows}">'
        f'<table:table-cell table:number-columns-repeated="{cells}"><text:p>x'
        "</text:p></table:table-cell>"
        '<table:table-cell table:number-columns-repeated="1000"/>'
        "</table:table-row>"
        '<table:table-row table:number-rows-repeated="1000"><table:table-cell/>'
        "</table:table-row></table:table>"
    )


def test_an_opendocument_file_reads_as_its_styles_lists_and_tables_say() -> None:
    """Separate lists stay separate unless one continues; a table in a list
    item keeps its text; repeated rows and cells are written out; a picture
    keeps its size and description."""
    item = "<text:list-item><text:p>{}</text:p></text:list-item>"
    row = "<tr><td><p>x</p></td><td><p>x</p></td><td /></tr>"
    cases: dict[str, tuple[bytes, str, dict[str, bytes]]] = {
        "styles, lists and tables": (
            _odt(
                '<text:p text:style-name="Title">Fete plan</text:p>'
                '<text:h text:outline-level="2">Stalls</text:h>'
                '<text:p text:style-name="P1">All bold</text:p>'
                '<text:p>Bring <text:span text:style-name="T1">jam</text:span>'
                ' x<text:span text:style-name="T2">2</text:span>'
                "<text:note><text:note-body><text:p>A note</text:p></text:note-body>"
                '</text:note> and <text:a xlink:href="https://example.org/">a link'
                "</text:a></text:p>"
                '<text:list text:style-name="L1"><text:list-item><text:p>One</text:p>'
                "<text:list><text:list-item><text:p>One a</text:p></text:list-item>"
                "</text:list></text:list-item>"
                "<text:list-item><text:p>Two</text:p></text:list-item>"
                '<text:list-item text:start-value="7"><text:p>Seven</text:p>'
                "</text:list-item></text:list>"
                "<table:table><table:table-header-rows><table:table-row>"
                "<table:table-cell><text:p>H1</text:p></table:table-cell>"
                "<table:table-cell><text:p>H2</text:p></table:table-cell>"
                "</table:table-row></table:table-header-rows><table:table-row>"
                '<table:table-cell table:number-columns-spanned="2"><text:p>wide'
                "</text:p></table:table-cell><table:covered-table-cell/>"
                "</table:table-row></table:table>"
                "<text:table-of-content><text:index-body><text:p>Contents</text:p>"
                "</text:index-body></text:table-of-content>",
                automatic=(
                    '<style:style style:name="P1" style:family="paragraph">'
                    '<style:text-properties fo:font-weight="bold"/></style:style>'
                    '<style:style style:name="T1" style:family="text">'
                    '<style:text-properties fo:font-style="italic"/></style:style>'
                    '<style:style style:name="T2" style:family="text">'
                    '<style:text-properties style:text-position="super 58%"/>'
                    "</style:style>"
                    '<text:list-style style:name="L1">'
                    '<text:list-level-style-number text:level="1" style:num-format="1" text:start-value="2"/>'
                    '<text:list-level-style-bullet text:level="2"/></text:list-style>'
                ),
            ),
            (
                '<p data-style="title">Fete plan</p><h2>Stalls</h2>'
                "<p><strong>All bold</strong></p>"
                "<p>Bring <em>jam</em> x<sup>2</sup>"
                '<span data-footnote=""><p>A note</p></span> and '
                '<a href="https://example.org/">a link</a></p>'
                '<ol start="2" style="list-style-type: decimal"><li><p>One</p><ul><li><p>One a</p></li></ul></li>'
                '<li><p>Two</p></li></ol><ol start="7" style="list-style-type: decimal">'
                "<li><p>Seven</p></li></ol>"
                "<table><tr><th><p>H1</p></th><th><p>H2</p></th></tr>"
                '<tr><td colspan="2"><p>wide</p></td></tr></table>'
            ),
            {},
        ),
        "a cell's fill, alignment and borders": (
            _odt(
                '<text:h text:style-name="P2">Right</text:h><table:table>'
                '<table:table-row><table:table-cell table:style-name="Table1.A1">'
                '<text:p text:style-name="P3">5</text:p></table:table-cell>'
                '<table:table-cell table:style-name="Table1.B1"><text:p>plain'
                "</text:p></table:table-cell></table:table-row></table:table>",
                automatic=(
                    '<style:style style:name="P2" style:family="paragraph">'
                    '<style:paragraph-properties fo:text-align="end"/></style:style>'
                    '<style:style style:name="P3" style:family="paragraph"'
                    ' style:parent-style-name="P2"/>'
                    '<style:style style:name="Table1.A1" style:family="table-cell">'
                    '<style:table-cell-properties fo:background-color="#dee6ef"'
                    ' style:vertical-align="bottom" fo:border="0.5pt solid #000000"'
                    ' fo:border-top="none"/></style:style>'
                    '<style:style style:name="Table1.B1" style:family="table-cell">'
                    '<style:table-cell-properties fo:background-color="transparent"'
                    ' style:vertical-align="automatic"/></style:style>'
                ),
            ),
            (
                '<h1 style="text-align: right">Right</h1><table><tr>'
                '<td style="background-color: #dee6ef; vertical-align: bottom;'
                " border-top: none; border-right: 1px solid #000000;"
                " border-bottom: 1px solid #000000;"
                ' border-left: 1px solid #000000">'
                '<p style="text-align: right">5</p></td><td><p>plain</p></td>'
                "</tr></table>"
            ),
            {},
        ),
        "separate lists unless one continues": (
            _odt(
                f"<text:list>{item.format('a')}</text:list>"
                f"<text:list>{item.format('b')}</text:list>"
                f'<text:list text:continue-numbering="true">{item.format("c")}</text:list>'
            ),
            "<ul><li><p>a</p></li></ul><ul><li><p>b</p></li><li><p>c</p></li></ul>",
            {},
        ),
        "a table in a list item": (
            _odt(
                "<text:list><text:list-item><text:p>Stalls</text:p>"
                "<table:table><table:table-row><table:table-cell><text:p>Cakes"
                "</text:p></table:table-cell></table:table-row></table:table>"
                "</text:list-item></text:list>"
            ),
            "<ul><li><p>Stalls</p><table><tr><td><p>Cakes</p></td></tr></table></li></ul>",
            {},
        ),
        "repeated rows and cells": (
            _odt(_repeated_table(2, 2)),
            f"<table>{row}{row}<tr><td /></tr></table>",
            {},
        ),
        "a picture": (
            _odt(
                '<text:p><draw:frame svg:width="2.54cm" svg:height="1.27cm">'
                '<draw:image xlink:href="Pictures/a.png"/>'
                "<svg:desc>A red box</svg:desc></draw:frame></text:p>",
                pictures={"Pictures/a.png": _png()},
            ),
            (
                '<p><ac:image ac:alt="A red box" ac:width="105" ac:height="52">'
                '<ri:attachment ri:filename="Pictures/a.png" /></ac:image></p>'
            ),
            {"Pictures/a.png": _png()},
        ),
    }
    for case, (data, body, pictures) in cases.items():
        read = read_document(FileType.odt, data)
        assert (_body(read), read.pictures) == (body, pictures), case


def test_an_opendocument_files_comments_are_on_their_words() -> None:
    def note(name: str, words: str, more: str = "") -> str:
        return (
            f'<office:annotation office:name="{name}" {more}'
            ' xmlns:dc="http://purl.org/dc/elements/1.1/"'
            ' xmlns:loext="urn:org:documentfoundation:names:experimental:office'
            ':xmlns:loext:1.0"><dc:creator>Bo</dc:creator>'
            "<dc:date>2024-05-01T10:00:00.123456789</dc:date>"
            f"<text:p>{words}<text:line-break/>now</text:p></office:annotation>"
        )

    def ends(name: str) -> str:
        return f'<office:annotation-end office:name="{name}"/>'

    why = note("a", "Why?", 'loext:resolved="true"')
    so = note("b", "So", 'loext:parent-name="a"')
    read = read_document(
        FileType.odt,
        _odt(
            f"<text:p>One {why}two<text:s/>{so}three{ends('a')}{ends('b')} four</text:p>"
            f"<text:p>A line{note('c', 'Here')}</text:p><text:p>Last</text:p>"
        ),
    )
    assert _on_words(read) == [
        ("two| |three", ["Bo: Why?\nnow", "Bo: So\nnow"], True),
        ("A line", ["Bo: Here\nnow"], False),
    ]
    at = read.comments[0].said[0].at
    assert at is not None
    assert at.replace(microsecond=0) == datetime(2024, 5, 1, 10, tzinfo=UTC)


def test_an_opendocument_file_keeps_its_first_page_style_breaks_and_indents() -> None:
    def layout(name: str, width: str, height: str, margins: str) -> str:
        return (
            f'<style:page-layout style:name="{name}"><style:page-layout-properties'
            f' fo:page-width="{width}" fo:page-height="{height}" {margins}/>'
            "</style:page-layout>"
        )

    read = read_document(
        FileType.odt,
        _odt(
            '<text:p text:style-name="P1">First</text:p>'
            '<text:h text:outline-level="1" text:style-name="P2">Next</text:h>'
            "<text:list><text:list-item>"
            '<text:p text:style-name="P1">Item</text:p></text:list-item></text:list>',
            automatic=(
                '<style:style style:name="P1" style:family="paragraph">'
                '<style:paragraph-properties fo:break-before="page"/></style:style>'
                '<style:style style:name="P2" style:family="paragraph"'
                ' style:parent-style-name="P1"><style:paragraph-properties'
                ' fo:margin-left="27.5pt" fo:margin-right="-1cm"/></style:style>'
            ),
            common=(
                '<style:default-style style:family="paragraph">'
                '<style:text-properties fo:hyphenate="true"/></style:default-style>'
            ),
            pages=(
                "<office:automatic-styles>"
                + layout("Mpm1", "29.7cm", "21.001cm", 'fo:margin="2.54cm"')
                + layout("Mpm2", "8.5in", "11in", 'fo:margin="1in"')
                + "</office:automatic-styles><office:master-styles>"
                '<style:master-page style:name="Standard"'
                ' style:page-layout-name="Mpm1"/><style:master-page'
                ' style:name="Other" style:page-layout-name="Mpm2"/>'
                "</office:master-styles>"
            ),
        ),
    )

    assert _body(read) == (
        "<p>First</p>"
        '<h1 style="margin-left: 40px; break-before: page">Next</h1>'
        "<ul><li><p>Item</p></li></ul>"
    )
    assert read.page == {
        "pgSz": {"w": 16_838, "h": 11_906, "orient": "landscape"},
        "pgMar": {"top": 1440, "right": 1440, "bottom": 1440, "left": 1440},
        "autoHyphenation": True,
    }


def test_an_opendocument_file_keeps_its_look() -> None:
    """As a Word file does; the font of its default style, which nobody picked,
    is the document's own."""
    read = read_document(
        FileType.odt,
        _odt(
            '<text:h text:outline-level="1"><text:bookmark-start text:name="Top"/>Top'
            "</text:h>"
            '<text:p text:style-name="P1">a<text:span text:style-name="T1">b</text:span>'
            '<text:a xlink:href="#Top|outline">c</text:a></text:p>'
            '<text:p text:style-name="P1"/>'
            '<text:p text:style-name="Subtitle">Sub</text:p>'
            '<text:list text:style-name="L1"><text:list-item><text:p>d</text:p>'
            '</text:list-item></text:list><text:list text:style-name="L2">'
            '<text:list-item><text:p text:style-name="P2">p</text:p></text:list-item>'
            '</text:list><table:table table:style-name="Tb">'
            '<table:table-column table:style-name="C1" table:number-columns-repeated="2"/>'
            "<table:table-row><table:table-cell/><table:table-cell/></table:table-row>"
            '</table:table><text:p><draw:frame draw:style-name="G1"'
            ' text:anchor-type="paragraph" svg:width="1.1in" svg:height="1.1in">'
            '<draw:image xlink:href="Pictures/a.png"/></draw:frame></text:p>',
            pictures={"Pictures/a.png": _png()},
            common=(
                '<style:default-style style:family="paragraph"><style:text-properties'
                ' style:font-name="Liberation Serif" fo:font-size="11pt"/>'
                "</style:default-style>"
                '<style:style style:name="Subtitle" style:family="paragraph">'
                '<style:text-properties fo:font-weight="bold"/></style:style>'
            ),
            automatic=(
                '<style:style style:name="P1" style:family="paragraph">'
                '<style:paragraph-properties fo:margin-top="5.5pt" fo:line-height="150%"'
                ' style:contextual-spacing="true"/></style:style>'
                '<style:style style:name="T1" style:family="text"><style:text-properties'
                ' fo:color="#0070c0" fo:background-color="#ffff00"'
                ' style:font-name="Arial" fo:font-size="22pt"/></style:style>'
                '<text:list-style style:name="L1"><text:list-level-style-bullet'
                ' text:level="1" text:bullet-char="\u27a2"/></text:list-style>'
                '<text:list-style style:name="L2"><text:list-level-style-image'
                ' text:level="1" xlink:href="Pictures/a.png"/></text:list-style>'
                '<style:style style:name="P2" style:family="paragraph">'
                '<style:paragraph-properties fo:line-height="26.4pt"/></style:style>'
                '<style:style style:name="Tb" style:family="table">'
                '<style:table-properties table:align="margins"/></style:style>'
                '<style:style style:name="C1" style:family="table-column">'
                '<style:table-column-properties style:column-width="1.1in"/></style:style>'
                '<style:style style:name="G1" style:family="graphic">'
                '<style:graphic-properties style:wrap="left"/></style:style>'
            ),
        ),
    )

    assert _body(read) == (
        '<h1 id="Top"><span style="font-size: 16px">Top</span></h1>'
        '<p style="margin-top: 8px; margin-bottom: 0px; line-height: 150%">a'
        '<span style="color: #0070c0; background-color: #ffff00;'
        ' font-family: Arial; font-size: 32px">b</span><a href="#Top">c</a></p>'
        '<p style="margin-top: 0px; margin-bottom: 0px; line-height: 150%"'
        ' data-blank="true" />'
        '<p data-style="subtitle"><strong><span style="font-size: 16px">Sub</span></strong></p>'
        '<ul style="list-style-type: &quot;\u27a2&quot;"><li><p>d</p></li></ul>'
        '<ul data-bullet="Pictures/a.png"><li style="margin-top: 0px; margin-bottom: 0px; line-height: 200%"><p>p</p></li></ul>'
        '<table data-auto-fit="window"><colgroup><col style="width: 115.2px" />'
        '<col style="width: 115.2px" /></colgroup><tr><td /><td /></tr></table>'
        '<p><ac:image ac:width="115" ac:height="115" data-wrap="right">'
        '<ri:attachment ri:filename="Pictures/a.png" /></ac:image></p>'
    )


def test_an_opendocument_text_box_is_a_shape_or_goes_after_its_paragraph() -> None:
    size = 'svg:width="1.1in" svg:height="1.1in"'
    drawn = (
        f'<draw:custom-shape draw:style-name="G2" {size}><text:p>in</text:p>'
        '<draw:enhanced-geometry draw:type="ooxml-hexagon"/></draw:custom-shape>'
    )
    listed = (
        "<text:list><text:list-item><text:p>item</text:p></text:list-item></text:list>"
    )
    read = read_document(
        FileType.odt,
        _odt(
            f'<text:p>a<draw:frame draw:style-name="G1" {size}><draw:text-box>'
            f"<text:p>in</text:p></draw:text-box></draw:frame></text:p><text:p>b{drawn}"
            f"</text:p><text:p>c<draw:frame {size}><draw:text-box>{listed}"
            "</draw:text-box></draw:frame></text:p>",
            automatic=(
                '<style:style style:name="G1" style:family="graphic">'
                '<style:graphic-properties fo:background-color="#ffff00"'
                ' fo:border="0.75pt solid #ff0000"/></style:style>'
                '<style:style style:name="G2" style:family="graphic">'
                '<style:graphic-properties draw:fill="solid"'
                ' draw:fill-color="#00ff00" draw:stroke="none"/></style:style>'
            ),
        ),
    )

    words = (
        '<p style="text-align: left; margin-top: 0px; margin-bottom: 0px;'
        ' line-height: 100%">in</p>'
        "</ac:shape></p>"
    )
    assert _body(read) == (
        '<p>a<ac:shape ac:width="115" ac:height="115" data-shape="rect"'
        ' data-fill="#ffff00" data-outline="#ff0000" data-outline-width="1.09">'
        f'{words}<p>b<ac:shape ac:width="115" ac:height="115" data-shape="hexagon"'
        f' data-fill="#00ff00">{words}<p>c</p><ul><li><p>item</p></li></ul>'
    )


# ── Refusals ─────────────────────────────────────────────────────────────────


def test_a_file_this_cannot_read_or_hold_is_refused(monkeypatch) -> None:
    """A file that is not a document this reads; repeats past what a document
    holds; a package declaring more than the limit."""
    wrong: dict[str, object] = {}
    for case, data in {
        "not-a-zip": b"not a zip at all",
        "broken-xml": _docx("<w:p><w:r><w:t>unclosed"),
        "entities": _docx("").replace(
            b"<w:document",
            b'<!DOCTYPE d [<!ENTITY a "aaaa">]><w:document',
        ),
    }.items():
        try:
            read_document(FileType.docx, data)
        except FileContentError as refused:
            if refused.code != FileMessages.INVALID_FILE:
                wrong[case] = refused.code
        else:
            wrong[case] = "read"

    monkeypatch.setattr(document_import, "MAX_TABLE_BYTES", 100_000)
    for case, (cell, times) in {
        "many-cells": ("<table:table-cell/>", 999_999),
        # 30 cells' overhead fits; 30 copies of their text do not.
        "long-text": (
            f"<table:table-cell><text:p>{'x' * 5000}</text:p></table:table-cell>",
            30,
        ),
    }.items():
        repeated = cell.replace(
            "<table:table-cell",
            f'<table:table-cell table:number-columns-repeated="{times}"',
            1,
        )
        try:
            read_document(
                FileType.odt,
                _odt(
                    f"<table:table><table:table-row>{repeated}<table:table-cell>"
                    "<text:p>end</text:p></table:table-cell></table:table-row>"
                    "</table:table>"
                ),
            )
        except FileContentError as refused:
            if refused.code != FileMessages.TOO_LARGE_TO_CONVERT:
                wrong[case] = refused.code
        else:
            wrong[case] = "read"
    assert not wrong, wrong

    monkeypatch.setattr(document_import, "MAX_DOCUMENT_PACKAGE_BYTES", 16)
    with pytest.raises(FileContentError) as refused:
        read_document(FileType.docx, _docx("<w:p/>"))
    assert refused.value.code == FileMessages.TOO_LARGE_TO_CONVERT
    assert refused.value.status_code == 413


def test_opendocument_boxes_drawn_together_are_text_and_a_turned_one_is_turned() -> (
    None
):
    size = 'svg:width="2in" svg:height="1in"'
    boxes = "".join(
        f"<draw:frame {size}><draw:text-box><text:p>{words}</text:p></draw:text-box>"
        "</draw:frame>"
        for words in "xy"
    )
    group = f"<draw:g>{boxes}<draw:g><draw:rect {size}><text:p>z</text:p></draw:rect></draw:g></draw:g>"
    # A quarter turn clockwise about its corner, then moved right by its
    # height, so its corner is where it would be from (-0.5in, 0.5in).
    turned = (
        f'<text:p><draw:custom-shape draw:style-name="G" text:anchor-type="char" {size}'
        ' draw:transform="rotate (-1.5707963267949) translate (1in 0in)"><text:p>t</text:p>'
        "</draw:custom-shape></text:p>"
    )
    read = read_document(
        FileType.odt,
        _odt(
            f"{group}<text:p>a{group}</text:p>{turned}",
            automatic='<style:style style:name="G" style:family="graphic">'
            '<style:graphic-properties style:wrap="run-through" draw:stroke="none"/>'
            "</style:style>",
        ),
    )
    together = "<p>x</p><p>y</p><p>z</p>"
    assert _body(read).startswith(f"{together}<p>a</p>{together}<p><ac:shape ")
    assert 'data-rotation="90" data-wrap="front" data-x="-52" data-y="52"' in read.xhtml

    # In front of the text they are a group, over what is lower on the page.
    lifted = group.replace(
        "<draw:g>",
        '<draw:g draw:style-name="G" text:anchor-type="paragraph" draw:z-index="1">',
        1,
    )
    over = f'<draw:frame draw:style-name="G" text:anchor-type="char" draw:z-index="4" {size}><draw:text-box><text:p>w</text:p></draw:text-box></draw:frame>'
    read = read_document(
        FileType.odt,
        _odt(
            f"<text:p>{over}{lifted}</text:p>",
            automatic='<style:style style:name="G" style:family="graphic">'
            '<style:graphic-properties style:wrap="run-through"/></style:style>',
        ),
    )
    assert re.findall(r'data-(?:group|order)="([^"]*)"', read.xhtml) == [
        *["4096", "g1", "1024", "g1", "2048", "g1", "3072"]
    ]


def test_a_pages_groups_parts_are_a_group_with_room_for_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    look = {"preset": "ellipse", "width": 44, "height": 22, "angle": 0}
    red = look | {"fill": "#ff0000"}
    words = {"runs": [["On it", None, None]], "heading": None, "list": None}
    parts = [
        {"at": [0, 0, 44, 22], "blocks": [{"shape": red, "blocks": []}]},
        {"at": [11, 5.5, 22, 11], "blocks": [{"picture": "Data/a.png"}]},
        {"at": [0, 0, 1, 1], "blocks": [{"shape": look, "blocks": []}]},
        {"at": [0, 0, 44, 22], "blocks": [{"rows": [[["cell", False, 1, 1]]]}]},
    ]
    blocks = [{"group": True, "blocks": parts}, words]

    class Reader:
        def ask(self, _: object) -> dict[str, object]:
            return {"blocks": blocks}

    monkeypatch.setattr(document_import, "_the_pages_pool", Reader)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as package:
        package.writestr("Index/Document.iwa", b"")
        package.writestr("Data/a.png", b"png")
    body = _body(read_document(FileType.pages, out.getvalue()))
    line, _, rest = body.partition("</p>")
    assert line.startswith('<p style="margin-bottom: 32px"><ac:shape ac:width="64"')
    assert re.findall(r'data-(x|y|group)="([^"]*)"', line) == [
        ("x", "0"),
        ("y", "0"),
        ("group", "g1"),
        ("x", "16"),
        ("y", "8"),
        ("group", "g1"),
    ]
    assert rest == "<table><tr><td><p>cell</p></td></tr></table><p>On it</p>"


def test_a_pages_file_reads_as_its_styles_lists_tables_and_pictures_say() -> None:
    """A Pages file is read by a library; what is ours is how its blocks
    become a document."""
    number = '<sf:{0}><sf:number sfa:number="1" sfa:type="i"/></sf:{0}>'.format
    label = (
        '<sf:list-label-typeinfo sf:type="text"><sf:text-label sf:type="{}" sf:format="•"/>'
        "</sf:list-label-typeinfo>"
    ).format
    body = f"""<sl:document xmlns:sl="http://developer.apple.com/namespaces/sl"
      xmlns:sf="http://developer.apple.com/namespaces/sf"
      xmlns:sfa="http://developer.apple.com/namespaces/sfa"><sf:styles>
      <sf:paragraphstyle sf:ident="base"><sf:property-map>
        <sf:fontName><sf:string sfa:string="TimesNewRomanPSMT"/></sf:fontName>
        <sf:fontSize>{'<sf:number sfa:number="22"/>'}</sf:fontSize>
        <sf:fontColor><sf:color sfa:r="0" sfa:g="0" sfa:b="0" sfa:a="1"/></sf:fontColor>
        </sf:property-map></sf:paragraphstyle>
      <sf:paragraphstyle sf:ident="h" sf:name="Heading 2" sf:parent-ident="base">
        <sf:property-map><sf:fontSize/><sf:fontColor>
        <sf:color sfa:r="1" sfa:g="0" sfa:b="0" sfa:a="1"/></sf:fontColor>
        </sf:property-map></sf:paragraphstyle>
      <sf:characterstyle sf:ident="f"><sf:property-map>
        <sf:fontName><sf:string sfa:string="HelveticaNeue-Bold"/></sf:fontName>
        <sf:textBackground><sf:color sfa:w="0.5" sfa:a="1"/></sf:textBackground>
        </sf:property-map></sf:characterstyle>
      <sf:characterstyle sf:ident="b">{number("bold")}{number("italic")}</sf:characterstyle>
      <sf:liststyle sf:ident="n"><sf:list-label-typeinfo sf:type="none"/>
        {label("decimal")}</sf:liststyle>
      <sf:liststyle sf:ident="u"><sf:list-label-typeinfo sf:type="none"/>
        {label("bullet")}</sf:liststyle></sf:styles>
      <sf:text-body><sf:p sf:style="h">Minutes</sf:p>
      <sf:p>Tea was <sf:span sf:style="b">late</sf:span>, see <sf:link href="https://example.com">the plan</sf:link></sf:p>
      <sf:p sf:style="base">big <sf:span sf:style="f">own</sf:span></sf:p>
      <sf:p sf:list-style="n" sf:list-level="1">one</sf:p>
      <sf:p sf:list-style="n" sf:list-level="1">two</sf:p>
      <sf:p sf:list-style="u" sf:list-level="1">dot</sf:p>
      <sf:media><sf:data sf:path="shot.png"/></sf:media>
      <sf:tabular-model sf:num-header-rows="1"><sf:grid sf:numcols="2" sf:numrows="1">
        <sf:datasource><sf:t><sf:ct sfa:s="Item"/></sf:t><sf:t><sf:ct sfa:s="Cost"/></sf:t>
        </sf:datasource></sf:grid></sf:tabular-model>
      </sf:text-body></sl:document>"""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as package:
        package.writestr("index.xml", body)
        package.writestr("shot.png", b"picture")

    read = read_document(FileType.pages, out.getvalue())

    assert _body(read) == (
        '<h2><span style="color: #ff0000; font-family: Times New Roman;'
        ' font-size: 32px">Minutes</span></h2>'
        "<p>Tea was <strong><em>late</em></strong>, see "
        '<a href="https://example.com">the plan</a></p>'
        '<p><span style="font-family: Times New Roman; font-size: 32px">big </span>'
        '<strong><span style="background-color: #808080; font-size: 32px">own</span>'
        "</strong></p>"
        "<ol><li><p>one</p></li><li><p>two</p></li></ol>"
        "<ul><li><p>dot</p></li></ul>"
        '<p><ac:image><ri:attachment ri:filename="shot.png" /></ac:image></p>'
        "<table><tr><th><p>Item</p></th><th><p>Cost</p></th></tr></table>"
    )
    assert read.pictures == {"shot.png": b"picture"}


def test_a_pages_files_comments_are_on_their_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runs = [["One ", None, None], ["two", {"comments": ["9"]}, None]]
    blocks = [
        {"runs": runs, "heading": None, "list": None},
        {"comment": "9", "said": [["Why?", "Cy", 86400.0], ["So", None, None]]},
    ]

    class Reader:
        def ask(self, _: object) -> dict[str, object]:
            return {"blocks": blocks}

    def saved(name: str, words: str) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as package:
            package.writestr(name, words)
        return out.getvalue()

    with monkeypatch.context() as patched:
        patched.setattr(document_import, "_the_pages_pool", Reader)
        read = read_document(FileType.pages, saved("Index/Document.iwa", ""))
    assert _on_words(read) == [("two", ["Cy: Why?", ": So"], False)]
    assert read.comments[0].said[0].at == datetime(2001, 1, 2, tzinfo=UTC)

    # A file from before 2013 is read for what, and on which words.
    old = """<sl:document xmlns:sl="http://developer.apple.com/namespaces/sl"
        xmlns:sf="http://developer.apple.com/namespaces/sf"
        xmlns:sfa="http://developer.apple.com/namespaces/sfa">
        <sf:annotations><sf:annotation sf:target="f1"><sf:text-storage><sf:text-body>
        <sf:p>Why?</sf:p></sf:text-body></sf:text-storage></sf:annotation>
        </sf:annotations><sf:text-storage><sf:text-body><sf:p>One
        <sf:annotation-field sfa:ID="f1">two</sf:annotation-field> three</sf:p>
        </sf:text-body></sf:text-storage></sl:document>"""
    read = read_document(FileType.pages, saved("index.xml", old))
    assert _on_words(read) == [("two", [": Why?"], False)]


def test_a_pages_files_notes_boxes_and_headers_are_the_documents() -> None:
    """A box a shape can hold is one, and any other's words are the text's."""
    sf = "http://developer.apple.com/namespaces/sf"

    def box(paragraphs: str, path: str = "M 0 0 L 9 0") -> str:
        return (
            '<sf:drawable-shape><sf:geometry sf:angle="-90"><sf:size sfa:w="110"'
            ' sfa:h="110"/></sf:geometry><sf:style><sf:graphic-style-ref sfa:IDREF="g"/>'
            f'</sf:style><sf:path><sf:bezier-path><sf:bezier sfa:path="{path}"/>'
            "</sf:bezier-path></sf:path><sf:text><sf:text-storage><sf:text-body>"
            f"{paragraphs}</sf:text-body></sf:text-storage></sf:text></sf:drawable-shape>"
        )

    def part(kind: str, name: str, words: str, style: str = "") -> str:
        return (
            f'<sf:{kind} sf:name="{name}"><sf:text-body>'
            f'<sf:p sf:style="{style}">{words}</sf:p>'
            f"</sf:text-body></sf:{kind}>"
        )

    index = f"""<sl:document xmlns:sl="http://developer.apple.com/namespaces/sl"
      xmlns:sf="{sf}" xmlns:sfa="http://developer.apple.com/namespaces/sfa"><sf:styles>
      <sf:sectionstyle sf:ident="s"><sf:property-map><sf:pageMasterFirstPageDifferent>
        <sf:number sfa:number="1"/></sf:pageMasterFirstPageDifferent><sf:firstPageMaster>
        <sf:pagemaster sl:header="own"/></sf:firstPageMaster></sf:property-map>
      </sf:sectionstyle><sf:graphic-style sf:ident="base"><sf:property-map><sf:fill>
        <sf:color sfa:r="0" sfa:g="1" sfa:b="0" sfa:a="1"/></sf:fill><sf:stroke><sf:stroke
        sf:width="1"><sf:color sfa:w="0"/><sf:pattern sf:type="empty"/></sf:stroke>
        </sf:stroke></sf:property-map></sf:graphic-style>
      <sf:graphic-style sfa:ID="g" sf:parent-ident="base"/>
      <sf:paragraphstyle sf:ident="tabbed"><sf:property-map><sf:tabs><sf:tabs>
        <sf:tabstop sf:pos="9" sf:align="center"/><sf:tabstop sf:pos="480"
        sf:align="right"/></sf:tabs></sf:tabs></sf:property-map></sf:paragraphstyle>
      <sf:paragraphstyle sfa:ID="p" sf:parent-ident="tabbed"><sf:property-map><sf:tabs/>
        </sf:property-map></sf:paragraphstyle>
      <sf:paragraphstyle sfa:ID="mid"><sf:property-map><sf:alignment>
        <sf:number sfa:number="2"/></sf:alignment></sf:property-map></sf:paragraphstyle>
      <sf:liststyle sf:ident="u"><sf:list-label-typeinfo sf:type="text"><sf:text-label
        sf:type="bullet" sf:format="•"/></sf:list-label-typeinfo></sf:liststyle></sf:styles>
      {box("<sf:p>in</sf:p>", "M 0 0 C 1 1 2 2 3 3")}{box("")}
      {box('<sf:p sf:list-style="u">item</sf:p>')}
      {part("header", "SFWPDefaultOddHeaderIdentifier", "every<sf:tab/><sf:page-number/>", "p")}
      {part("header", "SFWPDefaultEvenHeaderIdentifier", "unused")}
      {part("header", "own", "first")}
      {part("footer", "SFWPDefaultOddFooterIdentifier", "a<sf:tab/>b", "mid")}
      <sf:text-storage><sf:footnotes><sf:text-body>
        <sf:p><sf:footnote-mark/> one</sf:p><sf:p>more</sf:p>
        <sf:p><sf:footnote-mark/> one</sf:p></sf:text-body></sf:footnotes>
      <sf:text-body><sf:section sf:style="s"><sf:p>a<sf:footnote/>b<sf:footnote/></sf:p>
      </sf:section></sf:text-body></sf:text-storage></sl:document>"""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as package:
        package.writestr("index.xml", index)

    read = read_document(FileType.pages, out.getvalue())

    assert _body(read) == (
        '<p><ac:shape ac:width="160" ac:height="160" data-shape="ellipse"'
        ' data-fill="#00ff00" data-rotation="90"><p style="text-align: left;'
        ' margin-top: 0px; margin-bottom: 0px; line-height: 100%">in</p></ac:shape></p>'
        "<ul><li><p>item</p></li></ul>"
        '<p>a<span data-footnote=""><p>one</p><p>more</p></span>'
        'b<span data-footnote=""><p>one</p></span></p>'
    )
    sides = ("top", "right", "bottom", "left", "insideH", "insideV")
    bare = "; ".join(f"border-{side}: none" for side in sides)
    assert read.headers == [
        # The first stop is behind the words, so the number is at the second.
        (
            "header",
            "default",
            (
                f'<div><table data-auto-fit="window"><tr><td style="{bare}"><p>every</p></td>'
                f'<td style="{bare}"><p style="text-align: right"><span data-field="PAGE" />'
                "</p></td></tr></table></div>"
            ),
        ),
        (
            "footer",
            "default",
            '<div><p style="text-align: center">a\tb</p></div>',
        ),
        ("header", "first", "<div><p>first</p></div>"),
    ]
    assert read.page == {"titlePg": True}


def test_a_word_note_that_refers_to_itself_is_read_once() -> None:
    itself = '<w:p><w:r><w:endnoteReference w:id="2"/><w:t>Words</w:t></w:r></w:p>'
    read = read_document(
        FileType.docx,
        _docx(itself, endnotes=f'<w:endnote w:id="2">{itself}</w:endnote>'),
    )
    assert _body(read) == '<p><span data-footnote=""><p>Words</p></span>Words</p>'


def test_a_word_note_keeps_its_look_and_leaves_its_paragraphs_alone() -> None:
    """A note's own size and spacing are the page's; anything else it is given
    stays, and nothing of it goes on in the text its number is in."""
    styles = (
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
        '<w:rPr><w:b/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Note">'
        '<w:name w:val="footnote text"/><w:pPr><w:spacing w:after="0" w:line="240"/>'
        '<w:ind w:left="200"/></w:pPr><w:rPr><w:sz w:val="20"/></w:rPr></w:style>'
    )
    note = (
        '<w:footnote w:id="1"><w:p><w:pPr><w:pStyle w:val="Note"/></w:pPr><w:r>'
        '<w:t>Plain </w:t></w:r><w:r><w:rPr><w:color w:val="C00000"/><w:sz w:val="36"/>'
        "</w:rPr><w:t>red</w:t></w:r></w:p></w:footnote>"
    )
    text = (
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>One</w:t></w:r>'
        '<w:r><w:footnoteReference w:id="1"/></w:r><w:r><w:t>two</w:t></w:r></w:p>'
    )
    read = read_document(FileType.docx, _docx(text, styles=styles, footnotes=note))
    assert _body(read) == (
        '<h1>One<span data-footnote=""><p>Plain '
        '<span style="color: #c00000; font-size: 26.18px">red</span></p></span>two</h1>'
    )
