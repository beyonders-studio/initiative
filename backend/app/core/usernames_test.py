"""What a name part may be, and what a seed turns into."""

import pytest

from app.core import usernames
from app.core.usernames import UsernameError


def test_validate_accepts_a_name_part_and_refuses_the_rest():
    for name in ("foobar", "abc", "a_b-c", "jordan2", "x" * 32, "FooBar"):
        assert usernames.validate(name) == name.lower()

    for name, code in (
        ("ab", "USERNAME_TOO_SHORT"),
        ("x" * 33, "USERNAME_TOO_LONG"),
        ("foo bar", "USERNAME_INVALID_CHARACTERS"),
        ("foo.bar", "USERNAME_INVALID_CHARACTERS"),
        ("foo@bar", "USERNAME_INVALID_CHARACTERS"),
        # ``#`` separates the two halves of a handle, so it cannot be in one.
        ("foo#bar", "USERNAME_INVALID_CHARACTERS"),
        ("foo--bar", "USERNAME_INVALID_CHARACTERS"),
        ("foo-", "USERNAME_INVALID_CHARACTERS"),
        ("1jordan", "USERNAME_MUST_START_WITH_LETTER"),
        ("-jordan", "USERNAME_MUST_START_WITH_LETTER"),
        # Digits alone would read as a discriminator rather than a name.
        ("1234", "USERNAME_MUST_START_WITH_LETTER"),
        ("admin", "USERNAME_RESERVED"),
        ("support", "USERNAME_RESERVED"),
    ):
        with pytest.raises(UsernameError) as exc:
            usernames.validate(name)
        assert exc.value.code == code, name


def test_slugify_reduces_a_typed_name_or_gives_up():
    for seed, expected in (
        ("Jordan", "jordan"),
        ("Jordan Drako", "jordan-drako"),
        ("  Jordan  ", "jordan"),
        ("Renée", "renee"),
        ("O'Brien", "obrien"),
        # Nothing usable.
        (None, None),
        ("", None),
        ("   ", None),
        ("!!!", None),
        ("ab", None),
        ("12", None),
        # An SSO account with no name claim stored its address as its display
        # name, so the seed has to refuse one.
        ("jordan@example.com", None),
        ("Jordan <jordan@example.com>", None),
    ):
        assert usernames.slugify(seed) == expected, seed


def test_generated_names_are_valid_and_numbers_in_range():
    for _ in range(50):
        usernames.validate(usernames.random_name())
    for _ in range(200):
        assert 0 <= usernames.random_discriminator() <= 9999


def test_handle_text_formats_and_splits():
    """The number is always four digits. A typed term's number is digits;
    anything else after the ``#`` is not a discriminator, so the whole term
    stays a name search."""
    assert usernames.format_handle("foobar", 12) == "foobar#0012"
    assert usernames.format_handle("foobar", 1234) == "foobar#1234"
    assert usernames.format_handle("foobar", 0) == "foobar#0000"

    for term, expected in (
        ("foobar", ("foobar", None)),
        ("foobar#1234", ("foobar", "1234")),
        ("foobar#12", ("foobar", "12")),
        ("foobar#", ("foobar", None)),
        ("foobar#ab", ("foobar#ab", None)),
    ):
        assert usernames.parse_handle(term) == expected, term
