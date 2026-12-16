"""API payloads about exports beyond the job itself (``DataJobRead``)."""

from datetime import datetime

from pydantic import ConfigDict

from app.schemas.base import SanitizedBaseModel
from app.schemas.tenant.data_job import DataJobRead


class CommunityExportStatus(SanitizedBaseModel):
    """What the community settings page knows about whole-community exports
    without opening the wizard.

    A community takes one of these at a time and rarely — so the page says
    who took the last one and how it ended, rather than leaving the next
    person to find out by being refused.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    cooldown_hours: int
    """The window between whole-community exports; ``0`` where the deployment has turned
    the wait off."""
    next_available_at: datetime | None = None
    """When the next one may start. ``null`` means now."""
    latest: DataJobRead | None = None
    """The newest whole-community export, a failed or expired one included."""
    latest_started_by: str | None = None
    """Who started ``latest``, as this community names people. ``null`` where that
    account is gone."""
