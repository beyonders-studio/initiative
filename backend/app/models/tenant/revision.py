"""An item's history: what each change to it held before and after.

Written by the change-capture trigger, beside the change log row it writes for
the same change (``app.db.event_capture``). Where the log keeps identifiers and
changed column names for a week, for anyone who can read the item, a revision
keeps the values, for as long as the community's plan keeps history, for
whoever can edit the item.

A revision names the item its change counts for (``item_kind``, ``item_id``),
as ``content_item_of`` resolves it: the changed row itself when it is a tool or
something inside one, else the item it is filed on (an assignee, a property
value, a link). ``source`` and ``source_id`` say which row changed.

``changes`` holds, for an update, ``{column: [old, new]}`` for each changed
column, and nothing otherwise. For a row filed on the item, ``source_row`` is
that row as it stood: after an insert or an update, before a delete. A
revision of one is read by whoever could read that row as it stood
(``initiative_rls.REVISION_READABLE_FN``), so it says nothing its own table
would not.

Like the log, the people and the plug-in are weak references, and so are the
stamped initiative and tool: the scope the change was made in, which the read
policy asks as well as the item's scope now, so an item that moves takes none
of what it said before with it.

A body (a document, a spreadsheet, a whiteboard, a wiki page) is not a column
the trigger can compare: its saves write revisions of their own
(``app.services.tenant.body_history``), each holding in ``body`` the Yjs update
since the body's previous revision, or its whole state where ``whole`` says so.
Merging a body's revisions from its last whole state gives the body as it was.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, ClassVar

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    false,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import deferred
from sqlmodel import Field, SQLModel

from app.core.tools import CONTENT_KINDS
from app.db.registry_checks import FROM_REGISTRY, listed


def _kind_check(kinds: Iterable[str]) -> str:
    return f"item_kind IN ({listed(kinds)})"


#: A body's change. Deferred so a page of history loads none of it; what
#: renders a body asks for it with ``undefer``, and a read through anything
#: that did not raises instead of loading it.
_BODY = Column(LargeBinary, nullable=True)


class Revision(SQLModel, table=True):
    __tablename__ = "revisions"
    __table_args__ = (
        CheckConstraint(
            _kind_check(CONTENT_KINDS),
            name="ck_revisions_item_kind",
            info={FROM_REGISTRY: lambda tools: _kind_check(tools.content_kinds)},
        ),
        # One item's history, newest first.
        Index("ix_revisions_item", "item_kind", "item_id", "id"),
        # The expiry sweep's cut.
        Index("ix_revisions_occurred_at", "occurred_at"),
    )
    __mapper_args__: ClassVar[dict[str, Any]] = {
        "properties": {"body": deferred(_BODY, raiseload=True)}
    }

    id: int | None = Field(
        default=None,
        sa_column=Column(BigInteger, primary_key=True, autoincrement=True),
    )
    #: ``txid_current()`` of the writing transaction, as the log stamps it.
    txn_id: int = Field(sa_column=Column(BigInteger, nullable=False))
    occurred_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    #: The people whose change this is: one for an edit, none for a sweep.
    editors: list[int] = Field(
        default_factory=list,
        sa_column=Column(ARRAY(Integer), nullable=False, server_default="{}"),
    )
    #: The installed plug-in whose request wrote it.
    install_id: int | None = Field(
        default=None, sa_column=Column(Integer, nullable=True)
    )

    item_kind: str = Field(sa_column=Column(Text, nullable=False))
    item_id: int = Field(sa_column=Column(Integer, nullable=False))
    #: The table the changed row is in, and its id where it has one of its own.
    source: str = Field(sa_column=Column(String(63), nullable=False))
    source_id: int | None = Field(
        default=None, sa_column=Column(BigInteger, nullable=True)
    )
    action: str = Field(sa_column=Column(String(16), nullable=False))
    changes: dict[str, Any] | None = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    #: A row filed on the item, as it stood; ``None`` for the item's own row.
    source_row: dict[str, Any] | None = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )

    #: The scope the change was made in, stamped as the log stamps it.
    initiative_id: int | None = Field(
        default=None, sa_column=Column(Integer, nullable=True)
    )
    dac_tool: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    dac_id: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))

    #: A named version's name, set by an editor on the version's last revision.
    name: str | None = Field(default=None, sa_column=Column(Text, nullable=True))

    #: For a body saved: the Yjs update since the body's previous revision.
    body: bytes | None = Field(default=None, sa_column=_BODY)
    #: Whether ``body`` is the body's whole state rather than an update: the
    #: first one kept, one after the item moved, and one where the updates
    #: since the last whole state add up to more than the state.
    whole: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=false()),
    )
