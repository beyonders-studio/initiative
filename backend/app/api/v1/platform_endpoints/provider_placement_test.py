"""The platform's sign-in placement rules, written on a provider."""

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.guild import CommunityRole
from app.models.platform.oidc_claim_mapping import ClaimRuleAuthor, OIDCClaimMapping
from app.models.platform.user import UserRole
from app.models.tenant.claim_rule_initiative import ClaimRuleInitiative
from app.services.platform import rules
from app.services.tenant.initiatives import get_role_by_name
from app.testing import emitted
from app.testing.factories import (
    create_auth_provider,
    create_guild,
    create_guild_membership,
    create_guild_provider_connection,
    create_initiative,
    create_user,
    get_auth_headers,
)
from app.testing.schema_harness import route_session_to_guild

BASE = "/api/v1/settings/placement"


async def _versions(session: AsyncSession, rule_id: int) -> list[int]:
    """The versions a rule has rows for in the community's schema."""
    session.expunge_all()
    return list(
        (
            await session.exec(
                select(ClaimRuleInitiative.version)
                .where(ClaimRuleInitiative.rule_id == rule_id)
                .order_by(ClaimRuleInitiative.version)
            )
        ).all()
    )


async def _headers(session: AsyncSession, role: UserRole) -> dict[str, str]:
    return get_auth_headers(await create_user(session, role=role))


async def _accepting(session: AsyncSession, *, accepts: bool = True):
    """A provider and a community whose connection to it says whether the
    platform's rules may place people there."""
    owner = await create_user(session)
    guild = await create_guild(session, creator=owner, name="Engineering")
    provider = await create_auth_provider(session, slug="corp")
    await create_guild_provider_connection(
        session, guild=guild, provider=provider, accepts_provider_placement=accepts
    )
    return owner, guild, provider


async def test_an_operator_writes_a_rule_for_a_community_that_accepts(
    client: AsyncClient, session: AsyncSession
):
    """Placement is for operators and owners. A rule matches a group, a
    directory or both, and needs one of them; a directory rule needs no group.
    The community sees a rule written for it, read-only, beside its own, and
    changes it through neither of its own routes."""
    owner, guild, provider = await _accepting(session)
    guild_id, provider_id = guild.id, provider.id
    await create_guild_membership(
        session, user=owner, guild=guild, role=CommunityRole.superadmin
    )
    seat = get_auth_headers(owner)
    headers = await _headers(session, UserRole.operator)

    member = await _headers(session, UserRole.member)
    assert (await client.get(f"{BASE}/", headers=member)).status_code == 403

    for match, code in (
        ({}, "AUTH_PROVIDER_RULE_NEEDS_A_MATCH"),
        ({"scope_claim": "idp"}, "AUTH_PROVIDER_RULE_SCOPE_HALF_SET"),
    ):
        response = await client.post(
            f"{BASE}/rules",
            headers=headers,
            json={"provider_id": provider_id, "community_id": guild_id, **match},
        )
        assert response.status_code == 422, match
        assert response.json()["code"] == code, match

    response = await client.post(
        f"{BASE}/rules",
        headers=headers,
        json={
            "provider_id": provider_id,
            "claim_value": " eng ",
            "community_id": guild_id,
            "community_role": "admin",
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    rule_id = body["id"]
    assert body["claim_value"] == "eng"
    assert body["community_name"] == "Engineering"
    assert body["applies"] is True
    row = await session.get(OIDCClaimMapping, rule_id)
    assert row is not None and row.author == ClaimRuleAuthor.provider

    listed = (await client.get(f"{BASE}/", headers=headers)).json()
    assert [rule["id"] for rule in listed["rules"]] == [rule_id]
    assert listed["placement_everywhere"] is False

    community_rules = f"/api/v1/communities/{guild_id}/auth/rules"
    seen = await client.get(community_rules, headers=seat)
    assert seen.status_code == 200, seen.text
    seen_body = seen.json()
    assert seen_body["rules"] == []
    assert [rule["id"] for rule in seen_body["provider_rules"]] == [rule_id]
    assert seen_body["provider_rules"][0]["applies"] is True

    removed = await client.delete(f"{community_rules}/{rule_id}", headers=seat)
    assert removed.status_code == 404
    session.expunge_all()
    assert (
        await session.exec(
            select(OIDCClaimMapping).where(OIDCClaimMapping.id == rule_id)
        )
    ).one_or_none() is not None

    response = await client.post(
        f"{BASE}/rules",
        headers=headers,
        json={
            "provider_id": provider_id,
            "community_id": guild_id,
            "scope_claim": "idp",
            "scope_value": "acme-adfs",
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["claim_value"] is None


async def test_a_community_that_has_not_accepted_is_refused_until_everywhere(
    client: AsyncClient, session: AsyncSession, capfd
):
    """The switch is the owner's, and turning it on is recorded."""
    _, guild, provider = await _accepting(session, accepts=False)
    operator = await _headers(session, UserRole.operator)
    owner = await _headers(session, UserRole.owner)
    rule = {"provider_id": provider.id, "claim_value": "eng", "community_id": guild.id}

    refused = await client.post(f"{BASE}/rules", headers=operator, json=rule)
    assert refused.status_code == 400
    assert refused.json()["code"] == "AUTH_PROVIDER_PLACEMENT_NOT_ACCEPTED"

    assert (
        await client.put(f"{BASE}/everywhere", headers=operator, json={"enabled": True})
    ).status_code == 403
    capfd.readouterr()
    turned_on = await client.put(
        f"{BASE}/everywhere", headers=owner, json={"enabled": True}
    )
    assert turned_on.status_code == 200, turned_on.text
    assert (await rules.platform_values(session))["provider_placement_everywhere"]
    records = [
        row
        for row in emitted(capfd)
        if row["event_type"] == "platform.provider_placement_everywhere_changed"
    ]
    assert len(records) == 1
    assert records[0]["detail"] == {"from": False, "to": True}

    written = await client.post(f"{BASE}/rules", headers=operator, json=rule)
    assert written.status_code == 201, written.text
    assert written.json()["applies"] is True


async def test_the_initiative_picker_reads_a_placeable_community_only(
    client: AsyncClient, session: AsyncSession
):
    """The community search says which communities accept, and the picker
    reads only those."""
    owner, guild, provider = await _accepting(session)
    initiative = await create_initiative(session, guild, owner, name="Roadmap")
    pm_role = await get_role_by_name(
        session, initiative_id=initiative.id, role_name="project_manager"
    )
    closed = await create_guild(session, creator=owner, name="Engine room")
    headers = await _headers(session, UserRole.operator)

    searched = await client.get(
        f"{BASE}/communities",
        headers=headers,
        params={"provider_id": provider.id, "search": "engine"},
    )
    assert searched.status_code == 200, searched.text
    assert {row["name"]: row["placeable"] for row in searched.json()["items"]} == {
        "Engine room": False,
        "Engineering": True,
    }

    listed = await client.get(
        f"{BASE}/providers/{provider.id}/communities/{guild.id}/initiatives",
        headers=headers,
    )
    assert listed.status_code == 200, listed.text
    roadmap = next(row for row in listed.json()["items"] if row["name"] == "Roadmap")
    assert pm_role.id in {role["id"] for role in roadmap["roles"]}

    refused = await client.get(
        f"{BASE}/providers/{provider.id}/communities/{closed.id}/initiatives",
        headers=headers,
    )
    assert refused.status_code == 404

    placed = await client.post(
        f"{BASE}/rules",
        headers=headers,
        json={
            "provider_id": provider.id,
            "claim_value": "leads",
            "community_id": guild.id,
            "initiative_id": initiative.id,
            "initiative_role_id": pm_role.id,
        },
    )
    assert placed.status_code == 201, placed.text
    assert placed.json()["initiative_name"] == "Roadmap"
    rule_id = placed.json()["id"]
    listed = (await client.get(f"{BASE}/", headers=headers)).json()["rules"]
    assert [(r["initiative_id"], r["initiative_role_id"]) for r in listed] == [
        (initiative.id, pm_role.id)
    ]

    # Placing in the community alone drops the initiative from its schema.
    moved = await client.patch(
        f"{BASE}/rules/{rule_id}",
        headers=headers,
        json={"initiative_id": None, "initiative_role_id": None},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["initiative_id"] is None
    await route_session_to_guild(session, guild.id)
    assert await _versions(session, rule_id) == []

    # Placing it again writes its next version, which the rule names once
    # committed with its claims; changing only what it matches writes none.
    again = await client.patch(
        f"{BASE}/rules/{rule_id}",
        headers=headers,
        json={"initiative_id": initiative.id, "initiative_role_id": pm_role.id},
    )
    assert again.json()["initiative_role_id"] == pm_role.id
    assert await _versions(session, rule_id) == [1]
    renamed = await client.patch(
        f"{BASE}/rules/{rule_id}", headers=headers, json={"claim_value": "chiefs"}
    )
    assert renamed.json()["initiative_role_id"] == pm_role.id
    assert await _versions(session, rule_id) == [1]

    # Moving it keeps the version before, for a sign-in that read the rule
    # just before, and drops the older ones.
    member_role = await get_role_by_name(
        session, initiative_id=initiative.id, role_name="member"
    )
    for role in (member_role, pm_role):
        moved = await client.patch(
            f"{BASE}/rules/{rule_id}",
            headers=headers,
            json={"initiative_role_id": role.id},
        )
        assert moved.json()["initiative_role_id"] == role.id
    assert await _versions(session, rule_id) == [2, 3]
    rule = await session.get(OIDCClaimMapping, rule_id)
    assert rule is not None and rule.placement_version == 3

    # And deleting a rule that places in one drops it too.
    removed = await client.delete(f"{BASE}/rules/{rule_id}", headers=headers)
    assert removed.status_code == 204, removed.text
    assert await _versions(session, rule_id) == []


async def test_the_page_lists_every_community_waiting_for_an_answer(
    client: AsyncClient, session: AsyncSession
):
    owner = await create_user(session)
    asking = await create_guild(session, creator=owner, name="Asking")
    answered = await create_guild(session, creator=owner, name="Answered")
    provider = await create_auth_provider(session, slug="google")
    waiting = await create_guild_provider_connection(
        session,
        guild=asking,
        provider=provider,
        auto_join=True,
        narrowing_approved_at=None,
    )
    await create_guild_provider_connection(session, guild=answered, provider=provider)
    headers = await _headers(session, UserRole.operator)

    listed = await client.get(f"{BASE}/requests", headers=headers)

    assert listed.status_code == 200, listed.text
    assert [
        (row["community_name"], row["connection_id"]) for row in listed.json()["items"]
    ] == [("Asking", waiting.id)]

    agreed = await client.put(
        f"/api/v1/settings/communities/{asking.id}/narrowings/{waiting.id}",
        headers=headers,
        json={"agreed": True},
    )
    assert agreed.status_code == 200, agreed.text
    assert (await client.get(f"{BASE}/requests", headers=headers)).json()["items"] == []
