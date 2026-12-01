"""The plug-ins a backup used, from the archive to a community restored from
it: a community backup writes each install's folder, whatever its kind and
publisher, with the values it keeps on the archive's items; an initiative
backup writes only those values; and a restore installs the plug-ins the seat
ticks through the marketplace's own install, places them in the initiatives it
makes and brings back what they held, while one it lacks and was not asked to
install, or cannot install, is skipped with the reason, its rows with it."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from typing import Any

import httpx2
import sqlalchemy as sa
from sqlmodel import col, select

from app.api.v1.tenant_endpoints.exports_test import _export, _rendered_zip
from app.api.v1.tenant_endpoints.imports_test import (
    _make_backup_zip,
    _minimal_manifest,
    _run_import_worker,
    _upload_backup,
)
from app.core.messages import ImportEngineMessages, MarketplaceMessages
from app.db.plugin_tools import provisioned_tools
from app.models.platform.guild import CommunityRole
from app.models.tenant.calendar import Calendar
from app.models.tenant.data_job import DataJobStatus
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.metadata import MetadataDefinition, MetadataType, MetadataValue
from app.models.tenant.plugin_placement import PluginPlacement
from app.models.tenant.task import Task
from app.services.export import backup_extras
from app.testing import COUNTERS_UID, add_counter, install_tool_plugin
from app.testing.factories import (
    create_guild_calendar,
    create_guild_plugin,
    create_marketplace_listing,
    create_task,
    route_session_to_guild,
)

CALENDAR_UID = "TESTCAPP000001"
THEIRS_UID = "NOTBUILTIN0001"
WHO_UID = "TESTWHQ0000001"
#: The value the install keeps on the task: arrays nested, empty and of
#: different sizes, which go back as they were.
_KEPT = [[1, 2], [], {"n": 3}]


async def _community(client: Any, session: Any, acting_user: Any) -> Any:
    """A community holding a built-in tool plug-in (Counters, with a group),
    a tool_instance plug-in (its calendar, holding "Holidays") and a
    third-party install, all placed in its initiative, and a value Counters
    keeps on a task of it: its seat, the task and the installs by listing."""
    seat = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    await install_tool_plugin(client, session, seat, placements=[seat.initiative.id])
    await add_counter(session, seat.guild.id, seat.initiative.id)
    await create_marketplace_listing(
        session,
        uid=CALENDAR_UID,
        public_id="test.community-calendar",
        kind="plugin",
        name="Community calendar",
        definition={
            "plugin_kind": "tool_instance",
            "tool": "calendar",
            "default_name": "Community calendar",
        },
    )
    response = await client.post(
        seat.g("/plugins/"),
        headers=seat.headers,
        json={"listing_uid": CALENDAR_UID, "placements": [seat.initiative.id]},
    )
    assert response.status_code == 201, response.text
    theirs = await create_guild_plugin(
        session,
        seat.guild,
        seat.user,
        definition={"plugin_kind": "service"},
        listing_uid=THEIRS_UID,
        name="GitHub",
        config={"repo": {"owner": "acme"}},
    )
    await route_session_to_guild(session, seat.guild.id)
    installs = {row.listing_uid: row for row in await session.exec(select(GuildPlugin))}
    await create_guild_calendar(
        session, seat.guild, seat.user, plugin=installs[CALENDAR_UID], name="Holidays"
    )
    task = await create_task(session, seat.project, title="Count the gold")
    await route_session_to_guild(session, seat.guild.id)
    score = MetadataDefinition(
        install_id=installs[COUNTERS_UID].id,
        key="score",
        name="score",
        type=MetadataType.json,
    )
    session.add(score)
    await session.flush()
    session.add(
        MetadataValue(
            entity_type="task",
            entity_id=task.id,
            property_id=score.id,
            value_json=_KEPT,
        )
    )
    session.add(PluginPlacement(install_id=theirs.id, initiative_id=seat.initiative.id))
    await session.commit()
    return seat, task, installs


def _rezipped(archive: zipfile.ZipFile, *, leave_out: str = "") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as copy:
        for name in archive.namelist():
            if name != leave_out:
                copy.writestr(name, archive.read(name))
    return buffer.getvalue()


async def _restore(
    client: Any,
    actor: Any,
    archive: bytes,
    monkeypatch: Any,
    role_session: Any,
    **confirm: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Upload ``archive`` as ``actor``, confirm it with ``confirm`` and run the
    worker: the staged plan and the finished job."""
    upload = await _upload_backup(client, actor, archive)
    assert upload.status_code == 201, upload.text
    staged = upload.json()
    confirmed = await client.post(
        actor.g(f"/imports/jobs/{staged['id']}/confirm"),
        headers=actor.headers,
        json=confirm,
    )
    assert confirmed.status_code == 200, confirmed.text
    await _run_import_worker(monkeypatch, role_session)
    job = (
        await client.get(actor.g(f"/data-jobs/{staged['id']}"), headers=actor.headers)
    ).json()
    assert job["status"] == DataJobStatus.done.value, job.get("error")
    return staged["plan"], job


def _plugin_entries(job: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        entry["path"]: entry
        for entry in job["result"]["entries"]
        if entry["tool"] == "plugin"
    }


async def test_a_community_backup_holds_every_install_and_what_it_keeps(
    client, session, acting_user, monkeypatch, role_session
):
    """Every install has its folder, a third-party one too, with its record
    and no credential, and nothing is skipped for being somebody else's. An
    initiative backup holds the values on its items and no install record."""
    seat, task, installs = await _community(client, session, acting_user)

    resp = await _export(client, seat, "community")
    archive = await _rendered_zip(client, seat, monkeypatch, role_session, resp)
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["schema_version"] == 2
    assert not [s for s in manifest["skipped"] if s["tool"] == "plugin"]
    assert "guild/plugins.json" not in archive.namelist()
    listed = {plugin["listing_uid"]: plugin for plugin in manifest["plugins"]}
    assert set(listed) == {COUNTERS_UID, CALENDAR_UID, THEIRS_UID}
    for uid, install in installs.items():
        record = json.loads(archive.read(f"plugins/{uid}/install.json"))
        assert record["plugin_kind"] == install.plugin_kind
        assert record["placed_initiative_ids"] == [seat.initiative.id]
        assert "secret_fields" not in record and "connection_refs" not in record
    theirs = json.loads(archive.read(f"plugins/{THEIRS_UID}/install.json"))
    assert theirs["config"] == {"repo": {"owner": "acme"}}
    values = json.loads(archive.read(f"plugins/{COUNTERS_UID}/values/0001.json"))
    assert values["items"] == {f"task:{task.id}": {"score": _KEPT}}
    assert [part["key"] for part in listed[COUNTERS_UID]["parts"]] == [
        "install",
        "values",
    ]
    assert {part["state"] for part in listed[COUNTERS_UID]["parts"]} == {"included"}

    resp = await _export(client, seat, "initiative", initiative_id=seat.initiative.id)
    archive = await _rendered_zip(client, seat, monkeypatch, role_session, resp)
    manifest = json.loads(archive.read("manifest.json"))
    names = archive.namelist()
    assert not [name for name in names if name.endswith("install.json")]
    assert f"plugins/{COUNTERS_UID}/values/0001.json" in names
    (counters,) = manifest["plugins"]
    assert (counters["listing_uid"], [p["key"] for p in counters["parts"]]) == (
        COUNTERS_UID,
        ["values"],
    )


async def test_a_restore_installs_what_is_ticked_and_brings_back_what_it_held(
    client, session, acting_user, monkeypatch, role_session
):
    """Restored into a fresh community with its plug-ins ticked, Counters and
    the calendar are installed and placed in the initiative the restore makes,
    and its counter group, its calendar and its value come back. The
    third-party plug-in, which this marketplace does not offer, is listed as
    such and skipped with the reason."""
    seat, _, _ = await _community(client, session, acting_user)
    resp = await _export(client, seat, "community")
    archive = await _rendered_zip(client, seat, monkeypatch, role_session, resp)
    other = await acting_user(guild_role=CommunityRole.superadmin)

    plan, job = await _restore(
        client,
        other,
        _rezipped(archive),
        monkeypatch,
        role_session,
        install_plugins=[COUNTERS_UID, CALENDAR_UID, THEIRS_UID],
    )
    offered = {plugin["listing_uid"]: plugin for plugin in plan["plugins"]}
    assert offered[COUNTERS_UID]["unavailable"] is None
    assert offered[CALENDAR_UID]["unavailable"] is None
    assert offered[THEIRS_UID]["unavailable"] == MarketplaceMessages.LISTING_NOT_FOUND
    assert not any(plugin["installed"] for plugin in offered.values())

    entries = _plugin_entries(job)
    assert entries[f"plugins/{COUNTERS_UID}/"]["status"] == "created"
    assert entries[f"plugins/{COUNTERS_UID}/"]["detail"]["created"] == {
        "installs": 1,
        "values": 1,
    }
    assert entries[f"plugins/{CALENDAR_UID}/"]["status"] == "created"
    assert (
        entries[f"plugins/{THEIRS_UID}/"]["status"],
        entries[f"plugins/{THEIRS_UID}/"]["error"],
    ) == ("skipped", MarketplaceMessages.LISTING_NOT_FOUND)
    (made,) = job["result"]["initiatives"]

    await route_session_to_guild(session, other.guild.id)
    installs = {row.listing_uid: row for row in await session.exec(select(GuildPlugin))}
    assert set(installs) == {COUNTERS_UID, CALENDAR_UID}
    placed = set(
        await session.exec(
            select(PluginPlacement.install_id).where(
                PluginPlacement.initiative_id == made["initiative_id"]
            )
        )
    )
    assert placed == {installs[COUNTERS_UID].id, installs[CALENDAR_UID].id}

    (tool,) = (await provisioned_tools(other.guild.id)).installed
    await route_session_to_guild(session, other.guild.id)
    (group,) = (
        await session.exec(
            sa.select(tool.table).where(
                tool.table.c.initiative_id == made["initiative_id"]
            )
        )
    ).all()
    assert group.name == "Scores"
    holidays = (
        await session.exec(
            select(Calendar).where(
                Calendar.name == "Holidays", col(Calendar.initiative_id).is_(None)
            )
        )
    ).one()
    assert holidays.id is not None
    restored_task = (
        await session.exec(select(Task).where(Task.title == "Count the gold"))
    ).one()
    value, key = (
        await session.exec(
            select(MetadataValue, MetadataDefinition.key)
            .join(
                MetadataDefinition,
                col(MetadataDefinition.id) == MetadataValue.property_id,
            )
            .where(
                MetadataValue.entity_type == "task",
                MetadataValue.entity_id == restored_task.id,
                MetadataDefinition.install_id == installs[COUNTERS_UID].id,
            )
        )
    ).one()
    assert (key, value.value_json) == ("score", _KEPT)


async def test_a_plugin_left_unticked_is_skipped_with_what_it_held(
    client, session, acting_user, monkeypatch, role_session
):
    """With nothing ticked, nothing is installed: each plug-in is skipped with
    the reason, and its counter group and community calendar with theirs."""
    seat, _, _ = await _community(client, session, acting_user)
    resp = await _export(client, seat, "community")
    archive = await _rendered_zip(client, seat, monkeypatch, role_session, resp)
    other = await acting_user(guild_role=CommunityRole.superadmin)

    _, job = await _restore(
        client, other, _rezipped(archive), monkeypatch, role_session
    )
    entries = _plugin_entries(job)
    assert {(entry["status"], entry["error"]) for entry in entries.values()} == {
        ("skipped", ImportEngineMessages.IMPORT_PLUGIN_NOT_INSTALLED)
    }
    assert job["result"]["per_tool"]["plugin"]["skipped"] == 3
    left_out = {
        entry["error"]
        for entry in job["result"]["entries"]
        if entry["tool"] not in ("plugin", "initiative", "community")
        and entry["status"] == "skipped"
    }
    assert left_out <= {
        ImportEngineMessages.IMPORT_TOOL_NOT_PLACED,
        ImportEngineMessages.IMPORT_UNKNOWN_TYPE,
    }
    assert left_out
    calendar_entry = next(
        entry for entry in job["result"]["entries"] if entry["title"] == "Holidays"
    )
    assert (calendar_entry["status"], calendar_entry["error"]) == (
        "skipped",
        ImportEngineMessages.IMPORT_TOOL_NOT_PLACED,
    )
    await route_session_to_guild(session, other.guild.id)
    assert not (await session.exec(select(GuildPlugin))).all()


async def test_a_version_one_backup_restores_as_it_did(
    client, session, acting_user, monkeypatch, role_session
):
    """An archive from before plug-ins had folders, its plug-ins in a file of
    the community's that no restore read, restores its content and installs
    nothing."""
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    manifest = _minimal_manifest()
    manifest["type"] = "guild-backup"
    manifest["guild_sections"] = [
        {"key": "plugins", "path": "guild/plugins.json", "count": 1}
    ]
    archive = _make_backup_zip(
        manifest,
        {
            "guild/plugins.json": json.dumps(
                {
                    "type": "guild-plugins",
                    "schema_version": 3,
                    "plugins": [{"listing_uid": COUNTERS_UID, "name": "Counters"}],
                }
            ).encode()
        },
    )
    plan, job = await _restore(
        client,
        seat,
        archive,
        monkeypatch,
        role_session,
        install_plugins=[COUNTERS_UID],
    )
    assert plan["plugins"] == []
    assert len(job["result"]["initiatives"]) == 1
    assert not _plugin_entries(job)
    await route_session_to_guild(session, seat.guild.id)
    assert not (await session.exec(select(GuildPlugin))).all()


async def test_values_in_parts_restore_whole_and_a_part_unread_is_said(
    client, session, acting_user, monkeypatch, role_session
):
    """Values too many for one file go in parts, each listed in the manifest,
    and a restore puts back every part's. A part it cannot read is reported
    skipped with why, and the rest still come back."""
    seat, task, _ = await _community(client, session, acting_user)
    second = await create_task(session, seat.project, title="Count the silver")
    await route_session_to_guild(session, seat.guild.id)
    score = (
        await session.exec(
            select(MetadataDefinition).where(MetadataDefinition.key == "score")
        )
    ).one()
    session.add(
        MetadataValue(
            entity_type="task",
            entity_id=second.id,
            property_id=score.id,
            value_json={"n": 5},
        )
    )
    await session.commit()
    monkeypatch.setattr(backup_extras, "PART_BUDGET_BYTES", 64)
    resp = await _export(client, seat, "community")
    archive = await _rendered_zip(client, seat, monkeypatch, role_session, resp)
    manifest = json.loads(archive.read("manifest.json"))
    (counters,) = (p for p in manifest["plugins"] if p["listing_uid"] == COUNTERS_UID)
    parts = [part for part in counters["parts"] if part["key"] == "values"]
    assert [(part["path"], part["count"]) for part in parts] == [
        (f"plugins/{COUNTERS_UID}/values/0001.json", 1),
        (f"plugins/{COUNTERS_UID}/values/0002.json", 1),
    ]
    folder = f"plugins/{COUNTERS_UID}/"

    whole = await acting_user(guild_role=CommunityRole.superadmin)
    _, job = await _restore(
        client,
        whole,
        _rezipped(archive),
        monkeypatch,
        role_session,
        install_plugins=[COUNTERS_UID],
    )
    assert _plugin_entries(job)[folder]["detail"]["created"]["values"] == 2

    partial = await acting_user(guild_role=CommunityRole.superadmin)
    _, job = await _restore(
        client,
        partial,
        _rezipped(archive, leave_out=parts[1]["path"]),
        monkeypatch,
        role_session,
        install_plugins=[COUNTERS_UID],
    )
    entries = _plugin_entries(job)
    assert (
        entries[parts[1]["path"]]["status"],
        entries[parts[1]["path"]]["error"],
    ) == (
        "skipped",
        ImportEngineMessages.IMPORT_INVALID_ENVELOPE,
    )
    assert entries[folder]["detail"]["created"]["values"] == 1
    await route_session_to_guild(session, partial.guild.id)
    kept = (
        await session.exec(
            select(Task.title)
            .join(MetadataValue, col(MetadataValue.entity_id) == Task.id)
            .where(MetadataValue.entity_type == "task")
        )
    ).all()
    assert kept == [task.title]


async def test_a_plugin_in_its_deletion_window_is_offered_and_installed_again(
    client, session, acting_user, monkeypatch, role_session
):
    """A tool plug-in the community uninstalled is offered while its install
    waits out the deletion window, and ticking it installs it again, which
    calls the deletion off, so what it held comes back into it."""
    seat, _, installs = await _community(client, session, acting_user)
    resp = await _export(client, seat, "community")
    archive = await _rendered_zip(client, seat, monkeypatch, role_session, resp)
    counters = installs[COUNTERS_UID].id
    removed = await client.delete(
        seat.g(f"/plugins/{counters}"),
        headers=seat.headers,
        params={"delete_content": "true"},
    )
    assert removed.status_code == 204, removed.text

    plan, job = await _restore(
        client,
        seat,
        _rezipped(archive),
        monkeypatch,
        role_session,
        install_plugins=[COUNTERS_UID],
    )
    offered = {plugin["listing_uid"]: plugin for plugin in plan["plugins"]}
    assert (
        offered[COUNTERS_UID]["installed"],
        offered[COUNTERS_UID]["unavailable"],
    ) == (
        False,
        None,
    )
    assert offered[CALENDAR_UID]["installed"] is True
    entry = _plugin_entries(job)[f"plugins/{COUNTERS_UID}/"]
    assert (entry["status"], entry["detail"]["created"]["installs"]) == ("created", 1)
    listed = await client.get(seat.g("/plugins/"), headers=seat.headers)
    assert counters in {plugin["id"] for plugin in listed.json()["items"]}
    (group,) = (e for e in job["result"]["entries"] if e["title"] == "Scores")
    assert group["status"] == "created", group


async def test_a_person_named_only_in_a_plugin_value_is_asked_about_and_placed(
    client, session, acting_user, monkeypatch, role_session
):
    """Somebody a plug-in's value names, and nothing else in the backup does,
    is on the people step, and the value names whoever they are mapped to."""
    from app.core.user_display import handle_of

    definition = {
        "plugin_kind": "service",
        "fields": [{"key": "owner", "kind": "user_reference", "on": ["task"]}],
    }
    seat = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    named = await acting_user(guild_role=CommunityRole.member, guild=seat.guild)
    plugin = await create_guild_plugin(
        session, seat.guild, seat.user, definition=definition, listing_uid=WHO_UID
    )
    task = await create_task(session, seat.project, title="Who has the keys")
    await route_session_to_guild(session, seat.guild.id)
    owner = MetadataDefinition(
        install_id=plugin.id,
        key="owner",
        name="owner",
        type=MetadataType.user_reference,
        shown_on=["task"],
    )
    session.add(owner)
    await session.flush()
    session.add(
        MetadataValue(
            entity_type="task",
            entity_id=task.id,
            property_id=owner.id,
            value_user_id=named.user.id,
        )
    )
    await session.commit()
    handle = handle_of(named.user)
    resp = await _export(client, seat, "community")
    archive = await _rendered_zip(client, seat, monkeypatch, role_session, resp)
    manifest = json.loads(archive.read("manifest.json"))
    assert handle in [person["handle"] for person in manifest["people"]]

    other = await acting_user(guild_role=CommunityRole.superadmin)
    there = await acting_user(guild_role=CommunityRole.member, guild=other.guild)
    await create_guild_plugin(
        session, other.guild, other.user, definition=definition, listing_uid=WHO_UID
    )
    plan, _ = await _restore(
        client,
        other,
        _rezipped(archive),
        monkeypatch,
        role_session,
        people_map={handle: there.user.id},
    )
    assert handle in [person["handle"] for person in plan["people"]]
    await route_session_to_guild(session, other.guild.id)
    placed = (
        await session.exec(
            select(MetadataValue.value_user_id)
            .join(Task, col(Task.id) == MetadataValue.entity_id)
            .where(
                MetadataValue.entity_type == "task", Task.title == "Who has the keys"
            )
        )
    ).one()
    assert placed == there.user.id


class _Hoard:
    """Our container plug-in's hook route: it answers ``backup`` by uploading
    its part through the address it was given, and keeps every body it is
    sent, by hook."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.sent: dict[str, list[dict[str, Any]]] = {}
        self.uploads: list[asyncio.Task] = []

    async def handle(self, request: httpx2.Request) -> httpx2.Response:
        hook = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}")
        self.sent.setdefault(hook, []).append(body)
        if hook == "backup":
            self.uploads.append(asyncio.create_task(self._upload(body["backup"])))
            return httpx2.Response(202)
        return httpx2.Response(202 if hook == "restore" else 204)

    async def _upload(self, backup: dict[str, Any]) -> None:
        upload = backup["upload"]
        response = await self.client.put(
            httpx2.URL(upload["url"]).path,
            content=b"hoard rows",
            headers={
                "Authorization": f"Bearer {upload['token']}",
                "Content-Type": "application/octet-stream",
                "Initiative-Part-Format": "hoard-dump",
                "Initiative-Part-Schema-Version": "3",
            },
        )
        assert response.status_code == 204, response.text


async def _expire(guild_id: int) -> None:
    """One visit of the community's data job expiry sweep."""
    from app.db import cohorts
    from app.db.request_context import SystemGuild
    from app.db.session import set_rls_context
    from app.services import data_jobs

    async with cohorts.system_session(guild_id) as system:
        await set_rls_context(system, SystemGuild(guild_id))
        await data_jobs.expire_files(system, guild_id)


async def test_our_container_hands_its_own_data_over_and_takes_it_back(
    client, session, acting_user, monkeypatch, role_session
):
    """A container we publish uploads its part when a backup asks, and the
    archive holds it beside ``data.json``, with what the plug-in calls each
    member it named; another publisher's container keeps its own. Once the
    backup is over its part's file goes. Restored elsewhere, the part goes
    back to the plug-in with the map from the archive's initiatives, items and
    members to the restore's, a member the restore did not bring across
    mapping to nothing; past its deadline, the part fails and its files go."""
    from app.core.user_display import handle_of
    from app.services.export import plugins as export_plugins
    from app.services.marketplace import plugin_refs
    from app.services.marketplace.registration_lookup import invalidate_registrations
    from app.services.storage import get_guild_storage
    from app.services.tenant import plugin_connection_flows
    from app.services.tenant import plugin_parts_test as parts_test

    parts_test.sign_and_resolve(monkeypatch)
    monkeypatch.setattr(export_plugins, "PART_POLL_SECONDS", 0.01)
    hoard = _Hoard(client)
    monkeypatch.setattr(
        plugin_connection_flows, "http_transport", httpx2.MockTransport(hoard.handle)
    )
    seat = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    gone = await acting_user(guild_role=CommunityRole.member, guild=seat.guild)
    task = await create_task(session, seat.project, title="Weigh the tea")
    ours = await parts_test.container(session, seat.guild, seat.user)
    theirs = await parts_test.container(
        session,
        seat.guild,
        seat.user,
        public_id=parts_test.THEIRS,
        uid=parts_test.THEIRS_UID,
    )
    seat_ref = await plugin_refs.ensure_plugin_ref(
        guild_id=seat.guild.id, public_id=parts_test.OURS, user_id=seat.user.id
    )
    gone_ref = await plugin_refs.ensure_plugin_ref(
        guild_id=seat.guild.id, public_id=parts_test.OURS, user_id=gone.user.id
    )

    resp = await _export(client, seat, "community")
    backup_id = resp.json()["id"]
    archive = await _rendered_zip(client, seat, monkeypatch, role_session, resp)

    (asked,) = hoard.sent["backup"]
    assert asked["backup"]["scope"] == {"initiative_id": None}
    base = f"plugins/{parts_test.OURS_UID}"
    assert archive.read(f"{base}/data") == b"hoard rows"
    described = json.loads(archive.read(f"{base}/data.json"))
    assert described["part"] == {
        "format": "hoard-dump",
        "schema_version": 3,
        "size": len(b"hoard rows"),
    }
    assert described["scope"] == {"initiative_id": None}
    assert described["members"] == {
        seat_ref: handle_of(seat.user),
        gone_ref: handle_of(gone.user),
    }
    manifest = json.loads(archive.read("manifest.json"))
    listed = {plugin["listing_uid"]: plugin for plugin in manifest["plugins"]}
    assert listed[parts_test.OURS_UID]["parts"][-1] == {
        "key": "data",
        "path": f"{base}/data.json",
        "count": 0,
        "state": "included",
    }
    assert listed[parts_test.THEIRS_UID]["parts"][-1]["state"] == "kept_by_publisher"
    assert f"plugins/{parts_test.THEIRS_UID}/data" not in archive.namelist()
    assert handle_of(gone.user) in [person["handle"] for person in manifest["people"]]
    assert theirs.id is not None

    stored = await parts_test.raw_parts(session, seat.guild.id, backup_id)
    (kept,) = stored.values()
    await _expire(seat.guild.id)
    assert get_guild_storage(seat.guild.id).open_readable(kept["file_ref"]) is None
    (closed,) = (await parts_test.raw_parts(session, seat.guild.id, backup_id)).values()
    assert (closed["state"], closed["file_ref"]) == ("included", None)

    # An initiative backup asks for that initiative's part, of a container
    # placed there.
    await route_session_to_guild(session, seat.guild.id)
    session.add(PluginPlacement(install_id=ours.id, initiative_id=seat.initiative.id))
    await session.commit()
    resp = await _export(client, seat, "initiative", initiative_id=seat.initiative.id)
    await _rendered_zip(client, seat, monkeypatch, role_session, resp)
    assert hoard.sent["backup"][-1]["backup"]["scope"] == {
        "initiative_id": seat.initiative.id
    }

    other = await acting_user(guild_role=CommunityRole.superadmin)
    there = await acting_user(guild_role=CommunityRole.member, guild=other.guild)
    await create_guild_plugin(
        session,
        other.guild,
        other.user,
        definition={
            "plugin_kind": "service",
            "service": {"public_id": parts_test.OURS},
        },
        listing_uid=parts_test.OURS_UID,
    )
    invalidate_registrations()
    _, job = await _restore(
        client,
        other,
        _rezipped(archive),
        monkeypatch,
        role_session,
        people_map={handle_of(seat.user): there.user.id},
    )
    assert job["plugin_parts"] == [
        {"listing_uid": parts_test.OURS_UID, "name": "Test plug-in", "state": "pending"}
    ]
    (made,) = job["result"]["initiatives"]

    await parts_test.visit(other.guild.id)
    (sent,) = hoard.sent["restore"]
    restore = sent["restore"]
    assert (restore["format"], restore["schema_version"]) == ("hoard-dump", 3)
    auth = {"Authorization": f"Bearer {restore['download']['token']}"}
    data = await client.get(httpx2.URL(restore["download"]["url"]).path, headers=auth)
    assert data.content == b"hoard rows"
    id_map = (
        await client.get(httpx2.URL(restore["id_map"]["url"]).path, headers=auth)
    ).json()
    await route_session_to_guild(session, other.guild.id)
    restored_task = (
        await session.exec(select(Task).where(Task.title == "Weigh the tea"))
    ).one()
    there_ref = await plugin_refs.ensure_plugin_ref(
        guild_id=other.guild.id, public_id=parts_test.OURS, user_id=there.user.id
    )
    assert id_map["initiatives"] == {str(seat.initiative.id): made["initiative_id"]}
    assert id_map["items"]["task"] == {str(task.id): restored_task.id}
    assert id_map["members"] == {seat_ref: there_ref, gone_ref: None}

    await parts_test.overdue(session, other.guild.id, job["id"])
    await _expire(other.guild.id)
    (part,) = (await parts_test.raw_parts(session, other.guild.id, job["id"])).values()
    assert (part["state"], part["file_ref"], part["id_map_ref"]) == (
        "failed",
        None,
        None,
    )
