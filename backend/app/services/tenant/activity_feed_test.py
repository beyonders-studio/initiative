"""The activity feed: one entry per item people changed lately, gated and
ordered for the reader, and the catch-up written from it."""

import json
import math
from datetime import UTC, datetime, timedelta, timezone, tzinfo

from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.tools import Tool
from app.core.user_display import handle_of
from app.db.request_context import SystemGuild
from app.db.session import clear_rls_context, set_rls_context
from app.models.platform.guild import CommunityRole
from app.models.tenant.calendar_event import RSVPStatus
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.task import TaskStatus, TaskStatusCategory
from app.schemas.ai_settings import AIProvider, ConnectionScope, ResolvedAISettings
from app.services import ai_context, ai_generation, ai_provider
from app.services.tenant import activity_details, activity_feed, personal_items
from app.services.tenant.activity_feed import FeedView
from app.services.tenant.personal_items import Mark
from app.testing import (
    create_calendar,
    create_calendar_event,
    create_comment,
    create_project,
    create_resource_grant,
    create_task,
    emitted,
    route_session_to_guild,
)


async def _log(session: AsyncSession, guild_id: int, sql: str, **params) -> None:
    await set_rls_context(session, SystemGuild(guild_id))
    await session.exec(text(sql).bindparams(**params))  # type: ignore[call-overload]
    await session.commit()
    clear_rls_context(session)


async def _by(session: AsyncSession, guild_id: int, user_id: int) -> None:
    """Whoever made the changes not yet put down to anybody: a factory writes
    as no one, which makes no entry."""
    await _log(
        session,
        guild_id,
        "UPDATE event_outbox SET actor_user_id = :who WHERE actor_user_id IS NULL",
        who=user_id,
    )


async def _start(session: AsyncSession, acting_user):
    """A member who owns a project, a second member it is shared with, and an
    empty log."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await create_resource_grant(session, a.project, user=b.user)
    await _log(session, a.guild.id, "DELETE FROM event_outbox")
    return a, b


async def _feed(reading_as, person, **narrowing):
    s = await reading_as(person.user.id, person.guild.id)
    entries, _more = await activity_feed.feed(s, reader_id=person.user.id, **narrowing)
    return entries


async def test_an_entry_is_an_item_and_what_people_did_to_it(
    session, acting_user, reading_as
):
    """A comment counts for the task it is on; the people are named latest
    first; the reader's own changes make no entry; a reaction makes none; a
    member the project is not shared with sees none of it.

    Yours is what the reader is assigned to, made or changed; Comments is
    what somebody commented on; a tool narrows to its own. The newer change
    leads. Ranked for the reader, subscribing to the older item, or the project
    it is in, puts it first."""
    a, b = await _start(session, acting_user)
    outsider = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    task = await create_task(session, a.project, title="Book the hall")
    await _by(session, a.guild.id, b.user.id)
    await create_comment(session, a.user, task=task)
    await _by(session, a.guild.id, a.user.id)

    (entry,) = await _feed(reading_as, b)
    assert (entry.entity_type, entry.entity_id, entry.title) == (
        "task",
        task.id,
        "Book the hall",
    )
    assert entry.verbs == ["commented"]
    assert [p.id for p in entry.actors] == [a.user.id]
    assert entry.tool == Tool.project.value and entry.tool_id == a.project.id

    (entry,) = await _feed(reading_as, a)
    assert entry.verbs == ["created"] and entry.actor_count == 1
    assert await _feed(reading_as, outsider) == []

    await _log(
        session,
        a.guild.id,
        "UPDATE event_outbox SET action = 'updated', changed = '{reactions}'",
    )
    assert await _feed(reading_as, a) == []

    other = await create_project(session, a.initiative, a.user)
    await create_resource_grant(session, other, user=b.user)
    await _log(session, a.guild.id, "DELETE FROM event_outbox")
    assigned = await create_task(session, a.project, assignees=[b.user])
    commented = await create_task(session, a.project)
    elsewhere = await create_task(session, other)
    await _by(session, a.guild.id, a.user.id)
    await create_comment(session, a.user, task=commented)
    await _by(session, a.guild.id, a.user.id)

    def ids(entries):
        return {e.entity_id for e in entries if e.entity_type == "task"}

    assert ids(await _feed(reading_as, b, view=FeedView.yours)) == {assigned.id}
    assert ids(await _feed(reading_as, b, view=FeedView.comments)) == {commented.id}
    assert ids(await _feed(reading_as, b, tool=Tool.project, tool_id=a.project.id)) == {
        assigned.id,
        commented.id,
    }
    assert {
        e.entity_id: e.verbs
        for e in await _feed(reading_as, b)
        if e.entity_type == "task"
    } == {
        assigned.id: ["created", "edited"],
        commented.id: ["commented", "created"],
        elsewhere.id: ["created"],
    }

    await _log(session, a.guild.id, "DELETE FROM event_outbox")
    older = await create_task(session, a.project)
    newer = await create_task(session, other)
    await _by(session, a.guild.id, a.user.id)

    async def tasks(days_in: tzinfo | None = None) -> list[int]:
        return [
            e.entity_id
            for e in await _feed(reading_as, b, days_in=days_in)
            if e.entity_type == "task"
        ]

    async def mark(kind: str, entity_id: int, on: bool) -> None:
        s = await reading_as(b.user.id, b.guild.id)
        change = personal_items.set_mark if on else personal_items.clear_mark
        await change(
            s, user_id=b.user.id, mark=Mark.subscribe, kind=kind, entity_id=entity_id
        )

    assert await tasks() == [newer.id, older.id]
    await mark("task", older.id, True)
    assert await tasks() == [older.id, newer.id]

    # Within a day what is the reader's leads until hours tell against it, and
    # which day a change falls on is the reader's to say.
    async def changed(entity_id: int, at: datetime) -> None:
        await _log(
            session,
            a.guild.id,
            "UPDATE event_outbox SET occurred_at = :at"
            " WHERE resource_type = 'tasks' AND resource_id = :id",
            at=at,
            id=entity_id,
        )

    evening = datetime.now(UTC).replace(hour=20, minute=0) - timedelta(days=2)
    await changed(newer.id, evening)
    await changed(older.id, evening - timedelta(hours=6))
    assert await tasks(UTC) == [older.id, newer.id]
    assert await tasks(timezone(timedelta(hours=9))) == [newer.id, older.id]
    await changed(older.id, evening - timedelta(hours=18))
    assert await tasks(UTC) == [newer.id, older.id]
    assert await tasks() == [older.id, newer.id]
    await mark("task", older.id, False)
    await mark("project", a.project.id, True)
    assert await tasks() == [older.id, newer.id]


async def test_a_plug_ins_change_makes_an_entry(session, acting_user, reading_as):
    """A plug-in's change is the plug-in's, whoever it acted for. A sync past
    the plug-ins' own limit leaves people's changes in. Its own values are its
    report on the item. What it did for the reader makes no entry; a feed
    without plug-ins has people's alone."""
    a, b = await _start(session, acting_user)

    async def by_plugin(install: int, person: int | None) -> None:
        await _log(
            session,
            a.guild.id,
            "UPDATE event_outbox SET actor_install_id = :install,"
            " actor_user_id = :person"
            " WHERE actor_user_id IS NULL AND actor_install_id IS NULL",
            install=install,
            person=person,
        )

    both = await create_task(session, a.project)
    await _by(session, a.guild.id, a.user.id)
    await _log(
        session,
        a.guild.id,
        "UPDATE event_outbox SET occurred_at = now() - interval '3 days'",
    )
    await _log(
        session,
        a.guild.id,
        "UPDATE tasks SET title = 'Synced' WHERE id = :task",
        task=both.id,
    )
    await by_plugin(7, None)
    synced = await create_task(session, a.project)
    await by_plugin(8, a.user.id)
    await create_task(session, a.project, title="Made for the reader")
    await by_plugin(8, b.user.id)
    valued = await create_task(session, a.project, title="Values")
    await by_plugin(8, None)
    await _log(
        session,
        a.guild.id,
        "UPDATE event_outbox SET action = 'updated', changed = '{plugin_values}'"
        " WHERE resource_type = 'tasks' AND resource_id = :task",
        task=valued.id,
    )
    await route_session_to_guild(session, a.guild.id)
    await session.exec(
        text(
            "INSERT INTO event_outbox (txn_id, occurred_at, actor_install_id,"
            " initiative_id, resource_type, resource_id, action, changed, parents,"
            " dac_tool, dac_id)"
            " SELECT txn_id, now(), 8, initiative_id, resource_type, resource_id,"
            " 'updated', '{title}', parents, dac_tool, dac_id"
            " FROM event_outbox, generate_series(1, :count)"
            " WHERE resource_type = 'tasks' AND resource_id = :task"
            " AND action = 'created'"
        ).bindparams(task=synced.id, count=activity_feed.CANDIDATE_CHANGES)
    )
    await session.commit()
    clear_rls_context(session)

    entries = {e.entity_id: e for e in await _feed(reading_as, b)}
    assert set(entries) >= {both.id, synced.id}
    first, second = entries[both.id], entries[synced.id]
    assert [p.id for p in first.actors] == [a.user.id]
    assert (first.latest_verb, first.latest_install) == ("created", None)
    assert second.latest_install == 8
    assert (second.actors, second.installs, second.actor_count) == ([], [8], 1)

    (alone,) = await _feed(reading_as, b, plugins=False)
    assert (alone.entity_id, alone.installs) == (both.id, [])


async def test_a_plug_ins_values_are_its_report(session, acting_user, reading_as):
    """What a plug-in keeps on an item is news in the feed, named by no field."""
    a, b = await _start(session, acting_user)
    task = await create_task(session, a.project)
    await _log(
        session,
        a.guild.id,
        "UPDATE event_outbox SET actor_install_id = 8, action = 'updated',"
        " changed = '{plugin_values}' WHERE resource_type = 'tasks'",
    )
    (entry,) = await _feed(reading_as, b)
    assert (entry.entity_id, entry.verbs, entry.fields) == (task.id, ["reported"], [])
    assert await _feed(reading_as, b, plugins=False) == []


async def test_a_card_shows_the_item_and_what_its_move_took_it_from(
    session, acting_user, reading_as
):
    """A task comes as its list row, an event with the reader's own answer, a
    comment in its words. What a move took an item from is told only to
    whoever can edit it, and not where the reader has moved it since."""
    a, b = await _start(session, acting_user)
    calendar = await create_calendar(session, a.initiative, a.user)
    await create_resource_grant(session, calendar, user=b.user)
    event = await create_calendar_event(session, calendar, a.user, attendees=[b.user])
    first, then = datetime(2027, 1, 8, tzinfo=UTC), datetime(2027, 1, 15, tzinfo=UTC)
    task = await create_task(
        session, a.project, title="Book the hall", assignees=[b.user], due_date=first
    )
    await create_comment(session, a.user, task=task, content="Is it free?")
    await _by(session, a.guild.id, a.user.id)

    async def move(to: datetime, by: int) -> None:
        await _log(
            session,
            a.guild.id,
            "UPDATE tasks SET due_date = :due WHERE id = :task",
            due=to,
            task=task.id,
        )
        await _by(session, a.guild.id, by)
        await _log(
            session,
            a.guild.id,
            "UPDATE revisions SET editors = ARRAY[:who]::int[] WHERE editors = '{}'",
            who=by,
        )

    async def cards(person):
        s = await reading_as(person.user.id, person.guild.id)
        entries, _more = await activity_feed.feed(s, reader_id=person.user.id)
        return {
            card.entity_type.value: card
            for card in await activity_details.cards(
                s, entries, reader_id=person.user.id
            )
        }

    await move(then, a.user.id)
    shown = await cards(b)
    card = shown["task"]
    assert card.task is not None and card.task.due_date == then
    assert [person.id for person in card.task.assignees] == [b.user.id]
    assert card.comment is not None and card.comment.content == "Is it free?"
    assert (card.latest_verb, card.latest_changed) == ("scheduled", ["due_date"])
    assert card.was is None
    assert shown["calendar_event"].entity_id == event.id
    assert shown["calendar_event"].event.rsvp_status == RSVPStatus.pending

    await _log(
        session,
        a.guild.id,
        "UPDATE resource_grants SET level = 'write'"
        " WHERE resource_type = 'project' AND user_id = :who",
        who=b.user.id,
    )
    # Two things changed together are told together, whichever was logged last.
    await _log(
        session,
        a.guild.id,
        "WITH gone AS (DELETE FROM task_assignees WHERE task_id = :task)"
        " UPDATE tasks SET title = 'Book it' WHERE id = :task",
        task=task.id,
    )
    await _by(session, a.guild.id, a.user.id)
    card = (await cards(b))["task"]
    assert card.latest_changed == ["assignees", "title"]
    assert card.editable and card.was is not None and card.was.due_date == first
    await move(first, b.user.id)
    assert (await cards(b))["task"].was is None


async def test_an_entry_names_what_changed_since_a_moment(
    session, acting_user, reading_as
):
    """The log says only that completion changed. One person reopens two done
    tasks and another completes them again: each reopening reads as moved.
    What the reader changed is theirs.

    An entry names what people edited, its text as ``body``, and not where
    a row sits in a list. Whether the reader can edit it is asked of the item.

    A feed since a moment reads the changes after it; a moment before the
    change log's window reads the whole window."""
    a, b = await _start(session, acting_user)
    finished = await create_task(
        session, a.project, status_category=TaskStatusCategory.done
    )
    also = await create_task(
        session, a.project, status_category=TaskStatusCategory.done
    )
    await _log(session, a.guild.id, "DELETE FROM event_outbox")
    for who, completed in ((a.user.id, "NULL"), (b.user.id, "now()")):
        for done in (finished, also):
            await _log(
                session,
                a.guild.id,
                f"UPDATE tasks SET completed_at = {completed} WHERE id = :task",
                task=done.id,
            )
        await _by(session, a.guild.id, who)

    def verbs(entries: list[activity_feed.FeedEntry]) -> dict[int, list[str]]:
        return {e.entity_id: e.verbs for e in entries}

    moved = {finished.id: ["moved"], also.id: ["moved"]}
    assert verbs(await _feed(reading_as, b)) == moved
    assert verbs(await _feed(reading_as, b, view=FeedView.yours)) == moved
    assert verbs(await _feed(reading_as, a)) == {
        finished.id: ["completed"],
        also.id: ["completed"],
    }

    task = await create_task(session, a.project, title="Book the hall")
    await _log(session, a.guild.id, "DELETE FROM event_outbox")
    await _log(
        session,
        a.guild.id,
        "UPDATE tasks SET title = 'Book the big hall', position = position + 1"
        " WHERE id = :task",
        task=task.id,
    )
    await _by(session, a.guild.id, a.user.id)

    (entry,) = await _feed(reading_as, b)
    assert (entry.verbs, entry.fields) == (["edited"], ["title"])

    await _log(
        session, a.guild.id, "UPDATE event_outbox SET changed = '{yjs_state,title}'"
    )
    (entry,) = await _feed(reading_as, b)
    assert entry.fields == ["body", "title"]

    s = await reading_as(b.user.id, b.guild.id)
    assert await activity_feed.editable(s, [entry]) == set()
    s = await reading_as(a.user.id, a.guild.id)
    assert await activity_feed.editable(s, [entry]) == {("task", task.id)}

    await _log(session, a.guild.id, "DELETE FROM event_outbox")
    old = await create_task(session, a.project, title="Old news")
    await _log(
        session,
        a.guild.id,
        "UPDATE event_outbox SET occurred_at = now() - interval '3 days'",
    )
    new = await create_task(session, a.project, title="Fresh")
    await _by(session, a.guild.id, a.user.id)

    def ids(entries):
        return {e.entity_id for e in entries if e.entity_type == "task"}

    yesterday = datetime.now(UTC) - timedelta(days=1)
    assert ids(await _feed(reading_as, b, since=yesterday)) == {new.id}
    long_ago = datetime.now(UTC) - timedelta(days=30)
    assert ids(await _feed(reading_as, b, since=long_ago)) == {old.id, new.id}


def _answering(monkeypatch, text: str) -> list[tuple]:
    """A connection that answers ``text``; keeps the prompts it was sent."""
    resolved = ResolvedAISettings(
        enabled=True,
        provider=AIProvider.openai,
        api_key="sk-not-a-real-key",
        model="m",
        scope=ConnectionScope.platform,
        connection_id=1,
        source="platform",
    )
    asked: list[tuple] = []

    async def resolve(*args, **kwargs):
        return resolved

    async def record_health(*args):
        pass

    async def stream_text(target, job, prompt, *, guild_id):
        asked.append(prompt)
        yield text

    monkeypatch.setattr(ai_generation, "resolve_ai_settings", resolve)
    monkeypatch.setattr(ai_generation, "record_health", record_health)
    monkeypatch.setattr(ai_provider, "stream_text", stream_text)
    return asked


async def test_a_catch_up_tells_only_what_the_reader_can_see(
    client, session, acting_user, monkeypatch, capfd
):
    """The feed narrows to a tool only with its id. A catch-up with nothing
    new sends nothing: it says where it looked from, a week back at the most,
    and stops."""
    a, b = await _start(session, acting_user)

    response = await client.get(b.g("/activity?tool=project"), headers=b.headers)
    assert response.status_code == 422
    response = await client.get(b.g("/activity"), headers=b.headers)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "items": [],
        "page": 1,
        "page_size": 10,
        "has_next": False,
    }

    asked = _answering(monkeypatch, "The hall is being booked.")
    capfd.readouterr()
    asked_from = datetime.now(UTC) - timedelta(days=30)
    response = await client.post(
        b.g("/activity/catch-up"),
        headers=b.headers,
        json={
            "since": asked_from.isoformat(),
            "tool": Tool.project.value,
            "tool_id": a.project.id,
        },
    )
    assert response.status_code == 200, response.text
    (line,) = (json.loads(line) for line in response.text.splitlines())
    since = datetime.fromisoformat(line["since"])
    assert since - asked_from > timedelta(days=22)
    assert asked == []
    assert emitted(capfd, AuditEventType.AI_REQUEST_SENT) == []

    # A moment with no zone names no moment.
    unzoned = await client.post(
        b.g("/activity/catch-up"),
        headers=b.headers,
        json={"since": asked_from.replace(tzinfo=None).isoformat()},
    )
    assert unzoned.status_code == 422

    elsewhere = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=True, project=True
    )
    await create_task(session, a.project, title="Book the hall")
    await create_task(session, elsewhere.project, title="Plan the surprise")
    await _by(session, a.guild.id, a.user.id)
    capfd.readouterr()

    response = await client.post(b.g("/activity/catch-up"), headers=b.headers, json={})

    assert response.status_code == 200, response.text
    since, *rest = (json.loads(line) for line in response.text.splitlines())
    assert "since" in since
    assert rest == [{"text": "The hall is being booked."}]
    (prompt,) = asked
    data = prompt.ask
    # An initiative the reader is not in tells them nothing.
    assert "Book the hall" in data and "Plan the surprise" not in data
    (row,) = emitted(capfd, AuditEventType.AI_REQUEST_SENT)
    assert row["target"] == {"type": "community", "id": a.guild.id}
    assert row["detail"]["purpose"] == "catch_up"


async def test_a_catch_up_tells_as_much_as_its_budget_holds(
    session, acting_user, reading_as
):
    """Every reader is told which fields were edited. Whoever can edit the
    item is told what they went from and to as well, a status by its name."""
    a, b = await _start(session, acting_user)
    await create_task(session, a.project, title="Book the hall")
    await create_task(session, a.project, title="Order the chairs")
    await _by(session, a.guild.id, a.user.id)
    s = await reading_as(b.user.id, b.guild.id)

    async def told_within(budget: int) -> ai_context.ActivityContext:
        return await ai_context.activity_context(
            s, reader_id=b.user.id, since=None, tool=None, tool_id=None, budget=budget
        )

    whole = await told_within(6000)
    assert (whole.entries_read, whole.entries_total) == (2, 2)
    first = whole.data.splitlines()[0]
    assert json.loads(first)["by"] == [handle_of(a.user)]

    one = await told_within(math.ceil((len(first) + 1) / 4))
    assert (one.entries_read, one.entries_total) == (1, 2)
    assert one.data == first

    editor = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await create_resource_grant(
        session, a.project, user=editor.user, level=ResourceAccessLevel.write
    )
    task = await create_task(session, a.project, title="Book the hall")
    done = await create_task(
        session, a.project, status_category=TaskStatusCategory.done
    )
    await _log(session, a.guild.id, "DELETE FROM event_outbox")
    await _log(
        session,
        a.guild.id,
        "UPDATE tasks SET task_status_id = :done WHERE id = :task",
        task=task.id,
        done=done.task_status_id,
    )
    await _log(
        session,
        a.guild.id,
        "UPDATE tasks SET title = 'Book the big hall' WHERE id = :task",
        task=task.id,
    )
    await _by(session, a.guild.id, a.user.id)
    # A catch-up tells what people did, so a plug-in's change is not told.
    await _log(
        session,
        a.guild.id,
        "UPDATE tasks SET due_date = now() WHERE id = :task",
        task=task.id,
    )
    await _log(
        session,
        a.guild.id,
        "UPDATE revisions SET editors = CASE WHEN changes ? 'due_date'"
        " THEN '{}'::int[] ELSE ARRAY[:who] END,"
        " install_id = CASE WHEN changes ? 'due_date' THEN 1 END"
        " WHERE item_id = :task",
        task=task.id,
        who=a.user.id,
    )
    await route_session_to_guild(session, a.guild.id)
    statuses = dict((await session.exec(select(TaskStatus.id, TaskStatus.name))).all())

    async def told_to(reader) -> dict:
        s = await reading_as(reader.user.id, reader.guild.id)
        context = await ai_context.activity_context(
            s,
            reader_id=reader.user.id,
            since=None,
            tool=None,
            tool_id=None,
            budget=6000,
        )
        (line,) = context.data.splitlines()
        return json.loads(line)

    read = await told_to(b)
    assert (read["did"], read["edited"]) == (["edited", "moved"], ["title"])
    assert "changes" not in read
    assert (await told_to(editor))["changes"] == {
        "task_status_id": {
            "from": statuses[task.task_status_id],
            "to": statuses[done.task_status_id],
        },
        "title": {"from": "Book the hall", "to": "Book the big hall"},
    }
