from collections.abc import Sequence
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Any

from pydantic import AliasChoices, ConfigDict, Field

from app.core.identity_boundary import GuildId
from app.models.platform.user import Presence
from app.models.tenant.initiative import (
    BUILTIN_MEMBER_ROLE,
    CLOSED_TO_AI,
    InitiativeJoinPolicy,
    JoinRequestStatus,
    permission_defaults,
)
from app.schemas.base import (
    RichMentionStr,
    SanitizedBaseModel,
    TitleStr,
    reject_null,
)
from app.schemas.color import ColorStr
from app.schemas.platform.user import UserSummary
from app.schemas.query import PageMeta
from app.schemas.tenant.form import FormResponseRead

if TYPE_CHECKING:  # pragma: no cover
    from app.core.tool_set import ToolSet
    from app.db.guild_standing import ActorContext
    from app.models.tenant.initiative import (
        Initiative,
        InitiativeMember,
        InitiativeRoleModel,
    )


#: A join request's note is a sentence or two for the managers reading the
#: queue, not a file — so it is capped well below the 8 KB plain-text
#: ceiling every ``SanitizedBaseModel`` string already carries.
JOIN_REQUEST_MESSAGE_MAX_LENGTH = 1000


class InitiativeListScope(str, Enum):
    """Which initiatives ``GET /initiatives/`` should return.

    ``member`` — the caller's own workspace: the initiatives they hold a
    membership in. This is what the sidebar and every initiative picker show.

    ``community`` — every initiative in the community, for the guild-settings
    management table. Guild admins only.
    """

    member = "member"
    community = "community"


class InitiativeBase(SanitizedBaseModel):
    name: str
    description: RichMentionStr | None = None
    color: str | None = None


class InitiativeCreate(InitiativeBase):
    name: TitleStr
    color: ColorStr = None
    #: Each tool's switch, by kind: a built-in tool's, or a tool plug-in's
    #: the community installed. A tool left out starts as its record says
    #: (``ToolSpec.on_by_default``).
    tools: dict[str, bool] = Field(default_factory=dict)
    # Creation is guild-admin only, so the policy is theirs to set from the
    # start; defaulting private keeps "open" an explicit choice.
    join_policy: InitiativeJoinPolicy = InitiativeJoinPolicy.private


class InitiativeUpdate(SanitizedBaseModel):
    name: TitleStr | None = None
    description: RichMentionStr | None = None
    #: Null or empty takes the color off.
    color: ColorStr = None
    # Settable by whoever may already update the initiative (managers, guild
    # admins).
    join_policy: InitiativeJoinPolicy | None = None
    # Guild admins only — enforced in the endpoint, and only valid alongside a
    # resulting join_policy of 'open'.
    auto_join: bool | None = None
    # Settable by whoever may already update the initiative.
    keep_content_in: bool | None = None
    #: The community form somebody answers to join, or to ask to join; null
    #: for none. Settable by whoever may already update the initiative, to a
    #: community form they can open.
    join_form_id: int | None = None
    #: Off closes it to AI, while the community holds the rules for it; on
    #: opens it again. Settable by whoever may already update the initiative.
    allow_ai: bool | None = None
    #: The tools to switch, by kind; a tool left out stays as it is.
    #: Settable by whoever may already update the initiative.
    tools: dict[str, bool] = Field(default_factory=dict)
    #: Whether a new one of each tool is pinned to the sidebar as it is made,
    #: by kind; a tool left out stays as it is. Settable by whoever may
    #: already update the initiative.
    auto_pin: dict[str, bool] = Field(default_factory=dict)

    _required = reject_null(
        "name", "join_policy", "auto_join", "keep_content_in", "allow_ai"
    )


# Role schemas
class PluginPermissionRule(SanitizedBaseModel):
    """An answer for one installed plug-in's initiative permission: a role's,
    or what members hold in every initiative."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    install_id: int
    permission: str = Field(min_length=1, max_length=64)
    enabled: bool


class PluginPermissionInitiatives(SanitizedBaseModel):
    """One plug-in's initiative permission, and initiatives that answer it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    install_id: int
    permission: str
    initiative_ids: list[int] = Field(default_factory=list)


class PluginPermissionDefault(SanitizedBaseModel):
    """What members hold of one plug-in's initiative permission in every
    initiative; ``null`` hands it back to each initiative."""

    install_id: int
    permission: str = Field(min_length=1, max_length=64)
    enabled: bool | None


class InitiativeRoleRead(SanitizedBaseModel):
    """Role definition with permissions."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    name: str
    display_name: str
    is_builtin: bool
    is_manager: bool
    # "Full access": this role views/edits all initiative content regardless of
    # sharing and may manage sharing. Carried by the built-in moderator role.
    override_share_restrictions: bool = False
    position: int
    #: What the role may do with each of the community's tools, by key: a
    #: built-in tool's pair (``PermissionKey``), and a tool plug-in's
    #: (``<kind>:enabled``, ``<kind>:create``).
    permissions: dict[str, bool] = Field(default_factory=dict)
    #: What the role holds of each initiative permission of each plug-in
    #: placed in the initiative.
    plugin_permissions: list[PluginPermissionRule] = Field(default_factory=list)
    member_count: int = 0


class InitiativeRoleCreate(SanitizedBaseModel):
    """Create a new custom role."""

    name: str = Field(..., min_length=1, max_length=100)
    display_name: str = Field(..., min_length=1, max_length=100)
    is_manager: bool = False
    permissions: dict[str, bool] | None = None


class InitiativeRoleUpdate(SanitizedBaseModel):
    """Update a role's display name and/or permissions."""

    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    is_manager: bool | None = None
    permissions: dict[str, bool] | None = None
    #: Answers for plug-ins' initiative permissions, each kept as the role's
    #: own. One left out is left as it is.
    plugin_permissions: list[PluginPermissionRule] | None = Field(
        default=None, max_length=1000
    )


class InitiativeDefaultsRead(SanitizedBaseModel):
    """What the community sets for every initiative in it. A tool or a member
    permission absent here is each initiative's own to set."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    #: Each tool's switch the community set, by kind.
    tools: dict[str, bool] = Field(default_factory=dict)
    #: What the built-in member role may do, by permission, where it set it.
    member_permissions: dict[str, bool] = Field(default_factory=dict)
    #: What members hold of plug-ins' initiative permissions, where it set it.
    plugin_member_permissions: list[PluginPermissionRule] = Field(default_factory=list)
    #: Whether managers may add roles of their own.
    custom_roles: bool = True
    #: For a community admin: the live initiatives whose own switch has each
    #: tool on, by kind. What a rule set here would override.
    own_tools: dict[str, list[int]] = Field(default_factory=dict)
    #: For a community admin: the live initiatives whose own built-in member
    #: role holds each permission, by permission.
    own_member_permissions: dict[str, list[int]] = Field(default_factory=dict)
    #: For a community admin: of the live initiatives each plug-in is placed
    #: in, those whose own built-in member role holds each of its initiative
    #: permissions.
    own_plugin_member_permissions: list[PluginPermissionInitiatives] = Field(
        default_factory=list
    )


class InitiativeDefaultsUpdate(SanitizedBaseModel):
    """The defaults to change. A ``null`` hands that tool or permission back
    to each initiative; an omitted one is left as it is."""

    tools: dict[str, bool | None] = Field(default_factory=dict)
    member_permissions: dict[str, bool | None] = Field(default_factory=dict)
    plugin_member_permissions: list[PluginPermissionDefault] = Field(
        default_factory=list, max_length=1000
    )
    custom_roles: bool | None = None


class ToolCountsByInitiativeResponse(SanitizedBaseModel):
    """Each tool's visible-row counts, by initiative (kind -> initiative_id ->
    count): every built-in tool and each installed tool plug-in — what the
    sidebar and the initiative directory badge."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    counts: dict[str, dict[int, int]] = Field(default_factory=dict)


class ToolCountsResponse(SanitizedBaseModel):
    """One tool's page: how many rows sit in each of its views, and the tag
    tree beside the view being shown."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    #: View name -> rows. ``active`` and ``archived`` for every tool, and
    #: ``templates`` for a tool that keeps them.
    views: dict[str, int]
    #: The tag tree beside the view asked for; ``None`` unless it was.
    tag_counts: dict[int, int] | None = None
    untagged_count: int | None = None


# Member schemas - updated to work with role_id
class InitiativeMemberAdd(SanitizedBaseModel):
    """Add a member to an initiative."""

    user_id: int
    role_id: int | None = None


class InitiativeMemberUpdate(SanitizedBaseModel):
    """Update a member's role."""

    role_id: int


class InitiativeMemberRead(SanitizedBaseModel):
    """Member info including their role."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    #: With what they have put around their picture, which a roster draws.
    user: UserSummary
    role_id: int | None = None
    role_name: str | None = None
    role_display_name: str | None = None
    is_manager: bool = False
    #: Whether this member's role carries "Full access" — reaching every item
    #: in the initiative however it is shared, and managing that sharing. A
    #: guild admin clears it without holding it, so the client folds that in
    #: the way it already does for ``is_manager``.
    override_share_restrictions: bool = False
    joined_at: datetime
    oidc_managed: bool = False
    #: How they appear right now, public as it is on their profile.
    presence: Presence = Presence.offline
    #: When their time in the community ends, for a guest. ``None`` for a
    #: member.
    guest_until: datetime | None = None


class InitiativeMemberListResponse(PageMeta):
    """One page of an initiative's roster, each member with their role."""

    items: list[InitiativeMemberRead]


class InitiativeCan(SanitizedBaseModel):
    """What the caller may do in an initiative (:func:`initiative_can`)."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    #: Run the initiative itself — its settings, roster and roles.
    manage: bool = False
    #: Act on its moderation reports ("Full access", or the community's admin).
    moderate: bool = False
    #: Read who is in it: its members, the community's admin and a grantee,
    #: not a guest given items in it.
    roster: bool = False
    #: Answer its join requests and read the join form's answers they carry:
    #: whoever manages it, or a role given the permission.
    answer_join_requests: bool = False
    #: The tools the caller may open here, by kind: a built-in tool's, or a
    #: tool plug-in's the community installed.
    view: list[str] = Field(default_factory=list)
    #: The tools the caller may make a new one of here, by kind.
    create: list[str] = Field(default_factory=list)
    #: Close it to AI, or open it again: whoever manages it, where the
    #: community's AI rules reach it.
    close_to_ai: bool = False


class InitiativeRead(InitiativeBase):
    """An initiative: the row, its headcount, what the caller may do in it and
    the role they hold there. Its roster is read a page at a time from
    ``GET /initiatives/{id}/members``."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    #: The community this initiative was read in. Set by
    #: :func:`serialize_initiative`; a payload pydantic builds while validating
    #: another carries none until that serializer replaces it.
    community_id: GuildId | None = Field(
        default=None, validation_alias=AliasChoices("community_id", "guild_id")
    )
    # Hidden from the main sidebar once set (see Initiative.archived_at).
    archived_at: datetime | None = None
    # How guild members may join (see InitiativeJoinPolicy). Never consulted by
    # RLS — it governs how a membership row comes to exist, nothing more.
    join_policy: InitiativeJoinPolicy = InitiativeJoinPolicy.private
    auto_join: bool = False
    #: The community form somebody answers to join or to ask to join.
    join_form_id: int | None = None
    #: Nothing in it is exported on its own or copied to another initiative.
    keep_content_in: bool = False
    #: Whether AI reaches it: the community lets AI reach it and it has not
    #: closed itself to AI.
    allow_ai: bool = True
    created_at: datetime
    updated_at: datetime
    #: Each of the community's tools' switch here, by kind: the community's
    #: where it set one, the initiative's own otherwise. A tool plug-in's is
    #: its switch whether or not its install is placed here; its placement
    #: says where it can be used.
    tools: dict[str, bool] = Field(default_factory=dict)
    #: Whether a new one of each of the community's tools is pinned to the
    #: initiative's sidebar as it is made, by kind.
    auto_pin: dict[str, bool] = Field(default_factory=dict)
    can: InitiativeCan = Field(default_factory=InitiativeCan)
    member_count: int = 0
    #: The caller's role here, when they are a member.
    role_display_name: str | None = None


class InitiativeDirectoryEntry(SanitizedBaseModel):
    """One card in a guild's initiative directory.

    Only initiatives that chose to be listed (``request`` / ``open``) ever reach
    this shape; a ``private`` one is excluded in the service. The three caller-
    relative fields answer which call to action the card renders: already in it,
    knocked and waiting, or free to join.
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    name: str
    description: str | None = None
    color: str | None = None
    join_policy: InitiativeJoinPolicy
    # Whether new guild members are enrolled here on arrival. Discloses nothing
    # a card does not already: ``ck_initiatives_auto_join_open`` means only an
    # ``open`` initiative can carry it, and an open one is listed to every guild
    # member anyway. It is what lets a guild's admin see, from the list they
    # would pick from, whether arrivals currently land anywhere at all.
    auto_join: bool = False
    #: The community form somebody answers before joining or asking to join.
    join_form_id: int | None = None
    member_count: int = 0
    is_member: bool = False
    #: The caller's role here, when they are a member.
    role_display_name: str | None = None
    has_pending_request: bool = False
    # How many people are waiting at this door — the badge on a manager's card.
    # Zero for everyone who could not act on the queue anyway (see
    # ``list_directory_entries``), so the directory never tells a bystander how
    # many of their peers asked to get in.
    pending_join_request_count: int = 0


class InitiativeJoinRequestCreate(SanitizedBaseModel):
    """A guild member knocking on a ``request``-policy initiative."""

    message: str | None = Field(
        default=None, max_length=JOIN_REQUEST_MESSAGE_MAX_LENGTH
    )


class InitiativeJoinRequestRead(SanitizedBaseModel):
    """One row of an initiative's join-request queue.

    Carries everything the manager needs to decide without a second call: who
    is asking (the same slim user projection the member pickers use), what they
    said, when they asked, and how many times this initiative has turned them
    down before — a denied requester may ask again, so the history is what keeps
    the repeat visible.
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    initiative_id: int
    user: UserSummary
    status: JoinRequestStatus
    message: str | None = None
    #: Their response to the initiative's join form, when it asks one, with
    #: its answers: the form it answers may since have changed.
    response: FormResponseRead | None = None
    created_at: datetime
    resolved_at: datetime | None = None
    resolved_by: int | None = None
    prior_denials: int = 0


def community_holds_role(
    role: InitiativeRoleModel, defaults: InitiativeDefaultsRead
) -> bool:
    """Whether what the community set for members holds for ``role``: the
    built-in member role, and while the community keeps initiatives to their
    built-in roles every custom role that is not a manager's."""
    if role.is_builtin:
        return role.name == BUILTIN_MEMBER_ROLE
    return not role.is_manager and not defaults.custom_roles


def serialize_role(
    role: InitiativeRoleModel,
    member_count: int = 0,
    *,
    defaults: InitiativeDefaultsRead | None = None,
    plugins: Sequence[Any] = (),
    tools: ToolSet | None = None,
) -> InitiativeRoleRead:
    """Serialize a role model to a read schema.

    Every permission key of the community's ``tools`` is answered for, not
    just the ones with a stored row: a role created before a tool shipped has
    no row for it, and a caller asking "who can see Posts" must not have to
    know that an absent key means the documented default. The stored row wins
    wherever there is one, and for the built-in member role what the
    community set (``defaults``) wins over it.

    So is every initiative permission of each install in ``plugins``, those
    placed in the role's initiative: a manager holds every one, and otherwise
    what the community set for members where it holds, the role's row, or the
    plug-in's default for members, in that order.
    """
    from app.services.marketplace.service_plugins import (
        declared_permissions,
        members_hold,
    )

    keys = permission_defaults(tools)
    permissions = {
        **keys,
        **{
            perm.key: perm.enabled
            for perm in (role.permissions or [])
            if perm.install_id is None and perm.key in keys
        },
    }
    community: dict[tuple[int, str], bool] = {}
    if defaults is not None and community_holds_role(role, defaults):
        permissions.update(defaults.member_permissions)
        community = {
            (rule.install_id, rule.permission): rule.enabled
            for rule in defaults.plugin_member_permissions
        }
    own = {
        (int(perm.install_id), perm.key): perm.enabled
        for perm in (role.permissions or [])
        if perm.install_id is not None
    }
    plugin_permissions = [
        PluginPermissionRule(
            install_id=plugin.id,
            permission=entry["id"],
            enabled=role.is_manager
            or community.get(
                (plugin.id, entry["id"]),
                own.get(
                    (plugin.id, entry["id"]),
                    members_hold(plugin.definition, entry["id"]),
                ),
            ),
        )
        for plugin in plugins
        for entry in declared_permissions(plugin.definition)
        if entry["level"] == "initiative"
    ]
    return InitiativeRoleRead(
        id=role.id,
        name=role.name,
        display_name=role.display_name,
        is_builtin=role.is_builtin,
        is_manager=role.is_manager,
        override_share_restrictions=getattr(role, "override_share_restrictions", False),
        position=role.position,
        permissions=permissions,
        plugin_permissions=plugin_permissions,
        member_count=member_count,
    )


class InitiativeSummary(SanitizedBaseModel):
    """An initiative as something else names it: enough to label and link it.

    What a project, a file or a task carries about the initiative it is in.
    The initiative's own read is :class:`InitiativeRead`.
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    name: str
    color: str | None = None


def _kinds(actions: Any, verb: str) -> list[str]:
    """The tools ``actions`` lets the caller ``verb``, in the order the
    community's tools are listed."""
    prefix = f"{verb}:"
    return [a.removeprefix(prefix) for a in actions or () if a.startswith(prefix)]


def initiative_can(initiative: Initiative) -> InitiativeCan:
    """What the caller may do in ``initiative``, as the schema's
    ``initiative_actions`` answered it in the SELECT that loaded the row."""
    held = set(initiative.actions or ())
    return InitiativeCan(
        manage="manage" in held,
        moderate="moderate" in held,
        roster="roster" in held,
        answer_join_requests="answer_join_requests" in held,
        view=_kinds(initiative.actions, "view"),
        create=_kinds(initiative.actions, "create"),
    )


def serialize_initiative(
    initiative: Initiative, *, context: ActorContext
) -> InitiativeRead:
    """The initiative as a route answers with it. ``actions``, ``member_count``
    and ``role_display_name`` are deferred on the model, so whoever loads the
    row undefers them."""
    # Here rather than at the top: the switches read the standing's module,
    # which reads these schemas.
    from app.db.guild_standing import GuildContext
    from app.services.tenant.initiative_tools import switch
    from app.services.tenant.pins import auto_pins

    can = initiative_can(initiative)
    # The community's AI rules, while it holds them; an installed plug-in's
    # standing reads none.
    ruled = isinstance(context, GuildContext) and context.ai_reach is not None
    chose = not ruled or context.ai_chose(initiative.id)
    closed = CLOSED_TO_AI in (getattr(initiative, "switched_on", None) or ())
    return InitiativeRead(
        id=initiative.id,
        community_id=context.guild_id,
        name=initiative.name,
        description=initiative.description,
        color=initiative.color,
        archived_at=getattr(initiative, "archived_at", None),
        join_policy=getattr(
            initiative, "join_policy", InitiativeJoinPolicy.private.value
        ),
        auto_join=getattr(initiative, "auto_join", False),
        join_form_id=initiative.join_form_id,
        keep_content_in=initiative.keep_content_in,
        allow_ai=chose and not (ruled and closed),
        created_at=initiative.created_at,
        updated_at=initiative.updated_at,
        can=can.model_copy(update={"close_to_ai": can.manage and ruled and chose}),
        member_count=initiative.member_count,
        role_display_name=initiative.role_display_name,
        tools={t.kind: switch(context, initiative, t) for t in context.tools},
        auto_pin=auto_pins(initiative, tuple(context.tools)),
    )


def serialize_initiative_member(
    membership: InitiativeMember,
    presence: Presence = Presence.offline,
    guest_until: datetime | None = None,
) -> InitiativeMemberRead:
    """One roster row: the member, the role they hold, how they appear and,
    for a guest, when they go. Reads ``membership.user`` and
    ``membership.role_ref``, so the loader brings both."""
    role = membership.role_ref
    return InitiativeMemberRead(
        user=UserSummary.model_validate(membership.user),
        role_id=membership.role_id,
        role_name=role.name if role else None,
        role_display_name=role.display_name if role else None,
        is_manager=role.is_manager if role else False,
        override_share_restrictions=(
            role.override_share_restrictions if role else False
        ),
        joined_at=membership.joined_at,
        oidc_managed=membership.oidc_provider_id is not None,
        presence=presence,
        guest_until=guest_until,
    )
