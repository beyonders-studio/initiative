"""PAM grants on comment threads, and the per-tool RLS legs of ``comments``.

A live grant lets a grantee read a guild's comment threads (read) and, for a
read_write grant, post to them — without any DAC permission row. A read-only
grant must NOT be able to post.
"""

from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import Tool
from app.models.platform.user import UserRole
from app.testing import (
    create_access_grant,
    create_comment,
    create_file,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_project,
    create_task,
    create_user,
    get_auth_headers,
    guild_url,
    route_as,
    thread_path,
)
from app.testing.factories import TOOL_FACTORIES


async def test_a_grant_reads_threads_and_only_read_write_posts(
    client: AsyncClient, session: AsyncSession
):
    """Both branches of the parent check: a task answers through its project,
    a tool entity answers for itself."""
    owner = await create_user(session)
    grantee = await create_user(session, role=UserRole.support)
    guild = await create_guild(session, creator=owner)
    init = await create_initiative(session, guild, owner)
    subjects = {
        "task": (
            await create_task(session, await create_project(session, init, owner))
        ).id,
        "file": (await create_file(session, init, owner)).id,
    }
    headers = get_auth_headers(grantee)

    def thread(kind: str) -> str:
        return guild_url(guild.id, thread_path(kind, subjects[kind]))

    async def post(kind: str):
        return await client.post(
            guild_url(guild.id, "/comments/"),
            headers=headers,
            json={"subject_type": kind, "subject_id": subjects[kind], "content": "Hi"},
        )

    # No grant: there is no way into the community at all.
    for kind in subjects:
        assert (await client.get(thread(kind), headers=headers)).status_code == 403

    grant = await create_access_grant(session, user=grantee, guild=guild)
    for kind in subjects:
        assert (await client.get(thread(kind), headers=headers)).status_code == 200
        refused = await post(kind)
        assert refused.status_code == 403, (kind, refused.text)

    grant.access_level = "read_write"
    session.add(grant)
    await session.commit()
    for kind in subjects:
        posted = await post(kind)
        assert posted.status_code == 201, (kind, posted.text)


async def test_a_tool_comment_is_scoped_to_its_initiative(session, role_session):
    """Comments carry one RLS leg per parent, rendered from the same
    declaration for every tool. These run under the real ``app_user`` login,
    because the subject is what the policy itself returns."""
    owner = await create_user(session)
    guild = await create_guild(session, creator=owner)
    init = await create_initiative(session, guild, owner)
    entities = {}
    for tool in Tool:
        entity = await TOOL_FACTORIES[tool](session, init, owner)
        comment = await create_comment(session, owner, **{tool.value: entity})
        assert comment.id is not None
        entities[tool] = entity.id

    outsider = await create_user(session)
    await create_guild_membership(session, user=outsider, guild=guild)

    s = await role_session("app_user")
    await route_as(s, user_id=outsider.id, guild_id=guild.id)
    member = await role_session("app_user")
    await route_as(member, user_id=owner.id, guild_id=guild.id)

    offenders = []
    for tool, entity_id in entities.items():
        count_sql = text(
            "SELECT count(*) FROM comments WHERE subject_type = :kind"
            " AND subject_id = :eid"
        ).bindparams(kind=tool.value, eid=entity_id)
        seen = (
            (await s.exec(count_sql)).scalar(),
            (await member.exec(count_sql)).scalar(),
        )
        if seen != (0, 1):
            offenders.append((tool.value, seen))
    assert not offenders, offenders
