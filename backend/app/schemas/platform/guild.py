from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from app.core.email_masking import mask_email
from app.core.guild_auth_options import CommunityAuthOption
from app.core.login_methods import LoginMethod
from app.core.messages import GuildMessages
from app.core.rules import MAX_GUILD_RETENTION_DAYS, MIN_GUILD_RETENTION_DAYS
from app.models.platform.guild import (
    DEFAULT_BANNER,
    MEMBER_DISPLAY_NAME_MAX_LENGTH,
    BannerFade,
    BannerTextAlign,
    CommunityCategory,
    CommunityJoinPolicy,
    CommunityRole,
    CommunityStatus,
    CommunityUnits,
)
from app.models.platform.plugin_install import PluginInstallStatus, PluginState
from app.schemas.base import RawTextStr, RichTextStr, SanitizedBaseModel, TitleStr
from app.schemas.query import PageMeta


class CommunityBannerRead(SanitizedBaseModel):
    """A community's banner, whole — the picture and the look around it.

    ``image_url`` is where to fetch the artwork, never the bytes: a banner is
    ~350 KB and this rides in payloads that list every community the caller is in.
    Which rendition it names is the surface's business — a community's own front
    page gets the full one, a directory card the card one. ``None`` means no
    artwork, not no banner: the fill is what shows then.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    image_url: str | None = None
    color: str = DEFAULT_BANNER["color"]
    text_color: str = DEFAULT_BANNER["text_color"]
    text_align: BannerTextAlign = BannerTextAlign(DEFAULT_BANNER["text_align"])
    fade: BannerFade = BannerFade(DEFAULT_BANNER["fade"])


class CommunityBannerWrite(SanitizedBaseModel):
    """The banner a community admin sets, whole.

    Every field is required: the banner is one value and this replaces it, so a
    body naming two of the four would have to mean "leave the rest" — a merge
    the caller cannot see the result of. Sending ``null`` for the whole object
    is how you go back to the default. The artwork is set through its own
    endpoint; it is bytes, not a look.

    The layout fields are typed as their enums, so anything outside the
    vocabulary is a 422 rather than a rule the service restates; the colours
    are text here and normalized in the service.
    """

    color: RawTextStr
    text_color: RawTextStr
    text_align: BannerTextAlign
    fade: BannerFade


class CommunityLocation(SanitizedBaseModel):
    """Where a community is, in its admin's own words.

    ``text`` is the place as it was typed and as it is shown: a country alone
    ("Japan"), a city ("Lyon, France") or a full street address. ``label`` is
    the community's own name for the place ("Queen Anne Neighborhood"), shown
    ahead of it. ``country``
    (ISO 3166-1 alpha-2) and the coordinates are the place it was pinned to,
    for putting the communities near a reader first: a country alone pins no
    point, and text that was never pinned leaves all three out.

    The same shape is read and written: the whole location is one value, and a
    PATCH replaces it.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    text: str = Field(max_length=200)
    label: TitleStr | None = Field(default=None, max_length=60)
    """A short name for the place, shown on the community's card."""
    country: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$")
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("text", mode="after")
    @classmethod
    def _tidy_text(cls, value: str) -> str:
        tidied = " ".join(value.split())
        if not tidied:
            raise ValueError("A location says where.")
        return tidied

    @field_validator("label", mode="after")
    @classmethod
    def _tidy_label(cls, value: str | None) -> str | None:
        return " ".join(value.split()) if value else None

    @field_validator("country", mode="after")
    @classmethod
    def _upper_country(cls, value: str | None) -> str | None:
        return value.upper() if value else None

    @model_validator(mode="after")
    def _point_within_country(self) -> CommunityLocation:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("A point has both coordinates.")
        if self.latitude is not None and not self.country:
            raise ValueError("A point belongs to a country.")
        return self


class CommunityBase(SanitizedBaseModel):
    name: str
    description: RichTextStr | None = None


class NewCommunity(CommunityBase):
    """A community, as somebody names it when they make one."""

    name: TitleStr


class CommunityCreate(NewCommunity):
    owner_user_id: int | None = Field(default=None, ge=1)
    """Make another account, which must already exist, the community's administrator
    instead of the caller. Only for a caller who manages communities; refused for anyone
    else."""


class CommunityCan(SanitizedBaseModel):
    """What the caller may do in a community, as the server answers it.

    Each flag is the check the routes that do the thing run, so a client reads
    its affordances here rather than working them out from a rung."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    enter: bool = False
    """Open it at all. False for a community in time out, which its administrators still
    see listed; the flags below say what the rung carries once it is lifted."""
    content: bool = False
    """Reach its work. A settings grant reaches the configuration alone."""
    administer: bool = False
    """Run its configuration, roster and invites: its administrator, or a settings grant
    at either rung."""
    configure: bool = False
    """Change that configuration: its administrator, or a settings grant beside a
    ``read_write`` content grant."""
    administer_content: bool = False
    """Administer its work: create and delete initiatives, and add the community's own
    calendars."""
    seat: bool = False
    """Hold its top seat: sign-in, billing, AI, plug-ins, data and deletion."""
    community_wide: bool = False
    """Reach the community beyond what was shared with them: its initiative directory,
    its people, its plug-ins, its imports and exports. False for a guest."""
    use_api: bool = False
    """Reach it with a personal API key, a subscription link included: false where its
    superadmin turned this member's API access off, and for a grant, which is never
    reached with one."""


class CommunityRead(CommunityBase):
    """A community as its own members see it (``GET /communities`` and friends).

    The payload has two tiers, decided in one place — ``_serialize_guild`` in
    the communities router:

    - The fields below with no note are for **every member**: community identity,
      the caller's own rung, the roster size, ``content_read_only``.
    - The ones marked ADMIN-ONLY are community administration — caps, plan label,
      retention window, lifecycle status, sign-in entitlement. They back
      admin-gated surfaces, so a regular member's payload leaves them ``None``.
      (Operators read the same underlying columns through
      :class:`PlatformCommunityStorageRead` instead, which is capability-gated.)
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    role: CommunityRole
    """The rung this caller holds in the community. What it lets them do is ``can``."""
    can: CommunityCan = Field(default_factory=CommunityCan)
    position: int
    display_name: str | None = None
    """What the caller has asked to be called here; ``null`` when they have not."""
    created_at: datetime
    updated_at: datetime
    retention_days: int | None = None
    """How many days deleted items stay in the trash; ``null`` keeps them. Only for
    administrators."""
    max_storage_bytes: int | None = None
    """The most the community's files may take up, in bytes; ``null`` for no limit. Only
    for administrators."""
    max_users: int | None = None
    member_count: int = 0
    max_guests: int | None = None
    # ADMIN-ONLY. Display/audit label of the paid tier (NULL = none /
    # self-hosted). Shown by the plan panel only when a billing portal is
    # configured; it is DISPLAY metadata and is never read in an enforcement
    # path (billing_foss_test scans for that). Enforcement reads
    # max_storage_bytes / max_users / max_guests / status.
    tier_name: str | None = None
    """The name of the community's plan, to show; ``null`` where it has none. Only for
    administrators."""
    # ADMIN-ONLY. Lifecycle status, so the app can show an admin a suspended
    # community as closed and a read-only one with its notice. ``None`` for
    # non-admin members — the moderation hold is never disclosed to them
    # (suspended guilds are also filtered from their guild list entirely).
    status: CommunityStatus | None = None
    """The community's lifecycle status. Only for administrators."""
    content_read_only: bool = False
    """Whether its content can't be changed now: the community is read-only, or the
    caller is timed out here."""
    timed_out_until: datetime | None = None
    """When the caller's own timeout here ends; ``null`` while they have none."""
    contact_email: str | None = None
    """Who to write to about a suspended community. Only for administrators."""
    auth_options: list[CommunityAuthOption] | None = None
    """What the community may set up about its own sign-in. Only for administrators."""
    closed_surfaces: list[str] | None = None
    """The settings the server has taken away from this community, such as
    ``ai_connections`` or ``plugins``. Only for administrators."""
    join_policy: CommunityJoinPolicy = CommunityJoinPolicy.private
    """How people join, which also says whether the directory lists it."""
    categories: list[CommunityCategory] = []
    has_adult_content: bool | None = None
    """Whether it holds content for adults only; ``null`` until somebody answers, which
    listing it requires."""
    units: CommunityUnits = CommunityUnits.auto
    """What lengths and paper are measured in here: ``metric`` or ``imperial`` for
    everybody, or ``auto`` for each member's own ``metric_units``."""
    banner: CommunityBannerRead = CommunityBannerRead()
    """The community's banner, at full size. Every community has one."""
    location: CommunityLocation | None = None
    """Where the community is, or ``null`` for one that has not said."""
    online_count: int = 0
    """About how many members have it open right now."""
    icon_url: str | None = None
    """Where to fetch the community's icon, or ``null`` when it has none."""
    banner_card_url: str | None = None
    """Where to fetch the banner at card size; ``null`` when it has no artwork."""


class CommunityPaymentIssueRead(SanitizedBaseModel):
    payment_failed: bool = False


class CommunityBillingChargeRead(SanitizedBaseModel):
    total: int
    """Minor units of ``currency`` (cents for USD)."""
    currency: str


class CommunityBillingChangeRead(SanitizedBaseModel):
    action: Literal["cancel", "pause", "resume"]
    on: date


class CommunityBillingSummaryRead(SanitizedBaseModel):
    """The community's plan as billing told it, fetched for this response alone.

    ``available`` is False when billing could not be asked or did not answer
    sensibly, and every other field is then empty — not a free plan, an
    unknown one.
    """

    available: bool = False
    tier_name: str | None = None
    trial_ends_on: date | None = None
    renews_on: date | None = None
    next_charge: CommunityBillingChargeRead | None = None
    scheduled_change: CommunityBillingChangeRead | None = None
    payment_failed: bool = False
    can_upgrade: bool = False
    """Whether the billing portal offers a plan above this one."""
    can_cancel: bool = False
    """Whether the billing portal can cancel this one."""


class CommunityInviteGrant(SanitizedBaseModel):
    """What an invite gives: an initiative to join, with ``role_id`` on a
    member invite, or on a guest invite one item in it at ``read`` or
    ``write``."""

    model_config = ConfigDict(from_attributes=True)

    initiative_id: int
    role_id: int | None = None
    """The initiative role a member invite joins with; none for the built-in member
    role. Only on a whole initiative."""
    resource_type: str | None = None
    """The kind of the item shared, one of the community's tools. Sent with its id and
    its level, or not at all."""
    resource_id: int | None = None
    level: Literal["read", "write"] | None = None

    @model_validator(mode="after")
    def _item_whole(self) -> CommunityInviteGrant:
        named = {
            self.resource_type is None,
            self.resource_id is None,
            self.level is None,
        }
        if len(named) != 1 or (self.role_id is not None and self.level is not None):
            raise ValueError(GuildMessages.INVITE_GRANT_INCOMPLETE)
        return self


class CommunityInviteCreate(SanitizedBaseModel):
    expires_at: datetime | None = None
    max_uses: int | None = Field(default=1, ge=1)
    invitee_email: EmailStr | None = None
    guest_days: int | None = Field(default=None, ge=1)
    """Makes a guest invite: whoever redeems it is a guest for this many days, or the
    community's or the deployment's longest stay if that is shorter."""
    grants: list[CommunityInviteGrant] = Field(default_factory=list, max_length=100)
    """What the invite gives: initiatives to join, and on a guest invite items; a role
    only on a member invite."""

    @model_validator(mode="after")
    def _items_need_a_guest(self) -> CommunityInviteCreate:
        guest = self.guest_days is not None
        for grant in self.grants:
            if (grant.level is not None and not guest) or (
                grant.role_id is not None and guest
            ):
                raise ValueError(GuildMessages.INVITE_GRANT_WRONG_FOR_INVITE)
        return self


class CommunityInviteRead(SanitizedBaseModel):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    community_id: int = Field(validation_alias=AliasChoices("community_id", "guild_id"))
    created_by: int | None
    expires_at: datetime | None
    max_uses: int | None
    uses: int
    invitee_email: str | None
    """The address the invite is for, masked (``j***n@e***m``)."""
    created_at: datetime
    guest_days: int | None = None
    """Set on a guest invite: how many days its guest stays."""
    grants: list[CommunityInviteGrant] = Field(default_factory=list)
    """What the invite gives: the initiatives it joins, and a guest's items."""

    @field_validator("invitee_email", mode="after")
    @classmethod
    def _mask_invitee_email(cls, value: str | None) -> str | None:
        return mask_email(value)


class CommunityInviteCreated(CommunityInviteRead):
    """A new invite, with its code: the one time the code is shown."""

    code: str


class CommunityInviteAcceptRequest(SanitizedBaseModel):
    code: str


class CommunityInviteStatus(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    code: str
    community_id: int | None = Field(
        default=None, validation_alias=AliasChoices("community_id", "guild_id")
    )
    community_name: str | None = Field(
        default=None, validation_alias=AliasChoices("community_name", "guild_name")
    )
    is_valid: bool
    reason: str | None = None
    expires_at: datetime | None = None
    max_uses: int | None = None
    uses: int | None = None
    guest_days: int | None = None
    """Set on a guest invite: how many days its guest stays."""


class CommunityGuestExtend(SanitizedBaseModel):
    days: int = Field(ge=1)
    """The guest's time ends this many days from now, or at the community's or the
    deployment's longest stay if that is shorter."""


class CommunityUpdate(SanitizedBaseModel):
    name: TitleStr | None = None
    description: RichTextStr | None = None
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    """How many days deleted items stay in the trash. ``null`` keeps them."""
    join_policy: CommunityJoinPolicy | None = None
    """How people join, which also says whether the directory lists it. ``null`` changes
    nothing."""
    categories: list[CommunityCategory] | None = None
    banner: CommunityBannerWrite | None = None
    """The whole banner, replaced. ``null`` puts it back to the default."""
    location: CommunityLocation | None = None
    """The whole location, replaced. ``null`` clears it."""
    has_adult_content: bool | None = None
    """Whether it holds content for adults only. ``null`` puts it back to unanswered."""
    units: CommunityUnits | None = None
    """What lengths and paper are measured in here, over each member's own preference;
    ``auto`` leaves it to them. ``null`` changes nothing."""
    # NOTE: deliberately no cap/status/tier fields here. Those are
    # operator/billing enforcement inputs (the platform Guilds tab or the
    # verified billing path) — a guild's own admins must never set them, and
    # the column-scoped UPDATE grant on public.guilds (migration 0138) makes
    # the database enforce that even if a field regressed into this schema.


class CommunityAction(str, Enum):
    """What the reader may do to one community on the staff list. Worked out
    by the server per row, so a control the reader would be refused is never
    drawn."""

    #: The Manage sheet: caps, entitlements, sign-in, restoring a deletion.
    manage = "manage"
    #: The status control.
    set_status = "set_status"
    #: Suspend it, under a live ``moderate`` grant on it.
    suspend = "suspend"
    #: Lift its suspension, under the same.
    lift = "lift"
    #: The billing service's support console.
    billing_support = "billing_support"
    #: The billing service's operator console.
    billing_operator = "billing_operator"
    #: Ask for access to it.
    request_access = "request_access"
    #: Grant oneself access to it.
    break_glass = "break_glass"
    #: Its plug-ins, to suspend and lift each, under a live ``moderate``
    #: grant on it.
    plugins = "plugins"


class CommunityPluginAction(str, Enum):
    """What the reader may do to one of a community's plug-ins. Worked out by
    the server per install."""

    #: Suspend it in the community.
    suspend = "suspend"
    #: Lift its suspension there.
    lift = "lift"
    #: Set its status; not while billing sets the community's plan.
    set_status = "set_status"


class PlatformCommunityStorageRead(SanitizedBaseModel):
    """Operator view of a community's storage cap (platform settings → Communities tab).

    Unlike :class:`CommunityRead`, this carries no per-user membership fields
    (``role``/``position``): the platform operator lists every community regardless
    of whether they belong to it, so only platform-wide attributes apply.
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    name: str
    member_count: int = 0
    # Plan label exactly as the billing service last set it — display/audit
    # metadata, never an enforcement input (the caps below are what enforce).
    # Echoed verbatim; this app neither invents nor interprets a plan name, and
    # None means no billing service has named one for this guild.
    tier_name: str | None = None
    """The name of the community's plan, to show; ``null`` where it has none."""
    max_storage_bytes: int | None = None
    """The most its files may take up, in bytes; ``null`` for no limit."""
    max_users: int | None = None
    """The most members it may have; ``null`` for no limit."""
    max_guests: int | None = None
    """The most guests it may have at once; ``null`` for no limit, and 0 takes no new
    guests."""
    history_days: int | None = None
    """How long it keeps an item's history, in days. None leaves the deployment's
    figure."""
    status: CommunityStatus = CommunityStatus.active
    """The community's lifecycle status: ``active``, ``read_only``, ``suspended`` or
    ``deleted``."""
    status_changed_at: datetime | None = None
    status_choices: list[CommunityStatus] = Field(default_factory=list)
    """The statuses the operator may move this community to, its own included where it
    is one of them. Empty for a deleted one."""
    purge_at: datetime | None = None
    """When a deleted community is destroyed; ``null`` for any other."""
    has_seat: bool = True
    """Whether anybody left in it holds the ``superadmin`` seat. Without one, restoring
    it asks who takes it."""
    auth_options: list[CommunityAuthOption] = Field(default_factory=list)
    """What the community may set up about its own sign-in."""
    branding_enabled: bool = True
    """Whether this community may upload banner artwork. Without it, it picks a banner
    color instead."""
    support_enabled: bool = False
    """Whether this community's members may send a help request."""
    email_enabled: bool = False
    """Whether this community may receive email at addresses of its own."""
    audit_export_enabled: bool = False
    """Whether this community's superadmins may export the audit log's entries about
    it."""
    ai_connections_open: bool = False
    """Whether this community may set up its own AI connections. Closed, what it set up
    stays and nobody in it can change it."""
    plugins_open: bool = True
    custom_roles_open: bool = True
    platform_ai_open: bool = True
    """Whether the server's AI connections serve it."""
    lifts_to: CommunityStatus | None = None
    """Where lifting its suspension returns it, while it is suspended. ``deleted`` where
    it was suspended out of deletion."""
    allowed_actions: list[CommunityAction] = Field(default_factory=list)
    """What the reader may do to it, worked out for them."""


class CommunitySuspensionUpdate(SanitizedBaseModel):
    """Suspend a community, or one of its plug-ins, or lift the suspension."""

    suspended: bool


class CommunityPluginStatusUpdate(SanitizedBaseModel):
    """Set the status of one of a community's plug-ins."""

    status: PluginInstallStatus


class CommunityPluginStateRead(SanitizedBaseModel):
    """One of a community's plug-ins as staff see it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    install_id: int
    listing_uid: str
    name: str | None = None
    """The community's name for it; ``null`` where it is no longer installed."""
    status: PluginInstallStatus
    state: PluginState
    """Its state there: suspended, by the platform, by staff or by being out of reach,
    otherwise its status."""
    status_changed_at: datetime | None = None
    suspended_at: datetime | None = None
    """When staff suspended it there; null while they have not."""
    uninstall_at: datetime | None = None
    """When a deleted install is uninstalled; null unless it is deleted."""
    allowed_actions: list[CommunityPluginAction] = Field(default_factory=list)
    """What the reader may do to it, worked out for them."""


class PlatformCommunityStorageListResponse(PageMeta):
    """One page of the operator's community list."""

    items: list[PlatformCommunityStorageRead]
    support_bound: bool = False
    """Whether the deployment has somewhere to send help requests. A community's help
    requests can only be switched on while it does."""
    billing_manages_plans: bool = False
    """Whether a billing service sets each community's caps and entitlements, which are
    then read-only here."""


class PlatformCommunityRestore(SanitizedBaseModel):
    """Bring a deleted community back (platform ``communities.manage``).

    ``status`` is what it returns at — the operator decides, because a
    community suspended for nonpayment and then deleted should not come back
    trading, and a column remembering what it used to be would be one more
    thing to keep correct for a decision somebody is making anyway.

    ``seat_user_id`` names the account that will run it, and is required only
    when the community's roster no longer holds a ``superadmin`` — which is what a
    deletion that cleared the roster leaves behind. The endpoint re-checks
    that rather than trusting the client's reading of it.
    """

    status: CommunityStatus = CommunityStatus.active
    seat_user_id: int | None = Field(default=None, ge=1)

    @field_validator("status")
    @classmethod
    def _not_deleted(cls, value: CommunityStatus) -> CommunityStatus:
        if value == CommunityStatus.deleted:
            raise ValueError(GuildMessages.COMMUNITY_RESTORE_STATUS_INVALID)
        return value


class PlatformCommunityStorageUpdate(SanitizedBaseModel):
    """Set a community's storage caps and/or lifecycle status from the Communities tab.

    The cap fields use omit-to-skip sentinel semantics (the endpoint inspects
    ``model_fields_set``): omit a field to leave it untouched, send ``null`` to
    reset that cap to unlimited, or send a number to set it. ``status`` is
    omit-to-skip too (a lifecycle status is never null), validated against
    :class:`CommunityStatus`. A PATCH may carry any subset.
    """

    max_storage_bytes: int | None = Field(default=None, ge=0)
    max_users: int | None = Field(default=None, ge=1)
    max_guests: int | None = Field(default=None, ge=0)
    history_days: int | None = Field(
        default=None, ge=MIN_GUILD_RETENTION_DAYS, le=MAX_GUILD_RETENTION_DAYS
    )
    status: CommunityStatus | None = None

    @field_validator("status")
    @classmethod
    def _status_is_settable(
        cls, value: CommunityStatus | None
    ) -> CommunityStatus | None:
        """``deleted`` is not an operator setting.

        It is reached by deleting a guild and left by restoring one, both of
        which do a good deal more than move this column: clearing the guild's
        plug-in grants as it goes, seating somebody who can run it as it returns.
        Those two endpoints own the transition; this field does not.
        """
        if value == CommunityStatus.deleted:
            raise ValueError(GuildMessages.COMMUNITY_DELETE_NOT_A_STATUS)
        return value

    auth_options: list[CommunityAuthOption] | None = None
    """What the community may set up about its own sign-in. The list sent replaces the
    one there; an empty one allows nothing."""
    branding_enabled: bool | None = None
    """Whether this community may upload banner artwork."""
    support_enabled: bool | None = None
    """Whether this community's members may send a help request."""
    email_enabled: bool | None = None
    """Whether this community may receive email at addresses of its own."""
    audit_export_enabled: bool | None = None
    """Whether this community's superadmins may export the audit log's entries about
    it."""
    ai_connections_open: bool | None = None
    """Whether this community may set up its own AI connections."""
    plugins_open: bool | None = None
    custom_roles_open: bool | None = None
    platform_ai_open: bool | None = None


#: What a community may require, beyond naming one provider. ``sso`` means its
#: own single sign-on, whichever of its providers serves it — the deployment's
#: providers are not its own. ``totp`` means the session carried the account's
#: second factor; ``passkey`` that it was opened, or stepped up, with one. The
#: platform's ``login_method`` vocabulary minus ``password`` and ``email_otp``,
#: which only the deployment decides about: a community's rule is about what a
#: session has proved, and those two are about whether the deployment offers
#: them at all. The same asymmetry the database holds as CHECKs on
#: ``require_methods``.
GuildRequirableMethod = Literal[LoginMethod.sso, LoginMethod.totp, LoginMethod.passkey]


class CommunityAuthPolicyRead(SanitizedBaseModel):
    """The community's sign-in requirement. ``open`` is the default (no stored
    row). ``required`` names a provider a session must have satisfied, asks for
    the community's own single sign-on without naming which provider serves it, or
    both."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    policy: Literal["open", "required"]
    provider_id: int | None = None
    provider_slug: str | None = None
    provider_display_name: str | None = None
    require_methods: list[GuildRequirableMethod] = Field(default_factory=list)
    factor_required_by_platform: bool = False
    """Whether the server already asks every account for a second factor."""


class CommunityAuthPolicyUpdate(SanitizedBaseModel):
    policy: Literal["open", "required"]
    provider_id: int | None = None
    require_methods: list[GuildRequirableMethod] = Field(default_factory=list)
    """``sso`` asks for the community's own single sign-on and ``totp`` for the
    account's second factor; both may be asked for at once."""


class CommunityProviderReach(SanitizedBaseModel):
    """How many people in one part of a community have never signed in through
    one of its providers."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    provider_id: int
    count: int


class CommunityPeopleFigures(SanitizedBaseModel):
    """How many people one part of a community holds, and how many of them
    hold nothing yet that answers each kind of sign-in rule. Counts only,
    never who.

    ``never_through`` counts accounts with no link to a provider at all. A link
    the community's narrowing would refuse is not seen here, so each figure is
    the fewest a rule naming that provider would ask.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    total: int = 0
    without_factor: int = 0
    """Holding neither a confirmed authenticator nor a passkey."""
    without_passkey: int = 0
    never_through_any: int = 0
    """Never signed in through any of the community's providers."""
    never_through: list[CommunityProviderReach] = Field(default_factory=list)


class CommunityAuthSettingsRead(SanitizedBaseModel):
    """Every control on the superadmin seat's Security page, and what the
    deployment already asks beside them."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    auth_options: list[CommunityAuthOption] = Field(default_factory=list)
    auth_policy: CommunityAuthPolicyRead
    guest_auth_policy: CommunityAuthPolicyRead
    """What it asks of its guests instead. Open unless it says otherwise."""
    enforce_compliance_session: bool
    """Whether its members sign in again every twelve hours, whatever the deployment's
    own limit says."""
    require_second_factor: bool = False
    """Whether reaching it asks for a second factor. Which kinds count is the
    deployment's answer."""
    allow_push_notifications: bool = True
    """Whether its notifications may reach a phone. The server is asked too, and the
    stricter of the two applies."""
    allow_email_notifications: bool = True
    redact_notification_content: bool = False
    redact_notification_initiatives: list[int] = Field(default_factory=list)
    """Short of redacting everything, what it redacts: the initiatives it chose, its own
    notices (about no initiative and no tool), and the content of its community-wide
    plug-ins."""
    redact_community_notices: bool = False
    redact_community_plugins: bool = False
    push_allowed_by_platform: bool = True
    """Whether the server allows push notifications at all."""
    email_allowed_by_platform: bool = True
    redacted_by_platform: bool = False
    allow_engagement_ranking: bool = True
    """Whether search orders its content by how many members engaged with it lately."""
    engagement_ranking_allowed_by_platform: bool = True
    allow_ai: bool = True
    """Whether AI may reach its content."""
    allow_ai_initiatives: list[int] = Field(default_factory=list)
    """Short of every initiative, the initiatives AI reaches."""
    ai_offered_by_platform: bool = True
    use_platform_ai: bool = True
    """Whether its requests may use the operator's connections."""
    guest_max_days: int | None = None
    """The longest a guest may stay, in days; ``null`` leaves the server's limit."""
    guest_max_days_by_platform: int
    set_by_deployment: list[str] = Field(default_factory=list)
    """The rules above the deployment sets for this community: shown here, and changed
    only by the deployment."""
    member_figures: CommunityPeopleFigures
    """What each sign-in rule would ask of the community's members."""
    guest_figures: CommunityPeopleFigures


class CommunityAuthSettingsUpdate(SanitizedBaseModel):
    """The rules to change. An omitted field is left as it is.

    The whole request is one change: it is applied together or refused
    together, and a rule it loosens is loosened before one it tightens is
    checked. Tightening a rule needs the option it belongs to; loosening one
    never does.
    """

    auth_policy: CommunityAuthPolicyUpdate | None = None
    """The sign-in requirement, replaced as a whole."""
    guest_auth_policy: CommunityAuthPolicyUpdate | None = None
    """The guests' sign-in requirement, replaced as a whole."""
    enforce_compliance_session: bool | None = None
    require_second_factor: bool | None = None
    allow_push_notifications: bool | None = None
    allow_email_notifications: bool | None = None
    redact_notification_content: bool | None = None
    redact_notification_initiatives: list[int] | None = None
    """Replaced as a whole. An id that is not one of its initiatives is left out."""
    redact_community_notices: bool | None = None
    redact_community_plugins: bool | None = None
    allow_engagement_ranking: bool | None = None
    allow_ai: bool | None = None
    allow_ai_initiatives: list[int] | None = None
    """Replaced as a whole. An id that is not one of its initiatives is left out."""
    use_platform_ai: bool | None = None
    guest_max_days: int | None = Field(default=None, ge=1)
    """The longest a guest may stay, in days; ``null`` leaves the server's limit."""


class CommunityDeletionRequest(SanitizedBaseModel):
    """Body for ``DELETE /communities/{id}``.

    Deleting a community cascades through every initiative, project, task,
    file, membership, invite, and settings row it owns, so the
    endpoint gates on two confirmations:

    - ``confirmation_text`` must equal ``DELETE COMMUNITY <NAME>`` (the whole
      phrase uppercased) so the action can't be triggered by a stray click.
    - ``password`` is the current user's password. An account that holds
      none — one that signs in with a passkey or through an identity
      provider — has nothing to confirm with and answers with the phrase
      alone, mirroring the account-deletion endpoint, which is why it
      defaults to empty.
    """

    password: RawTextStr = ""
    confirmation_text: str


class CommunityOrderUpdate(SanitizedBaseModel):
    community_ids: list[int] = Field(min_length=1)


class CommunityEntitlementsRead(SanitizedBaseModel):
    """What an operator has turned on for one community, for its own admins.

    Deliberately its own read rather than fields on :class:`CommunityRead`: these
    are the operator's decisions about a community, they live on the separate
    ``guild_administration`` row, and only a community admin has any use for them —
    a member's community payload should not be carrying them at all.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    community_id: int = Field(validation_alias=AliasChoices("community_id", "guild_id"))
    branding_enabled: bool = True
    """Whether this community may upload banner artwork. A banner already uploaded keeps
    showing."""


class CommunityMembershipUpdate(SanitizedBaseModel):
    """Schema for updating a user's community membership role."""

    role: CommunityRole


class MemberDisplayNameUpdate(SanitizedBaseModel):
    """What a member is called in one community. ``None`` or blank clears it,
    and their handle shows again."""

    display_name: TitleStr | None = Field(
        default=None, max_length=MEMBER_DISPLAY_NAME_MAX_LENGTH
    )

    @model_validator(mode="before")
    @classmethod
    def _blank_is_none(cls, data: Any) -> Any:
        if (
            isinstance(data, dict)
            and isinstance(data.get("display_name"), str)
            and not data["display_name"].strip()
        ):
            data = {**data, "display_name": None}
        return data


class MemberApiAccessUpdate(SanitizedBaseModel):
    """Whether one member's personal API keys reach this community."""

    api_keys_allowed: bool


class LeaveCommunityEligibilityResponse(SanitizedBaseModel):
    """Response for checking if a user can leave a community.

    Two things stop them, and the caller is told which. Being the community's last
    admin is one. Holding its only superadmin seat while the community requires
    a sign-in is the other — the requirement is lifted from the surface that
    seat holds, so the seat stays for as long as the requirement does.

    Content they own is released on the way out and left unowned for a community
    admin to claim, so there is nothing to hand over first.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    can_leave: bool
    is_last_superadmin: bool = False


class DirectoryCommunityRead(SanitizedBaseModel):
    """One card in the community directory.

    Deliberately not a :class:`CommunityRead`: the reader is a stranger, so this
    carries only what the community published by opting in — its identity, its
    shelves, and how many people are already there. No membership fields (they
    have none), no lifecycle status, no administration. ``already_member`` and
    ``request_pending`` are about the *caller*: which button applies to them,
    beside the ``join_policy`` that says whether it joins or asks.

    ``online_count`` is how many of those people have the community open right now.
    It is a live reading rather than a stored one, taken from the process
    answering the request, so it is a sense of how busy a community is rather than a
    figure to reconcile against anything.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    name: str
    description: RichTextStr | None = None
    icon_url: str | None = None
    categories: list[CommunityCategory] = []
    member_count: int = 0
    online_count: int = 0
    already_member: bool = False
    join_policy: CommunityJoinPolicy = CommunityJoinPolicy.open
    request_pending: bool = False
    banner: CommunityBannerRead = CommunityBannerRead()
    """The community's banner, its ``image_url`` naming the card-sized picture."""
    location: CommunityLocation | None = None
    """Where the community is, if it said."""


class DirectoryCommunityPage(PageMeta):
    """A page of directory results."""

    items: list[DirectoryCommunityRead]
