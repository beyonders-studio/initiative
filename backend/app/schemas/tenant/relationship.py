"""The wire shape of an edge.

An endpoint is named the way a ``#`` link names one — ``task:12``, the string
``core.references.format_ref`` produces — so one spelling addresses a thing
across references, search and this; a person is ``user:42``. Node ids are an
internal addressing detail and never appear here.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import ConfigDict, Field

from app.core.references import REF_SEPARATOR
from app.core.relationships import RelationshipType
from app.schemas.base import SanitizedBaseModel
from app.schemas.kinds import BULK_IDS_MAX
from app.schemas.tenant.created_by import CreatedByRead


class EndpointRef(SanitizedBaseModel):
    """One end of an edge: what kind of thing, and which one. The kind is a
    built-in one, a person (``user``), or a kind of a tool plug-in the
    community has installed."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    type: str
    """The kind of thing it is."""
    id: int

    @property
    def ref(self) -> str:
        return f"{self.type}{REF_SEPARATOR}{self.id}"


class RelationshipCreate(SanitizedBaseModel):
    """Make one edge. Provenance is not here — it is the code path's to state,
    never a request's, because it is the weight any later scoring reads."""

    source: EndpointRef
    """What the link is from."""
    relationship_type: RelationshipType
    """What the link means."""
    target: EndpointRef
    """What the link is to."""


#: How many things a bulk link links each of its things to.
MAX_BULK_TARGETS = 100


class RelationshipBulkCreate(SanitizedBaseModel):
    """Link each of many things of one kind to each of ``targets``: every link
    or none. One already there is left as it is."""

    source_type: str
    """The kind of the things the links are from."""
    source_ids: list[int] = Field(min_length=1, max_length=BULK_IDS_MAX)
    """Their ids."""
    relationship_type: RelationshipType
    """What each link means."""
    targets: list[EndpointRef] = Field(min_length=1, max_length=MAX_BULK_TARGETS)
    """What each is linked to."""


class RelatedEnd(SanitizedBaseModel):
    """The far end of an edge, as the caller's side sees it.

    Enough to draw the thing and link to it, because a list of edges is a list of
    mixed kinds and a reader should not have to fetch each one to find out what it
    is called, what it looks like or where it lives.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    type: str
    """The kind of thing it is."""
    id: int
    title: str | None = None
    initiative_id: int | None = None
    updated_at: datetime | None = None
    """When it last changed; ``null`` for a kind that does not record it."""
    tool: str | None = None
    """The kind of the tool it is inside, such as a task's project."""
    tool_id: int | None = None
    """The tool it is in, or its own id when it is a tool."""
    tool_title: str | None = None
    """What that tool is called; ``null`` for something that is a tool itself."""
    image_urls: list[str] = Field(default_factory=list)
    """Its pictures: a file's featured image, or a person's avatar."""
    icon: str | None = None
    """Its icon."""
    color: str | None = None
    file_type: str | None = None
    """For a file, what kind of file it is."""
    mime_type: str | None = None
    """For a file, its media type."""
    original_filename: str | None = None
    smart_link_url: str | None = None
    """For a smart link, the address it points at."""
    handle: str | None = None
    """A person's handle; ``null`` for every other kind."""
    is_open: bool | None = None
    """Whether it is still to be finished; ``null`` for a kind that has no notion of
    finishing."""
    starts_at: datetime | None = None
    """When an event starts; ``null`` for every other kind."""


class RelationshipRead(CreatedByRead):
    """One edge, rendered from the asking entity's side.

    ``direction`` is which way it runs relative to the entity asked about, so a
    caller never has to know that a symmetric edge is stored in node-id order.
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    relationship_type: RelationshipType
    """What the link means."""
    direction: str
    """``outbound`` from the thing asked about, or ``inbound`` to it."""
    other: RelatedEnd
    """What is at the far end."""
    provenance: str
    """``manual`` when somebody made it, ``content`` when a text names the other,
    ``inferred`` when somebody accepted a suggestion."""
    confidence: float | None = None
    """How sure an ``inferred`` one was, from 0 to 1."""
    created_at: datetime


class TaskEdgeRead(SanitizedBaseModel):
    """One edge from or to a task of a project, as it is stored: the source
    depends on, is part of, or is related to the target."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    source_id: int = Field(
        description="The task that waits on, or is part of, the other."
    )
    target_id: int = Field(description="The task it waits on, or is part of.")
    relationship_type: RelationshipType = Field(
        description="How the source is tied to the target."
    )


class NeighbourhoodNode(SanitizedBaseModel):
    """One thing in a neighbourhood, and how many hops out it was found."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    end: RelatedEnd
    depth: int


class NeighbourhoodEdge(SanitizedBaseModel):
    """One link in a neighbourhood, from the side the walk reached it on.

    ``direction`` is relative to ``anchor``, as a :class:`RelationshipRead`'s is
    to the entity asked about.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    relationship_type: RelationshipType
    anchor: EndpointRef
    other: EndpointRef
    direction: str
    provenance: str


class NeighbourhoodRead(SanitizedBaseModel):
    """Everything within some hops of one thing, in one answer."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    nodes: list[NeighbourhoodNode]
    edges: list[NeighbourhoodEdge]
