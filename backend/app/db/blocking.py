"""What it means for a thing to still be standing in another thing's way.

A dependency records that one thing waits on another. Whether it is *still*
waiting is a different question, and the answer is a product rule that
differs per kind: a task is done when somebody moved it to a done column, an
event is over when it has happened, a counter is finished when it reaches the
number it was counting to. A task, an event and a project also start, and a
dependency that waits for that (``app.core.relationships.WAITS_FOR_START``) is
over once they have.

This is the one place that answers it. The entries are judgement calls rather
than a law — a kind earns one when there is an honest, cheap reading of
"finished" on the row itself. A tool plug-in's item says its own, as the
``open_while`` it declares: one condition on one of its fields, read here into
the same kind of expression. A kind with neither reports ``None``, which is the
truthful answer for something that never finishes rather than a ``False``
standing in for one, and nothing counts it as a blocker.

Each rule is a SQL expression over the kind's own table, so the two readers —
the far end of an edge (:mod:`app.db.reference_targets`) and a task's blocker
count (``app.services.tenant.task_queries``) — work from one definition and
cannot drift.
"""

from __future__ import annotations

import operator
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Table,
    and_,
    any_,
    case,
    exists,
    func,
    literal_column,
    null,
    or_,
    select,
    true,
)
from sqlalchemy.sql.elements import ColumnElement, Null

if TYPE_CHECKING:
    from app.core.tool_set import ToolSet


def _project_has_work_left(projects: Table) -> ColumnElement:
    """A project is finished when its tasks are, and not before.

    Two readings, because "all of them are done" is vacuously true of a project
    with no tasks at all — and a project nobody has filled in yet is the one
    thing it certainly is not: finished. So an empty project is outstanding,
    and a project stops blocking only once it has had work in it and all of
    that work is done.

    Archived and trashed tasks are not work anybody is waiting on, so they
    neither keep a project open nor count as the work that closes it.
    """
    from sqlmodel import SQLModel

    tasks = SQLModel.metadata.tables["tasks"]
    live = (
        tasks.c["project_id"] == projects.c["id"],
        tasks.c["archived_at"].is_(None),
        tasks.c["deleted_at"].is_(None),
    )
    return or_(
        ~exists(select(1).select_from(tasks).where(*live)),
        exists(
            select(1).select_from(tasks).where(*live, tasks.c["completed_at"].is_(None))
        ),
    )


def _started_statuses(*where: Callable[[Table], ColumnElement]) -> Any:
    """The ids of the statuses whose tasks have started: those in progress or
    done."""
    from sqlmodel import SQLModel

    from app.models.tenant.task import TaskStatusCategory

    statuses = SQLModel.metadata.tables["task_statuses"]
    started = (TaskStatusCategory.in_progress, TaskStatusCategory.done)
    return (
        select(statuses.c["id"])
        .where(statuses.c["category"].in_(started), *(w(statuses) for w in where))
        .correlate_except(statuses)
    )


def _task_not_started(tasks: Table) -> ColumnElement:
    """A task has started once it is in an in progress or a done column."""
    return ~exists(_started_statuses(lambda s: s.c["id"] == tasks.c["task_status_id"]))


def _project_not_started(projects: Table) -> ColumnElement:
    """A project has started once any of its tasks has, archived and trashed
    ones aside as :func:`_project_has_work_left` leaves them.

    The project's started statuses are read first and its tasks compared with
    them as an array: a comparison Postgres makes before it asks a row's
    policy, so a project with a thousand tasks not started asks none.
    """
    from sqlmodel import SQLModel

    tasks = SQLModel.metadata.tables["tasks"]
    started = _started_statuses(lambda s: s.c["project_id"] == projects.c["id"])
    return ~exists(
        select(1)
        .select_from(tasks)
        .where(
            tasks.c["project_id"] == projects.c["id"],
            tasks.c["archived_at"].is_(None),
            tasks.c["deleted_at"].is_(None),
            tasks.c["task_status_id"] == any_(func.array(started.scalar_subquery())),
        )
    )


#: The waiting end of an edge, as the SQL of its kind and its id: what a rule
#: that depends on who is waiting reads (:data:`OPEN_FOR`).
Near = tuple[ColumnElement, ColumnElement]


#: What a person answers a form for on their own behalf: their RSVP to an
#: event, their joining an initiative. Anything else that waits on a form
#: answered for each item waits on anybody's answer about it.
ANSWERED_BY_EACH = ("calendar_event", "initiative")


def asks(forms: Table) -> ColumnElement:
    """Whether the form asks anything: it is published, and neither archived
    nor in the trash. A form that asks nothing holds nothing up."""
    from sqlmodel import SQLModel

    versions = SQLModel.metadata.tables["form_versions"]
    return and_(
        forms.c["archived_at"].is_(None),
        forms.c["deleted_at"].is_(None),
        exists(
            select(1)
            .select_from(versions)
            .where(
                versions.c["form_id"] == forms.c["id"],
                versions.c["published_at"].is_not(None),
            )
            .correlate_except(versions)
        ),
    )


def counting(forms: Table, responses: Table) -> tuple[ColumnElement, ...]:
    """A response that answers the form: submitted, not in the trash, and to a
    version that still counts."""
    from sqlmodel import SQLModel

    versions = SQLModel.metadata.tables["form_versions"]
    return (
        responses.c["form_id"] == forms.c["id"],
        responses.c["submitted_at"].is_not(None),
        responses.c["deleted_at"].is_(None),
        exists(
            select(1)
            .select_from(versions)
            .where(
                versions.c["id"] == responses.c["form_version_id"],
                versions.c["version_number"] >= forms.c["counts_from_version"],
            )
            .correlate_except(versions)
        ),
    )


def _form_unanswered(forms: Table, near: Near | None) -> ColumnElement:
    """A form stands in the way until it is answered, as its **Answers**
    setting says: once by the reader, for a form answered once per person;
    about the waiting thing, for a form answered for each item, by the reader
    where they answer it for themselves (:data:`ANSWERED_BY_EACH`) and by
    anybody otherwise. Only a response :func:`counting` answers it, and a form
    that :func:`asks` nothing has no answer. Without a waiting end to read, a
    form answered for each item has none either.

    Responses are read as the reader may read them, and one about a thing is
    read by whoever reads that thing.
    """
    from sqlmodel import SQLModel

    from app.db import gucs

    responses = SQLModel.metadata.tables["form_responses"]
    answer = counting(forms, responses)
    by_reader = responses.c["respondent_id"] == literal_column(str(gucs.USER_ID))

    def unanswered(*where: ColumnElement) -> ColumnElement:
        # Each lookup reads only the responses: the form, and the edge whose
        # waiting end ``near`` names, are the enclosing query's rows.
        return ~exists(
            select(1)
            .select_from(responses)
            .where(*answer, *where)
            .correlate_except(responses)
        )

    per_person = (forms.c["answers_per"] == "person", unanswered(by_reader))
    if near is None:
        return case((~asks(forms), null()), per_person, else_=null())
    about = (
        responses.c["subject_kind"] == near[0],
        responses.c["subject_id"] == near[1],
    )
    return case(
        (~asks(forms), null()),
        per_person,
        (near[0].in_(ANSWERED_BY_EACH), unanswered(*about, by_reader)),
        else_=unanswered(*about),
    )


#: Table name -> "this row is still outstanding" for whatever is waiting on it,
#: for a kind whose answer depends on that (``near``, or None where nothing
#: names the waiting end).
OPEN_FOR: dict[str, Callable[[Table, Near | None], ColumnElement]] = {
    "forms": _form_unanswered,
}

#: Table name -> "this row is still outstanding". Keyed by table rather than by
#: :class:`SearchEntityType` to match how ``reference_targets`` and
#: ``INITIATIVE_PATHS`` address a kind.
OPEN_WHEN: dict[str, Callable[[Table], ColumnElement]] = {
    # Set when the task entered a done-category status and cleared when it
    # leaves one, by ``app.services.tenant.task_completion``.
    "tasks": lambda t: t.c["completed_at"].is_(None),
    # An event blocks until it has passed. A RECURRING one never passes, so it
    # answers NULL rather than "finished": it has no last occurrence for an end
    # date to be the end of, and calling it finished would strike it through on
    # every surface that dims a blocker somebody has dealt with.
    "calendar_events": lambda t: case(
        (t.c["recurrence"].isnot(None), null()),
        else_=t.c["end_at"] > func.now(),
    ),
    # A project finishes when the work in it does — see the function.
    "projects": _project_has_work_left,
    # A response stands in the way until it is submitted.
    "form_responses": lambda t: t.c["submitted_at"].is_(None),
}


#: Table name -> "this row has yet to start", for the kinds that start: what a
#: dependency that waits for its target to start asks in place of the rules
#: above.
UNSTARTED_WHEN: dict[str, Callable[[Table], ColumnElement]] = {
    "tasks": _task_not_started,
    # Recurring, it has no one start, as it has no one end.
    "calendar_events": lambda t: case(
        (t.c["recurrence"].isnot(None), null()),
        else_=t.c["start_at"] > func.now(),
    ),
    "projects": _project_not_started,
}


#: How a declared ``open_while`` compares a number or counter field
#: (``app.services.marketplace.tool_plugins``).
_COMPARISONS: dict[str, Callable[[Any, Any], ColumnElement]] = {
    "below": operator.lt,
    "at_most": operator.le,
    "above": operator.gt,
    "at_least": operator.ge,
    "equals": operator.eq,
    "not_equals": operator.ne,
}


def _declared(table: Table) -> ColumnElement | None:
    """The "still outstanding" a tool plug-in's item declares
    (``open_while``), over its table, or None where it declares none.

    The declaration is one condition on one field, checked when the plug-in
    was registered: a number or counter field compared with another such
    field or with a value, a checkbox ticked or not (an unticked one is never
    NULL here), a select among some of its options, a date or datetime not yet
    passed. A value is a bound parameter. A field left empty compares as NULL,
    which, as a counter with no ``max`` does, has no answer.
    """
    from app.db.plugin_tools import DECLARED

    condition = (table.info.get(DECLARED) or {}).get("open_while")
    if condition is None:
        return None
    column = table.c[condition["field"]]
    ((term, value),) = ((k, v) for k, v in condition.items() if k != "field")
    if term in _COMPARISONS:
        operand = table.c[value["field"]] if isinstance(value, dict) else value
        return _COMPARISONS[term](column, operand)
    if term == "is":
        return column.is_(true()) if value else column.is_not(true())
    if term == "in":
        return column.in_(value)
    # ``not_passed``: a date is still to come through its own day.
    if column.info["field"] == "date":
        return column >= func.current_date()
    return column > func.now()


def open_expr(
    table: Table, near: Near | None = None, *, start: bool = False
) -> ColumnElement:
    """This kind's "still outstanding" reading, for what is waiting on it
    when ``near`` names that, or NULL where it has none. With ``start``, for
    what waits for it to start rather than to finish."""
    if start:
        unstarted = UNSTARTED_WHEN.get(table.name)
        return null() if unstarted is None else unstarted(table)
    if (waits := OPEN_FOR.get(table.name)) is not None:
        return waits(table, near)
    rule = OPEN_WHEN.get(table.name)
    if rule is not None:
        return rule(table)
    declared = _declared(table)
    return null() if declared is None else declared


def still_open(
    tools: ToolSet, kind: str, target_id: ColumnElement, near: Near, *, start: bool
) -> ColumnElement | None:
    """Whether the ``kind`` of thing ``target_id`` names still holds up the
    waiting end ``near`` names (:func:`open_expr`), in a community with
    ``tools``. None for a kind with no rule, which holds nothing up."""
    table = tools.tables.get(tools.kind_tables.get(kind, ""))
    if table is None:
        return None
    rule = open_expr(table, near, start=start)
    if isinstance(rule, Null):
        return None
    return exists(select(1).select_from(table).where(table.c["id"] == target_id, rule))
