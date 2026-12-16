"""Holds: content kept in place for the platform.

A held thing reads as absent to the whole community, its admins and the
moderator who held it included, can't be changed or destroyed by anyone in
it, and comes back only when the platform releases it. Every read here is a
real request through the seam, so the row policies decide, not the code.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlmodel import select

from app.api.v1.tenant_endpoints import moderation_test as moderation
from app.core.messages import HoldMessages
from app.db.holds import HoldsInForce, refuse_while_held
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityRole
from app.models.tenant.collection import Collection
from app.models.tenant.comment import Comment, said_on
from app.models.tenant.content_hold import ContentHold
from app.models.tenant.intake import IntakeCase
from app.models.tenant.task import Task
from app.services.platform import holds as holds_service
from app.testing import (
    COUNTERS_UID,
    add_counter,
    create_collection,
    create_comment,
    create_file,
    create_user,
    install_tool_plugin,
    thread_path,
)
from app.testing.factories import create_access_grant, get_auth_headers

# The moderation suite's fixtures, by name.
scene = moderation.scene
operations = moderation.operations


async def _hold(client, actor, target_type: str, target_id: int, **extra):
    return await client.post(
        actor.g("/holds"),
        json={
            "target_type": target_type,
            "target_id": target_id,
            "reason": "legal_request",
            **extra,
        },
        headers=actor.headers,
    )


async def _thread(client, actor, task_id: int) -> list[dict]:
    response = await client.get(
        actor.g(thread_path("task", task_id)), headers=actor.headers
    )
    assert response.status_code == 200, response.text
    return response.json()["comments"]


async def _system(session, guild_id: int):
    await set_rls_context(session, SystemGuild(guild_id))


async def _moderator(session, guild, level: str = "moderate", role: str = "moderator"):
    """Platform staff holding a content grant on ``guild``: a moderator, with
    the moderate grant, unless told otherwise."""
    user = await create_user(session, role=role)
    await create_access_grant(session, user=user, guild=guild, access_level=level)
    return user


# -- Placing ------------------------------------------------------------------


async def test_a_held_comment_reads_as_absent_to_the_whole_community(
    client, session, scene, operations, monkeypatch
):
    """A hold needs a moderator (403), a legal basis for illegal content (400)
    and a target the reader can see (404). A held comment is absent from the
    thread for the moderator and its author; a reply to it stays. The hold
    opens a case in the operations community and blocks deleting the
    community. A moderate grantee reads the comment and lists the hold; read
    and read_write grantees and the community do not. A hold standing 30 days
    is noted on its case once, and a note that failed is retried."""
    mod, member, guild = scene["mod"], scene["member"], scene["guild"]
    comment, task = scene["comment"], scene["task"]

    refused = await _hold(client, member, "comment", comment.id)
    assert refused.status_code == 403
    assert refused.json()["code"] == HoldMessages.NOT_ALLOWED
    lawless = await _hold(client, mod, "comment", comment.id, reason="illegal_content")
    assert lawless.status_code == 400
    assert lawless.json()["code"] == HoldMessages.LEGAL_BASIS_REQUIRED
    assert (await _hold(client, mod, "comment", 999_999)).status_code == 404

    reply = await create_comment(
        session, mod.user, task=task, parent_comment_id=comment.id
    )
    await set_rls_context(session, Unattributed())
    response = await _hold(client, mod, "comment", comment.id)
    assert response.status_code == 201, response.text

    for actor in (mod, member):
        assert comment.id not in {
            c["id"] for c in await _thread(client, actor, task.id)
        }
    thread = await _thread(client, member, task.id)
    assert [(c["id"], c["parent_comment_id"]) for c in thread] == [
        (reply.id, comment.id)
    ]

    await _system(session, guild.id)
    held = (await session.exec(select(Comment).where(Comment.id == comment.id))).one()
    assert held.held_at is not None
    (hold,) = (await session.exec(select(ContentHold))).all()
    assert hold.placed_via == "community"
    case_task_id = hold.case_task_id
    assert case_task_id is not None
    await set_rls_context(session, Unattributed())
    await _system(session, operations["guild"].id)
    case = (await session.exec(select(IntakeCase))).one()
    assert case.task_id == case_task_id
    assert case.dedupe_key == f"hold:{guild.id}:comment:{comment.id}"
    await set_rls_context(session, Unattributed())

    with pytest.raises(HoldsInForce):
        await refuse_while_held(guild.id)

    path = f"/api/v1/c/{guild.id}/comments"
    params = {"subject_type": "task", "subject_id": task.id}
    moderator = await _moderator(session, guild)
    seen = await client.get(path, params=params, headers=get_auth_headers(moderator))
    assert comment.id in {c["id"] for c in seen.json()["comments"]}
    holds = await client.get(
        f"/api/v1/c/{guild.id}/holds", headers=get_auth_headers(moderator)
    )
    (listed,) = holds.json()["items"]
    assert listed["target_id"] == comment.id
    for level in ("read", "read_write"):
        other = await _moderator(session, guild, level, role="support")
        seen = await client.get(path, params=params, headers=get_auth_headers(other))
        assert comment.id not in {c["id"] for c in seen.json()["comments"]}
        holds = await client.get(
            f"/api/v1/c/{guild.id}/holds", headers=get_auth_headers(other)
        )
        # Refused rather than empty: told they lack the grant, not that
        # nothing is held.
        assert holds.status_code == 403
    # The community reads none of the platform's record.
    holds = await client.get(mod.g("/holds"), headers=mod.headers)
    assert holds.status_code == 403
    assert holds.json()["code"] == HoldMessages.NOT_ALLOWED

    await set_rls_context(session, Unattributed())
    await _system(session, guild.id)
    hold = (await session.exec(select(ContentHold))).one()
    hold.placed_at = datetime.now(UTC) - timedelta(days=31)
    session.add(hold)
    await session.commit()

    async def unwritten(*args, **kwargs):
        return False

    noted = holds_service._note_on_case
    # Set back by hand: undoing the fixture's monkeypatch would undo the
    # suite's own patches with it.
    monkeypatch.setattr(holds_service, "_note_on_case", unwritten)
    await _system(session, guild.id)
    assert await holds_service.remind_due(session, guild.id) == 0
    monkeypatch.setattr(holds_service, "_note_on_case", noted)
    await _system(session, guild.id)
    assert await holds_service.remind_due(session, guild.id) == 1
    await _system(session, guild.id)
    assert await holds_service.remind_due(session, guild.id) == 0

    await _system(session, operations["guild"].id)
    notes = (
        await session.exec(
            select(Comment.system_kind).where(said_on("task", case_task_id))
        )
    ).all()
    assert "hold_reminder" in notes
    assert "hold_placed" in notes


async def test_settling_a_report_as_held_hands_it_over_hidden(
    client, session, scene, operations
):
    report_id = await moderation._filed_report_id(
        client, session, scene, reason="harassment", detail="They posted my address."
    )
    settle = f"/api/v1/c/{scene['guild'].id}/reports/{report_id}/settle"

    # A hold goes with ``held``, and only with it.
    for body in (
        {"outcome": "held"},
        {"outcome": "escalated", "hold": {"reason": "legal_request"}},
    ):
        refused = await client.post(settle, json=body, headers=scene["mod"].headers)
        assert refused.status_code == 422

    response = await client.post(
        settle,
        json={
            "outcome": "held",
            "note": "Doxxing.",
            "hold": {
                "reason": "illegal_content",
                "legal_basis": "privacy",
                "note": "Reported to the police, ref 7",
            },
        },
        headers=scene["mod"].headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "held"

    # Gone from the community, the moderator who settled it included.
    assert scene["comment"].id not in {
        c["id"] for c in await _thread(client, scene["mod"], scene["task"].id)
    }

    # One case: the report's, carrying the reporters, with the hold worked on it.
    await _system(session, operations["guild"].id)
    (case,) = (await session.exec(select(IntakeCase))).all()
    assert (
        case.dedupe_key == f"report:{scene['guild'].id}:comment:{scene['comment'].id}"
    )
    task = (await session.exec(select(Task).where(Task.id == case.task_id))).one()
    assert "They posted my address." in (task.description or "")
    await set_rls_context(session, Unattributed())
    await _system(session, scene["guild"].id)
    hold = (await session.exec(select(ContentHold))).one()
    assert hold.case_task_id == case.task_id
    assert hold.reason == "illegal_content"
    assert hold.legal_basis == "privacy"


async def test_with_nowhere_to_send_it_nothing_is_held(client, session, scene):
    response = await _hold(client, scene["mod"], "comment", scene["comment"].id)
    assert response.status_code == 503
    assert response.json()["code"] == HoldMessages.NOWHERE_TO_SEND
    assert scene["comment"].id in {
        c["id"] for c in await _thread(client, scene["member"], scene["task"].id)
    }


async def test_a_held_task_holds_its_comments_and_outlasts_the_trash(
    client, session, acting_user, scene, operations
):
    """Holding a task holds its comments and removes it from search. The
    community can't change or delete it; trashing its project leaves it in
    place, and purging the project is 409."""
    task = scene["task"]
    owner = await acting_user(
        guild_role=CommunityRole.admin,
        guild=scene["guild"],
        initiative=scene["initiative"],
    )
    indexed = text(
        "SELECT count(*) FROM search_entries WHERE entity_type = 'task'"
        " AND entity_id = :id"
    )
    await _system(session, scene["guild"].id)
    assert (await session.exec(indexed, params={"id": task.id})).scalar()
    await set_rls_context(session, Unattributed())

    assert (await _hold(client, scene["mod"], "task", task.id)).status_code == 201

    read = await client.get(
        scene["member"].g(f"/tasks/{task.id}"), headers=scene["member"].headers
    )
    assert read.status_code == 404
    await _system(session, scene["guild"].id)
    comment = (
        await session.exec(select(Comment).where(Comment.id == scene["comment"].id))
    ).one()
    assert comment.held_at is not None
    assert (await session.exec(indexed, params={"id": task.id})).scalar() == 0
    await set_rls_context(session, Unattributed())

    renamed = await client.patch(
        scene["mod"].g(f"/tasks/{task.id}"),
        json={"title": "x"},
        headers=scene["mod"].headers,
    )
    assert renamed.status_code == 404
    deleted = await client.delete(
        scene["mod"].g(f"/tasks/{task.id}"), headers=scene["mod"].headers
    )
    assert deleted.status_code == 404

    project_id = task.project_id
    trashed = await client.delete(
        owner.g(f"/projects/{project_id}"), headers=owner.headers
    )
    assert trashed.status_code in (200, 204), trashed.text
    await _system(session, scene["guild"].id)
    kept = (
        await session.exec(
            select(Task)
            .where(Task.id == task.id)
            .execution_options(include_deleted=True)
        )
    ).one()
    assert kept.deleted_at is None and kept.held_at is not None
    await set_rls_context(session, Unattributed())

    purged = await client.delete(
        owner.g(f"/trash/project/{project_id}/purge"), headers=owner.headers
    )
    assert purged.status_code == 409


# -- The platform -------------------------------------------------------------


async def _platform_hold(client, moderator, guild, target_type: str, target_id: int):
    response = await client.post(
        f"/api/v1/c/{guild.id}/holds",
        json={
            "target_type": target_type,
            "target_id": target_id,
            "reason": "legal_request",
        },
        headers=get_auth_headers(moderator),
    )
    assert response.status_code == 201, response.text
    holds = await client.get(
        f"/api/v1/c/{guild.id}/holds", headers=get_auth_headers(moderator)
    )
    return next(
        h
        for h in holds.json()["items"]
        if h["target_id"] == target_id and h["target_type"] == target_type
    )


async def _release(client, moderator, guild, hold_id: int, outcome: str):
    return await client.post(
        f"/api/v1/c/{guild.id}/holds/{hold_id}/release",
        json={"outcome": outcome},
        headers=get_auth_headers(moderator),
    )


async def test_a_platform_hold_releases_only_its_own_content(
    client, session, scene, operations
):
    """The platform holds a collection. Releasing one hold leaves content
    another hold covers held. A moderator demoted to member lists no holds
    and releases none."""
    guild = scene["guild"]
    file = await create_file(session, scene["initiative"], scene["mod"].user)
    collection = await create_collection(
        session, scene["initiative"], scene["mod"].user, files=[file]
    )
    await set_rls_context(session, Unattributed())
    moderator = await _moderator(session, guild)
    await _platform_hold(client, moderator, guild, "collection", collection.id)
    await _system(session, guild.id)
    held = (
        await session.exec(select(Collection).where(Collection.id == collection.id))
    ).one()
    assert held.held_at is not None
    await set_rls_context(session, Unattributed())

    comment_hold = await _platform_hold(
        client, moderator, guild, "comment", scene["comment"].id
    )
    await _platform_hold(client, moderator, guild, "task", scene["task"].id)

    # The comment is inside the held task: it can't be destroyed while that
    # hold stands, and restoring its own hold leaves it held by the other.
    refused = await _release(client, moderator, guild, comment_hold["id"], "purge")
    assert refused.status_code == 409
    assert refused.json()["code"] == HoldMessages.COVERED_BY_ANOTHER
    restored = await _release(client, moderator, guild, comment_hold["id"], "restore")
    assert restored.status_code == 200, restored.text

    await _system(session, guild.id)
    comment = (
        await session.exec(select(Comment).where(Comment.id == scene["comment"].id))
    ).one()
    task_hold = (
        await session.exec(select(ContentHold).where(ContentHold.target_type == "task"))
    ).one()
    assert comment.held_at is not None
    assert comment.hold_id == task_hold.id
    task_hold_id = task_hold.id

    await set_rls_context(session, Unattributed())
    moderator.role = "member"
    session.add(moderator)
    await session.commit()

    holds = await client.get(
        f"/api/v1/c/{guild.id}/holds", headers=get_auth_headers(moderator)
    )
    assert holds.status_code == 403
    # The grant itself no longer counts, so the community is out of reach.
    released = await _release(client, moderator, guild, task_hold_id, "purge")
    assert released.status_code == 403


async def test_the_platform_releases_a_hold(client, session, scene, operations):
    """For each release outcome on a comment the community held: the
    community's release is 404; the platform restores the comment, removes it
    to a moderator's tombstone, or purges it."""
    guild = scene["guild"]
    held = {"restore": scene["comment"]}
    for outcome in ("remove", "purge"):
        held[outcome] = await create_comment(
            session, scene["member"].user, task=scene["task"]
        )
    await set_rls_context(session, Unattributed())
    moderator = await _moderator(session, guild)

    for outcome, comment in held.items():
        placed = await _hold(client, scene["mod"], "comment", comment.id)
        assert placed.status_code == 201, (outcome, placed.text)
        listed = next(
            h
            for h in (
                await client.get(
                    f"/api/v1/c/{guild.id}/holds", headers=get_auth_headers(moderator)
                )
            ).json()["items"]
            if h["target_type"] == "comment" and h["target_id"] == comment.id
        )

        refused = await client.post(
            scene["mod"].g(f"/holds/{listed['id']}/release"),
            json={"outcome": outcome},
            headers=scene["mod"].headers,
        )
        assert refused.status_code == 404, outcome

        released = await _release(client, moderator, guild, listed["id"], outcome)
        assert released.status_code == 200, (outcome, released.text)
        assert released.json()["release_outcome"] == outcome

        thread = {
            c["id"]: c for c in await _thread(client, scene["member"], scene["task"].id)
        }
        if outcome == "purge":
            assert comment.id not in thread
        else:
            # Removed, it is a moderator's tombstone where it was.
            shown = thread[comment.id]
            assert (shown["removed"] is not None) is (outcome == "remove"), outcome
            if outcome == "remove":
                assert shown["removed"] == {"by": "moderator", "reason": "illegal"}
                assert shown["content"] == ""
        await _system(session, guild.id)
        row = (
            await session.exec(
                select(Comment)
                .where(Comment.id == comment.id)
                .execution_options(include_deleted=True)
            )
        ).first()
        if outcome == "purge":
            assert row is None
        else:
            assert row is not None and row.held_at is None and row.deleted_at is None
            assert (row.removed_at is not None) is (outcome == "remove"), outcome
        await set_rls_context(session, Unattributed())


async def test_a_platform_hold_is_worked_on_a_case_about_its_community(
    client, session, scene, operations
):
    """A platform hold names an existing case or opens its own, and after a
    release the target can be held again under that case. A hold names a case
    about this community or about none yet, which it then sets to this
    community; a case about another community is 400."""
    from app.core.intake import IntakeStream
    from app.services.platform.intake import CaseRefs, open_case
    from app.services.tenant.cases import _subject
    from app.testing import create_guild

    guild = scene["guild"]
    moderator = await _moderator(session, guild)
    holds_url = f"/api/v1/c/{guild.id}/holds"
    headers = get_auth_headers(moderator)
    body = {
        "target_type": "comment",
        "target_id": scene["comment"].id,
        "reason": "illegal_content",
        "legal_basis": "privacy",
        "note": "Ref 42/2026",
    }
    unknown = await client.post(
        holds_url, json={**body, "case_task_id": 999_999}, headers=headers
    )
    assert unknown.status_code == 404
    assert unknown.json()["code"] == HoldMessages.CASE_NOT_FOUND

    # Without one named, the hold opens its own.
    response = await client.post(holds_url, json=body, headers=headers)
    assert response.status_code == 201, response.text
    (listed,) = (await client.get(holds_url, headers=headers)).json()["items"]
    assert listed["placed_via"] == "platform"
    assert listed["case_task_id"] is not None
    assert listed["note"] == "Ref 42/2026"
    assert listed["legal_basis"] == "privacy"

    # Released, it can be held again under the case it was worked on.
    await client.post(
        f"{holds_url}/{listed['id']}/release",
        json={"outcome": "restore"},
        headers=headers,
    )
    again = await client.post(
        holds_url,
        json={**body, "case_task_id": listed["case_task_id"]},
        headers=headers,
    )
    assert again.status_code == 201, again.text

    other = await create_guild(session)
    elsewhere = await open_case(
        IntakeStream.moderation,
        title="About another community",
        refs=CaseRefs(subject_guild=other.id),
    )
    unnamed = await open_case(IntakeStream.moderation, title="About nowhere yet")
    assert elsewhere is not None and unnamed is not None
    on_the_task = {
        "target_type": "task",
        "target_id": scene["task"].id,
        "reason": "legal_request",
    }
    refused = await client.post(
        holds_url,
        json={**on_the_task, "case_task_id": elsewhere.task_id},
        headers=headers,
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["code"] == HoldMessages.CASE_OTHER_COMMUNITY
    held = await client.post(
        holds_url,
        json={**on_the_task, "case_task_id": unnamed.task_id},
        headers=headers,
    )
    assert held.status_code == 201, held.text
    await set_rls_context(session, SystemGuild(operations["guild"].id))
    assert (await _subject(session, unnamed.task_id))["subject_guild_id"] == guild.id
    await set_rls_context(session, Unattributed())


async def test_holding_a_case_in_the_operations_community_under_itself(
    client, session, operations
):
    """The case's own task, held for the platform and worked on that same
    case: the write that stamps it is made under the case's lock, not
    waiting on it."""
    import asyncio

    from app.core.intake import IntakeStream
    from app.services.platform.intake import open_case

    ops_guild = operations["guild"]
    case = await open_case(IntakeStream.moderation, title="Hold me")
    assert case is not None
    moderator = await _moderator(session, ops_guild)

    response = await asyncio.wait_for(
        client.post(
            f"/api/v1/c/{ops_guild.id}/holds",
            json={
                "target_type": "task",
                "target_id": case.task_id,
                "reason": "legal_request",
                "case_task_id": case.task_id,
            },
            headers=get_auth_headers(moderator),
        ),
        timeout=20,
    )
    assert response.status_code == 201, response.text
    await set_rls_context(session, SystemGuild(ops_guild.id))
    held = (await session.exec(select(Task).where(Task.id == case.task_id))).one()
    assert held.held_at is not None
    await set_rls_context(session, Unattributed())


async def test_a_tool_plugins_row_is_held_listed_and_released(
    client, session, scene, operations, acting_user, reading_as, monkeypatch
):
    """A row of a tool plug-in's tool is held as a built-in tool's row is:
    with the item inside it, it reads as absent to the community, the
    platform lists it by its name, and restoring it puts both back, with one
    system connection at a time."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlmodel.ext.asyncio.session import AsyncSession

    from app.db import cohorts
    from app.db import session as db_session

    guild = scene["guild"]
    seat = await acting_user(guild=guild, guild_role=CommunityRole.superadmin)
    await install_tool_plugin(client, session, seat)
    adding = await reading_as(scene["mod"].user.id, guild.id)
    group, counter = (await add_counter(adding, guild.id, scene["initiative"].id))[1:]
    await adding.commit()
    kind = f"counter_group.{COUNTERS_UID.lower()}"
    seen = text(
        f"SELECT (SELECT count(*) FROM p_{COUNTERS_UID.lower()}_counter_group"
        f" WHERE id = :g) + (SELECT count(*) FROM p_{COUNTERS_UID.lower()}_counter"
        " WHERE id = :c)"
    )

    async def rows_read() -> int:
        reader = await reading_as(scene["admin"].user.id, guild.id)
        return (await reader.exec(seen, params={"g": group, "c": counter})).one()[0]

    assert await rows_read() == 2
    assert (await _hold(client, scene["mod"], kind, group)).status_code == 201
    assert await rows_read() == 0

    moderator = await _moderator(session, guild)
    holds = await client.get(
        f"/api/v1/c/{guild.id}/holds", headers=get_auth_headers(moderator)
    )
    (listed,) = holds.json()["items"]
    assert (listed["target_type"], listed["target_id"], listed["label"]) == (
        kind,
        group,
        "Scores",
    )
    one = create_async_engine(
        db_session.system_engine.url, pool_size=1, max_overflow=0, pool_timeout=3
    )
    maker = async_sessionmaker(
        bind=one, autoflush=False, expire_on_commit=False, class_=AsyncSession
    )
    with monkeypatch.context() as patched:
        patched.setattr(db_session, "system_engine", one)
        patched.setattr(cohorts, "system_sessionmaker", lambda _guild_id: maker)
        try:
            released = await _release(client, moderator, guild, listed["id"], "restore")
        finally:
            await one.dispose()
    assert released.status_code == 200, released.text
    assert await rows_read() == 2
