"""Guild-level export sections — what a community owns outside its initiatives.

The per-tool envelopes in ``adapters/`` cover the work done *inside* an
initiative. They do not cover the community itself: its configuration, its tag
vocabulary, its roster, or the plug-ins it installed. Those live in guild-level
tables (``db.tenancy.GUILD_LEVEL_TABLES``) and had no representation in a
backup at all, so a guild that exported and re-imported got its content back
and lost everything that made it that community.

Declared as a registry rather than as a list of calls inside the adapter, for
the reason a tool exports unless its record says otherwise: the default is
"a guild-level table is exported", and ``guild_sections_test`` fails until a
new one is either carried by a section here or named in ``EXEMPT`` with a
reason. Remembering to come back to this file is not the mechanism.

Two rules the builders hold to:

* **Secrets never leave.** A row that holds a credential is exempt, and a
  section over a table that holds one selects columns rather than dumping the
  row (``guild_plugins.connection_refs`` is the live example).
* **People are named the way the rest of the app names them.** The roster goes
  through ``GuildMember``/``handle_of``, the same shape every other
  server-generated text uses, so a name reads here exactly as it does
  everywhere else.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.user import User

# ---------------------------------------------------------------------------
# Section builders
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SectionContext:
    """What a builder is given: a guild-routed session, who is asking, and the
    manifest's ``skipped`` list to record anything it leaves out.

    A builder that drops something the caller can see appends to ``skipped``
    rather than staying quiet, so the archive states what it does not hold.
    """

    session: AsyncSession
    user: User
    guild_id: int
    skipped: list = field(default_factory=list)


@dataclass(frozen=True)
class GuildSection:
    """One guild-level file in the archive.

    ``build`` returns the payload and the record count, or ``None`` when the
    community has nothing of this kind — an absent section reads as "none",
    which is why an empty one is not written.

    ``scopes`` decides which exports carry the section. A section describing
    the COMMUNITY — its configuration, its roster, what it installed — belongs
    to the community-scoped export. ``tags`` is in both, because the
    vocabulary is part of the content an initiative archive carries: without
    it every tag in that archive arrives with its colour missing.
    """

    key: str
    path: str
    build: Callable[[SectionContext], Awaitable[tuple[dict[str, Any], int] | None]]
    scopes: frozenset[str] = frozenset({"guild"})


async def _build_settings(ctx: SectionContext) -> tuple[dict[str, Any], int] | None:
    """The community's own configuration: the row people edit under Settings,
    plus the guild-level flags that live on the ``guilds`` row itself."""
    from sqlmodel import select

    from app.core.rules import COMMUNITY_RULES, SetBy, SignInRequirement, writers
    from app.models.platform.guild import Guild
    from app.models.tenant.guild_setting import GuildSetting
    from app.services.platform import rules

    guild = await ctx.session.get(Guild, ctx.guild_id)
    if guild is None:
        return None
    setting = (await ctx.session.exec(select(GuildSetting).limit(1))).first()
    stored = (
        await rules.community_values(
            ctx.session, [ctx.guild_id], applied=False, own=True
        )
    )[ctx.guild_id]
    payload: dict[str, Any] = {
        "type": "guild-settings",
        "schema_version": 1,
        "name": guild.name,
        "description": guild.description,
        "join_policy": guild.join_policy,
        "categories": list(guild.categories or []),
        "location": guild.location,
        "has_adult_content": guild.has_adult_content,
        # Every rule the community wrote itself; a sign-in requirement in the
        # shape the settings page reads it. What the deployment sets, its plan
        # and its surfaces among it, stays behind.
        **{
            key: {
                "policy": value.policy,
                "provider_id": value.provider_id,
                "require_methods": sorted(m.value for m in value.methods),
            }
            if isinstance(value, SignInRequirement)
            else value
            for key, value in stored.items()
            if SetBy.community in writers(COMMUNITY_RULES[key])
        },
        "banner": dict(guild.banner or {}),
        "retention_days": setting.retention_days if setting else None,
    }
    return payload, 1


async def _build_tags(ctx: SectionContext) -> tuple[dict[str, Any], int] | None:
    """The tag vocabulary. Envelopes reference tags by NAME, so without this
    the definitions — colour, and the fact that a tag existed at all before
    anything was tagged with it — do not survive a round trip."""
    from sqlmodel import select

    from app.models.tenant.tag import Tag

    rows = list(await ctx.session.exec(select(Tag).order_by(Tag.name.asc())))
    if not rows:
        return None
    payload = {
        "type": "guild-tags",
        "schema_version": 1,
        "tags": [
            {"name": tag.name, "color": tag.color, "created_at": _iso(tag.created_at)}
            for tag in rows
        ],
    }
    return payload, len(rows)


async def _build_members(ctx: SectionContext) -> tuple[dict[str, Any], int] | None:
    """Who was in the community, at what guild role, and whether their
    personal API keys reached it.

    Named by handle rather than by id: an id means nothing in the instance the
    archive is restored into, while a handle is the identifier that reads the
    same everywhere (it is how ``ManifestPerson`` already inventories comment
    authors). The numeric id rides along as the same-instance fast path.

    People come from ``GuildMember``, the projection already narrowed to the
    routed guild's members, rather than from the unnarrowed one filtered by a
    list of ids — so the roster is this community's by construction.
    """
    from sqlmodel import select

    from app.core.user_display import handle_of
    from app.models.platform.guild import GuildMembership
    from app.models.platform.rule import CommunityRule
    from app.models.platform.user_profile_view import GuildMember

    memberships = list(
        await ctx.session.exec(
            select(GuildMembership)
            .where(GuildMembership.guild_id == ctx.guild_id)
            .order_by(GuildMembership.user_id.asc())
        )
    )
    if not memberships:
        return None
    profiles = {
        profile.id: profile for profile in await ctx.session.exec(select(GuildMember))
    }
    # The members whose keys the seat turned off; everybody else's reach it.
    keys_off = set(
        await ctx.session.exec(
            select(CommunityRule.user_id).where(
                CommunityRule.guild_id == ctx.guild_id,
                CommunityRule.key == "api_keys",
                CommunityRule.user_id.is_not(None),  # type: ignore[union-attr]
                CommunityRule.enabled.is_(False),  # type: ignore[union-attr]
            )
        )
    )
    members = []
    for membership in memberships:
        profile = profiles.get(membership.user_id)
        members.append(
            {
                "user_id": membership.user_id,
                "handle": handle_of(profile) if profile else None,
                "name": membership.display_name,
                "role": _enum_value(membership.role),
                "api_keys_allowed": membership.user_id not in keys_off,
                "joined_at": _iso(getattr(membership, "created_at", None)),
            }
        )
    payload = {"type": "guild-members", "schema_version": 1, "members": members}
    return payload, len(members)


async def _build_roles(ctx: SectionContext) -> tuple[dict[str, Any], int] | None:
    """The community's custom roles, each with what it holds and who holds it
    now, by handle as the members section names people."""
    from sqlmodel import col, select

    from app.core.user_display import handle_of
    from app.models.platform.user_profile_view import GuildMember
    from app.models.tenant.custom_role import CustomRole, CustomRolePluginPermission
    from app.models.tenant.guild_plugin import GuildPlugin
    from app.services.tenant import custom_roles

    roles = list(
        await ctx.session.exec(select(CustomRole).order_by(col(CustomRole.name)))
    )
    if not roles:
        return None
    # A role's plug-in permissions name the plug-in as the plugins section
    # does: by its listing.
    kept: dict[int, list[dict[str, str]]] = {}
    for role_id, listing_uid, permission in await ctx.session.exec(
        select(
            CustomRolePluginPermission.role_id,
            GuildPlugin.listing_uid,
            CustomRolePluginPermission.permission,
        )
        .join(GuildPlugin, GuildPlugin.id == CustomRolePluginPermission.install_id)
        .order_by(GuildPlugin.listing_uid, CustomRolePluginPermission.permission)
    ):
        kept.setdefault(role_id, []).append(
            {"listing_uid": listing_uid, "permission": permission}
        )
    holders = await custom_roles.holders(ctx.session, ctx.guild_id)
    profiles = {
        profile.id: profile for profile in await ctx.session.exec(select(GuildMember))
    }
    payload = {
        "type": "guild-roles",
        "schema_version": 2,
        "roles": [
            {
                "name": role.name,
                "base_rung": role.base_rung,
                "surfaces": list(role.surfaces),
                "plugin_permissions": kept.get(role.id, []),
                "holders": [
                    handle_of(profiles[user_id])
                    for user_id, role_id in holders
                    if role_id == role.id and user_id in profiles
                ],
            }
            for role in roles
        ],
    }
    return payload, len(roles)


async def _build_plugins(ctx: SectionContext) -> tuple[dict[str, Any], int] | None:
    """Plug-ins the community installed — built-in ones only.

    A plug-in published by anybody but this build is not ours to put in a file:
    its definition belongs to its publisher, and restoring it elsewhere means
    installing it there from the catalog, not unpacking a copy. Third-party
    installs are recorded in the manifest's ``skipped`` list instead, so the
    archive says they existed.

    Columns are selected rather than dumped: ``secret_fields`` and
    ``connection_refs`` never appear, and the secret values are in
    ``guild_plugin_secrets``, which is exempt.
    """
    from sqlmodel import select

    from app.models.tenant.guild_plugin import GuildPlugin
    from app.schemas.tenant.backup_export import ManifestSkipped
    from app.services.export.provenance import THIRD_PARTY_REASON, builtin_listing_uids

    rows = list(
        await ctx.session.exec(select(GuildPlugin).order_by(GuildPlugin.id.asc()))
    )
    if not rows:
        return None
    builtin = await builtin_listing_uids(
        ctx.session, [row.listing_uid for row in rows if row.listing_uid]
    )
    kept = []
    for row in rows:
        if row.listing_uid in builtin:
            kept.append(row)
        else:
            ctx.skipped.append(
                ManifestSkipped(
                    tool="plugin",
                    entity_id=row.id,
                    title=row.name,
                    reason=THIRD_PARTY_REASON,
                )
            )
    if not kept:
        return None
    from sqlmodel import col, select

    from app.models.tenant.initiative import InitiativeRoleModel, InitiativeRule
    from app.services.tenant.guild_plugins import placements_by_install

    placements = await placements_by_install(ctx.session, [row.id for row in kept])
    # Who holds each install's initiative permissions: a role's answer, by the
    # role's name in its initiative, or what members hold in every initiative.
    rules: dict[int, list[dict[str, Any]]] = {}
    for rule, role_name in await ctx.session.exec(
        select(InitiativeRule, InitiativeRoleModel.name)
        .outerjoin(
            InitiativeRoleModel,
            col(InitiativeRoleModel.id) == InitiativeRule.initiative_role_id,
        )
        .where(col(InitiativeRule.install_id).in_([row.id for row in kept]))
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
    payload = {
        "type": "guild-plugins",
        "schema_version": 3,
        "plugins": [
            {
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
                "permissions": rules.get(row.id, []),
            }
            for row in kept
        ],
    }
    return payload, len(kept)


async def _build_images(ctx: SectionContext) -> tuple[dict[str, Any], int] | None:
    """The pictures the community is known by: its icon, and its banner's
    two renditions, each as its bytes. They are kept on the platform rather
    than in the community's store (``models.platform.guild_image``), so they
    are read there, for the community this export is already the seat's of."""
    import base64

    from sqlmodel import select

    from app.db import cohorts
    from app.db.request_context import Unattributed
    from app.db.session import set_rls_context
    from app.models.platform.guild_image import GuildImage

    async with cohorts.system_session(None) as platform:
        await set_rls_context(platform, Unattributed())
        rows = list(
            await platform.exec(
                select(GuildImage)
                .where(GuildImage.guild_id == ctx.guild_id)
                .order_by(GuildImage.variant)
            )
        )
    if not rows:
        return None
    payload = {
        "type": "guild-images",
        "schema_version": 1,
        "images": {
            row.variant: {
                "content_type": row.content_type,
                "data": base64.b64encode(row.data).decode("ascii"),
            }
            for row in rows
        },
    }
    return payload, len(rows)


async def _build_initiative_defaults(
    ctx: SectionContext,
) -> tuple[dict[str, Any], int] | None:
    """What the community sets for every initiative in it: each tool's
    switch, each permission of the built-in member role, whether managers
    may add roles of their own, and what members hold of each plug-in, the
    plug-in named by its listing as the plugins section names it."""
    from sqlmodel import col, select

    from app.models.tenant.guild_plugin import GuildPlugin
    from app.services.tenant.initiatives import community_defaults

    defaults = await community_defaults(ctx.session)
    listings = dict(
        (
            await ctx.session.exec(
                select(GuildPlugin.id, GuildPlugin.listing_uid).where(
                    col(GuildPlugin.id).in_(
                        [rule.install_id for rule in defaults.plugin_member_permissions]
                    )
                )
            )
        ).all()
        if defaults.plugin_member_permissions
        else []
    )
    plugin_rules = [
        {
            "listing_uid": listings[rule.install_id],
            "permission": rule.permission,
            "enabled": rule.enabled,
        }
        for rule in defaults.plugin_member_permissions
        if listings.get(rule.install_id)
    ]
    count = (
        len(defaults.tools)
        + len(defaults.member_permissions)
        + len(plugin_rules)
        + (0 if defaults.custom_roles else 1)
    )
    if not count:
        return None
    payload = {
        "type": "guild-initiative-defaults",
        "schema_version": 1,
        "tools": dict(defaults.tools),
        "member_permissions": dict(defaults.member_permissions),
        "custom_roles": defaults.custom_roles,
        "plugin_member_permissions": plugin_rules,
    }
    return payload, count


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _enum_value(value) -> Any:
    return getattr(value, "value", value)


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

GUILD_SECTIONS: tuple[GuildSection, ...] = (
    GuildSection("settings", "guild/settings.json", _build_settings),
    GuildSection("images", "guild/images.json", _build_images),
    GuildSection(
        "initiative_defaults",
        "guild/initiative-defaults.json",
        _build_initiative_defaults,
    ),
    GuildSection(
        "tags",
        "guild/tags.json",
        _build_tags,
        scopes=frozenset({"guild", "initiative"}),
    ),
    GuildSection("members", "guild/members.json", _build_members),
    GuildSection("roles", "guild/roles.json", _build_roles),
    GuildSection("plugins", "guild/plugins.json", _build_plugins),
)


def sections_for(scope_kind: str) -> tuple[GuildSection, ...]:
    """The sections an export at this scope may carry."""
    return tuple(s for s in GUILD_SECTIONS if scope_kind in s.scopes)


# Guild-level table -> the section key that carries it. Checked against
# ``db.tenancy.GUILD_LEVEL_TABLES`` (an independent source) by
# ``guild_sections_test``.
SECTION_TABLES: dict[str, str] = {
    "guild_settings": "settings",
    "tags": "tags",
    "guild_plugins": "plugins",
    # Each install's placements ride inside its entry in the plugins section.
    "plugin_placements": "plugins",
    # Carried per-initiative rather than at the guild root: an initiative's
    # roster and role set belong beside its content, not in one flat file.
    "initiatives": "initiatives",
    "initiative_members": "initiatives",
    "initiative_roles": "initiatives",
    # An initiative's own rules ride with it; the community's (no initiative)
    # are its initiative defaults.
    "initiative_rules": "initiatives",
    "custom_roles": "roles",
    "custom_role_members": "roles",
    "custom_role_plugin_permissions": "roles",
}

# Guild-level tables deliberately NOT exported, and why. A reason is required:
# it is what a reviewer reads instead of guessing whether the omission was a
# decision or an oversight.
EXEMPT: dict[str, str] = {
    # Credentials. An archive is a file that leaves the deployment.
    "guild_ai_connections": "credentials",
    "guild_ai_connection_keys": "credentials",
    "guild_plugin_secrets": "credentials",
    "guild_plugin_user_connections": "credentials",
    "plugin_connection_secrets": "credentials",
    "plugin_member_consents": "credentials",
    # Operational ledgers about the app's own work. Restoring them would
    # describe a history that did not happen in the instance reading them.
    "data_jobs": "operational",
    "webhook_deliveries": "operational",
    # What each subscription calls the community and its people, for a
    # receiver of this instance's alone.
    "webhook_refs": "operational",
    "plugin_hook_deliveries": "operational",
    "plugin_schedule_runs": "operational",
    "timer_marks": "operational",
    "subscription_progress": "operational",
    # In-flight workflow rather than owned content: a request to join is a
    # question waiting on somebody in THIS instance.
    "initiative_join_requests": "in_flight",
    # A file still arriving, which only this instance's storage holds.
    "pending_uploads": "in_flight",
    # The platform's record of what it holds here. Not the community's to
    # read, so not the community's to carry out.
    "content_holds": "platform",
    # Which of the platform's access grants serves which case: grants only
    # this instance holds, and not the community's to read either.
    "case_grants": "platform",
    # Half of a sign-in rule, whose other half (public.oidc_claim_mappings)
    # names this instance's providers and no archive carries.
    "claim_rule_initiatives": "sign_in",
    # How each member shows the community's lists: theirs rather than the
    # community's, and keyed to ids this instance gave.
    "view_preferences": "personal",
    # Sign-in configuration: it names the deployment's providers, which mean
    # nothing to the instance reading the archive.
    "custom_role_claim_rules": "sign_in",
}

__all__ = [
    "EXEMPT",
    "GUILD_SECTIONS",
    "SECTION_TABLES",
    "GuildSection",
    "SectionContext",
    "sections_for",
]
