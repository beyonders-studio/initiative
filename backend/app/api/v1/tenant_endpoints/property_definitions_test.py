"""
Integration tests for property definition endpoints.

Covers /api/v1/property-definitions CRUD for a project's and a collection's
properties, including:
- One initiative's list at a time
- Duplicate-name protection (per project or collection)
- Option validation on create/update
- Orphaned-value counting on PATCH
- Cascade delete to attached values
- Promoting properties to one of the initiative's tags
- Deleting a property takes its conditions out of every saved filter
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlalchemy import delete, update
from sqlalchemy.exc import DBAPIError
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.guild import CommunityRole
from app.models.tenant.file import File
from app.models.tenant.post import Post
from app.models.tenant.property import (
    PropertyDefinition,
    PropertyType,
    PropertyValue,
)
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.tag import TagValue
from app.models.tenant.tool_layout import ToolLayout
from app.models.tenant.view_preference import ViewPreference
from app.models.tenant.wiki import WikiPage
from app.services import editor_engine
from app.services.tenant.soft_delete import hard_purge_entity
from app.testing import (
    create_calendar,
    create_collection,
    create_file,
    create_initiative,
    create_post,
    create_project,
    create_property_definition,
    create_property_value,
    create_resource_grant,
    create_tag,
    create_task,
    create_wiki,
    create_wiki_page,
    route_session_to_guild,
)
from app.testing.factories import grant_role_permission


async def test_an_admin_lists_makes_changes_and_deletes_definitions(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The list is one initiative's, even for a guild admin who sees them
    all. A select needs distinct options; a name is unique within its
    project, so two projects can each have their own; money names its
    currency and keeps its amount; a counter keeps its settings and no other
    type does. A change renames, recolours and moves one, ignores a type, and
    reports the values a removed option orphans, which stay. Deleting one
    takes its values with it."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    url = a.g("/property-definitions")
    init_b = await create_initiative(session, a.guild, a.user, name="B")
    project = await create_project(session, a.initiative, a.user)
    elsewhere = await create_project(session, init_b, a.user)
    defn_a = await create_property_definition(
        session, a.initiative, name="In A", project=project
    )
    defn_b = await create_property_definition(
        session, init_b, name="In B", project=elsewhere
    )

    for initiative_id, expected in (
        (a.initiative.id, {defn_a.id}),
        (init_b.id, {defn_b.id}),
    ):
        response = await client.get(
            url, headers=a.headers, params={"initiative_id": initiative_id}
        )
        assert response.status_code == 200
        ids = {item["id"] for item in response.json()["items"]}
        assert ids & {defn_a.id, defn_b.id} == expected, initiative_id

    for options, code in (
        (None, "PROPERTY_OPTIONS_REQUIRED"),
        (
            [
                {"value": "draft", "label": "Draft"},
                {"value": "draft", "label": "Also Draft"},
            ],
            "PROPERTY_DUPLICATE_OPTION_VALUE",
        ),
    ):
        payload: dict[str, Any] = {
            "name": "State",
            "type": "select",
            "owner": "project",
            "owner_id": project.id,
        }
        if options:
            payload["options"] = options
        response = await client.post(url, headers=a.headers, json=payload)
        assert response.status_code == 422, code
        assert response.json()["code"] == code

    await create_property_definition(
        session, a.initiative, name="Priority", project=project
    )
    priority = {"name": "priority", "type": "text"}
    owned = {"owner": "project", "owner_id": project.id}
    taken = await client.post(url, headers=a.headers, json={**priority, **owned})
    assert taken.status_code == 409
    assert taken.json()["code"] == "PROPERTY_NAME_ALREADY_EXISTS"
    other = await client.post(
        url,
        headers=a.headers,
        json={**priority, "owner": "project", "owner_id": elsewhere.id},
    )
    assert other.status_code == 201

    money = {"name": "Deal", "type": "currency", **owned}
    unnamed = await client.post(url, headers=a.headers, json=money)
    assert unnamed.status_code == 422
    assert unnamed.json()["code"] == "PROPERTY_CURRENCY_REQUIRED"
    created = await client.post(
        url, headers=a.headers, json={**money, "currency": "EUR"}
    )
    assert created.status_code == 201, created.text
    deal_id = created.json()["id"]
    task = await create_task(session, project)
    written = await client.put(
        a.g(f"/properties/task/{task.id}"),
        headers=a.headers,
        json={"values": [{"property_id": deal_id, "value": "1234.56"}]},
    )
    assert written.status_code == 200, written.text
    assert [(v["value"], v["currency"]) for v in written.json()["items"]] == [
        (1234.56, "EUR")
    ]
    stored = await session.exec(
        select(PropertyValue.value_number).where(PropertyValue.property_id == deal_id)
    )
    assert stored.one() == Decimal("1234.56")

    counter = {"name": "Seats", "type": "counter", **owned}
    defaults = {"step": 1, "min": None, "max": None, "initial": 0, "look": "number"}
    created = await client.post(url, headers=a.headers, json=counter)
    assert created.status_code == 201, created.text
    assert created.json()["counter"] == defaults
    inverted = await client.post(
        url,
        headers=a.headers,
        json={**counter, "name": "Laps", "counter": {"min": 5, "max": 1}},
    )
    assert inverted.status_code == 422
    assert inverted.json()["code"] == "PROPERTY_COUNTER_MIN_GREATER_THAN_MAX"
    unknown_look = await client.post(
        url,
        headers=a.headers,
        json={**counter, "name": "Laps", "counter": {"look": "dial"}},
    )
    assert unknown_look.status_code == 422
    number = await client.post(
        url,
        headers=a.headers,
        json={**counter, "name": "Points", "type": "number", "counter": defaults},
    )
    assert number.json()["counter"] is None
    settings = {"step": 5, "min": 0, "max": 100, "initial": 10, "look": "clock"}
    changed = await client.patch(
        a.g(f"/property-definitions/{created.json()['id']}"),
        headers=a.headers,
        json={"counter": settings},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["definition"]["counter"] == settings
    listed = await client.get(
        url, headers=a.headers, params={"initiative_id": a.initiative.id}
    )
    assert [d["counter"] for d in listed.json()["items"] if d["name"] == "Seats"] == [
        settings
    ]

    missing = await client.patch(
        a.g("/property-definitions/99999"), headers=a.headers, json={"name": "Gone"}
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "PROPERTY_DEFINITION_NOT_FOUND"

    defn = await create_property_definition(
        session, a.initiative, name="Old Name", position=0.0, project=project
    )
    response = await client.patch(
        a.g(f"/property-definitions/{defn.id}"),
        headers=a.headers,
        json={"name": "New Name", "color": "indigo", "position": 5.5},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["definition"]["name"] == "New Name"
    assert data["definition"]["color"] == "indigo"
    assert data["definition"]["position"] == 5.5
    assert data["orphaned_value_count"] == 0

    # The Update schema has no `type` field, so sending one is ignored.
    defn = await create_property_definition(
        session, a.initiative, name="Immutable", type=PropertyType.text, project=project
    )
    response = await client.patch(
        a.g(f"/property-definitions/{defn.id}"),
        headers=a.headers,
        json={"type": "number", "name": "Renamed"},
    )
    assert response.status_code == 200
    assert response.json()["definition"]["type"] == "text"
    assert response.json()["definition"]["name"] == "Renamed"

    stage = await create_property_definition(
        session,
        a.initiative,
        name="Stage",
        type=PropertyType.select,
        options=[
            {"value": "draft", "label": "Draft"},
            {"value": "live", "label": "Live"},
        ],
        project=project,
    )
    staged = await create_task(session, project)
    await create_property_value(session, staged, stage, value_text="live")
    response = await client.patch(
        a.g(f"/property-definitions/{stage.id}"),
        headers=a.headers,
        json={"options": [{"value": "draft", "label": "Draft"}]},
    )
    assert response.status_code == 200
    assert response.json()["orphaned_value_count"] >= 1
    orphan = await session.exec(
        select(PropertyValue).where(
            PropertyValue.property_id == stage.id,
            PropertyValue.entity_type == "task",
            PropertyValue.entity_id == staged.id,
        )
    )
    assert orphan.one_or_none() is not None

    meta = await create_property_definition(
        session, a.initiative, name="Meta", project=project
    )
    await create_property_value(session, staged, meta, value_text="a value")
    await create_property_value(session, task, meta, value_text="another value")
    response = await client.delete(
        a.g(f"/property-definitions/{meta.id}"), headers=a.headers
    )
    assert response.status_code == 204
    values = await session.exec(
        select(PropertyValue).where(PropertyValue.property_id == meta.id)
    )
    assert values.all() == []
    defn_row = await session.exec(
        select(PropertyDefinition).where(PropertyDefinition.id == meta.id)
    )
    assert defn_row.one_or_none() is None


async def test_who_may_make_and_reshape_a_definition(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A project's properties are defined by whoever may write its tasks,
    a guild admin with no initiative-member row among them, and not by a
    member who only reads them or a guild member outside the initiative:
    listed with the initiative's and with the project's alone, unique by name
    there and not among the initiative's tags, and gone with the project;
    nobody types in a plug-in's types. A collection's property is made,
    renamed and removed by whoever may change the collection, managing the
    initiative or not."""
    creator = await acting_user(guild_role=CommunityRole.member, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=creator.guild,
        initiative=creator.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=creator.guild)
    guild_admin = await acting_user(guild_role=CommunityRole.admin, guild=creator.guild)
    initiative = creator.initiative

    async def create(actor, payload: dict[str, Any]):
        return await client.post(
            actor.g("/property-definitions"), headers=actor.headers, json=payload
        )

    async def listed(actor, **params) -> list[int]:
        found = await client.get(
            actor.g("/property-definitions"),
            headers=actor.headers,
            params={"initiative_id": initiative.id, **params},
        )
        return [item["id"] for item in found.json()["items"]]

    project = await create_project(session, initiative, creator.user)
    await create_resource_grant(session, project, all_initiative_members=True)
    await create_tag(
        session,
        creator.guild,
        initiative=initiative,
        name="Points",
        type=PropertyType.number,
    )
    payload = {
        "name": "Points",
        "type": "number",
        "owner": "project",
        "owner_id": project.id,
    }
    refused = await create(member, payload)
    assert refused.status_code == 403, refused.text
    refused = await create(outsider, payload)
    assert refused.status_code == 404, refused.text
    created = await create(creator, payload)
    assert created.status_code == 201, created.text
    assert (created.json()["owner"], created.json()["owner_id"]) == (
        "project",
        project.id,
    )
    assert created.json()["initiative_id"] == initiative.id
    again = await create(creator, payload)
    assert again.status_code == 409, again.text
    admin_made = await create(guild_admin, {**payload, "name": "Admin Field"})
    assert admin_made.status_code == 201, admin_made.text
    for kind in ("link", "badge", "json"):
        plugins = await create(creator, {**payload, "name": kind, "type": kind})
        assert plugins.status_code == 422, plugins.text
    metadata_id = created.json()["id"]
    assert metadata_id in await listed(creator)
    # By name: Admin Field, then Points.
    assert await listed(member, owner="project", owner_id=project.id) == [
        admin_made.json()["id"],
        metadata_id,
    ]
    renamed = await client.patch(
        member.g(f"/property-definitions/{metadata_id}"),
        headers=member.headers,
        json={"name": "Effort"},
    )
    assert renamed.status_code == 403, renamed.text
    # Purging the project takes its properties, which no key ties to it.
    await hard_purge_entity(session, project)
    await session.commit()
    gone = await session.exec(
        select(PropertyDefinition).where(PropertyDefinition.id == metadata_id)
    )
    assert gone.one_or_none() is None

    shared = await create_file(session, initiative, creator.user)
    await create_resource_grant(session, shared, all_initiative_members=True)
    collection = await create_collection(
        session, initiative, creator.user, files=[shared]
    )
    payload = {
        "name": "Rating",
        "type": "scale",
        "owner": "collection",
        "owner_id": collection.id,
    }
    refused = await create(member, payload)
    assert refused.status_code == 403
    await grant_role_permission(session, initiative, "create_files")
    created = await create(member, payload)
    assert created.status_code == 201, created.text
    field_id = created.json()["id"]
    assert created.json()["owner"] == "collection"
    assert field_id in await listed(member)
    assert await listed(member, owner="collection", owner_id=collection.id) == [
        field_id
    ]
    # Not an initiative manager, and changing the collection is enough.
    renamed = await client.patch(
        member.g(f"/property-definitions/{field_id}"),
        headers=member.headers,
        json={"name": "Stars"},
    )
    assert renamed.status_code == 200, renamed.text
    removed = await client.delete(
        member.g(f"/property-definitions/{field_id}"), headers=member.headers
    )
    assert removed.status_code == 204


async def test_only_a_tool_in_an_initiative_has_properties(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """An initiative's calendar takes a property for its events; the
    community's own calendar holds none, refused by the route and by the
    table."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    ours = await create_calendar(session, a.initiative, a.user)
    theirs = await create_calendar(session, a.initiative, a.user, initiative_id=None)

    async def create(calendar):
        return await client.post(
            a.g("/property-definitions"),
            headers=a.headers,
            json={"name": "Room", "type": "text", "owner": "calendar"}
            | {"owner_id": calendar.id},
        )

    made = await create(ours)
    assert made.status_code == 201, made.text
    assert made.json()["initiative_id"] == a.initiative.id
    refused = await create(theirs)
    assert refused.status_code == 400
    assert refused.json()["code"] == "PROPERTY_COMMUNITY_TOOL"
    with pytest.raises(DBAPIError):
        await create_property_definition(
            session, a.initiative, tool=("calendar", theirs.id), initiative_id=None
        )
    await session.rollback()


async def test_a_tool_holds_properties_of_its_own(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A tool's own property has its one value on the tool itself: a project
    holds a Status beside a Status column of its tasks, and a file, which has
    no items, holds its own alone. Neither kind's value goes on the other's
    row, a copy of the project keeps its own with its value, and a tool of the
    community's own holds none."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    task = await create_task(session, a.project)
    file = await create_file(session, a.initiative, a.user)
    community_calendar = await create_calendar(
        session, a.initiative, a.user, initiative_id=None
    )
    options = [{"value": "on_track", "label": "On track"}]

    async def define(owner: str, owner_id: int, *, own: bool) -> Any:
        return await client.post(
            a.g("/property-definitions"),
            headers=a.headers,
            json={"name": "Status", "type": "select", "options": options}
            | {"owner": owner, "owner_id": owner_id, "own": own},
        )

    async def write(target: str, entity_id: int, property_id: int) -> Any:
        return await client.put(
            a.g(f"/properties/{target}/{entity_id}"),
            headers=a.headers,
            json={"values": [{"property_id": property_id, "value": "on_track"}]},
        )

    own = await define("project", a.project.id, own=True)
    assert own.status_code == 201, own.text
    assert own.json()["own"] is True
    column = await define("project", a.project.id, own=False)
    assert column.status_code == 201, column.text
    own_id, column_id = own.json()["id"], column.json()["id"]

    assert (await write("project", a.project.id, own_id)).status_code == 200
    assert (await write("task", task.id, column_id)).status_code == 200
    for target, entity_id, property_id in (
        ("task", task.id, own_id),
        ("project", a.project.id, column_id),
    ):
        refused = await write(target, entity_id, property_id)
        assert refused.status_code == 404
        assert refused.json()["code"] == "PROPERTY_DEFINITION_NOT_FOUND"

    read = await client.get(a.g(f"/projects/{a.project.id}"), headers=a.headers)
    assert [(p["property_id"], p["value"]) for p in read.json()["properties"]] == [
        (own_id, "on_track")
    ]
    listed = await client.get(
        a.g("/property-definitions"),
        headers=a.headers,
        params={"owner": "project", "owner_id": a.project.id, "own": True},
    )
    assert [d["id"] for d in listed.json()["items"]] == [own_id]
    grouped = await client.get(
        a.g("/property-definitions/by-owner"),
        headers=a.headers,
        params={"initiative_id": a.initiative.id},
    )
    assert [
        (group["own"], [d["id"] for d in group["definitions"]])
        for group in grouped.json()["groups"]
        if group["owner_id"] == a.project.id
    ] == [(False, [column_id]), (True, [own_id])]

    copied = await client.post(
        a.g(f"/projects/{a.project.id}/duplicate"),
        json={"name": "Copy"},
        headers=a.headers,
    )
    assert copied.status_code == 201, copied.text
    assert [(p["name"], p["value"]) for p in copied.json()["properties"]] == [
        ("Status", "on_track")
    ]
    # A task's copy carries its column's value, not the project's of the name.
    twin = await client.post(
        a.g(f"/tasks/{task.id}/duplicate"), headers=a.headers, json={}
    )
    assert twin.status_code == 201, twin.text
    assert [(p["property_id"], p["value"]) for p in twin.json()["properties"]] == [
        (column_id, "on_track")
    ]

    assert (await define("file", file.id, own=False)).status_code == 404
    made = await define("file", file.id, own=True)
    assert made.status_code == 201, made.text
    assert (await write("file", file.id, made.json()["id"])).status_code == 200
    grouped = await client.get(
        a.g("/property-definitions/by-owner"),
        headers=a.headers,
        params={"initiative_id": a.initiative.id},
    )
    assert [
        (group["name"], group["own"], [d["id"] for d in group["definitions"]])
        for group in grouped.json()["groups"]
        if group["owner"] == "file"
    ] == [(file.name, True, [made.json()["id"]])]
    refused = await define("calendar", community_calendar.id, own=True)
    assert refused.status_code == 400
    assert refused.json()["code"] == "PROPERTY_COMMUNITY_TOOL"
    with pytest.raises(DBAPIError):
        await create_property_definition(
            session, a.initiative, tool=("collection", file.id), own=True
        )
    await session.rollback()


async def test_a_projects_properties_are_reshaped_only_by_whoever_may_edit_it(
    client: AsyncClient, session: AsyncSession, acting_user, reading_as
):
    """A member who may edit one project and only read another sees the
    first's properties in the settings and not the second's, and can neither
    delete nor promote the second's; the community's admin sees both. The
    database holds the same line on the request's own login, with no route
    in front: the member reads B's property and can't make, change or delete
    one; on A the same statements land. What they may edit, they promote and
    delete."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    admin = await acting_user(guild_role=CommunityRole.admin, guild=owner.guild)
    initiative = owner.initiative
    editable = await create_project(session, initiative, owner.user, name="Alpha")
    readable = await create_project(session, initiative, owner.user, name="Beta")
    await create_resource_grant(
        session, editable, user=member.user, level=ResourceAccessLevel.write
    )
    await create_resource_grant(session, readable, all_initiative_members=True)
    alpha = await create_property_definition(
        session, initiative, name="Points", type=PropertyType.number, project=editable
    )
    beta = await create_property_definition(
        session, initiative, name="Effort", type=PropertyType.number, project=readable
    )

    async def groups(actor) -> list[tuple]:
        listed = await client.get(
            actor.g("/property-definitions/by-owner"),
            headers=actor.headers,
            params={"initiative_id": initiative.id},
        )
        assert listed.status_code == 200, listed.text
        return [
            (
                group["owner"],
                group["name"],
                [definition["id"] for definition in group["definitions"]],
            )
            for group in listed.json()["groups"]
        ]

    assert await groups(member) == [("project", "Alpha", [alpha.id])]
    assert await groups(admin) == [
        ("project", "Alpha", [alpha.id]),
        ("project", "Beta", [beta.id]),
    ]

    url = member.g("/property-definitions")
    for ids in ([beta.id], [alpha.id, beta.id]):
        refused = await client.post(
            f"{url}/bulk-delete",
            headers=member.headers,
            json={"initiative_id": initiative.id, "ids": ids},
        )
        assert refused.status_code == 403, refused.text
    promoted = await client.post(
        f"{url}/promote",
        headers=member.headers,
        json={
            "initiative_id": initiative.id,
            "ids": [alpha.id, beta.id],
            "name": "Size",
        },
    )
    assert promoted.status_code == 403, promoted.text
    kept = await session.exec(
        select(PropertyDefinition.id).where(
            col(PropertyDefinition.id).in_([alpha.id, beta.id])
        )
    )
    assert sorted(kept.all()) == sorted([alpha.id, beta.id])

    writer = await reading_as(member.user.id, owner.guild.id)
    seen = await writer.exec(
        select(PropertyDefinition.id).where(
            col(PropertyDefinition.id).in_([alpha.id, beta.id])
        )
    )
    assert sorted(seen.all()) == sorted([alpha.id, beta.id])

    def renamed(definition: PropertyDefinition):
        return (
            update(PropertyDefinition)
            .where(col(PropertyDefinition.id) == definition.id)
            .values(name="Renamed")
        )

    assert (await writer.exec(renamed(beta))).rowcount == 0
    removed = delete(PropertyDefinition).where(col(PropertyDefinition.id) == beta.id)
    assert (await writer.exec(removed)).rowcount == 0
    assert (await writer.exec(renamed(alpha))).rowcount == 1
    await writer.commit()
    for project, refused_insert in ((editable, False), (readable, True)):
        writer.add(
            PropertyDefinition(
                initiative_id=initiative.id,
                owner="project",
                owner_id=project.id,
                name=f"Made in {project.name}",
                type=PropertyType.text,
            )
        )
        if refused_insert:
            with pytest.raises(DBAPIError):
                await writer.commit()
            await writer.rollback()
        else:
            await writer.commit()

    task = await create_task(session, editable)
    await create_property_value(session, task, alpha, value_number=Decimal(3))
    promoted = await client.post(
        f"{url}/promote",
        headers=member.headers,
        json={"initiative_id": initiative.id, "ids": [alpha.id], "name": "Points"},
    )
    assert promoted.status_code == 200, promoted.text
    moved = await session.exec(
        select(TagValue.value_number).where(TagValue.tag_id == promoted.json()["id"])
    )
    assert moved.all() == [Decimal(3)]
    other = await create_property_definition(session, initiative, project=editable)
    deleted = await client.post(
        f"{url}/bulk-delete",
        headers=member.headers,
        json={"initiative_id": initiative.id, "ids": [other.id]},
    )
    assert deleted.status_code == 204, deleted.text


async def test_promote_merges_properties_into_one_tag(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Properties of the initiative's projects and collections become its tag
    of that name and type: options join by value, values move with the
    newest kept where an item holds several, layouts show the tag once in
    their place, and the sources go."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    initiative = a.initiative
    first = await create_project(session, initiative, a.user, name="One")
    second = await create_project(session, initiative, a.user, name="Two")
    shared = await create_file(session, initiative, a.user)
    walls = [
        await create_collection(session, initiative, a.user, files=[shared])
        for _ in range(2)
    ]

    def options(*values: str) -> list[dict]:
        return [{"value": value, "label": value.title()} for value in values]

    sizes = [
        await create_property_definition(
            session,
            initiative,
            name="Size",
            type=PropertyType.select,
            options=options(*values),
            **owner,
        )
        for values, owner in (
            (("small", "medium"), {"project": first}),
            (("medium", "large"), {"project": second}),
            (("tiny",), {"collection": walls[0]}),
            (("huge",), {"collection": walls[1]}),
        )
    ]
    one, two = await create_task(session, first), await create_task(session, second)
    await create_property_value(session, one, sizes[0], value_text="small")
    await create_property_value(session, two, sizes[1], value_text="large")
    now = datetime.now(UTC)
    await create_property_value(
        session, shared, sizes[2], value_text="tiny", updated_at=now
    )
    await create_property_value(
        session,
        shared,
        sizes[3],
        value_text="huge",
        updated_at=now - timedelta(days=1),
    )
    existing = await create_tag(
        session,
        a.guild,
        initiative=initiative,
        name="size",
        type=PropertyType.select,
        options=options("medium"),
    )
    laid_out = await client.put(
        a.g("/layouts"),
        params={"tool": "project", "tool_id": first.id},
        headers=a.headers,
        json={
            "kind": "table",
            "definition": {
                "columns": [
                    "title",
                    f"property:{sizes[0].id}",
                    f"tag:{existing.id}",
                ]
            },
        },
    )
    assert laid_out.status_code == 200, laid_out.text
    url = a.g("/property-definitions")
    every = [size.id for size in sizes]

    number = await create_property_definition(
        session, initiative, type=PropertyType.number, project=second
    )
    await create_tag(
        session, a.guild, initiative=initiative, name="Count", type=PropertyType.number
    )
    for ids, name, status_code, detail in (
        ([sizes[0].id, number.id], "Size", 400, "PROPERTY_PROMOTE_TYPES_DIFFER"),
        # Of that name, but not of that type.
        (every, "count", 409, "TAG_NAME_ALREADY_EXISTS"),
    ):
        refused = await client.post(
            f"{url}/promote",
            headers=a.headers,
            json={"initiative_id": initiative.id, "ids": ids, "name": name},
        )
        assert refused.status_code == status_code, refused.text
        assert refused.json()["code"] == detail

    promoted = await client.post(
        f"{url}/promote",
        headers=a.headers,
        json={"initiative_id": initiative.id, "ids": every, "name": "Size"},
    )
    assert promoted.status_code == 200, promoted.text
    merged = promoted.json()
    assert merged["id"] == existing.id
    assert merged["initiative_id"] == initiative.id
    assert [option["value"] for option in merged["options"]] == [
        "medium",
        "small",
        "large",
        "tiny",
        "huge",
    ]

    values = await session.exec(
        select(TagValue.entity_type, TagValue.value_text).where(
            TagValue.tag_id == existing.id
        )
    )
    assert sorted(values.all()) == [
        ("file", "tiny"),
        ("task", "large"),
        ("task", "small"),
    ]
    gone = await session.exec(
        select(PropertyDefinition.id).where(col(PropertyDefinition.id).in_(every))
    )
    assert gone.all() == []
    layout = await session.exec(
        select(ToolLayout.definition).where(
            ToolLayout.tool == "project", ToolLayout.tool_id == first.id
        )
    )
    assert layout.one()["columns"] == ["title", f"tag:{existing.id}"]


async def test_promote_moves_no_value_the_reader_may_not_edit_or_cannot_see(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A collection's values are written by whoever may change it, and a tag's
    only by whoever may edit the file: a value on a file the reader only
    reads refuses the merge, and so does one on a file they can't see;
    nothing changes."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    await grant_role_permission(session, owner.initiative, "create_files")
    readonly = await create_file(session, owner.initiative, owner.user)
    await create_resource_grant(session, readonly, all_initiative_members=True)
    shared = await create_file(session, owner.initiative, owner.user)
    await create_resource_grant(
        session, shared, all_initiative_members=True, level=ResourceAccessLevel.write
    )
    hidden = await create_file(session, owner.initiative, owner.user)
    read_wall = await create_collection(
        session, owner.initiative, owner.user, files=[readonly]
    )
    wall = await create_collection(
        session, owner.initiative, owner.user, files=[shared, hidden]
    )
    read_rating = await create_property_definition(
        session, owner.initiative, type=PropertyType.scale, collection=read_wall
    )
    rating = await create_property_definition(
        session, owner.initiative, type=PropertyType.scale, collection=wall
    )
    await create_property_value(
        session, readonly, read_rating, value_number=Decimal(50)
    )
    await create_property_value(session, shared, rating, value_number=Decimal(80))
    await create_property_value(session, hidden, rating, value_number=Decimal(20))

    for property_id in (read_rating.id, rating.id):
        refused = await client.post(
            member.g("/property-definitions/promote"),
            headers=member.headers,
            json={
                "initiative_id": owner.initiative.id,
                "ids": [property_id],
                "name": "Rating",
            },
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == "PROPERTY_PROMOTE_VALUE_NOT_EDITABLE"
    kept = await session.exec(
        select(
            PropertyValue.property_id,
            PropertyValue.entity_id,
            PropertyValue.value_number,
        ).where(col(PropertyValue.property_id).in_([read_rating.id, rating.id]))
    )
    assert sorted(kept.all()) == sorted(
        [
            (read_rating.id, readonly.id, Decimal(50)),
            (rating.id, shared.id, Decimal(80)),
            (rating.id, hidden.id, Decimal(20)),
        ]
    )
    definitions = await session.exec(
        select(PropertyDefinition.id).where(
            PropertyDefinition.initiative_id == owner.initiative.id
        )
    )
    assert sorted(definitions.all()) == sorted([read_rating.id, rating.id])


# ---------------------------------------------------------------------------
# Deleting a property takes its conditions out of every saved filter
# ---------------------------------------------------------------------------


def _embed(initiative_id: int, *conditions: dict[str, Any]) -> dict[str, Any]:
    """A task list embedded in a document, as the editor stores one."""
    return {
        "type": "reference-embed",
        "version": 2,
        "entityType": "task",
        "entityId": 0,
        "text": "Lasers due",
        "display": {"mode": "table"},
        "query": {
            "initiative_id": initiative_id,
            "project_id": None,
            "filters": {"status_categories": ["todo"], "properties": list(conditions)},
            "sort": [],
        },
    }


def _body(*nodes: dict[str, Any]) -> dict[str, Any]:
    """An editor body holding ``nodes`` in a column of a layout, as deep as a
    page puts them."""
    column = {"type": "layout-item", "version": 1, "children": list(nodes)}
    return {
        "root": {
            "type": "root",
            "version": 1,
            "children": [
                {"type": "paragraph", "version": 1, "children": []},
                {"type": "layout-container", "version": 1, "children": [column]},
            ],
        }
    }


def _embedded(body: Any) -> list[list[dict[str, Any]]]:
    """Each embedded task list's property conditions, in the order the body
    holds them, at any depth."""
    if isinstance(body, list):
        return [found for node in body for found in _embedded(node)]
    if not isinstance(body, dict):
        return []
    own = (
        [body["query"]["filters"]["properties"]]
        if body.get("type") == "reference-embed"
        else []
    )
    return own + [found for value in body.values() for found in _embedded(value)]


def _view(**filters: Any) -> dict[str, Any]:
    """A person's view of a list, as the app keeps it."""
    return {"layout": "table", "mode": None, "parts": {"table": {"filters": filters}}}


async def _lasers(
    session: AsyncSession, initiative, project
) -> tuple[Any, Any, dict, dict]:
    """The project's "Device type" and "Next service", and a condition on
    each: a laser, due for service."""
    device = await create_property_definition(
        session,
        initiative,
        name="Device type",
        type=PropertyType.select,
        options=[{"value": "laser", "label": "Laser"}],
        project=project,
    )
    service = await create_property_definition(
        session,
        initiative,
        name="Next service",
        type=PropertyType.date,
        project=project,
    )
    laser = {"property_id": device.id, "op": "eq", "value": "laser"}
    due = {"property_id": service.id, "op": "lt", "value": "2026-11-29"}
    return device, service, laser, due


async def _lay_out(client: AsyncClient, actor, project, *presets: dict) -> None:
    saved = await client.put(
        actor.g("/layouts"),
        params={"tool": "project", "tool_id": project.id},
        headers=actor.headers,
        json={"kind": "table", "definition": {"presets": list(presets)}},
    )
    assert saved.status_code == 200, saved.text


async def _views_of(session: AsyncSession, guild_id: int) -> dict[tuple, Any]:
    await route_session_to_guild(session, guild_id)
    rows = await session.exec(select(ViewPreference))
    return {(row.user_id, row.scope_key): row.value for row in rows.all()}


async def test_deleting_a_property_takes_its_conditions_out_of_every_saved_filter(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """ "Lasers due" filters on Device type = Laser and Next service before
    today. Deleting Next service leaves it Device type = Laser wherever it is
    kept: a list's presets, an archived list's, each person's view of a list
    and a task list embedded in a page, a file and a post. A filter left with
    no condition on a property keeps the rest of it. The deleter manages the
    initiative and is no admin, so another person's view goes on the system
    engine; content the platform holds, and another community, stay as they
    are. A page that has been open for editing keeps its body twice, as JSON
    and as the Yjs state the next editing session opens on, and an open one
    merges in: both lose the condition."""
    m = await acting_user(guild_role=CommunityRole.member, initiative=True)
    initiative = m.initiative
    other = await acting_user(
        guild_role=CommunityRole.member,
        guild=m.guild,
        initiative=initiative,
        initiative_role="member",
    )
    live = await create_project(session, initiative, m.user, name="Lasers")
    shelved = await create_project(session, initiative, m.user, name="Old lasers")
    _, service, laser, due = await _lasers(session, initiative, live)
    for project in (live, shelved):
        await _lay_out(
            client,
            m,
            project,
            {
                "name": "Lasers due",
                "slug": "lasers-due",
                "filters": {"properties": [laser, due]},
            },
            {
                "name": "Due",
                "slug": "due",
                "filters": {"status_categories": ["todo"], "properties": [due]},
            },
        )
    shelved.archived_at = datetime.now(UTC)
    session.add(shelved)
    await session.commit()

    wiki = await create_wiki(session, initiative, m.user)
    both = _embed(initiative.id, laser, due)
    page = await create_wiki_page(
        session, wiki, m.user, content=_body(both, _embed(initiative.id, laser))
    )
    held = await create_wiki_page(
        session, wiki, m.user, content=_body(both), held_at=datetime.now(UTC)
    )
    editing = _body(both)
    opened = await create_wiki_page(
        session,
        wiki,
        m.user,
        content=editing,
        yjs_state=await editor_engine.bootstrap(editing),
    )
    file = await create_file(
        session, initiative, m.user, content=_body(_embed(initiative.id, due))
    )
    post = await create_post(session, initiative, m.user, body=_body(both))

    tasks, files = f"view:project:{live.id}", f"view:initiative:{initiative.id}:files"
    seeded = {
        (m.user.id, tasks): _view(properties=[laser, due]),
        (other.user.id, tasks): _view(properties=[due, laser], priorities=["high"]),
        (other.user.id, files): _view(properties=[due]),
    }
    await route_session_to_guild(session, m.guild.id)
    for (person, key), value in seeded.items():
        session.add(ViewPreference(user_id=person, scope_key=key, value=value))
    await session.commit()
    # Another community, whose ids are its own: the same numbers name its
    # own properties.
    n = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    theirs = _view(properties=[due])
    await route_session_to_guild(session, n.guild.id)
    session.add(ViewPreference(user_id=n.user.id, scope_key=tasks, value=theirs))
    await session.commit()

    response = await client.delete(
        m.g(f"/property-definitions/{service.id}"), headers=m.headers
    )
    assert response.status_code == 204, response.text

    await route_session_to_guild(session, m.guild.id)
    for project in (live, shelved):
        layout = await session.exec(
            select(ToolLayout.definition).where(
                ToolLayout.tool == "project", ToolLayout.tool_id == project.id
            )
        )
        assert [preset["filters"] for preset in layout.one()["presets"]] == [
            {"properties": [laser]},
            {"status_categories": ["todo"], "properties": []},
        ]
    contents = await session.exec(
        select(WikiPage.id, WikiPage.content).where(
            col(WikiPage.id).in_([page.id, held.id])
        )
    )
    assert {page_id: _embedded(content) for page_id, content in contents.all()} == {
        page.id: [[laser], [laser]],
        held.id: [[laser, due]],
    }
    stored = await session.exec(
        select(WikiPage.content, WikiPage.yjs_state).where(WikiPage.id == opened.id)
    )
    content, state = stored.one()
    assert _embedded(content) == [[laser]]
    assert _embedded(await editor_engine.render(state)) == [[laser]]
    file_body = await session.exec(select(File.content).where(File.id == file.id))
    assert _embedded(file_body.one()) == [[]]
    post_body = await session.exec(select(Post.body).where(Post.id == post.id))
    assert _embedded(post_body.one()) == [[laser]]
    assert await _views_of(session, m.guild.id) == {
        (m.user.id, tasks): _view(properties=[laser]),
        (other.user.id, tasks): _view(properties=[laser], priorities=["high"]),
        (other.user.id, files): _view(properties=[]),
    }
    assert await _views_of(session, n.guild.id) == {(n.user.id, tasks): theirs}


async def test_deleting_several_properties_is_previewed_then_takes_each_out(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The delete preview counts each preset, each embedded task list the
    reader can open and each view anybody keeps that filters on what would
    be deleted once; a number is all that is said, and only to whoever may
    delete them. Deleting several takes each out of every saved filter."""
    m = await acting_user(guild_role=CommunityRole.member, initiative=True)
    initiative = m.initiative
    other = await acting_user(
        guild_role=CommunityRole.member,
        guild=m.guild,
        initiative=initiative,
        initiative_role="member",
    )
    project = await create_project(session, initiative, m.user)
    device, service, laser, due = await _lasers(session, initiative, project)
    await _lay_out(
        client,
        m,
        project,
        {
            "name": "Lasers due",
            "slug": "lasers-due",
            "filters": {"properties": [laser, due]},
        },
        {"name": "Lasers", "slug": "lasers", "filters": {"properties": [laser]}},
        {"name": "Todo", "slug": "todo", "filters": {"status_categories": ["todo"]}},
    )
    wiki = await create_wiki(session, initiative, m.user)
    await create_wiki_page(
        session,
        wiki,
        m.user,
        content=_body(_embed(initiative.id, due), _embed(initiative.id, laser)),
    )
    await create_wiki_page(
        session,
        wiki,
        m.user,
        content=_body(_embed(initiative.id, due)),
        held_at=datetime.now(UTC),
    )
    await route_session_to_guild(session, m.guild.id)
    for person, key, value in (
        (other.user.id, "view:project:1", _view(properties=[due, laser])),
        (other.user.id, "view:project:2", _view(properties=[due])),
        (m.user.id, "view:project:1", _view(properties=[laser])),
    ):
        session.add(ViewPreference(user_id=person, scope_key=key, value=value))
    await session.commit()

    async def preview(actor, *ids: int):
        return await client.get(
            m.g("/property-definitions/delete-preview"),
            params={"initiative_id": initiative.id, "ids": list(ids)},
            headers=actor.headers,
        )

    # A preset, an embed, and both of the other member's views; the held
    # page, which nobody in the community can open, is not counted.
    counted = await preview(m, service.id)
    assert counted.status_code == 200, counted.text
    assert counted.json() == {"saved_views": 4}
    # Each view counts once, however many of the fields it filters on.
    both = await preview(m, service.id, device.id)
    assert both.json() == {"saved_views": 2 + 2 + 3}
    # Only whoever may delete them is told: to a member who can't see the
    # project, its properties are not there.
    refused = await preview(other, service.id)
    assert refused.status_code == 404, refused.text

    big = await create_project(session, initiative, m.user)
    size = await create_property_definition(
        session, initiative, name="Size", type=PropertyType.number, project=big
    )
    large = {"property_id": size.id, "op": "gt", "value": 10}
    await _lay_out(
        client,
        m,
        big,
        {"name": "Big", "slug": "big", "filters": {"properties": [laser, large, due]}},
    )
    page = await create_wiki_page(
        session, wiki, m.user, content=_body(_embed(initiative.id, large, laser, due))
    )
    key = f"view:initiative:{initiative.id}:files"
    await route_session_to_guild(session, m.guild.id)
    session.add(
        ViewPreference(
            user_id=other.user.id,
            scope_key=key,
            value=_view(properties=[due, laser, large]),
        )
    )
    await session.commit()

    response = await client.post(
        m.g("/property-definitions/bulk-delete"),
        headers=m.headers,
        json={"initiative_id": initiative.id, "ids": [service.id, size.id]},
    )
    assert response.status_code == 204, response.text

    await route_session_to_guild(session, m.guild.id)
    layout = await session.exec(
        select(ToolLayout.definition).where(ToolLayout.tool_id == big.id)
    )
    assert layout.one()["presets"][0]["filters"] == {"properties": [laser]}
    content = await session.exec(select(WikiPage.content).where(WikiPage.id == page.id))
    assert _embedded(content.one()) == [[laser]]
    views = await _views_of(session, m.guild.id)
    kept = views[(other.user.id, key)]["parts"]["table"]["filters"]["properties"]
    assert kept == [laser]
