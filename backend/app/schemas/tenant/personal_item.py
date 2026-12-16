"""Schemas for what a member keeps about items: opens, bookmarks, subscriptions,
reminders and modes."""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import ConfigDict

from app.core.tools import CONTENT_KINDS
from app.models.tenant.personal_item import ItemMode, ViewSource
from app.schemas.base import SanitizedBaseModel

#: Every built-in tool and everything inside one, as a str enum so a field is
#: validated and OpenAPI lists the values.
ContentKind = Enum("ContentKind", [(k, k) for k in CONTENT_KINDS], type=str)


class ListedMark(str, Enum):
    """The marks a list of tools is read by: the tabs, and the bookmarks."""

    view = "view"
    bookmark = "bookmark"


class PersonalItemState(SanitizedBaseModel):
    """What the reader keeps about one item."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    entity_type: str
    """A tool or anything inside one, a tool plug-in's among them."""
    entity_id: int
    viewed_at: datetime | None = None
    view_source: ViewSource | None = None
    bookmarked_at: datetime | None = None
    subscribed_at: datetime | None = None
    """When they subscribed by hand."""
    subscribed: bool | None = None
    """Whether they are subscribed, by hand or by making it or being named on it."""
    remind_at: datetime | None = None
    """When to remind them of it: tasks only."""
    reminded_at: datetime | None = None
    """When that reminder went out, if it has."""
    mode: ItemMode | None = None
    """The mode they last switched it to; empty until they do."""


class ReminderSet(SanitizedBaseModel):
    """When to remind the reader of a task."""

    remind_at: datetime


class ItemModeSet(SanitizedBaseModel):
    """The mode the reader switched an item to."""

    mode: ItemMode


class PersonalItemRead(SanitizedBaseModel):
    """One tool in the reader's tabs or bookmarks: enough to draw its icon and link
    to it without a fetch per kind, and nothing of its content."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    entity_type: str
    """A tool, a tool plug-in's among them."""
    entity_id: int
    community_id: int
    initiative_id: int | None = None
    """The initiative it is in; ``null`` for something of the whole community."""
    name: str
    viewed_at: datetime | None = None
    bookmarked_at: datetime | None = None
    icon: str | None = None
    """Projects: the emoji on the project itself."""
    file_type: str | None = None
    """Files: what picks the file's own icon and colour."""
    mime_type: str | None = None
    original_filename: str | None = None
