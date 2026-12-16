"""Wire shapes for archiving.

``ArchivableType`` is derived from ``ARCHIVE_TARGETS`` the same way the trash
can's ``EntityType`` is derived from ``TRASH_TARGETS``, so a new tool becomes
archivable by joining the ``Tool`` enum rather than by being listed again here.
"""

from datetime import datetime
from enum import Enum

from pydantic import ConfigDict, Field

from app.core.tools import ARCHIVE_TARGETS
from app.schemas.base import SanitizedBaseModel
from app.schemas.kinds import BULK_IDS_MAX

ArchivableType = Enum(
    "ArchivableType", {name: name for name in ARCHIVE_TARGETS}, type=str
)
ArchivableType.__doc__ = "Things that can be archived."


class ArchiveResponse(SanitizedBaseModel):
    """What archiving or unarchiving answers with.

    The stamp, not the entity: one endpoint serves ten kinds, and a caller that
    wants the whole row reads it back from the route that already serves it.
    """

    entity_type: str
    """The kind of thing it is."""
    entity_id: int
    """Which one."""
    archived_at: datetime | None = None


class ArchiveBulkRequest(SanitizedBaseModel):
    """Many things of one kind to archive, or to take back out, together: every
    one of them or none."""

    entity_ids: list[int] = Field(min_length=1, max_length=BULK_IDS_MAX)
    """Their ids."""


class ContentCan(SanitizedBaseModel):
    """What the caller may do to a piece of content: each flag is the check the route
    that does it runs."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    edit: bool = False
    """Change it."""


class ToolCan(ContentCan):
    """What the caller may do to one of a tool's rows."""

    contribute: bool = False
    """Write what it holds: a calendar's events, a project's tasks. The same as ``edit``
    inside an initiative; on one that belongs to the whole community, ``edit`` is the
    tool itself and stays with its administrators."""
    delete: bool = False
    """Put it in the trash."""
    share: bool = False
    """Change who it is shared with."""
    export: bool = False
    """Export it on its own. Still true while it is archived: an export
    changes nothing."""
    unarchive: bool = False
    """Take it back out of the archive. False for a row archived along with the thing
    above it, which comes back with that thing."""


class ToolState[CanT: ToolCan](SanitizedBaseModel):
    """What every tool's read carries beside its own fields: the archive stamp
    and what the caller may do to it."""

    archived_at: datetime | None = None
    """When it was archived; ``null`` while it is live."""
    can: CanT
