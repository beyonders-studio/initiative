"""Widgets saved on a document or a spreadsheet: ``GET /widget-data/{ref}``.

Read from what the item saves and nothing the request says, as each reader,
narrowed to the item's initiative.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.core.file_types import FileType
from app.core.messages import DashboardMessages, QueryMessages
from app.models.platform.guild import CommunityRole
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.services.tenant.view_as_test import COUNT_TASKS, dashboard_body, dashboards_on
from app.testing import (
    create_file,
    create_initiative,
    create_project,
    create_resource_grant,
    create_task,
)


def _node(widget: dict) -> dict:
    return {"type": "widget", "version": 1, "widget": widget, "text": "Tasks"}


def _document(*nodes: dict) -> dict:
    return {
        "root": {
            "type": "root",
            "children": [{"type": "paragraph", "children": list(nodes)}],
        }
    }


async def _widget_data(client, actor, reference: str):
    return await client.get(actor.g(f"/widget-data/{reference}"), headers=actor.headers)


async def test_a_documents_widgets_read_as_each_reader_in_its_initiative(
    client, session, acting_user
):
    author = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    elsewhere = await create_initiative(session, author.guild, author.user)
    shared = await create_project(session, author.initiative, author.user)
    await create_resource_grant(
        session, shared, level=ResourceAccessLevel.read, all_initiative_members=True
    )
    private = await create_project(session, author.initiative, author.user)
    other = await create_project(session, elsewhere, author.user)
    for project, count in ((shared, 2), (private, 1), (other, 4)):
        for index in range(count):
            await create_task(session, project, title=f"Task {index}")
    stat = {"type": "stat", "binding": {"source": "query", "sql": COUNT_TASKS}}
    document = await create_file(
        session,
        author.initiative,
        author.user,
        content=_document(
            _node({**stat, "id": "a"}),
            _node({"id": "b", "type": "no-such-widget", "binding": stat["binding"]}),
            _node({**stat, "id": "a"}),
        ),
    )
    await create_resource_grant(
        session, document, level=ResourceAccessLevel.read, all_initiative_members=True
    )
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=author.guild,
        initiative=author.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=author.guild)

    mine = await _widget_data(client, author, f"file:{document.id}")
    theirs = await _widget_data(client, reader, f"file:{document.id}")
    refused = await _widget_data(client, outsider, f"file:{document.id}")

    assert mine.status_code == 200, mine.text
    assert mine.json()["initiative_id"] == author.initiative.id
    assert mine.json()["widgets"]["a"]["result"]["rows"] == [[3]]
    assert mine.json()["widgets"]["b"]["error"] == DashboardMessages.WIDGET_TYPE_UNKNOWN
    assert theirs.json()["widgets"]["a"]["result"]["rows"] == [[2]]
    assert refused.status_code in (403, 404)


async def test_a_spreadsheets_widgets_are_read_from_its_sheets(
    client, session, acting_user
):
    author = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    project = await create_project(session, author.initiative, author.user)
    await create_task(session, project, title="Only")
    workbook = await create_file(
        session,
        author.initiative,
        author.user,
        file_type=FileType.sheet,
        content={
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                {
                    "id": "s1",
                    "name": "Sheet1",
                    "cells": {},
                    "widgets": {
                        "tally": {
                            "cell": "0:2",
                            "rows": 6,
                            "cols": 4,
                            "widget": {
                                "type": "stat",
                                "binding": {"source": "query", "sql": COUNT_TASKS},
                            },
                        }
                    },
                }
            ],
        },
    )

    response = await _widget_data(client, author, f"file:{workbook.id}")

    assert response.status_code == 200, response.text
    assert response.json()["widgets"]["tally"]["result"]["rows"] == [[1]]


async def test_a_copied_workbooks_widget_reads_the_copy(client, session, acting_user):
    author = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    workbook = await create_file(
        session, author.initiative, author.user, file_type=FileType.sheet
    )

    def reads(file_id: int) -> str:
        return f"SELECT count(*) AS n FROM sheet({file_id}, 'A1:B4') AS s"

    workbook.content = {
        "schema_version": 3,
        "kind": "spreadsheet",
        "sheets": [
            {
                "id": "s1",
                "name": "Sheet1",
                "cells": {"0:0": "Region"},
                "widgets": {
                    "tally": {
                        "cell": "0:3",
                        "rows": 4,
                        "cols": 4,
                        "widget": {
                            "type": "stat",
                            "binding": {
                                "source": "query",
                                "sql": reads(workbook.id),
                                "spec": {"sheet": {"file": workbook.id}},
                            },
                        },
                    }
                },
            }
        ],
    }
    session.add(workbook)
    await session.commit()

    response = await client.post(
        author.g(f"/files/{workbook.id}/duplicate"),
        headers=author.headers,
        json={"name": "Copy"},
    )

    assert response.status_code == 201, response.text
    copy = response.json()
    binding = copy["content"]["sheets"][0]["widgets"]["tally"]["widget"]["binding"]
    assert binding["sql"] == reads(copy["id"])
    assert binding["spec"]["sheet"]["file"] == copy["id"]


async def test_a_summary_reads_its_thing_as_each_reader(client, session, acting_user):
    author = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    project = await create_project(session, author.initiative, author.user)
    task = await create_task(
        session,
        project,
        title="Oil the gate",
        description=f"Ask @[old name]({author.user.id}) about #task[Hinges](1)",
        checklist=[
            {
                "id": "a",
                "text": f"Buy oil with @[old name]({author.user.id})",
                "done": True,
            }
        ],
    )
    summary = {
        "type": "summary",
        "binding": {"source": "item", "ref": f"task:{task.id}"},
    }
    document = await create_file(
        session,
        author.initiative,
        author.user,
        content=_document(_node({**summary, "id": "s"})),
    )
    await create_resource_grant(
        session, document, level=ResourceAccessLevel.read, all_initiative_members=True
    )
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=author.guild,
        initiative=author.initiative,
        initiative_role="member",
    )

    mine = (await _widget_data(client, author, f"file:{document.id}")).json()
    theirs = (await _widget_data(client, reader, f"file:{document.id}")).json()

    read = mine["widgets"]["s"]["summary"]
    assert read["thing"] == {
        "community_id": author.guild.id,
        "kind": "task",
        "id": task.id,
        "anchor": None,
    }
    assert read["name"] == "Oil the gate"
    assert [field["key"] for field in read["fields"]][:2] == ["status", "priority"]
    [check] = read["checklist"]
    assert check["done"] and check["text"].startswith("Buy oil with @")
    assert "@[" not in check["text"]
    assert read["text"]["markdown"].endswith(" about Hinges")
    assert "@[" not in read["text"]["markdown"]
    assert theirs["widgets"]["s"]["summary"] is None
    assert theirs["widgets"]["s"]["refused"] == f"task:{task.id}"


async def test_a_summary_shows_one_section_of_a_page(client, session, acting_user):
    author = await acting_user(guild_role=CommunityRole.admin, initiative=True)

    def block(kind: str, text: str, **extra) -> dict:
        return {"type": kind, **extra, "children": [{"type": "text", "text": text}]}

    document = await create_file(
        session,
        author.initiative,
        author.user,
        content={
            "root": {
                "type": "root",
                "children": [
                    block("heading", "Plan", tag="h2"),
                    block("paragraph", "one"),
                    block("heading", "Steps", tag="h3"),
                    block("paragraph", "two"),
                    block("heading", "Plan", tag="h2"),
                    block("paragraph", "three"),
                    block("heading", "Done", tag="h1"),
                    block("paragraph", "four"),
                ],
            }
        },
    )

    async def summary(**section) -> dict:
        response = await client.get(
            author.g(f"/widget-summary/file:{document.id}"),
            params=section,
            headers=author.headers,
        )
        assert response.status_code == 200, response.text
        return response.json()["summary"]

    def words(read: dict) -> list[str]:
        return [
            b["children"][0]["text"] for b in read["text"]["doc"]["root"]["children"]
        ]

    first, second, gone = (
        await summary(heading="Plan"),
        await summary(heading="Plan", occurrence=2),
        await summary(heading="Later"),
    )
    assert first["sections"] == ["Plan", "Steps", "Plan", "Done"]
    assert words(first) == ["Plan", "one", "Steps", "two"]
    assert words(second) == ["Plan", "three"]
    assert second["thing"]["anchor"] == "plan"
    assert gone["section_missing"] is True
    assert gone["text"] is None


async def test_a_spreadsheet_its_reader_cannot_open_is_asked_for(
    client, session, acting_user
):
    author = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    workbook = await create_file(
        session, author.initiative, author.user, file_type=FileType.sheet
    )
    stat = {
        "type": "stat",
        "binding": {
            "source": "query",
            "sql": f"SELECT count(*) AS n FROM sheet({workbook.id}) AS s",
        },
    }
    document = await create_file(
        session,
        author.initiative,
        author.user,
        content=_document(_node({**stat, "id": "a"})),
    )
    await create_resource_grant(
        session, document, level=ResourceAccessLevel.read, all_initiative_members=True
    )
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=author.guild,
        initiative=author.initiative,
        initiative_role="member",
    )

    theirs = (await _widget_data(client, reader, f"file:{document.id}")).json()

    assert theirs["widgets"]["a"]["error"] == QueryMessages.SHEET_NOT_FOUND
    assert theirs["widgets"]["a"]["refused"] == f"file:{workbook.id}"


async def test_a_dashboards_controls_narrow_and_compare_what_follows_them(
    client, session, acting_user
):
    """A widget that names the Date range and a Filter answers for the
    reader's picks, and again for the comparison; one that names neither says
    which controls it does not follow."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await dashboards_on(session, admin.initiative)
    picked = await create_project(session, admin.initiative, admin.user)
    other = await create_project(session, admin.initiative, admin.user)
    now = datetime.now(UTC)
    await create_task(session, picked, created_at=now)
    await create_task(session, picked, created_at=now - timedelta(days=45))
    await create_task(session, other, created_at=now)
    following = (
        "SELECT count(*) AS n FROM tasks t "
        "WHERE in_date_range(t.created_at) AND in_filter(t.project_id)"
    )
    # One task over the comparison's days, so this divides by zero there.
    failing = (
        "SELECT 1 / (count(*) - 1) AS n FROM tasks t WHERE in_date_range(t.created_at)"
    )
    definition = dashboard_body(following, COUNT_TASKS, failing) | {
        "controls": [
            {
                "type": "date_range",
                "options": {"range": "last-30-days", "compare": "previous-period"},
            },
            {"type": "filter", "options": {"field": "tasks.project_id"}},
        ]
    }
    created = await client.post(
        admin.g("/dashboards/"),
        json={
            "name": "Picks",
            "initiative_id": admin.initiative.id,
            "definition": definition,
        },
        headers=admin.headers,
    )
    assert created.status_code == 201, created.text

    answered = await client.get(
        admin.g(f"/dashboards/{created.json()['id']}/data"),
        params={"filter": f"project:{picked.id}"},
        headers=admin.headers,
    )

    assert answered.status_code == 200, answered.text
    body = answered.json()
    narrowed, everything = body["widgets"]["w1"], body["widgets"]["w2"]
    assert narrowed["result"]["rows"] == [[1]]
    assert narrowed["compare"]["rows"] == [[1]]
    assert narrowed["ignores"] == []
    assert everything["result"]["rows"] == [[3]]
    assert everything["compare"] is None
    assert everything["ignores"] == ["c1", "c2"]
    assert body["widgets"]["w3"]["error"] == QueryMessages.EXECUTION_FAILED
    assert body["controls"]["range"] == "last-30-days"
    assert body["controls"]["filters"] == {"project": [picked.id]}
