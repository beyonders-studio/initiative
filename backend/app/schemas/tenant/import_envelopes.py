"""The envelopes: the JSON a tool exports and its importer reads back.

Each model is both sides of one shape. The export writes an envelope from the
tool's rows by reading its model field by field (``services/export/envelope.py``),
and the import parses it with the same model, with ``extra="ignore"``:
informational fields a tool writes of its own (event ids and timestamps,
linked file titles) parse and drop — they reference guild-local state an
import cannot rebind.

Every envelope is schema version 1. There is no support for reading an
earlier shape: the app imports what this build exports, and nothing else. The
one exception is a repeat, which older exports carry as JSON rather than RRULE
lines (``app.core.recurrence.imported``).
"""

from __future__ import annotations

from functools import cache
from typing import Any, Literal, get_args

from pydantic import ConfigDict, Field, model_validator

from app.core.relationships import RelationshipType
from app.core.tools import Tool, tool_envelope_type
from app.models.tenant.form import FormAnswersPer
from app.models.tenant.property import PropertyType
from app.models.tenant.wiki import WikiPageOrder, WikiReadingWidth
from app.schemas.base import SanitizedBaseModel
from app.schemas.tenant.brand import Theme
from app.schemas.tenant.contact import (
    MAX_DETAILS,
    ContactAddress,
    ContactEmail,
    ContactPhone,
    ContactWebsite,
)
from app.schemas.tenant.form import (
    DESCRIPTION_LENGTH,
    MAX_QUESTIONS,
    FormDraftUpdate,
)
from app.schemas.tenant.property import CounterSettings

CURRENT_SCHEMA_VERSION = 1
MIN_SUPPORTED_IMPORT_VERSION = 1


def envelope_literal(tool: Tool) -> Any:
    """The ``type`` an envelope of ``tool``'s carries (``tool_envelope_type``),
    as the ``Literal`` its model holds it to."""
    return Literal[tool_envelope_type(tool)]  # ty: ignore[invalid-type-form]


# Each tool's envelope ``type``, which its model below declares. Names rather
# than calls, since an annotation holds a name.
FileEnvelopeType: Any = envelope_literal(Tool.file)
WikiEnvelopeType: Any = envelope_literal(Tool.wiki)
DashboardEnvelopeType: Any = envelope_literal(Tool.dashboard)
PostEnvelopeType: Any = envelope_literal(Tool.post)
ContactEnvelopeType: Any = envelope_literal(Tool.contact)
CalendarEnvelopeType: Any = envelope_literal(Tool.calendar)
FormEnvelopeType: Any = envelope_literal(Tool.form)


class _EnvelopeBase(SanitizedBaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: int = CURRENT_SCHEMA_VERSION
    #: Where the export was taken — the server and the community. A reference
    #: to something the envelope does not carry is kept only when both are
    #: where it is being imported, because only there does its id still name
    #: the same thing.
    source_instance_url: str | None = None
    source_guild_id: int | None = None


class EnvelopePropertyValue(SanitizedBaseModel):
    """Flat, by-name property value — the shared encoding written by
    ``export/property_values.py::property_export_dict``."""

    model_config = ConfigDict(extra="ignore")

    property_name: str
    property_type: PropertyType
    value_text: str | None = None
    value_number: float | None = None
    value_boolean: bool | None = None
    value_json: Any = None
    value_handle: str | None = None
    value_name: str | None = None
    #: A money value's currency, which is its property's.
    currency: str | None = None
    #: A value of its project's properties, not of one of the initiative's
    #: tags.
    project: bool = False
    #: A value of the tool's own property, made again on the tool an import
    #: makes, with these options and counter settings.
    own: bool = False
    #: A value of a property its tool gives the items inside it (an event's of
    #: its calendar's; a task's says ``project``), made again on the tool an
    #: import puts the item in, with these settings too.
    tool: bool = False
    options: list[dict] | None = None
    counter: CounterSettings | None = None


class EnvelopeLink(SanitizedBaseModel):
    """An edge a row asserts, named by the far end's ``external_ref``.

    Refs rather than ids because the far end may not exist yet — it can be in
    a later entry of the same backup, or in a different envelope entirely. The
    job's deferred pass resolves every ref once the last entry has flushed
    (``import_engine.links``), so the order entries apply in does not matter.
    """

    type: RelationshipType
    target_external_ref: str


class InstalledToolLayout(SanitizedBaseModel):
    """One of the layouts an item table keeps under a row, as it was changed
    from the one its plug-in ships: a list by its kind, the item's page by
    the item's, or the list it opens on (``default``). Held to the
    declaration where it is restored, and drawn as shipped where it is not."""

    model_config = ConfigDict(extra="ignore")

    kind: str
    definition: dict[str, Any] = {}


class InstalledToolRow(SanitizedBaseModel):
    """A tool plug-in's row, or an item, as ``export/adapters/installed.py``
    writes it: its declared fields by key under ``fields``, a person by
    handle, and the items under it by their table's key under ``items``. What
    a field holds is held to the declaration when it is written
    (``plugin_tool_rows.column_values``), not here, since the declaration is
    the community's."""

    model_config = ConfigDict(extra="ignore")

    name: str
    position: float | None = None
    external_ref: str | None = None
    fields: dict[str, Any] = {}
    #: The handles its text fields mention as ``@<handle>``.
    mention_handles: list[str] = []
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []
    links: list[EnvelopeLink] = []
    items: dict[str, list[InstalledToolRow]] = {}
    #: The layouts each item table under it keeps there, by the table's key.
    layouts: dict[str, list[InstalledToolLayout]] = {}


class InstalledToolEnvelope(_EnvelopeBase, InstalledToolRow):
    """An installed tool's row and everything under it: ``initiative-<kind>``,
    the kind being the community's.

    Its item tables' layouts name the initiative's properties by place in
    ``layout_properties`` (each as a project's definitions are written) and
    the community's tags, people and plug-ins by place in ``layout_tags``,
    ``layout_people`` and ``layout_plugins`` (``layout_community``). Absent
    from an export taken before they were carried."""

    type: str
    layout_properties: list[dict[str, Any]] = []
    layout_tags: list[str] = []
    layout_people: list[str] = []
    layout_plugins: list[str] = []


class FileEnvelope(_EnvelopeBase):
    type: FileEnvelopeType
    file_type: str  # one of the editor's types: lexical | excalidraw | sheet | url
    name: str
    content: dict[str, Any] = {}
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []
    #: The handles the body's mention nodes name (``mentionHandle``). Each one
    #: the people step places is linked to that account on apply.
    mention_handles: list[str] = []
    #: A document's or a spreadsheet's own theme; none for one on the brand,
    #: which takes the brand of the community it lands in.
    theme: Theme | None = None


class WikiPageComment(SanitizedBaseModel):
    """One thing somebody said on a page.

    ``content`` is the body as an editor state, so it carries references the
    apply places — a page, an issue, a file, a person — the same way the
    page's own body does; it is written as the comment's text once they are.
    The author crosses as a handle and a name, never an id, like every
    person in an envelope.
    """

    model_config = ConfigDict(extra="ignore")

    content: dict[str, Any] = {}
    author_handle: str | None = None
    author_name: str | None = None
    created_at: str | None = None
    #: What this comment was called where it came from, and the one it
    #: answers, so a thread arrives as a thread. Refs live for one job.
    external_ref: str | None = None
    reply_to_ref: str | None = None
    mention_handles: list[str] = []


class WikiPageEnvelope(SanitizedBaseModel):
    """One page: its body, where it sits, and what it is filed under.

    ``parent`` is a **slug**, not an id, and it is resolved after every page
    exists — the export writes pages in navigation order, which can put a
    child before its parent.
    """

    model_config = ConfigDict(extra="ignore")

    title: str
    slug: str
    parent: str | None = None
    position: int = 0
    is_draft: bool = False
    content: dict[str, Any] = {}
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []
    #: When the page was written and when it was last edited. Absent in an
    #: export taken before they were carried, and absent is not "now" — the
    #: importer only uses a value it was actually given.
    created_at: str | None = None
    updated_at: str | None = None
    #: Who wrote it, where it came from: a handle the people step places, and
    #: the name to show when nobody answers to it.
    author_handle: str | None = None
    author_name: str | None = None
    #: The handles the body's mention nodes name without an account yet — by
    #: ``mentionHandle`` in an exported page, by ``mentionName`` in one mapped
    #: from Confluence. Each one the people step places is linked to that
    #: account on apply.
    mention_handles: list[str] = []
    #: What the page was called where it came from — ``confluence:123`` — for
    #: the job's links to point at. Never written to a column.
    external_ref: str | None = None
    #: What was said on the page, oldest first, so a reply follows what it
    #: answers.
    comments: list[WikiPageComment] = []


class WikiFiledUpload(SanitizedBaseModel):
    """An uploaded file filed in a wiki: the row, and the key naming its bytes
    under ``assets/`` in the wiki's zip."""

    model_config = ConfigDict(extra="ignore")

    name: str
    storage_key: str
    original_filename: str | None = None
    content_type: str | None = None
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []


class WikiFiledFile(SanitizedBaseModel):
    """A file filed in a wiki, and where it sits there.

    Exactly one of ``envelope`` (a text document, spreadsheet, whiteboard or
    link, whole) and ``upload`` (a file, whose bytes ride under ``assets/``).
    ``page`` is the slug of the page it is filed under, or none for the top.
    """

    model_config = ConfigDict(extra="ignore")

    page: str | None = None
    position: int | None = None
    envelope: FileEnvelope | None = None
    upload: WikiFiledUpload | None = None
    #: What the file was called where it came from — ``file:7`` — so
    #: a reference to it in a page points at the file it became.
    external_ref: str | None = None


class WikiEnvelope(_EnvelopeBase):
    """A wiki, its pages, and the shape they sit in.

    What it deliberately drops is the sharing, for the reason every envelope
    drops it: who may read this is a fact about the community it was written
    in, not about the writing. ``home_page`` and ``template_page`` cross as
    slugs like the tree.

    The settings are absent in an export taken before they were carried, and
    a wiki imported from one keeps the defaults.
    """

    type: WikiEnvelopeType
    name: str
    description: str | None = None
    home_page: str | None = None
    template_page: str | None = None
    page_order: WikiPageOrder | None = None
    contents_depth: int | None = Field(default=None, ge=2, le=4)
    show_connections: bool | None = None
    show_updated_at: bool | None = None
    reading_width: WikiReadingWidth | None = None
    accent_color: str | None = Field(default=None, max_length=32)
    theme: Theme | None = None
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []
    pages: list[WikiPageEnvelope] = []
    #: The files filed in the wiki, when its export carried them.
    files: list[WikiFiledFile] = []


class DashboardEnvelope(_EnvelopeBase):
    """A dashboard as a backup carries it: a presentation spec and its canvas
    config, and no content of its own.

    ``definition`` is ``dict`` here rather than a modelled shape on purpose —
    it is re-validated on import by
    ``dashboard_definition.normalize_dashboard_definition``, which is the same
    check the create endpoint runs. A file is not a trusted source, and there
    is no second definition validator.
    """

    type: DashboardEnvelopeType
    name: str
    description: str | None = None
    # Present only for a dashboard built on a built-in plug-in. Dropped on import
    # when the destination has no such listing, so the dashboard arrives as an
    # ordinary one rather than pointing at nothing.
    listing_uid: str | None = None
    listing_version: str | None = None
    definition: dict[str, Any] = {}
    config: dict[str, Any] = {}
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []


class PostPollEnvelope(SanitizedBaseModel):
    """The question a notice asks, as a backup carries it.

    The **choices** cross; the **answers** do not. A ballot is one person in
    one community saying something, and the ids naming them mean nothing in the
    guild this is restored into — the same reason the sharing is not carried
    either. So an imported poll arrives open and unanswered, which is what a
    question somebody has just asked is.

    ``closes_at`` is dropped for the reason the pin and the schedule are: it
    said when this question stopped mattering on the board it came from.
    """

    model_config = ConfigDict(extra="ignore")

    question: str | None = None
    options: list[str] = []
    allows_multiple: bool = False
    is_anonymous: bool = False
    hide_results: bool = False

    @model_validator(mode="after")
    def _options_within_limits(self) -> PostPollEnvelope:
        # The same bounds the endpoints hold a poll to. An import is a write
        # like any other, and one that skipped them would store a question the
        # app would refuse to accept or to save again.
        from app.models.tenant.post_poll import (
            MAX_POLL_OPTION_CHARS,
            MAX_POLL_OPTIONS,
            MIN_POLL_OPTIONS,
        )

        cleaned = [option.strip() for option in self.options]
        if not MIN_POLL_OPTIONS <= len(cleaned) <= MAX_POLL_OPTIONS:
            raise ValueError("poll has more or fewer choices than a poll may have")
        if any(not option or len(option) > MAX_POLL_OPTION_CHARS for option in cleaned):
            raise ValueError("a poll choice is empty or longer than one may be")
        if len({option.casefold() for option in cleaned}) != len(cleaned):
            raise ValueError("two poll choices say the same thing")
        self.options = cleaned
        return self


class PostEnvelope(_EnvelopeBase):
    """One bulletin-board notice: its headline, its Lexical body, its tags,
    and the question it asks.

    The pin is deliberately not carried. A pin says "this matters on this
    board right now", which is a fact about the board it was pinned to, not
    about the notice — an import that restored it would put a stranger's
    notice at the top of somebody else's board.

    The body's ceiling is enforced here rather than left to the column: an
    import is a write like any other, and one that skipped the limit would
    store a post the endpoints would refuse to accept or to save again. The
    headline is not — it is display text, so the importer trims it and says
    so rather than failing a whole restore over a long title.
    """

    type: PostEnvelopeType
    name: str
    body: dict[str, Any] = {}
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []
    poll: PostPollEnvelope | None = None
    #: The handles the body's mention nodes name, as a file's are.
    mention_handles: list[str] = []

    @model_validator(mode="after")
    def _body_within_limits(self) -> PostEnvelope:
        # The same rule the endpoints apply, not a second copy of it: an
        # envelope that checked only the character count let a large, low-text
        # Lexical structure through, which a normal write would then refuse.
        # Imported here because the schema module is dependency-light on
        # purpose, and this is the one place it needs the post rules.
        from app.schemas.tenant.post import post_body_too_long

        if post_body_too_long(self.body):
            raise ValueError("post body exceeds the limits a post is held to")
        return self


class ContactEnvelope(_EnvelopeBase):
    """A contact: its name, whether it is an organization, and how to reach
    it, held to the rules a contact's create holds them to, since a file is
    not a trusted source."""

    type: ContactEnvelopeType
    name: str = Field(min_length=1, max_length=255)
    is_organization: bool = False
    emails: list[ContactEmail] = Field(default_factory=list, max_length=MAX_DETAILS)
    phones: list[ContactPhone] = Field(default_factory=list, max_length=MAX_DETAILS)
    addresses: list[ContactAddress] = Field(
        default_factory=list, max_length=MAX_DETAILS
    )
    websites: list[ContactWebsite] = Field(default_factory=list, max_length=MAX_DETAILS)
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []


class EventEnvelopeAttendee(SanitizedBaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    #: ``foobar#1234`` — the handle names one account and is what the export
    #: writes. An address is not a person's identifier here.
    handle: str | None = None
    rsvp: str = "pending"


class EventEnvelopeItem(SanitizedBaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str
    description: str | None = None
    location: str | None = None
    start_at: str
    end_at: str
    all_day: bool = False
    # RRULE lines.
    recurrence: str | None = None
    recurrence_shift: int = 0
    #: Whether anyone who can read it may answer it, or only those on its
    #: list. Absent from an export taken before it was carried: open, as a new
    #: event is.
    rsvp_open: bool = True
    attendees: list[EventEnvelopeAttendee] = []
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []
    #: What this event was called where it came from. An event is a thing
    #: other entries point at — a sprint with its tasks in it — so it needs a
    #: name the job's deferred link pass can resolve, exactly as a task does.
    external_ref: str | None = None
    #: When the event was written down (not when it happens — that is
    #: ``start_at``). The export has always emitted it; it is read now.
    created_at: str | None = None
    #: An occurrence with a row of its own: its series' ``external_ref``, and
    #: its start there.
    series_ref: str | None = None
    original_start: str | None = None


class CalendarEnvelope(_EnvelopeBase):
    type: CalendarEnvelopeType
    name: str
    description: str | None = None
    color: str | None = None
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []
    events: list[EventEnvelopeItem] = []


class FormEnvelopeVersion(FormDraftUpdate):
    """One published version of a form: its number, when it was published,
    and its sections as the builder saves a draft, each question with what it
    asks written in full. The import writes it through the builder's own save
    (``forms.save_draft``), which holds it to the builder's rules, since a
    file is not a trusted source."""

    model_config = ConfigDict(extra="ignore")

    version_number: int = Field(ge=1)
    published_at: str | None = None


class FormEnvelopeResponse(SanitizedBaseModel):
    """One person's answers to one version, named by its number.

    The respondent crosses as a handle, like every person in an envelope, and
    the name to show when nobody answers to it, and what it is about as a ref,
    as a link's far end is. Each answer is keyed by its question's ``key`` and
    written in the flat encoding a property value takes. ``submitted_at`` is
    absent on a draft.
    """

    model_config = ConfigDict(extra="ignore")

    version_number: int = Field(ge=1)
    respondent_handle: str | None = None
    respondent_name: str | None = None
    #: What the response is about, by the ref it had where it was exported
    #: (``task:12``, ``initiative:3``).
    subject_ref: str | None = Field(default=None, max_length=64)
    submitted_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    archived_at: str | None = None
    answers: dict[str, EnvelopePropertyValue] = Field(
        default_factory=dict, max_length=MAX_QUESTIONS
    )
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []
    #: What the response was called where it came from — ``form_response:7``
    #: — for what the job carries about it, and links to it, to find it by.
    external_ref: str | None = None


class FormEnvelope(_EnvelopeBase):
    """A form: what it says, its published versions in number order, and the
    responses to them. Its draft stays behind, as an unfinished page does.

    Held to the rules a form's create holds it to, since a file is not a
    trusted source; ``counts_from_version`` is kept as it was.
    """

    type: FormEnvelopeType
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(default="", max_length=DESCRIPTION_LENGTH)
    one_per_person: bool = True
    edit_after_submit: bool = False
    answers_per: FormAnswersPer = FormAnswersPer.item
    counts_from_version: int = Field(default=1, ge=1)
    tags: list[str] = []
    properties: list[EnvelopePropertyValue] = []
    versions: list[FormEnvelopeVersion] = []
    responses: list[FormEnvelopeResponse] = []

    @model_validator(mode="after")
    def _responses_answer_versions(self) -> FormEnvelope:
        numbers = [version.version_number for version in self.versions]
        carried = set(numbers)
        if numbers != sorted(carried):
            raise ValueError("versions are not in number order, or repeat a number")
        if any(r.version_number not in carried for r in self.responses):
            raise ValueError("a response answers a version the form does not carry")
        return self


def tool_envelope(tool: Tool) -> type[_EnvelopeBase]:
    """The model an envelope of ``tool``'s is read with: the one whose
    ``type`` is the tool's."""
    return _envelopes_by_type()[tool_envelope_type(tool)]


@cache
def _envelopes_by_type() -> dict[str, type[_EnvelopeBase]]:
    # The project's envelope is a schema of its own, which reads this module.
    from app.schemas.tenant import project_export  # noqa: F401

    # A tool plug-in's envelope names its type as the community's tool set
    # does, not as a literal.
    return {
        named[0]: model
        for model in _EnvelopeBase.__subclasses__()
        if (named := get_args(model.model_fields["type"].annotation))
    }
