"""Lexical editor-state conversion for document exports (md / pdf / docx).

One tree walk (``blocks_from_editor_state``) turns the serialized editor
state into a JSON-safe intermediate — a flat list of typed blocks with
inline "runs" — that all three renderers consume: the Markdown emitter
(zipped with an ``assets/`` folder when images are referenced), the DOCX
emitter (python-docx, images embedded), and the ``document`` Typst template
(images staged into the compile root by the backend).

Degradation contract: any unknown node with ``text`` renders as text (this
covers mentions, references, hashtags, emojis, keywords — all TextNode
subclasses); unknown containers recurse into their children; embeds
(YouTube/Tweet) degrade to a link; a reference embed (``![[ ]]``) to a note
callout holding its name, and an open one of a task filter the tasks it was
read with under it; a widget to the picture of it the exporting person
took, the width of the text, or its title; anything else is dropped silently. A new editor node can
never break an export, it just exports as its text.

Images: only same-guild uploads (``/uploads/{community_id}/…``) are collected as
assets and embedded — an external URL is never fetched; it renders as a plain
link instead.

Theme: a document is drawn in its theme, which the render data carries as
``theme`` (``app.schemas.tenant.brand.Theme``). The walk resolves what text
and table cells keep by role — a theme color, a theme font, a cell style — to
the theme's hex and font names, and the Word and PDF renderers style the
document's title, subtitle and headings from it.
"""

from __future__ import annotations

import html
import io
import itertools
import json
import math
import re
import zipfile
from collections.abc import Callable, Iterator
from copy import deepcopy
from dataclasses import asdict
from typing import Any, cast

from app.core.palette import PRESET_HEX
from app.core.table_styles import (
    TABLE_STYLES_BY_NAME,
    TableShape,
    TableStyleSpec,
    over_table,
    table_cell_look,
)
from app.schemas.color import (
    THEME_COLORS,
    THEME_PREFIX,
    hex_on_white,
    theme_hex,
    white_reads_on,
)
from app.schemas.tenant.brand import Theme
from app.services import editor_engine
from app.services.export.markdown import list_start
from app.services.export.office_theme import (
    drawing_color,
    with_theme,
    word_theme_color,
)
from app.services.export.stamp import A4, LETTER, markdown_stamp, stamp_docx
from app.services.platform.csv_export import safe_filename_component
from app.services.tenant.files_spreadsheet import _normalize_style

# Lexical TextNode format bitmask.
_BOLD = 1
_ITALIC = 2
_STRIKE = 4
_UNDERLINE = 8
_CODE = 16
_SUBSCRIPT = 32
_SUPERSCRIPT = 64
#: How a document names a brand font: its role, in the page's variable.
BRAND_VAR = "var(--brand-"
#: How a document names a preset color: its name, in the page's variable,
#: with ``-soft`` after it for its pale version.
PRESET_VAR = "var(--preset-"
#: How a document names a theme color: its role and step, in the page's
#: variable (``var(--theme-primary-lighter-80)``).
THEME_VAR = "var(--theme-"
#: How a table cell names a theme font: its role.
_CELL_ROLE = "brand:"
#: What a run keeps each color of its style under.
_RUN_COLORS = {"color": "color", "background-color": "highlight"}

#: How a date field is written: its Word picture, and its language.
_DATE_LOOK = ("format", "lang")

ReadBlob = Callable[[str], bytes]

# Lexical's header-state bits for a cell in a header row and a header column.
_HEADER_ROW = 1
_HEADER_COLUMN = 2

# How a header cell looks where it sets nothing of its own: bold, on the grey
# the editor copies a header cell with.
_HEADER_LOOK = {"bold": True, "fill": "#f2f3f5"}

#: A callout's color by its kind; the PDF and the Word file draw its panel in
#: a pale tint of it.
# How a numbered list's level can count, as the editor keeps it (CSS's
# names), and as Word names it.
_WORD_NUMBER_FORMATS = {
    "decimal": "decimal",
    "lower-alpha": "lowerLetter",
    "upper-alpha": "upperLetter",
    "lower-roman": "lowerRoman",
    "upper-roman": "upperRoman",
}

#: The widest or tallest a shape is drawn, in px: far past any page.
_SHAPE_SIDE_MAX = 10_000

#: An outline's dashes, by the editor's names, as DrawingML names them, and
#: their patterns in lengths of the outline's width: on, off.
_DASHES = {"solid": "solid", "dash": "dash", "dot": "dot", "dash-dot": "dashDot"}
_DASH_PATTERNS = {"solid": (), "dash": (4, 3), "dot": (1, 3), "dash-dot": (4, 3, 1, 3)}

#: The one drop shadow, as the page draws it, in px: down and to the right,
#: softly blurred (`format-state.ts`).
_SHADOW = {"x": 3, "y": 3, "blur": 4, "opacity": 0.4}

#: How far apart the items of a list in a table cell are, and how much further
#: in each nested list is, in px, as the editor draws a list.
_ITEM_SPACING = 8
_ITEM_INDENT = 32

_CALLOUT_COLORS = {
    "info": "#2563eb",
    "note": "#64748b",
    "tip": "#0d9488",
    "success": "#16a34a",
    "warning": "#d97706",
    "error": "#dc2626",
}


def _callout(variant: str, blocks: list[dict], *, collapsed: bool = False) -> dict:
    return {
        "type": "callout",
        "variant": variant,
        "color": _CALLOUT_COLORS.get(variant, _CALLOUT_COLORS["note"]),
        "collapsed": collapsed,
        "blocks": blocks,
    }


# ---------------------------------------------------------------------------
# Parse: editor state -> blocks + referenced assets
# ---------------------------------------------------------------------------


#: How a document's headers and footers are set, by Word's names in its page's
#: setup: whether the first page and the even pages have their own, and the
#: number of the first page.
HEADER_SETUP = ("titlePg", "evenAndOddHeaders", "pgNumType")

#: What a field stands for, by Word's names: its page's number, how many pages
#: there are, the name of the file, or today's date.
FIELDS = ("PAGE", "NUMPAGES", "FILENAME", "DATE")


def page_setup(state: Any) -> dict:
    """The page a document sets in its root's node state (``$``), named and
    measured as Word's is, in twips: its paper (``pgSz``), its margins
    (``pgMar``), whether words break across lines (``autoHyphenation``) and
    :data:`HEADER_SETUP`. Each is left out where it is not one a page can have."""
    state = state if isinstance(state, dict) else {}
    page: dict[str, Any] = {}
    size = state.get("pgSz")
    if isinstance(size, dict) and all(_whole(size.get(s), 1440, 31_680) for s in "wh"):
        turned = {"orient": "landscape"} if size.get("orient") == "landscape" else {}
        page["pgSz"] = {"w": int(size["w"]), "h": int(size["h"]), **turned}
    # With no paper of its own it is exported on either of these.
    paper = page.get("pgSz") or {side: min(LETTER[side], A4[side]) for side in "wh"}
    sides = ("top", "right", "bottom", "left")
    margins = state.get("pgMar")
    if (
        isinstance(margins, dict)
        and all(_whole(margins.get(side), 0, 31_680) for side in sides)
        and margins["left"] + margins["right"] < paper["w"]
        and margins["top"] + margins["bottom"] < paper["h"]
    ):
        page["pgMar"] = {side: int(margins[side]) for side in sides}
    for key in ("autoHyphenation", "titlePg", "evenAndOddHeaders"):
        if state.get(key) is True:
            page[key] = True
    numbering = state.get("pgNumType")
    if isinstance(numbering, dict) and _whole(numbering.get("start"), 0, 9999):
        page["pgNumType"] = {"start": int(numbering["start"])}
    return page


def blocks_from_editor_state(
    content: dict,
    *,
    guild_id: int,
    theme: Theme | None = None,
    pictures: dict[str, str] | None = None,
    tables: dict[str, dict[str, Any]] | None = None,
    tasks: dict[str, list[dict]] | None = None,
    chips: dict[str, list[dict]] | None = None,
    locale: str | None = None,
) -> tuple[list[dict], list[dict]]:
    """Walk the serialized editor state into (blocks, assets).

    ``assets`` lists the same-guild upload blobs the document references:
    ``{"key": <storage key>, "name": <archive-safe file name>}``.
    ``theme`` is the document's, for text and cells set in one of its colors
    or fonts; without one, those are left out. ``pictures`` holds, by widget
    id, the address of each widget's picture, and ``tables`` each table
    widget as ``editor_engine.widget_tables`` draws it. ``tasks`` holds the
    blocks each open task embed shows, by its key in ``task_embeds``, and
    ``chips`` the runs each of its ``live_refs`` reads as now; one without any
    keeps the words it was saved with. An embed or a widget with no name of its own is given one in ``locale``; without
    one, it has none.
    """
    parser = _Parser(
        guild_id, theme, pictures or {}, tables or {}, tasks or {}, chips or {}, locale
    )
    root = (content or {}).get("root") or {}
    children = root.get("children") or []
    for node in children:
        if node.get("type") != "headerfooter":
            parser.block(node, top=True)
    parser.flush_paragraph()
    blocks = parser.blocks
    # Its headers and footers go last, so the text still opens the document.
    for node in children:
        if node.get("type") == "headerfooter":
            state = node.get("$") or {}
            blocks.append(
                {
                    "type": "headerfooter",
                    "part": "footer" if state.get("part") == "footer" else "header",
                    "pages": state.get("pages")
                    if state.get("pages") in ("first", "even")
                    else "default",
                    "blocks": parser.nested(node.get("children") or [], inline=True),
                }
            )
    # A picture or a shape at an edge holds what wraps around it: the rest of
    # its paragraph, then paragraphs, headings and lists, up to any other
    # kind of block.
    for index, block in enumerate(blocks):
        if (block.get("wrap") or {}).get("mode") in ("left", "right"):
            count = 0
            for after in blocks[index + 1 :]:
                if after.get("type") not in ("paragraph", "heading", "list"):
                    break
                count += 1
            block["count"] = count
    return blocks, list(parser.assets.values())


def _embed_key(node: dict) -> str | None:
    """What an open embed of tasks shows, so two alike are read once; ``None``
    for a folded one or one of a single thing. A count has nothing to fold."""
    if node.get("type") != "reference-embed":
        return None
    if not isinstance(node.get("query"), dict):
        return None
    display = node.get("display")
    counts = isinstance(display, dict) and display.get("mode") == "count"
    if node.get("collapsed") is True and not counts:
        return None
    return json.dumps([node["query"], node.get("display")], sort_keys=True)


def task_embeds(content: dict) -> list[tuple[str, dict]]:
    """The open embeds of tasks in an editor state, each after its key."""
    return [(key, node) for node in _dicts(content) if (key := _embed_key(node))]


def _live_ref(node: dict) -> str | None:
    """What a smart chip (``task:12:status``), a link to a thing or an embed
    of one (``task:12``) reads; ``None`` for any other node."""
    ntype = node.get("type")
    if ntype == "smart-chip":
        return _fact_ref(node.get("chipKind"), node)
    if ntype == "entity-mention" or (
        ntype == "reference-embed" and not isinstance(node.get("query"), dict)
    ):
        return f"{node.get('entityType')}:{node.get('entityId')}"
    return None


def _fact_ref(chip_kind: Any, node: dict) -> str:
    kind, _, aspect = str(chip_kind).partition(":")
    return f"{kind}:{node.get('entityId')}:{aspect}"


def _embed_facts(node: dict) -> list[str]:
    """The facts an open embed of one thing shows, as chips' references."""
    display = node.get("display")
    if (
        node.get("type") != "reference-embed"
        or node.get("collapsed") is True
        or isinstance(node.get("query"), dict)
        or not isinstance(display, dict)
        or display.get("mode") != "fields"
    ):
        return []
    return [_fact_ref(kind, node) for kind in display.get("fields") or []]


def live_refs(content: dict) -> list[str]:
    """Everything an editor state shows by reference, each once."""
    refs: dict[str, None] = {}
    for node in _dicts(content):
        if ref := _live_ref(node):
            refs[ref] = None
        refs.update(dict.fromkeys(_embed_facts(node)))
    return list(refs)


def _widget_table(table: dict[str, Any]) -> list[dict]:
    """A table widget as a table: its labels a header row, in the look every
    exported table's header has, repeated on each page; its columns sharing the
    text's width, a number column's cells to the right; and its note, when it
    has one, under it. With nothing to show, the line the widget shows."""
    if "empty" in table:
        return [{"type": "paragraph", "runs": [{"text": table["empty"]}]}]
    looks = [{"align": "right"} if column["end"] else {} for column in table["columns"]]
    note = table.get("note")
    drawn = {
        "type": "table",
        "rows": [
            [[{"text": column["label"]}] for column in table["columns"]],
            *([[{"text": text}] for text in row] for row in table["rows"]),
        ],
        "styles": [
            [{**_HEADER_LOOK, **look} for look in looks],
            *(looks for _ in table["rows"]),
        ],
        "header_rows": 1,
        "auto_fit": "window",
    }
    return [drawn, *([{"type": "paragraph", "runs": [{"text": note}]}] if note else [])]


def _list_lines(block: dict, depth: int = 0) -> Iterator[tuple[dict, list[dict]]]:
    """A list in a table cell as paragraphs, one for each item, a nested
    list's further in: each its own format, and its marker and its runs. A
    checklist's marker says so (``checked``), for the PDF to draw its box."""
    for index, item in enumerate(block["items"]):
        if block["checklist"]:
            done = item["checked"]
            marker = {"text": "☑ " if done else "☐ ", "checked": done}
        elif block["ordered"]:
            marker = {"text": f"{block['start'] + index}. "}
        else:
            marker = {"text": f"{block.get('bullet', {}).get('symbol', '•')} "}
        spacing = dict(item.get("spacing") or {})
        if index or depth:
            spacing.setdefault("before", _ITEM_SPACING)
        if depth:
            spacing["left"] = spacing.get("left", 0) + depth * _ITEM_INDENT
        own = {
            **({"spacing": spacing} if spacing else {}),
            **({"align": item["align"]} if "align" in item else {}),
        }
        yield own, [marker, *item["runs"]]
        for nested in item.get("children") or []:
            yield from _list_lines(nested, depth + 1)


def _block_lines(blocks: list[dict]) -> Iterator[tuple[dict, list[dict]]]:
    """What an embed or a widget in a table cell shows as paragraphs, each its
    own format and its runs: a cell holds no blocks, so a list is a line for
    each item, a table one for each row, and a picture stays in its line."""
    for block in blocks:
        btype = block["type"]
        if btype == "callout":
            yield from _block_lines(block["blocks"])
        elif btype == "list":
            yield from _list_lines(block)
        elif btype == "table":
            for index, row in enumerate(block["rows"]):
                runs: list[dict] = []
                for cell in row:
                    if runs:
                        runs.append({"text": " · "})
                    runs.extend(
                        {**run, "bold": True} if index == 0 else run for run in cell
                    )
                yield {}, runs
        elif btype == "image":
            yield {}, [{"picture": block}]
        else:
            yield {}, block["runs"]


class _Parser:
    def __init__(
        self,
        guild_id: int,
        theme: Theme | None,
        pictures: dict[str, str],
        tables: dict[str, dict[str, Any]],
        tasks: dict[str, list[dict]],
        chips: dict[str, list[dict]],
        locale: str | None,
    ) -> None:
        self.guild_id = guild_id
        self.theme = theme
        self.pictures = pictures
        self.tables = tables
        self.tasks = tasks
        self.chips = chips
        self.locale = locale
        self.colors = theme.colors.model_dump() if theme else {}
        self.fonts = theme.fonts.model_dump() if theme else {}
        self.blocks: list[dict] = []
        self.inline = False
        self.assets: dict[str, dict] = {}
        self._pending_runs: list[dict] = []
        # The spacing and the alignment of the paragraph being read, for the
        # pieces an image splits it into.
        self._splitting: dict = {}
        self._aligning: dict = {}

    # -- inline ------------------------------------------------------------

    def collect_runs(
        self,
        children: list,
        link: str | None = None,
        *,
        cell: bool = False,
        wraps: bool = False,
    ) -> list[dict]:
        """The runs of ``children``; ``cell`` while a table cell's, which holds
        runs alone. ``wraps`` where they are a paragraph's or a heading's at
        the top level, the one place text wraps around a picture or a shape in
        them."""
        runs: list[dict] = []
        for node in children or []:
            if _hidden(node):
                continue
            ntype = node.get("type")
            if ntype in ("link", "autolink"):
                runs.extend(
                    self.collect_runs(
                        node.get("children") or [],
                        link=node.get("url") or link,
                        cell=cell,
                    )
                )
                continue
            if ntype == "linebreak":
                runs.append({"text": "\n"})
                continue
            if ntype in ("smart-chip", "entity-mention") and (
                live := self.chips.get(_live_ref(node) or "")
            ):
                runs.extend({**run, "link": link} if link else run for run in live)
                continue
            if ntype in ("mention", "custom-mention"):
                # Older documents saved the name with its @.
                if name := str(node.get("text") or "").removeprefix("@"):
                    runs.append({"text": f"@{name}"})
                continue
            if ntype == "status":
                # A status reads as its word, set apart the way the pill is.
                label = str(node.get("text") or "").strip()
                if label:
                    runs.append({"text": label.upper(), "bold": True})
                continue
            if ntype == "shape" and cell:
                # A shape in a table cell keeps its words there, a line each.
                for index, para in enumerate(_shape_text(node)):
                    if index:
                        runs.append({"text": "\n"})
                    runs.extend(self.collect_runs(para.get("children") or [], link))
                continue
            if ntype == "image" and (cell or self.inline):
                # A picture in a table cell or a header stays in its line.
                if picture := self.image_block(node):
                    runs.append({"picture": picture})
                    if caption := _caption(node):
                        runs.extend([{"text": "\n"}, {"text": caption, "italic": True}])
                continue
            if ntype == "footnote":
                note = (node.get("$slots") or {}).get("note") or {}
                runs.append(
                    {
                        "text": "",
                        "footnote": self.nested(
                            note.get("children") or [], inline=True
                        ),
                    }
                )
                continue
            if ntype in ("image", "excalidraw", "shape"):
                # A picture, a drawing or a shape in the text splits the
                # paragraph: emit what we have, then it as its own block.
                self._pending_runs.extend(runs)
                runs = []
                floats = wraps and _floats(node)
                # One over or under the text takes no room in it: ahead of the
                # words, it leaves them the paragraph's space before.
                if self._pending_runs or not floats:
                    self.flush_paragraph()
                self.block(node, top=wraps)
                continue
            text = node.get("text")
            if isinstance(text, str) and text:
                fmt = int(node.get("format") or 0)
                run: dict[str, Any] = {"text": text}
                if ntype == "field":
                    # It has no words of its own: the renderer writes what it says.
                    state = node.get("$") or {}
                    named = state.get("field")
                    run = {"text": "", "field": named if named in FIELDS else "PAGE"}
                    if named == "DATE":
                        date = state.get("date") or {}
                        run |= {key: str(date.get(key) or "") for key in _DATE_LOOK}
                if fmt & _BOLD:
                    run["bold"] = True
                if fmt & _ITALIC:
                    run["italic"] = True
                if fmt & _STRIKE:
                    run["strike"] = True
                if fmt & _UNDERLINE:
                    run["underline"] = True
                if fmt & _CODE:
                    run["code"] = True
                if fmt & _SUBSCRIPT:
                    run["subscript"] = True
                elif fmt & _SUPERSCRIPT:
                    run["superscript"] = True
                if link:
                    run["link"] = link
                # The font, colors and size the text is set in, which win over
                # a table cell's defaults: the first family its style names,
                # which Word draws where it has the font. A theme font is named
                # by its role. Its colors are kept as hex, a theme color beside
                # its own name for Word, which has the theme to draw it in.
                for declaration in str(node.get("style") or "").split(";"):
                    prop, _, value = declaration.partition(":")
                    prop = prop.strip()
                    if prop == "font-family" and value.strip():
                        font = value.split(",")[0].strip().strip("\"'")
                        if font.startswith(BRAND_VAR) and font.endswith(")"):
                            font = self.fonts.get(font[len(BRAND_VAR) : -1], "")
                        if font:
                            run["font"] = font
                    elif prop in _RUN_COLORS and (
                        color := _style_color(value, self.colors)
                    ):
                        run |= _colored(
                            _RUN_COLORS[prop], color, _theme_color_of(value)
                        )
                    elif prop == "font-size" and (size := _px(value.strip())):
                        run["fontSize"] = size
                if link and self.theme and "color" not in run:
                    run |= self.colored("color", "theme:hyperlink")
                runs.append(run)
                continue
            # Unknown node: recurse if it has children, else drop.
            if node.get("children"):
                runs.extend(self.collect_runs(node["children"], link=link, cell=cell))
        return runs

    def flush_paragraph(self) -> None:
        if self._pending_runs:
            # A piece an image split off: the paragraph's line spacing, and its
            # space before on the first piece; the space after is the last's.
            piece = {k: v for k, v in self._splitting.items() if k != "after"}
            self.blocks.append(
                {
                    "type": "paragraph",
                    "runs": self._pending_runs,
                    **({"spacing": piece} if piece else {}),
                    **self._aligning,
                }
            )
            self._pending_runs = []
        self._splitting.pop("before", None)

    # -- blocks ------------------------------------------------------------

    def walk_children(self, children: list) -> None:
        for node in children or []:
            self.block(node)

    def block(self, node: dict, *, top: bool = False) -> None:
        """``node`` as blocks; ``top`` where it is at the top level, or a
        picture or a shape directly in a paragraph or a heading there."""
        if _hidden(node):
            return
        ntype = node.get("type")
        children = [each for each in node.get("children") or [] if not _hidden(each)]
        wrap = _wrap(node) if top else None
        if ntype == "paragraph":
            start = len(self.blocks)
            self._splitting = _spacing(node).get("spacing", {})
            self._aligning = _align(node)
            runs = self.collect_runs(children, wraps=top)
            runs = self._pending_runs + runs
            self._pending_runs = []
            spacing, self._splitting = self._splitting, {}
            aligning, self._aligning = self._aligning, {}
            # One with nothing in its text is a blank line.
            if runs or all(top and _floats(each) for each in children):
                self.blocks.append(
                    {
                        "type": "paragraph",
                        "runs": runs,
                        **({"spacing": spacing} if spacing else {}),
                        **aligning,
                    }
                )
            _join(self.blocks[start:], _spacing(node))
        elif ntype == "heading":
            start = len(self.blocks)
            tag = str(node.get("tag") or "h1")
            level = int(tag[1]) if len(tag) == 2 and tag[1].isdigit() else 1
            self.blocks.append(
                {
                    "type": "heading",
                    "level": level,
                    "runs": self.collect_runs(children, wraps=top),
                    **_spacing(node),
                    **_align(node),
                }
            )
            _join(self.blocks[start:], _spacing(node))
            self.flush_paragraph()
        elif ntype in ("quote", "title", "subtitle"):
            self.blocks.append(
                {
                    "type": ntype,
                    "runs": self.collect_runs(children),
                    **_spacing(node),
                    **_align(node),
                }
            )
            self.flush_paragraph()
        elif ntype == "code":
            self.blocks.append(
                {
                    "type": "code",
                    "language": str(node.get("language") or ""),
                    "text": _code_text(children),
                }
            )
        elif ntype == "list":
            block = self.list_block(node)
            last = self.blocks[-1] if self.blocks else {}
            if block["ordered"] and last.get("ordered"):
                # Markdown reads two numbered lists in a row as one, unless
                # their numbers are written differently: 1. and 1).
                block["paren"] = not last.get("paren")
            self.blocks.append(block)
        elif ntype == "horizontalrule":
            self.blocks.append({"type": "hr"})
        elif ntype == "pagebreak":
            # Only the page breaks: one inside another block is left out.
            if top:
                self.blocks.append({"type": "pagebreak"})
        elif ntype == "table":
            self.blocks.append(self.table_block(node))
        elif ntype == "callout":
            self.flush_paragraph()
            self.blocks.append(
                _callout(
                    str(node.get("variant") or "note"),
                    self.nested(children),
                    collapsed=node.get("collapsed") is True,
                )
            )
        elif ntype == "reference-embed":
            # A thing shown in full keeps its panel and its name, with the
            # details chosen for it under it; an open one of a task filter,
            # the tasks.
            self.flush_paragraph()
            live = self.chips.get(_live_ref(node) or "")
            name = live[0]["text"] if live else str(node.get("text") or "")
            if not name and isinstance(node.get("query"), dict):
                name = self.unnamed("title.tasks")
            shown = self.tasks.get(_embed_key(node) or "", [])
            facts: list[dict] = []
            for fact in _embed_facts(node):
                if fact in self.chips:
                    facts += [*([{"text": " · "}] if facts else []), *self.chips[fact]]
            if facts:
                shown = [{"type": "paragraph", "runs": facts}]
            run = {"text": name, **({"bold": True} if shown else {})}
            named = [{"type": "paragraph", "runs": [run]}] if name else []
            if named or shown:
                self.blocks.append(_callout("note", [*named, *shown]))
        elif ntype == "layout-container":
            self.flush_paragraph()
            items = [c for c in children if c.get("type") == "layout-item"]
            self.blocks.append(
                {
                    "type": "columns",
                    "widths": _column_widths(
                        str(node.get("templateColumns") or ""), len(items)
                    ),
                    "columns": [
                        self.nested(item.get("children") or []) for item in items
                    ],
                }
            )
        elif ntype == "image":
            if picture := self.image_block(node, wrap=wrap):
                self.blocks.append(picture)
                caption = _caption(node)
                if caption and wrap:
                    # The text goes around them both.
                    picture["caption"] = caption
                elif caption:
                    # Under it, where the paragraph it is in is aligned.
                    self.blocks.append(
                        {
                            "type": "paragraph",
                            "runs": [{"text": caption, "italic": True}],
                            **self._aligning,
                        }
                    )
        elif ntype == "excalidraw":
            # A drawing's scene travels as it is: markdown keeps it, and a
            # format that cannot draw it leaves it out.
            self.blocks.append({"type": "drawing", "data": str(node.get("data") or "")})
        elif ntype == "shape":
            # Its preset, its size in px, its colors as hex and its format;
            # what is drawn of it is the server's editor's (`draw_shapes`),
            # which reads its form and arrowheads as they are kept.
            kept = node.get("$") if isinstance(node.get("$"), dict) else {}
            self.blocks.append(
                {
                    "type": "shape",
                    "shape": str(node.get("shape") or ""),
                    "width": _shape_side(node.get("width")),
                    "height": _shape_side(node.get("height")),
                    **self.colored("fill", str(node.get("fill") or "")),
                    **self.format(node),
                    **{
                        key: kept.get(key)
                        for key in ("adjustments", "headEnd", "tailEnd")
                    },
                    # One with nothing written in it holds a blank line.
                    "blocks": [
                        inner
                        for inner in self.nested(_shape_text(node))
                        if inner["type"] != "paragraph" or inner["runs"]
                    ],
                    **({"wrap": wrap} if wrap else {}),
                }
            )
        elif ntype == "widget":
            self.flush_paragraph()
            widget = node.get("widget") if isinstance(node.get("widget"), dict) else {}
            title = str(widget.get("title") or node.get("text") or "")
            named = (
                [{"type": "paragraph", "runs": [{"text": title, "bold": True}]}]
                if title
                else []
            )
            table = self.tables.get(str(widget.get("id") or ""))
            picture = self.pictures.get(str(widget.get("id") or ""))
            if table is not None:
                self.blocks.extend([*named, *_widget_table(table)])
            elif picture and (
                # Taken at the width a page's text runs, so it fills it.
                block := self.image_block({"src": picture, "altText": title}, fill=True)
            ):
                self.blocks.append(block)
            elif title := title or self.unnamed("fallback.untitledWidget"):
                self.blocks.append(
                    {"type": "paragraph", "runs": [{"text": title, "bold": True}]}
                )
        elif ntype in ("youtube", "tweet"):
            url = _embed_url(node)
            if url:
                self.blocks.append(
                    {"type": "paragraph", "runs": [{"text": url, "link": url}]}
                )
        elif children:
            # Unknown container (layout containers/items, future nodes):
            # its children still export.
            self.walk_children(children)

    def unnamed(self, key: str) -> str:
        """What the page calls an embed or a widget nobody named."""
        from app.services.export.i18n import et

        return et(key, self.locale) if self.locale else ""

    def nested(self, children: list, *, inline: bool = False) -> list[dict]:
        """Blocks inside a block — a callout's, a column's — sharing this
        document's one asset list, however deep an image sits. ``inline`` keeps
        a picture in the line it is in rather than on one of its own."""
        inner = _Parser(
            self.guild_id,
            self.theme,
            self.pictures,
            self.tables,
            self.tasks,
            self.chips,
            self.locale,
        )
        inner.inline = inline or self.inline
        inner.assets = self.assets
        inner.walk_children(children)
        inner.flush_paragraph()
        return inner.blocks

    def list_block(self, node: dict, *, cell: bool = False) -> dict:
        list_type = node.get("listType")  # "bullet" | "number" | "check"
        items: list[dict] = []
        for child in node.get("children") or []:
            if child.get("type") != "listitem":
                continue
            nested = [
                gc for gc in (child.get("children") or []) if gc.get("type") == "list"
            ]
            inline = [
                gc for gc in (child.get("children") or []) if gc.get("type") != "list"
            ]
            if nested and not inline and items:
                # Lexical keeps a nested list in an item of its own, drawn
                # without a marker under the item before it: it is that
                # item's.
                items[-1].setdefault("children", []).extend(
                    self.list_block(n, cell=cell) for n in nested
                )
                continue
            item: dict[str, Any] = {
                "runs": self.collect_runs(inline, cell=cell),
                **_spacing(child),
                **_align(child),
            }
            if list_type == "check":
                item["checked"] = bool(child.get("checked"))
            if nested:
                item["children"] = [self.list_block(n, cell=cell) for n in nested]
            items.append(item)
        block: dict[str, Any] = {
            "type": "list",
            "ordered": list_type == "number",
            "start": list_start(node.get("start")),
            "checklist": list_type == "check",
            "items": items,
        }
        # The way the level counts, where the list chose one.
        state = node.get("$") or {}
        number_format = state.get("numberFormat")
        if list_type == "number" and number_format in _WORD_NUMBER_FORMATS:
            block["number_format"] = number_format
        # Its own bullet: a character, or one of the community's pictures.
        bullet = state.get("bullet")
        if list_type == "bullet" and bullet:
            if isinstance(bullet, dict):
                picture = self.image_block(bullet)
                if picture and picture["asset"]:
                    block["bullet"] = {"asset": picture["asset"]}
            elif isinstance(bullet, str) and len(bullet) == 1 and bullet.isprintable():
                block["bullet"] = {"symbol": bullet}
        return block

    def table_block(self, node: dict) -> dict:
        """A table as rows of cells' runs.

        A table with merged cells also carries ``spans`` — each cell's
        ``[colspan, rowspan]``, row by row — and ``width``, the columns of
        the grid those spans sit in. A table whose cells are formatted carries
        ``styles``, each cell's format as the spreadsheet's ``CellStyle``, row
        by row, its table's style under it; one in a table style, for Word,
        which has table styles of its own, ``table_style``
        (:meth:`table_style`) and each cell's format without it,
        ``own_styles``; one with header rows at its top, ``header_rows``; one whose
        columns were resized, ``col_widths`` in px; one fitted to its contents
        or to the text's width, ``auto_fit``; one whose paragraphs set
        their spacing or alignment, ``cell_paragraphs``: each cell's
        paragraphs' own ``spacing`` and ``align``, row by row, its paragraphs
        parted by a ``"paragraph"`` run where its runs show them as a line
        break; a paragraph that sets no alignment takes the cell's. A table with none of these carries none of them,
        and renders exactly as it always has.
        """
        rows: list[list[list[dict]]] = []
        spans: list[list[list[int]]] = []
        styles: list[list[dict]] = []
        paragraphs: list[list[list[dict]]] = []
        headers: list[bool] = []
        kept = node.get("$") if isinstance(node.get("$"), dict) else {}
        named = kept.get("tableStyle")
        spec = TABLE_STYLES_BY_NAME.get(named) if isinstance(named, str) else None
        first_column = False
        for row in node.get("children") or []:
            if row.get("type") != "tablerow":
                continue
            cells: list[list[dict]] = []
            row_spans: list[list[int]] = []
            row_styles: list[dict] = []
            row_paragraphs: list[list[dict]] = []
            header = True
            for cell in row.get("children") or []:
                if cell.get("type") != "tablecell":
                    continue
                cell_runs: list[dict] = []
                # Each paragraph's own format; the empty ones before the first
                # words are part of its paragraph.
                cell_paragraphs: list[dict] = [{}]
                for para in cell.get("children") or []:
                    for own, runs in self.cell_lines(para):
                        if cell_runs:
                            cell_runs.append({"text": "\n", "paragraph": True})
                            cell_paragraphs.append(own)
                        else:
                            cell_paragraphs[0] = own
                        cell_runs.extend(runs)
                cells.append(cell_runs)
                row_paragraphs.append(cell_paragraphs)
                row_spans.append(
                    [_span(cell.get("colSpan")), _span(cell.get("rowSpan"))]
                )
                state = _span(cell.get("headerState"), least=0)
                row_styles.append(
                    self.cell_style(cell, header=state != 0 and spec is None)
                )
                if not rows and len(cells) == 1:
                    first_column = bool(state & _HEADER_COLUMN)
                header = header and bool(state & _HEADER_ROW)
            if cells:
                rows.append(cells)
                spans.append(row_spans)
                styles.append(row_styles)
                paragraphs.append(row_paragraphs)
                headers.append(header)
        block: dict[str, Any] = {"type": "table", "rows": rows}
        if any(span != [1, 1] for row in spans for span in row):
            block["spans"] = spans
            block["width"] = _grid_width(spans)
        if spec and rows:
            leading = next((i for i, h in enumerate(headers) if not h), len(headers))
            shape = TableShape(
                rows=len(rows),
                cols=_grid_width(spans),
                header_rows=leading,
                total_row=kept.get("totalRow") is True,
                first_column=first_column,
                last_column=kept.get("lastColumn") is True,
                row_stripes=kept.get("rowStripes") is True,
                column_stripes=kept.get("columnStripes") is True,
            )
            block["table_style"] = self.table_style(spec, shape)
            block["own_styles"] = styles
            styles = self.styled(spec, shape, spans, styles)
        if any(style for row in styles for style in row):
            block["styles"] = styles
        if any(own for row in paragraphs for cell in row for own in cell):
            block["cell_paragraphs"] = paragraphs
        # The header rows at the top, none of whose cells reach below them.
        header_rows = 0
        while header_rows < len(headers) and headers[header_rows]:
            header_rows += 1
        while header_rows and any(
            r + span[1] > header_rows for r in range(header_rows) for span in spans[r]
        ):
            header_rows -= 1
        if header_rows:
            block["header_rows"] = header_rows
        widths = node.get("colWidths")
        if (
            isinstance(widths, list)
            and len(widths) == _grid_width(spans)
            and all(
                isinstance(w, (int, float))
                and not isinstance(w, bool)
                and 0 < w < 10_000
                for w in widths
            )
        ):
            block["col_widths"] = widths
        state = node.get("$")
        fit = state.get("autoFit") if isinstance(state, dict) else None
        if fit in ("contents", "window"):
            block["auto_fit"] = fit
        return block

    def table_style(self, spec: TableStyleSpec, shape: TableShape) -> dict:
        """A table's style for Word: its name, each part's look in hex, as
        :meth:`look` has it, and how the table uses it."""
        return {
            "name": spec.name,
            "parts": {part: self.look(look) for part, look in spec.parts.items()},
            "shape": asdict(shape),
        }

    def styled(
        self,
        spec: TableStyleSpec,
        shape: TableShape,
        spans: list[list[list[int]]],
        styles: list[list[dict]],
    ) -> list[list[dict]]:
        """Each cell's format over what its table's style draws on it. Cells
        in the same place in the style share its look. A cell whose own fill
        needs it has its text color set in ``styles`` too, for Word."""
        out = [list(row) for row in styles]
        placed: set[tuple[int, int]] = set()
        for r, line in enumerate(_grid(spans)):
            for c, owner in enumerate(line):
                if owner is None or owner in placed:
                    continue
                placed.add(owner)
                row, index = owner
                col_span, row_span = spans[row][index]
                look = table_cell_look(
                    spec, shape, r, c, row_span=row_span, col_span=col_span
                )
                look, own = self.look(look), styles[row][index]
                if "color" in look and "fill" in own and "color" not in own:
                    # The style's white text is for the style's dark fill.
                    own = styles[row][index] = {**own, "color": "#000000"}
                # Each of the cell's colors with its own name in the theme,
                # never the style's.
                look = {
                    key: value
                    for key, value in look.items()
                    if key == "border" or key.removesuffix("Theme") not in own
                }
                out[row][index] = _readable(over_table(look, own))
        return out

    def look(self, look: dict) -> dict:
        """A cell's look with its colors as hex on white, in the document's
        theme, a theme color beside its own name (:func:`_colored`)."""
        style = dict(look)
        for key in ("color", "fill"):
            colored = self.colored(key, style.pop(key, None))
            if colored[key]:
                style |= colored
        border = {
            side: {**edge, **colored}
            for side, edge in (style.pop("border", None) or {}).items()
            if (colored := self.colored("color", edge["color"]))["color"]
        }
        if border:
            style["border"] = border
        return _readable(style)

    def cell_lines(self, node: dict) -> Iterator[tuple[dict, list[dict]]]:
        """A block in a table cell as paragraphs, each its own format and its
        runs: a list is one for each item, after the item's marker, and an
        embed or a widget what it shows, a line at a time."""
        ntype = node.get("type")
        if ntype == "list":
            yield from _list_lines(self.list_block(node, cell=True))
        elif ntype in ("reference-embed", "widget", "youtube", "tweet"):
            yield from _block_lines(self.nested([node]))
        elif ntype in ("callout", "layout-container", "layout-item"):
            for child in node.get("children") or []:
                yield from self.cell_lines(child)
        else:
            yield (
                {**_spacing(node), **_align(node)},
                self.collect_runs(node.get("children") or [], cell=True),
            )

    def cell_style(self, cell: dict, *, header: bool) -> dict:
        """A table cell's format, as the spreadsheet's ``CellStyle``: its fill
        and vertical alignment are Lexical's own fields, the rest the cell's
        state, which a picked cell style's look was copied into. The style's
        name is left out: Word and the PDF have no named cell styles. A header
        cell is bold and grey unless it says otherwise. Its colors are hex as
        they look on white and its font a name, in the document's theme, a
        theme color beside its own name (:func:`_colored`)."""
        state = cell.get("$")
        background = cell.get("backgroundColor")
        own = (
            _normalize_style(
                {
                    **(state if isinstance(state, dict) else {}),
                    "fill": _css_hex(background) or background,
                    "valign": cell.get("verticalAlign"),
                }
            )
            or {}
        )
        style = self.look({key: own[key] for key in own if key != "style"})
        if str(style.get("fontFamily")).startswith(_CELL_ROLE):
            font = self.fonts.get(style.pop("fontFamily").removeprefix(_CELL_ROLE))
            if font:
                style["fontFamily"] = font
        return {**_HEADER_LOOK, **style} if header else style

    def hex(self, color: str | None) -> str | None:
        """A kept color as hex on white, a theme color in the document's
        theme; ``None`` for none."""
        return theme_hex(color or "", self.colors) or hex_on_white(color)

    def colored(self, key: str, color: str | None) -> dict:
        """A kept color under ``key``, as :func:`_colored` has it."""
        return _colored(key, self.hex(color), color)

    def format(self, node: dict) -> dict:
        """How a shape or a picture is formatted, as the editor keeps it
        (node state, ``$``; `format-state.ts`), a default for each setting
        missing or unusable: its outline as hex, its outline's width in px,
        its dash and the SVG ``dashes`` that draw it, how far it is turned and
        whether it is flipped, how solid its fill is, its ``shadow`` (the
        page's, or ``None``), and its alt text."""
        state = node.get("$") if isinstance(node.get("$"), dict) else {}

        def number(key: str, default: float, usable: Callable[[float], bool]) -> float:
            value = state.get(key)
            is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
            return (
                float(value)
                if is_number and math.isfinite(value) and usable(value)
                else default
            )

        dash, alt = state.get("dash"), state.get("altText")
        dash = dash if isinstance(dash, str) and dash in _DASHES else "solid"
        weight = number("outlineWidth", 1.5, lambda value: 0 < value <= 100)
        return {
            **self.colored("outline", str(state.get("outline") or "")),
            "outlineWidth": weight,
            "dash": dash,
            "dashes": " ".join(
                f"{length * weight:g}" for length in _DASH_PATTERNS[dash]
            ),
            "rotation": number("rotation", 0.0, lambda _: True) % 360,
            "flipHorizontal": state.get("flipHorizontal") is True,
            "flipVertical": state.get("flipVertical") is True,
            "fillOpacity": number("fillOpacity", 1.0, lambda value: 0 <= value <= 1),
            "shadow": dict(_SHADOW) if state.get("shadow") is True else None,
            "alt": alt if isinstance(alt, str) else "",
        }

    def image_block(
        self, node: dict, *, fill: bool = False, wrap: dict | None = None
    ) -> dict | None:
        """``node``'s picture as a block, its upload among the assets;
        ``None`` for one with no address."""
        src = str(node.get("src") or "")
        alt = str(node.get("altText") or "")
        prefix = f"/uploads/{self.guild_id}/"
        if src.startswith(prefix):
            key = src.removeprefix(prefix).split("?")[0]
            existing = self.assets.get(key)
            if existing is None:
                # Distinct keys can sanitize to the same name ("a img.png" /
                # "a_img.png") — suffix until unique so one archive entry
                # can't silently overwrite another.
                name = safe_filename_component(key)
                taken = {a["name"] for a in self.assets.values()}
                if name in taken:
                    stem, dot, ext = name.rpartition(".")
                    base = stem if dot else name
                    n = 2
                    while name in taken:
                        name = f"{base}-{n}{dot}{ext}" if dot else f"{base}-{n}"
                        n += 1
                existing = {"key": key, "name": name}
                self.assets[key] = existing
            # Its format as a shape's, its alt text its own.
            look = self.format(node)
            block = {
                "type": "image",
                "asset": existing["name"],
                **look,
                "alt": alt,
                "frame": _picture_frame(look),
            }
            block.update({"fill": True} if fill else _image_size(node))
            if wrap:
                block["wrap"] = wrap
            return block
        if src:
            # External (or cross-guild) image: never fetched — link only.
            return {"type": "image", "asset": None, "url": src, "alt": alt}
        return None


#: What a paragraph keeps of its spacing in its node state, by the key the
#: export calls it: its line spacing, a multiple of a single line, and the
#: space before and after it and its indents, in the editor's pixels. Each is
#: taken only within what a page can hold, as the editor sets it.
_SPACING = {
    "lineSpacing": ("line", 0.5, 5),
    "spaceBefore": ("before", 0, 400),
    "spaceAfter": ("after", 0, 400),
    "indentLeft": ("left", 0, 1000),
    "indentRight": ("right", 0, 1000),
}

#: How far the editor moves a block for each step of its ``indent``, in px.
_INDENT_STEP = 40


def _whole(value: Any, low: int, high: int) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and low <= value <= high
        and float(value).is_integer()
    )


def _wrap(node: dict) -> dict | None:
    """How text wraps around a picture or a shape, as the editor keeps it
    (node state, ``$``; `format-state.ts`, ``wrap``): ``{"mode": "left"}`` or
    ``"right"``, at that edge with the text around it, or ``"topAndBottom"``,
    on a line of its own ``x`` from the column's left edge, each with its
    distances from the text (:data:`_DISTANCES`); or ``"behind"`` or
    ``"front"`` of the text, whole px ``x`` from the column's left edge and
    ``y`` from the top of its line, with its ``order`` in its stack where it
    has one and the ``group`` it is in, by its id. ``None``, in line, for
    anything else."""
    state = node.get("$")
    wrap = state.get("wrap") if isinstance(state, dict) else None
    if not isinstance(wrap, dict):
        return None
    mode, x, y = wrap.get("mode"), wrap.get("x"), wrap.get("y")
    if mode in ("left", "right") or (mode == "topAndBottom" and _whole(x, 0, 10_000)):
        return {
            "mode": mode,
            **({"x": int(x)} if mode == "topAndBottom" else {}),
            **{
                side: int(wrap[side]) if _whole(wrap.get(side), 0, 400) else distance
                for side, distance in _DISTANCES.items()
            },
        }
    if (
        mode in ("behind", "front")
        and _whole(x, 0, 10_000)
        and _whole(y, -10_000, 10_000)
    ):
        order, group = state.get("order"), state.get("group")
        named = group.get("id") if isinstance(group, dict) else None
        return {
            "mode": mode,
            "x": int(x),
            "y": int(y),
            **(
                {"order": int(order)}
                if order and _whole(order, -1_000_000_000, 1_000_000_000)
                else {}
            ),
            **({"group": named} if named and isinstance(named, str) else {}),
        }
    return None


def _join(blocks: list[dict], own: dict) -> None:
    """Close the space between a picture or a shape on a line of its own and
    the words of its paragraph on either side, which are paragraphs of their
    own in ``blocks``. First or last in the paragraph, it has the space before
    or after it that the paragraph sets (``own``)."""

    def on_its_line(block: dict) -> bool:
        return (block.get("wrap") or {}).get("mode") == "topAndBottom"

    def space(block: dict, side: str, value: float) -> None:
        block["spacing"] = {**(block.get("spacing") or {}), side: value}

    placed = [b for b in blocks if "y" not in (b.get("wrap") or {})]
    for block, side in zip(placed[:1] + placed[-1:], ("before", "after"), strict=False):
        if on_its_line(block) and side in own.get("spacing", {}):
            space(block, side, own["spacing"][side])
    for above, below in itertools.pairwise(placed):
        if on_its_line(above) or on_its_line(below):
            space(above, "after", 0)
            space(below, "before", 0)


def _floats(node: dict) -> bool:
    """Whether a picture or a shape is behind or in front of the text, taking no
    room in it."""
    return (_wrap(node) or {}).get("mode") in ("behind", "front")


def _hidden(node: dict) -> bool:
    """Whether a picture or a shape is hidden in the editor's layers, and so
    left out of what is exported."""
    state = node.get("$")
    return (
        node.get("type") in ("image", "shape")
        and isinstance(state, dict)
        and state.get("hidden") is True
    )


#: How the editor aligns a paragraph (Lexical's element format), as the
#: exports name it; a left-to-right page's start is its left.
_ALIGN = {
    "left": "left",
    "start": "left",
    "center": "center",
    "right": "right",
    "end": "right",
    "justify": "justify",
}


def _align(node: dict) -> dict:
    """A paragraph's own alignment, as ``{"align": ...}``; nothing where it
    sets none."""
    fmt = node.get("format")
    align = _ALIGN.get(fmt) if isinstance(fmt, str) else None
    return {"align": align} if align else {}


def _spacing(node: dict) -> dict:
    """A paragraph's own spacing, as ``{"spacing": {...}}``; nothing where it
    sets none and keeps the look of its style."""
    state = node.get("$") if isinstance(node.get("$"), dict) else {}
    spacing = {
        name: value
        for key, (name, low, high) in _SPACING.items()
        if isinstance(value := state.get(key), int | float)
        and not isinstance(value, bool)
        and low <= value <= high
    }
    # A list item's is how deep it is nested.
    steps = _span(node.get("indent"), least=0) if node.get("type") != "listitem" else 0
    if steps:
        spacing["left"] = min(spacing.get("left", 0) + steps * _INDENT_STEP, 1000)
    return {"spacing": spacing} if spacing else {}


def _readable(style: dict) -> dict:
    """A cell's format with its text white on a dark fill, where it says no
    color, as the editor draws it."""
    fill = style.get("fill")
    if not fill or style.get("color") or not white_reads_on(fill):
        return style
    return {**style, "color": "#ffffff"}


def _colored(key: str, color: str | None, kept: str | None) -> dict:
    """A color under ``key`` as hex, which every format draws, and where it is
    ``kept`` as a theme color, that under ``<key>Theme``, for Word, whose own
    copy of the theme it then follows."""
    return {key: color, **({f"{key}Theme": kept} if kept in THEME_COLORS else {})}


def _theme_color_of(value: str) -> str | None:
    """The theme color a text style's variable names, as it is kept."""
    value = value.strip()
    if not (value.startswith(THEME_VAR) and value.endswith(")")):
        return None
    return THEME_PREFIX + value[len(THEME_VAR) : -1]


def _style_color(value: str, colors: dict[str, str]) -> str | None:
    """A text style's color as hex on white, or ``None`` for one that is not a
    color: a preset is its light value, and its soft version a pale tint of
    that (a fifth of it on white); a theme color is its hex in the theme's
    ``colors``; the ``rgb()`` a paste brings is read too."""
    value = value.strip()
    if kept := _theme_color_of(value):
        return theme_hex(kept, colors)
    if value.startswith(PRESET_VAR) and value.endswith(")"):
        name = value[len(PRESET_VAR) : -1]
        if name in PRESET_HEX:
            return PRESET_HEX[name]
        name = name.removesuffix("-soft")
        return hex_on_white(f"{PRESET_HEX[name]}33") if name in PRESET_HEX else None
    return hex_on_white(value) or _css_hex(value)


def _column_widths(template: str, count: int) -> list[int]:
    """A column template (``1fr 3fr``) as whole percentages, one per
    column; a template that does not say is shared out evenly."""
    parts: list[float] = []
    for part in template.split():
        try:
            value = float(part.removesuffix("fr"))
        except ValueError:
            value = 1.0
        parts.append(value if value > 0 else 1.0)
    if len(parts) != count:
        parts = [1.0] * count
    total = sum(parts) or 1.0
    return [round(part / total * 100) for part in parts]


def _span(value: Any, *, least: int = 1) -> int:
    """A whole number of at least ``least`` from the editor state, or
    ``least`` for anything else."""
    return (
        value
        if isinstance(value, int) and not isinstance(value, bool) and value >= least
        else least
    )


def _css_hex(value: Any) -> str | None:
    """A CSS colour as ``#rrggbb``: hex, or the ``rgb()`` a browser reads a
    pasted colour back as. A transparent or named colour is none."""
    if not isinstance(value, str):
        return None
    color = value.strip().lower()
    digits = "0123456789abcdef"
    if color.startswith("#") and all(ch in digits for ch in color[1:]):
        if len(color) == 7:
            return color
        if len(color) == 4:
            return "#" + "".join(ch * 2 for ch in color[1:])
    name, _, rest = color.partition("(")
    if name not in ("rgb", "rgba") or not rest.endswith(")"):
        return None
    parts = rest[:-1].replace(",", " ").replace("/", " ").split()
    try:
        channels = [round(float(part)) for part in parts[:3]]
        if len(channels) != 3 or (len(parts) > 3 and float(parts[3]) == 0):
            return None
    except ValueError, OverflowError:
        return None
    return "#" + "".join(f"{max(0, min(255, n)):02x}" for n in channels)


def _grid_width(spans: list[list[list[int]]]) -> int:
    """How many columns a table's grid has, once merged cells take theirs."""
    return max((len(row) for row in _grid(spans)), default=0)


def _grid(spans: list[list[list[int]]]) -> list[list[tuple[int, int] | None]]:
    """Each grid position's owner as ``(row, cell)``, or ``None`` for a hole.

    A cell spanning columns owns every position it covers in its row; one
    spanning rows owns its column in the rows below, which is where a later
    row's cells skip past it.
    """
    grid: list[list[tuple[int, int] | None]] = []
    for r, row in enumerate(spans):
        while len(grid) <= r:
            grid.append([])
        column = 0
        for c, (colspan, rowspan) in enumerate(row):
            while column < len(grid[r]) and grid[r][column] is not None:
                column += 1
            for dr in range(rowspan):
                while len(grid) <= r + dr:
                    grid.append([])
                line = grid[r + dr]
                while len(line) < column + colspan:
                    line.append(None)
                for dc in range(colspan):
                    line[column + dc] = (r, c)
            column += colspan
    return grid[: len(spans)]


def _shape_side(value: Any) -> float:
    """A shape's width or height in px as the editor keeps it, or the inch
    it is put in at where it keeps none it could draw."""
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return float(value) if is_number and 0 < value <= _SHAPE_SIDE_MAX else 96.0


def _shape_text(node: dict) -> list:
    """The blocks of a shape's words, whose text is an editor state of its
    own, as a picture's caption is."""
    body = node.get("textBody")
    state = body.get("editorState") if isinstance(body, dict) else None
    root = state.get("root") if isinstance(state, dict) else None
    return (root.get("children") or []) if isinstance(root, dict) else []


def _caption(image: dict) -> str:
    """The words under a picture that shows its caption, a line for each of
    its paragraphs."""
    caption = image.get("caption")
    state = caption.get("editorState") if isinstance(caption, dict) else None
    root = state.get("root") if isinstance(state, dict) else None
    if image.get("showCaption") is not True or not isinstance(root, dict):
        return ""
    lines = [_code_text(line.get("children")) for line in root.get("children") or []]
    return "\n".join(lines).strip()


def _image_size(node: dict) -> dict:
    """The editor stores a resize as width/height px on the node ("inherit"
    when untouched). A picture keeps its proportions unless it was unlocked
    (``lockAspect`` false in its node state), so only then is its height
    carried with its width; otherwise its width alone is, the renderers
    deriving its height, as the editor does: a height stored alone or
    stale can't distort it or widen it past its room."""
    size = {
        field: int(value)
        for field in ("width", "height")
        if isinstance(value := node.get(field), (int, float))
        and not isinstance(value, bool)
        and 1 <= value < 2**31
    }
    state = node.get("$")
    if len(size) < 2 or not (
        isinstance(state, dict) and state.get("lockAspect") is False
    ):
        size.pop("height", None)
    return size


def _code_text(children: list) -> str:
    parts: list[str] = []
    for node in children or []:
        if node.get("type") == "linebreak":
            parts.append("\n")
        else:
            text = node.get("text")
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts)


def _embed_url(node: dict) -> str | None:
    if node.get("type") == "youtube" and node.get("videoID"):
        return f"https://www.youtube.com/watch?v={node['videoID']}"
    # A Confluence import before 0.87 kept a post's id as ``tweetID``.
    if node.get("type") == "tweet" and (post := node.get("id") or node.get("tweetID")):
        return f"https://x.com/i/status/{post}"
    return None


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------


def draw_shapes(blocks: list[dict]) -> None:
    """Draw each shape in ``blocks``, callouts' and columns' included, as the
    page draws it, through the server's editor: the preset it is drawn as
    (``shape``), whether it is ``open``, its ``paths`` and arrowhead
    ``markers``, its ``text`` box, the ``ink`` its words are in, the form
    (``adjustments``) and arrowheads it was drawn with, and the whole as
    ``svg``: ``{"data", "left", "top", "width", "height"}``, in px from the
    shape's corner, unturned. A shape the editor could not draw gets none of
    these, and is written as its words. Blocks: for a renderer, off the event
    loop."""
    shapes = [each for each in _dicts(blocks) if each.get("type") == "shape"]
    if not shapes:
        return
    keys = (
        "shape",
        "width",
        "height",
        "fill",
        "outlineWidth",
        "flipHorizontal",
        "flipVertical",
    )
    try:
        drawn = editor_engine.draw_shapes(
            [
                {
                    key: shape.get(key)
                    for key in (*keys, "adjustments", "headEnd", "tailEnd")
                }
                for shape in shapes
            ]
        )
    except editor_engine.EditorError:
        return
    for shape, drawing in zip(shapes, drawn, strict=True):
        shape.update(drawing)
        shape["svg"] = _shape_svg(shape)


def write_dates(blocks: list[dict], now: str | None) -> None:
    """Give each date field in ``blocks`` its words, as the page writes them,
    at ``now``, the ISO time on its reader's clock. Blocks, as
    :func:`draw_shapes` does."""
    dates = [each for each in _dicts(blocks) if each.get("field") == "DATE"]
    if not now or not dates:
        return
    try:
        written = editor_engine.write_dates(
            [{key: run[key] for key in _DATE_LOOK} for run in dates], now
        )
    except editor_engine.EditorError:
        written = [now[:10]] * len(dates)
    for run, text in zip(dates, written, strict=True):
        run["text"] = text


def _dicts(value: Any) -> Iterator[dict]:
    """Every block and run in ``value``, however deep, in reading order."""
    if isinstance(value, dict):
        yield value
        yield from _dicts(list(value.values()))
    elif isinstance(value, list):
        for each in value:
            yield from _dicts(each)


#: How the standard shades a path of a shape (a cube's sides): the share of
#: the fill kept, mixed with white or black, as the page mixes it.
_SHADES = {
    "lighten": (0.6, 255),
    "lightenLess": (0.8, 255),
    "darken": (0.6, 0),
    "darkenLess": (0.8, 0),
}


def _emu(px: float) -> int:
    """``px`` on the page in Word's units, as the page's 16px is its 11pt."""
    return round(px * _PX_TO_PT * 12_700)


#: The space between a picture or a shape and the text on each side of it, in
#: px, until it is set, as the page leaves it (`format-state.ts`,
#: ``DISTANCES``).
_DISTANCES = {"distT": 0, "distR": 16, "distB": 16, "distL": 16}


def _anchor(inline: Any, wrap: dict, height: int, column: int) -> Any:
    """A Word drawing in line (``wp:inline``) as one out of the line, laid
    out as ``wrap`` says: at the left or right of the column, the text
    around it, on a line of its own at ``x``, kept inside the ``column``'s
    width, or behind or in front of the text at ``x`` and ``y`` from the
    column and its paragraph. Of two, the one with the greater ``height`` is
    over the other. Its parts keep the order ECMA-376 gives them
    (``CT_Anchor``)."""
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls, qn

    mode = wrap["mode"]
    # The space over it moves it down from the top of its paragraph, and is
    # kept free of the text.
    down = f"<wp:posOffset>{_emu(wrap.get('y', wrap.get('distT')))}</wp:posOffset>"
    if mode in ("left", "right"):
        across = f"<wp:align>{mode}</wp:align>"
        how = '<wp:wrapSquare wrapText="bothSides"/>'
    else:
        x = _emu(wrap["x"])
        if "y" not in wrap:
            # Inside the column, `column` wide, as the page keeps it.
            x = max(0, min(x, column - int(inline.find(qn("wp:extent")).get("cx"))))
        across = f"<wp:posOffset>{x}</wp:posOffset>"
        how = "<wp:wrapNone/>" if "y" in wrap else "<wp:wrapTopAndBottom/>"
    dist = " ".join(f'{side}="{_emu(wrap.get(side, 0))}"' for side in _DISTANCES)
    anchor = parse_xml(
        f'<wp:anchor {nsdecls("wp")} {dist} simplePos="0"'
        f' relativeHeight="{251_658_240 + height}"'
        f' behindDoc="{1 if mode == "behind" else 0}" locked="0" layoutInCell="1"'
        ' allowOverlap="1">'
        '<wp:simplePos x="0" y="0"/>'
        f'<wp:positionH relativeFrom="column">{across}</wp:positionH>'
        f'<wp:positionV relativeFrom="paragraph">{down}</wp:positionV>'
        f"{how}</wp:anchor>"
    )
    wrapping = anchor[-1]
    for part in ("wp:extent", "wp:effectExtent"):
        if (found := inline.find(qn(part))) is not None:
            wrapping.addprevious(found)
    for part in ("wp:docPr", "wp:cNvGraphicFramePr", "a:graphic"):
        if (found := inline.find(qn(part))) is not None:
            anchor.append(found)
    return anchor


#: What Word calls a drawing's parts, in the group they are put in.
_WPG = "http://schemas.microsoft.com/office/word/2010/wordprocessingGroup"
_WPS = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"


def _group_anchors(anchors: list[Any], wraps: list[dict]) -> None:
    """Make several drawings behind or in front of the text one Word group,
    anchored where the last of them, which is over the others, was. ``wraps``
    has where each is, in their order."""
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls, qn

    left, top = (min(_emu(wrap[axis]) for wrap in wraps) for axis in "xy")
    parts, right, bottom = [], 0, 0
    for anchor, wrap in zip(anchors, wraps, strict=True):
        x, y = _emu(wrap["x"]) - left, _emu(wrap["y"]) - top
        extent, named = anchor.find(qn("wp:extent")), anchor.find(qn("wp:docPr"))
        right = max(right, x + int(extent.get("cx")))
        bottom = max(bottom, y + int(extent.get("cy")))
        part = anchor.find(f"{qn('a:graphic')}/{qn('a:graphicData')}")[0]
        place = part.find(f".//{qn('a:xfrm')}/{qn('a:off')}")
        place.set("x", str(x))
        place.set("y", str(y))
        # Its name and its alt text were its anchor's.
        own = part.find(f".//{qn('pic:cNvPr')}") if part.tag == qn("pic:pic") else None
        if own is None:
            own = parse_xml(f'<wps:cNvPr xmlns:wps="{_WPS}"/>')
            part.insert(0, own)
        for key in ("id", "name", "descr"):
            own.set(key, named.get(key) or "")
        parts.append(part)
    *others, anchor = anchors
    box = f'<a:off x="0" y="0"/><a:ext cx="{right}" cy="{bottom}"/>'
    data = parse_xml(
        f'<a:graphicData {nsdecls("a")} uri="{_WPG}"><wpg:wgp xmlns:wpg="{_WPG}">'
        f"<wpg:cNvGrpSpPr/><wpg:grpSpPr><a:xfrm>{box}"
        f'<a:chOff x="0" y="0"/><a:chExt cx="{right}" cy="{bottom}"/></a:xfrm>'
        "</wpg:grpSpPr></wpg:wgp></a:graphicData>"
    )
    data[0].extend(parts)
    graphic = anchor.find(qn("a:graphic"))
    graphic[:] = [data]
    anchor.find(qn("wp:extent")).set("cx", str(right))
    anchor.find(qn("wp:extent")).set("cy", str(bottom))
    if (effect := anchor.find(qn("wp:effectExtent"))) is not None:
        anchor.remove(effect)
    named = anchor.find(qn("wp:docPr"))
    named.set("name", f"Group {named.get('id')}")
    named.attrib.pop("descr", None)
    for axis, at in (("H", left), ("V", top)):
        anchor.find(f"{qn(f'wp:position{axis}')}/{qn('wp:posOffset')}").text = str(at)
    for other in others:
        run = other.getparent().getparent()
        run.getparent().remove(run)


def _solid_fill(color: str | None, kept: str | None, opacity: float = 1) -> str:
    """DrawingML's fill in ``color``, or the theme color it is ``kept`` as, as
    solid as ``opacity``; none without."""
    if not color:
        return "<a:noFill/>"
    alpha = f'<a:alpha val="{round(opacity * 100_000)}"/>' if opacity < 1 else ""
    return f"<a:solidFill>{drawing_color(kept, color, alpha)}</a:solidFill>"


def _ln(block: dict, paint: str | None, namespaces: str = "") -> str:
    """DrawingML's outline: in the block's color under ``paint``, none without
    one, at its outline width, dashed as it is, with a line's arrowheads."""
    fill = _solid_fill(block.get(paint or ""), block.get(f"{paint}Theme"))
    ends = "".join(
        f'<a:{end} type="{value["type"]}" w="{value["width"]}" len="{value["length"]}"/>'
        for end in ("headEnd", "tailEnd")
        if isinstance(value := block.get(end), dict)
    )
    dash = _DASHES[block["dash"]]
    return (
        f'<a:ln {namespaces} w="{_emu(block["outlineWidth"])}">{fill}'
        + (f'<a:prstDash val="{dash}"/>' if dash != "solid" else "")
        + f"{ends}</a:ln>"
    )


def _shadow(block: dict, namespaces: str = "") -> str:
    """DrawingML's drop shadow, as the page draws it, which turns with what
    casts it; none without one."""
    shadow = block["shadow"]
    if not shadow:
        return ""
    distance = _emu(math.hypot(shadow["x"], shadow["y"]))
    direction = math.degrees(math.atan2(shadow["y"], shadow["x"]))
    return (
        f'<a:effectLst {namespaces}><a:outerShdw blurRad="{_emu(shadow["blur"])}"'
        f' dist="{distance}" dir="{round(direction * 60_000)}" algn="tl"'
        ' rotWithShape="1"><a:srgbClr val="000000">'
        f'<a:alpha val="{round(shadow["opacity"] * 100_000)}"/></a:srgbClr>'
        "</a:outerShdw></a:effectLst>"
    )


def _turn(block: dict) -> dict[str, str]:
    """DrawingML's ``a:xfrm`` attributes that turn and flip it as the block is."""
    turn = {"rot": str(round(block["rotation"] * 60_000))} if block["rotation"] else {}
    return (
        turn
        | ({"flipH": "1"} if block["flipHorizontal"] else {})
        | ({"flipV": "1"} if block["flipVertical"] else {})
    )


def _xfrm(block: dict, cx: int, cy: int) -> str:
    """DrawingML's frame ``cx`` by ``cy``, turned and flipped as the block is."""
    turn = "".join(f' {name}="{value}"' for name, value in _turn(block).items())
    return f'<a:xfrm{turn}><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'


def _shadowed(shadow: dict, svg: str) -> str:
    """SVG ``svg`` casting the page's ``shadow``."""
    return (
        '<filter id="shadow" x="-50%" y="-50%" width="200%" height="200%">'
        f'<feDropShadow dx="{shadow["x"]}" dy="{shadow["y"]}"'
        f' stdDeviation="{shadow["blur"] / 2}" flood-color="#000"'
        f' flood-opacity="{shadow["opacity"]}"/></filter>'
        f'<g filter="url(#shadow)">{svg}</g>'
    )


def _picture_frame(look: dict) -> dict | None:
    """A picture's border, transparency and shadow as SVG around it, for the
    PDF, whose template knows its size only once it has laid it out: the
    picture is ``{href}``, ``{w}`` by ``{h}`` px, and ``inset``, ``right``
    and ``bottom`` say how far past it the border and shadow reach. ``None``
    for a picture drawn as it is."""
    border, shadow = look["outline"], look["shadow"]
    if not (border or shadow or look["fillOpacity"] < 1):
        return None
    half = look["outlineWidth"] / 2 if border else 0
    svg = (
        '<image href="{href}" width="{w}" height="{h}" preserveAspectRatio="none"'
        f' opacity="{look["fillOpacity"]}"/>'
    )
    if shadow:
        svg = _shadowed(shadow, svg)
    if border:
        dashes = f' stroke-dasharray="{look["dashes"]}"' if look["dashes"] else ""
        svg += (
            f'<rect width="{{w}}" height="{{h}}" fill="none" stroke="{border}"'
            f' stroke-width="{look["outlineWidth"]:g}"{dashes}/>'
        )
    reach = (
        (shadow["x"] + shadow["blur"], shadow["y"] + shadow["blur"])
        if shadow
        else (0, 0)
    )
    return {
        "svg": svg,
        "inset": half,
        "right": max(half, reach[0]),
        "bottom": max(half, reach[1]),
    }


def _shape_svg(shape: dict) -> dict:
    """A drawn shape as the page's SVG: each path filled and outlined as its
    format says, an open shape its outline alone, in the fill's color where
    it has no outline, and a line's arrowheads. It reaches as far as all it
    draws does, which a callout's pointer takes past the shape's box, and its
    shadow further. Turning it is the page's."""
    fill = None if shape["open"] else shape.get("fill")
    stroke = shape.get("outline") or (shape.get("fill") if shape["open"] else None)
    weight = shape["outlineWidth"]

    def paint(mode: str) -> str:
        if not fill or mode == "none":
            return "none"
        if mode not in _SHADES:
            return fill
        share, toward = _SHADES[mode]
        return "#" + "".join(
            f"{round(int(fill[i : i + 2], 16) * share + toward * (1 - share)):02x}"
            for i in (1, 3, 5)
        )

    line = f' stroke-width="{weight:g}" stroke-linejoin="round"' + (
        f' stroke-dasharray="{shape["dashes"]}"' if shape["dashes"] else ""
    )
    paths = "".join(
        f'<path d="{html.escape(path["d"])}" fill="{paint(path["fill"])}"'
        f' fill-opacity="{shape["fillOpacity"]}"'
        f' stroke="{stroke if path["stroke"] and stroke else "none"}"{line}/>'
        for path in shape["paths"]
    ) + "".join(
        f'<path d="{html.escape(marker["d"])}"'
        + (
            f' fill="{stroke}" stroke="none"/>'
            if marker["paint"] == "fill"
            else f' fill="none" stroke="{stroke}" stroke-width="{weight:g}"/>'
        )
        for marker in ((shape.get("markers") or []) if stroke else [])
    )
    box = shape["bounds"]
    left, top = box["x"], box["y"]
    right, bottom = left + box["width"], top + box["height"]
    if shadow := shape["shadow"]:
        paths = _shadowed(shadow, paths)
        right += shadow["x"] + shadow["blur"]
        bottom += shadow["y"] + shadow["blur"]
    width, height = right - left, bottom - top
    return {
        "data": '<svg xmlns="http://www.w3.org/2000/svg"'
        f' viewBox="{left} {top} {width} {height}" width="{width}" height="{height}">'
        f"{paths}</svg>",
        "left": left,
        "top": top,
        "width": width,
        "height": height,
    }


#: No guild's uploads are this one's, so every picture keeps its own address
#: rather than being rewritten as a file inside an export archive.
_NO_ARCHIVE = -1


def editor_markdown(content: Any, *, reading: bool = False) -> str:
    """An editor state as Markdown text alone: no title, no stamp, no archive.

    ``reading`` lays columns out one after another and leaves drawings out,
    for a reader that wants the words in order rather than the page.
    """
    blocks, _assets = blocks_from_editor_state(content, guild_id=_NO_ARCHIVE)
    if reading:
        blocks = _in_line(blocks)
    if not blocks:
        return ""
    return _markdown_text({"blocks": blocks}, escape=False).strip()


def render_markdown(data: dict, read_blob: ReadBlob) -> tuple[bytes, str, str | None]:
    """Emit Markdown. With referenced assets: a zip of ``{stem}.md`` +
    ``assets/``, image refs rewritten to the relative paths. Returns
    (content, content_type, filename_override)."""
    stem = str(data.get("stem") or "document")
    md = _markdown_text(data)
    # A list's picture bullet is not among them: Markdown has one bullet.
    assets = [a for a in data.get("assets") or [] if f"assets/{a['name']}" in md]
    if not assets:
        return md.encode("utf-8"), "text/markdown; charset=utf-8", None

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{stem}.md", md)
        for asset in assets:
            try:
                content = read_blob(asset["key"])
            except Exception:
                # A referenced image that's gone from storage must not fail
                # the whole export — the .md keeps its (dangling) ref, same
                # as the document itself would show a broken image.
                continue
            archive.writestr(f"assets/{asset['name']}", content)
    return buffer.getvalue(), "application/zip", f"{stem}.zip"


def _page_title(data: dict) -> str:
    """The name a file heads its page with, unless its body opens with a
    title of its own."""
    blocks = data.get("blocks") or []
    if blocks and blocks[0].get("type") == "title":
        return ""
    return str(data.get("title") or "").strip()


def _markdown_text(data: dict, *, escape: bool = True) -> str:
    """The Markdown of a document, its words escaped where Markdown would
    read them as its own marks, or with ``escape`` false written as they are,
    for a caller whose words may hold Markdown of their own."""
    lines = markdown_stamp(data)
    title = _page_title(data)
    if title:
        lines.append(f"# {title}")
        lines.append("")
    blocks = data.get("blocks") or []
    notes = [each for each in _dicts(blocks) if "footnote" in each]
    for number, note in enumerate(notes, start=1):
        note["number"] = number
    for block in blocks:
        rendered = _md_block(block, escape=escape)
        if rendered:
            lines.extend(rendered)
            lines.append("")
    for note in notes:
        # What goes on after its first line is indented under it, the lines
        # within one block (a line break, code) too.
        written = "\n\n".join(
            "\n".join(rendered)
            for block in note["footnote"]
            if (rendered := _md_block(block, escape=escape))
        ).split("\n")
        # Two spaces at the end of a line are its break.
        lines.append(f"[^{note['number']}]: {written[0]}")
        lines.extend(f"    {line}" if line else "" for line in written[1:])
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _md_block(block: dict, indent: str = "", *, escape: bool) -> list[str]:
    btype = block.get("type")
    if btype == "paragraph" and not block.get("runs"):
        # Markdown reads blank lines as one.
        return []
    if btype == "heading":
        # Document title is H1; shift content headings down one level.
        level = min(int(block.get("level") or 1) + 1, 6)
        return [f"{'#' * level} {_md_runs(block.get('runs') or [], escape=escape)}"]
    if btype == "title":
        # Markdown has no title but a heading; a subtitle is a line of its own.
        return [f"# {_md_runs(block.get('runs') or [], escape=escape)}"]
    if btype == "quote":
        return [f"> {_md_runs(block.get('runs') or [], escape=escape)}"]
    if btype == "callout":
        # Obsidian's callout, which GitHub reads as an alert. A folded one
        # carries Obsidian's fold marker; a page or a Word file shows it open.
        fold = "-" if block.get("collapsed") else ""
        lines = [f"> [!{block.get('variant') or 'note'}]{fold}"]
        for index, inner in enumerate(block.get("blocks") or []):
            if index:
                lines.append(">")
            lines.extend(
                f"> {line}" if line else ">" for line in _md_block(inner, escape=escape)
            )
        return lines
    if btype == "columns":
        # Pandoc's fenced divs: plain markdown has no columns of its own.
        lines = [":::: {.columns}"]
        widths = block.get("widths") or []
        for index, column in enumerate(block.get("columns") or []):
            width = widths[index] if index < len(widths) else 0
            lines.append(f'::: {{.column width="{width}%"}}')
            for inner_index, inner in enumerate(column):
                if inner_index:
                    lines.append("")
                lines.extend(_md_block(inner, escape=escape))
            lines.append(":::")
        lines.append("::::")
        return lines
    if btype == "code":
        return _md_fenced(block.get("language") or "", block.get("text") or "")
    if btype == "drawing":
        # The editor's own form: the scene in a fence tagged ``excalidraw``.
        return _md_fenced("excalidraw", block.get("data") or "")
    if btype == "shape":
        # Markdown has no shapes: the words in one stand in for it, or with
        # none, its alt text.
        lines: list[str] = []
        words = block.get("blocks") or []
        if not words and block.get("alt"):
            words = [{"type": "paragraph", "runs": [{"text": block["alt"]}]}]
        for index, inner in enumerate(words):
            if index:
                lines.append("")
            lines.extend(_md_block(inner, escape=escape))
        return lines
    if btype == "hr":
        return ["---"]
    if btype in ("pagebreak", "headerfooter"):
        # Markdown has no pages; the heading after it says where one began.
        return []
    if btype == "image":
        alt = _md_escape(block.get("alt") or "")
        to = f"assets/{block['asset']}" if block.get("asset") else ""
        shown = f"![{alt}]({to or '<' + (block.get('url') or '') + '>'})"
        if words := block.get("caption"):
            caption = _md_runs([{"text": words, "italic": True}], escape=escape)
            return [shown, "", caption]
        return [shown]
    if btype == "list":
        return _md_list(block, indent, escape=escape)
    if btype == "table":
        return _md_table(block, escape=escape)
    return [f"{indent}{_md_runs(block.get('runs') or [], escape=escape)}"]


def _md_fenced(info: str, text: str) -> list[str]:
    """A fenced block, its fence longer than any run of backticks inside."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return [f"{fence}{info}", text, fence]


def _md_list(block: dict, indent: str = "", *, escape: bool) -> list[str]:
    lines: list[str] = []
    for index, item in enumerate(block.get("items") or [], start=block.get("start", 1)):
        mark = ")" if block.get("paren") else "."
        marker = f"{index}{mark}" if block.get("ordered") else "-"
        box = ""
        if block.get("checklist"):
            box = "[x] " if item.get("checked") else "[ ] "
        words = _md_runs(item.get("runs") or [], escape=escape)
        lines.append(f"{indent}{marker} {box}{words}")
        # A list inside an item starts where the item's words do.
        for nested in item.get("children") or []:
            lines.extend(
                _md_list(nested, indent + " " * (len(marker) + 1), escape=escape)
            )
    return lines


def _md_table(block: dict, *, escape: bool) -> list[str]:
    """A table, its header the table's own header row: markdown needs one, so
    a table without one is given an empty one rather than its first row."""
    rows = block.get("rows") or []
    if not rows:
        return []
    if block.get("spans"):
        return _md_merged_table(block, escape=escape)
    width = max(len(r) for r in rows)

    def cells(row: list) -> str:
        padded = list(row) + [[]] * (width - len(row))
        # Escape pipes AFTER rendering (a raw | in cell text would split the
        # column); _md_escape would also mangle the link syntax just emitted.
        rendered = (
            _md_runs(c, escape=escape).replace("\n", " ").replace("|", "\\|")
            for c in padded
        )
        return "| " + " | ".join(rendered) + " |"

    head = 1 if block.get("header_rows") else 0
    lines = [cells(rows[0] if head else []), _md_divider(block, width)]
    lines.extend(cells(row) for row in rows[head:])
    return lines


def _md_divider(block: dict, width: int) -> str:
    """The line under a table's header, giving a column the alignment that
    every paragraph with words in its cells below the header has, its own or
    else its cell's: markdown aligns a column, never a cell, and never up or
    down."""
    rows = block.get("rows") or []
    styles = block.get("styles")
    paragraphs = block.get("cell_paragraphs")
    head = block.get("header_rows") or 0
    grid = _grid(block.get("spans") or [[[1, 1]] * len(row) for row in rows])
    found: list[set[str]] = [set() for _ in range(width)]
    for r, line in enumerate(grid[head:], start=head):
        for c, owner in enumerate(line):
            # A cell counts once: in the row and the column it starts in.
            if owner is None or owner[0] != r or (c and line[c - 1] == owner):
                continue
            runs = rows[r][owner[1]]
            cell = styles[r][owner[1]] if styles else {}
            own = paragraphs[r][owner[1]] if paragraphs else [{}]
            found[c].update(
                p.get("align") or cell.get("align") or "left"
                for p, words in zip(
                    own, _paragraphs(runs) if paragraphs else [runs], strict=True
                )
                if _plain_text(words).strip()
            )
    marks = {"center": ":---:", "right": "---:"}
    aligned = (marks.get(a.pop(), "---") if len(a) == 1 else "---" for a in found)
    return "|" + "|".join(f" {mark} " for mark in aligned) + "|"


def _md_merged_table(block: dict, *, escape: bool) -> list[str]:
    """A table with merged cells, in MultiMarkdown's table syntax.

    Plain markdown has no merged cell, so this uses the extension that does:
    a cell spanning columns is followed by one extra ``|`` per column it
    takes (``| wide ||``), and a position covered by the cell above holds
    ``^^``. A reader that does not know the syntax still sees every cell's
    words, in order.
    """
    rows = block.get("rows") or []
    grid = _grid(block["spans"])
    width = int(block.get("width") or 0)

    def text(r: int, c: int) -> str:
        cell = _md_runs(rows[r][c], escape=escape)
        return cell.replace("\n", " ").replace("|", "\\|").strip()

    head = bool(block.get("header_rows"))
    lines = [] if head else ["|" + " |" * width, _md_divider(block, width)]
    for r, line in enumerate(grid):
        parts: list[str] = []
        column = 0
        while column < width:
            owner = line[column] if column < len(line) else None
            if owner is None:
                parts.append("| ")
                column += 1
                continue
            if owner[0] != r:
                parts.append("| ^^ ")
                column += 1
                continue
            colspan = block["spans"][owner[0]][owner[1]][0]
            parts.append(f"| {text(*owner)} " + "|" * (colspan - 1))
            column += colspan
        lines.append("".join(parts) + "|")
        if r == 0 and head:
            lines.append(_md_divider(block, width))
    return lines


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("[", "\\[").replace("]", "\\]")


#: What Markdown reads as its own marks wherever they are…
_MD_MARKS = re.compile(r"([\\`*_\[\]<~])")
#: …and at a line's start, where these open a block (a heading, a quote, a
#: list, a rule) rather than read as words.
_MD_LINE_MARKS = re.compile(r"^(\s*)(?:([#>+=-])|(\d+)([.)])(?=\s|$))", re.MULTILINE)


def _md_line_start(match: re.Match[str]) -> str:
    indent, mark, number, dot = match.groups()
    return f"{indent}\\{mark}" if mark else f"{indent}{number}\\{dot}"


def _md_runs(runs: list[dict], *, escape: bool) -> str:
    """Runs as Markdown, the words escaped where Markdown would read them as
    its own marks unless ``escape`` is false."""
    parts: list[str] = []
    for run in runs or []:
        if "picture" in run:
            parts.extend(_md_block(run["picture"], escape=escape))
            continue
        if "footnote" in run:
            parts.append(f"[^{run['number']}]")
            continue
        text = run.get("text") or ""
        if not text and "field" in run:
            continue
        if text == "\n":
            parts.append("  \n")
            continue
        if run.get("code"):
            # A backtick inside code needs the double-backtick spaced form.
            text = f"`` {text} ``" if "`" in text else f"`{text}`"
        else:
            if escape:
                text = _MD_MARKS.sub(r"\\\1", text)
            if run.get("bold") and run.get("italic"):
                text = f"***{text}***"
            elif run.get("bold"):
                text = f"**{text}**"
            elif run.get("italic"):
                text = f"*{text}*"
            if run.get("strike"):
                text = f"~~{text}~~"
            # Markdown has no mark of its own for these. A file takes HTML's,
            # which most readers draw; words for a reader of their own don't.
            if escape and run.get("subscript"):
                text = f"<sub>{text}</sub>"
            elif escape and run.get("superscript"):
                text = f"<sup>{text}</sup>"
        if run.get("link"):
            text = f"[{text}](<{run['link']}>)"
        parts.append(text)
    text = "".join(parts)
    return _MD_LINE_MARKS.sub(_md_line_start, text) if escape else text


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------


def _px(value: str) -> float | None:
    """A CSS font size in px, from px or pt."""
    for unit, scale in (("px", 1.0), ("pt", 1 / 0.75)):
        if value.endswith(unit):
            try:
                return float(value[: -len(unit)]) * scale
            except ValueError:
                return None
    return None


# The editor's CSS pixel in a Word file: its 16px text is Word's 11pt Normal,
# so whatever it sizes in pixels (a picture, a column, a run's font) keeps its
# size beside the text.
_PX_TO_PT = 11 / 16

# The editor's link color.
_LINK_COLOR = "2563EB"

# The cell's text defaults a run takes where it sets none of its own.
_TEXT_DEFAULTS = (
    "bold",
    "italic",
    "underline",
    "strike",
    "color",
    "colorTheme",
    "fontSize",
)


def _over(defaults: dict, run: dict) -> dict:
    """``run`` with ``defaults`` where it sets none of its own. A color of its
    own is not the default's theme color."""
    if "color" in run:
        defaults = {k: v for k, v in defaults.items() if k != "colorTheme"}
    return {**defaults, **run}


#: Word's styles a theme sets, each with its font's role and its color's;
#: ``None`` for the text color.
_THEMED_STYLES: dict[str, tuple[str, str | None]] = {
    "Normal": ("body", None),
    "Title": ("heading", "primary"),
    "Subtitle": ("body", "secondary"),
    "Heading 1": ("heading", "primary"),
    "Heading 2": ("heading", "primary"),
    **{f"Heading {level}": ("heading", None) for level in range(3, 7)},
}

# A border's line style as Word's line and width, in eighths of a point.
_DOCX_BORDER = {
    "thin": ("single", 6),
    "medium": ("single", 12),
    "thick": ("single", 18),
    "dashed": ("dashed", 6),
    "dotted": ("dotted", 6),
    "double": ("double", 6),
    "none": ("nil", 0),
}


#: What Word calls each part of a table style but the whole.
_WORD_TABLE_PARTS = {
    "columnStripe": "band1Vert",
    "rowStripe": "band1Horz",
    "headerRow": "firstRow",
    "totalRow": "lastRow",
    "firstColumn": "firstCol",
    "lastColumn": "lastCol",
}


def _tint(color: str, amount: float) -> str:
    """``#rrggbb`` mixed toward white by ``amount``, as Word spells a color."""
    channels = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return "".join(f"{round(c + (255 - c) * amount):02X}" for c in channels)


#: What Word's schema puts after a section's columns.
_AFTER_COLUMNS = (
    "w:formProt",
    "w:vAlign",
    "w:noEndnote",
    "w:titlePg",
    "w:textDirection",
    "w:bidi",
    "w:rtlGutter",
    "w:docGrid",
    "w:printerSettings",
    "w:sectPrChange",
)

#: What Word's section schema puts after where its page numbers start.
_AFTER_PAGE_NUMBERS = ("w:cols", *_AFTER_COLUMNS)

#: What python-docx sets on a paragraph that Word's schema puts after its
#: borders and shading.
_AFTER_SHADING = (
    "w:tabs",
    "w:spacing",
    "w:ind",
    "w:jc",
    "w:outlineLvl",
    "w:rPr",
    "w:sectPr",
)


def _set_paragraph_look(
    paragraph: Any, *, fill: str | None = None, rule: dict[str, str] | None = None
) -> None:
    """A paragraph's shading and its edges' lines (``{side: color}``), each
    put where Word's schema orders it."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    ppr = paragraph._p.get_or_add_pPr()
    if rule:
        borders = OxmlElement("w:pBdr")
        for side, color in rule.items():
            line = OxmlElement(f"w:{side}")
            for key, value in (("val", "single"), ("sz", "6"), ("space", "4")):
                line.set(qn(f"w:{key}"), value)
            line.set(qn("w:color"), color)
            borders.append(line)
        ppr.insert_element_before(borders, "w:shd", *_AFTER_SHADING)
    if fill:
        shading = OxmlElement("w:shd")
        shading.set(qn("w:val"), "clear")
        shading.set(qn("w:color"), "auto")
        shading.set(qn("w:fill"), fill)
        ppr.insert_element_before(shading, *_AFTER_SHADING)


def render_docx(
    data: dict, read_blob: ReadBlob, fonts: dict[str, dict[bool, bytes]] | None = None
) -> bytes:
    """A document as a Word file. ``fonts`` holds, by name, the regular and
    bold cuts of the fonts a reader may not have (the app's own, a brand's
    upload); those the file names are embedded in it."""
    import docx
    from docx.blkcntnr import BlockItemContainer
    from docx.enum.section import WD_ORIENT, WD_SECTION
    from docx.enum.style import WD_STYLE_TYPE
    from docx.enum.table import WD_ALIGN_VERTICAL
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls, qn
    from docx.shared import Emu, Pt, RGBColor, Twips
    from docx.text.paragraph import Paragraph

    document = docx.Document()
    alignments = {
        "left": WD_ALIGN_PARAGRAPH.LEFT,
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
        "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
    }
    theme = data.get("theme")
    if theme:
        _set_theme(document, theme)
    stamp_docx(document, data)
    document.core_properties.title = str(data.get("title") or "").strip()
    title = _page_title(data)
    if title:
        document.add_heading(title, level=0)
    section = document.sections[0]
    page = data.get("page") or {}
    if size := page.get("pgSz"):
        section.page_width, section.page_height = Twips(size["w"]), Twips(size["h"])
        if size.get("orient"):
            section.orientation = WD_ORIENT.LANDSCAPE
    for side, margin in (page.get("pgMar") or {}).items():
        setattr(section, f"{side}_margin", Twips(margin))
    if page.get("autoHyphenation"):
        tab_stop = document.settings.element.find(qn("w:defaultTabStop"))
        tab_stop.addnext(OxmlElement("w:autoHyphenation"))
        # Words break by the rules of their language.
        for lang in document.styles.element.iter(qn("w:lang")):
            lang.set(qn("w:val"), data.get("lang") or "en")
    # The width and height the page's text runs, which a picture is never
    # past.
    text_width = Emu(
        int(section.page_width or 0)
        - int(section.left_margin or 0)
        - int(section.right_margin or 0)
    )
    text_height = Emu(
        int(section.page_height or 0)
        - int(section.top_margin or 0)
        - int(section.bottom_margin or 0)
    )
    # Where blocks are being written: the text, or a header or a footer.
    story: Any = document
    body = document.element.body
    numbering = document.part.numbering_part.element

    def in_theme(element: Any, kept: str | None, prefix: str = "theme") -> None:
        """Have the color ``element`` gives follow the document's theme,
        where it is ``kept`` as one of the theme's and Word has it."""
        for name, value in word_theme_color(kept, prefix).items() if theme else ():
            element.set(qn(f"w:{name}"), value)

    def add_runs(paragraph, runs: list[dict], room: Emu = text_width) -> None:
        """``runs`` at the end of ``paragraph``, a picture among them no wider
        than ``room``."""
        for run in runs or []:
            if "picture" in run:
                add_picture(paragraph, run["picture"], room)
                continue
            if "footnote" in run:
                add_footnote(paragraph, run["footnote"])
                continue
            text = run.get("text") or ""
            if text == "\n":
                paragraph.add_run().add_break(WD_BREAK.LINE)
                continue
            r = paragraph.add_run(text)
            # Off is said too: a table's style may have it on.
            r.bold = run.get("bold")
            r.italic = bool(run.get("italic")) or None
            r.font.strike = bool(run.get("strike")) or None
            r.underline = bool(run.get("underline")) or None
            # One element holds both, so only the one a run has is set.
            if run.get("subscript"):
                r.font.subscript = True
            elif run.get("superscript"):
                r.font.superscript = True
            if run.get("font"):
                r.font.name = run["font"]
            if run.get("fontSize"):
                r.font.size = Pt(run["fontSize"] * _PX_TO_PT)
            if run.get("code"):
                r.font.name = "Consolas"
            if run.get("color"):
                r.font.color.rgb = RGBColor.from_string(run["color"][1:].upper())
                in_theme(r._r.rPr.find(qn("w:color")), run.get("colorTheme"))
            if run.get("highlight"):
                # Word's own highlight is a handful of named colors; a shade
                # behind the run is any.
                shade = OxmlElement("w:shd")
                shade.set(qn("w:val"), "clear")
                shade.set(qn("w:fill"), run["highlight"][1:].upper())
                in_theme(shade, run.get("highlightTheme"), "themeFill")
                r._r.get_or_add_rPr().append(shade)
            if run.get("link"):
                # The run moves into a hyperlink to its target, drawn as Word
                # draws one: underlined, in the link color unless it has one.
                r.underline = True
                if not run.get("color"):
                    r.font.color.rgb = RGBColor.from_string(_LINK_COLOR)
                link = OxmlElement("w:hyperlink")
                link.set(
                    qn("r:id"),
                    paragraph.part.relate_to(
                        run["link"], RELATIONSHIP_TYPE.HYPERLINK, is_external=True
                    ),
                )
                r._r.addprevious(link)
                link.append(r._r)
            if "field" in run:
                add_field(r, run)

    footnotes: Any = None

    def add_footnote(paragraph: Any, blocks: list[dict]) -> None:
        """A footnote's number at the end of ``paragraph``, and ``blocks`` as
        its words."""
        nonlocal footnotes, story
        if footnotes is None:
            footnotes = _add_footnotes(document)
        # The first two are the lines over a page's.
        number = len(footnotes.element) - 1
        note = OxmlElement("w:footnote", {qn("w:id"): str(number)})
        footnotes.element.append(note)
        outer: Any = story
        story = cast(Any, BlockItemContainer(note, footnotes))
        for block in _in_line(blocks):
            add_block(block)
        if len(note) == 0 or note[-1].tag == qn("w:tbl"):
            story.add_paragraph()
        if note[0].tag != qn("w:p"):
            note.insert(0, OxmlElement("w:p"))
        for each in story.paragraphs:
            if each._p.style is None:
                each.style = _FOOTNOTE_TEXT
        first = story.paragraphs[0]
        mark, space = first.add_run(style=_FOOTNOTE_REFERENCE), first.add_run(" ")
        mark._r.append(OxmlElement("w:footnoteRef"))
        at = 0 if first._p.pPr is None else 1
        first._p.insert(at, mark._r)
        first._p.insert(at + 1, space._r)
        story = outer
        reference = OxmlElement("w:footnoteReference", {qn("w:id"): str(number)})
        paragraph.add_run(style=_FOOTNOTE_REFERENCE)._r.append(reference)

    def add_field(r: Any, run: dict) -> None:
        """What ``run`` stands for as Word's own field, which Word updates, in
        the run's look."""
        name = run["field"]
        code = (
            f'DATE \\@ "{run["format"].replace(chr(34), "")}"'
            if name == "DATE"
            else name
        )
        if name == "DATE" and run["lang"]:
            lang = OxmlElement("w:lang")
            lang.set(qn("w:val"), run["lang"])
            r._r.get_or_add_rPr().append(lang)
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), f" {code} \\* MERGEFORMAT ")
        if name == "FILENAME":
            r.text = str(data.get("title") or "")
        elif name != "DATE":
            r.text = "1"
        r._r.addprevious(field)
        field.append(r._r)

    def spaced(paragraph, block: dict, left: float = 0):
        """``paragraph`` in its block's own spacing and alignment, where it
        sets any: Word keeps a line spacing as a multiple, as the editor
        does. Its left indent is on top of ``left``, its style's, in points."""
        if block.get("align") in alignments:
            paragraph.alignment = alignments[block["align"]]
        spacing = block.get("spacing") or {}
        fmt = paragraph.paragraph_format
        if "line" in spacing:
            fmt.line_spacing = spacing["line"]
        if "before" in spacing:
            fmt.space_before = Pt(spacing["before"] * _PX_TO_PT)
        if "after" in spacing:
            fmt.space_after = Pt(spacing["after"] * _PX_TO_PT)
        if "left" in spacing:
            fmt.left_indent = Pt(left + spacing["left"] * _PX_TO_PT)
        if "right" in spacing:
            fmt.right_indent = Pt(spacing["right"] * _PX_TO_PT)
        return paragraph

    def own_level(style: str) -> tuple[Any, Any]:
        """A new list of ``style``'s, and a copy of the style's level, its
        indents kept, for the list to override."""
        num_id = document.styles[style].element.pPr.numPr.numId.val
        abstract = numbering.num_having_numId(num_id).abstractNumId.val
        (level,) = numbering.xpath(
            f'./w:abstractNum[@w:abstractNumId="{abstract}"]/w:lvl[@w:ilvl="0"]'
        )
        return numbering.add_num(abstract), deepcopy(level)

    def restarted(style: str, start: int, number_format: str | None) -> int:
        """A new count of ``style``'s numbered list, from ``start``, so each list
        numbers its own items rather than going on from the last; in the
        format the list chose, where it chose one."""
        num, level = own_level(style)
        override = num.add_lvlOverride(ilvl=0)
        override.add_startOverride(start)
        if number_format:
            level.find(qn("w:numFmt")).set(
                qn("w:val"), _WORD_NUMBER_FORMATS[number_format]
            )
            override.append(level)
        return num.numId

    picture_bullets: dict[str, str | None] = {}

    def picture_bullet(asset: str) -> str | None:
        """The id of ``asset``'s picture among the file's picture bullets, as
        tall as its text; ``None`` for one Word can't show."""
        if asset not in picture_bullets:
            picture_bullets[asset] = None
            part = document.part.numbering_part
            try:
                image = part.package.get_or_add_image_part(
                    io.BytesIO(read_blob(name_to_key[asset]))
                )
                width, height = image.image.px_width, image.image.px_height
                scale = 12 / max(width, height)
            except Exception:
                return None
            bullet_id = str(len(numbering.findall(qn("w:numPicBullet"))))
            relation = part.relate_to(image, RELATIONSHIP_TYPE.IMAGE)
            # They come first in the part.
            numbering.insert(
                int(bullet_id),
                parse_xml(
                    f"<w:numPicBullet {nsdecls('w', 'r')}"
                    ' xmlns:v="urn:schemas-microsoft-com:vml"'
                    ' xmlns:o="urn:schemas-microsoft-com:office:office"'
                    f' w:numPicBulletId="{bullet_id}"><w:pict>'
                    f'<v:shape id="bullet{bullet_id}" o:bullet="t"'
                    f' style="width:{width * scale:g}pt;height:{height * scale:g}pt">'
                    f'<v:imagedata r:id="{relation}" o:title=""/></v:shape>'
                    "</w:pict></w:numPicBullet>"
                ),
            )
            picture_bullets[asset] = bullet_id
        return picture_bullets[asset]

    def bulleted(style: str, bullet: dict) -> int | None:
        """A list in ``style`` with a bullet of its own; ``None`` for a
        picture that can't be one, which leaves the style's."""
        picture = None
        if "asset" in bullet and (picture := picture_bullet(bullet["asset"])) is None:
            return None
        num, level = own_level(style)
        text = level.find(qn("w:lvlText"))
        if picture is not None:
            pointer = OxmlElement("w:lvlPicBulletId")
            pointer.set(qn("w:val"), picture)
            text.addnext(pointer)
        else:
            text.set(qn("w:val"), bullet["symbol"])
            # The style's font, Symbol, draws its characters as others.
            fonts = level.find(f"{qn('w:rPr')}/{qn('w:rFonts')}")
            for name in list(fonts.attrib):
                del fonts.attrib[name]
            for name in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
                fonts.set(qn(name), "Segoe UI Symbol")
        num.add_lvlOverride(ilvl=0).append(level)
        return num.numId

    def add_list(block: dict, level: int = 0) -> None:
        # Word's list styles go three deep, each a quarter inch further in.
        depth = f" {min(level + 1, 3)}" if level else ""
        style = ("List Number" if block.get("ordered") else "List Bullet") + depth
        num_id = (
            restarted(style, block.get("start", 1), block.get("number_format"))
            if block.get("ordered")
            else bulleted(style, block["bullet"])
            if block.get("bullet")
            else None
        )
        for item in block.get("items") or []:
            if block.get("checklist"):
                # A box in place of the bullet.
                left = 18 * (level + 1)
                paragraph = story.add_paragraph(style="List Paragraph")
                paragraph.paragraph_format.left_indent = Pt(left)
                paragraph.add_run("☑ " if item.get("checked") else "☐ ")
            else:
                left = 18 * min(level + 1, 3)
                paragraph = story.add_paragraph(style=style)
            spaced(paragraph, item, left)
            if num_id is not None:
                num_pr = paragraph._p.get_or_add_pPr().get_or_add_numPr()
                num_pr.get_or_add_ilvl().val = 0
                num_pr.get_or_add_numId().val = num_id
            add_runs(paragraph, item.get("runs") or [])
            for nested in item.get("children") or []:
                add_list(nested, level + 1)

    name_to_key = {a["name"]: a["key"] for a in (data.get("assets") or [])}

    def set_columns(section, widths: list[int] | None) -> None:
        """Lay a section out in columns at these percentage widths, or back
        in one column with ``None``."""
        sect_pr = section._sectPr
        for existing in sect_pr.findall(qn("w:cols")):
            sect_pr.remove(existing)
        cols = OxmlElement("w:cols")
        if not widths:
            cols.set(qn("w:num"), "1")
            sect_pr.insert_element_before(cols, *_AFTER_COLUMNS)
            return
        gap = 360  # twips: a quarter inch between columns
        # Lengths are EMUs; a twip is 635 of them.
        page = int(section.page_width or 0) - int(section.left_margin or 0)
        page -= int(section.right_margin or 0)
        usable = max(1, page // 635 - gap * (len(widths) - 1))
        total = sum(widths) or 1
        cols.set(qn("w:num"), str(len(widths)))
        cols.set(qn("w:space"), str(gap))
        cols.set(qn("w:equalWidth"), "0")
        for width in widths:
            col = OxmlElement("w:col")
            col.set(qn("w:w"), str(max(1, int(usable * width / total))))
            col.set(qn("w:space"), str(gap))
            cols.append(col)
        sect_pr.insert_element_before(cols, *_AFTER_COLUMNS)

    def add_section() -> Any:
        """A section on the same page, its headers, footers and page numbers
        going on from the first's."""
        section = document.add_section(WD_SECTION.CONTINUOUS)
        section.different_first_page_header_footer = False
        for numbers in section._sectPr.findall(qn("w:pgNumType")):
            section._sectPr.remove(numbers)
        return section

    def add_columns(block: dict) -> None:
        """Columns as Word's own: a continuous section in as many columns as
        the page had, each column's blocks ended by a column break, then a
        section back in one column for what follows."""
        columns = block.get("columns") or []
        widths = list(block.get("widths") or [])
        if len(widths) != len(columns):
            widths = [1] * len(columns)
        set_columns(add_section(), widths)
        for index, column in enumerate(columns):
            for inner in _in_line(column):
                add_block(inner)
            if index < len(columns) - 1:
                story.add_paragraph().add_run().add_break(WD_BREAK.COLUMN)
        set_columns(add_section(), None)

    def draw_box(
        tc_pr, style: dict, borders_in: Any = None, tag: str = "w:tcBorders"
    ) -> None:
        """A look's lines and its fill, in a cell's properties; its lines in
        ``borders_in`` where that is given."""
        if border := style.get("border"):
            borders = OxmlElement(tag)
            for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
                if side not in border:
                    continue
                kind, size = _DOCX_BORDER[border[side]["style"]]
                line = OxmlElement(f"w:{side}")
                line.set(qn("w:val"), kind)
                line.set(qn("w:sz"), str(size))
                line.set(qn("w:space"), "0")
                line.set(qn("w:color"), border[side]["color"][1:])
                in_theme(line, border[side].get("colorTheme"))
                borders.append(line)
            (tc_pr if borders_in is None else borders_in).append(borders)
        if style.get("fill"):
            shading = OxmlElement("w:shd")
            shading.set(qn("w:val"), "clear")
            shading.set(qn("w:color"), "auto")
            shading.set(qn("w:fill"), style["fill"][1:])
            in_theme(shading, style.get("fillTheme"), "themeFill")
            tc_pr.append(shading)

    def word_table_style(spec: dict) -> Any:
        """A table style as one of Word's own, under the name the editor shows
        it by, added the first time a table is in it."""
        name = spec["name"].replace("-", " ").capitalize()
        if name in document.styles:
            return document.styles[name]
        added = document.styles.add_style(name, WD_STYLE_TYPE.TABLE)
        added.base_style = document.styles["Normal Table"]
        element = added.element
        for part, look in spec["parts"].items():
            whole = part == "whole"
            holder = element
            if not whole:
                holder = OxmlElement("w:tblStylePr")
                holder.set(qn("w:type"), _WORD_TABLE_PARTS[part])
                element.append(holder)
            if look.get("bold") or look.get("color"):
                words = OxmlElement("w:rPr")
                if look.get("bold"):
                    words.append(OxmlElement("w:b"))
                if look.get("color"):
                    color = OxmlElement("w:color")
                    color.set(qn("w:val"), look["color"][1:])
                    in_theme(color, look.get("colorTheme"))
                    words.append(color)
                holder.append(words)
            table_pr = None
            if whole:
                table_pr = OxmlElement("w:tblPr")
                for band in ("w:tblStyleRowBandSize", "w:tblStyleColBandSize"):
                    size = OxmlElement(band)
                    size.set(qn("w:val"), "1")
                    table_pr.append(size)
                holder.append(table_pr)
            box = OxmlElement("w:tcPr")
            draw_box(box, look, table_pr, "w:tblBorders" if whole else "w:tcBorders")
            if len(box):
                holder.append(box)
        return added

    def format_cell(
        cell,
        runs: list[dict],
        style: dict,
        width: float | None,
        paragraphs: list[dict] | None,
    ) -> None:
        """A table cell's words, set in its text defaults where they set none
        of their own, and its fill, borders, alignment and width. A cell whose
        paragraphs set their spacing or alignment has them as Word's
        paragraphs, each in its own, the cell's alignment where it sets none.
        A picture in it is no wider than the cell holds."""
        if width:
            cell.width = Pt(width)
        # Inside the 5.4pt Table Grid pads each side of a cell with, and a
        # point at least, so a narrow column never gives a picture no size.
        room = Emu(max((cell.width or text_width) - Pt(10.8), Pt(1)))
        defaults = {key: style[key] for key in _TEXT_DEFAULTS if key in style}
        if "fontFamily" in style:
            defaults["font"] = style["fontFamily"]
        for index, (piece, own) in enumerate(
            zip(
                _paragraphs(runs) if paragraphs else [runs],
                paragraphs or [{}],
                strict=True,
            )
        ):
            paragraph = cell.paragraphs[0] if index == 0 else cell.add_paragraph()
            add_runs(paragraph, [_over(defaults, run) for run in piece], room)
            spaced(paragraph, {"align": style.get("align"), **own})
        tc_pr = cell._tc.get_or_add_tcPr()
        draw_box(tc_pr, style)
        if style.get("valign") in ("middle", "bottom"):
            cell.vertical_alignment = (
                WD_ALIGN_VERTICAL.CENTER
                if style["valign"] == "middle"
                else WD_ALIGN_VERTICAL.BOTTOM
            )

    def add_table(block: dict) -> None:
        rows = block.get("rows") or []
        if not rows:
            return
        spans = block.get("spans") or [[[1, 1]] * len(row) for row in rows]
        table_style = block.get("table_style")
        # Word's own style has one header row: more are drawn cell by cell.
        in_style = table_style and table_style["shape"]["header_rows"] <= 1
        styles = block.get("own_styles" if in_style else "styles")
        cell_paragraphs = block.get("cell_paragraphs")
        grid = _grid(spans)
        table = story.add_table(
            len(grid),
            max((len(line) for line in grid), default=1),
            *(() if story is document else (text_width,)),
        )
        table.style = word_table_style(table_style) if in_style else "Table Grid"
        if in_style:
            shape = table_style["shape"]
            uses = table._tbl.tblPr.find(qn("w:tblLook"))
            if uses is None:
                uses = OxmlElement("w:tblLook")
                table._tbl.tblPr.append(uses)
            uses.attrib.clear()
            for name, on in (
                ("firstRow", shape["header_rows"]),
                ("lastRow", shape["total_row"]),
                ("firstColumn", shape["first_column"]),
                ("lastColumn", shape["last_column"]),
                ("noHBand", not shape["row_stripes"]),
                ("noVBand", not shape["column_stripes"]),
            ):
                uses.set(qn(f"w:{name}"), "1" if on else "0")
        fit = block.get("auto_fit")
        widths = block.get("col_widths") if fit != "contents" else None
        if widths:
            # px to points, narrowed to the page if the table is wider, or
            # filling its width.
            scale = text_width.pt / sum(widths)
            scale = scale if fit == "window" else min(_PX_TO_PT, scale)
            widths = [w * scale for w in widths]
            for column, width in zip(table.columns, widths, strict=False):
                column.width = Pt(width)
        if widths or fit:
            table.autofit = fit is not None
        if fit == "window":
            # In fiftieths of a percent of the text's width.
            table_width = table._tbl.tblPr.find(qn("w:tblW"))
            table_width.set(qn("w:type"), "pct")
            table_width.set(qn("w:w"), "5000")
        placed: set[tuple[int, int]] = set()
        for r_idx, line in enumerate(grid):
            for c_idx, owner in enumerate(line):
                if owner is None or owner in placed:
                    continue
                placed.add(owner)
                colspan, rowspan = spans[owner[0]][owner[1]]
                cell = table.cell(r_idx, c_idx)
                if colspan > 1 or rowspan > 1:
                    cell = cell.merge(
                        table.cell(
                            min(r_idx + rowspan, len(grid)) - 1,
                            min(c_idx + colspan, len(table.columns)) - 1,
                        )
                    )
                format_cell(
                    cell,
                    rows[owner[0]][owner[1]],
                    styles[owner[0]][owner[1]] if styles else {},
                    sum(widths[c_idx : c_idx + colspan]) if widths else None,
                    cell_paragraphs[owner[0]][owner[1]] if cell_paragraphs else None,
                )
        if fit == "contents":
            # No cell asks for a width, so each column takes what it holds.
            for cell_width in table._tbl.iter(qn("w:tcW")):
                cell_width.set(qn("w:type"), "auto")
                cell_width.set(qn("w:w"), "0")
        # Header rows repeat at the top of each page the table runs onto.
        for row in table.rows[: block.get("header_rows") or 0]:
            row._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))

    def add_picture(paragraph, block: dict, room: Emu) -> None:
        """A picture at the end of ``paragraph``: a widget's fills ``room``,
        the width it may take; another keeps the editor's size for it, no
        wider. One from elsewhere is its alt text and its address."""
        if not block.get("asset"):
            paragraph.add_run(f"{block.get('alt') or ''} ({block.get('url') or ''})")
            return
        key = name_to_key.get(block["asset"])
        if not key:
            return
        width_px = block.get("width")
        height_px = block.get("height")
        if block.get("fill"):
            size = {"width": room}
        elif width_px and height_px:
            # Unlocked, both sides as they were given, shrunk alike to fit.
            width, height = Pt(width_px * _PX_TO_PT), Pt(height_px * _PX_TO_PT)
            scale = min(1, room / width, text_height / height)
            size = {
                "width": Emu(int(width * scale)),
                "height": Emu(int(height * scale)),
            }
        elif width_px:
            size = {"width": min(Pt(width_px * _PX_TO_PT), room)}
        else:
            size = {"width": Emu(int(room * 0.8))}
        run = paragraph.add_run()
        try:
            blob = read_blob(key)
            shape = run.add_picture(io.BytesIO(blob), **size)
        except Exception:
            # Unreadable/unsupported image: degrade to alt text rather than
            # failing the whole document.
            run.text = block.get("alt") or "[image]"
            return
        format_picture(shape._inline, block)
        whole, page = int(shape.height), int(text_height)
        if not block.get("fill") or whole <= page:
            return
        # A widget's taller than the page goes on over the next, a page's
        # height at a time: the picture on each, cropped to its part.
        for top in range(0, whole, page):
            if top:
                shape = paragraph.add_run().add_picture(io.BytesIO(blob), **size)
                format_picture(shape._inline, block)
            bottom = min(whole, top + page)
            shape.height = Emu(bottom - top)
            crop = OxmlElement("a:srcRect")
            crop.set("t", str(round(top / whole * 100_000)))
            crop.set("b", str(round((whole - bottom) / whole * 100_000)))
            shape._inline.find(f".//{qn('a:blip')}").addnext(crop)

    def format_picture(inline: Any, block: dict) -> None:
        """A picture named by its alt text, turned, flipped, bordered,
        see-through and shadowed as the page draws it."""
        inline.docPr.set("descr", block.get("alt") or "")
        properties = inline.find(f".//{qn('pic:spPr')}")
        for name, value in _turn(block).items():
            properties.find(qn("a:xfrm")).set(name, value)
        if block.get("outline"):
            properties.append(parse_xml(_ln(block, "outline", nsdecls("a"))))
        if block.get("shadow"):
            properties.append(parse_xml(_shadow(block, nsdecls("a"))))
        if block.get("fillOpacity", 1) < 1:
            properties.getparent().find(f".//{qn('a:blip')}").append(
                parse_xml(
                    f'<a:alphaModFix {nsdecls("a")} amt="{round(block["fillOpacity"] * 100_000)}"/>'
                )
            )

    def add_shape(block: dict) -> None:
        """A shape as Word's own: its preset in its form, which Word draws, at
        its size but no wider than the text, filled, outlined, turned and
        shadowed as the page draws it, its words centered in it, but for a
        line, an arc or a bracket, which holds none. One the server's editor
        could not draw is its words alone."""
        if "paths" not in block:
            for inner in block.get("blocks") or []:
                add_block(inner)
            return
        width = Pt(block["width"] * _PX_TO_PT)
        scale = min(1.0, text_width / width)
        cx, cy = int(width * scale), int(Pt(block["height"] * _PX_TO_PT) * scale)
        fill = None if block["open"] else block.get("fill")
        # An open shape with no outline is a line in its fill's color.
        line = "fill" if block["open"] and not block.get("outline") else "outline"
        words = [] if block["open"] else block.get("blocks") or []

        form = "".join(
            f'<a:gd name="{name}" fmla="val {round(value)}"/>'
            for name, value in (block.get("adjustments") or {}).items()
        )
        # Its alt text names it where no words do.
        alt = "" if words else block.get("alt") or ""
        run = story.add_paragraph().add_run()
        number = document.part.next_id
        run._r.append(
            parse_xml(
                f"<w:drawing {nsdecls('w', 'wp', 'a')} xmlns:wps="
                '"http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
                f'<wp:inline><wp:extent cx="{cx}" cy="{cy}"/>'
                f'<wp:docPr id="{number}" name="Shape {number}"'
                f' descr="{html.escape(alt)}"/>'
                "<a:graphic><a:graphicData uri="
                '"http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
                "<wps:wsp><wps:cNvSpPr/><wps:spPr>"
                f"{_xfrm(block, cx, cy)}"
                f'<a:prstGeom prst="{block["shape"]}"><a:avLst>{form}</a:avLst></a:prstGeom>'
                f"{_solid_fill(fill, block.get('fillTheme'), block['fillOpacity'])}{_ln(block, line)}{_shadow(block)}"
                "</wps:spPr>"
                + ("<wps:txbx><w:txbxContent/></wps:txbx>" if words else "")
                + '<wps:bodyPr anchor="ctr"/></wps:wsp>'
                "</a:graphicData></a:graphic></wp:inline></w:drawing>"
            )
        )
        content = run._r.find(f".//{qn('w:txbxContent')}")
        # Set as the page sets them: 14px, in the color that reads on the fill
        # where the words have none of their own.
        look = {"fontSize": 14, **({"color": block["ink"]} if block.get("ink") else {})}
        for inner in words:
            paragraph = Paragraph(OxmlElement("w:p"), run._parent)
            content.append(paragraph._p)
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            spaced(paragraph, inner)
            add_runs(paragraph, [_over(look, each) for each in inner.get("runs") or []])

    def text_box(inline: Any, picture: Any, caption: Any) -> Any:
        """The ``picture`` and ``caption`` paragraphs in a box in line in their
        place, so that the two go out of the line together. Word sets the box's
        height once its words change; until then it has room for them."""
        extent = inline.find(qn("wp:extent"))
        cx, cy = int(extent.get("cx")), int(extent.get("cy"))
        letters = max(1, cx // Pt(6))
        said = "".join(caption.itertext())
        lines = sum(1 + len(line) // letters for line in said.split("\n"))
        cy += Pt(18) * lines + Pt(20)
        run = story.add_paragraph().add_run()
        number = document.part.next_id
        shape = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
        run._r.append(
            parse_xml(
                f'<w:drawing {nsdecls("w", "wp", "a")} xmlns:wps="{shape}">'
                f'<wp:inline><wp:extent cx="{cx}" cy="{cy}"/>'
                f'<wp:docPr id="{number}" name="Text Box {number}"/>'
                f'<a:graphic><a:graphicData uri="{shape}"><wps:wsp>'
                '<wps:cNvSpPr txBox="1"/><wps:spPr>'
                f'<a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
                '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/>'
                "</wps:spPr><wps:txbx><w:txbxContent/></wps:txbx>"
                '<wps:bodyPr lIns="0" tIns="0" rIns="0" bIns="0"><a:spAutoFit/>'
                "</wps:bodyPr></wps:wsp></a:graphicData></a:graphic></wp:inline>"
                "</w:drawing>"
            )
        )
        run._r.find(f".//{qn('w:txbxContent')}").extend([picture, caption])
        return run._r.find(f".//{qn('wp:inline')}")

    def add_block(block: dict) -> None:
        btype = block.get("type")
        if btype == "heading":
            level = min(int(block.get("level") or 1), 9)
            heading = story.add_paragraph(style=f"Heading {level}")
            add_runs(spaced(heading, block), block.get("runs") or [])
        elif btype == "quote":
            add_runs(
                spaced(story.add_paragraph(style="Quote"), block),
                block.get("runs") or [],
            )
        elif btype == "callout":
            # A panel like the editor's: its paragraphs shaded in a tint of its
            # color and ruled in a deeper one, which Word joins into one box.
            inside = body if story is document else story._element
            # What is added to the text goes in before its sectPr.
            last = len(inside) - (story is document)
            for inner in block.get("blocks") or []:
                add_block(inner)
            color = block.get("color") or _CALLOUT_COLORS["note"]
            rule = dict.fromkeys(("top", "left", "bottom", "right"), _tint(color, 0.5))
            for element in inside[last:]:
                if element.tag == qn("w:p"):
                    _set_paragraph_look(
                        Paragraph(element, story),
                        fill=_tint(color, 0.9),
                        rule=rule,
                    )
        elif btype in ("title", "subtitle"):
            add_runs(
                spaced(story.add_paragraph(style=btype.capitalize()), block),
                block.get("runs") or [],
            )
        elif btype == "code":
            paragraph = story.add_paragraph()
            code_run = paragraph.add_run(block.get("text") or "")
            code_run.font.name = "Consolas"
            code_run.font.size = Pt(9)
            _set_paragraph_look(paragraph, fill="F5F5F5")
        elif btype == "hr":
            _set_paragraph_look(story.add_paragraph(), rule={"bottom": "CCCCCC"})
        elif btype == "pagebreak":
            document.add_page_break()
        elif btype == "list":
            add_list(block)
        elif btype == "table":
            add_table(block)
        elif btype == "shape":
            add_shape(block)
        elif btype == "image":
            add_picture(story.add_paragraph(), block, text_width)
        else:  # paragraph
            add_runs(spaced(story.add_paragraph(), block), block.get("runs") or [])

    blocks = data.get("blocks") or []
    section.different_first_page_header_footer = bool(page.get("titlePg"))
    document.settings.odd_and_even_pages_header_footer = bool(
        page.get("evenAndOddHeaders")
    )
    if numbered := page.get("pgNumType"):
        numbers = OxmlElement("w:pgNumType")
        numbers.set(qn("w:start"), str(numbered["start"]))
        section._sectPr.insert_element_before(numbers, *_AFTER_PAGE_NUMBERS)
    for part in blocks:
        if part.get("type") != "headerfooter":
            continue
        pages = {"first": "first_page_", "even": "even_page_"}.get(part["pages"], "")
        story = getattr(section, f"{pages}{part['part']}")
        story.is_linked_to_previous = False
        for blank in story.paragraphs:
            blank._p.getparent().remove(blank._p)
        for block in _in_line(part["blocks"]):
            add_block(block)
        if len(story._element) == 0 or story._element[-1].tag == qn("w:tbl"):
            # Word wants a paragraph at the end of each.
            story.add_paragraph()
    story = document
    blocks = [block for block in blocks if block.get("type") != "headerfooter"]

    # A picture or a shape out of the line sits at the start of the paragraph
    # after it, its own (`waiting`) dropped, with any that waited there before
    # it; at an edge, the last paragraph it holds ends with a break that starts
    # what follows below it, as the page does.
    waiting: Any = None
    clear_at = -1
    # Which is over which: what is at an edge under the rest, then by the place
    # each has in its stack, and of two the same the later over the other.
    wraps = [top["wrap"] for top in blocks if top.get("wrap")]
    heights = {
        id(wrap): height
        for height, wrap in enumerate(
            sorted(
                wraps,
                key=lambda wrap: wrap.get("order", 0) if "y" in wrap else -math.inf,
            ),
            start=1,
        )
    }
    groups: dict[str, list[tuple[Any, dict]]] = {}
    for index, top in enumerate(blocks):
        start = len(body) - 1  # what is added goes in before the sectPr
        if top.get("type") == "columns" and top.get("columns"):
            add_columns(top)
        else:
            for block in _in_line([top]):
                add_block(block)
        added = [element for element in body[start:-1] if element.tag == qn("w:p")]
        if waiting is not None and added:
            start = 0 if added[0].pPr is None else 1
            for at, run in enumerate(waiting.findall(qn("w:r")), start):
                added[0].insert(at, run)
            waiting.getparent().remove(waiting)
        waiting = None
        wrap = top.get("wrap")
        inline = added[-1].find(f".//{qn('wp:inline')}") if wrap and added else None
        if caption := top.get("caption"):
            under = story.add_paragraph()
            add_runs(under, [{"text": caption, "italic": True}])
            if inline is not None:
                inline = text_box(inline, added[-1], under._p)
                added[-1] = body[-2]
        if inline is not None:
            anchor = _anchor(inline, wrap, heights[id(wrap)], int(text_width))
            inline.addprevious(anchor)
            inline.getparent().remove(inline)
            if "group" in wrap:
                groups.setdefault(wrap["group"], []).append((anchor, wrap))
            at_edge = wrap["mode"] in ("left", "right")
            waits = not at_edge or top.get("count")
            if wrap["mode"] == "topAndBottom":
                following = blocks[index + 1] if index + 1 < len(blocks) else {}
                own = top.get("spacing") or {}
                spacing = following.get("spacing") or {}
                # Over the words that go on under it in its paragraph
                # (`_join`), whose space before goes over them both.
                waits = (
                    following.get("runs")
                    and own.get("after") == 0
                    and spacing.get("before") == 0
                )
                if waits:
                    following["spacing"] = {
                        key: value
                        for key, value in {
                            **spacing,
                            "before": own.get("before"),
                        }.items()
                        if value is not None
                    }
                else:
                    # Else it keeps its paragraph and its space, the empty line
                    # there next to nothing.
                    alone = spaced(Paragraph(added[-1], story), top).paragraph_format
                    alone.line_spacing = Pt(1)
            if waits:
                waiting = added[-1]
            if at_edge:
                clear_at = index + int(top.get("count") or 0)
        if index == clear_at and added:
            added[-1].append(
                parse_xml(
                    f'<w:r {nsdecls("w")}><w:br w:type="textWrapping" w:clear="all"/></w:r>'
                )
            )

    for parts in groups.values():
        # Each part's own paragraph was dropped for the one after it, which the
        # parts of a group share.
        held = {id(anchor.getparent().getparent().getparent()) for anchor, _ in parts}
        if len(parts) > 1 and len(held) == 1:
            parts.sort(key=lambda part: heights[id(part[1])])
            _group_anchors([a for a, _ in parts], [wrap for _, wrap in parts])

    if fonts:
        _embed_fonts(document, fonts)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


#: Word's own styles for a footnote's words and its number.
_FOOTNOTE_TEXT = "footnote text"
_FOOTNOTE_REFERENCE = "footnote reference"


def _add_footnotes(document: Any) -> Any:
    """The part of a Word file that holds its footnotes, with the lines Word
    draws over a page's, and the styles they are in."""
    from docx.enum.style import WD_STYLE_TYPE
    from docx.opc.constants import CONTENT_TYPE, RELATIONSHIP_TYPE
    from docx.opc.packuri import PackURI
    from docx.oxml import parse_xml, register_element_cls
    from docx.oxml.ns import nsdecls
    from docx.oxml.section import CT_HdrFtr
    from docx.parts.story import StoryPart
    from docx.shared import Pt

    # It holds paragraphs and tables, as a header does.
    register_element_cls("w:footnote", CT_HdrFtr)
    lines = {"separator": 0, "continuationSeparator": 1}
    part = StoryPart(
        PackURI("/word/footnotes.xml"),
        CONTENT_TYPE.WML_FOOTNOTES,
        parse_xml(
            f"<w:footnotes {nsdecls('w', 'r')}>"
            + "".join(
                f'<w:footnote w:type="{line}" w:id="{at - 1}"><w:p><w:pPr>'
                '<w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr>'
                f"<w:r><w:{line}/></w:r></w:p></w:footnote>"
                for line, at in lines.items()
            )
            + "</w:footnotes>"
        ),
        document.part.package,
    )
    document.part.relate_to(part, RELATIONSHIP_TYPE.FOOTNOTES)
    document.settings.element.find("{*}compat").addprevious(
        parse_xml(
            f"<w:footnotePr {nsdecls('w')}>"
            + "".join(f'<w:footnote w:id="{at - 1}"/>' for at in lines.values())
            + "</w:footnotePr>"
        )
    )
    text = document.styles.add_style(_FOOTNOTE_TEXT, WD_STYLE_TYPE.PARAGRAPH, True)
    text.base_style = document.styles["Normal"]
    text.font.size = Pt(14 * _PX_TO_PT)
    text.paragraph_format.space_after = Pt(0)
    text.paragraph_format.line_spacing = 1.0
    number = document.styles.add_style(
        _FOOTNOTE_REFERENCE, WD_STYLE_TYPE.CHARACTER, True
    )
    number.font.superscript = True
    return part


#: What comes before ``w:embedTrueTypeFonts`` in Word's settings, whose
#: children keep the schema's order.
_SETTINGS_BEFORE_EMBED = (
    "writeProtection",
    "view",
    "zoom",
    "removePersonalInformation",
    "removeDateAndTime",
    "doNotDisplayPageBoundaries",
    "displayBackgroundShape",
    "printPostScriptOverText",
    "printFractionalCharacterWidth",
    "printFormsData",
)


def _embed_fonts(document: Any, fonts: dict[str, dict[bool, bytes]]) -> None:
    """Embed the ``fonts`` the file names, as Word embeds a document's fonts:
    each cut obfuscated with a key the font table holds, its first 32 bytes
    XORed with the key's bytes in reverse (ECMA-376 Part 1, 17.8.1)."""
    import uuid

    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.opc.oxml import serialize_part_xml
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import qn

    named = {
        element.get(qn(attribute))
        for root in (document.element, document.styles.element)
        for element in root.iter(qn("w:rFonts"))
        for attribute in ("w:ascii", "w:hAnsi")
    }
    used = {name: cuts for name, cuts in fonts.items() if name in named}
    if not used:
        return
    table_part = document.part.part_related_by(RELATIONSHIP_TYPE.FONT_TABLE)
    table = parse_xml(table_part.blob)
    count = 0
    for name, cuts in used.items():
        entry = next(
            (
                f
                for f in table.iterchildren(qn("w:font"))
                if f.get(qn("w:name")) == name
            ),
            None,
        )
        if entry is None:
            entry = OxmlElement("w:font")
            entry.set(qn("w:name"), name)
            table.append(entry)
        # Regular before bold, as the schema orders them.
        for bold, font in sorted(cuts.items()):
            key = uuid.uuid4()
            mask = key.bytes[::-1]
            count += 1
            part = Part(
                PackURI(f"/word/fonts/font{count}.odttf"),
                "application/vnd.openxmlformats-officedocument.obfuscatedFont",
                bytes(b ^ mask[i % 16] for i, b in enumerate(font[:32])) + font[32:],
                document.part.package,
            )
            embed = OxmlElement("w:embedBold" if bold else "w:embedRegular")
            embed.set(qn("r:id"), table_part.relate_to(part, RELATIONSHIP_TYPE.FONT))
            embed.set(qn("w:fontKey"), "{" + str(key).upper() + "}")
            entry.append(embed)
    table_part._blob = serialize_part_xml(table)
    settings = document.settings.element
    before = {qn(f"w:{tag}") for tag in _SETTINGS_BEFORE_EMBED}
    settings.insert(
        sum(1 for child in settings if child.tag in before),
        OxmlElement("w:embedTrueTypeFonts"),
    )


def _set_theme(document: Any, theme: dict) -> None:
    """The document's theme, and Word's Normal, Title, Subtitle and Heading
    styles in its fonts and colors (:data:`_THEMED_STYLES`)."""
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.oxml.ns import qn
    from docx.shared import RGBColor

    part = document.part.part_related_by(RELATIONSHIP_TYPE.THEME)
    part._blob = with_theme(part.blob, theme)
    for name, (font_role, color_role) in _THEMED_STYLES.items():
        style = document.styles[name]
        style.font.name = theme["fonts"][font_role]
        # Word's own theme fonts win over a named one, so they are let go.
        fonts = style.element.rPr.rFonts
        for attribute in ("w:asciiTheme", "w:hAnsiTheme"):
            fonts.attrib.pop(qn(attribute), None)
        color = theme["colors"][color_role] if color_role else None
        style.font.color.rgb = (
            RGBColor.from_string(color[1:].upper()) if color else None
        )
        for key, value in word_theme_color(f"theme:{color_role}").items():
            style.element.rPr.find(qn("w:color")).set(qn(f"w:{key}"), value)
    # The page draws no rule under a Title.
    title = document.styles["Title"].element.pPr
    rule = title.find(qn("w:pBdr")) if title is not None else None
    if rule is not None:
        title.remove(rule)


def _in_line(blocks: list[dict]) -> list[dict]:
    """Blocks with each set of columns laid out one after another and
    drawings left out, for a reader or a renderer with no grid of its own."""
    out: list[dict] = []
    for block in blocks:
        btype = block.get("type")
        if btype == "callout":
            out.append({**block, "blocks": _in_line(block.get("blocks") or [])})
        elif btype == "columns":
            for column in block.get("columns") or []:
                out.extend(_in_line(column))
        elif btype == "drawing":
            continue
        else:
            out.append(block)
    return out


def _paragraphs(runs: list[dict]) -> list[list[dict]]:
    """A table cell's runs, parted into its paragraphs."""
    pieces: list[list[dict]] = [[]]
    for run in runs:
        if run.get("paragraph"):
            pieces.append([])
        else:
            pieces[-1].append(run)
    return pieces


def _plain_text(runs: list[dict]) -> str:
    return "".join(run.get("text") or "" for run in runs)
