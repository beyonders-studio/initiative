"""The typefaces documents and spreadsheets offer.

Most are open fonts the app ships, Outfit, its own, among them. The rest (Arial,
Calibri, Cambria, Century Gothic, Courier New, Georgia, Times New Roman, Trebuchet MS
and Verdana) are drawn by the device's own copy where it has one, as Windows, macOS and
iOS do. Elsewhere an open font the app ships draws each, with the same letter widths, so
a line breaks in the same place on every device: for Trebuchet MS and Verdana, which
have no such font, the nearest (a line of Fira Sans or DejaVu Sans is within 1% of
theirs). PDF exports draw the same ones (``app/services/export/fonts/README.md``). The
frontend, which ships them (``frontend/src/ui/fonts.ts``), reads this from
``tools.json`` (``scripts/build_tool_records.py``).
"""

from __future__ import annotations

#: Each font's name, in the menu's order, and the CSS ``font-family`` that
#: draws it.
FONTS: dict[str, str] = {
    "Abril Fatface": '"Abril Fatface", serif',
    "Alfa Slab One": '"Alfa Slab One", serif',
    "Anton": "Anton, sans-serif",
    "Arial": 'Arial, "Arimo Variable", sans-serif',
    "Atkinson Hyperlegible": '"Atkinson Hyperlegible", sans-serif',
    "Barlow": "Barlow, sans-serif",
    "Bebas Neue": '"Bebas Neue", sans-serif',
    "Bitter": 'Bitter, "Bitter Variable", serif',
    "Calibri": "Calibri, Carlito, sans-serif",
    "Cambria": "Cambria, Caladea, serif",
    "Caveat": 'Caveat, "Caveat Variable", cursive',
    "Century Gothic": '"Century Gothic", "TeX Gyre Adventor Unkerned", sans-serif',
    "Cinzel": 'Cinzel, "Cinzel Variable", serif',
    "Comic Neue": '"Comic Neue", cursive',
    "Cormorant Garamond": '"Cormorant Garamond", "Cormorant Garamond Variable", serif',
    "Courier New": '"Courier New", Cousine, monospace',
    "Creepster": "Creepster, serif",
    "Crimson Pro": '"Crimson Pro", "Crimson Pro Variable", serif',
    "Dancing Script": '"Dancing Script", "Dancing Script Variable", cursive',
    "DM Sans": '"DM Sans", "DM Sans Variable", sans-serif',
    "EB Garamond": '"EB Garamond", "EB Garamond Variable", serif',
    "Figtree": 'Figtree, "Figtree Variable", sans-serif',
    "Fira Code": '"Fira Code", "Fira Code Variable", monospace',
    "Georgia": 'Georgia, "Gelasio Variable", serif',
    "IBM Plex Mono": '"IBM Plex Mono", monospace',
    "IBM Plex Sans": '"IBM Plex Sans", "IBM Plex Sans Variable", sans-serif',
    "IM Fell English": '"IM Fell English", serif',
    "Inter": 'Inter, "Inter Variable", sans-serif',
    "JetBrains Mono": '"JetBrains Mono", "JetBrains Mono Variable", monospace',
    "Lato": "Lato, sans-serif",
    "Lexend": 'Lexend, "Lexend Variable", sans-serif',
    "Libre Baskerville": '"Libre Baskerville", "Libre Baskerville Variable", serif',
    "Lobster": "Lobster, cursive",
    "Lora": 'Lora, "Lora Variable", serif',
    "MedievalSharp": "MedievalSharp, serif",
    "Merriweather": 'Merriweather, "Merriweather Variable", serif',
    "Montserrat": 'Montserrat, "Montserrat Variable", sans-serif',
    "Nunito": 'Nunito, "Nunito Variable", sans-serif',
    "Open Sans": '"Open Sans", "Open Sans Variable", sans-serif',
    "Oswald": 'Oswald, "Oswald Variable", sans-serif',
    "Outfit": 'Outfit, "Outfit Variable", sans-serif',
    "Pacifico": "Pacifico, cursive",
    "Patrick Hand": '"Patrick Hand", cursive',
    "Playfair Display": '"Playfair Display", "Playfair Display Variable", serif',
    "Poppins": "Poppins, sans-serif",
    "Press Start 2P": '"Press Start 2P", monospace',
    "PT Sans": '"PT Sans", sans-serif',
    "PT Serif": '"PT Serif", serif',
    "Quicksand": 'Quicksand, "Quicksand Variable", sans-serif',
    "Raleway": 'Raleway, "Raleway Variable", sans-serif',
    "Roboto": 'Roboto, "Roboto Variable", sans-serif',
    "Roboto Slab": '"Roboto Slab", "Roboto Slab Variable", serif',
    "Rubik": 'Rubik, "Rubik Variable", sans-serif',
    "Source Sans 3": '"Source Sans 3", "Source Sans 3 Variable", sans-serif',
    "Source Serif 4": '"Source Serif 4", "Source Serif 4 Variable", serif',
    "Special Elite": '"Special Elite", monospace',
    "Times New Roman": '"Times New Roman", Tinos, serif',
    "Trebuchet MS": '"Trebuchet MS", "Fira Sans", sans-serif',
    "Uncial Antiqua": '"Uncial Antiqua", serif',
    "Verdana": 'Verdana, "DejaVu Sans", sans-serif',
    "Work Sans": '"Work Sans", "Work Sans Variable", sans-serif',
}
