"""Each plug-in's folder in a backup: ``plugins/<listing_uid>/``.

Whatever its kind and whoever publishes it, what a plug-in keeps in Initiative
is backed up with the community:

* ``install.json`` is the install: its listing and version, kind, name,
  switches, configuration, where it is placed, and the permission rules its
  initiatives' roles and the community hold of it. A community backup writes
  one for every install; an initiative backup writes none, since what the
  community set up is a community backup's to carry, as its own files are
  (``guild_sections``).
* ``values/0001.json`` and on are what the install keeps on the items the
  archive carries, by each item's ref here (``task:12``), as the plug-in
  wrote them: in parts an import reads whole, as a scope's activity is
  (``backup_extras.bounded_parts``), one item's values never split.
* ``data`` is a container plug-in's own data, uploaded by the plug-in when the
  backup asked for it (:func:`hand_over`), and ``data.json`` beside it says
  what it is: the plug-in's format and schema version for it, its size, the
  scope it was asked for, and what the plug-in calls each member it may
  name, by the member's handle here, so a restore can name the same people.
  Only a container this project publishes is asked; another publisher's
  keeps its own data, and its part is ``kept_by_publisher``.

A tool plug-in's rows stay in their initiatives, and a tool_instance plug-in's
community rows in ``guild/``: the record names the listing, which is how a
restore knows whose they are.

Credentials never leave. Columns are selected rather than dumped, so
``secret_fields`` and ``connection_refs`` are not read; the secrets, the
members' connections and their consents are in tables no backup carries
(``guild_sections.EXEMPT``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db.query import ids_in
from app.models.tenant.data_job import DataJob
from app.models.tenant.guild_plugin import GuildPlugin
from app.schemas.tenant.backup_export import (
    BackupManifest,
    ManifestPerson,
    ManifestPlugin,
    ManifestPluginPart,
    PluginPartState,
)
from app.services.export.contract import RenderItem, RenderRequest

if TYPE_CHECKING:
    from app.services.tenant.plugin_parts import Part

INSTALL_TYPE = "plugin-install"
VALUES_TYPE = "plugin-values"
DATA_TYPE = "plugin-data"

#: How often a backup looks again at the parts it waits for.
PART_POLL_SECONDS = 5.0


def folder(listing_uid: str) -> str:
    return f"plugins/{listing_uid}"


def is_container(install: GuildPlugin) -> bool:
    """Whether the install is a container plug-in's, which keeps its data in
    a database of its own."""
    from app.services.marketplace import registration_lookup

    return registration_lookup.service_public_id(
        install.definition
    ) is not None and not registration_lookup.is_declarative(install.definition)


async def install_records(
    session: AsyncSession, installs: list[GuildPlugin]
) -> dict[int, dict[str, Any]]:
    """Each install's ``install.json``, by install id. Its rules name a role
    by its name in its initiative; one with no initiative is what members
    hold in every initiative."""
    from app.models.tenant.initiative import InitiativeRoleModel, InitiativeRule
    from app.services.tenant.guild_plugins import placements_by_install

    ids = [int(row.id or 0) for row in installs]
    placements = await placements_by_install(session, ids)
    rules: dict[int, list[dict[str, Any]]] = {}
    for rule, role_name in await session.exec(
        select(InitiativeRule, InitiativeRoleModel.name)
        .outerjoin(
            InitiativeRoleModel,
            col(InitiativeRoleModel.id) == InitiativeRule.initiative_role_id,
        )
        .where(ids_in(col(InitiativeRule.install_id), ids))
        .order_by(InitiativeRule.initiative_id, InitiativeRule.key)
    ):
        rules.setdefault(int(rule.install_id or 0), []).append(
            {
                "initiative_id": rule.initiative_id,
                "role": role_name,
                "permission": rule.key,
                "enabled": rule.enabled,
            }
        )
    return {
        int(row.id or 0): {
            "type": INSTALL_TYPE,
            "schema_version": 1,
            "listing_uid": row.listing_uid,
            "listing_version": row.listing_version,
            "plugin_kind": row.plugin_kind,
            "name": row.name,
            "enabled": row.enabled,
            "auto_update": row.auto_update,
            "config": dict(row.config or {}),
            "placed_initiative_ids": [
                placement.initiative_id for placement in placements.get(row.id, [])
            ],
            "every_initiative": row.every_initiative,
            "permissions": rules.get(int(row.id or 0), []),
        }
        for row in installs
    }


async def plugin_folders(
    session: AsyncSession,
    *,
    whole_community: bool,
    written: Mapping[str, set[int]],
    tool_listings: set[str],
    handle: Callable[[int], str | None],
) -> tuple[list[tuple[str, dict[str, Any]]], list[ManifestPlugin]]:
    """The files of each plug-in's folder, as ``(path, payload)``, and the
    manifest's record of each plug-in.

    ``whole_community`` is a community backup, which holds every install and
    its record. An initiative backup holds the plug-ins whose values its
    items carry, and the tool plug-ins whose rows it wrote
    (``tool_listings``). ``written`` is every item the archive wrote, by
    kind: the values carried are the ones on them, a person a value names
    by ``handle``."""
    from app.services.export.backup_extras import bounded_parts, ref_of
    from app.services.tenant import properties as properties_service

    installs = list(
        await session.exec(select(GuildPlugin).order_by(col(GuildPlugin.id)))
    )
    kept = await properties_service.kept_on(
        session, [int(row.id or 0) for row in installs], written, handle
    )
    if not whole_community:
        installs = [
            row
            for row in installs
            if row.id in kept or row.listing_uid in tool_listings
        ]
    records = await install_records(session, installs) if whole_community else {}
    files: list[tuple[str, dict[str, Any]]] = []
    listed: list[ManifestPlugin] = []
    for row in installs:
        install_id, base = int(row.id or 0), folder(row.listing_uid)
        parts: list[ManifestPluginPart] = []
        if install_id in records:
            path = f"{base}/install.json"
            files.append((path, records[install_id]))
            parts.append(ManifestPluginPart(key="install", path=path, count=1))
        items = {
            ref_of(kind, item): held
            for kind, by_id in kept.get(install_id, {}).items()
            for item, held in by_id.items()
        }
        for number, (held, _) in enumerate(
            bounded_parts(items, splittable=()), start=1
        ):
            path = f"{base}/values/{number:04d}.json"
            files.append(
                (
                    path,
                    {
                        "type": VALUES_TYPE,
                        "schema_version": 1,
                        "listing_uid": row.listing_uid,
                        "items": held,
                    },
                )
            )
            parts.append(ManifestPluginPart(key="values", path=path, count=len(held)))
        listed.append(
            ManifestPlugin(
                listing_uid=row.listing_uid,
                listing_version=row.listing_version,
                plugin_kind=row.plugin_kind,
                name=row.name,
                parts=parts,
            )
        )
    return files, listed


async def hand_over(
    session: AsyncSession,
    *,
    guild_id: int,
    job: DataJob,
    request: RenderRequest,
    heartbeat: Callable[[], Awaitable[None]],
) -> RenderRequest:
    """``request`` with each container plug-in's own part of the backup
    ``job`` renders: every container install a community backup holds, and
    those placed in an initiative an initiative backup holds.

    Those this project publishes are asked for their parts
    (``plugin_parts.ask_backup``) one at a time, each with what is left of the
    backup's upload limit, and the backup waits for each upload, beating
    ``heartbeat``, until it arrives or its deadline passes. An uploaded part
    goes in as ``data`` beside its ``data.json``; one past what was left is
    refused as it arrives and is ``too_large``. Any other container's part is
    ``kept_by_publisher``. Each is recorded in the manifest.
    ``session`` is the job's own, routed into the community, and holds the
    row ``heartbeat`` touches. A request with no manifest is not a backup's,
    and is answered as it is."""
    from app.services.export.limits import EXPORT_MAX_BACKUP_UPLOAD_BYTES
    from app.services.tenant import plugin_parts
    from app.services.tenant.guild_plugins import placements_by_install

    at = next(
        (n for n, item in enumerate(request.batch) if item.key == "manifest"), None
    )
    if at is None:
        return request
    manifest = BackupManifest.model_validate(request.batch[at].data)
    initiative_id = (
        manifest.initiatives[0].id
        if manifest.type == "initiative-backup" and manifest.initiatives
        else None
    )
    installs = [
        row
        for row in await session.exec(select(GuildPlugin).order_by(col(GuildPlugin.id)))
        if is_container(row)
    ]
    if initiative_id is not None:
        placed = await placements_by_install(
            session, [int(row.id or 0) for row in installs]
        )
        installs = [
            row
            for row in installs
            if any(p.initiative_id == initiative_id for p in placed.get(row.id, []))
        ]
    if not installs:
        return request

    left = EXPORT_MAX_BACKUP_UPLOAD_BYTES - sum(a.size_bytes for a in manifest.assets)
    parts: dict[int, Part] = {}
    for row in installs:
        # A part asked for while a restore is still writing it would miss
        # what that restore has yet to write.
        await _wait_for_restore(session, int(row.id or 0), heartbeat)
        # One at a time, so each is offered only what those before it left.
        asked = await plugin_parts.ask_backup(
            session,
            guild_id=guild_id,
            job=job,
            install=row,
            initiative_id=initiative_id,
            upload_limit=max(left, 0),
        )
        if asked is None:
            continue
        await _wait_for(session, job, {asked.part_id}, heartbeat)
        await plugin_parts.fail_overdue(session, job)
        await session.commit()
        await session.refresh(job)
        await session.commit()
        part = next(p for p in plugin_parts.parts_of(job) if p.id == asked.part_id)
        parts[int(row.id or 0)] = part
        if part.state is PluginPartState.included:
            left -= part.size or 0

    listed = {plugin.listing_uid: plugin for plugin in manifest.plugins}
    items = list(request.batch)
    for row in installs:
        base = folder(row.listing_uid)
        part = parts.get(int(row.id or 0))
        state = PluginPartState.kept_by_publisher if part is None else part.state
        if part is not None and state is PluginPartState.included:
            members = await _members(session, manifest, guild_id, row)
            items += _data_items(row, part, members, initiative_id)
        record = listed.get(row.listing_uid)
        if record is None:
            record = ManifestPlugin(
                listing_uid=row.listing_uid,
                listing_version=row.listing_version,
                plugin_kind=row.plugin_kind,
                name=row.name,
            )
            listed[row.listing_uid] = record
            manifest.plugins.append(record)
        record.parts.append(
            ManifestPluginPart(key="data", path=f"{base}/data.json", state=state)
        )
    items[at] = replace(items[at], data=manifest.model_dump(mode="json"))
    return replace(request, batch=tuple(items))


async def _wait_for(
    session: AsyncSession,
    job: DataJob,
    part_ids: set[str],
    heartbeat: Callable[[], Awaitable[None]],
) -> None:
    """Until none of ``part_ids`` is waiting before its deadline, reading the
    job again each time and beating ``heartbeat`` between, with no
    transaction held while it waits."""
    from app.services.tenant import plugin_parts

    while True:
        await session.refresh(job)
        await session.commit()
        now = datetime.now(UTC)
        if not any(
            part.id in part_ids
            and part.state is PluginPartState.pending
            and part.expires_at > now
            for part in plugin_parts.parts_of(job)
        ):
            return
        await heartbeat()
        await asyncio.sleep(PART_POLL_SECONDS)


async def _wait_for_restore(
    session: AsyncSession, install_id: int, heartbeat: Callable[[], Awaitable[None]]
) -> None:
    """Until no restore into the community is writing the install's part, for
    at most a backup part's deadline, beating ``heartbeat`` between looks,
    with no transaction held while it waits."""
    from app.services.tenant import plugin_parts

    until = datetime.now(UTC) + plugin_parts.BACKUP_DEADLINE
    while await plugin_parts.restoring(session, install_id):
        await session.commit()
        if datetime.now(UTC) >= until:
            return
        await heartbeat()
        await asyncio.sleep(PART_POLL_SECONDS)
    await session.commit()


async def _members(
    session: AsyncSession, manifest: BackupManifest, guild_id: int, install: GuildPlugin
) -> dict[str, str]:
    """What the install's plug-in calls each member of the community it has
    named, by the member's handle. Each joins the people the import asks
    about, since the plug-in's part may name them."""
    from app.core.user_display import handle_of
    from app.models.platform.user_profile_view import GuildMember, MemberProfile
    from app.services.marketplace import plugin_refs, registration_lookup

    public_id = registration_lookup.service_public_id(install.definition)
    refs = (
        await plugin_refs.member_refs(guild_id=guild_id, public_id=public_id)
        if public_id
        else {}
    )
    if not refs:
        return {}
    profiles = {
        int(profile.id): profile
        for profile in await session.exec(
            select(MemberProfile).where(
                ids_in(col(MemberProfile.id), set(refs.values())),
                col(MemberProfile.id).in_(select(GuildMember.id)),
            )
        )
    }
    known = {person.handle for person in manifest.people}
    members: dict[str, str] = {}
    for ref, user_id in refs.items():
        profile = profiles.get(user_id)
        if profile is None:
            continue
        members[ref] = handle = handle_of(profile)
        if handle not in known:
            known.add(handle)
            manifest.people.append(
                ManifestPerson(handle=handle, name=profile.display_name)
            )
    return members


def _data_items(
    install: GuildPlugin,
    part: Part,
    members: Mapping[str, str],
    initiative_id: int | None,
) -> list[RenderItem]:
    """A part's ``data``, copied from storage, and its ``data.json``."""
    base = folder(install.listing_uid)
    return [
        RenderItem(
            key=f"{base}/data",
            data={
                "storage_key": part.file_ref,
                "filename": "data",
                "content_type": "application/octet-stream",
            },
            filename=f"{base}/data",
            format="file",
        ),
        RenderItem(
            key=f"{base}/data.json",
            data={
                "type": DATA_TYPE,
                "schema_version": 1,
                "listing_uid": install.listing_uid,
                "part": {
                    "format": part.format,
                    "schema_version": part.schema_version,
                    "size": part.size,
                },
                "scope": {"initiative_id": initiative_id},
                "members": dict(members),
            },
            filename=f"{base}/data.json",
            format="json",
        ),
    ]


__all__ = [
    "DATA_TYPE",
    "INSTALL_TYPE",
    "VALUES_TYPE",
    "folder",
    "hand_over",
    "install_records",
    "is_container",
    "plugin_folders",
]
