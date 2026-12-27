"""Reading tasks: the guild list, the cross-guild ``/me`` lists, the calendar
aggregates and the export snapshots, and the one full load a task response is
built from.

Every list reads the same field registry (``app.services.fields.tasks``) for
what it may filter and sort on, and the guild-scoped readers share one
visibility pipeline (:func:`guild_task_query_builder`), so an export always
matches the list on screen.
"""

import re
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import datetime
from functools import cache
from operator import attrgetter
from typing import Any, Final, Protocol

from fastapi import HTTPException, status
from sqlalchemy import (
    Float,
    Integer,
    Select,
    String,
    and_,
    cast,
    func,
    literal,
    or_,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import contains_eager, defer, joinedload, selectinload
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import recurrence
from app.core.messages import CalendarEventMessages, QueryMessages
from app.core.relationships import (
    WAITS_FOR_START,
    RelationshipType,
    found_by,
    node_id,
)
from app.core.search import SearchEntityType
from app.core.tools import Tool
from app.core.user_input_validators import resolve_zone
from app.db.blocking import still_open
from app.db.guild_standing import ActorContext
from app.db.query import (
    apply_filters,
    check_ops,
    clamp_page,
    effective_page_size,
    extract_condition_value,
    ids_in,
    paginate_sequence,
    parse_conditions,
    parse_sort,
    sort_clauses,
)
from app.db.session import require_guild_context, routed_guild_id, routed_tools
from app.models.platform.user import User
from app.models.tenant._mixins import ActorKind
from app.models.tenant.comment import Comment, in_thread, said_on
from app.models.tenant.project import Project
from app.models.tenant.property import PropertyDefinition
from app.models.tenant.relationship import EntityRelationship
from app.models.tenant.tag import Tag
from app.models.tenant.task import (
    RecurrenceStrategy,
    Task,
    TaskApproval,
    TaskAssignee,
    TaskPriority,
)
from app.schemas.query import (
    ConditionItem,
    FilterCondition,
    FilterOp,
    SortDir,
    SortField,
)
from app.schemas.tenant.relationship import TaskEdgeRead
from app.schemas.tenant.task import ChecklistProgress, TaskListRead, TaskParentSummary
from app.services import fields as fields_registry
from app.services import permissions as permissions_service
from app.services.cross_guild import (
    gather_across_guilds,
    member_guild_ids,
    member_guild_names,
    plan_visits,
    visit_guilds,
)
from app.services.export.markdown import blocks_from_markdown, runs_of
from app.services.fields.spec import FieldContext, SortContext
from app.services.permissions import with_tool
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service
from app.services.tenant import task_checklist as checklist_service


def _sort_ctx(tz: str | None) -> SortContext:
    """Sorting needs only the timezone; identity is filter context."""
    return SortContext(tz=tz)


def _task_sort_fields(tz: str | None = None) -> dict[str, object]:
    """Allowed sort fields for the list endpoint, from the field registry."""
    return fields_registry.sort_fields("tasks", _sort_ctx(tz))


# Attribute sorters for the cross-guild merge. attrgetter is faster than a
# lambda and avoids per-row closure overhead on large result sets. ``priority``
# and ``date_group`` need custom handling (enum order / SQL-carried value) and
# are resolved separately in _sort_global_task_keys.
_GLOBAL_SORT_ATTRGETTERS = {
    "position": attrgetter("position"),
    "title": attrgetter("title"),
    "due_date": attrgetter("due_date"),
    "start_date": attrgetter("start_date"),
    "created_at": attrgetter("created_at"),
    "updated_at": attrgetter("updated_at"),
    "status_position": attrgetter("status_position"),
    "tag_name": attrgetter("tag_name"),
}

# Native PG enum orders by definition order (low→urgent), not alphabetically;
# replicate that here. TaskPriority is a str-enum, so a plain-string priority
# hashes to the same key.
_PRIORITY_SORT_ORDER = {p: i for i, p in enumerate(TaskPriority)}


#: What the cross-guild merge orders by.
ACROSS_GUILDS_SORTED = frozenset({*_GLOBAL_SORT_ATTRGETTERS, "priority", "date_group"})


#: The sort keys the task dataset computes rather than stores. Each is worked
#: out for every task the filter matches, so the ordering pass selects one only
#: when the caller sorts by it.
_COMPUTED_SORT_KEYS = ("date_group", "status_position", "tag_name")


def _global_ordering_selectables(tz: str | None, sort_fields: list | None):
    """The columns the cross-guild ordering pass selects.

    Every sort key the /me task views accept is a plain ``tasks`` column or an
    expression the task dataset declares (:data:`_COMPUTED_SORT_KEYS`), so the
    whole matching set can be ordered from rows this narrow — no relationships,
    no annotations. Labelled with the sort field names so
    :func:`_sort_global_task_keys` reads a row by the name the caller sorted
    on, which is the only name it reads beyond ``position`` and ``id``.
    """
    sorted_by = {sf.field for sf in sort_fields or ()}
    return (
        Task.id.label("id"),
        *(
            fields_registry.sort_expression("tasks", name, _sort_ctx(tz)).label(name)
            for name in _COMPUTED_SORT_KEYS
            if name in sorted_by
        ),
        Task.position.label("position"),
        Task.title.label("title"),
        Task.due_date.label("due_date"),
        Task.start_date.label("start_date"),
        Task.created_at.label("created_at"),
        Task.updated_at.label("updated_at"),
        Task.priority.label("priority"),
    )


def _sort_global_task_keys(
    items: list[tuple[int, Any]],
    sort_fields: list | None,
) -> list[tuple[int, Any]]:
    """Order the merged cross-guild ordering rows.

    Cross-schema results can't be ordered by a single SQL query, so this is the
    *only* sort for the /me task views (the per-guild queries deliberately skip
    ORDER BY). ``items`` are ``(guild_id, row)`` pairs where ``row`` is a
    :func:`_global_ordering_selectables` row — the guild id travels alongside
    because task ids are unique per schema, not across them.

    Matches the guild-scoped list's ordering conventions: NULLs sort last
    regardless of direction, and ``id`` ascending breaks ties.
    """
    rows = list(items)
    if not sort_fields:
        # Deterministic default when the caller doesn't sort. position is
        # per-guild so it can't truly order across guilds, but the id tiebreaker
        # keeps the merge stable; mirrors the SQL endpoint's position-then-id.
        rows.sort(key=lambda pair: (pair[1].position, pair[1].id))
        return rows

    def _getter(field):
        if field == "date_group":
            return lambda pair: pair[1].date_group
        if field == "priority":
            # None priority → None so the nulls-last partition applies it in
            # both directions (mirrors sort_clauses()'s nulls_last()).
            return lambda pair: (
                _PRIORITY_SORT_ORDER.get(pair[1].priority)
                if pair[1].priority is not None
                else None
            )
        base = _GLOBAL_SORT_ATTRGETTERS[field]
        return lambda pair: base(pair[1])

    # Stable radix sort: apply the least-significant key first. ``id`` asc is the
    # final tiebreaker, so it sorts first here.
    rows.sort(key=lambda pair: pair[1].id)
    for sf in reversed(sort_fields):
        getter = _getter(sf.field)
        reverse = sf.dir == SortDir.desc
        non_null = [r for r in rows if getter(r) is not None]
        nulls = [r for r in rows if getter(r) is None]
        non_null.sort(key=getter, reverse=reverse)
        rows = non_null + nulls
    return rows


def _apply_task_conditions(stmt: Select, q: TaskListQuery, ctx: FieldContext) -> Select:
    """``q``'s conditions on a task statement, for the request ``ctx`` names,
    from the field registry.

    Every column and every virtual field is declared once in
    ``app.services.fields.tasks`` — the same declaration the filter UI and the
    query surface read — so this is the binding of that declaration to one
    request rather than a catalog of its own.
    """
    return apply_filters(
        stmt,
        Task,
        q.user_conditions,
        allowed_fields=fields_registry.allowed_fields("tasks", ctx),
        allowed_ops=_condition_ops(),
        joins=fields_registry.joins("tasks", ctx),
    )


def _comment_count_expression():
    """A task's comment count, as a column on the row that carries the task.

    For a read that is bounded by round trips rather than by rows — the
    cross-guild lists pay per guild they touch — the count travels with the
    task instead of costing a query of its own. Correlated on ``Task``, so it
    resolves against whichever ``tasks`` the caller's search_path names.
    """
    return (
        select(func.count(Comment.id))
        .where(said_on("task", Task.id))
        .where(in_thread())
        .correlate(Task)
        .scalar_subquery()
        .label("comment_count")
    )


#: What marks a thing waited on to start, rather than to finish, in what
#: :func:`_annotate_links` answers.
_TO_START = ">"

_TASK: Final = SearchEntityType.task.value
_PART_OF: Final = RelationshipType.part_of.value
#: The stored kinds of waiting, and those that wait for the other to start.
_WAITS: Final = frozenset(found_by(RelationshipType.depends_on))
_STARTS: Final = frozenset(t.value for t in WAITS_FOR_START)
#: The links a list row reads: what it waits on, the task it is part of and
#: its parts.
_ROW_LINKS: Final = (*sorted(_WAITS), _PART_OF)


def _row_links(ids: Collection[int]):
    """The live links a list row reads (:data:`_ROW_LINKS`) with one of the
    tasks ``ids`` at either end, oldest first, found by node on both ends'
    indexes."""
    edge = EntityRelationship
    nodes = [node_id(_TASK, task_id) for task_id in ids]
    return (
        select(
            edge.id,
            edge.source_type,
            edge.source_id,
            edge.relationship_type,
            edge.target_type,
            edge.target_id,
        )
        .where(
            or_(ids_in(edge.source_node, nodes), ids_in(edge.target_node, nodes)),
            edge.relationship_type.in_(_ROW_LINKS),
            edge.removed_at.is_(None),  # type: ignore[union-attr]
        )
        .order_by(edge.id)
    )


async def _annotate_links(
    session: AsyncSession, tasks: list[Task], ids: set[int]
) -> dict[int, list[str]]:
    """Set ``parent``, ``subtask_progress``, ``tags`` and ``relations`` on each
    of ``tasks``, whose ids are ``ids``, and answer what each waits on, as
    ``kind:id`` marked where it waits for it to start
    (:func:`_open_blocker_counts`).

    One read of the live links with one of them at either end, its ids sent as
    one array. The links' policy asks after both ends of every link read, so
    the list, the board and the Gantt share this one read rather than each
    reading its own. A second read, of the tasks a part-of link reaches, gives
    the parent's title and whether each part is done: a task's parent is its
    earliest part-of link to a live task, and an archived part is finished with
    rather than work still to do, so it counts towards neither number. Their
    tags are a third read, of their own.
    """
    rows = (await session.exec(_row_links(ids))).all()
    waits: dict[int, list[str]] = {}
    ups: dict[int, list[int]] = {}
    downs: dict[int, list[int]] = {}
    relations: dict[int, list[TaskEdgeRead]] = {}
    for link_id, source_type, source_id, kind, target_type, target_id in rows:
        mine = source_type == _TASK and source_id in ids
        if mine and kind in _WAITS:
            marked = _TO_START if kind in _STARTS else ""
            waits.setdefault(source_id, []).append(f"{marked}{target_type}:{target_id}")
        if source_type != _TASK or target_type != _TASK:
            continue
        relation = TaskEdgeRead(
            id=link_id, source_id=source_id, target_id=target_id, relationship_type=kind
        )
        for end in {source_id, target_id} & ids:
            relations.setdefault(end, []).append(relation)
        if kind == _PART_OF:
            if source_id in ids:
                ups.setdefault(source_id, []).append(target_id)
            if target_id in ids:
                downs.setdefault(target_id, []).append(source_id)

    far = {other for others in (*ups.values(), *downs.values()) for other in others}
    ends = (
        {
            row.id: row
            for row in (
                await session.exec(
                    select(
                        Task.id,
                        Task.title,
                        Task.completed_at,
                        Task.archived_at,
                        Task.deleted_at,
                    ).where(ids_in(Task.id, far))
                )
            ).all()
        }
        if far
        else {}
    )
    tags = await tags_service.tags_for(session, tags_service.TAG_LINKS["task"], ids)
    for task in tasks:
        parent = next(
            (
                ends[up]
                for up in ups.get(task.id or 0, ())
                if up in ends and ends[up].deleted_at is None
            ),
            None,
        )
        parts = {
            down: ends[down].completed_at is not None
            for down in downs.get(task.id or 0, ())
            if down in ends
            and ends[down].archived_at is None
            and ends[down].deleted_at is None
        }
        object.__setattr__(
            task,
            "parent",
            TaskParentSummary(id=parent.id, title=parent.title) if parent else None,
        )
        object.__setattr__(
            task,
            "subtask_progress",
            ChecklistProgress(completed=sum(parts.values()), total=len(parts))
            if parts
            else None,
        )
        object.__setattr__(task, "tags", tags.get(task.id or 0, []))
        object.__setattr__(task, "relations", relations.get(task.id or 0, []))
    return waits


async def _open_blocker_counts(
    session: AsyncSession, blockers: Mapping[int, Collection[str] | None]
) -> dict[int, int]:
    """How many things are still holding each task up, for tasks mapped to the
    things they wait on (:func:`_annotate_links`).

    What counts as outstanding is per kind and comes from
    :func:`app.db.blocking.still_open`, in the routed community: a task not
    yet done, or not yet started for a link that waits for that, an event not
    yet passed, a counter short of its target, a tool plug-in's item while its
    declared ``open_while`` holds. A kind with no rule is not counted at all,
    which is the honest reading — nothing says when a file stops blocking.

    The edges are not read again. The policy on them asks after both ends of
    each one, which cost more than everything else a list does, and the ids
    were read through it. Each blocker is asked about under its own table's
    policies.

    Only the kinds these tasks wait on get an ``EXISTS`` arm, the start of one
    only where a task waits for it, and tasks that wait on nothing cost no
    query: each arm reads its kind's table under that table's policies, so
    planning every kind for every list cost far more than counting the few
    tasks that wait on something.
    """
    waits = [
        (task_id, *blocker.rsplit(":", 1))
        for task_id, waited_on in blockers.items()
        for blocker in waited_on or ()
    ]
    tools = routed_tools(session)
    edge = (
        func.unnest(
            literal([task_id for task_id, _, _ in waits], ARRAY(Integer)),
            literal([kind for _, kind, _ in waits], ARRAY(String)),
            literal([int(target_id) for _, _, target_id in waits], ARRAY(Integer)),
        )
        .table_valued("source_id", "kind", "target_id")
        .render_derived()
    )
    near = (literal(SearchEntityType.task.value), edge.c.source_id)
    arms = [
        and_(edge.c.kind == marked, blocks)
        # Sorted, so the same kinds are one statement, planned once.
        for marked in sorted({kind for _, kind, _ in waits})
        if (
            blocks := still_open(
                tools,
                marked.removeprefix(_TO_START),
                edge.c.target_id,
                near,
                start=marked.startswith(_TO_START),
            )
        )
        is not None
    ]
    if not arms:
        return {}
    statement = (
        select(edge.c.source_id, func.count())
        .where(or_(*arms))
        .group_by(edge.c.source_id)
    )
    return dict((await session.exec(statement)).all())


async def _annotate_tasks(
    session: AsyncSession,
    tasks: list[Task],
    *,
    comment_counts: dict[int, int] | None = None,
) -> None:
    """Annotate tasks with comment counts, checklist progress, and what their
    links say (:func:`_annotate_links`): their parent and parts, their tags,
    their relations, and how many of the things they wait on are still open.

    Checklist progress is read from the column the row already carries, so the
    comment count needs a query of its own, and passing it in skips even that,
    for a caller that selected it alongside the rows
    (:func:`_comment_count_expression`). Blockers are counted only for tasks
    that wait on something.
    """
    task_ids = [task.id for task in tasks if task.id is not None]
    if not task_ids:
        return

    if comment_counts is None:
        stmt = (
            select(Comment.subject_id, func.count(Comment.id))
            .where(said_on("task", task_ids))
            .where(in_thread())
            .group_by(Comment.subject_id)
        )
        comment_counts = dict((await session.exec(stmt)).all())

    blockers = await _annotate_links(session, tasks, set(task_ids))
    blocker_counts = await _open_blocker_counts(session, blockers)
    for task in tasks:
        object.__setattr__(task, "comment_count", comment_counts.get(task.id, 0))
        object.__setattr__(
            task, "blocked_by_open_count", blocker_counts.get(task.id, 0)
        )
        object.__setattr__(
            task, "checklist_progress", checklist_service.progress(task.checklist)
        )


#: How long a list row's description excerpt runs: two lines of a board card.
_DESCRIPTION_EXCERPT_CHARS: Final = 160


def description_head(description: Any, chars: int = _DESCRIPTION_EXCERPT_CHARS):
    """The head of ``description`` an excerpt of ``chars`` is made from: room
    for the markup (pictures, links, mentions) the excerpt leaves out, and one
    character past it so a cut one can be told apart."""
    return func.left(description, 4 * chars + 1)


#: What a list row reads in place of the description: its head, and whether
#: there is any description at all.
_DESCRIPTION_COLUMNS = (
    description_head(Task.description).label("description_head"),
    func.coalesce(Task.description != "", False).label("has_description"),
)

#: A link, picture or mention the head ends inside: an opening ``[`` whose
#: text, or whose ``](`` address, has not closed by the end.
_UNFINISHED_LINK = re.compile(r"(?:[!@]|#[\w-]+)?\[[^\]]*(?:\]\([^)]*)?$")

#: A mention held as a word of its own while the excerpt is cut, its id
#: between two private-use characters, and the end of one the cut goes through.
_HELD_MENTION = re.compile("\ue000(\\d*)(\ue001)?")


def description_excerpt(
    head: str | None,
    chars: int = _DESCRIPTION_EXCERPT_CHARS,
    *,
    first_block: bool = False,
) -> str | None:
    """A plain-text excerpt of a description of at most ``chars``, from its
    head (:func:`description_head` with the same ``chars``).

    One past the head's source length means the description goes on, so the
    excerpt is cut even when the text read so far is short. The excerpt is
    the words of the description's blocks (:func:`blocks_from_markdown`), or
    with ``first_block`` of the first that has any: pictures and code blocks
    drop out, a link keeps the words it shows, a thing mentioned reads as its
    name, and a mention of somebody stays its markdown, ``@[](42)``, which the
    client names.
    """
    if not head:
        return None
    source_chars = 4 * chars
    source_cut = len(head) > source_chars
    source = head[:source_chars]
    if source_cut:
        # A link, picture or mention the cut goes through is left out whole.
        source = _UNFINISHED_LINK.sub("", source)
    words: list[str] = []
    # Whether a block with words was read, and with ``first_block`` whether
    # another followed it, so it was read whole.
    found = ended = False
    for runs in runs_of(blocks_from_markdown(source)):
        if first_block and found:
            ended = True
            break
        for run in runs:
            if "mention" in run:
                words.append(f"\ue000{run['mention']}\ue001")
            elif not run.get("picture"):
                words.append(run["text"])
        words.append(" ")
        found = bool("".join(words).strip())
    text = " ".join("".join(words).split())
    whole = not source_cut or ended
    if whole and len(text) <= chars:
        return _released(text) or None
    # Leave room for the ellipsis, and end on a whole word: unless the cut
    # falls before a space, drop what follows the last one, which is part of a
    # word or, where the source was cut, of a piece of markup.
    cut = text[: chars - 1]
    if not text[len(cut) :].startswith(" "):
        cut = cut.rpartition(" ")[0] or cut
    cut = _released(cut).rstrip()
    return cut + "…" if cut else None


def _released(text: str) -> str:
    """``text`` with each held mention written back as its markdown, and one
    the cut went through left out."""
    return _HELD_MENTION.sub(
        lambda m: f"@[]({m.group(1)})" if m.group(2) and m.group(1) else "", text
    )


def _task_to_list_read(
    task: Task,
    description_head: str | None,
    has_description: bool,
    *,
    guild_id: int | None = None,
    guild_name: str | None = None,
) -> TaskListRead:
    """Convert an annotated Task to the lightweight TaskListRead schema.

    Read off the row like ``TaskRead``, so a column the schema gains reaches
    every list with nothing added here. What the row does not carry is filled
    in: the description's excerpt, made from the head read beside the row
    (:data:`_DESCRIPTION_COLUMNS`) rather than the whole text; the project and
    initiative names; and ``guild_id`` — the community the row was read in, the
    route's for a guild-scoped list and for a cross-guild one the schema each
    row came from, because rows from several are merged after the session has
    moved on. ``guild_name`` goes with it, for the same reason.
    """
    project = task.project
    initiative = project.initiative if project else None
    return TaskListRead.model_validate(task, from_attributes=True).model_copy(
        update={
            "description_excerpt": description_excerpt(description_head),
            "has_description": has_description,
            "community_id": guild_id,
            "community_name": guild_name,
            "project_name": project.name if project else None,
            "initiative_id": initiative.id if initiative else None,
            "initiative_name": initiative.name if initiative else None,
            "initiative_color": initiative.color if initiative else None,
        }
    )


async def list_reads(
    session: AsyncSession, rows: list[Any], guild_id: int | None
) -> list[TaskListRead]:
    """List rows for the rows a :func:`list_row_statement` returned."""
    tasks = [row[0] for row in rows]
    await _annotate_tasks(session, tasks)
    await properties_service.annotate_properties(session, tasks)
    return [
        _task_to_list_read(task, head, has_description, guild_id=guild_id)
        for task, head, has_description in rows
    ]


#: Who a task asks to approve it, and each approver, in one read a page.
_APPROVALS = selectinload(Task.approvals).joinedload(TaskApproval.approver)

#: What a list row reads beyond the task itself. The description stays in the
#: database; the row reads :data:`_DESCRIPTION_COLUMNS` instead. Each is read
#: after the page is cut: the type joined into the page query would have its
#: policy checked for every task the filter matches, not only the page's.
_LIST_ROW_OPTIONS = (
    defer(Task.description),
    selectinload(Task.project).selectinload(Project.initiative),
    selectinload(Task.assignees),
    _APPROVALS,
    selectinload(Task.task_status),
    selectinload(Task.task_type),
)


def list_statement(build, q: TaskListQuery, *options, columns=()):
    """``build``'s tasks, each with ``columns`` beside it, in the order ``q``
    asked for, loaded with ``options``."""
    order = sort_clauses(q.sort_fields, _task_sort_fields(q.tz)) or [Task.position]
    return (
        build(select(Task, *columns)).options(*options).order_by(*order, Task.id.asc())
    )


def list_row_statement(build, q: TaskListQuery):
    """The rows :func:`list_reads` serializes: each task loaded for a list,
    with its description head and flag beside it."""
    return list_statement(build, q, *_LIST_ROW_OPTIONS, columns=_DESCRIPTION_COLUMNS)


async def load_tasks(session: AsyncSession, task_ids: list[int]) -> list[Task]:
    """Tasks with everything a ``TaskRead`` reads, in board order.

    The many-to-one links are joined onto the row, and the comment count and
    the things each task waits on ride along as columns, so the whole response
    costs the row plus one query per collection, and one more where a task
    waits on something. Always ``populate_existing``: a caller that just wrote through
    the session reads the rows as they now are rather than as the identity map
    last saw them.
    """
    if not task_ids:
        return []
    statement = (
        select(Task, _comment_count_expression())
        .where(ids_in(Task.id, task_ids))
        .options(
            joinedload(Task.project).joinedload(Project.initiative),
            joinedload(Task.task_status),
            joinedload(Task.task_type),
            joinedload(Task.creator),
            selectinload(Task.assignees),
            _APPROVALS,
        )
        .order_by(Task.position.asc(), Task.id.asc())
        .execution_options(populate_existing=True)
    )
    rows = (await session.exec(statement)).all()
    tasks = [row[0] for row in rows]
    await _annotate_tasks(
        session, tasks, comment_counts={row[0].id: row[1] for row in rows}
    )
    await properties_service.annotate_properties(session, tasks)
    await _annotate_series_sizes(session, tasks)
    return tasks


async def _annotate_series_sizes(session: AsyncSession, tasks: list[Task]) -> None:
    """How many live tasks each task's repeating series holds."""
    series_ids = {task.series_id for task in tasks if task.series_id is not None}
    sizes: dict[int, int] = {}
    if series_ids:
        stmt = (
            select(Task.series_id, func.count(Task.id))
            .where(ids_in(Task.series_id, series_ids))
            .group_by(Task.series_id)
        )
        sizes = dict((await session.exec(stmt)).all())
    for task in tasks:
        object.__setattr__(task, "series_size", sizes.get(task.series_id, 1))


async def load_for_change(
    session: AsyncSession, task_id: int, *, populate_existing: bool = False
) -> Task | None:
    """The task with what changing it reads: its project as authorizing it
    reads it, its status and its assignees. What only a response reads is
    :func:`load_task`'s."""
    return (
        await session.exec(
            select(Task)
            .where(Task.id == task_id)
            .options(
                with_tool(Task.project),
                joinedload(Task.task_status),
                joinedload(Task.task_type),
                selectinload(Task.assignees),
            )
            .execution_options(populate_existing=populate_existing)
        )
    ).one_or_none()


async def load_task(session: AsyncSession, task_id: int) -> Task | None:
    """One task with everything a ``TaskRead`` reads (:func:`load_tasks`)."""
    return next(iter(await load_tasks(session, [task_id])), None)


def _confining_project_id(
    conditions: list[ConditionItem],
) -> int | None:
    """The single project this request is narrowed to, or ``None``.

    Only a plain top-level equality on one id confines a request to a project.
    ``project_id != 5`` and ``project_id NOT IN []`` both name a value while
    leaving the request spanning every other project in the community, so the
    scope question they ask is the cross-initiative one — and the answer to
    "which rows may this reader see" must not turn on a value the filter is
    about to discard.

    Deliberately stricter than :func:`extract_condition_value`, which reports a
    value for any of those shapes: this one decides access, and the only shape
    that decides it is the one that actually holds for every row returned.
    """
    for cond in conditions:
        if not isinstance(cond, FilterCondition) or cond.field != "project_id":
            continue
        if cond.negate or cond.op is not FilterOp.eq:
            return None
        if isinstance(cond.value, (list, tuple, set)):
            return None
        try:
            return int(cond.value)
        except TypeError, ValueError:
            return None
    return None


def _names_tasks(conditions: list[ConditionItem]) -> bool:
    """Whether this request names the tasks it reads: a plain top-level ``id``
    equality or ``in_``, which holds for every row returned, as
    :func:`_confining_project_id` reads a project."""
    return any(
        isinstance(cond, FilterCondition)
        and cond.field == "id"
        and not cond.negate
        and cond.op in (FilterOp.eq, FilterOp.in_)
        for cond in conditions
    )


async def _allowed_project_ids(
    session: AsyncSession,
    user: User | None,
    context: ActorContext,
    *,
    include_templates: bool = False,
    project_id: int | None = None,
) -> set[int] | None:
    """Project ids whose tasks this request may see.

    The set stays explicitly guild-scoped either way; the sharing gate on top of
    it follows the scope being asked about, the same rule the tool listings
    follow. Confined to one project, the question is the reader's standing in
    the initiative holding it, and a guild admin's reaches all of it. Spanning
    them — the tag browse, the community calendar's task markers — the question
    is what has been shared with the reader, so the answer matches the events
    those markers sit beside.

    Archived projects stay out of a spanning list, as they do from the default
    project list. Opened on its own, an archived project is still read.
    """
    conditions = []
    if project_id is None:
        # Spanning initiatives, the answer is what has been shared with the
        # reader, which is a narrower question than "may I reach it" — so it
        # stays here rather than resting on the table's own policy.
        conditions.append(Project.archived_at.is_(None))
        conditions.append(
            permissions_service.granted_scope_clause(
                Tool.project,
                Project.id,
                user.id if user is not None else None,
                context=context,
            )
        )
    else:
        conditions.append(Project.id == project_id)
    if not include_templates:
        conditions.append(Project.is_template == False)
    stmt = select(Project.id).join(Project.initiative).where(*conditions)
    result = await session.exec(stmt)
    return {pid for pid in result.all() if pid is not None}


def _global_task_options(*, slim: bool = False):
    """Loaders for the hydration pass of a cross-guild task list.

    project → initiative → guild is a chain of many-to-one links, so it is
    joined onto the row rather than fetched with a query per level: a
    ``selectinload`` there cost three extra round trips per guild the page draws
    from, and this endpoint is bounded by round trips. The status and the type
    are many-to-one too, and joined for the same reason. The collections stay
    on ``selectinload``, which is what it is for, and ``slim`` leaves the
    assignees out.
    """
    return (
        defer(Task.description),
        joinedload(Task.project).joinedload(Project.initiative),
        joinedload(Task.task_status),
        joinedload(Task.task_type),
        *(() if slim else (selectinload(Task.assignees), _APPROVALS)),
    )


def _global_row_columns(slim: bool) -> tuple:
    """What a cross-guild list row selects beside the task: the description's
    head and flag, then its comment count, which a slim row leaves out
    (:func:`_global_list_reads`)."""
    if slim:
        return _DESCRIPTION_COLUMNS
    return (*_DESCRIPTION_COLUMNS, _comment_count_expression())


async def _global_list_reads(
    session: AsyncSession,
    rows: list[Any],
    guild_id: int,
    guild_name: str | None,
    *,
    slim: bool,
) -> list[TaskListRead]:
    """List rows for tasks read in ``guild_id`` with :func:`_global_row_columns`
    beside them, annotated as a list shows them. Slim, they carry what the row
    does and no more: the assignees are set to none rather than left to load
    on access, which an async session cannot do."""
    tasks = [row[0] for row in rows]
    if slim:
        for task in tasks:
            set_committed_value(task, "assignees", [])
            set_committed_value(task, "approvals", [])
    else:
        await _annotate_tasks(
            session, tasks, comment_counts={row[0].id: row[3] for row in rows}
        )
        await properties_service.annotate_properties(session, tasks)
    return [
        _task_to_list_read(
            row[0], row[1], row[2], guild_id=guild_id, guild_name=guild_name
        )
        for row in rows
    ]


class TaskSet(Protocol):
    """A statement selecting ``selectables`` from a cross-guild task set in the
    guild ``guild_id``, which the guild-local filter fields compile against
    (:func:`_global_task_builder`)."""

    def __call__(self, guild_id: int, *selectables: Any) -> Select: ...


async def _gather_global_task_reads(
    session: AsyncSession,
    current_user: User,
    *,
    build_query: TaskSet,
    guild_ids: list[int] | None,
    page: int,
    page_size: int,
    sort_fields: list | None = None,
    tz: str | None = None,
    slim: bool = False,
) -> tuple[list[TaskListRead], int, int]:
    """Run a per-guild task query across every guild the user belongs to and
    merge into TaskListReads.

    Two passes, because a single SQL query can't order across guild schemas and
    the ordering has to see the whole matching set before anything can be paged:

    1. **Order.** Each guild returns :func:`_global_ordering_selectables` rows —
       the sort keys and the id, nothing else — *without* ORDER BY, and the
       merged set is sorted once, globally, by :func:`_sort_global_task_keys`
       and then sliced to the requested page.
    2. **Hydrate.** Only the ids on that page are loaded with their
       relationships and annotations, and only from the guilds that actually
       contribute to it. By id alone: the filters are not re-applied, so a
       concurrent edit cannot drop a row the ordering pass already counted.

    The split is what keeps the cost of this endpoint proportional to the page
    rather than to everything the filter matches: a reader with hundreds of
    assigned tasks across half a dozen guilds used to pay the relationship
    loads, comment counts, tag and property annotation for every one of them to
    show twenty. It costs a second visit to each guild the page draws from, and
    no other: which rows make the page is known only once every guild has
    answered, and hydrating a guild's candidates on the first visit would
    hydrate them in every guild the filter matches, the page's or not — a
    count asked for with a page of one among them. Both visits are made with
    one reading of the accounts (:func:`plan_visits`). A read that wants every
    row rather than a page has no second visit to make
    (:class:`WindowTasks`).

    ``build_query(guild_id, *selectables)`` receives the guild id so it can
    compile the guild-local filter fields (tag/property subqueries resolve
    against that guild's schema), and what to select.

    ``slim`` hydrates each row in one statement: the task with its status,
    type, project and initiative, and none of what takes another read.
    """
    # Names for the guild column of each row, read with the memberships that
    # admit the guilds, before the session starts routing into schemas.
    guild_names = await member_guild_names(
        session, current_user.id, restrict_to=guild_ids
    )
    # The accounts are read once, for both passes.
    visits = await plan_visits(session, {current_user.id: list(guild_names)})

    ordering = _global_ordering_selectables(tz, sort_fields)

    async def _order_keys(
        guild_session: AsyncSession, _guild_id: int
    ) -> list[tuple[int, Any]]:
        rows = (await guild_session.exec(build_query(_guild_id, *ordering))).all()
        return [(_guild_id, row) for row in rows]

    keys = await visit_guilds(session, visits, _order_keys)
    # Sort across ALL guilds before slicing — the per-guild queries return rows
    # unordered, so this is where global ordering is established.
    keys = _sort_global_task_keys(keys, sort_fields)
    total_count = len(keys)
    actual_page = clamp_page(page, page_size, total_count)
    # One slicing rule for every page_size, including the windowed
    # page_size<=0 "fetch all" protocol (bounded response, nothing
    # unreachable — the caller walks pages until has_next is false).
    window = paginate_sequence(keys, actual_page, page_size)
    if not window:
        return [], total_count, actual_page

    # (guild, task) -> where it sits on the page, so the hydrated rows come back
    # in the order the global sort established rather than in guild order.
    placement: dict[tuple[int, int], int] = {}
    wanted: dict[int, list[int]] = {}
    for index, (guild_id, row) in enumerate(window):
        wanted.setdefault(guild_id, []).append(row.id)
        placement[(guild_id, row.id)] = index

    async def _hydrate(
        guild_session: AsyncSession, _guild_id: int
    ) -> list[tuple[int, TaskListRead]]:
        ids = wanted.get(_guild_id)
        if not ids:
            return []
        # By id ALONE — deliberately not through ``build_query``. Re-applying
        # the filters here would let a concurrent edit drop a row the ordering
        # pass already counted: a task that goes done, gets reassigned or is
        # archived between the two statements would stop matching, and the page
        # would come back a row short of the ``total_count`` and ``has_next``
        # computed from the first pass. Access does not rest on those filters —
        # it rests on the guild schema this session is routed into and on
        # ``initiative_access``, and both apply to this statement exactly as
        # they did to the one that chose the ids a moment ago.
        statement = (
            select(Task, *_global_row_columns(slim))
            .where(ids_in(Task.id, ids))
            .options(*_global_task_options(slim=slim))
        )
        rows = list((await guild_session.exec(statement)).unique().all())
        reads = await _global_list_reads(
            guild_session, rows, _guild_id, guild_names.get(_guild_id), slim=slim
        )
        return [(placement[(_guild_id, read.id)], read) for read in reads]

    hydrated = await visit_guilds(session, visits.only(wanted), _hydrate)
    hydrated.sort(key=lambda pair: pair[0])
    return [read for _, read in hydrated], total_count, actual_page


async def list_global_tasks(
    session: AsyncSession,
    current_user: User,
    q: TaskListQuery,
    *,
    created: bool = False,
    include_archived: bool = False,
    page: int = 1,
    page_size: int = 20,
    start_after: datetime | None = None,
    start_before: datetime | None = None,
    slim: bool = False,
) -> tuple[list[TaskListRead], int, int]:
    """Tasks assigned to the user — or, ``created``, the ones they created —
    across every guild they belong to.

    ``q``'s conditions are applied per guild via :func:`apply_filters` using the
    same field set as the guild-scoped list, so any Task field — ``due_date``,
    ``title``, ``priority``, ``status_category``, property values, … — filters
    here too. ``start_after``/``start_before`` window the set to tasks whose
    start or due date falls inside — used by the ``/me`` calendar aggregate (the
    window travels as explicit params so a caller never has to encode it in
    ``conditions``). ``slim`` rows carry only what the row itself does
    (:func:`_gather_global_task_reads`).
    """
    return await _gather_global_task_reads(
        session,
        current_user,
        build_query=_global_task_builder(
            current_user,
            q,
            created=created,
            include_archived=include_archived,
            start_after=start_after,
            start_before=start_before,
        ),
        guild_ids=q.guild_ids,
        page=page,
        page_size=page_size,
        sort_fields=q.sort_fields,
        tz=q.tz,
        slim=slim,
    )


def _global_task_builder(
    current_user: User,
    q: TaskListQuery,
    *,
    created: bool = False,
    include_archived: bool = False,
    start_after: datetime | None = None,
    start_before: datetime | None = None,
) -> TaskSet:
    """The cross-guild task set — assigned to the user or, ``created``, made by
    them, windowed and filtered by ``q`` — as ``build(guild_id,
    *selectables)``, a statement selecting ``selectables`` from it in one
    guild. ``guild_id`` is the guild the statement runs in, so the guild-local
    filter fields (tag and property subqueries) compile against its schema."""
    base_conditions = [
        and_(
            Task.created_by_kind == ActorKind.member, Task.created_by == current_user.id
        )
        if created
        else TaskAssignee.user_id == current_user.id,
        Project.archived_at.is_(None),
        Project.is_template.is_(False),
    ]
    if not include_archived:
        base_conditions.append(Task.archived_at.is_(None))
    window = _task_calendar_window_clause(start_after, start_before)
    if window is not None:
        base_conditions.append(window)

    def _build(guild_id: int, *selectables: Any) -> Select:
        # ORDER BY is omitted — _sort_global_task_keys orders the merged set,
        # which no single schema's query can do.
        stmt = select(*selectables)
        if not created:
            stmt = stmt.join(TaskAssignee, TaskAssignee.task_id == Task.id)
        stmt = stmt.join(Task.project).join(Project.initiative).where(*base_conditions)
        # Across communities a linked or named_in condition names the built-in
        # kinds alone, as the list draws no plug-in's values.
        return _apply_task_conditions(
            stmt,
            q,
            FieldContext(
                guild_id=guild_id,
                user_id=current_user.id,
                property_definitions=q.property_definitions,
                tags=q.tags,
            ),
        )

    return _build


class WindowTasks:
    """Every task assigned to the reader whose dates fall in a calendar window,
    across their guilds, read on visits the caller makes: the ``/me`` calendar
    reads its events on the same ones (``calendar_entries``).

    The window is the list, not a page of it, so there is nothing to order
    before loading: each guild answers in one statement with its rows loaded,
    their counts beside them and the sort keys the merge orders by, and the
    merge is cut to the fetch-all window as ``/me/tasks`` would cut it. Where
    the order is the default one, each guild reads no further than that window
    in it, which is all of its rows the cut can keep. ``slim`` reads the rows
    as ``/me/tasks`` reads them slim.
    """

    def __init__(
        self,
        current_user: User,
        q: TaskListQuery,
        *,
        start_after: datetime,
        start_before: datetime,
        guild_names: Mapping[int, str],
        slim: bool = False,
    ) -> None:
        self._build = _global_task_builder(
            current_user, q, start_after=start_after, start_before=start_before
        )
        self._sort_fields = q.sort_fields
        self._ordering = _global_ordering_selectables(q.tz, q.sort_fields)
        self._guild_names = guild_names
        self._slim = slim
        self._keys: list[tuple[int, Any]] = []
        self._reads: dict[tuple[int, int], TaskListRead] = {}

    async def read(self, guild_session: AsyncSession, guild_id: int) -> None:
        """This guild's tasks in the window, on ``guild_session``, routed into
        it as the reader."""
        statement = self._build(
            guild_id, Task, *_global_row_columns(self._slim), *self._ordering
        ).options(
            defer(Task.description),
            # The project and its initiative are already joined by the filter.
            contains_eager(Task.project).contains_eager(Project.initiative),
            joinedload(Task.task_status),
            joinedload(Task.task_type),
            *(() if self._slim else (selectinload(Task.assignees), _APPROVALS)),
        )
        if not self._sort_fields:
            # The merge's own order, (position, id), compared as the merge
            # compares it: no row past this guild's first window of it can
            # survive the cut.
            statement = statement.order_by(cast(Task.position, Float), Task.id).limit(
                effective_page_size(0)
            )
        rows = list((await guild_session.exec(statement)).all())
        reads = await _global_list_reads(
            guild_session,
            rows,
            guild_id,
            self._guild_names.get(guild_id),
            slim=self._slim,
        )
        for row, read in zip(rows, reads, strict=True):
            self._keys.append((guild_id, row))
            self._reads[(guild_id, read.id)] = read

    def merged(self) -> list[TaskListRead]:
        """The tasks read so far, in ``/me/tasks``' order, cut to its fetch-all
        window."""
        ordered = _sort_global_task_keys(self._keys, self._sort_fields)
        return [
            self._reads[(guild_id, row.id)]
            for guild_id, row in paginate_sequence(ordered, 1, 0)
        ]


@dataclass
class TaskListQuery:
    """Parsed task list/filter query params, shared by the guild-scoped list
    and the cross-guild /me aggregates so they stay in lockstep."""

    user_conditions: list
    sort_fields: list[SortField]
    tz: str | None
    # project_id narrows which projects the guild path checks access on; guild_ids
    # restricts the cross-guild fan-out. Every other field filters through
    # ``user_conditions`` via apply_filters, so no other scalar is extracted here.
    project_id: int | None
    guild_ids: list | None
    property_definitions: dict
    #: The plug-in fields the reader may filter by (``properties.filter_fields``).
    plugin_fields: dict
    #: The tags ``tag_values`` conditions name (``tags.condition_tags``); none
    #: across communities, whose tag ids are each community's own.
    tags: dict = dataclass_field(default_factory=dict)


@cache
def _condition_ops() -> dict[str, frozenset[FilterOp]]:
    """What the task list's ``conditions`` take: the task dataset's fields, and
    ``community_ids``, by which the cross-community list picks the
    communities it reads rather than narrowing their rows."""
    return {
        **fields_registry.allowed_ops("tasks"),
        "community_ids": frozenset({FilterOp.in_}),
    }


def check_task_conditions(
    conditions: str | None,
) -> list[ConditionItem]:
    """The task list's ``conditions``, parsed and checked without a database:
    the operators each field takes, and how many property filters one list
    compiles. Raises ``ValueError`` on anything the list refuses."""
    user_conditions = parse_conditions(conditions)
    # Operators are checked here rather than at query-build time so an
    # unsupported one is refused like any other malformed filter.
    check_ops(user_conditions, _condition_ops())
    properties_service.condition_values(user_conditions)
    return user_conditions


def check_task_sort(sort: str | None) -> None:
    """Refuse a ``sort`` the task list would refuse."""
    parse_sort(sort, _task_sort_fields())


async def parse_task_list_query(
    session,
    conditions: str | None,
    sort: str | None,
    tz: str | None,
    *,
    across_guilds_for: User | None = None,
) -> TaskListQuery:
    """Validate + extract task list query params (conditions, sort, tz,
    property-value filters). Raises 400 on malformed input.

    ``across_guilds_for`` is the reader of a cross-guild ``/me`` list, whose
    session runs in the ``public`` search_path and cannot see any guild's
    ``property_definitions`` table; the definitions are then read in each of
    their guilds (:func:`_first_in_any_guild`)."""
    try:
        user_conditions = check_task_conditions(conditions)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=QueryMessages.INVALID_CONDITIONS,
        )

    sort_fields = parse_sort(
        sort,
        ACROSS_GUILDS_SORTED
        if across_guilds_for is not None
        else _task_sort_fields(tz),
    )

    tz = resolve_zone(tz).key if tz else None

    property_ids_needed, plugin_field_ids = properties_service.condition_values(
        user_conditions
    )
    guild_ids = extract_condition_value(user_conditions, "community_ids")
    if across_guilds_for is not None:
        property_definitions = (
            await _first_in_any_guild(
                session,
                across_guilds_for,
                guild_ids,
                lambda guild: properties_service.load_definitions_by_ids(
                    guild, property_ids_needed
                ),
            )
            if property_ids_needed
            else {}
        )
    else:
        property_definitions = await properties_service.load_definitions_by_ids(
            session, property_ids_needed
        )

    # A list across communities draws no plug-in's values, so filters by none.
    plugin_fields = (
        {}
        if across_guilds_for is not None
        else await properties_service.filter_fields(session, plugin_field_ids)
    )
    tags = (
        await tags_service.condition_tags(session, user_conditions)
        if across_guilds_for is None
        else await _first_in_any_guild(
            session,
            across_guilds_for,
            guild_ids,
            lambda guild: tags_service.condition_tags(guild, user_conditions),
        )
        if tags_service.condition_tag_ids(user_conditions)
        else {}
    )

    return TaskListQuery(
        user_conditions=user_conditions,
        sort_fields=sort_fields,
        tz=tz,
        project_id=extract_condition_value(user_conditions, "project_id"),
        guild_ids=guild_ids,
        property_definitions=property_definitions,
        plugin_fields=plugin_fields,
        tags=tags,
    )


async def _first_in_any_guild[Row: PropertyDefinition | Tag](
    session: AsyncSession,
    current_user: User,
    guild_ids: list | None,
    load: Callable[[AsyncSession], Awaitable[dict[int, Row]]],
) -> dict[int, Row]:
    """The property definitions or tags a cross-guild ``/me`` list's filters
    need, ``load``-ed in each of the user's guild schemas.

    The ``/me`` session runs in the ``public`` search_path and cannot see any
    guild's tables, so they must be loaded under the same per-guild routing
    the aggregate list itself uses. An id is unique per guild schema; the
    compiled filter clause only needs the row's *type* (which typed column to
    compare), so the first guild that resolves an id wins and its type is
    reused for every guild's schema-local predicate."""
    target_guilds = await member_guild_ids(
        session, current_user.id, restrict_to=guild_ids
    )

    async def _fetch(guild_session, _guild_id: int):
        return list((await load(guild_session)).values())

    found = await gather_across_guilds(
        session, {current_user.id: target_guilds}, _fetch
    )
    merged: dict[int, Row] = {}
    for row in found:
        merged.setdefault(row.id, row)
    return merged


async def guild_task_query_builder(
    session,
    current_user: User | None,
    context: ActorContext,
    *,
    q: TaskListQuery,
    include_archived: bool,
    projects: Collection[int] | None = None,
):
    """The guild-scoped task visibility pipeline (guild scope, archived
    default, project DAC, filter conditions) as a statement-builder closure.
    Shared by ``list_tasks`` and the tasks export so an export always matches
    the on-screen list. Returns ``None`` when no project is reachable.

    ``projects`` names projects the caller has already been allowed, such as
    the ones an export carries: the list's own question about which projects
    the reader reaches is not asked again, and the filters only narrow."""
    access_conditions: list = []

    if not include_archived:
        # A task archived along with its project carries the project's own
        # stamp: it is that project's content, not something put away inside
        # it, so an archived project opened on its own still lists it.
        access_conditions.append(
            or_(Task.archived_at.is_(None), Task.archived_at == Project.archived_at)
        )

    allowed_ids: Collection[int] | None
    if projects is not None:
        allowed_ids = projects
    elif _names_tasks(q.user_conditions):
        # Read as each is on its own, under the table's rules alone: what has
        # been shared, and outside archived projects, is the spanning list's
        # question, not that of a task named by id (a Gantt's far ends).
        allowed_ids = None
    else:
        allowed_ids = await _allowed_project_ids(
            session,
            current_user,
            context,
            include_templates=q.project_id is not None,
            # Access takes the strict reading, not the one that decides whether
            # templates join the set.
            project_id=_confining_project_id(q.user_conditions),
        )
    if allowed_ids is not None:
        if not allowed_ids:
            return None
        access_conditions.append(ids_in(Task.project_id, allowed_ids))

    ctx = FieldContext(
        guild_id=context.guild_id,
        user_id=current_user.id if current_user is not None else None,
        property_definitions=q.property_definitions,
        plugin_fields=q.plugin_fields,
        tags=q.tags,
        tools=context.tools,
    )

    def build(stmt):
        stmt = stmt.join(Task.project).join(Project.initiative)
        stmt = stmt.where(*access_conditions)
        return _apply_task_conditions(stmt, q, ctx)

    return build


async def count_tasks_for_export(
    session,
    current_user: User,
    *,
    conditions: str | None = None,
    sort: str | None = None,
    tz: str | None = None,
    include_archived: bool = False,
) -> int:
    """Row count for an export snapshot — the cheap pre-render signal for the
    inline-vs-job auto-select and the export size ceiling."""
    q = await parse_task_list_query(session, conditions, sort, tz)
    build = await guild_task_query_builder(
        session,
        current_user,
        require_guild_context(session),
        q=q,
        include_archived=include_archived,
    )
    if build is None:
        return 0
    count_subq = build(select(Task.id)).subquery()
    return (await session.exec(select(func.count()).select_from(count_subq))).one()


async def task_ids_for_export(
    session,
    current_user: User,
    *,
    conditions: str | None = None,
    sort: str | None = None,
    tz: str | None = None,
    include_archived: bool = False,
    limit: int,
) -> list[int]:
    """The ids an export snapshot holds, up to ``limit``: what a grouped
    export counts its rows from."""
    q = await parse_task_list_query(session, conditions, sort, tz)
    build = await guild_task_query_builder(
        session,
        current_user,
        require_guild_context(session),
        q=q,
        include_archived=include_archived,
    )
    if build is None:
        return []
    return list(await session.exec(build(select(Task.id)).limit(limit)))


async def query_task_reads_for_export(
    session,
    current_user: User,
    *,
    conditions: str | None = None,
    sort: str | None = None,
    tz: str | None = None,
    include_archived: bool = False,
    max_rows: int,
) -> list[TaskListRead]:
    """The task list's own rows for an export: the ``list_tasks`` visibility,
    filters and order, unpaginated up to ``max_rows``, read as the list reads
    them, so an export holds what the list shows."""
    q = await parse_task_list_query(session, conditions, sort, tz)
    build = await guild_task_query_builder(
        session,
        current_user,
        require_guild_context(session),
        q=q,
        include_archived=include_archived,
    )
    if build is None:
        return []
    rows = list(await session.exec(list_row_statement(build, q).limit(max_rows)))
    return await list_reads(session, rows, routed_guild_id(session))


async def list_reads_by_id(
    session: AsyncSession, task_ids: Collection[int]
) -> dict[int, TaskListRead]:
    """The task list's rows for the tasks of these the session can read, by id."""
    if not task_ids:
        return {}
    rows = await session.exec(
        select(Task, *_DESCRIPTION_COLUMNS)
        .where(ids_in(Task.id, task_ids))
        .options(*_LIST_ROW_OPTIONS)
    )
    reads = await list_reads(session, list(rows), routed_guild_id(session))
    return {read.id: read for read in reads}


async def task_reads_by_id(
    session,
    current_user: User,
    project_ids: Collection[int],
    task_ids: Collection[int],
) -> dict[int, TaskListRead]:
    """The task list's rows for these tasks of these projects, archived ones
    included, by id: for an export that has already been allowed the projects
    and chosen their tasks (a project's report)."""
    if not task_ids:
        return {}
    q = await parse_task_list_query(session, None, None, None)
    build = await guild_task_query_builder(
        session,
        current_user,
        require_guild_context(session),
        q=q,
        include_archived=True,
        projects=project_ids,
    )
    if build is None:
        return {}
    statement = list_row_statement(build, q).where(ids_in(Task.id, task_ids))
    reads = await list_reads(
        session, list(await session.exec(statement)), routed_guild_id(session)
    )
    return {read.id: read for read in reads}


async def task_details_for_export(
    session, task_ids: list[int]
) -> tuple[dict[int, tuple[str | None, list]], dict[int, list[Comment]]]:
    """What a detailed report adds to listed tasks: each one's description and
    checklist, and its comments. Read under the caller's session, for tasks
    the list already let them see."""
    if not task_ids:
        return {}, {}
    details = {
        task_id: (description, checklist or [])
        for task_id, description, checklist in await session.exec(
            select(Task.id, Task.description, Task.checklist).where(
                ids_in(Task.id, task_ids)
            )
        )
    }
    return details, await _load_comments_for_tasks(session, task_ids)


async def _load_comments_for_tasks(
    session, task_ids: list[int]
) -> dict[int, list[Comment]]:
    """Non-deleted comments for the given tasks, author eager-loaded, grouped
    by task id and ordered oldest-first (reading order for a report)."""
    if not task_ids:
        return {}
    statement = (
        select(Comment)
        .where(
            said_on("task", task_ids),
            Comment.deleted_at.is_(None),
            in_thread(),
        )
        .options(selectinload(Comment.author))
        .order_by(Comment.created_at)
    )
    grouped: dict[int, list[Comment]] = {}
    for comment in await session.exec(statement):
        grouped.setdefault(comment.subject_id, []).append(comment)
    return grouped


def _task_calendar_window_clause(
    start_after: datetime | None, start_before: datetime | None
):
    """Keep only tasks that sit on a calendar within ``[start_after,
    start_before]`` — i.e. whose ``start_date`` OR ``due_date`` falls in the
    window (a task placed by either endpoint belongs on the calendar) — and the
    repeating ones whose upcoming occurrences may (``projected_occurrences``).

    Returns ``None`` when neither bound is given (no windowing). This is the
    aggregate's authoritative task window: the named params bound the task leg
    directly, so a caller never has to duplicate the window inside ``conditions``
    (and the cross-guild ``/me`` path can't express it there at all).
    """
    if start_after is None and start_before is None:
        return None
    field_clauses = []
    for field in (Task.start_date, Task.due_date):
        bounds = []
        if start_after is not None:
            bounds.append(field >= start_after)
        if start_before is not None:
            bounds.append(field <= start_before)
        field_clauses.append(and_(*bounds))
    repeating = [
        Task.recurrence.isnot(None),
        Task.recurrence_strategy != RecurrenceStrategy.rolling,
    ]
    if start_before is not None:
        repeating.append(Task.due_date <= start_before)
    if start_after is not None:
        repeating.append(
            or_(Task.recurrence_until.is_(None), Task.recurrence_until >= start_after)
        )
    return or_(*field_clauses, and_(*repeating))


def projected_occurrences(
    tasks: list[TaskListRead], start_after: datetime, start_before: datetime
) -> tuple[list[TaskListRead], list[TaskListRead]]:
    """The tasks placed in ``[start_after, start_before]`` by their own dates,
    and the upcoming occurrences of the repeating ones there.

    An occurrence is the task as its successor will be: the same task with its
    dates moved to the next start of its rule, until the series ends. A rolling
    series has none, since its next start waits on when the task is done.
    A window holding more than ``recurrence.MAX_EXPANDED`` of them is refused,
    for a shorter one."""

    def within(value: datetime | None) -> bool:
        return value is not None and start_after <= value <= start_before

    placed: list[TaskListRead] = []
    projected: list[TaskListRead] = []
    expanded = 0
    for task in tasks:
        if within(task.start_date) or within(task.due_date):
            placed.append(task)
        due = task.due_date
        if (
            not task.recurrence
            or due is None
            or task.recurrence_strategy == RecurrenceStrategy.rolling
        ):
            continue
        try:
            starts = recurrence.between(
                task.recurrence,
                task.recurrence_anchor or due,
                task.recurrence_shift,
                start_after,
                start_before,
                done=task.recurrence_anchor_count,
                at_most=recurrence.MAX_EXPANDED - expanded + 1,
            )
        except ValueError:
            continue
        expanded += len(starts)
        if expanded > recurrence.MAX_EXPANDED:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=CalendarEventMessages.WINDOW_TOO_FULL,
            )
        lead = due - task.start_date if task.start_date else None
        for start in starts:
            if start <= due or (
                task.recurrence_until is not None and start > task.recurrence_until
            ):
                continue
            projected.append(
                task.model_copy(
                    update={
                        "due_date": start,
                        "start_date": start - lead if lead is not None else None,
                    }
                )
            )
    return placed, projected


async def query_guild_tasks(
    session: AsyncSession,
    current_user: User,
    guild_context: ActorContext,
    *,
    conditions: str | None = None,
    sort: str | None = None,
    tz: str | None = None,
    include_archived: bool = False,
    start_after: datetime | None = None,
    start_before: datetime | None = None,
    initiative_id: int | None = None,
) -> list[TaskListRead]:
    """Fetch every guild task matching the filter (no pagination).

    Shared by the ``calendar-entries`` aggregate, whose date window is bounded so
    the whole matching set is small. Mirrors ``list_tasks`` minus paging: same
    parse → guild query builder → eager loads → sort → annotate → serialize path,
    so access + shaping are identical. ``start_after``/``start_before`` bound the
    result to the calendar window, and ``initiative_id`` to one initiative's
    projects, regardless of ``conditions``.
    """
    q = await parse_task_list_query(session, conditions, sort, tz)
    build = await guild_task_query_builder(
        session,
        current_user,
        guild_context,
        q=q,
        include_archived=include_archived,
    )
    if build is None:
        return []
    statement = list_row_statement(build, q)
    window = _task_calendar_window_clause(start_after, start_before)
    if window is not None:
        statement = statement.where(window)
    if initiative_id is not None:
        statement = statement.where(Project.initiative_id == initiative_id)
    rows = list((await session.exec(statement)).all())
    return await list_reads(session, rows, routed_guild_id(session))
