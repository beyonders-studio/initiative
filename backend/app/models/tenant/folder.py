from datetime import UTC, datetime

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    UniqueConstraint,
)
from sqlmodel import Field, SQLModel

from app.models.tenant._mixins import CreatedByMixin, SoftDeleteMixin


class Folder(CreatedByMixin, SoftDeleteMixin, table=True):
    """A folder in an initiative's Files, at the top or inside another.

    A folder has no sharing of its own. The database shows its row to every
    member who has Files; which folders a person is shown, by the files in
    them, is ``app.services.tenant.folders.visible_ids``'s to say, and every
    read of a folder asks it.
    """

    __tablename__ = "folders"
    __table_args__ = (
        UniqueConstraint("id", "initiative_id", name="uq_folders_id_initiative"),
        ForeignKeyConstraint(
            ["parent_id", "initiative_id"],
            ["folders.id", "folders.initiative_id"],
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


class FolderFile(SQLModel, table=True):
    """The folder a file is in: one row per file, and none for a file in no
    folder. The two keys hold the folder and the file to one initiative.

    Kept beside the file rather than on it, so that filing a file is no edit
    of it: deleting a folder moves out files its deleter may not change.
    """

    __tablename__ = "folder_files"
    __table_args__ = (
        ForeignKeyConstraint(
            ["folder_id", "initiative_id"],
            ["folders.id", "folders.initiative_id"],
            ondelete="CASCADE",
            name="fk_folder_files_folder",
        ),
        ForeignKeyConstraint(
            ["file_id", "initiative_id"],
            ["files.id", "files.initiative_id"],
            ondelete="CASCADE",
            name="fk_folder_files_file",
        ),
        Index("ix_folder_files_initiative_id", "initiative_id"),
    )

    file_id: int = Field(primary_key=True)
    folder_id: int = Field(nullable=False, index=True)
    initiative_id: int = Field(nullable=False)
