from __future__ import annotations

import re
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pydantic import AwareDatetime, ConfigDict, Field, model_validator

from app.core.identity_boundary import PersonId, with_mention_markup
from app.schemas.base import LexicalState, MentionStr, SanitizedBaseModel, TitleStr
from app.schemas.platform.user import ProfileDecorations
from app.schemas.query import PageMeta
from app.schemas.tenant.archive import ToolCan
from app.schemas.tenant.comment import CommentAuthor
from app.schemas.tenant.post_poll import PollRead, PollWrite, serialize_poll
from app.schemas.tenant.property import PropertiesOnCreate
from app.schemas.tenant.reaction import ReactionGroup
from app.schemas.tenant.resource_grant import ResourceGrantSchema, initiative_readable
from app.schemas.tenant.tool import ToolSummaryBase

if TYPE_CHECKING:  # pragma: no cover
    from app.db.guild_standing import ActorContext


# How much of a post the one-line surfaces get. Long enough to tell two
# notices apart in a recents tab, short enough that a list of them stays a
# list.
EXCERPT_CHARS = 280

# How long a notice may be. A board is read, not studied: this is roughly
# 1,500 words, which is far more than any notice needs and still short enough
# that a page of twenty stays a page. Something longer is a file, and the
# initiative already has those.
MAX_POST_TEXT_CHARS = 10_000

# A structural ceiling on the stored state, independent of how much of it is
# words. Images and files are references rather than embedded data, so a
# legitimate notice is nowhere near this; it is here so a hand-made payload of
# deeply nested empty nodes cannot be stored at all.
MAX_POST_BODY_BYTES = 256 * 1024


class PostBase(SanitizedBaseModel):
    name: str = Field(..., min_length=1, max_length=255)


class PostCreate(PostBase, PropertiesOnCreate):
    name: TitleStr = Field(..., min_length=1, max_length=255)
    initiative_id: int
    body: LexicalState = Field(default_factory=dict)
    """The notice's text, as the editor stores it (Lexical JSON). It may be empty."""
    tag_ids: list[int] | None = None
    grants: list[ResourceGrantSchema] = Field(default_factory=initiative_readable)
    """Who it is shared with, as ``PUT …/grants`` takes it. Omitted, every member of the
    initiative can read it."""
    scheduled_for: AwareDatetime | None = None
    """When the notice goes up. Omitted, or in the past, it goes up now. Until then only
    the people who could edit it see it, and nobody is told."""
    poll: PollWrite | None = None
    """The question the notice asks, if it asks one."""


class PostUpdate(SanitizedBaseModel):
    name: TitleStr | None = Field(default=None, min_length=1, max_length=255)
    body: LexicalState | None = None
    """The notice's text, as the editor stores it (Lexical JSON)."""
    scheduled_for: AwareDatetime | None = None
    """Move a schedule not yet reached. ``null`` publishes the draft now. Refused once
    the notice is up."""


class PostReactionSettings(SanitizedBaseModel):
    """The reactions switch on one notice — the body and the reply of
    ``PUT /posts/{post_id}/reactions``.

    The comment switch has a generic route because every tool is commentable;
    this one does not, because only a post takes reactions of its own.
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    reactions_enabled: bool


class PostPinUpdate(SanitizedBaseModel):
    """Pin or unpin one post. ``pinned`` false clears the expiry with it —
    an expiry belongs to a pin, and keeping a stale one around would silently
    apply to the next pin."""

    pinned: bool = True
    """Whether it is pinned."""
    expires_at: AwareDatetime | None = None
    """When the pin ends, in the future. Omitted, it stays until it is taken off."""

    @model_validator(mode="after")
    def validate_expiry(self) -> PostPinUpdate:
        if not self.pinned and self.expires_at is not None:
            raise ValueError("An expiry only means something on a pin")
        return self


class PostSummary(PostBase, ToolSummaryBase[ToolCan]):
    """A post without its body — for the surfaces that show one in a line.

    The board is not one of them: it renders notices, so its list returns
    :class:`PostRead`. This shape is for the guild-wide table, recents, and
    anywhere else a post is a row rather than a thing being read.
    """

    initiative_id: int

    author: CommentAuthor | None = None
    """Who wrote it."""
    #: The first line or so of the body as plain text. Derived on the way out,
    #: never stored — the body is the truth, and a stored copy would go stale
    #: the first time somebody edited it.
    excerpt: MentionStr = ""
    """The body's opening words, as plain text."""
    pinned_at: datetime | None = None
    """When it was pinned."""
    pinned_by: PersonId | None = None
    """Who pinned it."""
    pin_expires_at: datetime | None = None
    """When the pin ends; ``null`` for one that stays."""
    is_pinned: bool = False
    """Whether it is pinned now."""
    published_at: datetime | None = None
    """When the notice went up; ``null`` while it is still a scheduled draft."""
    scheduled_for: datetime | None = None
    """When it is, or was, due to go up."""
    is_published: bool = True
    """Whether it is up."""
    is_read: bool = False
    """Whether the reader has read it."""
    read_count: int = 0
    """How many people have read it."""
    reactions_enabled: bool = True
    """Whether it takes reactions. Off, the ones already on it are kept."""
    comments_locked_at: datetime | None = None
    """When a moderator closed its comments, which can then only be read; ``null`` while
    they are open."""
    comment_count: int = 0
    """How many comments it has."""
    reactions: list[ReactionGroup] = Field(default_factory=list)
    """The reactions to it, grouped by emoji."""

    @classmethod
    def derived_fields(
        cls, row: Any, *, context: ActorContext, user_id: int | None
    ) -> dict[str, Any]:
        # Local import avoids a schema -> service import cycle.
        from app.services.tenant import reactions as reactions_service

        reaction_rows = getattr(row, "_reactions", None)
        return {
            "author": row.creator,
            "excerpt": post_excerpt(row.body),
            "is_pinned": row.is_pinned_now(),
            "reactions": (
                reactions_service.summarize(reaction_rows, viewer_id=user_id)
                if reaction_rows and row.reactions_enabled
                else []
            ),
        }


class PostRead(PostSummary):
    body: LexicalState = Field(default_factory=dict)
    """The notice's text, as the editor stores it (Lexical JSON)."""
    #: The question this notice asks, if it asks one — tallies, this reader's
    #: own ballot and all. Carried with the post rather than fetched per card:
    #: a board renders its polls, and five cards must not be five more requests.
    #: Absent from :class:`PostSummary` on purpose — a one-line surface shows a
    #: notice, not a ballot paper.
    poll: PollRead | None = None
    """The question this notice asks, if it asks one, with the reader's own answer."""

    @classmethod
    def derived_fields(
        cls, row: Any, *, context: ActorContext, user_id: int | None
    ) -> dict[str, Any]:
        poll = getattr(row, "poll", None)
        return {
            **super().derived_fields(row, context=context, user_id=user_id),
            "poll": serialize_poll(poll) if poll is not None else None,
        }


#: How many notices one "I have seen these" request may carry. A page of the
#: board is twenty; this leaves room for a reader who scrolled several pages
#: before the batch flushed, and refuses a list nobody's screen produced.
MAX_READ_MARKS = 200


class PostReadMarks(SanitizedBaseModel):
    """The notices a reader has just had on screen."""

    post_ids: list[int] = Field(..., min_length=1, max_length=MAX_READ_MARKS)


class PostReadReceipt(SanitizedBaseModel):
    """How many of them were not already read. The client does not need this to
    render anything — it is what makes the call answerable and testable."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    marked: int = 0


class PostReader(SanitizedBaseModel):
    """One person on a notice's roster, named the way reactors are named."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    discriminator: int
    display_name: str | None = None
    avatar_url: str | None = None
    profile_decorations: ProfileDecorations = Field(default_factory=ProfileDecorations)
    """What they wear around their picture."""
    read_at: datetime | None = None
    """When they read it; absent for somebody who has not."""


class PostReaders(SanitizedBaseModel):
    """Who has read a notice and who it is still waiting on.

    "Waiting" is the people the notice was *shared with*, not everybody in the
    initiative: a board of a hundred where a notice went to five is not
    ninety-five people ignoring it. The author is in neither list — writing a
    notice is not reading it.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    read: list[PostReader] = Field(default_factory=list)
    unread: list[PostReader] = Field(default_factory=list)


def post_reader(profile: Any, *, read_at: datetime | None = None) -> PostReader:
    """One roster entry from a member profile. Built through the model rather
    than copied onto it, so the guild's name-visibility rule runs."""
    return PostReader(
        id=profile.id,
        username=profile.username,
        discriminator=profile.discriminator,
        display_name=getattr(profile, "display_name", None),
        avatar_url=getattr(profile, "avatar_url", None),
        profile_decorations=ProfileDecorations.model_validate(
            getattr(profile, "profile_decorations", None) or {}
        ),
        read_at=read_at,
    )


class PostListResponse(PageMeta):
    items: list[PostRead]


def post_text(body: Any) -> str:
    """The words in a Lexical editor state, whitespace-collapsed.

    Walks every node collecting ``text``, which is where a text node, a
    mention and a smart chip's label all keep their words — the same field the
    search extractor reads in SQL, so a post reads the same way in a search
    result, in a recents tab, and to the length check. Anything with no words
    of its own (an image, a divider) contributes nothing rather than a
    placeholder.
    """
    parts: list[str] = []

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        text = node.get("text")
        if isinstance(text, str) and text:
            parts.append(text)
        children = node.get("children")
        if isinstance(children, list):
            for child in children:
                walk(child)

    if isinstance(body, dict):
        walk(body.get("root"))

    return " ".join(" ".join(parts).split())


def post_body_too_long(body: Any) -> bool:
    """Whether a body breaks either ceiling a post is held to.

    THE rule, in one place, because there are two ways in — the endpoints and
    an import — and they were allowed to disagree once already: the envelope
    checked the character count and let a large, low-text Lexical structure
    through, which the endpoints would then refuse to save again.

    Two ceilings because they answer different questions. The character count
    is the product rule — a board is read, not studied, and something this long
    is a file. The byte size is structural, and independent of how much of
    it is words: images and files are references rather than embedded data, so
    a legitimate notice is nowhere near it and only a hand-made payload of
    deeply nested empty nodes trips it.
    """
    import json

    clean = body or {}
    if len(post_text(clean)) > MAX_POST_TEXT_CHARS:
        return True
    return len(json.dumps(clean).encode("utf-8")) > MAX_POST_BODY_BYTES


#: A mention the excerpt's cut goes through.
_CUT_MENTION = re.compile(r"@\[\]\(\d*$")


def post_excerpt(body: Any, *, limit: int = EXCERPT_CHARS) -> str:
    """The first line or so of a post, for the surfaces that show one in a
    line — recents, search, the guild table. A mention reads as its markdown,
    ``@[](42)``, which the client names."""
    joined = post_text(with_mention_markup(body))
    if len(joined) <= limit:
        return joined
    # Cut on a word boundary where there is one nearby, so the excerpt does not
    # end mid-word, and leave out a mention the cut goes through.
    cut = joined[: limit - 1]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return _CUT_MENTION.sub("", cut) + "…"
