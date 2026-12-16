"""A contact as the API carries it: a person or an organization, and how to
reach them."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from pydantic import EmailStr, Field, field_validator

from app.core.messages import ContactMessages
from app.schemas.base import SanitizedBaseModel, TitleStr, reject_null
from app.schemas.query import PageMeta
from app.schemas.tenant.archive import ToolCan
from app.schemas.tenant.property import PropertiesOnCreate
from app.schemas.tenant.resource_grant import ResourceGrantSchema, initiative_readable
from app.schemas.tenant.tool import ToolSummaryBase

#: The longest label a detail takes: "Office", "Mobile", "Billing".
LABEL_MAX_LENGTH = 40
#: How many of each detail one contact holds.
MAX_DETAILS = 20
#: What a phone number may be written with: digits, the marks people group
#: them by, a leading plus, and an ``x`` before an extension.
PHONE_CHARACTERS = frozenset("0123456789 +-().xX")


class ContactDetail(SanitizedBaseModel):
    """One of a contact's details: its value, and a short label saying which
    one it is."""

    label: str = Field(default="", max_length=LABEL_MAX_LENGTH)
    """Which one it is, such as ``work``."""
    value: str = Field(min_length=1, max_length=1000)
    """The detail itself."""

    @field_validator("label", "value", mode="before")
    @classmethod
    def _trimmed(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class ContactEmail(ContactDetail):
    value: EmailStr
    """The email address."""


class ContactPhone(ContactDetail):
    value: str = Field(min_length=1, max_length=40)
    """The phone number."""

    @field_validator("value")
    @classmethod
    def _dialable(cls, value: str) -> str:
        if not set(value) <= PHONE_CHARACTERS or not any(c.isdigit() for c in value):
            raise ValueError(ContactMessages.PHONE_INVALID)
        return value


class ContactAddress(ContactDetail):
    """An address, as one block of text written as it is on an envelope, so
    any country's form fits."""


class ContactWebsite(ContactDetail):
    value: str = Field(min_length=1, max_length=2048)
    """The website's address."""

    @field_validator("value")
    @classmethod
    def _web_address(cls, value: str) -> str:
        """An http or https address; one written without a scheme is https."""
        address = value if "://" in value else f"https://{value}"
        try:
            parts = urlsplit(address)
            _ = parts.port  # a port that is not a number raises
        except ValueError:
            raise ValueError(ContactMessages.WEBSITE_INVALID) from None
        if (
            parts.scheme.lower() not in ("http", "https")
            or not parts.hostname
            or any(c.isspace() for c in address)
        ):
            raise ValueError(ContactMessages.WEBSITE_INVALID)
        return address


class ContactCreate(PropertiesOnCreate):
    name: TitleStr = Field(..., min_length=1, max_length=255)
    is_organization: bool = False
    """Whether it is an organization rather than a person."""
    emails: list[ContactEmail] = Field(default_factory=list, max_length=MAX_DETAILS)
    """Their email addresses, in the order they are shown. A table shows the first."""
    phones: list[ContactPhone] = Field(default_factory=list, max_length=MAX_DETAILS)
    """Their phone numbers, in the order they are shown."""
    addresses: list[ContactAddress] = Field(
        default_factory=list, max_length=MAX_DETAILS
    )
    """Their addresses, in the order they are shown."""
    websites: list[ContactWebsite] = Field(default_factory=list, max_length=MAX_DETAILS)
    """Their websites, in the order they are shown."""
    initiative_id: int | None = None
    """The initiative the contact belongs to, or ``null`` for one of the community's."""
    tag_ids: list[int] | None = None
    grants: list[ResourceGrantSchema] = Field(default_factory=initiative_readable)
    """Who it is shared with, as ``PUT …/grants`` takes it. Omitted, every member of the
    initiative, or of the community, can read it."""


class ContactUpdate(SanitizedBaseModel):
    """A change to a contact. Only what is sent is written; a list sent
    replaces the one there."""

    name: TitleStr | None = Field(default=None, min_length=1, max_length=255)
    is_organization: bool | None = None
    """Whether it is an organization rather than a person."""
    emails: list[ContactEmail] | None = Field(default=None, max_length=MAX_DETAILS)
    """Their email addresses, in the order they are shown."""
    phones: list[ContactPhone] | None = Field(default=None, max_length=MAX_DETAILS)
    """Their phone numbers, in the order they are shown."""
    addresses: list[ContactAddress] | None = Field(default=None, max_length=MAX_DETAILS)
    """Their addresses, in the order they are shown."""
    websites: list[ContactWebsite] | None = Field(default=None, max_length=MAX_DETAILS)
    """Their websites, in the order they are shown."""

    _required = reject_null(
        "name", "is_organization", "emails", "phones", "addresses", "websites"
    )


class ContactOrganization(SanitizedBaseModel):
    """The organization a person is ``part_of``."""

    id: int
    name: str
    initiative_id: int | None = None
    """``null`` for one of the community's contacts."""


class ContactSummary(ToolSummaryBase[ToolCan]):
    initiative_id: int | None = None
    """``null`` for one of the community's contacts."""
    name: str
    is_organization: bool = False
    """Whether it is an organization rather than a person."""
    emails: list[ContactDetail] = Field(default_factory=list)
    """Their email addresses, in the order they are shown."""
    phones: list[ContactDetail] = Field(default_factory=list)
    """Their phone numbers, in the order they are shown."""
    addresses: list[ContactDetail] = Field(default_factory=list)
    """Their addresses, in the order they are shown."""
    websites: list[ContactWebsite] = Field(default_factory=list)
    """Their websites, in the order they are shown."""
    organization: ContactOrganization | None = None
    """A person's organization, where the reader can open both. Only in a list."""


class ContactRead(ContactSummary):
    pass


class ContactListResponse(PageMeta):
    items: list[ContactSummary]
