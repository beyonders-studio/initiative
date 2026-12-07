"""Make a widget's statement follow one of its dashboard's controls, or stop.

A control's settings list every widget on its dashboard with the columns it
could follow the control by, and save the author's choices in one go. What a
statement follows is read at its top level: an ``in_date_range(col)`` or
``in_filter(col)`` among the conditions its ``WHERE`` joins with ``AND``, or
``grain`` in the ``date_trunc`` calls on one column. A word anywhere else is
the author's own and is left as written.

A hand-written statement is changed in its parse tree and written out again,
as the builder writes one; one made in the builder is changed in what the
builder saved and built again from it, so the builder still opens it. Either
way the statement is read again before it is answered, so what comes back is
one the surface runs.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from pglast import ast, parse_sql
from pglast.enums import BoolExprType, SetOperation
from pglast.stream import IndentedStream
from pglast.visitors import Visitor

from app.core.messages import QueryMessages
from app.core.tool_set import ToolSet
from app.schemas.sql_query import QueryBuildRequest, QueryConditionSpec
from app.services.fields import dataset, dataset_names
from app.services.fields.spec import ControlKind, FieldSpec
from app.services.query.controls import (
    DATES,
    FILTER_CONTROL,
    GRAIN,
    IN_DATE_RANGE,
    IN_FILTER,
)
from app.services.query.resolve import QueryError, resolve


@dataclass(frozen=True)
class Candidate:
    """A column a statement could follow a control by."""

    #: As the statement names it: ``t.completed_at``, or in a statement made in
    #: the builder the field alone.
    column: str
    dataset: str
    field: str


@dataclass(frozen=True)
class Following:
    """What a statement could follow a control by, what it follows it by now,
    and what it would start on."""

    candidates: tuple[Candidate, ...] = ()
    column: str | None = None
    #: The date it rounds with ``date_trunc``, for a Date range or a Date
    #: grouping: what a widget groups by is what it most likely means.
    suggested: str | None = None


def _wanted(control: str) -> Callable[[FieldSpec], bool]:
    """Which fields a control may be followed by."""
    if control in (DATES, GRAIN):
        return lambda spec: spec.kind is ControlKind.date
    prefix, _, key = control.partition(":")
    if prefix != FILTER_CONTROL or not key:
        raise QueryError(QueryMessages.UNSUPPORTED_SYNTAX, control)
    return lambda spec: spec.filter_key == key


def _candidates(
    handles: Iterator[tuple[str | None, str]], control: str, tools: ToolSet
) -> tuple[Candidate, ...]:
    """Every selectable field of each dataset a control may be followed by,
    named through the handle it is read by (none in the builder)."""
    wanted = _wanted(control)
    return tuple(
        Candidate(
            column=f"{handle}.{spec.name}" if handle else spec.name,
            dataset=name,
            field=spec.name,
        )
        for handle, name in handles
        for spec in dataset(name, tools).fields
        if spec.column is not None and spec.offer and wanted(spec)
    )


def _only(
    candidates: tuple[Candidate, ...], rounded: list[str]
) -> tuple[Candidate, ...]:
    """The Date grouping is followed by a date the statement already rounds."""
    return tuple(candidate for candidate in candidates if candidate.column in rounded)


def _choice(column: str | None, candidates: tuple[Candidate, ...]) -> None:
    if column is not None and column not in {c.column for c in candidates}:
        raise QueryError(QueryMessages.UNKNOWN_FIELD, column)


# --- a hand-written statement ----------------------------------------------


def _text(node: Any) -> str | None:
    """A column reference as written, or ``None`` when *node* is not one."""
    if not isinstance(node, ast.ColumnRef):
        return None
    parts = [getattr(part, "sval", None) for part in node.fields or ()]
    return ".".join(parts) if parts and all(parts) else None  # type: ignore[arg-type]


def _ref(column: str) -> ast.ColumnRef:
    return ast.ColumnRef(
        fields=tuple(ast.String(sval=part) for part in column.split("."))
    )


def _is_call(node: Any, word: str, arity: int = 1) -> bool:
    return (
        isinstance(node, ast.FuncCall)
        and [getattr(part, "sval", None) for part in node.funcname] == [word]
        and len(node.args or ()) == arity
    )


def _argument(call: Any) -> Any:
    """The one argument of a call :func:`_is_call` matched."""
    return (call.args or (None,))[0]


def _conditions(select: ast.SelectStmt) -> list[Any]:
    """The conditions a statement's ``WHERE`` joins with ``AND``."""
    where = select.whereClause
    if where is None:
        return []
    if isinstance(where, ast.BoolExpr) and where.boolop == BoolExprType.AND_EXPR:
        return list(where.args)
    return [where]


def _handles(select: ast.SelectStmt, tools: ToolSet) -> Iterator[tuple[str, str]]:
    """Each dataset the statement's own ``FROM`` names, with the name it is
    read by there: its alias, or its own name."""
    ctes = select.withClause.ctes if select.withClause else ()
    shadowed = {cte.ctename for cte in ctes or ()}
    known = set(dataset_names(tools))
    stack = list(select.fromClause or ())
    while stack:
        item = stack.pop(0)
        if isinstance(item, ast.JoinExpr):
            stack[:0] = [item.larg, item.rarg]
        elif (
            isinstance(item, ast.RangeVar)
            and item.schemaname is None
            and item.relname in known
            and item.relname not in shadowed
        ):
            yield (item.alias.aliasname if item.alias else item.relname), item.relname


def _rounded(select: ast.SelectStmt) -> list[tuple[ast.FuncCall, Any, Any]]:
    """Every ``date_trunc(unit, column)`` in the statement, with its unit and
    its column."""
    found: list[tuple[ast.FuncCall, Any, Any]] = []

    class Find(Visitor):
        def visit_FuncCall(self, ancestors: Any, call: ast.FuncCall) -> None:
            if _is_call(call, "date_trunc", 2):
                found.append((call, *(call.args or ())))

    Find()(select)
    return found


def _parsed(sql: str, tools: ToolSet) -> ast.SelectStmt | None:
    """*sql*'s statement, or ``None`` for a set operation, whose top level is
    two statements rather than one. Refused as the surface refuses it."""
    resolve(sql, tools=tools)
    select = parse_sql(sql)[0].stmt
    return (
        select
        if isinstance(select, ast.SelectStmt) and select.op == SetOperation.SETOP_NONE
        else None
    )


def _spellings(
    handles: list[tuple[str, str]], candidates: tuple[Candidate, ...], tools: ToolSet
) -> dict[str, str]:
    """Each way the statement may name a candidate, to the candidate: through
    its handle, and by its field alone where no other dataset the statement
    reads has a field of that name."""
    owners = Counter(
        spec.name for _, name in handles for spec in dataset(name, tools).fields
    )
    spelled = {candidate.column: candidate.column for candidate in candidates}
    for candidate in candidates:
        if owners[candidate.field] == 1:
            spelled.setdefault(candidate.field, candidate.column)
    return spelled


def _following_sql(
    select: ast.SelectStmt, control: str, tools: ToolSet
) -> tuple[Following, dict[str, str]]:
    handles = list(_handles(select, tools))
    candidates = _candidates(iter(handles), control, tools)
    spelled = _spellings(handles, candidates, tools)
    rounded = [
        spelled[text] for _, _, on in _rounded(select) if (text := _text(on)) in spelled
    ]
    if control == GRAIN:
        candidates = _only(candidates, rounded)
        column = next(
            (
                spelled[text]
                for _, unit, on in _rounded(select)
                if _text(unit) == GRAIN and (text := _text(on)) in spelled
            ),
            None,
        )
    else:
        word = IN_DATE_RANGE if control == DATES else IN_FILTER
        column = next(
            (
                spelled[text]
                for condition in _conditions(select)
                if _is_call(condition, word)
                and (text := _text(_argument(condition))) in spelled
            ),
            None,
        )
    following = Following(
        candidates=candidates,
        column=column,
        suggested=rounded[0] if control in (DATES, GRAIN) and rounded else None,
    )
    return following, spelled


def _rewritten_sql(
    select: ast.SelectStmt,
    control: str,
    column: str | None,
    spelled: dict[str, str],
    unit: str,
) -> None:
    if control == GRAIN:
        for call, written, on in _rounded(select):
            if column is not None and spelled.get(_text(on) or "") == column:
                call.args = (_ref(GRAIN), on)
            elif _text(written) == GRAIN:
                call.args = (ast.A_Const(val=ast.String(sval=unit)), on)
        return
    word = IN_DATE_RANGE if control == DATES else IN_FILTER
    # Every top-level ``in_date_range`` is the Date range's; an ``in_filter``
    # is this Filter's only on a column of its kind.
    kept = [
        condition
        for condition in _conditions(select)
        if not (
            _is_call(condition, word)
            and (control == DATES or _text(_argument(condition)) in spelled)
        )
    ]
    if column is not None:
        kept.append(
            ast.FuncCall(funcname=(ast.String(sval=word),), args=(_ref(column),))
        )
    select.whereClause = (
        None
        if not kept
        else kept[0]
        if len(kept) == 1
        else ast.BoolExpr(boolop=BoolExprType.AND_EXPR, args=tuple(kept))
    )


def follow_sql(
    sql: str,
    control: str,
    tools: ToolSet,
    *,
    rewrite: bool = False,
    column: str | None = None,
    unit: str,
) -> tuple[Following, str | None]:
    """What a hand-written statement could follow *control* by, and with
    *rewrite* the statement following it by *column* (or by nothing), each
    ``grain`` it stops grouping by written back as *unit*."""
    select = _parsed(sql, tools)
    if select is None:
        if rewrite and column is not None:
            raise QueryError(QueryMessages.UNKNOWN_FIELD, column)
        return Following(), None
    following, spelled = _following_sql(select, control, tools)
    if not rewrite:
        return following, None
    _choice(column, following.candidates)
    _rewritten_sql(select, control, column, spelled, unit)
    written = IndentedStream()(select)
    resolve(written, tools=tools)
    return following, written


# --- a statement made in the builder ---------------------------------------


def _marks(condition: Any, control: str) -> bool:
    """Whether a builder's condition is the word *control* is followed by."""
    value = getattr(condition, "value", None)
    return (
        isinstance(condition, QueryConditionSpec)
        and isinstance(value, dict)
        and value.get("control") == (DATES if control == DATES else FILTER_CONTROL)
    )


def follow_spec(
    spec: QueryBuildRequest,
    control: str,
    tools: ToolSet,
    *,
    rewrite: bool = False,
    column: str | None = None,
    unit: str,
) -> tuple[Following, QueryBuildRequest | None]:
    """:func:`follow_sql` for a statement made in the builder, answered in
    the builder's own words: a candidate is a field of its dataset, and
    following one is a condition whose value names the control, or a column
    grouped by ``grain``."""
    if spec.dataset is None or spec.dataset not in dataset_names(tools):
        if rewrite and column is not None:
            raise QueryError(QueryMessages.UNKNOWN_FIELD, column)
        return Following(), None
    candidates = _candidates(iter([(None, spec.dataset)]), control, tools)
    named = {candidate.column for candidate in candidates}
    rounded = [c.field for c in spec.columns if c.bucket and c.field in named]
    if control == GRAIN:
        candidates = _only(candidates, rounded)
        column_now = next(
            (c.field for c in spec.columns if c.bucket == GRAIN and c.field in named),
            None,
        )
    else:
        column_now = next(
            (
                condition.field
                for condition in spec.where
                if _marks(condition, control) and condition.field in named
            ),
            None,
        )
    following = Following(
        candidates=candidates,
        column=column_now,
        suggested=rounded[0] if control in (DATES, GRAIN) and rounded else None,
    )
    if not rewrite:
        return following, None
    _choice(column, candidates)
    if control == GRAIN:
        columns = [
            c.model_copy(update={"bucket": GRAIN})
            if column is not None and c.field == column and c.bucket
            else c.model_copy(update={"bucket": unit})
            if c.bucket == GRAIN
            else c
            for c in spec.columns
        ]
        changed = spec.model_copy(update={"columns": columns})
    else:
        where = [
            condition
            for condition in spec.where
            if not (
                _marks(condition, control)
                and (control == DATES or condition.field in named)
            )
        ]
        if column is not None:
            where.append(
                QueryConditionSpec(
                    field=column,
                    value={"control": DATES if control == DATES else FILTER_CONTROL},
                )
            )
        changed = spec.model_copy(update={"where": where})
    return following, changed
