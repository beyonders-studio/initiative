"""Tests for the wiki endpoints — CRUD, the page list, moves, drafts, and the
links both ways.

The wiki-specific concerns beyond the usual tool contract are the two things a
body of linked pages owns: the **spine** (a page's place in the list, and who
is shown it) and the **web** (what a page's body names, and what names it
back).
"""

from datetime import datetime
from types import SimpleNamespace

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.relationships import RelationshipType
from app.core.tools import KINDS, Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.testing import (
    create_file,
    create_relationship,
    create_resource_grant,
    create_tag,
    create_wiki,
    create_wiki_page,
    lexical_body,
    refusal_body,
    strip_non_owner_grants,
    switch_tools,
)


async def _wikis_enabled(session: AsyncSession, initiative) -> None:
    await switch_tools(session, initiative, {Tool.wiki: True})


async def test_a_wiki_is_shared_with_its_initiative_and_drafts_with_its_writers(
    client: AsyncClient, acting_user, session
):
    """Creating seeds the owner grant and the all-members read grant. Outside
    the initiative the wiki reads as 404 (gate 2); read access cannot add a
    page (gate 4); an unshared wiki is not listed to a co-member; a draft page
    is listed and read only by its writers. The home page must be one of the
    wiki's own pages, and with the tool switched off nothing is created."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _wikis_enabled(session, a.initiative)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)

    response = await client.post(
        a.g("/wikis"),
        headers=a.headers,
        json={
            "name": "Club handbook",
            "description": "How the bar float works, and the rest.",
            "initiative_id": a.initiative.id,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "Club handbook"
    assert body["can"]["delete"] is True
    assert body["home_page_id"] is None
    levels = {(g.get("all_initiative_members"), g["level"]) for g in body["grants"]}
    assert (True, "read") in levels
    created_id = body["id"]

    hidden = await client.get(a.g(f"/wikis/{created_id}"), headers=outsider.headers)
    assert hidden.status_code == 404
    sneaked = await client.post(
        a.g(f"/wikis/{created_id}/pages"),
        headers=b.headers,
        json={"title": "Sneaking one in"},
    )
    assert sneaked.status_code == 403

    wiki = await create_wiki(session, a.initiative, a.user)
    await create_wiki_page(session, wiki, a.user, title="Finished")
    draft = await create_wiki_page(
        session, wiki, a.user, title="Half written", is_draft=True
    )
    read = await client.get(a.g(f"/wikis/{wiki.id}/pages"), headers=b.headers)
    assert read.status_code == 200, read.text
    assert [p["title"] for p in read.json()["items"]] == ["Finished"]
    written = await client.get(a.g(f"/wikis/{wiki.id}/pages"), headers=a.headers)
    assert written.status_code == 200, written.text
    assert {p["title"]: p["is_draft"] for p in written.json()["items"]} == {
        "Finished": False,
        "Half written": True,
    }
    # A draft page reads as 404 to a reader, not 403.
    url = a.g(f"/wiki-pages/{draft.id}")
    own = await client.get(url, headers=a.headers)
    assert own.status_code == 200, own.text
    assert own.json()["wiki_id"] == wiki.id
    assert (await client.get(url, headers=b.headers)).status_code == 404

    theirs = await create_wiki(session, a.initiative, a.user)
    stray = await create_wiki_page(session, theirs, a.user, title="Elsewhere")
    refused = await client.patch(
        a.g(f"/wikis/{wiki.id}"), headers=a.headers, json={"home_page_id": stray.id}
    )
    assert refused.status_code == 400
    assert refused.json()["code"] == "WIKI_HOME_NOT_IN_WIKI"
    # A setting is saved, and the change dates the wiki. An accent is a
    # colour as the app keeps one.
    before = (await client.get(a.g(f"/wikis/{wiki.id}"), headers=a.headers)).json()
    saved = await client.patch(
        a.g(f"/wikis/{wiki.id}"),
        headers=a.headers,
        json={"show_updated_at": False, "accent_color": "Pink"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["show_updated_at"] is False
    assert saved.json()["accent_color"] == "pink"
    assert datetime.fromisoformat(saved.json()["updated_at"]) > datetime.fromisoformat(
        before["updated_at"]
    )
    reread = await client.get(a.g(f"/wikis/{wiki.id}"), headers=a.headers)
    assert reread.json()["show_updated_at"] is False
    # Its pages' theme is held to what a file's is; null is the brand.
    theme = {
        "name": "Classic",
        "colors": {"primary": "#1e3a5f", "secondary": "#7f1d1d", "accent": "#a16207"},
        "fonts": {"heading": "Georgia", "body": "Georgia"},
    }
    named = {**theme, "colors": {**theme["colors"], "accent": "red"}}
    for sent, status, kept in ((theme, 200, theme), (named, 422, theme)):
        themed = await client.patch(
            a.g(f"/wikis/{wiki.id}"), headers=a.headers, json={"theme": sent}
        )
        assert themed.status_code == status, themed.text
        reread = await client.get(a.g(f"/wikis/{wiki.id}"), headers=b.headers)
        assert reread.json()["theme"] == kept
    cleared = await client.patch(
        a.g(f"/wikis/{wiki.id}"), headers=a.headers, json={"theme": None}
    )
    assert cleared.json()["theme"] is None

    await strip_non_owner_grants(session, theirs, a.user.id)
    listing = await client.get(
        a.g("/wikis"), headers=b.headers, params={"initiative_id": a.initiative.id}
    )
    assert listing.status_code == 200
    assert {w["id"] for w in listing.json()["items"]} == {created_id, wiki.id}

    await switch_tools(session, a.initiative, {Tool.wiki: False})
    switched_off = await client.post(
        a.g("/wikis"),
        headers=a.headers,
        json={"name": "Nope", "initiative_id": a.initiative.id},
    )
    assert switched_off.status_code == 403
    assert switched_off.json() == refusal_body(Tool.wiki.disabled())


async def test_a_page_is_addressed_by_a_slug_its_title_earns(
    client: AsyncClient, acting_user, session
):
    """A page is written with the caller as its author and starts as a draft;
    its title becomes the slug that addresses it, and a second one with the
    same title is suffixed. A page in the bin holds no slug: a new page or a
    rename takes it, and the trashed page restored later gets a suffixed one.
    A wiki restored whole keeps every page's slug."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _wikis_enabled(session, a.initiative)
    wiki = await create_wiki(session, a.initiative, a.user)
    tag = await create_tag(session, a.guild, name="rota")
    pages = a.g(f"/wikis/{wiki.id}/pages")

    created = await client.post(
        pages,
        headers=a.headers,
        json={"title": "The bar float", "tags": [{"tag_id": tag.id}]},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["created_by"] == a.user.id
    assert body["slug"] == "the-bar-float"
    assert [t["name"] for t in body["tags"]] == ["rota"]
    assert body["content_version"] is not None
    assert body["is_draft"] is True
    published = await client.patch(
        a.g(f"/wiki-pages/{body['id']}"), headers=a.headers, json={"is_draft": False}
    )
    assert published.status_code == 200, published.text
    assert published.json()["is_draft"] is False
    assert datetime.fromisoformat(
        published.json()["updated_at"]
    ) > datetime.fromisoformat(body["updated_at"])

    # A page created with no title has an empty title and still gets a slug.
    unnamed = await client.post(pages, headers=a.headers, json={})
    assert unnamed.status_code == 201, unnamed.text
    assert unnamed.json()["title"] == ""
    assert unnamed.json()["slug"]

    slugs = []
    for _ in range(2):
        response = await client.post(pages, headers=a.headers, json={"title": "Rules"})
        assert response.status_code == 201, response.text
        slugs.append(response.json()["slug"])
    assert slugs == ["rules", "rules-2"]

    first = await client.post(pages, headers=a.headers, json={"title": "Step 1"})
    assert first.json()["slug"] == "step-1"
    first_id = first.json()["id"]
    trashed = await client.delete(a.g(f"/wiki-pages/{first_id}"), headers=a.headers)
    assert trashed.status_code == 204, trashed.text
    replacement = await client.post(pages, headers=a.headers, json={"title": "Step 1"})
    assert replacement.status_code == 201, replacement.text
    assert replacement.json()["slug"] == "step-1"
    restored = await client.post(
        a.g(f"/trash/wiki_page/{first_id}/restore"), headers=a.headers
    )
    assert restored.status_code == 200, restored.text
    back = await client.get(a.g(f"/wiki-pages/{first_id}"), headers=a.headers)
    assert back.json()["slug"] == "step-1-2"
    held = await client.get(
        a.g(f"/wiki-pages/{replacement.json()['id']}"), headers=a.headers
    )
    assert held.json()["slug"] == "step-1"

    gone = await client.post(pages, headers=a.headers, json={"title": "Step 3"})
    await client.delete(a.g(f"/wiki-pages/{gone.json()['id']}"), headers=a.headers)
    untitled = await client.post(pages, headers=a.headers, json={"title": "Untitled"})
    renamed = await client.patch(
        a.g(f"/wiki-pages/{untitled.json()['id']}"),
        headers=a.headers,
        json={"title": "Step 3"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["slug"] == "step-3"

    own_name = await client.post(pages, headers=a.headers, json={"title": "Step 4"})
    own_id = own_name.json()["id"]
    await client.delete(a.g(f"/wiki-pages/{own_id}"), headers=a.headers)
    restored = await client.post(
        a.g(f"/trash/wiki_page/{own_id}/restore"), headers=a.headers
    )
    assert restored.status_code == 200, restored.text
    back = await client.get(a.g(f"/wiki-pages/{own_id}"), headers=a.headers)
    assert back.status_code == 200, back.text
    assert back.json()["slug"] == "step-4"

    shelved = await create_wiki(session, a.initiative, a.user)
    for title in ("Step 1", "Step 2"):
        response = await client.post(
            a.g(f"/wikis/{shelved.id}/pages"), headers=a.headers, json={"title": title}
        )
        assert response.status_code == 201, response.text
    await client.delete(a.g(f"/wikis/{shelved.id}"), headers=a.headers)
    whole = await client.post(
        a.g(f"/trash/wiki/{shelved.id}/restore"), headers=a.headers
    )
    assert whole.status_code == 200, whole.text
    after = await client.get(a.g(f"/wikis/{shelved.id}/pages"), headers=a.headers)
    assert after.status_code == 200, after.text
    assert [p["slug"] for p in after.json()["items"]] == ["step-1", "step-2"]


async def test_the_tree_is_read_depth_first_and_rearranged_in_one_request(
    client: AsyncClient, acting_user, session
):
    """Pages come back in their arranged order, a page filed under another reads
    straight after it, a move renumbers its siblings, and a move files and
    places a page in one request. A page cannot be filed under itself or its
    own descendant; trashing one takes its section, and restoring it brings the
    section back."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _wikis_enabled(session, a.initiative)
    wiki = await create_wiki(session, a.initiative, a.user)
    tree = a.g(f"/wikis/{wiki.id}/pages")

    await create_wiki_page(session, wiki, a.user, title="Bar")
    doomed = await create_wiki_page(session, wiki, a.user, title="Float")
    kitchen = await create_wiki_page(session, wiki, a.user, title="Kitchen")
    listed = await client.get(tree, headers=a.headers)
    assert listed.status_code == 200, listed.text
    assert [p["title"] for p in listed.json()["items"]] == ["Bar", "Float", "Kitchen"]

    moved = await client.post(
        a.g(f"/wiki-pages/{kitchen.id}/move"), headers=a.headers, json={"position": 0}
    )
    assert moved.status_code == 200, moved.text
    listed = await client.get(tree, headers=a.headers)
    assert [p["title"] for p in listed.json()["items"]] == ["Kitchen", "Bar", "Float"]

    deleted = await client.delete(a.g(f"/wiki-pages/{doomed.id}"), headers=a.headers)
    assert deleted.status_code == 204, deleted.text
    listed = await client.get(tree, headers=a.headers)
    assert [p["title"] for p in listed.json()["items"]] == ["Kitchen", "Bar"]
    # Read back after its deleted event, as a webhook's reader does.
    page_url = a.g(f"/wiki-pages/{doomed.id}")
    gone = await client.get(page_url, headers=a.headers)
    assert gone.status_code == 404, gone.text
    trashed = await client.get(
        page_url, params={"include_deleted": "true"}, headers=a.headers
    )
    assert trashed.status_code == 200, trashed.text
    assert trashed.json()["id"] == doomed.id

    filed = await client.post(
        tree, headers=a.headers, json={"title": "Combat", "parent_page_id": kitchen.id}
    )
    assert filed.status_code == 201, filed.text
    assert filed.json()["parent_page_id"] == kitchen.id
    listed = await client.get(tree, headers=a.headers)
    assert [p["title"] for p in listed.json()["items"]] == ["Kitchen", "Combat", "Bar"]

    loose = await create_wiki_page(session, wiki, a.user, title="Travel")
    dragged = await client.post(
        a.g(f"/wiki-pages/{loose.id}/move"),
        headers=a.headers,
        json={"parent_page_id": kitchen.id, "position": 0},
    )
    assert dragged.status_code == 200, dragged.text
    assert dragged.json()["parent_page_id"] == kitchen.id
    whole = ["Kitchen", "Travel", "Combat", "Bar"]
    listed = await client.get(tree, headers=a.headers)
    assert [p["title"] for p in listed.json()["items"]] == whole

    for parent_id, detail in (
        (filed.json()["id"], "WIKI_PAGE_PARENT_DESCENDANT"),
        (kitchen.id, "WIKI_PAGE_PARENT_ITSELF"),
    ):
        response = await client.post(
            a.g(f"/wiki-pages/{kitchen.id}/move"),
            headers=a.headers,
            json={"parent_page_id": parent_id, "position": 0},
        )
        assert response.status_code == 400, response.text
        assert response.json()["code"] == detail

    trashed = await client.delete(a.g(f"/wiki-pages/{kitchen.id}"), headers=a.headers)
    assert trashed.status_code == 204, trashed.text
    listed = await client.get(tree, headers=a.headers)
    assert [p["title"] for p in listed.json()["items"]] == ["Bar"]
    restored = await client.post(
        a.g(f"/trash/wiki_page/{kitchen.id}/restore"), headers=a.headers
    )
    assert restored.status_code == 200, restored.text
    listed = await client.get(tree, headers=a.headers)
    assert [p["title"] for p in listed.json()["items"]] == whole


def _body(tag: str, heading: str) -> dict:
    """A Lexical body holding one heading, nested a level down, and a paragraph."""
    return {
        "root": {
            "type": "root",
            "children": [
                {"type": "paragraph", "children": [{"type": "text", "text": "Intro"}]},
                {
                    "type": "quote",
                    "children": [
                        {
                            "type": "heading",
                            "tag": tag,
                            "children": [{"type": "text", "text": heading}],
                        }
                    ],
                },
            ],
        }
    }


async def test_a_file_put_in_a_wiki_is_one_of_its_rows(
    client: AsyncClient, acting_user, session
):
    """A file joins by an edge and is listed as a row: its headings drawn like a
    page's, its file type named, never a draft. It is moved like a row, and
    moving a page counts it. Taking it out leaves the file and drops its place,
    so it is listed last when put back."""
    from app.core.file_types import FileType

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _wikis_enabled(session, a.initiative)
    wiki = await create_wiki(session, a.initiative, a.user)
    tree = a.g(f"/wikis/{wiki.id}/pages")
    first = await create_wiki_page(
        session, wiki, a.user, title="First", content=_body("h1", "Opening")
    )
    await create_wiki_page(session, wiki, a.user, title="Second")
    file = await create_file(
        session,
        a.initiative,
        a.user,
        name="Borrowed",
        content=_body("h3", "Loot table"),
    )
    sheet = await create_file(
        session, a.initiative, a.user, name="Budget", file_type=FileType.sheet
    )
    in_wiki = a.g(f"/wikis/{wiki.id}/files/{file.id}")

    put = await client.put(in_wiki, headers=a.headers)
    assert put.status_code == 204, put.text
    listed = await client.get(tree, headers=a.headers)
    rows = {row["title"]: row for row in listed.json()["items"]}
    assert {
        title: (rows[title]["kind"], rows[title]["headings"])
        for title in ("First", "Borrowed")
    } == {
        "First": ("page", [{"text": "Opening", "level": 1, "anchor": "opening"}]),
        "Borrowed": (
            "file",
            [{"text": "Loot table", "level": 3, "anchor": "loot-table"}],
        ),
    }
    assert rows["Borrowed"]["is_draft"] is False

    moved_page = await client.post(
        a.g(f"/wiki-pages/{first.id}/move"), headers=a.headers, json={"position": 2}
    )
    assert moved_page.status_code == 200, moved_page.text
    listed = await client.get(tree, headers=a.headers)
    assert [row["title"] for row in listed.json()["items"]] == [
        "Second",
        "Borrowed",
        "First",
    ]

    moved_file = await client.post(
        f"{in_wiki}/move", headers=a.headers, json={"position": 0}
    )
    assert moved_file.status_code == 204, moved_file.text
    listed = await client.get(tree, headers=a.headers)
    assert [row["title"] for row in listed.json()["items"]] == [
        "Borrowed",
        "Second",
        "First",
    ]

    removed = await client.delete(in_wiki, headers=a.headers)
    assert removed.status_code == 204, removed.text
    listed = await client.get(tree, headers=a.headers)
    assert [row["title"] for row in listed.json()["items"]] == ["Second", "First"]
    still_there = await client.get(a.g(f"/files/{file.id}"), headers=a.headers)
    assert still_there.status_code == 200
    await client.put(in_wiki, headers=a.headers)
    listed = await client.get(tree, headers=a.headers)
    assert [row["title"] for row in listed.json()["items"]] == [
        "Second",
        "First",
        "Borrowed",
    ]

    await client.put(a.g(f"/wikis/{wiki.id}/files/{sheet.id}"), headers=a.headers)
    listed = await client.get(tree, headers=a.headers)
    rows = {row["title"]: row for row in listed.json()["items"]}
    assert rows["Budget"]["file_type"] == "sheet"
    assert rows["First"]["file_type"] is None


async def test_a_file_is_filed_under_a_page_of_its_own_wiki(
    client: AsyncClient, acting_user, session
):
    """A file's parent page is recorded by the wiki like its position, a page
    moved beside it counts it, and a page of another wiki is not found. With
    its page trashed the file is listed at the top level, and restoring the
    page puts it back under it."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _wikis_enabled(session, a.initiative)
    wiki = await create_wiki(session, a.initiative, a.user)
    tree = a.g(f"/wikis/{wiki.id}/pages")
    rules = await create_wiki_page(session, wiki, a.user, title="Rules")
    await create_wiki_page(
        session, wiki, a.user, title="Combat", parent_page_id=rules.id, position=0
    )
    await create_wiki_page(session, wiki, a.user, title="Afterwards")
    other = await create_wiki(session, a.initiative, a.user, name="Elsewhere")
    elsewhere = await create_wiki_page(session, other, a.user, title="Not here")
    file = await create_file(session, a.initiative, a.user, name="Borrowed")
    in_wiki = a.g(f"/wikis/{wiki.id}/files/{file.id}")
    await client.put(in_wiki, headers=a.headers)

    moved = await client.post(
        f"{in_wiki}/move",
        headers=a.headers,
        json={"parent_page_id": rules.id, "position": 1},
    )
    assert moved.status_code == 204, moved.text
    rows = (await client.get(tree, headers=a.headers)).json()["items"]
    assert [row["title"] for row in rows] == [
        "Rules",
        "Combat",
        "Borrowed",
        "Afterwards",
    ]
    borrowed = next(row for row in rows if row["kind"] == "file")
    assert borrowed["parent_page_id"] == rules.id

    loose = await create_wiki_page(session, wiki, a.user, title="Travel")
    await client.post(
        a.g(f"/wiki-pages/{loose.id}/move"),
        headers=a.headers,
        json={"parent_page_id": rules.id, "position": 2},
    )
    filed = ["Rules", "Combat", "Borrowed", "Travel", "Afterwards"]
    listed = await client.get(tree, headers=a.headers)
    assert [row["title"] for row in listed.json()["items"]] == filed

    foreign = await client.post(
        f"{in_wiki}/move",
        headers=a.headers,
        json={"parent_page_id": elsewhere.id, "position": 0},
    )
    assert foreign.status_code == 404, foreign.text
    assert foreign.json() == refusal_body(KINDS["wiki_page"].not_found())

    await client.delete(a.g(f"/wiki-pages/{rules.id}"), headers=a.headers)
    rows = (await client.get(tree, headers=a.headers)).json()["items"]
    assert {row["title"]: row["parent_page_id"] for row in rows} == {
        "Borrowed": None,
        "Afterwards": None,
    }
    await client.post(a.g(f"/trash/wiki_page/{rules.id}/restore"), headers=a.headers)
    rows = (await client.get(tree, headers=a.headers)).json()["items"]
    assert [row["title"] for row in rows] == filed
    assert rows[2]["parent_page_id"] == rules.id

    unfiled = await client.post(
        f"{in_wiki}/move", headers=a.headers, json={"position": 0}
    )
    assert unfiled.status_code == 204, unfiled.text
    rows = (await client.get(tree, headers=a.headers)).json()["items"]
    assert rows[0]["title"] == "Borrowed" and rows[0]["parent_page_id"] is None


async def test_a_page_part_of_another_wiki_is_one_of_its_rows(
    client: AsyncClient, acting_user, session
):
    """A page joins another wiki by a ``part_of`` edge and is listed there as a
    row of its own wiki's, without its sub-pages and with nothing under it. It
    is placed there by whoever writes that wiki, which a copy of the wiki
    keeps and its own wiki does not see; a page that is not part of the wiki is
    not found. Who cannot open its own wiki is not shown it."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    b = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=a.initiative
    )
    await _wikis_enabled(session, a.initiative)
    handbook = await create_wiki(session, a.initiative, a.user, name="Handbook")
    rules = await create_wiki_page(session, handbook, a.user, title="Rules")
    last = await create_wiki_page(session, handbook, a.user, title="Last", position=1)
    home = await create_wiki(session, a.initiative, b.user, name="Home")
    await create_wiki_page(session, home, b.user, title="Opening")
    shared = await create_wiki_page(session, home, b.user, title="Shared", position=1)
    await create_wiki_page(
        session, home, b.user, title="Its own", parent_page_id=shared.id
    )

    async def rows(actor, wiki_id: int) -> list[tuple]:
        listed = await client.get(a.g(f"/wikis/{wiki_id}/pages"), headers=actor.headers)
        return [
            (row["title"], row["wiki_id"], row["parent_page_id"])
            for row in listed.json()["items"]
        ]

    async def place(**where) -> int:
        moved = await client.post(
            a.g(f"/wiki-pages/{shared.id}/move"),
            headers=a.headers,
            json={"wiki_id": handbook.id, **where},
        )
        return moved.status_code

    assert await place(position=0) == 404
    await create_relationship(
        session,
        a.guild,
        source=("wiki_page", shared.id),
        target=("wiki", handbook.id),
        relationship_type=RelationshipType.part_of,
    )
    own_rows = await rows(b, home.id)
    in_handbook = [("Rules", handbook.id, None), ("Last", handbook.id, None)]
    assert await rows(a, handbook.id) == [*in_handbook, ("Shared", home.id, None)]

    assert await place(position=0, parent_page_id=last.id) == 200
    assert await place(position=0, parent_page_id=rules.id) == 200
    filed = [in_handbook[0], ("Shared", home.id, rules.id), in_handbook[1]]
    assert await rows(a, handbook.id) == filed
    assert await rows(b, home.id) == own_rows
    # A copy keeps the links whoever makes it may make.
    await create_resource_grant(
        session, handbook, level=ResourceAccessLevel.write, user=b.user
    )
    copy = await client.post(a.g(f"/wikis/{handbook.id}/duplicate"), headers=b.headers)
    assert copy.status_code == 201, copy.text
    assert [title for title, *_ in await rows(b, copy.json()["id"])] == [
        title for title, *_ in filed
    ]

    await strip_non_owner_grants(session, home, b.user.id)
    assert await rows(a, handbook.id) == in_handbook


async def test_a_page_body_saved_over_rest_links_and_yields_to_a_live_session(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """A body saved with no live session clears the stored Yjs state, and the
    page it names lists the backlink. A write naming a version since changed is
    refused; while a live session owns the body, a REST body is refused and a
    rename is not."""
    from app.services.tenant.collaboration import collaboration_manager

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _wikis_enabled(session, a.initiative)
    wiki = await create_wiki(session, a.initiative, a.user)
    target = await create_wiki_page(session, wiki, a.user, title="The bar float")
    page = await create_wiki_page(
        session, wiki, a.user, title="Opening up", yjs_state=b"stale yjs blob"
    )
    url = a.g(f"/wiki-pages/{page.id}")

    # The mention node the editor writes, naming the other page by kind and id.
    names_target = {
        "root": {
            "type": "root",
            "children": [
                {
                    "type": "paragraph",
                    "children": [
                        {
                            "type": "entity-mention",
                            "entityType": "wiki_page",
                            "entityId": target.id,
                            "text": "The bar float",
                        }
                    ],
                }
            ],
        }
    }
    version = (await client.get(url, headers=a.headers)).json()["content_version"]
    taken = await client.patch(
        url,
        headers=a.headers,
        json={"content": names_target, "content_version": version},
    )
    assert taken.status_code == 200, taken.text
    await session.refresh(page, ["yjs_state"])
    assert page.yjs_state is None
    stale = await client.patch(
        url,
        headers=a.headers,
        json={"content": lexical_body("third"), "content_version": version},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "CONTENT_CHANGED"

    links = await client.get(
        a.g("/relationships"),
        headers=a.headers,
        params={"entity": f"wiki_page:{target.id}"},
    )
    assert links.status_code == 200, links.text
    [incoming] = links.json()["items"]
    assert incoming["direction"] == "inbound"
    assert (incoming["other"]["type"], incoming["other"]["id"]) == (
        "wiki_page",
        page.id,
    )
    # The far end carries its tool and tool id.
    assert incoming["other"]["tool"] == "wiki"
    assert incoming["other"]["tool_id"] == wiki.id

    monkeypatch.setattr(
        collaboration_manager,
        "live_room",
        # A room with somebody in it, which owns the body.
        lambda *_a: SimpleNamespace(renders_content=False),
    )
    refused = await client.patch(
        url, headers=a.headers, json={"content": {"root": "written outside"}}
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "LIVE_SESSION_OWNS_CONTENT"
    await session.refresh(page, ["content"])
    assert page.content != {"root": "written outside"}
    renamed = await client.patch(url, headers=a.headers, json={"title": "Renamed"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["title"] == "Renamed"


async def test_a_copy_takes_published_pages_in_their_tree(
    client: AsyncClient, acting_user, session
):
    """A copied wiki leaves drafts behind; a published page or borrowed file
    under a draft moves up to the draft's own parent, and the home page points
    at its copy. A copied page goes last where it is filed, without its
    sub-pages."""
    from sqlmodel import select

    from app.models.tenant.wiki import Wiki, WikiPage
    from app.testing import route_session_to_guild

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _wikis_enabled(session, a.initiative)
    wiki = await create_wiki(session, a.initiative, a.user)
    home = await create_wiki_page(session, wiki, a.user, title="Home")
    draft = await create_wiki_page(
        session, wiki, a.user, title="Draft", parent_page_id=home.id, is_draft=True
    )
    await create_wiki_page(session, wiki, a.user, title="Leaf", parent_page_id=draft.id)
    file = await create_file(session, a.initiative, a.user, name="Borrowed")
    wiki = await session.get(Wiki, wiki.id)
    wiki.home_page_id = home.id
    session.add(wiki)
    await session.commit()
    await client.put(a.g(f"/wikis/{wiki.id}/files/{file.id}"), headers=a.headers)
    await client.post(
        a.g(f"/wikis/{wiki.id}/files/{file.id}/move"),
        headers=a.headers,
        json={"parent_page_id": draft.id, "position": 0},
    )

    response = await client.post(a.g(f"/wikis/{wiki.id}/duplicate"), headers=a.headers)

    assert response.status_code == 201, response.text
    copy_id = response.json()["id"]
    await route_session_to_guild(session, a.guild.id)
    pages = {
        page.title: page
        for page in (
            await session.exec(select(WikiPage).where(WikiPage.wiki_id == copy_id))
        ).all()
    }
    assert set(pages) == {"Home", "Leaf"}
    assert pages["Leaf"].parent_page_id == pages["Home"].id
    copied = (
        await session.exec(
            select(Wiki)
            .where(Wiki.id == copy_id)
            .execution_options(populate_existing=True)
        )
    ).one()
    assert copied.home_page_id == pages["Home"].id
    listed = await client.get(a.g(f"/wikis/{copy_id}/pages"), headers=a.headers)
    (borrowed,) = [row for row in listed.json()["items"] if row["kind"] == "file"]
    assert borrowed["parent_page_id"] == pages["Home"].id

    rulebook = await create_wiki(session, a.initiative, a.user)
    rules = await create_wiki_page(session, rulebook, a.user, title="Rules")
    combat, travel = [
        await create_wiki_page(
            session, rulebook, a.user, title=title, parent_page_id=rules.id, position=n
        )
        for n, title in enumerate(("Combat", "Travel"))
    ]
    await create_wiki_page(
        session, rulebook, a.user, title="Grapple", parent_page_id=combat.id
    )
    duplicated = await client.post(
        a.g(f"/wiki-pages/{combat.id}/duplicate"), headers=a.headers
    )
    assert duplicated.status_code == 201, duplicated.text
    copy = duplicated.json()
    assert (copy["title"], copy["slug"], copy["parent_page_id"]) == (
        "Combat (Copy)",
        "combat-copy",
        rules.id,
    )
    assert copy["position"] > travel.position
    listed = await client.get(a.g(f"/wikis/{rulebook.id}/pages"), headers=a.headers)
    titles = [row["title"] for row in listed.json()["items"]]
    assert titles.count("Grapple") == 1
