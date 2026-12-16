"""Phase 2 platform-role RLS ceilings (migration 0109).

These assert the *DB backstop* added in Phase 2: on the purely-platform tables
(``users``, ``access_grants``, ``app_settings``) a tier physically cannot exceed its
privilege, independent of the app-layer capability checks.

Two complementary styles:

* **Direct ``SET ROLE`` (DB-level).** The ``session`` fixture connects as the
  superuser, but ``SET ROLE platform_<tier>`` drops to a non-superuser role, so RLS
  and table GRANTs ARE enforced from that statement on — exactly like the production
  request path. This proves the policy/grant ceiling without the app layer in the
  way.
* **End-to-end (real-role ``client``).** An authenticated request assumes
  ``platform_<tier>`` on a real ``app_user`` connection, so the moved endpoints
  (operator user reads, owner config writes) run role-scoped, RLS-enforced.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.public_rls import platform_tier, role_name
from app.models.platform.user import UserRole
from app.testing import as_role, create_guild, create_user

# --- users ----------------------------------------------------------------


async def test_each_tier_reads_and_writes_the_accounts_it_should(session):
    """The member-tier floor is ``platform_base`` own-row only; ``users.read``
    lets support and above SELECT every user row (``users_platform_read``).
    An account is written by the person it names: every tier writes only its
    own (``users_platform_self``), so an UPDATE of someone else touches 0 rows
    — platform user management runs on the system engine instead (0202). And
    DELETE on ``public.users`` is revoked from every request-path floor
    (migration 0144), so an owner-tier DELETE is denied at the grant level,
    not merely filtered to 0 rows."""
    actor = await create_user(session)
    target = await create_user(session)
    async with as_role(session, role_name(platform_tier("member")), actor.id):
        ids = {
            r[0] for r in (await session.exec(text("SELECT id FROM users"))).fetchall()
        }
    assert actor.id in ids
    assert target.id not in ids
    async with as_role(session, role_name(platform_tier("support")), actor.id):
        ids = {
            r[0] for r in (await session.exec(text("SELECT id FROM users"))).fetchall()
        }
    assert {actor.id, target.id} <= ids

    wrong = []
    for tier in ("support", "moderator", "operator", "owner"):
        async with as_role(session, role_name(platform_tier(tier)), actor.id):
            for account, rowcount in ((target, 0), (actor, 1)):
                res = await session.exec(
                    text("UPDATE users SET timezone = 'UTC' WHERE id = :id"),
                    params={"id": account.id},
                )
                if res.rowcount != rowcount:
                    wrong.append((tier, account.id, res.rowcount))
    assert not wrong, wrong

    async with as_role(session, role_name(platform_tier("owner")), actor.id):
        with pytest.raises(DBAPIError):
            async with session.begin_nested():
                await session.exec(
                    text("DELETE FROM users WHERE id = :id"), params={"id": target.id}
                )


# --- access_grants --------------------------------------------------------


async def _insert_grant(session, user_id: int, guild_id: int) -> None:
    await session.exec(
        text(
            "INSERT INTO access_grants "
            "(user_id, guild_id, reason, requested_duration_minutes, requested_by_id) "
            "VALUES (:u, :g, 'r', 60, :u)"
        ),
        params={"u": user_id, "g": guild_id},
    )


async def test_access_grants_self_vs_approver(session):
    """A grantee sees only their own grant (``access_grants_self``); an
    ``access.approve`` holder sees the whole queue (``access_grants_admin``).
    There is no standing bypass."""
    guild = await create_guild(session)
    u1 = await create_user(session)
    u2 = await create_user(session)
    await _insert_grant(session, u1.id, guild.id)
    await _insert_grant(session, u2.id, guild.id)

    async with as_role(session, role_name(platform_tier("member")), u1.id):
        own = {
            r[0]
            for r in (
                await session.exec(text("SELECT user_id FROM access_grants"))
            ).fetchall()
        }
    assert own == {u1.id}

    async with as_role(session, role_name(platform_tier("operator")), u1.id):
        allrows = {
            r[0]
            for r in (
                await session.exec(text("SELECT user_id FROM access_grants"))
            ).fetchall()
        }
    assert {u1.id, u2.id} <= allrows


# --- app_settings (owner-only config) -------------------------------------


async def test_app_settings_are_read_by_every_tier_and_written_by_the_owner(
    session,
):
    """Everyone may SELECT config (``app_settings_read`` TO PUBLIC) — public
    reads like interface colors must work for any tier. Writes are owner-only
    at the GRANT layer: a member's UPDATE raises insufficient-privilege
    (42501), the owner's lands."""
    owner = await create_user(session, role=UserRole.owner)
    member = await create_user(session, role=UserRole.member)
    await session.exec(
        text("INSERT INTO app_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING")
    )

    async with as_role(session, role_name(platform_tier("member")), member.id):
        rows = (
            await session.exec(text("SELECT id FROM app_settings WHERE id = 1"))
        ).fetchall()
        assert len(rows) == 1
        with pytest.raises(DBAPIError):
            async with session.begin_nested():
                await session.exec(
                    text(
                        "UPDATE app_settings SET light_accent_color = '#000000' WHERE id = 1"
                    )
                )

    async with as_role(session, role_name(platform_tier("owner")), owner.id):
        res = await session.exec(
            text("UPDATE app_settings SET light_accent_color = '#abcdef' WHERE id = 1")
        )
    assert res.rowcount == 1


# NOTE: the env-reseed-on-read machinery was OIDC-only and is gone — OIDC env
# values now seed the platform provider registry row once at boot instead
# (platform_provider.seed_platform_provider_from_env). Reading the singleton
# creates nothing at all now: boot seeds it (app_settings.seed_app_settings)
# and get_app_settings serves env defaults transient until it has.


# --- end-to-end through the real-role request path ------------------------


async def test_the_moved_endpoints_run_role_scoped(client, acting_user):
    """``GET /operator/users`` runs as ``platform_support`` and the cross-user
    read is authorized by ``users_platform_read``; the capability gate still
    holds above RLS, so a member lacks ``users.read``. A public config read
    works for a non-owner even when the singleton row is absent: the
    privilege-tolerant lazy-create degrades to a transient default instead of
    faulting on the owner-only write. ``PATCH /settings/interface`` runs as
    ``platform_owner``, and the owner-only GRANT + ``app_settings_owner``
    policy let the write through."""
    support = await acting_user("support")
    member = await acting_user("member")
    owner = await acting_user("owner")

    resp = await client.get("/api/v1/operator/users", headers=support.headers)
    assert resp.status_code == 200
    assert any(u["id"] == support.user.id for u in resp.json()["items"])
    resp = await client.get("/api/v1/operator/users", headers=member.headers)
    assert resp.status_code == 403

    resp = await client.get("/api/v1/config", headers=member.headers)
    assert resp.status_code == 200

    resp = await client.patch(
        "/api/v1/settings/interface",
        headers=owner.headers,
        json={"light_accent_color": "#123456", "dark_accent_color": "#654321"},
    )
    assert resp.status_code == 200
    assert resp.json()["light_accent_color"] == "#123456"
