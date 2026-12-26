"""The refusals a route declares: ``responses=refuses(...)``.

A route lists each code it refuses with under its status::

    @router.post("", responses=refuses({
        403: [KindMessages.WRITE_ACCESS_REQUIRED],
        404: [KindMessages.NOT_FOUND],
        422: [*USERNAME_CODES, CommonMessages.PERSON_CANNOT_READ],
    }))

A long run of codes several routes share is a list, here or in the route's own
file, and holds codes for one status.

A dependency says what it refuses with once, for every route that takes it
(:func:`refusing`). ``app/api/openapi.py`` adds that to each route, and what the
middleware and the request's shape refuse with. A test fails when a route
answers a code it doesn't declare.
"""

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from app.core.errors import PROBLEM_JSON
from app.core.messages import (
    AccessGrantMessages,
    AIMessages,
    AuthMessages,
    DashboardMessages,
    ExportMessages,
    FileMessages,
    GuildMessages,
    ImportEngineMessages,
    MarketplaceMessages,
    PluginChannelMessages,
    PluginDataMessages,
    PluginMessages,
    PluginServiceMessages,
    ProjectExportMessages,
    QueryMessages,
    RelationshipMessages,
    UserMessages,
    UsernameMessages,
)

Codes = Mapping[int, Sequence[str]]

#: What a refusal means, by status.
_MEANS = {
    400: "The request can't be carried out as it is.",
    401: "No credential, or one that isn't valid.",
    402: "The community's plan doesn't cover this.",
    403: "The caller may not do this.",
    404: "No such thing, or not one the caller can see.",
    409: "Something about it as it is now stands in the way.",
    410: "It is gone.",
    413: "The request is too large.",
    422: "The request doesn't fit. `errors` lists the fields at fault, if any.",
    429: "Too many requests. `Retry-After` says how many seconds to wait.",
    502: "Another service gave an answer that can't be used.",
    503: "Not available now.",
    504: "Another service took too long.",
    507: "No storage left for it.",
}


def refuses(*groups: Codes) -> dict[int | str, dict[str, Any]]:
    """A route's ``responses``: every code in ``groups``, by status."""
    codes: dict[int, set[str]] = defaultdict(set)
    for group in groups:
        for status, names in group.items():
            codes[status].update(names)
    return {
        status: {
            "description": _MEANS[status],
            "content": {
                PROBLEM_JSON: {
                    "schema": {"$ref": "#/components/schemas/Problem"},
                    "examples": {
                        code: {"$ref": f"#/components/examples/{status}-{code}"}
                        for code in sorted(codes[status])
                    },
                }
            },
        }
        for status in sorted(codes)
    }


def declared(responses: Mapping[int | str, Mapping[str, Any]]) -> Codes:
    """The codes :func:`refuses` put in a route's ``responses``."""
    return {
        int(status): list(response["content"][PROBLEM_JSON]["examples"])
        for status, response in responses.items()
        if "examples" in response.get("content", {}).get(PROBLEM_JSON, {})
    }


#: Where :func:`refusing` keeps a dependency's codes.
REFUSES_ATTRIBUTE = "__refuses__"


def refusing[T: Callable[..., Any]](*groups: Codes) -> Callable[[T], T]:
    """A dependency's refusals, for every route that takes it."""

    def mark(dependency: T) -> T:
        setattr(dependency, REFUSES_ATTRIBUTE, groups)
        return dependency

    return mark


# --- Who is asking, which the dependencies in ``app/api/deps.py`` refuse with ---

SIGNED_IN: Codes = {
    401: [
        AuthMessages.COULD_NOT_VALIDATE_CREDENTIALS,
        AuthMessages.INVALID_TOKEN,
        AuthMessages.NOT_AUTHENTICATED,
    ],
    403: [UserMessages.API_KEY_READ_ONLY, UserMessages.API_KEY_RESOURCE_ONLY],
    404: [AuthMessages.USER_NOT_FOUND],
}

#: An account that may be used.
ACCOUNT: Codes = {
    400: [AuthMessages.INACTIVE_USER],
    403: [AuthMessages.ACCOUNT_SUSPENDED],
}

#: The same, signed in as the deployment asks.
ACTIVE: Codes = {**ACCOUNT, 401: [GuildMessages.PLATFORM_AUTH_FACTOR_REQUIRED]}

#: A community's settings, which its sign-in rule and age limit don't close.
COMMUNITY_SETTINGS: Codes = {
    403: [
        GuildMessages.COMMUNITY_ACCESS_DENIED,
        GuildMessages.COMMUNITY_AI_REFUSED,
        GuildMessages.COMMUNITY_API_KEYS_REFUSED,
    ],
}

COMMUNITY_SEAT: Codes = {
    403: [*COMMUNITY_SETTINGS[403], GuildMessages.COMMUNITY_SUPERADMIN_REQUIRED]
}

IN_COMMUNITY: Codes = {
    401: [
        GuildMessages.COMMUNITY_AUTH_FACTOR_REQUIRED,
        GuildMessages.COMMUNITY_AUTH_PASSKEY_REQUIRED,
        GuildMessages.COMMUNITY_AUTH_STEP_UP_REQUIRED,
    ],
    403: [
        *COMMUNITY_SETTINGS[403],
        GuildMessages.AGE_BELOW_MINIMUM,
        GuildMessages.AGE_CONFIRMATION_REQUIRED,
    ],
}

#: Changing a community with an access grant, which may only read.
GRANT_WRITES: Codes = {403: [AccessGrantMessages.WRITE_GRANT_REQUIRED]}

#: A plug-in asking without the scope.
SCOPED: Codes = {403: [PluginMessages.SCOPE_REQUIRED]}

# --- Codes many routes share, each list for one status --------------------------

_SQL_CODES = [
    QueryMessages.AMBIGUOUS_FIELD,
    QueryMessages.DATE_RANGE_NEEDS_A_DATE,
    QueryMessages.DUPLICATE_ALIAS,
    QueryMessages.FIELD_NOT_SELECTABLE,
    QueryMessages.FILTER_NEEDS_A_KIND,
    QueryMessages.GRAIN_NEEDS_DATE_TRUNC,
    QueryMessages.JOIN_WITHOUT_CONDITION,
    QueryMessages.MISSING_RELATION,
    QueryMessages.ONE_STATEMENT_ONLY,
    QueryMessages.PLUGIN_ARGUMENTS,
    QueryMessages.QUALIFIED_RELATION,
    QueryMessages.READ_ONLY,
    QueryMessages.RESERVED_NAME,
    QueryMessages.SHEET_ARGUMENTS,
    QueryMessages.STAR_NOT_ALLOWED,
    QueryMessages.TOO_MANY_RELATIONS,
    QueryMessages.UNKNOWN_FIELD,
    QueryMessages.UNKNOWN_RELATION,
    QueryMessages.UNPARSEABLE,
    QueryMessages.UNSUPPORTED_FUNCTION,
    QueryMessages.UNSUPPORTED_SYNTAX,
    QueryMessages.VIEWER_NEEDS_A_PERSON,
]

#: Links to other things.
LINK_CODES = [
    RelationshipMessages.BETWEEN_PEOPLE,
    RelationshipMessages.CROSS_INITIATIVE,
    RelationshipMessages.DERIVED,
    RelationshipMessages.ENDPOINT_ARCHIVED,
    RelationshipMessages.NO_ENDS,
    RelationshipMessages.SELF,
]

#: A query written as SQL.
QUERY_CODES = [
    *_SQL_CODES,
    QueryMessages.EXECUTION_FAILED,
    QueryMessages.SHEET_NAME_AMBIGUOUS,
    QueryMessages.SHEET_NOT_A_SPREADSHEET,
    QueryMessages.SHEET_NOT_FOUND,
    QueryMessages.SHEET_RANGE_INVALID,
    QueryMessages.SHEET_RANGE_TOO_LARGE,
    QueryMessages.SHEET_UNKNOWN,
    QueryMessages.SHEET_UNREADABLE,
]

#: A dashboard's widgets, and the query each reads.
WIDGET_CODES = [
    *_SQL_CODES,
    DashboardMessages.BINDING_SQL_MISSING,
    DashboardMessages.BINDING_SQL_TOO_LONG,
    DashboardMessages.BINDING_INVALID,
    DashboardMessages.BINDING_SOURCE_NOT_ALLOWED,
    DashboardMessages.BINDING_SOURCE_UNKNOWN,
    DashboardMessages.CONTROL_DUPLICATE,
    DashboardMessages.CONTROL_INVALID,
    DashboardMessages.DEFINITION_INVALID,
    DashboardMessages.DEFINITION_VERSION_UNSUPPORTED,
    DashboardMessages.TOO_MANY_WIDGETS,
    DashboardMessages.WIDGET_ID_DUPLICATE,
    DashboardMessages.WIDGET_INVALID,
    DashboardMessages.WIDGET_OPTION_INVALID,
    DashboardMessages.WIDGET_TYPE_UNKNOWN,
    DashboardMessages.WIDGET_MAPPING_INVALID,
]

#: What to export, and as what.
EXPORT_CODES = [
    ExportMessages.EXPORT_INVALID_FORMAT,
    ExportMessages.EXPORT_INVALID_PARAMS,
    ExportMessages.EXPORT_THIRD_PARTY_PLUGIN,
    ExportMessages.EXPORT_TOO_LARGE,
    QueryMessages.CONTROL_PICK_INVALID,
]

#: An envelope read into an initiative.
IMPORT_CODES = [
    FileMessages.SMART_LINK_URL_INVALID,
    FileMessages.SMART_LINK_URL_REQUIRED,
    FileMessages.SPREADSHEET_INVALID_PAYLOAD,
    ImportEngineMessages.IMPORT_INVALID_ENVELOPE,
    ImportEngineMessages.IMPORT_INVALID_PARAMS,
    ImportEngineMessages.IMPORT_SCHEMA_VERSION_UNSUPPORTED,
    ImportEngineMessages.IMPORT_TOOL_DISABLED,
    ProjectExportMessages.NO_TASK_STATUSES,
]

#: The AI isn't set up.
AI_SETUP_CODES = [
    AIMessages.INVALID_API_KEY,
    AIMessages.INVALID_BASE_URL,
    AIMessages.MODEL_NOT_FOUND,
    AIMessages.MODEL_REQUIRED,
    AIMessages.NOT_CONFIGURED,
    AIMessages.NOT_ENABLED,
]

#: The AI provider refused or failed.
AI_PROVIDER_CODES = [
    AIMessages.OUT_OF_CREDIT,
    AIMessages.PROVIDER_ERROR,
    AIMessages.PROVIDER_UNAVAILABLE,
    AIMessages.RATE_LIMITED,
    AIMessages.SPEND_LIMIT_REACHED,
]

#: What a plug-in says of its own service.
PLUGIN_SERVICE_CODES = [
    PluginServiceMessages.INVALID_BASE_URL,
    PluginServiceMessages.INVALID_JWKS,
    PluginServiceMessages.INVALID_JWKS_URI,
    PluginServiceMessages.INVALID_ORIGIN,
    PluginServiceMessages.INVALID_PAGE_ORIGIN,
]

#: Asking a plug-in's service.
PLUGIN_DATA_CODES = [
    PluginChannelMessages.GUILD_READ_ONLY,
    PluginChannelMessages.INSTALL_DISABLED,
    PluginDataMessages.CONNECTION_REQUIRED,
    PluginDataMessages.NEEDS_CONFIGURATION,
    PluginDataMessages.PLUGIN_DISABLED,
    PluginDataMessages.SERVICE_DISABLED,
]

#: A Marketplace listing this deployment may not be able to install.
LISTING_CODES = [
    MarketplaceMessages.LISTING_NEEDS_PLUGIN,
    MarketplaceMessages.LISTING_PLUGIN_API_INCOMPATIBLE,
    MarketplaceMessages.LISTING_UNAVAILABLE,
    MarketplaceMessages.LISTING_VERSION_INCOMPATIBLE,
]

USERNAME_CODES = [
    UsernameMessages.INVALID_CHARACTERS,
    UsernameMessages.MUST_START_WITH_LETTER,
    UsernameMessages.RESERVED,
    UsernameMessages.TOO_LONG,
    UsernameMessages.TOO_SHORT,
    UsernameMessages.UNAVAILABLE,
]

#: Becoming a member of a community.
JOIN_CODES = [
    GuildMessages.BANNED_FROM_COMMUNITY,
    GuildMessages.AGE_BELOW_MINIMUM,
    GuildMessages.POOL_USER_LIMIT_REACHED,
    GuildMessages.COMMUNITY_USER_LIMIT_REACHED,
]

#: Using an invite.
INVITE_CODES = [
    GuildMessages.INVITE_DURING_ACCESS_GRANT,
    GuildMessages.INVITE_EMAIL_MISMATCH,
    GuildMessages.INVITE_EXPIRED_OR_USED,
    GuildMessages.INVITE_NOT_FOUND,
]
