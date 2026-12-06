"""A reader's standing in one community, computed once per request.

Every initiative-scoped table's policies defer to three functions —
``initiative_access`` (membership), ``initiative_role_permits`` (the reader's
role in the initiative) and ``resource_access`` (sharing) — plus an inline
sub-select for the tool switch. Each of those contains a sub-select, so
Postgres never inlines it: one executor start per call, per row, per nesting
level. Everything they compute except the ``resource_grants`` probe is the
same for every row of a request: who the reader is, which initiatives they are
in, what their role there permits, whether the community's sign-in policy is
satisfied, the admin fact and the grant flags.

Gate 1 already worked the other way: ``SET ROLE guild_<id>`` once per request.
This module is the rest of the reader's standing, written the same way — in
one statement, after the routing, by the database, from its own rows.

**One statement, no binds.** :data:`STANDING_SQL` is a single ``SELECT`` of
``set_config`` calls whose values are sub-selects. It binds no user and no
community: every sub-select reads them back from ``app.current_user_id`` and
``app.current_guild_id``, which the routing statement has just written, so
there is one source and no way to compute a standing that disagrees with the
session it lands on. ``set_config`` returns what it wrote, so the row the
statement returns is what the policies will read, and :class:`GuildContext` is
built from that row rather than from what Python believed.

**Bound to its community.** A standing means nothing outside the community it
was computed in — initiative 5 in ``guild_7`` and initiative 5 in ``guild_9``
are different rows. Two things keep one from answering under another's
routing. The routing statement writes ``''`` into every key here, so between
routing and standing the standing is empty and an empty standing answers no on
every membership leg. And the standing records the community it was computed
for (``app.standing_guild_id``) — a member's routed community, or the one a
grantee's grant names — which every gate that reads it compares against the
routed one.

**Where it lives.** In ``session.info`` as part of the stored routing
parameters, so the ``after_begin`` replay hook re-applies the routing and the
standing together from one entry: a replayed transaction cannot carry the
routing of one community and the standing of another.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, fields, replace
from typing import TYPE_CHECKING, Any

from app.core.capabilities import may_hold_grant
from app.core.plugin_scopes import (
    LEVEL_SCOPES,
    PLUGIN_SCOPE_PREFIX,
    STANDING_SCOPES,
    InstallLevel,
)
from app.core.rules import COMMUNITY_RULES, OPTION_RULES, SetBy
from app.core.tool_set import BUILTIN_TOOLS, KEPT_TOOL_SETS, ToolSet
from app.core.tools import Tool
from app.db import gucs
from app.db.authorization import LIVE_GRANT, live_membership, sql_values
from app.models.platform.access_grant import (
    AccessGrantPurpose,
    AccessLevel,
    SettingsLevel,
)
from app.models.platform.guild import (
    GUILD_LADDER,
    LIVE_STATUS_VALUES,
    AdminSurface,
    CommunityRole,
    CommunityStatus,
)
from app.models.platform.identity_ref import (
    REF_MAX_LENGTH,
    IdentityEntity,
    IdentityPurpose,
    ref_prefix,
)
from app.models.platform.member_moderation import live_timeout_sql
from app.models.platform.plugin_install import PluginInstallStatus
from app.models.platform.plugin_service_registration import (
    RegistrationKind,
    in_reach_sql,
    registration_live_sql,
)
from app.models.platform.user import UserRole, UserStatus
from app.models.tenant.initiative import (
    BUILTIN_MEMBER_ROLE,
    CLOSED_TO_AI,
    INITIATIVE_CUSTOM_ROLES,
    INITIATIVE_MEMBER_PREFIX,
    INITIATIVE_TOOL_PREFIX,
    permission_defaults,
)
from app.models.tenant.plugin_member_consent import ConsentAccess

if TYPE_CHECKING:  # pragma: no cover
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.platform.access_grant import AccessGrant
    from app.models.platform.guild import Guild, GuildMembership

__all__ = [
    "INSTALL_STANDING_SQL",
    "ISSUABLE_SCOPES_SQL",
    "STANDING_SQL",
    "ActorContext",
    "GuildContext",
    "InstallContext",
    "compute_guild_standing",
    "compute_install_standing",
    "named_ref_candidates",
    "standing_values",
    "tools_on_sql",
]


#: The rungs that administer a community, as the ladder orders them — the
#: one spelling the admin fact and the settings rung are read off.
_ADMIN_RUNGS: tuple[CommunityRole, ...] = tuple(
    rung for rung in GUILD_LADDER if rung.reaches(CommunityRole.admin)
)
_ADMIN_RUNGS_SQL = sql_values(rung.value for rung in _ADMIN_RUNGS)
#: ``app.held_surfaces`` for the admin rung: every surface.
_EVERY_SURFACE = ",".join(surface.value for surface in AdminSurface)
#: The deployment's surface keys (``app.core.rules``) and whether each is open
#: while no row says otherwise, as SQL ``VALUES`` rows.
_SURFACE_DEFAULTS = ", ".join(
    f"('{key}', {str(rule.default).lower()})"
    for key, rule in sorted(COMMUNITY_RULES.items())
    if rule.surface
)
#: The highest rung held wins, so the ladder is walked from the top.
_SETTINGS_RUNG_CASE = "\n".join(
    f"               WHEN bool_or(rung = '{rung.value}') THEN '{rung.value}'"
    for rung in reversed(_ADMIN_RUNGS)
)


def _tool_switches(tools: ToolSet) -> str:
    """Each tool's own switch in the initiative ``i`` names, as rows of
    ``(tool, enabled)``: its ``initiative_rules`` row with no role and no
    install, and ``NULL`` (off) where it has none.

    Rendered from the community's tools, so a new tool reaches the standing
    the moment it is one of them.
    """
    keys = ", ".join(f"('{tool.kind}', '{tool.view_permission}')" for tool in tools)
    return f"""(
        SELECT k.tool, sw.enabled
        FROM (VALUES {keys}) AS k(tool, key)
        LEFT JOIN initiative_rules sw
          ON sw.initiative_id = i.id AND sw.key = k.key
         AND sw.initiative_role_id IS NULL AND sw.install_id IS NULL
      )"""


#: A key's expression, or how one reads the community's tools.
_Expr = str | Callable[[ToolSet], str]


def _writes(values: dict[gucs.Guc, _Expr], tools: ToolSet) -> str:
    """A standing statement's select list: each key written with its
    expression, and returned under its name."""
    return ",\n".join(
        f"  set_config('{guc.name}', {expr(tools) if callable(expr) else expr}, true)"
        f" AS {guc.bind}"
        for guc, expr in values.items()
    )


def _tiers_holding(purpose: AccessGrantPurpose, level: str) -> str:
    """The platform tiers that may hold a grant of ``purpose`` at ``level``,
    as a SQL list."""
    return ", ".join(
        f"'{role.value}'"
        for role in sorted(UserRole, key=str)
        if may_hold_grant(role, purpose.value, level)
    )


#: A grant row ``g`` its holder may hold at their tier as it stands now, not as
#: it stood when the grant was approved (:func:`may_hold_grant`): a
#: ``moderate`` grant while they moderate, any other while they may ask for
#: any or break glass.
_GRANT_HELD = f"""COALESCE(CASE
      WHEN g.purpose = '{AccessGrantPurpose.content.value}'
       AND g.access_level::text = '{AccessLevel.moderate.value}'
      THEN {gucs.PLATFORM_ROLE.sql} IN ({_tiers_holding(AccessGrantPurpose.content, AccessLevel.moderate.value)})
      ELSE {gucs.PLATFORM_ROLE.sql} IN ({_tiers_holding(AccessGrantPurpose.content, AccessLevel.read.value)})
    END, false)"""

#: The request is routed into a guest role: the role in use carries the guest
#: floor. A ``guest`` membership row is read only under one, and under any
#: other role it is no membership and its holder is in no initiative.
_ROUTED_AS_GUEST = "pg_has_role(current_user, 'guest_base', 'USAGE')"

#: What the community sets for every initiative in it: its own
#: ``initiative_rules`` rows, the ones with no initiative
#: (``app.models.tenant.initiative.COMMUNITY_DEFAULT_KEYS``), read once. Each
#: statement's ``WITH`` names it. A row naming an install is that plug-in's
#: permission, read on its own (``my_plugin_rules``).
_COMMUNITY_DEFAULTS_CTE = """community_defaults AS MATERIALIZED (
  SELECT r.key, r.enabled
  FROM initiative_rules r
  WHERE r.initiative_id IS NULL AND r.install_id IS NULL
)"""

#: The roles what the community set for members holds for: the built-in
#: member role, and while the community keeps initiatives to their built-in
#: roles every custom role that is not a manager's. Over a row ``m`` carrying
#: ``member_role`` and ``custom_role``.
_HELD_FOR_MEMBERS = (
    "(m.member_role OR (m.custom_role AND EXISTS ("
    "SELECT 1 FROM community_defaults off"
    f" WHERE off.key = '{INITIATIVE_CUSTOM_ROLES}' AND NOT off.enabled)))"
)

#: Whether a tool's switch is on in the initiative ``t`` names: the
#: community's where it set one, the initiative's own otherwise.
_TOOL_ON = (
    "COALESCE((SELECT cd.enabled FROM community_defaults cd"
    f" WHERE cd.key = '{INITIATIVE_TOOL_PREFIX}' || t.tool), t.enabled)"
)


_ALLOW_AI = COMMUNITY_RULES["allow_ai"]


def _allow_ai_row(alias: str, set_by: SetBy) -> str:
    """The community's ``allow_ai`` row for the whole community, as
    ``set_by`` wrote it."""
    return (
        f"public.community_rules {alias}"
        f" ON {alias}.guild_id = {gucs.ROUTED_GUILD_ID}"
        f" AND {alias}.key = '{_ALLOW_AI.key}' AND {alias}.user_id IS NULL"
        f" AND {alias}.initiative_id IS NULL AND {alias}.set_by = '{set_by.value}'"
    )


#: Where the community lets AI reach (``app.services.platform.rules``), read
#: only while it holds the option the AI rules need: every initiative, or the
#: ones its rows name, which a deployment row for the whole community sets
#: aside. No row where it holds no such option.
_AI_SCOPE_CTE = f"""ai_scope AS MATERIALIZED (
  SELECT COALESCE(d.{_ALLOW_AI.slot.value}, c.{_ALLOW_AI.slot.value},
                  {str(_ALLOW_AI.default).lower()}) AS every,
         CASE WHEN d.id IS NULL THEN ARRAY(
           SELECT r.initiative_id FROM public.community_rules r
           WHERE r.guild_id = {gucs.ROUTED_GUILD_ID}
             AND r.key = '{_ALLOW_AI.key}' AND r.user_id IS NULL
             AND r.initiative_id IS NOT NULL AND r.{_ALLOW_AI.slot.value}
         ) ELSE ARRAY[]::integer[] END AS chosen
  FROM (SELECT 1) AS one
  LEFT JOIN {_allow_ai_row("d", SetBy.deployment)}
  LEFT JOIN {_allow_ai_row("c", SetBy.community)}
  WHERE public.guild_holds_option(
    {gucs.ROUTED_GUILD_ID}, '{OPTION_RULES[_ALLOW_AI.entitlement]}'
  )
)"""


def _person_rows(tools: ToolSet) -> str:
    """The reader's own rows the person statement reads, each table once.
    Every key below is an aggregate over one of these, so a new key picks a
    row set rather than reading its table again. ``my_items`` is a guest's:
    the initiatives of the items shared with them by name, read only when the
    membership row is a guest's."""
    return f"""
WITH my_row AS MATERIALIZED (
  SELECT m.role, m.joined_at,
         (m.role <> '{CommunityRole.guest.value}' OR {_ROUTED_AS_GUEST}) AS routed
  FROM public.guild_memberships m
  WHERE m.guild_id = {gucs.GUILD_ID} AND m.user_id = {gucs.USER_ID}
    AND {live_membership("m")}
),
my_membership AS MATERIALIZED (
  SELECT r.role, r.joined_at FROM my_row r WHERE r.routed
),
my_initiatives AS MATERIALIZED (
  SELECT im.initiative_id, im.role_id,
         COALESCE(r.is_manager, false) AS is_manager,
         COALESCE(r.override_share_restrictions, false) AS overrides,
         COALESCE(r.is_builtin AND r.name = '{BUILTIN_MEMBER_ROLE}', false)
           AS member_role,
         COALESCE(NOT r.is_builtin AND NOT r.is_manager, false) AS custom_role
  FROM initiative_members im
  LEFT JOIN initiative_roles r ON r.id = im.role_id
  WHERE im.user_id = {gucs.USER_ID}
    AND NOT EXISTS (SELECT 1 FROM my_row mr WHERE NOT mr.routed)
),
my_items AS MATERIALIZED (
  SELECT DISTINCT g.initiative_id
  FROM resource_grants g
  WHERE g.user_id = {gucs.USER_ID} AND g.initiative_id IS NOT NULL
    AND EXISTS (
      SELECT 1 FROM my_membership m WHERE m.role = '{CommunityRole.guest.value}'
    )
),
{_COMMUNITY_DEFAULTS_CTE},
-- What the community set for members holds where it reaches the role.
my_role_permissions AS MATERIALIZED (
  SELECT rp.initiative_id, rp.key, COALESCE(cd.enabled, rp.enabled) AS enabled
  FROM my_initiatives m
  JOIN initiative_rules rp
    ON rp.initiative_id = m.initiative_id AND rp.initiative_role_id = m.role_id
   AND rp.install_id IS NULL
  LEFT JOIN community_defaults cd
    ON {_HELD_FOR_MEMBERS} AND cd.key = '{INITIATIVE_MEMBER_PREFIX}' || rp.key
),
-- A plug-in's permissions, as a tool's keys are held: what the community set
-- for members where it reaches the role, in every initiative the reader is
-- in, and otherwise the role's own rows.
my_plugin_rules AS MATERIALIZED (
  SELECT m.initiative_id, c.install_id, c.key, c.enabled
  FROM my_initiatives m
  JOIN initiative_rules c
    ON c.initiative_id IS NULL AND c.install_id IS NOT NULL
  WHERE {_HELD_FOR_MEMBERS}
  UNION ALL
  SELECT rp.initiative_id, rp.install_id, rp.key, rp.enabled
  FROM my_initiatives m
  JOIN initiative_rules rp
    ON rp.initiative_id = m.initiative_id AND rp.initiative_role_id = m.role_id
   AND rp.install_id IS NOT NULL
  WHERE NOT ({_HELD_FOR_MEMBERS} AND EXISTS (
    SELECT 1 FROM initiative_rules c
    WHERE c.initiative_id IS NULL
      AND c.install_id = rp.install_id AND c.key = rp.key
  ))
),
my_grants AS MATERIALIZED (
  SELECT g.purpose, g.access_level::text AS access_level
  FROM public.access_grants g
  WHERE g.guild_id = {gucs.ROUTED_GUILD_ID}
    AND g.user_id = {gucs.USER_ID}
    AND {LIVE_GRANT}
    AND {_GRANT_HELD}
),
{_AI_SCOPE_CTE}{_tool_states(tools)}"""


def _tool_states(tools: ToolSet) -> str:
    """Each installed tool plug-in's state in the community, as ``tool_states``
    rows of ``(kind, install_id, opens, writes, switched_on)``: its tool is there unless
    its install is suspended (by staff, by the platform suspending the
    plug-in, or by the community falling out of its reach), on hold or
    deleted; written unless its install is read-only too; and on in an
    initiative only while the community has the install switched on. The
    states are the platform's, read from its rows for this community, as
    ``registration_lookup`` reads them. Nothing for a community with none."""
    if not tools.installed:
        return ""
    installs = ", ".join(
        f"('{record.listing_uid}', '{record.kind}')" for record in tools.installed
    )
    hidden = sql_values(
        status.value
        for status in (PluginInstallStatus.on_hold, PluginInstallStatus.deleted)
    )
    return f""",
tool_states AS MATERIALIZED (
  SELECT t.kind, a.id AS install_id, s.opens, s.opens AND s.status <> '{PluginInstallStatus.read_only.value}' AS writes,
         s.opens AND a.enabled AS switched_on
  FROM (VALUES {installs}) AS t(listing_uid, kind)
  JOIN guild_plugins a ON a.listing_uid = t.listing_uid
  LEFT JOIN public.plugin_installs pi
    ON pi.guild_id = {gucs.ROUTED_GUILD_ID} AND pi.install_id = a.id
  CROSS JOIN LATERAL (
    SELECT COALESCE(pi.status, '{PluginInstallStatus.active.value}') AS status,
           COALESCE(pi.status NOT IN ({hidden}), true)
             AND pi.suspended_at IS NULL
             AND NOT EXISTS (
               SELECT 1 FROM public.plugin_service_registrations r
               WHERE r.listing_uid = a.listing_uid
                 AND r.kind = '{RegistrationKind.TOOL}'
                 AND (r.suspended_at IS NOT NULL
                   OR NOT COALESCE({in_reach_sql("r", gucs.ROUTED_GUILD_ID)}, false))
             ) AS opens
  ) s
)"""


def _enabled_tools(tools: ToolSet, initiatives: str) -> str:
    """``app.enabled_tools``: each ``<initiative>:<tool>`` pair whose switch is
    on in an initiative of ``initiatives`` (a sub-select of ids). A tool
    plug-in's has one only where its install is placed, its install is
    switched on and its state leaves its tool there."""
    placed = ""
    if tools.installed:
        installed = sql_values(record.kind for record in tools.installed)
        placed = f"""
        AND (t.tool NOT IN ({installed}) OR (t.tool, i.id) IN (
          SELECT ts.kind, pp.initiative_id FROM tool_states ts
          JOIN plugin_placements pp ON pp.install_id = ts.install_id
          WHERE ts.switched_on AND pp.initiative_id IN ({initiatives})))"""
    return f"""COALESCE((
      SELECT string_agg(DISTINCT i.id || ':' || t.tool, ',')
      FROM initiatives i
      CROSS JOIN LATERAL {_tool_switches(tools)} AS t(tool, enabled)
      WHERE {_TOOL_ON}
        AND i.id IN ({initiatives}){placed}
    ), '')"""


def _tool_kinds(state: str) -> _Expr:
    """``app.open_tools`` or ``app.writable_tools``: the kinds of the tool
    plug-ins whose ``tool_states`` row says ``state``."""
    return lambda tools: (
        f"""COALESCE((
      SELECT string_agg(ts.kind, ',' ORDER BY ts.kind) FROM tool_states ts
      WHERE ts.{state}
    ), '')"""
        if tools.installed
        else "''"
    )


def tools_on_sql(tools: ToolSet) -> str:
    """Each ``<initiative>:<tool>`` pair where a tool is on in the routed
    community, among the initiatives ``:initiatives`` (an array of ids) names,
    by the terms ``app.enabled_tools`` is written by: one string, as that key
    holds it. Read with no person, by what reads the community as itself (the
    delivery of its webhooks)."""
    return f"""WITH {_COMMUNITY_DEFAULTS_CTE}{_tool_states(tools)}
SELECT {_enabled_tools(tools, "SELECT unnest(CAST(:initiatives AS integer[]))")}"""


def _held_surfaces(membership: str) -> str:
    """The admin surfaces ``app.current_user_id`` holds by ``membership``, a
    relation of their membership row's ``role`` and ``joined_at``: a custom
    role given during this membership, on the rung the membership holds,
    decides; otherwise the rung does."""
    return f"""COALESCE((
      SELECT CASE
               WHEN r.id IS NOT NULL THEN array_to_string(r.surfaces, ',')
               WHEN m.role IN ({_ADMIN_RUNGS_SQL}) THEN '{_EVERY_SURFACE}'
               ELSE ''
             END
      FROM {membership} m
      LEFT JOIN custom_role_members cm
        ON cm.user_id = {gucs.USER_ID} AND cm.assigned_at >= m.joined_at
      LEFT JOIN custom_roles r
        ON r.id = cm.role_id AND r.base_rung = m.role::text
    ), '')"""


#: What the person statement writes: each standing key and its expression.
_PERSON_STANDING: dict[gucs.Guc, _Expr] = {
    gucs.STANDING_GUILD_ID: f"""COALESCE({gucs.ROUTED_COMMUNITY}, '')""",
    gucs.GUILD_ADMIN: f"""COALESCE((
      SELECT (m.role IN ({_ADMIN_RUNGS_SQL}))::text FROM my_membership m
    ), 'false')""",
    gucs.HELD_SURFACES: _held_surfaces("my_membership"),
    # As the surfaces are held: a custom role on the admin rung keeps the ones
    # it lists, and the admin rung with none holds every one.
    gucs.HELD_PLUGIN_PERMISSIONS: f"""COALESCE((
      SELECT CASE
               WHEN m.role NOT IN ({_ADMIN_RUNGS_SQL}) THEN ''
               WHEN r.id IS NULL THEN '*'
               ELSE COALESCE((
                 SELECT string_agg(p.install_id || ':' || p.permission, ',')
                 FROM custom_role_plugin_permissions p
                 WHERE p.role_id = r.id
               ), '')
             END
      FROM my_membership m
      LEFT JOIN custom_role_members cm
        ON cm.user_id = {gucs.USER_ID} AND cm.assigned_at >= m.joined_at
      LEFT JOIN custom_roles r
        ON r.id = cm.role_id AND r.base_rung = m.role::text
    ), '')""",
    # The seat as ``guild_superadmin()`` answers it, lent by a grant only while
    # the grant is still held.
    gucs.GUILD_SEAT: f"""COALESCE((
      SELECT (public.guild_superadmin({gucs.ROUTED_GUILD_ID}, {gucs.USER_ID})
        AND (EXISTS (
          SELECT 1 FROM my_membership m
          WHERE m.role = '{CommunityRole.superadmin.value}'
        ) OR EXISTS (
          SELECT 1 FROM my_grants g
          WHERE g.purpose = '{AccessGrantPurpose.settings.value}'
            AND g.access_level = '{SettingsLevel.superadmin.value}'
        )))::text
    ), 'false')""",
    gucs.SETTINGS_RUNG: f"""COALESCE((
      SELECT CASE
{_SETTINGS_RUNG_CASE}
             END
      FROM (
        SELECT g.access_level AS rung FROM my_grants g
        WHERE g.purpose = '{AccessGrantPurpose.settings.value}'
      ) AS rungs
    ), '')""",
    gucs.PAM_READ: f"""(
      SELECT EXISTS (
        SELECT 1 FROM my_grants g
        WHERE g.purpose = '{AccessGrantPurpose.content.value}'
      )::text
    )""",
    gucs.PAM_WRITE: f"""(
      SELECT EXISTS (
        SELECT 1 FROM my_grants g
        WHERE g.purpose = '{AccessGrantPurpose.content.value}'
          AND g.access_level = '{AccessLevel.read_write.value}'
      )::text
    )""",
    # A moderate grant reads what the platform holds only while its holder
    # still moderates, which ``my_grants`` holds every grant to.
    gucs.PAM_MODERATE: f"""(
      SELECT EXISTS (
        SELECT 1 FROM my_grants g
        WHERE g.purpose = '{AccessGrantPurpose.content.value}'
          AND g.access_level = '{AccessLevel.moderate.value}'
      )::text
    )""",
    gucs.MEMBER_INITIATIVES: """COALESCE((
      SELECT string_agg(DISTINCT mi.initiative_id::text, ',')
      FROM my_initiatives mi
    ), '')""",
    gucs.MANAGER_INITIATIVES: """COALESCE((
      SELECT string_agg(DISTINCT mi.initiative_id::text, ',')
      FROM my_initiatives mi
      WHERE mi.is_manager
    ), '')""",
    gucs.MEMBER_ROLE_IDS: """COALESCE((
      SELECT string_agg(DISTINCT mi.role_id::text, ',')
      FROM my_initiatives mi
      WHERE mi.role_id IS NOT NULL
    ), '')""",
    gucs.ROLE_GRANTS: """COALESCE((
      SELECT string_agg(DISTINCT rp.initiative_id || ':' || rp.key, ',')
      FROM my_role_permissions rp
      WHERE rp.enabled
    ), '')""",
    gucs.ROLE_DENIES: """COALESCE((
      SELECT string_agg(DISTINCT rp.initiative_id || ':' || rp.key, ',')
      FROM my_role_permissions rp
      WHERE NOT rp.enabled
    ), '')""",
    gucs.PLUGIN_GRANTS: """COALESCE((
      SELECT string_agg(DISTINCT
        pr.initiative_id || ':' || pr.install_id || ':' || pr.key, ',')
      FROM my_plugin_rules pr
      WHERE pr.enabled
    ), '')""",
    gucs.PLUGIN_DENIES: """COALESCE((
      SELECT string_agg(DISTINCT
        pr.initiative_id || ':' || pr.install_id || ':' || pr.key, ',')
      FROM my_plugin_rules pr
      WHERE NOT pr.enabled
    ), '')""",
    gucs.COMMUNITY_TOOLS: f"""COALESCE((
      SELECT string_agg(
        substr(cd.key, {len(INITIATIVE_TOOL_PREFIX) + 1})
          || CASE WHEN cd.enabled THEN '=on' ELSE '=off' END,
        ',' ORDER BY cd.key)
      FROM community_defaults cd
      WHERE cd.key LIKE 'initiative\\_tool.%'
    ), '')""",
    gucs.ENABLED_TOOLS: lambda tools: _enabled_tools(
        tools,
        """
          SELECT mi.initiative_id FROM my_initiatives mi
          UNION ALL
          SELECT it.initiative_id FROM my_items it
        """,
    ),
    gucs.OPEN_TOOLS: _tool_kinds("opens"),
    gucs.WRITABLE_TOOLS: _tool_kinds("writes"),
    gucs.OVERRIDE_INITIATIVES: """COALESCE((
      SELECT string_agg(DISTINCT mi.initiative_id::text, ',')
      FROM my_initiatives mi
      WHERE mi.overrides
    ), '')""",
    gucs.GUEST: f"""COALESCE((
      SELECT (m.role = '{CommunityRole.guest.value}')::text FROM my_membership m
    ), 'false')""",
    gucs.GUEST_ITEM_INITIATIVES: """COALESCE((
      SELECT string_agg(it.initiative_id::text, ',') FROM my_items it
    ), '')""",
    # Each surface as the deployment's row says, else as its default.
    gucs.CLOSED_SURFACES: f"""COALESCE((
      SELECT string_agg(s.key, ',' ORDER BY s.key)
      FROM (VALUES {_SURFACE_DEFAULTS}) AS s(key, open)
      LEFT JOIN public.community_rules r
        ON r.guild_id = {gucs.ROUTED_GUILD_ID}
        AND r.user_id IS NULL
        AND r.set_by = '{SetBy.deployment.value}'
        AND r.key = s.key
      WHERE NOT COALESCE(r.enabled, s.open)
    ), '')""",
    gucs.GUILD_AUTH_OK: """   (SELECT public.guild_auth_satisfied()::text)""",
    # Every initiative, or the chosen ones alone: none while AI is off.
    gucs.AI_REACH: """COALESCE((
      SELECT CASE WHEN a.every THEN 'every' ELSE 'chosen' END FROM ai_scope a
    ), '')""",
    gucs.AI_OPEN: """COALESCE((
      SELECT array_to_string(a.chosen, ',') FROM ai_scope a WHERE NOT a.every
    ), '')""",
    gucs.AI_CLOSED: f"""COALESCE((
      SELECT string_agg(r.initiative_id::text, ',' ORDER BY r.initiative_id)
      FROM ai_scope a
      JOIN initiative_rules r
        ON r.key = '{CLOSED_TO_AI}' AND r.enabled
       AND r.initiative_role_id IS NULL AND r.install_id IS NULL
    ), '')""",
    # The community's content is frozen, or this member is timed out in it.
    gucs.CONTENT_HOLD: f"""COALESCE((
      SELECT (g.status = '{CommunityStatus.read_only.value}' OR EXISTS (
        SELECT 1 FROM my_row r
        JOIN public.member_moderation mm
          ON mm.guild_id = g.id AND mm.user_id = {gucs.USER_ID}
        WHERE {live_timeout_sql("mm", "r.role")}
      ))::text
      FROM public.guilds g
      WHERE g.id = {gucs.GUILD_ID}
    ), 'false')""",
}


#: The one statement. Runs as the routed role, after ``SET ROLE``, so the
#: reads of the shared tables go through those tables' own policies and the
#: routed role's grants (``app_guild_base`` holds ``SELECT`` on
#: ``guild_memberships`` and ``access_grants``, and the read-only floor is
#: derived from it), and the read of ``initiative_members`` resolves in the
#: community's own schema.
def standing_sql(tools: ToolSet) -> str:
    """The person statement of a community with ``tools``."""
    return f"""{_person_rows(tools)}
SELECT
{_writes(_PERSON_STANDING, tools)}
"""


#: :func:`standing_sql` of the built-in tools.
STANDING_SQL = standing_sql(BUILTIN_TOOLS)


# --- An installed plug-in's standing -----------------------------------------
#: The ``plugins:`` scope family names another plug-in rather than a resource of the
#: community's, so it adds nothing to what the install reads or writes.
_PLUGIN_SCOPE_FAMILY = PLUGIN_SCOPE_PREFIX.rstrip(":")
#: The standings, as a SQL list: they name no resource.
_STANDING_SCOPES_SQL = ", ".join(f"'{scope}'" for scope in sorted(STANDING_SCOPES))
_MODERATE_SCOPE = LEVEL_SCOPES[InstallLevel.moderator]
_GUILD_ADMIN_SCOPE = LEVEL_SCOPES[InstallLevel.community_admin]
#: The community statuses whose content is in use, as the person seam reads
#: them.
_LIVE_STATUSES_SQL = sql_values(sorted(LIVE_STATUS_VALUES))

#: A reference row in this install's own sector: the ``plugin`` purpose, the
#: routed community and the plug-in the token was issued to, which ``install``
#: below holds to the routed install's registration. The same predicate the
#: ``identity_refs`` policies for the install floor hold every read and insert
#: to (``app.db.public_rls``).
_IN_INSTALL_SECTOR = (
    f"r.purpose = '{IdentityPurpose.plugin.value}'"
    f" AND r.sector_guild_id = {gucs.GUILD_ID}"
    f" AND r.sector_plugin = {gucs.TOKEN_CLIENT_ID}"
)


def _tool_permission_values(tools: ToolSet) -> str:
    """Each tool's two role keys as a ``VALUES`` list of ``(resource, key,
    for_write)``: viewing it answers to the tool's read scope, creating it to
    its write scope. Rendered from the community's tools, as the switches are."""
    return ", ".join(
        f"('{tool.scope}', '{key}', {str(for_write).lower()})"
        for tool in tools
        for key, for_write in (
            (tool.view_permission, False),
            (tool.create_permission, True),
        )
    )


def _permission_key_values(tools: ToolSet) -> str:
    """Every initiative role key, as a one-column ``VALUES`` list."""
    return ", ".join(f"('{key}')" for key in permission_defaults(tools))


def _permission_default_values(tools: ToolSet) -> str:
    """Every initiative role key with the answer it gets where a role has no
    row for it, as a ``VALUES`` list of ``(key, is_default)``: the defaults
    the content policies hand ``initiative_role_permits``."""
    return ", ".join(
        f"('{key}', {str(on).lower()})"
        for key, on in permission_defaults(tools).items()
    )


#: The scopes an install may use, as ``text[]`` over ``guild_plugins a``: those
#: the seat granted that the pinned version still requests, a container's in
#: its ``service`` block and a declarative plug-in's, which has none, at the top
#: of its manifest. The grant itself is left as the seat set it, so a scope a
#: later version stops requesting stops being carried by every token at once.
#: Read by token issuance, the install standing and the plug-in hub alike.
ISSUABLE_SCOPES_SQL = (
    "ARRAY(SELECT s FROM unnest(a.granted_scopes) AS s "
    "WHERE COALESCE(a.definition -> 'service', a.definition) -> 'scopes' "
    "@> jsonb_build_array(s))"
)

#: The install's content is held read-only, over the guild row ``g``: the
#: community's is frozen, the install's status is read-only, or the member a
#: member token acts for is timed out.
_INSTALL_HOLD = f"""(g.status = '{CommunityStatus.read_only.value}' OR EXISTS (
        SELECT 1 FROM public.plugin_installs pi
        WHERE pi.guild_id = {gucs.GUILD_ID} AND pi.install_id = {gucs.INSTALL_ID}
          AND pi.status = '{PluginInstallStatus.read_only.value}'
      ) OR EXISTS (
        SELECT 1 FROM public.member_moderation mm
        JOIN public.guild_memberships m
          ON m.guild_id = mm.guild_id AND m.user_id = mm.user_id
        WHERE mm.guild_id = g.id AND mm.user_id = {gucs.USER_ID}
          AND {live_timeout_sql("mm", "m.role")}
      ))"""


#: What the install statement writes: each key and its expression.
_INSTALL_STANDING: dict[gucs.Guc, _Expr] = {
    gucs.STANDING_GUILD_ID: f"""COALESCE({gucs.GUILD_ID.text}, '')""",
    gucs.GUILD_ADMIN: """COALESCE((
      SELECT lv.administers::text FROM standing_level lv
    ), 'false')""",
    gucs.HELD_SURFACES: f"""COALESCE((
      SELECT '{_EVERY_SURFACE}' FROM standing_level lv WHERE lv.administers
    ), '')""",
    gucs.HELD_PLUGIN_PERMISSIONS: """''""",
    gucs.PLUGIN_GRANTS: """''""",
    gucs.PLUGIN_DENIES: """''""",
    gucs.GUILD_SEAT: """'false'""",
    gucs.SETTINGS_RUNG: """''""",
    gucs.PAM_GUILD_ID: """''""",
    gucs.PAM_READ: """'false'""",
    gucs.PAM_WRITE: """'false'""",
    gucs.PAM_MODERATE: """'false'""",
    gucs.GUEST: """'false'""",
    gucs.GUEST_ITEM_INITIATIVES: """''""",
    gucs.CLOSED_SURFACES: """''""",
    gucs.MEMBER_INITIATIVES: """COALESCE((
      SELECT string_agg(p.initiative_id::text, ',' ORDER BY p.initiative_id)
      FROM placed p
    ), '')""",
    gucs.MANAGER_INITIATIVES: """COALESCE((
      SELECT string_agg(p.initiative_id::text, ',' ORDER BY p.initiative_id)
      FROM placed p
      JOIN standing_level lv ON lv.moderates
    ), '')""",
    gucs.MEMBER_ROLE_IDS: """COALESCE((
      SELECT string_agg(DISTINCT mr.role_id::text, ',')
      FROM member_role mr
      JOIN placed p ON p.initiative_id = mr.initiative_id
      WHERE mr.role_id IS NOT NULL
    ), '')""",
    gucs.ROLE_GRANTS: """COALESCE((
      SELECT string_agg(gr.pair, ',' ORDER BY gr.pair) FROM granted gr
    ), '')""",
    gucs.ROLE_DENIES: """COALESCE((
      SELECT string_agg(d.pair, ',' ORDER BY d.pair) FROM denied d
    ), '')""",
    gucs.COMMUNITY_TOOLS: f"""COALESCE((
      SELECT string_agg(
        substr(cd.key, {len(INITIATIVE_TOOL_PREFIX) + 1})
          || CASE WHEN cd.enabled THEN '=on' ELSE '=off' END,
        ',' ORDER BY cd.key)
      FROM community_defaults cd
      WHERE cd.key LIKE 'initiative\\_tool.%'
    ), '')""",
    gucs.ENABLED_TOOLS: lambda tools: _enabled_tools(
        tools, "SELECT p.initiative_id FROM placed p"
    ),
    gucs.OPEN_TOOLS: _tool_kinds("opens"),
    gucs.WRITABLE_TOOLS: _tool_kinds("writes"),
    gucs.OVERRIDE_INITIATIVES: """COALESCE((
      SELECT string_agg(DISTINCT o.initiative_id::text, ',')
      FROM (
        SELECT mr.initiative_id
        FROM member_role mr
        JOIN placed p ON p.initiative_id = mr.initiative_id
        WHERE mr.overrides
        UNION
        SELECT p.initiative_id
        FROM placed p
        JOIN standing_level lv ON lv.moderates
      ) o
    ), '')""",
    gucs.INSTALL_READ: """COALESCE((
      SELECT string_agg(DISTINCT h.resource, ',') FROM held h
    ), '')""",
    gucs.INSTALL_WRITE: """COALESCE((
      SELECT string_agg(DISTINCT h.resource, ',') FROM held h WHERE h.writes
    ), '')""",
    gucs.GUILD_AUTH_OK: """   (SELECT EXISTS (SELECT 1 FROM install))::text""",
    gucs.CONTENT_HOLD: f"""COALESCE((
      SELECT ({_INSTALL_HOLD})::text
      FROM public.guilds g
      WHERE g.id = {gucs.GUILD_ID}
    ), 'false')""",
    # The install that mounts contacts at community scope, as
    # ``guild_plugins.find_mounting_plugin`` finds it for a person.
    gucs.COMMUNITY_CONTACTS_INSTALL: f"""COALESCE((
      SELECT h.id::text
      FROM guild_plugins h
      WHERE h.definition ->> 'plugin_kind' = 'tool_instance'
        AND h.definition ->> 'tool' = '{Tool.contact.value}'
        AND EXISTS (SELECT 1 FROM install)
      ORDER BY h.id
      LIMIT 1
    ), '')""",
    # The surfaces the member a member token acts for holds, as theirs are
    # read when they sign in themselves.
    gucs.MEMBER_SURFACES: _held_surfaces(f"""(
        SELECT gm.role, gm.joined_at
        FROM public.guild_memberships gm
        WHERE gm.guild_id = {gucs.GUILD_ID} AND gm.user_id = {gucs.USER_ID}
          AND EXISTS (SELECT 1 FROM install)
      )"""),
}


#: An installed plug-in's standing, in one statement. Runs as
#: ``guild_<id>_plugin`` after the install routing. The community, the install, the client the token
#: was issued to, the token's scopes, the narrowed initiative and, for a member
#: token, the member and the purpose are read back from that routing; the one
#: bind, ``:named_refs``, is the references the request names (below).
#:
#: ``install`` is the install when it may act at all: the community's status is
#: one its members use, the install is on, and the operator's registration for
#: its listing is live in this community (on, its publisher on, a container's
#: holding a key set, and not limited to the operations community unless this
#: is it) and the client the token names. That registration is a container's,
#: or a declarative plug-in's for an install pinned to a declarative version: a
#: declarative plug-in is issued no token, and Initiative routes as its install
#: itself, with the scopes the install holds. Every value below is computed from
#: it, so an install that may not act has an empty standing. ``live`` says
#: which.
#:
#: An install is a member of the initiatives it is placed in (narrowed to one
#: when the token names it), and its initiative role is exactly what its scopes
#: allow there: a tool's view key for a read scope on it, its create key for a
#: write scope, and every other key denied, so no member default answers for
#: it. It administers nothing, manages nothing, holds no initiative role a
#: share could name, and carries no grant — unless its token carries a
#: standing (``standing_level``), which only an installation token that asked
#: for one does, and only while the seat's grant still holds that scope:
#: ``initiatives:moderate`` on a token narrowed to an initiative makes it a
#: manager there with "Full access", as a moderator is; ``community:admin`` makes
#: it a guild admin, within the one initiative a narrowed token names. Either is still bounded by
#: its resource scopes, which every tool policy asks first. The community's
#: sign-in rules
#: govern people signing in; an install's admission is the seat's consent, so
#: that value is what ``live`` says.
#:
#: A **member token** names a member (``app.current_user_id``) and the purpose
#: they consented to (``app.token_purpose``). ``install`` then also asks that
#: the member still belongs to the community, their account is active, and
#: their consent for this install and purpose is granted and not revoked (and,
#: when it is bound to an initiative, that the token is narrowed to it). What it
#: reaches is the member's own within the install's: the initiatives the member
#: is in and the install is placed in; there, the keys the member's role
#: permits (a manager role, a stored yes, or a default no stored row turns off)
#: that the scopes also allow, and every other key denied; the member's roles
#: and "Full access" within those initiatives; and writes only when the
#: consent is ``read_write``. It is never an admin, the seat, a grantee or a
#: manager; the admin surfaces the member holds are carried apart, in
#: ``app.member_surfaces``, for the rows of the whole community it writes. The consent was given from a session that met the community's
#: sign-in rules, so that value too is what ``live`` says.
#:
#: Two more columns carry what the install calls things, both read only in its
#: own sector (``purpose = 'plugin'``, the routed community and the token's
#: plug-in): ``guild_ref``, its live reference for the community, and
#: ``named_refs``, the references in ``:named_refs`` that name somebody there,
#: as ``{ref: [entity_type, entity_id, member]}``, where ``member`` says
#: whether a person is a member of the community — the profiles an install
#: reads are its members' — which is who a mention the request writes may
#: name. The array chooses which rows are looked up; the sector is the
#: routing's.
def install_standing_sql(tools: ToolSet) -> str:
    """The install statement of a community with ``tools``."""
    return f"""
WITH {_COMMUNITY_DEFAULTS_CTE},
consent AS (
  SELECT c.initiative_id,
         c.granted_access = '{ConsentAccess.read_write.value}' AS writes
  FROM plugin_member_consents c
  WHERE {gucs.USER_ID} IS NOT NULL
    AND c.install_id = {gucs.INSTALL_ID}
    AND c.user_id = {gucs.USER_ID}
    AND c.purpose IS NOT DISTINCT FROM {gucs.TOKEN_PURPOSE}
    AND c.granted_access IS NOT NULL
    AND c.revoked_at IS NULL
    AND (c.initiative_id IS NULL OR c.initiative_id = {gucs.SCOPE_INITIATIVE_ID})
),
install AS (
  SELECT a.id, {ISSUABLE_SCOPES_SQL} AS granted_scopes,
         {_INSTALL_HOLD} AS read_only
  FROM guild_plugins a
  JOIN public.guilds g ON g.id = {gucs.GUILD_ID}
  WHERE a.id = {gucs.INSTALL_ID}
    AND a.enabled
    AND g.status IN ({_LIVE_STATUSES_SQL})
    AND EXISTS (
      SELECT 1
      FROM public.plugin_service_registrations r
      JOIN public.publishers p ON p.id = r.publisher_id
      WHERE r.listing_uid = a.listing_uid
        AND r.public_id = {gucs.TOKEN_CLIENT_ID}
        AND (r.kind = '{RegistrationKind.CONTAINER}'
          OR (r.kind = '{RegistrationKind.DECLARATIVE}'
            AND a.definition -> 'service' IS NULL))
        AND {registration_live_sql("r", "p", "g.id")}
    )
    AND ({gucs.USER_ID} IS NULL OR (
      EXISTS (SELECT 1 FROM consent)
      AND EXISTS (
        SELECT 1
        FROM public.guild_memberships m
        WHERE m.guild_id = {gucs.GUILD_ID} AND m.user_id = {gucs.USER_ID}
          AND {live_membership("m")}
      )
      AND EXISTS (
        SELECT 1
        FROM public.users u
        WHERE u.id = {gucs.USER_ID} AND u.status = '{UserStatus.active.value}'
      )
    ))
),
granted_scope AS (
  SELECT split_part(s.scope, ':', 1) AS resource,
         bool_or(split_part(s.scope, ':', 2) = 'write') AS writes
  FROM install i
  CROSS JOIN LATERAL unnest(i.granted_scopes) AS s(scope)
  WHERE split_part(s.scope, ':', 1) <> '{_PLUGIN_SCOPE_FAMILY}'
    AND s.scope NOT IN ({_STANDING_SCOPES_SQL})
  GROUP BY 1
),
token_scope AS (
  SELECT split_part(t.scope, ':', 1) AS resource,
         bool_or(split_part(t.scope, ':', 2) = 'write') AS writes
  FROM unnest({gucs.TOKEN_SCOPES}) AS t(scope)
  WHERE split_part(t.scope, ':', 1) <> '{_PLUGIN_SCOPE_FAMILY}'
    AND t.scope NOT IN ({_STANDING_SCOPES_SQL})
  GROUP BY 1
),
standing_level AS (
  SELECT
    bool_or(t.scope = '{_MODERATE_SCOPE}')
      AND {gucs.SCOPE_INITIATIVE_ID} IS NOT NULL AS moderates,
    bool_or(t.scope = '{_GUILD_ADMIN_SCOPE}') AS administers
  FROM install i
  CROSS JOIN LATERAL unnest({gucs.TOKEN_SCOPES}) AS t(scope)
  WHERE {gucs.USER_ID} IS NULL
    AND t.scope = ANY (i.granted_scopes)
),
held AS (
  SELECT g.resource,
         g.writes AND t.writes AND NOT i.read_only
           AND ({gucs.USER_ID} IS NULL OR EXISTS (SELECT 1 FROM consent c WHERE c.writes))
           AS writes
  FROM granted_scope g
  JOIN token_scope t ON t.resource = g.resource
  CROSS JOIN install i
),
member_role AS (
  SELECT im.initiative_id, im.role_id,
         COALESCE(r.is_manager, false) AS is_manager,
         COALESCE(r.override_share_restrictions, false) AS overrides,
         COALESCE(r.is_builtin AND r.name = '{BUILTIN_MEMBER_ROLE}', false)
           AS member_role,
         COALESCE(NOT r.is_builtin AND NOT r.is_manager, false) AS custom_role
  FROM initiative_members im
  LEFT JOIN initiative_roles r ON r.id = im.role_id
  WHERE {gucs.USER_ID} IS NOT NULL AND im.user_id = {gucs.USER_ID}
),
placed AS (
  SELECT DISTINCT p.initiative_id
  FROM plugin_placements p
  JOIN install i ON i.id = p.install_id
  WHERE ({gucs.SCOPE_INITIATIVE_ID} IS NULL OR p.initiative_id = {gucs.SCOPE_INITIATIVE_ID})
    AND ({gucs.USER_ID} IS NULL OR (
      p.initiative_id IN (SELECT mr.initiative_id FROM member_role mr)
      AND NOT EXISTS (
        SELECT 1 FROM consent c WHERE c.initiative_id <> p.initiative_id
      )
    ))
),
permitted AS (
  SELECT p.initiative_id, k.key
  FROM placed p
  JOIN member_role mr ON mr.initiative_id = p.initiative_id
  CROSS JOIN (VALUES {_permission_default_values(tools)}) AS k(key, is_default)
  LEFT JOIN community_defaults cd
    ON {_HELD_FOR_MEMBERS.replace("m.", "mr.")}
   AND cd.key = '{INITIATIVE_MEMBER_PREFIX}' || k.key
  WHERE mr.is_manager
     OR COALESCE(cd.enabled, EXISTS (
       SELECT 1 FROM initiative_rules rp
       WHERE rp.initiative_role_id = mr.role_id
         AND rp.install_id IS NULL
         AND rp.key = k.key
         AND rp.enabled
     ) OR (k.is_default AND NOT EXISTS (
       SELECT 1 FROM initiative_rules rp
       WHERE rp.initiative_role_id = mr.role_id
         AND rp.install_id IS NULL
         AND rp.key = k.key
         AND NOT rp.enabled
     )))
),
granted AS (
  SELECT DISTINCT p.initiative_id || ':' || k.key AS pair
  FROM placed p
  CROSS JOIN (VALUES {_tool_permission_values(tools)}) AS k(resource, key, for_write)
  JOIN held h ON h.resource = k.resource AND (h.writes OR NOT k.for_write)
  WHERE {gucs.USER_ID} IS NULL OR EXISTS (
    SELECT 1 FROM permitted pm
    WHERE pm.initiative_id = p.initiative_id AND pm.key = k.key
  )
),
denied AS (
  SELECT DISTINCT p.initiative_id || ':' || k.key AS pair
  FROM placed p
  CROSS JOIN (VALUES {_permission_key_values(tools)}) AS k(key)
  WHERE NOT EXISTS (
    SELECT 1 FROM granted gr WHERE gr.pair = p.initiative_id || ':' || k.key
  )
){_tool_states(tools)}
SELECT
  (SELECT EXISTS (SELECT 1 FROM install)) AS live,
  obj_description(to_regnamespace(current_schema()), 'pg_namespace') AS schema_stamp,
{_writes(_INSTALL_STANDING, tools)},
  (
    SELECT r.ref
    FROM public.identity_refs r
    WHERE {_IN_INSTALL_SECTOR}
      AND r.entity_type = '{IdentityEntity.guild.value}'
      AND r.entity_id = {gucs.GUILD_ID}
      AND EXISTS (SELECT 1 FROM install)
  ) AS guild_ref,
  COALESCE((
      SELECT jsonb_object_agg(
        r.ref,
        jsonb_build_array(
          r.entity_type, r.entity_id,
          r.entity_type = '{IdentityEntity.user.value}' AND EXISTS (
            SELECT 1 FROM public.guild_member_profiles p WHERE p.id = r.entity_id
          )
        )
      )
      FROM public.identity_refs r
      WHERE r.ref = ANY(CAST(:named_refs AS text[]))
        AND {_IN_INSTALL_SECTOR}
        AND EXISTS (SELECT 1 FROM install)
    ), '{{}}'::jsonb) AS named_refs
"""


#: :func:`install_standing_sql` of the built-in tools.
INSTALL_STANDING_SQL = install_standing_sql(BUILTIN_TOOLS)


def _standing_fields(context: Any, row: dict[str, Any]) -> dict[str, Any]:
    """The standing keys ``context`` carries, decoded from a standing
    statement's row."""
    names = {f.name for f in fields(context)}
    return {
        guc.bind: guc.decode(row.get(guc.bind))
        for guc in gucs.STANDING
        if guc.bind in names
    }


@dataclass(frozen=True)
class GuildContext:
    """A reader's standing in one community, for one request.

    Built only by the establishment seam (``app.api.deps``): the lookup decides
    the route, the standing statement computes the facts, and this is what it
    returned. Stored on the session beside the routing parameters — it *is*
    part of them — and replayed per transaction with them.

    The rows come from the lookup (which is what decided there was any access
    at all); every scalar below the row fields came back from the standing
    statement, so what Python believes and what the policies read are the same
    values.
    """

    guild: Guild
    user_id: int
    #: The community, as a number. Held rather than read off ``guild``: a
    #: cross-guild gather clears the session's identity map between
    #: communities, and which one a standing is for cannot depend on an
    #: object still being attached to a session.
    guild_id: int
    #: The membership row, when there is one. ``None`` for a grantee.
    membership: GuildMembership | None = None
    #: That row's role, as a value. Held rather than read off the row for the
    #: reason ``guild_id`` is: what somebody is in a community must not depend
    #: on an object still being attached to a session.
    guild_role: str | None = None
    #: The live content grant, when access is by one rather than by membership.
    grant: AccessGrant | None = None
    #: The live settings grant, independent of content access, and the rung it
    #: confers.
    settings_grant: AccessGrant | None = None
    settings_grant_level: str | None = None
    #: True when the community is in ``read_only`` status and access is by real
    #: membership: the session is routed into the SELECT-only ``guild_<id>_ro``
    #: role, so content writes are refused by Postgres. Never set on the grant
    #: branch — a grant carries its own read/write level.
    content_read_only: bool = False

    # --- What the standing statement returned --------------------------------
    #: The community the standing was computed for; ``None`` until it has been.
    standing_guild_id: int | None = None
    #: The membership row's role is ``admin`` or ``superadmin``. Computed from
    #: that row by the database; no grant sets it.
    guild_admin: bool = False
    #: ``public.guild_superadmin(guild, user)`` — the membership row's seat, or
    #: a live ``superadmin`` settings grant.
    guild_seat: bool = False
    #: The rung a live settings grant lends here, or ``None``.
    settings_rung: str | None = None
    #: A live content grant covers this request, at read / read_write.
    pam_read: bool = False
    pam_write: bool = False
    #: A live content grant at ``moderate`` covers it: held content reads.
    pam_moderate: bool = False
    #: The membership row is a guest's, and the request is routed as one.
    guest: bool = False
    #: A guest's initiatives of the items shared with them one at a time.
    guest_item_initiatives: tuple[int, ...] = ()
    #: The ``surface.*`` keys the deployment has closed for the community.
    closed_surfaces: tuple[str, ...] = ()
    member_initiatives: tuple[int, ...] = ()
    manager_initiatives: tuple[int, ...] = ()
    member_role_ids: tuple[int, ...] = ()
    #: ``"<initiative_id>:<permission_key>"`` where the role's row says yes.
    role_grants: tuple[str, ...] = ()
    #: The same, where it says no.
    role_denies: tuple[str, ...] = ()
    #: ``"<initiative_id>:<tool>"`` where the initiative's switch is on.
    enabled_tools: tuple[str, ...] = ()
    #: The tool plug-ins' kinds whose tool is there for the community, and
    #: those of them that may be written.
    open_tools: tuple[str, ...] = ()
    writable_tools: tuple[str, ...] = ()
    #: ``"<tool>=on"`` / ``"<tool>=off"`` where the community set a tool's
    #: switch for every initiative (:meth:`community_tool`).
    community_tools: tuple[str, ...] = ()
    #: The admin surfaces the reader holds (:meth:`holds_surface`).
    held_surfaces: tuple[str, ...] = ()
    #: The plug-ins' community permissions the reader holds, as
    #: ``"<install id>:<permission>"``, or ``*`` for every one
    #: (:meth:`holds_plugin_permission`).
    held_plugin_permissions: tuple[str, ...] = ()
    #: ``"<initiative id>:<install id>:<permission>"`` where a rule gives the
    #: reader's role one of a plug-in's permissions, and where one says no.
    plugin_grants: tuple[str, ...] = ()
    plugin_denies: tuple[str, ...] = ()
    #: Initiatives where the reader's role holds "Full access".
    override_initiatives: tuple[int, ...] = ()
    #: The community's sign-in policy is satisfied by this session.
    guild_auth_ok: bool = False
    #: The community's content is on hold for this reader (``read_only``,
    #: reached by membership). The routing already chose ``guild_<id>_ro``
    #: from the same fact; the gates read it here.
    content_hold: bool = False
    #: Where the community lets AI reach (:meth:`ai_chose`): ``every`` or
    #: ``chosen``, and ``None`` where it holds no AI rules.
    ai_reach: str | None = None
    #: The initiatives it chose, under ``chosen``.
    ai_open: tuple[int, ...] = ()
    #: The initiatives that closed themselves to AI.
    ai_closed: tuple[int, ...] = ()
    #: The community's tools, which its rules were rendered from.
    tools: ToolSet = BUILTIN_TOOLS
    #: What its schema's stamp names those tools by (its ``tools=`` item), read
    #: with the membership; None for a community with no tool plug-in.
    rendered_tools: str | None = None

    # --- AI ------------------------------------------------------------------

    def ai_chose(self, initiative_id: int | None) -> bool:
        """Whether the community lets AI reach the initiative, or with
        ``None`` its rows of no initiative, the initiative's own switch aside:
        half of what the gates ask of a request that serves AI
        (``app.db.authorization.Legs.ai_reaches``)."""
        if self.ai_reach != "chosen":
            return True
        return initiative_id is not None and initiative_id in self.ai_open

    @property
    def ai_refused(self) -> bool:
        """The community lets AI reach none of its initiatives."""
        return self.ai_reach == "chosen" and not self.ai_open

    @property
    def ai_reaches_all(self) -> bool:
        """AI reaches every initiative and the rows of none."""
        return self.ai_reach != "chosen" and not self.ai_closed

    # --- Identity ------------------------------------------------------------

    @property
    def role(self) -> CommunityRole:
        """The seat this request holds in the community.

        A grantee holds ``support`` — a first-class identity for granted access
        rather than a member masquerade. It clears no guard of its own: what of
        the community's configuration a grant reaches is its settings rung,
        read separately.
        """
        if self.guild_role is None:
            return CommunityRole.support
        return CommunityRole(self.guild_role)

    @property
    def is_admin(self) -> bool:
        """Whether this request carries a community admin's authority.

        The membership row's own fact, as the database computed it. A grant
        never answers yes here: what a grant reaches is its own two axes.
        """
        return self.guild_admin

    def holds_surface(self, surface: AdminSurface) -> bool:
        """Whether the reader holds ``surface``, as the database computed it:
        what an admin route asks, where :attr:`is_admin` is the reach into
        the community's content. A grant holds none."""
        return surface.value in self.held_surfaces

    def holds_plugin_permission(
        self,
        install_id: int,
        permission: str,
        *,
        initiative_id: int | None,
        members: bool = False,
    ) -> bool:
        """Whether the reader holds one of an installed plug-in's permissions,
        as the database computed it, as the community's own are held.

        At the community level (``initiative_id`` ``None``), as an admin
        surface: the admin rung holds every one, and a custom role on it the
        ones it keeps. Inside an initiative, as a tool's key: the community's
        admins and the initiative's managers hold every one, and any other role
        of the initiative by its rule, or where it has none by ``members``, the
        default the plug-in declared. A grant holds none. Where the plug-in is
        placed is the caller's to ask."""
        if initiative_id is None:
            return bool(
                {"*", f"{install_id}:{permission}"}.intersection(
                    self.held_plugin_permissions
                )
            )
        if self.is_admin or initiative_id in self.manager_initiatives:
            return True
        if initiative_id not in self.member_initiatives:
            return False
        pair = f"{initiative_id}:{install_id}:{permission}"
        if pair in self.plugin_grants:
            return True
        return members and pair not in self.plugin_denies

    @property
    def holds_every_surface(self) -> bool:
        """Whether the reader holds everything the admin rung holds, every
        surface and every plug-in permission: an admin with no custom role.
        What making or unmaking an admin asks, since either widens somebody
        to all of it."""
        return "*" in self.held_plugin_permissions and all(
            self.holds_surface(surface) for surface in AdminSurface
        )

    @property
    def manages_admins(self) -> bool:
        """Whether this request may make or unmake an admin: holding
        everything, as the admin rung does, or on a settings grant — the
        answer the membership policy gives too."""
        return self.holds_every_surface or self.settings_rung is not None

    @property
    def rung(self) -> CommunityRole:
        """The rung this request administers the community at.

        The membership row's, or the one a live settings grant lends for its
        window. Where :attr:`role` names who somebody *is* here — and answers
        ``support`` for granted access — this names what they may run, which
        is what a decision about the roster or the seat asks.
        """
        if self.membership is None and self.settings_rung is not None:
            return CommunityRole(self.settings_rung)
        return self.role

    def reaches(self, rung: CommunityRole, *, settings: bool = False) -> bool:
        """Whether this request carries what ``rung`` carries, by the standing.

        The community's ladder asked of a request rather than of a row: the
        seat is what ``guild_superadmin()`` computed, the admin rung is the
        membership row's fact, and the member rung is a membership row.
        ``support`` is below every rung — granted access is its own identity —
        so every request reaches it.

        ``settings`` asks on the community's configuration surface, where a
        settings grant also answers at the rung it lends. Everywhere else the
        rungs above member are the membership row's alone.
        """
        if rung is CommunityRole.superadmin:
            return self.guild_seat and (settings or self.guild_admin)
        if rung is CommunityRole.admin:
            return self.guild_admin or (settings and self.settings_rung is not None)
        if rung is CommunityRole.member:
            return self.guild_role is not None and CommunityRole(
                self.guild_role
            ).reaches(CommunityRole.member)
        return True

    @property
    def reaches_seat(self) -> bool:
        """Whether the community's top seat is within this request's reach.

        Read from what the lookup found — the membership row's role, or the
        rung of a live settings grant — because the routing has to be chosen
        before the standing statement runs. :attr:`seat` is the same question
        answered by ``public.guild_superadmin()`` from the same rows, and is
        what a guard checks once the standing is in.
        """
        return (
            self.guild_role == CommunityRole.superadmin.value
            or self.settings_grant_level == CommunityRole.superadmin.value
        )

    @property
    def routes_as_guest(self) -> bool:
        """Whether the membership row the lookup found is a guest's, which
        routes the request into the community's guest role. :attr:`guest` is
        the same question answered by the standing statement under that role.
        """
        return self.guild_role == CommunityRole.guest.value

    @property
    def is_pam(self) -> bool:
        return self.grant is not None or self.settings_grant is not None

    @property
    def is_settings_only(self) -> bool:
        return self.grant is None and self.settings_grant is not None

    @property
    def grant_writes(self) -> bool:
        """Whether what reaches the community here may change something: a
        membership row, or a grant beside a live ``read_write`` content grant.
        """
        return not self.is_pam or self.pam_write

    @property
    def writes_settings(self) -> bool:
        """Whether this request may change the community configuration it
        reaches: the rung that reaches it, and a membership row or a
        ``read_write`` content grant beside that rung."""
        return self.reaches(CommunityRole.admin, settings=True) and self.grant_writes

    # --- The two grant axes --------------------------------------------------

    @property
    def settings_level(self) -> str | None:
        """The rung a settings grant confers, read off the grant itself."""
        return self.settings_grant_level

    @property
    def grant_content(self) -> str | None:
        """The content grant's level as the database found it: ``read``,
        ``read_write``, ``moderate``, or ``None`` when no live grant covers
        this request."""
        if self.pam_write:
            return "read_write"
        if self.pam_moderate:
            return "moderate"
        return "read" if self.pam_read else None

    def grant_satisfies(
        self, *, access: str = "read", require_owner: bool = False
    ) -> bool:
        """Whether a live content grant covers this request at ``access``.

        A grant never confers ownership — owner-only operations stay on real
        permissions. A read grant satisfies reads; a read_write grant satisfies
        reads and writes.
        """
        if require_owner:
            return False
        if access == "write":
            return self.pam_write
        return self.pam_read or self.pam_write

    def overrides_sharing(self, initiative_id: int | None) -> bool:
        """Whether this request holds "Full access" in ``initiative_id`` — the
        initiative-scoped sibling of the admin leg."""
        if initiative_id is None:
            return False
        return initiative_id in self.override_initiatives

    # --- The standing --------------------------------------------------------

    def with_standing(self, row: dict[str, Any]) -> GuildContext:
        """This context completed with what the standing statement returned."""
        return replace(self, **_standing_fields(self, row))


@dataclass(frozen=True)
class InstallContext:
    """An installed plug-in's standing in its community, for one request.

    Built only by the establishment seam (``app.api.deps``) from a verified
    install: the routing names the community, the install, the client and the
    token's scopes, and the install standing statement computes the rest from
    rows. Stored on the session as part of the routing parameters, and
    replayed per transaction with them, like :class:`GuildContext`.
    """

    guild_id: int
    install_id: int
    #: The registration's ``public_id`` the token was issued to.
    client_id: str
    #: The scopes the token carries. What the install may use is these and
    #: the seat's grant together, which the standing computes.
    token_scopes: frozenset[str]
    #: The one initiative the token is narrowed to, when it is.
    scope_initiative_id: int | None = None
    #: The member a member token acts for, and the purpose they consented to
    #: (``None`` for app-wide consent). ``None`` for the install itself. A write
    #: that names its author, such as the owner grant on something created,
    #: names this member.
    member_user_id: int | None = None
    purpose: str | None = None

    # --- What the install standing statement returned -------------------------
    #: The community the standing was computed for; ``None`` until it has been.
    standing_guild_id: int | None = None
    #: The community is in use, the install is on, and its registration is
    #: live and the client the token names.
    live: bool = False
    #: The community's content is on hold (``read_only`` status).
    content_hold: bool = False
    #: The initiatives the install is placed in, narrowed to one when asked.
    member_initiatives: tuple[int, ...] = ()
    #: ``"<initiative_id>:<permission_key>"`` its scopes allow there.
    role_grants: tuple[str, ...] = ()
    #: Every other key, in the same initiatives.
    role_denies: tuple[str, ...] = ()
    #: ``"<initiative_id>:<tool>"`` where the initiative's switch is on.
    enabled_tools: tuple[str, ...] = ()
    #: The tool plug-ins' kinds whose tool is there for the community, and
    #: those of them that may be written.
    open_tools: tuple[str, ...] = ()
    writable_tools: tuple[str, ...] = ()
    #: ``"<tool>=on"`` / ``"<tool>=off"`` where the community set a tool's
    #: switch for every initiative (:meth:`community_tool`).
    community_tools: tuple[str, ...] = ()
    #: For a member token, the member's initiative roles, and the initiatives
    #: where their role holds "Full access", within ``member_initiatives``.
    #: For the install itself, no roles, and "Full access" exactly where its
    #: token holds the moderator standing.
    member_role_ids: tuple[int, ...] = ()
    override_initiatives: tuple[int, ...] = ()
    #: The initiative its token holds the moderator standing in, as a manager
    #: of it. Empty otherwise, and always for a member token.
    manager_initiatives: tuple[int, ...] = ()
    #: Its token holds the guild admin standing. Never for a member token.
    guild_admin: bool = False
    #: Every admin surface with that standing, none without it.
    held_surfaces: tuple[str, ...] = ()
    #: The resources its scopes let it read, and write.
    install_read: tuple[str, ...] = ()
    install_write: tuple[str, ...] = ()
    #: The install of the community contacts plug-in, which a community
    #: contact this install creates goes into; ``None`` when there is none.
    community_contacts_install: int | None = None
    #: For a member token, the admin surfaces the member holds, which the rows
    #: of the whole community it writes ask of it; none for the install
    #: itself.
    member_surfaces: tuple[str, ...] = ()
    #: What this install calls its community, when it has been named to it.
    guild_ref: str | None = None
    #: The references this request named that resolve in the install's own
    #: sector, as ``(ref, entity_type, entity_id)``. For this request only:
    #: the replay writes the standing, and names nobody.
    named_refs: tuple[tuple[str, str, int], ...] = ()
    #: The members of the community among the people those references name.
    named_members: frozenset[int] = frozenset()
    #: The community's tools, which its rules and this standing were rendered
    #: from, as its schema's stamp names them.
    tools: ToolSet = BUILTIN_TOOLS

    @property
    def guild_auth_ok(self) -> bool:
        """What the standing wrote for the community's sign-in gate: an install
        that may act answers it."""
        return self.live

    def overrides_sharing(self, initiative_id: int | None) -> bool:
        """Whether the request holds "Full access" in ``initiative_id``: the
        member a member token acts for, by their role, or the install itself,
        by the moderator standing."""
        return initiative_id is not None and initiative_id in self.override_initiatives

    # --- A person's standing, as an install answers it -----------------------
    # A route that serves both actors reads these off whichever context it was
    # handed. Each is what the install standing statement wrote for the key a
    # person's standing sets: an install is never a grantee, it is an admin or
    # a manager only by a standing its token holds, and it is nobody. A member
    # token names its member in ``member_user_id``; what that member's writes
    # own is written by the tool table's trigger, as for the install.

    @property
    def user_id(self) -> None:
        """An install is not a person, even when it acts for one."""
        return None

    @property
    def is_admin(self) -> bool:
        return self.guild_admin

    def holds_surface(self, surface: AdminSurface) -> bool:
        return surface.value in self.held_surfaces

    def member_holds_surface(self, surface: AdminSurface) -> bool:
        """Whether a member token's member holds ``surface``, as a row of the
        community's that ``surface`` administers asks of a plug-in writing it
        for them. The install acting as itself answers by its scopes alone."""
        return self.member_user_id is None or surface.value in self.member_surfaces

    @property
    def content_read_only(self) -> bool:
        """The community is in ``read_only`` status. The standing leaves the
        install no write scope there; this reports the same hold."""
        return self.content_hold

    @property
    def is_pam(self) -> bool:
        return False

    @property
    def guest(self) -> bool:
        return False

    @property
    def guest_item_initiatives(self) -> tuple[int, ...]:
        return ()

    @property
    def pam_read(self) -> bool:
        return False

    @property
    def pam_write(self) -> bool:
        return False

    @property
    def grant_content(self) -> str | None:
        return None

    def grant_satisfies(
        self, *, access: str = "read", require_owner: bool = False
    ) -> bool:
        return False

    def holds(self, scope: str) -> bool:
        """Whether the standing lets this install use ``scope``: its resource
        among what the token and the seat's grant hold together (write implies
        read), writing only where the standing writes."""
        resource, _, access = scope.partition(":")
        return resource in (
            self.install_write if access == "write" else self.install_read
        )

    def with_standing(self, row: dict[str, Any]) -> InstallContext:
        """This context completed with what the install standing statement
        returned."""
        return replace(
            self,
            **_standing_fields(self, row),
            live=bool(row.get("live")),
            guild_ref=row.get("guild_ref") or None,
            named_refs=_named_refs(row.get("named_refs")),
            named_members=_named_members(row.get("named_refs")),
        )


#: Who a request that names a plug-in scope is serving: a person's standing in
#: the community, or an installed plug-in's.
ActorContext = GuildContext | InstallContext


def by_a_person(context: ActorContext) -> bool:
    """Whether a person makes this request: through the app or the API, or
    through a plug-in acting for them. A plug-in acting as itself is not one,
    nor is anything that writes with no request (an import, an automation, a
    repeating task's next one)."""
    return not isinstance(context, InstallContext) or context.member_user_id is not None


def _named(value: Any) -> dict[str, list[Any]]:
    """The statement's ``named_refs`` column. The driver hands a ``jsonb``
    column read through ``text()`` back as its text."""
    if not value:
        return {}
    return json.loads(value) if isinstance(value, (str, bytes)) else value


def _named_refs(value: Any) -> tuple[tuple[str, str, int], ...]:
    """The statement's ``named_refs`` column as sorted triples."""
    return tuple(
        sorted(
            (str(ref), str(entity_type), int(entity_id))
            for ref, (entity_type, entity_id, *_) in _named(value).items()
        )
    )


def _named_members(value: Any) -> frozenset[int]:
    """The members of the community the ``named_refs`` column names."""
    return frozenset(
        int(entity_id) for _, entity_id, member in _named(value).values() if member
    )


def standing_values(
    context: GuildContext | InstallContext | None,
) -> dict[gucs.Guc, Any]:
    """The standing ``context`` carries, as the routing statement writes it.

    Nothing for no context, or one whose standing has not been computed — a
    system route, an unattributed context, the window between the routing and
    the standing — so the routing writes every standing key empty. A key the
    context does not carry is written empty too.
    """
    if context is None or context.standing_guild_id is None:
        return {}
    return {guc: getattr(context, guc.bind, None) for guc in gucs.STANDING}


@functools.lru_cache(KEPT_TOOL_SETS)
def _community_standing_sql(tools: ToolSet) -> str:
    return standing_sql(tools)


async def compute_guild_standing(
    session: AsyncSession, tools: ToolSet = BUILTIN_TOOLS
) -> dict[str, Any]:
    """Run :data:`STANDING_SQL`, or the community's own where it has tool
    plug-ins, and return the row it wrote.

    The routed session has just had every standing key cleared, so what this
    writes is the whole of it. It binds nothing: the user and the community are
    read back from the context the routing statement wrote.
    """
    from sqlalchemy import text

    statement = STANDING_SQL if not tools.installed else _community_standing_sql(tools)
    row = (await session.exec(text(statement))).one()
    return dict(row._mapping)


def named_ref_candidates(values: Sequence[str]) -> list[str]:
    """The strings among ``values`` shaped like a reference an install holds,
    once each: the ``plugin`` purpose's prefix for a person or a community,
    and no longer than a reference can be. What the install standing statement
    is asked to look up."""
    prefixes = tuple(
        f"{ref_prefix(entity, IdentityPurpose.plugin)}_" for entity in IdentityEntity
    )
    return sorted(
        {
            value
            for value in values
            if len(value) <= REF_MAX_LENGTH and value.startswith(prefixes)
        }
    )


@functools.lru_cache(KEPT_TOOL_SETS)
def _community_install_standing_sql(tools: ToolSet) -> str:
    return install_standing_sql(tools)


async def compute_install_standing(
    session: AsyncSession,
    named_refs: Sequence[str] = (),
    tools: ToolSet = BUILTIN_TOOLS,
) -> dict[str, Any]:
    """Run :data:`INSTALL_STANDING_SQL`, or the community's own where it has
    tool plug-ins, and return the row it wrote, with its schema's stamp
    (``schema_stamp``), which names the tools its rules were rendered from.

    The install and its community are read back from the routing, as
    :func:`compute_guild_standing` reads the person back. ``named_refs`` is
    the one bind: the references the request names, resolved in the same
    statement, in the install's own sector.
    """
    from sqlalchemy import text

    statement = (
        INSTALL_STANDING_SQL
        if not tools.installed
        else _community_install_standing_sql(tools)
    )
    row = (
        await session.exec(
            text(statement).bindparams(named_refs=named_ref_candidates(named_refs))
        )
    ).one()
    return dict(row._mapping)
