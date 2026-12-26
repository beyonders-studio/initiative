from __future__ import annotations

from datetime import datetime

from pydantic import ConfigDict, Field

from app.schemas.base import SanitizedBaseModel, TitleStr
from app.schemas.kinds import BULK_IDS_MAX


class FolderCreate(SanitizedBaseModel):
    """A new folder in an initiative's Files."""

    initiative_id: int
    name: TitleStr = Field(min_length=1, max_length=255)
    """Not one a folder beside it has, whatever its case."""
    parent_id: int | None = None
    """The folder it goes in; left out, the top."""


class FolderUpdate(SanitizedBaseModel):
    name: TitleStr | None = Field(default=None, min_length=1, max_length=255)
    parent_id: int | None = None
    """The folder to move it into; ``null`` moves it to the top. One moved
    beside a folder of the same name is numbered: ``Photos (1)``."""


class FolderRead(SanitizedBaseModel):
    """A folder. One is in at most one other, and a file in at most one."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    initiative_id: int
    parent_id: int | None = None
    """The folder it is in; ``null`` at the top."""
    name: str
    created_at: datetime
    updated_at: datetime


class FolderFilesMove(SanitizedBaseModel):
    """Files to put in a folder, or in none: every one of them, or none when
    any one may not be moved."""

    file_ids: list[int] = Field(min_length=1, max_length=BULK_IDS_MAX)
    """The files, all in one initiative."""
    folder_id: int | None
    """The folder they go in; ``null`` takes them out of the one they are in."""
