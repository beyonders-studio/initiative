"""Where a container plug-in hands its part of a backup over, and reads it
back for a restore.

``/c/{community_id}/plugin-parts/{part_id}``, called by the plug-in with the
token the ``backup`` or ``restore`` hook handed it as ``Authorization: Bearer``
(:mod:`app.services.tenant.plugin_parts`). The token is the whole credential:
no person's session is involved, and a request is answered 404, as for a part
that does not exist, unless the token is the part's, for that direction,
before its deadline, while its install is live in the community.

* ``PUT /{part_id}`` — a backup part's bytes, streamed, with
  ``Initiative-Part-Format`` and ``Initiative-Part-Schema-Version``. 204 once
  stored; 409 once it has been; 413 past the backup's upload limit.
* ``GET /{part_id}/data`` — a restored part's bytes.
* ``GET /{part_id}/id-map`` — the restore's map of old ids to new.
* ``POST /{part_id}/report`` — how writing the restored part ended.

Not part of the OpenAPI document: only a plug-in calls it.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response
from starlette.requests import ClientDisconnect

from app.core.body_limit import max_body
from app.core.messages import PluginPartMessages
from app.services.export import limits as export_limits
from app.services.storage import build_upload_response
from app.services.tenant import plugin_parts

router = APIRouter(include_in_schema=False)

#: What an upload's body may carry past the backup's upload limit: room for
#: the part's own count, which records the part ``too_large``, to refuse it
#: before the transport does.
_UPLOAD_SLACK_BYTES = 1024 * 1024

#: The most a report may carry: a status and a detail of 500 characters.
_REPORT_MAX_BYTES = 8 * 1024

_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


@router.put("/{part_id}")
@max_body(
    lambda: export_limits.EXPORT_MAX_BACKUP_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES,
    PluginPartMessages.TOO_LARGE,
)
async def upload_plugin_part(
    community_id: int, part_id: str, request: Request
) -> Response:
    """A backup part's bytes, stored as they stream in."""
    try:
        await plugin_parts.receive(
            community_id,
            part_id,
            request.headers.get("authorization"),
            format=request.headers.get("initiative-part-format"),
            schema_version=request.headers.get("initiative-part-schema-version"),
            content_length=request.headers.get("content-length"),
            chunks=request.stream(),
        )
    except ClientDisconnect:
        # Nothing was stored; the part still waits for an upload.
        return Response(status_code=400)
    return Response(status_code=204, headers=_HEADERS)


@router.get("/{part_id}/data")
async def download_plugin_part(
    community_id: int, part_id: str, request: Request
) -> Response:
    """A restored part's bytes."""
    blob = await plugin_parts.download(
        community_id, part_id, request.headers.get("authorization")
    )
    return build_upload_response(
        blob, media_type="application/octet-stream", headers=_HEADERS
    )


@router.get("/{part_id}/id-map")
async def plugin_part_id_map(
    community_id: int, part_id: str, request: Request
) -> Response:
    """The restore's map of old ids to new."""
    blob = await plugin_parts.id_map(
        community_id, part_id, request.headers.get("authorization")
    )
    return build_upload_response(blob, media_type="application/json", headers=_HEADERS)


@router.post("/{part_id}/report")
@max_body(lambda: _REPORT_MAX_BYTES)
async def report_plugin_part(
    community_id: int, part_id: str, request: Request
) -> Response:
    """How writing the restored part ended."""
    await plugin_parts.report(
        community_id,
        part_id,
        request.headers.get("authorization"),
        await request.body(),
    )
    return Response(status_code=204, headers=_HEADERS)
