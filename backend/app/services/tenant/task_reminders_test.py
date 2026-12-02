"""A member's reminder of a task: set and cleared on their own row, carried on to
the next task of a repeating series, and told to them once when it comes due."""

import json
from datetime import UTC, datetime, timedelta

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import post_commit
from app.db.request_context import Unattributed
from app.db.session import set_rls_context
from app.models.platform.notification import Notification, NotificationType
from app.models.tenant.personal_item import PersonalItem
from app.services.guild_sweeps import each_guild
from app.services.notifications import task_reminder_scan
from app.testing import (
    create_task,
    drain_notices,
    guild_of,
    route_session_to_guild,
    set_notification_prefs,
)


async def _rows(session: AsyncSession, guild_id: int) -> list[PersonalItem]:
    # A repeat's reminders move once its request commits.
    await post_commit.settle_all()
    await route_session_to_guild(session, guild_id)
    return list(
        (
            await session.exec(
                select(PersonalItem)
                .where(col(PersonalItem.remind_at).is_not(None))
                .order_by(col(PersonalItem.entity_id))
            )
        ).all()
    )


async def _sweep(session: AsyncSession, now: datetime) -> None:
    await set_rls_context(session, Unattributed())
    await each_guild([], name="test", scans=[task_reminder_scan(now=now)])
    await drain_notices()


async def _reminders(session: AsyncSession, user_id: int) -> list[Notification]:
    await set_rls_context(session, Unattributed())
    return list(
        (
            await session.exec(
                select(Notification).where(
                    Notification.user_id == user_id,
                    Notification.type == NotificationType.task_reminder,
                )
            )
        ).all()
    )


async def _set(client, a, task_id: int, remind_at: datetime) -> dict:
    response = await client.put(
        a.g(f"/personal-items/reminder/task/{task_id}"),
        headers=a.headers,
        json={"remind_at": remind_at.isoformat()},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_reminder_is_set_moved_and_cleared(client, session, acting_user):
    """Only for a task the reader can open."""
    a = await acting_user(guild_role="member", initiative=True, project=True)
    task = await create_task(session, a.project)
    at = datetime(2026, 11, 2, 9, tzinfo=UTC)
    outsider = await acting_user(guild_role="member", guild=a.guild)
    response = await client.put(
        outsider.g(f"/personal-items/reminder/task/{task.id}"),
        headers=outsider.headers,
        json={"remind_at": at.isoformat()},
    )
    assert response.status_code == 404

    state = await _set(client, a, task.id, at)
    assert datetime.fromisoformat(state["remind_at"]) == at
    assert state["reminded_at"] is None

    later = at + timedelta(hours=2)
    await _set(client, a, task.id, later)
    response = await client.get(
        a.g(f"/personal-items/task/{task.id}"), headers=a.headers
    )
    assert datetime.fromisoformat(response.json()["remind_at"]) == later

    response = await client.delete(
        a.g(f"/personal-items/reminder/task/{task.id}"), headers=a.headers
    )
    assert response.status_code == 204
    # The reminder was all the row held, so the row goes with it.
    await route_session_to_guild(session, a.guild.id)
    assert (await session.exec(select(PersonalItem))).all() == []


async def _next(client, a) -> dict:
    conditions = json.dumps(
        [{"field": "project_id", "op": "eq", "value": a.project.id}]
    )
    response = await client.get(
        a.g(f"/tasks/?conditions={conditions}"), headers=a.headers
    )
    assert response.status_code == 200, response.text
    (current,) = [row for row in response.json()["items"] if row["recurrence"]]
    return current


async def test_a_repeating_task_carries_its_reminder_at_the_same_distance(
    client, session, acting_user
):
    """Completing or skipping moves the reminder on, unsent, and leaves the
    finished task's other marks; two moves at once are each followed."""
    a = await acting_user(guild_role="member", initiative=True, project=True)
    due = datetime(2026, 10, 5, 9, tzinfo=UTC)
    first = await create_task(
        session,
        a.project,
        start_date=due - timedelta(days=2),
        due_date=due,
        recurrence="RRULE:FREQ=WEEKLY",
    )
    # A day and a half before it is due, as the start date is two days before.
    await _set(client, a, first.id, due - timedelta(hours=36))
    response = await client.put(
        a.g(f"/personal-items/subscribe/task/{first.id}"), headers=a.headers
    )
    assert response.status_code == 200, response.text

    async def already_sent() -> None:
        # Already sent: the next task's is its own to send.
        (row,) = await _rows(session, a.guild.id)
        row.reminded_at = row.remind_at
        session.add(row)
        await session.commit()

    await already_sent()
    response = await client.patch(
        a.g(f"/tasks/{first.id}"), headers=a.headers, json={"status_category": "done"}
    )
    assert response.status_code == 200, response.text
    current = await _next(client, a)
    for weeks in (1, 2):
        next_due = datetime.fromisoformat(current["due_date"])
        assert next_due == due + timedelta(weeks=weeks)
        assert datetime.fromisoformat(current["start_date"]) == next_due - timedelta(
            days=2
        )
        (moved,) = await _rows(session, a.guild.id)
        assert moved.entity_id == current["id"]
        assert moved.remind_at == next_due - timedelta(hours=36)
        assert moved.reminded_at is None
        if weeks == 1:
            # The finished task keeps its other marks.
            kept = (
                await session.exec(
                    select(PersonalItem).where(PersonalItem.entity_id == first.id)
                )
            ).one()
            assert kept.subscribed_at is not None and kept.remind_at is None
            await already_sent()
            response = await client.post(
                a.g(f"/tasks/{current['id']}/skip"), headers=a.headers
            )
            assert response.status_code == 200, response.text
            current = response.json()

    # Both skips commit before either's move has run.
    for _ in range(2):
        response = await client.post(
            a.g(f"/tasks/{current['id']}/skip"), headers=a.headers
        )
        assert response.status_code == 200, response.text
    next_due = datetime.fromisoformat(response.json()["due_date"])
    assert next_due == due + timedelta(weeks=4)
    (moved,) = await _rows(session, a.guild.id)
    assert moved.entity_id == current["id"]
    assert moved.remind_at == next_due - timedelta(hours=36)


async def test_a_due_reminder_is_told_once(client, session, acting_user):
    """Once, and not for a finished task or with subscriptions switched off."""
    a = await acting_user(guild_role="member", initiative=True, project=True)
    task = await create_task(session, a.project, title="Water the plants")
    future = await create_task(session, a.project, title="Later")
    finished = await create_task(session, a.project, title="Done")
    quiet = await create_task(session, a.project, title="Quiet")
    now = datetime.now(UTC)
    await _set(client, a, task.id, now - timedelta(minutes=1))
    await _set(client, a, future.id, now + timedelta(hours=1))
    await _set(client, a, quiet.id, now + timedelta(hours=1))
    await _set(client, a, finished.id, now - timedelta(minutes=1))
    response = await client.patch(
        a.g(f"/tasks/{finished.id}"),
        headers=a.headers,
        json={"status_category": "done"},
    )
    assert response.status_code == 200, response.text

    await _sweep(session, now)
    await _sweep(session, now)

    (told,) = await _reminders(session, a.user.id)
    assert told.data["task_id"] == task.id
    rows = {row.entity_id: row for row in await _rows(session, guild_of(task))}
    assert rows[task.id].reminded_at is not None
    assert rows[future.id].reminded_at is None

    # Setting a sent reminder again arms it.
    await _set(client, a, task.id, now - timedelta(seconds=30))
    await _sweep(session, now)
    assert len(await _reminders(session, a.user.id)) == 2

    # A reminder is switched off with subscriptions.
    await _set(client, a, quiet.id, now - timedelta(minutes=1))
    await set_rls_context(session, Unattributed())
    await set_notification_prefs(
        session,
        a.user,
        {
            "categories": {
                "subscriptions": {
                    "in_app": False,
                    "email": False,
                    "push": False,
                    "desktop": False,
                }
            }
        },
    )
    await _sweep(session, now)
    assert len(await _reminders(session, a.user.id)) == 2
