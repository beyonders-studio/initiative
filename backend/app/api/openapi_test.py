"""What every route's entry in the API's document keeps to (``backend/CLAUDE.md``,
"API conventions"), read from the document itself."""

import re
from collections import defaultdict
from collections.abc import Iterator
from typing import Any

import pytest

from app.core.errors import PROBLEM_JSON
from app.core.messages import MarketplaceRegistryMessages
from app.main import app, plugin_openapi

pytestmark = pytest.mark.always

#: The OAuth endpoints answer an error in RFC 6749's shape.
_OAUTH = "#/components/schemas/PluginOAuthErrorResponse"

#: The one way a list is ordered, and the one way it takes conditions.
_SORT, _CONDITIONS = "sort", "conditions"


def _operations(document: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    for path, entry in document["paths"].items():
        for method, operation in entry.items():
            yield f"{method.upper()} {path}", operation


def _faults(where: str, operation: dict[str, Any]) -> Iterator[str]:
    if where.endswith("/"):
        yield "its path ends in a slash"
    for status, response in operation["responses"].items():
        content = response.get("content", {})
        if int(status) >= 400:
            for media, body in content.items():
                if media != PROBLEM_JSON and body["schema"].get("$ref") != _OAUTH:
                    yield f"its {status} is not a problem document"
        elif content.get("application/json", {}).get("schema", {}).get("type") == (
            "array"
        ):
            yield "it answers a bare array"
    for parameter in operation.get("parameters", ()):
        name = parameter["name"]
        if re.search("sort|order", name) and name != _SORT:
            yield f"{name} orders a list beside {_SORT}"
        if "content" in parameter and name != _CONDITIONS:
            yield f"{name} takes JSON, which only {_CONDITIONS} does"


def test_every_route_keeps_the_api_conventions():
    faults = [
        f"{where}: {fault}"
        for where, operation in _operations(app.openapi())
        for fault in _faults(where, operation)
    ]
    assert faults == []


def test_a_code_answers_with_one_status():
    """The status is the code's, not the route's: a client keys on the code."""
    statuses = defaultdict(set)
    for example in app.openapi()["components"]["examples"]:
        status, code = example.split("-", 1)
        statuses[code].add(status)
    # What is wrong with the metadata is the caller's in a bundle they upload,
    # and the registry's in what is fetched from it.
    assert statuses.pop(MarketplaceRegistryMessages.METADATA_REJECTED) == {"422", "502"}
    assert {code: found for code, found in statuses.items() if len(found) > 1} == {}


def test_everything_in_the_plugin_document_is_described():
    """Each operation, parameter and field. A field says what it is in the
    docstring under it, or by its name (``app.api.openapi``)."""

    def described(part: dict[str, Any]) -> bool:
        text = part.get("description", "")
        return bool(text) and text == text.strip()

    document = plugin_openapi()
    bare = [
        f"{where} {parameter.get('name', '')}".rstrip()
        for where, operation in _operations(document)
        for parameter in (operation, *operation.get("parameters", ()))
        if not described(parameter)
    ] + [
        f"{name}.{field}"
        for name, schema in document["components"]["schemas"].items()
        for field, shape in schema.get("properties", {}).items()
        if not described(shape)
    ]
    assert bare == []
