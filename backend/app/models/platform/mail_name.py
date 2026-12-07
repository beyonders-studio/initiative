"""The mail names of the deployment's communities.

A community that receives email has a mail name, and its addresses are
``<address>@<mail name>.<INBOUND_EMAIL_DOMAIN>`` (``app.services.inbound_email``).
The name it uses now is on its settings row (``guild_settings.mail_name``);
this table holds every name any community has had, so that a name is never
given to another community, not after it is changed and not after its
community is gone. A row is never deleted: deleting its community leaves it
with none.

In ``public`` because the listener reads it before it knows which community a
message is for, and because a name is unique across communities.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlmodel import Field, SQLModel

from app.core.user_input_validators import MAIL_LABEL_MAX_LENGTH


class MailName(SQLModel, table=True):
    __tablename__ = "mail_names"

    name: str = Field(sa_column=Column(String(MAIL_LABEL_MAX_LENGTH), primary_key=True))
    #: The community that has had it; none once that community is gone.
    guild_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("guilds.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
