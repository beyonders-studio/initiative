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
    options: list[str] = Field(min_length=1, max_length=100)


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
    required: bool = False
    help: str = Field(default="", max_length=HELP_LENGTH)
    definition: PropertyDefinitionBase


class FormSectionDraft(SanitizedBaseModel):
    key: str = Key
    title: str = Field(default="", max_length=255)
    description: MentionStr = Field(default="", max_length=DESCRIPTION_LENGTH)
    show_when: FormShowWhen | None = None
    questions: list[FormQuestionDraft] = Field(default_factory=list)


class FormDraftUpdate(SanitizedBaseModel):
    """The whole draft, as the builder holds it. A question keeps its key
    from version to version; one the draft no longer has goes."""

    sections: list[FormSectionDraft] = Field(max_length=MAX_SECTIONS)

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


class FormPublish(SanitizedBaseModel):
    #: Ask people who answered an earlier version to answer again: their
    #: responses stop counting.
    ask_again: bool = False


class FormQuestionRead(SanitizedBaseModel):
    key: str
    required: bool
    help: str
    definition: FormQuestionDefinition


class FormSectionRead(SanitizedBaseModel):
    key: str
    title: str
    description: MentionStr
    show_when: FormShowWhen | None = None
    questions: list[FormQuestionRead]


class FormVersionSummary(SanitizedBaseModel):
    id: int
    form_id: int
    #: NULL for the draft.
    version_number: int | None = None
    published_at: datetime | None = None
    published_by: PersonId | None = None
    created_at: datetime
    updated_at: datetime
    #: Its responses still count: it is published, and a later Publish has
    #: not asked people again.
    counts: bool = False
    #: How many responses answered it, for a reader of every response; their
    #: own otherwise.
    response_count: int = 0


class FormVersionRead(FormVersionSummary):
    sections: list[FormSectionRead]


class FormVersionList(SanitizedBaseModel):
    items: list[FormVersionSummary]


class FormSettings(SanitizedBaseModel):
    """How a form takes its answers."""

    #: Each person answers each version once (about each thing it is about).
    one_per_person: bool = True
    #: "People can edit after submitting".
    edit_after_submit: bool = False
    #: "Answers": for each item that needs the form, or once per person.
    answers_per: FormAnswersPer = FormAnswersPer.item


class FormCreate(FormSettings, PropertiesOnCreate):
    name: TitleStr = Field(..., min_length=1, max_length=255)
    description: MentionStr = Field(default="", max_length=DESCRIPTION_LENGTH)
    #: Which initiative the form belongs to, or ``None`` for one of the
    #: community's forms, which the community forms plug-in holds.
    initiative_id: int | None = None
    tag_ids: list[int] | None = None
    # Initial sharing, as the PUT /grants endpoint takes it. Every member of
    # the initiative, or of the community for a community form, may fill it in.
    grants: list[ResourceGrantSchema] = Field(default_factory=initiative_readable)


class FormUpdate(SanitizedBaseModel):
    name: TitleStr | None = Field(default=None, min_length=1, max_length=255)
    #: An introduction sent as null is an empty one.
    description: MentionStr | None = Field(default=None, max_length=DESCRIPTION_LENGTH)
    one_per_person: bool | None = None
    edit_after_submit: bool | None = None
    answers_per: FormAnswersPer | None = None

    _required = reject_null(
        "name", "one_per_person", "edit_after_submit", "answers_per"
    )


class FormSubject(SanitizedBaseModel):
    """What a response is about: the item it was filled in from, or the
    initiative it joins."""

    kind: str = Field(min_length=1, max_length=32)
    id: int


class FormResponseBrief(SanitizedBaseModel):
    id: int
    form_version_id: int
    submitted_at: datetime | None = None
    archived_at: datetime | None = None
    subject: FormSubject | None = None


class FormSummary(FormSettings, ToolSummaryBase[ToolCan]):
    #: NULL on a community form.
    initiative_id: int | None = None
    name: str
    description: MentionStr = ""
    counts_from_version: int = 1
    #: The published version people fill in, and its number; NULL until the
    #: first Publish.
    current_version_id: int | None = None
    current_version_number: int | None = None
    #: The draft, for a reader who may write the form.
    draft_version_id: int | None = None
    #: The reader's own newest response that still counts: their answer, or
    #: the draft of one.
    my_response: FormResponseBrief | None = None
    #: Responses the reader can read: every one for a writer, their own
    #: otherwise.
    response_count: int = 0


class FormRead(FormSummary):
    pass


class FormListResponse(PageMeta):
    items: list[FormSummary]


class FormResponseWrite(SanitizedBaseModel):
    """Answers to a form. A draft saves whatever is filled in; ``submit``
    is refused while a required question is empty."""

    answers: list[PropertyValueInput] = Field(default_factory=list, max_length=200)
    #: Questions whose answer is taken away, on an edit.
    removed: list[int] = Field(default_factory=list, max_length=200)
    submit: bool = False
    #: On a new response to a form answered for each item: the item it is
    #: about, or the initiative it asks to join. A form answered once per
    #: person takes none.
    subject: FormSubject | None = None
    #: The response's tags, replacing those it has: set by whoever may write
    #: the form, alone or beside nothing else.
    tag_ids: list[int] | None = Field(default=None, max_length=100)


class FormResponseRead(SanitizedBaseModel):
    id: int
    form_id: int
    form_version_id: int
    version_number: int | None = None
    respondent_id: PersonId
    subject: FormSubject | None = None
    submitted_at: datetime | None = None
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    #: It answered a version that still counts; false once a later Publish
    #: asked people again.
    counts: bool = True
    #: The reader may change its answers: their own, neither it nor its form
    #: archived, and a draft or on a form that lets people edit after
    #: submitting.
    can_edit: bool = False
    answers: list[PropertySummary] = Field(default_factory=list)
    #: Initiative properties a writer keeps on it, beside the answers.
    properties: list[PropertySummary] = Field(default_factory=list)
    tags: list[TagSummary] = Field(default_factory=list)


class FormResponseList(PageMeta):
    items: list[FormResponseRead]


class FormOptionCount(SanitizedBaseModel):
    value: str
    count: int


class FormQuestionAnswers(SanitizedBaseModel):
    """How one question was answered across the responses: a count of
    answers, and per option for a choice, checkbox or scale question."""

    key: str
    property_id: int
    answered: int
    #: ``None`` for a question that isn't counted per option.
    options: list[FormOptionCount] | None = None


class FormAnswerSummary(SanitizedBaseModel):
    form_version_id: int
    responses: int
    questions: list[FormQuestionAnswers]


class EntryFormOwed(SanitizedBaseModel):
    """The entry form a newcomer has to answer, and when their window ends:
    left unanswered then, they are removed and may join again."""

    form_id: int
    due_at: datetime


class EntryFormRead(SanitizedBaseModel):
    """The community's entry form: what somebody answers on joining."""

    form_id: int | None = None
    window_hours: int
    #: Only people who joined after this are asked.
    set_at: datetime | None = None
    #: What the reader owes it, if anything.
    owed: EntryFormOwed | None = None


class EntryFormUpdate(SanitizedBaseModel):
    #: A community form, or null for none.
    form_id: int | None = None
    window_hours: int = Field(default=24, ge=1, le=24 * 30)
