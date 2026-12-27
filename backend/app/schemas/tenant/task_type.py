from typing import Annotated

from pydantic import ConfigDict, Field, model_validator

from app.core.task_type_gallery import GALLERY_BY_KEY
from app.core.task_types import LAYOUT_SHAPES
from app.models.tenant.task import RecurrenceStrategy, TaskPriority
from app.schemas.base import MentionStr, RichMentionStr, SanitizedBaseModel
from app.schemas.color import RequiredColorStr
from app.schemas.recurrence import TaskRule

#: One of :data:`app.core.task_types.LAYOUT_SHAPES`.
_SHAPE_PATTERN = "^(" + "|".join(LAYOUT_SHAPES) + ")$"
#: One of :data:`app.core.task_type_gallery.GALLERY`'s keys.
_GALLERY_PATTERN = "^(" + "|".join(GALLERY_BY_KEY) + ")$"

#: How many checklist lines a type may start a task with.
MAX_STARTING_CHECKLIST = 50

_ChecklistLine = Annotated[MentionStr, Field(min_length=1, max_length=2000)]


class TaskTypeStartingValues(SanitizedBaseModel):
    """What a new task of a type starts with, field by field, where whoever
    makes it leaves that field empty. A repeat starts only on a task with a
    date to count from."""

    description: RichMentionStr | None = None
    checklist: list[_ChecklistLine] = Field(
        default_factory=list, max_length=MAX_STARTING_CHECKLIST
    )
    """Its checklist."""
    priority: TaskPriority | None = None
    """Its priority."""
    recurrence: TaskRule | None = None
    """How it repeats."""
    recurrence_strategy: RecurrenceStrategy | None = None
    """Whether the next one is counted from the due date (``fixed``) or from when this
    one was finished (``rolling``)."""
    recurrence_limit: int | None = Field(default=None, ge=1, le=24, strict=True)
    """The most times a day one that repeats by the hour may be done."""

    def is_empty(self) -> bool:
        return not (
            self.description or self.checklist or self.priority or self.recurrence
        )


class TaskTypeRead(SanitizedBaseModel):
    """One kind of task in a project, and the shape its page is drawn as until
    the page is changed."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    project_id: int
    name: str
    position: int
    is_default: bool
    """Whether new tasks are of it."""
    color: str
    icon: str
    """Its icon's name."""
    layout_preset: str
    """The layout its tasks' page starts with."""
    starting_values: TaskTypeStartingValues | None = None
    """What a new task of it starts with."""


class TaskTypeCreated(TaskTypeRead):
    """A type just added, and the fields it brought from the gallery (the
    initiative's tags it created or reused), for its page to place."""

    tag_ids: list[int] = Field(default_factory=list)
    """The initiative's tags it created or reused."""


class TaskTypeCreate(SanitizedBaseModel):
    name: str = Field(min_length=1, max_length=100)
    position: int | None = Field(default=None, ge=0)
    is_default: bool = False
    color: RequiredColorStr | None = Field(default=None, min_length=3, max_length=9)
    icon: str | None = Field(default=None, min_length=1, max_length=64)
    start_from_type_id: int | None = Field(default=None, gt=0)
    """Another of the project's types to start from: its shape, colour and icon unless
    given, and its page as it is laid out."""
    gallery_key: str | None = Field(default=None, pattern=_GALLERY_PATTERN)
    """One of the gallery's types to start from: its shape, colour and icon unless
    given, its starting values, and its fields."""
    layout_preset: str | None = Field(default=None, pattern=_SHAPE_PATTERN)
    starting_values: TaskTypeStartingValues | None = None

    @model_validator(mode="after")
    def _one_start(self) -> TaskTypeCreate:
        if self.start_from_type_id is not None and self.gallery_key is not None:
            raise ValueError("start from one of the project's types or the gallery")
        return self


class TaskTypeUpdate(SanitizedBaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    position: int | None = Field(default=None, ge=0)
    is_default: bool | None = None
    color: RequiredColorStr | None = Field(default=None, min_length=3, max_length=9)
    icon: str | None = Field(default=None, min_length=1, max_length=64)
    layout_preset: str | None = Field(default=None, pattern=_SHAPE_PATTERN)
    starting_values: TaskTypeStartingValues | None = None
    """Null clears them."""


class TaskTypeDeleteRequest(SanitizedBaseModel):
    fallback_type_id: int | None = None
    """Where its tasks go. Omitted, to the project's default type, or when that is the
    one deleted, to the first other."""


class TaskTypeReorderItem(SanitizedBaseModel):
    id: int
    position: int


class TaskTypeReorderRequest(SanitizedBaseModel):
    items: list[TaskTypeReorderItem]


class TaskTypeCopyRequest(SanitizedBaseModel):
    """Copy types from another project: each with its look, its page and its
    starting values. One whose name the project already has is left out."""

    source_project_id: int = Field(gt=0)
    type_ids: list[int] | None = Field(default=None, max_length=50)
    """Which of its types, in its order; every one when absent."""


class TaskTypeGalleryField(SanitizedBaseModel):
    name: str
    type: str
    """What it holds."""


class TaskTypeGalleryEntry(SanitizedBaseModel):
    """One ready-made type, in the reader's language."""

    key: str
    """What making a type from it takes."""
    name: str
    hint: str
    """What it is for."""
    icon: str
    """Its icon's name."""
    color: str
    layout_preset: str
    """The layout its tasks' page starts with."""
    fields: list[TaskTypeGalleryField]
    """The properties it brings."""
    starting_values: TaskTypeStartingValues | None = None
    """What a new task of it starts with."""


class TaskTypeGalleryGroup(SanitizedBaseModel):
    key: str
    """Names the group."""
    name: str
    entries: list[TaskTypeGalleryEntry]
    """The types in it."""
