"""The refusals a route declares: ``responses=refuses(...)``.

A group is a status and the codes answered with it, and holds what several
routes share: what a service they call refuses with, or a kind of access they
ask for. A route names its groups and what is its own::

    @router.post("", responses=refuses(WRITE, TAGS, {409: [TaskMessages.STATUS_AT_LIMIT]}))

A dependency says what it refuses with once, for every route that takes it
(:func:`refusing`). ``app/api/openapi.py`` adds that to each route, and what the
middleware and the request's shape refuse with. A test fails when a route
that declares its refusals answers a code it doesn't.
"""

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from app.core.errors import PROBLEM_JSON
from app.core.messages import (
    AccessGrantMessages,
    AIMessages,
    AttachmentMessages,
    AuthMessages,
    AuthProviderMessages,
    CalendarEventMessages,
    ChecklistMessages,
    CommentMessages,
    CommonMessages,
    DashboardMessages,
    ExportMessages,
    FileMessages,
    FolderMessages,
    GuildMessages,
    ImportEngineMessages,
    InitiativeMessages,
    KindMessages,
    MarketplaceMessages,
    PasswordMessages,
    PluginChannelMessages,
    PluginDataMessages,
    PluginMessages,
    PluginServiceMessages,
    ProjectExportMessages,
    PropertyMessages,
    QueryMessages,
    RelationshipMessages,
    SettingsMessages,
    SharingMessages,
    TagMessages,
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
    422: "The request doesn't fit. `errors` lists each field.",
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

# --- Access -------------------------------------------------------------------

#: Reading one thing named in the path.
READ: Codes = {403: [KindMessages.TOOL_NOT_ENABLED], 404: [KindMessages.NOT_FOUND]}

#: Changing one thing named in the path.
WRITE: Codes = {
    403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
    404: [KindMessages.NOT_FOUND],
}

#: Changing a tool named in the request. A member of its initiative it isn't
#: shared with is told so with a 403.
WRITE_TOOL: Codes = {**WRITE, 403: [*WRITE[403], KindMessages.NOT_FOUND]}

#: Reading a tool. A member of its initiative it isn't shared with is told so
#: with a 403.
READ_TOOL: Codes = {
    **READ,
    403: [*READ[403], KindMessages.NOT_FOUND],
}

#: An initiative named in the request.
IN_INITIATIVE: Codes = {
    404: [InitiativeMessages.NOT_FOUND],
}

#: Making something in an initiative.
CREATE: Codes = {
    **IN_INITIATIVE,
    403: [KindMessages.CREATE_PERMISSION_REQUIRED, KindMessages.TOOL_NOT_ENABLED],
}

# --- What a request holds -----------------------------------------------------

#: A list's ``conditions`` and ``sort``.
FILTERED: Codes = {
    400: [QueryMessages.INVALID_CONDITIONS, QueryMessages.INVALID_SORT_FIELDS]
}

#: A person named by a plug-in, which knows people by its own references.
PEOPLE: Codes = {422: [PluginMessages.REFERENCE_UNKNOWN]}

#: People put on something, who must be able to open it.
ASSIGNED: Codes = {422: [*PEOPLE[422], CommonMessages.PERSON_CANNOT_READ]}

#: A title or a name. Some characters start a mention or a tag.
NAMED: Codes = {422: ["RESERVED_SIGIL_IN_NAME"]}

#: A change that sets a field which can't be empty to ``null``.
CHANGED: Codes = {422: ["FIELD_CANNOT_BE_NULL"]}

TAGGED: Codes = {400: [TagMessages.INVALID_TAG_IDS]}

#: Custom property values.
PROPERTIES: Codes = {
    400: [
        PropertyMessages.INVALID_VALUE_FOR_TYPE,
        PropertyMessages.OPTION_NOT_IN_DEFINITION,
    ],
    403: [PropertyMessages.SIGNER_ONLY],
    404: [PropertyMessages.DEFINITION_NOT_FOUND],
}

#: Links to other things.
LINKED: Codes = {
    400: [
        RelationshipMessages.BETWEEN_PEOPLE,
        RelationshipMessages.CROSS_INITIATIVE,
        RelationshipMessages.DERIVED,
        RelationshipMessages.ENDPOINT_ARCHIVED,
        RelationshipMessages.NO_ENDS,
        RelationshipMessages.SELF,
    ],
    403: [
        RelationshipMessages.ITEM_NOT_WRITABLE,
        RelationshipMessages.SOURCE_NOT_WRITABLE,
    ],
    404: [RelationshipMessages.ENDPOINT_NOT_FOUND],
}

CHECKLIST: Codes = {
    400: [
        ChecklistMessages.DUPLICATE_ITEM_ID,
        ChecklistMessages.TEXT_EMPTY,
        ChecklistMessages.TOO_LONG,
    ],
    422: ["INVALID_CHECKLIST_ITEM_ID"],
}

REPEATS: Codes = {422: [CalendarEventMessages.RECURRENCE_INVALID]}

#: Pictures and files kept with what is written.
STORES_FILES: Codes = {
    507: [
        AttachmentMessages.POOL_STORAGE_FULL,
        AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
    ]
}

#: Posting a comment.
COMMENTS: Codes = {
    403: [
        CommentMessages.COMMENTS_DISABLED,
        CommentMessages.LOCKED,
        CommentMessages.PERMISSION_DENIED,
    ],
    **STORES_FILES,
}

#: Asking the AI for something (``AIRequestError``).
AI: Codes = {
    400: [
        AIMessages.INVALID_API_KEY,
        AIMessages.INVALID_BASE_URL,
        AIMessages.MODEL_NOT_FOUND,
        AIMessages.MODEL_REQUIRED,
        AIMessages.NOT_CONFIGURED,
        AIMessages.NOT_ENABLED,
    ],
    402: [AIMessages.NO_CREDITS],
    429: [AIMessages.BUSY],
    502: [
        AIMessages.OUT_OF_CREDIT,
        AIMessages.PROVIDER_ERROR,
        AIMessages.PROVIDER_UNAVAILABLE,
        AIMessages.RATE_LIMITED,
        AIMessages.SPEND_LIMIT_REACHED,
    ],
}

#: Who a new thing is shared with.
SHARED: Codes = {
    403: [PluginMessages.SHARING_NOT_AVAILABLE],
    422: [
        KindMessages.GRANTEE_LACKS_ACCESS,
        SharingMessages.PLUGIN_INSTALL_GRANT_NOT_SET_HERE,
    ],
}

#: Making something for a plug-in, which its community must have.
FOR_PLUGIN: Codes = {
    403: [
        GuildMessages.COMMUNITY_ADMIN_REQUIRED,
        KindMessages.COMMUNITY_PLUGIN_REQUIRED,
    ],
}

IN_FOLDER: Codes = {
    404: [FolderMessages.NOT_FOUND],
}

#: A file, scanned before it is kept.
SCANNED: Codes = {
    400: [FileMessages.REFUSED_BY_SCAN],
    503: [FileMessages.SCANNER_UNAVAILABLE],
}


_SQL = [
    QueryMessages.AMBIGUOUS_FIELD,
    QueryMessages.DUPLICATE_ALIAS,
    QueryMessages.GRAIN_NEEDS_DATE_TRUNC,
    QueryMessages.JOIN_WITHOUT_CONDITION,
    QueryMessages.MISSING_RELATION,
    QueryMessages.ONE_STATEMENT_ONLY,
    QueryMessages.PLUGIN_ARGUMENTS,
    QueryMessages.QUALIFIED_RELATION,
    QueryMessages.READ_ONLY,
    QueryMessages.RESERVED_NAME,
    QueryMessages.SHEET_ARGUMENTS,
    QueryMessages.TOO_MANY_RELATIONS,
    QueryMessages.UNKNOWN_RELATION,
    QueryMessages.UNPARSEABLE,
    QueryMessages.UNSUPPORTED_FUNCTION,
    QueryMessages.UNSUPPORTED_SYNTAX,
    QueryMessages.VIEWER_NEEDS_A_PERSON,
]

#: A query written as SQL.
QUERIED: Codes = {
    400: [
        *_SQL,
        QueryMessages.EXECUTION_FAILED,
        QueryMessages.SHEET_NAME_AMBIGUOUS,
        QueryMessages.SHEET_NOT_A_SPREADSHEET,
        QueryMessages.SHEET_NOT_FOUND,
        QueryMessages.SHEET_RANGE_INVALID,
        QueryMessages.SHEET_RANGE_TOO_LARGE,
        QueryMessages.SHEET_UNKNOWN,
        QueryMessages.SHEET_UNREADABLE,
    ],
    503: [QueryMessages.INTERRUPTED],
    504: [QueryMessages.TIMED_OUT],
}

#: A dashboard's widgets, and the query each reads.
WIDGETS: Codes = {
    422: [
        *_SQL,
        DashboardMessages.BINDING_INVALID,
        DashboardMessages.BINDING_SOURCE_NOT_ALLOWED,
        DashboardMessages.BINDING_SOURCE_UNKNOWN,
        DashboardMessages.BINDING_SQL_MISSING,
        DashboardMessages.BINDING_SQL_TOO_LONG,
        DashboardMessages.CONTROL_DUPLICATE,
        DashboardMessages.CONTROL_INVALID,
        DashboardMessages.DEFINITION_INVALID,
        DashboardMessages.DEFINITION_VERSION_UNSUPPORTED,
        DashboardMessages.TOO_MANY_WIDGETS,
        DashboardMessages.WIDGET_ID_DUPLICATE,
        DashboardMessages.WIDGET_INVALID,
        DashboardMessages.WIDGET_MAPPING_INVALID,
        DashboardMessages.WIDGET_OPTION_INVALID,
        DashboardMessages.WIDGET_TYPE_UNKNOWN,
    ],
}

# --- Exports, imports and plug-ins ---------------------------------------------

#: A file of what the caller can see.
EXPORTED: Codes = {
    400: [
        ExportMessages.EXPORT_INVALID_FORMAT,
        ExportMessages.EXPORT_INVALID_PARAMS,
        ExportMessages.EXPORT_THIRD_PARTY_PLUGIN,
        ExportMessages.EXPORT_TOO_LARGE,
        QueryMessages.CONTROL_PICK_INVALID,
    ],
    403: [KindMessages.NO_ACCESS],
}

#: An envelope read into an initiative.
IMPORTED: Codes = {
    **WIDGETS,
    400: [
        FileMessages.SMART_LINK_URL_INVALID,
        FileMessages.SMART_LINK_URL_REQUIRED,
        FileMessages.SPREADSHEET_INVALID_PAYLOAD,
        ImportEngineMessages.IMPORT_INVALID_ENVELOPE,
        ImportEngineMessages.IMPORT_INVALID_PARAMS,
        ImportEngineMessages.IMPORT_SCHEMA_VERSION_UNSUPPORTED,
        ImportEngineMessages.IMPORT_TOOL_DISABLED,
        ProjectExportMessages.NO_TASK_STATUSES,
    ],
    403: [
        ImportEngineMessages.IMPORT_PERMISSION_REQUIRED,
        ImportEngineMessages.IMPORT_WRITE_REQUIRED,
    ],
    404: [ImportEngineMessages.IMPORT_INVALID_PARAMS],
}

#: A Marketplace listing this deployment can install.
LISTING: Codes = {
    404: [MarketplaceMessages.LISTING_NOT_FOUND],
    409: [
        MarketplaceMessages.LISTING_NEEDS_PLUGIN,
        MarketplaceMessages.LISTING_PLUGIN_API_INCOMPATIBLE,
        MarketplaceMessages.LISTING_UNAVAILABLE,
        MarketplaceMessages.LISTING_VERSION_INCOMPATIBLE,
    ],
}

#: What a plug-in says of its own service.
PLUGIN_SERVICE: Codes = {
    400: [
        PluginServiceMessages.INVALID_BASE_URL,
        PluginServiceMessages.INVALID_JWKS,
        PluginServiceMessages.INVALID_JWKS_URI,
        PluginServiceMessages.INVALID_ORIGIN,
        PluginServiceMessages.INVALID_PAGE_ORIGIN,
    ],
}

#: Asking a plug-in's service.
PLUGIN_DATA: Codes = {
    400: [PluginDataMessages.INVALID_PARAMS],
    404: [
        PluginChannelMessages.INSTALL_NOT_FOUND,
        PluginDataMessages.ENDPOINT_NOT_FOUND,
        PluginDataMessages.SERVICE_NOT_REGISTERED,
    ],
    409: [
        PluginChannelMessages.GUILD_READ_ONLY,
        PluginChannelMessages.INSTALL_DISABLED,
        PluginDataMessages.CONNECTION_REQUIRED,
        PluginDataMessages.NEEDS_CONFIGURATION,
        PluginDataMessages.PLUGIN_DISABLED,
        PluginDataMessages.SERVICE_DISABLED,
    ],
    502: [
        PluginDataMessages.RESPONSE_TOO_LARGE,
        PluginDataMessages.SERVICE_UNAVAILABLE,
    ],
    503: [PluginDataMessages.BUSY, PluginServiceMessages.SIGNING_NOT_CONFIGURED],
}

# --- Accounts and communities ---------------------------------------------------

CAPTCHA: Codes = {
    400: [AuthMessages.CAPTCHA_INVALID, AuthMessages.CAPTCHA_REQUIRED],
}

#: Starting a session.
SIGNS_IN: Codes = {
    403: [
        AuthMessages.ACCOUNT_LIMIT_REACHED,
        SettingsMessages.LOGIN_METHOD_NOT_PERMITTED,
    ],
    503: [AuthMessages.SESSION_STORE_UNAVAILABLE],
}

USERNAME: Codes = {
    422: [
        UsernameMessages.INVALID_CHARACTERS,
        UsernameMessages.MUST_START_WITH_LETTER,
        UsernameMessages.RESERVED,
        UsernameMessages.TOO_LONG,
        UsernameMessages.TOO_SHORT,
        UsernameMessages.UNAVAILABLE,
    ],
}

PASSWORD: Codes = {
    422: [PasswordMessages.BREACHED, PasswordMessages.TOO_SHORT],
}

BIRTHDATE: Codes = {
    403: [UserMessages.AGE_BELOW_ACCOUNT_MINIMUM],
    422: [UserMessages.AGE_INVALID_BIRTHDATE],
}

#: Becoming a member of a community.
JOINS: Codes = {
    403: [
        GuildMessages.AGE_BELOW_MINIMUM,
        GuildMessages.BANNED_FROM_COMMUNITY,
        GuildMessages.COMMUNITY_USER_LIMIT_REACHED,
        GuildMessages.POOL_USER_LIMIT_REACHED,
    ],
}

#: Using an invite.
INVITED: Codes = {
    400: [
        GuildMessages.INVITE_DURING_ACCESS_GRANT,
        GuildMessages.INVITE_EMAIL_MISMATCH,
        GuildMessages.INVITE_EXPIRED_OR_USED,
        GuildMessages.INVITE_NOT_FOUND,
    ],
    403: [
        *JOINS[403],
        GuildMessages.AGE_CONFIRMATION_REQUIRED,
        GuildMessages.COMMUNITY_GUESTS_DISABLED,
        GuildMessages.COMMUNITY_GUEST_LIMIT_REACHED,
    ],
    409: [GuildMessages.GUEST_TIME_ENDED],
}

#: Making an account.
SIGNS_UP: tuple[Codes, ...] = (
    BIRTHDATE,
    CAPTCHA,
    INVITED,
    NAMED,
    SIGNS_IN,
    USERNAME,
    {
        400: [
            AuthMessages.EMAIL_ALREADY_REGISTERED,
            AuthMessages.UNABLE_TO_CREATE_USER,
            CommonMessages.UNKNOWN_TIMEZONE,
        ],
        403: [AuthMessages.REGISTRATION_REQUIRES_INVITE],
        422: [AuthMessages.REGISTRATION_INVITE_OR_COMMUNITY],
    },
)

#: What a sign-in provider's claim puts a person in.
CLAIMS: Codes = {
    400: [
        SettingsMessages.INITIATIVE_FIELDS_REQUIRED,
        SettingsMessages.INITIATIVE_WRONG_GUILD,
        SettingsMessages.INVALID_GUILD_ROLE,
    ],
    409: [AuthProviderMessages.RULE_EXISTS],
}
