import json
from typing import Annotated, Literal

from pydantic import AliasChoices, ConfigDict, EmailStr, Field, field_validator

from app.core.config import CaptchaProvider, StorageBackendKind
from app.core.login_methods import LoginMethod, SecondFactorRequirement
from app.core.rules import (
    MAX_GUILD_RETENTION_DAYS,
    MIN_GUILD_RETENTION_DAYS,
)
from app.core.user_input_validators import (
    EMAIL_DOMAINS_MAX,
    validate_email_domains,
    validate_provider_slug,
)
from app.models.platform.user_dm_settings import DmPolicy
from app.schemas.base import RawTextStr, SanitizedBaseModel, reject_null
from app.schemas.color import HexColorStr


class AuthProviderOwnerRead(SanitizedBaseModel):
    """One registry provider as the owner's settings read it — never the secret."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    slug: str
    display_name: str
    kind: str
    enabled: bool
    issuer: str | None = None
    client_id: str | None = None
    scopes: str | None = None
    role_claim_path: str | None = None
    allow_jit: bool
    listed: bool = True
    """Whether the main sign-in page shows it."""
    email_domains: list[str] = []
    """The email domains it speaks for: only on these does its ``email_verified`` prove
    an address."""
    asserts_second_factor: bool = False
    """Whether this provider's own account of a sign-in may answer a request for a
    second factor."""
    icon: str | None = None
    button_style: str | None = None
    secret_set: bool = False
    """Whether a client secret is stored. Its value is never returned."""
    secret_hint: str | None = None
    """The stored client secret's last characters behind a mask, when it is long enough
    to spare them."""
    callback_url: str = ""
    """Where this provider sends the browser back, to register with it. It never
    changes."""


def _validate_https_issuer(value: str) -> str:
    """https-only, matching discovery's rule — surfaced at write time instead
    of as a stray error mid-login."""
    if not value.startswith("https://") or len(value) <= len("https://"):
        raise ValueError("issuer must be an https:// URL")
    return value


class AuthProviderCreate(SanitizedBaseModel):
    """A new operator-global login provider. Complete rows only — the login
    flow refuses config-incomplete providers, so the CRUD does too."""

    slug: str = Field(max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    kind: Literal["oidc"] = "oidc"
    enabled: bool = True
    issuer: str
    client_id: str = Field(min_length=1)
    client_secret: RawTextStr | None = None  # None = public / PKCE-only
    scopes: str | None = Field(default="openid email profile", max_length=512)
    role_claim_path: str | None = Field(default=None, max_length=256)
    allow_jit: bool = False
    listed: bool = True
    email_domains: list[str] = Field(default_factory=list, max_length=EMAIL_DOMAINS_MAX)
    asserts_second_factor: bool = False
    icon: str | None = Field(default=None, max_length=64)
    button_style: str | None = Field(default=None, max_length=64)

    @field_validator("slug")
    @classmethod
    def _slug_shape(cls, value: str) -> str:
        return validate_provider_slug(value)

    @field_validator("email_domains")
    @classmethod
    def _domains(cls, value: list[str]) -> list[str]:
        return validate_email_domains(value)

    @field_validator("issuer")
    @classmethod
    def _issuer_https(cls, value: str) -> str:
        return _validate_https_issuer(value)


class AuthProviderUpdate(SanitizedBaseModel):
    """Partial update. ``client_secret``: absent = keep, empty = clear,
    value = replace. The slug is immutable — it is the identity the login
    URLs, flow states, and linked identities hang off."""

    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    enabled: bool | None = None
    issuer: str | None = None
    client_id: str | None = Field(default=None, min_length=1)
    client_secret: RawTextStr | None = None
    scopes: str | None = Field(default=None, max_length=512)
    role_claim_path: str | None = Field(default=None, max_length=256)
    allow_jit: bool | None = None
    listed: bool | None = None
    email_domains: list[str] | None = Field(default=None, max_length=EMAIL_DOMAINS_MAX)
    """Absent keeps the list; a list replaces it."""
    asserts_second_factor: bool | None = None
    icon: str | None = Field(default=None, max_length=64)
    button_style: str | None = Field(default=None, max_length=64)

    # An explicit null would strip config a login-ready row requires (the login
    # flow refuses config-incomplete providers).
    _required = reject_null(
        "display_name",
        "issuer",
        "client_id",
        "enabled",
        "allow_jit",
        "listed",
        "email_domains",
        "asserts_second_factor",
    )

    @field_validator("issuer")
    @classmethod
    def _issuer_https(cls, value: str | None) -> str | None:
        return _validate_https_issuer(value) if value is not None else value

    @field_validator("email_domains")
    @classmethod
    def _domains(cls, value: list[str] | None) -> list[str] | None:
        return validate_email_domains(value) if value is not None else value


class AuthProviderDiscoverRequest(SanitizedBaseModel):
    """An address to look up before anything is saved."""

    issuer: str

    @field_validator("issuer")
    @classmethod
    def _issuer_https(cls, value: str) -> str:
        return _validate_https_issuer(value)


class AuthProviderProbeResult(SanitizedBaseModel):
    """What one look at a provider found.

    Named fields only. The document itself and the status that carried it stay
    server-side; ``error_code`` is what a failure says, and the detail behind
    it is in the log.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    ok: bool
    error_code: str | None = None
    issuer: str | None = None
    """The issuer, without a pasted ``.well-known`` suffix."""
    authorization_endpoint: str | None = None
    token_endpoint: str | None = None
    jwks_uri: str | None = None
    userinfo_endpoint: str | None = None
    signing_algs: list[str] = Field(default_factory=list)
    scopes_supported: list[str] = Field(default_factory=list)
    """The scopes the provider says it offers."""
    claims_supported: list[str] = Field(default_factory=list)
    callback_url_template: str = ""
    """Where the provider sends the browser back, with ``{slug}`` still to fill in."""


class ConnectableProviderRead(SanitizedBaseModel):
    """One provider a community may connect to, as the community sees it.

    Deliberately less than the operator's view: a community picks a provider by
    name. It holds no issuer and no client id, so it is shown neither — which
    also keeps one customer's identity provider out of another's list.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    display_name: str
    icon: str | None = None
    login_ready: bool = True
    """False where the operator has switched it off or left it half configured."""


#: One value a narrowing counts, bounded to what the column holds so an
#: over-long one is answered with a validation error rather than a database
#: one. The list is bounded too: a narrowing names a tenant, not a directory.
ClaimValue = Annotated[str, Field(max_length=256)]
MAX_CLAIM_VALUES = 64


class CommunityProviderConnectionRead(SanitizedBaseModel):
    """One community signing its members in through one provider.

    Also how an arrangement the community has not made itself is shown: the
    deployment's default for that provider, marked ``inherited``, which the
    community replaces by connecting to the provider itself.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int | None = None
    """``null`` where the community takes the server's own arrangement."""
    inherited: bool = False
    """Whether this is the server's arrangement rather than the community's."""
    provider_id: int
    provider_slug: str
    provider_display_name: str
    provider_icon: str | None = None
    claim: str | None = None
    """The verified claim that decides whether somebody belongs here: ``hd`` for a
    Google Workspace domain, ``tid`` for an Entra tenant. ``null`` with empty
    ``claim_values`` takes everybody the provider signs in."""
    claim_values: list[str] = Field(default_factory=list)
    enabled: bool
    auto_join: bool = False
    """Whether somebody this connection counts as theirs joins on arrival."""
    narrowing_approved: bool = False
    """Whether the server's staff have agreed that these values are the community's to
    claim. ``auto_join`` waits for it, and changing the values asks again."""
    accepts_provider_placement: bool = False
    """Whether the platform's rules for this provider may place people here."""
    login_ready: bool = True


class CommunityNarrowingAgreement(SanitizedBaseModel):
    """Whether these values are this community's to claim."""

    agreed: bool


class CommunityNarrowingPending(SanitizedBaseModel):
    """One community's claim, waiting to be answered."""

    connection_id: int
    community_id: int = Field(validation_alias=AliasChoices("community_id", "guild_id"))
    community_name: str = Field(
        validation_alias=AliasChoices("community_name", "guild_name")
    )
    provider_display_name: str
    claim: str
    claim_values: list[str]
    auto_join: bool
    agreed: bool


class CommunityProviderConnectionCreate(SanitizedBaseModel):
    """Connect to one of the providers on offer."""

    provider_id: int
    claim: str | None = Field(default=None, max_length=64)
    claim_values: list[ClaimValue] | None = Field(
        default=None, max_length=MAX_CLAIM_VALUES
    )
    enabled: bool = True
    auto_join: bool = False
    """Whether somebody this connection counts as theirs joins on arrival."""
    accepts_provider_placement: bool = False
    """Whether the platform's rules for this provider may place people here."""


class CommunityProviderConnectionUpdate(SanitizedBaseModel):
    """Change the narrowing, or take the button away. The provider a
    connection is to is not editable: pointing it elsewhere would change who
    gets in without saying so. Disconnect and connect instead."""

    claim: str | None = Field(default=None, max_length=64)
    claim_values: list[ClaimValue] | None = Field(
        default=None, max_length=MAX_CLAIM_VALUES
    )
    enabled: bool | None = None
    auto_join: bool | None = None
    accepts_provider_placement: bool | None = None


class PlatformProviderDefaultRead(SanitizedBaseModel):
    """How one provider is arranged for a community that has not said."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    provider_id: int
    claim: str | None = None
    claim_values: list[str] = Field(default_factory=list)
    enabled: bool = True


class PlatformProviderDefaultUpdate(SanitizedBaseModel):
    """Answer for a provider on behalf of the communities that have not.

    Carries the arrangement and nothing else. There is no ``auto_join`` here:
    a default names a provider, never a community, so who joins a community
    stays that community's to say.
    """

    claim: str | None = Field(default=None, max_length=64)
    claim_values: list[ClaimValue] | None = Field(
        default=None, max_length=MAX_CLAIM_VALUES
    )
    enabled: bool | None = None


class CommunityClaimRuleRead(SanitizedBaseModel):
    """One rule a community wrote: a group this provider asserts, and where
    somebody carrying it lands."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    provider_id: int
    provider_display_name: str
    provider_icon: str | None = None
    claim_value: str
    community_role: str = Field(
        validation_alias=AliasChoices("community_role", "guild_role")
    )
    initiative_id: int | None = None
    initiative_name: str | None = None
    initiative_role_id: int | None = None
    initiative_role_name: str | None = None


class CommunityClaimRuleCreate(SanitizedBaseModel):
    """Place the people carrying one group.

    Naming an initiative places them there as well as in the community, since
    somebody has to be in the community to be in one of its initiatives.
    """

    provider_id: int
    claim_value: str = Field(max_length=500)
    community_role: str = "member"
    initiative_id: int | None = None
    initiative_role_id: int | None = None


class CommunityClaimRuleUpdate(SanitizedBaseModel):
    """Change what a community's rule matches or where it lands. Its provider
    is not editable: a rule pointed elsewhere is a different rule."""

    claim_value: str | None = Field(default=None, max_length=500)
    community_role: str | None = None
    initiative_id: int | None = None
    initiative_role_id: int | None = None


class CommunityClaimRulesResponse(SanitizedBaseModel):
    """The rules, and whether the providers behind them report groups at all.

    Which claim carries groups is the operator's to set per provider. A
    community can write rules against a provider that has none, and they will
    never match anything, so the surface says which of its connections are
    ready to be written against rather than letting somebody find out later.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    rules: list[CommunityClaimRuleRead] = Field(default_factory=list)
    reporting_provider_ids: list[int] = Field(default_factory=list)
    """The providers this community connects to that report groups."""
    provider_rules: list[ProviderPlacementRuleRead] = Field(default_factory=list)
    """The server's own rules that place people in this community. The community can't
    change them."""
    placement_everywhere: bool = False
    """Whether the deployment applies its rules to every community they name."""


class ProviderPlacementRuleRead(SanitizedBaseModel):
    """One rule the platform wrote for a provider: which arrivals it matches,
    and where they land."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    provider_id: int
    provider_display_name: str
    provider_icon: str | None = None
    claim_value: str | None = None
    """The group it places. ``null`` where it names a directory instead, and places
    everybody arriving from it."""
    scope_claim: str | None = None
    """The verified claim and value naming which of the provider's directories the rule
    is about. Both or neither."""
    scope_value: str | None = None
    community_id: int = Field(validation_alias=AliasChoices("community_id", "guild_id"))
    community_name: str = Field(
        validation_alias=AliasChoices("community_name", "guild_name")
    )
    community_role: str = Field(
        validation_alias=AliasChoices("community_role", "guild_role")
    )
    initiative_id: int | None = None
    initiative_name: str | None = None
    initiative_role_id: int | None = None
    initiative_role_name: str | None = None
    applies: bool
    """Whether it places anybody now: the deployment applies provider rules everywhere,
    or the community accepts them on its connection."""


class ProviderPlacementRuleCreate(SanitizedBaseModel):
    """Place the people a provider asserts a group or a directory for.

    Naming an initiative places them there as well as in the community.
    """

    provider_id: int
    claim_value: str | None = Field(default=None, max_length=500)
    scope_claim: str | None = Field(default=None, max_length=64)
    scope_value: str | None = Field(default=None, max_length=256)
    community_id: int
    community_role: str = "member"
    initiative_id: int | None = None
    initiative_role_id: int | None = None


class ProviderPlacementRuleUpdate(CommunityClaimRuleUpdate):
    """Change what a platform rule matches or where it lands, a directory as
    well as a group. Its community is not editable either."""

    scope_claim: str | None = Field(default=None, max_length=64)
    scope_value: str | None = Field(default=None, max_length=256)


CommunityClaimRulesResponse.model_rebuild()


class PlacementProviderRead(SanitizedBaseModel):
    """A provider rules can be written for, as the placement page lists it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    display_name: str
    icon: str | None = None
    reports_groups: bool
    """Whether it is set up to say which groups somebody is in. A rule naming a group
    matches nothing until it is."""


class ProviderPlacementResponse(SanitizedBaseModel):
    """Everything the placement page shows."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    placement_everywhere: bool
    providers: list[PlacementProviderRead] = Field(default_factory=list)
    rules: list[ProviderPlacementRuleRead] = Field(default_factory=list)


class PlacementEverywhereUpdate(SanitizedBaseModel):
    """Apply the platform's rules to every community they name, or only to
    the ones that accepted them."""

    enabled: bool


class PlacementCommunityRead(SanitizedBaseModel):
    """A community a rule may name, and whether a rule naming it applies."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    name: str
    placeable: bool
    """The deployment applies rules everywhere, or this community accepts the provider's
    rules on its connection."""


class PlacementInitiativeRoleRead(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    name: str
    is_manager: bool


class PlacementInitiativeRead(SanitizedBaseModel):
    """An initiative a rule may place people in, with the roles it offers."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    name: str
    roles: list[PlacementInitiativeRoleRead] = Field(default_factory=list)


class OIDCSettingsResponse(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    enabled: bool
    issuer: str | None = None
    client_id: str | None = None
    redirect_uri: str | None = None
    post_login_redirect: str | None = None
    mobile_redirect_uri: str | None = None
    provider_name: str | None = None
    scopes: list[str] = Field(default_factory=list)


class LoginMethodStatus(SanitizedBaseModel):
    """One way in, and what withdrawing it would cost."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    method: LoginMethod
    enabled: bool
    #: Whether this method can begin a session on its own. False for a second
    #: factor, which accompanies a sign-in rather than opening one — the one
    #: distinction that decides where the surface asks about it, so it is
    #: derived from ``PRIMARY_LOGIN_METHODS`` here rather than listed again
    #: in the frontend.
    primary: bool
    """Whether this method can begin a session on its own. False for a second factor,
    which accompanies a sign-in."""
    answers_factor: bool = False
    """Whether this method can answer when a second factor is asked for. A passkey both
    signs in and answers."""
    would_strand: int
    """How many accounts can sign in today and could not if this method
    were withdrawn."""


class AccountsWithoutFactor(SanitizedBaseModel):
    """How many accounts each level would ask to set a second factor up.

    Both figures on every read, so the page states the consequence of a choice
    before it is made rather than after it binds anybody.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    platform_roles: int
    """Accounts above ``member`` on the platform ladder holding neither an authenticator
    nor a passkey."""
    everyone: int
    """Every live account holding neither."""


class PlatformAuthSettingsResponse(SanitizedBaseModel):
    """The ways in this deployment permits, with the facts a change would turn
    on."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    methods: list[LoginMethodStatus]
    communities_requiring_sign_in: int = Field(
        validation_alias=AliasChoices(
            "communities_requiring_sign_in", "guilds_requiring_sign_in"
        )
    )
    """The communities that require a sign-in through a provider of their own. Single
    sign-on can't be withdrawn while there are any."""
    factor_methods_permitted: bool = True
    """Whether the server permits anything that can answer a second factor: the
    authenticator app or a passkey. Without one, a second factor can't be required."""
    session_max_hours: int | None = None
    """How long somebody may stay signed in before signing in again, in hours; ``null``
    for thirty days."""
    session_idle_minutes: int | None = None
    """How long a session may be left alone before it ends, in minutes; ``null`` for the
    server's configured limit."""
    second_factor_requirement: SecondFactorRequirement = SecondFactorRequirement.nobody
    """Who this deployment asks to hold a second factor."""
    breached_password_check_enabled: bool = True
    """Whether a new password is checked against the breach corpus. Only the first five
    characters of its hash leave the server."""
    accounts_without_factor: AccountsWithoutFactor
    """What each level would ask for, as things stand."""


class PlatformAuthSettingsUpdate(SanitizedBaseModel):
    """The rules to change. An omitted field is left as it is.

    The whole request is one change: it is applied together or refused
    together, and a rule it loosens is loosened before one it tightens is
    checked. Nobody is signed out by any of it.
    """

    methods: list[LoginMethod] | None = Field(default=None, min_length=1)
    """The ways in to permit from now on, at least one. Order and repetition are
    ignored."""
    acknowledge_stranded: int | None = Field(default=None, ge=0)
    """Set to go ahead with a change to ``methods`` that leaves accounts without a way
    in. It has to equal the number the server counts now."""
    second_factor_requirement: SecondFactorRequirement | None = None
    """Who to ask for a second factor. An account it covers is asked at its next
    request; a personal API key works again once its owner holds one."""
    session_max_hours: int | None = Field(default=None, ge=1, le=87600)
    """How long somebody may stay signed in before signing in again, in hours. ``null``
    is thirty days."""
    session_idle_minutes: int | None = Field(default=None, ge=1, le=525600)
    """How long a session may be left alone before it ends, in minutes. ``null`` is the
    server's configured limit."""
    breached_password_check_enabled: bool | None = None
    """Whether a new password is checked against the breach corpus. Off, for a
    deployment that cannot reach it."""


class InterfaceSettingsResponse(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    light_accent_color: str
    dark_accent_color: str
    cookie_consent_enabled: bool
    """Whether visitors are asked what this server may keep in their browser."""


class InterfaceSettingsUpdate(SanitizedBaseModel):
    light_accent_color: HexColorStr
    """The accent color in the light theme, as a hex color."""
    dark_accent_color: HexColorStr
    cookie_consent_enabled: bool | None = None
    """Whether visitors are asked what this server may keep in their browser."""


class CommunitySettingsResponse(SanitizedBaseModel):
    """Whether this deployment runs a community directory.

    Read back by the owner's settings page after a write; everyone else learns
    the same fact from ``GET /config``, which is where the SPA reads it to
    decide whether to offer the directory at all.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    community_directory_enabled: bool
    age_gate_enabled: bool
    default_dm_policy: DmPolicy
    """The policy a newly created account starts on. Read once, when the account is
    made; changing it moves no existing account."""
    direct_messages_enabled: bool
    """Whether this server offers direct messages."""
    deleted_community_retention_days: int | None = None
    """How long a deleted community is kept before it is destroyed, in days; ``null``
    keeps it."""
    deleted_account_retention_days: int | None = None
    """How long a deleted account is kept before it is erased, in days; ``null`` keeps
    it."""
    on_hold_community_deletion_days: int | None = None
    """How long a community stays on hold before it is deleted, in days; ``null`` never
    deletes it."""
    engagement_ranking_enabled: bool
    """Whether search may order a community's content by how many members engaged with
    it lately. Each community is asked too, and off wins."""
    guests_enabled: bool
    """Whether communities may have guests. Off, no guest reaches anything until it is
    back on."""
    max_guest_days: int
    public_registration_enabled: bool
    """Whether somebody may register without an invite. Registration also closes while
    community creation is off."""
    community_creation_enabled: bool
    """Whether any account may create a community. Off, only an account that manages
    communities may."""
    community_creation_daily_limit: int
    """How many communities one account may create in a day; 0 is no limit."""
    community_export_cooldown_hours: int
    """How long a community waits between whole-community exports, in hours; 0 is no
    wait."""
    history_days: int
    """How long an item's history is kept, in days, in a community whose plan gives no
    figure of its own."""


class NotificationSettingsResponse(SanitizedBaseModel):
    """What this deployment permits a notification to leave the app carrying.

    Three answers, each also asked of every community; the stricter of the pair
    applies, so a community may decline what this permits and never the other
    way round.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    push_notifications_enabled: bool
    """Whether a notification may reach a phone."""
    email_notifications_enabled: bool
    """Whether a notification may reach a mailbox. Sign-in codes, password resets and
    notices about an account are always sent."""
    redact_notification_content: bool
    """Whether a notification that leaves the app says only what kind of thing happened,
    not what it is about."""


class NotificationSettingsUpdate(SanitizedBaseModel):
    push_notifications_enabled: bool
    email_notifications_enabled: bool
    redact_notification_content: bool


class CommunitySettingsUpdate(SanitizedBaseModel):
    community_directory_enabled: bool
    age_gate_enabled: bool | None = None
    """Whether an account must confirm it is 16 or older to join a community from the
    directory."""
    default_dm_policy: DmPolicy | None = None
    """Who may message a newly created account, until it chooses."""
    direct_messages_enabled: bool | None = None
    """Whether this server offers direct messages."""
    engagement_ranking_enabled: bool | None = None
    """Whether search may rank by engagement in any community."""
    deleted_community_retention_days: int | None = Field(
        default=None,
        ge=MIN_GUILD_RETENTION_DAYS,
        le=MAX_GUILD_RETENTION_DAYS,
    )
    """How long a deleted community is kept before it is destroyed, in days. ``null``
    keeps it."""
    deleted_account_retention_days: int | None = Field(
        default=None,
        ge=MIN_GUILD_RETENTION_DAYS,
        le=MAX_GUILD_RETENTION_DAYS,
    )
    """How long a deleted account is kept before it is erased, in days. ``null`` keeps
    it."""
    on_hold_community_deletion_days: int | None = Field(
        default=None,
        ge=MIN_GUILD_RETENTION_DAYS,
        le=MAX_GUILD_RETENTION_DAYS,
    )
    """How long a community stays on hold before it is deleted, in days. ``null`` never
    deletes it."""
    guests_enabled: bool | None = None
    """Whether communities may have guests."""
    max_guest_days: int | None = Field(default=None, ge=1, le=MAX_GUILD_RETENTION_DAYS)
    public_registration_enabled: bool | None = None
    """Whether somebody may register without an invite."""
    community_creation_enabled: bool | None = None
    community_creation_daily_limit: int | None = Field(default=None, ge=0, le=1000)
    community_export_cooldown_hours: int | None = Field(default=None, ge=0, le=8760)
    history_days: int | None = Field(
        default=None, ge=MIN_GUILD_RETENTION_DAYS, le=MAX_GUILD_RETENTION_DAYS
    )


class EmailSettingsResponse(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    host: str | None = None
    port: int | None = None
    secure: bool = False
    reject_unauthorized: bool = True
    username: str | None = None
    has_password: bool = False
    from_address: str | None = None
    test_recipient: EmailStr | None = None


class EmailSettingsUpdate(SanitizedBaseModel):
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    secure: bool = False
    reject_unauthorized: bool = True
    username: str | None = None
    password: RawTextStr | None = None
    from_address: str | None = None
    test_recipient: EmailStr | None = None


class EmailTestRequest(SanitizedBaseModel):
    recipient: EmailStr | None = None


class EmailTestResponse(SanitizedBaseModel):
    """Result of a test-email send. ``status`` is ``"sent"`` on success;
    failures surface as HTTP errors, not a status value here."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    status: str


# --- Object storage schemas ---


class StorageSettingsResponse(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    backend: StorageBackendKind = StorageBackendKind.local
    s3_bucket: str | None = None
    s3_region: str = "us-east-1"
    s3_endpoint_url: str | None = None
    s3_access_key_id: str | None = None
    has_secret_access_key: bool = False
    secret_access_key_hint: str | None = None
    """The stored secret's last characters, behind a mask."""
    s3_use_path_style: bool = False
    s3_local_fallback: bool = False


class StorageSettingsUpdate(SanitizedBaseModel):
    backend: StorageBackendKind = StorageBackendKind.local
    s3_bucket: str | None = None
    s3_region: str = "us-east-1"
    s3_endpoint_url: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: RawTextStr | None = None
    s3_use_path_style: bool = False
    s3_local_fallback: bool = False


class CaptchaSettingsResponse(SanitizedBaseModel):
    """What the settings page shows for the registration captcha.

    The secret is reported as stored or not, never returned — the same contract
    as the storage and email pages above.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    provider: CaptchaProvider | None = None
    site_key: str | None = None
    has_secret_key: bool = False
    secret_key_hint: str | None = None
    """The stored secret's last characters, behind a mask."""
    enforcing: bool = False
    """Whether it is on: a provider, a site key and a secret are all set."""


class CaptchaSettingsUpdate(SanitizedBaseModel):
    provider: CaptchaProvider | None = None
    site_key: str | None = None
    secret_key: RawTextStr | None = None
    """Omit to keep the stored secret; send ``null`` or an empty string to clear it."""


class PushSettingsResponse(SanitizedBaseModel):
    """What the settings page shows for push notifications (FCM)."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    enabled: bool = False
    project_id: str | None = None
    """The Firebase project."""
    application_id: str | None = None
    api_key: str | None = None
    sender_id: str | None = None
    has_service_account: bool = False


class PushSettingsUpdate(SanitizedBaseModel):
    enabled: bool = False
    project_id: str | None = None
    """The Firebase project."""
    application_id: str | None = None
    api_key: str | None = None
    sender_id: str | None = None
    service_account_json: RawTextStr | None = None
    """The service account, as JSON. Omit to keep the stored one; send ``null`` or an
    empty string to clear it."""

    @field_validator("service_account_json")
    @classmethod
    def _service_account_is_a_json_object(cls, value: str | None) -> str | None:
        """The key file Firebase issues is one JSON object; anything else is
        refused here rather than stored and failed on at the first send."""
        if value is None or not value.strip():
            return value
        try:
            parsed = json.loads(value)
        except ValueError:
            raise ValueError("service_account_json must be JSON") from None
        if not isinstance(parsed, dict):
            raise ValueError("service_account_json must be a JSON object")
        return value


class StorageTestResponse(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    success: bool
    message: str


class StorageBackfillStatusResponse(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    status: Literal["idle", "running", "complete", "failed"] = "idle"
    copied: int = 0
    skipped: int = 0
    failed: int = 0
    hash_mismatches: int = 0
    failed_keys: list[str] = Field(default_factory=list)
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None
