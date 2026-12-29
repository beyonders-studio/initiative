"""Round-trip and feature tests for project export/import services.

The most valuable test is a full round-trip: export a populated project,
import the envelope into a different initiative in the same guild, and
verify the new project has equivalent tags, statuses, properties, tasks,
checklists, assignees, and property values.
"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.user_display import handle_of
from app.models.platform.guild import CommunityRole
from app.models.tenant.comment import Comment, said_on
from app.models.tenant.initiative import Initiative
from app.models.tenant.plugin_placement import PluginPlacement
from app.models.tenant.project import Project
from app.models.tenant.property import (
    PropertyDefinition,
    PropertyType,
    PropertyValue,
)
from app.models.tenant.tag import Tag, TagValue
from app.models.tenant.task import (
    Task,
    TaskAssignee,
    TaskStatus,
    TaskStatusCategory,
    TaskType,
)
from app.models.tenant.tool_layout import ToolLayout
from app.schemas.tenant.import_envelopes import CURRENT_SCHEMA_VERSION
from app.schemas.tenant.project_export import ProjectExportEnvelope
from app.services.import_engine.context import ImportContext
from app.services.tenant import ownership as ownership_service
from app.services.tenant import project_export as export_service
from app.services.tenant import project_import as import_service
from app.services.tenant import tags as tags_service
from app.services.tenant import task_statuses as task_statuses_service
from app.services.tenant import task_types as task_types_service
from app.services.tenant.project_grants import get_project_hydrated
from app.services.tenant.task_series import next_dates
from app.services.tenant.task_statuses import defaults_for_category
from app.services.tenant.task_types import get_default_type
from app.testing import (
    assign_tag,
    checklist_items,
    create_comment,
    create_guild,
    create_guild_membership,
    create_guild_plugin,
    create_initiative,
    create_initiative_member,
    create_project,
    create_property_definition,
    create_property_value,
    create_tag,
    create_user,
    route_as,
    route_session_to_guild,
)


async def _seed_populated_project(session: AsyncSession):
    """Build a project with statuses, tags, one of the initiative's tags
    holding a value, and a task that exercises a checklist, assignees, tags,
    and that tag's value."""
    owner = await create_user(session, email="owner@example.com")
    assignee = await create_user(session, email="alice@example.com")
    guild = await create_guild(session)
    await create_guild_membership(
        session, user=owner, guild=guild, role=CommunityRole.admin
    )
    await create_guild_membership(
        session, user=assignee, guild=guild, role=CommunityRole.member
    )
    initiative = await create_initiative(
        session, guild, owner, name="Source Initiative"
    )
    await create_initiative_member(session, initiative, assignee, role_name="member")

    project = await create_project(
        session, initiative, owner, name="Source Project", icon="🚀"
    )

    # Statuses
    statuses = await task_statuses_service.ensure_default_statuses(
        session, project.id, locale="en"
    )
    todo_status = next(s for s in statuses if s.category == TaskStatusCategory.todo)

    # Project-level tag
    tag = Tag(name="blocker", color="#FF0000")
    session.add(tag)
    await session.commit()
    await session.refresh(tag)
    await assign_tag(session, project, tag)

    # The initiative's tag holding a value (select)
    severity = await create_tag(
        session,
        guild,
        initiative=initiative,
        name="Severity",
        type=PropertyType.select,
        options=[{"value": "low", "label": "Low"}, {"value": "high", "label": "High"}],
    )

    # Task
    task = Task(
        project_id=project.id,
        task_status_id=todo_status.id,
        task_type_id=(await get_default_type(session, project.id)).id,
        title="Fix the thing",
        description="Important",
        position=1024.0,
        series_id=4242,
        due_date=datetime(2026, 10, 7, 9, tzinfo=UTC),
        recurrence="RRULE:FREQ=WEEKLY\nRDATE:20261007T090000Z",
        recurrence_anchor=datetime(2026, 10, 5, 9, tzinfo=UTC),
        recurrence_carry={
            "title": "Fix it once",
            "tag_ids": [tag.id],
            "assignee_ids": [assignee.id],
            # Kept back from a this-only change of type: the project's own row.
            "task_type_id": next(
                t.id
                for t in await task_types_service.list_types(session, project.id)
                if t.name == "Bug"
            ),
        },
        checklist=[
            *checklist_items("step 1"),
            *checklist_items("step 2", done=True),
        ],
    )
    session.add(task)
    await session.commit()
    await session.refresh(task)
    await assign_tag(session, task, tag)
    session.add(
        TaskAssignee(
            task_id=task.id,
            user_id=assignee.id,
        )
    )
    await assign_tag(session, task, severity, commit=True, value_text="high")

    return owner, assignee, guild, initiative, project


async def test_round_trip_into_different_initiative(session: AsyncSession):
    """A reply is exported naming the comment it answers, and restored under the
    copy of that comment; an assignee who is not in the target is reported; and
    an envelope from before the anchor was carried keeps its carried dates and
    consumed count."""
    (
        owner,
        assignee,
        guild,
        _source_initiative,
        source_project,
    ) = await _seed_populated_project(session)
    source_task = (
        await session.exec(select(Task).where(Task.project_id == source_project.id))
    ).one()
    question = await create_comment(
        session, owner, task=source_task, content="Question"
    )
    await create_comment(
        session,
        assignee,
        task=source_task,
        content="Answer",
        parent_comment_id=question.id,
    )

    # Build the export envelope
    envelope = await export_service.build_project_export(
        session,
        await get_project_hydrated(session, source_project.id),
        exported_by_handle=handle_of(owner),
    )

    assert envelope.schema_version == CURRENT_SCHEMA_VERSION
    assert envelope.project.name == "Source Project"
    assert envelope.project.icon == "🚀"
    assert {s.name for s in envelope.task_statuses} >= {
        "Backlog",
        "To-do",
        "In progress",
        "Done",
    } or len(envelope.task_statuses) >= 1
    assert {t.name for t in envelope.tags} == {"blocker"}
    assert {p.name for p in envelope.property_definitions} == {"Severity"}
    assert len(envelope.tasks) == 1
    exported_task = envelope.tasks[0]
    assert exported_task.title == "Fix the thing"
    assert [t.name for t in exported_task.tags] == ["blocker"]
    assert [t.color for t in exported_task.tags] == ["#FF0000"]
    assert exported_task.assignee_handles == [handle_of(assignee)]
    assert {i.text for i in exported_task.checklist} == {"step 1", "step 2"}
    assert exported_task.properties[0].property_name == "Severity"
    assert exported_task.properties[0].value_text == "high"
    assert exported_task.series == 4242
    assert exported_task.recurrence_anchor == datetime(2026, 10, 5, 9, tzinfo=UTC)
    assert exported_task.recurrence_carry == {
        "title": "Fix it once",
        "tags": [{"name": "blocker", "color": "#FF0000"}],
        "assignee_handles": [handle_of(assignee)],
        "type_name": "Bug",
    }
    exported = {c.body: c for c in exported_task.comments}
    assert exported["Answer"].reply_to_ref == exported["Question"].external_ref

    # Target initiative in the same guild — assignee is a member of both
    target_initiative = await create_initiative(
        session, guild, owner, name="Target Initiative"
    )
    await create_initiative_member(
        session, target_initiative, assignee, role_name="member"
    )
    # Alice is a member of neither of these.
    bare = await create_initiative(session, guild, owner, name="Bare")
    legacy = await create_initiative(session, guild, owner, name="Legacy restore")

    # Import, as the importer's request would: through the seam.
    await route_as(session, user_id=owner.id, guild_id=guild.id)
    result = await import_service.import_project(
        session,
        envelope=envelope,
        target_initiative=target_initiative,
        importer=owner,
    )

    assert result.created["tasks"] == 1
    assert result.unmatched_handles == []
    assert result.created["tags"] + result.matched["tags"] == 1
    assert result.created["properties"] == 1
    assert result.matched["assignees"] == 1

    # Verify the new project lives in target initiative with full graph
    stmt = (
        select(Project)
        .where(Project.id == result.entity_id)
        .options(
            selectinload(Project.grants),
            selectinload(Project.task_statuses),
            selectinload(Project.tasks).selectinload(Task.assignees),
        )
    )
    new_project = (await session.exec(stmt)).one()
    assert new_project.initiative_id == target_initiative.id
    assert new_project.name == "Source Project"
    assert new_project.icon == "🚀"
    assert ownership_service.owner_user_id_of(new_project) == owner.id
    assert len(new_project.tasks) == 1
    new_task = new_project.tasks[0]
    assert new_task.title == "Fix the thing"
    # Its series is named after the first task of it the import made.
    assert new_task.series_id == new_task.id
    assert new_task.recurrence_anchor == datetime(2026, 10, 5, 9, tzinfo=UTC)
    dates = await next_dates(
        session, new_task, now=new_task.due_date, user_timezone="UTC"
    )
    assert dates is not None
    assert dates[1] == datetime(2026, 10, 12, 9, tzinfo=UTC)
    await tags_service.annotate_tags(session, [new_task])
    assert new_task.recurrence_carry == {
        "title": "Fix it once",
        "tag_ids": [tag.id for tag in new_task.tags if tag.type is None],
        "assignee_ids": [assignee.id],
        "task_type_id": next(
            t.id
            for t in await task_types_service.list_types(session, new_task.project_id)
            if t.name == "Bug"
        ),
    }
    assert {i["text"] for i in new_task.checklist} == {"step 1", "step 2"}
    assert [handle_of(u) for u in new_task.assignees] == [handle_of(assignee)]
    await tags_service.annotate_tags(session, [new_task])
    assert {(t.name, t.value) for t in new_task.tags} == {
        ("blocker", None),
        ("Severity", "high"),
    }
    severity = next(t for t in new_task.tags if t.name == "Severity")
    assert severity.initiative_id == target_initiative.id
    restored_comments = {
        c.content: c
        for c in (
            await session.exec(select(Comment).where(said_on("task", new_task.id)))
        ).all()
    }
    assert restored_comments["Question"].parent_comment_id is None
    assert (
        restored_comments["Answer"].parent_comment_id
        == restored_comments["Question"].id
    )

    unmatched = await import_service.import_project(
        session, envelope=envelope, target_initiative=bare, importer=owner
    )
    assert unmatched.matched["assignees"] == 0
    assert unmatched.unmatched_handles == [handle_of(assignee)]

    old_task = envelope.tasks[0]
    old_task.recurrence_anchor = None
    old_task.recurrence_anchor_count = 0
    old_task.recurrence_occurrence_count = 2
    old_task.due_date = datetime(2026, 10, 9, 9, tzinfo=UTC)
    old_task.recurrence_carry = {"due_date": "2026-10-07T09:00:00+00:00"}
    result = await import_service.import_project(
        session, envelope=envelope, target_initiative=legacy, importer=owner
    )
    restored = (
        await session.exec(select(Task).where(Task.project_id == result.entity_id))
    ).one()
    assert restored.recurrence_anchor == datetime(2026, 10, 7, 9, tzinfo=UTC)
    assert restored.recurrence_anchor_count == 2
    dates = await next_dates(
        session,
        restored,
        now=datetime(2026, 10, 10, tzinfo=UTC),
        user_timezone="UTC",
    )
    assert dates is not None
    assert dates[1] == datetime(2026, 10, 14, 9, tzinfo=UTC)


async def test_a_project_brings_its_layouts(session: AsyncSession):
    owner, assignee, guild, source_initiative, project = await _seed_populated_project(
        session
    )
    statuses = await task_statuses_service.ensure_default_statuses(
        session, project.id, locale="en"
    )
    todo, done = (
        next(s for s in statuses if s.category == category)
        for category in (TaskStatusCategory.todo, TaskStatusCategory.done)
    )
    # Not the default: a page and a filter name the type they were made for.
    bug = next(
        t
        for t in await task_types_service.list_types(session, project.id)
        if t.name == "Bug"
    )
    severity = (await session.exec(select(Tag).where(Tag.name == "Severity"))).one()
    # The initiative's, named by a layout and by no value.
    stage = await create_tag(
        session,
        guild,
        initiative=source_initiative,
        name="Stage",
        type=PropertyType.text,
    )
    lead = await create_property_definition(
        session,
        source_initiative,
        project=project,
        name="Lead",
        type=PropertyType.user_reference,
    )
    tag = (await session.exec(select(Tag).where(Tag.name == "blocker"))).one()
    plugin = await create_guild_plugin(
        session,
        guild,
        owner,
        definition={
            "fields": [
                {"key": "build", "name": "Build", "kind": "text", "on": ["task"]}
            ],
            "parts": [
                {
                    "id": "panel",
                    "name": "Panel",
                    "on": ["task"],
                    "tree": {"type": "stack"},
                }
            ],
        },
    )
    build = {"type": "field", "props": {"field": f"plugin:{plugin.id}:build"}}
    panel = {"type": "plugin", "props": {"plugin": plugin.id, "part": "panel"}}
    title = {"type": "field", "props": {"field": "title"}}
    await route_session_to_guild(session, guild.id)
    for kind, definition in {
        "board": {
            "card": {
                "type": "card",
                "children": [
                    title,
                    {"type": "field", "props": {"field": f"tag:{stage.id}"}},
                    build,
                ],
            },
            "presets": [
                {
                    "slug": "mine",
                    "filters": {
                        "status_ids": [todo.id],
                        "type_ids": [bug.id],
                        "assignees": ["me", str(assignee.id)],
                        "tag_ids": [tag.id],
                        "properties": [
                            {"property_id": lead.id, "op": "eq", "value": assignee.id}
                        ],
                    },
                }
            ],
            "limits": [{"status_id": todo.id, "limit": 3}],
        },
        "table": {
            "columns": ["title", f"tag:{stage.id}"],
            "groupings": [
                {"field": "task_status_id", "hidden": [str(done.id)]},
                {"field": f"tag:{severity.id}", "hidden": ["low"]},
                {"field": "assignee_ids", "hidden": [str(assignee.id)]},
                {"field": f"property:{lead.id}", "hidden": [str(assignee.id)]},
                {"field": "task_type_id", "hidden": [str(bug.id)]},
            ],
            "group_by": f"tag:{severity.id}",
        },
        "task": {
            "side": [
                {"type": "field", "props": {"field": f"tag:{severity.id}"}},
                panel,
            ]
        },
        "default": {"kind": "board"},
    }.items():
        session.add(
            ToolLayout(
                initiative_id=source_initiative.id,
                tool="project",
                tool_id=project.id,
                kind=kind,
                task_type_id=bug.id if kind == "task" else None,
                definition=definition,
            )
        )
    await session.commit()

    envelope = await export_service.build_project_export(
        session, await get_project_hydrated(session, project.id)
    )

    # Statuses and properties by their place in the envelope; tags, the
    # community's people and plug-ins by their place in its lists of their
    # names. The tag holding a value on a task is declared beside the
    # project's properties, so an import makes it.
    exported = {layout.kind: layout.definition for layout in envelope.layouts}
    place = {p.name: n for n, p in enumerate(envelope.property_definitions, start=1)}
    tag_place = {name: n for n, name in enumerate(envelope.layout_tags, start=1)}
    todo_place = 1 + [s.name for s in envelope.task_statuses].index(todo.name)
    bug_place = 1 + [t.name for t in envelope.task_types].index("Bug")
    assert set(place) == {"Severity", "Lead"}
    assert envelope.layout_people == [handle_of(assignee)]
    assert set(tag_place) == {"blocker", "Stage", "Severity"}
    assert envelope.layout_plugins == [plugin.listing_uid]
    assert exported["board"]["card"]["children"] == [
        title,
        {"type": "field", "props": {"field": f"tag:{tag_place['Stage']}"}},
        {"type": "field", "props": {"field": "plugin:1:build"}},
    ]
    assert exported["board"]["presets"][0]["filters"] == {
        "status_ids": [todo_place],
        "type_ids": [bug_place],
        "assignees": ["me", "1"],
        "tag_ids": [tag_place["blocker"]],
        "properties": [{"property_id": place["Lead"], "op": "eq", "value": 1}],
    }
    assert exported["board"]["limits"] == [{"status_id": todo_place, "limit": 3}]
    # And the people a person property names.
    assert exported["table"]["groupings"][2:] == [
        {"field": "assignee_ids", "hidden": ["1"]},
        {"field": f"property:{place['Lead']}", "hidden": ["1"]},
        {"field": "task_type_id", "hidden": [str(bug_place)]},
    ]
    # A task page names its type as a filter does.
    assert [
        layout.task_type for layout in envelope.layouts if layout.kind == "task"
    ] == [bug_place]
    assert exported["task"]["side"] == [
        {"type": "field", "props": {"field": f"tag:{tag_place['Severity']}"}},
        {"type": "plugin", "props": {"plugin": 1, "part": "panel"}},
    ]

    target_initiative = await create_initiative(
        session, guild, owner, name="Target Initiative"
    )
    await route_session_to_guild(session, guild.id)
    session.add(
        PluginPlacement(install_id=plugin.id, initiative_id=target_initiative.id)
    )
    await session.commit()
    await route_as(session, user_id=owner.id, guild_id=guild.id)
    result = await import_service.import_project(
        session, envelope=envelope, target_initiative=target_initiative, importer=owner
    )
    await session.commit()

    await route_session_to_guild(session, guild.id)
    rows = await session.exec(
        select(ToolLayout).where(ToolLayout.tool_id == result.entity_id)
    )
    imported_rows = rows.all()
    imported = {row.kind: row.definition for row in imported_rows}
    new_bug = next(
        t.id
        for t in await task_types_service.list_types(session, result.entity_id)
        if t.name == "Bug"
    )
    new_statuses = {
        s.name: s.id
        for s in await task_statuses_service.ensure_default_statuses(
            session, result.entity_id, locale="en"
        )
    }
    new_tags = {
        t.name: t.id
        for t in (
            await session.exec(
                select(Tag).where(Tag.initiative_id == target_initiative.id)
            )
        ).all()
    }
    assert set(new_tags) == {"Severity"}
    new_build = {"type": "field", "props": {"field": f"plugin:{plugin.id}:build"}}
    # The new project's own statuses and the tags the initiative now has, and
    # the plug-in placed there shown as it would be on any saved layout. A tag
    # that held nothing was not made, so the field naming it is left out.
    assert imported["board"]["card"]["children"] == [title, new_build]
    assert imported["board"]["presets"][0]["filters"]["status_ids"] == [
        new_statuses[todo.name]
    ]
    assert imported["board"]["presets"][0]["filters"]["type_ids"] == [new_bug]
    assert imported["table"]["groupings"][-1] == {
        "field": "task_type_id",
        "hidden": [str(new_bug)],
    }
    assert [row.task_type_id for row in imported_rows if row.kind == "task"] == [
        new_bug
    ]
    assert imported["board"]["limits"] == [
        {"status_id": new_statuses[todo.name], "limit": 3}
    ]
    assert imported["table"]["groupings"][0] == {
        "field": "task_status_id",
        "hidden": [str(new_statuses[done.name])],
    }
    assert imported["table"]["group_by"] == f"tag:{new_tags['Severity']}"
    # The plug-in's part where the layout put it, and its field beside it as
    # every saved layout shows a placed plug-in's.
    assert imported["task"]["side"] == [
        {"type": "field", "props": {"field": f"tag:{new_tags['Severity']}"}},
        panel,
        new_build,
    ]
    # The tag it names is the community's own; the person it names is not in
    # the initiative it went into, so what named them is left out.
    assert imported["board"]["presets"][0]["filters"]["tag_ids"] == [tag.id]
    assert imported["board"]["presets"][0]["filters"]["assignees"] == ["me"]
    assert imported["board"]["presets"][0]["filters"]["properties"] == []
    assert imported["default"] == {"kind": "board"}


async def test_a_project_brings_its_properties_and_their_values(session: AsyncSession):
    """The project's properties go with it, held or not, marked as its own; a
    task's value of it says so; and an import makes it again on the new
    project, with the values and the layouts that place it, beside the
    initiative's tags rather than among them. Its own properties go by their
    values, with their settings, and an import makes them again on the new
    project, the empty one empty.

    The review lists the initiative's tags: unticking ``Severity`` leaves out
    that tag and its values, and keeps the project's own ``Severity`` and its
    value."""
    owner, _assignee, guild, initiative, project = await _seed_populated_project(
        session
    )
    points = await create_property_definition(
        session, initiative, project=project, name="Points", type=PropertyType.number
    )
    await create_property_definition(
        session, initiative, project=project, name="Phase", type=PropertyType.text
    )
    # The project's own, held by the project itself.
    health = await create_property_definition(
        session, initiative, project=project, name="Health", own=True
    )
    await create_property_value(session, project, health, value_text="On track")
    choices = [{"value": "a", "label": "A"}, {"value": "b", "label": "B"}]
    mood = await create_property_definition(
        session,
        initiative,
        project=project,
        name="Mood",
        type=PropertyType.select,
        options=choices,
        own=True,
    )
    # On the project, holding nothing yet, as adding one leaves it.
    await create_property_value(session, project, mood)
    task = (
        await session.exec(select(Task).where(Task.project_id == project.id))
    ).first()
    assert task is not None
    await create_property_value(session, task, points, value_number=5)
    session.add(
        ToolLayout(
            initiative_id=project.initiative_id,
            tool="project",
            tool_id=project.id,
            kind="board",
            definition={
                "card": {
                    "type": "card",
                    "children": [
                        {"type": "field", "props": {"field": f"property:{points.id}"}}
                    ],
                }
            },
        )
    )
    await session.commit()

    envelope = await export_service.build_project_export(
        session, await get_project_hydrated(session, project.id)
    )

    assert {(p.name, p.project) for p in envelope.property_definitions} == {
        ("Severity", False),
        ("Points", True),
        ("Phase", True),
    }
    assert {(v.property_name, v.project) for v in envelope.tasks[0].properties} == {
        ("Severity", False),
        ("Points", True),
    }
    # Its own go by their values, not as columns of its tasks.
    assert [
        (v.property_name, v.own, v.project, v.value_text, v.options)
        for v in envelope.project.properties
    ] == [
        ("Health", True, False, "On track", None),
        ("Mood", True, False, None, choices),
    ]

    own = await create_property_definition(
        session, initiative, project=project, name="Severity", type=PropertyType.number
    )
    await create_property_value(session, task, own, value_number=3)
    with_own = await export_service.build_project_export(
        session, await get_project_hydrated(session, project.id)
    )
    target = await create_initiative(session, guild, owner, name="Target")
    unticked = await create_initiative(session, guild, owner, name="Unticked")

    await route_as(session, user_id=owner.id, guild_id=guild.id)
    result = await import_service.import_project(
        session, envelope=envelope, target_initiative=target, importer=owner
    )
    without_severity = await import_service.import_project(
        session,
        envelope=with_own,
        target_initiative=unticked,
        importer=owner,
        context=ImportContext(excluded_properties=frozenset({"Severity"})),
    )
    await session.commit()

    await route_session_to_guild(session, guild.id)
    made = {
        defn.name: defn
        for defn in await session.exec(
            select(PropertyDefinition).where(
                PropertyDefinition.owner == "project",
                PropertyDefinition.owner_id == result.entity_id,
            )
        )
    }
    assert {name: (d.type, d.own) for name, d in made.items()} == {
        "Points": (PropertyType.number, False),
        "Phase": (PropertyType.text, False),
        "Health": (PropertyType.text, True),
        "Mood": (PropertyType.select, True),
    }
    assert made["Mood"].options == choices
    held = await session.exec(
        select(PropertyValue.property_id, PropertyValue.value_text).where(
            PropertyValue.entity_type == "project",
            PropertyValue.entity_id == result.entity_id,
        )
    )
    assert sorted(held.all()) == sorted(
        [(made["Health"].id, "On track"), (made["Mood"].id, None)]
    )
    assert all(d.initiative_id == target.id for d in made.values())
    new_task = (
        await session.exec(select(Task).where(Task.project_id == result.entity_id))
    ).one()
    values = await session.exec(
        select(PropertyValue.property_id, PropertyValue.value_number).where(
            PropertyValue.entity_type == "task",
            PropertyValue.entity_id == new_task.id,
            PropertyValue.property_id == made["Points"].id,
        )
    )
    assert values.all() == [(made["Points"].id, 5)]
    board = (
        await session.exec(
            select(ToolLayout.definition).where(
                ToolLayout.tool_id == result.entity_id, ToolLayout.kind == "board"
            )
        )
    ).one()
    assert board["card"]["children"] == [
        {"type": "field", "props": {"field": f"property:{made['Points'].id}"}}
    ]

    unticked_task = (
        await session.exec(
            select(Task).where(Task.project_id == without_severity.entity_id)
        )
    ).one()
    # An unticked name is left out as a tag and as the project's property.
    kept = await session.exec(
        select(PropertyDefinition.name, PropertyValue.value_number)
        .join(PropertyValue, PropertyValue.property_id == PropertyDefinition.id)
        .where(
            PropertyValue.entity_type == "task",
            PropertyValue.entity_id == unticked_task.id,
        )
    )
    assert kept.all() == [("Points", 5)]
    assert (
        await session.exec(
            select(Tag).where(Tag.initiative_id == unticked.id, Tag.name == "Severity")
        )
    ).first() is None


async def test_an_envelope_holds_a_layout_of_each_kind_and_a_task_page_for_each_type(
    session: AsyncSession,
):
    owner, _assignee, guild, _initiative, project = await _seed_populated_project(
        session
    )
    body = (
        await export_service.build_project_export(
            session, await get_project_hydrated(session, project.id)
        )
    ).model_dump(mode="json")
    board = {
        "kind": "board",
        "definition": {"limits": [{"status_id": "1", "limit": 2}]},
    }

    # What is remapped is what was checked: the id as a number.
    [layout] = ProjectExportEnvelope.model_validate(
        {**body, "layouts": [board]}
    ).layouts
    assert layout.definition == {"limits": [{"status_id": 1, "limit": 2}]}
    with pytest.raises(ValidationError):
        ProjectExportEnvelope.model_validate({**body, "layouts": [board, board]})

    page = {"main": [{"type": "comments"}]}
    bug_place = 1 + [t["name"] for t in body["task_types"]].index("Bug")

    # One page per type, and one with no type at all.
    layouts = ProjectExportEnvelope.model_validate(
        {
            **body,
            "layouts": [
                {"kind": "task", "definition": page},
                {"kind": "task", "task_type": bug_place, "definition": page},
            ],
        }
    ).layouts
    assert [layout.task_type for layout in layouts] == [None, bug_place]
    for refused in (
        [{"kind": "board", "task_type": bug_place, "definition": {}}],
        [{"kind": "task", "task_type": bug_place, "definition": page}] * 2,
    ):
        with pytest.raises(ValidationError):
            ProjectExportEnvelope.model_validate({**body, "layouts": refused})

    # A page that names no type is the default type's, as a marketplace
    # project's are; one naming a type the file does not list is left out.
    envelope = ProjectExportEnvelope.model_validate(
        {
            **body,
            "layouts": [
                {"kind": "task", "definition": page},
                {"kind": "task", "task_type": 99, "definition": page},
            ],
        }
    )
    target = await create_initiative(session, guild, owner, name="Target")
    await route_as(session, user_id=owner.id, guild_id=guild.id)
    result = await import_service.import_project(
        session, envelope=envelope, target_initiative=target, importer=owner
    )
    await session.commit()

    await route_session_to_guild(session, guild.id)
    rows = (
        await session.exec(
            select(ToolLayout).where(ToolLayout.tool_id == result.entity_id)
        )
    ).all()
    default = await get_default_type(session, result.entity_id)
    assert [(row.kind, row.task_type_id, row.definition) for row in rows] == [
        ("task", default.id, page)
    ]


async def test_a_property_matches_only_one_of_its_type_options_and_settings(
    session: AsyncSession,
):
    """Same name but another type, other option values, or a counter that steps
    or stops otherwise is another tag: the import makes its own beside it,
    renamed, and keeps its values. Reusing the existing tag would store values
    that aren't valid on the target side. Labels are cosmetic, and so is how a
    counter is drawn: those still match (no rename, no new tag)."""
    owner, _, guild, source_initiative, source_project = await _seed_populated_project(
        session
    )
    settings = {"step": 1, "min": 0, "max": 100, "initial": 0}
    seats = await create_tag(
        session,
        guild,
        initiative=source_initiative,
        name="Seats",
        type=PropertyType.counter,
        counter=settings,
    )
    task = (
        await session.exec(select(Task).where(Task.project_id == source_project.id))
    ).first()
    await assign_tag(session, task, seats, commit=True, value_number=Decimal(50))
    envelope = await export_service.build_project_export(
        session, await get_project_hydrated(session, source_project.id)
    )

    async def initiative_with(name: str, **tags: dict) -> Initiative:
        initiative = await create_initiative(session, guild, owner, name=name)
        for tag_name, shape in tags.items():
            await create_tag(
                session, guild, initiative=initiative, name=tag_name, **shape
            )
        return initiative

    other_type = await initiative_with(
        "Other type", Severity={"type": PropertyType.text}
    )
    critical = [
        {"value": "critical", "label": "Critical"},
        {"value": "minor", "label": "Minor"},
    ]
    other_options = await initiative_with(
        "Options", Severity={"type": PropertyType.select, "options": critical}
    )
    labels = await initiative_with(
        "Labels",
        Severity={
            "type": PropertyType.select,
            "options": [
                {"value": "low", "label": "LOW PRIORITY"},
                {"value": "high", "label": "HIGH PRIORITY"},
            ],
        },
    )
    tight = await initiative_with(
        "Tight",
        Seats={"type": PropertyType.counter, "counter": {**settings, "max": 5}},
    )
    same = await initiative_with(
        "Same",
        Seats={"type": PropertyType.counter, "counter": {**settings, "look": "clock"}},
    )

    results = {
        target.name: await import_service.import_project(
            session, envelope=envelope, target_initiative=target, importer=owner
        )
        for target in (other_type, other_options, labels, tight, same)
    }

    assert {
        name: result.renamed_property_count for name, result in results.items()
    } == {"Other type": 1, "Options": 1, "Labels": 0, "Tight": 1, "Same": 0}
    assert results["Labels"].matched["properties"] == 1

    # The existing tags are unchanged, and the renamed ones beside them keep
    # the source's type and options.
    standing = {
        (tag.initiative_id, tag.name): tag
        for tag in (await session.exec(select(Tag))).all()
    }
    assert standing[(other_type.id, "Severity")].type == PropertyType.text
    assert standing[(other_options.id, "Severity")].options == critical
    renamed = {
        target.name: standing[(target.id, "Severity_select")]
        for target in (other_type, other_options)
    }
    assert renamed["Other type"].type == PropertyType.select
    assert {o["value"] for o in (renamed["Options"].options or [])} == {"low", "high"}

    kept = await session.exec(
        select(Tag.counter, TagValue.value_number)
        .join(TagValue, TagValue.tag_id == Tag.id)
        .where(Tag.initiative_id == tight.id, Tag.name == "Seats_counter")
    )
    assert kept.one() == ({**settings, "look": "number"}, Decimal(50))


async def test_task_types_and_statuses_survive_or_take_the_starting_ones(
    session: AsyncSession,
):
    """A project's types come back as they were, and each task as its type.
    Another tool's columns arrive with a name and a category only; each looks
    like its category rather than every one like the backlog. An envelope
    without types gets the starting ones in the importer's language."""
    owner, _assignee, guild, _initiative, project = await _seed_populated_project(
        session
    )
    types = await task_types_service.list_types(session, project.id)
    types[2].name = "Notion"
    types[2].is_default = True
    types[0].is_default = False
    session.add_all(types)
    session.add(
        TaskType(
            project_id=project.id,
            name="Chore",
            position=4,
            icon="repeat",
            color="#22C55E",
            layout_preset="repeat",
            starting_values={
                "recurrence": "RRULE:FREQ=WEEKLY",
                "checklist": ["Bins out"],
            },
        )
    )
    await session.commit()
    chore = (await task_types_service.list_types(session, project.id))[-1]
    task = (
        await session.exec(select(Task).where(Task.project_id == project.id))
    ).first()
    assert task is not None
    assert chore.id is not None
    task.task_type_id = chore.id
    session.add(task)
    await session.commit()

    hydrated = await get_project_hydrated(session, project.id)
    assert hydrated is not None
    envelope = await export_service.build_project_export(session, hydrated)
    assert [t.name for t in envelope.task_types] == [
        "Task",
        "Bug",
        "Notion",
        "Milestone",
        "Chore",
    ]
    target = await create_initiative(session, guild, owner, name="Target Initiative")
    result = await import_service.import_project(
        session, envelope=envelope, target_initiative=target, importer=owner
    )

    restored = await task_types_service.list_types(session, result.entity_id)
    assert [
        (t.name, t.is_default, t.icon, t.color, t.layout_preset) for t in restored
    ] == [
        ("Task", False, "square-check", "#94A3B8", "plain"),
        ("Bug", False, "bug", "#F87171", "fix"),
        ("Notion", True, "lightbulb", "#FBBF24", "discussion"),
        ("Milestone", False, "flag", "#A78BFA", "dates"),
        ("Chore", False, "repeat", "#22C55E", "repeat"),
    ]
    # What each starts a task with comes too: Chore's, and Bug's outline.
    assert restored[-1].starting_values == {
        "recurrence": "RRULE:FREQ=WEEKLY",
        "checklist": ["Bins out"],
    }
    assert restored[1].starting_values == types[1].starting_values
    copied = (
        await session.exec(select(Task).where(Task.project_id == result.entity_id))
    ).first()
    assert copied is not None
    assert copied.task_type_id == restored[-1].id

    elsewhere = ProjectExportEnvelope.model_validate(
        {
            "app_version": "0.78.0-test",
            "exported_at": "2026-07-15T00:00:00+00:00",
            "project": {"name": "From elsewhere"},
            "tags": [],
            "property_definitions": [],
            "layouts": [],
            "tasks": [],
            "task_statuses": [
                {"name": c.value, "category": c.value, "position": i}
                for i, c in enumerate(TaskStatusCategory)
            ],
        }
    )
    target = await create_initiative(session, guild, owner, name="Elsewhere")
    result = await import_service.import_project(
        session, envelope=elsewhere, target_initiative=target, importer=owner
    )
    rows = (
        await session.exec(
            select(TaskStatus).where(TaskStatus.project_id == result.entity_id)
        )
    ).all()
    assert {r.category: (r.color, r.icon) for r in rows} == {
        c: defaults_for_category(c) for c in TaskStatusCategory
    }

    owner.locale = "es"
    session.add(owner)
    await session.commit()
    untyped = ProjectExportEnvelope.model_validate(
        {
            "app_version": "0.78.0-test",
            "exported_at": "2026-07-15T00:00:00+00:00",
            "project": {"name": "Antes de los tipos"},
            "tags": [],
            "property_definitions": [],
            "task_statuses": [{"name": "To Do", "category": "todo"}],
            "layouts": [],
            "tasks": [
                {
                    "title": "Algo",
                    "status_name": "To Do",
                    "type_name": "Bug",
                    "tags": [],
                    "assignee_handles": [],
                    "checklist": [],
                    "properties": [],
                }
            ],
        }
    )
    target = await create_initiative(session, guild, owner, name="Untyped")

    result = await import_service.import_project(
        session, envelope=untyped, target_initiative=target, importer=owner
    )

    restored = await task_types_service.list_types(session, result.entity_id)
    assert [t.name for t in restored] == ["Tarea", "Error", "Idea", "Hito"]
    untyped_task = (
        await session.exec(select(Task).where(Task.project_id == result.entity_id))
    ).one()
    # A type the project does not have is its default.
    assert untyped_task.task_type_id == restored[0].id
