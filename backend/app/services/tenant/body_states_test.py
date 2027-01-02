import json
from typing import Any

import pytest
from pycrdt import Doc, Map

from app.services import editor_engine
from app.services.tenant.body_states import LEXICAL, SPREADSHEET, WHITEBOARD
from app.testing import lexical_body

WORKBOOK: dict[str, Any] = {
    "schema_version": 3,
    "kind": "spreadsheet",
    "sheets": [
        {
            "id": "s1",
            "name": "Budget",
            "dimensions": {"rows": 100, "cols": 26},
            "cells": {"0:0": "Rent", "0:1": 1200, "1:1": 3.5, "2:0": True},
            "columns": {"0": {"width": 160}},
            "rows": {"0": {"height": 30}},
            "cellStyles": {"0:0": {"style": {"bold": True, "fill": "#ffeeaa"}}},
            "frozen": {"rows": 1, "cols": 0},
        },
        {
            "id": "s2",
            "name": "Notes",
            "hidden": True,
            "dimensions": {"rows": 100, "cols": 26},
            "cells": {"0:0": "x"},
            "columns": {},
            "rows": {},
            "cellStyles": {},
            "frozen": {"rows": 0, "cols": 0},
        },
    ],
}


def _merged(*updates: bytes) -> bytes:
    doc = Doc()
    for update in updates:
        doc.apply_update(update)
    return bytes(doc.get_update())


async def test_a_spreadsheet_reads_back_and_leaves_a_cell_somebody_else_edited() -> (
    None
):
    """Only the entries that differ are written, so an edit made meanwhile to
    another cell survives the merge."""
    assert await SPREADSHEET.render(await SPREADSHEET.bootstrap(WORKBOOK)) == WORKBOOK

    base = await SPREADSHEET.bootstrap(WORKBOOK)
    tab = Doc()
    tab.apply_update(base)
    before = tab.get_state()
    tab.get("sheets", type=Map)["s1"]["cells"]["5:5"] = "theirs"
    theirs = bytes(tab.get_update(before))
    ours = WORKBOOK | {
        "sheets": [
            WORKBOOK["sheets"][0]
            | {"cells": WORKBOOK["sheets"][0]["cells"] | {"0:0": "Mortgage"}},
            WORKBOOK["sheets"][1],
        ]
    }

    rendered = await SPREADSHEET.render(
        _merged(base, theirs, await SPREADSHEET.apply(base, ours))
    )

    assert rendered is not None
    cells = rendered["sheets"][0]["cells"]
    assert cells["0:0"] == "Mortgage" and cells["5:5"] == "theirs"


async def test_what_a_spreadsheet_session_holds_is_checked_before_it_is_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A session's state is written by its clients: a widget no dashboard takes
    is left out, a workbook the rules refuse is no content at all, and where
    the editor gives no answer the save fails, for the room to try again."""
    doc = Doc()
    doc.apply_update(await SPREADSHEET.bootstrap(WORKBOOK))
    block = {"cell": "0:0", "rows": 2, "cols": 2, "widget": {"type": "no-such-widget"}}
    doc.get("sheets", type=Map)["s1"]["widgets"] = Map({"w1": block})
    state = bytes(doc.get_update())

    assert await SPREADSHEET.render(state) == WORKBOOK

    monkeypatch.setattr(
        editor_engine,
        "_answer",
        lambda request: {"normalized": '{"refused": "REFUSED"}'},
    )
    assert await SPREADSHEET.render(state) is None

    def no_answer(request: object) -> dict:
        raise editor_engine.EditorError("timeout")

    monkeypatch.setattr(editor_engine, "_answer", no_answer)
    with pytest.raises(editor_engine.EditorError):
        await SPREADSHEET.render(state)


async def test_a_spreadsheet_from_before_ids_is_read_converted_and_settled() -> None:
    """A state in the positional layout (A1 formulas, a frozen count) reads as
    it did and holds no body in today's, so the room writes it again; an entry
    no browser should have written is left out of the content rather than
    stopping it saving; and once everybody has gone, a cell typed into a row
    deleted meanwhile is dropped."""
    old = Doc()
    sheet = old.get("sheets", type=Map)["s1"] = Map()
    sheet["meta"] = Map({"name": "Budget", "order": 0, "frozenRows": 1})
    sheet["cells"] = Map({"0:0": "=SUM(B1:B3)", "2:1": 4, "not a key": "x"})
    state = bytes(old.get_update())

    assert SPREADSHEET.holds_body(state) is False
    read = await SPREADSHEET.render(state)
    assert read is not None
    assert read["sheets"][0]["cells"] == {"0:0": "=SUM(B1:B3)", "2:1": 4}
    assert read["sheets"][0]["frozen"] == {"rows": 1, "cols": 0}

    converted = _merged(state, await SPREADSHEET.apply(state, read))
    assert SPREADSHEET.holds_body(converted) is True
    assert await SPREADSHEET.render(converted) == read
    doc = Doc()
    doc.apply_update(converted)
    assert "`" in doc.get("sheets", type=Map)["s1"]["cells"]["0:0"]

    # Row 3 (id "2") deleted, and a cell typed into it by someone who had
    # not seen the delete yet.
    before = doc.get_state()
    doc.get("sheets", type=Map)["s1"]["rowOrder"]["2"] = {
        "key": "10002V",
        "deleted": True,
    }
    doc.get("sheets", type=Map)["s1"]["cells"]["2:0"] = "late"
    edited = _merged(converted, bytes(doc.get_update(before)))
    rendered = await SPREADSHEET.render(edited)
    assert rendered is not None
    assert rendered["sheets"][0]["cells"] == {"0:0": "=SUM(B1:B2)"}

    settled = await SPREADSHEET.settled(edited)
    assert settled is not None
    after = Doc()
    after.apply_update(_merged(edited, settled))
    assert "2:0" not in after.get("sheets", type=Map)["s1"]["cells"]
    assert await SPREADSHEET.render(_merged(edited, settled)) == rendered


def _element(element_id: str, version: int = 1, **fields: object) -> dict:
    return {
        "id": element_id,
        "type": "rectangle",
        "version": version,
        "versionNonce": 7,
        "index": f"a{element_id}",
        "isDeleted": False,
        **fields,
    }


def _scene(*elements: dict) -> dict:
    return {"elements": list(elements), "appState": {}, "files": {}}


def _held(state: bytes, element_id: str) -> dict:
    doc = Doc()
    doc.apply_update(state)
    return doc.get("excalidraw.elements", type=Map)[element_id]


async def test_a_whiteboard_reads_back_as_it_was_drawn() -> None:
    """Including a state from before the element layout, which held the whole
    scene as one string: it holds no body in the element layout, still reads as
    its scene, and a write moves it over."""
    drawn = {
        "elements": [{"id": "a", "type": "rectangle", "x": 10, "y": 2.5}],
        "appState": {"viewBackgroundColor": "#ffffff"},
        "files": {},
    }
    state = await WHITEBOARD.bootstrap(drawn)
    assert await WHITEBOARD.render(state) == drawn
    assert WHITEBOARD.holds_body(state) is True
    assert WHITEBOARD.holds_body(bytes(Doc().get_update())) is False

    scene = _scene(_element("a"))
    legacy = Doc()
    legacy.get("excalidraw", type=Map)["scene"] = json.dumps(scene)
    state = bytes(legacy.get_update())

    assert WHITEBOARD.holds_body(state) is False
    assert await WHITEBOARD.render(state) == scene

    converted = _merged(state, await WHITEBOARD.apply(state, scene))

    assert WHITEBOARD.holds_body(converted) is True
    assert await WHITEBOARD.render(converted) == scene
    doc = Doc()
    doc.apply_update(converted)
    assert "scene" not in doc.get("excalidraw", type=Map)


async def test_a_whiteboard_write_is_kept_per_element() -> None:
    """Each element is its own entry, so drawing one meanwhile survives a write
    that changes another; an element the content leaves out is kept deleted at a
    version the editors take over theirs; and content holding an older copy,
    such as a restored version, is written as newer than what they hold."""
    base = await WHITEBOARD.bootstrap(_scene(_element("a")))
    tab = Doc()
    tab.apply_update(base)
    before = tab.get_state()
    tab.get("excalidraw.elements", type=Map)["b"] = _element("b")
    theirs = bytes(tab.get_update(before))
    ours = _scene(_element("a", version=2, x=40))

    rendered = await WHITEBOARD.render(
        _merged(base, theirs, await WHITEBOARD.apply(base, ours))
    )

    assert rendered is not None
    assert [(e["id"], e.get("x")) for e in rendered["elements"]] == [
        ("a", 40),
        ("b", None),
    ]

    base = await WHITEBOARD.bootstrap(_scene(_element("a", version=4), _element("b")))
    state = _merged(base, await WHITEBOARD.apply(base, _scene(_element("b"))))
    held = _held(state, "a")
    assert held["isDeleted"] is True and held["version"] == 5
    rendered = await WHITEBOARD.render(state)
    assert rendered is not None
    assert [e["id"] for e in rendered["elements"]] == ["b"]

    base = await WHITEBOARD.bootstrap(_scene(_element("a", version=9, x=1)))
    state = _merged(base, await WHITEBOARD.apply(base, _scene(_element("a", x=2))))
    held = _held(state, "a")
    assert held["x"] == 2 and held["version"] == 10


async def test_a_rendering_keeps_a_mention_by_id_with_no_name() -> None:
    state = await LEXICAL.bootstrap(lexical_body("Hi ", mentioning=7, name="Ada"))

    rendered = await LEXICAL.render(state)

    assert rendered is not None
    [paragraph] = rendered["root"]["children"]
    [mention] = [node for node in paragraph["children"] if node["type"] == "mention"]
    assert mention["mentionUserId"] == 7 and "Ada" not in str(mention)
