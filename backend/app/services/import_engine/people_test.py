"""Finding the people an envelope names in its user-type property values."""

from app.services.import_engine.people import user_reference_handles


def _value(handle, property_type="user_reference"):
    return {
        "property_name": "Reporter",
        "property_type": property_type,
        "value_handle": handle,
    }


def test_user_values_are_found_at_any_depth_once_each():
    """A task's properties sit two levels down, a file's one, an event's
    two again; the walk does not care which."""
    envelope = {
        "properties": [_value("Robin")],
        "tasks": [{"property_values": [_value("Sam"), _value("Robin")]}],
        "events": [{"properties": [_value("Ash")]}],
    }
    assert user_reference_handles(envelope) == ["Robin", "Sam", "Ash"]

    # One person spelled two ways is one person.
    assert user_reference_handles([_value("Robin"), _value("  robin ")]) == ["Robin"]

    # What names nobody is ignored.
    for value in (
        _value(None),
        _value(""),
        _value("   "),
        _value(42),
        # Any other type's value_handle is not a person.
        _value("Robin", property_type="text"),
    ):
        assert user_reference_handles({"properties": [value]}) == [], value
