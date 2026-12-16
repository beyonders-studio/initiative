"""Reaction payloads.

The read shape is a *summary*, not a row list: what a client renders is one
chip per distinct emoji, carrying how many people picked it, whether the
current user is one of them, and a few names for the tooltip. Sending the raw
rows would make every thread O(reactions) for nothing the client uses.
"""

from __future__ import annotations

from pydantic import ConfigDict, Field, field_validator

from app.core.emoji import validate_emoji
from app.core.identity_boundary import PersonId
from app.core.reactions import ReactionTarget
from app.schemas.base import SanitizedBaseModel
from app.schemas.platform.user import PersonShape

#: The suggested set every surface offers first — GitHub's, which is the set
#: people already recognize. Not a whitelist: any emoji validates, these are
#: just what the picker shows without searching.
SUGGESTED_EMOJI: tuple[str, ...] = (
    "\N{HEAVY BLACK HEART}\N{VARIATION SELECTOR-16}",
    "\N{THUMBS UP SIGN}",
    "\N{THUMBS DOWN SIGN}",
    "\N{SMILING FACE WITH OPEN MOUTH AND SMILING EYES}",
    "\N{PARTY POPPER}",
    "\N{CONFUSED FACE}",
    "\N{EYES}",
    "\N{ROCKET}",
)


class ReactionUser(PersonShape):
    """Who reacted, named the way comment authors are named."""

    model_config = ConfigDict(from_attributes=True)

    id: PersonId
    username: str
    discriminator: int
    display_name: str | None = None
    avatar_url: str | None = None


class ReactionGroup(SanitizedBaseModel):
    """One emoji on one target, and who chose it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    emoji: str
    """The emoji."""
    count: int
    """How many people chose it."""
    reacted: bool = False
    """Whether the reader is one of them."""
    users: list[ReactionUser] = Field(default_factory=list)
    """The first few people who reacted, oldest first; ``count`` is how
    many there are."""


class ReactionToggle(SanitizedBaseModel):
    """The body of the toggle route: which emoji to add or take back."""

    emoji: str

    @field_validator("emoji")
    @classmethod
    def _check_emoji(cls, value: str) -> str:
        return validate_emoji(value)


class ReactionSummary(SanitizedBaseModel):
    """Every reaction on one target, newest emoji last."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    target_type: ReactionTarget
    target_id: int
    groups: list[ReactionGroup] = Field(default_factory=list)
