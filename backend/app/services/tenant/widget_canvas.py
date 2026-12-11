"""The widgets a dashboard, document or spreadsheet holds, answered together.

A dashboard keeps its widgets in its definition. A document, wiki page or post
keeps each as a ``widget`` node in its body, and a spreadsheet keeps them per
sheet. Wherever they sit, they are read from what the row stores, never from a
request, so a reader only ever replays what an editor saved: a plug-in read has
no policy behind it, and this is what stands in for one.

An item's widgets read as its reader, in its initiative. Only a dashboard may
run as its initiative, by its view mode, and a summary reads as its reader
even there. Every statement reads in its reader's zone, or on a dashboard run
as its initiative in the zone saved on it.

Only a dashboard holds controls. What a reader picked in them is resolved into
the statements that follow them before anything runs, and a widget that draws
a comparison runs its statement a second time with the comparison's days.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, cast

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access
from app.api.deps import ActorContext
from app.core.messages import (
    DashboardMessages,
    KindMessages,
    PluginDataMessages,
    QueryMessages,
)
from app.core.references import format_ref, parse_ref
from app.core.search import SearchEntityType
from app.core.tool_set import ToolSet
from app.core.tools import kind_refusal
from app.db.session import routed_context, routed_tools
from app.models.platform.user import User
from app.models.tenant.dashboard import Dashboard
from app.models.tenant.guild_plugin import GuildPlugin
from app.schemas.sql_query import ControlPicks, QueryColumnDescription, QueryResponse
from app.schemas.tenant.dashboard import (
    DashboardControlsRead,
    DashboardDataResponse,
    DashboardWidgetData,
)
from app.schemas.tenant.plugin_data import PluginDataResponse
from app.services import query as query_service
from app.services.marketplace import plugin_data
from app.services.query import plugins as query_plugins
from app.services.query.controls import (
    DATES,
    FILTER_CONTROL,
    Settled,
    settle,
    today_in,
)
from app.services.tenant import summaries, view_as
from app.services.tenant.content_references import BODY_COLUMNS
from app.services.tenant.dashboard_definition import (
    MAX_WIDGETS,
    WIDGET_SPECS,
    DashboardDefinitionError,
    normalize_placed_widget,
    placed_widgets,
    saved_controls,
)


@dataclass(frozen=True)
class Canvas:
    """What a placed widget is answered from: the row it sits on, as stored."""

    initiative_id: int | None
    #: Each widget's binding as stored, by widget id, or the code a widget
    #: that cannot be read was refused with.
    bindings: dict[str, dict[str, Any] | str]
    #: Whose access its statements read with.
    context: Any
    #: A dashboard that runs as its initiative calls a plug-in as the
    #: installation.
    as_installation: bool = False
    #: Who is reading, whom a summary reads as.
    user: User | None = None
    #: The zone its statements read in.
    zone: str = "UTC"
    #: The starting values of its Date range and Date grouping, by type: a
    #: dashboard's controls.
    saved: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    #: What a statement names to follow each of its controls, by id.
    followed: Mapping[str, str] = field(default_factory=dict)
    #: The widgets that draw a Date range's comparison.
    comparing: frozenset[str] = frozenset()

    def displays(self, plugin_uid: str, endpoint_id: str) -> bool:
        """Whether a widget saved here displays this plug-in endpoint."""
        return any(
            isinstance(binding, dict)
            and binding.get("source") == "plugin"
            and binding.get("plugin_uid") == plugin_uid
            and binding.get("endpoint_id") == endpoint_id
            for binding in self.bindings.values()
        )


async def load_canvas(
    session: AsyncSession,
    reference: str,
    user: User | None,
    guild_context: ActorContext,
    *,
    access: str = "read",
) -> Canvas:
    """The widgets saved on the thing ``reference`` names, for a reader who
    may open it (or change it, with ``access="write"``). Refused as that
    thing's own page refuses it."""
    parsed = parse_ref(reference)
    if parsed is None:
        raise kind_refusal(reference.partition(":")[0], KindMessages.NOT_FOUND, 404)
    kind, entity_id = parsed
    row = await resource_access.load_kind(
        session, kind, entity_id, user, guild_context, access=access
    )
    routed = routed_context(session)
    own_zone = user.timezone if user is not None else "UTC"
    if isinstance(row, Dashboard):
        as_initiative = view_as.runs_as_initiative(row)
        definition = row.definition or {}
        saved, followed = saved_controls(definition, routed_tools(session))
        return Canvas(
            initiative_id=row.initiative_id,
            bindings=_dashboard_bindings(row),
            context=view_as.initiative_context(row, routed) or routed,
            as_installation=as_initiative,
            user=user,
            zone=(row.time_zone or "UTC") if as_initiative else own_zone,
            saved=saved,
            followed=followed,
            comparing=frozenset(
                str(widget["id"])
                for widget in definition.get("widgets") or ()
                if isinstance(widget, dict)
                and getattr(
                    WIDGET_SPECS.get(widget.get("type")), "draws_comparison", False
                )
            ),
        )
    holder = (
        row if hasattr(type(row), "initiative_id") else resource_access.parent_of(row)
    )
    return Canvas(
        initiative_id=holder.initiative_id,
        bindings=_item_bindings(
            await _saved_body(session, kind, entity_id), routed_tools(session)
        ),
        context=routed,
        user=user,
        zone=own_zone,
    )


def _dashboard_bindings(dashboard: Dashboard) -> dict[str, dict[str, Any] | str]:
    """Each widget's binding as the canvas draws it: the instance config laid
    over the definition, so a slot a listing left open and the community filled
    in counts the same as one the definition named outright."""
    widgets = (dashboard.definition or {}).get("widgets")
    overrides = (dashboard.config or {}).get("widgets") or {}
    bindings: dict[str, dict[str, Any] | str] = {}
    for widget in widgets if isinstance(widgets, list) else []:
        if not isinstance(widget, dict) or widget.get("id") is None:
            continue
        binding = widget.get("binding")
        override = overrides.get(widget["id"])
        bindings[str(widget["id"])] = (
            {**binding, **(override if isinstance(override, dict) else {})}
            if isinstance(binding, dict)
            else DashboardMessages.BINDING_INVALID
        )
    return bindings


async def _saved_body(session: AsyncSession, kind: str, entity_id: int) -> Any:
    """The body a thing saves, or ``None`` for a kind that has none."""
    source = BODY_COLUMNS.get(cast(SearchEntityType, kind))
    if source is None:
        return None
    model, column = source
    return (
        await session.exec(
            select(getattr(model, column)).where(model.id == entity_id)  # type: ignore[attr-defined]
        )
    ).first()


def _item_bindings(body: Any, tools: ToolSet) -> dict[str, dict[str, Any] | str]:
    """Each widget a body holds, checked as a dashboard's widgets are when
    saved: a document's are checked only now, since no server write sees them
    on the way in."""
    bindings: dict[str, dict[str, Any] | str] = {}
    for raw in placed_widgets(body):
        widget_id = raw.get("id")
        if not isinstance(widget_id, str) or widget_id in bindings:
            continue
        if len(bindings) >= MAX_WIDGETS:
            bindings[widget_id] = DashboardMessages.TOO_MANY_WIDGETS
            continue
        try:
            bindings[widget_id] = normalize_placed_widget(raw, tools)["binding"]
        except DashboardDefinitionError as refused:
            bindings[widget_id] = refused.code
    return bindings


def _query_response(result: query_service.QueryResult) -> QueryResponse:
    return QueryResponse(
        columns=[
            QueryColumnDescription(
                name=column.name,
                type=column.type,
                grain=column.grain,
                date_only=column.date_only,
            )
            for column in result.columns
        ],
        rows=[list(row) for row in result.rows],
        truncated=result.truncated,
        relations=list(result.relations),
    )


def _controls_read(settled: Settled) -> DashboardControlsRead:
    days, compared = settled.days, settled.compare_days
    return DashboardControlsRead(
        range=settled.range,
        first=days.first if days else None,
        last=days.last if days else None,
        compare=settled.compare,
        compare_first=compared.first if compared else None,
        compare_last=compared.last if compared else None,
        comparable=settled.comparable,
        grain=settled.controls.grain,
        filters={key: list(values) for key, values in settled.filters.items()},
    )


async def canvas_widget_data(
    session: AsyncSession, canvas: Canvas, picks: ControlPicks | None = None
) -> DashboardDataResponse:
    """Every widget on a canvas that reads data, answered together, with what
    *picks* set its controls to.

    Its statements run as one statement in one transaction, so every widget
    reads the same moment, and its plug-in widgets are called together, each
    with the endpoint and parameters it stores. A widget that draws a
    comparison and follows the Date range is run again in the same statement
    with the comparison's days.

    Raises :class:`query_service.QueryError` when the canvas as a whole is
    refused, and a pick no control takes is refused; a single widget's
    refusal is its own entry."""
    filter_keys = {
        word.removeprefix(f"{FILTER_CONTROL}:")
        for word in canvas.followed.values()
        if word.startswith(f"{FILTER_CONTROL}:")
    }
    settled = settle(
        canvas.saved, filter_keys, picks or ControlPicks(), today_in(canvas.zone)
    )
    # Everything each widget needs from the session is read first, one widget
    # after another; then every plug-in is called together.
    widgets: dict[str, DashboardWidgetData] = {}
    sources: dict[str, tuple[str, query_service.ResolvedQuery]] = {}
    calls: dict[str, Callable[[], Awaitable[plugin_data.PluginDataResult]]] = {}
    # The plug-in widgets that follow the Date range, by the two parameters
    # their binding names for its first and last day.
    dated: set[str] = set()
    installs: dict[str, GuildPlugin] | None = None
    for widget_id, binding in canvas.bindings.items():
        if isinstance(binding, str):
            widgets[widget_id] = DashboardWidgetData(error=binding)
            continue
        source = binding.get("source")
        sql = binding.get("sql")
        try:
            if source == "query" and isinstance(sql, str) and sql.strip():
                sources[widget_id] = (
                    sql,
                    query_service.resolve(
                        sql, tools=routed_tools(session), controls=settled.controls
                    ),
                )
            elif source == "item":
                widgets[widget_id] = await summaries.answer(
                    session, binding, canvas.user
                )
            elif source == "plugin":
                if installs is None:
                    installs = {
                        install.listing_uid: install
                        for install in (
                            await session.exec(
                                select(GuildPlugin).where(GuildPlugin.enabled.is_(True))
                            )
                        ).all()
                    }
                install = installs.get(str(binding.get("plugin_uid")))
                if install is None:
                    raise plugin_data.PluginDataError(
                        PluginDataMessages.ENDPOINT_NOT_FOUND, 404
                    )
                params = dict(binding.get("params") or {})
                dates = binding.get("dates")
                if isinstance(dates, dict) and settled.days is not None:
                    params[dates["first"]] = settled.days.first.isoformat()
                    params[dates["last"]] = settled.days.last.isoformat()
                    dated.add(widget_id)
                calls[widget_id] = await plugin_data.prepare_for_session(
                    session,
                    plugin=install,
                    endpoint_id=str(binding.get("endpoint_id")),
                    params=params,
                    initiative_id=canvas.initiative_id,
                    as_installation=canvas.as_installation,
                )
        except (query_service.QueryError, plugin_data.PluginDataError) as refused:
            widgets[widget_id] = DashboardWidgetData(error=refused.code)
    prepared = await query_plugins.prepare(
        session,
        [call for _, statement in sources.values() for call in statement.unread],
        initiative_id=canvas.initiative_id,
        as_installation=canvas.as_installation,
    )

    read_rows, *answers = await asyncio.gather(
        query_plugins.answered(prepared),
        *(call() for call in calls.values()),
        return_exceptions=True,
    )
    if isinstance(read_rows, BaseException):
        raise read_rows
    for widget_id, answer in zip(calls, answers):
        if isinstance(answer, plugin_data.PluginDataError):
            widgets[widget_id] = DashboardWidgetData(error=answer.code)
        elif isinstance(answer, BaseException):
            raise answer
        else:
            widgets[widget_id] = DashboardWidgetData(
                plugin=PluginDataResponse(
                    rows=answer.rows,
                    values=answer.values,
                    fetched_at=answer.fetched_at,
                    cached=answer.cached,
                )
            )
    # A comparison is keyed by its widget's id in a tuple, beside the
    # widget's own statement keyed by the id alone.
    statements: dict[str | tuple[str], query_service.ResolvedQuery] = {}
    for widget_id, (sql, statement) in sources.items():
        try:
            statements[widget_id] = statement = query_plugins.resolved_with(
                sql, statement, read_rows
            )
        except query_service.QueryError as refused:
            widgets[widget_id] = DashboardWidgetData(error=refused.code)
            continue
        if (
            settled.compare_days is not None
            and widget_id in canvas.comparing
            and statement.bounds
        ):
            statements[(widget_id,)] = statement.compared(settled.compare_days.bounds)

    outcomes = await query_service.execute_canvas(
        statements,
        context=canvas.context,
        initiative_id=canvas.initiative_id,
        zone=canvas.zone,
    )
    for key, outcome in outcomes.items():
        if not isinstance(key, str):
            continue
        compared = outcomes.get((key,))
        # The same statement failing over the comparison's days fails the
        # widget, as it would over the range's own, rather than reading as a
        # widget with no comparison asked of it.
        if isinstance(compared, query_service.QueryError):
            outcome = compared
        if isinstance(outcome, query_service.QueryError):
            widgets[key] = DashboardWidgetData(
                error=outcome.code, refused=_refused_sheet(outcome, canvas)
            )
            continue
        widgets[key] = DashboardWidgetData(
            result=_query_response(outcome),
            compare=_query_response(compared)
            if isinstance(compared, query_service.QueryResult)
            else None,
        )
    # A widget that answered names the controls it pays no heed to: a
    # statement follows what it names, a plug-in widget the Date range when
    # its binding names its dates, and a summary widget none.
    for key, entry in widgets.items():
        if entry.error is None:
            follows = (
                statements[key].follows
                if key in statements
                else (DATES,)
                if key in dated
                else ()
            )
            entry.ignores = [
                control_id
                for control_id, word in canvas.followed.items()
                if word not in follows
            ]
    return DashboardDataResponse(
        initiative_id=canvas.initiative_id,
        widgets=widgets,
        controls=_controls_read(settled) if canvas.followed else None,
    )


def _refused_sheet(refused: query_service.QueryError, canvas: Canvas) -> str | None:
    """The spreadsheet a statement names by its id and its reader cannot
    open, to ask for. Not where the canvas reads as its initiative, whose
    access asking would not change."""
    if (
        refused.code != QueryMessages.SHEET_NOT_FOUND
        or not refused.subject.isdigit()
        or canvas.as_installation
    ):
        return None
    return format_ref("file", int(refused.subject))
