"""A body's history: each save reads back as it was saved."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlmodel import col, select, update

from app.core.file_types import FileType
from app.core.search import SearchEntityType
from app.db import cohorts, post_commit
from app.models.platform.guild import CommunityRole
from app.models.tenant.revision import Revision
from app.services.tenant import revisions as revisions_service
from app.services.tenant.body_states import LEXICAL
from app.services.tenant.collaboration import (
    collaboration_manager,
    record_save,
    written_into,
)
from app.services.tenant.expiry import Expiring
from app.services.tenant.files_spreadsheet import normalize_spreadsheet_content
from app.testing import (
    create_file,
    lexical_body,
    route_as,
    route_session_to_guild,
    route_system,
)

FILE = SearchEntityType.file.value


def _words(content: dict[str, Any]) -> str:
    return " ".join(
        node["text"]
        for block in content["root"]["children"]
        for node in block["children"]
    )


def _workbook(cells: dict[str, Any]) -> dict[str, Any]:
    return normalize_spreadsheet_content(
        {
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [{"id": "s1", "name": "Budget", "cells": cells}],
        }
    )


async def _edits(client, actor, file_id: int) -> list[dict[str, Any]]:
    """The file's body revisions, newest first, as its history lists them."""
    listed = await client.get(
        actor.g(f"/history/file/{file_id}"), headers=actor.headers
    )
    assert listed.status_code == 200, listed.text
    return [r for r in listed.json()["items"] if r["action"] == "edited"]


async def _body(client, actor, file_id: int, revision_id: int) -> dict[str, Any]:
    read = await client.get(
        actor.g(f"/history/file/{file_id}/{revision_id}/body"), headers=actor.headers
    )
    assert read.status_code == 200, read.text
    return read.json()["content"]


async def _whole(session, guild_id: int, file_id: int) -> list[bool]:
    """Which of the file's body revisions are whole states, oldest first."""
    await route_session_to_guild(session, guild_id)
    return list(
        (
            await session.exec(
                select(Revision.whole)
                .where(
                    col(Revision.item_id) == file_id,
                    col(Revision.body).is_not(None),
                )
                .order_by(col(Revision.id))
            )
        ).all()
    )


async def _write(client, actor, file_id: int, content: dict[str, Any]) -> None:
    written = await client.patch(
        actor.g(f"/files/{file_id}"), headers=actor.headers, json={"content": content}
    )
    assert written.status_code == 200, written.text
    await post_commit.settle_all()


async def test_each_save_of_a_room_reads_back_as_it_was_saved(
    client, session, acting_user, role_session
):
    """A room's saves are revisions of their own, naming who wrote in them, and
    an edit the API hands the room is one of its writers' too."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    doc = await create_file(
        session, owner.initiative, owner.user, content=lexical_body("first")
    )
    routed = await role_session("app_user")
    await route_as(routed, user_id=owner.user.id, guild_id=owner.guild.id)
    room = await collaboration_manager.get_or_create_room(
        owner.guild.id, FILE, doc.id, routed
    )
    room.hold()  # somebody is in it
    try:
        assert room.body is not None
        typed = await room.body.apply(room.get_state(), lexical_body("typed"))
        room.apply_update(typed, user_id=owner.user.id)
        await collaboration_manager.save(room)

        url = owner.g(f"/files/{doc.id}")
        version = (await client.get(url, headers=owner.headers)).json()[
            "content_version"
        ]
        sent = await client.patch(
            url,
            headers=owner.headers,
            json={"content": lexical_body("sent"), "content_version": version},
        )
        assert sent.status_code == 200, sent.text
        await collaboration_manager.save(room)
    finally:
        room.release()
        await collaboration_manager.leave(owner.guild.id, FILE, doc.id)

    edits = await _edits(client, owner, doc.id)
    assert [r["editors"] for r in edits] == [[owner.user.id], [owner.user.id]]
    assert [_words(await _body(client, owner, doc.id, r["id"])) for r in edits] == [
        "sent",
        "typed",
    ]
    assert await _whole(session, owner.guild.id, doc.id) == [True, False]


async def test_a_write_outside_any_room_is_kept_as_its_writers(
    client, session, acting_user
):
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    doc = await create_file(
        session, owner.initiative, owner.user, content=lexical_body("first")
    )
    for words in ("second", "third"):
        await _write(client, owner, doc.id, lexical_body(words))

    edits = await _edits(client, owner, doc.id)
    assert [r["editors"] for r in edits] == [[owner.user.id], [owner.user.id]]
    assert [_words(await _body(client, owner, doc.id, r["id"])) for r in edits] == [
        "third",
        "second",
    ]
    # Only a body revision reads back as a body.
    other = await client.get(
        owner.g(f"/history/file/{doc.id}/{edits[0]['id'] + 1000}/body"),
        headers=owner.headers,
    )
    assert other.status_code == 404


async def test_the_oldest_revision_kept_past_the_window_reads_alone(
    client, session, acting_user
):
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    doc = await create_file(
        session, owner.initiative, owner.user, content=lexical_body("first")
    )
    for words in ("second", "third", "fourth"):
        await _write(client, owner, doc.id, lexical_body(words))
    edits = await _edits(client, owner, doc.id)
    now = datetime.now(UTC)
    await route_session_to_guild(session, owner.guild.id)
    await session.exec(
        update(Revision)
        .where(col(Revision.id).in_([r["id"] for r in edits[1:]]))
        .values(occurred_at=now - timedelta(days=40))
    )
    await session.commit()

    async with cohorts.system_session(owner.guild.id) as routed:
        await route_system(routed, guild_id=owner.guild.id)
        await revisions_service.expire(
            routed, Expiring(now=now, tab_limits={}, history_days=30)
        )
        await routed.commit()

    (kept,) = await _edits(client, owner, doc.id)
    assert _words(await _body(client, owner, doc.id, kept["id"])) == "fourth"
    assert await _whole(session, owner.guild.id, doc.id) == [True]


async def test_a_cells_history_lists_each_change_to_it(client, session, acting_user):
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    sheet = await create_file(
        session,
        owner.initiative,
        owner.user,
        file_type=FileType.sheet,
        content=_workbook({}),
    )
    for cells in ({"0:0": "Rent"}, {"0:0": "Rent", "0:1": 1200}, {"0:0": "Lease"}):
        await _write(client, owner, sheet.id, _workbook(deepcopy(cells)))

    listed = await client.get(
        owner.g(f"/history/file/{sheet.id}/cell"),
        params={"sheet": "s1", "cell": "0:0"},
        headers=owner.headers,
    )
    assert listed.status_code == 200, listed.text
    assert [(c["value"], c["editors"]) for c in listed.json()] == [
        ("Lease", [owner.user.id]),
        ("Rent", [owner.user.id]),
    ]


async def test_a_write_keeps_what_it_stored_whatever_came_after(
    client, session, acting_user
):
    """A write outside any room keeps the state it stored, even where a later
    write stored over it before its history recorded; one whose state the
    history already holds keeps nothing."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    doc = await create_file(
        session, owner.initiative, owner.user, content=lexical_body("first")
    )
    one = await LEXICAL.bootstrap(lexical_body("one"))
    two = await written_into(LEXICAL, one, lexical_body("two"))
    assert two is not None
    for state in (one, two, one):
        await record_save(
            owner.guild.id,
            FILE,
            doc.id,
            state,
            editors=[owner.user.id],
            install_id=None,
        )

    edits = await _edits(client, owner, doc.id)
    assert [_words(await _body(client, owner, doc.id, r["id"])) for r in edits] == [
        "two",
        "one",
    ]
