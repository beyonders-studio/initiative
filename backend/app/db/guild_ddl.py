"""Render the per-guild DDL from its two live sources — no committed artifacts.

A guild schema has two layers, each with a single source of truth:

* **Structure** (tables, indexes, constraints, guild_id triggers) — the
  Alembic-maintained ``guild_template`` schema. :func:`render_guild_schema_ddl`
  reflects it live (columns/PK/UNIQUE via SQLAlchemy; CHECK/FK/index/trigger
  text via ``pg_get_*def`` — PG's authoritative text, preserving opclasses and
  partial-index predicates reflection loses) and emits idempotent,
  schema-relative DDL (run with ``search_path = <guild_schema>, public``).
  Cross-schema FKs (to public.users/guilds/…) are omitted — those refs stay
  soft; the schema is the tenant boundary.
* **Initiative RLS policies** — the ``INITIATIVE_PATHS`` registry.
  :func:`render_guild_rls_ddl` stamps the uniform policy boilerplate around
  each table's path.

``schema_provisioning.get_provisioning_bundle()`` renders both once per
process and derives the skip-stamp from them, so NEW guilds always match the
live template + registry by construction, and any change to either triggers
the one-time re-provisioning sweep. Guild-schema CHANGES are ordinary Alembic
migrations (``scripts/gen_guild_migration.py``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection

from sqlalchemy import MetaData, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.schema import CheckConstraint, CreateTable

from app.core.plugin_scopes import PluginScopeResource
from app.core.rules import SURFACE_CUSTOM_ROLES, SetBy
from app.core.search import SearchEntityType
from app.core.tool_set import BUILTIN_TOOLS, ToolSet
from app.core.tools import (
    INSTALL_PROPERTY_KIND,
    Tool,
)
from app.db import gucs
from app.db.authorization import (
    IN_POLICY,
    POLICY_SEAT,
    POLICY_SEAT_WRITES,
    POLICY_SETTINGS_ADMIN,
    STANDING,
    administration,
    join_handler,
    managed_write,
    plugin_refused,
    plugin_scope,
    render_guild_authorization_functions,
    seat_write,
    sql_values,
)
from app.db.frozen import (
    LIFECYCLE_COLUMNS,
    SELF_STAMPED_TABLES,
    freeze_leg,
    frozen_guard_trigger,
    frozen_tables,
    frozen_write_triggers,
    own_frozen,
    render_frozen_ancestor_fn,
    render_frozen_guard_fn,
    render_frozen_parent_guard_fn,
    render_resource_frozen_fn,
    render_resource_frozen_for_grant_fn,
)
from app.db.guild_migrations import split_sql_statements
from app.db.initiative_rls import (
    ANSWERED,
    ENTITY_INITIATIVE_FN,
    INITIATIVE_SCOPED_TABLES,
    InitiativePath,
    NamedPerson,
    comment_parents,
    dac_asks_at_write,
    entity_tables,
    governing_walk,
    initiative_of,
    named_people,
    paths_for,
    plugin_entry_written,
    render_content_item_fn,
    render_entity_access_fn,
    render_entity_initiative_fn,
    render_form_answer_open_fn,
    render_item_inside_fn,
    render_plugin_field_shown_on_fn,
    render_revision_readable_fn,
    render_tag_reaches_fn,
    render_value_facet_fn,
)
from app.db.names import object_name
from app.db.plugin_rls import (
    PLUGIN_FLOOR,
    PLUGIN_REFUSED_TABLES,
    SEARCH_ENTRY_READ_SCOPE,
    PluginTableKind,
    plugin_table_access,
)
from app.db.presence import present_in, render_present_fns
from app.db.soft_delete_filter import SOFT_DELETE_TABLES
from app.db.tenancy import (
    GUILD_SCOPED_TABLES,
    LEDGER_TABLES,
    MANAGED_TABLES,
    MEMBER_CREDENTIAL_TABLES,
    MEMBER_SECRET_TABLES,
    OPERATIONS_TABLES,
    OWN_ROW_TABLES,
    PRIVATE_ROW_SHARED_READ,
    PRIVATE_ROW_TABLES,
    SEAT_READ_TABLES,
    SEAT_SURFACES,
    SEAT_TABLES,
)
from app.models.platform.guild import AdminSurface, CommunityRole
from app.models.tenant._mixins import ActorKind
from app.models.tenant.batched_notice import BatchedNoticeKind
from app.models.tenant.initiative import InitiativeJoinPolicy
from app.models.tenant.resource_grant import ResourceAccessLevel

# Hard delete = purge, and only a guild admin may purge (the interactive endpoint
# 403s otherwise; the background auto-purge worker runs as app_admin/BYPASSRLS, so
# RLS — including this RESTRICTIVE policy — does not apply to it). We back that with
# a DB-layer RESTRICTIVE FOR DELETE guard so a stray non-admin DELETE is refused by
# Postgres, not just by app code. The source of truth for "which tables are
# soft-deletable" is SOFT_DELETE_TABLES (derived from the SoftDeleteMixin
# subclasses). The guard goes on EVERY soft-delete table, split by how RLS is
# already set up on the table:
#   - initiative-scoped soft-delete tables already ENABLE RLS (for the membership
#     gate), so the RESTRICTIVE policy is appended to their existing block.
#   - the guild-level soft-delete tables (initiatives, tags) are RLS-free; they get
#     a dedicated guard block that ENABLEs RLS solely to host the purge guard (see
#     _guild_level_guard_block — the access policy there is a deliberate allow-all,
#     NOT a membership gate; initiative is the gate, guilds gate at the schema).
_PURGE_GUARD_TABLES: frozenset[str] = (
    frozenset(SOFT_DELETE_TABLES) & INITIATIVE_SCOPED_TABLES
)
_GUILD_LEVEL_PURGE_TABLES: frozenset[str] = (
    frozenset(SOFT_DELETE_TABLES) - INITIATIVE_SCOPED_TABLES
)

#: The reader holds the community's trash: restores anybody's deletions and
#: purges.
_HOLDS_TRASH = IN_POLICY.holds(AdminSurface.trash)

# Admit only the holder of the community's trash, or trusted system
# maintenance: the surface the standing statement computed from the membership
# row, and the connection's own login for a sweep.
_PURGE_GUARD_PREDICATE = f"({IN_POLICY.system} OR {_HOLDS_TRASH})"

# Who may READ a row that is in the trash. Deleting something takes it out of
# sight, so the ordinary answer is nobody: the trash is a place to recover from,
# not a second copy of the guild's content that outlives the decision to remove
# it. Three legs open it — the guild admin, whose reach into all of the
# community's content takes in its trash; a live content grant, which reads the
# whole community, trash included; and whoever deleted the row, who gets their
# own deletions back from /me/trash. Asked as one call (``trash_open``), and
# only of a row that is in the trash.
# RESTRICTIVE, so it AND-combines with the membership gate rather than widening
# it: a trashed row is still only visible to someone who could see it alive.
_TRASH_READ_PREDICATE = (
    "deleted_at IS NULL OR trash_open(deleted_by_kind, deleted_by,"
    f" {gucs.USER_ID}, {STANDING})"
)

#: Who put a row in the trash, as ``created_by`` names who made it: the
#: request's member, else its plug-in, else Initiative. A caller that names the
#: deleter names its kind too. Cleared as the row comes back.
_STAMP_DELETED_BY_FN = f"""
CREATE OR REPLACE FUNCTION public.fn_stamp_deleted_by() RETURNS trigger
    LANGUAGE plpgsql AS $stamp_deleted_by$
BEGIN
    IF NEW.deleted_at IS NULL THEN
        NEW.deleted_by := NULL;
        NEW.deleted_by_kind := NULL;
    ELSIF (TG_OP = 'INSERT' OR OLD.deleted_at IS NULL)
          AND NEW.deleted_by_kind IS NULL THEN
        IF NEW.deleted_by IS NOT NULL THEN
            RAISE EXCEPTION 'deleted_by names no kind' USING ERRCODE = '23514';
        END IF;
        NEW.deleted_by := {gucs.USER_ID.once};
        IF NEW.deleted_by IS NOT NULL THEN
            NEW.deleted_by_kind := 'member';
        ELSE
            NEW.deleted_by := {gucs.INSTALL_ID.sql};
            NEW.deleted_by_kind :=
                CASE WHEN NEW.deleted_by IS NULL THEN 'system' ELSE 'plugin' END;
        END IF;
    END IF;
    RETURN NEW;
END;
$stamp_deleted_by$;
"""


def _trash_read_policy(table: str) -> list[str]:
    """Hide a trashed row from everyone but the admin and whoever deleted it,
    and stamp who that was as it goes in."""
    return [
        f"DROP POLICY IF EXISTS trashed_read ON {table};",
        f"CREATE POLICY trashed_read ON {table} AS RESTRICTIVE FOR SELECT",
        f"  USING ({_TRASH_READ_PREDICATE});",
        (
            f"CREATE OR REPLACE TRIGGER {object_name('tr', table, 'stamp_deleted_by')}"
            f" BEFORE INSERT OR UPDATE OF deleted_at ON {table} FOR EACH ROW"
            " EXECUTE FUNCTION public.fn_stamp_deleted_by();"
        ),
    ]


def tool_table_rules(
    table: str, columns: Collection[str], kind: str | None
) -> tuple[dict[str, str], list[str]]:
    """What a tool's table carries beside its columns, read off the columns it
    has: who made a row and who put it in the trash, each held to its kind,
    the author stamped as the row goes in, and, on a tool's own table
    (``kind``), the owner grant a plug-in's new row takes. As ``(CHECKs by
    name, trigger statements)``, schema-relative. A built-in tool's tables
    have them from their migrations and a tool plug-in's from here;
    ``tool_table_rules_test`` holds the two to each other."""
    actors = ", ".join(f"'{actor.value}'" for actor in ActorKind)
    system = ActorKind.system.value
    checks: dict[str, str] = {}
    triggers: list[str] = []
    if "created_by_kind" in columns:
        checks[object_name("ck", table, "created_by")] = (
            f"(created_by_kind = '{system}') = (created_by IS NULL)"
        )
        checks[object_name("ck", table, "created_by_kind")] = (
            f"created_by_kind IN ({actors})"
        )
        triggers.append(
            f"CREATE OR REPLACE TRIGGER {object_name('tr', table, 'set_created_by')}"
            f" BEFORE INSERT ON {table} FOR EACH ROW"
            " EXECUTE FUNCTION public.fn_set_author()"
        )
    if "deleted_by_kind" in columns:
        checks[object_name("ck", table, "deleted_by")] = (
            "CASE WHEN deleted_at IS NULL"
            " THEN deleted_by IS NULL AND deleted_by_kind IS NULL"
            " ELSE deleted_by_kind IS NOT NULL"
            f" AND (deleted_by_kind = '{system}') = (deleted_by IS NULL) END"
        )
        checks[object_name("ck", table, "deleted_by_kind")] = (
            f"deleted_by_kind IN ({actors})"
        )
    if kind is not None:
        triggers.append(
            f"CREATE OR REPLACE TRIGGER {object_name('tr', table, 'install_owns')}"
            f" AFTER INSERT ON {table} FOR EACH ROW"
            f" EXECUTE FUNCTION public.fn_install_owns_what_it_creates('{kind}')"
        )
    return checks, triggers


# Reader-written SQL reports on live content only.
#
# The trash is a place to recover from, and recovering from it is what the
# trash screen is for. A dashboard is a different question: what it counts
# should be the same for everybody reading it, and a deleted row is not part of
# that for anyone. RESTRICTIVE and keyed on the query flag, so it applies to the
# statements a reader writes and to nothing else.
_QUERY_TRASH_PREDICATE = "{column} IS NULL OR " + f"{gucs.QUERY.once} IS NOT TRUE"

#: Tables whose rows are tombstoned rather than trashed, by the column that says
#: so. A removed link is kept as a record that somebody took it back, and is no
#: more a link to a reader's statement than a trashed row is a row.
_QUERY_TOMBSTONES: dict[str, str] = {"relationships": "removed_at"}


#: The floor every ``guild_<id>_q`` inherits. It holds nothing; it is there so
#: a policy for the query surface alone can name its roles, which Postgres
#: then plans for no other. Only the query role carries the query flag
#: (``request_context._check_query``).
QUERY_FLOOR = "query_base"


def _query_trash_policy(table: str, column: str = "deleted_at") -> list[str]:
    """Keep a trashed row out of what a reader's own statement returns."""
    return [
        f"DROP POLICY IF EXISTS query_excludes_trash ON {table};",
        f"CREATE POLICY query_excludes_trash ON {table} AS RESTRICTIVE FOR SELECT",
        f"  TO {QUERY_FLOOR} USING ({_QUERY_TRASH_PREDICATE.format(column=column)});",
    ]


_HEADER = """\
-- RENDERED AT RUNTIME from app/db/initiative_rls.py (INITIATIVE_PATHS).
-- Initiative-member-level RLS for the per-guild CONTENT tables. Schema-relative
-- (run with search_path = <guild_schema>, public). Idempotent.
--
-- The access RULE lives in ONE place, initiative_access (initiative member
-- OR guild admin OR PAM, read from the request GUCs); each policy below is just the
-- join that resolves a table's initiative id and defers to it. The per-table paths
-- are the single source of truth in app/db/initiative_rls.py (INITIATIVE_PATHS).
--
-- SCOPE: only INITIATIVE-scoped CONTENT tables are here, exactly
-- app.db.initiative_rls.INITIATIVE_SCOPED_TABLES. The STRUCTURAL initiative tables
-- (initiatives, initiative_members, initiative_roles, initiative_rules)
-- are read within the schema boundary (co-members read their roster, and the
-- standing statement reads the membership table before any standing exists) and
-- written by their managers — the managed_* policies further down, from
-- app.db.tenancy.MANAGED_TABLES. Guild-level / own-row tables
-- (app.db.tenancy.GUILD_LEVEL_TABLES) are guild-scoped by the schema boundary.
-- The app layer still does finer filtering (e.g. the initiatives list shows
-- member-only for non-admins).
--
-- To add a new initiative-scoped table: add a path to INITIATIVE_PATHS in
-- app/db/initiative_rls.py — provisioning and the boot back-fill apply the
-- rendered policies automatically (the provisioning stamp includes this
-- rendering, so a registry change triggers the one-time sweep).
--
-- A few tables deviate: the change log (event_outbox) is written by the capture
-- trigger and by nothing else, so its insert policy admits the trigger rather
-- than re-deciding the writer's access, and engagement levels are written by the
-- system engine alone — see _WRITTEN_BY.
--
-- Soft-delete tables additionally carry a RESTRICTIVE FOR DELETE policy
-- (soft_delete_admin_purge): hard delete = purge, and only a community's
-- administrator may. It is RESTRICTIVE, so it AND-combines with the PERMISSIVE
-- delete policy above — a write-member clears the latter but not this one. The
-- purge sweep is admitted by the connection's own login. Source of truth for the table set is
-- app.db.soft_delete_filter.SOFT_DELETE_TABLES (the SoftDeleteMixin subclasses).
-- The guild-level soft-delete tables (initiatives, tags) are RLS-free, so they get
-- the guard via the dedicated section at the bottom of this file.
--
-- Write commands additionally carry the LIFECYCLE freeze (app.db.frozen):
-- archived and trashed content is read-only, and so is everything under it.
-- INSERT carries a RESTRICTIVE policy deferring to one function,
-- resource_frozen(kind, id, trashed_ok), which walks the same join chains
-- the sharing legs are rendered from. UPDATE and DELETE are triggers, at the
-- bottom of this file — telling an edit from an unarchive needs the old row and
-- the new row together, which a policy never has. SELECT carries neither.
"""

# Header for the guild-level guard section (initiatives, tags).
_GUILD_LEVEL_SECTION = """\
-- ===========================================================================
-- Guild-level soft-delete tables: admin-only purge guard ONLY.
--
-- These tables are NOT initiative-membership-gated: initiative is the gate (its
-- content tables point AT it via initiative_access), and the initiative anchor
-- tables can't gate themselves; guilds gate at the SCHEMA level (SET ROLE), which
-- already isolates these rows. RLS is enabled here SOLELY to host the RESTRICTIVE
-- admin-only-purge guard, so the access policy (guild_level_open) is a deliberate
-- allow-all — it adds no row gate, it just lets the RESTRICTIVE delete policy bind.
-- ==========================================================================="""

# Header for the own-row section (data_jobs, …).
_OWN_ROW_SECTION = """\
-- ===========================================================================
-- Own-row guild-level tables (app.db.tenancy.OWN_ROW_TABLES): rows belong to
-- ONE user. Unlike guild_level_open, this IS a row gate — a member must not
-- see another member's rows (a data_jobs row leaks the selector and gates
-- the file download). Owner OR the community's administrator OR trusted
-- system maintenance; the last two legs match initiative_access and the purge
-- guard exactly. A settings rung reads them, and writes them only beside a
-- read_write grant. A read-only PAM grantee is routed to guild_<id>_ro with
-- none of them set: no rows, by design.
-- ==========================================================================="""

# Own-row predicate: the owner column is compared against the request GUC.
# NULLIF-guard the cast — an unset context leaves the value empty, and a bare
# ''::int raises and faults the whole query for every PERMISSIVE policy on the
# table (same rule as the public shared-table policies; see app/db/gucs.py).
_MANAGED_SECTION = """\
-- ===========================================================================
-- The structural initiative tables (app.db.tenancy.MANAGED_TABLES): read within
-- the schema, written by the initiative's managers. Reading stays open — a
-- roster is read by its co-members, and the standing statement reads
-- initiative_members before any standing exists. Writing asks the standing:
-- a manager of that initiative (app.manager_initiatives, a value the seam
-- computed, so the membership table is not gated by a read of itself), the
-- community's admin, a settings rung beside a read_write grant, or the system
-- engine. A member's own row into an initiative whose join policy is open is
-- the one further way in. initiatives keeps its purge guard and trash reads.
--
-- private_initiative_read: a private initiative's row reads as absent to
-- anybody in the community who is not in it. RESTRICTIVE, beside the open
-- read: its members (read from the roster itself, since the standing
-- statement reads initiatives before any standing exists), whoever holds an
-- item shared with them there, the community's admin, a grant, an installed
-- plug-in (held to its own placements by its policies), a trigger, or the
-- system engine.
-- ai_reach: a request that serves AI reads and writes an initiative's rows
-- only where the community and the initiative let AI reach it. RESTRICTIVE.
-- tr_initiatives_community_columns: whether new members of the community join
-- an initiative (auto_join) and whether it is archived are the community's to
-- say, not the initiative's managers' (COMMUNITY_COLUMNS).
-- ==========================================================================="""

#: Who reads a private initiative's row. Its members and sharees come from
#: ``reader_initiatives()``, read from the rows rather than the standing, which
#: the standing statement is still computing when it reads initiatives.
_PRIVATE_INITIATIVE_READ = (
    f"(initiatives.join_policy <> '{InitiativeJoinPolicy.private.value}'"
    f" OR {IN_POLICY.reaches_everything}"
    f" OR {POLICY_SETTINGS_ADMIN} OR {IN_POLICY.install_id} IS NOT NULL"
    " OR pg_trigger_depth() > 0"
    " OR initiatives.id = ANY ((SELECT reader_initiatives())::integer[]))"
)

#: Columns the community decides rather than whoever else writes the row: per
#: table, the trigger function that holds them, each column with the part of
#: administering the community whose holders change it
#: (:func:`app.db.initiative_rls.administration`), and whether making or
#: removing a row is held too, its columns counted from or to their defaults.
#: An initiative's managers don't say whether new members join it or whether
#: it is archived; only the community's administrators set its settings.
COMMUNITY_COLUMNS: dict[str, tuple[str, dict[str, AdminSurface], bool]] = {
    "initiatives": (
        "fn_initiative_community_columns",
        {
            "auto_join": AdminSurface.initiatives,
            "archived_at": AdminSurface.initiatives,
        },
        False,
    ),
    "guild_settings": (
        "fn_guild_settings_community_columns",
        {
            "retention_days": AdminSurface.profile,
            "brand": AdminSurface.profile,
            "entry_form_id": AdminSurface.members,
            "entry_form_window_hours": AdminSurface.members,
            "entry_form_set_at": AdminSurface.members,
        },
        True,
    ),
}


def _community_columns_fn(
    table: str, function: str, columns: dict[str, AdminSurface]
) -> str:
    from sqlmodel import SQLModel

    def default(column: str) -> str:
        server = SQLModel.metadata.tables[table].c[column].server_default
        arg = getattr(server, "arg", None)
        return "NULL" if arg is None else str(getattr(arg, "text", arg))

    checks = "\n".join(
        f"""    IF (CASE TG_OP WHEN 'DELETE' THEN {default(column)} ELSE NEW.{column} END)
       IS DISTINCT FROM (CASE TG_OP WHEN 'INSERT' THEN {default(column)} ELSE OLD.{column} END)
       -- A foreign key clears a column whose row is gone, as a trigger of
       -- its own.
       AND NOT (TG_OP = 'UPDATE' AND NEW.{column} IS NULL AND pg_trigger_depth() > 1)
       AND NOT {administration(surface)} THEN
        RAISE EXCEPTION 'the community decides this' USING ERRCODE = '42501';
    END IF;"""
        for column, surface in columns.items()
    )
    return f"""
CREATE OR REPLACE FUNCTION public.{function}() RETURNS trigger
    LANGUAGE plpgsql AS $community_columns$
BEGIN
{checks}
    RETURN COALESCE(NEW, OLD);
END;
$community_columns$;"""


def _community_columns_block(
    table: str, function: str, columns: dict[str, AdminSurface], whole_row: bool
) -> str:
    events = f"UPDATE OF {', '.join(columns)}"
    return f"""
CREATE OR REPLACE TRIGGER tr_{table}_community_columns
    BEFORE {f"INSERT OR {events} OR DELETE" if whole_row else events} ON {table}
    FOR EACH ROW EXECUTE FUNCTION public.{function}();"""


def _self_join_leg() -> str:
    """A member's own row into an initiative that is open to join, once they
    have answered its join form as the blockers read a form
    (``app.db.blocking``) — the self-join route. Names the community's members
    (``app.current_guild_id`` is set for a membership routing and for nothing
    else) and the initiative's policy."""
    import sqlalchemy as sa
    from sqlmodel import SQLModel

    from app.db.blocking import OPEN_FOR

    forms = SQLModel.metadata.tables["forms"].alias("f")
    initiative = SQLModel.metadata.tables["initiatives"].alias("i")
    asking = sa.exists(
        sa.select(1)
        .select_from(forms)
        .where(
            forms.c["id"] == initiative.c["join_form_id"],
            OPEN_FOR["forms"](
                forms, (sa.literal("initiative"), initiative.c["id"])
            ).is_(True),
        )
    )
    joinable = sa.exists(
        sa.select(1)
        .select_from(initiative)
        .where(
            initiative.c["id"] == sa.literal_column("initiative_id"),
            initiative.c["join_policy"] == InitiativeJoinPolicy.open.value,
            initiative.c["deleted_at"].is_(None),
            ~asking,
        )
    )
    compiled = joinable.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    return (
        f"(user_id = {gucs.USER_ID.once}"
        f" AND {gucs.GUILD_ID.once} IS NOT NULL AND {compiled})"
    )


#: Whether the request approved ``p_user_id``'s join request to the
#: initiative, and ``p_role_id`` manages nothing there. A function, run when the
#: row is checked: the roles it reads have a read policy of their own that
#: reads the membership table back.
_APPROVED_JOIN_FN = f"""
CREATE OR REPLACE FUNCTION join_approved(
    p_initiative_id integer, p_user_id integer, p_role_id integer
) RETURNS boolean
    LANGUAGE plpgsql STABLE
    AS $join_approved$
BEGIN
    RETURN EXISTS (
        SELECT 1 FROM initiative_join_requests jr
         WHERE jr.initiative_id = p_initiative_id AND jr.user_id = p_user_id
           AND jr.status = 'approved' AND jr.resolved_by = {gucs.USER_ID.once}
    ) AND EXISTS (
        SELECT 1 FROM initiative_roles r
         WHERE r.id = p_role_id AND r.initiative_id = p_initiative_id
           AND NOT r.is_manager AND NOT r.override_share_restrictions
    );
END;
$join_approved$;
"""

#: A membership the person approving a join request writes for its requester,
#: on a role that manages nothing: a holder of the permission approves.
_APPROVED_JOIN_LEG = (
    f"({join_handler('initiative_id')}"
    " AND join_approved(initiative_id, user_id, role_id))"
)


def _managed_block(table: str, initiative_expr: str) -> str:
    """RLS for a structural initiative table: reading open within the schema,
    writing by the managed-write predicate. ``initiatives`` keeps its admin-only
    purge guard and trash-read policies beside these."""
    pred = managed_write(initiative_expr)
    # A request that serves AI reaches an initiative's own rows only where it
    # reaches the initiative.
    ai_reach = f"({initiative_expr} IS NULL OR {IN_POLICY.ai_reaches(initiative_expr)})"
    insert_pred = (
        f"({pred} OR {_self_join_leg()} OR {_APPROVED_JOIN_LEG})"
        if table == "initiative_members"
        else pred
    )
    lines = [
        *([_APPROVED_JOIN_FN] if table == "initiative_members" else []),
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;",
        f"DROP POLICY IF EXISTS managed_select ON {table};",
        f"CREATE POLICY managed_select ON {table} AS PERMISSIVE FOR SELECT",
        "  USING (true);",
        f"DROP POLICY IF EXISTS managed_insert ON {table};",
        f"CREATE POLICY managed_insert ON {table} AS PERMISSIVE FOR INSERT",
        f"  WITH CHECK ({insert_pred});",
        f"DROP POLICY IF EXISTS managed_update ON {table};",
        f"CREATE POLICY managed_update ON {table} AS PERMISSIVE FOR UPDATE",
        f"  USING ({pred}) WITH CHECK ({pred});",
        f"DROP POLICY IF EXISTS managed_delete ON {table};",
        f"CREATE POLICY managed_delete ON {table} AS PERMISSIVE FOR DELETE",
        f"  USING ({pred});",
        f"DROP POLICY IF EXISTS ai_reach ON {table};",
        f"CREATE POLICY ai_reach ON {table} AS RESTRICTIVE FOR ALL",
        f"  USING ({ai_reach}) WITH CHECK ({ai_reach});",
    ]
    if table in _GUILD_LEVEL_PURGE_TABLES:
        lines += [
            f"DROP POLICY IF EXISTS soft_delete_admin_purge ON {table};",
            f"CREATE POLICY soft_delete_admin_purge ON {table} AS RESTRICTIVE FOR DELETE",
            f"  USING ({_PURGE_GUARD_PREDICATE});",
            *_trash_read_policy(table),
            *_query_trash_policy(table),
        ]
    if table == "initiatives":
        lines += [
            "DROP POLICY IF EXISTS private_initiative_read ON initiatives;",
            (
                "CREATE POLICY private_initiative_read ON initiatives AS RESTRICTIVE"
                f" FOR SELECT USING ({_PRIVATE_INITIATIVE_READ});"
            ),
        ]
    return "\n".join(lines)


_OWN_ROW_OWNER = "{owner}"


def _owner(col: str) -> str:
    """The row's owner is the requesting user. An author column names a user
    only when its kind says ``member``."""
    leg = f"{col} = {gucs.USER_ID.once}"
    return f"({col}_kind = 'member' AND {leg})" if col == "created_by" else leg


#: Who reads an own-row table's rows: the owner, the community's admin, a
#: settings rung, or the system engine.
_OWN_ROW_READ_PREDICATE = f"({_OWN_ROW_OWNER} OR {IN_POLICY.system} OR {IN_POLICY.admin} OR {POLICY_SETTINGS_ADMIN})"

#: Who writes them: the same, with a settings rung writing only beside a
#: read_write grant.
_OWN_ROW_WRITE_PREDICATE = (
    f"({_OWN_ROW_OWNER} OR {IN_POLICY.system} OR {IN_POLICY.admin}"
    f" OR ({POLICY_SETTINGS_ADMIN} AND {IN_POLICY.pam_write}))"
)

_PRIVATE_ROW_SECTION = """\
-- ===========================================================================
-- Private-row tables (app.db.tenancy.PRIVATE_ROW_TABLES): one member's own
-- state about content they reach — their opens, bookmarks and subscriptions, a read
-- receipt, a ballot. RESTRICTIVE on top of the table's initiative gate: only
-- the member and trusted system maintenance reach a row, never the community's
-- administrator, a settings rung or a grant. A table in PRIVATE_ROW_SHARED_READ
-- (read counts, poll tallies) is read under its initiative gate and written by
-- its member alone.
-- ==========================================================================="""

#: Who reaches a private row: its member, or the system engine.
_PRIVATE_ROW_PREDICATE = f"({_OWN_ROW_OWNER} OR {IN_POLICY.system})"

_COMMANDS = (
    ("select", "SELECT", "USING", False),
    ("insert", "INSERT", "WITH CHECK", True),
    ("update", "UPDATE", "USING-CHECK", True),
    ("delete", "DELETE", "USING", True),
)

#: What writes the search index besides the community admin: its refresh
#: trigger and the system engine.
_INDEXERS = f"pg_trigger_depth() > 0 OR {IN_POLICY.system}"

# Tables written only by a trigger or the system engine: the policy for each
# command named here admits that writer instead of re-deciding the writer's
# access.
#
# ``event_outbox`` is the model. A row lands there as a consequence of a content
# write that already cleared its own table's gate, so the log RECORDS what
# happened rather than deciding it a second time — including a change that ends
# the writer's own access, which it must still be able to record. Who may READ
# the log is unchanged: the initiative gate, via the other three policies.
_WRITTEN_BY: dict[str, dict[str, str]] = {
    "event_outbox": {"INSERT": "pg_trigger_depth() > 0"},
    # History, the same way: the capture trigger records a change the write
    # already cleared. Purging an item takes its history, which is the admin's
    # and the sweep's to do.
    "revisions": {
        # The capture trigger, and a body's save on the system engine.
        "INSERT": f"pg_trigger_depth() > 0 OR {IN_POLICY.system}",
        "DELETE": f"{IN_POLICY.system} OR {IN_POLICY.admin}",
    },
    # The search index is derived: rows arrive from the refresh trigger as a
    # consequence of a content write that already cleared its own table's gate.
    # The reindex sweep routes as the guild admin, which is the second leg.
    "search_entries": {"INSERT": f"{_INDEXERS} OR {IN_POLICY.admin}"},
    # A plug-in's events are written by the system engine, on the plug-in's behalf.
    "plugin_event_outbox": {"INSERT": IN_POLICY.system},
    # Levels are the hourly pass's alone to write, whatever the command: no
    # member keeps one, and a reader only reads it.
    "engagement_levels": dict.fromkeys(
        ("INSERT", "UPDATE", "DELETE"), IN_POLICY.system
    ),
}


def _table_block(table: str, path: InitiativePath, tools: ToolSet) -> str:
    lines = [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;",
    ]
    for suffix, command, clause, write in _COMMANDS:
        pred = (
            path.folded(table, write, dac_asks_at_write(table, command))
            if path.folded is not None
            else path.predicate(table, write)
        )
        if command == "SELECT" and path.whole_read is not None:
            pred = path.whole_read(table)
        elif path.dac is not None:
            # What the command asks of sharing is per table: changing content
            # takes write on the resource, where responding to it (a comment,
            # a reaction) and keeping a reader's own record of it do not.
            sharing = path.dac.predicate(
                table, command, dac_asks_at_write(table, command)
            )
            # A resource has no sharing before it exists, so the table that IS
            # the resource carries no leg on INSERT — creating one answers to
            # the initiative-role gate instead. A child table keeps it: adding a
            # task means reaching the project it goes in.
            if sharing is not None and sharing != ANSWERED:
                pred = f"{pred} AND {sharing}"
        if (writer := _WRITTEN_BY.get(table, {}).get(command)) is not None:
            pred = writer
            if table == "search_entries" and tools.installed:
                pred = (
                    f"{_INDEXERS} OR ({IN_POLICY.admin}"
                    f" AND {plugin_entry_written(table, tools)})"
                )
        name = f"initiative_member_{suffix}"
        lines.append(f"DROP POLICY IF EXISTS {name} ON {table};")
        lines.append(f"CREATE POLICY {name} ON {table} AS PERMISSIVE FOR {command}")
        if clause == "USING-CHECK":
            lines.append(f"  USING ({pred}) WITH CHECK ({pred});")
        elif clause == "WITH CHECK":
            lines.append(f"  WITH CHECK ({pred});")
        else:  # USING
            lines.append(f"  USING ({pred});")
    lines.extend(_freeze_policies(table, tools))
    trashable = table in SOFT_DELETE_TABLES or table in tools.tables_carrying(
        "deleted_at"
    )
    if trashable:
        lines.extend(_trash_read_policy(table))
        lines.extend(_query_trash_policy(table))
    if table in _QUERY_TOMBSTONES:
        lines.extend(_query_trash_policy(table, _QUERY_TOMBSTONES[table]))
    if table in _PURGE_GUARD_TABLES or table in tools.tables_carrying("deleted_at"):
        # Admin-only hard delete (purge), AND-combined with the PERMISSIVE delete
        # policy above. RESTRICTIVE, so a write-member who clears the permissive
        # leg is still refused unless they are the routed guild admin.
        lines.append("DROP POLICY IF EXISTS soft_delete_admin_purge ON " + table + ";")
        lines.append(
            f"CREATE POLICY soft_delete_admin_purge ON {table} AS RESTRICTIVE FOR DELETE"
        )
        lines.append(f"  USING ({_PURGE_GUARD_PREDICATE});")
    return "\n".join(lines)


def _freeze_policies(table: str, tools: ToolSet) -> list[str]:
    """The lifecycle freeze for one table on INSERT: a RESTRICTIVE policy
    refusing a row whose ancestors are archived or trashed.

    RESTRICTIVE, so it AND-combines with the permissive access policies.
    ``WITH CHECK``, so a failure is raised rather than filtered out of the
    statement. UPDATE and DELETE are triggers (see ``app.db.frozen``) — they
    need the old row and the new row together, which a policy never has —
    and SELECT takes neither.
    """
    lines: list[str] = []
    for command in ("INSERT",):
        leg = freeze_leg(table, command, tools)
        name = f"frozen_ancestor_{command.lower()}"
        lines.append(f"DROP POLICY IF EXISTS {name} ON {table};")
        if leg is None:
            continue
        lines.append(f"CREATE POLICY {name} ON {table} AS RESTRICTIVE FOR {command}")
        lines.append(f"  WITH CHECK (NOT {leg});")
    return lines


def _own_row_block(table: str, owner_col: str) -> str:
    """RLS for an own-row guild-level table: per-command policies admitting the
    row's owner or the routed guild admin. INSERT/UPDATE WITH CHECK use the
    write predicate, so a member can't author rows owned by someone else
    either."""
    read = _OWN_ROW_READ_PREDICATE.format(owner=_owner(owner_col))
    write = _OWN_ROW_WRITE_PREDICATE.format(owner=_owner(owner_col))
    return "\n".join(
        [
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;",
            f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;",
            *_policies(table, "own_row", read, write),
        ]
    )


def _private_row_block(table: str, owner_col: str) -> str:
    """RLS for a private-row table: RESTRICTIVE per-command policies admitting
    the row's member or the system engine, on top of its initiative gate. A
    ``PRIVATE_ROW_SHARED_READ`` table leaves reading to that gate."""
    pred = _PRIVATE_ROW_PREDICATE.format(owner=_owner(owner_col))
    read = None if table in PRIVATE_ROW_SHARED_READ else pred
    return "\n".join(_policies(table, "private_row", read, pred, restrictive=True))


_AUTHORED_SECTION = """\
-- ===========================================================================
-- What one person says, written by that person.
--
-- initiative_join_requests: read by the requester and by whoever answers the
--   initiative's queue (its managers, the community's admin, the system
--   engine); filed by the requester, answered by those who read the queue.
-- tr_<t>_stamp_author (AUTHORED_TABLES): the person writing a comment, a post
--   or a reaction is its author. An import keeps the author it maps, and the
--   system engine writes what it is given. Only the system engine changes an
--   author afterwards.
-- tr_comments_author_guard: only its author changes a comment, but whoever
--   its row policy lets write to it may resolve or reopen the conversation it
--   began: only one said to a document's editors is resolved, so they are its
--   editors. Someone else moves it in or out of the trash only with what it
--   is on: trashing it, the thing it is on goes to the trash at the same
--   moment, which tr_comments_trash_follows checks at commit, after the
--   cascade has stamped it; restoring it, they are the one who trashed it, or
--   the community's admin. The system engine moderates, and the admin's purge
--   leaves tombstones.
-- calendar_event_answers: an answer is filed by the person it names, an
--   import, or the system engine. tr_calendar_event_answers_owner_guard keeps
--   who answered and what they answered theirs; the event's editors may still
--   move an answer with the event, or clear it.
-- task_approvals: an approval is asked unanswered, an import's too: an
--   answer is the approver's own, which nobody else writes for them.
--   tr_task_approvals_guard keeps its answer the approver's,
--   given in their own request rather than a plug-in's, and empties the
--   approver only as they leave or by whoever may take the approval off. One is taken off by whoever
--   asked, whoever may change who the task's project is shared with, or the
--   system engine.
-- ==========================================================================="""

#: Where what someone writes carries them as its author.
AUTHORED_TABLES: tuple[str, ...] = ("comments", "posts", "reactions")

#: The changed row's author is the member making the request.
_OLD_AUTHOR_IS_ME = (
    f"(OLD.created_by_kind = 'member' AND OLD.created_by = {gucs.USER_ID.once})"
)

#: The requester of a join request, or the system engine.
_REQUESTER = f"(user_id = {gucs.USER_ID.once} OR {IN_POLICY.system})"

_STAMP_AUTHOR_FN = f"""
CREATE OR REPLACE FUNCTION public.fn_stamp_author() RETURNS trigger
    LANGUAGE plpgsql AS $stamp_author$
BEGIN
    IF {IN_POLICY.system} THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF (NEW.created_by, NEW.created_by_kind)
           IS DISTINCT FROM (OLD.created_by, OLD.created_by_kind) THEN
            RAISE EXCEPTION 'an author does not change' USING ERRCODE = '42501';
        END IF;
    ELSIF ({gucs.IMPORTING}) IS NOT TRUE AND {gucs.USER_ID.once} IS NOT NULL THEN
        NEW.created_by := {gucs.USER_ID.once};
        NEW.created_by_kind := 'member';
    END IF;
    RETURN NEW;
END;
$stamp_author$;
"""

_COMMENT_AUTHOR_GUARD_FN = f"""
CREATE OR REPLACE FUNCTION public.fn_comment_author_guard() RETURNS trigger
    LANGUAGE plpgsql AS $comment_author$
DECLARE
    lifecycle text[] := ARRAY[{", ".join(f"'{c}'" for c in LIFECYCLE_COLUMNS)}];
BEGIN
    IF {IN_POLICY.system} OR ({_HOLDS_TRASH} AND {gucs.PURGING})
       OR {_OLD_AUTHOR_IS_ME}
       OR (to_jsonb(NEW) - 'resolved_at')
          IS NOT DISTINCT FROM (to_jsonb(OLD) - 'resolved_at') THEN
        RETURN NEW;
    END IF;
    IF (to_jsonb(NEW) - lifecycle) IS NOT DISTINCT FROM (to_jsonb(OLD) - lifecycle) AND (
        (OLD.deleted_at IS NULL AND NEW.deleted_by = {gucs.USER_ID.once})
        OR (NEW.deleted_at IS NULL
            AND ({_HOLDS_TRASH}
                 OR (OLD.deleted_by_kind = 'member'
                     AND OLD.deleted_by = {gucs.USER_ID.once})))
    ) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'only its author changes a comment' USING ERRCODE = '42501';
END;
$comment_author$;
"""


def _trashed_with(table: str, column: str) -> str:
    return (
        f"EXISTS (SELECT 1 FROM {table} c WHERE c.id = NEW.{column}"
        " AND c.deleted_at = NEW.deleted_at)"
    )


def _subject_trashed_with(tools: ToolSet) -> str:
    """Whether what the comment is said on went to the trash with it: one arm
    for each kind a comment is said on in the community."""
    arms = " ".join(
        f"WHEN '{p.kind}' THEN EXISTS (SELECT 1 FROM {p.table} c"
        " WHERE c.id = NEW.subject_id AND c.deleted_at = NEW.deleted_at)"
        for p in comment_parents(tools).values()
    )
    return f"COALESCE((CASE NEW.subject_type {arms} END), false)"


def _comment_trash_follows_fn(tools: ToolSet) -> str:
    """``fn_comment_trash_follows``, in the community's schema, since its arms
    are the community's tools."""
    return f"""
CREATE OR REPLACE FUNCTION fn_comment_trash_follows() RETURNS trigger
    LANGUAGE plpgsql AS $trash_follows$
BEGIN
    IF {IN_POLICY.system} OR {_OLD_AUTHOR_IS_ME}
       OR {_trashed_with("comments", "parent_comment_id")}
       OR {_subject_trashed_with(tools)} THEN
        RETURN NULL;
    END IF;
    RAISE EXCEPTION 'a comment goes to the trash with what it is on'
        USING ERRCODE = '42501';
END;
$trash_follows$;
"""


_ANSWER_OWNER_GUARD_FN = f"""
CREATE OR REPLACE FUNCTION public.fn_calendar_event_answer_owner_guard() RETURNS trigger
    LANGUAGE plpgsql AS $answer_owner$
BEGIN
    IF {IN_POLICY.system} OR (NEW.user_id = OLD.user_id AND (
        NEW.rsvp_status = OLD.rsvp_status OR OLD.user_id = {gucs.USER_ID.once}
    )) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'only its member changes an answer' USING ERRCODE = '42501';
END;
$answer_owner$;
"""


def _takes_approval_off(row: str) -> str:
    """Whether the request may take off the approval ``row`` names: it asked
    for it, or may change who the task's project is shared with."""
    return (
        f"({IN_POLICY.system}"
        f" OR ({row}.created_by_kind = 'member'"
        f" AND {row}.created_by = {gucs.USER_ID.once})"
        " OR EXISTS (SELECT 1 FROM tasks t JOIN projects p ON p.id = t.project_id"
        f" WHERE t.id = {row}.task_id"
        f" AND resource_shares('{Tool.project.value}', p.id, {gucs.USER_ID.once},"
        f" p.initiative_id, {STANDING})))"
    )


# Answering takes only read, so the guard is what keeps an answer the
# approver's. An approver is emptied, their answer kept, only as they leave or
# by whoever may take the approval off: anyone else emptying one would hold
# the task.
_APPROVAL_GUARD_FN = f"""
CREATE OR REPLACE FUNCTION public.fn_task_approval_guard() RETURNS trigger
    LANGUAGE plpgsql AS $approval$
BEGIN
    IF {IN_POLICY.system} OR (
        (NEW.task_id, NEW.created_by, NEW.created_by_kind)
            IS NOT DISTINCT FROM (OLD.task_id, OLD.created_by, OLD.created_by_kind)
        AND ((NEW.user_id IS NULL AND (NEW.answer, NEW.answered_at)
                IS NOT DISTINCT FROM (OLD.answer, OLD.answered_at)
              AND (OLD.user_id = {gucs.DEPARTING_USER} OR {_takes_approval_off("OLD")}))
             OR (NEW.user_id = OLD.user_id AND OLD.user_id = {gucs.USER_ID.once}
                 AND {gucs.INSTALL_ID} IS NULL))
    ) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'only its approver answers an approval' USING ERRCODE = '42501';
END;
$approval$;
"""


def _authored_block(tools: ToolSet) -> str:
    queue = join_handler("initiative_id")
    return "\n".join(
        [
            "ALTER TABLE initiative_join_requests ENABLE ROW LEVEL SECURITY;",
            "ALTER TABLE initiative_join_requests FORCE ROW LEVEL SECURITY;",
            *_policies(
                "initiative_join_requests",
                "join_request",
                f"({_REQUESTER} OR {queue})",
                queue,
                insert=f"({_REQUESTER} AND status = 'pending')",
            ),
            *(
                f"CREATE OR REPLACE TRIGGER tr_{t}_stamp_author"
                f" BEFORE INSERT OR UPDATE OF created_by, created_by_kind ON {t} FOR EACH ROW"
                " EXECUTE FUNCTION public.fn_stamp_author();"
                for t in AUTHORED_TABLES
            ),
            (
                "CREATE OR REPLACE TRIGGER tr_comments_author_guard"
                " BEFORE UPDATE ON comments FOR EACH ROW"
                " EXECUTE FUNCTION public.fn_comment_author_guard();"
            ),
            _comment_trash_follows_fn(tools),
            "DROP TRIGGER IF EXISTS tr_comments_trash_follows ON comments;",
            (
                "CREATE CONSTRAINT TRIGGER tr_comments_trash_follows"
                " AFTER UPDATE ON comments DEFERRABLE INITIALLY DEFERRED FOR EACH ROW"
                " WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL)"
                " EXECUTE FUNCTION fn_comment_trash_follows();"
            ),
            "DROP POLICY IF EXISTS owner_insert ON calendar_event_answers;",
            (
                "CREATE POLICY owner_insert ON calendar_event_answers AS RESTRICTIVE"
                f" FOR INSERT WITH CHECK ({_REQUESTER} OR ({gucs.IMPORTING}) IS TRUE);"
            ),
            (
                "CREATE OR REPLACE TRIGGER tr_calendar_event_answers_owner_guard"
                " BEFORE UPDATE ON calendar_event_answers FOR EACH ROW"
                " EXECUTE FUNCTION public.fn_calendar_event_answer_owner_guard();"
            ),
            "DROP POLICY IF EXISTS approval_asked ON task_approvals;",
            (
                "CREATE POLICY approval_asked ON task_approvals AS RESTRICTIVE"
                " FOR INSERT WITH CHECK (answer IS NULL AND answered_at IS NULL);"
            ),
            "DROP POLICY IF EXISTS approval_taken_off ON task_approvals;",
            (
                "CREATE POLICY approval_taken_off ON task_approvals AS RESTRICTIVE"
                f" FOR DELETE USING {_takes_approval_off('task_approvals')};"
            ),
            (
                "CREATE OR REPLACE TRIGGER tr_task_approvals_guard"
                " BEFORE UPDATE ON task_approvals FOR EACH ROW"
                " EXECUTE FUNCTION public.fn_task_approval_guard();"
            ),
        ]
    )


_MEMBER_CREDENTIAL_SECTION = """\
-- ===========================================================================
-- A member's credentials (app.db.tenancy.MEMBER_CREDENTIAL_TABLES): their
-- connection to a plug-in's vendor. Read and written by the member, the
-- community's seat (a lent seat writing beside a read_write grant) and the
-- system engine; not by a plain admin or a settings rung.
--
-- What they hold (app.db.tenancy.MEMBER_SECRET_TABLES) is the member's and the
-- system engine's alone: member_secret_* admit the member the credential row
-- names. Deleting that row takes the secret with it.
--
-- tr_plugin_connection_secrets_fields: each write to a connection's secret
-- values rewrites guild_plugin_user_connections.secret_fields, the keys that
-- hold a value and a digest of each, as whoever made the write.
-- ==========================================================================="""


def _member_credential_block(table: str, owner: str) -> str:
    mine = f"{owner} = {gucs.USER_ID.once} OR {IN_POLICY.system}"
    read = f"({mine} OR {POLICY_SEAT})"
    write = f"({mine} OR {POLICY_SEAT_WRITES})"
    return "\n".join(
        [
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;",
            f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;",
            # The shape before this one: the own-row policies.
            *(f"DROP POLICY IF EXISTS own_row_{c[0]} ON {table};" for c in _COMMANDS),
            *_policies(table, "member_credential", read, write),
        ]
    )


def _member_secret_block(table: str, parent: str, column: str) -> str:
    pred = (
        f"(EXISTS (SELECT 1 FROM {parent} p WHERE p.id = {table}.{column}"
        f" AND p.user_id = {gucs.USER_ID.once}) OR {IN_POLICY.system})"
    )
    return "\n".join(
        [
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;",
            f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;",
            *_policies(table, "member_secret", pred, pred),
        ]
    )


PLUGIN_CONNECTION_SECRET_FIELDS_FN = """
CREATE OR REPLACE FUNCTION public.fn_plugin_connection_secret_fields() RETURNS trigger
    LANGUAGE plpgsql AS $connection_fields$
DECLARE
    v_row integer;
    v_secrets jsonb := '{}'::jsonb;
    v_fields jsonb;
BEGIN
    IF TG_OP = 'DELETE' THEN
        v_row := OLD.connection_row_id;
    ELSE
        v_row := NEW.connection_row_id;
        v_secrets := NEW.secrets;
    END IF;
    SELECT COALESCE(jsonb_object_agg(
        f.key, encode(sha256(convert_to(f.value, 'UTF8')), 'hex')
    ), '{}'::jsonb)
    INTO v_fields
    FROM jsonb_each_text(v_secrets) f;
    EXECUTE format(
        $q$UPDATE %I.guild_plugin_user_connections SET secret_fields = $1
            WHERE id = $2 AND secret_fields IS DISTINCT FROM $1$q$,
        TG_TABLE_SCHEMA
    ) USING v_fields, v_row;
    RETURN NULL;
END;
$connection_fields$;
"""

PLUGIN_CONNECTION_SECRET_FIELDS_TRIGGER = (
    "CREATE OR REPLACE TRIGGER tr_plugin_connection_secrets_fields"
    " AFTER INSERT OR UPDATE OR DELETE ON plugin_connection_secrets FOR EACH ROW"
    " EXECUTE FUNCTION public.fn_plugin_connection_secret_fields();"
)


_CUSTOM_ROLES_SECTION = """\
-- ===========================================================================
-- Custom roles (custom_roles, custom_role_members, and the plug-ins' community
-- permissions a role on the admin rung keeps, custom_role_plugin_permissions):
-- read within the schema.
-- Written while the deployment leaves surface.custom_roles open, by a holder
-- of the surface the write is part of (defining a role is roles, giving one
-- is members), by a settings rung beside a read_write grant, or by the system
-- engine. Nobody writes or gives a role holding a surface or a plug-in
-- permission they do not hold, and a role on the admin rung takes an admin
-- writer. Only a role on the admin rung keeps plug-in permissions. Taking one off its
-- holders, by deleting it or the assignment, widens an admin back to every
-- surface and plug-in permission, so that takes a writer who holds all of it. A role the
-- deployment defined (set_by) is the system engine's to write; the community
-- gives it as it gives its own (custom_role_set_by_*, RESTRICTIVE).
--
-- tr_custom_roles_rung_fixed: a role keeps the rung it was made on.
-- ==========================================================================="""

_HELD_SURFACES = IN_POLICY.field("held_surfaces")
_HELD_PLUGIN_PERMISSIONS = IN_POLICY.held_plugin_permissions


def _holds_plugin_permission(row: str) -> str:
    """The writer holds the plug-in permission ``row`` names: every one, or
    that one."""
    return (
        f"('*' = ANY ({_HELD_PLUGIN_PERMISSIONS})"
        f" OR ({row}.install_id::text || ':' || {row}.permission)"
        f" = ANY ({_HELD_PLUGIN_PERMISSIONS}))"
    )


def _gives(role: str) -> str:
    """The writer may give ``role``: it holds nothing they do not, and a role
    on the admin rung takes an admin."""
    return (
        f"({role}.surfaces <@ {_HELD_SURFACES}"
        " AND NOT EXISTS (SELECT 1 FROM custom_role_plugin_permissions p"
        f" WHERE p.role_id = {role}.id AND NOT {_holds_plugin_permission('p')})"
        f" AND ({role}.base_rung = '{CommunityRole.member.value}'"
        f" OR {IN_POLICY.admin}))"
    )


def _takes_off(role: str) -> str:
    """The writer may take ``role`` off its holders: it holds nothing they do
    not, and an admin's widens them to every surface and plug-in permission,
    so it takes a writer who holds all of it."""
    return (
        f"({role}.surfaces <@ {_HELD_SURFACES}"
        f" AND ({role}.base_rung = '{CommunityRole.member.value}'"
        f" OR {IN_POLICY.holds_every_surface}))"
    )


def _custom_role_writer(surface: AdminSurface, may: str) -> str:
    """The system engine, or, while the surface key is open, a settings rung
    beside a read_write grant or a holder of ``surface`` for whom ``may``."""
    is_open = (
        f"NOT ('{SURFACE_CUSTOM_ROLES}' = ANY ({IN_POLICY.field('closed_surfaces')}))"
    )
    return (
        f"({IN_POLICY.system} OR ({is_open} AND ("
        f"({POLICY_SETTINGS_ADMIN} AND {IN_POLICY.pam_write})"
        f" OR ({IN_POLICY.holds(surface)} AND {may}))))"
    )


def _role_of(may: Callable[[str], str]) -> str:
    return (
        "EXISTS (SELECT 1 FROM custom_roles r"
        f" WHERE r.id = custom_role_members.role_id AND {may('r')})"
    )


CUSTOM_ROLE_RUNG_FIXED_FN = """
CREATE OR REPLACE FUNCTION public.fn_custom_role_rung_fixed() RETURNS trigger
    LANGUAGE plpgsql AS $rung_fixed$
BEGIN
    IF NEW.base_rung IS DISTINCT FROM OLD.base_rung THEN
        RAISE EXCEPTION 'a custom role keeps its rung' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END;
$rung_fixed$;
"""


def _custom_roles_block() -> str:
    gives = _custom_role_writer(AdminSurface.roles, _gives("custom_roles"))
    takes_off = _custom_role_writer(AdminSurface.roles, _takes_off("custom_roles"))
    assigns = _custom_role_writer(AdminSurface.members, _role_of(_gives))
    unassigns = _custom_role_writer(AdminSurface.members, _role_of(_takes_off))
    kept = "custom_role_plugin_permissions"
    on_admin_rung = (
        f"EXISTS (SELECT 1 FROM custom_roles r WHERE r.id = {kept}.role_id"
        f" AND r.base_rung = '{CommunityRole.admin.value}'"
        f" AND ({IN_POLICY.system} OR r.set_by = '{SetBy.community.value}'))"
    )
    keeps = (
        f"({on_admin_rung} AND "
        + _custom_role_writer(
            AdminSurface.roles,
            f"(EXISTS (SELECT 1 FROM custom_roles r WHERE r.id = {kept}.role_id"
            f" AND {_gives('r')}) AND {_holds_plugin_permission(kept)})",
        )
        + ")"
    )
    lines: list[str] = []
    for table, write, remove in (
        ("custom_roles", gives, takes_off),
        ("custom_role_members", assigns, unassigns),
        (kept, keeps, keeps),
    ):
        update = (
            f"CREATE POLICY custom_role_update ON {table} AS PERMISSIVE FOR UPDATE"
            f"  USING ({remove if table == 'custom_role_members' else write})"
            f" WITH CHECK ({write});"
        )
        lines += [
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;",
            f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;",
            *(
                f"DROP POLICY IF EXISTS custom_role_{c} ON {table};"
                for c in ("select", "insert", "update", "delete")
            ),
            (
                f"CREATE POLICY custom_role_select ON {table} AS PERMISSIVE FOR SELECT"
                "  USING (true);"
            ),
            (
                f"CREATE POLICY custom_role_insert ON {table} AS PERMISSIVE FOR INSERT"
                f"  WITH CHECK ({write});"
            ),
            # A kept plug-in permission is its key and nothing else: it is
            # given or taken off, never changed.
            *([] if table == kept else [update]),
            (
                f"CREATE POLICY custom_role_delete ON {table} AS PERMISSIVE FOR DELETE"
                f"  USING ({remove});"
            ),
        ]
    communitys = f"({IN_POLICY.system} OR set_by = '{SetBy.community.value}')"
    lines += [
        *(
            f"DROP POLICY IF EXISTS custom_role_set_by_{c} ON custom_roles;"
            for c in ("insert", "update", "delete")
        ),
        (
            "CREATE POLICY custom_role_set_by_insert ON custom_roles AS RESTRICTIVE"
            f" FOR INSERT WITH CHECK ({communitys});"
        ),
        (
            "CREATE POLICY custom_role_set_by_update ON custom_roles AS RESTRICTIVE"
            f" FOR UPDATE USING ({communitys}) WITH CHECK ({communitys});"
        ),
        (
            "CREATE POLICY custom_role_set_by_delete ON custom_roles AS RESTRICTIVE"
            f" FOR DELETE USING ({communitys});"
        ),
        (
            "CREATE OR REPLACE TRIGGER tr_custom_roles_rung_fixed"
            " BEFORE UPDATE OF base_rung ON custom_roles FOR EACH ROW"
            " EXECUTE FUNCTION public.fn_custom_role_rung_fixed();"
        ),
    ]
    return "\n".join(lines)


_SEAT_SECTION = """\
-- ===========================================================================
-- Seat-held guild-level tables (app.db.tenancy.SEAT_TABLES): configuration the
-- community's seat holds. Read within the schema — a member's AI request reads
-- the connection it runs on, and opening a plug-in reads where it is placed —
-- except a table in SEAT_READ_TABLES, which the seat or the system engine
-- reads. Written by the seat (app.guild_seat, from the standing), which a lent
-- seat holds beside a read_write content grant, or by the system engine. A
-- table a trigger also fills admits that trigger on INSERT.
--
-- tr_guild_plugin_secrets_fields: each write to an install's secret values
-- rewrites guild_plugins.secret_fields, the keys that hold a value and a digest
-- of each, as whoever made the write.
-- tr_guild_ai_connection_keys_present: each write to a connection's shared
-- key sets guild_ai_connections.has_api_key, as whoever made the write.
-- tr_initiatives_place_every_initiative: a new initiative is placed in by each
-- install placed in every initiative, as whoever created it.
-- ==========================================================================="""

_SEAT_READ_PREDICATE = f"({IN_POLICY.system} OR {POLICY_SEAT})"


# Seat tables a trigger also writes: table -> the leg OR'd into the INSERT
# policy beside the seat's. ``plugin_placements`` gains a row for each install
# placed in every initiative when an initiative is created, by whoever created
# it (``PLACE_EVERY_INITIATIVE_FN``).
_SEAT_TRIGGER_WRITTEN_INSERT: dict[str, str] = {
    "plugin_placements": "pg_trigger_depth() > 0",
}


def _policies(
    table: str,
    prefix: str,
    read: str | None,
    write: str,
    *,
    insert: str | None = None,
    restrictive: bool = False,
) -> list[str]:
    """One policy per command: ``read`` for SELECT, ``write`` for the other
    three — or ``insert`` for INSERT, when given. PERMISSIVE unless
    ``restrictive``; a RESTRICTIVE set with no ``read`` leaves SELECT alone."""
    kind = "RESTRICTIVE" if restrictive else "PERMISSIVE"
    lines: list[str] = []
    for suffix, command, clause, is_write in _COMMANDS:
        pred = write if is_write else read
        if command == "INSERT" and insert is not None:
            pred = insert
        name = f"{prefix}_{suffix}"
        lines.append(f"DROP POLICY IF EXISTS {name} ON {table};")
        if pred is None:
            continue
        lines.append(f"CREATE POLICY {name} ON {table} AS {kind} FOR {command}")
        if clause == "USING-CHECK":
            lines.append(f"  USING ({pred}) WITH CHECK ({pred});")
        elif clause == "WITH CHECK":
            lines.append(f"  WITH CHECK ({pred});")
        else:  # USING
            lines.append(f"  USING ({pred});")
    return lines


def _seat_block(table: str) -> str:
    """RLS for a seat-held guild-level table: reading open within the schema,
    or by the seat and the system engine for a ``SEAT_READ_TABLES`` table,
    writing by the seat or the system engine, and inserting by a trigger too
    where ``_SEAT_TRIGGER_WRITTEN_INSERT`` names one."""
    read = _SEAT_READ_PREDICATE if table in SEAT_READ_TABLES else "true"
    write = seat_write(SEAT_SURFACES.get(table))
    trigger = _SEAT_TRIGGER_WRITTEN_INSERT.get(table)
    insert = f"({trigger} OR {write})" if trigger else None
    return "\n".join(
        [
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;",
            f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;",
            *_policies(table, "seat", read, write, insert=insert),
        ]
    )


#: ``guild_plugins.secret_fields`` from an install's secret values: the same
#: connection and field keys, each holding the SHA-256 hex digest of its
#: ciphertext. Shared, in ``public``; the row it writes is in the schema the
#: trigger fired in.
PLUGIN_SECRET_FIELDS_FN = """
CREATE OR REPLACE FUNCTION public.fn_plugin_secret_fields() RETURNS trigger
    LANGUAGE plpgsql AS $secret_fields$
DECLARE
    v_install integer;
    v_secrets jsonb := '{}'::jsonb;
    v_fields jsonb;
BEGIN
    IF TG_OP = 'DELETE' THEN
        v_install := OLD.install_id;
    ELSE
        v_install := NEW.install_id;
        v_secrets := NEW.secrets;
    END IF;
    SELECT COALESCE(jsonb_object_agg(c.key, (
        SELECT COALESCE(jsonb_object_agg(
            f.key, encode(sha256(convert_to(f.value, 'UTF8')), 'hex')
        ), '{}'::jsonb)
        FROM jsonb_each_text(c.value) f
    )), '{}'::jsonb)
    INTO v_fields
    FROM jsonb_each(v_secrets) c
    WHERE jsonb_typeof(c.value) = 'object';
    EXECUTE format(
        $q$UPDATE %I.guild_plugins SET secret_fields = $1
            WHERE id = $2 AND secret_fields IS DISTINCT FROM $1$q$,
        TG_TABLE_SCHEMA
    ) USING v_fields, v_install;
    RETURN NULL;
END;
$secret_fields$;
"""

PLUGIN_SECRET_FIELDS_TRIGGER = (
    "CREATE OR REPLACE TRIGGER tr_guild_plugin_secrets_fields"
    " AFTER INSERT OR UPDATE OR DELETE ON guild_plugin_secrets FOR EACH ROW"
    " EXECUTE FUNCTION public.fn_plugin_secret_fields();"
)

#: ``guild_ai_connections.has_api_key`` from whether the connection has a row in
#: ``guild_ai_connection_keys``. Shared, in ``public``; the row it writes is in
#: the schema the trigger fired in.
AI_KEY_PRESENT_FN = """
CREATE OR REPLACE FUNCTION public.fn_ai_connection_key_present() RETURNS trigger
    LANGUAGE plpgsql AS $key_present$
BEGIN
    EXECUTE format(
        $q$UPDATE %I.guild_ai_connections SET has_api_key = $1
            WHERE id = $2 AND has_api_key IS DISTINCT FROM $1$q$,
        TG_TABLE_SCHEMA
    ) USING TG_OP <> 'DELETE',
        CASE WHEN TG_OP = 'DELETE' THEN OLD.connection_id ELSE NEW.connection_id END;
    RETURN NULL;
END;
$key_present$;
"""

AI_KEY_PRESENT_TRIGGER = (
    "CREATE OR REPLACE TRIGGER tr_guild_ai_connection_keys_present"
    " AFTER INSERT OR DELETE ON guild_ai_connection_keys FOR EACH ROW"
    " EXECUTE FUNCTION public.fn_ai_connection_key_present();"
)


#: A new initiative is placed in by every install placed in every initiative
#: (``guild_plugins.every_initiative``). Shared, in ``public``; the rows it
#: reads and writes are in the schema the trigger fired in.
PLACE_EVERY_INITIATIVE_FN = """
CREATE OR REPLACE FUNCTION public.fn_place_every_initiative() RETURNS trigger
    LANGUAGE plpgsql AS $place$
BEGIN
    EXECUTE format(
        $q$INSERT INTO %1$I.plugin_placements
               (install_id, initiative_id, created_at, updated_at)
           SELECT p.id, $1, now(), now() FROM %1$I.guild_plugins p
           WHERE p.every_initiative
           ON CONFLICT DO NOTHING$q$,
        TG_TABLE_SCHEMA
    ) USING NEW.id;
    RETURN NULL;
END;
$place$;
"""

PLACE_EVERY_INITIATIVE_TRIGGER = (
    "CREATE OR REPLACE TRIGGER tr_initiatives_place_every_initiative"
    " AFTER INSERT ON initiatives FOR EACH ROW"
    " EXECUTE FUNCTION public.fn_place_every_initiative();"
)


_LEDGER_SECTION = """\
-- ===========================================================================
-- Ledger guild-level tables (app.db.tenancy.LEDGER_TABLES): bookkeeping a
-- system job keeps about a parent row. Read through the parent — the sub-select
-- runs the parent's own SELECT policy, so a row is visible to whoever sees its
-- parent — or by the system engine alone where there is none. Written by the
-- system engine alone.
-- ==========================================================================="""


#: Ledger tables only a trigger writes: table -> the leg AND'ed into the
#: system engine's write. ``credits`` changes only as a spend is recorded
#: (``app.db.credits``).
_LEDGER_TRIGGER_WRITTEN: dict[str, str] = {
    "credits": "pg_trigger_depth() > 0",
}


def _ledger_block(table: str, parent: tuple[str, str] | None) -> str:
    """RLS for a ledger table: read through its parent, or by the system engine
    alone where it has none; written by the system engine."""
    read = (
        IN_POLICY.system
        if parent is None
        else f"({IN_POLICY.system} OR EXISTS (SELECT 1 FROM {parent[0]}"
        f" WHERE {parent[0]}.id = {table}.{parent[1]}))"
    )
    write = IN_POLICY.system
    if table in _LEDGER_TRIGGER_WRITTEN:
        write = f"({write} AND {_LEDGER_TRIGGER_WRITTEN[table]})"
    return "\n".join(
        [
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;",
            f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;",
            *_policies(table, "ledger", read, write),
        ]
    )


_PLUGIN_SECTION = """\
-- ===========================================================================
-- An installed plug-in's scopes, on the tables no tool's gate answers for
-- (app.db.plugin_rls.PLUGIN_TABLE_ACCESS). RESTRICTIVE, so each AND-combines with
-- the table's own policies, and each opens with the install id: a request a
-- person makes carries none and passes in one comparison, once per statement.
--
-- One policy per command, because reading and writing ask different scopes:
-- SELECT asks the resource's read scope, INSERT/UPDATE/DELETE its write scope
-- (nothing, for a resource no scope writes). An install reads the initiatives
-- it is placed in whatever its scopes, since its own standing and the
-- lifecycle checks on its writes read them. An install sees and changes its
-- own event subscriptions and no one else's, and the stored files of the
-- initiatives it is placed in. The change log and the search
-- index are written by triggers, and an install writes them only there; it
-- reads a search entry with the read scope of the entry's kind and of the tool
-- governing it, and a narrowed token reads no entry of a tool that belongs to
-- no initiative, as on the tables the entries describe. The
-- grants an install's request writes are the owner row naming it (the
-- member, for a member token), written by the trigger on the resource it
-- creates (for a contact outside any initiative, the community contacts
-- plug-in's owner row and the share with every member, as the standing names
-- that install, where a member token's member holds community_contacts), and, with sharing:write and the tool's write scope, the read and
-- write shares of a resource it holds write on. Reactions and recent views
-- are refused. A member token also reads
-- the member's own roster rows and the roles they name, and its own install's
-- consent rows, which its standing reads; it writes no consent.
-- ==========================================================================="""

_PLUGIN_POLICY_PREFIX = "plugin_scope"

_IID = IN_POLICY.install_id


def _plugin_placed_initiatives() -> str:
    """The initiatives the install is placed in, narrowed like its token."""
    scope = IN_POLICY.scope
    return (
        "(SELECT p.initiative_id FROM plugin_placements p"
        f" WHERE p.install_id = {_IID}"
        f" AND ({scope} IS NULL OR p.initiative_id = {scope}))"
    )


#: The member a member token acts for, read back from the routing. Empty for
#: an installation token, which then matches no row.
_PLUGIN_MEMBER = gucs.USER_ID.once

#: The owner row on a tool's resource an installed plug-in creates, written by
#: ``public.fn_install_owns_what_it_creates`` and never by the request itself.
#: It names the install, or, for a member token, the member it acts for.
_PLUGIN_CREATED_OWNER_ROW = (
    "(pg_trigger_depth() > 0"
    f" AND level = '{ResourceAccessLevel.owner.value}'"
    " AND role_id IS NULL"
    " AND NOT all_initiative_members"
    f" AND ((plugin_install_id = {_IID} AND user_id IS NULL AND {_PLUGIN_MEMBER} IS NULL)"
    f" OR (user_id = {_PLUGIN_MEMBER} AND plugin_install_id IS NULL)))"
)

#: The rows on a contact an installed plug-in creates outside any initiative,
#: written by the same trigger: the owner row naming the community contacts
#: plug-in's install, as the request's standing names it, and the share with
#: every member to read, for a plug-in that may write the community's contacts
#: (a member token's member holds the ``community_contacts`` surface, as a
#: person making one does).
_PLUGIN_CREATED_COMMUNITY_CONTACT_ROW = (
    "(pg_trigger_depth() > 0"
    f" AND resource_type = '{Tool.contact.value}'"
    f" AND {IN_POLICY.unnarrowed_install(AdminSurface.community_contacts)}"
    " AND initiative_id IS NULL"
    " AND role_id IS NULL"
    " AND user_id IS NULL"
    f" AND ((level = '{ResourceAccessLevel.owner.value}'"
    " AND NOT all_initiative_members"
    f" AND plugin_install_id = {gucs.COMMUNITY_CONTACTS_INSTALL})"
    f" OR (level = '{ResourceAccessLevel.read.value}'"
    " AND all_initiative_members AND plugin_install_id IS NULL)))"
)


def _grant_tool_scope(tools: ToolSet) -> str:
    """The write scope of the tool a grant row is about: the row names its tool
    by kind, and the scope by the tool's plural."""
    arms = " ".join(f"WHEN '{tool.kind}' THEN '{tool.scope}'" for tool in tools)
    return f"(CASE resource_grants.resource_type {arms} END)"


#: The rungs a share gives; owner is held, never shared.
_SHARED_LEVELS = (ResourceAccessLevel.read, ResourceAccessLevel.write)


#: A sharing row an installed plug-in with ``sharing:write`` changes, as a person
#: with its rung changes one: it holds the scope and the tool's write scope,
#: and the rung that lets a person share (``resource_shares``). The row
#: shares with a person, a role or all initiative members at read or write;
#: owner rows and plug-in grants are not a share.
def _plugin_share_row(tools: ToolSet) -> str:
    return (
        f"('{PluginScopeResource.sharing.value}' = ANY ({IN_POLICY.field('install_write')})"
        f" AND COALESCE({_grant_tool_scope(tools)}"
        f" = ANY ({IN_POLICY.field('install_write')}), false)"
        f" AND level IN ({sql_values(level.value for level in _SHARED_LEVELS)})"
        " AND plugin_install_id IS NULL"
        " AND resource_shares(resource_grants.resource_type, resource_grants.resource_id,"
        f" {_PLUGIN_MEMBER}, resource_grants.initiative_id, {STANDING}))"
    )


#: What an installed plug-in's request writes on ``resource_grants``: the owner
#: row on what it creates (and a community contact's two rows), and, with
#: ``sharing:write``, the sharing rows of a resource it may share
#: (:func:`_plugin_share_row`). A share is rewritten by deleting and inserting
#: rows, so an install updates none.
def _plugin_grant_writes(tools: ToolSet) -> dict[str, str]:
    share = _plugin_share_row(tools)
    return {
        "INSERT": (
            f"({_IID} IS NULL OR {_PLUGIN_CREATED_OWNER_ROW}"
            f" OR {_PLUGIN_CREATED_COMMUNITY_CONTACT_ROW} OR {share})"
        ),
        "UPDATE": plugin_refused(IN_POLICY),
        "DELETE": f"({_IID} IS NULL OR {share})",
    }


#: What a member token's standing reads of the member's own place in their
#: initiatives, whatever its scopes: their roster rows, and the roles those
#: rows name. Read beside the resource's scope, never instead of the row's own
#: policies.
_PLUGIN_MEMBER_OWN_READ: dict[str, str] = {
    "initiative_members": f"initiative_members.user_id = {_PLUGIN_MEMBER}",
    "initiative_roles": (
        "initiative_roles.id IN (SELECT im.role_id FROM initiative_members im"
        f" WHERE im.user_id = {_PLUGIN_MEMBER})"
    ),
}

#: A member's answers to the plug-ins asking to act as them. A member token's
#: standing reads the one for its own install and purpose; nothing a plug-in
#: sends reads or writes the table otherwise.
_PLUGIN_CONSENT_READ = f"({_IID} IS NULL OR plugin_member_consents.install_id = {_IID})"


def _plugin_search_read(tools: ToolSet) -> str:
    """What an installed plug-in asks to read one search entry.

    The read scope of the entry's kind (``SEARCH_ENTRY_READ_SCOPE``), and of
    the tool governing it where it names one, which is what the table the
    entry describes asks. A folder's entry is read as the folder is, whose own
    policies ask the scope of its tool. A token narrowed to one initiative reads no entry of
    a tool's content that belongs to no initiative; the guild's tags stay
    readable to it, as the tags table is. The table's own policies still ask
    placement, the tool's switch, the role and sharing, as they do of a person.
    """
    held = IN_POLICY.field("install_read")
    kinds = " ".join(
        f"WHEN '{kind}' THEN '{resource.value}'"
        for kind, resource in sorted(
            SEARCH_ENTRY_READ_SCOPE.items(), key=lambda item: item[0]
        )
    )
    scopes = " ".join(f"WHEN '{tool.kind}' THEN '{tool.scope}'" for tool in tools)
    folder = SearchEntityType.folder.value
    return (
        f"((COALESCE((CASE search_entries.entity_type {kinds} END) = ANY ({held}), false)"
        f" OR (search_entries.entity_type = '{folder}' AND EXISTS (SELECT 1"
        " FROM folders f WHERE f.id = search_entries.entity_id)))"
        " AND (search_entries.dac_tool IS NULL"
        f" OR COALESCE((CASE search_entries.dac_tool {scopes} END) = ANY ({held}), false))"
        f" AND ({IN_POLICY.scope} IS NULL OR search_entries.dac_tool IS NULL"
        " OR search_entries.initiative_id IS NOT NULL))"
    )


def _entity_tool_scope(table: str, tools: ToolSet, column: str = "entity_type") -> str:
    """The scope resource of the tool that governs the thing a ``table`` row
    names by its kind in ``column`` — a task's is ``projects`` — read
    from one constant map, which parses far smaller than a branch per kind;
    a kind that is no tool or nothing inside one reads as ``NULL``."""
    inside = {kind.value: tool for tool in tools for kind in tool.children}
    resources = json.dumps(
        {
            **{tool.kind: tool.scope for tool in tools},
            **{kind.value: inside[kind.value].scope for kind in tools.child_kinds},
        },
        separators=(",", ":"),
    )
    return f"(CAST('{resources}' AS jsonb) ->> {table}.{column}::text)"


def _property_values_scope(write: bool, tools: ToolSet) -> str:
    """What an installed plug-in reaches of a property's value, by its
    definition's owner. A value no plug-in owns takes the scope of the tool
    that governs the row it is on, a task's ``projects``. A plug-in's own
    values it reaches on an item with that tool's read scope, for writing
    too, and on the install itself with none; it writes none while the
    community's content is on hold. Another install's values it never
    reaches."""
    held = IN_POLICY.field("install_write" if write else "install_read")
    read = IN_POLICY.field("install_read")
    scope = _entity_tool_scope("property_values", tools)
    hold = f" AND NOT {IN_POLICY.content_hold}" if write else ""
    # The tool's scope is named once: the one a value no plug-in owns is
    # written with, or the read scope an install keeps its own with.
    return (
        f"({_IID} IS NULL OR COALESCE((SELECT (md.install_id IS NULL"
        f" OR md.install_id = {_IID}{hold}) AND ((md.install_id IS NOT NULL"
        f" AND property_values.entity_type = '{INSTALL_PROPERTY_KIND}')"
        f" OR COALESCE({scope} = ANY (CASE WHEN md.install_id IS NULL THEN {held}"
        f" ELSE {read} END), false))"
        " FROM properties md WHERE md.id = property_values.property_id),"
        " false))"
    )


def _tag_values_scope(write: bool, tools: ToolSet) -> str:
    """What an installed plug-in reaches of the tags on things: the tags'
    scope, and the scope of the tool that governs the row a tag is on, a
    task's ``projects``, each at the level the command asks; none of it while
    the community's content is on hold, for a write."""
    held = IN_POLICY.field("install_write" if write else "install_read")
    scope = _entity_tool_scope("tag_values", tools)
    hold = f" AND NOT {IN_POLICY.content_hold}" if write else ""
    return (
        f"({_IID} IS NULL OR ({plugin_scope(PluginScopeResource('tags'), write, IN_POLICY)}"
        f" AND COALESCE({scope} = ANY ({held}), false){hold}))"
    )


def _properties_scope(tools: ToolSet) -> dict[str, str]:
    """What an installed plug-in reaches of the properties. Any tool's read
    scope reads one no plug-in owns, since a value is set with the scope of
    the tool its item belongs to; the tool that owns one writes it with its
    write scope, a collection's with Files' and a form's questions with
    Forms'. An install keeps its own while the community's content is not on
    hold, and never reaches another install's."""
    scopes = ", ".join(f"'{tool.scope}'" for tool in tools)
    read = (
        f"({_IID} IS NULL OR CASE WHEN properties.install_id IS NULL"
        f" THEN {IN_POLICY.field('install_read')} && ARRAY[{scopes}]::text[]"
        f" ELSE properties.install_id = {_IID} END)"
    )
    owners = " ".join(
        f"WHEN properties.owner = '{owner}' THEN {plugin_scope(tool.scope, True, IN_POLICY)}"
        for owner, tool in (
            (owner, tools.by_kind[Tool.file.value if owner == "collection" else owner])
            for owner in tools.property_owners
        )
    )
    forms = plugin_scope(tools.by_kind[Tool.form.value].scope, True, IN_POLICY)
    write = (
        f"(CASE WHEN properties.install_id IS NOT NULL"
        f" THEN ({_IID} IS NULL OR (properties.install_id = {_IID}"
        f" AND NOT {IN_POLICY.content_hold}))"
        f" {owners} ELSE {forms} END)"
    )
    return {"SELECT": read, "INSERT": write, "UPDATE": write, "DELETE": write}


def _plugin_predicates(table: str, tools: ToolSet) -> dict[str, str]:
    """What each command asks of an installed plug-in on ``table``, beside what
    the table's own policies ask. Empty where a tool's gate already asks it."""
    refused = plugin_refused(IN_POLICY)
    if table == "resource_grants":
        return _plugin_grant_writes(tools)
    if table == "plugin_member_consents":
        return {
            "SELECT": _PLUGIN_CONSENT_READ,
            "INSERT": refused,
            "UPDATE": refused,
            "DELETE": refused,
        }
    if table in PLUGIN_REFUSED_TABLES:
        return dict.fromkeys(("SELECT", "INSERT", "UPDATE", "DELETE"), refused)
    if table == "property_values":
        write = _property_values_scope(True, tools)
        return {
            "SELECT": _property_values_scope(False, tools),
            "INSERT": write,
            "UPDATE": write,
            "DELETE": write,
        }
    if table == "properties":
        return _properties_scope(tools)
    if table == "tag_values":
        write = _tag_values_scope(True, tools)
        return {
            "SELECT": _tag_values_scope(False, tools),
            "INSERT": write,
            "UPDATE": write,
            "DELETE": write,
        }
    if table in ("folders", "folder_items"):
        scope = _entity_tool_scope(table, tools, column="tool")
        read, write = (
            f"({_IID} IS NULL OR COALESCE({scope}"
            f" = ANY ({IN_POLICY.field(held)}), false))"
            for held in ("install_read", "install_write")
        )
        return {"SELECT": read, "INSERT": write, "UPDATE": write, "DELETE": write}
    access = plugin_table_access(tools)[table]
    if access.kind is PluginTableKind.subscriptions:
        own = f"({_IID} IS NULL OR plugin_install_id = {_IID})"
        return dict.fromkeys(("SELECT", "INSERT", "UPDATE", "DELETE"), own)
    if access.kind is PluginTableKind.side_effect:
        if table == "uploads":
            # Stored and claimed as a step of saving content, in the
            # initiatives the install is placed in.
            placed = (
                f"({_IID} IS NULL OR uploads.initiative_id IN "
                f"{_plugin_placed_initiatives()})"
            )
            return dict.fromkeys(("SELECT", "INSERT", "UPDATE", "DELETE"), placed)
        if table == "batched_notices":
            # Queued when a plug-in assigns a task; a reaction's line is one
            # person's gesture, which no plug-in reaches.
            own = f"({_IID} IS NULL OR batched_notices.kind <> '{BatchedNoticeKind.reaction.value}')"
            return dict.fromkeys(("SELECT", "INSERT", "UPDATE", "DELETE"), own)
        # The rest are written by a trigger alone.
        by_trigger = f"({_IID} IS NULL OR pg_trigger_depth() > 0)"
        predicates = dict.fromkeys(("SELECT", "INSERT", "UPDATE", "DELETE"), by_trigger)
        if table == "search_entries":
            predicates["SELECT"] = (
                f"({_IID} IS NULL OR pg_trigger_depth() > 0"
                f" OR {_plugin_search_read(tools)})"
            )
        elif table == "tag_uses":
            # Read by the tags' read policy, which a plug-in reads with the
            # tags' scope: a tag on something reads as on nothing where its
            # uses are hidden.
            predicates["SELECT"] = (
                f"({_IID} IS NULL OR pg_trigger_depth() > 0"
                f" OR {plugin_scope('tags', False, IN_POLICY)})"
            )
        elif table == "initiative_pins":
            # A pin is read with the read scope of the tool it names, so a
            # project a plug-in reads says whether it is pinned.
            scope = _entity_tool_scope(table, tools)
            predicates["SELECT"] = (
                f"({_IID} IS NULL OR pg_trigger_depth() > 0 OR COALESCE({scope}"
                f" = ANY ({IN_POLICY.field('install_read')}), false))"
            )
        return predicates
    if governing_walk(table, paths_for(tools)) is not None or access.resource is None:
        return {}
    read = plugin_scope(access.resource, False, IN_POLICY)
    if table == "initiatives":
        read = f"({read} OR initiatives.id IN {_plugin_placed_initiatives()})"
    elif table in _PLUGIN_MEMBER_OWN_READ:
        read = f"({read} OR {_PLUGIN_MEMBER_OWN_READ[table]})"
    write = (
        plugin_scope(access.resource, True, IN_POLICY) if access.writable else refused
    )
    return {"SELECT": read, "INSERT": write, "UPDATE": write, "DELETE": write}


def plugin_policy_tables(tools: ToolSet) -> frozenset[str]:
    """Every table carrying the policies above."""
    return frozenset(
        t
        for t in (
            *plugin_table_access(tools),
            *PLUGIN_REFUSED_TABLES,
            "resource_grants",
            "plugin_member_consents",
        )
        if _plugin_predicates(t, tools)
    )


#: :func:`plugin_policy_tables` of the built-in tools.
PLUGIN_POLICY_TABLES: frozenset[str] = plugin_policy_tables(BUILTIN_TOOLS)


def _plugin_block(table: str, tools: ToolSet) -> str:
    """The installed-plugin policies on one table: RESTRICTIVE, one per command
    it asks something of, and the others dropped wherever an earlier render
    left them."""
    predicates = _plugin_predicates(table, tools)
    lines: list[str] = []
    for suffix, command, clause, _write in _COMMANDS:
        name = f"{_PLUGIN_POLICY_PREFIX}_{suffix}"
        lines.append(f"DROP POLICY IF EXISTS {name} ON {table};")
        pred = predicates.get(command)
        if pred is None:
            continue
        lines.append(f"CREATE POLICY {name} ON {table} AS RESTRICTIVE FOR {command}")
        if clause == "USING-CHECK":
            lines.append(f"  TO {PLUGIN_FLOOR} USING ({pred}) WITH CHECK ({pred});")
        elif clause == "WITH CHECK":
            lines.append(f"  TO {PLUGIN_FLOOR} WITH CHECK ({pred});")
        else:  # USING
            lines.append(f"  TO {PLUGIN_FLOOR} USING ({pred});")
    return "\n".join(lines)


def _open_lines(table: str) -> list[str]:
    """RLS on, with a permissive allow-all: isolation is the schema boundary,
    and the table's RESTRICTIVE policies are what narrow it."""
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;",
        f"DROP POLICY IF EXISTS guild_level_open ON {table};",
        f"CREATE POLICY guild_level_open ON {table} AS PERMISSIVE FOR ALL",
        "  USING (true) WITH CHECK (true);",
    ]


def _guild_level_guard_block(table: str) -> str:
    """RLS for a guild-level soft-delete table (initiatives, tags): a permissive
    allow-all (isolation is the schema boundary, not RLS) plus the RESTRICTIVE
    admin-only-purge guard. NOT an access gate — see _GUILD_LEVEL_SECTION."""
    return "\n".join(
        [
            *_open_lines(table),
            f"DROP POLICY IF EXISTS soft_delete_admin_purge ON {table};",
            f"CREATE POLICY soft_delete_admin_purge ON {table} AS RESTRICTIVE FOR DELETE",
            f"  USING ({_PURGE_GUARD_PREDICATE});",
            *_trash_read_policy(table),
            *_query_trash_policy(table),
        ]
    )


_SHARING_SECTION = """\
-- ===========================================================================
-- Sharing: who may add, change or remove a row in resource_grants.
--
-- These policies are checked in addition to the table's usual initiative
-- check (RESTRICTIVE: both must pass). A grant row may be written when:
--   * the request may share the resource: it is the owner, in its own right
--     rather than through an access grant (resource_shares);
--   * a trigger writes it: the owner row made along with a new resource, or
--     the grants removed when someone leaves an initiative;
--   * it is an owner row giving an unowned resource back to the person who
--     wrote it (resource_reclaimable).
-- ==========================================================================="""

#: The request may share the resource, or a trigger is writing the row.
_SHARES_ROW = (
    "(pg_trigger_depth() > 0 OR resource_shares(resource_grants.resource_type,"
    f" resource_grants.resource_id, {_PLUGIN_MEMBER}, resource_grants.initiative_id,"
    f" {STANDING}))"
)
#: An owner row naming the author of a resource that has no owner.
_RECLAIMS_ROW = (
    f"(level = '{ResourceAccessLevel.owner.value}' AND user_id IS NOT NULL"
    " AND resource_reclaimable(resource_grants.resource_type,"
    " resource_grants.resource_id, user_id))"
)


_SHARE_REQUESTS_SECTION = """\
-- ===========================================================================
-- Share requests: a person asks for a resource, whoever may share it answers.
--
-- RESTRICTIVE, in addition to the table's initiative check:
--   * a request is read by the person who made it and whoever may share its
--     resource (resource_shares);
--   * one is made by the person it names, pending and unanswered, for a
--     resource in its initiative they can read, or know is there without
--     reading it (app.db.presence);
--   * whoever may share the resource answers it;
--   * one goes when its requester leaves (a trigger), or by the system engine.
-- ==========================================================================="""

_REQUEST_SHARES = (
    "resource_shares(share_requests.resource_type, share_requests.resource_id,"
    f" {_PLUGIN_MEMBER}, share_requests.initiative_id, {STANDING})"
)
_REQUEST_READ = (
    f"({IN_POLICY.system} OR share_requests.user_id = {_PLUGIN_MEMBER}"
    f" OR {_REQUEST_SHARES})"
)
_REQUEST_MADE = (
    f"(share_requests.user_id = {_PLUGIN_MEMBER}"
    " AND share_requests.status = 'pending'"
    " AND share_requests.granted_level IS NULL AND share_requests.scope IS NULL"
    " AND share_requests.resolved_at IS NULL AND share_requests.resolved_by IS NULL"
    f" AND ({ENTITY_INITIATIVE_FN}(share_requests.resource_type,"
    " share_requests.resource_id) = share_requests.initiative_id"
    " OR "
    + present_in(
        "share_requests.resource_type",
        "share_requests.resource_id",
        "share_requests.initiative_id",
    )
    + "))"
)
_REQUEST_ANSWERED = f"({IN_POLICY.system} OR {_REQUEST_SHARES})"
#: Somebody leaving takes what they asked for with them (the departure
#: section); nothing else deletes a request but the system engine.
_REQUEST_REMOVED = f"(pg_trigger_depth() > 0 OR {IN_POLICY.system})"


def _share_requests_block() -> str:
    lines: list[str] = []
    for name, command, using, check in (
        ("requests_read", "SELECT", _REQUEST_READ, None),
        ("requests_made", "INSERT", None, _REQUEST_MADE),
        ("requests_answered", "UPDATE", _REQUEST_ANSWERED, _REQUEST_ANSWERED),
        ("requests_removed", "DELETE", _REQUEST_REMOVED, None),
    ):
        lines.append(f"DROP POLICY IF EXISTS {name} ON share_requests;")
        lines.append(
            f"CREATE POLICY {name} ON share_requests AS RESTRICTIVE FOR {command}"
        )
        clauses = []
        if using is not None:
            clauses.append(f"USING ({using})")
        if check is not None:
            clauses.append(f"WITH CHECK ({check})")
        lines.append("  " + " ".join(clauses) + ";")
    return "\n".join(lines)


def _sharing_block() -> str:
    """The share gate on ``resource_grants``, one RESTRICTIVE policy per write
    command."""
    lines = [
        "DROP POLICY IF EXISTS shares_insert ON resource_grants;",
        "CREATE POLICY shares_insert ON resource_grants AS RESTRICTIVE FOR INSERT",
        f"  WITH CHECK ({_SHARES_ROW} OR {_RECLAIMS_ROW});",
        "DROP POLICY IF EXISTS shares_update ON resource_grants;",
        "CREATE POLICY shares_update ON resource_grants AS RESTRICTIVE FOR UPDATE",
        f"  USING ({_SHARES_ROW}) WITH CHECK ({_SHARES_ROW} OR {_RECLAIMS_ROW});",
        "DROP POLICY IF EXISTS shares_delete ON resource_grants;",
        "CREATE POLICY shares_delete ON resource_grants AS RESTRICTIVE FOR DELETE",
        f"  USING ({_SHARES_ROW});",
    ]
    return "\n".join(lines)


_DRAFT_SECTION = """\
-- ===========================================================================
-- Drafts: a post that is not published yet, or a wiki page marked as a draft,
-- can only be read by people who can edit it.
--
-- RESTRICTIVE on SELECT, so it applies on top of the usual read check.
-- Comments, reactions and polls read their post, so they are hidden with it.
-- ==========================================================================="""


#: What makes a row a draft, per table. The draft policies below and the
#: not-found answer in ``app.services.reachability`` both read it.
DRAFTS: dict[str, str] = {
    "posts": "posts.published_at IS NULL",
    "wiki_pages": "wiki_pages.is_draft",
    "form_versions": "form_versions.published_at IS NULL",
}


def _parent_writer(table: str, tool: Tool, parent: str) -> str:
    """Whoever may write the ``tool`` row (in ``parent``) a ``table`` row
    belongs to by its ``<tool>_id``."""
    return (
        f"EXISTS (SELECT 1 FROM {parent} p WHERE p.id = {table}.{tool.value}_id"
        f" AND resource_access('{tool.value}', p.id, {_PLUGIN_MEMBER},"
        f" p.initiative_id, true, {STANDING}))"
    )


#: Who reads a row while it is a draft (:data:`DRAFTS`): whoever may write it,
#: or the tool row it belongs to, under the policy named beside it.
_DRAFT_READERS: dict[str, tuple[str, str]] = {
    "posts": (
        "published_read",
        (
            f"resource_access('post', posts.id, {_PLUGIN_MEMBER},"
            f" posts.initiative_id, true, {STANDING})"
        ),
    ),
    "wiki_pages": ("finished_read", _parent_writer("wiki_pages", Tool.wiki, "wikis")),
    "form_versions": (
        "published_read",
        _parent_writer("form_versions", Tool.form, "forms"),
    ),
}


def _draft_block() -> str:
    return "\n".join(
        line
        for table, (name, reader) in _DRAFT_READERS.items()
        for line in (
            f"DROP POLICY IF EXISTS {name} ON {table};",
            f"CREATE POLICY {name} ON {table} AS RESTRICTIVE FOR SELECT",
            f"  USING (NOT ({DRAFTS[table]}) OR {reader});",
        )
    )


_FORMS_SECTION = """\
-- ===========================================================================
-- Forms: what a version asks, and what each person answered.
--
-- answers_*: a response is changed or cleared by the person who gave it and
--   whoever may write its form, besides the community's admin, a grant and
--   the system engine; it is read by them, by whoever reads the item it is
--   about and by whoever answers the join request it was sent with. It is filed only by the person it names, an
--   import or the system engine. RESTRICTIVE, on top of the form's own gate.
--   Search entries and the change log about a response are reached as the
--   response is (app.db.initiative_rls.OWN_READ_TABLES).
-- tr_form_responses_owner_guard: who answered, which form and version, and
--   what it is about never change; only a writer sends a submitted response
--   back as a draft, and anybody but the respondent may only do that, archive
--   it or bin it.
-- published_read: a form's draft, and so its questions, is read by the
--   form's writers alone.
-- tr_form_versions_published / tr_properties_published: a
--   published version, and the questions it owns, never change again.
-- ==========================================================================="""

#: The person writing, or the system engine.
_RESPONDENT = f"(respondent_id = {_PLUGIN_MEMBER} OR {IN_POLICY.system})"


def _form_writer(row: str) -> str:
    """Whoever may write the form ``row`` names by ``form_id`` (a community
    form's job holders among them), the community's admin, a grant and the
    system engine: what a form's writers read that its other readers do
    not."""
    return (
        f"{IN_POLICY.reaches_everything}"
        f" OR EXISTS (SELECT 1 FROM forms f WHERE f.id = {row}.form_id"
        f" AND resource_access('{Tool.form.value}', f.id, {_PLUGIN_MEMBER},"
        f" f.initiative_id, true, {STANDING}))"
    )


def answers_writer(row: str) -> str:
    """Who changes or clears a response: its respondent and the form's
    writers."""
    return f"({row}.respondent_id = {_PLUGIN_MEMBER} OR {_form_writer(row)})"


def answers_reader(row: str) -> str:
    """Who reads a response, beside its form's own gate: its respondent, the
    form's writers, whoever reads the item it is about, and whoever answers
    the join request it was sent with."""
    about = (
        f"({row}.subject_kind IS NOT NULL AND entity_access({row}.subject_kind,"
        f" {row}.subject_id, false, false, {STANDING}))"
    )
    # The request's own read policy decides who reads it: its asker, and
    # whoever answers the initiative's join requests. A request names only its
    # asker's answer to the join form (``fn_join_request_answer``).
    joining = (
        "EXISTS (SELECT 1 FROM initiative_join_requests jr"
        f" WHERE jr.response_id = {row}.id)"
    )
    return f"({answers_writer(row)} OR {about} OR {joining})"


_ANSWERS_OWNER_GUARD_FN = f"""
CREATE OR REPLACE FUNCTION public.fn_form_response_owner_guard() RETURNS trigger
    LANGUAGE plpgsql AS $response_owner$
DECLARE
    kept text[] := ARRAY[{", ".join(f"'{c}'" for c in (*LIFECYCLE_COLUMNS, "submitted_at"))}];
    v_reopened boolean;
BEGIN
    IF {IN_POLICY.system} THEN
        RETURN NEW;
    END IF;
    IF (NEW.respondent_id, NEW.form_id, NEW.form_version_id, NEW.subject_kind,
        NEW.subject_id)
       IS DISTINCT FROM (OLD.respondent_id, OLD.form_id, OLD.form_version_id,
                         OLD.subject_kind, OLD.subject_id) THEN
        RAISE EXCEPTION 'a response keeps who gave it' USING ERRCODE = '42501';
    END IF;
    v_reopened := OLD.submitted_at IS NOT NULL AND NEW.submitted_at IS NULL;
    IF v_reopened AND NOT ({_form_writer("NEW")}) THEN
        RAISE EXCEPTION 'only a writer sends a response back' USING ERRCODE = '42501';
    END IF;
    IF OLD.respondent_id = {gucs.USER_ID.once}
       OR ((to_jsonb(NEW) - kept) IS NOT DISTINCT FROM (to_jsonb(OLD) - kept)
           AND (v_reopened
                OR NEW.submitted_at IS NOT DISTINCT FROM OLD.submitted_at)) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'only its respondent changes a response' USING ERRCODE = '42501';
END;
$response_owner$;
"""


_JOIN_REQUEST_ANSWER_FN = f"""
CREATE OR REPLACE FUNCTION public.fn_join_request_answer() RETURNS trigger
    LANGUAGE plpgsql AS $join_answer$
BEGIN
    IF {IN_POLICY.system} OR ({gucs.IMPORTING}) IS TRUE THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE' AND (
        (NEW.user_id, NEW.initiative_id) IS DISTINCT FROM (OLD.user_id, OLD.initiative_id)
        OR (NEW.response_id IS NOT NULL
            AND NEW.response_id IS DISTINCT FROM OLD.response_id)
    ) THEN
        RAISE EXCEPTION 'a join request keeps who asked and what they answered'
            USING ERRCODE = '42501';
    END IF;
    IF TG_OP = 'INSERT' AND NEW.response_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM form_responses r JOIN initiatives i ON i.id = NEW.initiative_id
         WHERE r.id = NEW.response_id AND r.respondent_id = NEW.user_id
           AND r.form_id = i.join_form_id
    ) THEN
        RAISE EXCEPTION 'a join request carries its asker''s answer to the join form'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END;
$join_answer$;
"""


def _published(version: str) -> str:
    """Whether the form version ``version`` names has been published."""
    return (
        f"EXISTS (SELECT 1 FROM form_versions fv WHERE fv.id = {version}"
        " AND fv.published_at IS NOT NULL)"
    )


#: Changing something a published version holds: the system engine and an
#: import may, as they restore it.
_PUBLISHED_EXEMPT = f"{IN_POLICY.system} OR ({gucs.IMPORTING}) IS TRUE"

_PUBLISHED_VERSION_FN = f"""
CREATE OR REPLACE FUNCTION public.fn_form_version_published() RETURNS trigger
    LANGUAGE plpgsql AS $published$
BEGIN
    IF OLD.published_at IS NULL OR {_PUBLISHED_EXEMPT} THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'a published version does not change' USING ERRCODE = '42501';
END;
$published$;
"""

_PUBLISHED_QUESTION_FN = f"""
CREATE OR REPLACE FUNCTION public.fn_form_question_published() RETURNS trigger
    LANGUAGE plpgsql AS $question$
BEGIN
    IF (NEW.form_version_id IS NULL OR NOT {_published("NEW.form_version_id")})
       AND (TG_OP = 'INSERT' OR OLD.form_version_id IS NULL
            OR NOT {_published("OLD.form_version_id")})
       OR {_PUBLISHED_EXEMPT} THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'a published version does not change' USING ERRCODE = '42501';
END;
$question$;
"""


def _forms_block() -> str:
    reader = answers_reader("form_responses")
    writer = answers_writer("form_responses")
    return "\n".join(
        [
            "DROP POLICY IF EXISTS published_kept ON form_versions;",
            (
                "CREATE POLICY published_kept ON form_versions AS RESTRICTIVE"
                f" FOR DELETE USING (published_at IS NULL OR {_PUBLISHED_EXEMPT});"
            ),
            (
                "CREATE OR REPLACE TRIGGER tr_initiative_join_requests_answer"
                " BEFORE INSERT OR UPDATE OF user_id, initiative_id, response_id"
                " ON initiative_join_requests FOR EACH ROW"
                " EXECUTE FUNCTION public.fn_join_request_answer();"
            ),
            *_policies(
                "form_responses",
                "answers",
                reader,
                writer,
                # On a published version of its own form.
                insert=(
                    f"(({_RESPONDENT} AND EXISTS (SELECT 1 FROM form_versions fv"
                    " WHERE fv.id = form_responses.form_version_id"
                    " AND fv.form_id = form_responses.form_id"
                    " AND fv.published_at IS NOT NULL))"
                    f" OR ({gucs.IMPORTING}) IS TRUE)"
                ),
                restrictive=True,
            ),
            (
                "CREATE OR REPLACE TRIGGER tr_form_responses_owner_guard"
                " BEFORE UPDATE ON form_responses FOR EACH ROW"
                " EXECUTE FUNCTION public.fn_form_response_owner_guard();"
            ),
            (
                "CREATE OR REPLACE TRIGGER tr_form_versions_published"
                " BEFORE UPDATE ON form_versions FOR EACH ROW"
                " EXECUTE FUNCTION public.fn_form_version_published();"
            ),
            # Only a question a version owns, before or after, is checked.
            (
                "CREATE OR REPLACE TRIGGER tr_properties_published"
                " BEFORE UPDATE ON properties FOR EACH ROW"
                " WHEN (OLD.form_version_id IS NOT NULL"
                " OR NEW.form_version_id IS NOT NULL)"
                " EXECUTE FUNCTION public.fn_form_question_published();"
            ),
            (
                "CREATE OR REPLACE TRIGGER tr_properties_published_insert"
                " BEFORE INSERT ON properties FOR EACH ROW"
                " WHEN (NEW.form_version_id IS NOT NULL)"
                " EXECUTE FUNCTION public.fn_form_question_published();"
            ),
        ]
    )


_DEFINITIONS_SECTION = """\
-- ===========================================================================
-- A form version's questions (properties naming a form version).
--
-- definition_removal: RESTRICTIVE on DELETE: a question of a published
--   version stays, but for the system engine or an import.
-- ==========================================================================="""


def _sets_up(initiative: str) -> str:
    """Who sets ``initiative`` up: its managers, the community's admin, or the
    system engine."""
    return (
        f"({IN_POLICY.system} OR {IN_POLICY.admin} OR ({IN_POLICY.this_guild}"
        f" AND {initiative} = ANY ({IN_POLICY.field('manager_initiatives')})))"
    )


def _options(row: str) -> str:
    """A tag's options as an array: none, SQL or JSON null, reads as
    empty."""
    return (
        f"(CASE WHEN jsonb_typeof({row}.options) = 'array'"
        f" THEN {row}.options ELSE '[]'::jsonb END)"
    )


def _definitions_block() -> str:
    return "\n".join(
        [
            "DROP POLICY IF EXISTS definition_removal ON properties;",
            (
                "CREATE POLICY definition_removal ON properties AS RESTRICTIVE"
                " FOR DELETE USING (form_version_id IS NULL"
                f" OR NOT {_published('form_version_id')} OR {_PUBLISHED_EXEMPT});"
            ),
        ]
    )


_TAGS_SECTION = """\
-- ===========================================================================
-- Tags (app.models.tenant.tag): the community's, and each initiative's.
--
-- tags_seen: RESTRICTIVE on SELECT. A tag is read by whoever reaches its
--   place (the community: every member; an initiative: whoever reaches it),
--   where it is on something they can read or on nothing yet; the system
--   engine, the community's admin and a live content grant read every one.
--   "On something they can read" is one EXISTS into tag_values, whose own
--   policy reads the thing, looked for first in the reader's own
--   initiatives (tag_values.initiative_id); "on nothing" is tag_uses.
-- tags_placed: RESTRICTIVE on INSERT/UPDATE/DELETE: a tag is written in a
--   place the writer reaches at write level.
-- tr_tags_reshape: an UPDATE by anybody but whoever sets the tag's place up
--   (its initiative's managers, the community's admin, the system engine) may
--   only append options with values the tag doesn't have yet: the options
--   already there come first, exactly as they were, the options stay a list,
--   and every other column (its update time aside) is left as it is. Moving
--   a tag asks the same of its new place. Trashing is an update, so it asks
--   it too. A policy cannot compare the old row with the new one.
-- tag_uses: how many things each tag is on, kept by statement triggers on
--   tag_values and written by them alone; read by everyone, since the policy
--   that reads it is the tags' own.
-- tr_tag_values_initiative: each tag on a thing carries the thing's
--   initiative, as entity_initiative reads it.
-- tag_values_set_up: PERMISSIVE on DELETE, beside the thing's own: whoever
--   sets a tag's place up takes it off things (tag_sets_up), as a tag
--   moving to an initiative comes off what that one does not reach.
-- ==========================================================================="""


def _tags_seen() -> str:
    reaches = (
        f"(tags.initiative_id IS NULL OR initiative_access(tags.initiative_id,"
        f" {gucs.USER_ID}, false, {STANDING}))"
    )
    mine = (
        f"(v.initiative_id IS NULL OR ({IN_POLICY.this_guild}"
        f" AND (v.initiative_id = ANY ({IN_POLICY.field('member_initiatives')})"
        f" OR v.initiative_id = ANY ({IN_POLICY.guest_items}))))"
    )
    return (
        f"({IN_POLICY.reaches_everything} OR ({reaches}"
        " AND (NOT EXISTS (SELECT 1 FROM tag_uses u WHERE u.tag_id = tags.id)"
        f" OR EXISTS (SELECT 1 FROM tag_values v WHERE v.tag_id = tags.id AND {mine}))))"
    )


_TAG_PLACED = (
    f"(tags.initiative_id IS NULL OR initiative_access(tags.initiative_id,"
    f" {gucs.USER_ID}, true, {STANDING}))"
)


def _sets_up_set(initiative: str) -> str:
    """:func:`_sets_up`, false rather than NULL for a community's tag."""
    return f"COALESCE({_sets_up(initiative)}, false)"


_TAG_RESHAPE_FN = f"""
CREATE OR REPLACE FUNCTION public.fn_tag_reshape() RETURNS trigger
    LANGUAGE plpgsql AS $reshape$
DECLARE
    v_old jsonb;
    v_new jsonb;
BEGIN
    IF NEW.initiative_id IS DISTINCT FROM OLD.initiative_id
       AND NOT {_sets_up_set("NEW.initiative_id")} THEN
        RAISE EXCEPTION 'only a manager moves this tag' USING ERRCODE = '42501';
    END IF;
    IF {_sets_up_set("OLD.initiative_id")} THEN
        RETURN NEW;
    END IF;
    v_old := {_options("OLD")};
    v_new := {_options("NEW")};
    IF (to_jsonb(NEW) - 'options' - 'updated_at')
           IS DISTINCT FROM (to_jsonb(OLD) - 'options' - 'updated_at')
       OR v_old IS DISTINCT FROM COALESCE((
              SELECT jsonb_agg(t.o ORDER BY t.n)
              FROM jsonb_array_elements(v_new) WITH ORDINALITY AS t(o, n)
              WHERE t.n <= jsonb_array_length(v_old)
          ), '[]'::jsonb)
       OR jsonb_typeof(NEW.options) NOT IN ('array', 'null')
       OR (SELECT count(DISTINCT o ->> 'value') <> count(*)
           FROM jsonb_array_elements(v_new) o) THEN
        RAISE EXCEPTION 'only a manager reshapes this tag' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END;
$reshape$;
"""

_TAG_USES_FN = """
CREATE OR REPLACE FUNCTION public.fn_tag_uses() RETURNS trigger
    LANGUAGE plpgsql AS $tag_uses$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        EXECUTE format(
            'UPDATE %1$I.tag_uses u SET uses = u.uses - o.n'
            ' FROM (SELECT tag_id, count(*) AS n FROM old_values GROUP BY tag_id) o'
            ' WHERE u.tag_id = o.tag_id', TG_TABLE_SCHEMA);
    END IF;
    IF TG_OP <> 'DELETE' THEN
        EXECUTE format(
            'INSERT INTO %1$I.tag_uses AS u (tag_id, uses)'
            ' SELECT tag_id, count(*) FROM new_values GROUP BY tag_id'
            ' ON CONFLICT (tag_id) DO UPDATE SET uses = u.uses + EXCLUDED.uses',
            TG_TABLE_SCHEMA);
    END IF;
    IF TG_OP <> 'INSERT' THEN
        EXECUTE format(
            'DELETE FROM %1$I.tag_uses WHERE uses <= 0'
            ' AND tag_id IN (SELECT tag_id FROM old_values)', TG_TABLE_SCHEMA);
    END IF;
    RETURN NULL;
END;
$tag_uses$;
"""

_TAG_VALUE_INITIATIVE_FN = f"""
CREATE OR REPLACE FUNCTION public.fn_tag_value_initiative() RETURNS trigger
    LANGUAGE plpgsql AS $tag_value_initiative$
BEGIN
    NEW.initiative_id := {ENTITY_INITIATIVE_FN}(NEW.entity_type, NEW.entity_id);
    RETURN NEW;
END;
$tag_value_initiative$;
"""

#: tag_uses is written by the trigger on tag_values alone.
_TAG_USES_WRITE = "pg_trigger_depth() > 0"


_TAG_SETS_UP_FN = f"""
CREATE OR REPLACE FUNCTION tag_sets_up(p_tag_id integer) RETURNS boolean
    LANGUAGE plpgsql STABLE
    AS $tag_sets_up$
BEGIN
    RETURN EXISTS (
        SELECT 1 FROM tags t WHERE t.id = p_tag_id
        AND {_sets_up_set("t.initiative_id")}
    );
END;
$tag_sets_up$;
"""


def _tags_block() -> str:
    lines = [
        _TAG_SETS_UP_FN,
        # Whoever sets a tag's place up takes it off things, as removing a
        # field's values once did, whoever may edit them.
        "DROP POLICY IF EXISTS tag_values_set_up ON tag_values;",
        (
            "CREATE POLICY tag_values_set_up ON tag_values AS PERMISSIVE FOR DELETE"
            " USING (tag_sets_up(tag_id));"
        ),
        "DROP POLICY IF EXISTS tags_seen ON tags;",
        f"CREATE POLICY tags_seen ON tags AS RESTRICTIVE FOR SELECT USING ({_tags_seen()});",
        *_policies("tags", "tags_placed", None, _TAG_PLACED, restrictive=True),
        (
            "CREATE OR REPLACE TRIGGER tr_tags_reshape BEFORE UPDATE ON tags"
            " FOR EACH ROW EXECUTE FUNCTION public.fn_tag_reshape();"
        ),
        "ALTER TABLE tag_uses ENABLE ROW LEVEL SECURITY;",
        "ALTER TABLE tag_uses FORCE ROW LEVEL SECURITY;",
        *_policies("tag_uses", "tag_uses", "true", _TAG_USES_WRITE),
        (
            "CREATE OR REPLACE TRIGGER tr_tag_values_initiative"
            " BEFORE INSERT OR UPDATE ON tag_values"
            " FOR EACH ROW EXECUTE FUNCTION public.fn_tag_value_initiative();"
        ),
    ]
    for event, referencing in (
        ("INSERT", "NEW TABLE AS new_values"),
        ("UPDATE", "OLD TABLE AS old_values NEW TABLE AS new_values"),
        ("DELETE", "OLD TABLE AS old_values"),
    ):
        lines.append(
            f"CREATE OR REPLACE TRIGGER tr_tag_values_uses_{event.lower()}"
            f" AFTER {event} ON tag_values REFERENCING {referencing}"
            " FOR EACH STATEMENT EXECUTE FUNCTION public.fn_tag_uses();"
        )
    return "\n".join(lines)


_DEPARTURE_SECTION = """\
-- ===========================================================================
-- Leaving: when someone's initiative membership row is deleted, every grant
-- naming them in that initiative is deleted too, owner rows included, and
-- they are taken off its content: task assignees, event attendees and person
-- fields. Anything they owned there becomes unowned, and a
-- community admin can claim it. A trigger, so this happens however the
-- membership is removed. Leaving the community runs the same function once
-- more for the community's own content (no initiative). What the platform
-- holds keeps them.
--
-- departure_*: while the trigger runs, it may read the departing initiative's
-- rows, and the tables they hang off, and remove or empty the departing
-- person's rows there, whoever removed the membership
-- (app.departing_user, app.departing_initiative).
-- ==========================================================================="""


def _quoted(name: str) -> str:
    """``name`` as an identifier, quoted where Postgres needs it: a tool
    plug-in's field key may be a word SQL reserves."""
    return _DIALECT.identifier_preparer.quote(name)


def _held(table: str, tools: ToolSet) -> str | None:
    """Whether a row ``t`` of ``table`` is held, or is on a row that is. A
    hold stamps everything inside what it holds
    (``app.services.platform.holds``), so the row itself, the row it hangs
    off, or the thing it names by ``(entity_type, entity_id)`` says so."""
    from app.db.holds import holdable_tables

    held = holdable_tables(tools)
    if table in held:
        return "t.held_at IS NOT NULL"
    path = paths_for(tools)[table]
    if path.dac is not None and path.dac.via:
        fk, parent = path.dac.via[0]
        if parent not in held:
            return None
        return (
            f"EXISTS (SELECT 1 FROM %1$I.{parent} h WHERE h.id = t.{fk}"
            " AND h.held_at IS NOT NULL)"
        )
    if "entity_type" not in tools.tables[table].c:
        return None
    arms = " ".join(
        f"WHEN '{kind}' THEN (SELECT h.held_at IS NOT NULL"
        f" FROM %1$I.{parent} h WHERE h.id = t.entity_id)"
        for kind, parent in sorted(entity_tables(tools).items())
        if parent in held
    )
    return f"(CASE t.entity_type {arms} END)" if arms else None


def _departs(named: NamedPerson, tools: ToolSet) -> str:
    """One statement of ``member_departs``: take the person off ``named``'s
    rows in the initiative, but not off a held row or one on a held row.
    Outside a trigger (the community's own content, on leaving it), archived
    or trashed content is left as it is, and a ``frozen_kept`` column's
    always is."""
    initiative = initiative_of(
        named.table, "t", qualify="%1$I.", paths=paths_for(tools)
    )
    column = _quoted(named.column)
    if named.clear:
        head = f"UPDATE %1$I.{named.table} t SET {column} = NULL"
        frozen = freeze_leg(named.table, "UPDATE", tools, alias="t")
    else:
        head = f"DELETE FROM %1$I.{named.table} t"
        frozen = freeze_leg(named.table, "DELETE", tools, alias="t")
    kept = "".join(
        f" AND NOT COALESCE({leg}, false)"
        for leg in (named.kept, _held(named.table, tools))
        if leg
    )
    inside = "pg_trigger_depth() > 0 OR "
    if named.frozen_kept:
        # Archived or trashed by its own stamp as well as by what it is under.
        own = own_frozen("t", named.table, tools)
        frozen = " OR ".join(f"({leg})" for leg in (own, frozen) if leg is not None)
        inside = ""
    return (
        f"    EXECUTE format($q${head} WHERE t.{column} = $1"
        f" AND {initiative} IS NOT DISTINCT FROM $2{kept}"
        f" AND ({inside}NOT COALESCE({frozen}, false))$q$,"
        " p_schema) USING p_user_id, p_initiative_id;"
    )


def render_departure_fns(tools: ToolSet) -> str:
    """``member_departs`` and the trigger function that calls it, in the
    community's schema, since what it clears is the community's tools'."""
    grants = (
        "    EXECUTE format($q$DELETE FROM %1$I.resource_grants t"
        " WHERE t.user_id = $1 AND t.initiative_id IS NOT DISTINCT FROM $2"
        " AND (pg_trigger_depth() > 0 OR NOT COALESCE(resource_frozen_for_grant("
        "t.resource_type, t.resource_id, true), false))$q$, p_schema)"
        " USING p_user_id, p_initiative_id;"
    )
    body = "\n".join([grants, *(_departs(n, tools) for n in named_people(tools))])
    return f"""
CREATE OR REPLACE FUNCTION member_departs(
    p_schema text, p_user_id integer, p_initiative_id integer
) RETURNS void LANGUAGE plpgsql AS $member_departs$
BEGIN
{body}
END;
$member_departs$;

CREATE OR REPLACE FUNCTION fn_initiative_departure() RETURNS trigger
    LANGUAGE plpgsql AS $departure$
BEGIN
    PERFORM set_config('{gucs.DEPARTING_USER.name}', OLD.user_id::text, true);
    PERFORM set_config(
        '{gucs.DEPARTING_INITIATIVE.name}', OLD.initiative_id::text, true
    );
    EXECUTE format('SELECT %I.member_departs($1, $2, $3)', TG_TABLE_SCHEMA)
        USING TG_TABLE_SCHEMA, OLD.user_id, OLD.initiative_id;
    PERFORM set_config('{gucs.DEPARTING_USER.name}', '', true);
    PERFORM set_config('{gucs.DEPARTING_INITIATIVE.name}', '', true);
    RETURN NULL;
END;
$departure$;
"""


INITIATIVE_DEPARTURE_TRIGGER = (
    "CREATE OR REPLACE TRIGGER tr_initiative_members_departure"
    " AFTER DELETE ON initiative_members FOR EACH ROW"
    " EXECUTE FUNCTION fn_initiative_departure();"
)


def _departure_initiative(t: str, tools: ToolSet) -> str:
    """The initiative a row of ``t`` belongs to, for its departure legs. Asked
    of :data:`ENTITY_INITIATIVE_FN` where the first hop is a kind, so a read
    of ``t`` does not plan the walk. Either way it reads only up the walk, so
    no table's leg reads a table whose leg reads it back."""
    paths = paths_for(tools)
    kinds = {table: kind for kind, table in entity_tables(tools).items()}
    dac = paths[t].dac
    hops = dac.via if dac is not None else ()
    if hops and hops[0][1] in kinds:
        fk, parent = hops[0]
        return f"{ENTITY_INITIATIVE_FN}('{kinds[parent]}', {t}.{fk})"
    return initiative_of(t, t, paths=paths)


def _departure_tables(tools: ToolSet) -> list[str]:
    """Every table a departure reads to find a named person's rows in the
    initiative: each table that names a person, the tables up its walk, and
    for one that names its item as ``(entity_type, entity_id)``, each item
    kind's table and the tables up that one's."""
    paths = paths_for(tools)
    kinds = entity_tables(tools)
    found: set[str] = set()

    def walk(table: str) -> None:
        found.add(table)
        dac = paths[table].dac
        found.update(parent for _, parent in (dac.via if dac is not None else ()))

    for named in named_people(tools):
        walk(named.table)
        if "entity_type" in tools.tables[named.table].c:
            for kind in tools.content_kinds:
                walk(kinds[kind])
    return sorted(found)


def _departure_policies(tools: ToolSet) -> str:
    """``departure_read`` on every table a departure reads, for the departing
    initiative's rows; ``departure_update`` or ``departure_delete`` on each
    table that names a person, for the departing person's rows there. Each
    is true only while ``fn_initiative_departure`` runs, and the trigger
    depth is asked first, so every other read stops there."""
    by_table: dict[str, list[NamedPerson]] = {}
    for named in named_people(tools):
        by_table.setdefault(named.table, []).append(named)
    lines: list[str] = []
    for t in _departure_tables(tools):
        departing = (
            f"pg_trigger_depth() > 0"
            f" AND {_departure_initiative(t, tools)} = {gucs.DEPARTING_INITIATIVE}"
        )
        lines += [
            f"DROP POLICY IF EXISTS departure_read ON {t};",
            f"DROP POLICY IF EXISTS departure_update ON {t};",
            f"DROP POLICY IF EXISTS departure_delete ON {t};",
            (
                f"CREATE POLICY departure_read ON {t} AS PERMISSIVE FOR SELECT"
                f"  USING ({departing});"
            ),
        ]
        columns = by_table.get(t)
        if not columns:
            continue
        named_them = " OR ".join(
            f"{t}.{_quoted(n.column)} = {gucs.DEPARTING_USER}" for n in columns
        )
        theirs = f"{departing} AND ({named_them})"
        emptied = " OR ".join(f"{_quoted(n.column)} IS NULL" for n in columns)
        lines.append(
            f"CREATE POLICY departure_update ON {t} AS PERMISSIVE FOR UPDATE"
            f"  USING ({theirs})"
            f" WITH CHECK (pg_trigger_depth() > 0 AND ({emptied}));"
            if columns[0].clear
            else f"CREATE POLICY departure_delete ON {t} AS PERMISSIVE FOR DELETE"
            f"  USING ({theirs});"
        )
    return "\n".join(lines)


_FREEZE_SECTION = """\
-- ===========================================================================
-- The lifecycle freeze: the parts that need the old row and the new row
-- together, which a policy never has.
--
-- tr_<t>_frozen_guard: the row is itself archived or trashed.
-- tr_<t>_frozen_ancestor_update: it carries no stamp of its own and hangs off
--   something that is, or is being moved to hang off something that is.
-- Both permit a change to the lifecycle columns and nothing else, so a frozen
-- row can still be unarchived, restored, or given a new purge date. Their WHEN
-- clauses keep an ordinary write on live content from reaching the function.
--
-- tr_<t>_frozen_trashed_ancestor_update: the same rule about coming out
--   unstamped, for a row that can be trashed but never archived. Unstamped
--   inside an archived thing is the only state such a row has, so it is asked
--   about a trashed ancestry alone — otherwise a restore could never put the
--   comments, counters, pictures and events back.
--
-- tr_<t>_frozen_delete / tr_<t>_frozen_ancestor_delete: DELETE has no WITH
-- CHECK, so RLS could only refuse it by returning no rows. A row that carries
-- its own stamp is asked about itself; one that does not is asked about its
-- ancestry, with trashed_ok so a purge cascade — the one delete a trashed row
-- is FOR — runs.
-- ==========================================================================="""


def render_shared_trigger_fns() -> str:
    """The ``public`` functions the triggers in :func:`render_guild_rls_ddl`
    call. Every community's triggers call the same ones, so they are written
    once per boot (``apply_guild_trigger_functions``) rather than with each
    community's row security: two communities brought up to date at once
    would rewrite the same function together, and Postgres refuses one."""
    from app.db.credits import render_credit_fns
    from app.db.holds import held_guard_fn
    from app.db.moderation_log import log_guard_fn, tombstone_guard_fn
    from app.db.pins import PIN_WHAT_IT_CREATES

    return "\n".join(
        [
            render_frozen_guard_fn(),
            render_frozen_parent_guard_fn(),
            render_frozen_ancestor_fn(),
            _STAMP_DELETED_BY_FN,
            *(
                _community_columns_fn(table, function, columns)
                for table, (function, columns, _) in sorted(COMMUNITY_COLUMNS.items())
            ),
            _STAMP_AUTHOR_FN,
            _COMMENT_AUTHOR_GUARD_FN,
            _ANSWER_OWNER_GUARD_FN,
            _APPROVAL_GUARD_FN,
            PLUGIN_CONNECTION_SECRET_FIELDS_FN,
            CUSTOM_ROLE_RUNG_FIXED_FN,
            PLUGIN_SECRET_FIELDS_FN,
            AI_KEY_PRESENT_FN,
            PLACE_EVERY_INITIATIVE_FN,
            render_credit_fns(),
            PIN_WHAT_IT_CREATES,
            _JOIN_REQUEST_ANSWER_FN,
            _ANSWERS_OWNER_GUARD_FN,
            _PUBLISHED_VERSION_FN,
            _PUBLISHED_QUESTION_FN,
            _TAG_RESHAPE_FN,
            _TAG_USES_FN,
            _TAG_VALUE_INITIATIVE_FN,
            held_guard_fn(),
            log_guard_fn(),
            tombstone_guard_fn(),
        ]
    )


def render_guild_rls_ddl(tools: ToolSet) -> str:
    from app.db.community_usage import render_usage_ddl
    from app.db.credits import render_credits_ddl
    from app.db.guest_access import render_guest_rls_ddl
    from app.db.holds import render_holds_ddl
    from app.db.moderation_log import render_moderation_log_ddl
    from app.db.pins import render_pins_ddl
    from app.db.presence import render_presence_policies

    paths = paths_for(tools)
    blocks = [_table_block(t, paths[t], tools) for t in sorted(paths)]
    # Shared, and written before the policies that call it. Re-rendered on every
    # provisioning run from the same registry the policies come from, so a kind
    # added to the graph reaches the gate the moment its entry does.
    out = (
        _HEADER
        + "\n"
        + render_guild_authorization_functions(tools)
        + "\n"
        + render_entity_access_fn(tools)
        + "\n"
        + render_entity_initiative_fn(tools)
        + "\n"
        + render_tag_reaches_fn()
        + "\n"
        + render_item_inside_fn(tools)
        + "\n"
        + render_present_fns()
        + "\n"
        + render_plugin_field_shown_on_fn()
        + "\n"
        + render_value_facet_fn()
        + "\n"
        + render_form_answer_open_fn()
        + "\n"
        + render_content_item_fn(tools)
        + "\n"
        + render_revision_readable_fn(tools)
        + "\n"
        + render_resource_frozen_fn(tools)
        + "\n"
        + render_resource_frozen_for_grant_fn(tools)
        + "\n"
        + "\n\n".join(blocks)
    )
    guards = [
        _guild_level_guard_block(t)
        for t in sorted(_GUILD_LEVEL_PURGE_TABLES - set(MANAGED_TABLES))
    ]
    if guards:
        out += "\n\n" + _GUILD_LEVEL_SECTION + "\n\n" + "\n\n".join(guards)
    managed = [_managed_block(t, e) for t, e in sorted(MANAGED_TABLES.items())]
    managed += [
        _community_columns_block(table, *guard)
        for table, guard in sorted(COMMUNITY_COLUMNS.items())
    ]
    out += "\n\n" + _MANAGED_SECTION + "\n\n" + "\n\n".join(managed)
    own_rows = [_own_row_block(t, c) for t, c in sorted(OWN_ROW_TABLES.items())]
    if own_rows:
        out += "\n\n" + _OWN_ROW_SECTION + "\n\n" + "\n\n".join(own_rows)
    private = [_private_row_block(t, c) for t, c in sorted(PRIVATE_ROW_TABLES.items())]
    out += "\n\n" + _PRIVATE_ROW_SECTION + "\n\n" + "\n\n".join(private)
    out += "\n\n" + _AUTHORED_SECTION + "\n" + _authored_block(tools)
    credentials = [
        _member_credential_block(t, owner)
        for t, owner in sorted(MEMBER_CREDENTIAL_TABLES.items())
    ]
    credentials += [
        _member_secret_block(t, parent, column)
        for t, (parent, column) in sorted(MEMBER_SECRET_TABLES.items())
    ]
    out += "\n\n" + _MEMBER_CREDENTIAL_SECTION + "\n\n" + "\n\n".join(credentials)
    out += "\n" + PLUGIN_CONNECTION_SECRET_FIELDS_TRIGGER
    seats = [_seat_block(t) for t in sorted(SEAT_TABLES)]
    out += "\n\n" + _SEAT_SECTION + "\n\n" + "\n\n".join(seats)
    out += "\n\n" + _CUSTOM_ROLES_SECTION + "\n\n" + _custom_roles_block()
    out += "\n" + PLUGIN_SECRET_FIELDS_TRIGGER
    out += "\n" + AI_KEY_PRESENT_TRIGGER
    out += "\n" + PLACE_EVERY_INITIATIVE_TRIGGER
    ledgers = [_ledger_block(t, p) for t, p in sorted(LEDGER_TABLES.items())]
    out += "\n\n" + _LEDGER_SECTION + "\n\n" + "\n\n".join(ledgers)
    out += "\n\n" + render_credits_ddl()
    out += "\n\n" + render_usage_ddl()
    out += "\n\n" + render_pins_ddl(tools)
    # The sweep timers' marks: open to whatever write arms a timer, so the
    # plug-in policies below are what keep an install to its triggers.
    out += "\n\n" + "\n".join(_open_lines("timer_marks"))
    # After every block above, so each table's RLS is on before its plug-in
    # policies join the ones already there.
    plugin_blocks = [
        _plugin_block(t, tools) for t in sorted(plugin_policy_tables(tools))
    ]
    out += "\n\n" + _PLUGIN_SECTION + "\n\n" + "\n\n".join(plugin_blocks)
    out += "\n\n" + render_guest_rls_ddl(tools)
    out += "\n\n" + render_presence_policies(tools)
    out += "\n\n" + _SHARING_SECTION + "\n\n" + _sharing_block()
    out += "\n\n" + _SHARE_REQUESTS_SECTION + "\n\n" + _share_requests_block()
    out += "\n\n" + _DRAFT_SECTION + "\n\n" + _draft_block()
    out += "\n\n" + _FORMS_SECTION + "\n\n" + _forms_block()
    out += "\n\n" + _DEFINITIONS_SECTION + "\n\n" + _definitions_block()
    out += "\n\n" + _TAGS_SECTION + "\n\n" + _tags_block()
    out += "\n\n" + render_holds_ddl(tools)
    out += "\n\n" + render_moderation_log_ddl()
    out += (
        "\n\n"
        + _DEPARTURE_SECTION
        + "\n"
        + render_departure_fns(tools)
        + "\n"
        + INITIATIVE_DEPARTURE_TRIGGER
        + "\n"
        + _departure_policies(tools)
    )
    guards = [
        f"{frozen_guard_trigger(t, tools)};" for t in sorted(frozen_tables(tools))
    ]
    # What the initiatives' paths reach, and any other table that takes its
    # state from above: an initiative's tags, which sit at the community level.
    inheriting = frozen_tables(tools) - SELF_STAMPED_TABLES
    guards += [
        f"{trigger};"
        for table in sorted(set(paths) | inheriting)
        for trigger in frozen_write_triggers(table, tools)
    ]
    out += "\n\n" + _FREEZE_SECTION + "\n" + "\n".join(guards)
    return out + "\n"


# ============================================================================
# Structure rendering (reflected live from guild_template)
# ============================================================================

_DIALECT = postgresql.dialect()

# The schema the artifact is reflected from: Alembic-maintained guild_template.
# Public because provisioning also re-asserts RLS on it, and the name should
# be stated once.
TEMPLATE_SCHEMA = "guild_template"
_SRC_SCHEMA = TEMPLATE_SCHEMA

# CHECK + FK constraint definitions straight from Postgres (authoritative text).
# The session search_path is set to "<src>, public" before these run, so
# pg_get_constraintdef / pg_get_indexdef / pg_get_triggerdef emit visible names
# UNQUALIFIED — the artifact stays schema-relative.
_CONSTRAINT_SQL = text(
    f"""
    SELECT cl.relname AS tbl, con.conname, con.contype::text AS contype,
           pg_get_constraintdef(con.oid) AS condef,
           tgt.relname AS tgt
    FROM pg_constraint con
    JOIN pg_class cl ON cl.oid = con.conrelid
    JOIN pg_namespace ns ON ns.oid = cl.relnamespace AND ns.nspname = '{_SRC_SCHEMA}'
    LEFT JOIN pg_class tgt ON tgt.oid = con.confrelid
    WHERE con.contype IN ('c', 'f') AND cl.relname = ANY(:t)
    ORDER BY con.contype, cl.relname, con.conname
    """
)


def _build_tables(sync_conn, tables: frozenset[str]) -> list[str]:
    md = MetaData()
    md.reflect(bind=sync_conn, schema=_SRC_SCHEMA, only=lambda n, _m: n in tables)
    rel = MetaData()
    out: list[str] = []
    for name in sorted(tables):
        t = md.tables[f"{_SRC_SCHEMA}.{name}"].to_metadata(rel, schema=None)
        # CHECK + FK come from pg_get_constraintdef below; drop them here so the
        # CREATE TABLE only carries columns + PRIMARY KEY + UNIQUE.
        for con in list(t.constraints):
            if isinstance(con, CheckConstraint):
                t.constraints.discard(con)
        # ``CreateTable`` renders constraints in the order reflection happened to
        # build them, which the catalog does not promise to repeat. That order
        # reaches the provisioning stamp, and the stamp is what decides whether a
        # guild schema is stale — so an unstable one would re-provision every
        # guild on every boot. Restamp it from each constraint's own name, which
        # is fixed. Only visible on a table carrying more than one.
        for order, con in enumerate(
            sorted(t.constraints, key=lambda c: (type(c).__name__, c.name or ""))
        ):
            con._creation_order = order
        for col in t.columns:
            if hasattr(col.type, "create_type"):
                col.type.create_type = False
        out.append(
            str(
                CreateTable(
                    t, if_not_exists=True, include_foreign_key_constraints=[]
                ).compile(dialect=_DIALECT)
            ).strip()
            + ";"
        )
    return out


# Non-constraint indexes from Postgres itself (pg_get_indexdef preserves opclasses
# like jsonb_path_ops, partial-index WHERE, etc. that SQLAlchemy reflection drops).
# The only interpolation below is the _SRC_SCHEMA string literal — no user input
# reaches this module's rendered SQL (scanner: hardcoded_sql_expressions is the
# point; this file IS the DDL renderer).
_INDEX_SQL = text(
    f"""
    SELECT tc.relname AS tbl, pg_get_indexdef(i.indexrelid) AS indexdef
    FROM pg_index i
    JOIN pg_class ic ON ic.oid = i.indexrelid
    JOIN pg_class tc ON tc.oid = i.indrelid
    JOIN pg_namespace n ON n.oid = tc.relnamespace AND n.nspname = '{_SRC_SCHEMA}'
    WHERE tc.relname = ANY(:t)
      AND NOT EXISTS (SELECT 1 FROM pg_constraint con WHERE con.conindid = i.indexrelid)
    ORDER BY tc.relname, ic.relname
    """
)


def _schema_relative_index(indexdef: str) -> str:
    # CREATE [UNIQUE] INDEX name ON <src>.tbl USING ...  ->  schema-relative + idempotent
    indexdef = re.sub(
        r"^CREATE (UNIQUE )?INDEX ", r"CREATE \1INDEX IF NOT EXISTS ", indexdef
    )
    indexdef = indexdef.replace(f" ON {_SRC_SCHEMA}.", " ON ")
    return indexdef + ";"


# The migration-owned triggers (``tr_<t>_set_created_by``, migration 0188). The
# trigger FUNCTIONS are shared in public with no pinned search_path, so under
# search_path=<guild_schema>,public they act on the guild's own rows. Triggers
# the registries render (freeze, capture, search) are not structure and are
# left out by name below — see ``rendered_trigger_names`` — so a template that
# still carries them from an earlier boot contributes nothing of theirs here.
_TRIGGER_SQL = text(
    f"""
    SELECT cl.relname AS tbl, tg.tgname AS name, pg_get_triggerdef(tg.oid) AS triggerdef
    FROM pg_trigger tg
    JOIN pg_class cl ON cl.oid = tg.tgrelid
    JOIN pg_namespace n ON n.oid = cl.relnamespace AND n.nspname = '{_SRC_SCHEMA}'
    WHERE NOT tg.tgisinternal AND cl.relname = ANY(:t)
    ORDER BY cl.relname, tg.tgname
    """
)


def _schema_relative_trigger(triggerdef: str) -> str:
    # CREATE TRIGGER name ... ON <src>.tbl ... EXECUTE FUNCTION fn()  ->
    # schema-relative + idempotent (CREATE OR REPLACE; the function stays shared).
    triggerdef = triggerdef.replace("CREATE TRIGGER ", "CREATE OR REPLACE TRIGGER ")
    triggerdef = triggerdef.replace(f" ON {_SRC_SCHEMA}.", " ON ")
    return triggerdef + ";"


_TRIGGER_NAME_RE = re.compile(r"CREATE (?:OR REPLACE )?(?:CONSTRAINT )?TRIGGER (\w+)")
_CONSTRAINT_NAME_RE = re.compile(r"ADD CONSTRAINT (\w+)")


def _registry_ddl() -> str:
    """Everything the registries render into a guild schema, as one text."""
    from app.db.event_capture import render_guild_capture_ddl
    from app.db.registry_checks import render_guild_registry_check_ddl
    from app.db.search_index import render_guild_search_ddl
    from app.db.timers import render_guild_timer_ddl

    return "\n".join(
        (
            render_guild_registry_check_ddl(BUILTIN_TOOLS),
            render_guild_rls_ddl(BUILTIN_TOOLS),
            render_guild_capture_ddl(),
            render_guild_search_ddl(None, BUILTIN_TOOLS),
            render_guild_timer_ddl(),
            render_guild_timer_ddl(operations=True),
        )
    )


def rendered_trigger_names() -> frozenset[str]:
    """Every trigger name the registries render into a guild schema.

    Read off the rendered DDL itself — the freeze triggers in the RLS render,
    the change-capture triggers, the search-index triggers — so the set is
    whatever the renderers currently produce, with no list to keep in step.
    The structure reflection and the clone-fidelity test both use it to tell a
    migration-owned object from a rendered one.
    """
    return frozenset(_TRIGGER_NAME_RE.findall(_registry_ddl()))


def rendered_constraint_names() -> frozenset[str]:
    """Every constraint name the registries render into a guild schema.

    Today those are the CHECKs that follow a registry
    (``app.db.registry_checks``), re-asserted per guild so a value added to the
    registry is admitted everywhere. Read off the rendered DDL, like the
    triggers.
    """
    return frozenset(_CONSTRAINT_NAME_RE.findall(_registry_ddl()))


#: The table a statement acts on: after ``ON`` (a policy, a trigger, a grant),
#: or after ``ALTER TABLE``.
_STATEMENT_TARGET = re.compile(
    r'\bON\s+(?:TABLE\s+)?(?:"?\w+"?\.)?"?(\w+)"?'
    r'|\bALTER TABLE\s+(?:"?\w+"?\.)?"?(\w+)"?'
)
_OPERATIONS_NAME = re.compile(r"\b(" + "|".join(sorted(OPERATIONS_TABLES)) + r")\b")


def is_operations_statement(statement: str) -> bool:
    """Whether ``statement`` acts on one of :data:`OPERATIONS_TABLES`, which
    the operations community's schema alone has. Raises for one that names
    such a table while acting on another: what every community has may not
    depend on them."""
    if not _OPERATIONS_NAME.search(statement):
        return False
    target = _STATEMENT_TARGET.search(statement)
    acts_on = target and (target.group(1) or target.group(2))
    if acts_on not in OPERATIONS_TABLES:
        raise ValueError(
            f"a statement on {acts_on} names an operations table: {statement[:120]}"
        )
    return True


def split_operations(ddl: str) -> tuple[str, str]:
    """``ddl`` in two: what every community's schema applies, and what the
    operations community's applies besides."""
    every: list[str] = []
    operations: list[str] = []
    for statement in split_sql_statements(ddl):
        (operations if is_operations_statement(statement) else every).append(statement)
    return "".join(f"{s};\n" for s in every), "".join(f"{s};\n" for s in operations)


def _guard(conname: str, body: str) -> str:
    # Idempotent ADD CONSTRAINT: skip if a constraint of this name already exists
    # in the current schema (search_path puts the guild schema first).
    return (
        f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint "
        f"WHERE conname = '{conname}' AND connamespace = current_schema()::regnamespace) "
        f"THEN {body}; END IF; END $$;"
    )


async def render_guild_schema_ddl(
    engine: AsyncEngine,
    tables: frozenset[str] = GUILD_SCOPED_TABLES - OPERATIONS_TABLES,
) -> str:
    """Reflect the live ``guild_template`` and return the schema-relative,
    idempotent structure DDL of ``tables`` for provisioning a guild schema:
    by default every community's, and :data:`OPERATIONS_TABLES` for the
    operations community's own."""
    async with engine.connect() as conn:
        # Visible-name resolution: with the template first on the search_path,
        # pg_get_*def emit its tables unqualified (and shared public objects
        # qualified only when shadowed) — keeping the DDL schema-relative.
        await conn.execute(text(f'SET search_path TO "{_SRC_SCHEMA}", public'))
        table_stmts = await conn.run_sync(_build_tables, tables)
        index_rows = (await conn.execute(_INDEX_SQL, {"t": sorted(tables)})).fetchall()
        rows = (await conn.execute(_CONSTRAINT_SQL, {"t": sorted(tables)})).fetchall()
        trigger_rows = (
            await conn.execute(_TRIGGER_SQL, {"t": sorted(tables)})
        ).fetchall()

    rendered = rendered_trigger_names()
    rendered_constraints = rendered_constraint_names()
    indexes = [_schema_relative_index(r.indexdef) for r in index_rows]
    triggers = [
        _schema_relative_trigger(r.triggerdef)
        for r in trigger_rows
        if r.name not in rendered
    ]
    checks, fks = [], []
    for r in rows:
        if r.contype == "c" and r.conname not in rendered_constraints:
            checks.append(
                _guard(
                    r.conname,
                    f'ALTER TABLE "{r.tbl}" ADD CONSTRAINT "{r.conname}" {r.condef}',
                )
            )
        elif r.contype == "f" and r.tgt in GUILD_SCOPED_TABLES:  # intra-schema only
            if r.tgt in OPERATIONS_TABLES and r.tbl not in OPERATIONS_TABLES:
                raise ValueError(
                    f"{r.tbl}.{r.conname} names {r.tgt}, which only the"
                    " operations community's schema has"
                )
            fks.append(
                _guard(
                    r.conname,
                    f'ALTER TABLE "{r.tbl}" ADD CONSTRAINT "{r.conname}" {r.condef}',
                )
            )

    header = (
        "-- RENDERED AT RUNTIME from the live guild_template schema. Schema-relative:\n"
        "-- run with search_path = <guild_schema>, public. Idempotent.\n\n"
    )
    return (
        header
        + "\n".join(table_stmts)
        + "\n\n-- indexes\n"
        + "\n".join(indexes)
        + "\n\n-- CHECK constraints\n"
        + "\n".join(checks)
        + "\n\n-- intra-schema FOREIGN KEYs\n"
        + "\n".join(fks)
        + "\n\n-- migration-owned triggers (functions are shared in public)\n"
        + "\n".join(triggers)
        + "\n"
    )
