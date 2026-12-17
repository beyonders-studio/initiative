"""Collections: seen through the files in them, changed by the initiative's
file makers, gone to the trash once their last file leaves."""

from datetime import UTC, date, datetime

from httpx2 import AsyncClient
from sqlmodel import select, update

from app.core.messages import CollectionMessages
from app.db import post_commit
from app.db.soft_delete_filter import select_including_deleted
from app.models.platform.guild import CommunityRole
from app.models.tenant.collection import Collection, CollectionFile
from app.models.tenant.file import FileVersion
from app.models.tenant.metadata import MetadataValue
from app.services.tenant import collections as collections_service
from app.testing import (
    create_collection,
    create_file,
    create_property_value,
    create_resource_grant,
    create_tag,
    route_session_to_guild,
)
from app.testing.factories import grant_role_permission


async def _scene(session, acting_user):
    """An initiative's manager, a member whose role makes files, and two files
    of the manager's: one shared with the initiative, one with nobody."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    maker = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    await grant_role_permission(session, owner.initiative, "create_files")
    shared = await create_file(session, owner.initiative, owner.user, name="Shared")
    await create_resource_grant(session, shared, all_initiative_members=True)
    private = await create_file(session, owner.initiative, owner.user, name="Private")
    return owner, maker, shared, private


async def test_a_collection_is_seen_through_the_files_its_reader_can_open(
    client: AsyncClient, session, acting_user
):
    """Its count, cover, list, files and links are the reader's, and one of
    files out of their reach is absent. It lays its files out in a grid and a
    table, lists them by when each was added or in the order they are put in,
    shows pictures at their size,
    and brings a shape's fields and lists, which a file maker fills without
    editing the file. The shapes are offered in the reader's language."""
    owner, maker, shared, private = await _scene(session, acting_user)
    created = await client.post(
        owner.g("/collections"),
        headers=owner.headers,
        json={
            "initiative_id": owner.initiative.id,
            "name": "Moodboard",
            "file_ids": [shared.id, private.id],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["file_count"] == 2
    assert body["can"]["edit"] is True
    collection_id = body["id"]

    # The cover is one the reader can open: the private file stands for it
    # for its owner, never for the maker.
    await client.patch(
        owner.g(f"/collections/{collection_id}"),
        headers=owner.headers,
        json={"cover_file_id": private.id},
    )
    seen = await client.get(
        maker.g(f"/collections/{collection_id}"), headers=maker.headers
    )
    assert seen.status_code == 200
    assert seen.json()["file_count"] == 1
    assert seen.json()["cover"]["file_id"] == shared.id

    listed = await client.get(
        maker.g("/collections"),
        headers=maker.headers,
        params={"initiative_id": owner.initiative.id},
    )
    assert [c["id"] for c in listed.json()["items"]] == [collection_id]

    files = await client.get(
        maker.g(f"/collections/{collection_id}/files"), headers=maker.headers
    )
    assert files.status_code == 200
    assert [f["id"] for f in files.json()["items"]] == [shared.id]
    filtered = await client.get(
        owner.g("/files"),
        headers=owner.headers,
        params={"collection_id": collection_id},
    )
    assert {f["id"] for f in filtered.json()["items"]} == {shared.id, private.id}

    file = await client.get(maker.g(f"/files/{shared.id}"), headers=maker.headers)
    assert file.json()["collection_ids"] == [collection_id]

    # A collection of files out of the maker's reach is absent to them.
    hidden = await create_collection(
        session, owner.initiative, owner.user, files=[private]
    )
    assert (
        await client.get(maker.g(f"/collections/{hidden.id}"), headers=maker.headers)
    ).status_code == 404
    listed = await client.get(
        maker.g("/collections"),
        headers=maker.headers,
        params={"initiative_id": owner.initiative.id},
    )
    assert [c["id"] for c in listed.json()["items"]] == [collection_id]
    renamed = await client.patch(
        maker.g(f"/collections/{hidden.id}"),
        headers=maker.headers,
        json={"name": "Mine now"},
    )
    assert renamed.status_code == 404

    # It is an end of a link only for who sees it.
    linked = await client.post(
        owner.g("/relationships"),
        headers=owner.headers,
        json={
            "source": {"type": "collection", "id": hidden.id},
            "relationship_type": "related_to",
            "target": {"type": "file", "id": shared.id},
        },
    )
    assert linked.status_code == 201, linked.text

    async def edges(actor, entity: str) -> list:
        response = await client.get(
            actor.g("/relationships"), headers=actor.headers, params={"entity": entity}
        )
        return response.json()["items"] if response.status_code == 200 else []

    from_collection = await edges(owner, f"collection:{hidden.id}")
    assert [e["other"]["id"] for e in from_collection] == [shared.id]
    from_file = await edges(owner, f"file:{shared.id}")
    assert [(e["other"]["type"], e["other"]["id"]) for e in from_file] == [
        ("collection", hidden.id)
    ]
    # The maker opens the file but no file in the collection: no edge.
    assert await edges(maker, f"file:{shared.id}") == []
    assert await edges(maker, f"collection:{hidden.id}") == []
    # Once the collection holds a file the maker opens, the edge is theirs too.
    await client.post(
        owner.g(f"/collections/{hidden.id}/files"),
        headers=owner.headers,
        json={"file_ids": [shared.id]},
    )
    assert [e["other"]["id"] for e in await edges(maker, f"file:{shared.id}")] == [
        hidden.id
    ]

    # A file maker fills a collection's fields without editing the file.
    catalog = await create_collection(
        session, owner.initiative, owner.user, files=[shared, private], shape="catalog"
    )
    price, rating = (await collections_service.metadata_of(session, [catalog.id]))[
        catalog.id
    ]
    path = f"/collections/{catalog.id}/files/{shared.id}/metadata"
    written = await client.put(
        maker.g(path),
        headers=maker.headers,
        json={
            "values": [
                {"property_id": price.id, "value": "19.99"},
                {"property_id": rating.id, "value": 0},
            ]
        },
    )
    assert written.status_code == 200, written.text
    assert {
        (v["name"], v["value"], v["currency"]) for v in written.json()["items"]
    } == {
        ("Price", 19.99, "USD"),
        ("Rating", 0, None),
    }
    out_of_range = await client.put(
        maker.g(path),
        headers=maker.headers,
        json={"values": [{"property_id": rating.id, "value": 101}]},
    )
    assert out_of_range.status_code == 400

    # Seen with the collection's files, and among the file's values, as the
    # collection's.
    listed = await client.get(
        maker.g(f"/collections/{catalog.id}/files"), headers=maker.headers
    )
    assert {v["name"] for v in listed.json()["items"][0]["metadata"]} == {
        "Price",
        "Rating",
    }
    one = await client.get(maker.g(path), headers=maker.headers)
    assert {v["name"] for v in one.json()["items"]} == {"Price", "Rating"}
    opened = await client.get(maker.g(f"/files/{shared.id}"), headers=maker.headers)
    assert {(v["name"], v["collection_id"]) for v in opened.json()["properties"]} == {
        ("Price", catalog.id),
        ("Rating", catalog.id),
    }
    # Nor written as one.
    as_property = await client.put(
        owner.g(f"/properties/file/{shared.id}"),
        headers=owner.headers,
        json={"values": [{"property_id": rating.id, "value": 10}]},
    )
    assert as_property.status_code == 404

    # A file of the collection the maker cannot open is not one they fill.
    unopened = await client.put(
        maker.g(f"/collections/{catalog.id}/files/{private.id}/metadata"),
        headers=maker.headers,
        json={"values": [{"property_id": rating.id, "value": 50}]},
    )
    assert unopened.status_code == 422
    assert unopened.json()["code"] == CollectionMessages.FILE_NOT_IN_COLLECTION

    # Many files at once: every one, or none when one is refused; with
    # ``merge``, each keeps what the request does not name.
    bulk = maker.g(f"/collections/{catalog.id}/files/metadata")
    refused = await client.put(
        bulk,
        headers=maker.headers,
        json={
            "file_ids": [shared.id, private.id],
            "values": [{"property_id": rating.id, "value": 75}],
            "merge": True,
        },
    )
    assert refused.status_code == 422
    one = await client.get(maker.g(path), headers=maker.headers)
    assert {v["name"]: v["value"] for v in one.json()["items"]}["Rating"] == 0
    merged = await client.put(
        bulk,
        headers=maker.headers,
        json={
            "file_ids": [shared.id],
            "values": [{"property_id": rating.id, "value": 75}],
            "merge": True,
        },
    )
    assert merged.json() == {"updated_count": 1}
    one = await client.get(maker.g(path), headers=maker.headers)
    assert {v["name"]: v["value"] for v in one.json()["items"]} == {
        "Price": 19.99,
        "Rating": 75,
    }
    unseen = await client.get(
        maker.g(f"/collections/{catalog.id}/files/{private.id}/metadata"),
        headers=maker.headers,
    )
    assert unseen.status_code == 404

    # A collection made as a shape brings its fields and lists.
    shop = await client.post(
        maker.g("/collections"),
        headers=maker.headers,
        json={
            "initiative_id": maker.initiative.id,
            "name": "Shop",
            "file_ids": [shared.id],
            "shape": "catalog",
        },
    )
    assert shop.status_code == 201, shop.text
    fields = {field["name"]: field for field in shop.json()["metadata"]}
    assert {name: (f["type"], f["currency"]) for name, f in fields.items()} == {
        "Price": ("currency", "USD"),
        "Rating": ("scale", None),
    }
    shop_price, shop_rating = (
        f"property:{fields[name]['id']}" for name in ("Price", "Rating")
    )
    layouts = await client.get(
        maker.g("/layouts"),
        headers=maker.headers,
        params={"tool": "collection", "tool_id": shop.json()["id"]},
    )
    assert layouts.status_code == 200, layouts.text
    lists = {layout["kind"]: layout for layout in layouts.json()["layouts"]}
    assert {
        kind
        for kind, layout in lists.items()
        if kind != "file" and not layout["hidden"]
    } == {"grid", "table"}
    assert lists["grid"]["is_default"]
    assert [
        child["props"]["field"]
        for child in lists["grid"]["definition"]["card"]["children"]
    ] == ["name", shop_price, shop_rating]
    assert lists["table"]["definition"]["columns"] == [
        "name",
        shop_price,
        shop_rating,
        "added",
    ]
    assert lists["grid"]["definition"]["displays"] == {shop_rating: "stars"}

    # A collection can start with another collection's shape: the shape, not
    # the values.
    source = await create_collection(
        session, owner.initiative, owner.user, files=[shared], shape="gallery"
    )
    (caption,) = (await collections_service.metadata_of(session, [source.id]))[
        source.id
    ]
    await create_property_value(session, shared, caption, value_text="Dusk")
    second_wall = await client.post(
        maker.g("/collections"),
        headers=maker.headers,
        json={
            "initiative_id": maker.initiative.id,
            "name": "Second wall",
            "file_ids": [shared.id],
            "shape_from": source.id,
        },
    )
    assert second_wall.status_code == 201, second_wall.text
    (copied,) = second_wall.json()["metadata"]
    assert (copied["name"], copied["type"]) == ("Caption", "text")
    assert copied["id"] != caption.id
    layouts = await client.get(
        maker.g("/layouts"),
        headers=maker.headers,
        params={"tool": "collection", "tool_id": second_wall.json()["id"]},
    )
    masonry = next(
        layout for layout in layouts.json()["layouts"] if layout["kind"] == "masonry"
    )
    assert masonry["is_default"]
    assert masonry["definition"]["card"]["children"][1]["props"]["field"] == (
        f"property:{copied['id']}"
    )
    copied_files = await client.get(
        maker.g(f"/collections/{second_wall.json()['id']}/files"),
        headers=maker.headers,
    )
    assert copied_files.json()["items"][0]["metadata"] == []

    # A collection with no shape lays its files out in a grid and a table.
    plain = await create_collection(
        session, owner.initiative, owner.user, files=[shared]
    )
    params = {"tool": "collection", "tool_id": plain.id}
    layouts = await client.get(
        owner.g("/layouts"), headers=owner.headers, params=params
    )
    assert layouts.status_code == 200, layouts.text
    shown = {
        layout["kind"]: (not layout["hidden"], layout["is_default"])
        for layout in layouts.json()["layouts"]
        if "hidden" in layout
    }
    assert shown == {
        "masonry": (False, False),
        "grid": (True, True),
        "timeline": (False, False),
        "table": (True, False),
    }
    # A file opened from it is drawn as shipped until its detail changes.
    assert [
        (layout["kind"], layout["updated_at"])
        for layout in layouts.json()["layouts"]
        if "hidden" not in layout
    ] == [("file", None)]

    shown_masonry = await client.put(
        maker.g("/layouts"),
        headers=maker.headers,
        params=params,
        json={"kind": "masonry", "definition": {"hidden": False}},
    )
    assert shown_masonry.status_code == 200, shown_masonry.text
    # A table shows a file's own fields and the collection's; a task's are
    # not a file's.
    columns = await client.put(
        maker.g("/layouts"),
        headers=maker.headers,
        params=params,
        json={"kind": "table", "definition": {"columns": ["name", "size"]}},
    )
    assert columns.status_code == 200, columns.text
    assignees = await client.put(
        maker.g("/layouts"),
        headers=maker.headers,
        params=params,
        json={"kind": "table", "definition": {"columns": ["assignees"]}},
    )
    assert assignees.status_code == 400

    # Its file detail places the file's own fields and the collection's; a
    # task's field or part is not a file's.
    detail = await client.put(
        maker.g("/layouts"),
        headers=maker.headers,
        params=params,
        json={
            "kind": "file",
            "definition": {
                "header": [{"type": "field", "props": {"field": "name"}}],
                "main": [
                    {
                        "type": "section",
                        "children": [
                            {"type": "field", "props": {"field": "size"}},
                            {"type": "field", "props": {"field": "property:12"}},
                            {"type": "properties"},
                        ],
                    }
                ],
            },
        },
    )
    assert detail.status_code == 200, detail.text
    for part in (
        {"type": "field", "props": {"field": "assignees"}},
        {"type": "comments"},
    ):
        refused = await client.put(
            maker.g("/layouts"),
            headers=maker.headers,
            params=params,
            json={"kind": "file", "definition": {"main": [part]}},
        )
        assert refused.status_code == 400, refused.text
        assert refused.json()["code"] == "TOOL_LAYOUTS_KIND_NOT_ALLOWED"

    # It lists its files by when each was added.
    later = await create_file(session, owner.initiative, owner.user, name="Later")
    await create_resource_grant(session, later, all_initiative_members=True)
    dated = await create_collection(
        session, owner.initiative, owner.user, files=[shared, private, later]
    )
    # Added in another order than they were made in.
    await route_session_to_guild(session, owner.guild.id)
    for added, month in ((shared, 3), (private, 1), (later, 2)):
        await session.exec(
            update(CollectionFile)  # type: ignore[arg-type]
            .where(
                CollectionFile.collection_id == dated.id,
                CollectionFile.file_id == added.id,
            )
            .values(added_at=datetime(2026, month, 10, tzinfo=UTC))
        )
    await session.commit()
    dated_path = f"/collections/{dated.id}/files"

    async def ids(actor, **query) -> list[int]:
        response = await client.get(
            actor.g(dated_path), headers=actor.headers, params=query
        )
        assert response.status_code == 200, response.text
        return [f["id"] for f in response.json()["items"]]

    newest = await client.get(owner.g(dated_path), headers=owner.headers)
    assert [(f["id"], f["added_at"][:10]) for f in newest.json()["items"]] == [
        (shared.id, "2026-03-10"),
        (later.id, "2026-02-10"),
        (private.id, "2026-01-10"),
    ]
    assert await ids(owner, sort="added_at") == [
        private.id,
        later.id,
        shared.id,
    ]
    assert await ids(owner, sort="-created_at") == [
        later.id,
        private.id,
        shared.id,
    ]

    # The rail counts only what its reader can open, by the month each was
    # added in, and a month's anchors start the list there either way.
    timeline = await client.get(
        maker.g(f"{dated_path}/timeline"), headers=maker.headers
    )
    assert timeline.status_code == 200, timeline.text
    buckets = timeline.json()["buckets"]
    assert [(b["period"], b["count"]) for b in buckets] == [
        ("2026-03", 1),
        ("2026-02", 1),
    ]
    february = buckets[1]
    assert await ids(maker, until=february["anchor"]) == [later.id]
    assert await ids(owner, until=february["anchor"]) == [later.id, private.id]
    assert await ids(
        owner,
        until=february["anchor_oldest"],
        sort="added_at",
    ) == [later.id, shared.id]

    # Its own order is everybody's: a file maker moves the files they can
    # open, past the ones they can't, and files added go on top as given.
    async def move(actor, file, **beside) -> int:
        response = await client.post(
            actor.g(f"{dated_path}/{file.id}/move"), headers=actor.headers, json=beside
        )
        return response.status_code

    assert await ids(owner, sort="position") == [shared.id, private.id, later.id]
    assert await move(maker, later, before_file_id=shared.id) == 204
    assert await ids(owner, sort="position") == [later.id, shared.id, private.id]
    assert await move(maker, later, after_file_id=shared.id) == 204
    assert await ids(owner, sort="position") == [shared.id, later.id, private.id]
    assert await move(owner, shared, after_file_id=private.id) == 204
    assert await ids(maker, sort="position") == [later.id, shared.id]
    assert await move(maker, later, after_file_id=private.id) == 422
    assert await move(maker, later) == 422
    tops = [
        await create_file(session, owner.initiative, owner.user, name=name)
        for name in ("Second", "First")
    ]
    added = await client.post(
        owner.g(dated_path),
        headers=owner.headers,
        json={"file_ids": [tops[1].id, tops[0].id]},
    )
    assert added.status_code == 200, added.text
    arranged = [tops[1].id, tops[0].id, later.id, private.id, shared.id]
    assert await ids(owner, sort="position") == arranged

    # There is room between two files however often one is put there.
    await route_session_to_guild(session, owner.guild.id)
    for turn in range(100):
        await collections_service.move_file(
            session, dated, tops[turn % 2].id, beside=private.id, after=True
        )
    await session.commit()
    assert await ids(owner, sort="position") == [
        later.id,
        private.id,
        tops[1].id,
        tops[0].id,
        shared.id,
    ]

    # It shows its pictures at their size.
    picture = await create_file(
        session,
        owner.initiative,
        owner.user,
        file_url=f"/uploads/{owner.guild.id}/wide.png",
        file_content_type="image/png",
    )
    thumbnail = f"/uploads/{owner.guild.id}/thumb-wide.webp"
    await route_session_to_guild(session, owner.guild.id)
    await session.exec(
        update(FileVersion)  # type: ignore[arg-type]
        .where(FileVersion.file_id == picture.id)
        .values(
            thumbnail_url=thumbnail, thumbnail_state="ready", width=1600, height=900
        )
    )
    await session.commit()
    pictures = await create_collection(
        session, owner.initiative, owner.user, files=[picture]
    )
    cover = (
        await client.get(owner.g(f"/collections/{pictures.id}"), headers=owner.headers)
    ).json()["cover"]
    assert (cover["thumbnail_url"], cover["width"], cover["height"]) == (
        thumbnail,
        1600,
        900,
    )
    (item,) = (
        await client.get(
            owner.g(f"/collections/{pictures.id}/files"), headers=owner.headers
        )
    ).json()["items"]
    assert (item["thumbnail_url"], item["width"], item["height"]) == (
        thumbnail,
        1600,
        900,
    )

    # The shapes are offered in the reader's language.
    maker.user.locale = "de"
    session.add(maker.user)
    await session.commit()
    shapes = await client.get(maker.g("/collections/shapes"), headers=maker.headers)
    assert shapes.status_code == 200, shapes.text
    entries = {
        e["key"]: e for group in shapes.json()["items"] for e in group["entries"]
    }
    assert list(entries) == ["gallery", "catalog", "log"]
    assert entries["catalog"]["name"] == "Katalog"
    assert entries["catalog"]["metadata"][0] == {
        "name": "Preis",
        "type": "currency",
        "display": None,
        "currency": "EUR",
    }


async def test_changing_a_collection_takes_the_role_that_makes_files(
    client: AsyncClient, session, acting_user
):
    """A file maker adds, renames, tags, archives and empties a collection;
    without the role they still read it and talk about it. Adding a file takes
    being able to open it. A collection whose last file leaves goes to the
    trash and comes back with it, and a file taken out leaves its values
    behind."""
    owner, maker, shared, private = await _scene(session, acting_user)

    async def deleted_at(collection_id: int):
        await route_session_to_guild(session, owner.guild.id)
        row = (
            await session.exec(
                select_including_deleted(Collection)
                .where(Collection.id == collection_id)
                .execution_options(populate_existing=True)
            )
        ).one()
        return row.deleted_at

    # Adding a file takes being able to open it.
    added_to = await create_collection(
        session, owner.initiative, owner.user, files=[shared]
    )
    refused = await client.post(
        maker.g(f"/collections/{added_to.id}/files"),
        headers=maker.headers,
        json={"file_ids": [private.id]},
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == CollectionMessages.FILE_NOT_AVAILABLE
    own = await create_file(session, owner.initiative, maker.user, name="Maker's")
    added = await client.post(
        maker.g(f"/collections/{added_to.id}/files"),
        headers=maker.headers,
        json={"file_ids": [own.id]},
    )
    assert added.status_code == 200
    assert added.json()["file_count"] == 2

    renamed_one = await create_collection(
        session, owner.initiative, owner.user, files=[shared]
    )

    async def tag_it() -> int:
        tag = await create_tag(session, owner.guild)
        response = await client.post(
            maker.g("/relationships"),
            headers=maker.headers,
            json={
                "source": {"type": "collection", "id": renamed_one.id},
                "relationship_type": "tagged_with",
                "target": {"type": "tag", "id": tag.id},
            },
        )
        return response.status_code

    renamed = await client.patch(
        maker.g(f"/collections/{renamed_one.id}"),
        headers=maker.headers,
        json={"name": "Renamed by a file maker"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Renamed by a file maker"
    assert await tag_it() == 201

    archived_one = await create_collection(
        session, owner.initiative, owner.user, files=[shared]
    )
    archive = f"/archive/collection/{archived_one.id}"
    unarchive = f"/unarchive/collection/{archived_one.id}"

    async def can(actor) -> dict[str, bool]:
        return (
            await client.get(
                actor.g(f"/collections/{archived_one.id}"), headers=actor.headers
            )
        ).json()["can"]

    assert (await can(maker))["unarchive"] is False
    archived = await client.post(maker.g(archive), headers=maker.headers)
    assert archived.status_code == 200, archived.text
    assert archived.json()["archived_at"] is not None
    assert await can(maker) == {"edit": False, "unarchive": True}
    restored = await client.post(maker.g(unarchive), headers=maker.headers)
    assert restored.status_code == 200, restored.text

    # A member takes out the last file they can open, and it goes to the trash.
    emptied = await create_collection(
        session, owner.initiative, owner.user, files=[shared]
    )
    removed = await client.delete(
        maker.g(f"/collections/{emptied.id}/files"),
        headers=maker.headers,
        params={"file_ids": [shared.id]},
    )
    assert removed.status_code == 204, removed.text
    await post_commit.settle_all()
    assert await deleted_at(emptied.id) is not None

    # A file taken out of a collection leaves its values behind.
    log = await create_collection(
        session, owner.initiative, owner.user, files=[shared, private], shape="log"
    )
    (day,) = (await collections_service.metadata_of(session, [log.id]))[log.id]
    await create_property_value(session, shared, day, value_date=date(2026, 1, 2))
    removed = await client.delete(
        owner.g(f"/collections/{log.id}/files"),
        headers=owner.headers,
        params={"file_ids": [shared.id]},
    )
    assert removed.status_code == 204, removed.text
    await route_session_to_guild(session, owner.guild.id)
    left = await session.exec(
        select(MetadataValue).where(MetadataValue.property_id == day.id)
    )
    assert left.all() == []

    # An emptied collection goes to the trash and comes back with its file.
    trashed_with = await create_collection(
        session, owner.initiative, owner.user, files=[shared, private]
    )
    removed = await client.delete(
        owner.g(f"/collections/{trashed_with.id}/files"),
        headers=owner.headers,
        params={"file_ids": [shared.id]},
    )
    assert removed.status_code == 204
    trashed = await client.delete(
        owner.g(f"/files/{private.id}"), headers=owner.headers
    )
    assert trashed.status_code in (200, 204)
    await post_commit.settle_all()
    assert await deleted_at(trashed_with.id) is not None
    restored = await client.post(
        owner.g(f"/trash/file/{private.id}/restore"), headers=owner.headers
    )
    assert restored.status_code == 200, restored.text
    await post_commit.settle_all()
    assert await deleted_at(trashed_with.id) is None

    # Without the role that makes files.
    await grant_role_permission(
        session, owner.initiative, "create_files", enabled=False
    )
    await session.commit()
    seen = await client.get(
        maker.g(f"/collections/{renamed_one.id}"), headers=maker.headers
    )
    assert seen.json()["can"]["edit"] is False
    refused = await client.patch(
        maker.g(f"/collections/{renamed_one.id}"),
        headers=maker.headers,
        json={"name": "Not allowed"},
    )
    assert refused.status_code == 403
    assert await tag_it() == 403
    # Seeing it is enough to talk about it.
    comment = await client.post(
        maker.g("/comments"),
        headers=maker.headers,
        json={
            "subject_type": "collection",
            "subject_id": renamed_one.id,
            "content": "Nice set",
        },
    )
    assert comment.status_code == 201, comment.text

    assert (
        await client.post(maker.g(archive), headers=maker.headers)
    ).status_code == 403
    assert (
        await client.post(owner.g(archive), headers=owner.headers)
    ).status_code == 200
    assert await can(maker) == {"edit": False, "unarchive": False}
    assert await can(owner) == {"edit": False, "unarchive": True}
    assert (
        await client.post(maker.g(unarchive), headers=maker.headers)
    ).status_code == 403
