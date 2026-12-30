"""The keys made from ``SECRET_KEY``, for a caller that holds it and for one
that holds only what was made. Imports none of the app's settings."""

import base64
import hashlib
import hmac

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


def derive_fernet_key(salt: bytes, secret_key: str) -> bytes:
    """The key of one kind of stored value (``app.core.encryption``)."""
    raw = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=salt, info=b"fernet-key"
    ).derive(secret_key.encode())
    return base64.urlsafe_b64encode(raw)


def derive_database_password(secret_key: str, role: str) -> str:
    """The password a derived login is given: one per role, from SECRET_KEY.

    The bootstrap sets it on every start, so it follows SECRET_KEY through a
    rotation without anything else to change.
    """
    return hmac.new(
        secret_key.encode(), b"database-login:" + role.encode(), hashlib.sha256
    ).hexdigest()
