"""The one surface for links, in place of the five per-tool attach routes.

What it owes: the same gate the tables apply, the same refusal when a picker
reaches across initiatives, and an answer rendered from the side that asked —
so a caller never has to know that a symmetric edge is stored in node-id order.
"""

import json
from datetime import UTC, datetime

from httpx2 import AsyncClient
from sqlalchemy import text

from app.core.messages import KindMessages, RelationshipMessages
from app.core.relationships import RelationshipType
from app.models.platform.guild import CommunityRole
from app.models.tenant.relationship import EntityRelationship
from app.services.platform import app_settings as app_settings_service
from app.services.platform import rules
from app.testing import (
    add_counter,
    create_calendar_event,
    create_file,
    create_guest,
    create_guild_calendar,
    create_guild_membership,
    create_initiative,
    create_project,
    create_relationship,
    create_resource_grant,
    create_tag,
    create_task,
    create_user,
    get_auth_headers,
    install_tool_plugin,
)
from app.testing.routing import route_as
from app.testing.schema_harness import route_session_to_guild


def _url(a) -> str:
    return a.g("/relationships")


def _linking_body(file_id: int) -> dict:
    """A file body holding one ``[[ ]]`` link."""
    return {
        "root": {
            "children": [
                {
                    "type": "paragraph",
                    "children": [
                        {
                            "type": "entity-mention",
                            "entityType": "file",
                            "entityId": file_id,
                        }
                    ],
                }
            ]
        }
    }


async def test_a_link_is_made_read_from_either_side_taken_back_and_replaced(
    client: AsyncClient, acting_user, session
):
    """``attached`` is symmetric and stored once in node-id order, which the
    caller never has to know. Taking a link back is remembered — nothing else
    records that somebody linked two things and then took it back — and the
    pair links again, since the unique key covers live rows only."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    doc = await create_file(session, a.initiative, a.user)
    payload = {
        "source": {"type": "project", "id": a.project.id},
        "relationship_type": "attached",
        "target": {"type": "file", "id": doc.id},
    }

    created = await client.post(_url(a), headers=a.headers, json=payload)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["other"]["type"] == "file"
    assert body["other"]["id"] == doc.id
    assert body["other"]["title"] == doc.name
    assert body["other"]["initiative_id"] == a.initiative.id
    edge_id = body["id"]

    from_doc = await client.get(
        _url(a), headers=a.headers, params={"entity": f"file:{doc.id}"}
    )
    assert from_doc.status_code == 200, from_doc.text
    (edge,) = from_doc.json()["items"]
    assert edge["other"]["type"] == "project"
    assert edge["other"]["id"] == a.project.id

    # The pair named the other way round is the same edge, not a second one.
    reversed_payload = {**payload, "source": payload["target"]}
    reversed_payload["target"] = payload["source"]
    for again_body in (payload, reversed_payload):
        again = await client.post(_url(a), headers=a.headers, json=again_body)
        assert again.status_code == 409
        assert again.json()["code"] == RelationshipMessages.EXISTS

    removed = await client.delete(a.g(f"/relationships/{edge_id}"), headers=a.headers)
    assert removed.status_code == 204, removed.text
    listing = await client.get(
        _url(a), headers=a.headers, params={"entity": f"project:{a.project.id}"}
    )
    assert listing.json()["items"] == []
    await route_session_to_guild(session, a.guild.id)
    kept = await session.get(EntityRelationship, edge_id)
    assert kept is not None
    assert (kept.removed_at is not None, kept.removed_by) == (True, a.user.id)
    again = await client.post(_url(a), headers=a.headers, json=payload)
    assert again.status_code == 201, again.text
    assert again.json()["id"] != edge_id

    # A slice is replaced wholesale.
    first = await create_file(session, a.initiative, a.user, name="First")
    second = await create_file(session, a.initiative, a.user, name="Second")
    params = {
        "entity": f"project:{a.project.id}",
        "relationship_type": "attached",
        "other_type": "file",
    }
    set_one = await client.put(
        _url(a), headers=a.headers, params=params, json=[first.id]
    )
    assert set_one.status_code == 200, set_one.text
    assert [e["other"]["id"] for e in set_one.json()["items"]] == [first.id]
    set_other = await client.put(
        _url(a), headers=a.headers, params=params, json=[second.id]
    )
    assert set_other.status_code == 200, set_other.text
    assert [e["other"]["id"] for e in set_other.json()["items"]] == [second.id]


async def test_a_task_waits_on_another_thing_in_one_way_at_a_time(
    client: AsyncClient, acting_user, session
):
    """A link that names its ends changes the one the two have, ``depends_on``
    included, and nothing takes its place by saying less. Asking for
    ``depends_on`` finds every kind of it, and for one kind just that."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    ship, draft = [await create_task(session, a.project) for _ in range(2)]
    task, other, file, project = [
        {"type": kind, "id": row.id}
        for kind, row in (
            ("task", ship),
            ("task", draft),
            ("file", await create_file(session, a.initiative, a.user)),
            ("project", a.project),
        )
    ]

    async def post(rtype: str, target: dict = other, source: dict = task):
        return await client.post(
            _url(a),
            headers=a.headers,
            json={"source": source, "relationship_type": rtype, "target": target},
        )

    async def listed(rtype: str | None = None) -> list[str]:
        response = await client.get(
            _url(a),
            headers=a.headers,
            params={"entity": f"task:{task['id']}"}
            | ({"relationship_type": rtype} if rtype else {}),
        )
        assert response.status_code == 200, response.text
        return [edge["relationship_type"] for edge in response.json()["items"]]

    made = await post("depends_on")
    assert made.status_code == 201, made.text
    for rtype in ("starts_after_start", "finishes_after_finish"):
        changed = await post(rtype)
        assert changed.status_code == 201, changed.text
        assert changed.json()["id"] == made.json()["id"]
        assert await listed() == [rtype]
        for again in (rtype, "depends_on"):
            response = await post(again)
            assert response.status_code == 409, response.text
            assert response.json()["code"] == RelationshipMessages.EXISTS
    # The other way round is a link of its own.
    assert (await post("starts_after_finish", task, other)).status_code == 201
    assert len(await listed()) == 2

    assert len(await listed("depends_on")) == 2
    assert await listed("finishes_after_finish") == ["finishes_after_finish"]
    assert await listed("starts_after_start") == []
    for rtype, found in (("depends_on", 2), ("finishes_after_finish", 1)):
        linked = {"linked": {"kind": "task", "type": rtype, "direction": "outbound"}}
        response = await client.get(
            a.g("/tasks"),
            headers=a.headers,
            params={"conditions": json.dumps([linked])},
        )
        assert response.status_code == 200, response.text
        assert len(response.json()["items"]) == found, rtype

    # Only a task has ends to wait by, and only for something that starts.
    for source, target in ((task, file), (project, other)):
        response = await post("starts_after_finish", target, source)
        assert response.status_code == 400, response.text
        assert response.json()["code"] == RelationshipMessages.NO_ENDS
    assert (await post("depends_on", file)).is_success


async def test_a_link_the_surface_does_not_make_is_refused(
    client: AsyncClient, acting_user, session
):
    """A thing linked to itself; a picker reaching across initiatives (the
    table permits a cross-initiative edge, but a picker is not how one should
    arrive); a guild calendar's event, which has no initiative to hold a file;
    a kind no edge may name, as an end or as a filter (a person is not what a
    list is asked about); and an archived project."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )

    def post(actor, source: dict, rtype: str, target: dict):
        return client.post(
            _url(actor),
            headers=actor.headers,
            json={"source": source, "relationship_type": rtype, "target": target},
        )

    project = {"type": "project", "id": a.project.id}
    response = await post(a, project, "related_to", project)
    assert response.status_code == 400
    assert response.json()["code"] == RelationshipMessages.SELF

    elsewhere = await create_initiative(session, a.guild, a.user)
    far_doc = await create_file(session, elsewhere, a.user)
    response = await post(a, project, "attached", {"type": "file", "id": far_doc.id})
    assert response.status_code == 400, response.text
    assert response.json()["code"] == RelationshipMessages.CROSS_INITIATIVE

    admin = await acting_user(
        guild_role=CommunityRole.admin, guild=a.guild, initiative=a.initiative
    )
    admin_file = await create_file(session, a.initiative, admin.user)
    calendar = await create_guild_calendar(session, a.guild, admin.user)
    event = await create_calendar_event(session, calendar, admin.user)
    response = await post(
        admin,
        {"type": "calendar_event", "id": event.id},
        "attached",
        {"type": "file", "id": admin_file.id},
    )
    assert response.status_code == 400, response.text
    assert response.json()["code"] == RelationshipMessages.CROSS_INITIATIVE

    for kind in ("comment", f"stranger.{'x' * 14}"):
        response = await client.get(
            _url(a), headers=a.headers, params={"entity": f"{kind}:1"}
        )
        assert response.status_code == 404, kind
        assert response.json()["code"] == KindMessages.NOT_FOUND
    response = await client.get(
        _url(a), headers=a.headers, params={"entity": f"user:{a.user.id}"}
    )
    assert response.status_code == 400, response.text
    assert response.json()["code"] == RelationshipMessages.BAD_ENDPOINT
    response = await client.put(
        _url(a),
        headers=a.headers,
        params={
            "entity": f"project:{a.project.id}",
            "relationship_type": "attached",
            "other_type": "comment",
        },
        json=[],
    )
    assert response.status_code == 404, response.text

    doc = await create_file(session, a.initiative, a.user)
    await route_session_to_guild(session, a.guild.id)
    a.project.archived_at = datetime.now(UTC)
    session.add(a.project)
    await session.commit()
    response = await post(a, project, "attached", {"type": "file", "id": doc.id})
    assert response.status_code == 400, response.text
    assert response.json()["code"] == RelationshipMessages.ENDPOINT_ARCHIVED


async def test_a_link_read_out_of_a_body_is_read_both_ways_but_not_made_by_hand(
    client: AsyncClient, acting_user, session
):
    """Writing the sentence is how you make one and editing the body how it goes
    away, so neither a POST, a slice nor a DELETE does. The two sides of a
    reference are different questions, and the backlinks panel asks only one."""
    from app.core.search import SearchEntityType
    from app.services.tenant import content_references
    from app.services.tenant.relationships import Endpoint

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    doc = await create_file(session, a.initiative, a.user)
    other = await create_file(session, a.initiative, a.user)

    refused = await client.post(
        _url(a),
        headers=a.headers,
        json={
            "source": {"type": "file", "id": doc.id},
            "relationship_type": "references",
            "target": {"type": "file", "id": other.id},
        },
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["code"] == RelationshipMessages.DERIVED
    refused = await client.put(
        _url(a),
        headers=a.headers,
        params={
            "entity": f"file:{doc.id}",
            "relationship_type": "references",
            "other_type": "file",
        },
        json=[],
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["code"] == RelationshipMessages.DERIVED

    await route_session_to_guild(session, a.guild.id)
    await content_references.sync_for_entity(
        session,
        Endpoint(SearchEntityType.file, doc.id),
        body=_linking_body(other.id),
        author_id=a.user.id,
    )
    await session.commit()

    def ask(entity: int, **params):
        return client.get(
            _url(a),
            headers=a.headers,
            params={
                "entity": f"file:{entity}",
                "relationship_type": "references",
                **params,
            },
        )

    listed = await ask(doc.id)
    assert listed.status_code == 200, listed.text
    (edge,) = listed.json()["items"]
    assert edge["provenance"] == "content"

    into = await ask(other.id, direction="inbound")
    assert [row["other"]["id"] for row in into.json()["items"]] == [doc.id]
    assert into.json()["items"][0]["other"]["updated_at"] is not None, (
        "a list ordered by recency needs the far end's own moment"
    )
    out_of = await ask(other.id, direction="outbound")
    assert out_of.json()["items"] == [], "the target names nothing; it is named"

    refused = await client.delete(
        a.g(f"/relationships/{edge['id']}"), headers=a.headers
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["code"] == RelationshipMessages.DERIVED


# ---------------------------------------------------------------------------
# What a far end says about itself
#
# A list of edges is a list of mixed kinds. Each end has to carry enough to be
# drawn and linked to, or a reader would have to fetch every one of them to find
# out what it is called, what it looks like and where it lives.
# ---------------------------------------------------------------------------


async def test_a_far_end_says_what_it_is_looks_like_and_lives_in(
    client: AsyncClient, acting_user, session
):
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )

    async def link(source: dict, rtype: str, target_type: str, target_id: int):
        created = await client.post(
            _url(a),
            headers=a.headers,
            json={
                "source": source,
                "relationship_type": rtype,
                "target": {"type": target_type, "id": target_id},
            },
        )
        assert created.status_code == 201, created.text
        return created.json()["other"]

    project = {"type": "project", "id": a.project.id}

    # A task has no id-addressable page of its own: it lives at its project, so
    # the pair naming the project comes back with it, the same pair a search hit
    # carries. A project carries its emoji.
    other_project = await create_project(session, a.initiative, a.user, icon="🎲")
    elsewhere_task = await create_task(session, other_project)
    end = await link(project, "attached", "task", elsewhere_task.id)
    assert (end["tool"], end["tool_id"]) == ("project", other_project.id)
    end = await link(project, "attached", "project", other_project.id)
    assert end["icon"] == "🎲"
    assert end["image_urls"] == []

    # A file names itself, brings its featured image, and says what sort of
    # file it is, which picks its icon.
    doc = await create_file(
        session, a.initiative, a.user, featured_image_url="/uploads/3/cover.png"
    )
    end = await link(project, "attached", "file", doc.id)
    assert (end["tool"], end["tool_id"]) == ("file", doc.id)
    assert end["image_urls"] == ["/uploads/3/cover.png"]
    assert end["icon"] is None
    assert end["color"] is None
    sheet = await create_file(session, a.initiative, a.user, file_type="spreadsheet")
    end = await link(project, "attached", "file", sheet.id)
    assert end["file_type"] == "spreadsheet"

    # A tag is not inside a tool — it is the guild's own vocabulary — so it
    # reports no governing tool, and pairs with anything.
    tag = await create_tag(session, a.guild, color="#112233")
    end = await link(project, "attached", "tag", tag.id)
    assert end["tool"] is None
    assert end["tool_id"] is None
    assert end["color"] == "#112233"
    assert end["image_urls"] == []
    assert end["icon"] is None

    # A task has no picture, emoji, colour or sort of its own. The far end
    # carries its project so a card can say which one it lives in.
    task = await create_task(session, a.project, title="Do a thing")
    end = await link(project, "attached", "task", task.id)
    assert end["image_urls"] == []
    assert end["icon"] is None
    assert end["color"] is None
    assert end["file_type"] is None
    assert end["mime_type"] is None
    assert end["original_filename"] is None
    assert end["smart_link_url"] is None
    assert end["tool_title"] == a.project.name
    # Read from the task's side, the far end is the project itself — which
    # lives in no tool, so there is nothing to name.
    from_task = await client.get(
        _url(a), headers=a.headers, params={"entity": f"task:{task.id}"}
    )
    (edge,) = from_task.json()["items"]
    assert edge["other"]["tool_title"] is None

    # An event's files and a task's files are the same request with different
    # kinds in it.
    source_task = {"type": "task", "id": (await create_task(session, a.project)).id}
    end = await link(source_task, "attached", "file", doc.id)
    assert end["type"] == "file"
    end = await link(source_task, "tagged_with", "tag", tag.id)
    assert end["type"] == "tag"


# ---------------------------------------------------------------------------
# Who may make, remove and read a link
#
# A link to somebody says something about the item on its other end, so it is
# made by whoever may edit that item and shown to whoever may read it.
# ---------------------------------------------------------------------------


async def test_who_may_make_remove_and_read_a_link(
    client: AsyncClient, acting_user, session, role_session
):
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    # Readable by everyone in the initiative, writable only by its owner.
    await create_resource_grant(session, a.project, all_initiative_members=True)
    project = {"type": "project", "id": a.project.id}

    async def link(actor, source: dict, rtype: str, target: dict):
        return await client.post(
            _url(actor),
            headers=actor.headers,
            json={"source": source, "relationship_type": rtype, "target": target},
        )

    # An end the caller cannot open is absent — not forbidden.
    hidden = await create_initiative(session, a.guild, a.user)
    hidden_doc = await create_file(session, hidden, a.user)
    response = await link(b, project, "attached", {"type": "file", "id": hidden_doc.id})
    assert response.status_code == 404
    assert response.json()["code"] == RelationshipMessages.ENDPOINT_NOT_FOUND

    # A replace is a bulk removal, so it answers the question a DELETE does:
    # anyone who can read both ends of an ``attached`` may make one, but not
    # undo somebody else's.
    doc = await create_file(session, a.initiative, a.user)
    made = await link(a, project, "attached", {"type": "file", "id": doc.id})
    assert made.status_code == 201, made.text
    await create_resource_grant(session, doc, all_initiative_members=True)
    wipe = await client.put(
        _url(b),
        headers=b.headers,
        params={
            "entity": f"project:{a.project.id}",
            "relationship_type": "attached",
            "other_type": "file",
        },
        json=[],
    )
    assert wipe.status_code == 403, wipe.text
    assert wipe.json()["code"] == RelationshipMessages.REMOVE_DENIED
    still = await client.get(
        _url(a), headers=a.headers, params={"entity": f"project:{a.project.id}"}
    )
    assert [e["other"]["id"] for e in still.json()["items"]] == [doc.id]

    # "This blocks that" is stored as *that* depending on this, so the far end
    # is the source, and a directional edge asks write on its source: refused
    # by name, so the client can say which end the problem is at.
    theirs = await create_project(session, a.initiative, b.user)
    await create_resource_grant(session, theirs, all_initiative_members=True)
    readable = await client.get(a.g(f"/projects/{theirs.id}"), headers=a.headers)
    assert readable.status_code == 200, "the case needs a readable far end"
    mine = await create_task(session, a.project)
    response = await link(
        a,
        {"type": "project", "id": theirs.id},
        "depends_on",
        {"type": "task", "id": mine.id},
    )
    assert response.status_code == 403, response.text
    assert response.json()["code"] == RelationshipMessages.SOURCE_NOT_WRITABLE

    # `attached` describes the pair rather than either end, so being able to
    # open both is the whole of what it asks.
    their_file = await create_file(session, a.initiative, b.user)
    await create_resource_grant(session, their_file, all_initiative_members=True)
    response = await link(a, {"type": "file", "id": their_file.id}, "attached", project)
    assert response.status_code == 201, response.text

    # A link to a person, whatever the type and whichever side the person is
    # on, is made by whoever may edit the item. The person has to be in the
    # community, and two people are not linked to each other.
    task = await create_task(session, a.project)
    stranger = await create_user(session)
    item = {"type": "task", "id": task.id}
    a_end = {"type": "user", "id": a.user.id}
    b_end = {"type": "user", "id": b.user.id}
    for rtype in ("depends_on", "related_to"):
        made = await link(a, item, rtype, b_end)
        assert made.status_code == 201, made.text
        other = made.json()["other"]
        assert (other["type"], other["id"]) == ("user", b.user.id)
    for source, rtype, target in (
        (item, "depends_on", a_end),
        (item, "related_to", a_end),
        (b_end, "part_of", item),
    ):
        refused = await link(b, source, rtype, target)
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == RelationshipMessages.ITEM_NOT_WRITABLE
    outside = await link(a, item, "related_to", {"type": "user", "id": stranger.id})
    assert outside.status_code == 404, outside.text
    assert outside.json()["code"] == RelationshipMessages.ENDPOINT_NOT_FOUND
    between = await link(a, a_end, "related_to", b_end)
    assert between.status_code == 400, between.text
    assert between.json()["code"] == RelationshipMessages.BETWEEN_PEOPLE

    # A guest given the project reads the task's link to somebody, drawn as
    # the community shows them; a member who cannot open the task reads no row.
    jane_task = await create_task(session, a.project)
    jane = await create_user(session, avatar_url="https://example.test/jane.png")
    await create_guild_membership(
        session, user=jane, guild=a.guild, display_name="Jane"
    )
    await create_relationship(
        session,
        a.guild,
        source=("task", jane_task.id),
        target=("user", jane.id),
        relationship_type=RelationshipType.depends_on,
    )
    await app_settings_service.ensure_settings_row(session)
    await rules.put(session, "guests_enabled", True)
    await session.commit()
    guest = await create_guest(session, a.guild)
    await create_resource_grant(session, a.project, user=guest)
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)

    response = await client.get(
        _url(a),
        headers=get_auth_headers(guest),
        params={"entity": f"task:{jane_task.id}"},
    )
    assert response.status_code == 200, response.text
    (edge,) = response.json()["items"]
    other = edge["other"]
    assert (other["type"], other["id"], other["initiative_id"]) == (
        "user",
        jane.id,
        None,
    )
    assert other["title"] == "Jane"
    assert other["handle"] == f"{jane.username}{jane.discriminator:04d}"
    assert other["image_urls"] == ["https://example.test/jane.png"]

    unreadable = await role_session("app_user")
    await route_as(unreadable, user_id=outsider.user.id, guild_id=a.guild.id)
    assert (await unreadable.exec(text("SELECT id FROM relationships"))).all() == []


# ---------------------------------------------------------------------------
# A neighbourhood
#
# What the graph draws: everything within a few hops of one thing, in one
# request rather than one per neighbour.
# ---------------------------------------------------------------------------


async def _seed(session, guild_id: int, *pairs) -> None:
    """Record ``(source, type, target)`` edges as they are, past the picker."""
    from app.services.tenant import relationships as relationships_service
    from app.services.tenant.relationships import Endpoint

    await route_session_to_guild(session, guild_id)
    for (source_kind, source_id), rtype, (target_kind, target_id) in pairs:
        await relationships_service.create(
            session,
            source=Endpoint(source_kind, source_id),
            relationship_type=RelationshipType(rtype),
            target=Endpoint(target_kind, target_id),
        )
    await session.commit()


async def _neighbourhood(client: AsyncClient, a, entity: str, **params):
    response = await client.get(
        a.g("/relationships/neighbourhood"),
        headers=a.headers,
        params={"entity": entity, **params},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return {
        (node["end"]["type"], node["end"]["id"]): node["depth"]
        for node in body["nodes"]
    }, body["edges"]


async def test_a_neighbourhood_walks_what_the_reader_may_open_as_far_as_asked(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """Each case walks from a centre of its own, so none reaches another's."""
    from app.services.tenant import relationships as relationships_service

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )

    # As far as it is asked: each edge once, from the side the walk reached
    # it on, so the centre is never named as a far end.
    near, middle, far = [
        await create_file(session, a.initiative, a.user) for _ in range(3)
    ]
    await _seed(
        session,
        a.guild.id,
        (("project", a.project.id), "attached", ("file", near.id)),
        (("file", near.id), "related_to", ("file", middle.id)),
        (("file", middle.id), "related_to", ("file", far.id)),
    )
    centre = f"project:{a.project.id}"
    one, _ = await _neighbourhood(client, a, centre)
    assert one == {("file", near.id): 1}
    two, _ = await _neighbourhood(client, a, centre, hops=2)
    assert two == {("file", near.id): 1, ("file", middle.id): 2}
    three, edges = await _neighbourhood(client, a, centre, hops=3)
    assert three == {
        ("file", near.id): 1,
        ("file", middle.id): 2,
        ("file", far.id): 3,
    }
    assert len(edges) == 3
    assert {(e["anchor"]["type"], e["anchor"]["id"]) for e in edges} == {
        ("project", a.project.id),
        ("file", near.id),
        ("file", middle.id),
    }
    assert all(e["other"] != {"type": "project", "id": a.project.id} for e in edges)

    # Two hops out one way and one hop out another is one hop out, and the
    # link between the two is still drawn, though it reached nothing new.
    centre_project = await create_project(session, a.initiative, a.user)
    first, second = [await create_file(session, a.initiative, a.user) for _ in range(2)]
    await _seed(
        session,
        a.guild.id,
        (("project", centre_project.id), "attached", ("file", first.id)),
        (("project", centre_project.id), "attached", ("file", second.id)),
        (("file", first.id), "related_to", ("file", second.id)),
    )
    nodes, edges = await _neighbourhood(
        client, a, f"project:{centre_project.id}", hops=3
    )
    assert nodes == {("file", first.id): 1, ("file", second.id): 1}
    assert len(edges) == 3

    # A tag is carried by everything that carries it, so the walk passes
    # through one only when asked.
    centre_project = await create_project(session, a.initiative, a.user)
    tag = await create_tag(session, a.guild)
    tagged = await create_project(session, a.initiative, a.user)
    await _seed(
        session,
        a.guild.id,
        (("project", centre_project.id), "tagged_with", ("tag", tag.id)),
        (("project", tagged.id), "tagged_with", ("tag", tag.id)),
    )
    centre = f"project:{centre_project.id}"
    without, edges = await _neighbourhood(client, a, centre, hops=2)
    assert without == {}
    assert edges == []
    with_tags, _ = await _neighbourhood(client, a, centre, hops=2, include_tags="true")
    assert with_tags == {("tag", tag.id): 1, ("project", tagged.id): 2}

    # It reaches a person and walks no further: what else links to somebody is
    # read from each of those items' side, never gathered from theirs.
    centre_project = await create_project(session, a.initiative, a.user)
    elsewhere = await create_file(session, a.initiative, a.user)
    await _seed(
        session,
        a.guild.id,
        (("project", centre_project.id), "related_to", ("user", a.user.id)),
        (("file", elsewhere.id), "related_to", ("user", a.user.id)),
    )
    nodes, edges = await _neighbourhood(
        client, a, f"project:{centre_project.id}", hops=3
    )
    assert nodes == {("user", a.user.id): 1}
    assert len(edges) == 1

    # It does not walk past what the reader cannot open: everything but the
    # one in the other initiative is open to its members, so what stops the
    # walk is that one thing alone. That one is absent as a centre too.
    centre_project = await create_project(session, a.initiative, a.user)
    shared = await create_file(session, a.initiative, a.user)
    hidden_initiative = await create_initiative(session, a.guild, a.user)
    hidden = await create_file(session, hidden_initiative, a.user)
    beyond = await create_file(session, a.initiative, a.user)
    await _seed(
        session,
        a.guild.id,
        (("project", centre_project.id), "attached", ("file", shared.id)),
        (("file", shared.id), "related_to", ("file", hidden.id)),
        (("file", hidden.id), "related_to", ("file", beyond.id)),
    )
    for resource in (centre_project, shared, beyond):
        await create_resource_grant(session, resource, all_initiative_members=True)
    nodes, edges = await _neighbourhood(
        client, reader, f"project:{centre_project.id}", hops=3
    )
    assert nodes == {("file", shared.id): 1}
    assert len(edges) == 1
    response = await client.get(
        reader.g("/relationships/neighbourhood"),
        headers=reader.headers,
        params={"entity": f"file:{hidden.id}"},
    )
    assert response.status_code == 404
    assert response.json()["code"] == RelationshipMessages.ENDPOINT_NOT_FOUND

    # Past its reach it is refused.
    response = await client.get(
        a.g("/relationships/neighbourhood"),
        headers=a.headers,
        params={"entity": f"project:{a.project.id}", "hops": 4},
    )
    assert response.status_code == 422

    # A hop can name more far ends than one statement takes ids for, so they
    # are looked up in pieces, and the answer is the same as in one.
    centre_project = await create_project(session, a.initiative, a.user)
    files = [await create_file(session, a.initiative, a.user) for _ in range(3)]
    await _seed(
        session,
        a.guild.id,
        *[(("project", centre_project.id), "attached", ("file", f.id)) for f in files],
    )
    with monkeypatch.context() as patch:
        patch.setattr(relationships_service, "RESOLVE_CHUNK", 1)
        nodes, edges = await _neighbourhood(
            client, a, f"project:{centre_project.id}", hops=2
        )
    assert nodes == {("file", f.id): 1 for f in files}
    assert len(edges) == 3

    # On a tight budget it walks on from the earliest links first.
    centre_project = await create_project(session, a.initiative, a.user)
    earlier, later, past_earlier, past_later = [
        await create_file(session, a.initiative, a.user) for _ in range(4)
    ]
    await _seed(
        session,
        a.guild.id,
        (("project", centre_project.id), "attached", ("file", earlier.id)),
        (("project", centre_project.id), "attached", ("file", later.id)),
        (("file", earlier.id), "related_to", ("file", past_earlier.id)),
        (("file", later.id), "related_to", ("file", past_later.id)),
    )
    with monkeypatch.context() as patch:
        patch.setattr(relationships_service, "HOP_BUDGET", 1)
        nodes, _ = await _neighbourhood(
            client, a, f"project:{centre_project.id}", hops=2
        )
    assert nodes == {
        ("file", earlier.id): 1,
        ("file", later.id): 1,
        ("file", past_earlier.id): 2,
    }


async def test_a_projects_task_edges_are_read_at_once(
    client: AsyncClient, acting_user, session
):
    """The edges from or to the project's tasks, with the other projects'
    tasks they reach; none to a task the reader cannot open. Two tasks of
    other projects that are part of this one bring the link between them,
    and neither what else they are linked to."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    first, second, part = [await create_task(session, a.project) for _ in range(3)]
    other_project = await create_project(session, a.initiative, a.user, name="Other")
    elsewhere = await create_task(session, other_project, title="Elsewhere")
    # Shared with the initiative, where the reader is; the closed initiative's
    # project is not, whatever its sharing says.
    for project in (a.project, other_project):
        await create_resource_grant(session, project, all_initiative_members=True)
    closed = await create_initiative(session, a.guild, a.user, name="Closed")
    unseen = await create_task(
        session, await create_project(session, closed, a.user, name="Unseen")
    )
    doc = await create_file(session, a.initiative, a.user)
    here = ("project", a.project.id)
    joined = [await create_task(session, other_project) for _ in range(2)]
    await _seed(
        session,
        a.guild.id,
        *((("task", task.id), "part_of", here) for task in joined),
        (("task", joined[0].id), "finishes_after_start", ("task", joined[1].id)),
        (("task", joined[0].id), "depends_on", ("task", elsewhere.id)),
        (("task", first.id), "depends_on", ("task", second.id)),
        (("task", part.id), "part_of", ("task", first.id)),
        (("task", first.id), "depends_on", ("task", elsewhere.id)),
        (("task", second.id), "depends_on", ("task", unseen.id)),
        (("task", second.id), "attached", ("file", doc.id)),
    )
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )

    response = await client.get(
        b.g("/relationships/tasks"),
        headers=b.headers,
        params={"project_id": a.project.id},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert sorted(
        (edge["source_id"], edge["relationship_type"], edge["target_id"])
        for edge in body["edges"]
    ) == sorted(
        [
            (first.id, "depends_on", second.id),
            (part.id, "part_of", first.id),
            (first.id, "depends_on", elsewhere.id),
            (joined[0].id, "finishes_after_start", joined[1].id),
        ]
    )
    assert all(isinstance(edge["id"], int) for edge in body["edges"])
    assert [
        (task["id"], task["project_name"], task["done"]) for task in body["others"]
    ] == [(elsewhere.id, "Other", False)]


async def test_a_tool_plugins_rows_are_ends_like_any_other(
    client: AsyncClient, acting_user, session
):
    """A tool plug-in's item and its tool's row are linked, listed, walked to
    and set in a slice as a built-in tool's are, named by their kinds, and a
    comment on the item records what it names against the item."""
    seat = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    await install_tool_plugin(client, session, seat)
    tools, group, counter = await add_counter(
        session, seat.guild.id, seat.initiative.id, count=3, max=10
    )
    (tool,) = tools.installed
    (item_kind,) = (child.value for child in tool.children)
    task = await create_task(session, seat.project)

    made = await client.post(
        _url(seat),
        headers=seat.headers,
        json={
            "source": {"type": "task", "id": task.id},
            "relationship_type": "depends_on",
            "target": {"type": item_kind, "id": counter},
        },
    )
    assert made.status_code == 201, made.text
    other = made.json()["other"]
    assert (
        other["type"],
        other["id"],
        other["tool"],
        other["tool_id"],
        other["tool_title"],
        other["is_open"],
    ) == (item_kind, counter, tool.kind, group, "Scores", True)

    listed = await client.get(
        _url(seat), headers=seat.headers, params={"entity": f"{item_kind}:{counter}"}
    )
    assert listed.status_code == 200, listed.text
    assert [(e["direction"], e["other"]["type"]) for e in listed.json()["items"]] == [
        ("inbound", "task")
    ]
    nodes, _ = await _neighbourhood(client, seat, f"task:{task.id}")
    assert nodes == {(item_kind, counter): 1}

    response = await client.put(
        _url(seat),
        headers=seat.headers,
        params={
            "entity": f"{tool.kind}:{group}",
            "relationship_type": "related_to",
            "other_type": "task",
        },
        json=[task.id],
    )
    assert response.status_code == 200, response.text
    assert [e["other"]["id"] for e in response.json()["items"]] == [task.id]

    response = await client.post(
        seat.g("/comments"),
        headers=seat.headers,
        json={
            "subject_type": item_kind,
            "subject_id": counter,
            "content": f"see #task[Do it]({task.id})",
        },
    )
    assert response.status_code == 201, response.text
    named = await client.get(
        _url(seat),
        headers=seat.headers,
        params={
            "entity": f"{item_kind}:{counter}",
            "relationship_type": "references",
        },
    )
    assert [(e["direction"], e["other"]["id"]) for e in named.json()["items"]] == [
        ("outbound", task.id)
    ]
