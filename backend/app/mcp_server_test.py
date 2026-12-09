"""The in-app MCP server exposes only a curated surface.

Builds the route-backed server from the real app (no DB/network needed) and
asserts the RouteMap curation holds: tools cover initiatives and the tools they
hold (+ the shared comment surface, + the edges between them), and the *write*
surface is exactly the allow-list — create and edit each of those, draw one
edge, and nothing destructive, bulk, AI-generating, sharing, or property/tag.
"""

import json
from types import SimpleNamespace

import httpx
import pytest
from fastmcp import Client
from fastmcp.tools.base import ToolResult
from mcp.types import CallToolRequestParams, TextContent

from app.core.tools import Tool
from app.main import app
from app.mcp_descriptions import TOOL_DESCRIPTIONS, described_names
from app.mcp_server import (
    _FILTER_DATASETS,
    _MCP_MAX_PAGE_SIZE,
    _MCP_PAGE_SIZE,
    _OPEN_TASKS,
    ArgumentDefaultsMiddleware,
    TrimResultMiddleware,
    _free_form_keys,
    build_mcp_server,
)

# A tool is a "write" if its operationId begins with one of these verbs.
_WRITE_PREFIXES = (
    "create_",
    "update_",
    "move_",
    "delete_",
    "archive_",
    "duplicate_",
    "reorder_",
    "set_",
    "batch_",
    "generate_",
    "put_",
    "replace_",
    "patch_",
    "post_",
    "remove_",
    "add_",
    "step_",
    "reset_",
    "upload_",
    "import_",
    "copy_",
    "vote_",
    "toggle_",
    "start_",
    "stop_",
    "sort_",
    "hold_",
    "release_",
    "upgrade_",
)

# The only mutations the MCP server is allowed to expose (handler names).
_SAFE_WRITES = {
    # Every tool an initiative holds: author it and edit it.
    "create_project",
    "update_project",
    "create_file",
    "update_file",
    "create_calendar",
    "update_calendar",
    "create_dashboard",
    "update_dashboard",
    "create_post",
    "update_post",
    "create_wiki",
    "update_wiki",
    "create_contact",
    "update_contact",
    "create_form",
    "update_form",
    # And what those tools hold: a project's tasks, a calendar's events, a
    # wiki's pages, and the comments on any of them.
    "create_task",
    "update_task",
    "move_task",
    # One checklist tick. The task update rewrites the list's lines but never
    # its done flags, so this is the only way to mark a piece of a task done.
    "toggle_checklist_item",
    "create_calendar_event",
    "update_calendar_event",
    # A page is authored and edited, not dragged: where it sits in the tree is
    # `move`, which takes a parent and a position, so it sits with the reorders.
    "create_wiki_page",
    "update_wiki_page",
    "create_comment",
    "update_comment",
    # One edge between two of them. No ``update_`` pair: an edge has no fields
    # to edit, only ends and a type, which are what it is.
    "create_relationship",
    # A row of a tool a plug-in brings, or of one of its items, by kind:
    # authored and edited as a built-in tool's are. Its duplicate and its
    # actions stay off, as a built-in tool's duplicate and resets do.
    "create_plugin_tool_row",
    "update_plugin_tool_row",
    # Its counter fields' counts, which two updates landing together would
    # lose one of, as a counter's step.
    "step_plugin_tool_row",
}


async def test_mcp_tools_are_curated():
    """What riding in on a tag would have brought, and why each stays out.

    Opening a tool's tag exposes every GET it carries, and a few of those are
    not the working surface the rest are. ``comments``, ``search`` and
    ``relationships`` are deliberately not READ_TAGs: the reads they keep are
    named by path shape, and the rest fall through the default-deny catch-all.
    """
    tools = await build_mcp_server(app).list_tools()
    names = [t.name.lower() for t in tools]

    assert names, "expected the curated tools to be present"

    # Every tool is for an initiative, one of the tools an initiative holds, or
    # the comment surface they share. Everything else (admin, auth, settings,
    # users, uploads, grants, …) carries none of these words, so this also
    # proves none of them are exposed.
    allowed = (
        "initiative",
        "comment",
        # The things a tool holds, which the enum names only their parent of:
        # a task belongs to a project.
        "task",
        # A task's checklist, ticked one item at a time.
        "checklist",
        # How full each of a project's status columns is, where a move into a
        # full one is refused.
        "column_limits",
        # A collection in Files, read through the files tag.
        "collection",
        "backlink",
        # The edges between them, which belong to no one tool.
        "relationship",
        "widget",
        # And the way in when a caller knows a name rather than an id.
        "search",
        # How many of each, for every tool at once.
        "tool_counts",
        # The caller's communities: where a session learns its community_id.
        "list_communities",
        # Every tool a plug-in brings, and its rows, by kind.
        "plugin_tool",
        # An item's history, and its body at one of its saves.
        "history",
        "version_body",
        *(tool.value for tool in Tool),
        *(tool.plural for tool in Tool),
    )
    off_list = [n for n in names if not any(a in n for a in allowed)]
    assert not off_list, f"tools outside the allow-list: {off_list}"

    # And every tool an initiative holds is readable. Derived from the enum
    # rather than listed, so a seventh kind arrives here as a failure rather
    # than as a surface nobody remembered to open.
    for tool in Tool:
        stem = tool.value.replace("_", "")
        assert any(stem in n.replace("_", "") for n in names), (
            f"no MCP tool reads {tool.value}"
        )
    # And what those tools hold reads back by its own id.
    assert {"read_calendar_event", "read_wiki_page"} <= set(names)

    # Join requests sit on the initiatives router and would otherwise ride in on
    # its tag, but they name who asked to be let in and quote their note — a
    # manager's queue, not a working surface. Carved out explicitly.
    assert not [n for n in names if "join_request" in n]

    # Names are lowercased so a differently-cased operationId can't dodge the
    # write-prefix check.
    writes = {n for n in names if n.startswith(_WRITE_PREFIXES)}
    # Exactly the allow-list — no delete/archive/reset/reorder/duplicate/batch,
    # no AI generation, no grants, no property or tag mutation.
    assert writes == _SAFE_WRITES, f"write surface changed: {sorted(writes)}"

    # Every tool is writable, derived from the enum rather than read back off
    # the set above, so an eighth tool arrives here as a failure rather than as
    # a tool nobody remembered to make writable.
    for tool in Tool:
        assert f"create_{tool.value}" in writes, f"no MCP tool creates {tool.value}"
        assert f"update_{tool.value}" in writes, f"no MCP tool edits {tool.value}"

    reads = set(names)
    # Bytes rather than an answer: a file, one of its versions, a calendar
    # file. None is something a tool result carries usefully.
    assert not [n for n in reads if "download" in n or "export" in n]
    # People rather than work: who voted which way, who has read a notice.
    assert not [n for n in reads if "voter" in n or n.endswith("_reads")]
    # The dashboard editor's own vocabulary, not anything a dashboard shows.
    assert not [n for n in reads if "widget_catalog" in n or "installed_listing" in n]
    # What a dashboard's tiles currently say is the whole point of reading one.
    assert any("load_dashboard_data" in n for n in reads)
    # A task is given a type by reading them.
    assert "list_task_types" in reads

    # The two reads that pair with the comment write; not the guild-wide
    # activity feed or the @-mention picker's search.
    assert {"list_comments", "read_comment"} <= reads
    assert not {"recent_comments", "search_mentionables"} & reads
    # The general search; not what a text field offers before or while typing.
    assert "search_community" in reads
    assert not {"recent_community", "suggest_community"} & reads
    # One thing's edges.
    assert "list_relationships" in reads
    # An item's history reads; not the AI summary of a body's changes, which
    # rides on the same tag but is a POST.
    assert {"read_history", "read_version_body", "read_cell_history"} <= reads
    assert "summarize_changes" not in reads

    # The caller's communities, where a session learns the ``community_id``
    # every other tool takes; the router's other routes are one community's
    # administration.
    community_routes = [t.name for t in tools if "/communities" in t._route.path]
    assert community_routes == ["list_communities"]


async def test_the_trim_keeps_each_tool_s_free_form_fields_and_drops_the_rest():
    """Free-form keys are read off the response schema. A document's body and
    a dashboard's config are the thing's own, and reach the caller untouched; a
    task has none, so all of it is trimmed. The text a client without
    structured content reads says the same, serialized compactly, and text
    that is not JSON passes through."""
    schema = {
        "type": "object",
        "properties": {
            "result": {"type": "array", "items": {"$ref": "#/$defs/Read"}},
        },
        "$defs": {
            "Read": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "content": {"anyOf": [{"type": "object"}, {"type": "null"}]},
                    "value": {},
                    "owner": {"$ref": "#/$defs/Owner"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                },
            },
            "Owner": {"type": "object", "properties": {"name": {"type": "string"}}},
        },
    }
    assert _free_form_keys(schema) == {"content", "value"}
    assert _free_form_keys(None) == frozenset()

    server = build_mcp_server(app)
    (trim,) = [m for m in server.middleware if isinstance(m, TrimResultMiddleware)]
    assert "content" in trim._free_form_keys["read_file"]
    assert "config" in trim._free_form_keys["read_dashboard"]
    assert not trim._free_form_keys["read_task"] - {"value"}

    payload = {"guild": {"avatar_base64": "AAAA", "name": "g", "icon": None}}
    trimmed = ToolResult(structured_content=payload)
    plain = ToolResult(content=[TextContent(type="text", text="plain not json")])

    async def call_next(context):
        return trimmed if context.message.name == "read_guild" else plain

    def context(name: str) -> SimpleNamespace:
        return SimpleNamespace(message=SimpleNamespace(name=name))

    out = await TrimResultMiddleware().on_call_tool(context("read_guild"), call_next)
    assert out.structured_content == {"guild": {"name": "g"}}
    assert out.content[0].text == '{"guild":{"name":"g"}}'

    out = await TrimResultMiddleware().on_call_tool(context("read_file"), call_next)
    assert out.content[0].text == "plain not json"


def _schema_titles(schema, path="$"):
    """Every ``title`` annotation in ``schema``, by where it sits."""
    found = []
    if isinstance(schema, dict):
        if isinstance(schema.get("title"), str):
            found.append(path)
        for name, sub in (schema.get("properties") or {}).items():
            found += _schema_titles(sub, f"{path}.{name}")
        for name, sub in (schema.get("$defs") or {}).items():
            found += _schema_titles(sub, f"{path}.$defs.{name}")
        for key in ("items", "additionalProperties", "not"):
            found += _schema_titles(schema.get(key), f"{path}.{key}")
        for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
            for i, sub in enumerate(schema.get(key) or ()):
                found += _schema_titles(sub, f"{path}.{key}[{i}]")
    return found


async def test_tool_inputs_carry_only_what_a_caller_supplies():
    """No session cookie (a caller authenticates with its key), no titles that
    only restate a field's name, no definitions nothing points at, and no
    output schema: that is for validating a result, not for a model to read;
    it was four fifths of ``tools/list``, and against it a trimmed result
    would fail validation for the keys it leaves out.

    ``main._inject_query_schemas`` retypes ``conditions`` and ``sorting`` to
    arrays for the REST/Orval surface; the MCP tool must present them as JSON
    strings instead, or the request builder serializes an array via Python
    str() (single-quoted) and the backend's json.loads rejects it. Each names
    the fields it takes, from the field registry, so a model doesn't guess at
    columns. A page is sized for a model."""
    tools = await build_mcp_server(app).list_tools()

    assert [t.name for t in tools if t.output_schema is not None] == []

    strings = 0
    for tool in tools:
        params = tool.parameters or {}
        props = params.get("properties", {})
        assert "session_token" not in props, tool.name
        assert "session_token" not in params.get("required", []), tool.name
        assert _schema_titles(params) == [], tool.name
        body = json.dumps({k: v for k, v in params.items() if k != "$defs"})
        defs = params.get("$defs", {})
        for name in defs:
            reached = f'"#/$defs/{name}"' in body or any(
                f'"#/$defs/{name}"' in json.dumps(d) for d in defs.values()
            )
            assert reached, f"{tool.name} keeps unused $defs/{name}"
        for name in ("conditions", "sorting"):
            schema = props.get(name)
            if schema is not None:
                strings += 1
                assert schema.get("type") == "string", (
                    f"{tool.name}.{name} should be a JSON string, got {schema}"
                )
    assert strings, "expected at least one tool exposing conditions/sorting"

    # A *property* called ``title`` is not an annotation, and stays.
    by_name = {t.name: t for t in tools}
    create_task = by_name["create_task"]
    assert "title" in create_task.parameters["properties"]
    assert "title" in create_task.parameters["required"]

    for tool in Tool:
        listed = by_name[f"list_{tool.plural}"]
        props = listed.parameters["properties"]
        for name in (
            "initiative_id",
            "search",
            "tag_ids",
            "property_filters",
            "conditions",
        ):
            assert name in props, f"{listed.name} has no {name}"

    filtered = {
        t.name: t.parameters["properties"]["conditions"]["description"]
        for t in tools
        if "conditions" in t.parameters.get("properties", {})
    }
    # A new list that takes conditions is told which dataset they filter.
    assert set(filtered) == set(_FILTER_DATASETS)
    for name, text in filtered.items():
        if _FILTER_DATASETS[name] != "tasks":
            # A tool's own list names the columns it returns, and no other.
            assert "updated_at" in text and "tag_ids" not in text, name
            continue
        for field in ("project_id", "status_category", "assignee_ids", "due_date"):
            assert field in text, f"{name} conditions do not name {field}"
        # The task lists have no initiative argument, so it is a condition.
        assert "initiative_ids" in text, name
    assert "end_date" in filtered["list_projects"]

    sorted_lists = {
        t.name: t.parameters["properties"]["sorting"]["description"]
        for t in tools
        if "sorting" in t.parameters.get("properties", {})
    }
    assert sorted_lists
    for name, text in sorted_lists.items():
        # What the board and table sort by, including the fields declared only
        # to be sorted on.
        for field in ("due_date", "priority", "date_group", "status_position"):
            assert field in text, f"{name} sorting does not name {field}"
        # And not the lifecycle columns no client offers.
        assert "deleted_at" not in text and "hold_id" not in text, name

    paged = [t for t in tools if "page_size" in t.parameters.get("properties", {})]
    assert paged
    for tool in paged:
        schema = tool.parameters["properties"]["page_size"]
        assert 1 <= schema["default"] <= _MCP_PAGE_SIZE, tool.name
        assert schema["maximum"] <= _MCP_MAX_PAGE_SIZE, tool.name
        assert schema["minimum"] == 1, tool.name


@pytest.mark.always
async def test_every_tool_says_what_it_does_to_what_it_touches():
    """Each tool carries a title and says whether it reads, adds, or changes
    what is there, as a directory listing asks; its name fits one."""
    tools = {t.name: t for t in await build_mcp_server(app).list_tools()}

    for tool in tools.values():
        assert len(tool.name) <= 64, tool.name
        assert tool.title and tool.annotations is not None, tool.name
        assert tool.annotations.title == tool.title, tool.name
        assert tool.annotations.open_world_hint is False, tool.name
        if tool.annotations.read_only_hint:
            assert tool.annotations.destructive_hint is None, tool.name
        else:
            assert tool.annotations.destructive_hint is not None, tool.name
    assert tools["list_tasks"].title == "List tasks"
    assert tools["list_tasks"].annotations.read_only_hint is True
    assert tools["create_task"].annotations.destructive_hint is False
    assert tools["update_task"].annotations.destructive_hint is True
    assert tools["move_task"].annotations.destructive_hint is True


async def test_every_tool_is_described_for_the_model_calling_it():
    """A tool says what it answers, not only its name — which was all a tool
    search had to go on for a third of them — in plain text, with no Sphinx
    markup or class essays."""
    tools = await build_mcp_server(app).list_tools()
    names = {t.name for t in tools}

    assert names - described_names() == set(), "tools with no MCP description"
    # And nothing here describes a tool that is not exposed.
    assert set(TOOL_DESCRIPTIONS) - names == set(), "descriptions for no tool"

    for tool in tools:
        texts = [tool.description or ""] + [
            sub["description"]
            for sub in _subschemas_of(tool.parameters)
            if isinstance(sub.get("description"), str)
        ]
        for text in texts:
            assert "``" not in text, f"{tool.name}: {text[:80]}"
            assert ":func:" not in text and ":class:" not in text, tool.name

    # A nested model's docstring is cut to its summary: the grant row's ran on
    # for paragraphs about the sharing panel.
    (create_project,) = [t for t in tools if t.name == "create_project"]
    grant = create_project.parameters["properties"]["grants"]["items"]
    assert grant["description"].startswith("One `resource_grants` row")
    assert "\n\n" not in grant["description"]


def _subschemas_of(schema):
    if isinstance(schema, dict):
        yield schema
        for value in schema.values():
            if isinstance(value, dict):
                yield from _subschemas_of(value)
            elif isinstance(value, list):
                for item in value:
                    yield from _subschemas_of(item)


def _call(name: str, arguments: dict | None):
    return SimpleNamespace(
        message=CallToolRequestParams(name=name, arguments=arguments),
        copy=lambda message: SimpleNamespace(message=message),
    )


async def _arguments_after(middleware, name: str, arguments: dict | None) -> dict:
    seen = {}

    async def call_next(context):
        seen.update(context.message.arguments)
        return ToolResult(structured_content={})

    await middleware.on_call_tool(_call(name, arguments), call_next)
    return seen


async def test_a_call_gets_the_defaults_it_left_out():
    """My tasks left unfiltered are the open ones; asked for, every task comes
    back, and a filter of the caller's own wins. A page size is held to its
    bounds. End to end through the built server, the request a call makes
    carries the MCP defaults it left out."""
    middleware = ArgumentDefaultsMiddleware(
        {"list_my_tasks": {"conditions": _OPEN_TASKS}}, {"list_files": (20, 50)}
    )

    unfiltered = await _arguments_after(middleware, "list_my_tasks", {})
    open_categories = json.loads(unfiltered["conditions"])[0]["value"]
    assert set(open_categories) == {"backlog", "todo", "in_progress"}
    everything = await _arguments_after(
        middleware, "list_my_tasks", {"conditions": "[]"}
    )
    assert everything["conditions"] == "[]"
    # Other tools are left alone.
    assert await _arguments_after(middleware, "list_tasks", None) == {}

    for given, page_size in (
        ({}, 20),
        # Zero means "everything" to the route; here it means the default page.
        ({"page_size": 0}, 20),
        ({"page_size": 500}, 50),
        ({"page_size": 7}, 7),
    ):
        after = await _arguments_after(middleware, "list_files", given)
        assert after["page_size"] == page_size, given

    server = build_mcp_server(app)
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"items": [], "has_next": False})

    for tool in await server.list_tools():
        if tool.name == "list_my_tasks":
            tool._client = httpx.AsyncClient(
                transport=httpx.MockTransport(answer), base_url="http://test"
            )

    async with Client(server) as client:
        await client.call_tool_mcp("list_my_tasks", {})

    (request,) = requests
    assert json.loads(request.url.params["conditions"]) == json.loads(_OPEN_TASKS)
    assert request.url.params["page_size"] == str(_MCP_PAGE_SIZE)


async def test_a_write_with_a_body_replies_with_its_id_and_version():
    """A file or wiki page written through the MCP server answers with which one
    it was and the version its next edit sends, not the body just sent; a read
    still carries the body, and the description says what the write answers."""
    server = build_mcp_server(app)
    (trim,) = [m for m in server.middleware if isinstance(m, TrimResultMiddleware)]
    writes = {"create_file", "update_file", "create_wiki_page", "update_wiki_page"}
    assert writes <= trim._body_writes
    assert "read_file" not in trim._body_writes
    tools = {tool.name: tool for tool in await server.list_tools()}
    assert tools["update_file"].description.endswith(
        "Replies with only its `id` and `content_version`."
    )

    file = {
        "id": 7,
        "name": "Plan",
        "content": {"type": "doc"},
        "content_version": "v2",
    }

    async def call_next(context):
        return ToolResult(structured_content=file)

    out = await trim.on_call_tool(_call("update_file", None), call_next)
    assert out.structured_content == {"id": 7, "content_version": "v2"}
    out = await trim.on_call_tool(_call("read_file", None), call_next)
    assert out.structured_content["content"] == {"type": "doc"}
