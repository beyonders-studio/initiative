"""The Guilds tab where the billing service sets each community's plan.

The caps and entitlements are shown and not set, the one status change is a
suspension, deleting goes through the community, and a restore returns it to
billing's status or a suspension. The database holds the same rule (``app/db/billing_managed_test.py``); these hold the endpoints to it,
and to the answers they give when refusing.
"""

from __future__ import annotations

from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.v1.platform_endpoints.break_glass_test import (
    _enrol_factor,
    _next_code,
    _stepped_up,
)
from app.testing import create_guild, create_user, signed_in_headers
from app.testing.billing_managed import billing_manages_plans

GUILDS = "/api/v1/settings/communities"


def _billing_sets_plans(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "BILLING_URL", "https://billing.example.com")
    monkeypatch.setattr(settings, "BILLING_PUBLIC_KEY_PEM", "test-public-key")
    monkeypatch.setattr(
        settings, "BILLING_STATEMENT_PUBLIC_KEY_PEM", "test-statement-key"
    )


async def _record(session: AsyncSession, guild_id: int, status: str) -> None:
    await session.exec(
        text(
            "UPDATE public.guild_administration SET billing_status = :s"
            " WHERE guild_id = :g"
        ).bindparams(s=status, g=guild_id)
    )
    await session.commit()


async def _row(client: AsyncClient, headers: dict, guild_id: int) -> dict:
    resp = await client.get(GUILDS, headers=headers)
    assert resp.status_code == 200, resp.text
    return next(row for row in resp.json()["items"] if row["id"] == guild_id)


async def test_where_billing_sets_plans_the_operators_one_change_is_a_suspension(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """The operator sets the plan where billing does not. Whether billing sets
    plans is said beside the list the tab reads, to the readers of that list,
    and not in the app's public configuration. Where it does, the caps and
    entitlements are billing's, no status but a suspension is the operator's,
    and a suspension lifts to what billing last said."""
    from app.core.config import settings

    operator = await acting_user("operator")
    support = await acting_user("support")
    guild_id = (await create_guild(session)).id
    patch = f"{GUILDS}/{guild_id}"

    resp = await client.patch(patch, json={"max_users": 10}, headers=operator.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["max_users"] == 10
    assert resp.json()["status_choices"] == [
        "active",
        "read_only",
        "on_hold",
        "suspended",
    ]

    monkeypatch.setattr(settings, "BILLING_URL", "https://billing.example.com")
    for managed in (False, True):
        if managed:
            _billing_sets_plans(monkeypatch)
        resp = await client.get(GUILDS, headers=support.headers)
        config = await client.get("/api/v1/config")
        assert resp.status_code == 200, resp.text
        assert resp.json()["billing_manages_plans"] is managed
        assert config.json()["billing"]["url"] == "https://billing.example.com"

    async with billing_manages_plans(session):
        for body in (
            {"max_users": 10},
            {"max_storage_bytes": 1024},
            {"auth_options": ["providers"]},
            {"branding_enabled": False},
            {"support_enabled": False},
            {"audit_export_enabled": True},
        ):
            resp = await client.patch(patch, json=body, headers=operator.headers)
            assert resp.status_code == 409, (body, resp.text)
            assert resp.json()["code"] == "COMMUNITY_PLAN_SET_BY_BILLING"
        for target in ("read_only", "on_hold"):
            resp = await client.patch(
                patch, json={"status": target}, headers=operator.headers
            )
            assert resp.status_code == 409, (target, resp.text)
            assert resp.json()["code"] == "COMMUNITY_STATUS_SET_BY_BILLING"

    await _record(session, guild_id, "on_hold")
    async with billing_manages_plans(session):
        assert (await _row(client, operator.headers, guild_id))["status_choices"] == [
            "active",
            "suspended",
        ]
        suspended = await client.patch(
            patch, json={"status": "suspended"}, headers=operator.headers
        )
        assert suspended.status_code == 200, suspended.text
        assert suspended.json()["status_choices"] == ["on_hold", "suspended"]

        elsewhere = await client.patch(
            patch, json={"status": "active"}, headers=operator.headers
        )
        assert elsewhere.status_code == 409, elsewhere.text
        assert elsewhere.json()["code"] == "COMMUNITY_STATUS_SET_BY_BILLING"

        lifted = await client.patch(
            patch, json={"status": "on_hold"}, headers=operator.headers
        )
        assert lifted.status_code == 200, lifted.text
        assert lifted.json()["status"] == "on_hold"


async def test_the_billing_grant_takes_the_second_factor(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    monkeypatch,
    handoff_signing_key,
):
    """Issued once, after the account's own factor; reused without it while it
    lasts."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "BILLING_URL", "https://billing.example.com")
    operator = await acting_user("operator")
    secret, _codes = await _enrol_factor(client, session, operator)
    guild_id = (await create_guild(session)).id
    handoff = f"{GUILDS}/{guild_id}/billing/service-handoff"

    bare = await client.post(
        handoff, headers=await signed_in_headers(session, operator.user)
    )
    assert bare.status_code == 403, bare.text
    assert bare.json()["code"] == "PROOF_FACTOR_REQUIRED"

    proved = await _stepped_up(client, session, operator, code=_next_code(secret))
    answered = await client.post(handoff, headers=proved)
    assert answered.status_code == 200, answered.text

    reused = await client.post(handoff, headers=operator.headers)
    assert reused.status_code == 200, reused.text


async def test_a_restore_returns_to_billings_status_or_a_suspension(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """A deleted community whose seat survived, billing having last set it
    read-only, is restored anywhere where billing does not set plans, and
    where it does only to billing's status or a suspension."""
    operator = await acting_user("operator")
    seat = await create_user(session)
    guild = await create_guild(session, creator=seat)
    assert guild.id is not None
    guild_id = guild.id
    restore = f"{GUILDS}/{guild_id}/restore"

    async def restored(body: dict):
        await _record(session, guild_id, "read_only")
        await session.exec(
            text(
                "UPDATE public.guilds SET status = 'deleted' WHERE id = :g"
            ).bindparams(g=guild_id)
        )
        await session.commit()
        return await client.post(restore, json=body, headers=operator.headers)

    for target in ("active", "read_only", "on_hold", "suspended"):
        resp = await restored({"status": target})
        assert resp.status_code == 200, (target, resp.text)
        assert resp.json()["status"] == target

    _billing_sets_plans(monkeypatch)
    async with billing_manages_plans(session):
        for body in ({"status": "active"}, {}):
            resp = await restored(body)
            assert resp.status_code == 409, (body, resp.text)
            assert resp.json()["code"] == "COMMUNITY_RESTORE_STATUS_SET_BY_BILLING"
        for target in ("read_only", "suspended"):
            resp = await restored({"status": target})
            assert resp.status_code == 200, (target, resp.text)
            assert resp.json()["status"] == target
