"""Which name a webhook subscriber is given for a guild, and why that one.

The rule has one branch, and both sides of it matter. A plug-in that registered a
subscription already knows this guild and these people — it was told them in
this guild, and every other exchange it has with us uses those names. A delivery
has to arrive under the same ones, or the plug-in is holding two unrelated values
for one guild and can match an envelope to nothing.

A member registering a URL of their own has no plug-in to borrow from, so the
subscription is its own sector, and its names are the guild's own: kept in its
schema, under the subscription, and gone with it.
"""

from __future__ import annotations

from sqlalchemy import text

from app.models.platform.identity_ref import IdentityPurpose
from app.services.marketplace.plugin_refs import (
    ensure_plugin_guild_ref,
    ensure_plugin_ref,
)
from app.services.tenant import webhook_refs
from app.services.tenant.soft_delete import hard_purge_entity, soft_delete_entity
from app.testing import (
    create_guild,
    create_guild_plugin,
    create_initiative,
    create_user,
    create_webhook_subscription,
)


async def _with_plugin(session, user):
    """A guild with ``acme.tracker`` installed: only a plug-in installed in a
    community is given names there."""
    guild = await create_guild(session, creator=user)
    await create_guild_plugin(
        session,
        guild,
        user,
        definition={"plugin_kind": "service", "service": {"public_id": "acme.tracker"}},
    )
    await session.commit()
    return guild


async def _held(session, guild_id: int) -> set[tuple]:
    """Every name the guild's schema holds, as ``(subscription_id,
    entity_type, entity_id, ref)``."""
    rows = await session.exec(
        text(
            "SELECT subscription_id, entity_type, entity_id, ref"
            f' FROM "guild_{guild_id}".webhook_refs'
        )
    )
    return {tuple(row) for row in rows.all()}


async def test_a_plugin_hears_its_names_and_a_member_target_its_subscriptions(
    session,
):
    """The plug-in channel minted names for the plug-in, and a delivery repeats
    them rather than introducing a second set. A member registering a URL has no
    plug-in to borrow a sector from, so the subscription is one, and its names
    are kept under it in the guild's own schema; deleting it takes its own names,
    and never a plug-in's, which outlive any one subscription it registered."""
    user = await create_user(session)
    guild = await _with_plugin(session, user)
    plugin = "acme.tracker"

    named = await webhook_refs.name_for_subscriber(
        guild_id=guild.id,
        plugin=plugin,
        subscription_id=1,
        actor_ids=(user.id,),
    )
    assert named is not None
    guild_ref, actor_refs = named
    borrowed = await ensure_plugin_guild_ref(guild_id=guild.id, public_id=plugin)
    assert guild_ref == borrowed
    assert actor_refs[user.id] == await ensure_plugin_ref(
        guild_id=guild.id, public_id=plugin, user_id=user.id
    )
    assert await _held(session, guild.id) == set()

    subscription = await create_webhook_subscription(session, guild, user)
    named = await webhook_refs.name_for_subscriber(
        guild_id=guild.id,
        plugin=None,
        subscription_id=subscription.id,
        actor_ids=(user.id,),
    )
    assert named is not None
    guild_ref, actor_refs = named
    assert guild_ref.startswith("g" + IdentityPurpose.webhook.code + "_")
    assert actor_refs[user.id].startswith("u" + IdentityPurpose.webhook.code + "_")
    assert guild_ref != borrowed
    assert await _held(session, guild.id) == {
        (subscription.id, "guild", guild.id, guild_ref),
        (subscription.id, "user", user.id, actor_refs[user.id]),
    }

    await session.exec(
        text(f'DELETE FROM "guild_{guild.id}".webhook_subscriptions WHERE id = :id'),
        params={"id": subscription.id},
    )
    await session.commit()
    assert await _held(session, guild.id) == set()
    assert (
        await ensure_plugin_guild_ref(guild_id=guild.id, public_id=plugin) == borrowed
    )


async def test_a_subscription_with_no_plugin_to_borrow_from_is_named_as_its_own(
    session,
):
    """A subscription deleted between a page's listing and its naming is named
    nothing, and the rest as ever; an erased plug-in's subscription is named in
    its own sector rather than bringing the plug-in's names back; and an
    initiative's subscriptions take their names with them."""
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    kept = await create_webhook_subscription(session, guild, user)
    gone = await create_webhook_subscription(session, guild, user)
    gone_id = gone.id
    await session.exec(
        text(f'DELETE FROM "guild_{guild.id}".webhook_subscriptions WHERE id = :id'),
        params={"id": gone_id},
    )
    await session.commit()

    named, deleted = await webhook_refs.names_for_subscribers(
        guild_id=guild.id,
        subscribers=[(None, kept.id, (user.id,)), (None, gone_id, (user.id,))],
    )
    assert named is not None and set(named[1]) == {user.id}
    assert deleted is None
    held = await _held(session, guild.id)
    assert {row[3] for row in held} == {named[0], named[1][user.id]}

    # Once a plug-in may not be named here (it has no install).
    erased = await create_webhook_subscription(session, guild)
    named = await webhook_refs.name_for_subscriber(
        guild_id=guild.id, plugin="acme.tracker", subscription_id=erased.id
    )
    assert named is not None
    guild_ref, _ = named
    assert guild_ref.startswith("g" + IdentityPurpose.webhook.code + "_")
    held |= {(erased.id, "guild", guild.id, guild_ref)}
    assert await _held(session, guild.id) == held

    initiative = await create_initiative(session, guild, user)
    subscription = await create_webhook_subscription(
        session, guild, user, initiative_id=initiative.id
    )
    await webhook_refs.name_for_subscriber(
        guild_id=guild.id,
        plugin=None,
        subscription_id=subscription.id,
        actor_ids=(user.id,),
    )
    assert {row[0] for row in await _held(session, guild.id)} == {
        kept.id,
        erased.id,
        subscription.id,
    }
    await soft_delete_entity(
        session, initiative, deleted_by_user_id=user.id, retention_days=30
    )
    await session.commit()
    await hard_purge_entity(session, initiative)
    await session.commit()
    assert await _held(session, guild.id) == held
