"""The rules the deployment and its communities store as rows.

A rule says what is asked or allowed of people: whether a notification may
reach a phone, how long a session may last, whether reaching a community asks
for a second factor. Each layer keeps its own in a table of its own —
``platform_rules`` for the deployment, ``community_rules`` for a community —
one row per rule that says something, holding its value in the one slot its
kind uses. No row is the rule's default, so a deployment or community that
never touched a rule holds nothing for it.

This module is the catalog of those rules: which exist at each layer, the slot
each keeps its value in, its default, and the operator option a community must
hold for its value to apply. ``app.services.platform.rules`` reads and writes
the rows; ``app.services.platform.auth_posture`` is the one write path, with
the checks each rule runs.

Adding a rule is an entry here, the hooks it needs in ``auth_posture``, and
the code that enforces it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from app.core.guild_auth_options import CommunityAuthOption
from app.core.login_methods import (
    DEFAULT_LOGIN_METHODS,
    LoginMethod,
    SecondFactorRequirement,
)
from app.models.platform.user_dm_settings import DmPolicy


class Slot(str, Enum):
    """Where a rule row keeps its value. A row sets exactly one."""

    #: An on/off answer.
    enabled = "enabled"
    #: A figure: hours, minutes, days.
    amount = "amount"
    #: One of a fixed set of values, the set ``rule_choices`` holds.
    choice = "choice"
    #: Sign-in methods: the deployment's, the ways in it permits; a
    #: community's, a sign-in requirement, the methods it asks for and beside
    #: them the provider it names, if any.
    methods = "methods"


@dataclass(frozen=True)
class SignInRequirement:
    """A community's sign-in requirement: ``open``, or ``required`` naming a
    provider its members arrive through, methods they must use, or both."""

    policy: str = "open"
    provider_id: int | None = None
    methods: frozenset[LoginMethod] = frozenset()


@dataclass(frozen=True)
class StoredRule:
    key: str
    slot: Slot
    #: What the rule says while no row does. A community's is also its loosest
    #: value: every community rule starts out asking nothing.
    default: bool | int | Enum | frozenset[LoginMethod] | SignInRequirement | None
    #: The option a community must hold for its value to apply, and to tighten
    #: it. Withdrawing the option stops the rule and leaves its row, so it
    #: applies again when the option comes back.
    entitlement: CommunityAuthOption | None = None
    #: A paid key: what a community's plan gives it. Only the deployment writes
    #: one — billing's sync, or the operator where billing does not manage
    #: plans — so a community never raises its own.
    paid: bool = False
    #: A surface key: whether the community may have that thing at all. Its
    #: default stands until the deployment says otherwise for one community;
    #: only the deployment writes one.
    surface: bool = False
    #: The field a community's chosen initiatives for this rule are read and
    #: written as: its rows that name an initiative, each saying the rule of
    #: that initiative alone. ``None`` for a rule said only of the community.
    per_initiative: str | None = None
    #: The rule this one is a part of. Only the community writes it, and a
    #: deployment row of that rule holds this one at its default too.
    part_of: str | None = None


class SetBy(str, Enum):
    """Who wrote a community's rule row or custom role. A value set above is
    owned above: a ``deployment`` row wins over the community's own."""

    #: The community, through its seat.
    community = "community"
    #: The deployment: billing's sync, or the operator's per-community route.
    deployment = "deployment"


def writers(rule: StoredRule) -> frozenset[SetBy]:
    """Who may write a community rule (``rule_key_writers``)."""
    if rule.paid or rule.surface:
        return frozenset({SetBy.deployment})
    if rule.part_of:
        return frozenset({SetBy.community})
    return frozenset(SetBy)


def choices(rule: StoredRule) -> tuple[str, ...]:
    """The values a ``choice`` rule may take: its default's enum."""
    assert isinstance(rule.default, Enum)
    return tuple(member.value for member in type(rule.default))


def _catalog(*rules: StoredRule) -> dict[str, StoredRule]:
    return {rule.key: rule for rule in rules}


_ON = Slot.enabled
_RESTRICTIONS = CommunityAuthOption.restrictions

#: The retention window a deployment gets until it says otherwise, in days.
#:
#: The figure is the deployment's, not a community's: one answer for everybody
#: on the server, set by whoever runs it. A community cannot shorten or extend
#: its own, which is what makes the window mean something to the person
#: deleting theirs.
DEFAULT_GUILD_RETENTION_DAYS = 90

#: The window a deployment gets for a deleted **account**, in days.
#:
#: Shorter than the community one by default: a community's window protects a
#: body of work that several people made, an account's protects one person
#: from a decision they made in a moment, and thirty days is what somebody
#: takes to change their mind.
#:
#: It is a separate figure from the community's rather than one setting for
#: both, because they answer to different things — what a deployment owes the
#: people in it, and what it owes the person leaving.
DEFAULT_ACCOUNT_RETENTION_DAYS = 30

#: How long a community sits on hold before it is deleted, in days.
#:
#: Deleted, not destroyed: once this runs out the community moves to
#: ``deleted`` and the retention window above starts, so an operator can still
#: put it back. The figure is the deployment's, like the retention window.
DEFAULT_HOLD_DELETION_DAYS = 30

#: How long an item's history is kept, in days, where a community's plan says
#: nothing: the deployment's answer for everybody on the server.
DEFAULT_HISTORY_DAYS = 90

#: The shortest window a deployment may set, for either. A day, because a
#: window measured in hours is not one somebody notices their mistake inside
#: of.
MIN_GUILD_RETENTION_DAYS = 1

#: The longest. Past this, the answer being asked for is "never", which is what
#: switching the window off says.
MAX_GUILD_RETENTION_DAYS = 3650

#: Each retention window's figure, by the rule that says whether the window
#: runs at all. Off is "never": nothing is removed on that timer, and the
#: figure is kept for when it is switched back on.
RETENTION_WINDOWS: dict[str, str] = {
    "deleted_account_retention_days": "erase_deleted_accounts",
    "deleted_community_retention_days": "destroy_deleted_communities",
    "on_hold_community_deletion_days": "delete_held_communities",
}

#: The deployment's rules.
PLATFORM_RULES: dict[str, StoredRule] = _catalog(
    # The absolute session limit, in hours; unset, thirty days
    # (``session_lifetime.DEFAULT_SESSION_HOURS``). ``AUTH_REFRESH_TTL_DAYS``
    # is the separate question of how long a session may be left alone.
    StoredRule("session_max_hours", Slot.amount, None),
    # The longest a session may be left alone, in minutes, narrowing
    # ``AUTH_REFRESH_TTL_DAYS``.
    StoredRule("session_idle_minutes", Slot.amount, None),
    # Whether a notification may reach a phone at all.
    StoredRule("push_notifications_enabled", _ON, True),
    # Whether a notification may reach a mailbox. Sign-in codes and notices an
    # account gets about itself are not notifications and always go.
    StoredRule("email_notifications_enabled", _ON, True),
    # Whether a notification that leaves the app says only what kind of thing
    # happened.
    StoredRule("redact_notification_content", _ON, False),
    # Whether search may order content by how many members engaged with it.
    StoredRule("engagement_ranking_enabled", _ON, True),
    # Which ways in the deployment permits. At least one, and one of them a
    # way to begin a session. A fresh deployment's first value is the
    # environment's (``AUTH_LOGIN_METHODS``), seeded once at its first boot.
    StoredRule("login_methods", Slot.methods, frozenset(DEFAULT_LOGIN_METHODS)),
    # Who the deployment asks to hold a second factor.
    StoredRule(
        "second_factor_requirement", Slot.choice, SecondFactorRequirement.nobody
    ),
    # The direct-message policy a newly created account starts on. Read once,
    # when the account is made; changing it moves no existing account.
    StoredRule("default_dm_policy", Slot.choice, DmPolicy.private),
    # Whether AI features run at all. On, the operator's connections serve the
    # communities they are offered to, beside each community's own.
    StoredRule("ai_enabled", _ON, False),
    # Whether somebody may register without an invite. Seeded from
    # ``ENABLE_PUBLIC_REGISTRATION`` when the rule arrived; registration also
    # closes while community creation is off.
    StoredRule("public_registration_enabled", _ON, True),
    # Whether an account may create a community. Off, only an account that
    # manages communities may. Seeded from ``DISABLE_GUILD_CREATION``.
    StoredRule("community_creation_enabled", _ON, True),
    # How many communities one account may create in a day; 0 is no limit.
    # Accounts that manage communities are not held to it. Seeded from
    # ``GUILD_CREATION_DAILY_LIMIT``.
    StoredRule("community_creation_daily_limit", Slot.amount, 5),
    # Whether a new password is checked against the breach corpus. Seeded from
    # ``HIBP_CHECK_ENABLED``.
    StoredRule("breached_password_check_enabled", _ON, True),
    # How long a community waits between whole-community exports, in hours;
    # 0 is no wait. Seeded from ``EXPORT_GUILD_COOLDOWN_HOURS``.
    StoredRule("community_export_cooldown_hours", Slot.amount, 48),
    # Whether an arriving visitor is asked what this deployment may keep in
    # their browser. Most deployments are a group's own server, reached by
    # people who were sent a link; an owner running a public front door turns
    # it on.
    StoredRule("cookie_consent_enabled", _ON, False),
    # Whether the deployment runs a community directory: the browsable list of
    # communities that opted in, and the invite-free join that goes with it.
    StoredRule("community_directory_enabled", _ON, False),
    # Whether the deployment checks age. Off is its owner asserting that every
    # account here belongs to an adult.
    StoredRule("community_age_gate_enabled", _ON, True),
    # Whether communities may have guests: outside people in for a set time,
    # who take no seat. Off, no guest membership admits anybody.
    StoredRule("guests_enabled", _ON, False),
    # The longest a guest membership may run, in days. A community's own
    # longest sits under it.
    StoredRule("max_guest_days", Slot.amount, 90),
    # Whether the platform's sign-in placement rules apply to every community
    # they name, rather than only to those that accepted them on their
    # connection.
    StoredRule("provider_placement_everywhere", _ON, False),
    # Whether the deployment offers direct messages at all. Off keeps every
    # channel and policy, so switching it back on restores them.
    StoredRule("direct_messages_enabled", _ON, True),
    # Whether a member's share to the marketplace goes on the shelf without
    # the owner's review.
    StoredRule("marketplace_members_publish_directly", _ON, False),
    # Whether the deployment follows the marketplace registry. Off stops the
    # background refresh; what already arrived stays.
    StoredRule("marketplace_registry_enabled", _ON, True),
    # Whether people here may send feedback to the Initiative team. Off,
    # nothing offers it and nothing is sent.
    StoredRule("feedback_enabled", _ON, True),
    # How long a deleted account is kept before it is erased, and whether it
    # is erased on a timer at all.
    StoredRule("erase_deleted_accounts", _ON, True),
    StoredRule(
        "deleted_account_retention_days", Slot.amount, DEFAULT_ACCOUNT_RETENTION_DAYS
    ),
    # How long a deleted community is kept before it is destroyed. Off is the
    # answer for a deployment that has undertaken to keep what its members put
    # in it.
    StoredRule("destroy_deleted_communities", _ON, True),
    StoredRule(
        "deleted_community_retention_days", Slot.amount, DEFAULT_GUILD_RETENTION_DAYS
    ),
    # How long a community stays on hold before it is deleted, counted from
    # its hold.
    StoredRule("delete_held_communities", _ON, True),
    StoredRule(
        "on_hold_community_deletion_days", Slot.amount, DEFAULT_HOLD_DELETION_DAYS
    ),
    # How long an item's history is kept, in days, for a community whose plan
    # gives it no figure of its own.
    StoredRule("history_days", Slot.amount, DEFAULT_HISTORY_DAYS),
)

#: The surface keys: what a community may have, each at its default until the
#: deployment says otherwise for it. What its seat configured stays, unused
#: while the surface is closed.
SURFACE_AI_CONNECTIONS = "surface.ai_connections"
SURFACE_PLATFORM_AI = "surface.platform_ai"
SURFACE_PLUGINS = "surface.plugins"
SURFACE_CUSTOM_ROLES = "surface.custom_roles"

#: A community's rules. Each is set by its seat and applies while the community
#: holds the option it needs.
COMMUNITY_RULES: dict[str, StoredRule] = _catalog(
    # Members sign in again every ``COMPLIANCE_SESSION_HOURS``.
    StoredRule("enforce_compliance_session", _ON, False, _RESTRICTIONS),
    # Reaching the community asks for a second factor.
    StoredRule("require_second_factor", _ON, False, _RESTRICTIONS),
    # The community's half of the three notification answers; the stricter of
    # its answer and the deployment's applies.
    StoredRule("allow_push_notifications", _ON, True, _RESTRICTIONS),
    StoredRule("allow_email_notifications", _ON, True, _RESTRICTIONS),
    # Redacting everything, or only the initiatives it chose and, beside
    # them, its own notices (those about no initiative and no tool) and its
    # community-wide plug-ins' content.
    StoredRule(
        "redact_notification_content",
        _ON,
        False,
        _RESTRICTIONS,
        per_initiative="redact_notification_initiatives",
    ),
    *(
        StoredRule(
            key, _ON, False, _RESTRICTIONS, part_of="redact_notification_content"
        )
        for key in ("redact_community_notices", "redact_community_plugins")
    ),
    # Its half of engagement ranking; off wins.
    StoredRule("allow_engagement_ranking", _ON, True, _RESTRICTIONS),
    # Whether AI may reach its content: every initiative, or only the ones it
    # chose, or none.
    StoredRule(
        "allow_ai", _ON, True, _RESTRICTIONS, per_initiative="allow_ai_initiatives"
    ),
    # Whether its requests may go to the operator's connections. Off, only its
    # own serve it. Needs no option: giving up what the deployment offers is
    # always the community's to do.
    StoredRule("use_platform_ai", _ON, True),
    # The longest a guest may stay, in days, under the deployment's ceiling.
    StoredRule("guest_max_days", Slot.amount, None, _RESTRICTIONS),
    # Whether a member's personal API keys reach the community. The seat sets
    # it member by member.
    StoredRule("api_keys", _ON, True, _RESTRICTIONS),
    # What reaching the community asks of its members, and of its guests.
    # Tightening one needs ``providers``. The provider or single sign-on it
    # names applies whatever the community holds, and the second factor it
    # asks for only while it holds ``providers``: the gate asks that part by
    # part, so these carry no option of their own.
    StoredRule("auth_policy", Slot.methods, SignInRequirement()),
    StoredRule("guest_auth_policy", Slot.methods, SignInRequirement()),
    # What the community's plan gives it. The switches are billing's
    # capability names; the figures are its limits, none without a row.
    # May say which of the deployment's providers it counts as its own, where
    # the people on them land, and whether members must arrive that way.
    StoredRule("community_sign_in", _ON, False, paid=True),
    # May refuse personal API keys and shorten the session limit.
    StoredRule("security_standards", _ON, False, paid=True),
    # May upload banner artwork and set brand colors and fonts.
    StoredRule("branding", _ON, True, paid=True),
    # May send a help request to whoever runs the deployment.
    StoredRule("help_requests", _ON, False, paid=True),
    # May export the audit log's entries about it.
    StoredRule("audit_export", _ON, False, paid=True),
    # May receive email at addresses of its own.
    StoredRule("email", _ON, False, paid=True),
    # The most members it may hold; guests take no seat.
    StoredRule("max_users", Slot.amount, None, paid=True),
    # The most guests it may hold at once; 0 lets no new guest in.
    StoredRule("max_guests", Slot.amount, None, paid=True),
    # The most it may store, in bytes.
    StoredRule("max_storage_bytes", Slot.amount, None, paid=True),
    # How long it keeps an item's history, in days; none without a row, which
    # leaves the deployment's figure.
    StoredRule("history_days", Slot.amount, None, paid=True),
    # Whether its seat may set up its own AI connections. Closed until the
    # deployment opens it; closed, those it has are not used.
    StoredRule(SURFACE_AI_CONNECTIONS, _ON, False, surface=True),
    # Whether the operator's AI connections serve it. Closed, only its own do.
    StoredRule(SURFACE_PLATFORM_AI, _ON, True, surface=True),
    # Whether its seat may install, configure and remove plug-ins. Closed, the
    # plug-ins it has keep running as they are.
    StoredRule(SURFACE_PLUGINS, _ON, True, surface=True),
    # Whether its admins may define and assign custom roles. Closed, the roles
    # it has keep applying as they are.
    StoredRule(SURFACE_CUSTOM_ROLES, _ON, True, surface=True),
)

#: The community rules the deployment sets beside a plan, through billing's
#: sync (its ``rules`` field): each on/off or figure rule it may write that the
#: plan's own fields do not carry.
SYNCED_RULES: frozenset[str] = frozenset(
    key
    for key, rule in COMMUNITY_RULES.items()
    if not rule.paid
    and SetBy.deployment in writers(rule)
    and rule.slot in (Slot.enabled, Slot.amount)
)

#: The paid key that grants each sign-in option.
OPTION_RULES: dict[CommunityAuthOption, str] = {
    CommunityAuthOption.providers: "community_sign_in",
    CommunityAuthOption.restrictions: "security_standards",
}
