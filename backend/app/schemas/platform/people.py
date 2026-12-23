"""Shapes for the people roster.

A person here is somebody the reader can already see — someone in one of their
guilds. ``PersonRead`` is ``UserSummary`` plus the
few things only this roster asks for, kept off the shared picker projection so
every other caller of that shape is untouched.
"""

from pydantic import AliasChoices, ConfigDict, Field

from app.models.platform.user import Presence
from app.schemas.base import SanitizedBaseModel
from app.schemas.platform.user import UserSummary


class PersonRead(UserSummary):
    """One person, on one row of the roster.

    Inherits ``UserSummary``'s ``display_name``: the name the person set in
    the community this row was read under, which the cross-community loop reads per
    community.
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    presence: Presence = Presence.offline
    """How this person appears right now."""
    shared_community_ids: list[int] = Field(
        default_factory=list,
        validation_alias=AliasChoices("shared_community_ids", "shared_guild_ids"),
    )
    """The reader's own communities this person is also in, in the reader's order."""


class PeopleCommunitySection(SanitizedBaseModel):
    """One community's roster, as one accordion section."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    community_id: int = Field(validation_alias=AliasChoices("community_id", "guild_id"))
    community_name: str = Field(
        validation_alias=AliasChoices("community_name", "guild_name")
    )
    icon_url: str | None = None
    total_count: int
    """Everyone in the community the reader may be shown, not just this page."""
    items: list[PersonRead]
    has_next: bool


class PeopleSectionsResponse(SanitizedBaseModel):
    """Every community section, in the reader's own rail order.

    Paginated *within* each section rather than across a merged list: the
    response is grouped, so a flat offset would not mean anything.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    sections: list[PeopleCommunitySection]
    page: int
    page_size: int
