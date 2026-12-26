"""What the API's document says of every operation, read from its route.

FastAPI writes the document from the routes' signatures. This adds what those
leave out and a route would otherwise have to repeat: a title in plain words,
the refusals it can answer with, and whether an API key opens it.
"""

import json
import re
from collections.abc import Iterable, Iterator
from typing import Any

from fastapi.dependencies.utils import get_flat_params
from fastapi.routing import APIRoute, iter_route_contexts

from app.api.deps import (
    get_actor_user,
    get_current_active_user,
    get_current_user,
    get_guild_membership,
    require_first_party_session,
    route_dependencies,
    route_plugin_scope,
)
from app.api.refusals import Codes, declared, refuses
from app.core.body_limit import body_code
from app.core.csrf import CSRF_ERROR_CODE, SAFE_METHODS
from app.core.errors import Problem, english, problem
from app.core.messages import (
    AuthMessages,
    CommonMessages,
    GuildMessages,
    PluginMessages,
    UserMessages,
)

#: Words an operation's name spells in lower case.
_SPELLED = {
    "ai": "AI",
    "api": "API",
    "atlassian": "Atlassian",
    "confluence": "Confluence",
    "csv": "CSV",
    "dm": "DM",
    "fcm": "FCM",
    "ical": "iCal",
    "jwks": "JWKS",
    "oidc": "OIDC",
    "plugin": "plug-in",
    "plugins": "plug-ins",
    "rsvp": "RSVP",
}

#: What an example fills the names in its wording in with.
_EXAMPLE_PARAMS = {
    "field": "Amount",
    "fields": "due_date",
    "kind": "project",
    "max": 25,
    "names": "Ada Lovelace",
}

#: What a field is wherever one of its name appears, for a schema that says
#: nothing of its own under it.
_FIELDS = {
    "archived_at": "When it was archived; `null` while it is live.",
    "can": "What the caller may do to it.",
    "color": "Its color: a hex color, or the name of a preset such as `red`.",
    "comment_count": "How many comments it has.",
    "community_id": "The community it is in.",
    "community_name": "What its community is called.",
    "created_at": "When it was made.",
    "description": "Its description.",
    "file_content_type": "The file's media type.",
    "file_size": "The file's size, in bytes.",
    "id": "Its id.",
    "initiative_id": "The initiative it is in.",
    "initiative_name": "What its initiative is called.",
    "is_template": "Whether it is a template.",
    "items": "What was asked for, in order.",
    "name": "Its name.",
    "original_filename": "The name the file was uploaded with.",
    "position": "Where it goes: lower comes first.",
    "project_id": "The project it is in.",
    "properties": "Its custom property values.",
    "tag_ids": "Its tags. On a change, they replace the ones it has.",
    "tags": "Its tags.",
    "title": "Its title.",
    "updated_at": "When it last changed.",
}

#: The same for a query parameter.
_QUERIES = {
    "community_ids": "Only the ones in these communities.",
    "cursor": "Where to go on from: the last answer's `next_cursor`.",
    "initiative_id": "Only the ones in this initiative.",
    "limit": "The most to answer.",
    "page": "The page to read, from 1.",
    "page_size": "The most a page holds.",
    "search": "Only the ones whose name holds this.",
    "tz": "The time zone days are counted in, such as `Europe/Berlin`. UTC without one.",
}

#: The same for a part of a path. One ending in ``_id`` says which id it is.
_PATH_PARTS = {
    "entity_type": "The kind of thing.",
    "kind": "The kind of thing.",
    "target": "The kind of thing.",
    "tool": "The kind of tool.",
}


def operations(
    openapi_schema: dict[str, Any], routes: Iterable[Any]
) -> Iterator[tuple[Any, str, str, dict[str, Any]]]:
    """Each operation in the document: its route, path, method and entry. A
    route in an included router is read as FastAPI runs it, with the router's
    prefix and dependencies."""
    for route in iter_route_contexts(list(routes)):
        path = route.path_format
        if (
            not isinstance(route.original_route, APIRoute)
            or path is None
            or not route.include_in_schema
        ):
            continue
        for method in sorted(route.methods or ()):
            operation = openapi_schema["paths"][path][method.lower()]
            yield route, path, method.lower(), operation


def _words(name: str) -> str:
    return " ".join(_SPELLED.get(word, word) for word in name.split("_"))


def _title(name: str) -> str:
    words = _words(name)
    return words[0].upper() + words[1:]


def _parameter(parameter: dict[str, Any]) -> str | None:
    """What a parameter that says nothing of its own is, where its name tells."""
    name = parameter["name"]
    if parameter["in"] == "query":
        return _QUERIES.get(name)
    if name.endswith("_id"):
        return f"The {_words(name.removesuffix('_id'))}'s id."
    return _PATH_PARTS.get(name)


#: Who may ask at all.
_SIGNED_IN: Codes = {
    401: [
        AuthMessages.COULD_NOT_VALIDATE_CREDENTIALS,
        AuthMessages.INVALID_TOKEN,
        AuthMessages.NOT_AUTHENTICATED,
    ],
    403: [UserMessages.API_KEY_READ_ONLY, UserMessages.API_KEY_RESOURCE_ONLY],
    404: [AuthMessages.USER_NOT_FOUND],
}
_ACTIVE: Codes = {
    400: [AuthMessages.INACTIVE_USER],
    401: [GuildMessages.PLATFORM_AUTH_FACTOR_REQUIRED],
    403: [AuthMessages.ACCOUNT_SUSPENDED],
}
_IN_COMMUNITY: Codes = {
    401: [
        GuildMessages.COMMUNITY_AUTH_FACTOR_REQUIRED,
        GuildMessages.COMMUNITY_AUTH_PASSKEY_REQUIRED,
        GuildMessages.COMMUNITY_AUTH_STEP_UP_REQUIRED,
    ],
    403: [
        GuildMessages.COMMUNITY_ACCESS_DENIED,
        GuildMessages.AGE_BELOW_MINIMUM,
        GuildMessages.AGE_CONFIRMATION_REQUIRED,
        GuildMessages.COMMUNITY_AI_REFUSED,
        GuildMessages.COMMUNITY_API_KEYS_REFUSED,
    ],
}

#: What a dependency refuses with, for every route that takes it.
_DEPENDENCIES: dict[Any, tuple[Codes, ...]] = {
    get_current_user: (_SIGNED_IN,),
    get_current_active_user: (_ACTIVE,),
    get_actor_user: (_SIGNED_IN, _ACTIVE),
    get_guild_membership: (_IN_COMMUNITY,),
}


def refusals_of(route: Any, method: str) -> dict[int | str, dict[str, Any]]:
    """What a route can refuse with: what it declares, and what its
    dependencies, the middleware and the database's handler (``app.main``)
    answer for it."""
    groups = [declared(route.original_route.responses)]
    for dependency in route_dependencies(route):
        groups += _DEPENDENCIES.get(dependency, ())
    if route_plugin_scope(route) is not None:
        groups += [_IN_COMMUNITY, {403: [PluginMessages.SCOPE_REQUIRED]}]
    groups.append({429: [AuthMessages.RATE_LIMITED]})
    if get_flat_params(route.dependant) or route.body_field:
        groups.append({422: [CommonMessages.REQUEST_INVALID]})
    if method not in SAFE_METHODS:
        groups.append(
            {403: [CSRF_ERROR_CODE], 413: [body_code(route.original_route.endpoint)]}
        )
        if "{community_id}" in route.path_format:
            groups.append(
                {
                    403: [GuildMessages.COMMUNITY_ACCESS_DENIED],
                    409: [
                        CommonMessages.CONTENT_IS_FROZEN,
                        CommonMessages.PARENT_IS_FROZEN,
                    ],
                }
            )
    return refuses(*groups)


def _never_null(schema: dict[str, Any]) -> None:
    """A problem leaves out what it has nothing for, so no member is null."""
    for name, member in schema["properties"].items():
        if options := member.pop("anyOf", None):
            del member["default"]
            schema["properties"][name] = {**options[0], **member}


def _describe(node: dict[str, Any], description: str | None) -> None:
    if description is not None:
        node.setdefault("description", description)


def _example(status: int, code: str) -> dict[str, Any]:
    words = english("errors").get(code, "")
    names = {
        # Three spellings of the one param (``app.core.errors.wording``).
        "kind" if name in ("thisKind", "kinds") else name
        for name in re.findall(r"{{(\w+)}}", words)
    }
    params = {name: _EXAMPLE_PARAMS[name] for name in sorted(names)}
    return {"value": json.loads(problem(status, code, params=params).body)}


def describe_operations(openapi_schema: dict[str, Any], routes: Iterable[Any]) -> None:
    """Set each operation's title, its common refusals and the credentials it
    takes, and describe the parameters and fields whose name says enough."""
    schemas = openapi_schema["components"]["schemas"]
    for name in ("HTTPValidationError", "ValidationError"):
        schemas.pop(name, None)
    body = Problem.model_json_schema(ref_template="#/components/schemas/{model}")
    problems = {**body.pop("$defs"), Problem.__name__: body}
    for schema in problems.values():
        _never_null(schema)
    schemas |= problems
    examples = openapi_schema["components"].setdefault("examples", {})

    for schema in schemas.values():
        for name, field in schema.get("properties", {}).items():
            _describe(field, _FIELDS.get(name))

    for route, path, method, operation in operations(openapi_schema, routes):
        for parameter in operation.get("parameters", ()):
            _describe(parameter, _parameter(parameter))
        operation["summary"] = _title(route.original_route.name)
        responses = operation["responses"]
        security = operation.get("security")
        if security and require_first_party_session not in route_dependencies(route):
            security.append({"ApiKeyAuth": []})
        # What FastAPI wrote for a request that doesn't fit is in its own shape.
        if "HTTPValidationError" in json.dumps(responses.get("422", {})):
            del responses["422"]
        own = declared(route.original_route.responses)
        for status, refusal in refusals_of(route, method.upper()).items():
            if str(status) in responses and status not in own:
                continue  # Answered in another shape, as the OAuth endpoints do.
            responses[str(status)] = refusal
            for code in declared({status: refusal})[status]:
                examples.setdefault(f"{status}-{code}", _example(status, code))
