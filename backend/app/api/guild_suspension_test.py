"""Access-matrix tests for guild lifecycle status (suspension).

The matrix under test:

- ``read_only``: members keep content READS but writes are denied at the
  Postgres role level (routed into ``guild_<id>_ro``); initiative isolation
  still holds.
- ``suspended``: the guild is in time out. Members AND admins lose every
  surface — content, settings, the seat's routes, leaving — with a generic 403
  (the status is never disclosed to a member). The guild vanishes from
  members' guild lists; admins keep a closed entry that carries the status.
- PAM/break-glass grants override the status entirely: a grantee behaves
  byte-identically against a suspended guild and an active one.
- Joins (invite redemption) are refused for any non-active guild, reported as
  an ordinary expired invite.
"""

from datetime import UTC, datetime

import pytest
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import GuildMessages
from app.core.tools import Tool
from app.db.request_context import Unattributed
from app.models.platform.app_setting import AppSetting
from app.models.platform.guild import CommunityRole, CommunityStatus, Guild
from app.models.platform.user import UserRole
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.services.platform import guilds as guild_service
from app.services.tenant import task_statuses as task_statuses_service
from app.testing import (
    community_plan,
    create_access_grant,
    create_guild,
    create_initiative,
    create_resource_grant,
    create_task,
    create_user,
    get_auth_headers,
    refusal_body,
    route_as,
)


async def _set_status(session: AsyncSession, guild: Guild, status: CommunityStatus):
    """Flip a guild's lifecycle status the way the (future) operator endpoint
    will: status + timestamp on the shared row."""
    guild.status = status.value
    guild.status_changed_at = datetime.now(UTC)
    session.add(guild)
    await session.commit()


# ---------------------------------------------------------------------------
# suspended and on hold: members and admins lose every surface
# ---------------------------------------------------------------------------


async def test_a_suspended_guild_is_closed_to_everyone_in_it(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A member's content requests fail closed with the same generic code a
    non-member gets — the lifecycle status is never disclosed. An
    administrator is refused like any member, on content, the settings surface
    and the seat's routes alike, and cannot leave: the membership is kept as it
    was until the suspension lifts.

    The guild list drops a suspended guild for members but keeps it for guild
    admins, carrying the status so the app shows it closed. /me/* visits each
    member guild's schema directly (no ``/c/`` choke point), so it applies the
    same rule itself: the guild's content vanishes from the aggregates, for
    admins too. The WS/keepalive entry point shares the resolver, so the
    socket path is refused identically (GuildAccessError → 1008)."""
    from app.api.deps import GuildAccessError, establish_guild_access

    seat = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    guild = seat.guild
    admin = await acting_user(
        guild_role=CommunityRole.admin, guild=guild, initiative=seat.initiative
    )
    member = await acting_user(
        guild_role=CommunityRole.member, guild=guild, initiative=seat.initiative
    )
    await create_resource_grant(session, seat.project, user=member.user)
    for actor in (admin, member):
        await create_task(session, seat.project, title="mine", assignees=[actor.user])

    resp = await client.get(member.g("/initiatives"), headers=member.headers)
    assert resp.status_code == 200
    for actor in (admin, member):
        resp = await client.get("/api/v1/me/tasks", headers=actor.headers)
        assert resp.status_code == 200
        assert any(t["title"] == "mine" for t in resp.json()["items"])

    await _set_status(session, guild, CommunityStatus.suspended)

    resp = await client.get(member.g("/initiatives"), headers=member.headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == GuildMessages.COMMUNITY_ACCESS_DENIED
    resp = await client.get("/api/v1/communities", headers=member.headers)
    assert resp.status_code == 200
    assert guild.id not in [g["id"] for g in resp.json()["items"]]

    for actor in (admin, seat):
        refusals = [
            await client.get(actor.g("/initiatives"), headers=actor.headers),
            await client.patch(
                f"/api/v1/communities/{guild.id}",
                headers=actor.headers,
                json={"name": "Still Ours"},
            ),
            await client.get(
                f"/api/v1/communities/{guild.id}/auth/connections",
                headers=actor.headers,
            ),
            await client.get(
                f"/api/v1/communities/{guild.id}/billing/payment-issue",
                headers=actor.headers,
            ),
            await client.post(
                f"/api/v1/communities/{guild.id}/billing/handoff",
                headers=actor.headers,
            ),
            await client.delete(
                f"/api/v1/communities/{guild.id}/leave", headers=actor.headers
            ),
        ]
        for resp in refusals:
            assert resp.status_code == 403, (resp.request.url, resp.text)
            assert resp.json()["code"] == GuildMessages.COMMUNITY_ACCESS_DENIED

        resp = await client.get("/api/v1/communities", headers=actor.headers)
        assert resp.status_code == 200
        listed = [g for g in resp.json()["items"] if g["id"] == guild.id]
        assert listed, "membership is kept, and the admin still sees the guild"
        assert listed[0]["status"] == "suspended", "admin sees the lifecycle status"
    await session.refresh(guild)
    assert guild.name != "Still Ours"

    for actor in (admin, member):
        resp = await client.get("/api/v1/me/tasks", headers=actor.headers)
        assert resp.status_code == 200
        assert resp.json()["items"] == []

    with pytest.raises(GuildAccessError):
        await establish_guild_access(session, member.user, guild.id)


async def test_a_guild_on_hold_is_gone_for_everyone_in_it(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    monkeypatch,
    handoff_signing_key,
):
    """On hold refuses every surface and leaves every list, admins' included.
    The billing handoff is the one way back in, and only for the seat: paying
    is what lifts the hold, and paying is the seat's errand."""
    from app.core.config import settings as app_settings

    monkeypatch.setattr(app_settings, "BILLING_URL", "https://billing.example.com")
    seat = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
    guild = seat.guild
    admin = await acting_user(guild_role=CommunityRole.admin, guild=guild)
    member = await acting_user(guild_role=CommunityRole.member, guild=guild)
    await _set_status(session, guild, CommunityStatus.on_hold)

    for actor in (member, admin, seat):
        for resp in (
            await client.get(seat.g("/initiatives"), headers=actor.headers),
            await client.get(
                f"/api/v1/communities/{guild.id}/auth/connections",
                headers=actor.headers,
            ),
            await client.get(
                f"/api/v1/communities/{guild.id}/billing/summary",
                headers=actor.headers,
            ),
            await client.delete(
                f"/api/v1/communities/{guild.id}/leave", headers=actor.headers
            ),
        ):
            assert resp.status_code == 403, (resp.request.url, resp.text)
            assert resp.json()["code"] == GuildMessages.COMMUNITY_ACCESS_DENIED

        handoff = await client.post(
            f"/api/v1/communities/{guild.id}/billing/handoff", headers=actor.headers
        )
        if actor is seat:
            assert handoff.status_code == 200, handoff.text
            assert handoff.json()["handoff_token"]
        else:
            assert handoff.status_code == 403, handoff.text
            assert handoff.json()["code"] == GuildMessages.COMMUNITY_ACCESS_DENIED

        listed = (
            await client.get("/api/v1/communities", headers=actor.headers)
        ).json()["items"]
        assert guild.id not in [g["id"] for g in listed]


async def test_suspended_guild_names_who_to_contact_for_admins(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The closed entry carries the moderation contact, falling back to the
    general one; a read-only guild's entry carries none."""
    admin = await acting_user(guild_role=CommunityRole.admin)
    other_guild = await create_guild(session, creator=admin.user)
    await _set_status(session, admin.guild, CommunityStatus.suspended)
    await _set_status(session, other_guild, CommunityStatus.read_only)

    settings_row = await session.get(AppSetting, 1) or AppSetting(id=1)
    settings_row.intake_general_contact = "ops@example.com"
    session.add(settings_row)
    await session.commit()

    def entry(body, guild):
        return next(g for g in body if g["id"] == guild.id)

    body = (await client.get("/api/v1/communities", headers=admin.headers)).json()[
        "items"
    ]
    assert entry(body, admin.guild)["contact_email"] == "ops@example.com"
    assert entry(body, other_guild)["contact_email"] is None

    settings_row = await session.get(AppSetting, 1) or AppSetting(id=1)
    settings_row.intake_contacts = {"moderation": "trust@example.com"}
    session.add(settings_row)
    await session.commit()
    body = (await client.get("/api/v1/communities", headers=admin.headers)).json()[
        "items"
    ]
    assert entry(body, admin.guild)["contact_email"] == "trust@example.com"


# ---------------------------------------------------------------------------
# read_only: reads survive, writes die in Postgres
# ---------------------------------------------------------------------------


async def test_a_read_only_guild_reads_but_refuses_every_content_write(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Under ``read_only`` a member still reads content (initiative RLS legs
    intact, so a member sees only their own initiatives) but writes are
    refused, guild admins exactly like members: the request is routed into
    ``guild_<id>_ro`` whatever the membership role. The refusal is the ordinary
    write-denied code, not a status-specific one.

    The flags follow: every change a row reports under ``can`` is off (the
    same checks the routes run), exporting stays, writable-project filters dry
    up, and an initiative's ``can.create`` is empty so tool pages hide their
    create buttons, while what may be viewed is untouched. Members never see
    the status, but they get the ``content_read_only`` effect flag; the admin
    reads the status. Settings stay writable for guild admins, the /me
    aggregates keep the content through the SELECT-only role, and the
    WS/keepalive entry point resolves ``content_read_only`` — the
    collaboration socket derives its ``can_write`` from it, so a frozen guild
    can't be edited over Yjs."""
    from app.api.deps import establish_guild_access
    from app.db.session import set_rls_context

    admin = await acting_user(
        guild_role=CommunityRole.admin, initiative=True, project=True
    )
    guild = admin.guild
    member = await acting_user(
        guild_role=CommunityRole.member, guild=guild, initiative=admin.initiative
    )
    other = await acting_user(
        guild_role=CommunityRole.member, guild=guild, initiative=True
    )
    await create_resource_grant(
        session, admin.project, user=member.user, level=ResourceAccessLevel.write
    )
    await task_statuses_service.ensure_default_statuses(
        session, admin.project.id, locale="en"
    )
    status = await task_statuses_service.get_default_status(session, admin.project.id)
    task = await create_task(
        session, admin.project, title="mine", assignees=[member.user]
    )
    await session.commit()

    async def own_row(actor):
        listed = (
            await client.get("/api/v1/communities", headers=actor.headers)
        ).json()["items"]
        return next(g for g in listed if g["id"] == guild.id)

    initiative_url = admin.g(f"/initiatives/{admin.initiative.id}")
    resp = await client.get(
        admin.g(f"/projects/{admin.project.id}"), headers=admin.headers
    )
    assert resp.json()["can"]["edit"] is True
    for actor in (admin, member):
        resp = await client.get(initiative_url, headers=actor.headers)
        assert resp.status_code == 200, resp.text
        assert {Tool.project, Tool.file} <= set(resp.json()["can"]["create"])
    assert (await own_row(member))["content_read_only"] is False
    ctx = await establish_guild_access(session, admin.user, guild.id)
    assert ctx.content_read_only is False
    # establish_guild_access left the session routed as the guild role, whose
    # column-scoped grant can't write status — reset to the setup baseline.
    await set_rls_context(session, Unattributed())

    await _set_status(session, guild, CommunityStatus.read_only)

    for actor in (admin, member):
        resp = await client.get(admin.g("/initiatives"), headers=actor.headers)
        assert resp.status_code == 200
        ids = [i["id"] for i in resp.json()["items"]]
        assert admin.initiative.id in ids
        if actor is member:
            assert other.initiative.id not in ids

        for resp in (
            await client.post(
                admin.g("/tasks"),
                headers=actor.headers,
                json={
                    "title": "frozen",
                    "project_id": admin.project.id,
                    "task_status_id": status.id,
                },
            ),
            await client.patch(
                admin.g(f"/tasks/{task.id}"),
                headers=actor.headers,
                json={"title": "after"},
            ),
        ):
            assert resp.status_code == 403, resp.text
            assert resp.json() == refusal_body(Tool.project.write_required())

        resp = await client.get(initiative_url, headers=actor.headers)
        assert resp.status_code == 200, resp.text
        can = resp.json()["can"]
        assert can["create"] == [], "no create flag may survive a frozen guild"
        assert {Tool.project, Tool.file} <= set(can["view"])

    resp = await client.get(
        admin.g(f"/projects/{admin.project.id}"), headers=admin.headers
    )
    assert resp.status_code == 200
    can = resp.json()["can"]
    assert (can["edit"], can["delete"], can["share"]) == (False, False, False)
    assert can["export"] is True
    resp = await client.get(admin.g("/projects?writable=true"), headers=admin.headers)
    assert resp.status_code == 200
    assert resp.json()["items"] == []

    resp = await client.patch(
        f"/api/v1/communities/{guild.id}",
        headers=admin.headers,
        json={"description": "billing sorted soon"},
    )
    assert resp.status_code == 200, resp.text

    resp = await client.get("/api/v1/me/tasks", headers=member.headers)
    assert resp.status_code == 200
    assert any(t["title"] == "mine" for t in resp.json()["items"])

    row = await own_row(member)
    assert row["content_read_only"] is True
    assert row["status"] is None, "the status itself stays undisclosed to members"
    assert (await own_row(admin))["status"] == "read_only"

    ctx = await establish_guild_access(session, admin.user, guild.id)
    assert ctx.content_read_only is True


# ---------------------------------------------------------------------------
# PAM / break-glass: the override
# ---------------------------------------------------------------------------


async def test_a_grant_reaches_a_suspended_guild(
    client: AsyncClient, session: AsyncSession
):
    """Suspension never locks an operator out of *reaching* a guild: the
    resolver's grant branch never consults the status. What they may do once
    there is the grant's business, and the same as anybody else's: managing an
    initiative is not something a content grant confers, on a suspended guild
    or an active one. A scoped read grant (support's request→approve flow)
    reads, and a scoped read_write grant held by a NON-bypass user keeps its
    edit-existing power (routed via pam_write, so neither the suspension gate
    nor the read-only role applies)."""
    from app.testing import create_project

    owner = await create_user(session, role=UserRole.owner)
    guild = await create_guild(session, creator=owner)
    initiative = await create_initiative(session, guild, owner, name="Frozen Wing")
    project = await create_project(session, initiative, owner)
    task = await create_task(session, project, title="held task")
    await _set_status(session, guild, CommunityStatus.suspended)

    platform_operator = await create_user(session, role=UserRole.operator)
    headers = get_auth_headers(platform_operator)
    resp = await client.post(
        "/api/v1/access-grants/break-glass",
        json={
            "community_id": guild.id,
            "reason": "billing hold review",
            "access_level": "read_write",
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text

    resp = await client.get(f"/api/v1/c/{guild.id}/initiatives", headers=headers)
    assert resp.status_code == 200, resp.text
    assert any(i["name"] == "Frozen Wing" for i in resp.json()["items"])
    # And gets no further than any other grantee would.
    resp = await client.patch(
        f"/api/v1/c/{guild.id}/initiatives/{initiative.id}",
        headers=headers,
        json={"description": "reviewed under a grant"},
    )
    assert resp.status_code == 403, resp.text
    # The settings grant beside it reaches the community's configuration,
    # which its own administrators no longer do.
    resp = await client.get(
        f"/api/v1/communities/{guild.id}/auth-settings", headers=headers
    )
    assert resp.status_code == 200, resp.text

    reader = await create_user(session, role=UserRole.support)
    await create_access_grant(session, user=reader, guild=guild)
    resp = await client.get(
        f"/api/v1/c/{guild.id}/initiatives", headers=get_auth_headers(reader)
    )
    assert resp.status_code == 200, resp.text
    assert any(i["name"] == "Frozen Wing" for i in resp.json()["items"])

    editor = await create_user(session, role=UserRole.support)
    await create_access_grant(
        session, user=editor, guild=guild, access_level="read_write"
    )
    resp = await client.patch(
        f"/api/v1/c/{guild.id}/tasks/{task.id}",
        headers=get_auth_headers(editor),
        json={"title": "edited under grant"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["title"] == "edited under grant"


# ---------------------------------------------------------------------------
# joins are frozen
# ---------------------------------------------------------------------------


async def _invite_for(session: AsyncSession, guild: Guild) -> str:
    _, code = await guild_service.create_guild_invite(
        session, guild_id=guild.id, created_by=guild.created_by, max_uses=5
    )
    await session.commit()
    return code


async def test_invite_redemption_refused_on_non_active_guild(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Joining a non-active guild is refused, reported as a plain expired
    invite (never the guild's lifecycle status), and the describe endpoint
    reports it like any expired code."""
    admin = await acting_user(guild_role=CommunityRole.admin)
    code = await _invite_for(session, admin.guild)
    joiner = await acting_user()

    for status in (CommunityStatus.read_only, CommunityStatus.suspended):
        await _set_status(session, admin.guild, status)
        resp = await client.post(
            "/api/v1/communities/invite/accept",
            headers=joiner.headers,
            json={"code": code},
        )
        assert resp.status_code == 400, status
        assert resp.json()["code"] == GuildMessages.INVITE_EXPIRED_OR_USED, status

        resp = await client.get(
            f"/api/v1/communities/invite/{code}", headers=joiner.headers
        )
        assert resp.status_code == 200, status
        body = resp.json()
        assert body["is_valid"] is False, status
        assert body["reason"] == GuildMessages.INVITE_EXPIRED, status


# ---------------------------------------------------------------------------
# enforcement columns: operator/billing only, database-enforced
# ---------------------------------------------------------------------------


async def test_a_guild_admin_cannot_touch_the_enforcement_fields(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """The guild-facing PATCH no longer carries cap/status fields — a payload
    that carries them is ignored (unknown fields), never applied.

    Grants, not app code, are the boundary: the assumed ``guild_<id>`` role
    can rename its guild, but a direct UPDATE of the lifecycle ``status`` pair
    (column-scoped on ``guilds``, migration 0138) or of the caps and plan label
    (a whole table it holds no write verb on, migration 0179) dies with
    insufficient_privilege."""
    import sqlalchemy.exc
    from sqlalchemy import text as sa_text

    a = await acting_user(guild_role=CommunityRole.admin)

    resp = await client.patch(
        f"/api/v1/communities/{a.guild.id}",
        headers=a.headers,
        json={
            "name": "Renamed",
            "max_storage_bytes": 5,
            "max_users": 1,
            "status": "active",
            "tier_name": "Enterprise",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "Renamed"
    assert body["max_storage_bytes"] is None
    assert body["max_users"] is None
    assert body["tier_name"] is None

    await session.refresh(a.guild)
    assert (await community_plan(session, a.guild.id))["max_storage_bytes"] is None
    assert a.guild.status == CommunityStatus.active.value

    s = await role_session("app_user")
    await route_as(s, user_id=a.user.id, guild_id=a.guild.id)

    # Identity columns: allowed.
    await s.exec(
        sa_text("UPDATE public.guilds SET name = 'renamed-by-role' WHERE id = :gid"),
        params={"gid": a.guild.id},
    )
    await s.rollback()

    for table, key, column, value in [
        ("public.guilds", "id", "status", "'suspended'"),
        ("public.guilds", "id", "status_changed_at", "now()"),
        ("public.guild_administration", "guild_id", "tier_name", "'Enterprise'"),
    ]:
        await route_as(s, user_id=a.user.id, guild_id=a.guild.id)
        with pytest.raises(sqlalchemy.exc.ProgrammingError, match="permission denied"):
            await s.exec(
                sa_text(f"UPDATE {table} SET {column} = {value} WHERE {key} = :gid"),
                params={"gid": a.guild.id},
            )
        await s.rollback()

    # Nor does it write its plan, which is the deployment's rows of its rules.
    await route_as(s, user_id=a.user.id, guild_id=a.guild.id)
    with pytest.raises(sqlalchemy.exc.ProgrammingError, match="permission denied"):
        await s.exec(
            sa_text(
                "INSERT INTO public.community_rules"
                " (guild_id, key, set_by, amount, updated_at)"
                " VALUES (:gid, 'max_users', 'deployment', 1, now())"
            ),
            params={"gid": a.guild.id},
        )
    await s.rollback()

    # Reading its own caps is allowed — the settings page shows usage against them.
    await route_as(s, user_id=a.user.id, guild_id=a.guild.id)
    readable = (
        await s.exec(
            sa_text(
                "SELECT guild_id FROM public.guild_administration WHERE guild_id = :gid"
            ),
            params={"gid": a.guild.id},
        )
    ).one_or_none()
    assert readable is not None
    await s.rollback()
