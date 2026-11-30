"""A community's entry form, and removing the newcomers who leave it unanswered.

A community may name one of its forms as the form somebody answers on joining
(``guild_settings.entry_form_id``). A member who joined after it was set, and
who has submitted no response to it when the window ends, is removed, as an
admin removes somebody: not banned, so they may join again and answer. Members
already there when it was set are never asked, and neither is a guest, whose
inviter lets them into named initiatives. A form whose sharing does not reach
every member asks nobody. A later Publish that asks people
again shows the form as missing and removes nobody: any submitted response
keeps its respondent in.

What crosses ``public`` / ``guild_<id>``: the sweep reads the community's own
``public.guild_memberships`` rows (who joined, and when) and asks the
community's schema which of them have answered. Nothing a response says
crosses; only whether one exists, as a member kept or removed, and the removal
is the one every removal makes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from sqlalchemy import and_, exists, func, literal_column
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import Tool
from app.db import gucs, post_commit
from app.models.platform.guild import CommunityRole, GuildMembership
from app.models.tenant.form import Form, FormResponse
from app.models.tenant.guild_setting import GuildSetting
from app.models.tenant.resource_grant import ResourceGrant

#: The sweep's timer kind.
KIND = "entry_forms"

#: The longest a community gives newcomers, in hours: thirty days.
MAX_WINDOW_HOURS = 24 * 30

#: How a removal for an unanswered entry form names itself.
VIA = "entry_form"


def _answered(form_id: Any) -> Any:
    """The members who have submitted a response to the form, whichever
    version: one that no longer counts still keeps its respondent in."""
    return select(FormResponse.respondent_id).where(
        FormResponse.form_id == form_id,
        col(FormResponse.submitted_at).is_not(None),
        col(FormResponse.deleted_at).is_(None),
    )


def everyone_reads(form_id: Any) -> Any:
    """Whether the form's sharing reaches every member of the community,
    which is what lets it ask a newcomer anything."""
    return exists().where(
        ResourceGrant.resource_type == Tool.form,
        ResourceGrant.resource_id == form_id,
        col(ResourceGrant.all_initiative_members).is_(True),
        col(ResourceGrant.plugin_install_id).is_(None),
    )


def _owing(settings: Any, guild_id: Any) -> Any:
    """The community's members who owe its entry form: joined as members after
    it was set, and no submitted response from them."""
    return (
        GuildMembership.guild_id == guild_id,
        GuildMembership.role == CommunityRole.member,
        GuildMembership.joined_at > settings.entry_form_set_at,
        col(GuildMembership.user_id).not_in(_answered(settings.entry_form_id)),
    )


async def _asked(session: AsyncSession) -> tuple[GuildSetting, Form] | None:
    """The routed community's settings and its entry form, while one is set,
    takes answers (``forms.join_form``) and every member may open it."""
    from app.services.tenant import forms as forms_service

    settings = (await session.exec(select(GuildSetting))).first()
    if settings is None or settings.entry_form_set_at is None:
        return None
    form = await forms_service.join_form(session, settings.entry_form_id)
    if form is None or not (await session.exec(select(everyone_reads(form.id)))).one():
        return None
    return settings, form


def next_due(_now: datetime) -> Any:
    """When the routed community next has somebody to remove: the earliest
    deadline of a member who owes its entry form, or NULL."""
    settings = GuildSetting
    deadline = GuildMembership.joined_at + func.make_interval(
        0, 0, 0, 0, settings.entry_form_window_hours
    )
    return (
        select(func.min(deadline))
        .select_from(settings)
        .join(Form, col(Form.id) == settings.entry_form_id)
        .join(GuildMembership, literal_column("true"))
        .where(
            col(settings.entry_form_set_at).is_not(None),
            col(Form.archived_at).is_(None),
            col(Form.deleted_at).is_(None),
            everyone_reads(Form.id),
            *_owing(settings, literal_column(str(gucs.GUILD_ID))),
        )
    )


async def bounce(session: AsyncSession, guild_id: int) -> datetime | None:
    """Remove each member whose entry form window has passed unanswered, and
    answer when the next one's does."""
    from app.services.content_sockets import sockets as content_sockets
    from app.services.platform import guilds as guilds_service

    asked = await _asked(session)
    if asked is None:
        return None
    settings, _form = asked
    window = timedelta(hours=settings.entry_form_window_hours)
    now = datetime.now(UTC)
    owing = (
        await session.exec(
            select(GuildMembership.user_id, GuildMembership.joined_at).where(
                *_owing(settings, guild_id)
            )
        )
    ).all()
    later: datetime | None = None
    for user_id, joined_at in owing:
        deadline = joined_at + window
        if deadline > now:
            later = deadline if later is None else min(later, deadline)
            continue
        # Removed only as the membership was read, and while they still owe
        # it: they may have answered, left and joined again, or been made an
        # admin since the list was read.
        if await guilds_service.remove_user_from_guild(
            session,
            guild_id=guild_id,
            user_id=user_id,
            actor_user_id=None,
            via=VIA,
            only_if=and_(
                GuildMembership.joined_at == joined_at,
                GuildMembership.role == CommunityRole.member,
                col(GuildMembership.user_id).not_in(_answered(settings.entry_form_id)),
            ),
        ):
            post_commit.after_commit(
                session, partial(content_sockets.revoke_user, guild_id, user_id)
            )
    await session.commit()
    return later


async def owed_by(
    session: AsyncSession, guild_id: int, user_id: int
) -> tuple[int, datetime] | None:
    """The entry form ``user_id`` owes the routed community, and when their
    window ends, or None when they owe it nothing."""
    asked = await _asked(session)
    if asked is None:
        return None
    settings, form = asked
    joined = (
        await session.exec(
            select(GuildMembership.joined_at).where(
                GuildMembership.user_id == user_id, *_owing(settings, guild_id)
            )
        )
    ).first()
    if joined is None:
        return None
    assert form.id is not None
    return form.id, joined + timedelta(hours=settings.entry_form_window_hours)
