"""Migration 20261226_0678 makes each initiative's own field a tag under a new
id; what named the field by its id names the tag (``_moved``, ``_embeds``). Its
downgrade makes them fields again."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from app.models.tenant.property import PropertyType
from app.testing import (
    create_calendar,
    create_calendar_event,
    create_guild,
    create_initiative,
    create_project,
    create_property_definition,
    create_property_value,
    create_tag,
    create_task,
    create_user,
)
from app.testing.factories import assign_tag
from app.testing.later_revisions import load_revision, step_newest

_REVISION = load_revision("20261226_0678_tags_take_the_initiatives_fields")


def _later(forward: bool):
    """The revisions after this one, which rename its tables, off or back on."""
    return lambda: step_newest(forward=forward, after=_REVISION.revision)


#: Field 5 became tag 105; field 6 is a project's, and stays.
_MOVED = {5: 105}


def test_a_layout_and_a_view_name_the_tag_where_they_named_the_field():
    layout = {
        "columns": ["title", "property:5", "property:6", "property:55"],
        "grouping": {"field": "property:5 group", "hidden": ["x"]},
        "main": [{"type": "field", "props": {"field": "property:5"}}],
        "presets": [
            {
                "slug": "due",
                "filters": {
                    "properties": [
                        {"property_id": 5, "op": "eq", "value": "a"},
                        {"property_id": 6, "op": "eq", "value": "b"},
                    ],
                },
            }
        ],
    }
    up = _REVISION._moved(layout, _MOVED)
    assert up == {
        "columns": ["title", "tag:105", "property:6", "property:55"],
        "grouping": {"field": "tag:105 group", "hidden": ["x"]},
        "main": [{"type": "field", "props": {"field": "tag:105"}}],
        "presets": [
            {
                "slug": "due",
                "filters": {
                    "properties": [
                        {"tag_id": 105, "op": "eq", "value": "a"},
                        {"property_id": 6, "op": "eq", "value": "b"},
                    ],
                },
            }
        ],
    }
    # A sort keyed by the field, as a view keeps one.
    assert _REVISION._moved({"property:5": "asc"}, _MOVED) == {"tag:105": "asc"}
    # Down, the tag is the field again, and a condition on a community tag's
    # value goes, as the old filters hold none.
    up["presets"][0]["filters"]["properties"].append(
        {"tag_id": 3, "op": "eq", "value": "c"}
    )
    assert _REVISION._moved(up, {105: 5}, _REVISION._DOWN) == layout


def test_a_plugins_definition_asks_for_no_properties_scope():
    definition = {
        "service": {"scopes": ["projects:read", "properties:read", "tags:write"]},
        "access_hint": {"scopes": ["properties:write"]},
        "name": "properties:read",
    }
    assert _REVISION._without_scopes(definition) == {
        "service": {"scopes": ["projects:read", "tags:write"]},
        "access_hint": {"scopes": []},
        "name": "properties:read",
    }


def test_a_dashboard_reads_the_renamed_dataset_and_keeps_its_words():
    widget = {
        "title": "metadata_values",
        "binding": {
            "source": "query",
            "sql": "SELECT count(*) FROM metadata_values"
            " WHERE value_text = 'metadata_values'",
            "spec": {"dataset": "metadata_values", "columns": [{"field": "id"}]},
        },
    }
    read = load_revision("20261226_0679_properties_are_named_properties")._read_as(
        {"widgets": [widget]}, "metadata_values", "property_values"
    )
    assert read["widgets"] == [
        {
            "title": "metadata_values",
            "binding": {
                "source": "query",
                "sql": "SELECT count(*) FROM property_values"
                " WHERE value_text = 'metadata_values'",
                "spec": {"dataset": "property_values", "columns": [{"field": "id"}]},
            },
        }
    ]


def test_only_a_documents_embedded_task_lists_change():
    body = {
        "root": {
            "children": [
                {"type": "text", "text": "property:5"},
                {
                    "type": "reference-embed",
                    "query": {
                        "filters": {
                            "properties": [{"property_id": 5, "op": "eq", "value": 1}]
                        }
                    },
                },
            ]
        }
    }
    assert _REVISION._embeds(body, _MOVED) == {
        "root": {
            "children": [
                {"type": "text", "text": "property:5"},
                {
                    "type": "reference-embed",
                    "query": {
                        "filters": {
                            "properties": [{"tag_id": 105, "op": "eq", "value": 1}]
                        }
                    },
                },
            ]
        }
    }


def _in(schema: str, step):
    def apply(sync_session) -> None:
        bind = sync_session.connection()
        bind.execute(
            text("SELECT set_config('search_path', :sp, true)"),
            {"sp": f"{schema}, public"},
        )
        with Operations.context(MigrationContext.configure(bind)):
            step()

    return apply


async def test_down_tags_are_fields_and_links_again_and_up_tags_once_more(session):
    """Down, an initiative's live tags are its fields again with their values,
    one holding no value a checkbox; a community tag on a thing is a link, its
    value gone; a project's property names its project; a calendar's property
    and a trashed tag of the initiative go; an occurrence's own tags are its own
    fields too. Up again, they are tags."""
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    schema = f"guild_{guild.id}"
    initiative = await create_initiative(session, guild, user)
    project = await create_project(session, initiative, user)
    task = await create_task(session, project)
    calendar = await create_calendar(session, initiative, user)
    sprint = await create_property_definition(
        session, initiative, project=project, name="Sprint"
    )
    await create_property_definition(
        session, initiative, tool=("calendar", calendar.id), name="Room"
    )
    await create_property_value(session, task, sprint, value_text="3")
    occurrence = await create_calendar_event(
        session, calendar, user, overridden_fields=["tags", "title"]
    )
    urgent = await create_tag(session, guild, name="Urgent")
    budget = await create_tag(session, guild, name="Budget", type=PropertyType.number)
    stage = await create_tag(
        session, guild, name="Stage", initiative=initiative, type=PropertyType.text
    )
    flagged = await create_tag(session, guild, name="Flagged", initiative=initiative)
    old = await create_tag(
        session, guild, name="Old", initiative=initiative, deleted_at=datetime.now(UTC)
    )
    await assign_tag(session, task, urgent)
    await assign_tag(session, task, budget, value_number=5)
    await assign_tag(session, task, stage, value_text="draft")
    await assign_tag(session, task, flagged)
    await assign_tag(session, task, old, commit=True)

    async def rows(sql: str) -> list[tuple]:
        result = await (await session.connection()).execute(text(sql))
        return sorted(tuple(row) for row in result.all())

    await session.run_sync(_in(schema, _later(False)))
    await session.run_sync(_in(schema, _REVISION._downgrade))
    await session.commit()

    assert await rows(
        "SELECT name, type::text, initiative_id, project_id"
        f" FROM {schema}.metadata_definitions"
    ) == [
        ("Flagged", "checkbox", initiative.id, None),
        ("Sprint", "text", initiative.id, project.id),
        ("Stage", "text", initiative.id, None),
    ]
    assert await rows(
        "SELECT md.name, mv.value_text, mv.value_boolean"
        f" FROM {schema}.metadata_values mv"
        f" JOIN {schema}.metadata_definitions md ON md.id = mv.property_id"
        f" WHERE mv.entity_type = 'task' AND mv.entity_id = {task.id}"
    ) == [("Flagged", None, True), ("Sprint", "3", None), ("Stage", "draft", None)]
    assert await rows(
        f"SELECT t.name FROM {schema}.relationships r"
        f" JOIN {schema}.tags t ON t.id = r.target_id"
        " WHERE r.relationship_type = 'tagged_with' AND r.source_type = 'task'"
        f" AND r.source_id = {task.id}"
    ) == [("Budget",), ("Urgent",)]
    assert await rows(f"SELECT name FROM {schema}.tags") == [("Budget",), ("Urgent",)]
    overridden = (
        f"SELECT overridden_fields FROM {schema}.calendar_events"
        f" WHERE id = {occurrence.id}"
    )
    assert await rows(overridden) == [(["properties", "tags", "title"],)]
    # A view sorted by the field, which the way up rewrites in place.
    [(stage_field,)] = await rows(
        f"SELECT id FROM {schema}.metadata_definitions WHERE name = 'Stage'"
    )
    await (await session.connection()).execute(
        text(
            f"INSERT INTO {schema}.view_preferences (user_id, scope_key, value, updated_at)"
            " VALUES (:user, 'tasks', CAST(:value AS jsonb), now())"
        ),
        {"user": user.id, "value": json.dumps({"sort": f"property:{stage_field}"})},
    )
    await session.commit()

    await session.run_sync(_in(schema, _REVISION._upgrade))
    await session.run_sync(_in(schema, _later(True)))
    await session.commit()

    assert await rows(f"SELECT name, initiative_id, type::text FROM {schema}.tags") == [
        ("Budget", None, None),
        ("Flagged", initiative.id, "checkbox"),
        ("Stage", initiative.id, "text"),
        ("Urgent", None, None),
    ]
    assert await rows(
        f"SELECT t.name FROM {schema}.tag_values tv"
        f" JOIN {schema}.tags t ON t.id = tv.tag_id"
        f" WHERE tv.entity_type = 'task' AND tv.entity_id = {task.id}"
    ) == [("Budget",), ("Flagged",), ("Stage",), ("Urgent",)]
    assert await rows(f"SELECT name, owner, owner_id FROM {schema}.properties") == [
        ("Sprint", "project", project.id)
    ]
    assert await rows(overridden) == [(["tags", "title"],)]
    [(stage_tag,)] = await rows(f"SELECT id FROM {schema}.tags WHERE name = 'Stage'")
    assert await rows(f"SELECT value FROM {schema}.view_preferences") == [
        ({"sort": f"tag:{stage_tag}"},)
    ]
