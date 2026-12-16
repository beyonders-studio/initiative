from __future__ import annotations

from datetime import date
from enum import Enum
from typing import TYPE_CHECKING, Any

from pydantic import ConfigDict, Field

from app.models.tenant.dashboard import DashboardViewMode
from app.schemas.base import SanitizedBaseModel, TitleStr
from app.schemas.query import DateBucket, PageMeta
from app.schemas.tenant.archive import ToolCan
from app.schemas.tenant.property import PropertiesOnCreate
from app.schemas.tenant.resource_grant import ResourceGrantSchema, initiative_readable
from app.schemas.tenant.tool import ToolSummaryBase
from app.services.fields.spec import FieldType
from app.services.tenant.dashboard_definition import (
    BUILTIN_SOURCES,
    ITEM_SOURCE,
    WIDGET_PRESETS,
    WIDGET_SPECS,
    OptionKind,
)

if TYPE_CHECKING:  # pragma: no cover
    from app.db.guild_standing import ActorContext


# Derived from the widget registry rather than restated: a new primitive
# reaches the API — and, through the generated types, the frontend's drift
# test — without an edit here.
WidgetType = Enum("WidgetType", {name: name for name in sorted(WIDGET_SPECS)}, type=str)
WidgetType.__doc__ = "Widget primitives this build has renderers for."

BindingSource = Enum(
    "BindingSource", {name: name for name in sorted(BUILTIN_SOURCES)}, type=str
)
BindingSource.__doc__ = "Data sources a widget binding may name."


class DashboardBase(SanitizedBaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)


class DashboardCreate(DashboardBase, PropertiesOnCreate):
    name: TitleStr = Field(..., min_length=1, max_length=255)
    initiative_id: int | None = None
    """The initiative it belongs to, or ``null`` for a dashboard of the whole community,
    which reads across its initiatives as each viewer reaches them."""
    tag_ids: list[int] | None = None
    listing_uid: str | None = Field(default=None, max_length=14)
    """Make it from a marketplace listing, named by its uid. ``definition`` is then
    ignored."""
    definition: dict[str, Any] = Field(default_factory=dict)
    """Its widgets and where they sit. Omitted, an empty dashboard."""
    config: dict[str, Any] = Field(default_factory=dict)
    grants: list[ResourceGrantSchema] = Field(default_factory=initiative_readable)
    """Who it is shared with, as ``PUT …/grants`` takes it. Omitted, every member of the
    initiative can read it."""


class DashboardInstalledListings(SanitizedBaseModel):
    """How many dashboards in this community came from each marketplace listing.

    Keyed by listing uid, because that is what an install pins. Answered here
    rather than by the catalog: which listings a community has is community data, and the
    catalog holds none of it. Small and unpaginated by construction — one entry
    per distinct listing, not per dashboard — so a browse surface can mark what
    is already installed without walking the dashboard list.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    counts: dict[str, int] = Field(default_factory=dict)


class DashboardUpdate(SanitizedBaseModel):
    name: TitleStr | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    definition: dict[str, Any] | None = None
    """Its widgets and where they sit, replaced as a whole."""
    config: dict[str, Any] | None = None


class DashboardPreview(SanitizedBaseModel):
    """A dashboard as a list's card draws it: its canvas alone. Every widget
    draws from sample data there, so a list runs none of their queries."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    definition: dict[str, Any]
    config: dict[str, Any]


class DashboardSummary(DashboardBase, ToolSummaryBase[ToolCan]):
    initiative_id: int | None
    """None for a dashboard of the whole community."""
    listing_uid: str | None = None
    """The marketplace listing it came from; ``null`` for one made here."""
    listing_version: str | None = None
    view_mode: DashboardViewMode = DashboardViewMode.individual
    """Whose access the query widgets answer from: each viewer's own, or full read
    access to the initiative, the same for everyone."""
    preview: DashboardPreview | None = None
    """Its definition, when the list was asked for previews."""


class DashboardListResponse(PageMeta):
    items: list[DashboardSummary]


class DashboardRead(DashboardSummary):
    # The canvas body is only sent on the detail read — a list of dashboards
    # doesn't render widgets, and definitions are the largest field here.
    definition: dict[str, Any] = Field(default_factory=dict)
    """Its widgets and where they sit."""
    config: dict[str, Any] = Field(default_factory=dict)
    can_run_as_initiative: bool = False
    """Whether the reader may set this dashboard to run as its initiative, or change its
    widgets while it does."""
    time_zone: str | None = None
    """The zone it answers in while it runs as its initiative: that of whoever chose it.
    None until then."""

    @classmethod
    def derived_fields(
        cls, row: Any, *, context: ActorContext, user_id: int | None
    ) -> dict[str, Any]:
        # Local imports avoid a schema -> service import cycle.
        from app.db.guild_standing import GuildContext
        from app.services.tenant import view_as

        return {
            **super().derived_fields(row, context=context, user_id=user_id),
            "can_run_as_initiative": isinstance(context, GuildContext)
            and view_as.may_run_as_initiative(context, row.initiative_id),
        }


class DashboardViewModeRequest(SanitizedBaseModel):
    mode: DashboardViewMode


class DashboardWidgetData(SanitizedBaseModel):
    """One widget's answer when its canvas is loaded: a statement's rows, a
    plug-in widget's rows and values, a summary of one thing, the thing it
    names that its reader cannot open, or the code it was refused with.
    Exactly one of those is set."""

    result: QueryResponse | None = None
    plugin: PluginDataResponse | None = None
    summary: SummaryRead | None = None
    refused: str | None = None
    """The thing the widget names, as a reference (``file:12``), when its reader cannot
    open it: what they may ask for."""
    error: str | None = None
    ignores: list[str] = Field(default_factory=list)
    """The ids of the dashboard's controls it does not follow, for a widget that
    answered."""
    compare: QueryResponse | None = None
    """Its statement's rows over the Date range's comparison, with the same columns, for
    a widget that draws one."""


class DashboardControlsRead(SanitizedBaseModel):
    """What a dashboard's controls were set to for one answer: each pick as
    spelled, and the days the range and its comparison came to in the zone it
    answered in, so a picker shows them without working them out again."""

    range: str | None = None
    first: date | None = None
    last: date | None = None
    compare: str | None = None
    compare_first: date | None = None
    compare_last: date | None = None
    comparable: bool = True
    """Whether the range may be compared: one reaching past today is not."""
    grain: DateBucket | None = None
    filters: dict[str, list[int | str]] = Field(default_factory=dict)
    """What each Filter picked, by its key. A Filter at All is absent."""


class DashboardDataResponse(SanitizedBaseModel):
    """Every widget on a canvas that reads data, answered together, keyed by
    widget id."""

    initiative_id: int | None
    """The initiative it reads; ``null`` for a dashboard of the whole community, which
    reads every initiative its viewer reaches."""
    widgets: dict[str, DashboardWidgetData]
    controls: DashboardControlsRead | None = None
    """What its controls were set to; None for a canvas without any."""


from app.schemas.sql_query import QueryResponse
from app.schemas.tenant.plugin_data import PluginDataResponse
from app.schemas.tenant.summary import SummaryRead

DashboardWidgetData.model_rebuild()


# --- widget catalog --------------------------------------------------------
#
# What the editor's palette needs to know about each widget: how small it may
# be placed, what it can bind to, and which display options it takes. It is a
# projection of WIDGET_SPECS, served rather than duplicated, so the frontend
# never carries a second copy of the vocabulary.


class WidgetOption(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    key: str
    values: list[str]
    """The values it offers, in order."""
    default: str
    """The value used when a definition names none."""
    kind: OptionKind = "choice"
    """``choice`` picks one of ``values``; ``number`` and ``date`` take a value of their
    own (a target, its day) and are empty until one is given."""


class WidgetSlot(SanitizedBaseModel):
    """One column a widget needs, and what may fill it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    name: str
    types: list[FieldType]
    """The field types this slot accepts."""
    required: bool = True
    repeatable: bool = False
    """Whether several columns may fill it."""


class WidgetCatalogEntry(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    type: WidgetType  # type: ignore[valid-type]
    min_w: int
    min_h: int
    default_w: int
    default_h: int
    shape: list[WidgetSlot] = Field(default_factory=list)
    """The columns this widget draws, in the order it reads them. Empty means it draws
    whatever it is given."""
    options: list[WidgetOption] = Field(default_factory=list)
    sources: list[BindingSource] = Field(default_factory=list)  # type: ignore[valid-type]
    """What its binding may name."""
    kinds: list[str] = Field(default_factory=list)
    """For a widget bound to one thing, the built-in kinds it takes; a tool plug-in's
    rows are taken as well."""


class WidgetPresetEntry(SanitizedBaseModel):
    """A named widget built from a primitive plus fixed options — the palette's
    ready-made entries ("Bar chart"), and later the shape a listing uses to
    contribute its own."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    name: str
    primitive: WidgetType  # type: ignore[valid-type]
    options: dict[str, str] = Field(default_factory=dict)


class WidgetCatalog(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    widgets: list[WidgetCatalogEntry]
    presets: list[WidgetPresetEntry]


def build_widget_catalog() -> WidgetCatalog:
    from app.services.tenant.summaries import SUMMARY_KINDS

    return WidgetCatalog(
        widgets=[
            WidgetCatalogEntry(
                type=name,
                min_w=spec.min_w,
                min_h=spec.min_h,
                default_w=spec.default_w,
                default_h=spec.default_h,
                shape=[
                    WidgetSlot(
                        name=slot.name,
                        types=sorted(slot.types, key=lambda kind: kind.value),
                        required=slot.required,
                        repeatable=slot.repeatable,
                    )
                    for slot in spec.shape
                ],
                options=[
                    WidgetOption(
                        key=key,
                        values=list(option.values),
                        default=option.default,
                        kind=option.kind,
                    )
                    for key, option in spec.options.items()
                ],
                sources=sorted(spec.sources),
                kinds=list(SUMMARY_KINDS) if ITEM_SOURCE in spec.sources else [],
            )
            for name, spec in sorted(WIDGET_SPECS.items())
        ],
        presets=[
            WidgetPresetEntry(
                name=name,
                primitive=preset.primitive,
                options=dict(preset.options),
            )
            for name, preset in sorted(WIDGET_PRESETS.items())
        ],
    )
