"""The community's mail name and its addresses (``app.services.inbound_email``)."""

from __future__ import annotations

from pydantic import ConfigDict, field_validator, model_validator

from app.core.messages import EmailMessages
from app.core.user_input_validators import validate_mail_label
from app.schemas.base import SanitizedBaseModel


def _mail_label(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return validate_mail_label(value.strip().lower())
    except ValueError:
        raise ValueError(EmailMessages.MAIL_LABEL_INVALID)


class CommunityEmailRead(SanitizedBaseModel):
    """Whether and where the community receives email."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    domain: str | None = None
    """The deployment's mail domain the community's mail name sits under; ``null`` where
    this deployment receives no email."""
    enabled: bool = False
    """Whether the community's plan includes email."""
    mail_name: str | None = None
    """The community's mail name; ``null`` until one is picked."""


class MailNameWrite(SanitizedBaseModel):
    """The community's mail name. A name it had before stays its own."""

    mail_name: str

    @field_validator("mail_name")
    @classmethod
    def _label(cls, value: str) -> str | None:
        return _mail_label(value)


class EmailAddressRead(SanitizedBaseModel):
    """An address in the community, and what takes its mail."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    name: str
    project_id: int | None = None
    calendar_id: int | None = None
    install_id: int | None = None


class EmailAddressWrite(SanitizedBaseModel):
    """A project's or a calendar's address: ``name``, or none to take it
    away. Replaces the one it has."""

    name: str | None = None
    project_id: int | None = None
    calendar_id: int | None = None

    @field_validator("name")
    @classmethod
    def _label(cls, value: str | None) -> str | None:
        return _mail_label(value)

    @model_validator(mode="after")
    def _one_target(self) -> EmailAddressWrite:
        if (self.project_id is None) == (self.calendar_id is None):
            raise ValueError(EmailMessages.EMAIL_ADDRESS_ONE_TARGET)
        return self


class InstallEmailAddressWrite(SanitizedBaseModel):
    """A plug-in install's address: ``name``, or none to take it away."""

    name: str | None = None

    @field_validator("name")
    @classmethod
    def _label(cls, value: str | None) -> str | None:
        return _mail_label(value)
