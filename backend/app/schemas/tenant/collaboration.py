from pydantic import Base64Bytes

from app.schemas.base import DocumentedModel


class CollaborationHandover(DocumentedModel):
    """Edits a tab made while its room's socket was closed, handed over as the
    tab leaves: the Yjs update the room has not seen."""

    update: Base64Bytes
