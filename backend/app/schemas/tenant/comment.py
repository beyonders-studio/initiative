from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import (
    ConfigDict,
    Field,
    computed_field,
    field_validator,
)

from app.core.identity_boundary import PersonId
from app.core.moderation import RemovalReason
from app.core.tools import COMMENT_TARGETS
from app.models.platform.user import Presence
from app.models.tenant.comment import (
    QUOTE_LENGTH,
    SUGGESTION_ID_LENGTH,
    CommentAudience,
)
from app.schemas.base import (
    RichMentionStr,
    RichTextStr,
    SanitizedBaseModel,
    reject_null,
)
from app.schemas.platform.user import PersonShape, ProfileDecorations
from app.schemas.tenant.created_by import CreatedByRead
from app.schemas.tenant.reaction import ReactionGroup
from app.services.platform import presence


class CommentAuthor(PersonShape):
    """Who wrote a comment.

    An address never reaches a community, so there is none here; the handle names
    the author, and ``display_name`` is the name they set in this community.

    It carries what a picture needs to be drawn the way it is drawn everywhere
    else — the decorations and how they are appearing — because a comment is
    one of the places a person appears at a size where both are legible.
    Neither is private: the same two are on the public profile.
    """

    model_config = ConfigDict(from_attributes=True)

    id: PersonId
    username: str
    discriminator: int
    display_name: str | None = None
    avatar_url: str | None = None
    profile_decorations: ProfileDecorations = Field(default_factory=ProfileDecorations)

    @computed_field(return_type=Presence)  # type: ignore[misc]
    @property
    def presence(self) -> Presence:
        """How they appear, at the moment this was serialized.

        Computed rather than stamped by each endpoint: a comment author is
        built in nine places, and what a reader is shown is not a column
        anything could select — it is what the account picked narrowed by which
        sockets are open. So it is read where the shape is made rather than
        passed down to it.
        """
        return presence.online.presence_of(self.id)


def _words(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("Content is required")
    return normalized


class CommentBase(SanitizedBaseModel):
    content: RichMentionStr

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        return _words(value)


#: What a comment can be said on: every tool, and the kinds inside one that
#: hold a conversation of their own. Derived from the registry: a new subject
#: joins by existing.
CommentSubject = Enum(
    "CommentSubject", [(target, target) for target in COMMENT_TARGETS], type=str
)


class CommentCreate(CommentBase):
    """A comment, and what it is said on."""

    subject_type: str
    """The kind of thing to comment on."""
    subject_id: int = Field(gt=0)
    """Which one."""
    parent_comment_id: int | None = Field(default=None, gt=0)
    """The comment it replies to."""
    audience: CommentAudience = CommentAudience.members
    """Who it is said to. ``filer`` only on an operations case somebody filed, where it
    is the reply they are shown; ``editors`` on a suggestion or on selected words in a
    document, with ``suggestion_id``; ``members`` everywhere else."""
    suggestion_id: str | None = Field(
        default=None, min_length=1, max_length=SUGGESTION_ID_LENGTH
    )
    """The suggestion or the words a comment said to the editors is about, by the id the
    document's text marks them with."""
    # Kept verbatim: words in a document may read as markup, and are shown as text.
    quote: RichTextStr | None = Field(
        default=None, min_length=1, max_length=QUOTE_LENGTH
    )
    """The selected words, on the first ``editors`` comment about them. Leave it out on a
    reply and on a suggestion."""


class ToolCommentSettings(SanitizedBaseModel):
    """The comment switch on one tool entity — the body and the reply of the
    generic ``PUT /tools/{tool}/{tool_id}/comments`` route."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    comments_enabled: bool


class CommentUpdate(SanitizedBaseModel):
    """A change to a comment. What is left out stays as it is."""

    content: RichMentionStr | None = None
    """What it says, which only its author can change."""
    resolved: bool | None = None
    """``true`` resolves the conversation on selected words that this comment started, and
    ``false`` reopens it. Anyone who can edit the document can do either."""

    _required = reject_null("content", "resolved")
    _content = field_validator("content")(_words)


class RemovedBy(str, Enum):
    """Who took a comment out of the conversation."""

    #: A moderator, with a reason.
    moderator = "moderator"
    #: The person who wrote it.
    author = "author"


class CommentRemoval(SanitizedBaseModel):
    """What a tombstone says in place of a comment: who took it out, and,
    for a moderator, why. Never what it said, or who wrote it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    by: RemovedBy
    """Who took it down."""
    reason: RemovalReason | None = None
    """Why, when a moderator did."""


class CommentRead(CommentBase, CreatedByRead):
    """One comment, and what it is said on."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    subject_type: str
    """The kind of thing it is on."""
    subject_id: int
    """Which one."""
    parent_comment_id: int | None = None
    """The comment it replies to; ``null`` for one that starts a thread."""
    created_at: datetime
    updated_at: datetime | None = None
    author: CommentAuthor | None = None
    """The person who wrote it."""
    imported_author_name: str | None = None
    """Who wrote it where it was imported from, when nobody here matched them; ``null``
    for one written here."""
    imported_from: str | None = None
    """The file it came from, by its name, for one a converted document brought;
    ``null`` for any other."""
    # Reactions ride along with the comment rather than costing a request per
    # row: a thread renders its chips from one list call. Empty until the
    # loader stamps them (see ``comments_service.attach_reactions``).
    reactions: list[ReactionGroup] = Field(default_factory=list)
    """The reactions to it, grouped by emoji."""
    can_remove: bool = False
    """Whether the reader may delete this comment, which only its author can."""
    removed: CommentRemoval | None = None
    """Set on a comment a moderator took down, or one its author deleted that has
    replies. Its content is empty, and it names no author."""
    audience: CommentAudience = CommentAudience.members
    """Who it is said to. ``filer`` on the part of an operations case that is said to
    the person who filed it; ``editors`` on a conversation about a suggestion or
    selected words; ``members`` on everything else."""
    suggestion_id: str | None = None
    """The suggestion or the words an ``editors`` comment is about."""
    quote: RichTextStr | None = None
    """The words a conversation is on, as they were when it began, on its first comment;
    ``null`` on every other comment."""
    resolved_at: datetime | None = None
    """When the conversation this comment started was resolved; ``null`` while it is
    open."""
    system_kind: str | None = None
    """What kind of note this is, for one Initiative wrote on an operations case;
    ``null`` for what a person or a plug-in wrote."""

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        """Read back as stored: a tombstone's is empty."""
        return value


class CommentListResponse(SanitizedBaseModel):
    """One page of a thread: ``limit`` conversations, newest first, each with
    every reply under it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    comments: list[CommentRead]
    """The page's comments, in the order they were written."""
    next_cursor: str | None = None
    """The next page, or null at the end of the thread."""
    locked: bool = False
    """Whether a moderator closed the thread: it can be read, and only moderators add to
    it."""
    can_moderate: bool = False
    """Whether the reader moderates the thread's initiative: they take comments down,
    and write in a locked thread."""


class RecentActivityEntry(SanitizedBaseModel):
    # Same as the other read schemas here: a field with a default is still
    # always sent, so the generated client should see it as present rather than
    # optional.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    comment_id: int
    content: RichTextStr
    created_at: datetime
    author: CommentAuthor | None = None
    project_id: int | None = None
    """The project a commented task is in; ``null`` for anything else."""
    project_name: str | None = None
    entity_type: str | None = None
    """The kind of what the comment is on."""
    entity_id: int | None = None
    entity_name: str | None = None
    initiative_id: int | None = None
    """The initiative what was commented on is in; ``null`` where it is gone, can't be
    read, or belongs to the whole community."""
    reactions: list[ReactionGroup] = Field(default_factory=list)
    """The reactions to the comment, grouped by emoji."""
