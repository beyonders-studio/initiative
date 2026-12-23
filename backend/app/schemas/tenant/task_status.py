from pydantic import ConfigDict, Field

from app.models.tenant.task import TaskStatusCategory
from app.schemas.base import SanitizedBaseModel
from app.schemas.color import RequiredColorStr


class TaskStatusBase(SanitizedBaseModel):
    name: str = Field(min_length=1, max_length=100)
    category: TaskStatusCategory
    """Where it stands in the work, from backlog to done."""
    position: int = Field(ge=0)
    is_default: bool = False
    """Whether new tasks start in it."""
    color: str = Field(min_length=3, max_length=9)
    icon: str = Field(min_length=1, max_length=64)
    """Its icon's name."""


class TaskStatusCreate(SanitizedBaseModel):
    name: str = Field(min_length=1, max_length=100)
    category: TaskStatusCategory
    position: int | None = Field(default=None, ge=0)
    is_default: bool = False
    color: RequiredColorStr | None = Field(default=None, min_length=3, max_length=9)
    icon: str | None = Field(default=None, min_length=1, max_length=64)


class TaskStatusUpdate(SanitizedBaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    category: TaskStatusCategory | None = None
    position: int | None = Field(default=None, ge=0)
    is_default: bool | None = None
    color: RequiredColorStr | None = Field(default=None, min_length=3, max_length=9)
    icon: str | None = Field(default=None, min_length=1, max_length=64)


class TaskStatusRead(TaskStatusBase):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    project_id: int


class TaskStatusDeleteRequest(SanitizedBaseModel):
    fallback_status_id: int | None = None


class TaskStatusReorderItem(SanitizedBaseModel):
    id: int
    position: int


class TaskStatusReorderRequest(SanitizedBaseModel):
    items: list[TaskStatusReorderItem]


class InitiativeTaskStatusRead(SanitizedBaseModel):
    """A status column as it appears across one initiative's projects.

    Entries are aggregated by ``(name, category)``, so the same column
    configured in several projects collapses to a single row; ``color`` and
    ``icon`` come from the first project that defines it. ``project_count`` is
    how many of the projects the caller can read carry the column, out of
    ``projects_total``.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    name: str
    category: TaskStatusCategory
    """Where it stands in the work, from backlog to done."""
    color: str
    icon: str
    """Its icon's name."""
    project_count: int
    """How many of the initiative's projects have it."""
    projects_total: int
    """How many projects the initiative has."""
