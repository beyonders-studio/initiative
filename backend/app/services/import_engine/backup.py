"""Backup-zip import: plan (pre-flight summary from ``manifest.json``) and
apply (the worker-side restore).

A backup is the export engine's zip: per-tool JSON envelopes under
``initiatives/{id}-{slug}/…`` indexed by a root manifest, plus optional
upload blobs under ``assets/``. Import creates **new initiatives** (names
suffixed on collision, tool switches from the manifest, the importer becomes
manager) — never merges — and dispatches every entry to the per-type
importer registry, so an envelope imports identically whether it arrives
alone or inside a backup.

How it runs:
* the zip is opened and each member read through ``zip_bounds``: the central
  directory is checked (member count, total declared size, relative names)
  before any member is read, and every member is read up to its cap;
* the plan step reads ONLY ``manifest.json`` — milliseconds, so it runs in
  the upload request (off the event loop);
* apply re-verifies the creator is a REAL guild admin (fail closed on
  revocation), restores assets under their original storage keys (embedded
  editor-state references resolve without rewriting) through
  ``archive_assets`` — each file checked for what it is, per-key dedup,
  storage-quota enforcement — and applies entries in per-entry savepoints —
  one corrupt entry fails alone, the job still completes with a report;
* long applies commit per chunk and refresh ``establish_guild_access``
  (RLS context is valid for at most RLS_CONTEXT_MAX_AGE_SECONDS).
"""

from __future__ import annotations

import asyncio
import logging
import re
import zipfile
from collections.abc import Awaitable, Callable, Collection
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO

from pydantic import ConfigDict, Field
from sqlmodel import col, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.messages import ImportEngineMessages
from app.core.references import format_ref
from app.core.relationships import RelationshipType
from app.core.rules import SURFACE_PLUGINS
from app.core.search import SearchEntityType
from app.core.tool_set import BUILTIN_TOOLS, ToolSet
from app.core.tools import BULK_EXPORT_TOOLS, Tool, tool_envelope_type
from app.db import gucs
from app.db.query import ids_in
from app.db.session import raise_flag, routed_guild_id, routed_tools
from app.models.platform.user import User
from app.models.tenant._mixins import ActorKind
from app.models.tenant.data_job import DataJob, DataJobDirection, DataJobStatus
from app.models.tenant.form import Form
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.initiative import Initiative
from app.models.tenant.resource_grant import ResourceAccessLevel, ResourceGrant
from app.schemas.base import SanitizedBaseModel
from app.schemas.tenant.backup_export import (
    BACKUP_SCHEMA_VERSION,
    MIN_SUPPORTED_IMPORT_VERSION,
    BackupManifest,
    ManifestEntry,
    ManifestInitiative,
)
from app.schemas.tenant.folder import FolderTool
from app.schemas.tenant.import_envelopes import EnvelopePropertyValue
from app.schemas.tenant.import_job import (
    BackupImportPlan,
    BackupImportResult,
    BackupPlanInitiative,
    BackupPlanPerson,
    EntryResult,
)
from app.schemas.tenant.project_export import ProjectExportPropertyDefinition
from app.services import audit as audit_service
from app.services.export.adapters.installed import envelope_type
from app.services.export.envelope import column_values
from app.services.import_engine import archive_stamps, backup_extras
from app.services.import_engine import engine as import_engine
from app.services.import_engine import limits as import_limits
from app.services.import_engine import plugins as import_plugins
from app.services.import_engine.archive_assets import (
    ArchiveAsset,
    remove_written,
    restore_assets,
)
from app.services.import_engine.common import (
    decode_property_value,
    handle_key,
    load_guild_member_handles,
    load_initiative_member_handles,
    unique_name,
)
from app.services.import_engine.context import (
    ImportContext,
    excluded_property_names,
    exported_from_here,
)
from app.services.import_engine.contract import (
    EnvelopeImportResult,
    ImportEngineError,
)
from app.services.import_engine.links import resolve_page_links
from app.services.import_engine.references import resolve_references
from app.services.import_engine.zip_bounds import (
    json_cap,
    open_zip,
    read_json_member,
    read_member,
)
from app.services.marketplace.publish_profile import shift_dates
from app.services.tenant import folders as folders_service
from app.services.tenant import pins as pins_service
from app.services.tenant.attachments import claim_shown

# Apply order within an initiative — convention, not correctness (cross-tool
# references in envelopes are display text only).
# Derived from the same set the export side writes, so a tool cannot be
# exported into an envelope this refuses to read back.
_TOOL_ORDER = tuple(t.value for t in BULK_EXPORT_TOOLS)

#: A counter group's envelope in a backup made before Counters became a
#: plug-in. It is skipped, and its result says why.
_BUILTIN_COUNTER_GROUP = "initiative-counter-group"

# An initiative's own files: what it is shaped like, rather than anything made
# inside it. They carry no Tool and no registry importer — like ``file``
# entries, they are applied here — and they go FIRST, because the content
# behind them refers to what they establish: a value binds to a property
# definition, a member holds a role, and an item is put in its folder. Its
# collections go LAST: each is put together from files the entries before it
# made.
_STRUCTURAL_TOOL = "initiative"
#: The ``tool`` of the community's own files that sit beside its rows of no
#: initiative (``guild/sharing.json``, ``guild/activity.json``).
_COMMUNITY_TOOL = "community"
_COLLECTIONS_TYPE = "initiative-collections"
_FOLDERS_TYPE = "initiative-folders"
_STRUCTURAL_TYPES = frozenset(
    {
        "initiative-structure",
        "initiative-properties",
        _COLLECTIONS_TYPE,
        _FOLDERS_TYPE,
        backup_extras.SHARING_TYPE,
        backup_extras.LAYOUTS_TYPE,
        backup_extras.ACTIVITY_TYPE,
    }
)
#: The structural files applied after an initiative's content, in this
#: order: its sharing, before anything reads who may open what; its
#: collections, put together from its files; its shared layouts; and its
#: activity, which writes on everything before it.
_AFTER_CONTENT = (
    backup_extras.SHARING_TYPE,
    _COLLECTIONS_TYPE,
    backup_extras.LAYOUTS_TYPE,
    backup_extras.ACTIVITY_TYPE,
)


#: The community's own files an import reads (``backup_extras``).
_APPLIED_SECTIONS = frozenset({"tags", "settings", "images", "initiative_defaults"})

#: The tools whose rows may belong to the whole community.
_COMMUNITY_ROW_TOOLS = tuple(
    tool for tool in Tool if tool.spec.community_rows is not None
)

#: The community's own files beside its rows of no initiative.
_COMMUNITY_TYPES = frozenset({backup_extras.SHARING_TYPE, backup_extras.ACTIVITY_TYPE})


def _apply_order(entry: ManifestEntry) -> int:
    """Where an entry falls in its initiative's apply: its shape first, then
    its tools in tool order, then what is written about its content."""
    if entry.type in _AFTER_CONTENT:
        return len(_TOOL_ORDER) + 1 + _AFTER_CONTENT.index(entry.type)
    if entry.tool in (_STRUCTURAL_TOOL, _COMMUNITY_TOOL):
        return -1
    if entry.tool in _TOOL_ORDER:
        return _TOOL_ORDER.index(entry.tool)
    return len(_TOOL_ORDER)


# Refresh the routed session's authorization context this often (see the
# export backup adapter's identical constant).
_REFRESH_EVERY = 25

_MANIFEST_NAME = "manifest.json"

#: What "filed in" means, per kind of far end. A file in a wiki is a
#: ``part_of`` — the wiki is a place, and the file is one of the things
#: in it, which is exactly the edge ``wikis.linked_files`` reads.
#:
#: One kind, because ``attach_to`` names another manifest ENTRY, and a wiki is
#: the only place a file can be filed that is an entry of its own. A task is
#: not: it lives inside its project's envelope, so a file attached to a
#: task is a link the envelope asserts by ref, not a placement recorded here.
#: A kind nothing here names is left alone rather than guessed at.
_ATTACH_RELATIONSHIPS: dict[str, RelationshipType] = {
    "wiki": RelationshipType.part_of,
}

#: The oldest release whose archives this one restores: one from before it
#: names tools, kinds and references as they were then.
ARCHIVE_FLOOR = (0, 78, 0)


def _release(version: object) -> tuple[int, int, int]:
    """A release's ``major.minor.patch``; ``(0, 0, 0)`` when it names none."""
    found = (
        re.match(r"(\d+)\.(\d+)\.(\d+)", version) if isinstance(version, str) else None
    )
    if found is None:
        return (0, 0, 0)
    return (int(found[1]), int(found[2]), int(found[3]))


def _entry_ref(path: str) -> str:
    """The name an entry answers to inside one job.

    Namespaced so it cannot collide with an external ref an envelope chose
    for itself (``"jira:ACME-123"``) — both live in the same map, because
    both are "a name that resolves to a row once the import has run"."""
    return f"entry:{path}"


def _entry_tool(entry: ManifestEntry) -> str:
    """The tool this entry becomes: a file entry is a file whatever tool it
    was filed under; everything else is its own tool."""
    return Tool.file.value if entry.type == "file" else entry.tool


def _entry_kind(entry: ManifestEntry) -> SearchEntityType | None:
    """What kind of thing this entry becomes (:func:`_entry_tool`). A tool
    this build has no endpoint kind for cannot be an end of an edge, which is
    a reason to skip it rather than to fail the restore."""
    try:
        return SearchEntityType(_entry_tool(entry))
    except ValueError:
        return None


logger = logging.getLogger(__name__)


def read_manifest(archive: zipfile.ZipFile, *, fetched: bool = False) -> BackupManifest:
    """The backup's manifest, read up to the JSON cap and checked.

    ``fetched`` is as for :func:`zip_bounds.json_cap`."""
    try:
        raw = read_json_member(
            archive,
            _MANIFEST_NAME,
            max_bytes=json_cap(fetched=fetched),
            invalid=ImportEngineMessages.IMPORT_ZIP_INVALID,
        )
    except ImportEngineError:
        raise
    except Exception as exc:
        raise ImportEngineError(ImportEngineMessages.IMPORT_ZIP_INVALID) from exc
    # An archive from before ARCHIVE_FLOOR names tools, kinds and references
    # as they were then; it is refused rather than half restored.
    if _release(raw.get("app_version") if isinstance(raw, dict) else None) < (
        ARCHIVE_FLOOR
    ):
        raise ImportEngineError(ImportEngineMessages.IMPORT_ARCHIVE_TOO_OLD)
    try:
        manifest = BackupManifest.model_validate(raw)
    except Exception as exc:
        raise ImportEngineError(ImportEngineMessages.IMPORT_ZIP_INVALID) from exc
    if not (
        MIN_SUPPORTED_IMPORT_VERSION <= manifest.schema_version <= BACKUP_SCHEMA_VERSION
    ):
        raise ImportEngineError(ImportEngineMessages.IMPORT_SCHEMA_VERSION_UNSUPPORTED)
    _reject_non_flat_asset_keys(manifest)
    return manifest


def _reject_non_flat_asset_keys(manifest: BackupManifest) -> None:
    """A backup asset key is both the ``uploads`` row identity and the storage
    write target; the storage backends reduce it to ``Path(key).name``, so it
    must already be flat for the two to match. Legit exports only ever emit flat
    keys, so a key with path components is a malformed backup — reject it."""
    from app.services.storage import is_flat_storage_key

    for asset in manifest.assets:
        if not is_flat_storage_key(asset.storage_key):
            raise ImportEngineError(ImportEngineMessages.IMPORT_ZIP_INVALID)
    for entry in manifest.entries:
        if entry.asset is not None and not is_flat_storage_key(
            entry.asset.removeprefix("assets/")
        ):
            raise ImportEngineError(ImportEngineMessages.IMPORT_ZIP_INVALID)


def plan_backup(
    payload: bytes | Path | BinaryIO,
    *,
    existing_initiative_names: set[str],
    member_ids_by_handle: dict[str, int] | None = None,
    fetched: bool = False,
    tools: ToolSet = BUILTIN_TOOLS,
) -> BackupImportPlan:
    """The confirm-screen summary. Reads only the manifest — cheap enough to
    run inside the upload request.

    ``member_ids_by_handle`` is the guild's own roster, normalised, and it is
    what turns the archive's people into suggestions. It is passed in rather
    than read here because this function holds no session: the plan is a
    reading of one file, and the roster is a fact about the community it is
    being read into.

    ``fetched`` is as for :func:`zip_bounds.json_cap`. Blocking; run it in a
    thread from async code.
    """
    from app.services.import_engine.importers import importers_for

    importers = importers_for(tools)
    with open_zip(payload, bundle=True) as archive:
        manifest = read_manifest(archive, fetched=fetched)

    unknown_types = sorted(
        {
            entry.type
            for entry in manifest.entries
            if entry.type != "file"
            and entry.type not in _STRUCTURAL_TYPES
            and entry.type not in importers
        }
    )
    # Suffix previews compound: two imported initiatives can collide with
    # each other, not just with existing ones.
    taken = set(existing_initiative_names)
    initiatives: list[BackupPlanInitiative] = []
    for mi in manifest.initiatives:
        if mi.target_initiative_id is not None:
            # Filed into one that exists: no name is claimed, so none is
            # proposed, and it cannot push a created one into a suffix.
            proposed = mi.name
        else:
            proposed = unique_name(taken, mi.name)
            taken.add(proposed)
        counts: dict[str, int] = {}
        for entry in manifest.entries:
            if entry.initiative_id == mi.id:
                counts[entry.tool] = counts.get(entry.tool, 0) + 1
        initiatives.append(
            BackupPlanInitiative(
                source_id=mi.id,
                name=mi.name,
                proposed_name=proposed,
                tools=mi.tools,
                entry_counts=counts,
                target_initiative_id=mi.target_initiative_id,
            )
        )
    roster = member_ids_by_handle or {}
    people = [
        BackupPlanPerson(
            handle=person.handle,
            name=person.name,
            comment_count=person.comment_count,
            suggested_user_id=roster.get(handle_key(person.handle)),
        )
        for person in manifest.people
    ]
    return BackupImportPlan(
        source_community_name=manifest.guild.name,
        app_version=manifest.app_version,
        exported_at=manifest.exported_at.isoformat(),
        schema_version=manifest.schema_version,
        initiatives=initiatives,
        asset_count=len(manifest.assets),
        asset_bytes=sum(a.size_bytes for a in manifest.assets),
        skipped=[s.model_dump(mode="json") for s in manifest.skipped],
        unknown_types=unknown_types,
        people=people,
        plugins=import_plugins.plan(manifest),
    )


async def stage_backup_job(
    session: AsyncSession,
    *,
    guild_id: int,
    user: User,
    payload: Path | BinaryIO,
    status: DataJobStatus,
    anchor: datetime | None = None,
    people_map: dict[str, int] | None = None,
    join: list[int] | None = None,
    payload_ref: str | None = None,
    restore_community: bool = False,
    install_plugins: Collection[str] = (),
) -> DataJob:
    """Plan the backup zip at ``payload``, stage it in the community's storage
    and add its job, created by ``user``, to ``session`` without committing.
    ``payload_ref`` names it where it is already there (a resumable upload),
    and ``payload`` may then be the stored file, read where it is.

    ``session`` is routed into the community, and the plan suggests who each
    name in the archive is from the roster it reads there. A ``staged`` job
    waits for the seat to confirm the plan; a ``queued`` one goes straight to
    the worker. ``anchor``, ``join`` and ``restore_community`` are as for
    :func:`apply_backup`, and ``people_map`` places people as a confirm does,
    and ``install_plugins`` ticks the listings it names among those the plan
    offers to install. Raises ``IMPORT_JOB_LIMIT_REACHED`` once ``user`` has
    too many jobs open."""
    existing_names = set((await session.exec(select(Initiative.name))).all())
    roster = await load_guild_member_handles(session, guild_id=guild_id)
    plan = await asyncio.to_thread(
        plan_backup,
        payload,
        existing_initiative_names=existing_names,
        member_ids_by_handle=roster,
        tools=routed_tools(session),
    )
    await import_plugins.offer(session, plan.plugins, guild_id=guild_id)
    await import_engine.count_active_jobs_locked(session, user=user)
    if payload_ref is None:
        assert isinstance(payload, Path)
        payload_ref = await asyncio.to_thread(
            import_engine.stage_payload_file, guild_id, payload, suffix="zip"
        )
    params: dict[str, Any] = {}
    if anchor is not None:
        params["anchor"] = anchor.isoformat()
    if people_map:
        params["people_map"] = people_map
    if join:
        params["join"] = join
    if restore_community:
        params["restore_community"] = True
    ticked = [
        plugin.listing_uid
        for plugin in plan.plugins
        if plugin.listing_uid in install_plugins
        and not plugin.installed
        and plugin.unavailable is None
    ][: import_plugins.MAX_TICKED]
    if ticked:
        params["install_plugins"] = ticked
    job = DataJob(
        direction=DataJobDirection.import_,
        created_by=user.id,
        created_by_kind=ActorKind.member,
        source="backup",
        params=params,
        file_ref=payload_ref,
        plan=plan.model_dump(mode="json"),
        status=status,
        expires_at=datetime.now(UTC)
        + timedelta(hours=import_limits.IMPORT_STAGED_TTL_HOURS),
    )
    session.add(job)
    return job


def _manifest_tool_flags(tools: dict[str, str] | None) -> dict[str, bool]:
    """A manifest's per-tool states as the initiative's tool switches.

    "disabled" -> off; "included"/"excluded" -> on, because the switch records
    the source's configuration rather than what this import was asked to carry.

    Spelled through the enum rather than ``tool + "s"``. A manifest also names
    things that are not tools — a backup
    written by a newer version, or a sub-resource like ``calendar_event`` — and
    those name no switch, so they are skipped rather than raising on an
    initiative that is otherwise importable.
    """
    flags: dict[str, bool] = {}
    for name, state in (tools or {}).items():
        try:
            tool = Tool(name)
        except ValueError:
            continue
        flags[tool.value] = state != "disabled"
    return flags


async def apply_backup(
    session: AsyncSession,
    *,
    user: User,
    guild_id: int,
    payload: bytes | Path,
    include: dict[str, bool] | None,
    people_map: Any = None,
    exclude_properties: Any = None,
    heartbeat: Callable[[], Awaitable[None]] | None = None,
    fetched: bool = False,
    anchor: datetime | None = None,
    join: list[int] | None = None,
    restore_community: bool = False,
    install_plugins: Any = None,
    job_id: int | None = None,
) -> BackupImportResult:
    """Restore a backup zip into new initiatives, as ``user``, on the
    worker's creator-routed session. Flushes and COMMITS per chunk (the
    always-create policy makes partial progress durable and never re-run).

    ``restore_community`` fills the community itself from the archive's own
    files — its description, banner, location, trash retention, pictures and
    initiative defaults — which is for a community the import is standing up
    (a pitch, or a community moved here whole). Off, its settings are left
    as they are; its tag vocabulary is added to either way
    (``backup_extras.apply_guild_sections``).

    ``heartbeat`` is called after each asset and each entry, so the job can
    show it is still being applied. ``fetched`` is as for
    :func:`zip_bounds.json_cap`. ``anchor``, when given, moves every date the
    envelopes carry by the whole days from it to now, so a bundle reads as if
    it had been exported today (a repeat by its own rule, :func:`shift_dates`).
    ``join`` names members of the community who join every initiative the
    bundle creates, as members, where everything the bundle made is shared with
    the initiative's members to edit. ``install_plugins`` names the listings
    of the plug-ins the backup used that the confirm ticked to install where
    the community lacks them (:mod:`.plugins`). ``job_id`` is the restore's
    job, which a container plug-in's own part is handed back beside; without
    one, none is."""
    from app.api.deps import establish_guild_access
    from app.models.platform.guild import CommunityRole
    from app.services.import_engine.importers import importers_for
    from app.services.platform import guilds as guilds_service
    from app.services.tenant import initiatives as initiatives_service

    with await asyncio.to_thread(open_zip, payload, bundle=True) as archive:
        manifest = await asyncio.to_thread(read_manifest, archive, fetched=fetched)
        max_json_bytes = json_cap(fetched=fetched)
        result = BackupImportResult()
        shift_days = (
            round((datetime.now(UTC) - anchor) / timedelta(days=1))
            if anchor is not None
            else 0
        )

        # Re-verify the seat, held outright, at apply time — enqueue-time
        # authority can be gone by now, and standing up a new initiative in the
        # community is the seat's act. It is asked for only when something here
        # actually creates one: a bundle that applies into initiatives somebody
        # already runs is gated by the per-tool create permission in those
        # initiatives instead (§8.2), which is the same gate a lone envelope
        # passes.
        # The community's own rows and settings are the seat's as well.
        if (
            restore_community
            or any(mi.target_initiative_id is None for mi in manifest.initiatives)
            or any(entry.initiative_id is None for entry in manifest.entries)
        ):
            membership = await guilds_service.get_membership(
                session, guild_id=guild_id, user_id=user.id
            )
            if membership is None or membership.role is not CommunityRole.superadmin:
                raise ImportEngineError(
                    ImportEngineMessages.IMPORT_SUPERADMIN_REQUIRED, status_code=403
                )
        joining = [
            user_id
            for user_id in join or ()
            if await guilds_service.get_membership(
                session, guild_id=guild_id, user_id=user_id
            )
        ]

        # Assets first, one chunk: written under their ORIGINAL storage keys so
        # embedded editor-state image references resolve without rewriting.
        if manifest.assets:
            written = await _restore_assets(
                session, archive, manifest, guild_id, user, result, heartbeat
            )
            try:
                await session.commit()
            except BaseException:
                remove_written(guild_id, written)
                raise

        assets_by_key = {a.storage_key: a for a in manifest.assets}
        entries_by_initiative: dict[int | None, list[ManifestEntry]] = {}
        for entry in manifest.entries:
            entries_by_initiative.setdefault(entry.initiative_id, []).append(entry)

        since_refresh = 0

        # One context for the whole bundle. Its collector matters because an edge
        # routinely crosses two entries applied by two different importers, so
        # nothing resolves until the last of them has flushed; its people map is
        # what the confirm's mapping step recorded, re-checked against real
        # membership here rather than trusted from the job row.
        from app.services.import_engine.people import resolve_people_map

        context = ImportContext(
            people=await resolve_people_map(session, guild_id=guild_id, raw=people_map),
            excluded_properties=excluded_property_names(exclude_properties),
            source_url=manifest.source_instance_url,
            same_community=exported_from_here(
                manifest.source_instance_url, manifest.guild.id, guild_id=guild_id
            ),
        )

        # The plug-ins it used, before anything that is theirs: a tool
        # plug-in's rows, its community's rows and the defaults that name it.
        folders = await asyncio.to_thread(
            import_plugins.read_folders, archive, manifest, max_json_bytes
        )
        if folders:
            await establish_guild_access(session, user, guild_id, on_behalf=True)
            await import_plugins.install_ticked(
                session,
                user=user,
                guild_id=guild_id,
                folders=folders,
                ticked=import_plugins.ticked_listings(install_plugins),
            )

        # The community's own files first: the tags the content names, and
        # what every initiative it makes starts from.
        sections = await asyncio.to_thread(
            _read_guild_sections, archive, manifest, max_json_bytes
        )
        if sections:
            await establish_guild_access(session, user, guild_id, on_behalf=True)
            result.community = await backup_extras.apply_guild_sections(
                session,
                sections,
                user=user,
                guild_id=guild_id,
                restore_community=restore_community,
            )
            await session.commit()

        #: Each initiative made here that asked a join form, and the form it
        #: asked where the bundle was exported.
        join_forms: dict[int, int] = {}
        for mi in manifest.initiatives:
            # System sentinel: user-attributed job, gate passed at enqueue.
            await establish_guild_access(session, user, guild_id, on_behalf=True)
            importers = importers_for(routed_tools(session))
            entries_here = entries_by_initiative.get(mi.id, [])
            if mi.target_initiative_id is not None:
                initiative = await _resolve_target_initiative(
                    session,
                    target_initiative_id=mi.target_initiative_id,
                    entries=entries_here,
                    user=user,
                    guild_id=guild_id,
                    include=include,
                )
            else:
                initiative = await initiatives_service.create_imported_initiative(
                    session,
                    guild_id=guild_id,
                    name=mi.name,
                    description=mi.description,
                    color=mi.color,
                    tools=_manifest_tool_flags(mi.tools),
                    manager_id=user.id,
                    join_policy=mi.join_policy,
                    member_ids=joining,
                )
                if mi.join_form_id is not None and initiative.id is not None:
                    join_forms[initiative.id] = mi.join_form_id
            result.initiatives.append(
                {
                    "source_id": mi.id,
                    "initiative_id": initiative.id,
                    "name": initiative.name,
                }
            )
            context.initiatives[mi.id] = int(initiative.id or 0)
            # A new initiative has no plug-in placed in it. Those the archive
            # had placed there, and the tool plug-ins whose content the bundle
            # holds, are placed there where the person restoring may place
            # them, and their entries are skipped where not.
            unplaced = (
                await _place_plugins(
                    session,
                    user,
                    guild_id,
                    initiative.id,
                    entries_here,
                    include,
                    placed=import_plugins.placed_in(folders, mi.id),
                )
                if mi.target_initiative_id is None
                else set()
            )

            entries = sorted(entries_here, key=_apply_order)
            # Its items' sharing comes with it, into an initiative this import
            # made: who may open each is what it was — nobody but the
            # importer, where the archive recorded none — and naming somebody
            # on one lets nobody in (``people.bring_in_named``). Read off the
            # manifest, which says so whatever the items held, rather than off
            # whether a sharing file was written.
            created = mi.target_initiative_id is None
            context.sharing_carried = created and manifest.carries_sharing
            if created and mi.archived_at is not None:
                context.archive_later(
                    archive_stamps.INITIATIVE,
                    initiative.id,
                    mi.archived_at + timedelta(days=shift_days),
                )
            #: What each entry became, by its path.
            made: dict[str, EntryResult] = {}
            for entry in entries:
                since_refresh += 1
                if since_refresh >= _REFRESH_EVERY:
                    await session.commit()
                    await establish_guild_access(
                        session, user, guild_id, on_behalf=True
                    )
                    # Re-load the initiative on the refreshed transaction.
                    initiative = (
                        await session.exec(
                            select(Initiative).where(Initiative.id == initiative.id)
                        )
                    ).one()
                    since_refresh = 0
                outcome = (
                    EntryResult(
                        path=entry.path,
                        tool=entry.tool,
                        type=entry.type,
                        title=entry.title,
                        status="skipped",
                        error=ImportEngineMessages.IMPORT_TOOL_NOT_PLACED,
                    )
                    if entry.type in unplaced
                    else await _apply_entry(
                        session,
                        archive=archive,
                        entry=entry,
                        initiative=initiative,
                        user=user,
                        include=include,
                        importers=importers,
                        assets_by_key=assets_by_key,
                        result=result,
                        context=context,
                        max_json_bytes=max_json_bytes,
                        shift_days=shift_days,
                        created=created,
                    )
                )
                _report(result, outcome)
                made.setdefault(entry.path, outcome)
                if heartbeat is not None:
                    await heartbeat()
            if created:
                await _restore_pins(session, initiative.id, mi, entries, made)
            # An archive written before sharing was carried shares what it
            # made with the members who join, as it always has; one written
            # since keeps each item's own.
            if joining and created and not context.sharing_carried:
                await _share_with_members(session, initiative.id)
            context.sharing_carried = False
            await session.commit()

        # The community's own rows, which belong to no initiative.
        await _apply_community_rows(
            session,
            archive=archive,
            entries=entries_by_initiative.get(None, []),
            user=user,
            guild_id=guild_id,
            include=include,
            importers=importers_for(routed_tools(session)),
            result=result,
            context=context,
            max_json_bytes=max_json_bytes,
            shift_days=shift_days,
            heartbeat=heartbeat,
        )

        # An initiative made here asks the form it asked, as a reference
        # names it: the copy this job made, or, restored where it was taken,
        # that form while it is still there.
        for initiative_id, source_form in join_forms.items():
            form_id = context.resolve(format_ref(SearchEntityType.form, source_form))
            if form_id is not None:
                await session.exec(
                    update(Initiative)
                    .where(Initiative.id == initiative_id)
                    .values(
                        join_form_id=select(Form.id)
                        .where(Form.id == form_id)
                        .scalar_subquery()
                    )
                )

        # Everything is in the database: what each plug-in kept goes on the
        # rows it became, and the names can become edges.
        await establish_guild_access(session, user, guild_id, on_behalf=True)
        await import_plugins.apply_records(
            session, guild_id=guild_id, folders=folders, context=context
        )
        if job_id is not None:
            await import_plugins.hand_back(
                session,
                guild_id=guild_id,
                job_id=job_id,
                archive=archive,
                folders=folders,
                context=context,
            )
        for each in folders:
            for outcome in (each.outcome, *each.unread):
                if outcome is not None:
                    _report(result, outcome)
        resolution = await context.links.resolve(session, created_by=user.id)
        result.links_created = resolution.created
        result.links_unresolved = resolution.unresolved
        # What a body names is placed on what it became here.
        await resolve_references(session, context, author_id=user.id)
        # And a link written in a task to a page that came over in the same
        # bundle becomes a mention of that page.
        await resolve_page_links(session, context.links, site_url=context.source_url)
        await _place_files_under_pages(session, context)
        # The files the entries show are kept for the initiative each went into.
        await claim_shown(session, set(assets_by_key))
        await session.commit()
        # Who wrote each thing and when, and who reacted to it: the platform's
        # to write, once everything is in. What it could not write is said,
        # and the content it is about stays restored.
        try:
            await backup_extras.finish(guild_id, context)
        except Exception:
            logger.exception("backup import: history not restored guild=%s", guild_id)
            result.warnings.append("history_not_restored")
        # And archived content takes no writes, so its stamps go on last.
        await establish_guild_access(session, user, guild_id, on_behalf=True)
        await archive_stamps.stamp_archives(session, context.archives)
        await session.commit()

        return result


def _read_guild_sections(
    archive: zipfile.ZipFile, manifest: BackupManifest, max_json_bytes: int
) -> dict[str, dict[str, Any]]:
    """The community's own files an import reads, each by its key: one that
    is missing or unreadable is as if it was not there. Blocking."""
    read: dict[str, dict[str, Any]] = {}
    for section in manifest.guild_sections:
        if section.key not in _APPLIED_SECTIONS:
            continue
        try:
            payload = read_json_member(archive, section.path, max_bytes=max_json_bytes)
        except Exception:
            logger.info("backup import: community file %s unreadable", section.path)
            continue
        if isinstance(payload, dict):
            read[section.key] = payload
    return read


async def _apply_community_rows(
    session: AsyncSession,
    *,
    archive: zipfile.ZipFile,
    entries: list[ManifestEntry],
    user: User,
    guild_id: int,
    include: dict[str, bool] | None,
    importers: dict,
    result: BackupImportResult,
    context: ImportContext,
    max_json_bytes: int,
    shift_days: int,
    heartbeat: Callable[[], Awaitable[None]] | None = None,
) -> None:
    """The community's rows of no initiative — its contacts, its calendars —
    then their sharing and activity, each recorded on ``result`` like any
    entry, ``heartbeat`` called after each as the initiatives' entries do."""
    if not entries:
        return
    from app.api.deps import establish_guild_access

    await establish_guild_access(session, user, guild_id, on_behalf=True)
    rows = [e for e in entries if e.tool not in (_STRUCTURAL_TOOL, _COMMUNITY_TOOL)]
    files = sorted((e for e in entries if e.type in _COMMUNITY_TYPES), key=_apply_order)
    for entry in rows:
        outcome = await _apply_community_row(
            session,
            archive,
            entry,
            user=user,
            guild_id=guild_id,
            include=include,
            importers=importers,
            context=context,
            max_json_bytes=max_json_bytes,
            shift_days=shift_days,
        )
        _report(result, outcome)
        if heartbeat is not None:
            await heartbeat()
    for entry in files:
        outcome = await _apply_entry(
            session,
            archive=archive,
            entry=entry,
            initiative=None,
            user=user,
            include=include,
            importers=importers,
            assets_by_key={},
            result=result,
            context=context,
            max_json_bytes=max_json_bytes,
            shift_days=shift_days,
        )
        _report(result, outcome)
        if heartbeat is not None:
            await heartbeat()
    await session.commit()


def _report(result: BackupImportResult, outcome: EntryResult) -> None:
    result.entries.append(outcome)
    bucket = result.per_tool.setdefault(
        outcome.tool, {"created": 0, "failed": 0, "skipped": 0}
    )
    bucket[outcome.status] += 1


async def _apply_community_row(
    session: AsyncSession,
    archive: zipfile.ZipFile,
    entry: ManifestEntry,
    *,
    user: User,
    guild_id: int,
    include: dict[str, bool] | None,
    importers: dict,
    context: ImportContext,
    max_json_bytes: int,
    shift_days: int,
) -> EntryResult:
    """One of the community's own rows: made in the community, held by the
    plug-in that holds its tool's community rows, as one made by hand is.
    Where the community has no such plug-in it is skipped and said so."""
    from app.services.tenant import guild_plugins as guild_plugins_service

    base = {
        "path": entry.path,
        "tool": entry.tool,
        "type": entry.type,
        "title": entry.title,
    }
    if include is not None and not include.get(entry.tool, True):
        return EntryResult(**base, status="skipped")
    importer = importers.get(entry.type)
    tool = next((t for t in _COMMUNITY_ROW_TOOLS if t.value == entry.tool), None)
    if importer is None or tool is None:
        return EntryResult(
            **base, status="skipped", error=ImportEngineMessages.IMPORT_UNKNOWN_TYPE
        )
    plugin = await guild_plugins_service.find_mounting_plugin(session, tool=tool.value)
    if plugin is None:
        return EntryResult(
            **base, status="skipped", error=ImportEngineMessages.IMPORT_TOOL_NOT_PLACED
        )
    try:
        raw = await asyncio.to_thread(
            read_json_member, archive, entry.path, max_bytes=max_json_bytes
        )
        if shift_days and isinstance(raw, dict):
            raw = shift_dates(tool, raw, shift_days)
        validated = importer.validate(raw)
        async with session.begin_nested():
            await raise_flag(session, gucs.IMPORTING)
            row = await _write_community_row(
                session,
                tool,
                validated,
                user=user,
                guild_id=guild_id,
                install_id=int(plugin.id or 0),
                context=context,
            )
            await raise_flag(session, gucs.IMPORTING, False)
    except ImportEngineError as exc:
        return EntryResult(**base, status="failed", error=exc.code)
    except Exception:
        logger.exception("backup community row failed path=%s", entry.path)
        return EntryResult(
            **base, status="failed", error=ImportEngineMessages.IMPORT_APPLY_FAILED
        )
    outcome = EntryResult(
        **base,
        status="created",
        detail=EnvelopeImportResult(
            entity_id=row.id, entity_title=row.name, created={tool.plural: 1}
        ),
    )
    _record_entry(context, entry, outcome)
    return outcome


async def _write_community_row(
    session: AsyncSession,
    tool: Tool,
    envelope: Any,
    *,
    user: User,
    guild_id: int,
    install_id: int,
    context: ImportContext,
) -> Any:
    """Write a contact, a calendar, a dashboard or a form of the community's
    own, with its tags and, for a calendar, its events, for a form, its
    versions and responses, and give it to ``install_id``. Who may read it is
    its sharing's to say, which comes after it
    (``backup_extras.restore_sharing``). A tool with community rows and no
    writer here is refused, never written as another tool's row."""
    from app.models.tenant.calendar import DEFAULT_CALENDAR_COLOR, Calendar
    from app.models.tenant.contact import Contact
    from app.models.tenant.dashboard import Dashboard
    from app.services.import_engine.importers import form as form_importer
    from app.services.import_engine.importers._base import TagRestore
    from app.services.import_engine.importers.calendar import CalendarImporter
    from app.services.import_engine.importers.dashboard import (
        _normalized_canvas,
        _resolved_listing,
    )
    from app.services.import_engine.references import note_or_settle
    from app.services.tenant.ownership import give_to_install

    if tool is Tool.contact:
        row: Any = Contact(
            initiative_id=None,
            created_by=user.id,
            created_by_kind=ActorKind.member,
            **column_values(envelope, Contact),
        )
    elif tool is Tool.calendar:
        row = Calendar(
            initiative_id=None,
            name=envelope.name,
            description=envelope.description,
            color=envelope.color or DEFAULT_CALENDAR_COLOR,
            created_by=user.id,
            created_by_kind=ActorKind.member,
        )
    elif tool is Tool.dashboard:
        # Through the same checks an initiative's dashboard takes. It keeps
        # the shipped view mode: a community dashboard always answers as its
        # viewer (``ck_dashboards_view_mode``).
        definition, config = _normalized_canvas(
            envelope.definition, envelope.config, routed_tools(session)
        )
        listing_uid, listing_version = await _resolved_listing(
            session, envelope.listing_uid, envelope.listing_version
        )
        row = Dashboard(
            initiative_id=None,
            name=envelope.name,
            description=envelope.description,
            created_by=user.id,
            created_by_kind=ActorKind.member,
            definition=definition,
            config=config,
            listing_uid=listing_uid,
            listing_version=listing_version,
        )
    elif tool is Tool.form:
        row = form_importer.new_form(envelope, initiative_id=None, importer=user)
    else:
        raise ImportEngineError(ImportEngineMessages.IMPORT_UNKNOWN_TYPE)
    session.add(row)
    await session.flush()
    if tool is Tool.dashboard:
        # Its statements name rows as they were numbered where it was exported.
        row.definition = note_or_settle(
            context, SearchEntityType.dashboard, row.id, row.definition
        )
    await give_to_install(
        session, tool, row, install_id=install_id, guild_id=guild_id, grants=[]
    )
    tags = TagRestore(session)
    await tags.attach(row, envelope.tags)
    if tool is Tool.form:
        await form_importer.write_form_contents(
            session,
            row,
            envelope,
            importer=user,
            member_handles=await load_guild_member_handles(session, guild_id=guild_id),
            context=context,
            tags=tags,
            props=None,
        )
    if tool is Tool.calendar:
        roster = await load_guild_member_handles(session, guild_id=guild_id)
        series_ids: dict[str, int] = {}
        for item in sorted(
            envelope.events, key=lambda item: item.series_ref is not None
        ):
            try:
                async with session.begin_nested():
                    await CalendarImporter()._apply_event(
                        session,
                        item=item,
                        series_ids=series_ids,
                        calendar_id=row.id,
                        initiative_id=None,
                        guild_id=guild_id,
                        importer=user,
                        member_handles=roster,
                        unmatched_handles=set(),
                        named_handles={},
                        context=context,
                    )
            except Exception:
                logger.info("backup import: community event %s left out", item.title)
    return row


async def _place_plugins(
    session: AsyncSession,
    user: User,
    guild_id: int,
    initiative_id: int,
    entries: list[ManifestEntry],
    include: dict[str, bool] | None,
    *,
    placed: set[str],
) -> set[str]:
    """Place each plug-in the archive had placed in the initiative a restore
    just made (``placed``, by listing), and each tool plug-in whose content
    ``entries`` hold, where ``user`` may set where a plug-in is placed: the
    seat, writing, while the deployment leaves plug-ins open to the community,
    as the plug-in's placement setting asks. Answers the envelope types left
    unplaced: all of them where ``user`` may not.

    The seat's own routing writes the placements, and the restore's is taken
    back after, its standing counting the tools placed."""
    from app.api.deps import GuildAccessError, establish_guild_access
    from app.services.tenant import guild_plugins as guild_plugins_service

    held = {
        envelope_type(tool): tool
        for tool in routed_tools(session).installed
        if any(
            entry.type == envelope_type(tool)
            and (include is None or include.get(entry.tool, True))
            for entry in entries
        )
    }
    if not held and not placed:
        return set()
    try:
        seat = await establish_guild_access(
            session, user, guild_id, on_behalf=True, for_settings=True, for_seat=True
        )
    except GuildAccessError:
        seat = None
    may_place = (
        seat is not None
        and seat.guild_seat
        and seat.grant_writes
        and SURFACE_PLUGINS not in seat.closed_surfaces
    )
    if may_place:
        uids = {tool.listing_uid for tool in held.values()} | placed
        plugins = await session.exec(
            select(GuildPlugin).where(ids_in(col(GuildPlugin.listing_uid), uids))
        )
        for plugin in plugins.all():
            before = await guild_plugins_service.placed_initiative_ids(
                session, plugin.id
            )
            await guild_plugins_service.set_placed_initiatives(
                session, plugin, before | {initiative_id}
            )
            await audit_service.record(
                session,
                event_type=AuditEventType.PLUGIN_UPDATED,
                actor_user_id=user.id,
                guild_id=guild_id,
                target_type="plugin",
                target_id=plugin.id,
                detail={
                    "area": "settings",
                    **audit_service.changed_fields(
                        {"placed_initiative_ids": sorted(before)},
                        {"placed_initiative_ids": sorted(before | {initiative_id})},
                    ),
                },
            )
    await establish_guild_access(session, user, guild_id, on_behalf=True)
    return set() if may_place else set(held)


async def _restore_pins(
    session: AsyncSession,
    initiative_id: int,
    mi: ManifestInitiative,
    entries: list[ManifestEntry],
    made: dict[str, EntryResult],
) -> None:
    """Pin new tools in the initiative a restore made as the archive says it
    did, and pin the tools it says it pinned that the restore made (``made``,
    by entry path): a pin naming an entry that was not restored is dropped.
    An archive written before pins were carried leaves the initiative's
    own."""
    tools = routed_tools(session)
    kinds = {entry.path: _entry_tool(entry) for entry in entries}
    pinned = [
        (kinds[path], outcome.detail.entity_id)
        for path in mi.pins or ()
        if (outcome := made.get(path)) is not None
        and outcome.status == "created"
        and outcome.detail is not None
        and outcome.detail.entity_id is not None
        and kinds.get(path) in tools.by_kind
    ]
    try:
        async with session.begin_nested():
            if mi.auto_pins is not None:
                await pins_service.write_auto_pins(
                    session,
                    initiative_id,
                    {
                        tools.by_kind[kind]: on
                        for kind, on in mi.auto_pins.items()
                        if kind in tools.by_kind
                    },
                )
            if mi.pins is not None:
                await pins_service.set_pins(
                    session,
                    initiative_id=initiative_id,
                    pins=pinned[: pins_service.MAX_PINS],
                )
    except Exception:
        logger.exception(
            "backup import: pins of initiative %s not restored", initiative_id
        )


async def _share_with_members(session: AsyncSession, initiative_id: int) -> None:
    """Share each tool the import made in ``initiative_id`` with all of the
    initiative's members, to edit."""
    owned = await session.exec(
        select(ResourceGrant.resource_type, ResourceGrant.resource_id).where(
            ResourceGrant.initiative_id == initiative_id,
            ResourceGrant.level == ResourceAccessLevel.owner,
        )
    )
    session.add_all(
        ResourceGrant(
            resource_type=resource_type,
            resource_id=resource_id,
            initiative_id=initiative_id,
            level=ResourceAccessLevel.write,
            all_initiative_members=True,
        )
        for resource_type, resource_id in owned.all()
    )
    await session.flush()


async def _place_files_under_pages(
    session: AsyncSession, context: ImportContext
) -> None:
    """Place each file an entry placed under a page of its wiki, now that
    the file, the wiki and the page all exist. One whose page or wiki did
    not arrive stays at the top of the wiki, where joining it put it."""
    from app.models.tenant.wiki import Wiki
    from app.services.import_engine.links import wiki_page_slug_ref
    from app.services.tenant import wikis as wikis_service

    wikis: dict[int, Wiki] = {}
    for file_ref, wiki_ref, page_slug in context.placements:
        file = context.links.lookup(file_ref)
        wiki_end = context.links.lookup(wiki_ref)
        if file is None or wiki_end is None:
            continue
        page = context.links.lookup(wiki_page_slug_ref(wiki_end.id, page_slug))
        if page is None:
            continue
        wiki = wikis.get(wiki_end.id)
        if wiki is None:
            wiki = await session.get(Wiki, wiki_end.id)
            if wiki is None:
                continue
            wikis[wiki_end.id] = wiki
        wikis_service.place_file(wiki, file.id, parent_page_id=page.id)
        session.add(wiki)


async def _resolve_target_initiative(
    session: AsyncSession,
    *,
    target_initiative_id: int,
    entries: list[ManifestEntry],
    user: User,
    guild_id: int,
    include: dict[str, bool] | None,
):
    """Resolve an initiative the bundle wants to apply INTO, and prove the
    importer may write each kind of thing it is about to receive.

    The gate is the same one a lone envelope passes, run once per kind the
    bundle carries: ``load_target_initiative`` resolves the initiative under
    the caller's own RLS (unreachable reads as absent — 404), checks the
    tool's master switch, and checks the create permission. So a bundle
    naming four tools is refused unless its importer may create all four,
    and nothing is written before that is known.

    Only kinds this apply will actually reach are checked: an entry excluded
    by the include map is not going to be written, and demanding a permission
    for it would refuse an import that was never going to need it.
    """
    from app.services.import_engine.importers import importers_for

    importers = importers_for(routed_tools(session))
    initiative = None
    seen: set[str] = set()
    for entry in entries:
        if include is not None and not include.get(entry.tool, True):
            continue
        # A file entry is a file whatever tool it was filed under, so it
        # is the file importer's permission that governs it.
        envelope_type = (
            tool_envelope_type(Tool.file) if entry.type == "file" else entry.type
        )
        if envelope_type in seen:
            continue
        seen.add(envelope_type)
        importer = importers.get(envelope_type)
        if importer is None:
            # An unknown type is skipped at apply time with a code in the
            # report; it names no permission to check here.
            continue
        initiative = await import_engine.load_target_initiative(
            session,
            guild_id=guild_id,
            initiative_id=target_initiative_id,
            importer=importer,
            user=user,
        )
    if initiative is None:
        # Nothing to apply, or nothing whose type this build knows. Resolve
        # the initiative anyway so the rest of the pass has one to work with
        # and an unreachable id still fails here rather than later.
        initiative = await import_engine.load_target_initiative(
            session,
            guild_id=guild_id,
            initiative_id=target_initiative_id,
            importer=importers[tool_envelope_type(Tool.file)],
            user=user,
        )
    return initiative


async def _apply_entry(
    session: AsyncSession,
    *,
    archive: zipfile.ZipFile,
    entry: ManifestEntry,
    initiative,
    user: User,
    include: dict[str, bool] | None,
    importers: dict,
    assets_by_key: dict[str, Any],
    result: BackupImportResult,
    max_json_bytes: int,
    context: ImportContext | None = None,
    shift_days: int = 0,
    created: bool = True,
) -> EntryResult:
    """Apply one manifest entry in its own savepoint and report how it went.
    Its envelope is read up to ``max_json_bytes``, and its dates moved by
    ``shift_days``. ``created`` says whether this import made the initiative
    it goes into, rather than filing into one that was there."""
    base = {
        "path": entry.path,
        "tool": entry.tool,
        "type": entry.type,
        "title": entry.title,
    }
    if include is not None and not include.get(entry.tool, True):
        return EntryResult(**base, status="skipped")
    if context is not None:
        context.folder_id = context.folders.get((entry.tool, entry.entity_id))
    if entry.type == "file":
        outcome = await _apply_file_entry(
            session,
            archive,
            entry,
            initiative,
            user,
            assets_by_key,
            base,
            context=context,
        )
        _record_entry(context, entry, outcome)
        return outcome
    if entry.type in _STRUCTURAL_TYPES:
        return await _apply_structural_entry(
            session,
            archive,
            entry,
            initiative,
            user,
            base,
            max_json_bytes,
            context=context,
            created=created,
            shift_days=shift_days,
            include=include,
        )
    importer = importers.get(entry.type)
    if importer is None:
        return EntryResult(
            **base,
            status="skipped",
            error=ImportEngineMessages.IMPORT_COUNTERS_NOT_RESTORED
            if entry.type == _BUILTIN_COUNTER_GROUP
            else ImportEngineMessages.IMPORT_UNKNOWN_TYPE,
        )
    try:
        raw = await asyncio.to_thread(
            read_json_member, archive, entry.path, max_bytes=max_json_bytes
        )
        envelope = raw
        if shift_days and isinstance(envelope, dict) and entry.tool in _TOOL_ORDER:
            envelope = shift_dates(Tool(entry.tool), envelope, shift_days)
        validated = importer.validate(envelope)
        async with session.begin_nested():
            await raise_flag(session, gucs.IMPORTING)
            detail = await importer.apply(
                session,
                envelope=validated,
                target_initiative=initiative,
                importer=user,
                context=context,
            )
            if (
                context is not None
                and context.folder_id is not None
                and detail.entity_id is not None
            ):
                await folders_service.place_new(
                    session,
                    Tool(entry.tool),
                    detail.entity_id,
                    initiative.id,
                    context.folder_id,
                )
            await raise_flag(session, gucs.IMPORTING, False)
    except ImportEngineError as exc:
        logger.warning(
            "backup entry failed path=%s tool=%s code=%s",
            entry.path,
            entry.tool,
            exc.code,
        )
        return EntryResult(**base, status="failed", error=exc.code)
    except Exception:
        # Savepoint isolation stands, but the traceback must reach the logs —
        # the result JSON carries only a status code.
        logger.exception("backup entry failed path=%s tool=%s", entry.path, entry.tool)
        return EntryResult(
            **base, status="failed", error=ImportEngineMessages.IMPORT_APPLY_FAILED
        )
    result.unmatched_handles = sorted(
        set(result.unmatched_handles) | set(detail.unmatched_handles)
    )
    outcome = EntryResult(**base, status="created", detail=detail)
    _record_entry(context, entry, outcome)
    return outcome


def _record_entry(
    context: ImportContext | None, entry: ManifestEntry, outcome: EntryResult
) -> None:
    """Put a successfully applied entry into the job's ref map, and record
    what it said it is filed in.

    Both halves are names, not ids: the far end of an ``attach_to`` is
    another entry that may not have been applied yet, and resolving it is the
    deferred pass's job.
    """
    if context is None or outcome.status != "created":
        return
    kind = _entry_kind(entry)
    entity_id = outcome.detail.entity_id if outcome.detail is not None else None
    if kind is None or entity_id is None:
        return
    context.links.register(_entry_ref(entry.path), kind, entity_id)
    # And by what it was where it was exported, which is how a reference in
    # somebody else's body names it.
    context.links.register(format_ref(kind, entry.entity_id), kind, entity_id)
    if entry.attach_to is None:
        return
    relationship = _ATTACH_RELATIONSHIPS.get(entry.attach_to.kind)
    if relationship is None:
        return
    context.links.link(
        _entry_ref(entry.path), relationship, _entry_ref(entry.attach_to.ref)
    )
    if entry.attach_to.kind == "wiki" and entry.attach_to.page:
        context.placements.append(
            (
                _entry_ref(entry.path),
                _entry_ref(entry.attach_to.ref),
                entry.attach_to.page,
            )
        )


async def _apply_structural_entry(
    session: AsyncSession,
    archive: zipfile.ZipFile,
    entry: ManifestEntry,
    initiative,
    user: User,
    base: dict,
    max_json_bytes: int,
    *,
    context: ImportContext | None = None,
    created: bool = True,
    shift_days: int = 0,
    include: dict[str, bool] | None = None,
) -> EntryResult:
    """An initiative's own shape: its property definitions, its roles and
    members, or its collections; and what is written about its content — its
    sharing, its shared layouts and its activity (``backup_extras``).
    ``initiative`` is ``None`` for the community's own files.

    All are **additive**. They create what the target does not have and leave
    what it does alone: a role of the same name, or a definition of the same
    name and type, is the target's answer, not the archive's, and nobody is
    removed or demoted by an import. A definition whose name the target uses
    for something else is made beside it, as every importer makes one. Into
    an initiative this import made (``created``), a built-in role keeps the
    archive's edits, and the items take the archive's sharing and shared
    layouts; into one that was there, those stay the initiative's own.
    """
    invalid = EntryResult(
        **base, status="failed", error=ImportEngineMessages.IMPORT_INVALID_ENVELOPE
    )
    try:
        payload = await asyncio.to_thread(
            read_json_member, archive, entry.path, max_bytes=max_json_bytes
        )
    except ImportEngineError as exc:
        return EntryResult(**base, status="failed", error=exc.code)
    except Exception:
        return invalid
    if not isinstance(payload, dict):
        return invalid
    initiative_id = initiative.id if initiative is not None else None
    held_back = entry.type in (
        backup_extras.SHARING_TYPE,
        backup_extras.LAYOUTS_TYPE,
    ) and (not created or context is None)
    if held_back or (initiative is None and entry.type not in _COMMUNITY_TYPES):
        return EntryResult(**base, status="skipped")
    try:
        async with session.begin_nested():
            if entry.type == "initiative-properties":
                made = await _apply_property_definitions(
                    session, initiative, payload, context=context
                )
            elif entry.type == _COLLECTIONS_TYPE:
                made = await _apply_collections(
                    session, initiative, user, payload, context=context
                )
            elif entry.type == _FOLDERS_TYPE:
                made = await _apply_folders(
                    session, initiative, user, payload, include, context=context
                )
            elif entry.type == backup_extras.SHARING_TYPE and context is not None:
                made = {
                    "shared": await backup_extras.restore_sharing(
                        session,
                        payload,
                        initiative_id=initiative_id,
                        importer=user,
                        context=context,
                    )
                }
            elif entry.type == backup_extras.LAYOUTS_TYPE and context is not None:
                made = {
                    "layouts": await backup_extras.restore_shared_layouts(
                        session,
                        payload,
                        initiative_id=initiative.id,
                        context=context,
                    )
                }
            elif entry.type == backup_extras.ACTIVITY_TYPE:
                made = (
                    await backup_extras.restore_activity(
                        session,
                        payload,
                        initiative_id=initiative_id,
                        importer=user,
                        context=context,
                        shift_days=shift_days,
                    )
                    if context is not None
                    else {}
                )
            else:
                made = await _apply_initiative_structure(
                    session,
                    initiative,
                    user,
                    payload,
                    context=context,
                    created=created,
                )
    except Exception:
        logger.exception("backup import: structural entry %s failed", entry.path)
        return invalid
    return EntryResult(
        **base,
        status="created",
        detail=EnvelopeImportResult(
            entity_id=initiative_id,
            entity_title=initiative.name if initiative is not None else entry.title,
            created=made,
        ),
    )


async def _apply_property_definitions(
    session: AsyncSession,
    initiative,
    payload: dict,
    *,
    context: ImportContext | None,
) -> dict:
    """Bind the archive's definitions in the target, the way every importer
    binds the definitions an envelope declares."""
    from pydantic import ValidationError

    from app.services.import_engine.importers._base import PropertyRestore

    declared = []
    for raw in payload.get("properties") or []:
        try:
            declared.append(ProjectExportPropertyDefinition.model_validate(raw))
        except ValidationError:
            continue  # a type this build has no column for, or no name
    props = PropertyRestore(session, initiative_id=initiative.id, context=context)
    await props.declare(declared)
    await session.flush()
    return {"property_definitions": props.created}


class _CollectionRecord(SanitizedBaseModel):
    """One collection as a backup carries it: its files and cover by the ids
    they had where it was exported, its metadata, each file's values of it by
    the file's id there, and its layouts, naming its metadata by place and
    then the initiative's properties they name (``layout_properties``)."""

    model_config = ConfigDict(extra="ignore")

    id: int
    name: str
    description: str | None = None
    cover_file_id: int | None = None
    file_ids: list[int] = []
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []
    fields: list[ProjectExportPropertyDefinition] = []
    values: dict[int, list[EnvelopePropertyValue]] = {}
    layouts: list[dict] = []
    layout_properties: list[ProjectExportPropertyDefinition] = []
    #: The community's tags, people and plug-ins the layouts name, by place.
    layout_tags: list[str] = []
    layout_people: list[str] = []
    layout_plugins: list[str] = []


async def _apply_collections(
    session: AsyncSession,
    initiative,
    user: User,
    payload: dict,
    *,
    context: ImportContext | None,
) -> dict:
    """Make each collection that holds a file this job made, with the files
    made of its own, its fields and their values on those files. One whose
    files none came over is not made: a collection is never empty. A person a
    value names is placed as any property's is, and a value placing nobody is
    left out."""
    from app.models.tenant.collection import Collection
    from app.models.tenant.metadata import (
        MetadataDefinition,
        MetadataType,
        MetadataValue,
    )
    from app.services.import_engine.importers._base import (
        PropertyRestore,
        TagRestore,
    )
    from app.services.tenant import collections as collections_service
    from app.services.tenant import metadata as metadata_service
    from app.services.tenant import tool_layouts as tool_layouts_service
    from app.services.tenant.layout_community import CommunityNames, placed_community

    if context is None:
        return {}
    members = await load_initiative_member_handles(session, initiative_id=initiative.id)
    made = 0
    for raw in payload.get("collections") or []:
        record = _CollectionRecord.model_validate(raw)
        files: dict[int, int] = {}
        for source_id in record.file_ids:
            found = context.links.lookup(format_ref(SearchEntityType.file, source_id))
            if found is not None and found.kind == SearchEntityType.file:
                files[source_id] = found.id
        if not files:
            continue
        collection = Collection(
            initiative_id=initiative.id,
            name=record.name,
            description=record.description,
            cover_file_id=files.get(record.cover_file_id or 0),
            created_by=user.id,
            created_by_kind=ActorKind.member,
        )
        session.add(collection)
        await session.flush()
        await collections_service.add_files(
            session, collection, reversed(files.values()), added_by=user.id
        )
        made_ids = await metadata_service.copy_definitions(
            session,
            [
                MetadataDefinition(id=place, **field.model_dump(exclude={"project"}))
                for place, field in enumerate(record.fields, start=1)
            ],
            initiative_id=initiative.id,
            collection_id=collection.id,
        )
        fields = {
            (field.name, field.type): made_ids[place]
            for place, field in enumerate(record.fields, start=1)
        }
        for source_id, values in record.values.items():
            for value in values:
                field_id = fields.get((value.property_name, value.property_type))
                columns = (
                    decode_property_value(value, members, people=context.people)
                    if source_id in files and field_id is not None
                    else None
                )
                if columns is not None:
                    session.add(
                        MetadataValue(
                            entity_type=Tool.file.value,
                            entity_id=files[source_id],
                            property_id=field_id,
                            **columns,
                        )
                    )
        # The initiative's properties its layouts name bind as an envelope's
        # do, and are named at their places after its own metadata.
        props = PropertyRestore(session, initiative_id=initiative.id, context=context)
        await props.declare(record.layout_properties)
        placed = {
            **made_ids,
            **{
                len(record.fields) + place: props.bound_id(declared.name, declared.type)
                for place, declared in enumerate(record.layout_properties, start=1)
            },
        }
        remap = tool_layouts_service.Remap(
            statuses=lambda _: None,
            properties=placed.get,
            community=False,
            people=frozenset(
                place
                for place, declared in enumerate(
                    (*record.fields, *record.layout_properties), start=1
                )
                if declared.type == MetadataType.user_reference
            ),
            **await placed_community(
                session,
                CommunityNames.of(record),
                people=context.people,
                member_handles=members,
            ),
        )
        await tool_layouts_service.restore_layouts(
            session,
            tool_layouts_service.Target("collection", collection.id, initiative.id),
            (
                tool_layouts_service.Restored(
                    str(layout.get("kind")),
                    tool_layouts_service.remapped_definition(
                        layout.get("definition") or {}, remap
                    ),
                )
                for layout in record.layouts
                if isinstance(layout, dict)
            ),
            context=context,
        )
        await TagRestore(session).attach(collection, record.tags)
        await props.attach(collection, record.properties)
        await props.settle(collection)
        context.links.register(
            format_ref(SearchEntityType.collection, record.id),
            SearchEntityType.collection,
            collection.id,
        )
        made += 1
    await session.flush()
    return {"collections": made}


class _FolderRecord(SanitizedBaseModel):
    """One folder as a backup carries it, after the one it is in, with what is
    in it by the ids that had where it was exported."""

    model_config = ConfigDict(extra="ignore")

    id: int
    parent_id: int | None = None
    tool: FolderTool
    name: str = Field(min_length=1, max_length=255)
    item_ids: list[int] = []


async def _apply_folders(
    session: AsyncSession,
    initiative,
    user: User,
    payload: dict,
    include: dict[str, bool] | None,
    *,
    context: ImportContext | None,
) -> dict:
    """Make each folder of a tool being imported, and note what is to be put
    in it. Folders already here keep their names: one restored beside a folder
    of its name is numbered, as a moved one is."""
    from app.models.tenant.folder import Folder

    if context is None:
        return {}
    made: dict[int, int] = {}
    for raw in payload.get("folders") or []:
        record = _FolderRecord.model_validate(raw)
        if include is not None and not include.get(record.tool.value, True):
            continue
        folder = await folders_service.restore_folder(
            session,
            Folder(
                initiative_id=initiative.id,
                tool=record.tool,
                parent_id=made.get(record.parent_id or 0),
                name=record.name,
                created_by=user.id,
                created_by_kind=ActorKind.member,
            ),
        )
        made[record.id] = folder.id  # ty: ignore[invalid-assignment] — flushed
        context.folders |= dict.fromkeys(
            ((record.tool.value, i) for i in record.item_ids), folder.id
        )
    return {"folders": len(made)}


async def _apply_initiative_structure(
    session,
    initiative,
    user: User,
    payload,
    *,
    context: ImportContext | None = None,
    created: bool = False,
) -> dict:
    """Create the roles the target lacks, then place people it can name.

    A role keeps every rule the archive gives it that this community has —
    a tool plug-in's keys among them. A built-in role is the target's own,
    so the archive's edits to it are taken only into an initiative this
    import made (``created``), where it is still as it was made.

    A member is placed only where they are somebody already in this
    community — the account the people step mapped their handle to, else the
    member whose handle it is — since an archive names people and does not
    create accounts, and never over a membership that already exists. They
    keep the role they held, and when they joined.
    """
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlmodel import select

    from app.models.tenant.initiative import (
        InitiativeMember,
        InitiativeRoleModel,
        InitiativeRule,
        permission_defaults,
    )

    keys = permission_defaults(routed_tools(session))

    def rules_of(raw: dict) -> dict[str, bool]:
        """A role's rules as the archive gives them: every rule it keeps,
        or, from an archive written before those were carried, the keys it
        held."""
        given = raw.get("rules")
        if isinstance(given, dict):
            return {
                key: on
                for key, on in given.items()
                if key in keys and isinstance(on, bool)
            }
        return {key: True for key in raw.get("permissions") or [] if key in keys}

    async def keep_rules(role: InitiativeRoleModel, rules: dict[str, bool]) -> None:
        for key, on in rules.items():
            await session.exec(
                pg_insert(InitiativeRule)
                .values(
                    initiative_id=role.initiative_id,
                    initiative_role_id=role.id,
                    key=key,
                    enabled=on,
                )
                .on_conflict_do_update(
                    constraint="uq_initiative_rules_subject", set_={"enabled": on}
                )
            )

    roles = {
        role.name: role
        for role in await session.exec(
            select(InitiativeRoleModel).where(
                InitiativeRoleModel.initiative_id == initiative.id
            )
        )
    }
    roles_created = 0
    roles_kept = 0
    for raw in payload.get("roles") or []:
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        if name in roles:
            if created and roles[name].is_builtin and raw.get("is_builtin"):
                await keep_rules(roles[name], rules_of(raw))
                roles_kept += 1
            continue
        role = InitiativeRoleModel(
            initiative_id=initiative.id,
            name=name,
            display_name=str(raw.get("display_name") or name),
            # Built-in-ness is this build's answer, not the archive's: a role
            # the target did not ship with is a custom one here.
            is_builtin=False,
            is_manager=bool(raw.get("is_manager")),
            override_share_restrictions=bool(raw.get("override_share_restrictions")),
            position=int(raw.get("position") or 0),
            created_by=user.id,
            created_by_kind=ActorKind.member,
        )
        session.add(role)
        await session.flush()
        await keep_rules(role, rules_of(raw))
        roles[name] = role
        roles_created += 1

    placed = 0
    members = payload.get("members") or []
    if members:
        handles = await load_guild_member_handles(
            session, guild_id=routed_guild_id(session)
        )
        community = set(handles.values())
        already = {
            row
            for row in await session.exec(
                select(InitiativeMember.user_id).where(
                    InitiativeMember.initiative_id == initiative.id
                )
            )
        }
        for raw in members:
            handle = raw.get("handle") if isinstance(raw.get("handle"), str) else None
            mapped = context.people.user_id(handle) if context is not None else None
            user_id = (
                mapped
                if mapped is not None and mapped in community
                else handles.get(handle_key(handle))
            )
            if user_id is None or user_id in already:
                continue
            role = roles.get(raw.get("role") or "")
            joined = _parsed_datetime(raw.get("joined_at"))
            session.add(
                InitiativeMember(
                    initiative_id=initiative.id,
                    user_id=user_id,
                    role_id=role.id if role is not None else None,
                    **({"joined_at": joined} if joined is not None else {}),
                )
            )
            already.add(user_id)
            placed += 1
    await session.flush()
    return {
        "initiative_roles": roles_created,
        "initiative_roles_kept": roles_kept,
        "initiative_members": placed,
    }


def _parsed_datetime(raw: Any) -> datetime | None:
    """A moment an archive wrote, or ``None``."""
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


async def _uploaded_file(
    session: AsyncSession,
    storage_key: str,
    *,
    name: str,
    filename: str,
    initiative,
    user: User,
) -> tuple[Any, dict[str, Any]] | None:
    """A file of the initiative for a restored upload, and its first version's
    columns — or ``None`` where the blob was not restored or is not a type an
    uploaded file holds."""
    from app.core.file_types import type_of_media
    from app.models.tenant.file import File
    from app.models.tenant.upload import Upload
    from app.services.tenant import file_versions

    upload = (
        await session.exec(select(Upload).where(Upload.filename == storage_key))
    ).one_or_none()
    if upload is None:
        return None
    content_type = await file_versions.stored_file_type(
        routed_guild_id(session), storage_key, filename=filename
    )
    if content_type is None:
        return None
    file = File(
        name=name,
        file_type=type_of_media(content_type),
        content={},
        initiative_id=initiative.id,
        created_by=user.id,
        created_by_kind=ActorKind.member,
    )
    stored = {
        "file_url": f"/uploads/{routed_guild_id(session)}/{storage_key}",
        "original_filename": filename,
        "file_content_type": content_type,
        "file_size": upload.size_bytes,
    }
    return file, stored


async def _apply_file_entry(
    session: AsyncSession,
    archive: zipfile.ZipFile,
    entry: ManifestEntry,
    initiative,
    user: User,
    assets_by_key: dict[str, Any],
    base: dict,
    *,
    context: ImportContext | None = None,
) -> EntryResult:
    """An uploaded file: its content is the restored ``assets/`` blob. A table
    of text, which an uploaded file cannot hold, becomes a spreadsheet read
    from the zip instead."""
    from app.core.file_types import FileType
    from app.models.tenant.file import File
    from app.services.import_engine.importers._base import (
        PropertyRestore,
        TagRestore,
        grant_ownership,
    )
    from app.services.tenant import file_versions
    from app.services.tenant.attachments import MAX_FILE_SIZE
    from app.services.tenant.files_spreadsheet import FileContentError
    from app.services.tenant.spreadsheet_import import (
        TEXT_TABLE_SUFFIXES,
        parse_spreadsheet_file,
    )

    storage_key = (entry.asset or "").removeprefix("assets/")
    if not storage_key:
        return EntryResult(
            **base, status="failed", error=ImportEngineMessages.IMPORT_INVALID_ENVELOPE
        )
    asset = assets_by_key.get(storage_key)
    stored: dict[str, Any] = {}
    if storage_key.lower().endswith(TEXT_TABLE_SUFFIXES):
        try:
            data = await asyncio.to_thread(
                read_member, archive, entry.asset, max_bytes=MAX_FILE_SIZE
            )
            sheets = await asyncio.to_thread(parse_spreadsheet_file, storage_key, data)
        except KeyError:
            return EntryResult(
                **base,
                status="skipped",
                error=ImportEngineMessages.IMPORT_ASSET_MISSING,
            )
        except (ImportEngineError, FileContentError) as exc:
            return EntryResult(**base, status="failed", error=exc.code)
        file = File(
            name=entry.title,
            file_type=FileType.sheet,
            content={"schema_version": 3, "kind": "spreadsheet", "sheets": sheets},
            initiative_id=initiative.id,
            created_by=user.id,
            created_by_kind=ActorKind.member,
        )
    else:
        # The original name lives in the manifest's asset record — the
        # uploads row's filename IS the storage key.
        made = await _uploaded_file(
            session,
            storage_key,
            name=entry.title,
            filename=asset.original_filename if asset is not None else storage_key,
            initiative=initiative,
            user=user,
        )
        if made is None:
            # Uploads were excluded from this backup, the blob was not
            # restored, or it is not a type an uploaded file holds — recorded, not
            # silently dropped.
            return EntryResult(
                **base,
                status="skipped",
                error=ImportEngineMessages.IMPORT_ASSET_MISSING,
            )
        file, stored = made

    try:
        async with session.begin_nested():
            session.add(file)
            await session.flush()
            await grant_ownership(
                session,
                tool=Tool.file,
                entity_id=file.id,
                target_initiative=initiative,
                importer=user,
            )
            if context is not None:
                await folders_service.place_new(
                    session, Tool.file, file.id, initiative.id, context.folder_id
                )
            if stored:
                await file_versions.add_version(
                    session,
                    file,
                    created_by=user.id,
                    created_by_kind=ActorKind.member,
                    **stored,
                )

            await TagRestore(session).attach(file, entry.tags)
            props = PropertyRestore(
                session, initiative_id=initiative.id, context=context
            )
            await props.attach(
                file,
                [EnvelopePropertyValue.model_validate(p) for p in entry.properties],
            )
            unmatched_handles = await props.settle(file)
    except Exception:
        logger.exception(
            "backup file entry failed path=%s asset=%s", entry.path, entry.asset
        )
        return EntryResult(
            **base, status="failed", error=ImportEngineMessages.IMPORT_APPLY_FAILED
        )
    # The id is reported so the entry can be an end of an edge — a file
    # placed in a wiki is a ``file part_of wiki``, resolved by the
    # deferred pass once the wiki entry has been applied too.
    return EntryResult(
        **base,
        status="created",
        detail=EnvelopeImportResult(
            entity_id=file.id,
            entity_title=file.name,
            created={Tool.file.plural: 1},
            unmatched_handles=unmatched_handles,
        ),
    )


async def _restore_assets(
    session: AsyncSession,
    archive: zipfile.ZipFile,
    manifest: BackupManifest,
    guild_id: int,
    user: User,
    result: BackupImportResult,
    heartbeat: Callable[[], Awaitable[None]] | None = None,
) -> list[str]:
    """Restore the manifest's ``assets/`` files through
    :func:`archive_assets.restore_assets`, each held to the rule for any
    upload, and count what happened on ``result``. Returns the keys written.

    A file named but not in the zip is reported as ``asset_missing``; one that
    is not a file this app holds is left out and reported as such. Either way
    an entry that needed it is skipped with ``IMPORT_ASSET_MISSING``.
    """
    from app.services.tenant.spreadsheet_import import TEXT_TABLE_SUFFIXES

    assets: dict[str, ArchiveAsset] = {}
    for asset in manifest.assets:
        if asset.storage_key.lower().endswith(TEXT_TABLE_SUFFIXES):
            # Read into a spreadsheet by its entry, not stored as a file.
            continue
        assets.setdefault(
            asset.storage_key,
            ArchiveAsset(
                key=asset.storage_key,
                member=asset.path,
                kind="upload",
                original_filename=asset.original_filename,
                content_type=asset.content_type,
            ),
        )
    restored = await restore_assets(
        session,
        archive,
        list(assets.values()),
        guild_id=guild_id,
        user=user,
        heartbeat=heartbeat,
    )
    result.assets_deduped += restored.deduped
    result.assets_restored += len(restored.written)
    result.asset_bytes += restored.restored_bytes
    result.warnings.extend(f"asset_missing:{key}" for key in restored.missing)
    result.warnings.extend(restored.warnings)
    return restored.written
