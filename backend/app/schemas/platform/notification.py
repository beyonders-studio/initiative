from datetime import datetime
from typing import Any

from pydantic import AliasChoices, ConfigDict, Field

from app.models.platform.notification import NotificationType
from app.schemas.base import SanitizedBaseModel


class NotificationRead(SanitizedBaseModel):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    type: NotificationType
    data: dict[str, Any]
    created_at: datetime
    read_at: datetime | None = None
    community_id: int | None = Field(
        default=None, validation_alias=AliasChoices("community_id", "guild_id")
    )
    """The community it happened in, where it happened in one."""
    initiative_id: int | None = None
    tool: str | None = None


class RedactedAlert(SanitizedBaseModel):
    """The kind-only wording a phone's push carries where content is
    redacted."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    title: str
    body: str


class NotificationAlertRead(SanitizedBaseModel):
    """What the desktop app shows for one line."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    notification: NotificationRead
    redacted: RedactedAlert | None = None
    """Text to show instead of the notification's own, where the server or the community
    hides what it is about."""


class NotificationListResponse(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    notifications: list[NotificationRead]
    unread_count: int | None = None
    """Every unread notification the reader has, on the first page; null on the pages
    after it."""
    next_cursor: str | None = None
    """The next page, or null at the end of the list."""


class NotificationPlace(SanitizedBaseModel):
    """One place with unread activity. Every level is optional: a direct
    message names none of them, a membership notice only a community, a
    comment on a task all of them down to the task."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    community_id: int | None = Field(
        default=None, validation_alias=AliasChoices("community_id", "guild_id")
    )
    initiative_id: int | None = None
    tool: str | None = None
    resource_id: int | None = None
    """The tool's row: the project, calendar or wiki the item is in."""
    subject_type: str | None = None
    """The item itself: ``task``, ``calendar_event``, ``wiki_page``, or a tool's own
    kind, and its id."""
    subject_id: int | None = None


class UnreadPlacesResponse(SanitizedBaseModel):
    """Where the dots go. No counts anywhere — the popover shows the list."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    places: list[NotificationPlace]


class SubjectReadRequest(SanitizedBaseModel):
    """The item its reader just opened."""

    community_id: int
    subject_type: str = Field(max_length=32)
    subject_id: int


class SubjectReadResponse(SanitizedBaseModel):
    """What was unread on the item, for its page to show for this visit."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    comment_ids: list[int]
    """The comments the read lines named."""
    since: datetime | None = None
    """Where a rolled-up comment line began: every comment after it by somebody else was
    unread. Null when no such line was."""


class NotificationCountResponse(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    unread_count: int
