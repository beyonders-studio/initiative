"""A theme's twelve colors: their steps, and what a theme kept with three has
for the rest."""

import pytest
from pydantic import ValidationError

from app.schemas.color import THEME_COLORS, office_theme_color, theme_hex, theme_slot
from app.schemas.tenant.brand import ThemeColors

THREE = {"primary": "#2563EB", "secondary": "#64748b", "accent": "#f59e0b"}


def test_every_theme_color_is_one_an_office_file_names() -> None:
    for kept in THEME_COLORS:
        found = theme_slot(kept)
        assert found is not None
        slot, share = found
        # As a file rounds it.
        assert office_theme_color(slot.office, share + 0.002) == kept
    assert office_theme_color("accent1", 0.7) is None


def test_a_theme_kept_with_three_colors_has_the_rest_worked_out() -> None:
    colors = ThemeColors.model_validate(THREE)
    assert colors.accent4 == theme_hex("theme:primary-lighter-40", colors.model_dump())
    assert (colors.dark1, colors.light1) == ("#000000", "#ffffff")
    given = ThemeColors.model_validate(THREE | {"accent4": "#112233"})
    assert given.accent4 == "#112233"


def test_a_theme_without_an_accent_is_refused() -> None:
    with pytest.raises(ValidationError):
        ThemeColors.model_validate({**THREE, "accent": "nope"})
