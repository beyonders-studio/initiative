"""Schemas for an initiative's pins: the tools its sidebar lists."""

from __future__ import annotations

from pydantic import ConfigDict, Field

from app.schemas.base import SanitizedBaseModel
from app.services.tenant.pins import MAX_PINS, Pinned


class InitiativePinRead(SanitizedBaseModel):
    """One tool pinned to an initiative's sidebar: enough to draw its icon and
    link to it without a fetch per kind, and nothing of its content."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    initiative_id: int
    community_id: int
    #: A tool, a tool plug-in's among them.
    entity_type: str
    entity_id: int
    name: str
    archived: bool = False
    #: Projects: the emoji on the project itself.
    icon: str | None = None
    #: Calendars: their colour.
    color: str | None = None
    #: Files: what picks the file's own icon and colour.
    file_type: str | None = None
    mime_type: str | None = None
    original_filename: str | None = None
    #: A smart link's address, which the sidebar opens directly.
    smart_link_url: str | None = None
    #: Whether the reader may change the tool, as its own page would say.
    can_edit: bool = False


class InitiativePinRef(SanitizedBaseModel):
    """A tool, by its kind and id."""

    entity_type: str
    entity_id: int


class InitiativePinsWrite(SanitizedBaseModel):
    """Everything an initiative pins: what is listed is pinned there, and what
    the writer can read that is left out is unpinned."""

    pins: list[InitiativePinRef] = Field(default_factory=list, max_length=MAX_PINS)


def serialize_pin(pinned: Pinned, *, community_id: int) -> InitiativePinRead:
    pin, target = pinned.pin, pinned.target
    return InitiativePinRead(
        id=pin.id or 0,
        initiative_id=pin.initiative_id,
        community_id=community_id,
        entity_type=pin.entity_type,
        entity_id=pin.entity_id,
        name=target.title or "",
        archived=target.archived,
        icon=target.icon,
        color=target.color,
        file_type=target.file_type,
        mime_type=target.mime_type,
        original_filename=target.original_filename,
        smart_link_url=target.smart_link_url,
        can_edit=pinned.writable,
    )
