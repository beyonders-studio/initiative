"""Payloads for the plug-in service registry and its publishers.

A registration's listing, addresses and the public half of its keys are shown
as they are. Its vendor values are the one thing it holds that is secret: a
secret one is written and never read back, and the screen is told only that it
is set. A request writes deployment facts only; what the plug-in is and may do
comes from its listing.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import ConfigDict, Field, model_validator

from app.core.messages import PluginServiceMessages
from app.models.platform.plugin_service_registration import (
    LISTING_STATED_FIELDS,
    PluginAvailability,
)
from app.schemas.base import RawTextStr, SanitizedBaseModel
from app.schemas.platform.passkey import AppVerifier
from app.schemas.query import PageMeta
from app.services.tenant.connection_flow_state import (
    MAX_CHOICE_LENGTH,
    PluginConnectionOutcome,
)

__all__ = [
    "PluginBetaCommunityRead",
    "PluginPublisherCreate",
    "PluginPublisherRead",
    "PluginPublisherUpdate",
    "PluginServiceConnect",
    "PluginServicePublishedKey",
    "PluginServiceRegistrationCreate",
    "PluginServiceRegistrationRead",
    "PluginServiceRegistrationUpdate",
    "PluginServiceVendorSetup",
    "PluginServiceVendorSetupComplete",
    "PluginServiceVendorSetupStart",
    "PluginVendorFieldRead",
]


class PluginVendorFieldRead(SanitizedBaseModel):
    """One value an operator supplies for the plug-in's vendor client, as the
    listing's manifest declares it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    key: str
    type: str
    """``string``, ``secret`` or ``url``. A secret is write-only."""
    required: bool = False
    label: dict[str, str] = {}


class PluginBetaCommunityRead(SanitizedBaseModel):
    """A community on a beta plug-in's list."""

    id: int
    name: str


class PluginPlatformConnectionRead(SanitizedBaseModel):
    """A community connection the platform can connect once for every
    community, and what it connected."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    connection_id: str
    label: dict[str, str] = {}
    """The connection's label, by locale, as its manifest declares it."""
    connected: bool = False
    account_label: str | None = None
    """The account it is connected to, as the plug-in named it."""
    connected_at: datetime | None = None
    removed: bool = False
    """The vendor reported the account's installation removed."""


class PluginPlatformConnectStart(SanitizedBaseModel):
    """Where to send the operator to connect it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    connect_url: str


class PluginConnectionFinish(SanitizedBaseModel):
    """A connection an app began, handed back to it: the handback it was
    given, and the PKCE verifier behind the challenge it began with."""

    code: str = Field(max_length=4096)
    code_verifier: AppVerifier = Field(min_length=43, max_length=128)


class PluginConnectionFinished(SanitizedBaseModel):
    """How a connection's flow ended, or where it goes on: the accounts to
    pick from (``choose``), or the vendor's install page (``install``)."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    outcome: PluginConnectionOutcome
    choice: RawTextStr | None = None
    """For ``choose``: the flow, sealed with its accounts, to send back
    with the pick."""
    labels: list[str] = Field(default_factory=list)
    """For ``choose``: the accounts' labels, in the order a pick names them."""
    connect_url: RawTextStr | None = None
    """For ``install``: the vendor's install page, where the flow goes on."""


class PluginConnectionChoose(SanitizedBaseModel):
    """The account a person picked from a flow's accounts, by its position."""

    choice: RawTextStr = Field(max_length=MAX_CHOICE_LENGTH)
    position: int = Field(ge=0)


class PluginServiceRegistrationRead(SanitizedBaseModel):
    """A registration as the owner's settings see it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    public_id: str
    listing_uid: str | None = None
    """The catalog listing its plug-in facts come from. Null until it arrives."""
    name: str | None = None
    """What its listing calls it and its art. Null until the listing arrives."""
    avatar_url: str | None = None
    version: str | None = None
    """The release it runs. For a container, the one its service says it is; ``null``
    until it says one."""
    update_version: str | None = None
    """A container's listing's current release, while its service runs another: what its
    next rollout moves it to."""
    incompatible_version: str | None = None
    """Its listing's current release, when this deployment cannot run it. It is then not
    in ``update_version``, and its image and Compose service are not given."""
    version_held: bool = True
    """This deployment holds the release it runs and can run it. A container that runs
    one it does not hold, or says none, is not live."""
    first_party: bool = False
    """Whether the Initiative project publishes it."""
    kind: str = "container"
    """``container``, or ``declarative`` for a plug-in whose calls Initiative makes
    itself: it has no address, origins or keys."""
    publisher_id: int
    """The publisher the public_id's prefix names."""
    publisher_prefix: str
    publisher_name: str
    publisher_enabled: bool
    base_url: str | None = None
    """Where this deployment's server calls the plug-in. Null until the operator gives
    its address."""
    page_origin: str | None = None
    """Where a browser loads its surfaces. Null when that is ``base_url`` too."""
    allowed_origins: list[str] = []
    jwks: dict[str, Any] | None = None
    """The public keys this plug-in signs with."""
    jwks_uri: str | None = None
    """Where the plug-in publishes its key set, on its own origin."""
    scope_ceiling: list[str] = []
    """The most an install of this plug-in may be granted. Empty means no
    scope may be."""
    mandatory: bool = False
    """Whether every community has it, and can't remove it."""
    availability: PluginAvailability = PluginAvailability.none
    """Which communities it reaches, as its manifest declares: ``none`` for every one,
    ``beta`` for those on ``beta_communities`` or, with ``beta_everywhere``, every one,
    ``operations`` for the operations community."""
    beta_communities: list[PluginBetaCommunityRead] = []
    """The communities the owner picked, while it is beta."""
    beta_everywhere: bool = False
    """The owner opened it to every community, while it is beta."""
    platform_connections: list[PluginPlatformConnectionRead] = []
    """The community connections the platform can connect once for every community, each
    with what is connected."""
    suspended_at: datetime | None = None
    """When the owner suspended it everywhere; null while it is not."""
    source: str = "operator"
    """``registry`` when its plug-in facts come from a listing the registry signed,
    ``operator`` otherwise."""
    image_digest: str | None = None
    """The container image its listing names, pinned by digest."""
    compose_service: RawTextStr | None = None
    """The Compose service its listing's publisher wrote, with the image and this
    deployment's public address filled in, for the operator to copy. YAML text, shown as
    text."""
    compose_base_url: str | None = None
    """Where that service answers on the Compose network: the base URL to give it."""
    vendor_fields: list[PluginVendorFieldRead] = []
    """The values the listing's manifest asks the operator for, in order."""
    vendor_values: dict[str, str] = {}
    """The plain values of the non-secret vendor fields that hold one."""
    vendor_set: list[str] = []
    """Every vendor field that holds a value, secret or not."""
    vendor_hints: dict[str, str] = {}
    """How each saved secret is shown, never the secret: a private key's fingerprint as
    the vendor lists it, or the last characters of another."""
    vendor_ready: bool = True
    """Whether every required vendor value is set."""
    vendor_setup: str | None = None
    """The flow at the vendor that can create its client and fill in the vendor values
    (``github_app_manifest``), when the listing declares one."""
    vendor_check: Literal["passed", "not_run"] | None = None
    """What the listing's vendor check said about the values this save set: ``passed``,
    or ``not_run`` when the vendor could not be asked and the values were saved
    unchecked. Absent when no check ran."""
    connection_callback_url: str
    """The address to register with the vendor's client as the one it returns a person
    to with a code."""
    connection_setup_url: str
    webhook_url: str
    """The address to give the vendor for this plug-in's webhooks."""
    live: bool
    """Not suspended, its publisher enabled, every required vendor value set and, for a
    container, an address and a key set to verify against."""
    created_at: datetime
    updated_at: datetime


class PluginServiceRegistrationListResponse(PageMeta):
    """One page of the plug-in services this deployment has wired up."""

    items: list[PluginServiceRegistrationRead]


class _DeploymentFacts(SanitizedBaseModel):
    """A request naming what only the plug-in's listing states is refused."""

    @model_validator(mode="before")
    @classmethod
    def _no_listing_facts(cls, data: Any) -> Any:
        if isinstance(data, dict) and any(key in data for key in LISTING_STATED_FIELDS):
            raise ValueError(PluginServiceMessages.STATED_BY_LISTING)
        return data


class PluginServiceRegistrationCreate(_DeploymentFacts):
    """Set up a plug-in service's deployment facts before its listing arrives.

    ``public_id`` names the plug-in. ``page_origin`` is optional, and unset is the
    ordinary case: a plug-in reachable at one address needs only ``base_url``.
    Give one when the address a browser must use is not the address this
    deployment calls.

    Keys are a pasted ``jwks``, a ``jwks_uri`` on ``base_url``'s own origin
    over https, or both. A registration with neither is not live.
    """

    public_id: str = Field(max_length=120)
    base_url: str = Field(max_length=1000)
    page_origin: str | None = Field(default=None, max_length=1000)
    allowed_origins: list[str] | None = None
    jwks: dict[str, Any] | None = None
    """JWKS holding the public half of the plug-in's signing keys."""
    jwks_uri: str | None = Field(default=None, max_length=1000)
    mandatory: bool = False
    vendor_values: dict[str, RawTextStr | None] | None = None
    """Values for the vendor fields the listing's manifest declares, by key."""


class PluginServiceRegistrationUpdate(_DeploymentFacts):
    """Partial edit.

    An empty ``page_origin`` clears it, putting both surfaces back on
    ``base_url``. An empty ``jwks_uri`` clears it, and an empty ``jwks``
    object clears the pasted set. In ``vendor_values`` a key sent empty or
    null clears that value, and a key left out keeps it, so a secret is kept
    by not sending it.
    """

    base_url: str | None = Field(default=None, max_length=1000)
    page_origin: str | None = Field(default=None, max_length=1000)
    allowed_origins: list[str] | None = None
    jwks: dict[str, Any] | None = None
    """Replace the key set. An empty object clears it."""
    jwks_uri: str | None = Field(default=None, max_length=1000)
    mandatory: bool | None = None
    suspended: bool | None = None
    """Suspend it everywhere, or lift the suspension."""
    beta_community_ids: list[int] | None = None
    """Replace a beta plug-in's list of communities."""
    beta_everywhere: bool | None = None
    """Open a beta plug-in to every community, those made later included, or hold it to
    its list again."""
    vendor_values: dict[str, RawTextStr | None] | None = None
    """Set or clear vendor values, by key."""


class PluginServicePublishedKey(SanitizedBaseModel):
    """One key the plug-in serves under its base URL: what Connect shows, and what
    the operator confirms."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    kid: str
    fingerprint: str = Field(max_length=64)
    """The key's RFC 7638 SHA-256 thumbprint, base64url without padding: the fingerprint
    the plug-in logs at start."""


class PluginServiceConnect(SanitizedBaseModel):
    """Pin the key set the plug-in serves, as the operator confirmed it."""

    keys: list[PluginServicePublishedKey] = Field(min_length=1, max_length=20)
    """The keys the operator was shown and confirmed."""


class PluginServiceVendorSetupStart(SanitizedBaseModel):
    """Start the vendor's own setup for the plug-in's client."""

    organization: str | None = Field(default=None, max_length=100)
    """The GitHub organization to own the new app. Empty: the operator's own account."""


class PluginServiceVendorSetup(SanitizedBaseModel):
    """What the operator's browser posts to the vendor: ``manifest`` as a form
    field, to ``action`` with ``state`` in its query."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    action: str
    manifest: RawTextStr
    """The manifest, as JSON text."""
    state: str


class PluginServiceVendorSetupComplete(SanitizedBaseModel):
    """What the vendor sent the operator back with."""

    code: str = Field(min_length=1, max_length=200)
    state: str = Field(min_length=1, max_length=4000)


class PluginPublisherRead(SanitizedBaseModel):
    """A publisher as the owner's settings see it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    prefix: str
    """The ``public_id`` prefix its plug-ins carry."""
    display_name: str
    verified: bool
    """Whether the deployment has confirmed who this publisher is."""
    enabled: bool
    """Off makes every registration under this prefix not live."""
    created_at: datetime


class PluginPublisherCreate(SanitizedBaseModel):
    """Add a publisher for a prefix, unverified."""

    prefix: str = Field(max_length=120)
    display_name: str = Field(max_length=200)
    enabled: bool = True


class PluginPublisherUpdate(SanitizedBaseModel):
    """Rename a publisher, or switch it on or off."""

    display_name: str | None = Field(default=None, max_length=200)
    enabled: bool | None = None
