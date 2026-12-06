"""An AI assistant's sign-in: Sign in with Initiative's OAuth, for an MCP client.

Claude and other assistants reach the MCP server (``/api/v1/mcp``) as the person
who signed them in, through the same authorize page and token endpoint plug-ins
use (:mod:`app.services.marketplace.plugin_sign_in`). What differs is the
client and what a sign-in is:

* **The client registers itself** (RFC 7591) and is not stored. Its client id
  is its registration, sealed: the name it gave and the return addresses it
  may be sent back to. A return address is ``https`` on any host, or ``http``
  on a loopback address with any port (RFC 8252 §7.3).
* **The code** is the sign-in's outcome sealed under
  :data:`SALT_ASSISTANT_CODE` and recorded as an ``auth_challenges`` row
  answered by the client's PKCE ``S256`` challenge, as the phone app's
  hand-back code is (:mod:`app.services.auth.native_handoff`): spent once,
  counted, gone in :data:`CODE_TTL`. It names the person, the browser sign-in
  that allowed it, the client and the return address, and no place: an
  assistant reaches the person's whole account.
* **The sign-in is its own** ``auth_sessions`` chain, which copies what the
  browser's sign-in proved and is marked with the client
  (``auth_sessions.client``). It renews by the chain's own rotation, lasts as a
  device's does but never past the end the browser's sign-in has, and is
  listed and signed out like any other sign-in. Its
  access token says it is an assistant's (``cli``), and the request path reads
  it as a personal API key that reaches every community
  (:mod:`app.services.auth.credentials`).
"""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from cryptography.fernet import InvalidToken
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import API_V1_STR, settings
from app.core.encryption import (
    SALT_ASSISTANT_CLIENT,
    SALT_ASSISTANT_CODE,
    decrypt_field,
    encrypt_field,
)
from app.services.auth import challenges as challenge_service
from app.services.auth.native_handoff import is_verifier
from app.services.auth.oidc.flow_state import s256

__all__ = [
    "CLIENT_PREFIX",
    "CODE_TTL",
    "AssistantClient",
    "Redeemed",
    "RegistrationRefused",
    "client_record",
    "is_client_id",
    "issue_code",
    "mcp_resource",
    "names_mcp",
    "read_client",
    "redeem_code",
    "register",
]

CLIENT_PREFIX = "iac_"
CODE_PREFIX = "iacd_"
#: How long a code may wait in the person's browser before it is spent.
CODE_TTL = timedelta(minutes=1)
#: The most return addresses one registration may name.
MOST_REDIRECT_URIS = 8
#: The longest registration, as sealed: it comes back in every authorize
#: request's query.
_MOST_REGISTRATION_BYTES = 1024
_MOST_NAME_LENGTH = 100
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


class RegistrationRefused(Exception):
    """A registration this server will not seal (RFC 7591 §3.2.2)."""

    def __init__(self, error: str, description: str) -> None:
        super().__init__(f"{error}: {description}")
        self.error = error
        self.description = description


def _loopback(parts: Any) -> bool:
    return parts.scheme == "http" and parts.hostname in _LOOPBACK_HOSTS


def _return_address_allowed(uri: str) -> bool:
    """``https`` on any host, or ``http`` on a loopback address, absolute and
    with no fragment (RFC 6749 §3.1.2)."""
    try:
        parts = urlsplit(uri)
        parts.port  # noqa: B018 - a malformed port raises here
    except ValueError:
        return False
    if not parts.hostname or parts.fragment or parts.username or parts.password:
        return False
    return parts.scheme == "https" or _loopback(parts)


def _without_port(uri: str) -> str:
    parts = urlsplit(uri)
    host = parts.hostname or ""
    return urlunsplit(parts._replace(netloc=f"[{host}]" if ":" in host else host))


@dataclass(frozen=True)
class AssistantClient:
    """A registered assistant, read back from its client id."""

    client_id: str
    name: str
    redirect_uris: tuple[str, ...]

    @property
    def digest(self) -> str:
        """What a sign-in records of the client id: enough to tell its own
        client from another, and nothing that names the client to anybody."""
        raw = hashlib.sha256(self.client_id.encode("utf-8")).digest()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    def redirect_for(self, redirect_uri: str | None) -> str | None:
        """``redirect_uri`` when it is one this client registered: exactly,
        or for a loopback address with any port (RFC 8252 §7.3)."""
        if not redirect_uri:
            return None
        if redirect_uri in self.redirect_uris:
            return redirect_uri
        try:
            if not _loopback(urlsplit(redirect_uri)):
                return None
            asked = _without_port(redirect_uri)
        except ValueError:
            return None
        return next(
            (
                redirect_uri
                for registered in self.redirect_uris
                if _loopback(urlsplit(registered))
                and _without_port(registered) == asked
            ),
            None,
        )


def is_client_id(value: str | None) -> bool:
    """Whether ``value`` is an assistant's client id rather than a plug-in's."""
    return bool(value) and str(value).startswith(CLIENT_PREFIX)


def _texts(value: Any) -> list[str] | None:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return None
    return value


def register(metadata: Mapping[str, Any]) -> AssistantClient:
    """Seal a registration into its client id, or raise
    :class:`RegistrationRefused`.

    Only a public client is registered: no secret, the code and refresh grants,
    and the code response.
    """
    redirect_uris = _texts(metadata.get("redirect_uris"))
    if not redirect_uris or len(redirect_uris) > MOST_REDIRECT_URIS:
        raise RegistrationRefused(
            "invalid_redirect_uri",
            f"name between 1 and {MOST_REDIRECT_URIS} redirect_uris",
        )
    if not all(_return_address_allowed(uri) for uri in redirect_uris):
        raise RegistrationRefused(
            "invalid_redirect_uri",
            "each redirect_uri is https, or http on a loopback address",
        )
    method = metadata.get("token_endpoint_auth_method", "none")
    grants = _texts(metadata.get("grant_types", ["authorization_code"]))
    responses = _texts(metadata.get("response_types", ["code"]))
    if (
        method != "none"
        or grants is None
        or not set(grants) <= {"authorization_code", "refresh_token"}
        or responses is None
        or not set(responses) <= {"code"}
    ):
        raise RegistrationRefused(
            "invalid_client_metadata",
            "only a public client using the code grant is registered",
        )
    name = metadata.get("client_name")
    if not isinstance(name, str) or not name.strip():
        name = urlsplit(redirect_uris[0]).hostname or ""
    name = name.strip()[:_MOST_NAME_LENGTH]
    body = json.dumps({"n": name, "r": redirect_uris}, separators=(",", ":"))
    if len(body.encode("utf-8")) > _MOST_REGISTRATION_BYTES:
        raise RegistrationRefused(
            "invalid_client_metadata", "the registration is too long"
        )
    client_id = CLIENT_PREFIX + encrypt_field(body, SALT_ASSISTANT_CLIENT)
    return AssistantClient(
        client_id=client_id, name=name, redirect_uris=tuple(redirect_uris)
    )


def read_client(client_id: str | None) -> AssistantClient | None:
    """The registration a client id seals, or ``None``."""
    if client_id is None or not is_client_id(client_id):
        return None
    try:
        body = json.loads(
            decrypt_field(client_id[len(CLIENT_PREFIX) :], SALT_ASSISTANT_CLIENT)
        )
        name, uris = body["n"], body["r"]
    except InvalidToken, ValueError, TypeError, KeyError:
        return None
    if not isinstance(name, str) or _texts(uris) is None:
        return None
    return AssistantClient(client_id=client_id, name=name, redirect_uris=tuple(uris))


def mcp_resource() -> str:
    """The MCP server's address: the one resource an assistant signs in for."""
    return f"{settings.APP_URL.rstrip('/')}{API_V1_STR}/mcp"


def names_mcp(resource: str | None) -> bool:
    """Whether a request's ``resource`` (RFC 8707) is absent or the MCP
    server, with or without its trailing slash."""
    return resource is None or resource.rstrip("/") == mcp_resource()


def client_record(client: AssistantClient, redirect_uri: str) -> dict[str, str]:
    """What the sign-in keeps of its client (``auth_sessions.client``)."""
    return {
        "name": client.name,
        "host": urlsplit(redirect_uri).hostname or "",
        "id": client.digest,
    }


async def issue_code(
    system_session: AsyncSession,
    *,
    client: AssistantClient,
    user_id: int,
    session_id: uuid.UUID,
    redirect_uri: str,
    code_challenge: str,
) -> str:
    """A code for the person's sign-in, bound to ``code_challenge``. The caller
    commits."""
    code = CODE_PREFIX + encrypt_field(
        json.dumps(
            {
                "c": client.digest,
                "u": user_id,
                "s": str(session_id),
                "r": redirect_uri,
            },
            separators=(",", ":"),
        ),
        SALT_ASSISTANT_CODE,
    )
    await challenge_service.create(
        system_session,
        user_id=user_id,
        purpose=challenge_service.ChallengePurpose.assistant_code,
        value=code,
        answer=code_challenge,
        ttl=CODE_TTL,
    )
    return code


@dataclass(frozen=True)
class Redeemed:
    """What a spent code names: the person, and the browser sign-in that
    allowed the assistant."""

    user_id: int
    session_id: uuid.UUID


async def redeem_code(
    system_session: AsyncSession,
    *,
    client: AssistantClient,
    code: str | None,
    redirect_uri: str | None,
    code_verifier: str | None,
) -> Redeemed | None:
    """The sign-in a code names, when ``code_verifier`` answers it and it was
    issued to ``client`` for ``redirect_uri``.

    Any answer spends the code, right or wrong. ``None`` for anything that does
    not redeem; the caller commits either way.
    """
    if (
        not code
        or not code.startswith(CODE_PREFIX)
        or not code_verifier
        or not is_verifier(code_verifier)
    ):
        return None
    challenge = await challenge_service.claim_attempt(
        system_session,
        value=code,
        purposes=[challenge_service.ChallengePurpose.assistant_code],
    )
    if challenge is None:
        return None
    answered = challenge_service.answered_by(
        challenge, value=code, answer=s256(code_verifier)
    )
    spent = await challenge_service.consume(system_session, challenge)
    if not (answered and spent):
        return None
    try:
        body = json.loads(
            decrypt_field(
                code[len(CODE_PREFIX) :],
                SALT_ASSISTANT_CODE,
                ttl_seconds=int(CODE_TTL.total_seconds()),
            )
        )
        redeemed = Redeemed(user_id=int(body["u"]), session_id=uuid.UUID(body["s"]))
    except InvalidToken, ValueError, TypeError, KeyError:
        return None
    if body.get("c") != client.digest or body.get("r") != redirect_uri:
        return None
    return redeemed
