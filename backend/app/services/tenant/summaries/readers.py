"""Each kind's reader: the thing, loaded and refused as its own page loads
it, turned into the parts of a summary it has.

A reader is handed the row :func:`app.api.resource_access.load_kind` read for
the reader, and reads only what that row's own page reads, never what it is
linked to.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import selectinload
from sqlmodel import col, select

from app.core.file_types import FileKind, spec_of
from app.core.user_display import display_name
from app.db.query import ids_in, paginated_query
from app.db.session import routed_tools
from app.db.tool_rows import ToolRow, locate, row_of
from app.models.platform.user_profile_view import GuildMember
from app.models.tenant.calendar_event import CalendarEvent
from app.models.tenant.collection import Collection, CollectionFile
from app.models.tenant.contact import Contact
from app.models.tenant.file import File
from app.models.tenant.form import Form
from app.models.tenant.post import Post
from app.models.tenant.project import Project
from app.models.tenant.task import Task, TaskStatus, TaskStatusCategory
from app.models.tenant.wiki import WikiPage
from app.schemas.tenant.post_poll import serialize_poll
from app.schemas.tenant.summary import (
    SummaryAnswer,
    SummaryCard,
    SummaryCheck,
    SummaryColumn,
    SummaryList,
    SummaryOption,
    SummaryProgress,
    SummaryRead,
    SummaryTable,
    SummaryTableColumn,
    SummaryText,
)
from app.services import permissions
from app.services.export import values
from app.services.marketplace.widget_meta import in_language
from app.services.permissions import Action
from app.services.tenant import calendar_occurrences as occurrences
from app.services.tenant import forms as forms_service
from app.services.tenant import plugin_tool_rows as rows_service
from app.services.tenant import post_polls, share_requests, task_queries
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service
from app.services.tenant.summaries.parts import (
    MAX_TABLE_CELLS,
    MAX_TABLE_COLUMNS,
    Asked,
    described,
    field,
    ms,
    page,
    plain,
    sheet,
    tagged,
)

#: How many cards a column of a project's board, or a collection's list,
#: draws; each says how many it holds.
MAX_CARDS = 50

Reader = Callable[[Asked, Any], Awaitable[SummaryRead]]


async def _annotated(asked: Asked, row: Any) -> Any:
    await tags_service.annotate_tags(asked.session, [row])
    await properties_service.annotate_properties(asked.session, [row])
    return row


def _now() -> datetime:
    return datetime.now(UTC)


def _late(task: Task, now: datetime) -> bool:
    return (
        task.due_date is not None and task.completed_at is None and task.due_date < now
    )


async def project(asked: Asked, row: Project) -> SummaryRead:
    """Its fields, its progress, its description and a basic board: a column
    per status, empty ones too, of its tasks that are not archived."""
    session = asked.session
    await _annotated(asked, row)
    statuses = (
        await session.exec(
            select(TaskStatus)
            .where(TaskStatus.project_id == row.id)
            .order_by(col(TaskStatus.position), col(TaskStatus.id))
        )
    ).all()
    live = (Task.project_id == row.id, col(Task.archived_at).is_(None))
    counts: dict[int, int] = dict(
        (
            await session.exec(
                select(Task.task_status_id, func.count())
                .where(*live)
                .group_by(Task.task_status_id)
            )
        ).all()
    )
    ranked = (
        select(
            col(Task.id).label("id"),
            func.row_number()
            .over(partition_by=Task.task_status_id, order_by=(Task.position, Task.id))
            .label("rank"),
        )
        .where(*live)
        .subquery()
    )
    tasks = (
        await session.exec(
            select(Task)
            .join(ranked, ranked.c.id == Task.id)
            .where(ranked.c.rank <= MAX_CARDS)
            .options(selectinload(Task.assignees))  # type: ignore[arg-type]
            .order_by(col(Task.position), col(Task.id))
        )
    ).all()
    now = _now()
    board = [
        SummaryColumn(
            label=status.name,
            total=counts.get(status.id or 0, 0),
            cards=[
                SummaryCard(
                    title=task.title,
                    chips=[display_name(person) for person in task.assignees],
                    date=ms(task.due_date),
                    late=_late(task, now),
                    open=asked.item("task", task.id or 0),
                )
                for task in tasks
                if task.task_status_id == status.id
            ],
        )
        for status in statuses
    ]
    return SummaryRead(
        thing=asked.thing(),
        name=row.name,
        fields=[
            *field("start", "day", ms(row.start_date)),
            *field("end", "day", ms(row.end_date)),
            *tagged(asked, row),
        ],
        progress=SummaryProgress(
            done=sum(
                counts.get(status.id or 0, 0)
                for status in statuses
                if status.category is TaskStatusCategory.done
            ),
            total=sum(counts.values()),
        ),
        text=await described(asked, row.description),
        board=board,
    )


async def task(asked: Asked, row: Task) -> SummaryRead:
    """Its fields that have a value, its description and its checklist."""
    loaded = await task_queries.load_task(asked.session, row.id or 0) or row
    late = _late(loaded, _now())
    checks = [
        item
        for item in loaded.checklist or ()
        if isinstance(item, dict) and item.get("text")
    ]
    lines = await plain(asked, [str(item["text"]) for item in checks])
    return SummaryRead(
        thing=asked.thing(),
        name=loaded.title,
        fields=[
            *field("status", "text", loaded.task_status.name),
            *field("assignees", "names", [display_name(p) for p in loaded.assignees]),
            *field("priority", "text", loaded.priority.value),
            *field("start", "date", ms(loaded.start_date)),
            *field("due", "date", ms(loaded.due_date), late=late),
            *field("type", "text", loaded.task_type.name if loaded.task_type else None),
            *tagged(asked, loaded),
        ],
        text=await described(asked, loaded.description),
        checklist=[
            SummaryCheck(text=line, done=bool(item.get("done")))
            for item, line in zip(checks, lines, strict=True)
        ]
        or None,
    )


async def file(asked: Asked, row: File) -> SummaryRead:
    """A document's page, a spreadsheet's sheet, a picture or a whiteboard,
    a link's address; and the fields every file has."""
    await _annotated(asked, row)
    kind = spec_of(row.file_type).kind
    version = row.current_version
    parts: dict[str, Any] = {}
    anchor = None
    if kind in (FileKind.document, FileKind.link):
        content = (
            await asked.session.exec(select(File.content).where(File.id == row.id))
        ).first()
        if kind is FileKind.document:
            parts, anchor = await page(asked, content)
        else:
            url = (content or {}).get("url")
            parts["fields"] = field(
                "address", "text", url if isinstance(url, str) else None
            )
    elif kind is FileKind.spreadsheet:
        parts = await sheet(asked, row.id or 0)
    elif kind in (FileKind.image, FileKind.whiteboard):
        parts["picture"] = True
    return SummaryRead(
        thing=asked.thing(anchor),
        name=row.name,
        **{
            **parts,
            "fields": [
                *parts.get("fields", []),
                *field("size", "number", version.file_size if version else None),
                *field(
                    "file_name", "text", version.original_filename if version else None
                ),
                *field(
                    "versions", "number", version.version_number if version else None
                ),
                *field("updated", "date", ms(row.updated_at)),
                *tagged(asked, row),
            ],
        },
    )


async def collection(asked: Asked, row: Collection) -> SummaryRead:
    """Its fields, its description and its files, with how many more there
    are, the ones the reader cannot open counted too."""
    session = asked.session
    await _annotated(asked, row)
    in_it = (
        CollectionFile.collection_id == row.id,
        col(File.archived_at).is_(None),
    )
    files = (
        await session.exec(
            select(File.id, File.name, File.updated_at)
            .join(CollectionFile, col(CollectionFile.file_id) == File.id)
            .where(*in_it)
            .order_by(col(File.name), col(File.id))
            .limit(MAX_CARDS)
        )
    ).all()
    shown = (
        await session.exec(
            select(func.count())
            .select_from(File)
            .join(CollectionFile, col(CollectionFile.file_id) == File.id)
            .where(*in_it)
        )
    ).one()
    hidden = (
        await share_requests.hidden_file_counts(
            session, user_id=asked.context.user_id, collection_ids=[row.id or 0]
        )
    ).get(row.id or 0, (0, 0))[0]
    return SummaryRead(
        thing=asked.thing(),
        name=row.name,
        fields=tagged(asked, row),
        text=await described(asked, row.description),
        entries=SummaryList(
            items=[
                SummaryCard(
                    title=name, date=ms(updated), open=asked.item("file", file_id)
                )
                for file_id, name, updated in files
            ],
            total=shown + hidden,
        ),
    )


async def calendar_event(asked: Asked, row: CalendarEvent) -> SummaryRead:
    """When, where, its description and who is coming: for a repeating
    event, its next occurrence's."""
    session = asked.session
    start, occurrence = row.start_at, None
    if row.recurrence:
        upcoming = occurrences.next_event(
            row, await occurrences.overrides(session, row), _now()
        )
        if upcoming is not None:
            start, occurrence = upcoming
    answers = (
        await occurrences.answers_for(session, row.id, occurrence)
        if occurrence is not None
        else await occurrences.answers_on(session, row)
    )
    by_answer: dict[str, list[str]] = {}
    for attendee in row.attendees:
        answer = answers.get(attendee.user_id)
        by_answer.setdefault(answer.value if answer else "pending", []).append(
            display_name(attendee.user, asked.former)
        )
    when = "day" if row.all_day else "date"
    return SummaryRead(
        thing=asked.thing(),
        name=row.title,
        fields=[
            *field("starts", when, ms(start)),
            *field("ends", when, ms(start + (row.end_at - row.start_at))),
            *field("repeats", "boolean", True if row.recurrence else None),
            *field("location", "text", row.location),
            *(
                item
                for answer in ("accepted", "tentative", "declined", "pending")
                for item in field(f"rsvp.{answer}", "names", by_answer.get(answer))
            ),
            *tagged(asked, row),
        ],
        text=await described(asked, row.description),
    )


async def wiki_page(asked: Asked, row: WikiPage) -> SummaryRead:
    """The page, whole or one section."""
    await _annotated(asked, row)
    parts, anchor = await page(asked, row.content)
    return SummaryRead(
        thing=asked.thing(anchor),
        name=row.title,
        **{**parts, "fields": tagged(asked, row)},
    )


async def post(asked: Asked, row: Post) -> SummaryRead:
    """Who posted it and when, its body, and its poll as the reader may see
    it. Reading it marks nothing read."""
    await _annotated(asked, row)
    parts, anchor = await page(asked, row.body)
    answers = None
    if row.poll is not None:
        await post_polls.annotate_poll_state(
            asked.session, [row], user_id=asked.context.user_id
        )
        poll = serialize_poll(row.poll)
        answers = [
            SummaryAnswer(
                question=poll.question or row.name,
                answered=poll.total_voters,
                options=[
                    SummaryOption(label=option.text, count=option.vote_count)
                    for option in poll.options
                ],
            )
        ]
    return SummaryRead(
        thing=asked.thing(anchor),
        name=row.name,
        answers=answers,
        **{
            **parts,
            "fields": [
                *field("author", "text", display_name(row.creator, asked.former)),
                *field("posted", "date", ms(row.published_at or row.created_at)),
                *tagged(asked, row),
            ],
        },
    )


async def contact(asked: Asked, row: Contact) -> SummaryRead:
    """Person or organization, how to reach it, its tags and properties."""
    await _annotated(asked, row)
    return SummaryRead(
        thing=asked.thing(),
        name=row.name,
        fields=[
            *field(
                "contact", "text", "organization" if row.is_organization else "person"
            ),
            *(
                item
                for detail in ("emails", "phones", "addresses", "websites")
                for item in field(
                    detail,
                    "names",
                    [
                        entry["value"]
                        for entry in getattr(row, detail) or ()
                        if isinstance(entry, dict) and entry.get("value")
                    ],
                )
            ),
            *tagged(asked, row),
        ],
    )


_MARKDOWN = re.compile(r"([\\`*_\[\]#<>|])")


def _escaped(text: str) -> str:
    return _MARKDOWN.sub(r"\\\1", text)


async def form(asked: Asked, row: Form) -> SummaryRead:
    """To somebody who can edit it, how its current version was answered;
    to anybody else, its questions, section by section."""
    session = asked.session
    await _annotated(asked, row)
    version = await forms_service.current_version_or_none(session, row.id or 0)
    read = await forms_service.read_version(session, version) if version else None
    questions = {
        question.key: question.definition
        for section in (read.sections if read else ())
        for question in section.questions
    }
    text = await described(asked, row.description)
    if version is None or not permissions.allows(row, Action.edit):
        listed = "\n\n".join(
            "\n".join(
                ([f"### {_escaped(section.title)}"] if section.title else [])
                + [f"- {_escaped(q.definition.name)}" for q in section.questions]
            )
            for section in (read.sections if read else ())
        )
        words = "\n\n".join(part for part in (text and text.markdown, listed) if part)
        return SummaryRead(
            thing=asked.thing(),
            name=row.name,
            fields=tagged(asked, row),
            text=SummaryText(markdown=words) if words else None,
        )
    total, answered = await forms_service.summarize(session, version)
    answers = []
    for question, count, options in answered:
        definition = questions.get(question.key)
        labels = {
            o.value: o.label for o in (definition.options if definition else None) or ()
        }
        answers.append(
            SummaryAnswer(
                question=definition.name if definition else question.key,
                answered=count,
                options=[
                    SummaryOption(label=labels.get(slug, slug), count=picked)
                    for slug, picked in options.items()
                ]
                if options is not None
                else None,
            )
        )
    return SummaryRead(
        thing=asked.thing(),
        name=row.name,
        fields=[*field("responses", "number", total), *tagged(asked, row)],
        text=text,
        answers=answers,
    )


_FIELD_TYPES = {
    "number": "number",
    "counter": "number",
    "currency": "number",
    "scale": "number",
    "checkbox": "boolean",
    "date": "day",
    "datetime": "date",
    "user_reference": "names",
    "multi_select": "names",
}


def _cell(declared: Any, value: Any, names: dict[int, str], asked: Asked) -> Any:
    """A plug-in field's value, as a summary carries its type."""
    kind = declared["kind"]
    if value is None:
        return None
    if kind == "user_reference":
        return [names.get(value, asked.former)]
    if kind in ("date", "datetime"):
        return ms(value)
    if kind in ("select", "multi_select"):
        labels = {
            option.get("value"): in_language(option.get("label"), asked.locale)
            for option in declared.get("options") or ()
        }
        if kind == "select":
            return labels.get(value) or str(value)
        return [labels.get(each) or str(each) for each in value]
    if kind == "checkbox":
        return bool(value) if isinstance(value, bool) else None
    return values.plugin_value(value, kind, asked.locale, None)


async def plugin_row(asked: Asked, row: ToolRow) -> SummaryRead:
    """A tool plug-in's row: its fields in the order its tool declares them,
    its tags and properties, and each item table under it."""
    session = asked.session
    tools = routed_tools(session)
    located = locate(tools, asked.kind)
    assert located is not None  # load_kind found the row by it
    tables = []
    for child in rows_service.children(located, tools):
        columns = list(rows_service.declared_fields(child).items())[
            : MAX_TABLE_COLUMNS - 1
        ]
        found, total, _ = await paginated_query(
            session,
            *rows_service.listed(
                child, tools, row.id, archived=False, context=asked.context
            ),
            1,
            MAX_TABLE_CELLS // (len(columns) + 1),
        )
        tables.append(
            (child, columns, [row_of(child.table, each) for each in found], total)
        )
    reads = await rows_service.serialize(session, asked.context, located, [row])
    declared = rows_service.declared_fields(located)
    people = {
        person
        for read in reads
        for person in read.people.values()
        if isinstance(person, int)
    } | {
        person
        for _, columns, items, _ in tables
        for key, spec in columns
        if spec["kind"] == "user_reference"
        for item in items
        if isinstance(person := item.values.get(key), int)
    }
    names: dict[int, str] = (
        dict(
            (
                await session.exec(
                    select(GuildMember.id, GuildMember.display_name).where(
                        ids_in(col(GuildMember.id), people)
                    )
                )
            ).all()
        )
        if people
        else {}
    )
    read = reads[0]
    fields = []
    for key, spec in declared.items():
        value = _cell(spec, {**read.fields, **read.people}.get(key), names, asked)
        if value is not None and value != "" and value != []:
            fields.append(
                {
                    "label": in_language(spec.get("name"), asked.locale) or key,
                    "type": _FIELD_TYPES.get(spec["kind"], "text"),
                    "value": value,
                }
            )
    summary_tables = []
    for child, columns, items, total in tables:
        summary_tables.append(
            SummaryTable(
                title=in_language(child.declared.get("name"), asked.locale),
                columns=[
                    SummaryTableColumn(name="", type="text"),
                    *(
                        SummaryTableColumn(
                            name=in_language(spec.get("name"), asked.locale) or key,
                            type=_FIELD_TYPES.get(spec["kind"], "text")
                            if spec["kind"] not in ("user_reference", "multi_select")
                            else "text",
                        )
                        for key, spec in columns
                    ),
                ],
                rows=[
                    [
                        item.name,
                        *(
                            ", ".join(cell) if isinstance(cell, list) else cell
                            for key, spec in columns
                            for cell in [
                                _cell(spec, item.values.get(key), names, asked)
                            ]
                        ),
                    ]
                    for item in items
                ],
                truncated=total > len(items),
            )
        )
    return SummaryRead.model_validate(
        {
            "thing": asked.thing(),
            "name": row.name,
            "fields": [
                *fields,
                *tagged(
                    asked, SimpleNamespace(tags=read.tags, properties=read.properties)
                ),
            ],
            "tables": summary_tables,
        }
    )


#: A reader for every built-in kind a summary takes. A tool plug-in's kinds
#: are read by :func:`plugin_row`.
READERS: dict[str, Reader] = {
    "project": project,
    "task": task,
    "file": file,
    "collection": collection,
    "calendar_event": calendar_event,
    "wiki_page": wiki_page,
    "post": post,
    "contact": contact,
    "form": form,
}
