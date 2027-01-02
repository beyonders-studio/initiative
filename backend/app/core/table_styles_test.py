"""The table styles are ones the editors can draw."""

from app.core.table_styles import TABLE_PARTS, TABLE_STYLES, TABLE_STYLES_BY_NAME


def test_each_style_has_its_own_name_and_known_parts() -> None:
    assert len(TABLE_STYLES_BY_NAME) == len(TABLE_STYLES)
    for spec in TABLE_STYLES:
        assert set(spec.parts) <= set(TABLE_PARTS)
