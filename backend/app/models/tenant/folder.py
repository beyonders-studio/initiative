from datetime import UTC, datetime

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    select,
)
from sqlalchemy.orm import column_property
from sqlmodel import Field, SQLModel

from app.core.tools import FOLDER_TOOLS, Tool
from app.models.tenant._mixins import CreatedByMixin, SoftDeleteMixin

#: As the database holds a tool to one that has folders.
_TOOLS = ", ".join(f"'{tool.value}'" for tool in FOLDER_TOOLS)


class Folder(CreatedByMixin, SoftDeleteMixin, table=True):
    """A folder of one tool in an initiative, at the top or inside another.

    A folder has no sharing of its own. The database shows its row to every
    member who has the tool; which folders a person is shown, by what is in
    them, is ``app.services.tenant.folders.visible_ids``'s to say, and every
    read of a folder asks it.
    """

    __tablename__ = "folders"
    __table_args__ = (
        CheckConstraint(f"tool IN ({_TOOLS})", name="ck_folders_tool"),
        # What is in a folder, a folder included, is of its tool and initiative.
        UniqueConstraint("id", "tool", "initiative_id", name="uq_folders_place"),
        ForeignKeyConstraint(
            ["parent_id", "tool", "initiative_id"],
            ["folders.id", "folders.tool", "folders.initiative_id"],
            ondelete="CASCADE",
            name="fk_folders_parent",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    initiative_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("initiatives.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    tool: Tool = Field(sa_column=Column(String(length=32), nullable=False))
    parent_id: int | None = Field(default=None, index=True)
    name: str = Field(nullable=False, max_length=255)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class FolderItem(SQLModel, table=True):
    """The folder a tool's row is in. The row is the key, so it is in one
    folder at most; one in none has no row here. Named by ``(tool, item_id)``,
    as a tag's link names what it is on.

    Kept beside the row rather than on it, for two reasons. Every member who
    has the tool reads it, so a folder of things its reader can't open is told
    apart from an empty one. And filing a thing is no edit of it: deleting a
    folder moves out things its deleter may not change.
    """

    __tablename__ = "folder_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["folder_id", "tool", "initiative_id"],
            ["folders.id", "folders.tool", "folders.initiative_id"],
            ondelete="CASCADE",
            name="fk_folder_items_folder",
        ),
        Index("ix_folder_items_initiative_id", "initiative_id"),
    )

    tool: Tool = Field(sa_column=Column(String(length=32), primary_key=True))
    item_id: int = Field(primary_key=True)
    folder_id: int = Field(nullable=False, index=True)
    initiative_id: int = Field(nullable=False)


def attach_folder(model: type[SQLModel], tool: Tool) -> None:
    """Map ``folder_id`` on a tool's model: the folder the row is in, read in
    the same SELECT. Deferred, so a load that does not serialize the row pays
    nothing."""
    placed = FolderItem.__table__  # type: ignore[attr-defined]
    rows = model.__table__  # type: ignore[attr-defined]
    model.__mapper__.add_property(  # type: ignore[attr-defined]
        "folder_id",
        column_property(
            select(placed.c.folder_id)
            .where(placed.c.tool == tool.value, placed.c.item_id == rows.c.id)
            .correlate(rows)
            .scalar_subquery(),
            deferred=True,
            raiseload=True,
        ),
    )
