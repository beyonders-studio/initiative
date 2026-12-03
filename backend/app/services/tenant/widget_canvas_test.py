"""Widgets saved on a document or a spreadsheet: ``GET /widget-data/{ref}``.

Read from what the item saves and nothing the request says, as each reader,
narrowed to the item's initiative.
"""

from __future__ import annotations

from app.core.file_types import FileType
from app.core.messages import DashboardMessages
from app.models.platform.guild import CommunityRole
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.services.tenant.view_as_test import COUNT_TASKS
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
