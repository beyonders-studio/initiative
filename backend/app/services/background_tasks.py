from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from functools import partial

from app.core import audit_context, metrics

logger = logging.getLogger(__name__)

#: How often the hourly pass runs.
HOURLY_PASS_SECONDS = 3600

#: The longest one step of a background pass may take before its runner
#: counts as wedged, unless the loop declares longer. A step is a few
#: statements, or a call out under its own timeout, which take seconds, so this
#: is a wide margin. A loop whose pass works through a list (a batch, a
#: recipient, a community at a time) beats between the items
#: (:meth:`Loop.beat`), so the bound is for one item and not the whole list.
BUSY_SECONDS = 600


def _hearing() -> bool:
    """Whether this process's notify bus is up, so that a wake any process
    sends reaches it. Asked of whichever bus is in place at the time."""
    from app.services.platform import notify_bus

    return notify_bus.bus.running


class Loop:
    """One background worker's loop.

    Runs its work every ``interval`` seconds, and soon after :meth:`wake` is
    called. A woken pass waits ``settle`` seconds first, so wakes arriving
    together are served by one pass. Without an ``interval`` it runs only when
    woken. A pass that fails is logged, and the loop carries on.

    A pass may answer when the loop next has work, as a ``datetime``: the loop
    then sleeps until that moment if it comes before the next pass would, so
    work whose time is known is done at its time. An answer whose moment has
    already come is work the pass left due, such as a retry that keeps
    failing, and it is looked at again after the interval, as is everything
    after a pass that failed.

    ``idle`` lets a loop sleep longer than the interval when it knows of
    nothing sooner. It is for a loop that every new piece of work wakes over
    the notify bus, whichever process wrote it, and whose pass answers every
    due time it would otherwise find by looking: such a loop looks only to
    catch a wake that went astray. Those wakes reach it only while the bus is
    up, so the bus is asked before each sleep and at least every interval
    during one, and while it is down the loop sleeps no longer than the
    interval, as if it had no wakes at all. A loop with ``idle`` registers a
    wake for the bus coming up as well, since what went past while it was down
    was heard by nobody.

    A timed loop is watched (``initiative_runner_*`` in
    :mod:`app.core.metrics`, under :attr:`runner`): each pass it starts, and
    each :meth:`beat` inside one, counts as it coming round, and
    :attr:`stale_after` is how long it may go without. ``busy`` is the longest
    step it may legitimately take, when that is longer than
    :data:`BUSY_SECONDS`.
    """

    def __init__(
        self,
        name: str,
        *,
        interval: float | None = None,
        settle: float = 0.0,
        busy: float = BUSY_SECONDS,
        idle: float | None = None,
    ) -> None:
        if idle is not None and (interval is None or idle < interval):
            raise ValueError("idle is a longer sleep than the interval")
        self.name = name
        self.interval = interval
        self.settle = settle
        self.busy = busy
        self.idle = idle
        self._woken = asyncio.Event()

    @property
    def runner(self) -> str:
        """The name the loop is reported under."""
        return self.name.replace("-", "_")

    @property
    def stale_after(self) -> float | None:
        """Seconds without a pass past which the loop counts as wedged: the
        longest it sleeps, then the longest step it takes. ``None`` for a loop
        that runs only when woken, which may rightly sleep for ever."""
        if self.interval is None:
            return None
        return (self.idle or self.interval) + self.settle + self.busy

    def _longest(self) -> float:
        """The longest the loop may sleep now, from the end of its last pass:
        ``idle`` while the bus can wake it, the interval otherwise."""
        assert self.interval is not None
        if self.idle is not None and _hearing():
            return self.idle
        return self.interval

    def wake(self) -> None:
        """Ask for a pass. Returns at once."""
        self._woken.set()

    def beat(self) -> None:
        """Count the start of a step of a long pass as the loop coming round,
        so a loop working through a long list reads as busy rather than
        wedged, and one stuck on a single item still reads as stuck."""
        metrics.runner_passed(self.runner)

    async def run(self, work: Callable[[], Awaitable[object]]) -> None:
        logger.info(
            "%s worker started (interval=%ss, idle=%ss)",
            self.name,
            self.interval,
            self.idle,
        )
        if self.stale_after is not None:
            metrics.watch_runner(self.runner, stale_after=self.stale_after)
        try:
            # A timed loop starts with a pass; one that is only woken waits.
            if self.interval is None:
                await self._wait(None)
            while True:
                self._woken.clear()
                self.beat()
                with audit_context.job(self.name):
                    try:
                        answer = await work()
                    except Exception:  # pragma: no cover
                        logger.exception("%s worker encountered an error", self.name)
                        # What the pass was doing is still to do.
                        answer = datetime.now(UTC)
                await self._wait(answer if isinstance(answer, datetime) else None)
        except asyncio.CancelledError:  # pragma: no cover
            logger.info("%s worker cancelled", self.name)
            raise

    async def _wait(self, due: datetime | None) -> None:
        """Sleep until woken, until ``due``, or for as long as the loop may."""
        if self.interval is None:
            await self._woken.wait()
            await asyncio.sleep(self.settle)
            return
        clock = asyncio.get_running_loop().time
        began = clock()
        until = math.inf
        if due is not None:
            ahead = (due - datetime.now(UTC)).total_seconds()
            until = began + (ahead if ahead > 0 else self.interval)
        while True:
            left = min(until, began + self._longest()) - clock()
            if left <= 0:
                return
            try:
                await asyncio.wait_for(
                    self._woken.wait(), timeout=min(left, self.interval)
                )
            except TimeoutError:
                continue
            await asyncio.sleep(self.settle)
            return


async def hourly_pass() -> None:
    """The settled mail and read notifications past their keeping, and the
    security-signal windows no rule can still read. Work in the communities
    runs on timers (``app.services.sweep_timers``)."""
    from app.services import notifications
    from app.services.platform import security_signals

    await notifications.drop_spent_notifications(now=datetime.now(UTC))
    await security_signals.sweep()


def start_background_tasks() -> list[asyncio.Task]:
    from app.services import oidc_refresh, sweep_timers
    from app.services.auth.held_changes import (
        HOLD_SWEEP_POLL_SECONDS,
        process_due_holds,
    )
    from app.services.auth.sessions import (
        SESSION_PURGE_POLL_SECONDS,
        process_dead_session_purge,
    )
    from app.services.marketplace import platform_connections, running_versions
    from app.services.marketplace.tuf_registry import (
        process_registry_refresh,
        registry_available,
    )
    from app.services.notifications import (
        HOLD_SUMMARY_POLL_SECONDS,
        process_hold_summaries,
    )
    from app.services.platform import email_outbox, notice_outbox, security_signals
    from app.services.platform.access_grants import (
        GRANT_EXPIRY_POLL_SECONDS,
        process_grant_expiry,
    )
    from app.services.platform.account_purge import (
        ACCOUNT_PURGE_POLL_SECONDS,
        process_account_purges,
    )
    from app.services.platform.announcements import (
        IMAGE_PURGE_POLL_SECONDS,
        process_announcement_image_purge,
    )
    from app.services.platform.guests import (
        GUEST_EXPIRY_POLL_SECONDS,
        end_expired_guests,
    )
    from app.services.platform.guild_purge import (
        GUILD_PURGE_POLL_SECONDS,
        process_guild_purges,
    )
    from app.services.platform.identity_refs import (
        IDENTITY_REF_SWEEP_POLL_SECONDS,
        process_identity_ref_sweep,
    )
    from app.services.platform.jti_purge import (
        JTI_PURGE_POLL_SECONDS,
        process_jti_blocklist_purges,
    )
    from app.services.platform.presence import (
        ACTIVITY_FLUSH_SECONDS,
        process_activity_flush,
    )
    from app.services.platform.ticket_notices import (
        TICKET_NOTICE_POLL_SECONDS,
        process_ticket_notices,
    )
    from app.services.platform.user_tokens import (
        TOKEN_PURGE_POLL_SECONDS,
        process_expired_token_purge,
    )
    from app.services.tenant import room_sink

    tasks = [
        # Every sweep that works community by community, in only the
        # communities whose timers have come due.
        asyncio.create_task(sweep_timers.loop.run(sweep_timers.process_due_timers)),
        # The sweeps that call another server, so none of the above waits on one.
        asyncio.create_task(
            sweep_timers.outward_loop.run(
                partial(sweep_timers.process_due_timers, outward=True)
            )
        ),
        # A catalog change arms the communities with an install of it.
        asyncio.create_task(sweep_timers.catalog_loop.run(sweep_timers.watch_catalog)),
        asyncio.create_task(
            Loop("hourly", interval=HOURLY_PASS_SECONDS).run(hourly_pass)
        ),
        # The plug-in connections the platform made for every community,
        # checked once for all of them.
        asyncio.create_task(
            Loop(
                "platform-connections",
                interval=platform_connections.HEALTH_CHECK_SECONDS,
            ).run(platform_connections.check_health)
        ),
        # The release each container plug-in's service runs, which is what
        # it is held to.
        asyncio.create_task(
            Loop(
                "running-versions",
                interval=running_versions.RUNNING_VERSION_SECONDS,
            ).run(running_versions.read_running_versions)
        ),
        asyncio.create_task(
            Loop("hold-summary", interval=HOLD_SUMMARY_POLL_SECONDS).run(
                process_hold_summaries
            )
        ),
        # Notices, delivered as they are written.
        asyncio.create_task(
            notice_outbox.loop.run(notice_outbox.process_notice_outbox)
        ),
        # The one way notification email leaves the building.
        asyncio.create_task(email_outbox.loop.run(email_outbox.process_email_outbox)),
        # What the presence roll has seen, written where another process can
        # read it. The roll is this worker's own memory; delivery decides
        # elsewhere.
        asyncio.create_task(
            Loop("activity-flush", interval=ACTIVITY_FLUSH_SECONDS).run(
                process_activity_flush
            )
        ),
        # What the security rules counted in this process, added to the
        # deployment's totals, and a case opened for any key that crossed.
        asyncio.create_task(
            Loop(
                "security-signals",
                interval=security_signals.FLUSH_INTERVAL.total_seconds(),
            ).run(security_signals.process_flush)
        ),
        asyncio.create_task(
            oidc_refresh.loop.run(oidc_refresh.process_oidc_refresh_sync)
        ),
        # A community's schema and stored files go in one step of its purge,
        # and an account is erased from every community it was in in one.
        asyncio.create_task(
            Loop("guild-purge", interval=GUILD_PURGE_POLL_SECONDS, busy=3600).run(
                process_guild_purges
            )
        ),
        asyncio.create_task(
            Loop("account-purge", interval=ACCOUNT_PURGE_POLL_SECONDS, busy=3600).run(
                process_account_purges
            )
        ),
        asyncio.create_task(
            Loop("identity-ref-sweep", interval=IDENTITY_REF_SWEEP_POLL_SECONDS).run(
                process_identity_ref_sweep
            )
        ),
        asyncio.create_task(
            Loop("announcement-image-purge", interval=IMAGE_PURGE_POLL_SECONDS).run(
                process_announcement_image_purge
            )
        ),
        # The room sink's backstop. The prompt path is the capture's own
        # pg_notify; this covers the hints raised while a worker's bus
        # connection was rebuilding, and reads nothing for a guild this
        # process holds no socket for.
        asyncio.create_task(room_sink.loop.run(room_sink.process_room_sweep)),
        asyncio.create_task(
            Loop("token-purge", interval=TOKEN_PURGE_POLL_SECONDS).run(
                process_expired_token_purge
            )
        ),
        asyncio.create_task(
            Loop("jti-purge", interval=JTI_PURGE_POLL_SECONDS).run(
                process_jti_blocklist_purges
            )
        ),
        asyncio.create_task(
            Loop("session-purge", interval=SESSION_PURGE_POLL_SECONDS).run(
                process_dead_session_purge
            )
        ),
        asyncio.create_task(
            Loop("grant-expiry", interval=GRANT_EXPIRY_POLL_SECONDS).run(
                process_grant_expiry
            )
        ),
        asyncio.create_task(
            Loop("guest-expiry", interval=GUEST_EXPIRY_POLL_SECONDS).run(
                end_expired_guests
            )
        ),
        asyncio.create_task(
            Loop("held-changes", interval=HOLD_SWEEP_POLL_SECONDS).run(
                process_due_holds
            )
        ),
        asyncio.create_task(
            Loop("ticket-notices", interval=TICKET_NOTICE_POLL_SECONDS).run(
                process_ticket_notices
            )
        ),
    ]

    from app.core.config import settings

    if settings.DEMO_MODE:
        from app.demo.copies import pool_pass

        # A pass builds the pool up one community at a time.
        tasks.append(
            asyncio.create_task(
                Loop("demo-pool", interval=60, busy=1800).run(pool_pass)
            )
        )

    # The marketplace registry needs a trusted root. A build without one runs
    # no worker at all. Each pass asks the platform switch first, so turning
    # the registry off stops the fetching without a restart. The loop runs its
    # first pass immediately, so boot is also the first refresh; the catalog
    # this build ships is already seeded by then and the registry adds to it
    # through the same writer.
    if registry_available():
        tasks.append(
            asyncio.create_task(
                Loop(
                    "marketplace-registry",
                    interval=settings.MARKETPLACE_REGISTRY_TTL_SECONDS,
                ).run(process_registry_refresh)
            )
        )

    # Telling the relay which vendor routes this deployment's installs hold,
    # so the official vendor apps' webhooks reach it. Only the deployments
    # BeyondersStudio runs take part; any other runs no worker.
    from app.services.marketplace import hook_relay

    if hook_relay.address() is not None:
        tasks.append(asyncio.create_task(hook_relay.loop.run(hook_relay.sync)))

    # The daily database dump, where there is a backup login and it is on.
    if settings.DATABASE_URL_BACKUP and settings.DATABASE_BACKUPS_KEPT:
        from app.services.platform import database_backups

        tasks.append(
            asyncio.create_task(
                Loop(
                    "database-backup",
                    interval=HOURLY_PASS_SECONDS,
                    busy=database_backups.BUSY_SECONDS,
                ).run(database_backups.run_database_backup)
            )
        )

    # Encrypting what was stored before STORAGE_ENCRYPTION was set. A
    # deployment that leaves it unset runs no worker. The first pass is at
    # boot; once every community is caught up a pass is one query. Until then
    # one pass re-writes every object stored in the clear, which takes as long
    # as the storage does, so it may take as long as the wait between passes.
    if settings.STORAGE_ENCRYPTION:
        from app.services import storage_encryption

        tasks.append(
            asyncio.create_task(
                Loop(
                    "storage-encryption",
                    interval=storage_encryption.PASS_SECONDS,
                    busy=storage_encryption.PASS_SECONDS,
                ).run(storage_encryption.encrypt_existing)
            )
        )

    return tasks
