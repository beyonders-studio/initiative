"""The notification bell's push socket — the handshake and its bookkeeping.

The invariant under test: the registry holds exactly the sockets that
authenticated, for exactly as long as they are connected. A socket joins it
only after a credential resolves to an active user, and leaves it when the
connection ends, however it ends.

The socket is driven directly rather than over the wire — the HTTP test client
here is ``httpx2``, which speaks no WebSocket — with a stand-in that records what
the endpoint did to it.
"""

import asyncio
from collections.abc import AsyncIterator

import pytest
from fastapi import WebSocketDisconnect

from app.api import content_socket
from app.api.content_socket import MSG_AUTH
from app.api.v1.platform_endpoints import notifications as notifications_endpoint
from app.api.v1.platform_endpoints.notifications import (
    MSG_ACTIVE,
    websocket_notifications,
)
from app.core.security import SESSION_COOKIE_NAME
from app.services.content_sockets import ContentSockets, account_room
from app.services.platform import presence
from app.testing import create_user, get_auth_token

WS_POLICY_VIOLATION = 1008


class FakeWebSocket:
    """Drives the endpoint through one handshake, then hangs up.

    ``frames`` are the client's inbound frames: the handshake reads the first,
    the keepalive loop the rest. Once they run out the socket reports a
    disconnect, which is how a real client leaving arrives.
    """

    def __init__(self, frames: list[bytes], cookies: dict | None = None) -> None:
        self._frames = list(frames)
        self.cookies = cookies or {}
        self.headers: dict[str, str] = {}
        self.accepted = False
        self.closed_with: int | None = None
        self.sent: list[dict] = []

    async def accept(self) -> None:
        self.accepted = True

    async def receive_bytes(self) -> bytes:
        if not self._frames:
            raise WebSocketDisconnect(code=1000)
        return self._frames.pop(0)

    async def receive(self) -> dict:
        """The raw ASGI message, as Starlette hands it over: a disconnect
        arrives here as a message rather than an exception."""
        if not self._frames:
            return {"type": "websocket.disconnect", "code": 1000}
        return {"type": "websocket.receive", "bytes": self._frames.pop(0)}

    @property
    def pending(self) -> bool:
        return bool(self._frames)

    async def close(self, code: int = 1000) -> None:
        self.closed_with = code

    async def send_json(self, message: dict) -> None:
        self.sent.append(message)


def _auth_frame(payload: bytes) -> bytes:
    return bytes([MSG_AUTH]) + payload


@pytest.fixture
async def register(monkeypatch) -> AsyncIterator[ContentSockets]:
    """A register of this test's own, so assertions see only its sockets."""
    fresh = ContentSockets()
    monkeypatch.setattr(notifications_endpoint, "sockets", fresh)
    yield fresh
    for websocket in list(fresh._subs):
        fresh.leave(websocket)


def _held(register: ContentSockets, user_id: int) -> int:
    return register.room_size(account_room(user_id))


async def test_a_socket_that_signs_in_is_held_while_it_is_connected(
    session, register, monkeypatch
) -> None:
    """The registry entry exists *during* the socket's life and leaves with
    the client's disconnect, whether the first frame carries the token or, as
    a web session sends it, ``{"token": null}`` with the JWT in the session
    cookie. An active frame marks its person present and names nobody: the
    socket already knows whose it is. A re-check while the sign-in stands
    leaves the socket open, and one after the sign-in ends closes it."""
    from sqlalchemy import update

    from app.models.platform.user import User
    from app.services.auth import sessions as session_service
    from app.services.content_sockets import WS_CREDENTIAL_ENDED

    user = await create_user(session)
    issued = await session_service.create_session(
        session, user_id=user.id, amr=["pwd"], satisfied_providers=[]
    )
    await session.commit()
    token = get_auth_token(user)

    for websocket in (
        FakeWebSocket([_auth_frame(f'{{"token": "{token}"}}'.encode())]),
        FakeWebSocket(
            [_auth_frame(b'{"token": null}')], cookies={SESSION_COOKIE_NAME: token}
        ),
    ):
        counted: list[int] = []

        async def receive(
            websocket=websocket, handshake=websocket.receive, counted=counted
        ) -> dict:
            if websocket.pending:
                return await handshake()
            counted.append(_held(register, user.id))
            return {"type": "websocket.disconnect", "code": 1000}

        monkeypatch.setattr(websocket, "receive", receive)
        await websocket_notifications(websocket)

        assert websocket.accepted
        assert websocket.closed_with is None, websocket.cookies
        assert counted == [1], websocket.cookies
        assert _held(register, user.id) == 0

    seen: list[int] = []
    monkeypatch.setattr(presence.online, "active", seen.append)
    active = FakeWebSocket(
        [_auth_frame(f'{{"token": "{token}"}}'.encode()), bytes([MSG_ACTIVE])]
    )
    await websocket_notifications(active)
    assert seen == [user.id]
    assert active.closed_with is None

    signed_in = get_auth_token(user, session_id=issued.session.id)
    ending = FakeWebSocket([_auth_frame(f'{{"token": "{signed_in}"}}'.encode())])
    closed: list[int | None] = []
    ending_handshake = ending.receive

    async def end_the_sign_in() -> dict:
        if ending.pending:
            return await ending_handshake()
        await register.revoke_user_everywhere(user.id)
        closed.append(ending.closed_with)
        await session.exec(
            update(User)
            .where(User.id == user.id)
            .values(token_version=User.token_version + 1)
        )
        await session.commit()
        await register.revoke_user_everywhere(user.id)
        closed.append(ending.closed_with)
        return {"type": "websocket.disconnect", "code": 1000}

    monkeypatch.setattr(ending, "receive", end_the_sign_in)
    await websocket_notifications(ending)

    assert closed == [None, WS_CREDENTIAL_ENDED]
    assert _held(register, user.id) == 0


async def test_a_socket_that_proves_nobody_is_closed_and_held_nowhere(
    session, register, monkeypatch
) -> None:
    """A first frame that proves nobody closes the socket: a token revoked by
    bumping ``token_version``, as logout and a password change do and the REST
    path honours; one that is not a token; a frame that is not the auth frame;
    one that is not JSON; and a null token with no cookie. A socket that never
    sends its first frame is closed rather than held open, and one that hangs
    up before authenticating is accepted and left to go."""
    user = await create_user(session)
    await session.commit()
    revoked = get_auth_token(user)
    user.token_version += 1
    session.add(user)
    await session.commit()

    for first_frame in (
        _auth_frame(f'{{"token": "{revoked}"}}'.encode()),
        _auth_frame(b'{"token": "not-a-token"}'),
        bytes([0]) + b"{}",
        _auth_frame(b"not json"),
        _auth_frame(b'{"token": null}'),
    ):
        websocket = FakeWebSocket([first_frame])
        await websocket_notifications(websocket)
        assert websocket.closed_with == WS_POLICY_VIOLATION, first_frame
    assert _held(register, user.id) == 0

    hung_up = FakeWebSocket([])
    await websocket_notifications(hung_up)
    assert hung_up.accepted
    assert hung_up.closed_with is None

    monkeypatch.setattr(content_socket, "AUTH_TIMEOUT_SECONDS", 0.01)
    silent = FakeWebSocket([])

    async def receive() -> dict:
        await asyncio.sleep(60)
        raise AssertionError("should have timed out")

    monkeypatch.setattr(silent, "receive", receive)
    await websocket_notifications(silent)

    assert silent.closed_with == WS_POLICY_VIOLATION
    assert silent.sent == []
