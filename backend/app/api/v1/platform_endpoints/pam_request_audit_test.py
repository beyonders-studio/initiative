"""What somebody did with a grant, not just that they held one.

The grant itself is recorded when it is issued. These pin the other half: one
line per request served through it, so "an operator held this community for an
hour" and "an operator opened four hundred files" read differently.
"""

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.models.platform.guild import CommunityRole
from app.testing import create_guild, emitted

PAM = AuditEventType.PAM_REQUEST


async def test_each_request_through_a_grant_is_written_down(
    client: AsyncClient, session: AsyncSession, acting_user, capfd
):
    """One line per request, naming the grant that served it: which grant, at
    what level, and whether somebody let themselves in. A grantee reaching past
    what the grant allows is recorded with what it was refused, and a request
    that reached nothing is still part of the window's record. A member
    reaching their own community is not recorded: this log is about
    privileged access."""
    a = await acting_user("operator")
    guild = await create_guild(session)
    member = await acting_user(
        guild_role=CommunityRole.admin, guild=guild, initiative=True
    )
    issued = await client.post(
        "/api/v1/access-grants/break-glass",
        json={"community_id": guild.id, "reason": "prod incident #42"},
        headers=a.headers,
    )
    assert issued.status_code == 201, issued.text
    capfd.readouterr()

    reached = await client.get(f"/api/v1/c/{guild.id}/initiatives/", headers=a.headers)
    assert reached.status_code == 200, reached.text

    (line,) = emitted(capfd, PAM)
    assert line["actor_user_id"] == a.user.id
    assert line["guild_id"] == guild.id
    assert line["tier"] == 1
    assert line["category"] == "authorization"
    # The reach is recorded; what a request changed is its own event.
    assert line["is_write"] is False
    assert line["detail"] == {
        "method": "GET",
        "route": "/api/v1/c/{community_id}/initiatives/",
        "status": 200,
        "reached": {"community_id": guild.id},
    }
    context = line["context"]
    assert context["grant_id"] is not None
    assert context["access_level"] == "read_write"
    assert context["settings_grant_id"] is not None
    assert context["settings_level"] == "superadmin"
    assert context["break_glass"] is True
    assert context["request_id"]

    refused = await client.post(
        f"/api/v1/c/{guild.id}/initiatives/",
        json={"name": "Not mine to make"},
        headers=a.headers,
    )
    assert refused.status_code >= 400
    (line,) = emitted(capfd, PAM)
    assert line["detail"]["method"] == "POST"
    assert line["detail"]["status"] == refused.status_code

    missing = await client.get(
        f"/api/v1/c/{guild.id}/initiatives/9999", headers=a.headers
    )
    assert missing.status_code == 404
    (line,) = emitted(capfd, PAM)
    assert line["detail"]["status"] == 404
    assert line["detail"]["reached"] == {
        "community_id": guild.id,
        "initiative_id": 9999,
    }

    reached = await client.get(
        f"/api/v1/c/{guild.id}/initiatives/", headers=member.headers
    )
    assert reached.status_code == 200
    assert emitted(capfd, PAM) == []
