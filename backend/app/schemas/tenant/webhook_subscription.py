"""Webhook subscription request/response schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import ConfigDict, Field, HttpUrl

from app.schemas.base import SanitizedBaseModel


class WebhookSubscriptionCreate(SanitizedBaseModel):
    """A webhook subscription to register. ``initiative_id`` narrows it to one
    initiative; omitted, it covers the whole community."""

    target_url: HttpUrl
    """Where to send deliveries: an ``https`` address anyone can reach."""
    event_types: list[str] = Field(min_length=1)
    """The events to send."""
    fields: list[str] | None = Field(default=None, min_length=1)
    """Column names to narrow updates to. Omit for any change."""
    initiative_id: int | None = None


class WebhookSubscriptionUpdate(SanitizedBaseModel):
    target_url: HttpUrl | None = None
    """Where to send deliveries: an ``https`` address anyone can reach."""
    event_types: list[str] | None = Field(default=None, min_length=1)
    """The events to send, replacing the ones there."""
    fields: list[str] | None = Field(default=None, min_length=1)
    """The fields whose changes to send. ``null`` sends every change."""
    active: bool | None = None
    """Whether to send deliveries."""


class WebhookSubscriptionRead(SanitizedBaseModel):
    """A webhook subscription. The community and whoever registered it are named by
    references, as its deliveries name them."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    community_ref: str
    """What this subscription's receiver calls the community, as its deliveries do.
    Another receiver is given another value."""
    initiative_id: int | None
    created_by_ref: str | None = None
    """Who registered it, as its deliveries name people; ``null`` when a plug-in
    registered it."""
    target_url: str
    """Where deliveries go."""
    event_types: list[str]
    """The events it is sent."""
    fields: list[str] | None
    """The fields whose changes it is sent; ``null`` for every change."""
    active: bool
    """Whether deliveries are sent."""
    dead_letter_count: int
    """How many deliveries were given up on lately. Above zero, the target has been
    failing."""
    created_at: datetime
    updated_at: datetime


class WebhookSubscriptionCreated(WebhookSubscriptionRead):
    """One-time create response — includes the freshly-minted HMAC secret
    so the receiver can record it. Never re-emitted on subsequent reads."""

    hmac_secret: str
    """The key deliveries are signed with. This is the only time it is sent."""
