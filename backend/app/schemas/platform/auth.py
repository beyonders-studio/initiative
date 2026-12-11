import uuid
from datetime import datetime

from pydantic import AliasChoices, ConfigDict, EmailStr, Field, field_validator

from app.core.user_agents import ClientKind
from app.schemas.base import RawTextStr, SanitizedBaseModel
from app.services.auth.native_handoff import is_verifier


class LoginProviderEntry(SanitizedBaseModel):
    """One sign-in provider offered on the login page (non-secret metadata)."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    # Registry row id — what the guild auth-policy endpoints identify a
    # provider by. None only for a platform entry not yet reconciled to a row.
    id: int | None = None
    slug: str
    display_name: str
    kind: str
    login_url: str
    icon: str | None = None
    button_style: str | None = None


class LoginProvidersResponse(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    providers: list[LoginProviderEntry]
    # Guild-addressed listings only: the guild's display name for its login
    # page, set when the listing is non-empty and the guild is listed in the
    # directory. A private guild's listing is nameless, like an unknown id's.
    community_name: str | None = Field(
        default=None, validation_alias=AliasChoices("community_name", "guild_name")
    )


class LinkedProvider(SanitizedBaseModel):
    """A provider linked to the account, as My Settings → Security lists it."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    #: The link's id, what Disconnect names.
    id: int
    provider: LoginProviderEntry
    last_used_at: datetime | None = None


class SignInProvidersRead(SanitizedBaseModel):
    """The account's provider links, and the providers Connect offers."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    linked: list[LinkedProvider]
    available: list[LoginProviderEntry]


class ProviderLinkTicket(SanitizedBaseModel):
    """Opens one provider's sign-in for Connect, once: sent as ``link`` with the
    client's ``code_challenge`` to the provider's ``login_url``."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    ticket: str


class VerificationSendResponse(SanitizedBaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    status: str


class AccountChangeDone(VerificationSendResponse):
    """What answering a "This wasn't me" link did."""

    #: Whether the people who run this server were told, as a security case.
    platform_told: bool = False
    #: Who to tell where they weren't, if anybody is named.
    contact: str | None = None


class VerificationConfirmRequest(SanitizedBaseModel):
    token: str = Field(min_length=10)


class AccountChangeToken(SanitizedBaseModel):
    """The token from the "This wasn't me" link in an account letter."""

    token: str = Field(min_length=10)


class AccountChangeRead(SanitizedBaseModel):
    """What a "This wasn't me" link answers and what it may do."""

    #: The account notice it came in, such as ``address.removed``.
    notice: str
    #: Whether it may sign the account out everywhere.
    sign_out: bool
    #: What it may undo (``proved``, ``primary``, ``removed`` or ``passkey``),
    #: or ``None``.
    undo: str | None = None
    #: What the undo acts on, as the notice named it: an address or a
    #: passkey's name.
    subject: str | None = None


class PasswordResetRequest(SanitizedBaseModel):
    email: EmailStr


class PasswordResetSubmit(SanitizedBaseModel):
    token: str = Field(min_length=10)
    # ``max_length`` is a cheap bound so we don't argon2-hash a
    # multi-megabyte payload. The min length and breach checks live in
    # ``app.core.password_policy`` and are invoked from the endpoint,
    # so all policy failures surface with a flat error code from
    # ``PasswordMessages`` that ``errors.json`` can map.
    password: RawTextStr = Field(max_length=256)


class PasswordStepUp(SanitizedBaseModel):
    """The account's password, typed at the prompt to prove it is them."""

    password: RawTextStr = Field(min_length=1, max_length=256)


class NativeSignInRedeem(SanitizedBaseModel):
    """The code a sign-in in the phone's browser came back with, and the PKCE
    verifier the app began it with."""

    code: str = Field(max_length=4096)
    code_verifier: str = Field(min_length=43, max_length=128)

    @field_validator("code_verifier")
    @classmethod
    def _unreserved(cls, value: str) -> str:
        if not is_verifier(value):
            raise ValueError("code_verifier holds a character RFC 7636 does not allow")
        return value


class RefreshRequest(SanitizedBaseModel):
    """How a caller with no cookie presents its refresh token.

    The browser sends nothing here — its refresh token is a cookie it cannot
    read. A native client keeps its own in secure storage, so it has to hand it
    over explicitly.
    """

    refresh_token: str | None = None
    #: How long ago the person last did something here. The idle window runs
    #: from then; absent, from now.
    idle_seconds: int | None = Field(default=None, ge=0, le=1_000_000_000)


class SignedInSessionInfo(SanitizedBaseModel):
    """One place the account is signed in — a browser, the phone app or the
    desktop app — or one of its message devices that is not signed in, as its
    own "where you're signed in" list shows it. ``started_at`` is the sign-in,
    not the last renewal, so a browser left open for a month reads as a month
    old.

    ``id`` is the session, ``None`` for a message device with no live sign-in;
    ``message_device_id`` is the key store, where there is one. ``device`` marks
    a session the phone or desktop app opened, and ``widgets`` one whose
    home-screen widgets read with a key of their own. ``label`` is the name a device
    signed in with, or else derived from the user agent (``core.user_agents``). ``is_current`` marks the
    session doing the asking, which the list shows rather than offers to end.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: uuid.UUID | None
    message_device_id: uuid.UUID | None
    device: bool
    widgets: bool
    label: str | None
    kind: ClientKind
    ip: str | None
    started_at: datetime
    last_used_at: datetime | None
    is_current: bool


class UploadTokenResponse(SanitizedBaseModel):
    """Short-lived, uploads-scoped credential for native media loads.

    Native (Capacitor) <img>/<iframe> tags can't send the Authorization header
    or the HttpOnly session cookie, so they carry auth as a ``?token=`` query
    param. This token is accepted only by the /uploads + file-download
    routes and expires quickly; the 7-day session JWT never goes in a URL.
    ``expires_in`` is the lifetime in seconds so the SPA can refresh before it
    lapses.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    upload_token: str
    token_type: str = "upload_token"
    expires_in: int


class UsernameSuggestionsResponse(SanitizedBaseModel):
    """Name parts that can still be handed out, best first."""

    suggestions: list[str]


class UsernameAvailabilityResponse(SanitizedBaseModel):
    """Whether a name part can still be handed out.

    Almost always ``true``: the number behind a name is what resolves
    contention, so this answers about the two cases that survive — a reserved
    or malformed name, and one whose ten thousand numbers are all taken.
    ``reason`` carries the flat code for those.
    """

    available: bool
    reason: str | None = None
    #: The number this name would get, and the signed offer that keeps it.
    discriminator: int | None = None
    offer: str | None = None
