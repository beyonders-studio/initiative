"""Integration tests for spreadsheet-type files.

Covers the JSON-snapshot path: create / get / patch / validation.
The live Y.Map collaboration layer is exercised separately on the
frontend; these tests are about the durable storage shape.
"""

from typing import Any

import pytest
from httpx2 import AsyncClient, Response

from app.models.platform.guild import CommunityRole
from app.services import editor_engine
from app.testing import Actor


def _sheet(content: dict, index: int = 0) -> dict:
    """One sheet out of a v3 workbook snapshot. Cells, dimensions, and the
    formatting maps live per sheet; only ``kind`` / ``schema_version`` sit
    at the top level."""
    return content["sheets"][index]


def _workbook(**sheet: Any) -> dict:
    """A one-sheet workbook as the editor saves it."""
    return {"schema_version": 3, "kind": "spreadsheet", "sheets": [sheet]}


@pytest.fixture
async def author(acting_user) -> Actor:
    """A guild admin with an initiative to keep spreadsheets in."""
    return await acting_user(guild_role=CommunityRole.admin, initiative=True)


async def _create_sheet(
    client: AsyncClient, a: Actor, content: dict | None = None, **fields: Any
) -> Response:
    """Save a workbook through the create endpoint, whatever comes back.

    Omitting ``content`` sends a payload without one, which is a fresh
    spreadsheet; ``fields`` override the rest (``name``, ``file_type``).
    """
    payload: dict[str, Any] = {
        "name": "Sheet",
        "initiative_id": a.initiative.id,
        "file_type": "sheet",
        **fields,
    }
    if content is not None:
        payload["content"] = content
    return await client.post(a.g("/files"), headers=a.headers, json=payload)


async def _stored_content(
    client: AsyncClient, a: Actor, content: dict | None = None, **fields: Any
) -> dict:
    """The snapshot a saved workbook came back as."""
    response = await _create_sheet(client, a, content, **fields)
    assert response.status_code == 201, response.text
    return response.json()["content"]


async def _stored_id(
    client: AsyncClient, a: Actor, content: dict | None = None, **fields: Any
) -> int:
    """The id of a saved workbook."""
    response = await _create_sheet(client, a, content, **fields)
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_a_workbook_is_stored_in_its_canonical_shape(
    client: AsyncClient, author: Actor
):
    """Cells round-trip through create, GET and PATCH (which replaces the
    snapshot wholesale). What the editor could not open as written is repaired
    rather than refused: padded keys, a workbook with no sheet, names a
    formula could not address and ids two sheets share."""
    cells = {
        "0:0": "Date",
        "0:1": "Amount",
        "1:0": "2026-05-01",
        "1:1": 42.5,
        "2:1": True,
    }
    created = await _create_sheet(
        client,
        author,
        _workbook(dimensions={"rows": 100, "cols": 26}, cells=cells),
        name="Q2 Numbers",
    )
    assert created.status_code == 201, created.text
    assert created.json()["file_type"] == "sheet"
    doc_url = author.g(f"/files/{created.json()['id']}")
    response = await client.get(doc_url, headers=author.headers)
    assert response.status_code == 200
    content = response.json()["content"]
    assert content["schema_version"] == 3
    assert content["kind"] == "spreadsheet"
    assert _sheet(content)["cells"] == cells

    patched = await client.patch(
        doc_url,
        headers=author.headers,
        json={"content": _workbook(cells={"0:0": "after", "5:7": 99})},
    )
    assert patched.status_code == 200, patched.text
    assert _sheet(patched.json()["content"])["cells"] == {"0:0": "after", "5:7": 99}

    # Non-canonical numeric keys round-trip as canonical "r:c" — JS emits
    # ``String(number)`` form when the snapshot is hydrated into a Y.Map, so a
    # leading-zero form stored verbatim would silently disappear after a
    # collaboration round-trip. The formatting maps' keys collapse the same way.
    content = await _stored_content(
        client,
        author,
        _workbook(
            cells={
                "01:2": "padded row",
                "3:04": "padded col",
                "0005:0006": "padded both",
                "7:8": "canonical",
            },
            columns={"007": {"width": 90}},
            cellStyles={"01:02": {"style": {"italic": True}}},
        ),
        name="Padded",
    )
    assert _sheet(content)["cells"] == {
        "1:2": "padded row",
        "3:4": "padded col",
        "5:6": "padded both",
        "7:8": "canonical",
    }
    assert _sheet(content)["columns"] == {"7": {"width": 90}}
    assert _sheet(content)["cellStyles"] == {"1:2": {"style": {"italic": True}}}

    # A fresh spreadsheet, and an explicitly empty list of sheets (which an
    # editor could not render), both open on one empty 100x26 sheet.
    for case, empty in (
        ("no content at all", None),
        (
            "an empty list of sheets",
            {"schema_version": 3, "kind": "spreadsheet", "sheets": []},
        ),
    ):
        stored = await _stored_content(client, author, empty, name=f"Empty {case}")
        assert stored["kind"] == "spreadsheet", case
        assert stored["schema_version"] == 3, case
        assert len(stored["sheets"]) == 1, case
        sheet = _sheet(stored)
        assert sheet["id"] == "s1", case
        assert sheet["name"] == "Sheet1", case
        assert sheet["cells"] == {}, case
        assert sheet["dimensions"] == {"rows": 100, "cols": 26}, case
        assert sheet["columns"] == {}, case
        assert sheet["rows"] == {}, case
        assert sheet["cellStyles"] == {}, case
        assert sheet["frozen"] == {"rows": 0, "cols": 0}, case

    # A workbook keeps its sheets, their order, and each sheet's own cells,
    # dimensions, and formatting; a cross-sheet formula is opaque text.
    content = await _stored_content(
        client,
        author,
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                {
                    "id": "s1",
                    "name": "Summary",
                    "dimensions": {"rows": 100, "cols": 26},
                    "cells": {"0:0": "=SUM(Data!A1:A3)"},
                    "frozen": {"rows": 1, "cols": 0},
                },
                {
                    "id": "sabc123",
                    "name": "Data",
                    "dimensions": {"rows": 100, "cols": 26},
                    "cells": {"0:0": 1, "1:0": 2, "2:0": 3},
                    "columns": {"0": {"width": 140}},
                },
            ],
        },
        name="Workbook",
    )
    assert content["schema_version"] == 3
    assert [s["name"] for s in content["sheets"]] == ["Summary", "Data"]
    assert [s["id"] for s in content["sheets"]] == ["s1", "sabc123"]
    assert _sheet(content, 0)["cells"] == {"0:0": "=SUM(Data!A1:A3)"}
    assert _sheet(content, 0)["frozen"] == {"rows": 1, "cols": 0}
    assert _sheet(content, 1)["cells"] == {"0:0": 1, "1:0": 2, "2:0": 3}
    assert _sheet(content, 1)["columns"] == {"0": {"width": 140}}

    # Names are load-bearing (a formula addresses a sheet by name), so the
    # forbidden characters are stripped, the length is capped at Excel's 31,
    # and collisions are broken case-insensitively.
    content = await _stored_content(
        client,
        author,
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                {"id": "s1", "name": "Q1/Q2: *plan*?", "cells": {}},
                {"id": "s2", "name": "budget", "cells": {}},
                {"id": "s3", "name": "BUDGET", "cells": {}},
                {"id": "s4", "name": "   ", "cells": {}},
                {"id": "s5", "name": "x" * 50, "cells": {}},
            ],
        },
        name="Names",
    )
    assert [s["name"] for s in content["sheets"]] == [
        "Q1Q2 plan",
        "budget",
        "BUDGET 2",
        # Nothing usable left; falls back to the positional default.
        "Sheet4",
        "x" * 31,
    ]

    # Two sheets sharing an id would share one Yjs container on the client,
    # so the second is re-issued rather than rejected.
    content = await _stored_content(
        client,
        author,
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                {"id": "s1", "name": "One", "cells": {"0:0": "a"}},
                {"id": "s1", "name": "Two", "cells": {"0:0": "b"}},
            ],
        },
        name="Ids",
    )
    assert len({s["id"] for s in content["sheets"]}) == 2
    assert _sheet(content, 1)["cells"] == {"0:0": "b"}


async def test_formatting_is_kept_clamped_or_dropped_but_never_refused(
    client: AsyncClient, author: Actor
):
    """A fully formatted sheet round-trips. Out-of-range sizes are clamped and
    malformed formatting is stripped, and the file still saves (201, NOT 400):
    formatting failures must never block the user's actual data."""
    content = await _stored_content(
        client,
        author,
        _workbook(
            dimensions={"rows": 100, "cols": 26},
            cells={"0:0": "Revenue", "1:0": 1234.5},
            columns={
                "0": {
                    "width": 180,
                    "format": {"type": "currency", "currency": "USD", "decimals": 2},
                    "style": {"bold": True, "align": "right"},
                }
            },
            rows={"0": {"height": 32, "style": {"bold": True}}},
            cellStyles={
                "1:0": {
                    "style": {"fill": "#ffeecc"},
                    "format": {"type": "fixed", "decimals": 1},
                }
            },
            frozen={"rows": 1, "cols": 1},
        ),
        name="Formatted",
    )
    assert content["schema_version"] == 3
    assert _sheet(content)["columns"] == {
        "0": {
            "width": 180,
            "format": {"type": "currency", "currency": "USD", "decimals": 2},
            "style": {"bold": True, "align": "right"},
        }
    }
    assert _sheet(content)["rows"] == {"0": {"height": 32, "style": {"bold": True}}}
    assert _sheet(content)["cellStyles"] == {
        "1:0": {
            "style": {"fill": "#ffeecc"},
            "format": {"type": "fixed", "decimals": 1},
        }
    }
    assert _sheet(content)["frozen"] == {"rows": 1, "cols": 1}

    # Out-of-range widths/heights/decimals/frozen are clamped, not rejected.
    content = await _stored_content(
        client,
        author,
        _workbook(
            cells={},
            dimensions={"rows": 100, "cols": 26},
            columns={
                "0": {"width": 99999, "format": {"type": "fixed", "decimals": 99}}
            },
            rows={"0": {"height": 0}},
            frozen={"rows": 50, "cols": -3},
        ),
        name="Clamp",
    )
    assert _sheet(content)["columns"]["0"]["width"] == 2000
    assert _sheet(content)["columns"]["0"]["format"]["decimals"] == 10
    assert _sheet(content)["rows"]["0"]["height"] == 16
    assert _sheet(content)["frozen"] == {"rows": 8, "cols": 0}

    # A bad ``align``, a see-through text colour, and an unknown style key are
    # stripped; only the valid ``bold`` survives and the column entry is kept.
    content = await _stored_content(
        client,
        author,
        _workbook(
            cells={"0:0": "data"},
            columns={
                "0": {
                    "style": {
                        "align": "diagonal",
                        "color": "#ff000080",
                        "squiggly": True,
                        "bold": True,
                    },
                    "format": {"type": "bogus"},
                },
                "not-an-index": {"width": 100},
            },
            cellStyles={"garbage-key": {"style": {"bold": True}}},
        ),
        name="Lenient",
    )
    assert _sheet(content)["columns"] == {"0": {"style": {"bold": True}}}
    assert _sheet(content)["cellStyles"] == {}

    # Colours are kept as the app keeps one: lowercased, a preset by its name,
    # and see-through only in a fill. Valid border edges round-trip; a bad
    # style enum, a bad colour, and an unknown edge are dropped.
    content = await _stored_content(
        client,
        author,
        _workbook(
            cells={"0:0": "x"},
            cellStyles={
                "0:0": {
                    "style": {
                        "color": "Teal",
                        "fill": "#FFEE0080",
                        "border": {
                            "top": {"style": "thin", "color": "#ABCDEF"},
                            "bottom": {"style": "huge", "color": "#000000"},
                            "left": {"style": "thick", "color": "red"},
                            "right": {"style": "thin", "color": "#00000080"},
                            "diagonal": {"style": "thin", "color": "#000000"},
                        },
                    }
                }
            },
        ),
        name="Borders",
    )
    assert _sheet(content)["cellStyles"] == {
        "0:0": {
            "style": {
                "color": "teal",
                "fill": "#ffee0080",
                "border": {
                    "top": {"style": "thin", "color": "#abcdef"},
                    "left": {"style": "thick", "color": "red"},
                },
            }
        }
    }

    # Underline/strike/valign/fontSize and number-format grouping + negatives
    # round-trip; fontSize is clamped, bad valign/negatives are dropped.
    content = await _stored_content(
        client,
        author,
        _workbook(
            cells={"0:0": -5},
            cellStyles={
                "0:0": {
                    "style": {
                        "underline": True,
                        "strike": False,
                        "valign": "sideways",
                        "fontSize": 9999,
                    },
                    "format": {
                        "type": "fixed",
                        "decimals": 2,
                        "grouping": True,
                        "negatives": "redParens",
                    },
                },
                "1:0": {
                    "format": {
                        "type": "currency",
                        "currency": "EUR",
                        "decimals": 0,
                        "negatives": "bogus",
                    }
                },
            },
        ),
        name="Tier1",
    )
    assert _sheet(content)["cellStyles"]["0:0"]["style"] == {
        "underline": True,
        "strike": False,
        "fontSize": 96,
    }
    assert _sheet(content)["cellStyles"]["0:0"]["format"] == {
        "type": "fixed",
        "decimals": 2,
        "grouping": True,
        "negatives": "redParens",
    }
    assert _sheet(content)["cellStyles"]["1:0"]["format"] == {
        "type": "currency",
        "currency": "EUR",
        "decimals": 0,
    }


async def test_create_spreadsheet_refuses_a_malformed_payload(
    client: AsyncClient, author: Actor
):
    """Every shape the sheet parser cannot trust is refused the same way, so a
    malformed payload never lands half-read."""
    cases = {
        "a cell holding an object": _workbook(cells={"0:0": {"nested": "object"}}),
        "a schema version we do not speak": {"schema_version": 999, "sheets": []},
        # The single-sheet shapes older releases wrote are no longer read.
        "a version 2 sheet": {
            "schema_version": 2,
            "kind": "spreadsheet",
            "cells": {"0:0": "ok"},
        },
        "cells with no sheet to hold them": {"cells": {"0:0": "ok"}},
        # isinstance(True, int) is True in Python, so the version guard has to
        # refuse a bool rather than read it as the integer 1.
        "a bool where the version goes": {"schema_version": True, "sheets": []},
        # Falsy non-dict containers must reach the type guard rather than being
        # coerced to an empty map.
        "cells that are not a map": _workbook(cells=[]),
        "dimensions that are not a map": _workbook(cells={}, dimensions=[]),
        "columns that are not a map": _workbook(cells={}, columns=[]),
        "v3 sheets that are not a list": {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": {},
        },
        # The cell invariant holds on every sheet, not only the first.
        "a bad cell on a later v3 sheet": {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                {"id": "s1", "name": "Fine", "cells": {"0:0": "ok"}},
                {"id": "s2", "name": "Broken", "cells": {"0:0": {"nested": 1}}},
            ],
        },
    }

    for case, content in cases.items():
        response = await _create_sheet(client, author, content, name="Bad Sheet")
        assert response.status_code == 400, (case, response.text)
        assert response.json()["code"] == "FILE_SPREADSHEET_INVALID_PAYLOAD", case


async def test_nothing_is_stored_while_the_editor_gives_no_answer(
    client: AsyncClient, author: Actor, monkeypatch: pytest.MonkeyPatch
):
    """A create and a save are refused with a code that says to try again, and
    the stored workbook stays as it was."""
    url = author.g(
        f"/files/{await _stored_id(client, author, _workbook(cells={'0:0': 1}))}"
    )

    def no_answer(content: Any) -> dict[str, Any]:
        raise editor_engine.EditorError("timeout")

    with monkeypatch.context() as patched:
        patched.setattr(editor_engine, "sheet_normalize", no_answer)
        saved = await client.patch(
            url, headers=author.headers, json={"content": _workbook(cells={"0:0": 2})}
        )
        created = await _create_sheet(client, author, name="Another")
    for response in (saved, created):
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "QUERY_SHEET_UNREADABLE"

    stored = await client.get(url, headers=author.headers)
    assert _sheet(stored.json()["content"])["cells"] == {"0:0": 1}
    listed = await client.get(author.g("/files"), headers=author.headers)
    assert [file["name"] for file in listed.json()["items"]] == ["Sheet"]


async def test_import_returns_sheets_to_a_writer_without_writing_the_file(
    client: AsyncClient, author: Actor, acting_user
):
    """The file is the permission scope, not the destination — the editor
    adds what comes back to its live workbook itself. Reading a file through
    somebody else's workbook is still a write to it as far as permission goes,
    and only a spreadsheet file reads one."""
    doc_id = await _stored_id(client, author, name="Inventory")
    import_url = author.g(f"/files/{doc_id}/spreadsheet/import")

    response = await client.post(
        import_url,
        headers=author.headers,
        files={"file": ("Q1 sales.csv", b"Item,Qty\nWidget,3\n", "text/csv")},
    )
    assert response.status_code == 200, response.text
    sheets = response.json()["sheets"]
    assert len(sheets) == 1
    assert sheets[0]["name"] == "Q1 sales"
    assert sheets[0]["cells"] == {
        "0:0": "Item",
        "0:1": "Qty",
        "1:0": "Widget",
        "1:1": 3,
    }
    # The file itself is untouched.
    response = await client.get(author.g(f"/files/{doc_id}"), headers=author.headers)
    assert _sheet(response.json()["content"])["cells"] == {}

    response = await client.post(
        import_url,
        headers=author.headers,
        files={"file": ("notes.pdf", b"%PDF-1.4", "application/pdf")},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "FILE_SPREADSHEET_UNREADABLE_FILE"

    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=author.guild,
        initiative=author.initiative,
        initiative_role="member",
    )
    response = await client.post(
        import_url,
        headers=reader.headers,
        files={"file": ("x.csv", b"a,b\n", "text/csv")},
    )
    assert response.status_code in (403, 404)

    created = await client.post(
        author.g("/files"),
        headers=author.headers,
        json={
            "name": "Just notes",
            "initiative_id": author.initiative.id,
            "file_type": "lexical",
            "content": {},
        },
    )
    response = await client.post(
        author.g(f"/files/{created.json()['id']}/spreadsheet/import"),
        headers=author.headers,
        files={"file": ("x.csv", b"a,b\n", "text/csv")},
    )
    assert response.status_code == 400
