"""Bans and timeouts, through the members routes.

A ban removes somebody and refuses them at every way back in
(``ensure_membership``) until it is lifted. A timeout holds a member's content
read-only, the way a ``read_only`` community holds everybody's: routed into
``guild_<id>_ro``, so Postgres refuses the write.
"""

from datetime import UTC, datetime, timedelta

import pytest
from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel import select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import establish_guild_access
from app.core.messages import GuildMessages
from app.core.tools import Tool
from app.db.request_context import Unattributed
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityRole
from app.models.platform.member_moderation import MemberModeration, ModerationKind
from app.services.platform import guilds as guilds_service
from app.services.platform import member_moderation as moderation_service
from app.services.tenant import task_statuses as task_statuses_service
from app.testing import refusal_body


def _entry(client_json, guild):
    return next((g for g in client_json if g["id"] == guild.id), None)


async def _invite_code(client: AsyncClient, admin) -> str:
    response = await client.post(
        f"/api/v1/communities/{admin.guild.id}/invites",
        headers=admin.headers,
        json={},
    )
    assert response.status_code == 201, response.text
    return response.json()["code"]


async def test_a_banned_member_stays_out_until_the_ban_is_lifted(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Somebody who may not remove an admin may not ban one either. A ban is
    a refusal a sign-in steps around: sign-in rules and auto-join skip a
    community that refuses somebody, so it keeps them out without failing
    their sign-in. A timeout set in the same moment leaves the ban in place."""
    admin = await acting_user(guild_role=CommunityRole.admin)
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)

    response = await client.delete(
        member.g(f"/users/{admin.user.id}?ban=true"), headers=member.headers
    )
    assert response.status_code == 403
    bans = await client.get(member.g("/users/bans"), headers=member.headers)
    assert bans.status_code == 403

    response = await client.delete(
        admin.g(f"/users/{member.user.id}?ban=true"), headers=admin.headers
    )
    assert response.status_code == 204, response.text
    mine = (await client.get("/api/v1/communities", headers=member.headers)).json()[
        "items"
    ]
    assert _entry(mine, admin.guild) is None

    bans = (await client.get(admin.g("/users/bans"), headers=admin.headers)).json()[
        "items"
    ]
    assert [ban["user"]["id"] for ban in bans] == [member.user.id]

    await set_rls_context(session, Unattributed())
    with pytest.raises(guilds_service.ADMISSION_REFUSALS) as refused:
        await guilds_service.ensure_membership(
            session, guild_id=admin.guild.id, user_id=member.user.id, via="sso"
        )
    assert refused.value.code == GuildMessages.BANNED_FROM_COMMUNITY

    await moderation_service.time_out(
        session,
        guild_id=admin.guild.id,
        user_id=member.user.id,
        ends_at=datetime.now(UTC) + timedelta(hours=1),
        actor_user_id=admin.user.id,
    )
    await session.commit()
    row = (
        await session.exec(
            select(MemberModeration).where(MemberModeration.user_id == member.user.id)
        )
    ).one()
    assert row.kind == ModerationKind.ban
    assert row.ends_at is None

    refused = await client.post(
        "/api/v1/communities/invite/accept",
        headers=member.headers,
        json={"code": await _invite_code(client, admin)},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == GuildMessages.BANNED_FROM_COMMUNITY

    lifted = await client.delete(
        admin.g(f"/users/bans/{member.user.id}"), headers=admin.headers
    )
    assert lifted.status_code == 204, lifted.text
    accepted = await client.post(
        "/api/v1/communities/invite/accept",
        headers=member.headers,
        json={"code": await _invite_code(client, admin)},
    )
    assert accepted.status_code == 200, accepted.text


async def test_a_timed_out_member_reads_and_writes_nothing_until_it_ends(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A timeout names its offset, ends later than now, and is never for an
    administrator. The database holds a timed-out member read-only: the seam
    routes them into the SELECT-only role, as for a frozen community, and the
    standing reports the hold the gates read. A timeout ends by itself and
    outlives leaving; administrators are never timed out, so promoting a
    timed-out member lets them write again."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
        project=True,
    )
    leaver = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    promoted = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    other_admin = await acting_user(guild_role=CommunityRole.admin, guild=admin.guild)
    await task_statuses_service.ensure_default_statuses(
        session, member.project.id, locale="en"
    )
    status = await task_statuses_service.get_default_status(session, member.project.id)
    await session.commit()
    payload = {
        "title": "while timed out",
        "project_id": member.project.id,
        "task_status_id": status.id,
    }
    ends_at = datetime.now(UTC) + timedelta(hours=1)
    ends = ends_at.isoformat()
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()

    for target, until, want, code in (
        (member, "2099-01-01T12:00:00", 422, None),
        (other_admin, ends, 403, GuildMessages.TIMEOUT_NOT_FOR_ADMINS),
        (member, past, 400, GuildMessages.TIMEOUT_MUST_END_LATER),
        (member, ends, 204, None),
        (leaver, ends, 204, None),
        (promoted, ends, 204, None),
    ):
        response = await client.put(
            admin.g(f"/users/{target.user.id}/timeout"),
            headers=admin.headers,
            json={"ends_at": until},
        )
        assert response.status_code == want, (until, response.text)
        if code is not None:
            assert response.json()["code"] == code

    entry = _entry(
        (await client.get("/api/v1/communities", headers=member.headers)).json()[
            "items"
        ],
        admin.guild,
    )
    assert entry["content_read_only"] is True
    assert datetime.fromisoformat(entry["timed_out_until"]) == ends_at

    reads = await client.get(member.g("/initiatives"), headers=member.headers)
    assert reads.status_code == 200
    writes = await client.post(member.g("/tasks"), headers=member.headers, json=payload)
    assert writes.status_code == 403, writes.text
    assert writes.json() == refusal_body(Tool.project.write_required())

    roster = (await client.get(admin.g("/users"), headers=admin.headers)).json()
    timed_out = {row["id"]: row["timed_out_until"] for row in roster["items"]}
    assert timed_out[member.user.id] is not None
    assert timed_out[admin.user.id] is None

    context = await establish_guild_access(session, member.user, admin.guild.id)
    assert context.content_read_only is True
    assert context.content_hold is True
    role = (await session.exec(text("SELECT current_user"))).one()[0]
    assert role.endswith("_ro")
    await set_rls_context(session, Unattributed())

    lifted = await client.delete(
        admin.g(f"/users/{member.user.id}/timeout"), headers=admin.headers
    )
    assert lifted.status_code == 204, lifted.text
    writes = await client.post(member.g("/tasks"), headers=member.headers, json=payload)
    assert writes.status_code == 201, writes.text

    left = await client.delete(
        f"/api/v1/communities/{admin.guild.id}/leave", headers=leaver.headers
    )
    assert left.status_code == 204, left.text
    accepted = await client.post(
        "/api/v1/communities/invite/accept",
        headers=leaver.headers,
        json={"code": await _invite_code(client, admin)},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["content_read_only"] is True

    await set_rls_context(session, Unattributed())
    await session.exec(
        update(MemberModeration)
        .where(MemberModeration.user_id == leaver.user.id)
        .values(ends_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await session.commit()
    entry = _entry(
        (await client.get("/api/v1/communities", headers=leaver.headers)).json()[
            "items"
        ],
        admin.guild,
    )
    assert entry["content_read_only"] is False
    assert entry["timed_out_until"] is None

    response = await client.patch(
        f"/api/v1/communities/{admin.guild.id}/members/{promoted.user.id}",
        headers=admin.headers,
        json={"role": "admin"},
    )
    assert response.status_code == 204, response.text

    context = await establish_guild_access(session, promoted.user, admin.guild.id)
    assert context.content_read_only is False
    assert context.content_hold is False
