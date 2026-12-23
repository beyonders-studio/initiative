"""A tool plug-in's rows and items, as its declaration's fields.

One shape serves every tool plug-in's tool and each of its items: the
universal fields every tool row has, and ``fields``, its declared fields by
key, as a JSON object held to the declaration when the request arrives
(``app.services.tenant.plugin_tool_rows``). A value is one of JSON's: a
string (which may mention people, as a description does), a number, a
boolean or a list of option values. A field naming a person
(``user_reference``) sits in ``people`` instead, read as every person is, so
an installed plug-in names them by its references.
"""

from __future__ import annotations

from datetime import datetime
from typing import Self

from pydantic import ConfigDict, Field, model_validator

from app.core.identity_boundary import GuildId, PersonId
from app.schemas.base import MentionStr, SanitizedBaseModel, TitleStr, reject_null
from app.schemas.query import PageMeta
from app.schemas.tenant.archive import ToolCan, ToolState
from app.schemas.tenant.created_by import CreatedByRead
from app.schemas.tenant.property import CurrencyCode, PropertySummary
from app.schemas.tenant.resource_grant import ResourceGrantSchema, initiative_readable
from app.schemas.tenant.tag import TagSummary

#: Its declared fields' values by key, but the ones naming a person.
FieldValues = dict[str, MentionStr | bool | int | float | list[str] | None]
#: Its declared fields naming a person, by key.
PersonValues = dict[str, PersonId | None]


class PluginToolValues(SanitizedBaseModel):
    """Values for a row's declared fields. A null clears one; a counter and a
    checkbox are never empty."""

    fields: FieldValues = Field(default_factory=dict)
    """Values, by the field's key."""
    people: PersonValues = Field(default_factory=dict)
    """People, by the field's key."""


class PluginToolRowCreate(PluginToolValues):
    """A new row: of the tool, in the initiative ``initiative_id`` names, or of
    an item, under the row ``parent_id`` names. A field left out starts at its
    default, and a counter at its start."""

    initiative_id: int | None = None
    parent_id: int | None = None
    """For an item, the row it goes under."""
    name: TitleStr = Field(..., min_length=1, max_length=255)
    position: float | None = Field(default=None, allow_inf_nan=False)
    grants: list[ResourceGrantSchema] = Field(default_factory=initiative_readable)
    """Who the tool's row is shared with, as ``PUT …/grants`` takes it. An item is
    shared as its tool is, and takes none."""
    tag_ids: list[int] = Field(default_factory=list, max_length=100)


class PluginToolRowUpdate(PluginToolValues):
    """A change to a row. Only what is sent changes."""

    name: TitleStr | None = Field(default=None, min_length=1, max_length=255)
    position: float | None = Field(default=None, allow_inf_nan=False)
    tag_ids: list[int] | None = Field(default=None, max_length=100)
    """Its tags, all of them: the ones sent replace the ones it has."""

    _required = reject_null("name", "position")


class PluginToolActionRun(PluginToolValues):
    """The answers to an action's ``params``, as values of the fields they
    name."""


class PluginToolStep(SanitizedBaseModel):
    """Move one counter field of a row: by ``by``, a signed amount, or, left
    out, by the field's own step, up, or down where ``down`` says so."""

    field: str = Field(..., min_length=1)
    """The key of the counter field to move."""
    by: float | None = Field(default=None, allow_inf_nan=False)
    """How far to move it, up or down by its sign. Omitted, the field's own step."""
    down: bool = False
    """Whether the field's own step goes down."""

    @model_validator(mode="after")
    def _one_way(self) -> Self:
        if self.by is not None and self.down:
            raise ValueError("by is signed: send it alone, or down alone")
        return self


class PluginToolRowRead(ToolState[ToolCan], CreatedByRead):
    """One row of a tool plug-in's tool or of one of its items."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    kind: str
    """The kind of row it is."""
    id: int
    community_id: GuildId
    initiative_id: int
    """The initiative it is in: an item's is its tool's."""
    parent_id: int | None = None
    """The row an item sits under; none for the tool's own row."""
    name: str
    position: float
    fields: FieldValues
    """Its values, by the field's key."""
    people: PersonValues
    """The people it names, by the field's key."""
    comments_enabled: bool = True
    """Whether its comment thread is on: an item's follows its tool's."""
    grants: list[ResourceGrantSchema] = Field(default_factory=list)
    """Who the tool's row is shared with; an item answers to its tool's."""
    tags: list[TagSummary] = Field(default_factory=list)
    properties: list[PropertySummary] = Field(default_factory=list)
    """The values it holds of the initiative's properties, and those plug-ins show on
    it, as any tool's read carries them."""
    created_at: datetime
    updated_at: datetime
    preview: dict[str, list[PluginToolRowRead]] | None = None
    """What its card shows of what is under it, when a list was asked for previews: the
    first items of each item table directly under it, in their order, by the item
    table's kind."""


class PluginToolRowList(PageMeta):
    items: list[PluginToolRowRead]


#: Text in each language it is given in, by language code.
LocalizedText = dict[str, str]


class PluginToolOptionRead(SanitizedBaseModel):
    """One option of a select or multi-select field."""

    value: str
    """What a row stores."""
    label: LocalizedText
    """What people read, by language."""
    color: str | None = None
    """Its color, a hex ``#rrggbb``, where it declares one."""


class PluginToolCounterRead(SanitizedBaseModel):
    """A counter field's bounds, step and start: each a number, or the key of
    a number field of the same row. Left out, a side is open, the step is 1
    and the start is 0."""

    min: str | int | float | None = None
    """The lowest it goes."""
    max: str | int | float | None = None
    """The highest it goes."""
    step: str | int | float | None = None
    """How far one step moves it."""
    initial: str | int | float | None = None
    """Where it starts."""


class PluginToolFieldRead(SanitizedBaseModel):
    """One field a table of the tool declares, by its key in ``fields`` (or
    in ``people``, for a ``user_reference``)."""

    key: str
    """What a row's ``fields`` calls it."""
    name: LocalizedText
    kind: str
    """The contract's field kind: ``text``, ``number``, ``counter``, ``select``,
    ``user_reference`` and the rest."""
    default: str | bool | int | float | list[str] | None = None
    """What a new row holds when nothing is written to it."""
    required: bool = False
    """Whether a row has to have it."""
    options: list[PluginToolOptionRead] = Field(default_factory=list)
    """A select's or a multi-select's options."""
    currency: CurrencyCode | None = None
    """A currency field's currency."""
    counter: PluginToolCounterRead | None = None
    """A counter field's bounds."""


class PluginToolItemRead(SanitizedBaseModel):
    """One item table of the tool: its rows sit under the rows of
    ``parent``."""

    kind: str
    """What ``/plugin-tools/{kind}`` calls it."""
    key: str
    """What the tool calls it."""
    name: LocalizedText
    parent: str
    """The kind its rows sit under: the tool's, or another item's."""
    fields: list[PluginToolFieldRead]
    """The fields its rows have."""
    finishes: bool = False
    """Whether its rows finish, so that something can wait on one."""


class PluginToolActionRead(SanitizedBaseModel):
    """One action of the tool, run on a row of ``on``."""

    id: str
    name: LocalizedText
    on: str
    """The kind of the rows it runs on."""
    params: list[str] = Field(default_factory=list)
    """The fields of that row whose values it asks for when it runs."""
    confirm: LocalizedText | None = None
    """What to ask before it runs, where it asks."""
    icon: str | None = None
    """The icon drawn before its name, one of the tool icons."""


class PluginToolRead(SanitizedBaseModel):
    """A tool plug-in's tool as it declares it: its names, its own rows'
    fields, its items and its actions, and the formats its rows export in.
    Its layouts are the app's to draw."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    kind: str
    """What ``/plugin-tools/{kind}`` calls it."""
    key: str
    """What its plug-in calls it."""
    name: LocalizedText
    instance_name: LocalizedText
    """What one row of the tool is called."""
    icon: str
    """Its icon's name."""
    fields: list[PluginToolFieldRead]
    """The fields its own rows have."""
    items: list[PluginToolItemRead]
    actions: list[PluginToolActionRead]
    """What can be run on a row."""
    export_formats: list[str]
    """The formats its rows export in: ``json``, the envelope, and for a tool with one
    item table ``csv`` and ``xlsx``, a table of one row's items."""
