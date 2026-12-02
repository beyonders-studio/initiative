"""Unit tests for CSV export helpers, focused on formula neutralization.

``build_csv`` is the single choke point through which every exported cell
flows (used by the guild and platform user exports). A cell whose value begins
with a formula trigger (``=``, ``+``, ``-``, ``@``, tab, or carriage return)
must be prefixed with a single quote so spreadsheet apps treat it as text
rather than evaluating it as a formula.
"""

from __future__ import annotations

import csv
import io

from app.services.platform import csv_export


def _parse(body: bytes) -> list[list[str]]:
    """Strip the UTF-8 BOM and parse the CSV body into a list of rows."""
    text = body.decode("utf-8")
    text = text.removeprefix("﻿")
    return list(csv.reader(io.StringIO(text)))


_FORMULA = 'HYPERLINK("http://evil","x")'


def test_build_csv_neutralizes_only_a_leading_formula_trigger() -> None:
    cases = [
        # A cell starting with any trigger character is prefixed with a quote.
        *(
            (f"{t}{_FORMULA}", f"'{t}{_FORMULA}")
            for t in ("=", "+", "-", "@", "\t", "\r")
        ),
        # Values that don't begin with one are written verbatim, a trigger in
        # the middle included.
        *(
            (benign, benign)
            for benign in (
                "Ada Admin",
                "ada.admin@example.com",
                "Initiative: project_manager",
                "0.50.2",
                "https://example.com",
                "",
                "Foo=Bar",
                "a-b-c",
            )
        ),
        # Non-string cells are stringified without spurious quoting, and None
        # is an empty cell rather than 'None'. A number is never quoted,
        # whatever its sign: it is data a spreadsheet reads as a number.
        (42, "42"),
        (-5, "-5"),
        (-0.25, "-0.25"),
        (True, "True"),
        (None, ""),
    ]
    for cell, written in cases:
        got = _parse(csv_export.build_csv(["value"], [[cell]]))[1][0]
        assert got == written, (cell, got)

    # Headers flow through the same neutralization as data cells.
    rows = _parse(csv_export.build_csv(["=evil"], [["safe"]]))
    assert rows[0][0] == "'=evil"
    assert rows[1][0] == "safe"
