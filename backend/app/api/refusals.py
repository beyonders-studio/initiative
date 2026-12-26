"""The refusals a route declares: ``responses=refuses(...)``.

A group is a status and the codes answered with it, and holds what several
routes share: what a service they call refuses with, or a kind of access they
ask for. A route names its groups and what is its own::

    @router.post("", responses=refuses(WRITE, TAGS, {409: [TaskMessages.STATUS_AT_LIMIT]}))

What a route's dependencies, the middleware and the request's shape refuse with
is added to every route by ``app/api/openapi.py``. A test fails when a route
that declares its refusals answers a code it doesn't.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from app.core.errors import PROBLEM_JSON
from app.core.messages import (
    AIMessages,
    AttachmentMessages,
    CalendarEventMessages,
    ChecklistMessages,
    CommentMessages,
    CommonMessages,
    KindMessages,
    PluginMessages,
    PropertyMessages,
    QueryMessages,
    RelationshipMessages,
    TagMessages,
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
