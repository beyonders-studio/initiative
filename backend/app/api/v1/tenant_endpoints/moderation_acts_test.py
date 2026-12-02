"""What a community's moderators do to content, and the log they do it in.

Every act here is a real request through the seam, so the row policies decide
who reads what; the log's own reads go through its policy too.
"""

from __future__ import annotations

import json
from datetime import UTC

import pytest
from sqlalchemy import text
from sqlmodel import select

from app.api.v1.tenant_endpoints import moderation_test as moderation
from app.core.messages import CommentMessages, ModerationMessages
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.platform.notification import Notification, NotificationType
from app.models.tenant.comment import Comment, said_on
from app.models.tenant.intake import IntakeCase
from app.models.tenant.moderation import ModerationAction, ModerationReport
from app.models.tenant.post import Post
from app.models.tenant.reaction import Reaction
from app.models.tenant.search_entry import SearchEntry
from app.services.tenant.soft_delete import hard_purge_entity
from app.testing import (
    create_comment,
    create_post,
    create_reaction,
    create_task,
    drain_notices,
    thread_path,
)

# The moderation suite's fixtures, by name.
scene = moderation.scene
operations = moderation.operations


async def _act(client, actor, act: str, target_type: str, target_id: int, **extra):
    return await client.post(
        actor.g("/moderation/acts"),
        json={"act": act, "target_type": target_type, "target_id": target_id, **extra},
        headers=actor.headers,
    )


async def _thread(client, actor, task_id: int) -> dict:
    response = await client.get(
        actor.g(thread_path("task", task_id)), headers=actor.headers
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _log(client, actor, initiative_id: int):
    return await client.get(
        actor.g(f"/initiatives/{initiative_id}/moderation/log"), headers=actor.headers
    )


async def _system(session, guild_id: int) -> None:
    await set_rls_context(session, SystemGuild(guild_id))


async def _bell(session, user_id: int, kind: NotificationType) -> list[Notification]:
    await drain_notices()
    await set_rls_context(session, Unattributed())
    return list(
        (
            await session.exec(
                select(Notification)
                .where(Notification.user_id == user_id)
                .where(Notification.type == kind)
            )
        ).all()
    )


# -- Removing a comment ---------------------------------------------------------


async def test_a_removed_comment_is_a_tombstone_and_its_words_are_in_the_log(
    client, session, scene, reading_as
):
    """The thread shows where it was and nothing it said; the words live in the
    log alone, sealed at rest and its initiative's, and the author is told why
    but never by whom. A tombstone is not edited, reacted to or removed again,
    though the conversation goes on under it, and the database keeps it and the
    log as they are — for the comment's own author, whom the author guard lets
    write it, and for the community's own moderators, whom the row policies
    would let write the log."""
    comment = scene["comment"]
    member = scene["member"]
    reply = await create_comment(
        session, scene["mod"].user, task=scene["task"], parent_comment_id=comment.id
    )
    await create_reaction(session, scene["mod"].user, comment=comment)
    await set_rls_context(session, Unattributed())

    removed = await _act(
        client,
        scene["mod"],
        "remove",
        "comment",
        comment.id,
        reason="harassment",
        note="Second time this week.",
    )
    assert removed.status_code == 201, removed.text
    assert removed.json()["action"] == "remove"
    assert removed.json()["restorable"] is True

    page = await _thread(client, member, scene["task"].id)
    shown = {c["id"]: c for c in page["comments"]}
    tombstone = shown[comment.id]
    assert tombstone["removed"] == {"by": "moderator", "reason": "harassment"}
    assert tombstone["content"] == ""
    assert tombstone["author"] is None and tombstone["created_by"] is None
    assert tombstone["reactions"] == []
    # The reply is somebody else's words, and stays under it.
    assert shown[reply.id]["parent_comment_id"] == comment.id
    assert shown[reply.id]["removed"] is None

    await _system(session, scene["guild"].id)
    row = (await session.exec(select(Comment).where(Comment.id == comment.id))).one()
    assert row.content == "" and row.removal_id == removed.json()["id"]
    assert (
        await session.exec(select(Reaction).where(Reaction.target_id == comment.id))
    ).all() == []
    assert (
        await session.exec(
            select(SearchEntry)
            .where(SearchEntry.entity_type == "comment")
            .where(SearchEntry.entity_id == comment.id)
        )
    ).all() == []
    (action,) = (await session.exec(select(ModerationAction))).all()
    assert action.initiative_id == scene["initiative"].id
    assert action.snapshot and "A test comment" not in action.snapshot
    await set_rls_context(session, Unattributed())

    log = await _log(client, scene["mod"], scene["initiative"].id)
    assert log.status_code == 200, log.text
    (entry,) = log.json()["items"]
    assert entry["snapshot"] == "A test comment"
    assert entry["note"] == "Second time this week."
    assert entry["subject"]["id"] == member.user.id
    assert entry["actor"]["id"] == scene["mod"].user.id

    (notice,) = await _bell(
        session, member.user.id, NotificationType.moderation_removal
    )
    assert notice.data["reason"] == "harassment"
    assert notice.data["target_type"] == "comment"
    # It opens where the comment was said: its task.
    assert notice.data["target_path"] == f"/go/task/{scene['task'].id}"
    assert "actor_id" not in notice.data or notice.data["actor_id"] is None

    edited = await client.patch(
        member.g(f"/comments/{comment.id}"),
        json={"content": "Back again"},
        headers=member.headers,
    )
    assert edited.status_code == 400
    assert edited.json()["detail"] == CommentMessages.REMOVED
    reacted = await client.put(
        member.g(f"/reactions/comment/{comment.id}"),
        json={"emoji": "\N{THUMBS UP SIGN}"},
        headers=member.headers,
    )
    assert reacted.status_code == 409
    again = await _act(
        client, scene["mod"], "remove", "comment", comment.id, reason="spam"
    )
    assert again.status_code == 409
    assert again.json()["detail"] == ModerationMessages.ALREADY_REMOVED
    replied = await client.post(
        member.g("/comments/"),
        json={
            "subject_type": "task",
            "subject_id": scene["task"].id,
            "content": "Fair enough",
            "parent_comment_id": comment.id,
        },
        headers=member.headers,
    )
    assert replied.status_code == 201, replied.text

    params = {"id": comment.id, "action": removed.json()["id"]}
    for who, statement in (
        ("member", "UPDATE comments SET content = 'edited' WHERE id = :id"),
        ("mod", "UPDATE moderation_actions SET note = 'edited' WHERE id = :action"),
        ("mod", "DELETE FROM moderation_actions WHERE id = :action"),
    ):
        asking = await reading_as(scene[who].user.id, scene["guild"].id)
        with pytest.raises(Exception) as refused:
            await asking.exec(text(statement), params=params)
        # object_not_in_prerequisite_state
        assert getattr(refused.value.orig, "sqlstate", None) == "55000", statement
        await asking.rollback()


async def test_only_moderators_act_and_a_restore_undoes_only_the_removal_standing(
    client, session, scene, acting_user
):
    """Full access or community admin act and read the log; a manager runs the
    work, and does not moderate it. A removal needs a reason and a warning
    needs words. Restoring puts the words back once, and undoes only the
    removal standing on the thing — not an earlier one, nor its author's own
    delete since."""
    manager = await acting_user(
        guild=scene["guild"],
        initiative=scene["initiative"],
        initiative_role="project_manager",
    )
    mod = scene["mod"]
    comment = scene["comment"]
    for actor in (scene["member"], manager):
        refused = await _act(
            client, actor, "remove", "comment", comment.id, reason="spam"
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"] == ModerationMessages.NOT_A_MODERATOR
        assert (await _log(client, actor, scene["initiative"].id)).status_code == 403
    # And a manager's Delete is their own comments' alone now.
    deleted = await client.delete(
        manager.g(f"/comments/{comment.id}"), headers=manager.headers
    )
    assert deleted.status_code == 403
    assert deleted.json()["detail"] == CommentMessages.AUTHOR_ONLY_DELETE

    target = ("comment", comment.id)
    assert (await _act(client, mod, "remove", *target)).status_code == 422
    assert (await _act(client, mod, "warn", *target, note="  ")).status_code == 422
    assert (await _act(client, mod, "restore", *target)).status_code == 422

    async def restore(action_id: int, **body):
        return await client.post(
            mod.g(f"/moderation/acts/{action_id}/restore"),
            json=body,
            headers=mod.headers,
        )

    removed = await _act(client, mod, "remove", *target, reason="off_topic")
    action_id = removed.json()["id"]
    restored = await restore(action_id, note="Misread it.")
    assert restored.status_code == 200, restored.text
    assert restored.json()["action"] == "restore"
    (shown,) = (await _thread(client, scene["member"], scene["task"].id))["comments"]
    assert shown["removed"] is None
    assert shown["content"] == "A test comment"
    assert shown["author"]["id"] == scene["member"].user.id
    twice = await restore(action_id)
    assert twice.status_code == 409
    assert twice.json()["detail"] == ModerationMessages.NOT_REMOVED
    log = (await _log(client, mod, scene["initiative"].id)).json()["items"]
    assert [entry["action"] for entry in log] == ["restore", "remove"]
    assert all(entry["restorable"] is False for entry in log)

    post = await create_post(session, scene["initiative"], scene["member"].user)
    await set_rls_context(session, Unattributed())
    first = (await _act(client, mod, "remove", "post", post.id, reason="spam")).json()
    assert (await restore(first["id"])).status_code == 200
    second = (await _act(client, mod, "remove", "post", post.id, reason="hate")).json()
    # The first was answered already; the second is the one standing.
    stale = await restore(first["id"])
    assert stale.status_code == 409
    assert stale.json()["detail"] == ModerationMessages.NOT_REMOVED
    assert (await restore(second["id"])).status_code == 200
    # Deleted by its author since: not a moderator's removal to undo.
    third = (await _act(client, mod, "remove", "post", post.id, reason="spam")).json()
    await _system(session, scene["guild"].id)
    row = (
        await session.exec(
            select(Post)
            .where(Post.id == post.id)
            .execution_options(include_deleted=True, populate_existing=True)
        )
    ).one()
    row.deleted_by = scene["member"].user.id
    session.add(row)
    await session.commit()
    await set_rls_context(session, Unattributed())
    assert (await restore(third["id"])).status_code == 409


# -- Other content ----------------------------------------------------------------


async def test_a_post_comes_back_reactions_clear_and_a_locked_thread_reads(
    client, session, scene, capfd
):
    """A removed post goes to the trash and comes back. Clearing reactions takes
    every one off. A community's own moderators' locks stay out of the
    platform's audit log. A locked thread reads, and nobody adds to it or edits
    what is in it — its author or a moderator — until it is reopened; taking
    one's own comment back is still a delete."""
    from app.testing.audit import emitted

    comment = scene["comment"]
    mod = scene["mod"]
    member = scene["member"]
    task_id = scene["task"].id

    post = await create_post(session, scene["initiative"], member.user)
    await set_rls_context(session, Unattributed())
    removed = await _act(
        client, mod, "remove", "post", post.id, reason="misinformation"
    )
    assert removed.status_code == 201, removed.text
    await _system(session, scene["guild"].id)
    row = (
        await session.exec(
            select(Post)
            .where(Post.id == post.id)
            .execution_options(include_deleted=True, populate_existing=True)
        )
    ).one()
    assert row.deleted_at is not None
    assert row.deleted_by == mod.user.id
    await set_rls_context(session, Unattributed())
    # The post is gone, so its author is sent to the board it was on.
    (notice,) = await _bell(
        session, member.user.id, NotificationType.moderation_removal
    )
    assert notice.data["target_path"] == f"/i/{scene['initiative'].id}/posts"
    restored = await client.post(
        mod.g(f"/moderation/acts/{removed.json()['id']}/restore"),
        json={},
        headers=mod.headers,
    )
    assert restored.status_code == 200, restored.text
    await _system(session, scene["guild"].id)
    row = (
        await session.exec(
            select(Post)
            .where(Post.id == post.id)
            .execution_options(include_deleted=True, populate_existing=True)
        )
    ).one()
    assert row.deleted_at is None
    await set_rls_context(session, Unattributed())

    await create_reaction(session, mod.user, comment=comment)
    await create_reaction(
        session, member.user, comment=comment, emoji="\N{HEAVY BLACK HEART}"
    )
    await set_rls_context(session, Unattributed())
    cleared = await _act(client, mod, "clear_reactions", "comment", comment.id)
    assert cleared.status_code == 201, cleared.text
    (shown,) = (await _thread(client, member, task_id))["comments"]
    assert shown["reactions"] == []
    not_taken = await _act(client, mod, "clear_reactions", "task", task_id)
    assert not_taken.json()["detail"] == ModerationMessages.ACT_NOT_TAKEN

    emitted(capfd)
    for act in ("lock_comments", "unlock_comments"):
        response = await _act(client, mod, act, "task", task_id)
        assert response.status_code == 201, response.text
    assert [
        line["event_type"]
        for line in emitted(capfd)
        if line["event_type"].startswith("moderation.")
    ] == []

    locked = await _act(client, mod, "lock_comments", "task", task_id)
    assert locked.status_code == 201, locked.text
    again = await _act(client, mod, "lock_comments", "task", task_id)
    assert again.json()["detail"] == ModerationMessages.ALREADY_LOCKED
    page = await _thread(client, member, task_id)
    assert page["locked"] is True and page["can_moderate"] is False
    assert len(page["comments"]) == 1
    body = {"content": "One more thing", "subject_type": "task", "subject_id": task_id}
    # Nobody, the moderators included: reopening it is how anyone adds to it.
    for actor in (member, mod):
        refused = await client.post(
            actor.g("/comments/"), json=body, headers=actor.headers
        )
        assert refused.status_code == 403
        assert refused.json()["detail"] == CommentMessages.LOCKED
    unlocked = await _act(client, mod, "unlock_comments", "task", task_id)
    assert unlocked.status_code == 201, unlocked.text
    reopened = await client.post(
        member.g("/comments/"), json=body, headers=member.headers
    )
    assert reopened.status_code == 201, reopened.text
    # Only what a thread hangs off takes a lock.
    not_taken = await _act(client, mod, "lock_comments", "comment", comment.id)
    assert not_taken.json()["detail"] == ModerationMessages.ACT_NOT_TAKEN

    said = await client.post(
        mod.g("/comments/"),
        json={
            "subject_type": "task",
            "subject_id": task_id,
            "content": "Please keep it civil.",
        },
        headers=mod.headers,
    )
    assert said.status_code == 201, said.text
    locked = await _act(client, mod, "lock_comments", "task", task_id)
    assert locked.status_code == 201, locked.text
    for actor, comment_id in ((member, comment.id), (mod, said.json()["id"])):
        edited = await client.patch(
            actor.g(f"/comments/{comment_id}"),
            json={"content": "Rewritten"},
            headers=actor.headers,
        )
        assert edited.status_code == 403, edited.text
        assert edited.json()["detail"] == CommentMessages.LOCKED
    taken_back = await client.delete(
        member.g(f"/comments/{comment.id}"), headers=member.headers
    )
    assert taken_back.status_code == 204, taken_back.text
    # Reopened, it can be edited again.
    await _act(client, mod, "unlock_comments", "task", task_id)
    edited = await client.patch(
        mod.g(f"/comments/{said.json()['id']}"),
        json={"content": "Please keep it civil, all."},
        headers=mod.headers,
    )
    assert edited.status_code == 200, edited.text


async def test_locking_and_writing_take_turns_on_a_thread(client, session, scene):
    """A lock placed while a comment is being written waits for it, holding
    nothing the comment's write still needs, so neither is cancelled. An edit
    arriving while a lock is being placed waits for it, then finds the thread
    locked."""
    import asyncio
    from datetime import datetime

    from sqlalchemy import text as sql

    from app.db import cohorts
    from app.db.advisory_locks import LockNamespace, advisory_lock
    from app.models.tenant.task import Task
    from app.services.tenant.comments import thread_key

    guild_id = scene["mod"].guild.id
    task_id = scene["task"].id
    async with cohorts.system_session(guild_id) as writing:
        await set_rls_context(writing, SystemGuild(guild_id))
        await advisory_lock(
            writing,
            LockNamespace.COMMENT_THREAD,
            thread_key(guild_id, "tasks", task_id),
        )
        locking = asyncio.create_task(
            _act(client, scene["mod"], "lock_comments", "task", task_id)
        )
        await asyncio.sleep(0.3)
        assert not locking.done()
        # What a comment's insert takes on its parent: refused while the lock
        # act holds the row, which it must not yet.
        await writing.exec(sql("SET LOCAL lock_timeout = '2s'"))
        await writing.exec(
            sql("SELECT id FROM tasks WHERE id = :id FOR KEY SHARE").bindparams(
                id=task_id
            )
        )
        await writing.commit()
    locked = await locking
    assert locked.status_code == 201, locked.text

    unlocked = await _act(client, scene["mod"], "unlock_comments", "task", task_id)
    assert unlocked.status_code == 201, unlocked.text

    async with cohorts.system_session(guild_id) as placing:
        await set_rls_context(placing, SystemGuild(guild_id))
        await advisory_lock(
            placing,
            LockNamespace.COMMENT_THREAD,
            thread_key(guild_id, "tasks", task_id),
        )
        task = (await placing.exec(select(Task).where(Task.id == task_id))).one()
        task.comments_locked_at = datetime.now(UTC)
        placing.add(task)
        await placing.flush()

        edit = asyncio.create_task(
            client.patch(
                scene["member"].g(f"/comments/{scene['comment'].id}"),
                json={"content": "Rewritten"},
                headers=scene["member"].headers,
            )
        )
        await asyncio.sleep(0.3)
        assert not edit.done()
        await placing.commit()
    edited = await edit
    assert edited.status_code == 403, edited.text
    assert edited.json()["detail"] == CommentMessages.LOCKED


# -- A warning, and an author deleting their own comment ---------------------------


async def test_a_warning_reaches_the_author_and_an_author_takes_a_comment_back(
    client, session, scene
):
    """A warning reaches its author in the moderators' words. An author
    deleting a lone comment trashes it as before; one with replies leaves them
    in place under a tombstone, the same for everyone, and stays one once the
    trash lets go of it."""
    member = scene["member"]
    comment = scene["comment"]
    warned = await _act(
        client,
        scene["mod"],
        "warn",
        "comment",
        comment.id,
        note="Keep it civil, please.",
    )
    assert warned.status_code == 201, warned.text
    assert warned.json()["subject"]["id"] == member.user.id
    (notice,) = await _bell(
        session, member.user.id, NotificationType.moderation_warning
    )
    assert notice.data["message"] == "Keep it civil, please."
    assert notice.data["target_path"] == f"/go/task/{scene['task'].id}"

    lone_task = await create_task(session, scene["admin"].project)
    lone = await create_comment(session, member.user, task=lone_task)
    await set_rls_context(session, Unattributed())
    deleted = await client.delete(
        member.g(f"/comments/{lone.id}"), headers=member.headers
    )
    assert deleted.status_code == 204, deleted.text
    assert (await _thread(client, member, lone_task.id))["comments"] == []

    reply = await create_comment(
        session, scene["mod"].user, task=scene["task"], parent_comment_id=comment.id
    )
    await set_rls_context(session, Unattributed())
    deleted = await client.delete(
        member.g(f"/comments/{comment.id}"), headers=member.headers
    )
    assert deleted.status_code == 204, deleted.text
    # The same for everyone: those the trash hides it from, and its author
    # and the community's admin, whom the trash lets see it.
    for reader in (scene["mod"], member, scene["admin"]):
        shown = {
            c["id"]: c
            for c in (await _thread(client, reader, scene["task"].id))["comments"]
        }
        assert shown[comment.id]["removed"] == {"by": "author", "reason": None}
        assert shown[comment.id]["content"] == ""
        assert shown[reply.id]["parent_comment_id"] == comment.id
    # The reply is its writer's to change still: nothing above it froze it.
    edited = await client.patch(
        scene["mod"].g(f"/comments/{reply.id}"),
        json={"content": "Edited after"},
        headers=scene["mod"].headers,
    )
    assert edited.status_code == 200, edited.text

    # It is in its author's trash, whole, until the trash lets go of it — and
    # then it stays as a tombstone, for the reply.
    await _system(session, scene["guild"].id)
    row = (
        await session.exec(
            select(Comment)
            .where(Comment.id == comment.id)
            .execution_options(include_deleted=True)
        )
    ).one()
    assert row.deleted_at is not None and row.content == "A test comment"
    await hard_purge_entity(session, row)
    await session.commit()
    row = (
        await session.exec(
            select(Comment)
            .where(Comment.id == comment.id)
            .execution_options(include_deleted=True, populate_existing=True)
        )
    ).one()
    assert row.deleted_at is None and row.removed_at is not None
    assert row.content == "" and row.removal_id is None
    await set_rls_context(session, Unattributed())
    shown = {
        c["id"]: c
        for c in (await _thread(client, scene["mod"], scene["task"].id))["comments"]
    }
    assert shown[comment.id]["removed"] == {"by": "author", "reason": None}


# -- Settling a report acts on it --------------------------------------------------


async def test_settling_as_removed_takes_it_down(client, session, scene):
    """An illegal report names its law and says what is wrong before it is
    filed; settling one as removed takes the thing down."""
    for body, code in (
        ({"reason": "illegal", "detail": "x"}, ModerationMessages.LEGAL_BASIS_REQUIRED),
        (
            {"reason": "illegal", "legal_basis": "privacy"},
            ModerationMessages.DETAIL_REQUIRED,
        ),
        ({"reason": "other"}, ModerationMessages.DETAIL_REQUIRED),
        (
            {"reason": "spam", "legal_basis": "fraud"},
            ModerationMessages.LEGAL_BASIS_NOT_TAKEN,
        ),
    ):
        refused = await moderation._report_comment(client, scene, **body)
        assert refused.status_code == 400, (body, refused.text)
        assert refused.json()["detail"] == code

    report_id = await moderation._filed_report_id(client, session, scene)
    settled = await client.post(
        scene["mod"].g(f"/reports/{report_id}/settle"),
        json={"outcome": "content_removed", "note": "Clear spam."},
        headers=scene["mod"].headers,
    )
    assert settled.status_code == 200, settled.text
    assert settled.json()["action_id"] is not None

    (shown,) = (await _thread(client, scene["member"], scene["task"].id))["comments"]
    # For the reason it was reported for, unless the moderator said otherwise.
    assert shown["removed"] == {"by": "moderator", "reason": "spam"}

    (entry,) = (await _log(client, scene["mod"], scene["initiative"].id)).json()[
        "items"
    ]
    assert entry["report_id"] == report_id
    assert entry["id"] == settled.json()["action_id"]


async def test_settling_as_warned_tells_the_author_and_the_platform_logs_its_acts(
    client, session, scene, capfd
):
    """Settling as warned tells the author, and nothing about who reported it.
    Without a platform inbox, an illegal report tells its reporter who to tell.
    A community's own moderators write only to its log; a platform moderator
    acting under a Moderate grant writes to the platform's audit log too,
    naming the grant."""
    from app.core.audit_events import AuditEventType
    from app.models.platform.app_setting import AppSetting
    from app.testing import create_user
    from app.testing.audit import emitted
    from app.testing.factories import create_access_grant, get_auth_headers

    report_id = await moderation._filed_report_id(client, session, scene)
    url = scene["mod"].g(f"/reports/{report_id}/settle")
    silent = await client.post(
        url, json={"outcome": "member_warned"}, headers=scene["mod"].headers
    )
    assert silent.status_code == 422
    settled = await client.post(
        url,
        json={"outcome": "member_warned", "message": "Please stop posting links."},
        headers=scene["mod"].headers,
    )
    assert settled.status_code == 200, settled.text
    (notice,) = await _bell(
        session, scene["member"].user.id, NotificationType.moderation_warning
    )
    assert notice.data["message"] == "Please stop posting links."
    # Nothing about who reported it, or how many did.
    assert "reporter" not in json.dumps(notice.data)

    await set_rls_context(session, Unattributed())
    row = (await session.exec(select(AppSetting).where(AppSetting.id == 1))).first()
    if row is None:
        row = AppSetting(id=1)
    row.intake_general_contact = "abuse@example.org"
    session.add(row)
    await session.commit()
    filed = await moderation._report_comment(
        client,
        scene,
        reason="illegal",
        legal_basis="fraud",
        detail="A scam link.",
    )
    assert filed.status_code == 202, filed.text
    assert filed.json()["platform_contact"] == "abuse@example.org"

    guild = scene["mod"].guild
    platform = await create_user(session, role="moderator")
    grant = await create_access_grant(
        session, user=platform, guild=guild, access_level="moderate"
    )
    await set_rls_context(session, Unattributed())
    headers = get_auth_headers(platform)
    task_id = scene["task"].id
    emitted(capfd)
    for act in ("lock_comments", "unlock_comments"):
        response = await client.post(
            f"/api/v1/c/{guild.id}/moderation/acts",
            json={"act": act, "target_type": "task", "target_id": task_id},
            headers=headers,
        )
        assert response.status_code == 201, response.text
    removed = await client.post(
        f"/api/v1/c/{guild.id}/moderation/acts",
        json={
            "act": "remove",
            "target_type": "comment",
            "target_id": scene["comment"].id,
            "reason": "spam",
        },
        headers=headers,
    )
    assert removed.status_code == 201, removed.text
    lines = emitted(capfd)
    kinds = [line["event_type"] for line in lines]
    for event in (
        AuditEventType.MODERATION_COMMENTS_LOCKED,
        AuditEventType.MODERATION_COMMENTS_UNLOCKED,
        AuditEventType.MODERATION_CONTENT_REMOVED,
    ):
        assert kinds.count(event.value) == 1, kinds
    line = next(
        line
        for line in lines
        if line["event_type"] == AuditEventType.MODERATION_CONTENT_REMOVED.value
    )
    assert line["actor_user_id"] == platform.id
    assert line["guild_id"] == guild.id
    assert line["detail"]["via_grant_id"] == grant.id
    assert line["detail"]["action_id"] == removed.json()["id"]
    # Never the words a removal took down.
    assert scene["comment"].content not in json.dumps(line)


# -- Reporting something illegal ---------------------------------------------------


async def test_an_illegal_report_goes_to_the_community_and_the_platform(
    client, session, scene, operations
):
    filed = await moderation._report_comment(
        client,
        scene,
        reason="illegal",
        legal_basis="privacy",
        detail="They posted my home address.",
    )
    assert filed.status_code == 202, filed.text
    assert filed.json()["venue"] == "initiative"
    assert filed.json()["platform_contact"] is None

    await _system(session, scene["guild"].id)
    report = (await session.exec(select(ModerationReport))).one()
    assert report.legal_basis == "privacy"
    assert report.platform_notified_at is not None
    await _system(session, operations["guild"].id)
    case = (await session.exec(select(IntakeCase))).one()
    assert report.platform_case_id == case.task_id
    # The reporter follows it from their tickets.
    assert case.filer_user_id == scene["member"].user.id
    assert case.dedupe_key == (
        f"report:{scene['guild'].id}:comment:{scene['comment'].id}"
    )
    await set_rls_context(session, Unattributed())

    card = (
        await client.get(moderation._reports_url(scene), headers=scene["mod"].headers)
    ).json()["items"][0]
    assert card["platform_notified_at"] is not None
    assert card["legal_basis"] == "privacy"

    # Settling the community's half notes it on the platform's case.
    settled = await client.post(
        scene["mod"].g(f"/reports/{report.id}/settle"),
        json={"outcome": "dismissed"},
        headers=scene["mod"].headers,
    )
    assert settled.status_code == 200, settled.text
    await _system(session, operations["guild"].id)
    notes = (
        await session.exec(
            select(Comment.system_kind).where(said_on("task", case.task_id))
        )
    ).all()
    assert "community_settled" in notes


async def test_a_child_safety_report_carries_no_files_and_asks_for_a_hold(
    client, session, scene, operations
):
    body = {
        "stream": "moderation",
        "target_type": "comment",
        "target_id": scene["comment"].id,
        "reason": "illegal",
        "legal_basis": "child_safety",
        "detail": "In this thread.",
        "community_id": scene["guild"].id,
    }
    with_file = await client.post(
        "/api/v1/me/tickets",
        data={"payload": json.dumps(body)},
        files={
            "files": (
                "where.pdf",
                b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n",
                "application/pdf",
            )
        },
        headers=scene["member"].headers,
    )
    assert with_file.status_code == 400, with_file.text
    assert with_file.json()["detail"] == ModerationMessages.NO_ATTACHMENTS

    filed = await moderation._report_comment(
        client,
        scene,
        reason="illegal",
        legal_basis="child_safety",
        detail="In this thread.",
    )
    assert filed.status_code == 202, filed.text
    await _system(session, operations["guild"].id)
    case = (await session.exec(select(IntakeCase))).one()
    notes = (
        await session.exec(
            select(Comment.system_kind).where(said_on("task", case.task_id))
        )
    ).all()
    assert "hold_requested" in notes


async def test_a_later_illegal_report_makes_the_open_one_illegal_and_held_stays_up(
    client, session, scene, operations
):
    """The gravest reason wins, with the law it names. Held is out of sight,
    not down: closing the report as removed would record a removal the hold's
    end could undo."""
    first = await moderation._report_comment(client, scene, reason="spam")
    assert first.status_code == 202, first.text
    second = await moderation._report(
        client,
        scene["mod"],
        target_type="comment",
        target_id=scene["comment"].id,
        reason="illegal",
        legal_basis="privacy",
        detail="My address.",
        community_id=scene["guild"].id,
    )
    assert second.status_code == 202, second.text

    await _system(session, scene["guild"].id)
    report = (await session.exec(select(ModerationReport))).one()
    assert report.reason == "illegal"
    assert report.legal_basis == "privacy"
    assert report.platform_notified_at is not None
    await set_rls_context(session, Unattributed())

    report_id = await moderation._filed_report_id(client, session, scene)
    assert report_id == report.id
    held = await client.post(
        scene["mod"].g("/holds"),
        json={
            "target_type": "comment",
            "target_id": scene["comment"].id,
            "reason": "legal_request",
        },
        headers=scene["mod"].headers,
    )
    assert held.status_code == 201, held.text
    settled = await client.post(
        scene["mod"].g(f"/reports/{report_id}/settle"),
        json={"outcome": "content_removed"},
        headers=scene["mod"].headers,
    )
    assert settled.status_code == 409, settled.text
    await _system(session, scene["guild"].id)
    report = (
        await session.exec(
            select(ModerationReport)
            .where(ModerationReport.id == report_id)
            .execution_options(populate_existing=True)
        )
    ).one()
    assert report.outcome is None


async def test_child_safety_asks_for_a_hold_on_a_case_already_open(
    client, session, scene, operations
):
    """A case another law opened still hears that a hold is needed — once."""
    for actor, basis in (
        (scene["member"], "privacy"),
        (scene["mod"], "child_safety"),
        (scene["member"], "child_safety"),
    ):
        filed = await moderation._report(
            client,
            actor,
            target_type="comment",
            target_id=scene["comment"].id,
            reason="illegal",
            legal_basis=basis,
            detail="Here.",
            community_id=scene["guild"].id,
        )
        assert filed.status_code == 202, filed.text

    await _system(session, operations["guild"].id)
    case = (await session.exec(select(IntakeCase))).one()
    notes = (
        await session.exec(
            select(Comment.system_kind).where(said_on("task", case.task_id))
        )
    ).all()
    assert notes.count("hold_requested") == 1
