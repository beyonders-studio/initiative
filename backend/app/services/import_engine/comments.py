"""Writing what was said on an imported item, for every kind that takes
comments.

A comment crosses as text, its author's handle and name, when it was said,
and the ref of the comment it answers, whatever it was said on: a task in a
project's envelope, a page in a wiki's, or any other item in a backup's
activity file (``import_engine.backup_extras``). One writer serves all of
them, so a comment arrives the same way wherever it was said.

Authorship follows the rule a comment's model states: the account the people
step mapped the handle to, else a member of the target initiative with that
exact handle (``people.quoted_account``). Anybody else's words are written by
the importer with the source's name beside them, never under somebody else's
face.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.search import SearchEntityType
from app.models.tenant._mixins import ActorKind
from app.models.tenant.comment import Comment, CommentAudience
from app.services.import_engine.context import ImportContext
from app.services.import_engine.links import links_to_pages
from app.services.import_engine.mentions import place_markdown_mentions
from app.services.import_engine.people import PeopleMap, quoted_account
from app.services.import_engine.references import (
    has_source_references,
    note_or_settle,
)

#: What ``comments.imported_author_name`` holds.
_MAX_AUTHOR_NAME = 200


@dataclass(frozen=True)
class ImportedComment:
    """One comment as an envelope or an activity file carries it: its body as
    the comment stores it (markdown, its mentions as ``@<handle>``)."""

    body: str
    author_handle: str | None = None
    author_name: str | None = None
    created_at: datetime | None = None
    #: What it was called where it came from, and the one it answers. Refs
    #: live for one job.
    external_ref: str | None = None
    reply_to_ref: str | None = None
    mention_handles: list[str] = field(default_factory=list)
    #: For one said to a document's editors about its words: the id the words
    #: are marked with. The comment that begins the conversation has the words
    #: too, and when it was resolved, if it was.
    words_id: str | None = None
    quote: str | None = None
    resolved_at: datetime | None = None
    #: The file it came from, by its name.
    imported_from: str | None = None


def comment_author(
    handle: str | None,
    name: str | None,
    *,
    context: ImportContext | None,
    member_handles: Mapping[str, int],
    importer_id: int,
) -> tuple[int, str | None]:
    """Who a comment belongs to here, and the source's name to show beside
    it when that is nobody: the account a handle was mapped to or matches
    exactly in the initiative, else the importer with the name."""
    account = quoted_account(
        handle,
        people=context.people if context is not None else PeopleMap(),
        member_handles=member_handles,
    )
    if account is not None:
        return account, None
    source_name = (name or handle or "").strip()
    return importer_id, source_name[:_MAX_AUTHOR_NAME] or None


def _written_before(context: ImportContext | None, ref: str | None) -> int | None:
    """The comment this job wrote under ``ref`` before the thread it is
    writing now, if it did."""
    if context is None or ref is None:
        return None
    endpoint = context.links.lookup(ref)
    if endpoint is None or endpoint.kind != SearchEntityType.comment:
        return None
    return endpoint.id


async def write_comments(
    session: AsyncSession,
    *,
    subject_type: str,
    subject_id: int,
    comments: Iterable[ImportedComment],
    context: ImportContext | None,
    member_handles: Mapping[str, int],
    importer_id: int,
) -> int:
    """Write ``comments``, oldest first, as the thread of the
    ``subject_type`` row ``subject_id``, and return how many were written.

    A reply hangs under the comment it answers where the job wrote that too,
    in this thread or before it (a long thread goes on across the parts of a
    scope's activity, ``export.backup_extras.bounded_parts``), and stands on
    its own where it did not. Each comment joins the job's ref map under the
    ref it came with, so what was said about it — a reaction, a reply in a
    later part — finds it. Its mentions are linked as its author is placed,
    and what its body names by an exported ref is placed once the job has
    written everything."""
    thread = list(comments)
    answered = {c.reply_to_ref for c in thread if c.reply_to_ref is not None}
    written: dict[str, int] = {}
    made: list[tuple[Comment, ImportedComment]] = []
    for imported in thread:
        body = (imported.body or "").strip()
        if not body:
            continue
        author_id, source_name = comment_author(
            imported.author_handle,
            imported.author_name,
            context=context,
            member_handles=member_handles,
            importer_id=importer_id,
        )
        comment = Comment(
            subject_type=subject_type,
            subject_id=subject_id,
            content=place_markdown_mentions(
                body,
                imported.mention_handles,
                context=context,
                initiative_member_handles=dict(member_handles),
            )
            or body,
            created_by=author_id,
            created_by_kind=ActorKind.member,
            imported_author_name=source_name,
            parent_comment_id=written.get(imported.reply_to_ref or "")
            or _written_before(context, imported.reply_to_ref),
            created_at=imported.created_at or datetime.now(UTC),
            audience=CommentAudience.editors
            if imported.words_id
            else CommentAudience.members,
            suggestion_id=imported.words_id,
            quote=imported.quote,
            resolved_at=imported.resolved_at,
            imported_from=imported.imported_from,
        )
        session.add(comment)
        made.append((comment, imported))
        ref = imported.external_ref
        if ref is not None and ref in answered and ref not in written:
            # Only a comment something answers is flushed for its id here.
            await session.flush()
            written[ref] = comment.id  # ty: ignore[invalid-assignment] — persisted row, id is set
    if not made:
        return 0
    await session.flush()
    for comment, imported in made:
        if context is not None and links_to_pages(comment.content):
            context.links.note_body(SearchEntityType.comment, comment.id)
        if has_source_references(comment.content):
            comment.content = note_or_settle(
                context, SearchEntityType.comment, comment.id, comment.content
            )
        if context is not None:
            context.links.register(
                imported.external_ref, SearchEntityType.comment, comment.id
            )
    return len(made)
