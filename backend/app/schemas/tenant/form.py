"""A form as the API carries it: the form, its versions' questions, and the
responses to them."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field, model_validator

from app.core.identity_boundary import PersonId
from app.core.messages import FormMessages
from app.models.tenant.form import FormAnswersPer
from app.schemas.base import MentionStr, SanitizedBaseModel, TitleStr, reject_null
from app.schemas.query import PageMeta
from app.schemas.tenant.archive import ToolCan
from app.schemas.tenant.property import (
    PropertiesOnCreate,
    PropertyDefinitionBase,
    PropertySummary,
    PropertyValueInput,
)
from app.schemas.tenant.resource_grant import ResourceGrantSchema, initiative_readable
from app.schemas.tenant.tag import TagSummary
from app.schemas.tenant.tool import ToolSummaryBase

#: The most sections one version holds, and questions across them.
MAX_SECTIONS = 50
MAX_QUESTIONS = 200
#: A question's or a section's key: given when it is first added, carried into
#: every later version.
KEY_LENGTH = 36
DESCRIPTION_LENGTH = 10_000
HELP_LENGTH = 2_000

Key = Field(min_length=1, max_length=KEY_LENGTH)


class FormShowWhen(SanitizedBaseModel):
    """Show a section only when a choice question, in a section before it,
    was answered with one of ``options``."""

    question: str = Key
    """The choice question's key."""
    options: list[str] = Field(min_length=1, max_length=100)
    """The options, any of which shows it."""


class FormQuestionDefinition(PropertyDefinitionBase):
    """What a question asks: the property its version owns. Its ``name`` is
    the question as written."""

    id: int


class FormQuestion(SanitizedBaseModel):
    """One question, as a version stores it."""

    key: str = Key
    property_id: int
    required: bool = False
    help: str = Field(default="", max_length=HELP_LENGTH)


class FormSection(SanitizedBaseModel):
    """One section, as a version stores it."""

    key: str = Key
    title: str = Field(default="", max_length=255)
    description: MentionStr = Field(default="", max_length=DESCRIPTION_LENGTH)
    show_when: FormShowWhen | None = None
    questions: list[FormQuestion] = Field(default_factory=list)


class FormQuestionDraft(SanitizedBaseModel):
    """One question as the builder saves it: what it asks, written in full."""

    key: str = Key
    """Names the question, the same in every version."""
    required: bool = False
    """Whether it has to be answered."""
    help: str = Field(default="", max_length=HELP_LENGTH)
    """The text shown under it."""
    definition: PropertyDefinitionBase
    """What it asks, as a property."""


class FormSectionDraft(SanitizedBaseModel):
    key: str = Key
    """Names the section, the same in every version."""
    title: str = Field(default="", max_length=255)
    description: MentionStr = Field(default="", max_length=DESCRIPTION_LENGTH)
    show_when: FormShowWhen | None = None
    """When to show the section; ``null`` always shows it."""
    questions: list[FormQuestionDraft] = Field(default_factory=list)
    """Its questions, in order."""


class FormDraftUpdate(SanitizedBaseModel):
    """The whole draft, as the builder holds it. A question keeps its key
    from version to version; one the draft no longer has goes."""

    sections: list[FormSectionDraft] = Field(max_length=MAX_SECTIONS)
    """The form's sections, in order, replacing the draft's."""

    @model_validator(mode="after")
    def _shape(self) -> FormDraftUpdate:
        questions = [q for section in self.sections for q in section.questions]
        if len(questions) > MAX_QUESTIONS:
            raise ValueError(FormMessages.TOO_MANY_QUESTIONS)
        keys = [q.key for q in questions]
        sections = [section.key for section in self.sections]
        if len(set(keys)) != len(keys) or len(set(sections)) != len(sections):
            raise ValueError(FormMessages.DUPLICATE_KEY)
        asked_before: set[str] = set()
        for section in self.sections:
            show = section.show_when
            if show is not None and show.question not in asked_before:
                raise ValueError(FormMessages.SHOW_WHEN_INVALID)
            asked_before.update(q.key for q in section.questions)
        return self


class FormDraftStart(SanitizedBaseModel):
    """Start the draft from a published version rather than the current one."""

    from_version_id: int
    """The version to start from."""


class FormPublish(SanitizedBaseModel):
    ask_again: bool = False
    """Ask people who answered an earlier version to answer again: their responses stop
    counting."""


class FormQuestionRead(SanitizedBaseModel):
    key: str
    """Names the question, the same in every version."""
    required: bool
    """Whether it has to be answered."""
    help: str
    """The text shown under it."""
    definition: FormQuestionDefinition
    """What it asks, as a property."""


class FormSectionRead(SanitizedBaseModel):
    key: str
    """Names the section, the same in every version."""
    title: str
    description: MentionStr
    show_when: FormShowWhen | None = None
    """When it is shown; ``null`` when it always is."""
    questions: list[FormQuestionRead]
    """Its questions, in order."""


class FormVersionSummary(SanitizedBaseModel):
    id: int
    form_id: int
    """The form it is a version of."""
    version_number: int | None = None
    """``null`` for the draft."""
    published_at: datetime | None = None
    """When it was published; ``null`` for the draft."""
    published_by: PersonId | None = None
    """Who published it."""
    created_at: datetime
    updated_at: datetime
    response_count: int = 0
    """How many responses answered it, for a reader of every response; their own
    otherwise."""


class FormVersionRead(FormVersionSummary):
    sections: list[FormSectionRead]
    """Its sections, in order."""


class FormVersionList(SanitizedBaseModel):
    items: list[FormVersionSummary]


class FormSettings(SanitizedBaseModel):
    """How a form takes its answers."""

    one_per_person: bool = True
    """Each person answers each version once (about each thing it is about)."""
    edit_after_submit: bool = False
    """Whether people can edit after submitting."""
    answers_per: FormAnswersPer = FormAnswersPer.item
    """Whether it is answered once for each item that needs it, or once by
    each person."""


class FormCreate(FormSettings, PropertiesOnCreate):
    name: TitleStr = Field(..., min_length=1, max_length=255)
    description: MentionStr = Field(default="", max_length=DESCRIPTION_LENGTH)
    initiative_id: int | None = None
    """The initiative the form belongs to, or ``null`` for one of the community's."""
    tag_ids: list[int] | None = None
    grants: list[ResourceGrantSchema] = Field(default_factory=initiative_readable)
    """Who it is shared with, as ``PUT …/grants`` takes it. Every member of the
    initiative, or of the community, may fill it in."""


class FormUpdate(SanitizedBaseModel):
    name: TitleStr | None = Field(default=None, min_length=1, max_length=255)
    description: MentionStr | None = Field(default=None, max_length=DESCRIPTION_LENGTH)
    """Its introduction. ``null`` empties it."""
    one_per_person: bool | None = None
    """Whether each person may answer once only."""
    edit_after_submit: bool | None = None
    """Whether people can edit after submitting."""
    answers_per: FormAnswersPer | None = None
    """Whether it is answered once for each item that needs it, or once by
    each person."""

    _required = reject_null(
        "name", "one_per_person", "edit_after_submit", "answers_per"
    )


class FormSubject(SanitizedBaseModel):
    """What a response is about: the item it was filled in from, or the
    initiative it joins."""

    kind: str = Field(min_length=1, max_length=32)
    """The kind of thing it is."""
    id: int


class FormResponseBrief(SanitizedBaseModel):
    id: int
    form_version_id: int
    """The version it answered."""
    submitted_at: datetime | None = None
    """When it was submitted; ``null`` for a draft."""
    archived_at: datetime | None = None
    subject: FormSubject | None = None
    """What it is about."""


class FormSummary(FormSettings, ToolSummaryBase[ToolCan]):
    initiative_id: int | None = None
    """``null`` for one of the community's forms."""
    name: str
    description: MentionStr = ""
    counts_from_version: int = 1
    """The oldest version whose responses still count."""
    current_version_id: int | None = None
    """The published version people fill in; ``null`` until the first one."""
    current_version_number: int | None = None
    """The published version's number; ``null`` until the first one."""
    draft_version_id: int | None = None
    """The draft, for a reader who may write the form."""
    my_response: FormResponseBrief | None = None
    """The reader's own newest response that still counts: their answer, or the draft of
    one, whichever version it answered."""
    response_count: int = 0
    """Responses the reader can read: every one for a writer, their own otherwise."""


class FormRead(FormSummary):
    pass


class FormListResponse(PageMeta):
    items: list[FormSummary]


class FormResponseWrite(SanitizedBaseModel):
    """Answers to a form. A draft saves whatever is filled in; ``submit``
    is refused while a required question is empty."""

    answers: list[PropertyValueInput] = Field(default_factory=list, max_length=200)
    """The answers, by the question's property."""
    removed: list[int] = Field(default_factory=list, max_length=200)
    """Questions whose answer is taken away, on an edit."""
    submit: bool = False
    """Whether to submit it. Otherwise it is kept as a draft."""
    subject: FormSubject | None = None
    """On a new response to a form answered for each item: the item it is about, or the
    initiative it asks to join. A form answered once per person takes none."""
    tag_ids: list[int] | None = Field(default=None, max_length=100)
    """The response's tags, replacing those it has: set by whoever may write the form,
    alone or beside nothing else."""


class FormResponseRead(SanitizedBaseModel):
    id: int
    form_id: int
    """The form it answers."""
    form_version_id: int
    """The version it answered."""
    version_number: int | None = None
    """That version's number."""
    respondent_id: PersonId
    """Who answered."""
    subject: FormSubject | None = None
    """What it is about."""
    submitted_at: datetime | None = None
    """When it was submitted; ``null`` for a draft."""
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    counts: bool = True
    """It answered a version that still counts; false once a later Publish asked people
    again."""
    answers: list[PropertySummary] = Field(default_factory=list)
    """The answers, one for each question answered."""
    properties: list[PropertySummary] = Field(default_factory=list)
    """Initiative properties a writer keeps on it, beside the answers."""
    tags: list[TagSummary] = Field(default_factory=list)


class FormResponseList(PageMeta):
    items: list[FormResponseRead]


class FormOptionCount(SanitizedBaseModel):
    value: str
    """The option."""
    count: int
    """How many responses chose it."""


class FormQuestionAnswers(SanitizedBaseModel):
    """How one question was answered across the responses: a count of
    answers, and per option for a choice, checkbox or scale question."""

    key: str
    """The question's key."""
    property_id: int
    """The property its answers are stored as."""
    answered: int
    """How many responses answered it."""
    options: list[FormOptionCount] | None = None
    """``null`` for a question that isn't counted per option."""


class FormAnswerSummary(SanitizedBaseModel):
    form_version_id: int
    """The version whose questions are counted."""
    responses: int
    """How many responses are counted."""
    questions: list[FormQuestionAnswers]
    """Each question's answers."""


class EntryFormOwed(SanitizedBaseModel):
    """The entry form a newcomer has to answer, and when their window ends:
    left unanswered then, they are removed and may join again."""

    form_id: int
    due_at: datetime


class EntryFormRead(SanitizedBaseModel):
    """The community's entry form: what somebody answers on joining."""

    form_id: int | None = None
    window_hours: int
    set_at: datetime | None = None
    """Only people who joined after this are asked."""
    owed: EntryFormOwed | None = None
    """What the reader owes it, if anything."""


class EntryFormUpdate(SanitizedBaseModel):
    form_id: int | None = None
    """A community form, or null for none."""
    window_hours: int = Field(default=24, ge=1, le=24 * 30)
