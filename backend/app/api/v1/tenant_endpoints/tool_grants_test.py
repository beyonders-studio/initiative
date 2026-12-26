"""Sharing a tool, proved once for every tool.

``PUT /{tool}/{id}/grants`` is mounted from the resource-access registry
(``tenant_endpoints/tool_grants.py``), so what is worth asserting is that it
behaves the same whichever tool is named — the entities come from
``TOOL_FACTORIES`` and the cases loop over the ``Tool`` enum, which means a new
tool is exercised here the moment it exists.

What survives here from the per-tool copies these replace:

- *the owner shares it* —
  ``dashboards_test.test_set_grants_replaces_sharing`` (the grantee can then
  write, and the owner's own grant is kept), with a person or a role;
- *a reader cannot re-share* — the first half of
  ``calendars_test.test_set_calendar_grants_owner_only``. Its second half —
  that revoking every non-owner grant hides the row again — is already proved
  per tool where the visibility rules live (``calendars_test`` and
  ``dashboards_test`` both strip grants and read back).

A grant change also lets go of the people named inside the tool whom the new
sharing no longer reaches — a task's assignee, an event's attendee, a person
field's person.

Sharing that runs into the initiative-role gate is proved for one tool. What
stays where it is: every test that merely *uses* the route to set up something
else.
"""

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import Tool
from app.db import post_commit
from app.models.platform.guild import CommunityRole
from app.models.platform.notification import Notification, NotificationType
from app.models.tenant.initiative import InitiativeRoleModel
from app.models.tenant.metadata import MetadataType
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.tag import TagValue
from app.services.tenant import named_people
from app.testing import (
    assign_tag,
    create_calendar_event,
    create_collection,
    create_resource_grant,
    create_tag,
    create_task,
    create_tool_entity,
    enable_all_tools,
    grant_role_permission,
    refusal_body,
    route_session_to_guild,
)
from app.testing.notices import drain_notices


async def _assign(session: AsyncSession, actor, project, person) -> None:
    await create_task(session, project, assignees=[person])


async def _invite(session: AsyncSession, actor, calendar, person) -> None:
    await create_calendar_event(session, calendar, actor.user, attendees=[person])


async def _person_field(session: AsyncSession, actor, entity, person) -> None:
    tag = await create_tag(
        session,
        actor.guild,
        initiative=actor.initiative,
        type=MetadataType.user_reference,
    )
    await assign_tag(session, entity, tag, value_user_id=person.id, commit=True)


#: How a person is named inside a tool: by its own rows, or by a person tag,
#: which any tool may carry.
NAMES = {
    "task_assignee": (Tool.project, _assign),
    "event_attendee": (Tool.calendar, _invite),
    "person_field": (Tool.file, _person_field),
}


async def test_the_owner_shares_every_tool_and_sharing_decides_who_stays_named(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """For every tool: a guild member who is not in the initiative reaches none
    of its content, and the refusal is in the tool's own words. Sharing is a
    write on the thing shared, so reading it is not enough to re-share it. The
    owner shares it with a person, or names a role instead. Sharing decides who
    has the thing at all, so everyone in the room is re-checked at once and the
    ones who remain are told to refetch — with the change's name, never the new
    sharing itself.

    Nobody stays named inside a tool they can no longer open, and the cleanup
    reads effective access: a lower level, or access through another grant,
    keeps them named. The picker lists only people whose role lets them use the
    tool, and the endpoint behind it says so rather than accepting a grant that
    would do nothing — which is what a caller not going through the picker
    needs to hear."""
    from app.services.content_sockets import resource_room, sockets

    signalled: list[tuple] = []
    rechecked: list[tuple] = []

    def _record(guild_id, signalled_tool, resource_id, event_type):
        signalled.append((guild_id, signalled_tool, resource_id, event_type))

    async def _recheck(room):
        rechecked.append(room)

    monkeypatch.setattr(sockets, "signal", _record)
    monkeypatch.setattr(sockets, "recheck_room", _recheck)
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await enable_all_tools(session, a.initiative)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    member_role = (
        await session.exec(
            select(InitiativeRoleModel).where(
                InitiativeRoleModel.initiative_id == a.initiative.id,
                InitiativeRoleModel.name == "member",
            )
        )
    ).one()

    for tool in Tool:
        entity = await create_tool_entity(session, tool, a.initiative, a.user)
        url = a.g(f"/{tool.route_segment}/{entity.id}/grants")

        response = await client.put(url, headers=outsider.headers, json=[])
        assert response.status_code == 404, (tool, response.text)
        assert response.json() == refusal_body(tool.not_found()), tool

        response = await client.put(
            url, headers=b.headers, json=[{"user_id": b.user.id, "level": "write"}]
        )
        assert response.status_code == 403, (tool, response.text)

        rechecked.clear()
        response = await client.put(
            url,
            headers=a.headers,
            params={"note": "For Thursday"},
            json=[{"user_id": b.user.id, "level": "write"}],
        )
        assert response.status_code == 200, (tool, response.text)
        grants = response.json()["grants"]
        assert [g["level"] for g in grants if g["user_id"] == b.user.id] == ["write"], (
            tool
        )
        assert (a.guild.id, tool, entity.id, "permissions_changed") in signalled
        assert rechecked == [resource_room(a.guild.id, tool.value, entity.id)], tool
        # The owner is kept whether or not the replacement list names them.
        assert [g["level"] for g in grants if g["user_id"] == a.user.id] == ["owner"], (
            tool
        )
        # The person let in is told, with the note; saving the same sharing
        # again tells nobody.
        await client.put(
            url, headers=a.headers, json=[{"user_id": b.user.id, "level": "write"}]
        )
        await drain_notices()
        told = (
            await session.exec(
                select(Notification).where(
                    Notification.user_id == b.user.id,
                    Notification.type == NotificationType.share_granted,
                )
            )
        ).all()
        assert [
            (n.data["level"], n.data["note"])
            for n in told
            if (n.data.get("entity_type"), n.data.get("entity_id"))
            == (tool.value, entity.id)
        ] == [("write", "For Thursday")], tool

        response = await client.put(
            url, headers=a.headers, json=[{"role_id": member_role.id, "level": "read"}]
        )
        assert response.status_code == 200, (tool, response.text)
        grants = response.json()["grants"]
        assert [g["level"] for g in grants if g["role_id"] == member_role.id] == [
            "read"
        ], tool

    async def named(governing) -> set[int]:
        await session.commit()
        await route_session_to_guild(session, a.guild.id)
        return await named_people.named_on(session, governing)

    for case, (tool, name) in NAMES.items():
        entity = await create_tool_entity(session, tool, a.initiative, a.user)
        await grant_role_permission(session, a.initiative, tool.view_permission)
        await create_resource_grant(
            session, entity, user=b.user, level=ResourceAccessLevel.write
        )
        await name(session, a, entity, b.user)
        governing = named_people.Governing.of(tool, entity)
        url = a.g(f"/{tool.route_segment}/{entity.id}/grants")

        assert b.user.id in await named(governing), case

        # The per-user grant swapped for an all-members read grant: still opens
        # it.
        r = await client.put(
            url,
            headers=a.headers,
            json=[{"all_initiative_members": True, "level": "read"}],
        )
        assert r.status_code == 200, (case, r.text)
        assert b.user.id in await named(governing), case

        # Every grant removed: they can no longer open it and are let go.
        r = await client.put(url, headers=a.headers, json=[])
        assert r.status_code == 200, (case, r.text)
        assert b.user.id not in await named(governing), case

    tool = Tool.wiki
    entity = await create_tool_entity(session, tool, a.initiative, a.user)
    await grant_role_permission(
        session, a.initiative, tool.view_permission, enabled=False
    )
    response = await client.put(
        a.g(f"/{tool.route_segment}/{entity.id}/grants"),
        headers=a.headers,
        json=[{"user_id": b.user.id, "level": "read"}],
    )
    assert response.status_code == 422, response.text
    assert response.json() == refusal_body(tool.grantee_lacks_access())

    # Nothing was written, and the wiki is still not theirs to open.
    seen = await client.get(
        b.g(f"/{tool.route_segment}/{entity.id}"), headers=b.headers
    )
    assert seen.status_code in (403, 404)


async def test_a_collection_names_whoever_can_open_a_file_in_it(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A collection has no sharing of its own: a file's sharing changing lets
    nobody go from a collection that only has the same id, and lets go of who
    can no longer open any file in a collection that holds it."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await enable_all_tools(session, a.initiative)
    file = await create_tool_entity(session, Tool.file, a.initiative, a.user)
    held = await create_tool_entity(session, Tool.file, a.initiative, a.user)
    collection = await create_collection(session, a.initiative, a.user, files=[held])
    assert collection.id == file.id
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await grant_role_permission(session, a.initiative, Tool.file.view_permission)
    await create_resource_grant(session, held, user=b.user)
    await _person_field(session, a, collection, b.user)

    async def named() -> list[int | None]:
        await post_commit.settle_all()
        await route_session_to_guild(session, a.guild.id)
        return list(
            (
                await session.exec(
                    select(TagValue.value_user_id).where(
                        TagValue.entity_type == "collection",
                        TagValue.entity_id == collection.id,
                    )
                )
            ).all()
        )

    for shared, still in ((file, [b.user.id]), (held, [None])):
        r = await client.put(
            a.g(f"/files/{shared.id}/grants"), headers=a.headers, json=[]
        )
        assert r.status_code == 200, r.text
        assert await named() == still
