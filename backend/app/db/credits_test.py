"""A community's credits, as the trigger on ``credit_spends`` keeps them.

Each spending rule, through the service that writes spends on the system
engine (``app.services.tenant.credits``), and what reaches the two tables: the
system engine writes spends and settles them once, downward; ``credits``
changes only in the trigger; nobody routed as a member reads or writes
either; and every spend sends its spender's month to billing's change log.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityRole
from app.services.tenant import credits
from app.testing import (
    billing_boundary,
    create_guild,
    create_pool,
    create_user,
    route_as,
)
from app.testing.billing_boundary import change_rows
from app.testing.billing_managed import billing_manages_plans

SPENDER = "SPENDER0000001"
OTHER = "SPENDER0000002"


@pytest.fixture(autouse=True)
def _metered(monkeypatch):
    billing_boundary.configure(monkeypatch, managed=True)


async def _totals(session, guild_id: int, *, allowance, extras: int = 0) -> None:
    await session.exec(
        text(
            "UPDATE guild_administration SET credit_allowance = :a,"
            " extra_credits = :e WHERE guild_id = :g"
        ),
        params={"a": allowance, "e": extras, "g": guild_id},
    )
    await session.commit()


async def _community(session, *, allowance, extras: int = 0) -> int:
    guild = await create_guild(session)
    await _totals(session, guild.id, allowance=allowance, extras=extras)
    assert guild.id is not None
    return guild.id


async def _record(
    guild_id: int, amount: int | Decimal, key: str, spender: str = SPENDER
):
    return await credits.record(
        guild_id, spender=spender, key=key, units={"work": int(amount)}, credits=amount
    )


async def _reserve(guild_id: int, amount: int, key: str):
    return await credits.reserve(
        guild_id,
        spender=credits.PLATFORM_SPENDER,
        key=key,
        units={"output": amount},
        credits=amount,
    )


async def _spends(session, guild_id: int) -> list[tuple]:
    rows = (
        await session.exec(
            text(
                f"SELECT key, credits, from_allowance, from_extras, uncovered,"
                f" settled_at IS NOT NULL FROM guild_{guild_id}.credit_spends"
                " ORDER BY id"
            )
        )
    ).all()
    return [tuple(row) for row in rows]


async def _ended(session, guild_id: int) -> None:
    """Move the community's spends, and its period, to a month long past."""
    await session.exec(text("SET LOCAL session_replication_role = replica"))
    for table in ("credit_spends", "credits"):
        await session.exec(
            text(f"UPDATE guild_{guild_id}.{table} SET period = '2000-01'")
        )
    await session.commit()


async def test_a_spend_after_the_work_draws_the_allowance_then_the_extras(session):
    """Each amount is exact to a tenth."""
    guild_id = await _community(session, allowance=10, extras=5)

    first, pool = await _record(guild_id, Decimal("8.5"), "a")
    assert (first.from_allowance, first.from_extras, first.uncovered) == (
        Decimal("8.5"),
        0,
        0,
    )
    assert pool.remaining == Decimal("6.5")
    second, pool = await _record(guild_id, 5, "b")
    assert (second.from_allowance, second.from_extras, second.uncovered) == (
        Decimal("1.5"),
        Decimal("3.5"),
        0,
    )
    assert pool.remaining == Decimal("1.5")
    # What neither covers is recorded, and the pool reads nothing left.
    third, pool = await _record(guild_id, 4, "c")
    assert (third.from_allowance, third.from_extras, third.uncovered) == (
        0,
        Decimal("1.5"),
        Decimal("2.5"),
    )
    assert (pool.used, pool.extras_left, pool.remaining) == (10, 0, 0)


async def test_a_null_allowance_is_unlimited(session):
    guild_id = await _community(session, allowance=None)

    spent, pool = await _record(guild_id, 1_000_000, "a")
    await _reserve(guild_id, 10**12, "b")

    assert (spent.from_allowance, spent.uncovered) == (1_000_000, 0)
    assert pool.remaining is None
    assert (await _spends(session, guild_id))[1] == ("b", 10**12, 10**12, 0, 0, False)


async def test_moving_the_allowance_mid_month(session):
    """Raising it adds the difference to this month; lowering it clamps what
    is left."""
    guild_id = await _community(session, allowance=10)
    await _record(guild_id, 8, "a")

    await _totals(session, guild_id, allowance=20)
    assert (await credits.read_pool(guild_id)).remaining == 12
    await _totals(session, guild_id, allowance=5)
    assert (await credits.read_pool(guild_id)).remaining == 0
    spent, _pool = await _record(guild_id, 1, "b")
    assert spent.uncovered == 1


async def test_the_extras_left_never_fall_below_zero(session):
    guild_id = await _community(session, allowance=0, extras=5)
    await _record(guild_id, 5, "a")

    await _totals(session, guild_id, allowance=0, extras=2)

    pool = await credits.read_pool(guild_id)
    assert (pool.extras_left, pool.remaining) == (0, 0)


async def test_a_reservation_the_pool_cannot_cover_draws_nothing(session):
    guild_id = await _community(session, allowance=4, extras=1)

    with pytest.raises(credits.NoCredits):
        await _reserve(guild_id, 6, "a")

    assert await _spends(session, guild_id) == []
    assert (await credits.read_pool(guild_id)).remaining == 5
    await _reserve(guild_id, 5, "b")
    assert await _spends(session, guild_id) == [("b", 5, 4, 1, 0, False)]


async def test_a_shared_pool_caps_what_its_communities_draw(session):
    """A community draws its allowance only as far as the least its pools
    leave this month: its own pool's, shared with the communities beside it,
    and the deployment's, shared with every one. What it reads as left says
    so, and a community in the trash draws on no pool."""
    first = await _community(session, allowance=100)
    second = await _community(session, allowance=None, extras=2)
    outside = await _community(session, allowance=None)
    await create_pool(session, monthly_credits=30, guild_ids=(first, second))

    await _record(first, 20, "a")
    assert (await credits.read_pool(first)).remaining == 10
    assert (await credits.read_pool(second)).remaining == 12
    with pytest.raises(credits.NoCredits):
        await _reserve(second, 13, "b")
    await _reserve(second, 12, "c")
    assert await _spends(session, second) == [("c", 12, 10, 2, 0, False)]
    await _record(outside, 50, "d")
    assert (await _spends(session, outside))[0][2:5] == (50, 0, 0)

    await create_pool(session, whole_deployment=True, monthly_credits=75)
    await _record(outside, 10, "e")
    assert (await _spends(session, outside))[1][2:5] == (0, 0, 10)

    await set_rls_context(session, Unattributed())
    await session.exec(
        text("UPDATE guilds SET status = 'deleted' WHERE id = :g"),
        params={"g": first},
    )
    await session.commit()
    assert (await credits.read_pool(second)).remaining == 15


async def test_a_community_that_is_not_active_reserves_nothing(session):
    guild_id = await _community(session, allowance=100)
    await session.exec(
        text("UPDATE guilds SET status = 'on_hold' WHERE id = :g"),
        params={"g": guild_id},
    )
    await session.commit()

    with pytest.raises(credits.NoCredits):
        await _reserve(guild_id, 1, "a")
    # Work already done is still recorded.
    spent, _pool = await _record(guild_id, 1, "b")
    assert spent.from_allowance == 1


async def test_a_settle_puts_back_the_extras_first(session):
    guild_id = await _community(session, allowance=4, extras=10)
    reservation = await _reserve(guild_id, 8, "a")

    await credits.settle(reservation, units={"output": 3}, credits=Decimal("2.5"))

    assert await _spends(session, guild_id) == [
        ("a", Decimal("2.5"), Decimal("2.5"), 0, 0, True)
    ]
    pool = await credits.read_pool(guild_id)
    assert (pool.used, pool.extras_left) == (Decimal("2.5"), 10)


async def test_a_reservation_settles_once_drawing_no_more_than_it_held(
    session, role_session
):
    """What the work used past the reservation is recorded, as uncovered."""
    guild_id = await _community(session, allowance=10)
    reservation = await _reserve(guild_id, 5, "a")

    await credits.settle(reservation, units={"output": 9}, credits=9)

    assert await _spends(session, guild_id) == [("a", 9, 5, 0, 4, True)]
    assert (await credits.read_pool(guild_id)).used == 5
    second = await _reserve(guild_id, 5, "b")
    s = await role_session("app_admin")
    await set_rls_context(s, SystemGuild(guild_id))
    for statement in (
        "UPDATE credit_spends SET credits = 1 WHERE key = 'b'",
        "UPDATE credit_spends SET credits = 1, settled_at = now() WHERE key = 'a'",
        "DELETE FROM credit_spends WHERE key = 'b'",
    ):
        with pytest.raises(DBAPIError):
            await s.exec(text(statement))
        await s.rollback()
    await credits.settle(second, units={}, credits=0)
    assert (await _spends(session, guild_id))[1] == ("b", 0, 0, 0, 0, True)


async def test_an_allowance_draw_from_an_ended_month_is_not_put_back(session):
    guild_id = await _community(session, allowance=4, extras=10)
    reservation = await _reserve(guild_id, 8, "a")
    await _ended(session, guild_id)

    await credits.settle(reservation, units={}, credits=0)

    # The extras come back; the ended month's allowance does not, and this
    # month starts the allowance afresh.
    assert await _spends(session, guild_id) == [("a", 0, 4, 0, 0, True)]
    pool = await credits.read_pool(guild_id)
    assert (pool.used, pool.extras_left, pool.remaining) == (0, 10, 14)


async def test_the_same_key_is_the_same_spend(session):
    guild_id = await _community(session, allowance=10)

    first = await _record(guild_id, 4, "a")
    again = await _record(guild_id, 6, "a")

    assert again[0] == first[0]
    assert len(await _spends(session, guild_id)) == 1
    assert (await credits.read_pool(guild_id)).used == 4


async def test_each_spend_sends_its_spenders_month_to_billing(session):
    guild_id = await _community(session, allowance=100)

    async with billing_manages_plans(session):
        await credits.record(
            guild_id, spender=SPENDER, key="a", units={"run": 1}, credits=1
        )
        await credits.record(
            guild_id,
            spender=SPENDER,
            key="b",
            units={"run": 2, "edit": 1},
            credits=Decimal("3.5"),
        )
        await credits.record(
            guild_id, spender=OTHER, key="a", units={"run": 1}, credits=2
        )
        reservation = await _reserve(guild_id, 50, "c")
        await credits.settle(reservation, units={"output": 7}, credits=7)
        rows = await change_rows(session, guild_id, kinds=("credit.usage",))

    pool = await credits.read_pool(guild_id)
    period = next(iter(rows))[1]["period"]
    assert [(data["spender"], data["credits"], data["units"]) for _k, data in rows] == [
        (SPENDER, 1, {"run": 1}),
        (SPENDER, 4.5, {"run": 3, "edit": 1}),
        (OTHER, 2, {"run": 1}),
        (credits.PLATFORM_SPENDER, 50, {"output": 50}),
        (credits.PLATFORM_SPENDER, 7, {"output": 7}),
    ]
    assert {data["period"] for _k, data in rows} == {period}
    assert pool.spent == {
        SPENDER: {"credits": 4.5, "units": {"run": 3, "edit": 1}},
        OTHER: {"credits": 2, "units": {"run": 1}},
        credits.PLATFORM_SPENDER: {"credits": 7, "units": {"output": 7}},
    }


async def test_a_settle_in_a_later_month_sends_the_ended_months_totals(session):
    guild_id = await _community(session, allowance=100)
    await _record(guild_id, 3, "a", spender=credits.PLATFORM_SPENDER)
    reservation = await _reserve(guild_id, 10, "b")
    await _ended(session, guild_id)

    async with billing_manages_plans(session):
        await credits.settle(reservation, units={"output": 2}, credits=2)
        rows = await change_rows(session, guild_id, kinds=("credit.usage",))

    assert [(d["period"], d["credits"], d["units"]) for _k, d in rows] == [
        ("2000-01", 5, {"work": 3, "output": 2})
    ]


async def test_credits_changes_only_as_a_spend_is_recorded(session, role_session):
    guild_id = await _community(session, allowance=10)
    await _record(guild_id, 2, "a")
    s = await role_session("app_admin")
    await set_rls_context(s, SystemGuild(guild_id))

    changed = await s.exec(text("UPDATE credits SET allowance_used = 0"))
    assert changed.rowcount == 0
    await s.rollback()
    await set_rls_context(s, SystemGuild(guild_id))
    with pytest.raises(DBAPIError):
        await s.exec(text("INSERT INTO credits (id, period) VALUES (2, '2026-01')"))
    await s.rollback()
    assert (await credits.read_pool(guild_id)).used == 2


@pytest.mark.parametrize("role", [CommunityRole.member, CommunityRole.admin])
async def test_a_member_neither_reads_nor_writes_the_credits(
    session, role_session, role
):
    owner = await create_user(session)
    guild = await create_guild(session, creator=owner)
    await _totals(session, guild.id, allowance=10)
    await _record(guild.id, 2, "a")
    if role is CommunityRole.member:
        from app.testing import create_guild_membership

        person = await create_user(session)
        await create_guild_membership(session, user=person, guild=guild, role=role)
    else:
        person = owner
    s = await role_session("app_user")

    for table in ("credits", "credit_spends"):
        await route_as(s, user_id=person.id, guild_id=guild.id)
        assert (await s.exec(text(f"SELECT count(*) FROM {table}"))).scalar() == 0
    await route_as(s, user_id=person.id, guild_id=guild.id)
    with pytest.raises(DBAPIError):
        await s.exec(
            text(
                "INSERT INTO credit_spends (key, spender, units, credits, settled_at)"
                " VALUES ('b', 'platform', '{}', 0, now())"
            )
        )
    await s.rollback()
    await route_as(s, user_id=person.id, guild_id=guild.id)
    changed = await s.exec(text("UPDATE credits SET allowance_used = 0"))
    assert changed.rowcount == 0
    await s.rollback()
    assert (await credits.read_pool(guild.id)).used == 2
