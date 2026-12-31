# Bundled export fonts

**Outfit** — the same typeface the web UI uses, embedded so exported PDFs match
the app's look. Licensed under the SIL Open Font License 1.1 (see
`OFL-Outfit.txt`); Copyright 2021 The Outfit Project Authors
(https://github.com/Outfitio/Outfit-Fonts).

**Arimo, Tinos, Cousine, Gelasio, Carlito and Caladea** — the open fonts the
editor draws where a device lacks Arial, Times New Roman, Courier New, Georgia,
Calibri and Cambria, with the same letter widths (`app/core/fonts.py`). A PDF draws text set in one of
those fonts, or a theme naming one, in its stand-in (`stand_ins` in
`templates/_common.typ`). Each is licensed under the SIL Open Font License 1.1
(see `OFL-<name>.txt`), from https://github.com/google/fonts (`ofl/<name>/`).

**TeX Gyre Adventor Unkerned** — Century Gothic's stand-in: TeX Gyre Adventor
2.501 (https://ctan.org/pkg/tex-gyre) cut with fontTools' subsetter to its
encoded glyphs and the `ccmp`, `locl`, `mark` and `mkmk` features. Its letters
and digits have Century Gothic's widths, but Century Gothic has no kerning or
ligatures, and with them a line is up to 2% shorter. A few signs (`+ = < > /`)
and bold brackets are wider. It is renamed because the GUST Font License asks
that of a changed font (see `LICENSE-TeXGyreAdventorUnkerned.txt`). The web app
ships the same cuts as WOFF2 (`frontend/src/ui/font-files/`).

**DejaVu Sans and Fira Sans** — the nearest open fonts to Verdana and Trebuchet
MS, which have none with the same letter widths: a line set in DejaVu Sans is
99% of Verdana's width (Arimo's is 86%), one in Fira Sans 99.6% of Trebuchet
MS's (Arimo's 96%). DejaVu Sans 2.37 is from
https://github.com/dejavu-fonts/dejavu-fonts/releases (Bitstream Vera licence,
DejaVu's changes public domain; see `LICENSE-DejaVuSans.txt`); Fira Sans is
Google Fonts' static files, under the SIL Open Font License 1.1 (see
`OFL-FiraSans.txt`).

**The rest** are the other fonts the menus offer (`app/core/fonts.py`), from
https://github.com/google/fonts at regular and bold, upright and italic, where
the font has them. Each is licensed under the SIL Open Font License 1.1 (see
`OFL-<name>.txt`), but for Roboto Slab and Special Elite, under the Apache
License 2.0 (see `LICENSE-<name>.txt`).

Static instances were generated from the Google Fonts variable fonts (Outfit:
Regular 400, Medium 500, SemiBold 600, Bold 700, ExtraBold 800; Arimo and Gelasio: 400 and 700, upright and
italic) with `fonttools varLib.instancer --static --update-name-table` — Typst
0.15 selects the default (Thin) instance from a variable font rather than the
requested weight, so static cuts are required for correct weights. Tinos,
Cousine, Carlito and Caladea are Google Fonts' static files as published, and
so are those of the rest that Google Fonts has no variable font of. The others
were cut at 400 and 700, with every other axis at its default.

Outfit has no italic, so a browser slants its letters. `Outfit-Italic.ttf` and
`Outfit-BoldItalic.ttf` are its Regular and Bold slanted the same way (a shear of
0.25), as Typst slants none itself.

The renderer loads this directory via `font_paths` while keeping
`ignore_system_fonts=True`, so output stays deterministic (only the
typst-wheel fonts + these). Typst's automatic glyph fallback covers marks
a font lacks (e.g. the checklist boxes ☑ ☐).
