"""What an operator sees of the marketplace registry client.

Deployment bookkeeping, not catalog content: whether the deployment follows a
registry, how the last refresh or bundle went, and what it did. No guild
appears here, and no key material.
"""

from datetime import datetime

from pydantic import ConfigDict

from app.schemas.base import SanitizedBaseModel


class RegistrySkippedListing(SanitizedBaseModel):
    """A listing (or a publisher) the repository carried that did not land."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    name: str
    """The listing's path, or the publisher's role name."""
    code: str
    """A message code saying why."""
    listing_name: str | None = None
    """The listing's display name, when a listing was skipped and its name is known."""
    publisher_name: str | None = None
    """The publisher's display name, when none of its listings could be read."""


class RegistryRefreshRead(SanitizedBaseModel):
    """The outcome of one refresh or bundle upload."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    root_version: int | None = None
    """The version of the newest trusted root the repository verified under."""
    upserted: int = 0
    withdrawn: int = 0
    unchanged: bool = False
    """True when the repository had not changed since the last clean refresh."""
    skipped: list[RegistrySkippedListing] = []


class RegistryStatusRead(SanitizedBaseModel):
    """Where this deployment stands with its registry."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    enabled: bool = False
    """Whether the server follows the registry."""
    configured: bool = False
    """Whether this build has a registry to follow."""
    custom_root: bool = False
    """Whether the server's own trusted root replaces the one shipped."""
    registry_url: str = ""
    root_version: int | None = None
    expires_at: datetime | None = None
    """When the verified metadata expires. Past it the listings from the registry are
    stale until a refresh succeeds."""
    last_source: str | None = None
    """Whether the last attempt read the network or an uploaded bundle."""
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None
    """A message code, or ``null`` after a refresh that worked."""
    listing_count: int = 0
    skipped: list[RegistrySkippedListing] = []
    """What the last refresh or bundle skipped, and why."""


class RegistrySettings(SanitizedBaseModel):
    """The platform switch for the marketplace registry."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    enabled: bool
