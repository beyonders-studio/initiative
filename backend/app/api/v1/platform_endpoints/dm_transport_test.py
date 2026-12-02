"""The transport endpoints: keys in, ciphertext through, nothing kept.

The assertions worth keeping are about what the server *cannot* do and what a
sender *cannot* learn: that a stranger gets no keys, that an ignored sender is
answered exactly like an un-ignored one while nothing arrives, and that a
collected message stops existing.
"""

import base64
from datetime import UTC, datetime

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from sqlalchemy import text

from app.models.platform.user_dm_settings import DmPolicy
from app.models.platform.user_ignore import UserIgnore


def _registration(user_id: int, seed: int = 1) -> dict:
    """A registration as a device sends it, signed by its own key."""
    registration = _signed_registration(user_id, seed)
    registration.pop("_device")
    return registration


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode().rstrip("=")


def _signed_registration(user_id: int, seed: int = 1, *, sign: bool = True) -> dict:
    """A registration from a real device key, signed the way the ratchet signs
    (``crypto/src/lib.rs``). ``sign=False`` leaves every signature off, as a
    device registered before signing did."""
    device = Ed25519PrivateKey.generate()
    fingerprint = device.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    identity = bytes([seed % 251]) * 32

    def published(key_id: str, raw: bytes, tag: bytes) -> dict:
        key = {"key_id": key_id, "public_key": _b64(raw)}
        return {**key, "signature": _b64(device.sign(tag + raw))} if sign else key

    registration = {
        "identity_key": _b64(identity),
        "fingerprint_key": _b64(fingerprint),
        "fallback_key": published(
            "fb", bytes([seed + 2]) * 32, b"initiative-dm-fallback-v1\0"
        ),
        "one_time_keys": [
            published("otk-1", bytes([seed + 3]) * 32, b"initiative-dm-otk-v1\0")
        ],
    }
    if sign:
        registration["signature"] = _b64(
            device.sign(
                b"initiative-dm-device-v1\0"
                + user_id.to_bytes(8, "big")
                + identity
                + fingerprint
            )
        )
    return {**registration, "_device": device}


async def _set_policy(session, user, policy: DmPolicy) -> None:
    await session.exec(
        text(
            "UPDATE public.user_dm_settings SET dm_policy = CAST(:p AS user_dm_policy) "
            "WHERE user_id = :u"
        ).bindparams(p=policy.value, u=user.id)
    )
    await session.commit()


async def _connect(session, a, b) -> None:
    """The mutual link a connection request earns, applied directly.

    A ``private`` account is reachable only by one of these — a message grant
    does not satisfy that policy, which is the whole point of it.
    """
    low, high = (a.id, b.id) if a.id < b.id else (b.id, a.id)
    await session.exec(
        text(
            "INSERT INTO public.contact_grants "
            "(user_id_low, user_id_high, kind, state, requested_by, created_at) "
            "VALUES (:lo, :hi, 'connection', 'accepted', :by, now()) "
            "ON CONFLICT DO NOTHING"
        ).bindparams(lo=low, hi=high, by=a.id)
    )
    await session.commit()


async def _open_channel(session, a, b) -> None:
    """The accepted message grant a request earns, applied directly."""
    low, high = (a.id, b.id) if a.id < b.id else (b.id, a.id)
    await session.exec(
        text(
            "INSERT INTO public.contact_grants "
            "(user_id_low, user_id_high, kind, state, requested_by, created_at) "
            "VALUES (:lo, :hi, 'message', 'accepted', :by, now()) "
            "ON CONFLICT DO NOTHING"
        ).bindparams(lo=low, hi=high, by=a.id)
    )
    await session.commit()


FIREFOX_ON_LINUX = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
)


async def _register(client, actor, seed=1, user_agent=FIREFOX_ON_LINUX) -> str:
    response = await client.post(
        "/api/v1/me/dm/devices",
        json=_registration(actor.user.id, seed),
        headers={**actor.headers, "user-agent": user_agent},
    )
    assert response.status_code == 201, response.text
    return response.json()["device_id"]


# ------------------------------------------------------------------ devices ---


async def test_a_device_registers_only_signed_well_formed_public_keys(
    client, acting_user
):
    a = await acting_user()

    for key, code in (
        ("not-base64!!", None),
        (base64.b64encode(b"tooshort").decode(), "DM_MALFORMED_KEY"),
    ):
        payload = _registration(a.user.id)
        payload["identity_key"] = key

        response = await client.post(
            "/api/v1/me/dm/devices", json=payload, headers=a.headers
        )
        assert response.status_code == 422
        if code:
            assert response.json()["detail"] == code

    # A signature must verify against the device's own key, and a device and
    # each key it publishes are signed.
    wrong_key = _signed_registration(a.user.id)
    wrong_key.pop("_device")
    wrong_key["signature"] = _b64(Ed25519PrivateKey.generate().sign(b"x"))
    refused = await client.post(
        "/api/v1/me/dm/devices", json=wrong_key, headers=a.headers
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == "DM_INVALID_SIGNATURE"

    unsigned_key = _signed_registration(a.user.id)
    unsigned_key.pop("_device")
    unsigned_key["one_time_keys"][0].pop("signature")
    unsigned = _signed_registration(a.user.id, seed=20, sign=False)
    unsigned.pop("_device")
    for body in (unsigned_key, unsigned):
        refused = await client.post(
            "/api/v1/me/dm/devices", json=body, headers=a.headers
        )
        assert refused.status_code == 422, refused.text

    device_id = await _register(client, a)
    listed = await client.get("/api/v1/me/dm/devices", headers=a.headers)

    body = listed.json()["devices"][0]
    assert body["id"] == device_id
    # Named by what connected, not by what the client asked to be called, and
    # in words a person recognises rather than as the raw user agent.
    assert body["label"] == "Firefox on Linux"
    assert body["one_time_key_count"] == 1
    # The account's own public keys, which is what it needs to recognise a
    # message arriving from another of its own clients. Both are public halves;
    # nothing here could open anything.
    assert body["identity_key"]
    assert body["fingerprint_key"]

    # Fallback keys are numbered in their own sequence on the client, so the
    # same id string can arrive on both -- registration must not collide.
    payload = _registration(a.user.id, seed=2)
    payload["fallback_key"]["key_id"] = "AAAAAAAAAAA"
    payload["one_time_keys"][0]["key_id"] = "AAAAAAAAAAA"
    response = await client.post(
        "/api/v1/me/dm/devices", json=payload, headers=a.headers
    )
    assert response.status_code == 201


# ---------------------------------------------------------------- directory ---


async def test_keys_go_only_to_a_reachable_sender_and_never_spend_the_fallback(
    client, session, acting_user
):
    """A client finds who sent a pre-key message by comparing the identity it
    names with the one the directory lists, as text. The ratchet writes keys
    without padding, so every key goes back that way, however it was published.
    Reading the directory spends nothing; claiming spends a prekey, and once
    the pool is empty the fallback answers instead."""
    a = await acting_user()
    b = await acting_user()
    stranger = await acting_user()
    await _set_policy(session, a.user, DmPolicy.public)
    await _set_policy(session, b.user, DmPolicy.public)
    await _open_channel(session, a.user, b.user)
    written = _signed_registration(b.user.id, seed=45)
    written.pop("_device")
    otk = written["one_time_keys"][0]

    def padded(value: str) -> str:
        return value + "=" * (-len(value) % 4)

    published = {
        **written,
        "identity_key": padded(written["identity_key"]),
        "fingerprint_key": padded(written["fingerprint_key"]),
        "signature": padded(written["signature"]),
        "one_time_keys": [
            {
                **otk,
                "public_key": padded(otk["public_key"]),
                "signature": padded(otk["signature"]),
            }
        ],
    }
    registered = await client.post(
        "/api/v1/me/dm/devices", json=published, headers=b.headers
    )
    assert registered.status_code == 201, registered.text

    for response in (
        await client.post(
            f"/api/v1/users/{b.user.id}/dm/session-keys", headers=stranger.headers
        ),
        await client.get(
            f"/api/v1/users/{b.user.id}/dm/devices", headers=stranger.headers
        ),
    ):
        assert response.status_code == 409
        assert response.json()["detail"] == "DM_NOT_REACHABLE"

    directory = await client.get(
        f"/api/v1/users/{b.user.id}/dm/devices", headers=a.headers
    )
    assert directory.status_code == 200, directory.text
    assert directory.json()["devices"][0]["one_time_key"] is None
    remaining = (
        await session.exec(
            text("SELECT count(*) FROM public.dm_one_time_keys WHERE fallback IS FALSE")
        )
    ).scalar_one()
    assert remaining == 1

    claimed = await client.post(
        f"/api/v1/users/{b.user.id}/dm/session-keys", headers=a.headers
    )
    assert claimed.status_code == 200, claimed.text
    device = claimed.json()["devices"][0]
    assert device["one_time_key"]["key_id"] == "otk-1"
    assert device["one_time_key"]["fallback"] is False
    for listed in (
        registered.json()["devices"][0],
        directory.json()["devices"][0],
        device,
    ):
        assert listed["identity_key"] == written["identity_key"]
        assert listed["fingerprint_key"] == written["fingerprint_key"]
        assert listed["signature"] == written["signature"]
    assert device["one_time_key"]["public_key"] == otk["public_key"]
    assert device["one_time_key"]["signature"] == otk["signature"]

    # The pool is empty now, so the reusable last-resort key answers instead of
    # the account becoming unreachable. It is signed under its own tag.
    second = await client.post(
        f"/api/v1/users/{b.user.id}/dm/session-keys", headers=a.headers
    )
    fallback = second.json()["devices"][0]["one_time_key"]
    assert (fallback["key_id"], fallback["fallback"]) == ("fb", True)
    assert fallback["signature"]

    # A sender that already holds a session with a device claims for the rest.
    other = await _register(client, b, seed=50)
    named = await client.post(
        f"/api/v1/users/{b.user.id}/dm/session-keys",
        json={"device_ids": [other]},
        headers=a.headers,
    )
    assert [row["device_id"] for row in named.json()["devices"]] == [other]


# ------------------------------------------------------------ conversations ---


async def test_a_pair_has_one_conversation_and_leaving_releases_it(
    client, session, acting_user, monkeypatch
):
    """A conversation needs an accepted grant, is the same one however often
    or however concurrently it is asked for, and is nobody else's to see. Down
    to one member it gives its roster name back, so either of them can open a
    channel again where they can still reach each other."""
    from app.services.platform import dm_transport as service

    a = await acting_user()
    b = await acting_user()
    carol = await acting_user()
    await _set_policy(session, a.user, DmPolicy.public)
    await _set_policy(session, b.user, DmPolicy.public)

    async def opened(actor, other):
        return await client.post(
            "/api/v1/me/dm/conversations",
            json={"user_id": other.user.id},
            headers=actor.headers,
        )

    refused = await opened(a, b)
    assert refused.status_code == 409
    assert refused.json()["detail"] == "DM_NOT_REACHABLE"
    yourself = await opened(a, a)
    assert yourself.status_code == 409
    assert yourself.json()["detail"] == "DM_CANNOT_MESSAGE_SELF"

    await _open_channel(session, a.user, b.user)
    first = await opened(a, b)
    assert first.status_code == 201, first.text
    assert (await opened(a, b)).json()["id"] == first.json()["id"]

    # Losing the insert race means the thread exists, which is what was asked
    # for -- so it is read back rather than returned as a constraint error.
    # The second request looks before the first has committed, so it finds
    # nothing and goes on to insert against a key that is already taken.
    real = service._conversation_with_roster
    looks = {"n": 0}

    async def blind_first_look(*args, **kwargs):
        looks["n"] += 1
        if looks["n"] == 1:
            return None
        return await real(*args, **kwargs)

    monkeypatch.setattr(service, "_conversation_with_roster", blind_first_look)
    raced = await opened(a, b)
    assert raced.status_code == 201, raced.text
    assert raced.json()["id"] == first.json()["id"]
    monkeypatch.setattr(service, "_conversation_with_roster", real)

    listed = await client.get("/api/v1/me/dm/conversations", headers=carol.headers)
    assert listed.json()["conversations"] == []

    # The one who stayed opens a fresh channel, and both of them are on it.
    left = await client.delete(
        f"/api/v1/me/dm/conversations/{first.json()['id']}", headers=b.headers
    )
    assert left.status_code == 204, left.text
    again = await opened(a, b)
    assert again.status_code == 201, again.text
    assert again.json()["id"] != first.json()["id"]
    listed = await client.get("/api/v1/me/dm/conversations", headers=b.headers)
    assert again.json()["id"] in {c["id"] for c in listed.json()["conversations"]}

    # The one who left opens a fresh channel too.
    await client.delete(
        f"/api/v1/me/dm/conversations/{again.json()['id']}", headers=a.headers
    )
    third = await opened(a, b)
    assert third.status_code == 201, third.text
    assert third.json()["id"] != again.json()["id"]

    # Opening again is still refused where they cannot be reached.
    await client.delete(
        f"/api/v1/me/dm/conversations/{third.json()['id']}", headers=b.headers
    )
    await _set_policy(session, b.user, DmPolicy.private)
    refused = await opened(a, b)
    assert refused.status_code == 409
    assert refused.json()["detail"] == "DM_NOT_REACHABLE"


# ------------------------------------------------------------------- queue ---


async def _conversation_with_devices(client, session, a, b):
    await _set_policy(session, a.user, DmPolicy.public)
    await _set_policy(session, b.user, DmPolicy.public)
    await _open_channel(session, a.user, b.user)
    a_device = await _register(client, a, seed=1)
    b_device = await _register(client, b, seed=60)
    created = await client.post(
        "/api/v1/me/dm/conversations", json={"user_id": b.user.id}, headers=a.headers
    )
    return created.json()["id"], a_device, b_device


def _messages(*copies: tuple[str, int, bytes], **body) -> dict:
    """A send's body: one (device, message type, ciphertext) per copy."""
    return {
        "messages": [
            {
                "recipient_device_id": device_id,
                "message_type": message_type,
                "payload": base64.b64encode(payload).decode(),
            }
            for device_id, message_type, payload in copies
        ],
        **body,
    }


async def test_a_message_is_queued_per_device_and_gone_once_collected(
    client, session, acting_user, monkeypatch
):
    """A queue is its device's alone. A device leaves a message it cannot read
    yet where it is, so the queue is read a page at a time; an acknowledged
    message stops existing, and so does a removed device's queue."""
    from app.services.platform import dm_transport

    monkeypatch.setattr(dm_transport, "QUEUE_PAGE", 2)
    a = await acting_user()
    b = await acting_user()
    conversation_id, a_device, b_device = await _conversation_with_devices(
        client, session, a, b
    )
    send = f"/api/v1/me/dm/conversations/{conversation_id}/messages"
    url = f"/api/v1/me/dm/queue?device_id={b_device}"

    foreign = await client.get(url, headers=a.headers)
    assert foreign.status_code == 404
    assert foreign.json()["detail"] == "DM_DEVICE_NOT_FOUND"

    sent = await client.post(
        send,
        json=_messages((b_device, 0, b"for-bob"), (a_device, 0, b"for-my-other-tab")),
        headers=a.headers,
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["accepted"] == 2
    items = (await client.get(url, headers=b.headers)).json()["items"]
    assert [base64.b64decode(i["payload"]) for i in items] == [b"for-bob"]

    for body in (b"two", b"three"):
        sent = await client.post(
            send, json=_messages((b_device, 0, body)), headers=a.headers
        )
        assert sent.status_code == 200, sent.text
    first = (await client.get(url, headers=b.headers)).json()
    after = first["items"][-1]["id"]
    second = (await client.get(f"{url}&after={after}", headers=b.headers)).json()
    collected = first["items"] + second["items"]
    read = [base64.b64decode(i["payload"]) for i in collected]
    assert read == [b"for-bob", b"two", b"three"]
    assert (first["more"], second["more"]) == (True, False)

    acked = await client.post(
        "/api/v1/me/dm/queue/ack",
        json={"device_id": b_device, "message_ids": [i["id"] for i in collected]},
        headers=b.headers,
    )
    assert acked.status_code == 204
    assert (await client.get(url, headers=b.headers)).json()["items"] == []

    removed = await client.delete(
        f"/api/v1/me/dm/devices/{a_device}", headers=a.headers
    )
    assert removed.status_code == 204
    remaining = (
        await session.exec(text("SELECT count(*) FROM public.dm_queue"))
    ).scalar_one()
    assert remaining == 0


async def test_an_ignored_sender_is_answered_the_same_and_rings_no_bell(
    client, session, acting_user
):
    """The whole point of the ignore, on the wire: the send succeeds, the
    response is identical, and nothing lands in the recipient's queue.
    Identical includes the count: it says what the sender handed over, so it
    does not move when a copy is dropped. Nor does a send to one's own device,
    or a client reporting that it collected or read something, roll into the
    other member's notifications."""
    from sqlmodel import select as sqlmodel_select

    from app.models.platform.notification import Notification

    a = await acting_user()
    b = await acting_user()
    conversation_id, a_device, b_device = await _conversation_with_devices(
        client, session, a, b
    )
    send = f"/api/v1/me/dm/conversations/{conversation_id}/messages"
    second = await _register(client, a, seed=120)

    for body in (
        _messages((second, 1, b"history")),
        _messages((b_device, 1, b"a receipt"), silent=True),
    ):
        sent = await client.post(send, json=body, headers=a.headers)
        assert sent.status_code == 200, sent.text
    lines = (
        await session.exec(
            sqlmodel_select(Notification).where(Notification.user_id == b.user.id)
        )
    ).all()
    assert lines == []

    session.add(UserIgnore(user_id=b.user.id, ignored_user_id=a.user.id))
    await session.commit()
    sent = await client.post(
        send,
        json=_messages((b_device, 0, b"unheard"), (a_device, 0, b"my own copy")),
        headers=a.headers,
    )
    assert sent.status_code == 200, sent.text
    # Two handed over, two accepted -- the same answer somebody who is not
    # ignored gets, which is what makes the ignore invisible rather than
    # merely quiet.
    assert sent.json()["accepted"] == 2

    collected = await client.get(
        f"/api/v1/me/dm/queue?device_id={b_device}", headers=b.headers
    )
    assert [base64.b64decode(i["payload"]) for i in collected.json()["items"]] == [
        b"a receipt"
    ]
    # The sender's own outbox copy still lands, so their other tabs render it.
    own = await client.get(
        f"/api/v1/me/dm/queue?device_id={a_device}", headers=a.headers
    )
    assert len(own.json()["items"]) == 1
    # And no bell line says anything arrived.
    lines = (
        await session.exec(
            text(
                "SELECT count(*) FROM public.notifications "
                "WHERE user_id = :u AND type = 'direct_message'"
            ).bindparams(u=b.user.id)
        )
    ).scalar_one()
    assert lines == 0


class TestProposingAGroup:
    """A roster is proposed to everybody on it, and nobody is added."""

    async def _reachable(self, session, actors):
        for actor in actors:
            await _set_policy(session, actor.user, DmPolicy.public)
        for i, first in enumerate(actors):
            for second in actors[i + 1 :]:
                await _open_channel(session, first.user, second.user)

    async def _propose(self, client, actor, others):
        return await client.post(
            "/api/v1/me/dm/conversations/group",
            json={"user_ids": [o.user.id for o in others]},
            headers=actor.headers,
        )

    async def test_everybody_named_is_asked_and_answers_for_themselves(
        self, client, session, acting_user
    ):
        """The proposal answers with the roster it made, in the same shape the
        list answers with, so a client can use it as-is. A group has no name,
        so it is named by its roster -- and drawn by it too, which needs the
        picture as well as the handle. Named on a roster is not on the
        conversation: a pending invitee sees it, cannot send to it and receives
        nothing until they answer, and answers once. Somebody who declined is
        asked again when the same roster is proposed.

        Every account here is an ordinary member. ``users`` is own-row for the
        request path below moderator, so a platform tier that can read the whole
        table would pass this for a reason no ordinary account has.
        """
        a = await acting_user("member")
        b = await acting_user("member")
        c = await acting_user("member")
        await self._reachable(session, [a, b, c])
        a_device = await _register(client, a, seed=1)
        b_device = await _register(client, b, seed=60)

        checked = await client.post(
            "/api/v1/me/dm/roster-check",
            json={"user_ids": [b.user.id, c.user.id]},
            headers=a.headers,
        )
        assert checked.json()["unreachable_pair"] == []
        assert checked.json()["max_members"] == 40
        # Two people are not a group.
        assert (await self._propose(client, a, [b])).status_code == 422

        made = await self._propose(client, a, [b, c])

        assert made.status_code == 201, made.text
        body = made.json()
        conversation_id = body["id"]
        roster = sorted([b.user.id, c.user.id])
        assert body["kind"] == "group"
        assert body["member_ids"] == roster
        assert body["other_user_id"] == min(b.user.id, c.user.id)
        # The one who proposed it has answered by proposing.
        assert body["pending"] is False
        mine = await client.get("/api/v1/me/dm/conversations", headers=a.headers)
        entry = next(
            c for c in mine.json()["conversations"] if c["id"] == conversation_id
        )
        assert entry["kind"] == "group"
        assert entry["pending"] is False
        # In the same order as the ids, so the two can be read together.
        assert entry["member_ids"] == roster
        members = entry["members"]
        assert [member["user_id"] for member in members] == roster
        assert all(member["username"] for member in members)
        # The picture and what is worn around it, so a roster draws a person
        # the way every other list of people does.
        assert all("avatar_url" in member for member in members)
        assert all("profile_decorations" in member for member in members)
        # The others have an invitation, not a membership.
        theirs = await client.get("/api/v1/me/dm/conversations", headers=b.headers)
        waiting = next(
            c for c in theirs.json()["conversations"] if c["id"] == conversation_id
        )
        assert waiting["pending"] is True

        send = f"/api/v1/me/dm/conversations/{conversation_id}/messages"
        deciding = await client.post(
            send,
            json=_messages((a_device, 0, b"before answering")),
            headers=b.headers,
        )
        assert deciding.status_code == 404
        assert deciding.json()["detail"] == "DM_CONVERSATION_NOT_FOUND"
        collected = await client.get(
            f"/api/v1/me/dm/queue?device_id={a_device}", headers=a.headers
        )
        assert collected.json()["items"] == []

        url = f"/api/v1/me/dm/queue?device_id={b_device}"
        early = await client.post(
            send, json=_messages((b_device, 0, b"early")), headers=a.headers
        )
        assert early.status_code == 200, early.text
        assert (await client.get(url, headers=b.headers)).json()["items"] == []

        accept = f"/api/v1/me/dm/conversations/{conversation_id}/accept"
        answered = await client.post(accept, headers=b.headers)
        assert answered.status_code == 204, answered.text
        now = await client.post(
            send, json=_messages((b_device, 0, b"now you are on it")), headers=a.headers
        )
        assert now.status_code == 200, now.text
        assert len((await client.get(url, headers=b.headers)).json()["items"]) == 1
        again = await client.post(accept, headers=b.headers)
        assert again.status_code == 404
        assert again.json()["detail"] == "DM_NO_INVITATION"

        # C declines, which is the ordinary leave, and is asked again.
        left = await client.delete(
            f"/api/v1/me/dm/conversations/{conversation_id}", headers=c.headers
        )
        assert left.status_code == 204, left.text
        proposed = await self._propose(client, a, [b, c])
        assert proposed.status_code == 201, proposed.text
        assert proposed.json()["id"] == conversation_id
        theirs = await client.get("/api/v1/me/dm/conversations", headers=c.headers)
        asked = next(
            row
            for row in theirs.json()["conversations"]
            if row["id"] == conversation_id
        )
        assert asked["pending"] is True

    async def test_strangers_make_a_group_and_leaving_takes_back_what_it_gave(
        self, client, session, acting_user
    ):
        """Nobody here has ever messaged anybody one-to-one.

        Agreeing to a roster is the ask and the answer in one, so the group is
        the accepted ask: no prior message request between any pair. Leaving
        takes back what being on the roster gave, with two different answers
        on purpose: reading somebody's devices is a question about that
        account, and it is refused; a copy addressed to a device no longer on
        the roster is dropped, because the send is for everybody still on it.
        """
        a = await acting_user("member")
        b = await acting_user("member")
        c = await acting_user("member")
        # Reachable, but with no grant between any pair.
        for actor in (a, b, c):
            await _set_policy(session, actor.user, DmPolicy.public)
        await _register(client, a, seed=1)
        b_device = await _register(client, b, seed=60)
        await _register(client, c, seed=120)
        devices = f"/api/v1/users/{b.user.id}/dm/devices"
        url = f"/api/v1/me/dm/queue?device_id={b_device}"

        made = await self._propose(client, a, [b, c])
        assert made.status_code == 201, made.text
        conversation_id = made.json()["id"]
        send = f"/api/v1/me/dm/conversations/{conversation_id}/messages"
        # Being named on a roster carries nothing until it is answered: B has
        # not answered, so A has no way to reach B's keys.
        directory = await client.get(devices, headers=a.headers)
        assert directory.status_code == 409
        assert directory.json()["detail"] == "DM_NOT_REACHABLE"
        for actor in (b, c):
            answered = await client.post(
                f"/api/v1/me/dm/conversations/{conversation_id}/accept",
                headers=actor.headers,
            )
            assert answered.status_code == 204, answered.text

        # Their keys are readable, which is what a first message needs.
        directory = await client.get(devices, headers=a.headers)
        assert directory.status_code == 200, directory.text
        sent = await client.post(
            send, json=_messages((b_device, 0, b"hello strangers")), headers=a.headers
        )
        assert sent.status_code == 200, sent.text
        assert len((await client.get(url, headers=b.headers)).json()["items"]) == 1

        left = await client.delete(
            f"/api/v1/me/dm/conversations/{conversation_id}", headers=b.headers
        )
        assert left.status_code == 204, left.text

        directory = await client.get(devices, headers=a.headers)
        assert directory.status_code == 409
        assert directory.json()["detail"] == "DM_NOT_REACHABLE"
        sent = await client.post(
            send, json=_messages((b_device, 0, b"after leave")), headers=a.headers
        )
        # The conversation is still there and still has people on it, so the
        # send is taken.
        assert sent.status_code == 200, sent.text
        # And nothing was written for the person who left.
        items = (await client.get(url, headers=b.headers)).json()["items"]
        assert [base64.b64decode(i["payload"]) for i in items] == [b"hello strangers"]

    async def test_the_check_names_the_pair_before_anybody_commits(
        self, client, session, acting_user
    ):
        a = await acting_user()
        b = await acting_user()
        c = await acting_user()
        await _set_policy(session, a.user, DmPolicy.public)
        await _set_policy(session, b.user, DmPolicy.public)
        # C admits only the accounts it is connected to, and that is A alone.
        await _set_policy(session, c.user, DmPolicy.private)
        await _connect(session, a.user, c.user)

        checked = await client.post(
            "/api/v1/me/dm/roster-check",
            json={"user_ids": [b.user.id, c.user.id]},
            headers=a.headers,
        )

        assert checked.status_code == 200, checked.text
        assert checked.json()["unreachable_pair"] == sorted([b.user.id, c.user.id])
        assert checked.json()["too_large"] is False

        # Asked by somebody who cannot reach C, the answer is their own pair.
        d = await acting_user()
        await _set_policy(session, d.user, DmPolicy.public)
        asked = await client.post(
            "/api/v1/me/dm/roster-check",
            json={"user_ids": [b.user.id, c.user.id]},
            headers=d.headers,
        )
        assert asked.json()["unreachable_pair"] == sorted([d.user.id, c.user.id])

        # B and C are strangers to each other, whatever A is to both, so the
        # proposal itself is refused.
        made = await self._propose(client, a, [b, c])
        assert made.status_code == 409
        assert made.json()["detail"] == "DM_ROSTER_NOT_REACHABLE"


class TestAGroupSend:
    """Three people on one conversation, the roster written directly — the send
    path is what is under test, and it is meant to carry any roster."""

    async def _group(self, client, session, members):

        from app.models.platform.dm_conversation import (
            DmConversation,
            DmConversationKind,
            DmConversationMember,
            roster_key,
        )

        for actor in members:
            await _set_policy(session, actor.user, DmPolicy.public)
        for i, first in enumerate(members):
            for second in members[i + 1 :]:
                await _open_channel(session, first.user, second.user)

        devices = {
            actor.user.id: await _register(client, actor, seed=1 + 40 * i)
            for i, actor in enumerate(members)
        }
        now = datetime.now(UTC)
        conversation = DmConversation(
            kind=DmConversationKind.group,
            roster_key=roster_key(actor.user.id for actor in members),
        )
        session.add(conversation)
        await session.flush()
        for actor in members:
            session.add(
                DmConversationMember(
                    conversation_id=conversation.id,
                    user_id=actor.user.id,
                    accepted_at=now,
                )
            )
        await session.commit()
        return str(conversation.id), devices

    async def _send_to(self, client, actor, conversation_id, device_ids):
        return await client.post(
            f"/api/v1/me/dm/conversations/{conversation_id}/messages",
            json=_messages(*((d, 0, b"for the group") for d in device_ids)),
            headers=actor.headers,
        )

    async def _waiting(self, client, actor, device_id) -> int:
        collected = await client.get(
            f"/api/v1/me/dm/queue?device_id={device_id}", headers=actor.headers
        )
        return len(collected.json()["items"])

    async def test_one_message_reaches_every_member_an_ignore_only_its_own(
        self, client, session, acting_user
    ):
        """A device nobody on the roster owns is dropped. Delivery is asked per
        recipient, and the sender is answered the same."""
        a = await acting_user()
        b = await acting_user()
        c = await acting_user()
        outsider = await acting_user()
        conversation_id, devices = await self._group(client, session, [a, b, c])
        await _set_policy(session, outsider.user, DmPolicy.public)
        await _open_channel(session, a.user, outsider.user)
        theirs = await _register(client, outsider, seed=200)

        sent = await self._send_to(
            client,
            a,
            conversation_id,
            [devices[b.user.id], devices[c.user.id], theirs],
        )

        assert sent.status_code == 200, sent.text
        assert sent.json()["queue_full_for"] == []
        assert await self._waiting(client, b, devices[b.user.id]) == 1
        assert await self._waiting(client, c, devices[c.user.id]) == 1
        assert await self._waiting(client, outsider, theirs) == 0

        session.add(UserIgnore(user_id=b.user.id, ignored_user_id=a.user.id))
        await session.commit()
        sent = await self._send_to(
            client, a, conversation_id, [devices[b.user.id], devices[c.user.id]]
        )

        assert sent.status_code == 200, sent.text
        # Unmoved, so the ignore is invisible here exactly as it is for a pair.
        assert sent.json()["accepted"] == 2
        assert sent.json()["queue_full_for"] == []
        assert await self._waiting(client, b, devices[b.user.id]) == 1
        assert await self._waiting(client, c, devices[c.user.id]) == 2

    async def test_a_full_mailbox_refuses_a_pair_and_is_named_by_a_group(
        self, client, session, acting_user
    ):
        """The ceiling refuses a send it cannot keep. What differs with a roster
        is that one abandoned phone is not a reason the others hear nothing."""
        from app.services.platform.dm_transport import QUEUE_CEILING_BYTES

        a = await acting_user()
        b = await acting_user()
        c = await acting_user()
        conversation_id, devices = await self._group(client, session, [a, b, c])
        pair = await client.post(
            "/api/v1/me/dm/conversations",
            json={"user_id": b.user.id},
            headers=a.headers,
        )
        assert pair.status_code == 201, pair.text
        # Over B's ceiling, without moving a real message.
        await session.exec(
            text(
                "INSERT INTO public.dm_queue "
                "(conversation_id, recipient_device_id, message_type, payload, created_at) "
                "SELECT c.id, d.id, 1, repeat('x', :n)::bytea, now() "
                "  FROM public.dm_devices d "
                "  JOIN public.dm_conversation_members m ON m.user_id = d.user_id "
                "  JOIN public.dm_conversations c ON c.id = m.conversation_id "
                " WHERE d.user_id = :u LIMIT 1"
            ).bindparams(n=QUEUE_CEILING_BYTES, u=b.user.id)
        )
        await session.commit()

        refused = await self._send_to(
            client, a, pair.json()["id"], [devices[b.user.id]]
        )
        assert refused.status_code == 507
        assert refused.json()["detail"] == "DM_RECIPIENT_QUEUE_FULL"

        sent = await self._send_to(
            client, a, conversation_id, [devices[b.user.id], devices[c.user.id]]
        )
        assert sent.status_code == 200, sent.text
        assert sent.json()["queue_full_for"] == [b.user.id]
        assert await self._waiting(client, c, devices[c.user.id]) == 1


# ------------------------------------------------------- own devices ---


async def test_own_devices_claim_each_others_keys_and_verify_once(
    client, session, acting_user
):
    """A device of your own is a separate ratchet, so it costs a prekey like
    anybody else's, and the asking device is skipped. A verification message is
    collected once, by its own device, within its ten minutes."""
    a = await acting_user()
    b = await acting_user()
    a_laptop = await _register(client, a, seed=97)
    a_phone = await _register(client, a, seed=98)
    b_device = await _register(client, b, seed=99)

    response = await client.post(
        "/api/v1/me/dm/session-keys", json={"device_id": a_laptop}, headers=a.headers
    )
    assert response.status_code == 200, response.text
    devices = response.json()["devices"]
    assert [device["device_id"] for device in devices] == [a_phone]
    assert devices[0]["one_time_key"]["key_id"] == "otk-1"

    def send(to_device: str, body: str):
        return client.post(
            "/api/v1/me/dm/verification",
            json={"device_id": a_laptop, "to_device_id": to_device, "body": body},
            headers=a.headers,
        )

    def collect():
        return client.get(
            f"/api/v1/me/dm/verification?device_id={a_phone}", headers=a.headers
        )

    sent = await send(a_phone, '{"type":"start"}')
    assert sent.status_code == 204, sent.text
    first = await collect()
    assert first.status_code == 200, first.text
    [item] = first.json()["items"]
    assert item["sender_device_id"] == a_laptop
    assert item["body"] == '{"type":"start"}'
    assert (await collect()).json()["items"] == []

    # Another account's device is not one of yours.
    refused = await send(b_device, '{"type":"start"}')
    assert refused.status_code == 404
    assert refused.json()["detail"] == "DM_DEVICE_NOT_FOUND"

    # Past its ten minutes, a message is not delivered, and is cleared.
    await send(a_phone, '{"type":"stale"}')
    await session.exec(
        text(
            "UPDATE public.dm_verification_messages "
            "SET created_at = now() - interval '11 minutes'"
        )
    )
    await session.commit()
    assert (await collect()).json()["items"] == []
    remaining = (
        await session.exec(text("SELECT count(*) FROM public.dm_verification_messages"))
    ).scalar_one()
    assert remaining == 0
