"""The platform's sign-in placement rules, per provider.

Operators and owners (``communities.manage``) write the rules; whether they apply
to every community is an owner's call (``config.manage``). Everything runs on
the system engine, and the logic lives in
``app.services.platform.provider_placement``.
"""

from fastapi import APIRouter, Query, status

from app.api.deps import CommunityIdPath, SystemSessionDep
from app.api.refusals import refuses
from app.api.v1.platform_endpoints.operator import ConfigManageDep, GuildsManageDep
from app.core.messages import AuthProviderMessages, GuildMessages, SettingsMessages
from app.schemas.platform.settings import (
    CommunityNarrowingPending,
    PlacementCommunityRead,
    PlacementEverywhereUpdate,
    PlacementInitiativeRead,
    ProviderPlacementResponse,
    ProviderPlacementRuleCreate,
    ProviderPlacementRuleRead,
    ProviderPlacementRuleUpdate,
)
from app.schemas.query import ItemList
from app.services.auth import narrowing_review
from app.services.platform import provider_placement

router = APIRouter()


@router.get("", response_model=ProviderPlacementResponse)
async def list_provider_placement(
    session: SystemSessionDep,
    _operator: GuildsManageDep,
) -> ProviderPlacementResponse:
    """Every provider, its rules, and whether rules apply everywhere."""
    return await provider_placement.list_rules(session)


@router.get("/requests", response_model=ItemList[CommunityNarrowingPending])
async def list_placement_requests(
    session: SystemSessionDep,
    _operator: GuildsManageDep,
) -> ItemList[CommunityNarrowingPending]:
    """Communities waiting for somebody to agree that the domain or tenant
    they named is theirs. Answered on the community's own narrowing route."""
    return ItemList(items=await narrowing_review.unanswered(session))


@router.put("/everywhere", response_model=PlacementEverywhereUpdate)
async def set_provider_placement_everywhere(
    payload: PlacementEverywhereUpdate,
    session: SystemSessionDep,
    owner: ConfigManageDep,
) -> PlacementEverywhereUpdate:
    """Apply provider rules to every community they name, or only to the ones
    that accepted them. Recorded on every change."""
    enabled = await provider_placement.set_placement_everywhere(
        session, enabled=payload.enabled, actor_user_id=owner.id
    )
    return PlacementEverywhereUpdate(enabled=enabled)


@router.get(
    "/communities",
    response_model=ItemList[PlacementCommunityRead],
    responses=refuses({404: [AuthProviderMessages.NOT_FOUND]}),
)
async def list_placement_communities(
    session: SystemSessionDep,
    _operator: GuildsManageDep,
    provider_id: int,
    search: str | None = Query(default=None, max_length=100),
) -> ItemList[PlacementCommunityRead]:
    """Communities a rule for this provider may name, by name."""
    return ItemList(
        items=await provider_placement.list_communities(
            session, provider_id=provider_id, query=search
        )
    )


@router.get(
    "/providers/{provider_id}/communities/{community_id}/initiatives",
    response_model=ItemList[PlacementInitiativeRead],
    responses=refuses(
        {
            404: [
                AuthProviderMessages.NOT_FOUND,
                AuthProviderMessages.PLACEMENT_NOT_ACCEPTED,
                GuildMessages.COMMUNITY_NOT_FOUND,
            ]
        }
    ),
)
async def list_placement_targets(
    provider_id: int,
    guild_id: CommunityIdPath,
    session: SystemSessionDep,
    _operator: GuildsManageDep,
) -> ItemList[PlacementInitiativeRead]:
    """The initiatives and roles a rule for this community may place people
    in, for a community this provider's rules apply to."""
    return ItemList(
        items=await provider_placement.list_targets(
            session, provider_id=provider_id, guild_id=guild_id
        )
    )


@router.post(
    "/rules",
    response_model=ProviderPlacementRuleRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                AuthProviderMessages.PLACEMENT_NOT_ACCEPTED,
                SettingsMessages.INITIATIVE_FIELDS_REQUIRED,
                SettingsMessages.INITIATIVE_WRONG_GUILD,
                SettingsMessages.INVALID_GUILD_ROLE,
            ],
            404: [AuthProviderMessages.NOT_FOUND, GuildMessages.COMMUNITY_NOT_FOUND],
            409: [AuthProviderMessages.RULE_EXISTS],
            422: [
                AuthProviderMessages.RULE_NEEDS_A_MATCH,
                AuthProviderMessages.RULE_SCOPE_HALF_SET,
            ],
        }
    ),
)
async def create_provider_placement_rule(
    payload: ProviderPlacementRuleCreate,
    session: SystemSessionDep,
    operator: GuildsManageDep,
) -> ProviderPlacementRuleRead:
    """Add a rule that puts the people a sign-in provider describes into a
    community, and into one of its initiatives where it names one."""
    return await provider_placement.create_rule(
        session, payload=payload, actor_user_id=operator.id
    )


@router.patch(
    "/rules/{rule_id}",
    response_model=ProviderPlacementRuleRead,
    responses=refuses(
        {
            400: [
                AuthProviderMessages.PLACEMENT_NOT_ACCEPTED,
                SettingsMessages.INITIATIVE_FIELDS_REQUIRED,
                SettingsMessages.INITIATIVE_WRONG_GUILD,
                SettingsMessages.INVALID_GUILD_ROLE,
            ],
            404: [AuthProviderMessages.RULE_NOT_FOUND],
            409: [AuthProviderMessages.RULE_EXISTS],
            422: [
                AuthProviderMessages.RULE_NEEDS_A_MATCH,
                AuthProviderMessages.RULE_SCOPE_HALF_SET,
            ],
        }
    ),
)
async def update_provider_placement_rule(
    rule_id: int,
    payload: ProviderPlacementRuleUpdate,
    session: SystemSessionDep,
    operator: GuildsManageDep,
) -> ProviderPlacementRuleRead:
    """Change a placement rule. A field left out stays as it is."""
    return await provider_placement.update_rule(
        session, rule_id=rule_id, payload=payload, actor_user_id=operator.id
    )


@router.delete(
    "/rules/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses({404: [AuthProviderMessages.RULE_NOT_FOUND]}),
)
async def delete_provider_placement_rule(
    rule_id: int,
    session: SystemSessionDep,
    operator: GuildsManageDep,
) -> None:
    """Delete a placement rule. What it gave somebody ends at their next sign-in
    through the provider."""
    await provider_placement.delete_rule(
        session, rule_id=rule_id, actor_user_id=operator.id
    )
