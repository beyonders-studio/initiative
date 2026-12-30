"""Cross-endpoint validators for user-supplied profile fields.

These were originally module-private helpers in
``app.api.v1.platform_endpoints.users``. Moving them here lets the registration
endpoint (``app.api.v1.platform_endpoints.auth``) reuse the same rules without
reaching across to a sibling endpoint's underscore-prefixed symbol.
"""

from __future__ import annotations

from zoneinfo import ZoneInfo

from fastapi import HTTPException, status

from app.core.messages import CommonMessages, UserMessages


def resolve_zone(value: str | None) -> ZoneInfo:
    """The zone a stored IANA name refers to, or UTC when it is missing or
    names no zone. For values already saved, where a drifted profile field
    must not fail the work that reads it."""
    try:
        return ZoneInfo(value or "UTC")
    except KeyError, ValueError, OSError:
        return ZoneInfo("UTC")


def normalize_timezone(value: str | None) -> str | None:
    """Validate an IANA timezone name (e.g. ``"America/Los_Angeles"``) sent
    in a request.

    Returns the trimmed value when valid, ``None`` for missing/blank
    input, and raises ``400 UNKNOWN_TIMEZONE`` for anything that names no
    zone.
    """
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    if resolve_zone(cleaned).key != cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=CommonMessages.UNKNOWN_TIMEZONE,
        )
    return cleaned


#: The zones of the United States and its territories, where lengths are in
#: inches and paper is US Letter. Browsers still report some by an older name
#: (``America/Indianapolis``), so those are here too.
_US_ZONES = frozenset(
    [
        "America/Adak",
        "America/Anchorage",
        "America/Atka",
        "America/Boise",
        "America/Chicago",
        "America/Denver",
        "America/Detroit",
        "America/Fort_Wayne",
        "America/Indianapolis",
        "America/Juneau",
        "America/Knox_IN",
        "America/Los_Angeles",
        "America/Louisville",
        "America/Menominee",
        "America/Metlakatla",
        "America/New_York",
        "America/Nome",
        "America/Phoenix",
        "America/Puerto_Rico",
        "America/Shiprock",
        "America/Sitka",
        "America/St_Thomas",
        "America/Virgin",
        "America/Yakutat",
        "Pacific/Guam",
        "Pacific/Honolulu",
        "Pacific/Johnston",
        "Pacific/Midway",
        "Pacific/Pago_Pago",
        "Pacific/Saipan",
        "Pacific/Samoa",
        "Pacific/Wake",
    ]
)
_US_ZONE_PREFIXES = (
    "America/Indiana/",
    "America/Kentucky/",
    "America/North_Dakota/",
    "US/",
)


def zone_is_metric(zone: str) -> bool:
    """Whether an IANA zone is somewhere that measures in metric. One that
    names no place (``UTC``, ``Etc/GMT+5``, ``EST5EDT``) says nothing, so it
    is not."""
    return (
        "/" in zone
        and not zone.startswith(("Etc/", *_US_ZONE_PREFIXES))
        and zone not in _US_ZONES
    )


# 0 == "at the time of the event"; reminders are turned off via the
# email/push toggles, not via this lead time.
ALLOWED_REMINDER_MINUTES = {0, 5, 10, 15, 30, 60, 1440}


def normalize_reminder_minutes(value: int | str | None) -> int | None:
    """Validate the event-reminder lead time in minutes.

    ``None`` is passed through (legacy "off"); ``0`` means "at the time of the
    event". Any other value must be one of the allowed presets (5, 10, 15, 30
    min, 1 hour, 1 day); raises ``400 USER_INVALID_REMINDER_MINUTES`` otherwise.
    """
    if value is None:
        return None
    try:
        number = int(value)
    except TypeError, ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=UserMessages.INVALID_REMINDER_MINUTES,
        )
    if number not in ALLOWED_REMINDER_MINUTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=UserMessages.INVALID_REMINDER_MINUTES,
        )
    return number


#: The clock conventions an account can pick between. ``system`` names none:
#: the browser's locale decides, which is what every account did before the
#: setting existed, so it is the default and the upgrade changes nothing.
TIME_FORMATS = frozenset({"system", "12", "24"})


def normalize_time_format(value: str | None) -> str | None:
    """Validate a clock convention (``system``, ``12``, or ``24``)."""
    if value is None:
        return None
    candidate = str(value).strip()
    if candidate not in TIME_FORMATS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=UserMessages.INVALID_TIME_FORMAT,
        )
    return candidate


def normalize_week_starts_on(value: int | str | None) -> int | None:
    """Validate a Sunday-Saturday weekday index (0–6)."""
    if value is None:
        return None
    try:
        number = int(value)
    except TypeError, ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=UserMessages.INVALID_WEEK_START,
        )
    if number < 0 or number > 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=UserMessages.INVALID_WEEK_START,
        )
    return number


# Provider slugs form the login URLs (/auth/{slug}/login), so the alphabet is
# fixed: lowercase ASCII letters, digits, and inner dashes.
PROVIDER_SLUG_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-")
PROVIDER_SLUG_MAX_LENGTH = 64


def validate_provider_slug(value: str) -> str:
    """Return ``value`` if it is a well-formed provider slug, else raise
    :class:`ValueError` naming the violated rule."""
    if not 1 <= len(value) <= PROVIDER_SLUG_MAX_LENGTH:
        raise ValueError(f"slug must be 1-{PROVIDER_SLUG_MAX_LENGTH} characters")
    if not set(value) <= PROVIDER_SLUG_CHARS:
        raise ValueError("slug may contain only lowercase letters, digits, and dashes")
    if value.startswith("-") or value.endswith("-"):
        raise ValueError("slug may not start or end with a dash")
    return value


def is_valid_provider_slug(value: str) -> bool:
    try:
        validate_provider_slug(value)
    except ValueError:
        return False
    return True


# A mail name and an address name are a DNS label and an email address's local
# part at once: the provider slug's alphabet, at most a DNS label's 63
# characters.
MAIL_LABEL_MAX_LENGTH = 63


def validate_mail_label(value: str) -> str:
    """Return ``value`` if it is a well-formed mail name or address name, else
    raise :class:`ValueError` naming the violated rule."""
    if len(value) > MAIL_LABEL_MAX_LENGTH:
        raise ValueError(f"name must be 1-{MAIL_LABEL_MAX_LENGTH} characters")
    return validate_provider_slug(value)


# The longest hostname DNS carries, and how many domains one provider lists.
EMAIL_DOMAIN_MAX_LENGTH = 253
EMAIL_DOMAINS_MAX = 100


def validate_email_domains(values: list[str]) -> list[str]:
    """The domains an address can end in, lowercased and each once, else raise
    :class:`ValueError`. A domain is two or more DNS labels; an address's own
    domain is compared in the same form (``normalize_email``)."""
    domains = list(dict.fromkeys(value.strip().lower() for value in values))
    for domain in domains:
        labels = domain.split(".")
        try:
            if len(domain) > EMAIL_DOMAIN_MAX_LENGTH or len(labels) < 2:
                raise ValueError
            for label in labels:
                validate_mail_label(label)
        except ValueError:
            raise ValueError(f"{domain!r} is not a domain such as example.com")
    return domains


# Post-login return paths must stay inside the SPA: a single-slash-rooted
# relative path with no scheme, host, or backslash forms. Long enough for a
# plug-in's authorize request, which comes back to its page with its query.
NEXT_PATH_MAX_LENGTH = 2048


def is_safe_next_path(value: str) -> bool:
    """Whether ``value`` is a same-origin SPA path a login flow may return to."""
    if not value or len(value) > NEXT_PATH_MAX_LENGTH:
        return False
    if not value.startswith("/") or value.startswith("//"):
        return False
    if "\\" in value:
        return False
    return all(ord(ch) >= 0x20 for ch in value)
