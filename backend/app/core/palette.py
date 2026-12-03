"""The colours Initiative picks a new row's colour from, and the named colors
every color picker offers (``PRESET_COLORS``).

Muted mid-tones spanning the wheel, so a grid of randomly coloured rows reads
as calm and each stays distinct. A built-in counter takes one as it is made,
and a tool plug-in's colour field that defaults to ``random`` takes one per
row from its column's default. The frontend reads them from ``tools.json``
(``scripts/build_tool_records.py``).
"""

from __future__ import annotations

from dataclasses import dataclass

COLOR_PALETTE: tuple[str, ...] = (
    # reds / roses
    "#C25B5B",
    "#B5746B",
    "#C77B7B",
    # oranges
    "#C2855B",
    "#BC8A5F",
    "#CC8E63",
    # ambers / yellows
    "#C2A35B",
    "#B8A55C",
    "#C7B86A",
    # limes / greens
    "#9DB063",
    "#84A35C",
    "#6FA06B",
    "#5FA07E",
    # teals / cyans
    "#5B9E9E",
    "#5F97A0",
    "#6B8F9E",
    # blues
    "#5B7FC2",
    "#6B82B5",
    "#7088B0",
    # indigos / violets
    "#6F6FB0",
    "#7B6BB5",
    "#8A6FB0",
    # purples / orchids
    "#9E6BA0",
    "#A86B97",
    "#B06B8A",
    # pinks
    "#C25B86",
    "#B57088",
    # warm / cool neutrals
    "#8A7B6B",
    "#9E8F7E",
    "#7E8579",
)


@dataclass(frozen=True)
class PresetColor:
    """One of the named colors every color picker offers.

    A color a person picks from these is stored as its ``name``, and each
    theme declares what the name looks like in its light and dark modes
    (``frontend/src/lib/themes.ts``), so a picked preset suits whatever theme
    its reader has. ``light`` and ``dark`` are the default theme's, as hex:
    ``light`` is what an export, an email or the API turns the name into.
    ``token`` names the app color tied to the preset: the text color that
    ``contrast`` is, black on a light page and white on a dark one, and the
    destructive, warning and success colors that red, yellow and green are.
    """

    name: str
    light: str
    dark: str
    token: str | None = None


#: The presets, most wanted first: a community's brand colors take the
#: picker's places from the end of this list.
PRESET_COLORS: tuple[PresetColor, ...] = (
    PresetColor("contrast", "#000000", "#ffffff", "foreground"),
    PresetColor("red", "#e7000b", "#ff6467", "destructive"),
    PresetColor("orange", "#f54900", "#ff8904", None),
    PresetColor("yellow", "#c57c00", "#f4bd3b", "warning"),
    PresetColor("green", "#009966", "#3bcf98", "success"),
    PresetColor("blue", "#155dfc", "#51a2ff", None),
    PresetColor("purple", "#9810fa", "#c27aff", None),
    PresetColor("pink", "#e60076", "#fb64b6", None),
    PresetColor("gray", "#62748e", "#90a1b9", None),
    PresetColor("teal", "#009689", "#00d5be", None),
    PresetColor("indigo", "#4f39f6", "#7c86ff", None),
    PresetColor("brown", "#973c00", "#ca8043", None),
    PresetColor("amber", "#e17100", "#ffb900", None),
    PresetColor("lime", "#5ea500", "#9ae600", None),
    PresetColor("cyan", "#0092b8", "#00d3f2", None),
    PresetColor("rose", "#ec003f", "#ff637e", None),
)

#: The order a picker shows the presets in.
PRESET_RAINBOW: tuple[str, ...] = (
    "contrast",
    "gray",
    "brown",
    "red",
    "rose",
    "orange",
    "amber",
    "yellow",
    "lime",
    "green",
    "teal",
    "cyan",
    "blue",
    "indigo",
    "purple",
    "pink",
)

#: Each preset's light value by name, for whatever turns a stored name into a
#: color outside the browser.
PRESET_HEX: dict[str, str] = {preset.name: preset.light for preset in PRESET_COLORS}
