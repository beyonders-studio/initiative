from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, ConfigDict, Field

from app.core.tools import FOLDER_TOOLS, Tool
from app.schemas.base import SanitizedBaseModel, TitleStr
from app.schemas.kinds import BULK_IDS_MAX
from app.schemas.tenant.archive import ToolCan
from app.schemas.tenant.property import PropertiesOnCreate
from app.schemas.tenant.tool import ToolSummaryBase


def _has_folders(tool: Tool) -> Tool:
    if tool not in FOLDER_TOOLS:
        raise ValueError(f"{tool.value} has no folders")
    return tool


#: A tool that has folders.
FolderTool = Annotated[Tool, AfterValidator(_has_folders)]


class FolderOnCreate(PropertiesOnCreate):
    """What a create takes for a tool that has folders."""

    folder_id: int | None = None
    """The folder to make it in, one of its tool's in the initiative; left out,
    none."""


class FolderSummaryBase[CanT: ToolCan](ToolSummaryBase[CanT]):
    """What a tool's summary reports where the tool has folders."""

    folder_id: int | None = None
    """The folder it is in; ``null`` in none."""


class FolderCreate(SanitizedBaseModel):
    """A new folder for one of an initiative's tools."""

    initiative_id: int
    tool: FolderTool
    """The tool whose folder it is: any but calendars and posts."""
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
    """A folder. One is in at most one other, and what a tool lists in at most
    one."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    initiative_id: int
    tool: Tool
    """The tool it holds things of."""
    parent_id: int | None = None
    """The folder it is in; ``null`` at the top."""
    name: str
    created_at: datetime
    updated_at: datetime


class FolderItemsMove(SanitizedBaseModel):
    """What to put in a folder, or in none: every one of them, or none when
    any one may not be moved."""

    tool: FolderTool
    """The tool they are in."""
    item_ids: list[int] = Field(min_length=1, max_length=BULK_IDS_MAX)
    """Their ids, all in one initiative."""
    folder_id: int | None
    """The folder they go in; ``null`` takes them out of the one they are in."""
