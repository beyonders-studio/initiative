"""The tools an initiative pins to its sidebar, each beneath its own tool's row.

One row per pinned tool, named by kind and id (``entity_type``,
``entity_id``): any tool, built in or a tool plug-in's, in the initiative the
row names. A tool is pinned at most once, since it lives in one initiative.

What is pinned is the initiative's, the same for everyone in it: its managers
pin and unpin, and a new tool is pinned as it is made where the initiative's
auto-pin for its kind is on (``app.db.pins``). The order is each reader's own,
the order they keep the tool's list in (``personal_items.sort_order``). A row reads as
absent to whoever cannot read the tool it names, so a pin shows nothing more
than the tool itself would (``app.db.initiative_rls``).

``entity_id`` is a weak reference: purging the tool purges its pin
(``soft_delete``), and moving the tool to another initiative unpins it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlmodel import Field, SQLModel

from app.core.tools import Tool
from app.db.registry_checks import FROM_REGISTRY, listed

if TYPE_CHECKING:
    from app.core.tool_set import ToolSet


def _kind_rule(tools: ToolSet | None) -> str:
    """Which kinds a pin may name in a community with ``tools``: every tool,
    the built-in ones and each installed tool plug-in's."""
    kinds = (t.value for t in Tool) if tools is None else (t.kind for t in tools)
    return f"entity_type IN ({listed(kinds)})"


class InitiativePin(SQLModel, table=True):
    """One tool pinned to its initiative's sidebar."""

    __tablename__ = "initiative_pins"
    __table_args__ = (
        CheckConstraint(
            _kind_rule(None),
            name="ck_initiative_pins_entity_type",
            info={FROM_REGISTRY: _kind_rule},
        ),
        UniqueConstraint("entity_type", "entity_id", name="uq_initiative_pins_entity"),
        # The sidebar reads each initiative's pins.
        Index("ix_initiative_pins_initiative_id", "initiative_id"),
    )

    id: int | None = Field(default=None, primary_key=True)
    initiative_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("initiatives.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    #: The tool's kind: a :class:`Tool` value, or a tool plug-in's kind.
    entity_type: str = Field(sa_column=Column(Text, nullable=False))
    entity_id: int = Field(sa_column=Column(Integer, nullable=False))
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(
            DateTime(timezone=True), nullable=False, server_default=func.now()
        ),
    )
