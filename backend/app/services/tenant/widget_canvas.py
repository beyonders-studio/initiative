"""The widgets a dashboard, document or spreadsheet holds, answered together.

A dashboard keeps its widgets in its definition. A document, wiki page or post
keeps each as a ``widget`` node in its body, and a spreadsheet keeps them per
sheet. Wherever they sit, they are read from what the row stores, never from a
request, so a reader only ever replays what an editor saved: a plug-in read has
no policy behind it, and this is what stands in for one.

An item's widgets read as its reader, in its initiative. Only a dashboard may
run as its initiative, by its view mode, and a summary reads as its reader
even there.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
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
from app.schemas.sql_query import QueryColumnDescription, QueryResponse
from app.schemas.tenant.dashboard import DashboardWidgetData
from app.schemas.tenant.plugin_data import PluginDataResponse
from app.services import query as query_service
from app.services.marketplace import plugin_data
from app.services.query import plugins as query_plugins
from app.services.tenant import summaries, view_as
from app.services.tenant.content_references import BODY_COLUMNS
from app.services.tenant.dashboard_definition import (
    MAX_WIDGETS,
    DashboardDefinitionError,
    normalize_placed_widget,
    placed_widgets,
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
    if isinstance(row, Dashboard):
        return Canvas(
            initiative_id=row.initiative_id,
            bindings=_dashboard_bindings(row),
            context=view_as.initiative_context(row, routed) or routed,
            as_installation=view_as.runs_as_initiative(row),
            user=user,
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


async def canvas_widget_data(
    session: AsyncSession, canvas: Canvas
) -> dict[str, DashboardWidgetData]:
    """Every widget on a canvas that reads data, answered together.

    Its statements run as one statement in one transaction, so every widget
    reads the same moment, and its plug-in widgets are called together, each
    with the endpoint and parameters it stores.

    Raises :class:`query_service.QueryError` when the canvas as a whole is
    refused; a single widget's refusal is its own entry."""
    # Everything each widget needs from the session is read first, one widget
    # after another; then every plug-in is called together.
    widgets: dict[str, DashboardWidgetData] = {}
    sources: dict[str, tuple[str, query_service.ResolvedQuery]] = {}
    calls: dict[str, Callable[[], Awaitable[plugin_data.PluginDataResult]]] = {}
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
                    query_service.resolve(sql, tools=routed_tools(session)),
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
                calls[widget_id] = await plugin_data.prepare_for_session(
                    session,
                    plugin=install,
                    endpoint_id=str(binding.get("endpoint_id")),
                    params=binding.get("params") or {},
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
    statements: dict[str, query_service.ResolvedQuery] = {}
    for widget_id, (sql, statement) in sources.items():
        try:
            statements[widget_id] = query_plugins.resolved_with(
                sql, statement, read_rows
            )
        except query_service.QueryError as refused:
            widgets[widget_id] = DashboardWidgetData(error=refused.code)

    outcomes = await query_service.execute_canvas(
        statements,
        context=canvas.context,
        initiative_id=canvas.initiative_id,
    )
    for widget_id, outcome in outcomes.items():
        widgets[widget_id] = (
            DashboardWidgetData(
                error=outcome.code, refused=_refused_sheet(outcome, canvas)
            )
            if isinstance(outcome, query_service.QueryError)
            else DashboardWidgetData(result=_query_response(outcome))
        )
    return widgets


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
