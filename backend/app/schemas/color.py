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
from typing import Annotated, Literal, get_args

from pydantic import AfterValidator

from app.core.palette import PRESET_HEX

_HEX_DIGITS = frozenset("0123456789abcdef")

#: The roles a brand's colors and a theme's are kept under.
ColorRole = Literal["primary", "secondary", "accent"]

#: Office's steps of a theme color, each the share of the way its lightness
#: moves toward white (lighter) or black (darker).
THEME_STEPS: dict[str, float] = {
    "lighter-80": 0.8,
    "lighter-60": 0.6,
    "lighter-40": 0.4,
    "darker-25": -0.25,
    "darker-50": -0.5,
}
THEME_PREFIX = "theme:"
#: Every theme color as it is kept: each role, and each of its steps.
THEME_COLORS: frozenset[str] = frozenset(
    f"{THEME_PREFIX}{role}{suffix}"
    for role in get_args(ColorRole)
    for suffix in ("", *(f"-{step}" for step in THEME_STEPS))
)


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
    if value not in THEME_COLORS:
        return None
    role, _, step = value.removeprefix(THEME_PREFIX).partition("-")
    color = colors.get(role)
    if color is None or not _is_hex(color, 6):
        return None
    if not step:
        return color
    share = THEME_STEPS[step]
    red, green, blue = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    hue, lightness, saturation = colorsys.rgb_to_hls(red, green, blue)
    lightness = (
        lightness + (1 - lightness) * share if share > 0 else lightness * (1 + share)
    )
    return "#" + "".join(
        f"{round(channel * 255):02x}"
        for channel in colorsys.hls_to_rgb(hue, lightness, saturation)
    )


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
