"""What a plug-in service needs from us in order to trust a call.

One public route, because there is one issuer. Initiative signs every token an
plug-in receives — the context JWT it sends with a platform call — with its own
dedicated keypair. A plug-in fetches the public half here, and picks the right key out of
the set while a rotation is in flight.

Unauthenticated by design — a public key is public, and requiring a credential
to fetch the key used to check a credential is a loop with no starting point.
Platform-addressed like the catalog: signing is deployment configuration and
names no guild.
"""

from typing import Any

from fastapi import APIRouter, HTTPException, status

from app.api.refusals import refuses
from app.core.messages import PluginServiceMessages
from app.core.security import (
    PluginPlatformSigningNotConfiguredError,
    plugin_platform_signing_enabled,
)
from app.services.marketplace import context_jwt

router = APIRouter()


@router.get(
    "/jwks.json",
    responses=refuses({503: [PluginServiceMessages.SIGNING_NOT_CONFIGURED]}),
)
async def read_plugin_platform_jwks() -> dict[str, Any]:
    """The public half of the plugin-platform signing key, as a JWKS document.

    A deployment with no keypair configured answers **503** rather than an empty
    key set. The two are very different statements: an empty ``keys`` array says
    "this platform has published no keys", which a plug-in would reasonably cache
    and then refuse every later token against. A 503 says the platform is not
    configured for plug-in traffic yet, which is what is actually true, and it is
    the same answer registering and verifying a plug-in service already give.
    """
    if not plugin_platform_signing_enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=PluginServiceMessages.SIGNING_NOT_CONFIGURED,
        )
    try:
        return context_jwt.context_jwks()
    except (
        PluginPlatformSigningNotConfiguredError,
        context_jwt.ContextTokenError,
    ) as exc:
        # Configured but unusable — an unreadable or non-Ed25519 key. Reported the
        # same way as absent, because from a plug-in's side it is the same state.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=PluginServiceMessages.SIGNING_NOT_CONFIGURED,
        ) from exc
