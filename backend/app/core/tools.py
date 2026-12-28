"""The canonical ``Tool`` enum — the app-wide set of shareable tool kinds.

A tool is a first-class thing an initiative offers. Every tool is the same shape:
a soft-deletable content table under initiative-member RLS, shared via
``resource_grants`` (its string value IS the ``resource_type``). The single source
of truth for that set — the DAC registries and every tool endpoint reference it
rather than repeating string literals. Kept free of app imports beyond the leaf
``errors`` and ``messages`` modules, so it can be imported anywhere. ``tools_test.py`` asserts every per-tool surface covers
this enum, so a new member that forgets to wire one fails CI.

What is a fact about one tool rather than a rule every tool follows is its
record (:class:`ToolSpec`, in :data:`TOOL_SPECS`): adding a tool is its tables
plus one record. The frontend reads the records from the file
``scripts/build_tool_records.py`` writes beside its API types.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from app.core.errors import CodedError
from app.core.messages import KindMessages


def kind_refusal(kind: str, code: str, status_code: int) -> CodedError:
    """A ``KindMessages`` refusal about ``kind``, which its wording names."""
    return CodedError(code, status_code, params={"kind": kind})


def plural_of(stem: str) -> str:
    """The plural spelling of a tool stem — ``post`` → ``posts``,
    ``calendar_event`` → ``calendar_events``. The frontend's ``toolPlural``
    applies the same rule."""
    if len(stem) > 1 and stem.endswith("y") and stem[-2] not in "aeiou":
        return stem[:-1] + "ies"
    return stem + "s"


def plugin_kind(key: str, listing_uid: str) -> str:
    """A tool plug-in's kind: its tool's or an item's ``key``, ``.`` and its
    listing's uid in lower case (``counter.tsjvtcm0s7gv2x``). A built-in kind
    holds no ``.``, so the two never meet."""
    return f"{key}.{listing_uid.lower()}"


class ToolRefusals:
    """The refusals every tool answers alike, each naming the tool by its
    ``value``: a built-in tool's, and a tool plug-in's
    (``app.core.tool_set.ToolRecord``). A method rather than a constant: each
    call is a fresh exception to raise."""

    if TYPE_CHECKING:

        @property
        def value(self) -> str: ...

    def not_found(self) -> CodedError:
        """No such <tool>, or not one this reader can see."""
        return kind_refusal(self.value, KindMessages.NOT_FOUND, 404)

    def no_access(self) -> CodedError:
        """This <tool> is not shared with you."""
        return kind_refusal(self.value, KindMessages.NO_ACCESS, 403)

    def owner_required(self) -> CodedError:
        """Only the <tool>'s owner may do that."""
        return kind_refusal(self.value, KindMessages.OWNER_REQUIRED, 403)

    def write_required(self) -> CodedError:
        """You may read this <tool> but not change it."""
        return kind_refusal(self.value, KindMessages.WRITE_ACCESS_REQUIRED, 403)

    def create_denied(self) -> CodedError:
        """Your initiative role may not create <tool>s."""
        return kind_refusal(self.value, KindMessages.CREATE_PERMISSION_REQUIRED, 403)

    def disabled(self) -> CodedError:
        """This initiative has <tool>s switched off."""
        return kind_refusal(self.value, KindMessages.TOOL_NOT_ENABLED, 403)

    def community_plugin_required(self) -> CodedError:
        """The community has not installed the plug-in that holds its own
        <tool>s, so there is nowhere to put one."""
        return kind_refusal(self.value, KindMessages.COMMUNITY_PLUGIN_REQUIRED, 403)

    def grant_cannot_manage_members(self) -> CodedError:
        """A temporary grant reaches this <tool>'s content, not who may see it."""
        return kind_refusal(self.value, KindMessages.GRANT_CANNOT_MANAGE_MEMBERS, 403)

    def grantee_lacks_access(self) -> CodedError:
        """Sharing was addressed to somebody whose role does not reach <tool>s."""
        return kind_refusal(self.value, KindMessages.GRANTEE_LACKS_ACCESS, 422)


class Tool(ToolRefusals, str, Enum):
    project = "project"
    file = "file"
    calendar = "calendar"
    dashboard = "dashboard"
    post = "post"
    wiki = "wiki"
    contact = "contact"
    form = "form"

    @property
    def plural(self) -> str:
        """Pluralized stem — the table-ish spelling every derived name uses
        (``wiki`` → ``wikis``).

        One rule, mirrored by the frontend's ``toolPlural``: a trailing ``y``
        after a consonant becomes ``ies``, and everything else takes an ``s``.
        """
        return plural_of(self.value)

    @property
    def spec(self) -> ToolSpec:
        """This tool's record."""
        return TOOL_SPECS[self]

    @property
    def scope(self) -> str:
        """The resource its plug-in scopes name (``app.core.plugin_scopes``),
        as a tool plug-in's record names its own."""
        return self.plural

    @property
    def route_segment(self) -> str:
        """The kebab plural every route for this tool is served under
        (``wiki`` → ``wikis``). The frontend's
        ``toolRouteSegment`` applies the same rule."""
        return self.plural.replace("_", "-")

    @property
    def view_permission(self) -> str:
        """The role ``PermissionKey`` value gating viewing this tool. It is
        also the key of each initiative's switch for the tool, its
        ``initiative_rules`` row with no role."""
        return f"{self.plural}_enabled"

    @property
    def create_permission(self) -> str:
        """The role ``PermissionKey`` value gating creating this tool."""
        return f"create_{self.plural}"

    @property
    def pin_key(self) -> str:
        """The key of each initiative's auto-pin for the tool, its
        ``initiative_rules`` row with no role: on, a new one is pinned to the
        initiative's sidebar as it is made (``app.db.pins``)."""
        return f"{self.plural}_pinned"


@dataclass(frozen=True)
class Layouts:
    """How a tool lays out what it holds (``tool_layouts``)."""

    #: Each instance keeps layouts of its own (a project's). Otherwise the
    #: tool is one page per initiative (its calendar, its posts feed), so its
    #: layouts are the initiative's and name no instance.
    per_instance: bool
    #: How it lists what it holds, in the order offered.
    lists: tuple[str, ...] = ()
    #: The item it shows on its own (a project's task), if it lays one out.
    detail: str | None = None
    #: The detail is laid out once per type of item rather than once per
    #: instance: a project's task page is one per task type
    #: (``tool_layouts.task_type_id``).
    typed: bool = False


@dataclass(frozen=True)
class CommunityRows:
    """A tool whose rows may belong to the whole community (``initiative_id``
    NULL), each held by the community plug-in that mounts it. Such a row is
    made and changed by the holders of the tool's ``community_<plural>`` admin
    surface (``guild.community_surface``)."""

    #: Whether a write grant on such a row changes it too. A contact or a
    #: dashboard holds nothing but itself, so writing one is changing it; a
    #: write grant on a calendar writes its events, and the calendar is the
    #: surface's.
    granted_writes_row: bool = False
    #: Whether installing the plug-in makes the first row, named after the
    #: install. A calendar is of use empty; a contact or a dashboard is not.
    made_on_install: bool = False


@dataclass(frozen=True)
class ToolSpec:
    """The facts about one tool that are not a rule every tool follows."""

    #: Its kind code: permanent, as every :attr:`Kind.code` is.
    code: int
    #: Switched on in an initiative that says nothing about its tools.
    #:
    #: Every tool carries a switch in each initiative, an ``initiative_rules``
    #: row keyed ``{plural}_enabled``. Projects and files used to be exempt —
    #: always on, with no switch at all — because they were the only places
    #: content could live. Relationships
    #: ended that: anything links to anything, so an initiative that is only a
    #: calendar is a coherent thing to want. They keep the default, which is
    #: the part that was ever load-bearing.
    on_by_default: bool = False
    #: Pinned to an initiative's sidebar as it is made, in an initiative that
    #: says nothing about it: its auto-pin (``Tool.pin_key``) is written on
    #: with the initiative's switches.
    pinned_by_default: bool = False
    #: The formats a selection of it exports to, in the order they are
    #: offered, all served by ``GET /exports/{tool}``. ``None`` for a tool
    #: whose formats depend on each row (a file's, on its type). Every tool
    #: exports by default, so leaving one out has to be written down, as an
    #: empty tuple; whether a row was built on a plug-in this build does not
    #: ship is the row's question (``services.export.provenance``), not the
    #: tool's.
    export_formats: tuple[str, ...] | None = ("json",)
    #: The formats an initiative or community report may write it in, in the
    #: order offered. With none chosen — or none offered — it rides as its
    #: envelope.
    report_formats: tuple[str, ...] = ()
    #: Report formats per file type, for a tool whose formats depend on each
    #: row rather than the tool (a file's, on its type).
    type_report_formats: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: A person can subscribe to it from another app: a personal API key
    #: limited to one of them (``user_api_keys.resource_type``/``resource_id``)
    #: reads its feed and nothing else, served from the tool's own router.
    feed: bool = False
    #: Whether its rows may belong to the whole community, and how they are
    #: written.
    community_rows: CommunityRows | None = None
    #: How it lays out what it holds, if it does.
    layouts: Layouts | None = None
    #: The tables inside it whose rows are read and written exactly as their
    #: parent in the tool is: a project's tasks, a task's assignees. Naming one
    #: here is what makes it the tool's; its row security then follows its
    #: foreign key to the tool's table, or to one of these that has one
    #: (``app.db.initiative_rls.item_path``).
    item_tables: tuple[str, ...] = ()


#: Every tool's record, in enum order.
TOOL_SPECS: dict[Tool, ToolSpec] = {
    Tool.project: ToolSpec(
        code=10,
        on_by_default=True,
        pinned_by_default=True,
        export_formats=("json", "pdf", "csv", "xlsx"),
        report_formats=("pdf", "csv", "xlsx"),
        layouts=Layouts(
            per_instance=True,
            lists=("table", "board", "gantt", "calendar"),
            detail="task",
            typed=True,
        ),
        item_tables=(
            "tasks",
            "task_statuses",
            "task_types",
            "task_assignees",
            "task_approvals",
        ),
    ),
    Tool.file: ToolSpec(
        code=6,
        on_by_default=True,
        export_formats=None,
        type_report_formats={
            "lexical": ("pdf", "md", "docx"),
            "sheet": ("csv", "xlsx"),
        },
        item_tables=("file_versions",),
    ),
    Tool.calendar: ToolSpec(
        code=1,
        export_formats=("ics", "json"),
        report_formats=("ics", "json"),
        feed=True,
        community_rows=CommunityRows(made_on_install=True),
        layouts=Layouts(
            per_instance=False, lists=("calendar",), detail="calendar_event"
        ),
        item_tables=(
            "calendar_events",
            "calendar_event_attendees",
            "calendar_event_answers",
            "event_reminder_dispatches",
        ),
    ),
    Tool.dashboard: ToolSpec(
        code=5,
        # A dashboard holds no data of its own: one that belongs to the whole
        # community reads across its initiatives, each viewer what they reach.
        community_rows=CommunityRows(granted_writes_row=True),
    ),
    Tool.post: ToolSpec(
        code=9,
        layouts=Layouts(per_instance=False, detail="post"),
        item_tables=("post_reads", "post_polls", "post_poll_options"),
    ),
    Tool.wiki: ToolSpec(
        code=15,
        export_formats=("pdf", "md", "docx", "json"),
        item_tables=("wiki_pages",),
    ),
    Tool.contact: ToolSpec(
        code=19,
        export_formats=("json", "csv"),
        # One spreadsheet of each initiative's contacts.
        report_formats=("csv",),
        community_rows=CommunityRows(granted_writes_row=True),
    ),
    Tool.form: ToolSpec(
        code=20,
        export_formats=("json", "csv", "xlsx"),
        # One spreadsheet of each form's responses.
        report_formats=("csv", "xlsx"),
        # A write grant on a community form lets its holder change the form
        # and read every response to it: how a team handles an intake form.
        community_rows=CommunityRows(granted_writes_row=True),
        item_tables=("form_versions", "form_responses"),
    ),
}


@dataclass(frozen=True)
class Kind:
    """A kind of thing a guild holds that can be addressed as ``(kind, id)``:
    every tool, the things that live inside one, and the guild's tags.

    ``code`` is **permanent**. It is the high bits of every node id derived from
    this kind (``app.core.relationships.node_id``), so changing one silently
    re-encodes every stored row of that kind while leaving the old rows behind:
    no error, no drift test in the database, just two encodings of the same
    thing. Codes are assigned once, never reordered, never reused — the
    discipline an announcement slug takes, for the same reason.
    """

    value: str
    code: int
    #: The tool this lives inside, for a kind that is not a tool itself.
    parent: Tool | None = None
    #: Inside its tool but in no one instance of it: no column names a parent
    #: row, and its own row security answers for it rather than a parent's
    #: sharing (a collection, in Files).
    standalone: bool = False
    #: Inside a tool, and holds a conversation of its own (every tool does):
    #: :data:`COMMENT_TARGETS`.
    commentable: bool = False
    #: Inside a tool, and is put away when finished with (every tool is):
    #: :data:`ARCHIVE_TARGETS`.
    archivable: bool = False
    #: Inside a tool, and holds the properties its tool defines:
    #: :data:`PROPERTY_ITEM_KINDS`.
    properties: bool = False

    @property
    def table(self) -> str:
        """The guild-schema table ids of this kind point at."""
        return plural_of(self.value)

    @property
    def parent_column(self) -> str | None:
        """The column naming the tool instance this lives inside."""
        if self.parent is None or self.standalone:
            return None
        return f"{self.parent.value}_id"

    @property
    def tool(self) -> Tool:
        """The tool this kind is or lives in. Raises for one that is neither
        (a tag)."""
        return self.parent or Tool(self.value)

    def not_found(self) -> CodedError:
        """No such <kind>, or not one this reader can see."""
        return kind_refusal(self.value, KindMessages.NOT_FOUND, 404)


#: Every kind, keyed by its wire name. Append-only: a new kind takes the next
#: unused code, and no existing code ever moves. 7 and 8 were the libraries',
#: 11 and 12 were the queues', and all four stay retired. 3 and 4 were the
#: counter's and the counter group's, which the Counters tool plug-in's kinds
#: keep (``plugin_kind_codes``), so no built-in kind takes them. 18 is the person's
#: (``app.core.relationships.PERSON``), an edge end that is not a kind, and is
#: never reused. Boot writes the codes into ``public.relationship_kind_code``
#: (``app.db.kind_codes``), so a new kind needs no migration to restate that
#: function. The initial set was assigned in alphabetical order, which is
#: where the resemblance ends — a derived ordinal changes under you the first
#: time a member is added in the middle. The tools first, with the codes their
#: records hold, then what lives inside them, then the guild's vocabulary; the
#: lists below derived from it keep that order.
KINDS: dict[str, Kind] = {
    kind.value: kind
    for kind in (
        *(Kind(tool.value, tool.spec.code) for tool in Tool),
        Kind(
            "task",
            14,
            parent=Tool.project,
            commentable=True,
            archivable=True,
            properties=True,
        ),
        Kind("calendar_event", 2, parent=Tool.calendar, properties=True),
        Kind("wiki_page", 16, parent=Tool.wiki, commentable=True, properties=True),
        Kind(
            "collection",
            17,
            parent=Tool.file,
            standalone=True,
            commentable=True,
            archivable=True,
        ),
        # Sealed by archiving it, as everything is. Its answers are what it
        # holds, and its tags, as a post's.
        Kind("form_response", 21, parent=Tool.form, archivable=True),
        Kind("tag", 13),
    )
}

#: Every kind, keyed by the table its rows live in.
KIND_BY_TABLE: dict[str, Kind] = {kind.table: kind for kind in KINDS.values()}

#: The kinds that live inside a tool.
CHILD_KINDS: tuple[str, ...] = tuple(k.value for k in KINDS.values() if k.parent)

#: Every tool, then everything that lives inside one: every kind but the
#: community's vocabulary (tags).
CONTENT_KINDS: tuple[str, ...] = tuple(t.value for t in Tool) + CHILD_KINDS


# Tools with an export-engine source (single-entity + bulk selection export),
# all served by ``GET /exports/{tool}``: every tool whose record does not say it
# exports nothing. The engine's source name is the KEBAB SINGULAR of the tool
# ("calendar_event" -> "calendar-event").
BULK_EXPORT_TOOLS = tuple(t for t in Tool if t.spec.export_formats != ())


# Comment surfaces: EVERY tool carries a thread, plus the kinds inside one that
# say so — sub-resources with a conversation of their own. A task holds one
# because a task is a piece of work people talk about; a wiki page holds one
# because a page is what somebody reads, and a note about the rota belongs on
# the rota rather than on the handbook it is filed in; a collection holds one
# because it is a thing in Files people talk about apart from its files.
#
# Such a kind carries no ``comments_enabled`` column of its own; it is reached
# through the tool that owns it, and that tool's switch is what answers for it
# — a wiki's switch turns off the threads on its pages. The task is one
# exception, and deliberately so: its thread predates the switch and belongs
# to the task rather than to the project's tool surface. A collection is the
# other: it sits in no one instance of Files, so it carries its own switch.
#
# The kinds come first so every derived column list keeps reading task-first,
# as it always has.
COMMENT_TARGETS: tuple[str, ...] = tuple(
    k for k in CHILD_KINDS if KINDS[k].commentable
) + tuple(t.value for t in Tool)


# Tag-assignment surfaces: EVERY tool is taggable, plus everything that lives
# inside one. The assignment registry
# (app.services.tenant.tags.tag_links) and the bulk endpoint's check derive
# from TAG_TARGETS, so a new Tool is taggable across every surface with no
# per-surface edit; tags_test.py fails if any surface drifts.
TAGGABLE_EXTRAS: tuple[str, ...] = CHILD_KINDS
TAG_TARGETS: tuple[str, ...] = tuple(t.value for t in Tool) + TAGGABLE_EXTRAS


# Trash surfaces: EVERY tool is trashable, plus everything that lives inside
# one, the comments on them, the folders a tool's rows are kept in, the initiative
# itself, and the guild-level content
# that isn't a tool (tags). Same shape as TAG_TARGETS above, for the same
# reason: the trash EntityType and its registry derive from this, so a new Tool
# reaches the trash can with no per-surface edit.
TRASHABLE_EXTRAS: tuple[str, ...] = ("comment", "folder", "initiative", "tag")
TRASH_TARGETS: tuple[str, ...] = CONTENT_KINDS + TRASHABLE_EXTRAS

#: Everything archivable. Archiving says "this is finished with", which is true
#: of anything an initiative offers — so every Tool is archivable, with no
#: exceptions — and of the kinds inside one that say so, which are worked
#: through and put away without being tools (a task, a collection), and of an
#: initiative itself.
ARCHIVE_TARGETS: tuple[str, ...] = (
    *(t.value for t in Tool),
    *(k for k in CHILD_KINDS if KINDS[k].archivable),
    "initiative",
)

# Where a property's value may sit: every tool, plus every sub-tool — the rows
# inside a tool that are things in their own right. The properties seam
# (app.services.tenant.properties.PROPERTY_LINKS), the value table's CHECK, its
# policies and the property route's kinds all derive from PROPERTY_TARGETS, so
# a new Tool needs no per-surface edit.
PROPERTY_TARGETS: tuple[str, ...] = CONTENT_KINDS

# Properties: a tool's own fields, as ``PropertyDefinition`` names its owner,
# on the items inside it or on the tool itself. Each kind that takes them
# (``Kind.properties``) carries its tool's — a task its project's, an event its
# calendar's — and a file each collection's it is in. A tool plug-in's rows
# carry its tool's too (``ToolSet.property_items``). Every tool holds its own,
# one value each on itself (``PropertyDefinition.own``). What an installed
# plug-in keeps is PLUGIN_VALUE_TARGETS'.
PROPERTY_ITEM_KINDS: tuple[str, ...] = tuple(
    k for k in CHILD_KINDS if KINDS[k].properties
)
ITEM_PROPERTY_OWNERS: tuple[str, ...] = (
    *(KINDS[k].tool.value for k in PROPERTY_ITEM_KINDS),
    "collection",
)
PROPERTY_OWNERS: tuple[str, ...] = (
    *dict.fromkeys((*ITEM_PROPERTY_OWNERS[:-1], *(t.value for t in Tool))),
    "collection",
)
OWNED_PROPERTY_TARGETS: tuple[str, ...] = (
    *PROPERTY_ITEM_KINDS,
    *(t.value for t in Tool),
)

# Items: the rows a tool lists one by one — every kind that lives inside a tool
# but the wiki page, which is a document, the collection, which groups files,
# and the form response, which is somebody's answers — and the post, which is
# the feed's own item. The plug-in kit's contract names the same set
# (``itemKind``).
ITEM_KINDS: tuple[str, ...] = tuple(
    k for k in CHILD_KINDS if k not in ("wiki_page", "collection", "form_response")
) + (Tool.post.value,)

# Plug-in value surfaces: what an installed plug-in keeps its own values on. Every
# item, and the install itself, whose values are on ``(plugin, <install id>)``.
# The value table's CHECK, its policies and the installation routes derive
# from PLUGIN_VALUE_TARGETS.
INSTALL_PROPERTY_KIND = "plugin"
PLUGIN_VALUE_TARGETS: tuple[str, ...] = ITEM_KINDS + (INSTALL_PROPERTY_KIND,)

# Layouts (``tool_layouts``): how an instance of a tool draws its items, and
# one of them, as each tool's record says (:class:`Layouts`). The table's
# CHECKs, its policies, its events and its purge derive from these.
LAYOUTS_PER_INSTANCE: tuple[Tool, ...] = tuple(
    t for t in Tool if t.spec.layouts is not None and t.spec.layouts.per_instance
)
LAYOUTS_SHARED: tuple[Tool, ...] = tuple(
    t for t in Tool if t.spec.layouts is not None and not t.spec.layouts.per_instance
)
LAYOUT_TOOLS: tuple[Tool, ...] = LAYOUTS_PER_INSTANCE + LAYOUTS_SHARED
#: The tools whose rows are kept in folders: every one that lists them, which
#: is every one an initiative has more than one page of.
FOLDER_TOOLS: tuple[Tool, ...] = tuple(t for t in Tool if t not in LAYOUTS_SHARED)
#: Kinds inside a tool that lay out what they hold themselves, as an instance
#: does: a collection's files. ``tool_id`` is the row's own id.
LAYOUT_KIND_TARGETS: tuple[str, ...] = ("collection",)
#: Every value ``tool_layouts.tool`` takes.
LAYOUT_TARGETS: tuple[str, ...] = (
    *(tool.value for tool in LAYOUT_TOOLS),
    *LAYOUT_KIND_TARGETS,
)
# A target has one layout of each kind its tool draws: how it lists what it
# holds (``LIST_LAYOUTS``), and how it shows one of them on its own
# (``DETAIL_LAYOUTS``: a project's task, the calendar's event, a collection's
# file). A tool with none here yet stores none. The list a target opens on is
# one more row (``LAYOUT_DEFAULT``).
#: Every target that names an instance, and the table its ``tool_id`` points at.
LAYOUT_INSTANCE_TABLES: dict[str, str] = {
    **{tool.value: tool.plural for tool in LAYOUTS_PER_INSTANCE},
    **{kind: KINDS[kind].table for kind in LAYOUT_KIND_TARGETS},
}
LIST_LAYOUTS: dict[str, tuple[str, ...]] = {
    **{
        tool: layouts.lists
        for tool in LAYOUT_TOOLS
        if (layouts := tool.spec.layouts) is not None and layouts.lists
    },
    "collection": ("masonry", "grid", "timeline", "table"),
}
#: Lists a target draws hidden until it shows them; every other list shows as
#: shipped. A new collection shows its grid and its table.
LISTS_HIDDEN_AS_SHIPPED: dict[str, frozenset[str]] = {
    "collection": frozenset({"masonry", "timeline"}),
}
DETAIL_LAYOUTS: dict[str, tuple[str, ...]] = {
    **{
        tool: (layouts.detail,)
        for tool in LAYOUT_TOOLS
        if (layouts := tool.spec.layouts) is not None and layouts.detail
    },
    "collection": ("file",),
}
#: The details laid out once per type of item rather than once per target
#: (:attr:`Layouts.typed`).
TYPED_DETAILS: dict[Tool, str] = {
    tool: layouts.detail
    for tool in LAYOUT_TOOLS
    if (layouts := tool.spec.layouts) is not None
    and layouts.typed
    and layouts.detail is not None
}
#: The per-instance tools that lay out anything of their own, a list or an
#: item: those an initiative's settings list.
INSTANCE_LAYOUT_TOOLS: tuple[Tool, ...] = tuple(
    tool
    for tool in LAYOUTS_PER_INSTANCE
    if tool in LIST_LAYOUTS or tool in DETAIL_LAYOUTS
)
LAYOUT_DEFAULT = "default"
_DETAIL_KINDS = [kind for kinds in DETAIL_LAYOUTS.values() for kind in kinds]
#: Every value ``tool_layouts.kind`` takes: the lists, then the details — the
#: items in the order their kinds are declared, then what a kind target shows
#: (a collection's file) — then the default.
LAYOUT_KINDS: tuple[str, ...] = tuple(
    dict.fromkeys(
        [
            *(kind for kinds in LIST_LAYOUTS.values() for kind in kinds),
            *(kind for kind in ITEM_KINDS if kind in _DETAIL_KINDS),
            *_DETAIL_KINDS,
            LAYOUT_DEFAULT,
        ]
    )
)


def tool_export_source(tool: Tool) -> str:
    """The export adapter registry key for a tool."""
    return tool.value.replace("_", "-")


def tool_envelope_type(tool: Tool) -> str:
    """The import/export envelope ``type`` discriminator for a tool.

    One rule, spelled once: a tool's envelope is ``initiative-<kebab
    singular>``. The importers, the export adapters and the envelope schemas'
    ``type`` fields read it from here, and ``tools_test.py`` holds the
    importer registry and the schemas to it.
    """
    return f"initiative-{tool_export_source(tool)}"


def tool_for_create_permission(permission_value: str) -> Tool:
    """The Tool whose ``create_permission`` is ``permission_value`` — the
    inverse lookup the import engine uses to reach a tool's master switch
    without re-deriving column names by string surgery. Raises KeyError for
    a permission that gates no tool (callers validate at registry-build
    time, so a miss is a programming error, never a request error)."""
    return _TOOL_BY_CREATE_PERMISSION[permission_value]


_TOOL_BY_CREATE_PERMISSION: dict[str, Tool] = {t.create_permission: t for t in Tool}
