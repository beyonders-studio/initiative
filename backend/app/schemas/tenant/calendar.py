from __future__ import annotations

from pydantic import Field

from app.models.tenant.calendar import DEFAULT_CALENDAR_COLOR
from app.schemas.base import MentionStr, SanitizedBaseModel, TitleStr, reject_null
from app.schemas.color import RequiredColorStr
from app.schemas.query import PageMeta
from app.schemas.tenant.archive import ToolCan
from app.schemas.tenant.property import PropertiesOnCreate
from app.schemas.tenant.resource_grant import ResourceGrantSchema, initiative_readable
from app.schemas.tenant.tool import ToolSummaryBase


class CalendarBase(SanitizedBaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: MentionStr | None = None
    color: str = Field(default=DEFAULT_CALENDAR_COLOR, max_length=32)
    """The calendar's color, which its events are drawn in."""


class CalendarCreate(CalendarBase, PropertiesOnCreate):
    name: TitleStr = Field(..., min_length=1, max_length=255)
    color: RequiredColorStr = Field(default=DEFAULT_CALENDAR_COLOR, max_length=32)
    initiative_id: int | None = None
    """The initiative the calendar belongs to, or ``null`` for one that belongs to the
    whole community."""
    tag_ids: list[int] | None = None
    grants: list[ResourceGrantSchema] = Field(default_factory=initiative_readable)
    """Who it is shared with, as ``PUT …/grants`` takes it. Omitted, every member of the
    initiative, or of the community, can read it."""


class CalendarUpdate(SanitizedBaseModel):
    name: TitleStr | None = Field(default=None, min_length=1, max_length=255)
    description: MentionStr | None = None
    color: RequiredColorStr | None = Field(default=None, min_length=1, max_length=32)

    _required = reject_null("name", "color")


class CalendarSummary(CalendarBase, ToolSummaryBase[ToolCan]):
    initiative_id: int | None = None
    """``null`` for a calendar that belongs to the whole community."""


class CalendarListResponse(PageMeta):
    items: list[CalendarSummary]


class CalendarRead(CalendarSummary):
    pass
