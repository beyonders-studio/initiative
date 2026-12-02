"""The properties a reference has to hold, stated as tests: what a rendered
value looks like, what minting and resolving guarantee, and what removal and
the sweep take."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel import update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.identity_ref import (
    REF_MAX_LENGTH,
    REF_RANDOM_LENGTH,
    IdentityEntity,
    IdentityPurpose,
    IdentityRef,
    ref_prefix,
)
from app.services.platform.identity_refs import (
    REF_GRACE_PERIOD,
    drop_guild_refs,
    ensure_ref,
    mint_ref,
    purge_retired_refs,
    resolve_ref,
)

BILLING = IdentityPurpose.billing


def test_the_rendered_value():
    """A prefix naming the entity and the purpose, and a random half that fits
    a JWT claim and a URL; two mints never agree."""
    ref = mint_ref(IdentityEntity.guild, BILLING)
    prefix, _, random_half = ref.partition("_")
    assert prefix == "gbil"
    assert len(random_half) == REF_RANDOM_LENGTH
    assert len(ref) <= REF_MAX_LENGTH
    assert random_half.replace("-", "").replace("_", "").isalnum()
    assert ref_prefix(IdentityEntity.user, BILLING) == "ubil"
    assert ref_prefix(IdentityEntity.user, IdentityPurpose.plugin) == "uplu"
    assert mint_ref(IdentityEntity.user, BILLING) != mint_ref(
        IdentityEntity.user, BILLING
    )


class TestMintingAndResolving:
    async def test_two_first_callers_racing_get_one_reference(self, session, engine):
        """The claim ``ensure_ref`` makes about concurrency, exercised.

        Two independent sessions mint the same (entity, purpose) at once. The
        partial unique index lets one insert land; the other's
        ``ON CONFLICT DO NOTHING`` waits for it, no-ops, and reads back the
        winner's value.
        """
        maker = async_sessionmaker(
            bind=engine, class_=AsyncSession, expire_on_commit=False
        )

        async def mint() -> str:
            async with maker() as racing:
                ref = await ensure_ref(
                    racing,
                    entity_type=IdentityEntity.guild,
                    entity_id=77,
                    purpose=BILLING,
                )
                await racing.commit()
                return ref

        first, second = await asyncio.gather(mint(), mint())
        assert first == second

        settled = await resolve_ref(session, ref=first)
        assert settled is not None and settled.entity_id == 77

    async def test_one_entity_gets_an_unrelated_value_per_purpose(self, session):
        billing = await ensure_ref(
            session, entity_type=IdentityEntity.user, entity_id=1, purpose=BILLING
        )
        at_plugin = await ensure_ref(
            session,
            entity_type=IdentityEntity.user,
            entity_id=1,
            purpose=IdentityPurpose.plugin,
            sector_guild_id=3,
            sector_plugin="acme.app7",
        )
        assert billing != at_plugin

    async def test_a_reference_resolves_to_its_entity(self, session):
        ref = await ensure_ref(
            session, entity_type=IdentityEntity.guild, entity_id=9, purpose=BILLING
        )
        row = await resolve_ref(session, ref=ref)
        assert row is not None
        assert row.entity_type == IdentityEntity.guild
        assert row.entity_id == 9
        assert row.purpose == BILLING

    @pytest.mark.parametrize("candidate", ["", "gbil_nope", "x" * (REF_MAX_LENGTH + 1)])
    async def test_a_value_we_never_minted_resolves_to_nothing(
        self, session, candidate
    ):
        assert await resolve_ref(session, ref=candidate) is None


class TestRemoval:
    async def test_a_deleted_guild_leaves_neither_half(self, session):
        """A guild is in this table twice and both have to go.

        Its members are named to each plug-in installed there, in sectors the guild
        owns. The guild itself is named by billing, whose sector is the whole
        deployment — so those rows carry no ``sector_guild_id`` and a sweep
        looking for one never finds them.
        """
        own = await ensure_ref(
            session, entity_type=IdentityEntity.guild, entity_id=5, purpose=BILLING
        )
        member = await ensure_ref(
            session,
            entity_type=IdentityEntity.user,
            entity_id=9,
            purpose=IdentityPurpose.plugin,
            sector_guild_id=5,
            sector_plugin="acme.app2",
        )
        elsewhere = await ensure_ref(
            session, entity_type=IdentityEntity.guild, entity_id=6, purpose=BILLING
        )

        assert await drop_guild_refs(session, guild_id=5) == 2
        assert await resolve_ref(session, ref=own) is None
        assert await resolve_ref(session, ref=member) is None
        # Another guild's name is not this guild's to take.
        assert await resolve_ref(session, ref=elsewhere) is not None

    async def test_the_sweep_takes_only_what_has_stopped_resolving(self, session):
        live = await ensure_ref(
            session, entity_type=IdentityEntity.user, entity_id=1, purpose=BILLING
        )
        retired = await ensure_ref(
            session, entity_type=IdentityEntity.user, entity_id=2, purpose=BILLING
        )
        await session.exec(
            update(IdentityRef)
            .where(IdentityRef.ref == retired)
            .values(retired_at=datetime.now(UTC))
        )

        assert (await resolve_ref(session, ref=retired)) is not None
        purged = await purge_retired_refs(session)
        assert purged == 0

        later = datetime.now(UTC) + REF_GRACE_PERIOD + timedelta(days=1)
        assert await purge_retired_refs(session, now=later) == 1
        assert await resolve_ref(session, ref=live) is not None
        assert await resolve_ref(session, ref=retired) is None


class TestTheBillingPair:
    async def test_it_names_the_user_and_the_guild_differently(self, session):
        from app.services.platform.identity_refs import billing_refs

        user_ref, guild_ref = await billing_refs(user_id=1, guild_id=1)
        assert user_ref.startswith("ubil_")
        assert guild_ref.startswith("gbil_")
        assert user_ref != guild_ref

    async def test_asking_twice_gives_the_same_pair(self, session):
        from app.services.platform.identity_refs import billing_refs

        first = await billing_refs(user_id=3, guild_id=4)
        assert await billing_refs(user_id=3, guild_id=4) == first


class TestTheSweep:
    async def test_it_takes_what_names_nobody_and_keeps_what_can_come_back(
        self, session
    ):
        from sqlmodel import select

        from app.models.platform.guild import CommunityStatus
        from app.models.platform.identity_ref import IdentityRef
        from app.models.platform.user import UserStatus
        from app.services.platform.identity_refs import sweep_identity_refs
        from app.testing import create_guild, create_user

        active = await create_user(session)
        leaving = await create_user(session, status=UserStatus.deleted)
        erased = await create_user(session, status=UserStatus.anonymized)
        live_guild = await create_guild(session, creator=active)
        retained_guild = await create_guild(session, creator=active)
        retained_guild.status = CommunityStatus.deleted.value
        session.add(retained_guild)
        await session.commit()
        gone_id = retained_guild.id + 1000

        async def user_ref(user_id: int) -> str:
            return await ensure_ref(
                session,
                entity_type=IdentityEntity.user,
                entity_id=user_id,
                purpose=BILLING,
            )

        async def guild_ref(guild_id: int) -> str:
            return await ensure_ref(
                session,
                entity_type=IdentityEntity.guild,
                entity_id=guild_id,
                purpose=BILLING,
            )

        async def plugin_ref(guild_id: int) -> str:
            return await ensure_ref(
                session,
                entity_type=IdentityEntity.user,
                entity_id=active.id,
                purpose=IdentityPurpose.plugin,
                sector_guild_id=guild_id,
                sector_plugin="acme.app1",
            )

        kept = [
            await user_ref(active.id),
            await user_ref(leaving.id),
            await guild_ref(live_guild.id),
            await guild_ref(retained_guild.id),
            await plugin_ref(live_guild.id),
            # A deleted guild's plug-ins are told to erase at its purge.
            await plugin_ref(retained_guild.id),
        ]
        swept = [
            await user_ref(erased.id),
            await user_ref(gone_id),
            await guild_ref(gone_id),
            await plugin_ref(gone_id),
        ]
        await session.commit()

        assert await sweep_identity_refs(session) > 0
        for ref in kept:
            assert await resolve_ref(session, ref=ref) is not None, ref
        for ref in swept:
            assert await resolve_ref(session, ref=ref) is None, ref
        # Every purpose goes, not only the ones minted here: each account
        # carries a client reference from the moment it exists.
        left = await session.exec(
            select(IdentityRef).where(
                IdentityRef.entity_type == IdentityEntity.user,
                IdentityRef.entity_id == erased.id,
            )
        )
        assert left.all() == []
        assert await sweep_identity_refs(session) == 0
