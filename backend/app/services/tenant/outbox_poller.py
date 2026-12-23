"""Drain ``event_outbox`` and ``plugin_event_outbox`` to each subscription's target.

The change log and the events installed plug-ins emit share one delivery: the same
ledger, backoff and dead-letter, and one envelope per transaction,
where a plug-in event is one entry in ``changes`` carrying its payload. A plug-in
event reaches a subscription by the rules in :func:`_matches_plugin_event`.

**A subscription's reach is the scope it names.** ``initiative_id`` set means
that initiative's changes; naming none means the community's. ``_matches``
applies it per change item, before a batch is assembled, and that is the whole
of the decision — no account's standing is consulted anywhere in a pass.

A subscription an installed plug-in registered is also capped by the plug-in's reach
as it is now: the install is live, it is placed in the change's initiative, and
its grant holds the read scope of what changed. That is read with the roster,
one statement per guild per pass (:class:`InstallReach`), so removing a
placement or a scope stops delivery from the next pass on.

A change under a tool plug-in's tool is heard only in an initiative that tool
is on in now: switched on there, its install placed there, switched on and
open, as the request standing reads it (:meth:`CommunityTools.asked`, read for
a transaction only when a change in it is under one). Its tables are named by
its kinds, the names its routes take.

That is the right granularity because of what a delivery is. An envelope is
identifiers and changed column **names**; a consumer reads current state back
through the REST path, where every gate applies to the read. An installed plug-in
calling back presents its own token, whose standing is read on every call — so
what a plug-in may *do*, and the instant at which it stops being able to, is
decided there rather than here.

A subscription is therefore the community's integration configuration, not the
personal property of whoever registered it: it outlives their membership, their
role and their account, and ending it is a decision somebody makes rather than a
side effect of an unrelated one.

Progress is a ledger row per ``(subscription, transaction)``, not a cursor, and
that is a correctness decision rather than a tuning one. Outbox ids come from a
sequence at insert time but are published at commit time, so a transaction still
in flight can put a row *beneath* any watermark chosen while that row was
invisible — and no query can see an uncommitted row to defend against it. A
ledger has nothing for a late row to be beneath: a transaction is either recorded
for a subscription or it is not.

What follows from that:

* **Nothing is skipped before it has to be.** Work not taken this pass is still
  pending on the next. ``BATCH_LIMIT`` bounds throughput, never visibility. A
  batch that exhausts the ledger's backoff schedule
  (:mod:`app.services.outbox_ledger`) without a 2xx is the one exception — it
  is dead-lettered (``dead_lettered_at`` set, never tried again) so a
  permanently unreachable target can't hold every later transaction hostage
  forever.
* **Two replicas racing is settled by the database.** Claiming is an insert on
  the ledger's primary key; the loser gets no row and moves on.
* **A duplicate is recognizable as one.** ``event_id`` derives from
  ``(subscription_id, txn_id)``, so a batch redelivered after a lapsed claim
  carries the id a receiver already saw.

Only committed transactions are eligible — ``pg_visible_in_snapshot`` asks
exactly that, per transaction. Not the snapshot's xmin floor: xmin is the oldest
transaction still running ANYWHERE in the database, so comparing against it
holds every delivery hostage to one long-lived transaction that has nothing to
do with the outbox. This is about batch completeness, not cursor safety: half a
transaction is not a batch, and one skipped this pass is simply still pending
next pass.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Table, and_, func, or_, text
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import webhook_events
from app.core.config import _origin_of
from app.core.plugin_scopes import (
    LEVEL_SCOPES,
    InstallLevel,
    UnknownPluginScope,
    expand,
    plugin_scope_target,
)
from app.core.tool_set import BUILTIN_TOOLS, ToolSet
from app.db import cohorts
from app.db import session as db_session
from app.db.guild_standing import tools_on_sql
from app.db.plugin_tools import is_plugin_kind, tool_set
from app.db.query import ids_in
from app.db.request_context import SystemGuild, SystemMaintenance
from app.db.schema_provisioning import schema_stamp, stamp_tools
from app.db.session import set_rls_context
from app.models.platform.plugin_install import PluginInstall
from app.models.tenant.event_outbox import EventOutbox
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.plugin_event_outbox import PluginEventOutbox
from app.models.tenant.plugin_placement import PluginPlacement
from app.models.tenant.webhook_delivery import WebhookDelivery
from app.models.tenant.webhook_subscription import WebhookSubscription
from app.services import outbox_ledger, sweep_timers
from app.services.marketplace.registration_lookup import load_registrations
from app.services.tenant import room_sink, webhook_refs
from app.services.tenant.webhook_dispatcher import deliver

if TYPE_CHECKING:
    from app.services.tenant.expiry import Expiring

logger = logging.getLogger(__name__)

#: Transactions a subscription may take in one pass. A throughput bound only —
#: anything not taken remains exactly as visible next pass.
BATCH_LIMIT = 50

#: A retry due sooner than this is woken for; a later one waits for the
#: ``webhooks`` timer, which comes round at least this often.
RETRY_WAKE_WITHIN_SECONDS = 60

#: Namespace for deterministic envelope ids. Fixed forever: changing it would
#: make every in-flight batch look new to a receiver deduping on event_id.
_EVENT_ID_NAMESPACE = uuid.UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")


def _event_id(subscription_id: int, txn_id: int) -> str:
    """Same batch, same id — on any replica, on any retry."""
    return str(uuid.uuid5(_EVENT_ID_NAMESPACE, f"{subscription_id}:{txn_id}"))


@dataclass(frozen=True)
class CommunityTools:
    """The community's tools as a pass reads them: what a change to an
    installed tool's table is named, and where the tool plug-ins' tools of
    one transaction's changes are on (:meth:`asked`)."""

    tools: ToolSet = BUILTIN_TOOLS
    #: ``"<initiative>:<tool>"`` where a tool is on, as ``app.enabled_tools``
    #: holds it, in the initiatives of the changes :meth:`asked` was given.
    on: frozenset[str] = frozenset()

    def name(self, resource_type: str) -> str:
        """The resource a change names, as its events name it."""
        return webhook_events.resource_name(resource_type, self.tools)

    def heard(self, row: EventOutbox) -> bool:
        """Whether a change may be heard at all: one under a tool plug-in's
        tool only in an initiative that tool is on in."""
        if row.dac_tool is None or not is_plugin_kind(row.dac_tool):
            return True
        return f"{row.initiative_id}:{row.dac_tool}" in self.on

    async def asked(
        self, session: AsyncSession, rows: Iterable[EventOutbox]
    ) -> CommunityTools:
        """These tools, with :attr:`on` read for ``rows``' changes under a tool
        plug-in's tool, and nothing read where none is."""
        initiatives = sorted(
            {
                row.initiative_id
                for row in rows
                if row.initiative_id and row.dac_tool and is_plugin_kind(row.dac_tool)
            }
        )
        if not initiatives:
            return self
        pairs = await session.scalar(
            text(tools_on_sql(self.tools)), {"initiatives": initiatives}
        )
        return replace(self, on=frozenset((pairs or "").split(",")))


#: A community with the built-in tools alone.
BUILT_IN = CommunityTools()


def _event_type(row: EventOutbox, community: CommunityTools) -> str:
    return f"{community.name(row.resource_type)}.{row.action}"


@dataclass(frozen=True)
class InstallReach:
    """What an installed plug-in may hear right now, for a subscription it holds.

    Read with the subscription roster, in the same statement, once per pass:
    whether the install is live, the initiatives it is placed in, the
    resources the seat's grant lets it read (writing implies reading), and the
    plug-ins it may hear from (``plugins:<public_id>``).
    """

    live: bool
    placed: frozenset[int]
    readable: frozenset[str]
    plugins: frozenset[str] = frozenset()
    #: Whether the seat's grant holds the community-admin standing, which the
    #: demo's events need.
    administers: bool = False
    #: When the install was last back from a suspension: nothing that
    #: happened before it is heard.
    resumed_at: datetime | None = None

    @classmethod
    def from_row(
        cls,
        *,
        live: bool | None,
        placed: Iterable[int] | None,
        granted_scopes: Iterable[str] | None,
        resumed_at: datetime | None = None,
    ) -> InstallReach:
        readable: set[str] = set()
        plugins: set[str] = set()
        for scope in granted_scopes or ():
            target = plugin_scope_target(scope)
            if target is not None:
                plugins.add(target)
                continue
            # A scope the vocabulary no longer has grants nothing.
            try:
                read, _write = expand([scope])
            except UnknownPluginScope:
                continue
            if read:
                readable.add(scope.rpartition(":")[0])
        return cls(
            live=bool(live),
            placed=frozenset(placed or ()),
            readable=frozenset(readable),
            plugins=frozenset(plugins),
            administers=LEVEL_SCOPES[InstallLevel.community_admin]
            in (granted_scopes or ()),
            resumed_at=resumed_at,
        )

    def heard(self, occurred_at: datetime) -> bool:
        """Whether something that happened at ``occurred_at`` may be heard:
        the install is live, and it happened since it was last back from a
        suspension."""
        return self.live and (self.resumed_at is None or occurred_at >= self.resumed_at)

    def hears_plugin(self, emitter: str, initiative_id: int | None) -> bool:
        """Whether it may hear an event ``emitter`` emitted about
        ``initiative_id`` (``None`` for the community): it is live, holds
        ``plugins:<emitter>``, and is placed in that initiative."""
        return (
            self.live
            and emitter in self.plugins
            and (initiative_id is None or initiative_id in self.placed)
        )


def _within_reach(
    row: EventOutbox, reach: InstallReach, community: CommunityTools
) -> bool:
    """Whether an installed plug-in may hear about this change now: it is live,
    placed in the change's initiative (or the change belongs to none), and
    holds the read scope of what changed. What happened while it was
    suspended is never heard."""
    if not reach.heard(row.occurred_at):
        return False
    if row.initiative_id is not None and row.initiative_id not in reach.placed:
        return False
    resource = webhook_events.read_scope_for(
        _event_type(row, community), community.tools
    )
    return resource is not None and resource in reach.readable


#: The scope resource a plug-in reads the community's people under. A change
#: names whom it is about only to a plug-in holding it, so the event tells it
#: nothing about anybody it could not already list.
PEOPLE_RESOURCE = webhook_events.PEOPLE_RESOURCE


def _people_heard(rows: Iterable[EventOutbox], reach: InstallReach | None) -> set[int]:
    """The users ``rows`` are about that this subscriber may be told of: only
    for a plug-in that may read members, and nobody for a subscription no
    plug-in registered."""
    if reach is None or PEOPLE_RESOURCE not in reach.readable:
        return set()
    return {row.person_user_id for row in rows if row.person_user_id is not None}


def _matches(
    row: EventOutbox,
    subscription: WebhookSubscription,
    reach: InstallReach | None = None,
    community: CommunityTools = BUILT_IN,
) -> bool:
    """Whether one change-item belongs in this subscription's batch.

    Applied per item BEFORE the batch is assembled, so a column filter costs a
    set intersection and no request, and grouping by transaction never widens
    what a subscription receives.

    A subscription an installed plug-in registered also answers to the plug-in's
    reach (:class:`InstallReach`): its declared scope, capped by where the plug-in
    is placed and what it is granted now. ``reach`` is ``None`` only for a
    subscription no plug-in registered. Every subscription hears a change under
    a tool plug-in's tool only where that tool is on
    (:meth:`CommunityTools.heard`).
    """
    if _event_type(row, community) not in subscription.event_types:
        return False
    if not community.heard(row):
        return False
    if subscription.plugin_install_id is not None and (
        reach is None or not _within_reach(row, reach, community)
    ):
        return False
    if (
        subscription.initiative_id is not None
        and row.initiative_id != subscription.initiative_id
    ):
        return False
    # created/deleted report no columns — the whole row came or went — so a
    # column filter has nothing to say about them and does not apply.
    return not (
        subscription.fields
        and row.action == "updated"
        and not set(row.changed) & set(subscription.fields)
    )


def _matches_plugin_event(
    event: PluginEventOutbox,
    emitter: str,
    emitter_placed: Iterable[int],
    subscription: WebhookSubscription,
    reach: InstallReach | None = None,
) -> bool:
    """Whether one plug-in event belongs in this subscription's batch.

    An event about an initiative reaches a subscription in that initiative, or
    the community's. One about no initiative — a vendor organization is not an
    initiative — reaches the community's, and one narrowed to an initiative
    the emitting plug-in is placed in too. A subscription an installed plug-in
    registered also answers to its reach (:meth:`InstallReach.hears_plugin`),
    in the initiative the event lands in.
    """
    if event.event_type not in subscription.event_types:
        return False
    lands_in = event.initiative_id
    if subscription.initiative_id is not None:
        if lands_in is None and subscription.initiative_id in set(emitter_placed):
            lands_in = subscription.initiative_id
        if lands_in != subscription.initiative_id:
            return False
    return subscription.plugin_install_id is None or (
        reach is not None
        and reach.hears_plugin(emitter, lands_in)
        and reach.heard(event.occurred_at)
    )


def _matches_demo_event(
    event: PluginEventOutbox,
    subscription: WebhookSubscription,
    reach: InstallReach | None,
) -> bool:
    """Whether one of the demo's events belongs in this subscription's batch:
    it is a subscription of the install the event is addressed to, which is
    live and whose grant holds the community-admin standing."""
    return (
        event.event_type in subscription.event_types
        and subscription.plugin_install_id == event.install_id
        and reach is not None
        and reach.heard(event.occurred_at)
        and reach.administers
    )


def _envelope(
    subscription: WebhookSubscription,
    txn_id: int,
    rows: list[EventOutbox],
    *,
    guild_ref: str,
    actor_ref: str | None,
    actor_plugin: str | None = None,
    plugin_events: Sequence[tuple[PluginEventOutbox, str | None]] = (),
    community: CommunityTools = BUILT_IN,
    person_refs: Mapping[int, str] | None = None,
) -> dict[str, Any]:
    """One transaction's matching rows as a single envelope.

    Carries identifiers and changed column NAMES only. A consumer reads current
    state back through the REST API, where the gates apply to the read.

    The guild and the actor arrive already named for this subscriber — minted
    by the caller, which is where the session is. Everything else is a
    per-guild-schema id, which says nothing without the guild;
    ``subscription_id`` included, and that one is what a receiver matches a
    delivery to its own record by.

    ``actor_plugin`` is the ``public_id`` of the plug-in whose request wrote the
    change, so a plug-in can recognise its own writes. It is set independently of
    ``actor_ref``: a plug-in acting as its community names no person.

    ``plugin_events`` are the events plug-ins emitted in the transaction, each with
    its emitter's ``public_id`` (``None`` for one of the demo's own events,
    which no plug-in emits). Each is one entry in ``changes`` carrying its
    payload, and the initiative it landed in for this subscription: its own,
    or for one about no initiative, the initiative the subscription is
    narrowed to (``None`` for the community's).

    A tool plug-in's tables, the resource's and its parents', are named by
    their kinds (``community``), as its routes address them.

    ``person_refs`` names, in this subscriber's terms, the users the rows are
    about that it may be told of (:func:`_people_heard`). A change about one
    carries ``person_ref``; every other change carries no such key.

    A change to the community itself (someone joined or left it) names it by
    ``guild_ref``, the reference ``community_ref`` carries, and never by its
    id.
    """
    named = person_refs or {}
    first = rows[0] if rows else plugin_events[0][0]
    return {
        "event_id": _event_id(subscription.id, txn_id),
        "subscription_id": subscription.id,
        "community_ref": guild_ref,
        "actor_ref": actor_ref,
        "actor_plugin": actor_plugin,
        "occurred_at": first.occurred_at.isoformat(),
        "changes": [
            {
                "event_type": _event_type(row, community),
                "initiative_id": row.initiative_id,
                "resource": {
                    "type": community.name(row.resource_type),
                    # The community itself is named as the envelope names it:
                    # by this subscriber's reference, never by its id.
                    "id": (
                        guild_ref
                        if row.resource_type == webhook_events.COMMUNITIES
                        else row.resource_id
                    ),
                },
                # The addressable resources between that one and the
                # initiative, innermost first. Identifiers only, read back
                # through the routes that serve them.
                "parents": [
                    {**parent, "type": community.name(parent["type"])}
                    for parent in row.parents
                ],
                "action": row.action,
                "changed": list(row.changed),
                **(
                    {"person_ref": named[row.person_user_id]}
                    if row.person_user_id in named
                    else {}
                ),
            }
            for row in rows
        ]
        + [
            {
                "event_type": event.event_type,
                "initiative_id": (
                    event.initiative_id
                    if event.initiative_id is not None
                    else subscription.initiative_id
                ),
                "plugin": emitter,
                "payload": event.payload,
            }
            for event, emitter in plugin_events
        ],
    }


#: Both change logs, as the transactions a subscription may be owed.
_LOG = (
    "(SELECT id, txn_id FROM event_outbox"
    " UNION ALL SELECT id, txn_id FROM plugin_event_outbox)"
)
#: Transaction ``o`` is not yet delivered or dead-lettered for subscription
#: ``s``.
_UNSETTLED = (
    "NOT EXISTS (SELECT 1 FROM webhook_deliveries d"
    " WHERE d.subscription_id = s.id AND d.txn_id = o.txn_id"
    " AND (d.delivered_at IS NOT NULL OR d.dead_lettered_at IS NOT NULL))"
)
#: None of subscription ``s``'s batches is waiting, for its backoff or for a
#: pass.
_NOT_WAITING = (
    "NOT EXISTS (SELECT 1 FROM webhook_deliveries w"
    " WHERE w.subscription_id = s.id"
    " AND w.delivered_at IS NULL AND w.dead_lettered_at IS NULL"
    " AND w.next_attempt_at > :now)"
)
#: The transactions subscription ``:sid`` is owed, oldest first.
_PENDING = (
    "SELECT o.txn_id FROM " + _LOG + " o, (SELECT CAST(:sid AS integer) AS id) s"
    " WHERE pg_visible_in_snapshot(o.txn_id::text::xid8, pg_current_snapshot())"
    " AND " + _UNSETTLED + " AND " + _NOT_WAITING + " GROUP BY o.txn_id"
    " ORDER BY min(o.id) ASC LIMIT :limit"
)


async def _pending_transactions(
    session: AsyncSession, subscription_id: int, *, now: datetime
) -> list[int]:
    """Settled transactions this subscription still owes, oldest first.

    Ordered by the first outbox id each transaction wrote, so batches arrive
    roughly in the order they were created. Settled means the writing
    transaction is committed in our snapshot — checked per transaction, never
    against the snapshot's xmin floor, which an unrelated long-running
    transaction pins. Eligibility is "no ledger row yet" or "a row that failed
    and is out of backoff" — there is no position to maintain, so a transaction
    missed by one pass is simply still pending.

    Nothing is owed while one of the subscription's batches is waiting, for its
    backoff or for the pass that holds it: the rest of the backlog waits behind
    it, on every pass, until it is delivered or dead-lettered.

    This runs as the system login with BYPASSRLS (``_drain_subscription`` and
    ``_next_due`` route it so), which is what keeps it a two-column scan of the
    log rather than a policy evaluation per row. It therefore names transactions the
    owner may see nothing of; the per-transaction read that follows, in the
    owner's context, is where that is decided.
    """
    rows = await session.exec(
        text(_PENDING).bindparams(sid=subscription_id, now=now, limit=BATCH_LIMIT)
    )
    return [row[0] for row in rows]


async def _next_due(
    session: AsyncSession, guild_id: int, subscription_ids: Sequence[int], now: datetime
) -> datetime | None:
    """When the subscriptions are next owed a delivery: now while one is owed a
    transaction and not waiting on a batch, else the earliest retry."""
    await set_rls_context(session, SystemMaintenance(guild_id))
    for subscription_id in subscription_ids:
        if await _pending_transactions(session, subscription_id, now=now):
            return now
    return (
        await session.exec(
            select(func.min(WebhookDelivery.next_attempt_at)).where(
                ids_in(col(WebhookDelivery.subscription_id), subscription_ids),
                col(WebhookDelivery.delivered_at).is_(None),
                col(WebhookDelivery.dead_lettered_at).is_(None),
            )
        )
    ).one()


async def due_outside(guild_id: int, now: datetime) -> datetime | None:
    """What the daily reconcile asks of the ``webhooks`` sweep: the visit's own
    next due time, on a session that may read it as the system login."""
    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, SystemGuild(guild_id))
        # The subscriptions a visit serves, whatever their plug-ins may hear.
        served = [row.id for row in await session.exec(_roster(()))]
        return await _next_due(session, guild_id, served, now)


async def _claim(
    session: AsyncSession,
    subscription: WebhookSubscription,
    txn_id: int,
    *,
    now: datetime,
) -> bool:
    """Take one transaction for this pass, or report that someone else has it.

    The ledger's primary key is the claim: an insert conflicting with a live row
    updates nothing and returns nothing, so the racing replica stands down. A
    row that exists but is out of backoff is re-taken by extending its lease.
    """
    result = await session.exec(
        text(
            "INSERT INTO webhook_deliveries "
            "  (subscription_id, txn_id, attempts, next_attempt_at) "
            "VALUES (:sid, :txn, 0, :lease) "
            "ON CONFLICT (subscription_id, txn_id) DO UPDATE "
            "  SET next_attempt_at = :lease "
            "  WHERE webhook_deliveries.delivered_at IS NULL "
            "    AND webhook_deliveries.dead_lettered_at IS NULL "
            "    AND (webhook_deliveries.next_attempt_at IS NULL "
            "         OR webhook_deliveries.next_attempt_at <= :now) "
            "RETURNING attempts"
        ).bindparams(
            sid=subscription.id,
            txn=txn_id,
            lease=now + outbox_ledger.LEASE,
            now=now,
        )
    )
    claimed = result.first() is not None
    await session.commit()
    return claimed


async def _settle(
    session: AsyncSession,
    subscription: WebhookSubscription,
    txn_id: int,
    *,
    now: datetime,
    accepted: bool,
) -> tuple[bool, datetime | None]:
    """Record the outcome. Returns whether this call dead-lettered the batch,
    and when a refused batch is next tried.

    ``delivered_at IS NULL`` in the predicate keeps a pass whose lease lapsed
    mid-flight from reopening a batch another pass has already completed. A
    refusal backs off by the ledger's schedule, and one after its last wait
    dead-letters the batch.
    """
    if accepted:
        statement = text(
            "UPDATE webhook_deliveries "
            "SET delivered_at = :now, next_attempt_at = NULL "
            "WHERE subscription_id = :sid AND txn_id = :txn AND delivered_at IS NULL "
            "RETURNING false, NULL::timestamptz"
        ).bindparams(now=now, sid=subscription.id, txn=txn_id)
    else:
        deliveries: Table = WebhookDelivery.__table__
        statement = outbox_ledger.back_off(
            deliveries,
            and_(
                deliveries.c.subscription_id == subscription.id,
                deliveries.c.txn_id == txn_id,
                deliveries.c.delivered_at.is_(None),
            ),
            now=now,
            due="next_attempt_at",
            lease=None,
            spent="dead_lettered_at",
        ).returning(
            deliveries.c.dead_lettered_at.is_not(None), deliveries.c.next_attempt_at
        )
    result = await session.exec(statement)
    row = result.first()
    await session.commit()
    return (bool(row[0]), row[1]) if row is not None else (False, None)


def _emitter_placed() -> Any:
    """The initiatives a plug-in event's emitting install is placed in."""
    return (
        select(func.array_agg(PluginPlacement.initiative_id))
        .where(PluginPlacement.install_id == PluginEventOutbox.install_id)
        .scalar_subquery()
    )


async def _drain_subscription(
    session: AsyncSession,
    subscription: WebhookSubscription,
    *,
    guild_id: int,
    now: datetime,
    reach: InstallReach | None = None,
    plugin_ids: Mapping[str, str] | None = None,
    subscriber: str | None = None,
    community: CommunityTools = BUILT_IN,
) -> None:
    """Deliver one subscription's pending transactions, within its own scope.

    What this subscription may be told is ``_matches``: its event types, its
    column filter, and the initiative it names. Nothing reads an account's
    standing, because a subscription has no account — see the module docstring
    for why the scope is the decision.

    Two contexts, and the split is about privilege rather than authorization.
    The candidate scan runs as the system login, because under a guild role
    every row of the log goes through ``initiative_access()`` before the cheap
    filters get a look, and the scan touches the whole log every pass to find
    the handful still owed: measured 3.5s a scan against 1.7ms, on the same
    rows. That login is granted exactly what the scan reads and no more —
    ``SELECT (id, txn_id)`` on the log and five ledger columns, in
    ``SYSTEM_GUILD_MAINTENANCE_GRANTS`` — so the work below, which reads what a
    row says and writes the ledger, routes into the guild's own role for it.

    Routed with ``guild_id`` alone: a poller is not anybody, so it carries no
    user and no role, and the policies admit it by the connection's own login.

    ``reach`` is what the plug-in that registered this subscription may hear, read
    with the roster; ``plugin_ids`` maps an install's ``listing_uid`` to its
    registration's ``public_id``, for naming the plug-in that wrote a change.
    ``subscriber`` is the ``public_id`` of the plug-in that registered this
    subscription, whose sector its deliveries name the guild and people in.
    Transactions outside the reach are settled like any other non-match, so
    they are not delivered later either. ``community`` is the community's
    tools, read with the roster.
    """
    if subscription.plugin_install_id is not None and subscriber is None:
        # Its plug-in has no registration here to name anything for; what it
        # is owed waits for one.
        return
    await set_rls_context(session, SystemMaintenance(guild_id))
    pending = await _pending_transactions(session, subscription.id, now=now)

    await set_rls_context(session, SystemGuild(guild_id))

    for txn_id in pending:
        if not await _claim(session, subscription, txn_id, now=now):
            # Another pass has this batch, so the ones after it wait for that
            # pass rather than overtaking it.
            return

        # The writing plug-in's listing rides along with each row, so naming it
        # costs no statement of its own.
        rows = list(
            await session.exec(
                select(EventOutbox, GuildPlugin.listing_uid)
                .outerjoin(GuildPlugin, GuildPlugin.id == EventOutbox.actor_install_id)
                .where(EventOutbox.txn_id == txn_id)
                .order_by(EventOutbox.id.asc())
            )
        )
        heard = await community.asked(session, (row for row, _listing_uid in rows))
        matched = [
            (row, listing_uid)
            for row, listing_uid in rows
            if _matches(row, subscription, reach, heard)
        ]
        batch = [row for row, _listing_uid in matched]
        # An emitter is named by its install's listing, so an install that is
        # gone emits to nobody.
        plugin_events: list[tuple[PluginEventOutbox, str | None]] = []
        for event, listing_uid, placed in await session.exec(
            select(PluginEventOutbox, GuildPlugin.listing_uid, _emitter_placed())
            .outerjoin(GuildPlugin, GuildPlugin.id == PluginEventOutbox.install_id)
            .where(PluginEventOutbox.txn_id == txn_id)
            .order_by(PluginEventOutbox.id.asc())
        ):
            if event.event_type in webhook_events.DEMO_EVENT_TYPES:
                if _matches_demo_event(event, subscription, reach):
                    plugin_events.append((event, None))
                continue
            emitter = (plugin_ids or {}).get(listing_uid or "")
            if emitter is not None and _matches_plugin_event(
                event, emitter, placed or (), subscription, reach
            ):
                plugin_events.append((event, emitter))
        if not batch and not plugin_events:
            # Nothing in this transaction was for this subscriber. Record it so
            # it is not reconsidered every pass; no request was made, so nothing
            # is claimed about the target.
            await _settle(session, subscription, txn_id, now=now, accepted=True)
            continue

        # One transaction, one actor — the batch is what a single request
        # touched. Named for this subscriber, in the sector its plug-in or its
        # own registration gives it. A plug-in's events name the plug-in that emitted
        # them and no person.
        if batch:
            actor_id = batch[0].actor_user_id
            actor_listing = matched[0][1]
            actor_plugin = (
                None
                if batch[0].actor_install_id is None or actor_listing is None
                else (plugin_ids or {}).get(actor_listing)
            )
        else:
            actor_id, actor_plugin = None, plugin_events[0][1]
        people = _people_heard(batch, reach)
        named = await webhook_refs.name_for_subscriber(
            guild_id=guild_id,
            plugin=subscriber,
            subscription_id=subscription.id,
            actor_ids={*people, *(() if actor_id is None else (actor_id,))},
        )
        if named is None:
            # Deleted while this pass read it: there is nobody to tell.
            continue
        guild_ref, actor_refs = named

        accepted = await deliver(
            target_url=subscription.target_url,
            secret=subscription.hmac_secret,
            envelope=_envelope(
                subscription,
                txn_id,
                batch,
                guild_ref=guild_ref,
                actor_ref=None if actor_id is None else actor_refs[actor_id],
                actor_plugin=actor_plugin,
                plugin_events=plugin_events,
                community=community,
                person_refs={user_id: actor_refs[user_id] for user_id in people},
            ),
        )
        dead_lettered, retry_at = await _settle(
            session, subscription, txn_id, now=now, accepted=accepted
        )
        if dead_lettered:
            logger.warning(
                "webhook delivery dead-lettered: subscription=%s txn=%s origin=%s",
                subscription.id,
                txn_id,
                _origin_of(subscription.target_url),
            )
        elif not accepted:
            if retry_at is not None:
                # A retry due before the next timer tick is woken for, so the
                # first backoff steps keep their timing.
                delay = (retry_at - now).total_seconds()
                if delay < RETRY_WAKE_WITHIN_SECONDS:
                    asyncio.get_running_loop().call_later(
                        delay, sweep_timers.wake, "webhooks", guild_id
                    )
            # Deliver in order: hold the rest of this subscription's backlog
            # until the refused batch gets through. Later passes hold it too
            # (_pending_transactions). Once dead-lettered there is nothing left
            # to wait on, so later transactions proceed instead of queuing
            # behind a batch that will never be retried again.
            return


def _roster(live_listings: Iterable[str]):
    """The active subscriptions, each with what its plug-in may hear right now.

    One statement for the whole guild. A subscription a plug-in registered is
    joined to its install: live when the install is enabled and its
    registration is (``live_listings``, the listings of the live registrations,
    by the rule the install standing reads), the initiatives it is
    placed in, and the scopes its seat granted. A subscription no plug-in
    registered carries NULLs there and is not asked about any of it.
    """
    placed = (
        select(func.array_agg(PluginPlacement.initiative_id))
        .where(PluginPlacement.install_id == WebhookSubscription.plugin_install_id)
        .scalar_subquery()
    )
    live = and_(
        GuildPlugin.enabled.is_(True),
        ids_in(GuildPlugin.listing_uid, live_listings),
    )
    return (
        select(
            WebhookSubscription.id,
            WebhookSubscription.plugin_install_id,
            live.label("live"),
            placed.label("placed"),
            GuildPlugin.granted_scopes,
            GuildPlugin.listing_uid,
        )
        .outerjoin(GuildPlugin, GuildPlugin.id == WebhookSubscription.plugin_install_id)
        .where(
            WebhookSubscription.active.is_(True),
            # An install that is gone is drained to nobody: its subscription
            # carries no foreign key to it, so the join is what asks.
            or_(
                WebhookSubscription.plugin_install_id.is_(None),
                GuildPlugin.id.is_not(None),
            ),
        )
        .order_by(WebhookSubscription.id.asc())
    )


#: Communities with an active subscription, as this process last read them.
#: Each ``webhooks`` visit keeps it current; a subscription created or enabled
#: arms one at once.
_subscribed: set[int] = set()


async def hint(payload: str) -> None:
    """A committed transaction wrote to a community's log. Registered on the
    capture's channel beside the room sink; a community with no active
    subscription is left alone."""
    schema, _, _txn = payload.partition(":")
    guild_id = room_sink.schema_guild_id(schema)
    if guild_id in _subscribed:
        sweep_timers.wake("webhooks", guild_id)


async def drain_guild(
    session: AsyncSession, guild_id: int, *, now: datetime | None = None
) -> datetime | None:
    """Deliver what the community's subscriptions are owed. Returns when they
    are next owed something."""
    now = now or datetime.now(UTC)
    # Read the subscription roster with full guild authority: which targets are
    # registered is guild configuration, not initiative content. What each of
    # them may then SEE is decided per subscription in _drain_subscription:
    # the scope it names and, for one a plug-in registered, the plug-in's reach.
    registrations = (await load_registrations()).values()
    plugin_ids = {r.listing_uid: r.public_id for r in registrations if r.listing_uid}
    live_listings = [
        r.listing_uid for r in registrations if r.listing_uid and r.live_in(guild_id)
    ]
    # When each install was last back from a suspension, from the install index.
    async with db_session.SystemSessionLocal() as system_session:
        resumed = dict(
            (
                await system_session.exec(
                    select(PluginInstall.install_id, PluginInstall.resumed_at).where(
                        PluginInstall.guild_id == guild_id,
                        col(PluginInstall.resumed_at).is_not(None),
                    )
                )
            ).all()
        )
    await set_rls_context(session, SystemGuild(guild_id))
    # Ids, not instances: each pass ends by expunging the identity map (ids
    # repeat across guild schemas), and an instance held across that is detached.
    roster = [
        (
            row.id,
            None
            if row.plugin_install_id is None
            else InstallReach.from_row(
                live=row.live,
                placed=row.placed,
                granted_scopes=row.granted_scopes,
                resumed_at=resumed.get(row.plugin_install_id),
            ),
            None
            if row.plugin_install_id is None
            else plugin_ids.get(row.listing_uid or ""),
        )
        for row in await session.exec(_roster(live_listings))
    ]
    if not roster:
        _subscribed.discard(guild_id)
        return None
    _subscribed.add(guild_id)
    # The set this process keeps for the schema's stamp, built where it has none.
    stamp = await session.scalar(select(schema_stamp(guild_id)))
    community = CommunityTools(await tool_set(session, stamp_tools(stamp)))
    for subscription_id, reach, subscriber in roster:
        try:
            subscription = await session.get(WebhookSubscription, subscription_id)
            if subscription is None or not subscription.active:
                continue
            await _drain_subscription(
                session,
                subscription,
                guild_id=guild_id,
                now=now,
                reach=reach,
                plugin_ids=plugin_ids,
                subscriber=subscriber,
                community=community,
            )
        except Exception:
            logger.exception(
                "outbox drain failed: guild=%s subscription=%s",
                guild_id,
                subscription_id,
            )
            await session.rollback()
        finally:
            session.expunge_all()
            await set_rls_context(session, SystemGuild(guild_id))
    return await _next_due(session, guild_id, [row[0] for row in roster], now)


async def expire_deliveries(session: AsyncSession, expiring: Expiring) -> None:
    """Drop the ledger rows naming transactions the change log let go: they go
    with the events they describe, so the pair stays the same size."""
    if not expiring.expired_txns:
        return
    await session.exec(
        text("DELETE FROM webhook_deliveries WHERE txn_id = ANY(:txn_ids)").bindparams(
            txn_ids=sorted(expiring.expired_txns)
        )
    )
    logger.info("outbox retention: transactions=%s", len(expiring.expired_txns))
