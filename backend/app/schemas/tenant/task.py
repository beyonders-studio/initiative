from datetime import datetime
from string import ascii_letters, digits
from typing import Final
from uuid import uuid4

from pydantic import AliasChoices, ConfigDict, Field, field_validator, model_validator

from app.core.identity_boundary import GuildId, PersonId
from app.core.intake import Conversation, IntakeStream
from app.models.platform.user import UserStatus
from app.models.tenant.task import (
    ApprovalAnswer,
    RecurrenceStrategy,
    TaskPriority,
    TaskStatusCategory,
)
from app.schemas.base import (
    MentionStr,
    RichMentionStr,
    RichTextStr,
    SanitizedBaseModel,
    TitleStr,
    reject_null,
)
from app.schemas.platform.access_grant import AccessGrantRead
from app.schemas.platform.user import PersonShape, UserPublic
from app.schemas.query import PageMeta
from app.schemas.recurrence import OccurrenceScope, TaskRule, validate_task_recurrence
from app.schemas.tenant.created_by import CreatedByRead
from app.schemas.tenant.evidence import EvidenceRead
from app.schemas.tenant.initiative import InitiativeSummary
from app.schemas.tenant.property import (
    PropertiesOnCreate,
    PropertiesOnUpdate,
    PropertySummary,
)
from app.schemas.tenant.relationship import TaskEdgeRead
from app.schemas.tenant.tag import TagSummary
from app.schemas.tenant.task_status import TaskStatusRead
from app.schemas.tenant.task_type import TaskTypeRead


class TaskAssigneeSummary(PersonShape):
    """Minimal assignee data for task lists.

    A person appears here, so it follows the same two rules every other
    community-scoped shape does: the handle is always present and is what renders
    when there is no name to show, and ``display_name`` is the name the person
    set in this community.
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: PersonId
    username: str
    discriminator: int
    display_name: str | None = None
    avatar_url: str | None = None
    status: UserStatus = UserStatus.active


class TaskApprovalRead(CreatedByRead):
    """Somebody asked to approve a task, and their answer. ``created_by`` is who
    asked."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    approver: TaskAssigneeSummary | None = None
    """Who is asked; ``null`` once they have left, until somebody asks another in
    their place."""
    answer: ApprovalAnswer | None = None
    """What they answered; ``null`` until they answer."""
    answered_at: datetime | None = None
    """When they answered."""


class TaskApprovalAnswer(SanitizedBaseModel):
    """The caller's answer to the approval a task asks of them."""

    answer: ApprovalAnswer
    comment: RichMentionStr | None = None
    """Posted on the task as an ordinary comment."""


#: Characters a checklist item id may hold. The client mints one per item so a
#: new line is addressable before it round-trips; anything arriving from an
#: import or the AI batch is minted here instead.
_ITEM_ID_CHARS: Final = frozenset(ascii_letters + digits + "-_")
_MAX_ITEM_ID_LENGTH: Final = 36

#: Flat code raised for an id outside that set, mapped in ``errors.json``.
INVALID_CHECKLIST_ITEM_ID = "INVALID_CHECKLIST_ITEM_ID"


def mint_checklist_item_id() -> str:
    """A fresh item id, for an item that arrived without one."""
    return uuid4().hex


class ChecklistItemInput(SanitizedBaseModel):
    """One checklist item, as it is written. One without an ``id`` is new."""

    id: str | None = Field(default=None, max_length=_MAX_ITEM_ID_LENGTH)
    text: MentionStr = Field(min_length=1, max_length=2000)
    done: bool = False
    """Whether it is ticked."""

    @field_validator("id")
    def id_is_an_identifier(cls, value: str | None) -> str | None:
        if value is not None and (not value or set(value) - _ITEM_ID_CHARS):
            raise ValueError(INVALID_CHECKLIST_ITEM_ID)
        return value


class ChecklistItem(SanitizedBaseModel):
    """One checklist item."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: str
    text: MentionStr
    done: bool = False
    """Whether it is ticked."""


class ChecklistProgress(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    completed: int = 0
    """How many items are ticked."""
    total: int = 0
    """How many items there are."""


class TaskParentSummary(SanitizedBaseModel):
    """The task a task is part of: the target of its ``part_of`` edge."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    title: str


class ChecklistItemToggle(SanitizedBaseModel):
    """The one field a tick changes."""

    done: bool
    """Whether it is ticked."""


#: Ceiling on a single task's checklist. A list past this is a project.
#: Enforced in ``services.tenant.task_checklist.normalize``, which can see both
#: the written list and the one it replaces — a longer list carried in by a
#: migration or an import has to stay shrinkable.
MAX_CHECKLIST_ITEMS: Final = 100


class TaskBase(SanitizedBaseModel):
    title: str
    priority: TaskPriority = TaskPriority.medium
    """How pressing it is."""
    start_date: datetime | None = None
    """When work on it starts."""
    due_date: datetime | None = None
    """When it is due."""
    recurrence: str | None = None
    """How it repeats, as RFC 5545 lines; ``null`` for one that doesn't."""
    recurrence_strategy: RecurrenceStrategy = RecurrenceStrategy.fixed
    """Whether the next one is counted from the due date (``fixed``) or from when this
    one was finished (``rolling``)."""
    recurrence_limit: int | None = Field(default=None, ge=1, le=24, strict=True)
    """The most times a day a task that repeats by the hour may be done."""


class TaskCreate(TaskBase, PropertiesOnCreate):
    title: TitleStr
    description: RichMentionStr | None = None
    project_id: int
    recurrence: TaskRule | None = None
    """How it repeats."""
    tz: str | None = Field(default=None, max_length=64)
    """The zone ``recurrence``'s days were picked in, and ``recurrence_shift`` is taken
    from it. Omitted, the rule's days are UTC days."""
    assignee_ids: list[PersonId] = Field(default_factory=list)
    """The people to put on it."""
    approver_ids: list[PersonId] = Field(default_factory=list, max_length=100)
    """The people to ask to approve it. It is not done until each has."""
    task_status_id: int | None = None
    """The status it starts in. Omitted, the project's default."""
    task_type_id: int | None = None
    """One of the project's task types; its default when not given."""
    tag_ids: list[int] = Field(default_factory=list, max_length=100)
    checklist: list[ChecklistItemInput] = Field(default_factory=list)
    """Its checklist, in order."""
    parent_task_id: int | None = None
    """The task this one is part of."""

    @model_validator(mode="after")
    def _valid_recurrence(self) -> TaskCreate:
        validate_task_recurrence(
            rule=self.recurrence,
            strategy=self.recurrence_strategy,
            limit=self.recurrence_limit,
            due=self.due_date,
        )
        return self


class TaskUpdate(PropertiesOnUpdate):
    title: TitleStr | None = None
    description: RichMentionStr | None = None
    description_base: RichMentionStr | None = None
    """The description this ``description`` was written over. When it is no longer the
    stored one, the update is refused with ``DESCRIPTION_CHANGED``."""
    task_status_id: int | None = None
    """The status to move it to."""
    task_type_id: int | None = None
    """Another of the project's task types. The task keeps everything it holds."""
    status_category: TaskStatusCategory | None = None
    """Move the task to the project's status of this category, or the nearest one before
    it. Ignored with ``task_status_id``, and for a task already in this category."""
    priority: TaskPriority | None = None
    """How pressing it is."""
    assignee_ids: list[PersonId] | None = None
    """The people on it, replacing the ones there."""
    add_assignee_ids: list[PersonId] | None = Field(default=None, max_length=100)
    """People to put on the task beside whoever is on it. Not with ``assignee_ids``."""
    remove_assignee_ids: list[PersonId] | None = Field(default=None, max_length=100)
    """People to take off the task. Not with ``assignee_ids``."""
    add_approver_ids: list[PersonId] | None = Field(default=None, max_length=100)
    """People to ask to approve it, beside whoever it asks already."""
    remove_approval_ids: list[int] | None = Field(default=None, max_length=100)
    """Approvals to take off it, by their ``id``: each by whoever asked for it, or
    whoever may change who the project is shared with."""
    start_date: datetime | None = None
    """When work on it starts. ``null`` clears it."""
    due_date: datetime | None = None
    """When it is due. ``null`` clears it."""
    recurrence: TaskRule | None = None
    """How it repeats. ``null`` stops it repeating."""
    tz: str | None = Field(default=None, max_length=64)
    """The zone ``recurrence``'s days were picked in, and ``recurrence_shift`` is taken
    from it. Omitted, the rule's days are UTC days. An installed plug-in has no zone of
    its own, so for one this is also the zone a rolling repeat it completes counts its
    days in."""
    recurrence_strategy: RecurrenceStrategy | None = None
    """Whether the next one is counted from the due date (``fixed``) or from when this
    one was finished (``rolling``)."""
    recurrence_limit: int | None = Field(default=None, ge=1, le=24, strict=True)
    """The most times a day a task that repeats by the hour may be done."""
    merge_properties: bool = False
    """Whether ``properties`` changes only the values it names. Otherwise it replaces
    them all."""
    tag_ids: list[int] | None = Field(default=None, max_length=100)
    """Its tags, replacing the ones it has."""
    checklist: list[ChecklistItemInput] | None = None
    """Its checklist, in order, replacing the one it has."""
    parent_task_id: int | None = None
    """The task this one is part of; ``null`` takes it out of the one it is in."""
    scope: OccurrenceScope | None = None
    """Which tasks of a repeating series the edit is for. Omitted, this one and those
    after it. How it repeats always changes from this task on."""

    _required = reject_null("title", "priority")

    @model_validator(mode="after")
    def _one_way_to_change_assignees(self) -> TaskUpdate:
        if self.assignee_ids is not None and (
            self.add_assignee_ids is not None or self.remove_assignee_ids is not None
        ):
            raise ValueError(
                "assignee_ids replaces the assignees; send it without "
                "add_assignee_ids or remove_assignee_ids"
            )
        return self


class TaskMoveRequest(SanitizedBaseModel):
    target_project_id: int = Field(gt=0)
    """The project to move it to."""
    changes: TaskUpdate | None = None
    """Written to the task once it is there, such as the fields that
    project requires."""


class TaskProjectSummary(SanitizedBaseModel):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    name: str
    icon: str | None = None
    """The emoji shown beside the project's name."""
    initiative_id: int | None = None
    initiative: InitiativeSummary | None = None
    """The initiative the project is in."""
    archived_at: datetime | None = None
    is_template: bool | None = None


class TaskRead(TaskBase, CreatedByRead):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    description: RichMentionStr | None = None
    id: int
    project_id: int
    task_status_id: int
    """Its status."""
    task_status: TaskStatusRead
    """Its status, to show."""
    task_type_id: int
    """Which of its project's task types the task is."""
    task_type: TaskTypeRead
    """Its type."""
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    """When it was finished; ``null`` while it isn't."""
    position: float
    archived_at: datetime | None = None
    creator: UserPublic | None = None
    """Who made it."""
    assignees: list[UserPublic] = []
    """The people on it."""
    approvals: list[TaskApprovalRead] = []
    """Who it asks to approve it, in the order they were asked."""
    recurrence_occurrence_count: int = 0
    """How many of its series came before it."""
    recurrence_shift: int = 0
    """How many minutes the start is moved by to land on the rule's days."""
    recurrence_anchor: datetime | None = None
    """The start its ``fixed`` series is counted from."""
    recurrence_anchor_count: int = Field(default=0, ge=0)
    """How many of the series came before that start."""
    recurrence_until: datetime | None = None
    """No occurrence of the series starts after this; None while it goes on."""
    series_id: int | None = None
    """The first task of the repeating series; None until the series moves on."""
    series_size: int = 1
    """How many live tasks the series holds, this one included."""
    comment_count: int = 0
    blocked_by_open_count: int = 0
    """How many things it depends on are not finished."""
    project: TaskProjectSummary | None = None
    """The project it is in."""
    checklist: list[ChecklistItem] = []
    """Its checklist, in order."""
    checklist_progress: ChecklistProgress | None = None
    """How much of its checklist is ticked; ``null`` for a task with none."""
    parent: TaskParentSummary | None = None
    """The task this one is part of, where the reader can open it."""
    subtask_progress: ChecklistProgress | None = None
    """How many of its subtasks are done, of those not archived; ``null`` for a task
    with none."""
    tags: list[TagSummary] = []
    properties: list[PropertySummary] = []


class TaskListRead(TaskBase, CreatedByRead):
    """Lightweight schema for task list endpoints - excludes heavy nested data"""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    description_excerpt: MentionStr | None = None
    """The description's opening words, as plain text. The whole text is on one task's
    own read."""
    has_description: bool = False
    """Whether it has a description."""
    id: int
    project_id: int
    task_status_id: int
    """Its status."""
    task_status: TaskStatusRead
    """Its status, to show."""
    task_type_id: int
    """Which of its project's task types the task is."""
    task_type: TaskTypeRead
    """Its type."""
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    """When it was finished; ``null`` while it isn't."""
    position: float
    archived_at: datetime | None = None
    assignees: list[TaskAssigneeSummary] = []
    """The people on it."""
    approvals: list[TaskApprovalRead] = []
    """Who it asks to approve it, in the order they were asked."""
    recurrence_occurrence_count: int = 0
    """How many of its series came before it."""
    recurrence_shift: int = 0
    """How many minutes the start is moved by to land on the rule's days."""
    recurrence_anchor: datetime | None = None
    """The start its ``fixed`` series is counted from."""
    recurrence_anchor_count: int = Field(default=0, ge=0)
    """How many of the series came before that start."""
    recurrence_until: datetime | None = None
    """No occurrence of the series starts after this; None while it goes on."""
    comment_count: int = 0
    blocked_by_open_count: int = 0
    """How many things it depends on are not finished."""
    community_id: GuildId | None = Field(
        default=None, validation_alias=AliasChoices("community_id", "guild_id")
    )
    community_name: str | None = Field(
        default=None, validation_alias=AliasChoices("community_name", "guild_name")
    )
    project_name: str | None = None
    """What its project is called."""
    initiative_id: int | None = None
    initiative_name: str | None = None
    initiative_color: str | None = None
    """Its initiative's color."""
    checklist_progress: ChecklistProgress | None = None
    """How much of its checklist is ticked; ``null`` for a task with none."""
    parent: TaskParentSummary | None = None
    """The task this one is part of, where the reader can open it."""
    subtask_progress: ChecklistProgress | None = None
    """How many of its subtasks are done, of those not archived; ``null`` for a task
    with none."""
    tags: list[TagSummary] = []
    properties: list[PropertySummary] = []
    relations: list[TaskEdgeRead] = []
    """Its dependencies and part-of links to other tasks, either way, oldest
    first, where the reader can open the other task too. A link between two
    listed tasks is on both rows."""


class ColumnFillRead(SanitizedBaseModel):
    """One limited column of a project's board: its limit, and how many open
    tasks it holds."""

    project_id: int
    status_id: int
    """The column's status."""
    limit: int
    """The most open tasks it takes."""
    count: int
    """How many it holds."""


class TaskListResponse(PageMeta):
    items: list[TaskListRead]


class TaskReorderItem(SanitizedBaseModel):
    id: int
    task_status_id: int
    # Bounded to reject NaN/±inf (which would silently defeat the rebalance
    # gap check, where `abs(a - b) < gap` is always False for NaN). Negative
    # values are valid — dropping above a card with a fractional position can
    # legitimately produce one.
    position: float = Field(ge=-1e18, le=1e18)
    """Where it goes: lower comes first. It may be negative or a fraction."""


class TaskReorderRequest(SanitizedBaseModel):
    project_id: int
    items: list[TaskReorderItem]


class CaseMessageRead(SanitizedBaseModel):
    """One part of the conversation with whoever filed a case."""

    id: int
    author: UserPublic | None = None
    """Who wrote it: the requester, or the person on the team who answered."""
    from_requester: bool
    content: RichTextStr
    """The message, as written."""
    created_at: datetime


class CaseEvidenceRead(EvidenceRead):
    """A file attached to a case, and where in the conversation it came."""

    comment_id: int | None = None
    """The message it came with, where it came with one."""
    from_requester: bool = False
    """Sent by whoever filed the case."""


class CaseIdeaRead(SanitizedBaseModel):
    """The idea a feedback case is joined to."""

    task_id: int
    title: str


class IdeaJoin(SanitizedBaseModel):
    """The idea on the Ideas board to join a case or another idea to."""

    idea_task_id: int


class TaskCaseRead(SanitizedBaseModel):
    """How an operations case was filed, for the people working it."""

    stream: IntakeStream
    opened_at: datetime
    filer: UserPublic | None = None
    """Who filed it, where somebody did. Not necessarily a member here."""
    filer_subject: str | None = None
    """What they called it when they filed it. The task's title is the team's."""
    topic: str | None = None
    """What it is about within its stream, as they chose: a support topic, a security
    topic, ``appeal``."""
    conversation: Conversation
    """What the case allows with the filer: ``open``, ``staff_first`` (the team speaks
    first), or ``none`` — also where nobody filed it."""
    awaiting_filer_status_id: int | None = None
    """The status that means the case is waiting on whoever filed it, where there is
    one."""
    active_status_id: int | None = None
    messages: list[CaseMessageRead] = Field(default_factory=list)
    """The conversation with whoever filed it, oldest first."""
    evidence: list[CaseEvidenceRead] = Field(default_factory=list)
    """What was attached to the case, oldest first."""
    grants: list[AccessGrantRead] = Field(default_factory=list)
    """The access grants asked for this case, newest first: who holds each, on which
    community, at what level, and where it stands."""
    votes: int | None = None
    """How many voted for it, on a published idea; absent on any other case."""
    ideas_board_id: int | None = None
    """The Ideas board's project, on a feedback case or an idea where the board is set
    up: what it may be joined to."""
    joined_idea: CaseIdeaRead | None = None
    """The idea a feedback case is joined to."""
    subject_community_id: int | None = None
    """The community the case is about, where it names one."""
    resource_type: str | None = None
    resource_id: int | None = None
