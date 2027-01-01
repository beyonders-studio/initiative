from __future__ import annotations

from datetime import datetime
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    Literal,
)

from pydantic import ConfigDict, Field, computed_field

from app.core.file_types import FileKind, FileType, spec_of, type_of_media
from app.core.identity_boundary import UPLOAD_PATH
from app.schemas.base import LexicalState, RawTextStr, SanitizedBaseModel
from app.schemas.platform.user import UserPublic
from app.schemas.query import PageMeta
from app.schemas.tenant.archive import ToolCan
from app.schemas.tenant.brand import Theme, ThemeWrite
from app.schemas.tenant.created_by import CreatedByRead
from app.schemas.tenant.folder import FolderOnCreate, FolderSummaryBase
from app.schemas.tenant.import_job import BackupPlanPerson
from app.schemas.tenant.initiative import InitiativeSummary
from app.schemas.tenant.ownership import OwnerPluginSummary, owner_profile
from app.schemas.tenant.resource_grant import ResourceGrantSchema, initiative_readable
from app.schemas.tenant.tool import serialize_tool

if TYPE_CHECKING:  # pragma: no cover
    from app.db.guild_standing import ActorContext
    from app.models.tenant.file import File

#: One sheet of a workbook, in the canonical shape
#: ``normalize_spreadsheet_content`` produces.
SpreadsheetSheet = dict[str, Any]


class FileBase(SanitizedBaseModel):
    name: str
    initiative_id: int
    featured_image_url: str | None = None
    """The picture shown for it on a card."""
    is_template: bool = False


class FileCreate(FileBase, FolderOnCreate):
    content: LexicalState | None = Field(default_factory=dict)
    """What it starts with: for a document, the editor's state (Lexical JSON)."""
    file_type: Literal[
        FileType.lexical,
        FileType.excalidraw,
        FileType.url,
        FileType.sheet,
    ] = FileType.lexical
    """The kind of file. An uploaded one is made with ``POST /files/upload``."""
    grants: list[ResourceGrantSchema] = Field(default_factory=initiative_readable)
    """Who it is shared with, as ``PUT …/grants`` takes it."""


class FileUploadSharing(SanitizedBaseModel):
    """An upload's sharing, read from its form as a create's body is read, so a
    plug-in shares on upload only what it sent."""

    grants: list[ResourceGrantSchema] = Field(default_factory=initiative_readable)


class FileUpdate(SanitizedBaseModel):
    name: str | None = None
    content: LexicalState | None = None
    """Its new content: for a document, the editor's state (Lexical JSON)."""
    content_version: str | None = None
    """The ``content_version`` of the read this ``content`` was made from. Given and
    still current, the write merges in, into a live editing session too; given and out
    of date, it is refused with ``*_CONTENT_CHANGED``. Left out, a live session refuses
    the write."""
    replaces_suggestions: bool = False
    """The content is a version put back from history, which holds its own suggestions:
    it replaces the document's suggestions too. Left out, a block the content leaves
    alone keeps the suggestions in it."""
    featured_image_url: str | None = None
    """The picture shown for it on a card."""
    is_template: bool | None = None
    theme: ThemeWrite | None = None
    """A document's or a spreadsheet's theme; ``null`` puts it on the
    community's brand."""
    current_version_id: int | None = None
    """One of an uploaded file's versions, to show again: restoring an earlier version,
    with the later ones kept."""


class FileSummary(FileBase, FolderSummaryBase[ToolCan]):
    initiative_id: int
    # ``validate_by_name`` so ``derived_fields`` can set ``owner`` and
    # ``owner_plugin`` by name; their aliases keep ``from_attributes`` from reading
    # an ORM relationship.
    model_config = ConfigDict(validate_by_name=True)

    initiative: InitiativeSummary | None = None
    """The initiative it is in."""
    owner: UserPublic | None = Field(default=None, validation_alias="owner_source")
    """The person who owns the file; ``null`` when a plug-in owns it, or nobody does."""
    owner_plugin: OwnerPluginSummary | None = Field(
        default=None, validation_alias="owner_plugin_source"
    )
    """The installed plug-in that owns the file; ``null`` when a person owns it, or
    nobody does."""
    #: ``FileBase``'s, marked here: a request takes it as it is.
    featured_image_url: Annotated[str | None, UPLOAD_PATH] = None
    """The picture shown for it on a card."""
    comment_count: int = 0
    file_type: FileType = FileType.lexical
    """What kind of file it is."""
    file_url: Annotated[str | None, UPLOAD_PATH] = None
    """Where to fetch an uploaded file's current version."""
    file_content_type: str | None = None
    file_size: int | None = None
    original_filename: str | None = None
    thumbnail_url: Annotated[str | None, UPLOAD_PATH] = None
    """A smaller picture of an uploaded picture, for a card; ``null`` until the app has
    drawn it, and for every other type."""
    width: int | None = None
    """An uploaded picture's size in pixels, turned upright; ``null`` until the app has
    drawn its thumbnail, and for every other type."""
    height: int | None = None
    """The picture's height, in pixels."""
    # Smart-link URL surfaced on the summary so cards can render the
    # provider-specific icon without fetching the full content JSONB.
    # Only populated when file_type == "url".
    smart_link_url: str | None = None
    """The address a smart link points at; ``null`` for any other kind."""

    @computed_field
    @property
    def kind(self) -> FileKind:
        """How the file is shown, which follows from its type."""
        return spec_of(self.file_type).kind

    @classmethod
    def derived_fields(
        cls, row: Any, *, context: ActorContext, user_id: int | None
    ) -> dict[str, Any]:
        from app.services.tenant.ownership import owner_plugin_of

        version = row.current_version
        return {
            "owner": owner_profile(row),
            "owner_plugin": owner_plugin_of(row),
            "smart_link_url": smart_link_url(row),
            **{name: getattr(version, name, None) for name in _FILE_FIELDS},
        }


#: What a file reports of its current version.
_FILE_FIELDS = (
    "file_url",
    "file_content_type",
    "file_size",
    "original_filename",
    "thumbnail_url",
    "width",
    "height",
)


class FileListResponse(PageMeta):
    items: list[FileSummary]


class FileRead(FileSummary):
    content: LexicalState = Field(default_factory=dict)
    theme: Theme | None = None
    """Its theme, or ``null`` when it is drawn in the community's brand."""
    collection_ids: list[int] = Field(default_factory=list)
    """The collections it is in that the reader can see."""
    content_version: str | None = None
    """The version of ``content`` this read returns. Send it back with a ``PATCH`` of
    ``content`` so the write merges into the body only if nobody has changed it since.
    ``null`` when the body was left out."""

    @computed_field
    @property
    def converts_to(self) -> FileType | None:
        """The editor's own type this uploaded file becomes when somebody
        converts it to edit it (``POST /files/{id}/convert``), or ``None``."""
        return spec_of(self.file_type).converts_to


class FilePreviewRead(SanitizedBaseModel):
    """What a saved email or web page shows."""

    html: RawTextStr
    """The email's text, or the page, as HTML. It is whatever the file says: show
    it only in a frame that runs no scripts."""
    subject: RawTextStr | None = None
    """An email's subject."""
    sender: RawTextStr | None = None
    """Who an email says it is from."""
    to: RawTextStr | None = None
    """Who an email was sent to."""
    cc: RawTextStr | None = None
    """Who an email was copied to."""
    sent_at: datetime | None = None
    """When an email says it was sent."""
    attachments: list[RawTextStr] = Field(default_factory=list)
    """The names of the files attached to an email."""


class FileConversionRead(SanitizedBaseModel):
    """What converting an uploaded file asks first."""

    people: list[BackupPlanPerson]
    """Who said the comments it would bring, by the name the file gives each,
    with the member of the initiative it suggests that is."""


class FileConvert(SanitizedBaseModel):
    """How to convert an uploaded file."""

    people: dict[str, int] = Field(default_factory=dict)
    """The member of the file's initiative each name on its comments is. A name
    left out stays as the file has it."""


class FileVersionRead(CreatedByRead):
    """A single stored version of an uploaded file. The binary is fetched
    via the version download endpoint by id — ``file_url`` is intentionally
    not exposed."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: int
    version_number: int
    """Which version it is, from 1."""
    file_content_type: str | None = None
    file_size: int | None = None
    original_filename: str | None = None
    created_at: datetime
    """``null`` for a version a plug-in acting as its community uploaded."""
    is_current: bool = False
    """Whether it is the file's current version."""

    @computed_field
    @property
    def file_type(self) -> FileType:
        """Its own format, which an older version may not share with the file."""
        return type_of_media(self.file_content_type)


def smart_link_url(file: Any) -> str | None:
    """The address a link file points at, so a card can draw its provider's
    mark without the content: ``File.smart_link_url``, read in the row's
    own SELECT."""
    return file.smart_link_url or None


def serialize_file(
    file: File,
    *,
    context: ActorContext,
    user_id: int | None = None,
    include_content: bool = True,
) -> FileRead:
    """The full file. ``include_content=False`` leaves the body out — every
    other field is unchanged, including the smart-link URL that is derived from
    it."""
    return serialize_tool(
        FileRead,
        file,
        context=context,
        user_id=user_id,
        **({} if include_content else {"content": {}}),
    )


class SpreadsheetImportRead(SanitizedBaseModel):
    """The sheets a file held, ready to be added to a workbook.

    Nothing is written by the read that produces this: the editor adds these
    to its live document itself, in one transaction, so an import is one thing
    to undo.
    """

    sheets: list[SpreadsheetSheet] = Field(default_factory=list)
    #: The table styles made in the file, by name.
    table_styles: dict[str, Any] = Field(default_factory=dict)
