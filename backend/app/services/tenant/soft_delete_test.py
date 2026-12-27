"""Unit tests for the generic soft-delete service.

Covers cascade-stamp on parent deletion, dedup-by-deleted_at on restore,
the needs-reassignment branch, and the upload-preservation invariants for
uploaded and native files.
"""

from typing import Any

import pytest
from sqlalchemy.orm import undefer
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.file_types import FileType
from app.core.tool_set import BUILTIN_TOOLS
from app.db.soft_delete_filter import SOFT_DELETE_MODELS, select_including_deleted
from app.db.tenancy import GUILD_SCOPED_TABLES
from app.models.platform.user import User
from app.models.tenant._mixins import ActorKind
from app.models.tenant.file import File
from app.models.tenant.initiative import Initiative
from app.models.tenant.task import Task
from app.models.tenant.upload import Upload
from app.services.tenant.lifecycle_tree import CASCADE_CHILDREN, CASCADE_PARENTS, Edge
from app.services.tenant.soft_delete import (
    restore_entity,
    soft_delete_entity,
)
from app.testing.factories import (
    create_file,
    create_guild,
    create_initiative,
    create_project,
    create_task,
    create_upload,
    create_user,
)


async def test_restoring_brings_back_only_what_went_with_the_parent(
    session: AsyncSession,
):
    """A page's conversation is the page's, so it goes into the bin with it,
    and its wiki's own thread stays where it is. Pages coming back together each
    take a name the others have not: a live page holding "foo" sends the first
    to "foo-2", which the second was about to take back. A task trashed before
    its project keeps its own stamp when the project comes back. Inside an
    archived tool, an event (which carries no ``archived_at``) and a comment on
    an archived file are simply live, so restoring the initiative puts them back
    live and the tool back in its archive."""
    from app.models.tenant.calendar import Calendar
    from app.models.tenant.calendar_event import CalendarEvent
    from app.models.tenant.comment import Comment
    from app.models.tenant.wiki import WikiPage
    from app.services.tenant.archive import archive_entity
    from app.testing.factories import (
        create_calendar,
        create_calendar_event,
        create_comment,
        create_wiki,
        create_wiki_page,
    )

    async def reread(model: Any, row_id: int) -> Any:
        return (
            await session.exec(
                select_including_deleted(model).where(model.id == row_id)
            )
        ).one()

    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    initiative = await create_initiative(session, guild, user)

    wiki = await create_wiki(session, initiative, user)
    page = await create_wiki_page(session, wiki, user)
    on_page = await create_comment(session, user, wiki_page=page)
    on_wiki = await create_comment(session, user, wiki=wiki)
    await soft_delete_entity(
        session, page, deleted_by_user_id=user.id, retention_days=30
    )
    await session.commit()
    trashed_page = await reread(WikiPage, page.id)
    assert trashed_page.deleted_at is not None
    assert (await reread(Comment, on_page.id)).deleted_at == trashed_page.deleted_at
    assert (await reread(Comment, on_wiki.id)).deleted_at is None

    steps = await create_wiki_page(session, wiki, user, title="Steps")
    for title in ("foo", "foo 2"):
        await create_wiki_page(
            session, wiki, user, title=title, parent_page_id=steps.id
        )
    await soft_delete_entity(
        session, steps, deleted_by_user_id=user.id, retention_days=30
    )
    await session.commit()
    await create_wiki_page(session, wiki, user, title="foo")
    await restore_entity(session, steps)
    await session.commit()
    children = await session.exec(
        select_including_deleted(WikiPage.slug).where(
            WikiPage.parent_page_id == steps.id
        )
    )
    slugs = children.all()
    assert len(set(slugs)) == 2, slugs
    assert not any("~" in slug for slug in slugs), slugs

    project = await create_project(session, initiative, user)
    independently_trashed = await create_task(session, project, title="indep")
    cascaded = await create_task(session, project, title="cascaded")
    for trashed in (independently_trashed, project):
        await soft_delete_entity(
            session, trashed, deleted_by_user_id=user.id, retention_days=30
        )
        await session.commit()
    stamped = await reread(Task, cascaded.id)
    assert stamped.deleted_at == project.deleted_at is not None
    assert stamped.deleted_by == user.id
    assert stamped.purge_at is not None
    await restore_entity(session, project)
    await session.commit()
    assert (await reread(Task, independently_trashed.id)).deleted_at is not None
    assert (await reread(Task, cascaded.id)).deleted_at is None

    # Trashing an initiative takes everything in it, so this one is its own.
    archived_home = await create_initiative(session, guild, user)
    calendar = await create_calendar(session, archived_home, user)
    event = await create_calendar_event(session, calendar, user)
    archived_file = await create_file(session, archived_home, user)
    comment = await create_comment(session, user, file=archived_file)
    await archive_entity(session, calendar)
    await archive_entity(session, archived_file)
    await session.commit()
    await soft_delete_entity(
        session, archived_home, deleted_by_user_id=user.id, retention_days=30
    )
    await session.commit()
    await restore_entity(session, archived_home)
    await session.commit()
    assert (await reread(CalendarEvent, event.id)).deleted_at is None
    assert (await reread(Comment, comment.id)).deleted_at is None
    refreshed_calendar = await reread(Calendar, calendar.id)
    assert refreshed_calendar.deleted_at is None
    assert refreshed_calendar.archived_at is not None


def _linking_content(target_file_id: int) -> dict:
    return {
        "root": {
            "type": "root",
            "children": [
                {
                    "type": "paragraph",
                    "children": [
                        {
                            "type": "entity-mention",
                            "entityType": "file",
                            "entityId": target_file_id,
                            "text": "Target",
                        }
                    ],
                }
            ],
        }
    }


async def test_purging_a_file_lets_go_of_what_it_alone_held(session: AsyncSession):
    """Soft-deleting a native file leaves the Upload it shows, so the image
    still works after a restore. A purge takes the uploads nothing else
    references, escaping ``_`` (a LIKE wildcard) so an unrelated file naming
    ``fileXv2.png`` does not pin ``file_v2.png``; it leaves a version's file a
    page of the same initiative shows, and takes every version of an uploaded
    file with their uploads. References to the purged file in surviving files,
    trashed ones included, become their words and lose their edges, so a
    restore after the purge brings back no dangling link; a Yjs state the
    editor cannot read is cleared, for the next session to make from the
    repaired content."""
    from sqlmodel import select

    from app.core.relationships import RelationshipType, node_id
    from app.core.search import SearchEntityType
    from app.models.tenant.file import FileVersion
    from app.models.tenant.relationship import EntityRelationship
    from app.services.tenant import content_references, file_versions
    from app.services.tenant.attachments import purge_file_uploads
    from app.services.tenant.relationships import Endpoint
    from app.services.tenant.soft_delete import hard_purge_entity

    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    initiative = await create_initiative(session, guild, user)

    await create_upload(session, guild, user, filename="abc123.png")
    native = await create_file(
        session,
        initiative,
        user,
        file_type=FileType.lexical,
        content={"text": "uses /uploads/abc123.png"},
        featured_image_url="/uploads/abc123.png",
    )
    await soft_delete_entity(
        session, native, deleted_by_user_id=user.id, retention_days=30
    )
    await session.commit()
    kept = await session.exec(select(Upload).where(Upload.filename == "abc123.png"))
    assert kept.one_or_none() is not None

    session.add(
        Upload(
            filename="file_v2.png",
            created_by=user.id,
            created_by_kind=ActorKind.member,
            size_bytes=1234,
            content_type="image/png",
        )
    )
    await session.commit()
    pinned_by_name = File(
        initiative_id=initiative.id,
        name="Doomed",
        file_type=FileType.lexical,
        content={},
        featured_image_url="/uploads/file_v2.png",
        created_by=user.id,
        created_by_kind=ActorKind.member,
    )
    session.add(pinned_by_name)
    session.add(
        File(
            initiative_id=initiative.id,
            name="Decoy",
            file_type=FileType.lexical,
            content={"src": "/uploads/fileXv2.png"},
            created_by=user.id,
            created_by_kind=ActorKind.member,
        )
    )
    await session.commit()
    await purge_file_uploads(session, [pinned_by_name])
    await session.commit()
    remaining = await session.exec(
        select(Upload).where(Upload.filename == "file_v2.png")
    )
    assert remaining.one_or_none() is None

    for name in ("shown.png", "alone.png"):
        await create_upload(session, guild, user, filename=name)
    shown = await create_file(
        session,
        initiative,
        user,
        file_url=f"/uploads/{guild.id}/shown.png",
        file_content_type="image/png",
    )
    await file_versions.add_version(
        session,
        shown,
        created_by=user.id,
        created_by_kind=ActorKind.member,
        file_url=f"/uploads/{guild.id}/alone.png",
        file_content_type="image/png",
    )
    await create_file(
        session, initiative, user, content={"src": f"/uploads/{guild.id}/shown.png"}
    )
    assert await purge_file_uploads(session, [shown]) == {"alone.png"}

    names = ["doc_v1.pdf", "doc_v2.pdf"]
    uploaded = await create_file(
        session,
        initiative,
        user,
        name="Doomed file",
        file_url=f"/uploads/{names[0]}",
        original_filename=names[0],
    )
    session.add_all(
        Upload(
            filename=name,
            created_by=user.id,
            created_by_kind=ActorKind.member,
            size_bytes=10,
            content_type="image/png",
        )
        for name in names
    )
    newest = await file_versions.add_version(
        session,
        uploaded,
        created_by=user.id,
        created_by_kind=ActorKind.member,
        file_url=f"/uploads/{names[1]}",
        file_content_type="application/pdf",
        original_filename=names[1],
    )
    await session.commit()
    assert (newest.version_number, uploaded.current_version_id) == (2, newest.id)
    await soft_delete_entity(
        session, uploaded, deleted_by_user_id=user.id, retention_days=30
    )
    await session.commit()
    await hard_purge_entity(session, uploaded)
    await session.commit()
    uploads = await session.exec(select(Upload).where(Upload.filename.in_(names)))
    versions = await session.exec(
        select(FileVersion).where(FileVersion.file_id == uploaded.id)
    )
    assert (uploads.all(), versions.all()) == ([], [])

    target = await create_file(session, initiative, user, name="Target")
    linking, trashed = [
        await create_file(
            session,
            initiative,
            user,
            name=name,
            content=_linking_content(target.id),
            yjs_state=state,
        )
        for name, state in (("Linking", b"stale-collab-state"), ("Trashed", None))
    ]
    for row in (linking, trashed):
        await content_references.sync_for_entity(
            session,
            Endpoint(SearchEntityType.file, row.id),
            body=row.content,
            author_id=user.id,
        )
    await session.commit()
    for row in (trashed, target):
        await soft_delete_entity(
            session, row, deleted_by_user_id=user.id, retention_days=30
        )
    await session.commit()
    await hard_purge_entity(session, target)
    await session.commit()
    for row in (linking, trashed):
        refreshed = (
            await session.exec(
                select_including_deleted(File)
                .where(File.id == row.id)
                .options(undefer(File.content), undefer(File.yjs_state))
            )
        ).one()
        node = refreshed.content["root"]["children"][0]["children"][0]
        assert (node["type"], node["text"]) == ("text", "Target"), row.name
        assert refreshed.yjs_state is None, row.name
    edges = await session.exec(
        select(EntityRelationship).where(
            EntityRelationship.target_node == node_id(SearchEntityType.file, target.id),
            EntityRelationship.relationship_type == RelationshipType.references.value,
        )
    )
    assert edges.all() == []


async def test_the_trash_lists_each_tree_once_and_restores_it_whole(
    session: AsyncSession, client
):
    """Soft-deleting a top-level comment stamps every reply with it, and the
    listing hides the replies behind their parent (its own dedup parent via
    ``parent_comment_id``), so no reply comes back pointing at a trashed one. A
    wiki in the bin is one entry: its pages, the pages under them and both
    threads come back with it, each page under the address it had. Whatever
    the tool, its thread is filed under it: trashing it bins the thread, the
    trash lists only the tool, and restoring it brings the thread back. Runs
    over the ``Tool`` enum, so a new tool is held to it."""
    from app.core.tools import Tool
    from app.models.platform.guild import CommunityRole
    from app.models.platform.user import UserRole
    from app.models.tenant.comment import Comment
    from app.models.tenant.wiki import WikiPage
    from app.testing.factories import (
        TOOL_FACTORIES,
        create_access_grant,
        create_comment,
        create_guild_membership,
        create_wiki,
        create_wiki_page,
        get_auth_headers,
    )

    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    await create_guild_membership(
        session, user=user, guild=guild, role=CommunityRole.admin
    )
    initiative = await create_initiative(session, guild, user)
    headers = get_auth_headers(user)
    trash = f"/api/v1/c/{guild.id}/trash"

    async def listed(reader: dict[str, str] = headers) -> set[tuple[str, int]]:
        response = await client.get(trash, headers=reader)
        assert response.status_code == 200, response.text
        return {(i["entity_type"], i["entity_id"]) for i in response.json()["items"]}

    project = await create_project(session, initiative, user)
    task = await create_task(session, project, title="Task with comments")
    parent = await create_comment(session, user, task=task)
    await create_comment(session, user, task=task, parent_comment_id=parent.id)
    await soft_delete_entity(
        session, parent, deleted_by_user_id=user.id, retention_days=30
    )
    await session.commit()
    assert await listed() == {("comment", parent.id)}

    wiki = await create_wiki(session, initiative, user)
    page = await create_wiki_page(session, wiki, user, title="Step 1")
    child = await create_wiki_page(
        session, wiki, user, title="Step 2", parent_page_id=page.id
    )
    await create_comment(session, user, wiki=wiki)
    await create_comment(session, user, wiki_page=child)
    await soft_delete_entity(
        session, wiki, deleted_by_user_id=user.id, retention_days=30
    )
    await session.commit()
    assert await listed() == {("comment", parent.id), ("wiki", wiki.id)}
    # A content grant reads the bin as the admin does.
    support = await create_user(session, role=UserRole.support)
    await create_access_grant(session, user=support, guild=guild)
    assert await listed(get_auth_headers(support)) == {
        ("comment", parent.id),
        ("wiki", wiki.id),
    }
    response = await client.post(f"{trash}/wiki/{wiki.id}/restore", headers=headers)
    assert response.status_code == 200, response.text
    pages = await session.exec(
        select_including_deleted(WikiPage.slug, WikiPage.deleted_at).where(
            WikiPage.wiki_id == wiki.id
        )
    )
    assert sorted(pages.all()) == [("step-1", None), ("step-2", None)]

    threads: dict[Tool, tuple[int, int | None]] = {}
    for tool in Tool:
        entity = await TOOL_FACTORIES[tool](session, initiative, user)
        comment = await create_comment(session, user, **{tool.value: entity})
        threads[tool] = (entity.id, comment.id)
        await soft_delete_entity(
            session, entity, deleted_by_user_id=user.id, retention_days=30
        )
        await session.commit()

    async def live_comments() -> set[int]:
        comment_ids = [comment_id for _, comment_id in threads.values()]
        rows = await session.exec(
            select_including_deleted(Comment.id).where(
                Comment.id.in_(comment_ids), Comment.deleted_at.is_(None)
            )
        )
        return set(rows.all())

    assert await live_comments() == set()
    assert await listed() == {("comment", parent.id)} | {
        (tool.value, entity_id) for tool, (entity_id, _) in threads.items()
    }
    for tool, (entity_id, _) in threads.items():
        response = await client.post(
            f"{trash}/{tool.value}/{entity_id}/restore", headers=headers
        )
        assert response.status_code == 200, (tool, response.text)
    assert await live_comments() == {comment_id for _, comment_id in threads.values()}


async def test_a_trashed_tag_or_initiative_lets_go_of_its_name(
    session: AsyncSession, client
):
    """A tag or an initiative in the trash holds no name: another is made with
    it in any case, and it comes back numbered when its name was taken
    meanwhile, or as it was when nobody took it."""
    from app.models.platform.guild import CommunityRole
    from app.models.tenant.tag import Tag
    from app.testing.factories import create_guild_membership, get_auth_headers

    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    await create_guild_membership(
        session, user=user, guild=guild, role=CommunityRole.admin
    )
    headers = get_auth_headers(user)
    base = f"/api/v1/c/{guild.id}"

    async def make(path: str, name: str) -> int:
        response = await client.post(
            f"{base}/{path}", headers=headers, json={"name": name}
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    tags = [await make("tags", name) for name in ("Alpha", "Beta")]
    for tag_id in tags:
        response = await client.delete(f"{base}/tags/{tag_id}", headers=headers)
        assert response.status_code == 204, response.text
    initiative = await create_initiative(session, guild, user, name="Ops")
    await soft_delete_entity(
        session, initiative, deleted_by_user_id=user.id, retention_days=30
    )
    await session.commit()
    await make("tags", "alpha")
    await make("initiatives", "ops")

    for kind, row_id in (
        ("tag", tags[0]),
        ("tag", tags[1]),
        ("initiative", initiative.id),
    ):
        response = await client.post(
            f"{base}/trash/{kind}/{row_id}/restore", headers=headers
        )
        assert response.status_code == 200, response.text
    names = await session.exec(
        select_including_deleted(Tag.name).where(Tag.id.in_(tags)).order_by(Tag.id)
    )
    assert names.all() == ["Alpha-2", "Beta"]
    restored = await session.exec(
        select_including_deleted(Initiative.name).where(Initiative.id == initiative.id)
    )
    assert restored.one() == "Ops-2"


async def test_a_private_initiative_keeps_its_name_from_whoever_cant_see_it(
    session: AsyncSession, client
):
    """An initiative's name is unique across the community, a private one's
    too, though it reads as absent to anybody not in it: a manager who is not
    in it gets theirs back from the trash under its name numbered, and can't
    rename one onto it."""
    from app.core.messages import InitiativeMessages
    from app.models.platform.guild import CommunityRole
    from app.testing.factories import create_guild_membership, get_auth_headers

    admin = await create_user(session)
    guild = await create_guild(session, creator=admin)
    await create_guild_membership(
        session, user=admin, guild=guild, role=CommunityRole.admin
    )
    manager = await create_user(session)
    await create_guild_membership(session, user=manager, guild=guild)
    trashed = await create_initiative(session, guild, manager, name="Hidden")
    await soft_delete_entity(
        session, trashed, deleted_by_user_id=manager.id, retention_days=30
    )
    await session.commit()
    await create_initiative(session, guild, admin, name="Hidden")
    live = await create_initiative(session, guild, manager, name="Ops")

    base = f"/api/v1/c/{guild.id}"
    headers = get_auth_headers(manager)
    renamed = await client.patch(
        f"{base}/initiatives/{live.id}", headers=headers, json={"name": "HIDDEN"}
    )
    assert renamed.status_code == 409, renamed.text
    assert renamed.json()["code"] == InitiativeMessages.NAME_EXISTS
    restored = await client.post(
        f"{base}/trash/initiative/{trashed.id}/restore", headers=headers
    )
    assert restored.status_code == 200, restored.text
    name = await session.exec(
        select_including_deleted(Initiative.name).where(Initiative.id == trashed.id)
    )
    assert name.one() == "Hidden-2"


async def test_trash_listings_page_newest_first(session: AsyncSession, client):
    """Both trash listings are windows over one order, newest first, and walking
    their pages meets every row once. ``/me/trash`` cuts its pages from the
    merge of each guild's newest rows."""
    from datetime import datetime

    from app.models.platform.guild import CommunityRole
    from app.testing.factories import create_guild_membership, get_auth_headers

    user = await create_user(session)
    headers = get_auth_headers(user)
    guilds, initiatives = [], []
    for _ in range(2):
        guild = await create_guild(session, creator=user)
        await create_guild_membership(
            session, user=user, guild=guild, role=CommunityRole.admin
        )
        guilds.append(guild)
        initiatives.append(await create_initiative(session, guild, user))
    # Trashed in turn across the two guilds, so the merge interleaves them.
    for _ in range(3):
        for guild, initiative in zip(guilds, initiatives):
            project = await create_project(session, initiative, user)
            response = await client.delete(
                f"/api/v1/c/{guild.id}/projects/{project.id}", headers=headers
            )
            assert response.status_code in (200, 204), response.text

    async def walk(path: str) -> tuple[int, list[dict]]:
        items: list[dict] = []
        page = 1
        while True:
            response = await client.get(
                path, params={"page": page, "page_size": 2}, headers=headers
            )
            assert response.status_code == 200, response.text
            body = response.json()
            items += body["items"]
            if not body["has_next"]:
                return body["total_count"], items
            page += 1

    def keyed(items: list[dict]) -> list[tuple[int, str, int]]:
        return [(i["community_id"], i["entity_type"], i["entity_id"]) for i in items]

    guild_total, guild_items = await walk(f"/api/v1/c/{guilds[0].id}/trash")
    mine_total, mine_items = await walk("/api/v1/me/trash")

    assert (guild_total, len(guild_items)) == (3, 3)
    assert (mine_total, len(set(keyed(mine_items)))) == (6, 6)
    for items in (guild_items, mine_items):
        stamps = [datetime.fromisoformat(i["deleted_at"]) for i in items]
        assert stamps == sorted(stamps, reverse=True)
    assert keyed(guild_items) == [
        key for key in keyed(mine_items) if key[0] == guilds[0].id
    ]
    assert {i["deleted_by_id"] for i in mine_items} == {user.id}


async def _file(
    session: AsyncSession,
    model: type,
    parent: SQLModel,
    edge: Edge,
    user: User,
    built: dict[type, SQLModel],
) -> SQLModel:
    """A row of ``model`` filed under ``parent`` through ``edge``. ``built`` holds
    the rows above ``parent``, by model, for a child that names one of them."""
    from app.core.tools import Tool
    from app.models.platform.guild import Guild
    from app.models.tenant._mixins import tool_models
    from app.models.tenant.calendar_event import CalendarEvent
    from app.models.tenant.collection import Collection
    from app.models.tenant.comment import Comment
    from app.models.tenant.folder import Folder
    from app.models.tenant.form import FormResponse
    from app.models.tenant.tag import Tag
    from app.models.tenant.wiki import Wiki, WikiPage
    from app.testing.factories import (
        TOOL_FACTORIES,
        create_calendar_event,
        create_collection,
        create_comment,
        create_folder,
        create_form_response,
        create_tag,
        create_task,
        create_wiki_page,
    )
    from app.testing.schema_harness import guild_of

    models = tool_models()
    tool = next((t for t in Tool if models.get(t.plural) is model), None)
    if tool is not None:
        return await TOOL_FACTORIES[tool](session, parent, user)
    if model is Task:
        return await create_task(session, parent)
    if model is CalendarEvent:
        if edge.column != "calendar_id":
            # An occurrence of a series, in the series' calendar.
            return await create_calendar_event(
                session,
                built[_model(_first_way_up(CalendarEvent).table)],
                user,
                **{edge.column: parent.id, "original_start": parent.start_at},
            )
        return await create_calendar_event(session, parent, user)
    if model is Collection:
        return await create_collection(session, parent, user)
    if model is Folder:
        return await create_folder(session, parent, user)
    if model is WikiPage:
        if edge.column == "wiki_id":
            return await create_wiki_page(session, parent, user)
        return await create_wiki_page(
            session, built[Wiki], user, **{edge.column: parent.id}
        )
    if model is FormResponse:
        return await create_form_response(session, parent, user)
    if model is Tag:
        guild = await session.get(Guild, guild_of(parent))
        return await create_tag(session, guild, initiative=parent)
    if model is Comment and edge.kind is not None:
        return await create_comment(session, user, **{edge.kind: parent})
    raise AssertionError(f"this test has no way to file a {model.__name__}")


def _model(table: Any) -> type:
    from app.db.base import MODELS_BY_TABLE

    return MODELS_BY_TABLE[table.name]


def _first_way_up(model: type) -> Edge:
    table = model.__table__  # type: ignore[attr-defined]
    return next(edge for edge in CASCADE_PARENTS[table] if edge.table is not table)


async def _build(
    session: AsyncSession,
    model: type,
    initiative: Initiative,
    user: User,
    built: dict[type, SQLModel],
) -> SQLModel:
    """A row of ``model`` and what it is filed under, up to ``initiative``, by
    the first way up the trash tree names. Every row lands in ``built``."""
    if model is Initiative:
        built[Initiative] = initiative
        return initiative
    edge = _first_way_up(model)
    parent_model = _model(edge.table)
    parent = built.get(parent_model) or await _build(
        session, parent_model, initiative, user, built
    )
    built[model] = await _file(session, model, parent, edge, user, built)
    return built[model]


def _trash_kind(model: type) -> str:
    from app.api.v1.tenant_endpoints.trash import ENTITY_REGISTRY

    return next(
        kind
        for kind, (t, _) in ENTITY_REGISTRY.items()
        if t is model.__table__  # type: ignore[attr-defined]
    )


async def test_nothing_comes_back_under_something_still_in_the_trash(
    session: AsyncSession, client
):
    """A child binned before its parent keeps its own stamp, so it stays in the
    bin when the parent comes back — and until then it cannot come back at all,
    or it would be live under something in the bin. An archive over both, which
    stamps a child that can carry one, does not change that. Runs over every
    edge of the trash tree, each case in an initiative of its own, so a new edge
    is held to it, but for what is in a folder: that comes back into the nearest
    folder still there (``folders_test.py``)."""
    from app.models.platform.guild import CommunityRole
    from app.services.tenant.archive import archive_entity, unarchive_entities
    from app.testing.factories import create_guild_membership, get_auth_headers

    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    await create_guild_membership(
        session, user=user, guild=guild, role=CommunityRole.admin
    )
    headers = get_auth_headers(user)
    trash = f"/api/v1/c/{guild.id}/trash"

    offenders = []
    for parent_table, children in CASCADE_CHILDREN.items():
        if parent_table.name == "folders":
            continue
        for edge in children:
            parent_model, child_model = _model(parent_table), _model(edge.table)
            for archived in (False, True):
                case = f"{child_model.__name__}.{edge.kind or edge.column}"
                initiative = await create_initiative(session, guild, user)
                built: dict[type, SQLModel] = {}
                parent = await _build(session, parent_model, initiative, user, built)
                child = await _file(session, child_model, parent, edge, user, built)
                for trashed in (child, parent):
                    await soft_delete_entity(
                        session, trashed, deleted_by_user_id=user.id, retention_days=30
                    )
                    await session.commit()
                if archived:
                    await archive_entity(session, initiative)
                    await session.commit()

                restore_child = f"{trash}/{_trash_kind(child_model)}/{child.id}/restore"
                child_first = await client.post(restore_child, headers=headers)
                if archived:
                    await unarchive_entities(session, [initiative])
                    await session.commit()
                parent_restored = await client.post(
                    f"{trash}/{_trash_kind(parent_model)}/{parent.id}/restore",
                    headers=headers,
                )
                child_restored = await client.post(restore_child, headers=headers)
                frozen = (
                    child_first.status_code == 409
                    and child_first.json()["code"] == "PARENT_IS_FROZEN"
                )
                if not (
                    frozen
                    and parent_restored.status_code == child_restored.status_code == 200
                ):
                    offenders.append(
                        (
                            case,
                            archived,
                            child_first.text,
                            parent_restored.status_code,
                            child_restored.status_code,
                        )
                    )
    assert not offenders, offenders


async def test_the_trash_works_inside_an_archive(session: AsyncSession, client):
    """Archived content can still be thrown away and brought back: it comes
    back into the archive, as everything around it is. A tool nobody owns comes
    back to whoever wrote it, archived or not. Runs over everything filed under
    an initiative, each in an initiative of its own."""
    from app.models.platform.guild import CommunityRole
    from app.services.tenant import ownership as ownership_service
    from app.services.tenant.archive import archive_entity
    from app.testing.factories import (
        create_guild_membership,
        get_auth_headers,
        route_session_to_guild,
    )

    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    await create_guild_membership(
        session, user=user, guild=guild, role=CommunityRole.admin
    )
    headers = get_auth_headers(user)

    offenders = []
    for model in (Initiative, *map(_model, CASCADE_PARENTS)):
        initiative = await create_initiative(session, guild, user)
        row = await _build(session, model, initiative, user, {})
        tool = ownership_service.tool_for_row(row, BUILTIN_TOOLS)
        if tool is not None:
            await route_session_to_guild(session, guild.id)
            await ownership_service.set_resource_owner(
                session, tool=tool, row=row, new_owner=None
            )
            await session.commit()
        await archive_entity(session, initiative)
        await session.commit()
        await soft_delete_entity(
            session, row, deleted_by_user_id=user.id, retention_days=30
        )
        await session.commit()

        response = await client.post(
            f"/api/v1/c/{guild.id}/trash/{_trash_kind(model)}/{row.id}/restore",
            headers=headers,
        )
        await session.refresh(row)
        owner = (
            await ownership_service.current_owner(
                session, tool=tool, resource_id=row.id
            )
            if tool is not None
            else None
        )
        got = (
            response.status_code,
            row.deleted_at,
            getattr(row, "archived_at", True) is not None,
            owner,
        )
        want = (
            200,
            None,
            True,
            ownership_service.Owner(user_id=user.id) if tool is not None else None,
        )
        if got != want:
            offenders.append((model.__name__, got, response.text))
    assert not offenders, offenders


#: Keys into the trash that a purge lets go of itself, rather than the
#: database: an upload's file on disk has to go with its row.
_PURGED_BY_HAND = {("uploads", "initiative_id")}


@pytest.mark.always
def test_what_hangs_off_the_trash_goes_with_it():
    """A row outside the trash that keys on one in it goes with it at the
    database, or lets go of it, so purging a row is one DELETE per level."""
    trashable = {model.__tablename__ for model in SOFT_DELETE_MODELS}
    held = [
        f"{table.name}.{column.name} -> {key.column.table.name}"
        for table in SQLModel.metadata.tables.values()
        if table.name in GUILD_SCOPED_TABLES and table.name not in trashable
        for column in table.columns
        for key in column.foreign_keys
        if key.column.table.name in trashable
        and (key.ondelete or "").upper() not in ("CASCADE", "SET NULL")
        and (table.name, column.name) not in _PURGED_BY_HAND
    ]
    assert not held, held
