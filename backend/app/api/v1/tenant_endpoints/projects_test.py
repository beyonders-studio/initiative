"""
Integration tests for the project endpoints: listing, creating (blank and from
a template), duplicating, updating, deleting, reordering and the assignable
roster.

Sharing and archiving are proved for every tool in ``tool_grants_test`` and
``archive_test``.
"""

import json
from dataclasses import replace
from datetime import UTC, date, datetime

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.relationships import RelationshipType
from app.core.search import SearchEntityType
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant.initiative import InitiativeRoleModel
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.task import TaskStatus, TaskStatusCategory
from app.services.tenant import tags as tags_service
from app.testing import (
    checklist_items,
    refusal_body,
    route_session_to_guild,
    switch_tools,
)
from app.testing.factories import (
    create_file,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_project,
    create_relationship,
    create_resource_grant,
    create_tag,
    create_task,
    create_task_status,
)


async def test_people_search_names_who_can_open_the_project(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Who may be named on a project's tasks is everyone who can open it: the
    owner and every member it is shared with, at any level, but not a member it
    is not shared with, and the caller must open it too. Returns the slim
    UserSummary envelope. The slim list computes ``can`` from those grants, and
    its writable list keeps what ``can.edit`` says."""
    # Every handle here is stated, the owner's included. The searches below
    # assert an exact result set, and an account that seeds no handle gets
    # ``{adjective}-{noun}`` — one of whose nouns is ``quill``, which the term
    # this test filters on is a fragment of.
    admin = await acting_user(
        guild_role=CommunityRole.admin, initiative=True, username="sparrow"
    )
    project = await create_project(
        session, admin.initiative, admin.user, name="Assignable Project"
    )

    writer = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
        username="quill",
    )
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
        username="lantern",
    )
    # A member of the initiative with no grant at all.
    none = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
        username="thistle",
    )
    # A guild member outside the initiative.
    outsider = await acting_user(
        guild_role=CommunityRole.member, guild=admin.guild, username="heron"
    )

    await create_resource_grant(
        session, project, user=writer.user, level=ResourceAccessLevel.write
    )
    await create_resource_grant(session, project, user=reader.user)

    can_open = {"tool": "project", "resource_id": project.id}
    response = await client.get(
        admin.g("/users/search"), headers=admin.headers, params=can_open
    )

    assert response.status_code == 200
    body = response.json()
    handles = {item["username"] for item in body["items"]}
    # Everyone who can open the project can be named on its tasks.
    assert {admin.user.username, "quill", "lantern"} <= handles
    # A member it is not shared with cannot.
    assert "thistle" not in handles
    # Slim projection shape.
    assert set(body["items"][0].keys()) == {
        "id",
        "username",
        "discriminator",
        "display_name",
        "avatar_url",
        "status",
        "profile_decorations",
        "custom_status",
        "community_role",
    }
    # Asserted as a value, not only as a key: the schema leaves it unset, so a
    # key-set check passes just as happily on an endpoint that never fills it
    # in.
    by_username = {item["username"]: item for item in body["items"]}
    assert by_username[admin.user.username]["community_role"] == "admin"
    assert by_username["quill"]["community_role"] == "member"

    # The filter matches what the guild renders — the handle always.
    response = await client.get(
        admin.g("/users/search"),
        headers=admin.headers,
        params={**can_open, "search": "quil"},
    )
    assert response.status_code == 200
    body = response.json()
    assert [item["username"] for item in body["items"]] == ["quill"]

    # And the name she set in this guild.
    await create_guild_membership(
        session, user=writer.user, guild=admin.guild, display_name="Wanda Writer"
    )
    response = await client.get(
        admin.g("/users/search"),
        headers=admin.headers,
        params={**can_open, "search": "Wanda"},
    )
    assert [item["username"] for item in response.json()["items"]] == ["quill"]

    # Id filter (a picker resolving stored ids into handles) narrows the same
    # set — a member it is not shared with is not resolvable through it.
    response = await client.get(
        admin.g("/users/search"),
        headers=admin.headers,
        params={**can_open, "user_id": [writer.user.id, none.user.id]},
    )
    assert response.status_code == 200
    body = response.json()
    assert [item["username"] for item in body["items"]] == ["quill"]

    # RLS hides the initiative's content from a non-member → 404.
    response = await client.get(
        outsider.g("/users/search"), headers=outsider.headers, params=can_open
    )
    assert response.status_code in (403, 404)

    read_only = await create_project(session, admin.initiative, admin.user)
    await create_resource_grant(
        session, read_only, user=writer.user, level=ResourceAccessLevel.read
    )
    response = await client.get(writer.g("/projects?slim=true"), headers=writer.headers)
    assert response.status_code == 200
    item = next(p for p in response.json()["items"] if p["id"] == project.id)
    assert (item["can"]["edit"], item["can"]["delete"]) == (True, False)
    writable = await client.get(
        writer.g("/projects?slim=true&writable=true"), headers=writer.headers
    )
    assert writable.status_code == 200
    assert [p["id"] for p in writable.json()["items"]] == [project.id]


async def test_listing_and_reading_projects(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The list leaves archived projects out unless asked, is narrowed to one
    initiative in SQL (count included, or the pager would offer empty pages)
    and otherwise spans initiatives as one unpaged window, searches by word
    prefix through the index, pages in SQL, and slims down on request. The
    detail read carries the task statuses, ordered by position; the list leaves
    them out. Another guild's projects never reach it. An initiative that has
    turned projects off neither lists them, not even to a guild admin, nor
    takes a new one."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    other_initiative = await create_initiative(session, admin.guild, admin.user)
    mine = await create_project(session, admin.initiative, admin.user, name="Mine")
    theirs = await create_project(session, other_initiative, admin.user, name="Theirs")
    archived = await create_project(
        session, admin.initiative, admin.user, archived_at=datetime.now(UTC)
    )
    done = await create_task_status(
        session, mine, name="Done", category=TaskStatusCategory.done, position=1
    )
    backlog = await create_task_status(
        session, mine, name="Backlog", category=TaskStatusCategory.backlog, position=0
    )

    response = await client.get(admin.g("/projects"), headers=admin.headers)
    assert response.status_code == 200
    body = response.json()
    assert {p["id"] for p in body["items"]} == {mine.id, theirs.id}
    assert (body["page"], body["page_size"], body["total_count"]) == (1, 0, 2)
    assert (body["has_next"], body["has_prev"]) == (False, False)
    assert [item["task_statuses"] for item in body["items"]] == [[], []]

    response = await client.get(
        admin.g("/projects?archived=true"), headers=admin.headers
    )
    assert response.status_code == 200
    assert archived.id in {p["id"] for p in response.json()["items"]}

    response = await client.get(
        admin.g(f"/projects?initiative_id={admin.initiative.id}"),
        headers=admin.headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert {p["id"] for p in body["items"]} == {mine.id}
    assert body["total_count"] == 1

    response = await client.get(admin.g(f"/projects/{mine.id}"), headers=admin.headers)
    assert response.status_code == 200
    assert (response.json()["id"], response.json()["name"]) == (mine.id, "Mine")
    statuses = response.json()["task_statuses"]
    assert [s["id"] for s in statuses] == [backlog.id, done.id]
    assert [s["category"] for s in statuses] == ["backlog", "done"]

    # Slim keeps id/name/initiative/can but drops the heavy relationships.
    response = await client.get(admin.g("/projects?slim=true"), headers=admin.headers)
    assert response.status_code == 200
    item = next(p for p in response.json()["items"] if p["id"] == mine.id)
    assert item["name"] == "Mine"
    assert item["initiative_id"] == admin.initiative.id
    # Guild admin holds the owner's rung on every project.
    assert item["can"]["delete"] is True
    assert item["grants"] == []
    assert item["tags"] == []
    assert item["initiative"] is None

    # Not a substring match on the name: a partial word finds it, and the words
    # around it do. Punctuation is not a word, so a bare ``%`` has nothing to
    # match — which reads better than the unfiltered list.
    alpha = await create_project(session, admin.initiative, admin.user, name="Alpha")
    await create_project(session, admin.initiative, admin.user, name="50% done")

    async def found(term: str) -> list[tuple[int, str]]:
        response = await client.get(
            admin.g("/projects"), params={"search": term}, headers=admin.headers
        )
        assert response.status_code == 200
        return [(p["id"], p["name"]) for p in response.json()["items"]]

    assert await found("alph") == [(alpha.id, "Alpha")]
    assert await found("%") == []
    assert [name for _, name in await found("done")] == ["50% done"]

    # total_count reflects the full matching set even when a page truncates
    # it, and pages don't overlap.
    response = await client.get(
        admin.g("/projects?page=1&page_size=2"), headers=admin.headers
    )
    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 2
    assert body["total_count"] >= 3
    assert body["has_next"] is True
    page2 = await client.get(
        admin.g("/projects?page=2&page_size=2"), headers=admin.headers
    )
    assert page2.status_code == 200
    ids_p1 = {p["id"] for p in body["items"]}
    ids_p2 = {p["id"] for p in page2.json()["items"]}
    assert ids_p1.isdisjoint(ids_p2)

    # The RLS leg admits a guild admin so a maintenance sweep can reach the
    # rows; a list is not where that exemption should surface. A create says
    # so rather than letting RLS drop the row.
    await switch_tools(session, admin.initiative, {Tool.project: False})
    listed = await client.get(admin.g("/projects"), headers=admin.headers)
    assert listed.status_code == 200
    assert [p["id"] for p in listed.json()["items"]] == [theirs.id]
    response = await client.post(
        admin.g("/projects"),
        headers=admin.headers,
        json={"name": "Nope", "initiative_id": admin.initiative.id},
    )
    assert response.status_code == 403
    assert response.json() == refusal_body(Tool.project.disabled())

    # The same user is a guild admin in a second guild. Under schema-per-guild
    # ids are per-schema, so mine.id may collide with a guild 2 project — but it
    # must never resolve to this guild's.
    guild2 = await create_guild(session, name="Guild 2")
    await create_guild_membership(
        session, user=admin.user, guild=guild2, role=CommunityRole.admin
    )
    initiative2 = await create_initiative(session, guild2, admin.user)
    await create_project(session, initiative2, admin.user, name="Guild 2 Project")
    response = await client.get(admin.g("/projects"), headers=admin.headers)
    names = {p["name"] for p in response.json()["items"]}
    assert "Theirs" in names
    assert "Guild 2 Project" not in names
    response = await client.get(
        replace(admin, guild=guild2).g(f"/projects/{mine.id}"), headers=admin.headers
    )
    if response.status_code == 200:
        assert response.json()["name"] != "Mine"
    else:
        assert response.status_code == 404


async def test_project_counts_and_the_sharing_a_new_project_takes(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Grouped counts mirror the default list: visible, non-archived,
    non-template projects only, with no entry for unjoined initiatives. The
    creator owns what they make: ``owner_id`` is not a field, and an
    owner-level grant is not taken. Named people and the initiative's own roles
    are shared with; a role from another initiative is dropped."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    other = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    other_initiative = await create_initiative(session, admin.guild, admin.user)

    await create_project(session, admin.initiative, member.user, name="Member project")
    await create_project(session, admin.initiative, admin.user, name="Admin project")
    await create_project(
        session,
        admin.initiative,
        admin.user,
        name="Archived",
        archived_at=datetime.now(UTC),
    )
    await create_project(
        session, admin.initiative, admin.user, name="Template", is_template=True
    )
    await create_project(session, other_initiative, admin.user, name="Other project")

    # Guild admin: the counts span initiatives, so they count what reaches
    # the reader — the admin's own project in each, not the member's beside it.
    response = await client.get(
        admin.g("/tools/counts/by-initiative"), headers=admin.headers
    )
    assert response.status_code == 200
    assert response.json()["counts"]["project"] == {
        str(admin.initiative.id): 1,
        str(other_initiative.id): 1,
    }
    # Member: only projects shared with them, and no entry for initiatives
    # they are not in.
    response = await client.get(
        member.g("/tools/counts/by-initiative"), headers=member.headers
    )
    assert response.status_code == 200
    assert response.json()["counts"]["project"] == {str(admin.initiative.id): 1}

    member_role, foreign_role = [
        (
            await session.exec(
                select(InitiativeRoleModel.id).where(
                    InitiativeRoleModel.initiative_id == initiative.id,
                    InitiativeRoleModel.name == "member",
                )
            )
        ).one()
        for initiative in (admin.initiative, other_initiative)
    ]
    response = await client.post(
        admin.g("/projects"),
        headers=admin.headers,
        json={
            "name": "Shared",
            "initiative_id": admin.initiative.id,
            "owner_id": member.user.id,
            "grants": [
                {"user_id": member.user.id, "level": "write"},
                {"user_id": other.user.id, "level": "owner"},
                {"role_id": member_role, "level": "read"},
                {"role_id": foreign_role, "level": "read"},
            ],
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["owner_id"] == admin.user.id
    assert {(g["level"], g["user_id"], g["role_id"]) for g in data["grants"]} == {
        ("owner", admin.user.id, None),
        ("write", member.user.id, None),
        ("read", None, member_role),
    }


async def test_a_member_reorders_creates_dates_and_duplicates_projects(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Reordering puts the named projects first, in that order, and the rest
    follow in the order they held. A new project's dates round-trip and are
    optional, and omitting ``grants`` shares it read-only with every initiative
    member beside the owner. A patch sets either date on its own and clears it
    with null. A duplicate takes the project's layouts, with a preset's
    statuses the copy's own."""
    user = await acting_user(guild_role=CommunityRole.member, initiative=True)
    first, second, third = [
        await create_project(session, user.initiative, user.user, name=name)
        for name in ("First", "Second", "Third")
    ]
    url = user.g("/projects/reorder")

    async def listed() -> list[int]:
        response = await client.get(user.g("/projects"), headers=user.headers)
        return [p["id"] for p in response.json()["items"]]

    # A place is kept on the reader's row for the project, beside a bookmark.
    await client.put(
        user.g(f"/personal-items/bookmark/project/{third.id}"), headers=user.headers
    )
    moved = await client.post(
        url, headers=user.headers, json={"project_ids": [third.id]}
    )
    assert moved.status_code == 204, moved.text
    assert await listed() == [third.id, first.id, second.id]
    state = await client.get(
        user.g(f"/personal-items/project/{third.id}"), headers=user.headers
    )
    assert state.json()["bookmarked_at"]
    # The order it already holds changes nothing.
    kept = await client.post(
        url, headers=user.headers, json={"project_ids": [third.id, first.id]}
    )
    assert kept.status_code == 204, kept.text
    assert await listed() == [third.id, first.id, second.id]

    response = await client.post(
        user.g("/projects"),
        headers=user.headers,
        json={
            "name": "Scheduled Project",
            "description": "Project description",
            "initiative_id": user.initiative.id,
            "start_date": "2026-03-02",
            "end_date": "2026-09-30",
        },
    )
    assert response.status_code == 201
    created = response.json()
    assert created["name"] == "Scheduled Project"
    assert created["description"] == "Project description"
    assert created["initiative"]["id"] == user.initiative.id
    assert (created["start_date"], created["end_date"]) == ("2026-03-02", "2026-09-30")
    assert {
        (g["level"], g["user_id"], g["all_initiative_members"])
        for g in created["grants"]
    } == {("owner", user.user.id, False), ("read", None, True)}
    assert created["can"]["delete"] is True
    listed_items = (await client.get(user.g("/projects"), headers=user.headers)).json()[
        "items"
    ]
    item = next(p for p in listed_items if p["id"] == created["id"])
    assert (item["start_date"], item["end_date"]) == ("2026-03-02", "2026-09-30")
    undated = await client.post(
        user.g("/projects"),
        headers=user.headers,
        json={"name": "Undated Project", "initiative_id": user.initiative.id},
    )
    assert undated.status_code == 201
    assert (undated.json()["start_date"], undated.json()["end_date"]) == (None, None)

    project_url = user.g(f"/projects/{second.id}")
    set_end_only = await client.patch(
        project_url, headers=user.headers, json={"end_date": "2026-12-31"}
    )
    assert set_end_only.status_code == 200
    assert set_end_only.json()["end_date"] == "2026-12-31"
    assert set_end_only.json()["start_date"] is None
    # Omitted fields stay untouched; an explicit null clears.
    add_start = await client.patch(
        project_url, headers=user.headers, json={"start_date": "2026-01-05"}
    )
    assert add_start.status_code == 200
    assert add_start.json()["start_date"] == "2026-01-05"
    assert add_start.json()["end_date"] == "2026-12-31"
    cleared = await client.patch(
        project_url, headers=user.headers, json={"start_date": None, "end_date": None}
    )
    assert cleared.status_code == 200
    assert cleared.json()["start_date"] is None
    assert cleared.json()["end_date"] is None

    review = await create_task_status(session, first, name="Review")
    layouts_url = user.g("/layouts")
    source = {"tool": "project", "tool_id": first.id}
    in_review = {
        "name": "In review",
        "slug": "in-review",
        "filters": {"status_ids": [review.id]},
    }
    columns = {
        "kind": "table",
        "definition": {"columns": ["title", "dueDate"], "presets": [in_review]},
    }
    for path, body in (("", columns), ("/default", {"kind": "board"})):
        saved = await client.put(
            f"{layouts_url}{path}", params=source, json=body, headers=user.headers
        )
        assert saved.status_code == 200, saved.text
    duplicated = await client.post(
        user.g(f"/projects/{first.id}/duplicate"),
        json={"name": "Copy"},
        headers=user.headers,
    )
    assert duplicated.status_code == 201
    copied = (
        await client.get(
            layouts_url,
            params={"tool": "project", "tool_id": duplicated.json()["id"]},
            headers=user.headers,
        )
    ).json()
    layouts = {layout["kind"]: layout for layout in copied["layouts"]}
    assert layouts["table"]["definition"]["columns"] == ["title", "dueDate"]
    assert layouts["board"]["is_default"] is True
    await route_session_to_guild(session, user.guild.id)
    copied_review = (
        await session.exec(
            select(TaskStatus).where(
                TaskStatus.project_id == duplicated.json()["id"],
                TaskStatus.name == "Review",
            )
        )
    ).one()
    [preset] = layouts["table"]["definition"]["presets"]
    assert preset["filters"]["status_ids"] == [copied_review.id]


async def test_updating_and_deleting_a_project(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Its owner and a guild admin update and delete a project; a guild member
    outside the initiative gets 404 (RLS hides the row), as for one that is not
    there, and cannot create one in it either. A required field is omitted to
    keep it, never nulled."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    owner = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    project = await create_project(session, admin.initiative, owner.user)
    other = await create_project(session, admin.initiative, owner.user)
    url = f"/projects/{project.id}"

    response = await client.post(
        outsider.g("/projects"),
        headers=outsider.headers,
        json={"name": "Forbidden Project", "initiative_id": admin.initiative.id},
    )
    assert response.status_code == 404
    assert response.json()["code"] == "INITIATIVE_NOT_FOUND"
    for method, payload in (("PATCH", {"name": "Hacked Name"}), ("DELETE", None)):
        response = await client.request(
            method, outsider.g(url), headers=outsider.headers, json=payload
        )
        assert response.status_code == 404, method
    missing = await client.get(admin.g("/projects/99999"), headers=admin.headers)
    assert missing.status_code == 404

    response = await client.patch(
        owner.g(url),
        headers=owner.headers,
        json={"name": "Updated Name", "description": "Updated description"},
    )
    assert response.status_code == 200
    assert (response.json()["name"], response.json()["description"]) == (
        "Updated Name",
        "Updated description",
    )
    for field in ("name", "is_template"):
        response = await client.patch(
            owner.g(url), headers=owner.headers, json={field: None}
        )
        assert response.status_code == 422, field
    response = await client.patch(
        admin.g(url), headers=admin.headers, json={"name": "Admin Updated"}
    )
    assert response.status_code == 200
    assert response.json()["name"] == "Admin Updated"

    deleted = await client.delete(owner.g(url), headers=owner.headers)
    assert deleted.status_code == 204
    deleted = await client.delete(
        admin.g(f"/projects/{other.id}"), headers=admin.headers
    )
    assert deleted.status_code == 204


async def test_sharing_a_project_between_members(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Resaving the all-members grant does not collide with itself; a file
    attached to a project and shared with all initiative members is among its
    links for a plain member; and plain write renames but cannot pin."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )

    # ``replace_resource_grants`` deletes every non-owner grant and inserts the
    # kept set. One save hits both ways a sharing panel reaches the unique
    # grantee key: dropping a person beside the all-members grant, and changing
    # that grant's level.
    project = await create_project(session, owner.initiative, owner.user)
    await create_resource_grant(session, project, all_initiative_members=True)
    await create_resource_grant(
        session, project, user=member.user, level=ResourceAccessLevel.write
    )
    r = await client.put(
        owner.g(f"/projects/{project.id}/grants"),
        headers=owner.headers,
        json=[{"all_initiative_members": True, "level": "write"}],
    )
    assert r.status_code == 200, r.text
    assert [
        (g["level"], g["user_id"], g["all_initiative_members"])
        for g in r.json()["grants"]
        if g["level"] != "owner"
    ] == [("write", None, True)]

    # The project is shared too, so the member can open it at all.
    linked = await create_project(session, owner.initiative, owner.user)
    doc = await create_file(session, owner.initiative, owner.user)
    await create_resource_grant(session, linked, all_initiative_members=True)
    await create_resource_grant(session, doc, all_initiative_members=True)
    await create_relationship(
        session,
        owner.guild,
        source=(SearchEntityType.project, linked.id),
        target=(SearchEntityType.file, doc.id),
        created_by=owner.user.id,
    )
    r = await client.get(
        member.g(f"/relationships?entity=project:{linked.id}"),
        headers=member.headers,
    )
    assert r.status_code == 200, r.text
    assert doc.id in [link["other"]["id"] for link in r.json()["items"]]

    # Pinning lists the project in its initiative's sidebar, which is the
    # initiative's managers' to arrange; renaming is still plain write.
    pinned = await create_project(session, owner.initiative, owner.user)
    await create_resource_grant(
        session, pinned, user=member.user, level=ResourceAccessLevel.write
    )
    url = member.g(f"/projects/{pinned.id}")
    response = await client.patch(url, json={"pinned": True}, headers=member.headers)
    assert response.status_code == 403
    assert response.json()["code"] == "INITIATIVE_MANAGER_REQUIRED"
    response = await client.patch(
        url, json={"name": "Renamed by an editor"}, headers=member.headers
    )
    assert response.status_code == 200


def _as_utc(value: str) -> datetime:
    return datetime.fromisoformat(value)


async def _tasks_by_title(
    client: AsyncClient, actor, project_id: int
) -> dict[str, dict]:
    conditions = json.dumps([{"field": "project_id", "op": "eq", "value": project_id}])
    response = await client.get(
        actor.g(f"/tasks?conditions={conditions}"), headers=actor.headers
    )
    assert response.status_code == 200
    return {item["title"]: item for item in response.json()["items"]}


async def _relations_of(client: AsyncClient, actor, task_id: int) -> list[dict]:
    response = await client.get(
        actor.g(f"/relationships?entity=task:{task_id}"), headers=actor.headers
    )
    assert response.status_code == 200
    return response.json()["items"]


async def _template_with_dependency(session: AsyncSession, admin) -> tuple:
    """A template whose second task is blocked by its first, which has one
    checklist line ticked."""
    template = await create_project(
        session, admin.initiative, admin.user, name="Tpl", is_template=True
    )
    first = await create_task(
        session,
        template,
        title="Design",
        checklist=checklist_items("Sketch", done=True),
    )
    second = await create_task(session, template, title="Build")
    await create_relationship(
        session,
        admin.guild,
        source=(SearchEntityType.task, second.id),
        target=(SearchEntityType.task, first.id),
        relationship_type=RelationshipType.depends_on,
    )
    return template, first, second


async def test_a_project_from_a_template_is_anchored_on_its_new_dates(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Template task dates are re-anchored to the new project's dates: on its
    start (a task three weeks after the template's start lands three weeks
    after the new one, keeping its time of day; one repeating on the 15th stays
    on the 15th); on the earliest task date for an undated template; on the end
    when only an end is given; and not at all when neither is."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)

    async def from_template(template, name: str, **dates) -> dict[str, dict]:
        response = await client.post(
            admin.g("/projects"),
            headers=admin.headers,
            json={
                "name": name,
                "initiative_id": admin.initiative.id,
                "template_id": template.id,
                **dates,
            },
        )
        assert response.status_code == 201
        return await _tasks_by_title(client, admin, response.json()["id"])

    template = await create_project(
        session,
        admin.initiative,
        admin.user,
        name="Launch Template",
        is_template=True,
        start_date=date(2026, 1, 5),
        end_date=date(2026, 2, 2),
    )
    await create_task(
        session,
        template,
        title="Kickoff",
        start_date=datetime(2026, 1, 5, 9, 0, tzinfo=UTC),
        due_date=datetime(2026, 1, 7, 17, 0, tzinfo=UTC),
    )
    await create_task(
        session,
        template,
        title="Three weeks in",
        due_date=datetime(2026, 1, 26, 12, 0, tzinfo=UTC),
    )
    await create_task(
        session,
        template,
        title="Invoices",
        due_date=datetime(2026, 1, 15, 12, 0, tzinfo=UTC),
        recurrence="RRULE:FREQ=MONTHLY",
    )
    tasks = await from_template(
        template, "Spring Launch", start_date="2026-04-06", end_date="2026-05-04"
    )
    kickoff = tasks["Kickoff"]
    assert _as_utc(kickoff["start_date"]) == datetime(2026, 4, 6, 9, 0, tzinfo=UTC)
    assert _as_utc(kickoff["due_date"]) == datetime(2026, 4, 8, 17, 0, tzinfo=UTC)
    assert _as_utc(tasks["Three weeks in"]["due_date"]) == datetime(
        2026, 4, 27, 12, 0, tzinfo=UTC
    )
    assert _as_utc(tasks["Invoices"]["due_date"]) == datetime(
        2026, 4, 15, 12, 0, tzinfo=UTC
    )

    template = await create_project(
        session, admin.initiative, admin.user, name="Undated Template", is_template=True
    )
    await create_task(
        session,
        template,
        title="First",
        due_date=datetime(2026, 1, 5, 10, 0, tzinfo=UTC),
    )
    await create_task(
        session,
        template,
        title="Two weeks later",
        due_date=datetime(2026, 1, 19, 10, 0, tzinfo=UTC),
    )
    tasks = await from_template(template, "Summer Run", start_date="2026-06-01")
    assert _as_utc(tasks["First"]["due_date"]) == datetime(
        2026, 6, 1, 10, 0, tzinfo=UTC
    )
    assert _as_utc(tasks["Two weeks later"]["due_date"]) == datetime(
        2026, 6, 15, 10, 0, tzinfo=UTC
    )

    template = await create_project(
        session,
        admin.initiative,
        admin.user,
        name="Deadline Template",
        is_template=True,
        end_date=date(2026, 2, 2),
    )
    await create_task(
        session,
        template,
        title="Final review",
        due_date=datetime(2026, 1, 26, 15, 0, tzinfo=UTC),
    )
    tasks = await from_template(template, "Autumn Deadline", end_date="2026-08-31")
    assert _as_utc(tasks["Final review"]["due_date"]) == datetime(
        2026, 8, 24, 15, 0, tzinfo=UTC
    )

    template = await create_project(
        session,
        admin.initiative,
        admin.user,
        name="Plain Template",
        is_template=True,
        start_date=date(2026, 1, 5),
    )
    await create_task(
        session,
        template,
        title="Kickoff",
        start_date=datetime(2026, 1, 5, 9, 0, tzinfo=UTC),
        due_date=datetime(2026, 1, 26, 12, 0, tzinfo=UTC),
    )
    tasks = await from_template(template, "Undated Run")
    kickoff = tasks["Kickoff"]
    assert _as_utc(kickoff["start_date"]) == datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
    assert _as_utc(kickoff["due_date"]) == datetime(2026, 1, 26, 12, 0, tzinfo=UTC)


async def test_a_copy_carries_its_task_relations_tags_files_and_types(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A dependency between two template tasks lands between their copies, both
    ends remapped; the template's own tasks keep their edge and gain nothing
    pointing at the copies, and a copy made in another initiative leaves
    behind a link to something that stays in the template's. A duplicate keeps
    a symmetric relation to something outside the project as-is, puts each
    task's tags and the project's attached file on the copy, and starts a live
    project's checklists over. A template's types come with their pages, and
    each task is the copy's type of the same name."""
    from app.models.tenant.tool_layout import ToolLayout
    from app.services.tenant import task_types as task_types_service

    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)

    template, first, second = await _template_with_dependency(session, admin)
    elsewhere = await create_project(
        session, admin.initiative, admin.user, name="Elsewhere"
    )
    outside = await create_task(session, elsewhere, title="Outside")
    await create_relationship(
        session,
        admin.guild,
        source=(SearchEntityType.task, outside.id),
        target=(SearchEntityType.task, first.id),
        relationship_type=RelationshipType.related_to,
    )
    other_initiative = await create_initiative(session, admin.guild, admin.user)
    response = await client.post(
        admin.g("/projects"),
        headers=admin.headers,
        json={
            "name": "From template",
            "initiative_id": other_initiative.id,
            "template_id": template.id,
        },
    )
    assert response.status_code == 201
    tasks = await _tasks_by_title(client, admin, response.json()["id"])
    new_first, new_second = tasks["Design"], tasks["Build"]
    assert {new_first["id"], new_second["id"]}.isdisjoint({first.id, second.id})
    # A template is copied as written, ticks included.
    assert new_first["checklist_progress"] == {"completed": 1, "total": 1}
    blocked = await _relations_of(client, admin, new_second["id"])
    assert [
        (r["relationship_type"], r["direction"], r["other"]["id"]) for r in blocked
    ] == [("depends_on", "outbound", new_first["id"])]
    blocking = await _relations_of(client, admin, new_first["id"])
    assert [(r["direction"], r["other"]["id"]) for r in blocking] == [
        ("inbound", new_second["id"])
    ]
    original = await _relations_of(client, admin, first.id)
    assert sorted(r["other"]["id"] for r in original) == sorted([second.id, outside.id])

    source, first, second = await _template_with_dependency(session, admin)
    source.is_template = False
    session.add(source)
    design = await create_tag(session, admin.guild, name="design")
    build = await create_tag(session, admin.guild, name="build")
    for task, tag in ((first, design), (second, build)):
        await tags_service.set_entity_tags(
            session,
            tags_service.TAG_LINKS["task"],
            guild_id=admin.guild.id,
            entity_id=task.id,
            tag_ids=[tag.id],
        )
    await session.commit()
    outside = await create_task(session, elsewhere, title="Outside")
    await create_relationship(
        session,
        admin.guild,
        source=(SearchEntityType.task, outside.id),
        target=(SearchEntityType.task, first.id),
        relationship_type=RelationshipType.related_to,
    )
    attached = await create_file(session, admin.initiative, admin.user)
    await create_relationship(
        session,
        admin.guild,
        source=(SearchEntityType.project, source.id),
        target=(SearchEntityType.file, attached.id),
        relationship_type=RelationshipType.attached,
    )
    response = await client.post(
        admin.g(f"/projects/{source.id}/duplicate"),
        headers=admin.headers,
        json={"name": "Copy"},
    )
    assert response.status_code == 201
    copy_links = await client.get(
        admin.g(f"/relationships?entity=project:{response.json()['id']}"),
        headers=admin.headers,
    )
    assert [r["other"]["id"] for r in copy_links.json()["items"]] == [attached.id]
    tasks = await _tasks_by_title(client, admin, response.json()["id"])
    new_first, new_second = tasks["Design"], tasks["Build"]
    relations = await _relations_of(client, admin, new_first["id"])
    assert sorted(
        (r["relationship_type"], r["other"]["id"])
        for r in relations
        if r["relationship_type"] != RelationshipType.tagged_with
    ) == [
        ("depends_on", new_second["id"]),
        ("related_to", outside.id),
    ]
    assert [t["name"] for t in new_first["tags"]] == ["design"]
    assert [t["name"] for t in new_second["tags"]] == ["build"]
    assert new_first["checklist_progress"] == {"completed": 0, "total": 1}

    template = await create_project(
        session, admin.initiative, admin.user, name="Gig", is_template=True
    )
    await route_session_to_guild(session, admin.guild.id)
    types = await task_types_service.list_types(session, template.id)
    types[3].name = "Show"
    session.add(types[3])
    page = {"main": [{"type": "comments"}]}
    session.add(
        ToolLayout(
            initiative_id=admin.initiative.id,
            tool="project",
            tool_id=template.id,
            kind="task",
            task_type_id=types[3].id,
            definition=page,
        )
    )
    await session.commit()
    await create_task(session, template, title="Load in", task_type_id=types[3].id)
    response = await client.post(
        admin.g("/projects"),
        headers=admin.headers,
        json={
            "name": "Friday gig",
            "initiative_id": admin.initiative.id,
            "template_id": template.id,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    copied = {t["name"]: t["id"] for t in body["task_types"]}
    assert list(copied) == ["Task", "Bug", "Idea", "Show"]
    assert set(copied.values()).isdisjoint({t.id for t in types})
    tasks = await _tasks_by_title(client, admin, body["id"])
    assert tasks["Load in"]["task_type_id"] == copied["Show"]
    layouts = await client.get(
        admin.g("/layouts"),
        params={"tool": "project", "tool_id": body["id"]},
        headers=admin.headers,
    )
    changed = [
        (layout["task_type_id"], layout["definition"]["main"])
        for layout in layouts.json()["layouts"]
        if layout["kind"] == "task" and layout["updated_at"]
    ]
    assert changed == [(copied["Show"], page["main"])]


async def test_a_project_from_a_template_asks_its_approvers_again(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Each copy of a template's task asks who the template's asks, unanswered
    and asked by whoever makes the project, and tells them. One who can't open
    the new project is emptied there and holds the copy, as their leaving
    would, and isn't told."""
    from sqlalchemy import func

    from app.models.platform.notification import Notification, NotificationType
    from app.testing import drain_notices

    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    reader, outsider = [
        await acting_user(
            guild_role=CommunityRole.member,
            guild=admin.guild,
            initiative=admin.initiative,
            initiative_role="member",
        )
        for _ in range(2)
    ]
    template = await create_project(
        session, admin.initiative, admin.user, name="Tpl", is_template=True
    )
    for person in (reader, outsider):
        await create_resource_grant(session, template, user=person.user)
    task = await create_task(session, template, title="Sign off")
    asked = await client.patch(
        admin.g(f"/tasks/{task.id}"),
        headers=admin.headers,
        json={"add_approver_ids": [reader.user.id, outsider.user.id]},
    )
    assert asked.status_code == 200, asked.text

    async def told() -> dict[int, int]:
        await drain_notices()
        rows = await session.exec(
            select(Notification.user_id, func.count())
            .where(Notification.type == NotificationType.task_approval_requested)
            .group_by(Notification.user_id)
        )
        return dict(rows.all())

    assert await told() == {reader.user.id: 1, outsider.user.id: 1}
    response = await client.post(
        admin.g("/projects"),
        headers=admin.headers,
        json={
            "name": "From template",
            "initiative_id": admin.initiative.id,
            "template_id": template.id,
            "grants": [{"user_id": reader.user.id, "level": "read"}],
        },
    )
    assert response.status_code == 201, response.text
    copy = (await _tasks_by_title(client, admin, response.json()["id"]))["Sign off"]
    read = await client.get(admin.g(f"/tasks/{copy['id']}"), headers=admin.headers)
    assert read.status_code == 200, read.text
    approvals = {
        (a["approver"] and a["approver"]["id"], a["answer"], a["created_by"])
        for a in read.json()["approvals"]
    }
    assert approvals == {
        (None, None, admin.user.id),
        (reader.user.id, None, admin.user.id),
    }
    assert await told() == {reader.user.id: 2, outsider.user.id: 1}
