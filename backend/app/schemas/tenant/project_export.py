"""Pydantic schemas for the project export/import envelope.

The envelope is a self-contained JSON document that can be moved between
Initiative instances. All cross-row references are encoded as strings
(name / email) instead of integer IDs because IDs don't survive a
cross-database move.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import (
    AliasChoices,
    AwareDatetime,
    Field,
    field_validator,
    model_validator,
)

from app.core import recurrence
from app.core.tools import (
    DETAIL_LAYOUTS,
    LAYOUT_DEFAULT,
    LIST_LAYOUTS,
    TYPED_DETAILS,
    Tool,
    tool_envelope_type,
)
from app.models.tenant.metadata import MetadataType
from app.models.tenant.task import TaskPriority, TaskStatusCategory
from app.schemas.base import SanitizedBaseModel
from app.schemas.recurrence import validate_task_recurrence
from app.schemas.tenant.import_envelopes import (
    EnvelopeLink,
    EnvelopePropertyValue,
    _EnvelopeBase,
    envelope_literal,
)
from app.schemas.tenant.property import CounterSettings
from app.schemas.tenant.tool_layout import (
    DetailLayoutWrite,
    ListLayoutWrite,
    ToolLayoutDefaultWrite,
)

#: Where a row's property values are read from. ``property_values`` is what
#: project exports called them before every envelope said ``properties``.
_PROPERTIES = AliasChoices("properties", "property_values")

#: The project envelope's ``type``.
ProjectEnvelopeType: Any = envelope_literal(Tool.project)


class ProjectExportProject(SanitizedBaseModel):
    name: str
    icon: str | None = None
    description: str | None = None
    is_template: bool = False
    archived_at: datetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    # The project's own values, encoded as every envelope's are. Empty in an
    # export taken before projects carried them.
    properties: list[EnvelopePropertyValue] = Field(
        default=[], validation_alias=_PROPERTIES
    )


class ProjectExportTag(SanitizedBaseModel):
    name: str
    color: str


class ProjectExportTaskStatus(SanitizedBaseModel):
    name: str
    category: TaskStatusCategory
    position: int = 0
    # Absent from what another tool's export is mapped into: the importer
    # then gives the column its category's own look.
    color: str | None = None
    icon: str | None = None
    is_default: bool = False


class ProjectExportTaskType(SanitizedBaseModel):
    name: str = Field(min_length=1, max_length=100)
    position: int = 0
    is_default: bool = False
    # Absent from what another tool's export is mapped into: the importer
    # then gives the type the plain look.
    color: str | None = None
    icon: str | None = None
    layout_preset: str | None = None
    #: What a new task of the type starts with
    #: (``app.schemas.tenant.task_type.TaskTypeStartingValues``).
    starting_values: dict[str, Any] | None = None


class ProjectExportPropertyDefinition(SanitizedBaseModel):
    name: str
    type: MetadataType
    position: float = 0.0
    color: str | None = None
    options: list[dict] | None = None
    #: A money property's currency.
    currency: str | None = None
    #: A counter's settings; a counter carried without them takes the
    #: defaults, and every other type drops them.
    counter: CounterSettings | None = None
    #: The project's own metadata, not one of the initiative's properties.
    project: bool = False

    @model_validator(mode="after")
    def _counter_settings(self) -> ProjectExportPropertyDefinition:
        if self.type is not MetadataType.counter:
            self.counter = None
        elif self.counter is None:
            self.counter = CounterSettings()
        return self


class ProjectExportChecklistItem(SanitizedBaseModel):
    text: str
    done: bool = False


class ProjectExportComment(SanitizedBaseModel):
    """One thing somebody said on a task.

    The author crosses as a **handle and a display name, never an id** — the
    rule every envelope follows for people. Both are carried because they
    answer different questions on the far side: the handle is what an importer
    can match against the target initiative's roster, and the name is what a
    reader sees when nothing matched.

    Matching the handle does **not** transfer authorship. A comment is
    first-person speech, and an envelope is text the importer supplies, so an
    imported comment is attributed to the person doing the import with the
    original author named in it. See ``import_engine.comments``.
    """

    author_handle: str | None = None
    author_name: str | None = None
    body: str
    created_at: datetime | None = None
    # What this comment was called where it came from, and the comment it
    # answers, so a thread arrives as a thread. Refs for the reason a task's
    # are; they live for the length of one job.
    external_ref: str | None = None
    reply_to_ref: str | None = None
    # The handles the body mentions as ``@<handle>``. Each one the people step
    # places becomes a mention of that account; the rest stay a name.
    mention_handles: list[str] = []


class ProjectExportTask(SanitizedBaseModel):
    title: str
    description: str | None = None
    priority: TaskPriority = TaskPriority.medium
    start_date: datetime | None = None
    due_date: datetime | None = None
    # RRULE lines; an export taken before RRULE carries the older JSON shape.
    recurrence: str | dict | None = None
    recurrence_shift: int = 0
    recurrence_anchor: AwareDatetime | None = None
    recurrence_anchor_count: int = Field(default=0, ge=0)
    recurrence_strategy: str = "fixed"
    recurrence_occurrence_count: int = 0
    recurrence_limit: int | None = Field(default=None, ge=1, le=24, strict=True)
    #: The repeating series the task is in, as a number the tasks of one series
    #: share in this export; the import gives each series a new one.
    series: int | None = None
    #: What an edit of just this task changed from (``Task.recurrence_carry``),
    #: its tags as ``{"name", "color"}`` under ``tags``, its assignees under
    #: ``assignee_handles`` and its type under ``type_name``, as the rest of the
    #: envelope names them.
    recurrence_carry: dict[str, Any] | None = None
    position: float = 0.0
    archived_at: datetime | None = None
    # Absent in exports taken before completion timestamps existed; the
    # importer derives it from the restored status in that case.
    completed_at: datetime | None = None
    status_name: str
    #: Which of the envelope's ``task_types`` the task is, by name; the
    #: project's default when absent or unknown.
    type_name: str | None = None
    # When the work was written down, and when it was last touched. Optional
    # because an export taken before these existed carries neither; the
    # importer falls back to the moment of the import, which is the only
    # honest answer it has.
    created_at: datetime | None = None
    updated_at: datetime | None = None
    # What this task was called where it came from — ``"jira:ACME-123"``, or a
    # backup's own ``"task:41"``. It is the name ``links`` point at, and it is
    # never written to a column: it lives for the length of one job.
    external_ref: str | None = None
    # Required, as the envelope's lists are: every export writes them, so one
    # missing is a file cut short, where an empty list is a real "none".
    tags: list[ProjectExportTag]
    assignee_handles: list[str]
    checklist: list[ProjectExportChecklistItem]
    properties: list[EnvelopePropertyValue] = Field(validation_alias=_PROPERTIES)
    # Both default to empty: an envelope written before they existed is a
    # task with nothing said on it and nothing pointing anywhere, which is
    # exactly what an absent field means here.
    links: list[EnvelopeLink] = []
    comments: list[ProjectExportComment] = []
    # What the community called each assignee, beside ``assignee_handles``
    # (which an import matches on), for a reader of the file.
    assignee_names: list[str] = []
    # Who it asks to approve it, as its assignees are named. An import asks
    # them again, unanswered: an answer is the approver's own.
    approver_handles: list[str] = []
    approver_names: list[str] = []
    # The handles the description mentions, as a comment's are.
    mention_handles: list[str] = []

    @model_validator(mode="after")
    def _valid_recurrence(self) -> ProjectExportTask:
        rule, _ = recurrence.imported(
            self.recurrence,
            kind="task",
            start=self.due_date or self.start_date,
            tz=None,
            shift=self.recurrence_shift,
        )
        validate_task_recurrence(
            rule=rule,
            strategy=self.recurrence_strategy,
            limit=self.recurrence_limit,
            due=self.due_date,
        )
        return self


#: The layouts a project carries: each way it lists its tasks, its task's
#: page, and the list it opens on.
_PROJECT_LISTS = LIST_LAYOUTS[Tool.project]
_PROJECT_LAYOUTS = (*_PROJECT_LISTS, *DETAIL_LAYOUTS[Tool.project], LAYOUT_DEFAULT)


class ProjectExportLayout(SanitizedBaseModel):
    """One of the project's layouts, as it was changed from the shipped one.

    Its rows are named by their place in this envelope, counting from 1: a
    status id is the status's place in ``task_statuses``, a task type's its
    place in ``task_types``, and ``property:<n>`` the n-th of
    ``property_definitions``. People, tags and plug-ins are the community's,
    so each is named by its place in the envelope's ``layout_people``,
    ``layout_tags`` and ``layout_plugins``; the plug-ins placed where it is
    imported show on it as they arrive.
    """

    kind: str
    #: A task page's type, by its place in ``task_types``; the project's
    #: default type when absent.
    task_type: int | None = Field(default=None, ge=1)
    definition: dict[str, Any]

    @model_validator(mode="after")
    def _a_layout(self) -> ProjectExportLayout:
        if self.kind not in _PROJECT_LAYOUTS:
            raise ValueError(f"a project's layouts are {', '.join(_PROJECT_LAYOUTS)}")
        if self.task_type is not None and self.kind != TYPED_DETAILS[Tool.project]:
            raise ValueError("only a task page has a type")
        if self.kind == LAYOUT_DEFAULT:
            read = ToolLayoutDefaultWrite.model_validate(self.definition)
        else:
            write = (
                ListLayoutWrite if self.kind in _PROJECT_LISTS else DetailLayoutWrite
            )
            read = write.model_validate(
                {"kind": self.kind, "definition": self.definition}
            ).definition
        # Kept as read, so what is remapped is what was checked.
        self.definition = read.model_dump(mode="json", exclude_unset=True)
        return self


class ProjectExportEnvelope(_EnvelopeBase):
    """A project with its statuses, tags, property definitions, tasks and
    layouts.

    The project's own fields sit under ``project`` rather than at the top
    level as other envelopes' do; exported files and published listings
    already carry this shape.
    """

    # Defaulted so files exported before the field existed still validate.
    type: ProjectEnvelopeType = tool_envelope_type(Tool.project)
    app_version: str
    exported_at: datetime
    exported_by_handle: str | None = None

    project: ProjectExportProject
    # Required: every export writes these, so a missing one is a truncated or
    # hand-assembled file, which is refused rather than imported as a project
    # with nothing in it. An empty list is a real "none" and is accepted.
    tags: list[ProjectExportTag]
    task_statuses: list[ProjectExportTaskStatus]
    #: Absent from an export taken before task types existed, whose project is
    #: then given the types a new one starts with.
    task_types: list[ProjectExportTaskType] = Field(default_factory=list)
    property_definitions: list[ProjectExportPropertyDefinition]
    tasks: list[ProjectExportTask]
    # The layouts it changed from the shipped ones; a project drawn as shipped
    # has none.
    layouts: list[ProjectExportLayout]
    #: The community's tags, people and plug-ins the layouts name, each by
    #: its place here counting from 1: a tag by name, a person by handle, a
    #: plug-in by its listing (``layout_community``). Absent from an export
    #: taken before they were carried, whose layouts name none of them.
    layout_tags: list[str] = []
    layout_people: list[str] = []
    layout_plugins: list[str] = []

    @field_validator("layouts")
    @classmethod
    def _one_of_each(
        cls, value: list[ProjectExportLayout]
    ) -> list[ProjectExportLayout]:
        kinds = [(layout.kind, layout.task_type) for layout in value]
        if len(set(kinds)) != len(kinds):
            raise ValueError("a project has one layout of each kind, and type")
        return value
