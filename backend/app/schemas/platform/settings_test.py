import pytest
from pydantic import ValidationError

from app.schemas.platform.settings import PushSettingsUpdate


def test_push_settings_take_a_service_account_object_or_clear_it():
    """Anything but a JSON object is refused."""
    for value in ('{"type": "service_account"}', None, ""):
        payload = PushSettingsUpdate(service_account_json=value)
        assert payload.service_account_json == value, value
    for value in ("not json", '["a list"]', '"a string"'):
        with pytest.raises(ValidationError):
            PushSettingsUpdate(service_account_json=value)
