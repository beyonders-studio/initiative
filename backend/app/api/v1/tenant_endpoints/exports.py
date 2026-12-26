"""Export endpoints: create (auto inline-vs-job) and download; a job is polled
through ``data_jobs``.

The artifact is content, so its download is a gated read: the download route
loads the DataJob row under RLS (own-row + guild-admin policies), asks again
that the caller reaches every initiative the artifact holds, and only then
streams the file from the guild's storage backend. Artifacts are deliberately
never registered in ``uploads``, so the guild-wide ``/uploads/{community_id}/…``
media route cannot serve them: an export is a per-user snapshot and may contain
initiative-isolated content the rest of the guild must not reach.

Every tool exports through one route, ``GET /{tool}``: the formats it offers
are its adapter's in ``ADAPTERS``.
"""

import json
from datetime import UTC, datetime, timedelta
from math import ceil
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import Field
from sqlmodel import col, select
from starlette.background import BackgroundTask

from app.api.deps import (
    GuildContext,
    GuildContextDep,
    RLSSessionDep,
    get_current_active_user,
    require_seat,
)
from app.api.refusals import (
    EXPORT_CODES,
    refuses,
)
from app.core import auth_context
from app.core.audit_events import AuditEventType
from app.core.config import settings
from app.core.messages import (
    ExportMessages,
    FolderMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    QueryMessages,
)
from app.core.tools import Tool, tool_export_source
from app.core.user_display import display_name
from app.db.query import ids_in
from app.models.platform.user import User
from app.models.platform.user_profile_view import MemberProfile
from app.models.tenant.data_job import DataJob, DataJobDirection, DataJobStatus
from app.models.tenant.initiative import Initiative
from app.schemas.kinds import require_kind
from app.schemas.query import CONDITION_FORMS, SORT_FORM, DateBucket
from app.schemas.tenant.backup_export import BackupEstimate
from app.schemas.tenant.data_job import file_expired, serialize_data_job
from app.schemas.tenant.export_job import CommunityExportStatus
from app.schemas.tenant.tool_layout import (
    MAX_FIELD_ID_LENGTH,
    MAX_HIDDEN_GROUPS,
    MAX_NODES,
)
from app.services import audit as audit_service
from app.services import data_jobs
from app.services.export import limits as export_limits
from app.services.export.adapters import ADAPTERS
from app.services.export.adapters.backup import (
    GuildExportAdapter,
    InitiativeExportAdapter,
)
from app.services.export.engine import InlineExport, start_export
from app.services.membership import initiative_scope_clause
from app.services.platform import rules
from app.services.storage import (
    build_upload_response,
    content_disposition_attachment,
    get_guild_storage,
)
from app.services.tenant.initiatives import keeps_content_in

router = APIRouter()


CurrentUserDep = Annotated[User, Depends(get_current_active_user)]


def _inline_response(result: InlineExport) -> Response:
    # The filename can carry user text (file titles, original upload
    # names) — the helper escapes it (RFC 5987) so it can't break the header.
    headers = {"Content-Disposition": content_disposition_attachment(result.filename)}
    if isinstance(result.content, bytes):
        return Response(
            content=result.content, media_type=result.content_type, headers=headers
        )
    # A stored file or an archive on disk streams rather than being read in.
    response = build_upload_response(
        result.content, headers=headers, media_type=result.content_type
    )
    if result.temporary is not None:
        response.background = BackgroundTask(result.temporary.unlink, missing_ok=True)
    return response


def _allow_job(guild_context: GuildContext) -> bool:
    """Enqueueing a job authors a row. A guild in read_only lifecycle can't
    write, and neither can a grantee: a grant reaches existing content. Inline
    export stays available to all — it is a formatted read."""
    if guild_context.content_read_only:
        return False
    return not guild_context.is_pam


def _job_response(
    job: DataJob, *, guild_id: int, status_code: int = status.HTTP_200_OK
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=serialize_data_job(job, guild_id=guild_id).model_dump(mode="json"),
    )


async def _start_export(
    session: RLSSessionDep,
    current_user: User,
    guild_context: GuildContext,
    *,
    source: str,
    format: str,
    params: dict[str, Any],
) -> InlineExport | DataJob:
    """Start an export through the engine: rendered here when it is small, or
    queued as a job the caller polls."""
    return await start_export(
        session,
        user=current_user,
        guild_id=guild_context.guild_id,
        source=source,
        format=format,
        params=params,
        allow_job=_allow_job(guild_context),
    )


def _export_response(
    result: InlineExport | DataJob, guild_context: GuildContext
) -> Response:
    """The file itself for an inline export; ``202`` and the job for a queued
    one."""
    if isinstance(result, InlineExport):
        return _inline_response(result)
    return _job_response(
        result, guild_id=guild_context.guild_id, status_code=status.HTTP_202_ACCEPTED
    )


@router.get(
    "/tasks",
    response_model=None,
    responses=refuses(
        {
            400: [
                ExportMessages.EXPORT_INVALID_PARAMS,
                ExportMessages.EXPORT_TOO_LARGE,
                QueryMessages.INVALID_CONDITIONS,
                QueryMessages.INVALID_SORT_FIELDS,
            ],
            403: [
                ExportMessages.EXPORT_WRITE_REQUIRED,
                InitiativeMessages.CONTENT_KEPT_IN,
            ],
            429: [ExportMessages.EXPORT_JOB_LIMIT_REACHED],
            503: [ExportMessages.EXPORT_RENDER_FAILED],
        }
    ),
)
async def export_tasks(
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
    # Literal so the HTTP layer 422s garbage and OpenAPI carries the enum;
    # grows as formats land. The registry still guards per-source combos.
    format: Literal["pdf", "csv", "xlsx", "md"] = Query(default="pdf"),
    conditions: str | None = Query(
        default=None, description="Same JSON filter conditions as the task list"
    ),
    sort: str | None = Query(
        default=None, description=f"The task list's order. {SORT_FORM}"
    ),
    tz: str | None = Query(default=None, description="IANA timezone name"),
    include_archived: bool = Query(default=False),
    layout: Literal["table", "checklist", "detailed"] = Query(
        default="table",
        description=(
            "Report layout. Markdown: a table (default) or a GitHub-style task "
            "list (checklist). PDF: the default table, or 'detailed' for a "
            "one-task-per-page report with description, checklist and comments. "
            "Ignored by csv/xlsx."
        ),
    ),
    group_by: str | None = Query(
        default=None,
        max_length=64,
        description=(
            "The field the list is grouped by, as GET /tasks/groups takes it: "
            "each task is listed under every group it is in, the groups in the "
            "list's order"
        ),
    ),
    bucket: DateBucket | None = Query(
        default=None, description="For a date: the bucket of the calendar it groups by"
    ),
    hidden_groups: list[str] | None = Query(
        default=None,
        max_length=MAX_HIDDEN_GROUPS,
        description="The keys of the groups the list leaves out",
    ),
    columns: list[Annotated[str, Field(max_length=MAX_FIELD_ID_LENGTH)]] | None = Query(
        default=None,
        max_length=MAX_NODES,
        description=(
            "The layout fields the list's table shows, in order (``title``, "
            "``dueDate``, ``property:<id>``, ``plugin:<install>:<key>``). "
            "The status follows them, as the table draws it."
        ),
    ),
    detail: list[Annotated[str, Field(max_length=MAX_FIELD_ID_LENGTH)]] | None = Query(
        default=None,
        max_length=MAX_NODES,
        description=(
            "For the detailed PDF: the task page's parts in its order, its "
            "fields and ``status``, ``dates``, ``properties``, ``description``, "
            "``checklist`` and ``comments``"
        ),
    ),
) -> Response | JSONResponse:
    """Export the task list (the same visibility and filters as ``GET
    /tasks``) as a formatted file. Small results render inline and return
    the file directly; large results return ``202`` with a queued job to poll
    and download."""
    result = await _start_export(
        session,
        current_user,
        guild_context,
        source="tasks",
        format=format,
        params={
            "conditions": conditions,
            "sort": sort,
            "tz": tz,
            "include_archived": include_archived,
            "layout": layout,
            "group_by": group_by,
            "bucket": bucket.value if bucket else None,
            "hidden_groups": hidden_groups,
            "columns": columns,
            "detail": detail,
        },
    )
    return _export_response(result, guild_context)


@router.get(
    "/events",
    response_model=None,
    responses=refuses(
        {
            400: [
                ExportMessages.EXPORT_INVALID_PARAMS,
                ExportMessages.EXPORT_TOO_LARGE,
                QueryMessages.INVALID_CONDITIONS,
            ],
            403: [
                ExportMessages.EXPORT_WRITE_REQUIRED,
                InitiativeMessages.CONTENT_KEPT_IN,
            ],
            422: [PluginMessages.REFERENCE_UNKNOWN],
            429: [ExportMessages.EXPORT_JOB_LIMIT_REACHED],
            503: [ExportMessages.EXPORT_RENDER_FAILED],
        }
    ),
)
async def export_events(
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
    format: Literal["ics"] = Query(default="ics"),
    initiative_id: int | None = Query(default=None),
    scope: Literal["community"] | None = Query(default=None),
    calendar_ids: list[int] | None = Query(default=None),
    exclude_calendar_ids: list[int] | None = Query(
        default=None, description="Calendars to leave out, such as hidden ones"
    ),
    conditions: str | None = Query(
        default=None,
        description=f"JSON list of filter conditions on the events. {CONDITION_FORMS}",
    ),
    start_after: datetime | None = Query(
        default=None, description="Same date range as the event list"
    ),
    start_before: datetime | None = Query(default=None),
    tz: str | None = Query(
        default=None,
        max_length=64,
        description="IANA timezone for the file name's date",
    ),
) -> Response | JSONResponse:
    """Export calendar events (the same visibility and filters as ``GET
    /calendar-events``) as one iCalendar file: every date, unless a range is
    given. A repeating event starting in the range travels whole, with its
    changed occurrences. Small results return the file directly; large results
    return ``202`` with a queued job to poll and download."""
    result = await _start_export(
        session,
        current_user,
        guild_context,
        source="events",
        format=format,
        params={
            "initiative_id": initiative_id,
            "scope": scope,
            "calendar_ids": calendar_ids,
            "exclude_calendar_ids": exclude_calendar_ids,
            "conditions": conditions,
            "start_after": start_after.isoformat() if start_after else None,
            "start_before": start_before.isoformat() if start_before else None,
            "tz": tz,
        },
    )
    return _export_response(result, guild_context)


def _parse_json_param(raw: str | None) -> dict | None:
    """`include`/`formats` arrive as JSON-string query params (the same
    convention as the task list's `conditions`). Shape validation happens in
    the adapter at count time; here we only reject non-JSON/non-object."""
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ExportMessages.EXPORT_INVALID_PARAMS,
        )
    if not isinstance(value, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ExportMessages.EXPORT_INVALID_PARAMS,
        )
    return value


_FILTERS_DESCRIPTION = (
    "JSON object of tool→filters narrowing what each tool exports: the tool's "
    "own list filters (as its list route takes them, such as "
    '``{"project": {"tag_ids": [3]}}``), and for calendars an ``events`` date '
    "range. ``archived`` omitted exports live and archived rows alike."
)


async def _guild_export_available_at(session) -> datetime | None:
    """When the next whole-community export may start — ``None`` for now.

    A whole community's content is not a thing to re-read on a loop. The bound
    that actually matters for what this costs a deployment: one community-wide
    export per the deployment's ``community_export_cooldown_hours``, counted across the community
    rather than per person, so a second admin does not reset it. Failed and
    expired jobs do not hold the door — only work that was really done counts.

    One definition, asked twice: the gate below refuses on it and the status
    endpoint reports it, so what the settings page says and what the door
    does cannot come apart.
    """
    hours = (await rules.platform_values(session))["community_export_cooldown_hours"]
    if hours <= 0:
        return None
    window = timedelta(hours=hours)
    started_at = (
        await session.exec(
            select(DataJob.created_at)
            .where(
                DataJob.direction == DataJobDirection.export,
                DataJob.source == "community",
                DataJob.status.in_(
                    (
                        DataJobStatus.queued,
                        DataJobStatus.running,
                        DataJobStatus.done,
                    )
                ),
                DataJob.created_at >= datetime.now(UTC) - window,
            )
            .order_by(col(DataJob.created_at).desc())
            .limit(1)
        )
    ).first()
    return started_at + window if started_at is not None else None


async def _require_guild_cooldown_elapsed(session) -> None:
    """Refuse a community-wide export inside the cooldown, saying how long is
    left — the same number the settings page counts down."""
    available_at = await _guild_export_available_at(session)
    if available_at is None:
        return
    seconds_left = (available_at - datetime.now(UTC)).total_seconds()
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=ExportMessages.EXPORT_COOLDOWN_ACTIVE,
        headers={"Retry-After": str(max(1, ceil(seconds_left)))},
    )


# NOTE: literal paths below must stay declared before the parametric
# ``/{job_id}`` routes, or "estimate" would be parsed as a job id.
@router.get(
    "/estimate",
    response_model=BackupEstimate,
    responses=refuses(
        {
            400: [
                ExportMessages.EXPORT_INVALID_FORMAT,
                ExportMessages.EXPORT_INVALID_PARAMS,
                QueryMessages.INVALID_CONDITIONS,
                QueryMessages.INVALID_SORT_FIELDS,
            ],
            403: [
                ExportMessages.EXPORT_SUPERADMIN_REQUIRED,
                InitiativeMessages.MANAGER_REQUIRED,
            ],
            404: [
                ExportMessages.EXPORT_INVALID_PARAMS,
                FolderMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
            ],
            422: [PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def estimate_aggregate_export(
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
    scope: Literal["initiative", "community"] = Query(),
    initiative_id: int | None = Query(
        default=None, description="Required when scope=initiative"
    ),
    include_uploads: bool = Query(default=True),
    filters: str | None = Query(default=None, description=_FILTERS_DESCRIPTION),
) -> BackupEstimate:
    """Pre-flight numbers for the export wizard: per-tool entity counts and
    the uploads footprint (approximate — embedded document images resolve at
    build time), plus the row/byte ceilings so the client can warn before
    submitting. Community scope requires the community's seat."""
    from app.services.export.adapters.backup import estimate_backup

    if scope == "community":
        require_seat(guild_context, detail=ExportMessages.EXPORT_SUPERADMIN_REQUIRED)
    return await estimate_backup(
        session,
        current_user,
        guild_context.guild_id,
        # A backup records its scope as "guild" in its manifest.
        scope="guild" if scope == "community" else scope,
        initiative_id=initiative_id,
        include_uploads=include_uploads,
        filters=_parse_json_param(filters),
    )


@router.get(
    "/initiative",
    response_model=None,
    responses=refuses(
        {
            400: [
                *EXPORT_CODES,
                QueryMessages.INVALID_CONDITIONS,
                QueryMessages.INVALID_SORT_FIELDS,
            ],
            403: [
                KindMessages.NO_ACCESS,
                ExportMessages.EXPORT_WRITE_REQUIRED,
                InitiativeMessages.MANAGER_REQUIRED,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [
                ExportMessages.EXPORT_INVALID_PARAMS,
                FolderMessages.NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
            ],
            422: [PluginMessages.REFERENCE_UNKNOWN],
            429: [ExportMessages.EXPORT_JOB_LIMIT_REACHED],
            503: [ExportMessages.EXPORT_RENDER_FAILED],
        }
    ),
)
async def export_initiative(
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
    initiative_id: int = Query(),
    mode: Literal["backup", "report"] = Query(default="backup"),
    include: str | None = Query(
        default=None,
        description=(
            'JSON object of tool→bool, e.g. {"project": true, "calendar": false}. '
            "Omitted = every tool."
        ),
    ),
    formats: str | None = Query(
        default=None,
        description=(
            "Report mode: JSON object of tool→format; the file entry is a "
            'nested map, e.g. {"project": "pdf", "file": {"lexical": "md", '
            '"sheet": "xlsx"}}. Unlisted tools use their backup format.'
        ),
    ),
    include_uploads: bool = Query(
        default=True, description="Backup mode: bundle referenced upload blobs"
    ),
    filters: str | None = Query(default=None, description=_FILTERS_DESCRIPTION),
    tz: str | None = Query(
        default=None, max_length=64, description="IANA timezone for report timestamps"
    ),
) -> Response | JSONResponse:
    """Export a whole initiative as one zip: ``backup`` bundles every included
    tool's importable JSON envelope plus a ``manifest.json`` (optionally with
    the upload blobs the files reference); ``report`` renders each tool in
    the caller's chosen format. Requires reaching the initiative; per-entity
    sharing applies throughout, and projects are included with read access.
    Always returns ``202`` with a queued job to poll and download."""
    result = await _start_export(
        session,
        current_user,
        guild_context,
        source="initiative",
        format="zip",
        params={
            "initiative_id": initiative_id,
            "mode": mode,
            "include": _parse_json_param(include),
            "formats": _parse_json_param(formats),
            "include_uploads": include_uploads,
            "filters": _parse_json_param(filters),
            "tz": tz,
        },
    )

    job_id = None if isinstance(result, InlineExport) else result.id
    await audit_service.record(
        session,
        event_type=AuditEventType.INITIATIVE_EXPORTED,
        actor_user_id=current_user.id,
        guild_id=guild_context.guild_id,
        target_type="export_job" if job_id is not None else "initiative",
        target_id=job_id if job_id is not None else initiative_id,
        detail={
            "mode": mode,
            "include_uploads": include_uploads,
            "initiative_id": initiative_id,
            "job_id": job_id,
        },
    )
    await session.commit()
    # An aggregate export is always a job.
    return _export_response(result, guild_context)


@router.get(
    "/community",
    response_model=None,
    responses=refuses(
        {
            400: [
                *EXPORT_CODES,
                QueryMessages.INVALID_CONDITIONS,
                QueryMessages.INVALID_SORT_FIELDS,
            ],
            403: [
                KindMessages.NO_ACCESS,
                ExportMessages.EXPORT_OUT_OF_REACH,
                ExportMessages.EXPORT_SUPERADMIN_REQUIRED,
                ExportMessages.EXPORT_WRITE_REQUIRED,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [
                FolderMessages.NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
            ],
            422: [PluginMessages.REFERENCE_UNKNOWN],
            429: [
                ExportMessages.EXPORT_COOLDOWN_ACTIVE,
                ExportMessages.EXPORT_JOB_LIMIT_REACHED,
            ],
            503: [ExportMessages.EXPORT_RENDER_FAILED],
        }
    ),
)
async def export_community(
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
    mode: Literal["backup", "report"] = Query(default="backup"),
    include: str | None = Query(
        default=None, description="JSON object of tool→bool; omitted = every tool"
    ),
    formats: str | None = Query(
        default=None,
        description="Report mode: JSON object of tool→format (see /exports/initiative)",
    ),
    include_uploads: bool = Query(
        default=True, description="Backup mode: bundle referenced upload blobs"
    ),
    filters: str | None = Query(default=None, description=_FILTERS_DESCRIPTION),
    tz: str | None = Query(
        default=None, max_length=64, description="IANA timezone for report timestamps"
    ),
) -> Response | JSONResponse:
    """Export the whole community — every initiative the same way
    ``/exports/initiative`` exports one, in a single zip. The community's seat
    only (held outright; the adapter re-checks at render time so a vacated
    seat fails the job closed), and once per cooldown window. Always returns
    ``202`` with a queued job to poll and download."""
    require_seat(guild_context, detail=ExportMessages.EXPORT_SUPERADMIN_REQUIRED)
    _require_ai_reaches_all(guild_context)
    await _require_guild_cooldown_elapsed(session)
    result = await _start_export(
        session,
        current_user,
        guild_context,
        source="community",
        format="zip",
        params={
            "mode": mode,
            "include": _parse_json_param(include),
            "formats": _parse_json_param(formats),
            "include_uploads": include_uploads,
            "filters": _parse_json_param(filters),
            "tz": tz,
        },
    )

    job_id = None if isinstance(result, InlineExport) else result.id
    await audit_service.record(
        session,
        event_type=AuditEventType.GUILD_EXPORTED,
        actor_user_id=current_user.id,
        guild_id=guild_context.guild_id,
        target_type="export_job" if job_id is not None else "guild",
        target_id=job_id if job_id is not None else guild_context.guild_id,
        detail={
            "mode": mode,
            "include_uploads": include_uploads,
            "job_id": job_id,
        },
    )
    await session.commit()
    # An aggregate export is always a job.
    return _export_response(result, guild_context)


@router.get(
    "/community/status",
    response_model=CommunityExportStatus,
    responses=refuses({403: [ExportMessages.EXPORT_SUPERADMIN_REQUIRED]}),
)
async def read_community_export_status(
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
) -> CommunityExportStatus:
    """The state of this community's whole-community export, before anybody
    opens the wizard: the last one taken — who took it, how it ended, and
    whether its archive is still there — and when the next one may start.

    Seat-only, like the export it describes. Two bounded reads: the newest
    ``guild`` job, and the cooldown the create route enforces.
    """
    require_seat(guild_context, detail=ExportMessages.EXPORT_SUPERADMIN_REQUIRED)
    latest = (
        await session.exec(
            select(DataJob)
            .where(
                DataJob.direction == DataJobDirection.export,
                DataJob.source == "community",
            )
            .order_by(col(DataJob.created_at).desc())
            .limit(1)
        )
    ).first()
    # Read through the member view, so the name is the one set in this
    # community, or the handle, as everywhere else. Empty where the account is gone;
    # the page says who it was missing in its own words.
    started_by = None
    if latest is not None:
        started_by = display_name(await session.get(MemberProfile, latest.created_by))
    return CommunityExportStatus(
        cooldown_hours=(await rules.platform_values(session))[
            "community_export_cooldown_hours"
        ],
        next_available_at=await _guild_export_available_at(session),
        latest=serialize_data_job(latest, guild_id=guild_context.guild_id)
        if latest is not None
        else None,
        latest_started_by=started_by or None,
    )


def _require_ai_reaches_all(guild_context: GuildContext) -> None:
    """Refuse a request serving AI the whole community's backup unless AI
    reaches all of it: the backup holds its files and its plug-ins' data
    beside its initiatives."""
    if auth_context.current().ai and not guild_context.ai_reaches_all:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ExportMessages.EXPORT_OUT_OF_REACH,
        )


async def _require_reach(
    session: RLSSessionDep, user: User, initiative_ids: list[int]
) -> None:
    """Refuse unless the caller reaches every initiative in ``initiative_ids``.
    One they cannot see, purged, in a trash they don't see or private to
    others, is not reached."""
    if not initiative_ids:
        return
    reached = (
        await session.exec(
            select(Initiative.id).where(
                ids_in(Initiative.id, initiative_ids),
                initiative_scope_clause(user.id, Initiative.id),
            )
        )
    ).all()
    if set(initiative_ids) - set(reached):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ExportMessages.EXPORT_OUT_OF_REACH,
        )


@router.get(
    "/jobs/{job_id}/download",
    responses=refuses(
        {
            403: [
                ExportMessages.EXPORT_OUT_OF_REACH,
                ExportMessages.EXPORT_SUPERADMIN_REQUIRED,
                InitiativeMessages.CONTENT_KEPT_IN,
                InitiativeMessages.MANAGER_REQUIRED,
            ],
            404: [ExportMessages.EXPORT_JOB_NOT_FOUND],
            409: [ExportMessages.EXPORT_DELIVERED, ExportMessages.EXPORT_NOT_READY],
            410: [ExportMessages.EXPORT_EXPIRED],
        }
    ),
)
async def download_export_artifact(
    job_id: int,
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
) -> Response:
    """Stream a finished export's artifact. The RLS-gated job lookup and the
    initiatives the artifact holds are the authorization, asked now rather
    than when it was rendered; storage is touched only after both pass."""
    job = await data_jobs.find(session, job_id, DataJobDirection.export)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ExportMessages.EXPORT_JOB_NOT_FOUND,
        )
    if file_expired(job):
        # Past its expiry the artifact is gone or about to be: the next GC
        # pass deletes it, and until then it is no longer served.
        raise HTTPException(
            status_code=status.HTTP_410_GONE, detail=ExportMessages.EXPORT_EXPIRED
        )
    if job.status != DataJobStatus.done or not job.file_ref:
        # A delivered job is finished and has nothing to download — it was
        # written to the operator's destination, which the job row names.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=ExportMessages.EXPORT_DELIVERED
            if job.destination_ref
            else ExportMessages.EXPORT_NOT_READY,
        )
    if job.initiative_ids is None:
        # Rendered before the job recorded what it holds.
        raise HTTPException(
            status_code=status.HTTP_410_GONE, detail=ExportMessages.EXPORT_EXPIRED
        )
    if job.source == "community":
        require_seat(guild_context, detail=ExportMessages.EXPORT_SUPERADMIN_REQUIRED)
        _require_ai_reaches_all(guild_context)
    await _require_reach(session, current_user, job.initiative_ids)
    # A file rendered with a person's reach may hold rows of no initiative,
    # which AI reaches only where the community lets it reach every one.
    if (
        auth_context.current().ai
        and not (job.params or {}).get("ai")
        and not guild_context.ai_chose(None)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ExportMessages.EXPORT_OUT_OF_REACH,
        )
    # An initiative's export is served, as it is taken, to those who manage it.
    if job.source == InitiativeExportAdapter.source:
        held = await session.exec(
            select(Initiative.actions).where(
                ids_in(Initiative.id, job.initiative_ids),
                Initiative.deleted_at.is_(None),
            )
        )
        if any("manage" not in (actions or ()) for actions in held):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=InitiativeMessages.MANAGER_REQUIRED,
            )
    # The backups take an initiative that keeps its content in; any other file
    # is refused once one of the initiatives it holds does.
    if job.source not in (
        InitiativeExportAdapter.source,
        GuildExportAdapter.source,
    ) and await keeps_content_in(session, job.initiative_ids):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=InitiativeMessages.CONTENT_KEPT_IN,
        )
    storage = get_guild_storage(guild_context.guild_id)
    # Recover the download name from the artifact key. A named artifact
    # (passthrough / .lexical) is stored as `exports/{job_id}-{filename}`;
    # strip the id prefix back off. The id is the one the job had when it was
    # rendered, which an export from before 20261030_0564 no longer has. A
    # generic artifact is `exports/{job_id}.{format}` — no such prefix, so use
    # the generic name. build_upload_response escapes the name (RFC 5987) —
    # original filenames are user text and must not break out of the header.
    basename = job.file_ref.rsplit("/", 1)[-1]
    rendered_id, named, filename = basename.partition("-")
    if not (named and rendered_id.isdigit() and filename):
        filename = f"{job.source}-{job.id}.{job.format}"

    # Where the operator has turned it on and the backend can sign a URL,
    # redirect to it: the bytes then travel from the object store to the
    # client instead of through this process for the length of the download.
    # The authorization is unchanged — the checks above decided this, and the
    # URL is minted only after they passed. A filesystem backend signs nothing
    # and returns None, so those deployments keep the proxied response
    # whatever the setting says.
    signed = (
        storage.presign_get(
            job.file_ref,
            ttl=export_limits.EXPORT_DOWNLOAD_URL_TTL_SECONDS,
            filename=filename,
        )
        if settings.EXPORT_PRESIGNED_DOWNLOADS
        else None
    )
    if signed:
        return RedirectResponse(
            url=signed, status_code=status.HTTP_307_TEMPORARY_REDIRECT
        )

    blob = storage.open_readable(job.file_ref)
    if blob is None:  # GC'd or missing — fail closed
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ExportMessages.EXPORT_JOB_NOT_FOUND,
        )
    return build_upload_response(blob, filename=filename)


#: The format asked for when none is. A file has none: which formats are
#: valid depends on its type, so the caller names one.
_DEFAULT_FORMATS: dict[Tool, str | None] = {
    Tool.file: None,
    Tool.calendar: "ics",
}

#: What each tool exports to, from its adapter.
_TOOL_FORMATS = {tool: ADAPTERS[tool_export_source(tool)].formats for tool in Tool}

#: Every format some tool exports, so OpenAPI carries the choices and an
#: unknown one is refused at the HTTP layer. Which of them a given tool takes
#: is its adapter's answer, which the engine checks.
_ALL_FORMATS = tuple(sorted({f for formats in _TOOL_FORMATS.values() for f in formats}))
ToolExportFormat: Any = Literal[_ALL_FORMATS]  # ty: ignore[invalid-type-form]
_FORMAT_DESCRIPTION = (
    "One of the tool's export formats ("
    + "; ".join(f"{t.value}: {', '.join(f)}" for t, f in _TOOL_FORMATS.items())
    + "; an installed tool plug-in: json, and csv or xlsx when it has one "
    "item table). ``json`` is the importable envelope. A file's formats "
    "depend on its type, so it has no default; a calendar defaults to "
    "``ics``, every other tool to ``json``"
)


@router.get(
    "/{tool}",
    response_model=None,
    responses=refuses(
        {
            400: [
                *EXPORT_CODES,
                QueryMessages.INVALID_CONDITIONS,
                QueryMessages.INVALID_SORT_FIELDS,
            ],
            403: [
                KindMessages.NO_ACCESS,
                ExportMessages.EXPORT_OWNER_REQUIRED,
                ExportMessages.EXPORT_SUPERADMIN_REQUIRED,
                ExportMessages.EXPORT_WRITE_REQUIRED,
                InitiativeMessages.CONTENT_KEPT_IN,
                InitiativeMessages.MANAGER_REQUIRED,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [
                ExportMessages.EXPORT_INVALID_PARAMS,
                ExportMessages.EXPORT_UNKNOWN_SOURCE,
                FolderMessages.NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
            ],
            422: [PluginMessages.REFERENCE_UNKNOWN],
            429: [ExportMessages.EXPORT_JOB_LIMIT_REACHED],
            503: [ExportMessages.EXPORT_RENDER_FAILED],
        }
    ),
)
async def export_tool(
    tool: str,
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
    ids: list[int] | None = Query(
        default=None,
        description="What to export: one artifact per id, zipped when there is "
        "more than one",
    ),
    format: ToolExportFormat | None = Query(
        default=None, description=_FORMAT_DESCRIPTION
    ),
    initiative_id: int | None = Query(
        default=None,
        description="Calendars only: with no ids, every calendar the caller may "
        "export in this initiative",
    ),
    filters: str | None = Query(
        default=None,
        description="JSON object narrowing the export: the tool's own list "
        "filters, for calendars an ``events`` date range "
        '(``{"events": {"start_after": …, "start_before": …}}``), and for a '
        'wiki one ``page`` of it on its own (``{"page": {"id": …}}``)',
    ),
    tz: str | None = Query(
        default=None, max_length=64, description="IANA timezone for report timestamps"
    ),
) -> Response:
    """Export a selection of one tool's entities: a built-in tool's, or an
    installed tool plug-in's, by its kind. Each takes the export action on
    it. Small selections return the file inline; large ones return ``202``
    with a queued job to poll and download."""
    require_kind(guild_context.tools, tool, Tool, items=False)
    builtin = Tool(tool) if tool in Tool else None
    params: dict[str, Any] = {
        f"{tool}_ids": ids,
        "filters": _parse_json_param(filters),
        "tz": tz,
    }
    if initiative_id is not None:
        params["initiative_id"] = initiative_id
    result = await _start_export(
        session,
        current_user,
        guild_context,
        source=tool if builtin is None else tool_export_source(builtin),
        format=format
        or (_DEFAULT_FORMATS.get(builtin, "json") if builtin is not None else "json")
        or "",
        params=params,
    )
    return _export_response(result, guild_context)
