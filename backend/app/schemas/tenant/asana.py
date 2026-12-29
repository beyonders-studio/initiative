"""The wire shapes for connecting to Asana and choosing what to bring over.

As with Atlassian, one request proves the token and lists what it reaches;
the token travels in, and nothing that comes back holds it.
"""

from typing import Annotated

from pydantic import AfterValidator, Field

from app.schemas.base import SanitizedBaseModel


def _gid(value: str) -> str:
    """An Asana id is digits and nothing else. Checked because one travels
    into a request path on Asana's server."""
    if not (value.isascii() and value.isdigit()):
        raise ValueError("an Asana id is digits")
    return value


#: An Asana id, as a workspace, portfolio or project carries one.
AsanaGid = Annotated[str, Field(min_length=1, max_length=32), AfterValidator(_gid)]


class AsanaConnectRequest(SanitizedBaseModel):
    """What somebody types into the connect step, and the workspace they are
    looking at once they have connected."""

    token: str = Field(min_length=1, max_length=2000)
    """A personal access token from Asana's developer console. It is never
    returned."""
    workspace_gid: AsanaGid | None = None
    """The workspace to list; the token's first when left out."""


class AsanaWorkspace(SanitizedBaseModel):
    """One workspace or organization the token reaches."""

    gid: str
    name: str


class AsanaProject(SanitizedBaseModel):
    """One project in the workspace."""

    gid: str
    name: str
    archived: bool = False
    task_count: int | None = None
    """How many tasks it holds; ``null`` when Asana could not say."""


class AsanaPortfolio(SanitizedBaseModel):
    """One portfolio the token's account owns, and what it holds."""

    gid: str
    name: str
    project_gids: list[str] = []
    portfolio_gids: list[str] = []
    """The portfolios inside it, each a new initiative too."""


class AsanaPortfolioProbe(SanitizedBaseModel):
    """The workspace's portfolios. ``available`` is false where Asana will
    not list them, as on a plan without portfolios: its projects can still be
    brought."""

    available: bool = False
    reason: str | None = None
    """Why they are unavailable, as an ``IMPORT_SOURCE_*`` code, when they are."""
    portfolios: list[AsanaPortfolio] = []


class AsanaConnectResponse(SanitizedBaseModel):
    """The connect step's answer: the workspaces, and what is in the one
    listed."""

    workspaces: list[AsanaWorkspace] = []
    workspace_gid: str
    """The workspace the projects and portfolios are in."""
    projects: list[AsanaProject] = []
    portfolios: AsanaPortfolioProbe = AsanaPortfolioProbe()


class AsanaImportRequest(SanitizedBaseModel):
    """The choose step's answer. Each portfolio becomes a new initiative under
    its name, and so does each portfolio inside it; projects ticked on their
    own land in ``initiative_id``. Either list may be empty, not both."""

    token: str = Field(min_length=1, max_length=2000)
    """The token the connect step proved. Stored encrypted until the import is
    done, and never returned."""
    workspace_gid: AsanaGid
    portfolio_gids: list[AsanaGid] = Field(default=[], max_length=200)
    project_gids: list[AsanaGid] = Field(default=[], max_length=200)
    initiative_id: int | None = None
    """Where projects ticked on their own land; needed when there are any. It has
    to have projects switched on and let the person importing create them."""
    include_comments: bool = True
    """Bring each task's comments across. It makes a large import slower."""
    include_attachments: bool = True
    """Bring attachments stored in Asana across. They count against the
    community's storage."""
