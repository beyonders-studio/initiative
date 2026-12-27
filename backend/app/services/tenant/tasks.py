"""Changing a task and putting one in the trash: what its single routes and
the bulk ones write, row by row.

Nothing here commits, so a caller can write many tasks in one transaction.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access
from app.core.errors import CodedError
from app.core.messages import TaskMessages
from app.db.guild_standing import ActorContext
from app.models.platform.user import User
from app.models.tenant.project import Project
from app.models.tenant.task import Task
from app.schemas.recurrence import OccurrenceScope, validate_task_recurrence
from app.schemas.tenant.task import TaskUpdate
from app.services import notifications as notifications_service
from app.services.platform import ideas as ideas_service
from app.services.tenant import attachments as attachments_service
from app.services.tenant import (
    column_limits,
    overwrites,
    required_fields,
    task_approvals,
    task_hierarchy,
    task_series,
)
from app.services.tenant import descriptions as descriptions_service
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service
from app.services.tenant import task_checklist as checklist_service
from app.services.tenant import task_creation as task_creation_service
from app.services.tenant import task_statuses as task_statuses_service
from app.services.tenant.soft_delete import trash
from app.services.tenant.task_completion import sync_completed_at

#: A task has no sharing of its own: it is reached through its project, at the
#: project's level. Which tool that is comes from the registry entry the
#: ``tasks`` policy is rendered from, so the routes and the policy cannot
#: disagree about a task's parent.
GOVERNING = resource_access.governing_tool("tasks")


def touch_project(project: Project, now: datetime) -> None:
    """Bump a project's updated_at so task activity surfaces in 'sort by updated'."""
    project.updated_at = now


async def writable_series(
    session: AsyncSession,
    task: Task,
    user: User | None,
    context: ActorContext,
) -> list[Task]:
    """Every other task of the task's series, once the caller may change each."""
    series = await task_series.others(session, task)
    for project in {member.project_id: member.project for member in series}.values():
        resource_access.authorize(
            GOVERNING, project, user, context=context, access="write"
        )
    return series


async def update_task(
    session: AsyncSession,
    task: Task,
    changes: TaskUpdate,
    *,
    user: User | None,
    context: ActorContext,
) -> Task:
    """Write ``changes`` to ``task`` (:func:`apply_update`), which then meets
    what its page requires."""
    previous_type = task.task_type_id
    required = await required_fields.required_of(session, context, task)
    retyped = await apply_update(
        session, task, task.project, changes, user=user, context=context
    )
    # A task given another type meets what that type's page requires, as does
    # each task of its series the edit gave the type too; any other edit only
    # keeps what it held.
    if task.task_type_id != previous_type:
        await required_fields.refuse_missing(session, context, task, *retyped)
    else:
        await required_fields.refuse_emptied(session, required)
    return task


async def apply_update(
    session: AsyncSession,
    task: Task,
    project: Project,
    changes: TaskUpdate,
    *,
    user: User | None,
    context: ActorContext,
) -> list[Task]:
    """Write ``changes`` to ``task``, in ``project``, in the session's
    transaction: what an update commits, and what a move sends with the task.
    Returns the other tasks of its series it gave its new type. The pictures
    its description let go of are released once it lands."""
    update_data = changes.model_dump(exclude_unset=True)
    if update_data.get("recurrence", task.recurrence) is None:
        update_data.setdefault("recurrence_limit", None)
    try:
        validate_task_recurrence(
            rule=update_data.get("recurrence", task.recurrence),
            strategy=update_data.get("recurrence_strategy") or task.recurrence_strategy,
            limit=update_data.get("recurrence_limit", task.recurrence_limit),
            due=update_data.get("due_date", task.due_date),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail=TaskMessages.INVALID_RECURRENCE_LIMIT
        ) from exc
    if "description_base" in update_data:
        await overwrites.refuse_written_over(
            session, task, "description", update_data.pop("description_base")
        )
    assignee_ids = update_data.pop("assignee_ids", None)
    adding = update_data.pop("add_assignee_ids", None)
    removing = update_data.pop("remove_assignee_ids", None)
    relative = adding is not None or removing is not None
    if relative:
        # What the task's series compares and carries; the task itself is
        # written as the change (below).
        current = [assignee.id for assignee in task.assignees]
        taken_off = set(removing or [])
        assignee_ids = [
            person
            for person in dict.fromkeys([*current, *(adding or [])])
            if person not in taken_off
        ]
    asking = update_data.pop("add_approver_ids", None)
    taking_off = update_data.pop("remove_approval_ids", None)
    update_data.pop("tags", None)
    update_data.pop("properties", None)
    update_data.pop("merge_properties", None)
    checklist_sent = update_data.pop("checklist", None) is not None
    picked_in = update_data.pop("tz", None)
    scope = update_data.pop("scope", None)
    parent_sent = "parent_task_id" in update_data
    parent_task_id = update_data.pop("parent_task_id", None)
    before = (
        await task_series.values_of(session, task)
        if task.recurrence or task.series_id
        else None
    )
    previous_start = task.due_date or task.start_date
    previous_repeat = (task.recurrence, task.recurrence_shift, task.recurrence_strategy)
    previous_title = task.title
    previous_description = task.description
    previous_status_category = task.task_status.category if task.task_status else None
    new_status_id = update_data.pop("task_status_id", None)
    status_category = update_data.pop("status_category", None)
    new_type_id = update_data.pop("task_type_id", None)
    if new_type_id is not None and new_type_id != task.task_type_id:
        task.task_type_id = await task_creation_service.resolve_type(
            session, project_id=task.project_id, task_type_id=new_type_id
        )

    if (
        new_status_id is None
        and status_category is not None
        and status_category != previous_status_category
    ):
        landing = task_statuses_service.first_by_category_preference(
            await task_statuses_service.list_statuses(session, task.project_id),
            task_statuses_service.CATEGORY_FALLBACK[status_category],
        )
        if landing is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=TaskMessages.STATUS_NOT_FOUND,
            )
        new_status_id = landing.id

    if new_status_id is not None and new_status_id != task.task_status_id:
        selected_status = await task_statuses_service.get_project_status(
            session,
            status_id=new_status_id,
            project_id=task.project_id,
        )
        if selected_status is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=TaskMessages.STATUS_NOT_FOUND,
            )
        task.task_status_id = selected_status.id  # ty: ignore[invalid-assignment] — persisted row, id is set
        task.task_status = selected_status
        await column_limits.refuse_full_columns(
            session, context, task.project_id, [task]
        )

    for field, value in update_data.items():
        if field == "recurrence" or (field == "recurrence_strategy" and value is None):
            continue
        setattr(task, field, value)
    task_series.repeat_edited(
        task,
        update_data.get("recurrence", ...),
        previous_start=previous_start,
        tz=picked_in,
        scope=scope,
    )
    if {"recurrence", "recurrence_limit", "due_date"}.intersection(update_data):
        try:
            await task_series.reschedule_hourly(
                session,
                task,
                user_timezone=user.timezone if user is not None else picked_in,
                due_sent="due_date" in update_data,
                rule_changed=bool(
                    {"recurrence", "recurrence_limit"}.intersection(update_data)
                ),
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail=TaskMessages.INVALID_RECURRENCE_LIMIT
            ) from exc
    if checklist_sent:
        task.checklist = checklist_service.normalize(
            changes.checklist or [], existing=task.checklist
        )
    series: list[Task] = []
    if before is not None:
        after, moved = task_series.edited(
            task,
            before,
            scope=scope,
            assignee_ids=assignee_ids,
            tag_ids=None
            if changes.tags is None
            else await tags_service.kept_tag_ids(
                session,
                tags_service.TAG_LINKS["task"],
                task.id,
                [entry.tag_id for entry in changes.tags],
            ),
        )
    start = task.due_date or task.start_date
    if previous_repeat != (
        task.recurrence,
        task.recurrence_shift,
        task.recurrence_strategy,
    ) or (start != previous_start and scope != "this"):
        task.recurrence_anchor, task.recurrence_anchor_count = (
            task_series.anchor_from_dates(task)
        )
    if before is not None and scope == "all":
        series = await writable_series(session, task, user, context)
    now = datetime.now(UTC)
    task.updated_at = now
    if taking_off:
        await task_approvals.take_off(
            session,
            task,
            taking_off,
            project=project,
            user_id=user.id if user is not None else None,
        )
    await sync_completed_at(
        session, task, task.task_status.category if task.task_status else None, now=now
    )
    # After the task's done-ness is settled: asking of a task that is done
    # is refused, and of one this edit takes out of done is not.
    if asking:
        await task_approvals.ask(
            session,
            task,
            asking,
            project=project,
            asked_by=await notifications_service.author_of(session, context, user),
        )

    new_assignee_ids: list[int] = []
    if relative:
        # Who this request put on the task, rather than whoever is on it now
        # and wasn't when it was read: another change may have added them.
        new_assignee_ids = await task_creation_service.change_task_assignees(
            session,
            task,
            add=adding or [],
            remove=removing or [],
            project=project,
        )
    elif assignee_ids is not None:
        existing_assignee_ids = {assignee.id for assignee in task.assignees}
        await task_creation_service.set_task_assignees(
            session, task, assignee_ids, project=project
        )
        new_assignee_ids = [
            assignee.id
            for assignee in task.assignees
            if assignee.id not in existing_assignee_ids
        ]

    if new_assignee_ids:
        assigned_by = await notifications_service.author_of(session, context, user)
        await notifications_service.notify_assigned(
            session,
            task,
            new_assignee_ids,
            assigned_by=assigned_by,
            project_name=project.name,
        )

    # Replace tags/properties when the client sent them (PATCH semantics:
    # absent/None = leave unchanged; a list = replace-all). Both services
    # mutate the session without committing; roll back on validation errors.
    revalued: set[int] = set()
    try:
        if changes.tags is not None:
            spec = tags_service.TAG_LINKS["task"]
            held = (
                await tags_service.held_values(session, spec, task.id) if series else {}
            )
            await tags_service.set_entity_tags(
                session,
                spec,
                guild_id=context.guild_id,
                entity_id=task.id,
                tags=changes.tags,
            )
            # The tags the task kept whose value changed, which an edit of
            # the whole series gives the rest of it; written first, as the
            # session does not autoflush.
            if series:
                await session.flush()
                revalued = {
                    tag_id
                    for tag_id, value in (
                        await tags_service.held_values(session, spec, task.id)
                    ).items()
                    if held.get(tag_id, value) != value
                }
        await properties_service.write_on_update(
            session, task, changes.properties, merge=changes.merge_properties
        )
        if parent_sent:
            await task_hierarchy.set_parent(
                session, task, parent_task_id, user_id=context.user_id
            )
    except HTTPException, CodedError:
        await session.rollback()
        raise
    retyped: list[Task] = []
    if series:
        retyped = [
            member for member in series if member.task_type_id != task.task_type_id
        ]
        await task_series.apply_to_others(
            session,
            task,
            series,
            after,
            moved,
            now=now,
            author_id=user.id if user is not None else None,
            revalued=revalued,
        )
    # Once the task has everything this edit gives it, so a completion's next
    # task is copied from what was saved.
    await task_series.advance_recurrence_if_needed(
        session,
        task,
        previous_status_category=previous_status_category,
        now=now,
        # An installed plug-in has no zone of its own: a rolling recurrence it
        # completes counts days in the zone its edit names, or UTC.
        user_timezone=user.timezone if user is not None else picked_in,
    )

    let_go: set[str] = set()
    if task.description != previous_description:
        await descriptions_service.description_saved(
            session,
            task,
            previous=previous_description,
            author=user,
        )
        # An installed plug-in does not manage the community's uploads; a picture
        # its edit took out of the description stays for a person to clear.
        if user is not None:
            let_go = attachments_service.upload_urls_in_markdown(
                previous_description
            ) - attachments_service.upload_urls_in_markdown(task.description)
    if task.title != previous_title or task.description != previous_description:
        await ideas_service.fill_category(session, task)
    await attachments_service.claim_uploads(session, task)
    touch_project(project, now)
    attachments_service.release_after_commit(
        session, context.guild_id, let_go, pasted_only=True
    )
    return [member for member in retyped if member.task_type_id == task.task_type_id]


async def delete_task(
    session: AsyncSession,
    task: Task,
    *,
    user: User | None,
    context: ActorContext,
    scope: OccurrenceScope | None = None,
) -> None:
    """Trash the task. For a repeating one, ``this`` skips it so the series
    goes on (trashing it when the series has no more), ``following`` (the
    default) trashes it and so ends the repeat, and ``all`` trashes every
    other task of the series too."""
    project = task.project
    now = datetime.now(UTC)
    skipped = (
        scope == "this"
        and bool(task.recurrence)
        and await task_series.skip(
            session,
            task,
            now=now,
            user_timezone=user.timezone if user is not None else None,
        )
    )
    if not skipped:
        series = (
            await writable_series(session, task, user, context)
            if scope == "all"
            else []
        )
        for doomed in [task, *series]:
            await trash(session, doomed, deleted_by_user_id=context.user_id)
    touch_project(project, now)
