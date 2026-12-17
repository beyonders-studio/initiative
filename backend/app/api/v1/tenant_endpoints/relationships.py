"""One surface for how things connect.

Replaces the per-tool attach endpoints — a project's files, an event's
files — which said the same thing about each pair of kinds. What varies
between them is which two kinds are named, and that is a parameter.

**What a write asks is the table's to decide, not this router's.** RLS gates
both endpoints on every statement, per type: write on the end an edge describes
and read on the other, or read on both where it describes neither. So a caller
who cannot reach an end gets a 404 from the lookup below, and one who can reach
but not edit gets nothing written.

Two rules the per-tool endpoints applied that the policy deliberately does not,
carried over because they belong to the surface rather than to the table. They
live in ``relationships.link``, so a link made anywhere else on a person's
behalf answers to them too:

* **Both ends of a link made here are in one initiative.** The table permits a
  cross-initiative edge — that is where the graph gets its reach, and content
  references will make them — but choosing one in a picker is not how they
  should arrive.
* **An archived thing takes no new links, and gives none up.** Archiving is a
  statement that a project is finished with, and the policy has no opinion on
  it. Asked of whichever end has the state — only projects and tasks do.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, or_
from sqlmodel import select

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
from app.core.messages import PluginMessages, RelationshipMessages
from app.core.plugin_scopes import tool_resource
from app.core.relationships import (
    ENDPOINT_CODES,
    PERSON,
    WAITS_FOR_START,
    Provenance,
    RelationshipType,
    node_id,
)
from app.core.search import SearchEntityType
from app.core.tool_set import ToolSet
from app.core.tools import KINDS
from app.db import reference_targets
from app.db.guild_standing import InstallContext
from app.db.query import ids_in
from app.db.session import routed_tools
from app.db.tool_rows import locate
from app.models.platform.user import User
from app.models.tenant._mixins import ActorKind
from app.models.tenant.project import Project
from app.models.tenant.relationship import EntityRelationship
from app.models.tenant.task import Task, TaskStatus, TaskStatusCategory
from app.schemas.kinds import require_kind
from app.schemas.query import ItemList
from app.schemas.tenant.relationship import (
    EndpointRef,
    LinkedTaskRead,
    NeighbourhoodEdge,
    NeighbourhoodNode,
    NeighbourhoodRead,
    RelatedEnd,
    RelationshipCreate,
    RelationshipRead,
    TaskEdgeRead,
    TaskEdgesRead,
)
from app.services.tenant import relationships as relationships_service
from app.services.tenant.relationships import Endpoint

router = APIRouter(route_class=ActorRoute)

#: The one route here an installed plug-in may call.
RelationshipsWrite = Annotated[
    ActorContext, Depends(plugin_scope("relationships:write"))
]


def _end_kind(tools: ToolSet, kind: str) -> str:
    """``kind`` where an edge in the community with ``tools`` may name it: a
    built-in end, a person among them, or a kind of an installed tool
    plug-in. Anything else is not found."""
    return require_kind(tools, kind, ENDPOINT_CODES)


def _end(tools: ToolSet, ref: EndpointRef) -> Endpoint:
    """The end ``ref`` names, of a kind the community has."""
    return Endpoint.of(tools, _end_kind(tools, ref.type), ref.id)


def _require_install_end_scopes(
    actor: ActorContext, tools: ToolSet, *ends: Endpoint
) -> None:
    """Raise unless an installed plug-in also holds the write scope of each
    end's tool (of tags, for a tag), as tagging asks it. A person passes.

    An install names no person here: it knows people only by its own
    references, and an end is a plain id.
    """
    if not isinstance(actor, InstallContext):
        return
    for end in ends:
        if end.kind == PERSON.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=RelationshipMessages.BAD_ENDPOINT,
            )
        located = locate(tools, end.kind)
        if located is not None:
            resource = located.tool.scope
        elif end.kind == SearchEntityType.tag.value:
            resource = "tags"
        else:
            resource = tool_resource(KINDS[end.kind].tool).value
        if not actor.holds(f"{resource}:write"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=PluginMessages.SCOPE_REQUIRED,
            )


def _parse_ref(tools: ToolSet, value: str) -> Endpoint:
    """``task:12`` as the reference vocabulary already spells it.

    The thing asked about is an item, never a person: nothing lists everything
    that links to somebody, so a person's links are read from each item's side.
    """
    kind, _, raw_id = value.partition(":")
    try:
        entity_id = int(raw_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=RelationshipMessages.BAD_ENDPOINT,
        ) from None
    if kind == PERSON.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=RelationshipMessages.BAD_ENDPOINT,
        )
    return Endpoint.of(tools, _end_kind(tools, kind), entity_id)


def _related_end(found: reference_targets.Resolved) -> RelatedEnd:
    """A far end as the wire carries it."""
    return RelatedEnd(
        type=found.entity_type,
        id=found.id,
        title=found.title,
        initiative_id=found.initiative_id,
        updated_at=found.updated_at,
        tool=found.tool,
        tool_id=found.tool_id,
        tool_title=found.tool_title,
        image_urls=found.image_urls,
        icon=found.icon,
        color=found.color,
        file_type=found.file_type,
        mime_type=found.mime_type,
        original_filename=found.original_filename,
        smart_link_url=found.smart_link_url,
        handle=found.handle,
        is_open=found.is_open,
        starts_at=found.starts_at,
    )


def _render(
    row: EntityRelationship,
    *,
    anchor: Endpoint,
    titles: dict[int | None, reference_targets.Resolved],
) -> RelationshipRead | None:
    """One edge from the asking entity's side, or None if its far end is gone.

    A far end that does not resolve is one in the trash. A link to something
    only the trash holds is nothing to offer, and the caller's next click would
    404 on it.
    """
    found = titles.get(row.id)
    if found is None:
        return None
    return RelationshipRead(
        id=row.id,
        relationship_type=RelationshipType(row.relationship_type),
        direction="outbound" if row.source_node == anchor.node else "inbound",
        other=_related_end(found),
        provenance=row.provenance,
        confidence=row.confidence,
        created_by=row.created_by,
        created_by_kind=row.created_by_kind,
        created_at=row.created_at,
    )


async def _titles_for(
    session: RLSSessionDep,
    rows: list[EntityRelationship],
    anchor: Endpoint,
    user_id: int | None,
) -> dict[int | None, reference_targets.Resolved]:
    """The far end of each of a page of edges, by the edge's id — one query
    per kind, and one more for those of a kind this waits for to start.

    A far end that resolves to nothing is one in the trash, and
    :func:`_render` leaves the edge out.
    """
    wanted: dict[tuple[str, bool], dict[int | None, int]] = {}
    for row in rows:
        if row.source_node == anchor.node:
            kind, entity_id = row.target_type, row.target_id
            start = row.relationship_type in WAITS_FOR_START
        else:
            kind, entity_id, start = row.source_type, row.source_id, False
        wanted.setdefault((kind, start), {})[row.id] = entity_id

    found: dict[int | None, reference_targets.Resolved] = {}
    for (kind, start), ends in wanted.items():
        resolved = await reference_targets.resolve_many(
            session,
            kind,
            list(ends.values()),
            user_id=user_id,
            near=(anchor.kind, anchor.id),
            start=start,
        )
        found |= {row: resolved[end] for row, end in ends.items() if end in resolved}
    return found


@router.get("", response_model=ItemList[RelationshipRead])
async def list_relationships(
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    entity: str = Query(description="The thing to list edges for, as `kind:id`"),
    relationship_type: RelationshipType | None = Query(default=None),
    other_type: str | None = Query(default=None),
    direction: relationships_service.Direction = Query(default="both"),
) -> ItemList[RelationshipRead]:
    """Every live edge touching one thing, rendered from its side.

    ``direction=inbound`` is "what links here": the things naming this one,
    rather than the things it names.
    """
    tools = routed_tools(session)
    anchor = _parse_ref(tools, entity)
    if other_type is not None:
        _end_kind(tools, other_type)
    await relationships_service.resolve(session, anchor, current_user.id)

    rows = await relationships_service.list_for_entity(
        session,
        anchor,
        relationship_type=relationship_type,
        other_kind=other_type,
        direction=direction,
    )
    rows.sort(key=lambda r: (r.created_at, r.id or 0))
    titles = await _titles_for(session, rows, anchor, current_user.id)
    return ItemList(
        items=[
            rendered
            for rendered in (_render(row, anchor=anchor, titles=titles) for row in rows)
            if rendered is not None
        ]
    )


@router.get("/tasks", response_model=TaskEdgesRead)
async def list_task_edges(
    session: RLSSessionDep,
    guild_context: GuildContextDep,
    project_id: int = Query(description="The project whose tasks' edges to list"),
) -> TaskEdgesRead:
    """Every live edge from or to a task of a project, to another task the
    reader can open, those between two tasks of other projects that are part of
    this one, and the tasks it reaches that are another project's: what a Gantt
    draws its arrows, nesting and outside rows from."""
    edge = EntityRelationship
    live = (
        edge.source_type == SearchEntityType.task.value,
        edge.removed_at.is_(None),  # type: ignore[union-attr]
    )
    task_ids = set(
        (await session.exec(select(Task.id).where(Task.project_id == project_id))).all()
    )
    part_ids = (
        await session.exec(
            select(edge.source_id).where(
                *live,
                edge.relationship_type == RelationshipType.part_of.value,
                edge.target_node == node_id(SearchEntityType.project, project_id),
            )
        )
    ).all()
    nodes, part_nodes = (
        [node_id(SearchEntityType.task, task_id) for task_id in ids]
        for ids in (task_ids, part_ids)
    )

    # Either end in one pass: the policy asks after both ends of every edge
    # read, so one read from each end costs twice. Oldest first: a task part of
    # several is nested under the first, as ``task_hierarchy`` reads its parent.
    rows = (
        await session.exec(
            select(edge.id, edge.source_id, edge.target_id, edge.relationship_type)
            .where(
                *live,
                edge.target_type == SearchEntityType.task.value,
                or_(
                    ids_in(edge.source_node, nodes),
                    ids_in(edge.target_node, nodes),
                    and_(
                        ids_in(edge.source_node, part_nodes),
                        ids_in(edge.target_node, part_nodes),
                    ),
                ),
            )
            .order_by(edge.id)
        )
    ).all()
    outside = {
        end
        for _, *ends, _ in rows
        if not task_ids.isdisjoint(ends)
        for end in ends
        if end not in task_ids
    }
    others = (
        (
            await session.exec(
                select(
                    Task.id,
                    Task.title,
                    Task.start_date,
                    Task.due_date,
                    Task.project_id,
                    Project.name,
                    Project.initiative_id,
                    TaskStatus.category,
                )
                .join(Project, Project.id == Task.project_id)
                .join(TaskStatus, TaskStatus.id == Task.task_status_id)
                .where(ids_in(Task.id, outside))
            )
        ).all()
        if outside
        else []
    )
    return TaskEdgesRead(
        edges=[
            TaskEdgeRead(
                id=id, source_id=source, target_id=target, relationship_type=kind
            )
            for id, source, target, kind in rows
        ],
        others=[
            LinkedTaskRead(
                id=task,
                title=title,
                start_date=start,
                due_date=due,
                project_id=project,
                project_name=name,
                initiative_id=initiative,
                done=category == TaskStatusCategory.done,
            )
            for task, title, start, due, project, name, initiative, category in others
        ],
    )


@router.get("/neighbourhood", response_model=NeighbourhoodRead)
async def get_relations_neighbourhood(
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    entity: str = Query(description="The thing at the centre, as `kind:id`"),
    hops: int = Query(
        default=1,
        ge=1,
        le=relationships_service.MAX_NEIGHBOURHOOD_HOPS,
        description="How many links out to walk",
    ),
    include_tags: bool = Query(
        default=False, description="Walk through labels as well"
    ),
) -> NeighbourhoodRead:
    """Everything within some hops of one thing, in one request.

    What a graph of a thing's links draws. Each hop walks on from at most
    forty things, the earliest linked first, and every edge and far end is
    gated exactly as the per-entity list is.
    """
    start = _parse_ref(routed_tools(session), entity)
    await relationships_service.resolve(session, start, current_user.id)

    walked = await relationships_service.neighbourhood(
        session,
        start,
        hops=hops,
        include_tags=include_tags,
        user_id=current_user.id,
    )
    return NeighbourhoodRead(
        nodes=[
            NeighbourhoodNode(end=_related_end(walked.ends[end]), depth=depth)
            for end, depth in walked.depths.items()
        ],
        edges=[
            NeighbourhoodEdge(
                id=crossing.row.id,  # type: ignore[arg-type]
                relationship_type=RelationshipType(crossing.row.relationship_type),
                anchor=EndpointRef(type=crossing.anchor.kind, id=crossing.anchor.id),
                other=EndpointRef(type=crossing.other.kind, id=crossing.other.id),
                direction=(
                    "outbound"
                    if crossing.row.source_node == crossing.anchor.node
                    else "inbound"
                ),
                provenance=crossing.row.provenance,
            )
            for crossing in walked.edges
        ],
    )


@router.post("", response_model=RelationshipRead, status_code=status.HTTP_201_CREATED)
async def create_relationship(
    body: RelationshipCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: RelationshipsWrite,
) -> RelationshipRead:
    """Record one edge. 409 if it is already there. One thing waits on
    another in one way, so a kind of ``depends_on`` changes the one they have."""
    tools = routed_tools(session)
    anchor = _end(tools, body.source)
    other = _end(tools, body.target)
    _require_install_end_scopes(guild_context, tools, anchor, other)
    user_id = current_user.id if current_user is not None else None
    row = await relationships_service.link(
        session,
        relationships_service.Link(
            source=anchor,
            relationship_type=body.relationship_type,
            target=other,
        ),
        user_id=user_id,
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=RelationshipMessages.EXISTS,
        )
    await session.commit()

    titles = await _titles_for(session, [row], anchor, user_id)
    made = _render(row, anchor=anchor, titles=titles)
    if made is None:
        # Both ends resolved a moment ago, so this is the far end having gone
        # into the trash in between.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=RelationshipMessages.ENDPOINT_NOT_FOUND,
        )
    return made


@router.put("", response_model=ItemList[RelationshipRead])
async def replace_relationship_slice(
    ids: list[int],
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    entity: str = Query(description="The thing whose edges are being set"),
    relationship_type: RelationshipType = Query(),
    other_type: str = Query(),
) -> ItemList[RelationshipRead]:
    """Replace one slice of an entity's edges — what a multi-select does.

    Every id named has to resolve for this caller, so a slice cannot be used to
    attach something out of reach. What is dropped is deleted rather than
    remembered: a replace is the surface restating a set, not a person taking
    one link back.
    """
    tools = routed_tools(session)
    anchor = _parse_ref(tools, entity)
    _end_kind(tools, other_type)

    # A replace is a bulk removal, so everything it drops answers the same
    # question a single removal does. One edge the caller may not remove fails
    # the whole request rather than being quietly kept, so the surface never
    # shows a set it did not ask for.
    keeping = set(ids)
    for row in await relationships_service.list_for_entity(
        session, anchor, relationship_type=relationship_type, other_kind=other_type
    ):
        other_id = row.target_id if row.source_node == anchor.node else row.source_id
        if other_id in keeping:
            continue
        if not await _may_remove(session, row, current_user.id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=RelationshipMessages.REMOVE_DENIED,
            )

    await relationships_service.set_related(
        session,
        anchor,
        relationship_type=relationship_type,
        other_kind=other_type,
        ids=ids,
        user_id=current_user.id,
    )
    await session.commit()

    rows = await relationships_service.list_for_entity(
        session, anchor, relationship_type=relationship_type, other_kind=other_type
    )
    rows.sort(key=lambda r: (r.created_at, r.id or 0))
    titles = await _titles_for(session, rows, anchor, current_user.id)
    return ItemList(
        items=[
            rendered
            for rendered in (_render(row, anchor=anchor, titles=titles) for row in rows)
            if rendered is not None
        ]
    )


@router.delete("/{relationship_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_relationship(
    relationship_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> None:
    """Take an edge back.

    Your own edge, or one on a thing you can edit. Guarded here rather than by
    the policy, because the rule for making a link and the rule for undoing
    somebody else's are different questions, and a policy answers per statement
    rather than per author.

    An edge derived from content is not one to take back at all: what it says
    is what a body says, and the way to change that is to edit the body.
    """
    row = (
        await session.exec(
            select(EntityRelationship).where(
                EntityRelationship.id == relationship_id,
                EntityRelationship.removed_at.is_(None),  # type: ignore[union-attr]
            )
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=RelationshipMessages.NOT_FOUND,
        )

    if row.provenance != Provenance.manual.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=RelationshipMessages.DERIVED,
        )
    if not await _may_remove(session, row, current_user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=RelationshipMessages.REMOVE_DENIED,
        )

    await relationships_service.remove(session, row, removed_by=current_user.id)
    await session.commit()


async def _may_remove(
    session: RLSSessionDep, row: EntityRelationship, user_id: int
) -> bool:
    """Whether this caller may take one edge back.

    Your own edge, or one on a thing you can edit. The single removal and the
    replace both ask this, so a slice cannot do what a DELETE refuses. A
    person's end is never the thing you can edit, nor one of a kind the
    community no longer has.
    """
    if row.created_by_kind == ActorKind.member and row.created_by == user_id:
        return True
    tools = routed_tools(session)
    for kind, entity_id in (
        (row.source_type, row.source_id),
        (row.target_type, row.target_id),
    ):
        if kind == PERSON.value or kind not in tools.endpoint_codes:
            continue
        writable = await session.exec(
            reference_targets.visible_ids(
                kind, user_id, tools=tools, need_write=True
            ).where(reference_targets.id_column(kind, tools=tools) == entity_id)
        )
        if writable.first() is not None:
            return True
    return False
