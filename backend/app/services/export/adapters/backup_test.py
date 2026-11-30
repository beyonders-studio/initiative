"""Unit tests for the aggregate export's selector validation and sections."""

from typing import Any

import pytest

from app.core.messages import ExportMessages
from app.services.export.adapters.backup import _SECTIONS, _validate_params
from app.services.export.engine import ExportError


def _report(formats: dict[str, Any]) -> dict[str, Any]:
    return {"mode": "report", "formats": formats}


@pytest.mark.parametrize(
    "formats",
    [
        {"project": "pdf"},
        {"project": "xlsx"},
        {"calendar": "json"},
        {"contact": "csv"},
        {"form": "xlsx"},
        {"file": {"lexical": "docx", "sheet": "csv"}},
    ],
)
def test_report_formats_a_section_offers_are_accepted(formats):
    _validate_params(_report(formats), _SECTIONS)


@pytest.mark.parametrize(
    "formats",
    [
        # The envelope is what a report falls back to, not a choice for these.
        {"project": "json"},
        {"dashboard": "json"},
        {"form": "json"},
        # Tools with no report shape are left out of reports entirely.
        {"post": "json"},
        {"wiki": "pdf"},
        # A file's choices are per type, and only for the two with any.
        {"file": "pdf"},
        {"file": {"excalidraw": "json"}},
        {"file": {"url": "md"}},
        {"file": {"lexical": "csv"}},
        {"not_a_tool": "pdf"},
        # A format that is not a string is refused rather than looked up.
        {"contact": {"md": True}},
    ],
)
def test_report_formats_a_section_does_not_offer_are_refused(formats):
    with pytest.raises(ExportError) as exc:
        _validate_params(_report(formats), _SECTIONS)
    assert exc.value.code == ExportMessages.EXPORT_INVALID_FORMAT


def test_report_formats_are_formats_the_tools_adapter_renders():
    for section in _SECTIONS:
        spec = section.tool.spec
        offered = set(spec.report_formats).union(*spec.type_report_formats.values())
        assert offered <= set(section.adapter.formats), section.key
