"""The query endpoint: who may ask, and what they get back.

A query surface is only as safe as its answer to "does this return more than
the asker could already reach", and the way to know is to ask two people with
different standing the same question.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.file_types import FileType
from app.core.messages import QueryMessages
from app.core.relationships import RelationshipType
from app.core.search import SearchEntityType
from app.db.session import routed_context, routed_tools
from app.models.platform.guild import CommunityRole
from app.services import editor_engine
from app.services.fields.spec import FieldType
from app.services.marketplace import builtin
from app.services.tenant import relationships as relationships_service
from app.services.tenant.dashboard_definition import WIDGET_SPECS
from app.testing import (
    create_file,
    create_initiative_member,
    create_project,
    create_relationship,
    create_task,
)


async def test_statements_are_described_built_run_and_refused(
    client, session, acting_user
):
    """Rows come back positionally. A statement the surface refuses says which
    word, a write before it reaches the database. Describing names columns and
    types the way the field registry reads them (``priority`` is a database
    enum and ``project_id`` holds an integer that means a project), keeps a
    calendar date's kind as running does, and runs nothing: a statement that
    would fail while running still describes. A built query answers with its
    SQL and its shape, brackets what it was told to, and keeps a date a
    distance. A member with no name set in the guild still gets a column of
    their own. A trashed task is not in the answer — what a board counts should
    be the same figure for everybody reading it — though the trash is still
    reachable where it is managed."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)

    async def post(route: str, payload: dict):
        return await client.post(a.g(route), json=payload, headers=a.headers)

    response = await post(
        "/query", {"sql": "SELECT 1 AS a, 2 AS b FROM projects LIMIT 1"}
    )
    assert response.status_code == 200
    assert response.json()["columns"] == [
        {"name": "a", "type": "number", "grain": None, "date_only": False},
        {"name": "b", "type": "number", "grain": None, "date_only": False},
    ]
    assert response.json()["truncated"] is False

    for route, payload, detail in (
        ("/query", {"sql": "SELECT id FROM users"}, QueryMessages.UNKNOWN_RELATION),
        ("/query", {"sql": "DELETE FROM tasks"}, QueryMessages.READ_ONLY),
        ("/query", {"sql": "SELECT nope FROM tasks"}, QueryMessages.UNKNOWN_FIELD),
        ("/query", {"sql": "SELECT * FROM tasks"}, QueryMessages.STAR_NOT_ALLOWED),
        (
            "/query/describe",
            {"sql": "SELECT id FROM users"},
            QueryMessages.UNKNOWN_RELATION,
        ),
        (
            "/query/build",
            {"dataset": "pg_shadow", "columns": [{"field": "usename"}]},
            QueryMessages.UNKNOWN_RELATION,
        ),
        (
            "/query",
            {"sql": "SELECT count(*) AS me FROM projects"},
            QueryMessages.RESERVED_NAME,
        ),
    ):
        response = await post(route, payload)
        assert response.status_code == 400, (route, payload)
        assert response.json()["code"] == detail, (route, payload)

    async def describe(sql: str) -> list[tuple[str, str]]:
        response = await post("/query/describe", {"sql": sql})
        assert response.status_code == 200
        columns = response.json()["columns"]
        assert {(c["grain"], c["date_only"]) for c in columns} == {(None, False)}
        return [(c["name"], c["type"]) for c in columns]

    assert await describe("SELECT name, created_at, archived_at, id FROM projects") == [
        ("name", "text"),
        ("created_at", "date"),
        ("archived_at", "date"),
        ("id", "number"),
    ]
    assert await describe("SELECT priority, project_id, title FROM tasks") == [
        ("priority", "enum"),
        ("project_id", "reference"),
        ("title", "text"),
    ]

    sql = (
        "SELECT date '2026-08-03' AS day,"
        " timestamp '2026-08-03 00:00:00' AS local_at,"
        " timestamptz '2026-08-03T00:00:00Z' AS at FROM projects LIMIT 1"
    )
    for route in ("/query/describe", "/query"):
        response = await post(route, {"sql": sql})
        assert response.status_code == 200, response.text
        assert [column["date_only"] for column in response.json()["columns"]] == [
            True,
            False,
            False,
        ]
        if route == "/query":
            assert response.json()["rows"] == [
                [1785715200000, 1785715200000, 1785715200000]
            ]

    failing = {"sql": "SELECT count(*) / 0 AS n FROM projects"}
    described = await post("/query/describe", failing)
    ran = await post("/query", failing)
    assert described.status_code == 200
    assert described.json()["columns"] == [
        {"name": "n", "type": "number", "grain": None, "date_only": False}
    ]
    # It parsed and resolved; the database had the last word on it. That is
    # still something the reader can correct, so it comes back as one.
    assert ran.status_code == 400
    assert ran.json()["code"] == QueryMessages.EXECUTION_FAILED

    response = await post(
        "/query/build",
        {
            "dataset": "tasks",
            "columns": [
                {"field": "priority"},
                {"field": "*", "aggregate": "count", "alias": "tasks"},
            ],
            "group_by": ["priority"],
            "having": [{"field": "tasks", "op": "gt", "value": 1}],
            "order_by": {"field": "tasks", "descending": True},
            "limit": 10,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["sql"] == (
        "SELECT priority, count(*) AS tasks FROM tasks"
        " GROUP BY 1 HAVING count(*) > 1 ORDER BY 2 DESC NULLS LAST LIMIT 10"
    )
    assert body["columns"] == [
        {"name": "priority", "type": "enum", "grain": None, "date_only": False},
        {"name": "tasks", "type": "number", "grain": None, "date_only": False},
    ]
    assert body["relations"] == ["tasks"]
    # The names its sort and its group condition named the columns by.
    assert body["names"] == ["priority", "tasks"]

    # A tile asking about the next 30 days has to still be asking that next
    # month, so the offset is what the statement carries.
    response = await post(
        "/query/build",
        {
            "dataset": "tasks",
            "columns": [{"field": "*", "aggregate": "count", "alias": "n"}],
            "where": [{"field": "due_date", "op": "lte", "value": {"relative": 30}}],
        },
    )
    assert response.status_code == 200, response.json()
    assert "interval" in response.json()["sql"].lower()
    assert "now()" in response.json()["sql"].lower()

    response = await post("/query", {"sql": "SELECT display_name FROM members"})
    assert response.status_code == 200
    names = [row[0] for row in response.json()["rows"]]
    assert names and all(name for name in names)

    await create_task(session, a.project, title="kept")
    binned = await create_task(session, a.project, title="binned")
    counted = await post("/query", {"sql": "SELECT count(*) AS n FROM tasks"})
    assert counted.json()["rows"] == [[2]]
    binned.deleted_at = datetime.now(UTC)
    session.add(binned)
    await session.commit()
    counted = await post("/query", {"sql": "SELECT count(*) AS n FROM tasks"})
    assert counted.json()["rows"] == [[1]], "a trashed task is still being counted"
    listed = await post("/query", {"sql": "SELECT title FROM tasks"})
    assert listed.json()["rows"] == [["kept"]]
    found = await client.get(
        a.g(f"/tasks/{binned.id}"),
        params={"include_deleted": "true"},
        headers=a.headers,
    )
    assert found.status_code == 200, found.text

    # "High or urgent, and mine" is one description and two words. What comes
    # back has to be a statement this surface runs, brackets and all.
    await create_task(session, a.project, priority="high")
    await create_task(session, a.project, priority="low")
    built = await post(
        "/query/build",
        {
            "dataset": "tasks",
            "columns": [{"field": "*", "aggregate": "count", "alias": "n"}],
            "where": [
                {
                    "logic": "or",
                    "conditions": [
                        {"field": "priority", "op": "eq", "value": "high"},
                        {"field": "priority", "op": "eq", "value": "urgent"},
                    ],
                },
                {"field": "archived_at", "op": "is_null", "value": True},
            ],
            "initiative_id": a.initiative.id,
        },
    )
    assert built.status_code == 200, built.json()
    assert "OR" in built.json()["sql"]
    ran = await post(
        "/query", {"sql": built.json()["sql"], "initiative_id": a.initiative.id}
    )
    assert ran.status_code == 200, ran.json()
    assert ran.json()["rows"] == [[1]]


async def test_a_query_returns_what_its_asker_reaches_and_no_more(
    client, session, acting_user
):
    """The same statement answers differently, because the policies read who
    is asking. A non-member cannot reach the guild's queries at all, and the
    members a query names are this guild's. A statement names datasets, not a
    scope, so a surface that belongs to one initiative says so — and naming
    one narrows an answer (following the path the policies do, through a
    task's project), it never authorizes one."""
    author = await acting_user(guild_role=CommunityRole.member, initiative=True)
    mine = await create_project(session, author.initiative, author.user)
    await create_task(session, mine)
    stranger = await acting_user(guild_role=CommunityRole.member, guild=author.guild)
    outsider = await acting_user(guild_role=CommunityRole.member)

    projects = {"sql": "SELECT count(*) AS n FROM projects"}
    answered = await client.post(
        author.g("/query"), json=projects, headers=author.headers
    )
    theirs = await client.post(
        stranger.g("/query"), json=projects, headers=stranger.headers
    )
    assert answered.status_code == 200
    assert theirs.status_code == 200
    assert answered.json()["rows"] == [[1]]
    assert theirs.json()["rows"] == [[0]]

    response = await client.post(
        author.g("/query"), json=projects, headers=outsider.headers
    )
    assert response.status_code == 403
    response = await client.post(
        author.g("/query"),
        json={"sql": "SELECT id FROM members"},
        headers=author.headers,
    )
    assert response.status_code == 200
    found = {row[0] for row in response.json()["rows"]}
    assert author.user.id in found
    assert outsider.user.id not in found

    elsewhere = await acting_user(
        guild_role=CommunityRole.member, guild=author.guild, initiative=True
    )
    await create_project(session, elsewhere.initiative, elsewhere.user)
    response = await client.post(
        author.g("/query"),
        json={**projects, "initiative_id": elsewhere.initiative.id},
        headers=author.headers,
    )
    assert response.status_code == 200
    assert response.json()["rows"] == [[0]]

    # A second initiative with the same reader in it and a project of theirs
    # in it, so what the narrowing removes is something they can otherwise see.
    other = await acting_user(
        guild_role=CommunityRole.member, guild=author.guild, initiative=True
    )
    await create_initiative_member(session, other.initiative, author.user)
    await create_task(
        session, await create_project(session, other.initiative, author.user)
    )
    for sql in (
        "SELECT count(*) AS n FROM projects",
        "SELECT count(*) AS n FROM tasks",
    ):
        both = await client.post(
            author.g("/query"), json={"sql": sql}, headers=author.headers
        )
        assert both.status_code == 200
        assert both.json()["rows"] == [[2]], sql
        one = await client.post(
            author.g("/query"),
            json={"sql": sql, "initiative_id": author.initiative.id},
            headers=author.headers,
        )
        assert one.status_code == 200
        assert one.json()["rows"] == [[1]], sql


async def test_a_statement_asks_about_people_and_the_reader(
    client, session, acting_user
):
    """Work can be counted by the guild's own view of the person doing it. A
    dashboard is placed once and read by everybody in the initiative, so a
    tile about *you* cannot hold anybody's id: ``me`` makes the same stored SQL
    answer from whoever opened it, joined or through a relation. A file is read
    through the version it shows."""
    author = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    # Both reach every row here, so the only thing that can separate the two
    # answers is who is asking.
    reader = await acting_user(
        guild_role=CommunityRole.admin,
        guild=author.guild,
        initiative=author.initiative,
        initiative_role="member",
    )
    scoped = {"initiative_id": author.initiative.id}
    project = await create_project(session, author.initiative, author.user)
    await create_task(session, project, assignees=[author.user])
    await create_task(session, project, assignees=[author.user])
    await create_task(session, project)

    response = await client.post(
        author.g("/query"),
        json={
            "sql": (
                "SELECT m.display_name AS person, count(*) AS tasks "
                "FROM tasks t JOIN task_assignees a ON a.task_id = t.id "
                "JOIN members m ON m.id = a.user_id "
                "GROUP BY m.display_name"
            ),
            **scoped,
        },
        headers=author.headers,
    )
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["columns"] == [
        {"name": "person", "type": "text", "grain": None, "date_only": False},
        {"name": "tasks", "type": "number", "grain": None, "date_only": False},
    ]
    # The unassigned task is not somebody's work, so it is not a row here.
    assert body["rows"] == [[body["rows"][0][0], 2]]

    await create_task(session, project, assignees=[reader.user])
    for sql in (
        (
            "SELECT count(*) AS mine FROM tasks "
            "JOIN task_assignees a ON a.task_id = tasks.id "
            "WHERE a.user_id = me"
        ),
        "SELECT count(*) AS mine FROM tasks WHERE assignee.id = me",
    ):
        answers = {}
        for actor in (author, reader):
            response = await client.post(
                actor.g("/query"), json={"sql": sql, **scoped}, headers=actor.headers
            )
            assert response.status_code == 200, response.json()
            answers[actor.user.id] = response.json()["rows"][0][0]
        assert answers == {author.user.id: 2, reader.user.id: 1}, sql

    await create_file(
        session,
        author.initiative,
        author.user,
        file_url="/uploads/1/brief.pdf",
        file_size=2048,
    )
    response = await client.post(
        author.g("/query"),
        json={
            "sql": (
                "SELECT current_version.file_content_type AS type,"
                " current_version.file_size AS size FROM files"
            ),
            **scoped,
        },
        headers=author.headers,
    )
    assert response.status_code == 200, response.json()
    assert response.json()["rows"] == [["application/pdf", 2048]]


async def test_a_subtask_reads_its_parent_through_its_link(
    client, acting_user, session
):
    """A link names each end by kind and id, so a statement joins both: what
    a timeline groups its bars by. A link somebody took back is no link."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    parent = await create_task(session, a.project, title="parent")
    for title in ("child", "unlinked"):
        child = await create_task(session, a.project, title=title)
        edge = await create_relationship(
            session,
            a.guild,
            source=(SearchEntityType.task, child.id),
            target=(SearchEntityType.task, parent.id),
            relationship_type=RelationshipType.part_of,
        )
    await relationships_service.remove(session, edge, removed_by=a.user.id)
    await session.commit()

    response = await client.post(
        a.g("/query"),
        json={
            "sql": (
                "SELECT t.title, p.title AS parent FROM tasks t"
                " LEFT JOIN relationships r ON r.source_id = t.id"
                " AND r.source_type = 'task' AND r.relationship_type = 'part_of'"
                " LEFT JOIN tasks p ON p.id = r.target_id AND r.target_type = 'task'"
                " ORDER BY t.title"
            )
        },
        headers=a.headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["rows"] == [
        ["child", "parent"],
        ["parent", None],
        ["unlinked", None],
    ]


def _widgets():
    """The statements the built-in dashboards ship with."""
    for path in sorted(Path(builtin.CATALOG_DIR).glob("*.json")):
        listing = json.loads(path.read_text())
        if listing.get("kind") != "dashboard":
            continue
        for widget in listing["definition"]["widgets"]:
            sql = widget.get("binding", {}).get("sql")
            if sql:
                yield listing["public_id"], widget, sql


def _unfilled(columns: list[FieldType], shape) -> list[str]:
    """The required slots no column can fill — the inference the client runs,
    asked of the shipped statements before anybody installs one."""
    taken: set[int] = set()
    missing = []
    for slot in shape:
        found = next(
            (
                index
                for index, column in enumerate(columns)
                if index not in taken and column in slot.types
            ),
            None,
        )
        if found is None:
            if slot.required:
                missing.append(slot.name)
        else:
            taken.add(found)
    return missing


async def test_every_shipped_dashboard_draws_its_shape_from_live_work(
    client, acting_user, session, reading_as
):
    """A widget declares the columns it draws; a statement returns some.
    Nothing checks that they agree at save time, because a shape is decided by
    what the database says a column holds — so it is checked here, against the
    real describe path, for every dashboard the build ships.

    Then what the statements leave out, checked as invariance rather than
    wording: run each statement, add work that should not count — a task in the
    trash, an archived task, a task in a template project — and run it again.
    Every answer has to be the same one. Run through the service rather than
    the endpoint: the same executor, under the context the request would have
    established, is what decides the rows, and a few dozen statements asked
    twice is too many requests to make one point."""
    from app.services import query as query_service

    actor = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    statements = list(_widgets())
    assert statements, "no shipped dashboard widgets were checked"

    for public_id, widget, sql in statements:
        response = await client.post(
            actor.g("/query/describe"), json={"sql": sql}, headers=actor.headers
        )
        where = f"{public_id}/{widget['id']}"
        assert response.status_code == 200, f"{where}: {response.json()}"
        columns = [FieldType(column["type"]) for column in response.json()["columns"]]
        shape = WIDGET_SPECS[widget["type"]].shape
        unfilled = _unfilled(columns, shape)
        assert not unfilled, f"{where} cannot fill {unfilled} from {columns}"

    live = await create_project(session, actor.initiative, actor.user)
    await create_task(session, live, title="live work")
    # What the request that runs a dashboard's tiles established: this reader's
    # own routing and standing, taken off the session the seam routed rather
    # than restated here.
    reader = await reading_as(actor.user.id, actor.guild.id)
    context = routed_context(reader)

    async def answers() -> dict[str, Any]:
        out = {}
        for public_id, widget, sql in statements:
            where = f"{public_id}/{widget['id']}"
            try:
                result = await query_service.execute(
                    query_service.resolve(sql, tools=routed_tools(reader)),
                    context=context,
                )
            except query_service.QueryError as refused:
                raise AssertionError(f"{where}: {refused}") from refused
            out[where] = [list(row) for row in result.rows]
        return out

    before = await answers()

    # Three kinds of row that must not reach a dashboard. The trash is the
    # database's rule; the other two are the statements' own.
    binned = await create_task(session, live, title="binned")
    binned.deleted_at = datetime.now(UTC)
    archived = await create_task(session, live, title="archived")
    archived.archived_at = datetime.now(UTC)
    template = await create_project(
        session, actor.initiative, actor.user, is_template=True
    )
    await create_task(session, template, title="in a template")
    session.add_all([binned, archived])
    await session.commit()

    after = await answers()

    differing = {
        where: (before[where], rows)
        for where, rows in after.items()
        if before[where] != rows
    }
    assert not differing, f"these statements counted work that is not live: {differing}"


WORKBOOK = {
    "schema_version": 3,
    "kind": "spreadsheet",
    "sheets": [
        {
            "id": "s1",
            "name": "Q3 Actuals",
            "dimensions": {"rows": 4, "cols": 3},
            "cells": {
                "0:0": "Region",
                "0:1": "Amount",
                "0:2": "Due",
                "1:0": "North",
                "1:1": 10,
                "1:2": "2026-01-05",
                "2:0": "South",
                "2:1": "=B2*2",
                "2:2": "2026-02-05",
                "3:0": "North",
                "3:1": 5,
                "3:2": "2026-02-10",
            },
        }
    ],
}


async def test_a_statement_reads_a_spreadsheet_range_like_a_dataset(
    client, session, acting_user, monkeypatch
):
    """The header names the columns, a formula gives its value, and the range
    groups, joins and describes as any dataset does; a built query over it
    answers with the range's own fields for the builder to offer. A file
    outside the reader's reach reads as absent, and every other way a call can
    miss says which. A workbook the reader cannot get through is not tried
    again on the next read of the same save."""
    actor = await acting_user(guild_role=CommunityRole.member, initiative=True)
    stranger = await acting_user(guild_role=CommunityRole.member, guild=actor.guild)
    sheet = await create_file(
        session,
        actor.initiative,
        actor.user,
        name="Q3 Budget",
        file_type=FileType.sheet,
        content=WORKBOOK,
    )
    project = await create_project(session, actor.initiative, actor.user, name="North")
    await create_task(session, project)
    scoped = {"initiative_id": actor.initiative.id}

    totals = await client.post(
        actor.g("/query"),
        json={
            "sql": "SELECT region, sum(amount) AS total "
            "FROM sheet('Q3 Budget', 'Q3 Actuals!A1:C') GROUP BY region ORDER BY total DESC",
            **scoped,
        },
        headers=actor.headers,
    )
    assert totals.status_code == 200, totals.json()
    assert totals.json()["rows"] == [["South", 20], ["North", 15]]
    assert totals.json()["columns"][0]["name"] == "Region"
    assert totals.json()["relations"] == ["files"]

    joined = await client.post(
        actor.g("/query"),
        json={
            "sql": f"SELECT b.region, count(t.id) AS tasks FROM sheet({sheet.id}, 'A:B') AS b "
            "JOIN projects AS p ON p.name = b.region "
            "JOIN tasks AS t ON t.project_id = p.id GROUP BY b.region",
            **scoped,
        },
        headers=actor.headers,
    )
    assert joined.status_code == 200, joined.json()
    assert joined.json()["rows"] == [["North", 2]]

    described = await client.post(
        actor.g("/query/describe"),
        json={
            "sql": "SELECT date_trunc('month', due) AS month, sum(amount) AS total "
            "FROM sheet('Q3 Budget') GROUP BY 1",
            **scoped,
        },
        headers=actor.headers,
    )
    assert described.status_code == 200, described.json()
    assert described.json()["columns"][0]["grain"] == "month"
    [read] = described.json()["sheets"]
    assert read["alias"] == "sheet"
    assert read["sheets"] == ["Q3 Actuals"]
    assert [(f["name"], f["type"]) for f in read["fields"]] == [
        ("Region", "text"),
        ("Amount", "number"),
        ("Due", "date"),
    ]

    built = await client.post(
        actor.g("/query/build"),
        json={
            "sheet": {"file": sheet.id, "range": "Q3 Actuals!A1:B"},
            "columns": [
                {"field": "Region"},
                {"field": "Amount", "aggregate": "sum", "alias": "total"},
            ],
            "group_by": ["Region"],
            **scoped,
        },
        headers=actor.headers,
    )
    assert built.status_code == 200, built.json()
    assert [f["name"] for f in built.json()["sheets"][0]["fields"]] == [
        "Region",
        "Amount",
    ]
    ran = await client.post(
        actor.g("/query"),
        json={"sql": built.json()["sql"], **scoped},
        headers=actor.headers,
    )
    assert ran.json()["rows"] == [["North", 15], ["South", 20]]

    for _ in range(2):
        await create_file(
            session,
            actor.initiative,
            actor.user,
            name="Twice",
            file_type=FileType.sheet,
            content=WORKBOOK,
        )
    notes = await create_file(session, actor.initiative, actor.user, name="Notes")
    for asker, sql, code in (
        (
            stranger,
            "SELECT region FROM sheet('Q3 Budget')",
            QueryMessages.SHEET_NOT_FOUND,
        ),
        (
            actor,
            "SELECT region FROM sheet('Twice')",
            QueryMessages.SHEET_NAME_AMBIGUOUS,
        ),
        (
            actor,
            f"SELECT region FROM sheet({notes.id})",
            QueryMessages.SHEET_NOT_A_SPREADSHEET,
        ),
        (
            actor,
            "SELECT region FROM sheet('Q3 Budget', 'Q4!A1')",
            QueryMessages.SHEET_UNKNOWN,
        ),
        (
            actor,
            "SELECT region FROM sheet('Q3 Budget', 'A1:B2:C3')",
            QueryMessages.SHEET_RANGE_INVALID,
        ),
        (
            actor,
            "SELECT region FROM sheet('Q3 Budget', 'A1:ZZ99999')",
            QueryMessages.SHEET_RANGE_TOO_LARGE,
        ),
    ):
        response = await client.post(
            asker.g("/query"), json={"sql": sql}, headers=asker.headers
        )
        assert response.status_code == 400, (sql, response.json())
        assert response.json()["code"] == code, sql

    tries: list[str | None] = []

    async def unreadable(content: dict, range_: str | None) -> dict:
        tries.append(range_)
        raise editor_engine.EditorError("the editor gave no answer")

    monkeypatch.setattr(editor_engine, "sheet_range", unreadable)
    for _ in range(2):
        response = await client.post(
            actor.g("/query"),
            json={"sql": "SELECT region FROM sheet('Q3 Budget', 'A1:A2')"},
            headers=actor.headers,
        )
        assert response.json()["code"] == QueryMessages.SHEET_UNREADABLE
    assert tries == ["A1:A2"]
