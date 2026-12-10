"""A community's uploaded brand fonts, as a PDF or a Word file draws them.

An upload may be TrueType, OpenType, WOFF or WOFF2, and Typst and Word read
only the first two, so each is decoded to its font. A variable font is cut at
regular and bold, since Typst would otherwise draw its thinnest instance. Each
cut is named as the brand names the font, which is the name a document's text
and theme give it: the family the file names itself can be anything.
"""

from __future__ import annotations

import io

from fontTools.ttLib import TTFont, sfnt
from fontTools.varLib.instancer import instantiateVariableFont

#: The most an upload may decode to. A font is a few megabytes at most, and
#: fontTools' own limit (300 MiB, and 100 times the upload) would still let a
#: 2 MB upload take 200 MB of an export worker's memory.
sfnt.WOFF_MAX_DECOMPRESSED_SIZE = 32 * 1024 * 1024  # ty: ignore[invalid-assignment] — fontTools' documented setting

#: The weights a cut is made at, and whether it is the bold one.
_CUTS = ((400, False), (700, True))


def font_cuts(data: bytes, name: str) -> dict[bool, bytes]:
    """``data``, an uploaded font file, as TrueType or OpenType cuts named
    ``name``, keyed by whether the cut is bold. Raises on a file that is not a
    font."""
    font = TTFont(io.BytesIO(data))
    font.flavor = None
    if "fvar" not in font:
        return {False: _named(font, name, bold=False)}
    weight = next((axis for axis in font["fvar"].axes if axis.axisTag == "wght"), None)
    cuts: dict[bool, bytes] = {}
    for wanted, bold in _CUTS:
        if weight is None and bold:
            break
        location = (
            {"wght": min(max(wanted, weight.minValue), weight.maxValue)}
            if weight
            else {}
        )
        cut = instantiateVariableFont(font, location, static=True)
        cuts[bold] = _named(cut, name, bold=bold)
    return cuts


def _named(font: TTFont, name: str, *, bold: bool) -> bytes:
    """``font`` saved as the ``name`` family's regular or bold cut, as Word
    links a family's cuts (its name records 1 and 2, and its bold bits)."""
    style = "Bold" if bold else "Regular"
    table = font["name"]
    # The typographic and WWS family names win over the legacy one where a
    # font has them.
    for name_id in (1, 2, 4, 16, 17, 21, 22):
        table.removeNames(nameID=name_id)
    for name_id, value in ((1, name), (2, style), (4, f"{name} {style}")):
        table.setName(value, name_id, 3, 1, 0x409)
    # Its weight, and the bold and regular bits, an italic one's left as it is.
    os2 = font["OS/2"]
    os2.usWeightClass = 700 if bold else 400
    os2.fsSelection = (os2.fsSelection & ~0x60) | (0x20 if bold else 0x40)
    font["head"].macStyle = (font["head"].macStyle & ~1) | int(bold)
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()
