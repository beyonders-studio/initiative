"""A deployment's legal documents, read through the app.

Unauthenticated: the signup form links here, and nobody is signed in yet.

The documents are served by the external portal the deployment names; this
router is the app's window onto them, so a reader on the native build — whose
origin is not an ``https://`` one — sees the same policy as a reader on the
web. A deployment that names no portal has no terms of its own, and every
route here answers 404.
"""

from datetime import date

from fastapi import APIRouter, Header, HTTPException, Response, status

from app.api.refusals import refuses
from app.core.messages import LegalMessages
from app.schemas.base import DocumentedModel
from app.services.platform import legal as legal_service

router = APIRouter()

#: Passed through from the portal, which serves a content ETag and no freshness
#: lifetime: the reader's browser keeps its copy but asks before reusing it, so
#: a corrected policy reaches them on their next look.
_CACHE_CONTROL = "public, no-cache"


class LegalDocumentRead(DocumentedModel):
    """One document in the index — everything but the text."""

    slug: str
    title: str
    version: str | None = None
    """What the publisher calls this revision, which an acceptance is
    recorded against."""
    effective_date: date | None = None
    sha256: str | None = None
    """Digest of the exact bytes ``/legal/{slug}`` serves. ``null`` for a document
    hosted elsewhere."""
    url: str | None = None
    """Where the document is when it is hosted elsewhere: link to it, as
    ``/legal/{slug}`` answers 404."""


class LegalIndexRead(DocumentedModel):
    documents: list[LegalDocumentRead]
    required: list[str]
    """The slugs an account must accept to exist on this server. Empty when it requires
    none."""


def _require_enabled() -> None:
    if not legal_service.legal_documents_enabled():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=LegalMessages.NOT_CONFIGURED
        )


@router.get(
    "/legal",
    response_model=LegalIndexRead,
    responses=refuses(
        {404: [LegalMessages.NOT_CONFIGURED], 503: [LegalMessages.PORTAL_UNAVAILABLE]}
    ),
)
async def read_legal_index() -> LegalIndexRead:
    """The legal documents this server asks people to agree to, and which of them
    an account has to accept. 404 where it has none."""
    _require_enabled()
    try:
        documents = await legal_service.get_index()
    except legal_service.LegalPortalUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=LegalMessages.PORTAL_UNAVAILABLE,
        ) from exc
    return LegalIndexRead(
        documents=[
            LegalDocumentRead(
                slug=document.slug,
                title=document.title,
                version=document.version,
                effective_date=document.effective_date,
                sha256=document.sha256,
                url=document.url,
            )
            for document in documents
        ],
        required=[document.slug for document in documents if document.required],
    )


@router.get(
    "/legal/{slug}",
    response_class=Response,
    responses=refuses(
        {
            404: [LegalMessages.DOCUMENT_NOT_FOUND, LegalMessages.NOT_CONFIGURED],
            503: [LegalMessages.PORTAL_UNAVAILABLE],
        }
    ),
)
async def read_legal_document(
    slug: str,
    if_none_match: str | None = Header(default=None, alias="If-None-Match"),
) -> Response:
    """One legal document's page. Send its last ``ETag`` as ``If-None-Match`` to
    be answered 304 while it is unchanged."""
    _require_enabled()
    try:
        document = await legal_service.get_document(slug, if_none_match=if_none_match)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=LegalMessages.DOCUMENT_NOT_FOUND,
        ) from exc
    except legal_service.LegalPortalUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=LegalMessages.PORTAL_UNAVAILABLE,
        ) from exc
    headers = {"Cache-Control": _CACHE_CONTROL}
    if document.etag:
        headers["ETag"] = document.etag
    if not document.content:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(
        content=document.content, media_type=document.media_type, headers=headers
    )
