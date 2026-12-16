"""Wire shapes of Sign in with Initiative's own page.

The authorize page is the SPA's: it reads the request a plug-in or an AI
assistant sent somebody with, asks them to allow it, and sends them back with
a code. See :mod:`app.services.marketplace.plugin_sign_in`.
"""

from pydantic import Field

from app.schemas.base import DocumentedModel

#: The longest value of any authorize parameter.
_PARAM_MAX = 2048


class PluginSignInRequest(DocumentedModel):
    """The authorize request, as the plug-in sent it."""

    client_id: str | None = Field(default=None, max_length=_PARAM_MAX)
    redirect_uri: str | None = Field(default=None, max_length=_PARAM_MAX)
    response_type: str | None = Field(default=None, max_length=_PARAM_MAX)
    scope: str | None = Field(default=None, max_length=_PARAM_MAX)
    state: str | None = Field(default=None, max_length=_PARAM_MAX)
    nonce: str | None = Field(default=None, max_length=_PARAM_MAX)
    code_challenge: str | None = Field(default=None, max_length=_PARAM_MAX)
    code_challenge_method: str | None = Field(default=None, max_length=_PARAM_MAX)
    resource: str | None = Field(default=None, max_length=_PARAM_MAX)
    mcp_client_name: str | None = Field(default=None, max_length=_PARAM_MAX)
    mcp_client_host: str | None = Field(default=None, max_length=_PARAM_MAX)


class PluginSignInClientRead(DocumentedModel):
    """The client asking, once it and its return address check out: a
    plug-in, or an AI assistant (``assistant``)."""

    name: str
    assistant: bool = False
    """An AI assistant signing in to the MCP server rather than a plug-in."""
    return_host: str
    """The host the person goes back to, which an assistant's page names beside the name
    it registered with."""
    listing_public_id: str | None = None
    """A plug-in's listing, for adding it to a community from the marketplace."""
    mcp_client_name: str | None = None
    """The MCP client a plug-in signs the person in for, and the host it goes back to,
    which the page names."""
    mcp_client_host: str | None = None
    refusal_redirect: str | None = None
    """Set when the request itself is malformed: send the person straight back."""
    cancel_redirect: str
    """Where the person goes if they decline."""


class PluginSignInPlaceRead(DocumentedModel):
    """Somewhere the person may open the plug-in once signed in."""

    community_id: int
    community_name: str
    initiative_id: int | None = None
    initiative_name: str | None = None


class PluginSignInPlacesRead(DocumentedModel):
    places: list[PluginSignInPlaceRead]
    installed_community_ids: list[int]
    """Every community of the person's that has the plug-in, whether or not it admits
    them."""


class PluginSignInRedirect(DocumentedModel):
    """Where to send the person: back to the plug-in, with a code."""

    redirect_to: str
