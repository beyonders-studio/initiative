"""Restoring the plug-ins a backup used (``export.plugins``).

The confirm step lists each plug-in in the manifest (:func:`plan`), says which
the community has and which it could not install now (:func:`offer`), and the
seat ticks those to install. Before anything else is written, each ticked one
it lacks is installed as the marketplace's install button installs it
(:func:`install_ticked`), so its plan, its billing and every gate the
marketplace holds an install to are asked here too; one refused is skipped
with the refusal's code, and so is one left unticked, whose rows the restore
then skips as it skips any tool or community row with no install to hold it.
An install the community already has is restored into as it is: its own
configuration stands.

Each initiative the restore makes is placed in the plug-ins the archive had
placed there (:func:`placed_in`). Once every item is written, the rules the
archive's roles held of each plug-in go on the roles of the same name in the
new initiatives, and the values each kept on the archive's items go on the
items they became, through the job's map from the ids the archive names to
the ones it wrote (:func:`apply_records`).

A container plug-in this project publishes that handed the backup its own
part (``export.plugins.hand_over``) is handed it back once everything is
written (:func:`hand_back`): the part is stored beside the restore with the
map from the ids the archive names to the ones the restore wrote, and the
plug-in's ``restore`` hook is queued behind its install's ``installed``.

The connections and configuration a plug-in was set up with are not
restored: the archive carries no credentials, so its connections are made
again. Neither are its scopes, which the seat grants it.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import CodedError
from app.core.messages import GuildMessages, ImportEngineMessages
from app.core.rules import SURFACE_PLUGINS
from app.models.platform.user import User
from app.models.tenant.guild_plugin import GuildPlugin
from app.schemas.tenant.backup_export import (
    BackupManifest,
    ManifestPlugin,
    PluginPartState,
)
from app.schemas.tenant.import_job import BackupPlanPlugin, EntryResult
from app.services.export.plugins import DATA_TYPE, INSTALL_TYPE, VALUES_TYPE, folder
from app.services.import_engine.context import ImportContext
from app.services.import_engine.contract import (
    EnvelopeImportResult,
    ImportEngineError,
)
from app.services.import_engine.zip_bounds import copy_member, read_json_member

logger = logging.getLogger(__name__)

#: The ``tool`` a plug-in's result is reported under.
PLUGIN_TOOL = "plugin"

#: The most listings one confirm may ask to install.
MAX_TICKED = 200


def plan(manifest: BackupManifest) -> list[BackupPlanPlugin]:
    """The plug-ins the confirm step lists, as the manifest names them."""
    return [
        BackupPlanPlugin(
            listing_uid=plugin.listing_uid,
            name=plugin.name,
            plugin_kind=plugin.plugin_kind,
            listing_version=plugin.listing_version,
        )
        for plugin in manifest.plugins
    ]


async def _present(session: AsyncSession, guild_id: int) -> dict[str, int]:
    """The community's installs that are there for it, by listing. One it
    uninstalled, waiting out its deletion window, is not, and nor is one the
    platform suspended or holds: the community sees nothing of either."""
    from app.services.marketplace.registration_lookup import install_state

    present: dict[str, int] = {}
    for row in await session.exec(select(GuildPlugin)):
        state = await install_state(
            row.definition, guild_id=guild_id, listing_uid=row.listing_uid
        )
        if not state.hidden:
            present[row.listing_uid] = int(row.id or 0)
    return present


async def offer(
    session: AsyncSession, plugins: list[BackupPlanPlugin], *, guild_id: int
) -> None:
    """Say of each plug-in whether the community ``session`` is routed into
    has it, and of one it lacks why it could not install it now."""
    from app.services.tenant import guild_plugins as guild_plugins_service

    if not plugins:
        return
    installed = await _present(session, guild_id)
    for plugin in plugins:
        plugin.installed = plugin.listing_uid in installed
        if plugin.installed:
            continue
        try:
            await guild_plugins_service.installable_listing(
                session, plugin.listing_uid, guild_id=guild_id
            )
        except CodedError as exc:
            plugin.unavailable = exc.code


@dataclass
class Folder:
    """One plug-in of the archive: its record in the manifest, what its
    folder's files hold (its install, its values by item ref, every part of
    them, and what its own data's ``data.json`` says), each file that could
    not be read, the install it is restored into once there is one, and what
    became of it."""

    plugin: ManifestPlugin
    install: dict[str, Any] | None = None
    values: dict[str, Any] = field(default_factory=dict)
    data: dict[str, Any] | None = None
    unread: list[EntryResult] = field(default_factory=list)
    install_id: int | None = None
    outcome: EntryResult | None = None

    def report(self, status: str, error: str | None = None, **made: int) -> None:
        self.outcome = EntryResult(
            path=f"{folder(self.plugin.listing_uid)}/",
            tool=PLUGIN_TOOL,
            type=PLUGIN_TOOL,
            title=self.plugin.name,
            status=status,
            error=error,
            detail=EnvelopeImportResult(
                entity_id=self.install_id, entity_title=self.plugin.name, created=made
            )
            if status == "created"
            else None,
        )


def read_folders(
    archive: zipfile.ZipFile, manifest: BackupManifest, max_json_bytes: int
) -> list[Folder]:
    """Each plug-in of the archive with its files, its values' parts merged.
    A file that is missing, unreadable or not what its part says is reported
    as skipped, with why; a plug-in's own data the archive does not hold is
    not looked for. Blocking."""
    folders = []
    for plugin in manifest.plugins:
        read = Folder(plugin)
        for part in plugin.parts:
            if part.state is not PluginPartState.included:
                continue
            payload, code = None, ImportEngineMessages.IMPORT_INVALID_ENVELOPE
            try:
                payload = read_json_member(archive, part.path, max_bytes=max_json_bytes)
            except ImportEngineError as exc:
                code = exc.code
            except Exception:
                pass
            held: dict[str, Any] = payload if isinstance(payload, dict) else {}
            items = held.get("items")
            if part.key == "install" and held.get("type") == INSTALL_TYPE:
                read.install = held
            elif (
                part.key == "values"
                and held.get("type") == VALUES_TYPE
                and isinstance(items, dict)
            ):
                read.values.update(items)
            elif part.key == "data" and held.get("type") == DATA_TYPE:
                read.data = held
            else:
                logger.info("backup import: plug-in file %s unreadable", part.path)
                read.unread.append(
                    EntryResult(
                        path=part.path,
                        tool=PLUGIN_TOOL,
                        type=part.key,
                        title=plugin.name,
                        status="skipped",
                        error=code,
                    )
                )
        folders.append(read)
    return folders


def ticked_listings(raw: Any) -> frozenset[str]:
    """What a confirm asked to install, read back defensively: anything that
    is not a list of listing uids is nothing ticked."""
    if not isinstance(raw, list):
        return frozenset()
    return frozenset(uid for uid in raw if isinstance(uid, str) and uid)


async def install_ticked(
    session: AsyncSession,
    *,
    user: User,
    guild_id: int,
    folders: list[Folder],
    ticked: frozenset[str],
) -> None:
    """Install each ticked plug-in the community lacks, as the marketplace's
    install button does, on the seat's own routing, and give each the
    install it is restored into: one it uninstalled within its deletion
    window is installed again, which calls the deletion off. The restore's
    routing is taken back after."""
    from app.api.deps import GuildAccessError, establish_guild_access
    from app.services.tenant import guild_plugins as guild_plugins_service

    present = await _present(session, guild_id)
    wanted = {
        each.plugin.listing_uid
        for each in folders
        if each.plugin.listing_uid in ticked and each.plugin.listing_uid not in present
    }
    refused: str | None = None
    if wanted:
        try:
            seat = await establish_guild_access(
                session,
                user,
                guild_id,
                on_behalf=True,
                for_settings=True,
                for_seat=True,
            )
        except GuildAccessError:
            seat = None
        if seat is None or not (seat.guild_seat and seat.grant_writes):
            refused = ImportEngineMessages.IMPORT_SUPERADMIN_REQUIRED
        elif SURFACE_PLUGINS in seat.closed_surfaces:
            refused = GuildMessages.COMMUNITY_SURFACE_CLOSED
    for each in folders:
        uid = each.plugin.listing_uid
        if uid in present:
            each.install_id = present[uid]
            each.report("created")
        elif uid not in wanted:
            each.report("skipped", ImportEngineMessages.IMPORT_PLUGIN_NOT_INSTALLED)
        elif refused is not None:
            each.report("skipped", refused)
        else:
            try:
                plugin = await guild_plugins_service.install_listing(
                    session,
                    uid,
                    guild_id=guild_id,
                    actor_user_id=user.id,
                    name=each.plugin.name,
                )
            except CodedError as exc:
                await session.rollback()
                each.report("skipped", exc.code)
                continue
            except Exception:
                logger.exception("backup import: plug-in %s not installed", uid)
                await session.rollback()
                each.report("failed", ImportEngineMessages.IMPORT_APPLY_FAILED)
                continue
            each.install_id = plugin.id
            each.report("created", installs=1)
    if wanted:
        await establish_guild_access(session, user, guild_id, on_behalf=True)


def placed_in(folders: list[Folder], initiative_id: int) -> set[str]:
    """The listings of the installs the archive had placed in the initiative
    that had ``initiative_id`` where it was exported, and which the restore
    holds an install of."""
    return {
        each.plugin.listing_uid
        for each in folders
        if each.install_id is not None
        and each.install is not None
        and initiative_id in (each.install.get("placed_initiative_ids") or [])
    }


async def apply_records(
    session: AsyncSession,
    *,
    guild_id: int,
    folders: list[Folder],
    context: ImportContext,
) -> None:
    """Once every item is written: the rules each plug-in's archive gave the
    roles of the initiatives the restore made, on the roles of the same name,
    and the values it kept on the items the restore wrote. Committed."""
    restored = [each for each in folders if each.install_id is not None]
    if not restored:
        return
    rules = await _apply_rules(session, restored, context)
    await session.commit()
    values = await _apply_values(session, restored, guild_id, context)
    for each in restored:
        install_id = int(each.install_id or 0)
        made = {
            "rules": rules.get(install_id, 0),
            "values": values.get(install_id, 0),
        }
        if each.outcome is not None and each.outcome.detail is not None:
            each.outcome.detail.created.update(
                {noun: count for noun, count in made.items() if count}
            )


async def _apply_rules(
    session: AsyncSession, restored: list[Folder], context: ImportContext
) -> dict[int, int]:
    """Each install's rules on the new initiatives' roles, by their names,
    where the install declares the permission. A rule for every initiative is
    the community's initiative defaults, restored with them."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlmodel import col

    from app.models.tenant.initiative import InitiativeRoleModel, InitiativeRule
    from app.services.tenant.guild_plugins import declared_permission_ids

    if not context.initiatives:
        return {}
    roles = {
        (role.initiative_id, role.name): int(role.id or 0)
        for role in await session.exec(
            select(InitiativeRoleModel).where(
                col(InitiativeRoleModel.initiative_id).in_(
                    list(context.initiatives.values())
                )
            )
        )
    }
    declared = await declared_permission_ids(session, "initiative")
    made: dict[int, int] = {}
    for each in restored:
        install_id = int(each.install_id or 0)
        for rule in (each.install or {}).get("permissions") or []:
            if not isinstance(rule, dict):
                continue
            source = rule.get("initiative_id")
            initiative_id = (
                context.initiatives.get(source) if isinstance(source, int) else None
            )
            role_id = roles.get((initiative_id, rule.get("role")))
            enabled, key = rule.get("enabled"), rule.get("permission")
            if (
                role_id is None
                or not isinstance(enabled, bool)
                or (install_id, key) not in declared
            ):
                continue
            await session.exec(
                pg_insert(InitiativeRule)
                .values(
                    initiative_id=initiative_id,
                    initiative_role_id=role_id,
                    install_id=install_id,
                    key=key,
                    enabled=enabled,
                )
                .on_conflict_do_update(
                    constraint="uq_initiative_rules_subject",
                    set_={"enabled": enabled},
                )
            )
            made[install_id] = made.get(install_id, 0) + 1
    return made


async def _apply_values(
    session: AsyncSession,
    restored: list[Folder],
    guild_id: int,
    context: ImportContext,
) -> dict[int, int]:
    """The values each install kept, on the items the job wrote of those the
    archive names, on the community's system session: the install's own
    values, which nobody but it writes through the app. A person a value
    names is placed as an assignee is."""
    from app.db import cohorts
    from app.db.request_context import SystemGuild
    from app.db.session import set_rls_context
    from app.services.export.backup_extras import parse
    from app.services.import_engine.common import load_guild_member_handles
    from app.services.import_engine.people import initiative_member_id
    from app.services.tenant import metadata as metadata_service

    carried = [each for each in restored if each.values]
    if not carried:
        return {}
    roster = await load_guild_member_handles(session, guild_id=guild_id)

    def person(handle: str) -> int | None:
        return initiative_member_id(
            handle, people=context.people, member_handles=roster
        )

    made: dict[int, int] = {}
    async with cohorts.system_session(guild_id) as system:
        await set_rls_context(system, SystemGuild(guild_id))
        for each in carried:
            install_id = int(each.install_id or 0)
            fields = await metadata_service.pinned_fields(system, install_id)
            for ref, held in each.values.items():
                parsed = parse(ref)
                endpoint = context.links.lookup(ref) if parsed else None
                if (
                    parsed is None
                    or endpoint is None
                    or getattr(endpoint.kind, "value", endpoint.kind) != parsed[0]
                ):
                    continue
                written = await metadata_service.restore_kept(
                    system,
                    install_id,
                    parsed[0],
                    endpoint.id,
                    held,
                    fields=fields,
                    person=person,
                )
                made[install_id] = made.get(install_id, 0) + written
        await system.commit()
    return made


async def hand_back(
    session: AsyncSession,
    *,
    guild_id: int,
    job_id: int,
    archive: zipfile.ZipFile,
    folders: list[Folder],
    context: ImportContext,
) -> None:
    """Once everything is written, hand each plug-in whose own data the
    archive holds, and which the restore holds an install of, its part back
    (``plugin_parts.queue_restore``), on the community's system session: the
    part's bytes, its format and schema version, and the map from the ids the
    archive names to the ones the restore wrote. One that is not a container
    this project publishes is handed nothing. A part that cannot be read is
    reported as skipped, with why.

    The map names initiatives and items by id, and members by what the
    plug-in calls them: the reference the archive held, by the member's
    handle there, to the plug-in's reference for whoever that handle is here
    (the people step's answer, else the member with the same handle), or
    null for somebody the restore did not bring across."""
    from app.db import cohorts
    from app.db.request_context import SystemGuild
    from app.db.session import set_rls_context
    from app.models.tenant.data_job import DataJob
    from app.services.export.limits import EXPORT_MAX_BACKUP_UPLOAD_BYTES
    from app.services.import_engine.common import load_guild_member_handles
    from app.services.marketplace import registration_lookup
    from app.services.tenant import plugin_parts

    carried = [each for each in folders if each.data is not None and each.install_id]
    if not carried:
        return
    roster = await load_guild_member_handles(session, guild_id=guild_id)
    ids = _written_ids(context)
    async with cohorts.system_session(guild_id) as system:
        await set_rls_context(system, SystemGuild(guild_id))
        job = await system.get(DataJob, job_id)
        for each in carried:
            install = await system.get(GuildPlugin, each.install_id)
            described = _described(each.data or {}, context)
            public_id = (
                None
                if install is None
                else registration_lookup.service_public_id(install.definition)
            )
            if job is None or install is None or public_id is None:
                continue
            if described is None:
                each.unread.append(
                    _unread(each, ImportEngineMessages.IMPORT_INVALID_ENVELOPE)
                )
                continue
            format, schema_version, initiative_id, members = described
            spool = await asyncio.to_thread(tempfile.NamedTemporaryFile, delete=False)
            path = Path(spool.name)
            try:
                with spool:
                    await asyncio.to_thread(
                        copy_member,
                        archive,
                        f"{folder(each.plugin.listing_uid)}/data",
                        spool,
                        max_bytes=EXPORT_MAX_BACKUP_UPLOAD_BYTES,
                    )
                await plugin_parts.queue_restore(
                    system,
                    guild_id=guild_id,
                    job=job,
                    install=install,
                    data=path,
                    format=format,
                    schema_version=schema_version,
                    id_map={
                        **ids,
                        "members": await _members(
                            members, guild_id, public_id, roster, context
                        ),
                    },
                    initiative_id=initiative_id,
                )
            except ImportEngineError, KeyError, zipfile.BadZipFile, OSError:
                logger.info("backup import: plug-in data %s unreadable", public_id)
                each.unread.append(
                    _unread(each, ImportEngineMessages.IMPORT_INVALID_ENVELOPE)
                )
            finally:
                await asyncio.to_thread(path.unlink, missing_ok=True)
        await system.commit()


def _unread(each: Folder, code: str) -> EntryResult:
    return EntryResult(
        path=f"{folder(each.plugin.listing_uid)}/data",
        tool=PLUGIN_TOOL,
        type="data",
        title=each.plugin.name,
        status="skipped",
        error=code,
    )


def _described(
    data: dict[str, Any], context: ImportContext
) -> tuple[str, int, int | None, dict[str, str]] | None:
    """What a ``data.json`` says, read back defensively: the part's format
    and schema version, the initiative its scope became here (``None`` for a
    community's), and the members by reference and handle. ``None`` when it
    says something else, or names an initiative the restore did not make."""
    part = data.get("part")
    scope = data.get("scope")
    members = data.get("members")
    if not isinstance(part, dict) or not isinstance(scope, dict):
        return None
    format, schema_version = part.get("format"), part.get("schema_version")
    if not isinstance(format, str) or not format or not isinstance(schema_version, int):
        return None
    source = scope.get("initiative_id")
    initiative_id = context.initiatives.get(source) if isinstance(source, int) else None
    if source is not None and initiative_id is None:
        return None
    named = {
        ref: handle
        for ref, handle in (members if isinstance(members, dict) else {}).items()
        if isinstance(ref, str) and isinstance(handle, str)
    }
    return format, schema_version, initiative_id, named


def _written_ids(context: ImportContext) -> dict[str, Any]:
    """The initiatives and items the restore wrote, by the ids the archive
    named them by: ``{"initiatives": {old: new}, "items": {kind: {old:
    new}}}``."""
    from app.services.export.backup_extras import parse

    items: dict[str, dict[str, int]] = {}
    for ref, endpoint in context.links.written():
        parsed = parse(ref)
        kind = getattr(endpoint.kind, "value", endpoint.kind)
        if parsed is not None and parsed[0] == kind:
            items.setdefault(kind, {})[str(parsed[1])] = endpoint.id
    return {
        "initiatives": {str(old): new for old, new in context.initiatives.items()},
        "items": items,
    }


async def _members(
    members: dict[str, str],
    guild_id: int,
    public_id: str,
    roster: dict[str, int],
    context: ImportContext,
) -> dict[str, str | None]:
    """Each reference the archive held to the plug-in's reference for the
    same person here, or ``None``."""
    from app.services.import_engine.people import initiative_member_id
    from app.services.marketplace import plugin_refs

    named: dict[int, str | None] = {}
    mapped: dict[str, str | None] = {}
    for ref, handle in members.items():
        user_id = initiative_member_id(
            handle, people=context.people, member_handles=roster
        )
        if user_id is None:
            mapped[ref] = None
            continue
        if user_id not in named:
            try:
                named[user_id] = await plugin_refs.ensure_plugin_ref(
                    guild_id=guild_id, public_id=public_id, user_id=user_id
                )
            except plugin_refs.PluginNameRefused:
                named[user_id] = None
        mapped[ref] = named[user_id]
    return mapped


__all__ = [
    "MAX_TICKED",
    "PLUGIN_TOOL",
    "Folder",
    "apply_records",
    "hand_back",
    "install_ticked",
    "offer",
    "placed_in",
    "plan",
    "read_folders",
    "ticked_listings",
]
