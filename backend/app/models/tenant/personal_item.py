"""What one member keeps about one item: their last open, a bookmark, a
subscription or an unsubscription, a reminder, the mode they left it in, and
where they put a tool in their own list of it.

One row per ``(user_id, entity_type, entity_id)``, in the item's community's
schema, its initiative resolved through the item it names. ``entity_id`` is a
weak reference, so purging the item purges its rows (``soft_delete``) rather
than a foreign key doing it. A row holds at least one of them: whatever clears
the last one deletes the row (``app.services.tenant.personal_items``).
"""

from collections.abc import Iterable
from datetime import datetime
from enum import Enum

from sqlalchemy import CheckConstraint, Column, DateTime, Float, Index, Text, text
from sqlmodel import Field, SQLModel

from app.core.tools import CONTENT_KINDS, Tool
from app.db.registry_checks import FROM_REGISTRY, listed


class ViewSource(str, Enum):
    """Where an open came from."""

    #: A link, an address, a tab, or moving around inside the app.
    direct = "direct"
    #: A search result or the command palette.
    search = "search"
    #: An entry in an activity feed.
    feed = "feed"


class ItemMode(str, Enum):
    """How a member who can edit an item has it open. Only documents and wiki
    pages take Suggesting; on anything else it reads as Editing."""

    editing = "editing"
    suggesting = "suggesting"
    viewing = "viewing"


#: The kinds whose opens become tabs, and which can be bookmarked: every tool.
TOOL_KINDS: tuple[str, ...] = tuple(t.value for t in Tool)


def _kind_check(kinds: Iterable[str]) -> str:
    return f"entity_type IN ({listed(kinds)})"


def _bookmark_check(tools: Iterable[str]) -> str:
    return f"bookmarked_at IS NULL OR entity_type IN ({listed(tools)})"


def _sort_order_check(tools: Iterable[str]) -> str:
    return f"sort_order IS NULL OR entity_type IN ({listed(tools)})"


_SOURCES = ", ".join(f"'{source.value}'" for source in ViewSource)
_MODES = ", ".join(f"'{mode.value}'" for mode in ItemMode)


class PersonalItem(SQLModel, table=True):
    """One member's own state about one tool, or one thing inside a tool.

    Only that member reaches the row (``PRIVATE_ROW_TABLES``). Opening any
    content kind records a view; only a tool is bookmarked, and only a tool is
    ordered: each tool's list is the reader's to put in an order of their own,
    which its pins in the sidebar follow.
    """

    __tablename__ = "personal_items"
    __table_args__ = (
        CheckConstraint(
            _kind_check(CONTENT_KINDS),
            name="ck_personal_items_entity_type",
            info={FROM_REGISTRY: lambda tools: _kind_check(tools.content_kinds)},
        ),
        CheckConstraint(
            f"view_source IN ({_SOURCES})",
            name="ck_personal_items_view_source",
            info={FROM_REGISTRY: True},
        ),
        CheckConstraint(
            _bookmark_check(TOOL_KINDS),
            name="ck_personal_items_bookmarked_tool",
            info={FROM_REGISTRY: lambda tools: _bookmark_check(t.kind for t in tools)},
        ),
        CheckConstraint(
            _sort_order_check(TOOL_KINDS),
            name="ck_personal_items_sort_order_tool",
            info={
                FROM_REGISTRY: lambda tools: _sort_order_check(t.kind for t in tools)
            },
        ),
        CheckConstraint(
            "(viewed_at IS NULL) = (view_source IS NULL)",
            name="ck_personal_items_view_source_with_view",
        ),
        CheckConstraint(
            "num_nonnulls(viewed_at, bookmarked_at, subscribed_at,"
            " unsubscribed_at, sort_order, remind_at, mode) > 0",
            name="ck_personal_items_holds_something",
        ),
        CheckConstraint(
            "subscribed_at IS NULL OR unsubscribed_at IS NULL",
            name="ck_personal_items_subscribed_or_not",
        ),
        CheckConstraint(f"mode IN ({_MODES})", name="ck_personal_items_mode"),
        CheckConstraint(
            "remind_at IS NULL OR entity_type = 'task'",
            name="ck_personal_items_remind_at_task",
        ),
        CheckConstraint(
            "reminded_at IS NULL OR remind_at IS NOT NULL",
            name="ck_personal_items_reminded_with_reminder",
        ),
        # A purge drops everyone's rows on an item.
        Index("ix_personal_items_entity", "entity_type", "entity_id"),
        # The tabs bar reads a person's newest opens.
        Index("ix_personal_items_user_viewed_at", "user_id", "viewed_at"),
        # The reminder sweep reads the reminders not yet sent.
        Index(
            "ix_personal_items_remind_at",
            "remind_at",
            postgresql_where=text("remind_at IS NOT NULL AND reminded_at IS NULL"),
        ),
    )

    user_id: int = Field(foreign_key="users.id", primary_key=True)
    entity_type: str = Field(sa_column=Column(Text, primary_key=True, nullable=False))
    entity_id: int = Field(primary_key=True)
    #: The last open, and where it came from: a :class:`ViewSource` value.
    viewed_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    view_source: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    bookmarked_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: Subscribed by hand, beyond what making it or being named on it does.
    subscribed_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: Unsubscribed: nothing about it reaches them, whatever ties them to it.
    unsubscribed_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: When to remind the member of this task. A repeating task's next one
    #: takes it at the same distance from its due date
    #: (``task_series.next_reminders``).
    remind_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: When that reminder went out; setting another clears it.
    reminded_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: The mode they last switched it to: an :class:`ItemMode` value. Empty
    #: until they switch it, when their account's setting decides.
    mode: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    #: Where the member put this project in their own list.
    sort_order: float | None = Field(
        default=None, sa_column=Column(Float, nullable=True)
    )
