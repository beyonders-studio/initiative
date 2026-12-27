from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import selectinload
from sqlmodel import select

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    AIRequestDep,
    GuildContextDep,
    IncludeDeletedDep,
    RLSSessionDep,
    SessionDep,
    UserSessionDep,
    get_current_active_user,
    plugin_scope,
)
from app.api.refusals import (
    AI_PROVIDER_CODES,
    AI_SETUP_CODES,
    LINK_CODES,
    refuses,
)
from app.core.messages import (
    AIMessages,
    AttachmentMessages,
    CalendarEventMessages,
    ChecklistMessages,
    CommentMessages,
    CommonMessages,
    IdeaMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    PropertyMessages,
    QueryMessages,
    RelationshipMessages,
    TagMessages,
    TaskMessages,
    ToolLayoutMessages,
)
from app.core.tools import KINDS, Tool
from app.db import post_commit
from app.db.query import build_paginated_response, ids_in, paginated_query
from app.db.session import routed_guild_id
from app.models.platform.user import User
from app.models.tenant._mixins import ActorKind
from app.models.tenant.comment import Comment, said_on
from app.models.tenant.task import Task, TaskApproval, TaskStatus, TaskStatusCategory
from app.schemas.ai_generation import (
    GenerateChecklistResponse,
    GenerateDescriptionResponse,
)
from app.schemas.platform.access_grant import AccessGrantRead
from app.schemas.platform.user import UserPublic
from app.schemas.query import (
    CONDITION_FORMS,
    SORT_FORM,
    DateBucket,
    GroupsResponse,
    ItemList,
)
from app.schemas.recurrence import OccurrenceScope
from app.schemas.tenant.task import (
    CaseEvidenceRead,
    CaseIdeaRead,
    CaseMessageRead,
    ChecklistItem,
    ChecklistItemToggle,
    ColumnFillRead,
    IdeaJoin,
    TaskApprovalAnswer,
    TaskCaseRead,
    TaskCreate,
    TaskListResponse,
    TaskMoveRequest,
    TaskRead,
    TaskReorderRequest,
    TaskUpdate,
)
from app.services import ai_generation as ai_generation_service
from app.services import fields as fields_registry
from app.services.fields.grouping import GroupingError, group_rows
from app.services.platform import ideas as ideas_service
from app.services.tenant import archive as archive_service
from app.services.tenant import attachments as attachments_service
from app.services.tenant import cases as cases_service
from app.services.tenant import (
    column_limits,
    named_people,
    required_fields,
    task_approvals,
    task_completion,
    task_hierarchy,
    task_queries,
    task_series,
)
from app.services.tenant import comments as comments_service
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service
from app.services.tenant import task_checklist as checklist_service
from app.services.tenant import task_creation as task_creation_service
from app.services.tenant import task_statuses as task_statuses_service
from app.services.tenant import task_types as task_types_service
from app.services.tenant import tasks as tasks_service
from app.services.tenant.task_completion import sync_completed_at

router = APIRouter(route_class=ActorRoute)


#: The routes an installed plug-in may call. A task is the project's, so it
#: answers to the projects scopes.
ProjectsRead = Annotated[ActorContext, Depends(plugin_scope("projects:read"))]
ProjectsWrite = Annotated[ActorContext, Depends(plugin_scope("projects:write"))]


# Cross-guild "my tasks" aggregates (My Tasks / Created Tasks pages). Mounted
# under /api/v1/me; user-scoped (no guild context), routes per member guild
# itself via gather_across_guilds.
me_router = APIRouter()


_SORT_DESCRIPTION = (
    f"What to order by: {', '.join(sorted(task_queries.ACROSS_GUILDS_SORTED))}. "
    f"{SORT_FORM} Without it, the tasks' own order."
)

# Positions are stored as NUMERIC(20, 10); two stored values differ by at least
# 1e-10. When repeated midpoint inserts squeeze neighbors closer than this, the
# next midpoint can no longer fit between them, so we renumber the whole group.
_MIN_POSITION_GAP = 1e-9


async def _rebalance_if_needed(
    session: SessionDep, project_id: int, moved_positions: dict[int, float]
) -> dict[int, float]:
    """Renumber a project's tasks to evenly spaced integers when two positions have
    collided to within ``_MIN_POSITION_GAP`` (precision exhaustion from repeated
    drag-reorder midpoint inserts).

    Positions are a single project-wide ordering (the list view sorts by them and
    kanban columns are filtered slices of that order), so the rebalance spans the
    whole project rather than a single status group.

    A collision can only be introduced next to a task we just moved, so the common
    case (no exhaustion) is settled with a cheap existence query per moved task
    instead of loading the whole project. Only on a near-collision do we scan and
    renumber.

    Sets only ``position`` on the touched tasks — never ``updated_at`` — so tasks
    that were merely renumbered (not explicitly moved) don't churn. Returns a map
    of task id -> new position for every task it changed (empty when no rebalance
    was necessary).
    """
    # The session runs with autoflush off, so push the just-applied positions to
    # the DB before the neighbor check evaluates them in SQL (otherwise it reads
    # stale values and reports phantom collisions).
    await session.flush()

    collision = False
    for moved_id, position in moved_positions.items():
        neighbor = await session.exec(
            select(Task.id)
            .where(
                Task.project_id == project_id,
                Task.id != moved_id,
                func.abs(Task.position - position) < _MIN_POSITION_GAP,
            )
            .limit(1)
        )
        if neighbor.first() is not None:
            collision = True
            break
    if not collision:
        return {}

    stmt = (
        select(Task)
        .where(Task.project_id == project_id)
        .order_by(Task.position.asc(), Task.id.asc())
    )
    result = await session.exec(stmt)
    ordered = result.all()

    changed: dict[int, float] = {}
    for index, task in enumerate(ordered, start=1):
        new_position = float(index)
        if task.position != new_position:
            task.position = new_position
            session.add(task)
            changed[task.id] = new_position  # ty: ignore[invalid-assignment] — persisted row, id is set
    return changed


async def _response(session: SessionDep, task_id: int) -> Task:
    """The task as a ``TaskRead`` reads it, after a change has committed."""
    task = await task_queries.load_task(session, task_id)
    if task is None:
        raise KINDS["task"].not_found()
    return task


@me_router.get(
    "/tasks",
    response_model=TaskListResponse,
    responses=refuses(
        {400: [QueryMessages.INVALID_CONDITIONS, QueryMessages.INVALID_SORT_FIELDS]}
    ),
)
async def list_my_tasks(
    session: UserSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    conditions: str | None = Query(default=None),
    created: bool = Query(
        default=False,
        description="The tasks you created instead of the ones assigned to you",
    ),
    include_archived: bool = Query(default=False, description="Include archived tasks"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=0, le=100),
    sort: str | None = Query(default=None, description=_SORT_DESCRIPTION),
    tz: str | None = Query(default=None),
    slim: bool = Query(
        default=False,
        description=(
            "Each task with its status, type, project and initiative only: "
            "assignees, tags, properties, counts, progress and parent are left "
            "empty. For a count, or a list that shows none of them"
        ),
    ),
) -> TaskListResponse:
    """Tasks assigned to the current user across every community they belong to,
    or with ``created`` the tasks they created.

    A condition on ``community_ids`` narrows to a subset of communities.
    """
    q = await task_queries.parse_task_list_query(
        session, conditions, sort, tz, across_guilds_for=current_user
    )
    items, total_count, actual_page = await task_queries.list_global_tasks(
        session,
        current_user,
        q,
        created=created,
        include_archived=include_archived,
        page=page,
        page_size=page_size,
        slim=slim,
    )
    return TaskListResponse(
        **build_paginated_response(
            items=items,
            total_count=total_count,
            page=actual_page,
            page_size=page_size,
        )
    )


@router.get(
    "",
    response_model=TaskListResponse,
    responses=refuses(
        {
            400: [QueryMessages.INVALID_CONDITIONS, QueryMessages.INVALID_SORT_FIELDS],
            422: [PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def list_tasks(
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ProjectsRead,
    conditions: str | None = Query(
        default=None,
        description=(
            "JSON list of filter conditions, AND-ed together. Each object: "
            '{"field": "<column>", "op": "<operator>", "value": <val>}. '
            "Any Task column is valid plus virtual fields: "
            "status_category, assignee_ids, tag_ids, initiative_ids. "
            'An object with a "conditions" key is an AND/OR group: '
            '{"logic": "or", "conditions": [...]}. '
            f"{CONDITION_FORMS}"
        ),
    ),
    include_archived: bool = Query(default=False, description="Include archived tasks"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=0, le=100),
    sort: str | None = Query(default=None, description=_SORT_DESCRIPTION),
    tz: str | None = Query(
        default=None,
        description="IANA timezone name (e.g. America/Los_Angeles) for date_group calculation",
    ),
) -> TaskListResponse:
    """List the community's tasks the reader can see, a page at a time. Narrow it
    to a project with a condition on ``project_id``."""
    q = await task_queries.parse_task_list_query(session, conditions, sort, tz)
    if current_user is None:
        fields_registry.read_people(
            "tasks", q.user_conditions, q.property_definitions, guild_context.tools
        )

    # Guild-scoped list. Cross-guild "my tasks" aggregates live under
    # /me/tasks (see list_my_tasks above).
    build = await task_queries.guild_task_query_builder(
        session,
        current_user,
        guild_context,
        q=q,
        include_archived=include_archived,
    )
    if build is None:
        return TaskListResponse(
            **build_paginated_response(
                items=[],
                total_count=0,
                page=1,
                page_size=page_size,
            )
        )

    count_stmt = select(func.count()).select_from(build(select(Task.id)).subquery())
    statement = task_queries.list_row_statement(build, q)
    rows, total_count, actual_page = await paginated_query(
        session, statement, count_stmt, page, page_size
    )
    items = await task_queries.list_reads(session, rows, routed_guild_id(session))
    return TaskListResponse(
        **build_paginated_response(
            items=items,
            total_count=total_count,
            page=actual_page,
            page_size=page_size,
        )
    )


@router.post(
    "",
    response_model=TaskRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                *LINK_CODES,
                ChecklistMessages.DUPLICATE_ITEM_ID,
                ChecklistMessages.TEXT_EMPTY,
                ChecklistMessages.TOO_LONG,
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
                TaskMessages.PARENT_IS_PART,
                TaskMessages.STATUS_NOT_FOUND,
                TaskMessages.TYPE_NOT_FOUND,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
                RelationshipMessages.ITEM_NOT_WRITABLE,
                RelationshipMessages.SOURCE_NOT_WRITABLE,
            ],
            404: [
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
                RelationshipMessages.ENDPOINT_NOT_FOUND,
            ],
            409: [TaskMessages.AWAITING_APPROVAL, TaskMessages.STATUS_AT_LIMIT],
            422: [
                CalendarEventMessages.RECURRENCE_INVALID,
                ChecklistMessages.INVALID_ITEM_ID,
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
                TaskMessages.INVALID_RECURRENCE_LIMIT,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def create_task(
    task_in: TaskCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ProjectsWrite,
) -> Task:
    """Create a task. Requires write access to its project."""
    task = await task_creation_service.insert_task(
        session, task_in, current_user, guild_context
    )
    await required_fields.refuse_missing(session, guild_context, task)
    await session.commit()
    return await _response(session, task.id)


@router.get(
    "/groups",
    response_model=GroupsResponse,
    responses=refuses(
        {
            400: [
                QueryMessages.INVALID_CONDITIONS,
                QueryMessages.INVALID_GROUPING,
                QueryMessages.INVALID_SORT_FIELDS,
            ],
            422: [PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def list_task_groups(
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ProjectsRead,
    group_by: str = Query(
        max_length=64,
        description=(
            "The field the list is grouped by, as the field catalog's "
            "``groupings`` name it, or ``property:<id>``"
        ),
    ),
    bucket: DateBucket | None = Query(
        default=None, description="For a date: the bucket of the calendar it groups by"
    ),
    conditions: str | None = Query(
        default=None,
        description="Only the tasks matching these conditions, as the list takes them.",
    ),
    include_archived: bool = Query(
        default=False, description="Count archived tasks too."
    ),
    tz: str | None = Query(default=None),
) -> GroupsResponse:
    """The groups of the task list these filters answer with, in the order the
    list shows them, and the groups each task is in."""
    q = await task_queries.parse_task_list_query(session, conditions, None, tz)
    if current_user is None:
        fields_registry.read_people(
            "tasks", q.user_conditions, q.property_definitions, guild_context.tools
        )
    build = await task_queries.guild_task_query_builder(
        session, current_user, guild_context, q=q, include_archived=include_archived
    )
    ids = list(await session.exec(build(select(Task.id)))) if build else []
    try:
        grouping = await group_rows(
            session, "tasks", group_by, ids, bucket=bucket, tz=q.tz
        )
    except GroupingError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=QueryMessages.INVALID_GROUPING,
        )
    return GroupsResponse.of(grouping)


@router.get("/column-limits", response_model=ItemList[ColumnFillRead])
async def list_column_limits(
    session: ActorSessionDep,
    guild_context: ProjectsRead,
    project_id: Annotated[
        list[int],
        Query(min_length=1, max_length=100, description="The projects to read."),
    ],
) -> ItemList[ColumnFillRead]:
    """Each limited board column of the named projects the reader can open:
    its limit, and how many open tasks it holds. A project with no limits, or
    one the reader can't open, has none."""
    return ItemList(items=await column_limits.fills(session, project_id))


@router.get(
    "/{task_id}",
    response_model=TaskRead,
    responses=refuses(
        {403: [KindMessages.TOOL_NOT_ENABLED], 404: [KindMessages.NOT_FOUND]}
    ),
)
async def read_task(
    task_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ProjectsRead,
    include_deleted: IncludeDeletedDep = False,
) -> Task:
    """One task."""
    task = await task_queries.load_task(session, task_id)
    if task is None:
        raise KINDS["task"].not_found()
    resource_access.authorize(
        tasks_service.GOVERNING, task.project, current_user, context=guild_context
    )
    return task


@router.get(
    "/{task_id}/case",
    response_model=TaskCaseRead,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND, TaskMessages.NOT_A_CASE],
        }
    ),
)
async def read_task_case(
    task_id: int,
    session: RLSSessionDep,
    guild_context: GuildContextDep,
) -> TaskCaseRead:
    """How an operations case was filed: its stream, who filed it, and what
    the stream allows with them. 404 for a task no stream opened."""
    await resource_access.load_child(session, Task, task_id, access="read")
    case = await cases_service.read_case(session, task_id)
    if case is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=TaskMessages.NOT_A_CASE
        )
    return TaskCaseRead(
        stream=case.stream,
        opened_at=case.opened_at,
        filer=(
            UserPublic.model_validate(case.filer, from_attributes=True)
            if case.filer is not None
            else None
        ),
        filer_subject=case.filer_subject,
        topic=case.topic,
        subject_community_id=case.subject_guild_id,
        resource_type=case.resource_type,
        resource_id=case.resource_id,
        conversation=case.conversation,
        awaiting_filer_status_id=case.awaiting_filer_status_id,
        active_status_id=case.active_status_id,
        messages=[
            CaseMessageRead(
                id=message.id,
                author=(
                    UserPublic.model_validate(message.author, from_attributes=True)
                    if message.author is not None
                    else None
                ),
                from_requester=(
                    case.filer is not None
                    and message.created_by_kind == ActorKind.member
                    and message.created_by == case.filer.id
                ),
                content=message.content,
                created_at=message.created_at,
            )
            for message in case.messages
        ],
        evidence=[
            CaseEvidenceRead(
                id=item.id,
                display_name=item.display_name,
                content_type=item.content_type,
                size_bytes=item.size_bytes,
                created_at=item.created_at,
                comment_id=item.comment_id,
                from_requester=(
                    case.filer is not None
                    and item.created_by_kind == ActorKind.member
                    and item.created_by == case.filer.id
                ),
            )
            for item in case.evidence
        ],
        grants=await _case_grants(guild_context.guild_id, task_id),
        votes=case.votes,
        ideas_board_id=case.ideas_board_id,
        joined_idea=(
            CaseIdeaRead(task_id=case.joined_idea[0], title=case.joined_idea[1])
            if case.joined_idea is not None
            else None
        ),
    )


@router.post(
    "/{task_id}/case/take",
    response_model=TaskRead,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND, TaskMessages.NOT_A_CASE],
            422: [CommonMessages.PERSON_CANNOT_READ],
        }
    ),
)
async def take_task_case(
    task_id: int,
    session: RLSSessionDep,
    guild_context: GuildContextDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> Task:
    """Take an operations case: the caller is assigned beside whoever already
    has it, and a case still waiting to be picked up moves to the status its
    stream calls active. 404 for a task no stream opened."""
    task = await resource_access.load_child(session, Task, task_id, access="write")
    if await cases_service.take(session, task, current_user.id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=TaskMessages.NOT_A_CASE
        )
    tasks_service.touch_project(task.project, datetime.now(UTC))
    await session.commit()
    return await _response(session, task.id)


def _not_an_idea() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail=IdeaMessages.NOT_FOUND
    )


@router.put(
    "/{task_id}/idea",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [IdeaMessages.NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
)
async def join_case_to_idea(
    task_id: int,
    body: IdeaJoin,
    session: RLSSessionDep,
    guild_context: GuildContextDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> None:
    """Join a feedback case to an idea on the Ideas board, in place of any
    other: whoever sent it gets a vote, and hears when the idea moves. 404 for
    a task that is no feedback case, or an idea not on the board."""
    case = await resource_access.load_child(session, Task, task_id, access="write")
    await resource_access.load_child(session, Task, body.idea_task_id, access="write")
    try:
        await ideas_service.join(session, case, body.idea_task_id, by=current_user.id)
    except ideas_service.NotOnTheBoard:
        raise _not_an_idea() from None
    await session.commit()


@router.delete(
    "/{task_id}/idea",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [IdeaMessages.NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
)
async def unjoin_case_from_idea(
    task_id: int,
    session: RLSSessionDep,
    guild_context: GuildContextDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> None:
    """Take a feedback case off the idea it is joined to. Its sender's vote
    stays."""
    case = await resource_access.load_child(session, Task, task_id, access="write")
    try:
        await ideas_service.unjoin(session, case, by=current_user.id)
    except ideas_service.NotOnTheBoard:
        raise _not_an_idea() from None
    await session.commit()


@router.post(
    "/{task_id}/idea/join-into",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [IdeaMessages.NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
)
async def join_idea_into_another(
    task_id: int,
    body: IdeaJoin,
    session: RLSSessionDep,
    guild_context: GuildContextDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> None:
    """Join an idea into another on the Ideas board: its votes and the
    feedback joined to it move there, and it is archived, its page opening
    the other. 404 for a task that is not on the board."""
    source = await resource_access.load_child(session, Task, task_id, access="write")
    await resource_access.load_child(session, Task, body.idea_task_id, access="write")
    try:
        await ideas_service.join_into(
            session, source, body.idea_task_id, by=current_user.id
        )
    except ideas_service.NotOnTheBoard:
        raise _not_an_idea() from None
    await session.commit()


async def _case_grants(guild_id: int, task_id: int) -> list[AccessGrantRead]:
    """The access grants asked for case ``task_id``, where this community is
    the operations community the grants' cases are in. Read on the system
    engine: the case's links are the platform's, grants are shared rows, and
    the reader of a case is not the approver of its grants."""
    from sqlmodel import col, select

    from app.db import cohorts
    from app.db.request_context import SystemGuild
    from app.db.session import SystemSessionLocal, set_rls_context
    from app.models.platform.access_grant import AccessGrant
    from app.models.tenant.case_grant import CaseGrant
    from app.services.platform import access_grants as access_grants_service
    from app.services.platform.intake import configured_operations_guild_id

    if await configured_operations_guild_id() != guild_id:
        return []
    async with cohorts.system_session(guild_id) as linked:
        await set_rls_context(linked, SystemGuild(guild_id, read_only=True))
        grant_ids = (
            await linked.exec(
                select(CaseGrant.grant_id).where(CaseGrant.task_id == task_id)
            )
        ).all()
        await linked.rollback()
    if not grant_ids:
        return []
    async with SystemSessionLocal() as system:
        grants = (
            await system.exec(
                select(AccessGrant)
                .where(ids_in(col(AccessGrant.id), grant_ids))
                .order_by(AccessGrant.requested_at.desc(), AccessGrant.id.desc())
            )
        ).all()
        return await access_grants_service.to_read(list(grants), system_session=system)


@router.patch(
    "/{task_id}",
    response_model=TaskRead,
    responses=refuses(
        {
            400: [
                *LINK_CODES,
                ChecklistMessages.DUPLICATE_ITEM_ID,
                ChecklistMessages.TEXT_EMPTY,
                ChecklistMessages.TOO_LONG,
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
                TaskMessages.PARENT_IS_PART,
                TaskMessages.STATUS_NOT_FOUND,
                TaskMessages.TYPE_NOT_FOUND,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                RelationshipMessages.ITEM_NOT_WRITABLE,
                RelationshipMessages.SOURCE_NOT_WRITABLE,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [
                RelationshipMessages.ENDPOINT_NOT_FOUND,
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
            ],
            409: [
                CommonMessages.DESCRIPTION_CHANGED,
                TaskMessages.AWAITING_APPROVAL,
                TaskMessages.STATUS_AT_LIMIT,
            ],
            422: [
                CalendarEventMessages.RECURRENCE_INVALID,
                ChecklistMessages.INVALID_ITEM_ID,
                CommonMessages.FIELD_CANNOT_BE_NULL,
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
                TaskMessages.INVALID_RECURRENCE_LIMIT,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def update_task(
    task_id: int,
    task_in: TaskUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ProjectsWrite,
) -> Task:
    """Change a task. A field left out stays as it is. Requires write access to
    its project."""
    task = await resource_access.load_child(session, Task, task_id, access="write")
    await tasks_service.update_task(
        session, task, task_in, user=current_user, context=guild_context
    )
    await session.commit()
    await post_commit.settle(session)
    return await _response(session, task.id)


@router.post(
    "/{task_id}/move",
    response_model=TaskRead,
    responses=refuses(
        {
            400: [
                *LINK_CODES,
                ChecklistMessages.DUPLICATE_ITEM_ID,
                ChecklistMessages.TEXT_EMPTY,
                ChecklistMessages.TOO_LONG,
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
                TaskMessages.ALREADY_IN_PROJECT,
                TaskMessages.CANNOT_MOVE_TO_TEMPLATE,
                TaskMessages.PARENT_IS_PART,
                TaskMessages.STATUS_NOT_FOUND,
                TaskMessages.TYPE_NOT_FOUND,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                InitiativeMessages.CONTENT_KEPT_IN,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
                RelationshipMessages.ITEM_NOT_WRITABLE,
                RelationshipMessages.SOURCE_NOT_WRITABLE,
            ],
            404: [
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
                RelationshipMessages.ENDPOINT_NOT_FOUND,
            ],
            409: [
                CommonMessages.DESCRIPTION_CHANGED,
                TaskMessages.AWAITING_APPROVAL,
                TaskMessages.STATUS_AT_LIMIT,
            ],
            422: [
                CalendarEventMessages.RECURRENCE_INVALID,
                ChecklistMessages.INVALID_ITEM_ID,
                CommonMessages.FIELD_CANNOT_BE_NULL,
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
                TaskMessages.INVALID_RECURRENCE_LIMIT,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def move_task(
    task_id: int,
    move_in: TaskMoveRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ProjectsWrite,
) -> Task:
    """Move a task to another project, where it starts in the default status.
    People who can't open that project are taken off it, and property values stay
    behind when it changes initiative. ``changes`` is applied once it is there.
    A task waiting on an approval stays where it is, and so does one asking
    somebody who can't open that project. Requires write access to both
    projects."""
    task = await resource_access.load_child(session, Task, task_id, access="write")
    if task.project_id == move_in.target_project_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=TaskMessages.ALREADY_IN_PROJECT,
        )
    await task_completion.refuse_waiting(session, TaskApproval.task_id == task.id)

    target_project = await resource_access.load_authorized(
        session,
        tasks_service.GOVERNING,
        move_in.target_project_id,
        current_user,
        guild_context,
        access="write",
    )
    if target_project.is_template:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=TaskMessages.CANNOT_MOVE_TO_TEMPLATE,
        )
    await resource_access.require_may_move(session, task, target_project)
    # Edit access alone takes no approver off: whoever asked, or whoever may
    # share the project, does that first.
    asked = await session.exec(
        select(TaskApproval.user_id).where(TaskApproval.task_id == task.id)
    )
    await named_people.require_readers(
        session,
        named_people.Governing.of(Tool.project, target_project),
        {user_id for user_id in asked.all() if user_id is not None},
    )

    default_status = await task_statuses_service.get_default_status(
        session, target_project.id
    )
    now = datetime.now(UTC)
    source_project = task.project
    # Its project's properties go onto the destination's of the same name and
    # type, and the rest is dropped.
    carried = await properties_service.lift_values(
        session, "task", [task.id], Tool.project.value, target_project.id
    )
    task.project_id = target_project.id
    task.task_type_id = await task_types_service.type_for_move(
        session, task.task_type_id, target_project.id
    )
    task.task_status_id = default_status.id  # ty: ignore[invalid-assignment] — persisted row, id is set
    task.task_status = default_status
    task.position = 0
    task.updated_at = now
    await sync_completed_at(session, task, default_status.category, now=now)
    session.add(task)
    await column_limits.refuse_full_columns(
        session, guild_context, target_project.id, [task]
    )

    # If the move crosses initiative boundaries, drop property values —
    # their definitions belong to the old initiative and can't resolve in
    # the new one.
    if source_project.initiative_id != target_project.initiative_id:
        await properties_service.drop_values(session, "task", [task.id], moved=True)
        await tags_service.moved(session, "task", [task.id])
    await session.flush()
    session.add_all(carried)
    # Only those who can open the destination stay assigned.
    await task_creation_service.set_task_assignees(
        session,
        task,
        [assignee.id for assignee in task.assignees],
        project=target_project,
        carried=True,
    )
    # The files the task and its conversation show are kept for the
    # destination's initiative.
    comments = await session.exec(select(Comment).where(said_on("task", task.id)))
    await attachments_service.claim_uploads(
        session, task, *comments.all(), carried=True
    )
    # What the move is sent with is written once the task is there, and then
    # the task meets what its page in the destination requires.
    retyped = (
        await tasks_service.apply_update(
            session,
            task,
            target_project,
            move_in.changes,
            user=current_user,
            context=guild_context,
        )
        if move_in.changes is not None
        else []
    )
    await required_fields.refuse_missing(session, guild_context, task, *retyped)

    tasks_service.touch_project(source_project, now)
    tasks_service.touch_project(target_project, now)
    await session.commit()
    await post_commit.settle(session)
    return await _response(session, task.id)


@router.post(
    "/{task_id}/duplicate",
    response_model=TaskRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            409: [TaskMessages.AWAITING_APPROVAL, TaskMessages.STATUS_AT_LIMIT],
        }
    ),
)
async def duplicate_task(
    task_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ProjectsWrite,
) -> Task:
    """Copy the task beside itself, at the end of its project, as
    "<title> (Copy)", with its assignees, tags, links, properties and who it
    asks to approve it, asked by whoever copies it; its checklist starts
    unticked, nobody's answer comes along, and a copy that is done asks
    nobody."""
    task = await resource_access.load_child(session, Task, task_id, access="write")
    # The copy stays in the project, whose sharing is already committed, so
    # who it may name is asked of the copy's own assignees alone.
    keep = await named_people.readers(
        session,
        named_people.Governing.of(Tool.project, task.project),
        {assignee.id for assignee in task.assignees},
    )
    (copy,) = await task_creation_service.copy_tasks(
        session, [task], task.project, assignees=keep
    )
    await column_limits.refuse_full_columns(
        session, guild_context, task.project_id, [copy]
    )
    tasks_service.touch_project(task.project, datetime.now(UTC))
    await session.commit()
    return await _response(session, copy.id)


@router.delete(
    "/{task_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            409: [TaskMessages.AWAITING_APPROVAL],
        }
    ),
)
async def delete_task(
    task_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    scope: OccurrenceScope | None = Query(default=None),
) -> None:
    """Trash the task. For a repeating one, ``this`` skips it so the series
    goes on (trashing it when the series has no more), ``following`` (the
    default) trashes it and so ends the repeat, and ``all`` trashes every
    other task of the series too."""
    task = await resource_access.load_child(session, Task, task_id, access="write")
    await tasks_service.delete_task(
        session, task, user=current_user, context=guild_context, scope=scope
    )
    await session.commit()


@router.put(
    "/{task_id}/approval",
    response_model=TaskRead,
    responses=refuses(
        {
            403: [
                CommentMessages.COMMENTS_DISABLED,
                CommentMessages.LOCKED,
                CommentMessages.PERMISSION_DENIED,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [KindMessages.NOT_FOUND],
            422: [PluginMessages.REFERENCE_UNKNOWN],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def answer_approval(
    task_id: int,
    answer_in: TaskApprovalAnswer,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> Task:
    """Answer the approval this task asks of you, until it is done. Read access
    to its project suffices: answering is not editing the task. A comment is
    posted on the task."""
    task = await resource_access.load_child(session, Task, task_id)
    await task_approvals.answer(session, task, current_user.id, answer_in.answer)
    if answer_in.comment:
        await comments_service.create_comment(
            session,
            author=current_user,
            guild_id=guild_context.guild_id,
            content=answer_in.comment,
            subject=("task", task.id),
        )
    await session.commit()
    await post_commit.settle(session)
    return await _response(session, task.id)


@router.post(
    "/{task_id}/skip",
    response_model=TaskRead,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            409: [TaskMessages.AWAITING_APPROVAL],
            422: [TaskMessages.NOT_REPEATING, TaskMessages.NO_LATER_OCCURRENCE],
        }
    ),
)
async def skip_task(
    task_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ProjectsWrite,
) -> Task:
    """Move a repeating task on to its next occurrence without completing it."""
    task = await resource_access.load_child(session, Task, task_id, access="write")
    if not task.recurrence:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=TaskMessages.NOT_REPEATING,
        )
    now = datetime.now(UTC)
    if not await task_series.skip(
        session,
        task,
        now=now,
        # An installed plug-in has no zone of its own; a rolling repeat it skips
        # counts days in UTC.
        user_timezone=current_user.timezone if current_user is not None else None,
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=TaskMessages.NO_LATER_OCCURRENCE,
        )
    tasks_service.touch_project(task.project, now)
    await session.commit()
    return await _response(session, task.id)


@router.post(
    "/reorder",
    response_model=ItemList[TaskRead],
    responses=refuses(
        {
            400: [TaskMessages.PROJECT_MISMATCH, TaskMessages.STATUS_NOT_FOUND],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            409: [TaskMessages.AWAITING_APPROVAL, TaskMessages.STATUS_AT_LIMIT],
        }
    ),
)
async def reorder_tasks(
    reorder_in: TaskReorderRequest,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> ItemList[Any]:
    """Set the status and position of several tasks of one project. Requires
    write access to the project."""
    if not reorder_in.items:
        return ItemList(items=[])

    project = await resource_access.load_authorized(
        session,
        tasks_service.GOVERNING,
        reorder_in.project_id,
        current_user,
        guild_context,
        access="write",
    )

    task_ids = [item.id for item in reorder_in.items]
    tasks_stmt = (
        select(Task)
        .where(ids_in(Task.id, task_ids))
        .options(selectinload(Task.assignees), selectinload(Task.task_status))
    )
    tasks_result = await session.exec(tasks_stmt)
    tasks = tasks_result.all()
    task_map = {task.id: task for task in tasks}

    missing_ids = set(task_ids) - set(task_map.keys())
    if missing_ids:
        raise KINDS["task"].not_found()

    now = datetime.now(UTC)
    status_cache: dict[int, TaskStatus] = {}
    entering = [
        task_map[item.id]
        for item in reorder_in.items
        if item.task_status_id != task_map[item.id].task_status_id
    ]
    for item in reorder_in.items:
        task = task_map[item.id]
        previous_status_category = (
            task.task_status.category if task.task_status else None
        )
        if task.project_id != reorder_in.project_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=TaskMessages.PROJECT_MISMATCH,
            )

        if item.task_status_id != task.task_status_id:
            status_obj = status_cache.get(item.task_status_id)
            if status_obj is None:
                status_obj = await task_statuses_service.get_project_status(
                    session,
                    status_id=item.task_status_id,
                    project_id=reorder_in.project_id,
                )
                if status_obj is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=TaskMessages.STATUS_NOT_FOUND,
                    )
                status_cache[item.task_status_id] = status_obj
            task.task_status_id = status_obj.id  # ty: ignore[invalid-assignment] — persisted row, id is set
            task.task_status = status_obj

        task.position = item.position
        task.updated_at = now
        await sync_completed_at(
            session,
            task,
            task.task_status.category if task.task_status else None,
            now=now,
        )
        session.add(task)
        await task_series.advance_recurrence_if_needed(
            session,
            task,
            previous_status_category=previous_status_category,
            now=now,
            user_timezone=current_user.timezone,
        )

    await column_limits.refuse_full_columns(
        session, guild_context, reorder_in.project_id, entering
    )

    # Renumber the project's tasks if any moved task collided with a neighbor;
    # collects ids the rebalance touched so they're returned to the client
    # alongside the explicitly-moved tasks (rebalanced tasks keep updated_at).
    moved_positions = {item.id: item.position for item in reorder_in.items}
    rebalanced_ids = set(
        await _rebalance_if_needed(session, reorder_in.project_id, moved_positions)
    )

    tasks_service.touch_project(project, now)
    await session.commit()
    return ItemList(
        items=await task_queries.load_tasks(
            session, list(set(task_ids) | rebalanced_ids)
        )
    )


class ArchiveDoneResponse(BaseModel):
    archived_count: int


@router.post(
    "/archive-done",
    response_model=ArchiveDoneResponse,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def archive_done_tasks(
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    project_id: int = Query(..., description="Project to archive done tasks from"),
    task_status_id: int | None = Query(
        default=None, description="Specific done status to archive (optional)"
    ),
) -> ArchiveDoneResponse:
    """Archive every live task in a 'done' status of a project, as archiving
    each one would, under one stamp."""
    project = await resource_access.load_authorized(
        session,
        tasks_service.GOVERNING,
        project_id,
        current_user,
        guild_context,
        access="write",
    )
    statement = (
        select(Task)
        .join(Task.task_status)
        .where(
            Task.project_id == project_id,
            Task.archived_at.is_(None),
            TaskStatus.category == TaskStatusCategory.done,
        )
    )
    if task_status_id is not None:
        statement = statement.where(Task.task_status_id == task_status_id)
    tasks = (await session.exec(statement)).all()
    if not tasks:
        return ArchiveDoneResponse(archived_count=0)

    tasks_service.touch_project(
        project, await archive_service.archive_entities(session, tasks)
    )
    await session.commit()
    return ArchiveDoneResponse(archived_count=len(tasks))


@router.patch(
    "/{task_id}/checklist/{item_id}",
    response_model=ItemList[ChecklistItem],
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [ChecklistMessages.ITEM_NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
)
async def toggle_checklist_item(
    task_id: int,
    item_id: str,
    toggle_in: ChecklistItemToggle,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ProjectsWrite,
) -> ItemList[ChecklistItem]:
    """Tick or untick one checklist item.

    Only that item is written, so two people ticking different items at once both land.
    Adding, renaming, reordering and deleting go through ``PATCH /tasks/{task_id}`` with
    the whole list.
    """
    task = await resource_access.load_child(session, Task, task_id, access="write")
    now = datetime.now(UTC)
    result = await session.exec(
        checklist_service.toggle_statement(),
        params=checklist_service.toggle_params(
            task_id=task.id,
            item_id=item_id,
            done=toggle_in.done,
            now=now,
        ),
    )
    row = result.one_or_none()
    if row is None:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ChecklistMessages.ITEM_NOT_FOUND,
        )

    tasks_service.touch_project(task.project, now)
    await session.commit()
    # The statement wrote behind the ORM's back, so the loaded row is stale.
    session.expire(task)
    return ItemList(items=checklist_service.read(row[0]))


@router.post(
    "/{task_id}/checklist/{item_id}/promote",
    response_model=TaskRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                *LINK_CODES,
                ChecklistMessages.DUPLICATE_ITEM_ID,
                ChecklistMessages.ITEM_UNTITLED,
                ChecklistMessages.TEXT_EMPTY,
                ChecklistMessages.TOO_LONG,
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
                TaskMessages.PARENT_IS_PART,
                TaskMessages.STATUS_NOT_FOUND,
                TaskMessages.TYPE_NOT_FOUND,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
                RelationshipMessages.ITEM_NOT_WRITABLE,
                RelationshipMessages.SOURCE_NOT_WRITABLE,
            ],
            404: [
                ChecklistMessages.ITEM_NOT_FOUND,
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
                RelationshipMessages.ENDPOINT_NOT_FOUND,
            ],
            409: [
                ChecklistMessages.ITEM_CHANGED,
                TaskMessages.AWAITING_APPROVAL,
                TaskMessages.STATUS_AT_LIMIT,
            ],
            422: [
                CalendarEventMessages.RECURRENCE_INVALID,
                ChecklistMessages.INVALID_ITEM_ID,
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
                TaskMessages.INVALID_RECURRENCE_LIMIT,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def promote_checklist_item(
    task_id: int,
    item_id: str,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ProjectsWrite,
) -> Task:
    """Make one checklist item a task of its own, part of this one.

    The new task is in the same project, titled with the item's words (in a
    done column if the item was ticked), and the item leaves the checklist:
    the task is where the work is tracked from now on. A line that names
    people or things, or runs past a title's length, keeps its whole words in
    the new task's description.
    """
    parent = await resource_access.load_child(session, Task, task_id, access="write")
    required = await required_fields.required_of(session, guild_context, parent)
    item = next(
        (each for each in parent.checklist or [] if each.get("id") == item_id), None
    )
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ChecklistMessages.ITEM_NOT_FOUND,
        )
    line = str(item.get("text", ""))
    title, shortened = task_hierarchy.title_from_line(line)
    if not title:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ChecklistMessages.ITEM_UNTITLED,
        )
    landing = None
    if item.get("done"):
        landing = task_statuses_service.first_by_category_preference(
            await task_statuses_service.list_statuses(session, parent.project_id),
            task_statuses_service.CATEGORY_FALLBACK[TaskStatusCategory.done],
        )
    task_in = TaskCreate(
        title=title,
        description=line if shortened else None,
        project_id=parent.project_id,
        task_status_id=landing.id if landing else None,
        parent_task_id=parent.id,
    )
    task = await task_creation_service.insert_task(
        session, task_in, current_user, guild_context
    )

    now = datetime.now(UTC)
    removed = await session.exec(
        checklist_service.remove_statement(),
        params=checklist_service.remove_params(task_id=parent.id, item=item, now=now),
    )
    if removed.one_or_none() is None:
        # Ticked, reworded or removed since it was read: the task made from it
        # would say something the list no longer does.
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=ChecklistMessages.ITEM_CHANGED,
        )
    # The statement wrote behind the ORM's back, so the loaded row is stale.
    await session.refresh(parent, ["checklist"])
    await required_fields.refuse_emptied(session, required)
    await session.commit()
    session.expire(parent)
    return await _response(session, task.id)


# AI Generation endpoints
@router.post(
    "/{task_id}/ai/checklist",
    response_model=GenerateChecklistResponse,
    dependencies=[AIRequestDep],
    responses=refuses(
        {
            400: AI_SETUP_CODES,
            402: [AIMessages.NO_CREDITS],
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            429: [AIMessages.BUSY],
            502: AI_PROVIDER_CODES,
        }
    ),
)
async def generate_task_checklist(
    task_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> GenerateChecklistResponse:
    """Suggest checklist steps for a task."""
    task = await resource_access.load_child(session, Task, task_id, access="write")
    project = task.project

    await ai_generation_service.record_request(
        session,
        user=current_user,
        guild_id=guild_context.guild_id,
        purpose="checklist",
        target_type="task",
        target_id=task.id,
        initiative_id=project.initiative_id,
    )

    items, context = await ai_generation_service.generate_checklist(
        session, current_user, guild_context.guild_id, task
    )
    return GenerateChecklistResponse(
        items=items,
        comments_read=context.comments_read,
        comments_total=context.comments_total,
    )


@router.post(
    "/{task_id}/ai/description",
    response_model=GenerateDescriptionResponse,
    dependencies=[AIRequestDep],
    responses=refuses(
        {
            400: AI_SETUP_CODES,
            402: [AIMessages.NO_CREDITS],
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            429: [AIMessages.BUSY],
            502: AI_PROVIDER_CODES,
        }
    ),
)
async def generate_task_description(
    task_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> GenerateDescriptionResponse:
    """Generate AI-powered description for a task."""
    task = await resource_access.load_child(session, Task, task_id, access="write")
    project = task.project

    await ai_generation_service.record_request(
        session,
        user=current_user,
        guild_id=guild_context.guild_id,
        purpose="description",
        target_type="task",
        target_id=task.id,
        initiative_id=project.initiative_id,
    )

    description, context = await ai_generation_service.generate_description(
        session, current_user, guild_context.guild_id, task
    )
    return GenerateDescriptionResponse(
        description=description,
        comments_read=context.comments_read,
        comments_total=context.comments_total,
    )
