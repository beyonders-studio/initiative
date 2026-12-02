"""Sending somebody something, end to end: who hears, and what the line names."""

from sqlmodel import select

from app.models.platform.guild import CommunityRole
from app.models.platform.notification import Notification, NotificationType
from app.models.tenant.share_request import ShareRequest
from app.testing import create_file, create_resource_grant
from app.testing.notices import drain_notices


async def _lines(client, actor, entity_id: int | None = None) -> list[dict]:
    """The recipient's sent lines, as their bell reads them; those about
    ``entity_id`` when one is given."""
    await drain_notices()
    response = await client.get("/api/v1/notifications/", headers=actor.headers)
    assert response.status_code == 200, response.text
    return [
        n
        for n in response.json()["notifications"]
        if n["type"] == NotificationType.item_sent.value
        and entity_id in (None, n["data"]["entity_id"])
    ]


async def test_who_is_sent_a_file_and_what_their_line_names(
    client, session, acting_user
):
    """Somebody who can open it is sent it with the note. Only somebody who
    may share it lets anyone in. Somebody in its initiative who cannot open it
    is told the kind and the sender, never the name, and may ask; the sender
    lets them in and answers what they asked, in one line. Nobody outside its
    initiative is sent it."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    other = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    elsewhere = await acting_user(
        guild_role=CommunityRole.member, guild=owner.guild, initiative=True
    )

    file = await create_file(session, owner.initiative, owner.user, name="Budget")
    file_id = file.id
    await create_resource_grant(session, file, user=member.user)
    sent = await client.post(
        owner.g("/sends/"),
        json={
            "kind": "file",
            "entity_id": file_id,
            "user_ids": [member.user.id, owner.user.id],
            "note": "For Thursday",
        },
        headers=owner.headers,
    )
    assert sent.status_code == 200, sent.text
    assert sent.json() == {"sent": [member.user.id], "let_in": [], "may_ask": []}
    (line,) = await _lines(client, member, file_id)
    assert line["data"]["note"] == "For Thursday"
    assert line["data"]["entity_name"] == "Budget"

    sent = await client.post(
        member.g("/sends/"),
        json={
            "kind": "file",
            "entity_id": file_id,
            "user_ids": [other.user.id],
            "level": "write",
        },
        headers=member.headers,
    )
    assert sent.status_code == 403
    assert not await _lines(client, other)

    unopened = await create_file(session, owner.initiative, owner.user, name="Budget")
    unopened_id = unopened.id
    sent = await client.post(
        owner.g("/sends/"),
        json={"kind": "file", "entity_id": unopened_id, "user_ids": [member.user.id]},
        headers=owner.headers,
    )
    assert sent.json() == {"sent": [], "let_in": [], "may_ask": [member.user.id]}
    (line,) = await _lines(client, member, unopened_id)
    # The kind and the sender, never the name.
    assert line["data"]["entity_type"] == "file"
    assert not line["data"].get("entity_name")
    assert (
        await client.get(owner.g(f"/files/{unopened_id}"), headers=member.headers)
    ).status_code in (403, 404)

    asked_for = await create_file(session, owner.initiative, owner.user, name="Budget")
    asked_id = asked_for.id
    await client.post(
        member.g("/share-requests/"),
        json={"resource_type": "file", "resource_id": asked_id},
        headers=member.headers,
    )
    sent = await client.post(
        owner.g("/sends/"),
        json={
            "kind": "file",
            "entity_id": asked_id,
            "user_ids": [member.user.id],
            "level": "read",
        },
        headers=owner.headers,
    )
    assert sent.json() == {
        "sent": [member.user.id],
        "let_in": [member.user.id],
        "may_ask": [],
    }
    assert (
        await client.get(owner.g(f"/files/{asked_id}"), headers=member.headers)
    ).status_code == 200
    (request,) = (
        await session.exec(
            select(ShareRequest).where(ShareRequest.resource_id == asked_id)
        )
    ).all()
    assert request.status == "approved"
    # One line: the send's, not a grant's beside it.
    (line,) = await _lines(client, member, asked_id)
    assert line["data"]["entity_name"] == "Budget"
    await drain_notices()
    assert not (
        await session.exec(
            select(Notification).where(
                Notification.user_id == member.user.id,
                Notification.type == NotificationType.share_granted,
            )
        )
    ).all()

    sent = await client.post(
        owner.g("/sends/"),
        json={
            "kind": "file",
            "entity_id": file_id,
            "user_ids": [elsewhere.user.id],
            "level": "read",
        },
        headers=owner.headers,
    )
    assert sent.status_code == 404
    assert sent.json()["detail"] == "SEND_NOT_IN_INITIATIVE"
    assert not await _lines(client, elsewhere)
