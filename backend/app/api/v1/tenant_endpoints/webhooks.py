"""Outbound webhook subscriptions for a guild.

Register a URL and the change events it should receive; the delivery worker
POSTs signed, content-free envelopes to it (see
``app.services.tenant.outbox_poller``).

**A subscription's reach is the scope it names.** ``initiative_id`` means that
initiative's changes; omitting it means the whole community's, which is why
registering one of those is a guild admin's to do. Nobody's standing is read at
delivery: an envelope is identifiers and changed column names, and a consumer
reads current state back through the REST path, where every gate applies to the
read. An installed plug-in calling back does so on its own token, whose standing is
read on every call.

So a subscription is the community's integration configuration rather than the
personal property of whoever registered it, and it outlives their membership,
their role and their account.

  POST   /api/v1/c/{community_id}/webhooks/subscriptions
    body: {target_url, event_types, fields?, initiative_id?}
    → returns subscription + plaintext hmac_secret (one-time)
  GET    /api/v1/c/{community_id}/webhooks/subscriptions
  PATCH  /api/v1/c/{community_id}/webhooks/subscriptions/{id}
  DELETE /api/v1/c/{community_id}/webhooks/subscriptions/{id}

Every read includes ``dead_letter_count`` — how many of the poller's ledger
rows for that subscription (``app.services.tenant.outbox_poller``) gave up
retrying. It is the only surface a broken target has: the poller itself never
raises, so a nonzero count is what tells whoever owns the subscription to
check the target or deactivate it.

Who may rewrite or remove one is the row's own gates, the same ones that govern
the content it watches: initiative write access for an initiative-scoped
subscription, guild admin for a community-wide one. Authorship is not a gate in
this app.

An installed plug-in registers, rewrites and removes subscriptions on its
installation token. What it may register depends on the event types it names —
each needs the read scope of its tool — so the three routes take
:func:`app.api.deps.plugin_scope_checked` and the service asks those scopes of
the install's standing. An install rewrites and removes only the subscriptions
it registered.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    CheckedItems,
    GuildContextDep,
    RLSSessionDep,
    get_current_active_user,
    plugin_scope_checked,
)
from app.api.refusals import refuses
from app.core import webhook_events
from app.core.errors import CodedError
from app.core.messages import WebhookSubscriptionMessages
from app.core.plugin_scopes import PluginScopeAccess
from app.db.guild_standing import InstallContext
from app.db.query import ids_in
from app.models.platform.user import User
from app.models.tenant._mixins import ActorKind
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.webhook_subscription import WebhookSubscription
from app.schemas.query import ItemList
from app.schemas.tenant.webhook_subscription import (
    WebhookSubscriptionCreate,
    WebhookSubscriptionCreated,
    WebhookSubscriptionRead,
    WebhookSubscriptionUpdate,
)
from app.services.tenant import guild_plugins as guild_plugins_service
from app.services.tenant import webhook_refs
from app.services.tenant import webhook_subscriptions as subscriptions_service
from app.services.webhook_target_url import (
    WebhookTargetUrlError,
    WebhookTargetUrlPrivateError,
    assert_target_url_is_public_async,
)

router = APIRouter(route_class=ActorRoute)

#: What a subscription is written with.
_SUBSCRIPTION_CODES = [
    WebhookSubscriptionMessages.INVALID_TARGET_URL,
    WebhookSubscriptionMessages.PRIVATE_TARGET_URL,
    WebhookSubscriptionMessages.UNKNOWN_EVENT_TYPE,
    WebhookSubscriptionMessages.UNKNOWN_FIELD,
]

#: The routes an installed plug-in may call. Registering and rewriting ask the
#: read scope of each event type's tool, which the service checks once it has
#: the body, and which the plug-in API publishes for a client to ask first;
#: rewriting and removing reach only the install's own subscriptions.
SubscriptionsByEventType = Annotated[
    ActorContext,
    Depends(
        plugin_scope_checked(
            webhook_events.event_read_scopes(),
            per="event type",
            each=CheckedItems(
                "event_types",
                webhook_events.event_scopes(),
                tools=PluginScopeAccess.read,
            ),
        )
    ),
]
#: Removing names no event types.
SubscriptionByEventType = Annotated[
    ActorContext,
    Depends(plugin_scope_checked(webhook_events.event_read_scopes(), per="event type")),
]


async def _validate_target_url(url: str) -> None:
    """Reject URLs that resolve into private/loopback/link-local space.

    Async because DNS resolution can block; we don't want to stall the
    event loop on a slow resolver. Raises HTTPException with codes the
    frontend can localize.
    """
    try:
        await assert_target_url_is_public_async(url)
    except WebhookTargetUrlPrivateError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=WebhookSubscriptionMessages.PRIVATE_TARGET_URL,
        ) from exc
    except WebhookTargetUrlError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=WebhookSubscriptionMessages.INVALID_TARGET_URL,
        ) from exc


async def _subscriber_plugins(
    session: AsyncSession, install_ids: set[int]
) -> dict[int, str]:
    """The ``public_id`` of the plug-in behind each install in ``install_ids``,
    for those that have one: the sector a subscription it registered is named
    in."""
    if not install_ids:
        return {}
    installs = (
        await session.exec(
            select(GuildPlugin).where(ids_in(GuildPlugin.id, install_ids))
        )
    ).all()
    named: dict[int, str] = {}
    for install in installs:
        public_id = await guild_plugins_service.install_public_id(install)
        if public_id is not None:
            named[int(install.id)] = public_id
    return named


async def _named(
    session: AsyncSession,
    rows: list[WebhookSubscription],
    *,
    guild_id: int,
    dead_letter_counts: dict[int, int],
    actor: ActorContext | None = None,
) -> list[WebhookSubscriptionRead]:
    """Subscriptions, with the guild and each creator named for its receiver.

    Minted rather than stored, and in the same sector its deliveries use, so
    what a receiver reads here is what it will be sent — all of them in one
    session. An installed plug-in that registered one names no person on it, and
    its standing already carries what the install calls the guild, so nothing
    is minted for it here.
    """
    own_ref: str | None = None
    own: set[int | None] = set()
    if isinstance(actor, InstallContext) and actor.guild_ref is not None:
        own_ref = actor.guild_ref
        own = {
            row.id
            for row in rows
            if row.plugin_install_id == actor.install_id
            and row.created_by_kind == ActorKind.plugin
            and row.created_by == actor.install_id
        }
    # An install's own subscriptions are its token's plug-in; any other is read
    # from its install row.
    known = (
        {actor.install_id: actor.client_id} if isinstance(actor, InstallContext) else {}
    )
    plugins = known | await _subscriber_plugins(
        session,
        {
            row.plugin_install_id
            for row in rows
            if row.id not in own
            and row.plugin_install_id is not None
            and row.plugin_install_id not in known
        },
    )
    minted = iter(
        await webhook_refs.names_for_subscribers(
            guild_id=guild_id,
            subscribers=[
                (
                    plugins.get(row.plugin_install_id)
                    if row.plugin_install_id is not None
                    else None,
                    row.id,
                    (row.created_by,)
                    if row.created_by_kind == ActorKind.member
                    else (),
                )
                for row in rows
                if row.id not in own
            ],
        )
    )
    reads = []
    for row in rows:
        if own_ref is not None and row.id in own:
            guild_ref, actor_refs = own_ref, {}
        else:
            named = next(minted)
            if named is None:
                # Deleted while the page was read.
                continue
            guild_ref, actor_refs = named
        reads.append(
            WebhookSubscriptionRead(
                id=row.id,
                community_ref=guild_ref,
                initiative_id=row.initiative_id,
                created_by_ref=(
                    actor_refs[row.created_by]
                    if row.created_by_kind == ActorKind.member
                    else None
                ),
                target_url=row.target_url,
                event_types=row.event_types,
                fields=row.fields,
                active=row.active,
                dead_letter_count=dead_letter_counts.get(row.id, 0),
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
        )
    return reads


@router.post(
    "/subscriptions",
    response_model=WebhookSubscriptionCreated,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {400: _SUBSCRIPTION_CODES, 404: [WebhookSubscriptionMessages.NOT_FOUND]}
    ),
)
async def create_subscription(
    payload: WebhookSubscriptionCreate,
    session: ActorSessionDep,
    guild_context: SubscriptionsByEventType,
) -> WebhookSubscriptionCreated:
    """Register a webhook subscription: send one target the changes to one initiative,
    or to the whole community.

    The answer holds the HMAC secret deliveries are signed with. It is sent only here,
    so keep it.

    A member needs write access to the initiative, and a community-wide subscription
    takes an administrator. An installed plug-in registers one as itself: each event
    type needs the read scope of its tool, a token narrowed to one initiative registers
    for that initiative only, and a community-wide one needs a token that isn't
    narrowed. Otherwise it is refused with 403 (``PLUGIN_SCOPE_REQUIRED``).

    ``target_url`` must be https and resolve to a public address.
    """
    await _validate_target_url(str(payload.target_url))

    if isinstance(guild_context, InstallContext):
        (
            subscription,
            secret,
        ) = await subscriptions_service.create_install_subscription(
            session, context=guild_context, payload=payload
        )
    else:
        subscription, secret = await subscriptions_service.create_subscription(
            session,
            payload=payload,
            actor_user_id=guild_context.user_id,
            guild_id=guild_context.guild_id,
        )

    return WebhookSubscriptionCreated(
        # A subscription that was just created has no delivery history yet.
        **(
            await _named_one(
                session,
                subscription,
                guild_id=guild_context.guild_id,
                dead_letter_counts={},
                actor=guild_context,
            )
        ).model_dump(),
        hmac_secret=secret,
    )


async def _named_one(
    session: AsyncSession,
    row: WebhookSubscription,
    *,
    guild_id: int,
    dead_letter_counts: dict[int, int],
    actor: ActorContext | None = None,
) -> WebhookSubscriptionRead:
    """One subscription, named as :func:`_named` names it; not found once it
    has been deleted meanwhile."""
    named = await _named(
        session,
        [row],
        guild_id=guild_id,
        dead_letter_counts=dead_letter_counts,
        actor=actor,
    )
    if not named:
        raise CodedError(WebhookSubscriptionMessages.NOT_FOUND, 404)
    return named[0]


@router.get("/subscriptions", response_model=ItemList[WebhookSubscriptionRead])
async def list_subscriptions(
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> ItemList[WebhookSubscriptionRead]:
    """List subscriptions in the caller's community. ``hmac_secret`` is
    intentionally absent from the response — it is returned once, on create."""
    rows = await subscriptions_service.list_subscriptions(
        session, guild_id=guild_context.guild_id
    )
    counts = await subscriptions_service.dead_letter_counts(
        session, subscription_ids=[row.id for row in rows]
    )
    return ItemList(
        items=await _named(
            session, rows, guild_id=guild_context.guild_id, dead_letter_counts=counts
        )
    )


@router.patch(
    "/subscriptions/{subscription_id}",
    response_model=WebhookSubscriptionRead,
    responses=refuses(
        {400: _SUBSCRIPTION_CODES, 404: [WebhookSubscriptionMessages.NOT_FOUND]}
    ),
)
async def update_subscription(
    subscription_id: int,
    payload: WebhookSubscriptionUpdate,
    session: ActorSessionDep,
    guild_context: SubscriptionsByEventType,
) -> WebhookSubscriptionRead:
    """Change a subscription's target, events, fields or whether it is active.

    It takes what registering it would: write access to the initiative, or an
    administrator for a community-wide one. An installed plug-in reaches only the
    subscriptions it registered, and any other is a 404.

    ``fields`` sent as ``null`` clears them, so every change is delivered. A
    ``target_url`` is checked as it is on registering. An installed plug-in's answer
    counts no dead letters.
    """
    if payload.target_url is not None:
        await _validate_target_url(str(payload.target_url))

    install = guild_context if isinstance(guild_context, InstallContext) else None
    row = await subscriptions_service.update_subscription(
        session,
        subscription_id=subscription_id,
        guild_id=guild_context.guild_id,
        payload=payload,
        actor_user_id=guild_context.user_id,
        install=install,
    )
    counts = (
        {}
        if install is not None
        else await subscriptions_service.dead_letter_counts(
            session, subscription_ids=[row.id]
        )
    )
    return await _named_one(
        session,
        row,
        guild_id=guild_context.guild_id,
        dead_letter_counts=counts,
        actor=guild_context,
    )


@router.delete(
    "/subscriptions/{subscription_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    responses=refuses({404: [WebhookSubscriptionMessages.NOT_FOUND]}),
)
async def delete_subscription(
    subscription_id: int,
    session: ActorSessionDep,
    guild_context: SubscriptionByEventType,
) -> None:
    """Delete a subscription.

    It takes what registering it would. An installed plug-in reaches only the
    subscriptions it registered, and any other is a 404. The references it was given for
    people and things go with it, and an installed plug-in keeps its own.
    """
    await subscriptions_service.delete_subscription(
        session,
        subscription_id=subscription_id,
        guild_id=guild_context.guild_id,
        actor_user_id=guild_context.user_id,
        by_install=isinstance(guild_context, InstallContext),
    )
