"""AI Generation request and response schemas."""

import string
from datetime import datetime
from enum import Enum

from pydantic import ConfigDict, Field, model_validator

from app.schemas.base import RawTextStr, SanitizedBaseModel


class _WrittenFromComments(SanitizedBaseModel):
    """How many of the task's comments a suggestion was written from: the
    newest, as many as fit. Fewer than ``comments_total`` when some did not."""

    comments_read: int
    comments_total: int


class GenerateChecklistResponse(_WrittenFromComments):
    """Suggested checklist lines, as text — the caller decides which to keep."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    items: list[str]


class GenerateDescriptionResponse(_WrittenFromComments):
    """A description for the reader to start from."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    description: RawTextStr


class AIStreamCut(SanitizedBaseModel):
    """How much of what was asked about was read: ``percent`` of it, from its
    start (a document) or from the top of its order (a catch-up)."""

    percent: int


class AIStreamEvent(SanitizedBaseModel):
    """One line of an answer streamed as it is written. Exactly one field is
    set: ``since`` first on a catch-up, where the changes it read start;
    ``cut`` next, when only part of what was asked about fit; ``text``, the
    next piece of the answer; or ``error``, the code it ended on. A catch-up
    with nothing to read ends after ``since``."""

    since: datetime | None = None
    cut: AIStreamCut | None = None
    text: RawTextStr | None = None
    error: str | None = None


#: What a language tag is written with.
_LANGUAGE_TAG_CHARS = frozenset(string.ascii_letters + string.digits + "-")


class AIWriteAction(str, Enum):
    """What writing help is asked to do with a selection."""

    rewrite = "rewrite"
    shorten = "shorten"
    #: Spelling, grammar and punctuation, and nothing else.
    fix = "fix"
    #: Into ``language``.
    translate = "translate"
    #: Write on from the text before the cursor; there is no selection.
    continue_ = "continue"


class AIWriteRequest(SanitizedBaseModel):
    """Writing help for a selection in a document, with the text either side
    of it. Only this text is read; nothing is looked up."""

    action: AIWriteAction
    text: RawTextStr = Field(default="", max_length=100_000)
    """The selection, as markdown. Empty to continue writing."""
    before: RawTextStr = Field(default="", max_length=100_000)
    """The text before the selection, nearest last."""
    after: RawTextStr = Field(default="", max_length=100_000)
    """The text after the selection."""
    language: str | None = Field(default=None, max_length=35)
    """The language to translate into, as a language tag (``de``, ``pt-BR``)."""
    initiative_id: int | None = Field(default=None, gt=0)
    """The initiative the document is in, which AI has to reach; ``null`` for the
    community's own."""

    @model_validator(mode="after")
    def _says_what_to_work_on(self) -> AIWriteRequest:
        if self.action is AIWriteAction.translate and not self.language:
            raise ValueError("translate needs a language")
        if self.language and not set(self.language) <= _LANGUAGE_TAG_CHARS:
            raise ValueError("language is a language tag")
        if self.action is not AIWriteAction.continue_ and not self.text.strip():
            raise ValueError("needs a selection")
        return self


class AIQueryRequest(SanitizedBaseModel):
    """A dashboard widget's statement to write from what it should show. This
    text is sent with the shape of the community's datasets, their names and
    fields; no row is read."""

    request: RawTextStr = Field(min_length=1, max_length=2000)
    """What the widget should show, in the member's words."""
    sql: RawTextStr = Field(default="", max_length=20_000)
    """The statement the widget holds now, to change rather than start over."""
    widget_type: str | None = Field(default=None, max_length=100)
    """The widget it is for, whose shape says which columns to return."""
    initiative_id: int | None = Field(default=None, gt=0)
    """The dashboard's initiative, as ``/query/describe`` takes it."""


class AIQueryResponse(SanitizedBaseModel):
    """The statement for the widget: one the query surface accepts, or the
    last one written when none was, for the editor to say what to change."""

    sql: RawTextStr
