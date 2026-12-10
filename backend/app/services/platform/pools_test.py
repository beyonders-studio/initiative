"""Pools: billing writes them, and each community is held to the pools it
draws on after its own caps, at an upload, a join and a new account."""

from __future__ import annotations

import pytest
from httpx2 import AsyncClient
from sqlmodel import col, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import CodedError
from app.core.messages import AttachmentMessages, AuthMessages, GuildMessages
from app.db.request_context import Unattributed
from app.db.session import set_rls_context
from app.models.platform.billing import Pool
from app.models.platform.guild import CommunityRole, CommunityStatus, Guild
from app.models.platform.guild_administration import GuildAdministration
from app.models.platform.user import User, UserStatus
from app.services.platform import pools
from app.services.platform import users as users_service
from app.services.platform.guilds import GuildCapacityError, assert_member_capacity
from app.services.tenant.attachments import (
    StorageQuotaExceededError,
    enforce_storage_quota,
    storage_left,
)
from app.testing import (
    billing_boundary,
    billing_guild_ref,
    create_guild,
    create_guild_membership,
    create_pool,
    create_upload,
    create_user,
)
from app.testing.schema_harness import route_session_to_guild


@pytest.fixture(autouse=True)
def _configure_billing(monkeypatch):
    billing_boundary.configure(monkeypatch)


def _caps(**over) -> dict:
    return {
        "max_storage_bytes": None,
        "max_users": None,
        "monthly_credits": None,
        **over,
    }


async def _trash(session: AsyncSession, guild_id: int) -> None:
    await set_rls_context(session, Unattributed())
    await session.exec(
        update(Guild)
        .where(col(Guild.id) == guild_id)
        .values(status=CommunityStatus.deleted.value)
    )
    await session.commit()


async def _pools_sync(client: AsyncClient, *items: dict):
    response = await billing_boundary.post(client, "pools/sync", {"pools": list(items)})
    assert response.status_code == 200, response.text
    return response.json()["results"]


async def test_billing_writes_its_pools_and_which_one_a_community_draws_on(
    client: AsyncClient, session: AsyncSession
):
    """A pool takes billing's caps only at a newer version, goes when billing
    removes it, and is one of a kind when it is the whole deployment's. A
    community draws on the pool its sync names; one this deployment does not
    hold refuses the item. A removed pool's older state arriving late is not
    taken."""
    assert await _pools_sync(
        client,
        {"pool_ref": "north", "version": 2, "fields": _caps(max_users=5)},
        {"pool_ref": "all", "version": 1, "fields": _caps(whole_deployment=True)},
        {"pool_ref": "bad", "version": 1, "fields": _caps(max_users=0)},
    ) == [
        {"pool_ref": "north", "version": 2},
        {"pool_ref": "all", "version": 1},
        {"pool_ref": "bad", "error": "BILLING_INVALID_PAYLOAD"},
    ]
    assert await _pools_sync(
        client,
        {"pool_ref": "north", "version": 1, "fields": _caps(max_users=9)},
        {"pool_ref": "south", "version": 1, "fields": _caps(whole_deployment=True)},
    ) == [
        {"pool_ref": "north", "version": 2},
        {"pool_ref": "south", "error": "BILLING_POOL_DEPLOYMENT_TAKEN"},
    ]
    north = (await session.exec(select(Pool).where(Pool.ref == "north"))).one()
    assert (north.billing_version, north.max_users) == (2, 5)
    north_id = north.id

    guild_id = (await create_guild(session)).id
    ref = await billing_guild_ref(guild_id)
    fields = {
        "tier_name": None,
        "max_storage_bytes": None,
        "max_users": None,
        "max_guests": None,
        "feature_keys": [],
        "status": "active",
    }
    synced = await billing_boundary.post(
        client,
        "communities/sync",
        {
            "communities": [
                {
                    "community_ref": ref,
                    "version": 1,
                    "fields": {**fields, "pool_ref": "x"},
                },
                {
                    "community_ref": ref,
                    "version": 2,
                    "fields": {**fields, "pool_ref": "north"},
                },
            ]
        },
    )
    assert synced.json()["results"] == [
        {"community_ref": ref, "error": "BILLING_POOL_NOT_FOUND"},
        {"community_ref": ref, "version": 2},
    ]

    async def drawn_on() -> int | None:
        session.expire_all()
        return (
            await session.exec(
                select(GuildAdministration.pool_id).where(
                    GuildAdministration.guild_id == guild_id
                )
            )
        ).one()

    assert await drawn_on() == north_id
    assert await _pools_sync(
        client, {"pool_ref": "north", "version": 3, "fields": None}
    ) == [{"pool_ref": "north", "version": 3}]
    assert await drawn_on() is None
    assert await _pools_sync(
        client, {"pool_ref": "north", "version": 2, "fields": _caps(max_users=5)}
    ) == [{"pool_ref": "north", "version": 3}]
    session.expire_all()
    north = (await session.exec(select(Pool).where(Pool.ref == "north"))).one()
    assert north.max_users is None


async def test_an_upload_is_held_to_what_its_pools_leave(session: AsyncSession):
    """What a pool's communities store together, and every community's for
    the deployment's pool, is held to the pool's cap after the community's
    own, with what the transaction stored before. A community in no pool is
    held to the deployment's alone, and one in the trash stores nothing."""
    seat = await create_user(session)
    first = await create_guild(session, creator=seat)
    first_id = first.id
    second_id = (await create_guild(session, creator=seat)).id
    outside_id = (await create_guild(session, creator=seat)).id
    await create_pool(session, max_storage_bytes=1000, guild_ids=(first.id, second_id))
    await create_upload(session, first, seat, size_bytes=900)

    await route_session_to_guild(session, second_id)
    await enforce_storage_quota(session, guild_id=second_id, incoming_bytes=60)
    await enforce_storage_quota(session, guild_id=second_id, incoming_bytes=40)
    with pytest.raises(StorageQuotaExceededError) as refused:
        await enforce_storage_quota(session, guild_id=second_id, incoming_bytes=1)
    assert refused.value.code == AttachmentMessages.POOL_STORAGE_FULL
    assert await storage_left(second_id) == 100
    await session.rollback()

    await route_session_to_guild(session, outside_id)
    await enforce_storage_quota(session, guild_id=outside_id, incoming_bytes=10**9)
    await session.rollback()
    await create_pool(session, whole_deployment=True, max_storage_bytes=950)
    await route_session_to_guild(session, outside_id)
    with pytest.raises(StorageQuotaExceededError):
        await enforce_storage_quota(session, guild_id=outside_id, incoming_bytes=51)
    assert await storage_left(outside_id) == 50
    await session.rollback()
    await _trash(session, first_id)
    assert await storage_left(outside_id) == 950


async def test_a_pool_counts_each_person_once_and_guests_not_at_all(
    session: AsyncSession,
):
    """A pool's people are its communities' members, each once: somebody
    already in one of them joins another freely, and anybody else is turned
    away when the pool is full, as a full community turns them away. A
    community in the trash counts nobody. The deployment's pool counts
    active accounts, made or made active again."""
    seat = await create_user(session)
    member = await create_user(session)
    newcomer = await create_user(session)
    first = await create_guild(session, creator=seat)
    second = await create_guild(session, creator=seat)
    await create_guild_membership(
        session, user=member, guild=first, role=CommunityRole.member
    )
    first_id, second_id, newcomer_id = first.id, second.id, newcomer.id
    await create_pool(session, max_users=2, guild_ids=(first_id, second_id))

    await assert_member_capacity(session, guild_id=second_id, user_id=member.id)
    with pytest.raises(GuildCapacityError) as refused:
        await assert_member_capacity(session, guild_id=second_id, user_id=newcomer_id)
    assert refused.value.code == GuildMessages.POOL_USER_LIMIT_REACHED
    await session.rollback()
    await _trash(session, first_id)
    await assert_member_capacity(session, guild_id=second_id, user_id=newcomer_id)
    await session.rollback()

    accounts = len(
        (
            await session.exec(select(User.id).where(User.status == UserStatus.active))
        ).all()
    )
    await create_pool(session, whole_deployment=True, max_users=accounts + 1)
    assert await pools.account_room(session)
    await session.rollback()
    await create_user(session)
    leaving_id = (await create_user(session, status=UserStatus.deleted)).id
    assert not await pools.account_room(session)
    with pytest.raises(CodedError) as refused:
        await users_service.cancel_account_deletion(
            session, leaving_id, actor_user_id=leaving_id, via="operator"
        )
    assert refused.value.code == AuthMessages.ACCOUNT_LIMIT_REACHED
    await session.rollback()


async def test_registration_is_refused_when_the_deployment_is_full(
    client: AsyncClient, session: AsyncSession
):
    await create_user(session)
    await create_user(session, email="leaving@example.com", status=UserStatus.deleted)
    await create_pool(session, whole_deployment=True, max_users=1)
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "full@example.com",
            "password": "testpassword123",
            "username": "full",
        },
    )
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == AuthMessages.ACCOUNT_LIMIT_REACHED
    # Signing in would call the deletion off, and the deployment is full.
    response = await client.post(
        "/api/v1/auth/token",
        data={"username": "leaving@example.com", "password": "testpassword123"},
    )
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == AuthMessages.ACCOUNT_LIMIT_REACHED


async def test_billing_tells_a_person_how_much_of_a_pool_is_used(
    client: AsyncClient, session: AsyncSession
):
    """A pool's use reaches the person billing names while they may open
    billing: the whole server's only a billing capability holder, a group's a
    person billing said yes for too. Naming nobody, it reaches every active
    ``billing.control`` holder. Once per key, as a bell line leading to where
    they open billing. A pool or a person this deployment doesn't hold
    refuses its item."""
    from app.models.platform.billing import BillingAccess
    from app.models.platform.identity_ref import IdentityEntity
    from app.models.platform.notification import Notification, NotificationType
    from app.models.platform.user import UserRole
    from app.services.platform.identity_refs import billing_ref
    from app.testing import drain_notices

    owner = await create_user(session, role=UserRole.owner)
    second = await create_user(session, role=UserRole.owner)
    await create_user(session, role=UserRole.owner, status=UserStatus.suspended)
    trusted = await create_user(session)
    stranger = await create_user(session)
    owner_id, second_id = owner.id, second.id
    trusted_id, stranger_id = trusted.id, stranger.id
    session.add(
        BillingAccess(user_id=trusted_id, opens_billing=True, billing_version=1)
    )
    await session.commit()
    refs = {
        user_id: await billing_ref(IdentityEntity.user, user_id)
        for user_id in (owner_id, trusted_id, stranger_id)
    }
    await _pools_sync(
        client,
        {"pool_ref": "all", "version": 1, "fields": _caps(whole_deployment=True)},
        {"pool_ref": "north", "version": 1, "fields": _caps(max_users=5)},
    )

    def notice(key: str, user_id: int | None, pool: str, **over) -> dict:
        return {
            "key": key,
            "kind": "pool_usage",
            "pool_ref": pool,
            "recipient_user_ref": refs.get(user_id, "ubil_nobody"),
            "limit": "storage",
            "percent": 90,
            **over,
        }

    response = await billing_boundary.post(
        client,
        "notices",
        {
            "notices": [
                notice("k1", owner_id, "all"),
                notice("k1", owner_id, "all"),
                notice("k2", trusted_id, "north", limit="members", percent=75),
                notice("k3", trusted_id, "all"),
                notice("k4", stranger_id, "north"),
                notice("k5", owner_id, "south"),
                notice("k6", None, "north"),
                notice("k7", owner_id, "north", percent=80),
                notice("k8", None, "all", recipient_user_ref=None, limit="accounts"),
            ]
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["results"] == [
        {"key": "k1", "delivered": True},
        {"key": "k1", "delivered": False},
        {"key": "k2", "delivered": True},
        {"key": "k3", "delivered": False},
        {"key": "k4", "delivered": False},
        {"key": "k5", "error": "BILLING_POOL_NOT_FOUND"},
        {"key": "k6", "error": "BILLING_USER_NOT_FOUND"},
        {"key": "k7", "error": "BILLING_INVALID_PAYLOAD"},
        {"key": "k8", "delivered": True},
    ]

    await drain_notices()
    session.expire_all()
    lines = (
        await session.exec(
            select(Notification).where(Notification.type == NotificationType.pool_usage)
        )
    ).all()
    assert sorted(
        (line.user_id, line.data["target_path"], line.data["whole_deployment"])
        for line in lines
    ) == sorted(
        [
            (owner_id, "/settings/operator/billing", True),
            (owner_id, "/settings/operator/billing", True),
            (second_id, "/settings/operator/billing", True),
            (trusted_id, "/profile/billing", False),
        ]
    )
