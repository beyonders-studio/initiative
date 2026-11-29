"""The trash reaching the audit log.

Every step is written down: what went in, what came back out, and what was
purged. A purge is the one action nothing recovers from, so its record is what
is left of the row afterwards: which kind of thing it was, which id, and who
did it.
"""

from __future__ import annotations

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.models.platform.guild import CommunityRole
from app.testing import create_project, emitted


async def test_the_trash_records_each_step_and_who_took_it(
    client: AsyncClient, session: AsyncSession, acting_user, capfd
):
    """A purge is a guild admin's, and a request that never got past that
    destroyed nothing to write down."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    project = await create_project(session, admin.initiative, admin.user)
    capfd.readouterr()

    trashed = await client.delete(
        admin.g(f"/projects/{project.id}"), headers=admin.headers
    )
    assert trashed.status_code in (200, 204), trashed.text
    restored = await client.post(
        admin.g(f"/trash/project/{project.id}/restore"), headers=admin.headers
    )
    assert restored.status_code == 200, restored.text

    lines = emitted(capfd)
    steps = [
        (line["event_type"], line["actor_user_id"], line["guild_id"], line["target"])
        for line in lines
        if line["category"] == "content"
    ]
    target = {"type": "project", "id": project.id}
    assert steps == [
        ("content.trashed", admin.user.id, admin.guild.id, target),
        ("content.restored", admin.user.id, admin.guild.id, target),
    ]

    await client.delete(admin.g(f"/projects/{project.id}"), headers=admin.headers)
    capfd.readouterr()

    refused = await client.delete(
        member.g(f"/trash/project/{project.id}/purge"), headers=member.headers
    )
    assert refused.status_code == 403
    assert emitted(capfd, AuditEventType.TRASH_PURGED) == []

    purged = await client.delete(
        admin.g(f"/trash/project/{project.id}/purge"), headers=admin.headers
    )
    assert purged.status_code == 204, purged.text

    (row,) = emitted(capfd, AuditEventType.TRASH_PURGED)
    assert row["actor_user_id"] == admin.user.id
    assert row["target_user_id"] is None
    assert row["guild_id"] == admin.guild.id
    assert row["target"] == target
    assert row["detail"] == {"via": "admin"}
