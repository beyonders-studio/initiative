"""Unit tests for the reusable query utility functions.

The statements are compiled and inspected, never run. A field name resolves to
a mapped column or is dropped, and a value is bound as a parameter.
"""

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
)
from sqlmodel import select

from app.core.errors import CodedError
from app.db.query import (
    FETCH_ALL_WINDOW,
    apply_filters,
    apply_pagination,
    apply_sorting,
    build_paginated_response,
    clamp_page,
    effective_page_size,
    extract_condition_value,
    iter_leaf_conditions,
    page_has_next,
    paginate_sequence,
    parse_conditions,
    parse_sort_fields,
)
from app.schemas.query import (
    FilterCondition,
    FilterGroup,
    FilterLinked,
    FilterNamedIn,
    FilterOp,
    SortDir,
    SortField,
)

_test_metadata = MetaData()
_dummy_table = Table(
    "dummy_items",
    _test_metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String(100)),
    Column("priority", String(20)),
    Column("score", Float),
    Column("is_active", Boolean),
    Column("due_at", DateTime(timezone=True)),
    Column("due_on", Date),
)


class _DummyModel:
    """Attribute-access wrapper around the dummy table columns."""

    id = _dummy_table.c.id
    name = _dummy_table.c.name
    priority = _dummy_table.c.priority
    score = _dummy_table.c.score
    is_active = _dummy_table.c.is_active
    due_at = _dummy_table.c.due_at
    due_on = _dummy_table.c.due_on


#: A field name that names no column.
_UNKNOWN = "name); DROP TABLE dummy_items; --"
_NAME_ONLY = {"name": _DummyModel.name}
_WINDOW = "app.db.query.FETCH_ALL_WINDOW"

C = FilterCondition
G = FilterGroup


def _tail(stmt) -> str:
    """The compiled statement after its FROM: the WHERE, ORDER BY and LIMIT."""
    sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    return sql.split("FROM dummy_items", 1)[1]


# ---------------------------------------------------------------------------
# apply_filters
# ---------------------------------------------------------------------------


def test_apply_filters():
    offenders = []
    for case, conditions, allowed, present, absent in [
        (
            "eq",
            [C(field="name", value="alice")],
            None,
            ["name = 'alice'"],
            [],
        ),
        # SA turns NOT(x = y) into x != y, and NOT(x > y) into x <= y.
        (
            "negated eq",
            [C(field="name", value="bob", negate=True)],
            None,
            ["name != 'bob'"],
            [],
        ),
        (
            "negated in",
            [
                C(
                    field="priority",
                    op=FilterOp.in_,
                    value=["low", "medium"],
                    negate=True,
                )
            ],
            None,
            ["NOT IN", "'low'"],
            [],
        ),
        (
            "negated gt",
            [C(field="score", op=FilterOp.gt, value=5, negate=True)],
            None,
            ["score <= 5"],
            [],
        ),
        (
            "comparisons",
            [
                C(field="score", op=FilterOp.gt, value=5),
                C(field="score", op=FilterOp.lte, value=100),
            ],
            None,
            ["score > 5", "score <= 100"],
            [],
        ),
        (
            "in",
            [C(field="priority", op=FilterOp.in_, value=["high", "urgent"])],
            None,
            ["IN", "'high'", "'urgent'"],
            [],
        ),
        (
            "empty in is skipped",
            [C(field="priority", op=FilterOp.in_, value=[])],
            None,
            [],
            ["WHERE"],
        ),
        (
            "ilike",
            [C(field="name", op=FilterOp.ilike, value="test")],
            None,
            ["LIKE"],
            [],
        ),
        (
            "is null",
            [C(field="name", op=FilterOp.is_null, value=True)],
            None,
            ["IS NULL"],
            [],
        ),
        (
            "is not null",
            [C(field="name", op=FilterOp.is_null, value=False)],
            None,
            ["IS NOT NULL"],
            [],
        ),
        (
            "unknown field is dropped",
            [C(field=_UNKNOWN, value="x")],
            _NAME_ONLY,
            [],
            ["WHERE", "DROP TABLE"],
        ),
        (
            "allowlist",
            [C(field="name", value="alice"), C(field="priority", value="high")],
            _NAME_ONLY,
            ["name = 'alice'"],
            ["priority"],
        ),
        (
            "several",
            [
                C(field="name", value="alice"),
                C(field="score", op=FilterOp.gte, value=10),
                C(field="is_active", value=True),
            ],
            None,
            ["name = 'alice'", "score >= 10", "is_active"],
            [],
        ),
        (
            "none",
            [],
            None,
            [],
            ["WHERE"],
        ),
        # A date filter arrives as a string and binds as a date.
        (
            "each date of an in list",
            [C(field="due_on", op=FilterOp.in_, value=["2026-06-01", "2026-06-02"])],
            None,
            ["'2026-06-01'"],
            [],
        ),
        (
            "is null on a date column",
            [C(field="due_at", op=FilterOp.is_null, value=True)],
            None,
            ["IS NULL"],
            [],
        ),
        # Groups.
        (
            "or group",
            [
                G(
                    logic="or",
                    conditions=[
                        C(field="name", value="alice"),
                        C(field="name", value="bob"),
                    ],
                )
            ],
            None,
            ["OR", "'alice'", "'bob'"],
            ["NOT"],
        ),
        (
            "and group",
            [
                G(
                    logic="and",
                    conditions=[
                        C(field="name", value="alice"),
                        C(field="score", op=FilterOp.gt, value=5),
                    ],
                )
            ],
            None,
            ["name = 'alice'", "score > 5"],
            [],
        ),
        (
            "group keeps to the allowlist",
            [
                G(
                    logic="or",
                    conditions=[
                        C(field="name", value="alice"),
                        C(field="score", op=FilterOp.gt, value=5),
                    ],
                )
            ],
            _NAME_ONLY,
            ["'alice'"],
            ["score"],
        ),
        (
            "beside a group",
            [
                C(field="is_active", value=True),
                G(
                    logic="or",
                    conditions=[
                        C(field="name", value="alice"),
                        C(field="name", value="bob"),
                    ],
                ),
            ],
            None,
            ["is_active", "OR", "'alice'", "'bob'"],
            [],
        ),
        (
            "or across operators",
            [
                G(
                    logic="or",
                    conditions=[
                        C(field="score", op=FilterOp.gt, value=90),
                        C(field="score", op=FilterOp.is_null, value=True),
                    ],
                )
            ],
            None,
            ["OR", "score > 90", "IS NULL"],
            [],
        ),
        (
            "empty group is skipped",
            [
                G(
                    logic="or",
                    conditions=[
                        C(field="unknown1", value="x"),
                        C(field="unknown2", value="y"),
                    ],
                )
            ],
            _NAME_ONLY,
            [],
            ["WHERE"],
        ),
        (
            "one-condition group is unwrapped",
            [G(logic="or", conditions=[C(field="name", value="alice")])],
            None,
            ["name = 'alice'"],
            ["OR"],
        ),
        (
            "negated or group",
            [
                G(
                    logic="or",
                    negate=True,
                    conditions=[
                        C(field="name", value="archived"),
                        C(field="name", value="deleted"),
                    ],
                )
            ],
            None,
            ["NOT", "OR", "'archived'", "'deleted'"],
            [],
        ),
        (
            "negated and group",
            [
                G(
                    logic="and",
                    negate=True,
                    conditions=[
                        C(field="name", value="alice"),
                        C(field="score", op=FilterOp.gt, value=5),
                    ],
                )
            ],
            None,
            ["NOT", "'alice'", "score > 5"],
            [],
        ),
        (
            "negated one-condition group",
            [G(logic="or", negate=True, conditions=[C(field="name", value="alice")])],
            None,
            ["name != 'alice'"],
            [],
        ),
        # Callable handlers in the allowlist.
        (
            "handler",
            [C(field="status_category", op=FilterOp.in_, value=["active", "done"])],
            {
                "status_category": lambda op, value: _dummy_table.c.priority.in_(
                    tuple(value)
                )
            },
            ["IN", "'active'", "'done'"],
            [],
        ),
        (
            "negated handler",
            [C(field="custom", value="alice", negate=True)],
            {"custom": lambda op, value: _dummy_table.c.name == value},
            ["name != 'alice'"],
            [],
        ),
        (
            "handler answering nothing is skipped",
            [C(field="custom", value="x")],
            {"custom": lambda op, value: None},
            [],
            ["WHERE"],
        ),
        (
            "handler in a group",
            [
                G(
                    logic="or",
                    conditions=[
                        C(field="name", value="alice"),
                        C(field="high_score", op=FilterOp.gt, value=90),
                    ],
                )
            ],
            {
                "name": _DummyModel.name,
                "high_score": lambda op, value: _dummy_table.c.score > value,
            },
            ["OR", "'alice'", "score > 90"],
            [],
        ),
        (
            "handler beside a column",
            [
                C(field="name", value="bob"),
                C(field="min_score", op=FilterOp.gte, value=50),
            ],
            {
                "name": _DummyModel.name,
                "min_score": lambda op, value: _dummy_table.c.score >= value,
            },
            ["name = 'bob'", "score >= 50"],
            [],
        ),
    ]:
        tail = _tail(
            apply_filters(
                select(_dummy_table), _DummyModel, conditions, allowed_fields=allowed
            )
        )
        missing = [want for want in present if want not in tail]
        found = [unwanted for unwanted in absent if unwanted in tail]
        if missing or found:
            offenders.append((case, missing, found, tail))
    assert not offenders, offenders


def test_a_handler_receives_the_conditions_op_and_value():
    received = {}

    def handler(op, value):
        received.update(op=op, value=value)
        return _dummy_table.c.id == 1

    conditions = [C(field="custom", op=FilterOp.in_, value=[10, 20])]
    apply_filters(
        select(_dummy_table),
        _DummyModel,
        conditions,
        allowed_fields={"custom": handler},
    )
    assert received == {"op": FilterOp.in_, "value": [10, 20]}


def test_a_filter_value_is_bound_as_a_parameter():
    """The wrapped ILIKE term is present only as a bound parameter value."""
    cond = C(field="name", op=FilterOp.ilike, value=_UNKNOWN)
    compiled = apply_filters(
        select(_dummy_table), _DummyModel, [cond], allowed_fields=_NAME_ONLY
    ).compile()
    assert "DROP TABLE" not in str(compiled)
    assert f"%{_UNKNOWN}%" in compiled.params.values()


def test_a_date_string_binds_as_a_date():
    """JSON has no date type, and a str binds as VARCHAR even against a
    timestamp column, which Postgres refuses to compare."""
    offenders = []
    for case, field, op, value, bound in [
        (
            "timestamp",
            "due_at",
            FilterOp.gte,
            "2026-06-01T00:00:00+00:00",
            datetime(2026, 6, 1, tzinfo=UTC),
        ),
        # The shape JS toISOString() produces.
        (
            "z suffix",
            "due_at",
            FilterOp.lte,
            "2026-06-30T23:59:59.999Z",
            datetime(2026, 6, 30, 23, 59, 59, 999000, tzinfo=UTC),
        ),
        (
            "date",
            "due_on",
            FilterOp.eq,
            "2026-06-01",
            date(2026, 6, 1),
        ),
        # A caller windowing a date column sends a full timestamp.
        (
            "date from a timestamp",
            "due_on",
            FilterOp.gte,
            "2026-06-01T12:30:00.000Z",
            date(2026, 6, 1),
        ),
        (
            "timestamp from a date",
            "due_at",
            FilterOp.gte,
            "2026-06-01",
            datetime(2026, 6, 1),
        ),
        # Passed through rather than dropped: ignoring a filter the caller
        # asked for would widen the result set.
        (
            "unparseable",
            "due_at",
            FilterOp.gte,
            "whenever",
            "whenever",
        ),
        (
            "not a date column",
            "name",
            FilterOp.eq,
            "2026-06-01",
            "2026-06-01",
        ),
    ]:
        stmt = apply_filters(
            select(_dummy_table), _DummyModel, [C(field=field, op=op, value=value)]
        )
        bind = list(stmt.whereclause.get_children())[1]
        if (
            bind.value != bound
            or type(bind.value) is not type(bound)
            or (isinstance(bound, datetime) and not isinstance(bind.type, DateTime))
        ):
            offenders.append((case, bind.value, bind.type))
    assert not offenders, offenders


def test_a_relative_date_is_now_moved_by_whole_days():
    """``{"relative": N}`` is read against now on a date or a timestamp, and
    refused as anything but a whole number of days, or on another column."""
    for field in ("due_at", "due_on"):
        compiled = apply_filters(
            select(_dummy_table),
            _DummyModel,
            [C(field=field, op=FilterOp.lt, value={"relative": -30})],
        ).compile()
        assert f"dummy_items.{field} < now() + :now_1" in str(compiled)
        assert compiled.params["now_1"] == timedelta(days=-30)

    offenders = []
    for field, days in [
        ("due_at", 1.5),
        ("due_at", True),
        ("due_at", "3"),
        ("due_on", None),
        ("due_at", 10**12),
        ("score", 3),
    ]:
        try:
            apply_filters(
                select(_dummy_table),
                _DummyModel,
                [C(field=field, op=FilterOp.gte, value={"relative": days})],
            )
        except CodedError as exc:
            if exc.code != "QUERY_INVALID_CONDITIONS":
                offenders.append((field, days, exc.code))
        else:
            offenders.append((field, days, "accepted"))
    assert not offenders, offenders


def test_a_join_goes_to_the_callers_compiler():
    """A linked or named_in condition is compiled by ``joins``, negated as any
    condition is, inside a group too; without one it is refused."""
    seen = []

    def joins(cond):
        seen.append(cond)
        return _dummy_table.c.id == 7

    linked = FilterLinked(linked={"kind": "task", "type": "depends_on"}, negate=True)
    named = FilterNamedIn(named_in={"kind": "task", "property_id": 3})
    stmt = apply_filters(
        select(_dummy_table),
        _DummyModel,
        [linked, G(logic="or", conditions=[named, C(field="name", value="x")])],
        joins=joins,
    )
    assert seen == [linked, named]
    assert "dummy_items.id != 7" in _tail(stmt)
    with pytest.raises(CodedError):
        apply_filters(select(_dummy_table), _DummyModel, [named])


# ---------------------------------------------------------------------------
# apply_sorting
# ---------------------------------------------------------------------------


def test_apply_sorting():
    offenders = []
    for case, kwargs, present, absent in [
        (
            "asc, id breaks ties",
            {"sort_by": "name", "sort_dir": "asc"},
            ["ORDER BY dummy_items.name ASC NULLS LAST, dummy_items.id ASC"],
            [],
        ),
        (
            "desc",
            {"sort_by": "score", "sort_dir": "desc"},
            ["ORDER BY", "DESC"],
            [],
        ),
        (
            "several",
            {"sort_by": "name,score", "sort_dir": "asc,desc"},
            ["ORDER BY", "name", "score"],
            [],
        ),
        (
            "structured",
            {
                "sort_fields": [
                    SortField(field="name", dir=SortDir.asc),
                    SortField(field="score", dir=SortDir.desc),
                ]
            },
            ["ORDER BY", "name", "score"],
            [],
        ),
        (
            "default",
            {"default_sort": [(_DummyModel.score, "desc"), (_DummyModel.id, "asc")]},
            ["ORDER BY", "score"],
            [],
        ),
        (
            "default only without fields",
            {
                "sort_by": "name",
                "sort_dir": "asc",
                "default_sort": [(_DummyModel.score, "desc")],
            },
            ["name"],
            ["score"],
        ),
        (
            "unknown field falls back to the default",
            {
                "sort_by": _UNKNOWN,
                "sort_dir": "asc",
                "allowed_fields": _NAME_ONLY,
                "default_sort": [(_DummyModel.id, "asc")],
            },
            ["ORDER BY"],
            ["DROP TABLE"],
        ),
        (
            "unknown field is dropped",
            {"sort_by": _UNKNOWN, "allowed_fields": _NAME_ONLY},
            [],
            ["ORDER BY", "DROP TABLE"],
        ),
        # getattr(model, field) resolves an unknown attribute to None.
        (
            "unknown field without an allowlist",
            {"sort_by": _UNKNOWN},
            [],
            ["DROP TABLE"],
        ),
        (
            "known field beside an unknown one",
            {
                "sort_by": f"name,{_UNKNOWN}",
                "sort_dir": "asc,asc",
                "allowed_fields": _NAME_ONLY,
            },
            ["ORDER BY"],
            ["DROP TABLE"],
        ),
        (
            "nothing to sort by",
            {},
            [],
            ["ORDER BY"],
        ),
    ]:
        tail = _tail(apply_sorting(select(_dummy_table), _DummyModel, **kwargs))
        missing = [want for want in present if want not in tail]
        found = [unwanted for unwanted in absent if unwanted in tail]
        if missing or found:
            offenders.append((case, missing, found, tail))
    assert not offenders, offenders


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------


def test_apply_pagination(monkeypatch):
    for page, page_size, window, expected in [
        (1, 20, None, "LIMIT 20 OFFSET 0"),
        (2, 10, None, "LIMIT 10 OFFSET 10"),
        # "Fetch all" is bounded by the window, never an unbounded scan.
        (1, 0, None, f"LIMIT {FETCH_ALL_WINDOW}"),
        (1, -1, None, f"LIMIT {FETCH_ALL_WINDOW}"),
        # Page N of "fetch all" serves window N.
        (3, 0, 7, "LIMIT 7 OFFSET 14"),
        # A positive size never exceeds the window either.
        (1, 50, 7, "LIMIT 7"),
    ]:
        monkeypatch.setattr(_WINDOW, window or FETCH_ALL_WINDOW)
        tail = _tail(
            apply_pagination(select(_dummy_table), page=page, page_size=page_size)
        )
        assert expected in tail, (page, page_size, window, tail)


def test_build_paginated_response(monkeypatch):
    for items, total, page, page_size, window, has_next, has_prev in [
        (["a", "b", "c"], 50, 2, 20, None, True, True),
        (["a", "b"], 5, 1, 3, None, True, False),
        (["e"], 5, 2, 4, None, False, True),
        (["a", "b"], 2, 1, 20, None, False, False),
        ([], 0, 1, 20, None, False, False),
        # "Fetch all": one window holds a small set, and a set larger than
        # the window says so rather than truncating silently.
        (["a"], 1, 1, 0, None, False, False),
        (["a", "b"], 5, 1, 0, 2, True, False),
        (["c", "d"], 5, 2, 0, 2, True, True),
        (["e"], 5, 3, 0, 2, False, True),
        (list(range(1000)), 1500, 1, 0, None, True, False),
        (list(range(42)), 42, 1, 0, None, False, False),
    ]:
        monkeypatch.setattr(_WINDOW, window or FETCH_ALL_WINDOW)
        got = build_paginated_response(
            items=items,
            total_count=total,
            page=page,
            page_size=page_size,
            sort_by="name",
            sort_dir="asc",
        )
        assert got == {
            "items": items,
            "total_count": total,
            "page": page,
            "page_size": page_size,
            "has_next": has_next,
            "has_prev": has_prev,
            "sort_by": "name",
            "sort_dir": "asc",
        }, (total, page, page_size, window)


def test_clamp_page_and_the_effective_page_size(monkeypatch):
    for page, page_size, total, expected in [
        (2, 10, 50, 2),
        (5, 20, 50, 1),  # three pages: page 5 is out of range
        (3, 20, 50, 3),
        (3, 20, 0, 1),
        (1, 20, 1, 1),
        (1, 20, 20, 1),
        (2, 20, 20, 1),
        # "Fetch all" pages are checked against windows of 10.
        (5, 0, 100, 5),
        (11, 0, 100, 1),
    ]:
        monkeypatch.setattr(_WINDOW, 10 if page_size == 0 else FETCH_ALL_WINDOW)
        got = clamp_page(page, page_size, total)
        assert got == expected, (page, page_size, total, got)

    monkeypatch.setattr(_WINDOW, 10)
    assert effective_page_size(0) == 10
    assert effective_page_size(-5) == 10
    assert effective_page_size(3) == 3
    assert effective_page_size(50) == 10


def test_a_window_walk_reassembles_the_complete_set(monkeypatch):
    """The invariant the SPA relies on: concatenating windows until
    page_has_next is false yields exactly the full set, no gaps, no dupes."""
    monkeypatch.setattr(_WINDOW, 4)
    for page, page_size, expected in [
        (1, 4, [0, 1, 2, 3]),
        (2, 4, [4, 5, 6, 7]),
        (3, 4, [8, 9]),
        (4, 4, []),
        (1, 0, [0, 1, 2, 3]),
        (2, 0, [4, 5, 6, 7]),
        (3, 0, [8, 9]),
    ]:
        got = paginate_sequence(list(range(10)), page=page, page_size=page_size)
        assert got == expected, (page, page_size, got)

    monkeypatch.setattr(_WINDOW, 3)
    items = list(range(8))
    collected: list[int] = []
    page = 1
    while True:
        collected.extend(paginate_sequence(items, page=page, page_size=0))
        if not page_has_next(page, 0, len(items)):
            break
        page += 1
    assert collected == items
    assert page == 3

    assert page_has_next(1, 3, 5) is True
    assert page_has_next(2, 3, 5) is False
    assert page_has_next(1, 20, 2) is False


# ---------------------------------------------------------------------------
# parse_conditions / parse_sort_fields
# ---------------------------------------------------------------------------


def _many(count: int) -> str:
    return json.dumps([{"field": "f", "value": i} for i in range(count)])


_LINKED = {"linked": {"kind": "task", "type": "depends_on"}}


def test_parse_conditions():
    assert parse_conditions(None) == [] == parse_conditions("")
    single, defaulted, negated = parse_conditions(
        '[{"field": "name", "op": "gt", "value": "alice"},'
        ' {"field": "name", "value": "test"},'
        ' {"field": "name", "op": "eq", "value": "x", "negate": true}]'
    )
    assert (single.field, single.op, single.value) == ("name", FilterOp.gt, "alice")
    assert (defaulted.op, defaulted.negate) == (FilterOp.eq, False)
    assert negated.negate is True
    assert len(parse_conditions(_many(50))) == 50

    flat, group, defaulted_group, nested = parse_conditions(
        '[{"field": "priority", "op": "in_", "value": ["high"]},'
        ' {"logic": "or", "conditions": ['
        '  {"field": "start_date", "op": "gte", "value": "2026-01-01"},'
        '  {"field": "due_date", "op": "gte", "value": "2026-01-01"}]},'
        ' {"conditions": [{"field": "a", "value": 1}]},'
        ' {"logic": "or", "conditions": [{"logic": "and", "conditions": ['
        '  {"field": "start_date", "op": "gte", "value": "a"}]}]}]'
    )
    assert isinstance(flat, FilterCondition)
    assert isinstance(group, FilterGroup)
    assert group.logic == "or"
    assert [c.field for c in group.conditions] == ["start_date", "due_date"]
    assert defaulted_group.logic == "and"
    assert isinstance(nested.conditions[0], FilterGroup)

    linked, grouped = parse_conditions(
        '[{"linked": {"kind": "task", "type": "depends_on", "conditions": ['
        '  {"field": "title", "op": "ilike", "value": "x"}]}, "negate": true},'
        ' {"conditions": [{"named_in": {"kind": "task", "property_id": 3}}]}]'
    )
    assert isinstance(linked, FilterLinked) and linked.negate
    assert [c.field for c in linked.other.conditions] == ["title"]
    assert isinstance(grouped.conditions[0], FilterNamedIn)

    # Each refusal names what the payload was instead.
    offenders = []
    for case, raw, kwargs, problem in [
        (
            "oversized",
            "x" * 10_001,
            {},
            "size limit",
        ),
        (
            "past a set size",
            "x" * 101,
            {"max_length": 100},
            "size limit",
        ),
        (
            "not JSON",
            "{not json}",
            {},
            "not valid JSON",
        ),
        (
            "not an array",
            '{"field": "name"}',
            {},
            "must be a JSON array",
        ),
        (
            "not a condition",
            '[{"bad_key": "value"}]',
            {},
            "invalid condition structure",
        ),
        (
            "an operator nobody serves",
            '[{"field": "name", "op": "DROP TABLE", "value": "x"}]',
            {},
            "invalid condition structure",
        ),
        (
            "too many",
            _many(51),
            {},
            "too many conditions",
        ),
        (
            "past a set count",
            _many(3),
            {"max_conditions": 2},
            "too many conditions",
        ),
        # The count is of leaves, so conditions inside a group count too.
        (
            "too many inside a group",
            json.dumps([{"conditions": json.loads(_many(51))}]),
            {},
            "too many conditions",
        ),
        (
            "too deep",
            '[{"conditions": [{"conditions": [{"conditions": [{"field": "a", "value": 1}]}]}]}]',
            {},
            "nested too deeply",
        ),
        (
            "past a set depth",
            '[{"conditions": [{"conditions": [{"field": "a", "value": 1}]}]}]',
            {"max_depth": 1},
            "nested too deeply",
        ),
        (
            "not a condition inside a group",
            '[{"conditions": [{"bad_key": "value"}]}]',
            {},
            "invalid condition structure",
        ),
        (
            "a link type nobody has",
            '[{"linked": {"kind": "task", "type": "likes"}}]',
            {},
            "invalid condition structure",
        ),
        (
            "a join inside a join",
            json.dumps(
                [
                    {
                        "named_in": {
                            "kind": "task",
                            "property_id": 1,
                            "conditions": [_LINKED],
                        }
                    }
                ]
            ),
            {},
            "invalid condition structure",
        ),
        (
            "a join inside a join's group",
            json.dumps(
                [
                    {
                        "linked": {
                            "kind": "task",
                            "type": "part_of",
                            "conditions": [{"conditions": [_LINKED]}],
                        }
                    }
                ]
            ),
            {},
            "holds another",
        ),
        # A join is a level, as a group is.
        (
            "a join too deep",
            json.dumps([{"conditions": [{"conditions": [_LINKED]}]}]),
            {},
            "nested too deeply",
        ),
        # A join counts, and so do its own conditions.
        (
            "too many inside a join",
            json.dumps(
                [
                    {
                        "linked": {
                            "kind": "task",
                            "type": "part_of",
                            "conditions": json.loads(_many(50)),
                        }
                    }
                ]
            ),
            {},
            "too many conditions",
        ),
    ]:
        try:
            parse_conditions(raw, **kwargs)
        except ValueError as exc:
            if problem not in str(exc):
                offenders.append((case, str(exc)))
        else:
            offenders.append((case, "accepted"))
    assert not offenders, offenders


def test_parse_sort_fields():
    assert parse_sort_fields(None) == [] == parse_sort_fields("")
    first, second = parse_sort_fields(
        '[{"field": "date_group", "dir": "desc"}, {"field": "title"}]'
    )
    assert (first.field, first.dir) == ("date_group", SortDir.desc)
    assert (second.field, second.dir) == ("title", SortDir.asc)
    assert (
        len(parse_sort_fields(json.dumps([{"field": f"f{i}"} for i in range(10)])))
        == 10
    )

    offenders = []
    for case, raw, kwargs, problem in [
        (
            "oversized",
            "x" * 10_001,
            {},
            "size limit",
        ),
        (
            "not JSON",
            "{not json}",
            {},
            "not valid JSON",
        ),
        (
            "not an array",
            '{"field": "name"}',
            {},
            "must be a JSON array",
        ),
        (
            "not a sort field",
            '[{"bad_key": "value"}]',
            {},
            "invalid sort field structure",
        ),
        (
            "a direction that is not one",
            '[{"field": "name", "dir": "RANDOM"}]',
            {},
            "invalid sort field structure",
        ),
        (
            "too many",
            json.dumps([{"field": f"f{i}"} for i in range(11)]),
            {},
            "too many sort fields",
        ),
        (
            "past a set count",
            json.dumps([{"field": f"f{i}"} for i in range(3)]),
            {"max_fields": 2},
            "too many sort fields",
        ),
    ]:
        try:
            parse_sort_fields(raw, **kwargs)
        except ValueError as exc:
            if problem not in str(exc):
                offenders.append((case, str(exc)))
        else:
            offenders.append((case, "accepted"))
    assert not offenders, offenders


# ---------------------------------------------------------------------------
# extract_condition_value / iter_leaf_conditions
# ---------------------------------------------------------------------------


def test_extract_condition_value_and_iter_leaf_conditions():
    for conditions, field, expected in [
        (
            [
                C(field="status", value="active"),
                C(field="priority", op=FilterOp.in_, value=["high"]),
            ],
            "priority",
            ["high"],
        ),
        (
            [C(field="name", value="first"), C(field="name", value="second")],
            "name",
            "first",
        ),
        ([C(field="name", value="test")], "missing", None),
        ([], "anything", None),
        # A grouped field doesn't hold for every row, so it is not read as a
        # narrowing of the result set.
        (
            [G(logic="or", conditions=[C(field="project_id", value=7)])],
            "project_id",
            None,
        ),
        (
            [G(conditions=[C(field="a", value=1)]), C(field="project_id", value=7)],
            "project_id",
            7,
        ),
    ]:
        got = extract_condition_value(conditions, field)
        assert got == expected, (conditions, field, got)

    conditions = [
        C(field="a", value=1),
        G(
            logic="or",
            conditions=[C(field="b", value=2), G(conditions=[C(field="c", value=3)])],
        ),
    ]
    assert [c.field for c in iter_leaf_conditions(conditions)] == ["a", "b", "c"]
    assert list(iter_leaf_conditions([])) == []

    # A join's conditions name another kind's fields: read only when asked.
    joined = [
        C(field="a", value=1),
        FilterLinked(
            linked={"kind": "task", "type": "part_of", "conditions": [C(field="b")]}
        ),
    ]
    assert extract_condition_value(joined[::-1], "a") == 1
    assert [c.field for c in iter_leaf_conditions(joined)] == ["a"]
    assert [c.field for c in iter_leaf_conditions(joined, joined=True)] == ["a", "b"]
