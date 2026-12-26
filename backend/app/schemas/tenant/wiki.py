from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Any

from pydantic import AliasChoices, ConfigDict, Field

from app.core.identity_boundary import GuildId
from app.models.tenant.wiki import WikiPageOrder, WikiReadingWidth
from app.schemas.base import LexicalState, MentionStr, SanitizedBaseModel, TitleStr
from app.schemas.color import ColorStr
from app.schemas.query import PageMeta
from app.schemas.tenant.archive import ToolCan
from app.schemas.tenant.brand import Theme, ThemeWrite
from app.schemas.tenant.created_by import CreatedByRead
from app.schemas.tenant.file import smart_link_url
from app.schemas.tenant.folder import FolderOnCreate, FolderSummaryBase
from app.schemas.tenant.property import (
    PropertiesOnCreate,
    PropertiesOnUpdate,
    PropertySummary,
    annotated_properties,
)
from app.schemas.tenant.resource_grant import ResourceGrantSchema, initiative_readable
from app.schemas.tenant.share_request import HiddenFiles
from app.schemas.tenant.tag import TagSummary, annotated_tags
from app.schemas.tenant.tool import from_row

if TYPE_CHECKING:  # pragma: no cover
    from app.db.guild_standing import ActorContext


class WikiBase(SanitizedBaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: MentionStr | None = Field(default=None, max_length=2000)


class WikiCreate(WikiBase, FolderOnCreate):
    name: TitleStr = Field(..., min_length=1, max_length=255)
    initiative_id: int
    tag_ids: list[int] | None = None
    grants: list[ResourceGrantSchema] = Field(default_factory=initiative_readable)
    """Who it is shared with, as ``PUT …/grants`` takes it. Omitted, every member of the
    initiative can read it."""


class WikiSettings(SanitizedBaseModel):
    """What a wiki is *for*, as the handful of choices that differ.

    Every field is optional on the way in and only what is sent is written, so
    one switch is one request rather than a whole form.
    """

    page_order: WikiPageOrder | None = None
    """How pages side by side are ordered."""
    contents_depth: int | None = Field(default=None, ge=2, le=4)
    """How many heading levels a page's contents show, 2 to 4."""
    show_connections: bool | None = None
    """Whether a page shows what links to it."""
    show_updated_at: bool | None = None
    """Whether pages show when they last changed."""
    reading_width: WikiReadingWidth | None = None
    """Whether a page's body fills the screen or holds to a reading measure."""
    accent_color: ColorStr = None
    """The wiki's own accent color; ``null`` or empty for the app's."""
    template_page_id: int | None = None
    """The page every new one starts as a copy of; ``null`` for none. One of this wiki's
    own."""


class WikiUpdate(WikiSettings):
    name: TitleStr | None = Field(default=None, min_length=1, max_length=255)
    description: MentionStr | None = Field(default=None, max_length=2000)
    home_page_id: int | None = None
    """The page the wiki opens on, one of its own. ``null`` opens it on
    the first one."""
    theme: ThemeWrite | None = None
    """The theme every page in it is drawn in; ``null`` puts them on the
    community's brand."""


class WikiSummary(WikiBase, FolderSummaryBase[ToolCan]):
    initiative_id: int
    home_page_id: int | None = None
    """The page it opens on, or ``null`` where none was chosen."""
    page_order: WikiPageOrder = WikiPageOrder.manual
    """How pages side by side are ordered."""
    contents_depth: int = 3
    """How many heading levels a page's contents show."""
    show_connections: bool = True
    """Whether pages show what links to them."""
    show_updated_at: bool = True
    """Whether pages show when they last changed."""
    reading_width: WikiReadingWidth = WikiReadingWidth.wide
    """How wide a page's text is."""
    accent_color: str | None = None
    """The wiki's own accent color; ``null`` for the app's."""
    template_page_id: int | None = None
    """The page every new one starts as a copy of; ``null`` for none."""
    comment_count: int = 0


class WikiRead(WikiSummary):
    """A wiki on its own page: its summary, and the files filed in it the
    reader knows are there and can't open. The pages are fetched as a tree of
    their own, because a wiki is navigated rather than read end to end."""

    theme: Theme | None = None
    """Its pages' theme, or ``null`` when they are drawn in the community's
    brand."""
    hidden_files: HiddenFiles = Field(default_factory=HiddenFiles)
    """The files in it the reader can't open."""


class WikiListResponse(PageMeta):
    items: list[WikiSummary]


class WikiPageCreate(PropertiesOnCreate):
    title: TitleStr | None = Field(default=None, max_length=255)
    """Its name. Omitted, it has none yet."""
    parent_page_id: int | None = None
    """The page to file it under. Omitted, the top of the wiki."""
    is_draft: bool = True
    """Whether it starts as a draft."""
    content: LexicalState | None = None
    """What it starts with, as the editor stores it (Lexical JSON)."""
    tag_ids: list[int] | None = None


class WikiPageUpdate(PropertiesOnUpdate):
    """A change to one page.

    Every field is optional and only what is sent is written, so renaming a
    page is the same request shape as editing its body.
    """

    title: TitleStr | None = Field(default=None, min_length=1, max_length=255)
    is_draft: bool | None = None
    """Whether it is a draft."""
    content: LexicalState | None = None
    """Its text, as the editor stores it (Lexical JSON)."""
    content_version: str | None = None
    """The ``content_version`` of the read this ``content`` was made from. Given and
    still current, the write merges in, into a live editing session too; given and out
    of date, it is refused with ``*_CONTENT_CHANGED``. Left out, a live session refuses
    the write."""
    replaces_suggestions: bool = False
    """The content is a version put back from history, which holds its own suggestions:
    it replaces the document's suggestions too. Left out, a block the content leaves
    alone keeps the suggestions in it."""
    tag_ids: list[int] | None = None


class WikiPageMove(SanitizedBaseModel):
    """Where a page should sit after a drag — two facts, sent together.

    What it is filed under and where it sits among what else is filed there.
    One request, because a drag is one gesture and half of it landing is a
    tree nobody arranged.
    """

    parent_page_id: int | None = None
    """The page to file it under. Omitted, the top of the wiki."""
    position: int = Field(default=0, ge=0)
    """Its place among the pages filed there, from 0. One past the end puts it last."""
    wiki_id: int | None = None
    """The wiki to place it in, where that is another it is part of. Omitted, its own."""


class WikiPageKind(str, Enum):
    """What a row in a wiki's navigation actually is.

    A wiki holds pages of its own and files somebody put in it. The second
    kind is a file still — it is not copied in, it keeps its own address,
    its own sharing and its own history — so the navigation has to say which it
    is looking at rather than pretend they are the same row.
    """

    #: A page belonging to this wiki, written here.
    page = "page"
    #: A file placed in this wiki by a ``part_of`` edge.
    file = "file"


class WikiPageHeading(SanitizedBaseModel):
    """One heading written on a page.

    Carried with the page rather than read from an editor: the navigation draws
    the headings of every page in a wiki, and only one of them is ever open.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    text: str
    """What it says."""
    level: int
    """1 to 6."""
    anchor: str
    """The heading's own ``id`` on the page, for a link to it."""


class WikiPageSummary(CreatedByRead):
    """One page as the navigation draws it — no body.

    The navigation renders every page of a wiki at once, so this carries what a
    row needs and nothing that would make the payload grow with what people
    have written.
    """

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    wiki_id: int
    """The wiki it is in, which is not the one listed where the page is only part of
    that one."""
    community_id: GuildId = Field(
        validation_alias=AliasChoices("community_id", "guild_id")
    )
    kind: WikiPageKind = WikiPageKind.page
    """Whether it is a page or a file. The two have ids of their own, so one of each may
    share a number."""
    parent_page_id: int | None = None
    """The page it is filed under; ``null`` at the top."""
    position: int = 0
    is_draft: bool = False
    """Whether it is a draft. A file never is."""
    title: str
    slug: str
    """Its name in its address."""
    created_at: datetime
    updated_at: datetime
    headings: list[WikiPageHeading] = Field(default_factory=list)
    """The headings on the page."""
    tags: list[TagSummary] = Field(default_factory=list)
    properties: list[PropertySummary] = Field(default_factory=list)
    file_type: str | None = None
    """For a file, what kind of file it is; ``null`` for a page."""
    file_content_type: str | None = None
    original_filename: str | None = None
    smart_link_url: str | None = None
    """For a smart link, the address it points at."""


class WikiPageRead(WikiPageSummary):
    """One page, opened."""

    content: LexicalState = Field(default_factory=dict)
    content_version: str | None = None
    """The version of ``content`` this read returns. Send it back with a ``PATCH`` of
    ``content`` so the write merges into the body only if nobody has changed it since.
    ``null`` when the body was left out."""
    comments_locked_at: datetime | None = None
    """When a moderator closed its comments, which can then only be read; ``null`` while
    they are open."""


class WikiPageTree(SanitizedBaseModel):
    """Every page of a wiki, in reading order — each page, then what is filed
    under it.

    Flat on the wire and a tree by ``parent_page_id``: the navigation draws all
    of it at once, and the order it arrives in is the order it reads in.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    items: list[WikiPageSummary]


def serialize_wiki_page_summary(
    page: Any,
    *,
    context: ActorContext,
    heading_nodes: list | None = None,
    **placed: int | None,
) -> WikiPageSummary:
    """A page as a row. ``heading_nodes`` are its headings as the tree read
    them (``wikis.heading_nodes``), in place of its body, and ``placed`` where
    a wiki it is part of files it, in place of its own wiki's."""
    from app.services.tenant.wikis import page_headings

    headings = page_headings(page.content if heading_nodes is None else heading_nodes)
    return from_row(
        WikiPageSummary,
        page,
        guild_id=context.guild_id,
        headings=[WikiPageHeading(**h) for h in headings],
        tags=annotated_tags(page),
        properties=annotated_properties(page),
        **placed,
    )


def serialize_file_as_page(
    file: Any,
    *,
    context: ActorContext,
    wiki_id: int,
    position: int,
    heading_nodes: list,
    parent_page_id: int | None = None,
) -> WikiPageSummary:
    """A file, as the wiki's navigation draws it.

    Everything a row needs, read off the file itself — including its
    headings (``heading_nodes``, as the tree read them), so a file in a
    wiki opens in the sidebar exactly as a page written here does.
    """
    from app.services.tenant.names import slugify
    from app.services.tenant.wikis import page_headings

    return WikiPageSummary(
        id=file.id,
        wiki_id=wiki_id,
        community_id=context.guild_id,
        kind=WikiPageKind.file,
        parent_page_id=parent_page_id,
        position=position,
        is_draft=False,
        title=file.name,
        slug=slugify(file.name, fallback=f"file-{file.id}"),
        created_by=file.created_by,
        created_by_kind=file.created_by_kind,
        created_at=file.created_at,
        updated_at=file.updated_at,
        headings=[WikiPageHeading(**h) for h in page_headings(heading_nodes)],
        file_type=getattr(file.file_type, "value", file.file_type),
        file_content_type=getattr(file.current_version, "file_content_type", None),
        original_filename=getattr(file.current_version, "original_filename", None),
        smart_link_url=smart_link_url(file),
    )


def serialize_wiki_page(page: Any, *, context: ActorContext) -> WikiPageRead:
    return WikiPageRead(
        **serialize_wiki_page_summary(page, context=context).model_dump(),
        content=page.content or {},
    )
