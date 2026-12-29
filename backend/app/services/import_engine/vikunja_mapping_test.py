"""Vikunja's ``data.json`` as this app's project envelope.

As with every mapper here, the last test is the load-bearing one: the result
has to validate as a real ``ProjectExportEnvelope``, because the apply path
knows nothing about Vikunja.
"""

import json

import pytest

from app.core.relationships import RelationshipType
from app.models.tenant.task import TaskPriority, TaskStatusCategory
from app.schemas.tenant.project_export import ProjectExportEnvelope
from app.services.import_engine import vikunja_mapping as vm


def _task(**over):
    task = {"id": 1, "title": "A task", "done": False}
    task.update(over)
    return task


def _project(**over):
    project = {"id": 7, "title": "Work", "buckets": [], "tasks": []}
    project.update(over)
    return project


def _doc(*projects):
    return json.dumps(list(projects))


def _build(content, selection="7"):
    return vm.build_project_envelope(content, selection=selection, app_version="1.2.3")


# --- the HTML Vikunja writes into a description ----------------------------


def test_a_description_becomes_markdown_and_gives_up_its_checklist():
    html = (
        "<p>Do the thing</p>"
        '<ul data-type="taskList">'
        '<li data-checked="true" data-type="taskItem"><p>First</p></li>'
        '<li data-checked="false" data-type="taskItem"><p>Second</p></li>'
        "</ul>"
    )
    items, remaining = vm.extract_task_list_items(html)
    assert items == [
        {"content": "First", "is_completed": True},
        {"content": "Second", "is_completed": False},
    ]
    assert "taskItem" not in remaining
    assert vm.html_to_markdown(remaining) == "Do the thing"

    # A heading ends at its line break, so one newline after it is enough.
    html = "<h2>Heading</h2><p>Some <strong>bold</strong> and <em>italic</em>.</p>"
    assert vm.html_to_markdown(html) == "## Heading\nSome **bold** and *italic*."

    assert vm.html_to_markdown("<p>a &amp; b &lt;c&gt;</p>") == "a & b <c>"

    assert vm.html_to_markdown("") == ""
    assert vm.extract_task_list_items("") == ([], "")


# --- which project --------------------------------------------------------


def test_preview_lists_projects_with_tasks_largest_first():
    content = _doc(
        _project(id=1, title="Small", tasks=[_task()]),
        _project(id=2, title="Big", tasks=[_task(), _task(), _task()]),
        _project(id=3, title="Empty", tasks=[]),
    )
    assert [(o.key, o.name, o.task_count) for o in vm.preview(content)] == [
        ("2", "Big", 3),
        ("1", "Small", 1),
    ]

    # A document that is not an array is refused, and so is choosing a
    # project that is not there.
    with pytest.raises(ValueError):
        vm.preview(json.dumps({"projects": []}))
    with pytest.raises(ValueError):
        _build(_doc(_project(id=7)), selection="99")


# --- the fields the old importer dropped -----------------------------------


def test_a_task_keeps_its_labels_dates_priority_people_and_identifier():
    # Labels become tags.
    mapped = _build(
        _doc(
            _project(
                tasks=[
                    _task(labels=[{"title": "urgent"}, {"title": "Urgent"}, {}]),
                ]
            )
        )
    )
    assert mapped.envelope["tasks"][0]["tags"] == [
        {"name": "urgent", "color": "#6366F1"}
    ]

    # Dates come across, and the zero stamp does not.
    mapped = _build(
        _doc(
            _project(
                tasks=[
                    _task(
                        due_date="2026-03-09T15:02:00Z",
                        start_date="0001-01-01T00:00:00Z",
                        created="2026-02-01T08:00:00Z",
                    )
                ]
            )
        )
    )
    task = mapped.envelope["tasks"][0]
    assert task["due_date"].startswith("2026-03-09")
    assert task["created_at"].startswith("2026-02-01")
    assert "start_date" not in task

    # A finished task records when; an unfinished one records no completion,
    # even with a stamp.
    mapped = _build(
        _doc(_project(tasks=[_task(done=True, done_at="2026-03-10T11:00:00Z")]))
    )
    assert mapped.envelope["tasks"][0]["completed_at"].startswith("2026-03-10")
    mapped = _build(
        _doc(_project(tasks=[_task(done=False, done_at="2026-03-10T11:00:00Z")]))
    )
    assert "completed_at" not in mapped.envelope["tasks"][0]

    # Priority collapses six levels onto four.
    for raw, expected in (
        (0, TaskPriority.low),
        (2, TaskPriority.medium),
        (3, TaskPriority.high),
        (4, TaskPriority.urgent),
        (5, TaskPriority.urgent),
    ):
        mapped = _build(_doc(_project(tasks=[_task(priority=raw)])))
        assert mapped.envelope["tasks"][0]["priority"] == expected.value, raw

    # Assignees come across by username.
    mapped = _build(
        _doc(
            _project(
                tasks=[_task(assignees=[{"username": "sam"}, {"username": "sam"}])]
            )
        )
    )
    assert mapped.envelope["tasks"][0]["assignee_handles"] == ["sam"]

    mapped = _build(_doc(_project(tasks=[_task(id=41)])))
    assert mapped.envelope["tasks"][0]["external_ref"] == "vikunja:41"

    # A malformed task row is skipped and counted.
    mapped = _build(
        _doc(_project(tasks=[_task(title="   "), "not a dict", _task(id=2)]))
    )
    assert len(mapped.envelope["tasks"]) == 1
    assert mapped.skipped_rows == 2


def test_a_repeat_comes_across():
    for case, (repeat, rule, strategy) in {
        "a week": ({"repeat_after": 604800}, "RRULE:FREQ=WEEKLY;INTERVAL=1", "fixed"),
        "two days from done": (
            {"repeat_after": 172800, "repeat_mode": 2},
            "RRULE:FREQ=DAILY;INTERVAL=2",
            "rolling",
        ),
        "monthly": ({"repeat_mode": 1}, "RRULE:FREQ=MONTHLY", "fixed"),
        "an hour is no task repeat": ({"repeat_after": 3600}, None, None),
        "an interval that is not a number": ({"repeat_after": "soon"}, None, None),
        "a finished task holds no repeat": (
            {"repeat_after": 604800, "done": True},
            None,
            None,
        ),
    }.items():
        task = _task(due_date="2026-03-09T15:02:00Z", **repeat)
        mapped = _build(_doc(_project(tasks=[task])))
        task = mapped.envelope["tasks"][0]
        got = (task.get("recurrence"), task.get("recurrence_strategy"))
        assert got == (rule, strategy), case


def test_buckets_become_statuses():
    mapped = _build(
        _doc(
            _project(
                buckets=[{"id": 1, "title": "Backlog"}, {"id": 2, "title": "Done"}],
                tasks=[_task(bucket_id=2, done=True), _task(id=2, bucket_id=2)],
            )
        )
    )
    statuses = mapped.envelope["task_statuses"]
    assert [s["name"] for s in statuses] == ["Backlog", "Done"]
    assert statuses[1]["category"] == TaskStatusCategory.done.value
    assert mapped.envelope["tasks"][0]["status_name"] == "Done"
    # Open in Vikunja, so not done here, though its bucket reads as done.
    assert mapped.envelope["tasks"][1]["status_name"] == "Backlog"

    # A task whose bucket is gone lands in a column of its own.
    mapped = _build(
        _doc(
            _project(
                buckets=[{"id": 1, "title": "Backlog"}], tasks=[_task(bucket_id=9)]
            )
        )
    )
    assert mapped.envelope["tasks"][0]["status_name"] == vm.NO_BUCKET
    assert vm.NO_BUCKET in [s["name"] for s in mapped.envelope["task_statuses"]]


def test_a_board_places_its_tasks_and_its_done_bucket_is_done():
    """An export since Vikunja gave a project several views: buckets, the
    tasks in them and their order are listed by view, and ``bucket_id`` on a
    task is always 0."""
    mapped = _build(
        _doc(
            _project(
                views=[
                    {"id": 1, "view_kind": "list", "position": 100},
                    {"id": 3, "view_kind": "kanban", "position": 300},
                    {
                        "id": 2,
                        "view_kind": "kanban",
                        "position": 200,
                        "done_bucket_id": 21,
                    },
                ],
                buckets=[
                    {"id": 21, "title": "Fertig", "project_view_id": 2, "position": 9},
                    {"id": 20, "title": "Offen", "project_view_id": 2, "position": 1},
                    {"id": 30, "title": "Other board", "project_view_id": 3},
                ],
                task_buckets=[
                    {"task_id": 1, "bucket_id": 20, "project_view_id": 2},
                    {"task_id": 1, "bucket_id": 30, "project_view_id": 3},
                    {"task_id": 2, "bucket_id": 21, "project_view_id": 2},
                ],
                positions=[
                    {"task_id": 1, "project_view_id": 2, "position": 64.0},
                    {"task_id": 1, "project_view_id": 3, "position": 8.0},
                ],
                tasks=[
                    _task(id=1, bucket_id=0, position=0),
                    _task(id=2, bucket_id=0, done=True),
                    # Finished, and on no board.
                    _task(id=3, bucket_id=0, done=True),
                ],
            )
        )
    )
    statuses = [(s["name"], s["category"]) for s in mapped.envelope["task_statuses"]]
    assert statuses == [("Offen", "todo"), ("Fertig", "done"), (vm.NO_BUCKET, "todo")]
    tasks = mapped.envelope["tasks"]
    assert [t["status_name"] for t in tasks] == ["Offen", "Fertig", "Fertig"]
    assert tasks[0]["position"] == 64.0


def test_comments_come_across_oldest_first():
    mapped = _build(
        _doc(
            _project(
                tasks=[
                    _task(
                        comments=[
                            {
                                "comment": "<p>Second</p>",
                                "author": {"username": "sam", "name": "Sam Reed"},
                                "created": "2026-03-02T08:00:00Z",
                            },
                            {
                                "comment": "<p>A <strong>first</strong></p>",
                                "author": {"username": "bo", "name": ""},
                                "created": "2026-03-01T08:00:00Z",
                            },
                            {"comment": "<p></p>", "author": None},
                        ]
                    )
                ]
            )
        )
    )
    (task,) = ProjectExportEnvelope.model_validate(mapped.envelope).tasks
    assert [(c.author_handle, c.author_name, c.body) for c in task.comments] == [
        ("bo", "bo", "A **first**"),
        ("sam", "Sam Reed", "Second"),
    ]


# --- relations ------------------------------------------------------------


def test_relations_this_task_can_assert_become_links():
    mapped = _build(
        _doc(
            _project(
                tasks=[
                    _task(
                        id=1,
                        related_tasks={
                            "parenttask": [{"id": 2}],
                            "blocked": [{"id": 3}],
                            "related": [{"id": 4}],
                            "follows": [{"id": 5}],
                        },
                    )
                ]
            )
        )
    )
    assert mapped.envelope["tasks"][0]["links"] == [
        {"type": RelationshipType.part_of.value, "target_external_ref": "vikunja:2"},
        {"type": RelationshipType.depends_on.value, "target_external_ref": "vikunja:3"},
        {"type": RelationshipType.related_to.value, "target_external_ref": "vikunja:4"},
        {
            "type": RelationshipType.starts_after_finish.value,
            "target_external_ref": "vikunja:5",
        },
    ]

    # "This task has subtask X" is a claim about X, and X makes it itself
    # through its own ``parenttask``. Writing both would double every edge.
    mapped = _build(
        _doc(_project(tasks=[_task(id=1, related_tasks={"subtask": [{"id": 2}]})]))
    )
    assert mapped.envelope["tasks"][0]["links"] == []


# --- the one that matters --------------------------------------------------


def test_the_envelope_validates_as_a_real_project_export():
    mapped = _build(
        _doc(
            _project(
                title="Work",
                description="<p>The <strong>plan</strong></p>",
                buckets=[{"id": 1, "title": "Doing"}],
                tasks=[
                    _task(
                        id=1,
                        title="Ship it",
                        description=(
                            "<p>Detail</p>"
                            '<ul data-type="taskList">'
                            '<li data-checked="true" data-type="taskItem"><p>Step</p></li>'
                            "</ul>"
                        ),
                        bucket_id=1,
                        priority=4,
                        labels=[{"title": "release"}],
                        due_date="2026-03-09T15:02:00Z",
                        related_tasks={"related": [{"id": 2}]},
                    ),
                    _task(id=2, title="Other", bucket_id=1),
                ],
            )
        )
    )
    envelope = ProjectExportEnvelope.model_validate(mapped.envelope)
    assert envelope.project.name == "Work"
    assert envelope.project.description == "The **plan**"
    first = envelope.tasks[0]
    assert first.title == "Ship it"
    assert first.description == "Detail"
    assert first.priority == TaskPriority.urgent
    assert first.checklist[0].text == "Step"
    assert first.checklist[0].done is True
    assert first.links[0].target_external_ref == "vikunja:2"
