"""The slug rule and the first free suffixed slug."""

from app.services.tenant.names import slugify, unique_slug


def test_a_slug_keeps_the_alphabet_and_takes_the_first_free_suffix():
    assert slugify("  Release Notes: v2.0!  ", fallback="page") == "release-notes-v2-0"
    assert slugify("Café — menu", fallback="page") == "caf-menu"
    assert slugify("???", fallback="page") == "page"
    assert slugify("abc def", fallback="page", max_length=4) == "abc"

    assert unique_slug("notes", set()) == "notes"
    assert unique_slug("notes", {"notes", "notes-2"}) == "notes-3"
    assert unique_slug("abcdef", {"abcdef"}, max_length=6) == "abcd-2"
