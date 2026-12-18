"""The community's credits, for the Usage tab.

Where the community stands with the credits billing gives it: the allowance,
what this month drew from it, the extras left, and what each spender used
this month. Read on the settings surface by whoever holds the community's
usage page, or a settings grant at either rung, as the storage figure beside
it is (``storage.py``). Every amount but the allowance is exact to a tenth.
``metered`` is false where billing sets no plans: there is no pool there, and
the tab shows none.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlmodel import col, select

from app.api.deps import GuildContext, require_surface
from app.db import session as db_session
from app.db.query import ids_in
from app.models.platform.guild import AdminSurface
from app.models.platform.marketplace import MarketplaceListing
from app.schemas.base import DecimalNumber, SanitizedBaseModel
from app.services.tenant import credits as credits_service

router = APIRouter()


class CreditSpenderRead(SanitizedBaseModel):
    """What one spender used this month: a plug-in, by its listing's name, or
    the platform's AI (``platform``, with no name)."""

    spender: str
    name: str | None
    credits: DecimalNumber


class CommunityCreditsRead(SanitizedBaseModel):
    metered: bool
    #: The plan's monthly credits: ``None`` is unlimited.
    allowance: int | None
    #: What this month drew from the allowance.
    used: DecimalNumber
    extras_left: DecimalNumber
    #: What is left to spend: ``None`` while the allowance is unlimited.
    remaining: DecimalNumber | None
    spenders: list[CreditSpenderRead]


@router.get("", response_model=CommunityCreditsRead)
async def read_credits(
    guild_context: Annotated[
        GuildContext, Depends(require_surface(AdminSurface.usage, settings=True))
    ],
) -> CommunityCreditsRead:
    """The community's credits: its allowance, what has been used and by what,
    and what is left."""
    pool = await credits_service.read_pool(guild_context.guild_id)
    names: dict[str, str] = {}
    if listed := [s for s in pool.spent if s != credits_service.PLATFORM_SPENDER]:
        async with db_session.SystemSessionLocal() as session:
            names = dict(
                (
                    await session.exec(
                        select(MarketplaceListing.uid, MarketplaceListing.name).where(
                            ids_in(col(MarketplaceListing.uid), listed)
                        )
                    )
                ).all()
            )
    return CommunityCreditsRead(
        metered=credits_service.metered(),
        allowance=pool.allowance,
        used=pool.used,
        extras_left=pool.extras_left,
        remaining=pool.remaining,
        spenders=sorted(
            (
                CreditSpenderRead(
                    spender=spender,
                    name=names.get(spender),
                    credits=Decimal(str(totals.get("credits", 0))),
                )
                for spender, totals in pool.spent.items()
            ),
            key=lambda row: -row.credits,
        ),
    )
