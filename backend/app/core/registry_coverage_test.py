"""Every hand-written table that has to span a vocabulary, in one place.

Each row pairs a registry somebody maintains by hand with the canonical source
it answers for — an enum, or the list that declares the vocabulary. A member
added to the source without a matching entry in the table fails, naming the
row, which is all these assertions are for.

A table the source *generates* is not a row here: comparing a comprehension to
what it was built from passes whatever anybody does. Assertions that are not a
plain set equality — a subset, a per-entry shape check — stay beside the surface
they describe.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.api.resource_access import RESOURCE_ACCESS
from app.core.intake import (
    CASE_FIELD_TYPES,
    STREAM_FIELDS,
    STREAMS,
    CaseField,
    IntakeStream,
)
from app.core.moderation import PLATFORM_TARGET_RELATION, PlatformReportTarget
from app.core.reactions import ReactionTarget
from app.core.tools import Tool
from app.services.marketplace.definitions import KIND_AUDIENCE, LISTING_KINDS
from app.services.tenant.reactions import TARGET_RESOLVERS

pytestmark = pytest.mark.always


#: (what it is, the hand-written table, the canonical source it answers for)
REGISTRIES: list[tuple[str, Any, Any]] = [
    (
        "every tool is reachable through the resource-access registry",
        RESOURCE_ACCESS,
        Tool,
    ),
    ("every intake stream says what feeds it", STREAMS, IntakeStream),
    (
        "every intake stream declares the fields its cases carry",
        STREAM_FIELDS,
        IntakeStream,
    ),
    ("every case field has a property type", CASE_FIELD_TYPES, CaseField),
    (
        "every platform report target names a relation",
        PLATFORM_TARGET_RELATION,
        PlatformReportTarget,
    ),
    ("every reactable kind has a resolver", TARGET_RESOLVERS, ReactionTarget),
    ("every listing kind says who it installs to", KIND_AUDIENCE, LISTING_KINDS),
]


def test_every_registry_covers_the_vocabulary_it_answers_for() -> None:
    uncovered = [
        (what, set(registry) ^ set(canonical))
        for what, registry, canonical in REGISTRIES
        if set(registry) != set(canonical)
    ]
    assert not uncovered, uncovered
