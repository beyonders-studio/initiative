"""The SPA storage-usage read backing the guild usage panel.

Invariants: it returns the guild-scoped SUM(uploads.size_bytes); it is read
on the settings surface by its admin rung — an administrator, or a settings
grant at either rung, which is how support holding the seat sees the Usage tab
(the guild-wide total, like ``status``, is not disclosed to regular members);
and a non-member can't reach another guild's usage at all.
"""

from __future__ import annotations

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.access_grant import AccessGrantPurpose, SettingsLevel
from app.models.platform.guild import CommunityRole
from app.models.platform.user import UserRole
from app.testing import (
    create_access_grant,
    create_upload,
    create_user,
    get_auth_headers,
)


async def test_storage_usage_sums_guild_bytes_for_who_reads_the_usage_tab(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Every file counts, including one the admin cannot read: another
    member's that is not saved anywhere yet."""
    a = await acting_user(guild_role=CommunityRole.admin)
    other = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    path = f"/api/v1/c/{a.guild.id}/storage/usage"
    empty = await client.get(path, headers=a.headers)
    assert empty.json() == {"community_id": a.guild.id, "usage_bytes": 0}

    await create_upload(session, a.guild, a.user, size_bytes=2048)
    await create_upload(session, a.guild, a.user, size_bytes=52)
    await create_upload(session, a.guild, other.user, size_bytes=900)
    total = {"community_id": a.guild.id, "usage_bytes": 3000}

    response = await client.get(path, headers=a.headers)
    assert response.status_code == 200, response.text
    assert response.json() == total

    # A regular member of the same guild is refused: the guild-wide total is an
    # admin-settings figure, not member-visible data.
    response = await client.get(path, headers=other.headers)
    assert response.status_code == 403
    assert response.json()["detail"] == "COMMUNITY_ADMIN_REQUIRED"

    # A user who isn't in the guild can't read its usage: RLS hides the guild.
    outsider = await acting_user(guild_role=CommunityRole.member)
    response = await client.get(path, headers=outsider.headers)
    assert response.status_code in (403, 404)

    # Support lent the seat opens the Usage tab, so the figure on it is theirs
    # to read, with or without a content grant beside the settings one.
    for rung in (SettingsLevel.superadmin, SettingsLevel.admin):
        for with_content_grant in (True, False):
            support = await create_user(session, role=UserRole.support)
            if with_content_grant:
                await create_access_grant(session, user=support, guild=a.guild)
            await create_access_grant(
                session,
                user=support,
                guild=a.guild,
                access_level=rung.value,
                purpose=AccessGrantPurpose.settings.value,
            )
            response = await client.get(path, headers=get_auth_headers(support))
            assert response.status_code == 200, (rung, with_content_grant)
            assert response.json() == total

    # Reaching the community's content is not reaching its settings.
    support = await create_user(session, role=UserRole.support)
    await create_access_grant(
        session, user=support, guild=a.guild, access_level="read_write"
    )
    response = await client.get(path, headers=get_auth_headers(support))
    assert response.status_code == 403, response.text
