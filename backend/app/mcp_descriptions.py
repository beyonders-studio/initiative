"""What each MCP tool says it does, written for the model that calls it.

A route's own description is its handler's docstring, written for whoever
maintains the handler: why a path is declared where it is, which surface of the
app calls it, how a gate is put together. A model choosing a tool needs
something else — what the tool answers, which arguments matter, and what to
call next — and a tool with no docstring was described by its name alone
("List Tasks"), which is also all a tool search had to go on.

So the MCP surface describes its tools here, and nothing here reaches the REST
API or the generated client.

  * The four tools every kind of tool has — list, read, create, edit — are
    described from the ``Tool`` enum, so a new tool arrives described.
  * Every other tool, and any of those four that has more to say, is written
    out in :data:`TOOL_DESCRIPTIONS`, which wins over the template.

``mcp_server_test`` fails for an exposed tool this module cannot describe, and
for an entry here that names no tool.
"""

from __future__ import annotations

from app.core.tools import Tool

#: What a tool is called in prose, where its enum value isn't the word a
#: person uses: a post is a notice on its initiative's board.
_NOUNS: dict[Tool, tuple[str, str]] = {
    Tool.post: ("notice", "notices"),
}


def _nouns(tool: Tool) -> tuple[str, str]:
    return _NOUNS.get(
        tool, (tool.value.replace("_", " "), tool.plural.replace("_", " "))
    )


def _templated(tool: Tool) -> dict[str, str]:
    one, many = _nouns(tool)
    return {
        f"list_{tool.plural}": (
            f"List the {many} in a community that the caller can see. Narrow "
            "with `initiative_id`, `search`, `tag_ids` or `conditions`; follow `has_next` for more pages."
        ),
        f"read_{tool.value}": f"Read one {one} by id.",
        f"create_{tool.value}": (
            f"Create a {one} in an initiative (`initiative_id`). The caller owns "
            "it; `grants` says who else it is shared with."
        ),
        f"update_{tool.value}": f"Change a {one}. Only the fields sent change.",
    }


#: Written out: everything the template does not cover, and the template's
#: tools where a field needs explaining.
TOOL_DESCRIPTIONS: dict[str, str] = {
    # --- Where to start -----------------------------------------------------
    "list_communities": (
        "The communities the caller belongs to, with each one's `id` and the "
        "caller's role there. Every other tool except `list_my_tasks` and "
        "`list_my_calendar_entries` takes one of these ids as `community_id`, "
        "so this is the first call when the community isn't known."
    ),
    "list_initiatives": (
        "The initiatives the caller belongs to in a community. An initiative "
        "holds the projects, files and other tools; most lists narrow "
        "by its `id` as `initiative_id`. A community admin can pass "
        "`scope=community` for every initiative in the community."
    ),
    "list_initiative_directory": (
        "The initiatives in a community that any member may discover and join, "
        "with what each publishes about itself. None of their content."
    ),
    "get_initiative": "Read one initiative by id: its settings and which tools it has on.",
    "list_initiative_pins": (
        "The tools pinned to an initiative's sidebar, each tool's pins in the "
        "order the caller keeps that tool's list in. Of one initiative "
        "(`initiative_id`), or of every initiative the caller reads."
    ),
    "get_initiative_defaults": (
        "What a community sets for every initiative in it: each tool's switch, "
        "what the built-in member role may do, and whether managers may add "
        "roles. A value set here stands over each initiative's own."
    ),
    "list_initiative_roles": "An initiative's roles and what each may do.",
    "get_initiative_members": (
        "One page of an initiative's members, each with their role. Narrow with "
        "`search`, or to managers with `is_manager`."
    ),
    "search_initiative_members": (
        "Find people in an initiative by name, for an id to assign or mention. "
        "Pass `user_id` (repeatable) to look up known ids instead."
    ),
    "search_community": (
        "Find anything in a community by name or text: tasks, files, wiki pages, "
        "events, comments, tags and the rest, ranked. The quickest way to an id "
        "when you know what a thing is called. Narrow with `types` or "
        "`initiative_id`."
    ),
    "get_tool_counts": (
        "How many of one kind of tool an initiative (or the community) holds in "
        "each view — active, archived and so on — and, with `include_tags`, "
        "how many per tag."
    ),
    "get_tool_counts_by_initiative": (
        "How many live items of every kind of tool each initiative holds, in one call."
    ),
    # --- Projects and tasks -------------------------------------------------
    "list_projects": (
        "List the projects in a community that the caller can see. Narrow with "
        "`initiative_id`, `search`, `tag_ids` or `conditions`; `slim` "
        "returns only ids and names, and `writable` only the projects the "
        "caller may add tasks to. Follow `has_next` for more pages."
    ),
    "create_project": (
        "Create a project. `initiative_id` places it in an initiative; "
        "`template_id` starts it as a copy of a template project. "
        "The caller owns it; `grants` says who else it is shared with."
    ),
    "list_task_statuses": (
        "A project's status columns, in board order, with each one's category "
        "(backlog, todo, in_progress, done). Their ids are what `create_task` "
        "and `update_task` take as `task_status_id`."
    ),
    "list_task_type_gallery": (
        "Ready-made task types a project can add (Event, Chore, Bill, …), "
        "grouped by what they are for, in the caller's language, with the "
        "fields and starting values each brings."
    ),
    "list_task_types": (
        "A project's task types (Task, Bug, Idea, Milestone, or the project's "
        "own), in order, with which is the default. Their ids are what "
        "`create_task` and `update_task` take as `task_type_id`."
    ),
    "list_initiative_task_statuses": (
        "The status columns used across an initiative's projects, one per name "
        "and category, with how many projects use each."
    ),
    "list_column_limits": (
        "The board columns with a limit in each named project (`project_id`, "
        "repeatable), and how many open tasks each holds. A full column refuses "
        "new tasks and moves into it."
    ),
    "list_tasks": (
        "List tasks in a community, filtered with `conditions` — for one "
        "project, `project_id`; for one initiative, `initiative_ids`. Sort with "
        "`sort`; follow `has_next` for more pages. Archived tasks are left "
        "out unless `include_archived`."
    ),
    "list_task_groups": (
        "The groups the tasks `conditions` match fall into, grouped by one "
        "field (`group_by`, `property:<id>` for a property or `tag:<id>` for a "
        "tag's value), in the "
        "order a grouped list shows them, and the groups each task id is in. "
        "A date groups by `bucket`."
    ),
    "list_my_tasks": (
        "Tasks assigned to the caller across every community they belong to, or "
        "with `created` the ones they created. Left without `conditions`, only "
        "open tasks (not done); send `conditions` — `[]` for every task — to "
        "choose. A `guild_ids` condition narrows to some communities."
    ),
    "read_task": (
        "Read one task by id: its status, people, dates, checklist, and tags "
        "with their values. `properties` lists its project's properties "
        "(`project_id` set) and what installed plug-ins show on it "
        "(`install_id` and `key` set)."
    ),
    "create_task": (
        "Create a task in a project (`project_id`). Left without "
        "`task_status_id`, it goes in the project's default column, and "
        "without `task_type_id` it is the project's default type. "
        "`description` is markdown; `checklist` takes lines of text."
    ),
    "update_task": (
        "Change a task. Only the fields sent change. `status_category` (e.g. "
        "`done`) moves it to that category's column without knowing the column "
        "id. `add_assignee_ids`/`remove_assignee_ids` change people without "
        "replacing the list; `assignee_ids` and `tags` replace it. "
        "`checklist` rewrites the lines but never their ticks — use "
        "`toggle_checklist_item`. `task_type_id` changes its type (see "
        "`list_task_types`) and keeps everything it holds. To move it to "
        "another project, `move_task`."
    ),
    "move_task": (
        "Move a task to another project (`target_project_id`), into that "
        "project's default column. It keeps a type of the same name there, or "
        "takes that project's default type, and its values of its project's "
        "properties where that project has properties of the same name and type."
    ),
    "toggle_checklist_item": (
        "Tick or untick one checklist item on a task, by the item's `id` from "
        "`read_task`."
    ),
    "read_task_case": (
        "For a task opened from an operations case: how the case was filed and "
        "by whom. 404 for an ordinary task."
    ),
    # --- Comments -----------------------------------------------------------
    "list_comments": (
        "The comment thread on one thing, named by `subject_type` (`task`, "
        "`project`, `wiki_page`, …) and `subject_id`. Newest conversations "
        "first, each with its replies; follow `next_cursor` for older ones."
    ),
    "create_comment": (
        "Comment on one thing, named by `subject_type` and `subject_id`. "
        "`content` is markdown; `parent_comment_id` makes it a reply."
    ),
    "read_comment": "Read one comment by id.",
    "update_comment": (
        "Change the text of a comment the caller wrote, or resolve or reopen a "
        "conversation on selected words with `resolved`."
    ),
    # --- Files --------------------------------------------------------------
    "read_file": (
        "Read one file by id, with its body. A body can be large: pass "
        "`include_content=false` for the name, tags and custom values alone. "
        "`properties` lists its values of the properties of each collection "
        "it is in."
    ),
    "update_file": (
        "Change a file. Only the fields sent change. To change its body, send "
        "the whole new `content` with the `content_version` of the read it was "
        "made from; if somebody changed the body since, the write is refused "
        "and the file should be read again."
    ),
    "list_file_versions": "The stored versions of an uploaded file, newest first.",
    # --- Calendars ----------------------------------------------------------
    "create_calendar": (
        "Create a calendar in an initiative (`initiative_id`). Without one it "
        "is a community calendar, which only a community admin may make. The "
        "caller owns it; `grants` says who else it is shared with."
    ),
    "list_calendar_entries": (
        "What is on in a community between `start_after` and `start_before`: "
        "events, with repeating ones expanded, beside the tasks due. Narrow "
        "with `initiative_id` or `calendar_ids`, filter the tasks with "
        "`conditions`, and add projects or poll closings with "
        "`include_projects`/`include_polls`."
    ),
    "list_calendar_events": (
        "The events alone, no tasks, starting between `start_after` and "
        "`start_before`: a repeating one once for each occurrence there, named "
        "by its `original_start`. Narrow with `initiative_id` or "
        "`calendar_ids`; `tz` says which days the window covers for all-day "
        "events."
    ),
    "list_my_calendar_entries": (
        "The caller's events and assigned tasks across every community between "
        "`start_after` and `start_before`. Narrow with `community_ids`."
    ),
    "read_calendar_event": (
        "Read one event by id. For one occurrence of a repeating event, pass "
        "its `occurrence`."
    ),
    "create_calendar_event": (
        "Create an event on a calendar (`calendar_id`). `recurrence` takes RFC "
        "5545 lines; `attendee_ids` invites people."
    ),
    "update_calendar_event": (
        "Change an event. Only the fields sent change. For a repeating event, "
        "`scope` says which occurrences: `this` one (named by `occurrence`), "
        "`following`, or `all`. `calendar_id` moves it to another calendar."
    ),
    # --- Dashboards ---------------------------------------------------------
    "read_dashboard": (
        "Read one dashboard by id: its layout and widgets. What the widgets "
        "currently show is `load_dashboard_data`."
    ),
    "update_dashboard": (
        "Change a dashboard's name or description, or replace its "
        "`definition`/`config`. Only the fields sent change."
    ),
    "load_dashboard_data": (
        "What every widget on a dashboard currently shows, in one call. A "
        "widget whose query is refused says so in its own entry. A dashboard "
        "with controls takes picks as its address bar spells them: `range` "
        "(`last-30-days`, `quarter-to-date`, `2026-q3`, "
        "`2026-10-01..2026-12-06`), `compare` (`previous-period`, "
        "`previous-year`, `previous-year-weekday`, `none` or a range), "
        "`grain` and `filter` (`project:12,14`); a widget's `ignores` names "
        "the controls it does not follow. A number written in by hand is in "
        "its widget's `values` binding, read by `read_dashboard`."
    ),
    # --- Notices ------------------------------------------------------------
    "create_post": (
        "Post a notice to an initiative's board (`initiative_id`). "
        "`scheduled_for` holds it back until then; `poll` attaches a poll. The "
        "caller owns it; `grants` says who else it is shared with."
    ),
    "update_post": (
        "Edit a notice. Only the fields sent change. `scheduled_for` moves a "
        "schedule not yet reached; sending it as `null` publishes the notice "
        "now. A notice already up cannot be rescheduled."
    ),
    "get_post_timeline": (
        "The months a board has notices in, newest first, with how many in "
        "each. Takes the same filters as `list_posts`."
    ),
    # --- Collections --------------------------------------------------------
    "list_collections": (
        "The collections in an initiative's Files that the caller can see, "
        "each with how many of its files they can open."
    ),
    "read_collection": "Read one collection of files by id.",
    "list_collection_files": (
        "The files in one collection the caller can open. Takes the same "
        "filters as `list_files`."
    ),
    "list_collection_shapes": (
        "The ready-made shapes a new collection can start as, with the lists "
        "each shows and the properties it brings."
    ),
    "get_collection_file_properties": (
        "One file's values of a collection's properties, for a file in the "
        "collection the caller can open."
    ),
    "get_collection_files_timeline": (
        "The months files joined one collection, newest first, with how many "
        "the caller can open in each. Takes the same filters as "
        "`list_collection_files`."
    ),
    "list_folders": (
        "The folders of an initiative's tools that the caller can see, each "
        "with its `tool` and the one it is in (`parent_id`). That tool's list "
        "and its create take a `folder_id`."
    ),
    # --- Wikis --------------------------------------------------------------
    "update_wiki": (
        "Change a wiki: its name and description, its home page, page order "
        "and display settings. Only the fields sent change."
    ),
    "list_wiki_pages": (
        "Every page of a wiki, in reading order, without their bodies. Read a "
        "page's body with `read_wiki_page`."
    ),
    "create_wiki_page": (
        "Add a page to a wiki, under `parent_page_id` if given. It is a draft, "
        "hidden from readers, unless `is_draft=false`."
    ),
    "read_wiki_page": "Read one wiki page by id, with its body.",
    "update_wiki_page": (
        "Change a wiki page. Only the fields sent change. `is_draft=false` "
        "publishes it. To change its body, send the whole new `content` with "
        "the `content_version` of the read it was made from."
    ),
    # --- Forms --------------------------------------------------------------
    "list_form_versions": (
        "A form's published versions, newest first, with who published each "
        "and when; for whoever may edit the form, the unpublished draft above "
        "them."
    ),
    "read_form_version": (
        "One version of a form: its sections and questions as they were asked, "
        "each question with its `key` and answer type."
    ),
    "list_form_responses": (
        "A form's responses the caller may read, newest first, each with its "
        "answers by question and who gave them. Whoever may edit the form reads "
        "every one; anybody else their own and those about an item they can "
        "open. Narrow with `version_id`, `mine`, or "
        "`subject_kind` and `subject_id` for the responses about one item."
    ),
    "read_form_response": "Read one response to a form by id, with its answers.",
    "read_entry_form": (
        "The community's entry form, the form people answer when they join, "
        "with how many hours a newcomer has; and, under `owed`, the form the "
        "caller still owes it and when their time is up."
    ),
    "summarize_form": (
        "How a version of a form was answered across its submitted responses: "
        "a count for each option of a choice, and how many answered each other "
        "question. The current version unless `version_id` names another. "
        "Needs edit access to the form."
    ),
    # --- File previews ------------------------------------------------------
    "read_file_preview": (
        "What one version of a saved email or web page shows, as HTML, with an "
        "email's subject, sender, recipients, date and attachment names. "
        "`list_file_versions` gives the version ids."
    ),
    # --- History ------------------------------------------------------------
    "read_history": (
        "One item's history, newest first: each change with who made it and "
        "when, a field's value before and after (`changes`), a person, tag, "
        "link or property filed on it (`source`, `source_row`), and each save "
        "of its body (`action` `edited`). Name the item by `kind` (`task`, "
        "`file`, `wiki_page`, …) and `item_id`; only its editors can read it. "
        "Follow `next_cursor` for older changes."
    ),
    "read_version_body": (
        "A document's, spreadsheet's, whiteboard's or wiki page's body as it "
        "was at one of its saves: a change `read_history` lists with `action` "
        "`edited`."
    ),
    "read_cell_history": (
        "Each change to one spreadsheet cell, named by `sheet` and `cell` "
        "(such as `B4`), newest first, with what the cell held after it."
    ),
    # --- Relationships ------------------------------------------------------
    "list_relationships": (
        "What one thing is linked to — what it depends on, is part of, is "
        "related to or mentions — named as `kind:id` (e.g. `task:12`). "
        "`direction=inbound` lists what links to it instead."
    ),
    "create_relationship": (
        "Link two things in the same initiative, each named as `{type, id}`. "
        "`depends_on`: the source cannot proceed until the target; a task "
        "waiting on a task, an event or a project can say which end waits for "
        "which: `starts_after_finish`, `starts_after_start`, "
        "`finishes_after_finish` or `finishes_after_start`, each changing the "
        "one they have. `part_of`: the source is a piece of the target; "
        "`attached` and `related_to` belong together. 409 if the link is "
        "already there."
    ),
    # --- Tool plug-ins ------------------------------------------------------
    "read_plugin_tool": (
        "Read what a tool a plug-in brings holds, by its `kind`: the fields of "
        "its rows and of each of its items (their keys, kinds and options), "
        "which item sits under which, and its actions. Read it before writing "
        "a row, to know the keys `fields` takes."
    ),
    "list_plugin_tool_rows": (
        "List the rows of a tool a plug-in brings, by its `kind` "
        "(`<key>.<id>`): the tool's own rows in an initiative "
        "(`initiative_id`), or an item's rows under the row they sit in "
        "(`parent_id`). Each row's declared fields are in `fields`, and the "
        "people it names in `people`."
    ),
    "read_plugin_tool_row": (
        "Read one row of a tool a plug-in brings, or one of its items, by "
        "`kind` and id."
    ),
    "create_plugin_tool_row": (
        "Add a row to a tool a plug-in brings: of the tool, in an initiative "
        "(`initiative_id`), or of an item, under the row it sits in "
        "(`parent_id`). `fields` holds its declared fields by key, `people` "
        "the ones naming a person."
    ),
    "update_plugin_tool_row": (
        "Change a row of a tool a plug-in brings. Only the fields sent change; "
        "a counter is kept within its bounds."
    ),
    "step_plugin_tool_row": (
        "Move one counter field of a row of a tool a plug-in brings, named by "
        "its key in `field`: by `by` (negative to count down), or by its own "
        "step, up or `down`. It stays within its bounds."
    ),
}


def describe(name: str) -> str | None:
    """The description an MCP tool publishes, or ``None`` for a tool this
    module does not know."""
    if name in TOOL_DESCRIPTIONS:
        return TOOL_DESCRIPTIONS[name]
    for tool in Tool:
        templated = _templated(tool)
        if name in templated:
            return templated[name]
    return None


def described_names() -> frozenset[str]:
    """Every tool name this module describes."""
    names = set(TOOL_DESCRIPTIONS)
    for tool in Tool:
        names |= set(_templated(tool))
    return frozenset(names)
