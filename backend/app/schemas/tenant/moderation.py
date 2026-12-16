"""Payloads for reporting something, and for settling a report."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field as PydanticField
from pydantic import model_validator

from app.core.moderation import (
    HoldReason,
    LegalBasis,
    ModerationAct,
    RemovalReason,
    ReportOutcome,
    ReportReason,
)
from app.core.search import SearchEntityType
from app.core.tools import Tool
from app.schemas.base import SanitizedBaseModel
from app.schemas.query import PageMeta
from app.schemas.tenant.evidence import EvidenceRead


class ReportCreate(SanitizedBaseModel):
    """What a person sends. The same shape from every surface."""

    target_type: str
    """The kind of thing reported."""
    target_id: int
    reason: ReportReason
    detail: str | None = PydanticField(default=None, max_length=4000)
    """The reporter's own words. A reason is often the whole report; an ``illegal`` or
    ``other`` one says what is wrong."""
    legal_basis: LegalBasis | None = None
    """The law an ``illegal`` report says it breaks. Required then, and only then."""
    community_id: int | None = None
    """The community the reporter was in, when they were in one."""


class ReportTargetLink(SanitizedBaseModel):
    """Where a reported thing is read.

    A comment has no page of its own — it is read on whatever it was said on —
    so this names that thing rather than the comment. Everything else names
    itself. The trio is the one a search hit carries, and means the same here:
    what to open, and the tool it is addressed inside, since a task needs its
    project's id to be addressed at all.
    """

    entity_type: SearchEntityType
    entity_id: int
    tool: Tool
    tool_id: int


class ModerationReportRead(SanitizedBaseModel):
    """One report, as its community's moderators see it."""

    id: int
    initiative_id: int
    target_type: str
    target_id: int
    reason: ReportReason
    reported_at: datetime
    reporter_count: int
    """How many people reported it. Who they are is not said."""
    details: list[str]
    """What each of them said, unattributed."""
    outcome: ReportOutcome | None = None
    note: str | None = None
    decided_by: int | None = None
    decided_at: datetime | None = None
    target_excerpt: str | None = None
    """What the reported thing says: a comment's opening, anything else's name. ``null``
    when it is gone."""
    target_link: ReportTargetLink | None = None
    """Where to open it; ``null`` when it is gone."""
    evidence: list[EvidenceRead] = PydanticField(default_factory=list)
    """What the reporters attached, oldest first. Who attached which is not said, as who
    reported is not."""
    legal_basis: LegalBasis | None = None
    """The law an ``illegal`` report named."""
    platform_notified_at: datetime | None = None
    """When the platform was told as well — an ``illegal`` report goes to both at once.
    Null when only this community was."""
    action_id: int | None = None
    """What settling it did to the target, in the moderation log."""


class ModerationReportList(PageMeta):
    items: list[ModerationReportRead]


class ReportHold(SanitizedBaseModel):
    """Why a report's target is being held for the platform."""

    reason: HoldReason
    legal_basis: LegalBasis | None = None
    """Required for ``illegal_content``."""
    note: str | None = PydanticField(default=None, max_length=2000)
    """Who asked, or a reference number. Only the server's staff read it."""


class ReportSettle(SanitizedBaseModel):
    """Settling a report. Every outcome closes it."""

    outcome: ReportOutcome
    note: str | None = PydanticField(default=None, max_length=4000)
    """The moderators' own note, for the record. Never shown to anyone else."""
    hold: ReportHold | None = None
    """For ``held``: why the reported thing is held. Required then, and refused with any
    other outcome."""
    removal_reason: RemovalReason | None = None
    """For ``content_removed``: why it is taken down, when not for the reason it was
    reported for."""
    message: str | None = PydanticField(default=None, max_length=2000)
    """For ``member_warned``: what whoever wrote it is told. Required then, and refused
    with any other outcome."""

    @model_validator(mode="after")
    def _each_goes_with_its_outcome(self) -> ReportSettle:
        if (self.outcome == ReportOutcome.held) != (self.hold is not None):
            raise ValueError("a hold goes with the held outcome, and only with it")
        if self.removal_reason is not None and (
            self.outcome != ReportOutcome.content_removed
        ):
            raise ValueError("a removal reason goes with content_removed")
        warned = self.outcome == ReportOutcome.member_warned
        if warned != bool((self.message or "").strip()):
            raise ValueError("a message goes with member_warned, and only with it")
        return self


class ModerationActCreate(SanitizedBaseModel):
    """A moderator acting on something directly, rather than settling a
    report about it."""

    act: ModerationAct
    target_type: str
    """The kind of thing acted on."""
    target_id: int
    reason: RemovalReason | None = None
    """For ``remove``: why. Required then."""
    note: str | None = PydanticField(default=None, max_length=2000)
    """Why, for the log. For ``warn``, what the member is told: required then."""

    @model_validator(mode="after")
    def _says_why(self) -> ModerationActCreate:
        if self.act == ModerationAct.restore:
            raise ValueError("a restore names the removal it undoes")
        if self.act == ModerationAct.remove and self.reason is None:
            raise ValueError("a removal says why")
        if self.act == ModerationAct.warn and not (self.note or "").strip():
            raise ValueError("a warning says what the member is told")
        return self


class ModerationRestore(SanitizedBaseModel):
    """Putting back what a removal took down."""

    note: str | None = PydanticField(default=None, max_length=2000)


class ModerationPerson(SanitizedBaseModel):
    """Somebody the moderation log names: who acted, or whose work it was."""

    id: int
    name: str


class ModerationActionRead(SanitizedBaseModel):
    """One row of a community's moderation log, as its moderators read it."""

    id: int
    initiative_id: int
    action: ModerationAct
    target_type: str
    target_id: int
    reason: RemovalReason | None = None
    note: str | None = None
    """The moderator's note. For a warning, what the member was told."""
    snapshot: str | None = None
    """The words a comment's removal took down."""
    actor: ModerationPerson | None = None
    """The moderator, or nobody for the platform acting on a hold it ended."""
    subject: ModerationPerson | None = None
    """Whose work it was."""
    report_id: int | None = None
    hold_id: int | None = None
    """Set when the platform did it, ending a hold."""
    created_at: datetime
    restorable: bool = False
    """A removal still standing on its target, so it can be put back."""


class ModerationLogList(PageMeta):
    items: list[ModerationActionRead]


class SharedResourceRead(SanitizedBaseModel):
    """One resource in the initiative, and how widely it is reached."""

    resource_type: str
    resource_id: int
    name: str | None = None
    all_initiative_members: bool
    user_grant_count: int
    role_grant_count: int


class InitiativeSharingRead(SanitizedBaseModel):
    """Who can reach what, across one initiative.

    Counts rather than names: the question this answers is *how widely*, and a
    moderator who needs the detail opens the resource's own sharing control,
    which is the one editor for it.
    """

    items: list[SharedResourceRead]
