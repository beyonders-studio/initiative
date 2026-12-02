"""Reading live smart chip state through the API.

A chip stores nothing, so what these assert is that the chip reflects the row
it points at right now — including after the row changes — and that it answers
under the same gates as the thing it is about.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlmodel import select

from app.core.file_types import FileType
from app.core.references import REFERENCEABLE_TYPES
from app.core.smart_chips import SMART_CHIP_KINDS
from app.core.tools import Tool
from app.db.reference_targets import referenceable_types
from app.models.platform.guild import CommunityRole
from app.models.tenant.task import TaskPriority, TaskStatus, TaskStatusCategory
from app.schemas.tenant.smart_chip import MAX_EMBEDS, MAX_REFS
from app.services.tenant.smart_chips import SMART_CHIP_SOURCES
from app.testing import (
    Actor,
    add_counter,
    create_calendar,
    create_calendar_event,
    create_comment,
    create_file,
    create_project,
    create_resource_grant,
    create_task,
    create_task_status,
    create_user,
    create_wiki,
    create_wiki_page,
    install_tool_plugin,
    switch_tools,
)

ActingUser = Callable[..., Awaitable[Actor]]


async def _status_of(session, task) -> TaskStatus:
    """The column a task currently sits in."""
    return (
        await session.exec(
            select(TaskStatus).where(TaskStatus.id == task.task_status_id)
        )
    ).one()


async def _move_to(session, task, project, category: TaskStatusCategory) -> None:
    """Move a card, the way a person would — the file is not touched."""
    status = await create_task_status(
        session, project, name=category.value.title(), category=category
    )
    task.task_status_id = status.id
    session.add(task)
    await session.commit()


async def _chips(client, actor: Actor, *refs: str) -> dict[str, dict]:
    response = await client.post(
        actor.g("/smart-chips/"), headers=actor.headers, json={"refs": list(refs)}
    )
    assert response.status_code == 200, response.text
    return {item["ref"]: item for item in response.json()["items"]}


def _prose(text: str) -> dict:
    """A Lexical body holding one paragraph."""
    return {
        "root": {
            "type": "root",
            "version": 1,
            "children": [
                {
                    "type": "paragraph",
                    "version": 1,
                    "children": [{"type": "text", "version": 1, "text": text}],
                }
            ],
        }
    }


async def _embeds(client, actor: Actor, *refs: str) -> dict[str, dict]:
    response = await client.post(
        actor.g("/smart-chips/embeds"),
        headers=actor.headers,
        json={"refs": list(refs)},
    )
    assert response.status_code == 200, response.text
    return {item["ref"]: item for item in response.json()["items"]}


def test_the_chip_registries_agree():
    """Every declared chip has a reader, every chippable kind resolves to a gate
    derived from the search registry, and what a reference may name is what
    the tables can resolve."""
    assert set(SMART_CHIP_SOURCES) == set(SMART_CHIP_KINDS)
    referenceable = set(referenceable_types())
    assert {entity_type for entity_type, _aspect in SMART_CHIP_KINDS} <= referenceable
    assert set(REFERENCEABLE_TYPES) == referenceable


async def test_a_task_chip_reads_the_task_as_it_is_now(
    client, session, acting_user: ActingUser
) -> None:
    """A status chip wears the project's own column colour and follows the card
    when it moves, without the file being edited; it names the task as it is
    called now. A date is late only while the work is not done, two holders are
    named and more counted, a checkbox reads whether the task is finished, a
    priority carries its own urgency, and a reference naming nothing is
    absent."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    task = await create_task(
        session,
        a.project,
        title="Ship it",
        status_category=TaskStatusCategory.in_progress,
    )
    status = await _status_of(session, task)
    status.color = "#FF00AA"
    session.add(status)
    await session.commit()
    chip, ref = f"task:{task.id}:status", f"task:{task.id}"

    before = await _chips(client, a, chip, ref)
    assert before[chip]["text"]
    assert (before[chip]["tone"], before[chip]["color"]) == ("warn", "#FF00AA")
    assert (before[chip]["title"], before[ref]["text"]) == ("Ship it", "Ship it")
    await _move_to(session, task, a.project, TaskStatusCategory.done)
    after = (await _chips(client, a, chip))[chip]
    assert after["tone"] == "good"
    assert after["text"] != before[chip]["text"]
    task.title = "Shipped"
    session.add(task)
    await session.commit()
    renamed = await _chips(client, a, chip, ref)
    assert (renamed[chip]["title"], renamed[ref]["text"]) == ("Shipped", "Shipped")
    # The reading itself is still the column, not the name.
    assert renamed[chip]["text"] != "Shipped"

    yesterday = datetime.now(UTC) - timedelta(days=1)
    overdue = await create_task(session, a.project, title="Overdue", due_date=yesterday)
    due = f"task:{overdue.id}:due"
    late = (await _chips(client, a, due))[due]
    assert late["tone"] == "danger"
    # The date comes back for the reader's browser to format.
    assert late["date"] is not None
    await _move_to(session, overdue, a.project, TaskStatusCategory.done)
    # Delivered late is delivered, not overdue.
    assert (await _chips(client, a, due))[due]["tone"] == "neutral"

    second = await create_user(session)
    third = await create_user(session)
    nobody = await create_task(session, a.project, title="Nobody's")
    pair = await create_task(
        session, a.project, title="Pair", assignees=[a.user, second]
    )
    crowd = await create_task(
        session, a.project, title="Crowd", assignees=[a.user, second, third]
    )
    body = await _chips(
        client,
        a,
        f"task:{nobody.id}:assignee",
        f"task:{pair.id}:assignee",
        f"task:{crowd.id}:assignee",
    )
    assert body[f"task:{nobody.id}:assignee"]["tone"] == "muted"
    pair_text = body[f"task:{pair.id}:assignee"]["text"]
    assert ", " in pair_text and "+" not in pair_text
    crowd_text = body[f"task:{crowd.id}:assignee"]["text"]
    assert crowd_text.startswith(pair_text) and crowd_text.endswith(" +1")

    attendance = await create_task(session, a.project, title="Take attendance")
    box = f"task:{attendance.id}:checklist"
    open_state = (await _chips(client, a, box))[box]
    assert open_state["tone"] == "neutral"
    assert open_state["title"] == "Take attendance"
    assert open_state["writable"] is True
    await _move_to(session, attendance, a.project, TaskStatusCategory.done)
    assert (await _chips(client, a, box))[box]["tone"] == "good"

    urgent = await create_task(
        session, a.project, title="Now", priority=TaskPriority.urgent
    )
    body = await _chips(
        client,
        a,
        f"task:{urgent.id}:status",
        f"task:{urgent.id}:priority",
        f"project:{a.project.id}:progress",
    )
    assert len(body) == 3
    assert body[f"task:{urgent.id}:priority"]["tone"] == "danger"

    # A chip a build stopped offering, and a comment, which is indexed but has
    # no name to render, read as nothing rather than as an error.
    comment = await create_comment(session, a.user, task=urgent)
    body = await _chips(
        client,
        a,
        f"task:{urgent.id}:status",
        "task:999999:status",
        "file:1:status",
        "not-a-ref",
        "task:abc:status",
        f"comment:{comment.id}",
    )
    assert list(body) == [f"task:{urgent.id}:status"]


async def test_chips_and_embeds_read_every_kind_within_their_ceilings(
    client, session, acting_user: ActingUser
) -> None:
    """Every kind answers with whatever it calls its name. A project reads how
    much of its work is done, and an event dims once it has happened, a repeat
    reading as its next occurrence. An embed shows the name and the
    description, a prose file's body, and nothing for what is not there. A
    request over either ceiling is refused rather than trimmed."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    task = await create_task(
        session, a.project, title="Roll call", description="Bring the **sheet**."
    )
    calendar = await create_calendar(session, a.initiative, a.user)
    event = await create_calendar_event(session, calendar, a.user, title="Signups")

    body = await _chips(
        client,
        a,
        f"task:{task.id}",
        f"project:{a.project.id}",
        f"calendar:{calendar.id}",
        f"calendar_event:{event.id}",
    )
    assert body[f"task:{task.id}"]["text"] == "Roll call"
    assert body[f"project:{a.project.id}"]["text"] == a.project.name
    assert body[f"calendar:{calendar.id}"]["text"] == calendar.name
    assert body[f"calendar_event:{event.id}"]["text"] == "Signups"

    tally = await create_project(session, a.initiative, a.user)
    ref = f"project:{tally.id}:progress"

    async def progress() -> tuple[str, str]:
        state = (await _chips(client, a, ref))[ref]
        return state["text"], state["tone"]

    # 0 / 0 is not an achievement; all of it done reads as arrived.
    assert await progress() == ("0 / 0", "muted")
    await create_task(session, tally, status_category=TaskStatusCategory.done)
    assert await progress() == ("1 / 1", "good")
    await create_task(session, tally, status_category=TaskStatusCategory.todo)
    await create_task(session, tally, status_category=TaskStatusCategory.todo)
    assert await progress() == ("1 / 3", "neutral")

    past = await create_calendar_event(
        session, calendar, a.user, start_at=datetime.now(UTC) - timedelta(days=2)
    )
    soon = await create_calendar_event(
        session, calendar, a.user, start_at=datetime.now(UTC) + timedelta(days=2)
    )
    # A repeat reads as its next occurrence, and dims on its last once it ends.
    began = (datetime.now(UTC) - timedelta(days=10, hours=-1)).replace(microsecond=0)
    daily = await create_calendar_event(
        session, calendar, a.user, start_at=began, recurrence="RRULE:FREQ=DAILY"
    )
    ended = await create_calendar_event(
        session,
        calendar,
        a.user,
        start_at=began,
        recurrence="RRULE:FREQ=DAILY;COUNT=3",
    )
    body = await _chips(
        client,
        a,
        *(f"calendar_event:{e.id}:when" for e in (past, soon, daily, ended)),
    )
    assert body[f"calendar_event:{past.id}:when"]["tone"] == "muted"
    assert body[f"calendar_event:{soon.id}:when"]["tone"] == "neutral"
    assert [
        (
            body[f"calendar_event:{e.id}:when"]["tone"],
            datetime.fromisoformat(body[f"calendar_event:{e.id}:when"]["date"]),
        )
        for e in (daily, ended)
    ] == [
        ("neutral", began + timedelta(days=10)),
        ("muted", began + timedelta(days=2)),
    ]

    written = await create_file(
        session, a.initiative, a.user, name="Lore", content=_prose("Here be dragons.")
    )
    blank = await create_file(session, a.initiative, a.user, name="Blank")
    sheet = await create_file(
        session,
        a.initiative,
        a.user,
        name="Ledger",
        file_type=FileType.sheet,
        content={"cells": {"A1": "1"}},
    )
    missing = f"task:{task.id + 999}"
    body = await _embeds(
        client,
        a,
        f"task:{task.id}",
        f"calendar_event:{event.id}",
        missing,
        f"file:{written.id}",
        f"file:{blank.id}",
        f"file:{sheet.id}",
    )
    assert body[f"task:{task.id}"]["title"] == "Roll call"
    assert body[f"task:{task.id}"]["description"] == "Bring the **sheet**."
    assert body[f"task:{task.id}"]["body"] is None
    assert body[f"calendar_event:{event.id}"]["title"] == "Signups"
    assert body[f"calendar_event:{event.id}"]["description"] is None
    assert missing not in body
    assert body[f"file:{written.id}"]["title"] == "Lore"
    assert body[f"file:{written.id}"]["body"] == _prose("Here be dragons.")
    assert body[f"file:{blank.id}"]["body"] is None
    assert body[f"file:{sheet.id}"]["title"] == "Ledger"
    assert body[f"file:{sheet.id}"]["body"] is None

    # Trimming to the ceiling would read like the rest had been deleted.
    at_the_line = [f"task:{task.id}:status"] + [
        f"task:{9000 + i}:status" for i in range(MAX_REFS - 1)
    ]
    response = await client.post(
        a.g("/smart-chips/"), headers=a.headers, json={"refs": at_the_line}
    )
    assert response.status_code == 200
    over = [*at_the_line, f"task:{9999}:status"]
    response = await client.post(
        a.g("/smart-chips/"), headers=a.headers, json={"refs": over}
    )
    assert response.status_code == 422
    # An embed answers with a whole body, so its ceiling is its own.
    embeds = [f"task:{task.id + i}" for i in range(MAX_EMBEDS + 1)]
    response = await client.post(
        a.g("/smart-chips/embeds"), headers=a.headers, json={"refs": embeds}
    )
    assert response.status_code == 422


async def test_a_chip_answers_under_the_gates_of_what_it_names(
    client, session, acting_user: ActingUser
) -> None:
    """A chip is live state, so it answers under every gate the thing itself
    answers under, applied once for the thing. Being in the initiative is not
    being given the project; outside the initiative there is nothing. Read
    access shows a checkbox and only write access lets it be ticked. The gate
    is the resource's own sharing either way, and an embed of a draft wiki page
    is absent to a reader."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    task = await create_task(session, a.project, title="restricted")
    refs = [
        f"task:{task.id}",
        *(
            f"task:{task.id}:{aspect}"
            for aspect in ("status", "assignee", "due", "priority", "checklist")
        ),
    ]
    assert (await _chips(client, a, f"task:{task.id}:status")) != {}
    assert await _chips(client, b, *refs) == {}
    assert await _chips(client, outsider, *refs) == {}

    shared = await create_project(session, a.initiative, a.user)
    await create_resource_grant(session, shared, user=b.user)
    tickable = await create_task(session, shared)
    body = await _chips(
        client, b, f"task:{tickable.id}:checklist", f"task:{tickable.id}:status"
    )
    assert body[f"task:{tickable.id}:checklist"]["writable"] is False
    assert body[f"task:{tickable.id}:status"]["writable"] is False

    # The factory shares a calendar with the initiative and leaves a project
    # to its owner, and the chip follows each.
    calendar = await create_calendar(session, a.initiative, a.user)
    event = await create_calendar_event(session, calendar, a.user)
    body = await _chips(
        client,
        b,
        f"project:{a.project.id}:progress",
        f"calendar_event:{event.id}:when",
    )
    assert f"project:{a.project.id}:progress" not in body
    assert f"calendar_event:{event.id}:when" in body

    await switch_tools(session, a.initiative, {Tool.wiki: True})
    wiki = await create_wiki(session, a.initiative, a.user)
    page = await create_wiki_page(
        session, wiki, a.user, title="Rota", content=_prose("Tuesdays.")
    )
    draft = await create_wiki_page(
        session,
        wiki,
        a.user,
        title="Half written",
        content=_prose("Secret."),
        is_draft=True,
    )
    body = await _embeds(client, b, f"wiki_page:{page.id}", f"wiki_page:{draft.id}")
    assert body[f"wiki_page:{page.id}"]["body"] == _prose("Tuesdays.")
    assert f"wiki_page:{draft.id}" not in body
    written = await _embeds(client, a, f"wiki_page:{draft.id}")
    assert written[f"wiki_page:{draft.id}"]["body"] == _prose("Secret.")


async def test_a_tool_plugins_row_reads_its_current_name(
    client, session, acting_user: ActingUser
) -> None:
    """A reference to a tool plug-in's row or item answers with what it is
    called now, and embeds with its name and its description, as a built-in
    row does. A kind the community has not installed, and a fact asked of a
    plug-in's row, are absent rather than an error."""
    seat = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
    await install_tool_plugin(client, session, seat)
    tools, group, counter = await add_counter(
        session, seat.guild.id, seat.initiative.id
    )
    (tool,) = tools.installed
    (item_kind,) = (child.value for child in tool.children)
    group_ref, counter_ref = f"{tool.kind}:{group}", f"{item_kind}:{counter}"

    body = await _chips(
        client,
        seat,
        group_ref,
        counter_ref,
        f"{counter_ref}:value",
        f"stranger.{'x' * 14}:{group}",
    )
    assert {ref: (s["entity_type"], s["text"]) for ref, s in body.items()} == {
        group_ref: (tool.kind, "Scores"),
        counter_ref: (item_kind, "Laps"),
    }

    response = await client.patch(
        seat.g(f"/plugin-tools/{tool.kind}/{group}"),
        headers=seat.headers,
        json={"name": "Tallies", "fields": {"description": "Who ran how far"}},
    )
    assert response.status_code == 200, response.text
    assert (await _chips(client, seat, group_ref))[group_ref]["text"] == "Tallies"

    embeds = await _embeds(client, seat, group_ref, counter_ref)
    assert (embeds[group_ref]["title"], embeds[group_ref]["description"]) == (
        "Tallies",
        "Who ran how far",
    )
    assert embeds[counter_ref]["title"] == "Laps"
