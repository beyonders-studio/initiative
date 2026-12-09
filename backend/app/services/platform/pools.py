"""Pools: what several communities share, written by billing alone.

A pool holds caps on storage, people and monthly credits (``public.pools``).
A community draws on the pool its ``guild_administration.pool_id`` names, and
every community on the one that is the whole deployment's. Each check here
runs after the community's own, in the transaction that then writes, under a
lock on each pool, as the community's own checks lock the community:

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
every community's; a community's own role reads no pool. Where billing shares
nothing out there is no pool, and each check finds none and returns.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, and_, func, or_, true
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import CodedError
from app.core.messages import (
    AttachmentMessages,
    AuthMessages,
    BillingMessages,
    GuildMessages,
)
from app.db import cohorts
from app.db.advisory_locks import LockNamespace, advisory_lock
from app.models.platform.billing import Pool
from app.models.platform.guild import CommunityStatus, Guild, GuildMembership
from app.models.platform.guild_administration import GuildAdministration
from app.models.platform.user import User, UserStatus
from app.schemas.platform.billing import PoolFields


async def _pools(system: AsyncSession, guild_id: int) -> list[Pool]:
    """The pools ``guild_id`` draws on, the deployment's among them."""
    own = (
        select(GuildAdministration.pool_id)
        .where(GuildAdministration.guild_id == guild_id)
        .scalar_subquery()
    )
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


async def _stored(system: AsyncSession, pool: Pool) -> int:
    """What the communities drawing on ``pool`` store."""
    return int(
        (
            await system.exec(
                select(func.coalesce(func.sum(GuildAdministration.storage_bytes), 0))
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
    transaction that then stores the upload, with what that transaction let
    in before it among ``incoming_bytes``."""
    async with cohorts.system_session(None) as system:
        for pool in await _pools(system, guild_id):
            if pool.max_storage_bytes is None:
                continue
            await advisory_lock(session, LockNamespace.POOL_STORAGE, pool.id)
            if await _stored(system, pool) + incoming_bytes > pool.max_storage_bytes:
                from app.services.tenant.attachments import StorageQuotaExceededError

                raise StorageQuotaExceededError(AttachmentMessages.POOL_STORAGE_FULL)


async def storage_left(guild_id: int) -> int | None:
    """What the pools ``guild_id`` draws on still allow it to store, or
    ``None`` when none has a storage cap. A reading for planning, as
    ``attachments.storage_left`` is."""
    left: int | None = None
    async with cohorts.system_session(None) as system:
        for pool in await _pools(system, guild_id):
            if pool.max_storage_bytes is not None:
                room = max(0, pool.max_storage_bytes - await _stored(system, pool))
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
    async with cohorts.system_session(None) as system:
        for pool in await _pools(system, guild_id):
            if pool.max_users is None or pool.whole_deployment:
                continue
            await advisory_lock(session, LockNamespace.POOL_USERS, pool.id)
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
        accounts = (
            await system.exec(
                select(func.count())
                .select_from(User)
                .where(col(User.status) == UserStatus.active)
            )
        ).one()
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
