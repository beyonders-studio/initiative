"""What a community makes of the groups its provider asserts.

The other half of a connection, and under test as such: a rule only exists for
a provider the community already counts as its own, and it says where the
people carrying one group land.
"""

import json

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.messages import AuthProviderMessages, SettingsMessages
from app.models.platform.guild import CommunityRole
from app.models.tenant.claim_rule_initiative import ClaimRuleInitiative
from app.testing import emitted, guild_of
from app.testing.factories import (
    create_auth_provider,
    create_guild,
    create_guild_membership,
    create_guild_provider_connection,
    create_initiative,
    create_user,
    get_auth_headers,
    guild_administration,
)
from app.testing.schema_harness import route_session_to_guild


async def _seat(session: AsyncSession):
    """A community with somebody in the seat that decides who may enter."""
    admin = await create_user(session)
    guild = await create_guild(session, creator=admin)
    await create_guild_membership(
        session, user=admin, guild=guild, role=CommunityRole.superadmin
    )
    return admin, guild


def _base(guild_id: int) -> str:
    return f"/api/v1/communities/{guild_id}/auth/rules"


async def _connected(session: AsyncSession, guild, **provider_kwargs):
    provider = await create_auth_provider(session, **provider_kwargs)
    await create_guild_provider_connection(session, guild=guild, provider=provider)
    return provider


async def _a_role(session: AsyncSession, initiative) -> tuple[int, str]:
    """One of an initiative's roles, as plain values — its roles live in its
    own guild's schema, which the session has to be routed into to read."""
    from sqlmodel import select

    from app.models.tenant.initiative import InitiativeRoleModel

    await route_session_to_guild(session, guild_of(initiative))
    row = (
        await session.exec(
            select(InitiativeRoleModel)
            .where(InitiativeRoleModel.initiative_id == initiative.id)
            .order_by(InitiativeRoleModel.id)
        )
    ).first()
    assert row is not None and row.id is not None
    return row.id, row.display_name


async def test_the_seat_writes_reads_changes_and_removes_a_rule(
    client: AsyncClient, session: AsyncSession, capfd
):
    """The rule's creation and removal are recorded against the community, as
    written from its own surface, never copying the group it reads.

    A rule needs the provider to be one of ours: saying what a provider's
    groups mean is the same sentence as saying its people are yours, so there
    is no writing one without the other. One group lands in one place, and a
    rule hands out no seat that decides who may enter. An ordinary admin reads
    but does not write, and a member sees none of it. A rule naming another
    community is indistinguishable from one that does not exist, on every
    verb. Without the operator's grant the surface gives the same 404 the rest
    of the guild auth surface does."""
    admin, guild = await _seat(session)
    provider = await _connected(
        session, guild, slug="entra", display_name="Entra", role_claim_path="groups"
    )
    headers = get_auth_headers(admin)
    admin_id, guild_id, provider_id = admin.id, guild.id, provider.id
    capfd.readouterr()

    created = await client.post(
        _base(guild_id),
        headers=headers,
        json={
            "provider_id": provider_id,
            "claim_value": "eng-platform",
            "community_role": "member",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["claim_value"] == "eng-platform"
    assert body["provider_display_name"] == "Entra"
    assert body["initiative_id"] is None
    born = emitted(capfd, AuditEventType.CLAIM_RULE_CREATED)
    target = {"type": "claim_rule", "id": body["id"]}
    assert [(r["actor_user_id"], r["guild_id"], r["target"]) for r in born] == [
        (admin_id, guild_id, target)
    ]
    assert born[0]["detail"]["via"] == "guild"
    assert born[0]["detail"]["values"]["provider_id"] == {
        "from": None,
        "to": provider_id,
    }
    assert "eng-platform" not in json.dumps(born)

    listed = await client.get(_base(guild_id), headers=headers)
    assert listed.status_code == 200, listed.text
    assert [r["claim_value"] for r in listed.json()["rules"]] == ["eng-platform"]
    # The operator told this provider where groups live, so a rule against it
    # can match something.
    assert listed.json()["reporting_provider_ids"] == [provider_id]

    # Changed in place: the group it reads and the standing it gives.
    changed = await client.patch(
        f"{_base(guild_id)}/{body['id']}",
        headers=headers,
        json={"claim_value": " eng-core ", "community_role": "admin"},
    )
    assert changed.status_code == 200, changed.text
    assert (changed.json()["claim_value"], changed.json()["community_role"]) == (
        "eng-core",
        "admin",
    )
    seat_role = await client.patch(
        f"{_base(guild_id)}/{body['id']}",
        headers=headers,
        json={"community_role": "superadmin"},
    )
    assert seat_role.status_code == 400, seat_role.text
    capfd.readouterr()

    removed = await client.delete(f"{_base(guild_id)}/{body['id']}", headers=headers)
    assert removed.status_code == 204, removed.text
    gone = emitted(capfd, AuditEventType.CLAIM_RULE_DELETED)
    assert [
        (r["actor_user_id"], r["guild_id"], r["target"], r["detail"]["via"])
        for r in gone
    ] == [(admin_id, guild_id, target, "guild")]
    after = await client.get(_base(guild_id), headers=headers)
    assert after.json()["rules"] == []

    stranger = await create_auth_provider(session, slug="someone-elses")
    staff = {"provider_id": stranger.id, "claim_value": "staff"}
    refused = await client.post(_base(guild_id), headers=headers, json=staff)
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == AuthProviderMessages.RULE_PROVIDER_NOT_CONNECTED
    await create_guild_provider_connection(session, guild=guild, provider=stranger)
    accepted = await client.post(_base(guild_id), headers=headers, json=staff)
    assert accepted.status_code == 201, accepted.text
    again = await client.post(_base(guild_id), headers=headers, json=staff)
    assert again.status_code == 409, again.text
    assert again.json()["detail"] == AuthProviderMessages.RULE_EXISTS

    seat = await client.post(
        _base(guild_id),
        headers=headers,
        json={
            "provider_id": provider_id,
            "claim_value": "doorkeepers",
            "community_role": "superadmin",
        },
    )
    assert seat.status_code == 400, seat.text
    assert seat.json()["detail"] == SettingsMessages.INVALID_GUILD_ROLE

    ordinary = await create_user(session)
    await create_guild_membership(
        session, user=ordinary, guild=guild, role=CommunityRole.admin
    )
    ordinary_headers = get_auth_headers(ordinary)
    assert (
        await client.get(_base(guild_id), headers=ordinary_headers)
    ).status_code == 200
    refused = await client.post(
        _base(guild_id),
        headers=ordinary_headers,
        json={"provider_id": provider_id, "claim_value": "crew"},
    )
    assert refused.status_code == 403, refused.text

    member = await create_user(session)
    await create_guild_membership(
        session, user=member, guild=guild, role=CommunityRole.member
    )
    listed = await client.get(_base(guild_id), headers=get_auth_headers(member))
    assert listed.status_code == 403, listed.text

    other_admin, other = await _seat(session)
    other_provider = await _connected(session, other)
    created = await client.post(
        _base(other.id),
        headers=get_auth_headers(other_admin),
        json={"provider_id": other_provider.id, "claim_value": "staff"},
    )
    assert created.status_code == 201, created.text
    theirs = created.json()["id"]
    ours = (await client.get(_base(guild_id), headers=headers)).json()["rules"]
    assert theirs not in {r["id"] for r in ours}
    changed = await client.patch(
        f"{_base(guild_id)}/{theirs}", headers=headers, json={"claim_value": "mine"}
    )
    assert changed.status_code == 404, changed.text
    removed = await client.delete(f"{_base(guild_id)}/{theirs}", headers=headers)
    assert removed.status_code == 404, removed.text

    await guild_administration(session, guild, auth_options=[])
    listed = await client.get(_base(guild_id), headers=headers)
    assert listed.status_code == 404, listed.text


async def test_a_rule_can_place_somebody_in_this_communitys_initiative(
    client: AsyncClient, session: AsyncSession
):
    """An initiative rule names both the initiative and its role, or neither,
    and reaches only this community's own initiatives. The same group into the
    same initiative is the same rule; into the community alone it is another.
    Its initiative is kept in the community's schema and goes with it."""
    admin, guild = await _seat(session)
    provider = await _connected(session, guild, role_claim_path="groups")
    guild_id, provider_id = guild.id, provider.id
    headers = get_auth_headers(admin)
    elsewhere_admin, elsewhere = await _seat(session)
    theirs = await create_initiative(session, guild=elsewhere, creator=elsewhere_admin)
    theirs_id = theirs.id
    theirs_role_id, _ = await _a_role(session, theirs)

    # Before this community has an initiative of its own: the ids are each
    # community's, so the other's would otherwise name one here.
    refused = await client.post(
        _base(guild_id),
        headers=headers,
        json={
            "provider_id": provider_id,
            "claim_value": "design",
            "initiative_id": theirs_id,
            "initiative_role_id": theirs_role_id,
        },
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == SettingsMessages.INITIATIVE_WRONG_GUILD

    initiative = await create_initiative(session, guild=guild, creator=admin)
    initiative_id, initiative_name = initiative.id, initiative.name
    role_id, role_name = await _a_role(session, initiative)
    refused = await client.post(
        _base(guild_id),
        headers=headers,
        json={
            "provider_id": provider_id,
            "claim_value": "design",
            "initiative_id": initiative_id,
        },
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == SettingsMessages.INITIATIVE_FIELDS_REQUIRED

    rule = {
        "provider_id": provider_id,
        "claim_value": "design",
        "community_role": "member",
        "initiative_id": initiative_id,
        "initiative_role_id": role_id,
    }
    created = await client.post(_base(guild_id), headers=headers, json=rule)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["initiative_id"] == initiative_id
    assert body["initiative_name"] == initiative_name
    assert body["initiative_role_name"] == role_name
    listed = (await client.get(_base(guild_id), headers=headers)).json()["rules"]
    assert [(r["initiative_id"], r["initiative_role_id"]) for r in listed] == [
        (initiative_id, role_id)
    ]

    again = await client.post(_base(guild_id), headers=headers, json=rule)
    assert again.status_code == 409, again.text
    assert again.json()["detail"] == AuthProviderMessages.RULE_EXISTS
    community_only = {
        key: rule[key] for key in ("provider_id", "claim_value", "community_role")
    }
    assert (
        await client.post(_base(guild_id), headers=headers, json=community_only)
    ).status_code == 201

    removed = await client.delete(f"{_base(guild_id)}/{body['id']}", headers=headers)
    assert removed.status_code == 204, removed.text
    await route_session_to_guild(session, guild_id)
    assert await session.get(ClaimRuleInitiative, (body["id"], 0)) is None
