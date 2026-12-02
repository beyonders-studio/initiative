import pytest
from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.models.platform.guild import CommunityRole, CommunityStatus
from app.services.platform import billing_ping
from app.testing.factories import (
    create_guild,
    create_guild_membership,
    create_user,
    get_auth_headers,
)


@pytest.fixture
def asked(monkeypatch):
    calls: list[int] = []

    async def _payment_failed(guild_id: int) -> bool:
        calls.append(guild_id)
        return True

    monkeypatch.setattr(billing_ping, "guild_payment_failed", _payment_failed)
    monkeypatch.setattr(settings, "BILLING_URL", "https://billing.example")
    return calls


async def _guild_with_seat(session: AsyncSession, status: CommunityStatus):
    guild = await create_guild(session)
    seat = await create_user(session)
    admin = await create_user(session)
    await create_guild_membership(
        session, user=seat, guild=guild, role=CommunityRole.superadmin
    )
    await create_guild_membership(
        session, user=admin, guild=guild, role=CommunityRole.admin
    )
    guild.status = status.value
    session.add(guild)
    await session.commit()
    return guild, seat, admin


def _url(guild_id: int) -> str:
    return f"/api/v1/communities/{guild_id}/billing/payment-issue"


async def test_billing_is_asked_only_for_the_seat_of_a_read_only_guild(
    client: AsyncClient, session: AsyncSession, asked, monkeypatch
):
    guild, seat, admin = await _guild_with_seat(session, CommunityStatus.read_only)
    guild_id = guild.id
    seat_headers, admin_headers = get_auth_headers(seat), get_auth_headers(admin)

    for case, status, headers, portal, expected, answer in (
        ("only the seat", "read_only", admin_headers, True, 403, None),
        ("read-only seat", "read_only", seat_headers, True, 200, True),
        ("suspended seat", "suspended", seat_headers, True, 403, None),
        ("active is not asked", "active", seat_headers, True, 200, False),
        ("no portal", "read_only", seat_headers, False, 200, False),
    ):
        await session.exec(
            text("UPDATE public.guilds SET status = :s WHERE id = :g").bindparams(
                s=status, g=guild_id
            )
        )
        await session.commit()
        monkeypatch.setattr(
            settings, "BILLING_URL", "https://billing.example" if portal else ""
        )
        asked.clear()

        response = await client.get(_url(guild_id), headers=headers)

        assert response.status_code == expected, (case, response.text)
        if answer is not None:
            assert response.json() == {"payment_failed": answer}, case
        assert asked == ([guild_id] if answer else []), case
