"""Every count is a count of a tool's own list, proved once for every tool.

``GET /tools/{tool}/counts`` and the sidebar's ``/tools/counts/by-initiative``
read each tool's list conditions rather than restating them, so a badge cannot
disagree with the list it sits on. These tests hold that for every tool in
``TOOL_LISTS``: a new tool is covered by being registered.
"""

import json
from datetime import UTC, datetime

from httpx2 import AsyncClient

from app.api.v1.tenant_endpoints.tool_lists import TOOL_LISTS
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant.metadata import MetadataType
from app.schemas.tenant.tag import TagValueInput
from app.services.tenant import tags as tags_service
from app.testing import TOOL_FACTORIES, create_initiative, create_tag


async def _one_of_each(session, actor, tool: Tool):
    """An initiative holding one row in each of the tool's views, the live
    one tagged with a dropdown tag's choice, beside a second live row with no
    tag. A tool with templates
    also has an archived template, which belongs to the archive."""
    home = await create_initiative(session, actor.guild, actor.user)
    factory = TOOL_FACTORIES[tool]
    tagged = await factory(session, home, actor.user)
    await factory(session, home, actor.user)
    await factory(session, home, actor.user, archived_at=datetime.now(UTC))
    if "templates" in TOOL_LISTS[tool].views:
        await factory(session, home, actor.user, is_template=True)
        await factory(
            session,
            home,
            actor.user,
            is_template=True,
            archived_at=datetime.now(UTC),
        )
    tag = await create_tag(
        session,
        actor.guild,
        type=MetadataType.select,
        options=[{"value": "draft", "label": "Draft"}],
    )
    await tags_service.set_entity_tags(
        session,
        tags_service.TOOL_TAG_LINKS[tool],
        guild_id=actor.guild.id,
        entity_id=tagged.id,
        tags=[TagValueInput(tag_id=tag.id, value="draft")],
    )
    await session.commit()
    return home, tag


async def _counts(client: AsyncClient, actor, tool: Tool, **params) -> dict:
    response = await client.get(
        actor.g(f"/tools/{tool.value}/counts"), headers=actor.headers, params=params
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _listed(client: AsyncClient, actor, tool: Tool, **params) -> int:
    response = await client.get(
        actor.g(f"/{tool.route_segment}"), headers=actor.headers, params=params
    )
    assert response.status_code == 200, response.text
    return response.json()["total_count"]


async def test_every_tools_counts_are_counts_of_its_own_list(
    client: AsyncClient, session, acting_user
):
    """Each view, the tag tree beside the view shown, and the sidebar's live
    count, for every tool; an initiative with the tool switched off counts
    nothing."""
    actor = await acting_user(guild_role=CommunityRole.admin)
    homes = {}
    for tool in TOOL_LISTS:
        home, tag = homes[tool] = await _one_of_each(session, actor, tool)
        off = await create_initiative(
            session, actor.guild, actor.user, tools={tool: False}
        )
        await TOOL_FACTORIES[tool](session, off, actor.user)
        has_templates = "templates" in TOOL_LISTS[tool].views

        counts = await _counts(client, actor, tool, initiative_id=home.id)
        assert set(counts["views"]) == set(TOOL_LISTS[tool].views), tool
        for name, params in TOOL_LISTS[tool].views.items():
            listed = await _listed(client, actor, tool, initiative_id=home.id, **params)
            assert counts["views"][name] == listed, (tool, name)
        assert counts["views"]["active"] == 2, tool
        # The archive holds whatever was archived, templates included, and no
        # other view shows an archived row.
        if has_templates:
            assert (counts["views"]["templates"], counts["views"]["archived"]) == (
                1,
                2,
            )
        else:
            assert counts["views"]["archived"] == 1, tool
        # A page with no tag tree does not pay for one.
        assert (
            counts["tag_counts"],
            counts["choice_counts"],
            counts["untagged_count"],
        ) == (None, None, None)

        live = await _counts(
            client, actor, tool, initiative_id=home.id, include_tags=True
        )
        assert live["tag_counts"] == {str(tag.id): 1}, tool
        assert live["choice_counts"] == {str(tag.id): {"draft": 1}}, tool
        assert live["untagged_count"] == 1, tool
        assert live["tag_counts"][str(tag.id)] == await _listed(
            client, actor, tool, initiative_id=home.id, tag_ids=[tag.id]
        )
        archived = await _counts(
            client,
            actor,
            tool,
            initiative_id=home.id,
            view="archived",
            include_tags=True,
        )
        assert (archived["tag_counts"], archived["choice_counts"]) == ({}, {}), tool
        # The archived row, and the archived template where the tool has them.
        assert archived["untagged_count"] == (2 if has_templates else 1), tool
        # The tree counts what the list shows under the list's own filters.
        nothing = await _counts(
            client,
            actor,
            tool,
            initiative_id=home.id,
            include_tags=True,
            filters=json.dumps({"search": "no row is called this"}),
        )
        assert (nothing["tag_counts"], nothing["untagged_count"]) == ({}, 0), tool
        # The view decides its own archive leg, whatever the filters say.
        overlapping = await _counts(
            client,
            actor,
            tool,
            initiative_id=home.id,
            include_tags=True,
            filters=json.dumps({"archived": True}),
        )
        assert overlapping["tag_counts"] == live["tag_counts"], tool
        # A malformed filter is refused whether or not the tree is asked for.
        for include_tags in (True, False):
            refused = await client.get(
                actor.g(f"/tools/{tool.value}/counts"),
                headers=actor.headers,
                params={
                    "include_tags": include_tags,
                    "filters": json.dumps({"page": 2}),
                },
            )
            assert refused.status_code == 400, (tool, include_tags)

    response = await client.get(
        actor.g("/tools/counts/by-initiative"), headers=actor.headers
    )
    assert response.status_code == 200, response.text
    for tool, (home, _tag) in homes.items():
        assert response.json()["counts"][tool.value] == {str(home.id): 2}, tool

    # A view the tool does not have is refused.
    response = await client.get(
        actor.g("/tools/wiki/counts"),
        headers=actor.headers,
        params={"view": "templates"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "QUERY_UNKNOWN_VIEW"
