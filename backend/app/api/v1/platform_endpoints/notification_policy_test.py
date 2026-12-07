"""The two surfaces that decide what a notification leaves the app carrying.

One is the operator's, on Platform → Security, and binds the whole deployment.
The other is a community's own seat, and narrows its half of the same three
questions. The tests below cover who may reach each of them, that the stricter
answer is what the community's page is told, and the one thing switching push
off promises beyond silence: the deployment stops holding device tokens and
declines new ones.
"""

from sqlmodel import select

from app.models.platform.guild import CommunityRole
from app.models.platform.push_token import PushToken
from app.models.platform.user import UserRole
from app.services.platform import notification_policy, push_tokens, rules
from app.testing import (
    create_guild,
    create_user,
    get_auth_headers,
    guild_administration,
)

PLATFORM = "/api/v1/settings/notifications"


def _settings(guild_id: int) -> str:
    return f"/api/v1/communities/{guild_id}/auth-settings"


def _all(**overrides: bool) -> dict:
    body = {
        "push_notifications_enabled": True,
        "email_notifications_enabled": True,
        "redact_notification_content": False,
    }
    body.update(overrides)
    return body


async def test_the_owner_sets_the_deployments_answers_and_push_off_drops_tokens(
    client, session
) -> None:
    """Only the owner reaches the deployment's answers. A fresh deployment
    restricts nothing, so an upgrade asks nothing of anybody it was not
    already asking. The owner's answers stick. Only the push switch drops the
    device tokens, since the other two are about wording and mail; while it is
    off new ones are declined, and a device registers again once it is back
    on."""
    owner = await create_user(
        session, email="sets-notify@example.com", role=UserRole.owner
    )
    headers = get_auth_headers(owner)
    member = await create_user(session, email="member-notify@example.com")
    member_headers = get_auth_headers(member)

    assert (await client.get(PLATFORM, headers=member_headers)).status_code == 403
    assert (
        await client.put(PLATFORM, json=_all(), headers=member_headers)
    ).status_code == 403

    body = (await client.get(PLATFORM, headers=headers)).json()
    assert body["push_notifications_enabled"] is True
    assert body["email_notifications_enabled"] is True
    assert body["redact_notification_content"] is False

    await push_tokens.register_push_token(
        session=session,
        user_id=owner.id,
        push_token="a-device",
        platform="android",
    )
    assert len((await session.exec(select(PushToken))).all()) == 1

    response = await client.put(
        PLATFORM,
        json=_all(email_notifications_enabled=False, redact_notification_content=True),
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert len((await session.exec(select(PushToken))).all()) == 1

    off = await client.put(
        PLATFORM,
        json=_all(
            push_notifications_enabled=False,
            email_notifications_enabled=False,
            redact_notification_content=True,
        ),
        headers=headers,
    )
    assert off.status_code == 200, off.text
    assert off.json()["push_notifications_enabled"] is False
    read = (await client.get(PLATFORM, headers=headers)).json()
    assert read["push_notifications_enabled"] is False
    assert read["email_notifications_enabled"] is False
    assert read["redact_notification_content"] is True
    assert (await session.exec(select(PushToken))).all() == []

    declined = await client.post(
        "/api/v1/push/register",
        json={"push_token": "another-device", "platform": "android"},
        headers=headers,
    )
    assert declined.status_code == 403
    assert declined.json()["detail"] == "PUSH_NOTIFICATIONS_DISABLED"

    back_on = await client.put(PLATFORM, json=_all(), headers=headers)
    assert back_on.status_code == 200
    accepted = await client.post(
        "/api/v1/push/register",
        json={"push_token": "another-device", "platform": "android"},
        headers=headers,
    )
    assert accepted.status_code == 200


async def test_a_community_narrows_its_own_answers_and_is_told_the_deployments(
    client, session, acting_user
) -> None:
    """The community's page is told what the deployment already asks, so a
    switch with nothing to add says so, while the community's own answers
    stay as it set them. The seat sets them, redacting everything or only the
    initiatives it chose among its own, they apply while the community holds
    the ``restrictions`` option, and they reach no other community."""
    seat = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
    await guild_administration(session, seat.guild, auth_options=["restrictions"])
    elsewhere = await create_guild(session)

    await rules.put(session, "push_notifications_enabled", False)
    await rules.put(session, "redact_notification_content", True)
    await session.commit()

    body = (await client.get(_settings(seat.guild.id), headers=seat.headers)).json()
    assert body["push_allowed_by_platform"] is False
    assert body["email_allowed_by_platform"] is True
    assert body["redacted_by_platform"] is True
    # The stricter of the pair is what binds when a notification is sent.
    assert body["allow_push_notifications"] is True
    assert body["redact_notification_content"] is False

    await rules.put(session, "push_notifications_enabled", True)
    await rules.put(session, "redact_notification_content", False)
    await session.commit()

    written = await client.patch(
        _settings(seat.guild.id),
        json={
            "allow_push_notifications": False,
            "allow_email_notifications": True,
            "redact_notification_content": True,
        },
        headers=seat.headers,
    )
    assert written.status_code == 200, written.text
    body = written.json()
    assert body["allow_push_notifications"] is False
    assert body["redact_notification_content"] is True
    stored = (await rules.community_values(session, [seat.guild.id], applied=False))[
        seat.guild.id
    ]
    assert stored["allow_push_notifications"] is False
    assert stored["redact_notification_content"] is True
    resolved = await notification_policy.resolve(session, seat.guild.id)
    assert (resolved.push, resolved.redact) == (False, True)

    written = await client.patch(
        _settings(seat.guild.id),
        json={
            "redact_notification_content": False,
            "redact_notification_initiatives": [seat.initiative.id, 10_000_000],
            "redact_community_notices": True,
        },
        headers=seat.headers,
    )
    assert written.status_code == 200, written.text
    body = written.json()
    assert body["redact_notification_initiatives"] == [seat.initiative.id]
    assert body["redact_community_notices"] is True
    resolved = await notification_policy.resolve(session, seat.guild.id)
    assert resolved.at(seat.initiative.id, "project").redact is True
    assert resolved.at(None, None).redact is True
    assert resolved.at(None, "calendar").redact is False

    stored = (await rules.community_values(session, [elsewhere.id], applied=False))[
        elsewhere.id
    ]
    assert stored["allow_push_notifications"] is True
    assert stored["allow_email_notifications"] is True
    assert stored["redact_notification_content"] is False
    assert await notification_policy.resolve(session, elsewhere.id) == (
        notification_policy.UNRESTRICTED
    )
    assert await notification_policy.resolve(session, None) == (
        notification_policy.UNRESTRICTED
    )

    await guild_administration(session, seat.guild, auth_options=[])
    assert await notification_policy.resolve(
        session, seat.guild.id
    ) == await notification_policy.resolve(session, None)
