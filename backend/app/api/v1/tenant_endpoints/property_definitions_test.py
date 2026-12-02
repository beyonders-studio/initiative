"""
Integration tests for property definition endpoints.

Covers /api/v1/property-definitions CRUD including:
- RLS initiative isolation
- Union-across-initiatives list behavior
- Duplicate-name protection (per initiative)
- Option validation on create/update
- Orphaned-value counting on PATCH
- Cascade delete to attached values
- Deleting a property takes its conditions out of every saved filter
"""

import json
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
from app.models.tenant.metadata import (
    MetadataDefinition,
    MetadataType,
    MetadataValue,
)
from app.models.tenant.post import Post
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.tool_layout import ToolLayout
from app.models.tenant.view_preference import ViewPreference
from app.models.tenant.wiki import WikiPage
from app.services import editor_engine
from app.testing import (
    create_collection,
    create_file,
    create_initiative,
    create_post,
    create_project,
    create_property_definition,
    create_property_value,
    create_resource_grant,
    create_task,
    create_wiki,
    create_wiki_page,
    route_session_to_guild,
)
from app.testing.factories import grant_role_permission


async def test_an_admin_lists_makes_changes_and_deletes_definitions(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Without ``initiative_id`` the list is the caller's accessible union —
    definitions across every initiative they're in; with it, that
    initiative's alone, even for a guild admin who sees them all. A select
    needs distinct options; a name is unique within its initiative, so two
    initiatives can each have their own; money names its currency and keeps
    its amount; a counter keeps its settings and no other type does. A change
    renames, recolours and moves one, ignores a type, and reports the values
    a removed option orphans, which stay. Deleting one takes its values with
    it."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    url = a.g("/property-definitions/")
    init_b = await create_initiative(session, a.guild, a.user, name="B")
    defn_a = await create_property_definition(session, a.initiative, name="In A")
    defn_b = await create_property_definition(session, init_b, name="In B")

    for initiative_id, expected in (
        (None, {defn_a.id, defn_b.id}),
        (a.initiative.id, {defn_a.id}),
        (init_b.id, {defn_b.id}),
    ):
        response = await client.get(
            url,
            headers=a.headers,
            params={"initiative_id": initiative_id} if initiative_id else {},
        )
        assert response.status_code == 200
        ids = {item["id"] for item in response.json()}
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
            "initiative_id": a.initiative.id,
        }
        if options:
            payload["options"] = options
        response = await client.post(url, headers=a.headers, json=payload)
        assert response.status_code == 422, code
        assert any(code in str(err) for err in response.json()["detail"])

    await create_property_definition(session, a.initiative, name="Priority")
    priority = {"name": "priority", "type": "text"}
    taken = await client.post(
        url, headers=a.headers, json={**priority, "initiative_id": a.initiative.id}
    )
    assert taken.status_code == 409
    assert taken.json()["detail"] == "PROPERTY_NAME_ALREADY_EXISTS"
    elsewhere = await client.post(
        url, headers=a.headers, json={**priority, "initiative_id": init_b.id}
    )
    assert elsewhere.status_code == 201

    money = {"name": "Deal", "type": "currency", "initiative_id": a.initiative.id}
    unnamed = await client.post(url, headers=a.headers, json=money)
    assert unnamed.status_code == 422
    assert "PROPERTY_CURRENCY_REQUIRED" in str(unnamed.json()["detail"])
    created = await client.post(
        url, headers=a.headers, json={**money, "currency": "EUR"}
    )
    assert created.status_code == 201, created.text
    deal_id = created.json()["id"]
    project = await create_project(session, a.initiative, a.user)
    task = await create_task(session, project)
    written = await client.put(
        a.g(f"/properties/task/{task.id}"),
        headers=a.headers,
        json={"values": [{"property_id": deal_id, "value": "1234.56"}]},
    )
    assert written.status_code == 200, written.text
    assert [(v["value"], v["currency"]) for v in written.json()] == [(1234.56, "EUR")]
    stored = await session.exec(
        select(MetadataValue.value_number).where(MetadataValue.property_id == deal_id)
    )
    assert stored.one() == Decimal("1234.56")

    counter = {"name": "Seats", "type": "counter", "initiative_id": a.initiative.id}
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
    assert "PROPERTY_COUNTER_MIN_GREATER_THAN_MAX" in str(inverted.json()["detail"])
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
    assert [d["counter"] for d in listed.json() if d["name"] == "Seats"] == [settings]

    missing = await client.patch(
        a.g("/property-definitions/99999"), headers=a.headers, json={"name": "Gone"}
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "PROPERTY_DEFINITION_NOT_FOUND"

    defn = await create_property_definition(
        session, a.initiative, name="Old Name", position=0.0
    )
    response = await client.patch(
        a.g(f"/property-definitions/{defn.id}"),
        headers=a.headers,
        json={"name": "New Name", "color": "#FF00AA", "position": 5.5},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["definition"]["name"] == "New Name"
    assert data["definition"]["color"] == "#FF00AA"
    assert data["definition"]["position"] == 5.5
    assert data["orphaned_value_count"] == 0

    # The Update schema has no `type` field, so sending one is ignored.
    defn = await create_property_definition(
        session, a.initiative, name="Immutable", type=MetadataType.text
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
        type=MetadataType.select,
        options=[
            {"value": "draft", "label": "Draft"},
            {"value": "live", "label": "Live"},
        ],
    )
    doc = await create_file(session, a.initiative, a.user)
    await create_property_value(session, doc, stage, value_text="live")
    response = await client.patch(
        a.g(f"/property-definitions/{stage.id}"),
        headers=a.headers,
        json={"options": [{"value": "draft", "label": "Draft"}]},
    )
    assert response.status_code == 200
    assert response.json()["orphaned_value_count"] >= 1
    orphan = await session.exec(
        select(MetadataValue).where(
            MetadataValue.property_id == stage.id,
            MetadataValue.entity_type == "file",
            MetadataValue.entity_id == doc.id,
        )
    )
    assert orphan.one_or_none() is not None

    meta = await create_property_definition(session, a.initiative, name="Meta")
    await create_property_value(session, doc, meta, value_text="a doc value")
    await create_property_value(session, task, meta, value_text="a task value")
    response = await client.delete(
        a.g(f"/property-definitions/{meta.id}"), headers=a.headers
    )
    assert response.status_code == 204
    values = await session.exec(
        select(MetadataValue).where(MetadataValue.property_id == meta.id)
    )
    assert values.all() == []
    defn_row = await session.exec(
        select(MetadataDefinition).where(MetadataDefinition.id == meta.id)
    )
    assert defn_row.one_or_none() is None


async def test_who_may_make_and_reshape_a_definition(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A member of the initiative may make one — the membership check runs on
    the routed request session against the active guild's schema, so a
    legitimate member is not false-403'd by a lookup in the wrong schema. A
    guild member outside it may not, and a guild admin may without an
    initiative-member row. Offering a new option is part of filling a field
    in; renaming it, changing or dropping its options or removing it is
    setting the initiative up. A project's metadata is defined by whoever may
    write its tasks: listed only with its project, unique by name there and
    not among the initiative's properties, and gone with the project; nobody
    types in a plug-in's types. A collection's field is made by whoever may
    change the collection."""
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
            actor.g("/property-definitions/"), headers=actor.headers, json=payload
        )

    async def listed(actor, **params) -> list[int]:
        found = await client.get(
            actor.g("/property-definitions/"), headers=actor.headers, params=params
        )
        return [item["id"] for item in found.json()]

    def text(name: str) -> dict[str, Any]:
        return {
            "name": name,
            "type": "text",
            "position": 1.0,
            "initiative_id": initiative.id,
        }

    made = await create(member, text("Owner Tag"))
    assert made.status_code == 201
    data = made.json()
    assert (data["name"], data["type"], data["initiative_id"]) == (
        "Owner Tag",
        "text",
        initiative.id,
    )
    refused = await create(outsider, text("Foo"))
    assert refused.status_code == 403
    assert refused.json()["detail"] == "PROPERTY_NOT_INITIATIVE_MEMBER"
    admin_made = await create(guild_admin, text("Admin Field"))
    assert admin_made.status_code == 201
    assert admin_made.json()["initiative_id"] == initiative.id

    stage = {"value": "todo", "label": "To do"}
    defn = await create_property_definition(
        session, initiative, type=MetadataType.select, options=[stage]
    )
    route = member.g(f"/property-definitions/{defn.id}")
    added = [stage, {"value": "done", "label": "Done"}]
    response = await client.patch(
        route, headers=member.headers, json={"options": added}
    )
    assert response.status_code == 200, response.text
    # Sent from a list that was already out of date, the other addition stays.
    later = {"value": "later", "label": "Later"}
    response = await client.patch(
        route, headers=member.headers, json={"options": [later, stage]}
    )
    assert response.status_code == 200, response.text
    options = response.json()["definition"]["options"]
    assert [opt["value"] for opt in options] == ["todo", "done", "later"]
    # An option already there is left as it is.
    relabelled = {**stage, "label": "Backlog"}
    response = await client.patch(
        route, headers=member.headers, json={"options": [relabelled]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["definition"]["options"][0]["label"] == "To do"
    response = await client.patch(route, headers=member.headers, json={"name": "New"})
    assert response.status_code == 403
    assert response.json()["detail"] == "INITIATIVE_MANAGER_REQUIRED"
    response = await client.delete(route, headers=member.headers)
    assert response.status_code == 403
    response = await client.patch(
        route, headers=guild_admin.headers, json={"options": [added[1]]}
    )
    assert response.status_code == 200, response.text

    project = await create_project(session, initiative, creator.user)
    await create_resource_grant(session, project, all_initiative_members=True)
    await create_property_definition(session, initiative, name="Points")
    payload = {
        "name": "Points",
        "type": "number",
        "initiative_id": initiative.id,
        "project_id": project.id,
    }
    refused = await create(member, payload)
    assert refused.status_code == 403, refused.text
    created = await create(creator, payload)
    assert created.status_code == 201, created.text
    assert created.json()["project_id"] == project.id
    again = await create(creator, payload)
    assert again.status_code == 409, again.text
    for kind in ("link", "badge", "json"):
        plugins = await create(creator, {**payload, "name": kind, "type": kind})
        assert plugins.status_code == 422, plugins.text
    metadata_id = created.json()["id"]
    assert metadata_id not in await listed(creator, initiative_id=initiative.id)
    assert await listed(member, project_id=project.id) == [metadata_id]
    renamed = await client.patch(
        member.g(f"/property-definitions/{metadata_id}"),
        headers=member.headers,
        json={"name": "Effort"},
    )
    assert renamed.status_code == 403, renamed.text
    await session.delete(project)
    await session.commit()
    gone = await session.exec(
        select(MetadataDefinition).where(MetadataDefinition.id == metadata_id)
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
        "initiative_id": initiative.id,
        "collection_id": collection.id,
    }
    refused = await create(member, payload)
    assert refused.status_code == 403
    await grant_role_permission(session, initiative, "create_files")
    created = await create(member, payload)
    assert created.status_code == 201, created.text
    field_id = created.json()["id"]
    assert created.json()["collection_id"] == collection.id
    assert field_id not in await listed(member, initiative_id=initiative.id)
    assert await listed(member, collection_id=collection.id) == [field_id]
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


async def test_a_projects_properties_are_reshaped_only_by_whoever_may_edit_it(
    client: AsyncClient, session: AsyncSession, acting_user, reading_as
):
    """A member who may edit one project and only read another sees the
    first's properties in the settings and not the second's, and can neither
    delete nor promote the second's; the community's admin sees both. The
    database holds the same line on the request's own login, with no route
    in front: the member reads B's property and can't make, change or delete
    one; on A the same statements land. What they may edit, they promote and
    delete; the initiative's metadata is reshaped by its managers."""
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
    metadata = await create_property_definition(session, initiative, name="Stage")
    alpha = await create_property_definition(
        session, initiative, name="Points", type=MetadataType.number, project=editable
    )
    beta = await create_property_definition(
        session, initiative, name="Effort", type=MetadataType.number, project=readable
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
                group["can_edit"],
                [definition["id"] for definition in group["definitions"]],
            )
            for group in listed.json()["groups"]
        ]

    assert await groups(member) == [
        ("initiative", None, False, [metadata.id]),
        ("project", "Alpha", True, [alpha.id]),
    ]
    assert await groups(admin) == [
        ("initiative", None, True, [metadata.id]),
        ("project", "Alpha", True, [alpha.id]),
        ("project", "Beta", True, [beta.id]),
    ]

    url = member.g("/property-definitions/")
    for ids in ([beta.id], [alpha.id, beta.id]):
        refused = await client.post(
            f"{url}bulk-delete",
            headers=member.headers,
            json={"initiative_id": initiative.id, "ids": ids},
        )
        assert refused.status_code == 403, refused.text
    promoted = await client.post(
        f"{url}promote",
        headers=member.headers,
        json={
            "initiative_id": initiative.id,
            "ids": [alpha.id, beta.id],
            "name": "Size",
        },
    )
    assert promoted.status_code == 403, promoted.text
    kept = await session.exec(
        select(MetadataDefinition.id).where(
            col(MetadataDefinition.id).in_([alpha.id, beta.id])
        )
    )
    assert sorted(kept.all()) == sorted([alpha.id, beta.id])

    writer = await reading_as(member.user.id, owner.guild.id)
    seen = await writer.exec(
        select(MetadataDefinition.id).where(
            col(MetadataDefinition.id).in_([alpha.id, beta.id])
        )
    )
    assert sorted(seen.all()) == sorted([alpha.id, beta.id])

    def renamed(definition: MetadataDefinition):
        return (
            update(MetadataDefinition)
            .where(col(MetadataDefinition.id) == definition.id)
            .values(name="Renamed")
        )

    assert (await writer.exec(renamed(beta))).rowcount == 0
    removed = delete(MetadataDefinition).where(col(MetadataDefinition.id) == beta.id)
    assert (await writer.exec(removed)).rowcount == 0
    assert (await writer.exec(renamed(alpha))).rowcount == 1
    await writer.commit()
    for project, refused_insert in ((editable, False), (readable, True)):
        writer.add(
            MetadataDefinition(
                initiative_id=initiative.id,
                project_id=project.id,
                name=f"Made in {project.name}",
                type=MetadataType.text,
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
        f"{url}promote",
        headers=member.headers,
        json={"initiative_id": initiative.id, "ids": [alpha.id], "name": "Points"},
    )
    assert promoted.status_code == 200, promoted.text
    moved = await session.exec(
        select(MetadataValue.value_number).where(
            MetadataValue.property_id == promoted.json()["id"]
        )
    )
    assert moved.all() == [Decimal(3)]
    other = await create_property_definition(session, initiative, project=editable)
    deleted = await client.post(
        f"{url}bulk-delete",
        headers=member.headers,
        json={"initiative_id": initiative.id, "ids": [other.id]},
    )
    assert deleted.status_code == 204, deleted.text
    refused = await client.post(
        f"{url}bulk-delete",
        headers=member.headers,
        json={"initiative_id": initiative.id, "ids": [metadata.id]},
    )
    assert refused.status_code == 403, refused.text


async def test_promote_merges_properties_into_one_metadata_field(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Options join by value, values move with the newest kept where an item
    holds several, layouts show the merged field once in their place, and the
    sources go."""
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
            type=MetadataType.select,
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
    existing = await create_property_definition(
        session,
        initiative,
        name="size",
        type=MetadataType.select,
        options=options("medium"),
    )
    laid_out = await client.put(
        a.g("/layouts/"),
        params={"tool": "project", "tool_id": first.id},
        headers=a.headers,
        json={
            "kind": "table",
            "definition": {
                "columns": [
                    "title",
                    f"property:{sizes[0].id}",
                    f"property:{existing.id}",
                ]
            },
        },
    )
    assert laid_out.status_code == 200, laid_out.text
    url = a.g("/property-definitions/")
    every = [size.id for size in sizes]

    number = await create_property_definition(
        session, initiative, type=MetadataType.number, project=second
    )
    await create_property_definition(
        session, initiative, name="Count", type=MetadataType.number
    )
    for ids, name, status_code, detail in (
        ([sizes[0].id, number.id], "Size", 400, "PROPERTY_PROMOTE_TYPES_DIFFER"),
        # The initiative's own metadata is not a property to promote.
        ([existing.id], "Size", 404, "PROPERTY_DEFINITION_NOT_FOUND"),
        # Of that name, but not of that type.
        (every, "count", 409, "PROPERTY_NAME_ALREADY_EXISTS"),
    ):
        refused = await client.post(
            f"{url}promote",
            headers=a.headers,
            json={"initiative_id": initiative.id, "ids": ids, "name": name},
        )
        assert refused.status_code == status_code, refused.text
        assert refused.json()["detail"] == detail

    promoted = await client.post(
        f"{url}promote",
        headers=a.headers,
        json={"initiative_id": initiative.id, "ids": every, "name": "Size"},
    )
    assert promoted.status_code == 200, promoted.text
    merged = promoted.json()
    assert merged["id"] == existing.id
    assert (merged["project_id"], merged["collection_id"]) == (None, None)
    assert [option["value"] for option in merged["options"]] == [
        "medium",
        "small",
        "large",
        "tiny",
        "huge",
    ]

    values = await session.exec(
        select(MetadataValue.entity_type, MetadataValue.value_text).where(
            MetadataValue.property_id == existing.id
        )
    )
    assert sorted(values.all()) == [
        ("file", "tiny"),
        ("task", "large"),
        ("task", "small"),
    ]
    gone = await session.exec(
        select(MetadataDefinition.id).where(col(MetadataDefinition.id).in_(every))
    )
    assert gone.all() == []
    layout = await session.exec(
        select(ToolLayout.definition).where(
            ToolLayout.tool == "project", ToolLayout.tool_id == first.id
        )
    )
    assert layout.one()["columns"] == ["title", f"property:{existing.id}"]


async def test_promote_moves_no_value_the_reader_may_not_edit_or_cannot_see(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A collection's values are written by whoever may change it, and the
    initiative's metadata only by whoever may edit the file: a value on a
    file the reader only reads refuses the merge, and so does one on a file
    they can't see; nothing changes."""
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
        session, owner.initiative, type=MetadataType.scale, collection=read_wall
    )
    rating = await create_property_definition(
        session, owner.initiative, type=MetadataType.scale, collection=wall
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
        assert refused.json()["detail"] == "PROPERTY_PROMOTE_VALUE_NOT_EDITABLE"
    kept = await session.exec(
        select(
            MetadataValue.property_id,
            MetadataValue.entity_id,
            MetadataValue.value_number,
        ).where(col(MetadataValue.property_id).in_([read_rating.id, rating.id]))
    )
    assert sorted(kept.all()) == sorted(
        [
            (read_rating.id, readonly.id, Decimal(50)),
            (rating.id, shared.id, Decimal(80)),
            (rating.id, hidden.id, Decimal(20)),
        ]
    )
    definitions = await session.exec(
        select(MetadataDefinition.id).where(
            MetadataDefinition.initiative_id == owner.initiative.id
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


async def _lasers(session: AsyncSession, initiative) -> tuple[Any, Any, dict, dict]:
    """The initiative's "Device type" and "Next service", and a condition on
    each: a laser, due for service."""
    device = await create_property_definition(
        session,
        initiative,
        name="Device type",
        type=MetadataType.select,
        options=[{"value": "laser", "label": "Laser"}],
    )
    service = await create_property_definition(
        session, initiative, name="Next service", type=MetadataType.date
    )
    laser = {"property_id": device.id, "op": "eq", "value": "laser"}
    due = {"property_id": service.id, "op": "lt", "value": "2026-11-29"}
    return device, service, laser, due


async def _lay_out(client: AsyncClient, actor, project, *presets: dict) -> None:
    saved = await client.put(
        actor.g("/layouts/"),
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
    _, service, laser, due = await _lasers(session, initiative)
    live = await create_project(session, initiative, m.user, name="Lasers")
    shelved = await create_project(session, initiative, m.user, name="Old lasers")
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
        (other.user.id, files): _view(property_filters=json.dumps([due])),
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
        (other.user.id, files): _view(),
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
    device, service, laser, due = await _lasers(session, initiative)
    project = await create_project(session, initiative, m.user)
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
        (other.user.id, "view:project:2", _view(property_filters=json.dumps([due]))),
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
    # Only whoever may delete them is told.
    refused = await preview(other, service.id)
    assert refused.status_code == 403, refused.text

    size = await create_property_definition(
        session, initiative, name="Size", type=MetadataType.number
    )
    large = {"property_id": size.id, "op": "gt", "value": 10}
    big = await create_project(session, initiative, m.user)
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
            value=_view(property_filters=json.dumps([due, laser, large])),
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
    kept = json.loads(
        views[(other.user.id, key)]["parts"]["table"]["filters"]["property_filters"]
    )
    assert kept == [laser]
