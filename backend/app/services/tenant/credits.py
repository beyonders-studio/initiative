"""A community's credits: what is left of them, and spending them.

Billing writes what a community has (``public.guild_administration``: the
allowance and the extras), and the community's own schema records what it
spent (``app.models.tenant.credits``). Every spend is written here, on the
system engine routed to the community by its id alone, and the trigger on
``credit_spends`` (``app.db.credits``) applies the spending rules.

Two spenders: a listing the package marks mandatory, through its install
(``/installation/credits``), and Initiative's own AI (:data:`PLATFORM_SPENDER`,
``app.services.ai_provider``). Units become credits in one place,
:func:`credits_for`, at the package's rates. With no billing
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

from app.db import cohorts
from app.db.credits import NO_CREDITS_CONSTRAINT
from app.db.errors import dbapi_constraint
from app.db.request_context import SystemGuild
from app.db.session import set_rls_context
from app.models.platform.guild import Guild
from app.models.platform.guild_administration import GuildAdministration
from app.models.tenant.credits import PLATFORM_SPENDER, Credits, CreditSpend

__all__ = [
    "PLATFORM_SPENDER",
    "NoCredits",
    "Pool",
    "Reservation",
    "Spent",
    "credits_for",
    "metered",
    "read_pool",
    "record",
    "reserve",
    "settle",
]

#: The UTC month, as the trigger reads it.
_PERIOD = func.to_char(func.timezone("UTC", func.now()), "YYYY-MM")
_SPEND_KEY = "uq_credit_spends_spender_key"


class NoCredits(Exception):
    """The community's credits don't cover a reservation, or it isn't active."""


@dataclass(frozen=True)
class Pool:
    """Where a community's credits stand this period."""

    status: str
    #: The plan's monthly credits: ``None`` is unlimited.
    allowance: int | None
    #: What this period drew from the allowance.
    used: int
    extras_left: int
    #: This period's totals by spender: ``{spender: {"credits", "units"}}``.
    spent: Mapping[str, Any] = field(default_factory=dict)

    @property
    def remaining(self) -> int | None:
        """What is left to spend: ``None`` while the allowance is unlimited."""
        if self.allowance is None:
            return None
        return max(self.allowance - self.used, 0) + self.extras_left


@dataclass(frozen=True)
class Spent:
    """What one spend came to, and what covered it."""

    credits: int
    from_allowance: int
    from_extras: int
    uncovered: int


@dataclass(frozen=True)
class Reservation:
    """A spend reserved before the work, to be settled after it."""

    guild_id: int
    id: int
    credits: int


def metered() -> bool:
    """Whether this deployment has pools at all: only when billing sets the
    plans."""
    from app.services.platform.billing import billing_managed

    return billing_managed()


def credits_for(
    units: Mapping[str, int], rates: Mapping[str, Decimal], *, per: int = 1
) -> int:
    """``units`` at ``rates`` (credits for each ``per`` units of a meter),
    rounded up to a whole credit. Every rate has at most one decimal place,
    so the sum is taken in tenths."""
    tenths = sum(count * int(rates[meter] * 10) for meter, count in units.items())
    return -(-tenths // (10 * per))


async def read_pool(guild_id: int) -> Pool:
    """Where ``guild_id``'s credits stand, read on the system engine."""
    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, SystemGuild(guild_id, read_only=True))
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
    return Pool(
        status=str(status),
        allowance=allowance,
        used=int(used or 0) if this_period else 0,
        extras_left=max(int(extra) - int(extras_used or 0), 0),
        spent=(spent or {}) if this_period else {},
    )


def _spent(row: Any) -> Spent:
    return Spent(
        credits=int(row.credits),
        from_allowance=int(row.from_allowance),
        from_extras=int(row.from_extras),
        uncovered=int(row.uncovered),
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
    credits: int,
    settled: bool,
) -> Any:
    """Write one spend, and answer its row. A key the spender already spent
    under answers the first spend's row and writes nothing."""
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
            await session.commit()
            return row
        except IntegrityError as exc:
            await session.rollback()
            named = dbapi_constraint(exc)
            if named == NO_CREDITS_CONSTRAINT:
                raise NoCredits from exc
            if named != _SPEND_KEY:
                raise
        await set_rls_context(session, SystemGuild(guild_id, read_only=True))
        return (
            await session.exec(
                select(*_COLUMNS).where(
                    CreditSpend.spender == spender, CreditSpend.key == key
                )
            )
        ).one()


async def record(
    guild_id: int,
    *,
    spender: str,
    key: str,
    units: Mapping[str, int],
    credits: int,
) -> Spent:
    """Record a spend made after the work, whatever is left: what the
    allowance and the extras don't cover is ``uncovered``. Sending the same
    ``key`` again answers the first spend."""
    return _spent(
        await _insert(
            guild_id,
            spender=spender,
            key=key,
            units=units,
            credits=credits,
            settled=True,
        )
    )


async def reserve(
    guild_id: int,
    *,
    spender: str,
    key: str,
    units: Mapping[str, int],
    credits: int,
) -> Reservation:
    """Reserve the most a piece of work can cost before it starts. Raises
    :class:`NoCredits`, drawing nothing, when what is left doesn't cover it or
    the community isn't active."""
    row = await _insert(
        guild_id, spender=spender, key=key, units=units, credits=credits, settled=False
    )
    return Reservation(guild_id=guild_id, id=int(row.id), credits=int(row.credits))


async def settle(
    reservation: Reservation, *, units: Mapping[str, int], credits: int
) -> None:
    """Settle a reservation to what the work used: never more than it
    reserved, and nothing for work that failed."""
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
                credits=min(credits, reservation.credits),
                settled_at=func.now(),
            )
        )
        await session.commit()
