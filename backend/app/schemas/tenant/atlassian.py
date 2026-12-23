"""The wire shapes for connecting to an Atlassian site and looking around it.

One request answers both questions the wizard's first screen asks: *are these
credentials good*, and *what is there to bring over*. They are the same
question in practice — the only honest proof that a token works is using it —
so the connect response carries the probe rather than making the browser ask
twice.

Nothing here holds a secret going out. The token travels in, once; what comes
back names the site and what is on it.
"""

from typing import Annotated

from pydantic import Field

from app.schemas.base import SanitizedBaseModel


class AtlassianConnectRequest(SanitizedBaseModel):
    """What somebody types into the connect step.

    ``site_url`` is the site as a person knows it —
    ``https://acme.atlassian.net``. Anything after the host is ignored: the
    products live at fixed paths under it, and a URL pasted from a browser's
    address bar is usually pointing at a board.
    """

    site_url: str = Field(min_length=1, max_length=2000)
    email: str = Field(min_length=1, max_length=320)
    """The Atlassian account the API token belongs to."""
    api_token: str = Field(min_length=1, max_length=2000)
    """An Atlassian API token. It is never returned."""


class AtlassianJiraProject(SanitizedBaseModel):
    """One Jira project the token can see."""

    id: str
    key: str
    name: str
    issue_count: int | None = None
    """About how many issues are in it; ``null`` when Jira could not say."""


class AtlassianConfluenceSpace(SanitizedBaseModel):
    """One Confluence space the token can see."""

    id: str
    key: str
    name: str
    page_count: int | None = None
    """How many pages are in it; ``null`` when Confluence could not say."""


class AtlassianProductProbe(SanitizedBaseModel):
    """What one product on the site turned out to hold.

    ``available`` is false when the product is not on the site, or the token
    cannot see it. That is not an error: plenty of sites run one and not the
    other, and a person importing Jira should not be stopped by a Confluence
    they do not have.
    """

    available: bool = False
    reason: str | None = None
    """Why it is unavailable, as an ``IMPORT_SOURCE_*`` code, when it is. Absent when
    the product answered."""


class AtlassianJiraProbe(AtlassianProductProbe):
    projects: list[AtlassianJiraProject] = []


class AtlassianConfluenceProbe(AtlassianProductProbe):
    spaces: list[AtlassianConfluenceSpace] = []


#: A Jira project key as Jira itself allows one: a letter, then letters,
#: digits or underscores. Checked because a key travels into a request path
#: and a JQL clause on somebody else's server.
JIRA_PROJECT_KEY_PATTERN = r"^[A-Za-z][A-Za-z0-9_]*$"


#: A Confluence space key as the site hands one out: letters and digits, or
#: a personal space's ``~`` and account id. Checked because a key travels
#: into a request to somebody else's server.
CONFLUENCE_SPACE_KEY_PATTERN = r"^~?[A-Za-z0-9_-]+$"


class AtlassianImportRequest(SanitizedBaseModel):
    """The choose step's answer: which Jira projects and Confluence spaces,
    from which site, into which initiative. Either list may be empty, not
    both.

    Nothing is read from the site here. The request starts one job, and the
    worker reads the projects and spaces into one bundle and parks it for
    review — so a link between an issue and a page read together is joined
    when it is applied.

    It carries the same three values the connect step proved, because the job
    row is what holds them from here on.
    """

    site_url: str = Field(min_length=1, max_length=2000)
    email: str = Field(min_length=1, max_length=320)
    """The Atlassian account the API token belongs to."""
    api_token: str = Field(min_length=1, max_length=2000)
    """An Atlassian API token. Stored encrypted until the import is done, and never
    returned."""
    initiative_id: int
    """The initiative everything lands in. It has to have projects (and, for spaces,
    wikis) switched on, and let the person importing create them."""
    project_keys: list[
        Annotated[
            str, Field(min_length=1, max_length=50, pattern=JIRA_PROJECT_KEY_PATTERN)
        ]
    ] = Field(default=[], max_length=200)
    space_keys: list[
        Annotated[
            str,
            Field(min_length=1, max_length=255, pattern=CONFLUENCE_SPACE_KEY_PATTERN),
        ]
    ] = Field(default=[], max_length=200)
    include_comments: bool = True
    """Bring comments across: an issue's, and a page's. It makes a large
    import slower."""
    include_attachments: bool = True
    """Bring attachments across: an issue's images, and a page's pictures and files.
    They count against the community's storage."""


class AtlassianConnectResponse(SanitizedBaseModel):
    """The connect step's answer: what is on the site.

    The request that starts an import carries the token again, so there is
    nothing to quote back here and nothing kept between the two.
    """

    site_url: str
    """The site's address, tidied."""
    jira: AtlassianJiraProbe = AtlassianJiraProbe()
    confluence: AtlassianConfluenceProbe = AtlassianConfluenceProbe()
