"""Pydantic schemas for metadata definitions and values: an initiative's
properties, and a project's, a collection's or a plug-in's metadata."""

from datetime import datetime
from enum import Enum, StrEnum
from typing import TYPE_CHECKING, Any

from pydantic import (
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.core.currencies import CURRENCY_CODES
from app.core.identity_boundary import names_withheld, responding_to_install
from app.core.messages import PropertyMessages
from app.models.tenant.metadata import CHOICE_TYPES, PLUGIN_ONLY_TYPES, MetadataType
from app.schemas.base import SanitizedBaseModel
from app.schemas.kinds import BULK_IDS_MAX
from app.schemas.platform.user import PluginPerson

# Cap on the number of property predicates accepted by list endpoints.
# Bounds the per-request subquery count against the value table.
MAX_PROPERTY_FILTERS = 5
#: How many definitions one request deletes, merges or previews deleting.
MAX_BULK_DEFINITIONS = 100

_SLUG_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_\-]*$"
_HEX_COLOR_PATTERN = r"^#[0-9A-Fa-f]{6}$"

if TYPE_CHECKING:
    # Built below from the ISO list at runtime; to a type checker, a str enum.
    class CurrencyCode(StrEnum): ...
else:
    CurrencyCode = Enum(
        "CurrencyCode", {code: code for code in CURRENCY_CODES}, type=str
    )
    CurrencyCode.__doc__ = "The ISO 4217 code a money property's amounts are in."


class PropertyOption(SanitizedBaseModel):
    """One option entry for select / multi_select property definitions."""

    value: str = Field(..., min_length=1, max_length=64, pattern=_SLUG_PATTERN)
    label: str = Field(..., min_length=1, max_length=100)
    color: str | None = Field(default=None, pattern=_HEX_COLOR_PATTERN)


class CounterLook(StrEnum):
    """How a counter field is drawn: a number, a progress bar or a segmented
    clock. A bar and a clock need both bounds; a counter without them is
    drawn as a number."""

    number = "number"
    bar = "bar"
    clock = "clock"


class CounterSettings(SanitizedBaseModel):
    """How a counter field moves: by ``step`` a tap, never past ``min`` or
    ``max``, and back to ``initial`` on a reset. A counter with no value
    holds ``initial``. ``look`` is how it is drawn wherever a list's layout
    says nothing else."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    step: float = Field(default=1, gt=0, allow_inf_nan=False)
    min: float | None = Field(default=None, allow_inf_nan=False)
    max: float | None = Field(default=None, allow_inf_nan=False)
    initial: float = Field(default=0, allow_inf_nan=False)
    look: CounterLook = CounterLook.number

    @model_validator(mode="after")
    def _ordered(self) -> CounterSettings:
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(PropertyMessages.COUNTER_MIN_GREATER_THAN_MAX)
        return self


class PropertyDefinitionBase(SanitizedBaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    type: MetadataType
    position: float = 0.0
    color: str | None = Field(default=None, pattern=_HEX_COLOR_PATTERN)
    options: list[PropertyOption] | None = None
    #: The currency a money property's amounts are in; required for one, and
    #: dropped for every other type.
    currency: CurrencyCode | None = None
    #: A counter's step, bounds and reset value; a counter left without them
    #: takes the defaults, and every other type drops them.
    counter: CounterSettings | None = None

    @field_validator("name")
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Property name cannot be empty")
        return v

    @model_validator(mode="after")
    def _validate_options(self) -> PropertyDefinitionBase:
        if self.type in PLUGIN_ONLY_TYPES:
            raise ValueError("only a plug-in's metadata is of this type")
        if self.type in CHOICE_TYPES:
            if not self.options:
                raise ValueError(PropertyMessages.OPTIONS_REQUIRED)
            slugs = [opt.value for opt in self.options]
            if len(slugs) != len(set(slugs)):
                raise ValueError(PropertyMessages.DUPLICATE_OPTION_VALUE)
        else:
            # Silently coerce away options on non-select types so create
            # calls from the client don't trip confusing errors.
            self.options = None
        if self.type is not MetadataType.currency:
            self.currency = None
        elif self.currency is None:
            raise ValueError(PropertyMessages.CURRENCY_REQUIRED)
        if self.type is not MetadataType.counter:
            self.counter = None
        elif self.counter is None:
            self.counter = CounterSettings()
        return self


class PropertyDefinitionCreate(PropertyDefinitionBase):
    initiative_id: int
    #: Make it this project's metadata rather than one of the initiative's
    #: properties: its values on the project's tasks. The project is in
    #: ``initiative_id``.
    project_id: int | None = None
    #: Make it this collection's metadata: shown only with the collection,
    #: its values on the collection's files. The collection is in
    #: ``initiative_id``.
    collection_id: int | None = None

    @model_validator(mode="after")
    def _one_owner(self) -> PropertyDefinitionCreate:
        if self.project_id is not None and self.collection_id is not None:
            raise ValueError("a definition has one owner")
        return self


class PropertyDefinitionUpdate(SanitizedBaseModel):
    """Mutable fields on a property definition.

    ``type`` is deliberately excluded — type changes require a dedicated
    flow because existing values would become invalid. A ``type`` sent
    in the payload is ignored.
    """

    name: str | None = Field(default=None, min_length=1, max_length=100)
    position: float | None = None
    color: str | None = Field(default=None, pattern=_HEX_COLOR_PATTERN)
    options: list[PropertyOption] | None = None
    #: A money property's currency. Its amounts stay as they are: nothing is
    #: converted.
    currency: CurrencyCode | None = None
    #: A counter's settings, all of them. Its values stay as they are until
    #: they are next written, which holds them to the new bounds.
    counter: CounterSettings | None = None

    @field_validator("name")
    def _strip_name(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("Property name cannot be empty")
        return v

    @field_validator("options")
    def _unique_slugs(
        cls, v: list[PropertyOption] | None
    ) -> list[PropertyOption] | None:
        if v is None:
            return v
        slugs = [opt.value for opt in v]
        if len(slugs) != len(set(slugs)):
            raise ValueError(PropertyMessages.DUPLICATE_OPTION_VALUE)
        return v


class PropertyDefinitionRead(PropertyDefinitionBase):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    initiative_id: int
    #: The project or the collection whose metadata it is; neither for an
    #: initiative's property.
    project_id: int | None = None
    collection_id: int | None = None
    created_at: datetime
    updated_at: datetime


class MetadataOwnerKind(str, Enum):
    """Who owns a definition people define: the initiative (its metadata), or
    a project or a collection (its properties)."""

    initiative = "initiative"
    project = "project"
    collection = "collection"


class PropertyDefinitionGroup(SanitizedBaseModel):
    """One owner's definitions, as the initiative's settings list them."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    owner: MetadataOwnerKind
    #: The project's or the collection's id; none for the initiative.
    owner_id: int | None = None
    #: The project's or the collection's name; none for the initiative.
    name: str | None = None
    #: Whether the reader may rename, reorder and delete these.
    can_edit: bool
    definitions: list[PropertyDefinitionRead]


class PropertyDefinitionGroups(SanitizedBaseModel):
    """An initiative's metadata, then the properties of each project and each
    collection in it the reader may edit, each under its owner."""

    groups: list[PropertyDefinitionGroup]


class PropertyDefinitionBulkDelete(SanitizedBaseModel):
    """Definitions of one initiative to delete together, or none of them."""

    initiative_id: int
    ids: list[int] = Field(..., min_length=1, max_length=MAX_BULK_DEFINITIONS)


class PropertyDeletePreview(SanitizedBaseModel):
    """What deleting some definitions would change beyond their values."""

    #: How many saved views filter on one of them, and lose those filters:
    #: the presets of the initiative's lists, the task lists embedded in its
    #: documents the reader can open, and every view anybody in the community
    #: keeps of one of its lists. A number only: which views they are, and
    #: whose, is not said.
    saved_views: int


class PropertyDefinitionPromote(SanitizedBaseModel):
    """Properties of one type, from the initiative's projects and
    collections, merged into one of its metadata, named ``name``."""

    initiative_id: int
    ids: list[int] = Field(..., min_length=1, max_length=MAX_BULK_DEFINITIONS)
    name: str = Field(..., min_length=1, max_length=100)

    @field_validator("name")
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Property name cannot be empty")
        return v


class PropertyDefinitionUpdateResponse(SanitizedBaseModel):
    """Envelope for PATCH /property-definitions/{id}.

    Always returns ``orphaned_value_count`` so the SPA can surface a
    warning when option removal leaves dangling values. For non-option
    updates this is always 0.
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    definition: PropertyDefinitionRead
    orphaned_value_count: int = 0


class PropertyValueInput(SanitizedBaseModel):
    """A single (property_id, value) pair submitted by the client.

    The value is polymorphic because the Pydantic layer can't know the
    definition's type. Typed validation runs server-side in
    ``app.services.properties._validate_value_for_type``.
    """

    property_id: int
    value: Any = None


class PropertyOptionsChange(SanitizedBaseModel):
    """Options put on and taken off one multi-select value, against the value
    as it stands when the change is written rather than a list that replaces
    it, so two people changing different options of it both stand."""

    property_id: int
    add: list[str] = Field(default_factory=list, max_length=100)
    remove: list[str] = Field(default_factory=list, max_length=100)


class PropertyStep(SanitizedBaseModel):
    """One step of a counter, up or down, from the value it holds when the
    step is written, so two people stepping it at once both count."""

    property_id: int
    up: bool


class PropertyValuesSetRequest(SanitizedBaseModel):
    """Payload for ``PUT /properties/{target}/{entity_id}``: replace-all, or
    with ``merge`` only the properties it names.

    Replacing, an empty list clears every property value on the entity.
    """

    values: list[PropertyValueInput] = Field(default_factory=list)
    #: Write only the properties ``values`` names, and take off the ones
    #: ``removed`` names, leaving every other value on the entity as it is.
    merge: bool = False
    removed: list[int] = Field(default_factory=list, max_length=100)
    #: With ``merge``, multi-select values to change an option of.
    options: list[PropertyOptionsChange] = Field(default_factory=list, max_length=100)
    #: With ``merge``, counters to step.
    steps: list[PropertyStep] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def removal_merges(self) -> PropertyValuesSetRequest:
        if (self.removed or self.options or self.steps) and not self.merge:
            raise ValueError("removed, options and steps need merge")
        changed = [
            *(change.property_id for change in self.options),
            *(step.property_id for step in self.steps),
        ]
        written = {*self.removed, *(entry.property_id for entry in self.values)}
        if len(changed) != len(set(changed)) or written.intersection(changed):
            raise ValueError("a property changes or steps once, and alone")
        return self


class PropertyValuesBulkSetRequest(PropertyValuesSetRequest):
    """Payload for ``PUT /properties/{target}/bulk``: what
    ``PUT /properties/{target}/{entity_id}`` takes, written to every one of
    many things of one kind, or to none of them."""

    entity_ids: list[int] = Field(min_length=1, max_length=BULK_IDS_MAX)


class PropertiesOnCreate(SanitizedBaseModel):
    """What every tool and sub-tool's create takes beside its own fields: the
    custom property values to write with the row, in the same transaction."""

    properties: list[PropertyValueInput] = Field(default_factory=list)


class PropertiesOnUpdate(SanitizedBaseModel):
    """What a sub-tool's update takes beside its tags: the custom property
    values to replace, in the same transaction. Omitted, they stay as they
    are; a list (empty included) replaces them all."""

    properties: list[PropertyValueInput] | None = None


class PropertySummary(SanitizedBaseModel):
    """Lightweight property value for embedding in entity reads.

    ``value`` is rehydrated from the correct typed column by the service
    layer. For ``user_reference`` properties the service attaches a
    minimal person dict (``id``, the handle, ``display_name``, ``avatar_url``).
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    property_id: int
    name: str
    type: MetadataType
    #: Who owns the definition, at most one of these: the project or the
    #: collection whose metadata it is, or the installed plug-in that keeps it
    #: under ``key``. None of them for the initiative's property.
    project_id: int | None = None
    collection_id: int | None = None
    install_id: int | None = None
    key: str | None = None
    options: list[PropertyOption] | None = None
    #: A money property's currency.
    currency: CurrencyCode | None = None
    #: A counter's step, bounds and reset value.
    counter: CounterSettings | None = None
    value: Any = Field(
        default=None,
        description=(
            "Shaped by the definition's type. For user_reference, a person: id, "
            "username, discriminator, display_name and avatar_url, or an "
            "PluginPerson when the reader is an installed plug-in. For file, a "
            "file: id, name, file_type and smart_link_url, or its id alone where "
            "the reader cannot open it. For signature, the signer as user (a "
            "person, shaped as user_reference's), the name they typed and when "
            "they signed: user, name and signed_at. A plug-in's "
            "value is as the plug-in wrote it: a list field's an array of its "
            "elements, newest first, each with its ref, and a value with a state "
            "the state beside it."
        ),
    )

    @field_serializer("value")
    def _value_out(self, value: Any) -> Any:
        """A person a ``user_reference`` value names, or a signature's signer,
        as the response's reader knows them: an installed plug-in gets an
        :class:`PluginPerson`."""
        if not isinstance(value, dict) or not responding_to_install():
            return value
        if self.type is MetadataType.user_reference:
            return PluginPerson.model_validate(value).for_install()
        if self.type is MetadataType.signature:
            # The typed name is a name, so it goes where names do.
            signer = value["user"]
            return {
                **value,
                "user": signer and PluginPerson.model_validate(signer).for_install(),
                "name": None if names_withheld() else value["name"],
            }
        return value


def annotated_properties(entity: Any) -> list[PropertySummary]:
    """The summaries ``metadata_service.annotate_properties`` put on this
    entity — read rather than recomputed, since a page's values are fetched for
    the whole page at once."""
    return list(getattr(entity, "properties", None) or [])
