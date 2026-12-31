"""What a superadmin asks of, and is told about, their audit log export."""

import uuid
from datetime import datetime

from pydantic import AwareDatetime, ConfigDict

from app.models.platform.audit_export import AuditExportFormat, AuditExportStatus
from app.schemas.base import SanitizedBaseModel


class AuditExportCreate(SanitizedBaseModel):
    """The entries to export, and as what."""

    starts_at: AwareDatetime
    """The earliest entry to include."""
    ends_at: AwareDatetime
    """Entries before this time are included."""
    format: AuditExportFormat = AuditExportFormat.csv
    """`csv` for one row per entry, `jsonl` for one JSON object per line."""


class AuditExportRead(SanitizedBaseModel):
    """One export somebody asked for."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    requested_by_id: int
    """The superadmin who asked, and the only one who can download it."""
    starts_at: datetime
    ends_at: datetime
    format: AuditExportFormat
    status: AuditExportStatus
    """How it is going. A `ready` one has been emailed to whoever asked; a
    `refused` one asked with a role or an address that was too new."""
    created_at: datetime
    finished_at: datetime | None = None
    expires_at: datetime | None = None
    """When its file is deleted."""


class AuditExportState(SanitizedBaseModel):
    """Whether a community can export its audit log, and how its last one went."""

    offered: bool
    """Whether this server exports audit logs at all."""
    included: bool
    """Whether the community's plan includes it."""
    latest: AuditExportRead | None = None
    """The export asked for most recently."""
