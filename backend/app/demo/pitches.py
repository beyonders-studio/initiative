"""Pitches, and the links that hand them out: invites into the pitch, which
in demo mode open a copy of it rather than a seat in it.

A pitch is an ordinary community, made from an uploaded bundle and tailored in
the app by the pitch editors, who are its admins. Other accounts may be named
to sit in it in any role, which a pitch's every remaking seats again. Publishing it is exporting
it: a copy imports the pitch's newest finished community export, so edits
nobody has published never reach a visitor.

Pitches and the pool's communities are created by the demo host, an account
nobody signs in as, which holds their seat.
"""

from __future__ import annotations

import asyncio
import string
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from sqlalchemy import exists, func, or_, tuple_, update
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel.sql.expression import SelectOfScalar

from app.core import usernames
from app.core.config import settings
from app.core.image_headers import validate_image
from app.db import cohorts
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.demo import accounts
from app.models.platform.demo import DemoSandbox, LinkState
from app.models.platform.guild import (
    CommunityJoinPolicy,
    CommunityRole,
    CommunityStatus,
    Guild,
    GuildInvite,
)
from app.models.platform.guild_image import IMAGE_SPECS, GuildImageVariant
from app.models.platform.user import User
from app.models.tenant.data_job import DataJob, DataJobDirection, DataJobStatus
from app.models.tenant.initiative import (
    Initiative,
    InitiativeMember,
    InitiativeRoleModel,
)
from app.schemas.platform.demo import DemoDirectoryCard, PitchSeat
from app.schemas.tenant.import_job import BackupPlanPerson
from app.services.import_engine import backup as backup_service
from app.services.import_engine import worker as import_worker
from app.services.import_engine.common import handle_key
from app.services.platform import guild_images, guild_purge, rules
from app.services.platform import guilds as guilds_service

#: How long a link lasts unless it is made for longer, or for good.
LINK_LIFETIME = timedelta(days=30)
#: What a visitor may be in their copy.
LINK_ROLES = guilds_service.DEMO_GUEST_ROLES
#: How long a visitor's copy lasts.
COPY_DAYS = 1
#: How long making a pitch waits for its import, and how often it looks.
IMPORT_TIMEOUT_SECONDS = 30 * 60
IMPORT_POLL_SECONDS = 1.0
#: The longest billing tier id a link may name, and what one is made of.
TIER_MAX_LENGTH = 32
_TIER_CHARS = frozenset(string.ascii_lowercase + string.digits + "_-")


_COMMUNITY_ROLE = {
    PitchSeat.member: CommunityRole.member,
    PitchSeat.manager: CommunityRole.member,
    PitchSeat.admin: CommunityRole.admin,
    PitchSeat.superadmin: CommunityRole.superadmin,
}
#: The built-in initiative role each seat takes in every initiative; the
#: community's admins reach every initiative without one.
_INITIATIVE_ROLE = {PitchSeat.member: "member", PitchSeat.manager: "project_manager"}


def link_url(token: str) -> str:
    """The address a link's token is handed out at. The token rides in the
    fragment, which the browser keeps to itself."""
    return f"{settings.APP_URL.rstrip('/')}/demo#{token}"


def is_tier(plan: str) -> bool:
    """Whether ``plan`` reads as a billing tier's id: 1 to
    :data:`TIER_MAX_LENGTH` lowercase letters, digits, ``_`` and ``-``."""
    return 0 < len(plan) <= TIER_MAX_LENGTH and set(plan) <= _TIER_CHARS


def link_state(link: GuildInvite, now: datetime) -> LinkState:
    """Whether the link still opens copies, and if not, why. A link used up
    also ends at its last opening, so that is asked first."""
    if link.max_uses is not None and link.uses >= link.max_uses:
        return LinkState.used_up
    if link.expires_at is not None and link.expires_at <= now:
        return LinkState.expired
    return LinkState.live


async def seat_cast(
    session: AsyncSession,
    *,
    guild_id: int,
    people: list[BackupPlanPerson],
    actor_id: int,
) -> dict[str, int]:
    """Seat as members of the community the personas among ``people``, the
    people a bundle names, under the names it gives them, past its plan's
    caps. Returns their ids by handle, as an import maps people.

    A persona is an account nobody signs in to that is not the demo host and
    not a visitor, who is a guest of their copy."""
    named: dict[tuple[str, int], BackupPlanPerson] = {}
    for person in people:
        name, digits = usernames.parse_handle(person.handle)
        if digits is not None and len(digits) == usernames.DISCRIMINATOR_DIGITS:
            named[(name.lower(), int(digits))] = person
    if not named:
        return {}
    personas = await session.exec(
        select(User).where(
            tuple_(func.lower(User.username), User.discriminator).in_(list(named)),
            accounts.unloginable(),
            User.id != actor_id,
            ~accounts.visitor(),
        )
    )
    seated: dict[str, int] = {}
    for user in personas.all():
        person = named[(user.username.lower(), user.discriminator)]
        await guilds_service.ensure_membership(
            session,
            guild_id=guild_id,
            user_id=user.id,
            actor_user_id=actor_id,
            skip_caps=True,
        )
        if person.name:
            await guilds_service.set_member_display_name(
                session, guild_id=guild_id, user_id=user.id, display_name=person.name
            )
        seated[handle_key(person.handle)] = cast(int, user.id)
    return seated


async def make_pitch(
    *,
    bundle: Path,
    name: str,
    logo: bytes | None = None,
    editors: Sequence[str] = (),
    seats: Mapping[str, PitchSeat] | None = None,
    directory: DemoDirectoryCard | None = None,
) -> int:
    """Make a pitch named ``name`` from ``bundle``, with ``logo`` as its icon,
    and publish it. Returns its id.

    The accounts ``editors`` names by handle are made its admins, those
    ``seats`` names sit where it says (:class:`PitchSeat`), the personas the
    bundle names are seated in it past its plan's caps, and its dates move
    from the bundle's export to now. Raises ``ValueError`` for a handle that names no account. With ``directory`` it is listed in the community
    directory with that card, and its initiatives take the card's join
    policy. The import runs here; the export is queued once it is done."""
    icon = validate_image(IMAGE_SPECS[GuildImageVariant.icon], logo) if logo else None
    # Refused here, before a community is made for it.
    plan = await asyncio.to_thread(
        backup_service.plan_backup, bundle, existing_initiative_names=set()
    )
    async with cohorts.system_session(None) as session:
        await set_rls_context(session, Unattributed())
        placed: dict[int, PitchSeat] = {}
        for handle, seat in [(h, PitchSeat.admin) for h in editors] + list(
            (seats or {}).items()
        ):
            named = await accounts.by_handle(session, handle)
            if named is None:
                raise ValueError(f"no account is {handle}")
            placed[cast(int, named.id)] = seat
        host = await accounts.demo_host(session)
        guild = await guilds_service.provision_new_guild(
            session, name=name, creator=host
        )
        guild_id = cast(int, guild.id)
        await guilds_service.welcome_new_guild(guild_id, owner_user_id=host.id)
        for user_id, seat in placed.items():
            await guilds_service.ensure_membership(
                session,
                guild_id=guild_id,
                user_id=user_id,
                role=_COMMUNITY_ROLE[seat],
                force_role=True,
                actor_user_id=host.id,
            )
        seated = await seat_cast(
            session, guild_id=guild_id, people=plan.people, actor_id=host.id
        )
        await session.commit()
    try:
        async with cohorts.system_session(guild_id) as session:
            await set_rls_context(session, SystemGuild(guild_id))
            job = await backup_service.stage_backup_job(
                session,
                guild_id=guild_id,
                user=host,
                payload=bundle,
                status=DataJobStatus.queued,
                anchor=datetime.fromisoformat(plan.exported_at)
                if plan.exported_at
                else None,
                people_map=seated,
                # The pitch is made from the bundle, so it takes the bundle's
                # community settings, pictures and plug-ins too.
                restore_community=True,
                install_plugins=[plugin.listing_uid for plugin in plan.plugins],
            )
            await session.commit()
            job_id = cast(int, job.id)
        await _wait_for_import(guild_id, job_id)
        await _seat_in_initiatives(guild_id, placed)
        if icon is not None:
            # The logo it was made with, over the bundle's own.
            async with cohorts.system_session(None) as session:
                await set_rls_context(session, Unattributed())
                await guild_images.set_images(
                    session,
                    guild_id=guild_id,
                    renditions={GuildImageVariant.icon: icon},
                )
                await session.commit()
    except Exception:
        # A pitch whose import did not finish is not left behind, so trying
        # again makes one community rather than two.
        async with cohorts.system_session(None) as session:
            await set_rls_context(session, Unattributed())
            unfinished = await session.get(Guild, guild_id)
            if unfinished is not None:
                await guild_purge.destroy_now(session, unfinished)
        raise
    if directory is not None:
        # Listed only once its content is in.
        async with cohorts.system_session(None) as session:
            await set_rls_context(session, Unattributed())
            listed = await session.get(Guild, guild_id)
            if listed is not None:
                await _list(session, listed, directory)
            await session.commit()
        async with cohorts.system_session(guild_id) as session:
            await set_rls_context(session, SystemGuild(guild_id))
            await session.exec(
                update(Initiative).values(join_policy=directory.join_policy.value)
            )
            await session.commit()
    await publish(guild_id, host)
    return guild_id


async def _seat_in_initiatives(guild_id: int, placed: Mapping[int, PitchSeat]) -> None:
    """Put each member and manager ``placed`` names in every initiative the
    import made, on its seat's built-in role."""
    wanted = {
        user_id: _INITIATIVE_ROLE[seat]
        for user_id, seat in placed.items()
        if seat in _INITIATIVE_ROLE
    }
    if not wanted:
        return
    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, SystemGuild(guild_id))
        roles = (await session.exec(select(InitiativeRoleModel))).all()
        by_initiative: dict[int, dict[str, int]] = {}
        for role in roles:
            by_initiative.setdefault(role.initiative_id, {})[role.name] = cast(
                int, role.id
            )
        held = {
            (member.initiative_id, member.user_id)
            for member in (await session.exec(select(InitiativeMember))).all()
        }
        for initiative_id, named_roles in by_initiative.items():
            for user_id, role_name in wanted.items():
                if (initiative_id, user_id) in held or role_name not in named_roles:
                    continue
                session.add(
                    InitiativeMember(
                        initiative_id=initiative_id,
                        user_id=user_id,
                        role_id=named_roles[role_name],
                    )
                )
        await session.commit()


async def _list(session: AsyncSession, guild: Guild, card: DemoDirectoryCard) -> None:
    """Put the community in the directory with ``card``, and the directory
    on. Staged."""
    await rules.put(session, "community_directory_enabled", True)
    guild.join_policy = CommunityJoinPolicy.open.value
    guild.categories = guilds_service.normalize_categories(
        [category.value for category in card.categories]
    )
    # A listing declares its audience, and the demo's are all ages.
    guild.has_adult_content = False
    session.add(guild)
    await session.flush()


async def delete_pitch(session: AsyncSession, pitch_id: int) -> bool:
    """End the pitch's links and delete its community now. ``False`` when it
    is not a pitch. Raises ``HoldsInForce`` while the platform holds anything
    there, its links already ended. ``session`` is a platform system
    session."""
    if not await is_pitch(session, pitch_id):
        return False
    now = datetime.now(UTC)
    await session.exec(
        update(GuildInvite)
        .where(
            GuildInvite.guild_id == pitch_id,
            or_(GuildInvite.expires_at.is_(None), GuildInvite.expires_at > now),
        )
        .values(expires_at=now)
    )
    await session.commit()
    pitch = await session.get(Guild, pitch_id)
    if pitch is not None:
        await guild_purge.destroy_now(session, pitch)
    return True


async def _wait_for_import(guild_id: int, job_id: int) -> None:
    """Run the import job here unless a server's import worker claims it
    first, and wait for it either way. Raises unless every entry applied."""
    deadline = asyncio.get_running_loop().time() + IMPORT_TIMEOUT_SECONDS
    while True:
        async with cohorts.system_session(guild_id) as session:
            await set_rls_context(session, SystemGuild(guild_id))
            job = await session.get(DataJob, job_id)
            if job is None or job.status not in (
                DataJobStatus.queued,
                DataJobStatus.running,
            ):
                break
            task = await import_worker.jobs.claim(session, guild_id)
        if task is not None:
            await task
        elif asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"the import into community {guild_id} timed out")
        else:
            await asyncio.sleep(IMPORT_POLL_SECONDS)
    if job is None or job.status != DataJobStatus.done:
        raise RuntimeError(
            f"the import into community {guild_id} ended "
            f"{job.status if job else 'missing'}: {job.error if job else ''}"
        )
    failed = [
        entry["path"]
        for entry in (job.result or {}).get("entries", [])
        if entry["status"] == "failed"
    ]
    if failed:
        raise RuntimeError(
            f"the import into community {guild_id} left out {', '.join(failed)}"
        )


async def publish(guild_id: int, host: User) -> None:
    """Queue a whole-community export of the pitch, run as the demo host, which
    holds its seat."""
    from app.api.deps import establish_guild_access
    from app.services.export.engine import start_export

    async with cohorts.request_sessionmaker(guild_id)() as session:
        await establish_guild_access(session, host, guild_id, on_behalf=True)
        await start_export(
            session,
            user=host,
            guild_id=guild_id,
            source="community",
            format="zip",
            params={"mode": "backup"},
            allow_job=True,
        )
        await session.commit()


def _published(column: Any) -> SelectOfScalar[Any]:
    """A query for ``column`` of the pitch's newest finished community backup,
    the export a copy imports."""
    return (
        select(column)
        .where(
            DataJob.direction == DataJobDirection.export,
            DataJob.source == "community",
            DataJob.status == DataJobStatus.done,
            col(DataJob.file_ref).is_not(None),
            func.coalesce(DataJob.params.op("->>")("mode"), "backup") == "backup",
        )
        .order_by(DataJob.created_at.desc())
        .limit(1)
    )


async def newest_export(guild_id: int) -> tuple[str, datetime] | None:
    """Where the pitch's newest finished community backup is stored, and when
    it was taken, or ``None`` when it has none."""
    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, SystemGuild(guild_id))
        newest = (await session.exec(_published(DataJob))).first()
    return None if newest is None else (cast(str, newest.file_ref), newest.created_at)


async def published_export_id(session: AsyncSession, guild_id: int) -> int | None:
    """The id of the export copies of the community ``guild_id`` import, or
    ``None`` when it is not a pitch or has none. ``session`` is routed into
    the community."""
    async with cohorts.system_session(None) as platform:
        await set_rls_context(platform, Unattributed())
        if not await is_pitch(platform, guild_id):
            return None
    return (await session.exec(_published(DataJob.id))).first()


async def is_pitch(session: AsyncSession, guild_id: int) -> bool:
    """Whether the community ``guild_id`` is a pitch: made by the demo host,
    and neither a pool community nor a copy. ``session`` is a platform system
    session."""
    host = await accounts.by_handle(session, accounts.HOST_HANDLE)
    guild = await session.get(Guild, guild_id)
    return (
        host is not None
        and guild is not None
        and guild.created_by == host.id
        and await session.get(DemoSandbox, guild_id) is None
    )


async def find_pitches(
    session: AsyncSession, names: Sequence[str]
) -> list[tuple[int, str, datetime]]:
    """The pitches named exactly one of ``names``, as ``(id, name,
    created_at)``, oldest first. ``session`` is a platform system session."""
    host = await accounts.by_handle(session, accounts.HOST_HANDLE)
    if host is None:
        return []
    rows = await session.exec(
        select(Guild.id, Guild.name, Guild.created_at)
        .where(
            Guild.created_by == host.id,
            Guild.name.in_(list(names)),
            Guild.status != CommunityStatus.deleted.value,
            ~exists().where(DemoSandbox.guild_id == Guild.id),
        )
        .order_by(Guild.created_at, Guild.id)
    )
    return [(cast(int, id_), name, created_at) for id_, name, created_at in rows]


async def make_link(
    session: AsyncSession,
    *,
    pitch_id: int,
    role: CommunityRole = CommunityRole.admin,
    lifetime: timedelta = LINK_LIFETIME,
    max_redemptions: int | None = None,
    plan: str | None = None,
) -> tuple[GuildInvite, str]:
    """A new guest invite into the pitch ``pitch_id`` for ``lifetime``, opened
    at most ``max_redemptions`` times, and its code, which is the link's token.
    Each opening is a copy of the pitch with the visitor in it as a ``role``
    guest for :data:`COPY_DAYS`, which billing is asked to put on the tier
    ``plan`` names, or on the pitch's plan without one. Staged; the caller
    commits."""
    if role not in LINK_ROLES:
        raise ValueError(f"a link gives member, admin or superadmin, not {role}")
    if not await is_pitch(session, pitch_id):
        raise ValueError(f"community {pitch_id} is not a pitch")
    link, token = await guilds_service.create_guild_invite(
        session,
        guild_id=pitch_id,
        created_by=None,
        expires_at=datetime.now(UTC) + lifetime,
        max_uses=max_redemptions,
        guest_days=COPY_DAYS,
        guest_role=role,
    )
    link.plan_tier = plan
    session.add(link)
    return link, token


async def revoke_link(session: AsyncSession, invite_id: int) -> bool:
    """End the link now, keeping it for the daily cleanup. ``False`` when
    there is no such link. Staged."""
    invite = await session.get(GuildInvite, invite_id)
    if invite is None or not await is_pitch(session, invite.guild_id):
        return False
    now = datetime.now(UTC)
    invite.expires_at = min(invite.expires_at or now, now)
    session.add(invite)
    return True
