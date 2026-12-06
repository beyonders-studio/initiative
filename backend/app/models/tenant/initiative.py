from datetime import UTC, datetime
from enum import Enum
from typing import TYPE_CHECKING, NamedTuple, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.orm import column_property
from sqlmodel import Field, Relationship, SQLModel

from app.core.tools import Tool
from app.db.registry_checks import FROM_REGISTRY
from app.models.platform.user import ABSENT_STATUSES
from app.models.platform.user_profile_view import MemberProfile
from app.models.tenant._mixins import (
    ArchiveMixin,
    CreatedByMixin,
    SoftDeleteMixin,
    _reader,
    attach_initiative_actions,
)

if TYPE_CHECKING:  # pragma: no cover
    from app.core.tool_set import ToolSet
    from app.models.tenant.calendar import Calendar
    from app.models.tenant.file import File
    from app.models.tenant.project import Project


class InitiativeJoinPolicy(str, Enum):
    """How a guild member may come to hold a membership row in an initiative.

    The policy governs *how a membership row comes to exist* — it is never
    consulted by RLS. ``initiative_access`` still answers every access
    question from ``initiative_members`` exactly as it did before.

    - ``private``: invisible outside its membership; a manager adds people by
      hand. The default, so nothing opens on upgrade.
    - ``request``: listed in the guild's initiative directory; members ask and a
      manager resolves the request.
    - ``open``: listed in the directory; any guild member self-joins and
      receives the built-in ``member`` role.

    Stored as a plain string with a table CHECK (the ``guilds.status`` pattern)
    rather than a Postgres enum, so adding a policy is an ordinary migration.
    """

    private = "private"
    request = "request"
    open = "open"


class JoinRequestStatus(str, Enum):
    """Lifecycle of a row in ``initiative_join_requests``."""

    pending = "pending"
    approved = "approved"
    denied = "denied"


# Permission keys for role-based access control — derived from the Tool enum,
# one `{plural}_enabled` + `create_{plural}` pair per tool (projects_enabled,
# create_projects, …), plus the few EXTRA_PERMISSION_KEYS that are not a tool of
# their own. A new Tool member gets its keys automatically, and the CHECK on
# initiative_rules is rendered from them at boot
# (``app.db.registry_checks``).
#: Role keys that are not a tool's pair. Each is a capability inside a tool
#: rather than the tool itself, defaults to off for an ordinary role, and is
#: held by every manager role.
EXTRA_PERMISSION_KEYS: tuple[str, ...] = (
    # Set a dashboard to run as the initiative: everyone who opens it sees
    # every row in the initiative, whatever their own access.
    "dashboards_run_as_initiative",
    # Answer the initiative's join requests, and read the join form's
    # responses they carry.
    "join_requests_resolve",
)

#: The role key that answers an initiative's join requests.
JOIN_REQUESTS_KEY = "join_requests_resolve"

PermissionKey = Enum(
    "PermissionKey",
    [(name, name) for t in Tool for name in (t.view_permission, t.create_permission)]
    + [(name, name) for name in EXTRA_PERMISSION_KEYS],
    type=str,
)


# Fallback values when a permission is not explicitly set on a role, derived
# from the tool classification: viewing a tool an initiative starts with
# defaults to True, viewing one it does not defaults to False (its initiative
# master switch gates availability, and within that only managers see it unless
# a custom role grants it), and creation is always False (restrictive).
#
# This is the ROLE default, and it is a separate question from the initiative's
# master switch: the switch says whether a tool exists here at all, and this
# says what an ordinary member may do with one that does.
DEFAULT_PERMISSION_VALUES: dict["PermissionKey", bool] = {
    **{PermissionKey(t.view_permission): t.spec.on_by_default for t in Tool},
    **{PermissionKey(t.create_permission): False for t in Tool},
    **{PermissionKey(name): False for name in EXTRA_PERMISSION_KEYS},
}


def permission_defaults(tools: "ToolSet | None") -> dict[str, bool]:
    """Every role key in a community with ``tools``, with the answer a role
    that has no row for it gets: :data:`PermissionKey`'s, then each installed
    tool's pair, as a built-in tool's: viewing as its record says, creating
    off."""
    installed = () if tools is None else tools.installed
    return {
        **{key.value: DEFAULT_PERMISSION_VALUES[key] for key in PermissionKey},
        **{tool.view_permission: tool.spec.on_by_default for tool in installed},
        **{tool.create_permission: False for tool in installed},
    }


class BuiltinRole(NamedTuple):
    """One of the roles every initiative is created with.

    The whole definition of a built-in lives here — its name, how it is
    labelled, whether it manages the initiative, whether it carries "Full
    access", and what it may do with each tool. ``create_builtin_roles`` walks
    this tuple in order, and each role's ``position`` is its index, so the
    order below is the order the settings screen lists them in.
    """

    name: str
    display_name: str
    is_manager: bool
    override_share_restrictions: bool
    permissions: dict["PermissionKey", bool]

    def holds(self, tools: "ToolSet | None") -> dict[str, bool]:
        """What the role holds of every key in a community with ``tools``:
        every key where it holds every built-in one, the defaults
        otherwise."""
        every = all(self.permissions.values())
        return {key: every or on for key, on in permission_defaults(tools).items()}


#: The built-in role an ordinary member holds, whose permissions a community
#: may set for all its initiatives (``app.core.rules``).
BUILTIN_MEMBER_ROLE = "member"

# The built-in roles, ordered. Moderator and project manager get every tool
# permission; members get view-only on the core (always-on) tools.
BUILTIN_ROLES: tuple[BuiltinRole, ...] = (
    BuiltinRole(
        name="moderator",
        display_name="Moderator",
        is_manager=True,
        override_share_restrictions=True,
        permissions={key: True for key in PermissionKey},
    ),
    BuiltinRole(
        name="project_manager",
        display_name="Project Manager",
        is_manager=True,
        override_share_restrictions=False,
        permissions={key: True for key in PermissionKey},
    ),
    BuiltinRole(
        name=BUILTIN_MEMBER_ROLE,
        display_name="Member",
        is_manager=False,
        override_share_restrictions=False,
        permissions=dict(DEFAULT_PERMISSION_VALUES),
    ),
)

BUILTIN_ROLE_PERMISSIONS = {role.name: role.permissions for role in BUILTIN_ROLES}

# The built-ins whose tool permissions are fixed: they already hold every key,
# so there is nothing to configure and a screen that offered the switches would
# only offer a way to lock somebody out.
LOCKED_PERMISSION_ROLE_NAMES = frozenset(
    role.name for role in BUILTIN_ROLES if all(role.permissions.values())
)


class InitiativeRoleModel(CreatedByMixin, table=True):
    """Defines roles available per initiative."""

    __tablename__ = "initiative_roles"
    __table_args__ = (
        UniqueConstraint("initiative_id", "name", name="uq_initiative_role_name"),
        # What an initiative's rule names a role by: the role and the
        # initiative it belongs to, so a rule never reaches another's role.
        UniqueConstraint("id", "initiative_id", name="uq_initiative_roles_initiative"),
    )

    id: int | None = Field(default=None, primary_key=True)
    initiative_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("initiatives.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    name: str = Field(max_length=100)  # e.g., "project_manager", "viewer"
    display_name: str = Field(max_length=100)  # e.g., "Project Manager"
    is_builtin: bool = Field(default=False)  # true for the BUILTIN_ROLES
    is_manager: bool = Field(default=False)  # counts toward manager constraint
    # "Full access": members with this role view/edit ALL content in the
    # initiative regardless of how each item is shared, and may manage sharing
    # (the gate-4 / DAC override, scoped to this one initiative). Off by
    # default; the built-in moderator role is the one that carries it, and a
    # guild admin joining an initiative lands on that role.
    override_share_restrictions: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default="false"),
    )
    position: int = Field(default=0)  # for ordering in UI

    initiative: Optional["Initiative"] = Relationship(back_populates="roles")
    permissions: list["InitiativeRule"] = Relationship(
        back_populates="role",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    members: list["InitiativeMember"] = Relationship(back_populates="role_ref")


#: What a community may set for every initiative in it, kept as its
#: ``initiative_rules`` rows with no initiative: each tool's switch, each
#: permission of the built-in member role, and whether managers may add roles
#: of their own. Its value stands over each initiative's own; a key with no row
#: is each initiative's to set.
INITIATIVE_TOOL_PREFIX = "initiative_tool."
INITIATIVE_TOOL_KEYS: dict[Tool, str] = {
    tool: f"{INITIATIVE_TOOL_PREFIX}{tool.value}" for tool in Tool
}
INITIATIVE_MEMBER_PREFIX = f"initiative_role.{BUILTIN_MEMBER_ROLE}."
INITIATIVE_CUSTOM_ROLES = "initiative_custom_roles"
COMMUNITY_DEFAULT_KEYS: tuple[str, ...] = (
    *INITIATIVE_TOOL_KEYS.values(),
    *(f"{INITIATIVE_MEMBER_PREFIX}{key.value}" for key in PermissionKey),
    INITIATIVE_CUSTOM_ROLES,
)


#: An initiative's own switch closing it to AI, kept as its row with no role
#: and no install, on while it is closed: an initiative with no row is open.
CLOSED_TO_AI = "closed_to_ai"


def _quoted(keys) -> str:
    return ", ".join(f"'{key}'" for key in keys)


def pin_keys(tools: "ToolSet | None") -> tuple[str, ...]:
    """Each tool's auto-pin key in a community with ``tools``: the built-in
    tools', then each installed tool's."""
    installed = () if tools is None else tools.installed
    return (
        *(tool.pin_key for tool in Tool),
        *(tool.pin_key for tool in installed),
    )


def _rule_keys(tools: "ToolSet | None") -> str:
    """Which keys a rule row may hold, in a community with ``tools``: a role
    key of one of its tools, or one of the community's own, with no install;
    a tool's auto-pin and the AI switch, for an initiative and no role; and anything an
    install's row names, by role or for the whole community."""
    keys = permission_defaults(tools)
    community = dict.fromkeys(
        (
            *COMMUNITY_DEFAULT_KEYS,
            *(
                f"{INITIATIVE_TOOL_PREFIX}{tool.kind}"
                for tool in (() if tools is None else tools.installed)
            ),
            *(f"{INITIATIVE_MEMBER_PREFIX}{key}" for key in keys),
        )
    )
    return (
        "(install_id IS NULL AND ((initiative_id IS NOT NULL AND key IN ("
        + _quoted(keys)
        + ")) OR (initiative_id IS NULL AND initiative_role_id IS NULL"
        + " AND key IN ("
        + _quoted(community)
        + "))))"
        + " OR (install_id IS NULL AND initiative_id IS NOT NULL"
        + " AND initiative_role_id IS NULL AND key IN ("
        + _quoted((*pin_keys(tools), CLOSED_TO_AI))
        + "))"
        + " OR (install_id IS NOT NULL"
        + " AND (initiative_id IS NULL) = (initiative_role_id IS NULL))"
    )


class InitiativeRule(SQLModel, table=True):
    """One of an initiative's rules: what one of its roles may do with a tool
    (``PermissionKey``). Kept in the community's own schema beside the
    initiative, and gone with it; a role's rules go with the role. A row with
    no initiative is the community's, for every initiative
    (``COMMUNITY_DEFAULT_KEYS``).

    A row naming an install is that plug-in's permission, by its id, and only
    that: what one role holds of it, or with no initiative and no role, what
    members hold in every initiative. It goes with the install."""

    __tablename__ = "initiative_rules"
    __table_args__ = (
        CheckConstraint(
            _rule_keys(None),
            name="ck_initiative_rules_key",
            info={FROM_REGISTRY: _rule_keys},
        ),
        ForeignKeyConstraint(
            ["initiative_role_id", "initiative_id"],
            ["initiative_roles.id", "initiative_roles.initiative_id"],
            ondelete="CASCADE",
            name="fk_initiative_rules_role",
        ),
        UniqueConstraint(
            "initiative_id",
            "key",
            "initiative_role_id",
            "install_id",
            name="uq_initiative_rules_subject",
            postgresql_nulls_not_distinct=True,
        ),
        # Read by every request's standing in a community with AI rules.
        Index(
            "ix_initiative_rules_closed_to_ai",
            "initiative_id",
            postgresql_where=text(f"key = '{CLOSED_TO_AI}'"),
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    #: The initiative, or ``None`` for the community's own.
    initiative_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("initiatives.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    #: The role the rule is about.
    initiative_role_id: int | None = Field(
        default=None, sa_column=Column(Integer, nullable=True, index=True)
    )
    key: str = Field(sa_column=Column(String(64), nullable=False))
    enabled: bool = Field(sa_column=Column(Boolean, nullable=False))
    #: The installed plug-in whose permission ``key`` is, or ``None`` for a
    #: tool's key or one of the community's own.
    install_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("guild_plugins.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )

    role: Optional["InitiativeRoleModel"] = Relationship(back_populates="permissions")


class InitiativeMember(SQLModel, table=True):
    __tablename__ = "initiative_members"

    initiative_id: int = Field(
        foreign_key="initiatives.id", ondelete="CASCADE", primary_key=True
    )
    user_id: int = Field(foreign_key="users.id", primary_key=True, index=True)
    role_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("initiative_roles.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    joined_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    #: The provider whose claims put this person here — see
    #: ``GuildMembership.oidc_provider_id``, which this mirrors. A plain
    #: integer and no foreign key: this table lives in a guild schema and
    #: ``auth_providers`` does not, the same arrangement every other reference
    #: across that line uses. A provider that has been deleted therefore leaves
    #: an id that matches nothing, which reads as unmanaged and is the outcome
    #: the shared table's ``SET NULL`` produces.
    oidc_provider_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, nullable=True, index=True),
    )

    initiative: Optional["Initiative"] = Relationship(back_populates="memberships")
    user: Optional["MemberProfile"] = Relationship(
        sa_relationship_kwargs={
            "primaryjoin": "foreign(InitiativeMember.user_id) == MemberProfile.id",
            "viewonly": True,
        }
    )
    role_ref: Optional["InitiativeRoleModel"] = Relationship(back_populates="members")


class InitiativeJoinRequest(SQLModel, table=True):
    """A guild member knocking on a ``request``-policy initiative.

    Deliberately guild-level rather than initiative-scoped (see
    ``app.db.tenancy.GUILD_LEVEL_TABLES``): a requester is by definition not yet
    a member, so an initiative-membership row gate would hide their own request
    from them. Who may read which rows is decided in the service layer instead —
    requesters see their own, managers see their initiative's.
    """

    __tablename__ = "initiative_join_requests"

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'denied')",
            name="ck_initiative_join_requests_status",
        ),
        # One live request per user per initiative; resolved rows stay as history.
        Index(
            "uq_initiative_join_requests_pending",
            "initiative_id",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    initiative_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("initiatives.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    user_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("users.id"),
            nullable=False,
            index=True,
        )
    )
    status: str = Field(
        default=JoinRequestStatus.pending.value,
        sa_column=Column(
            String(length=20),
            nullable=False,
            server_default=JoinRequestStatus.pending.value,
        ),
    )
    # Optional note from the requester to the initiative's managers.
    message: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    # The requester's response to the initiative's join form, when it has one.
    response_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("form_responses.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    resolved_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    # The manager who approved or denied; NULL while pending.
    resolved_by: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("users.id"),
            nullable=True,
        ),
    )


class Initiative(
    CreatedByMixin,
    ArchiveMixin,
    SoftDeleteMixin,
    table=True,
):
    __tablename__ = "initiatives"

    __table_args__ = (
        # Literal SQL, mirroring the migration that creates them: the vocabulary
        # is InitiativeJoinPolicy, and widening it is a migration either way.
        CheckConstraint(
            "join_policy IN ('private', 'request', 'open')",
            name="ck_initiatives_join_policy",
        ),
        # Auto-join enrols arrivals automatically, so the initiative must also be
        # one they could have found and joined themselves.
        CheckConstraint(
            "(NOT auto_join) OR join_policy = 'open'",
            name="ck_initiatives_auto_join_open",
        ),
        # Auto-join enrols arrivals without asking anything, so it is never
        # beside a join form.
        CheckConstraint(
            "(NOT auto_join) OR join_form_id IS NULL",
            name="ck_initiatives_auto_join_form",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, nullable=False)
    description: str | None = Field(default=None)
    color: str | None = Field(
        default=None,
        sa_column=Column(String(length=32), nullable=True),
    )
    # See InitiativeJoinPolicy. Guarded by ck_initiatives_join_policy.
    join_policy: str = Field(
        default=InitiativeJoinPolicy.private.value,
        sa_column=Column(
            String(length=20),
            nullable=False,
            server_default=InitiativeJoinPolicy.private.value,
        ),
    )
    # New guild members are enrolled in this initiative automatically. Guild-admin
    # settable, and only on an `open` initiative (ck_initiatives_auto_join_open).
    auto_join: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default="false"),
    )
    # A community form somebody answers to join, or to ask to join. Set by
    # the initiative's managers beside the join policy.
    join_form_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey(
                "forms.id",
                ondelete="SET NULL",
                use_alter=True,
                name="initiatives_join_form_id_fkey",
            ),
            nullable=True,
        ),
    )
    # Nothing in it is exported on its own or copied to another initiative,
    # by anyone. The initiative and community backups still take it.
    keep_content_in: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default="false"),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )

    memberships: list["InitiativeMember"] = Relationship(
        back_populates="initiative",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    roles: list["InitiativeRoleModel"] = Relationship(
        back_populates="initiative",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    projects: list["Project"] = Relationship(back_populates="initiative")
    files: list["File"] = Relationship(
        back_populates="initiative",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    calendars: list["Calendar"] = Relationship(
        back_populates="initiative",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )


attach_initiative_actions(Initiative)

# How many people the initiative holds, and the role the request's user holds
# in it. Deferred like ``actions``; the loaders that serialize an initiative ask
# for them with ``undefer``. The count is of the people its roster lists: an
# account that is suspended or awaiting erasure is absent from both.
Initiative.__mapper__.add_property(  # type: ignore[attr-defined]
    "member_count",
    column_property(
        select(func.count())
        .select_from(InitiativeMember)
        .join(MemberProfile, MemberProfile.id == InitiativeMember.user_id)
        .where(
            InitiativeMember.initiative_id == Initiative.id,
            MemberProfile.status.notin_(sorted(ABSENT_STATUSES, key=lambda s: s.value)),
        )
        .correlate_except(InitiativeMember, MemberProfile)
        .scalar_subquery(),
        deferred=True,
    ),
)
Initiative.__mapper__.add_property(  # type: ignore[attr-defined]
    "role_display_name",
    column_property(
        select(InitiativeRoleModel.display_name)
        .join(InitiativeMember, InitiativeMember.role_id == InitiativeRoleModel.id)
        .where(
            InitiativeMember.initiative_id == Initiative.id,
            InitiativeMember.user_id == _reader(),
        )
        .correlate_except(InitiativeMember, InitiativeRoleModel)
        .scalar_subquery(),
        deferred=True,
    ),
)

#: Each initiative's own switch for each tool is an ``initiative_rules`` row
#: with no role and no install, keyed by the tool's view key; a tool with no
#: row is off. A new initiative is written a row per tool from the tool's
#: record (``app.services.tenant.initiative_tools.write_switches``).
_switch = InitiativeRule.__table__.alias("switch")  # type: ignore[attr-defined]
Initiative.__mapper__.add_property(  # type: ignore[attr-defined]
    "switched_on",
    column_property(
        select(
            func.coalesce(
                func.array_agg(_switch.c.key),
                text("ARRAY[]::varchar[]"),
            )
        )
        .where(
            _switch.c.initiative_id == Initiative.id,
            _switch.c.initiative_role_id.is_(None),
            _switch.c.install_id.is_(None),
            _switch.c.enabled.is_(True),
        )
        .correlate_except(_switch)
        .scalar_subquery(),
    ),
)
