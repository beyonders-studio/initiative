"""Putting back what a backup carries about its items beyond their envelopes.

The export writes it beside the envelopes (``services.export.backup_extras``),
keyed by each item's ref where it came from; the import puts it on whatever
that ref became in this job (``ImportContext.links``), and on nothing else. So
it can only ever touch rows the job itself wrote.

* **Sharing** (``restore_sharing``) is put back as it was, narrower where it
  cannot be: a person who is not in the community, a role the initiative does
  not have, and a plug-in are each left off, never stood in for by somebody
  wider. A plug-in install here is not the one that held the grant there, and
  answers to its own configuration, so what it may reach stays the seat's to
  give. Whoever the item names and its sharing no longer lets open it is taken
  off it.
* **Activity** (``restore_activity``): what was said on each item, through the
  one comment writer; the edges between items, through the job's deferred
  link pass; and, for the end of the job, who wrote each item and when, the
  reactions to it, and whether it was archived.
* **What only the platform may write** (``finish``) — an item's author and
  dates, somebody's reaction — goes on last, on the rows the job wrote, once
  everything is in.

The community's own files (``apply_guild_sections``) follow the same rule
about the target: its tags are added to, and its settings, pictures and
initiative defaults are applied only when the import is asked to fill the
community (``restore_community``), never over a community's own by default.
"""

from __future__ import annotations

import base64
import binascii
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from pydantic import ValidationError
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.relationships import RelationshipType
from app.core.tools import Tool
from app.db import gucs
from app.db.query import ids_in
from app.db.session import raise_flag, routed_guild_id, routed_tools
from app.models.platform.user import User
from app.schemas.tenant.brand import Brand
from app.schemas.tenant.project_export import (
    ProjectExportComment,
    ProjectExportPropertyDefinition,
)
from app.services.import_engine.comments import ImportedComment, write_comments
from app.services.import_engine.common import (
    handle_key,
    load_guild_member_handles,
    load_initiative_member_handles,
)
from app.services.import_engine.context import ImportContext
from app.services.import_engine.people import quoted_account

logger = logging.getLogger(__name__)

#: The structural entries this module reads, by their ``type``.
SHARING_TYPE = "initiative-sharing"
ACTIVITY_TYPE = "initiative-activity"
LAYOUTS_TYPE = "initiative-layouts"

#: The dates an item's history may set, besides its archive stamp.
_DATES = ("created_at", "updated_at", "published_at")
#: What a grant may give besides ownership.
_SHARED_LEVELS = ("read", "write")


def _kind(endpoint: Any) -> str:
    return str(getattr(endpoint.kind, "value", endpoint.kind))


#: The kinds a reaction may be on (``app.core.reactions``).
_REACTABLE = ("post", "comment")


def _when(raw: Any, shift_days: int) -> datetime | None:
    """A date an archive wrote, moved by ``shift_days`` whole days."""
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed + timedelta(days=shift_days)


async def restore_sharing(
    session: AsyncSession,
    payload: dict[str, Any],
    *,
    initiative_id: int | None,
    importer: User,
    context: ImportContext,
) -> int:
    """Share each item the job wrote as its archive says it was shared, and
    return how many items that was.

    The non-owner grants are written first, while the importer still owns
    the item, and the ownership handed on last, in one move
    (``ownership.set_resource_owner``). An owner who is not in the
    community leaves the importer holding it, as a restore without sharing
    does. A row of the community's own stays with the plug-in that holds it.
    """
    from app.services import permissions as permissions_service
    from app.services.tenant import named_people
    from app.services.tenant.ownership import Owner, set_resource_owner

    grants = payload.get("grants")
    if not isinstance(grants, dict):
        return 0
    tools = routed_tools(session)
    guild_id = routed_guild_id(session)
    roster = await load_guild_member_handles(session, guild_id=guild_id)
    roles: dict[str, int] = {}
    if initiative_id is not None:
        from sqlmodel import select

        from app.models.tenant.initiative import InitiativeRoleModel

        roles = {
            role.name: int(role.id or 0)
            for role in await session.exec(
                select(InitiativeRoleModel).where(
                    InitiativeRoleModel.initiative_id == initiative_id
                )
            )
        }

    def person(handle: Any) -> int | None:
        if not isinstance(handle, str) or not handle.strip():
            return None
        mapped = context.people.user_id(handle)
        return mapped if mapped is not None else roster.get(handle_key(handle))

    restored = 0
    for ref, records in grants.items():
        endpoint = context.links.lookup(ref)
        if endpoint is None or not isinstance(records, list):
            continue
        kind = _kind(endpoint)
        record = tools.by_kind.get(kind)
        if record is None:
            continue
        tool = record if record.installed else Tool(kind)
        owner_id: int | None = None
        shares: list[SimpleNamespace] = []
        for raw in records:
            if not isinstance(raw, dict) or raw.get("level") not in (
                "owner",
                *_SHARED_LEVELS,
            ):
                continue
            level = raw["level"]
            grantee: dict[str, Any] | None = None
            if raw.get("all_members") is True:
                grantee = {"all_initiative_members": True}
            elif "handle" in raw:
                user_id = person(raw.get("handle"))
                if user_id is not None and level == "owner":
                    owner_id = owner_id or user_id
                elif user_id is not None:
                    grantee = {"user_id": user_id}
            elif "role" in raw and raw.get("role") in roles:
                grantee = {"role_id": roles[raw["role"]]}
            if grantee is None or level not in _SHARED_LEVELS:
                continue
            shares.append(
                SimpleNamespace(
                    level=level,
                    user_id=grantee.get("user_id"),
                    role_id=grantee.get("role_id"),
                    all_initiative_members=grantee.get("all_initiative_members", False),
                    plugin_install_id=None,
                )
            )
        if initiative_id is not None:
            shares = await _reaching(session, shares, tool, initiative_id)
        # The importer holds the item while this runs; a share naming them
        # would stand beside their owner row, so it waits until that row has
        # gone to the item's own owner, and is not needed where it stays.
        holder = importer.id if initiative_id is not None else None
        own = next(
            (s for s in shares if holder is not None and s.user_id == holder), None
        )
        await permissions_service.replace_resource_grants(
            session,
            resource_type=kind,
            resource_id=endpoint.id,
            guild_id=guild_id,
            initiative_id=initiative_id,
            owner_id=owner_id if owner_id is not None else holder,
            grants=[
                share for share in shares if holder is None or share.user_id != holder
            ],
        )
        if initiative_id is not None and owner_id not in (None, importer.id):
            await set_resource_owner(
                session,
                tool=tool,
                row=SimpleNamespace(id=endpoint.id, initiative_id=initiative_id),
                new_owner=Owner(user_id=owner_id),
            )
            if own is not None:
                await _share_with_importer(
                    session, kind, endpoint.id, initiative_id, importer, own.level
                )
        await session.flush()
        await named_people.sweep(
            session, named_people.Governing(tool, endpoint.id, initiative_id)
        )
        restored += 1
    await session.flush()
    return restored


async def _share_with_importer(
    session: AsyncSession,
    kind: str,
    resource_id: int,
    initiative_id: int,
    importer: User,
    level: str,
) -> None:
    """Give the importer the share the archive gave them, now that the owner
    row they held while the item was written is its owner's. They hold no
    row on it by then; one already there is left as it is."""
    from sqlmodel import select

    from app.models.tenant.resource_grant import ResourceAccessLevel, ResourceGrant

    await session.flush()
    held = (
        await session.exec(
            select(ResourceGrant.id).where(
                ResourceGrant.resource_type == kind,
                ResourceGrant.resource_id == resource_id,
                ResourceGrant.user_id == importer.id,
            )
        )
    ).first()
    if held is None:
        session.add(
            ResourceGrant(
                resource_type=kind,
                resource_id=resource_id,
                user_id=importer.id,
                level=ResourceAccessLevel(level),
                initiative_id=initiative_id,
            )
        )
        await session.flush()


async def _reaching(
    session: AsyncSession, shares: list[SimpleNamespace], tool: Any, initiative_id: int
) -> list[SimpleNamespace]:
    """The shares that reach somebody: to a member, or a role, whose role
    lets them use the tool here. Sharing refuses one that would do nothing,
    and one the archive held that does nothing here is left off."""
    from app.services import rls as rls_service

    users = {share.user_id for share in shares if share.user_id is not None}
    roles = {share.role_id for share in shares if share.role_id is not None}
    members = (
        await rls_service.members_permitted(
            session, initiative_id=initiative_id, user_ids=users, tool=tool
        )
        if users
        else set()
    )
    permitting = (
        await rls_service.roles_permitting(
            session, initiative_id=initiative_id, role_ids=roles, tool=tool
        )
        if roles
        else set()
    )
    return [
        share
        for share in shares
        if (share.user_id is None or share.user_id in members)
        and (share.role_id is None or share.role_id in permitting)
    ]


async def restore_activity(
    session: AsyncSession,
    payload: dict[str, Any],
    *,
    initiative_id: int | None,
    importer: User,
    context: ImportContext,
    shift_days: int = 0,
) -> dict[str, int]:
    """Write what was said on each item the job wrote, record the edges
    between them for the job's link pass, and hold their history, the
    reactions to them and their archive stamps for the end of the job.
    Returns what it wrote and recorded, by what."""
    items = payload.get("items")
    items = items if isinstance(items, dict) else {}
    tools = routed_tools(session)
    commentable = set(tools.comment_targets)
    guild_id = routed_guild_id(session)
    roster = await load_guild_member_handles(session, guild_id=guild_id)
    member_handles = (
        await load_initiative_member_handles(session, initiative_id=initiative_id)
        if initiative_id is not None
        else roster
    )
    counts = {"comments": 0, "reactions": 0, "relationships": 0, "history": 0}

    for ref, entry in items.items():
        endpoint = context.links.lookup(ref)
        if endpoint is None or not isinstance(entry, dict):
            continue
        kind = _kind(endpoint)
        thread = entry.get("comments")
        if isinstance(thread, list) and thread and kind in commentable:
            comments = []
            for raw in thread:
                try:
                    said = ProjectExportComment.model_validate(raw)
                except ValidationError:
                    continue
                comments.append(
                    ImportedComment(
                        body=said.body,
                        author_handle=said.author_handle,
                        author_name=said.author_name,
                        created_at=(
                            said.created_at + timedelta(days=shift_days)
                            if said.created_at is not None
                            else None
                        ),
                        external_ref=said.external_ref,
                        reply_to_ref=said.reply_to_ref,
                        mention_handles=said.mention_handles,
                    )
                )
            # A comment keeps the author the people step placed, as one an
            # importer writes does.
            await raise_flag(session, gucs.IMPORTING)
            counts["comments"] += await write_comments(
                session,
                subject_type=kind,
                subject_id=endpoint.id,
                comments=comments,
                context=context,
                member_handles=member_handles,
                importer_id=importer.id,
            )
            await raise_flag(session, gucs.IMPORTING, False)

        columns: dict[str, Any] = {}
        author = quoted_account(
            entry.get("author_handle")
            if isinstance(entry.get("author_handle"), str)
            else None,
            people=context.people,
            member_handles=member_handles,
        )
        if author is not None:
            columns["created_by"] = author
        for column in _DATES:
            if (when := _when(entry.get(column), shift_days)) is not None:
                columns[column] = when
        if entry.get("comments_enabled") is False:
            columns["comments_enabled"] = False
        if columns:
            context.history.append((kind, endpoint.id, columns))
            counts["history"] += 1
        context.archive_later(
            kind, endpoint.id, _when(entry.get("archived_at"), shift_days)
        )

    # Reactions after every comment of this part is in: one may be to a
    # comment written just now. One to a ref not written yet (a comment a
    # later part brings) waits for the end of the job (``finish``).
    from app.schemas.tenant.reaction import ReactionToggle

    for ref, entry in items.items():
        given = entry.get("reactions") if isinstance(entry, dict) else None
        if not isinstance(given, list):
            continue
        endpoint = context.links.lookup(ref)
        if endpoint is not None and _kind(endpoint) not in _REACTABLE:
            continue
        for raw in given:
            if not isinstance(raw, dict) or not isinstance(raw.get("handle"), str):
                continue
            user_id = context.people.user_id(raw["handle"]) or roster.get(
                handle_key(raw["handle"])
            )
            try:
                emoji = ReactionToggle.model_validate({"emoji": raw.get("emoji")}).emoji
            except ValidationError:
                continue
            if user_id is None:
                continue
            when = _when(raw.get("created_at"), shift_days)
            if endpoint is None:
                context.reaction_refs.append((ref, user_id, emoji, when))
                continue
            context.reactions.append(
                (_kind(endpoint), endpoint.id, user_id, emoji, when)
            )
            counts["reactions"] += 1

    linkable = {t.value for t in _linkable_types()}
    for edge in payload.get("relationships") or []:
        if not isinstance(edge, dict) or edge.get("type") not in linkable:
            continue
        context.links.link(
            edge.get("source") if isinstance(edge.get("source"), str) else None,
            RelationshipType(edge["type"]),
            edge.get("target") if isinstance(edge.get("target"), str) else None,
        )
        counts["relationships"] += 1
    await session.flush()
    return counts


def _linkable_types() -> tuple[RelationshipType, ...]:
    from app.services.tenant.project_export import EXPORTED_LINK_TYPES

    return EXPORTED_LINK_TYPES


async def restore_shared_layouts(
    session: AsyncSession,
    payload: dict[str, Any],
    *,
    initiative_id: int,
    context: ImportContext,
) -> int:
    """Lay out the initiative's tools that are laid out once for it — its
    calendar, its notices, a tool plug-in's own lists — as the archive says,
    its properties bound by name and the community's tags, people and
    plug-ins by theirs. A layout this community cannot draw, or of a tool it
    does not have, is drawn as shipped. Returns how many tools were laid
    out."""
    from app.models.tenant.property import PropertyType
    from app.services.import_engine.importers._base import PropertyRestore
    from app.services.tenant import tool_layouts
    from app.services.tenant.layout_community import CommunityNames, placed_community

    layouts = payload.get("layouts")
    if not isinstance(layouts, list) or not layouts:
        return 0
    declared: list[ProjectExportPropertyDefinition] = []
    for raw in payload.get("layout_properties") or []:
        try:
            declared.append(ProjectExportPropertyDefinition.model_validate(raw))
        except ValidationError:
            continue
    props = PropertyRestore(session, initiative_id=initiative_id, context=context)
    await props.declare(declared)
    placed, promoted = props.placed(declared)
    remap = tool_layouts.Remap(
        statuses=lambda _: None,
        properties=placed.get,
        promoted=promoted,
        community=False,
        people=frozenset(
            place
            for place, definition in enumerate(declared, start=1)
            if definition.type == PropertyType.user_reference
        ),
        **await placed_community(
            session,
            CommunityNames.of(payload),
            initiative_id=initiative_id,
            people=context.people,
            member_handles=await load_guild_member_handles(
                session, guild_id=routed_guild_id(session)
            ),
        ),
    )
    tools = routed_tools(session)
    by_tool: dict[str, list[tool_layouts.Restored]] = {}
    for raw in layouts:
        if not isinstance(raw, dict) or raw.get("tool") not in tools.by_kind:
            continue
        definition = raw.get("definition")
        by_tool.setdefault(str(raw["tool"]), []).append(
            tool_layouts.Restored(
                str(raw.get("kind")),
                tool_layouts.remapped_definition(
                    definition if isinstance(definition, dict) else {}, remap
                ),
            )
        )
    for tool, restored in by_tool.items():
        await tool_layouts.restore_layouts(
            session,
            tool_layouts.Target(tool, None, initiative_id),
            restored,
            context=context,
        )
    return len(by_tool)


async def finish(guild_id: int, context: ImportContext) -> None:
    """Put on what only the platform may write about the rows the job wrote:
    who wrote each and when, and the reactions to them. On the system engine,
    since an author and somebody's reaction are theirs alone to write through
    the app, and only on the rows the job's own ref map named."""
    # The reactions read before the comment they are to was written: placed
    # now, where the job wrote it after all.
    for ref, user_id, emoji, when in context.reaction_refs:
        endpoint = context.links.lookup(ref)
        if endpoint is not None and _kind(endpoint) in _REACTABLE:
            context.reactions.append(
                (_kind(endpoint), endpoint.id, user_id, emoji, when)
            )
    context.reaction_refs.clear()
    if not context.history and not context.reactions:
        return
    from app.db import cohorts
    from app.db.request_context import SystemGuild
    from app.db.session import session_tools, set_rls_context
    from app.models.tenant.reaction import Reaction

    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, SystemGuild(guild_id))
        tools = await session_tools(session)
        for kind, entity_id, columns in context.history:
            name = tools.kind_tables.get(kind)
            table = tools.tables.get(name) if name is not None else None
            if table is None:
                continue
            values = {key: value for key, value in columns.items() if key in table.c}
            if "created_by" in values and "created_by_kind" in table.c:
                values["created_by_kind"] = "member"
            if values:
                await session.exec(
                    update(table).where(table.c.id == entity_id).values(**values)
                )
        now = datetime.now(UTC)
        for kind, entity_id, user_id, emoji, when in context.reactions:
            await session.exec(
                pg_insert(Reaction)
                .values(
                    target_type=kind,
                    target_id=entity_id,
                    emoji=emoji,
                    created_by=user_id,
                    created_by_kind="member",
                    created_at=when or now,
                )
                .on_conflict_do_nothing(constraint="uq_reactions_target_user_emoji")
            )
        await session.commit()


async def apply_guild_sections(
    session: AsyncSession,
    sections: dict[str, dict[str, Any]],
    *,
    user: User,
    guild_id: int,
    restore_community: bool,
) -> dict[str, int]:
    """Apply the community's own files (``sections``, each payload by its
    key) and say what each did.

    The tag vocabulary is always added to: a tag the community lacks is made
    in its colour, one it has keeps its own. The rest describes the
    community it came from, so it is applied only when the import is filling
    this one (``restore_community``): its description, banner, location and
    trash retention; its pictures; and what it sets for every initiative.
    Never its name, who may join it or how it is listed, its sign-in and
    security rules, its roster, its roles or its plug-ins: those are the
    target's, and an archive is not how they change."""
    from app.schemas.tenant.tag import TagBase
    from app.services.import_engine.common import ensure_tag

    applied: dict[str, int] = {}
    tags = sections.get("tags") or {}
    made = 0
    for raw in tags.get("tags") or []:
        # Held to what a tag made by hand is held to.
        try:
            tag = TagBase.model_validate(
                {"name": raw.get("name"), "color": raw.get("color")}
                if isinstance(raw, dict)
                else {}
            )
        except ValidationError:
            continue
        resolved = await ensure_tag(session, name=tag.name, color=tag.color)
        made += int(resolved.created)
    if tags:
        applied["tags"] = made
    if not restore_community:
        return applied

    if settings := sections.get("settings"):
        applied["settings"] = await _apply_settings(
            session, settings, user=user, guild_id=guild_id
        )
    if images := sections.get("images"):
        applied["images"] = await _apply_images(images, guild_id=guild_id)
    if defaults := sections.get("initiative_defaults"):
        applied["initiative_defaults"] = await _apply_initiative_defaults(
            session, defaults, user=user, guild_id=guild_id
        )
    return applied


async def _apply_settings(
    session: AsyncSession, payload: dict[str, Any], *, user: User, guild_id: int
) -> int:
    """The community's description, banner, location, units, trash retention
    and brand, held to what its settings page would accept, written on the seat's
    settings standing and handed back after."""
    from app.api.deps import establish_guild_access
    from app.schemas.platform.guild import CommunityUpdate
    from app.services.platform import guilds as guilds_service
    from app.services.platform import rules
    from app.services.tenant import brand as brand_service

    wanted = {
        key: payload[key]
        for key in ("description", "banner", "location", "units", "retention_days")
        if key in payload
    }
    try:
        update_in = CommunityUpdate.model_validate(wanted)
    except ValidationError:
        logger.info("backup import: community settings refused guild=%s", guild_id)
        return 0
    given = update_in.model_fields_set
    await establish_guild_access(
        session, user, guild_id, on_behalf=True, for_settings=True, for_seat=True
    )
    try:
        await guilds_service.update_guild(
            session,
            guild_id=guild_id,
            description=update_in.description,
            retention_days=update_in.retention_days,
            retention_days_provided="retention_days" in given,
            banner=(
                update_in.banner.model_dump(mode="json") if update_in.banner else None
            ),
            banner_provided="banner" in given and update_in.banner is not None,
            location=(
                update_in.location.model_dump(mode="json")
                if update_in.location
                else None
            ),
            location_provided="location" in given,
            units=update_in.units,
        )
        brand = _restored_brand(payload.get("brand"), guild_id=guild_id)
        if brand is not None and await rules.community_value(
            session, guild_id, "branding"
        ):
            settings = await brand_service.settings_row(session, lock=True)
            await brand_service.write(session, settings, brand, guild_id=guild_id)
        await session.flush()
    finally:
        await establish_guild_access(session, user, guild_id, on_behalf=True)
    return 1


def _restored_brand(raw: Any, *, guild_id: int) -> Brand | None:
    """The backup's brand, its font files addressed in this community, whose
    uploads the restore keeps under the names they had."""
    from app.services.tenant.attachments import UPLOADS_URL_PREFIX

    try:
        brand = Brand.model_validate(raw)
    except ValidationError:
        return None
    for font in brand.fonts.values():
        if font.url:
            font.url = f"{UPLOADS_URL_PREFIX}{guild_id}/{Path(font.url).name}"
    return brand


async def _apply_images(payload: dict[str, Any], *, guild_id: int) -> int:
    """The community's icon and banner, each held to what an upload of it
    is held to, written by the system engine as every guild picture is."""
    from app.core.image_headers import ImageRejected, validate_image
    from app.db import cohorts
    from app.db.request_context import Unattributed
    from app.db.session import set_rls_context
    from app.models.platform.guild_image import (
        BANNER_VARIANTS,
        IMAGE_SPECS,
        GuildImageVariant,
    )
    from app.services.platform import guild_images, rules

    images = payload.get("images")
    if not isinstance(images, dict):
        return 0
    renditions = {}
    for variant in GuildImageVariant:
        raw = images.get(variant.value)
        if not isinstance(raw, dict) or not isinstance(raw.get("data"), str):
            continue
        try:
            data = base64.b64decode(raw["data"], validate=True)
            renditions[variant] = validate_image(IMAGE_SPECS[variant], data)
        except binascii.Error, ValueError, ImageRejected:
            logger.info("backup import: %s picture refused guild=%s", variant, guild_id)
            continue
    async with cohorts.system_session(None) as platform:
        await set_rls_context(platform, Unattributed())
        # A banner's two renditions go together or not at all, and only
        # where the community may show a banner picture, as an upload is.
        if not all(v in renditions for v in BANNER_VARIANTS) or not (
            await rules.community_value(platform, guild_id, "branding")
        ):
            for variant in BANNER_VARIANTS:
                renditions.pop(variant, None)
        if not renditions:
            return 0
        await guild_images.set_images(
            platform, guild_id=guild_id, renditions=renditions
        )
        await platform.commit()
    return len(renditions)


async def _apply_initiative_defaults(
    session: AsyncSession, payload: dict[str, Any], *, user: User, guild_id: int
) -> int:
    """What the community sets for every initiative, for the tools, member
    permissions and plug-ins this community has: a plug-in by its listing."""
    from sqlmodel import col, select

    from app.models.tenant.guild_plugin import GuildPlugin
    from app.models.tenant.initiative import permission_defaults
    from app.schemas.tenant.initiative import (
        InitiativeDefaultsUpdate,
        PluginPermissionDefault,
    )
    from app.services.tenant.guild_plugins import declared_permission_ids
    from app.services.tenant.initiatives import set_community_defaults

    tools = routed_tools(session)
    keys = permission_defaults(tools)
    switches = payload.get("tools") if isinstance(payload.get("tools"), dict) else {}
    member = (
        payload.get("member_permissions")
        if isinstance(payload.get("member_permissions"), dict)
        else {}
    )
    listings = [
        rule
        for rule in payload.get("plugin_member_permissions") or []
        if isinstance(rule, dict) and isinstance(rule.get("listing_uid"), str)
    ]
    installs = (
        dict(
            (
                await session.exec(
                    select(GuildPlugin.listing_uid, GuildPlugin.id).where(
                        ids_in(
                            col(GuildPlugin.listing_uid),
                            [rule["listing_uid"] for rule in listings],
                        )
                    )
                )
            ).all()
        )
        if listings
        else {}
    )
    declared = (
        await declared_permission_ids(session, "initiative") if installs else set()
    )
    plugin_rules = [
        PluginPermissionDefault(
            install_id=installs[rule["listing_uid"]],
            permission=str(rule.get("permission")),
            enabled=rule.get("enabled")
            if isinstance(rule.get("enabled"), bool)
            else None,
        )
        for rule in listings
        if rule["listing_uid"] in installs
        and (installs[rule["listing_uid"]], rule.get("permission")) in declared
    ]
    changes = InitiativeDefaultsUpdate(
        tools={
            kind: on
            for kind, on in switches.items()
            if kind in tools.by_kind and isinstance(on, bool)
        },
        member_permissions={
            key: on
            for key, on in member.items()
            if key in keys and isinstance(on, bool)
        },
        custom_roles=payload.get("custom_roles")
        if isinstance(payload.get("custom_roles"), bool)
        else None,
        plugin_member_permissions=plugin_rules,
    )
    await set_community_defaults(
        session, guild_id=guild_id, changes=changes, actor_user_id=user.id
    )
    return len(changes.tools) + len(changes.member_permissions) + len(plugin_rules)
