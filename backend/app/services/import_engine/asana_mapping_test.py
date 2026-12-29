"""Asana's records as this app's envelopes.

The payloads are written in the shapes Asana's API reference documents for
the fields the fetch asks for (``opt_fields``). What the mapping produces has
to validate as the envelopes a project, a post and a dashboard export write,
because the apply path is the backup restore and knows nothing of Asana.
"""

from app.schemas.tenant.import_envelopes import DashboardEnvelope, PostEnvelope
from app.schemas.tenant.project_export import ProjectExportEnvelope
from app.services.import_engine import asana_mapping as am
from app.services.import_engine.jira_attachments import StoredImage
from app.services.tenant.dashboard_definition import normalize_dashboard_definition

NAMES = am.Names(
    todo="To Do", in_progress="In Progress", done="Done", milestone="Milestone"
)

ROBIN = {"gid": "77", "resource_type": "user", "name": "Robin Ade"}
SAM = {"gid": "78", "resource_type": "user", "name": "Sam Bee"}


def _membership(project, section):
    return {
        "project": {"gid": project, "resource_type": "project"},
        "section": {
            "gid": f"{project}-{section}",
            "resource_type": "section",
            "name": section,
        },
    }


def _task(gid, name, project, section, **fields):
    return {
        "gid": gid,
        "resource_type": "task",
        "name": name,
        "resource_subtype": "default_task",
        "completed": False,
        "completed_at": None,
        "created_at": "2026-03-01T09:00:00.000Z",
        "modified_at": "2026-03-02T09:00:00.000Z",
        "memberships": [_membership(project, section)],
        "tags": [],
        "num_subtasks": 0,
        "num_likes": 0,
        "followers": [],
        "dependencies": [],
        "custom_fields": [],
        **fields,
    }


def _sections(*names):
    return [
        {"gid": str(index), "resource_type": "section", "name": n}
        for index, n in enumerate(names)
    ]


def _placement(reads, *, initiatives=None):
    placement = am.Placement()
    for read in reads:
        placement.projects[read.gid] = len(placement.projects) + 1
        placement.initiative_of[read.gid] = (initiatives or {}).get(read.gid, 0)
        for task in read.tasks:
            placement.tasks[task["gid"]] = len(placement.tasks) + 1
            placement.home_of[task["gid"]] = read.gid
    return placement


def _map(read, placement, tally=None, **kw):
    tally = tally or am.Tally()
    mapped, posts = am.map_project(
        read, placement, tally, names=NAMES, guild_id=5, app_version="0.78.0-test", **kw
    )
    ProjectExportEnvelope.model_validate(mapped.envelope)
    for post in posts:
        PostEnvelope.model_validate(post.envelope)
    return mapped.envelope, posts, tally


def test_a_project_arrives_with_its_tasks_people_dates_and_status():
    """Sections that read as stages are the statuses, a completed task is
    done and an open one in a done section isn't, a milestone is a Milestone, an approval asks its assignee, and the
    latest status update is the project's own Status. Each update is a post
    under its author, linked to the project."""
    tasks = [
        _task(
            "3001",
            "Draft the brief",
            "1201",
            "To do",
            html_notes=(
                '<body>Ask <a data-asana-gid="77" data-asana-accessible="true" '
                'data-asana-type="user" data-asana-dynamic="true" '
                'href="https://app.asana.com/0/profile/77">@Robin Ade</a> '
                "about <strong>scope</strong></body>"
            ),
            assignee=ROBIN,
            start_on="2026-03-02",
            due_at="2026-03-05T17:00:00.000Z",
            tags=[{"gid": "5", "name": "urgent", "color": "red"}],
            num_likes=2,
            followers=[{"gid": "78"}],
        ),
        _task(
            "3002",
            "Ship it",
            "1201",
            "Doing",
            resource_subtype="milestone",
            completed=True,
            completed_at="2026-03-20T12:00:00.000Z",
            due_on="2026-03-20",
        ),
        _task(
            "3003",
            "Sign off",
            "1201",
            "To do",
            resource_subtype="approval",
            assignee=SAM,
            approval_status="pending",
        ),
        _task("3005", "Left open", "1201", "Done"),
        _task(
            "3004",
            "Signed off",
            "1201",
            "To do",
            resource_subtype="approval",
            assignee=SAM,
            completed=True,
            approval_status="approved",
            completed_at="2026-03-21T12:00:00.000Z",
        ),
    ]
    read = am.ProjectRead(
        gid="1201",
        project={
            "gid": "1201",
            "name": "Launch",
            "html_notes": "<body>The spring launch</body>",
            "start_on": "2026-03-01",
            "due_on": "2026-04-30",
            "archived": True,
            "modified_at": "2026-05-02T10:00:00.000Z",
        },
        field_gids=set(),
        sections=_sections("To do", "Doing", "Done"),
        tasks=tasks,
        status_updates=[
            {
                "gid": "7002",
                "title": "",
                "status_type": "at_risk",
                "text": "Slipping",
                "author": SAM,
                "created_at": "2026-03-13T09:00:00.000Z",
            },
            {
                "gid": "7001",
                "title": "Week 1",
                "html_text": "<body>On course</body>",
                "status_type": "on_track",
                "author": ROBIN,
                "created_at": "2026-03-06T09:00:00.000Z",
            },
        ],
    )
    envelope, posts, tally = _map(read, _placement([read]))

    assert envelope["project"]["name"] == "Launch"
    assert envelope["project"]["description"] == "The spring launch"
    assert (envelope["project"]["start_date"], envelope["project"]["end_date"]) == (
        "2026-03-01",
        "2026-04-30",
    )
    assert envelope["project"]["archived_at"].startswith("2026-05-02T10:00:00")
    status = envelope["project"]["properties"][0]
    assert (status["property_name"], status["value_text"], status["own"]) == (
        "Status",
        "at_risk",
        True,
    )
    assert [s["name"] for s in envelope["task_statuses"]] == ["To do", "Doing", "Done"]
    assert envelope["layouts"] == []

    by_title = {task["title"]: task for task in envelope["tasks"]}
    brief = by_title["Draft the brief"]
    assert brief["status_name"] == "To do"
    assert brief["assignee_handles"] == ["Robin Ade"]
    assert brief["mention_handles"] == ["Robin Ade"]
    assert "@Robin Ade" in brief["description"] and "**scope**" in brief["description"]
    assert brief["start_date"].startswith("2026-03-02")
    assert brief["due_date"].startswith("2026-03-05T17:00")
    assert brief["tags"] == [{"name": "urgent", "color": "#E8384F"}]
    assert brief["external_ref"] == "task:1"
    ship = by_title["Ship it"]
    assert (ship["status_name"], ship["type_name"]) == ("Done", "Milestone")
    assert ship["completed_at"].startswith("2026-03-20")
    assert by_title["Sign off"]["approver_handles"] == ["Sam Bee"]
    assert "approver_handles" not in by_title["Signed off"]
    assert by_title["Signed off"]["status_name"] == "Done"
    # Open in Asana, so not done here, whatever its section says.
    assert by_title["Left open"]["status_name"] == "To do"

    # Oldest first, each under its author and linked to the project.
    assert [p.envelope["name"] for p in posts] == ["Week 1", "At risk"]
    assert [p.author_handle for p in posts] == ["Robin Ade", "Sam Bee"]
    assert posts[0].related_to == ["project:1"]
    assert tally.left == {"likes": 2, "followers": 1, "approval_answers": 1}


def test_sections_that_are_not_stages_become_a_grouped_section_select():
    """A Section select on the tasks, its options in Asana's order, the
    table, board and Gantt grouped by it, and the usual statuses — a
    completed task in Done. A board's columns stay its statuses."""
    read = am.ProjectRead(
        gid="1202",
        project={"gid": "1202", "name": "Website"},
        field_gids=set(),
        sections=_sections("Design", "Build"),
        tasks=[
            _task("3101", "Wireframes", "1202", "Design"),
            _task(
                "3102",
                "Pages",
                "1202",
                "Build",
                completed=True,
                completed_at="2026-03-03T00:00:00.000Z",
            ),
        ],
    )
    envelope, _posts, tally = _map(read, _placement([read]))

    assert [s["name"] for s in envelope["task_statuses"]] == [
        "To Do",
        "In Progress",
        "Done",
    ]
    section = envelope["property_definitions"][-1]
    assert section["name"] == "Section" and section["project"] is True
    assert [o["value"] for o in section["options"]] == ["Design", "Build"]
    place = f"property:{len(envelope['property_definitions'])}"
    by_title = {task["title"]: task for task in envelope["tasks"]}
    assert by_title["Wireframes"]["status_name"] == "To Do"
    assert by_title["Pages"]["status_name"] == "Done"
    assert by_title["Pages"]["properties"][0]["value_text"] == "Build"
    layouts = {layout["kind"]: layout["definition"] for layout in envelope["layouts"]}
    assert set(layouts) == {"table", "board", "gantt"}
    for kind, definition in layouts.items():
        assert definition["group_by"] == place
        fields = [g["field"] for g in definition["groupings"]]
        assert place in fields
        assert ("task_status_id" in fields) is (kind != "board")
    assert tally.properties["Section"] == ("select", 2)


def test_fields_subtasks_dependencies_and_other_projects_follow_the_jira_rules():
    """Only filled fields with the options used; a formula and a person
    field holding several people are left out and named; a reference is a
    link. A subtask is part of its parent, a dependency keeps its kind, a
    task also in another project of the initiative is part of it, and one in
    another initiative's is left behind. Tracked time is hours."""
    priority = {"gid": "801", "name": "Priority", "resource_subtype": "enum"}
    fields = {
        "3201": [
            {**priority, "enum_value": {"gid": "8011", "name": "High", "color": "red"}},
            {
                "gid": "802",
                "name": "Estimate",
                "resource_subtype": "number",
                "number_value": 3,
            },
            {
                "gid": "803",
                "name": "Score",
                "resource_subtype": "number",
                "is_formula_field": True,
                "representation_type": "formula",
                "number_value": 9,
                "display_value": "9",
            },
            {
                "gid": "804",
                "name": "Reviewers",
                "resource_subtype": "people",
                "people_value": [ROBIN, SAM],
            },
            {
                "gid": "805",
                "name": "Owner",
                "resource_subtype": "people",
                "people_value": [SAM],
            },
            {
                "gid": "806",
                "name": "Ticket",
                "resource_subtype": "text",
                "representation_type": "custom_id",
                "display_value": "LAU-12",
            },
            {
                "gid": "807",
                "name": "See also",
                "resource_subtype": "reference",
                "reference_value": [
                    {"gid": "3202", "resource_type": "task", "name": "Copy"}
                ],
            },
            {
                "gid": "808",
                "name": "Due",
                "resource_subtype": "date",
                "date_value": {"date": "2026-03-09", "date_time": None},
            },
            {
                "gid": "999",
                "name": "Elsewhere",
                "resource_subtype": "text",
                "text_value": "not ours",
            },
        ],
        "3202": [{**priority, "enum_value": None}],
    }
    here = am.ProjectRead(
        gid="1301",
        project={"gid": "1301", "name": "Copy"},
        field_gids={"801", "802", "803", "804", "805", "806", "807", "808"},
        sections=_sections("To do", "Done"),
        tasks=[
            _task(
                "3201",
                "Headline",
                "1301",
                "To do",
                custom_fields=fields["3201"],
                actual_time_minutes=90,
                dependencies=[{"gid": "3202"}],
                memberships=[
                    _membership("1301", "To do"),
                    _membership("1302", "Later"),
                    _membership("1401", "Ideas"),
                ],
            ),
            _task("3202", "Copy", "1301", "To do", custom_fields=fields["3202"]),
            _task("3203", "Subhead", "1301", "To do", memberships=[]),
        ],
        parents={"3203": "3201"},
        dependencies={"3201": [{"gid": "3202", "dependency_type": "start_to_start"}]},
    )
    sibling = am.ProjectRead(
        gid="1302", project={"name": "Later"}, field_gids=set(), sections=[], tasks=[]
    )
    away = am.ProjectRead(
        gid="1401", project={"name": "Ideas"}, field_gids=set(), sections=[], tasks=[]
    )
    placement = _placement([here, sibling, away], initiatives={"1401": 1})
    envelope, _posts, tally = _map(here, placement)

    definitions = {d["name"]: d for d in envelope["property_definitions"]}
    assert set(definitions) == {
        "Priority",
        "Estimate",
        "Owner",
        "Ticket",
        "Due",
        "Time tracked (hours)",
    }
    assert definitions["Priority"]["options"] == [
        {"value": "High", "label": "High", "color": "#E8384F"}
    ]
    assert definitions["Owner"]["type"] == "user_reference"
    assert tally.dropped_fields == {"Score", "Reviewers"}
    headline = next(t for t in envelope["tasks"] if t["title"] == "Headline")
    values = {v["property_name"]: v for v in headline["properties"]}
    assert values["Owner"]["value_handle"] == "Sam Bee"
    assert values["Ticket"]["value_text"] == "LAU-12"
    assert values["Time tracked (hours)"]["value_number"] == 1.5
    assert all(v["project"] for v in headline["properties"])
    assert {
        (link["type"], link["target_external_ref"]) for link in headline["links"]
    } == {
        ("starts_after_start", "task:2"),
        ("related_to", "task:2"),
        ("part_of", "project:2"),
    }
    subhead = next(t for t in envelope["tasks"] if t["title"] == "Subhead")
    assert subhead["links"] == [{"type": "part_of", "target_external_ref": "task:1"}]
    assert tally.left["cross_initiative_links"] == 1
    assert tally.left["other_project_values"] == 1
    assert tally.left["time_entries"] == 1


def test_attachments_show_in_place_come_as_files_or_become_links():
    """A picture shows where the description placed it and the rest at the
    foot; a file stored in Asana is attached; one stored elsewhere is a
    link. A comment comes under its author; an activity line stays."""
    picture = StoredImage("door.png", "k1.png", "image/png", 4)
    notes = StoredImage("notes.txt", "k2.txt", "text/plain", 5)
    read = am.ProjectRead(
        gid="1501",
        project={"name": "Doors"},
        field_gids=set(),
        sections=_sections("To do"),
        tasks=[
            _task(
                "3301",
                "Hang the door",
                "1501",
                "To do",
                html_notes='<body>Like this <img data-asana-gid="6001" data-asana-type="attachment" src="https://example.com/x"></body>',
            )
        ],
        attachments={
            "3301": [
                {"gid": "6001", "name": "door.png", "host": "asana", "size": 4},
                {"gid": "6003", "name": "notes.txt", "host": "asana", "size": 5},
                {
                    "gid": "6002",
                    "name": "Spec",
                    "host": "gdrive",
                    "view_url": "https://drive.google.com/file/d/abc",
                },
            ]
        },
        images={"3301": [picture]},
        files={"3301": [notes]},
        comments={
            "3301": [
                {
                    "gid": "9001",
                    "resource_subtype": "comment_added",
                    "html_text": "<body>Looks good</body>",
                    "created_at": "2026-03-04T10:00:00.000Z",
                    "created_by": SAM,
                },
                {
                    "gid": "9002",
                    "resource_subtype": "assigned",
                    "text": "assigned to you",
                    "created_by": SAM,
                },
            ]
        },
    )
    envelope, _posts, tally = _map(read, _placement([read]))

    task = envelope["tasks"][0]
    assert "![door.png](/uploads/5/k1.png)" in task["description"]
    assert "[Spec](https://drive.google.com/file/d/abc)" in task["description"]
    assert {"type": "attached", "target_external_ref": "entry:assets/k2.txt"} in task[
        "links"
    ]
    assert [(c["author_handle"], c["body"]) for c in task["comments"]] == [
        ("Sam Bee", "Looks good")
    ]
    assert tally.comments == 1


def test_a_portfolios_fields_are_its_initiatives_and_goals_are_progress_widgets():
    """A portfolio's fields are declared once on its initiative, each
    project holding its value. A goal measured by its work counts the tasks
    done in it (its milestones, when it is measured by them), a manual one
    shows Asana's number, a subgoal sits beside its
    parent, and a goal whose work did not come over stays behind."""
    projects = {
        "1201": {
            "custom_fields": [
                {
                    "gid": "901",
                    "name": "Budget",
                    "resource_subtype": "number",
                    "number_value": 1200,
                }
            ]
        },
        "1202": {
            "custom_fields": [
                {
                    "gid": "901",
                    "name": "Budget",
                    "resource_subtype": "number",
                    "number_value": None,
                }
            ]
        },
    }
    definitions, values, fields = am.map_portfolio_fields({"901"}, projects)
    assert definitions == [{"name": "Budget", "type": "number", "position": 0}]
    assert values == {
        "1201": [
            {"property_name": "Budget", "property_type": "number", "value_number": 1200}
        ]
    }
    assert fields.counts() == {"Budget": ("number", 1)}

    placement = am.Placement(
        projects={"1201": 1, "1202": 2},
        initiative_of={"1201": 0, "1202": 1},
        tasks={"3001": 1, "3002": 2, "3003": 3},
        home_of={"3001": "1202", "3002": "1201", "3003": "1201"},
        milestones={"3002"},
    )
    goals = {
        "4001": {
            "gid": "4001",
            "name": "Ship the launch",
            "due_on": "2026-06-30",
            "metric": {
                "progress_source": "project_task_completion",
                "target_number_value": 100,
                "is_custom_weight": True,
            },
        },
        "4002": {
            "gid": "4002",
            "name": "Sign-ups",
            "metric": {"progress_source": "manual", "current_number_value": 40},
        },
        "4003": {
            "gid": "4003",
            "name": "Elsewhere",
            "metric": {"progress_source": "manual"},
        },
        "4004": {
            "gid": "4004",
            "name": "Hit the milestones",
            "metric": {"progress_source": "project_milestone_completion"},
        },
    }
    supporting = {
        "4001": [
            {"supporting_resource": {"gid": "1201", "resource_type": "project"}},
            {"supporting_resource": {"gid": "3001", "resource_type": "task"}},
            {"supporting_resource": {"gid": "4002", "resource_type": "goal"}},
        ],
        "4002": [],
        "4003": [{"supporting_resource": {"gid": "1999", "resource_type": "project"}}],
        "4004": [{"supporting_resource": {"gid": "1201", "resource_type": "project"}}],
    }
    tally = am.Tally()
    dashboards = am.map_goals(
        goals, supporting, placement, {}, tally, today="2026-03-10"
    )

    assert set(dashboards) == {0}
    DashboardEnvelope.model_validate(dashboards[0])
    definition = normalize_dashboard_definition(dashboards[0]["definition"])
    shipped, signups, milestones = definition["widgets"]
    assert shipped["title"] == "Ship the launch"
    assert "tasks.project_id IN (1)" in shipped["binding"]["sql"]
    assert "tasks.id IN (1)" in shipped["binding"]["sql"]
    assert shipped["options"]["target"] == "100"
    assert shipped["options"]["target_date"] == "2026-06-30"
    assert signups["binding"] == {
        "source": "values",
        "values": [{"day": "2026-03-10", "value": "40"}],
    }
    assert signups["grid"]["x"] == 4
    # Measured by its milestones, it counts those alone.
    assert "tasks.id IN (2)" in milestones["binding"]["sql"]
    assert "project_id" not in milestones["binding"]["sql"]
    assert tally.left == {"goals_without_work": 1, "contribution_weights": 1}
