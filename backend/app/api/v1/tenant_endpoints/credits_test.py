"""The community's credits on its Usage tab.

Read on the settings surface by its usage rung, as the storage figure beside
it is: the allowance, what this month drew from it, the extras left, and what
each spender used this month, a plug-in by its listing's name, each exact to a
tenth. ``metered`` is false where no billing sets the plans.
"""

from __future__ import annotations

from decimal import Decimal

from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.guild import CommunityRole
from app.services.tenant import credits
from app.testing import billing_boundary, create_listing_with_terms

LISTING = "SPENDER0000001"


async def test_the_pool_and_what_each_spender_used(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    billing_boundary.configure(monkeypatch, managed=True)
    a = await acting_user(guild_role=CommunityRole.admin)
    await create_listing_with_terms(
        session,
        uid=LISTING,
        public_id="acme.tracker",
        access="open",
        mandatory=True,
        name="Tracker",
    )
    await session.exec(
        text(
            "UPDATE guild_administration SET credit_allowance = 50, extra_credits = 5"
            " WHERE guild_id = :g"
        ),
        params={"g": a.guild.id},
    )
    await session.commit()
    await credits.record(
        a.guild.id, spender=LISTING, key="a", units={"step": 3}, credits=Decimal("2.5")
    )
    await credits.record(
        a.guild.id,
        spender=credits.PLATFORM_SPENDER,
        key="b",
        units={"output": 9},
        credits=9,
    )

    response = await client.get(a.g("/credits/"), headers=a.headers)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "metered": True,
        "allowance": 50,
        "used": 11.5,
        "extras_left": 5,
        "remaining": 43.5,
        "spenders": [
            {"spender": "platform", "name": None, "credits": 9},
            {"spender": LISTING, "name": "Tracker", "credits": 2.5},
        ],
    }


async def test_without_billing_there_is_no_pool(
    client: AsyncClient, acting_user, monkeypatch
):
    billing_boundary.configure(monkeypatch, managed=False)
    a = await acting_user(guild_role=CommunityRole.admin)

    response = await client.get(a.g("/credits/"), headers=a.headers)

    assert response.json()["metered"] is False
    assert response.json()["remaining"] is None


async def test_a_member_does_not_read_the_pool(client: AsyncClient, acting_user):
    admin = await acting_user(guild_role=CommunityRole.admin)
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)

    response = await client.get(member.g("/credits/"), headers=member.headers)

    assert response.status_code == 403
    assert response.json()["detail"] == "COMMUNITY_ADMIN_REQUIRED"
