"""Run a reader's own SQL against their guild's data.

Guild-scoped, and gated by nothing more than reaching it: the dependency that
admits the request decides who the reader is, and the query then runs under
exactly the context that dependency established — same identity, same guild,
same grant if there is one. A query therefore returns what its author reaches
through any other part of the app, which is why membership is the whole of the
permission question here.

A plug-in's rows are the one exception: no policy answers for them, because
they are not the community's tables. A statement that calls a plug-in is a
widget being written, so it runs as that widget's preview does: for somebody
who may change what it sits on (a dashboard, a document, a spreadsheet), in
that thing's initiative. A placed widget is read with everything else saved
beside it (``/widget-data/{reference}``), from what was saved.

A statement names datasets rather than a scope, so a caller that belongs to
one initiative sends its id and the rows come back narrowed to it. That only
ever removes rows — the reader still reaches exactly what they reach elsewhere —
and it is what lets an initiative's dashboard ask a guild-scoped question.

What the statement may say, and what running it may cost, are answered in
:mod:`app.services.query`.
"""

from collections.abc import Iterable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import CurrentUser, GuildContext, RLSSessionDep, get_guild_membership
from app.api.refusals import (
    PLUGIN_DATA_CODES,
    QUERY_CODES,
    refuses,
)
from app.core.messages import (
    DashboardMessages,
    GuildPluginMessages,
    InitiativeMessages,
    KindMessages,
    PluginDataMessages,
    PluginServiceMessages,
    QueryMessages,
)
from app.db.session import routed_context, routed_tools
from app.schemas.field_catalog import FieldDescription
from app.schemas.sql_query import (
    ControlPicks,
    QueryBuildRequest,
    QueryBuildResponse,
    QueryColumnDescription,
    QueryFilterGroupSpec,
    QueryFilterNode,
    QueryFollowAnswer,
    QueryFollowCandidate,
    QueryFollowRequest,
    QueryFollowResponse,
    QueryPluginDescription,
    QueryRequest,
    QueryResponse,
    QueryShapeResponse,
    QuerySheetDescription,
)
from app.schemas.tenant.dashboard import DashboardDataResponse, DashboardWidgetData
from app.services import fields as fields_registry
from app.services import query as query_service
from app.services.query import build as query_builder
from app.services.query import controls as query_controls
from app.services.query import follow as query_follow
from app.services.query import plugins as query_plugins
from app.services.query.resolve import PluginCall, SheetCall
from app.services.tenant import summaries, widget_canvas
from app.services.tenant.dashboard_definition import normalize_item_binding

router = APIRouter()


@router.post(
    "/query/describe",
    response_model=QueryShapeResponse,
    responses=refuses(
        {
            404: [PluginDataMessages.ENDPOINT_NOT_FOUND],
            422: QUERY_CODES,
            503: [QueryMessages.INTERRUPTED],
            504: [QueryMessages.TIMED_OUT],
        }
    ),
)
async def describe_query(
    payload: QueryRequest,
    session: RLSSessionDep,
    guild_context: Annotated[GuildContext, Depends(get_guild_membership)],
) -> QueryShapeResponse:
    """Say what one statement would return, without running it.

    Costs a plan and no rows, so a builder may ask as often as it likes: a
    plug-in it reads is described from its declaration, not called.
    """
    columns, statement = await query_plugins.described(
        session, payload.sql, initiative_id=payload.initiative_id
    )
    return QueryShapeResponse(
        columns=_described(columns),
        relations=list(statement.relations),
        sheets=_sheets(statement),
        plugins=_plugins(statement),
    )


def _sheets(statement: query_service.ResolvedQuery) -> list[QuerySheetDescription]:
    """The ranges a statement read, as both endpoints describe them."""
    return [
        QuerySheetDescription(
            alias=alias,
            sheets=list(sheet.sheet_names),
            fields=[
                FieldDescription(**entry) for entry in fields_registry.describe(sheet)
            ],
        )
        for alias, sheet in statement.sheets
    ]


def _plugins(statement: query_service.ResolvedQuery) -> list[QueryPluginDescription]:
    """The plug-in endpoints a statement read, as both endpoints describe them."""
    return [
        QueryPluginDescription(
            alias=alias,
            fields=[
                FieldDescription(**entry) for entry in fields_registry.describe(rows)
            ],
        )
        for alias, rows in statement.plugins
    ]


def _described(
    columns: Iterable[query_service.QueryColumn],
) -> list[QueryColumnDescription]:
    """The executor's columns on the wire. Both endpoints answer with them."""
    return [
        QueryColumnDescription(
            name=column.name,
            type=column.type,
            grain=column.grain,
            date_only=column.date_only,
        )
        for column in columns
    ]


@router.post(
    "/query",
    response_model=QueryResponse,
    responses=refuses(
        {
            400: [PluginDataMessages.INVALID_PARAMS],
            403: [
                GuildPluginMessages.AGE_RESTRICTED,
                GuildPluginMessages.CONNECTION_BLOCKED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PluginDataMessages.PERMISSION_REQUIRED,
            ],
            404: [
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
                PluginDataMessages.ENDPOINT_NOT_FOUND,
                PluginDataMessages.SERVICE_NOT_REGISTERED,
            ],
            409: PLUGIN_DATA_CODES,
            422: [
                *QUERY_CODES,
                QueryMessages.CONTROL_PICK_INVALID,
                QueryMessages.TOO_EXPENSIVE,
            ],
            429: [QueryMessages.BUSY],
            502: [
                PluginDataMessages.RESPONSE_TOO_LARGE,
                PluginDataMessages.SERVICE_UNAVAILABLE,
            ],
            503: [
                PluginDataMessages.BUSY,
                PluginServiceMessages.SIGNING_NOT_CONFIGURED,
                QueryMessages.INTERRUPTED,
            ],
            504: [QueryMessages.TIMED_OUT],
        }
    ),
)
async def run_query(
    payload: QueryRequest,
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: Annotated[GuildContext, Depends(get_guild_membership)],
) -> QueryResponse:
    """Read one statement and return its rows.

    One that calls a plug-in takes write access to ``subject`` and reads in
    its initiative, before any plug-in is called.
    """
    statement = query_service.resolve(
        payload.sql,
        tools=routed_tools(session),
        controls=query_controls.preview(payload.controls, current_user.timezone),
    )
    initiative_id = payload.initiative_id
    if any(isinstance(call, PluginCall) for call in statement.unread):
        if payload.subject is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=PluginDataMessages.PERMISSION_REQUIRED,
            )
        canvas = await widget_canvas.load_canvas(
            session, payload.subject, current_user, guild_context, access="write"
        )
        initiative_id = canvas.initiative_id
    result = await query_service.execute(
        await query_plugins.with_rows(session, statement, initiative_id=initiative_id),
        context=routed_context(session),
        initiative_id=initiative_id,
        zone=current_user.timezone,
    )
    return QueryResponse(
        columns=_described(result.columns),
        rows=[list(row) for row in result.rows],
        truncated=result.truncated,
        relations=list(result.relations),
    )


@router.get(
    "/widget-data/{reference}",
    response_model=DashboardDataResponse,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [InitiativeMessages.NOT_FOUND, KindMessages.NOT_FOUND],
            422: [QueryMessages.CONTROL_PICK_INVALID, QueryMessages.MISSING_RELATION],
            429: [QueryMessages.BUSY],
        }
    ),
)
async def load_widget_data(
    reference: str,
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: Annotated[GuildContext, Depends(get_guild_membership)],
    picks: Annotated[ControlPicks, Query()],
) -> DashboardDataResponse:
    """Answer every widget saved on one thing at once: a dashboard, or the
    document, wiki page, post or spreadsheet ``reference`` names
    (``file:12``).

    Answered as a dashboard's canvas is, from what the thing saves: never
    from anything the request says. An item's widgets read as the reader, in
    its initiative. A dashboard's controls read as *picks* set them, or as
    it starts.
    """
    canvas = await widget_canvas.load_canvas(
        session, reference, current_user, guild_context
    )
    return await widget_canvas.canvas_widget_data(session, canvas, picks)


@router.get(
    "/widget-summary/{reference}",
    response_model=DashboardWidgetData,
    responses=refuses({422: [DashboardMessages.BINDING_INVALID]}),
)
async def load_widget_summary(
    reference: str,
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: Annotated[GuildContext, Depends(get_guild_membership)],
    heading: str | None = None,
    occurrence: int = 1,
    sheet: str | None = None,
) -> DashboardWidgetData:
    """A summary of the thing ``reference`` names, as its reader may read
    it, and the sections there are to pick from: what a summary widget shows
    before it is saved anywhere. Its section is checked as a saved one is."""
    section = (
        {"heading": heading, "occurrence": occurrence}
        if heading is not None
        else {"sheet": sheet}
        if sheet is not None
        else None
    )
    return await summaries.answer(
        session,
        normalize_item_binding({"ref": reference, "section": section}),
        current_user,
    )


@router.post(
    "/query/build",
    response_model=QueryBuildResponse,
    responses=refuses(
        {
            404: [PluginDataMessages.ENDPOINT_NOT_FOUND],
            422: QUERY_CODES,
            503: [QueryMessages.INTERRUPTED],
            504: [QueryMessages.TIMED_OUT],
        }
    ),
)
async def build_query(
    payload: QueryBuildRequest,
    session: RLSSessionDep,
    guild_context: Annotated[GuildContext, Depends(get_guild_membership)],
) -> QueryBuildResponse:
    """Write the statement a builder described, and say what it would return.

    Two answers in one call because the builder needs both on every edit: the
    SQL to store, and the columns to offer its slot pickers. Describing costs a
    plan and no rows, so asking on each click is affordable.
    """
    spec = _spec(payload)
    sql = query_builder.build(spec, guild_context.tools)
    columns, statement = await query_plugins.described(
        session, sql, initiative_id=payload.initiative_id
    )
    return QueryBuildResponse(
        sql=sql,
        columns=_described(columns),
        names=query_builder.names(spec),
        relations=list(statement.relations),
        sheets=_sheets(statement),
        plugins=_plugins(statement),
    )


@router.post("/query/follow", response_model=QueryFollowResponse)
async def follow_control(
    payload: QueryFollowRequest,
    guild_context: Annotated[GuildContext, Depends(get_guild_membership)],
) -> QueryFollowResponse:
    """What each widget's statement could follow one of its dashboard's
    controls by and follows it by now, and each the author chose rewritten to
    follow it as chosen.

    Statements are read and written here, never run or saved: the dashboard
    is saved with what comes back as with any other edit, through the same
    checks.
    """
    tools = guild_context.tools
    unit = payload.unit.value
    answers: dict[str, QueryFollowAnswer] = {}
    for widget in payload.widgets:
        try:
            spec = sql = None
            if widget.spec is not None:
                following, spec = query_follow.follow_spec(
                    widget.spec,
                    payload.control,
                    tools,
                    rewrite=widget.rewrite,
                    column=widget.column,
                    unit=unit,
                )
                sql = query_builder.build(_spec(spec), tools) if spec else None
            elif widget.sql is not None:
                following, sql = query_follow.follow_sql(
                    widget.sql,
                    payload.control,
                    tools,
                    rewrite=widget.rewrite,
                    column=widget.column,
                    unit=unit,
                )
            else:
                following = query_follow.Following()
        except query_service.QueryError as refused:
            answers[widget.id] = QueryFollowAnswer(error=refused.code)
            continue
        answers[widget.id] = QueryFollowAnswer(
            candidates=[
                QueryFollowCandidate(
                    column=candidate.column,
                    dataset=candidate.dataset,
                    field=candidate.field,
                )
                for candidate in following.candidates
            ],
            column=following.column,
            suggested=following.suggested,
            sql=sql,
            spec=spec.model_dump(mode="json", exclude_none=True) if spec else None,
        )
    return QueryFollowResponse(widgets=answers)


def _node(node: QueryFilterNode) -> query_builder.Node:
    """One line of a filter, as the builder says it."""
    if isinstance(node, QueryFilterGroupSpec):
        return query_builder.Group(
            logic=node.logic,
            conditions=tuple(_node(entry) for entry in node.conditions),
        )
    return query_builder.Condition(
        field=node.field, op=node.op, value=node.value, negate=node.negate
    )


def _spec(payload: QueryBuildRequest) -> query_builder.QuerySpec:
    """The request as the builder's own vocabulary."""
    return query_builder.QuerySpec(
        dataset=payload.dataset,
        sheet=SheetCall(file=payload.sheet.file, range=payload.sheet.range)
        if payload.sheet
        else None,
        plugin=PluginCall(
            plugin=payload.plugin.plugin,
            endpoint=payload.plugin.endpoint,
            params=tuple(
                sorted(
                    (name, tuple(value) if isinstance(value, list) else value)
                    for name, value in payload.plugin.params.items()
                )
            ),
        )
        if payload.plugin
        else None,
        columns=tuple(
            query_builder.Column(
                field=column.field,
                aggregate=column.aggregate,
                bucket=column.bucket,
                alias=column.alias,
                running=column.running,
            )
            for column in payload.columns
        ),
        where=tuple(_node(node) for node in payload.where),
        group_by=tuple(payload.group_by),
        having=tuple(_node(node) for node in payload.having),
        order_by=query_builder.Sort(
            field=payload.order_by.field, descending=payload.order_by.descending
        )
        if payload.order_by
        else None,
        limit=payload.limit,
    )
