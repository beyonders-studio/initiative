"""The typefaces documents and spreadsheets offer.

Outfit is the app's own. Each of the others is drawn by the device's own copy
where it has one, as Windows, macOS and iOS do. Elsewhere an open font the app ships draws it, with the same letter
widths, so a line breaks in the same place on every device: for Trebuchet MS
and Verdana, which have no such font, the nearest (a line of Fira Sans or
DejaVu Sans is within 1% of theirs). PDF exports draw the same ones
(``app/services/export/fonts/README.md``). The frontend, which ships them
(``frontend/src/ui/fonts.ts``), reads this from ``tools.json``
(``scripts/build_tool_records.py``).
"""

from __future__ import annotations

#: Each font's name, in the menu's order, and the CSS ``font-family`` that
#: draws it.
FONTS: dict[str, str] = {
    "Arial": 'Arial, "Arimo Variable", sans-serif',
    "Calibri": "Calibri, Carlito, sans-serif",
    "Cambria": "Cambria, Caladea, serif",
    "Courier New": '"Courier New", Cousine, monospace',
    "Georgia": 'Georgia, "Gelasio Variable", serif',
    "Outfit": 'Outfit, "Outfit Variable", sans-serif',
    "Times New Roman": '"Times New Roman", Tinos, serif',
    "Trebuchet MS": '"Trebuchet MS", "Fira Sans", sans-serif',
    "Verdana": 'Verdana, "DejaVu Sans", sans-serif',
}
