"""The published ideas, as anybody reads them."""

from __future__ import annotations

from datetime import datetime

from app.schemas.base import SanitizedBaseModel
from app.schemas.query import PageMeta


class IdeaStatusRead(SanitizedBaseModel):
    """A status of the Ideas board, under the name the team gave it."""

    id: int
    name: str
    color: str | None = None
    icon: str | None = None
    """The status's icon, by name."""
    category: str
    """``todo``, ``in_progress`` or ``done``; a ``done`` idea is closed."""


class IdeaRead(SanitizedBaseModel):
    """One published idea."""

    task_id: int
    title: str
    status: IdeaStatusRead
    """The status it reads as: a shipped idea reads as shipped once the release it
    shipped in is this server's, and as the board's last in-progress status before then.
    """
    votes: int
    voted: bool
    """Whether the reader voted for it; false for somebody signed out."""
    closed: bool
    """A closed idea keeps its votes and takes no change to them."""
    created_at: datetime
    updated_at: datetime | None = None
    category: str | None = None
    """Its category's name, where it has one."""
    release: str | None = None
    """The release it shipped in, where it reads as shipped."""
    summary: str | None = None
    """The first paragraph of its description, as plain text; in a list."""
    description: str | None = None
    """Only on one idea's own page."""


class IdeaCategoryCount(SanitizedBaseModel):
    """One category, and how many of the ideas the list can show are in it."""

    name: str
    count: int


class IdeaListRead(PageMeta):
    """A page of the published ideas, the statuses they read as, and the
    categories they are in."""

    items: list[IdeaRead]
    statuses: list[IdeaStatusRead]
    categories: list[IdeaCategoryCount]
    """Each category with an idea the list can show, the category filter aside, in the
    field's order."""


class IdeaRoadmapColumn(SanitizedBaseModel):
    """One status on the roadmap, and the ideas that read as it."""

    status: IdeaStatusRead
    items: list[IdeaRead]


class IdeaRoadmapRead(SanitizedBaseModel):
    """The board's in-progress statuses in its order, then its shipped
    status."""

    columns: list[IdeaRoadmapColumn]
