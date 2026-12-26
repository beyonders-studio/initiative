"""Todoist's CSV as this app's project envelope. That one applies as a real
project is tested through the import endpoint, in ``imports_test``."""

from datetime import UTC, datetime

from app.models.tenant.task import TaskPriority, TaskStatusCategory
from app.schemas.tenant.project_export import ProjectExportEnvelope
from app.services.import_engine import todoist_mapping as tm

HEADER = (
    "TYPE,CONTENT,DESCRIPTION,PRIORITY,INDENT,AUTHOR,RESPONSIBLE,DATE,"
    "DATE_LANG,TIMEZONE,DURATION,DURATION_UNIT,meta,DEADLINE,DEADLINE_LANG\n"
)


def _csv(*rows: str) -> str:
    return HEADER + "".join(row if row.endswith("\n") else row + "\n" for row in rows)


def _build(content: str, name: str = "My project"):
    return tm.build_project_envelope(content, selection=name, app_version="1.2.3")


def _titles(envelope):
    return [task["title"] for task in envelope["tasks"]]


# --- reading the file ------------------------------------------------------


def test_a_bom_and_a_semicolon_file_still_read_and_only_tasks_are_tasks():
    """A CSV that went through a spreadsheet comes back with a BOM, and in
    some locales with semicolons. Both are the same file."""
    semis = HEADER.replace(",", ";") + "task;Write it up;;1;1;;;;;;;;;;\n"
    mapped = _build("\ufeff" + semis)
    assert _titles(mapped.envelope) == ["Write it up"]

    # Meta rows are not tasks.
    mapped = _build(_csv("meta,,,,,,,,,,,,view_style=board,,"))
    assert mapped.envelope["tasks"] == []

    # A row with no content is skipped and counted.
    mapped = _build(_csv("task,,,4,1,,,,,,,,,,"))
    assert mapped.envelope["tasks"] == []
    assert mapped.skipped_rows == 1


# --- sections become statuses ----------------------------------------------


def test_sections_become_statuses_in_file_order():
    mapped = _build(
        _csv(
            "section,Planned,,,,,,,,,,,,,",
            "task,First,,4,1,,,,,,,,,,",
            "section,Done,,,,,,,,,,,,,",
            "task,Second,,4,1,,,,,,,,,,",
        )
    )
    statuses = mapped.envelope["task_statuses"]
    assert [s["name"] for s in statuses] == ["Planned", "Done"]
    assert statuses[1]["category"] == TaskStatusCategory.done.value
    assert [t["status_name"] for t in mapped.envelope["tasks"]] == ["Planned", "Done"]

    # Tasks before any section get their own first column.
    mapped = _build(
        _csv(
            "task,Loose,,4,1,,,,,,,,,,",
            "section,Later,,,,,,,,,,,,,",
            "task,Filed,,4,1,,,,,,,,,,",
        )
    )
    names = [s["name"] for s in mapped.envelope["task_statuses"]]
    assert names == [tm.UNSECTIONED, "Later"]
    assert mapped.envelope["tasks"][0]["status_name"] == tm.UNSECTIONED

    # A file with no sections still has a column.
    mapped = _build(_csv("task,Only,,4,1,,,,,,,,,,"))
    assert len(mapped.envelope["task_statuses"]) == 1
    assert mapped.envelope["task_statuses"][0]["is_default"] is True


# --- the fields the old importer dropped -----------------------------------


def test_a_row_keeps_its_priority_assignee_notes_and_checklist():
    # Priority counts down.
    for raw, expected in (
        ("1", TaskPriority.urgent),
        ("2", TaskPriority.high),
        ("3", TaskPriority.medium),
        ("4", TaskPriority.low),
        ("", TaskPriority.low),
        ("nonsense", TaskPriority.low),
    ):
        mapped = _build(_csv(f"task,T,,{raw},1,,,,,,,,,,"))
        assert mapped.envelope["tasks"][0]["priority"] == expected.value, raw

    mapped = _build(_csv("task,T,,4,1,,Sam Reed (99),,,,,,,,"))
    assert mapped.envelope["tasks"][0]["assignee_handles"] == ["Sam Reed"]

    # The labels ending a name are tags; any other @ is part of the name.
    for content, title, tags in (
        ("Buy milk @errands @Home @home", "Buy milk", ["errands", "Home"]),
        ("Mail sam@example.com", "Mail sam@example.com", []),
        ("Meet @ noon", "Meet @ noon", []),
        ("@errands", "@errands", []),
    ):
        (task,) = _build(_csv(f"task,{content},,4,1,,,,,,,,,,")).envelope["tasks"]
        assert (task["title"], [t["name"] for t in task["tags"]]) == (title, tags)

    # A note row becomes a comment on the row above.
    mapped = _build(
        _csv(
            "task,Ship it,,4,1,,,,,,,,,,",
            "note,Blocked on legal,,,,Dana (42),,,,,,,,,",
        )
    )
    (task,) = mapped.envelope["tasks"]
    assert task["comments"] == [{"author_name": "Dana", "body": "Blocked on legal"}]

    # A note with no task above it is counted, not attached.
    mapped = _build(_csv("note,Orphaned,,,,,,,,,,,,,"))
    assert mapped.envelope["tasks"] == []
    assert mapped.skipped_rows == 1


def test_an_indented_row_is_a_subtask_of_its_own():
    mapped = _build(
        _csv(
            "section,Doing,,,,,,,,,,,,,",
            "task,Parent,,4,1,,,,,,,,,,",
            "task,Child @home,,1,2,,,2026-03-01,,,,,,,",
            "note,About the child,,,,Dana (42),,,,,,,,,",
            "task,Grandchild,,4,3,,,,,,,,,,",
            "task,Second child,,4,2,,,,,,,,,,",
            "task,Other,,4,1,,,,,,,,,,",
            "section,Later,,,,,,,,,,,,,",
            "task,Nothing above it here,,4,2,,,,,,,,,,",
        )
    )
    tasks = ProjectExportEnvelope.model_validate(mapped.envelope).tasks
    titles = {task.external_ref: task.title for task in tasks}
    parents = {
        task.title: [titles[link.target_external_ref] for link in task.links]
        for task in tasks
    }
    assert parents == {
        "Parent": [],
        "Child": ["Parent"],
        "Grandchild": ["Child"],
        "Second child": ["Parent"],
        "Other": [],
        "Nothing above it here": [],
    }
    child = tasks[1]
    assert child.status_name == "Doing"
    assert child.priority == TaskPriority.urgent
    assert child.due_date is not None
    assert [tag.name for tag in child.tags] == ["home"]
    assert [comment.body for comment in child.comments] == ["About the child"]


def test_dates_deadlines_and_repeats_come_across():
    """Todoist writes the phrase a repeat was typed as in the date column,
    and drops when it started, so the task is due on its first date from the
    import. A time of day is in the task's zone; ``every!`` counts from
    completion."""
    # A deadline is the due date and the date becomes the start.
    mapped = _build(_csv("task,T,,4,1,,,2026-03-01,,,,,,2026-03-09,"))
    task = mapped.envelope["tasks"][0]
    assert task["due_date"].startswith("2026-03-09")
    assert task["start_date"].startswith("2026-03-01")

    # A lone date is the due date.
    mapped = _build(_csv("task,T,,4,1,,,2026-03-01,,,,,,,"))
    task = mapped.envelope["tasks"][0]
    assert task["due_date"].startswith("2026-03-01")
    assert "start_date" not in task

    now = datetime(2026, 9, 30, 15, tzinfo=UTC)
    for phrase, zone, due, rule, strategy in (
        ("every day", "", "2026-09-30T00:00:00+00:00", "RRULE:FREQ=DAILY", "fixed"),
        # Imported at 3pm, so today's 9am has gone.
        (
            "every day at 9am",
            "UTC",
            "2026-10-01T09:00:00+00:00",
            "RRULE:FREQ=DAILY",
            "fixed",
        ),
        (
            "every! 2 weeks",
            "",
            "2026-09-30T00:00:00+00:00",
            "RRULE:FREQ=WEEKLY;INTERVAL=2",
            "rolling",
        ),
        (
            "every last workday at 3pm",
            "America/New_York",
            "2026-09-30T19:00:00+00:00",
            "RRULE:FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1",
            "fixed",
        ),
        (
            "every jan 15th",
            "",
            "2027-01-15T00:00:00+00:00",
            "RRULE:FREQ=YEARLY;BYMONTHDAY=15;BYMONTH=1",
            "fixed",
        ),
    ):
        mapped = tm.build_project_envelope(
            _csv(f"task,T,,4,1,,,{phrase},en,{zone},,,,,"),
            selection="P",
            app_version="1.2.3",
            now=now,
        )
        task = mapped.envelope["tasks"][0]
        got = (task["due_date"], task["recurrence"], task["recurrence_strategy"])
        assert got == (due, rule, strategy), phrase
        ProjectExportEnvelope.model_validate(mapped.envelope)

    # A deadline beside a repeat is when it stops.
    for case, (phrase, zone, deadline, due, rule) in {
        "the repeat stops at it": (
            "every monday",
            "",
            "2026-10-31",
            "2026-10-05T00:00:00+00:00",
            "RRULE:FREQ=WEEKLY;UNTIL=20261031T235959Z;BYDAY=MO",
        ),
        # 9pm on the 31st in New York is the 1st in UTC, and still before it.
        "at the end of its day where the repeat is": (
            "every day at 9pm",
            "America/New_York",
            "2026-10-31",
            "2026-10-01T01:00:00+00:00",
            "RRULE:FREQ=DAILY;UNTIL=20261101T035959Z",
        ),
        "a deadline already gone is the due date": (
            "every monday",
            "",
            "2026-09-01",
            "2026-09-01T00:00:00+00:00",
            None,
        ),
    }.items():
        mapped = tm.build_project_envelope(
            _csv(f"task,T,,4,1,,,{phrase},en,{zone},,,,{deadline},"),
            selection="P",
            app_version="1.2.3",
            now=now,
        )
        task = mapped.envelope["tasks"][0]
        assert (task["due_date"], task.get("recurrence")) == (due, rule), case

    # A repeat it cannot read is dropped rather than guessed.
    for case, row in {
        "a task cannot repeat hourly": "task,T,,4,1,,,every hour,en,,,,,,",
        "an end it cannot read": "task,T,,4,1,,,every day until may 20,en,,,,,,",
        "another language": "task,T,,4,1,,,jeden tag,de,,,,,,",
    }.items():
        task = _build(_csv(row)).envelope["tasks"][0]
        assert "due_date" not in task and "recurrence" not in task, case


# --- preview ---------------------------------------------------------------


def test_preview_counts_every_task_and_the_project_is_named_and_warned():
    options = tm.preview(
        _csv(
            "task,Parent,,4,1,,,,,,,,,,",
            "task,Child,,4,2,,,,,,,,,,",
            "task,Other,,4,1,,,,,,,,,,",
        )
    )
    assert len(options) == 1
    assert options[0].task_count == 3

    # Preview of an empty file says nothing is there.
    assert tm.preview("")[0].task_count == 0

    # An unnamed import still gets a project name.
    mapped = _build(_csv("task,T,,4,1,,,,,,,,,,"), name="")
    ProjectExportEnvelope.model_validate(mapped.envelope)
    assert mapped.envelope["project"]["name"] == "Todoist import"

    # Todoist's export omits completed tasks. The wizard says so; this is
    # where that is decided.
    mapped = _build(_csv("task,T,,4,1,,,,,,,,,,"))
    assert "TODOIST_EXPORT_OMITS_COMPLETED" in mapped.warnings
