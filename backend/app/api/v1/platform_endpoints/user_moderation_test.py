"""What a moderator may do to an account, and everything they may not.

Three actions: take a picture down, change a username, freeze the account. Each
is gated on a platform capability, each records itself, each tells the person.
Nothing else about an account is a moderator's to change, and none of it needs
a PAM grant — these are platform actions about an account, not access to a
guild's content.
"""

from datetime import UTC

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.models.platform.guild import CommunityRole
from app.models.platform.notification import Notification, NotificationType
from app.models.platform.user import UserRole, UserStatus
from app.testing import (
    create_guild_membership,
    create_user,
    drain_notices,
    emitted,
)
from app.testing.factories import get_auth_headers


async def _notification_types(session: AsyncSession, user_id: int) -> set[str]:
    await drain_notices()
    rows = (
        await session.exec(select(Notification).where(Notification.user_id == user_id))
    ).all()
    return {row.type for row in rows}


def _audit_entries(capfd, subject_id: int) -> list[dict]:
    return [row for row in emitted(capfd) if row["target_user_id"] == subject_id]


async def test_a_moderator_renames_an_account_and_clears_part_of_its_profile(
    client: AsyncClient, session: AsyncSession, capfd
):
    """The new name is validated like any other. The person is told, the
    change is recorded, and the subject cannot spend their pick undoing it.
    Clearing part of a profile tells its holder what went, never who took it."""
    moderator = await create_user(session, role=UserRole.moderator)
    subject = await create_user(
        session, username="before", discriminator=7, username_chosen=False
    )
    subject_id, moderator_id = subject.id, moderator.id
    path = f"/api/v1/operator/users/{subject_id}"
    capfd.readouterr()

    reserved = await client.patch(
        f"{path}/username",
        headers=get_auth_headers(moderator),
        json={"username": "owner"},
    )
    assert reserved.status_code == 422
    assert reserved.json()["detail"] == "USERNAME_RESERVED"

    response = await client.patch(
        f"{path}/username",
        headers=get_auth_headers(moderator),
        json={"username": "after"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["username"] == "after"
    # The number is drawn, not chosen — not by its owner, and not by a
    # moderator either. It survives the rename.
    assert response.json()["discriminator"] == 7
    entry = _audit_entries(capfd, subject_id)[0]
    assert NotificationType.username_changed.value in await _notification_types(
        session, subject_id
    )
    assert entry["event_type"] == "user.username_changed"
    assert entry["actor_user_id"] == moderator_id
    assert entry["detail"] == {}

    claim = await client.patch(
        "/api/v1/me/username",
        headers=get_auth_headers(subject),
        json={"username": "back-to-mine"},
    )
    assert claim.status_code == 409

    cleared = await client.delete(
        f"{path}/profile/custom_status", headers=get_auth_headers(moderator)
    )
    assert cleared.status_code == 200, cleared.text
    await drain_notices()
    (line,) = (
        await session.exec(
            select(Notification)
            .where(Notification.user_id == subject_id)
            .where(Notification.type == NotificationType.profile_field_cleared.value)
        )
    ).all()
    assert line.data["field"] == "custom_status"
    assert str(moderator_id) not in str(line.data)


async def test_a_suspension_freezes_the_account_and_lifting_it_restores_it(
    client, session, acting_user, capfd
):
    """Suspension writes one column, and lifting it restores the account
    whole, which is what makes it different from deactivation. Both
    directions are recorded, and the person is told. The memberships were
    never dropped, so ``/me/*``, which reads across every guild without the
    guild path, comes back too."""
    moderator = await create_user(session, role=UserRole.moderator)
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    member, guild = a.user, a.guild
    member_id = member.id
    onlooker = await create_user(session)
    await create_guild_membership(
        session, user=onlooker, guild=guild, role=CommunityRole.member
    )
    roster = f"/api/v1/c/{guild.id}/users/"
    before = await client.get(roster, headers=get_auth_headers(member))
    assert before.status_code == 200
    capfd.readouterr()

    async def _suspend(suspended: bool, reason: str | None = None):
        return await client.post(
            f"/api/v1/operator/users/{member_id}/suspension",
            headers=get_auth_headers(moderator),
            json={"suspended": suspended, **({"reason": reason} if reason else {})},
        )

    frozen = await _suspend(True, reason="Terms of use")
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["status"] == "suspended"
    assert NotificationType.account_suspended.value in await _notification_types(
        session, member_id
    )

    # Being able to sign in is how its holder reaches their own account,
    # and the only reason telling them anything works.
    me = await client.get("/api/v1/me", headers=get_auth_headers(member))
    assert me.status_code == 200
    assert me.json()["status"] == "suspended"
    # Refused before any guild is looked at: the account is in time out.
    for path in (roster, "/api/v1/communities/"):
        refused = await client.get(path, headers=get_auth_headers(member))
        assert refused.status_code == 403
        assert refused.json()["detail"] == "ACCOUNT_SUSPENDED"
    # They vanish from the roster and the picker.
    for path in (roster, f"/api/v1/c/{guild.id}/users/search"):
        response = await client.get(path, headers=get_auth_headers(onlooker))
        assert member_id not in {row["id"] for row in response.json()["items"]}

    thawed = await _suspend(False)
    assert thawed.json()["status"] == "active"
    response = await client.get(roster, headers=get_auth_headers(member))
    assert response.status_code == 200
    assert member_id in {row["id"] for row in response.json()["items"]}
    response = await client.get("/api/v1/me/projects", headers=a.headers)
    assert response.json()["items"] != []

    entries = _audit_entries(capfd, member_id)
    assert {e["event_type"]: e["detail"] for e in entries} == {
        "user.suspended": {"reason_given": True},
        "user.unsuspended": {"reason_given": False},
    }


async def test_a_suspended_account_reaches_its_time_out_and_nothing_else(
    client, session
):
    """A suspended account signs in to its time-out screen and reaches the
    allow-list — its own profile, sessions and notifications — and nothing
    else, whatever its platform rung. The screen names the moderation contact
    and this suspension's reason."""
    from app.models.platform.app_setting import AppSetting

    moderator = await create_user(session, role=UserRole.moderator)
    subject = await create_user(session, role=UserRole.moderator)
    suspension = f"/api/v1/operator/users/{subject.id}/suspension"
    moderating = get_auth_headers(moderator)
    headers = get_auth_headers(subject)
    response = await client.post(
        suspension,
        headers=moderating,
        json={"suspended": True, "reason": "Spam in three communities"},
    )
    assert response.status_code == 200, response.text

    for path in (
        "/api/v1/me",
        "/api/v1/me/time-out",
        "/api/v1/auth/sessions",
        "/api/v1/notifications/",
    ):
        response = await client.get(path, headers=headers)
        assert response.status_code == 200, (path, response.text)

    # It holds no rung.
    me = (await client.get("/api/v1/me", headers=headers)).json()
    assert me["status"] == "suspended"
    assert me["capabilities"] == []
    assert me["can_create_communities"] is False
    response = await client.get("/api/v1/operator/users", headers=headers)
    assert response.status_code == 403

    for method, path, body in (
        ("patch", "/api/v1/me", {"timezone": "UTC"}),
        ("post", "/api/v1/communities/", {"name": "Mine"}),
        ("post", "/api/v1/me/delete-account", {}),
        ("get", "/api/v1/me/people", None),
        ("get", "/api/v1/me/tasks", None),
        ("get", "/api/v1/me/projects", None),
        # Builds its own guild list rather than going through
        # ``member_guild_ids``; the account gate stops it before either.
        ("get", "/api/v1/me/personal-items?mark=view", None),
    ):
        call = getattr(client, method)
        response = await (
            call(path, headers=headers, json=body)
            if body is not None
            else call(path, headers=headers)
        )
        assert response.status_code == 403, (path, response.text)
        assert response.json()["detail"] == "ACCOUNT_SUSPENDED", path

    row = await session.get(AppSetting, 1) or AppSetting(id=1)
    row.intake_general_contact = "ops@example.com"
    row.intake_contacts = {"moderation": "trust@example.com"}
    session.add(row)
    await session.commit()

    body = (await client.get("/api/v1/me/time-out", headers=headers)).json()
    assert body["contact_email"] == "trust@example.com"
    assert body["since"] is not None
    assert body["reason"] == "Spam in three communities"

    # A later suspension that gives no reason does not show the last one's.
    await client.post(suspension, headers=moderating, json={"suspended": False})
    await client.post(suspension, headers=moderating, json={"suspended": True})
    screen = await client.get("/api/v1/me/time-out", headers=headers)
    assert screen.json()["reason"] is None


async def test_support_lifts_a_lock_revokes_keys_and_reopens_a_closed_account(
    client, session, capfd
):
    """Only keys that still work are revoked, and the revocation is recorded.
    Reactivate reopens only a deactivated account — a suspension and a pending
    deletion have their own ways back — and records the one it takes."""
    from datetime import datetime, timedelta

    from app.services.auth import sign_in_locks
    from app.services.platform import api_keys as api_keys_service

    support = await create_user(session, role=UserRole.support)
    headers = get_auth_headers(support)
    holder = await create_user(session)
    secret, _key = await api_keys_service.create_api_key(
        session, user=holder, name="ci"
    )
    await api_keys_service.create_api_key(
        session,
        user=holder,
        name="old",
        expires_at=datetime.now(UTC) - timedelta(days=1),
    )
    listed = await client.get("/api/v1/operator/users", headers=headers)
    row = next(u for u in listed.json()["items"] if u["id"] == holder.id)
    # The expired key no longer works, so it is not one to revoke.
    assert row["api_key_count"] == 1

    keys = f"/api/v1/operator/users/{holder.id}/api-keys"
    revoked = await client.delete(keys, headers=headers)
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["api_key_count"] == 0
    assert await api_keys_service.authenticate_api_key(session, secret) is None
    assert [
        (e["actor_user_id"], e["target_user_id"])
        for e in emitted(capfd, AuditEventType.API_KEY_REVOKED)
    ] == [(support.id, holder.id)]
    again = await client.delete(keys, headers=headers)
    assert again.status_code == 400
    assert again.json()["detail"] == "USER_NO_LIVE_API_KEYS"

    locked = await create_user(session)
    for _ in range(sign_in_locks.LOCK_AFTER_FAILURES):
        await sign_in_locks.record_failure(session, locked.id)
    await session.commit()
    assert await sign_in_locks.is_locked(session, locked.id)
    lock = f"/api/v1/operator/users/{locked.id}/sign-in-lock"
    lifted = await client.delete(lock, headers=headers)
    assert lifted.status_code == 200, lifted.text
    assert lifted.json()["sign_in_locked_until"] is None
    assert not await sign_in_locks.is_locked(session, locked.id)
    again = await client.delete(lock, headers=headers)
    assert again.status_code == 400
    assert again.json()["detail"] == "USER_SIGN_IN_NOT_LOCKED"

    for held in (UserStatus.suspended, UserStatus.deleted):
        subject = await create_user(session, status=held)
        response = await client.post(
            f"/api/v1/operator/users/{subject.id}/reactivate", headers=headers
        )
        assert response.status_code == 409
        assert response.json()["detail"] == "OPERATOR_USER_NOT_DEACTIVATED"
    closed = await create_user(session, status=UserStatus.deactivated)
    response = await client.post(
        f"/api/v1/operator/users/{closed.id}/reactivate", headers=headers
    )
    assert response.status_code == 200
    assert response.json()["status"] == "active"
    assert [e["event_type"] for e in _audit_entries(capfd, closed.id)] == [
        "user.reactivated"
    ]


async def test_a_role_change_is_recorded_and_a_refused_one_is_not(
    client: AsyncClient, session: AsyncSession, capfd
):
    """Granting a rung is an operator's job, and the log says so. The write
    and its record share a transaction, so a refusal leaves neither."""
    operator = await create_user(session, role=UserRole.operator)
    operator_id = operator.id
    subject = await create_user(session)
    subject_id = subject.id
    path = f"/api/v1/operator/users/{subject_id}/platform-role"
    capfd.readouterr()

    refused = await client.patch(
        path, headers=get_auth_headers(operator), json={"role": "owner"}
    )
    assert refused.status_code == 403
    assert _audit_entries(capfd, subject_id) == []

    response = await client.patch(
        path, headers=get_auth_headers(operator), json={"role": "support"}
    )
    assert response.status_code == 200, response.text

    entries = _audit_entries(capfd, subject_id)
    assert [entry["event_type"] for entry in entries] == ["user.platform_role_changed"]
    entry = entries[0]
    # The two rungs it moved between, so the log reads without the reader
    # having to reconstruct the account's history.
    assert entry["detail"] == {"from": "member", "to": "support"}
    assert entry["actor_user_id"] == operator_id
    # Operator work, not moderation.
    assert entry["category"] == "platform"


#: Every account action, each held to the rank bound a suspension and a role
#: change hold.
EVERY_ACCOUNT_ACTION = (
    ("DELETE", "/avatar", None),
    ("PATCH", "/username", {"username": "renamed"}),
    ("DELETE", "/profile/custom_status", None),
    ("DELETE", "/sessions", None),
    ("DELETE", "/sign-in-lock", None),
    ("DELETE", "/api-keys", None),
    ("POST", "/reactivate", None),
    ("POST", "/restore", None),
    ("DELETE", "/second-factor", None),
    ("POST", "/reset-password", None),
    ("POST", "/verification-email", None),
    ("DELETE", "/age-block", None),
    ("GET", "/deletion-eligibility", None),
    ("DELETE", "", {"action": "hard_delete"}),
)


async def test_every_account_action_is_refused_below_its_rung(client, session):
    """Each action needs its capability. A moderator does not suspend
    themselves, or a closed account, since lifting the suspension would reopen
    it. No action reaches an account of a higher rung than the actor's."""
    users = {
        "member": await create_user(session),
        "subject": await create_user(session),
        "closed": await create_user(session, status=UserStatus.deactivated),
        "moderator": await create_user(session, role=UserRole.moderator),
        "operator": await create_user(session, role=UserRole.operator),
        "owner": await create_user(session, role=UserRole.owner),
    }
    suspend = {"suspended": True}
    higher = "OPERATOR_CANNOT_SUSPEND_HIGHER_ROLE"
    cases = [
        ("member", "PATCH", "subject", "/username", {"username": "nope"}, 403, None),
        ("member", "POST", "subject", "/suspension", suspend, 403, None),
        ("moderator", "DELETE", "subject", "/sign-in-lock", None, 403, None),
        ("moderator", "DELETE", "subject", "/api-keys", None, 403, None),
        (
            "moderator",
            "POST",
            "moderator",
            "/suspension",
            suspend,
            400,
            "OPERATOR_CANNOT_SUSPEND_SELF",
        ),
        (
            "moderator",
            "POST",
            "closed",
            "/suspension",
            suspend,
            400,
            "OPERATOR_CANNOT_SUSPEND_INACTIVE",
        ),
        ("moderator", "POST", "operator", "/suspension", suspend, 403, higher),
        ("moderator", "POST", "owner", "/suspension", suspend, 403, higher),
        ("operator", "POST", "owner", "/suspension", suspend, 403, higher),
        *(
            (
                "operator",
                method,
                "owner",
                path,
                body,
                403,
                "OPERATOR_CANNOT_MANAGE_HIGHER_ROLE",
            )
            for method, path, body in EVERY_ACCOUNT_ACTION
        ),
    ]

    offenders = []
    for actor, method, target, path, body, status, detail in cases:
        response = await client.request(
            method,
            f"/api/v1/operator/users/{users[target].id}{path}",
            headers=get_auth_headers(users[actor]),
            json=body,
        )
        if response.status_code != status or (
            detail is not None and response.json().get("detail") != detail
        ):
            offenders.append((actor, method, target, path, response.text))
    assert not offenders, offenders
