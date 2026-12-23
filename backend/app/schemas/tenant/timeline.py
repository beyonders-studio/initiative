"""The shape a tool's history takes when it is drawn as a timeline.

Deliberately not the post schema's. A timeline is a rail of periods with a
count and a place to jump to, and nothing about that is a notice — a
calendar's months and a project's activity could each hand back this same
list. What is NOT shared is the query behind it: every tool scopes its own
rows through its own gates, and a generic "give me any tool's dates" endpoint
would be one place to get that wrong for all of them at once.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import ConfigDict, Field

from app.schemas.base import SanitizedBaseModel


class TimelineBucket(SanitizedBaseModel):
    """One period on the rail."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    period: str
    """The month, as ``YYYY-MM``."""
    count: int
    """How many rows are in it."""
    anchor: datetime
    """The newest moment in the month. To jump here in a list read newest first, ask for
    rows up to it."""
    anchor_oldest: datetime
    """The oldest moment in the month. To jump here in a list read oldest first, ask for
    rows from it on."""


class TimelineResponse(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    buckets: list[TimelineBucket] = Field(default_factory=list)
    """The months, newest first."""
