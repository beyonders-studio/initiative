"""The DM settings, ignore list and permission endpoints.

The assertions worth keeping are the ones about what an account *cannot* learn:
that the permission endpoint answers identically whether or not the target
ignores the caller, and that the ignore list never answers the other direction.
"""

from sqlalchemy import text

from app.models.platform.guild import CommunityRole
from app.models.platform.user_dm_settings import DmPolicy
from app.models.platform.user_ignore import UserIgnore
from app.services.platform import rules
from app.testing import (
    create_guild,
    create_user,
)


async def _set_policy(session, user, policy: DmPolicy) -> None:
    await session.exec(
        text(
            "UPDATE public.user_dm_settings SET dm_policy = CAST(:p AS user_dm_policy) "
            "WHERE user_id = :u"
        ).bindparams(p=policy.value, u=user.id)
    )
    await session.commit()


async def _handle(session, user) -> dict:
    await session.refresh(user)
    return {"username": user.username, "discriminator": user.discriminator}


# ------------------------------------------------------------- dm-settings ---


async def test_settings_switch_communities_and_ask_an_age_only_where_checked(
    client, session, acting_user
):
    """Settings come back private, with every community switched on; one you
    are not in is refused. Raising the policy needs an age answer, staying
    private needs none, and with no age check the policy is raised unasked."""
    a = await acting_user(guild_role=CommunityRole.member)
    guild = a.guild
    other = await create_user(session)
    elsewhere = await create_guild(session, creator=other)
    await session.commit()

    response = await client.get("/api/v1/me/dm-settings", headers=a.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dm_policy"] == "private"
    assert [c["community_id"] for c in body["communities"]] == [guild.id]
    assert body["communities"][0]["enabled"] is True

    for enabled in (False, True):
        switched = await client.patch(
            "/api/v1/me/dm-settings",
            json={"communities": [{"community_id": guild.id, "enabled": enabled}]},
            headers=a.headers,
        )
        assert switched.status_code == 200, switched.text
        assert switched.json()["communities"][0]["enabled"] is enabled

    refused = await client.patch(
        "/api/v1/me/dm-settings",
        json={"communities": [{"community_id": elsewhere.id, "enabled": False}]},
        headers=a.headers,
    )
    assert refused.status_code == 422
    assert refused.json()["detail"] == "DM_NOT_A_MEMBER"

    a.user.age_confirmed_at = None
    session.add(a.user)
    await session.commit()
    response = await client.patch(
        "/api/v1/me/dm-settings", json={"dm_policy": "community"}, headers=a.headers
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "DM_AGE_CONFIRMATION_REQUIRED"
    read = await client.get("/api/v1/me/dm-settings", headers=a.headers)
    assert read.json()["age_answer_required"] is True
    response = await client.patch(
        "/api/v1/me/dm-settings", json={"dm_policy": "private"}, headers=a.headers
    )
    assert response.status_code == 200, response.text

    await rules.put(session, "community_directory_enabled", False)
    await rules.put(session, "community_age_gate_enabled", False)
    await session.commit()
    response = await client.patch(
        "/api/v1/me/dm-settings", json={"dm_policy": "community"}, headers=a.headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["age_answer_required"] is False


# ----------------------------------------------------------------- ignored ---


async def test_the_ignore_list_is_ones_own_and_never_answers_the_other_direction(
    client, session, acting_user
):
    """Ignoring is idempotent and reversible, by id or by handle, and never of
    yourself. The person ignored finds their own list empty, and nothing tells
    them."""
    a = await acting_user()
    target = await acting_user()

    for _ in range(2):
        assert (
            await client.put(f"/api/v1/me/ignored/{target.user.id}", headers=a.headers)
        ).status_code == 204

    listing = await client.get("/api/v1/me/ignored", headers=a.headers)
    assert listing.status_code == 200
    assert [row["user_id"] for row in listing.json()["items"]] == [target.user.id]
    assert listing.json()["total_count"] == 1
    theirs = await client.get("/api/v1/me/ignored", headers=target.headers)
    assert theirs.json()["items"] == []
    assert theirs.json()["total_count"] == 0

    assert (
        await client.delete(f"/api/v1/me/ignored/{target.user.id}", headers=a.headers)
    ).status_code == 204
    assert (await client.get("/api/v1/me/ignored", headers=a.headers)).json()[
        "total_count"
    ] == 0

    handle = await _handle(session, target.user)
    response = await client.post(
        "/api/v1/me/ignored",
        json={**handle, "username": handle["username"].upper()},
        headers=a.headers,
    )
    assert response.status_code == 204
    listing = await client.get("/api/v1/me/ignored", headers=a.headers)
    assert [row["user_id"] for row in listing.json()["items"]] == [target.user.id]

    missing = await client.post(
        "/api/v1/me/ignored",
        json={"username": "nobody-holds-this", "discriminator": 1},
        headers=a.headers,
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "DM_USER_NOT_FOUND"

    for refused in (
        await client.post(
            "/api/v1/me/ignored", json=await _handle(session, a.user), headers=a.headers
        ),
        await client.put(f"/api/v1/me/ignored/{a.user.id}", headers=a.headers),
    ):
        assert refused.status_code == 422
        assert refused.json()["detail"] == "DM_CANNOT_IGNORE_SELF"


# -------------------------------------------------------------- permission ---


async def _permission(client, headers, user_id: int) -> dict:
    """One person's answer from the bulk read."""
    response = await client.post(
        "/api/v1/me/dm-permissions", json={"user_ids": [user_id]}, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()["permissions"][str(user_id)]


async def test_permissions_answer_the_same_whether_or_not_you_are_ignored(
    client, session, acting_user
):
    """One request for a page of people, and the same two answers per person
    as asking about each alone. The oracle guard, end to end: same body, same
    status, before and after being ignored. A connection removed keeps a
    community channel."""
    ada = await acting_user(guild_role=CommunityRole.member)
    bram = await acting_user(guild_role=CommunityRole.member, guild=ada.guild)
    cleo = await acting_user(guild_role=CommunityRole.member, guild=ada.guild)
    await _set_policy(session, ada.user, DmPolicy.community)
    await _set_policy(session, bram.user, DmPolicy.private)
    await _set_policy(session, cleo.user, DmPolicy.community)

    assert await _permission(client, ada.headers, 99999999) == {
        "permission": "denied",
        "may_connect": False,
    }

    bulk = await client.post(
        "/api/v1/me/dm-permissions",
        json={"user_ids": [bram.user.id, cleo.user.id, ada.user.id]},
        headers=ada.headers,
    )
    assert bulk.status_code == 200, bulk.text
    answers = bulk.json()["permissions"]
    for other in (bram, cleo):
        assert answers[str(other.user.id)] == await _permission(
            client, ada.headers, other.user.id
        )
    # A private target is denied, and may still be asked to connect.
    assert answers[str(bram.user.id)] == {"permission": "denied", "may_connect": True}
    assert answers[str(cleo.user.id)]["permission"] == "may_request"
    # Nothing about yourself: every action on your own account is refused.
    assert str(ada.user.id) not in answers

    await _set_policy(session, bram.user, DmPolicy.community)
    before = await _permission(client, bram.headers, ada.user.id)
    assert before == {"permission": "may_request", "may_connect": True}
    session.add(UserIgnore(user_id=ada.user.id, ignored_user_id=bram.user.id))
    await session.commit()
    assert await _permission(client, bram.headers, ada.user.id) == before

    await client.post(
        "/api/v1/me/connections",
        json=await _handle(session, cleo.user),
        headers=ada.headers,
    )
    await client.post(
        f"/api/v1/me/connections/{ada.user.id}/accept", headers=cleo.headers
    )
    removed = await client.delete(
        f"/api/v1/me/connections/{cleo.user.id}", headers=ada.headers
    )
    assert removed.status_code == 204
    assert await _permission(client, ada.headers, cleo.user.id) == {
        "permission": "open",
        "may_connect": True,
    }


# ------------------------------------------------- connections & requests ---


async def test_a_connection_is_asked_by_handle_and_ignoring_runs_one_way(
    client, session, acting_user
):
    """A grant is listed as a person row, and a row draws the whole person.
    Accepting opens the channel. An unknown handle answers like an unreachable
    one: a 409 with a code and nothing else, so the endpoint is not a way to
    sweep the discriminator space. A request from an account you ignore is
    stored and never surfaced, while the one who ignores can still reach you:
    the pair of them pins the direction."""
    a = await acting_user()
    b = await acting_user()
    b.user.profile_decorations = {"frame": "core.gold"}
    session.add(b.user)
    await session.commit()

    response = await client.post(
        "/api/v1/me/connections", json=await _handle(session, b.user), headers=a.headers
    )
    assert response.status_code == 202, response.text
    assert response.json()["user_id"] == b.user.id
    assert response.json()["state"] == "pending"
    assert response.json()["outgoing"] is True
    incoming = await client.get("/api/v1/me/connections", headers=b.headers)
    assert [r["user_id"] for r in incoming.json()["incoming"]] == [a.user.id]
    listed = await client.get("/api/v1/me/connections", headers=a.headers)
    row = listed.json()["outgoing"][0]
    assert row["profile_decorations"]["frame"] == "core.gold"

    accepted = await client.post(
        f"/api/v1/me/connections/{a.user.id}/accept", headers=b.headers
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["state"] == "accepted"
    channels = await client.get("/api/v1/me/message-requests", headers=a.headers)
    assert [r["user_id"] for r in channels.json()["accepted"]] == [b.user.id]
    assert await _permission(client, a.headers, b.user.id) == {
        "permission": "open",
        "may_connect": True,
    }

    unreachable = await acting_user()
    unreachable.user.age_confirmed_at = None
    session.add(unreachable.user)
    await session.commit()
    missing = await client.post(
        "/api/v1/me/connections",
        json={"username": "nobodyhere", "discriminator": 9999},
        headers=a.headers,
    )
    refused = await client.post(
        "/api/v1/me/connections",
        json=await _handle(session, unreachable.user),
        headers=a.headers,
    )
    # The whole response, not just the status: an earlier version matched on
    # 409 alone and let two different detail codes through, which is the
    # difference between "cannot connect" and "that account is here".
    assert missing.status_code == refused.status_code == 409
    assert missing.json() == refused.json()

    ignored = await acting_user()
    ignoring = await acting_user()
    await client.put(f"/api/v1/me/ignored/{ignored.user.id}", headers=a.headers)
    await client.put(f"/api/v1/me/ignored/{a.user.id}", headers=ignoring.headers)
    for sender in (ignored, ignoring):
        sent = await client.post(
            "/api/v1/me/connections",
            json=await _handle(session, a.user),
            headers=sender.headers,
        )
        assert sent.status_code == 202, sent.text
    # A sender's own list shows their outgoing request.
    mine = await client.get("/api/v1/me/connections", headers=ignored.headers)
    assert [r["user_id"] for r in mine.json()["outgoing"]] == [a.user.id]

    theirs = await client.get("/api/v1/me/connections", headers=a.headers)
    assert [r["user_id"] for r in theirs.json()["incoming"]] == [ignoring.user.id]
