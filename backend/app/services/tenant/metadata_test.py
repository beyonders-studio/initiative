"""The property value validator, the property-filter parser and compiler."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from app.models.tenant.metadata import MetadataDefinition, MetadataType
from app.schemas.query import FilterOp
from app.services.tenant.metadata import (
    _validate_value_for_type,
    build_property_filter_clauses,
    parse_property_filters,
)

_OPTIONS = [{"value": "a", "label": "A"}, {"value": "b", "label": "B"}]


def _make_definition(type: MetadataType) -> MetadataDefinition:
    """Build a non-persisted MetadataDefinition for pure-function tests."""
    defn = MetadataDefinition(initiative_id=1, name="Prop", type=type)
    if type in (MetadataType.select, MetadataType.multi_select):
        defn.options = _OPTIONS
    return defn


def test_a_value_is_stored_in_its_types_column_and_a_wrong_shape_is_refused():
    for prop_type, value, column, stored in [
        (MetadataType.number, 10, "value_number", Decimal(10)),
        (MetadataType.checkbox, True, "value_boolean", True),
        (
            MetadataType.datetime,
            "2026-04-22T10:00:00+00:00",
            "value_datetime",
            datetime(2026, 4, 22, 10, tzinfo=UTC),
        ),
        (MetadataType.url, "http://e.com/p?q=1", "value_text", "http://e.com/p?q=1"),
        (MetadataType.select, "a", "value_text", "a"),
        (MetadataType.multi_select, ["a", "b", "a"], "value_json", ["a", "b"]),
        # A person value is the person's id; who may be named is asked of the
        # whole set by ``named_people``.
        (MetadataType.user_reference, 7, "value_user_id", 7),
    ]:
        cols = _validate_value_for_type(_make_definition(prop_type), value)
        assert cols[column] == stored, (prop_type, value)
        if column != "value_number":
            assert cols["value_number"] is None, (prop_type, value)

    # A property can sit on a row with no value, which "is empty" matches.
    for prop_type, empty in [
        (MetadataType.text, None),
        (MetadataType.text, ""),
        (MetadataType.text, "   "),
        (MetadataType.url, None),
        (MetadataType.url, ""),
        (MetadataType.multi_select, None),
        (MetadataType.multi_select, []),
    ]:
        cols = _validate_value_for_type(_make_definition(prop_type), empty)
        for column in (
            "value_text",
            "value_number",
            "value_boolean",
            "value_user_id",
            "value_json",
        ):
            assert cols[column] is None, (prop_type, empty, column)

    # A value the column cannot hold is refused rather than stored coerced.
    # The shapes a request refuses for every type are held in
    # ``properties_surface_test``; these are the ones only this reads.
    for prop_type, bad in [
        # Strict: no string or integer coercion into a bool.
        *((MetadataType.checkbox, v) for v in ("true", "false", 1, 0, "x")),
        (MetadataType.datetime, "notadatetime"),
        (MetadataType.url, "ftp://example.com"),
        # A user reference is an id, not the string form of one, nor a bool.
        (MetadataType.user_reference, "1"),
        (MetadataType.user_reference, True),
    ]:
        with pytest.raises(HTTPException) as exc_info:
            _validate_value_for_type(_make_definition(prop_type), bad)
        assert exc_info.value.status_code == 400, (prop_type, bad)


def test_property_filters_parse_and_malformed_ones_are_refused():
    for raw, parsed in [
        (None, []),
        ("", []),
        ('[{"property_id": 5, "op": "eq", "value": "x"}]', [(5, FilterOp.eq, "x")]),
        # ``op`` defaults to ``eq``; an is_null filter's value to "is empty".
        ('[{"property_id": 1, "value": "x"}]', [(1, FilterOp.eq, "x")]),
        ('[{"property_id": 1, "op": "is_null"}]', [(1, FilterOp.is_null, True)]),
        (
            '[{"property_id": 1, "op": "is_null", "value": false}]',
            [(1, FilterOp.is_null, False)],
        ),
    ]:
        got = [(f.property_id, f.op, f.value) for f in parse_property_filters(raw)]
        assert got == parsed, raw

    # Unreadable JSON and too many predicates are held through a request in
    # ``properties_surface_test``.
    for raw, match in [
        ('[{"op": "eq", "value": "x"}]', None),
        ('[{"property_id": 1, "op": "weird", "value": "x"}]', None),
        ('[{"property_id": 1, "op": "is_null", "value": "yes"}]', "must be a boolean"),
        ('[{"property_id": 1, "op": "is_null", "value": 1}]', "must be a boolean"),
    ]:
        with pytest.raises(ValueError, match=match):
            parse_property_filters(raw)


def _sql(clause) -> str:
    return str(
        clause.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


def test_a_filter_on_a_property_not_loaded_matches_nothing():
    """Not loaded is not there, or not shown to the reader: either way a
    clause no row satisfies, kept beside the others rather than dropped."""
    known = _make_definition(MetadataType.text)
    known.id = 1
    for raw in (
        '[{"property_id": 9, "op": "eq", "value": "x"}]',
        '[{"property_id": 9, "op": "is_null"}]',
        '[{"property_id": 9, "op": "is_null", "value": false}]',
    ):
        parsed = parse_property_filters(raw) + parse_property_filters(
            '[{"property_id": 1, "op": "eq", "value": "x"}]'
        )

        clauses = build_property_filter_clauses("task", parsed, {1: known})

        assert len(clauses) == 2, raw
        assert _sql(clauses[0]) == "CAST(NULL AS BOOLEAN)", raw
        assert "property_id = 1" in _sql(clauses[1]), raw
