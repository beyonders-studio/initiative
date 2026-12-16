"""What the API's document says of every operation, read from its route.

FastAPI writes the document from the routes' signatures. This adds what those
leave out and a route would otherwise have to repeat: a title in plain words,
the refusals it can answer with, and whether an API key opens it.
"""

from collections.abc import Iterable, Iterator
from typing import Any

from fastapi.routing import APIRoute, iter_route_contexts

from app.api.deps import require_first_party_session, route_dependencies
from app.core.errors import PROBLEM_JSON, Problem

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

#: What the refusals many operations share mean, by status.
_REFUSALS = {
    "401": "No credential, or one that isn't valid.",
    "403": "The credential doesn't allow this.",
    "404": "No such thing, or not one the caller can see.",
    "422": "The request doesn't fit. `errors` lists each field.",
    "429": "Too many requests. `Retry-After` says how many seconds to wait.",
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


def _title(name: str) -> str:
    words = " ".join(_SPELLED.get(word, word) for word in name.split("_"))
    return words[0].upper() + words[1:]


def describe_operations(openapi_schema: dict[str, Any], routes: Iterable[Any]) -> None:
    """Set each operation's title, its common refusals and the credentials it
    takes."""
    schemas = openapi_schema["components"]["schemas"]
    for name in ("HTTPValidationError", "ValidationError"):
        schemas.pop(name, None)
    body = Problem.model_json_schema(ref_template="#/components/schemas/{model}")
    schemas |= {**body.pop("$defs"), Problem.__name__: body}
    content = {PROBLEM_JSON: {"schema": {"$ref": "#/components/schemas/Problem"}}}

    for route, path, _, operation in operations(openapi_schema, routes):
        operation["summary"] = _title(route.original_route.name)
        responses = operation["responses"]
        refused = {"429"}
        # What FastAPI wrote for a request that doesn't fit, in its own shape.
        if responses.pop("422", None):
            refused.add("422")
        if security := operation.get("security"):
            refused |= {"401", "403"}
            if require_first_party_session not in route_dependencies(route):
                security.append({"ApiKeyAuth": []})
        if "{" in path.replace("{community_id}", ""):
            refused.add("404")
        for status in sorted(refused):
            refusal = {"description": _REFUSALS[status], "content": content}
            responses.setdefault(status, refusal)
