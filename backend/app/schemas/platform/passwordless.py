"""Payloads for an account that signs in without a password."""

from pydantic import EmailStr, Field

from app.schemas.base import RawTextStr, SanitizedBaseModel


class PasswordRecover(SanitizedBaseModel):
    """Setting a password with a recovery code, for an account that holds none.

    The address names the account, the code proves it, and the password is what
    the account signs in with from now on."""

    email: EmailStr
    recovery_code: str = Field(min_length=1, max_length=64)
    #: ``max_length`` bounds what is hashed; the policy proper runs in the route.
    password: RawTextStr = Field(max_length=256)
