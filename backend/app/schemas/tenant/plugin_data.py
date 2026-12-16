"""What the widget data plane sends back.

Two payloads, and the difference between them is the point.

:class:`PluginDataResponse` is the plug-in's own answer, read through the returns its
endpoint declares: the ones holding several become rows, the ones holding a
single value stay whole beside them. The projection is by name alone — nothing
here interprets a value, and the manifest is the only thing that says what the
names are.

:class:`PluginWidgetCatalogResponse` is what a dashboard needs before it can bind
anything: which installed plug-ins offer widgets, which sources each widget draws,
and the module the browser will run in its sandbox. It is read off each
install's **pinned** definition, so a canvas is authored against the version the
guild chose rather than whatever the catalog says today.

:class:`PluginActionRun` runs one of a plug-in's
actions on an item, and :class:`PluginActionResult` is the item's values for
that plug-in afterwards.
"""

import builtins
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import Field

from app.core.tools import ITEM_KINDS
from app.schemas.base import RawTextStr, SanitizedBaseModel


class PluginSummaryReturn(SanitizedBaseModel):
    """One figure a plug-in's community summary declares: its key, its type,
    the plug-in's own label for it, and what it is counted against."""

    key: str
    type: str
    label: dict[str, str] | None = None
    list: bool = False
    of: str | None = None


class PluginSummaryRead(SanitizedBaseModel):
    """An installed plug-in that says where the community stands with it."""

    plugin_id: int
    name: str
    """The install's name, which the community chose."""
    returns: list[PluginSummaryReturn] = []


class PluginSummaryListResponse(SanitizedBaseModel):
    items: list[PluginSummaryRead] = []


class PluginDataResponse(SanitizedBaseModel):
    """One data source's answer, in the two shapes its endpoint declared."""

    rows: list[dict[str, Any]] = []
    """One entry per index across the endpoint's ``list`` returns, read side by side."""
    values: dict[str, Any] = {}
    """The endpoint's returns that hold one value."""
    fetched_at: datetime
    """When the plug-in answered, which is earlier than now for a cached answer."""
    cached: bool = False
    """Whether this answer came from the cache."""


class PluginParamOptionSource(SanitizedBaseModel):
    """Where a parameter's permitted values come from, when only the plug-in knows.

    A repository, a label, a board: every one of them differs per install,
    changes after it, and can be enumerated only by the plug-in holding that
    install's credential — so none can be written into a manifest, which is
    published once and identical on every deployment. The manifest names a read
    of the plug-in's own instead, and this is that naming, carried through to
    whoever draws the control.
    """

    endpoint: str
    """A ``read`` endpoint the same plug-in declares."""
    key: str
    """Which of its ``list`` returns holds the values."""
    label_key: str | None = None
    """A second return holding what a person reads, where the value is opaque."""
    needs: dict[str, str] = {}
    """What to send that endpoint: one of its parameters, to one of the parameters
    collected here."""


class PluginDataParam(SanitizedBaseModel):
    """One parameter an endpoint accepts, from its ``params``."""

    key: str
    type: str
    label: dict[str, str] = {}
    required: bool = False
    #: Spelled from builtins: the ``list`` field below would otherwise be what
    #: a deferred annotation (Python 3.14) reads it as.
    options: builtins.list[str] | None = None
    """The choices, when there is a fixed set."""
    options_from: PluginParamOptionSource | None = None
    """Where to read the choices from, when only the plug-in can list them."""
    list: bool = False
    """Whether the parameter takes several values."""


class PluginDataReturn(SanitizedBaseModel):
    """One thing an endpoint hands back, from its ``returns``.

    Declared rather than discovered, because a consumer binds one of these
    before the endpoint has ever run. The ones marked ``list`` are what become
    the rows — so they are also the columns a statement over those rows may
    name.
    """

    key: str
    type: str
    label: dict[str, str] = {}
    list: bool = False
    """Whether it holds several values. Those that do are read side by side as rows."""


class PluginEndpointRead(SanitizedBaseModel):
    """A read endpoint a widget may bind to.

    Reads only. A write and an emission are both real endpoints and neither
    fills a tile, so neither belongs in a widget picker.
    """

    id: str
    permission: str | None = None
    """The initiative permission a reader has to hold to read it, when it names one."""
    cache_ttl_seconds: int = 0
    """How long an answer may be kept, in seconds, as the plug-in asks."""
    params: list[PluginDataParam] = []
    returns: list[PluginDataReturn] = []
    """What it answers with."""


class PluginWidgetRead(SanitizedBaseModel):
    """One widget an installed plug-in contributes."""

    type: str
    """Its name: ``plugin:<listing_uid>:<widget_id>``."""
    id: str
    meta: dict[str, Any] = {}
    """The widget's own strings, in every language its author supplied."""
    #: The browser-side module. Opaque and carried verbatim: it is JavaScript,
    #: already size-capped by the manifest validator, and passing it through the
    #: plain-text sanitizer would rewrite operators like ``a < b`` into
    #: something that no longer parses. Nothing on this side reads, compiles, or
    #: evaluates it — the browser's sandbox is the only thing that runs it.
    module_source: RawTextStr
    """The JavaScript module that draws it, run in a sandbox in the browser."""
    endpoints: list[str] = []
    """Which of the plug-in's read endpoints this widget draws."""
    sample_data: dict[str, Any] = {}
    """Sample answers to draw in a preview, by endpoint id."""


class PluginWidgetCatalogEntry(SanitizedBaseModel):
    """One installed plug-in's widgets and read endpoints."""

    plugin_id: int
    plugin_uid: str = Field(max_length=14)
    public_id: str | None = None
    """The id a statement names it by in ``plugin()``; each endpoint's id is
    ``plugin.<public_id>.<name>``."""
    name: str
    enabled: bool = True
    widgets: list[PluginWidgetRead] = []
    endpoints: list[PluginEndpointRead] = []


class PluginWidgetCatalogResponse(SanitizedBaseModel):
    items: list[PluginWidgetCatalogEntry] = []


class PluginParamOption(SanitizedBaseModel):
    """One value a parameter permits."""

    value: str
    label: str | None = None
    """What a person reads; absent when the value reads for itself."""


class PluginParamOptionsResponse(SanitizedBaseModel):
    """The menu for one parameter, or why there is not one.

    ``unavailable`` is never an error. A source that will not resolve — the plug-in
    is down, a credential nobody has connected, a sibling not yet chosen — must
    leave the parameter **enterable**, because a control disabled on those
    grounds has made a valid configuration unreachable. A consumer draws a menu
    when there is one and a text field when there is not.
    """

    options: list[PluginParamOption] = []
    unavailable: str | None = None
    """``no-source``, ``needs-sibling`` or ``unresolved``."""


ItemKind = Enum("ItemKind", {name: name for name in ITEM_KINDS}, type=str)
ItemKind.__doc__ = "A kind of item a plug-in's fields and actions are offered on."


class PluginActionRun(SanitizedBaseModel):
    """The item to run an action on, and what the reader gave the action."""

    entity_type: ItemKind
    entity_id: int
    params: dict[str, Any] | None = None
    """What the reader answered, by key, for the parameters the action asks for; nothing
    else is taken."""
    element: str | None = None
    """The ``ref`` of the list element the action was run from, when it was."""


class PluginActionResult(SanitizedBaseModel):
    """The values the plug-in shows on the item after its action, by key."""

    values: dict[str, Any]
