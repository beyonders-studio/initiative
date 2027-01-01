"""A color as the app keeps it, and the types its fields take.

A kept color is one string: a preset's name (:data:`app.core.palette.PRESET_HEX`),
which every theme draws in a shade of its own, or a hex ``#rrggbb``; a field
that takes transparency also takes ``#rrggbbaa``. No color is ``None``, and an
empty string arrives as it. A brand color and the platform's accent are hex
alone (:data:`HexColorStr`): shades are worked out from them, and a name has no
one value to work them out from.

In a document's text and a spreadsheet's cells a color may also be one of its
file's theme colors (:data:`THEME_COLORS`): ``theme:<role>``, or one of Office's
lighter and darker steps of it, ``theme:<role>-lighter-80``. It is kept as its
role and step, so it follows the theme; the file's theme gives the hex
(:func:`theme_hex`).

Each check is spelled out rather than matched against one pattern, so what a
color may be reads as exactly that.
"""

from __future__ import annotations

import colorsys
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import AfterValidator

from app.core.palette import PRESET_HEX

_HEX_DIGITS = frozenset("0123456789abcdef")

#: The roles a brand's colors are kept under.
ColorRole = Literal["primary", "secondary", "accent"]

#: Office's steps of a theme color, each the share of the way its lightness
#: moves toward white (lighter) or black (darker). The two darks only have
#: room to get lighter, and the two lights darker, so each has its own five.
_STEPS = {
    "lighter-80": 0.8,
    "lighter-60": 0.6,
    "lighter-40": 0.4,
    "darker-25": -0.25,
    "darker-50": -0.5,
}


@dataclass(frozen=True)
class ThemeSlot:
    """One of a theme's twelve colors, which are the ones an Office file's
    theme holds."""

    #: What it is kept under. The first three accents are the brand's roles.
    role: str
    #: What an Office file calls it (ECMA-376, ``a:clrScheme``).
    office: str
    #: What it is in the brand, or in a theme kept with the brand's roles
    #: alone: a hex, or a step of one of the three; ``None`` for those.
    brand: str | None = None
    steps: Mapping[str, float] = field(default_factory=lambda: dict(_STEPS))


#: A theme's colors, in the order Office's pickers show them. The two link
#: colors come last and have no steps: the pickers leave them out.
THEME_SLOTS: tuple[ThemeSlot, ...] = (
    ThemeSlot(
        "light1",
        "lt1",
        "#ffffff",
        {
            "darker-5": -0.05,
            "darker-15": -0.15,
            "darker-25": -0.25,
            "darker-35": -0.35,
            "darker-50": -0.5,
        },
    ),
    ThemeSlot(
        "dark1",
        "dk1",
        "#000000",
        {
            "lighter-50": 0.5,
            "lighter-35": 0.35,
            "lighter-25": 0.25,
            "lighter-15": 0.15,
            "lighter-5": 0.05,
        },
    ),
    ThemeSlot(
        "light2",
        "lt2",
        "#e7e6e6",
        {
            "darker-10": -0.1,
            "darker-25": -0.25,
            "darker-50": -0.5,
            "darker-75": -0.75,
            "darker-90": -0.9,
        },
    ),
    ThemeSlot("dark2", "dk2", "#44546a"),
    ThemeSlot("primary", "accent1"),
    ThemeSlot("secondary", "accent2"),
    ThemeSlot("accent", "accent3"),
    ThemeSlot("accent4", "accent4", "theme:primary-lighter-40"),
    ThemeSlot("accent5", "accent5", "theme:secondary-lighter-40"),
    ThemeSlot("accent6", "accent6", "theme:accent-lighter-40"),
    ThemeSlot("hyperlink", "hlink", "#155dfc", {}),
    ThemeSlot("followed", "folHlink", "#7c3aed", {}),
)
SLOTS_BY_ROLE: dict[str, ThemeSlot] = {slot.role: slot for slot in THEME_SLOTS}
SLOTS_BY_OFFICE: dict[str, ThemeSlot] = {slot.office: slot for slot in THEME_SLOTS}

THEME_PREFIX = "theme:"
#: Every theme color as it is kept: each role, and each of its steps.
THEME_COLORS: frozenset[str] = frozenset(
    f"{THEME_PREFIX}{slot.role}{suffix}"
    for slot in THEME_SLOTS
    for suffix in ("", *(f"-{step}" for step in slot.steps))
)
#: How far a file's share may be from a step's and still be it: files round.
_STEP_ROUNDING = 0.01


def _is_hex(value: str, digits: int) -> bool:
    return (
        len(value) == digits + 1
        and value[0] == "#"
        and all(character in _HEX_DIGITS for character in value[1:])
    )


def hex_color(value: str) -> str:
    """``value`` as ``#rrggbb`` in lower case. Anything else raises."""
    color = value.strip().lower()
    if not _is_hex(color, 6):
        raise ValueError("a color is #rrggbb")
    return color


def stored_color(
    value: str | None, *, alpha: bool = False, theme: bool = False
) -> str | None:
    """``value`` as a color is kept: ``None`` for no color, else a preset's
    name or ``#rrggbb`` (or ``#rrggbbaa`` with ``alpha``, and a theme color
    with ``theme``), in lower case. Anything else raises."""
    color = (value or "").strip().lower()
    if not color:
        return None
    if (
        color in PRESET_HEX
        or _is_hex(color, 6)
        or (alpha and _is_hex(color, 8))
        or (theme and color in THEME_COLORS)
    ):
        return color
    if alpha:
        raise ValueError("a color is a preset's name, #rrggbb or #rrggbbaa")
    raise ValueError("a color is a preset's name or #rrggbb")


def _stored_alpha_color(value: str | None) -> str | None:
    return stored_color(value, alpha=True)


def required_color(value: str) -> str:
    """:func:`stored_color`, for a thing that always has a color: no color is
    refused."""
    color = stored_color(value)
    if color is None:
        raise ValueError("a color is required")
    return color


def lightness(color: str) -> float:
    """How light a ``#rrggbb`` is, from 0, black, to 1, white."""
    channels = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
    return (max(channels) + min(channels)) / 510


def white_reads_on(fill: str) -> bool:
    """Whether text on a ``#rrggbb`` fill is drawn white rather than dark, by
    the brightness the editors go by (``getContrastingTextColor``)."""
    red, green, blue = (int(fill[i : i + 2], 16) for i in (1, 3, 5))
    return red * 299 + green * 587 + blue * 114 < 140_000


def hex_on_white(value: str | None) -> str | None:
    """A kept color as ``#rrggbb``, for what draws it outside the browser, on
    white: a preset is its light value, and a see-through ``#rrggbbaa`` is
    laid over white. ``None`` for no color and for anything that is not one."""
    color = PRESET_HEX.get(value or "", value or "").lower()
    if _is_hex(color, 6):
        return color
    if not _is_hex(color, 8):
        return None
    opacity = int(color[7:], 16) / 255
    return "#" + "".join(
        f"{round(int(color[i : i + 2], 16) * opacity + 255 * (1 - opacity)):02x}"
        for i in (1, 3, 5)
    )


def theme_hex(value: str, colors: Mapping[str, str]) -> str | None:
    """A theme color as ``#rrggbb``, worked out from the theme's ``colors`` by
    role as Office works out its steps: the lightness moved toward white or
    black. ``None`` for anything that is not a theme color."""
    found = theme_slot(value)
    if found is None:
        return None
    slot, share = found
    color = colors.get(slot.role)
    if color is None or not _is_hex(color, 6):
        return None
    if not share:
        return color
    red, green, blue = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    hue, lightness, saturation = colorsys.rgb_to_hls(red, green, blue)
    lightness = (
        lightness + (1 - lightness) * share if share > 0 else lightness * (1 + share)
    )
    return "#" + "".join(
        f"{round(channel * 255):02x}"
        for channel in colorsys.hls_to_rgb(hue, lightness, saturation)
    )


def theme_slot(value: str) -> tuple[ThemeSlot, float] | None:
    """A kept theme color's slot, and the share its step moves the lightness
    (0 for the color itself); ``None`` for anything that is not one."""
    if value not in THEME_COLORS:
        return None
    role, _, step = value.removeprefix(THEME_PREFIX).partition("-")
    slot = SLOTS_BY_ROLE[role]
    return slot, slot.steps[step] if step else 0.0


def office_theme_color(office: str, share: float = 0.0) -> str | None:
    """An Office file's theme color as it is kept: the slot ``office`` names,
    its lightness moved by ``share``. ``None`` where that is none of the
    slot's steps, and for a name that is no slot's."""
    slot = SLOTS_BY_OFFICE.get(office)
    if slot is None:
        return None
    if abs(share) < _STEP_ROUNDING / 2:
        return f"{THEME_PREFIX}{slot.role}"
    for step, moves in slot.steps.items():
        if abs(moves - share) <= _STEP_ROUNDING:
            return f"{THEME_PREFIX}{slot.role}-{step}"
    return None


#: A color a person picks: a preset's name, ``#rrggbb``, or ``None`` for none.
ColorStr = Annotated[str | None, AfterValidator(stored_color)]
#: A color for a thing that always has one (a tag, a status, a task type, a
#: calendar): a preset's name or ``#rrggbb``.
RequiredColorStr = Annotated[str, AfterValidator(required_color)]
#: A color that may be see-through: :data:`ColorStr`, or ``#rrggbbaa``.
AlphaColorStr = Annotated[str | None, AfterValidator(_stored_alpha_color)]
#: ``#rrggbb`` and nothing else.
HexColorStr = Annotated[str, AfterValidator(hex_color)]


#: Where each family of hues ends, in degrees, as the preset it is.
_HUES = (
    (15, "red"),
    (36, "orange"),
    (45, "amber"),
    (68, "yellow"),
    (95, "lime"),
    (165, "green"),
    (182, "teal"),
    (199, "cyan"),
    (245, "blue"),
    (255, "indigo"),
    (290, "purple"),
    (335, "pink"),
    (350, "rose"),
    (360, "red"),
)


def preset_like(color: str) -> str:
    """The preset an app that has none of ours means by ``color``, a
    ``#rrggbb``: its hue's, or ``gray``, or ``contrast`` for black and what is
    nearly black. A preset has a shade for a light page and one for a dark."""
    red, green, blue = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    hue, light, saturation = colorsys.rgb_to_hls(red, green, blue)
    if light < 0.2 or (saturation < 0.25 and light < 0.3):
        return "contrast"
    if saturation < 0.25:
        return "gray"
    if 15 <= hue * 360 < 45 and light < 0.35:
        return "brown"
    return next(name for end, name in _HUES if hue * 360 <= end)
