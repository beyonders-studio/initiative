"""The stream registry, and the blueprints that must agree with it."""

from __future__ import annotations

import pytest
from limits import parse

from app.blueprints.intake import (
    CATEGORY_FIELD,
    RELEASE_FIELD,
    REQUESTER_REPLIED,
    SHIPPED_STATUS,
    WAITING_ON_REQUESTER,
    blueprint_for,
)
from app.core.intake import (
    CASE_FIELD_TYPES,
    STREAM_FIELDS,
    CaseField,
    Conversation,
    IntakeStream,
    meta,
)
from app.models.tenant.metadata import MetadataType
from app.models.tenant.task import TaskStatusCategory

pytestmark = pytest.mark.always


def test_case_fields_name_property_types_and_tracker_key_is_security_alone():
    """Which fields exist at all is a row in ``core/registry_coverage_test.py``;
    this is the type each one declares. The tracker key names a finding in the
    private repository, which only security gets."""
    for field, declared in CASE_FIELD_TYPES.items():
        assert MetadataType(declared), field

    carrying = {
        s for s, fields in STREAM_FIELDS.items() if CaseField.tracker_key in fields
    }
    assert carrying == {IntakeStream.security}


def test_every_streams_blueprint_agrees_with_the_registry():
    """For each stream, the blueprint:

    - defines exactly the stream's case fields, which the writer fills by name,
      as the initiative's properties (a project's own fields are not);
    - has project fields only for Ideas, whose binding names its category and
      release fields and its shipped status;
    - can open and close a case (a status set with no ``done`` could never
      record a closure);
    - seeds one task explaining the project;
    - sets up waiting on the requester, and the status their answer moves a
      case to, exactly when the stream holds a conversation;

    and the stream states a filing pace the limiter can parse, rather than
    erroring on the first filing."""
    offenders = []
    for stream in IntakeStream:
        declared = meta(stream)
        envelope = blueprint_for(stream)
        statuses = envelope.task_statuses
        names = {status.name for status in statuses}

        defined = {
            definition.name: definition.type
            for definition in envelope.property_definitions
            if not definition.project
        }
        expected = {
            field.value: MetadataType(CASE_FIELD_TYPES[field])
            for field in STREAM_FIELDS[stream]
        }
        if defined != expected:
            offenders.append((stream, "case fields", defined, expected))

        own = {
            definition.name: definition.type
            for definition in envelope.property_definitions
            if definition.project
        }
        if stream is IntakeStream.ideas:
            shipped = [s for s in statuses if s.name == SHIPPED_STATUS]
            if (
                own
                != {
                    CATEGORY_FIELD: MetadataType.select,
                    RELEASE_FIELD: MetadataType.text,
                }
                or [s.category for s in shipped] != [TaskStatusCategory.done]
                or not any(
                    s.category == TaskStatusCategory.in_progress for s in statuses
                )
            ):
                offenders.append((stream, "ideas binding", own))
        elif own:
            offenders.append((stream, "project fields", own))

        if (
            not declared.blueprint.endswith(".json")
            or not envelope.project.name
            or TaskStatusCategory.done not in {s.category for s in statuses}
            or sum(1 for s in statuses if s.is_default) != 1
        ):
            offenders.append((stream, "open and close"))

        if (
            len(envelope.tasks) != 1
            or not envelope.tasks[0].description
            or envelope.tasks[0].status_name not in names
        ):
            offenders.append((stream, "seed task"))

        holds = {WAITING_ON_REQUESTER, REQUESTER_REPLIED} <= names
        if holds is not (declared.conversation is not Conversation.none):
            offenders.append((stream, "conversation statuses"))

        if parse(declared.filing_rate).amount <= 0 or (
            declared.max_open_per_filer is not None and declared.max_open_per_filer <= 0
        ):
            offenders.append((stream, "pace"))
    assert not offenders, offenders
