"""The bus against a real Postgres, not a stand-in.

These hold an actual ``LISTEN`` on the suite's own database, over a direct
connection, and send actual ``NOTIFY``s, with the database in the middle doing
the part we are trusting it for: from a second connection standing in for
another worker, and from this one.
"""

import asyncio
import json

import asyncpg

from app.services.platform import notify_bus, user_stream
from app.testing.sockets import settle


async def test_a_frame_crosses_between_two_connections(bus, account_socket) -> None:
    await bus.come_up(user_stream.CHANNEL)
    tab = account_socket(7)

    # A second connection standing in for another worker: a different origin,
    # so our listener must not filter it out.
    other = await asyncpg.connect(dsn=notify_bus._dsn())
    try:
        await other.execute(
            "SELECT pg_notify($1, $2)",
            user_stream.CHANNEL,
            json.dumps(
                {
                    "origin": "a-different-worker",
                    "user_ids": [7],
                    "frame": user_stream.build_frame("account", "membership"),
                }
            ),
        )
    finally:
        await other.close()

    await bus.hear(user_stream.CHANNEL)
    assert len(tab.sent) == 1, "no frame arrived over the bus"
    assert tab.sent[0]["resource"] == "account"
    assert tab.sent[0]["ids"] == {}


async def test_our_own_publish_does_not_come_back_around(bus, account_socket) -> None:
    """The dedupe, end to end: publish delivers locally exactly once, to each
    reader one notice names.

    Our own listener sees the echo and must drop it — otherwise every frame on
    a single-worker install would arrive twice.
    """
    await bus.come_up()
    tabs = {user_id: account_socket(user_id) for user_id in range(1, 16)}

    await user_stream.publish(
        list(tabs), user_stream.build_frame("account", "community")
    )
    await settle()

    # The echo came back around, and was dropped.
    assert len(bus.heard) == 1
    assert all(len(tab.sent) == 1 for tab in tabs.values())


async def test_a_burst_of_frames_all_reach_the_bus(bus) -> None:
    """The fan-out shape: many frames published at once, none lost.

    A connection performs one operation at a time, and the after-commit hook
    spawns a task per frame — so listing a community publishes a frame per
    member concurrently. Unserialized, all but the first are refused, and the
    caller treats a refused send as "no cross-process delivery" and moves on:
    the frames disappear without a trace. This is the test that sees that.
    """
    await bus.come_up()

    results = await asyncio.gather(
        *[
            bus.notify(
                user_stream.CHANNEL,
                json.dumps({"origin": "another", "user_ids": [n], "frame": {}}),
            )
            for n in range(25)
        ],
        return_exceptions=True,
    )
    await settle()

    failures = [r for r in results if isinstance(r, Exception)]
    assert failures == [], f"{len(failures)} of 25 frames never reached the bus"
    assert len(bus.heard) == 25
