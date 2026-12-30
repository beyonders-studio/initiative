import pytest
from fastapi import HTTPException

from app.core.messages import CommonMessages
from app.core.user_input_validators import (
    NEXT_PATH_MAX_LENGTH,
    is_safe_next_path,
    normalize_timezone,
    resolve_zone,
    zone_is_metric,
)


def test_a_zone_outside_the_united_states_is_metric():
    """The older names browsers report count as the place they name, and a
    zone that names no place is not metric."""
    for zone in ("Europe/Berlin", "America/Toronto", "Asia/Calcutta"):
        assert zone_is_metric(zone), zone
    for zone in (
        "America/New_York",
        "America/Indianapolis",
        "America/Indiana/Knox",
        "Pacific/Honolulu",
        "US/Pacific",
        "UTC",
        "Etc/GMT+5",
    ):
        assert not zone_is_metric(zone), zone


def test_a_zone_resolves_to_itself_or_utc_and_a_requested_one_is_checked():
    """A stored zone that names none resolves to UTC; a requested one is
    trimmed, blank is none, and one that names no zone is refused."""
    assert resolve_zone("Europe/Berlin").key == "Europe/Berlin"
    for value in (None, "", "Not/AZone", "America", "../../etc/passwd", "a\x00b"):
        assert resolve_zone(value).key == "UTC", value

    assert normalize_timezone("  Pacific/Auckland ") == "Pacific/Auckland"
    assert normalize_timezone("UTC") == "UTC"
    assert normalize_timezone(None) is None
    assert normalize_timezone("   ") is None
    for value in ("Not/AZone", "America", "../../etc/passwd", "utc"):
        with pytest.raises(HTTPException) as exc:
            normalize_timezone(value)
        assert exc.value.status_code == 400, value
        assert exc.value.detail == CommonMessages.UNKNOWN_TIMEZONE, value


def test_only_a_same_origin_path_is_a_safe_next_path():
    for value in ("/", "/c/5/projects/3", "/settings?tab=auth", "/c/5/files/7#section"):
        assert is_safe_next_path(value), value
    accepted = [
        value
        for value in (
            "",
            "relative/path",
            "//evil.example",
            "https://evil.example/x",
            "http://evil.example/x",
            "/a\\b",
            "\\\\evil.example",
            "/a\x00b",
            "/a\nb",
            "/" + "x" * NEXT_PATH_MAX_LENGTH,
        )
        if is_safe_next_path(value)
    ]
    assert not accepted, accepted
