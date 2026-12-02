"""An item's history, as its editors read it."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import ConfigDict, Field, model_validator

from app.schemas.base import SanitizedBaseModel, TitleStr

#: The longest name a version takes.
VERSION_NAME_MAX_LENGTH = 120


class RevisionRead(SanitizedBaseModel):
    """One change to an item: who made it, when, and what it held before and
    after.

    ``changes`` is ``{column: [old, new]}`` for an update, and nothing
    otherwise. For a row filed on the item (``source`` names its table: an
    assignee, a link, a property value, a version), ``source_row`` is that row
    as it stood, after an insert or an update and before a delete. Only
    columns the table still has are listed.
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    occurred_at: datetime
    #: The people whose change it is: one for an edit, none for a sweep.
    editors: list[int]
    #: The installed plug-in whose request made it.
    install_id: int | None = None
    #: The table the changed row is in, and that row's id where it has one.
    source: str
    source_id: int | None = None
    #: What happened to that row: ``created``, ``updated`` or ``deleted``; or,
    #: for the item itself, ``trashed``, ``restored``, ``archived``,
    #: ``unarchived``, ``published`` or ``unpublished``, whose columns
    #: ``changes`` leaves out; or ``edited`` for a save of its body, which
    #: reads back whole (``GET /history/{kind}/{id}/{revision}/body``).
    action: str
    changes: dict[str, Any] | None = None
    source_row: dict[str, Any] | None = None
    #: A named version's name.
    name: str | None = None


class RevisionPage(SanitizedBaseModel):
    """A page of an item's history, newest first. Ask for the next with
    ``before`` set to ``next_before``, which is ``None`` at the end."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    items: list[RevisionRead]
    #: Where the next page starts. Not the last item's id: a revision whose
    #: every change names a column the item no longer has is passed over,
    #: and a page can hold nothing else.
    next_before: int | None = None


class ChangeSummaryRequest(SanitizedBaseModel):
    """The two versions of a body a summary of its changes compares: from
    ``since``, one of its body's revisions, to ``until``, a later one, or to
    the body as it is now."""

    since: int = Field(ge=1)
    until: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _in_order(self) -> ChangeSummaryRequest:
        if self.until is not None and self.until <= self.since:
            raise ValueError("until must come after since")
        return self


class RevisionBody(SanitizedBaseModel):
    """An item's body as it was at one of its revisions, in the shape the
    item's own read gives it."""

    content: dict[str, Any]


class CellChange(SanitizedBaseModel):
    """A revision of a spreadsheet that changed one of its cells, and what the
    cell held after it: ``null`` for an empty cell."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    occurred_at: datetime
    editors: list[int]
    install_id: int | None = None
    value: str | int | float | bool | None = None


class RevisionNameUpdate(SanitizedBaseModel):
    """Name a version, or clear its name with ``null``."""

    name: TitleStr | None = Field(
        default=None, min_length=1, max_length=VERSION_NAME_MAX_LENGTH
    )
