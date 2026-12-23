"""What each rung of staff is offered on an account, and the account actions
added for them: signing an account out everywhere, clearing how it appears,
and the cases it has."""

from __future__ import annotations

from httpx2 import AsyncClient
from sqlmodel import select

from app.models.platform.guild import CommunityRole, GuildMembership
from app.models.platform.user import User, UserRole, UserStatus
from app.testing import (
    create_guild,
    create_guild_membership,
    create_user,
    get_auth_headers,
    make_operations_community,
)

USERS = "/api/v1/operator/users"


async def _row(client: AsyncClient, actor: User, target: User) -> dict:
    response = await client.get(
        USERS,
        params={"search": f"{target.username}#{target.discriminator:04d}"},
        headers=get_auth_headers(actor),
    )
    assert response.status_code == 200, response.text
    (row,) = [r for r in response.json()["items"] if r["id"] == target.id]
    return row


async def test_staff_are_offered_what_their_rung_allows_and_never_their_own_account(
    client, session
):
    """A moderator is offered moderation alone, support moderation and
    recovery. Nothing is offered on a higher rung or on oneself; at or below
    their own rung a moderator still acts. A suspended account offers lifting
    the suspension, not suspending. Staff act on their own account from their
    settings, so every operator action on it is refused."""
    moderator = await create_user(session, role=UserRole.moderator)
    support = await create_user(session, role=UserRole.support)
    operator = await create_user(session, role=UserRole.operator)
    other_moderator = await create_user(session, role=UserRole.moderator)
    member = await create_user(
        session, custom_status={"text": "hello"}, profile_decorations={"banner": "x"}
    )
    held = await create_user(session, status=UserStatus.suspended)

    actions = (await _row(client, moderator, member))["allowed_actions"]
    assert set(actions) == {
        "rename",
        "clear_custom_status",
        "clear_decorations",
        "suspend",
    }

    actions = (await _row(client, support, member))["allowed_actions"]
    assert {
        "rename",
        "clear_custom_status",
        "clear_decorations",
        "suspend",
        "sign_out_everywhere",
    } <= set(actions)
    assert "change_role" not in actions
    assert "delete" not in actions

    assert (await _row(client, moderator, operator))["allowed_actions"] == []
    assert (await _row(client, moderator, moderator))["allowed_actions"] == []
    assert (
        "suspend" in (await _row(client, moderator, other_moderator))["allowed_actions"]
    )

    actions = (await _row(client, moderator, held))["allowed_actions"]
    assert "unsuspend" in actions
    assert "suspend" not in actions

    for method, path in (
        ("PATCH", "/username"),
        ("DELETE", "/avatar"),
        ("DELETE", "/sessions"),
        ("DELETE", "/profile/decorations"),
        ("DELETE", "/sign-in-lock"),
        ("DELETE", "/api-keys"),
        ("DELETE", "/age-block"),
    ):
        response = await client.request(
            method,
            f"{USERS}/{operator.id}{path}",
            headers=get_auth_headers(operator),
            json={"username": "renamed"} if method == "PATCH" else None,
        )
        assert response.status_code == 403, (path, response.text)
        assert response.json()["code"] == "OPERATOR_CANNOT_ACT_ON_SELF", path


async def test_support_signs_an_account_out_everywhere(client, session, capfd):
    """A moderator cannot sign anybody out. Support can, the change is
    recorded, and an access token handed out before it stops working."""
    from app.core.audit_events import AuditEventType
    from app.testing.audit import emitted

    support = await create_user(session, role=UserRole.support)
    moderator = await create_user(session, role=UserRole.moderator)
    member = await create_user(session)
    before = get_auth_headers(member)
    assert (await client.get("/api/v1/me", headers=before)).status_code == 200

    refused = await client.delete(
        f"{USERS}/{member.id}/sessions", headers=get_auth_headers(moderator)
    )
    assert refused.status_code == 403, refused.text

    response = await client.delete(
        f"{USERS}/{member.id}/sessions", headers=get_auth_headers(support)
    )
    assert response.status_code == 200, response.text
    (line,) = emitted(capfd, AuditEventType.USER_SESSIONS_REVOKED)
    assert line["target_user_id"] == member.id
    assert line["actor_user_id"] == support.id
    assert (await client.get("/api/v1/me", headers=before)).status_code == 401


async def test_a_moderator_clears_how_an_account_appears(client, session):
    """The status line, the decorations and the names an account goes by in
    its communities are cleared; a field that is not one of them is refused."""
    moderator = await create_user(session, role=UserRole.moderator)
    member = await create_user(
        session, custom_status={"text": "rude"}, profile_decorations={"banner": "x"}
    )
    member_id = member.id
    headers = get_auth_headers(moderator)
    for _ in range(2):
        guild = await create_guild(session)
        membership = await create_guild_membership(
            session, user=member, guild=guild, role=CommunityRole.member
        )
        membership.display_name = "Something rude"
        session.add(membership)
        await session.commit()

    unknown = await client.delete(
        f"{USERS}/{member_id}/profile/avatar_url", headers=headers
    )
    assert unknown.status_code == 422, unknown.text

    assert (
        "clear_display_names"
        in (await _row(client, moderator, member))["allowed_actions"]
    )
    cleared = await client.delete(
        f"{USERS}/{member_id}/profile/custom_status", headers=headers
    )
    assert cleared.status_code == 200, cleared.text
    assert "clear_custom_status" not in cleared.json()["allowed_actions"]
    for field in ("decorations", "display_names"):
        cleared = await client.delete(
            f"{USERS}/{member_id}/profile/{field}", headers=headers
        )
        assert cleared.status_code == 200, (field, cleared.text)

    session.expire_all()
    refreshed = (await session.exec(select(User).where(User.id == member_id))).one()
    assert refreshed.custom_status == {}
    assert refreshed.profile_decorations == {}
    names = (
        await session.exec(
            select(GuildMembership.display_name).where(
                GuildMembership.user_id == member_id
            )
        )
    ).all()
    assert names and all(name is None for name in names)


async def test_cases_an_account_has_are_counted_and_listed(
    client, session, acting_user
):
    from app.core.intake import IntakeStream
    from app.db.request_context import SystemGuild, Unattributed
    from app.db.session import set_rls_context
    from app.models.tenant.intake import IntakeBinding
    from app.services.platform.intake import CaseFiler, CaseRefs, open_case

    staff = await acting_user(
        guild_role=CommunityRole.admin, initiative=True, project=True
    )
    await make_operations_community(session, staff.guild.id)
    await set_rls_context(session, SystemGuild(staff.guild.id))
    for stream in (IntakeStream.support, IntakeStream.moderation):
        session.add(IntakeBinding(stream=stream, project_id=staff.project.id))
    await session.commit()
    await set_rls_context(session, Unattributed())

    member = await create_user(session)
    filed = await open_case(
        IntakeStream.support,
        title="Help",
        filer=CaseFiler(user_id=member.id, subject="Help", words="Help."),
    )
    about = await open_case(
        IntakeStream.moderation,
        title="About them",
        refs=CaseRefs(subject_user=member.id),
    )
    assert filed is not None and about is not None

    support = await create_user(session, role=UserRole.support)
    assert (await _row(client, support, member))["open_case_count"] == 2
    listed = await client.get(
        f"{USERS}/{member.id}/cases", headers=get_auth_headers(support)
    )
    assert listed.status_code == 200, listed.text
    by_task = {case["task_id"]: case for case in listed.json()["items"]}
    assert by_task[filed.task_id]["filed"] is True
    assert by_task[about.task_id]["filed"] is False
    assert by_task[about.task_id]["community_id"] == staff.guild.id
    assert by_task[about.task_id]["project_id"] == staff.project.id
    assert set(by_task[filed.task_id]) == {
        "task_id",
        "stream",
        "community_id",
        "initiative_id",
        "project_id",
        "filed",
    }
