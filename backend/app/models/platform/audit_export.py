"""A superadmin's request for the audit log's entries about their community.

The app writes the request and nothing else about it: the exporter
(``app.audit_export``) picks it up on a login of its own, checks for itself
that it may be answered, and says here how it went. Neither the file nor its
link is ever in the database.
"""

import uuid
from datetime import UTC, datetime
from enum import Enum

from sqlalchemy import CheckConstraint, Column, DateTime, String, Uuid, text
from sqlmodel import Field, Index, SQLModel


class AuditExportFormat(str, Enum):
    csv = "csv"
    jsonl = "jsonl"


class AuditExportStatus(str, Enum):
    pending = "pending"
    running = "running"
    ready = "ready"
    failed = "failed"
    refused = "refused"
    expired = "expired"


def _one_of(column: str, values: type[Enum]) -> str:
    return f"{column} IN ({', '.join(repr(value.value) for value in values)})"


class AuditExport(SQLModel, table=True):
    """One request, from when it was asked for until its file is gone."""

    __tablename__ = "audit_exports"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="ck_audit_exports_range"),
        CheckConstraint(
            _one_of("format", AuditExportFormat), name="ck_audit_exports_format"
        ),
        CheckConstraint(
            _one_of("status", AuditExportStatus), name="ck_audit_exports_status"
        ),
        # One at a time for a community.
        Index(
            "uq_audit_exports_open",
            "guild_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
        Index("ix_audit_exports_guild_created", "guild_id", "created_at"),
        Index("ix_audit_exports_requested_by_id", "requested_by_id"),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4, sa_column=Column(Uuid, primary_key=True)
    )
    guild_id: int = Field(foreign_key="guilds.id", ondelete="CASCADE", nullable=False)
    requested_by_id: int = Field(
        foreign_key="users.id", ondelete="CASCADE", nullable=False
    )
    starts_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    ends_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    format: str = Field(sa_column=Column(String(16), nullable=False))
    status: str = Field(
        default=AuditExportStatus.pending.value,
        sa_column=Column(
            String(16),
            nullable=False,
            server_default=AuditExportStatus.pending.value,
        ),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    finished_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: When its file is deleted.
    expires_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
