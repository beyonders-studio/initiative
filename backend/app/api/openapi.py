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


def _describe(node: dict[str, Any], description: str | None) -> None:
    if description is not None:
        node.setdefault("description", description)


def describe_operations(openapi_schema: dict[str, Any], routes: Iterable[Any]) -> None:
    """Set each operation's title, its common refusals and the credentials it
    takes, and describe the parameters and fields whose name says enough."""
    schemas = openapi_schema["components"]["schemas"]
    for name in ("HTTPValidationError", "ValidationError"):
        schemas.pop(name, None)
    body = Problem.model_json_schema(ref_template="#/components/schemas/{model}")
    schemas |= {**body.pop("$defs"), Problem.__name__: body}
    content = {PROBLEM_JSON: {"schema": {"$ref": "#/components/schemas/Problem"}}}

    for schema in schemas.values():
        for name, field in schema.get("properties", {}).items():
            _describe(field, _FIELDS.get(name))

    for route, path, _, operation in operations(openapi_schema, routes):
        for parameter in operation.get("parameters", ()):
            _describe(parameter, _parameter(parameter))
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
