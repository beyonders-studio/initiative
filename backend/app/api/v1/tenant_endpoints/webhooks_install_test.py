"""The webhook subscription routes an installed plug-in calls.

An install registers subscriptions as its community, naming no person. Each
event type it names needs the read scope of its tool, a token narrowed to one
initiative registers for that initiative only, and a community-wide
subscription needs a token that is not narrowed. It rewrites and removes only
the subscriptions it registered.
"""

from __future__ import annotations

import socket
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

from sqlmodel import select

from app.core.audit_events import AuditEventType
from app.core.messages import PluginMessages, WebhookSubscriptionMessages
from app.models.tenant._mixins import ActorKind
from app.models.tenant.webhook_subscription import WebhookSubscription
from app.services.marketplace import plugin_refs
from app.testing import (
    COUNTERS_UID,
    create_guild_plugin,
    emitted,
    install_tool_plugin,
    route_session_to_guild,
)
from app.testing.plugin_clients import (
    CLIENT,
    assert_names_nobody,
    install_headers,
    install_plugin,
    lift_person_and_guild_ids,
)

_WEBHOOK_HOST = "hooks.example.com"
_FAKE_INFOS = [
    (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", 0))
]


@contextmanager
def _mock_public_dns():
    """Resolve the webhook host to a fixed public address, and pass every other
    lookup through to the real resolver."""
    real_getaddrinfo = socket.getaddrinfo

    def fake(host, *args, **kwargs):
        if host == _WEBHOOK_HOST:
            return _FAKE_INFOS
        return real_getaddrinfo(host, *args, **kwargs)

    with patch("app.services.webhook_target_url.socket.getaddrinfo", side_effect=fake):
        yield


def _url(guild_id: int, suffix: str = "") -> str:
    return f"/api/v1/c/{guild_id}/webhooks/subscriptions{suffix}"


def _body(**overrides: Any) -> dict:
    return {
        "target_url": f"https://{_WEBHOOK_HOST}/in",
        "event_types": ["files.created"],
        **overrides,
    }


async def _subscribe(client: Any, installed: Any, headers: dict, **body: Any) -> Any:
    with _mock_public_dns():
        return await client.post(
            _url(installed.guild.id), headers=headers, json=_body(**body)
        )


async def _row(session: Any, guild_id: int, subscription_id: int) -> Any:
    await route_session_to_guild(session, guild_id)
    return (
        await session.exec(
            select(WebhookSubscription).where(WebhookSubscription.id == subscription_id)
        )
    ).one_or_none()


def test_the_plugin_api_publishes_the_scope_each_event_type_asks():
    """What the service asks of each event type an install names is what the
    plug-in API publishes, so a client can ask it before sending: the read
    scope of its resource, a tool plug-in's kind's own tool scope, and nothing
    for an event no scope reaches. Removing names no event types."""
    from app.core import webhook_events
    from app.main import plugin_openapi

    operations = {
        operation["operationId"]: operation["x-plugin-scope"]
        for item in plugin_openapi()["paths"].values()
        for operation in item.values()
    }
    for name in ("create_subscription", "update_subscription"):
        declared = operations[name]
        assert (declared["each"], declared["tools"]) == ("event_types", "read")
        for event_type in webhook_events.event_types():
            asked = webhook_events.read_scope_for(event_type)
            resource = event_type.rpartition(".")[0]
            assert declared["scopes"].get(resource) == (
                f"{asked}:read" if asked else None
            ), event_type
    assert declared["scopes"]["calendar_events"] == "calendars:read"
    assert "each" not in operations["delete_subscription"]


async def test_an_install_subscribes_to_what_its_scopes_read_where_it_is_placed(
    client, session, acting_user, role_session, capfd
):
    """Each event type needs the read scope of its tool, as the seat granted
    it whatever the token asks for; the install subscribes only in an
    initiative it is placed in, a token narrowed to one initiative registers
    for that initiative only, and a community-wide subscription needs a token
    that is not narrowed. An unknown event type is still a 400, and listing
    stays with people."""
    await lift_person_and_guild_ids(session)
    installed = await install_plugin(
        session, acting_user, role_session, granted=["files:read"]
    )
    headers = install_headers(installed, ["files:read"])

    # The token asks for more than the seat granted; the grant is what holds.
    asks_more = install_headers(installed, ["files:read", "projects:read"])
    for event_types in (["tasks.created"], ["files.created", "tasks.updated"]):
        response = await _subscribe(
            client,
            installed,
            asks_more,
            initiative_id=installed.placed.id,
            event_types=event_types,
        )
        assert response.status_code == 403, (event_types, response.text)
        assert response.json()["detail"] == PluginMessages.SCOPE_REQUIRED
    await route_session_to_guild(session, installed.guild.id)
    assert (await session.exec(select(WebhookSubscription))).all() == []

    response = await _subscribe(
        client, installed, headers, initiative_id=installed.unplaced.id
    )
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == PluginMessages.SCOPE_REQUIRED

    response = await _subscribe(
        client,
        installed,
        headers,
        initiative_id=installed.placed.id,
        event_types=["files.renamed"],
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == WebhookSubscriptionMessages.UNKNOWN_EVENT_TYPE

    narrowed = install_headers(
        installed, ["files:read"], initiative_id=installed.placed.id
    )
    community_wide = await _subscribe(client, installed, narrowed)
    assert community_wide.status_code == 403, community_wide.text
    assert community_wide.json()["detail"] == PluginMessages.SCOPE_REQUIRED
    own = await _subscribe(
        client, installed, narrowed, initiative_id=installed.placed.id
    )
    assert own.status_code == 201, own.text
    # The same community-wide request on a token that is not narrowed.
    wide = await _subscribe(client, installed, headers)
    assert wide.status_code == 201, wide.text
    assert wide.json()["initiative_id"] is None

    capfd.readouterr()
    response = await _subscribe(
        client,
        installed,
        headers,
        initiative_id=installed.placed.id,
        event_types=["files.created", "files.updated"],
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert isinstance(body["community_ref"], str)
    assert body["created_by_ref"] is None
    assert body["hmac_secret"]
    assert_names_nobody(response.text, [installed.seat.user.id, installed.guild.id])
    # The same name every other response to this install gives its community.
    assert body["community_ref"] == await plugin_refs.ensure_plugin_guild_ref(
        guild_id=installed.guild.id, public_id=installed.public_id
    )

    row = await _row(session, installed.guild.id, body["id"])
    assert row.plugin_install_id == installed.plugin.id
    assert (row.created_by, row.created_by_kind) == (
        installed.plugin.id,
        ActorKind.plugin,
    )
    assert row.initiative_id == installed.placed.id

    (line,) = emitted(capfd, AuditEventType.WEBHOOK_CREATED)
    assert line["actor_user_id"] is None
    assert line["detail"]["plugin_install_id"] == installed.plugin.id
    assert line["context"]["plugin"] == CLIENT
    assert line["context"]["install_id"] == installed.plugin.id

    listed = await client.get(_url(installed.guild.id), headers=headers)
    assert listed.status_code == 401, listed.text


async def test_an_install_subscribes_to_a_tool_plugins_rows_by_their_kinds(
    client, session, acting_user, role_session
):
    """A tool plug-in's tool and its items are subscribed to by their kinds,
    once the community has the tool, with the tool's read scope, and filtered
    by the fields their rows have. A token hears only the scopes it carries."""
    group, counter = (
        f"{key}.{COUNTERS_UID.lower()}" for key in ("counter_group", "counter")
    )
    read = f"{group}:read"
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=[read, "files:read"],
        requested=[read, "files:read"],
    )
    events = [f"{group}.created", f"{counter}.updated", f"{counter}.deleted"]

    async def subscribe(scopes: list[str], **body: Any) -> Any:
        return await _subscribe(
            client,
            installed,
            install_headers(installed, scopes),
            initiative_id=installed.placed.id,
            event_types=events,
            **body,
        )

    # Its kinds name nothing in a community without the tool.
    response = await subscribe([read])
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == WebhookSubscriptionMessages.UNKNOWN_EVENT_TYPE

    await install_tool_plugin(client, session, installed.seat)
    response = await subscribe([read], fields=["count", "archived_at"])
    assert response.status_code == 201, response.text
    assert response.json()["event_types"] == events

    response = await subscribe([read], fields=["nothing"])
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == WebhookSubscriptionMessages.UNKNOWN_FIELD

    response = await subscribe(["files:read"])
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == PluginMessages.SCOPE_REQUIRED

    carried = await _subscribe(
        client,
        installed,
        install_headers(installed, [read, "files:read"]),
        initiative_id=installed.placed.id,
        event_types=[*events, "files.created"],
    )
    assert carried.status_code == 201, carried.text


async def test_an_install_rewrites_and_removes_only_its_own_subscriptions(
    client, session, acting_user, role_session, capfd
):
    """What a rewrite ends up with asks of its standing what registering it
    would. Removing asks no scope of the install: it reaches only its own rows,
    and taking one away narrows what it hears. A subscription a plug-in
    registered is named in that plug-in's sector, by the public id its install
    pinned, so deleting the registration and making it again changes nothing a
    person reading it sees."""
    from app.db.request_context import Unattributed
    from app.db.session import set_rls_context
    from app.models.platform.plugin_service_registration import (
        PluginServiceRegistration,
    )
    from app.services.marketplace.registration_lookup import invalidate_registrations
    from app.testing import create_plugin_service_registration
    from app.testing.plugin_clients import LISTING, client_jwks

    await lift_person_and_guild_ids(session)
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["files:read", "comments:read"],
    )
    guild_id = installed.guild.id
    seat = installed.seat
    headers = install_headers(installed, ["files:read"])
    created = await _subscribe(
        client,
        installed,
        headers,
        initiative_id=installed.placed.id,
        event_types=["files.created", "files.updated"],
        fields=["name"],
    )
    assert created.status_code == 201, created.text
    subscription_id = created.json()["id"]
    kept = await _subscribe(
        client, installed, headers, initiative_id=installed.placed.id
    )
    assert kept.status_code == 201, kept.text
    moved_to = f"https://{_WEBHOOK_HOST}/moved"
    capfd.readouterr()

    async def patch(**body: Any) -> Any:
        with _mock_public_dns():
            return await client.patch(
                _url(guild_id, f"/{subscription_id}"),
                headers=headers,
                json=body,
            )

    # Its fields and its receiver, in one update.
    moved = await patch(fields=["name", "archived_at"], target_url=moved_to)
    assert moved.status_code == 200, moved.text
    body = moved.json()
    assert (body["fields"], body["target_url"]) == (["name", "archived_at"], moved_to)
    assert body["community_ref"] == created.json()["community_ref"]
    assert_names_nobody(moved.text, [seat.user.id, guild_id])
    (line,) = emitted(capfd, AuditEventType.WEBHOOK_UPDATED)
    assert line["actor_user_id"] is None
    assert line["context"]["plugin"] == CLIENT
    assert line["context"]["install_id"] == installed.plugin.id

    # Fields sent as null are cleared, so every change is delivered.
    cleared = await patch(fields=None)
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["fields"] is None
    row = await _row(session, guild_id, subscription_id)
    assert (row.fields, row.target_url) == (None, moved_to)

    refused = await patch(event_types=["tasks.created"])
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == PluginMessages.SCOPE_REQUIRED

    # A person's, registered through the ordinary route.
    with _mock_public_dns():
        person = await client.post(
            _url(guild_id),
            headers=seat.headers,
            json=_body(initiative_id=installed.placed.id),
        )
    assert person.status_code == 201, person.text
    assert person.json()["created_by_ref"] is not None

    # Another install's, in the same initiative.
    other = await create_guild_plugin(
        session,
        installed.guild,
        seat.user,
        definition={
            "plugin_kind": "service",
            "service": {"public_id": "tests.token-client-two", "protocol": 1},
        },
        listing_uid="TOKENCLIENT002",
    )
    await route_session_to_guild(session, guild_id)
    theirs = WebhookSubscription(
        initiative_id=installed.placed.id,
        created_by=None,
        plugin_install_id=other.id,
        target_url=f"https://{_WEBHOOK_HOST}/other",
        hmac_secret="x" * 64,
        event_types=["files.created"],
        active=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    session.add(theirs)
    await session.commit()
    await session.refresh(theirs)

    for not_its_own in (person.json()["id"], theirs.id):
        url = _url(guild_id, f"/{not_its_own}")
        for response in (
            await client.patch(url, headers=headers, json={"fields": ["name"]}),
            await client.delete(url, headers=headers),
        ):
            assert response.status_code == 404, response.text
            assert response.json()["detail"] == WebhookSubscriptionMessages.NOT_FOUND
        row = await _row(session, guild_id, not_its_own)
        assert row is not None and row.fields is None

    capfd.readouterr()
    response = await client.delete(
        _url(guild_id, f"/{subscription_id}"), headers=headers
    )
    assert response.status_code == 204, response.text
    assert await _row(session, guild_id, subscription_id) is None
    (line,) = emitted(capfd, AuditEventType.WEBHOOK_DELETED)
    assert line["actor_user_id"] is None
    assert line["detail"]["plugin_install_id"] == installed.plugin.id
    assert line["context"]["plugin"] == CLIENT
    assert line["context"]["install_id"] == installed.plugin.id

    lost_scope = await _subscribe(
        client, installed, headers, initiative_id=installed.placed.id
    )
    assert lost_scope.status_code == 201, lost_scope.text
    response = await client.delete(
        _url(guild_id, f"/{lost_scope.json()['id']}"),
        headers=install_headers(installed, ["comments:read"]),
    )
    assert response.status_code == 204, response.text

    async def names() -> list[str]:
        listed = await client.get(_url(guild_id), headers=seat.headers)
        assert listed.status_code == 200, listed.text
        return [
            row["community_ref"]
            for row in listed.json()
            if row["id"] == kept.json()["id"]
        ]

    before = await names()
    assert before == [
        await plugin_refs.ensure_plugin_guild_ref(
            guild_id=guild_id, public_id=installed.public_id
        )
    ]

    await set_rls_context(session, Unattributed())
    registration = (
        await session.exec(
            select(PluginServiceRegistration).where(
                PluginServiceRegistration.public_id == CLIENT
            )
        )
    ).one()
    await session.delete(registration)
    await session.commit()
    invalidate_registrations()
    assert await names() == before

    await create_plugin_service_registration(
        session, public_id=CLIENT, listing_uid=LISTING, jwks=client_jwks()
    )
    await session.commit()
    invalidate_registrations()
    assert await names() == before
