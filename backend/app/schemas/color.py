"""A color as the app keeps it, and the types its fields take.

A kept color is one string: a preset's name (:data:`app.core.palette.PRESET_HEX`),
which every theme draws in a shade of its own, or a hex ``#rrggbb``; a field
that takes transparency also takes ``#rrggbbaa``. No color is ``None``, and an
empty string arrives as it. A brand color and the platform's accent are hex
alone (:data:`HexColorStr`): shades are worked out from them, and a name has no
one value to work them out from.

Each check is spelled out rather than matched against one pattern, so what a
color may be reads as exactly that.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator

from app.core.palette import PRESET_HEX

_HEX_DIGITS = frozenset("0123456789abcdef")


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


def stored_color(value: str | None, *, alpha: bool = False) -> str | None:
    """``value`` as a color is kept: ``None`` for no color, else a preset's
    name or ``#rrggbb`` (or ``#rrggbbaa`` with ``alpha``), in lower case.
    Anything else raises."""
    color = (value or "").strip().lower()
    if not color:
        return None
    if color in PRESET_HEX or _is_hex(color, 6) or (alpha and _is_hex(color, 8)):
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


#: A color a person picks: a preset's name, ``#rrggbb``, or ``None`` for none.
ColorStr = Annotated[str | None, AfterValidator(stored_color)]
#: A color for a thing that always has one (a tag, a status, a task type, a
#: calendar): a preset's name or ``#rrggbb``.
RequiredColorStr = Annotated[str, AfterValidator(required_color)]
#: A color that may be see-through: :data:`ColorStr`, or ``#rrggbbaa``.
AlphaColorStr = Annotated[str | None, AfterValidator(_stored_alpha_color)]
#: ``#rrggbb`` and nothing else.
HexColorStr = Annotated[str, AfterValidator(hex_color)]
