"""What a phone's home-screen widgets read: a Home widget's content as a scene,
from every community whose notifications may reach the phone."""

import uuid
from datetime import UTC, datetime, timedelta

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import INSTALL_HEADER
from app.models.platform.guild import CommunityRole
from app.models.platform.user import User
from app.services.platform import rules
from app.testing import (
    create_guild,
    create_guild_membership,
    create_initiative,
    create_project,
    create_task,
)


async def _device_key(client: AsyncClient, user: User) -> dict[str, str]:
    """The key a phone's widgets read with: signed in as the app, made by it."""
    app = {
        "Origin": "https://studio.beyonders.initiative",
        INSTALL_HEADER: str(uuid.uuid4()),
    }
    signed_in = await client.post(
        "/api/v1/auth/token",
        data={
            "username": user.seeded_address,
            "password": "testpassword123",
            "device_name": "phone",
        },
        headers=app,
    )
    phone = app | {"Authorization": f"Bearer {signed_in.json()['access_token']}"}
    made = await client.post(
        "/api/v1/me/api-keys",
        headers=phone,
        json={"name": "Phone widgets", "device": True},
    )
    assert made.status_code == 201, made.text
    return {"Authorization": f"Bearer {made.json()['secret']}"}


async def test_a_widget_shows_nothing_notifications_keep_off_the_phone(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Coming up reads every community the reader is in, each card opening its
    item. A community that redacts what it chose leaves those items out; one
    that redacts everything, or keeps notifications off phones, drops out; a
    deployment that keeps them off phones turns every widget off."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    here = await create_task(
        session, a.project, title="Pack the tent", assignees=[a.user], due_date=tomorrow
    )
    other = await create_guild(session, creator=a.user)
    await create_guild_membership(
        session, user=a.user, guild=other, role=CommunityRole.admin
    )
    chosen = await create_initiative(session, other, a.user)
    await create_task(
        session,
        await create_project(session, chosen, a.user),
        title="Book the van",
        assignees=[a.user],
        due_date=tomorrow,
    )
    await create_task(
        session,
        await create_project(
            session, await create_initiative(session, other, a.user), a.user
        ),
        title="Fuel the van",
        assignees=[a.user],
        due_date=tomorrow,
    )
    key = await _device_key(client, a.user)

    async def scene() -> dict:
        response = await client.get("/api/v1/me/widgets/comingUp?days=3", headers=key)
        assert response.status_code == 200, response.text
        return response.json()["scene"]

    shown = await scene()
    assert sorted(card["title"] for card in shown["items"]) == [
        "Book the van",
        "Fuel the van",
        "Pack the tent",
    ]
    assert {"community_id": a.guild.id, "kind": "task", "id": here.id} in [
        card["open"] for card in shown["items"]
    ]

    await rules.put_initiatives(
        session, other.id, "redact_notification_content", frozenset({chosen.id})
    )
    await session.commit()
    assert sorted(card["title"] for card in (await scene())["items"]) == [
        "Fuel the van",
        "Pack the tent",
    ]

    await rules.put(session, "redact_notification_content", True, guild_id=other.id)
    await session.commit()
    assert [card["title"] for card in (await scene())["items"]] == ["Pack the tent"]

    await rules.put(session, "allow_push_notifications", False, guild_id=a.guild.id)
    await session.commit()
    assert await scene() == {
        "kind": "empty",
        "message": "Nothing coming up in the next 3 days.",
    }

    await rules.put(session, "push_notifications_enabled", False)
    await session.commit()
    assert await scene() == {
        "kind": "empty",
        "message": "Phone widgets are off on this server.",
    }


async def test_focus_keeps_its_pins_and_counts_each_task_once(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A pin names a task in one community, whatever shares its number in
    another, and a pinned task the horizons reach too is counted once."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    here = await create_task(
        session, a.project, title="Pack the tent", assignees=[a.user]
    )
    other = await create_guild(session, creator=a.user)
    await create_guild_membership(
        session, user=a.user, guild=other, role=CommunityRole.admin
    )
    project = await create_project(
        session, await create_initiative(session, other, a.user), a.user
    )
    await create_task(
        session, project, id=here.id, title="Book the van", assignees=[a.user]
    )
    key = await _device_key(client, a.user)

    response = await client.get(
        f"/api/v1/me/widgets/focus?limit=1&pins={other.id}:{here.id}", headers=key
    )
    assert response.status_code == 200, response.text
    shown = response.json()["scene"]
    assert [card["title"] for card in shown["items"]] == ["Book the van"]
    assert shown["total"] == 2
