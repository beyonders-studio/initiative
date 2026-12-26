#!/usr/bin/env python3
"""Write the characters Insert › Symbol offers, from Unicode's own data.

    cd backend && uv run python ../scripts/build_symbols.py

Run by hand to take a newer Unicode, or after changing ``GROUPS`` or the export
fonts; the output, ``frontend/src/ui/symbols/``, is committed:

- ``groups.json``: each group's characters, with Unicode's names. Only those a
  PDF export has a glyph for, so a symbol put in a document is in its PDF too.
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

#: The groups the panel jumps between, each with its everyday symbols, which
#: come first, and the Unicode blocks the rest are from, in Unicode's order. An
#: everyday symbol is in this group whatever block it is from.
#:
#: The writing systems people type with a keyboard of their own are left out,
#: and so is Basic Latin, which is every keyboard's.
GROUPS = {
    "punctuation": (
        "•◦‣⁃·–—…“”‘’„‚«»‹›¡¿§¶†‡‰′″¦",
        ("General Punctuation", "Supplemental Punctuation"),
    ),
    "currency": ("€£¥¢₹₩₽₺₴₦₫₱₪¤", ("Currency Symbols",)),
    "math": (
        "≠≈≤≥±×÷−∞√∑∏∫∆∂½¼¾⅓⅔⅛⅜⅝⅞¹²³°µ∈∉∩∪⊂⊃⊆⊇∅∀∃¬∧∨∴∝∠⊥∥",
        (
            "Mathematical Operators",
            "Superscripts and Subscripts",
            "Number Forms",
            "Miscellaneous Mathematical Symbols-A",
            "Miscellaneous Mathematical Symbols-B",
            "Supplemental Mathematical Operators",
            "Mathematical Alphanumeric Symbols",
        ),
    ),
    "arrows": (
        "→←↑↓↔↕↗↘↙↖⇒⇐⇔↩↪↵↺↻➔➜➤",
        (
            "Arrows",
            "Supplemental Arrows-A",
            "Supplemental Arrows-B",
            "Miscellaneous Symbols and Arrows",
        ),
    ),
    "shapes": (
        "■□▪▫●○◆◇▲△▼▽▶◀",
        ("Geometric Shapes", "Block Elements", "Box Drawing"),
    ),
    "signs": (
        "✓✔✗✘☐☑☒★☆©®™℠№♥♦♣♠♪♫☎✉⚠⌘⌥⇧",
        (
            "Miscellaneous Symbols",
            "Dingbats",
            "Miscellaneous Technical",
            "Letterlike Symbols",
            "Enclosed Alphanumerics",
            "Playing Cards",
        ),
    ),
    "greek": ("αβγδεζηθικλμνξοπρσςτυφχψωΓΔΘΛΞΠΣΦΨΩ", ("Greek and Coptic",)),
    "letters": (
        "éèêëáàâäãåæçíìîïñóòôöõøœßúùûüÿÉÈÊËÁÀÂÄÃÅÆÇÍÌÎÏÑÓÒÔÖÕØŒÚÙÛÜŸ",
        (
            "Latin-1 Supplement",
            "Latin Extended-A",
            "Latin Extended-B",
            "Latin Extended Additional",
            "IPA Extensions",
            "Spacing Modifier Letters",
        ),
    ),
    "cyrillic": ("абвгдежзийклмнопрстуфхцчшщъыьэюя", ("Cyrillic",)),
}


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
    everyday = {char for first, _ in GROUPS.values() for char in first}
    groups = {}
    for group, (first, blocks) in GROUPS.items():
        rest = (chr(code) for block in blocks for code in ranges[block])
        groups[group] = {
            char: unicodedata.name(char).lower()
            for char in [*first, *(char for char in rest if char not in everyday)]
            # Letters, numbers, punctuation and symbols: what can be seen.
            if ord(char) in drawn and unicodedata.category(char)[0] in "LNPS"
        }
    OUT.mkdir(exist_ok=True)
    write("groups.json", groups)
    offered = {char for symbols in groups.values() for char in symbols}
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
