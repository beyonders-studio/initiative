"""Which guild tables a plug-in can reach, and under which scope.

One registry, ``PLUGIN_TABLE_ACCESS``, table -> :class:`PluginTableAccess`. What an
plug-in's routed role is granted on a table, and the scope that table's policies
ask of a plug-in, are both read from it. A guild table with no entry is out of
every plug-in's reach.

Most of it is derived:

- a table a tool governs (``initiative_rls.governing_path``) takes that tool's
  scope, so ``tasks`` answers to ``projects`` and ``calendar_events`` to
  ``calendars``;
- the surfaces that span tools, and the read-only structure a plug-in needs to
  address an initiative, are named here.

What is left out on purpose is listed in :data:`_NOT_PLUGIN_SURFACE`: rows that
are one person's own state, and machinery a scheduler or an operator runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from app.core.plugin_scopes import (
    READ_ONLY_RESOURCES,
    PluginScopeResource,
)
from app.core.tool_set import BUILTIN_TOOLS, ToolSet
from app.core.tools import Tool
from app.db import gucs
from app.db.initiative_rls import governing_walk, paths_for
from app.db.search_index import SEARCH_SOURCES
from app.models.platform.guild import AdminSurface

#: The ``public`` floor only ``guild_<id>_plugin`` inherits, and so the role
#: the installed-plugin policies name: a person's request carries no install,
#: and Postgres plans no policy for a role it does not name.
PLUGIN_FLOOR = "plugin_install_base"


class PluginTableKind(str, Enum):
    #: Content a plug-in reads, and writes when its scope allows.
    scoped = "scoped"
    #: Written as a consequence of a scoped write (a trigger, or a service
    #: step), never addressed by a plug-in.
    side_effect = "side_effect"
    #: Event subscriptions: reachable with the read scope of each event's tool,
    #: which is a property of the row rather than of the table.
    subscriptions = "subscriptions"


@dataclass(frozen=True)
class PluginTableAccess:
    kind: PluginTableKind
    #: The scope's resource: a ``PluginScopeResource``, or a tool plug-in's
    #: kind, which names its tool's scopes.
    resource: PluginScopeResource | str | None = None

    @property
    def writable(self) -> bool:
        """Whether a plug-in may ever write this table directly."""
        if self.kind is PluginTableKind.scoped:
            return self.resource not in READ_ONLY_RESOURCES
        return self.kind is PluginTableKind.subscriptions


def _scoped(resource: str) -> PluginTableAccess:
    return PluginTableAccess(PluginTableKind.scoped, PluginScopeResource(resource))


#: Tables a tool governs that are not a plug-in's to touch.
_NOT_PLUGIN_SURFACE: frozenset[str] = frozenset(
    {
        # One person's own state: their ordering, bookmarks, read markers and
        # ballots.
        "post_reads",
        "post_poll_votes",
        # Run by the reminder scheduler.
        "event_reminder_dispatches",
        # How an initiative lays its tools out, which its own managers set.
        "tool_layouts",
        # Operations intake, which the community's own staff runs.
        "intake_bindings",
        "intake_cases",
        "idea_votes",
    }
)

#: Written as a consequence of a scoped write.
_SIDE_EFFECTS: frozenset[str] = frozenset(
    {
        # The change log, written by the capture trigger.
        "event_outbox",
        # History, written by the same trigger.
        "revisions",
        # The search index, written by the refresh trigger.
        "search_entries",
        # Queued when a task is assigned, cleared when it is unassigned. A
        # reaction's line is refused by kind (``guild_ddl._plugin_predicates``).
        "batched_notices",
        # The sweep timers a write arms, read and written by public.arm_timer.
        "timer_marks",
        # The files content shows, stored, copied and claimed as a step of
        # saving that content, by the filenames the saved row shows.
        "uploads",
        # An initiative's pins, written by the trigger that pins a tool as it
        # is made and unpins one moved elsewhere.
        "initiative_pins",
        # How many things each tag is on: read by the tags' read policy, and
        # written by the trigger on tag_values.
        "tag_uses",
    }
)

#: The tables no tool governs that a plug-in reaches, by name.
_NAMED: dict[str, PluginTableAccess] = {
    "comments": _scoped("comments"),
    # Part of Files, with no sharing of their own.
    "collections": _scoped("files"),
    "collection_files": _scoped("files"),
    # A folder, and what is in it, takes the scope of its tool, per row.
    "folders": PluginTableAccess(PluginTableKind.scoped),
    "folder_items": PluginTableAccess(PluginTableKind.scoped),
    "relationships": _scoped("relationships"),
    "tags": _scoped("tags"),
    "initiatives": _scoped("initiatives"),
    "initiative_roles": _scoped("initiatives"),
    # No scope of its own: read with any tool's scope, so a plug-in setting a
    # value on an item can read the definitions it chooses from, written with
    # the scope of the tool that owns it, and an install's own with none
    # (``guild_ddl._properties_scope``).
    "properties": PluginTableAccess(PluginTableKind.scoped),
    # No scope of its own: a value takes the scope of the tool that governs the
    # row it is on, per row, and an install reaches its own on itself with
    # none (``guild_ddl._property_values_scope``).
    "property_values": PluginTableAccess(PluginTableKind.scoped),
    # The tags' scope and the scope of the tool that governs the row a tag is
    # on, per row (``guild_ddl._tag_values_scope``).
    "tag_values": PluginTableAccess(PluginTableKind.scoped),
    "initiative_members": _scoped("members"),
    "webhook_subscriptions": PluginTableAccess(PluginTableKind.subscriptions),
    **{
        table: PluginTableAccess(PluginTableKind.side_effect) for table in _SIDE_EFFECTS
    },
}


def plugin_table_access(tools: ToolSet) -> dict[str, PluginTableAccess]:
    """What an installed plug-in reaches of each table, in a community with
    ``tools``: a table a tool governs takes that tool's scope, a tool
    plug-in's its kind's (``<kind>:read``, ``<kind>:write``)."""
    paths = paths_for(tools)
    access: dict[str, PluginTableAccess] = {}
    for table in paths:
        if table in _NOT_PLUGIN_SURFACE or table in _NAMED:
            continue
        governed = governing_walk(table, paths)
        if governed is not None:
            tool = governed[0]
            access[table] = PluginTableAccess(
                PluginTableKind.scoped,
                tool.scope if tool.installed else PluginScopeResource(tool.scope),
            )
    access.update(_NAMED)
    return access


#: :func:`plugin_table_access` of the built-in tools.
PLUGIN_TABLE_ACCESS: dict[str, PluginTableAccess] = plugin_table_access(BUILTIN_TOOLS)


def _search_entry_read_scopes() -> dict[str, PluginScopeResource]:
    """Each kind the search index holds, and the read scope of the table it is
    indexed from. A kind whose table no plug-in reaches has no entry, and its
    entries are out of every plug-in's reach."""
    scopes: dict[str, PluginScopeResource] = {}
    for table, source in SEARCH_SOURCES.items():
        access = PLUGIN_TABLE_ACCESS.get(table)
        if (
            access is not None
            and access.kind is PluginTableKind.scoped
            and isinstance(access.resource, PluginScopeResource)
        ):
            scopes[source.entity_type] = access.resource
    return scopes


#: The read scope an installed plug-in holds to find a search entry of each kind:
#: the scope of the table the kind is indexed from, so ``task`` answers to
#: ``projects`` and ``tag`` to ``tags``. An entry that names a governing tool
#: also needs that tool's read scope (a comment on a task needs ``projects``
#: beside ``comments``), which the index's policy reads off the row.
SEARCH_ENTRY_READ_SCOPE: dict[str, PluginScopeResource] = _search_entry_read_scopes()

#: Tables no plug-in reaches, whose policies refuse an installed plug-in outright
#: beside the grant it does not hold: a reaction is one person's gesture, a
#: recent view one person's history, a bookmark one person's pick, and an
#: engagement level what many people's history adds up to.
PLUGIN_REFUSED_TABLES: frozenset[str] = frozenset(
    {
        "reactions",
        "personal_items",
        "engagement_levels",
    }
)


#: The trigger function every tool table carries (``tr_<table>_install_owns``,
#: attached with the tool's value as its argument): when a request creates a
#: tool's resource, it writes the one owner row. That row names the person who
#: made it, the install, or, for a member token, the member it acts for. A
#: system job names nobody, and the function writes nothing. A row outside any
#: initiative is community level: a person's is given to the plug-in whose
#: install mounts it by the code that makes it. A contact an installed plug-in
#: makes there goes to the community contacts plug-in's install, which the
#: request's standing names, shared with every member to read, as a person's
#: is. It is refused with no such install, and for a member token whose member
#: does not hold the ``community_contacts`` surface, as that member would be.
#: Shared, in ``public``; the row lands in the schema the trigger fired in.
#: Restated in full by the migration that sets it (20261111_0607).
INSTALL_OWNS_WHAT_IT_CREATES = f"""
CREATE OR REPLACE FUNCTION public.fn_install_owns_what_it_creates() RETURNS trigger
    LANGUAGE plpgsql AS $owns$
DECLARE
    v_install integer := {gucs.INSTALL_ID};
    v_member integer := {gucs.USER_ID};
    v_holder integer := {gucs.COMMUNITY_CONTACTS_INSTALL};
BEGIN
    IF NEW.initiative_id IS NULL THEN
        IF v_install IS NULL OR TG_ARGV[0] <> '{Tool.contact.value}' THEN
            RETURN NULL;
        END IF;
        IF v_member IS NOT NULL
           AND NOT '{AdminSurface.community_contacts.value}' = ANY ({gucs.MEMBER_SURFACES}) THEN
            RAISE EXCEPTION 'the member does not hold the community''s contacts'
                USING ERRCODE = '42501';
        END IF;
        IF v_holder IS NULL THEN
            RAISE EXCEPTION 'no install holds the community''s contacts'
                USING ERRCODE = '42501';
        END IF;
        EXECUTE format(
            'INSERT INTO %I.resource_grants '
            '(resource_type, resource_id, initiative_id, plugin_install_id, level, '
            'all_initiative_members, created_at) '
            'VALUES ($1, $2, NULL, $3, ''owner'', false, now()), '
            '($1, $2, NULL, NULL, ''read'', true, now())',
            TG_TABLE_SCHEMA
        ) USING TG_ARGV[0], NEW.id, v_holder;
        RETURN NULL;
    END IF;
    IF v_install IS NULL AND v_member IS NULL THEN
        RETURN NULL;
    END IF;
    IF v_member IS NULL THEN
        EXECUTE format(
            'INSERT INTO %I.resource_grants '
            '(resource_type, resource_id, initiative_id, plugin_install_id, level, '
            'all_initiative_members, created_at) '
            'VALUES ($1, $2, $3, $4, ''owner'', false, now())',
            TG_TABLE_SCHEMA
        ) USING TG_ARGV[0], NEW.id, NEW.initiative_id, v_install;
    ELSE
        EXECUTE format(
            'INSERT INTO %I.resource_grants '
            '(resource_type, resource_id, initiative_id, user_id, level, '
            'all_initiative_members, created_at) '
            'VALUES ($1, $2, $3, $4, ''owner'', false, now())',
            TG_TABLE_SCHEMA
        ) USING TG_ARGV[0], NEW.id, NEW.initiative_id, v_member;
    END IF;
    RETURN NULL;
END;
$owns$;
"""
