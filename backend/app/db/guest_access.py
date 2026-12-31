"""What a guest's request reaches in a community, held by the database.

A guest is a membership with an end and the ``guest`` rung
(``app.models.platform.guild``). Their request is routed into one of the
community's two guest roles, ``guild_<id>_guest`` or, in a ``read_only``
community, ``guild_<id>_guest_ro``. Three things bound it:

* **Grants.** :data:`GUEST_TABLE_ACCESS` is every table in the community's
  schema the role holds anything on. A table it does not name is refused
  outright, whatever a policy says: the community's settings, its plug-ins, AI,
  imports and exports, join requests, webhooks, moderation and intake. In
  ``public`` the role holds only the ``guest_base`` floor
  (``app.db.public_rls``).
* **The community's own policies,** read off the guest's standing. A guest in
  an initiative reaches what their role there reaches. A guest given items one
  at a time passes the initiative gate in those items' initiatives
  (``guest_item_initiatives``), and sharing decides which rows: every tool
  table and its children ask ``resource_access``.
* **Row narrowing for guests,** in :func:`guest_rows`: restrictive policies
  ``TO guest_base``, so they never run for anyone else. They keep a guest to
  the initiatives they reach and the sharing rows that name them, on the
  tables no tool's sharing governs.

``guest_base`` reads a guest's own sharing rows outright
(:data:`GUEST_OWN_GRANTS`): the standing statement computes the item
initiatives from them before any standing exists.
"""

from __future__ import annotations

from enum import Enum

from app.core.tool_set import ToolSet
from app.db import gucs
from app.db.authorization import IN_POLICY
from app.db.initiative_rls import ENTITY_ACCESS_FN, INITIATIVE_PATHS, governing_path

#: The guest floor in ``public``, which both guest roles inherit and the row
#: policies below are granted to.
GUEST_FLOOR = "guest_base"


class GuestAccess(str, Enum):
    #: Reads and writes, as the table's policies allow.
    write = "write"
    #: Reads only.
    read = "read"
    #: Written as a step of a write the guest makes (a trigger), never read.
    insert = "insert"


#: Tables a tool governs that are not a guest's to touch: the reminder
#: scheduler's own record, and operations intake, which the community's staff
#: runs.
_NOT_GUEST_SURFACE: frozenset[str] = frozenset(
    {
        "event_reminder_dispatches",
        "intake_bindings",
        "intake_cases",
        "idea_votes",
    }
)

#: The tables a guest reaches whose read answers to no sharing, by name, and
#: those read narrower than :func:`_derive` gives them.
_NAMED: dict[str, GuestAccess] = {
    # The sweep timers a guest's writes arm (public.arm_timer reads the mark
    # before it writes one).
    "timer_marks": GuestAccess.write,
    # How they show the lists they reach.
    "view_preferences": GuestAccess.write,
    # Asking to edit what was shared with them, and reading their own asks.
    "share_requests": GuestAccess.write,
    # How widely what they reach was engaged with, read beside it; the hourly
    # pass writes it.
    "engagement_levels": GuestAccess.read,
    "property_values": GuestAccess.write,
    "tag_values": GuestAccess.write,
    # Written by the trigger on tag_values, as a guest tags what it edits.
    "tag_uses": GuestAccess.write,
    "properties": GuestAccess.read,
    # Read beside a task, and refused to a guest row by row (guest_rows).
    "intake_cases": GuestAccess.read,
    # The files content shows, stored and claimed as a step of saving it.
    "uploads": GuestAccess.write,
    # The search index, kept by the refresh trigger on what they write.
    "search_entries": GuestAccess.write,
    # The change log, written by the capture trigger on what they write.
    "event_outbox": GuestAccess.insert,
    # History, read where they edit (the table's policies decide), and kept
    # by the capture trigger on what they write.
    "revisions": GuestAccess.write,
    # The collections the files given to them are in, seen through those files.
    "collections": GuestAccess.read,
    "collection_files": GuestAccess.read,
    # The folders of the initiatives they are in.
    "folders": GuestAccess.write,
    "folder_items": GuestAccess.write,
    # How the pages they open are laid out, and the fields each requires of
    # what they add there.
    "tool_layouts": GuestAccess.read,
    # What they are in, and the vocabulary items are labelled with.
    "initiatives": GuestAccess.read,
    "initiative_members": GuestAccess.read,
    "initiative_roles": GuestAccess.read,
    "initiative_rules": GuestAccess.read,
    "tags": GuestAccess.read,
    # Their own custom role, which the standing reads (and never applies on
    # the guest rung).
    "custom_role_members": GuestAccess.read,
    "custom_roles": GuestAccess.read,
    "custom_role_plugin_permissions": GuestAccess.read,
}


def _answers_to_sharing(table: str) -> bool:
    """Whether sharing decides which of ``table``'s rows a reader sees: one
    tool's sharing governs them, or the read asks :data:`ENTITY_ACCESS_FN` of
    the thing a row names, which looks that thing up in its own table, under
    that table's policies, sharing and a guest's narrowing included."""
    return governing_path(
        table
    ) is not None or f"{ENTITY_ACCESS_FN}(" in INITIATIVE_PATHS[table].predicate(
        table, False
    )


def _derive() -> dict[str, GuestAccess]:
    access = {
        table: GuestAccess.write
        for table in INITIATIVE_PATHS
        if table not in _NOT_GUEST_SURFACE and _answers_to_sharing(table)
    }
    access.update(_NAMED)
    # The sharing rows. Read as narrowed below; written only as the owner row
    # the tool table's trigger adds when a guest makes something.
    access["resource_grants"] = GuestAccess.read
    return access


GUEST_TABLE_ACCESS: dict[str, GuestAccess] = _derive()

#: Written beside a read grant: the owner row on what a guest makes.
GUEST_TRIGGER_INSERTS: frozenset[str] = frozenset({"resource_grants"})

#: Columns the policies on those tables read while deciding a guest's
#: statement, in a branch a guest never takes. A statement's
#: plan is checked against every column its policies name, including those in
#: a branch it never takes, so they are granted for the policy to be planned.
GUEST_POLICY_READS: dict[str, tuple[str, ...]] = {
    "plugin_placements": ("install_id", "initiative_id"),
    # A form response's read policy asks whether a join request names it.
    "initiative_join_requests": ("response_id",),
}

_P = IN_POLICY
_UID = gucs.USER_ID.once
_MEMBER_OF = _P.field("member_initiatives")
#: The initiatives a guest is in, read from their own roster rows rather than
#: the standing, which the standing statement is still computing when it
#: reads these tables.
_IN_INITIATIVES = (
    f"(SELECT im.initiative_id FROM initiative_members im WHERE im.user_id = {_UID})"
)
#: The initiatives of the items shared with a guest by name, read from their
#: own sharing rows for the same reason.
_ITEM_INITIATIVES = (
    f"(SELECT g.initiative_id FROM resource_grants g WHERE g.user_id = {_UID})"
)


def guest_rows(tools: ToolSet) -> dict[str, str]:
    """The rows of each table a guest reaches, as SQL over that table. Read
    narrowing only: what a guest may write is the table's own policies'."""
    # Each tool's switch key in an initiative (its row with no role and no
    # install).
    switch_keys = ", ".join(f"'{tool.view_permission}'" for tool in tools)
    return {
        # The initiatives they are in, and those of the items shared with them.
        "initiatives": (
            f"(initiatives.id IN {_IN_INITIATIVES}"
            f" OR initiatives.id IN {_ITEM_INITIATIVES})"
        ),
        # The rosters and roles of the initiatives they are in, and nothing of an
        # initiative they reach only through items.
        "initiative_members": (
            f"(initiative_members.user_id = {_UID}"
            f" OR initiative_members.initiative_id = ANY ({_MEMBER_OF}))"
        ),
        "initiative_roles": f"(initiative_roles.initiative_id IN {_IN_INITIATIVES})",
        # The community's own rows say what every initiative is held to, which a
        # guest's standing reads too; and in the initiatives of the items shared
        # with them, only which tools are switched on.
        "initiative_rules": (
            f"(initiative_rules.initiative_id IN {_IN_INITIATIVES}"
            " OR initiative_rules.initiative_id IS NULL"
            " OR (initiative_rules.initiative_role_id IS NULL"
            " AND initiative_rules.install_id IS NULL"
            f" AND initiative_rules.key IN ({switch_keys})"
            f" AND initiative_rules.initiative_id IN {_ITEM_INITIATIVES}))"
        ),
        # Their own custom role, if one was given: not who else holds what.
        "custom_role_members": f"custom_role_members.user_id = {_UID}",
        "custom_roles": (
            "custom_roles.id IN (SELECT cm.role_id FROM custom_role_members cm"
            f" WHERE cm.user_id = {_UID})"
        ),
        "custom_role_plugin_permissions": (
            "custom_role_plugin_permissions.role_id IN (SELECT cm.role_id"
            f" FROM custom_role_members cm WHERE cm.user_id = {_UID})"
        ),
        # Only the sharing rows that reach them: not who else something is
        # shared with.
        "resource_grants": (
            f"(resource_grants.user_id = {_UID}"
            f" OR resource_grants.role_id = ANY ({_P.field('member_role_ids')})"
            " OR (resource_grants.all_initiative_members"
            f" AND resource_grants.initiative_id = ANY ({_MEMBER_OF})))"
        ),
        # Folders are a member's way around a tool. A guest given one thing sees
        # that thing, and not where it is kept.
        "folders": f"folders.initiative_id = ANY ({_MEMBER_OF})",
        "folder_items": f"folder_items.initiative_id = ANY ({_MEMBER_OF})",
        # The tags of the initiatives they are in. Of the community's, and of an
        # initiative they reach only through items, those on something they can
        # read and those on nothing.
        "tags": (
            f"(tags.initiative_id = ANY ({_MEMBER_OF})"
            " OR NOT EXISTS (SELECT 1 FROM tag_uses u WHERE u.tag_id = tags.id)"
            " OR EXISTS (SELECT 1 FROM tag_values v WHERE v.tag_id = tags.id"
            " AND (v.initiative_id IS NULL"
            f" OR v.initiative_id = ANY ({_MEMBER_OF})"
            f" OR v.initiative_id = ANY ({_P.guest_items}))))"
        ),
        # The layouts of the initiatives they are in, and those of an item shared
        # with them: its own, and its tool's shared page in that initiative.
        "tool_layouts": (
            f"(tool_layouts.initiative_id = ANY ({_MEMBER_OF})"
            f" OR EXISTS (SELECT 1 FROM resource_grants g WHERE g.user_id = {_UID}"
            " AND g.initiative_id = tool_layouts.initiative_id"
            " AND g.resource_type = tool_layouts.tool"
            " AND (tool_layouts.tool_id IS NULL"
            " OR tool_layouts.tool_id = g.resource_id)))"
        ),
        # Operations intake is the community's staff's: a task's case reads as
        # none.
        "intake_cases": "false",
        # Files of the initiatives they reach, as a member of one reads them, and
        # their own; none that belongs to the whole community.
        "uploads": (
            f"((uploads.created_by_kind = 'member' AND uploads.created_by = {_UID})"
            f" OR uploads.initiative_id = ANY ({_MEMBER_OF})"
            f" OR uploads.initiative_id = ANY ({_P.guest_items}))"
        ),
    }


#: A guest reads the sharing rows naming them, whatever the initiative gate
#: says: the standing statement reads them to find the item initiatives.
GUEST_OWN_GRANTS = f"resource_grants.user_id = {_UID}"

GUEST_ROWS_POLICY = "guest_rows"
GUEST_OWN_GRANTS_POLICY = "guest_own_grants"

_GUEST_SECTION = """\
-- ===========================================================================
-- A guest's rows (app.db.guest_access). RESTRICTIVE and TO the guest floor, so
-- they narrow a guest's reads and never run for anyone else; and the one
-- PERMISSIVE read of a guest's own sharing rows.
-- ==========================================================================="""


def render_guest_rls_ddl(tools: ToolSet) -> str:
    """The guest policies, schema-relative, for the community's RLS render."""
    lines = [_GUEST_SECTION]
    for table, rows in sorted(guest_rows(tools).items()):
        lines += [
            f"DROP POLICY IF EXISTS {GUEST_ROWS_POLICY} ON {table};",
            f"CREATE POLICY {GUEST_ROWS_POLICY} ON {table} AS RESTRICTIVE FOR SELECT",
            f"  TO {GUEST_FLOOR} USING ({rows});",
        ]
    lines += [
        f"DROP POLICY IF EXISTS {GUEST_OWN_GRANTS_POLICY} ON resource_grants;",
        f"CREATE POLICY {GUEST_OWN_GRANTS_POLICY} ON resource_grants AS PERMISSIVE",
        f"  FOR SELECT TO {GUEST_FLOOR} USING ({GUEST_OWN_GRANTS});",
    ]
    return "\n".join(lines)


def guest_role_grant_statements(
    schema: str, role: str, *, writes: bool, members: str
) -> list[str]:
    """A guest role's grants, from :data:`GUEST_TABLE_ACCESS`. ``writes`` is
    the full guest role; without it, SELECT only. ``members`` is the quoted
    login roles that may assume it. The role's table grants are cleared first,
    so a re-provision leaves it holding what the registry says now."""
    stmts = [
        f'REVOKE ALL ON ALL TABLES IN SCHEMA "{schema}" FROM "{role}"',
        f'REVOKE ALL ON ALL SEQUENCES IN SCHEMA "{schema}" FROM "{role}"',
        f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"',
    ]
    for table, access in sorted(GUEST_TABLE_ACCESS.items()):
        if access is GuestAccess.insert:
            verbs = "INSERT" if writes else None
        elif access is GuestAccess.write and writes:
            verbs = "SELECT, INSERT, UPDATE, DELETE"
        else:
            verbs = "SELECT"
        if writes and table in GUEST_TRIGGER_INSERTS:
            verbs = f"{verbs}, INSERT"
        if verbs is not None:
            stmts.append(f'GRANT {verbs} ON TABLE "{schema}"."{table}" TO "{role}"')
    for table, columns in sorted(GUEST_POLICY_READS.items()):
        stmts.append(
            f'GRANT SELECT ({", ".join(columns)}) ON TABLE "{schema}"."{table}" TO "{role}"'
        )
    if writes:
        stmts.append(f'GRANT USAGE ON ALL SEQUENCES IN SCHEMA "{schema}" TO "{role}"')
    stmts += [
        f'GRANT {GUEST_FLOOR} TO "{role}"',
        f'GRANT "{role}" TO {members} WITH INHERIT FALSE',
    ]
    return stmts
