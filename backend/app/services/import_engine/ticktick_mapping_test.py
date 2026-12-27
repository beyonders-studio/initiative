"""TickTick's CSV backup as this app's project envelope.

As with every mapper here, the last test is the load-bearing one: the result
has to validate as a real ``ProjectExportEnvelope``, because the apply path
knows nothing about TickTick.
"""

from app.models.tenant.task import TaskPriority, TaskStatusCategory
from app.schemas.tenant.project_export import ProjectExportEnvelope
from app.services.import_engine import ticktick_mapping as tm

PREAMBLE = (
    "Date: 2026-03-09+0000\nVersion: 7.1\nStatus: 0 Normal 1 Completed 2 Archived\n\n"
)
HEADER = (
    '"Folder Name","List Name","Title","Tags","Content","Is Check list",'
    '"Start Date","Due Date","Reminder","Repeat","Priority","Status",'
    '"Created Time","Completed Time","Order","Timezone","Is All Day",'
    '"Is Floating","Column Name","Column Order","View Mode","taskId","parentId"\n'
)


def _row(**over):
    values = {
        "Folder Name": "",
        "List Name": "Work",
        "Title": "A task",
        "Tags": "",
        "Content": "",
        "Is Check list": "N",
        "Start Date": "",
        "Due Date": "",
        "Reminder": "",
        "Repeat": "",
        "Priority": "0",
        "Status": "0",
        "Created Time": "",
        "Completed Time": "",
        "Order": "0",
        "Timezone": "UTC",
        "Is All Day": "false",
        "Is Floating": "false",
        "Column Name": "",
        "Column Order": "0",
        "View Mode": "list",
        "taskId": "",
        "parentId": "",
    }
    values.update(over)
    order = [h.strip('"') for h in HEADER.strip().split(",")]
    return ",".join(f'"{values[key]}"' for key in order) + "\n"


def _csv(*rows: str) -> str:
    return PREAMBLE + HEADER + "".join(rows)


def _build(content, selection="Work"):
    return tm.build_project_envelope(content, selection=selection, app_version="1.2.3")


# --- finding the real header and which list -------------------------------


def test_preview_finds_the_header_and_lists_each_list_largest_first():
    content = "one\ntwo\nthree\nfour\nfive\nsix\nseven\n" + HEADER + _row()
    assert [o.name for o in tm.preview(content)] == ["Work"]

    # A file that is not a TickTick backup yields nothing.
    assert tm.preview("just,some,columns\n1,2,3\n") == []

    content = _csv(
        _row(**{"List Name": "Work", "Title": "a"}),
        _row(**{"List Name": "Home", "Title": "b"}),
        _row(**{"List Name": "Work", "Title": "c"}),
    )
    options = tm.preview(content)
    assert [(o.name, o.task_count) for o in options] == [("Work", 2), ("Home", 1)]

    # A subtask is a task too.
    content = _csv(
        _row(taskId="1", Title="Parent"),
        _row(taskId="2", Title="Child", parentId="1"),
    )
    assert tm.preview(content)[0].task_count == 2

    # Two lists can share a name in different folders; merging them would be
    # an import nobody asked for.
    content = _csv(
        _row(**{"Folder Name": "Personal", "List Name": "Notes", "Title": "a"}),
        _row(**{"Folder Name": "Team", "List Name": "Notes", "Title": "b"}),
    )
    assert sorted(o.key for o in tm.preview(content)) == [
        "Personal / Notes",
        "Team / Notes",
    ]
    mapped = _build(content, selection="Team / Notes")
    assert mapped.envelope["project"]["name"] == "Notes"
    assert [t["title"] for t in mapped.envelope["tasks"]] == ["b"]


# --- the fields the old importer dropped -----------------------------------


def test_a_task_keeps_its_tags_dates_priority_and_identifier():
    mapped = _build(_csv(_row(Tags="urgent, backend, Urgent")))
    assert mapped.envelope["tasks"][0]["tags"] == [
        {"name": "urgent", "color": "#6366F1"},
        {"name": "backend", "color": "#6366F1"},
    ]
    assert [t["name"] for t in mapped.envelope["tags"]] == ["urgent", "backend"]

    # The four date columns come across.
    mapped = _build(
        _csv(
            _row(
                **{
                    "Due Date": "2026-03-09T15:02:00+0000",
                    "Start Date": "2026-03-01T09:00:00+0000",
                    "Created Time": "2026-02-01T08:00:00+0000",
                    "Completed Time": "2026-03-10T11:00:00+0000",
                }
            )
        )
    )
    task = mapped.envelope["tasks"][0]
    assert task["due_date"].startswith("2026-03-09")
    assert task["start_date"].startswith("2026-03-01")
    assert task["created_at"].startswith("2026-02-01")
    assert task["completed_at"].startswith("2026-03-10")

    # Priority skips values.
    for raw, expected in (
        ("0", TaskPriority.low),
        ("1", TaskPriority.low),
        ("3", TaskPriority.medium),
        ("5", TaskPriority.high),
        ("", TaskPriority.low),
    ):
        mapped = _build(_csv(_row(Priority=raw)))
        assert mapped.envelope["tasks"][0]["priority"] == expected.value, raw

    mapped = _build(_csv(_row(taskId="abc123")))
    assert mapped.envelope["tasks"][0]["external_ref"] == "ticktick:abc123"


_WEEKLY = "RRULE:FREQ=WEEKLY;INTERVAL=1;BYDAY=MO"


def test_a_repeat_is_read_in_the_tasks_zone():
    """Mondays at midnight in Berlin are Sundays in UTC, which the shift
    keeps; a rule with TickTick's own parts, or a finished task, leaves the
    task a one-off."""
    for case, (repeat, status, fields) in {
        "picked in the task's zone": (
            _WEEKLY,
            "0",
            {
                "recurrence": _WEEKLY,
                "recurrence_shift": 1440,
                "recurrence_strategy": "fixed",
            },
        ),
        "a rule a task cannot repeat by": ("RRULE:FREQ=DAILY;TT_SKIP=HOLIDAY", "0", {}),
        "a fixed hourly rule is kept as a one-off": (
            "RRULE:FREQ=HOURLY;INTERVAL=4",
            "0",
            {},
        ),
        "a finished task holds no repeat": (_WEEKLY, "2", {}),
    }.items():
        row = _row(
            Status=status,
            Repeat=repeat,
            Timezone="Europe/Berlin",
            **{"Due Date": "2026-03-08T23:00:00+0000"},
        )
        task = _build(_csv(row)).envelope["tasks"][0]
        assert {key: task[key] for key in fields} == fields, case
        assert ("recurrence" in task) == bool(fields), case


def test_columns_become_statuses():
    mapped = _build(
        _csv(
            _row(Title="a", **{"Column Name": "Backlog"}),
            _row(Title="b", **{"Column Name": "Done"}),
        )
    )
    statuses = mapped.envelope["task_statuses"]
    assert [s["name"] for s in statuses] == ["Backlog", "Done"]
    assert statuses[0]["category"] == TaskStatusCategory.backlog.value
    assert statuses[1]["category"] == TaskStatusCategory.done.value

    # A finished task goes to a done status from any column, one added when
    # the list has none.
    for columns, expected in (
        (("Doing", "Shipped"), ["Doing", "Shipped"]),
        (("Doing",), ["Doing", "Done"]),
    ):
        rows = [_row(Title=name, **{"Column Name": name}) for name in columns]
        rows.append(_row(Title="over", Status="2", **{"Column Name": "Doing"}))
        envelope = _build(_csv(*rows)).envelope
        statuses = envelope["task_statuses"]
        assert [s["name"] for s in statuses] == expected
        assert statuses[-1]["category"] == TaskStatusCategory.done.value
        assert envelope["tasks"][0]["status_name"] == "Doing"
        assert envelope["tasks"][-1]["status_name"] == expected[-1]

    # A task with no column still lands somewhere.
    mapped = _build(_csv(_row()))
    assert mapped.envelope["tasks"][0]["status_name"] == tm.NO_COLUMN


def test_a_subtask_is_a_task_that_is_part_of_its_parent():
    # Before its parent in the file, and in no column of its own.
    mapped = _build(
        _csv(
            _row(taskId="2", Title="Step", parentId="1", Tags="home"),
            _row(taskId="1", Title="Parent", **{"Column Name": "Doing"}),
            _row(taskId="3", Title="Stray", parentId="elsewhere"),
            _row(taskId="4", Title="Loop", parentId="5"),
            _row(taskId="5", Title="Loop back", parentId="4"),
        )
    )
    step, _parent, stray, loop, _back = mapped.envelope["tasks"]
    assert step["links"] == [{"type": "part_of", "target_external_ref": "ticktick:1"}]
    assert step["status_name"] == "Doing"
    assert [tag["name"] for tag in step["tags"]] == ["home"]
    # One whose parent is in another list comes on its own.
    assert stray["links"] == []
    assert loop["status_name"] == tm.NO_COLUMN
    assert mapped.skipped_rows == 0

    # One still open under a parent in a done column stays open, at any depth.
    mapped = _build(
        _csv(
            _row(taskId="3", Title="Open below", parentId="2"),
            _row(taskId="2", Title="Open", parentId="1"),
            _row(taskId="1", Title="Over", Status="2", **{"Column Name": "Done"}),
            _row(taskId="4", Title="Finished", parentId="1", Status="2"),
        )
    )
    assert [task["status_name"] for task in mapped.envelope["tasks"]] == [
        tm.NO_COLUMN,
        tm.NO_COLUMN,
        "Done",
        "Done",
    ]


def test_a_checklist_is_read_out_of_the_content():
    for flag, content, description, checklist in (
        (
            "Y",
            "For the trip\n▫Tent\n▪Stove\n▫",
            "For the trip",
            [{"text": "Tent", "done": False}, {"text": "Stove", "done": True}],
        ),
        ("Y", "No items", "No items", []),
        ("N", "▫ as typed", "▫ as typed", []),
    ):
        row = _row(Content=content, **{"Is Check list": flag})
        (task,) = _build(_csv(row)).envelope["tasks"]
        assert (task["description"], task["checklist"]) == (description, checklist)


# --- the one that matters --------------------------------------------------


def test_the_envelope_validates_as_a_real_project_export():
    mapped = _build(
        _csv(
            _row(
                taskId="1",
                Title="Ship it",
                Content="Some detail",
                Tags="release",
                Priority="5",
                Status="0",
                **{
                    "Column Name": "In Progress",
                    "Due Date": "2026-03-09T15:02:00+0000",
                },
            ),
            _row(taskId="2", Title="A step", parentId="1", Status="1"),
        )
    )
    envelope = ProjectExportEnvelope.model_validate(mapped.envelope)
    assert envelope.project.name == "Work"
    task, step = envelope.tasks
    assert task.title == "Ship it"
    assert task.priority == TaskPriority.high
    assert task.status_name == "In Progress"
    assert step.links[0].target_external_ref == task.external_ref
    # Finished, in a list with no done column.
    assert step.status_name == "Done"
    assert task.tags[0].name == "release"
