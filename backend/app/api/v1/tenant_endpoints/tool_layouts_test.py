"""How an instance of a tool draws its items, and who may change it.

Reading follows reading the instance (or being in the initiative, for a shared
tool). Changing a project's layouts takes the right to configure it — its
owner, a manager of the initiative or a guild admin — with write access to it;
changing a shared tool's takes managing the initiative. Each layout changes on
its own, and keeps its own date.
"""

from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlalchemy.exc import DBAPIError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db.advisory_locks import LockNamespace, advisory_lock
from app.models.platform.guild import CommunityRole
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.tool_layout import ToolLayout
from app.schemas.tenant.tool_layout import MAX_DEPTH, MAX_NODES, MAX_PLUGIN_PARTS
from app.services.tenant import task_types as task_types_service
from app.services.tenant import tool_layouts as tool_layouts_service
from app.testing import (
    add_counter,
    create_project,
    create_resource_grant,
    install_tool_plugin,
    route_session_to_guild,
)


def _project(a: Any) -> dict[str, Any]:
    return {"tool": "project", "tool_id": a.project.id}


_FIELD = {"type": "field", "props": {"field": "title"}}


def _card(*children: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "board",
        "definition": {"card": {"type": "card", "children": list(children)}},
    }


_BOARD = _card(
    {
        "type": "stack",
        "props": {"direction": "row", "gap": "sm", "wrap": True},
        "children": [
            _FIELD,
            {"type": "field", "props": {"field": "property:12"}},
            {"type": "properties"},
            {"type": "field", "props": {"field": "plugin:3:ci.state"}},
            {"type": "plugin", "props": {"plugin": 3, "part": "builds"}},
        ],
    }
)
_TABLE = {
    "kind": "table",
    "definition": {
        "columns": [
            "title",
            "assignees",
            "dueDate",
            "property:12",
            "plugin:3:ci.state",
        ],
    },
}
#: A task's layout: the regions left out are drawn as shipped.
_TASK: dict[str, Any] = {
    "kind": "task",
    "definition": {
        "main": [
            {
                "type": "section",
                "props": {"title": "Work", "collapsed": True},
                "children": [
                    {"type": "field", "props": {"field": "description"}},
                    {"type": "field", "props": {"field": "property:12"}},
                    {"type": "plugin", "props": {"plugin": 3, "part": "builds"}},
                ],
            },
            {"type": "comments"},
        ],
    },
}


def _key(layout: dict[str, Any]) -> str:
    """A layout's kind, with the type of task a project's task page is for."""
    typed = layout.get("task_type_id")
    return f"{layout['kind']}:{typed}" if typed else layout["kind"]


def _dates(body: dict[str, Any]) -> dict[str, Any]:
    return {_key(layout): layout["updated_at"] for layout in body["layouts"]}


async def _types(session: AsyncSession, a: Any) -> list[Any]:
    await route_session_to_guild(session, a.guild.id)
    return await task_types_service.list_types(session, a.project.id)


def _for(payload: dict[str, Any], task_type: Any) -> dict[str, Any]:
    """A task page's payload, for one type of task."""
    return {**payload, "task_type_id": task_type.id}


async def test_a_project_draws_its_layouts_as_shipped_until_one_changes(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """Every list shows, and it opens on the first; a task page for each type
    of task, in the types' order. The list it opens on is its own change,
    which dates no layout. It shows the lists it chooses, and always one.
    Changes to a target take turns. A task page names one of its project's
    types, and a target names what its tool takes."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    types = await _types(session, a)
    url, params = a.g("/layouts/"), _project(a)

    response = await client.get(url, params=params, headers=a.headers)

    assert response.status_code == 200
    body = response.json()
    assert body["can_configure"] is True
    assert [
        (
            layout["kind"],
            layout.get("is_default"),
            layout.get("hidden"),
            layout.get("task_type_id"),
            layout["updated_at"],
        )
        for layout in body["layouts"]
    ] == [
        ("table", True, False, None, None),
        ("board", False, False, None, None),
        ("gantt", False, False, None, None),
        ("calendar", False, False, None, None),
        *(("task", None, None, task_type.id, None) for task_type in types),
    ]

    async def put(path: str, payload: dict[str, Any]):
        return await client.put(
            f"{url}{path}", params=params, json=payload, headers=a.headers
        )

    response = await put("default", {"kind": "board"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [
        layout["kind"] for layout in body["layouts"] if layout.get("is_default")
    ] == ["board"]
    assert set(_dates(body).values()) == {None}

    def shown(body: dict[str, Any]) -> list[tuple[str, bool]]:
        return [
            (layout["kind"], layout["is_default"])
            for layout in body["layouts"]
            if "is_default" in layout and not layout["hidden"]
        ]

    # A hidden list is not one to open on, until it is shown again.
    for kind in ("table", "gantt"):
        await put("", {"kind": kind, "definition": {"hidden": True}})
    calendar = await put("", {"kind": "calendar", "definition": {"hidden": True}})
    assert shown(calendar.json()) == [("board", True)]
    refused = await put("default", {"kind": "calendar"})
    assert refused.status_code == 400
    assert refused.json()["detail"] == "TOOL_LAYOUTS_KIND_NOT_ALLOWED"
    calendar = await put("", {"kind": "calendar", "definition": {"hidden": False}})
    assert shown(calendar.json()) == [("board", True), ("calendar", False)]
    opens = await put("default", {"kind": "calendar"})
    assert shown(opens.json()) == [("board", False), ("calendar", True)]

    # Hiding the one it opens on opens it on the first still shown; hiding the
    # last is refused, and putting one back as shipped shows it again, first.
    hidden = await put("", {"kind": "calendar", "definition": {"hidden": True}})
    assert shown(hidden.json()) == [("board", True)]
    last = await put("", {"kind": "board", "definition": {"hidden": True}})
    assert last.status_code == 400
    assert last.json()["detail"] == "TOOL_LAYOUTS_ONE_LIST_SHOWN"
    reset = await client.delete(f"{url}table", params=params, headers=a.headers)
    assert reset.status_code == 200, reset.text
    assert shown(reset.json()) == [("table", True), ("board", False)]

    taken: list[tuple[LockNamespace, Any]] = []

    async def recording_lock(conn, namespace, key=None, **kwargs):
        taken.append((namespace, key))
        return await advisory_lock(conn, namespace, key, **kwargs)

    monkeypatch.setattr(tool_layouts_service, "advisory_lock", recording_lock)
    saved = await put("", _BOARD)
    reset = await client.delete(f"{url}board", params=params, headers=a.headers)
    assert (saved.status_code, reset.status_code) == (200, 200)
    key = f"{a.guild.id}:project:{a.project.id}:{a.initiative.id}"
    assert taken == [(LockNamespace.TOOL_LAYOUTS, key)] * 2

    elsewhere = await create_project(session, a.initiative, a.user, name="Elsewhere")
    await route_session_to_guild(session, a.guild.id)
    foreign = (await task_types_service.list_types(session, elsewhere.id))[0]
    untyped = await put("", _TASK)
    stolen = await put("", _for(_TASK, foreign))
    typed_list = await put("", _for(_BOARD, foreign))
    assert untyped.status_code == 400
    assert stolen.status_code == 404
    assert stolen.json()["detail"] == "TASK_TYPE_NOT_FOUND"
    assert typed_list.status_code == 422

    for target in (
        # No instance, an instance of a shared tool, a tool with no layouts.
        {"tool": "project"},
        {"tool": "calendar", "tool_id": 1},
        {"tool": "wiki", "tool_id": 1},
    ):
        response = await client.get(url, params=target, headers=a.headers)
        assert response.status_code == 400, target
        assert response.json()["detail"] == "TOOL_LAYOUTS_TARGET_INVALID"


def _deep(depth: int) -> dict[str, Any]:
    """A branch ``depth`` parts deep under a card."""
    node: dict[str, Any] = _FIELD
    for _ in range(depth - 1):
        node = {"type": "stack", "children": [node]}
    return node


def _field(field: str) -> dict[str, Any]:
    return {"type": "field", "props": {"field": field}}


def _plugin_part(plugin: int) -> dict[str, Any]:
    return {"type": "plugin", "props": {"plugin": plugin, "part": "builds"}}


def _table(**definition: Any) -> dict[str, Any]:
    return {"kind": "table", "definition": definition}


_SORT = {"field": "due_date", "dir": "desc"}


def _preset(slug: str = "mine", **preset: Any) -> dict[str, Any]:
    return {"name": "Mine", "slug": slug, **preset}


def _task(*side: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "task", "definition": {"side": list(side)}}


#: Layouts refused, each with what it shows, its status and its code.
_REFUSED: list[tuple[str, dict[str, Any], int, str | None]] = [
    ("unknown part", _card({"type": "widget"}), 422, None),
    (
        "unknown field",
        _card({"type": "field", "props": {"field": "colour"}}),
        422,
        None,
    ),
    ("a property by name", _table(columns=["property:Size"]), 422, None),
    (
        "a plug-in field outside the key's characters",
        _table(columns=["plugin:3:CI"]),
        422,
        None,
    ),
    ("a task's part on a card", _card({"type": "comments"}), 422, None),
    ("a column the table cannot draw", _table(columns=["checklist"]), 422, None),
    ("a sort, which is a person's", _table(sort=[{"field": "dueDate"}]), 422, None),
    (
        "filters, which are a person's",
        _table(filters={"assignees": ["me"]}),
        422,
        None,
    ),
    ("two presets with one slug", _table(presets=[_preset(), _preset()]), 422, None),
    (
        "a preset's slug outside its characters",
        _table(presets=[_preset("Mine!")]),
        422,
        None,
    ),
    (
        "a preset naming someone by name",
        _table(presets=[_preset(filters={"assignees": ["bob"]})]),
        422,
        None,
    ),
    (
        "a preset past the limit of property and plug-in filters together",
        _table(
            presets=[
                _preset(
                    filters={
                        "properties": [{"property_id": 9}] * 3,
                        "plugins": [{"field": "plugin:3:ci"}] * 3,
                    }
                )
            ]
        ),
        422,
        None,
    ),
    (
        "a sort on a board's preset, which a board does not sort by",
        {"kind": "board", "definition": {"presets": [_preset(sort=[_SORT])]}},
        400,
        "TOOL_LAYOUTS_KIND_NOT_ALLOWED",
    ),
    (
        "a grouping by a field whose values do not group",
        _table(groupings=[{"field": "title"}]),
        400,
        "TOOL_LAYOUTS_KIND_NOT_ALLOWED",
    ),
    (
        "a date grouped without a bucket",
        _table(groupings=[{"field": "due_date"}]),
        400,
        "TOOL_LAYOUTS_KIND_NOT_ALLOWED",
    ),
    (
        "a bucket on something that is not a date",
        _table(groupings=[{"field": "priority", "bucket": "month"}]),
        400,
        "TOOL_LAYOUTS_KIND_NOT_ALLOWED",
    ),
    (
        "a grouping by a plug-in field",
        _table(groupings=[{"field": "plugin:3:ci"}]),
        422,
        None,
    ),
    (
        "a grouping offered twice",
        _table(groupings=[{"field": "task_status_id"}, {"field": "task_status_id"}]),
        422,
        None,
    ),
    (
        "starting on a grouping the list does not offer",
        _table(groupings=[{"field": "task_status_id"}], group_by="tag_ids"),
        422,
        None,
    ),
    (
        "starting on a date the shipped groupings do not offer",
        _table(group_by="due_date"),
        400,
        "TOOL_LAYOUTS_KIND_NOT_ALLOWED",
    ),
    (
        "a grouped calendar",
        {"kind": "calendar", "definition": {"group_by": "task_status_id"}},
        400,
        "TOOL_LAYOUTS_KIND_NOT_ALLOWED",
    ),
    (
        "a board in bands of the statuses its columns are",
        {"kind": "board", "definition": {"groupings": [{"field": "task_status_id"}]}},
        400,
        "TOOL_LAYOUTS_KIND_NOT_ALLOWED",
    ),
    (
        "a column limit on a table, which has no columns of statuses",
        _table(limits=[{"status_id": 1, "limit": 3}]),
        400,
        "TOOL_LAYOUTS_KIND_NOT_ALLOWED",
    ),
    (
        "a column that takes no tasks at all",
        {"kind": "board", "definition": {"limits": [{"status_id": 1, "limit": 0}]}},
        422,
        None,
    ),
    (
        "a date alone on a task",
        _task({"type": "field", "props": {"field": "startDate"}}),
        422,
        None,
    ),
    ("a card on a task", _task({"type": "card"}), 422, None),
    ("a kind no tool draws", {"kind": "wiki", "definition": {}}, 422, None),
    ("a plug-in field by name", _table(columns=["plugin:x:ci"]), 422, None),
    (
        "a plug-in part with no part",
        _card({"type": "plugin", "props": {"plugin": 3}}),
        422,
        None,
    ),
    (
        "too many of one plug-in's parts",
        _card(*[_plugin_part(3)] * (MAX_PLUGIN_PARTS + 1)),
        400,
        "TOOL_LAYOUTS_TOO_MANY_PLUGIN_PARTS",
    ),
    ("too many nodes", _card(*[_FIELD] * MAX_NODES), 400, "TOOL_LAYOUTS_TOO_LARGE"),
    ("too deep", _card(_deep(MAX_DEPTH)), 400, "TOOL_LAYOUTS_TOO_LARGE"),
]


async def test_a_layout_changes_alone_and_keeps_only_what_we_draw(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Each layout changes on its own, keeps its own date, and goes back to
    shipped. One is refused unless every part is one we draw; one read back
    saves again; a list offers the presets it keeps; and one at the limits is
    kept."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    url, params = a.g("/layouts/"), _project(a)
    first, second = (await _types(session, a))[:2]
    page = f"task:{first.id}"

    board = await client.put(url, params=params, json=_BOARD, headers=a.headers)
    assert board.status_code == 200, board.text
    assert (
        board.json() == (await client.get(url, params=params, headers=a.headers)).json()
    )
    board_at = _dates(board.json())["board"]
    assert {kind for kind, at in _dates(board.json()).items() if at} == {"board"}

    task = (
        await client.put(url, params=params, json=_for(_TASK, first), headers=a.headers)
    ).json()
    # Laying out one type's page leaves the board's date where it was, and
    # every other type's page as shipped.
    assert _dates(task)["board"] == board_at
    assert _dates(task)[f"task:{second.id}"] is None
    (task_layout,) = [layout for layout in task["layouts"] if _key(layout) == page]
    assert task_layout["definition"] == {
        "header": None,
        "side": None,
        **_TASK["definition"],
    }
    # Saved again as it is, the board has not changed.
    same = (await client.put(url, params=params, json=_BOARD, headers=a.headers)).json()
    assert _dates(same)["board"] == board_at

    table = (
        await client.put(url, params=params, json=_TABLE, headers=a.headers)
    ).json()
    assert _dates(table)["table"] is not None
    await route_session_to_guild(session, a.guild.id)
    stored = {
        (row.kind, row.task_type_id): row.definition
        for row in (await session.exec(select(ToolLayout))).all()
    }
    assert stored == {
        ("board", None): _BOARD["definition"],
        ("table", None): _TABLE["definition"],
        ("task", first.id): _TASK["definition"],
    }

    reset = await client.delete(f"{url}board", params=params, headers=a.headers)
    assert reset.status_code == 200, reset.text
    assert _dates(reset.json())["board"] is None
    assert _dates(reset.json())[page] == _dates(task)[page]

    # A task page goes back to shipped for its own type.
    reset = await client.delete(
        f"{url}task", params={**params, "task_type_id": first.id}, headers=a.headers
    )
    assert reset.status_code == 200, reset.text
    assert _dates(reset.json())[page] is None

    for case, payload, status, detail in _REFUSED:
        response = await client.put(url, params=params, json=payload, headers=a.headers)
        assert response.status_code == status, (case, response.text)
        if detail is not None:
            assert response.json()["detail"] == detail, case
        if detail == "TOOL_LAYOUTS_TOO_MANY_PLUGIN_PARTS":
            # The wording names the contract's limit.
            assert response.json()["params"] == {"max": str(MAX_PLUGIN_PARTS)}

    # The editor sends a layout back as it read it, nulls and all: a table's
    # ``limits``, a calendar's ``groupings``. Each is what it leaves out (#2911).
    for kind, definition in (
        (
            "table",
            {
                "groupings": [{"field": "date_group"}, {"field": "tag_ids"}],
                "group_by": "tag_ids",
            },
        ),
        ("board", {"limits": [{"status_id": 1, "limit": 3}]}),
        ("gantt", {"groupings": [{"field": "assignee_ids"}]}),
        ("calendar", {"hidden": True}),
    ):
        saved = await client.put(
            url,
            params=params,
            json={"kind": kind, "definition": definition},
            headers=a.headers,
        )
        assert saved.status_code == 200, (kind, saved.text)
        read = next(
            layout for layout in saved.json()["layouts"] if layout["kind"] == kind
        )["definition"]
        if "groupings" in definition:
            read["groupings"].reverse()
        again = await client.put(
            url,
            params=params,
            json={"kind": kind, "definition": read},
            headers=a.headers,
        )
        assert again.status_code == 200, (kind, again.text)
        layout = next(
            layout for layout in again.json()["layouts"] if layout["kind"] == kind
        )
        assert layout["definition"] == read, kind

    mine = _preset(filters={"assignees": ["me"]}, sort=[_SORT])
    unassigned = _preset(
        "unassigned",
        name="Unassigned",
        filters={"assignees": ["none"], "due": "overdue"},
    )
    for definition in ({"presets": [mine, unassigned]}, {"presets": []}):
        saved = await client.put(
            url,
            params=params,
            json={"kind": "table", "definition": definition},
            headers=a.headers,
        )
        assert saved.status_code == 200, saved.text
        [table] = [each for each in saved.json()["layouts"] if each["kind"] == "table"]
        presets = table["definition"]["presets"]
        # Kept as written, with what was left out filled in; none is none, not
        # the shipped ones.
        assert [(p["slug"], p["filters"]["assignees"], p["sort"]) for p in presets] == [
            (p["slug"], p["filters"]["assignees"], p.get("sort", []))
            for p in definition["presets"]
        ]

    # The card, a branch to the deepest part, and the rest beside it, among
    # them as many of each of two plug-ins' parts as one plug-in may place.
    parts = [_plugin_part(plugin) for plugin in (3, 4) for _ in range(MAX_PLUGIN_PARTS)]
    card = _card(
        _deep(MAX_DEPTH - 1),
        *parts,
        *[_FIELD] * (MAX_NODES - MAX_DEPTH - len(parts)),
    )
    response = await client.put(url, params=params, json=card, headers=a.headers)
    assert response.status_code == 200, response.text

    # A table grouped by any field that groups, a date by its bucket.
    grouped = _table(
        groupings=[
            {"field": "due_date", "bucket": "week"},
            {"field": "project_id"},
            {"field": "property:9"},
        ],
        group_by="due_date",
    )
    response = await client.put(url, params=params, json=grouped, headers=a.headers)
    assert response.status_code == 200, response.text


async def test_who_reads_and_who_configures_a_projects_and_a_shared_tools_layouts(
    client: AsyncClient, session: AsyncSession, acting_user, reading_as
):
    """A guild admin, and a manager with write, may configure a project's
    layouts; a member who cannot configure reads but changes nothing, and
    someone outside the initiative reads nothing. An initiative's layouts
    list each project the reader can open. A shared tool is laid out by the
    initiative's managers."""
    owner = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    url, params = owner.g("/layouts/"), _project(owner)
    saved = await client.put(url, params=params, json=_BOARD, headers=owner.headers)
    assert saved.status_code == 200, saved.text

    admin = await acting_user(guild_role=CommunityRole.admin, guild=owner.guild)
    manager = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="project_manager",
    )
    # Sharing still decides what a manager may change.
    await create_resource_grant(
        session, owner.project, user=manager.user, level=ResourceAccessLevel.write
    )
    for other in (admin, manager):
        response = await client.put(
            other.g("/layouts/"), params=params, json=_BOARD, headers=other.headers
        )
        assert response.status_code == 200, response.text
        assert response.json()["can_configure"] is True

    for level in (ResourceAccessLevel.write, ResourceAccessLevel.read):
        member = await acting_user(
            guild_role=CommunityRole.member,
            guild=owner.guild,
            initiative=owner.initiative,
            initiative_role="member",
        )
        await create_resource_grant(
            session, owner.project, user=member.user, level=level
        )
        listed = await client.get(url, params=params, headers=member.headers)
        changed = await client.put(
            url, params=params, json=_BOARD, headers=member.headers
        )
        opened = await client.put(
            f"{url}default",
            params=params,
            json={"kind": "board"},
            headers=member.headers,
        )
        reset = await client.delete(
            f"{url}board", params=params, headers=member.headers
        )
        assert listed.json()["can_configure"] is False, level
        assert [r.status_code for r in (changed, opened, reset)] == [403] * 3, level
        assert changed.json()["detail"] == "PROJECT_CONFIGURE_REQUIRED"
    reader = member

    outsider = await acting_user(guild_role=CommunityRole.member, guild=owner.guild)
    listed = await client.get(url, params=params, headers=outsider.headers)
    changed = await client.put(
        url, params=params, json=_BOARD, headers=outsider.headers
    )
    assert (listed.status_code, changed.status_code) == (404, 404)
    for user, seen in ((outsider.user, 0), (owner.user, 1)):
        rows = await reading_as(user.id, owner.guild.id)
        assert len((await rows.exec(select(ToolLayout.id))).all()) == seen

    closed = await create_project(session, owner.initiative, owner.user, name="Zeta")
    default_type = (await _types(session, owner))[0]
    typed = await client.put(
        url, params=params, json=_for(_TASK, default_type), headers=owner.headers
    )
    assert typed.status_code == 200
    initiative_url = owner.g("/layouts/initiative")
    initiative_params = {"initiative_id": owner.initiative.id}
    seen = (
        await client.get(
            initiative_url, params=initiative_params, headers=owner.headers
        )
    ).json()
    read = (
        await client.get(
            initiative_url, params=initiative_params, headers=reader.headers
        )
    ).json()
    assert [
        (each["tool_id"], [kind for kind, at in _dates(each).items() if at])
        for each in seen
    ] == [(owner.project.id, ["board", f"task:{default_type.id}"]), (closed.id, [])]
    assert all(each["can_configure"] for each in seen)
    # A member reads only what they were let into, and changes none of it.
    assert [(each["tool_id"], each["can_configure"]) for each in read] == [
        (owner.project.id, False)
    ]
    # Outside the initiative there is nothing to list.
    response = await client.get(
        initiative_url, params=initiative_params, headers=outsider.headers
    )
    assert response.status_code == 404

    calendar_params = {"tool": "calendar", "initiative_id": owner.initiative.id}
    calendar = {"kind": "calendar", "definition": {}}

    async def can_configure(actor: Any) -> bool:
        response = await client.get(url, params=calendar_params, headers=actor.headers)
        assert response.status_code == 200, response.text
        assert [layout["kind"] for layout in response.json()["layouts"]] == [
            "calendar",
            "calendar_event",
        ]
        return response.json()["can_configure"]

    assert (await can_configure(owner), await can_configure(reader)) == (True, False)
    refused = await client.put(
        url, params=calendar_params, json=calendar, headers=reader.headers
    )
    assert refused.json()["detail"] == "INITIATIVE_MANAGER_REQUIRED"
    saved = await client.put(
        url, params=calendar_params, json=calendar, headers=owner.headers
    )
    assert saved.status_code == 200, saved.text
    urgent = _preset("urgent", name="Urgent", filters={"priorities": ["urgent"]})
    with_preset = {"kind": "calendar", "definition": {"presets": [urgent]}}
    saved = await client.put(
        url, params=calendar_params, json=with_preset, headers=owner.headers
    )
    assert saved.status_code == 200, saved.text
    [kept] = saved.json()["layouts"][0]["definition"]["presets"]
    assert kept["filters"]["priorities"] == ["urgent"]
    # The calendar draws none of a project's other kinds.
    for wrong in (
        await client.put(
            url, params=calendar_params, json=_BOARD, headers=owner.headers
        ),
        await client.put(
            url, params=calendar_params, json=_TASK, headers=owner.headers
        ),
        # The calendar's presets hold its own filters, which name no one.
        await client.put(
            url,
            params=calendar_params,
            json={
                "kind": "calendar",
                "definition": {"presets": [_preset(filters={"assignees": ["me"]})]},
            },
            headers=owner.headers,
        ),
        await client.delete(
            f"{url}task", params=calendar_params, headers=owner.headers
        ),
    ):
        assert wrong.json()["detail"] == "TOOL_LAYOUTS_KIND_NOT_ALLOWED"

    def row(kind: str) -> ToolLayout:
        return ToolLayout(
            initiative_id=owner.initiative.id,
            tool="calendar",
            kind=kind,
            definition={"kind": "calendar"} if kind == "default" else {},
        )

    writer = await reading_as(owner.user.id, owner.guild.id)
    writer.add(row("default"))
    await writer.commit()
    # A kind of its own, so only the row's policy can refuse it.
    await client.delete(f"{url}calendar", params=calendar_params, headers=owner.headers)
    member_writer = await reading_as(reader.user.id, reader.guild.id)
    member_writer.add(row("calendar"))
    with pytest.raises(DBAPIError):
        await member_writer.commit()


def _detail(kind: str, *side: dict[str, Any]) -> dict[str, Any]:
    return {"kind": kind, "definition": {"side": list(side)}}


async def test_a_detail_draws_only_what_its_kind_has(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A detail draws only what its kind has. Purging a project takes its
    layouts. A shared tool lays out its detail: the calendar's events share
    one detail, and so does every notice in the initiative's posts."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    url = a.g("/layouts/")
    calendar = {"tool": "calendar", "initiative_id": a.initiative.id}

    for case, params, payload in (
        (
            "a task's part on an event",
            calendar,
            _detail("calendar_event", {"type": "status"}),
        ),
        (
            "a task's field on an event",
            calendar,
            _detail(
                "calendar_event",
                {"type": "section", "children": [_field("checklist")]},
            ),
        ),
        ("an event's part on a task", _project(a), _detail("task", {"type": "rsvp"})),
        (
            "an event's field on a task",
            _project(a),
            _detail("task", _field("location")),
        ),
        ("an event's detail on a project", _project(a), _detail("calendar_event")),
        # An event depends on its form instead: one page serves every event.
        (
            "a form on an event",
            calendar,
            _detail("calendar_event", {"type": "form", "props": {"form": 1}}),
        ),
    ):
        response = await client.put(url, params=params, json=payload, headers=a.headers)
        assert response.status_code == 400, (case, response.text)
        assert response.json()["detail"] == "TOOL_LAYOUTS_KIND_NOT_ALLOWED", case

    await client.put(url, params=_project(a), json=_BOARD, headers=a.headers)
    trashed = await client.delete(a.g(f"/projects/{a.project.id}"), headers=a.headers)
    assert trashed.status_code == 204, trashed.text
    purged = await client.delete(
        a.g(f"/trash/project/{a.project.id}/purge"), headers=a.headers
    )
    assert purged.status_code == 204, purged.text
    await route_session_to_guild(session, a.guild.id)
    assert (await session.exec(select(ToolLayout.id))).all() == []

    event = _detail(
        "calendar_event",
        {"type": "rsvp"},
        {
            "type": "section",
            "children": [{"type": "dates"}, _field("location"), _field("property:12")],
        },
        # A plug-in's part and field, as on a task.
        _plugin_part(3),
        _field("plugin:3:ci.state"),
    )
    notice = _detail(
        "post",
        {"type": "body"},
        {"type": "poll"},
        _field("tags"),
        _field("property:12"),
        _plugin_part(3),
        # A form each notice's readers fill in about it, required.
        {"type": "form", "props": {"form": 4, "required": True}},
    )
    for tool, payload in (("calendar", event), ("post", notice)):
        saved = await client.put(
            url,
            params={"tool": tool, "initiative_id": a.initiative.id},
            json=payload,
            headers=a.headers,
        )
        assert saved.status_code == 200, saved.text
        layout = {each["kind"]: each for each in saved.json()["layouts"]}[
            payload["kind"]
        ]
        assert [part["type"] for part in layout["definition"]["side"]] == [
            part["type"] for part in payload["definition"]["side"]
        ]
        assert layout["updated_at"] is not None


def test_a_copy_keeps_what_still_means_something_where_it_goes():
    """Statuses are the copy's own, and one it lacks is dropped; properties
    are the initiative's, so only a copy beside the project keeps them, in
    its presets' filters, its groupings and starting on one. A column's limit
    is the copy's own column's. A form part goes through its map, as an
    export carries it, or stays in the community."""
    filters = {
        "status_ids": [1, 2],
        "properties": [{"property_id": 9, "op": "eq", "value": "red"}],
    }
    sprint = {"field": "property:9", "hidden": ["s1"]}
    definition = {
        "presets": [_preset(filters=filters)],
        "groupings": [{"field": "task_status_id", "hidden": ["1", "2"]}, sprint],
        "group_by": "property:9",
        "limits": [{"status_id": 1, "limit": 3}, {"status_id": 2, "limit": 4}],
    }
    for same_initiative in (True, False):
        copied = tool_layouts_service.remapped_definition(
            definition,
            tool_layouts_service.Remap(
                statuses={1: 11}.get,
                properties=None if same_initiative else lambda _id: None,
            ),
        )
        [preset] = copied["presets"]
        assert preset["filters"]["status_ids"] == [11]
        assert preset["filters"]["properties"] == (
            filters["properties"] if same_initiative else []
        ), same_initiative
        assert copied["groupings"] == [
            {"field": "task_status_id", "hidden": ["11"]},
            *([sprint] if same_initiative else []),
        ], same_initiative
        assert copied.get("group_by") == ("property:9" if same_initiative else None), (
            same_initiative
        )
        assert copied["limits"] == [{"status_id": 11, "limit": 3}]

    part = {"type": "form", "props": {"form": 7, "required": True}}
    for community, forms, asked in (
        (True, None, 7),
        (False, None, None),
        (False, {7: 9}.get, 9),
        (True, {}.get, None),
    ):
        copied = tool_layouts_service.remapped_definition(
            {"main": [part]},
            tool_layouts_service.Remap(
                statuses=lambda _id: None, community=community, forms=forms
            ),
        )
        assert copied["main"] == (
            [{"type": "form", "props": {"form": asked, "required": True}}]
            if asked
            else []
        ), (community, asked)


# -- A tool plug-in's tables -----------------------------------------------


def _layouts(response: Any) -> dict[str, dict[str, Any]]:
    return {each["kind"]: each for each in response.json()["layouts"]}


async def test_a_tool_plugins_tables_are_laid_out_as_its_plugin_declares(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Its items' lists and page are the declared ones, drawn as shipped
    until they are changed; a change names the table's own fields and is held
    to the declaration, is read back as stored, and a reset draws it as
    shipped again. The tool's own rows are listed in the initiative, so their
    layouts are the initiative's: its members read them, and its managers
    change them; neither is reached outside it. A row purged takes the
    layouts of its items with it."""
    from app.db.plugin_tools import provisioned_tools
    from app.db.tool_rows import ToolRow
    from app.services.tenant.soft_delete import hard_purge_entities

    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    member = await acting_user(
        guild=admin.guild, initiative=admin.initiative, initiative_role="member"
    )
    seat = await acting_user(guild=admin.guild, guild_role=CommunityRole.superadmin)
    await install_tool_plugin(client, session, seat)
    tools, group, _ = await add_counter(session, admin.guild.id, admin.initiative.id)
    (tool,) = tools.installed
    (counter,) = tool.children
    counters = {"tool": counter.value, "tool_id": group}
    groups = {"tool": tool.kind, "initiative_id": admin.initiative.id}
    item = counters["tool"]
    page = {
        "kind": item,
        "definition": {
            "main": [{"type": "field", "props": {"field": "count"}}],
            "side": [{"type": "field", "props": {"field": "step", "required": False}}],
        },
    }

    path = admin.g("/layouts/")
    shipped = await client.get(path, params=counters, headers=admin.headers)
    saved = await client.put(path, params=counters, json=page, headers=admin.headers)
    # Sent back as read, with what it leaves out as null.
    hidden = await client.put(
        path,
        params=counters,
        json={
            "kind": "grid",
            "definition": {**_layouts(shipped)["grid"]["definition"], "hidden": True},
        },
        headers=admin.headers,
    )
    reset = await client.delete(
        admin.g(f"/layouts/{item}"), params=counters, headers=admin.headers
    )

    assert shipped.status_code == 200, shipped.text
    assert shipped.json()["can_configure"] is True
    assert list(_layouts(shipped)) == ["grid", "table", item]
    assert all(each["updated_at"] is None for each in shipped.json()["layouts"])
    assert saved.status_code == 200, saved.text
    assert _layouts(saved)[item]["definition"]["main"] == page["definition"]["main"]
    assert _layouts(saved)[item]["updated_at"] is not None
    # The grid hidden, the table is the one it opens on.
    assert hidden.status_code == 200, hidden.text
    assert _layouts(hidden)["grid"]["hidden"] is True
    assert _layouts(hidden)["table"]["is_default"] is True
    assert reset.status_code == 200, reset.text
    assert _layouts(reset)[item]["updated_at"] is None
    stored = (
        await session.exec(select(ToolLayout).where(ToolLayout.tool == item))
    ).all()
    assert sorted(row.kind for row in stored) == ["grid"]

    for change in (
        # A field it does not declare.
        {"kind": item, "definition": {"main": [_field("title")]}},
        # A plug-in's part.
        {
            "kind": item,
            "definition": {
                "main": [{"type": "plugin", "props": {"plugin": 3, "part": "x"}}]
            },
        },
        # A counter required.
        {
            "kind": item,
            "definition": {
                "main": [
                    {"type": "field", "props": {"field": "count", "required": True}}
                ]
            },
        },
        # A column it does not declare.
        {"kind": "table", "definition": {"columns": ["name", "nope"]}},
        # A card on a table.
        {"kind": "table", "definition": {"card": {"type": "card"}}},
        # A list it does not declare.
        {"kind": "board", "definition": {"card": {"type": "card"}}},
        # A look a number has not.
        {"kind": "grid", "definition": {"displays": {"min": "bar"}}},
    ):
        response = await client.put(
            path, params=counters, json=change, headers=admin.headers
        )
        assert response.status_code == 400, (change, response.text)
        assert response.json()["detail"] == "TOOL_LAYOUTS_KIND_NOT_ALLOWED"

    saved = await client.put(
        path,
        params=counters,
        json={"kind": "table", "definition": {"columns": ["name"]}},
        headers=admin.headers,
    )
    assert saved.status_code == 200, saved.text

    change = {"kind": "table", "definition": {"columns": ["name", "description"]}}
    read = await client.get(
        member.g("/layouts/"), params=groups, headers=member.headers
    )
    refused = await client.put(
        member.g("/layouts/"), params=groups, json=change, headers=member.headers
    )
    saved = await client.put(path, params=groups, json=change, headers=admin.headers)
    assert read.status_code == 200, read.text
    assert read.json()["can_configure"] is False
    assert list(_layouts(read)) == ["grid", "table", groups["tool"]]
    assert refused.status_code == 403
    assert saved.status_code == 200, saved.text
    assert _layouts(saved)["table"]["definition"]["columns"] == ["name", "description"]

    outsider = await acting_user(guild=admin.guild, initiative=True)
    for target in (counters, groups):
        read = await client.get(
            outsider.g("/layouts/"), params=target, headers=outsider.headers
        )
        written = await client.put(
            outsider.g("/layouts/"),
            params=target,
            json=change,
            headers=outsider.headers,
        )
        assert read.status_code in (403, 404), read.text
        assert written.status_code in (403, 404), written.text

    tools = await provisioned_tools(admin.guild.id)
    (tool,) = tools.installed
    await route_session_to_guild(session, admin.guild.id)
    await hard_purge_entities(
        session, [ToolRow(tool.table, {"id": counters["tool_id"]})], tools=tools
    )
    await session.commit()

    left = await session.exec(
        select(ToolLayout).where(ToolLayout.tool == counters["tool"])
    )
    assert left.all() == []
