"""The addresses a community receives email at (``app.services.inbound_email``).

One row per address. ``name`` is the part before the ``@``, unique across every
kind of target by being the key. A row names exactly one target, which takes
one address: a project, whose emails become tasks; a calendar, whose invites
become events; or a plug-in install, which is posted each email. Deleting the
target deletes its address.

Initiative-scoped for RLS (``app.db.initiative_rls.email_addresses_path``): a
project's or a calendar's address is read by whoever reads that row and named
by whoever may change it; an install's is read by every member and named by
the seat.
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Column, ForeignKey, Integer, String
from sqlmodel import Field

from app.core.user_input_validators import MAIL_LABEL_MAX_LENGTH
from app.models.tenant._mixins import CreatedByMixin


class EmailAddress(CreatedByMixin, table=True):
    __tablename__ = "email_addresses"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(project_id, calendar_id, install_id) = 1",
            name="ck_email_addresses_one_target",
        ),
    )

    name: str = Field(sa_column=Column(String(MAIL_LABEL_MAX_LENGTH), primary_key=True))
    project_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=True,
            unique=True,
        ),
    )
    calendar_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("calendars.id", ondelete="CASCADE"),
            nullable=True,
            unique=True,
        ),
    )
    install_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("guild_plugins.id", ondelete="CASCADE"),
            nullable=True,
            unique=True,
        ),
    )
