"""
Integration tests for file endpoints — create with permissions.
"""

from pathlib import Path
from types import SimpleNamespace

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.file_types import FileType
from app.core.search import SearchEntityType
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant.file import (
    File,
)
from app.models.tenant.initiative import InitiativeRoleModel
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.services import editor_engine
from app.services.storage import USER_CONTENT_CSP
from app.services.tenant.collaboration import collaboration_manager
from app.testing import (
    create_file,
    create_initiative,
    create_resource_grant,
    guild_of,
    lexical_body,
    refusal_body,
    route_as,
    switch_tools,
)


async def _create_uploaded_file(
    session: AsyncSession,
    *,
    initiative,
    owner,
    filename: str,
) -> File:
    """An uploaded file with a dummy file on disk, made the way every
    test file is made: through the factory, which routes by the
    initiative and writes the owner grant."""
    # Stage the blob via the real resolver so it lands where the serve path reads
    # it (UPLOADS_DIR/guild_<id>/), and use the canonical guild-scoped URL.
    from app.services.storage import get_guild_storage

    get_guild_storage(guild_of(initiative)).write(filename, b"%PDF-1.4 test")
    content_type = {".html": "text/html", ".svg": "image/svg+xml"}.get(
        Path(filename).suffix, "application/pdf"
    )

    return await create_file(
        session,
        initiative,
        owner,
        name="Test File Doc",
        file_url=f"/uploads/{guild_of(initiative)}/{filename}",
        original_filename=filename,
        file_content_type=content_type,
        file_size=13,
    )


async def test_a_switched_off_initiative_holds_and_lists_no_files(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Files are a tool like any other: an initiative that has turned them
    off refuses to hold one, and names the reason instead of failing at the
    row. The mirror of the projects case: the RLS leg keeps a guild admin and
    a PAM reader able to reach the rows for maintenance, and the list declines
    to be the place that shows them."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    doc = await create_file(session, a.initiative, a.user)

    listed = await client.get(a.g("/files/"), headers=a.headers)
    assert listed.status_code == 200
    assert doc.id in [d["id"] for d in listed.json()["items"]]

    await switch_tools(session, a.initiative, {Tool.file: False})

    listed = await client.get(a.g("/files/"), headers=a.headers)
    assert listed.status_code == 200
    assert listed.json()["items"] == []

    response = await client.post(
        a.g("/files/"),
        headers=a.headers,
        json={"name": "Nope", "initiative_id": a.initiative.id},
    )
    assert response.status_code == 403
    assert response.json() == refusal_body(Tool.file.disabled())


async def test_a_new_file_is_shared_as_asked_until_its_reader_leaves(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A file is shared as its creator asks, or with every initiative member
    as Viewer (+ owner) when nothing is asked. A whiteboard starts as the
    empty Excalidraw scene rather than the Lexical root shape, an uploaded
    file is not made here, and a smart link stores only its http(s) URL,
    which the list reports without the body. Removal from the initiative ends
    a member's access to a file shared with them: it reads as absent."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    initiative = admin.initiative

    member_role = (
        await session.exec(
            select(InitiativeRoleModel).where(
                InitiativeRoleModel.initiative_id == initiative.id,
                InitiativeRoleModel.name == "member",
            )
        )
    ).one()

    response = await client.post(
        admin.g("/files/"),
        headers=admin.headers,
        json={
            "name": "Doc With Permissions",
            "initiative_id": initiative.id,
            "grants": [
                {"role_id": member_role.id, "level": "read"},
                {"user_id": member.user.id, "level": "write"},
            ],
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["name"] == "Doc With Permissions"
    user_grants = {g["user_id"]: g["level"] for g in data["grants"] if g["user_id"]}
    assert user_grants.get(admin.user.id) == "owner"
    assert user_grants.get(member.user.id) == "write"
    role_grants = [g for g in data["grants"] if g["role_id"] is not None]
    assert len(role_grants) == 1
    assert role_grants[0]["role_id"] == member_role.id
    assert role_grants[0]["level"] == "read"

    response = await client.post(
        admin.g("/files/"),
        headers=admin.headers,
        json={"name": "Doc Default Share", "initiative_id": initiative.id},
    )
    assert response.status_code == 201
    data = response.json()
    assert any(
        g["user_id"] == admin.user.id and g["level"] == "owner" for g in data["grants"]
    )
    assert any(
        g["all_initiative_members"] and g["level"] == "read" for g in data["grants"]
    )
    shared_id = data["id"]

    response = await client.post(
        admin.g("/files/"),
        headers=admin.headers,
        json={
            "name": "My Whiteboard",
            "initiative_id": initiative.id,
            "file_type": "excalidraw",
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["file_type"] == "excalidraw"
    assert body["content"] == {"elements": [], "appState": {}, "files": {}}
    assert "root" not in body["content"]

    response = await client.post(
        admin.g("/files/"),
        headers=admin.headers,
        json={"name": "Not a file", "initiative_id": initiative.id, "file_type": "pdf"},
    )
    assert response.status_code == 422

    url = "https://www.figma.com/design/abc/Example"
    response = await client.post(
        admin.g("/files/"),
        headers=admin.headers,
        json={
            "name": "Design file",
            "initiative_id": initiative.id,
            "file_type": "url",
            # Anything beside the URL is left out.
            "content": {"url": url, "extra": "ignored"},
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["file_type"] == "url"
    assert body["content"] == {"url": url}
    assert body["smart_link_url"] == url

    listed = await client.get(admin.g("/files/"), headers=admin.headers)
    assert listed.status_code == 200, listed.text
    [row] = [item for item in listed.json()["items"] if item["id"] == body["id"]]
    assert row["smart_link_url"] == url
    assert "content" not in row

    for content, detail in (
        ({}, "FILE_SMART_LINK_URL_REQUIRED"),
        (None, "FILE_SMART_LINK_URL_REQUIRED"),
        ({"url": "ftp://example.com/file"}, "FILE_SMART_LINK_URL_INVALID"),
    ):
        response = await client.post(
            admin.g("/files/"),
            headers=admin.headers,
            json={
                "name": "Bad link",
                "initiative_id": initiative.id,
                "file_type": "url",
                "content": content,
            },
        )
        assert response.status_code == 400, content
        assert response.json()["code"] == detail, content

    response = await client.put(
        admin.g(f"/files/{shared_id}/grants"),
        headers=admin.headers,
        json=[{"user_id": member.user.id, "level": "write"}],
    )
    assert response.status_code == 200
    shared = member.g(f"/files/{shared_id}")
    assert (await client.get(shared, headers=member.headers)).status_code == 200
    response = await client.get(member.g("/files/"), headers=member.headers)
    assert shared_id in {d["id"] for d in response.json()["items"]}

    response = await client.delete(
        admin.g(f"/initiatives/{initiative.id}/members/{member.user.id}"),
        headers=admin.headers,
    )
    assert response.status_code == 204

    # Out of the initiative, its RLS hides the file entirely: open is 404 (not
    # 403), and the list no longer contains it. The admin is unaffected.
    assert (await client.get(shared, headers=member.headers)).status_code == 404
    response = await client.get(member.g("/files/"), headers=member.headers)
    assert shared_id not in {d["id"] for d in response.json()["items"]}
    assert (await client.get(shared, headers=admin.headers)).status_code == 200


# ---------------------------------------------------------------------------
# Duplicate / copy / create-from-template tests
# ---------------------------------------------------------------------------


async def test_duplicate_is_held_to_create_and_keeps_the_sources_sharing(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A duplicate is a new file: its maker needs the right to create
    files, its name must be free, and it is shared with the same people
    as the file it copies."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    writer = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    doc = await create_file(session, owner.initiative, owner.user, name="Plan")
    await create_resource_grant(
        session, doc, user=writer.user, level=ResourceAccessLevel.write
    )
    await create_resource_grant(session, doc, all_initiative_members=True)

    refused = await client.post(
        writer.g(f"/files/{doc.id}/duplicate"), headers=writer.headers
    )
    assert refused.status_code == 403
    assert refused.json() == refusal_body(Tool.file.create_denied())

    duplicated = await client.post(
        owner.g(f"/files/{doc.id}/duplicate"), headers=owner.headers
    )
    assert duplicated.status_code == 201, duplicated.text
    assert duplicated.json()["name"] == "Plan (Copy)"
    assert {
        (g["user_id"], g["all_initiative_members"], g["level"])
        for g in duplicated.json()["grants"]
    } == {
        (owner.user.id, False, "owner"),
        (writer.user.id, False, "write"),
        (None, True, "read"),
    }

    again = await client.post(
        owner.g(f"/files/{doc.id}/duplicate"), headers=owner.headers
    )
    assert again.status_code == 409
    assert again.json()["code"] == "FILE_NAME_ALREADY_EXISTS"


# ---------------------------------------------------------------------------
# Download endpoint tests
# ---------------------------------------------------------------------------


async def test_a_download_is_answered_by_access_and_served_safely(
    client: AsyncClient, session: AsyncSession, acting_user
) -> None:
    """The owner downloads an uploaded file as an attachment, or inline with
    ?inline=1. Signed out is 401 and another community's member finds nothing.
    Both download routes load the file the same way, so an initiative member
    the sharing does not reach is refused the same way by each, until a read
    grant lets them download. Inline HTML/SVG can be framed by the same-origin
    viewer but cannot run scripts; downloaded, it stays an attachment under the
    global framing deny. A native file has nothing to download."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    other = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    outsider = await acting_user("member")

    doc = await _create_uploaded_file(
        session, initiative=owner.initiative, owner=owner.user, filename="dl.pdf"
    )
    download = owner.g(f"/files/{doc.id}/download")

    response = await client.get(download, headers=owner.headers)
    assert response.status_code == 200
    assert "attachment" in response.headers.get("content-disposition", "")
    assert response.headers.get("x-content-type-options") == "nosniff"

    response = await client.get(
        f"{download}?inline=1",
        headers={**owner.headers, "Sec-Fetch-Dest": "document"},
    )
    assert response.status_code == 200
    assert "attachment" not in response.headers.get("content-disposition", "")
    assert "sandbox" not in response.headers.get("content-security-policy", "")

    assert (await client.get(download)).status_code == 401
    assert (await client.get(download, headers=outsider.headers)).status_code == 404

    current = await client.get(download, headers=other.headers)
    stored = await client.get(
        owner.g(f"/files/{doc.id}/versions/1/download"), headers=other.headers
    )
    assert current.status_code == 403
    assert stored.status_code == current.status_code

    await create_resource_grant(session, doc, user=other.user)
    assert (await client.get(download, headers=other.headers)).status_code == 200

    for filename in ("dl.html", "dl.svg"):
        markup = await _create_uploaded_file(
            session, initiative=owner.initiative, owner=owner.user, filename=filename
        )
        markup_download = owner.g(f"/files/{markup.id}/download")

        inline = await client.get(f"{markup_download}?inline=1", headers=owner.headers)
        assert inline.status_code == 200, filename
        # Same-origin framing allowed (overrides the global DENY middleware)
        assert inline.headers.get("x-frame-options") == "SAMEORIGIN", filename
        assert inline.headers.get("content-security-policy") == (
            f"{USER_CONTENT_CSP}; frame-ancestors 'self'"
        ), filename
        assert "attachment" not in inline.headers.get("content-disposition", "")

        opened = await client.get(
            f"{markup_download}?inline=1",
            headers={**owner.headers, "Sec-Fetch-Dest": "document"},
        )
        assert "attachment" in opened.headers.get("content-disposition", ""), filename

        attached = await client.get(markup_download, headers=owner.headers)
        assert attached.status_code == 200, filename
        assert "attachment" in attached.headers.get("content-disposition", "")
        assert attached.headers.get("x-frame-options") != "SAMEORIGIN", filename
        assert attached.headers.get("content-security-policy") == USER_CONTENT_CSP

    response = await client.post(
        owner.g("/files/"),
        headers=owner.headers,
        json={"name": "Native Doc", "initiative_id": owner.initiative.id},
    )
    assert response.status_code == 201
    native = owner.g(f"/files/{response.json()['id']}/download")
    assert (await client.get(native, headers=owner.headers)).status_code == 404


async def _words(state: bytes) -> str:
    rendered = await editor_engine.render(state)
    return "".join(
        node["text"]
        for block in rendered["root"]["children"]
        for node in block["children"]
    )


async def test_a_file_s_content_is_written_in_turn_with_its_live_session(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    monkeypatch,
) -> None:
    """A file's body is the largest thing this API returns, so a read can
    leave it out and still answer "what is this file now". A content PATCH is
    written into the stored Yjs state the next collaborative session opens
    on, and one naming a version since changed is refused. A file being
    edited live has its room as the writer of its content: a rendering
    arriving over REST belongs to a tab outside it and is refused (the rest
    of the file still changes), while a write naming the session's current
    content reaches the room, where the editors are."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)

    file = await create_file(session, owner.initiative, owner.user)
    file.content = {"root": {"children": [{"type": "paragraph"}]}}
    session.add(file)
    await session.commit()
    file_url = owner.g(f"/files/{file.id}")
    full = await client.get(file_url, headers=owner.headers)
    assert full.status_code == 200, full.text
    assert full.json()["content"] == {"root": {"children": [{"type": "paragraph"}]}}
    slim = await client.get(
        file_url, params={"include_content": "false"}, headers=owner.headers
    )
    assert slim.status_code == 200, slim.text
    body = slim.json()
    assert body["content"] == {}
    assert body["id"] == file.id
    assert body["name"] == full.json()["name"]
    assert body["updated_at"] == full.json()["updated_at"]

    before = lexical_body("before")
    doc = await create_file(
        session,
        owner.initiative,
        owner.user,
        content=before,
        yjs_state=await editor_engine.bootstrap(before),
    )
    url = owner.g(f"/files/{doc.id}")
    patched = await client.patch(
        url, headers=owner.headers, json={"content": lexical_body("after")}
    )
    assert patched.status_code == 200
    await session.refresh(doc, ["yjs_state"])
    assert doc.yjs_state is not None
    rendered = await editor_engine.render(doc.yjs_state)
    (paragraph,) = rendered["root"]["children"]
    assert [node["text"] for node in paragraph["children"]] == ["after"]

    version = (await client.get(url, headers=owner.headers)).json()["content_version"]
    taken = await client.patch(
        url,
        headers=owner.headers,
        json={"content": lexical_body("second"), "content_version": version},
    )
    stale = await client.patch(
        url,
        headers=owner.headers,
        json={"content": lexical_body("third"), "content_version": version},
    )
    assert taken.status_code == 200, taken.text
    assert taken.json()["content_version"] != version
    assert stale.status_code == 409
    assert stale.json()["code"] == "CONTENT_CHANGED"

    await session.refresh(doc, ["content"])
    original = doc.content
    with monkeypatch.context() as patched:
        patched.setattr(
            collaboration_manager,
            "live_room",
            # A room somebody is in; reads leave a room the browser renders alone.
            lambda *_a: SimpleNamespace(renders_content=False),
        )
        response = await client.patch(
            url,
            headers=owner.headers,
            json={"content": {"root": "written outside the session"}},
        )
        assert response.status_code == 409
        assert response.json()["code"] == "LIVE_SESSION_OWNS_CONTENT"
        await session.refresh(doc, ["content"])
        assert doc.content == original
        response = await client.patch(
            url, headers=owner.headers, json={"name": "Renamed while live"}
        )
        assert response.status_code == 200
        assert response.json()["name"] == "Renamed while live"

    live = await create_file(
        session, owner.initiative, owner.user, content=lexical_body("in the session")
    )
    routed = await role_session("app_user")
    await route_as(routed, user_id=owner.user.id, guild_id=owner.guild.id)
    room = await collaboration_manager.get_or_create_room(
        owner.guild.id, SearchEntityType.file.value, live.id, routed
    )
    room.hold()  # somebody is in it
    try:
        url = owner.g(f"/files/{live.id}")
        read = (await client.get(url, headers=owner.headers)).json()

        unversioned = await client.patch(
            url, headers=owner.headers, json={"content": lexical_body("ignored")}
        )
        versioned = await client.patch(
            url,
            headers=owner.headers,
            json={
                "content": lexical_body("from the API"),
                "content_version": read["content_version"],
            },
        )
        stale = await client.patch(
            url,
            headers=owner.headers,
            json={
                "content": lexical_body("from a second writer"),
                "content_version": read["content_version"],
            },
        )

        assert unversioned.status_code == 409
        assert unversioned.json()["code"] == "LIVE_SESSION_OWNS_CONTENT"
        assert versioned.status_code == 200, versioned.text
        assert stale.status_code == 409
        assert stale.json()["code"] == "CONTENT_CHANGED"
        assert await _words(room.get_state()) == "from the API"
    finally:
        room.release()
        await collaboration_manager.leave(
            owner.guild.id, SearchEntityType.file.value, live.id
        )


async def test_a_file_keeps_a_copy_of_its_theme(
    client: AsyncClient, session: AsyncSession, acting_user
) -> None:
    """A document's theme is a copy of its own, held to what a brand is held
    to: hex colors and font names, and a name held to the rules for names
    when it is sent, not when it is read. ``null`` puts it back on the
    brand."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    theme = {
        "name": "Classic",
        "colors": {"primary": "#1E3A5F", "secondary": "#7f1d1d", "accent": "#a16207"},
        "fonts": {"heading": "Georgia", "body": "Times New Roman"},
    }
    doc = await create_file(session, owner.initiative, owner.user)
    doc.theme = {**theme, "name": "Q4 @ Home"}
    session.add(doc)
    await session.commit()
    url = owner.g(f"/files/{doc.id}")

    stored = await client.get(url, headers=owner.headers)
    assert stored.status_code == 200, stored.text
    assert stored.json()["theme"]["name"] == "Q4 @ Home"
    sent = await client.patch(
        url, headers=owner.headers, json={"theme": {**theme, "name": "Q4 @ Home"}}
    )
    assert sent.status_code == 422

    patched = await client.patch(url, headers=owner.headers, json={"theme": theme})
    assert patched.status_code == 200, patched.text
    assert patched.json()["theme"]["colors"]["primary"] == "#1e3a5f"

    named = {**theme, "colors": {**theme["colors"], "accent": "red"}}
    refused = await client.patch(url, headers=owner.headers, json={"theme": named})
    assert refused.status_code == 422

    cleared = await client.patch(url, headers=owner.headers, json={"theme": None})
    assert cleared.status_code == 200
    assert cleared.json()["theme"] is None


async def test_the_list_and_tag_tree_narrow_by_template_and_type(
    client: AsyncClient, session, acting_user
):
    """``is_template``/``file_type`` narrow the listing in SQL so the
    template picker doesn't walk the whole corpus, and the tag tree honors
    the type the list beside it is narrowed to. Each uploaded file in a list
    reports its current version's file, read for the whole page at once
    rather than once per row."""
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    actor = await acting_user(guild_role=CommunityRole.admin, initiative=True)

    native_template = await create_file(
        session, actor.initiative, actor.user, is_template=True
    )
    whiteboard_template = await create_file(
        session,
        actor.initiative,
        actor.user,
        is_template=True,
        file_type=FileType.excalidraw,
    )
    plain = await create_file(session, actor.initiative, actor.user)

    async def listed_ids(**params) -> list[int]:
        response = await client.get(
            actor.g("/files/"), headers=actor.headers, params=params
        )
        assert response.status_code == 200, (params, response.text)
        return [item["id"] for item in response.json()["items"]]

    assert set(await listed_ids(is_template=True)) == {
        native_template.id,
        whiteboard_template.id,
    }
    assert await listed_ids(is_template=True, file_type="lexical") == [
        native_template.id
    ]
    assert await listed_ids(is_template=True, kind="whiteboard") == [
        whiteboard_template.id
    ]
    assert await listed_ids(is_template=False) == [plain.id]
    response = await client.get(
        actor.g("/files/"),
        headers=actor.headers,
        params={"is_template": True, "file_type": "lexical"},
    )
    assert response.json()["total_count"] == 1

    async def untagged(**params) -> int:
        response = await client.get(
            actor.g("/tools/file/counts"),
            headers=actor.headers,
            params={**params, "include_tags": True},
        )
        assert response.status_code == 200, response.text
        return response.json()["untagged_count"]

    assert await untagged(view="templates") == 2
    assert await untagged(view="templates", filters='{"file_type": "excalidraw"}') == 1
    assert await untagged(filters='{"file_type": "lexical"}') == 1

    names = [f"page-{n}.pdf" for n in range(3)]
    for name in names:
        await create_file(
            session,
            actor.initiative,
            actor.user,
            name=name,
            file_url=f"/uploads/{guild_of(actor.initiative)}/{name}",
            original_filename=name,
        )
    url = actor.g("/files/")
    sent: list[str] = []

    def record(_conn, _cursor, statement, _params, _context, _many) -> None:
        sent.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        listed = await client.get(
            url, headers=actor.headers, params={"file_type": "pdf"}
        )
    finally:
        event.remove(Engine, "before_cursor_execute", record)
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    assert sorted(item["original_filename"] for item in items) == names
    assert len([s for s in sent if "FROM file_versions" in s]) == 1, sent


async def test_file_counts_by_initiative(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Grouped counts follow the same visibility rules as the file list."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    other_initiative = await create_initiative(session, admin.guild, admin.user)

    await create_file(session, admin.initiative, member.user)
    await create_file(session, admin.initiative, member.user)
    await create_file(session, admin.initiative, admin.user)
    await create_file(session, other_initiative, admin.user)

    # The counts span initiatives, so they answer what reaches the reader —
    # a guild admin included. Theirs is the one file they hold in each,
    # not the member's two alongside it.
    response = await client.get(
        admin.g("/tools/counts/by-initiative"), headers=admin.headers
    )
    assert response.status_code == 200
    assert response.json()["counts"]["file"] == {
        str(admin.initiative.id): 1,
        str(other_initiative.id): 1,
    }

    # A member counts only files shared with them, and gets no entry
    # at all for initiatives they are not in.
    response = await client.get(
        member.g("/tools/counts/by-initiative"), headers=member.headers
    )
    assert response.status_code == 200
    assert response.json()["counts"]["file"] == {str(admin.initiative.id): 2}
