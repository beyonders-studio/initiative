"""What a service raises to refuse, and the body every refusal is answered with.

The body is RFC 9457's problem details, sent as ``application/problem+json``.
``code`` is the ``messages.py`` code, which programs read; ``detail`` is its
English wording, for people; ``type`` is the code's entry on the developer
site's Errors page. Any other member (``params``, ``errors``, ``challenge``) is
what that one refusal adds.
"""

import json
from collections.abc import Iterable, Mapping
from functools import cache
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict
from starlette.responses import JSONResponse

from app.core.messages import CommonMessages

PROBLEM_JSON = "application/problem+json"

#: The developer site's Errors page, which holds every code under its own
#: anchor (``scripts/export_openapi.py --errors``).
ERRORS_PAGE = (
    "https://beyonders-studio.github.io/initiative/developers/reference/errors/"
)

_BACKEND = Path(__file__).resolve().parents[2]
#: The app's English wording: built into the image beside the backend, and in
#: the frontend of a checkout.
_LOCALES = (
    _BACKEND / "static" / "locales" / "en",
    _BACKEND.parent / "frontend" / "public" / "locales" / "en",
)


class CodedError(Exception):
    """A refusal carrying a ``messages.py`` code and its HTTP status.

    Services raise it rather than ``HTTPException`` so they stay callable from a
    job or a worker; ``app.main`` answers any that reaches the API with
    :func:`problem`. A subclass sets its own default status as a class
    attribute.

    ``params`` are the values the code's wording is filled in with — which
    kind of thing was not found, say — so one code serves every kind rather
    than each kind spelling its own.

    ``detail`` says what went wrong, for the log line ``app.main`` writes when
    the refusal is a 5xx; it is never sent.
    """

    status_code: int = 400

    def __init__(
        self,
        code: str,
        status_code: int | None = None,
        *,
        params: Mapping[str, object] | None = None,
        detail: str = "",
    ) -> None:
        super().__init__(code)
        self.code = code
        self.params = dict(params) if params else None
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code

    def __str__(self) -> str:
        return self.detail or self.code


class PluginChannelError(CodedError):
    """A refusal on the plug-in channel, as a message code plus its HTTP answer."""


@cache
def english(namespace: str) -> dict[str, Any]:
    """One of the app's English locale files; empty where the app is not built."""
    for folder in _LOCALES:
        path = folder / f"{namespace}.json"
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    return {}


def wording(code: str, params: Mapping[str, object] | None = None) -> str | None:
    """The sentence the app shows for ``code``, in English, filled in with
    ``params`` as its ``getErrorMessage`` fills it; ``None`` for a code only
    programs are sent."""
    text = english("errors").get(code)
    if not isinstance(text, str):
        return None
    words = {name: str(value) for name, value in (params or {}).items()}
    if kind := words.get("kind"):
        names = english("common").get("kinds", {}).get(kind, {})
        words |= {
            "kind": names.get("name", kind),
            "thisKind": names.get("this", kind),
            "kinds": names.get("plural", kind),
        }
    if fields := words.get("fields"):
        known = english("errors").get("requiredFields", {})
        words["fields"] = ", ".join(known.get(f, f) for f in fields.split("\n"))
    for name, value in words.items():
        text = text.replace(f"{{{{{name}}}}}", value)
    return text


def is_code(detail: object) -> bool:
    """Whether an exception's ``detail`` is a message code rather than words."""
    return isinstance(detail, str) and detail.isidentifier() and detail.isupper()


class InvalidField(BaseModel):
    """One field a request got wrong."""

    model_config = ConfigDict(use_attribute_docstrings=True)

    detail: str
    """What is wrong with it, in English."""
    pointer: str | None = None
    """Where it is in the body, as a JSON pointer: `#/title`."""
    parameter: str | None = None
    """The query parameter, path parameter, header or cookie, for one outside the body."""
    code: str | None = None
    """A code for what is wrong with it, where there is one."""


class Problem(BaseModel):
    """A refusal, as RFC 9457's problem details. A refusal may add members of
    its own."""

    model_config = ConfigDict(extra="allow", use_attribute_docstrings=True)

    type: str | None = None
    """A link to the code's entry on the developer site."""
    title: str
    """The status in words."""
    status: int
    """The HTTP status."""
    detail: str | None = None
    """What happened, in English. The wording may change."""
    code: str | None = None
    """What happened, for a program to read. It doesn't change."""
    params: dict[str, str | int] | None = None
    """The values `detail` was filled in with."""
    errors: list[InvalidField] | None = None
    """Each field at fault, when the request doesn't fit."""


def problem(
    status_code: int,
    code: str | None = None,
    *,
    detail: str | None = None,
    params: Mapping[str, object] | None = None,
    headers: Mapping[str, str] | None = None,
    **members: Any,
) -> JSONResponse:
    """The answer to a refused request. ``detail`` stands in for the code's own
    wording where there is something more exact to say; a member that is
    ``None`` is left out."""
    body = Problem(
        type=f"{ERRORS_PAGE}#{code}" if code else None,
        title=HTTPStatus(status_code).phrase,
        status=status_code,
        detail=detail or (code and wording(code, params)),
        code=code,
        params=dict(params) if params else None,
        **members,
    )
    return JSONResponse(
        body.model_dump(mode="json", exclude_none=True),
        status_code=status_code,
        headers=dict(headers) if headers else None,
        media_type=PROBLEM_JSON,
    )


def _invalid(error: Mapping[str, Any]) -> InvalidField:
    """One field a request got wrong: what is wrong with it, and where it is.
    Never the value sent, which may be a password."""
    raised = error.get("ctx", {}).get("error")
    said = str(raised) if isinstance(raised, ValueError) else error["msg"]
    code = said if is_code(said) else None
    # A body that is not JSON at all is at fault nowhere in particular.
    where, *path = error["loc"] or ("body",)
    if where in ("query", "path", "header", "cookie"):
        place = {"parameter": str(path[0]) if path else where}
    else:
        keys = path if where == "body" else error["loc"]
        steps = (str(key).replace("~", "~0").replace("/", "~1") for key in keys)
        place = {"pointer": "#" + "".join(f"/{quote(step)}" for step in steps)}
    return InvalidField(detail=(code and wording(code)) or said, code=code, **place)


def validation_problem(errors: Iterable[Mapping[str, Any]]) -> JSONResponse:
    """The 422 for a request that does not fit its route, with each field at
    fault. The answer's own code is the first a validator raised."""
    invalid = [_invalid(error) for error in errors]
    code = next((each.code for each in invalid if each.code), None)
    return problem(422, code or CommonMessages.REQUEST_INVALID, errors=invalid)
