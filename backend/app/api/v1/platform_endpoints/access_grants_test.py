"""End-to-end tests for the Privileged Access Management (PAM) endpoints."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.capabilities import ROLE_MAX_GRANT_MINUTES
from app.core.messages import AccessGrantMessages
from app.core.tools import Tool
from app.models.platform.access_grant import AccessGrant, AccessLevel
from app.models.platform.guild import CommunityRole, CommunityStatus
from app.models.platform.user import User, UserRole
from app.schemas.platform.access_grant import BreakGlassCreate
from app.services.platform import access_grants as service
from app.testing import (
    Actor,
    create_access_grant,
    create_guild,
    create_project,
    create_wiki,
    refusal_body,
)

GRANTS = "/api/v1/access-grants"


async def _request_access(client: AsyncClient, actor: Actor, guild, **body) -> object:
    """Ask for access to ``guild`` through the request->approve flow."""
    return await client.post(
        GRANTS,
        json={"community_id": guild.id, "reason": "debugging a ticket", **body},
        headers=actor.headers,
    )


async def test_support_requests_owner_approves_and_the_queue_names_handles(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The whole request->approve flow, and how the queue names the people in
    it: an address is masked wherever it appears, on the row the approver reads
    and on the decision they get back. Both enrichment fields are assigned
    after the row is validated, so this covers the masking applying on
    assignment rather than only on the way in.

    A requester cancels their own pending request, and an approver revokes a
    live grant. An operator can both request and approve, but never their own
    request, and approval asks about the requester as they stand when it is
    decided.
    """
    owner = await acting_user("owner", email="owner@example.com")
    support = await acting_user("support", email="support@example.com")
    # A community the support user is NOT a member of.
    guild = await create_guild(session)

    pending = await _request_access(client, support, guild, reason="cancel me")
    cancelled = await client.delete(
        f"{GRANTS}/{pending.json()['id']}", headers=support.headers
    )
    assert cancelled.status_code == 204

    requested = await _request_access(client, support, guild, access_level="read")
    assert requested.status_code == 201, requested.text
    grant = requested.json()
    assert grant["status"] == "pending"
    assert grant["is_live"] is False
    assert grant["community_name"] == guild.name
    grant_id = grant["id"]

    # The owner sees it in the full queue (which requires access.approve).
    queue = await client.get(f"{GRANTS}/queue?status=pending", headers=owner.headers)
    assert queue.status_code == 200
    row = next(g for g in queue.json()["items"] if g["id"] == grant_id)
    assert row["user"]["id"] == support.user.id
    assert row["user"]["username"] == support.user.username
    assert "user_email" not in row

    approved = await client.post(
        f"{GRANTS}/{grant_id}/approve", json={}, headers=owner.headers
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["is_live"] is True
    assert approved.json()["expires_at"] is not None
    assert approved.json()["approved_by"]["username"] == owner.user.username
    assert "@example.com" not in approved.text
    assert "e***m" not in approved.text

    revoked = await client.post(f"{GRANTS}/{grant_id}/revoke", headers=owner.headers)
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"
    assert revoked.json()["is_live"] is False

    operator = await acting_user("operator")
    own = await _request_access(client, operator, guild, reason="self")
    assert own.status_code == 201, own.text
    resp = await client.post(
        f"{GRANTS}/{own.json()['id']}/approve", json={}, headers=operator.headers
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "ACCESS_GRANT_CANNOT_APPROVE_OWN"

    asked = await _request_access(
        client, support, await create_guild(session), reason="ticket"
    )
    assert asked.status_code == 201, asked.text
    demoted = await session.get(User, support.user.id)
    assert demoted is not None
    demoted.role = UserRole.member
    session.add(demoted)
    await session.commit()
    resp = await client.post(
        f"{GRANTS}/{asked.json()['id']}/approve", json={}, headers=owner.headers
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == "ACCESS_GRANT_GRANTEE_INELIGIBLE"


async def test_who_may_ask_for_what_and_for_how_long(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A plain member lacks access.request and is forbidden. Reading what the
    platform holds is moderation work, and it is all a moderator may ask for:
    never a plain read, an edit or the settings. Lower-trust roles get shorter
    windows: a moderator is capped at 4h, support may go to 8h, and the 24h
    platform ceiling is over both. A moderate grant is never self-issued."""
    guild = await create_guild(session)
    member = await acting_user("member")
    resp = await _request_access(client, member, guild, reason="no caps")
    assert resp.status_code == 403

    moderator = await acting_user("moderator")
    for body in (
        {"access_level": "read"},
        {"access_level": "read_write"},
        {"settings_level": "admin"},
        {"access_level": "moderate", "settings_level": "superadmin"},
    ):
        refused = await _request_access(client, moderator, guild, **body)
        assert refused.status_code == 403, body
        assert refused.json()["code"] == "ACCESS_GRANT_ONLY_MODERATE"

    asked = await _request_access(client, moderator, guild, access_level="moderate")
    assert asked.status_code in (200, 201), asked.text
    assert asked.json()["access_level"] == "moderate"

    support = await acting_user("support")
    for case, requester, minutes, expected in (
        ("8h within support's cap", support, 480, 201),
        ("8h over a moderator's 4h cap", moderator, 480, 400),
        ("a week over every cap", support, 10_000, 400),
    ):
        resp = await _request_access(
            client,
            requester,
            await create_guild(session),
            reason="a window",
            access_level="moderate",
            requested_duration_minutes=minutes,
        )
        assert resp.status_code == expected, (case, resp.text)
        if expected == 201:
            assert resp.json()["requested_duration_minutes"] == minutes, case
        else:
            assert resp.json()["code"] == "ACCESS_GRANT_DURATION_TOO_LONG", case

    operator = await acting_user("operator")
    with pytest.raises(service.AccessGrantError) as self_issued:
        await service.break_glass(
            session,
            actor=operator.user,
            payload=BreakGlassCreate(community_id=guild.id, reason="looking quickly"),
            level=AccessLevel.moderate.value,
        )
    assert self_issued.value.code == AccessGrantMessages.MODERATE_NOT_HELD


async def test_the_lists_a_grant_is_read_in(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """The queue is its own route behind ``access.approve``, read on the
    caller's platform tier: an approver sees somebody else's grant, named, and
    ``live=true`` drops approved-but-expired grants so the active list pages
    accurately. A grant's holder lists it with the community it names; another
    requester is not shown it, and ``limit`` caps the my-requests history to
    the most recent N, newest first. The longest window a requester may ask
    for is the deployment's figure for their tier, served rather than
    mirrored. A grantee's own list carries the guild's lifecycle status, so an
    operator sees they're acting in a suspended / read-only guild."""
    host = await acting_user("owner", guild_role=CommunityRole.admin)
    support = await acting_user("support")
    other = await acting_user("support")
    moderator = await acting_user("moderator")
    operator = await acting_user("operator")
    grant = await create_access_grant(
        session, user=support.user, guild=host.guild, reason="live one"
    )
    await create_access_grant(
        session,
        user=support.user,
        guild=host.guild,
        reason="stale one",
        expires_at=datetime.now(UTC) - timedelta(hours=1),
    )

    queue = await client.get(
        f"{GRANTS}/queue?status=approved&live=true", headers=host.headers
    )
    assert queue.status_code == 200, queue.text
    assert [g["reason"] for g in queue.json()["items"]] == ["live one"]

    for reader, expected in (
        (support, 403),
        (moderator, 403),
        (operator, 200),
        (host, 200),
    ):
        queue = await client.get(f"{GRANTS}/queue", headers=reader.headers)
        assert queue.status_code == expected, (reader.user.role, queue.text)
        if expected == 200:
            row = next(g for g in queue.json()["items"] if g["id"] == grant.id)
            assert row["community_name"] == host.guild.name
            assert row["user"] is not None

    own = await client.get(GRANTS, headers=support.headers)
    assert own.status_code == 200, own.text
    row = next(g for g in own.json()["items"] if g["id"] == grant.id)
    assert row["community_name"] == host.guild.name

    listed = await client.get(GRANTS, headers=other.headers)
    assert listed.status_code == 200, listed.text
    assert grant.id not in {g["id"] for g in listed.json()["items"]}

    # Five historical grants with strictly increasing requested_at.
    base = datetime.now(UTC) - timedelta(days=5)
    for i in range(5):
        session.add(
            AccessGrant(
                user_id=other.user.id,
                guild_id=(await create_guild(session)).id,
                access_level="read",
                status="expired",
                reason=f"old {i}",
                requested_duration_minutes=60,
                requested_by_id=other.user.id,
                requested_at=base + timedelta(hours=i),
            )
        )
    await session.commit()
    page = await client.get(f"{GRANTS}?mine=true&page_size=3", headers=other.headers)
    assert page.status_code == 200, page.text
    # Newest-first: the three most-recently-requested ("old 4/3/2").
    assert [g["reason"] for g in page.json()["items"]] == ["old 4", "old 3", "old 2"]
    assert page.json()["total_count"] == 5
    # The second page continues where the first left off.
    rest = await client.get(
        f"{GRANTS}?mine=true&page=2&page_size=3", headers=other.headers
    )
    assert rest.status_code == 200, rest.text
    assert [g["reason"] for g in rest.json()["items"]] == ["old 1", "old 0"]

    # A deployment that configured its own figure for one tier.
    monkeypatch.setitem(ROLE_MAX_GRANT_MINUTES, service.UserRole.support, 90)
    member = await acting_user("member")
    for reader, tier, expected in (
        (member, "member", 403),
        (support, "support", 200),
        (moderator, "moderator", 200),
        (operator, "operator", 200),
    ):
        limits = await client.get(f"{GRANTS}/limits", headers=reader.headers)
        assert limits.status_code == expected, (tier, limits.text)
        if expected != 200:
            continue
        assert limits.json() == {
            "max_duration_minutes": service.max_minutes_for_role(service.UserRole(tier))
        }, tier
        if tier == "support":
            assert limits.json()["max_duration_minutes"] == 90

    resp = await client.get(f"{GRANTS}/break-glass", headers=operator.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["max_duration_minutes"] == service.break_glass_max_minutes(
        service.UserRole.operator
    )

    host.guild.status = CommunityStatus.suspended.value
    session.add(host.guild)
    await session.commit()
    mine = await client.get(f"{GRANTS}?mine=true", headers=support.headers)
    assert mine.status_code == 200, mine.text
    rows = [g for g in mine.json()["items"] if g["community_id"] == host.guild.id]
    assert rows and rows[0]["community_status"] == "suspended"


async def test_a_grant_reaches_content_and_never_authors_or_shares_it(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A read grant exposes the guild's initiatives/projects in the list
    endpoints — not just RLS, but the app-layer membership filters too (the
    'empty guild' bug).

    A scoped read_write grant edits *existing* content only. Authoring a new
    top-level tool is an initiative-role permission a grantee never holds, so
    the initiative's ``can.create`` is empty (the UI keys its create
    affordances on these flags) while view flags stay on — and an actual create
    attempt is denied. That holds for a tier that holds ``data.bypass`` and one
    that does not. A read_write grant carries content read/write, so managing
    a tool's members is answered as a plain 403 with the tool's own code.
    """
    host = await acting_user(
        "owner", guild_role=CommunityRole.admin, initiative=True, project=True
    )
    reader = await acting_user("support")
    await create_access_grant(session, user=reader.user, guild=host.guild)

    headers = reader.headers
    initiatives = await client.get(host.g("/initiatives"), headers=headers)
    assert initiatives.status_code == 200, initiatives.text
    assert any(i["id"] == host.initiative.id for i in initiatives.json()["items"])

    projects = await client.get(host.g("/projects"), headers=headers)
    assert projects.status_code == 200, projects.text
    body = projects.json()
    items = body["items"] if isinstance(body, dict) and "items" in body else body
    assert any(p["id"] == host.project.id for p in items)

    # Initiative tool views: a grantee has no membership row, and reads them
    # read-only, never as a manager.
    initiative = await client.get(
        host.g(f"/initiatives/{host.initiative.id}"), headers=headers
    )
    assert initiative.status_code == 200, initiative.text
    assert initiative.json()["can"]["manage"] is False
    assert initiative.json()["can"]["create"] == []

    members = await client.get(
        host.g(f"/initiatives/{host.initiative.id}/members"), headers=headers
    )
    assert members.status_code == 200, members.text

    events = await client.get(
        host.g("/calendar-entries"),
        params={
            "start_after": "2026-01-01T00:00:00Z",
            "start_before": "2026-02-01T00:00:00Z",
        },
        headers=headers,
    )
    assert events.status_code == 200, events.text

    # Recording an open answers rather than faulting: a grantee's own view
    # is simply not persisted.
    viewed = await client.put(
        host.g(f"/personal-items/view/project/{host.project.id}"), headers=headers
    )
    assert viewed.status_code == 200, viewed.text

    writers = {}
    for tier in ("support", "operator"):
        grantee = writers[tier] = await acting_user(tier)
        await create_access_grant(
            session, user=grantee.user, guild=host.guild, access_level="read_write"
        )
        initiative = await client.get(
            host.g(f"/initiatives/{host.initiative.id}"), headers=grantee.headers
        )
        assert initiative.status_code == 200, (tier, initiative.text)
        can = initiative.json()["can"]
        assert can["manage"] is False, tier
        assert can["create"] == [], f"a scoped read_write grant must not author: {tier}"
        # View access is unaffected — core tools stay visible.
        assert {Tool.project, Tool.file} <= set(can["view"]), tier

        created = await client.post(
            host.g("/projects"),
            headers=grantee.headers,
            json={"name": "Grantee Project", "initiative_id": host.initiative.id},
        )
        assert created.status_code == 403, (tier, created.text)

    for tool, path, make in (
        (Tool.project, "projects", create_project),
        (Tool.wiki, "wikis", create_wiki),
    ):
        resource = await make(session, host.initiative, host.user)
        resp = await client.put(
            host.g(f"/{path}/{resource.id}/grants"),
            json=[{"user_id": reader.user.id, "level": "write"}],
            headers=writers["support"].headers,
        )
        assert resp.status_code == 403, (tool, resp.text)
        assert resp.json() == refusal_body(tool.grant_cannot_manage_members()), tool


async def test_a_grant_past_its_window_is_marked_expired(
    session: AsyncSession, acting_user, capfd
):
    """Liveness is computed, so nothing breaks while the row still says
    approved — but nothing records the grant ending either. The sweep marks it
    and says so, once, and leaves a grant still inside its window alone."""
    from app.core.audit_events import AuditEventType
    from app.testing.audit import emitted

    host = await acting_user(guild_role=CommunityRole.admin)
    other_host = await acting_user(guild_role=CommunityRole.admin)
    grantee = await acting_user("support")
    lapsed = await create_access_grant(
        session,
        user=grantee.user,
        guild=host.guild,
        approved_by_id=host.user.id,
        expires_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    live = await create_access_grant(session, user=grantee.user, guild=other_host.guild)
    # A grant that ended some other way already has its ending recorded.
    revoked = await create_access_grant(
        session,
        user=grantee.user,
        guild=(await acting_user(guild_role=CommunityRole.admin)).guild,
        status="revoked",
        expires_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    capfd.readouterr()

    assert await service.expire_due(session) == 1
    await session.commit()
    assert await service.expire_due(session) == 0
    await session.commit()

    await session.refresh(lapsed)
    await session.refresh(live)
    await session.refresh(revoked)
    assert lapsed.status == "expired"
    assert live.status == "approved"
    assert revoked.status == "revoked"
    decided = emitted(capfd, AuditEventType.ACCESS_GRANT_DECIDED)
    assert [(e["target"]["id"], e["detail"]["decision"]) for e in decided] == [
        (lapsed.id, "expired")
    ]
    assert decided[0]["detail"]["break_glass"] is False
    assert decided[0]["actor_user_id"] is None
