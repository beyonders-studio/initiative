"""The revisions that reshape the views each person keeps of a community's lists.

Migration 20261031_0576 moves them into that community. Run on a guild the test builds, in one transaction rolled back at the end:
views kept where they live now, the revision stepped down so they are in
``public.user_view_preferences`` under ``view:<community id>:…`` as an older
release kept them, and up again. Each comes back as it was, the account's own
views stay in ``public``, and a view of a community that is gone leaves it.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import ModuleType
from typing import Any

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from app.models.tenant.view_preference import ViewPreference
from app.testing import create_guild, create_user, route_session_to_guild
from app.testing.later_revisions import load_revision


async def _rows(session, sql: str, **params: Any) -> list[tuple]:
    result = await (await session.connection()).execute(text(sql), params)
    return [tuple(row) for row in result.all()]


def _step(migration: ModuleType, forward: bool):
    def apply(sync_session) -> None:
        with Operations.context(MigrationContext.configure(sync_session.connection())):
            (migration.upgrade if forward else migration.downgrade)()

    return apply


async def test_the_views_move_into_the_community_unchanged(session) -> None:
    owner = await create_user(session)
    member = await create_user(session)
    guild = await create_guild(session, creator=owner)
    at = datetime(2026, 10, 1, tzinfo=UTC)
    await route_session_to_guild(session, guild.id)
    for person, key, value in (
        (owner.id, "view:project:12", {"layout": "table", "parts": {"table": {}}}),
        (owner.id, "view:members", {"parts": {"list": {"columns": {"email": False}}}}),
        (member.id, "view:project:12", {"layout": "board"}),
    ):
        session.add(
            ViewPreference(user_id=person, scope_key=key, value=value, updated_at=at)
        )
    await session.commit()

    held = (
        "SELECT user_id, scope_key, value::text, updated_at"
        f' FROM "guild_{guild.id}".view_preferences ORDER BY 1, 2'
    )
    in_public = (
        "SELECT user_id, scope_key FROM public.user_view_preferences ORDER BY 1, 2"
    )
    migration = load_revision("20261031_0576_a_persons_views_of_a_community_are_its")

    try:
        views = await _rows(session, held)
        assert len(views) == 3

        await session.run_sync(_step(migration, False))
        assert await _rows(session, in_public) == [
            (owner.id, f"view:{guild.id}:members"),
            (owner.id, f"view:{guild.id}:project:12"),
            (member.id, f"view:{guild.id}:project:12"),
        ]
        assert await _rows(
            session, f"SELECT to_regclass('guild_{guild.id}.view_preferences')"
        ) == [(None,)]

        # The account's own views, and a view of a community since deleted.
        await (await session.connection()).execute(
            text(
                "INSERT INTO public.user_view_preferences"
                " (user_id, scope_key, value, updated_at) VALUES"
                " (:u, 'view:me:tasks', '{}', now()),"
                " (:u, 'project:42:tasks', '{}', now()),"
                " (:u, :gone, '{}', now())"
            ),
            {"u": owner.id, "gone": f"view:{guild.id + 1000}:project:3"},
        )

        await session.run_sync(_step(migration, True))
        assert await _rows(session, held) == views
        assert await _rows(session, in_public) == [
            (owner.id, "project:42:tasks"),
            (owner.id, "view:me:tasks"),
        ]
    finally:
        await session.rollback()


async def test_a_views_property_conditions_become_a_list(session) -> None:
    """Migration 20261215_0665: the text a tool's list kept them in becomes the
    list every other filter keeps, text that holds no list is dropped, and the
    rest of each view stays as it was."""
    owner = await create_user(session)
    guild = await create_guild(session, creator=owner)
    due = [{"property_id": 7, "op": "lt", "value": "2026-11-29"}]

    def view(**filters: Any) -> dict[str, Any]:
        part = {"filters": filters, "sorting": [{"id": "name", "desc": False}]}
        return {"layout": "table", "parts": {"table": part, "grid": {"columns": {}}}}

    cases = {
        "text": (
            view(tag_ids=[3], property_filters=json.dumps(due)),
            view(tag_ids=[3], properties=due),
        ),
        "unreadable": (view(property_filters="not json"), view()),
        "list": (view(properties=due), view(properties=due)),
        "bare": ({"layout": "board"}, {"layout": "board"}),
    }
    await route_session_to_guild(session, guild.id)
    for key, (kept, _) in cases.items():
        session.add(ViewPreference(user_id=owner.id, scope_key=key, value=kept))
    await session.commit()

    migration = load_revision("20261215_0665_saved_views_list_their_properties")
    await session.run_sync(_step(migration, True))
    held = await _rows(
        session, f'SELECT scope_key, value FROM "guild_{guild.id}".view_preferences'
    )
    await session.commit()
    assert dict(held) == {key: left for key, (_, left) in cases.items()}


async def test_a_tools_tags_show_beside_its_layout(session) -> None:
    """Migration 20261223_0671: a tool's list kept as ``tags`` becomes cards
    with the tag tree shown, its other layouts keep the tree hidden, and any
    other list is left. Stepped down, each comes back as it was."""
    owner = await create_user(session)
    guild = await create_guild(session, creator=owner)
    parts = {"list": {"sorting": [{"id": "name", "desc": False}]}}
    cases = {
        "view:initiative:4:files": (
            {"layout": "tags", "parts": parts},
            {"layout": "grid", "tags": True, "parts": parts},
        ),
        "view:community:contacts": (
            {"layout": "list"},
            {"layout": "list", "tags": False},
        ),
        "view:initiative:4:projects": ({"parts": parts}, {"parts": parts}),
        "view:collection:9": ({"layout": "grid"}, {"layout": "grid"}),
    }
    await route_session_to_guild(session, guild.id)
    for key, (kept, _) in cases.items():
        session.add(ViewPreference(user_id=owner.id, scope_key=key, value=kept))
    await session.commit()

    migration = load_revision("20261223_0671_a_tools_tags_show_beside_its_layout")
    held = f'SELECT scope_key, value FROM "guild_{guild.id}".view_preferences'
    await session.run_sync(_step(migration, True))
    assert dict(await _rows(session, held)) == {k: up for k, (_, up) in cases.items()}
    await session.run_sync(_step(migration, False))
    assert dict(await _rows(session, held)) == {k: was for k, (was, _) in cases.items()}
    await session.commit()
