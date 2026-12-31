"""Asking for a community's audit log export."""

from datetime import UTC, datetime, timedelta

import pytest

from app.core.audit_events import AuditEventType
from app.core.config import settings
from app.core.rules import SetBy
from app.models.platform.guild import CommunityRole
from app.services.platform import rules
from app.testing import create_access_grant
from app.testing.audit import emitted


def _url(guild) -> str:
    return f"/api/v1/communities/{guild.id}/audit-export"


def _body(**over) -> dict:
    now = datetime.now(UTC)
    return {
        "starts_at": (now - timedelta(days=30)).isoformat(),
        "ends_at": (now + timedelta(days=1)).isoformat(),
        "format": "jsonl",
        **over,
    }


async def _plan(session, guild, included: bool) -> None:
    await rules.put(
        session,
        "audit_export",
        included,
        guild_id=guild.id,
        set_by=SetBy.deployment,
    )


@pytest.fixture
async def seat(acting_user, session, monkeypatch):
    """A superadmin of a community whose plan includes the export."""
    monkeypatch.setattr(settings, "AUDIT_EXPORT_ENABLED", True)
    actor = await acting_user(guild_role=CommunityRole.superadmin)
    actor.guild.created_at = datetime.now(UTC) - timedelta(days=10)
    session.add(actor.guild)
    await _plan(session, actor.guild, True)
    await session.commit()
    return actor


async def test_a_superadmin_asks_for_one_export_at_a_time(client, seat, capfd):
    url = _url(seat.guild)
    before = (await client.get(url, headers=seat.headers)).json()
    assert (before["offered"], before["included"], before["latest"]) == (
        True,
        True,
        None,
    )

    capfd.readouterr()
    asked = await client.post(url, json=_body(), headers=seat.headers)
    assert asked.status_code == 201, asked.text
    export = asked.json()
    assert (export["status"], export["format"]) == ("pending", "jsonl")
    # Held to when the community has existed.
    starts, ends = (
        datetime.fromisoformat(export[key]) for key in ("starts_at", "ends_at")
    )
    assert ends <= datetime.now(UTC)
    assert timedelta(days=9) < ends - starts < timedelta(days=11)
    (line,) = emitted(capfd, AuditEventType.AUDIT_EXPORT_REQUESTED)
    assert (line["guild_id"], line["actor_user_id"]) == (seat.guild.id, seat.user.id)
    assert line["detail"]["export_id"] == export["id"]

    again = await client.post(url, json=_body(), headers=seat.headers)
    assert again.status_code == 409
    assert again.json()["code"] == "AUDIT_EXPORT_IN_PROGRESS"
    after = (await client.get(url, headers=seat.headers)).json()
    assert after["latest"]["id"] == export["id"]


async def test_who_may_not_ask(client, session, seat, acting_user, monkeypatch):
    url = _url(seat.guild)

    async def refused(actor, body=None) -> tuple[int, str]:
        answer = await client.post(url, json=body or _body(), headers=actor.headers)
        return answer.status_code, answer.json()["code"]

    admin = await acting_user(guild_role=CommunityRole.admin, guild=seat.guild)
    assert (await refused(admin))[0] == 403
    assert (await client.get(url, headers=admin.headers)).status_code == 403

    # Staff lent the seat, with the content grant that lets them change it.
    staff = await acting_user("support")
    for purpose, level in (("settings", "superadmin"), ("content", "read_write")):
        await create_access_grant(
            session,
            user=staff.user,
            guild=seat.guild,
            purpose=purpose,
            access_level=level,
        )
    assert await refused(staff) == (403, "COMMUNITY_SUPERADMIN_REQUIRED")

    late = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    assert await refused(seat, _body(starts_at=late)) == (
        422,
        "AUDIT_EXPORT_RANGE_INVALID",
    )
    await _plan(session, seat.guild, False)
    await session.commit()
    assert await refused(seat) == (403, "AUDIT_EXPORT_NOT_IN_PLAN")
    monkeypatch.setattr(settings, "AUDIT_EXPORT_ENABLED", False)
    assert await refused(seat) == (404, "AUDIT_EXPORT_NOT_OFFERED")
