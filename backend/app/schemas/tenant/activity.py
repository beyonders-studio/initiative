"""The activity feed's entries, as the API sends them."""

from __future__ import annotations

from datetime import datetime

from pydantic import AwareDatetime, ConfigDict, Field, model_validator

from app.core.search import SearchEntityType
from app.core.tools import Tool
from app.schemas.base import DocumentedModel, MentionStr, SanitizedBaseModel
from app.schemas.platform.user import UserPublic
from app.services.tenant.activity_feed import PAGE_SIZE, FeedView, Verb


class ActivityQuery(DocumentedModel):
    """What a request asks the feed for. Narrowed to one initiative, or to one
    tool: ``tool`` with ``tool_id``, which come together or not at all."""

    view: FeedView = FeedView.all
    initiative_id: int | None = None
    tool: Tool | None = None
    tool_id: int | None = None
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=PAGE_SIZE, ge=1, le=50)

    @model_validator(mode="after")
    def _tool_with_its_id(self) -> ActivityQuery:
        if (self.tool is None) != (self.tool_id is None):
            raise ValueError("tool and tool_id come together")
        return self


class CatchUpRequest(DocumentedModel):
    """What a catch-up covers: what changed since ``since`` (the change log's
    whole window without one), in the community or in one tool."""

    since: AwareDatetime | None = None
    tool: Tool | None = None
    tool_id: int | None = None

    @model_validator(mode="after")
    def _tool_with_its_id(self) -> CatchUpRequest:
        if (self.tool is None) != (self.tool_id is None):
            raise ValueError("tool and tool_id come together")
        return self


class ActivityEntry(SanitizedBaseModel):
    """One item, and what people and plug-ins did to it lately."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    entity_type: SearchEntityType
    entity_id: int
    title: MentionStr
    initiative_id: int | None = None
    initiative_name: str | None = None
    tool: Tool | None = None
    """The kind of the tool it is in."""
    tool_id: int | None = None
    tool_title: str | None = None
    latest: datetime
    """When the latest of it happened."""
    verbs: list[Verb]
    """What happened, each once."""
    fields: list[str]
    """What was edited on it, each once: its fields by name, ``body``
    for its text."""
    editable: bool = False
    """Whether the reader may edit it, which reading its history takes."""
    actors: list[UserPublic]
    """The people who did it, latest first."""
    installs: list[int]
    """The plug-ins that did, by install, latest first: up to three with the
    people, who come first."""
    actor_count: int
    """How many people and plug-ins did, the ones named included."""


class ActivityFeedPage(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    items: list[ActivityEntry]
    page: int
    page_size: int
    has_next: bool
