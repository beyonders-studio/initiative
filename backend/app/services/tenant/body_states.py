"""A collaborative body's two views, and how the server moves between them.

A body is stored twice: its JSON ``content``, which everything outside a live
session reads, and its Yjs state, which a session edits. The server makes the
state from the content when a row has none, renders the content from the state
when a room saves, and writes a change to the content into the state, rewriting
only what changed. How depends on the editor whose state it is:

- a file or wiki page is the Lexical editor's, which only the editor itself
  maps (:mod:`app.services.editor_engine`);
- a spreadsheet is a ``sheets`` map of sheet containers whose rows, columns
  and formulas go by id, which the editor's own code maps
  (``lib/spreadsheet/workbookDoc.ts``, through the same engine);
- a whiteboard is an Excalidraw scene, one entry per element in
  ``excalidraw.elements`` (``whiteboardRoom.ts``), a plain Yjs map, which
  ``pycrdt`` reads and writes as the browser's Yjs does.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from collections.abc import Callable
from typing import Any, Protocol

from pycrdt import Doc, Map

from app.core.editor_nodes import nodes_in
from app.core.file_types import FileType
from app.services import editor_engine

logger = logging.getLogger(__name__)


class BodyState(Protocol):
    async def bootstrap(self, content: Any) -> bytes:
        """The Yjs state of a body reading as ``content``, as stored."""
        ...

    def holds_body(self, state: bytes) -> bool:
        """Whether ``state`` holds a body at all. One a browser saved before
        writing anything into it does not, and the content is the body."""
        ...

    async def render(self, state: bytes, *, suggestions: bool = False) -> dict | None:
        """The content ``state`` reads as, or ``None`` when it holds no body
        to read. A document reads as it stands, without the suggestions its
        editors are making, unless ``suggestions`` asks for them."""
        ...

    async def apply(
        self, state: bytes, content: dict, *, replaces_suggestions: bool = False
    ) -> bytes:
        """The Yjs update that makes ``state`` read as ``content``. A document
        keeps the suggestions in the blocks ``content`` leaves alone, unless it
        ``replaces_suggestions``: a version put back from history."""
        ...

    async def settled(self, state: bytes) -> bytes | None:
        """The update that drops what ``state`` holds and no reader can see,
        for when nobody is editing it any more; ``None`` when there is none
        to make."""
        ...


def _js(value: Any) -> Any:
    """``value`` as JSON reads it in the browser. Yjs keeps every number as a
    float, so a whole one comes back here as ``3.0`` where the editor wrote,
    and ``JSON.stringify`` writes, ``3``."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _js(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_js(v) for v in value]
    return value


def _same(a: Any, b: Any) -> bool:
    # Compared as JSON: ``True == 1`` in Python, and a cell holding one is not
    # a cell holding the other.
    return json.dumps(_js(a), sort_keys=True) == json.dumps(_js(b), sort_keys=True)


def _written(state: bytes | None, write: Callable[[Doc], None]) -> bytes:
    """What ``write`` changes in ``state``, as an update from a Yjs client of
    its own; the whole state when there is none to start from."""
    doc = Doc()
    if state:
        doc.apply_update(state)
    before = doc.get_state()
    with doc.transaction():
        write(doc)
    return bytes(doc.get_update(before))


def _read(state: bytes) -> Doc:
    doc = Doc()
    doc.apply_update(state)
    return doc


def holds_suggestions(value: Any) -> bool:
    """Whether a document's JSON marks any suggestion or words commented on,
    which its saved content never holds (``frontend/src/ui/editor/suggestions/settled.ts``)."""
    if isinstance(value, dict):
        state = value.get("$")
        if isinstance(state, dict) and any(
            mark in state for mark in ("suggestion", "restyled", "comments")
        ):
            return True
        return any(holds_suggestions(child) for child in nodes_in(value))
    return False


async def saved_content(body: BodyState, state: bytes | None, content: dict) -> dict:
    """The content to save beside ``state`` for a write of ``content``: a
    document as it stands, its suggestions left out, where ``content`` holds
    any; else ``content`` as written."""
    if state is None or not holds_suggestions(content.get("root")):
        return content
    return await body.render(state) or content


def _editor_state(content: Any) -> dict | None:
    """``content`` as the editor can start from it, or ``None`` for an empty
    file. A body nobody has written is stored as ``{}``, or as a root with
    no children, and the editor refuses both as a starting state."""
    root = content.get("root") if isinstance(content, dict) else None
    children = root.get("children") if isinstance(root, dict) else None
    return content if isinstance(children, list) and children else None


class _Lexical:
    async def bootstrap(self, content: Any) -> bytes:
        return await editor_engine.bootstrap(_editor_state(content))

    def holds_body(self, state: bytes) -> bool:
        # The editor reads any state as a document, an empty one included.
        return True

    async def render(self, state: bytes, *, suggestions: bool = False) -> dict | None:
        return await editor_engine.render(state, suggestions=suggestions)

    async def apply(
        self, state: bytes, content: dict, *, replaces_suggestions: bool = False
    ) -> bytes:
        return await editor_engine.apply(
            state, content, replaces_suggestions=replaces_suggestions
        )

    async def settled(self, state: bytes) -> bytes | None:
        return None


#: Where a whiteboard's scene lives: one entry per element, keyed by id, as
#: the editor keeps it (``whiteboardRoom.ts``).
_ELEMENTS = "excalidraw.elements"
_FILES = "excalidraw.files"
_APP_STATE = "excalidraw.appState"
#: The map that once held the whole scene as one JSON string under ``scene``,
#: and now says which layout the state is in.
_SCENE_MAP = "excalidraw"
_LEGACY_SCENE_KEY = "scene"
_LAYOUT_KEY = "layout"
_LAYOUT = "elements"


def _scene(value: Any) -> dict | None:
    """The scene a whiteboard's former single value holds, or ``None``."""
    if not isinstance(value, str):
        return None
    try:
        scene = json.loads(value)
    except json.JSONDecodeError:
        logger.warning("A whiteboard's live scene is not JSON")
        return None
    return scene if isinstance(scene, dict) else None


def _element_order(element: dict) -> tuple[bool, str, str]:
    """Fractional-index order, ties by id, as the editor orders a scene."""
    index = element.get("index")
    return (not isinstance(index, str), index or "", str(element.get("id")))


def _int(value: Any) -> int:
    return int(value) if isinstance(value, (int, float)) else 0


def _bumped(element: dict, past: dict) -> dict:
    """``element`` as a newer edit than ``past``: editors keep whichever copy
    has the higher version, so one that does not move past the copy they hold
    would be ignored."""
    version = _int(past.get("version")) + 1
    if _int(element.get("version")) >= version:
        return element
    return element | {
        "version": version,
        "versionNonce": secrets.randbelow(2**31),
        "updated": int(time.time() * 1000),
    }


class _Whiteboard:
    """Each element is its own entry, so a write changes the elements that
    differ and leaves the rest, and anybody drawing them, alone. A deleted
    element stays as a tombstone (``isDeleted``) for the editors to order
    against their own edits; the content leaves it out."""

    @staticmethod
    def _normalized(content: Any) -> dict:
        from app.services.tenant.files import normalize_file_content

        return normalize_file_content(content, file_type=FileType.excalidraw)

    async def bootstrap(self, content: Any) -> bytes:
        return await self.apply(b"", self._normalized(content))

    def holds_body(self, state: bytes) -> bool:
        # A state from before the scene was kept per element holds no body in
        # this layout, so the room makes one from the content beside it.
        return _read(state).get(_SCENE_MAP, type=Map).get(_LAYOUT_KEY) == _LAYOUT

    async def render(self, state: bytes, *, suggestions: bool = False) -> dict | None:
        doc = _read(state)
        meta = doc.get(_SCENE_MAP, type=Map)
        if meta.get(_LAYOUT_KEY) != _LAYOUT:
            scene = _scene(meta.get(_LEGACY_SCENE_KEY))
            return None if scene is None else self._normalized(scene)
        elements = sorted(
            (
                _js(element)
                for element in doc.get(_ELEMENTS, type=Map).values()
                if isinstance(element, dict) and not element.get("isDeleted")
            ),
            key=_element_order,
        )
        used = {element.get("fileId") for element in elements}
        files = {
            file_id: _js(file)
            for file_id, file in doc.get(_FILES, type=Map).items()
            if file_id in used and isinstance(file, dict)
        }
        app_state = {
            key: _js(value) for key, value in doc.get(_APP_STATE, type=Map).items()
        }
        return self._normalized(
            {"elements": elements, "appState": app_state, "files": files}
        )

    async def apply(
        self, state: bytes, content: dict, *, replaces_suggestions: bool = False
    ) -> bytes:
        def write(doc: Doc) -> None:
            meta = doc.get(_SCENE_MAP, type=Map)
            if _LEGACY_SCENE_KEY in meta:
                del meta[_LEGACY_SCENE_KEY]
            if meta.get(_LAYOUT_KEY) != _LAYOUT:
                meta[_LAYOUT_KEY] = _LAYOUT

            elements = doc.get(_ELEMENTS, type=Map)
            wanted = {
                element["id"]: element
                for element in content["elements"]
                if isinstance(element, dict) and isinstance(element.get("id"), str)
            }
            for element_id, held in list(elements.items()):
                if element_id in wanted or not isinstance(held, dict):
                    continue
                if not held.get("isDeleted"):
                    # Kept as a tombstone, newer than the copy editors hold.
                    elements[element_id] = _bumped(
                        _js(held) | {"isDeleted": True}, held
                    )
            for element_id, element in wanted.items():
                held = elements.get(element_id)
                if not isinstance(held, dict):
                    elements[element_id] = element
                elif not _same(held, element):
                    elements[element_id] = _bumped(element, held)

            _sync(doc.get(_FILES, type=Map), content["files"])
            _sync(doc.get(_APP_STATE, type=Map), content["appState"])

        return _written(state, write)

    async def settled(self, state: bytes) -> bytes | None:
        # A deleted element is kept on purpose: editors order against it.
        return None


_SHEETS = "sheets"
#: Where a spreadsheet's layout version is kept, and the one with rows and
#: columns by id (``lib/spreadsheet/workbookDoc.ts``).
_WORKBOOK = "workbook"
_SHEET_FORMAT = 2


class _Spreadsheet:
    """Rows and columns are ids in the document and formulas point at them by
    id, while the content is by position with A1 formulas; only the editor's
    own code maps one to the other (``lib/spreadsheet/workbookDoc.ts``), so the
    server runs it, as it does a document's. Writes change only the entries
    that differ, and leave anybody editing the rest alone."""

    @staticmethod
    def _normalized(content: Any) -> dict:
        from app.services.tenant.files_spreadsheet import (
            normalize_spreadsheet_content,
        )

        return normalize_spreadsheet_content(content)

    async def bootstrap(self, content: Any) -> bytes:
        from app.services.tenant.files import FileContentError

        try:
            workbook = self._normalized(content)
        except FileContentError:
            logger.warning("A spreadsheet's stored content is not a workbook")
            workbook = self._normalized(None)
        return await editor_engine.bootstrap(workbook, sheet=True)

    def holds_body(self, state: bytes) -> bool:
        # One in the layout from before ids holds a body the room converts.
        doc = _read(state)
        return (
            len(doc.get(_SHEETS, type=Map)) > 0
            and doc.get(_WORKBOOK, type=Map).get("format") == _SHEET_FORMAT
        )

    async def render(self, state: bytes, *, suggestions: bool = False) -> dict | None:
        from app.services.tenant.files import FileContentError

        content = await editor_engine.render(state, sheet=True)
        if content is None:
            return None
        try:
            return self._normalized(content)
        except FileContentError:
            logger.warning("A spreadsheet's live state is not a workbook")
            return None

    async def apply(
        self, state: bytes, content: dict, *, replaces_suggestions: bool = False
    ) -> bytes:
        return await editor_engine.apply(state, content, sheet=True)

    async def settled(self, state: bytes) -> bytes | None:
        # Cells typed into a row or column that somebody deleted meanwhile wait
        # unseen while an undo could still bring the line back; with everyone
        # gone, nothing can, and writing the workbook as it reads drops them.
        content = await self.render(state)
        return None if content is None else await self.apply(state, content)


def _sync(target: Map, wanted: dict) -> None:
    """Make ``target`` hold ``wanted``, writing only the entries that differ."""
    # pycrdt types Map.__iter__ as returning an Iterable, so iterate its keys.
    for key in [key for key in target.keys() if key not in wanted]:  # noqa: SIM118
        del target[key]
    for key, value in wanted.items():
        if key not in target or not _same(target[key], value):
            target[key] = value


def cell_of(doc: Doc, sheet_id: str, cell: str) -> Any:
    """What one cell of a spreadsheet's Yjs document holds, as its content
    reads it: ``None`` for an empty cell, or one holding no plain value."""
    container = doc.get(_SHEETS, type=Map).get(sheet_id)
    cells = container.get("cells") if isinstance(container, Map) else None
    value = cells.get(cell) if isinstance(cells, Map) else None
    return _js(value) if isinstance(value, (str, int, float, bool)) else None


LEXICAL: BodyState = _Lexical()
WHITEBOARD: BodyState = _Whiteboard()
SPREADSHEET: BodyState = _Spreadsheet()

_BY_KIND: dict[str, BodyState] = {
    FileType.lexical.value: LEXICAL,
    FileType.excalidraw.value: WHITEBOARD,
    FileType.sheet.value: SPREADSHEET,
}


def for_row(row: Any) -> BodyState | None:
    """How a stored row's body moves between its views: a file's by its
    type, a wiki page's as prose."""
    from app.models.tenant.file import File

    return for_kind(row.file_type) if isinstance(row, File) else LEXICAL


def for_kind(kind: Any) -> BodyState | None:
    """How a body of ``kind`` — a file type, ``lexical`` for any Lexical
    body — moves between its views; ``None`` for one with no live editor."""
    return _BY_KIND.get(getattr(kind, "value", kind))
