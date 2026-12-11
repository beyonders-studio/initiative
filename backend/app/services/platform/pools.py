"""Pools: what several communities share, written by billing alone.

A pool holds caps on storage, people and monthly credits (``public.pools``).
A community draws on the pool its ``guild_administration.pool_id`` names, and
every community on the one that is the whole deployment's. Each check here
runs after the community's own, in the transaction that writes, under a lock
on each pool, as the community's own checks lock the community:

- an upload: what the pool's communities store, and the upload, against
  ``max_storage_bytes``;
- a join: the pool's members, each counted once and guests not at all,
  against ``max_users``. Somebody already a member of one of its communities
  takes nothing more;
- an account made, or made active again: the deployment's active accounts,
  against the deployment pool's ``max_users``;
- a credit spend: in the database, by the trigger on the spends
  (``app.db.credits``).

A community in the trash draws on nothing.

The pools and the use they add up are read on the system engine, which reads
every community's; a community's own role reads no pool. Each read is a
session of its own, let go before a check waits for a pool's lock, so the
checks waiting hold none of the system's connections. Where billing shares
nothing out there is no pool, and each check finds none and returns.

Billing works out how much of each pool is used, and tells the people it names
as each limit fills up (:func:`queue_usage_notice`).
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, and_, func, or_, text, true
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.capabilities import (
    Capability,
    holds,
    standing_capabilities,
)
from app.core.errors import CodedError
from app.core.messages import (
    AttachmentMessages,
    AuthMessages,
    BillingMessages,
    GuildMessages,
)
from app.db import cohorts
from app.db.advisory_locks import LockNamespace, advisory_lock
from app.models.platform.billing import BillingAccess, Pool
from app.models.platform.guild import CommunityStatus, Guild, GuildMembership
from app.models.platform.guild_administration import GuildAdministration
from app.models.platform.notification import NotificationType
from app.models.platform.user import User, UserStatus
from app.schemas.platform.billing import PoolFields


async def _pools(guild_id: int) -> list[Pool]:
    """The pools ``guild_id`` draws on, the deployment's among them."""
    own = (
        select(GuildAdministration.pool_id)
        .where(GuildAdministration.guild_id == guild_id)
        .scalar_subquery()
    )
    async with cohorts.system_session(None) as system:
        return list(
            (
                await system.exec(
                    select(Pool)
                    .where(or_(col(Pool.whole_deployment), col(Pool.id) == own))
                    .order_by(col(Pool.id))
                )
            ).all()
        )


def _drawing(pool: Pool) -> ColumnElement[bool]:
    """The communities drawing on ``pool``, read beside their ``guilds`` row:
    none in the trash."""
    return and_(
        true() if pool.whole_deployment else GuildAdministration.pool_id == pool.id,
        col(Guild.status) != CommunityStatus.deleted,
    )


async def _stored(pool: Pool) -> int:
    """What the communities drawing on ``pool`` store."""
    async with cohorts.system_session(None) as system:
        return int(
            (
                await system.exec(
                    select(
                        func.coalesce(func.sum(GuildAdministration.storage_bytes), 0)
                    )
                    .join(Guild, col(Guild.id) == GuildAdministration.guild_id)
                    .where(_drawing(pool))
                )
            ).one()
        )


async def assert_pool_storage(
    session: AsyncSession, *, guild_id: int, incoming_bytes: int
) -> None:
    """Refuse an upload that would take a pool ``guild_id`` draws on past its
    ``max_storage_bytes``. Called as ``enforce_storage_quota`` is, in the
    transaction that has stored the upload, with what that transaction let
    in before it among ``incoming_bytes``."""
    for pool in await _pools(guild_id):
        if pool.max_storage_bytes is None:
            continue
        await advisory_lock(session, LockNamespace.POOL_STORAGE, pool.id)
        if await _stored(pool) + incoming_bytes > pool.max_storage_bytes:
            from app.services.tenant.attachments import StorageQuotaExceededError

            raise StorageQuotaExceededError(AttachmentMessages.POOL_STORAGE_FULL)


async def storage_left(guild_id: int) -> int | None:
    """What the pools ``guild_id`` draws on still allow it to store, or
    ``None`` when none has a storage cap. A reading for planning, as
    ``attachments.storage_left`` is."""
    left: int | None = None
    for pool in await _pools(guild_id):
        if pool.max_storage_bytes is not None:
            room = max(0, pool.max_storage_bytes - await _stored(pool))
            left = room if left is None else min(left, room)
    return left


async def assert_pool_users(
    session: AsyncSession, *, guild_id: int, user_id: int
) -> None:
    """Refuse a member joining ``guild_id`` when its pool is at its
    ``max_users`` and they are not a member of any of its communities yet.
    Called as ``assert_member_capacity`` is, in the transaction that then adds
    the member. The deployment's pool counts accounts, not members
    (:func:`assert_account_room`)."""
    for pool in await _pools(guild_id):
        if pool.max_users is None or pool.whole_deployment:
            continue
        await advisory_lock(session, LockNamespace.POOL_USERS, pool.id)
        async with cohorts.system_session(None) as system:
            members, already = (
                await system.exec(
                    select(
                        func.count(func.distinct(GuildMembership.user_id)),
                        func.coalesce(
                            func.bool_or(col(GuildMembership.user_id) == user_id),
                            False,
                        ),
                    )
                    .join(
                        GuildAdministration,
                        col(GuildAdministration.guild_id) == GuildMembership.guild_id,
                    )
                    .join(Guild, col(Guild.id) == GuildMembership.guild_id)
                    .where(_drawing(pool), col(GuildMembership.guest_until).is_(None))
                )
            ).one()
        if not already and members >= pool.max_users:
            from app.services.platform.guilds import GuildCapacityError

            raise GuildCapacityError(GuildMessages.POOL_USER_LIMIT_REACHED)


async def _active_accounts(system: AsyncSession) -> int:
    return (
        await system.exec(
            select(func.count())
            .select_from(User)
            .where(col(User.status) == UserStatus.active)
        )
    ).one()


async def deployment_accounts(system: AsyncSession) -> int | None:
    """The deployment's active accounts, while its pool caps people; ``None``
    otherwise. Read on the system engine."""
    capped = (
        await system.exec(
            select(Pool.id).where(
                col(Pool.whole_deployment), col(Pool.max_users).is_not(None)
            )
        )
    ).one_or_none()
    return None if capped is None else await _active_accounts(system)


async def account_room(session: AsyncSession) -> bool:
    """Whether the deployment's pool, if it caps people, has room for one more
    active account. Asked in the transaction that then makes the account, or
    makes one active again, which holds the pool's lock until it ends."""
    async with cohorts.system_session(None) as system:
        cap = (
            await system.exec(
                select(Pool.id, Pool.max_users).where(col(Pool.whole_deployment))
            )
        ).one_or_none()
    if cap is None or cap[1] is None:
        return True
    await advisory_lock(session, LockNamespace.POOL_USERS, cap[0])
    async with cohorts.system_session(None) as system:
        accounts = await _active_accounts(system)
    return accounts < cap[1]


async def assert_account_room(session: AsyncSession) -> None:
    """Refuse making an account active again when the deployment's pool is
    full (:func:`account_room`)."""
    if not await account_room(session):
        raise CodedError(AuthMessages.ACCOUNT_LIMIT_REACHED, 403)


async def pool_id(session: AsyncSession, ref: str) -> int:
    """The pool billing calls ``ref``, read under billing's role. A pool this
    deployment does not hold refuses the community that names it."""
    found = (await session.exec(select(Pool.id).where(Pool.ref == ref))).one_or_none()
    if found is None:
        raise CodedError(BillingMessages.POOL_NOT_FOUND, 404)
    return found


async def apply_pool_sync(
    session: AsyncSession, *, ref: str, version: int, fields: PoolFields | None
) -> int:
    """Bring the pool billing calls ``ref`` to its state at ``version``, if
    that is newer than the one it holds, and answer with the version held.
    ``fields`` of ``None`` removes the pool: its communities draw on none,
    and only its reference and the version are kept, so an older state
    arriving late is not taken. Under billing's role, which writes the pools
    and nothing else here."""
    row = (
        await session.exec(select(Pool).where(Pool.ref == ref).with_for_update())
    ).one_or_none()
    if row is not None and version <= row.billing_version:
        return row.billing_version
    if fields is None:
        if row is not None:
            # Its communities' ``pool_id`` goes with it (ON DELETE SET NULL).
            await session.delete(row)
            await session.flush()
            row = None
        fields = PoolFields(
            whole_deployment=False,
            max_storage_bytes=None,
            max_users=None,
            monthly_credits=None,
        )
    if fields.whole_deployment:
        other = (
            await session.exec(
                select(Pool.id).where(col(Pool.whole_deployment), Pool.ref != ref)
            )
        ).one_or_none()
        if other is not None:
            raise CodedError(BillingMessages.POOL_DEPLOYMENT_TAKEN, 409)
    if row is None:
        row = Pool(ref=ref, billing_version=version)
    row.billing_version = version
    row.whole_deployment = fields.whole_deployment
    row.max_storage_bytes = fields.max_storage_bytes
    row.max_users = fields.max_users
    row.monthly_credits = fields.monthly_credits
    session.add(row)
    await session.flush()
    return version


async def billing_owners() -> list[int]:
    """Every active account holding ``billing.control``: who hears of the
    whole server's pool, whom billing can't name."""
    async with cohorts.system_session(None) as system:
        rows = await system.exec(
            select(User.id)
            .where(holds(Capability.BILLING_CONTROL))
            .order_by(col(User.id))
        )
        return list(rows.all())


#: A line in the person's bell, or a notice on its way there, already carries
#: the key.
_TOLD = """
SELECT 1 FROM public.notifications
 WHERE user_id = :user AND type = 'pool_usage' AND data->>'key' = :key
UNION ALL
SELECT 1 FROM public.notice_outbox
 WHERE user_id = :user AND type = 'pool_usage' AND data->>'key' = :key
LIMIT 1
"""


async def queue_usage_notice(
    *, key: str, ref: str, user_id: int, limit: str, percent: int
) -> bool:
    """Tell one person how much of a pool's limit its communities have used: a
    bell line and a letter in their language, leading to where they open
    billing. True when they are told.

    Only while the account is active and may open billing: by a ``billing.*``
    capability, or by billing's yes. The whole server's pool is told only to a
    capability holder. A key already told tells nobody again. On the system
    engine, which writes every account's notices."""
    from app.services import email as email_service
    from app.services.platform import notice_outbox

    async with cohorts.system_session(None) as system:
        whole = (
            await system.exec(select(Pool.whole_deployment).where(Pool.ref == ref))
        ).one_or_none()
        if whole is None:
            raise CodedError(BillingMessages.POOL_NOT_FOUND, 404)
        user = await system.get(User, user_id)
        if user is None or user.status != UserStatus.active:
            return False
        staff = any(
            capability.value.startswith("billing.")
            for capability in standing_capabilities(user.role, user.status)
        )
        if not staff:
            access = await system.get(BillingAccess, user_id)
            if whole or access is None or not access.opens_billing:
                return False
        # One alert at a time per person, so a key is told once.
        await advisory_lock(system, LockNamespace.POOL_NOTICE, user_id)
        told = await system.exec(text(_TOLD), params={"user": user_id, "key": key})
        if told.first() is not None:
            return False
        path = "/settings/operator/billing" if staff else "/profile/billing"
        letter = email_service.pool_usage_pieces(
            limit=limit,
            percent=percent,
            whole_deployment=whole,
            path=path,
            locale=user.locale or "en",
        )
        data = {
            "key": key,
            "limit": limit,
            "percent": percent,
            "whole_deployment": whole,
            "target_path": path,
        }
        await notice_outbox.enqueue(
            system,
            [
                notice_outbox.row(
                    user_id,
                    None,
                    NotificationType.pool_usage,
                    data,
                    email_subject=letter.subject,
                    email_headline=letter.headline,
                    email_body=letter.body,
                    email_link=letter.link,
                    email_link_label=letter.link_label,
                )
            ],
        )
        await system.commit()
    return True
