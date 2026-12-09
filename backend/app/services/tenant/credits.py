"""A community's credits: what is left of them, and spending them.

Billing writes what a community has (``public.guild_administration``: the
allowance and the extras), and the community's own schema records what it
spent (``app.models.tenant.credits``). Every spend is written here, on the
system engine routed to the community by its id alone, and the trigger on
``credit_spends`` (``app.db.credits``) applies the spending rules.

Two spenders: a listing the package marks mandatory, through its install
(``/installation/credits``), and Initiative's own AI (:data:`PLATFORM_SPENDER`,
``app.services.ai_provider``). Units become credits in one place,
:func:`credits_for`, at the package's rates, exact to a tenth. With no billing
(:func:`metered`) there is no pool, and nothing is spent.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import func, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import cohorts
from app.db import session as db_session
from app.db.credits import NO_CREDITS_CONSTRAINT
from app.db.errors import dbapi_constraint
from app.db.request_context import SystemGuild
from app.db.session import set_rls_context
from app.models.platform.guild import Guild
from app.models.platform.guild_administration import GuildAdministration
from app.models.platform.marketplace_registry import (
    STATUS_ROW_ID,
    MarketplaceRegistryStatus,
)
from app.models.tenant.credits import PLATFORM_SPENDER, Credits, CreditSpend
from app.services.marketplace import package_terms

__all__ = [
    "PLATFORM_SPENDER",
    "NoCredits",
    "Pool",
    "Reservation",
    "Spent",
    "credits_for",
    "metered",
    "platform_rates",
    "read_pool",
    "record",
    "reserve",
    "settle",
]

#: The UTC month, as the trigger reads it.
_PERIOD = func.to_char(func.timezone("UTC", func.now()), "YYYY-MM")
_SPEND_KEY = "uq_credit_spends_spender_key"
_ZERO = Decimal(0)


class NoCredits(Exception):
    """The community's credits don't cover a reservation, or it isn't active."""


@dataclass(frozen=True)
class Pool:
    """Where a community's credits stand this period."""

    status: str
    #: The plan's monthly credits: ``None`` is unlimited.
    allowance: int | None
    #: What this period drew from the allowance.
    used: Decimal
    extras_left: Decimal
    #: This period's totals by spender: ``{spender: {"credits", "units"}}``.
    spent: Mapping[str, Any] = field(default_factory=dict)
    #: What the pools the community draws on leave of their monthly credits:
    #: ``None`` when none caps them.
    pools_left: Decimal | None = None

    @property
    def remaining(self) -> Decimal | None:
        """What is left to spend: ``None`` while neither the allowance nor a
        pool limits it. A spend draws on the allowance only as far as the
        pools leave, as the trigger on the spends does (``app.db.credits``)."""
        own = None if self.allowance is None else max(self.allowance - self.used, _ZERO)
        if own is None and self.pools_left is None:
            return None
        drawn = min(x for x in (own, self.pools_left) if x is not None)
        return drawn + self.extras_left


@dataclass(frozen=True)
class Spent:
    """What one spend came to, and what covered it."""

    credits: Decimal
    from_allowance: Decimal = _ZERO
    from_extras: Decimal = _ZERO
    uncovered: Decimal = _ZERO


@dataclass(frozen=True)
class Reservation:
    """A spend reserved before the work, to be settled after it."""

    guild_id: int
    id: int


def metered() -> bool:
    """Whether this deployment has pools at all: only when billing sets the
    plans."""
    from app.services.platform.billing import billing_managed

    return billing_managed()


async def platform_rates(model: str) -> Mapping[str, Decimal] | None:
    """The platform AI's credits per million tokens for ``model``, as the
    package signs them: its own by exact id, else the default, else ``None``.
    ``None`` too under a root other than the one shipped in the image."""
    from app.services.marketplace.tuf_registry import configured_root_is_builtin

    if not configured_root_is_builtin():
        return None
    async with db_session.SystemSessionLocal() as session:
        stored = (
            await session.exec(
                select(MarketplaceRegistryStatus.platform_meters).where(
                    MarketplaceRegistryStatus.id == STATUS_ROW_ID
                )
            )
        ).first()
    terms = package_terms.stored_platform_terms(stored)
    return terms.for_model(model) if terms is not None else None


def credits_for(
    units: Mapping[str, int], rates: Mapping[str, Decimal], *, per: int = 1
) -> Decimal:
    """``units`` at ``rates`` (credits for each ``per`` units of a meter),
    exact to a tenth. Every rate has at most one decimal place, so the sum is
    taken in tenths; rated per more than one unit, it is rounded up to the
    tenth."""
    tenths = sum(count * int(rates[meter] * 10) for meter, count in units.items())
    return Decimal(-(-tenths // per)).scaleb(-1)


async def _read(session: AsyncSession, guild_id: int) -> Pool:
    """Where ``guild_id``'s credits stand, on a system session routed there,
    the pools it draws on included (``public.pool_credits_left``). Without
    billing the allowance is unlimited."""
    row = (
        await session.exec(
            select(
                Guild.status,
                GuildAdministration.credit_allowance,
                GuildAdministration.extra_credits,
                col(Credits.period) == _PERIOD,
                Credits.allowance_used,
                Credits.extras_used,
                Credits.spent,
            )
            .join(GuildAdministration, GuildAdministration.guild_id == Guild.id)
            .outerjoin(Credits, col(Credits.id) == 1)
            .where(Guild.id == guild_id)
        )
    ).one()
    status, allowance, extra, this_period, used, extras_used, spent = row
    billed = metered()
    pools_left = (
        (await session.exec(select(func.pool_credits_left(_PERIOD)))).one()
        if billed
        else None
    )
    return Pool(
        status=str(status),
        allowance=allowance if billed else None,
        used=(used or _ZERO) if this_period else _ZERO,
        extras_left=max(extra - (extras_used or _ZERO), _ZERO) if billed else _ZERO,
        spent=(spent or {}) if this_period else {},
        pools_left=pools_left,
    )


async def read_pool(guild_id: int) -> Pool:
    """Where ``guild_id``'s credits stand, read on the system engine."""
    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, SystemGuild(guild_id, read_only=True))
        return await _read(session, guild_id)


def _spent(row: Any) -> Spent:
    return Spent(
        credits=row.credits,
        from_allowance=row.from_allowance,
        from_extras=row.from_extras,
        uncovered=row.uncovered,
    )


_COLUMNS = (
    CreditSpend.id,
    CreditSpend.credits,
    CreditSpend.from_allowance,
    CreditSpend.from_extras,
    CreditSpend.uncovered,
)


async def _insert(
    guild_id: int,
    *,
    spender: str,
    key: str,
    units: Mapping[str, int],
    credits: Decimal,
    settled: bool,
) -> tuple[Any, Pool]:
    """Write one spend, and answer its row and where the credits stand after
    it. A key the spender already spent under answers the first spend's row
    and writes nothing."""
    statement = (
        insert(CreditSpend)
        .values(
            spender=spender,
            key=key,
            units=dict(units),
            credits=credits,
            settled_at=func.now() if settled else None,
        )
        .returning(*_COLUMNS)
    )
    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, SystemGuild(guild_id))
        try:
            row = (await session.exec(statement)).one()  # type: ignore[call-overload]
            pool = await _read(session, guild_id)
            await session.commit()
            return row, pool
        except IntegrityError as exc:
            await session.rollback()
            named = dbapi_constraint(exc)
            if named == NO_CREDITS_CONSTRAINT:
                raise NoCredits from exc
            if named != _SPEND_KEY:
                raise
        await set_rls_context(session, SystemGuild(guild_id, read_only=True))
        row = (
            await session.exec(
                select(*_COLUMNS).where(
                    CreditSpend.spender == spender, CreditSpend.key == key
                )
            )
        ).one()
        return row, await _read(session, guild_id)


async def record(
    guild_id: int,
    *,
    spender: str,
    key: str,
    units: Mapping[str, int],
    credits: Decimal,
) -> tuple[Spent, Pool]:
    """Record a spend made after the work, whatever is left: what the
    allowance and the extras don't cover is ``uncovered``. Answers it, and
    where the credits stand now. Sending the same ``key`` again answers the
    first spend, and writes nothing."""
    row, pool = await _insert(
        guild_id, spender=spender, key=key, units=units, credits=credits, settled=True
    )
    return _spent(row), pool


async def reserve(
    guild_id: int,
    *,
    spender: str,
    key: str,
    units: Mapping[str, int],
    credits: Decimal,
) -> Reservation:
    """Reserve the most a piece of work can cost before it starts. Raises
    :class:`NoCredits`, drawing nothing, when what is left doesn't cover it or
    the community isn't active."""
    row, _pool = await _insert(
        guild_id, spender=spender, key=key, units=units, credits=credits, settled=False
    )
    return Reservation(guild_id=guild_id, id=int(row.id))


async def settle(
    reservation: Reservation, *, units: Mapping[str, int], credits: Decimal
) -> None:
    """Settle a reservation to what the work used, or to nothing for work
    that failed. It draws no more than it reserved: what the work used past
    that is recorded as ``uncovered``."""
    async with cohorts.system_session(reservation.guild_id) as session:
        await set_rls_context(session, SystemGuild(reservation.guild_id))
        await session.exec(
            update(CreditSpend)
            .where(
                col(CreditSpend.id) == reservation.id,
                col(CreditSpend.settled_at).is_(None),
            )
            .values(
                units=dict(units),
                credits=credits,
                settled_at=func.now(),
            )
        )
        await session.commit()
