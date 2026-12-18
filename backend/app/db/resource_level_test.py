"""The rung a request holds on a row is the database's answer.

``resource_level`` is the sharing gate's sibling: the same legs, answering
which rung of the ladder they reach rather than whether they reach one. The
policies keep asking ``resource_access``; the routes and the ``can`` a row
reports read ``actions``, mapped on every shareable model and answered in the
same SELECT as the row by ``resource_actions``, which reads the rung.
These tests ask all three on the request login, standing by standing, and
hold them to one another; and the comments each standing reads to the ones
``entity_access`` admits.
"""

from __future__ import annotations

from sqlalchemy import delete, func, text
from sqlalchemy.orm import undefer
from sqlmodel import select

from app.db.authorization import (
    FULL_ACCESS,
    GRANT_REACHES_READER,
    RESOURCE_ACCESS,
    RESOURCE_LEVEL,
    STANDING,
    standing_arg,
)
from app.db.initiative_rls import COMMENT_PARENTS
from app.models.platform.guild import CommunityRole
from app.models.platform.user import UserRole
from app.models.tenant.comment import Comment, CommentAudience
from app.models.tenant.initiative import InitiativeRoleModel
from app.models.tenant.project import Project
from app.models.tenant.resource_grant import (
    WRITE_LEVELS,
    ResourceAccessLevel,
    ResourceGrant,
)
from app.services.platform import app_settings as app_settings_service
from app.services.platform import rules
from app.testing import (
    create_access_grant,
    create_calendar,
    create_collection,
    create_comment,
    create_contact,
    create_dashboard,
    create_file,
    create_form,
    create_guest,
    create_post,
    create_project,
    create_resource_grant,
    create_task,
    create_user,
    create_wiki,
    create_wiki_page,
    route_as,
    route_system,
)
from app.testing.schema_harness import route_session_to_guild
from app.testing.tool_plugins import install_tool_plugin

OWNER = ResourceAccessLevel.owner.value
WRITE = ResourceAccessLevel.write.value
READ = ResourceAccessLevel.read.value


def test_the_two_bodies_share_every_leg():
    assert FULL_ACCESS in RESOURCE_LEVEL
    assert FULL_ACCESS in RESOURCE_ACCESS
    assert GRANT_REACHES_READER in RESOURCE_LEVEL
    assert GRANT_REACHES_READER in RESOURCE_ACCESS


# --- the standings, and what each grant shape gives them ----------------------

STANDINGS = ("member", "admin", "full_access", "pam_read", "pam_write", "system")
GRANTS = ("none", "user_read", "user_write", "user_owner", "role_write", "everyone")

#: The rung each standing holds under each grant shape. A grant naming the
#: reader applies to anybody it names; a role grant or an everyone grant
#: applies through a membership, which a grantee does not hold.
EXPECTED: dict[str, dict[str, str | None]] = {
    "member": {
        "none": None,
        "user_read": READ,
        "user_write": WRITE,
        "user_owner": OWNER,
        "role_write": WRITE,
        "everyone": READ,
    },
    "admin": dict.fromkeys(GRANTS, OWNER),
    "full_access": dict.fromkeys(GRANTS, OWNER),
    "pam_read": {
        "none": READ,
        "user_read": READ,
        "user_write": WRITE,
        "user_owner": OWNER,
        "role_write": READ,
        "everyone": READ,
    },
    "pam_write": {
        "none": WRITE,
        "user_read": WRITE,
        "user_write": WRITE,
        "user_owner": OWNER,
        "role_write": WRITE,
        "everyone": WRITE,
    },
    "system": dict.fromkeys(GRANTS, OWNER),
}


async def _subject(session, acting_user, a, standing):
    """The account the standing belongs to, with what gives it that standing."""
    if standing == "member":
        b = await acting_user(
            guild_role=CommunityRole.member,
            guild=a.guild,
            initiative=a.initiative,
            initiative_role="member",
        )
        return b.user
    if standing == "full_access":
        b = await acting_user(
            guild_role=CommunityRole.member,
            guild=a.guild,
            initiative=a.initiative,
            initiative_role="moderator",
        )
        return b.user
    if standing == "admin":
        b = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
        return b.user
    support = await create_user(session, role=UserRole.support)
    await create_access_grant(
        session,
        user=support,
        guild=a.guild,
        access_level="read_write" if standing == "pam_write" else "read",
    )
    return support


async def _apply_grant(session, a, shape, subject):
    """Replace the project's grants with exactly the shape named."""
    await route_session_to_guild(session, a.guild.id)
    await session.exec(
        delete(ResourceGrant).where(
            ResourceGrant.resource_type == "project",
            ResourceGrant.resource_id == a.project.id,
        )
    )
    if shape != "none":
        member_role_id = (
            await session.exec(
                select(InitiativeRoleModel.id).where(
                    InitiativeRoleModel.initiative_id == a.initiative.id,
                    InitiativeRoleModel.name == "member",
                )
            )
        ).one()
        level = {
            "user_read": READ,
            "user_write": WRITE,
            "user_owner": OWNER,
            "role_write": WRITE,
            "everyone": READ,
        }[shape]
        await create_resource_grant(
            session,
            a.project,
            user=subject if shape.startswith("user_") else None,
            role_id=member_role_id if shape == "role_write" else None,
            all_initiative_members=shape == "everyone",
            level=level,
            commit=False,
        )
    await session.commit()


async def test_the_level_the_gate_and_the_column_agree(
    session, acting_user, role_session
):
    """Each standing under each grant shape, on one project. A reader outside
    the initiative is answered by the policy: the level is asked of a row the
    policy already admitted, and a row the reader cannot reach never arrives
    to be asked about."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    wrong = []
    for standing in STANDINGS:
        if standing == "system":
            s = await role_session("app_admin")
            await route_system(s, guild_id=a.guild.id)
            subject, reader_id = a.user, None
        else:
            subject = await _subject(session, acting_user, a, standing)
            s = await role_session("app_user")
            await route_as(s, user_id=subject.id, guild_id=a.guild.id)
            reader_id = subject.id
        for shape in GRANTS:
            await _apply_grant(session, a, shape, subject)
            args = ("project", a.project.id, reader_id, a.initiative.id)
            st = standing_arg()
            level = (await s.exec(select(func.resource_level(*args, st)))).one()
            reads = (await s.exec(select(func.resource_access(*args, False, st)))).one()
            writes = (await s.exec(select(func.resource_access(*args, True, st)))).one()
            row = (
                await s.exec(
                    select(Project)
                    .where(Project.id == a.project.id)
                    .options(undefer(Project.actions))
                )
            ).one_or_none()
            found = row is not None
            edits = found and "edit" in (row.actions or ())
            await s.rollback()
            if (
                level != EXPECTED[standing][shape]
                or reads is not (level is not None)
                or writes is not (level in {lvl.value for lvl in WRITE_LEVELS})
                or found is not reads
                or (found and edits is not writes)
            ):
                wrong.append((standing, shape, level, reads, writes, found))
    assert not wrong, wrong

    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    await _apply_grant(session, a, "user_owner", outsider.user)
    s = await role_session("app_user")
    await route_as(s, user_id=outsider.user.id, guild_id=a.guild.id)
    rows = (await s.exec(select(Project.id).where(Project.id == a.project.id))).all()
    assert rows == []


async def test_each_standing_reads_the_comments_the_call_admits(
    session, acting_user, role_session, client
):
    """Read, a comment's rule reads a built-in thing it is said on from that
    thing's own table, and asks ``entity_access`` of a comment said to the
    editors. On a thing of every kind a comment is said on, in a community
    with a tool plug-in whose tables a guest's role cannot read, each
    standing, a member of no initiative and a guest given one project read
    exactly the comments the call admits."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    i, who = a.initiative, a.user
    wiki = await create_wiki(session, i, who)
    private = await create_project(session, i, who, name="Private")
    things = {
        "calendar": await create_calendar(session, i, who),
        "collection": await create_collection(session, i, who),
        "contact": await create_contact(session, i, who),
        "dashboard": await create_dashboard(session, i, who),
        "file": await create_file(session, i, who),
        "form": await create_form(session, i, who),
        "post": await create_post(session, i, who),
        "project": a.project,
        "task": await create_task(session, private),
        "wiki": wiki,
        "wiki_page": await create_wiki_page(session, wiki, who),
    }
    assert set(things) == set(COMMENT_PARENTS)
    for kind, thing in things.items():
        await create_comment(session, who, **{kind: thing})
    await create_comment(session, who, task=await create_task(session, a.project))
    await create_comment(
        session,
        who,
        file=things["file"],
        audience=CommentAudience.editors,
        suggestion_id="00000000-0000-4000-8000-000000000001",
    )
    await create_resource_grant(session, things["file"], all_initiative_members=True)
    await app_settings_service.ensure_settings_row(session)
    await rules.put(session, "guests_enabled", True)
    guest = await create_guest(session, a.guild)
    guest_id = guest.id
    await create_resource_grant(session, private, user=guest)
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    seat = await acting_user(guild=a.guild, guild_role=CommunityRole.superadmin)
    await install_tool_plugin(client, session, seat)

    s = await role_session("app_admin")
    await route_system(s, guild_id=a.guild.id)
    every = (
        await s.exec(
            select(
                Comment.id, Comment.subject_type, Comment.subject_id, Comment.audience
            )
        )
    ).all()
    await s.rollback()
    values = ", ".join(
        f"({c}, '{kind}', {subject}, {str(said == CommentAudience.editors).lower()})"
        for c, kind, subject, said in every
    )
    admitted = text(
        f"SELECT v.id FROM (VALUES {values}) v(id, kind, subject, editors)"
        f" WHERE entity_access(v.kind, v.subject, v.editors, v.editors, {STANDING})"
    )

    readers = {
        standing: (await _subject(session, acting_user, a, standing)).id
        for standing in STANDINGS
        if standing != "system"
    } | {"guest": guest_id, "outsider": outsider.user.id}
    seen = {}
    for name, user_id in readers.items():
        s = await role_session("app_user")
        await route_as(s, user_id=user_id, guild_id=a.guild.id)
        seen[name] = set((await s.exec(select(Comment.id))).all())
        assert seen[name] == {c for (c,) in (await s.exec(admitted)).all()}, name
        await s.rollback()
    assert seen["admin"] == {row[0] for row in every}
    assert len(seen["guest"]) == 1
    assert seen["outsider"] == set()
