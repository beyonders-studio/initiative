from datetime import UTC, datetime
from typing import Any

from pydantic import ConfigDict
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field

from app.core.user_input_validators import MAIL_LABEL_MAX_LENGTH
from app.models.tenant._mixins import CreatedByMixin


class GuildSetting(CreatedByMixin, table=True):
    __tablename__ = "guild_settings"
    __allow_unmapped__ = True
    model_config = ConfigDict(arbitrary_types_allowed=True)

    id: int | None = Field(default=None, primary_key=True)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )

    # Trash retention. NULL means "never auto-purge". Default 90 days.
    retention_days: int | None = Field(
        default=90,
        sa_column=Column(Integer, nullable=True, server_default="90"),
    )

    # The community form somebody answers on joining. A member who joined
    # after it was set and has not answered when the window ends is removed,
    # and may join again.
    entry_form_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey(
                "forms.id",
                ondelete="SET NULL",
                use_alter=True,
                name="guild_settings_entry_form_id_fkey",
            ),
            nullable=True,
        ),
    )
    #: How long a newcomer has to answer it, in hours.
    entry_form_window_hours: int = Field(
        default=24,
        sa_column=Column(Integer, nullable=False, server_default="24"),
    )
    #: When the entry form was set: only people who joined after it are asked.
    entry_form_set_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: The community's brand (``app.schemas.tenant.brand``): its colors by
    #: role, and its fonts by role, each one the font menu offers or an
    #: uploaded file. Replaced whole.
    brand: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )
    #: The community's mail name, which its email addresses sit under
    #: (``app.services.inbound_email``); reserved in ``public.mail_names``.
    mail_name: str | None = Field(
        default=None,
        sa_column=Column(String(MAIL_LABEL_MAX_LENGTH), nullable=True),
    )
