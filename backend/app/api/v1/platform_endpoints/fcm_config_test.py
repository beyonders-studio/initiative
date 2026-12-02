"""``GET /settings/fcm-config``: the Firebase settings the app starts with.

With a service account the server's own settings are served; without one
pushes go through the push relay, and the relay's Android settings are. A
phone whose pushes go through the relay (an iPhone always, Android without a
service account) is served the server's relay id too, to ask the relay for a
device handle under; nobody else is, and nobody else makes the server
register with the relay.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock

import pytest

from app.services.platform import push_config, push_relay

URL = "/api/v1/settings/fcm-config"

_RELAY_ANDROID = push_relay.AndroidConfig(
    project_id="beyonders-studio-app",
    application_id="1:2:android:3",
    api_key="relay-api-key",
    sender_id="42",
)


def _configure(monkeypatch, *, enabled: bool, service_account: bool) -> None:
    cfg = push_config.ResolvedPushConfig(
        enabled=enabled,
        project_id="own-project",
        application_id="1:9:android:9",
        api_key="own-api-key",
        sender_id="9",
        service_account_json='{"type": "service_account"}' if service_account else None,
    )
    monkeypatch.setattr(
        push_config, "ensure_push_config_fresh", AsyncMock(return_value=cfg)
    )


_SERVER_ID = "srv_0123456789abcdef"


@pytest.fixture
def relay_android(monkeypatch) -> Iterator[AsyncMock]:
    fetch = AsyncMock(return_value=_RELAY_ANDROID)
    monkeypatch.setattr(push_relay, "android_config", fetch)
    push_relay.reset_for_tests()
    monkeypatch.setattr(push_relay, "_credentials", (_SERVER_ID, "key"))
    yield fetch
    push_relay.reset_for_tests()


async def test_a_server_with_its_own_firebase(
    client, session, monkeypatch, relay_android
):
    """With push off nothing is served. With a service account the server's
    own settings are served: an iPhone still goes through the relay, and the
    first one to ask registers this server and keeps the credential, the next
    ask reading it back rather than registering again. Android goes to FCM
    directly, so an Android phone (or a caller that names no platform) is
    served no relay id and the server does not register with the relay to
    answer it. A failed registration serves no relay id, and an unknown
    platform is refused."""
    from app.services.platform import app_settings as app_settings_service

    await app_settings_service.seed_app_settings(session)
    await session.commit()
    _configure(monkeypatch, enabled=False, service_account=False)

    response = await client.get(URL)

    assert response.status_code == 200
    assert response.json() == {
        "enabled": False,
        "project_id": None,
        "application_id": None,
        "api_key": None,
        "sender_id": None,
        "push_relay_server_id": None,
        "android_via_relay": False,
    }

    _configure(monkeypatch, enabled=True, service_account=True)
    push_relay.reset_for_tests()
    register = AsyncMock(return_value=(_SERVER_ID, "issued-key"))
    monkeypatch.setattr(push_relay, "_register", register)
    first = await client.get(URL, params={"platform": "ios"})
    push_relay.reset_for_tests()
    second = await client.get(URL, params={"platform": "ios"})
    assert first.json()["push_relay_server_id"] == _SERVER_ID
    assert second.json() == {
        "enabled": True,
        "project_id": "own-project",
        "application_id": "1:9:android:9",
        "api_key": "own-api-key",
        "sender_id": "9",
        "push_relay_server_id": _SERVER_ID,
        "android_via_relay": False,
    }
    assert register.await_count == 1

    push_relay.reset_for_tests()
    register = AsyncMock(return_value=(_SERVER_ID, "issued-key"))
    monkeypatch.setattr(push_relay, "_register", register)
    for params in ({"platform": "android"}, {}):
        response = await client.get(URL, params=params)
        assert response.json()["project_id"] == "own-project"
        assert response.json()["push_relay_server_id"] is None, params
    register.assert_not_awaited()
    relay_android.assert_not_awaited()

    response = await client.get(URL, params={"platform": "windows"})
    assert response.status_code == 422

    monkeypatch.setattr(push_relay, "credentials", AsyncMock(return_value=None))
    response = await client.get(URL, params={"platform": "ios"})
    assert response.status_code == 200
    assert response.json()["enabled"] is True
    assert response.json()["push_relay_server_id"] is None


async def test_a_server_without_a_service_account_serves_the_relays_settings(
    client, session, monkeypatch, relay_android
):
    """Without a service account pushes go through the relay: the first iPhone
    to ask registers this server, the next reads the credential back, and
    Android is served the relay's settings and the relay id. The native shells
    ask only for the Firebase settings, and naming no platform serves no relay
    id. When the relay's settings are unavailable an iPhone still gets the
    relay id, which is all it needs, and Android gets no Firebase project."""
    from app.services.platform import app_settings as app_settings_service

    await app_settings_service.seed_app_settings(session)
    await session.commit()
    _configure(monkeypatch, enabled=True, service_account=False)
    push_relay.reset_for_tests()
    register = AsyncMock(return_value=(_SERVER_ID, "issued-key"))
    monkeypatch.setattr(push_relay, "_register", register)
    first = await client.get(URL, params={"platform": "ios"})
    push_relay.reset_for_tests()
    second = await client.get(URL, params={"platform": "ios"})
    assert first.json()["push_relay_server_id"] == _SERVER_ID
    assert second.json()["push_relay_server_id"] == _SERVER_ID
    assert register.await_count == 1

    response = await client.get(URL, params={"platform": "android"})
    assert response.json() == {
        "enabled": True,
        "project_id": "beyonders-studio-app",
        "application_id": "1:2:android:3",
        "api_key": "relay-api-key",
        "sender_id": "42",
        "push_relay_server_id": _SERVER_ID,
        "android_via_relay": True,
    }
    response = await client.get(URL)
    assert response.json()["project_id"] == "beyonders-studio-app"
    assert response.json()["push_relay_server_id"] is None

    push_relay.reset_for_tests()
    relay_android.return_value = None
    response = await client.get(URL, params={"platform": "ios"})
    assert response.status_code == 200
    assert response.json() == {
        "enabled": True,
        "project_id": None,
        "application_id": None,
        "api_key": None,
        "sender_id": None,
        "push_relay_server_id": _SERVER_ID,
        "android_via_relay": True,
    }
