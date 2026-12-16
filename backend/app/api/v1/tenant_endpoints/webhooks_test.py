"""Webhook subscription endpoints.

These cover the three things registration decides:

* **Who may register one** — any guild member, because registering grants no
  access: delivery reads the change log as the creator, so a subscription's
  reach is its owner's reach.
* **Who may rewrite one** — the gates, same as the content it watches: the
  UPDATE policy is ``initiative_access(..., need_write=true)``, and authorship
  is not a gate in this app.
* **What a subscription may name** — event types and field names are checked
  against the capture vocabulary, so a typo is a 400 here rather than a
  subscription that looks healthy and never fires.
"""

from __future__ import annotations

import socket
from contextlib import contextmanager
from unittest.mock import patch

from app.db.request_context import SystemGuild
from app.models.platform.guild import CommunityRole

_WEBHOOK_HOST = "hooks.example.com"
# A public unicast IPv4 (example.com) with a real stream socket type/proto, so
# constructing a socket from the tuple is valid.
_FAKE_INFOS = [
    (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", 0))
]


@contextmanager
def _mock_public_dns():
    """Resolve the webhook host to a fixed public IP without hitting the network.

    The patch target is the shared ``socket`` module, so a blanket
    ``return_value`` would also answer asyncpg's own ``getaddrinfo`` for the DB
    host mid-request — feeding it a bogus address (and a ``type=0`` tuple that
    ``socket.socket`` rejects). Scope the fake to the webhook host and pass every
    other lookup through to the real resolver.
    """
    real_getaddrinfo = socket.getaddrinfo

    def fake(host, *args, **kwargs):
        if host == _WEBHOOK_HOST:
            return _FAKE_INFOS
        return real_getaddrinfo(host, *args, **kwargs)

    with patch("app.services.webhook_target_url.socket.getaddrinfo", side_effect=fake):
        yield


def _url(guild_id: int, suffix: str = "") -> str:
    return f"/api/v1/c/{guild_id}/webhooks/subscriptions{suffix}"


def _body(**overrides) -> dict:
    payload = {
        "target_url": f"https://{_WEBHOOK_HOST}/in",
        "event_types": ["tasks.created"],
    }
    payload.update(overrides)
    return payload


async def test_a_member_registers_a_subscription_its_initiative_reaches(
    client, acting_user, session
):
    """No special permission: what the target receives is capped by the
    creator's own access at delivery time, so registering grants nothing.

    It is that initiative's integration config, not the private note of
    whoever typed the URL — a co-member reaches it like any other content, and
    the hard isolation boundary keeps it from everyone else. Authorship is not
    a gate either: the UPDATE policy is the same
    ``initiative_access(..., need_write=true)`` that governs the content, and a
    guild admin may rewrite any of them.

    Each subscription names the guild and its creator by references of its
    own, which the create, a patch and the list all give the same, and its
    dead-letter count is visible on every read."""
    from sqlalchemy import text as sa_text

    from app.db.session import set_rls_context

    a = await acting_user(guild_role=CommunityRole.member, initiative=True)

    with _mock_public_dns():
        first = await client.post(
            _url(a.guild.id),
            json=_body(initiative_id=a.initiative.id),
            headers=a.headers,
        )
        second = await client.post(
            _url(a.guild.id),
            json=_body(initiative_id=a.initiative.id),
            headers=a.headers,
        )
        patched = await client.patch(
            _url(a.guild.id, f"/{first.json()['id']}"),
            json={"active": False},
            headers=a.headers,
        )

    assert first.status_code == 201, first.text
    body = first.json()
    assert body["event_types"] == ["tasks.created"]
    # The secret is returned exactly once, here.
    assert body["hmac_secret"]
    assert body["dead_letter_count"] == 0
    # A row id would be the same value everywhere, and every receiver would
    # hold it; the reference is this subscription's own.
    assert body["community_ref"].startswith("gweb_")
    assert body["created_by_ref"].startswith("uweb_")
    assert "guild_id" not in body
    assert "created_by" not in body
    assert str(a.guild.id) != body["community_ref"]
    assert first.json()["community_ref"] != second.json()["community_ref"]
    assert first.json()["created_by_ref"] != second.json()["created_by_ref"]
    assert patched.json()["community_ref"] == body["community_ref"]

    listing = await client.get(_url(a.guild.id), headers=a.headers)
    assert listing.status_code == 200
    assert all("hmac_secret" not in row for row in listing.json()["items"])
    listed = {
        row["id"]: (row["community_ref"], row["created_by_ref"])
        for row in listing.json()["items"]
    }
    for created in (first.json(), second.json()):
        assert listed[created["id"]] == (
            created["community_ref"],
            created["created_by_ref"],
        )

    mate = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    listing = await client.get(_url(a.guild.id), headers=mate.headers)
    assert listing.status_code == 200
    assert len(listing.json()["items"]) == 2
    listing = await client.get(_url(a.guild.id), headers=outsider.headers)
    assert listing.status_code == 200
    assert listing.json()["items"] == []

    for actor, active in ((mate, False), (admin, True)):
        response = await client.patch(
            _url(a.guild.id, f"/{second.json()['id']}"),
            json={"active": active},
            headers=actor.headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["active"] is active

    # The signal a broken target needs: a nonzero count where an endlessly
    # retried, invisible failure used to be the only outcome.
    subscription_id = body["id"]
    await set_rls_context(session, SystemGuild(a.guild.id))
    await session.exec(
        sa_text(
            "INSERT INTO webhook_deliveries "
            "  (subscription_id, txn_id, attempts, dead_lettered_at) "
            "VALUES (:sid, 999999, 7, now())"
        ).bindparams(sid=subscription_id)
    )
    await session.commit()

    listing = await client.get(_url(a.guild.id), headers=a.headers)
    assert listing.status_code == 200
    (row,) = [r for r in listing.json()["items"] if r["id"] == subscription_id]
    assert row["dead_letter_count"] == 1


async def test_what_a_subscription_names_is_checked_on_create_and_every_patch(
    client, acting_user
):
    """Event types, field names and the target are checked on the way in, so
    a typo is a 400 rather than a subscription that never fires. A patch is
    judged by the row it produces, not the patch alone: a fields-only change
    is checked against the stored events, narrowing the events re-checks the
    stored fields, and the row is locked for the check, so two complementary
    patches cannot land a pair that matches nothing."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)

    response = await client.post(
        _url(a.guild.id),
        json=_body(initiative_id=a.initiative.id, target_url="https://127.0.0.1/hook"),
        headers=a.headers,
    )
    assert response.status_code == 400
    assert response.json()["code"] in {
        "WEBHOOK_PRIVATE_TARGET_URL",
        "WEBHOOK_INVALID_TARGET_URL",
    }

    with _mock_public_dns():
        response = await client.post(
            _url(a.guild.id),
            json=_body(
                initiative_id=a.initiative.id,
                target_url=f"https://user:pw@{_WEBHOOK_HOST}/in",
            ),
            headers=a.headers,
        )
        assert response.status_code == 400
        assert response.json()["code"] == "WEBHOOK_INVALID_TARGET_URL"

        response = await client.post(
            _url(a.guild.id),
            json=_body(
                initiative_id=a.initiative.id,
                event_types=["tasks.updated"],
                fields=["not_a_column"],
            ),
            headers=a.headers,
        )
        assert response.status_code == 400
        assert response.json()["code"] == "WEBHOOK_UNKNOWN_FIELD"

        # ``tags`` is not a column on tasks — a row in ``task_tags`` reports as
        # ``tasks.updated`` with ``changed: ['tags']``, so it has to be nameable.
        response = await client.post(
            _url(a.guild.id),
            json=_body(
                initiative_id=a.initiative.id,
                event_types=["tasks.updated"],
                fields=["tags", "task_status_id"],
            ),
            headers=a.headers,
        )
        assert response.status_code == 201, response.text
        assert sorted(response.json()["fields"]) == ["tags", "task_status_id"]

        fields_only = await client.post(
            _url(a.guild.id),
            json=_body(initiative_id=a.initiative.id, event_types=["tasks.updated"]),
            headers=a.headers,
        )
        narrowed = await client.post(
            _url(a.guild.id),
            json=_body(
                initiative_id=a.initiative.id,
                event_types=["tasks.updated"],
                fields=["task_status_id"],
            ),
            headers=a.headers,
        )
        complementary = await client.post(
            _url(a.guild.id),
            json=_body(
                initiative_id=a.initiative.id,
                event_types=["tasks.updated"],
                # A field both resources report, so the first patch below is
                # valid against the row it reads.
                fields=["tags"],
            ),
            headers=a.headers,
        )

    response = await client.patch(
        _url(a.guild.id, f"/{fields_only.json()['id']}"),
        json={"fields": ["task_status_id"]},
        headers=a.headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["fields"] == ["task_status_id"]

    response = await client.patch(
        _url(a.guild.id, f"/{narrowed.json()['id']}"),
        json={"event_types": ["files.updated"]},
        headers=a.headers,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "WEBHOOK_UNKNOWN_FIELD"

    path = _url(a.guild.id, f"/{complementary.json()['id']}")
    first = await client.patch(
        path, json={"event_types": ["files.updated"]}, headers=a.headers
    )
    assert first.status_code == 200, first.text
    second = await client.patch(
        path, json={"fields": ["task_status_id"]}, headers=a.headers
    )
    assert second.status_code == 400, (
        "a task column was accepted onto a files-only subscription — the "
        "second patch was judged against the events it replaced"
    )
    assert second.json()["code"] == "WEBHOOK_UNKNOWN_FIELD"


async def test_a_guild_wide_subscription_is_its_guilds_admins_alone(
    client, acting_user, session, monkeypatch
):
    """Naming no initiative means it reports across all of them, so reaching it
    is guild-admin authority — the ordinary NULL answer would admit any member.
    Another guild's admin does not find it, and a rewrite of one deleted by
    somebody else before it is named answers that it is not there rather than
    failing."""
    from sqlalchemy import text

    from app.services.tenant import webhook_refs

    admin = await acting_user(guild_role=CommunityRole.admin)
    with _mock_public_dns():
        created = await client.post(
            _url(admin.guild.id), json=_body(), headers=admin.headers
        )
    assert created.status_code == 201, created.text
    subscription_id, guild_id = created.json()["id"], admin.guild.id

    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    listing = await client.get(_url(guild_id), headers=member.headers)
    assert listing.status_code == 200
    assert listing.json()["items"] == [], (
        "a guild-wide subscription was listed to an ordinary member, disclosing "
        "a target URL that reports across every initiative"
    )
    own = await client.get(_url(guild_id), headers=admin.headers)
    assert len(own.json()["items"]) == 1

    other = await acting_user(guild_role=CommunityRole.admin)
    response = await client.delete(
        _url(other.guild.id, f"/{subscription_id}"), headers=other.headers
    )
    assert response.status_code == 404

    names_for_subscribers = webhook_refs.names_for_subscribers

    async def deleted_first(**kwargs):
        await session.exec(
            text(
                f'DELETE FROM "guild_{guild_id}".webhook_subscriptions WHERE id = :id'
            ),
            params={"id": subscription_id},
        )
        await session.commit()
        return await names_for_subscribers(**kwargs)

    monkeypatch.setattr(webhook_refs, "names_for_subscribers", deleted_first)
    response = await client.patch(
        _url(guild_id, f"/{subscription_id}"),
        json={"active": False},
        headers=admin.headers,
    )
    assert response.status_code == 404
    assert response.json()["code"] == "WEBHOOK_SUBSCRIPTION_NOT_FOUND"
