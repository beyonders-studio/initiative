"""Read a Word (``.docx``), OpenDocument text (``.odt``) or Pages (``.pages``)
file into the XHTML the wiki importer's walker reads
(:func:`confluence_storage.storage_to_lexical`).

A Pages file is read in a worker process (:mod:`app.services.pages_worker`), and
only its blocks are written as XHTML here. The other two formats are a zip
holding the body as XML: ``word/document.xml``, or ``content.xml``. Each is read here into plain XHTML, its headings, paragraphs
and their formatting, alignment, indents and page breaks, lists, tables and
their cells' fill, borders and vertical alignment (as inline CSS), links and
pictures, and the walker makes that the editor's own document, so a converted
file is built by the same rules an imported page is. A picture is named by its path inside the zip, as an
attachment by its filename, and handed back with its bytes for the caller to
store. The paper, margins and hyphenation of its first section are handed back
too, as the editor's document keeps them, and so are a Word file's headers and
footers, with the page numbers, dates and file names in them. An endnote reads as
a footnote. Comments, text boxes and embedded objects are not read. A tracked
insertion reads as written and a tracked deletion as gone.

The XML is read through defusedxml, one top-level block at a time, and
nothing is opened before the zip's declared sizes are checked.
"""

from __future__ import annotations

import atexit
import io
import posixpath
import re
import tempfile
import threading
import zipfile
import zlib
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from typing import IO, Any
from xml.etree.ElementTree import Element, SubElement, tostring

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import iterparse
from fastapi import status

from app.core.body_limit import DOCUMENT_MAX_REQUEST_BYTES
from app.core.file_types import FileType
from app.core.messages import FileMessages
from app.services.export.lexical import _PX_TO_PT, FIELDS, page_setup
from app.services.export.markdown import list_start
from app.services.tenant.attachments import MAX_IMAGE_BYTES
from app.services.tenant.files import FileContentError
from app.services.worker_pool import Pool, PoolError

#: The most a document's parts may add up to once decompressed, read from the
#: sizes its zip directory declares before anything is opened.
MAX_DOCUMENT_PACKAGE_BYTES = 100 * 1024 * 1024

#: The most a document's tables may come to once their repeated rows and
#: cells are written out: what a document here holds at all.
MAX_TABLE_BYTES = DOCUMENT_MAX_REQUEST_BYTES

#: About what a table row or cell adds to a document before its text.
_CELL_BYTES = 300

#: How deep tables nest before an inner one is kept as its rows' text, as the
#: walker keeps any table inside a table.
_MAX_TABLE_DEPTH = 4

#: The walker's formatting tags, in the order they nest.
_FORMATS = _BOLD, _ITALIC, _UNDERLINE, _STRIKE, _SUB, _SUP = (
    "strong",
    "em",
    "u",
    "s",
    "sub",
    "sup",
)


@dataclass
class ReadDocument:
    xhtml: str
    #: Each picture the body shows, by its path in the zip.
    pictures: dict[str, bytes] = field(default_factory=dict)
    #: The page it sets (``page_setup``), as the document's root keeps it.
    page: dict[str, Any] = field(default_factory=dict)
    #: Its headers and footers: which it is (``header``, ``footer``), the
    #: pages it is for (``default``, ``first``, ``even``) and its XHTML.
    headers: list[tuple[str, str, str]] = field(default_factory=list)


def read_document(file_type: FileType, data: bytes) -> ReadDocument:
    """The body of a ``.docx``, ``.odt`` or ``.pages`` file as XHTML, and its pictures.

    Raises :class:`FileContentError`: ``FILE_TOO_LARGE_TO_CONVERT`` for a
    package past :data:`MAX_DOCUMENT_PACKAGE_BYTES`, ``FILE_INVALID_FILE``
    for one that isn't a document this reads.
    """
    try:
        package = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise FileContentError(FileMessages.INVALID_FILE) from exc
    with package:
        if sum(info.file_size for info in package.infolist()) > (
            MAX_DOCUMENT_PACKAGE_BYTES
        ):
            raise _too_large()
        reader = (
            _Docx(package)
            if file_type == FileType.docx
            else _Odt(package)
            if file_type == FileType.odt
            else _Pages(package, data)
        )
        try:
            root = reader.read()
            pictures = {
                name: package.read(name)
                for name in reader.pictures
                if name in package.NameToInfo
                and package.NameToInfo[name].file_size <= MAX_IMAGE_BYTES
            }
        except (
            KeyError,
            EOFError,
            NotImplementedError,
            zipfile.BadZipFile,
            zlib.error,
            SyntaxError,
            DefusedXmlException,
            RecursionError,
        ) as exc:
            # A missing part, a damaged or unsupported zip, or XML that does
            # not parse, declares what defusedxml refuses, or nests past
            # what a walk can follow.
            raise FileContentError(FileMessages.INVALID_FILE) from exc
    return ReadDocument(
        tostring(root, encoding="unicode"),
        pictures,
        page_setup(reader.page),
        [
            (part, pages, tostring(words, encoding="unicode"))
            for part, pages, words in getattr(reader, "headers", ())
        ],
    )


def _too_large() -> FileContentError:
    return FileContentError(
        FileMessages.TOO_LARGE_TO_CONVERT, status.HTTP_413_CONTENT_TOO_LARGE
    )


def _part(package: zipfile.ZipFile, name: str) -> IO[bytes] | None:
    """A part of the package, open, or ``None`` when it has none by that name."""
    try:
        return package.open(name)
    except KeyError:
        return None


def _elements(handle: IO[bytes], body: str = "") -> Iterator[Element]:
    """The children of the XML's root, and of its ``body`` element, each
    complete and cleared once the caller has it, so a body is held a block at
    a time. Callers tell the two apart by tag."""
    open_tags: list[str] = []
    for event, element in iterparse(handle, events=("start", "end")):
        if event == "start":
            open_tags.append(element.tag)
            continue
        open_tags.pop()
        if len(open_tags) == 1 or (body and open_tags and open_tags[-1] == body):
            yield element
            element.clear()


# ── The XHTML ────────────────────────────────────────────────────────────────


def _add_text(parent: Element, text: str) -> None:
    if not text:
        return
    if len(parent):
        parent[-1].tail = (parent[-1].tail or "") + text
    else:
        parent.text = (parent.text or "") + text


def _formatted(parent: Element, formats: tuple[str, ...]) -> Element:
    """Where text with ``formats`` goes inside ``parent``: one element per
    format, nested."""
    for tag in formats:
        parent = SubElement(parent, tag)
    return parent


def _picture(parent: Element, name: str, alt: str, width: int, height: int) -> None:
    image = SubElement(parent, "ac:image")
    if alt:
        image.set("ac:alt", alt)
    if width > 0 and height > 0:
        image.set("ac:width", str(width))
        image.set("ac:height", str(height))
    SubElement(image, "ri:attachment", {"ri:filename": name})


class _Container:
    """Blocks written into one element — the body, or a table cell — with the
    lists open at its end."""

    def __init__(self, element: Element) -> None:
        self.element = element
        #: Open lists, outermost first: ``(level, which list, list, its last
        #: item)``.
        self.lists: list[tuple[int, object, Element, Element | None]] = []

    def block(self, tag: str) -> Element:
        self.lists.clear()
        return SubElement(self.element, tag)

    def item(
        self, level: int, number: int | None, key: object, *, again: bool = False
    ) -> Element:
        """A new list item at ``level`` (0 outermost) of the source list
        ``key`` names, bulleted or counted ``number``, nested under the last
        item of a shallower list. A different list at the same level starts a
        list of its own, as does one other blocks came between, from the
        number it has reached, and one whose count starts ``again``."""
        tag = "ul" if number is None else "ol"
        while self.lists and (
            self.lists[-1][0] > level
            or (
                self.lists[-1][0] == level
                and (again or self.lists[-1][2].tag != tag or self.lists[-1][1] != key)
            )
        ):
            self.lists.pop()
        if not self.lists or self.lists[-1][0] < level:
            under = self.lists[-1][3] if self.lists else None
            if self.lists and under is None:
                under = SubElement(self.lists[-1][2], "li")
            listed = SubElement(under if under is not None else self.element, tag)
            if number not in (None, 1):
                listed.set("start", str(number))
            self.lists.append((level, key, listed, None))
        current_level, _, listed, _ = self.lists[-1]
        entry = SubElement(listed, "li")
        self.lists[-1] = (current_level, key, listed, entry)
        return entry


class _Counts:
    """The number each source list has reached at each level, across the
    whole document."""

    def __init__(self) -> None:
        self.reached: dict[object, dict[int, int]] = {}

    def next(
        self, key: object, level: int, start: int | None, *, again: bool = False
    ) -> int | None:
        """The next item's number at ``level`` of list ``key``, whose count
        starts at ``start``, or starts ``again`` there; ``None`` for a bullet.
        Levels below it start again."""
        reached = self.reached.setdefault(key, {})
        for deeper in [below for below in reached if below > level]:
            del reached[deeper]
        if start is None:
            return None
        reached[level] = reached[level] + 1 if level in reached and not again else start
        return reached[level]


def _rows_text_table(container: _Container, rows: list[list[str]]) -> None:
    """A table nested too deep, kept as one paragraph per row."""
    for cells in rows:
        line = " | ".join(text for text in cells if text)
        if line:
            _add_text(container.block("p"), line)


def _heading_tag(level: int) -> str:
    return f"h{min(max(level, 1), 6)}"


def _styled(element: Element, css: dict[str, str]) -> Element:
    """``element`` given ``css`` as its inline style, which the walker reads
    as a pasted cell's or paragraph's."""
    if css:
        element.set(
            "style", "; ".join(f"{name}: {value}" for name, value in css.items())
        )
    return element


def _line_css(align: str, left: float, right: float, *, breaks: bool) -> dict[str, str]:
    """A paragraph's alignment, its indents, given in twips, in the editor's
    pixels, and whether it starts a page, as CSS."""
    css = {"text-align": align} if align else {}
    for side, twips in (("left", left), ("right", right)):
        if twips > 0:
            css[f"margin-{side}"] = f"{round(twips / 20 / _PX_TO_PT, 2):g}px"
    if breaks:
        css["break-before"] = "page"
    return css


def _page(width: int, height: int, margins: dict[str, int]) -> dict[str, Any]:
    """A section's paper and margins, given in twips, for ``page_setup``."""
    turned = {"orient": "landscape"} if width > height else {}
    return {"pgSz": {"w": width, "h": height, **turned}, "pgMar": margins}


# ── Word ─────────────────────────────────────────────────────────────────────

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_RELS = "{http://schemas.openxmlformats.org/package/2006/relationships}"

#: English Metric Units to a pixel at 96 dpi.
_EMU_PER_PX = 9525
#: About how wide a letter of 11pt text is, in twips.
_TWIPS_PER_LETTER = 105
_HEADING_NAME = re.compile(r"^heading (\d)$")
#: How a date field writes its date.
_DATE_PICTURE = re.compile(r'\\@\s*"([^"]{1,64})"')
#: Word's built-in list styles, whose number is the level they sit at.
_LIST_NAME = re.compile(r"^list (?:bullet|number) (\d)$")
#: Wrappers whose content reads as if they were not there.
_DOCX_WRAPPERS = frozenset(
    f"{_W}{tag}" for tag in ("ins", "moveTo", "smartTag", "customXml")
)
_DOCX_RUN_FORMATS = (
    ("b", _BOLD),
    ("i", _ITALIC),
    ("u", _UNDERLINE),
    ("strike", _STRIKE),
    ("dstrike", _STRIKE),
)
#: A paragraph's ``w:jc`` as CSS's ``text-align``.
_DOCX_ALIGN = {
    "left": "left",
    "start": "left",
    "center": "center",
    "right": "right",
    "end": "right",
    "both": "justify",
    "distribute": "justify",
}
_DOCX_VALIGN = {"top": "top", "center": "middle", "bottom": "bottom"}
#: Word's border lines as the CSS lines nearest them; any other is solid.
_DOCX_LINES = {
    "dotted": "dotted",
    "dashed": "dashed",
    "dashSmallGap": "dashed",
    "dotDash": "dashed",
    "dotDotDash": "dashed",
    "dashDotStroked": "dashed",
    "double": "double",
    "triple": "double",
    "doubleWave": "double",
}


def _on(element: Element | None) -> bool | None:
    """A run property: ``None`` when absent, else whether it is on."""
    if element is None:
        return None
    return element.get(f"{_W}val", "true").lower() not in ("0", "false", "off", "none")


@dataclass
class _WordStyle:
    name: str = ""
    based_on: str = ""
    outline: int | None = None
    num_id: str = ""
    ilvl: int = 0
    run: Element | None = None
    #: The ``text-align`` its paragraphs take.
    align: str = ""
    #: The indents it sets, and whether its paragraphs start a page.
    indents: dict[str, int] = field(default_factory=dict)
    breaks: bool | None = None
    #: The tab stops it sets.
    tabs: list[Element] = field(default_factory=list)
    #: The borders it gives a table, and whether it gives some cells their own.
    borders: Element | None = None
    cell_borders: bool = False


class _Docx:
    def __init__(self, package: zipfile.ZipFile) -> None:
        self.package = package
        self.pictures: list[str] = []
        self.links: dict[str, str] = {}
        self.images: dict[str, str] = {}
        self.styles: dict[str, _WordStyle] = {}
        #: The style of a table that names none.
        self.default_table = ""
        #: The language it is written in, where a run names none.
        self.lang = "en"
        #: ``numId`` → ``ilvl`` → the number that level starts at (``None`` for
        #: bullets), and its left indent.
        self.numbering: dict[str, dict[int, tuple[int | None, int]]] = {}
        self.counts = _Counts()
        self.page: dict[str, Any] = {}
        self.body = _Container(Element("div"))
        #: Whether a page break in the paragraph being read is one: the page
        #: breaks between blocks, not inside a table or a list.
        self.breaks = False
        #: The headers and footers of each section that names some, with how
        #: they are set.
        self.sections: list[tuple[list[Element], dict[str, Any]]] = []
        self.headers: list[tuple[str, str, Element]] = []
        self.header_parts: dict[str, str] = {}
        #: The codes of the fields being read, innermost last, each with
        #: whether its words are left out, as the page writes its own: not
        #: known (``None``) until the first of them says how they look.
        self.fields: list[tuple[str, bool | None]] = []
        #: Its footnotes and endnotes, by the tag and id of what refers to
        #: one, each with what its part links to and shows.
        self.notes: dict[
            tuple[str, str], tuple[Element, dict[str, str], dict[str, str]]
        ] = {}

    def read(self) -> Element:
        for kind in ("footnote", "endnote"):
            self.read_notes(kind)
        self.read_relationships("word/document.xml")
        self.read_styles()
        self.read_numbering()
        with self.package.open("word/document.xml") as handle:
            for element in _elements(handle, f"{_W}body"):
                for block in _unwrapped(element):
                    self.block(self.body, block, 0)
        self.read_settings()
        self.read_headers()
        return self.body.element

    # -- the package's other parts -------------------------------------------

    def read_relationships(self, part: str) -> None:
        """What a part links to and shows, in place of the last one's."""
        self.links, self.images = {}, {}
        folder, name = posixpath.split(part)
        handle = _part(self.package, f"{folder}/_rels/{name}.rels")
        if handle is None:
            return
        with handle:
            for element in _elements(handle):
                if element.tag != f"{_RELS}Relationship":
                    continue
                target = element.get("Target") or ""
                # From the part's own folder, or from the package's root.
                path = posixpath.normpath(posixpath.join(folder, target)).lstrip("/")
                kind = (element.get("Type") or "").rsplit("/", 1)[-1]
                if element.get("TargetMode") == "External":
                    if kind == "hyperlink":
                        self.links[element.get("Id") or ""] = target
                elif kind in ("header", "footer"):
                    self.header_parts[element.get("Id") or ""] = path
                elif kind == "image":
                    self.images[element.get("Id") or ""] = path

    def read_styles(self) -> None:
        handle = _part(self.package, "word/styles.xml")
        if handle is None:
            return
        with handle:
            for element in _elements(handle):
                if element.tag == f"{_W}docDefaults":
                    own = element.find(f".//{_W}lang")
                    self.lang = _val(own) or self.lang
                if element.tag != f"{_W}style":
                    continue
                style = _WordStyle(
                    name=_val(element.find(f"{_W}name")).lower(),
                    based_on=_val(element.find(f"{_W}basedOn")),
                    run=element.find(f"{_W}rPr"),
                    borders=element.find(f"{_W}tblPr/{_W}tblBorders"),
                    cell_borders=element.find(f".//{_W}tcBorders") is not None,
                )
                properties = element.find(f"{_W}pPr")
                if properties is not None:
                    style.align = _DOCX_ALIGN.get(_val(properties.find(f"{_W}jc")), "")
                    style.indents = _docx_indents(properties)
                    style.breaks = _on(properties.find(f"{_W}pageBreakBefore"))
                    style.tabs = properties.findall(f"{_W}tabs/{_W}tab")
                    outline = _val(properties.find(f"{_W}outlineLvl"))
                    style.outline = int(outline) if outline.isdigit() else None
                    numbered = properties.find(f"{_W}numPr")
                    if numbered is not None:
                        style.num_id = _val(numbered.find(f"{_W}numId"))
                        ilvl = _val(numbered.find(f"{_W}ilvl"))
                        style.ilvl = int(ilvl) if ilvl.isdigit() else 0
                style_id = element.get(f"{_W}styleId") or ""
                self.styles[style_id] = style
                default = element.get(f"{_W}default") in ("1", "true", "on")
                if default and element.get(f"{_W}type") == "table":
                    self.default_table = style_id

    def read_numbering(self) -> None:
        handle = _part(self.package, "word/numbering.xml")
        if handle is None:
            return
        abstract: dict[str, dict[int, tuple[int | None, int]]] = {}
        nums: dict[str, tuple[str, dict[str, int]]] = {}
        with handle:
            for element in _elements(handle):
                if element.tag == f"{_W}abstractNum":
                    levels: dict[int, tuple[int | None, int]] = {}
                    for lvl in element.findall(f"{_W}lvl"):
                        ilvl = lvl.get(f"{_W}ilvl") or ""
                        if ilvl.isdigit():
                            fmt = _val(lvl.find(f"{_W}numFmt"))
                            levels[int(ilvl)] = (
                                None
                                if fmt in ("", "bullet", "none")
                                else list_start(_val(lvl.find(f"{_W}start"))),
                                _docx_indents(lvl.find(f"{_W}pPr")).get("left", 0),
                            )
                    abstract[element.get(f"{_W}abstractNumId") or ""] = levels
                elif element.tag == f"{_W}num":
                    nums[element.get(f"{_W}numId") or ""] = (
                        _val(element.find(f"{_W}abstractNumId")),
                        {
                            override.get(f"{_W}ilvl") or "": list_start(_val(start))
                            for override in element.findall(f"{_W}lvlOverride")
                            if (start := override.find(f"{_W}startOverride"))
                            is not None
                        },
                    )
        self.numbering = {
            num: {
                ilvl: (start if start is None else starts.get(str(ilvl), start), left)
                for ilvl, (start, left) in abstract.get(ref, {}).items()
            }
            for num, (ref, starts) in nums.items()
        }

    def read_settings(self) -> None:
        handle = _part(self.package, "word/settings.xml")
        if handle is None:
            return
        with handle:
            for element in _elements(handle):
                if element.tag == f"{_W}autoHyphenation":
                    self.page["autoHyphenation"] = _on(element)
                elif element.tag == f"{_W}evenAndOddHeaders":
                    self.page["evenAndOddHeaders"] = _on(element)

    def read_notes(self, kind: str) -> None:
        name = f"word/{kind}s.xml"
        handle = _part(self.package, name)
        if handle is None:
            return
        self.read_relationships(name)
        with handle:
            for element in _elements(handle):
                key = (f"{_W}{kind}Reference", element.get(f"{_W}id") or "")
                self.notes[key] = (deepcopy(element), self.links, self.images)

    def note(self, target: Element, reference: Element) -> None:
        """The footnote ``reference`` names, whose words go in with it."""
        key = (reference.tag, reference.get(f"{_W}id") or "")
        # Taken out, so one that refers to itself is read once.
        note = self.notes.pop(key, None)
        if note is None:
            return
        element, links, images = note
        words = _Container(SubElement(target, "span", {"data-footnote": ""}))
        outer = self.links, self.images, self.fields, self.breaks
        self.links, self.images, self.fields = links, images, []
        for child in element:
            for block in _unwrapped(child):
                self.block(words, block, 0)
        self.links, self.images, self.fields, self.breaks = outer

    def read_headers(self) -> None:
        """The headers and footers of the first section that says something in
        one: a document here has one set."""
        for references, setup in self.sections:
            for reference in references:
                name = self.header_parts.get(reference.get(f"{_R}id") or "", "")
                handle = _part(self.package, name)
                if handle is None:
                    continue
                self.read_relationships(name)
                self.fields.clear()
                words = _Container(Element("div"))
                with handle:
                    for element in _elements(handle):
                        for block in _unwrapped(element):
                            self.block(words, self.at_stops(block), 0)
                if any(
                    f"{each.text or ''}{each.tail or ''}".strip()
                    or each.tag == "ac:image"
                    or each.get("data-field")
                    for each in words.element.iter()
                ):
                    self.headers.append(
                        (
                            reference.tag.removeprefix(_W).removesuffix("Reference"),
                            reference.get(f"{_W}type") or "default",
                            words.element,
                        )
                    )
            if self.headers:
                self.page |= setup
                return

    def at_stops(self, block: Element) -> Element:
        """A header's line with its words at the left, the center and the
        right, which Word puts there with tabs. The page has no tab stops, so
        it is a line aligned as its words are, or a table without lines with
        a cell for each place."""
        if block.tag != f"{_W}p":
            return block
        properties = block.find(f"{_W}pPr")
        if properties is None:
            properties = Element(f"{_W}pPr")
        styles = list(self.chain(_val(properties.find(f"{_W}pStyle"))))
        given = [style.tabs for style in reversed(styles)]
        stops: dict[int, str] = {}
        for tab in chain(*given, properties.iterfind(f"{_W}tabs/{_W}tab")):
            stops[_int(tab.get(f"{_W}pos"))] = _val(tab)
        # The nearest last.
        ahead = [each for each in sorted(stops.items())[::-1] if each[1] != "clear"]

        places = {side: Element(f"{_W}p") for side in ("left", "center", "right")}
        place = places["left"]
        reached = 0
        for child in _children(block):
            if child.tag == f"{_W}pPr":
                continue
            if child.tag != f"{_W}r":
                place.append(child)
                reached += len(_text_of(child)) * _TWIPS_PER_LETTER
                continue
            look = child.find(f"{_W}rPr")
            for piece in child:
                if piece is look:
                    continue
                side = ""
                if piece.tag == f"{_W}ptab":
                    side = piece.get(f"{_W}alignment") or ""
                elif piece.tag == f"{_W}tab":
                    # Words that reach past a stop go on to the next.
                    while ahead and place is places["left"] and ahead[-1][0] < reached:
                        ahead.pop()
                    side = ahead.pop()[1] if ahead else ""
                if side in ("center", "right"):
                    place = places[side]
                    continue
                if piece.tag == f"{_W}t":
                    reached += len(piece.text or "") * _TWIPS_PER_LETTER
                run = SubElement(place, f"{_W}r")
                if look is not None:
                    run.append(look)
                run.append(piece)

        said = [
            side
            for side, words in places.items()
            if _text_of(words)
            or any(
                words.find(f".//{_W}{mark}") is not None
                for mark in ("drawing", "fldChar", "fldSimple")
            )
        ]
        if said in ([], ["left"]):
            return block
        for side, words in places.items():
            own = deepcopy(properties)
            for aligned in own.findall(f"{_W}jc"):
                own.remove(aligned)
            SubElement(own, f"{_W}jc", {f"{_W}val": side})
            words.insert(0, own)
        if len(said) == 1:
            return places[said[0]]
        table = Element(f"{_W}tbl")
        width = SubElement(SubElement(table, f"{_W}tblPr"), f"{_W}tblW")
        width.attrib.update({f"{_W}type": "pct", f"{_W}w": "5000"})
        row = SubElement(table, f"{_W}tr")
        for side, words in places.items():
            if side == "center" and side not in said:
                continue
            cell = SubElement(row, f"{_W}tc")
            borders = SubElement(SubElement(cell, f"{_W}tcPr"), f"{_W}tcBorders")
            for edge in ("top", "right", "bottom", "left"):
                SubElement(borders, f"{_W}{edge}", {f"{_W}val": "nil"})
            cell.append(words)
        return table

    def section(self, section: Element | None) -> None:
        """The paper and margins of the first section the body ends, which
        are the document's."""
        if section is not None:
            references = [
                each
                for each in section
                if each.tag in (f"{_W}headerReference", f"{_W}footerReference")
            ]
            numbers = section.find(f"{_W}pgNumType")
            start = numbers.get(f"{_W}start") if numbers is not None else None
            if references:
                setup: dict[str, Any] = {"titlePg": _on(section.find(f"{_W}titlePg"))}
                if start is not None:
                    setup["pgNumType"] = {"start": _int(start)}
                self.sections.append((references, setup))
        size = section.find(f"{_W}pgSz") if section is not None else None
        if section is None or size is None or self.page:
            return
        margins = section.find(f"{_W}pgMar")
        self.page = _page(
            _int(size.get(f"{_W}w")),
            _int(size.get(f"{_W}h")),
            {}
            if margins is None
            else {
                # Below zero, the text may run under the header.
                side: _int((margins.get(f"{_W}{side}") or "").removeprefix("-"))
                for side in ("top", "right", "bottom", "left")
            },
        )

    def chain(self, style_id: str) -> Iterator[_WordStyle]:
        """A style, then the styles it is based on."""
        seen: set[str] = set()
        while style_id and style_id not in seen and style_id in self.styles:
            seen.add(style_id)
            style = self.styles[style_id]
            yield style
            style_id = style.based_on

    # -- blocks ---------------------------------------------------------------

    def block(self, container: _Container, element: Element, depth: int) -> None:
        tag = element.tag
        if tag == f"{_W}p":
            self.paragraph(container, element)
        elif tag == f"{_W}tbl":
            self.table(container, element, depth + 1)
        elif tag == f"{_W}sectPr":
            self.section(element)

    def paragraph(self, container: _Container, paragraph: Element) -> None:
        properties = paragraph.find(f"{_W}pPr")
        style_id = (
            _val(properties.find(f"{_W}pStyle")) if properties is not None else ""
        )
        heading = self.heading_level(properties, style_id)
        direct = _val(properties.find(f"{_W}jc")) if properties is not None else ""
        align = _DOCX_ALIGN.get(direct) or next(
            (style.align for style in self.chain(style_id) if style.align), ""
        )
        own = _docx_indents(properties)
        indents = dict(own)
        for style in self.chain(style_id):
            indents = style.indents | indents
        # A heading's look is its level; a paragraph's style formats its text.
        base: list[Element] = []
        self.breaks = container is self.body
        # No field the page writes goes on past its paragraph.
        self.fields = [(code, False) for code, _ in self.fields]
        if heading is not None:
            target = styled = container.block(_heading_tag(heading))
        else:
            base = [s.run for s in self.chain(style_id) if s.run is not None]
            base.reverse()
            numbered = self.list_level(properties, style_id)
            if numbered is None:
                target = styled = container.block("p")
            else:
                level, start, num_id, list_left = numbered
                styled = container.item(
                    level, self.counts.next(num_id, level, start), num_id
                )
                target = SubElement(styled, "p")
                # The list indents its items; what an item adds is its own.
                indents["left"] = own.get("left", 0) - list_left
                self.breaks = False
        starts = [
            _on(properties.find(f"{_W}pageBreakBefore"))
            if properties is not None
            else None,
            *(style.breaks for style in self.chain(style_id)),
        ]
        _styled(
            styled,
            _line_css(
                align,
                indents.get("left", 0),
                indents.get("right", 0),
                breaks=next((on for on in starts if on is not None), False)
                and self.breaks
                and len(self.body.element) > 1,
            ),
        )
        self.inline(target, paragraph, base)
        if properties is not None:
            self.section(properties.find(f"{_W}sectPr"))

    def heading_level(self, properties: Element | None, style_id: str) -> int | None:
        direct = (
            _val(properties.find(f"{_W}outlineLvl")) if properties is not None else ""
        )
        # Outline levels 0 to 8 are headings; 9 is body text.
        if direct.isdigit():
            return int(direct) + 1 if int(direct) < 9 else None
        for style in self.chain(style_id):
            if style.name == "title":
                return 1
            named = _HEADING_NAME.match(style.name)
            if named:
                return int(named.group(1))
            if style.outline is not None:
                return style.outline + 1 if style.outline < 9 else None
        return None

    def list_level(
        self, properties: Element | None, style_id: str
    ) -> tuple[int, int | None, str, int] | None:
        """The level a list paragraph sits at, the number that level starts
        at (``None`` for bullets), the list it belongs to, and the left indent
        that gives it."""
        num_id, ilvl = "", 0
        numbered = properties.find(f"{_W}numPr") if properties is not None else None
        if numbered is not None:
            num_id = _val(numbered.find(f"{_W}numId"))
            raw = _val(numbered.find(f"{_W}ilvl"))
            ilvl = int(raw) if raw.isdigit() else 0
        else:
            for style in self.chain(style_id):
                if style.num_id:
                    named = _LIST_NAME.match(style.name)
                    num_id = style.num_id
                    ilvl = int(named.group(1)) - 1 if named else style.ilvl
                    break
        if not num_id or num_id == "0":
            return None
        levels = self.numbering.get(num_id, {})
        # A list style of Word's own has the one level, however deep it sits.
        start, left = levels.get(ilvl) or levels.get(0) or (None, 0)
        return ilvl, start, num_id, left

    def table(self, container: _Container, table: Element, depth: int) -> None:
        rows = [row for row in _children(table) if row.tag == f"{_W}tr"]
        if depth > _MAX_TABLE_DEPTH:
            _rows_text_table(
                container,
                [[_text_of(cell) for cell in _cells(row)] for row in rows],
            )
            return
        # Each row's cells with the grid column each starts at, so a cell
        # merged down can find the cells it covers in the rows below.
        grid: list[list[tuple[int, int, str, Element]]] = []
        for row in rows:
            column = _int(_val(row.find(f"{_W}trPr/{_W}gridBefore")))
            cells = []
            for cell in _cells(row):
                properties = cell.find(f"{_W}tcPr")
                span_raw = (
                    _val(properties.find(f"{_W}gridSpan"))
                    if properties is not None
                    else ""
                )
                span = int(span_raw) if span_raw.isdigit() and int(span_raw) > 0 else 1
                merge = (
                    properties.find(f"{_W}vMerge") if properties is not None else None
                )
                state = "" if merge is None else merge.get(f"{_W}val", "continue")
                cells.append((column, span, state, cell))
                column += span
            grid.append(cells)
        width = max((c + span for cells in grid for c, span, _, _ in cells), default=0)
        out = container.block("table")
        if fit := _docx_fit(table, rows):
            out.set("data-auto-fit", fit)
        for index, (row, cells) in enumerate(zip(rows, grid)):
            header = row.find(f"{_W}trPr/{_W}tblHeader") is not None
            bare = self.bare_sides(table, row)
            tr = SubElement(out, "tr")
            for column, span, state, cell in cells:
                if state == "continue":
                    continue
                down = 1
                while (
                    state == "restart"
                    and index + down < len(grid)
                    and any(
                        c == column and s == "continue"
                        for c, _, s, _ in grid[index + down]
                    )
                ):
                    down += 1
                # The table's own side at each of the cell's.
                at = {
                    "top": "insideH" if index else "top",
                    "right": "insideV" if column + span < width else "right",
                    "bottom": "insideH" if index + down < len(grid) else "bottom",
                    "left": "insideV" if column else "left",
                }
                td = _styled(
                    SubElement(tr, "th" if header else "td"),
                    _docx_cell_css(
                        cell.find(f"{_W}tcPr"),
                        {side for side in at if at[side] in bare},
                    ),
                )
                if span > 1:
                    td.set("colspan", str(span))
                if down > 1:
                    td.set("rowspan", str(down))
                inner = _Container(td)
                for child in _children(cell):
                    self.block(inner, child, depth)

    def bare_sides(self, table: Element, row: Element) -> set[str]:
        """The sides of a table with no line at ``row``, ``insideH`` and
        ``insideV`` among them: Word draws one only where the row, the table
        or its style gives it. A style that borders some cells (a heading row,
        every other row) is not read that far, so it leaves no side bare."""
        named = _val(table.find(f"{_W}tblPr/{_W}tblStyle"))
        styles = list(self.chain(named or self.default_table))
        if any(style.cell_borders for style in styles):
            return set()
        given = [
            row.find(f"{_W}tblPrEx/{_W}tblBorders"),
            table.find(f"{_W}tblPr/{_W}tblBorders"),
            *(style.borders for style in styles),
        ]
        return {
            side
            for side in _DOCX_SIDES
            if _val(_docx_edge(given, side)) in _DOCX_NO_LINE
        }

    # -- inline ---------------------------------------------------------------

    def inline(self, target: Element, element: Element, base: list[Element]) -> None:
        """``element``'s runs, formatted over ``base``, its paragraph style's
        run properties."""
        for child in _children(element):
            if child.tag == f"{_W}r":
                self.run(target, child, base)
            elif child.tag == f"{_W}fldSimple":
                run = child.find(f"{_W}r")
                formats = self.run_formats(run, base) if run is not None else ()
                code = child.get(f"{_W}instr") or ""
                if not self.field(target, formats, code, run):
                    self.inline(target, child, base)
            elif child.tag == f"{_W}hyperlink":
                url = self.links.get(child.get(f"{_R}id") or "")
                self.inline(
                    SubElement(target, "a", href=url) if url else target, child, base
                )

    def run_formats(self, run: Element, base: list[Element]) -> tuple[str, ...]:
        """What a run looks like: its paragraph style's formats, then its
        character style's, then its own, each overriding the last."""
        properties = run.find(f"{_W}rPr")
        layers = list(base)
        if properties is not None:
            style_id = _val(properties.find(f"{_W}rStyle"))
            character = [s.run for s in self.chain(style_id) if s.run is not None]
            layers.extend(reversed(character))
            layers.append(properties)
        on: dict[str, bool] = {}
        for layer in layers:
            for name, tag in _DOCX_RUN_FORMATS:
                found = _on(layer.find(f"{_W}{name}"))
                if found is not None:
                    on[tag] = found
            align = _val(layer.find(f"{_W}vertAlign"))
            if align:
                on[_SUP] = align == "superscript"
                on[_SUB] = align == "subscript"
        return tuple(tag for tag in _FORMATS if on.get(tag))

    def run(self, target: Element, run: Element, base: list[Element]) -> None:
        formats = self.run_formats(run, base)
        for child in run:
            tag = child.tag
            if tag == f"{_W}fldChar":
                kind = child.get(f"{_W}fldCharType")
                if kind == "begin":
                    self.fields.append(("", False))
                elif self.fields:
                    code, written = self.fields.pop()
                    hidden = any(outer for _, outer in self.fields)
                    if kind == "separate":
                        self.fields.append((code, None))
                    elif not written and not hidden:
                        self.field(target, formats, code, run)
            elif tag == f"{_W}instrText" and self.fields:
                code, written = self.fields.pop()
                self.fields.append((code + (child.text or ""), written))
            elif tag != f"{_W}rPr" and self.in_field(target, formats, run):
                continue
            elif tag == f"{_W}t":
                _add_text(_formatted(target, formats), child.text or "")
            elif tag == f"{_W}tab":
                _add_text(target, "\t")
            elif tag == f"{_W}noBreakHyphen":
                _add_text(target, "-")
            elif tag == f"{_W}cr" or (
                tag == f"{_W}br" and child.get(f"{_W}type") in (None, "textWrapping")
            ):
                SubElement(target, "br")
            elif tag == f"{_W}br" and child.get(f"{_W}type") == "page" and self.breaks:
                SubElement(target, "br", style="break-after: page")
            elif tag == f"{_W}drawing":
                self.drawing(target, child)
            elif tag in (f"{_W}footnoteReference", f"{_W}endnoteReference"):
                self.note(target, child)
            elif tag == f"{_MC}AlternateContent":
                choice = child.find(f"{_MC}Choice")
                if choice is not None:
                    self.run(target, choice, base)

    def in_field(self, target: Element, formats: tuple[str, ...], run: Element) -> bool:
        """Whether a run is the words of a field the page writes, which is
        written as the first of them looks."""
        if any(written for _, written in self.fields):
            return True
        if not self.fields or self.fields[-1][1] is not None:
            return False
        code, _ = self.fields.pop()
        written = self.field(target, formats, code, run)
        self.fields.append((code, written))
        return written

    def field(
        self,
        target: Element,
        formats: tuple[str, ...],
        code: str,
        run: Element | None,
    ) -> bool:
        """Write a Word field the page has too, by its code (``PAGE \\* roman``),
        or say it has none."""
        name = (code.split() or [""])[0].upper()
        picture = _DATE_PICTURE.search(code) if name == "DATE" else None
        if name not in FIELDS or (name == "DATE" and not picture):
            return False
        span = SubElement(_formatted(target, formats), "span", {"data-field": name})
        if picture:
            own = _val(run.find(f"{_W}rPr/{_W}lang")) if run is not None else ""
            span.set("data-format", picture.group(1))
            span.set("lang", (own or self.lang)[:2])
        return True

    def drawing(self, target: Element, drawing: Element) -> None:
        for frame in drawing:
            blip = frame.find(f".//{_A}blip")
            name = (
                self.images.get(blip.get(f"{_R}embed") or "")
                if blip is not None
                else None
            )
            if not name:
                continue
            properties = frame.find(f"{_WP}docPr")
            alt = ""
            if properties is not None:
                alt = properties.get("descr") or properties.get("title") or ""
            extent = frame.find(f"{_WP}extent")
            width = height = 0
            if extent is not None:
                width = _int(extent.get("cx")) // _EMU_PER_PX
                height = _int(extent.get("cy")) // _EMU_PER_PX
            if name not in self.pictures:
                self.pictures.append(name)
            _picture(target, name, alt.strip(), width, height)


def _val(element: Element | None) -> str:
    return (element.get(f"{_W}val") or "") if element is not None else ""


#: A table's sides, with each name Word writes one by.
_DOCX_SIDES = {
    "top": ("top",),
    "right": ("right", "end"),
    "bottom": ("bottom",),
    "left": ("left", "start"),
    "insideH": ("insideH",),
    "insideV": ("insideV",),
}
#: The lines that are none, a side given nothing among them.
_DOCX_NO_LINE = ("", "nil", "none")


def _docx_edge(given: list[Element | None], side: str) -> Element | None:
    """The line the first of ``given`` to name ``side`` gives it."""
    return next(
        (
            edge
            for borders in given
            if borders is not None
            for name in _DOCX_SIDES[side]
            if (edge := borders.find(f"{_W}{name}")) is not None
        ),
        None,
    )


def _docx_cell_css(properties: Element | None, bare: set[str]) -> dict[str, str]:
    """A Word cell's own shading, vertical alignment and borders as CSS, with
    no line on a side in ``bare`` it gives none. A line its table or its
    table's style gives every cell is not read: the page's own shows there."""
    if properties is None:
        properties = Element(f"{_W}tcPr")
    css: dict[str, str] = {}
    shading = properties.find(f"{_W}shd")
    fill = (shading.get(f"{_W}fill") if shading is not None else None) or "auto"
    if fill != "auto":
        css["background-color"] = f"#{fill.lower()}"
    valign = _DOCX_VALIGN.get(_val(properties.find(f"{_W}vAlign")))
    if valign:
        css["vertical-align"] = valign
    borders = properties.find(f"{_W}tcBorders")
    for side in ("top", "right", "bottom", "left"):
        edge = _docx_edge([borders], side)
        if edge is None:
            if side in bare:
                css[f"border-{side}"] = "none"
            continue
        line = _val(edge)
        if line in _DOCX_NO_LINE:
            css[f"border-{side}"] = "none"
            continue
        twin = "double" if line.startswith(("thinThick", "thickThin")) else "solid"
        color = edge.get(f"{_W}color") or "auto"
        css[f"border-{side}"] = " ".join(
            (
                # Word gives the width in eighths of a point.
                f"{_int(edge.get(f'{_W}sz')) / 6:.2f}px",
                _DOCX_LINES.get(line, twin),
                "#000000" if color == "auto" else f"#{color.lower()}",
            )
        )
    return css


def _docx_indents(properties: Element | None) -> dict[str, int]:
    """The left and right indents a paragraph's properties set, in twips."""
    indent = properties.find(f"{_W}ind") if properties is not None else None
    if indent is None:
        return {}
    return {
        side: _int(raw)
        for side in ("left", "right")
        for name in _DOCX_SIDES[side]
        if (raw := indent.get(f"{_W}{name}")) is not None
    }


def _docx_fit(table: Element, rows: list[Element]) -> str:
    """How Word fits a table, where it is plain: ``window``, the width of the
    text, or ``contents``, where neither the table nor any of its cells asks
    for a width. Most tables ask for none but give their cells one."""
    width = table.find(f"{_W}tblPr/{_W}tblW")
    if width is None:
        return ""
    kind = width.get(f"{_W}type")
    if kind == "pct":
        return "window" if width.get(f"{_W}w") in ("5000", "100%") else ""
    layout = table.find(f"{_W}tblPr/{_W}tblLayout")
    sized = any(
        _int(cell_width.get(f"{_W}w"))
        for row in rows
        for cell in _cells(row)
        if (cell_width := cell.find(f"{_W}tcPr/{_W}tcW")) is not None
    )
    fixed = layout is not None and layout.get(f"{_W}type") == "fixed"
    return "contents" if kind == "auto" and not fixed and not sized else ""


def _int(raw: str | None) -> int:
    return int(raw) if raw and raw.isdigit() else 0


def _unwrapped(element: Element) -> list[Element]:
    """``element``, or what it holds when it is a wrapper Word puts around
    content: a content control, a tracked insertion. A contents table, which
    whatever opens the document makes again, is left out."""
    if element.tag == f"{_W}sdt":
        gallery = element.find(f"{_W}sdtPr/{_W}docPartObj/{_W}docPartGallery")
        if _val(gallery) == "Table of Contents":
            return []
        return _children(element.find(f"{_W}sdtContent"))
    if element.tag in _DOCX_WRAPPERS:
        return _children(element)
    return [element]


def _children(element: Element | None) -> list[Element]:
    """An element's children, with Word's wrappers opened up."""
    if element is None:
        return []
    return [inner for child in element for inner in _unwrapped(child)]


def _cells(row: Element) -> list[Element]:
    return [cell for cell in _children(row) if cell.tag == f"{_W}tc"]


def _text_of(element: Element) -> str:
    return "".join(t.text or "" for t in element.iter(f"{_W}t")).strip()


# ── OpenDocument ─────────────────────────────────────────────────────────────

_OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
_STYLE = "{urn:oasis:names:tc:opendocument:xmlns:style:1.0}"
_TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_DRAW = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
_FO = "{urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0}"
_SVG = "{urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0}"
_XLINK = "{http://www.w3.org/1999/xlink}"

#: Pixels at 96 dpi in one of each length unit OpenDocument writes.
_PX_PER_UNIT = {
    "in": 96.0,
    "cm": 96 / 2.54,
    "mm": 96 / 25.4,
    "pt": 96 / 72,
    "pc": 16.0,
    "px": 1.0,
}
_LENGTH = re.compile(r"^([0-9.]+)([a-z]+)$")
#: A paragraph's ``fo:text-align`` as CSS's.
_ODT_ALIGN = {
    "start": "left",
    "left": "left",
    "center": "center",
    "end": "right",
    "right": "right",
    "justify": "justify",
}
#: Inline content that isn't the text: comments, tracked-change marks.
_ODT_SKIPPED_INLINE = frozenset(
    {
        f"{_OFFICE}annotation",
        f"{_OFFICE}annotation-end",
        f"{_TEXT}change",
        f"{_TEXT}change-start",
        f"{_TEXT}change-end",
    }
)


@dataclass
class _OdtStyle:
    parent: str = ""
    #: Formats it sets: ``tag`` → on or off.
    formats: dict[str, bool] = field(default_factory=dict)
    #: ``text:level`` → the number it starts at, or ``None`` for bullets, for
    #: a list style.
    levels: dict[int, int | None] = field(default_factory=dict)
    #: The ``text-align`` its paragraphs take.
    align: str = ""
    #: The indents and the page break it sets, as OpenDocument writes them.
    paragraph: dict[str, str] = field(default_factory=dict)
    #: A table cell style's look, as CSS.
    cell: dict[str, str] = field(default_factory=dict)


class _Odt:
    def __init__(self, package: zipfile.ZipFile) -> None:
        self.package = package
        self.pictures: list[str] = []
        self.styles: dict[str, _OdtStyle] = {}
        self.page: dict[str, Any] = {}
        #: Each page layout's properties, by name.
        self.layouts: dict[str, dict[str, Any]] = {}
        self.body = _Container(Element("div"))
        #: How many separate lists the body has started.
        self.lists = 0
        self.counts = _Counts()
        #: How much more the tables may add, counted as rows and cells are
        #: written, so a repeat is refused before its copies are made.
        self.table_room = MAX_TABLE_BYTES

    def read(self) -> Element:
        handle = _part(self.package, "styles.xml")
        if handle is not None:
            with handle:
                for element in _elements(handle):
                    if element.tag in (
                        f"{_OFFICE}styles",
                        f"{_OFFICE}automatic-styles",
                    ):
                        self.read_styles(element)
                    elif element.tag == f"{_OFFICE}master-styles":
                        # The first is the one a document starts in.
                        master = element.find(f"{_STYLE}master-page")
                        if master is not None:
                            name = master.get(f"{_STYLE}page-layout-name") or ""
                            self.page |= self.layouts.get(name, {})
        with self.package.open("content.xml") as handle:
            for element in _elements(handle, f"{_OFFICE}text"):
                if element.tag == f"{_OFFICE}automatic-styles":
                    self.read_styles(element)
                else:
                    self.block(self.body, element, 0)
        return self.body.element

    def read_styles(self, styles: Element) -> None:
        for element in styles:
            name = element.get(f"{_STYLE}name") or ""
            # The document's hyphenation is its default paragraph's.
            if name == "Standard" or (
                element.tag == f"{_STYLE}default-style"
                and element.get(f"{_STYLE}family") == "paragraph"
            ):
                text = element.find(f"{_STYLE}text-properties")
                hyphenate = text.get(f"{_FO}hyphenate") if text is not None else None
                if hyphenate:
                    self.page["autoHyphenation"] = hyphenate == "true"
            if element.tag == f"{_STYLE}page-layout":
                properties = element.find(f"{_STYLE}page-layout-properties")
                if properties is not None:
                    every = properties.get(f"{_FO}margin")
                    self.layouts[name] = _page(
                        round(_twips(properties.get(f"{_FO}page-width"))),
                        round(_twips(properties.get(f"{_FO}page-height"))),
                        {
                            side: round(
                                _twips(properties.get(f"{_FO}margin-{side}") or every)
                            )
                            for side in ("top", "right", "bottom", "left")
                        },
                    )
            elif element.tag == f"{_STYLE}style":
                style = _OdtStyle(
                    parent=element.get(f"{_STYLE}parent-style-name") or ""
                )
                text = element.find(f"{_STYLE}text-properties")
                if text is not None:
                    style.formats = _odt_formats(text)
                paragraph = element.find(f"{_STYLE}paragraph-properties")
                if paragraph is not None:
                    raw = paragraph.get(f"{_FO}text-align") or ""
                    style.align = _ODT_ALIGN.get(raw, "")
                    style.paragraph = {
                        key: raw
                        for key in ("margin-left", "margin-right", "break-before")
                        if (raw := paragraph.get(f"{_FO}{key}"))
                    }
                cell = element.find(f"{_STYLE}table-cell-properties")
                if cell is not None:
                    style.cell = _odt_cell_css(cell)
                self.styles[name] = style
            elif element.tag == f"{_TEXT}list-style":
                levels: dict[int, int | None] = {}
                for level_style in element:
                    level = level_style.get(f"{_TEXT}level") or ""
                    if level.isdigit():
                        numbered = (
                            level_style.tag == f"{_TEXT}list-level-style-number"
                            and level_style.get(f"{_STYLE}num-format")
                        )
                        levels[int(level)] = (
                            list_start(level_style.get(f"{_TEXT}start-value"))
                            if numbered
                            else None
                        )
                self.styles[name] = _OdtStyle(levels=levels)

    def chain(self, name: str) -> Iterator[tuple[str, _OdtStyle]]:
        seen: set[str] = set()
        while name and name not in seen and name in self.styles:
            seen.add(name)
            style = self.styles[name]
            yield name, style
            name = style.parent

    def formats(self, name: str, base: tuple[str, ...] = ()) -> tuple[str, ...]:
        """What text in style ``name`` looks like, inside text that looks
        like ``base``."""
        on = dict.fromkeys(base, True)
        for _, style in reversed(list(self.chain(name))):
            on.update(style.formats)
        return tuple(tag for tag in _FORMATS if on.get(tag))

    def laid_out(
        self, container: _Container, target: Element, element: Element
    ) -> Element:
        """``target``, just put in ``container``, aligned, indented and
        starting a page as the paragraph ``element``'s style says."""
        name = element.get(f"{_TEXT}style-name") or ""
        align = next((s.align for _, s in self.chain(name) if s.align), "")
        says: dict[str, str] = {}
        for _, style in self.chain(name):
            says = style.paragraph | says
        return _styled(
            target,
            _line_css(
                align,
                _twips(says.get("margin-left")),
                _twips(says.get("margin-right")),
                breaks=says.get("break-before") == "page"
                and container is self.body
                and len(container.element) > 1,
            ),
        )

    # -- blocks ---------------------------------------------------------------

    def block(self, container: _Container, element: Element, depth: int) -> None:
        tag = element.tag
        if tag == f"{_TEXT}h":
            outline = element.get(f"{_TEXT}outline-level") or "1"
            target = container.block(
                _heading_tag(int(outline) if outline.isdigit() else 1)
            )
            self.inline(self.laid_out(container, target, element), element, ())
        elif tag == f"{_TEXT}p":
            style = element.get(f"{_TEXT}style-name") or ""
            if any(name == "Title" for name, _ in self.chain(style)):
                target, formats = container.block("h1"), ()
            else:
                target, formats = container.block("p"), self.formats(style)
            self.inline(self.laid_out(container, target, element), element, formats)
        elif tag == f"{_TEXT}list":
            if element.get(f"{_TEXT}continue-numbering") != "true" and not (
                element.get(f"{_TEXT}continue-list")
            ):
                self.lists += 1
            self.read_list(container, element, 0, None, self.lists, depth)
        elif tag == f"{_TABLE}table":
            self.table(container, element, depth + 1)
        elif tag == f"{_DRAW}frame":
            self.frame(container.block("p"), element)
        elif tag == f"{_TEXT}section":
            for child in element:
                self.block(container, child, depth)

    def read_list(
        self,
        container: _Container,
        listed: Element,
        level: int,
        inherited: str | None,
        key: int,
        depth: int,
    ) -> None:
        """A list and the lists inside it, all part of the body's list
        ``key``. What an item holds besides lists is read as blocks into the
        item, which the walker lays on its line."""
        style_name = listed.get(f"{_TEXT}style-name") or inherited
        style = self.styles.get(style_name or "")
        start = style.levels.get(level + 1) if style else None
        for item in listed:
            if item.tag not in (f"{_TEXT}list-item", f"{_TEXT}list-header"):
                continue
            # An item can start the count again at a number of its own.
            own = item.get(f"{_TEXT}start-value")
            again = own is not None and start is not None
            first = list_start(own) if again else start
            entry: _Container | None = None
            for child in item:
                if child.tag == f"{_TEXT}list":
                    self.read_list(container, child, level + 1, style_name, key, depth)
                    continue
                if entry is None:
                    number = self.counts.next(key, level, first, again=again)
                    entry = _Container(container.item(level, number, key, again=again))
                self.block(entry, child, depth)

    def table(self, container: _Container, table: Element, depth: int) -> None:
        rows: list[tuple[bool, Element]] = []
        for child in table:
            if child.tag == f"{_TABLE}table-row":
                rows.append((False, child))
            elif child.tag in (
                f"{_TABLE}table-header-rows",
                f"{_TABLE}table-rows",
                f"{_TABLE}table-row-group",
            ):
                header = child.tag == f"{_TABLE}table-header-rows"
                rows.extend(
                    (header, row) for row in child if row.tag == f"{_TABLE}table-row"
                )
        if depth > _MAX_TABLE_DEPTH:
            _rows_text_table(
                container,
                [
                    [
                        " ".join(
                            "".join(p.itertext()) for p in cell.iter(f"{_TEXT}p")
                        ).strip()
                        for cell in row
                        if cell.tag == f"{_TABLE}table-cell"
                    ]
                    for _, row in rows
                ],
            )
            return
        out = container.block("table")
        row_times = self.repeats([row for _, row in rows], "number-rows-repeated")
        for (header, row), times in zip(rows, row_times):
            cells = [cell for cell in row if cell.tag == f"{_TABLE}table-cell"]
            cell_times = self.repeats(cells, "number-columns-repeated")
            costs = [_CELL_BYTES + len("".join(cell.itertext())) for cell in cells]
            looks = [
                (
                    self.styles.get(cell.get(f"{_TABLE}style-name") or "")
                    or _OdtStyle()
                ).cell
                for cell in cells
            ]
            for _ in range(times):
                self.spend(_CELL_BYTES)
                tr = SubElement(out, "tr")
                for cell, repeat, cost, look in zip(cells, cell_times, costs, looks):
                    for _ in range(repeat):
                        self.spend(cost)
                        td = _styled(SubElement(tr, "th" if header else "td"), look)
                        for attribute, name in (
                            ("number-columns-spanned", "colspan"),
                            ("number-rows-spanned", "rowspan"),
                        ):
                            span = cell.get(f"{_TABLE}{attribute}") or ""
                            if span.isdigit() and int(span) > 1:
                                td.set(name, span)
                        inner = _Container(td)
                        for child in cell:
                            self.block(inner, child, depth)

    def repeats(self, elements: list[Element], attribute: str) -> list[int]:
        """How many times each row or cell is written: as many as its
        ``table:<attribute>`` says, except an empty one with nothing filled
        after it, which pads the table to the page's edge and is written
        once."""
        filled = [i for i, element in enumerate(elements) if not _empty(element)]
        last = filled[-1] if filled else -1
        out: list[int] = []
        for index, element in enumerate(elements):
            raw = element.get(f"{_TABLE}{attribute}") or ""
            times = int(raw) if raw.isdigit() and int(raw) > 1 else 1
            out.append(1 if index > last else times)
        return out

    def spend(self, cost: int) -> None:
        """Count ``cost`` against what the tables may add, refusing the
        document once they would add more than it can hold."""
        self.table_room -= cost
        if self.table_room < 0:
            raise _too_large()

    # -- inline ---------------------------------------------------------------

    def inline(
        self, target: Element, element: Element, formats: tuple[str, ...]
    ) -> None:
        _add_text(_formatted(target, formats), element.text or "")
        for child in element:
            tag = child.tag
            if tag in _ODT_SKIPPED_INLINE:
                pass
            elif tag == f"{_TEXT}span":
                style = child.get(f"{_TEXT}style-name") or ""
                self.inline(target, child, self.formats(style, formats))
            elif tag == f"{_TEXT}a":
                href = child.get(f"{_XLINK}href") or ""
                self.inline(
                    SubElement(target, "a", href=href) if href else target,
                    child,
                    formats,
                )
            elif tag == f"{_TEXT}s":
                _add_text(target, " ")
            elif tag == f"{_TEXT}tab":
                _add_text(target, "\t")
            elif tag == f"{_TEXT}line-break":
                SubElement(target, "br")
            elif tag == f"{_TEXT}note":
                words = _Container(SubElement(target, "span", {"data-footnote": ""}))
                for block in child.iterfind(f"{_TEXT}note-body/*"):
                    self.block(words, block, 0)
            elif tag == f"{_DRAW}frame":
                self.frame(target, child)
            elif tag == f"{_DRAW}a":
                for frame in child.iter(f"{_DRAW}frame"):
                    self.frame(target, frame)
            else:
                # A field or a bookmark: what it shows, if anything.
                self.inline(target, child, formats)
            _add_text(_formatted(target, formats), child.tail or "")

    def frame(self, target: Element, frame: Element) -> None:
        image = frame.find(f"{_DRAW}image")
        href = (image.get(f"{_XLINK}href") or "") if image is not None else ""
        if not href or "://" in href or href.startswith("/"):
            return
        name = posixpath.normpath(href.removeprefix("./"))
        alt = (
            "".join(
                "".join(part.itertext())
                for part in (frame.find(f"{_SVG}desc"), frame.find(f"{_SVG}title"))
                if part is not None
            )
            or frame.get(f"{_DRAW}name")
            or ""
        )
        if name not in self.pictures:
            self.pictures.append(name)
        _picture(
            target,
            name,
            alt.strip(),
            _pixels(frame.get(f"{_SVG}width")),
            _pixels(frame.get(f"{_SVG}height")),
        )


def _empty(element: Element) -> bool:
    """Whether a row or cell shows nothing: no text and no picture."""
    return (
        not "".join(element.itertext()).strip()
        and element.find(f".//{_DRAW}frame") is None
    )


def _odt_formats(properties: Element) -> dict[str, bool]:
    formats: dict[str, bool] = {}
    weight = properties.get(f"{_FO}font-weight")
    if weight:
        formats[_BOLD] = weight == "bold" or (weight.isdigit() and int(weight) >= 600)
    style = properties.get(f"{_FO}font-style")
    if style:
        formats[_ITALIC] = style in ("italic", "oblique")
    for attribute, tag in (
        ("text-underline-style", _UNDERLINE),
        ("text-line-through-style", _STRIKE),
    ):
        value = properties.get(f"{_STYLE}{attribute}")
        if value:
            formats[tag] = value != "none"
    position = (properties.get(f"{_STYLE}text-position") or "").split()
    if position:
        first = position[0]
        formats[_SUP] = first == "super" or (
            first.endswith("%") and not first.startswith(("-", "0"))
        )
        formats[_SUB] = first == "sub" or first.startswith("-")
    return formats


def _odt_cell_css(properties: Element) -> dict[str, str]:
    """A table cell style's fill, vertical alignment and borders as CSS,
    which OpenDocument writes much as CSS does, its widths in px."""
    css: dict[str, str] = {}
    fill = properties.get(f"{_FO}background-color") or "transparent"
    if fill != "transparent":
        css["background-color"] = fill
    valign = properties.get(f"{_STYLE}vertical-align") or ""
    if valign in ("top", "middle", "bottom"):
        css["vertical-align"] = valign
    every = properties.get(f"{_FO}border")
    for side in ("top", "right", "bottom", "left"):
        border = properties.get(f"{_FO}border-{side}") or every
        if border:
            css[f"border-{side}"] = " ".join(
                f"{_pixels(token)}px" if _LENGTH.match(token) else token
                for token in border.split()
            )
    return css


def _length(raw: str | None) -> float:
    """An OpenDocument length in pixels at 96 dpi; 0 for anything else."""
    match = _LENGTH.match((raw or "").strip())
    if not match or match.group(2) not in _PX_PER_UNIT:
        return 0
    try:
        return float(match.group(1)) * _PX_PER_UNIT[match.group(2)]
    except ValueError:
        return 0


def _pixels(raw: str | None) -> int:
    return round(_length(raw))


def _twips(raw: str | None) -> float:
    return _length(raw) * 15


# ── Pages ────────────────────────────────────────────────────────────────────

_PAGES_HANDLER = Path(__file__).parent.parent / "pages_worker.py"
#: How long one Pages file may take to read.
_PAGES_TIME_MS = 60_000
_PAGES_IDLE_SECONDS = 300
_PAGES_ADDRESS_SPACE_BYTES = 1536 * 1024 * 1024
_PAGES_FORMATS = {
    "bold": _BOLD,
    "italic": _ITALIC,
    "underline": _UNDERLINE,
    "strikethrough": _STRIKE,
    "sub": _SUB,
    "super": _SUP,
}
#: Where Pages breaks a line inside a paragraph.
_PAGES_LINE = re.compile("[\n\v\u2028]")
#: Its marks for page and section breaks, which XML can't hold.
_PAGES_MARKS = re.compile("[\x00-\x08\x0c-\x1f]")

_pages_pool: Pool | None = None
_pages_lock = threading.Lock()


def _the_pages_pool() -> Pool:
    global _pages_pool
    with _pages_lock:
        if _pages_pool is None:
            # The app's lifespan stops it; a process that has none stops it
            # on its way out.
            atexit.register(shutdown)
            _pages_pool = Pool(
                handler=_PAGES_HANDLER,
                arguments=[
                    str(MAX_DOCUMENT_PACKAGE_BYTES),
                    str(MAX_TABLE_BYTES // _CELL_BYTES),
                    str(_PAGES_ADDRESS_SPACE_BYTES),
                ],
                size=1,
                time_ms=_PAGES_TIME_MS,
                idle_seconds=_PAGES_IDLE_SECONDS,
            )
        return _pages_pool


def shutdown() -> None:
    """Stop the pool's worker; the next Pages file starts a new pool."""
    global _pages_pool
    with _pages_lock:
        pool, _pages_pool = _pages_pool, None
    if pool is not None:
        pool.shutdown()


class _Pages:
    def __init__(self, package: zipfile.ZipFile, data: bytes) -> None:
        self.package = package
        self.data = data
        self.pictures: list[str] = []
        self.page: dict[str, Any] = {}
        self.body = _Container(Element("div"))

    def read(self) -> Element:
        with tempfile.NamedTemporaryFile(suffix=".pages") as copy:
            copy.write(self.data)
            copy.flush()
            try:
                read = _the_pages_pool().ask({"path": copy.name})
            except PoolError as exc:
                raise _too_large() from exc
        if read.get("too_large"):
            raise _too_large()
        if "blocks" not in read:
            raise FileContentError(FileMessages.INVALID_FILE)
        for block in read["blocks"]:
            if "rows" in block:
                self.table(block["rows"])
            elif "picture" in block:
                self.picture(block["picture"])
            else:
                self.paragraph(block)
        return self.body.element

    def paragraph(self, block: dict[str, Any]) -> None:
        if block["list"]:
            depth, ordered = block["list"]
            target = SubElement(
                self.body.item(depth, 1 if ordered else None, None), "p"
            )
        else:
            heading = block["heading"]
            target = self.body.block(_heading_tag(heading) if heading else "p")
        for text, formats, link in block["runs"]:
            on = {_PAGES_FORMATS[name] for name in formats}
            self.text(
                SubElement(target, "a", href=link) if link else target,
                text,
                tuple(tag for tag in _FORMATS if tag in on),
            )

    def text(self, target: Element, text: str, formats: tuple[str, ...] = ()) -> None:
        for index, line in enumerate(_PAGES_LINE.split(text)):
            if index:
                SubElement(target, "br")
            if line := _PAGES_MARKS.sub("", line):
                _add_text(_formatted(target, formats), line)

    def table(self, rows: list[list[list[Any]]]) -> None:
        out = self.body.block("table")
        for row in rows:
            tr = SubElement(out, "tr")
            for text, header, down, across in row:
                cell = SubElement(tr, "th" if header else "td")
                if down > 1:
                    cell.set("rowspan", str(down))
                if across > 1:
                    cell.set("colspan", str(across))
                self.text(SubElement(cell, "p"), text)

    def picture(self, name: str) -> None:
        # Pages writes UTF-8 names without the flag that says so, which
        # zipfile then reads as code page 437.
        for member in (name, name.encode().decode("cp437")):
            if member in self.package.NameToInfo:
                if member not in self.pictures:
                    self.pictures.append(member)
                _picture(self.body.block("p"), member, "", 0, 0)
                return
