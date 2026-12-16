from pydantic import ConfigDict

from app.schemas.base import RawTextStr, SanitizedBaseModel
from app.schemas.query import PageMeta


class ChangelogEntry(SanitizedBaseModel):
    """One parsed ``## [version] - date`` section of CHANGELOG.md."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    version: str
    date: str
    # Server-controlled markdown read from CHANGELOG.md and rendered as markdown
    # client-side — not user input. RawTextStr keeps it verbatim and, crucially,
    # skips the plain-text length cap: a single version's section routinely
    # exceeds it (some are >12k chars), and the default sanitizer would reject it.
    changes: RawTextStr
    """What changed, as markdown."""


class ChangelogResponse(PageMeta):
    """The `/changelog` payload: a page of entries, newest first (or the one
    requested version)."""

    items: list[ChangelogEntry]
