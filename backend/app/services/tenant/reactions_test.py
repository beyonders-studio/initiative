"""The emoji rule a reaction is held to. That every reactable kind has a
resolver is a row in ``app/core/registry_coverage_test.py``."""

from app.core.emoji import MAX_EMOJI_CODEPOINTS, validate_emoji
from app.schemas.tenant.reaction import SUGGESTED_EMOJI


def test_a_reaction_is_one_real_emoji_and_never_text():
    """Every suggested emoji validates, as do real emoji sequences; anything
    that would render as text is refused."""
    accepted = [
        *SUGGESTED_EMOJI,
        "\N{THUMBS UP SIGN}\N{EMOJI MODIFIER FITZPATRICK TYPE-4}",  # skin tone
        (
            "\N{REGIONAL INDICATOR SYMBOL LETTER U}"
            "\N{REGIONAL INDICATOR SYMBOL LETTER S}"
        ),  # flag
        "1\N{VARIATION SELECTOR-16}\N{COMBINING ENCLOSING KEYCAP}",  # keycap
    ]
    refused = [
        "",
        "   ",
        "lgtm",
        "<img src=x onerror=1>",
        "\N{THUMBS UP SIGN} nice",
        "a\N{THUMBS UP SIGN}",
        "\N{THUMBS UP SIGN}" * (MAX_EMOJI_CODEPOINTS + 1),
    ]

    wrong = []
    for emoji in accepted:
        try:
            if validate_emoji(emoji) != emoji:
                wrong.append(emoji)
        except ValueError:
            wrong.append(emoji)
    for value in refused:
        try:
            validate_emoji(value)
        except ValueError:
            continue
        wrong.append(value)
    assert not wrong, wrong
