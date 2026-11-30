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

A tool plug-in's rows stay in their initiatives, and a tool_instance plug-in's
community rows in ``guild/``: the record names the listing, which is how a
restore knows whose they are.

Credentials never leave. Columns are selected rather than dumped, so
``secret_fields`` and ``connection_refs`` are not read; the secrets, the
members' connections and their consents are in tables no backup carries
(``guild_sections.EXEMPT``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.tenant.guild_plugin import GuildPlugin
from app.schemas.tenant.backup_export import ManifestPlugin, ManifestPluginPart

INSTALL_TYPE = "plugin-install"
VALUES_TYPE = "plugin-values"


def folder(listing_uid: str) -> str:
    return f"plugins/{listing_uid}"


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
        .where(col(InitiativeRule.install_id).in_(ids))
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
    from app.services.tenant import metadata as metadata_service

    installs = list(
        await session.exec(select(GuildPlugin).order_by(col(GuildPlugin.id)))
    )
    kept = await metadata_service.kept_on(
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


__all__ = [
    "INSTALL_TYPE",
    "VALUES_TYPE",
    "folder",
    "install_records",
    "plugin_folders",
]
