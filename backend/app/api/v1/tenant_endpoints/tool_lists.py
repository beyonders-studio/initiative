"""Tool lists and their sidebar counts — a list per tool, and one count for all.

``GET /`` was nine copies of the same hundred lines: scope the guild, honour
the tool's switch, apply sharing, narrow by the search box and the tag filter,
count, order, page, annotate, serialize. None of that depends on which tool it
is beyond the model, what to eager-load and how a row becomes a summary — so
the list is mounted per ``Tool`` out of :data:`TOOL_LISTS` rather than written
nine times over, and ``GET /tools/counts/by-initiative`` answers every tool's
sidebar badge from the same registry in one statement. The query itself is
:mod:`app.services.tenant.tool_listing`; the per-tool differences that survive
are the registry's fields, and each is commented where it sits.

**The list and the count use different scope clauses, deliberately.** A list
runs ``permissions.listing_scope_clause``: asked for one initiative by name it
adds nothing, because the content table's own policy has already settled who
may read the row, and a guild admin's authority reaches every initiative in
their community. A count runs ``permissions.granted_scope_clause``: a count is
guild-wide, so there is no single initiative to ask about, and what it answers
is what has been *granted* to the reader — the same rule their sidebar and the
community front page list initiatives by. A badge that counted an admin's whole
guild would not be a badge about them.

Each list keeps the path, method, tag, name, summary and parameters its tool
already had.

:data:`TOOL_LISTS` also carries each tool's **single-row** answer — its Read
model and its own re-read-and-serialize — because that is the same per-tool
fact in a different shape, and a second table of it would be one more thing to
keep in step. :mod:`app.api.v1.tenant_endpoints.tool_grants` reads it.
"""

# NOT ``from __future__ import annotations``: the list handlers are built per
# tool from a signature assembled at import time, and the parameter annotations
# have to be real objects for FastAPI to read them.

import inspect
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum
from functools import cache, partial
from typing import Annotated, Any, Literal, get_args

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, ValidationError, create_model
from sqlalchemy import and_, any_, false, func, literal, select, union_all
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    GuildContextDep,
    RLSSessionDep,
    get_current_active_user,
    plugin_scope,
)
from app.api.v1.tenant_endpoints import calendars as calendars_endpoints
from app.api.v1.tenant_endpoints import contacts as contacts_endpoints
from app.api.v1.tenant_endpoints import dashboards as dashboards_endpoints
from app.api.v1.tenant_endpoints import files as files_endpoints
from app.api.v1.tenant_endpoints import forms as forms_endpoints
from app.api.v1.tenant_endpoints import posts as posts_endpoints
from app.api.v1.tenant_endpoints import projects as projects_endpoints
from app.api.v1.tenant_endpoints import wikis as wikis_endpoints
from app.core.file_types import FileKind, FileType
from app.core.identity_boundary import PersonId, filter_people
from app.core.messages import QueryMessages
from app.core.plugin_scopes import PluginScopeAccess, scope_name, tool_resource
from app.core.tool_set import ToolRecord, ToolSet
from app.core.tools import Tool
from app.db.query import (
    apply_filters,
    build_filter_clause,
    build_paginated_response,
    iter_leaf_conditions,
    parse_conditions,
)
from app.models.platform.user import User
from app.models.tenant.calendar import Calendar
from app.models.tenant.collection import Collection, CollectionFile
from app.models.tenant.contact import Contact
from app.models.tenant.dashboard import Dashboard
from app.models.tenant.file import File
from app.models.tenant.form import Form
from app.models.tenant.personal_item import PersonalItem
from app.models.tenant.post import Post
from app.models.tenant.project import Project
from app.models.tenant.wiki import Wiki
from app.schemas.kinds import require_kind
from app.schemas.query import CONDITION_FORMS, FilterOp
from app.schemas.tenant.calendar import (
    CalendarListResponse,
    CalendarRead,
    CalendarSummary,
)
from app.schemas.tenant.collection import (
    CollectionFileListResponse,
    CollectionFileSummary,
)
from app.schemas.tenant.contact import (
    ContactListResponse,
    ContactOrganization,
    ContactRead,
    ContactSummary,
)
from app.schemas.tenant.dashboard import (
    DashboardListResponse,
    DashboardPreview,
    DashboardRead,
    DashboardSummary,
)
from app.schemas.tenant.file import (
    FileListResponse,
    FileRead,
)
from app.schemas.tenant.form import FormListResponse, FormRead, FormSummary
from app.schemas.tenant.initiative import (
    ToolCountsByInitiativeResponse,
    ToolCountsResponse,
)
from app.schemas.tenant.post import PostListResponse, PostRead
from app.schemas.tenant.project import ProjectListResponse, ProjectRead
from app.schemas.tenant.timeline import TimelineResponse
from app.schemas.tenant.tool import ToolSummaryBase, serialize_tool
from app.schemas.tenant.wiki import (
    WikiListResponse,
    WikiRead,
    WikiSummary,
)
from app.services import fields as fields_registry
from app.services.fields.spec import FieldContext, FieldSpec
from app.services.permissions import Action
from app.services.tenant import archive as archive_service
from app.services.tenant import calendars as calendars_service
from app.services.tenant import collections as collections_service
from app.services.tenant import comments as comments_service
from app.services.tenant import contacts as contacts_service
from app.services.tenant import dashboards as dashboards_service
from app.services.tenant import files as files_service
from app.services.tenant import forms as forms_service
from app.services.tenant import metadata as metadata_service
from app.services.tenant import posts as posts_service
from app.services.tenant import tags as tags_service
from app.services.tenant import timeline as timeline_service
from app.services.tenant import tool_listing
from app.services.tenant import wikis as wikis_service

router = APIRouter(route_class=ActorRoute)

CurrentUserDep = Annotated[User, Depends(get_current_active_user)]


# ---------------------------------------------------------------------------
# What a handler is handed
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ListRequest:
    """One list request: who is asking, where, and with which parameters.

    ``values`` holds every query parameter the tool declared, by name, so a
    per-tool hook reads the ones it asked for without the generic handler
    knowing they exist.
    """

    session: AsyncSession
    #: The person asking; ``None`` when an installed plug-in is.
    user: User | None
    guild_context: ActorContext
    values: dict[str, Any]

    @property
    def guild_id(self) -> int:
        return self.guild_context.guild_id

    @property
    def user_id(self) -> int | None:
        """The person asking, by id; ``None`` for an installed plug-in."""
        return self.guild_context.user_id


# ---------------------------------------------------------------------------
# Query parameters
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ListParam:
    """One query parameter of a tool's list, in the order it is published."""

    name: str
    annotation: Any
    default: Any


_SORT_DIR_DESCRIPTION = "asc (default) or desc."
_ROW_SEARCH_DESCRIPTION = (
    "Full-text match over the row — its name and its description. "
    "Reads the same index the search page does, so a list's filter "
    "box and a search agree about what matches."
)
_TOOL_SORT_DESCRIPTION = (
    "Order by one of: name, initiative, updated_at. Omit for this "
    "tool's own default order."
)


def _initiative_id(description: str | None = None) -> ListParam:
    return ListParam(
        "initiative_id", int | None, Query(default=None, description=description)
    )


def search_param(description: str | None = _ROW_SEARCH_DESCRIPTION) -> ListParam:
    return ListParam("search", str | None, Query(default=None, description=description))


def sort_by_param(
    description: str = _TOOL_SORT_DESCRIPTION, *, columns: bool = True
) -> ListParam:
    """A list's order. A tool's own list also takes every column its
    conditions take that orders (:func:`condition_fields`); ``columns=False``
    is for a list that orders by its named keys alone."""
    if columns:
        description = (
            f"{description} Also any column this list's conditions take that "
            "orders, such as a date."
        )
    return ListParam(
        "sort_by", str | None, Query(default=None, description=description)
    )


def sort_dir_param(description: str | None = _SORT_DIR_DESCRIPTION) -> ListParam:
    return ListParam(
        "sort_dir", str | None, Query(default=None, description=description)
    )


def _tag_ids(tool: Tool, description: str | None = None) -> ListParam:
    """Every tool is taggable, so every list narrows by tag — ANY-of, the way a
    shelf is narrowed by what somebody remembers about a row rather than by
    everything that is true of it."""
    if description is None:
        plural = tool.plural.replace("_", " ")
        description = f"Only {plural} carrying any of these tags."
    return ListParam(
        "tag_ids", list[int] | None, Query(default=None, description=description)
    )


def _property_filters() -> ListParam:
    """Every tool carries properties, so every list narrows by them — ALL-of,
    each a typed comparison against one property's value."""
    return ListParam(
        "property_filters",
        str | None,
        Query(
            default=None,
            description=(
                "JSON-encoded list of property-value filters, e.g. "
                '`[{"property_id": 12, "op": "eq", "value": "live"}]`. '
                f"Maximum {metadata_service.MAX_PROPERTY_FILTERS} "
                "conditions per request."
            ),
        ),
    )


def _conditions() -> ListParam:
    """Every tool's list narrows by its own columns too, the ones it returns
    (:func:`condition_fields`) — ALL-of, as the task list's conditions are."""
    return ListParam(
        "conditions",
        str | None,
        Query(
            default=None,
            description=(
                "JSON list of filter conditions on the columns this list "
                "returns, AND-ed together. Each object: "
                '{"field": "<column>", "op": "<operator>", "value": <val>}. '
                'An object with a "conditions" key is an AND/OR group: '
                '{"logic": "or", "conditions": [...]}. A column the list does '
                "not return, or an operator its type does not take, is refused. "
                f"{CONDITION_FORMS}"
            ),
        ),
    )


def _archived(described: bool = True) -> ListParam:
    return ListParam(
        "archived",
        bool | None,
        Query(
            default=None,
            description=archive_service.ARCHIVED_QUERY_DESCRIPTION
            if described
            else None,
        ),
    )


def _is_template(tool: Tool) -> ListParam:
    """The template filter of a tool that has templates."""
    plural = tool.plural.replace("_", " ")
    return ListParam(
        "is_template",
        bool | None,
        Query(
            default=None,
            description=(
                f"Only templates (true) or only {plural} that are not templates "
                "(false). Omit for both."
            ),
        ),
    )


def page_param() -> ListParam:
    return ListParam("page", int, Query(default=1, ge=1))


def page_size_param(
    default: int, *, ge: int, le: int, description: str | None = None
) -> ListParam:
    """A tool's page defaults, declared where they can be compared.

    They differ on purpose — a board of posts carries whole bodies and pages in
    fives, a dashboard list is a sidebar and fetches a hundred — and the
    clients depend on them, so they are stated per tool rather than averaged.
    """
    return ListParam(
        "page_size", int, Query(default=default, ge=ge, le=le, description=description)
    )


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------


#: List params that say where, in what order and in what shape a page is
#: served, or which rows the reader may change: the caller's, not filters.
_NOT_FILTERS = frozenset(
    {
        "initiative_id",
        "scope",
        "slim",
        "writable",
        "page",
        "page_size",
        "sort_by",
        "sort_dir",
    }
)


@cache
def list_filter_model(tool: Tool) -> type[BaseModel]:
    """What one tool's list can be narrowed by: its params, less the ones that
    place and order a page. Derived, so a filter the list gains is one every
    caller narrowing that list (its counts, its export) takes."""
    return create_model(
        f"{tool.value}_list_filters",
        __config__=ConfigDict(extra="forbid"),
        **{
            param.name: (param.annotation, param.default.default)
            for param in TOOL_LISTS[tool].params
            if param.name not in _NOT_FILTERS
        },
    )


def _list_item(tool: Tool) -> type[BaseModel]:
    """The model each row of one tool's list is served as."""
    (item,) = get_args(TOOL_LISTS[tool].response_model.model_fields["items"].annotation)
    return item


@cache
def condition_fields(tool: Tool) -> dict[str, FieldSpec]:
    """What one tool's list may be narrowed by in ``conditions``, and ordered
    by: the columns of the tool's dataset (``app.services.fields``) that its
    list returns, each with the operators its type takes and ordering where
    it orders. Derived, so a column the list starts returning is one its
    conditions take."""
    returned = _list_item(tool).model_fields
    return {
        spec.name: spec
        for spec in fields_registry.dataset(tool.plural).fields
        if spec.column is not None and spec.filterable and spec.name in returned
    }


def _list_filters(model: type[BaseModel], raw: str | None) -> dict[str, Any]:
    """The list filters a request sent as JSON, checked against the tool's
    list's ``model``; the ones it left out are not narrowing."""
    if not raw:
        return {}
    try:
        return model.model_validate_json(raw).model_dump(exclude_unset=True)
    except ValidationError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=QueryMessages.INVALID_CONDITIONS,
        )


#: Live rows and the archive: the views every tool has.
DEFAULT_VIEWS: Mapping[str, Mapping[str, Any]] = {
    "active": {},
    "archived": {"archived": True},
}

#: The views of a tool with templates: its live rows without them, the
#: templates on their own, and an archive holding both.
TEMPLATE_VIEWS: Mapping[str, Mapping[str, Any]] = {
    "active": {"is_template": False},
    "templates": {"is_template": True},
    "archived": {"archived": True},
}


@dataclass(frozen=True)
class ToolListSpec:
    """Everything about one tool's API surface that the shared routes do not know.

    For the list: the model and its initiative switch, what a page eager-loads,
    how a row becomes a summary, the order a request that names none falls back
    to, the parameters the route publishes, and the page defaults (in
    ``params``). For the single row a write answers with: the Read model and
    the tool's own re-read-and-serialize (``read_model`` / ``read_row``), which
    the shared sharing route reads.
    """

    tool: Tool
    model: Any
    response_model: Any
    #: (req) -> eager loads for the page query
    loader_options: Callable[[ListRequest], list]
    #: (req) -> ORDER BY when the request asks for no sort
    default_order: Callable[[ListRequest], list]
    #: async (spec, req, rows) -> the response's ``items``
    serialize: Callable[..., Awaitable[list]]
    params: tuple[ListParam, ...]
    #: The tool's detail Read model — the single row a write answers with.
    read_model: Any
    #: async (session, row_id, user, guild_context) -> ``read_model``. The
    #: tool's own re-read-and-serialize, which the shared sharing route
    #: (``tool_grants.py``) answers with.
    read_row: Callable[..., Awaitable[Any]]
    #: What the sharing route's published description adds for this tool.
    grants_note: str | None = None
    #: async (spec, req) -> the whole WHERE. Defaults to the shared set.
    conditions: Callable[..., Awaitable[list]] | None = None
    #: Send a reader whose page has fallen off the end back to the first one.
    clamp_page: bool = False
    #: Sort fields this tool offers beyond the shared three and the columns
    #: its conditions take.
    extra_sort_fields: dict[str, Any] | None = None
    #: (req) -> statement transform applied before ORDER BY reads it.
    refine: Callable[[ListRequest], Callable[[Any], Any]] | None = None
    #: The views the tool's page shows one at a time, each as the list
    #: parameters that select it. Every count is a count of one of these lists.
    views: Mapping[str, Mapping[str, Any]] = field(
        default_factory=lambda: dict(DEFAULT_VIEWS)
    )
    list_doc: str | None = None
    #: Whether an installed plug-in may list this tool, under its read scope.
    serves_plugins: bool = True


# ---------------------------------------------------------------------------
# Shared hook bodies
# ---------------------------------------------------------------------------


async def _default_conditions(spec: ToolListSpec, req: ListRequest) -> list:
    """The WHERE every tool list shares, plus the archive answer."""
    values = req.values
    return [
        *tool_listing.base_conditions(
            spec.tool,
            spec.model,
            req.user_id,
            context=req.guild_context,
            initiative_id=values.get("initiative_id"),
            search=values.get("search"),
            tag_ids=values.get("tag_ids"),
        ),
        archive_service.archive_filter_clause(spec.model, values.get("archived")),
    ]


async def _condition_clauses(spec: ToolListSpec, req: ListRequest) -> list:
    """The WHERE a list's ``conditions`` add, parsed and applied as the task
    list's are, on :func:`condition_fields`, with its linked and named_in
    conditions read through the field registry, and the custom fields theirs
    name loaded as the task list loads its own. A field the list does not
    take, or an operator its type does not, is a 400. An installed plug-in
    names a person by its own reference, as it does in every field typed as
    one."""
    raw = req.values.get("conditions")
    if not raw:
        return []
    fields = condition_fields(spec.tool)
    ops = {name: field.ops for name, field in fields.items()}
    try:
        parsed = parse_conditions(raw)
        for leaf in iter_leaf_conditions(parsed):
            if leaf.op not in ops.get(leaf.field, ()):
                raise ValueError(f"the list does not take {leaf.field} {leaf.op}")
        property_ids, plugin_field_ids = metadata_service.condition_values(parsed)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=QueryMessages.INVALID_CONDITIONS,
        )
    if req.user is None:
        served = _list_item(spec.tool).model_fields
        for leaf in iter_leaf_conditions(parsed):
            annotation = served[leaf.field].annotation
            if leaf.op is not FilterOp.is_null and PersonId in (
                annotation,
                *get_args(annotation),
            ):
                leaf.value = filter_people(leaf.value)
    ctx = FieldContext(
        guild_id=req.guild_id,
        user_id=req.user_id,
        property_definitions=await metadata_service.load_definitions_by_ids(
            req.session, property_ids
        ),
        plugin_fields=await metadata_service.filter_fields(
            req.session, plugin_field_ids
        ),
        tools=req.guild_context.tools,
    )
    if req.user is None:
        fields_registry.read_joined_people(parsed, ctx.property_definitions, ctx.tools)
    # The list's WHERE is a list of clauses, so the filters are read back off
    # the statement they narrow.
    narrowed = apply_filters(
        select(spec.model.id),
        spec.model,
        parsed,
        allowed_fields={
            name: _matching(field.column) for name, field in fields.items()
        },
        allowed_ops=ops,
        joins=fields_registry.joins(spec.tool.plural, ctx),
    ).whereclause
    return [] if narrowed is None else [narrowed]


def _matching(column: Any) -> Callable[[FilterOp, Any], Any]:
    """One column's clause for a condition: an empty ``in_`` matches no row."""

    def clause(op: FilterOp, value: Any) -> Any:
        if op is FilterOp.in_ and not value:
            return false()
        return build_filter_clause(column, op, value)

    return clause


async def list_conditions(spec: ToolListSpec, req: ListRequest) -> list:
    """The WHERE one tool's list answers ``req`` with — what an export of the
    tool narrows by, too. Every tool carries properties and its own columns,
    so every list narrows by them the same way."""
    return [
        *await (spec.conditions or _default_conditions)(spec, req),
        *await metadata_service.property_filter_clauses(
            req.session,
            spec.tool.value,
            req.values.get("property_filters"),
        ),
        *await _condition_clauses(spec, req),
    ]


#: (session, guild_id, rows) -> each row's card preview, keyed by row id.
PreviewLoader = Callable[[AsyncSession, int, list], Awaitable[Mapping[int, Any]]]


def _summaries(
    schema: type[ToolSummaryBase], preview: PreviewLoader | None = None
) -> Callable[..., Awaitable[list]]:
    """The ordinary page: tag the rows, count their comments where the summary
    reports them, then turn each into its summary. A tool whose card previews
    what is inside it reads every row's preview for the page at once, and only
    when the list was asked for them."""

    async def serialize(spec: ToolListSpec, req: ListRequest, rows: list) -> list:
        await tags_service.annotate_tags(req.session, rows)
        await metadata_service.annotate_properties(req.session, rows)
        if "comment_count" in schema.model_fields:
            await comments_service.annotate_comment_counts(
                req.session, rows, kind=spec.tool.value
            )
        items = [
            serialize_tool(schema, row, context=req.guild_context, user_id=req.user_id)
            for row in rows
        ]
        if preview is not None and req.values.get("include_preview"):
            previews = await preview(req.session, req.guild_id, rows)
            for item in items:
                item.preview = previews.get(item.id)
        return items

    return serialize


def _include_preview() -> ListParam:
    return ListParam(
        "include_preview",
        bool,
        Query(
            default=False,
            description=(
                "Also send what each row's card shows of what is inside it, read "
                "for the whole page at once."
            ),
        ),
    )


async def _dashboard_previews(
    session: AsyncSession, guild_id: int, rows: list
) -> dict[int, DashboardPreview]:
    """Each dashboard's canvas. The card draws its widgets from sample data, so
    nothing here runs a query."""
    return {
        dashboard.id: DashboardPreview(
            definition=dashboard.definition, config=dashboard.config
        )
        for dashboard in rows
    }


def _loads(loader: Callable[[], list]) -> Callable[[ListRequest], list]:
    """A tool whose eager loads do not depend on the request."""
    return lambda _req: loader()


def _order(*columns: Any) -> Callable[[ListRequest], list]:
    """A tool whose fallback order is fixed."""
    return lambda _req: list(columns)


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


async def _project_conditions(spec: ToolListSpec, req: ListRequest) -> list:
    values = req.values
    conditions = projects_endpoints.visible_project_conditions(
        req.user_id,
        context=req.guild_context,
        archived=values.get("archived"),
        is_template=values.get("is_template"),
        search=values.get("search"),
        tag_ids=values.get("tag_ids"),
        initiative_id=values.get("initiative_id"),
    )
    if values.get("writable"):
        conditions.append(Action.edit.value == any_(Project.actions))
    return conditions


def _reader_refine(
    tool: Tool, model: Any
) -> Callable[[ListRequest], Callable[[Any], Any]]:
    """Join each reader's own manual positions in ``tool``'s list, which its
    default order reads (:func:`_reader_order`).

    An installed plug-in keeps no positions of its own, so its list is left as
    it is and ordered by the tool's own order alone."""

    def refine(req: ListRequest) -> Callable[[Any], Any]:
        if req.user_id is None:
            return lambda statement: statement
        return lambda statement: statement.outerjoin(
            PersonalItem,
            and_(
                col(PersonalItem.entity_type) == tool.value,
                col(PersonalItem.entity_id) == model.id,
                col(PersonalItem.user_id) == req.user_id,
            ),
        )

    return refine


def _reader_order(*columns: Any) -> Callable[[ListRequest], list]:
    """The reader's own manual order, where they dragged one, then the tool's
    own; the tool's own alone for a plug-in."""

    def order(req: ListRequest) -> list:
        if req.user_id is None:
            return list(columns)
        return [col(PersonalItem.sort_order).asc().nulls_last(), *columns]

    return order


#: The tools whose list reads the reader's own order. A notice's feed keeps
#: its own, newest first with what is pinned to its top.
READER_ORDERED: frozenset[Tool] = frozenset(
    {
        Tool.project,
        Tool.file,
        Tool.calendar,
        Tool.dashboard,
        Tool.wiki,
        Tool.contact,
        Tool.form,
    }
)


async def reader_order(
    session: AsyncSession,
    guild_context: ActorContext,
    tool: Tool,
    ids: Sequence[int] | None = None,
) -> list[int]:
    """The reader's order of ``tool``'s live rows, as its list shows them with
    no sort asked for: of ``ids``, or of every row on the list. What the
    reader cannot see is left out."""
    spec = TOOL_LISTS[tool]
    request = ListRequest(
        session=session,
        user=None,
        guild_context=guild_context,
        values=dict(spec.views.get("active", {})),
    )
    statement = select(spec.model.id).where(*await list_conditions(spec, request))
    if ids is not None:
        statement = statement.where(col(spec.model.id).in_(list(ids)))
    if spec.refine is not None:
        statement = spec.refine(request)(statement)
    statement = statement.order_by(*spec.default_order(request))
    return list((await session.exec(statement)).scalars().all())


async def _serialize_projects(spec: ToolListSpec, req: ListRequest, rows: list) -> list:
    return await projects_endpoints.serialize_project_page(
        req.session, req.user_id, rows, slim=bool(req.values.get("slim"))
    )


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


async def _file_conditions(spec: ToolListSpec, req: ListRequest) -> list:
    values = req.values
    conditions = files_endpoints.visible_file_conditions(
        req.guild_context,
        req.user_id,
        initiative_id=values.get("initiative_id"),
        search=values.get("search"),
        tag_ids=values.get("tag_ids"),
        untagged=values.get("untagged"),
        is_template=values.get("is_template"),
        file_type=values.get("file_type"),
        kind=values.get("kind"),
        collection_id=values.get("collection_id"),
    )
    conditions.append(
        archive_service.archive_filter_clause(File, values.get("archived"))
    )
    return conditions


async def _serialize_files(spec: ToolListSpec, req: ListRequest, rows: list) -> list:
    return await files_endpoints.serialize_file_page(req.session, req.user_id, rows)


_COLLECTION_FILTER = ListParam(
    "collection_id",
    int | None,
    Query(default=None, description="Filter to the files in one collection"),
)


# ---------------------------------------------------------------------------
# Calendars and contacts, which may belong to the whole community
# ---------------------------------------------------------------------------


async def _community_conditions(spec: ToolListSpec, req: ListRequest) -> list:
    """The shared set, and ``scope=community``: the rows that belong to the
    whole community. That is the opposite of the unfiltered list, which is
    everything in scope, so it is asked for by name rather than inferred from
    an absent ``initiative_id``."""
    conditions = await _default_conditions(spec, req)
    if req.values.get("scope") == "community":
        conditions.append(spec.model.initiative_id.is_(None))
    return conditions


_COMMUNITY_SCOPE = ListParam("scope", Literal["community"] | None, Query(default=None))


async def _contact_conditions(spec: ToolListSpec, req: ListRequest) -> list:
    """The community scope, and people or organizations."""
    conditions = await _community_conditions(spec, req)
    if req.values.get("is_organization") is not None:
        conditions.append(Contact.is_organization.is_(req.values["is_organization"]))
    return conditions


# ---------------------------------------------------------------------------
# Posts
# ---------------------------------------------------------------------------


async def _post_conditions(spec: ToolListSpec, req: ListRequest) -> list:
    values = req.values
    conditions = posts_endpoints.board_conditions(
        req.user_id,
        context=req.guild_context,
        initiative_id=values.get("initiative_id"),
        search=values.get("search"),
        tag_ids=values.get("tag_ids"),
        unread=bool(values.get("unread")),
        archived=values.get("archived"),
    )
    if values.get("until") is not None:
        conditions.append(posts_service.anchored_clause(values["until"]))
    return conditions


def _post_order(req: ListRequest) -> list:
    return posts_service.board_order(anchored=req.values.get("until") is not None)


_contact_summaries = _summaries(ContactSummary)


async def _serialize_contacts(spec: ToolListSpec, req: ListRequest, rows: list) -> list:
    """The ordinary page, with each person's organization read for the page
    at once."""
    items = await _contact_summaries(spec, req, rows)
    organizations = await contacts_service.organizations_of(
        req.session, (item.id for item in items if not item.is_organization)
    )
    for item in items:
        if (found := organizations.get(item.id)) is not None:
            org_id, name, initiative_id = found
            item.organization = ContactOrganization(
                id=org_id, name=name, initiative_id=initiative_id
            )
    return items


_form_summaries = _summaries(FormSummary)


async def _serialize_forms(spec: ToolListSpec, req: ListRequest, rows: list) -> list:
    """The ordinary page, with what each reader sees of each form beside its
    row read for the page at once."""
    items = await _form_summaries(spec, req, rows)
    fields = await forms_service.reader_fields(req.session, rows, req.user_id)
    return [item.model_copy(update=fields.get(item.id, {})) for item in items]


async def _serialize_posts(spec: ToolListSpec, req: ListRequest, rows: list) -> list:
    # One grouped query each for the page, so a board of twenty asks a handful
    # of times rather than forty.
    # An installed plug-in's page carries no reactions, read state or ballots.
    await posts_endpoints.annotate_post_rows(req.session, rows, user_id=req.user_id)
    return [
        serialize_tool(PostRead, post, context=req.guild_context, user_id=req.user_id)
        for post in rows
    ]


# ---------------------------------------------------------------------------
# One row per tool
# ---------------------------------------------------------------------------


TOOL_LISTS: dict[Tool, ToolListSpec] = {
    Tool.project: ToolListSpec(
        tool=Tool.project,
        read_model=ProjectRead,
        read_row=projects_endpoints.read_after_write,
        model=Project,
        response_model=ProjectListResponse,
        loader_options=lambda req: projects_endpoints.project_load_options(
            slim=bool(req.values.get("slim"))
        ),
        # No sort asked for keeps the per-user manual order the projects page
        # drags into place; a sort replaces it for this request only.
        default_order=_reader_order(Project.id.asc()),
        serialize=_serialize_projects,
        conditions=_project_conditions,
        refine=_reader_refine(Tool.project, Project),
        clamp_page=True,
        views=TEMPLATE_VIEWS,
        params=(
            _archived(),
            _is_template(Tool.project),
            search_param(),
            _initiative_id(
                "Only projects in this initiative. Omit for every initiative "
                "the caller can see."
            ),
            ListParam(
                "slim",
                bool,
                Query(
                    default=False,
                    description=(
                        "Return a lightweight projection (id, name, icon, "
                        "initiative_id, can) without files, "
                        "grants, tags, or the nested initiative. For project "
                        "pickers and other list-only callers."
                    ),
                ),
            ),
            ListParam(
                "writable",
                bool,
                Query(
                    default=False,
                    description=(
                        "Only projects the caller may edit — the pickers that "
                        "move work into a project."
                    ),
                ),
            ),
            sort_by_param(
                "Order by one of: name, initiative, updated_at. Omit to keep "
                "the reader's own manual order."
            ),
            sort_dir_param(),
            _tag_ids(Tool.project),
            _property_filters(),
            _conditions(),
            page_param(),
            page_size_param(0, ge=0, le=100),
        ),
    ),
    Tool.file: ToolListSpec(
        tool=Tool.file,
        read_model=FileRead,
        read_row=files_endpoints.read_after_write,
        model=File,
        response_model=FileListResponse,
        loader_options=_loads(files_service.list_loader_options),
        default_order=_reader_order(File.updated_at.desc(), File.id.desc()),
        refine=_reader_refine(Tool.file, File),
        serialize=_serialize_files,
        conditions=_file_conditions,
        views=TEMPLATE_VIEWS,
        params=(
            _initiative_id(),
            search_param(description=None),
            _tag_ids(Tool.file, description="Filter by tag IDs"),
            _property_filters(),
            _conditions(),
            ListParam(
                "untagged",
                bool | None,
                Query(default=None, description="Filter to files with no tags"),
            ),
            _is_template(Tool.file),
            ListParam(
                "file_type",
                FileType | None,
                Query(default=None, description="Filter by file type"),
            ),
            ListParam(
                "kind",
                FileKind | None,
                Query(default=None, description="Filter by kind of file"),
            ),
            _COLLECTION_FILTER,
            page_param(),
            page_size_param(20, ge=0, le=100),
            sort_by_param("Order by one of: name, initiative, updated_at, created_at."),
            sort_dir_param(),
            _archived(),
        ),
        list_doc=(
            "List files in the active guild visible to the current user.\n"
            "\n"
            "DAC: Files shared with the reader directly or through "
            "their initiative role.\n"
            "\n"
            "Pagination: page_size=0 serves the full set in server-bounded "
            "windows —\n"
            "walk page=1,2,... until has_next is false.\n"
            "\n"
            'Cross-guild "my files" lives under /me/files (see '
            "list_my_files)."
        ),
    ),
    Tool.calendar: ToolListSpec(
        tool=Tool.calendar,
        read_model=CalendarRead,
        read_row=calendars_endpoints.read_after_write,
        model=Calendar,
        response_model=CalendarListResponse,
        loader_options=_loads(calendars_service.calendar_loader_options),
        default_order=_reader_order(Calendar.name.asc(), Calendar.id.asc()),
        refine=_reader_refine(Tool.calendar, Calendar),
        serialize=_summaries(CalendarSummary),
        conditions=_community_conditions,
        params=(
            _initiative_id(),
            _COMMUNITY_SCOPE,
            search_param(),
            sort_by_param(),
            sort_dir_param(),
            _tag_ids(Tool.calendar),
            _property_filters(),
            _conditions(),
            _archived(),
            page_param(),
            page_size_param(100, ge=1, le=200),
        ),
        list_doc=(
            "List calendars visible to the current user (guild admins see "
            "all).\n"
            "\n"
            "``scope=community`` narrows to the guild's own calendars — the ones the "
            "calendar\n"
            "plug-in holds, belonging to no initiative. That is the opposite of the\n"
            "unfiltered list, which is everything in scope, so it is asked for by "
            "name\n"
            "rather than inferred from an absent ``initiative_id``."
        ),
    ),
    Tool.dashboard: ToolListSpec(
        tool=Tool.dashboard,
        # Not among what an installed plug-in reads today.
        serves_plugins=False,
        read_model=DashboardRead,
        read_row=dashboards_endpoints.read_after_write,
        grants_note=(
            "This shares the canvas, not its data: each widget still resolves against\n"
            "the viewer's own access to the sources it binds."
        ),
        model=Dashboard,
        response_model=DashboardListResponse,
        loader_options=_loads(dashboards_service.dashboard_loader_options),
        default_order=_reader_order(Dashboard.name.asc(), Dashboard.id.asc()),
        refine=_reader_refine(Tool.dashboard, Dashboard),
        serialize=_summaries(DashboardSummary, preview=_dashboard_previews),
        conditions=_community_conditions,
        params=(
            _initiative_id(),
            _COMMUNITY_SCOPE,
            search_param(),
            sort_by_param(),
            sort_dir_param(),
            _tag_ids(Tool.dashboard),
            _property_filters(),
            _conditions(),
            _archived(),
            _include_preview(),
            page_param(),
            page_size_param(100, ge=1, le=200),
        ),
        list_doc=(
            "List dashboards visible to the current user (guild admins see "
            "all).\n"
            "\n"
            "``scope=community`` narrows to the community's own dashboards, the "
            "ones the\n"
            "dashboards plug-in holds, belonging to no initiative."
        ),
    ),
    Tool.post: ToolListSpec(
        tool=Tool.post,
        read_model=PostRead,
        read_row=posts_endpoints.read_after_write,
        model=Post,
        response_model=PostListResponse,
        loader_options=_loads(posts_service.list_loader_options),
        default_order=_post_order,
        serialize=_serialize_posts,
        conditions=_post_conditions,
        params=(
            _initiative_id(),
            search_param(
                "Full-text match over the notice — its headline and its body. "
                "Reads the same index the search page does, so the board's "
                "filter and a search agree about what matches."
            ),
            sort_by_param(
                "Order by one of: name, initiative, updated_at. Omit for the "
                "board order — live pins first, then newest first."
            ),
            sort_dir_param(),
            _tag_ids(Tool.post),
            _property_filters(),
            _conditions(),
            _archived(),
            ListParam(
                "unread",
                bool,
                Query(
                    default=False,
                    description="Only notices this reader has not read yet.",
                ),
            ),
            ListParam(
                "until",
                datetime | None,
                Query(
                    default=None,
                    description=(
                        "Start the board at this instant and go back — "
                        "inclusive, and measured by the same date the feed is "
                        "ordered by. This is how a timeline jumps to a month "
                        "without paging through everything since. An anchored "
                        "board is strictly chronological: the pinned band steps "
                        "aside, because a pin says what matters now rather than "
                        "what mattered then."
                    ),
                ),
            ),
            page_param(),
            page_size_param(
                posts_endpoints.BOARD_PAGE_SIZE,
                ge=1,
                le=posts_endpoints.MAX_BOARD_PAGE_SIZE,
                description=(
                    "Posts per page. Small by default: a board renders each "
                    "post's body, so a page is that many editors to mount."
                ),
            ),
        ),
        list_doc=(
            "List posts visible to the current user (guild admins see all).\n"
            "\n"
            "Returns whole posts — a board shows notices, not headlines — which "
            "is why\n"
            "it pages in fives. A scheduled notice is here only for the people "
            "who\n"
            "could edit it; for everyone else the board starts when it goes up."
        ),
    ),
    Tool.wiki: ToolListSpec(
        tool=Tool.wiki,
        read_model=WikiRead,
        read_row=wikis_endpoints.read_after_write,
        model=Wiki,
        response_model=WikiListResponse,
        loader_options=_loads(wikis_service.list_loader_options),
        default_order=_reader_order(Wiki.updated_at.desc(), Wiki.id.desc()),
        refine=_reader_refine(Tool.wiki, Wiki),
        serialize=_summaries(WikiSummary),
        params=(
            _initiative_id(),
            search_param(
                "Full-text match over the wiki's name and description, through "
                "the same index the search page reads."
            ),
            sort_by_param(
                "Order by one of: name, initiative, updated_at. Omit for newest first."
            ),
            sort_dir_param(),
            _tag_ids(Tool.wiki),
            _property_filters(),
            _conditions(),
            _archived(),
            page_param(),
            page_size_param(100, ge=0, le=500),
        ),
        list_doc="List wikis visible to the current user (guild admins see all).",
    ),
    Tool.contact: ToolListSpec(
        tool=Tool.contact,
        read_model=ContactRead,
        read_row=contacts_endpoints.read_after_write,
        model=Contact,
        response_model=ContactListResponse,
        loader_options=_loads(contacts_service.list_loader_options),
        default_order=_reader_order(Contact.name.asc(), Contact.id.asc()),
        refine=_reader_refine(Tool.contact, Contact),
        serialize=_serialize_contacts,
        conditions=_contact_conditions,
        params=(
            _initiative_id(),
            _COMMUNITY_SCOPE,
            search_param(
                "Full-text match over the contact's name, through the same "
                "index the search page reads."
            ),
            sort_by_param(
                "Order by one of: name, initiative, updated_at. Omit for by name."
            ),
            sort_dir_param(),
            _tag_ids(Tool.contact),
            _property_filters(),
            _conditions(),
            _archived(),
            ListParam(
                "is_organization",
                bool | None,
                Query(
                    default=None,
                    description="Only organizations (true) or only people (false).",
                ),
            ),
            page_param(),
            page_size_param(100, ge=0, le=500),
        ),
        list_doc=(
            "List contacts visible to the current user (guild admins see all).\n"
            "\n"
            "``scope=community`` narrows to the community's own contacts, the "
            "ones the\n"
            "community contacts plug-in holds, belonging to no initiative."
        ),
    ),
    Tool.form: ToolListSpec(
        tool=Tool.form,
        read_model=FormRead,
        read_row=forms_endpoints.read_after_write,
        model=Form,
        response_model=FormListResponse,
        loader_options=_loads(forms_service.list_loader_options),
        default_order=_reader_order(Form.name.asc(), Form.id.asc()),
        refine=_reader_refine(Tool.form, Form),
        serialize=_serialize_forms,
        conditions=_community_conditions,
        params=(
            _initiative_id(),
            _COMMUNITY_SCOPE,
            search_param(
                "Full-text match over the form's name and introduction, through "
                "the same index the search page reads."
            ),
            sort_by_param(
                "Order by one of: name, initiative, updated_at. Omit for by name."
            ),
            sort_dir_param(),
            _tag_ids(Tool.form),
            _property_filters(),
            _conditions(),
            _archived(),
            page_param(),
            page_size_param(100, ge=0, le=500),
        ),
        list_doc=(
            "List forms visible to the current user (guild admins see all).\n"
            "\n"
            "``scope=community`` narrows to the community's own forms, the ones "
            "the\n"
            "community forms plug-in holds, belonging to no initiative."
        ),
    ),
}


# ---------------------------------------------------------------------------
# What the counts read: every tool of the community
# ---------------------------------------------------------------------------


#: What an installed tool's list may be narrowed by beside its views: the
#: search box, as every tool's list is.
_INSTALLED_FILTERS = create_model(
    "installed_list_filters",
    __config__=ConfigDict(extra="forbid"),
    search=(str | None, None),
)


async def _installed_conditions(tool: ToolRecord, req: ListRequest) -> list:
    """The WHERE an installed tool's list answers ``req`` with: every tool's
    shared set over its own table, its live rows, and the archive answer."""
    table = tool.table.c
    values = req.values
    return [
        *tool_listing.base_conditions(
            tool,
            table,
            req.user_id,
            context=req.guild_context,
            initiative_id=values.get("initiative_id"),
            search=values.get("search"),
        ),
        table.deleted_at.is_(None),
        archive_service.archive_filter_clause(table, values.get("archived")),
    ]


@dataclass(frozen=True)
class CountedList:
    """One tool's list as a count reads it: a built-in tool's registry
    entry, or an installed tool's own table under the views every tool has."""

    kind: str
    #: Its model, or an installed tool's columns.
    model: Any
    views: Mapping[str, Mapping[str, Any]]
    #: (req) -> the WHERE its list answers ``req`` with.
    conditions: Callable[[ListRequest], Awaitable[list]]
    #: What its list may be narrowed by.
    filters: type[BaseModel]


def counted_lists(tools: ToolSet) -> dict[str, CountedList]:
    """Every tool of the community with ``tools``, by kind: the built-in
    ones, then each installed tool."""
    return {
        **{
            tool.value: CountedList(
                tool.value,
                spec.model,
                spec.views,
                partial(list_conditions, spec),
                list_filter_model(tool),
            )
            for tool, spec in TOOL_LISTS.items()
        },
        **{
            tool.kind: CountedList(
                tool.kind,
                tool.table.c,
                DEFAULT_VIEWS,
                partial(_installed_conditions, tool),
                _INSTALLED_FILTERS,
            )
            for tool in tools.installed
        },
    }


# ---------------------------------------------------------------------------
# Mounting
# ---------------------------------------------------------------------------


def _tags(spec: ToolListSpec) -> list[str | Enum]:
    return [spec.tool.plural]


_CONTEXT_PARAMS: tuple[tuple[str, Any], ...] = (
    ("session", RLSSessionDep),
    ("current_user", CurrentUserDep),
    ("guild_context", GuildContextDep),
)


def _actor_params(tool: Tool) -> tuple[tuple[str, Any], ...]:
    """The same three, for a list an installed plug-in may call under the tool's
    read scope: a person arrives exactly as above, and an install through its
    token."""
    scope = scope_name(tool_resource(tool), PluginScopeAccess.read)
    return (
        ("session", ActorSessionDep),
        ("current_user", ActorUserDep),
        ("guild_context", Annotated[ActorContext, Depends(plugin_scope(scope))]),
    )


def _signature(
    params: tuple[ListParam, ...],
    context_params: tuple[tuple[str, Any], ...] = _CONTEXT_PARAMS,
) -> inspect.Signature:
    """The signature FastAPI reads off a tool's list handler.

    Keyword-only throughout, so the registry's declared order is what the
    published parameter list follows: the dependencies contribute the path and
    cookie params, which OpenAPI groups separately, and the tool's own query
    parameters keep the order its route has always published them in.
    """
    declared = [
        inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, annotation=annotation)
        for name, annotation in context_params
    ]
    declared += [
        inspect.Parameter(
            param.name,
            inspect.Parameter.KEYWORD_ONLY,
            annotation=param.annotation,
            default=param.default,
        )
        for param in params
    ]
    return inspect.Signature(declared)


async def _list(spec: ToolListSpec, request: ListRequest) -> Any:
    """One page of a tool's list, as its ``GET /`` answers it."""
    values = request.values
    conditions = await list_conditions(spec, request)
    rows, total_count, page = await tool_listing.list_tool_rows(
        request.session,
        spec.model,
        conditions=conditions,
        loader_options=spec.loader_options(request),
        sort_by=values.get("sort_by"),
        sort_dir=values.get("sort_dir"),
        default_order=spec.default_order(request),
        page=values["page"],
        page_size=values["page_size"],
        extra_sort_fields={
            **{
                name: field.column
                for name, field in condition_fields(spec.tool).items()
                if field.sortable
            },
            **(spec.extra_sort_fields or {}),
        },
        refine=spec.refine(request) if spec.refine else None,
        clamp=spec.clamp_page,
    )
    items = await spec.serialize(spec, request, rows)
    page_size = values["page_size"]
    return spec.response_model(
        **build_paginated_response(items, total_count, page, page_size)
    )


def _mount_list(spec: ToolListSpec) -> None:
    """Mount ``GET /`` for one tool."""

    async def list_rows(session, current_user, guild_context, **values):
        return await _list(
            spec, ListRequest(session, current_user, guild_context, values)
        )

    list_rows.__signature__ = _signature(
        spec.params,
        _actor_params(spec.tool) if spec.serves_plugins else _CONTEXT_PARAMS,
    )
    router.add_api_route(
        f"/{spec.tool.route_segment}/",
        list_rows,
        methods=["GET"],
        response_model=spec.response_model,
        name=f"list_{spec.tool.plural}",
        description=spec.list_doc,
        tags=_tags(spec),
    )


async def view_conditions(
    spec: ToolListSpec,
    session: AsyncSession,
    current_user: User,
    guild_context: ActorContext,
    **values: Any,
) -> list:
    """The WHERE the tool's own list answers ``values`` with."""
    return await list_conditions(
        spec, ListRequest(session, current_user, guild_context, values)
    )


@router.get(
    "/tools/counts/by-initiative",
    response_model=ToolCountsByInitiativeResponse,
    tags=["tools"],
)
async def get_tool_counts_by_initiative(
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
) -> ToolCountsByInitiativeResponse:
    """Every tool's live rows, grouped by initiative: the built-in tools' and
    each installed tool plug-in's, by kind.

    What the sidebar and the initiative directory badge: each tool's ``active``
    view, counted by the same conditions as its list, in one statement for
    every tool rather than a request per tool. Rows belonging to the guild
    rather than an initiative fall outside every group.
    """
    lists = counted_lists(guild_context.tools)
    selects = [
        select(literal(kind), counted.model.initiative_id, func.count())
        .where(
            *await counted.conditions(
                ListRequest(
                    session, current_user, guild_context, dict(counted.views["active"])
                )
            )
        )
        .group_by(counted.model.initiative_id)
        for kind, counted in lists.items()
    ]
    counts: dict[str, dict[int, int]] = {kind: {} for kind in lists}
    for kind, initiative_id, count in (await session.exec(union_all(*selects))).all():
        if initiative_id is not None:
            counts[kind][initiative_id] = count
    return ToolCountsByInitiativeResponse(counts=counts)


@router.get("/tools/{tool}/counts", response_model=ToolCountsResponse, tags=["tools"])
async def get_tool_counts(
    tool: str,
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
    initiative_id: int | None = Query(default=None),
    view: str = Query(
        default="active",
        description="The view the tag counts are for: active, archived, or "
        "templates for a tool that has them",
    ),
    filters: str | None = Query(
        default=None,
        description="JSON object of the tool's own list filters, as its list "
        'route takes them (``{"search": "notes", "kind": "document"}``), '
        "that the tag counts are for",
    ),
    include_tags: bool = Query(
        default=False, description="Also count the tag tree beside ``view``"
    ),
) -> ToolCountsResponse:
    """How many rows sit in each of one tool's views, and, when asked, the tag
    tree beside the one being shown.

    Every figure is a count of the tool's own list. ``views`` counts each view
    in the initiative (or the guild) whatever the page's filters, so a toggle
    says how much sits behind each view before it is opened. The tag counts
    are for ``view`` after ``search`` and the tool's own filters, so the tree
    and the list beside it agree; tags are not a filter here, because the tree
    shows every one. A page with no tree leaves ``include_tags`` off and its
    request runs the view counts alone. ``tool`` is a built-in tool or an
    installed tool plug-in's kind.
    """
    spec = counted_lists(guild_context.tools)[
        require_kind(guild_context.tools, tool, Tool, items=False)
    ]
    if view not in spec.views:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=QueryMessages.UNKNOWN_VIEW,
        )
    scope = {"initiative_id": initiative_id}
    # Checked whether or not the tag counts are asked for. The tree shows
    # every tag, so tags are what it counts, not what it narrows by; and what
    # the views select by (the archive, templates) is the view's to say.
    set_aside = {
        "tag_ids",
        "untagged",
        *(key for v in spec.views.values() for key in v),
    }
    narrowing = {
        name: value
        for name, value in _list_filters(spec.filters, filters).items()
        if name not in set_aside
    }

    async def where(**values: Any) -> list:
        return await spec.conditions(
            ListRequest(session, current_user, guild_context, values)
        )

    view_counts = (
        await session.exec(
            union_all(
                *[
                    select(literal(name), func.count()).where(
                        *await where(**scope, **params)
                    )
                    for name, params in spec.views.items()
                ]
            )
        )
    ).all()
    if not include_tags:
        return ToolCountsResponse(views=dict(view_counts))

    shown = select(spec.model.id).where(
        *await where(**scope, **narrowing, **spec.views[view])
    )
    link = tags_service.tag_links(guild_context.tools)[spec.kind]
    tag_rows = (await session.exec(tags_service.tag_counts_for(link, shown))).all()
    shown_subq = shown.subquery()
    untagged_count = await session.scalar(
        select(func.count())
        .select_from(shown_subq)
        .where(tags_service.untagged_clause(link, shown_subq.c.id))
    )

    return ToolCountsResponse(
        views=dict(view_counts),
        tag_counts=dict(tag_rows),
        untagged_count=untagged_count,
    )


for _spec in TOOL_LISTS.values():
    _mount_list(_spec)


# ---------------------------------------------------------------------------
# A collection's files
# ---------------------------------------------------------------------------


async def _collection_file_conditions(spec: ToolListSpec, req: ListRequest) -> list:
    """The Files list's, and where an anchored page starts."""
    conditions = await _file_conditions(spec, req)
    values = req.values
    if values.get("until") is not None:
        conditions.append(
            collections_service.added_from(
                values["collection_id"],
                values["until"],
                oldest_first=values.get("sort_by") == "added_at"
                and values.get("sort_dir") == "asc",
            )
        )
    return conditions


async def _serialize_collection_files(
    spec: ToolListSpec, req: ListRequest, rows: list
) -> list:
    collection_id = req.values["collection_id"]
    ids = [row.id for row in rows]
    added = await collections_service.added_at_of(req.session, collection_id, ids)
    fields = await metadata_service.summaries_by_id(
        req.session, Tool.file.value, ids, collection_id=collection_id
    )
    for row in rows:
        object.__setattr__(row, "added_at", added[row.id])
        object.__setattr__(row, "metadata", fields.get(row.id, []))
    return await files_endpoints.serialize_file_page(
        req.session, req.user_id, rows, CollectionFileSummary
    )


def _collection_files(collection_id: int) -> ToolListSpec:
    """The Files list narrowed to one collection, which also orders by when
    each file was added to it, and by that unless told otherwise."""
    added_at = col(CollectionFile.added_at)
    return replace(
        TOOL_LISTS[Tool.file],
        response_model=CollectionFileListResponse,
        conditions=_collection_file_conditions,
        serialize=_serialize_collection_files,
        refine=lambda _req: (
            lambda statement: statement.join(
                CollectionFile,
                and_(
                    col(CollectionFile.file_id) == File.id,
                    col(CollectionFile.collection_id) == collection_id,
                ),
            )
        ),
        default_order=_order(added_at.desc(), File.id.desc()),
        extra_sort_fields={"added_at": added_at},
    )


_UNTIL_ADDED = ListParam(
    "until",
    datetime | None,
    Query(
        default=None,
        description=(
            "Start the list at this instant, measured by when each file was "
            "added to the collection. Newest first it is a ceiling and the page "
            "walks back from it; oldest first (sort_by=added_at, sort_dir=asc) "
            "a floor and the page walks forward. This is how a timeline jumps "
            "to a month: pair it with the matching end of the month's bucket."
        ),
    ),
)
#: The Files list's parameters, less the collection filter the path states,
#: with its own order and the timeline's anchor.
_COLLECTION_FILES_PARAMS = (
    *(
        sort_by_param(
            "Order by one of: name, initiative, updated_at, created_at, "
            "added_at (when each was added to the collection). Omit for "
            "added_at, newest first."
        )
        if p.name == "sort_by"
        else p
        for p in TOOL_LISTS[Tool.file].params
        if p is not _COLLECTION_FILTER
    ),
    _UNTIL_ADDED,
)


async def list_collection_files(
    session, current_user, guild_context, collection_id, **values
):
    """The files in one collection the reader can open: the Files list, with
    its parameters, narrowed to the collection, each with when it was added
    to it. A collection out of reach is a 404."""
    await resource_access.load_child(session, Collection, collection_id)
    request = ListRequest(
        session, current_user, guild_context, {**values, "collection_id": collection_id}
    )
    return await _list(_collection_files(collection_id), request)


list_collection_files.__signature__ = _signature(
    _COLLECTION_FILES_PARAMS,
    (*_actor_params(Tool.file), ("collection_id", int)),
)
router.add_api_route(
    "/collections/{collection_id}/files",
    list_collection_files,
    methods=["GET"],
    response_model=CollectionFileListResponse,
    name="list_collection_files",
    tags=_tags(TOOL_LISTS[Tool.file]),
)


async def get_collection_files_timeline(
    session, current_user, guild_context, collection_id, tz, **values
):
    """The months files were added to this collection in, newest first, each
    with how many of them the reader can open and the instants to jump to:
    what the timeline rail is drawn from. Takes the same filters the list
    does, so the rail is a picture of the list as it stands."""
    await resource_access.load_child(session, Collection, collection_id)
    request = ListRequest(
        session, current_user, guild_context, {**values, "collection_id": collection_id}
    )
    conditions = await list_conditions(TOOL_LISTS[Tool.file], request)
    return TimelineResponse(
        buckets=await timeline_service.month_buckets(
            session,
            date_expr=col(CollectionFile.added_at),
            conditions=[
                *conditions,
                col(CollectionFile.file_id) == File.id,
                col(CollectionFile.collection_id) == collection_id,
            ],
            tz=tz,
        )
    )


get_collection_files_timeline.__signature__ = _signature(
    (
        *(
            p
            for p in _COLLECTION_FILES_PARAMS
            if p.name not in _NOT_FILTERS and p.name != "until"
        ),
        ListParam(
            "tz",
            str | None,
            Query(
                default=None,
                description=(
                    "IANA zone the month boundaries are cut in, e.g. "
                    "Pacific/Auckland. Defaults to UTC."
                ),
            ),
        ),
    ),
    (*_actor_params(Tool.file), ("collection_id", int)),
)
router.add_api_route(
    "/collections/{collection_id}/files/timeline",
    get_collection_files_timeline,
    methods=["GET"],
    response_model=TimelineResponse,
    name="get_collection_files_timeline",
    tags=_tags(TOOL_LISTS[Tool.file]),
)
