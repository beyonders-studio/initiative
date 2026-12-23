"""What the settings page reads and writes.

The registry travels with the response, so the page renders whatever categories
this build has rather than carrying its own copy of the list. Adding a category
is then one entry in ``app.core.notification_categories`` and four locale files.
"""

from datetime import UTC, datetime, timedelta

from pydantic import AliasChoices, ConfigDict, Field, field_validator, model_validator

from app.core.notification_categories import (
    CategoryGroup,
    Channel,
    NotificationCategory,
)
from app.models.platform.user_notification_prefs import DigestCadence, EmailCadence
from app.schemas.base import SanitizedBaseModel
from app.services.platform.notification_prefs import (
    DEFAULT_DIGEST_CLOCK,
    DEFAULT_DIGEST_WEEKDAY,
    MAX_PAUSE_DAYS,
)


def _valid_clock(value: str) -> str:
    hour, _, minute = value.partition(":")
    if not (hour.isdigit() and minute.isdigit()):
        raise ValueError("expected HH:MM")
    if not (0 <= int(hour) <= 23 and 0 <= int(minute) <= 59):
        raise ValueError("expected HH:MM")
    return f"{int(hour):02d}:{int(minute):02d}"


class QuietHours(SanitizedBaseModel):
    """A nightly window, in the account's own timezone. Wraps midnight."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    start: str
    end: str

    @field_validator("start", "end")
    @classmethod
    def _clock(cls, value: str) -> str:
        return _valid_clock(value)


class EmailSchedule(SanitizedBaseModel):
    """When this account reads its mail."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    cadence: EmailCadence = EmailCadence.instant
    at: str = DEFAULT_DIGEST_CLOCK
    """HH:MM in the account's own timezone, for the daily and weekly slots."""
    weekday: int = Field(default=DEFAULT_DIGEST_WEEKDAY, ge=1, le=7)
    """ISO weekday, Monday is 1."""
    personal_instant: bool = True
    """Whether what another person addressed to this account skips the queue."""

    @field_validator("at")
    @classmethod
    def _clock(cls, value: str) -> str:
        return _valid_clock(value)


class DigestSchedule(SanitizedBaseModel):
    """When one digest goes out."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    cadence: DigestCadence = DigestCadence.daily
    at: str
    """HH:MM in the account's own timezone."""
    weekday: int = Field(default=DEFAULT_DIGEST_WEEKDAY, ge=1, le=7)
    """ISO weekday, Monday is 1, for a weekly digest."""

    @field_validator("at")
    @classmethod
    def _clock(cls, value: str) -> str:
        return _valid_clock(value)


class PauseRead(SanitizedBaseModel):
    """A stand-down in force, as the settings page shows it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    since: datetime
    until: datetime


class NotificationCategoryRead(SanitizedBaseModel):
    """One row of the settings grid, described by the backend."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    category: NotificationCategory
    group: CategoryGroup
    personal: bool
    """Addressed to this account by another person: what email sends straight away, and
    what the inbox's Mentions filter shows."""
    community_scoped: bool = Field(
        validation_alias=AliasChoices("community_scoped", "guild_scoped")
    )
    """Whether muting a community reaches it."""
    per_community: bool
    """Whether each community can switch this row off on its own."""
    mutable_channels: list[Channel]
    """The channels the account may switch off. Any other is always on."""
    defaults: dict[Channel, bool]


class CommunityNotificationSettings(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    community_id: int = Field(validation_alias=AliasChoices("community_id", "guild_id"))
    community_name: str = Field(
        validation_alias=AliasChoices("community_name", "guild_name")
    )
    muted: bool = False
    """Nothing from this community at all, a direct mention included."""
    off: list[NotificationCategory] = Field(default_factory=list)
    """The rows switched off in this community only, on every channel."""


class NotificationPreferencesRead(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    categories: list[NotificationCategoryRead]
    """Every kind of notification, with how the account gets it."""
    settings: dict[str, dict[str, bool]] = Field(default_factory=dict)
    """What the account has changed. Anything absent takes its category's default."""
    quiet_hours: QuietHours | None = None
    email: EmailSchedule = Field(default_factory=EmailSchedule)
    """When email goes out; the defaults for an account that has chosen nothing."""
    digests: dict[NotificationCategory, DigestSchedule] = Field(default_factory=dict)
    """When each digest goes out, for every digest category."""
    pause: PauseRead | None = None
    """The pause in force, or ``null``."""
    max_pause_days: int = MAX_PAUSE_DAYS
    """The longest a pause may run, in days."""
    respect_presence: bool = True
    """Whether to hold off while the account is already looking."""
    communities: list[CommunityNotificationSettings] = Field(
        default_factory=list, validation_alias=AliasChoices("communities", "guilds")
    )


class NotificationChannelSet(SanitizedBaseModel):
    """One switch being moved, for the whole account."""

    category: NotificationCategory
    channel: Channel
    enabled: bool


class CommunityRowSet(SanitizedBaseModel):
    """One row switched on or off in one community, on every channel."""

    community_id: int
    category: NotificationCategory
    enabled: bool


class CommunityMuteSet(SanitizedBaseModel):
    community_id: int
    muted: bool


class NotificationPreferencesUpdate(SanitizedBaseModel):
    """A partial write: only what moved.

    Whole-document writes would make two open settings tabs clobber each other,
    and a single switch is what the page actually sends.
    """

    channels: list[NotificationChannelSet] = Field(default_factory=list)
    rows: list[CommunityRowSet] = Field(default_factory=list)
    mutes: list[CommunityMuteSet] = Field(default_factory=list)
    quiet_hours: QuietHours | None = None
    clear_quiet_hours: bool = False
    """Set to turn quiet hours off; sending ``quiet_hours`` as ``null``
    changes nothing."""
    email: EmailSchedule | None = None
    digests: dict[NotificationCategory, DigestSchedule] = Field(default_factory=dict)
    """The digests whose schedule changes, each whole."""
    pause_from: datetime | None = None
    """When a pause begins; now when omitted."""
    pause_until: datetime | None = None
    """When the pause ends. Every pause has an end."""
    clear_pause: bool = False
    """Set to end the pause, which sends everything it held."""
    respect_presence: bool | None = None

    @field_validator("pause_from", "pause_until")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value if value.tzinfo else value.replace(tzinfo=UTC)

    @model_validator(mode="after")
    def _a_real_window(self) -> NotificationPreferencesUpdate:
        if self.pause_until is None:
            if self.pause_from is not None:
                raise ValueError("a pause needs an end date")
            return self
        now = datetime.now(UTC)
        start = self.pause_from or now
        if self.pause_until <= start:
            raise ValueError("a pause must end after it begins")
        if self.pause_until <= now:
            raise ValueError("a pause must end in the future")
        if self.pause_until - now > timedelta(days=MAX_PAUSE_DAYS):
            raise ValueError(f"a pause may not run beyond {MAX_PAUSE_DAYS} days")
        return self
