"""The database decides sharing for the search index.

Every other gate on ``search_entries`` is a policy; sharing used to be applied
only by the query that read the table. These assert the policy answers it now —
each test reads the table with a plain SELECT, carrying no clause of its own, so
what comes back is what the database allowed.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.db.initiative_rls import _named_tool_gate, named_tool_path
from app.models.platform.guild import AdminSurface, CommunityRole
from app.models.platform.user import User, UserRole
from app.models.tenant.custom_role import CustomRole, CustomRoleMember
from app.models.tenant.initiative import InitiativeRoleModel
from app.models.tenant.plugin_member_consent import ConsentAccess, PluginMemberConsent
from app.models.tenant.search_entry import SearchEntry
from app.services.platform import app_settings as app_settings_service
from app.services.platform import rules
from app.testing import (
    Actor,
    create_access_grant,
    create_contact,
    create_file,
    create_guest,
    create_resource_grant,
    create_tag,
    create_task,
    create_user,
    install_tool_plugin,
    route_as,
    route_session_to_guild,
    route_system,
    strip_non_owner_grants,
)
from app.testing.plugin_clients import ALL_SCOPES, CLIENT, install_plugin
from app.testing.routing import route_as_install
from app.testing.tool_plugins import add_counter

#: The ``acting_user`` fixture: called with role keywords, yields an actor.
ActingUser = Callable[..., Awaitable[Actor]]


async def _unfiltered(reading_as, guild_id: int, actor) -> list[str]:
    """Titles the database hands back for a bare SELECT — no query-side gate,
    and on the request login, which is the one the policies bind."""
    session = await reading_as(actor.user.id, guild_id)
    rows = await session.exec(
        select(SearchEntry.title).where(SearchEntry.entity_type == "task")
    )
    return sorted(rows)


async def test_the_owner_and_a_guild_admin_are_admitted(
    session: AsyncSession, acting_user: ActingUser, reading_as
) -> None:
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    b = await acting_user(
        guild_role=CommunityRole.admin,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await create_task(session, a.project, title="restricted vendor renewal")

    for actor in (a, b):
        assert await _unfiltered(reading_as, a.guild.id, actor) == [
            "restricted vendor renewal"
        ]


async def test_full_access_is_carried_into_the_database(
    session: AsyncSession, acting_user: ActingUser, reading_as
) -> None:
    """The override is computed in Python per request; the policy reads it from
    a session setting. If that plumbing breaks, a full-access member silently
    loses rows they can reach everywhere else."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await create_task(session, a.project, title="restricted vendor renewal")

    # In the initiative, so the membership gate admits the row, but holding no
    # grant on its project: refused.
    assert await _unfiltered(reading_as, a.guild.id, b) == []

    # With it: admitted, without any grant being issued. The override is a
    # property of the role, so it is the role that gets it and the standing
    # that reads it back.
    member_role = (
        await session.exec(
            select(InitiativeRoleModel).where(
                InitiativeRoleModel.initiative_id == a.initiative.id,
                InitiativeRoleModel.name == "member",
            )
        )
    ).one()
    member_role.override_share_restrictions = True
    session.add(member_role)
    await session.commit()

    reader = await reading_as(b.user.id, a.guild.id)
    rows = await reader.exec(
        select(SearchEntry.title).where(SearchEntry.entity_type == "task")
    )
    assert sorted(rows) == ["restricted vendor renewal"]


async def test_guild_vocabulary_answers_to_no_sharing(
    session: AsyncSession, acting_user: ActingUser, reading_as
) -> None:
    """A tag carries no sharing identity, so the sharing gate has nothing to
    decide and must not filter it out; an initiative's tag is found by those
    who reach the initiative alone."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    b = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    await create_tag(session, a.guild, name="urgent")
    await create_tag(session, a.guild, name="internal", initiative=a.initiative)

    reader = await reading_as(b.user.id, a.guild.id)
    rows = await reader.exec(
        select(SearchEntry.title).where(SearchEntry.entity_type == "tag")
    )
    assert sorted(rows) == ["urgent"]


@pytest.mark.fresh_guild_schema
async def test_the_shares_read_once_admit_what_the_call_admits(
    client, session: AsyncSession, acting_user: ActingUser, role_session
) -> None:
    """The index's read policy reads the reader's shares once, where the
    content's own policies ask ``resource_access`` of each row. Every standing
    reads the same entries under either, on things shared in every way."""
    installed = await install_plugin(
        session, acting_user, role_session, granted=sorted(ALL_SCOPES)
    )
    seat, guild, initiative = installed.seat, installed.guild, installed.placed
    guild_id, plugin_id = guild.id, installed.plugin.id
    await app_settings_service.ensure_settings_row(session)
    await rules.put(session, "guests_enabled", True)

    async def joins(role: str | None = None) -> int | None:
        placed = {"initiative": initiative, "initiative_role": role} if role else {}
        actor = await acting_user(
            guild_role=CommunityRole.member, guild=guild, **placed
        )
        return actor.user.id

    guest = await create_guest(session, guild)
    readers = {
        "seat": seat.user.id,
        "member": await joins("member"),
        "other_member": await joins("member"),
        "full_access": await joins("moderator"),
        "outsider": await joins(),
        "custom_role": await joins(),
        "guest": guest.id,
    }
    for level in ("read", "read_write"):
        support = await create_user(session, role=UserRole.support)
        await create_access_grant(
            session, user=support, guild=guild, access_level=level
        )
        readers[f"pam_{level}"] = support.id

    await route_session_to_guild(session, guild_id)
    role = CustomRole(
        name="Contacts",
        base_rung=CommunityRole.member.value,
        surfaces=[AdminSurface.community_contacts.value],
    )
    session.add(role)
    await session.flush()
    session.add(CustomRoleMember(user_id=readers["custom_role"], role_id=role.id))
    session.add(
        PluginMemberConsent(
            install_id=plugin_id,
            user_id=readers["member"],
            purpose="node-1",
            label="Search as you",
            requested_access=ConsentAccess.read_write.value,
            granted_access=ConsentAccess.read_write.value,
            granted_at=datetime.now(UTC),
        )
    )
    member_role = (
        await session.exec(
            select(InitiativeRoleModel.id).where(
                InitiativeRoleModel.initiative_id == initiative.id,
                InitiativeRoleModel.name == "member",
            )
        )
    ).one()
    await session.commit()

    member = await session.get_one(User, readers["member"])
    shares = {
        "private": None,
        "one person": {"user": member},
        "a guest": {"user": guest},
        "a role": {"role_id": member_role},
        "everyone": {"all_initiative_members": True},
        "a plug-in": {"plugin_install_id": plugin_id},
    }
    for name, share in shares.items():
        file = await create_file(session, initiative, seat.user, name=name)
        if share is not None:
            await create_resource_grant(session, file, **share)
    # Shared, in an initiative none of them is in.
    elsewhere = await create_file(
        session, installed.unplaced, seat.user, name="elsewhere"
    )
    await create_resource_grant(session, elsewhere, all_initiative_members=True)
    for name in ("shared", "unshared"):
        contact = await create_contact(
            session, initiative, seat.user, name=name, initiative_id=None
        )
        if name == "unshared":
            await strip_non_owner_grants(session, contact, seat.user.id)
    await create_tag(session, guild, name="urgent")
    await install_tool_plugin(client, session, seat)
    tools, _, _ = await add_counter(session, guild_id, initiative.id)

    async def seen() -> dict[str, list[tuple[str, str]]]:
        found = {}
        for name in (*readers, "plugin", "placed_plugin", "member_token", "system"):
            s = await role_session("app_admin" if name == "system" else "app_user")
            if name == "system":
                await route_system(s, guild_id=guild_id)
            elif name in readers:
                await route_as(s, user_id=readers[name], guild_id=guild_id)
            else:
                member_token = name == "member_token"
                await route_as_install(
                    s,
                    guild_id=guild_id,
                    install_id=plugin_id,
                    client_id=CLIENT,
                    scopes=sorted(ALL_SCOPES),
                    initiative_id=initiative.id if name == "placed_plugin" else None,
                    user_id=readers["member"] if member_token else None,
                    purpose="node-1" if member_token else None,
                )
            rows = await s.exec(select(SearchEntry.entity_type, SearchEntry.title))
            found[name] = sorted(tuple(row) for row in rows.all())
            await s.rollback()
        return found

    once = await seen()

    t = "search_entries"
    path = named_tool_path(tools, entity=("entity_type", "entity_id"))
    asked = f"{path.predicate(t, False)} AND {_named_tool_gate(t, False, tools)}"
    await route_session_to_guild(session, guild_id)
    await (await session.connection()).exec_driver_sql(
        f"ALTER POLICY initiative_member_select ON {t} USING ({asked})"
    )
    await session.commit()
    assert once == await seen()

    def reads(kind: str, name: str) -> set[str]:
        return {title for row_kind, title in once[name] if row_kind == kind}

    assert reads("file", "member") == {"one person", "a role", "everyone"}
    assert reads("file", "member_token") == {"one person", "a role", "everyone"}
    assert reads("file", "other_member") == {"a role", "everyone"}
    assert reads("file", "guest") == {"a guest"}
    assert reads("file", "outsider") == set()
    assert "a plug-in" in reads("file", "plugin")
    for name in ("seat", "full_access", "pam_read", "pam_read_write", "system"):
        assert set(shares) <= reads("file", name), name
    assert reads("contact", "custom_role") == {"shared", "unshared"}
    assert reads("contact", "outsider") == {"shared"}
