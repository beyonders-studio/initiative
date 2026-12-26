"""TickTick's CSV backup → this app's project envelope.

Pure, like every mapper here: text in, the document an ordinary import
already applies out.

**How the file is shaped.** A TickTick backup opens with a few lines of its
own metadata and only then the header row, so the header is found by looking
for it rather than by skipping a fixed number of lines — the preamble has
changed length between releases.

One file holds every list in the account. A list is what this app calls a
project, so the import takes one at a time and the wizard asks which. Within
a list, ``Column Name`` is the board column a task sits in, and those become
the project's statuses.

A row with a ``parentId`` is a subtask, and becomes a task that is part of its
parent. A task's own checklist is written into ``Content``, each item after a
``▫``, or a ``▪`` once it is ticked.
"""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from app.models.tenant.task import TaskPriority, TaskStatusCategory
from app.services.import_engine.mapping import (
    DEFAULT_TAG_COLOR,
    POSITION_STEP,
    MappedProject,
    SourceOption,
    build_envelope,
    category_for_name,
    dedupe_names,
    iso_from_timestamp,
    place_tasks,
    repeat_fields,
    subtask_of,
)

#: TickTick's scale skips values, so this is a lookup rather than a range.
PRIORITY_BY_TICKTICK: dict[int, TaskPriority] = {
    0: TaskPriority.low,
    1: TaskPriority.low,
    3: TaskPriority.medium,
    5: TaskPriority.high,
}

#: ``Status`` values that mean the work is over. ``-1`` is TickTick's "won't
#: do", which is finished with rather than done, but it is still not open.
COMPLETED_STATUSES = {1, 2, -1}

#: What a task with no board column is placed under.
NO_COLUMN = "No Column"


def _find_header(lines: list[str]) -> int:
    """Where the real CSV starts, past TickTick's own preamble."""
    for index, line in enumerate(lines):
        if "List Name" in line and "Title" in line:
            return index
    return -1


def _rows(content: str) -> list[dict[str, str]]:
    text = content.lstrip("﻿")
    lines = text.splitlines(keepends=True)
    start = _find_header(lines)
    if start == -1:
        return []
    reader = csv.DictReader(io.StringIO("".join(lines[start:])))
    return [
        {(key or "").strip(): (value or "") for key, value in row.items()}
        for row in reader
    ]


def _cell(row: dict[str, str], name: str) -> str:
    return (row.get(name) or "").strip()


def _int(value: str, default: int) -> int:
    try:
        return int(float(value))
    except TypeError, ValueError:
        return default


#: One checklist item in ``Content``, after its mark.
_CHECKLIST_ITEM = re.compile(r"([▫▪])([^▫▪]*)")


def _content(row: dict[str, str]) -> tuple[str, list[dict[str, Any]]]:
    """A task's description, and its checklist when it is written as one."""
    content = _cell(row, "Content")
    if _cell(row, "Is Check list").upper() != "Y":
        return content, []
    items = [
        {"text": text.strip(), "done": mark == "▪"}
        for mark, text in _CHECKLIST_ITEM.findall(content)
        if text.strip()
    ]
    return re.split("[▫▪]", content, maxsplit=1)[0].strip(), items


def _column(
    row: dict[str, str], by_id: dict[str, dict[str, str]], found: dict[str, str]
) -> str:
    """The board column a task is in: a subtask with none is in its parent's.

    ``found`` keeps the answer for each row passed on the way up, by id, so a
    long chain is walked once.
    """
    above: set[str] = set()
    here = row
    while not (
        column := _cell(here, "Column Name") or found.get(_cell(here, "taskId"), "")
    ):
        parent = _cell(here, "parentId")
        if parent in above or parent not in by_id:
            column = NO_COLUMN
            break
        above.add(parent)
        here = by_id[parent]
    found.update(dict.fromkeys(above, column))
    return column


def _list_name(row: dict[str, str]) -> str:
    """A list, qualified by its folder when it has one — two lists can share
    a name in different folders, and the import would otherwise merge them."""
    name = _cell(row, "List Name")
    folder = _cell(row, "Folder Name")
    return f"{folder} / {name}" if folder and name else name


def preview(content: str) -> list[SourceOption]:
    """Every list in the backup, largest first."""
    counts: dict[str, int] = {}
    for row in _rows(content):
        name = _list_name(row)
        if not name or not _cell(row, "Title"):
            continue
        counts[name] = counts.get(name, 0) + 1
    return sorted(
        (
            SourceOption(key=name, name=name, task_count=count)
            for name, count in counts.items()
        ),
        key=lambda option: (-option.task_count, option.name),
    )


def build_project_envelope(
    content: str,
    *,
    selection: str,
    app_version: str,
) -> MappedProject:
    """One TickTick list as the envelope an ordinary import applies."""
    rows = [row for row in _rows(content) if _list_name(row) == selection]
    column_names: list[str] = []
    tasks: list[dict[str, Any]] = []
    by_id = {
        task_id: row
        for row in rows
        if (task_id := _cell(row, "taskId")) and _cell(row, "Title")
    }
    columns: dict[str, str] = {}
    finished: list[dict[str, Any]] = []
    skipped = 0

    for row in rows:
        title = _cell(row, "Title")
        if not title:
            skipped += 1
            continue

        status_value = _int(_cell(row, "Status"), 0)
        done = status_value in COMPLETED_STATUSES
        parent = _cell(row, "parentId")
        column = _column(row, by_id, columns)
        if (
            not done
            and not _cell(row, "Column Name")
            and category_for_name(column) is TaskStatusCategory.done
        ):
            # Still open under a parent in a done column.
            column = NO_COLUMN
        if column not in column_names:
            column_names.append(column)

        description, checklist = _content(row)
        task: dict[str, Any] = {
            "title": title,
            "description": description or None,
            "status_name": column,
            "priority": PRIORITY_BY_TICKTICK.get(
                _int(_cell(row, "Priority"), 0), TaskPriority.low
            ).value,
            # TickTick's own ``Order`` is an opaque sort key, so position
            # comes from the order of the file — which is the order it was
            # written in, and the order a person last saw.
            "position": (len(tasks) + 1) * POSITION_STEP,
            "tags": [
                {"name": tag, "color": DEFAULT_TAG_COLOR}
                for tag in dedupe_names(_cell(row, "Tags").split(","))
            ],
            "assignee_handles": [],
            "checklist": checklist,
            "properties": [],
            # One whose parent is in another list is a task on its own.
            "links": [subtask_of(f"ticktick:{parent}")] if parent in by_id else [],
            "comments": [],
        }
        for field, column_name in (
            ("due_date", "Due Date"),
            ("start_date", "Start Date"),
            ("created_at", "Created Time"),
            ("completed_at", "Completed Time"),
        ):
            stamp = iso_from_timestamp(_cell(row, column_name))
            if stamp:
                task[field] = stamp
        # The Repeat column is an RRULE, picked in the task's own zone. A
        # finished task holds no repeat here; the series goes on in its next.
        if not done:
            task.update(
                repeat_fields(
                    _cell(row, "Repeat"),
                    task.get("due_date"),
                    _cell(row, "Timezone") or None,
                )
            )
        task_id = _cell(row, "taskId")
        if task_id:
            task["external_ref"] = f"ticktick:{task_id}"
        tasks.append(task)
        if done:
            finished.append(task)

    statuses = place_tasks(tasks, column_names, finished=finished)

    return MappedProject(
        envelope=build_envelope(
            name=selection.rsplit(" / ", 1)[-1],
            description=None,
            statuses=statuses,
            tasks=tasks,
            app_version=app_version,
            source_url="https://ticktick.com",
        ),
        skipped_rows=skipped,
    )


__all__ = ["build_project_envelope", "preview"]
