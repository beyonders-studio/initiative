"""What a smart chip shows right now."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import ConfigDict, Field

from app.core.smart_chips import SmartChipAspect, SmartChipKind, SmartChipTone
from app.schemas.base import DocumentedModel

#: Ceiling on one chips request, so the cost of answering one is bounded.
#:
#: The endpoint REFUSES a request carrying more rather than answering part of
#: it, because a partial answer is indistinguishable from a page whose things
#: were all deleted. A longer page asks in several requests instead — see
#: ``REFS_PER_REQUEST`` in the client's ``useSmartChips``, which batches to this
#: number. A request costs a few queries per kind it names, however many it
#: names, so this is set to cover a whole document in one.
MAX_REFS = 500

#: Ceiling on one embeds request. Lower than a chip's: an embed answers with
#: the whole body of what it names, and the editor asks for one at a time.
MAX_EMBEDS = 25

_REFS_DESCRIPTION = (
    "References to read. `task:12` names a thing, `task:12:status` a fact "
    "about it. One that names nothing is ignored."
)


class ReferenceRead(DocumentedModel):
    """The references one page asks about, read together.

    A body rather than a query string: what a page points at is its own
    business, and a URL is rewritten and recorded by whatever it passes
    through.
    """

    refs: list[str] = Field(
        default_factory=list,
        max_length=MAX_REFS,
        description=_REFS_DESCRIPTION
        + " Chips: "
        + ", ".join(kind.value for kind in SmartChipKind),
    )


class EmbedRead(DocumentedModel):
    """The references to show in full, as `kind:id`."""

    refs: list[str] = Field(
        default_factory=list, max_length=MAX_EMBEDS, description=_REFS_DESCRIPTION
    )


class SmartChipState(DocumentedModel):
    """One chip's current reading.

    ``text`` is always set, so a client that understands nothing else can still
    render the chip. ``date`` and ``number`` are sent alongside it where the
    value is one of those, because a date and a number belong in the reader's
    own locale and only the client knows what that is.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    ref: str
    """The ``kind:id:aspect`` this answers."""
    entity_type: str
    """What kind of thing the reference names."""
    aspect: SmartChipAspect | None = None
    """Which fact about it, or absent where this is simply what it is called."""
    text: str
    title: str | None = None
    """What the thing is called now."""
    tone: SmartChipTone
    color: str | None = None
    """A color of the thing's own, such as a task status's."""
    date: datetime | None = None
    number: Decimal | None = None
    writable: bool = False
    """Whether the reader may change it from the chip, such as ticking a task."""


class ReferenceEmbed(DocumentedModel):
    """A reference shown in full — ``![[ ]]`` rather than ``#``.

    The same reference and the same gate as a link; what it adds is what the
    thing says about itself: its description, for the kinds that carry one,
    or its whole body, for the kinds that are prose.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    ref: str
    """The bare ``kind:id`` this answers."""
    entity_type: str
    """What kind of thing it is."""
    title: str
    """What the thing is called right now."""
    description: str | None = None
    """Its description, where the kind has one and it is filled in."""
    body: dict[str, Any] | None = None
    """Its body as the editor stores it (Lexical JSON), for a text document or a wiki
    page with anything written in it."""


class ReferenceEmbedList(DocumentedModel):
    """The embeds that could be read; anything gone or out of reach is absent."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    items: list[ReferenceEmbed]


class SmartChipStateList(DocumentedModel):
    """The chips that could be read.

    A ref that names nothing, or something this caller cannot see, is simply
    absent: the two are the same answer, and the chip falls back to the label
    the file already stored.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    items: list[SmartChipState]
