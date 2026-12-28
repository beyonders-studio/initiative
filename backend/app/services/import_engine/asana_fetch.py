"""Reading an Asana workspace into one bundle: the job's start and its fetch.

The job is the Atlassian one's (:mod:`.atlassian_job`) with source
:data:`SOURCE`: the token is stored encrypted on the row, the worker reads
the workspace into a backup-shaped zip, the job waits at ``staged`` for the
review and the people step, and the backup restore writes it.

Each ticked portfolio is a new initiative under its name, and so is each
portfolio inside it; projects ticked on their own land in the initiative the
person chose. A project in several ticked portfolios lands in the first.
"""

from __future__ import annotations

import asyncio
import mimetypes
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from cryptography.fernet import InvalidToken
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.encryption import SALT_IMPORT_CREDENTIAL, decrypt_field, encrypt_field
from app.core.messages import ImportEngineMessages
from app.core.tools import Tool, tool_envelope_type
from app.core.version import get_version
from app.models.platform.user import User, UserStatus
from app.models.tenant._mixins import ActorKind
from app.models.tenant.data_job import DataJob, DataJobDirection, DataJobStatus
from app.schemas.tenant.import_job import AtlassianDroppedItem, AtlassianFetchSummary
from app.services.import_engine import asana, asana_mapping, jira_attachments
from app.services.import_engine import engine as import_engine
from app.services.import_engine import limits as import_limits
from app.services.import_engine.asana import AsanaCredential
from app.services.import_engine.asana_mapping import (
    Names,
    Placement,
    ProjectRead,
    Tally,
)
from app.services.import_engine.atlassian_bundle import (
    BundleInitiative,
    BundlePost,
    BundleWriter,
    merge_people,
)
from app.services.import_engine.atlassian_job import (
    StagedFetch,
    _stage,
    _unique,
    summary_of,
)
from app.services.import_engine.common import load_guild_member_handles
from app.services.import_engine.contract import ImportEngineError
from app.services.import_engine.jira_fetch import FetchReport, _people
from app.services.import_engine.source_api import (
    MAX_PROBE_ENTRIES,
    Heartbeat,
    Walk,
    throttled,
)
from app.services.tenant import attachments as attachments_service
from app.services.tenant import task_statuses, task_types

#: ``data_jobs.source`` for every import read from Asana.
SOURCE = "asana"

_PROJECT_ENVELOPE = tool_envelope_type(Tool.project)
_FILE_ENVELOPE = tool_envelope_type(Tool.file)
_POST_ENVELOPE = tool_envelope_type(Tool.post)
_DASHBOARD_ENVELOPE = tool_envelope_type(Tool.dashboard)

#: The most one listing — a project's status updates, a task's comments —
#: is read to: the import's row bound, which no real one comes near.
_MAX_LISTED = import_limits.IMPORT_FETCH_MAX_ROWS

#: What one record Asana will not hand over fails with, once the workspace
#: has answered: that record is left out, not the import.
_ONE_UNREADABLE = (
    ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE,
    ImportEngineMessages.IMPORT_SOURCE_AUTH,
)


async def start_import(
    session: AsyncSession,
    *,
    user: User,
    guild_id: int,
    credential: AsanaCredential,
    workspace_gid: str,
    portfolio_gids: list[str],
    project_gids: list[str],
    initiative_id: int | None,
    include_comments: bool = True,
    include_attachments: bool = True,
) -> DataJob:
    """Queue a job that reads these portfolios and projects.

    Refused now when nothing is ticked, and when projects are ticked on their
    own without an initiative the person may create projects in. The worker
    asks again before it reads anything, and the apply a third time. Whether
    the person holds the community's seat, which a new initiative needs, is
    the caller's to ask; the worker and the apply ask it too.
    """
    portfolios = _unique(portfolio_gids)
    projects = _unique(project_gids)
    if not portfolios and not projects:
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_NOTHING_SELECTED)
    if projects:
        if initiative_id is None:
            raise ImportEngineError(ImportEngineMessages.IMPORT_INVALID_PARAMS)
        await import_engine.load_target_initiative(
            session,
            guild_id=guild_id,
            initiative_id=initiative_id,
            importer=import_engine.get_importer(_PROJECT_ENVELOPE),
            user=user,
        )
    await import_engine.count_active_jobs_locked(session, user=user)
    job = DataJob(
        direction=DataJobDirection.import_,
        created_by=user.id,
        created_by_kind=ActorKind.member,
        source=SOURCE,
        params={
            "workspace_gid": workspace_gid,
            "portfolios": portfolios,
            "projects": projects,
            "initiative_id": initiative_id if projects else None,
            "include_comments": include_comments,
            "include_attachments": include_attachments,
        },
        secret_encrypted=encrypt_field(credential.token, SALT_IMPORT_CREDENTIAL),
        status=DataJobStatus.queued,
        expires_at=datetime.now(UTC)
        + timedelta(hours=import_limits.IMPORT_STAGED_TTL_HOURS),
    )
    session.add(job)
    await session.commit()
    await session.refresh(job)
    return job


@dataclass
class _Initiative:
    """One initiative of the bundle as the fetch fills it."""

    name: str
    target_initiative_id: int | None = None
    files_allowed: bool = True
    posts_allowed: bool = True
    dashboards_allowed: bool = True
    projects: list[str] = field(default_factory=list)
    members: list[str] = field(default_factory=list)
    field_gids: set[str] = field(default_factory=set)
    status_updates: list[dict[str, Any]] = field(default_factory=list)


class _Reader:
    """One fetch: what it has read so far, and what it adds up to."""

    def __init__(
        self,
        credential: AsanaCredential,
        writer: BundleWriter,
        *,
        include_comments: bool,
        include_attachments: bool,
        storage_left: int | None,
        progress: Callable[[AtlassianFetchSummary], Awaitable[None]] | None,
    ) -> None:
        self.credential = credential
        self.writer = writer
        self.include_comments = include_comments
        self.budget = (
            jira_attachments.bundle_budget(storage_left)
            if include_attachments
            else None
        )
        self.initiatives: list[_Initiative] = []
        self.placement = Placement()
        self.portfolio_projects: dict[str, list[str]] = {}
        self.reads: dict[str, ProjectRead] = {}
        self.report = FetchReport()
        self.images = jira_attachments.ImageReport()
        self.tally = Tally()
        self.rows_left = import_limits.IMPORT_FETCH_MAX_ROWS
        self.goals: dict[str, dict[str, Any]] = {}
        self.supporting: dict[str, list[dict[str, Any]]] = {}
        self.posts = 0
        self.progress = progress
        self.tick: Heartbeat = throttled(self.beat if progress is not None else None)

    async def beat(self) -> None:
        if self.progress is not None:
            await self.progress(self.summary())

    async def listing(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        return await asana.listing(self.credential, path, params, max_items=_MAX_LISTED)

    # --- portfolios and projects ------------------------------------------

    async def place(self, portfolios: list[str], projects: list[str]) -> None:
        """Read each portfolio, the ones inside it after it, and put every
        project in the initiative it lands in. ``self.initiatives[0]`` is the
        one the person chose, when projects were ticked on their own."""
        queue = list(portfolios)
        seen: set[str] = set()
        while queue and len(seen) < MAX_PROBE_ENTRIES:
            gid = queue.pop(0)
            if gid in seen:
                continue
            seen.add(gid)
            record = await asana.get_one(
                self.credential,
                f"/portfolios/{gid}",
                {"opt_fields": "name,members.name"},
            )
            items = await self.listing(
                f"/portfolios/{gid}/items", {"opt_fields": "resource_type"}
            )
            settings = await self.listing(
                f"/portfolios/{gid}/custom_field_settings",
                {"opt_fields": "custom_field.gid"},
            )
            updates = await self.listing(
                "/status_updates",
                {"parent": gid, "opt_fields": asana_mapping.STATUS_UPDATE_FIELDS},
            )
            index = len(self.initiatives)
            self.placement.portfolios[gid] = index
            self.initiatives.append(
                _Initiative(
                    name=str(record.get("name") or "").strip() or "Asana portfolio",
                    members=[
                        name
                        for member in record.get("members") or []
                        if isinstance(member, dict)
                        and isinstance(name := member.get("name"), str)
                        and name.strip()
                    ],
                    field_gids={
                        str(setting["custom_field"]["gid"])
                        for setting in settings
                        if isinstance(setting.get("custom_field"), dict)
                        and asana.is_gid(setting["custom_field"].get("gid"))
                    },
                    status_updates=updates,
                )
            )
            held: list[str] = []
            for item in items:
                item_gid = item.get("gid")
                if not asana.is_gid(item_gid):
                    continue
                if item.get("resource_type") == "portfolio":
                    queue.append(item_gid)
                elif item.get("resource_type") == "project":
                    held.append(item_gid)
                    if item_gid in self.placement.initiative_of:
                        self.tally.left["projects_in_other_portfolios"] += 1
                    else:
                        self._put(item_gid, index)
            self.portfolio_projects[gid] = held
            await self.tick()
        for gid in projects:
            if gid not in self.placement.initiative_of:
                self._put(gid, 0)

    def _put(self, project_gid: str, index: int) -> None:
        self.placement.initiative_of[project_gid] = index
        self.initiatives[index].projects.append(project_gid)

    async def read_projects(self) -> None:
        for initiative in self.initiatives:
            for gid in initiative.projects:
                if self.rows_left <= 0:
                    self.report.projects_over_limit.append(gid)
                    continue
                try:
                    read = await self.read_project(gid, initiative)
                except ImportEngineError as exc:
                    # One project the token cannot read is named, not the
                    # whole import's failure: the workspace already answered.
                    if exc.code not in _ONE_UNREADABLE:
                        raise
                    self.report.unreadable_projects.append(gid)
                    continue
                self.reads[gid] = read
                self.report.projects += 1
                self.report.tasks += len(read.tasks)
                await self.beat()

    async def read_project(self, gid: str, initiative: _Initiative) -> ProjectRead:
        """One project, its tasks and what hangs off them."""
        home_of = self.placement.home_of
        project = await asana.get_one(
            self.credential,
            f"/projects/{gid}",
            {"opt_fields": asana_mapping.PROJECT_FIELDS},
        )
        settings = await self.listing(
            f"/projects/{gid}/custom_field_settings", {"opt_fields": "custom_field.gid"}
        )
        sections = await self.listing(
            f"/projects/{gid}/sections", {"opt_fields": "name"}
        )
        walk = Walk()
        top: list[dict[str, Any]] = []
        async for page in asana.pages(
            self.credential,
            f"/projects/{gid}/tasks",
            {"opt_fields": asana_mapping.TASK_FIELDS},
            max_items=self.rows_left,
            walk=walk,
        ):
            for task in page:
                task_gid = task.get("gid")
                # A task in several projects lives in the first one read.
                if asana.is_gid(task_gid) and task_gid not in home_of:
                    home_of[task_gid] = gid
                    top.append(task)
            await self.tick()
        self.rows_left -= len(top)
        children: dict[str, list[dict[str, Any]]] = {}
        parents: dict[str, str] = {}
        queue = [task for task in top if _has_subtasks(task)]
        while queue and self.rows_left > 0:
            parent = queue.pop(0)
            for sub in await asana.listing(
                self.credential,
                f"/tasks/{parent['gid']}/subtasks",
                {"opt_fields": asana_mapping.TASK_FIELDS},
                max_items=self.rows_left,
            ):
                sub_gid = sub.get("gid")
                if not asana.is_gid(sub_gid) or sub_gid in home_of:
                    continue
                home_of[sub_gid] = gid
                parents[sub_gid] = parent["gid"]
                children.setdefault(parent["gid"], []).append(sub)
                self.rows_left -= 1
                if _has_subtasks(sub):
                    queue.append(sub)
            await self.tick()
        if not walk.complete or queue:
            self.report.projects_over_limit.append(gid)

        tasks: list[dict[str, Any]] = []

        def put(task: dict[str, Any]) -> None:
            tasks.append(task)
            for sub in children.get(task["gid"], []):
                put(sub)

        for task in top:
            put(task)

        read = ProjectRead(
            gid=gid,
            project=project,
            field_gids={
                str(setting["custom_field"]["gid"])
                for setting in settings
                if isinstance(setting.get("custom_field"), dict)
                and asana.is_gid(setting["custom_field"].get("gid"))
            },
            sections=sections,
            tasks=tasks,
            parents=parents,
            status_updates=await self.listing(
                "/status_updates",
                {"parent": gid, "opt_fields": asana_mapping.STATUS_UPDATE_FIELDS},
            ),
        )
        for task in tasks:
            task_gid = task["gid"]
            if task.get("dependencies"):
                read.dependencies[task_gid] = await self.listing(
                    f"/tasks/{task_gid}/dependencies",
                    {"opt_fields": "dependency_type"},
                )
            if self.include_comments:
                read.comments[task_gid] = await self.listing(
                    f"/tasks/{task_gid}/stories",
                    {"opt_fields": asana_mapping.STORY_FIELDS},
                )
            if self.budget is not None:
                read.attachments[task_gid] = await self.listing(
                    "/attachments",
                    {"parent": task_gid, "opt_fields": asana_mapping.ATTACHMENT_FIELDS},
                )
            await self.tick()
        if self.budget is not None:
            await self.download(read, files_allowed=initiative.files_allowed)
        return read

    async def download(self, read: ProjectRead, *, files_allowed: bool) -> None:
        """Bring the attachments Asana stores, as a Jira issue's come."""
        if self.budget is None:
            return
        stored = [
            (
                task_gid,
                [
                    jira_attachments.Attachment(
                        id=attachment["gid"],
                        filename=str(attachment.get("name") or "").strip(),
                        mime_type=(
                            mimetypes.guess_type(str(attachment.get("name") or ""))[0]
                            or ""
                        ).lower(),
                        size=size
                        if isinstance(size := attachment.get("size"), int)
                        and not isinstance(size, bool)
                        else 0,
                    )
                    for attachment in attachments
                    if attachment.get("host") == "asana"
                    and asana.is_gid(attachment.get("gid"))
                    and str(attachment.get("name") or "").strip()
                ],
            )
            for task_gid, attachments in read.attachments.items()
        ]
        found = await jira_attachments.download_images(
            stored,
            download=partial(asana.download, self.credential),
            store=self.writer.put_asset,
            budget_bytes=self.budget.bytes_left,
            max_files=self.budget.files_left,
            files_allowed=files_allowed,
            tick=self.tick,
        )
        self.budget.bytes_left -= found.image_bytes + found.file_bytes
        self.budget.files_left -= found.images + found.files
        self.images.absorb(found)
        read.images = found.by_issue
        read.files = found.files_by_issue

    # --- goals --------------------------------------------------------------

    async def read_goals(self) -> None:
        """The goals the imported portfolios and projects support, and the
        subgoals beneath them. A workspace without goals has none to read."""
        found: list[str] = []
        contexts = [
            *(("portfolio", gid) for gid in self.placement.portfolios),
            *(("project", gid) for gid in self.reads),
        ]
        for kind, gid in contexts:
            try:
                listed = await self.listing("/goals", {kind: gid, "opt_fields": "name"})
            except ImportEngineError as exc:
                # One portfolio's or project's goals Asana won't list are left
                # out; the others' still come.
                if exc.code != ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE:
                    raise
                continue
            found.extend(
                goal["gid"] for goal in listed if asana.is_gid(goal.get("gid"))
            )
            await self.tick()
        queue = list(dict.fromkeys(found))
        seen: set[str] = set()
        while queue and len(seen) < _MAX_LISTED:
            gid = queue.pop(0)
            if gid in seen:
                continue
            seen.add(gid)
            try:
                goal = await asana.get_one(
                    self.credential,
                    f"/goals/{gid}",
                    {"opt_fields": asana_mapping.GOAL_FIELDS},
                )
                supporting = await self.listing(
                    "/goal_relationships",
                    {
                        "supported_goal": gid,
                        "opt_fields": asana_mapping.GOAL_RELATIONSHIP_FIELDS,
                    },
                )
            except ImportEngineError as exc:
                # A subgoal the token cannot read is left out.
                if exc.code not in _ONE_UNREADABLE:
                    raise
                continue
            self.goals[gid] = goal
            self.supporting[gid] = supporting
            queue.extend(
                target
                for relationship in supporting
                if isinstance(resource := relationship.get("supporting_resource"), dict)
                and resource.get("resource_type") == "goal"
                and asana.is_gid(target := resource.get("gid"))
            )
            await self.tick()

    # --- the bundle ---------------------------------------------------------

    def bundle(
        self, *, names: Names, guild_id: int, app_version: str, today: str
    ) -> tuple[list[BundleInitiative], list[dict[str, Any]]]:
        """Every initiative's envelopes, and everybody they name. Blocking;
        run it in a thread."""
        placement, tally = self.placement, self.tally
        # Numbered as the bundle writes them: by initiative, then in order.
        for initiative in self.initiatives:
            for gid in initiative.projects:
                if gid in self.reads:
                    placement.projects[gid] = len(placement.projects) + 1
        for gid in placement.projects:
            for task in self.reads[gid].tasks:
                placement.tasks[task["gid"]] = len(placement.tasks) + 1
                if task.get("resource_subtype") == "milestone":
                    placement.milestones.add(task["gid"])

        dashboards = asana_mapping.map_goals(
            self.goals,
            self.supporting,
            placement,
            self.portfolio_projects,
            tally,
            today=today,
        )
        files: dict[int | None, list[jira_attachments.StoredImage]] = {}
        for task_gid, stored in self.images.files_by_issue.items():
            files.setdefault(placement.task_initiative(task_gid), []).extend(stored)
        built: list[BundleInitiative] = []
        envelopes: list[tuple[str, dict[str, Any]]] = []
        named: Counter[str] = Counter()
        for index, initiative in enumerate(self.initiatives):
            read_here = {
                gid: self.reads[gid].project
                for gid in initiative.projects
                if gid in self.reads
            }
            definitions: list[dict[str, Any]] = []
            values: dict[str, list[dict[str, Any]]] = {}
            if initiative.field_gids:
                definitions, values, fields = asana_mapping.map_portfolio_fields(
                    initiative.field_gids, read_here
                )
                tally.count_properties(fields.counts())
                tally.dropped_fields |= fields.dropped
            projects: list[tuple[str, dict[str, Any]]] = []
            posts: list[BundlePost] = [
                post
                for update in initiative.status_updates
                if (post := asana_mapping.status_post(update, [], tally))
            ]
            for gid in read_here:
                mapped, project_posts = asana_mapping.map_project(
                    self.reads[gid],
                    placement,
                    tally,
                    names=names,
                    guild_id=guild_id,
                    app_version=app_version,
                    portfolio_values=values.get(gid),
                )
                projects.append((gid, mapped.envelope))
                posts.extend(project_posts)
            if not initiative.posts_allowed:
                tally.left["posts_not_allowed"] += len(posts)
                posts = []
            goals_here = [dashboards[index]] if index in dashboards else []
            if goals_here and not initiative.dashboards_allowed:
                tally.left["goals_not_allowed"] += len(
                    goals_here[0]["definition"]["widgets"]
                )
                goals_here = []
            for post in posts:
                for handle in (post.author_handle, *post.envelope["mention_handles"]):
                    if handle:
                        named[handle] += 1
            for member in initiative.members:
                named[member] += 1
            envelopes.extend(projects)
            self.posts += len(posts)
            built.append(
                BundleInitiative(
                    name=initiative.name,
                    target_initiative_id=initiative.target_initiative_id,
                    projects=projects,
                    task_files=files.get(index, []),
                    dashboards=goals_here,
                    posts=posts,
                    members=initiative.members,
                    property_definitions=definitions,
                )
            )
        return built, merge_people(_people(envelopes), named)

    def summary(self) -> AtlassianFetchSummary:
        report, tally = self.report, self.tally
        report.dropped_nodes = tally.dropped_nodes
        report.skipped_issues = tally.skipped
        report.links = tally.links
        report.links_outside_selection = tally.links_outside
        report.properties = dict(tally.properties)
        report.dropped_fields = sorted(tally.dropped_fields, key=str.lower)
        report.comments = tally.comments
        report.images = self.images.images
        report.image_bytes = self.images.image_bytes
        report.images_oversize = self.images.oversize
        report.images_unreadable = self.images.unreadable
        report.files = self.images.files
        report.file_bytes = self.images.file_bytes
        report.other_attachments = self.images.other_files + tally.other_attachments
        summary = summary_of(report)
        summary.portfolios = len(self.placement.portfolios)
        summary.posts = self.posts
        summary.goals = (
            len(self.goals)
            - tally.left["goals_without_work"]
            - tally.left["goals_not_allowed"]
        )
        summary.left_behind = [
            AtlassianDroppedItem(name=name, count=count)
            for name, count in tally.left.most_common()
            if count
        ]
        return summary


def _has_subtasks(task: dict[str, Any]) -> bool:
    count = task.get("num_subtasks")
    return isinstance(count, int) and not isinstance(count, bool) and count > 0


async def read(
    job: DataJob,
    *,
    guild_id: int,
    open_user_session: Callable[[], AbstractAsyncContextManager[AsyncSession]],
    progress: Callable[[AtlassianFetchSummary], Awaitable[None]] | None = None,
) -> StagedFetch:
    """Read the job's portfolios and projects from Asana and stage the bundle.

    As :func:`atlassian_job._read` does: the person is asked again whether
    they may still put projects where they go — and, for a portfolio, whether
    they still hold the community's seat — before a single call to Asana, and
    nothing is written but the zip, staged once the whole read succeeded.
    """
    from app.api.deps import establish_guild_access
    from app.services.platform import accounts as accounts_service

    params = job.params or {}
    raw_portfolios = params.get("portfolios")
    raw_projects = params.get("projects")
    workspace = params.get("workspace_gid")
    if (
        not isinstance(raw_portfolios, list)
        or not isinstance(raw_projects, list)
        or not asana.is_gid(workspace)
        or not job.secret_encrypted
    ):
        raise ImportEngineError(ImportEngineMessages.IMPORT_INVALID_PARAMS)
    portfolios = [gid for gid in raw_portfolios if asana.is_gid(gid)]
    projects = [gid for gid in raw_projects if asana.is_gid(gid)]
    if not portfolios and not projects:
        raise ImportEngineError(ImportEngineMessages.IMPORT_INVALID_PARAMS)
    include_attachments = params.get("include_attachments") is not False

    user = await accounts_service.load_one(job.created_by)
    if user is None or user.status != UserStatus.active:
        raise ImportEngineError(ImportEngineMessages.IMPORT_CREATOR_INACTIVE)
    try:
        token = decrypt_field(job.secret_encrypted, SALT_IMPORT_CREDENTIAL)
    except InvalidToken as exc:
        raise ImportEngineError(
            ImportEngineMessages.IMPORT_CREDENTIAL_UNAVAILABLE
        ) from exc

    chosen: _Initiative | None = None
    async with open_user_session() as user_session:
        context = await establish_guild_access(
            user_session, user, guild_id, on_behalf=True
        )
        if context.content_read_only or context.is_pam or context.grant is not None:
            raise ImportEngineError(ImportEngineMessages.IMPORT_WRITE_REQUIRED)
        if portfolios and not context.guild_seat:
            raise ImportEngineError(
                ImportEngineMessages.IMPORT_SUPERADMIN_REQUIRED, status_code=403
            )
        if projects:
            initiative = await import_engine.load_target_initiative(
                user_session,
                guild_id=guild_id,
                initiative_id=params.get("initiative_id"),
                importer=import_engine.get_importer(_PROJECT_ENVELOPE),
                user=user,
            )
            chosen = _Initiative(
                name=initiative.name, target_initiative_id=initiative.id
            )

            async def takes(envelope_type: str) -> bool:
                # Asked now, with the gate the apply uses, so what the
                # initiative can't take is left behind rather than the apply
                # refusing the whole bundle over it.
                try:
                    await import_engine.load_target_initiative(
                        user_session,
                        guild_id=guild_id,
                        initiative_id=initiative.id,
                        importer=import_engine.get_importer(envelope_type),
                        user=user,
                    )
                except ImportEngineError:
                    return False
                return True

            # Files go where the initiative takes them; pictures come either
            # way.
            chosen.files_allowed = not include_attachments or await takes(
                _FILE_ENVELOPE
            )
            chosen.posts_allowed = await takes(_POST_ENVELOPE)
            chosen.dashboards_allowed = await takes(_DASHBOARD_ENVELOPE)
        roster = await load_guild_member_handles(user_session, guild_id=guild_id)
        storage_left = (
            await attachments_service.storage_left(guild_id)
            if include_attachments
            else None
        )

    credential = AsanaCredential(token=token)
    names = Names(
        todo=task_statuses.default_name("todo", user.locale),
        in_progress=task_statuses.default_name("inProgress", user.locale),
        done=task_statuses.default_name("done", user.locale),
        milestone=task_types.default_name("milestone", user.locale),
    )
    workspace_name = str(
        (
            await asana.get_one(
                credential, f"/workspaces/{workspace}", {"opt_fields": "name"}
            )
        ).get("name")
        or "Asana"
    )
    with BundleWriter() as writer:
        reader = _Reader(
            credential,
            writer,
            include_comments=params.get("include_comments") is not False,
            include_attachments=include_attachments,
            storage_left=storage_left,
            progress=progress,
        )
        if chosen is not None:
            reader.initiatives.append(chosen)
        await reader.place(portfolios, projects)
        await reader.read_projects()
        await reader.read_goals()
        initiatives, people = await asyncio.to_thread(
            reader.bundle,
            names=names,
            guild_id=guild_id,
            app_version=get_version(),
            today=datetime.now(UTC).date().isoformat(),
        )
        path = await asyncio.to_thread(
            writer.finish,
            initiatives=initiatives,
            images=[
                image for images in reader.images.by_issue.values() for image in images
            ],
            people=people,
            guild_id=guild_id,
            guild_name=workspace_name,
            app_version=get_version(),
            site_url="https://app.asana.com",
        )
        return await _stage(
            path, guild_id=guild_id, roster=roster, summary=reader.summary()
        )
