#!/usr/bin/env python3
"""Write the characters Insert › Symbol offers, from Unicode's own data.

    cd backend && uv run python ../scripts/build_symbols.py

Run by hand to take a newer Unicode, or after changing ``BLOCKS`` or the export
fonts; the output, ``frontend/src/ui/symbols/``, is committed:

- ``blocks.json``: each block's characters in Unicode's order, with Unicode's
  names. Only those a PDF export has a glyph for, so a symbol put in a document
  is in its PDF too.
- ``names.<language>.json``: CLDR's name for a character in that language, then
  the other words it is searched by, where CLDR has them.
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from urllib.request import urlopen

from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "backend/app/services/export/fonts"
OUT = ROOT / "frontend/src/ui/symbols"

BLOCKS_URL = "https://www.unicode.org/Public/17.0.0/ucd/Blocks.txt"
CLDR_URL = (
    "https://raw.githubusercontent.com/unicode-org/cldr-json/49.1.0/cldr-json/"
    "cldr-annotations-full/annotations/{}/annotations.json"
)
LANGUAGES = ("en", "de", "es", "fr")

#: Unicode's blocks of symbols, and of the Latin, Greek and Cyrillic letters.
#: The writing systems people type with a keyboard of their own are left out,
#: and so is Basic Latin, which is every keyboard's.
BLOCKS = (
    "Latin-1 Supplement",
    "Latin Extended-A",
    "Latin Extended-B",
    "IPA Extensions",
    "Spacing Modifier Letters",
    "Greek and Coptic",
    "Cyrillic",
    "Latin Extended Additional",
    "General Punctuation",
    "Superscripts and Subscripts",
    "Currency Symbols",
    "Letterlike Symbols",
    "Number Forms",
    "Arrows",
    "Mathematical Operators",
    "Miscellaneous Technical",
    "Enclosed Alphanumerics",
    "Box Drawing",
    "Block Elements",
    "Geometric Shapes",
    "Miscellaneous Symbols",
    "Dingbats",
    "Miscellaneous Mathematical Symbols-A",
    "Supplemental Arrows-A",
    "Supplemental Arrows-B",
    "Miscellaneous Mathematical Symbols-B",
    "Supplemental Mathematical Operators",
    "Miscellaneous Symbols and Arrows",
    "Supplemental Punctuation",
    "Mathematical Alphanumeric Symbols",
    "Playing Cards",
)


def fetch(url: str) -> str:
    with urlopen(url) as response:
        return response.read().decode()


def write(name: str, data: object) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2)
    # A character's words on one line.
    text = re.sub(
        r"\[\s+([^\[\]]*?)\s+\]", lambda m: f"[{re.sub(r'\s*\n\s*', ' ', m[1])}]", text
    )
    (OUT / name).write_text(text + "\n")


def main() -> None:
    drawn = {
        code
        for font in FONTS.glob("*.ttf")
        for code in (TTFont(font).getBestCmap() or ())
    }
    ranges = {
        name: range(int(start, 16), int(end, 16) + 1)
        for start, end, name in re.findall(
            r"(?m)^(\w+)\.\.(\w+); (.+)$", fetch(BLOCKS_URL)
        )
    }
    blocks = {
        re.sub(r"\W+", "-", name.lower()): {
            chr(code): unicodedata.name(chr(code)).lower()
            for code in ranges[name]
            # Letters, numbers, punctuation and symbols: what can be seen.
            if code in drawn and unicodedata.category(chr(code))[0] in "LNPS"
        }
        for name in BLOCKS
    }
    OUT.mkdir(exist_ok=True)
    write("blocks.json", blocks)
    offered = {char for chars in blocks.values() for char in chars}
    for language in LANGUAGES:
        cldr = json.loads(fetch(CLDR_URL.format(language)))["annotations"][
            "annotations"
        ]
        write(
            f"names.{language}.json",
            {
                char: list(dict.fromkeys([*words["tts"], *words.get("default", [])]))
                for char, words in cldr.items()
                if char in offered and "tts" in words
            },
        )


if __name__ == "__main__":
    main()
