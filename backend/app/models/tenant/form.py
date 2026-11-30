"""Forms: a form, its numbered versions, and the responses to them.

A form is a tool row like any other, with its own sharing: reading it is
filling it in and seeing your own responses, writing it is changing it and
seeing everyone's. What it asks is a list of sections of questions, and each
question is a property its version owns (``MetadataDefinition.form_version_id``),
so a published version's wording, types and options never change under the
responses that answered them.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Relationship

from app.core.tools import Tool
from app.models.tenant._mixins import (
    ArchiveMixin,
    CommentLockMixin,
    CommentsToggleMixin,
    CreatedByMixin,
    HoldMixin,
    ListingProvenanceMixin,
    SoftDeleteMixin,
    attach_actions,
)

if TYPE_CHECKING:  # pragma: no cover
    from app.models.tenant.initiative import Initiative
    from app.models.tenant.resource_grant import ResourceGrant


class FormAnswersPer(StrEnum):
    """What satisfies something that depends on a form: the builder's
    **Answers** setting."""

    #: Each task, event or initiative that needs the form gets its own
    #: answers: a response about it.
    item = "item"
    #: People answer once, and it counts everywhere the form is needed.
    person = "person"


def _now() -> datetime:
    return datetime.now(UTC)


def _stamp() -> Column:
    return Column(DateTime(timezone=True), nullable=False)


class Form(
    HoldMixin,
    CommentLockMixin,
    CommentsToggleMixin,
    CreatedByMixin,
    ArchiveMixin,
    ListingProvenanceMixin,
    SoftDeleteMixin,
    table=True,
):
    """A form in an initiative, or one belonging to the whole community.

    One with no initiative is a community form, held by the community forms
    plug-in's install (``ToolSpec.community_rows``): what somebody fills in on
    the way into an initiative or the community, or to ask a team they are not
    in for something. A finished form is archived, which freezes it and
    everything under it.

    Its current version is the published version with the highest number; it
    has at most one draft, the version not yet published.
    """

    __tablename__ = "forms"
    __table_args__ = (
        CheckConstraint(
            "answers_per IN ('item', 'person')", name="ck_forms_answers_per"
        ),
        # A tool row is written before anything has been shared, so it is
        # read back by no RETURNING clause: the id comes from the sequence
        # first and the INSERT stands alone. See app/db/initiative_rls.py.
        {"implicit_returning": False},
    )

    id: int | None = Field(default=None, primary_key=True)
    #: NULL for a community form.
    initiative_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("initiatives.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    name: str = Field(nullable=False, index=True, max_length=255)
    #: The introduction shown above the questions.
    description: str = Field(
        default="",
        sa_column=Column(Text, nullable=False, server_default=text("''")),
    )
    #: Responses to versions numbered below this one no longer count: a Publish
    #: that asks people who answered earlier versions to answer again sets it.
    counts_from_version: int = Field(
        default=1,
        sa_column=Column(Integer, nullable=False, server_default=text("1")),
    )
    #: Each person answers each version once, about each thing it is about;
    #: a second response is refused, and answering again is answering the
    #: current version.
    one_per_person: bool = Field(
        default=True,
        sa_column=Column(Boolean, nullable=False, server_default=text("true")),
    )
    #: "People can edit after submitting": off, a submitted response changes
    #: only once a writer sends it back; on, its respondent changes it freely.
    edit_after_submit: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=text("false")),
    )
    answers_per: FormAnswersPer = Field(
        default=FormAnswersPer.item,
        sa_column=Column(String(16), nullable=False, server_default=text("'item'")),
    )
    created_at: datetime = Field(default_factory=_now, sa_column=_stamp())
    updated_at: datetime = Field(default_factory=_now, sa_column=_stamp())

    # An initiative names its join form too, so the key is named here.
    initiative: Optional["Initiative"] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[Form.initiative_id]"}
    )
    grants: list["ResourceGrant"] = Relationship(
        sa_relationship_kwargs={
            "primaryjoin": (
                "and_(foreign(ResourceGrant.resource_id) == Form.id, "
                "ResourceGrant.resource_type == 'form')"
            ),
            "viewonly": True,
        }
    )


attach_actions(Form, Tool.form)


class FormVersion(CreatedByMixin, table=True):
    """One version of a form's questions: the draft its writers edit, or a
    published one, which is numbered and never changes again.

    ``questions`` is the form's shape: a list of sections, each with a title,
    a description and, optionally, the choice question and options that show
    it, and each holding questions. A question names the property it asks
    (one of this version's ``metadata_definitions``), whether it is required,
    its help text, and its ``key``, which every version of the question
    shares (``app.schemas.tenant.form.FormSection``).
    """

    __tablename__ = "form_versions"
    __table_args__ = (
        UniqueConstraint("form_id", "version_number", name="uq_form_versions_number"),
        # What a response's version is held to: a version of its own form.
        UniqueConstraint("id", "form_id", name="uq_form_versions_form"),
        # A form has at most one draft.
        Index(
            "uq_form_versions_draft",
            "form_id",
            unique=True,
            postgresql_where=text("published_at IS NULL"),
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    form_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("forms.id", ondelete="CASCADE"), nullable=False
        ),
    )
    #: Given at Publish; NULL while it is the draft.
    version_number: int | None = Field(
        default=None, sa_column=Column(Integer, nullable=True)
    )
    published_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: Who published it, a member's user id.
    published_by: int | None = Field(
        default=None, sa_column=Column(Integer, nullable=True)
    )
    questions: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    created_at: datetime = Field(default_factory=_now, sa_column=_stamp())
    updated_at: datetime = Field(default_factory=_now, sa_column=_stamp())


class FormResponse(
    HoldMixin, CreatedByMixin, ArchiveMixin, SoftDeleteMixin, table=True
):
    """One person's answers to one version of a form.

    The answers are values of the version's questions (``metadata_values`` on
    ``("form_response", id)``). A response is read by the person who gave it
    and by the form's writers; only its respondent writes it, and a writer may
    send it back to them as a draft or clear it. Archiving it seals it.
    """

    __tablename__ = "form_responses"
    __table_args__ = (
        Index("ix_form_responses_respondent", "form_id", "respondent_id"),
        Index("ix_form_responses_subject", "subject_kind", "subject_id"),
        # A response answers a version of its own form.
        ForeignKeyConstraint(
            ["form_version_id", "form_id"],
            ["form_versions.id", "form_versions.form_id"],
            ondelete="CASCADE",
            name="form_responses_version_of_form_fkey",
        ),
        CheckConstraint(
            "(subject_kind IS NULL) = (subject_id IS NULL)",
            name="ck_form_responses_subject",
        ),
    )
    _display_field: ClassVar[str] = "id"

    id: int | None = Field(default=None, primary_key=True)
    form_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("forms.id", ondelete="CASCADE"), nullable=False
        ),
    )
    form_version_id: int = Field(
        sa_column=Column(Integer, nullable=False, index=True),
    )
    #: Who gave it, a member's user id. The database holds it to the person
    #: writing it.
    respondent_id: int = Field(sa_column=Column(Integer, nullable=False))
    #: What it is about, as ``(kind, id)``: the item it was filled in from, or
    #: the initiative it joins. NULL for a form filled in on its own, and for
    #: every response to a form answered once per person.
    subject_kind: str | None = Field(
        default=None, sa_column=Column(String(32), nullable=True)
    )
    subject_id: int | None = Field(
        default=None, sa_column=Column(Integer, nullable=True)
    )
    #: NULL while it is a draft.
    submitted_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    created_at: datetime = Field(default_factory=_now, sa_column=_stamp())
    updated_at: datetime = Field(default_factory=_now, sa_column=_stamp())

    form: Form | None = Relationship()
