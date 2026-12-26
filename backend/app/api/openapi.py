"""What the API's document says of every operation, read from its route.

FastAPI writes the document from the routes' signatures. This adds what those
leave out and a route would otherwise have to repeat: a title in plain words,
the refusals it can answer with, and whether an API key opens it.
"""

import json
import re
from collections.abc import Iterable, Iterator
from functools import cache
from pathlib import Path
from typing import Any

from fastapi.routing import APIRoute, iter_route_contexts

from app.api.deps import require_first_party_session, route_dependencies
from app.core.body_limit import body_code
from app.core.csrf import CSRF_ERROR_CODE, SAFE_METHODS
from app.core.errors import PROBLEM_JSON, Problem, english, problem
from app.core.messages import AuthMessages, CommonMessages, GuildMessages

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

#: What a refusal means, by status.
_REFUSALS = {
    "400": "The request can't be carried out as it is.",
    "401": "No credential, or one that isn't valid.",
    "402": "The community's plan doesn't cover this.",
    "403": "The caller may not do this.",
    "404": "No such thing, or not one the caller can see.",
    "409": "Something about it as it is now stands in the way.",
    "410": "It is gone.",
    "413": "The request is too large.",
    "422": "The request doesn't fit. `errors` lists each field.",
    "429": "Too many requests. `Retry-After` says how many seconds to wait.",
    "500": "Something failed here.",
    "502": "Another service gave an answer that can't be used.",
    "503": "Not available now.",
    "504": "Another service took too long.",
    "507": "No storage left for it.",
}

#: Each route's codes, read from the code (``scripts/build_refusals.py``).
_READ = Path(__file__).with_name("refusals.json")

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


@cache
def listed_refusals() -> dict[str, dict[str, list[str]]]:
    read = json.loads(_READ.read_text(encoding="utf-8"))
    refusals: dict[str, dict[str, list[str]]] = {}
    for where, route in read["routes"].items():
        codes: dict[str, set[str]] = {}
        for part in (
            route["codes"],
            *(read["dependencies"][name] for name in route["uses"]),
        ):
            for status, names in part.items():
                codes.setdefault(status, set()).update(names)
        refusals[where] = {status: sorted(names) for status, names in codes.items()}
    return refusals


def refusals_of(
    method: str, path: str, endpoint: object, *, checked: bool
) -> dict[str, list[str]]:
    """The codes a route can refuse with, by status: what its own code raises,
    and what middleware and the database's handler (``app.main``) answer for
    it. ``checked`` is a route whose request is held to a shape."""
    codes = {
        status: set(names)
        for status, names in listed_refusals().get(f"{method} {path}", {}).items()
    }

    def add(status: str, *names: str) -> None:
        codes.setdefault(status, set()).update(names)

    add("429", AuthMessages.RATE_LIMITED)
    if checked:
        add("422", CommonMessages.REQUEST_INVALID)
    if method not in SAFE_METHODS:
        add("403", CSRF_ERROR_CODE)
        add("413", body_code(endpoint))
        if "{community_id}" in path:
            add("403", GuildMessages.COMMUNITY_ACCESS_DENIED)
            add(
                "409",
                CommonMessages.CONTENT_IS_FROZEN,
                CommonMessages.PARENT_IS_FROZEN,
            )
    return {status: sorted(codes[status]) for status in sorted(codes)}


def _never_null(schema: dict[str, Any]) -> None:
    """A problem leaves out what it has nothing for, so no member is null."""
    for name, member in schema["properties"].items():
        if options := member.pop("anyOf", None):
            del member["default"]
            schema["properties"][name] = {**options[0], **member}


def _describe(node: dict[str, Any], description: str | None) -> None:
    if description is not None:
        node.setdefault("description", description)


def _example(status: str, code: str) -> dict[str, Any]:
    words = english("errors").get(code, "")
    names = {
        # Three spellings of the one param (``app.core.errors.wording``).
        "kind" if name in ("thisKind", "kinds") else name
        for name in re.findall(r"{{(\w+)}}", words)
    }
    params = {name: _EXAMPLE_PARAMS[name] for name in sorted(names)}
    return {"value": json.loads(problem(int(status), code, params=params).body)}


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
        # What FastAPI wrote for a request that doesn't fit, in its own shape.
        checked = responses.pop("422", None) is not None
        refusals = refusals_of(
            method.upper(), path, route.original_route.endpoint, checked=checked
        )
        for status, codes in refusals.items():
            for code in codes:
                examples.setdefault(f"{status}-{code}", _example(status, code))
            content = {
                "schema": {"$ref": "#/components/schemas/Problem"},
                "examples": {
                    code: {"$ref": f"#/components/examples/{status}-{code}"}
                    for code in codes
                },
            }
            refusal = {
                "description": _REFUSALS[status],
                "content": {PROBLEM_JSON: content},
            }
            responses.setdefault(status, refusal)
