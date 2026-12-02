"""A notify bus of the test's own, on the suite's database.

The ``bus`` fixture puts one in place of the process's bus, wired for the user
stream as ``app.main`` wires it and down until the test brings it up, so every
frame sent before then is refused, as it is while a deployment's bus is away.
What Postgres delivers to it is what any worker listening would hear.
"""

from __future__ import annotations

import asyncio
import json

from app.services.platform import user_stream
from app.services.platform.notify_bus import NotifyBus
from app.testing.sockets import settle


class ListeningBus(NotifyBus):
    """A bus that keeps what it hears: ``heard`` is every user stream notice
    delivered to it, decoded, in the order they arrived."""

    def __init__(self) -> None:
        super().__init__()
        self.heard: list[dict] = []
        self._arrived: dict[str, asyncio.Queue[str]] = {}
        self._up = asyncio.Event()
        self.register(
            user_stream.CHANNEL,
            user_stream.deliver_remote,
            on_connect=user_stream.on_bus_connected,
        )

    async def come_up(self, *channels: str) -> None:
        """Connect, listening on the user stream and on ``channels``, and
        return once what the stream sends on connecting has been heard."""
        # Connect hooks run in the order they were registered, so this one
        # runs once the stream's own has.
        self.register(user_stream.CHANNEL, self._hear, on_connect=self._came_up)
        for channel in channels:
            self._arrived[channel] = asyncio.Queue()
            self.register(channel, self._arrived[channel].put)
        await self.start()
        await asyncio.wait_for(self._up.wait(), timeout=10)
        await settle()

    async def hear(self, channel: str) -> None:
        """Wait for the next notice on one of the channels it came up
        listening on, and for what hearing it set off here."""
        await asyncio.wait_for(self._arrived[channel].get(), timeout=10)
        await settle()

    async def _hear(self, payload: str) -> None:
        self.heard.append(json.loads(payload))

    async def _came_up(self) -> None:
        self._up.set()
