"""The field registry and the query vocabulary, as a client reads them.

One declaration serves the filter engine and the controls that build a filter,
so the operators a control offers cannot drift from the ones the server accepts.

Addressed inside a community: the datasets a statement may name are its tool
set's, the built-in tools' and those of every tool plug-in it has installed.
The answer describes the shape of a dataset, not anybody's rows, so it reads
the tool set the seam established and takes no session of its own.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status

from app.api.actor_route import ActorRoute
from app.api.deps import ActorContext, GuildContextDep, plugin_scope_by
from app.api.refusals import refuses
from app.core.messages import QueryMessages
from app.core.plugin_scopes import PluginScopeAccess, scope_name, tool_resource
from app.core.tools import CONTENT_KINDS, KINDS
from app.schemas.field_catalog import (
    DefaultFilter,
    FieldCatalogResponse,
    FieldDescription,
    GroupingDescription,
    RelationDescription,
)
from app.schemas.sql_query import QueryVocabulary
from app.services import fields as fields_registry
from app.services.fields.grouping import describe_groupings
from app.services.fields.registry import dataset_names
from app.services.query.controls import GRAIN, IN_DATE_RANGE, IN_FILTER
from app.services.query.resolve import ALLOWED_FUNCTIONS, PLUGIN, SHEET, VIEWER

router = APIRouter(route_class=ActorRoute)

#: An installed plug-in reads the fields of a built-in kind's dataset with the
#: read scope of the tool the kind is or sits in: the task dataset's with
#: ``projects:read``.
FieldsRead = Annotated[
    ActorContext,
    Depends(
        plugin_scope_by(
            "dataset",
            {
                KINDS[kind].table: scope_name(
                    tool_resource(KINDS[kind].tool), PluginScopeAccess.read
                )
                for kind in CONTENT_KINDS
            },
        )
    ),
]


@router.get(
    "/fields/{dataset}",
    response_model=FieldCatalogResponse,
    responses=refuses({404: [QueryMessages.UNKNOWN_RELATION]}),
)
def read_field_catalog(
    dataset: Annotated[
        str,
        Path(
            description="A tool or an item inside one, by the plural its routes use: ``tasks``."
        ),
    ],
    guild_context: FieldsRead,
) -> FieldCatalogResponse:
    """The fields *dataset* offers, in the order a client lists them: what its
    list's ``conditions`` take, each with the operators it is compared by.

    ``dataset`` is any dataset of the community's tool set; another name is
    not found.
    """
    tools = guild_context.tools
    try:
        source = fields_registry.dataset(dataset, tools)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=QueryMessages.UNKNOWN_RELATION,
        ) from None
    return FieldCatalogResponse(
        dataset=dataset,
        fields=[
            FieldDescription(**entry) for entry in fields_registry.describe(source)
        ],
        relations=[
            RelationDescription(name=relation.name, dataset=relation.dataset)
            for relation in source.relations
        ],
        default_filters=[
            DefaultFilter(**condition)
            for condition in fields_registry.default_filters(dataset, tools)
        ],
        groupings=[
            GroupingDescription(**entry) for entry in describe_groupings(dataset, tools)
        ],
    )


@router.get("/query/vocabulary", response_model=QueryVocabulary)
def read_query_vocabulary(guild_context: GuildContextDep) -> QueryVocabulary:
    """What a statement in this community may name and call.

    Both read from the validator's own allow-lists, so a word offered here is
    one it accepts. Beside a dataset's fields (above), this is everything a
    client needs to complete a statement somebody is writing. ``sheet`` is
    among the functions: it is called in ``FROM``, to read a spreadsheet.
    ``in_date_range`` and ``in_filter`` are too, and ``grain`` among the
    tokens: the words a statement follows its dashboard's controls by.
    """
    return QueryVocabulary(
        datasets=sorted(dataset_names(guild_context.tools)),
        functions=sorted(ALLOWED_FUNCTIONS | {SHEET, PLUGIN, IN_DATE_RANGE, IN_FILTER}),
        tokens=[VIEWER, GRAIN],
    )
