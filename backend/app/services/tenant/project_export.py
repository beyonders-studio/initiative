"""Build a self-contained JSON export for a single project.

The output is a :class:`ProjectExportEnvelope` that references tags, task
statuses, properties, and users by string keys (name / handle) rather than
integer IDs so it can be imported on a different Initiative instance.

Tasks carry what was said on them and what they point at: comments (as
text plus the author's handle and display name — never an id), and the edges
between tasks, named by ``external_ref`` so the far end resolves after both
ends have been restored. Both are optional fields, so an older reader that
does not know them ignores them and the version does not move.

A mention in a description or a comment names its person the same way: the
``@[Name](id)`` the app stores is written as ``@<handle>`` and the handle is
listed in ``mention_handles``, so the restore links it to whoever that handle
is there (``import_engine.mentions``). A reference to another thing —
``#task[Title](41)`` — is written with the ref it had in place of its id,
``#task[Title](task:41)``, and the restore points it at whatever that became
(``import_engine.references``).

Out of scope (see plan): files, attachments, project-role permissions,
bookmarks, recents. Those would extend the schema under a future
``schema_version`` bump.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.relationships import DEPENDENCIES, RelationshipType, node_of
from app.core.search import SearchEntityType
from app.core.tools import Tool
from app.core.user_display import display_name, handle_of
from app.core.version import get_version
from app.db.query import ids_in
from app.db.session import routed_tools
from app.models.platform.user_profile_view import MemberProfile
from app.models.tenant.comment import Comment, in_thread, said_on
from app.models.tenant.project import Project
from app.models.tenant.property import PropertyDefinition, PropertyType
from app.models.tenant.relationship import EntityRelationship
from app.models.tenant.tag import Tag
from app.models.tenant.task import Task, TaskApproval, TaskStatus
from app.schemas.tenant.import_envelopes import EnvelopeLink, EnvelopePropertyValue
from app.schemas.tenant.project_export import (
    ProjectExportChecklistItem,
    ProjectExportComment,
    ProjectExportEnvelope,
    ProjectExportLayout,
    ProjectExportProject,
    ProjectExportPropertyDefinition,
    ProjectExportTag,
    ProjectExportTask,
    ProjectExportTaskStatus,
    ProjectExportTaskType,
)
from app.schemas.tenant.tag import annotated_tags
from app.services.export.property_values import (
    exported_properties,
    plain_tags,
    portable_summaries,
)
from app.services.import_engine.mentions import (
    detach_markdown_mentions,
    load_mention_handles,
    markdown_mention_ids,
)
from app.services.import_engine.references import detach_markdown_references
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service
from app.services.tenant import task_types as task_types_service
from app.services.tenant import tool_layouts as tool_layouts_service
from app.services.tenant.layout_community import carry_community


async def build_project_export(
    session: AsyncSession,
    project: Project,
    *,
    exported_by_handle: str | None = None,
    source_instance_url: str | None = None,
    source_guild_id: int | None = None,
) -> ProjectExportEnvelope:
    """Serialize ``project`` and its tasks to an envelope.

    ``project`` is the row the export loaded and authorized, with its task
    statuses (``project_grants.get_project_hydrated``); its tasks are read
    here.
    """
    project_tasks = list(
        await session.exec(
            select(Task)
            .where(Task.project_id == project.id)
            .options(
                selectinload(Task.assignees),
                selectinload(Task.approvals).joinedload(TaskApproval.approver),
            )
            .order_by(Task.position, Task.id)
        )
    )
    await tags_service.annotate_tags(session, [project])
    await properties_service.annotate_properties(session, [project])
    await tags_service.annotate_tags(session, project_tasks)
    await properties_service.annotate_properties(session, project_tasks)

    task_ids = [task.id for task in project_tasks if task.id is not None]
    comments_by_task = await _load_comments(session, "task", task_ids)
    links_by_task = await load_links(
        session, SearchEntityType.task, task_ids, targets=_LINKABLE_TARGETS
    )
    # Everybody a description or a comment mentions, read once for the whole
    # project rather than once per body.
    mention_handles = await load_mention_handles(
        session,
        set().union(
            *(markdown_mention_ids(task.description) for task in project_tasks),
            *(
                markdown_mention_ids(comment.body)
                for comments in comments_by_task.values()
                for comment in comments
            ),
        ),
    )
    for comments in comments_by_task.values():
        for comment in comments:
            body, comment.mention_handles = detach_markdown_mentions(
                comment.body, mention_handles
            )
            comment.body = detach_markdown_references(body) or ""

    # Project-level tag set
    project_tags: list[ProjectExportTag] = []
    seen_tag_names: set[str] = set()
    for tag in plain_tags(project):
        if tag.name in seen_tag_names:
            continue
        seen_tag_names.add(tag.name)
        project_tags.append(ProjectExportTag(name=tag.name, color=tag.color))

    # Per-project task statuses
    statuses_sorted = sorted(project.task_statuses or [], key=lambda s: s.position)
    statuses = [
        ProjectExportTaskStatus(
            name=s.name,
            category=s.category,
            position=s.position,
            color=s.color,
            icon=s.icon,
            is_default=s.is_default,
        )
        for s in statuses_sorted
    ]

    # Tasks (and gather property-definition references along the way, from
    # the project's own values first)
    tasks: list[ProjectExportTask] = []
    referenced_property_ids = {
        summary.property_id for summary in portable_summaries(project)
    }
    status_names = {s.id: s.name for s in statuses_sorted}
    project_types = await task_types_service.list_types(session, project.id)
    type_names = {t.id: t.name for t in project_types}
    for task in project_tasks:
        referenced_property_ids.update(
            summary.property_id for summary in portable_summaries(task)
        )
        properties = [
            EnvelopePropertyValue(**value) for value in exported_properties(task)
        ]

        checklist = [
            ProjectExportChecklistItem(
                text=item.get("text", ""), done=bool(item.get("done"))
            )
            for item in (task.checklist or [])
            if item.get("text")
        ]

        task_tags: list[ProjectExportTag] = []
        seen_task_tags: set[str] = set()
        for tag in plain_tags(task):
            if tag.name not in seen_task_tags:
                seen_task_tags.add(tag.name)
                task_tags.append(ProjectExportTag(name=tag.name, color=tag.color))

        assignee_handles = [handle_of(u) for u in (task.assignees or [])]
        assignee_names = [display_name(u) for u in (task.assignees or [])]
        # One who has left names nobody to ask.
        approvers = [a.approver for a in task.approvals if a.approver is not None]

        status_name = status_names.get(task.task_status_id) or _fallback_status_name(
            statuses_sorted
        )

        description, described = detach_markdown_mentions(
            task.description, mention_handles
        )
        carry, carry_described = await _portable_carry(
            session, task.recurrence_carry, mention_handles, type_names
        )
        tasks.append(
            ProjectExportTask(
                title=task.title,
                description=detach_markdown_references(description),
                priority=task.priority,
                start_date=task.start_date,
                due_date=task.due_date,
                recurrence=task.recurrence,
                recurrence_shift=task.recurrence_shift,
                recurrence_anchor=task.recurrence_anchor,
                recurrence_anchor_count=task.recurrence_anchor_count,
                recurrence_strategy=task.recurrence_strategy,
                recurrence_occurrence_count=task.recurrence_occurrence_count,
                recurrence_limit=task.recurrence_limit,
                series=task.series_id,
                recurrence_carry=carry,
                position=task.position,
                archived_at=task.archived_at,
                completed_at=task.completed_at,
                status_name=status_name,
                type_name=type_names.get(task.task_type_id),
                tags=task_tags,
                assignee_handles=assignee_handles,
                assignee_names=assignee_names,
                approver_handles=[handle_of(person) for person in approvers],
                approver_names=[display_name(person) for person in approvers],
                checklist=checklist,
                properties=properties,
                created_at=task.created_at,
                updated_at=task.updated_at,
                external_ref=task_ref(task.id),
                links=links_by_task.get(task.id, []),
                comments=comments_by_task.get(task.id, []),
                mention_handles=list(dict.fromkeys(described + carry_described)),
            )
        )

    # The project's own properties are what a layout can name besides those
    # a value names. Each one exported is written at its place in the
    # envelope, which is how a layout names it.
    definitions = {
        **{
            definition.id: definition
            for definition in await session.exec(
                select(PropertyDefinition)
                .where(properties_service.owned_by(Tool.project.value, project.id))
                .order_by(PropertyDefinition.position, PropertyDefinition.id)
            )
        },
        **await properties_service.load_definitions_by_ids(
            session, referenced_property_ids
        ),
    }
    property_places: dict[int, int] = {}

    def property_place(property_id: int) -> int | None:
        if property_id not in definitions:
            return None
        return property_places.setdefault(property_id, len(property_places) + 1)

    for property_id in sorted(referenced_property_ids):
        property_place(property_id)
    # The project's properties go with it whether or not anything holds it.
    for property_id, definition in definitions.items():
        if definition.owner == Tool.project.value:
            property_place(property_id)
    status_places = {s.id: place for place, s in enumerate(statuses_sorted, start=1)}
    type_places = {t.id: place for place, t in enumerate(project_types, start=1)}
    people = frozenset(
        property_id
        for property_id, definition in definitions.items()
        if definition.type == PropertyType.user_reference
    )
    layout_rows = await tool_layouts_service.list_rows(
        session,
        tool_layouts_service.Target(Tool.project, project.id, project.initiative_id),
    )
    ordered = sorted(
        layout_rows,
        key=lambda row: (row.kind, type_places.get(row.task_type_id or 0, 0)),
    )
    # The community's tags, people and plug-ins they name go by name, each at
    # its place in the lists written beside them (``layout_community``).
    laid_out, community = await carry_community(
        session,
        [row.definition for row in ordered],
        tool_layouts_service.Remap(
            statuses=status_places.get,
            properties=property_place,
            community=False,
            people=people,
            types=type_places.get,
        ),
    )
    layouts = [
        ProjectExportLayout(
            kind=row.kind,
            task_type=(
                type_places.get(row.task_type_id)
                if row.task_type_id is not None
                else None
            ),
            definition=definition,
        )
        for row, definition in zip(ordered, laid_out)
    ]
    property_definitions = [
        ProjectExportPropertyDefinition(
            name=definitions[property_id].name,
            type=definitions[property_id].type,
            position=definitions[property_id].position,
            color=definitions[property_id].color,
            options=definitions[property_id].options,
            currency=definitions[property_id].currency,
            counter=definitions[property_id].counter,
            project=definitions[property_id].owner == Tool.project.value,
        )
        for property_id in property_places
    ]
    # The tags whose values it carries, after them, so an import makes each
    # with its options; a layout names a tag by name (``layout_community``).
    valued = {
        tag.id: tag
        for row in (project, *project_tasks)
        for tag in annotated_tags(row)
        if tag.type is not None
    }
    property_definitions += [
        ProjectExportPropertyDefinition(
            name=tag.name,
            type=tag.type,
            color=tag.color,
            options=[option.model_dump() for option in tag.options]
            if tag.options is not None
            else None,
            currency=tag.currency.value if tag.currency is not None else None,
            counter=tag.counter,
        )
        for tag in valued.values()
        if tag.type is not None
    ]

    return ProjectExportEnvelope(
        app_version=get_version(),
        exported_at=datetime.now(UTC),
        exported_by_handle=exported_by_handle,
        source_instance_url=source_instance_url,
        source_guild_id=source_guild_id,
        project=ProjectExportProject(
            name=project.name,
            icon=project.icon,
            description=project.description,
            is_template=project.is_template,
            archived_at=project.archived_at,
            start_date=project.start_date,
            end_date=project.end_date,
            properties=[
                EnvelopePropertyValue(**value) for value in exported_properties(project)
            ],
        ),
        tags=project_tags,
        task_statuses=statuses,
        task_types=[
            ProjectExportTaskType(
                name=t.name,
                position=t.position,
                is_default=t.is_default,
                color=t.color,
                icon=t.icon,
                layout_preset=t.layout_preset,
                starting_values=t.starting_values,
            )
            for t in project_types
        ],
        property_definitions=property_definitions,
        tasks=tasks,
        layouts=layouts,
        **community.as_fields(),
    )


#: Edge kinds a task envelope carries, and a tool plug-in's row's.
#: ``references`` is derived from bodies on save rather than asserted, so it is
#: not something a restore should re-assert from here.
EXPORTED_LINK_TYPES: tuple[RelationshipType, ...] = (
    *DEPENDENCIES,
    RelationshipType.part_of,
    RelationshipType.related_to,
    RelationshipType.attached,
)

#: Far ends worth naming: the kinds whose importer registers a ref, so a link
#: to one can actually be resolved on the other side. A link to anything else
#: would be written only to be counted as unresolved.
_LINKABLE_TARGETS: frozenset[SearchEntityType] = frozenset(
    {SearchEntityType.task, SearchEntityType.calendar_event}
)


def task_ref(task_id: int | None) -> str | None:
    """The name a task answers to across one import.

    Derived from the source id rather than stored, because it has to be the
    same string wherever the task is named — a project envelope writing its
    own tasks, and another project's envelope pointing at one of them in the
    same backup.
    """
    return f"task:{task_id}" if task_id is not None else None


def _entity_ref(kind: str, entity_id: int) -> str:
    return f"{kind}:{entity_id}"


async def portable_comments(
    session: AsyncSession, kind: str, ids: list[int]
) -> dict[int, list[ProjectExportComment]]:
    """What was said on each of these rows of ``kind``, oldest first, as an
    envelope carries it: each body's mentions by handle and its references
    by ref, as a task's comments are written."""
    comments = await _load_comments(session, kind, ids)
    handles = await load_mention_handles(
        session,
        set().union(
            *(
                markdown_mention_ids(comment.body)
                for thread in comments.values()
                for comment in thread
            )
        ),
    )
    for thread in comments.values():
        for comment in thread:
            body, comment.mention_handles = detach_markdown_mentions(
                comment.body, handles
            )
            comment.body = detach_markdown_references(body) or ""
    return comments


async def _load_comments(
    session: AsyncSession, kind: str, ids: list[int]
) -> dict[int, list[ProjectExportComment]]:
    """What was said on each of these rows of ``kind``, oldest first.

    Authors cross as a handle and a display name and never as an id — the
    rule every envelope follows for people. Trashed comments do not cross at
    all: a restore is not where somebody's deleted words come back.
    """
    if not ids:
        return {}
    rows = (
        await session.exec(
            select(Comment)
            .where(
                said_on(kind, ids),
                Comment.deleted_at.is_(None),
                in_thread(),
            )
            .options(selectinload(Comment.author))
            .order_by(Comment.created_at.asc(), Comment.id.asc())
        )
    ).all()
    by_task: dict[int, list[ProjectExportComment]] = {}
    for row in rows:
        author = getattr(row, "author", None)
        by_task.setdefault(row.subject_id, []).append(
            ProjectExportComment(
                author_handle=handle_of(author) if author is not None else None,
                author_name=display_name(author) if author is not None else None,
                body=row.content,
                created_at=row.created_at,
                external_ref=f"comment:{row.id}",
                reply_to_ref=(
                    f"comment:{row.parent_comment_id}"
                    if row.parent_comment_id is not None
                    else None
                ),
            )
        )
    return by_task


async def load_links(
    session: AsyncSession,
    kind: str,
    ids: Sequence[int],
    *,
    targets: Collection[str] | None = None,
) -> dict[int, list[EnvelopeLink]]:
    """The edges these rows of ``kind`` assert, from their side, in the order
    they were made: those whose far end is one of ``targets`` where it is
    given.

    Only edges *stored* with one of these rows as the source are read, so an
    edge is written once rather than from both ends — a symmetric one is
    stored in node order, and the importer re-orders it on the way back in.

    Refs, not ids: the far end may be in another envelope of the same backup
    (a task in a different project, a sprint on a calendar), which resolves
    once everything has been applied, or outside it entirely, which is
    counted. Both are ordinary, and neither is knowable from here.
    """
    if not ids:
        return {}
    code = routed_tools(session).endpoint_codes[kind]
    rows = await session.exec(
        select(EntityRelationship)
        .where(
            ids_in(EntityRelationship.source_node, [node_of(code, i) for i in ids]),
            EntityRelationship.relationship_type.in_(
                [t.value for t in EXPORTED_LINK_TYPES]
            ),
            EntityRelationship.removed_at.is_(None),
        )
        .order_by(EntityRelationship.id)
    )
    by_row: dict[int, list[EnvelopeLink]] = {}
    for row in rows:
        if targets is not None and row.target_type not in targets:
            continue
        by_row.setdefault(row.source_id, []).append(
            EnvelopeLink(
                type=RelationshipType(row.relationship_type),
                target_external_ref=_entity_ref(row.target_type, row.target_id),
            )
        )
    return by_row


async def _portable_carry(
    session: AsyncSession,
    carry: dict[str, Any] | None,
    mention_handles: Mapping[int, str],
    type_names: Mapping[int, str],
) -> tuple[dict[str, Any] | None, list[str]]:
    """``recurrence_carry`` as the envelope names things: its description's
    mentions by handle and references by ref, its tags by name and colour, its
    assignees by handle and its type by name. Also the handles the description
    mentions."""
    if not carry:
        return None, []
    portable = {
        field: value
        for field, value in carry.items()
        if field not in {"tag_ids", "assignee_ids", "task_type_id"}
    }
    if carry.get("task_type_id") in type_names:
        portable["type_name"] = type_names[carry["task_type_id"]]
    described: list[str] = []
    if "description" in carry:
        description, described = detach_markdown_mentions(
            carry["description"], mention_handles
        )
        portable["description"] = detach_markdown_references(description)
    if "tag_ids" in carry:
        tags = await session.exec(select(Tag).where(ids_in(Tag.id, carry["tag_ids"])))
        portable["tags"] = [{"name": tag.name, "color": tag.color} for tag in tags]
    if "assignee_ids" in carry:
        people = await session.exec(
            select(MemberProfile).where(ids_in(MemberProfile.id, carry["assignee_ids"]))
        )
        portable["assignee_handles"] = [handle_of(person) for person in people]
    return portable, described


def _fallback_status_name(statuses_sorted: list[TaskStatus]) -> str:
    """Pick a status name to associate with a task whose status row is
    missing (defensive — shouldn't happen in normal operation)."""
    for s in statuses_sorted:
        if s.is_default:
            return s.name
    return statuses_sorted[0].name if statuses_sorted else "Backlog"
