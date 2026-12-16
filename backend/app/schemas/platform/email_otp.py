"""Payloads for signing in with a one-time code sent to an address."""

from datetime import date

from pydantic import EmailStr, Field

from app.schemas.base import SanitizedBaseModel
from app.schemas.platform.guild import NewCommunity


class EmailOtpSend(SanitizedBaseModel):
    """Ask for a code at an address."""

    email: EmailStr
    captcha_token: str | None = None
    """The CAPTCHA widget's token, where the server asks for one."""
    invite_code: str | None = None
    """An invite this address was given, where the server asks for one to sign up."""


class EmailOtpSent(SanitizedBaseModel):
    """What asking always returns, whoever the address belongs to.

    ``challenge`` names the waiting code. It is the half of the proof that
    stays with the page that asked; the other half is in the mailbox.
    """

    status: str = "sent"
    challenge: str


class EmailOtpVerify(SanitizedBaseModel):
    """Answer a waiting code."""

    challenge: str = Field(min_length=1, max_length=256)
    code: str = Field(min_length=1, max_length=16)


class EmailOtpRegister(SanitizedBaseModel):
    """Make the account a proved address earned."""

    registration_ticket: str = Field(min_length=1, max_length=256)
    username: str = Field(min_length=1, max_length=64)
    timezone: str | None = None
    invite_code: str | None = None
    community: NewCommunity | None = None
    username_offer: str | None = Field(default=None, max_length=1024)
    """The signed number the name check showed beside the handle, kept if still free."""
    birthdate: date | None = None
    """Answers the directory's age question at sign-up; the date is not kept."""
    accepted_documents: list[str] = Field(default_factory=list, max_length=32)
    """The documents the form showed above its button, by slug: what pressing it agreed
    to. Only these are recorded; any other required one is asked for after sign-in."""
