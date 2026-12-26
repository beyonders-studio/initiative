"""Write which refusals each route can answer, read from the code.

It starts from the app's own routes, with their handlers and dependencies, and
runs every function they reach without its data: what isn't known is unknown, a
branch whose test is known is taken or left, and an exception goes up until
something catches it. What is left at the route is what it refuses with.

``app/api/openapi.py`` puts the lists in the API's document, and the test client
fails a test whose route answers a code that isn't in its list. Run by
``scripts/ci/check codegen``.
"""

import annotationlib
import ast
import builtins
import functools
import gc
import inspect
import itertools
import json
import os
import re
import sys
import types
import typing
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.setrecursionlimit(20_000)

os.environ.setdefault(
    "SECRET_KEY", "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0"
)
# Importing the app builds the MCP server where it is on, which takes seconds.
os.environ["ENABLE_MCP"] = "false"
# Building the app and its spec keeps nearly all it makes: collecting only slows it.
gc.disable()

from fastapi import HTTPException
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import BaseModel
from pydantic_core import PydanticCustomError
from sqlalchemy.engine import Result
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request

from app.core.config import settings
from app.core.errors import CodedError, is_code, problem
from app.main import app
from app.schemas.base import sigil_free_fields

BACKEND = Path(__file__).resolve().parents[1]
OUTPUT = BACKEND / "app" / "api" / "refusals.json"

#: The most values one expression is followed through before it is unknown.
MOST = 150


class Known:
    """A value the code has at import: a constant, a function, a class."""

    __slots__ = ("key", "value")

    def __init__(self, value: Any) -> None:
        self.value = value
        plain = value is None or isinstance(value, str | int | float | bytes | Enum)
        self.key = (type(value), value if plain else id(value))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Known) and self.key == other.key

    def __hash__(self) -> int:
        return hash(self.key)


@dataclass(frozen=True)
class Instance:
    """Some instance of a class, with the attributes that are known."""

    cls: type
    attributes: tuple[tuple[str, Value], ...] = ()


@dataclass(frozen=True)
class Method:
    """A function taken from an object, or ``guessed`` from its name alone."""

    owner: Instance | Known
    function: Any
    guessed: bool = False


class Answered(BaseException):
    """A refusal returned as its answer (``problem``) rather than raised."""


@dataclass(frozen=True, eq=False)
class Closure:
    """A function or lambda defined inside another, with what it sees."""

    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda
    scope: Scope


def instance(cls: type, attributes: dict[str, Value]) -> Instance:
    return Instance(cls, tuple(sorted(attributes.items(), key=lambda pair: pair[0])))


@functools.cache
def constants(cls: type) -> dict[str, Value]:
    """What a dataclass's fields are when they aren't given."""
    return {
        each.name: known(each.default)
        for each in fields(cls)
        if each.default is None or isinstance(each.default, str | bool | Enum)
    }


#: What an expression can be: a set of possibilities, or ``None`` for anything.
Value = frozenset | None
NOTHING: frozenset = frozenset()


def known(value: Any) -> frozenset:
    return frozenset({Known(value)})


def union(*values: Value) -> Value:
    if any(value is None for value in values):
        return None
    joined = frozenset().union(*(value for value in values if value is not None))
    return joined if len(joined) <= MOST else None


def truth(value: Value) -> bool | None:
    """Whether a value is true, where every possibility agrees."""
    if not value:
        return None
    answers = set()
    for item in value:
        if isinstance(item, Known):
            try:
                answers.add(bool(item.value))
            except Exception:
                return None
        elif isinstance(item, Method | Closure):
            answers.add(True)
        else:
            return None
    return answers.pop() if len(answers) == 1 else None


def joined(paths: list[dict[str, Value]]) -> dict[str, Value]:
    """What the names can be after any one of these ways through."""
    return {
        name: union(*(names.get(name, NOTHING) for names in paths))
        for name in {name for names in paths for name in names}
    }


def settled(value: Any) -> Value:
    """A value read from where it can change. What is empty or a switch at
    import can be otherwise by the time a request is served."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dict | list | set) and not value:
        return None
    return known(value)


def apart(item: Any) -> bool:
    """Whether a value is worth following on its own."""
    if isinstance(item, Known):
        return isinstance(item.value, str)
    return isinstance(item, Instance) and issubclass(item.cls, BaseException)


@dataclass
class Scope:
    """What the names in a running function are."""

    names: dict[str, Value]
    outer: Scope | None
    module: dict[str, Any]
    caught: frozenset = NOTHING
    returned: list[Value] = field(default_factory=list)
    #: The names at each ``continue`` and ``break`` of the loop being run.
    left: list[dict[str, Value]] = field(default_factory=list)

    def get(self, name: str) -> Value:
        scope: Scope | None = self
        while scope is not None:
            if name in scope.names:
                return scope.names[name]
            scope = scope.outer
        if name in self.module:
            value = self.module[name]
            return known(value) if name == "TYPE_CHECKING" else settled(value)
        return known(getattr(builtins, name)) if hasattr(builtins, name) else None


def fixed(owner: Any, name: str) -> bool:
    """Whether an attribute is the same on every deployment: not a setting, nor
    the state of a library's object."""
    if owner is settings:
        return callable(inspect.getattr_static(type(owner), name, None))
    if isinstance(owner, type | types.ModuleType) or ours(owner):
        return True
    return callable(getattr(owner, name, None))


def constant(owner: Any) -> bool:
    """Whether an object's attributes stay what they are at import."""
    if is_dataclass(owner) and not isinstance(owner, type):
        return type(owner).__dataclass_params__.frozen
    return isinstance(owner, type | Enum)


def ours(thing: Any) -> bool:
    return (getattr(thing, "__module__", None) or "").startswith("app.")


@functools.cache
def _functions(filename: str) -> dict[tuple[int, str], ast.AST]:
    nodes = {}
    for node in ast.walk(ast.parse(Path(filename).read_text(encoding="utf-8"))):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            nodes[first, node.name] = node
        elif isinstance(node, ast.Lambda):
            nodes[node.lineno, "<lambda>"] = node
    return nodes


def node_of(function: types.FunctionType) -> Any:
    code = function.__code__
    if not code.co_filename.endswith(".py"):
        return None  # Generated, as a dataclass's __init__ is.
    return _functions(code.co_filename).get((code.co_firstlineno, code.co_name))


@functools.cache
def _parameters(function: types.FunctionType) -> list[tuple[str, inspect.Parameter]]:
    signature = inspect.signature(
        function, annotation_format=annotationlib.Format.FORWARDREF
    )
    return list(signature.parameters.items())


@functools.cache
def _annotations(thing: Any) -> dict[str, Any]:
    return annotationlib.get_annotations(thing, format=annotationlib.Format.FORWARDREF)


class Reader:
    """Runs functions for what they raise and return."""

    def __init__(self) -> None:
        self.answers: dict[Any, tuple[frozenset, Value]] = {}
        #: The answers worked out on this pass.
        self.fresh: set[Any] = set()
        self.running: set[Any] = set()
        #: Where a refusal is raised whose status or code can't be told.
        self.unread: set[str] = set()

    # -- Functions ----------------------------------------------------------

    def call(
        self,
        function: Any,
        arguments: list[Value],
        keywords: dict[str, Value],
        owner: Value = None,
    ) -> tuple[frozenset, Value]:
        """What calling ``function`` can raise and return."""
        while True:
            if isinstance(function, functools.partial):
                arguments = [*map(known, function.args), *arguments]
                keywords = {
                    n: known(v) for n, v in function.keywords.items()
                } | keywords
                function = function.func
            elif hasattr(function, "__wrapped__"):
                function = function.__wrapped__
            elif isinstance(function, types.MethodType):
                owner, function = known(function.__self__), function.__func__
            else:
                break
        if not isinstance(function, types.FunctionType) or not ours(function):
            return NOTHING, None
        node = node_of(function)
        if node is None:
            return NOTHING, None
        cells = {}
        for name, cell in zip(
            function.__code__.co_freevars, function.__closure__ or (), strict=True
        ):
            try:
                cells[name] = known(cell.cell_contents)
            except ValueError:
                cells[name] = None
        names = self.bind(function, arguments, keywords, owner)
        # One run per known string or exception, so a status chosen by a code
        # stays the one for that code.
        for name, value in names.items():
            if value and 1 < len(value) <= 40 and all(map(apart, value)):
                runs = [
                    self.run(function, node, names | {name: frozenset({item})}, cells)
                    for item in value
                ]
                raised = frozenset().union(*(raised for raised, _ in runs))
                return raised, union(*(returned for _, returned in runs))
        return self.run(function, node, names, cells)

    def bind(
        self,
        function: types.FunctionType,
        arguments: list[Value],
        keywords: dict[str, Value],
        owner: Value,
    ) -> dict[str, Value]:
        names: dict[str, Value] = {}
        if owner is not None:
            arguments = [owner, *arguments]
        waiting = iter(arguments)
        for name, parameter in _parameters(function):
            if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
                names[name] = None
                continue
            given: Value = None
            passed = False
            if parameter.kind is not parameter.KEYWORD_ONLY:
                for given in waiting:
                    passed = True
                    break
            if not passed and name in keywords:
                given, passed = keywords[name], True
            if not passed and None not in keywords and "*" not in keywords:
                default = parameter.default
                if default is None or isinstance(default, str | int | Enum):
                    given = known(default)
            names[name] = (
                given
                if given is not None
                else self.annotated(parameter.annotation, function.__globals__)
            )
        return names

    def run(
        self, function: Any, node: Any, names: dict[str, Value], cells: dict[str, Value]
    ) -> tuple[frozenset, Value]:
        key = (
            function.__code__,
            tuple(sorted(cells.items())) if cells else (),
            tuple(names.items()),
        )
        if key in self.running:
            return self.answers.get(key, (NOTHING, NOTHING))
        if key in self.answers and key in self.fresh:
            return self.answers[key]
        self.running.add(key)
        self.fresh.add(key)
        scope = Scope(dict(names), None, function.__globals__)
        scope.outer = Scope(cells, None, function.__globals__)
        raised, returned = self.body(node, scope)
        if returned is None or not returned:
            returned = (
                self.annotated(
                    _annotations(function).get("return"), function.__globals__
                )
                or returned
            )
        self.running.discard(key)
        self.answers[key] = raised, returned
        return raised, returned

    def body(self, node: Any, scope: Scope) -> tuple[frozenset, Value]:
        raised: set = set()
        if not isinstance(node, ast.Lambda) and all(
            isinstance(each, ast.Expr) and isinstance(each.value, ast.Constant)
            for each in node.body
        ):
            return NOTHING, None  # An interface's: its annotation says the rest.
        if isinstance(node, ast.Lambda):
            value = self.value(node.body, scope, raised)
            return frozenset(raised), value
        ended = self.block(node.body, scope, raised)
        if not ended:
            scope.returned.append(known(None))
        return frozenset(raised), union(*scope.returned)

    def annotated(self, annotation: Any, module: dict[str, Any]) -> Value:
        """What a parameter's or a result's annotation says of it."""
        if isinstance(annotation, str):
            try:
                annotation = eval(annotation, module)
            except Exception:
                return None
        origin = typing.get_origin(annotation)
        if origin is typing.Annotated:
            return self.annotated(typing.get_args(annotation)[0], module)
        if origin in (typing.Union, types.UnionType):
            parts = [self.annotated(a, module) for a in typing.get_args(annotation)]
            return union(*parts)
        if annotation is type(None):
            return known(None)
        if origin is typing.Literal:
            return frozenset(map(Known, typing.get_args(annotation)))
        if isinstance(annotation, type) and ours(annotation):
            return frozenset({Instance(annotation)})
        return None

    # -- Statements ---------------------------------------------------------

    def block(self, body: list[ast.stmt], scope: Scope, raised: set) -> bool:
        """Run statements in order; whether none of them falls through."""
        return any(self.statement(statement, scope, raised) for statement in body)

    def branches(
        self, bodies: Iterable[list[ast.stmt]], scope: Scope, raised: set
    ) -> bool:
        """Run each body on its own from here, then go on with what each left."""
        before, after = scope.names, []
        for body in bodies:
            scope.names = dict(before)
            if not self.block(body, scope, raised):
                after.append(scope.names)
        scope.names = joined(after) or dict(before)
        return not after

    def loop(self, body: list[ast.stmt], scope: Scope, raised: set) -> None:
        """Run a loop's body once, or not at all."""
        before, outer = dict(scope.names), scope.left
        scope.left = []
        if not self.block(body, scope, raised):
            scope.left.append(scope.names)
        scope.names, scope.left = joined([before, *scope.left]), outer

    def statement(self, node: ast.stmt, scope: Scope, raised: set) -> bool:
        match node:
            case ast.Raise():
                self.raises(node, scope, raised)
                return True
            case ast.Return():
                scope.returned.append(
                    self.value(node.value, scope, raised) if node.value else known(None)
                )
                return True
            case ast.Continue() | ast.Break():
                scope.left.append(scope.names)
                return True
            case ast.If():
                answer = truth(self.value(node.test, scope, raised))
                if answer is not None:
                    return self.block(
                        node.body if answer else node.orelse, scope, raised
                    )
                before = dict(scope.names)
                then, otherwise = self.narrowed(node.test, scope)
                ends, after = [], []
                for names, body in ((then, node.body), (otherwise, node.orelse)):
                    scope.names = before | names
                    ends.append(self.block(body, scope, raised))
                    if not ends[-1]:
                        after.append(scope.names)
                scope.names = joined(after) or before
                return all(ends)
            case ast.For() | ast.AsyncFor():
                items = self.items(self.value(node.iter, scope, raised))
                self.assign(node.target, items, scope, raised)
                self.loop(node.body, scope, raised)
                self.block(node.orelse, scope, raised)
                return False
            case ast.While():
                self.value(node.test, scope, raised)
                self.loop(node.body, scope, raised)
                return False
            case ast.With() | ast.AsyncWith():
                for item in node.items:
                    entered = self.value(item.context_expr, scope, raised)
                    if item.optional_vars is not None:
                        self.assign(item.optional_vars, entered, scope, raised)
                return self.block(node.body, scope, raised) and not any(
                    "suppress" in ast.unparse(item.context_expr) for item in node.items
                )
            case ast.Try() | ast.TryStar():
                return self.attempt(node, scope, raised)
            case ast.Match():
                self.value(node.subject, scope, raised)
                self.branches([*(case.body for case in node.cases), []], scope, raised)
                return False
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                scope.names[node.name] = frozenset({Closure(node, scope)})
            case ast.Assign():
                value = self.value(node.value, scope, raised)
                for target in node.targets:
                    self.assign(target, value, scope, raised, node.value)
            case ast.AnnAssign():
                value = self.value(node.value, scope, raised) if node.value else None
                self.assign(node.target, value, scope, raised, node.value)
            case ast.AugAssign():
                self.value(node.value, scope, raised)
                self.assign(node.target, None, scope, raised)
            case ast.Import() | ast.ImportFrom():
                self.imports(node, scope)
            case ast.Expr():
                self.value(node.value, scope, raised)
            case ast.Assert():
                scope.names |= self.narrowed(node.test, scope)[0]
        return False

    def imports(self, node: ast.Import | ast.ImportFrom, scope: Scope) -> None:
        for alias in node.names:
            if isinstance(node, ast.ImportFrom):
                module = sys.modules.get(node.module or "") or __import__(
                    node.module or "", fromlist=[alias.name]
                )
                thing = getattr(module, alias.name, None) or sys.modules.get(
                    f"{node.module}.{alias.name}"
                )
            else:
                __import__(alias.name)
                name = alias.name if alias.asname else alias.name.split(".")[0]
                thing = sys.modules[name]
            scope.names[alias.asname or alias.name.split(".")[0]] = known(thing)

    def narrowed(
        self, test: ast.expr, scope: Scope
    ) -> tuple[dict[str, Value], dict[str, Value]]:
        """What a test says of the names in it, when it holds and when not."""
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            then, otherwise = self.narrowed(test.operand, scope)
            return otherwise, then
        if isinstance(test, ast.BoolOp):
            each = [self.narrowed(value, scope) for value in test.values]
            holds = isinstance(test.op, ast.And)
            merged: dict[str, Value] = {}
            for sides in each:
                merged |= sides[0 if holds else 1]
            return (merged, {}) if holds else ({}, merged)
        none = known(None)
        match test:
            case ast.NamedExpr(target=ast.Name(id=name)) | ast.Name(id=name):
                value = scope.get(name)
                if value is not None and name in scope.names:
                    return {name: value - none}, {}
            case ast.Compare(
                left=ast.Name(id=name) | ast.NamedExpr(target=ast.Name(id=name)),
                ops=[ast.Is() | ast.IsNot() as how],
                comparators=[ast.Constant(value=None)],
            ):
                value = scope.get(name)
                if name in scope.names:
                    without = None if value is None else value - none
                    is_none: dict[str, Value] = {name: none}
                    isnt: dict[str, Value] = {name: without}
                    if isinstance(how, ast.Is):
                        return is_none, isnt
                    return isnt, is_none
        return {}, {}

    def attempt(self, node: Any, scope: Scope, raised: set) -> bool:
        inside: set = set()
        before = dict(scope.names)
        ended = self.block([*node.body, *node.orelse], scope, inside)
        after = [] if ended else [scope.names]
        started = {
            name: union(before.get(name, NOTHING), scope.names.get(name, NOTHING))
            for name in before | scope.names
        }
        left = set(inside)
        for handler in node.handlers:
            types_ = self.classes(handler.type, scope)
            caught = {
                error
                for error in left
                if types_ is None or issubclass(error.cls, tuple(types_))
            }
            left -= caught
            # What the body calls isn't always seen to raise, so a handler
            # nothing reaches is read with any instance of what it names.
            each = [frozenset({error}) for error in caught] or [
                frozenset(Instance(cls) for cls in types_ or ())
            ]
            outer = scope.caught
            for error in each:
                scope.names = dict(started)
                if handler.name:
                    scope.names[handler.name] = error
                scope.caught = error if caught else NOTHING
                if not self.block(handler.body, scope, raised):
                    after.append(scope.names)
            scope.caught = outer
        raised |= left
        scope.names = joined(after) or before
        return self.block(node.finalbody, scope, raised) or not after

    def classes(self, node: ast.expr | None, scope: Scope) -> list[type] | None:
        """The exceptions a handler names; ``None`` for all of them."""
        if node is None:
            return None
        found: list[type] = []
        for part in node.elts if isinstance(node, ast.Tuple) else [node]:
            for item in self.value(part, scope, set()) or ():
                if isinstance(item, Known):
                    each = (
                        item.value if isinstance(item.value, tuple) else (item.value,)
                    )
                    found += [cls for cls in each if isinstance(cls, type)]
        return found

    def raises(self, node: ast.Raise, scope: Scope, raised: set) -> None:
        if node.exc is None:
            raised |= scope.caught
            return
        for item in self.value(node.exc, scope, raised) or ():
            if isinstance(item, Known) and isinstance(item.value, type):
                made = self.construct(item.value, [], {}, raised)
                raised.update(made or ())
            elif isinstance(item, Instance) and issubclass(item.cls, BaseException):
                raised.add(item)
                if any(not (status and code) for status, code in answered([item])):
                    where = Path(scope.module["__file__"]).relative_to(BACKEND)
                    self.unread.add(f"{where}:{node.lineno}")

    def assign(
        self,
        target: ast.expr,
        value: Value,
        scope: Scope,
        raised: set,
        source: ast.expr | None = None,
    ) -> None:
        match target:
            case ast.Name(id=name):
                scope.names[name] = value
            case ast.Tuple(elts=parts) | ast.List(elts=parts):
                if isinstance(source, ast.Tuple) and len(source.elts) == len(parts):
                    for part, each in zip(parts, source.elts, strict=True):
                        self.assign(part, self.value(each, scope, set()), scope, raised)
                    return
                for index, part in enumerate(parts):
                    self.assign(part, self.item(value, known(index)), scope, raised)
            case ast.Starred(value=inner):
                self.assign(inner, None, scope, raised)
            case ast.Attribute(value=ast.Name(id=name), attr=attribute):
                owner = scope.names.get(name)
                if owner and len(owner) == 1 and isinstance(*owner, Instance):
                    (made,) = owner
                    attributes = dict(made.attributes) | {attribute: value}
                    scope.names[name] = frozenset({instance(made.cls, attributes)})

    # -- Expressions --------------------------------------------------------

    def value(self, node: ast.expr | None, scope: Scope, raised: set) -> Value:
        """What an expression can be, adding what working it out can raise."""
        match node:
            case None:
                return None
            case ast.Constant(value=value):
                return known(value)
            case ast.Name(id=name):
                return scope.get(name)
            case ast.Await(value=inner):
                return self.value(inner, scope, raised)
            case ast.NamedExpr(target=target, value=inner):
                value = self.value(inner, scope, raised)
                self.assign(target, value, scope, raised)
                return value
            case ast.Attribute(value=inner, attr=name):
                return self.attribute(self.value(inner, scope, raised), name, raised)
            case ast.Subscript(value=inner, slice=index):
                owner = self.value(inner, scope, raised)
                return self.item(owner, self.value(index, scope, raised))
            case ast.IfExp():
                answer = truth(self.value(node.test, scope, raised))
                if answer is not None:
                    return self.value(
                        node.body if answer else node.orelse, scope, raised
                    )
                then, otherwise = self.narrowed(node.test, scope)
                before = scope.names
                scope.names = before | then
                first = self.value(node.body, scope, raised)
                scope.names = before | otherwise
                second = self.value(node.orelse, scope, raised)
                scope.names = before
                return union(first, second)
            case ast.BoolOp():
                return self.either(node, scope, raised)
            case ast.UnaryOp(op=ast.Not(), operand=inner):
                answer = truth(self.value(inner, scope, raised))
                return None if answer is None else known(not answer)
            case ast.Compare():
                return self.compare(node, scope, raised)
            case ast.Call():
                return self.calls(node, scope, raised)
            case ast.JoinedStr(values=parts):
                return self.joined(parts, scope, raised)
            case ast.Lambda():
                return frozenset({Closure(node, scope)})
            case ast.Dict():
                # Its string keys, as an exception's detail or a result has.
                attributes = {}
                for key, each in zip(node.keys, node.values, strict=True):
                    value = self.value(each, scope, raised)
                    if isinstance(key, ast.Constant) and isinstance(key.value, str):
                        attributes[key.value] = value
                return frozenset({instance(dict, attributes)})
            case ast.Tuple(elts=parts) | ast.List(elts=parts):
                if isinstance(node, ast.List) and not parts:
                    return None  # To be added to.
                each = [self.value(part, scope, raised) for part in parts]
                items = [item for value in each if value for item in value]
                if len(items) != len(each) or not all(
                    isinstance(item, Known) for item in items
                ):
                    return None
                return known(tuple(item.value for item in items))
            case ast.Yield(value=inner):
                scope.returned.append(self.value(inner, scope, raised))
                return None
            case ast.ListComp() | ast.SetComp() | ast.GeneratorExp() | ast.DictComp():
                before = dict(scope.names)
                for generator in node.generators:
                    items = self.items(self.value(generator.iter, scope, raised))
                    self.assign(generator.target, items, scope, raised)
                    for test in generator.ifs:
                        self.value(test, scope, raised)
                if isinstance(node, ast.DictComp):
                    self.value(node.key, scope, raised)
                    self.value(node.value, scope, raised)
                else:
                    self.value(node.elt, scope, raised)
                scope.names = before
                return None
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                self.value(child, scope, raised)
        return None

    def either(self, node: ast.BoolOp, scope: Scope, raised: set) -> Value:
        stops = isinstance(node.op, ast.Or)
        before, found = scope.names, []
        for index, part in enumerate(node.values):
            value = self.value(part, scope, raised)
            answer = truth(value)
            last = index == len(node.values) - 1
            if last or answer is stops:
                found.append(value)
                break
            if answer is None:
                found.append(
                    value - known(None) if stops and value is not None else value
                )
                sides = self.narrowed(part, scope)
                scope.names = scope.names | sides[1 if stops else 0]
        scope.names = {
            name: before.get(name, value) for name, value in scope.names.items()
        }
        return union(*found)

    def compare(self, node: ast.Compare, scope: Scope, raised: set) -> Value:
        left = self.value(node.left, scope, raised)
        rights = [self.value(right, scope, raised) for right in node.comparators]
        if len(rights) != 1 or not left or not rights[0]:
            return None
        answers = set()
        for one, other in itertools.product(left, rights[0]):
            nothing = Known(None)
            if isinstance(one, Known) and isinstance(other, Known):
                pair = one.value, other.value
            elif nothing in (one, other) and isinstance(
                node.ops[0], ast.Is | ast.IsNot
            ):
                pair = object(), None
            else:
                return None
            try:
                match node.ops[0]:
                    case ast.Eq():
                        answers.add(bool(pair[0] == pair[1]))
                    case ast.NotEq():
                        answers.add(bool(pair[0] != pair[1]))
                    case ast.Is():
                        answers.add(pair[0] is pair[1])
                    case ast.IsNot():
                        answers.add(pair[0] is not pair[1])
                    case ast.In():
                        answers.add(pair[0] in pair[1])
                    case ast.NotIn():
                        answers.add(pair[0] not in pair[1])
                    case _:
                        return None
            except Exception:
                return None
        return frozenset(Known(answer) for answer in answers)

    def joined(self, parts: list[ast.expr], scope: Scope, raised: set) -> Value:
        texts: list[list[str]] = []
        for part in parts:
            inner = part.value if isinstance(part, ast.FormattedValue) else part
            value = self.value(inner, scope, raised)
            if value is None or not all(
                isinstance(item, Known) and isinstance(item.value, str)
                for item in value
            ):
                return None
            texts.append([item.value for item in value])
        return frozenset(Known("".join(text)) for text in itertools.product(*texts))

    def attribute(self, owner: Value, name: str, raised: set) -> Value:
        if owner is None:
            return methods().get(name)
        found: list[Value] = []
        for item in owner:
            if isinstance(item, Known):
                if item.value is None:
                    continue
                if not fixed(item.value, name):
                    found.append(None)
                    continue
                static = inspect.getattr_static(type(item.value), name, None)
                if isinstance(static, property) and ours(static.fget):
                    errors, value = self.call(static.fget, [], {}, frozenset({item}))
                    raised |= errors
                    found.append(value)
                    continue
                try:
                    given = getattr(item.value, name)
                    stays = constant(item.value)
                    found.append(known(given) if stays else settled(given))
                except Exception:
                    found.append(None)
            elif isinstance(item, Instance):
                found.append(self.member(item, name, raised))
            else:
                found.append(None)
        return union(*found)

    def member(self, item: Instance, name: str, raised: set) -> Value:
        given = dict(item.attributes)
        if name in given:
            return given[name]
        # What it is annotated as may be any class under it.
        found: list[Value] = []
        for cls in (item.cls, *subclasses(item.cls)):
            static = inspect.getattr_static(cls, name, None)
            protocol = getattr(item.cls, "_is_protocol", False)
            if cls is not item.cls and name not in vars(cls) and not protocol:
                continue
            if isinstance(static, property):
                errors, value = self.call(static.fget, [], {}, frozenset({item}))
                raised |= errors
                found.append(value)
            elif isinstance(static, classmethod | staticmethod):
                found.append(known(getattr(cls, name)))
            elif callable(static) and not isinstance(static, type):
                found.append(frozenset({Method(item, static)}))
            elif static is not None and issubclass(cls, BaseException):
                found.append(known(static))
            else:
                for base in cls.__mro__:
                    if ours(base) and name in _annotations(base):
                        module = vars(sys.modules[base.__module__])
                        annotation = _annotations(base)[name]
                        found.append(self.annotated(annotation, module))
                        break
        return union(*found) if found else None

    def items(self, value: Value) -> Value:
        """What going through a value gives."""
        if value is None:
            return None
        found: set = set()
        for item in value:
            if not isinstance(item, Known) or not isinstance(
                item.value, list | tuple | set | frozenset | dict
            ):
                return None
            found |= {Known(each) for each in item.value}
        return union(frozenset(found))

    def item(self, owner: Value, index: Value) -> Value:
        """One item of a mapping or a sequence: the one named, or any."""
        if owner is None:
            return None
        found: set = set()
        for item in owner:
            if isinstance(item, Instance) and item.cls is dict and index:
                named = dict(item.attributes)
                keys = {key.value for key in index if isinstance(key, Known)}
                values = union(*(named.get(key) for key in keys))
                if values is None or len(keys) != len(index):
                    return None
                found |= values
                continue
            value = item.value if isinstance(item, Known) else None
            if not isinstance(value, dict | list | tuple | types.MappingProxyType):
                return None
            keys = [key.value for key in index or () if isinstance(key, Known)]
            if index is not None and len(keys) == len(index):
                for key in keys:
                    try:
                        found.add(Known(value[key]))
                    except LookupError:
                        continue
                    except TypeError:
                        return None
            else:
                every = value if isinstance(value, list | tuple) else value.values()
                found |= {Known(each) for each in every}
        return union(frozenset(found))

    def calls(self, node: ast.Call, scope: Scope, raised: set) -> Value:
        if (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Call)
            and isinstance(node.func.value.func, ast.Name)
            and node.func.value.func.id == "super"
        ):
            return self.supers(node, scope, raised)
        called = self.value(node.func, scope, raised)
        arguments, unpacked = [], False
        for argument in node.args:
            if isinstance(argument, ast.Starred):
                self.value(argument.value, scope, raised)
                unpacked = True
            elif not unpacked:
                arguments.append(self.value(argument, scope, raised))
            else:
                self.value(argument, scope, raised)
        keywords: dict[str, Value] = {
            keyword.arg or "*": self.value(keyword.value, scope, raised)
            for keyword in node.keywords
        }
        if unpacked:
            keywords["*"] = None
        # Work put off until the answer has gone refuses nothing.
        late = isinstance(node.func, ast.Attribute) and node.func.attr == "add_task"
        if called is None:
            if not late:
                self.passed([*arguments, *keywords.values()], raised)
            return None
        return union(
            *(self.one(item, arguments, keywords, raised, late) for item in called)
        )

    def supers(self, node: ast.Call, scope: Scope, raised: set) -> Value:
        """``super().__init__(…)`` and the like, for the class it is in."""
        name = node.func.attr
        here = scope.get("self") or scope.get("cls")
        within = scope.outer.get("__class__") if scope.outer else None
        if not here or not within:
            return None
        (made,), (cls,) = tuple(here)[:1], tuple(within)[:1]
        arguments = [self.value(argument, scope, raised) for argument in node.args]
        keywords = {
            keyword.arg or "*": self.value(keyword.value, scope, raised)
            for keyword in node.keywords
        }
        if not isinstance(made, Instance):
            return None
        after = cls.value.__mro__[1:]
        base = next((base for base in after if name in vars(base)), object)
        if name != "__init__":
            errors, value = self.call(vars(base).get(name), arguments, keywords, here)
            raised |= errors
            return value
        made = self.initialized(made, base, arguments, keywords, raised)
        scope.names["self"] = frozenset({made})
        return known(None)

    def construct(
        self,
        cls: type,
        arguments: list[Value],
        keywords: dict[str, Value],
        raised: set,
    ) -> Value:
        if not issubclass(cls, BaseException):
            if is_dataclass(cls) and ours(cls):
                named = dict(
                    zip((f.name for f in fields(cls)), arguments, strict=False)
                )
                # What ``**`` passed may be any of them.
                given = {} if "*" in keywords else constants(cls)
                return frozenset({instance(cls, given | named | keywords)})
            if ours(cls) and not issubclass(cls, BaseModel | Enum):
                made = Instance(cls)
                initial = vars(cls).get("__init__")
                if isinstance(initial, types.FunctionType):
                    self.initialized(made, cls, arguments, keywords, raised)
            return frozenset({Instance(cls)}) if ours(cls) else None
        base = next(base for base in cls.__mro__ if "__init__" in vars(base))
        return frozenset(
            {self.initialized(Instance(cls), base, arguments, keywords, raised)}
        )

    def initialized(
        self,
        made: Instance,
        base: type,
        arguments: list[Value],
        keywords: dict[str, Value],
        raised: set,
    ) -> Instance:
        """``made`` once ``base.__init__`` has run on it."""
        initial = vars(base).get("__init__")
        attributes = dict(made.attributes)
        if base in (HTTPException, StarletteHTTPException):
            named = dict(zip(("status_code", "detail"), arguments, strict=False))
            attributes |= (
                {"detail": known(None)}
                | named
                | {
                    name: value
                    for name, value in keywords.items()
                    if name in ("status_code", "detail")
                }
            )
        elif not ours(initial):
            # A custom error's type comes before its message.
            message = arguments[issubclass(made.cls, PydanticCustomError) :]
            attributes["args"] = message[0] if message else known(None)
        else:
            node = node_of(initial)
            if node is None:
                return made
            here = frozenset({made})
            names = self.bind(initial, arguments, keywords, here)
            module = initial.__globals__
            outer = Scope({"__class__": known(base)}, None, module)
            scope = Scope(names, outer, module)
            self.block(node.body, scope, raised)
            after = scope.names.get("self") or here
            return next((each for each in after if isinstance(each, Instance)), made)
        return instance(made.cls, attributes)

    def one(
        self,
        item: Any,
        arguments: list[Value],
        keywords: dict[str, Value],
        raised: set,
        late: bool,
    ) -> Value:
        """Calling one thing a name can be."""
        if isinstance(item, Closure):
            names = dict.fromkeys(
                (
                    argument.arg
                    for argument in (
                        *item.node.args.posonlyargs,
                        *item.node.args.args,
                        *item.node.args.kwonlyargs,
                    )
                ),
                None,
            )
            names |= dict(zip(names, arguments, strict=False))
            names |= {name: v for name, v in keywords.items() if name in names}
            if item.node in self.running:
                return None
            self.running.add(item.node)
            inner = Scope(names, item.scope, item.scope.module)
            errors, value = self.body(item.node, inner)
            self.running.discard(item.node)
            raised |= errors
            return value
        if isinstance(item, Method):
            errors, value = self.call(
                item.function, arguments, keywords, frozenset({item.owner})
            )
            raised |= errors
            certain = not item.guessed or all(
                isinstance(each, Instance) for each in value or ()
            )
            return value if certain else None
        if isinstance(item, Instance):
            return None
        thing = item.value
        if thing is problem:
            named = dict(zip(("status_code", "code"), arguments, strict=False))
            named |= keywords
            raised.add(
                Instance(
                    Answered,
                    (
                        ("detail", named.get("code")),
                        ("status_code", named.get("status_code")),
                    ),
                )
            )
            return None
        if isinstance(thing, type):
            if thing is str and arguments and arguments[0]:
                return self.text(arguments[0])
            return self.construct(thing, arguments, keywords, raised)
        owner = getattr(thing, "__self__", None)
        mapping = isinstance(owner, dict | types.MappingProxyType)
        if mapping and arguments and thing.__name__ == "get":
            found = self.item(known(owner), arguments[0])
            keys = [k.value for k in arguments[0] or () if isinstance(k, Known)]
            if keys and all(key in owner for key in keys):
                return found
            default = arguments[1] if len(arguments) > 1 else known(None)
            return union(found, default)
        if isinstance(owner, dict) and thing.__name__ in ("values", "items"):
            return known(list(getattr(owner, thing.__name__)()))
        if not isinstance(thing, types.FunctionType | types.MethodType) and not (
            isinstance(thing, functools.partial) or hasattr(thing, "__wrapped__")
        ):
            call = inspect.getattr_static(type(thing), "__call__", None)
            if ours(type(thing)) and isinstance(call, types.FunctionType):
                errors, value = self.call(call, arguments, keywords, known(thing))
                raised |= errors
                return value
        if not ours(inspect.unwrap(thing) if callable(thing) else thing):
            if not late:
                self.passed([*arguments, *keywords.values()], raised)
            return None
        errors, value = self.call(thing, arguments, keywords)
        raised |= errors
        return value

    def text(self, value: frozenset) -> Value:
        """``str(…)``: of an exception, its first argument."""
        found: list[Value] = []
        for item in value:
            if isinstance(item, Known) and isinstance(item.value, str):
                found.append(known(str(item.value)))
            elif isinstance(item, Instance) and issubclass(item.cls, BaseException):
                given = dict(item.attributes)
                found.append(given.get("code", given.get("args")))
            else:
                found.append(None)
        return union(*found)

    def passed(self, values: Iterable[Value], raised: set) -> None:
        """Functions handed to a library, which calls them."""
        for value in values:
            for item in value or ():
                function = item.value if isinstance(item, Known) else item
                if isinstance(
                    function,
                    Method | Closure | types.FunctionType | functools.partial,
                ):
                    self.one(item, [], {"*": None}, raised, False)


@functools.cache
def our_classes() -> list[type]:
    named = {
        f"{each.__module__}.{each.__qualname__}": each
        for module in list(sys.modules.values())
        if (getattr(module, "__name__", None) or "").startswith("app.")
        for each in list(vars(module).values())
        if isinstance(each, type) and ours(each)
    }
    return [named[name] for name in sorted(named)]


@functools.cache
def methods() -> dict[str, frozenset]:
    """What a method's name says of an object nothing else is known of, for a
    name so few of our classes use that it can only be theirs."""
    named: dict[str, set[Method]] = defaultdict(set)
    for cls in our_classes():
        for name, thing in vars(cls).items():
            if isinstance(thing, types.FunctionType):
                named[name].add(Method(Instance(cls), thing, guessed=True))
    return {
        name: frozenset(found)
        for name, found in named.items()
        if len(found) <= 3 and not any(hasattr(cls, name) for cls in _COMMON)
    }


#: Whose methods a name is likelier to be than one of ours.
_COMMON = (dict, list, set, str, bytes, Path, AsyncSession, Result, Request)


@functools.cache
def subclasses(cls: type) -> tuple[type, ...]:
    if not ours(cls) or issubclass(cls, Enum | BaseException):
        return ()
    if getattr(cls, "_is_protocol", False):
        asked = [
            n
            for n, v in vars(cls).items()
            if n in cls.__protocol_attrs__ and callable(v)
        ]
        return tuple(
            each
            for each in our_classes()
            if each is not cls and asked and all(hasattr(each, n) for n in asked)
        )
    under = [sub for sub in cls.__subclasses__() if ours(sub)]
    return tuple({*under, *(deep for sub in under for deep in subclasses(sub))})


def answered(errors: Iterable[Instance]) -> Iterator[tuple[int, str | None]]:
    """The status and code each exception that leaves a route is answered with
    (``app.main``'s handlers)."""
    for error in errors:
        given = dict(error.attributes)
        if issubclass(error.cls, CodedError):
            codes = given.get("code")
        elif issubclass(error.cls, StarletteHTTPException | Answered):
            codes = given.get("detail")
            for detail in codes or ():
                if isinstance(detail, Instance) and detail.cls is dict:
                    codes = dict(detail.attributes).get("code")
        else:
            continue
        default = known(getattr(error.cls, "status_code", None))
        for status in given.get("status_code", default) or {Known(None)}:
            for code in codes or {Known(None)}:
                number = status.value if isinstance(status, Known) else None
                text = code.value if isinstance(code, Known) else None
                yield number or 0, text if is_code(text) else None


def models(annotation: Any, seen: set[type]) -> Iterator[type[BaseModel]]:
    """Every model in a body, however deep."""
    for part in typing.get_args(annotation):
        yield from models(part, seen)
    if (
        isinstance(annotation, type)
        and issubclass(annotation, BaseModel)
        and annotation not in seen
    ):
        seen.add(annotation)
        yield annotation
        for model_field in annotation.model_fields.values():
            yield from models(model_field.annotation, seen)


def validators(route: Any) -> Iterator[Callable[..., Any]]:
    """The functions that check what a route is sent."""
    fields = [
        field_
        for dependant in dependants(route)
        for field_ in (
            *dependant.path_params,
            *dependant.query_params,
            *dependant.header_params,
            *dependant.body_params,
        )
    ]
    seen: set[type] = set()
    infos = [field_.field_info for field_ in fields]
    for info in list(infos):
        for model in models(info.annotation, seen):
            infos += model.model_fields.values()
            decorators = model.__pydantic_decorators__
            for kind in ("field_validators", "model_validators", "validators"):
                for name, decorator in getattr(decorators, kind).items():
                    # Every model has it; it refuses only what a title holds.
                    if name == "_sanitize_strings" and not sigil_free_fields(model):
                        continue
                    yield getattr(decorator.func, "__func__", decorator.func)
    for info in infos:
        yield from annotated_validators(info.metadata)
        yield from annotated_validators([info.annotation])


def annotated_validators(parts: Iterable[Any]) -> Iterator[Callable[..., Any]]:
    for part in parts:
        # Pydantic's own marks have ``func``; ours (``Mentions``), ``_validate``.
        name = "_validate" if ours(type(part)) else "func"
        if callable(function := getattr(part, name, None)):
            yield function
        yield from annotated_validators(typing.get_args(part))


def dependants(dependant: Any) -> Iterator[Any]:
    yield dependant
    for inner in dependant.dependencies:
        yield from dependants(inner)


Codes = dict[str, list[str]]


def codes_of(reader: Reader, function: Any, *, checks: bool = False) -> Codes:
    """What a handler or a dependency refuses with, by status. A function that
    ``checks`` what was sent refuses with a ``ValueError`` naming the code."""
    raised: set = set()
    reader.one(Known(function), [], {"*": None}, raised, False)
    codes: dict[str, set[str]] = defaultdict(set)
    for status, code in answered(raised):
        if status and code:
            codes[str(status)].add(code)
    for error in raised if checks else ():
        if issubclass(error.cls, ValueError):
            for item in dict(error.attributes).get("args") or ():
                if isinstance(item, Known) and is_code(item.value):
                    codes["422"].add(item.value)
    return {status: sorted(codes[status]) for status in sorted(codes)}


def merged(each: Iterable[Codes]) -> Codes:
    codes: dict[str, set[str]] = defaultdict(set)
    for part in each:
        for status, names in part.items():
            codes[status].update(names)
    return {status: sorted(codes[status]) for status in sorted(codes)}


def refusals(reader: Reader, routes: list[tuple[str, Any]]) -> dict[str, Any]:
    """Each dependency's codes under its name, and each route's: the
    dependencies it runs and the codes of its own."""
    by_name: dict[str, dict[str, Codes]] = defaultdict(dict)
    found = {}
    for where, dependant in routes:
        handler, *needs = [part.call for part in dependants(dependant) if part.call]
        own = [codes_of(reader, handler)]
        own += [codes_of(reader, each, checks=True) for each in validators(dependant)]
        uses = []
        for need in needs:
            if codes := codes_of(reader, need):
                name = getattr(need, "__qualname__", type(need).__qualname__)
                uses.append((name, codes))
                by_name[name][json.dumps(codes)] = codes
        found[where] = own, uses
    # A name is shared where everything called by it answers alike, which what
    # a factory such as require_guild_roles makes doesn't.
    shared = {
        name: codes
        for name, each in by_name.items()
        if len(each) == 1
        for codes in each.values()
    }
    return {
        "dependencies": dict(sorted(shared.items())),
        "routes": {
            where: {
                "uses": sorted({name for name, _ in uses if name in shared}),
                "codes": merged([*own, *(c for name, c in uses if name not in shared)]),
            }
            for where, (own, uses) in sorted(found.items())
        },
    }


def documented() -> list[tuple[str, Any]]:
    """Each documented route: its method and path, and what it runs."""
    return [
        (f"{method} {route.path_format}", route.dependant)
        for route in iter_route_contexts(list(app.routes))
        if isinstance(route.original_route, APIRoute) and route.include_in_schema
        for method in sorted(route.methods or ())
    ]


def main() -> None:
    routes = documented()
    reader = Reader()
    # A function that reaches itself is read with what the pass before found of
    # it, until a pass finds nothing new.
    before, found = None, None
    while found is None or before != found:
        reader.fresh, reader.unread = set(), set()
        before, found = found, refusals(reader, routes)
    for where in sorted(reader.unread) if "--unread" in sys.argv else ():
        print(f"{where}: a refusal whose status or code can't be read", file=sys.stderr)
    # A line for each status, so a change shows as the codes it adds.
    text = re.sub(
        r"\[[^\[\]{}]+\]",
        lambda each: json.dumps(json.loads(each[0])),
        json.dumps(found, indent=1),
    )
    OUTPUT.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
