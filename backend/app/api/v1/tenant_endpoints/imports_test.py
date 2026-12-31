"""Tests for the import engine: envelopes, foreign files, Jira, backups."""

import io
import json
import zipfile
from datetime import UTC

import pytest
from httpx2 import AsyncClient
from sqlalchemy.orm import undefer

from app.core.tools import CHILD_KINDS, KINDS, Tool
from app.db.request_context import SystemGuild
from app.models.platform.guild import CommunityRole
from app.models.tenant.comment import said_on
from app.models.tenant.data_job import DataJob, DataJobStatus
from app.schemas.tenant.brand import ThemeColors
from app.schemas.tenant.tag import annotated_tags
from app.services import data_jobs
from app.services.guild_sweeps import Scope, each_guild
from app.services.import_engine import limits as import_limits
from app.services.import_engine import worker as import_worker
from app.services.import_engine.atlassian_test import answered
from app.services.storage import get_guild_storage
from app.services.tenant import tags as tags_service
from app.services.tenant.initiative_tools import own_switch
from app.testing import drain_notices, switch_tools
from app.testing.factories import (
    assign_tag,
    create_calendar_event,
    create_child_entity,
    create_file,
    create_import_job,
    create_initiative,
    create_property_definition,
    create_property_value,
    create_tag,
    create_task,
    create_tool_entity,
    grant_role_permission,
    guild_administration,
    route_session_to_guild,
)

# ---------------------------------------------------------------------------
# Import engine: envelope imports + job lifecycle
# ---------------------------------------------------------------------------


async def _export_json(client, a, endpoint, params):
    resp = await client.get(
        a.g(endpoint), headers=a.headers, params={**params, "format": "json"}
    )
    assert resp.status_code == 200, resp.text
    return json.loads(resp.content)


async def _import_envelope(client, actor, envelope, initiative_id):
    return await client.post(
        actor.g("/imports/envelope"),
        headers=actor.headers,
        json={"initiative_id": initiative_id, "envelope": envelope},
    )


async def _second_initiative(session, a, **flags):
    initiative = await create_initiative(
        session, a.guild, a.user, name="Import Target", **flags
    )
    return initiative


async def test_an_envelope_round_trips_a_project_its_files_and_a_calendar(
    client, acting_user, session
):
    """Export a project, files of each type and a calendar as their envelopes
    and import them into another initiative: a project's tasks and tags
    survive, the importer gets an owner grant, and tags match-or-create
    against the guild; each file's content model is restored (whiteboard
    unwrapped from the Excalidraw file shape); a calendar keeps its events,
    its changed occurrence and its attendees."""
    from datetime import timedelta

    from sqlmodel import select

    from app.core.file_types import FileType
    from app.models.tenant.calendar import Calendar
    from app.models.tenant.calendar_event import CalendarEvent, CalendarEventAttendee
    from app.models.tenant.file import File
    from app.models.tenant.project import Project
    from app.models.tenant.resource_grant import ResourceGrant
    from app.models.tenant.task import Task
    from app.testing.factories import create_calendar

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    target = await _second_initiative(session, a)
    project = a.project
    project.name = "Party Lore"
    session.add(project)
    await create_task(session, project, title="GP")
    await assign_tag(session, project, await create_tag(session, a.guild, name="Loot"))
    await session.commit()

    envelope = await _export_json(client, a, "/exports/project", {"ids": [project.id]})
    assert [tag["name"] for tag in envelope["tags"]] == ["Loot"]
    # A name listed again in another case is the same tag, attached once.
    envelope["tags"].append({**envelope["tags"][0], "name": "loot"})
    resp = await _import_envelope(client, a, envelope, target.id)
    assert resp.status_code == 201, resp.text
    assert resp.json()["result"]["matched"]["tags"] == 1
    assert resp.json()["result"]["created"]["tasks"] == 1

    imported = (
        await session.exec(
            select(Project).where(
                Project.initiative_id == target.id, Project.name == "Party Lore"
            )
        )
    ).one()
    task = (
        await session.exec(select(Task).where(Task.project_id == imported.id))
    ).one()
    assert task.title == "GP"
    await tags_service.annotate_tags(session, [imported])
    assert [tag.name for tag in annotated_tags(imported)] == ["Loot"]
    grant = (
        await session.exec(
            select(ResourceGrant).where(
                ResourceGrant.resource_type == "project",
                ResourceGrant.resource_id == imported.id,
                ResourceGrant.user_id == a.user.id,
            )
        )
    ).one()
    assert str(grant.level) in ("owner", "ResourceAccessLevel.owner")

    native = await create_file(
        session,
        a.initiative,
        a.user,
        name="Notes",
        content={"root": {"type": "root", "children": []}},
    )
    board = await create_file(
        session,
        a.initiative,
        a.user,
        name="Map",
        file_type=FileType.excalidraw,
        content={"elements": [{"type": "rectangle"}], "appState": {}, "files": {}},
    )
    link = await create_file(
        session,
        a.initiative,
        a.user,
        name="Spec",
        file_type=FileType.url,
        content={"url": "https://example.com/spec"},
    )

    for doc, doc_type in (
        (native, "lexical"),
        (board, "excalidraw"),
        (link, "url"),
    ):
        envelope = await _export_json(client, a, "/exports/file", {"ids": [doc.id]})
        resp = await _import_envelope(client, a, envelope, target.id)
        assert resp.status_code == 201, (doc_type, resp.text)

    imported = list(
        await session.exec(
            select(File)
            .where(File.initiative_id == target.id)
            .options(undefer(File.content))
        )
    )
    by_name = {d.name: d for d in imported}
    assert set(by_name) == {"Notes", "Map", "Spec"}
    assert by_name["Map"].content["elements"] == [{"type": "rectangle"}]
    assert "type" not in by_name["Map"].content  # unwrapped, not the file shape
    assert by_name["Spec"].content == {"url": "https://example.com/spec"}

    calendar = await create_calendar(session, a.initiative, a.user, name="Raid Nights")
    await assign_tag(
        session, calendar, await create_tag(session, a.guild, name="Raids"), commit=True
    )
    zero = await create_calendar_event(
        session, calendar, a.user, title="Session Zero", recurrence="RRULE:FREQ=WEEKLY"
    )
    await create_calendar_event(
        session, calendar, a.user, title="One-shot", attendees=[a.user]
    )
    # Its second week, changed alone, comes across as its second week.
    second = zero.start_at + timedelta(weeks=1)
    await create_calendar_event(
        session,
        calendar,
        a.user,
        title="Session Zero, again",
        start_at=second,
        end_at=second + timedelta(hours=1),
        series_id=zero.id,
        original_start=second,
    )

    envelope = await _export_json(
        client, a, "/exports/calendar", {"initiative_id": a.initiative.id}
    )
    assert envelope["type"] == "initiative-calendar"

    resp = await _import_envelope(client, a, envelope, target.id)
    assert resp.status_code == 201, resp.text
    created = resp.json()["result"]["created"]
    assert created["calendars"] == 1
    assert created["events"] == 3

    imported_calendar = (
        await session.exec(select(Calendar).where(Calendar.initiative_id == target.id))
    ).one()
    assert imported_calendar.name == "Raid Nights"
    await tags_service.annotate_tags(session, [imported_calendar])
    assert [tag.name for tag in annotated_tags(imported_calendar)] == ["Raids"]
    imported = list(
        await session.exec(
            select(CalendarEvent).where(
                CalendarEvent.calendar_id == imported_calendar.id
            )
        )
    )
    by_title = {e.title: e for e in imported}
    assert set(by_title) == {"Session Zero", "One-shot", "Session Zero, again"}
    again = by_title["Session Zero, again"]
    assert (again.series_id, again.original_start, again.overridden_fields) == (
        by_title["Session Zero"].id,
        second,
        ["attendees", "properties", "tags", "title"],
    )
    # The one-shot's attendee crosses by handle and lands on the member it
    # names, who is in the initiative it was imported into.
    attendees = list(
        await session.exec(
            select(
                CalendarEventAttendee.calendar_event_id, CalendarEventAttendee.user_id
            ).where(
                CalendarEventAttendee.calendar_event_id.in_([e.id for e in imported])
            )
        )
    )
    assert attendees == [(by_title["One-shot"].id, a.user.id)]


async def _tool_with_a_row(session, a, tool):
    """A ``tool`` row in ``a``'s initiative and, where the tool holds rows that
    carry properties of their own, one of those."""
    row = await create_tool_entity(session, Tool(tool), a.initiative, a.user)
    inside = next((k for k in CHILD_KINDS if KINDS[k].parent is Tool(tool)), None)
    if inside is None:
        return row, None
    return row, await create_child_entity(session, inside, row, a.user)


async def test_a_tools_tags_and_properties_survive_export_and_import(
    client, acting_user, session, monkeypatch, tmp_path
):
    """For each tool, the tool row's tag comes back on the row the import
    makes, and so do an initiative tag's value on the tool row and one on a
    row inside it: matched by name into the target initiative, and a person
    value placed on the member its handle names."""
    from sqlmodel import select

    from app.api.v1.tenant_endpoints.exports_test import _all_tools_enabled
    from app.core.config import settings
    from app.models.tenant.property import PropertyType
    from app.models.tenant.tag import Tag, TagValue
    from app.services.tenant.properties import PROPERTY_LINKS, link_for

    monkeypatch.setattr(settings, "UPLOADS_DIR", str(tmp_path))
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await _all_tools_enabled(session, a.initiative)
    target = await _second_initiative(session, a)
    await _all_tools_enabled(session, target)
    stage = await create_tag(
        session, a.guild, initiative=a.initiative, name="Stage", type=PropertyType.text
    )
    owner = await create_tag(
        session,
        a.guild,
        initiative=a.initiative,
        name="Owner",
        type=PropertyType.user_reference,
    )
    flagship = await create_tag(session, a.guild, name="Flagship")
    inner_tag = await create_tag(session, a.guild, name="Inner")

    async def tags(target_name, entity_id):
        return (
            await session.exec(
                select(
                    Tag.name,
                    Tag.initiative_id,
                    TagValue.value_text,
                    TagValue.value_user_id,
                )
                .join(TagValue, TagValue.tag_id == Tag.id)
                .where(
                    TagValue.entity_type == target_name,
                    TagValue.entity_id == entity_id,
                )
                .order_by(Tag.name)
            )
        ).all()

    for tool in ("project", "calendar", "wiki", "dashboard", "post", "form"):
        row, inner = await _tool_with_a_row(session, a, tool)
        await assign_tag(session, row, flagship)
        await assign_tag(session, row, stage, value_text="Draft")
        # A row inside the tool keeps its own tags too.
        if inner is not None:
            await assign_tag(session, inner, owner, value_user_id=a.user.id)
            await assign_tag(session, inner, inner_tag)
        await session.commit()

        exported = await client.get(
            a.g(f"/exports/{tool}"),
            headers=a.headers,
            params={"ids": [row.id], "format": "json"},
        )
        assert exported.status_code == 200, (tool, exported.text)
        if exported.headers["content-type"] == "application/zip":
            resp = await _import_archive(client, a, exported.content, target.id)
        else:
            resp = await _import_envelope(client, a, exported.json(), target.id)
        assert resp.status_code == 201, (tool, resp.text)

        spec = PROPERTY_LINKS[tool]
        restored = (
            await session.exec(
                select(spec.model).where(spec.model.initiative_id == target.id)
            )
        ).one()
        got = await tags(tool, restored.id)
        assert got == [
            ("Flagship", None, None, None),
            ("Stage", target.id, "Draft", None),
        ], (tool, got)
        if inner is not None:
            inner_spec = link_for(inner)
            restored_inner = (
                await session.exec(
                    select(inner_spec.model).where(
                        getattr(inner_spec.model, inner_spec.via) == restored.id
                    )
                )
            ).one()
            got = await tags(inner_spec.target, restored_inner.id)
            assert got == [
                ("Inner", None, None, None),
                ("Owner", target.id, None, a.user.id),
            ], (tool, got)


async def test_a_property_is_renamed_once_and_never_shares_a_definition(
    client, acting_user, session
):
    """An initiative tag whose name the target already uses for another type
    is renamed once, every imported row naming it shares that one, and
    importing again lands on it rather than renaming it again. A ``Priority``
    renamed onto the target's own ``Priority_select`` leaves the envelope's
    ``Priority_select`` a tag of its own, so a task keeps both values."""
    from sqlmodel import select

    from app.api.v1.tenant_endpoints.exports_test import _all_tools_enabled
    from app.models.tenant.property import PropertyType
    from app.models.tenant.tag import Tag, TagValue
    from app.models.tenant.task import Task

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    await _all_tools_enabled(session, a.initiative)
    target = await _second_initiative(session, a)
    await _all_tools_enabled(session, target)
    status = await create_tag(
        session, a.guild, initiative=a.initiative, name="Status", type=PropertyType.text
    )
    await create_tag(
        session, a.guild, initiative=target, name="Status", type=PropertyType.number
    )
    for name in ("First", "Second"):
        task = await create_task(session, a.project, title=name)
        await assign_tag(session, task, status, commit=True, value_text=name)

    envelope = await _export_json(
        client, a, "/exports/project", {"ids": [a.project.id]}
    )
    resp = await _import_envelope(client, a, envelope, target.id)
    assert resp.status_code == 201, resp.text

    names = (
        await session.exec(
            select(Tag.name)
            .join(TagValue, TagValue.tag_id == Tag.id)
            .where(TagValue.entity_type == "task", Tag.initiative_id == target.id)
        )
    ).all()
    assert names == ["Status_text", "Status_text"]

    again = await _import_envelope(client, a, envelope, target.id)
    assert again.status_code == 201, again.text
    tags = (
        await session.exec(select(Tag.name).where(Tag.initiative_id == target.id))
    ).all()
    assert sorted(tags) == ["Status", "Status_text"]

    high = [{"value": "high", "label": "High"}]
    await create_tag(
        session,
        a.guild,
        initiative=a.initiative,
        name="Priority",
        type=PropertyType.number,
    )
    await create_tag(
        session,
        a.guild,
        initiative=a.initiative,
        name="Priority_select",
        type=PropertyType.select,
        options=high,
    )
    envelope = _project_envelope_with_comment("stranger#4321", "Alice Chen")
    envelope["tasks"][0]["comments"] = []
    envelope["property_definitions"] = [
        {"name": name, "type": "select", "position": 0, "options": high}
        for name in ("Priority", "Priority_select")
    ]
    envelope["tasks"][0]["properties"] = [
        {"property_name": name, "property_type": "select", "value_text": "high"}
        for name in ("Priority", "Priority_select")
    ]

    resp = await _import_envelope(client, a, envelope, a.initiative.id)
    assert resp.status_code == 201, resp.text

    session.expunge_all()
    task = (await session.exec(select(Task).where(Task.title == "Fit the door"))).one()
    names = (
        await session.exec(
            select(Tag.name)
            .join(TagValue, TagValue.tag_id == Tag.id)
            .where(TagValue.entity_type == "task", TagValue.entity_id == task.id)
        )
    ).all()
    assert sorted(names) == ["Priority_select", "Priority_select_select"]


async def test_envelope_import_refusals_byte_bound_and_job_cap(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """Unknown type 400; bad version 400; a link that isn't http(s) 400; a
    member without the create permission 403; an unreachable initiative 404;
    over the byte bound 413 before the body is read; tool switch off 400; and
    a queued job holds the importer's cap until it is cancelled."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    doc_envelope = {
        "type": "initiative-file",
        "schema_version": 1,
        "file_type": "url",
        "name": "Doc",
        "content": {"url": "https://example.com"},
        "tags": [],
        "properties": [],
    }

    unknown = await _import_envelope(
        client, a, {**doc_envelope, "type": "initiative-wands"}, a.initiative.id
    )
    assert unknown.status_code == 400
    assert unknown.json()["code"] == "IMPORT_UNKNOWN_TYPE"

    future = await _import_envelope(
        client, a, {**doc_envelope, "schema_version": 99}, a.initiative.id
    )
    assert future.status_code == 400
    assert future.json()["code"] == "IMPORT_SCHEMA_VERSION_UNSUPPORTED"

    not_a_link = await _import_envelope(
        client,
        a,
        {**doc_envelope, "content": {"url": "javascript:alert(1)"}},
        a.initiative.id,
    )
    assert not_a_link.status_code == 400
    assert not_a_link.json()["code"] == "FILE_SMART_LINK_URL_INVALID"

    # A plain member-role actor lacks create_files (defaults False).
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    denied = await _import_envelope(client, b, doc_envelope, a.initiative.id)
    assert denied.status_code == 403
    assert denied.json()["code"] == "IMPORT_PERMISSION_REQUIRED"

    # A guild member outside the initiative: a private initiative's row reads
    # as absent to them, so there is nothing to import into.
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    hidden = await _import_envelope(client, outsider, doc_envelope, a.initiative.id)
    assert hidden.status_code == 404
    assert hidden.json()["code"] == "INITIATIVE_NOT_FOUND"

    # The byte bound lives in ASGI middleware, not the handler: an honest
    # Content-Length is refused before any body is read, and a chunked
    # (length-less) stream is cut off as soon as it exceeds the limit.
    monkeypatch.setattr(import_limits, "IMPORT_MAX_ENVELOPE_BYTES", 1024)
    big_body = json.dumps(
        {
            "initiative_id": a.initiative.id,
            "envelope": {
                "type": "initiative-wiki",
                "schema_version": 1,
                "name": "Q",
                "pages": [],
                "padding": "x" * 4096,
            },
        }
    ).encode("utf-8")

    # Declared length over the cap: 413 straight from the header.
    declared = await client.post(
        a.g("/imports/envelope"),
        headers={**a.headers, "Content-Type": "application/json"},
        content=big_body,
    )
    assert declared.status_code == 413
    assert declared.json()["code"] == "IMPORT_TOO_LARGE"

    # Chunked transfer (no Content-Length): the streaming backstop cuts the
    # request off mid-body instead of buffering it all.
    async def chunks():
        for i in range(0, len(big_body), 512):
            yield big_body[i : i + 512]

    chunked = await client.post(
        a.g("/imports/envelope"),
        headers={**a.headers, "Content-Type": "application/json"},
        content=chunks(),
    )
    assert chunked.status_code == 413
    assert chunked.json()["code"] == "IMPORT_TOO_LARGE"

    # An under-cap request still works — the bound didn't break the route.
    envelope = {
        "type": "initiative-wiki",
        "schema_version": 1,
        "name": "Q",
        "pages": [],
    }
    ok = await _import_envelope(client, a, envelope, a.initiative.id)
    assert ok.status_code == 201

    await switch_tools(session, a.initiative, {Tool.wiki: False})
    disabled = await _import_envelope(client, a, envelope, a.initiative.id)
    assert disabled.status_code == 400
    assert disabled.json()["code"] == "IMPORT_TOOL_DISABLED"
    await switch_tools(session, a.initiative, {Tool.wiki: True})

    monkeypatch.setattr(import_limits, "IMPORT_INLINE_MAX_ROWS", 0)
    monkeypatch.setattr(import_limits, "IMPORT_MAX_ACTIVE_JOBS_PER_USER", 1)
    first = await _import_envelope(client, a, envelope, a.initiative.id)
    assert first.status_code == 202
    second = await _import_envelope(client, a, envelope, a.initiative.id)
    assert second.status_code == 429
    assert second.json()["code"] == "IMPORT_JOB_LIMIT_REACHED"

    job_id = first.json()["id"]
    cancelled = await client.delete(a.g(f"/imports/jobs/{job_id}"), headers=a.headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == DataJobStatus.cancelled.value

    # Cancelling freed the cap slot.
    third = await _import_envelope(client, a, envelope, a.initiative.id)
    assert third.status_code == 202

    # A terminal job is not cancellable.
    not_again = await client.delete(a.g(f"/imports/jobs/{job_id}"), headers=a.headers)
    assert not_again.status_code == 409


async def test_a_large_envelope_is_a_job_applied_as_its_creator_or_not_at_all(
    client, acting_user, session, monkeypatch, role_session
):
    """Above the inline threshold the payload is staged (the row holds no
    content) and the worker applies it as the creator, persists the result,
    deletes the payload, and notifies. With the create permission revoked
    between enqueue and apply, the job fails and nothing is created."""
    from sqlalchemy import delete as sa_delete
    from sqlmodel import select

    from app.models.platform.notification import Notification, NotificationType
    from app.models.tenant.initiative import InitiativeMember
    from app.models.tenant.wiki import Wiki

    monkeypatch.setattr(import_limits, "IMPORT_INLINE_MAX_ROWS", 0)
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    envelope = {
        "type": "initiative-wiki",
        "schema_version": 1,
        "name": "Big Lore",
        "pages": [
            {"title": f"Page {i}", "slug": f"page-{i}", "position": i} for i in range(3)
        ],
    }
    resp = await _import_envelope(client, a, envelope, a.initiative.id)
    assert resp.status_code == 202, resp.text
    body = resp.json()
    job_id = body["id"]
    assert body["status"] == DataJobStatus.queued.value
    assert body["params"] == {"initiative_id": a.initiative.id}
    # The row holds options only — the envelope content is staged in storage,
    # and the storage key itself is not exposed through the API.
    assert "Page 0" not in json.dumps(body)
    assert "file_ref" not in body

    await _run_import_worker(monkeypatch, role_session)

    status_resp = await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)
    job = status_resp.json()
    assert job["status"] == DataJobStatus.done.value, job.get("error")
    assert job["result"]["created"]["wikis"] == 1
    assert job["result"]["created"]["pages"] == 3

    # The staged payload was deleted on the terminal transition.
    await route_session_to_guild(session, a.guild.id)
    row = await session.get(DataJob, job_id)
    assert row is not None and row.file_ref is None

    imported = (await session.exec(select(Wiki).where(Wiki.name == "Big Lore"))).one()
    assert imported.created_by == a.user.id  # applied AS the creator

    await drain_notices()
    notifications = list(
        await session.exec(
            select(Notification).where(Notification.user_id == a.user.id)
        )
    )
    ready = [n for n in notifications if n.type == NotificationType.import_ready]
    assert len(ready) == 1
    assert ready[0].data["import_job_id"] == job_id

    envelope = {
        "type": "initiative-wiki",
        "schema_version": 1,
        "name": "Doomed Lore",
        "pages": [],
    }
    resp = await _import_envelope(client, a, envelope, a.initiative.id)
    assert resp.status_code == 202
    job_id = resp.json()["id"]

    await session.exec(
        sa_delete(InitiativeMember).where(
            InitiativeMember.initiative_id == a.initiative.id,
            InitiativeMember.user_id == a.user.id,
        )
    )
    await session.commit()

    await _run_import_worker(monkeypatch, role_session)

    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.failed.value
    # RLS hides the initiative from a non-member (404-shaped), or the
    # permission check refuses — both fail closed.
    assert job["error"] in ("IMPORT_PERMISSION_REQUIRED", "INITIATIVE_NOT_FOUND")
    assert (
        await session.exec(select(Wiki).where(Wiki.name == "Doomed Lore"))
    ).one_or_none() is None


async def test_the_sweep_fails_a_stale_apply_and_requeues_a_stale_fetch(
    acting_user, session, monkeypatch
):
    """A crashed apply is failed, never re-run: it may have committed rows
    already, so re-running it would duplicate them. A crashed fetch goes back
    in the queue: it has written nothing but a payload in storage, which is
    thrown away so the fetch can start over. A row that looks stale but
    belongs to a job this process is running is not touched."""
    import asyncio
    from datetime import datetime, timedelta

    from sqlmodel import select

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    stale_time = datetime.now(UTC) - timedelta(minutes=30)
    interrupted = await create_import_job(
        session,
        a.guild,
        a.user,
        source="initiative-wiki",
        params={"initiative_id": a.initiative.id},
        file_ref="imports/gone.json",
        status=DataJobStatus.running,
        created_at=stale_time,
        updated_at=stale_time,
    )
    fetch = await create_import_job(
        session,
        a.guild,
        a.user,
        source="atlassian",
        params={"initiative_id": a.initiative.id},
        file_ref="imports/half-written.json",
        status=DataJobStatus.fetching,
    )
    # updated_at is stamped on write, so age it afterwards.
    await session.exec(
        DataJob.__table__.update()
        .where(DataJob.__table__.c.id == fetch.id)
        .values(updated_at=datetime.now(UTC) - timedelta(hours=3))
    )
    await session.commit()
    own = await create_import_job(
        session,
        a.guild,
        a.user,
        source="initiative-wiki",
        params={"initiative_id": a.initiative.id},
        file_ref="imports/elsewhere.json",
        status=DataJobStatus.running,
        created_at=stale_time,
        updated_at=stale_time,
    )
    ids = (interrupted.id, fetch.id, own.id)

    alive = asyncio.create_task(asyncio.sleep(3600))
    monkeypatch.setitem(
        import_worker.jobs.running, (a.guild.id, own.id), ("apply", alive)
    )
    try:
        await import_worker.jobs.dispatch()
    finally:
        alive.cancel()

    session.expunge_all()
    interrupted, fetch, own = [
        (await session.exec(select(DataJob).where(DataJob.id == job_id))).one()
        for job_id in ids
    ]
    assert (interrupted.status, interrupted.error) == (
        DataJobStatus.failed,
        "IMPORT_INTERRUPTED",
    )
    # It left ``fetching`` and its half-written payload is gone, so the fetch
    # can start clean. It is NOT the apply path's fail-closed outcome, which
    # is the distinction this rule exists to make.
    assert fetch.status is not DataJobStatus.fetching
    assert fetch.error != "IMPORT_INTERRUPTED"
    assert fetch.file_ref != "imports/half-written.json"
    assert (
        get_guild_storage(a.guild.id).open_readable("imports/half-written.json") is None
    )
    assert own.status == DataJobStatus.running


# ---------------------------------------------------------------------------
# Backup-zip imports
# ---------------------------------------------------------------------------


def _make_backup_zip(manifest: dict, members: dict[str, bytes] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        for name, data in (members or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _minimal_manifest(initiative_id=1, name="Restored", entries=None, assets=None):
    return {
        "type": "initiative-backup",
        "schema_version": 1,
        "app_version": "0.78.0-test",
        "exported_at": "2026-07-15T00:00:00+00:00",
        "exported_by_handle": "tester#0001",
        "source_instance_url": None,
        "guild": {"id": 999, "name": "Source Guild"},
        "include_uploads": bool(assets),
        "initiatives": [
            {
                "id": initiative_id,
                "name": name,
                "description": "from backup",
                "color": "#aabbcc",
                "tools": {
                    "project": "included",
                    "file": "included",
                    "wiki": "included",
                    "dashboard": "disabled",
                    "calendar_event": "included",
                },
            }
        ],
        "entries": entries or [],
        "assets": assets or [],
        "skipped": [],
        "people": [],
    }


def _wiki_entry(initiative_id=1):
    envelope = {
        "type": "initiative-wiki",
        "schema_version": 1,
        "name": "Restored Lore",
        "pages": [{"title": "Aria", "slug": "aria", "position": 1}],
    }
    entry = {
        "path": "initiatives/1-restored/wikis/1-restored-lore.initiative-wiki.json",
        "tool": "wiki",
        "type": "initiative-wiki",
        "schema_version": 1,
        "entity_id": 1,
        "title": "Restored Lore",
        "initiative_id": initiative_id,
        "tags": [],
        "properties": [],
        "asset": None,
    }
    return entry, envelope


def _file_entry(key, *, entity_id=1, title="Handout", tags=()):
    """A manifest entry for an uploaded file whose blob is ``assets/<key>``."""
    return {
        "path": f"assets/{key}",
        "tool": "file",
        "type": "file",
        "schema_version": None,
        "entity_id": entity_id,
        "title": title,
        "initiative_id": 1,
        "tags": list(tags),
        "properties": [],
        "asset": f"assets/{key}",
    }


def _asset_record(
    key,
    *,
    size_bytes,
    content_type="application/pdf",
    original_filename=None,
    referenced_by=(),
):
    """A manifest's record of one file under ``assets/``."""
    return {
        "path": f"assets/{key}",
        "storage_key": key,
        "original_filename": original_filename or key,
        "content_type": content_type,
        "size_bytes": size_bytes,
        "referenced_by": list(referenced_by),
    }


async def _upload_backup(client, actor, zip_bytes):
    return await client.post(
        actor.g("/imports/backup"),
        headers=actor.headers,
        files={"file": ("backup.zip", zip_bytes, "application/zip")},
    )


async def _apply_backup(client, actor, zip_bytes, monkeypatch, role_session) -> dict:
    """Upload → confirm → worker → the finished job row."""
    resp = await _upload_backup(client, actor, zip_bytes)
    assert resp.status_code == 201, resp.text
    job_id = resp.json()["id"]
    confirmed = await client.post(
        actor.g(f"/imports/jobs/{job_id}/confirm"), headers=actor.headers, json={}
    )
    assert confirmed.status_code == 200, confirmed.text
    await _run_import_worker(monkeypatch, role_session)
    return (
        await client.get(actor.g(f"/data-jobs/{job_id}"), headers=actor.headers)
    ).json()


async def _run_import_worker(monkeypatch, role_session):
    user_session = await role_session("app_admin")
    monkeypatch.setattr(
        import_worker, "_open_user_session", lambda _guild_id: user_session
    )
    await import_worker.jobs.process()


async def test_a_backup_is_restored_entry_by_entry(
    client, acting_user, session, monkeypatch, role_session
):
    """Upload → plan → confirm → worker apply: a new initiative appears with
    the manifest's tool switches and the importer as manager; entries apply
    through the per-type importers; the uploaded file's blob is restored
    (deduped here — same guild, key already exists). A tool the confirm
    leaves out is skipped, a counter group from before the plug-in is
    reported as not restored, a file filed in a wiki is filed there again,
    and each entry applied refreshes the job's row."""
    from sqlmodel import select

    from app.core.relationships import RelationshipType
    from app.core.search import SearchEntityType
    from app.models.tenant.file import File
    from app.models.tenant.initiative import Initiative, InitiativeMember
    from app.models.tenant.wiki import Wiki, WikiPage
    from app.services.import_engine import source_api
    from app.services.tenant import relationships as relationships_service
    from app.services.tenant.relationships import Endpoint
    from app.services.tenant.wikis import file_parent
    from app.testing.factories import create_upload

    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    payload = b"%PDF-restored-handout"
    # The blob and its uploads row already exist in this guild (the re-import
    # case) — the restore must dedupe on the storage key, not overwrite.
    get_guild_storage(a.guild.id).write(
        "restore-me.pdf", payload, content_type="application/pdf"
    )
    await create_upload(
        session,
        a.guild,
        a.user,
        filename="restore-me.pdf",
        size_bytes=len(payload),
        content_type="application/pdf",
    )

    entry, envelope = _wiki_entry()
    file_entry = _file_entry("restore-me.pdf", entity_id=2, tags=["restored"])
    manifest = _minimal_manifest(
        entries=[entry, file_entry],
        assets=[
            _asset_record(
                "restore-me.pdf",
                size_bytes=len(payload),
                original_filename="Handout.pdf",
                referenced_by=["initiatives/1-restored/files/2-handout"],
            )
        ],
    )
    zip_bytes = _make_backup_zip(
        manifest,
        {
            entry["path"]: json.dumps(envelope).encode(),
            "assets/restore-me.pdf": payload,
        },
    )

    resp = await _upload_backup(client, a, zip_bytes)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    job_id = body["id"]
    assert body["status"] == DataJobStatus.staged.value
    plan = body["plan"]
    assert plan["source_community_name"] == "Source Guild"
    assert plan["initiatives"][0]["proposed_name"] == "Restored"
    assert plan["initiatives"][0]["entry_counts"] == {"wiki": 1, "file": 1}
    assert plan["asset_count"] == 1
    assert plan["asset_bytes"] == len(payload)

    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == DataJobStatus.queued.value

    await _run_import_worker(monkeypatch, role_session)

    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.done.value, job.get("error")
    result = job["result"]
    assert result["per_tool"]["wiki"]["created"] == 1
    assert result["per_tool"]["file"]["created"] == 1
    # Same guild: the storage key already existed, so the blob deduped.
    assert result["assets_deduped"] == 1
    assert result["assets_restored"] == 0

    restored = (
        await session.exec(select(Initiative).where(Initiative.name == "Restored"))
    ).one()
    assert restored.description == "from backup"
    assert own_switch(restored, Tool.wiki) is True
    assert own_switch(restored, Tool.dashboard) is False  # "disabled" in manifest
    member = (
        await session.exec(
            select(InitiativeMember).where(
                InitiativeMember.initiative_id == restored.id
            )
        )
    ).one()
    assert member.user_id == a.user.id

    group = (
        await session.exec(select(Wiki).where(Wiki.initiative_id == restored.id))
    ).one()
    assert group.name == "Restored Lore"
    file_doc = (
        await session.exec(
            select(File).where(
                File.initiative_id == restored.id,
                File.current_version_id.is_not(None),
            )
        )
    ).one()
    assert file_doc.name == "Handout"
    # The restored file is the file's version 1, typed from its bytes.
    version = file_doc.current_version
    assert version is not None and version.version_number == 1
    assert version.file_url.endswith("/restore-me.pdf")
    assert version.original_filename == "Handout.pdf"
    assert version.file_content_type == "application/pdf"

    # The confirm's include map leaves a tool out.
    entry, envelope = _wiki_entry()
    zip_bytes = _make_backup_zip(
        _minimal_manifest(entries=[entry], name="Skipped"),
        {entry["path"]: json.dumps(envelope).encode()},
    )
    resp = await _upload_backup(client, a, zip_bytes)
    job_id = resp.json()["id"]
    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"include": {"wiki": False}},
    )
    assert confirmed.status_code == 200

    await _run_import_worker(monkeypatch, role_session)
    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.done.value, job.get("error")
    assert job["result"]["per_tool"]["wiki"]["skipped"] == 1
    assert job["result"]["per_tool"]["wiki"]["created"] == 0

    # A backup made while Counters was built in holds counter groups no
    # importer reads now. The rest is restored, and each group is reported as
    # not restored, saying why.
    wiki, wiki_envelope = _wiki_entry()
    group = {
        **wiki,
        "path": "initiatives/1-restored/counter_groups/1-scores.json",
        "tool": "counter_group",
        "type": "initiative-counter-group",
        "title": "Scores",
    }
    zip_bytes = _make_backup_zip(
        _minimal_manifest(entries=[wiki, group], name="Counted"),
        {
            wiki["path"]: json.dumps(wiki_envelope).encode(),
            group["path"]: json.dumps(
                {"type": "initiative-counter-group", "name": "Scores"}
            ).encode(),
        },
    )
    job_id = (await _upload_backup(client, a, zip_bytes)).json()["id"]
    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    assert confirmed.status_code == 200

    await _run_import_worker(monkeypatch, role_session)
    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.done.value, job.get("error")
    entries = {entry["title"]: entry for entry in job["result"]["entries"]}
    assert entries["Restored Lore"]["status"] == "created"
    assert entries["Scores"]["status"] == "skipped"
    assert entries["Scores"]["error"] == "IMPORT_COUNTERS_NOT_RESTORED"

    # An uploaded file that sat in a wiki still sits in it after a restore,
    # under the page it was filed under. The edge names two rows whose ids
    # the archive cannot carry, so it crosses as ``attach_to`` on the file's
    # entry and is written once the deferred pass runs — which is why the
    # file entry can come first.
    payload = b"%PDF-field-notes"
    get_guild_storage(a.guild.id).write(
        "field-notes.pdf", payload, content_type="application/pdf"
    )
    await create_upload(
        session,
        a.guild,
        a.user,
        filename="field-notes.pdf",
        size_bytes=len(payload),
        content_type="application/pdf",
    )

    wiki_path = "initiatives/1-restored/wikis/7-handbook.initiative-wiki.json"
    wiki_envelope = {
        "type": "initiative-wiki",
        "schema_version": 1,
        "name": "Handbook",
        "pages": [{"title": "Rules", "slug": "rules", "content": {}}],
    }
    wiki_entry = {
        "path": wiki_path,
        "tool": "wiki",
        "type": "initiative-wiki",
        "schema_version": 1,
        "entity_id": 7,
        "title": "Handbook",
        "initiative_id": 1,
        "tags": [],
        "properties": [],
        "asset": None,
    }
    file_entry = {
        **_file_entry("field-notes.pdf", entity_id=3, title="Field notes"),
        "attach_to": {"kind": "wiki", "ref": wiki_path, "page": "rules"},
    }
    manifest = _minimal_manifest(entries=[file_entry, wiki_entry], name="Filed")
    manifest["initiatives"][0]["tools"]["wiki"] = "included"
    zip_bytes = _make_backup_zip(
        manifest,
        {
            wiki_path: json.dumps(wiki_envelope).encode(),
            "assets/field-notes.pdf": payload,
        },
    )

    resp = await _upload_backup(client, a, zip_bytes)
    assert resp.status_code == 201, resp.text
    job_id = resp.json()["id"]
    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    assert confirmed.status_code == 200
    await _run_import_worker(monkeypatch, role_session)

    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.done.value, job.get("error")
    assert job["result"]["links_created"] == 1

    restored = (
        await session.exec(select(Initiative).where(Initiative.name == "Filed"))
    ).one()
    wiki = (
        await session.exec(select(Wiki).where(Wiki.initiative_id == restored.id))
    ).one()
    file = (
        await session.exec(
            select(File).where(
                File.initiative_id == restored.id,
                File.current_version_id.is_not(None),
            )
        )
    ).one()
    assert await relationships_service.related_ids(
        session,
        Endpoint(kind=SearchEntityType.file, id=file.id),
        relationship_type=RelationshipType.part_of,
        other_kind=SearchEntityType.wiki,
    ) == [wiki.id]
    rules = (
        await session.exec(select(WikiPage).where(WikiPage.wiki_id == wiki.id))
    ).one()
    assert file_parent(wiki, file.id) == rules.id

    # Each entry applied refreshes the job's row, so a long apply is never
    # taken for a crashed one by the stale sweep.
    monkeypatch.setattr(source_api, "HEARTBEAT_SECONDS", 0)
    beats: list[int] = []
    real_throttled = import_worker.throttled

    def counting(beat):
        async def counted():
            beats.append(1)
            await beat()

        return real_throttled(counted)

    monkeypatch.setattr(import_worker, "throttled", counting)
    entry, envelope = _wiki_entry()
    zip_bytes = _make_backup_zip(
        _minimal_manifest(entries=[entry], name="Touched"),
        {entry["path"]: json.dumps(envelope).encode()},
    )

    job = await _apply_backup(client, a, zip_bytes, monkeypatch, role_session)

    assert job["status"] == DataJobStatus.done.value, job.get("error")
    assert beats


async def test_only_a_sound_backup_from_the_seat_is_staged(
    client, acting_user, session, monkeypatch
):
    """Only the seat uploads a backup, whole or in pieces; an admin or a
    member gets 403. A zip that is invalid, leaves its folder, breaks the
    bundle bounds, has an unsupported schema or release, or names an asset
    with path components gets 400 at upload, and nothing is staged or
    overwritten. An import sent in pieces may be as large as a bundle."""
    from sqlmodel import select

    from app.models.tenant.upload import Upload
    from app.testing.factories import create_upload
    from app.testing.resumable import TUS, upload_metadata

    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    zip_bytes = _make_backup_zip(_minimal_manifest())
    for caller in (admin, member):
        denied = await _upload_backup(client, caller, zip_bytes)
        assert denied.status_code == 403, caller.membership.role
        assert denied.json()["code"] == "IMPORT_SUPERADMIN_REQUIRED"

    refused = await client.post(
        admin.g("/resumable-uploads"),
        headers={
            **admin.headers,
            **TUS,
            "Upload-Length": "10",
            "Upload-Metadata": upload_metadata(purpose="backup", filename="b.zip"),
        },
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == "IMPORT_SUPERADMIN_REQUIRED"

    garbage = await _upload_backup(client, a, b"not a zip at all")
    assert garbage.status_code == 400
    assert garbage.json()["code"] == "IMPORT_ZIP_INVALID"

    traversal = _make_backup_zip(_minimal_manifest(), {"../escape.txt": b"x"})
    escaped = await _upload_backup(client, a, traversal)
    assert escaped.status_code == 400
    assert escaped.json()["code"] == "IMPORT_ZIP_INVALID"

    # A backup is held to the bundle bounds.
    with monkeypatch.context() as bounded:
        bounded.setattr(import_limits, "IMPORT_MAX_BUNDLE_MEMBERS", 1)
        entry, envelope = _wiki_entry()
        bomb = _make_backup_zip(
            _minimal_manifest(entries=[entry]),
            {entry["path"]: json.dumps(envelope).encode()},
        )
        too_many = await _upload_backup(client, a, bomb)
    assert too_many.status_code == 413
    assert too_many.json()["code"] == "IMPORT_TOO_LARGE"

    future = _make_backup_zip({**_minimal_manifest(), "schema_version": 99})
    unsupported = await _upload_backup(client, a, future)
    assert unsupported.status_code == 400
    assert unsupported.json()["code"] == "IMPORT_SCHEMA_VERSION_UNSUPPORTED"

    # An archive from before 0.78 names tools, kinds and references as they
    # were then, so it is refused rather than half restored.
    old = _make_backup_zip({**_minimal_manifest(), "app_version": "0.77.1"})
    too_old = await _upload_backup(client, a, old)
    assert too_old.status_code == 400
    assert too_old.json()["code"] == "IMPORT_ARCHIVE_TOO_OLD"

    # An asset storage_key is both the uploads-row identity and the storage
    # write target, and the backends key by basename. One carrying path
    # components is refused whole, leaving an existing blob of the same
    # basename untouched and creating no second uploads row.
    original = b"%PDF-original"
    get_guild_storage(a.guild.id).write(
        "keep.pdf", original, content_type="application/pdf"
    )
    await create_upload(
        session,
        a.guild,
        a.user,
        filename="keep.pdf",
        size_bytes=len(original),
        content_type="application/pdf",
    )
    manifest = _minimal_manifest(
        assets=[
            {
                "path": "assets/nested/keep.pdf",
                "storage_key": "nested/keep.pdf",
                "original_filename": "keep.pdf",
                "content_type": "application/pdf",
                "size_bytes": len(original),
                "referenced_by": [],
            }
        ],
    )
    nested_key = _make_backup_zip(
        manifest, {"assets/nested/keep.pdf": b"REPLACED-BYTES"}
    )
    resp = await _upload_backup(client, a, nested_key)
    assert resp.status_code == 400
    assert resp.json()["code"] == "IMPORT_ZIP_INVALID"
    # A file entry naming its asset with path components is refused the same.
    nested_entry = _make_backup_zip(
        _minimal_manifest(entries=[_file_entry("nested/keep.pdf")]),
        {"assets/nested/keep.pdf": b"REPLACED-BYTES"},
    )
    resp = await _upload_backup(client, a, nested_entry)
    assert resp.status_code == 400
    assert resp.json()["code"] == "IMPORT_ZIP_INVALID"
    blob = get_guild_storage(a.guild.id).open_readable("keep.pdf")
    assert blob is not None and blob.path.read_bytes() == original
    await route_session_to_guild(session, a.guild.id)
    rows = (await session.exec(select(Upload))).all()
    assert [u.filename for u in rows] == ["keep.pdf"]

    async def create(purpose: str, length: int) -> int:
        response = await client.post(
            a.g("/resumable-uploads"),
            headers={
                **a.headers,
                **TUS,
                "Upload-Length": str(length),
                "Upload-Metadata": upload_metadata(
                    purpose=purpose,
                    filename="import.zip",
                    initiative_id=str(a.initiative.id),
                ),
            },
        )
        return response.status_code

    for purpose in ("backup", "atlassian_export"):
        got = await create(purpose, import_limits.IMPORT_MAX_BACKUP_UPLOAD_BYTES + 1)
        assert got == 201, (purpose, got)
        got = await create(purpose, import_limits.IMPORT_MAX_BUNDLE_BYTES + 1)
        assert got == 413, (purpose, got)

    # The upload is copied to a temporary file up to its cap; one past it is
    # refused with the same answer the transport gives, and nothing is staged.
    monkeypatch.setattr(import_limits, "IMPORT_MAX_BACKUP_UPLOAD_BYTES", 64)
    resp = await _upload_backup(client, a, _make_backup_zip(_minimal_manifest()))
    assert resp.status_code == 413
    assert resp.json()["code"] == "IMPORT_TOO_LARGE"
    jobs = (await client.get(a.g("/data-jobs"), headers=a.headers)).json()["items"]
    assert jobs == []


async def test_a_restored_collection_names_only_who_can_open_a_file_in_it(
    client, acting_user, session, monkeypatch, role_session
):
    """A collection has no sharing: a person its values name who cannot open a
    file in it is taken off it, and nothing is shared with them — least of all
    a file that happens to have the collection's id."""
    from sqlmodel import select

    from app.models.tenant.collection import Collection
    from app.models.tenant.resource_grant import ResourceGrant
    from app.models.tenant.tag import TagValue

    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    b = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    secret = await create_file(session, a.initiative, a.user, name="Secret")
    folder = "initiatives/1-restored"
    file_entry = {
        "path": f"{folder}/files/5-notes.initiative-file.json",
        "tool": "file",
        "type": "initiative-file",
        "schema_version": 1,
        "entity_id": 5,
        "title": "Notes",
        "initiative_id": 1,
        "asset": None,
    }
    collections_entry = {
        "path": f"{folder}/collections.json",
        "tool": "initiative",
        "type": "initiative-collections",
        "schema_version": 1,
        "entity_id": 1,
        "title": "Restored",
        "initiative_id": 1,
        "asset": None,
    }
    collections = {
        "type": "initiative-collections",
        "schema_version": 1,
        "collections": [
            {
                "id": 3,
                "name": "Shelf",
                "file_ids": [5],
                "properties": [
                    {
                        "property_name": "Owner",
                        "property_type": "user_reference",
                        "value_handle": "stranger#4321",
                        "value_name": "Bea",
                    }
                ],
            }
        ],
    }
    file_envelope = {
        "type": "initiative-file",
        "schema_version": 1,
        "file_type": "lexical",
        "name": "Notes",
        "content": _editor_state(),
    }
    manifest = _minimal_manifest(entries=[file_entry, collections_entry])
    manifest["people"] = [
        {"handle": "stranger#4321", "name": "Bea", "comment_count": 0}
    ]
    resp = await _upload_backup(
        client,
        a,
        _make_backup_zip(
            manifest,
            {
                file_entry["path"]: json.dumps(file_envelope).encode(),
                collections_entry["path"]: json.dumps(collections).encode(),
            },
        ),
    )
    assert resp.status_code == 201, resp.text
    job_id = resp.json()["id"]
    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"people_map": {"stranger#4321": b.user.id}},
    )
    assert confirmed.status_code == 200, confirmed.text
    await _run_import_worker(monkeypatch, role_session)
    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.done.value, job.get("error")

    await route_session_to_guild(session, a.guild.id)
    shelf = (
        await session.exec(select(Collection).where(Collection.name == "Shelf"))
    ).one()
    assert shelf.id == secret.id
    assert (
        await session.exec(
            select(TagValue.value_user_id).where(
                TagValue.entity_type == "collection",
                TagValue.entity_id == shelf.id,
            )
        )
    ).all() == [None]
    assert (
        await session.exec(
            select(ResourceGrant).where(ResourceGrant.user_id == b.user.id)
        )
    ).all() == []


async def test_a_backup_restores_its_folders_with_what_is_in_them(
    client, acting_user, session, monkeypatch, role_session
):
    """Each folder comes back inside the one it was in, holding what was in it
    by its tool and id, and two files of one name stay apart in their folders."""
    a = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
    folder = "initiatives/1-restored"

    def entry(path: str, kind: str, tool: str, id: int) -> dict:
        return {
            "path": f"{folder}/{path}",
            "tool": tool,
            "type": kind,
            "schema_version": 1,
            "entity_id": id,
            "title": "Notes",
            "initiative_id": 1,
            "asset": None,
        }

    notes = {
        "type": "initiative-file",
        "schema_version": 1,
        "file_type": "lexical",
        "name": "Notes",
        "content": _editor_state(),
    }
    wiki = {
        "type": "initiative-wiki",
        "schema_version": 1,
        "name": "Notes",
        "pages": [],
    }
    top = {"parent_id": None}
    folders_file = {
        "type": "initiative-folders",
        "schema_version": 1,
        "folders": [
            {**top, "id": 3, "tool": "file", "name": "Plans", "item_ids": [5]},
            {"id": 4, "tool": "file", "parent_id": 3, "name": "2026", "item_ids": [6]},
            {**top, "id": 7, "tool": "wiki", "name": "Guides", "item_ids": [5, 99]},
        ],
    }
    contents = [
        (entry("files/5-notes.json", "initiative-file", "file", 5), notes),
        (entry("files/6-notes.json", "initiative-file", "file", 6), notes),
        (entry("wikis/5-notes.json", "initiative-wiki", "wiki", 5), wiki),
        (entry("folders.json", "initiative-folders", "initiative", 1), folders_file),
    ]
    resp = await _upload_backup(
        client,
        a,
        _make_backup_zip(
            _minimal_manifest(entries=[e for e, _ in contents]),
            {e["path"]: json.dumps(payload).encode() for e, payload in contents},
        ),
    )
    assert resp.status_code == 201, resp.text
    job_id = resp.json()["id"]
    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    assert confirmed.status_code == 200, confirmed.text
    await _run_import_worker(monkeypatch, role_session)
    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.done.value, job.get("error")

    listed = await client.get(a.g("/files"), headers=a.headers)
    files = listed.json()["items"]
    assert [f["name"] for f in files] == ["Notes", "Notes"]
    folders = await client.get(
        a.g("/folders"),
        headers=a.headers,
        params={"initiative_id": files[0]["initiative_id"]},
    )
    placed = {f["name"]: f for f in folders.json()["items"]}
    assert placed["Plans"]["parent_id"] is None
    assert placed["2026"]["parent_id"] == placed["Plans"]["id"]
    guides = placed.pop("Guides")
    assert sorted(f["folder_id"] for f in files) == sorted(
        f["id"] for f in placed.values()
    )
    wikis = await client.get(a.g("/wikis"), headers=a.headers)
    assert [w["folder_id"] for w in wikis.json()["items"]] == [guides["id"]]


async def test_a_backup_sent_in_pieces_needs_no_room_and_is_restored(
    client, acting_user, session, monkeypatch, role_session
):
    """A backup sent in pieces is restored from where it arrived, and one on
    its way needs no room in the community's storage."""
    from sqlmodel import select

    from app.models.tenant.pending_upload import PendingUpload
    from app.services.tenant import attachments
    from app.testing.resumable import send_in_pieces

    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    upload_id = await send_in_pieces(
        client,
        a,
        _make_backup_zip(_minimal_manifest()),
        purpose="backup",
        filename="backup.zip",
    )

    staged = await client.post(
        a.g("/imports/backup"), headers=a.headers, data={"upload_id": upload_id}
    )

    assert staged.status_code == 201, staged.text
    await route_session_to_guild(session, a.guild.id)
    job = await session.get(DataJob, staged.json()["id"])
    assert job.file_ref == f"resumable-{upload_id}"
    assert (await session.exec(select(PendingUpload))).first() is None
    await client.post(
        a.g(f"/imports/jobs/{job.id}/confirm"), headers=a.headers, json={}
    )
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job.id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")

    await guild_administration(session, a.guild, max_storage_bytes=0)

    await send_in_pieces(
        client,
        a,
        _make_backup_zip(_minimal_manifest()),
        purpose="backup",
        filename="backup.zip",
    )

    assert await attachments.get_guild_storage_usage(a.guild.id) == 0


async def test_backup_staged_expiry_and_cancel(client, acting_user, session):
    """A malformed people map is refused; an unconfirmed staged backup
    expires via GC (payload deleted); a staged backup can also be cancelled;
    a cancelled/expired one can't be confirmed."""
    from datetime import datetime, timedelta

    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    entry, envelope = _wiki_entry()
    zip_bytes = _make_backup_zip(
        _minimal_manifest(entries=[entry]),
        {entry["path"]: json.dumps(envelope).encode()},
    )

    staged = await _upload_backup(client, a, zip_bytes)
    job_id = staged.json()["id"]

    bad = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"people_map": {"stranger#4321": "not-an-id"}},
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == "IMPORT_INVALID_PARAMS"

    await route_session_to_guild(session, a.guild.id)
    row = await session.get(DataJob, job_id)
    row.expires_at = datetime.now(UTC) - timedelta(hours=1)
    session.add(row)
    await session.commit()

    # TTL elapsed but GC hasn't swept yet: confirm must refuse and expire the
    # job NOW — a 200 here would queue a job GC silently kills with no
    # notification.
    raced = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    assert raced.status_code == 409
    assert raced.json()["code"] == "IMPORT_NOT_CONFIRMABLE"
    await session.refresh(row)
    assert row.status == DataJobStatus.expired
    assert row.file_ref is None

    # GC stays idempotent over the already-expired row.
    await each_guild([(Scope.PROVISIONED, data_jobs.expire_files)], name="t")
    await session.refresh(row)
    assert row.status == DataJobStatus.expired

    late = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    assert late.status_code == 409
    assert late.json()["code"] == "IMPORT_NOT_CONFIRMABLE"

    second = await _upload_backup(client, a, zip_bytes)
    second_id = second.json()["id"]
    cancelled = await client.delete(
        a.g(f"/imports/jobs/{second_id}"), headers=a.headers
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == DataJobStatus.cancelled.value


async def test_a_backups_files_are_restored_by_their_bytes_within_the_quota(
    client, acting_user, session, monkeypatch, role_session
):
    """The manifest says what each file is; the bytes decide. A file is
    stored as the type it turned out to be, a table of text becomes a
    spreadsheet, and one that is not a file this app holds is left out,
    reported, and the entry that needed it skipped. A file from elsewhere is
    written into storage and registered, however large. An envelope past the
    cap or not JSON fails its own entry. The quota is held to the zip's own
    sizes and then to the bytes actually read, never to the manifest's
    claims."""
    import hashlib
    import zipfile as zipfile_mod
    from pathlib import Path

    from sqlmodel import select

    from app.core.file_types import FileType
    from app.models.platform.guild import Guild
    from app.models.tenant.file import File
    from app.models.tenant.upload import Upload
    from app.schemas.tenant.backup_export import BackupManifest, ManifestAsset
    from app.schemas.tenant.import_job import BackupImportResult
    from app.services.import_engine.backup import _restore_assets
    from app.services.import_engine.contract import ImportEngineError
    from app.services.tenant import attachments

    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    pdf = b"%PDF-1.4 handout"
    program = b"MZ\x90\x00" + b"\x00" * 60
    table = b"name,count\nAria,3\n"

    manifest = _minimal_manifest(
        entries=[
            _file_entry("typed-handout.pdf"),
            _file_entry("typed-tool.exe", entity_id=2, title="Tool"),
            _file_entry("typed-table.csv", entity_id=3, title="Table"),
        ],
        assets=[
            # Claimed as a page; it is a PDF.
            _asset_record(
                "typed-handout.pdf", size_bytes=len(pdf), content_type="text/html"
            ),
            _asset_record(
                "typed-tool.exe",
                size_bytes=len(program),
                content_type="application/x-msdownload",
            ),
            _asset_record(
                "typed-table.csv", size_bytes=len(table), content_type="text/csv"
            ),
        ],
    )
    job = await _apply_backup(
        client,
        a,
        _make_backup_zip(
            manifest,
            {
                "assets/typed-handout.pdf": pdf,
                "assets/typed-tool.exe": program,
                "assets/typed-table.csv": table,
            },
        ),
        monkeypatch,
        role_session,
    )
    assert job["status"] == DataJobStatus.done.value, job.get("error")
    result = job["result"]
    assert result["assets_restored"] == 1
    assert "unsupported_file:typed-tool.exe" in result["warnings"]
    entries = {entry["title"]: entry for entry in result["entries"]}
    assert entries["Handout"]["status"] == "created"
    assert (entries["Tool"]["status"], entries["Tool"]["error"]) == (
        "skipped",
        "IMPORT_ASSET_MISSING",
    )
    assert entries["Table"]["status"] == "created"
    storage = get_guild_storage(a.guild.id)
    assert storage.exists("typed-tool.exe") is False
    assert storage.exists("typed-table.csv") is False

    await route_session_to_guild(session, a.guild.id)
    upload = (
        await session.exec(select(Upload).where(Upload.filename == "typed-handout.pdf"))
    ).one()
    assert upload.content_type == "application/pdf"
    sheet = await session.get(
        File,
        entries["Table"]["detail"]["entity_id"],
        options=[undefer(File.content)],
    )
    assert sheet.file_type == FileType.sheet
    assert sheet.content["sheets"][0]["cells"]

    # A storage key that doesn't exist here: the blob is written into guild
    # storage and an uploads row registered, past what one sent with a
    # request may be.
    payload = b"%PDF-brand-new-blob"
    file_entry = _file_entry("from-elsewhere.pdf", title="Foreign Handout")
    manifest = _minimal_manifest(
        entries=[file_entry],
        assets=[
            _asset_record(
                "from-elsewhere.pdf",
                size_bytes=len(payload),
                original_filename="Foreign Handout.pdf",
            )
        ],
    )
    zip_bytes = _make_backup_zip(manifest, {"assets/from-elsewhere.pdf": payload})
    monkeypatch.setattr(attachments, "MAX_FILE_SIZE", len(payload) - 1)

    resp = await _upload_backup(client, a, zip_bytes)
    job_id = resp.json()["id"]
    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    assert confirmed.status_code == 200, confirmed.text
    await _run_import_worker(monkeypatch, role_session)

    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.done.value, job.get("error")
    assert job["result"]["assets_restored"] == 1
    assert job["result"]["asset_bytes"] == len(payload)

    blob = get_guild_storage(a.guild.id).open_readable("from-elsewhere.pdf")
    assert blob is not None
    assert Path(blob.path).read_bytes() == payload
    upload = (
        await session.exec(
            select(Upload).where(Upload.filename == "from-elsewhere.pdf")
        )
    ).one()
    assert upload.size_bytes == len(payload)
    assert upload.content_type == "application/pdf"
    assert upload.content_hash == hashlib.sha256(payload).hexdigest()

    # Central-directory sizes are declarations too: if a zip's real
    # decompressed output exceeds what the quota pass approved, the restore
    # fails before writing past the approved bound.
    class LyingArchive:
        """Declares 10 bytes in the central directory, emits 100_000."""

        def getinfo(self, name):
            info = zipfile_mod.ZipInfo(name)
            info.file_size = 10
            return info

        def open(self, info):
            return io.BytesIO(b"x" * 100_000)

    manifest = BackupManifest(
        type="initiative-backup",
        schema_version=1,
        app_version="0.78.0-test",
        exported_at="2026-07-15T00:00:00+00:00",
        guild={"id": 1, "name": "g"},
        people=[],
        include_uploads=True,
        initiatives=[],
        entries=[],
        assets=[
            ManifestAsset(
                path="assets/liar.bin",
                storage_key="unit-liar.bin",
                original_filename="liar.bin",
                content_type="application/octet-stream",
                size_bytes=10,
                referenced_by=[],
            )
        ],
        skipped=[],
    )
    result = BackupImportResult()
    with pytest.raises(ImportEngineError) as exc_info:
        await _restore_assets(
            session, LyingArchive(), manifest, a.guild.id, a.user, result
        )
    assert exc_info.value.code == "IMPORT_QUOTA_EXCEEDED"
    assert get_guild_storage(a.guild.id).open_readable("unit-liar.bin") is None

    monkeypatch.setattr(import_limits, "IMPORT_MAX_ENVELOPE_BYTES", 4096)
    good_entry, good_envelope = _wiki_entry()
    big_entry = {
        **good_entry,
        "path": "initiatives/1-restored/wikis/2-big.initiative-wiki.json",
        "title": "Big Lore",
        "entity_id": 2,
    }
    big_envelope = {
        **good_envelope,
        "name": "Big Lore",
        "pages": [
            {"title": f"Member {index}", "slug": f"member-{index}", "position": index}
            for index in range(400)
        ],
    }
    bad_entry = {
        **good_entry,
        "path": "initiatives/1-restored/wikis/3-bad.initiative-wiki.json",
        "title": "Bad Lore",
        "entity_id": 3,
    }
    job = await _apply_backup(
        client,
        a,
        _make_backup_zip(
            _minimal_manifest(entries=[good_entry, big_entry, bad_entry]),
            {
                good_entry["path"]: json.dumps(good_envelope).encode(),
                big_entry["path"]: json.dumps(big_envelope).encode(),
                bad_entry["path"]: b"{corrupt json",
            },
        ),
        monkeypatch,
        role_session,
    )
    assert job["status"] == DataJobStatus.done.value, job.get("error")
    assert job["result"]["per_tool"]["wiki"] == {
        "created": 1,
        "failed": 2,
        "skipped": 0,
    }
    entries = {entry["title"]: entry for entry in job["result"]["entries"]}
    assert entries["Restored Lore"]["status"] == "created"
    assert entries["Bad Lore"]["status"] == "failed"
    assert (entries["Big Lore"]["status"], entries["Big Lore"]["error"]) == (
        "failed",
        "IMPORT_TOO_LARGE",
    )

    # The quota counts the zip's own sizes, not the manifest's size_bytes.
    guild = (await session.exec(select(Guild).where(Guild.id == a.guild.id))).one()
    await guild_administration(session, guild, max_storage_bytes=10_000)

    big_blob = b"x" * 50_000  # actual bytes far over the quota
    manifest = _minimal_manifest(
        assets=[
            _asset_record(
                "liar.bin",
                size_bytes=1,  # understated claim
                content_type="application/octet-stream",
            )
        ]
    )
    zip_bytes = _make_backup_zip(manifest, {"assets/liar.bin": big_blob})

    resp = await _upload_backup(client, a, zip_bytes)
    job_id = resp.json()["id"]
    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    assert confirmed.status_code == 200, confirmed.text
    await _run_import_worker(monkeypatch, role_session)

    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.failed.value
    assert job["error"] == "IMPORT_QUOTA_EXCEEDED"
    # Nothing was written despite the understated claim.
    assert get_guild_storage(a.guild.id).open_readable("liar.bin") is None


# ---------------------------------------------------------------------------
# Posts: an import is a write like any other, held to the same limits
# ---------------------------------------------------------------------------


def _post_envelope(**overrides) -> dict:
    from app.testing import lexical_body

    return {
        "type": "initiative-post",
        "schema_version": 1,
        "name": "Notice",
        "body": lexical_body("Short enough."),
        "tags": [],
        **overrides,
    }


async def test_an_imported_post_is_held_to_the_limits_of_a_written_one(
    client, acting_user, session
):
    """A body over the character limit, or one structurally enormous with
    almost no words, is refused as a normal write refuses it, since accepting
    it would store a post the endpoints refuse to save again. A headline is
    display text, so a long one is trimmed and said rather than failing."""
    from app.schemas.tenant.post import MAX_POST_BODY_BYTES, MAX_POST_TEXT_CHARS
    from app.testing import lexical_body

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await switch_tools(session, a.initiative, {Tool.post: True})

    response = await _import_envelope(
        client,
        a,
        _post_envelope(body=lexical_body("x" * (MAX_POST_TEXT_CHARS + 1))),
        a.initiative.id,
    )
    assert response.status_code == 400

    # Wide rather than wordy: thousands of empty paragraphs carry no text at
    # all, so the character limit lets them straight through.
    empty = {"type": "paragraph", "children": [], "version": 1, "format": ""}
    bloated = {"root": {"type": "root", "children": [empty] * 4000}}
    assert len(json.dumps(bloated).encode("utf-8")) > MAX_POST_BODY_BYTES

    response = await _import_envelope(
        client, a, _post_envelope(body=bloated), a.initiative.id
    )
    assert response.status_code == 400

    response = await _import_envelope(
        client, a, _post_envelope(name="H" * 400), a.initiative.id
    )
    assert response.status_code in (200, 201, 202), response.text
    body = response.json()
    assert len(body["result"]["entity_title"]) <= 255
    assert any("shortened" in w.lower() for w in body["result"]["warnings"])


# ---------------------------------------------------------------------------
# What a project envelope now carries: when things happened, what was said on
# them, and what they point at
# ---------------------------------------------------------------------------


async def test_a_project_envelope_carries_comments_dates_links_and_references(
    client, acting_user, session
):
    """Export a project whose tasks have comments, real creation dates and an
    edge between them; import it somewhere else and find all three: the edge
    resolves, the dates are the source's, and the comment is its author's
    where their handle is a member. A link whose far end is not in the
    envelope is a number in the report, not a refusal. A task's reference to
    a sibling points at the sibling's new copy; one to something outside the
    envelope keeps naming the original in the community it came from, and is
    its title anywhere else."""
    from datetime import datetime

    from sqlmodel import select

    from app.core.relationships import RelationshipType
    from app.core.search import SearchEntityType
    from app.models.tenant.comment import Comment
    from app.models.tenant.project import Project
    from app.models.tenant.task import Task
    from app.services.tenant import relationships as relationships_service
    from app.services.tenant.relationships import Endpoint
    from app.testing.factories import create_comment

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    written_at = datetime(2024, 3, 4, 9, 30, tzinfo=UTC)
    blocker = await create_task(
        session, a.project, title="Pour the footings", created_at=written_at
    )
    blocked = await create_task(session, a.project, title="Raise the frame")
    await create_comment(session, a.user, task=blocker, content="Frost delayed us")
    await relationships_service.create(
        session,
        source=Endpoint(kind=SearchEntityType.task, id=blocked.id),
        relationship_type=RelationshipType.depends_on,
        target=Endpoint(kind=SearchEntityType.task, id=blocker.id),
        created_by=a.user.id,
    )
    await session.commit()

    envelope = await _export_json(
        client, a, "/exports/project", {"ids": [a.project.id]}
    )
    by_title = {task["title"]: task for task in envelope["tasks"]}
    assert by_title["Pour the footings"]["created_at"].startswith("2024-03-04")
    assert by_title["Pour the footings"]["comments"][0]["body"] == "Frost delayed us"
    assert by_title["Raise the frame"]["links"] == [
        {
            "type": "depends_on",
            "target_external_ref": f"task:{blocker.id}",
        }
    ]

    target = await _second_initiative(session, a)
    resp = await _import_envelope(client, a, envelope, target.id)
    assert resp.status_code == 201, resp.text
    result = resp.json()["result"]
    assert result["created"]["comments"] == 1
    assert (result["links_created"], result["links_unresolved"]) == (1, 0)

    project = (
        await session.exec(select(Project).where(Project.initiative_id == target.id))
    ).one()
    tasks = {
        task.title: task
        for task in (
            await session.exec(select(Task).where(Task.project_id == project.id))
        ).all()
    }
    assert tasks["Pour the footings"].created_at == written_at

    comment = (
        await session.exec(
            select(Comment).where(said_on("task", tasks["Pour the footings"].id))
        )
    ).one()
    # The author's handle is a member of the target initiative, so the comment
    # is theirs — nothing is added to what they said.
    assert comment.created_by == a.user.id
    assert comment.content == "Frost delayed us"
    assert comment.imported_author_name is None

    assert await relationships_service.related_ids(
        session,
        Endpoint(kind=SearchEntityType.task, id=tasks["Raise the frame"].id),
        relationship_type=RelationshipType.depends_on,
        other_kind=SearchEntityType.task,
    ) == [tasks["Pour the footings"].id]

    envelope = {
        "type": "initiative-project",
        "schema_version": 1,
        "app_version": "0.78.0-test",
        "exported_at": "2026-07-15T00:00:00+00:00",
        "project": {"name": "Imported Board"},
        "tags": [],
        "task_statuses": [
            {"name": "To Do", "category": "todo", "position": 0, "is_default": True}
        ],
        "property_definitions": [],
        "layouts": [],
        "tasks": [
            {
                "title": "Fit the door",
                "status_name": "To Do",
                "external_ref": "jira:ACME-1",
                "tags": [],
                "assignee_handles": [],
                "checklist": [],
                "properties": [],
                "links": [
                    {"type": "related_to", "target_external_ref": "jira:OTHER-9"}
                ],
            }
        ],
    }
    resp = await _import_envelope(client, a, envelope, a.initiative.id)
    assert resp.status_code == 201, resp.text
    result = resp.json()["result"]
    assert (result["links_created"], result["links_unresolved"]) == (0, 1)

    spec = await create_file(session, a.initiative, a.user, name="Spec")
    fix = await create_task(session, a.project, title="Fix the bug")
    await create_task(
        session,
        a.project,
        title="Ship it",
        description=f"After #task[Fix the bug]({fix.id}), per #file[Spec]({spec.id})",
        # What an edit of just this task kept back is placed the same way.
        recurrence_carry={"description": f"Once #task[Fix the bug]({fix.id})"},
    )

    envelope = await _export_json(
        client, a, "/exports/project", {"ids": [a.project.id]}
    )
    elsewhere = {**envelope, "source_guild_id": a.guild.id + 1000}

    descriptions = []
    for sent in (envelope, elsewhere):
        resp = await _import_envelope(client, a, sent, target.id)
        assert resp.status_code == 201, resp.text
        project_id = resp.json()["result"]["entity_id"]
        tasks = {
            task.title: task
            for task in (
                await session.exec(select(Task).where(Task.project_id == project_id))
            ).all()
        }
        assert (await session.get(Project, project_id)).initiative_id == target.id
        descriptions.append((tasks["Fix the bug"].id, tasks["Ship it"].description))
        assert tasks["Ship it"].recurrence_carry == {
            "description": f"Once #task[Fix the bug]({tasks['Fix the bug'].id})"
        }

    (here_fix, here), (there_fix, there) = descriptions
    assert here == f"After #task[Fix the bug]({here_fix}), per #file[Spec]({spec.id})"
    assert there == f"After #task[Fix the bug]({there_fix}), per Spec"


# ---------------------------------------------------------------------------
# What a backup manifest now says: where an entry is filed, and where the
# bundle should land
# ---------------------------------------------------------------------------


async def test_a_backup_lands_where_it_names_and_adds_to_its_structure(
    client, acting_user, session, monkeypatch, role_session
):
    """A bundle naming ``target_initiative_id`` lands in an initiative
    somebody already runs, creating none and touching nothing about it; one
    naming an initiative the importer cannot reach fails the job. The
    initiative's own shape arrives as it was: its tags that hold a value in
    full,
    roles the target lacks, and people already in the community placed at the
    role the archive names. Applying is additive: a role of the same name is
    the target's answer."""
    from sqlmodel import select

    from app.core.user_display import handle_of
    from app.models.tenant.initiative import (
        Initiative,
        InitiativeMember,
        InitiativeRoleModel,
    )
    from app.models.tenant.tag import Tag
    from app.models.tenant.wiki import Wiki

    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    other = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    target = await _second_initiative(session, a)
    before = len((await session.exec(select(Initiative.id))).all())

    entry, envelope = _wiki_entry()
    manifest = _minimal_manifest(entries=[entry], name="Landed")
    manifest["initiatives"][0]["target_initiative_id"] = target.id
    zip_bytes = _make_backup_zip(
        manifest, {entry["path"]: json.dumps(envelope).encode()}
    )

    resp = await _upload_backup(client, a, zip_bytes)
    assert resp.status_code == 201, resp.text
    job_id = resp.json()["id"]
    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    await _run_import_worker(monkeypatch, role_session)

    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.done.value, job.get("error")
    assert job["result"]["initiatives"][0]["initiative_id"] == target.id

    assert len((await session.exec(select(Initiative.id))).all()) == before
    assert (
        await session.exec(select(Initiative).where(Initiative.name == "Landed"))
    ).one_or_none() is None

    group = (
        await session.exec(select(Wiki).where(Wiki.initiative_id == target.id))
    ).one()
    assert group.name == "Restored Lore"

    # An initiative the importer cannot reach is indistinguishable from one
    # that is not there, and neither is a place to write to.
    entry, envelope = _wiki_entry()
    manifest = _minimal_manifest(entries=[entry])
    manifest["initiatives"][0]["target_initiative_id"] = 10_000_000
    zip_bytes = _make_backup_zip(
        manifest, {entry["path"]: json.dumps(envelope).encode()}
    )

    resp = await _upload_backup(client, a, zip_bytes)
    assert resp.status_code == 201, resp.text
    job_id = resp.json()["id"]
    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    await _run_import_worker(monkeypatch, role_session)

    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.failed.value
    assert job["error"] == "INITIATIVE_NOT_FOUND"

    entry, payload = _structural_entry(
        "initiative-structure",
        {
            "type": "initiative-structure",
            "schema_version": 1,
            # A name every initiative already has.
            "roles": [
                {
                    "name": "member",
                    "display_name": "Renamed By The Archive",
                    "is_manager": True,
                    "permissions": [],
                }
            ],
            "members": [],
        },
    )
    manifest = _minimal_manifest(entries=[entry], initiative_id=a.initiative.id)
    manifest["initiatives"][0]["target_initiative_id"] = a.initiative.id
    zip_bytes = _make_backup_zip(
        manifest, {entry["path"]: json.dumps(payload).encode()}
    )

    job = await _apply_backup(client, a, zip_bytes, monkeypatch, role_session)
    assert job["status"] == DataJobStatus.done.value, job.get("error")

    await route_session_to_guild(session, a.guild.id)
    roles = list(
        await session.exec(
            select(InitiativeRoleModel).where(
                InitiativeRoleModel.initiative_id == a.initiative.id,
                InitiativeRoleModel.name == "member",
            )
        )
    )
    assert len(roles) == 1
    assert roles[0].display_name != "Renamed By The Archive"

    entry, payload = _structural_entry(
        "initiative-properties",
        {
            "type": "initiative-properties",
            "schema_version": 1,
            "properties": [
                {
                    "name": "Region",
                    "type": "select",
                    "position": 0,
                    "color": "#abcdef",
                    "options": [
                        {"id": "n", "label": "North"},
                        {"id": "s", "label": "South"},
                    ],
                }
            ],
        },
    )
    manifest = _minimal_manifest(entries=[entry])
    zip_bytes = _make_backup_zip(
        manifest, {entry["path"]: json.dumps(payload).encode()}
    )

    job = await _apply_backup(client, a, zip_bytes, monkeypatch, role_session)
    assert job["status"] == DataJobStatus.done.value, job.get("error")

    region = (
        await session.exec(
            select(Tag).where(
                Tag.initiative_id == job["result"]["initiatives"][0]["initiative_id"],
                Tag.name == "Region",
            )
        )
    ).one()
    assert [o["label"] for o in region.options] == ["North", "South"]
    assert region.color == "#abcdef"

    handle = handle_of(other.user)

    entry, payload = _structural_entry(
        "initiative-structure",
        {
            "type": "initiative-structure",
            "schema_version": 1,
            "roles": [
                {
                    "name": "lorekeeper",
                    "display_name": "Lorekeeper",
                    "is_manager": False,
                    "override_share_restrictions": False,
                    "position": 5,
                    "permissions": ["create_files"],
                }
            ],
            "members": [{"handle": handle, "role": "lorekeeper"}],
        },
    )
    manifest = _minimal_manifest(entries=[entry], name="Roles")
    zip_bytes = _make_backup_zip(
        manifest, {entry["path"]: json.dumps(payload).encode()}
    )

    job = await _apply_backup(client, a, zip_bytes, monkeypatch, role_session)
    assert job["status"] == DataJobStatus.done.value, job.get("error")

    created = (
        await session.exec(select(Initiative).where(Initiative.name == "Roles"))
    ).one()
    role = (
        await session.exec(
            select(InitiativeRoleModel).where(
                InitiativeRoleModel.initiative_id == created.id,
                InitiativeRoleModel.name == "lorekeeper",
            )
        )
    ).one()
    assert role.display_name == "Lorekeeper"
    member = (
        await session.exec(
            select(InitiativeMember).where(
                InitiativeMember.initiative_id == created.id,
                InitiativeMember.user_id == other.user.id,
            )
        )
    ).one()
    assert member.role_id == role.id


# ---------------------------------------------------------------------------
# Who said what: matching a comment's author to an account here
# ---------------------------------------------------------------------------


def _project_envelope_with_comment(author_handle: str, author_name: str) -> dict:
    """A one-task project whose task carries one comment by somebody else."""
    return {
        "type": "initiative-project",
        "schema_version": 1,
        "app_version": "0.78.0-test",
        "exported_at": "2026-07-15T00:00:00+00:00",
        "project": {"name": "Imported Board"},
        "tags": [],
        "task_statuses": [
            {"name": "To Do", "category": "todo", "position": 0, "is_default": True}
        ],
        "property_definitions": [],
        "layouts": [],
        "tasks": [
            {
                "title": "Fit the door",
                "status_name": "To Do",
                "tags": [],
                "assignee_handles": [],
                "checklist": [],
                "properties": [],
                "comments": [
                    {
                        "author_handle": author_handle,
                        "author_name": author_name,
                        "body": "The frame is out of true",
                        "created_at": "2024-03-04T09:30:00+00:00",
                    }
                ],
            }
        ],
    }


async def test_the_people_step_asks_about_everyone_an_envelope_names(
    client, acting_user, session, monkeypatch, role_session
):
    """An envelope naming people with no match here — as assignees, in a
    user property, as a comment's author or only in a mention — is staged
    with them in its plan, and nothing is written until its creator confirms;
    a guild admin's confirm is refused. An unmapped author keeps their name
    and no account. A mapped person's mentions link to them, a reply is
    restored under its parent comment, and a user property takes the mapped
    member."""
    from sqlmodel import select

    from app.models.tenant.comment import Comment
    from app.models.tenant.project import Project
    from app.models.tenant.tag import TagValue
    from app.models.tenant.task import Task

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    b = await acting_user(guild_role=CommunityRole.member, guild=a.guild)

    # Assignees go through the people step's answer too, so an envelope
    # whose only people are assignees is a question like any other — as
    # every Todoist, TickTick and Vikunja export is.
    envelope = _project_envelope_with_comment("stranger#4321", "Alice Chen")
    envelope["tasks"][0]["comments"] = []
    envelope["tasks"][0]["assignee_handles"] = ["Jordan", "Mel"]
    envelope["tasks"].append(
        {**envelope["tasks"][0], "title": "Hang it", "assignee_handles": ["Mel"]}
    )

    resp = await _import_envelope(client, a, envelope, a.initiative.id)
    assert resp.status_code == 202, resp.text
    job = resp.json()
    assert job["status"] == "staged"
    assert job["plan"]["people"] == [
        {
            "handle": handle,
            "name": None,
            "comment_count": 0,
            "suggested_user_id": None,
        }
        for handle in ("Jordan", "Mel")
    ]
    assert not (
        await session.exec(select(Project).where(Project.name == "Imported Board"))
    ).all()

    # A user-type property on a file names somebody, so it stops to ask.
    envelope = {
        "type": "initiative-file",
        "schema_version": 1,
        "file_type": "url",
        "name": "Spec",
        "content": {"url": "https://example.com"},
        "tags": [],
        "properties": [
            {
                "property_name": "Owner",
                "property_type": "user_reference",
                "value_handle": "Robin",
            }
        ],
    }
    resp = await _import_envelope(client, a, envelope, a.initiative.id)
    assert resp.status_code == 202, resp.text
    job = resp.json()
    assert job["status"] == "staged"
    assert job["plan"]["people"] == [
        {
            "handle": "Robin",
            "name": None,
            "comment_count": 0,
            "suggested_user_id": None,
        }
    ]

    envelope = _project_envelope_with_comment("stranger#4321", "Alice Chen")

    resp = await _import_envelope(client, a, envelope, a.initiative.id)
    assert resp.status_code == 202, resp.text
    job = resp.json()
    assert job["status"] == "staged"
    assert job["plan"]["people"] == [
        {
            "handle": "stranger#4321",
            "name": "Alice Chen",
            "comment_count": 1,
            "suggested_user_id": None,
        }
    ]
    assert not (
        await session.exec(select(Project).where(Project.name == "Imported Board"))
    ).all()

    stolen = await client.post(
        a.g(f"/imports/jobs/{job['id']}/confirm"), headers=admin.headers, json={}
    )
    assert stolen.status_code == 403, stolen.text
    assert stolen.json()["code"] == "IMPORT_PERMISSION_REQUIRED"

    confirm = await client.post(
        a.g(f"/imports/jobs/{job['id']}/confirm"), headers=a.headers, json={}
    )
    assert confirm.status_code == 200, confirm.text
    await _run_import_worker(monkeypatch, role_session)

    comment = (
        await session.exec(
            select(Comment).where(Comment.content == "The frame is out of true")
        )
    ).one()
    # The row names what wrote it, because every guild-content row does...
    assert comment.created_by == a.user.id
    # ...and the name rides beside it, which is what the reader sees.
    assert comment.imported_author_name == "Alice Chen"

    envelope = _project_envelope_with_comment("Robin", "Robin")
    task = envelope["tasks"][0]
    task["title"] = "Hang the door"
    task["description"] = "Ask @Alice Chen first"
    task["mention_handles"] = ["Alice Chen"]
    task["comments"][0]["external_ref"] = "jira-comment:1"
    task["comments"].append(
        {
            "author_handle": "Robin",
            "author_name": "Robin",
            "body": "@Alice Chen agreed, and @Alice too",
            "created_at": "2024-03-05T09:30:00+00:00",
            "reply_to_ref": "jira-comment:1",
            "mention_handles": ["Alice Chen", "Alice"],
        }
    )

    resp = await _import_envelope(client, a, envelope, a.initiative.id)
    assert resp.status_code == 202, resp.text
    job = resp.json()
    assert {p["handle"] for p in job["plan"]["people"]} == {
        "Robin",
        "Alice Chen",
        "Alice",
    }

    confirm = await client.post(
        a.g(f"/imports/jobs/{job['id']}/confirm"),
        headers=a.headers,
        json={"people_map": {"Alice Chen": b.user.id}},
    )
    assert confirm.status_code == 200, confirm.text
    await _run_import_worker(monkeypatch, role_session)

    imported = (
        await session.exec(select(Task).where(Task.title == "Hang the door"))
    ).one()
    assert imported.description == f"Ask @[]({b.user.id}) first"
    comments = {
        c.content: c
        for c in (
            await session.exec(select(Comment).where(said_on("task", imported.id)))
        ).all()
    }
    parent = comments["The frame is out of true"]
    reply = comments[f"@[]({b.user.id}) agreed, and @Alice too"]
    assert reply.parent_comment_id == parent.id
    assert parent.parent_comment_id is None

    # A user-type property — a Reporter — names a person the way an assignee
    # does, so it is asked about the same way, and the answer is what lands.
    envelope = _project_envelope_with_comment("stranger#4321", "Alice Chen")
    envelope["tasks"][0]["title"] = "Oil the hinges"
    envelope["tasks"][0]["comments"] = []
    envelope["property_definitions"] = [
        {"name": "Reporter", "type": "user_reference", "position": 0}
    ]
    # Under the key project exports used before every envelope said
    # ``properties``, which older files still carry.
    del envelope["tasks"][0]["properties"]
    envelope["tasks"][0]["property_values"] = [
        {
            "property_name": "Reporter",
            "property_type": "user_reference",
            "value_handle": "Robin",
        }
    ]

    job = (await _import_envelope(client, a, envelope, a.initiative.id)).json()
    assert job["status"] == "staged", job
    assert [p["handle"] for p in job["plan"]["people"]] == ["Robin"]

    await client.post(
        a.g(f"/imports/jobs/{job['id']}/confirm"),
        headers=a.headers,
        json={"people_map": {"Robin": a.user.id}},
    )
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job['id']}"), headers=a.headers)).json()
    assert done["status"] == "done", done.get("error")

    session.expunge_all()
    task = (
        await session.exec(select(Task).where(Task.title == "Oil the hinges"))
    ).one()
    values = (
        await session.exec(
            select(TagValue).where(
                TagValue.entity_type == "task", TagValue.entity_id == task.id
            )
        )
    ).all()
    assert [v.value_user_id for v in values] == [a.user.id]


async def _import_with_assignees(
    client, a, people_map, monkeypatch, role_session, title
):
    """Import a one-task project, its task ``title``, assigning ``ghost#1111``
    and ``phantom#2222``, with the people step answered by ``people_map``;
    the job's result."""
    envelope = _project_envelope_with_comment("stranger#4321", "Alice Chen")
    envelope["tasks"][0]["title"] = title
    envelope["tasks"][0]["assignee_handles"] = ["ghost#1111", "phantom#2222"]
    resp = await _import_envelope(client, a, envelope, a.initiative.id)
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["id"]
    confirm = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"people_map": people_map},
    )
    assert confirm.status_code == 200, confirm.text
    await _run_import_worker(monkeypatch, role_session)
    job = await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)
    return job.json()["result"]


async def _named_on_the_import(session, a, title):
    """The assignees of the imported task ``title``, and who the imported
    project is shared with at read."""
    from sqlmodel import select

    from app.models.tenant.project import Project
    from app.models.tenant.resource_grant import ResourceGrant
    from app.models.tenant.task import Task, TaskAssignee

    await route_session_to_guild(session, a.guild.id)
    task = (await session.exec(select(Task).where(Task.title == title))).one()
    project = await session.get(Project, task.project_id)
    assignees = set(
        (
            await session.exec(
                select(TaskAssignee.user_id).where(TaskAssignee.task_id == task.id)
            )
        ).all()
    )
    readers = set(
        (
            await session.exec(
                select(ResourceGrant.user_id).where(
                    ResourceGrant.resource_type == "project",
                    ResourceGrant.resource_id == project.id,
                    ResourceGrant.level == "read",
                )
            )
        ).all()
    )
    return assignees, readers


async def test_an_import_places_the_people_it_names_as_far_as_its_importer_may(
    client, acting_user, session, monkeypatch, role_session
):
    """An author handle that is a member of the target initiative is matched
    without a confirm. A manager's import adds the people it assigns to the
    initiative and shares the project with them; a member's import shares it
    only with people already in the initiative and reports the rest as
    unmatched."""
    from sqlmodel import select

    from app.core.user_display import handle_of
    from app.models.tenant.comment import Comment
    from app.models.tenant.initiative import InitiativeMember

    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await grant_role_permission(session, manager.initiative, "create_projects")
    a = await acting_user(
        guild_role=CommunityRole.member,
        guild=manager.guild,
        initiative=manager.initiative,
        initiative_role="member",
    )
    inside = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    outside = await acting_user(guild_role=CommunityRole.member, guild=a.guild)

    envelope = _project_envelope_with_comment(handle_of(inside.user), "Someone Else")
    resp = await _import_envelope(client, manager, envelope, manager.initiative.id)
    assert resp.status_code == 201, resp.text
    comment = (
        await session.exec(
            select(Comment).where(Comment.content == "The frame is out of true")
        )
    ).one()
    assert comment.created_by == inside.user.id
    assert comment.imported_author_name is None

    people_map = {"ghost#1111": inside.user.id, "phantom#2222": outside.user.id}
    result = await _import_with_assignees(
        client, a, people_map, monkeypatch, role_session, "Hang the door"
    )
    assignees, readers = await _named_on_the_import(session, a, "Hang the door")
    assert assignees == readers == {inside.user.id}
    assert result["unmatched_handles"] == ["phantom#2222"]

    result = await _import_with_assignees(
        client, manager, people_map, monkeypatch, role_session, "Oil the hinges"
    )
    assignees, readers = await _named_on_the_import(session, manager, "Oil the hinges")
    assert assignees == readers == {inside.user.id, outside.user.id}
    assert result["unmatched_handles"] == []
    joined = (
        await session.exec(
            select(InitiativeMember).where(
                InitiativeMember.initiative_id == manager.initiative.id,
                InitiativeMember.user_id == outside.user.id,
            )
        )
    ).one()
    assert joined.role_id is not None


async def test_a_backups_people_are_suggested_checked_and_held_to_the_seat(
    client, acting_user, session, monkeypatch, role_session
):
    """A backup's plan lists everyone its manifest names and suggests exact
    handle matches. A confirm mapping a handle to somebody outside the
    community gives them no authorship. A restore whose importer no longer
    holds the seat when it applies fails."""
    from sqlmodel import select

    from app.core.user_display import handle_of
    from app.models.tenant.comment import Comment

    outsider = await acting_user(guild_role=CommunityRole.member)
    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    entry, envelope = _wiki_entry()
    manifest = _minimal_manifest(entries=[entry])
    manifest["people"] = [
        {"handle": handle_of(a.user), "name": "The Importer", "comment_count": 4},
        {"handle": "stranger#4321", "name": "Alice Chen", "comment_count": 1},
    ]
    zip_bytes = _make_backup_zip(
        manifest, {entry["path"]: json.dumps(envelope).encode()}
    )

    resp = await _upload_backup(client, a, zip_bytes)
    assert resp.status_code == 201, resp.text
    people = resp.json()["plan"]["people"]
    by_handle = {person["handle"]: person for person in people}

    # A member of this guild, by exact handle — offered as the answer.
    assert by_handle[handle_of(a.user)]["suggested_user_id"] == a.user.id
    assert by_handle[handle_of(a.user)]["comment_count"] == 4
    # A name nobody here answers to is left for a person to decide.
    assert by_handle["stranger#4321"]["suggested_user_id"] is None

    envelope = _project_envelope_with_comment("stranger#4321", "Alice Chen")
    entry = {
        "path": "initiatives/1-restored/projects/1-board.initiative-project.json",
        "tool": "project",
        "type": "initiative-project",
        "schema_version": 1,
        "entity_id": 1,
        "title": "Imported Board",
        "initiative_id": 1,
        "tags": [],
        "properties": [],
        "asset": None,
    }
    manifest = _minimal_manifest(entries=[entry])
    zip_bytes = _make_backup_zip(
        manifest, {entry["path"]: json.dumps(envelope).encode()}
    )

    resp = await _upload_backup(client, a, zip_bytes)
    job_id = resp.json()["id"]
    # An account in a different guild entirely — the map names them anyway.
    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"people_map": {"stranger#4321": outsider.user.id}},
    )
    await _run_import_worker(monkeypatch, role_session)

    comment = (
        await session.exec(
            select(Comment).where(Comment.content == "The frame is out of true")
        )
    ).one()
    assert comment.created_by != outsider.user.id
    assert comment.imported_author_name == "Alice Chen"

    entry, envelope = _wiki_entry()
    zip_bytes = _make_backup_zip(
        _minimal_manifest(entries=[entry]),
        {entry["path"]: json.dumps(envelope).encode()},
    )
    resp = await _upload_backup(client, a, zip_bytes)
    job_id = resp.json()["id"]
    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    assert confirmed.status_code == 200, confirmed.text

    a.membership.role = CommunityRole.member
    session.add(a.membership)
    await session.commit()

    await _run_import_worker(monkeypatch, role_session)
    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.failed.value
    assert job["error"] == "IMPORT_SUPERADMIN_REQUIRED"


def _mention_node(name: str, user_id: int | None) -> dict:
    return {
        "type": "mention",
        "version": 1,
        "mentionName": name,
        "mentionUserId": user_id,
        "text": name,
    }


def _editor_state(*inline: dict) -> dict:
    return {
        "root": {
            "type": "root",
            "children": [{"type": "paragraph", "children": list(inline)}],
        }
    }


def _mentions_in(content: dict) -> list[dict]:
    return [
        node
        for node in content["root"]["children"][0]["children"]
        if node.get("type") == "mention"
    ]


async def test_a_mention_crosses_by_handle_and_links_to_whoever_is_placed(
    client, acting_user, session, monkeypatch, role_session
):
    """A mention names an account by id, and an id means nothing where a
    backup is restored. So the backup names the person by handle — in a task's
    description, a comment, a file, a post and a wiki page — lists them for
    the people step, and the restore links each mention to whoever that step
    says the handle is here: another account entirely, in this test, which is
    what a restore into a community where the id is somebody else looks like.
    """
    from sqlmodel import select

    from app.api.v1.tenant_endpoints.exports_test import (
        _all_tools_enabled,
        _export,
        _rendered_zip,
    )
    from app.core.user_display import handle_of
    from app.models.tenant.comment import Comment
    from app.models.tenant.file import File
    from app.models.tenant.post import Post
    from app.models.tenant.project import Project
    from app.models.tenant.task import Task
    from app.models.tenant.wiki import Wiki, WikiPage
    from app.testing.factories import (
        create_comment,
        create_post,
        create_wiki,
        create_wiki_page,
    )

    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    b = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    c = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    await _all_tools_enabled(session, a.initiative)
    handle = handle_of(b.user)
    said = _editor_state(
        {"type": "text", "text": "Ask "}, _mention_node("Bea", b.user.id)
    )

    task = await create_task(
        session,
        a.project,
        title="Hang the door",
        description=f"Ask @[Bea]({b.user.id})",
    )
    await create_comment(
        session, a.user, task=task, content=f"@[Bea]({b.user.id}) agreed"
    )
    await create_file(session, a.initiative, a.user, name="Plan", content=said)
    await create_post(session, a.initiative, a.user, name="Notice", body=said)
    wiki = await create_wiki(session, a.initiative, a.user, name="Handbook")
    await create_wiki_page(session, wiki, a.user, title="Start", content=said)

    resp = await _export(client, a, "initiative", initiative_id=a.initiative.id)
    archive = await _rendered_zip(client, a, monkeypatch, role_session, resp)
    manifest = json.loads(archive.read("manifest.json"))
    assert handle in [person["handle"] for person in manifest["people"]]
    for name in archive.namelist():
        if name.endswith(".json") and name != "manifest.json":
            text = archive.read(name).decode()
            # Nothing in the archive names the account by its id any more.
            assert f"]({b.user.id})" not in text, name
            assert f'"mentionUserId": {b.user.id}' not in text, name

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as rezipped:
        for name in archive.namelist():
            rezipped.writestr(name, archive.read(name))
    upload = await _upload_backup(client, a, buffer.getvalue())
    assert upload.status_code == 201, upload.text
    job_id = upload.json()["id"]
    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"people_map": {handle: c.user.id}},
    )
    assert confirmed.status_code == 200, confirmed.text
    await _run_import_worker(monkeypatch, role_session)
    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.done.value, job.get("error")
    restored = job["result"]["initiatives"][0]["initiative_id"]

    project = (
        await session.exec(select(Project).where(Project.initiative_id == restored))
    ).one()
    restored_task = (
        await session.exec(select(Task).where(Task.project_id == project.id))
    ).one()
    assert restored_task.description == f"Ask @[]({c.user.id})"
    comment = (
        await session.exec(select(Comment).where(said_on("task", restored_task.id)))
    ).one()
    assert comment.content == f"@[]({c.user.id}) agreed"

    file = (
        await session.exec(
            select(File)
            .where(File.initiative_id == restored)
            .options(undefer(File.content))
        )
    ).one()
    post = (
        await session.exec(select(Post).where(Post.initiative_id == restored))
    ).one()
    restored_wiki = (
        await session.exec(select(Wiki).where(Wiki.initiative_id == restored))
    ).one()
    page = (
        await session.exec(select(WikiPage).where(WikiPage.wiki_id == restored_wiki.id))
    ).one()
    for content in (file.content, post.body, page.content):
        [mention] = _mentions_in(content)
        assert mention["mentionUserId"] == c.user.id
        assert (mention["mentionName"], mention["text"]) == ("", "")
        assert "mentionHandle" not in mention

    # The single-file export writes the same handle a backup does, and
    # importing it links the mention to the member who answers to that handle
    # with no question asked, because the match is exact. The exported file
    # itself is left as it was.
    target = await _second_initiative(session, a)
    said = _editor_state(_mention_node("Me", a.user.id))
    source = await create_file(
        session, a.initiative, a.user, name="Notes", content=said
    )

    envelope = await _export_json(client, a, "/exports/file", {"ids": [source.id]})
    assert envelope["mention_handles"] == [handle_of(a.user)]
    [exported] = _mentions_in(envelope["content"])
    assert exported["mentionUserId"] is None
    assert exported["mentionHandle"] == handle_of(a.user)

    resp = await _import_envelope(client, a, envelope, target.id)
    assert resp.status_code == 201, resp.text

    imported = (
        await session.exec(
            select(File)
            .where(File.initiative_id == target.id, File.name == "Notes")
            .options(undefer(File.content))
        )
    ).one()
    [mention] = _mentions_in(imported.content)
    assert mention["mentionUserId"] == a.user.id
    assert "mentionHandle" not in mention
    await session.refresh(source, ["content"])
    assert source.content == said

    # A file naming somebody the restore cannot place keeps their name and
    # links to nobody — never to whoever holds the id it had at the source.
    envelope = {
        "type": "initiative-file",
        "schema_version": 1,
        "file_type": "lexical",
        "name": "Minutes",
        "content": _editor_state(
            {**_mention_node("Bea", None), "mentionHandle": "stranger#4321"}
        ),
        "mention_handles": ["stranger#4321"],
    }

    resp = await _import_envelope(client, a, envelope, target.id)
    assert resp.status_code == 202, resp.text
    job = resp.json()
    # Somebody only mentioned is still somebody the step asks about.
    assert [p["handle"] for p in job["plan"]["people"]] == ["stranger#4321"]

    confirm = await client.post(
        a.g(f"/imports/jobs/{job['id']}/confirm"), headers=a.headers, json={}
    )
    assert confirm.status_code == 200, confirm.text
    await _run_import_worker(monkeypatch, role_session)

    file = (
        await session.exec(
            select(File)
            .where(File.initiative_id == target.id, File.name == "Minutes")
            .options(undefer(File.content))
        )
    ).one()
    [mention] = _mentions_in(file.content)
    assert mention["mentionUserId"] is None
    assert mention["mentionName"] == "Bea"
    assert "mentionHandle" not in mention


def _reference_node(entity_type: str, entity_id: int, text: str) -> dict:
    return {
        "type": "entity-mention",
        "version": 1,
        "entityType": entity_type,
        "entityId": entity_id,
        "text": text,
    }


def _chip_node(chip_kind: str, entity_id: int, text: str) -> dict:
    return {
        "type": "smart-chip",
        "version": 1,
        "chipKind": chip_kind,
        "entityId": entity_id,
        "text": text,
    }


async def _referencing_initiative(session, a) -> dict:
    """An initiative whose bodies name each other: a task naming a task, a
    file and a file in another initiative; a comment naming a wiki
    page; a file naming a task, its status, the project's progress and another
    file; a post naming the project; a page naming the post."""
    from app.api.v1.tenant_endpoints.exports_test import _all_tools_enabled
    from app.testing.factories import (
        create_comment,
        create_post,
        create_wiki,
        create_wiki_page,
    )

    await _all_tools_enabled(session, a.initiative)
    elsewhere = await _second_initiative(session, a)
    outside = await create_file(session, elsewhere, a.user, name="Elsewhere")

    fix = await create_task(session, a.project, title="Fix the bug")
    spec = await create_file(session, a.initiative, a.user, name="Spec")
    post = await create_post(
        session,
        a.initiative,
        a.user,
        name="Notice",
        body=_editor_state(_reference_node("project", a.project.id, "Roadmap")),
    )
    wiki = await create_wiki(session, a.initiative, a.user, name="Handbook")
    start = await create_wiki_page(
        session,
        wiki,
        a.user,
        title="Start",
        content=_editor_state(_reference_node("post", post.id, "Notice")),
    )
    await create_file(
        session,
        a.initiative,
        a.user,
        name="Plan",
        content=_editor_state(
            _reference_node("task", fix.id, "Fix the bug"),
            _chip_node("task:status", fix.id, "To do"),
            _chip_node("project:progress", a.project.id, "0 / 2"),
            _reference_node("file", spec.id, "Spec"),
        ),
    )
    ship = await create_task(
        session,
        a.project,
        title="Ship it",
        description=(
            f"After #task[Fix the bug]({fix.id}), per #file[Spec]({spec.id}) "
            f"and #file[Elsewhere]({outside.id})"
        ),
    )
    await create_comment(
        session,
        a.user,
        task=ship,
        content=f"Written up in #wiki-page[Start]({start.id})",
    )
    return {"outside": outside}


async def _restore_referencing_backup(
    client, a, monkeypatch, role_session, *, elsewhere: bool
) -> int:
    """Back the initiative up and restore it into the same community — or, with
    ``elsewhere``, as a backup taken from another community. Returns the
    restored initiative's id."""
    from app.api.v1.tenant_endpoints.exports_test import _export, _rendered_zip

    resp = await _export(client, a, "initiative", initiative_id=a.initiative.id)
    archive = await _rendered_zip(client, a, monkeypatch, role_session, resp)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as rezipped:
        for name in archive.namelist():
            data = archive.read(name)
            if name == "manifest.json" and elsewhere:
                manifest = json.loads(data)
                manifest["guild"]["id"] = a.guild.id + 1000
                data = json.dumps(manifest).encode()
            rezipped.writestr(name, data)
    job = await _apply_backup(client, a, buffer.getvalue(), monkeypatch, role_session)
    assert job["status"] == DataJobStatus.done.value, job.get("error")
    return job["result"]["initiatives"][0]["initiative_id"]


async def _restored(session, initiative_id: int) -> dict:
    """The restored rows the referencing initiative's bodies name, by name."""
    from sqlmodel import select

    from app.models.tenant.comment import Comment
    from app.models.tenant.file import File
    from app.models.tenant.post import Post
    from app.models.tenant.project import Project
    from app.models.tenant.task import Task
    from app.models.tenant.wiki import Wiki, WikiPage

    project = (
        await session.exec(
            select(Project).where(Project.initiative_id == initiative_id)
        )
    ).one()
    tasks = {
        task.title: task
        for task in (
            await session.exec(select(Task).where(Task.project_id == project.id))
        ).all()
    }
    files = {
        file.name: file
        for file in (
            await session.exec(
                select(File)
                .where(File.initiative_id == initiative_id)
                .options(undefer(File.content))
            )
        ).all()
    }
    wiki = (
        await session.exec(select(Wiki).where(Wiki.initiative_id == initiative_id))
    ).one()
    return {
        "project": project,
        "tasks": tasks,
        "layouts": [],
        "files": files,
        "post": (
            await session.exec(select(Post).where(Post.initiative_id == initiative_id))
        ).one(),
        "page": (
            await session.exec(select(WikiPage).where(WikiPage.wiki_id == wiki.id))
        ).one(),
        "comment": (
            await session.exec(
                select(Comment).where(said_on("task", tasks["Ship it"].id))
            )
        ).one(),
    }


def _nodes(content: dict) -> list[dict]:
    return content["root"]["children"][0]["children"]


async def test_a_restored_reference_and_collection_point_at_the_restored_copies(
    client, acting_user, session, monkeypatch, role_session
):
    """A reference names what it points at by id, and a restore makes new
    rows — so the backup carries each reference by the ref it had, and the
    restore points it at the copy that ref became: in a task's description, a
    comment, a file (a mention, a live chip, a ``[[ ]]`` link), a post and
    a wiki page. Restored into the community it came from, a reference to
    something the backup did not carry still names what it named there;
    restored anywhere else, it is its title again. The restored bodies'
    references are edges from the start, as a save's are. A collection comes
    back by the id it had, so two of one name come back as two, each with its
    own files, description, cover, properties, values and layouts."""
    from decimal import Decimal

    from sqlmodel import select

    from app.api.v1.tenant_endpoints.exports_test import _export, _rendered_zip
    from app.core.relationships import RelationshipType
    from app.core.search import SearchEntityType
    from app.models.tenant.collection import Collection, CollectionFile
    from app.models.tenant.file import File
    from app.models.tenant.property import (
        PropertyDefinition,
        PropertyType,
        PropertyValue,
    )
    from app.models.tenant.relationship import EntityRelationship
    from app.models.tenant.tag import Tag
    from app.models.tenant.tool_layout import ToolLayout
    from app.services.import_engine.references import SOURCE_REF
    from app.services.tenant import collections as collections_service
    from app.services.tenant.relationships import Endpoint
    from app.testing import create_collection

    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    scene = await _referencing_initiative(session, a)
    outside = scene["outside"]

    restored_id = await _restore_referencing_backup(
        client, a, monkeypatch, role_session, elsewhere=True
    )
    r = await _restored(session, restored_id)
    fix, ship = r["tasks"]["Fix the bug"], r["tasks"]["Ship it"]
    assert ship.description == (
        f"After #task[Fix the bug]({fix.id}), "
        f"per #file[Spec]({r['files']['Spec'].id}) and Elsewhere"
    )

    sunset = await create_file(session, a.initiative, a.user, name="Sunset")
    dunes = await create_file(session, a.initiative, a.user, name="Dunes")
    shop = await create_collection(
        session,
        a.initiative,
        a.user,
        files=[sunset, dunes],
        name="Photos",
        description="Studio shots",
        cover_file_id=sunset.id,
        shape="catalog",
    )
    price, _rating = (await collections_service.properties_of(session, [shop.id]))[
        shop.id
    ]
    await create_property_value(session, sunset, price, value_number=Decimal("12.50"))
    # Its table shows one of the initiative's tags too.
    shelf = await create_tag(
        session, a.guild, initiative=a.initiative, name="Shelf", type=PropertyType.text
    )
    table = (
        await session.exec(
            select(ToolLayout).where(
                ToolLayout.tool == "collection",
                ToolLayout.tool_id == shop.id,
                ToolLayout.kind == "table",
            )
        )
    ).one()
    table.definition = {
        **table.definition,
        "columns": [*table.definition["columns"], f"tag:{shelf.id}"],
    }
    session.add(table)
    await session.commit()
    await create_collection(session, a.initiative, a.user, files=[dunes], name="Photos")

    resp = await _export(client, a, "initiative", initiative_id=a.initiative.id)
    archive = await _rendered_zip(client, a, monkeypatch, role_session, resp)
    [project_entry] = [
        name for name in archive.namelist() if name.endswith(".initiative-project.json")
    ]
    exported = json.loads(archive.read(project_entry))
    [ship_env] = [t for t in exported["tasks"] if t["title"] == "Ship it"]
    # The archive names what it points at by ref, never by a bare id.
    assert f"#file[Elsewhere](file:{outside.id})" in ship_env["description"]
    assert exported["source_guild_id"] == a.guild.id

    restored_id = await _restore_referencing_backup(
        client, a, monkeypatch, role_session, elsewhere=False
    )
    r = await _restored(session, restored_id)
    fix, ship = r["tasks"]["Fix the bug"], r["tasks"]["Ship it"]
    spec, plan = r["files"]["Spec"], r["files"]["Plan"]

    assert ship.description == (
        f"After #task[Fix the bug]({fix.id}), per #file[Spec]({spec.id}) "
        f"and #file[Elsewhere]({outside.id})"
    )
    assert r["comment"].content == f"Written up in #wiki-page[Start]({r['page'].id})"
    mention, status, progress, link = _nodes(plan.content)
    assert mention["entityId"] == fix.id
    assert status["entityId"] == fix.id
    assert progress["entityId"] == r["project"].id
    assert link["entityId"] == spec.id
    [project_mention] = _nodes(r["post"].body)
    assert project_mention["entityId"] == r["project"].id
    [post_mention] = _nodes(r["page"].content)
    assert post_mention["entityId"] == r["post"].id
    for body in (plan.content, r["post"].body, r["page"].content):
        assert SOURCE_REF not in json.dumps(body)

    async def references(endpoint: Endpoint) -> set[tuple[str, int]]:
        rows = await session.exec(
            select(EntityRelationship).where(
                EntityRelationship.source_node == endpoint.node,
                EntityRelationship.relationship_type
                == RelationshipType.references.value,
                EntityRelationship.removed_at.is_(None),
            )
        )
        return {(row.target_type, row.target_id) for row in rows.all()}

    # The file's edges are its mention, its chips and its ``[[ ]]`` link;
    # a task's come from its description and from what is said on it.
    assert await references(Endpoint(SearchEntityType.file, plan.id)) == {
        ("task", fix.id),
        ("project", r["project"].id),
        ("file", spec.id),
    }
    assert await references(Endpoint(SearchEntityType.task, ship.id)) == {
        ("task", fix.id),
        ("file", spec.id),
        ("file", outside.id),
        ("wiki_page", r["page"].id),
    }
    assert await references(Endpoint(SearchEntityType.wiki_page, r["page"].id)) == {
        ("post", r["post"].id)
    }

    await route_session_to_guild(session, a.guild.id)
    names = {
        file.id: file.name
        for file in (
            await session.exec(select(File).where(File.initiative_id == restored_id))
        ).all()
    }
    collections = (
        await session.exec(
            select(Collection)
            .where(Collection.initiative_id == restored_id)
            .order_by(Collection.id)
        )
    ).all()
    held = (
        await session.exec(
            select(CollectionFile.collection_id, CollectionFile.file_id)
            .where(CollectionFile.initiative_id == restored_id)
            .order_by(CollectionFile.position)
        )
    ).all()
    assert [
        (
            c.name,
            c.description,
            names.get(c.cover_file_id or 0),
            [names[f] for cid, f in held if cid == c.id],
        )
        for c in collections
    ] == [
        ("Photos", "Studio shots", "Sunset", ["Sunset", "Dunes"]),
        ("Photos", None, None, ["Dunes"]),
    ]
    values = (
        await session.exec(
            select(
                PropertyDefinition.name,
                PropertyDefinition.currency,
                PropertyValue.entity_id,
                PropertyValue.value_number,
            )
            .join(PropertyValue, PropertyValue.property_id == PropertyDefinition.id)
            .where(PropertyDefinition.owner == "collection")
            .where(PropertyDefinition.owner_id == collections[0].id)
        )
    ).all()
    assert [(n, c, names[f], v) for n, c, f, v in values] == [
        ("Price", "USD", "Sunset", Decimal("12.50"))
    ]
    # Its layouts come back naming its own properties there.
    restored = {
        defn.name: defn.id
        for defn in (
            await collections_service.properties_of(session, [collections[0].id])
        )[collections[0].id]
    }
    tables = (
        await session.exec(
            select(ToolLayout.definition).where(
                ToolLayout.tool == "collection",
                ToolLayout.tool_id == collections[0].id,
                ToolLayout.kind == "table",
            )
        )
    ).all()
    restored_shelf = (
        await session.exec(
            select(Tag.id).where(Tag.initiative_id == restored_id, Tag.name == "Shelf")
        )
    ).one()
    assert [table["columns"] for table in tables] == [
        [
            "name",
            f"property:{restored['Price']}",
            f"property:{restored['Rating']}",
            "added",
            f"tag:{restored_shelf}",
        ]
    ]


async def _import_archive(client, actor, zip_bytes, initiative_id, envelope_type=None):
    data = {"initiative_id": str(initiative_id)}
    if envelope_type is not None:
        data["envelope_type"] = envelope_type
    return await client.post(
        actor.g("/imports/envelope/archive"),
        headers=actor.headers,
        files={"file": ("export.zip", zip_bytes, "application/zip")},
        data=data,
    )


async def test_a_wiki_zip_imports_back_with_its_settings_and_its_filed_files(
    client, acting_user, session
):
    """A wiki zip imports as the wiki, its settings, its pages and its
    template page. Imported into another community, its filed files are
    recreated, joined to the wiki under the page each was filed under. A zip
    from another tool, or without an export, is refused."""
    from sqlmodel import select

    from app.api.v1.tenant_endpoints.exports_test import (
        _all_tools_enabled,
        _wiki_with_filed_files,
    )
    from app.core.file_types import FileType
    from app.models.tenant.file import File
    from app.models.tenant.wiki import (
        Wiki,
        WikiPage,
        WikiPageOrder,
        WikiReadingWidth,
    )
    from app.services.tenant.wikis import file_parent, linked_files
    from app.testing.factories import create_wiki, create_wiki_page

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    await _all_tools_enabled(session, a.initiative)

    def zipped(**members: str) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for name, content in members.items():
                archive.writestr(name, content)
        return buffer.getvalue()

    contact = json.dumps(
        {"type": "initiative-contact", "schema_version": 1, "name": "Q"}
    )
    wrong = await _import_archive(
        client, a, zipped(**{"q.json": contact}), a.initiative.id, "initiative-wiki"
    )
    assert wrong.status_code == 400
    assert wrong.json()["code"] == "IMPORT_WRONG_TOOL"

    empty = await _import_archive(
        client, a, zipped(**{"readme.txt": "hi"}), a.initiative.id
    )
    assert empty.status_code == 400
    assert empty.json()["code"] == "IMPORT_ARCHIVE_NO_ENVELOPE"

    target = await _second_initiative(session, a)
    settings = {
        "page_order": WikiPageOrder.title,
        "contents_depth": 2,
        "show_connections": False,
        "show_updated_at": False,
        "reading_width": WikiReadingWidth.comfortable,
        "accent_color": "#336699",
        "theme": {
            "name": "Ours",
            "colors": ThemeColors.model_validate(
                {
                    "primary": "#1e3a5f",
                    "secondary": "#7f1d1d",
                    "accent": "#a16207",
                }
            ).model_dump(),
            "fonts": {"heading": "Georgia", "body": "Georgia"},
        },
    }
    wiki = await create_wiki(session, a.initiative, a.user, name="Guide", **settings)
    start = await create_wiki_page(session, wiki, a.user, title="Start")
    wiki.template_page_id = start.id
    session.add(wiki)
    await session.commit()

    exported = await client.get(
        a.g("/exports/wiki"),
        headers=a.headers,
        params={"ids": [wiki.id], "format": "json"},
    )
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"] == "application/zip"

    resp = await _import_archive(
        client, a, exported.content, target.id, "initiative-wiki"
    )
    assert resp.status_code == 201, resp.text
    restored = (
        await session.exec(select(Wiki).where(Wiki.initiative_id == target.id))
    ).one()
    pages = (
        await session.exec(select(WikiPage).where(WikiPage.wiki_id == restored.id))
    ).all()
    assert [page.title for page in pages] == ["Start"]
    assert {field: getattr(restored, field) for field in settings} == settings
    assert restored.template_page_id == pages[0].id

    wiki = await _wiki_with_filed_files(session, a, acting_user)
    exported = await client.get(
        a.g("/exports/wiki"),
        headers=a.headers,
        params={"ids": [wiki.id], "format": "json"},
    )
    assert exported.status_code == 200, exported.text

    b = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    await _all_tools_enabled(session, b.initiative)
    resp = await _import_archive(
        client, b, exported.content, b.initiative.id, "initiative-wiki"
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["result"]["created"]["files"] == 3

    await route_session_to_guild(session, b.guild.id)
    restored = (
        await session.exec(select(Wiki).where(Wiki.initiative_id == b.initiative.id))
    ).one()
    filed = {file.name: file for file in await linked_files(session, restored.id)}
    assert set(filed) == {"Session notes", "Loot", "Handout"}
    assert filed["Loot"].file_type == FileType.sheet
    handout = filed["Handout"]
    assert handout.file_type == FileType.pdf
    # The upload is the file's version 1, typed from its bytes.
    version = handout.current_version
    assert version is not None and version.version_number == 1
    assert version.file_url == f"/uploads/{b.guild.id}/handout-key.pdf"
    assert version.file_content_type == "application/pdf"
    assert get_guild_storage(b.guild.id).exists("handout-key.pdf")
    rules = (
        await session.exec(
            select(WikiPage).where(
                WikiPage.wiki_id == restored.id, WikiPage.title == "Rules"
            )
        )
    ).one()
    assert file_parent(restored, handout.id) == rules.id
    assert (
        await session.exec(select(File).where(File.initiative_id == b.initiative.id))
    ).all()


# ---------------------------------------------------------------------------
# An initiative's own shape: property definitions, roles and members
# ---------------------------------------------------------------------------


def _structural_entry(type_: str, payload: dict, initiative_id=1):
    """One of the two files describing the initiative rather than its content."""
    name = type_.removeprefix("initiative-")
    entry = {
        "path": f"initiatives/1-restored/{name}.json",
        "tool": "initiative",
        "type": type_,
        "schema_version": 1,
        "entity_id": initiative_id,
        "title": "Restored",
        "initiative_id": initiative_id,
        "tags": [],
        "properties": [],
        "asset": None,
    }
    return entry, payload


# ---------------------------------------------------------------------------
# Atlassian connect
# ---------------------------------------------------------------------------


def _atlassian_site(*, jira_status=200, confluence_status=200):
    """Stub one Atlassian site for the endpoint's egress."""
    import httpx2

    async def fake_request(method, url, *, headers=None, json=None, timeout=None, **kw):
        if "/rest/api/3/project/search" in url:
            if jira_status != 200:
                return httpx2.Response(jira_status, json={})
            return httpx2.Response(
                200, json={"values": [{"id": "1", "key": "ACME", "name": "Acme"}]}
            )
        if "/rest/api/3/search/approximate-count" in url:
            return httpx2.Response(200, json={"count": 12})
        if "/wiki/api/v2/spaces" in url:
            if confluence_status != 200:
                return httpx2.Response(confluence_status, json={})
            return httpx2.Response(
                200, json={"results": [{"id": "9", "key": "DOCS", "name": "Docs"}]}
            )
        if "/wiki/rest/api/search" in url:
            return httpx2.Response(200, json={"totalSize": 4})
        return httpx2.Response(404, json={})

    return fake_request


async def _connect(client, actor, **overrides):
    body = {
        "site_url": "https://acme.atlassian.net",
        "email": "someone@example.com",
        "api_token": "shhh",
        **overrides,
    }
    return await client.post(
        actor.g("/imports/atlassian/connect"), headers=actor.headers, json=body
    )


async def test_an_atlassian_connect_or_start_refuses_what_it_can_up_front(
    client, acting_user, session, monkeypatch
):
    """The connect proves the token and lists what the site holds, keeping
    nothing. A rejected token, an http address, an empty selection, a
    malformed key and a switched-off tool are refused before any import
    starts, and so is a malformed list of unticked properties at the
    confirm. Two imports of one site are two jobs."""
    from app.services.import_engine import source_api

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )

    monkeypatch.setattr(source_api, "request_public_target", _atlassian_site())
    resp = await _connect(client, a)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["site_url"] == "https://acme.atlassian.net"
    assert body["jira"]["available"] is True
    assert [(p["key"], p["issue_count"]) for p in body["jira"]["projects"]] == [
        ("ACME", 12)
    ]
    assert [(s["key"], s["page_count"]) for s in body["confluence"]["spaces"]] == [
        ("DOCS", 4)
    ]
    # The connect returns no token and no credential id: the token is sent
    # again with the request that starts an import.
    assert "shhh" not in resp.text
    assert "credential_id" not in body

    monkeypatch.setattr(
        source_api, "request_public_target", _atlassian_site(jira_status=401)
    )
    resp = await _connect(client, a)
    assert resp.status_code == 400
    assert resp.json()["code"] == "IMPORT_SOURCE_AUTH"

    async def never_called(*args, **kw):  # pragma: no cover - must not run
        raise AssertionError("no request should be made for a refused address")

    # An http address is refused before any request is sent.
    monkeypatch.setattr(source_api, "request_public_target", never_called)
    resp = await _connect(client, a, site_url="http://acme.atlassian.net")
    assert resp.status_code == 400
    assert resp.json()["code"] == "IMPORT_SOURCE_UNREACHABLE"

    nothing = await _start_confluence(client, a, initiative_id=a.initiative.id, keys=())
    assert nothing.status_code == 400
    assert nothing.json()["code"] == "IMPORT_SOURCE_NOTHING_SELECTED"
    bad_key = await _start_confluence(
        client, a, initiative_id=a.initiative.id, keys=("DOCS/../x",)
    )
    assert bad_key.status_code == 422

    monkeypatch.setattr(source_api, "request_public_target", _jira_site())
    nothing = await _start_jira(client, a, initiative_id=a.initiative.id, keys=())
    assert nothing.status_code == 400
    assert nothing.json()["code"] == "IMPORT_SOURCE_NOTHING_SELECTED"
    # A project key must be shaped like a Jira key: it is used in a URL path
    # and a JQL clause.
    malformed = await _start_jira(
        client,
        a,
        initiative_id=a.initiative.id,
        keys=('ACME" OR project = "X',),
    )
    assert malformed.status_code == 422

    target = await _second_initiative(session, a, tools={Tool.project: False})
    disabled = await _start_jira(client, a, initiative_id=target.id)
    assert disabled.status_code == 400
    assert disabled.json()["code"] == "IMPORT_TOOL_DISABLED"

    first = await _start_jira(client, a, initiative_id=a.initiative.id)
    assert first.status_code == 202, first.text
    # Each job carries its own secret, so a second import of the same site is
    # a second job.
    second = await _start_jira(client, a, initiative_id=a.initiative.id)
    assert second.status_code == 202, second.text
    assert second.json()["id"] != first.json()["id"]

    job = await create_import_job(
        session,
        a.guild,
        a.user,
        source="atlassian",
        params={},
        status=DataJobStatus.staged,
        file_ref="imports/x.zip",
    )
    for bad in ("Priority", [1, 2], [""], ["x" * 256], ["p"] * 501):
        resp = await client.post(
            a.g(f"/imports/jobs/{job.id}/confirm"),
            headers=a.headers,
            json={"exclude_properties": bad},
        )
        assert resp.status_code == 400, (bad, resp.text)
        assert resp.json()["code"] == "IMPORT_INVALID_PARAMS", bad


# ---------------------------------------------------------------------------
# A Jira import as a job: start → fetch → review → apply
# ---------------------------------------------------------------------------


_JIRA_STATUSES = [
    {
        "name": "Story",
        "statuses": [
            {"id": "1", "name": "To Do", "statusCategory": {"key": "new"}},
            {"id": "2", "name": "Done", "statusCategory": {"key": "done"}},
        ],
    }
]


def _jira_site(
    *, issues=None, locked=(), on_request=None, catalog=None, boards=None, files=None
):
    """Stub a site that answers both a connect and a fetch.

    ``locked`` names projects the token cannot read; ``on_request`` sees every
    URL before it is answered, which is how a test reaches into the middle of
    a fetch. ``catalog`` is the site's field list and ``boards`` maps a board
    id to its name.
    """
    import httpx2

    probe = _atlassian_site()
    requested: list[str] = []

    async def fake_request(method, url, *, headers=None, json=None, timeout=None, **kw):
        requested.append(url)
        if on_request is not None:
            await on_request(url)
        if any(f"/rest/api/3/project/{key}" in url for key in locked):
            return httpx2.Response(403, json={})
        if "/rest/api/3/project/search" in url:
            return await probe(method, url, headers=headers, json=json)
        if url.endswith("/statuses"):
            return httpx2.Response(200, json=_JIRA_STATUSES)
        if "/rest/api/3/project/" in url:
            key = url.rsplit("/", 1)[-1]
            return httpx2.Response(200, json={"key": key, "name": f"{key} Board"})
        if "/rest/api/3/search/jql" in url:
            return httpx2.Response(200, json={"issues": issues or []})
        if "/rest/agile/1.0/board?" in url:
            return httpx2.Response(404, json={})
        if "/attachment/content/" in url and files:
            attachment_id = url.split("/attachment/content/")[1].split("?")[0]
            if attachment_id in files:
                return await answered(
                    method, url, httpx2.Response(200, content=files[attachment_id]), kw
                )
        if url.endswith("/rest/api/3/field") and catalog is not None:
            return httpx2.Response(200, json=catalog)
        if "/rest/agile/1.0/board/" in url and boards:
            board_id = int(url.rsplit("/", 1)[-1])
            if board_id in boards:
                return httpx2.Response(
                    200, json={"id": board_id, "name": boards[board_id]}
                )
        return await probe(method, url, headers=headers, json=json)

    fake_request.requested = requested  # type: ignore[attr-defined]
    return fake_request


def _jira_issue(key, summary, status="To Do", assignee=None):
    fields = {"summary": summary, "status": {"name": status}}
    if assignee:
        fields["assignee"] = {"displayName": assignee}
    return {"key": key, "fields": fields}


async def _start_jira(client, actor, *, initiative_id, keys=("ACME",), **overrides):
    body = {
        "site_url": "https://acme.atlassian.net",
        "email": "someone@example.com",
        "api_token": "shhh",
        "initiative_id": initiative_id,
        "project_keys": list(keys),
        **overrides,
    }
    return await client.post(
        actor.g("/imports/atlassian/import"), headers=actor.headers, json=body
    )


async def _job_secret(session, guild_id, job_id):
    """The secret still on a job row, read as the system engine."""
    from app.db.session import set_rls_context

    session.expunge_all()
    await set_rls_context(session, SystemGuild(guild_id))
    job = await session.get(DataJob, job_id)
    return None if job is None else job.secret_encrypted


async def test_a_jira_import_fetches_reviews_and_applies_or_stops(
    client, acting_user, session, monkeypatch, role_session
):
    """The fetch reads the site into a bundle and stages it for review with
    nothing written and the credential dropped; the review names the people
    and the counts; the confirm files the project into the chosen
    initiative. Issue links arrive as edges, with a link outside the
    selection counted. Comments land on their task under whoever the people
    step names, and a role-restricted comment stays behind. A site that
    refuses every project fails the job with a notification and drops the
    token; a cancel stops the fetch before the next project."""
    from sqlmodel import select

    from app.models.platform.notification import Notification, NotificationType
    from app.models.tenant.comment import Comment
    from app.models.tenant.project import Project
    from app.models.tenant.relationship import EntityRelationship
    from app.models.tenant.task import Task
    from app.services.import_engine import source_api

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )

    # Runs first: _job_secret routes ``session`` as the system engine, whose
    # guild role cannot read the notifications table.
    monkeypatch.setattr(
        source_api, "request_public_target", _jira_site(locked=("ACME",))
    )
    job_id = (await _start_jira(client, a, initiative_id=a.initiative.id)).json()["id"]

    await _run_import_worker(monkeypatch, role_session)

    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.failed.value
    assert job["error"] == "IMPORT_SOURCE_UNREACHABLE"
    await drain_notices()
    failed = [
        n
        for n in (
            await session.exec(
                select(Notification).where(Notification.user_id == a.user.id)
            )
        ).all()
        if n.type == NotificationType.import_failed
    ]
    assert [n.data["import_job_id"] for n in failed] == [job_id]
    assert await _job_secret(session, a.guild.id, job["id"]) is None

    site = _jira_site(
        issues=[
            _jira_issue("ACME-1", "Wire the thing", assignee="Pat Smith"),
            _jira_issue("ACME-2", "Ship the thing", status="Done"),
        ]
    )
    monkeypatch.setattr(source_api, "request_public_target", site)
    resp = await _start_jira(client, a, initiative_id=a.initiative.id)
    assert resp.status_code == 202, resp.text
    job = resp.json()
    assert job["status"] == DataJobStatus.queued.value
    assert job["source"] == "atlassian"
    assert job["params"]["jira_projects"] == ["ACME"]
    assert job["params"]["site_url"] == "https://acme.atlassian.net"
    assert "shhh" not in resp.text

    await _run_import_worker(monkeypatch, role_session)
    staged = (
        await client.get(a.g(f"/data-jobs/{job['id']}"), headers=a.headers)
    ).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    plan = staged["plan"]
    assert plan["atlassian"]["projects"] == 1
    assert plan["atlassian"]["tasks"] == 2
    assert plan["atlassian"]["unreadable_projects"] == []
    assert plan["initiatives"][0]["target_initiative_id"] == a.initiative.id
    assert [p["handle"] for p in plan["people"]] == ["Pat Smith"]

    # Fetched, not applied: no project yet, and the token is already gone.
    assert (
        await session.exec(select(Project).where(Project.name == "ACME Board"))
    ).one_or_none() is None
    assert await _job_secret(session, a.guild.id, job["id"]) is None

    confirmed = await client.post(
        a.g(f"/imports/jobs/{job['id']}/confirm"), headers=a.headers, json={}
    )
    assert confirmed.status_code == 200, confirmed.text
    await _run_import_worker(monkeypatch, role_session)

    done = (await client.get(a.g(f"/data-jobs/{job['id']}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")
    assert done["result"]["initiatives"][0]["initiative_id"] == a.initiative.id

    session.expunge_all()
    project = (
        await session.exec(select(Project).where(Project.name == "ACME Board"))
    ).one()
    assert project.initiative_id == a.initiative.id
    titles = {
        t.title
        for t in (
            await session.exec(select(Task).where(Task.project_id == project.id))
        ).all()
    }
    assert titles == {"Wire the thing", "Ship the thing"}

    blocker = _jira_issue("ACME-1", "Fit the frame")
    blocker["fields"]["issuelinks"] = [
        {
            "id": "10",
            "type": {"name": "Blocks", "outward": "blocks"},
            "outwardIssue": {"key": "ACME-2"},
        }
    ]
    blocked = _jira_issue("ACME-2", "Hang the door")
    blocked["fields"]["issuelinks"] = [
        {
            "id": "10",
            "type": {"name": "Blocks", "outward": "blocks"},
            "inwardIssue": {"key": "ACME-1"},
        },
        {
            "id": "11",
            "type": {"name": "Relates", "outward": "relates to"},
            "outwardIssue": {"key": "OPS-9"},
        },
    ]
    step = _jira_issue("ACME-3", "Oil the hinges")
    step["fields"]["parent"] = {"key": "ACME-2"}

    monkeypatch.setattr(
        source_api,
        "request_public_target",
        _jira_site(issues=[blocker, blocked, step]),
    )
    job_id = (await _start_jira(client, a, initiative_id=a.initiative.id)).json()["id"]

    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    assert staged["plan"]["atlassian"]["links"] == 2
    assert staged["plan"]["atlassian"]["links_outside_selection"] == 1

    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")
    assert done["result"]["links_created"] == 2
    assert done["result"]["links_unresolved"] == 1

    session.expunge_all()
    ids = {
        t.title: t.id
        for t in (await session.exec(select(Task))).all()
        if t.title in {"Fit the frame", "Hang the door", "Oil the hinges"}
    }
    edges = {
        (row.source_id, row.relationship_type, row.target_id)
        for row in (
            await session.exec(
                select(EntityRelationship).where(
                    EntityRelationship.source_type == "task",
                    EntityRelationship.target_type == "task",
                )
            )
        ).all()
    }
    assert (ids["Hang the door"], "depends_on", ids["Fit the frame"]) in edges
    assert (ids["Oil the hinges"], "part_of", ids["Hang the door"]) in edges
    assert len(edges) == 2

    def body(text):
        return {
            "type": "doc",
            "version": 1,
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": text}]}
            ],
        }

    issue = _jira_issue("ACME-1", "Measure the frame")
    issue["fields"]["comment"] = {
        "total": 3,
        "comments": [
            {
                "author": {"displayName": "Robin"},
                "body": body("Measured twice"),
                "created": "2024-03-04T09:00:00.000+0000",
            },
            {
                "author": {"displayName": "Sam"},
                "body": body("Cut once"),
                "created": "2024-03-05T09:00:00.000+0000",
            },
            {
                "author": {"displayName": "Ash"},
                "body": body("Admins only"),
                "created": "2024-03-06T09:00:00.000+0000",
                "visibility": {"type": "role", "value": "Administrators"},
            },
        ],
    }
    monkeypatch.setattr(source_api, "request_public_target", _jira_site(issues=[issue]))
    job_id = (await _start_jira(client, a, initiative_id=a.initiative.id)).json()["id"]

    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    summary = staged["plan"]["atlassian"]
    assert (summary["comments"], summary["comments_restricted"]) == (2, 1)
    people = {p["handle"]: p["comment_count"] for p in staged["plan"]["people"]}
    assert people == {"Robin": 1, "Sam": 1}

    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"people_map": {"Robin": a.user.id}},
    )
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")

    session.expunge_all()
    task = (
        await session.exec(select(Task).where(Task.title == "Measure the frame"))
    ).one()
    comments = (
        await session.exec(
            select(Comment).where(said_on("task", task.id)).order_by(Comment.created_at)
        )
    ).all()
    assert [c.content for c in comments] == ["Measured twice", "Cut once"]
    assert comments[0].created_by == a.user.id
    assert comments[0].imported_author_name is None
    assert comments[1].imported_author_name == "Sam"

    state: dict = {}

    async def cancel_mid_read(url):
        # Cancels the job while the first project's issues are read, before
        # the second project is reached.
        if "search/jql" in url and not state.get("cancelled"):
            state["cancelled"] = True
            resp = await client.delete(
                state["actor"].g(f"/imports/jobs/{state['job_id']}"),
                headers=state["actor"].headers,
            )
            assert resp.status_code == 200, resp.text

    site = _jira_site(issues=[_jira_issue("ACME-1", "One")], on_request=cancel_mid_read)
    monkeypatch.setattr(source_api, "request_public_target", site)
    job_id = (
        await _start_jira(
            client,
            a,
            initiative_id=a.initiative.id,
            keys=("ACME", "BETA"),
        )
    ).json()["id"]
    state.update(actor=a, job_id=job_id)

    await _run_import_worker(monkeypatch, role_session)

    job = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert job["status"] == DataJobStatus.cancelled.value
    assert not any("/project/BETA" in url for url in site.requested)
    assert await _job_secret(session, a.guild.id, job["id"]) is None


async def test_a_jira_import_brings_the_fields_the_review_keeps_as_properties(
    client, acting_user, session, monkeypatch, role_session
):
    """The review lists every field the import would add; one unticked there
    is not created and no task carries a value for it, and the issue type
    becomes the task's type. Filled-in fields arrive as the project's own
    properties, not the initiative's tags, and a person field is asked about in the people step and lands on
    whoever it was mapped to."""
    from sqlmodel import select

    from app.models.tenant.property import PropertyDefinition, PropertyValue
    from app.models.tenant.tag import Tag
    from app.models.tenant.task import Task, TaskType
    from app.services.import_engine import source_api

    issue = _jira_issue("ACME-1", "Fit the frame")
    issue["fields"]["priority"] = {"name": "Highest"}
    issue["fields"]["issuetype"] = {"name": "Story"}
    monkeypatch.setattr(source_api, "request_public_target", _jira_site(issues=[issue]))
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    job_id = (await _start_jira(client, a, initiative_id=a.initiative.id)).json()["id"]
    await _run_import_worker(monkeypatch, role_session)

    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"exclude_properties": ["Priority"]},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["params"]["exclude_properties"] == ["Priority"]
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")

    session.expunge_all()
    task = (await session.exec(select(Task).where(Task.title == "Fit the frame"))).one()
    values = (
        await session.exec(
            select(PropertyValue, PropertyDefinition)
            .join(
                PropertyDefinition, PropertyDefinition.id == PropertyValue.property_id
            )
            .where(
                PropertyValue.entity_type == "task",
                PropertyValue.entity_id == task.id,
            )
        )
    ).all()
    assert {d.name for _value, d in values} == {"Jira key"}
    assert {(d.owner, d.owner_id) for _value, d in values} == {
        ("project", task.project_id)
    }
    # Priority was unticked, and the issue type is the task's own type.
    made = await session.exec(
        select(PropertyDefinition.name).where(
            PropertyDefinition.owner == "project",
            PropertyDefinition.owner_id == task.project_id,
        )
    )
    assert made.all() == ["Jira key"]
    tags = await session.exec(select(Tag).where(Tag.initiative_id == a.initiative.id))
    assert tags.all() == []
    task_type = await session.get(TaskType, task.task_type_id)
    assert task_type is not None and task_type.name == "Story"

    issue = _jira_issue("ACME-1", "Plane the frame")
    issue["fields"]["priority"] = {"name": "Highest"}
    issue["fields"]["reporter"] = {"displayName": "Robin"}
    monkeypatch.setattr(source_api, "request_public_target", _jira_site(issues=[issue]))
    job_id = (await _start_jira(client, a, initiative_id=a.initiative.id)).json()["id"]

    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    listed = {p["name"]: p for p in staged["plan"]["atlassian"]["properties"]}
    assert listed["Priority"] == {
        "name": "Priority",
        "type": "select",
        "issue_count": 1,
    }
    assert listed["Reporter"]["type"] == "user_reference"
    assert "Robin" in [p["handle"] for p in staged["plan"]["people"]]

    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"people_map": {"Robin": a.user.id}},
    )
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")

    session.expunge_all()
    task = (
        await session.exec(select(Task).where(Task.title == "Plane the frame"))
    ).one()
    rows = (
        await session.exec(
            select(PropertyValue, PropertyDefinition)
            .join(
                PropertyDefinition, PropertyDefinition.id == PropertyValue.property_id
            )
            .where(
                PropertyValue.entity_type == "task",
                PropertyValue.entity_id == task.id,
            )
        )
    ).all()
    by_name = {d.name: value for value, d in rows}
    assert by_name["Priority"].value_text == "Highest"
    assert by_name["Jira key"].value_text == "ACME-1"
    assert by_name["Reporter"].value_user_id == a.user.id


_SPRINT_CATALOG = [
    {
        "id": "customfield_10020",
        "name": "Sprint",
        "custom": True,
        "schema": {
            "type": "array",
            "items": "json",
            "custom": "com.pyxis.greenhopper.jira:gh-sprint",
        },
    }
]


def _in_sprint(issue, sprint_id=7, name="Sprint 7"):
    issue["fields"]["customfield_10020"] = [
        {
            "id": sprint_id,
            "name": name,
            "state": "closed",
            "boardId": 3,
            "goal": "Ship the door",
            "startDate": "2024-03-04T09:00:00.000Z",
            "endDate": "2024-03-18T09:00:00.000Z",
            "completeDate": "2024-03-18T10:00:00.000Z",
        }
    ]
    return issue


async def test_a_jira_sprint_becomes_an_event_where_the_initiative_has_calendars(
    client, acting_user, session, monkeypatch, role_session
):
    """With calendars off, the projects still come over and the plan says why
    the sprints do not. With calendars on, a sprint lands once, as an event on
    a calendar named after its board, and each task that was in it is related
    to it; its dates live on the event, not on every task."""
    from sqlmodel import select

    from app.models.tenant.calendar import Calendar
    from app.models.tenant.calendar_event import CalendarEvent
    from app.models.tenant.relationship import EntityRelationship
    from app.models.tenant.task import Task
    from app.services.import_engine import source_api

    monkeypatch.setattr(
        source_api,
        "request_public_target",
        _jira_site(
            issues=[_in_sprint(_jira_issue("ACME-1", "Sand the frame"))],
            catalog=_SPRINT_CATALOG,
            boards={3: "Door team"},
        ),
    )
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    await switch_tools(session, a.initiative, {Tool.calendar: False})

    job_id = (await _start_jira(client, a, initiative_id=a.initiative.id)).json()["id"]
    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    summary = staged["plan"]["atlassian"]
    assert summary["sprints"] == 1
    assert summary["sprint_calendars"] == 0
    assert summary["sprints_skipped"] == "IMPORT_TOOL_DISABLED"

    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")
    assert done["result"]["links_unresolved"] == 0
    # No expunge here: switch_tools below refreshes a.initiative, which must
    # stay attached to the session.
    assert not (await session.exec(select(Calendar))).all()

    monkeypatch.setattr(
        source_api,
        "request_public_target",
        _jira_site(
            issues=[
                _in_sprint(_jira_issue("ACME-1", "Fit the frame")),
                _in_sprint(_jira_issue("ACME-2", "Hang the door")),
            ],
            catalog=_SPRINT_CATALOG,
            boards={3: "Door team"},
        ),
    )
    await switch_tools(session, a.initiative, {Tool.calendar: True})

    job_id = (await _start_jira(client, a, initiative_id=a.initiative.id)).json()["id"]
    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    summary = staged["plan"]["atlassian"]
    assert (summary["sprints"], summary["sprint_calendars"]) == (1, 1)
    assert summary["sprints_skipped"] is None

    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")

    session.expunge_all()
    calendar = (
        await session.exec(select(Calendar).where(Calendar.name == "Door team"))
    ).one()
    event = (
        await session.exec(
            select(CalendarEvent).where(CalendarEvent.calendar_id == calendar.id)
        )
    ).one()
    assert event.title == "Sprint 7"
    assert "Ship the door" in (event.description or "")
    task_ids = {
        t.id
        for t in (await session.exec(select(Task))).all()
        if t.title in {"Fit the frame", "Hang the door"}
    }
    # related_to is symmetric and stored once, in node order, so the event can
    # be either end; whichever it is, the other end is the task.
    rows = (
        await session.exec(
            select(EntityRelationship).where(
                EntityRelationship.relationship_type == "related_to"
            )
        )
    ).all()
    related = {
        row.target_id if row.source_type == "calendar_event" else row.source_id
        for row in rows
        if (row.source_type, row.source_id) == ("calendar_event", event.id)
        or (row.target_type, row.target_id) == ("calendar_event", event.id)
    }
    assert related == task_ids


async def test_a_jira_import_brings_its_attachments_as_far_as_the_tools_allow(
    client, acting_user, session, monkeypatch, role_session
):
    """An attached image lands in the community's storage as an upload the
    task shows; a PDF beside it becomes an uploaded file the task is attached
    to. In an initiative without files, the image still comes and the file is
    counted as left behind."""
    from sqlmodel import select

    from app.core.relationships import RelationshipType
    from app.core.search import SearchEntityType
    from app.models.tenant.file import File
    from app.models.tenant.task import Task
    from app.models.tenant.upload import Upload
    from app.services.import_engine import source_api
    from app.services.tenant import relationships as relationships_service
    from app.services.tenant.relationships import Endpoint

    png = _PNG
    pdf = b"%PDF-spec"
    issue = _jira_issue("ACME-1", "Fit the frame")
    issue["fields"]["attachment"] = [
        {
            "id": "10",
            "filename": "frame.png",
            "mimeType": "image/png",
            "size": len(png),
        },
        {
            "id": "11",
            "filename": "spec.pdf",
            "mimeType": "application/pdf",
            "size": len(pdf),
        },
    ]
    monkeypatch.setattr(
        source_api,
        "request_public_target",
        _jira_site(issues=[issue], files={"10": png, "11": pdf}),
    )
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    await switch_tools(session, a.initiative, {Tool.file: False})
    job_id = (await _start_jira(client, a, initiative_id=a.initiative.id)).json()["id"]

    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    summary = staged["plan"]["atlassian"]
    assert (summary["images"], summary["files"], summary["other_attachments"]) == (
        1,
        0,
        1,
    )

    await switch_tools(session, a.initiative, {Tool.file: True})
    job_id = (await _start_jira(client, a, initiative_id=a.initiative.id)).json()["id"]

    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    summary = staged["plan"]["atlassian"]
    assert (summary["images"], summary["files"], summary["other_attachments"]) == (
        1,
        1,
        0,
    )
    assert summary["image_bytes"] == len(png)
    assert summary["file_bytes"] == len(pdf)

    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")
    assert done["result"]["assets_restored"] == 2

    session.expunge_all()
    task = (await session.exec(select(Task).where(Task.title == "Fit the frame"))).one()
    upload = (
        await session.exec(select(Upload).where(Upload.content_type == "image/png"))
    ).one()
    assert f"/uploads/{a.guild.id}/{upload.filename}" in (task.description or "")
    blob = get_guild_storage(a.guild.id).open_readable(upload.filename)
    assert blob is not None

    file = (
        await session.exec(select(File).where(File.current_version_id.is_not(None)))
    ).one()
    assert file.current_version.original_filename == "spec.pdf"
    assert await relationships_service.related_ids(
        session,
        Endpoint(kind=SearchEntityType.task, id=task.id),
        relationship_type=RelationshipType.attached,
        other_kind=SearchEntityType.file,
    ) == [file.id]


# ---------------------------------------------------------------------------
# Asana: a portfolio becomes an initiative
# ---------------------------------------------------------------------------


_ASANA_API = "https://app.asana.com/api/1.0"

#: Where the stub Asana says its stored picture can be downloaded from.
_ASANA_FILE = (
    "https://asana-user-private-us-east-1.s3.amazonaws.com/assets/6001/door.png"
    "?X-Amz-Signature=abc"
)


def _asana_task(gid, name, project, section, **fields):
    return {
        "gid": gid,
        "resource_type": "task",
        "name": name,
        "resource_subtype": "default_task",
        "completed": False,
        "memberships": [
            {
                "project": {"gid": project, "resource_type": "project"},
                "section": {
                    "gid": f"{project}1",
                    "resource_type": "section",
                    "name": section,
                },
            }
        ],
        "num_subtasks": 0,
        **fields,
    }


def _asana_site(*, status=200, portfolios_status=200):
    """Stub Asana in the shapes its API reference documents. Workspace 11
    holds the portfolio Launch — the project Website, a status update and a
    goal the project supports — and the project Copy beside it. Every call is
    kept in ``sent`` with its headers."""
    from urllib.parse import parse_qs, urlsplit

    import httpx2

    sam = {"gid": "78", "resource_type": "user", "name": "Sam Bee"}
    records = {
        "/workspaces/11": {"gid": "11", "name": "Acme"},
        "/portfolios/2001": {"gid": "2001", "name": "Launch", "members": [sam]},
        "/projects/1202": {
            "gid": "1202",
            "name": "Website",
            "html_notes": "<body>The new site</body>",
        },
        "/projects/1301": {"gid": "1301", "name": "Copy"},
        "/projects/1202/task_counts": {"num_tasks": 2},
        "/projects/1301/task_counts": {"num_tasks": 1},
        "/attachments/6001": {
            "gid": "6001",
            "host": "asana",
            "download_url": _ASANA_FILE,
        },
        "/goals/4001": {
            "gid": "4001",
            "name": "Ship the site",
            "due_on": "2026-06-30",
            "metric": {
                "progress_source": "project_task_completion",
                "target_number_value": 100,
            },
        },
    }
    listings = {
        "/workspaces": [{"gid": "11", "resource_type": "workspace", "name": "Acme"}],
        "/projects": [
            {"gid": "1202", "name": "Website", "archived": False},
            {"gid": "1301", "name": "Copy", "archived": True},
        ],
        "/portfolios": [{"gid": "2001", "name": "Launch"}],
        "/portfolios/2001/items": [{"gid": "1202", "resource_type": "project"}],
        "/projects/1202/sections": [
            {"gid": "12021", "name": "To do"},
            {"gid": "12022", "name": "Done"},
        ],
        "/projects/1301/sections": [{"gid": "13011", "name": "To do"}],
        "/projects/1202/tasks": [
            _asana_task(
                "3101",
                "Wireframes",
                "1202",
                "To do",
                html_notes=(
                    '<body>Like this <img data-asana-gid="6001" '
                    'data-asana-type="attachment" '
                    'src="https://app.asana.com/app/asana/-/get_asset?asset_id=6001">'
                    "</body>"
                ),
            ),
            _asana_task(
                "3102",
                "Pages",
                "1202",
                "Done",
                completed=True,
                completed_at="2026-03-03T09:00:00.000Z",
            ),
        ],
        "/projects/1301/tasks": [_asana_task("3201", "Headline", "1301", "To do")],
        "/tasks/3102/stories": [
            {
                "gid": "9001",
                "resource_subtype": "comment_added",
                "html_text": "<body>Looks good</body>",
                "created_at": "2026-03-04T10:00:00.000Z",
                "created_by": sam,
            }
        ],
    }
    # Listings filtered by a query parameter, keyed by the path and its value.
    filtered = {
        ("/status_updates", "1202"): [
            {
                "gid": "7001",
                "title": "Week 1",
                "html_text": "<body>On course</body>",
                "status_type": "on_track",
                "author": sam,
                "created_at": "2026-03-06T09:00:00.000Z",
            }
        ],
        ("/status_updates", "1301"): [
            {
                "gid": "7003",
                "title": "Drafting",
                "status_type": "on_track",
                "author": sam,
                "created_at": "2026-03-08T09:00:00.000Z",
            }
        ],
        ("/status_updates", "2001"): [
            {
                "gid": "7002",
                "title": "Quarter",
                "text": "All good",
                "status_type": "on_track",
                "author": sam,
                "created_at": "2026-03-07T09:00:00.000Z",
            }
        ],
        ("/attachments", "3101"): [
            {"gid": "6001", "name": "door.png", "host": "asana", "size": len(_PNG)},
            {
                "gid": "6002",
                "name": "Spec",
                "host": "gdrive",
                "view_url": "https://drive.google.com/file/d/abc",
            },
        ],
        ("/goals", "2001"): [{"gid": "4001", "name": "Ship the site"}],
        ("/goal_relationships", "4001"): [
            {"supporting_resource": {"gid": "1202", "resource_type": "project"}}
        ],
    }
    sent: list[tuple[str, dict]] = []

    async def fake_request(method, url, *, headers=None, json=None, timeout=None, **kw):
        sent.append((url, dict(headers or {})))
        if url == _ASANA_FILE:
            return await answered(method, url, httpx2.Response(200, content=_PNG), kw)
        parts = urlsplit(url)
        path = parts.path.removeprefix("/api/1.0")
        if not url.startswith(_ASANA_API) or status != 200:
            return httpx2.Response(status if status != 200 else 404, json={})
        if path == "/portfolios" and portfolios_status != 200:
            return httpx2.Response(portfolios_status, json={})
        if path in records:
            return httpx2.Response(200, json={"data": records[path]})
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        parent = next(
            (
                query[key]
                for key in ("parent", "portfolio", "project", "supported_goal")
                if key in query
            ),
            None,
        )
        found = listings.get(path, filtered.get((path, parent), []))
        return httpx2.Response(200, json={"data": found, "next_page": None})

    fake_request.sent = sent  # type: ignore[attr-defined]
    return fake_request


async def _asana_connect(client, actor, **overrides):
    return await client.post(
        actor.g("/imports/asana/connect"),
        headers=actor.headers,
        json={"token": "shhh", **overrides},
    )


async def _start_asana(client, actor, **overrides):
    return await client.post(
        actor.g("/imports/asana/import"),
        headers=actor.headers,
        json={"token": "shhh", "workspace_gid": "11", **overrides},
    )


async def test_an_asana_connect_or_start_refuses_what_it_can_up_front(
    client, acting_user, monkeypatch
):
    """The connect proves the token and lists the workspace's projects with
    their task counts and the portfolios the account owns with what they
    hold, keeping nothing and asking for no email address. A rejected token
    is refused; a workspace without portfolios still lists its projects. A
    start with nothing ticked, with projects but no initiative or with a
    malformed id is refused, and a portfolio, which becomes an initiative,
    needs the community's seat."""
    from app.services.import_engine import source_api

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )

    site = _asana_site()
    monkeypatch.setattr(source_api, "request_public_target", site)
    resp = await _asana_connect(client, a)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["workspace_gid"] == "11"
    assert [w["name"] for w in body["workspaces"]] == ["Acme"]
    assert [(p["gid"], p["task_count"], p["archived"]) for p in body["projects"]] == [
        ("1202", 2, False),
        ("1301", 1, True),
    ]
    assert body["portfolios"]["available"] is True
    assert [
        (p["name"], p["project_gids"]) for p in body["portfolios"]["portfolios"]
    ] == [("Launch", ["1202"])]
    assert "shhh" not in resp.text
    assert all(
        url.startswith(_ASANA_API) and headers["Authorization"] == "Bearer shhh"
        for url, headers in site.sent
    )
    assert not any("email" in url for url, _ in site.sent)

    monkeypatch.setattr(source_api, "request_public_target", _asana_site(status=401))
    resp = await _asana_connect(client, a)
    assert resp.status_code == 400
    assert resp.json()["code"] == "IMPORT_SOURCE_AUTH"

    monkeypatch.setattr(
        source_api, "request_public_target", _asana_site(portfolios_status=402)
    )
    resp = await _asana_connect(client, a)
    assert resp.status_code == 201, resp.text
    assert resp.json()["portfolios"] == {
        "available": False,
        "reason": "IMPORT_SOURCE_UNREACHABLE",
        "portfolios": [],
    }
    assert len(resp.json()["projects"]) == 2
    malformed = await _asana_connect(client, a, workspace_gid="11/../12")
    assert malformed.status_code == 422

    nothing = await _start_asana(client, a)
    assert nothing.status_code == 400
    assert nothing.json()["code"] == "IMPORT_SOURCE_NOTHING_SELECTED"
    homeless = await _start_asana(client, a, project_gids=["1301"])
    assert homeless.status_code == 400
    assert homeless.json()["code"] == "IMPORT_INVALID_PARAMS"
    malformed = await _start_asana(
        client, a, initiative_id=a.initiative.id, project_gids=["1301?x=1"]
    )
    assert malformed.status_code == 422
    portfolio = await _start_asana(client, a, portfolio_gids=["2001"])
    assert portfolio.status_code == 403
    assert portfolio.json()["code"] == "IMPORT_SUPERADMIN_REQUIRED"

    started = await _start_asana(
        client, a, initiative_id=a.initiative.id, project_gids=["1301"]
    )
    assert started.status_code == 202, started.text
    job = started.json()
    assert (job["source"], job["status"]) == ("asana", DataJobStatus.queued.value)
    assert job["params"]["projects"] == ["1301"]
    assert "shhh" not in started.text


async def test_an_asana_portfolio_becomes_an_initiative_with_its_posts_and_goals(
    client, acting_user, session, monkeypatch, role_session
):
    """A ticked portfolio is read into a new initiative under its name with
    its project, the status updates of both as posts and its goal as a
    Progress widget; a project ticked on its own lands in the initiative
    chosen, its status update left behind there, where posts are switched
    off. The picture Asana stores comes from the address Asana hands out,
    fetched without the token; a file stored elsewhere is a link. The token
    is dropped once the bundle is staged."""
    from sqlmodel import select

    from app.models.tenant.dashboard import Dashboard
    from app.models.tenant.initiative import Initiative
    from app.models.tenant.post import Post
    from app.models.tenant.project import Project
    from app.models.tenant.task import Task
    from app.services.import_engine import source_api

    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    await switch_tools(session, a.initiative, {Tool.post: False})
    site = _asana_site()
    monkeypatch.setattr(source_api, "request_public_target", site)
    resp = await _start_asana(
        client,
        a,
        portfolio_gids=["2001"],
        project_gids=["1301"],
        initiative_id=a.initiative.id,
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["id"]

    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    summary = staged["plan"]["atlassian"]
    assert (summary["portfolios"], summary["projects"], summary["tasks"]) == (1, 2, 3)
    assert (summary["posts"], summary["goals"], summary["comments"]) == (2, 1, 1)
    assert {"name": "posts_not_allowed", "count": 1} in summary["left_behind"]
    assert (summary["images"], summary["image_bytes"]) == (1, len(_PNG))
    assert [
        (i["name"], i["target_initiative_id"]) for i in staged["plan"]["initiatives"]
    ] == [(a.initiative.name, a.initiative.id), ("Launch", None)]
    assert [p["handle"] for p in staged["plan"]["people"]] == ["Sam Bee"]
    assert await _job_secret(session, a.guild.id, job_id) is None

    downloads = [headers for url, headers in site.sent if url == _ASANA_FILE]
    assert downloads and all("Authorization" not in h for h in downloads)
    assert all(
        url.startswith(_ASANA_API) and headers["Authorization"] == "Bearer shhh"
        for url, headers in site.sent
        if url != _ASANA_FILE
    )

    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"people_map": {"Sam Bee": a.user.id}},
    )
    assert confirmed.status_code == 200, confirmed.text
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")

    session.expunge_all()
    launch = (
        await session.exec(select(Initiative).where(Initiative.name == "Launch"))
    ).one()
    projects = {
        p.name: p.initiative_id
        for p in (await session.exec(select(Project))).all()
        if p.name in {"Website", "Copy"}
    }
    assert projects == {"Website": launch.id, "Copy": a.initiative.id}
    wireframes = (
        await session.exec(select(Task).where(Task.title == "Wireframes"))
    ).one()
    assert f"/uploads/{a.guild.id}/" in (wireframes.description or "")
    assert "[Spec](https://drive.google.com/file/d/abc)" in (
        wireframes.description or ""
    )
    posts = (
        await session.exec(select(Post).where(Post.initiative_id == launch.id))
    ).all()
    assert sorted(p.name for p in posts) == ["Quarter", "Week 1"]
    assert {p.created_by for p in posts} == {a.user.id}
    dashboard = (
        await session.exec(
            select(Dashboard).where(Dashboard.initiative_id == launch.id)
        )
    ).one()
    assert dashboard.name == "Goals"
    assert [w["title"] for w in dashboard.definition["widgets"]] == ["Ship the site"]


# ---------------------------------------------------------------------------
# Imports from another product's export file
# ---------------------------------------------------------------------------


TODOIST_CSV = (
    "TYPE,CONTENT,DESCRIPTION,PRIORITY,INDENT,AUTHOR,RESPONSIBLE,DATE,"
    "DATE_LANG,TIMEZONE,DURATION,DURATION_UNIT,meta,DEADLINE,DEADLINE_LANG\n"
    "section,Doing,,,,,,,,,,,,,\n"
    "task,Ship it,With detail,1,1,,,,,,,,,2026-03-09,\n"
    "task,A step,,4,2,,,,,,,,,,\n"
    "note,Said something,,,,Dana (42),,,,,,,,,\n"
)


async def _preview_foreign(client, actor, source, content):
    return await client.post(
        actor.g(f"/imports/foreign/{source}/preview"),
        headers={**actor.headers, "Content-Type": "text/plain"},
        content=content.encode(),
    )


async def test_a_todoist_export_is_previewed_gated_and_becomes_a_project(
    client, acting_user, session, monkeypatch
):
    """The preview says what a Todoist export holds and refuses an unknown
    source or an unreadable file. Importing needs the create permission and
    an initiative in reach. The export lands as a project with its statuses,
    priority, subtask, comment and deadline, through the same apply path
    an exported project takes; an export past the plain-text field ceiling
    arrives whole, its task titles cleaned by the task title rule."""
    from sqlmodel import select

    from app.core.relationships import RelationshipType
    from app.core.search import SearchEntityType
    from app.models.tenant.comment import Comment
    from app.models.tenant.project import Project
    from app.models.tenant.task import Task, TaskPriority, TaskStatus
    from app.schemas.base import MAX_PLAIN_TEXT_LENGTH
    from app.services.tenant import relationships as relationships_service
    from app.services.tenant.relationships import Endpoint

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    resp = await _preview_foreign(client, a, "todoist", TODOIST_CSV)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source"] == "todoist"
    # A Todoist CSV names one project and does not say which, so the step that
    # follows collects a name rather than offering a choice.
    assert body["picks_one"] is False
    assert body["options"][0]["task_count"] == 2

    unknown = await _preview_foreign(client, a, "trello", "anything")
    assert unknown.status_code == 400
    assert unknown.json()["code"] == "IMPORT_UNKNOWN_SOURCE"

    unreadable = await _preview_foreign(client, a, "vikunja", "this is not json }{{{")
    assert unreadable.status_code == 400
    assert unreadable.json()["code"] == "IMPORT_FILE_UNREADABLE"

    other = await _second_initiative(session, a)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=other,
        initiative_role="member",
    )

    async def start(actor, initiative_id):
        return await client.post(
            actor.g("/imports/foreign/todoist"),
            headers=actor.headers,
            json={
                "initiative_id": initiative_id,
                "selection": "Nope",
                "content": TODOIST_CSV,
            },
        )

    resp = await start(b, other.id)
    assert resp.status_code == 403
    assert resp.json()["code"] == "IMPORT_PERMISSION_REQUIRED"
    assert (await start(a, 9_999_999)).status_code == 404

    resp = await client.post(
        a.g("/imports/foreign/todoist"),
        headers=a.headers,
        json={
            "initiative_id": a.initiative.id,
            "selection": "From Todoist",
            "content": TODOIST_CSV,
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["result"]["created"]["tasks"] == 2

    project = (
        await session.exec(select(Project).where(Project.name == "From Todoist"))
    ).first()
    assert project is not None
    task, step = (
        await session.exec(
            select(Task).where(Task.project_id == project.id).order_by(Task.position)
        )
    ).all()
    assert (task.title, step.title) == ("Ship it", "A step")
    assert await relationships_service.related_ids(
        session,
        Endpoint(kind=SearchEntityType.task, id=step.id),
        relationship_type=RelationshipType.part_of,
        other_kind=SearchEntityType.task,
    ) == [task.id]
    assert task.priority == TaskPriority.urgent
    assert (await session.get(TaskStatus, task.task_status_id)).name == "Doing"
    assert task.due_date is not None
    (comment,) = (
        await session.exec(select(Comment).where(said_on("task", step.id)))
    ).all()
    assert comment.content == "Said something"

    header, *rows = TODOIST_CSV.splitlines()
    padding = [
        f"task,Filler task number {i} with a longish title,,4,1,,,,,,,,,,"
        for i in range(400)
    ]
    content = "\n".join(
        [header, rows[0], "task,Compare a < b & <b>c</b>,,1,1,,,,,,,,,,", *padding]
    )
    assert len(content) > MAX_PLAIN_TEXT_LENGTH
    # Applied in the request, so what landed can be read straight back.
    monkeypatch.setattr(import_limits, "IMPORT_INLINE_MAX_ROWS", 10_000)
    resp = await client.post(
        a.g("/imports/foreign/todoist"),
        headers=a.headers,
        json={
            "initiative_id": a.initiative.id,
            "selection": "Big Todoist",
            "content": content,
        },
    )
    assert resp.status_code == 201, resp.text

    project = (
        await session.exec(select(Project).where(Project.name == "Big Todoist"))
    ).one()
    titles = {
        t.title
        for t in (
            await session.exec(select(Task).where(Task.project_id == project.id))
        ).all()
    }
    assert len(titles) == 401
    # The characters survive; the markup is stripped by the task title's own
    # rule, the same one a title typed in the app goes through.
    assert "Compare a < b & c" in titles


# ---------------------------------------------------------------------------
# Confluence: a space becomes a wiki
# ---------------------------------------------------------------------------


def _confluence_site(
    *, pages, users=None, labels=None, attachments=None, files=None, comments=None
):
    """Stub a Confluence site answering a connect and a fetch of one space."""
    import httpx2

    probe = _atlassian_site()
    names: dict[str, str] = users or {}
    page_labels: dict[str, list[str]] = labels or {}
    page_attachments: dict[str, list[dict]] = attachments or {}
    blobs: dict[str, bytes] = files or {}
    threads: dict[str, list[dict]] = comments or {}

    async def fake_request(method, url, *, headers=None, json=None, timeout=None, **kw):
        if "-comments" in url:
            path = url.split("/wiki/api/v2/")[1].split("?")[0]
            return httpx2.Response(200, json={"results": threads.get(path, [])})
        if "/attachments?" in url:
            page_id = url.split("/pages/")[1].split("/")[0]
            return httpx2.Response(
                200, json={"results": page_attachments.get(page_id, [])}
            )
        if "/child/attachment/" in url:
            att_id = url.split("/child/attachment/")[1].split("/")[0]
            return httpx2.Response(
                302, headers={"location": f"https://media.example.com/{att_id}"}
            )
        if url.startswith("https://media.example.com/"):
            blob = blobs[url.rsplit("/", 1)[1]]
            return await answered(method, url, httpx2.Response(200, content=blob), kw)
        if "/wiki/api/v2/spaces?keys=" in url:
            return httpx2.Response(
                200,
                json={
                    "results": [
                        {"id": "9", "key": "DOCS", "name": "Docs", "homepageId": "1"}
                    ]
                },
            )
        if "/wiki/api/v2/spaces/9/pages" in url:
            return httpx2.Response(200, json={"results": pages})
        if "/labels" in url:
            page_id = url.split("/pages/")[1].split("/")[0]
            return httpx2.Response(
                200,
                json={"results": [{"name": n} for n in page_labels.get(page_id, [])]},
            )
        if url.endswith("/wiki/api/v2/users-bulk"):
            wanted = (json or {}).get("accountIds") or []
            return httpx2.Response(
                200,
                json={
                    "results": [
                        {"accountId": a, "displayName": names[a]}
                        for a in wanted
                        if a in names
                    ]
                },
            )
        return await probe(method, url, headers=headers, json=json)

    return fake_request


def _confluence_page(page_id, title, body, parent=None, author="acc-1"):
    return {
        "id": str(page_id),
        "title": title,
        "parentId": str(parent) if parent else None,
        "parentType": "page" if parent else None,
        "position": page_id,
        "authorId": author,
        "createdAt": "2024-03-04T09:00:00.000Z",
        "version": {"createdAt": "2024-05-01T10:00:00.000Z"},
        "body": {"storage": {"value": body}},
    }


async def _start_confluence(client, actor, *, initiative_id, keys=("DOCS",)):
    return await client.post(
        actor.g("/imports/atlassian/import"),
        headers=actor.headers,
        json={
            "site_url": "https://acme.atlassian.net",
            "email": "someone@example.com",
            "api_token": "shhh",
            "initiative_id": initiative_id,
            "space_keys": list(keys),
        },
    )


async def test_a_confluence_space_becomes_a_wiki_with_its_tree_and_its_people(
    client, acting_user, session, monkeypatch, role_session
):
    """Fetch, review, confirm, apply: the space arrives as one wiki in the
    chosen initiative, its pages under their parents, a link between two of
    them pointing at the imported page, and the people the review placed —
    the author and somebody mentioned — named on the pages they are on."""
    from sqlmodel import select

    from app.models.tenant.wiki import Wiki, WikiPage
    from app.services.import_engine import source_api

    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    b = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    site = _confluence_site(
        pages=[
            _confluence_page(1, "Home", "<p>Welcome</p>"),
            _confluence_page(
                2,
                "Guide",
                '<p>Read <ac:link><ri:page ri:content-title="Home"/></ac:link> and '
                'ask <ac:link><ri:user ri:account-id="acc-2"/></ac:link></p>',
                parent=1,
            ),
        ],
        users={"acc-1": "Robin Ade", "acc-2": "Sam Bee"},
        labels={"2": ["howto"]},
    )
    monkeypatch.setattr(source_api, "request_public_target", site)

    resp = await _start_confluence(client, a, initiative_id=a.initiative.id)
    assert resp.status_code == 202, resp.text
    job = resp.json()
    assert job["params"]["confluence_spaces"] == ["DOCS"]
    assert "shhh" not in resp.text

    await _run_import_worker(monkeypatch, role_session)
    staged = (
        await client.get(a.g(f"/data-jobs/{job['id']}"), headers=a.headers)
    ).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    summary = staged["plan"]["atlassian"]
    assert (summary["spaces"], summary["pages"], summary["labels"]) == (1, 2, 1)
    assert {p["handle"] for p in staged["plan"]["people"]} == {"Robin Ade", "Sam Bee"}
    assert await _job_secret(session, a.guild.id, job["id"]) is None

    confirmed = await client.post(
        a.g(f"/imports/jobs/{job['id']}/confirm"),
        headers=a.headers,
        json={"people_map": {"Robin Ade": a.user.id, "Sam Bee": b.user.id}},
    )
    assert confirmed.status_code == 200, confirmed.text
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job['id']}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")

    session.expunge_all()
    wiki = (await session.exec(select(Wiki).where(Wiki.name == "Docs"))).one()
    assert wiki.initiative_id == a.initiative.id
    pages = {
        p.title: p
        for p in (
            await session.exec(select(WikiPage).where(WikiPage.wiki_id == wiki.id))
        ).all()
    }
    home, guide = pages["Home"], pages["Guide"]
    assert wiki.home_page_id == home.id
    assert guide.parent_page_id == home.id
    assert guide.created_by == a.user.id

    (paragraph,) = guide.content["root"]["children"]
    by_type = {n["type"]: n for n in paragraph["children"]}
    assert by_type["entity-mention"]["entityId"] == home.id
    assert "importSlug" not in by_type["entity-mention"]
    assert by_type["mention"]["mentionUserId"] == b.user.id


_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
    b"\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDA"
    b"Tx\xdac\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\xf7\x03AC\x00\x00\x00"
    b"\x00IEND\xaeB`\x82"
)


_PDF = b"%PDF-spec"


def _attachment_site():
    """One page showing a picture, linking a PDF, and holding a picture it
    never shows."""
    png, pdf = _PNG, _PDF
    return _confluence_site(
        pages=[
            _confluence_page(
                1,
                "Home",
                '<p><ac:image><ri:attachment ri:filename="chart.png"/></ac:image>'
                '<ac:link><ri:attachment ri:filename="spec.pdf"/>'
                "<ac:plain-text-link-body><![CDATA[the spec]]>"
                "</ac:plain-text-link-body></ac:link></p>",
            )
        ],
        users={"acc-1": "Robin Ade"},
        attachments={
            "1": [
                {
                    "id": "att1",
                    "title": "chart.png",
                    "mediaType": "image/png",
                    "fileSize": len(png),
                },
                {
                    "id": "att2",
                    "title": "spec.pdf",
                    "mediaType": "application/pdf",
                    "fileSize": len(pdf),
                },
                {
                    "id": "att3",
                    "title": "hidden.png",
                    "mediaType": "image/png",
                    "fileSize": len(png),
                },
            ]
        },
        files={"att1": png, "att2": pdf, "att3": png},
    )


async def test_a_confluence_pages_attachments_arrive_as_uploads_and_files(
    client, acting_user, session, monkeypatch, role_session
):
    """A picture the page shows is an upload it renders from; a file it links
    to is a file filed in the wiki, and the link is a mention of it; a
    picture nobody shows is a file too, rather than lost."""
    from sqlmodel import select

    from app.core.relationships import RelationshipType
    from app.core.search import SearchEntityType
    from app.models.tenant.file import File
    from app.models.tenant.wiki import Wiki, WikiPage
    from app.services.import_engine import source_api
    from app.services.tenant import relationships as relationships_service
    from app.services.tenant.relationships import Endpoint

    png, pdf = _PNG, _PDF
    site = _attachment_site()
    monkeypatch.setattr(source_api, "request_public_target", site)
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)

    job_id = (await _start_confluence(client, a, initiative_id=a.initiative.id)).json()[
        "id"
    ]
    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    summary = staged["plan"]["atlassian"]
    assert (summary["page_images"], summary["page_files"]) == (1, 2)
    assert summary["page_attachment_bytes"] == 2 * len(png) + len(pdf)

    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")
    assert done["result"]["assets_restored"] == 3

    session.expunge_all()
    wiki = (await session.exec(select(Wiki).where(Wiki.name == "Docs"))).one()
    home = (
        await session.exec(select(WikiPage).where(WikiPage.wiki_id == wiki.id))
    ).one()
    files = {
        d.current_version.original_filename: d
        for d in (
            await session.exec(
                select(File).where(
                    File.initiative_id == a.initiative.id,
                    File.current_version_id.is_not(None),
                )
            )
        ).all()
    }
    assert set(files) == {"spec.pdf", "hidden.png"}
    assert sorted(
        await relationships_service.related_ids(
            session,
            Endpoint(kind=SearchEntityType.wiki, id=wiki.id),
            relationship_type=RelationshipType.part_of,
            other_kind=SearchEntityType.file,
        )
    ) == sorted(d.id for d in files.values())

    # Filed in the wiki under the page they were attached to.
    await session.refresh(wiki)
    from app.services.tenant.wikis import file_parent

    assert {file_parent(wiki, d.id) for d in files.values()} == {home.id}

    (paragraph,) = home.content["root"]["children"]
    image, mention = paragraph["children"]
    assert image["src"].startswith(f"/uploads/{a.guild.id}/")
    assert mention["entityType"] == "file"
    assert mention["entityId"] == files["spec.pdf"].id
    assert mention["text"] == "the spec" and "importRef" not in mention


async def test_an_initiative_without_files_takes_only_the_pictures(
    client, acting_user, session, monkeypatch, role_session
):
    """Attachments would be files, which this initiative has switched off: the
    pictures the page shows still come, the rest are counted as left behind,
    and the import is not refused over them."""
    from sqlmodel import select

    from app.models.tenant.file import File
    from app.services.import_engine import source_api

    monkeypatch.setattr(source_api, "request_public_target", _attachment_site())
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await switch_tools(session, a.initiative, {Tool.file: False})

    job_id = (await _start_confluence(client, a, initiative_id=a.initiative.id)).json()[
        "id"
    ]
    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    summary = staged["plan"]["atlassian"]
    assert (summary["page_images"], summary["page_files"]) == (1, 0)
    assert summary["page_files_blocked"] == 2

    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")
    session.expunge_all()
    assert (await session.exec(select(File))).all() == []


async def test_a_confluence_pages_comments_arrive_on_its_wiki_page(
    client, acting_user, session, monkeypatch, role_session
):
    """Footer and inline comments land in the page's thread, replies under what
    they answer, each under whoever the people step said wrote it — and a
    comment's link to another page points at the page it became."""
    from sqlmodel import select

    from app.models.tenant.comment import Comment
    from app.models.tenant.wiki import Wiki, WikiPage
    from app.services.import_engine import source_api

    def said(comment_id, body, author):
        return {
            "id": str(comment_id),
            "version": {"authorId": author, "createdAt": "2024-05-01T10:00:00.000Z"},
            "body": {"storage": {"value": body}},
        }

    site = _confluence_site(
        pages=[
            _confluence_page(1, "Home", "<p>Welcome</p>"),
            _confluence_page(2, "Guide", "<p>How to</p>", parent=1),
        ],
        users={"acc-1": "Robin Ade", "acc-2": "Sam Bee"},
        comments={
            "pages/1/footer-comments": [
                said(
                    10,
                    '<p>Read <ac:link><ri:page ri:content-title="Guide"/></ac:link> '
                    '<ac:link><ri:user ri:account-id="acc-2"/></ac:link></p>',
                    "acc-1",
                )
            ],
            "footer-comments/10/children": [said(11, "<p>Done</p>", "acc-2")],
            "pages/1/inline-comments": [
                {
                    **said(20, "<p>Typo</p>", "acc-2"),
                    "properties": {"inlineOriginalSelection": "Welcom"},
                }
            ],
        },
    )
    monkeypatch.setattr(source_api, "request_public_target", site)
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    b = await acting_user(guild_role=CommunityRole.member, guild=a.guild)

    job_id = (await _start_confluence(client, a, initiative_id=a.initiative.id)).json()[
        "id"
    ]
    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    assert staged["plan"]["atlassian"]["page_comments"] == 3

    # Robin is placed; Sam is left as a name.
    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"people_map": {"Robin Ade": b.user.id}},
    )
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")

    session.expunge_all()
    wiki = (await session.exec(select(Wiki).where(Wiki.name == "Docs"))).one()
    pages = {
        p.title: p
        for p in (
            await session.exec(select(WikiPage).where(WikiPage.wiki_id == wiki.id))
        ).all()
    }
    thread = (
        await session.exec(
            select(Comment)
            .where(said_on("wiki_page", pages["Home"].id))
            .order_by(Comment.id)
        )
    ).all()
    first, reply, inline = thread
    assert first.created_by == b.user.id and first.imported_author_name is None
    assert first.content == (f"Read #wiki_page[Guide]({pages['Guide'].id}) @Sam Bee")
    assert reply.parent_comment_id == first.id
    assert reply.created_by == a.user.id and reply.imported_author_name == "Sam Bee"
    assert inline.content == "> Welcom\n\nTypo"


async def _upload_export(client, actor, zip_bytes, *, initiative_id, **form):
    return await client.post(
        actor.g("/imports/atlassian/export"),
        headers=actor.headers,
        data={"initiative_id": str(initiative_id), **form},
        files={"file": ("export.zip", zip_bytes, "application/zip")},
    )


async def test_a_confluence_export_holds_room_and_becomes_a_wiki(
    client, acting_user, session, monkeypatch, role_session
):
    """A Confluence export sent in pieces holds its length in the community's
    storage while it arrives, and stages like a fetched space. An upload that
    is not an export is refused up front. Confirmed, the export becomes a
    wiki with its tree, its people and its files in the chosen initiative,
    with no site and no token."""
    from sqlmodel import select

    from app.models.tenant.file import File
    from app.models.tenant.wiki import Wiki, WikiPage
    from app.services.import_engine.confluence_export_test import export_bytes
    from app.services.tenant import attachments
    from app.services.tenant.wikis import file_parent
    from app.testing.resumable import send_in_pieces

    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    b = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    export = export_bytes()

    upload_id = await send_in_pieces(
        client,
        a,
        export,
        purpose="atlassian_export",
        filename="export.zip",
        initiative_id=str(a.initiative.id),
    )
    assert await attachments.get_guild_storage_usage(a.guild.id) == len(export)

    resp = await client.post(
        a.g("/imports/atlassian/export"),
        headers=a.headers,
        data={"initiative_id": str(a.initiative.id), "upload_id": upload_id},
    )
    assert resp.status_code == 202, resp.text
    await _run_import_worker(monkeypatch, role_session)
    staged = (
        await client.get(a.g(f"/data-jobs/{resp.json()['id']}"), headers=a.headers)
    ).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    assert staged["plan"]["atlassian"]["pages"] == 4

    not_zip = await _upload_export(
        client, a, b"not a zip", initiative_id=a.initiative.id
    )
    assert not_zip.status_code == 400
    assert not_zip.json()["code"] == "IMPORT_ZIP_INVALID"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("notes.txt", "hello")
    no_pages = await _upload_export(
        client, a, buffer.getvalue(), initiative_id=a.initiative.id
    )
    assert no_pages.status_code == 400
    assert no_pages.json()["code"] == "IMPORT_ZIP_INVALID"

    resp = await _upload_export(client, a, export, initiative_id=a.initiative.id)
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["id"]

    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    summary = staged["plan"]["atlassian"]
    assert (summary["spaces"], summary["pages"]) == (1, 4)
    assert (summary["page_images"], summary["page_files"]) == (1, 1)
    assert {p["handle"] for p in staged["plan"]["people"]} == {"Robin Ade", "Sam Bee"}

    await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"people_map": {"Robin Ade": b.user.id}},
    )
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")

    session.expunge_all()
    wiki = (await session.exec(select(Wiki).where(Wiki.name == "Team Docs"))).one()
    assert wiki.initiative_id == a.initiative.id
    pages = {
        p.title: p
        for p in (
            await session.exec(select(WikiPage).where(WikiPage.wiki_id == wiki.id))
        ).all()
    }
    assert wiki.home_page_id == pages["Home"].id
    assert pages["Guide"].parent_page_id == pages["Home"].id
    assert pages["Home"].created_by == b.user.id
    file = (
        await session.exec(select(File).where(File.current_version_id.is_not(None)))
    ).one()
    assert file.current_version.original_filename == "spec.pdf"
    assert file_parent(wiki, file.id) == pages["Home"].id


@pytest.mark.parametrize("key_is_a_tag", [False, True])
async def test_a_confluence_page_points_its_jira_issues_at_the_tasks_they_became(
    client, acting_user, session, monkeypatch, role_session, key_is_a_tag
):
    """An issue the Jira import already brought over is found by the key it
    recorded, on its project's property or on the tag older imports left: the page's Jira macro becomes that task and its live status,
    and a plain link to it a mention of it. One that never came over keeps
    its link to Jira, and a status lozenge is a status in its colour."""
    from sqlmodel import select

    from app.models.tenant.property import PropertyType
    from app.models.tenant.wiki import Wiki, WikiPage
    from app.services.import_engine import source_api

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project, title="Task 1")
    if key_is_a_tag:
        key_tag = await create_tag(
            session,
            a.guild,
            initiative=a.initiative,
            name="Jira key",
            type=PropertyType.text,
        )
        await assign_tag(session, task, key_tag, commit=True, value_text="SCRUM-1")
    else:
        key = await create_property_definition(
            session, a.initiative, project=a.project, name="Jira key"
        )
        await create_property_value(session, task, key, value_text="SCRUM-1")

    site = _confluence_site(
        pages=[
            _confluence_page(
                1,
                "Roadmap",
                "<table><tr><td>"
                '<ac:structured-macro ac:name="jira">'
                '<ac:parameter ac:name="key">SCRUM-1</ac:parameter>'
                "</ac:structured-macro></td><td>"
                '<ac:structured-macro ac:name="jira">'
                '<ac:parameter ac:name="key">SCRUM-9</ac:parameter>'
                "</ac:structured-macro></td><td>"
                '<a href="https://acme.atlassian.net/browse/SCRUM-1">see SCRUM-1</a>'
                '</td><td><ac:structured-macro ac:name="status">'
                '<ac:parameter ac:name="colour">Green</ac:parameter>'
                '<ac:parameter ac:name="title">DONE</ac:parameter>'
                "</ac:structured-macro></td></tr></table>",
            )
        ],
        users={"acc-1": "Robin Ade"},
    )
    monkeypatch.setattr(source_api, "request_public_target", site)

    resp = await _start_confluence(client, a, initiative_id=a.initiative.id)
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["id"]
    await _run_import_worker(monkeypatch, role_session)
    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"), headers=a.headers, json={}
    )
    assert confirmed.status_code == 200, confirmed.text
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")

    session.expunge_all()
    wiki = (await session.exec(select(Wiki).where(Wiki.name == "Docs"))).one()
    page = (
        await session.exec(select(WikiPage).where(WikiPage.wiki_id == wiki.id))
    ).one()
    (table,) = page.content["root"]["children"]
    cells = [
        cell["children"][0]["children"] for cell in table["children"][0]["children"]
    ]
    found, missing, linked, lozenge = cells

    mention, _space, chip = found
    assert (mention["type"], mention["entityType"], mention["entityId"]) == (
        "entity-mention",
        "task",
        task.id,
    )
    assert (chip["type"], chip["chipKind"], chip["entityId"]) == (
        "smart-chip",
        "task:status",
        task.id,
    )
    assert missing[0]["type"] == "link"
    assert missing[0]["url"] == "https://acme.atlassian.net/browse/SCRUM-9"
    assert all(node["type"] != "smart-chip" for node in missing)
    assert linked == [
        {
            "type": "entity-mention",
            "version": 1,
            "entityType": "task",
            "entityId": task.id,
            "text": "see SCRUM-1",
        }
    ]
    assert lozenge == [
        {"type": "status", "version": 1, "text": "DONE", "color": "green"}
    ]
    assert "importJiraKey" not in str(page.content)


async def test_one_atlassian_import_joins_its_issues_and_pages_both_ways(
    client, acting_user, session, monkeypatch, role_session
):
    """Projects and spaces read together are joined whichever way they point:
    the page's Jira macro is the task and its live status, the issue's link
    to the page is a mention of the wiki page, and the page the issue lists
    under "Confluence pages" is related to its task. Found through the job
    itself — the Jira key property is unticked here, and it still joins."""
    import httpx2
    from sqlmodel import select

    from app.models.tenant.relationship import EntityRelationship
    from app.models.tenant.task import Task
    from app.models.tenant.wiki import WikiPage
    from app.services.import_engine import source_api

    page_url = "https://acme.atlassian.net/wiki/spaces/DOCS/pages/2/Guide"
    issue = _jira_issue("ACME-1", "Wire the thing")
    issue["fields"]["description"] = {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "Read "},
                    {
                        "type": "text",
                        "text": "the guide",
                        "marks": [{"type": "link", "attrs": {"href": page_url}}],
                    },
                ],
            }
        ],
    }
    jira = _jira_site(issues=[issue])
    confluence = _confluence_site(
        pages=[
            _confluence_page(
                2,
                "Guide",
                '<p>Tracked in <ac:structured-macro ac:name="jira">'
                '<ac:parameter ac:name="key">ACME-1</ac:parameter>'
                "</ac:structured-macro></p>",
            )
        ],
        users={"acc-1": "Robin Ade"},
    )

    async def both(method, url, *, headers=None, json=None, timeout=None, **kw):
        if url.endswith("/remotelink"):
            return httpx2.Response(
                200,
                json=[
                    {
                        "application": {"type": "com.atlassian.confluence"},
                        "object": {
                            "url": "https://acme.atlassian.net/wiki/pages/"
                            "viewpage.action?pageId=2",
                            "title": "Guide",
                        },
                    }
                ],
            )
        site = confluence if "/wiki/" in url else jira
        return await site(method, url, headers=headers, json=json, timeout=timeout)

    monkeypatch.setattr(source_api, "request_public_target", both)
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )

    resp = await client.post(
        a.g("/imports/atlassian/import"),
        headers=a.headers,
        json={
            "site_url": "https://acme.atlassian.net",
            "email": "someone@example.com",
            "api_token": "shhh",
            "initiative_id": a.initiative.id,
            "project_keys": ["ACME"],
            "space_keys": ["DOCS"],
        },
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["id"]
    await _run_import_worker(monkeypatch, role_session)
    staged = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert staged["status"] == DataJobStatus.staged.value, staged.get("error")
    summary = staged["plan"]["atlassian"]
    assert (summary["projects"], summary["tasks"]) == (1, 1)
    assert (summary["spaces"], summary["pages"]) == (1, 1)
    # The macro, the description's link and the "Confluence pages" entry.
    assert summary["cross_links"] == 3

    confirmed = await client.post(
        a.g(f"/imports/jobs/{job_id}/confirm"),
        headers=a.headers,
        json={"exclude_properties": ["Jira key"]},
    )
    assert confirmed.status_code == 200, confirmed.text
    await _run_import_worker(monkeypatch, role_session)
    done = (await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)).json()
    assert done["status"] == DataJobStatus.done.value, done.get("error")

    session.expunge_all()
    task = (
        await session.exec(select(Task).where(Task.title == "Wire the thing"))
    ).one()
    page = (await session.exec(select(WikiPage).where(WikiPage.title == "Guide"))).one()

    assert f"#wiki_page[the guide]({page.id})" in (task.description or "")
    (paragraph,) = page.content["root"]["children"]
    by_type = {node["type"]: node for node in paragraph["children"]}
    assert by_type["entity-mention"]["entityId"] == task.id
    assert by_type["smart-chip"]["entityId"] == task.id
    edges = (await session.exec(select(EntityRelationship))).all()
    ends = {
        frozenset({(e.source_type, e.source_id), (e.target_type, e.target_id)})
        for e in edges
        if e.relationship_type == "related_to"
    }
    assert frozenset({("task", task.id), ("wiki_page", page.id)}) in ends


# --- running imports side by side -------------------------------------------


_WIKI_ENVELOPE = {
    "type": "initiative-wiki",
    "schema_version": 1,
    "name": "Side by side",
    "pages": [{"title": "Aria", "slug": "aria", "position": 1}],
}


async def _queued(client, actor) -> int:
    response = await _import_envelope(
        client, actor, _WIKI_ENVELOPE, actor.initiative.id
    )
    assert response.status_code == 202, response.text
    return response.json()["id"]


async def _status(client, actor, job_id) -> str:
    job = (
        await client.get(actor.g(f"/data-jobs/{job_id}"), headers=actor.headers)
    ).json()
    return job["status"]


async def _user_sessions(monkeypatch, role_session, count):
    sessions = iter([await role_session("app_admin") for _ in range(count)])
    monkeypatch.setattr(
        import_worker, "_open_user_session", lambda _guild_id: next(sessions)
    )


async def test_imports_run_side_by_side_one_per_community_within_the_slots(
    client, acting_user, monkeypatch, role_session
):
    """One pass starts a job in each community, and neither waits for the
    other. A community runs one import at a time. A process starts no more
    jobs than its slots."""
    import asyncio

    monkeypatch.setattr(import_limits, "IMPORT_INLINE_MAX_ROWS", 0)
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    b = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    first, second = await _queued(client, a), await _queued(client, b)
    await _user_sessions(monkeypatch, role_session, 2)
    started = await import_worker.jobs.dispatch()
    assert len(started) == 2
    await asyncio.gather(*started)
    assert await _status(client, a, first) == DataJobStatus.done.value
    assert await _status(client, b, second) == DataJobStatus.done.value

    first, second = await _queued(client, a), await _queued(client, a)
    await _user_sessions(monkeypatch, role_session, 2)
    started = await import_worker.jobs.dispatch()
    assert len(started) == 1
    await asyncio.gather(*started)
    assert await _status(client, a, first) == DataJobStatus.done.value
    assert await _status(client, a, second) == DataJobStatus.queued.value
    await import_worker.jobs.process()
    assert await _status(client, a, second) == DataJobStatus.done.value

    monkeypatch.setattr(import_limits, "IMPORT_APPLY_SLOTS", 1)
    first, second = await _queued(client, a), await _queued(client, b)
    await _user_sessions(monkeypatch, role_session, 2)
    started = await import_worker.jobs.dispatch()
    assert len(started) == 1
    await asyncio.gather(*started)
    await import_worker.jobs.process()
    assert await _status(client, a, first) == DataJobStatus.done.value
    assert await _status(client, b, second) == DataJobStatus.done.value
