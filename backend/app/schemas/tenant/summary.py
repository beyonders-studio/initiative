"""A summary: one thing in full, as its reader may read it.

Every tool answers in the same parts, and each kind's reader fills the ones it
has. The summary widget draws whichever arrive, in one order, and knows nothing
of kinds. Times are epoch milliseconds, as everything a widget reads is: the
sandbox has no clock and no timezone of its own, so the host formats them.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from app.schemas.base import RichTextStr, SanitizedBaseModel

#: What a field or a table's column holds: words, a number, a moment, a day (at
#: UTC midnight), yes or no, or several names (people, tags).
SummaryValueType = Literal["text", "number", "date", "day", "boolean", "names"]

SummaryCell = str | float | bool | None


class SummaryThing(SanitizedBaseModel):
    """What opening the summary, or one of its cards, shows: an item, and on
    a page, the heading to open it at."""

    community_id: int
    kind: str
    id: int
    anchor: str | None = None


class SummaryField(SanitizedBaseModel):
    """One fact about the thing. A field of the tool's own carries ``key``,
    which the widget names in its own words; a property or a plug-in's field
    carries its own name as ``label``."""

    key: str | None = None
    label: str | None = None
    type: SummaryValueType
    value: SummaryCell | list[str] = None
    late: bool = False
    """Whether it is a date the work is past."""


class SummaryText(SanitizedBaseModel):
    """A description, as Markdown, or a page, as the editor's state. Mentions
    are names and references their words by now; ``truncated`` when the page
    went on past what a summary carries."""

    markdown: RichTextStr | None = None
    doc: dict[str, Any] | None = None
    truncated: bool = False


class SummaryCheck(SanitizedBaseModel):
    text: str
    done: bool


class SummaryProgress(SanitizedBaseModel):
    done: int
    total: int


class SummaryCard(SanitizedBaseModel):
    title: str
    chips: list[str] = Field(default_factory=list)
    date: float | None = None
    date_only: bool = False
    late: bool = False
    open: SummaryThing | None = None


class SummaryColumn(SanitizedBaseModel):
    """A board's column: its cards, and how many it holds when it draws
    fewer."""

    label: str
    cards: list[SummaryCard]
    total: int


class SummaryList(SanitizedBaseModel):
    """Things one under another, and how many there are in all, the ones the
    reader cannot open counted too."""

    items: list[SummaryCard]
    total: int


class SummaryTableColumn(SanitizedBaseModel):
    name: str
    type: SummaryValueType


class SummaryTable(SanitizedBaseModel):
    title: str | None = None
    columns: list[SummaryTableColumn]
    rows: list[list[SummaryCell]]
    truncated: bool = False
    """More rows or columns than a table draws."""


class SummaryOption(SanitizedBaseModel):
    label: str
    count: int | None = None
    """``null`` where the reader may not see the counts yet."""


class SummaryAnswer(SanitizedBaseModel):
    """One question of a form or a poll, and how it was answered: a choice's
    options with how many picked each, or how many answered anything else."""

    question: str
    answered: int | None = None
    options: list[SummaryOption] | None = None


class SummaryRead(SanitizedBaseModel):
    thing: SummaryThing
    name: str
    section_missing: bool = False
    """The section the summary names is no longer on the page."""
    sections: list[str] | None = None
    """The sections there are to pick from: a page's top-level headings, in order, or a
    workbook's visible sheets."""
    fields: list[SummaryField] = Field(default_factory=list)
    picture: bool = False
    """The thing is a picture, which the host draws from the file itself."""
    progress: SummaryProgress | None = None
    text: SummaryText | None = None
    checklist: list[SummaryCheck] | None = None
    board: list[SummaryColumn] | None = None
    entries: SummaryList | None = None
    tables: list[SummaryTable] = Field(default_factory=list)
    answers: list[SummaryAnswer] | None = None
