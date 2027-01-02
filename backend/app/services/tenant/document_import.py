"""Read a Word (``.docx``), OpenDocument text (``.odt``) or Pages (``.pages``)
file into the XHTML the wiki importer's walker reads
(:func:`confluence_storage.storage_to_lexical`).

A Pages file is read in a worker process (:mod:`app.services.pages_worker`), and
only its blocks are written as XHTML here. The other two formats are a zip
holding the body as XML: ``word/document.xml``, or ``content.xml``. Each is read here into plain XHTML, its headings, paragraphs
and their formatting, colors, fonts, spacing, alignment, indents and page
breaks, lists and their markers, tables, their column widths and their cells'
fill, borders and vertical alignment (as inline CSS), links, and pictures and
how text wraps around them, and the walker makes that the editor's own document, so a converted
file is built by the same rules an imported page is. A picture is named by its path inside the zip, as an
attachment by its filename, and handed back with its bytes for the caller to
store. The paper, margins and hyphenation of its first section are handed back
too, as the editor's document keeps them, and so are a Word file's headers and
footers, with the page numbers, dates and file names in them. A text box is a
shape with its words in it, or, where it holds what a shape's text cannot (a
list, a table, a picture, a link, a field, a footnote), its words come after the
paragraph it is in. An endnote reads as a footnote. Comments are handed back
beside the XHTML, whose words name the ones on them (``data-comments``).
Embedded objects are not read. A tracked insertion reads as written and a
tracked deletion as gone.

The XML is read through defusedxml, one top-level block at a time, and
nothing is opened before the zip's declared sizes are checked.
"""

from __future__ import annotations

import atexit
import colorsys
import io
import math
import posixpath
import re
import tempfile
import threading
import uuid
import zipfile
import zlib
from collections.abc import Callable, Generator, Iterable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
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
from app.schemas.color import lightness, office_theme_color, theme_hex
from app.schemas.tenant.brand import Theme
from app.services.export.lexical import (
    _PX_TO_PT,
    _SHAPE_SIDE_MAX,
    _SPACING,
    _WORD_NUMBER_FORMATS,
    FIELDS,
    _css_hex,
    page_setup,
)
from app.services.export.markdown import list_start
from app.services.export.office_theme import WORD_NAMES
from app.services.import_engine.common import parse_datetime
from app.services.tenant.attachments import MAX_IMAGE_BYTES
from app.services.tenant.brand import office_theme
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

#: What text looks like: each formatting tag, on or off, and each CSS property
#: of :data:`_TEXT_CSS` it is set in, empty for the document's own; and the
#: marks of the comments on it, in :data:`_COMMENTS`.
Look = dict[str, bool | str]
_COMMENTS = "data-comments"
_TEXT_CSS = ("color", "background-color", "font-family", "font-size")
#: The size of the editor's own text, which a paragraph needn't say.
_TEXT_SIZE = 16
_OWN_SIZE = ("font-size", f"{_TEXT_SIZE}px")
#: What kind of paragraph a footnote's is, and a shape's, and the sizes that
#: are their own: the editor's 14px, which Word rounds to 9.5pt, and other
#: apps' 10pt.
_NOTE = "footnote"
_SHAPED = "shape"
_NOTE_SIZES = ("14px", "13.82px", "14.55px")
#: The size of a shape's text as a number, and the space around it.
_SHAPE_TEXT_SIZE = 14
_SHAPE_PADDING = 4
#: A single line, as a multiple of its text's size (``SINGLE_LINE``,
#: `paragraph-spacing-extension.ts`).
_SINGLE_LINE = 1.2
#: Bullets by the characters other apps write them as; the page's own is empty.
#: The private ones are Symbol's and Wingdings'.
_BULLETS = {
    "\u2022": "",
    "\u25cf": "",
    "\uf0b7": "",
    "o": "\u25e6",
    "\uf0a7": "\u25aa",
    "\uf076": "\u2756",
    "\uf0d8": "\u27a2",
    "\uf0fc": "\u2713",
}


@dataclass(frozen=True)
class ReadComment:
    """What somebody said in a comment, or in a reply to one."""

    body: str
    author: str
    at: datetime | None


@dataclass
class ReadConversation:
    """A comment and the replies to it."""

    #: The id the words it is on carry in the XHTML.
    mark: str = field(default_factory=lambda: str(uuid.uuid4()))
    said: list[ReadComment] = field(default_factory=list)
    resolved: bool = False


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
    comments: list[ReadConversation] = field(default_factory=list)
    #: Its theme, where a color it shows is one of the theme's.
    theme: Theme | None = None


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
            reader.comments.settle(root)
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
    for line in root.iter("p"):
        if not len(line) and not line.text:
            line.set("data-blank", "true")
    return ReadDocument(
        tostring(root, encoding="unicode"),
        pictures,
        page_setup(reader.page),
        [
            (part, pages, tostring(words, encoding="unicode"))
            for part, pages, words in getattr(reader, "headers", ())
        ],
        list(reader.comments.conversations.values()),
        reader.whole_theme if isinstance(reader, _Docx) and reader.theme_used else None,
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


def _text_look(look: Look, kind: str) -> Look:
    """``look`` without what the text is anyway: the size of the editor's own
    in ordinary text, of no ``kind``; a footnote's or a shape's; bold in a
    title or a heading."""
    if kind == "subtitle":
        return look
    if kind in (_NOTE, _SHAPED):
        own = look.get("font-size") in _NOTE_SIZES
        return {key: on for key, on in look.items() if key != "font-size" or not own}
    name, own = (_BOLD, True) if kind else _OWN_SIZE
    return {key: on for key, on in look.items() if (key, on) != (name, own)}


def _formatted(parent: Element, look: Look) -> Element:
    """Where text that looks like ``look`` goes inside ``parent``: one element
    per format, nested, and one for its CSS, inside one that names the comments
    on it."""
    if on := look.get(_COMMENTS):
        parent = SubElement(parent, "span", {_COMMENTS: str(on)})
    for tag in _FORMATS:
        if look.get(tag):
            parent = SubElement(parent, tag)
    css = {name: str(look[name]) for name in _TEXT_CSS if look.get(name)}
    return _styled(SubElement(parent, "span"), css) if css else parent


def _add_words(parent: Element, look: Look, words: str) -> None:
    if words:
        _add_text(_formatted(parent, look), words)


class _Comments:
    """A file's comments, and the words they are on, as its text is read."""

    def __init__(self) -> None:
        #: By the file's name for the comment that begins each.
        self.conversations: dict[str, ReadConversation] = {}
        #: Each comment's conversation, by the file's name for the comment.
        self.of: dict[str, ReadConversation] = {}
        #: The comments the words being read are on, by name.
        self.open: dict[str, str] = {}
        #: Where each conversation stands, by its mark.
        self.places: dict[str, Element] = {}
        #: How much more they may add, counted as they are written.
        self.room = MAX_TABLE_BYTES

    def spend(self, cost: int) -> None:
        self.room -= cost
        if self.room < 0:
            raise _too_large()

    def add(
        self,
        name: str,
        body: str,
        author: str = "",
        at: datetime | None = None,
        *,
        answers: str = "",
        resolved: bool = False,
    ) -> None:
        """A comment the file calls ``name``, or a reply to the one it
        ``answers``, which came before it."""
        body = body.strip()
        if not body or name in self.of:
            return
        self.spend(_CELL_BYTES + len(body))
        conversation = self.of.get(answers)
        if conversation is None:
            conversation = ReadConversation(resolved=resolved)
            self.conversations[name] = conversation
        conversation.said.append(ReadComment(body, author.strip(), at))
        self.of[name] = conversation

    def stand(self, name: str, place: Element) -> None:
        """``name`` is said in ``place``, a line of the text."""
        if conversation := self.of.get(name):
            self.places.setdefault(conversation.mark, place)

    def start(self, name: str) -> None:
        if conversation := self.of.get(name):
            self.open[name] = conversation.mark

    def end(self, name: str) -> None:
        self.open.pop(name, None)

    @contextmanager
    def apart(self) -> Generator[None]:
        """While words that stand apart from the text around them are read: a
        footnote's, a text box's."""
        outer, self.open = self.open, {}
        try:
            yield
        finally:
            self.open = outer

    def look(self, names: Iterable[str] | None = None) -> Look:
        """What words on the open comments, or on ``names``, say of them."""
        marks = (
            self.open.values()
            if names is None
            else [self.of[name].mark for name in names if name in self.of]
        )
        if not marks:
            return {}
        on = " ".join(dict.fromkeys(marks))
        self.spend(len(on))
        return {_COMMENTS: on}

    def settle(self, root: Element) -> None:
        """Put each conversation on no words of ``root`` on the line it stands
        in, where that has some."""
        held = {
            mark
            for span in root.iter("span")
            if (on := span.get(_COMMENTS)) and "".join(span.itertext()).strip()
            for mark in on.split()
        }
        for mark, place in self.places.items():
            if mark not in held and "".join(place.itertext()).strip():
                words = Element("span", {_COMMENTS: mark})
                words.text, place.text = place.text, None
                words[:], place[:] = place[:], [words]


def _editor_px(twips: float) -> float:
    """Twips, twentieths of a point, in the editor's pixels."""
    return round(twips / 20 / _PX_TO_PT, 2)


def _marker(character: str) -> str:
    """A list's bullet as CSS's ``list-style-type``; empty for the page's own
    and for one only its font can draw."""
    bullet = _BULLETS.get(character, character)
    if len(bullet) != 1 or not bullet.isprintable() or bullet in " \"';\\":
        return ""
    return f'"{bullet}"'


def _columns(table: Element, widths: list[float], fit: str) -> None:
    """A table's column widths, given in twips, and how it is fitted: at those
    widths unless it says otherwise."""
    if fit != "contents" and widths and all(width > 0 for width in widths):
        fit = fit or "fixed"
        group = SubElement(table, "colgroup")
        for width in widths:
            _styled(SubElement(group, "col"), {"width": f"{_editor_px(width):g}px"})
    if fit:
        table.set("data-auto-fit", fit)


def _picture(
    parent: Element,
    name: str,
    alt: str,
    width: int,
    height: int,
    wrap: dict[str, str] | None = None,
) -> Element:
    image = SubElement(parent, "ac:image")
    if alt:
        image.set("ac:alt", alt)
    if width > 0 and height > 0:
        image.set("ac:width", str(width))
        image.set("ac:height", str(height))
    for key, value in (wrap or {}).items():
        image.set(f"data-{key}", value)
    SubElement(image, "ri:attachment", {"ri:filename": name})
    return image


def _turned(rotation: float, flips: str) -> dict[str, str]:
    """How far a picture or a shape is turned and which ways it is flipped, as
    it is said beside how text wraps around it."""
    turned = {"rotation": f"{rotation:g}"} if rotation else {}
    return turned | {f"flip-{way}": "true" for way in flips}


def _stack(layers: list[tuple[int, Element]]) -> None:
    """Say which of the pictures and shapes behind or in front of the text is
    over which, by the height each came with, where that is not the order the
    text has them in."""
    ordered = sorted(layers, key=lambda layer: layer[0])
    if ordered != layers:
        for place, (_, element) in enumerate(ordered, start=1):
            element.set("data-order", str(place * 1024))


def _part_wrap(group: dict[str, str], name: str, x: float, y: float) -> dict[str, str]:
    """How text wraps around a part of the group ``name``, ``x`` and ``y`` px
    from the corner of the group, which text wraps around as ``group`` says. The
    parts of one in the text, or at its edge, are in the text on their own."""
    if "y" not in group:
        return {}
    return group | {
        "x": str(max(0, int(group["x"]) + round(x))),
        "y": str(int(group["y"]) + round(y)),
        "group": name,
    }


def _shape(
    preset: str,
    width: float,
    height: float,
    *,
    fill: str = "",
    outline: str = "",
    weight: float = 0,
    rotation: float = 0,
    form: str = "",
    flips: str = "",
    wrap: dict[str, str] | None = None,
) -> Element:
    """A shape for a text box's paragraphs to go in, its size and its
    outline's ``weight`` in twips, its colors as hex, ``rotation`` in degrees,
    its ``form`` as its preset's guides, ``name: value``, and which ways it
    ``flips``, ``h`` and ``v``."""
    says = {
        "ac:width": f"{min(max(_editor_px(width), 1), _SHAPE_SIDE_MAX):.0f}",
        "ac:height": f"{min(max(_editor_px(height), 1), _SHAPE_SIDE_MAX):.0f}",
        "data-shape": preset,
        "data-fill": fill,
        "data-outline": outline,
        "data-outline-width": f"{_editor_px(weight):g}" if outline else "",
        **{
            f"data-{key}": value
            for key, value in (_turned(rotation, flips) | (wrap or {})).items()
        },
        "data-form": form,
    }
    return Element("ac:shape", {key: value for key, value in says.items() if value})


_MARGIN = re.compile(r"margin-(?:top|bottom): ([\d.]+)px")
_LINE_HEIGHT = re.compile(r"line-height: ([\d.]+)%")


def _make_room(shape: Element) -> None:
    """Make ``shape`` as tall as its words may need: a shape cuts off what it
    has no room for, and its fonts are not always the file's."""
    room = max(int(shape.get("ac:width") or 0) - 2 * _SHAPE_PADDING, 1)
    height = 2.0 * _SHAPE_PADDING
    for line in shape:
        style = line.get("style") or ""
        size = _tallest(line, _SHAPE_TEXT_SIZE) or _SHAPE_TEXT_SIZE
        # A letter is about half as wide as it is tall.
        across = len("".join(line.itertext())) * size / 2
        lines = max(math.ceil(across / room), 1) + len(line.findall(".//br"))
        spacing = _LINE_HEIGHT.search(style)
        single = float(spacing.group(1)) / 100 if spacing else 1
        height += lines * size * _SINGLE_LINE * single
        height += sum(float(each) for each in _MARGIN.findall(style))
    needed = min(math.ceil(height), _SHAPE_SIDE_MAX)
    shape.set("ac:height", str(max(needed, int(shape.get("ac:height") or 0))))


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
        self,
        level: int,
        number: int | None,
        key: object,
        marker: str = "",
        *,
        again: bool = False,
        picture: str = "",
    ) -> Element:
        """A new list item at ``level`` (0 outermost) of the source list
        ``key`` names, bulleted or counted ``number`` as ``marker`` says (CSS's
        ``list-style-type``) or bulleted with ``picture``, nested under the last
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
            _styled(listed, {"list-style-type": marker} if marker else {})
            if picture:
                listed.set("data-bullet", picture)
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


#: A line height in twips, as a layout's ``rule``: the line's, or its least.
_EXACT, _AT_LEAST = 1, 2
#: The line spacings a paragraph here can have, in 240ths of a single line.
_LINE_LIMITS = tuple(240 * limit for limit in _SPACING["lineSpacing"][1:])


_FONT_SIZE = re.compile(r"font-size: ([\d.]+)px")


def _tallest(element: Element, size: float = _TEXT_SIZE) -> float:
    """The size of the largest text in ``element``, in the editor's pixels;
    0 where it has none."""
    if own := _FONT_SIZE.search(element.get("style") or ""):
        size = float(own.group(1))
    sizes = [size] if (element.text or "").strip() else []
    for child in element:
        if "data-footnote" not in child.attrib:
            sizes.append(_tallest(child, size))
        if (child.tail or "").strip():
            sizes.append(size)
    return max(sizes, default=0)


def _line_css(
    align: str, layout: dict[str, float], *, breaks: bool, words: Element
) -> dict[str, str]:
    """A paragraph's alignment, its indents and the space around it, given in
    twips, in the editor's pixels, its line spacing, given in 240ths of a
    single line, and whether it starts a page, as CSS. A line height in twips
    is the spacing that gives ``words``, the paragraph's, that height."""
    css = {"text-align": align} if align else {}
    for side in ("left", "right"):
        if layout.get(side, 0) > 0:
            css[f"margin-{side}"] = f"{_editor_px(layout[side]):g}px"
    for key, side in (("before", "top"), ("after", "bottom")):
        if key in layout:
            css[f"margin-{side}"] = f"{_editor_px(layout[key]):g}px"
    if line := layout.get("line"):
        if rule := layout.get("rule"):
            size = _tallest(words) or _TEXT_SIZE
            line = 240 * _editor_px(line) / (size * _SINGLE_LINE)
            line = max(line, 240) if rule == _AT_LEAST else line
            line = min(max(line, _LINE_LIMITS[0]), _LINE_LIMITS[1])
        css["line-height"] = f"{round(line / 2.4, 1):g}%"
    if breaks:
        css["break-before"] = "page"
    return css


def _note_css(css: dict[str, str]) -> dict[str, str]:
    """A footnote's paragraph's CSS without what it is anyway: single lines
    with no space between, and the indent other apps hang its number in."""
    own = {"margin-top": "0px", "margin-bottom": "0px", "line-height": "100%"}
    return {
        key: value
        for key, value in css.items()
        if own.get(key) != value and key != "margin-left"
    }


#: What a paragraph's layout says of the space around its lines.
_SPACE = ("before", "after", "line", "rule")


def _spaced(layout: dict[str, float], *, boxed: bool = False) -> dict[str, float]:
    """``layout`` with all of its spacing, where the document gives it some or
    it is ``boxed``, in a text box: what it leaves out is none, and single
    lines, not the page's own."""
    given = boxed or any(key in layout for key in _SPACE)
    return {"before": 0, "after": 0, "line": 240} | layout if given else layout


def _moment(raw: str | None) -> datetime | None:
    """When a file says something was said, in UTC where it names no zone."""
    at = parse_datetime(raw)
    return at if at is None or at.tzinfo else at.replace(tzinfo=UTC)


class _Neighbours:
    """Leaves out the space between paragraphs of one style, where the style
    asks for none between them."""

    def __init__(self) -> None:
        #: The paragraph just written, its CSS, its style, and whether it asks.
        self.last: tuple[Element, dict[str, str], str, bool] | None = None

    def write(
        self, element: Element, css: dict[str, str], style: str, close: bool
    ) -> None:
        if self.last is not None and self.last[2] == style:
            above, above_css, _, above_close = self.last
            if above_close and "margin-bottom" in above_css:
                _styled(above, above_css | {"margin-bottom": "0px"})
            if close and "margin-top" in css:
                css = css | {"margin-top": "0px"}
        _styled(element, css)
        self.last = (element, css, style, close)


def _page(width: int, height: int, margins: dict[str, int]) -> dict[str, Any]:
    """A section's paper and margins, given in twips, for ``page_setup``."""
    turned = {"orient": "landscape"} if width > height else {}
    return {"pgSz": {"w": width, "h": height, **turned}, "pgMar": margins}


# ── Word ─────────────────────────────────────────────────────────────────────

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
_W15 = "{http://schemas.microsoft.com/office/word/2012/wordml}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_WPS = "{http://schemas.microsoft.com/office/word/2010/wordprocessingShape}"
_WPG = "{http://schemas.microsoft.com/office/word/2010/wordprocessingGroup}"
_PIC = "{http://schemas.openxmlformats.org/drawingml/2006/picture}"
_RELS = "{http://schemas.openxmlformats.org/package/2006/relationships}"

#: About how wide a letter of 11pt text is, in twips.
_TWIPS_PER_LETTER = 105
#: English Metric Units to a twip, a twentieth of a point.
_EMU_PER_TWIP = 635
#: The text's width on a Letter page with Word's margins, in twips, and that
#: margin: where a picture is measured from, before its section is read.
_DOCX_TEXT_WIDTH = 9360
_DOCX_MARGIN = 1440
_HEADING = re.compile(r"h[1-6]$")
_HEADING_NAME = re.compile(r"^heading (\d)$")
_DOCX_TITLES = ("title", "subtitle")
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
#: Word's highlights, and its ways to count, by their names.
_DOCX_HIGHLIGHTS = {
    "black": "#000000",
    "blue": "#0000ff",
    "cyan": "#00ffff",
    "darkBlue": "#000080",
    "darkCyan": "#008080",
    "darkGray": "#808080",
    "darkGreen": "#008000",
    "darkMagenta": "#800080",
    "darkRed": "#800000",
    "darkYellow": "#808000",
    "green": "#00ff00",
    "lightGray": "#c0c0c0",
    "magenta": "#ff00ff",
    "red": "#ff0000",
    "yellow": "#ffff00",
}
_DOCX_COUNTS = {word: css for css, word in _WORD_NUMBER_FORMATS.items()}
#: The styles Word gives a link, whose look here is the page's.
_DOCX_LINKS = frozenset({"hyperlink", "followedhyperlink"})
#: What a shape's text cannot hold.
_DOCX_UNSHAPED = {
    f"{_W}{name}"
    for name in (
        *("tbl", "drawing", "pict", "object", "hyperlink", "fldSimple", "fldChar"),
        *("footnoteReference", "endnoteReference"),
    )
}
#: A theme's colors, by the names a drawing uses for the same ones.
_DOCX_SCHEME = {"tx1": "dk1", "bg1": "lt1", "tx2": "dk2", "bg2": "lt2"}
#: And by the names Word's own markup uses.
_DOCX_SLOTS = {
    **{word: office for office, word in WORD_NAMES.items()},
    "dark1": "dk1",
    "light1": "lt1",
    "dark2": "dk2",
    "light2": "lt2",
}
#: How dark a theme color text is in may be: a darker one is the preset it is
#: like, which a dark page can show.
_DARKEST_TEXT = 0.4
_DOCX_COLOR_NAMES = {"black": "000000", "white": "ffffff"}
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
    #: The indents and spacing it sets (:func:`_docx_layout`), whether its
    #: paragraphs start a page, and whether they go without space between them.
    layout: dict[str, float] = field(default_factory=dict)
    breaks: bool | None = None
    #: The tab stops it sets.
    tabs: list[Element] = field(default_factory=list)
    close: bool | None = None
    #: The borders it gives a table, and whether it gives some cells their own.
    borders: Element | None = None
    cell_borders: bool = False


@dataclass(frozen=True)
class _Level:
    """A level of a list: the number it starts at (``None`` for bullets), its
    left indent in twips, and its ``list-style-type``."""

    start: int | None = None
    left: float = 0
    marker: str = ""
    #: The picture it is bulleted with, by its path in the zip.
    picture: str = ""


class _Docx:
    def __init__(self, package: zipfile.ZipFile) -> None:
        self.package = package
        self.pictures: list[str] = []
        self.links: dict[str, str] = {}
        self.images: dict[str, str] = {}
        self.fonts: dict[str, str] = {}
        self.styles: dict[str, _WordStyle] = {}
        #: The styles of a table and of a paragraph that name none.
        self.default_table = ""
        self.default_paragraph = ""
        #: What every paragraph's text and layout start from.
        self.default_run: list[Element] = []
        self.default_layout: dict[str, float] = {}
        #: What the table being read lays its paragraphs out as.
        self.table_layout: dict[str, float] = {}
        self.neighbours = _Neighbours()
        #: The language it is written in, where a run names none.
        self.lang = "en"
        #: ``numId`` → ``ilvl`` → that level.
        self.numbering: dict[str, dict[int, _Level]] = {}
        self.counts = _Counts()
        self.page: dict[str, Any] = {}
        self.body = _Container(Element("div"))
        #: Whether a page break in the paragraph being read is one: the page
        #: breaks between blocks, not inside a table or a list.
        self.breaks = False
        #: The heading the paragraph being read is, ``shape`` in one, or empty.
        self.kind = ""
        #: The headers and footers of each section that names some, with how
        #: they are set.
        self.sections: list[tuple[list[Element], dict[str, Any]]] = []
        self.headers: list[tuple[str, str, Element]] = []
        #: Where in the body the section being read starts, and where a new
        #: column does.
        self.section_start = 0
        self.column_starts: list[int] = []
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
        self.comments = _Comments()
        #: Its theme's colors, by Office's names, as six hex digits; the theme
        #: whole, where it is; and whether anything read is in its colors.
        self.theme: dict[str, str] = {}
        self.whole_theme: Theme | None = None
        self.theme_used = False
        #: What is behind or in front of the text, as :func:`_stack` takes it.
        self.layers: list[tuple[int, Element]] = []
        #: How many groups of drawings it has.
        self.groups = 0
        #: The text boxes in the paragraph being read, each with the shape its
        #: words go in, or none where they go after the paragraph.
        self.boxes: list[tuple[Element | None, Element]] = []
        #: Whether what is being read goes in a shape, and whether it is a
        #: header's, a footer's or a footnote's, which hold none.
        self.boxed = False
        self.aside = False

    def read(self) -> Element:
        for kind in ("footnote", "endnote"):
            self.read_notes(kind)
        self.read_comments()
        self.read_relationships("word/numbering.xml")
        self.read_numbering()
        self.read_relationships("word/document.xml")
        self.read_fonts()
        self.read_theme()
        self.read_styles()
        with self.package.open("word/document.xml") as handle:
            for element in _elements(handle, f"{_W}body"):
                for block in _unwrapped(element):
                    self.block(self.body, block, 0)
        self.read_settings()
        self.read_headers()
        _stack(self.layers)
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
                    run = element.find(f"{_W}rPrDefault/{_W}rPr")
                    self.default_run = [run] if run is not None else []
                    self.default_layout = _docx_layout(
                        element.find(f"{_W}pPrDefault/{_W}pPr")
                    )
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
                    style.layout = _docx_layout(properties)
                    style.close = _on(properties.find(f"{_W}contextualSpacing"))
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
                elif default and element.get(f"{_W}type") == "paragraph":
                    self.default_paragraph = style_id

    def read_fonts(self) -> None:
        """The fonts Word draws in place of ones it couldn't find."""
        handle = _part(self.package, "word/fontTable.xml")
        if handle is None:
            return
        with handle:
            for element in _elements(handle):
                if other := _val(element.find(f"{_W}altName")):
                    # It may list several.
                    self.fonts[element.get(f"{_W}name") or ""] = other.split(",")[0]

    def read_theme(self) -> None:
        handle = _part(self.package, "word/theme/theme1.xml")
        if handle is None:
            return
        with handle:
            for element in _elements(handle):
                for color in element.iterfind(f"{_A}clrScheme/*"):
                    self.theme[color.tag.removeprefix(_A)] = self.color(color)[1:]
                if element.tag != f"{_A}themeElements":
                    continue
                latin = {
                    role: found.get("typeface") or ""
                    for role, kind in (("heading", "majorFont"), ("body", "minorFont"))
                    if (found := element.find(f"{_A}fontScheme/{_A}{kind}/{_A}latin"))
                    is not None
                }
                scheme = element.find(f"{_A}clrScheme")
                self.whole_theme = office_theme(
                    (scheme.get("name") if scheme is not None else None) or "",
                    {office: f"#{color}" for office, color in self.theme.items()},
                    latin,
                )

    def themed(
        self, office: str, share: float, drawn: str, darkest: float = 0.0
    ) -> str:
        """The theme color ``office`` names, ``share`` lighter or darker, as
        the editor keeps it; ``drawn``, its hex, for one that is none of the
        editor's, for one darker than ``darkest``, and for the theme's plain
        light, which is the page's own."""
        if self.whole_theme is None or (office == "lt1" and not share):
            return drawn
        kept = office_theme_color(office, share)
        own = theme_hex(kept, self.whole_theme.colors.model_dump()) if kept else None
        if kept is None or own is None or lightness(own) < darkest:
            return drawn
        self.theme_used = True
        return kept

    def word_color(
        self, element: Element, prefix: str, drawn: str, darkest: float = 0.0
    ) -> str:
        """The color an element of Word's gives, ``drawn`` as hex, as a theme
        color where it names one: ``themeColor`` and its tint or shade, or
        with the prefix ``themeFill`` a shade's."""
        name = element.get(f"{_W}{'themeColor' if prefix == 'theme' else prefix}")
        if not name:
            return drawn
        tint, shade = (element.get(f"{_W}{prefix}{way}") for way in ("Tint", "Shade"))
        try:
            share = (
                1 - int(tint, 16) / 255 if tint else int(shade or "FF", 16) / 255 - 1
            )
        except ValueError:
            return drawn
        return self.themed(_DOCX_SLOTS.get(name, name), share, drawn, darkest)

    def read_numbering(self) -> None:
        handle = _part(self.package, "word/numbering.xml")
        if handle is None:
            return
        abstract: dict[str, dict[int, _Level]] = {}
        bullets: dict[str, str] = {}
        with handle:
            for element in _elements(handle):
                if element.tag == f"{_W}numPicBullet":
                    # These come first in the part.
                    names = (
                        self.images.get(shown.get(f"{_R}{key}") or "")
                        for shown in element.iter()
                        for key in ("id", "embed")
                    )
                    bullets[element.get(f"{_W}numPicBulletId") or ""] = next(
                        filter(None, names), ""
                    )
                elif element.tag == f"{_W}abstractNum":
                    abstract[element.get(f"{_W}abstractNumId") or ""] = {
                        _int(level.get(f"{_W}ilvl")): _docx_level(level, bullets)
                        for level in element.findall(f"{_W}lvl")
                    }
                elif element.tag == f"{_W}num":
                    # The abstract ones come first in the part.
                    levels = dict(
                        abstract.get(_val(element.find(f"{_W}abstractNumId")), {})
                    )
                    for override in element.findall(f"{_W}lvlOverride"):
                        ilvl = _int(override.get(f"{_W}ilvl"))
                        own = override.find(f"{_W}lvl")
                        if own is not None:
                            levels[ilvl] = _docx_level(own, bullets)
                        start = override.find(f"{_W}startOverride")
                        level = levels.get(ilvl)
                        if start is not None and level and level.start is not None:
                            levels[ilvl] = replace(level, start=list_start(_val(start)))
                    self.numbering[element.get(f"{_W}numId") or ""] = levels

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

    def read_comments(self) -> None:
        """Its comments. What each answers, and whether it is resolved, is in
        a part of its own, by the id of the comment's last paragraph."""
        more: dict[str, Element] = {}
        if handle := _part(self.package, "word/commentsExtended.xml"):
            with handle:
                for element in _elements(handle):
                    more[element.get(f"{_W15}paraId") or ""] = deepcopy(element)
        handle = _part(self.package, "word/comments.xml")
        if handle is None:
            return
        #: Each comment's name, by its last paragraph's id.
        named: dict[str, str] = {}
        with handle:
            for element in _elements(handle):
                name = element.get(f"{_W}id") or ""
                lines = list(element.iter(f"{_W}p"))
                last = (lines[-1].get(f"{_W14}paraId") or "") if lines else ""
                named.setdefault(last, name)
                says = more.get(last) if last else None
                self.comments.add(
                    name,
                    "\n\n".join(_docx_words(line) for line in lines),
                    element.get(f"{_W}author") or "",
                    _moment(element.get(f"{_W}date")),
                    answers=""
                    if says is None
                    else named.get(says.get(f"{_W15}paraIdParent") or "-", ""),
                    resolved=says is not None
                    and says.get(f"{_W15}done") in ("1", "true"),
                )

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
        outer = (
            *(self.links, self.images, self.fields, self.breaks),
            *(self.kind, self.table_layout, self.neighbours),
        )
        self.links, self.images, self.fields = links, images, []
        self.table_layout, self.neighbours = {}, _Neighbours()
        # The text boxes beside it are its paragraph's, not its own.
        boxes, self.boxes = self.boxes, []
        aside, self.aside = self.aside, True
        with self.comments.apart():
            for child in element:
                for block in _unwrapped(child):
                    self.block(words, block, 0)
        self.boxes, self.aside = boxes, aside
        self.links, self.images, self.fields, self.breaks, *rest = outer
        self.kind, self.table_layout, self.neighbours = rest

    def read_headers(self) -> None:
        """The headers and footers of the first section that says something in
        one: a document here has one set."""
        self.aside = True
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
            self.columns(section)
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

    def columns(self, section: Element) -> None:
        """Lay the section just read out side by side, where it is in columns
        and says where each starts: at a column break, or at a heading, one to
        a column. In any other the text runs on from column to column, which
        is one column here."""
        body = self.body.element
        blocks = list(body)[self.section_start :]
        starts = [at - self.section_start for at in self.column_starts]
        self.section_start = len(body)
        self.column_starts = []
        setup = section.find(f"{_W}cols")
        count = _int(setup.get(f"{_W}num")) if setup is not None else 0
        if not starts:
            starts = [i for i, b in enumerate(blocks) if _HEADING.match(b.tag)]
            if starts[:1] != [0] or len(starts) != count:
                return
        starts = sorted({0, *starts} - {len(blocks)})
        # A page breaks between blocks, never in a column.
        paged = any(
            "break-" in (e.get("style") or "") for b in blocks for e in b.iter()
        )
        if not 1 < len(starts) <= count or paged:
            return
        layout = SubElement(SubElement(body, "ac:layout"), "ac:layout-section")
        for start, end in zip(starts, [*starts[1:], len(blocks)], strict=True):
            column = SubElement(layout, "ac:layout-cell")
            for block in blocks[start:end]:
                body.remove(block)
                column.append(block)
        self.body.lists.clear()
        self.section_start = len(body)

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
            boxes, self.boxes = self.boxes, []
            for shape, content in boxes:
                self.box(container, shape, content, depth)
        elif tag == f"{_W}tbl":
            self.table(container, element, depth + 1)
        elif tag == f"{_W}sectPr":
            self.section(element)
        elif tag == f"{_W}commentRangeStart":
            self.comments.start(element.get(f"{_W}id") or "")
        elif tag == f"{_W}commentRangeEnd":
            self.comments.end(element.get(f"{_W}id") or "")

    def box(
        self,
        container: _Container,
        shape: Element | None,
        content: Element,
        depth: int,
    ) -> None:
        """A text box's paragraphs, in its ``shape`` or, with none, after the
        paragraph it is in, which was put in ``container``."""
        outer = self.neighbours.last, self.fields
        self.neighbours.last, self.fields = None, []
        self.boxed = shape is not None
        into = container if shape is None else _Container(shape)
        with self.comments.apart():
            for child in _children(content):
                self.block(into, child, depth)
        self.boxed = False
        self.neighbours.last, self.fields = outer
        if shape is not None:
            _make_room(shape)

    def paragraph(self, container: _Container, paragraph: Element) -> None:
        properties = paragraph.find(f"{_W}pPr")
        style_id = (
            _val(properties.find(f"{_W}pStyle")) if properties is not None else ""
        ) or self.default_paragraph
        styles = list(self.chain(style_id))
        heading = "" if self.boxed else self.heading(properties, styles)
        direct = _val(properties.find(f"{_W}jc")) if properties is not None else ""
        align = _DOCX_ALIGN.get(direct) or next(
            (style.align for style in styles if style.align),
            # A shape centers what says nothing.
            "left" if self.boxed else "",
        )
        own = _docx_layout(properties)
        layout = dict(own)
        for style in styles:
            layout = style.layout | layout
        layout = _spaced(
            self.default_layout | self.table_layout | layout, boxed=self.boxed
        )
        base = [
            *self.default_run,
            *(s.run for s in reversed(styles) if s.run is not None),
        ]
        noted = "data-footnote" in container.element.attrib
        self.kind = heading or (_NOTE if noted else _SHAPED if self.boxed else "")
        self.breaks = container is self.body
        # No field the page writes goes on past its paragraph.
        self.fields = [(code, False) for code, _ in self.fields]
        if heading:
            if heading in _DOCX_TITLES:
                target = container.block("p")
                target.set("data-style", heading)
            else:
                target = container.block(heading)
            # What a link to it names it by.
            marks = [
                mark.get(f"{_W}name") or ""
                for mark in paragraph.iter(f"{_W}bookmarkStart")
            ]
            if marks:
                target.set("id", " ".join(marks))
            styled = target
        else:
            numbered = self.list_level(properties, styles)
            if numbered is None:
                target = styled = container.block("p")
            else:
                ilvl, level, num_id = numbered
                styled = container.item(
                    ilvl,
                    self.counts.next(num_id, ilvl, level.start),
                    num_id,
                    level.marker,
                    picture=level.picture,
                )
                if level.picture and level.picture not in self.pictures:
                    self.pictures.append(level.picture)
                target = SubElement(styled, "p")
                # The list indents its items; what an item adds is its own.
                layout["left"] = own.get("left", 0) - level.left
                self.breaks = False
        starts = [
            _on(properties.find(f"{_W}pageBreakBefore"))
            if properties is not None
            else None,
            *(style.breaks for style in styles),
        ]
        close = [
            _on(properties.find(f"{_W}contextualSpacing"))
            if properties is not None
            else None,
            *(style.close for style in styles),
        ]
        count = len(self.body.element)
        self.inline(target, paragraph, base)
        breaks = next((on for on in starts if on is not None), False)
        breaks = breaks and self.breaks and count > 1
        closes = next((on for on in close if on is not None), False)
        while True:
            mark = target.find("br[@data-column]")
            at = len(target) if mark is None else list(target).index(mark)
            words, after = "" if mark is None else mark.tail, target[at + 1 :]
            del target[at:]
            css = _line_css(align, layout, words=target, breaks=breaks)
            if noted:
                css = _note_css(css)
            self.neighbours.write(styled, css, style_id, closes)
            if mark is None:
                break
            self.column_starts.append(len(self.body.element))
            if not (words or after):
                break
            # What comes after a column break is a paragraph like it.
            named = target.get("data-style")
            target = styled = container.block(target.tag)
            if named:
                target.set("data-style", named)
            target.text = words
            target.extend(after)
            breaks = False
        if properties is not None:
            self.section(properties.find(f"{_W}sectPr"))

    def heading(self, properties: Element | None, styles: list[_WordStyle]) -> str:
        """The heading a paragraph is, as its tag, or ``title`` or
        ``subtitle``; empty for ordinary text."""
        direct = (
            _val(properties.find(f"{_W}outlineLvl")) if properties is not None else ""
        )
        # Outline levels 0 to 8 are headings; 9 is body text.
        if direct.isdigit():
            return _heading_tag(int(direct) + 1) if int(direct) < 9 else ""
        for style in styles:
            if style.name in _DOCX_TITLES:
                return style.name
            named = _HEADING_NAME.match(style.name)
            if named:
                return _heading_tag(int(named.group(1)))
            if style.outline is not None:
                return _heading_tag(style.outline + 1) if style.outline < 9 else ""
        return ""

    def list_level(
        self, properties: Element | None, styles: list[_WordStyle]
    ) -> tuple[int, _Level, str] | None:
        """How deep a list paragraph sits, that level of its list, and the
        list."""
        num_id, ilvl = "", 0
        numbered = properties.find(f"{_W}numPr") if properties is not None else None
        if numbered is not None:
            num_id = _val(numbered.find(f"{_W}numId"))
            raw = _val(numbered.find(f"{_W}ilvl"))
            ilvl = int(raw) if raw.isdigit() else 0
        else:
            for style in styles:
                if style.num_id:
                    named = _LIST_NAME.match(style.name)
                    num_id = style.num_id
                    ilvl = int(named.group(1)) - 1 if named else style.ilvl
                    break
        if not num_id or num_id == "0":
            return None
        levels = self.numbering.get(num_id, {})
        # A list style of Word's own has the one level, however deep it sits.
        return ilvl, levels.get(ilvl) or levels.get(0) or _Level(), num_id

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
        _columns(
            out,
            [
                _int(column.get(f"{_W}w"))
                for column in table.findall(f"{_W}tblGrid/{_W}gridCol")
            ],
            _docx_fit(table, rows),
        )
        outer, self.table_layout = self.table_layout, {}
        for style in self.table_styles(table):
            self.table_layout = style.layout | self.table_layout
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
                        self.word_color,
                    ),
                )
                if span > 1:
                    td.set("colspan", str(span))
                if down > 1:
                    td.set("rowspan", str(down))
                inner = _Container(td)
                self.neighbours.last = None
                for child in _children(cell):
                    self.block(inner, child, depth)
        self.table_layout, self.neighbours.last = outer, None

    def table_styles(self, table: Element) -> list[_WordStyle]:
        named = _val(table.find(f"{_W}tblPr/{_W}tblStyle"))
        return list(self.chain(named or self.default_table))

    def bare_sides(self, table: Element, row: Element) -> set[str]:
        """The sides of a table with no line at ``row``, ``insideH`` and
        ``insideV`` among them: Word draws one only where the row, the table
        or its style gives it. A style that borders some cells (a heading row,
        every other row) is not read that far, so it leaves no side bare."""
        styles = self.table_styles(table)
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
            elif child.tag == f"{_W}commentRangeStart":
                self.comments.start(child.get(f"{_W}id") or "")
            elif child.tag == f"{_W}commentRangeEnd":
                self.comments.end(child.get(f"{_W}id") or "")
            elif child.tag == f"{_W}fldSimple":
                run = child.find(f"{_W}r")
                look = self.look(run, base) if run is not None else {}
                code = child.get(f"{_W}instr") or ""
                if not self.field(target, look, code, run):
                    self.inline(target, child, base)
            elif child.tag == f"{_W}hyperlink":
                url = self.links.get(child.get(f"{_R}id") or "")
                if not url and (mark := child.get(f"{_W}anchor")):
                    url = f"#{mark}"
                self.inline(
                    SubElement(target, "a", href=url) if url else target, child, base
                )

    def look(self, run: Element, base: list[Element]) -> Look:
        """What a run looks like: its paragraph style's formats, then its
        character style's, then its own, each overriding the last."""
        properties = run.find(f"{_W}rPr")
        layers = list(base)
        if properties is not None:
            style_id = _val(properties.find(f"{_W}rStyle"))
            character = [
                style.run
                for style in self.chain(style_id)
                if style.run is not None and style.name not in _DOCX_LINKS
            ]
            layers.extend(reversed(character))
            layers.append(properties)
        on: Look = {}
        for layer in layers:
            for name, tag in _DOCX_RUN_FORMATS:
                found = _on(layer.find(f"{_W}{name}"))
                if found is not None:
                    on[tag] = found
            align = _val(layer.find(f"{_W}vertAlign"))
            if align:
                on[_SUP] = align == "superscript"
                on[_SUB] = align == "subscript"
            on |= _docx_text_css(layer, self.text_color)
        if on.get("font-family") in self.fonts:
            on["font-family"] = self.fonts[str(on["font-family"])]
        return _text_look(on, self.kind) | self.comments.look()

    def text_color(self, element: Element) -> str:
        """The color text is set in, empty for the page's own."""
        drawn = f"#{_val(element).lower()}"
        # Word draws the theme color it names, whatever hex is saved beside it.
        return self.word_color(
            element, "theme", "" if drawn == "#auto" else drawn, _DARKEST_TEXT
        )

    def run(self, target: Element, run: Element, base: list[Element]) -> None:
        look = self.look(run, base)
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
                        self.field(target, look, code, run)
            elif tag == f"{_W}instrText" and self.fields:
                code, written = self.fields.pop()
                self.fields.append((code + (child.text or ""), written))
            elif tag == f"{_W}commentReference":
                # After the words it is on, if any.
                name = child.get(f"{_W}id") or ""
                self.comments.end(name)
                self.comments.stand(name, target)
            elif tag != f"{_W}rPr" and self.in_field(target, look, run):
                continue
            elif tag == f"{_W}t":
                _add_words(target, look, child.text or "")
            elif tag == f"{_W}tab":
                _add_words(target, self.comments.look(), "\t")
            elif tag == f"{_W}noBreakHyphen":
                _add_words(target, self.comments.look(), "-")
            elif tag == f"{_W}cr" or (
                tag == f"{_W}br" and child.get(f"{_W}type") in (None, "textWrapping")
            ):
                SubElement(target, "br")
            elif tag == f"{_W}br" and child.get(f"{_W}type") == "page" and self.breaks:
                SubElement(target, "br", style="break-after: page")
            elif (
                tag == f"{_W}br" and child.get(f"{_W}type") == "column" and self.breaks
            ):
                if not "".join(target.itertext()).strip():
                    # Before this paragraph.
                    self.column_starts.append(len(self.body.element) - 1)
                elif target.tag != "a":
                    SubElement(target, "br", {"data-column": "true"})
            elif tag == f"{_W}drawing":
                self.drawing(target, child)
            elif tag in (f"{_W}footnoteReference", f"{_W}endnoteReference"):
                self.note(target, child)
            elif tag == f"{_W}pict":
                # How Word drew before 2010, and what it has no newer form for.
                self.boxes += [(None, box) for box in _text_boxes(child)]
            elif tag == f"{_MC}AlternateContent":
                choice = child.find(f"{_MC}Choice")
                if choice is not None:
                    self.run(target, choice, base)

    def in_field(self, target: Element, look: Look, run: Element) -> bool:
        """Whether a run is the words of a field the page writes, which is
        written as the first of them looks."""
        if any(written for _, written in self.fields):
            return True
        if not self.fields or self.fields[-1][1] is not None:
            return False
        code, _ = self.fields.pop()
        written = self.field(target, look, code, run)
        self.fields.append((code, written))
        return written

    def field(
        self,
        target: Element,
        look: Look,
        code: str,
        run: Element | None,
    ) -> bool:
        """Write a Word field the page has too, by its code (``PAGE \\* roman``),
        or say it has none."""
        name = (code.split() or [""])[0].upper()
        picture = _DATE_PICTURE.search(code) if name == "DATE" else None
        if name not in FIELDS or (name == "DATE" and not picture):
            return False
        span = SubElement(_formatted(target, look), "span", {"data-field": name})
        if picture:
            own = _val(run.find(f"{_W}rPr/{_W}lang")) if run is not None else ""
            span.set("data-format", picture.group(1))
            span.set("lang", (own or self.lang)[:2])
        return True

    def drawing(self, target: Element, drawing: Element) -> None:
        for frame in drawing:
            wrap = _docx_wrap(frame)
            height = _int(frame.get("relativeHeight")) if "y" in wrap else None
            data = frame.find(f"{_A}graphic/{_A}graphicData")
            grouped = data.find(f"{_WPG}wgp") if data is not None else None
            if grouped is not None and not self.aside:
                self.group(target, frame, grouped, wrap, height)
                continue
            alone = data.find(f"{_WPS}wsp") if data is not None else None
            blip = next((e for e in _drawn(frame) if e.tag == f"{_A}blip"), None)
            name = (
                self.images.get(blip.get(f"{_R}embed") or "")
                if blip is not None
                else None
            )
            boxes = _text_boxes(frame)
            extent = frame.find(f"{_WP}extent")
            size = [
                _int(extent.get(side)) if extent is not None else 0
                for side in ("cx", "cy")
            ]
            if not name and alone is not None and len(boxes) < 2:
                self.shape(target, alone, size, wrap, height)
                continue
            self.boxes += [(None, box) for box in boxes]
            if not name:
                continue
            properties = frame.find(f"{_WP}docPr")
            alt = ""
            if properties is not None:
                alt = properties.get("descr") or properties.get("title") or ""
            self.picture(target, name, alt, size, wrap, height)

    def picture(
        self,
        target: Element,
        name: str,
        alt: str,
        size: list[int],
        wrap: dict[str, str],
        height: int | None,
    ) -> None:
        if name not in self.pictures:
            self.pictures.append(name)
        across, down = (round(_editor_px(side / _EMU_PER_TWIP)) for side in size)
        image = _picture(target, name, alt.strip(), across, down, wrap)
        if height is not None:
            self.layers.append((height, image))

    def group(
        self,
        target: Element,
        frame: Element,
        group: Element,
        wrap: dict[str, str],
        height: int | None,
    ) -> None:
        """The pictures and shapes in a Word group, those of the groups in it
        among them, as the parts of one group."""
        self.groups += 1
        extent = frame.find(f"{_WP}extent")
        size = [
            _int(extent.get(side)) if extent is not None else 0 for side in ("cx", "cy")
        ]
        for part, box, turn in _docx_parts(group, (0, 0, *size)):
            x, y = (_editor_px(at / _EMU_PER_TWIP) for at in box[:2])
            own = _part_wrap(wrap, f"g{self.groups}", x, y)
            sides = [round(side) for side in box[2:]]
            if part.tag == f"{_WPS}wsp":
                self.shape(target, part, sides, own, height, turn)
                continue
            blip = part.find(f".//{_A}blip")
            name = (
                self.images.get(blip.get(f"{_R}embed") or "")
                if blip is not None
                else ""
            )
            if name:
                named = part.find(f"{_PIC}nvPicPr/{_PIC}cNvPr")
                alt = (named.get("descr") or "") if named is not None else ""
                self.picture(target, name, alt, sides, own | _turned(*turn), height)

    def shape(
        self,
        target: Element,
        shape: Element,
        size: list[int],
        wrap: dict[str, str],
        height: int | None,
        turn: tuple[float, str] | None = None,
    ) -> None:
        """A Word shape, turned as `_docx_turn` says of it or as its group has
        it with ``turn``, its words to go in it, or after its paragraph where a
        shape's text cannot hold them; one with no words is left out where it
        shows nothing."""
        content = next(iter(_text_boxes(shape)), None)
        drawn = self.drawn_shape(shape, content, size, wrap, turn)
        if drawn is not None:
            target.append(drawn)
            if height is not None:
                self.layers.append((height, drawn))
        if content is not None:
            self.boxes.append((drawn, content))

    def drawn_shape(
        self,
        shape: Element,
        content: Element | None,
        size: list[int],
        wrap: dict[str, str],
        turn: tuple[float, str] | None,
    ) -> Element | None:
        """A Word shape as the editor's, for its ``content`` to go in; ``None``
        where a shape's text cannot hold that, in a header, whose words are its
        line's, and for one with nothing to show."""
        if self.aside:
            return None
        content = Element(f"{_W}txbxContent") if content is None else content
        if any(each.tag in _DOCX_UNSHAPED for each in content.iter()):
            return None
        for paragraph in content.iter(f"{_W}p"):
            layout = paragraph.find(f"{_W}pPr")
            named = _val(layout.find(f"{_W}pStyle")) if layout is not None else ""
            styles = list(self.chain(named or self.default_paragraph))
            if self.list_level(layout, styles) is not None:
                return None
        look = shape.find(f"{_WPS}spPr")
        look = Element(f"{_WPS}spPr") if look is None else look
        geometry = look.find(f"{_A}prstGeom")
        preset = "rect" if geometry is None else geometry.get("prst") or "rect"
        if len(content) and ("onnector" in preset or preset.startswith("line")):
            # A line has no inside.
            return None
        guides = look.iterfind(f"{_A}prstGeom/{_A}avLst/{_A}gd")
        line = look.find(f"{_A}ln")
        weight = line.get("w") if line is not None else None
        rotation, flips = turn or _docx_turn(look.find(f"{_A}xfrm"))
        fill = self.paint(look, shape.find(f"{_WPS}style/{_A}fillRef"))
        outline = self.paint(line, shape.find(f"{_WPS}style/{_A}lnRef"))
        if not len(content) and not fill and not outline:
            return None
        return _shape(
            preset,
            size[0] / _EMU_PER_TWIP,
            size[1] / _EMU_PER_TWIP,
            fill=fill,
            outline=outline,
            # Three quarters of a point where it gives none.
            weight=_int(weight or "9525") / _EMU_PER_TWIP,
            rotation=rotation,
            form="; ".join(
                f"{guide.get('name')}: {(guide.get('fmla') or '').removeprefix('val ')}"
                for guide in guides
            ),
            flips=flips,
            wrap=wrap,
        )

    def paint(self, look: Element | None, style: Element | None) -> str:
        """What a shape is filled with, or its outline drawn in, as hex: the
        color ``look`` gives, a gradient's first, or its ``style``'s; empty
        for none."""
        if look is not None:
            for path in ("solidFill", f"gradFill/{_A}gsLst/{_A}gs"):
                if (given := look.find(f"{_A}{path}")) is not None:
                    return self.drawn_color(given)
            if any(
                look.find(f"{_A}{kind}") is not None
                for kind in ("noFill", "gradFill", "pattFill", "blipFill")
            ):
                return ""
        if style is None or style.get("idx") in (None, "0"):
            return ""
        return self.drawn_color(style)

    def drawn_color(self, holder: Element) -> str:
        """:meth:`color`, as a theme color where it is one."""
        drawn = self.color(holder)
        color = next(iter(holder), None)
        if color is None or color.tag != f"{_A}schemeClr" or not drawn:
            return drawn
        changes = {
            change.tag.removeprefix(_A): _int(change.get("val")) / 100_000
            for change in color
        }
        lighter = changes.pop("lumOff", 0.0)
        left = changes.pop("lumMod", 1.0)
        # Seen through is how solid its fill is, not its color.
        if changes.keys() - {"alpha"} or (lighter and abs(lighter + left - 1) > 0.01):
            return drawn
        name = color.get("val") or ""
        return self.themed(_DOCX_SCHEME.get(name, name), lighter or left - 1, drawn)

    def color(self, holder: Element) -> str:
        """The color in a drawing's or a theme's element, as hex; empty for
        one this cannot tell."""
        color = next(iter(holder), None)
        if color is None:
            return ""
        raw = color.get("lastClr") or color.get("val") or ""
        if color.tag == f"{_A}schemeClr":
            raw = self.theme.get(_DOCX_SCHEME.get(raw, raw), "")
        elif color.tag == f"{_A}prstClr":
            raw = _DOCX_COLOR_NAMES.get(raw, "")
        if not (own := _css_hex(f"#{raw}")):
            return ""
        parts = (int(own[i : i + 2], 16) / 255 for i in (1, 3, 5))
        hue, light, saturation = colorsys.rgb_to_hls(*parts)
        # Made lighter or darker, in thousandths of a percent.
        for change in color:
            share = _int(change.get("val")) / 100_000
            if change.tag == f"{_A}lumMod":
                light *= share
            elif change.tag == f"{_A}lumOff":
                light += share
        drawn = colorsys.hls_to_rgb(hue, min(light, 1), saturation)
        return "#" + "".join(f"{round(part * 255):02x}" for part in drawn)


def _docx_box(place: Element | None, prefix: str = "") -> tuple[float, ...]:
    """A drawing's corner and size within its group, or with ``ch``, those its
    own parts are placed within."""
    names = (("off", "x"), ("off", "y"), ("ext", "cx"), ("ext", "cy"))
    box = []
    for name, side in names:
        named = f"{prefix}{name[0].upper()}{name[1:]}" if prefix else name
        found = place.find(f"{_A}{named}") if place is not None else None
        raw = (found.get(side) or "") if found is not None else ""
        box.append(_int(raw.removeprefix("-")) * (-1 if raw.startswith("-") else 1))
    return tuple(box)


def _docx_turn(place: Element | None) -> tuple[float, str]:
    """How far a drawing is turned, in degrees clockwise, and which ways it is
    flipped before that, of ``hv``."""
    if place is None:
        return 0, ""
    raw = place.get("rot") or ""
    degrees = _int(raw.removeprefix("-")) / 60_000 * (-1 if raw.startswith("-") else 1)
    flips = (way for way in "hv" if place.get(f"flip{way.upper()}") in ("1", "true"))
    return degrees % 360, "".join(flips)


def _docx_parts(
    group: Element, box: tuple[float, ...]
) -> Iterator[tuple[Element, tuple[float, ...], tuple[float, str]]]:
    """The pictures and shapes in a Word group drawn in ``box``, its left, top,
    width and height, and in the groups in it, each with a box and a turn
    (`_docx_turn`) of its own, the group's in them."""
    place = group.find(f"{_WPG}grpSpPr/{_A}xfrm")
    inner = _docx_box(place, "ch")
    across, down = (box[side] / inner[side] if inner[side] else 1.0 for side in (2, 3))
    turn, mirrored = _docx_turn(place)
    sin, cos = math.sin(math.radians(turn)), math.cos(math.radians(turn))
    for part in group:
        nested = part.tag == f"{_WPG}grpSp"
        if not nested and part.tag not in (f"{_WPS}wsp", f"{_PIC}pic"):
            continue
        look = part.find(
            f"{_WPG}grpSpPr" if nested else f"{part.tag.split('}')[0]}}}spPr"
        )
        placed = look.find(f"{_A}xfrm") if look is not None else None
        left, top, width, height = _docx_box(placed)
        own = (
            box[0] + (left - inner[0]) * across,
            box[1] + (top - inner[1]) * down,
            width * across,
            height * down,
        )
        inside = _docx_parts(part, own) if nested else [(part, own, _docx_turn(placed))]
        for each, (x, y, wide, high), (degrees, flips) in inside:
            # From the group's middle to the part's, flipped and then turned.
            dx = x + wide / 2 - box[0] - box[2] / 2
            dy = y + high / 2 - box[1] - box[3] / 2
            for way in mirrored:
                dx, dy = (-dx, dy) if way == "h" else (dx, -dy)
                degrees = -degrees
            middle = (
                box[0] + box[2] / 2 + dx * cos - dy * sin,
                box[1] + box[3] / 2 + dx * sin + dy * cos,
            )
            at = (middle[0] - wide / 2, middle[1] - high / 2, wide, high)
            both = "".join(way for way in "hv" if (way in flips) != (way in mirrored))
            yield each, at, ((degrees + turn) % 360, both)


def _drawn(element: Element) -> Iterator[Element]:
    """All a drawing holds but what is inside its text boxes, and what stands
    in for it in an app that cannot draw it."""
    for child in element:
        if child.tag != f"{_MC}Fallback":
            yield child
            if child.tag != f"{_W}txbxContent":
                yield from _drawn(child)


def _text_boxes(element: Element) -> list[Element]:
    """The contents of a drawing's text boxes that hold something."""
    return [
        each
        for each in _drawn(element)
        if each.tag == f"{_W}txbxContent"
        and (
            _text_of(each) or any(inner.tag in _DOCX_UNSHAPED for inner in each.iter())
        )
    ]


def _docx_text_css(
    properties: Element, text_color: Callable[[Element], str]
) -> dict[str, str]:
    """The color, highlight, font and size a run's properties set, each empty
    where they put it back to the document's own. A font its theme names is
    the document's own; a shade behind the text is a highlight."""
    css: dict[str, str] = {}
    color = properties.find(f"{_W}color")
    if color is not None and _val(color):
        css["color"] = text_color(color)
    shade = properties.find(f"{_W}shd")
    if shade is not None:
        fill = shade.get(f"{_W}fill") or "auto"
        css["background-color"] = "" if fill == "auto" else f"#{fill.lower()}"
    if highlight := _val(properties.find(f"{_W}highlight")):
        css["background-color"] = _DOCX_HIGHLIGHTS.get(highlight, "")
    fonts = properties.find(f"{_W}rFonts")
    if fonts is not None:
        if fonts.get(f"{_W}asciiTheme") or fonts.get(f"{_W}hAnsiTheme"):
            css["font-family"] = ""
        elif font := fonts.get(f"{_W}ascii") or fonts.get(f"{_W}hAnsi"):
            css["font-family"] = font
    # In half points.
    if size := _int(_val(properties.find(f"{_W}sz"))):
        css["font-size"] = f"{_editor_px(size * 10):g}px"
    return css


def _docx_level(level: Element, bullets: dict[str, str]) -> _Level:
    """One level of a list, from its definition and the picture ``bullets``."""
    left = _docx_layout(level.find(f"{_W}pPr")).get("left", 0)
    kind = _val(level.find(f"{_W}numFmt"))
    if kind in ("", "bullet", "none"):
        picture = bullets.get(_val(level.find(f"{_W}lvlPicBulletId")), "")
        return _Level(None, left, _marker(_val(level.find(f"{_W}lvlText"))), picture)
    start = list_start(_val(level.find(f"{_W}start")))
    return _Level(start, left, _DOCX_COUNTS.get(kind, ""))


def _docx_wrap(frame: Element) -> dict[str, str]:
    """How text wraps around a picture Word anchors: at the side it is nearer,
    on a line of its own from the text's left edge, each as far from the text
    as Word has it, or behind or in front of the text, from its left edge and
    the top of its paragraph. Nothing for one in line."""
    if frame.tag != f"{_WP}anchor":
        return {}
    extent = frame.find(f"{_WP}extent")
    width = _int(extent.get("cx")) / _EMU_PER_TWIP if extent is not None else 0
    left, side = _docx_offset(frame, "H")
    if side == "right":
        left = _DOCX_TEXT_WIDTH - width
    elif side == "center":
        left = (_DOCX_TEXT_WIDTH - width) / 2
    across = str(round(_editor_px(max(left, 0))))
    wrapping = next(
        (part for part in frame if part.tag.startswith(f"{_WP}wrap")), frame
    )
    distances = {
        f"dist-{side.lower()}": str(
            min(round(_editor_px(_int(given) / _EMU_PER_TWIP)), 400)
        )
        for side in "TRBL"
        if (given := wrapping.get(f"dist{side}") or frame.get(f"dist{side}"))
    }
    if frame.find(f"{_WP}wrapTopAndBottom") is not None:
        return {"wrap": "topAndBottom", "x": across, **distances}
    if any(
        frame.find(f"{_WP}wrap{kind}") is not None
        for kind in ("Square", "Tight", "Through")
    ):
        if side == "center":
            return {}
        nearer = "left" if left + width / 2 <= _DOCX_TEXT_WIDTH / 2 else "right"
        return {"wrap": nearer, **distances}
    if frame.find(f"{_WP}wrapNone") is None:
        return {}
    return {
        "wrap": "behind" if frame.get("behindDoc") in ("1", "true") else "front",
        "x": across,
        "y": str(round(_editor_px(_docx_offset(frame, "V")[0]))),
    }


def _docx_offset(frame: Element, axis: str) -> tuple[float, str]:
    """How far an anchored picture is from the text's left edge (``H``) or its
    paragraph's top (``V``), in twips, and the side it is put at instead. A
    height on the page says nothing of its paragraph, so it is none."""
    position = frame.find(f"{_WP}position{axis}")
    if position is None:
        return 0, ""
    side = (position.findtext(f"{_WP}align") or "").strip()
    raw = (position.findtext(f"{_WP}posOffset") or "").strip()
    offset = _int(raw.removeprefix("-")) / _EMU_PER_TWIP
    offset = -offset if raw.startswith("-") else offset
    given = position.get("relativeFrom")
    if axis == "V":
        return (offset if given in ("paragraph", "line") else 0), side
    return offset - (_DOCX_MARGIN if given == "page" else 0), side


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


def _docx_cell_css(
    properties: Element | None,
    bare: set[str],
    word_color: Callable[[Element, str, str], str],
) -> dict[str, str]:
    """A Word cell's own shading, vertical alignment and borders as CSS, with
    no line on a side in ``bare`` it gives none. A line its table or its
    table's style gives every cell is not read: the page's own shows there."""
    if properties is None:
        properties = Element(f"{_W}tcPr")
    css: dict[str, str] = {}
    shading = properties.find(f"{_W}shd")
    fill = (shading.get(f"{_W}fill") if shading is not None else None) or "auto"
    if shading is not None and fill != "auto":
        css["background-color"] = word_color(shading, "themeFill", f"#{fill.lower()}")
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
                word_color(
                    edge,
                    "theme",
                    "#000000" if color == "auto" else f"#{color.lower()}",
                ),
            )
        )
    return css


def _docx_layout(properties: Element | None) -> dict[str, float]:
    """The left and right indents and the space before and after a
    paragraph's properties set, in twips, and its line spacing, in 240ths of a
    line, or in twips where its ``rule`` says so."""
    if properties is None:
        return {}
    layout: dict[str, float] = {}
    indent = properties.find(f"{_W}ind")
    if indent is not None:
        for side in ("left", "right"):
            for name in _DOCX_SIDES[side]:
                if (raw := indent.get(f"{_W}{name}")) is not None:
                    layout[side] = _int(raw)
    spacing = properties.find(f"{_W}spacing")
    if spacing is not None:
        for key in _SPACE:
            if (raw := spacing.get(f"{_W}{key}")) is not None:
                layout[key] = _int(raw)
        if "line" in layout:
            layout["rule"] = {"exact": _EXACT, "atLeast": _AT_LEAST}.get(
                spacing.get(f"{_W}lineRule") or "", 0
            )
    return layout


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


def _docx_words(paragraph: Element) -> str:
    """A paragraph's words alone."""
    breaks = {f"{_W}tab": "\t", f"{_W}br": "\n", f"{_W}noBreakHyphen": "-"}
    return "".join(
        (each.text or "") if each.tag == f"{_W}t" else breaks.get(each.tag, "")
        for run in paragraph.iter(f"{_W}r")
        for each in run
    )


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
_DC = "{http://purl.org/dc/elements/1.1/}"
_LOEXT = "{urn:org:documentfoundation:names:experimental:office:xmlns:loext:1.0}"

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
#: Its ways to count, as CSS names them, and the styles it gives a link,
#: whose look here is the page's.
_ODT_COUNTS = {
    "1": "decimal",
    "a": "lower-alpha",
    "A": "upper-alpha",
    "i": "lower-roman",
    "I": "upper-roman",
}
_ODT_LINKS = frozenset({"Internet_20_link", "Visited_20_Internet_20_Link"})
#: The most columns whose widths are read.
_ODT_MAX_COLUMNS = 1000
#: Several drawings placed by each other.
_ODT_GROUP = f"{_DRAW}g"
#: What a shape's text cannot hold.
_ODT_UNSHAPED = {
    f"{_TABLE}table",
    f"{_TEXT}list",
    f"{_TEXT}note",
    f"{_TEXT}a",
    f"{_DRAW}a",
    f"{_DRAW}frame",
    f"{_DRAW}custom-shape",
    _ODT_GROUP,
}
#: The shapes text can be in: a picture's or a text box's frame, and one drawn.
_ODT_FRAMES = (f"{_DRAW}frame", f"{_DRAW}custom-shape")
#: What turns and places a frame: ``rotate``, in radians counterclockwise about
#: the text's corner, and ``translate``.
_ODT_MOVE = re.compile(
    r"(rotate)\s*\(\s*(-?[\d.]+)|"
    r"translate\s*\(\s*(-?)([\d.]+[a-z]+)[\s,]+(-?)([\d.]+[a-z]+)"
)
#: OpenDocument's names for the shapes that go by others here.
_ODT_PRESETS = {
    "round-rectangle": "roundRect",
    "ellipse": "ellipse",
    "diamond": "diamond",
    "hexagon": "hexagon",
}
#: Inline content that isn't the text: tracked-change marks.
_ODT_SKIPPED_INLINE = frozenset(
    {f"{_TEXT}change", f"{_TEXT}change-start", f"{_TEXT}change-end"}
)


@dataclass
class _OdtStyle:
    parent: str = ""
    look: Look = field(default_factory=dict)
    #: ``text:level`` → that level, for a list style.
    levels: dict[int, _Level] = field(default_factory=dict)
    #: The ``text-align`` its paragraphs take.
    align: str = ""
    #: The indents and spacing it sets, as a Word paragraph's
    #: (:func:`_docx_layout`), whether its paragraphs start a page, and whether
    #: they go without space between them.
    layout: dict[str, float] = field(default_factory=dict)
    breaks: bool | None = None
    close: bool | None = None
    #: A column's width in twips, and whether a table fills the text's width.
    width: float = 0
    fills: bool = False
    #: How a frame sits in the text, its fill and its border, as OpenDocument
    #: writes them.
    frame: dict[str, str] = field(default_factory=dict)
    #: A table cell style's look, as CSS.
    cell: dict[str, str] = field(default_factory=dict)


class _Odt:
    def __init__(self, package: zipfile.ZipFile) -> None:
        self.package = package
        self.pictures: list[str] = []
        self.styles: dict[str, _OdtStyle] = {}
        #: What every paragraph starts from.
        self.default = _OdtStyle()
        #: The fonts it names, by the names its styles use.
        self.faces: dict[str, str] = {}
        self.neighbours = _Neighbours()
        self.page: dict[str, Any] = {}
        #: Each page layout's properties, by name.
        self.layouts: dict[str, dict[str, Any]] = {}
        self.body = _Container(Element("div"))
        self.comments = _Comments()
        #: The comments on words, which are the ones the file says the end of.
        self.ended: set[str] = set()
        #: How many separate lists the body has started.
        self.lists = 0
        self.counts = _Counts()
        #: How much more the tables may add, counted as rows and cells are
        #: written, so a repeat is refused before its copies are made.
        self.table_room = MAX_TABLE_BYTES
        #: The text boxes in the paragraph being read, each with the shape its
        #: words go in, or none where they go after the paragraph.
        self.boxes: list[tuple[Element | None, Element]] = []
        #: What is behind or in front of the text, as :func:`_stack` takes it.
        self.layers: list[tuple[int, Element]] = []
        #: How many groups of drawings it has.
        self.groups = 0
        #: Whether what is being read goes in a shape, and whether it is a
        #: footnote's, which holds none.
        self.boxed = False
        self.aside = False

    def read(self) -> Element:
        handle = _part(self.package, "styles.xml")
        if handle is not None:
            with handle:
                for element in _elements(handle):
                    if element.tag in (
                        f"{_OFFICE}font-face-decls",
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
            for _, element in iterparse(handle, events=("end",)):
                if element.tag == f"{_OFFICE}annotation-end":
                    self.ended.add(element.get(f"{_OFFICE}name") or "")
                element.clear()
        with self.package.open("content.xml") as handle:
            for element in _elements(handle, f"{_OFFICE}text"):
                if element.tag in (
                    f"{_OFFICE}font-face-decls",
                    f"{_OFFICE}automatic-styles",
                ):
                    self.read_styles(element)
                else:
                    self.block(self.body, element, 0)
        _stack(self.layers)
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
            if element.tag == f"{_STYLE}font-face":
                self.faces[name] = element.get(f"{_SVG}font-family") or ""
            elif element.tag == f"{_STYLE}page-layout":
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
                self.styles[name] = self.read_style(element)
            elif (
                element.tag == f"{_STYLE}default-style"
                and element.get(f"{_STYLE}family") == "paragraph"
            ):
                self.default = self.read_style(element)
                # The app's own font, which nobody picked.
                self.default.look.pop("font-family", None)
            elif element.tag == f"{_TEXT}list-style":
                levels: dict[int, _Level] = {}
                for level_style in element:
                    level = level_style.get(f"{_TEXT}level") or ""
                    if level.isdigit():
                        counts = level_style.get(f"{_STYLE}num-format")
                        bullet = level_style.get(f"{_TEXT}bullet-char") or ""
                        shown = level_style.get(f"{_XLINK}href") or ""
                        levels[int(level)] = (
                            _Level(
                                list_start(level_style.get(f"{_TEXT}start-value")),
                                marker=_ODT_COUNTS.get(counts, ""),
                            )
                            if level_style.tag == f"{_TEXT}list-level-style-number"
                            and counts
                            else _Level(
                                marker=_marker(bullet), picture=shown.lstrip("./")
                            )
                        )
                self.styles[name] = _OdtStyle(levels=levels)

    def read_style(self, element: Element) -> _OdtStyle:
        style = _OdtStyle(parent=element.get(f"{_STYLE}parent-style-name") or "")
        text = element.find(f"{_STYLE}text-properties")
        if text is not None:
            style.look = {**_odt_formats(text), **_odt_text_css(text, self.faces)}
        paragraph = element.find(f"{_STYLE}paragraph-properties")
        if paragraph is not None:
            raw = paragraph.get(f"{_FO}text-align") or ""
            style.align = _ODT_ALIGN.get(raw, "")
            style.layout = _odt_layout(paragraph)
            if starts := paragraph.get(f"{_FO}break-before"):
                style.breaks = starts == "page"
            if close := paragraph.get(f"{_STYLE}contextual-spacing"):
                style.close = close == "true"
        cell = element.find(f"{_STYLE}table-cell-properties")
        if cell is not None:
            style.cell = _odt_cell_css(cell)
        column = element.find(f"{_STYLE}table-column-properties")
        if column is not None:
            style.width = _twips(column.get(f"{_STYLE}column-width"))
        table = element.find(f"{_STYLE}table-properties")
        if table is not None:
            style.fills = table.get(f"{_TABLE}align") == "margins"
        frame = element.find(f"{_STYLE}graphic-properties")
        if frame is not None:
            style.frame = {
                key: raw
                for space, key in (
                    (_STYLE, "wrap"),
                    (_STYLE, "run-through"),
                    (_STYLE, "horizontal-pos"),
                    (_FO, "background-color"),
                    (_FO, "border"),
                    (_DRAW, "fill"),
                    (_DRAW, "fill-color"),
                    (_DRAW, "stroke"),
                    (_SVG, "stroke-color"),
                    (_SVG, "stroke-width"),
                )
                if (raw := frame.get(f"{space}{key}"))
            }
        return style

    def chain(self, name: str) -> Iterator[tuple[str, _OdtStyle]]:
        seen: set[str] = set()
        while name and name not in seen and name in self.styles:
            seen.add(name)
            style = self.styles[name]
            yield name, style
            name = style.parent

    def look(self, name: str, base: Look) -> Look:
        """What text in style ``name`` looks like, inside text that looks
        like ``base``."""
        on = dict(base)
        for each, style in reversed(list(self.chain(name))):
            if each not in _ODT_LINKS:
                on |= style.look
        return on

    def laid_out(
        self, container: _Container, target: Element, element: Element
    ) -> None:
        """``target``, just put in ``container``, aligned, indented, spaced and
        starting a page as the paragraph ``element``'s style says. A list
        item's first paragraph is the item."""
        name = element.get(f"{_TEXT}style-name") or ""
        styles = [style for _, style in self.chain(name)]
        layout: dict[str, float] = {}
        for style in styles:
            layout = style.layout | layout
        layout = _spaced(self.default.layout | layout, boxed=self.boxed)
        styled = target
        if container.element.tag == "li":
            # The list indents its items.
            layout = {k: v for k, v in layout.items() if k in _SPACE}
            if len(container.element) == 1:
                styled = container.element
        css = _line_css(
            next(
                (style.align for style in styles if style.align),
                "left" if self.boxed else "",
            ),
            layout,
            words=target,
            breaks=next((s.breaks for s in styles if s.breaks is not None), False)
            and container is self.body
            and len(container.element) > 1,
        )
        self.neighbours.write(
            styled,
            _note_css(css) if "data-footnote" in container.element.attrib else css,
            name,
            next((s.close for s in styles if s.close is not None), False),
        )

    # -- blocks ---------------------------------------------------------------

    def block(self, container: _Container, element: Element, depth: int) -> None:
        tag = element.tag
        if tag == f"{_TEXT}h" and not self.boxed:
            outline = element.get(f"{_TEXT}outline-level") or "1"
            target = container.block(
                _heading_tag(int(outline) if outline.isdigit() else 1)
            )
            marks = [
                mark.get(f"{_TEXT}name") or ""
                for tag in ("bookmark", "bookmark-start")
                for mark in element.iter(f"{_TEXT}{tag}")
            ]
            if marks:
                target.set("id", " ".join(marks))
            style = element.get(f"{_TEXT}style-name") or ""
            look = _text_look(self.look(style, self.default.look), "heading")
            self.inline(target, element, look)
            self.laid_out(container, target, element)
        elif tag in (f"{_TEXT}p", f"{_TEXT}h"):
            style = element.get(f"{_TEXT}style-name") or ""
            target = container.block("p")
            named = next(
                (
                    each.lower()
                    for each, _ in self.chain(style)
                    if each in ("Title", "Subtitle")
                ),
                "",
            )
            if self.boxed:
                named = _SHAPED
            elif named:
                target.set("data-style", named)
            kind = named or (
                _NOTE if "data-footnote" in container.element.attrib else ""
            )
            look = _text_look(self.look(style, self.default.look), kind)
            self.inline(target, element, look)
            self.laid_out(container, target, element)
        elif tag == f"{_TEXT}list":
            if element.get(f"{_TEXT}continue-numbering") != "true" and not (
                element.get(f"{_TEXT}continue-list")
            ):
                self.lists += 1
            self.read_list(container, element, 0, None, self.lists, depth)
        elif tag == f"{_TABLE}table":
            self.table(container, element, depth + 1)
        elif tag in _ODT_FRAMES or tag == _ODT_GROUP:
            line = container.block("p")
            self.frame(line, element)
            if self.boxes and not len(line):
                # Its words are all there is of it.
                container.element.remove(line)
        elif tag == f"{_TEXT}section":
            for child in element:
                self.block(container, child, depth)
        boxes, self.boxes = self.boxes, []
        for shape, content in boxes:
            last, self.neighbours.last = self.neighbours.last, None
            self.boxed = shape is not None
            into = container if shape is None else _Container(shape)
            with self.comments.apart():
                for child in content:
                    self.block(into, child, depth)
            self.boxed = False
            self.neighbours.last = last
            if shape is not None:
                _make_room(shape)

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
        at = (style.levels.get(level + 1) if style else None) or _Level()
        for item in listed:
            if item.tag not in (f"{_TEXT}list-item", f"{_TEXT}list-header"):
                continue
            # An item can start the count again at a number of its own.
            own = item.get(f"{_TEXT}start-value")
            again = own is not None and at.start is not None
            first = list_start(own) if again else at.start
            entry: _Container | None = None
            for child in item:
                if child.tag == f"{_TEXT}list":
                    self.read_list(container, child, level + 1, style_name, key, depth)
                    continue
                if entry is None:
                    number = self.counts.next(key, level, first, again=again)
                    entry = _Container(
                        container.item(
                            level,
                            number,
                            key,
                            at.marker,
                            again=again,
                            picture=at.picture,
                        )
                    )
                    if at.picture and at.picture not in self.pictures:
                        self.pictures.append(at.picture)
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
        look = self.styles.get(table.get(f"{_TABLE}style-name") or "") or _OdtStyle()
        _columns(out, self.column_widths(table), "window" if look.fills else "")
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
                        self.neighbours.last = None
                        for child in cell:
                            self.block(inner, child, depth)
        self.neighbours.last = None

    def column_widths(self, table: Element) -> list[float]:
        """Each of a table's columns' width in twips, or none for too many."""
        widths: list[float] = []
        for child in table:
            columns = (
                [child]
                if child.tag == f"{_TABLE}table-column"
                else child.findall(f"{_TABLE}table-column")
            )
            for column in columns:
                style = self.styles.get(column.get(f"{_TABLE}style-name") or "")
                times = _int(column.get(f"{_TABLE}number-columns-repeated")) or 1
                if len(widths) + times > _ODT_MAX_COLUMNS:
                    return []
                widths += [style.width if style else 0] * times
        return widths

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

    def comment(self, target: Element, annotation: Element) -> None:
        """A comment, on the words from here to where it ends, if it does."""
        # One without a name is on no words and answers nothing.
        name = annotation.get(f"{_OFFICE}name") or f"#{len(self.comments.of)}"
        lines = []
        with self.comments.apart():
            for paragraph in annotation.iter(f"{_TEXT}p"):
                line = Element("p")
                self.inline(line, paragraph, {})
                for end in line.iter("br"):
                    end.text = "\n"
                lines.append("".join(line.itertext()))
        self.comments.add(
            name,
            "\n\n".join(lines),
            annotation.findtext(f"{_DC}creator") or "",
            _moment(annotation.findtext(f"{_DC}date")),
            answers=annotation.get(f"{_LOEXT}parent-name") or "",
            resolved=annotation.get(f"{_LOEXT}resolved") == "true",
        )
        self.comments.stand(name, target)
        if name in self.ended:
            self.comments.start(name)

    def words(self, target: Element, look: Look, words: str) -> None:
        if words:
            _add_words(target, look | self.comments.look(), words)

    def inline(self, target: Element, element: Element, look: Look) -> None:
        self.words(target, look, element.text or "")
        for child in element:
            tag = child.tag
            if tag in _ODT_SKIPPED_INLINE:
                pass
            elif tag == f"{_OFFICE}annotation":
                self.comment(target, child)
            elif tag == f"{_OFFICE}annotation-end":
                self.comments.end(child.get(f"{_OFFICE}name") or "")
            elif tag == f"{_TEXT}span":
                style = child.get(f"{_TEXT}style-name") or ""
                self.inline(target, child, self.look(style, look))
            elif tag == f"{_TEXT}a":
                # Writer names a heading it links to with this after it.
                href = (child.get(f"{_XLINK}href") or "").removesuffix("|outline")
                self.inline(
                    SubElement(target, "a", href=href) if href else target,
                    child,
                    look,
                )
            elif tag == f"{_TEXT}s":
                self.words(target, {}, " ")
            elif tag == f"{_TEXT}tab":
                self.words(target, {}, "\t")
            elif tag == f"{_TEXT}line-break":
                SubElement(target, "br")
            elif tag == f"{_TEXT}note":
                words = _Container(SubElement(target, "span", {"data-footnote": ""}))
                outer = self.neighbours, self.boxes, self.aside
                self.neighbours, self.boxes, self.aside = _Neighbours(), [], True
                with self.comments.apart():
                    for block in child.iterfind(f"{_TEXT}note-body/*"):
                        self.block(words, block, 0)
                self.neighbours, self.boxes, self.aside = outer
            elif tag in _ODT_FRAMES or tag == _ODT_GROUP:
                self.frame(target, child)
            elif tag == f"{_DRAW}a":
                for frame in child.iter(f"{_DRAW}frame"):
                    self.frame(target, frame)
            else:
                # A field or a bookmark: what it shows, if anything.
                self.inline(target, child, look)
            self.words(target, look, child.tail or "")

    def frame(
        self,
        target: Element,
        frame: Element,
        *,
        group: dict[str, str] | None = None,
        height: int = 0,
    ) -> None:
        """A picture, or a text box, which is a shape. One in a ``group`` that
        is behind or in front of the text is a part of it; one in any other is
        its words alone, as those are placed by each other, which a line cannot
        do. ``height`` is how high its group is among the layers."""
        if frame.tag in (_ODT_GROUP, f"{_DRAW}a"):
            if group is None:
                self.groups += 1
                group = self.wrap(frame)
                group = group | {"group": f"g{self.groups}"} if "y" in group else {}
                height = _int(frame.get(f"{_DRAW}z-index"))
            for child in frame:
                if child.tag.startswith(_DRAW):
                    self.frame(target, child, group=group, height=height)
            return
        if group:
            x, y, _ = self.placed(frame)
            wrap = group | {
                "x": str(max(0, round(_editor_px(x)))),
                "y": str(round(_editor_px(y))),
            }
        else:
            wrap = self.wrap(frame)
            height = _int(frame.get(f"{_DRAW}z-index"))
        image = frame.find(f"{_DRAW}image")
        href = (image.get(f"{_XLINK}href") or "") if image is not None else ""
        if not href or "://" in href or href.startswith("/"):
            box = frame.find(f"{_DRAW}text-box")
            if box is None and frame.tag != f"{_DRAW}frame":
                box = frame
            words = box is not None and (
                "".join(box.itertext()).strip()
                or box.find(f".//{_DRAW}image") is not None
            )
            if box is not None and (words or group):
                shape = None if group == {} else self.shape(frame, box, wrap)
                if shape is not None:
                    target.append(shape)
                    if "y" in wrap:
                        self.layers.append((height, shape))
                if not words:
                    return
                # More than its words come to, for one in a repeated cell.
                self.spend(_CELL_BYTES)
                self.boxes.append((shape, box))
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
        image = _picture(
            target,
            name,
            alt.strip(),
            round(_editor_px(_twips(frame.get(f"{_SVG}width")))),
            round(_editor_px(_twips(frame.get(f"{_SVG}height")))),
            wrap,
        )
        if "y" in wrap:
            self.layers.append((height, image))

    def shape(
        self, frame: Element, box: Element, wrap: dict[str, str]
    ) -> Element | None:
        """The shape a text box's ``frame`` is, for its words to go in, or
        ``None`` where a shape's text cannot hold what is in the ``box``."""
        if self.aside or any(
            each.tag in _ODT_UNSHAPED for each in box.iter() if each is not box
        ):
            return None
        says = self.framed(frame)
        # One drawn says how it is painted, and a frame may say it as CSS does.
        fill = says.get("background-color", "")
        if says.get("fill", "solid") != "solid":
            fill = ""
        elif "fill-color" in says and ("fill" in says or box is frame):
            fill = says["fill-color"]
        border = says.get("border", "").split()
        outline = next((each for each in border if each.startswith("#")), "")
        weight = next((_twips(each) for each in border if _LENGTH.match(each)), 0.0)
        if box is frame and says.get("stroke") != "none":
            outline = says.get("stroke-color", "#000000")
            weight = _twips(says.get("stroke-width"))
        geometry = frame.find(f"{_DRAW}enhanced-geometry")
        named = geometry.get(f"{_DRAW}type") or "" if geometry is not None else ""
        # Those from a Word file keep its names.
        preset = _ODT_PRESETS.get(named, "rect")
        if named.startswith("ooxml-"):
            preset = named.removeprefix("ooxml-")
        return _shape(
            preset,
            _twips(frame.get(f"{_SVG}width") or box.get(f"{_FO}min-width")),
            _twips(frame.get(f"{_SVG}height") or box.get(f"{_FO}min-height")),
            fill=_css_hex(fill) or "",
            outline=_css_hex(outline) or "",
            weight=weight or 15,
            rotation=self.placed(frame)[2],
            wrap=wrap,
        )

    def framed(self, frame: Element) -> dict[str, str]:
        """What a frame's style says of how it sits and looks."""
        says: dict[str, str] = {}
        for _, style in self.chain(frame.get(f"{_DRAW}style-name") or ""):
            says = style.frame | says
        return says

    def placed(self, frame: Element) -> tuple[float, float, float]:
        """Where a frame's corner is before it is turned, in twips, and how far
        it is turned about its middle, in degrees clockwise."""
        x, y = (_twips(frame.get(f"{_SVG}{axis}")) for axis in "xy")
        half = [_twips(frame.get(f"{_SVG}{side}")) / 2 for side in ("width", "height")]
        across, down, turned = x + half[0], y + half[1], 0.0
        moves = _ODT_MOVE.findall(frame.get(f"{_DRAW}transform") or "")
        for rotate, radians, left, right_by, up, down_by in moves:
            if rotate:
                angle = float(radians) if radians.count(".") < 2 else 0.0
                cos, sin = math.cos(angle), math.sin(angle)
                across, down = across * cos + down * sin, down * cos - across * sin
                turned -= math.degrees(angle)
            else:
                across += -_twips(right_by) if left else _twips(right_by)
                down += -_twips(down_by) if up else _twips(down_by)
        return across - half[0], down - half[1], round(turned % 360, 2)

    def wrap(self, frame: Element) -> dict[str, str]:
        """How text wraps around a frame, as :func:`_docx_wrap` gives it."""
        says = self.framed(frame)
        # With no anchor given, or as a character, it is in the line.
        if frame.get(f"{_TEXT}anchor-type") in (None, "as-char"):
            return {}
        wrap, side = says.get("wrap"), says.get("horizontal-pos")
        if wrap == "run-through":
            behind = says.get("run-through") == "background"
            x, y, _ = self.placed(frame)
            return {
                "wrap": "behind" if behind else "front",
                "x": str(round(_editor_px(x))),
                "y": str(round(_editor_px(y))),
            }
        # It names the side the text is on.
        if wrap == "left" or (wrap in ("parallel", "dynamic") and side == "right"):
            return {"wrap": "right"}
        if wrap == "right" or (wrap in ("parallel", "dynamic") and side != "center"):
            return {"wrap": "left"}
        return {}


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


def _odt_text_css(properties: Element, faces: dict[str, str]) -> dict[str, str]:
    """The color, highlight, font and size text properties set, each empty
    where they put it back to the document's own."""
    css: dict[str, str] = {}
    if color := properties.get(f"{_FO}color"):
        css["color"] = color
    if properties.get(f"{_STYLE}use-window-font-color") == "true":
        css["color"] = ""
    if fill := properties.get(f"{_FO}background-color"):
        css["background-color"] = "" if fill == "transparent" else fill
    named = properties.get(f"{_STYLE}font-name") or ""
    if font := properties.get(f"{_FO}font-family") or faces.get(named, named):
        css["font-family"] = font.strip("'\"")
    if size := _twips(properties.get(f"{_FO}font-size")):
        css["font-size"] = f"{_editor_px(size):g}px"
    return css


def _odt_layout(properties: Element) -> dict[str, float]:
    """A paragraph's indents and spacing, as :func:`_docx_layout` gives
    them."""
    layout = {
        key: _twips(raw)
        for key, side in (
            ("left", "left"),
            ("right", "right"),
            ("before", "top"),
            ("after", "bottom"),
        )
        if (raw := properties.get(f"{_FO}margin-{side}"))
    }
    line = properties.get(f"{_FO}line-height") or ""
    if line.endswith("%") and line[:-1].isdigit():
        layout |= {"line": int(line[:-1]) * 2.4, "rule": 0}
    elif height := _twips(line):
        layout |= {"line": height, "rule": _EXACT}
    elif height := _twips(properties.get(f"{_STYLE}line-height-at-least")):
        layout |= {"line": height, "rule": _AT_LEAST}
    return layout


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
#: The font its templates' body text is in, by the version, or none.
_PAGES_FONTS = (None, "", "Helvetica", "Helvetica Neue")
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


def _pages_look(says: dict[str, Any]) -> Look:
    """What ``pages_worker`` says of a run. Pages has no text without a font
    and a color: its templates' own are the document's."""
    look: Look = {
        tag: on for key, tag in _PAGES_FORMATS.items() if (on := says.get(key))
    }
    if (font := says.get("font")) not in _PAGES_FONTS:
        look["font-family"] = font
    if size := says.get("size"):
        look["font-size"] = f"{_editor_px(size * 20):g}px"
    if (color := says.get("color")) != "#000000":
        look["color"] = color or ""
    look["background-color"] = says.get("fill") or ""
    return look


#: What a Pages file counts its times from.
_APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=UTC)
#: Where in a header or footer its words are, left to right.
_PAGES_PLACES = ("left", "center", "right")


class _Pages:
    def __init__(self, package: zipfile.ZipFile, data: bytes) -> None:
        self.package = package
        self.data = data
        self.pictures: list[str] = []
        #: How many groups of drawings it has.
        self.groups = 0
        self.page: dict[str, Any] = {}
        self.body = _Container(Element("div"))
        #: Its headers and footers, as :class:`ReadDocument` has them.
        self.headers: list[tuple[str, str, Element]] = []
        self.comments = _Comments()
        #: Each footnote's blocks, until the text gets to its number.
        self.notes: dict[int, list[dict[str, Any]]] = {}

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
        text: list[dict[str, Any]] = []
        parts: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = {}
        for block in read["blocks"]:
            if "note" in block:
                self.notes[block["note"]] = block["blocks"]
            elif "comment" in block:
                name = block["comment"]
                for index, (body, author, at) in enumerate(block["said"]):
                    self.comments.add(
                        f"{name} {index}" if index else name,
                        body,
                        author or "",
                        _APPLE_EPOCH + timedelta(seconds=at) if at else None,
                        answers=name if index else "",
                    )
            elif "part" in block:
                places = parts.setdefault((block["part"], block["pages"]), {})
                places[block["place"]] = block["blocks"]
            elif "page" in block:
                self.page = block["page"]
            else:
                text.append(block)
        self.blocks(self.body, text)
        for (part, pages), places in parts.items():
            self.headers.append((part, pages, self.header(places)))
        return self.body.element

    def blocks(self, container: _Container, blocks: list[dict[str, Any]]) -> None:
        for block in blocks:
            if "rows" in block:
                self.table(container, block["rows"], block.get("widths", []))
            elif "picture" in block:
                self.picture(container.block("p"), block["picture"])
            elif "shape" in block:
                self.shape(container, block["shape"], block["blocks"])
            elif "group" in block:
                self.group(container, block["blocks"])
            else:
                self.paragraph(container, block)

    def header(self, places: dict[str, list[dict[str, Any]]]) -> Element:
        """A header's words, aligned where they are, or in a table without
        lines with a cell for each place (:meth:`_Docx.at_stops`)."""
        root = Element("div")
        said = [place for place in _PAGES_PLACES if place in places]
        into = {place: root for place in said}
        if len(said) > 1:
            table = SubElement(root, "table", {"data-auto-fit": "window"})
            row = SubElement(table, "tr")
            for place in _PAGES_PLACES:
                if place in said or place != "center":
                    bare = {f"border-{side}": "none" for side in _DOCX_SIDES}
                    into[place] = _styled(SubElement(row, "td"), bare)
        for place, holder in into.items():
            self.blocks(_Container(holder), places.get(place, []))
            for line in holder.findall("p") if place != "left" else ():
                _styled(line, {"text-align": place})
        return root

    def group(self, container: _Container, parts: list[dict[str, Any]]) -> None:
        """The parts of a group, the last over the others, in front of the text
        in a line of their own that leaves them room; in a header, one after
        another. A part a shape or a picture cannot be goes after them."""
        if container is not self.body:
            for part in parts:
                self.blocks(container, part["blocks"])
            return
        self.groups += 1
        line = container.block("p")
        after: list[dict[str, Any]] = []
        for part in parts:
            x, y, width, height = (_editor_px(at * 20) for at in part["at"])
            wrap = _part_wrap(
                {"wrap": "front", "x": "0", "y": "0"}, f"g{self.groups}", x, y
            )
            for block in part["blocks"]:
                shape = None
                if "picture" in block:
                    self.picture(line, block["picture"], width, height, wrap)
                    continue
                if "shape" in block:
                    shape = self.boxed(block["shape"], block["blocks"], wrap)
                if shape is None:
                    after.append(block)
                elif (
                    block["blocks"]
                    or shape.get("data-fill")
                    or shape.get("data-outline")
                ):
                    line.append(shape)
        if not len(line):
            container.element.remove(line)
        else:
            foot = max(
                _editor_px((part["at"][1] + part["at"][3]) * 20) for part in parts
            )
            _styled(line, {"margin-bottom": f"{min(max(foot, 0), 400):.0f}px"})
        self.blocks(container, after)

    def shape(
        self, container: _Container, box: dict[str, Any], held: list[dict[str, Any]]
    ) -> None:
        """A text box: a shape, or the text where a shape's cannot hold what is
        in it, and in a header."""
        shape = self.boxed(box, held) if container is self.body and held else None
        if shape is None:
            self.blocks(container, held)
        else:
            container.block("p").append(shape)

    def boxed(
        self,
        box: dict[str, Any],
        held: list[dict[str, Any]],
        wrap: dict[str, str] | None = None,
    ) -> Element | None:
        """The shape a text box is, with what is ``held`` in it, or ``None``
        where a shape's text cannot hold that."""
        if not all(
            "runs" in block
            and not block["list"]
            and all(isinstance(run, list) and not run[2] for run in block["runs"])
            for block in held
        ):
            return None
        shape = _shape(
            box["preset"],
            max(box["width"], 0) * 20,
            max(box["height"], 0) * 20,
            fill=box.get("fill", ""),
            outline=box.get("outline", ""),
            weight=box.get("weight", 0) * 20,
            rotation=round(-box["angle"] % 360, 2),
            wrap=wrap,
        )
        self.blocks(_Container(shape), held)
        if held:
            _make_room(shape)
        return shape

    def paragraph(self, container: _Container, block: dict[str, Any]) -> None:
        heading = block["heading"]
        kind = "heading" if heading else ""
        if container.element.tag == "ac:shape":
            kind = _SHAPED
        elif "data-footnote" in container.element.attrib:
            kind = _NOTE
        if block["list"]:
            depth, ordered = block["list"]
            item = container.item(depth, 1 if ordered else None, None)
            target, kind = SubElement(item, "p"), kind if kind == _NOTE else ""
        else:
            tag = _heading_tag(heading) if kind == "heading" else "p"
            target = container.block(tag)
        for run in block["runs"]:
            if isinstance(run, list):
                text, says, link = run
                look = _text_look(_pages_look(says or {}), kind)
                look |= self.comments.look((says or {}).get("comments", ()))
                into = SubElement(target, "a", href=link) if link else target
                self.text(into, text, look)
            elif "field" in run:
                look = _text_look(_pages_look(run["look"] or {}), kind)
                field = {"data-field": run["field"]}
                SubElement(_formatted(target, look), "span", field)
            else:
                words = SubElement(target, "span", {"data-footnote": ""})
                self.blocks(_Container(words), self.notes.pop(run["note"], []))
        if kind == _SHAPED:
            layout = _spaced({}, boxed=True)
            _styled(target, _line_css("left", layout, words=target, breaks=False))

    def text(self, target: Element, text: str, look: Look | None = None) -> None:
        for index, line in enumerate(_PAGES_LINE.split(text)):
            if index:
                SubElement(target, "br")
            _add_words(target, look or {}, _PAGES_MARKS.sub("", line))

    def table(
        self, container: _Container, rows: list[list[list[Any]]], widths: list[float]
    ) -> None:
        out = container.block("table")
        _columns(out, [width * 20 for width in widths], "")
        for row in rows:
            tr = SubElement(out, "tr")
            for held, header, down, across, *looks in row:
                cell = SubElement(tr, "th" if header else "td")
                if down > 1:
                    cell.set("rowspan", str(down))
                if across > 1:
                    cell.set("colspan", str(across))
                if isinstance(held, str):
                    self.text(SubElement(cell, "p"), held)
                    continue
                (look,) = looks
                css = {
                    "background-color": look.get("fill"),
                    "vertical-align": look.get("valign"),
                }
                # White is what Pages fills a cell with that nobody filled.
                _styled(cell, {k: v for k, v in css.items() if v and v != "#ffffff"})
                self.blocks(_Container(cell), held)
                if look["side"] not in ("", "left"):
                    for line in cell.findall("p"):
                        _styled(line, {"text-align": look["side"]})
                if not len(cell):
                    SubElement(cell, "p")

    def picture(
        self,
        target: Element,
        name: str,
        width: float = 0,
        height: float = 0,
        wrap: dict[str, str] | None = None,
    ) -> None:
        # Pages writes UTF-8 names without the flag that says so, which
        # zipfile then reads as code page 437.
        for member in (name, name.encode().decode("cp437")):
            if member in self.package.NameToInfo:
                if member not in self.pictures:
                    self.pictures.append(member)
                _picture(target, member, "", round(width), round(height), wrap)
                return
