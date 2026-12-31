"""Single source of truth for the initiative-member RLS layer.

Each per-guild CONTENT table that is scoped to initiative membership is declared
exactly once here, in ``INITIATIVE_PATHS`` — mapping the table to *how a row
resolves its initiative* for ``initiative_access(...)``. From that one
declaration we derive:

- ``INITIATIVE_SCOPED_TABLES`` (``app.db.tenancy`` re-exports it and folds it
  into ``GUILD_SCOPED_TABLES``),
- the rendered RLS DDL (``app.db.guild_ddl`` stamps the
  uniform policy boilerplate around each path), and
- change capture: the table emits events, scoped by that same path and naming
  itself, unless ``EVENT_SOURCES`` (below) says otherwise.

So a new initiative-scoped table is added in ONE place — add a path here — and
the classification, the generated policies, and its event stream all follow.
``tenancy_test.py``, ``guild_rls_test.py`` and ``event_readback_test.py``
enforce that nothing drifts.

A tool's item tables are named in its record (``ToolSpec.item_tables``), and
their paths come from that name and the table's foreign key to its parent in
the tool (:func:`item_paths`), read off the models' tables.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from functools import lru_cache

from sqlalchemy import ForeignKey, Table

from app.core.reactions import ReactionTarget
from app.core.relationships import (
    ENDPOINT_KINDS,
    FACETS,
    PERSON,
    SYMMETRIC_TYPES,
    Provenance,
    RelationshipType,
)
from app.core.rules import SURFACE_PLUGINS
from app.core.tool_set import BUILTIN_TOOLS, KEPT_TOOL_SETS, ToolRecord, ToolSet
from app.core.tools import (
    FOLDER_TOOLS,
    INSTALL_PROPERTY_KIND,
    ITEM_KINDS,
    KIND_BY_TABLE,
    LAYOUT_INSTANCE_TABLES,
    OWNED_PROPERTY_TARGETS,
    PROPERTY_TARGETS,
    TAG_TARGETS,
    Tool,
)
from app.db import gucs
from app.db.authorization import (
    IN_POLICY,
    POLICY_SETTINGS_ADMIN,
    STANDING,
    in_body,
    managed_write,
    scope_name,
    seat_write,
    shared_to_read,
    sql_values,
    tool_switched_on,
)
from app.db.blocking import UNSTARTED_WHEN
from app.db.presence import present, present_to_member
from app.db.registry_checks import listed
from app.models.platform.guild import AdminSurface, community_surface
from app.models.tenant.batched_notice import BatchedNoticeKind
from app.models.tenant.comment import CommentAudience

#: The legs a policy reads, off this statement's standing.
_P = IN_POLICY

# A write flag is a Python bool where the render knows the answer, or the name
# of a SQL boolean where it does not — inside a function body, its parameter.
WriteFlag = bool | str

# A path builder takes (table_name, write_flag) and returns the SQL predicate
# (an initiative_access(...) call, possibly wrapped in an EXISTS join) shared by
# the four policies — read uses write=False, write commands use write=True.
PathBuilder = Callable[[str, WriteFlag], str]

# A folded builder takes (table_name, write_flag, share_write_flag) and returns
# ONE predicate answering membership and sharing together — the shape of a
# table whose gate is a function of a (kind, id) pair the row names.
FoldedBuilder = Callable[[str, WriteFlag, WriteFlag], str]

# A row-locator takes a trigger row alias ("NEW"/"OLD") and returns a scalar SQL
# expression yielding that row's initiative id (or NULL).
RowLocator = Callable[[str], str]

# A parents-locator has the same shape and yields a jsonb ARRAY of the
# ADDRESSABLE resources between a row and its initiative, innermost first —
# ``[{"type": "tasks", "id": 4}, {"type": "projects", "id": 7}]`` for a comment
# on a task. Identifiers only, like everything else on this log: a consumer
# reads each one back through the route that already serves it.
ParentsLocator = Callable[[str], str]

#: A row that hangs off nothing but its initiative.
NO_PARENTS = "'[]'::jsonb"


def _sql_bool(flag: WriteFlag) -> str:
    """``true``/``false`` for a decided flag, the expression itself otherwise."""
    if isinstance(flag, str):
        return flag
    return "true" if flag else "false"


def _parent(table: str, id_expr: str) -> str:
    """One ancestor, as the ``{type, id}`` object an event carries."""
    return f"jsonb_build_object('type', '{table}', 'id', {id_expr})"


#: Reads back what ``_parent`` writes. One formatter, one reader, so the drift
#: test can ask a rendered chain which resources it names without a second
#: declaration of the set.
_PARENT_TYPE_RE = re.compile(r"'type', '([a-z0-9_]+)'")


def parent_types(chain_expr: str) -> frozenset[str]:
    """The resource types a rendered parent chain can name."""
    return frozenset(_PARENT_TYPE_RE.findall(chain_expr))


def _no_parents(_row: str) -> str:
    return NO_PARENTS


def _one_parent(table: str, id_expr: str) -> str:
    """A single-hop chain, read off a column the row already carries."""
    return (
        f"(CASE WHEN {id_expr} IS NULL THEN {NO_PARENTS} "
        f"ELSE jsonb_build_array({_parent(table, id_expr)}) END)"
    )


def _parent_chain(frm: str, tie: str, id_expr: str, *hops: tuple[str, str]) -> str:
    """A chain read from ONE intermediate row — the lookup the path already does.

    ``frm``/``tie`` are that path's own join; each hop names an addressable
    table and the column of the joined row yielding its id, so every ancestor
    comes back together and a vanished intermediate yields no chain at all.
    """
    built = ", ".join(_parent(table, column) for table, column in hops)
    return (
        f"COALESCE((SELECT jsonb_build_array({built}) "
        f"FROM {frm} WHERE {tie} = {id_expr}), {NO_PARENTS})"
    )


# A DAC builder has the same shape as a PathBuilder but may answer None, for a
# table no tool's sharing governs — the guild's own vocabulary, an initiative's
# configuration. None renders no leg at all rather than a `true` one.
DacBuilder = Callable[[str, str, WriteFlag], "str | None"]


@dataclass(frozen=True)
class DacPath:
    """How a row names the tool that governs it — gates 3 and 4.

    ``predicate`` renders the tool gate that the table's policies AND onto the
    membership one, or None where no tool governs the table. Both gates come
    from the same declaration and the same join, so a child table asks its
    parent about its role and its sharing once rather than twice.

    ``tool`` and ``via`` are the SAME declaration as data rather than SQL, so
    the app layer can answer "which tool governs a task, and how does a task
    reach it" from the registry the policies are rendered from instead of
    restating it per endpoint.

    ``via`` is the join chain from this table to the governing resource,
    outermost first, as ``(column, table_it_points_at)`` pairs — the column
    belongs to the PREVIOUS table in the walk, starting with this one:

    - ``tasks``      → ``(("project_id", "projects"),)``
    - ``task_tags``  → ``(("task_id", "tasks"), ("project_id", "projects"))``
    - ``projects``   → ``()`` — the row IS the resource

    Naming the table at every hop and not just the column is what lets the
    walk be checked end to end: a renamed intermediate is caught where it is
    declared rather than where something later follows it.

    Both are None/empty for a polymorphic table, whose governing tool is a
    property of the row rather than of the table.
    """

    predicate: DacBuilder
    tool: ToolRecord | None = None
    via: tuple[tuple[str, str], ...] = ()


def tool_present(kind_sql: str, write: bool) -> str:
    """Whether the tool plug-in's tool whose kind ``kind_sql`` (a SQL text
    expression) names is there for this reader to read, or to write: what its
    install's state says, for everyone the system engine is not."""
    kinds = gucs.WRITABLE_TOOLS if write else gucs.OPEN_TOOLS
    return f"({_P.system} OR ({_P.this_guild} AND {kind_sql} = ANY ({kinds.once})))"


def _resource_call(tool: str, resource_id: str, initiative: str, write: bool) -> str:
    """Gate 4 alone, for a row that names its governing tool in a COLUMN.

    The search index is the one: which tool governs an entry differs per row,
    so the tool cannot be rendered into the policy and gate 3 — whose switch is
    a different column per tool — has nothing static to ask. The index is
    derived from content that carries both gates already, and the query that
    reads it applies the tool switches.
    """
    return (
        f"resource_access({tool}, {resource_id}, {gucs.USER_ID}, "
        f"{initiative}, {_sql_bool(write)}, {STANDING})"
    )


def _tool_gate(
    tool: ToolRecord,
    resource_id: str,
    initiative: str,
    command: str,
    write: bool,
    *,
    creating: bool,
) -> str:
    """Gates 3 and 4 for one tool, against one row's initiative.

    Gate 3 is two conditions the schema already holds: the initiative's master
    switch for the tool, and what the reader's role in that initiative permits.
    The switch is a different column per tool, so it renders here where the tool
    is known rather than inside the function.

    ``creating`` is the INSERT of the governed resource itself — that asks for
    the tool's create right, where every other command asks to view it, and it
    asks gate 4 nothing.

    An installed plug-in is asked two more things first: that it holds the tool's
    scope, read for SELECT and write for every other command, and, where its
    token is narrowed to one initiative, that the row belongs to an initiative
    at all. Those and the tool's switch on the initiative read only the row and
    the standing, and are asked as one call (``tool_open``). A tool plug-in's is
    first asked whether its install's state leaves it there at all
    (:func:`tool_present`), which nobody's standing overrides.
    """
    legs: list[str] = []
    if tool.installed:
        legs.append(tool_present(f"'{tool.kind}'", write))
    legs.append(
        f"tool_open('{tool.kind}', '{scope_name(tool.scope)}',"
        f" {_sql_bool(command != 'SELECT')}, {initiative}, {STANDING})"
    )

    key = tool.create_permission if creating else tool.view_permission
    default = "false" if creating else str(tool.spec.on_by_default).lower()
    legs.append(
        f"initiative_role_permits({initiative}, {gucs.USER_ID}, '{key}', {default}, {STANDING})"
    )

    if not creating:
        legs.append(
            f"resource_access('{tool.kind}', {resource_id}, {gucs.USER_ID}, "
            f"{initiative}, {_sql_bool(write)}, {STANDING})"
        )

    return "(" + " AND ".join(legs) + ")"


def _resource_open(tool: ToolRecord) -> Callable[[str], str]:
    """The read rule of ``tool``'s own table whole: its membership and
    :func:`_tool_gate`'s legs at SELECT, as one call (``resource_open``)."""

    def read(t: str) -> str:
        call = (
            f"resource_open('{tool.kind}', '{scope_name(tool.scope)}',"
            f" '{tool.view_permission}', {str(tool.spec.on_by_default).lower()},"
            f" {t}.id, {t}.initiative_id, {gucs.USER_ID}, {STANDING})"
        )
        if tool.installed:
            return f"({tool_present(f"'{tool.kind}'", False)} AND {call})"
        return call

    return read


def _dac_self(tool: ToolRecord | None, *, aliased: bool = False) -> DacPath:
    """The row IS the shared resource, of ``tool``; a table that is no tool's
    renders nothing. ``aliased`` is a caller reaching the table under an alias
    (an entity's arm), where an INSERT is not the resource being made.
    """

    def build(t: str, command: str, w: bool) -> str | None:
        if tool is None:
            return None
        return _tool_gate(
            tool,
            f"{t}.id",
            f"{t}.initiative_id",
            command,
            w,
            # An INSERT is the resource being made only where the table IS the
            # resource. A caller reaching it under an alias asks for something
            # that already exists and answers for itself.
            creating=command == "INSERT" and not aliased,
        )

    return DacPath(predicate=build, tool=tool)


def _dac_via(
    tool: ToolRecord, fk: str, *, parent_pk: str = "id", alias: str = "dac"
) -> DacPath:
    """The row is shared as part of its parent — a task by its project."""
    parent = tool.table.name

    def build(t: str, c: str, w: bool) -> str | None:
        # For a read the membership walk above already reached this parent, and
        # that walk ran the parent's own SELECT policy, which asks this same
        # question. Asking it again would consult ``resource_grants`` a second
        # time per row for the same answer. ``ANSWERED`` rather than nothing,
        # because a polymorphic path composes these arms per target type.
        if c == "SELECT" and parent_answers_for_reads(parent, tool):
            return ANSWERED
        return (
            f"EXISTS (SELECT 1 FROM {parent} {alias} "
            f"WHERE {alias}.{parent_pk} = {t}.{fk} AND "
            + _tool_gate(
                tool,
                f"{alias}.id",
                f"{alias}.initiative_id",
                c,
                w,
                creating=False,
            )
            + ")"
        )

    return DacPath(tool=tool, via=((fk, parent),), predicate=build)


def _dac_two_hop(tool: ToolRecord, mid: str, mid_fk: str, fk: str) -> DacPath:
    """Two hops to the governing resource: ``table.<fk> -> mid ->`` ``tool``'s
    table — a task's tag link by its task's project, an attendee by its
    event's calendar."""
    parent = tool.table.name

    def build(t: str, c: str, w: bool) -> str | None:
        if c == "SELECT" and parent_answers_for_reads(mid, tool):
            return ANSWERED
        return (
            f"EXISTS (SELECT 1 FROM {mid} dmid JOIN {parent} dpar "
            f"ON dpar.id = dmid.{mid_fk} WHERE dmid.id = {t}.{fk} AND "
            + _tool_gate(tool, "dpar.id", "dpar.initiative_id", c, w, creating=False)
            + ")"
        )

    return DacPath(tool=tool, via=((fk, mid), (mid_fk, parent)), predicate=build)


@dataclass(frozen=True)
class InitiativePath:
    """How one table's rows resolve an initiative, rendered two ways.

    ``predicate`` builds the RLS policy body; ``initiative_expr`` builds the
    scalar lookup the change-capture trigger stamps onto an outbox row. Both come
    from the SAME declaration, so a table cannot be gated by one initiative and
    have its events attributed to another. Adding a table still means one entry
    in ``INITIATIVE_PATHS`` — the builders below produce both forms.
    """

    predicate: PathBuilder
    initiative_expr: RowLocator
    #: The addressable resources between a row and its initiative, for the
    #: event the capture trigger writes. Same declaration as the gate above, so
    #: a row cannot be gated through one parent and have its events attributed
    #: through another.
    parents: ParentsLocator = _no_parents
    #: The sharing leg (gate 4), ANDed onto ``predicate`` by the DDL renderer.
    #: Derived by the factories below from the parent a table already declares,
    #: so it is never a second list to keep in step.
    dac: DacPath | None = None
    #: Membership and sharing as ONE call, for a table whose gate is a function
    #: of a (kind, id) pair its row names. The renderer passes both flags here
    #: and renders no separate ``dac`` leg; ``predicate`` is the read form of
    #: the same call.
    folded: FoldedBuilder | None = None
    #: The read rule whole, for a tool's own table: membership and sharing as
    #: one call (:func:`_resource_open`), which the renderer uses alone for
    #: SELECT. ``predicate`` and ``dac`` are the same legs one by one.
    whole_read: Callable[[str], str] | None = None
    #: What a row responding to this one (a comment, an edge end) asks of its
    #: initiative, where that is less than writing the row itself; ``None``
    #: when the two are the same. Read by :func:`_entity_arm`.
    responding: PathBuilder | None = None


#: Types stored once per unordered pair, as a SQL list. A symmetric edge
#: describes neither end, so it has no source for a write rule to key on.
_SYMMETRIC_SQL = ", ".join(f"'{t.value}'" for t in sorted(SYMMETRIC_TYPES))

#: Rows nobody asserted: the save path read them out of a body.
_FROM_CONTENT = f"'{Provenance.content.value}'"

#: The community-administrator leg, for rows that span every initiative in a
#: community, beside the one that admits trusted system maintenance. Both are
#: the same legs the gate functions carry — one definition, in
#: :mod:`app.db.authorization`.
_GUILD_ADMIN = _P.system_or_admin

#: A live PAM window, either level. Used where a leg is about what a guild has
#: switched on rather than about what one person may reach.
_PAM_ANY = _P.pam_any


def _access(initiative_expr: str, write: bool) -> str:
    return f"initiative_access({initiative_expr}, {gucs.USER_ID}, {_sql_bool(write)}, {STANDING})"


def _full_access(initiative_expr: str, write: bool) -> str:
    """Defer to the narrower standing: full access in this initiative.

    ``initiative_full_access`` reads ``app.override_initiatives`` — the
    GUC the request already sets from the reader's roles, and the one
    ``resource_access`` already consults for the sharing override. So a
    table taking this path is reachable by whoever already sees everything in
    the initiative, and by the guild admin, and by nobody else.
    """
    return f"initiative_full_access({initiative_expr}, {_sql_bool(write)}, {STANDING})"


def direct_full_access() -> InitiativePath:
    """Own ``initiative_id`` column, gated on full access rather than membership."""
    return InitiativePath(
        predicate=lambda t, w: _full_access(f"{t}.initiative_id", w),
        initiative_expr=lambda r: f"{r}.initiative_id",
        parents=_no_parents,
    )


def via_full_access(parent: str, fk: str) -> InitiativePath:
    """One hop to a parent that is itself gated on full access."""

    def predicate(t: str, w: bool) -> str:
        walk = f"EXISTS (SELECT 1 FROM {parent} WHERE {parent}.id = {t}.{fk}"
        if not w and parent_answers_for_reads(parent):
            return walk + ")"
        return f"{walk} AND {_full_access(f'{parent}.initiative_id', w)})"

    return InitiativePath(
        predicate=predicate,
        initiative_expr=lambda r: (
            f"(SELECT {parent}.initiative_id FROM {parent} "
            f"WHERE {parent}.id = {r}.{fk})"
        ),
        parents=lambda r: _one_parent(parent, f"{r}.{fk}"),
    )


def direct(tool: ToolRecord | None = None) -> InitiativePath:
    """The table has its own ``initiative_id`` column; its sharing is
    ``tool``'s where it is that tool's own table."""
    return InitiativePath(
        predicate=lambda t, w: _access(f"{t}.initiative_id", w),
        initiative_expr=lambda r: f"{r}.initiative_id",
        # Nothing between the row and its initiative: it IS the addressable
        # thing, which is why the tool tables all take this path.
        parents=_no_parents,
        dac=_dac_self(tool),
        whole_read=None if tool is None else _resource_open(tool),
    )


def direct_or_guild(tool: ToolRecord) -> InitiativePath:
    """Own ``initiative_id`` column, or none: a tool made for the whole guild.

    A row naming an initiative is gated like any :func:`direct` row. A row
    naming none belongs to the guild, where the initiative gate has nothing to
    decide: every member reads it as its sharing allows, and making or
    changing it is for the holders of its tool's surface (or a live write
    grant), or the installed plug-in's on a token not narrowed to one
    initiative, as itself or for a member holding that surface — and, where
    the tool says so (``ToolSpec.community_rows``), for whoever its sharing
    lets write it. Sharing still applies on top, which is how the
    admin decides who writes what the row holds. ``resource_actions`` asks the
    same writer for ``edit``.
    """
    rows = tool.spec.community_rows
    writer = _P.guild_row_writer(community_surface(tool))

    def writes(t: str) -> str:
        if rows is None or not rows.granted_writes_row:
            return writer
        return (
            f"({writer} OR resource_access('{tool.kind}', {t}.id, {gucs.USER_ID},"
            f" {t}.initiative_id, true, {STANDING}))"
        )

    return InitiativePath(
        predicate=lambda t, w: (
            f"({_access(f'{t}.initiative_id', w)}"
            f" AND ({t}.initiative_id IS NOT NULL OR {writes(t)}))"
            if w
            else _access(f"{t}.initiative_id", w)
        ),
        initiative_expr=lambda r: f"{r}.initiative_id",
        parents=_no_parents,
        dac=_dac_self(tool),
        whole_read=_resource_open(tool),
        # Commenting on a guild-level row is a member's, as adding an event to
        # it is: the writer rule above is for the row itself.
        responding=lambda t, w: _access(f"{t}.initiative_id", w),
    )


#: A sharing leg that the walk to the parent has already answered. Rendered as
#: a literal rather than left out, because a polymorphic path composes one arm
#: per target type and an arm has to be something; the planner folds it away,
#: and :func:`app.db.guild_ddl` leaves it off the top level entirely.
ANSWERED = "true"


def parent_answers_for_reads(parent: str, tool: ToolRecord | None = None) -> bool:
    """Whether walking to ``parent`` is, on its own, the read answer.

    A child's read leg is an ``EXISTS`` into its parent, and that inner scan
    runs the parent's own ``SELECT`` policy — which is the same question the
    child was about to ask a second time. So where the parent carries one, the
    walk is the whole of it. A tool plug-in's tables, ``tool``'s when it is
    one, carry the policies a built-in tool's do.

    A parent that carries none (the structural initiative tables, which are
    guild-scoped by the schema boundary) answers nothing, and a child of one
    keeps asking for itself.
    """
    if tool is not None and parent in {t.name for t in (tool.table, *tool.items)}:
        return True
    return parent in INITIATIVE_PATHS


def via(tool: ToolRecord, fk: str, *, parent_pk: str = "id") -> InitiativePath:
    """One hop: ``table.<fk>`` to ``tool``'s own table, which has
    ``initiative_id``."""
    parent = tool.table.name

    def predicate(t: str, w: bool) -> str:
        walk = f"EXISTS (SELECT 1 FROM {parent} WHERE {parent}.{parent_pk} = {t}.{fk}"
        if not w and parent_answers_for_reads(parent, tool):
            return walk + ")"
        return f"{walk} AND {_access(f'{parent}.initiative_id', w)})"

    return InitiativePath(
        predicate=predicate,
        initiative_expr=lambda r: (
            f"(SELECT {parent}.initiative_id FROM {parent} "
            f"WHERE {parent}.{parent_pk} = {r}.{fk})"
        ),
        parents=lambda r: _one_parent(parent, f"{r}.{fk}"),
        dac=_dac_via(tool, fk, parent_pk=parent_pk),
    )


def via_item(tool: ToolRecord, mid: str, fk: str) -> InitiativePath:
    """Two hops: ``table.<fk>`` to ``mid``, one of ``tool``'s items, and on
    to the tool's table by ``mid``'s own key to it — a task's tag link by its
    task's project, an attendee by its event's calendar."""
    parent = tool.table.name
    (key,) = _keys_to(next(t for t in tool.items if t.name == mid), (parent,))
    mid_fk = key.parent.name

    def walk(row: str) -> str:
        return (
            f"FROM {mid} dmid JOIN {parent} dpar ON dpar.id = dmid.{mid_fk} "
            f"WHERE dmid.id = {row}.{fk}"
        )

    def predicate(t: str, w: bool) -> str:
        if not w and parent_answers_for_reads(mid, tool):
            # The middle item's own policy is what walks on to the tool.
            return f"EXISTS (SELECT 1 FROM {mid} dmid WHERE dmid.id = {t}.{fk})"
        return f"EXISTS (SELECT 1 {walk(t)} AND {_access('dpar.initiative_id', w)})"

    # The chain names what a reader fetches by its id: the middle item where it
    # is a kind (a task), not where it is part of one (a post's poll).
    named = ((mid, "dmid.id"),) if mid in {k.table for k in tool.children} else ()
    return InitiativePath(
        predicate=predicate,
        initiative_expr=lambda r: f"(SELECT dpar.initiative_id {walk(r)})",
        parents=lambda r: _parent_chain(
            f"{mid} dmid", "dmid.id", f"{r}.{fk}", *named, (parent, f"dmid.{mid_fk}")
        ),
        dac=_dac_two_hop(tool, mid, mid_fk, fk),
    )


def _keys_to(table: Table, parents: Iterable[str]) -> list[ForeignKey]:
    """The keys of ``table`` to the id of one of ``parents``, a key to itself
    left out (a page's parent page, an event's series)."""
    names = set(parents) - {table.name}
    keys = [fk for fk in table.foreign_keys if fk.column.table.name in names]
    for fk in keys:
        if fk.column.name != "id":
            raise ValueError(
                f"{table.name}.{fk.parent.name} keys {fk.column.table.name}."
                f"{fk.column.name}, not its id"
            )
    return keys


def item_path(tool: ToolRecord, item: Table) -> InitiativePath:
    """The path of ``item``, one of ``tool``'s items (``ToolRecord.items``):
    whatever its parent in the tool says.

    Its foreign key to the tool's table is one hop. Without one, its key to
    another of the tool's items that has one is two (:func:`via_item`). Which
    tables are items is the record's to say; only the column and the path come
    from the schema. No key, or more than one, raises rather than choosing.
    """
    parent = tool.table.name
    table = item.name
    own = _keys_to(item, (parent,))
    if len(own) == 1:
        return via(tool, own[0].parent.name)
    if own:
        raise ValueError(f"{table} has {len(own)} keys to {parent}")
    one_hop = [t.name for t in tool.items if len(_keys_to(t, (parent,))) == 1]
    through = _keys_to(item, one_hop)
    if len(through) != 1:
        raise ValueError(
            f"{table} has {len(through)} keys to {parent}'s items, needs one"
        )
    return via_item(tool, through[0].column.table.name, through[0].parent.name)


def item_paths(tools: ToolSet) -> dict[str, InitiativePath]:
    """Every tool's item tables, each by :func:`item_path`."""
    return {item.name: item_path(tool, item) for tool in tools for item in tool.items}


@dataclass(frozen=True)
class CommentParent:
    """One kind a comment can be said on, declared once and rendered four ways.

    ``frm``/``tie``/``initiative`` give the outbox locator; ``chain`` names the
    addressable resources an event about the comment carries, read off that
    same join. The membership and sharing gate is not here: the comment's
    policy asks :data:`ENTITY_ACCESS_FN` about its ``(subject_type,
    subject_id)``, which is the kind's own entry.

    ``table``/``governed_by``/``tool_fk`` say which tool's SHARING answers for
    the thread, which is not always the subject itself: a task is shared as part
    of its project and a wiki page as part of its wiki. Everything that has to
    resolve a comment's tool — the search index's sharing columns, the
    initiative lookup, the comment service — reads them from here rather than
    carrying its own special case per kind.
    """

    #: The kind, as ``comments.subject_type`` holds it.
    kind: str
    #: FROM clause reaching the subject.
    frm: str
    #: What ties the subject row to ``comments.subject_id``.
    tie: str
    #: The subject's initiative column.
    initiative: str
    #: (addressable table, column of ``frm`` holding its id), innermost first.
    chain: tuple[tuple[str, str], ...]
    #: The subject's own table.
    table: str
    #: The tool whose sharing governs this subject's rows, or ``None`` for a
    #: subject no sharing governs (a collection), whose own row answers.
    governed_by: ToolRecord | None
    #: The column of :attr:`table` holding that tool's id, or ``None`` when the
    #: subject IS the tool row.
    tool_fk: str | None = None


def _own_comment_parent(
    kind: str, table: str, governed_by: ToolRecord | None
) -> CommentParent:
    """A subject that names its own initiative, so the join is the table
    itself and the table stands as its own alias: every tool, and a kind in
    no one instance of its tool (a collection), which no sharing governs."""
    return CommentParent(
        kind,
        table,
        f"{table}.id",
        f"{table}.initiative_id",
        ((table, f"{table}.id"),),
        table=table,
        governed_by=governed_by,
    )


def _item_comment_parent(tool: ToolRecord, kind: str, item: Table) -> CommentParent:
    """A kind inside ``tool``, reached through the hops its path walks up to
    the tool, whose sharing governs it. Its chain names every row of the walk:
    a comment on a task names the project too, the surface it shows up on."""
    dac = item_path(tool, item).dac
    assert dac is not None, item.name
    aliases = ("ci", "cm", "ct")[: len(dac.via)] + ("ct",)
    frm = f"{item.name} ci"
    chain = [(item.name, "ci.id")]
    for (fk, parent), here, there in zip(dac.via, aliases, aliases[1:], strict=False):
        frm += f" JOIN {parent} {there} ON {there}.id = {here}.{fk}"
        chain.append((parent, f"{there}.id"))
    return CommentParent(
        kind,
        frm,
        "ci.id",
        "ct.initiative_id",
        tuple(chain),
        table=item.name,
        governed_by=tool,
        tool_fk=dac.via[0][0] if len(dac.via) == 1 else None,
    )


def comment_parents(tools: ToolSet) -> dict[str, CommentParent]:
    """Every kind a comment is said on, keyed by the kind, in
    ``COMMENT_TARGETS`` order: the kinds inside a tool that take comments,
    then every tool. Derived rather than listed, so a thread arrives with a
    new tool or kind instead of waiting to be wired."""
    tool_of = {kind.value: tool for tool in tools for kind in tool.children}
    inside = [
        _own_comment_parent(kind.value, kind.table, None)
        if kind.standalone
        else _item_comment_parent(
            tool_of[kind.value], kind.value, tools.tables[kind.table]
        )
        for kind in tools.child_kinds
        if kind.commentable
    ]
    tools_own = [_own_comment_parent(t.kind, t.table.name, t) for t in tools]
    return {p.kind: p for p in (*inside, *tools_own)}


#: Every kind a comment is said on among the built-in tools — what the other
#: derivations look it up by, so the set is stated once and they cannot
#: disagree.
COMMENT_PARENTS: dict[str, CommentParent] = comment_parents(BUILTIN_TOOLS)


def _or(flag: WriteFlag, condition: str) -> WriteFlag:
    """``flag``, or else ``condition``: asked of every row it holds for."""
    if flag is True:
        return True
    if flag is False:
        return f"({condition})"
    return f"({flag} OR {condition})"


def _entity_call(kind: str, entity_id: str, write: WriteFlag, share: WriteFlag) -> str:
    return (
        f"{ENTITY_ACCESS_FN}({kind}, {entity_id}, "
        f"{_sql_bool(write)}, {_sql_bool(share)}, {STANDING})"
    )


def _entity_readable(
    kind: str,
    entity_id: str,
    tables: Iterable[tuple[str, str]],
    otherwise: str = "false",
    *,
    asked: Iterable[str] = (),
) -> str:
    """A row on a ``(kind, entity_id)`` pair is read by whoever can see the
    thing it is on: one ``EXISTS`` into that thing's own table, whose SELECT
    policies decide it, for each ``(kind, table)`` of ``tables``; any other
    kind answers ``otherwise``.

    The lookup :data:`ENTITY_ACCESS_FN` makes for a read (:func:`_entity_arm`),
    written inline so the planner sees it: a statement reading many such rows
    reads the standing once and builds the readable set once, where a call
    runs again for every row.

    The kinds in ``asked`` keep the call. A tool plug-in's do
    (:func:`plugin_kinds`): its tables are not every reader's to name (a
    guest's role holds the built-in tables alone), and a statement naming a
    table its role cannot read is refused whole.
    """
    arms = " ".join(
        [
            f"WHEN '{each}' THEN EXISTS"
            f" (SELECT 1 FROM {table} e WHERE e.id = {entity_id})"
            for each, table in tables
        ]
        + [
            f"WHEN '{each}' THEN {_entity_call(kind, entity_id, False, False)}"
            for each in asked
        ]
    )
    return f"(CASE {kind} {arms} ELSE {otherwise} END)"


def comments_path(
    tools: ToolSet, read_inline: Collection[str] | None = None
) -> InitiativePath:
    """A comment is said on one subject — a task, a wiki page, a collection or
    any tool entity — which the row names as ``(subject_type, subject_id)``.

    The policy asks :data:`ENTITY_ACCESS_FN` about that pair, so a comment on a
    task is gated by the same arm an edge to that task is. Membership and
    sharing ride in the one call; a comment is a response, so the renderer
    passes read for the sharing flag on every command (``DAC_WRITE_COMMANDS``).
    A comment said to the subject's editors (a suggestion's conversation)
    asks what editing the subject asks, on every command.

    Read, any other comment on a built-in kind is read through its subject's
    own table (:func:`_entity_readable`), which is all the call asks of it: a
    list's counts and a thread read many comments at once. A tool plug-in's
    kind keeps the call: its tables are not every reader's to name (a guest's
    role holds the built-in tables alone), and a statement naming a table its
    role cannot read is refused whole. ``read_inline`` narrows the inline
    reads to those tables, for a community where a role that reads comments
    holds no others (the operations community's filer).
    """

    parents = comment_parents(tools).values()
    editors = f"'{CommentAudience.editors.value}'"
    built_in = [
        (p.kind, p.table)
        for p in parents
        if p.kind in COMMENT_PARENTS and (read_inline is None or p.table in read_inline)
    ]

    def folded(t: str, w: WriteFlag, sw: WriteFlag) -> str:
        said_to_editors = f"{t}.audience = {editors}"
        kind, subject = f"{t}.subject_type", f"{t}.subject_id"
        if w is False and sw is False:
            call = _entity_call(kind, subject, False, False)
            return (
                f"(CASE WHEN {said_to_editors}"
                f" THEN {_entity_call(kind, subject, True, True)}"
                f" ELSE {_entity_readable(kind, subject, built_in, call)} END)"
            )
        return _entity_call(
            kind, subject, _or(w, said_to_editors), _or(sw, said_to_editors)
        )

    def locate(r: str) -> str:
        arms = " ".join(
            f"WHEN '{p.kind}' THEN "
            f"(SELECT {p.initiative} FROM {p.frm} WHERE {p.tie} = {r}.subject_id)"
            for p in parents
        )
        return f"(CASE {r}.subject_type {arms} END)"

    def chain(r: str) -> str:
        arms = " ".join(
            f"WHEN '{p.kind}' THEN (SELECT jsonb_build_array("
            + ", ".join(_parent(table, column) for table, column in p.chain)
            + f") FROM {p.frm} WHERE {p.tie} = {r}.subject_id)"
            for p in parents
        )
        return f"COALESCE((CASE {r}.subject_type {arms} END), {NO_PARENTS})"

    return InitiativePath(
        predicate=lambda t, w: folded(t, w, False),
        initiative_expr=locate,
        parents=chain,
        folded=folded,
    )


def _target_path(
    legs: dict[str, tuple[str, InitiativePath]],
    share_write: Callable[[str], str] | None = None,
) -> InitiativePath:
    """A row reached by whoever can reach the ``(target_type, target_id)`` it
    names, which is the pair :data:`ENTITY_ACCESS_FN` takes, so the policy is
    one call and the target's own entry decides inside it. ``legs`` names each
    target kind's table and path, for the row's initiative and parents.

    Sharing rides in the call as read unless a command asks write of it
    (``DAC_WRITE_COMMANDS``), and then only for the rows ``share_write`` names.
    """

    def folded(t: str, w: WriteFlag, sw: WriteFlag) -> str:
        if share_write is not None and sw is True:
            sw = share_write(t)
        elif share_write is not None and isinstance(sw, str):
            sw = f"({sw} AND {share_write(t)})"
        return _entity_call(f"{t}.target_type", f"{t}.target_id", w, sw)

    def locate(r: str) -> str:
        arms = " ".join(
            f"WHEN '{kind}' THEN "
            f"(SELECT {path.initiative_expr('rt')} FROM {table} rt "
            f"WHERE rt.id = {r}.target_id)"
            for kind, (table, path) in legs.items()
        )
        return f"(CASE {r}.target_type {arms} END)"

    def chain(r: str) -> str:
        arms = " ".join(
            f"WHEN '{kind}' THEN "
            f"(SELECT {path.parents('rt')} FROM {table} rt "
            f"WHERE rt.id = {r}.target_id)"
            for kind, (table, path) in legs.items()
        )
        return f"COALESCE((CASE {r}.target_type {arms} END), {NO_PARENTS})"

    return InitiativePath(
        predicate=lambda t, w: folded(t, w, False),
        initiative_expr=locate,
        parents=chain,
        folded=folded,
    )


def _reaction_legs(tools: ToolSet) -> dict[str, tuple[str, InitiativePath]]:
    paths: dict[ReactionTarget, InitiativePath] = {
        ReactionTarget.comment: comments_path(tools),
        ReactionTarget.post: direct(),
    }
    return {target.value: (target.table, path) for target, path in paths.items()}


def reactions_path(tools: ToolSet) -> InitiativePath:
    """A reaction is reached by whoever can reach the thing it is on: the
    comment arm walks to the comment's parent, the post arm asks the post. A
    new reactable kind adds a ``ReactionTarget`` member, which puts its table on
    the function's arms; nothing about the gate is written twice. Sharing rides
    in the call as read — reacting is responding.
    """
    return _target_path(_reaction_legs(tools))


def batched_notices_path(tools: ToolSet) -> InitiativePath:
    """A queued line is reached like what it is about: the task assigned, or
    what was reacted to. An assignment's line is queued by whoever assigned,
    who writes to the task, so inserting one asks write of its sharing; taking
    or clearing it is the recipient's own business, and a reaction's line
    answers as the reaction did.
    """
    return _target_path(
        {
            **_reaction_legs(tools),
            "task": ("tasks", via(_PROJECTS, "project_id")),
        },
        share_write=lambda t: f"{t}.kind = '{BatchedNoticeKind.task_assignment.value}'",
    )


def _relationship_end(
    r: str, side: str, render: Callable[[InitiativePath, str], str]
) -> str:
    """One end of an edge, read through the registry entry of whatever it names.

    A CASE over that end's type, each arm joining to the kind's own table and
    asking the question there — so an edge never answers for itself what its
    endpoints already answer for themselves. An end no entry covers (a tag, and
    guild-level things generally) yields NULL, which each caller reads its own
    way. Built on call rather than at import, because ``INITIATIVE_PATHS`` is
    still being assembled when the callers are defined.
    """
    arms = " ".join(
        f"WHEN '{kind.value}' THEN (SELECT {render(path, 'rl')} "
        f"FROM {endpoint.table} rl WHERE rl.id = {r}.{side}_id)"
        for kind, endpoint in ENDPOINT_KINDS.items()
        if (path := INITIATIVE_PATHS.get(endpoint.table)) is not None
    )
    return f"(CASE {r}.{side}_type {arms} ELSE NULL END)"


#: The function every polymorphic policy defers to. One call per (kind, id)
#: instead of one EXISTS per kind: the policy stays a few hundred bytes, and
#: the per-kind walk is planned once per session inside the function, where
#: inlining it made every statement on the table plan a thousand-node tree.
ENTITY_ACCESS_FN = "entity_access"


def entity_tables(tools: ToolSet) -> dict[str, str]:
    """Every kind :data:`ENTITY_ACCESS_FN` answers for, and the table its ids
    point at — what an edge end, a reaction target, a recent view or a
    comment's parent may name. Derived from those four registries, so a kind
    reaches the gate the moment one of them names it, and refused at import
    if two of them point one kind at different tables.
    """
    tables: dict[str, str] = {}
    for kind, table in (
        *((k.value, e.table) for k, e in ENDPOINT_KINDS.items()),
        *((t.value, t.table) for t in ReactionTarget),
        *tools.kind_tables.items(),
        *((p.kind, p.table) for p in comment_parents(tools).values()),
    ):
        if tables.setdefault(kind, table) != table:
            raise ValueError(f"kind {kind!r} names two tables: {tables[kind]}, {table}")
    return tables


def _entity_dac(table: str, paths: Mapping[str, InitiativePath]) -> DacPath | None:
    """The sharing leg for one kind, with its tool NAMED.

    Every kind is reached under an alias here. Where the row IS the governing
    resource (``via`` empty), ``_dac_self`` reads the tool off the name it is
    handed — which under an alias is not a table name, so it would find no tool
    and render no gate at all. The lookup it wants is the same one, against the
    real table, so the tool is named.

    A kind that reaches its resource through a parent keeps the leg its own
    entry declares: that walk names each table, so it survives the alias. So
    does a kind no tool governs whose entry states its own leg (a collection's
    writer rule), which reads only the row it is handed.
    """
    path = paths.get(table)
    dac = path.dac if path is not None else None
    if dac is None or dac.via or dac.tool is None:
        return dac
    return _dac_self(dac.tool, aliased=True)


def write_standing(path: InitiativePath, alias: str) -> list[str]:
    """What writing about a row asks of a reader who can already read it,
    leg by leg, for a table whose entry ``path`` is not folded: its
    initiative at write standing, and for a tool plug-in's kind, whether its
    tool may be written (:func:`tool_present`; the row's own SELECT policy
    asks whether it is there to read). ``alias`` names the row."""
    member = path.responding or path.predicate
    legs = [f"({member(alias, True)})"]
    tool = path.dac.tool if path.dac is not None else None
    if tool is not None and tool.installed:
        legs.append(tool_present(f"'{tool.kind}'", True))
    return legs


def _entity_arm(table: str, paths: Mapping[str, InitiativePath]) -> str:
    """What one kind asks of a reader beyond being able to see the row.

    The arm looks the row up in the kind's own table, so the kind's SELECT
    policies decide whether the reader may see it at all — and those policies
    ARE the read form of the two legs ``guild_ddl`` renders for the table
    (membership and sharing), plus the trash restrictions. Restating them here
    would evaluate the same predicate twice on the same row, so the arm states
    only what a read does not answer: the write standing, when a flag asks
    for it, rendered with the flag decided so the planner sees a constant.
    A tool plug-in's kind asks too, on a write, whether its tool may be
    written (:func:`tool_present`).

    A kind whose own entry is folded asks it whole, for the same reason only
    when a flag is set: a comment's arm is one more call, to its parent.
    """
    path = paths.get(table)
    if path is None:
        # Guild-level, and stated rather than defaulted. A tag's own read
        # policy is the gate (``guild_ddl._TAGS_SECTION``): the row lookup
        # above finds it only for a reader its place reaches who sees it on
        # something, or sees it on nothing yet. A kind with no entry and no
        # statement here is not an endpoint at all — ENDPOINT_KINDS refuses it,
        # because the permissive reading of a missing initiative admits any
        # member rather than nobody.
        return "TRUE"
    if path.folded is not None:
        return "(NOT p_need_write AND NOT p_need_share_write) OR " + path.folded(
            "re", "p_need_write", "p_need_share_write"
        )
    legs = [f"(NOT p_need_write OR {leg})" for leg in write_standing(path, "re")]
    dac = _entity_dac(table, paths)
    if dac is not None:
        sharing = dac.predicate("re", "UPDATE", True)
        if sharing is not None:
            legs.append(f"(NOT p_need_share_write OR ({sharing}))")
    return " AND ".join(legs)


def render_entity_access_fn(tools: ToolSet) -> str:
    """The per-kind gate, as one function every polymorphic policy calls.

    Rendered from ``INITIATIVE_PATHS`` like every policy here, so a kind's gate
    is still declared once. ``plpgsql`` rather than ``LANGUAGE sql``: a SQL
    function of this shape gets inlined back into the calling query, which is
    the thing being avoided. Not ``SECURITY DEFINER`` — it runs as the caller,
    so each kind's own policies apply inside it too, and the guild schema it
    reads is whichever one the request is routed to.

    ``p_need_write`` is what the reader needs of the initiative;
    ``p_need_share_write`` what they need of the resource's sharing. A table
    whose writes are edits passes the same flag twice; one whose writes are
    responses passes read for the second whatever the command. ``p_st`` is the
    statement's standing, which each arm hands on to the gates it calls.

    A person on an edge's end (:data:`~app.core.relationships.PERSON`) is no
    kind and has no table here. Like a tag, it asks nothing of the reader: the
    edge is read and written through the item on its other end.
    """
    paths = paths_for(tools)
    arms = "\n".join(
        f"        WHEN '{kind}' THEN\n"
        f"            RETURN EXISTS (SELECT 1 FROM {table} re "
        f"WHERE re.id = p_entity_id AND ({_entity_arm(table, paths)}));"
        for kind, table in sorted(entity_tables(tools).items())
    )
    arms = in_body(arms)
    return f"""
CREATE OR REPLACE FUNCTION {ENTITY_ACCESS_FN}(
    p_kind text, p_entity_id integer, p_need_write boolean, p_need_share_write boolean,
    p_st standing
) RETURNS boolean
    LANGUAGE plpgsql STABLE
    AS $entity_access$
BEGIN
    CASE p_kind
{arms}
        WHEN '{PERSON.value}' THEN
            RETURN true;
        ELSE
            RETURN false;
    END CASE;
END;
$entity_access$;
"""


#: The initiative a ``(kind, id)`` pair belongs to, for a policy that needs to
#: compare it with something else on the row.
ENTITY_INITIATIVE_FN = "entity_initiative"


def render_entity_initiative_fn(tools: ToolSet) -> str:
    """The initiative of whatever a ``(kind, id)`` pair names, as one function.

    One arm per kind :data:`ENTITY_ACCESS_FN` answers for, each asking the
    kind's own ``initiative_expr`` — the same lookup its change capture stamps
    events with. NULL for a row the reader cannot see, for a kind that belongs
    to no initiative, and for a guild-level row. ``plpgsql`` and run as the
    caller, like :func:`render_entity_access_fn`.
    """
    paths = paths_for(tools)
    arms = "\n".join(
        f"        WHEN '{kind}' THEN\n"
        f"            RETURN (SELECT {path.initiative_expr('re')} FROM {table} re "
        f"WHERE re.id = p_entity_id);"
        for kind, table in sorted(entity_tables(tools).items())
        if (path := paths.get(table)) is not None
    )
    return f"""
CREATE OR REPLACE FUNCTION {ENTITY_INITIATIVE_FN}(p_kind text, p_entity_id integer)
    RETURNS integer
    LANGUAGE plpgsql STABLE
    AS $entity_initiative$
BEGIN
    CASE p_kind
{arms}
        ELSE
            RETURN NULL;
    END CASE;
END;
$entity_initiative$;
"""


#: The item kinds an installed plug-in's field is shown on, for the change
#: capture of its values.
PLUGIN_FIELD_SHOWN_ON_FN = "plugin_field_shown_on"


def render_plugin_field_shown_on_fn() -> str:
    """The kinds a definition an installed plug-in keeps is shown on, as the
    reader sees it; NULL for a definition no plug-in keeps, and for one the
    reader cannot see. A value's change capture asks it of every value
    written, so it is a ``plpgsql`` function, which keeps its plan for the
    session, run as the caller like :func:`render_entity_access_fn`.
    """
    return f"""
CREATE OR REPLACE FUNCTION {PLUGIN_FIELD_SHOWN_ON_FN}(p_property_id integer)
    RETURNS text[]
    LANGUAGE plpgsql STABLE
    AS $plugin_field_shown_on$
BEGIN
    RETURN (SELECT md.shown_on FROM properties md
            WHERE md.id = p_property_id AND md.install_id IS NOT NULL);
END;
$plugin_field_shown_on$;
"""


#: What a change to a value reports as, by who owns its definition, for the
#: change capture.
VALUE_FACET_FN = "value_facet"

#: Removes a definition's values before the definition itself.
DEFINITION_VALUES_FIRST_FN = "fn_definition_values_first"


def render_value_facet_fn() -> str:
    """The label a change to a value of definition ``p_property_id`` reports
    under: ``plugin_values`` for one an installed plug-in keeps and shows, and
    ``properties`` for a tool's or a form version's, as for one the reader
    cannot see. A value's change capture asks it of every value written, so
    it is a
    ``plpgsql`` function, which keeps its plan for the session, run as the
    caller like :func:`render_plugin_field_shown_on_fn`.

    A definition's values go with it, and a cascade would remove them after
    it, when nothing is left to say who owned them. So deleting a definition
    removes its values first, while it is still there to answer; the cascade
    then finds none left.
    """
    return f"""
CREATE OR REPLACE FUNCTION {VALUE_FACET_FN}(p_property_id integer)
    RETURNS text
    LANGUAGE plpgsql STABLE
    AS $value_facet$
BEGIN
    RETURN COALESCE((
        SELECT 'plugin_values'
        FROM properties md
        WHERE md.id = p_property_id
            AND md.install_id IS NOT NULL AND md.shown_on IS NOT NULL
    ), 'properties');
END;
$value_facet$;

CREATE OR REPLACE FUNCTION {DEFINITION_VALUES_FIRST_FN}() RETURNS trigger
    LANGUAGE plpgsql AS $values_first$
BEGIN
    DELETE FROM property_values WHERE property_id = OLD.id;
    RETURN OLD;
END;
$values_first$;

CREATE OR REPLACE TRIGGER tr_properties_values_first
    BEFORE DELETE ON properties FOR EACH ROW
    EXECUTE FUNCTION {DEFINITION_VALUES_FIRST_FN}();
"""


#: Whether the writer may answer a form's question on a response.
FORM_ANSWER_OPEN_FN = "form_answer_open"


def render_form_answer_open_fn() -> str:
    """Whether the writer may answer the question of version ``p_version_id``
    on response ``p_response_id``: the response is to that version and is
    theirs, while it is a draft or its form lets people edit after
    submitting, or an import is restoring it. Every write policy of a value
    asks it of the one row written, so it is a ``plpgsql`` function, run as
    the caller like :func:`render_entity_access_fn`, rather than a lookup
    parsed into each of them.
    """
    return f"""
CREATE OR REPLACE FUNCTION {FORM_ANSWER_OPEN_FN}(p_response_id integer, p_version_id integer)
    RETURNS boolean
    LANGUAGE plpgsql STABLE
    AS $form_answer_open$
BEGIN
    RETURN EXISTS (SELECT 1 FROM form_responses fr
        WHERE fr.id = p_response_id AND fr.form_version_id = p_version_id
          AND ((fr.respondent_id = {gucs.USER_ID}
                AND (fr.submitted_at IS NULL OR EXISTS (SELECT 1 FROM forms f
                     WHERE f.id = fr.form_id AND f.edit_after_submit)))
               OR ({gucs.IMPORTING}) IS TRUE));
END;
$form_answer_open$;
"""


#: The item a change counts for, for every reader of the change log that asks.
CONTENT_ITEM_FN = "content_item_of"


def render_content_item_fn(tools: ToolSet) -> str:
    """The item a change log row counts for, as ``(kind, id)``.

    The changed row itself when it is a tool or something inside one, else the
    innermost of its ``parents`` that is: a comment or a reaction counts for
    what it sits on. No row for a change that is about none (a tag). SQL, so a
    lateral call is planned as the join it stands for, and it reads no table.
    """
    kinds = ", ".join(
        f"('{table}', '{kind}')" for kind, table in sorted(tools.kind_tables.items())
    )
    return f"""
CREATE OR REPLACE FUNCTION {CONTENT_ITEM_FN}(p_type text, p_id integer, p_parents jsonb)
    RETURNS TABLE (kind text, id integer)
    LANGUAGE sql IMMUTABLE
    AS $content_item_of$
    SELECT k.kind, c.id
    FROM (
        SELECT p_type AS tbl, p_id AS id, 0::bigint AS depth
      UNION ALL
        SELECT p.value ->> 'type', (p.value ->> 'id')::integer, p.depth
        FROM jsonb_array_elements(p_parents) WITH ORDINALITY AS p (value, depth)
    ) c
    JOIN (VALUES {kinds}) AS k (tbl, kind) ON k.tbl = c.tbl
    ORDER BY c.depth
    LIMIT 1
$content_item_of$;
"""


#: Whether the reader may read a revision (:func:`render_revision_readable_fn`).
REVISION_READABLE_FN = "revision_readable"


def filed_tables(tools: ToolSet) -> tuple[str, ...]:
    """The tables whose rows are filed on an item rather than being one, and
    whose changes are its history: what a revision keeps a row of."""
    kinds = set(tools.kind_tables.values())
    return tuple(
        table
        for table in sorted(paths_for(tools))
        if table not in kinds and history_rule(table) is not False
    )


def render_revision_readable_fn(tools: ToolSet) -> str:
    """Who may read a revision: whoever passes all three of

    1. editing its item now: ``entity_access`` at write, which asks inside the
       item's own table, so trash, holds and drafts decide there first;
    2. reaching where the change was made: the change log's own predicate
       over the initiative and tool the trigger stamped, so an item that moved
       does not take what it said before into its new place;
    3. reading the row it kept, for a row filed on the item: that table's own
       read rule, asked of the row as it stood, one arm per table of
       :func:`filed_tables`. A table read more narrowly than its item (a link,
       a property value) needs nothing written for its history, and one added
       later is covered as it is added. A row kept under a source this render
       does not know reads as nothing.

    Rendered from ``INITIATIVE_PATHS`` like every policy. ``plpgsql``, run as
    the caller, like :func:`render_entity_access_fn`.
    """
    paths = paths_for(tools)
    stamped = named_tool_path(tools).predicate("rv", False)
    tool = _named_tool_gate("rv", False, tools)
    arms = "\n".join(
        f"        WHEN '{table}' THEN\n"
        f"            RETURN EXISTS (SELECT 1 FROM"
        f" jsonb_populate_record(NULL::{table}, p_row) fr"
        f" WHERE {paths[table].predicate('fr', False)});"
        for table in filed_tables(tools)
    )
    body = in_body(
        f"""    IF NOT {ENTITY_ACCESS_FN}(p_item_kind, p_item_id, true, true, {STANDING}) THEN
        RETURN false;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM (
            SELECT p_initiative_id AS initiative_id, p_dac_tool AS dac_tool,
                   p_dac_id AS dac_id
        ) rv WHERE {stamped} AND {tool}
    ) THEN
        RETURN false;
    END IF;
    IF p_row IS NULL THEN
        RETURN true;
    END IF;
    CASE p_source
{arms}
        ELSE
            RETURN false;
    END CASE;"""
    )
    return f"""
CREATE OR REPLACE FUNCTION {REVISION_READABLE_FN}(
    p_item_kind text, p_item_id integer, p_initiative_id integer,
    p_dac_tool text, p_dac_id integer, p_source text, p_row jsonb, p_st standing
) RETURNS boolean
    LANGUAGE plpgsql STABLE
    AS $revision_readable$
BEGIN
{body}
END;
$revision_readable$;
"""


def property_values_path(tools: ToolSet) -> InitiativePath:
    """A property's value is reached through the thing it is on and what its
    definition's owner adds, read off the definition in one ``EXISTS``.

    Polymorphic over ``(entity_type, entity_id)``. Reading asks that the thing
    can be read (:func:`_entity_readable`). Writing
    asks one :data:`ENTITY_ACCESS_FN` call, since a write touches a row at a
    time. Then, by the definition's owner:

    * a tool (a property): a write edits the thing, and the thing is an item
      inside that tool (:attr:`~app.core.tool_set.ToolSet.property_items`),
      or for one of the tool's own the tool itself, so a value on anything
      else is refused;
    * a collection: its value is on a file in the collection, and written by
      whoever may change the collection, with no edit on the file asked;
    * a plug-in: written by the install that keeps it, on an item it can read,
      and on the install itself (``entity_type = 'plugin'``), which belongs to
      no initiative and is reached by that install alone. On an item, the
      community's admin reaches it too (as the item is purged), and whoever
      can read the item reads it where its definition is shown on the item's
      kind.
    * a form version (a question): an answer, on a response to that version,
      written by the response's respondent alone, while it is a draft or its
      form lets people edit after submitting, or by an import restoring it
      (:data:`FORM_ANSWER_OPEN_FN`). Whoever reads the response reads it.

    The system engine reaches every value.
    """
    # A kind that is no tool or nothing inside one reads as nothing.
    tables = entity_tables(BUILTIN_TOOLS)
    content = [(kind, tables[kind]) for kind in BUILTIN_TOOLS.content_kinds]
    asked = plugin_kinds(tools)

    def build(t: str, w: bool) -> str:
        own = f"(md.install_id = {_P.install_id} AND {_P.this_guild} AND {_P.auth_ok})"
        on_install = f"{t}.entity_type = '{INSTALL_PROPERTY_KIND}'"
        if not w:
            # The thing a value is on is read once, whoever owns the value: a
            # plug-in's is on an item, or on the install itself, which only
            # the install reads; on an item, its install, the community's
            # admin, and whoever reads it where the definition is shown.
            items = ", ".join(f"'{kind}'" for kind in ITEM_KINDS)
            return (
                f"({_P.system} OR EXISTS (SELECT 1 FROM properties md "
                f"WHERE md.id = {t}.property_id AND (CASE WHEN {on_install}"
                f" THEN md.install_id IS NOT NULL AND {t}.entity_id = md.install_id"
                f" ELSE (md.install_id IS NULL OR {t}.entity_type IN ({items}))"
                " AND "
                + _entity_readable(
                    f"{t}.entity_type", f"{t}.entity_id", content, asked=asked
                )
                + " END)"
                f" AND (md.install_id IS NULL OR {own} OR (NOT {on_install}"
                f" AND ({_P.admin} OR {t}.entity_type = ANY (md.shown_on))))))"
            )
        field = (
            f"{t}.entity_type = '{Tool.file.value}' AND EXISTS (SELECT 1 "
            f"FROM collection_files cf WHERE cf.collection_id = md.owner_id "
            f"AND cf.file_id = {t}.entity_id) AND {_access('md.initiative_id', True)}"
            f" AND {_collection_writer('md.initiative_id')}"
        )
        # A tool's property is on an item inside that tool, and its own on the
        # tool itself.
        on_item = (
            f"(CASE WHEN md.own THEN {t}.entity_type = md.owner"
            f" AND {t}.entity_id = md.owner_id ELSE {ITEM_INSIDE_FN}(md.owner,"
            f" {t}.entity_type, {t}.entity_id, md.owner_id) END)"
        )
        answer = (
            f"{t}.entity_type = 'form_response'"
            f" AND {FORM_ANSWER_OPEN_FN}({t}.entity_id, md.form_version_id)"
        )
        # One call asks of the item what its owner's values take: an edit of
        # it, and of a plug-in's, only that it can be read.
        unowned = "md.install_id IS NULL"
        need = unowned if w is True else f"({unowned} AND {_sql_bool(w)})"
        item = (
            f"{ENTITY_ACCESS_FN}({t}.entity_type, {t}.entity_id, {need}, "
            f"{need}, {STANDING})"
        )
        return (
            f"({_P.system} OR EXISTS (SELECT 1 FROM properties md "
            f"WHERE md.id = {t}.property_id AND ({unowned} OR {own}"
            f" OR ({_P.admin} AND NOT {on_install})) AND (CASE"
            f" WHEN md.owner = 'collection' THEN ({field})"
            f" WHEN md.form_version_id IS NOT NULL THEN ({answer})"
            f" WHEN {on_install} THEN NOT {unowned} AND {t}.entity_id = md.install_id"
            f" ELSE {item} AND (NOT {unowned} OR ({on_item})) END)))"
        )

    return InitiativePath(
        predicate=build,
        initiative_expr=lambda r: (
            f"{ENTITY_INITIATIVE_FN}({r}.entity_type, {r}.entity_id)"
        ),
    )


#: Whether an item is inside the tool a property belongs to.
ITEM_INSIDE_FN = "item_inside"


def render_item_inside_fn(tools: ToolSet) -> str:
    """:data:`ITEM_INSIDE_FN`, for each kind that carries its tool's
    properties (:attr:`~app.core.tool_set.ToolSet.property_items`). A
    function, run as the caller, so a value's policies name no tool plug-in's
    table, which a guest's role cannot read: Postgres refuses a statement
    whose policies name one."""
    arms = "".join(
        f"""
    {"IF" if i == 0 else "ELSIF"} p_owner = '{owner}' AND p_kind = '{kind}' THEN
        RETURN EXISTS (SELECT 1 FROM {table} it WHERE it.id = p_id AND it.{column} = p_owner_id);"""
        for i, (kind, (owner, table, column)) in enumerate(tools.property_items.items())
    )
    return f"""
CREATE OR REPLACE FUNCTION {ITEM_INSIDE_FN}(p_owner text, p_kind text, p_id integer, p_owner_id integer)
    RETURNS boolean
    LANGUAGE plpgsql STABLE
    AS $item_inside$
BEGIN{arms}
    END IF;
    RETURN false;
END;
$item_inside$;
"""


#: Whether a tag reaches a thing in an initiative: it is the community's,
#: or that initiative's. A function, run as the caller, so the tag's own read
#: policy decides whether it is there to reach anything.
TAG_REACHES_FN = "tag_reaches"


def render_tag_reaches_fn() -> str:
    """:data:`TAG_REACHES_FN`. A tag's read policy asks for its values
    (``guild_ddl._TAGS_SECTION``), so a value's policies may not read the
    tag: Postgres refuses a policy that comes back to the table it is on. A
    function's query is planned apart from the policy that calls it, and
    reads the tag under its own policy, which reads the values under theirs,
    which read only the thing."""
    return f"""
CREATE OR REPLACE FUNCTION {TAG_REACHES_FN}(p_tag_id integer, p_initiative_id integer)
    RETURNS boolean
    LANGUAGE plpgsql STABLE
    AS $tag_reaches$
BEGIN
    RETURN EXISTS (
        SELECT 1 FROM tags t WHERE t.id = p_tag_id
        AND (t.initiative_id IS NULL OR t.initiative_id = p_initiative_id)
    );
END;
$tag_reaches$;
"""


def tag_values_path(tools: ToolSet) -> InitiativePath:
    """A tag on a thing is reached through the thing, by ``(entity_type,
    entity_id)``: read by whoever reads it, and written by whoever may edit
    it with a tag that reaches it (:data:`TAG_REACHES_FN`), the community's
    or the thing's initiative's. ``initiative_id`` is the thing's, stamped
    by a trigger from :data:`ENTITY_INITIATIVE_FN`. Never through the tag,
    whose read policy reads these. The system engine reaches every one."""
    # A tool plug-in's kinds are asked through the call: its tables are not
    # every reader's to name (:func:`_entity_readable`).
    tables = entity_tables(BUILTIN_TOOLS)
    content = [(kind, tables[kind]) for kind in BUILTIN_TOOLS.content_kinds]
    asked = plugin_kinds(tools)

    def build(t: str, w: WriteFlag) -> str:
        if w is False:
            readable = _entity_readable(
                f"{t}.entity_type", f"{t}.entity_id", content, asked=asked
            )
            return f"({_P.system} OR {readable})"
        edit = _sql_bool(w)
        return (
            f"({_P.system} OR ({ENTITY_ACCESS_FN}({t}.entity_type, {t}.entity_id,"
            f" {edit}, {edit}, {STANDING})"
            f" AND {TAG_REACHES_FN}({t}.tag_id, {t}.initiative_id)))"
        )

    return InitiativePath(
        predicate=build, initiative_expr=lambda r: f"{r}.initiative_id"
    )


def administration_path() -> InitiativePath:
    """A row whoever makes the community's invites reads and writes: what an
    invite gives, which the invites themselves answer to. Naming any
    initiative, or an item, takes the admin rung's reach into all of them
    beside the surface; a manager names the whole of an initiative they
    manage, as :func:`managed_write` admits them to its setup."""

    def predicate(t: str, _write: WriteFlag) -> str:
        managed = (
            f"({_P.this_guild} AND {t}.resource_type IS NULL"
            f" AND {t}.initiative_id = ANY ({_P.field('manager_initiatives')}))"
        )
        return (
            f"({_P.system} OR ({POLICY_SETTINGS_ADMIN} AND {_P.pam_write})"
            f" OR ({_P.holds(AdminSurface.invites)} AND ({_P.admin} OR {managed})))"
        )

    return InitiativePath(
        predicate=predicate,
        initiative_expr=lambda r: f"{r}.initiative_id",
    )


def layout_holder(t: str, tools: ToolSet) -> str:
    """The kind of the row a layout's ``tool_id`` names: the target itself, or
    for a tool plug-in's item table, the table its rows sit under."""
    if not tools.item_parents:
        return f"{t}.tool"
    arms = " ".join(
        f"WHEN '{item}' THEN '{parent}'" for item, parent in tools.item_parents.items()
    )
    return f"(CASE {t}.tool {arms} ELSE {t}.tool END)"


def initiative_pins_path(tools: ToolSet) -> InitiativePath:
    """A pin is read by whoever can read the tool it names, in the pin's own
    initiative: :data:`ENTITY_ACCESS_FN` asks the tool's own entry, sharing
    included, so a pin shows nothing the tool would not. It is written as the
    initiative's setup is (:func:`managed_write`), for a tool of that
    initiative the writer can read, or by the trigger that pins a new tool
    and unpins a moved one (``app.db.pins``).
    """

    def build(t: str, w: bool) -> str:
        reads = (
            f"({_access(f'{t}.initiative_id', False)}"
            f" AND {_entity_call(f'{t}.entity_type', f'{t}.entity_id', False, False)})"
        )
        if not w:
            return reads
        here = (
            f"{ENTITY_INITIATIVE_FN}({t}.entity_type, {t}.entity_id)"
            f" = {t}.initiative_id"
        )
        return (
            f"({_P.system} OR pg_trigger_depth() > 0"
            f" OR ({managed_write(f'{t}.initiative_id')} AND {reads} AND {here}))"
        )

    return InitiativePath(
        predicate=build, initiative_expr=lambda r: f"{r}.initiative_id"
    )


def tool_layouts_path(tools: ToolSet) -> InitiativePath:
    """A layout is read by the members of its initiative. A layout of one
    instance of a tool is written by whoever may write that instance, in the
    layout's own initiative: :data:`ENTITY_ACCESS_FN` asks the instance's own
    entry, sharing included, as a property value's write does; a tool
    plug-in's item's, by whoever may write the row its items sit under. A
    layout of a shared tool, or of a tool plug-in's own rows (no instance), is
    written as the initiative's setup is (:func:`managed_write`). A tool
    plug-in's layouts are there only while its install leaves its tool there
    (:func:`tool_present`), as its rows are.
    """
    owners = {
        kind: tool.kind
        for tool in tools.installed
        for kind in (tool.kind, *(child.value for child in tool.children))
    }

    def present(t: str, w: bool, gate: str) -> str:
        if not owners:
            return gate
        arms = " ".join(f"WHEN '{kind}' THEN '{tool}'" for kind, tool in owners.items())
        return (
            f"({gate} AND ({t}.tool NOT IN ({sql_values(owners)})"
            f" OR {tool_present(f'(CASE {t}.tool {arms} END)', w)}))"
        )

    def build(t: str, w: bool) -> str:
        if not w:
            return present(t, w, _access(f"{t}.initiative_id", False))
        holder = layout_holder(t, tools)
        instance = (
            f"({_entity_call(holder, f'{t}.tool_id', True, True)}"
            f" AND {ENTITY_INITIATIVE_FN}({holder}, {t}.tool_id) = {t}.initiative_id)"
        )
        return present(
            t,
            w,
            f"(CASE WHEN {t}.tool_id IS NULL THEN {managed_write(f'{t}.initiative_id')}"
            f" ELSE ({_P.system} OR {instance}) END)",
        )

    return InitiativePath(
        predicate=build, initiative_expr=lambda r: f"{r}.initiative_id"
    )


def relationships_path(tools: ToolSet) -> InitiativePath:
    """An edge is reached by whoever can reach BOTH of the things it connects.

    Polymorphic on both ends, so each end defers to :func:`render_entity_access_fn`
    — which asks that kind's OWN entry here for the membership predicate and
    the sharing leg. The two ends are ANDed: a row is invisible unless the
    reader clears each of them. A
    link can therefore never widen access — it only ever surfaces for someone
    who already held both sides — and an edge naming something the reader cannot
    see is simply absent, indistinguishable from never having existed.

    **What a write asks depends on what the edge describes.** Direction is
    chosen so the source is the end an edge describes, which makes this
    derivable rather than declared:

    * asymmetric (``depends_on``, ``part_of``) — the edge is
      part of the source's own description, so making one is editing that thing:
      WRITE on the source, read on the target.
    * symmetric (``attached``, ``related_to``) — the edge describes neither end,
      so creating one edits neither. READ on both, the way a table whose writes
      are responses rather than edits already asks. Removal is guarded by the
      service instead: your own edge, or one on a thing you can edit.
    * derived from content, whatever its type — nobody asserted it. The save
      path read it out of a body, and the authority for it was the authority to
      put those words there, which that body's own gate already asked. READ on
      both, and the endpoint refuses to unlink one by hand at all.
    * symmetric and asserted, with a tool plug-in's row on one end — the edge
      is a response to that row, asked of it as a comment on it is: write on
      the initiative, so a tool its install leaves read only takes none, and
      read on its sharing.
    * a person on one end, whatever its type — the edge says something about
      the item on the other end, so making one is editing that item: WRITE on
      the item, whichever side it is on. The person's end asks nothing, and an
      edge between two people is not written at all.

    Those distinctions are per ROW, and they ride as the function's
    ``need_write`` argument — plain boolean expressions over the row's own
    columns, where a ``DAC_WRITE_COMMANDS`` entry could not say either: that
    registry answers per command, and neither question is one a command can
    answer.
    """

    installed = ", ".join(f"'{kind}'" for kind in plugin_kinds(tools))
    # The kinds that start and finish, which the views read the most links
    # between. Read, such an end is looked up in its own table.
    timed = [
        (kind, table)
        for kind, table in sorted(entity_tables(tools).items())
        if table in UNSTARTED_WHEN
    ]

    def read(t: str, end: str) -> str:
        kind, end_id = f"{t}.{end}_type", f"{t}.{end}_id"
        call = _entity_call(kind, end_id, False, False)
        return _entity_readable(kind, end_id, timed, call)

    def build(t: str, w: bool) -> str:
        # A write asks write of the end the edge describes, where somebody is
        # the one saying so: the source, or the item beside a person.
        person = f"'{PERSON.value}'"
        asserted = f"{t}.provenance <> {_FROM_CONTENT}"
        source_write: WriteFlag = (
            f"(({t}.relationship_type NOT IN ({_SYMMETRIC_SQL})"
            f" OR {t}.target_type = {person}) AND {asserted})"
            if w
            else "false"
        )
        target_write: WriteFlag = (
            f"({t}.source_type = {person} AND {asserted})" if w else False
        )

        def responds(end: str, write: WriteFlag) -> WriteFlag:
            if not w or not installed:
                return write
            return (
                f"({write} OR ({t}.relationship_type IN ({_SYMMETRIC_SQL})"
                f" AND {t}.{end}_type IN ({installed}) AND {asserted}))"
            )

        source = _entity_call(
            f"{t}.source_type",
            f"{t}.source_id",
            responds("source", source_write),
            source_write,
        )
        target = _entity_call(
            f"{t}.target_type",
            f"{t}.target_id",
            responds("target", target_write),
            target_write,
        )
        if w:
            between_people = (
                f"({t}.source_type = {person} AND {t}.target_type = {person})"
            )
            return f"({source} AND {target} AND NOT {between_people})"
        # What files a thing under a place reads wherever the place does, even
        # where the thing is only known to be there (``app.db.presence``): a
        # wiki can say how many of its files a member can't open.
        filed = (
            f"({t}.relationship_type = '{RelationshipType.part_of.value}'"
            f" AND {present(f'{t}.source_type', f'{t}.source_id')})"
        )
        return f"({read(t, 'target')} AND ({read(t, 'source')} OR {filed}))"

    def locate(r: str) -> str:
        """The initiative this edge belongs to, either end answering.

        The events are scoped more precisely than this — each one to its OWN
        end (:func:`relationships_report_on_both_ends`), which is what keeps a
        cross-initiative edge from telling one side about the other. This is
        the table's answer for anything that asks it of the row itself, where a
        guild-level end has none to give and the other end's decides.
        """

        def init(path: InitiativePath, alias: str) -> str:
            return path.initiative_expr(alias)

        return (
            f"COALESCE({_relationship_end(r, 'source', init)}, "
            f"{_relationship_end(r, 'target', init)})"
        )

    # Sharing is inside the function with membership: both legs ask the same
    # endpoint the same question, and splitting them here would render the walk
    # to each kind twice.
    return InitiativePath(predicate=build, initiative_expr=locate)


#: ``ToolSet.kind_tables`` of the built-in tools.
CONTENT_KIND_TABLES: dict[str, str] = BUILTIN_TOOLS.kind_tables


def webhook_subscription_path() -> InitiativePath:
    """A subscription is reached by whoever can reach what it watches.

    Naming an initiative makes it that initiative's integration config, seen and
    managed by its members exactly like the content it reports on — the same gate
    as everything else in a guild, not a private note belonging to whoever typed
    the URL.

    Naming NO initiative is the guild-wide case, and there the ordinary
    ``initiative_access`` answer is wrong: a NULL means "the initiative gate has
    nothing to decide", which admits any member. A guild-wide subscription
    reports across every initiative, so reaching it is the holder of
    ``AdminSurface.webhooks``'s — the admin rung, which already spans them — or
    an installed plug-in's whose token is not narrowed to one initiative, acting
    as itself or for a member who holds that surface. A plug-in sees and changes only the
    subscriptions it registered (the ``plugin_scope_*`` policies), and what one
    delivers is capped by where the plug-in is placed and the scopes it holds.
    """
    return InitiativePath(
        predicate=lambda t, w: (
            f"(CASE WHEN {t}.initiative_id IS NULL "
            f"THEN ({_P.system} OR {_P.holds(AdminSurface.webhooks)}"
            f" OR {_P.unnarrowed_install(AdminSurface.webhooks)}) "
            f"ELSE {_access(f'{t}.initiative_id', w)} END)"
        ),
        initiative_expr=lambda r: f"{r}.initiative_id",
    )


def _entry_sharing(t: str) -> str:
    """Gate 4 for reading the search index, where one search passes over
    thousands of entries: the reader's shares, read once.

    The index's own trigger deletes an entry by its key as the content is
    saved, and that reads under this policy too. It asks of the one entry
    rather than reading every share for each row saved."""
    named = f"{t}.dac_tool", f"{t}.dac_id", f"{t}.initiative_id"
    return (
        f"(CASE WHEN pg_trigger_depth() > 0 THEN {_resource_call(*named, False)}"
        f" ELSE {shared_to_read(*named)} END)"
    )


def _named_tool_gate(
    t: str, write: bool, tools: ToolSet, sharing: str | None = None
) -> str:
    """Gates 3 and 4 for a row that names its governing tool: a search entry,
    a change in the change log.

    Every other table has one governing tool rendered into its policy. These
    rows name their own in ``dac_tool``, so the switch and the role key are a
    lookup over that column, and rows naming none (the guild's vocabulary)
    answer to no role. The CASE picks only the key; the role check is one call,
    since a call per arm is what a parsed policy pays for, on every connection.

    A row outlives the content it describes by as long as the sweep takes, so
    it answers the same three questions the source does rather than trusting
    that it was right when it was written.
    """
    # The switch no longer needs an arm per tool: the pair the standing carries
    # is ``<initiative>:<tool>``, and the row names its own tool in a column.
    switch = (
        f"({_P.reaches_everything} OR {t}.initiative_id IS NULL"
        f" OR {t}.dac_tool IS NULL"
        f" OR ({t}.initiative_id::text || ':' || {t}.dac_tool)"
        f" = ANY ({_P.in_this_guild('enabled_tools')}))"
    )
    if tools.installed:
        installed = sql_values(tool.kind for tool in tools.installed)
        switch = (
            f"({switch} AND ({t}.dac_tool IS NULL OR {t}.dac_tool NOT IN ({installed})"
            f" OR {tool_present(f'{t}.dac_tool', write)}))"
        )
    key_arms = " ".join(
        f"WHEN '{tool.kind}' THEN '{tool.view_permission}'" for tool in tools
    )
    key = f"(CASE {t}.dac_tool {key_arms} END)"
    defaults = sql_values(tool.kind for tool in tools if tool.spec.on_by_default)
    role = (
        f"({key} IS NULL OR initiative_role_permits({t}.initiative_id, "
        f"{gucs.USER_ID}, {key}, {t}.dac_tool IN ({defaults}), {STANDING}))"
    )
    sharing = sharing or _resource_call(
        f"{t}.dac_tool", f"{t}.dac_id", f"{t}.initiative_id", write
    )
    return f"({switch} AND {role} AND {sharing})"


def plugin_kinds(tools: ToolSet) -> tuple[str, ...]:
    """Each kind the community's tool plug-ins bring."""
    return tuple(
        kind
        for tool in tools.installed
        for kind in (tool.kind, *(child.value for child in tool.children))
    )


def plugin_entry_written(t: str, tools: ToolSet) -> str:
    """The community admin writes a search entry about a tool plug-in's row
    only while that row reads as there."""
    return _entity_readable(
        f"{t}.entity_type", f"{t}.entity_id", (), "true", asked=plugin_kinds(tools)
    )


def _unstamped_leg(t: str, kind_column: str, id_column: str, tools: ToolSet) -> str:
    """An entry that stamps no sharing, about a kind no sharing governs (a
    collection, a folder, a tag), a comment on one or a tool plug-in's row, is reached as the
    row it describes is. A comment is asked of :data:`ENTITY_ACCESS_FN`, which
    reads it the same way and plans the comment's read rule inside itself,
    rather than every kind a comment is said on into each search."""
    tables = {k.value: k.table for k in tools.child_kinds if k.standalone}
    tables |= {"folder": "folders", "tag": "tags"}
    kind, entity = f"{t}.{kind_column}", f"{t}.{id_column}"
    otherwise = f"({kind} <> 'comment' OR {_entity_call(kind, entity, False, False)})"
    reached = _entity_readable(
        kind, entity, tables.items(), otherwise, asked=plugin_kinds(tools)
    )
    return f"({t}.dac_tool IS NOT NULL OR {reached})"


#: Item tables not every reader of their tool reads: each row is reached as
#: itself, its own RESTRICTIVE read deciding (``app.db.guild_ddl``), and a row
#: about one, in the search index or the change log, is reached as that row is.
OWN_READ_TABLES: frozenset[str] = frozenset({"form_responses"})


def _own_read_leg(t: str, kind_column: str, id_column: str, *, by_table: bool) -> str:
    """A search entry or a change about a row of :data:`OWN_READ_TABLES` is
    reached as that row is; the system engine reaches every one, a change
    about a row that is gone included. ``by_table`` names the row by its table
    (the change log) rather than its kind (the index)."""
    tables = {
        (table if by_table else KIND_BY_TABLE[table].value): table
        for table in sorted(OWN_READ_TABLES)
    }
    reached = _entity_readable(
        f"{t}.{kind_column}", f"{t}.{id_column}", tables.items(), "true"
    )
    return f"({_P.system} OR {reached})"


def named_tool_path(
    tools: ToolSet,
    entity: tuple[str, str] | None = None,
    *,
    table_named: tuple[str, str] | None = None,
) -> InitiativePath:
    """A row about content, reached exactly like the content it describes: the
    search index, and the change log.

    It stores ``initiative_id`` and its governing ``dac_tool``/``dac_id``
    directly, so unlike ``personal_items`` this needs no per-type EXISTS join —
    the row was stamped by the same registries that render the source's own
    policies.

    A NULL initiative is the guild-level case (a guild calendar): the
    initiative gate has nothing to decide, and these are rows every member
    already sees everywhere else in the app. It is not an ungated leg — a row
    carrying a ``dac_tool`` still answers to sharing, and reaching this schema
    at all is the guild gate.

    ``entity`` names the columns an entry names its thing by, for the index:
    an entry about a kind no sharing governs, or a comment on one, is reached
    as that row is. ``table_named`` names the columns a change names its row
    by, as its table, for the change log. Either way an entry about a row of
    :data:`OWN_READ_TABLES` is reached as that row is.
    """

    def predicate(t: str, w: bool) -> str:
        gate = (
            f"(CASE WHEN {t}.initiative_id IS NULL "
            f"THEN true "
            f"ELSE {_access(f'{t}.initiative_id', w)} END)"
        )
        if table_named is not None:
            own = _own_read_leg(t, *table_named, by_table=True)
            return f"({gate} AND {own})"
        if entity is None:
            return gate
        own = _own_read_leg(t, *entity, by_table=False)
        return f"({gate} AND {_unstamped_leg(t, *entity, tools)} AND {own})"

    return InitiativePath(
        predicate=predicate,
        initiative_expr=lambda r: f"{r}.initiative_id",
        # The index stores the governing pair, so the legs need no join. Which
        # tool governs an entry differs per row, so the two that name a tool are
        # a CASE over it rather than a rendered constant.
        dac=DacPath(
            predicate=lambda t, c, w: _named_tool_gate(
                t,
                w,
                tools,
                _entry_sharing(t) if entity is not None and c == "SELECT" else None,
            )
        ),
    )


def revisions_path(tools: ToolSet) -> InitiativePath:
    """A revision is read by whoever :data:`REVISION_READABLE_FN` admits, for
    every command, so naming a version is for the same people; inserting is
    the trigger's (``guild_ddl._WRITTEN_BY``). One call, so the table's
    policies stay a few hundred bytes on every connection that writes
    content, which opens this table through the trigger."""

    def predicate(t: str, w: bool) -> str:
        return (
            f"{REVISION_READABLE_FN}({t}.item_kind, {t}.item_id, {t}.initiative_id,"
            f" {t}.dac_tool, {t}.dac_id, {t}.source, {t}.source_row, {STANDING})"
        )

    return InitiativePath(
        predicate=predicate, initiative_expr=lambda r: f"{r}.initiative_id"
    )


def uploads_path() -> InitiativePath:
    """A stored file is reached through the initiative whose content shows it.

    Until it is saved into something (``claimed_at`` NULL) only its uploader
    reaches it. Once claimed, its ``initiative_id`` is gated like any
    :func:`direct` row, and a NULL there is content belonging to the whole
    guild — a guild calendar and what hangs off it — which every member reads.

    A version or thumbnail of an uploaded file (``file_id`` set) is reached,
    besides, only where its file is: the walk to the ``files`` row runs that
    row's own policy, as :func:`via` does for a child.
    """
    return InitiativePath(
        predicate=lambda t, w: (
            f"((CASE WHEN {t}.claimed_at IS NULL"
            f" THEN (({t}.created_by_kind = 'member'"
            f" AND {t}.created_by = {gucs.USER_ID.once}) OR {_P.system})"
            f" ELSE {_access(f'{t}.initiative_id', w)} END)"
            f" AND ({t}.file_id IS NULL"
            f" OR EXISTS (SELECT 1 FROM files WHERE files.id = {t}.file_id)))"
        ),
        initiative_expr=lambda r: f"{r}.initiative_id",
    )


#: The built-in tools the paths written by hand name.
_PROJECTS = BUILTIN_TOOLS.by_kind[Tool.project.value]
_POSTS = BUILTIN_TOOLS.by_kind[Tool.post.value]
_FORMS = BUILTIN_TOOLS.by_kind[Tool.form.value]
#: Collections are part of Files.
_FILES = BUILTIN_TOOLS.by_kind[Tool.file.value]


def evidence_path() -> InitiativePath:
    """A stored object is reached exactly as the one parent it names is: a
    community report by those who settle it, an operations case by those in
    the initiative its task is in.

    Reading walks to the parent, whose own policy answers. Writing asks the
    parent's own write question: full access for a report, the case task's
    initiative for a case. A case is reached through its task, as
    ``intake_cases`` is.
    """
    report_walk = (
        "EXISTS (SELECT 1 FROM moderation_reports mr WHERE mr.id = {t}.report_id"
    )
    case = via_item(_PROJECTS, "tasks", "case_task_id")

    def predicate(t: str, w: bool) -> str:
        if not w:
            report = report_walk.format(t=t) + ")"
        else:
            report = (
                report_walk.format(t=t) + f" AND {_full_access('mr.initiative_id', w)})"
            )
        return (
            f"(CASE WHEN {t}.report_id IS NOT NULL THEN {report}"
            f" ELSE {case.predicate(t, w)} END)"
        )

    return InitiativePath(
        predicate=predicate,
        initiative_expr=lambda r: (
            f"COALESCE((SELECT mr.initiative_id FROM moderation_reports mr "
            f"WHERE mr.id = {r}.report_id), {case.initiative_expr(r)})"
        ),
    )


def email_addresses_path() -> InitiativePath:
    """An address is reached as what takes its mail is. A project's or a
    calendar's is read by whoever reads that row, and naming it asks to write
    the row, sharing included: one :data:`ENTITY_ACCESS_FN` call. An
    install's is read by every member, as the install is, and named by the
    seat, which installs it, while the deployment leaves plug-ins open.
    """

    def predicate(t: str, w: bool) -> str:
        project = _entity_call(f"'{Tool.project.value}'", f"{t}.project_id", w, w)
        calendar = _entity_call(f"'{Tool.calendar.value}'", f"{t}.calendar_id", w, w)
        install = seat_write(SURFACE_PLUGINS) if w else "true"
        return (
            f"(CASE WHEN {t}.project_id IS NOT NULL THEN {project}"
            f" WHEN {t}.calendar_id IS NOT NULL THEN {calendar}"
            f" ELSE {install} END)"
        )

    return InitiativePath(
        predicate=predicate,
        initiative_expr=lambda r: (
            f"COALESCE((SELECT p.initiative_id FROM projects p "
            f"WHERE p.id = {r}.project_id), (SELECT c.initiative_id "
            f"FROM calendars c WHERE c.id = {r}.calendar_id))"
        ),
    )


def _collection_writer(initiative: str) -> str:
    """Changing a collection: the Files switch on in its initiative, and a role
    there that creates files. Its own sharing is none, so nothing else."""
    return (
        f"({tool_switched_on(f"':{_FILES.kind}'", initiative, _P)}"
        f" AND initiative_role_permits({initiative}, {gucs.USER_ID}, "
        f"'{_FILES.create_permission}', false, {STANDING}))"
    )


def properties_path() -> InitiativePath:
    """Who may read and define properties, by the definition's owner.

    * A tool's property: read by whoever reads the tool, and written, as the
      items inside it are, by whoever may write the tool: one
      :data:`ENTITY_ACCESS_FN` call, which reads the tool as the writer does,
      its sharing included. No key ties the tool to the definition, so a
      write also asks that the tool is in the definition's initiative
      (:data:`ENTITY_INITIATIVE_FN`), none for a community's own row.
    * A collection's: read only by whoever sees the collection — one
      ``EXISTS`` into it, whose own policy answers — and written only by
      whoever may change it (:func:`_collection_writer`).
    * A plug-in's: declared by its manifest and kept by its install, which
      alone writes it besides the system engine. It belongs to no
      initiative, and anybody in the community reads it, as they read which
      plug-ins are installed.
    * A form version's (a question): read by whoever reads the version, and
      written as the version is, by whoever may write the form.
    """
    question = via_item(_FORMS, "form_versions", "form_version_id")

    def owner_sharing(t: str, c: str, w: bool) -> str | None:
        # Reading is the version's own SELECT policy, reached by the walk
        # above; only a write asks the form's sharing.
        if c == "SELECT":
            return None
        form = (
            f"(SELECT fv.form_id FROM form_versions fv"
            f" WHERE fv.id = {t}.form_version_id)"
        )
        return (
            f"({t}.form_version_id IS NULL OR {ENTITY_ACCESS_FN}('{_FORMS.kind}',"
            f" {form}, false, {_sql_bool(w)}, {STANDING}))"
        )

    def predicate(t: str, w: bool) -> str:
        seen = (
            f"{_access(f'{t}.initiative_id', w)}"
            f" AND EXISTS (SELECT 1 FROM collections c WHERE c.id = {t}.owner_id)"
        )
        if w:
            seen += f" AND {_collection_writer(f'{t}.initiative_id')}"
        tool = (
            f"{ENTITY_ACCESS_FN}({t}.owner, {t}.owner_id, {_sql_bool(w)},"
            f" {_sql_bool(w)}, {STANDING})"
        )
        if w:
            tool = (
                f"({tool} AND {ENTITY_INITIATIVE_FN}({t}.owner, {t}.owner_id)"
                f" IS NOT DISTINCT FROM {t}.initiative_id)"
            )
        plugin = (
            f"({_P.system} OR ({t}.install_id = {_P.install_id} AND {_P.this_guild}"
            f" AND {_P.auth_ok}))"
            if w
            else "true"
        )
        return (
            f"(CASE WHEN {t}.install_id IS NOT NULL THEN {plugin}"
            f" WHEN {t}.form_version_id IS NOT NULL THEN {question.predicate(t, w)}"
            f" WHEN {t}.owner = 'collection' THEN ({seen})"
            f" ELSE {tool} END)"
        )

    return InitiativePath(
        predicate=predicate,
        initiative_expr=lambda r: (
            f"COALESCE({r}.initiative_id, {question.initiative_expr(r)})"
        ),
        parents=_no_parents,
        dac=DacPath(predicate=owner_sharing),
    )


def collections_path() -> InitiativePath:
    """A collection is seen through its files and changed by the initiative's
    file makers.

    Reading is one ``EXISTS`` into its entries joined to their files, whose
    own read policy answers: whoever can open a file in it sees it, and
    nobody else but the community's administration and the system engine. The
    join is what asks it, since an entry alone reads for every member of the
    initiative (:func:`collection_files_path`). Writing asks membership
    at write level, and, in the slot a tool's sharing takes, the writer rule
    (:func:`_collection_writer`) — on INSERT too, since there is no sharing
    for a new one to lack.
    """

    def predicate(t: str, w: bool) -> str:
        if w:
            return _access(f"{t}.initiative_id", True)
        return (
            f"({_P.system_or_admin} OR EXISTS (SELECT 1 FROM collection_files cf "
            f"JOIN files f ON f.id = cf.file_id WHERE cf.collection_id = {t}.id))"
        )

    return InitiativePath(
        predicate=predicate,
        initiative_expr=lambda r: f"{r}.initiative_id",
        parents=_no_parents,
        dac=DacPath(
            predicate=lambda t, c, w: (
                None if c == "SELECT" else _collection_writer(f"{t}.initiative_id")
            )
        ),
    )


def collection_files_path() -> InitiativePath:
    """A collection's entry reads as its file — one ``EXISTS`` into ``files``,
    whose own policy answers — and to every member of its initiative besides,
    who may know a file is there without opening it (``app.db.presence``):
    an entry is two ids. Adding or taking one out is changing the collection,
    in the entry's own initiative — which the keys hold to be the
    collection's and the file's — with the file in sight.
    """

    def predicate(t: str, w: bool) -> str:
        walk = f"EXISTS (SELECT 1 FROM files WHERE files.id = {t}.file_id)"
        if not w:
            return f"({walk} OR {present_to_member(f'{t}.initiative_id')})"
        return (
            f"({_access(f'{t}.initiative_id', True)} AND {walk}"
            f" AND {_collection_writer(f'{t}.initiative_id')})"
        )

    return InitiativePath(
        predicate=predicate,
        initiative_expr=lambda r: f"{r}.initiative_id",
        parents=lambda r: _one_parent("collections", f"{r}.collection_id"),
    )


def folders_path() -> InitiativePath:
    """A folder, and which folder a tool's row is in, by the tool the row here
    names: read by every member of the initiative who has the tool, and changed
    by whoever makes things in it. Neither write asks after what is in the
    folder: deleting one moves out of it what its deleter can't open.

    Which folders a person is shown depends on what is anywhere under them,
    which a policy on the table that holds the tree cannot ask of itself:
    ``app.services.tenant.folders.visible_ids`` answers it for every read.
    """
    creates = " ".join(
        f"WHEN '{tool.value}' THEN '{tool.create_permission}'" for tool in FOLDER_TOOLS
    )

    def sharing(t: str, c: str, w: bool) -> str:
        on = tool_switched_on(f"':' || {t}.tool", f"{t}.initiative_id", _P)
        if c == "SELECT":
            return on
        return (
            f"({on} AND initiative_role_permits({t}.initiative_id, {gucs.USER_ID}, "
            f"(CASE {t}.tool {creates} END), false, {STANDING}))"
        )

    return replace(direct(), dac=DacPath(predicate=sharing))


@lru_cache(KEPT_TOOL_SETS)
def _paths(tools: ToolSet) -> dict[str, InitiativePath]:
    """:func:`paths_for`, once per tool set, for a path that walks to
    another table's."""
    return paths_for(tools)


def content_kind_path(tools: ToolSet) -> InitiativePath:
    """A row about one piece of content, reached exactly like the content
    itself: ``(entity_type, entity_id)`` is the pair the entity function takes,
    and every content kind is one of its arms. Writing the row asks nothing of
    sharing beyond reading."""

    def folded(t: str, w: WriteFlag, sw: WriteFlag) -> str:
        return _entity_call(f"{t}.entity_type", f"{t}.entity_id", w, sw)

    def locate(r: str) -> str:
        arms = " ".join(
            f"WHEN '{etype}' THEN "
            f"(SELECT {initiative_of(tbl, 're', paths=_paths(tools))} FROM {tbl} re"
            f" WHERE re.id = {r}.entity_id)"
            for etype, tbl in tools.kind_tables.items()
        )
        return f"(CASE {r}.entity_type {arms} END)"

    return InitiativePath(
        predicate=lambda t, w: folded(t, w, False),
        initiative_expr=locate,
        folded=folded,
    )


@lru_cache(KEPT_TOOL_SETS)
def paths_for(tools: ToolSet) -> dict[str, InitiativePath]:
    """table -> how its rows resolve an initiative for initiative_access(...),
    for a community with ``tools``. THE source of truth: the rendered RLS DDL
    (``app.db.guild_ddl``) derives from it, so a new initiative-scoped table is
    declared here exactly once."""
    return {
        # Every tool's table: its own initiative_id column. A calendar or a contact
        # may name no initiative, being made for the whole guild.
        **{
            tool.table.name: (
                direct_or_guild(tool) if tool.spec.community_rows else direct(tool)
            )
            for tool in tools
        },
        "properties": properties_path(),
        # Sharing itself. It carries no sharing leg of its own: resource_access
        # reads this table, so a policy here that called it would not resolve.
        # ``direct()`` derives none, because the table is no tool's own.
        "resource_grants": direct(),
        # Who asked for a resource, and the answer: the initiative's gate, with
        # who reads and writes which rows narrowed in ``app.db.guild_ddl``.
        "share_requests": direct(),
        # The change log itself, read like the content each change describes: a
        # person reads a change only where they can open the tool instance that
        # governs it (``dac_tool``/``dac_id``, stamped by the capture trigger), as
        # with the search index. The poller and the levels pass read it as the
        # system, so a subscription's reach is still the scope it names (see
        # outbox_poller's module docstring). Writing is the capture trigger's alone
        # (app.db.guild_ddl._WRITTEN_BY).
        "event_outbox": named_tool_path(
            tools, table_named=("resource_type", "resource_id")
        ),
        # An item's history, read by whoever can edit the item now, could reach
        # where each change was made, and can read what it names. Written by
        # the capture trigger (app.db.guild_ddl._WRITTEN_BY).
        "revisions": revisions_path(tools),
        # The events installed plug-ins emit, scoped by the initiative an event names
        # like the change log beside it. Written by the system engine alone
        # (app.db.guild_ddl._WRITTEN_BY) and read by the poller.
        "plugin_event_outbox": direct(),
        # The search index. Derived from the content tables, and gated like them.
        "search_entries": named_tool_path(tools, entity=("entity_type", "entity_id")),
        # Integration config, reached by whoever can reach what it watches.
        "webhook_subscriptions": webhook_subscription_path(),
        "invite_grants": administration_path(),
        # Stored files, reached through the initiative whose content shows them.
        "uploads": uploads_path(),
        # Reports a community settles. Reached by whoever already sees everything
        # in the initiative, plus the guild admin — see direct_full_access.
        "moderation_reports": direct_full_access(),
        "moderation_report_reporters": via_full_access(
            "moderation_reports", "report_id"
        ),
        "moderation_actions": direct_full_access(),
        # Every tool's item tables, each read and written as its parent in the tool
        # is: one hop to the tool's table, or two through the item that keys it.
        # A wiki's page tree is a column on its pages, not a second path: every page
        # is reached exactly as hard as the wiki, however deep it sits.
        **item_paths(tools),
        # Seen through their files, changed by the initiative's file makers.
        "collections": collections_path(),
        "collection_files": collection_files_path(),
        "folders": folders_path(),
        "folder_items": folders_path(),
        # The operations community's own tables, kept out of the Projects record:
        # they point at a project or a task for the work they route, not as part of
        # it. Where a stream of operations work lands is reached by whoever can
        # reach the project it names, which is the initiative that does the work.
        "intake_bindings": via(_PROJECTS, "project_id"),
        # A case is read exactly as hard as the task it describes, so it hangs off
        # the task rather than off the project column it is keyed by.
        "intake_cases": via_item(_PROJECTS, "tasks", "task_id"),
        # The votes for an idea are read as hard as the task that is the idea.
        "idea_votes": via_item(_PROJECTS, "tasks", "task_id"),
        # What a person attached: reached as its report or its case is.
        "evidence": evidence_path(),
        # Where email to the community lands: reached as its project, its
        # calendar or its install is.
        "email_addresses": email_addresses_path(),
        # A vote's poll_id is keyed with its option to the option, not to the poll,
        # so no key leads to the poll: the vote walks to its post by the id alone.
        "post_poll_votes": via_item(_POSTS, "post_polls", "poll_id"),
        # Every property's value, on any tool and sub-tool and
        # on an install, by (entity_type, entity_id).
        "property_values": property_values_path(tools),
        # A tag on any tool and sub-tool, by (entity_type, entity_id).
        "tag_values": tag_values_path(tools),
        # An initiative's views of one tool instance, or of a shared page.
        "tool_layouts": tool_layouts_path(tools),
        "initiative_pins": initiative_pins_path(tools),
        "comments": comments_path(tools),
        # Polymorphic over what it is on; gated by that thing's own path.
        "reactions": reactions_path(tools),
        "relationships": relationships_path(tools),
        # Per-user state, scoped via the entity it points at: a queued line is
        # gated like the task or the reacted-to thing it describes.
        "batched_notices": batched_notices_path(tools),
        "personal_items": content_kind_path(tools),
        "engagement_levels": content_kind_path(tools),
    }


#: Every initiative-scoped table of the built-in tools, and its path.
INITIATIVE_PATHS: dict[str, InitiativePath] = paths_for(BUILTIN_TOOLS)

# Derived — the classification follows the registry, never duplicates it.
INITIATIVE_SCOPED_TABLES: frozenset[str] = frozenset(INITIATIVE_PATHS)


@dataclass(frozen=True)
class NamedPerson:
    """A column on content that names a person. When the person leaves the
    initiative the content belongs to, or the community, they are taken off
    it (the departure section in ``guild_ddl``)."""

    table: str
    column: str
    #: The row stays and the column is emptied, rather than the row deleted.
    clear: bool = False
    #: The rows that keep the person, as a condition on ``t``, where ``%1$I``
    #: is the schema: what records something they did, rather than names them.
    kept: str | None = None
    #: Archived or trashed rows keep the person on every departure, not only
    #: on leaving the community: the row carries its own lifecycle stamp, and
    #: is read-only while it is put away.
    frozen_kept: bool = False
    #: Being named on the row subscribes the person to what it is on (an
    #: assignee to their task), rather than only recording them there.
    subscribes: bool = True


NAMED_PEOPLE: tuple[NamedPerson, ...] = (
    NamedPerson("task_assignees", "user_id"),
    # An approval stays when its approver leaves, and holds the task until
    # somebody asks another.
    NamedPerson("task_approvals", "user_id", clear=True),
    NamedPerson("calendar_event_attendees", "user_id"),
    NamedPerson("calendar_event_answers", "user_id"),
    # A signature says who signed, so it keeps them.
    NamedPerson(
        "property_values",
        "value_user_id",
        clear=True,
        kept="t.property_id IN (SELECT d.id FROM %1$I.properties d"
        " WHERE d.type::text = 'signature')",
        subscribes=False,
    ),
    NamedPerson(
        "tag_values",
        "value_user_id",
        clear=True,
        kept="t.tag_id IN (SELECT g.id FROM %1$I.tags g"
        " WHERE g.type::text = 'signature')",
        subscribes=False,
    ),
    # What somebody asked for goes with them: nobody is left to answer for.
    NamedPerson("share_requests", "user_id"),
)


def named_people(tools: ToolSet) -> tuple[NamedPerson, ...]:
    """Every column on a community's content that names a person: the
    built-in tools' (:data:`NAMED_PEOPLE`), then each person field of its
    installed tools' tables, emptied when the person leaves."""
    return (
        *NAMED_PEOPLE,
        *(
            NamedPerson(
                table.name, column.name, clear=True, frozen_kept=True, subscribes=False
            )
            for table in tools.installed_tables
            for column in table.c
            if column.info.get("field") == "user_reference"
        ),
    )


def initiative_of(
    table: str,
    row: str,
    *,
    qualify: str = "",
    paths: Mapping[str, InitiativePath] | None = None,
) -> str:
    """The initiative a row of ``table`` belongs to, as a sub-select, walked
    through the hops its policies declare. ``qualify`` goes before each table
    name (a schema). A table that names its subject as a ``(kind, id)`` pair,
    or holds its own ``initiative_id``, has no hops to walk, and answers
    through its own ``initiative_expr``. ``paths`` are a community's
    (:func:`paths_for`), the built-in tools' when not given."""
    path = (paths or INITIATIVE_PATHS)[table]
    if path.dac is None or not path.dac.via:
        return path.initiative_expr(row)
    hops = path.dac.via
    joins = f"{qualify}{hops[0][1]} h1"
    for i, (fk, parent) in enumerate(hops[1:], start=2):
        joins += f" JOIN {qualify}{parent} h{i} ON h{i}.id = h{i - 1}.{fk}"
    return (
        f"(SELECT h{len(hops)}.initiative_id FROM {joins}"
        f" WHERE h1.id = {row}.{hops[0][0]})"
    )


#: Which commands ask the sharing gate at WRITE level, for the tables that
#: deviate from the default — where every writing command does.
#:
#: An entry states what the table's own endpoints state, so the policy and the
#: service ask the same question of the same row:
#:
#: - **Nothing** for a reader's own record OF a resource — a bookmark, a view,
#:   a read receipt, a poll answer, an RSVP. Reordering and bookmarking a
#:   project, recording a view, marking a notice read, answering a poll and
#:   answering an invitation are all endpoints that take read access; the RSVP
#:   one says so in as many words ("RSVPing is answering an invitation, not
#:   editing the event").
#: - **Nothing** for comments and reactions. Responding to something is not
#:   editing it: you may answer a notice you cannot rewrite. What gates a
#:   response is whether you can reach the thing at all, plus the thread's own
#:   switch — so every command here asks at read, and the switch is the
#:   endpoint's to apply.
#:
#: Membership is a statement about the table, not about the gate: initiative
#: membership and the schema boundary still apply in full.
#: Responding to something asks nothing of write — named, so the tables that
#: are one gesture and its bookkeeping cannot drift apart.
_RESPONDING: frozenset[str] = frozenset()

DAC_WRITE_COMMANDS: dict[str, frozenset[str]] = {
    "personal_items": frozenset(),
    "post_reads": frozenset(),
    "post_poll_votes": frozenset(),
    "calendar_event_attendees": frozenset(),
    # Asking for an approval and taking one off are changes to the task; giving
    # one is answering it, which reading the task is enough for. Whose answer
    # it is, and who takes one off, the table's own guard and policy say.
    "task_approvals": frozenset({"INSERT", "DELETE"}),
    # One occurrence's answer, the same gesture as the attendee row's.
    "calendar_event_answers": frozenset(),
    # Filling a form in is answering it, not editing it: reading the form is
    # enough, and the table's own policies narrow who reaches which response.
    "form_responses": frozenset(),
    # A record that this reader was reminded, written where the reminder is
    # sent. Being told about an event is a reader's business, not a change to
    # the calendar.
    "event_reminder_dispatches": _RESPONDING,
    "comments": _RESPONDING,
    "reactions": _RESPONDING,
    # A queued line is written in the same request as what it describes. An
    # assignment's asks write of the task's sharing when it is queued
    # (``batched_notices_path`` narrows this to those rows); taking or clearing
    # it is the recipient's own business, done as them.
    "batched_notices": frozenset({"INSERT"}),
}

#: The default: a command that writes asks at write level.
ALL_WRITE_COMMANDS: frozenset[str] = frozenset({"INSERT", "UPDATE", "DELETE"})

assert DAC_WRITE_COMMANDS.keys() <= INITIATIVE_SCOPED_TABLES, (
    "DAC_WRITE_COMMANDS names a table that is not initiative-scoped: "
    f"{sorted(DAC_WRITE_COMMANDS.keys() - INITIATIVE_SCOPED_TABLES)}"
)
assert all(
    commands <= ALL_WRITE_COMMANDS for commands in DAC_WRITE_COMMANDS.values()
), "DAC_WRITE_COMMANDS names a command that does not write"


def governing_path(table: str) -> tuple[Tool, tuple[tuple[str, str], ...]] | None:
    """The tool that governs ``table``'s rows and the join chain that reaches it.

    The app-layer half of the sharing leg the policies are rendered from — one
    declaration, read two ways, so an endpoint resolving "which project does
    this task belong to, and is it shared with me" cannot answer differently
    from the policy that already decided it.

    ``()`` as the chain means the row IS the resource (``projects`` → project).
    ``None`` means no single tool governs the table: a polymorphic one, where
    the answer is a property of the row, or a configuration table that no
    tool's sharing governs.
    """
    walk = governing_walk(table, INITIATIVE_PATHS)
    return None if walk is None else (Tool(walk[0].kind), walk[1])


def governing_walk(
    table: str, paths: Mapping[str, InitiativePath]
) -> tuple[ToolRecord, tuple[tuple[str, str], ...]] | None:
    """:func:`governing_path` among ``paths``, naming the tool's record."""
    path = paths.get(table)
    if path is None or path.dac is None or path.dac.tool is None:
        return None
    return path.dac.tool, path.dac.via


def dac_asks_at_write(table: str, command: str) -> bool:
    """Whether ``table``'s sharing leg asks at write level for ``command``."""
    return command in DAC_WRITE_COMMANDS.get(table, ALL_WRITE_COMMANDS)


# ---------------------------------------------------------------------------
# Change capture: what emits, and as what
# ---------------------------------------------------------------------------
#
# One registry, holding only DEVIATIONS from the default. The default is derived:
# a table in INITIATIVE_PATHS emits, scoped by that same path, naming itself.
# So an ordinary new content table needs no entry here at all — which is the
# whole point, and why the deviations are stated rather than the members.


@dataclass(frozen=True)
class ReportsAs:
    """Report a table's changes as an update to a DIFFERENT resource.

    Some tables have an id of their own without being something a subscriber
    fetches on its own: a project's statuses, a file's version history, an
    initiative's roles, a resource's sharing. Each is a facet of the thing it
    belongs to, and saying so is what keeps every event's id resolvable — the
    parent already has a detail route, so adding one of these owes no new API
    surface.

    Junctions get this shape for free (``task_tags`` -> ``tasks.updated`` with
    ``changed = ['tags']``, derived from the composite key). This is the explicit
    form, for tables whose own primary key would otherwise make them look
    independently addressable.
    """

    #: Resource types an event from this table can name. Usually one; a grant
    #: names whichever tool it is on, so the vocabulary needs the whole set.
    resource_types: frozenset[str]
    #: Row expression yielding that resource's id.
    id_expr: RowLocator
    #: Label reported in ``changed``.
    facet: str
    #: Row expression yielding the resource TYPE, for the polymorphic case.
    #: ``None`` when ``resource_types`` holds the single constant answer.
    type_expr: RowLocator | None = None
    #: Distinguishes this report from the others a table declares, in the
    #: trigger's name. ``None`` for the ordinary one-report table, which keeps
    #: every existing trigger named exactly as it is today.
    label: str | None = None
    #: Row expression yielding the label for ``changed``, where the answer
    #: depends on the row rather than on the table. ``facet`` stays the constant
    #: the rest of the registry reads; this is what the trigger evaluates.
    facet_expr: RowLocator | None = None
    #: Every label ``facet_expr`` can yield. The static counterpart to the
    #: expression, the way ``resource_types`` is to ``type_expr`` — a subscriber
    #: names a field before any row exists, so the vocabulary has to be known without
    #: evaluating anything. Empty where ``facet`` is the whole answer.
    facet_values: frozenset[str] = frozenset()
    #: The resource types a label of ``facet_values`` can name, where that is
    #: fewer than ``resource_types``: a value's ``properties`` is on only the
    #: kinds that carry an owner's properties. A label not here names them all.
    facet_resources: Mapping[str, frozenset[str]] = field(
        default_factory=dict, compare=False
    )
    #: Row expression yielding the initiative THIS report is scoped to, where
    #: the table's own answer is not the one this report wants. A table
    #: reporting against two different resources answers this twice. The parent
    #: chain needs no counterpart — it already resolves from the resource the
    #: report names.
    initiative_expr: RowLocator | None = None
    #: The label a row going away reports under, where it differs from the one
    #: a row arriving reports under (``facet``): a junction whose direction is
    #: the news, and which a row only changing is none of. ``None`` where one
    #: label says both.
    facet_on_delete: str | None = None
    #: The chain this report carries, read off the row, where the resource it
    #: names is not where the row hangs: a file reported as added to a
    #: collection names that collection. ``None`` borrows the resource's own.
    parents: ParentsLocator | None = None
    #: The labels a row arriving and a row going add to ``changed`` beside
    #: ``facet``: a junction whose direction is news to whoever asks for it.
    #: Added rather than substituted, unlike ``facet_on_delete``, so a
    #: narrowing on ``facet`` still hears every change. ``None`` adds nothing.
    direction: tuple[str, str] | None = None
    #: Row expression yielding the user the row is about: the member who
    #: joined or left. Kept as an id in the log, and published only as a
    #: subscriber's own name for the person, to a plug-in that may read
    #: members. ``None`` names nobody.
    person: RowLocator | None = None


def reports_as(parent: str, fk: str, facet: str) -> ReportsAs:
    """Facet of one fixed parent, reached by a foreign key on the row."""
    return ReportsAs(
        resource_types=frozenset({parent}),
        id_expr=lambda r: f'{r}."{fk}"',
        facet=facet,
    )


#: The table of the row a folder's item names, as the arms of a CASE.
_FOLDER_TABLES = " ".join(
    f"WHEN '{tool.value}' THEN '{tool.plural}'" for tool in FOLDER_TOOLS
)


def grants_report_on_their_resource(tools: ToolSet) -> ReportsAs:
    """A grant is sharing ON something — report it against that something.

    ``resource_type`` holds the tool's kind and ``resource_id`` its id, so the
    event lands on the project (or file, tool plug-in's tool, …) whose access
    changed.
    That is both what a subscriber wants to hear and already resolvable, where
    the grant row's own id resolves nowhere.

    An unrecognized ``resource_type`` yields NULL from the CASE and the row is
    skipped, so the vocabulary below and what the trigger can emit stay the same
    set.
    """
    arms = " ".join(f"WHEN '{t.kind}' THEN '{t.table.name}'" for t in tools)
    return ReportsAs(
        resource_types=frozenset(t.table.name for t in tools),
        id_expr=lambda r: f"{r}.resource_id",
        facet="sharing",
        type_expr=lambda r: f"(CASE {r}.resource_type {arms} END)",
    )


def reactions_report_on_their_target() -> ReportsAs:
    """A reaction is a facet OF what it is on — report it there.

    The reaction row's own id resolves to no route (there is no
    ``/reactions/{id}`` to re-read), where the comment it lands on already has
    one. So the event says "this comment changed, facet: reactions" and the
    subscriber re-reads the comment, whose read carries the current counts.
    """
    arms = " ".join(
        f"WHEN '{target.value}' THEN '{target.table}'" for target in ReactionTarget
    )
    return ReportsAs(
        resource_types=frozenset(target.table for target in ReactionTarget),
        id_expr=lambda r: f"{r}.target_id",
        facet="reactions",
        type_expr=lambda r: f"(CASE {r}.target_type {arms} END)",
    )


def _reported_as(table: str) -> tuple[str, Callable[[str], str]]:
    """The resource an event about a row of ``table`` names, and how to reach
    its id.

    A row is not always a thing a subscriber fetches: a file's version has no
    route of its own, and its own table says so by reporting against its file. A row
    naming one (an edge end, a property value) has to name what that table
    names, or the event would carry an id nothing can re-read — so the answer
    comes from the table's own registry entry rather than from a second
    decision here.
    """
    declared = event_source(table).reports_as
    if declared is None:
        return table, lambda alias: f"{alias}.id"
    report = declared[0] if isinstance(declared, tuple) else declared
    assert isinstance(report, ReportsAs), table
    (parent,) = report.resource_types
    return parent, report.id_expr


def relationships_report_on_both_ends() -> tuple[ReportsAs, ...]:
    """An edge is a facet of BOTH things it connects, so it reports twice.

    One event would leave the other end's watchers unaware — and for a symmetric
    type there is no "main" end to pick, because the stored source is whichever
    node id sorted lower. Each event names only its own end and is scoped to
    that end's own initiative, so a subscriber is told that something it can see
    changed and re-reads it through RLS, which ANDs both ends and hands back
    only what that reader may have.

    An end that belongs to no initiative — a tag, a person — resolves NULL,
    and the capture function writes no event it cannot scope. The other end
    still reports, so the change is heard once, by the initiative it happened
    in.

    **The label comes from the primitive**, read per row: a ``part_of`` edge
    reports ``changed = ['parts']`` whatever the two things are. Storage
    moves; a subscriber's field filter does not.
    """
    facet_arms = " ".join(
        f"WHEN '{t.value}' THEN '{FACETS[t]}'" for t in RelationshipType
    )
    reports = {kind: _reported_as(ep.table) for kind, ep in ENDPOINT_KINDS.items()}

    def one(side: str) -> ReportsAs:
        type_arms = " ".join(
            f"WHEN '{kind.value}' THEN '{resource}'"
            for kind, (resource, _) in reports.items()
        )

        def id_of(r: str) -> str:
            arms = " ".join(
                f"WHEN '{kind.value}' THEN (SELECT {id_expr('rl')} "
                f"FROM {ENDPOINT_KINDS[kind].table} rl WHERE rl.id = {r}.{side}_id)"
                for kind, (_, id_expr) in reports.items()
            )
            return f"(CASE {r}.{side}_type {arms} END)"

        def init(path: InitiativePath, alias: str) -> str:
            return path.initiative_expr(alias)

        return ReportsAs(
            resource_types=frozenset(resource for resource, _ in reports.values()),
            id_expr=id_of,
            # The constant the registry reads when it needs one name for the
            # table; what the trigger evaluates is the expression below.
            facet=FACETS[RelationshipType.related_to],
            facet_expr=lambda r: f"(CASE {r}.relationship_type {facet_arms} END)",
            facet_values=frozenset(FACETS.values()),
            type_expr=lambda r: f"(CASE {r}.{side}_type {type_arms} END)",
            initiative_expr=lambda r: _relationship_end(r, side, init),
            label=side,
        )

    return (one("source"), one("target"))


def values_report_on_their_target(kinds: Iterable[str], facet: str) -> ReportsAs:
    """A value kept on a ``(entity_type, entity_id)`` pair — a property value,
    a plug-in's value — is a facet OF what it is on: report it there, as that
    thing itself. The subscriber re-reads it, and its read carries the current
    values. A pair naming none of ``kinds`` resolves to nothing, and the row is
    skipped, as is one on a thing the writer cannot see: asked of
    :data:`ENTITY_ACCESS_FN`, which keeps its plan for the session, since the
    capture asks it of every value written.
    """
    tables = {target: entity_tables(BUILTIN_TOOLS)[target] for target in kinds}
    for target, table in tables.items():
        resource, id_expr = _reported_as(table)
        if (resource, id_expr("pv")) != (table, "pv.id"):
            raise ValueError(f"{target} reports as {resource}, not as itself")
    type_arms = " ".join(
        f"WHEN '{target}' THEN '{table}'" for target, table in tables.items()
    )
    listed = ", ".join(f"'{target}'" for target in tables)

    def id_of(r: str) -> str:
        return (
            f"(CASE WHEN {r}.entity_type IN ({listed}) AND {ENTITY_ACCESS_FN}("
            f"{r}.entity_type, {r}.entity_id, false, false, {STANDING})"
            f" THEN {r}.entity_id END)"
        )

    return ReportsAs(
        resource_types=frozenset(tables.values()),
        id_expr=id_of,
        facet=facet,
        type_expr=lambda r: f"(CASE {r}.entity_type {type_arms} END)",
    )


def layouts_report_on_their_target(tools: ToolSet) -> ReportsAs:
    """A layout is a facet of the instance it is for, or of its initiative when
    it is for a shared tool or a tool plug-in's own rows; a tool plug-in's
    item's, of the row its items sit under. Whoever shows the set re-reads
    it."""
    kinds = tools.kind_tables
    tables = {
        **LAYOUT_INSTANCE_TABLES,
        **{item: kinds[parent] for item, parent in tools.item_parents.items()},
    }
    arms = " ".join(
        f"WHEN '{target}' THEN '{table}'" for target, table in tables.items()
    )
    return ReportsAs(
        resource_types=frozenset(tables.values()) | {"initiatives"},
        id_expr=lambda r: f"COALESCE({r}.tool_id, {r}.initiative_id)",
        facet="layouts",
        type_expr=lambda r: (
            f"(CASE WHEN {r}.tool_id IS NULL THEN 'initiatives'"
            f" ELSE (CASE {r}.tool {arms} END) END)"
        ),
    )


def poll_options_report_on_their_post() -> ReportsAs:
    """A poll option is a facet of the notice that asks the question.

    Its own id resolves to no route — there is no ``/poll-options/{id}`` to
    re-read — where the post already has one, and re-reading the post carries
    the whole poll back. The poll itself reports the same way through its own
    ``post_id``; this is the one hop further out.
    """
    return ReportsAs(
        resource_types=frozenset({"posts"}),
        id_expr=lambda r: (
            f"(SELECT post_polls.post_id FROM post_polls "
            f"WHERE post_polls.id = {r}.poll_id)"
        ),
        facet="poll",
    )


@dataclass(frozen=True)
class Silent:
    """This table gets no capture trigger, and why not."""

    reason: str


@dataclass(frozen=True)
class Emit:
    """This table emits, deviating from the derived default in some respect."""

    #: How a row resolves its initiative, when INITIATIVE_PATHS has no entry —
    #: i.e. the table emits but carries no initiative-member RLS.
    initiative: RowLocator | None = None
    #: The row belongs to no initiative at all and a NULL is EXPECTED. Only ever
    #: correct for a table every guild member can already read.
    guild_wide: bool = False
    #: Report against a parent resource instead of naming this table. A tuple
    #: emits one event per entry — for a row that is a facet of more than one
    #: thing, so every surface it shows on is told to re-read. A function is
    #: the report in a community with the tools it is given.
    reports_as: (
        ReportsAs | tuple[ReportsAs, ...] | Callable[[ToolSet], ReportsAs] | None
    ) = None
    #: Publish this table's own events under this resource type instead of the
    #: table's name, for a table whose API segment differs from it. Keeps the
    #: readback rule (``resource_type`` -> the detail route that serves the id)
    #: derivable without a second route. Meaningless beside ``reports_as``,
    #: which names its parent instead.
    resource_type: str | None = None
    #: While this row expression holds, the row is not news: it emits nothing,
    #: and the moment it stops holding is reported as a create (the moment it
    #: starts, as a delete). For content that exists before it is anybody
    #: else's business — a notice still being drafted, which its author can
    #: reach and nobody else can. The same shape as the soft-delete rule the
    #: trigger already applies, read from the other end.
    quiet_when: RowLocator | None = None
    #: This table's events name no actor. For a gesture whose author is the
    #: private part of it: an event still says the thing moved, which is what a
    #: reader needs to re-read it, and says nothing about who moved it.
    anonymous: bool = False
    #: Only a row this row expression holds for is news: a change emits when
    #: it holds for the row before or after it, and a row it never holds for
    #: emits nothing. Rendered as the capture triggers' ``WHEN``, so the rest
    #: of the table's writes never call the capture function. For a table
    #: whose rows only some readers are shown.
    when: RowLocator | None = None
    #: Whether a change here is history of the item it counts for
    #: (``app.models.tenant.revision``): False for one about the item rather
    #: than in it, or a row expression for a table only some of whose rows
    #: are. See :func:`history_rule` for the tables that never are.
    history: bool | RowLocator = True


#: The table of each built-in owner of properties.
_PROPERTY_OWNER_TABLES = {
    owner: entity_tables(BUILTIN_TOOLS)[owner]
    for owner in BUILTIN_TOOLS.property_owners
}

#: table -> how it deviates. Anything absent takes the derived default.
EVENT_SOURCES: dict[str, Emit | Silent] = {
    # -- Silent ------------------------------------------------------------
    "event_outbox": Silent("the log cannot log itself"),
    "revisions": Silent("history of the content it records"),
    "plugin_event_outbox": Silent("delivered by the poller as events of its own"),
    # What one member did with their own UI, not a change to the initiative's
    # content, so every subscription would pay for pure noise.
    "search_entries": Silent("derived index, rebuilt from the content it mirrors"),
    "engagement_levels": Silent("derived ranking, rewritten by the hourly pass"),
    "personal_items": Silent(
        "one member's own opens, bookmarks, subscriptions and order"
    ),
    "batched_notices": Silent("internal batching bookkeeping"),
    "event_reminder_dispatches": Silent("internal reminder bookkeeping"),
    "webhook_subscriptions": Silent(
        "integration config; it reports on content, not on itself"
    ),
    "intake_bindings": Silent("routing config; it reports on no content"),
    "invite_grants": Silent("an invite's terms; redeeming it is recorded"),
    "share_requests": Silent(
        "a person asking; the sharing an answer writes is what changes"
    ),
    "moderation_reports": Silent("who reported whom is not an automation signal"),
    "moderation_report_reporters": Silent("the reporters behind one report"),
    "moderation_actions": Silent("the moderation log, read on its own surface"),
    "intake_cases": Silent("the key -> task map; the task is what a subscriber hears"),
    "idea_votes": Silent("who voted; the vote sweep tells voters what moved"),
    "uploads": Silent("a stored file; the content showing it is what changed"),
    "evidence": Silent("an attached file; its case or report is what changed"),
    "email_addresses": Silent("routing config; it reports on no content"),
    # -- Guild-level tables that emit ---------------------------------------
    # The structural initiative tables are deliberately exempt from
    # initiative-member RLS (a membership table gated by the membership check it
    # backs would recurse), and that exemption must not also mean "invisible to
    # every automation" — creating an initiative, adding a member, changing a
    # role are all things a subscriber acts on. They get a capture trigger and
    # nothing else; no policy is rendered from this registry. The outbox row
    # carries a real initiative_id, so RLS scopes the EVENT normally.
    "initiatives": Emit(initiative=lambda r: f"{r}.id"),
    # Joining and leaving are news of their own, and so is who it was; the
    # roster is still ``members`` to everyone who narrows on it.
    "initiative_members": Emit(
        initiative=lambda r: f"{r}.initiative_id",
        reports_as=replace(
            reports_as("initiatives", "initiative_id", "members"),
            direction=("member_added", "member_removed"),
            person=lambda r: f'{r}."user_id"',
        ),
    ),
    "initiative_roles": Emit(
        initiative=lambda r: f"{r}.initiative_id",
        reports_as=reports_as("initiatives", "initiative_id", "roles"),
    ),
    "initiative_rules": Emit(
        initiative=lambda r: f"{r}.initiative_id",
        reports_as=reports_as("initiatives", "initiative_id", "roles"),
    ),
    # A pin is part of how the initiative is laid out: its list changes for
    # everyone who reads the initiative.
    "initiative_pins": Emit(
        reports_as=reports_as("initiatives", "initiative_id", "pins"),
        history=False,
    ),
    # -- Guild-wide: no initiative at all -----------------------------------
    # The row carries a NULL initiative_id, which the access function reads as
    # "the initiative gate has nothing to decide" and admits for any guild
    # member. Correct here rather than weakening: tags are already readable by
    # every member of the guild, run through most flows, and an automation that
    # cannot see them is missing an ordinary trigger. The envelope carries ids
    # and column names only, never values.
    #
    # The trigger is told a NULL is expected here specifically, so an
    # initiative-scoped row whose lookup fails still means "skip".
    "tags": Emit(guild_wide=True),
    # -- Not news yet -------------------------------------------------------
    # A draft is reachable by the people who could edit it and nobody else, and
    # the board it will appear on has not changed. Publication is the event,
    # from whichever of the two places does it — posted outright, or stamped by
    # the scheduler.
    # ``published_at`` is the fact, where ``scheduled_for`` is only the
    # intention — the same column ``is_published_clause`` reads.
    "posts": Emit(quiet_when=lambda r: f"{r}.published_at IS NULL"),
    # Installed plug-ins, same reasoning: the install row is guild-wide knowledge
    # (every member's sidebar lists it), so its lifecycle emits guild-wide too.
    # A subscriber hears an install appear, change (``config_state`` moving is
    # the moment a plug-in becomes usable), or go away, and re-reads current state
    # through the API like any other event. Published as ``plugins`` because that
    # is the segment the install's detail route lives at (``/plugins/{id}``).
    "guild_plugins": Emit(guild_wide=True, resource_type="plugins"),
    # -- Facets of their parent ---------------------------------------------
    "task_statuses": Emit(reports_as=reports_as("projects", "project_id", "statuses")),
    "task_types": Emit(reports_as=reports_as("projects", "project_id", "types")),
    # An approval is read with its task. Who answered is the approver's own
    # record, not something the task's history puts back.
    "task_approvals": Emit(
        reports_as=reports_as("tasks", "task_id", "approvals"), history=False
    ),
    # A tool's or a collection's properties are read with their owner, not at
    # an address of their own, and a change to one reports as its
    # ``properties``. A plug-in's is its manifest's, a form version's is its
    # form's questions, and a tool plug-in's tool is no built-in resource:
    # each reports as nothing.
    "properties": Emit(
        reports_as=ReportsAs(
            resource_types=frozenset(_PROPERTY_OWNER_TABLES.values()),
            id_expr=lambda r: (
                f"(CASE WHEN {r}.owner IN ({listed(_PROPERTY_OWNER_TABLES)})"
                f" THEN {r}.owner_id END)"
            ),
            facet="properties",
            type_expr=lambda r: (
                f"(CASE {r}.owner "
                + " ".join(
                    f"WHEN '{owner}' THEN '{table}'"
                    for owner, table in _PROPERTY_OWNER_TABLES.items()
                )
                + " END)"
            ),
        )
    ),
    # A layout is read in its instance's set, or its initiative's for a shared
    # tool, so a change reports as that. How a thing is shown is not what it
    # says, so it is no part of its history.
    "tool_layouts": Emit(reports_as=layouts_report_on_their_target, history=False),
    # An answer is read with the event it answers, as its attendees are.
    "calendar_event_answers": Emit(
        reports_as=reports_as("calendar_events", "calendar_event_id", "answers")
    ),
    "file_versions": Emit(reports_as=reports_as("files", "file_id", "versions")),
    # A form's versions are read with the form, and are its own record of the
    # questions it asked (the Versions tab), so they are no part of its history.
    "form_versions": Emit(
        reports_as=reports_as("forms", "form_id", "versions"), history=False
    ),
    # A file going into a collection or out of one changes the collection's
    # list, and is news about the file too: which file, which collection, and
    # which way, the collection in the file's chain.
    "collection_files": Emit(
        reports_as=(
            reports_as("collections", "collection_id", "files"),
            ReportsAs(
                resource_types=frozenset({"files"}),
                id_expr=lambda r: f"{r}.file_id",
                facet="added_to_collection",
                facet_on_delete="removed_from_collection",
                parents=lambda r: _one_parent("collections", f"{r}.collection_id"),
                label="file",
            ),
        )
    ),
    # Folders are read as their initiative's one list, like its pins.
    "folders": Emit(
        reports_as=reports_as("initiatives", "initiative_id", "folders"),
        history=False,
    ),
    # Where a thing is kept is news about it, and part of its history.
    "folder_items": Emit(
        reports_as=ReportsAs(
            resource_types=frozenset(tool.plural for tool in FOLDER_TOOLS),
            id_expr=lambda r: f"{r}.item_id",
            facet="folder",
            type_expr=lambda r: f"(CASE {r}.tool {_FOLDER_TABLES} END)",
        )
    ),
    # A draft page is read only by the wiki's writers, so like an unpublished
    # notice it is not news until it is finished.
    "wiki_pages": Emit(quiet_when=lambda r: f"{r}.is_draft"),
    # Who may reach a thing is not what it says: no part of its history.
    "resource_grants": Emit(reports_as=grants_report_on_their_resource, history=False),
    "post_polls": Emit(reports_as=reports_as("posts", "post_id", "poll")),
    "post_poll_options": Emit(reports_as=poll_options_report_on_their_post()),
    # A vote is the one gesture whose author is the private half of it — a poll
    # may be anonymous. So it reports as the notice being answered, like the
    # poll and its options do, and names nobody: a reader hears the tallies
    # moved and re-reads the post, which is where the results live anyway. One
    # rule for every poll, rather than a flag that can be got wrong per poll.
    "post_poll_votes": Emit(
        reports_as=poll_options_report_on_their_post(), anonymous=True
    ),
    "reactions": Emit(reports_as=reactions_report_on_their_target()),
}

_SILENT: frozenset[str] = frozenset(
    t for t, source in EVENT_SOURCES.items() if isinstance(source, Silent)
)

# The tables the capture trigger is installed on: initiative-scoped content,
# plus the guild-level tables that declared themselves emitters, minus whatever
# declared itself silent.
EVENTED_TABLES: frozenset[str] = (
    INITIATIVE_SCOPED_TABLES
    | frozenset(t for t, source in EVENT_SOURCES.items() if isinstance(source, Emit))
) - _SILENT


def event_source(table: str) -> Emit:
    """How ``table`` emits — its declared deviations, or the derived default."""
    source = EVENT_SOURCES.get(table)
    return source if isinstance(source, Emit) else Emit()


def history_rule(table: str) -> bool | RowLocator:
    """Whether ``table``'s changes write revisions, or the row expression
    saying which of its rows do.

    History keeps what the change log reports, with values, so a silent table
    writes none, and neither does one whose events name no actor. Nor does a
    table a reader writes without editing the item (a comment, a reaction, an
    answer, a read): what somebody did about an item is not what it says.
    """
    if isinstance(EVENT_SOURCES.get(table), Silent):
        return False
    source = event_source(table)
    if source.anonymous or not dac_asks_at_write(table, "UPDATE"):
        return False
    return source.history


# Registered after the registry it reads: an edge reports against whatever its
# endpoints report against, so it can only be built once every endpoint's own
# entry above exists. A link a body's save wrote, from a mention or a wikilink
# in it, restates the body, so it is no part of the history beside it.
EVENT_SOURCES["relationships"] = Emit(
    reports_as=relationships_report_on_both_ends(),
    history=lambda r: f"{r}.provenance <> {_FROM_CONTENT}",
)
# The same, for whatever a property's value is on; an install's values on itself
# name no item, and are skipped. A value reports by who owns its definition
# (:func:`render_value_facet_fn`): a tool's or a form version's as
# ``properties``, on the kinds that carry those, and a plug-in's as
# ``plugin_values``, which is no news about the item
# (``activity_feed.QUIET_FACETS``); one no reader is shown is the plug-in's
# own and changes nothing a reader sees.
EVENT_SOURCES["property_values"] = Emit(
    quiet_when=lambda r: (
        f"COALESCE(NOT {r}.entity_type = ANY "
        f"({PLUGIN_FIELD_SHOWN_ON_FN}({r}.property_id)), false)"
    ),
    reports_as=replace(
        values_report_on_their_target(PROPERTY_TARGETS, "properties"),
        facet_expr=lambda r: f"{VALUE_FACET_FN}({r}.property_id)",
        facet_values=frozenset({"properties", "plugin_values"}),
        facet_resources={
            "properties": frozenset(
                entity_tables(BUILTIN_TOOLS)[target]
                for target in OWNED_PROPERTY_TARGETS
            )
        },
    ),
)


# A tag on a thing is the thing's ``tags``, whether it holds a value or not.
EVENT_SOURCES["tag_values"] = Emit(
    reports_as=values_report_on_their_target(TAG_TARGETS, "tags"),
)


def initiative_locator(
    table: str, paths: Mapping[str, InitiativePath] = INITIATIVE_PATHS
) -> RowLocator:
    """Row expression yielding the initiative an event about ``table`` belongs to.

    One question, answered from the registry that already knows: an
    initiative-scoped table reuses the very path that renders its RLS, so a row
    can never be gated by one initiative and have its events attributed to
    another. Guild-level emitters say so themselves. ``paths`` are the
    community's (:func:`paths_for`).
    """
    source = event_source(table)
    if source.guild_wide:
        return lambda _row: "NULL::integer"
    if source.initiative is not None:
        return source.initiative
    path = paths.get(table)
    if path is None:
        raise RuntimeError(
            f"{table} emits events but nothing resolves the initiative they "
            "belong to — add an INITIATIVE_PATHS entry, or an Emit(initiative=…)"
        )
    return path.initiative_expr
