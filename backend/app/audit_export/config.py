"""The exporter's settings, read from its environment.

It is started with the server's ``SECRET_KEY`` where its other settings are not
given, takes from it the two things it needs, and starts itself again without
it (:func:`environment_without_the_secret_key`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import make_url

from app.core.key_derivation import derive_database_password, derive_fernet_key

LOGIN = "app_audit_exporter"

#: The salt stored addresses are sealed under (``SALT_EMAIL``).
EMAIL_SALT = b"email"

EMAIL_KEY = "AUDIT_EXPORT_EMAIL_KEY"
DATABASE = "DATABASE_URL_AUDIT_EXPORT"

#: What the exporter must not go on holding: the key everything stored is
#: sealed under, and the other logins.
_DROPPED = (
    "SECRET_KEY",
    "PREVIOUS_SECRET_KEY",
    "JWT_SIGNING_KEY",
    "DATABASE_URL",
    "DATABASE_URL_APP",
    "DATABASE_URL_ADMIN",
    "DATABASE_URL_BACKUP",
    "DATABASE_URL_BOOTSTRAP",
    "DATABASE_URL_QUERY",
)


class SettingMissing(ValueError):
    """A setting the exporter cannot run without."""


def environment_without_the_secret_key(
    environ: Mapping[str, str],
) -> dict[str, str] | None:
    """The environment to start again in, or None when this one is it."""
    if not any(name in environ for name in _DROPPED):
        return None
    kept = {name: value for name, value in environ.items() if name not in _DROPPED}
    secret = environ.get("SECRET_KEY")
    if secret:
        kept.setdefault(EMAIL_KEY, derive_fernet_key(EMAIL_SALT, secret).decode())
        # One owner URL: the app made the login, with a password of its own.
        if environ.get("DATABASE_URL") and not environ.get("DATABASE_URL_APP"):
            url = make_url(environ["DATABASE_URL"]).set(
                username=LOGIN, password=derive_database_password(secret, LOGIN)
            )
            kept.setdefault(DATABASE, url.render_as_string(hide_password=False))
    return kept


@dataclass(frozen=True)
class Mail:
    host: str
    port: int
    secure: bool
    reject_unauthorized: bool
    username: str | None
    password: str | None
    from_address: str


@dataclass(frozen=True)
class ExporterSettings:
    database_url: str
    email_key: str
    #: Where people open Initiative, which is where the download is served too.
    public_url: str
    #: Where the exporter asks the app who a session belongs to.
    app_url: str
    query_url: str
    query_selector: str
    query_token: str | None
    directory: Path
    mail: Mail

    @property
    def secure_cookies(self) -> bool:
        return urlsplit(self.public_url).scheme == "https"


def _flag(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def read_settings(environ: Mapping[str, str]) -> ExporterSettings:
    def required(name: str) -> str:
        value = environ.get(name, "").strip()
        if not value:
            raise SettingMissing(f"{name} must be set for the audit log exporter")
        return value

    public_url = required("APP_URL").rstrip("/")
    secure = _flag(environ.get("SMTP_SECURE"), False)
    return ExporterSettings(
        database_url=required(DATABASE),
        email_key=required(EMAIL_KEY),
        public_url=public_url,
        app_url=(environ.get("AUDIT_EXPORT_APP_URL") or public_url).rstrip("/"),
        query_url=required("AUDIT_LOG_QUERY_URL").rstrip("/"),
        query_selector=environ.get("AUDIT_LOG_QUERY_SELECTOR") or '{stream="audit"}',
        query_token=environ.get("AUDIT_LOG_QUERY_TOKEN") or None,
        directory=Path(environ.get("AUDIT_EXPORT_DIR") or "/app/audit-exports"),
        mail=Mail(
            host=required("SMTP_HOST"),
            port=int(environ.get("SMTP_PORT") or (465 if secure else 587)),
            secure=secure,
            reject_unauthorized=_flag(environ.get("SMTP_REJECT_UNAUTHORIZED"), True),
            username=environ.get("SMTP_USERNAME") or None,
            password=environ.get("SMTP_PASSWORD") or None,
            from_address=required("SMTP_FROM_ADDRESS"),
        ),
    )
