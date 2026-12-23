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
from app.schemas.color import ColorStr
from app.schemas.kinds import BULK_IDS_MAX
from app.schemas.platform.user import PluginPerson

# Cap on the number of property predicates accepted by list endpoints.
# Bounds the per-request subquery count against the value table.
MAX_PROPERTY_FILTERS = 5
#: How many definitions one request deletes, merges or previews deleting.
MAX_BULK_DEFINITIONS = 100

_SLUG_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_\-]*$"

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
    """What a value stores."""
    label: str = Field(..., min_length=1, max_length=100)
    """What people read."""
    color: ColorStr = None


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
    """How far one step moves it."""
    min: float | None = Field(default=None, allow_inf_nan=False)
    """The lowest it goes; ``null`` for no limit."""
    max: float | None = Field(default=None, allow_inf_nan=False)
    """The highest it goes; ``null`` for no limit."""
    initial: float = Field(default=0, allow_inf_nan=False)
    """What it starts at, and goes back to on a reset."""
    look: CounterLook = CounterLook.number
    """How it is drawn."""

    @model_validator(mode="after")
    def _ordered(self) -> CounterSettings:
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(PropertyMessages.COUNTER_MIN_GREATER_THAN_MAX)
        return self


class PropertyDefinitionBase(SanitizedBaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    type: MetadataType
    """What it holds."""
    position: float = 0.0
    color: ColorStr = None
    options: list[PropertyOption] | None = None
    """For a select or multi-select, its options."""
    currency: CurrencyCode | None = None
    """The currency a money property's amounts are in; required for one, and dropped for
    every other type."""
    counter: CounterSettings | None = None
    """A counter's step, bounds and reset value; a counter left without them takes the
    defaults, and every other type drops them."""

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
    project_id: int | None = None
    """Make it this project's metadata rather than one of the initiative's properties:
    its values on the project's tasks. The project is in ``initiative_id``."""
    collection_id: int | None = None
    """Make it this collection's metadata: shown only with the collection, its values on
    the collection's files. The collection is in ``initiative_id``."""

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
    color: ColorStr = None
    options: list[PropertyOption] | None = None
    """For a select or multi-select, its options, replacing the ones it has."""
    currency: CurrencyCode | None = None
    """A money property's currency. Its amounts stay as they are: nothing
    is converted."""
    counter: CounterSettings | None = None
    """A counter's settings, all of them. Its values stay as they are until they are
    next written, which holds them to the new bounds."""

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
    project_id: int | None = None
    """The project whose metadata it is, where it is one's."""
    collection_id: int | None = None
    """The collection whose metadata it is, where it is one's."""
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
    """What the properties belong to: the initiative, a project or a collection."""
    owner_id: int | None = None
    """The project's or the collection's id; none for the initiative."""
    name: str | None = None
    """The project's or the collection's name; none for the initiative."""
    can_edit: bool
    """Whether the reader may rename, reorder and delete these."""
    definitions: list[PropertyDefinitionRead]
    """The properties."""


class PropertyDefinitionGroups(SanitizedBaseModel):
    """An initiative's metadata, then the properties of each project and each
    collection in it the reader may edit, each under its owner."""

    groups: list[PropertyDefinitionGroup]
    """The initiative's, then each project's and each collection's."""


class PropertyDefinitionBulkDelete(SanitizedBaseModel):
    """Definitions of one initiative to delete together, or none of them."""

    initiative_id: int
    ids: list[int] = Field(..., min_length=1, max_length=MAX_BULK_DEFINITIONS)


class PropertyDeletePreview(SanitizedBaseModel):
    """What deleting some definitions would change beyond their values."""

    saved_views: int
    """How many saved views filter on one of them, and would lose those filters."""


class PropertyDefinitionPromote(SanitizedBaseModel):
    """Properties of one type, from the initiative's projects and
    collections, merged into one of its metadata, named ``name``."""

    initiative_id: int
    ids: list[int] = Field(..., min_length=1, max_length=MAX_BULK_DEFINITIONS)
    """The properties to merge."""
    name: str = Field(..., min_length=1, max_length=100)

    @field_validator("name")
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Property name cannot be empty")
        return v


class PropertyDefinitionUpdateResponse(SanitizedBaseModel):
    """A changed property, and how many values hold an option that is gone."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    definition: PropertyDefinitionRead
    """The property, as it is now."""
    orphaned_value_count: int = 0
    """How many values hold an option that is gone."""


class PropertyValueInput(SanitizedBaseModel):
    """A property and the value to give it."""

    property_id: int
    """The property."""
    value: Any = None
    """Its value, shaped by the property's type. ``null`` clears it."""


class PropertyOptionsChange(SanitizedBaseModel):
    """Options put on and taken off one multi-select value, against the value
    as it stands when the change is written rather than a list that replaces
    it, so two people changing different options of it both stand."""

    property_id: int
    """The property."""
    add: list[str] = Field(default_factory=list, max_length=100)
    """The options to put on."""
    remove: list[str] = Field(default_factory=list, max_length=100)
    """The options to take off."""


class PropertyStep(SanitizedBaseModel):
    """One step of a counter, up or down, from the value it holds when the
    step is written, so two people stepping it at once both count."""

    property_id: int
    """The counter."""
    up: bool
    """Whether it goes up rather than down."""


class PropertyValuesSetRequest(SanitizedBaseModel):
    """Payload for ``PUT /properties/{target}/{entity_id}``: replace-all, or
    with ``merge`` only the properties it names.

    Replacing, an empty list clears every property value on the entity.
    """

    values: list[PropertyValueInput] = Field(default_factory=list)
    """The values to write."""
    merge: bool = False
    """Write only the properties ``values`` names, and take off the ones ``removed``
    names, leaving every other value on the entity as it is."""
    removed: list[int] = Field(default_factory=list, max_length=100)
    """With ``merge``, the properties to take off."""
    options: list[PropertyOptionsChange] = Field(default_factory=list, max_length=100)
    """With ``merge``, multi-select values to change an option of."""
    steps: list[PropertyStep] = Field(default_factory=list, max_length=100)
    """With ``merge``, counters to step."""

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
    """The things to write it to."""


class PropertiesOnCreate(SanitizedBaseModel):
    """What every tool and sub-tool's create takes beside its own fields: the
    custom property values to write with the row, in the same transaction."""

    properties: list[PropertyValueInput] = Field(default_factory=list)
    """The custom property values it starts with."""


class PropertiesOnUpdate(SanitizedBaseModel):
    """What a sub-tool's update takes beside its tags: the custom property
    values to replace, in the same transaction. Omitted, they stay as they
    are; a list (empty included) replaces them all."""

    properties: list[PropertyValueInput] | None = None
    """Its custom property values, replacing the ones it has."""


class PropertySummary(SanitizedBaseModel):
    """A custom property and the value it has on something."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    property_id: int
    """The property."""
    name: str
    type: MetadataType
    """What it holds."""
    project_id: int | None = None
    """The project whose metadata it is, where it is one's."""
    collection_id: int | None = None
    """The collection whose metadata it is, where it is one's."""
    install_id: int | None = None
    """The installed plug-in that added it; ``null`` for one people made."""
    key: str | None = None
    """What that plug-in calls it."""
    options: list[PropertyOption] | None = None
    """For a select or multi-select, its options."""
    currency: CurrencyCode | None = None
    """A money property's currency."""
    counter: CounterSettings | None = None
    """A counter's step, bounds and reset value."""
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
