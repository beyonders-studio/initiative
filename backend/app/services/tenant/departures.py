"""Leaving a community: the half in its own schema, as a sweep.

A removal from a community deletes the person's ``guild_memberships`` row in
the request (``app.services.platform.guilds.remove_user_from_guild``), and
their standing there ends as it commits: without a live membership the
database admits none (``app.db.authorization.live_membership``). The removal
arms this sweep, which then takes them out of the community's content as the
platform: every initiative, whose departure trigger clears every row naming
them there, and what its plug-ins hold for them. Who has left is read from the
data: whoever the community still keeps those rows for and has no membership.
Somebody who comes back before the sweep reaches them is cleared as they
join (:func:`finish`), so nothing they kept is theirs again.

What crosses ``public`` / ``guild_<id>``: the sweep reads the user ids of the
community's own ``public.guild_memberships`` rows. Nothing is written there.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, exists, func, literal_column, or_
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import cohorts, gucs
from app.db.request_context import SystemGuild
from app.db.session import set_rls_context
from app.models.platform.guild import GuildMembership
from app.models.tenant.guild_plugin_user_connection import GuildPluginUserConnection
from app.models.tenant.initiative import InitiativeMember
from app.models.tenant.personal_item import PersonalItem
from app.models.tenant.plugin_member_consent import PluginMemberConsent
from app.models.tenant.resource_grant import ResourceGrant

#: The sweep's timer kind.
KIND = "departures"

#: How the plug-in revocations a departure sends name themselves.
REASON = "departed"

#: The rows a departure removes whole, by the column naming the person, and
#: what narrows them to those: a grant on the community's own archived content
#: outlives a departure, and so does a block on a plug-in.
_REMOVED: tuple[tuple[Any, tuple[ColumnElement[bool], ...]], ...] = (
    (InitiativeMember.user_id, ()),
    (ResourceGrant.user_id, (col(ResourceGrant.initiative_id).is_not(None),)),
    (
        GuildPluginUserConnection.user_id,
        (col(GuildPluginUserConnection.blocked_at).is_(None),),
    ),
    (PluginMemberConsent.user_id, ()),
    (PersonalItem.user_id, ()),
)


def _gone(user_id: Any) -> ColumnElement[bool]:
    """``user_id`` names somebody with no membership in the routed community;
    a row naming nobody (a grant to everyone) is no departure."""
    return col(user_id).is_not(None) & col(user_id).not_in(
        select(GuildMembership.user_id).where(
            GuildMembership.guild_id == literal_column(str(gucs.GUILD_ID))
        )
    )


def _left(user_id: int | None = None) -> ColumnElement[bool]:
    """Whether the routed community keeps rows for somebody who has left it,
    or for ``user_id`` when given."""
    return or_(
        *(
            exists().where(
                _gone(column),
                *also,
                *(() if user_id is None else (col(column) == user_id,)),
            )
            for column, also in _REMOVED
        )
    )


def next_due(_now: datetime) -> Any:
    """Now, while the routed community keeps rows for somebody who has left
    it; else NULL."""
    return select(func.now()).where(_left())


async def visit(session: AsyncSession, guild_id: int) -> None:
    """Take everyone who has left the community out of its content, one
    person a transaction."""
    departed: set[int] = set()
    for column, also in _REMOVED:
        found = await session.exec(
            select(column).where(_gone(column), *also).distinct()
        )
        departed.update(found.all())
    from app.services.platform.guilds import lock_guild_seats

    for user_id in sorted(departed):
        # Asked again under the lock a join takes: somebody who came back
        # since is a member again, and what they hold now is theirs.
        await lock_guild_seats(session, guild_id)
        if (await session.exec(select(_left(user_id)))).one():
            await leave(session, guild_id=guild_id, user_id=user_id)
        await session.commit()


async def finish(*, guild_id: int, user_id: int) -> None:
    """Clear what the community still holds for ``user_id`` from a departure
    the sweep has not reached, as the platform, on a session of its own that
    commits ahead of the caller's. For a join, before its membership is
    written, while the caller holds the community's seat lock
    (``guilds.lock_guild_seats``): taking it here would wait on the caller."""
    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, SystemGuild(guild_id))
        if (await session.exec(select(_left(user_id)))).one():
            await leave(session, guild_id=guild_id, user_id=user_id)
            await session.commit()


async def leave(
    session: AsyncSession, *, guild_id: int, user_id: int, reason: str = REASON
) -> None:
    """Take ``user_id`` out of the routed community's content: every
    initiative and what they kept there, the credentials they connected to
    its plug-ins, whose plug-ins are told once this commits, and what they
    let its plug-ins do as them."""
    from app.services.tenant import initiatives as initiatives_service
    from app.services.tenant import plugin_connections, plugin_member_consents

    await initiatives_service.remove_user_from_guild_initiatives(
        session, guild_id=guild_id, user_id=user_id
    )
    await plugin_connections.delete_member_connections(
        session, user_id=user_id, reason=reason
    )
    await plugin_member_consents.delete_member_consents(session, user_id=user_id)
