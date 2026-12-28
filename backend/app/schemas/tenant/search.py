"""Payloads for guild-wide search."""

from __future__ import annotations

from pydantic import ConfigDict

from app.schemas.base import DocumentedModel, MentionStr
from app.schemas.query import PageMeta


class SearchHit(DocumentedModel):
    """One thing found.

    ``entity_type``/``entity_id`` name what was found. ``tool``/``tool_id`` name
    the thing it lives in — a task's project, a calendar event's calendar — which
    is what a client needs to build a route to it, and is the entity itself for a
    tool's own row.
    """

    model_config = ConfigDict(from_attributes=True)

    entity_type: str
    entity_id: int
    title: str
    snippet: str | None = None
    initiative_id: int | None = None
    tool: str | None = None
    tool_id: int | None = None
    folder_path: list[str] | None = None
    """The folders it is in, the top one first; ``null`` in none."""


class SearchResults(PageMeta):
    items: list[SearchHit]
    fuzzy: bool = False
    """Whether nothing matched what was typed and these are the closest
    titles instead."""


class SearchSuggestion(DocumentedModel):
    """A jump-to target for a picker: enough to render and route."""

    model_config = ConfigDict(from_attributes=True)

    entity_type: str
    """The kind of thing it is."""
    entity_id: int
    """Which one."""
    title: MentionStr
    """What it is called; for a comment, its opening words."""
    initiative_id: int | None = None
    tool: str | None = None
    """The kind of the tool it is in, or its own when it is a tool."""
    tool_id: int | None = None
    """That tool."""
    can_write: bool = False
    """Whether the reader may change it, not only open it."""
    tool_title: str | None = None
    """What the tool it is in is called; ``null`` for something that is a
    tool itself."""
    initiative_name: str | None = None
    """What its initiative is called."""
    folder_path: list[str] | None = None
    """The folders it is in, the top one first; ``null`` in none."""
