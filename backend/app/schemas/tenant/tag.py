from datetime import datetime
from typing import Annotated, Any

from pydantic import AliasChoices, ConfigDict, Field, field_validator, model_validator

from app.core.identity_boundary import GuildId
from app.core.messages import PropertyMessages
from app.models.tenant.property import PropertyType
from app.schemas.base import SanitizedBaseModel, TitleStr
from app.schemas.color import RequiredColorStr
from app.schemas.kinds import BULK_IDS_MAX
from app.schemas.query import PageMeta
from app.schemas.tenant.property import (
    CounterSettings,
    CurrencyCode,
    PropertyOption,
    shaped,
)
from app.schemas.tenant.search import SearchHit

#: How many tags one thing is given at once.
MAX_TAGS = 100


class TagBase(SanitizedBaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    color: RequiredColorStr = "#6366F1"

    @field_validator("name")
    def validate_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Tag name cannot be empty")
        return v


class TagCreate(TagBase):
    name: TitleStr = Field(..., min_length=1, max_length=100)
    initiative_id: int | None = None
    """The initiative whose tag it is; none for the community's."""
    type: PropertyType | None = None
    """What value it holds on each thing; none for a tag that holds none."""
    position: float = 0.0
    options: list[PropertyOption] | None = None
    """For a select or multi-select, its options."""
    currency: CurrencyCode | None = None
    """The currency a money tag's amounts are in; required for one."""
    counter: CounterSettings | None = None
    """A counter's step, bounds and reset value."""

    @model_validator(mode="after")
    def _shaped(self) -> TagCreate:
        if self.type is None:
            self.options = self.currency = self.counter = None
            return self
        return shaped(self)


class TagUpdate(SanitizedBaseModel):
    """What changes of a tag. Its type does not: the values it holds would no
    longer be its own."""

    name: TitleStr | None = Field(default=None, min_length=1, max_length=100)
    color: RequiredColorStr | None = None
    initiative_id: int | None = None
    """Move it to this initiative, or with ``to_community`` to the community."""
    to_community: bool = False
    """Move it to the community."""
    position: float | None = None
    options: list[PropertyOption] | None = None
    """For a select or multi-select, its options, replacing the ones it has."""
    currency: CurrencyCode | None = None
    """A money tag's currency. Its amounts stay as they are."""
    counter: CounterSettings | None = None
    """A counter's settings, all of them."""

    @field_validator("options")
    def _unique_slugs(
        cls, v: list[PropertyOption] | None
    ) -> list[PropertyOption] | None:
        if v is not None and len({o.value for o in v}) != len(v):
            raise ValueError(PropertyMessages.DUPLICATE_OPTION_VALUE)
        return v

    @model_validator(mode="after")
    def _one_place(self) -> TagUpdate:
        if self.to_community and self.initiative_id is not None:
            raise ValueError("a tag moves to one place")
        return self

    @field_validator("name")
    def validate_name(cls, v: str | None) -> str | None:
        if v is not None:
            v = v.strip()
            if not v:
                raise ValueError("Tag name cannot be empty")
        return v


class TagSummary(SanitizedBaseModel):
    """A tag on a thing, and its value there."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    name: str
    color: str
    initiative_id: int | None = None
    """The initiative whose tag it is; none for the community's."""
    type: PropertyType | None = None
    """What value it holds; none for a tag that holds none."""
    options: list[PropertyOption] | None = None
    """For a select or multi-select, its options."""
    currency: CurrencyCode | None = None
    """The currency a money tag's amounts are in."""
    counter: CounterSettings | None = None
    """A counter's step, bounds and reset value."""
    value: Any = None
    """Its value on the thing, shaped by its type as a property's is; none for
    a tag that holds none."""


class TagMerge(SanitizedBaseModel):
    """What a tag merges into."""

    tag_id: int
    """The tag that takes its values, its options and the filters naming it."""


class TagValueInput(SanitizedBaseModel):
    """A tag to put on a thing, and its value there."""

    tag_id: int
    """The tag."""
    value: Any = None
    """Its value, shaped by the tag's type; left out for a tag that holds
    none, and ``null`` for one left empty."""


class TagOptionsChange(SanitizedBaseModel):
    """Options put on and taken off one multi-select tag's value, against the
    value as it stands when the change is written, so two people changing
    different options of it both stand."""

    tag_id: int
    """The tag."""
    add: list[str] = Field(default_factory=list, max_length=100)
    """The options to put on."""
    remove: list[str] = Field(default_factory=list, max_length=100)
    """The options to take off."""


class TagStep(SanitizedBaseModel):
    """One step of a counter tag, up or down, from the value it holds when
    the step is written, so two people stepping it at once both count."""

    tag_id: int
    """The counter."""
    up: bool
    """Whether it goes up rather than down."""


#: The tags a create or update body gives a thing, each with its value; on an
#: update they replace the ones it has.
TagsIn = Annotated[
    list[TagValueInput],
    Field(
        max_length=MAX_TAGS,
        description="Its tags, each with its value. On a change, they replace "
        "the ones it has.",
    ),
]


def annotated_tags(entity) -> list[TagSummary]:
    """The summaries ``tags_service.annotate_tags`` put on this entity.

    Read rather than recomputed: assignments live in one table now and are
    fetched for a whole page at once, so a serializer that went looking for
    them itself would be a query per card.
    """
    return list(getattr(entity, "tags", None) or [])


class TagRead(TagBase):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    community_id: GuildId = Field(
        validation_alias=AliasChoices("community_id", "guild_id")
    )
    initiative_id: int | None = None
    """The initiative whose tag it is; none for the community's."""
    type: PropertyType | None = None
    """What value it holds on each thing; none for a tag that holds none."""
    position: float = 0.0
    options: list[PropertyOption] | None = None
    """For a select or multi-select, its options."""
    currency: CurrencyCode | None = None
    """The currency a money tag's amounts are in."""
    counter: CounterSettings | None = None
    """A counter's step, bounds and reset value."""
    uses: int = 0
    """How many things carry it, whoever may see them; counted where tags are
    listed."""
    created_at: datetime
    updated_at: datetime


def serialize_tag(tag, *, guild_id: int, uses: int = 0) -> TagRead:
    """The wire shape of one tag row, with ``uses``, how many things carry
    it, where the caller counted them.

    The row lives in its guild's schema and carries no guild column of its
    own, so the guild is handed in by whoever routed the session.
    """
    fields = {
        name: getattr(tag, name)
        for name in TagRead.model_fields
        if name not in {"community_id", "uses"}
    }
    return TagRead(community_id=guild_id, uses=uses, **fields)


class TagSetRequest(SanitizedBaseModel):
    """The tags a thing carries, and their values, replacing the ones it has."""

    tags: TagsIn = Field(default_factory=list)


class TagBulkEditRequest(SanitizedBaseModel):
    """Tags to put on and take off many things of one kind, all of them or none."""

    target_type: str
    """The kind of thing to tag."""
    target_ids: list[int] = Field(min_length=1, max_length=BULK_IDS_MAX)
    """Their ids."""
    add_tags: TagsIn = Field(default_factory=list)
    """The tags to put on: one with a ``value`` given replaces the one a thing
    has, and one without is put on where it is not and left as it is where it
    is."""
    remove_tag_ids: list[int] = Field(default_factory=list, max_length=MAX_TAGS)
    """The tags to take off."""
    options: list[TagOptionsChange] = Field(default_factory=list, max_length=MAX_TAGS)
    """Multi-select tags to change an option of, on each thing."""
    steps: list[TagStep] = Field(default_factory=list, max_length=MAX_TAGS)
    """Counter tags to step, on each thing."""

    @model_validator(mode="after")
    def require_an_operation(self) -> TagBulkEditRequest:
        changed = [
            *(change.tag_id for change in self.options),
            *(step.tag_id for step in self.steps),
        ]
        written = {*self.remove_tag_ids, *(entry.tag_id for entry in self.add_tags)}
        if not changed and not written:
            raise ValueError("add_tags, remove_tag_ids, options or steps must be given")
        if len(changed) != len(set(changed)) or written.intersection(changed):
            raise ValueError("a tag changes or steps once, and alone")
        return self


class TagBulkEditResponse(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    updated_count: int
    """How many it was about."""


class TaggedEntity(SearchHit):
    """One thing carrying a tag: a search hit's address, plus the name of the
    tool it lives in and when it last changed, which a table of them shows."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    tool_title: str = ""
    updated_at: datetime | None = None


class TaggedEntitiesResponse(PageMeta):
    """Response for GET /tags/{id}/entities — one page of the things of one
    taggable kind carrying a tag."""

    items: list[TaggedEntity] = Field(default_factory=list)


class TagEntityCountsResponse(SanitizedBaseModel):
    """Response for GET /tags/{id}/counts — how many things of each taggable
    kind carry the tag, keyed by kind. A kind with none is absent."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    counts: dict[str, int] = Field(default_factory=dict)


class TagMovePreview(SanitizedBaseModel):
    """Response for GET /tags/{id}/move-preview — what moving a tag to an
    initiative takes it off."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    leaving: int
    """How many things outside the initiative carry it, and would lose it."""
