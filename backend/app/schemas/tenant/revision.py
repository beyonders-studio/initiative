"""An item's history, as its editors read it."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import ConfigDict, Field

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
    #: ``created``, ``updated`` or ``deleted``: what happened to that row.
    action: str
    changes: dict[str, Any] | None = None
    source_row: dict[str, Any] | None = None
    #: A named version's name.
    name: str | None = None


class RevisionPage(SanitizedBaseModel):
    """A page of an item's history, newest first. Ask for the next with
    ``before`` set to the last one's id."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    items: list[RevisionRead]
    has_next: bool


class RevisionNameUpdate(SanitizedBaseModel):
    """Name a version, or clear its name with ``null``."""

    name: TitleStr | None = Field(
        default=None, min_length=1, max_length=VERSION_NAME_MAX_LENGTH
    )
