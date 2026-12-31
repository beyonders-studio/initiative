"""Export endpoints + worker: inline/job delivery, own-row isolation, and the
job-gated download path.

The download gate matters most here: an export artifact is a per-user
snapshot that may contain initiative-isolated content, so another guild
member must get 404 on the job and its download even though they share the
guild schema.
"""

import hashlib
import io
import json
import re
import struct
import zipfile
import zlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import docx
import pytest
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from httpx2 import AsyncClient, Response
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy import delete as sa_delete
from sqlmodel import select

from app.api import deps as api_deps
from app.core.audit_events import AuditEventType
from app.core.auth_context import AI_HEADER
from app.core.config import settings
from app.core.file_types import FileType
from app.core.login_methods import LoginMethod
from app.core.messages import ExportMessages
from app.core.relationships import RelationshipType
from app.core.rules import PLATFORM_RULES
from app.core.search import SearchEntityType
from app.core.tools import Tool
from app.core.user_display import handle_of
from app.models.platform.guild import CommunityRole, CommunityStatus, Guild
from app.models.platform.guild_image import GuildImage, GuildImageVariant
from app.models.platform.notification import Notification, NotificationType
from app.models.tenant.data_job import DataJob, DataJobStatus
from app.models.tenant.initiative import Initiative, InitiativeMember
from app.models.tenant.property import PropertyType
from app.models.tenant.resource_grant import ResourceAccessLevel, ResourceGrant
from app.models.tenant.task import TaskPriority, TaskStatusCategory
from app.services import data_jobs
from app.services import storage as storage_module
from app.services.export import limits as export_limits
from app.services.export import typst_pool
from app.services.export import worker as export_worker
from app.services.guild_sweeps import Scope, each_guild
from app.services.platform import rules
from app.services.query import executor as query_executor
from app.services.storage import get_guild_storage
from app.services.tenant import ical_service
from app.services.worker_pool import PoolError
from app.testing import (
    create_resource_grant,
    drain_notices,
    emitted,
    route_session_to_guild,
    switch_tools,
)
from app.testing.factories import (
    assign_tag,
    checklist_items,
    create_calendar,
    create_calendar_event,
    create_comment,
    create_contact,
    create_dashboard,
    create_export_job,
    create_file,
    create_guild_auth_policy,
    create_initiative,
    create_post,
    create_project,
    create_relationship,
    create_tag,
    create_task,
    create_tool_entity,
    create_upload,
    create_user,
    create_wiki,
    create_wiki_page,
    enable_all_tools,
)

# ---------------------------------------------------------------------------
# Asking for an export
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _tmp_uploads(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "UPLOADS_DIR", str(tmp_path))


async def _export(
    client: AsyncClient,
    a,
    source: str,
    *,
    headers: dict[str, str] | None = None,
    **params: Any,
) -> Response:
    """``GET /exports/<source>`` in the actor's guild, selector as keywords.
    ``headers`` runs the same request as somebody else."""
    return await client.get(
        a.g(f"/exports/{source}"), headers=headers or a.headers, params=params
    )


async def _job(client: AsyncClient, a, job_id: int) -> dict:
    """The job row as its own creator reads it back."""
    resp = await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)
    assert resp.status_code == 200
    return resp.json()


async def _run_worker() -> None:
    """Render the queued jobs the way the worker does. It re-queries as the
    creator on a read session from the community's cohort, which the standard
    harness points at the test database."""
    await export_worker.jobs.process()


async def _download(client: AsyncClient, a, job_id: int) -> Response:
    """The finished artifact — surfacing the job's own error if it never
    rendered."""
    dl = await client.get(a.g(f"/exports/jobs/{job_id}/download"), headers=a.headers)
    assert dl.status_code == 200, (await _job(client, a, job_id)).get("error")
    return dl


async def _rendered_zip(client, a, monkeypatch, role_session, resp) -> zipfile.ZipFile:
    """202 -> worker render -> download; returns the opened zip."""
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["id"]
    await _run_worker()
    body = await _job(client, a, job_id)
    assert body["status"] == DataJobStatus.done.value, body.get("error")
    dl = await _download(client, a, job_id)
    assert dl.headers["content-type"] == "application/zip"
    return _zip(dl)


# ---------------------------------------------------------------------------
# Reading an export back: one shape check per format, one text view per format
# ---------------------------------------------------------------------------

# What a format looks like on the wire: the bytes a valid file starts with
# (empty where the format is text) and the substring its content type carries.
_FORMAT_SHAPE = {
    "pdf": (b"%PDF", "application/pdf"),
    "csv": (b"", "text/csv"),
    "xlsx": (b"PK", "spreadsheetml.sheet"),
    "docx": (b"PK", "wordprocessingml.document"),
    "md": (b"", "text/markdown"),
    "json": (b"", "application/json"),
    "ics": (b"BEGIN:VCALENDAR", "text/calendar"),
    "zip": (b"PK", "application/zip"),
}


def _pdf_has(text: str, *needles: str) -> bool:
    """Substring check tolerant of pypdf's naive extraction inserting spaces at
    kerned pairs (Outfit kerns e.g. ``To`` so ``Torches`` extracts as
    ``T orches``). The rendered PDF is correct; only the extraction splits, so
    compare space-insensitively."""
    packed = text.replace(" ", "")
    return all(needle.replace(" ", "") in packed for needle in needles)


def _has(text: str, needle: str, *, packed: bool) -> bool:
    """One needle: space-insensitive against text pulled out of a PDF or docx
    (see :func:`_pdf_has`), literal everywhere else."""
    return _pdf_has(text, needle) if packed else needle in text


def _sheet(resp: Response):
    """The first worksheet of a workbook response."""
    return load_workbook(io.BytesIO(resp.content)).active


def _pdf_pages(resp: Response) -> list[str]:
    """The extracted text of a PDF response, one entry per page."""
    return [page.extract_text() for page in PdfReader(io.BytesIO(resp.content)).pages]


def _as_text(resp: Response, fmt: str) -> str:
    """An export's content as searchable text: extracted pages for a PDF,
    paragraphs for a docx, comma-joined cells for a workbook, the decoded body
    for the text formats. A zip is a container, so it reads as empty — pass
    ``read`` to pull the text out of the entry that carries it."""
    if fmt == "pdf":
        return "\n".join(_pdf_pages(resp))
    if fmt == "docx":
        paragraphs = docx.Document(io.BytesIO(resp.content)).paragraphs
        return "\n".join(p.text for p in paragraphs)
    if fmt == "xlsx":
        return "\n".join(
            ",".join("" if cell.value is None else str(cell.value) for cell in row)
            for row in _sheet(resp).iter_rows()
        )
    return "" if fmt == "zip" else resp.content.decode("utf-8")


def _assert_export(
    resp: Response,
    fmt: str,
    *,
    shape: str | None = None,
    read: Callable[[Response], str] | None = None,
    disposition: tuple[str, ...] = (),
    disposition_absent: tuple[str, ...] = (),
    present: tuple[str, ...] = (),
    absent: tuple[str, ...] = (),
    extra: Callable[[Response, Any], None] | None = None,
    subject: Any = None,
) -> str:
    """One export response, checked the way every export is: it downloads as an
    attachment of its format's content type and magic bytes, its filename says
    what it is, and its text carries what that source renders.

    ``shape`` names the delivered format when it differs from the requested one
    (markdown with assets arrives as a zip), ``read`` pulls the text out of
    that container, and ``extra`` asserts what flat text cannot show — cell
    types, an embedded image, an exact envelope. Returns the text.
    """
    assert resp.status_code == 200, resp.text
    shape = shape or fmt
    magic, content_type = _FORMAT_SHAPE[shape]
    assert resp.content.startswith(magic), shape
    assert content_type in resp.headers["content-type"], resp.headers["content-type"]

    header = resp.headers["content-disposition"]
    assert "attachment" in header
    for needle in disposition:
        assert needle in header, (shape, needle)
    for needle in disposition_absent:
        assert needle not in header, (shape, needle)

    text = read(resp) if read is not None else _as_text(resp, shape)
    packed = shape in ("pdf", "docx")
    for needle in present:
        assert _has(text, needle, packed=packed), (shape, needle)
    for needle in absent:
        assert not _has(text, needle, packed=packed), (shape, needle)
    if extra is not None:
        extra(resp, subject)
    return text


def _zip(resp: Response) -> zipfile.ZipFile:
    """The archive a bundled download delivers."""
    return zipfile.ZipFile(io.BytesIO(resp.content))


def _zip_names(resp: Response) -> list[str]:
    """The entry names of a zip download, sorted."""
    return sorted(_zip(resp).namelist())


def _zip_json(resp: Response) -> list[dict]:
    """Every entry of a zip download parsed as JSON, in entry-name order."""
    archive = _zip(resp)
    return [json.loads(archive.read(name)) for name in sorted(archive.namelist())]


def _png() -> bytes:
    """A 1x1 PNG: a real image for the renderers to stage and embed."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
        + chunk(b"IEND", b"")
    )


# ---------------------------------------------------------------------------
# Workspaces
# ---------------------------------------------------------------------------


async def _actor_with_tasks(acting_user, session, count=2):
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    for i in range(count):
        await create_task(session, a.project, title=f"Task {i}")
    return a


async def _uploaded_file(
    session,
    a,
    *,
    name: str,
    key: str,
    filename: str,
    payload: bytes | None = None,
    size: int | None = None,
    content_type: str | None = None,
):
    """An uploaded file over a stored blob. ``size`` without ``payload`` gives a
    row that claims bytes nothing has written."""
    content_type = content_type or "application/pdf"
    if payload is not None:
        get_guild_storage(a.guild.id).write(key, payload, content_type=content_type)
    return await create_file(
        session,
        a.initiative,
        a.user,
        name=name,
        file_url=f"/uploads/{a.guild.id}/{key}",
        original_filename=filename,
        file_content_type=content_type,
        file_size=len(payload) if payload is not None else size,
    )


async def _image_file(session, a, *, name: str, key: str):
    """A native file whose body embeds one stored image."""
    return await create_file(
        session,
        a.initiative,
        a.user,
        name=name,
        content={
            "root": {
                "type": "root",
                "children": [
                    {
                        "type": "image",
                        "src": f"/uploads/{a.guild.id}/{key}",
                        "altText": "pic",
                    }
                ],
            }
        },
    )


# ---------------------------------------------------------------------------
# Task exports
# ---------------------------------------------------------------------------

_TASK_COLUMNS = "Task,Assignees,Due,Priority,Status"

_TASK_REPORTS: dict[str, dict[str, Any]] = {
    "pdf": {},
    "csv": {"present": (_TASK_COLUMNS, "Task 0", "Task 1")},
    "xlsx": {"disposition": ('filename="tasks.xlsx"',)},
    "md": {
        "present": ("| Task | Assignees | Due | Priority | Status |",),
        "disposition": ('filename="tasks.md"',),
    },
}


async def _set_locale(session, user, locale):
    """Persist a locale on the creator so the request (and the worker replay)
    re-load it — the export content localizes to the creator, not the
    request's Accept-Language."""
    db_user = await session.get(type(user), user.id)
    db_user.locale = locale
    session.add(db_user)
    await session.commit()


def _chosen(*tasks) -> str:
    """The list filter Export Selected sends: these tasks, by id."""
    return json.dumps([{"field": "id", "op": "in_", "value": [t.id for t in tasks]}])


async def test_a_task_export_renders_each_format_layout_and_language(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """The task list downloads as an attachment in each offered format, named
    for the source it came from, as a table or a checklist; the detailed
    layout is a PDF's alone, each page named by its group. Malformed
    conditions fail exactly like the list endpoint (same parse pipeline). A
    Markdown file names its exporter as the community does, every PDF carries
    the community's name (and icon) in a running header, and the report's
    own words and page count follow the creator's locale."""
    a = await _actor_with_tasks(acting_user, session, count=0)
    first = await create_task(session, a.project, title="Task 0")
    await create_task(session, a.project, title="Task 1")

    for fmt, row in _TASK_REPORTS.items():
        _assert_export(await _export(client, a, "tasks", format=fmt), fmt, **row)
    _assert_export(
        await _export(client, a, "tasks", format="md", layout="checklist"),
        "md",
        present=("- [ ] Task 0", "- [ ] Task 1"),
        absent=("| Task |",),  # a checklist, not a table
    )
    # layout=detailed only applies to PDF; csv falls through to the table.
    _assert_export(
        await _export(client, a, "tasks", format="csv", layout="detailed"),
        "csv",
        present=(_TASK_COLUMNS,),
    )
    resp = await _export(
        client, a, "tasks", format="pdf", layout="detailed", group_by="priority"
    )
    assert resp.status_code == 200, resp.text
    assert "Priority: Medium" in _pdf_pages(resp)[0]
    # A project's report shows the columns its view shows.
    resp = await _export(
        client,
        a,
        "project",
        ids=[a.project.id],
        format="csv",
        filters=json.dumps({"tasks": {"columns": ["priority"]}}),
    )
    _assert_export(resp, "csv", present=("Task,Priority,Status", "Task 0,Medium,To Do"))

    # docx is outside the task export's format Literal, so the HTTP layer turns
    # it away before any render.
    assert (await _export(client, a, "tasks", format="docx")).status_code == 422
    for params, detail in (
        ({"conditions": "not json"}, "QUERY_INVALID_CONDITIONS"),
        ({"format": "md", "group_by": "title"}, "EXPORT_INVALID_PARAMS"),
    ):
        resp = await _export(client, a, "tasks", **params)
        assert (resp.status_code, resp.json()["code"]) == (400, detail), params

    a.membership.display_name = "Ada Lovelace"
    session.add(a.membership)
    guild = await session.get(Guild, a.guild.id)
    guild.name = "Ravenloft Chronicle"
    session.add(guild)
    icon = _png()
    session.add(
        GuildImage(
            guild_id=a.guild.id,
            variant=GuildImageVariant.icon.value,
            sha256=hashlib.sha256(icon).hexdigest(),
            content_type="image/png",
            byte_size=len(icon),
            data=icon,
        )
    )
    await session.commit()
    _assert_export(
        await _export(client, a, "tasks", format="md"),
        "md",
        present=("; by: Ada Lovelace -->",),
    )
    # The brand header, with the icon staged alongside it.
    _assert_export(
        await _export(client, a, "tasks", format="pdf"),
        "pdf",
        present=("Ravenloft Chronicle",),
    )

    # "1 von 2" for a German creator, not "1 of 2".
    await _set_locale(session, a.user, "de")
    resp = await _export(client, a, "tasks", format="pdf", layout="detailed")
    _assert_export(resp, "pdf", present=("1 von 2", "2 von 2"), absent=("1 of 2",))
    assert len(_pdf_pages(resp)) == 2
    # Spanish column headers, title and summary line, not "Task,Assignees,...".
    await _set_locale(session, a.user, "es")
    _assert_export(
        await _export(client, a, "tasks", format="csv"),
        "csv",
        present=("Tarea,Asignados,Vence,Prioridad,Estado",),
    )
    _assert_export(
        await _export(client, a, "tasks", format="md", conditions=_chosen(first)),
        "md",
        present=(
            "# Tareas",  # localized title
            "\n1 tarea\n",  # localized, singular plural form
        ),
    )

    monkeypatch.setattr(export_limits, "EXPORT_MAX_ROWS", 1)
    resp = await _export(client, a, "tasks")
    assert (resp.status_code, resp.json()["code"]) == (400, "EXPORT_TOO_LARGE")


def _grouped_rows(resp: Response) -> list[tuple[str, ...]]:
    """A grouped markdown task table's (group, task) cells, in order."""
    assert resp.status_code == 200, resp.text
    return [
        tuple(cell.strip() for cell in line.strip("|").split("|")[:2])
        for line in resp.text.splitlines()
        if line.startswith("| ") and not line.startswith("| ---")
    ]


async def test_a_task_export_carries_what_its_view_shows(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """Export Selected names its tasks by id, as the list's own filter does,
    and each step here selects its own tasks that way. Grouped, a task sits
    under every group it falls in, each group in the list's order: tags by
    name and the untagged last, an enum by its own order (priority most
    urgent first), people through the relation that reaches them, the date
    window by its buckets, a date by a bucket of the calendar, a property by
    its options. The groups the view leaves out stay out of its export, and
    the row ceiling counts the grouped rows. The table shows the layout
    fields the view shows, in its order; a detailed page draws the task
    page's parts in its order, one page per task carrying its description,
    checklist and threaded comments."""
    a = await _actor_with_tasks(acting_user, session, count=0)
    b = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=a.initiative
    )
    # Named so the later member sorts first.
    a.membership.display_name = "Ada"
    b.membership.display_name = "Aaron"
    session.add_all([a.membership, b.membership])

    picked = await create_task(session, a.project, title="Picked")
    await create_task(session, a.project, title="Left out")
    _assert_export(
        await _export(client, a, "tasks", format="md", conditions=_chosen(picked)),
        "md",
        present=("Picked",),
        absent=("Left out",),
    )

    both = await create_task(session, a.project, title="Both")
    one = await create_task(session, a.project, title="One")
    neither = await create_task(session, a.project, title="Neither")
    beta = await create_tag(session, a.guild, name="Beta")
    alpha = await create_tag(session, a.guild, name="alpha")
    for task, tag in ((both, beta), (both, alpha), (one, alpha)):
        await assign_tag(session, task, tag)
    await session.commit()
    tagged = _chosen(both, one, neither)
    resp = await _export(
        client, a, "tasks", format="md", group_by="tag_ids", conditions=tagged
    )
    assert _grouped_rows(resp) == [
        ("Tags", "Task"),
        ("alpha", "Both"),
        ("alpha", "One"),
        ("Beta", "Both"),
        ("Untagged", "Neither"),
    ]
    resp = await _export(
        client,
        a,
        "tasks",
        format="md",
        group_by="tag_ids",
        conditions=tagged,
        hidden_groups=[str(alpha.id), ""],
    )
    assert _grouped_rows(resp)[1:] == [("Beta", "Both")]

    region = await create_tag(
        session,
        a.guild,
        initiative=a.initiative,
        name="Region",
        type=PropertyType.select,
        options=[
            {"value": "north", "label": "North"},
            {"value": "south", "label": "South"},
        ],
    )
    now = datetime.now(UTC)
    late = await create_task(
        session,
        a.project,
        title="Late",
        priority=TaskPriority.low,
        due_date=now - timedelta(days=2),
        assignees=[a.user],
    )
    soon = await create_task(
        session,
        a.project,
        title="Soon",
        priority=TaskPriority.urgent,
        due_date=now + timedelta(days=3),
        assignees=[a.user, b.user],
    )
    await assign_tag(session, late, region, value_text="south")
    await assign_tag(session, soon, region, value_text="north", commit=True)
    dated = _chosen(late, soon)
    expected = {
        "priority": [("Urgent", "Soon"), ("Low", "Late")],
        "assignee_ids": [("Aaron", "Soon"), ("Ada", "Late"), ("Ada", "Soon")],
        "date_group": [("Overdue", "Late"), ("This week", "Soon")],
        f"tag:{region.id}": [("North", "Soon"), ("South", "Late")],
    }
    for field, rows in expected.items():
        resp = await _export(
            client, a, "tasks", format="md", group_by=field, conditions=dated
        )
        assert _grouped_rows(resp)[1:] == rows, field
    resp = await _export(
        client,
        a,
        "tasks",
        format="md",
        group_by="due_date",
        bucket="year",
        conditions=dated,
    )
    assert [group for group, _ in _grouped_rows(resp)[1:]] == [
        str((now - timedelta(days=2)).year),
        str((now + timedelta(days=3)).year),
    ]

    # Recurrence, which only the app writes in words, and a property the
    # community no longer has are left out; the status comes last, as the
    # table draws it.
    weight = await create_tag(
        session,
        a.guild,
        initiative=a.initiative,
        name="Weight",
        type=PropertyType.select,
        options=[{"value": "big", "label": "Big"}],
    )
    mapped = await create_task(
        session, a.project, title="Map", priority=TaskPriority.high
    )
    await assign_tag(session, mapped, weight, commit=True, value_text="big")
    resp = await _export(
        client,
        a,
        "tasks",
        format="md",
        conditions=_chosen(mapped),
        # The longest id a layout can name: an install's field it no longer
        # declares, which is left out rather than refused.
        columns=[
            "priority",
            f"tag:{weight.id}",
            "recurrence",
            "property:999",
            f"plugin:9999999999:{'k' * 64}",
        ],
    )
    _assert_export(
        resp,
        "md",
        present=(
            "| Task | Priority | Weight | Status |",
            "| Map | High | Big | To Do |",
        ),
    )

    effort = await create_tag(
        session, a.guild, initiative=a.initiative, name="Effort", type=PropertyType.text
    )
    paired = await create_task(
        session,
        a.project,
        title="Pairing",
        description=f"Pair with @[]({a.user.id})",
    )
    await assign_tag(session, paired, effort, commit=True, value_text="Large")
    resp = await _export(
        client,
        a,
        "tasks",
        format="pdf",
        layout="detailed",
        conditions=_chosen(paired),
        detail=[f"tag:{effort.id}", "description", "status"],
    )
    assert resp.status_code == 200, resp.text
    page = " ".join(_pdf_pages(resp)[0].split())
    # Each field is its label, then its value; the description is a section
    # of its own between them, in the order asked for.
    assert page.index("Effort Large") < page.index("Description")
    assert page.index("Description") < page.index("Status")
    assert "Pair with @Ada" in page and "](" not in page

    boss = await create_task(
        session,
        a.project,
        title="Boss fight",
        # Markdown, as the app treats descriptions: formatting must RENDER
        # (no literal ** in the PDF), paragraphs stay separate.
        description="Balance the **encounter**.\n\n- Check the second phase"
        "\n\n* [x] Scout the arena",
        checklist=[
            *checklist_items("Tune the HP", done=True),
            *checklist_items("Write the dialogue"),
        ],
    )
    root = await create_comment(
        session, a.user, task=boss, content="Started **already**."
    )
    # A reply must render nested under its parent, not appended chronologically
    # — even though it was created after the later root comment below.
    loot = await create_task(session, a.project, title="Loot table")
    later_root = await create_comment(
        session, a.user, task=boss, content="Separate thread here."
    )
    await create_comment(
        session,
        a.user,
        task=boss,
        content="Replying to the first.",
        parent_comment_id=root.id,
    )
    # An empty-content comment must not abort the compile.
    await create_comment(session, a.user, task=boss, content="")
    assert later_root.id
    resp = await _export(
        client,
        a,
        "tasks",
        format="pdf",
        layout="detailed",
        conditions=_chosen(boss, loot),
    )
    text = _assert_export(
        resp,
        "pdf",
        present=(
            "Boss fight",
            "Loot table",
            "Balance the encounter",  # markdown RENDERS: words in, syntax out
            "Check the second phase",  # the list item
            "Scout the arena",  # a checklist in the description
            "Tune the HP",
            "Write the dialogue",  # checklist
            "Started already",  # comment body
            # Localized section labels (en locale).
            "Description",
            "Checklist",
            "Comments",
        ),
    )
    assert "**" not in text  # bold markers consumed, not printed
    assert "[x]" not in text  # the task box draws as a box
    assert len(_pdf_pages(resp)) == 2  # one page per task
    # Threaded order: a reply renders directly under its parent, before the
    # later root comment — not in flat creation order. (Compare on the
    # space-packed text so kerning splits don't shift indices.)
    packed = text.replace(" ", "")
    assert (
        packed.index("Startedalready")
        < packed.index("Replyingtothefirst")
        < packed.index("Separatethreadhere")
    )

    # Three tasks are four rows grouped, and the ceiling counts the rows.
    monkeypatch.setattr(export_limits, "EXPORT_MAX_ROWS", 3)
    resp = await _export(
        client, a, "tasks", format="md", group_by="tag_ids", conditions=tagged
    )
    assert (resp.status_code, resp.json()["code"]) == (400, "EXPORT_TOO_LARGE")


async def test_a_pdf_render_the_workers_stop_refuses_an_export_and_fails_a_job(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """A PDF rendered in the request and one rendered by a job both go to the
    PDF workers: the first takes its turn as its community and its member,
    the job's as nobody, the job path bounding it. A render they stop refuses
    the export, or fails the job, with EXPORT_RENDER_FAILED."""
    asked: list[frozenset] = []

    class _Stopping:
        def ask(self, request: dict, holders: frozenset) -> dict:
            asked.append(holders)
            raise PoolError("timeout after 120000 milliseconds")

    monkeypatch.setattr(typst_pool, "_the_pool", _Stopping)
    a = await _actor_with_tasks(acting_user, session)
    resp = await _export(client, a, "tasks", format="pdf")
    assert (resp.status_code, resp.json()["code"]) == (503, "EXPORT_RENDER_FAILED")

    monkeypatch.setattr(export_limits, "EXPORT_INLINE_MAX_ROWS", 0)
    resp = await _export(client, a, "tasks", format="pdf")
    assert resp.status_code == 202
    await _run_worker()
    body = await _job(client, a, resp.json()["id"])
    assert (body["status"], body["error"]) == ("failed", "EXPORT_RENDER_FAILED")
    member = frozenset({("community", a.guild.id), ("user", a.user.id)})
    assert asked == [member, frozenset()]


async def test_a_large_export_is_a_job_only_its_creator_downloads(
    client: AsyncClient, acting_user, session, monkeypatch, role_session
):
    """Over the inline threshold an export becomes a job that persists the
    selector only and refuses a download until it renders; one active job per
    user here, so a second waits. Another member of the SAME guild sees
    neither the job nor its download (RLS hides the row -> 404); a guild admin
    sees it via the admin leg. The worker renders it in the default format
    (pdf), off the media route, and leaves the creator an inbox entry pointing
    at it. The job records the initiatives its artifact holds, and the
    download asks for each one: one in the trash, one purged since the
    render, one that keeps its content in and one the member was removed from
    are not reached, and the file is refused."""
    monkeypatch.setattr(export_limits, "EXPORT_INLINE_MAX_ROWS", 0)
    monkeypatch.setattr(export_limits, "EXPORT_MAX_ACTIVE_JOBS_PER_USER", 1)
    a = await _actor_with_tasks(acting_user, session)
    guild_id, initiative_id, user_id = a.guild.id, a.initiative.id, a.user.id
    resp = await _export(client, a, "tasks")
    assert resp.status_code == 202
    body = resp.json()
    job_id = body["id"]
    assert body["status"] == DataJobStatus.queued.value
    assert body["source"] == "tasks"
    assert body["created_by"] == a.user.id
    # The row persists the SELECTOR only — no file_ref field is exposed,
    # and params echo the caller's own filter input.
    assert "file_ref" not in body
    assert body["params"]["include_archived"] is False

    # Not rendered yet: download must refuse, not serve a partial artifact.
    dl = await client.get(a.g(f"/exports/jobs/{job_id}/download"), headers=a.headers)
    assert dl.status_code == 409
    assert dl.json()["code"] == "EXPORT_NOT_READY"
    second = await _export(client, a, "tasks")
    assert second.status_code == 429
    assert second.json()["code"] == "EXPORT_JOB_LIMIT_REACHED"

    other = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    assert (await _job(client, a, job_id))["id"] == job_id
    for path in (f"/data-jobs/{job_id}", f"/exports/jobs/{job_id}/download"):
        denied = await client.get(a.g(path), headers=other.headers)
        assert denied.status_code == 404, path
    assert (
        await client.get(a.g(f"/data-jobs/{job_id}"), headers=admin.headers)
    ).status_code == 200
    # List views scope the same way.
    assert (await client.get(a.g("/data-jobs"), headers=other.headers)).json()[
        "items"
    ] == []
    assert [
        j["id"]
        for j in (await client.get(a.g("/data-jobs"), headers=a.headers)).json()[
            "items"
        ]
    ] == [job_id]

    await _run_worker()
    body = await _job(client, a, job_id)
    assert body["status"] == DataJobStatus.done.value, body.get("error")
    assert body["expires_at"] is not None
    _assert_export(await _download(client, a, job_id), "pdf")
    # And the artifact never lands in the uploads table / media route.
    media = await client.get(
        f"/uploads/{a.guild.id}/exports/{job_id}.pdf", headers=a.headers
    )
    assert media.status_code == 404
    await drain_notices()
    rows = await session.exec(
        select(Notification).where(Notification.user_id == a.user.id)
    )
    export_notes = [n for n in rows if n.type == NotificationType.export_ready]
    assert len(export_notes) == 1
    assert export_notes[0].data["export_job_id"] == job_id
    assert export_notes[0].data["community_id"] == a.guild.id

    await route_session_to_guild(session, guild_id)
    job = await session.get(DataJob, job_id)
    assert job.initiative_ids == [initiative_id]
    initiative = await session.get(Initiative, initiative_id)
    initiative.deleted_at = datetime.now(UTC)
    session.add(initiative)
    await session.commit()
    dl = await client.get(a.g(f"/exports/jobs/{job_id}/download"), headers=a.headers)
    assert dl.json()["code"] == "EXPORT_OUT_OF_REACH"
    initiative.deleted_at = None
    session.add(initiative)
    await session.commit()

    job.initiative_ids = [initiative_id, initiative_id + 1000]
    session.add(job)
    await session.commit()
    dl = await client.get(a.g(f"/exports/jobs/{job_id}/download"), headers=a.headers)
    assert dl.json()["code"] == "EXPORT_OUT_OF_REACH"
    job.initiative_ids = [initiative_id]
    session.add(job)
    await session.commit()

    # Once one of its initiatives keeps its content in, the file is not
    # served, and a new list export holding it is refused.
    initiative = await session.get(Initiative, initiative_id)
    initiative.keep_content_in = True
    session.add(initiative)
    await session.commit()
    dl = await client.get(a.g(f"/exports/jobs/{job_id}/download"), headers=a.headers)
    assert dl.json()["code"] == "INITIATIVE_CONTENT_KEPT_IN"
    refused_id = (await _export(client, a, "tasks")).json()["id"]
    await _run_worker()
    assert (await _job(client, a, refused_id))["error"] == "INITIATIVE_CONTENT_KEPT_IN"
    initiative.keep_content_in = False
    session.add(initiative)
    await session.commit()

    await session.exec(
        sa_delete(InitiativeMember).where(
            InitiativeMember.initiative_id == initiative_id,
            InitiativeMember.user_id == user_id,
        )
    )
    await session.commit()
    dl = await client.get(a.g(f"/exports/jobs/{job_id}/download"), headers=a.headers)
    assert dl.status_code == 403
    assert dl.json()["code"] == "EXPORT_OUT_OF_REACH"


# ---------------------------------------------------------------------------
# Project exports
# ---------------------------------------------------------------------------

# What each report format carries beyond the task titles all of them render.
_PROJECT_REPORTS: dict[str, tuple[str, ...]] = {
    "pdf": (),
    "csv": ("Task,Assignees,Due,Priority,Status",),
    "xlsx": (),
}


async def test_an_export_for_ai_holds_what_ai_reaches(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """A job a request serving AI starts renders with what AI reaches, so an
    initiative closed to AI is left out of it. A file rendered with a
    person's reach is refused to AI while it holds a closed initiative, and
    while the community lets AI reach only the initiatives it chose: it may
    hold rows of no initiative. The community's backup, which holds its files
    and plug-ins' data too, is refused to AI unless AI reaches all of it."""
    monkeypatch.setattr(export_limits, "EXPORT_INLINE_MAX_ROWS", 0)
    seat = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    await create_task(session, seat.project, title="Open")
    closed = await create_initiative(session, seat.guild, seat.user, name="Closed")
    await create_task(
        session, await create_project(session, closed, seat.user), title="Shut"
    )
    closed_url = seat.g(f"/initiatives/{closed.id}")
    shut = await client.patch(
        closed_url, headers=seat.headers, json={"allow_ai": False}
    )
    assert shut.status_code == 200, shut.text
    ai = {**seat.headers, AI_HEADER: "1"}

    async def rendered(headers: dict[str, str]) -> tuple[int, list[int]]:
        resp = await _export(client, seat, "tasks", headers=headers, format="csv")
        assert resp.status_code == 202, resp.text
        await _run_worker()
        await route_session_to_guild(session, seat.guild.id)
        job = await session.get(DataJob, resp.json()["id"])
        assert job.status == DataJobStatus.done, job.error
        return job.id, sorted(job.initiative_ids)

    async def download(job_id: int) -> int:
        url = seat.g(f"/exports/jobs/{job_id}/download")
        return (await client.get(url, headers=ai)).status_code

    for_ai, held = await rendered(ai)
    assert held == [seat.initiative.id]
    assert await download(for_ai) == 200
    backup = await _export(client, seat, "community", headers=ai)
    assert (backup.status_code, backup.json()["code"]) == (
        403,
        "EXPORT_OUT_OF_REACH",
    )

    for_person, held = await rendered(seat.headers)
    assert held == sorted([seat.initiative.id, closed.id])
    assert await download(for_person) == 403
    opened = await client.patch(
        closed_url, headers=seat.headers, json={"allow_ai": True}
    )
    assert opened.status_code == 200, opened.text
    assert await download(for_person) == 200

    chose = await client.patch(
        f"/api/v1/communities/{seat.guild.id}/auth-settings",
        headers=seat.headers,
        json={
            "allow_ai": False,
            "allow_ai_initiatives": [seat.initiative.id, closed.id],
        },
    )
    assert chose.status_code == 200, chose.text
    assert await download(for_person) == 403
    assert await download(for_ai) == 200


async def test_a_project_exports_as_its_backup_or_its_report(
    client: AsyncClient, acting_user, session
):
    """The engine-delivered project backup: the envelope the import endpoint
    consumes, an assignee named as the community names them beside the handle
    an import matches. Selecting N projects exports one envelope per project
    in a zip, and the per-project WRITE rule holds: a read-only project
    anywhere in the selection fails the whole export instead of leaving a
    silent gap. pdf/csv/xlsx render the report from the same adapter: the
    unarchived tasks, under a report filename rather than the backup one.
    Archiving the project stamps its tasks with the project's own time; the
    report shows those, as the project's task list does, and still leaves out
    a task archived on its own beforehand."""
    a = await _actor_with_tasks(acting_user, session)
    a.membership.display_name = "Ada Lovelace"
    session.add(a.membership)
    await create_task(session, a.project, title="Named", assignees=[a.user])
    resp = await _export(client, a, "project", ids=[a.project.id])
    envelope = json.loads(
        _assert_export(resp, "json", disposition=(".initiative-project.json",))
    )
    assert envelope["schema_version"] >= 1
    assert envelope["project"]["name"] == a.project.name
    tasks = {t["title"]: t for t in envelope["tasks"]}
    assert set(tasks) == {"Task 0", "Task 1", "Named"}
    assert tasks["Named"]["assignee_handles"] == [handle_of(a.user)]
    assert tasks["Named"]["assignee_names"] == ["Ada Lovelace"]

    second = await create_project(session, a.initiative, a.user, name="Second Arc")
    resp = await _export(
        client, a, "project", ids=[a.project.id, second.id], format="json"
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    names = _zip_names(resp)
    assert len(names) == 2
    assert all(n.endswith(".initiative-project.json") for n in names)
    assert {e["project"]["name"] for e in _zip_json(resp)} == {
        a.project.name,
        "Second Arc",
    }
    # The owner grant belongs to the other member, so the whole selection is
    # refused (403), not a partial zip.
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    theirs = await create_project(session, a.initiative, b.user, name="Not Yours")
    denied = await _export(
        client, a, "project", ids=[a.project.id, theirs.id], format="json"
    )
    assert denied.status_code == 403

    await create_task(
        session, a.project, title="Old news", archived_at=datetime.now(UTC)
    )
    for fmt, extra in _PROJECT_REPORTS.items():
        resp = await _export(client, a, "project", ids=[a.project.id], format=fmt)
        _assert_export(
            resp,
            fmt,
            disposition_absent=(".initiative-project",),
            present=("Task 0", "Task 1", *extra),
            absent=("Old news",),  # archived stays backup-only
        )

    archived = await client.post(
        a.g(f"/archive/project/{a.project.id}"), headers=a.headers
    )
    assert archived.status_code == 200
    resp = await _export(client, a, "project", ids=[a.project.id], format="csv")
    _assert_export(
        resp,
        "csv",
        disposition_absent=(".initiative-project",),
        present=("Task 0", "Task 1"),
        absent=("Old news",),
    )


# ---------------------------------------------------------------------------
# File exports
# ---------------------------------------------------------------------------

_SHEET_CONTENT = {
    "schema_version": 3,
    "kind": "spreadsheet",
    "sheets": [
        {
            "id": "s1",
            "name": "Q3",
            "dimensions": {"rows": 2, "cols": 2},
            # "=SUM(...)" is the author's own formula: a live formula in xlsx,
            # the value it shows in CSV. "+not-a-formula" is a plain string
            # that happens to open with a trigger character, and the app
            # exports it as the text it is.
            "cells": {
                "0:0": "Item",
                "0:1": "=SUM(B2:B9)",
                "1:0": "+not-a-formula",
                "1:1": 42,
            },
            "cellStyles": {"0:0": {"style": {"bold": True, "fill": "#ff0000"}}},
            "columns": {"0": {"width": 140}},
            "rows": {},
            "frozen": {"rows": 1, "cols": 0},
        }
    ],
}

# One file per type, holding the payload that type stores.
_FILE_KINDS: dict[str, dict[str, Any]] = {
    "lexical": {"name": "Notes", "content": {"root": {"children": [], "type": "root"}}},
    "excalidraw": {
        "name": "Board",
        "file_type": FileType.excalidraw,
        "content": {"elements": [{"type": "rectangle"}], "appState": {}, "files": {}},
    },
    "url": {
        "name": "Design doc",
        "file_type": FileType.url,
        "content": {"url": "https://example.com/spec"},
    },
    "sheet": {
        "name": "Budget: Q3",
        "file_type": FileType.sheet,
        "content": _SHEET_CONTENT,
    },
}


async def _file(session, a, kind: str):
    return await create_file(session, a.initiative, a.user, **_FILE_KINDS[kind])


def _file_envelope(resp: Response) -> dict:
    """The generic envelope every file type's json export is wrapped in."""
    envelope = json.loads(resp.content)
    assert envelope["type"] == "initiative-file"
    return envelope


def _native_envelope_carries_the_editor_state(resp: Response, subject: Any) -> None:
    """The raw editor state rides as ``content`` (the editor toolbar's import
    unwraps it)."""
    envelope = _file_envelope(resp)
    assert envelope["file_type"] == "lexical"
    assert envelope["content"]["root"]["type"] == "root"
    assert envelope["tags"] == [] and envelope["properties"] == []


def _whiteboard_envelope_wraps_a_scene(resp: Response, subject: Any) -> None:
    """Unwrapping ``content`` yields a file any Excalidraw opens."""
    envelope = _file_envelope(resp)
    assert envelope["file_type"] == "excalidraw"
    scene = envelope["content"]
    assert scene["type"] == "excalidraw"
    assert scene["elements"] == [{"type": "rectangle"}]


_TYPE_EXPORTS: dict[str, dict[str, Any]] = {
    "lexical": {
        "fmt": "json",
        "disposition": (".json",),
        "extra": _native_envelope_carries_the_editor_state,
    },
    "excalidraw": {"fmt": "json", "extra": _whiteboard_envelope_wraps_a_scene},
    "url": {
        "fmt": "md",
        "present": ("# Design doc", "<https://example.com/spec>"),
    },
}


def _rich_content(guild_id: int) -> dict:
    """A lexical tree on A5 paper with a heading, bold text and a same-guild
    image."""
    return {
        "root": {
            "type": "root",
            "$": {"pgSz": {"w": 8_391, "h": 11_906}},
            "children": [
                {
                    "type": "heading",
                    "tag": "h2",
                    "children": [{"type": "text", "text": "Section", "format": 0}],
                },
                {
                    "type": "paragraph",
                    "children": [{"type": "text", "text": "Hello world", "format": 1}],
                },
                {
                    "type": "image",
                    "src": f"/uploads/{guild_id}/att-1.png",
                    "altText": "pic",
                },
            ],
        }
    }


def _markdown_bundle(resp: Response) -> str:
    """A markdown export that references an image arrives as a zip: the
    markdown itself plus the image under ``assets/``."""
    archive = _zip(resp)
    assert "assets/att-1.png" in archive.namelist()
    md_name = next(n for n in archive.namelist() if n.endswith(".md"))
    return archive.read(md_name).decode("utf-8")


def _docx_embeds_the_image(resp: Response, subject: Any) -> None:
    document = docx.Document(io.BytesIO(resp.content))
    assert len(document.inline_shapes) == 1
    assert document.sections[0].page_width.twips == 8_391


_LEXICAL_RENDERS: dict[str, dict[str, Any]] = {
    "md": {
        "shape": "zip",
        "read": _markdown_bundle,
        "disposition": (".zip",),
        "present": ("# Rich Notes", "**Hello world**", "![pic](assets/att-1.png)"),
    },
    "pdf": {},
    "docx": {"present": ("Hello world",), "extra": _docx_embeds_the_image},
}


def _workbook_keeps_the_grid_typed(resp: Response, subject: Any) -> None:
    """Sheet name, styling, formulas, literal strings, numbers and frozen panes
    each land as themselves."""
    sheet = _sheet(resp)
    assert sheet.title == "Q3"
    assert sheet.cell(row=1, column=1).value == "Item"
    assert sheet.cell(row=1, column=1).font.bold is True
    assert sheet.cell(row=1, column=2).value == "=SUM(B2:B9)"
    assert sheet.cell(row=1, column=2).data_type == "f"  # a live formula
    assert sheet.cell(row=2, column=1).value == "+not-a-formula"
    assert sheet.cell(row=2, column=1).data_type == "s"  # a string, not inferred
    assert sheet.cell(row=2, column=2).value == 42
    assert sheet.cell(row=2, column=2).data_type == "n"  # numbers stay typed
    assert sheet.freeze_panes == "A2"


def _envelope_round_trips_the_snapshot(resp: Response, subject: Any) -> None:
    """json is the canonical snapshot: cells, styles, frozen panes and
    schema_version come back verbatim inside the importable envelope."""
    envelope = _file_envelope(resp)
    assert envelope["file_type"] == "sheet"
    assert envelope["name"] == "Budget: Q3"
    assert envelope["content"] == subject.content


_SHEET_RENDERS: dict[str, dict[str, Any]] = {
    "csv": {
        "present": (
            "Item,42",  # a formula as the value it shows
            "'+not-a-formula",  # a plain string stays a string
        )
    },
    "xlsx": {"extra": _workbook_keeps_the_grid_typed},
    "json": {"extra": _envelope_round_trips_the_snapshot},
}


async def test_each_file_type_exports_in_the_formats_it_offers(
    client: AsyncClient, acting_user, session
):
    """Every file type exports in the format that carries its content: the
    generic envelope for editor state, whiteboard scenes and smart links
    (importable, beside markdown for a link's human-readable form), and a
    format outside the type's own set is an immediate 400 — no job row, no
    partial render. A spreadsheet exports as flat text, as a live workbook
    and as the snapshot an import reads back, one bad snapshot entry skipped
    rather than failing the render. One tree walk feeds md, pdf and docx, and
    a referenced same-guild image rides along — bundled beside the markdown,
    embedded in the others; with nothing to bundle the markdown downloads as
    itself. Backups must not shed tags or properties: the envelope carries tags by name
    and custom properties in the shared flat encoding."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    files = {kind: await _file(session, a, kind) for kind in _FILE_KINDS}

    for kind, row in _TYPE_EXPORTS.items():
        row = dict(row)
        fmt = row.pop("fmt")
        resp = await _export(client, a, "file", ids=[files[kind].id], format=fmt)
        _assert_export(resp, fmt, subject=files[kind], **row)
    for kind, fmt in (
        ("lexical", "csv"),
        ("excalidraw", "md"),
        ("url", "xlsx"),
        ("url", "pdf"),
    ):
        resp = await _export(client, a, "file", ids=[files[kind].id], format=fmt)
        assert (resp.status_code, resp.json()["code"]) == (
            400,
            "EXPORT_INVALID_FORMAT",
        ), (kind, fmt)
    resp = await _export(client, a, "file", ids=[files["url"].id], format="json")
    assert json.loads(_assert_export(resp, "json")) == {
        "type": "initiative-file",
        "schema_version": 1,
        "file_type": "url",
        "name": "Design doc",
        "content": {"url": "https://example.com/spec"},
        "tags": [],
        "properties": [],
        # A link has no theme; a document or a spreadsheet carries its own.
        "theme": None,
        # Where it was taken, so an import can tell whether an id in it still
        # names the same thing.
        "source_instance_url": settings.APP_URL,
        "source_guild_id": a.guild.id,
    }

    for fmt, row in _SHEET_RENDERS.items():
        resp = await _export(client, a, "file", ids=[files["sheet"].id], format=fmt)
        _assert_export(resp, fmt, subject=files["sheet"], **row)
    odd = await create_file(
        session,
        a.initiative,
        a.user,
        name="Odd",
        file_type=FileType.sheet,
        content={
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [
                {
                    "id": "s1",
                    "name": "Odd",
                    "dimensions": {"rows": 1, "cols": 1},
                    "cells": {"0:0": "ok", "corrupt": "x", "1:2:3": "y", ":": "z"},
                    "cellStyles": {
                        "0:0": {"style": {"fill": "#fff", "color": "not-a-color"}}
                    },
                }
            ],
        },
    )
    resp = await _export(client, a, "file", ids=[odd.id], format="xlsx")
    _assert_export(resp, "xlsx")
    sheet = _sheet(resp)
    assert sheet.cell(row=1, column=1).value == "ok"
    # #fff shorthand expanded to a valid ARGB white fill.
    assert sheet.cell(row=1, column=1).fill.start_color.rgb == "FFFFFFFF"

    get_guild_storage(a.guild.id).write("att-1.png", _png(), content_type="image/png")
    rich = await create_file(
        session,
        a.initiative,
        a.user,
        name="Rich Notes",
        content=_rich_content(a.guild.id),
    )
    for fmt, row in _LEXICAL_RENDERS.items():
        resp = await _export(client, a, "file", ids=[rich.id], format=fmt)
        _assert_export(resp, fmt, **row)
    plain = await create_file(
        session,
        a.initiative,
        a.user,
        name="Plain",
        content={
            "root": {
                "type": "root",
                "children": [
                    {
                        "type": "paragraph",
                        "children": [{"type": "text", "text": "no images here"}],
                    }
                ],
            }
        },
    )
    resp = await _export(client, a, "file", ids=[plain.id], format="md")
    _assert_export(resp, "md", present=("no images here",))
    # With no paper of its own it is on US Letter, or on A4 for somebody who
    # measures in metric.
    for metric, paper in ((False, (612, 792)), (True, (595, 842))):
        await client.patch(
            "/api/v1/me", headers=a.headers, json={"metric_units": metric}
        )
        resp = await _export(client, a, "file", ids=[plain.id], format="pdf")
        (page,) = PdfReader(io.BytesIO(resp.content)).pages
        assert (round(page.mediabox.width), round(page.mediabox.height)) == paper
    # The community's own units come before the exporter's, metric as they are
    # now; back on auto, theirs count again.
    for units, paper in (("imperial", (612, 792)), ("auto", (595, 842))):
        a.guild.units = units
        session.add(a.guild)
        await session.commit()
        resp = await _export(client, a, "file", ids=[plain.id], format="pdf")
        (page,) = PdfReader(io.BytesIO(resp.content)).pages
        assert (round(page.mediabox.width), round(page.mediabox.height)) == paper

    tag = await create_tag(session, a.guild, name="worldbuilding")
    await assign_tag(session, files["lexical"], tag)
    await session.commit()
    status = await create_tag(
        session, a.guild, initiative=a.initiative, name="Status", type=PropertyType.text
    )
    await assign_tag(session, files["lexical"], status, commit=True, value_text="Draft")
    resp = await _export(client, a, "file", ids=[files["lexical"].id], format="json")
    envelope = json.loads(_assert_export(resp, "json"))
    assert envelope["tags"] == ["worldbuilding"]
    assert envelope["properties"] == [
        {"property_name": "Status", "property_type": "text", "value_text": "Draft"}
    ]


async def test_a_documents_widgets_export_as_the_pictures_its_exporter_took(
    client: AsyncClient, acting_user, session
):
    """A widget is drawn as the picture of it the exporting person stored as
    the export began, in every report format; a widget without one, or with
    one they may not read (another member's, saved nowhere yet), prints its
    title. A backup keeps the widgets as they are."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    storage = get_guild_storage(a.guild.id)
    for uploader, name in ((a, "mine.png"), (b, "theirs.png")):
        storage.write(name, _png(), content_type="image/png")
        await create_upload(
            session, a.guild, uploader.user, filename=name, content_type="image/png"
        )

    def widget(widget_id: str, title: str) -> dict:
        return {
            "type": "widget",
            "widget": {"id": widget_id, "type": "summary", "title": title},
            "text": title,
        }

    notes = await create_file(
        session,
        a.initiative,
        a.user,
        name="Board Notes",
        content={
            "root": {
                "type": "root",
                "children": [
                    widget("w1", "Overview"),
                    widget("w2", "Budget"),
                    widget("w3", "Timeline"),
                ],
            }
        },
    )
    filters = json.dumps(
        {
            "widgets": {
                "pictures": {
                    "w1": f"/uploads/{a.guild.id}/mine.png",
                    "w2": f"/uploads/{a.guild.id}/theirs.png",
                }
            }
        }
    )

    resp = await _export(
        client, a, "file", ids=[notes.id], format="md", filters=filters
    )
    archive = _zip(resp)
    assert "assets/mine.png" in archive.namelist()
    assert "assets/theirs.png" not in archive.namelist()
    md = archive.read(next(n for n in archive.namelist() if n.endswith(".md")))
    text = md.decode("utf-8")
    assert "![Overview](assets/mine.png)" in text
    assert "**Budget**" in text and "**Timeline**" in text

    resp = await _export(
        client, a, "file", ids=[notes.id], format="docx", filters=filters
    )
    assert len(docx.Document(io.BytesIO(resp.content)).inline_shapes) == 1

    resp = await _export(
        client, a, "file", ids=[notes.id], format="json", filters=filters
    )
    envelope = json.loads(_assert_export(resp, "json"))
    assert envelope["content"] == notes.content

    # A summary of something in an initiative that keeps its content in.
    elsewhere = await create_initiative(session, a.guild, a.user, name="Elsewhere")
    await enable_all_tools(session, elsewhere)
    project = await create_project(session, elsewhere, a.user)
    task = await create_task(session, project, title="Bake")
    node = widget("w1", "Overview")
    node["widget"]["binding"] = {"source": "item", "ref": f"task:{task.id}"}
    about = await create_file(
        session,
        a.initiative,
        a.user,
        name="About",
        content={"root": {"type": "root", "children": [node]}},
    )
    for keeps in (False, True):
        elsewhere.keep_content_in = keeps
        session.add(elsewhere)
        await session.commit()
        resp = await _export(
            client, a, "file", ids=[about.id], format="docx", filters=filters
        )
        drawn = docx.Document(io.BytesIO(resp.content))
        assert len(drawn.inline_shapes) == (0 if keeps else 1)


async def test_a_documents_task_embeds_export_as_the_tasks_its_exporter_reads(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """An open embed is written as its list, its table or its count of the
    tasks the exporting person can open, from a file and a whole wiki, and a
    folded one as its name; so is one of an initiative that keeps its content
    in. An export past the row bound is refused."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await enable_all_tools(session, a.initiative)
    project = await create_project(session, a.initiative, a.user)
    hidden = await create_project(
        session, a.initiative, await create_user(session), name="Hidden"
    )
    urgent = {"priorities": ["urgent"]}
    for title in ("Bake", "Ship"):
        await create_task(session, project, title=title, priority=TaskPriority.urgent)
    await create_task(session, project, title="Later")
    await create_task(session, hidden, title="Secret", priority=TaskPriority.urgent)

    def embed(name: str, mode: str, **more) -> dict:
        display = {"mode": mode, **more.pop("display", {})}
        return {
            "type": "reference-embed",
            "entityType": "task",
            "entityId": 0,
            "text": name,
            "display": display,
            "query": {
                "initiative_id": a.initiative.id,
                "project_id": None,
                "filters": urgent,
                "sort": [{"field": "title", "dir": "asc"}],
            },
            **more,
        }

    body = {
        "root": {
            "type": "root",
            "children": [
                embed("Listed", "list"),
                embed(
                    "Tabled",
                    "table",
                    display={"columns": ["title", "priority", "subtasks", "parent"]},
                ),
                embed("Counted", "count"),
                embed("Folded", "list", collapsed=True),
                embed("Listed again", "list"),
            ],
        }
    }
    file = await create_file(session, a.initiative, a.user, name="Plan", content=body)
    wiki = await create_wiki(session, a.initiative, a.user, name="Handbook")
    await create_wiki_page(session, wiki, a.user, title="Plan", content=body)

    alone = _assert_export(
        await _export(client, a, "file", ids=[file.id], format="md"), "md"
    )
    whole = _zip(await _export(client, a, "wiki", ids=[wiki.id], format="md"))
    for text in (alone, whole.read(whole.namelist()[0]).decode("utf-8")):
        assert re.search(r"> \*\*Listed\*\*\n>\n> - Bake .+\n> - Ship ", text)
        assert re.search(
            r"> \*\*Tabled\*\*\n>\n> \| Task \| Priority \| Subtasks \| Part of \|\n> .+\n> \| Bake \| Urgent \|",
            text,
        )
        assert "> **Counted**\n>\n> **2**" in text
        assert "> Folded" in text
        assert "Later" not in text and "Secret" not in text

    with monkeypatch.context() as patched:
        # Two rows each for two lists alike and a table.
        patched.setattr(export_limits, "EXPORT_MAX_ROWS", 5)
        resp = await _export(client, a, "file", ids=[file.id], format="md")
    assert resp.status_code == 400

    # Its tasks stay in: an embed elsewhere of them prints its name.
    elsewhere = await create_initiative(session, a.guild, a.user, name="Elsewhere")
    await enable_all_tools(session, elsewhere)
    copy = await create_file(session, elsewhere, a.user, name="Copy", content=body)
    a.initiative.keep_content_in = True
    session.add(a.initiative)
    await session.commit()
    text = _assert_export(
        await _export(client, a, "file", ids=[copy.id], format="md"), "md"
    )
    assert "> Listed" in text and "Bake" not in text


async def test_a_documents_chips_and_links_export_as_they_read_now(
    client: AsyncClient, acting_user, session
):
    """A chip, a link, an embed's chosen details and a mention are written as
    the exporting person reads them now, from a file and a whole wiki. One of
    something they cannot open, or whose initiative keeps its content in, is
    written with the words it was saved with."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await enable_all_tools(session, a.initiative)
    project = await create_project(session, a.initiative, a.user)
    hidden = await create_project(
        session, a.initiative, await create_user(session), name="Hidden"
    )
    task = await create_task(
        session, project, title="Bake", priority=TaskPriority.urgent
    )
    secret = await create_task(session, hidden, title="Secret")

    def about(task_id: int, saved: str) -> list[dict]:
        thing = {"entityType": "task", "entityId": task_id, "text": saved}
        chip = {"type": "smart-chip", **thing}
        return [
            {
                "type": "paragraph",
                "children": [
                    {"type": "entity-mention", **thing},
                    {"type": "text", "text": " is "},
                    {**chip, "chipKind": "task:priority"},
                    {"type": "text", "text": " due "},
                    {**chip, "chipKind": "task:due"},
                ],
            },
            {
                "type": "reference-embed",
                **thing,
                "display": {"mode": "fields", "fields": ["task:priority"]},
            },
        ]

    mention = {"type": "mention", "mentionUserId": a.user.id, "text": ""}
    body = {
        "root": {
            "type": "root",
            "children": [
                *about(task.id, "Was"),
                *about(secret.id, "Saved"),
                {"type": "paragraph", "children": [mention]},
            ],
        }
    }
    file = await create_file(session, a.initiative, a.user, name="Plan", content=body)
    wiki = await create_wiki(session, a.initiative, a.user, name="Handbook")
    await create_wiki_page(session, wiki, a.user, title="Plan", content=body)

    alone = _assert_export(
        await _export(client, a, "file", ids=[file.id], format="md"), "md"
    )
    whole = _zip(await _export(client, a, "wiki", ids=[wiki.id], format="md"))
    for text in (alone, whole.read(whole.namelist()[0]).decode("utf-8")):
        assert "Bake is urgent due None" in text
        assert re.search(r"> \*\*Bake\*\*\n>\n> urgent", text)
        assert "Saved is Saved due Saved" in text and "> Saved" in text
        assert "Was" not in text and "Secret" not in text
        assert re.search(r"^@\S", text, re.MULTILINE)

    # Their things stay in: a file elsewhere keeps the words it was saved with.
    elsewhere = await create_initiative(session, a.guild, a.user, name="Elsewhere")
    await enable_all_tools(session, elsewhere)
    copy = await create_file(session, elsewhere, a.user, name="Copy", content=body)
    a.initiative.keep_content_in = True
    session.add(a.initiative)
    await session.commit()
    text = _assert_export(
        await _export(client, a, "file", ids=[copy.id], format="md"), "md"
    )
    assert "Was is Was due Was" in text and "Bake" not in text


async def test_a_documents_table_widgets_export_as_tables_of_what_its_exporter_reads(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """A table widget is written as a table of the rows its statement reads
    for the exporting person, in a request or a job, under its title, in every
    report format and from a file, a wiki page or a whole wiki: its header row
    repeating, a number column to the right, and a line under one that matched
    more rows than it reads. One whose statement is refused prints its title,
    and an export past the row bound is refused."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await enable_all_tools(session, a.initiative)
    project = await create_project(session, a.initiative, a.user)
    for title in ("Bake", "Ship"):
        await create_task(session, project, title=title)

    def widget(widget_id: str, title: str, sql: str) -> dict:
        binding = {"source": "query", "sql": sql}
        return {
            "type": "widget",
            "widget": {
                "id": widget_id,
                "type": "table",
                "title": title,
                "binding": binding,
            },
            "text": title,
        }

    body = {
        "root": {
            "type": "root",
            "children": [
                widget(
                    "w1", "Open tasks", "SELECT title, 2 AS n FROM tasks ORDER BY title"
                ),
                widget("w2", "Broken", "SELECT nothing FROM nowhere"),
            ],
        }
    }
    orders = await create_file(
        session, a.initiative, a.user, name="Orders", content=body
    )
    wiki = await create_wiki(session, a.initiative, a.user, name="Handbook")
    page = await create_wiki_page(session, wiki, a.user, title="Orders", content=body)
    table = "| title | n |\n| --- | ---: |\n| Bake | 2 |\n| Ship | 2 |"

    for source, ids, filters in (
        ("file", [orders.id], {}),
        ("wiki", [wiki.id], {"filters": json.dumps({"page": {"id": page.id}})}),
    ):
        resp = await _export(client, a, source, ids=ids, format="md", **filters)
        text = _assert_export(resp, "md")
        assert f"**Open tasks**\n\n{table}" in text
        assert "**Broken**" in text
    whole = _zip(await _export(client, a, "wiki", ids=[wiki.id], format="md"))
    assert table in whole.read(whole.namelist()[0]).decode("utf-8")

    resp = await _export(client, a, "file", ids=[orders.id], format="docx")
    (written,) = docx.Document(io.BytesIO(resp.content)).tables
    assert [[cell.text for cell in row.cells] for row in written.rows] == [
        ["title", "n"],
        ["Bake", "2"],
        ["Ship", "2"],
    ]
    assert written.rows[0]._tr.trPr.find(qn("w:tblHeader")) is not None
    assert written.rows[1].cells[1].paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.RIGHT

    # Past what a widget reads at once, the first rows, and a line saying so.
    with monkeypatch.context() as patched:
        patched.setattr(query_executor, "QUERY_MAX_ROWS", 1)
        resp = await _export(client, a, "file", ids=[orders.id], format="md")
    assert (
        "| Bake | 2 |\n\nMore rows match than a widget reads at once, "
        "so this shows the first 1."
    ) in _assert_export(resp, "md")

    # A report of the initiative writes them as an export of the file does.
    made = await _export(
        client,
        a,
        "initiative",
        initiative_id=a.initiative.id,
        mode="report",
        formats=json.dumps({"file": {"lexical": "md"}}),
    )
    assert made.status_code == 202, made.text
    await _run_worker()
    report = _zip(await _download(client, a, made.json()["id"]))
    (written,) = [name for name in report.namelist() if name.endswith(".md")]
    assert f"**Open tasks**\n\n{table}" in report.read(written).decode("utf-8")

    # A job reads them as its creator.
    monkeypatch.setattr(export_limits, "EXPORT_INLINE_MAX_ROWS", 0)
    made = await _export(client, a, "file", ids=[orders.id], format="md")
    assert made.status_code == 202, made.text
    await _run_worker()
    assert table in (await _download(client, a, made.json()["id"])).text

    monkeypatch.setattr(export_limits, "EXPORT_MAX_ROWS", 1)
    made = await _export(client, a, "file", ids=[orders.id], format="pdf")
    await _run_worker()
    job = await _job(client, a, made.json()["id"])
    assert job["error"] == ExportMessages.EXPORT_TOO_LARGE


async def test_an_uploaded_file_exports_as_its_stored_bytes(
    client: AsyncClient, acting_user, session, monkeypatch, role_session
):
    """Uploaded files export the stored blob unconverted under the original
    name — inline and through the job path (job-id-prefixed artifact key).
    Two exports of a same-named file each get their own artifact: the job id
    is in the storage basename (the directory a nested key would add is
    stripped by both backends), so the refs stay distinct."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    payload = b"%PDF-original-bytes"
    file_doc = await _uploaded_file(
        session,
        a,
        name="Uploaded report",
        key="stored-abc123.pdf",
        filename="Q3 Report Final.pdf",
        payload=payload,
        content_type="application/pdf",
    )
    resp = await _export(client, a, "file", ids=[file_doc.id], format="file")
    assert resp.status_code == 200
    assert resp.content == payload
    assert resp.headers["content-type"] == "application/pdf"
    # Spaces force the RFC 5987 form — the original name survives, escaped.
    assert "Q3%20Report%20Final.pdf" in resp.headers["content-disposition"]

    monkeypatch.setattr(export_limits, "EXPORT_INLINE_MAX_ROWS", -1)

    async def queue_export(doc) -> int:
        resp = await _export(client, a, "file", ids=[doc.id], format="file")
        assert resp.status_code == 202
        return resp.json()["id"]

    job_id = await queue_export(file_doc)
    await _run_worker()
    dl = await _download(client, a, job_id)
    assert dl.content == payload
    assert "Q3%20Report%20Final.pdf" in dl.headers["content-disposition"]
    job = await session.get(DataJob, job_id)
    assert job.file_ref == f"exports/{job_id}-Q3 Report Final.pdf"

    jobs = []
    for blob_key, blob_bytes in (
        ("src-a.pdf", b"AAAA-first-member"),
        ("src-b.pdf", b"BBBB-second-member"),
    ):
        doc = await _uploaded_file(
            session,
            a,
            name="report",
            key=blob_key,
            filename="report.pdf",  # SAME name for both
            payload=blob_bytes,
            content_type="application/pdf",
        )
        jobs.append(await queue_export(doc))
    await _run_worker()
    row_a = await session.get(DataJob, jobs[0])
    row_b = await session.get(DataJob, jobs[1])
    assert row_a.file_ref != row_b.file_ref
    assert (await _download(client, a, jobs[0])).content == b"AAAA-first-member"
    assert (await _download(client, a, jobs[1])).content == b"BBBB-second-member"


async def test_a_selection_of_files_exports_as_one_zip(
    client: AsyncClient, acting_user, session
):
    """Selecting N files exports one artifact per file in the requested
    format, packaged as a single zip download — each entry under its own name
    (colliding titles deduped, not overwritten). The requested format must be
    valid for EVERY selected file's type (a whiteboard can't render pdf),
    per-item authorization still holds (an out-of-initiative file 404s the
    whole selection), and the selection's size is bounded."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    native = await create_file(session, a.initiative, a.user, name="Session Notes")
    sheet = await create_file(
        session,
        a.initiative,
        a.user,
        name="Budget",
        file_type=FileType.sheet,
        content={
            "schema_version": 3,
            "kind": "spreadsheet",
            "sheets": [{"id": "s1", "name": "Sheet1", "cells": {"0:0": "x"}}],
        },
    )
    twin = await create_file(session, a.initiative, a.user, name="Session Notes")
    resp = await _export(
        client,
        a,
        "file",
        ids=[native.id, sheet.id, twin.id],
        format="json",
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    assert 'filename="file-' in resp.headers["content-disposition"]
    assert resp.headers["content-disposition"].endswith('.zip"')
    names = _zip_names(resp)
    assert len(names) == 3
    assert all(n.endswith(".json") for n in names)
    # The twin "Session Notes" title is numbered rather than overwritten.
    assert len(set(names)) == 3
    assert sum(" (2)." in n for n in names) == 1
    envelopes = _zip_json(resp)
    assert all(e["type"] == "initiative-file" for e in envelopes)
    assert {e["file_type"] for e in envelopes} == {"lexical", "sheet"}
    assert {e["name"] for e in envelopes} == {"Session Notes", "Budget"}

    board = await _file(session, a, "excalidraw")
    ids = [native.id, board.id]
    resp = await _export(client, a, "file", ids=ids, format="pdf")
    assert resp.status_code == 400
    assert resp.json()["code"] == "EXPORT_INVALID_FORMAT"
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    denied = await _export(
        client, a, "file", headers=outsider.headers, ids=ids, format="json"
    )
    assert denied.status_code == 404

    resp = await _export(client, a, "file", ids=list(range(1, 103)), format="json")
    assert resp.status_code == 400
    assert resp.json()["code"] == "EXPORT_INVALID_PARAMS"


# ---------------------------------------------------------------------------
# Artifact lifecycle (GC)
# ---------------------------------------------------------------------------


class _BrokenStorage:
    def delete(self, key: str) -> bool:
        raise RuntimeError("storage down")


async def test_an_export_past_its_expiry_is_refused_and_swept(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """Past ``expires_at`` a finished export is refused with 410 and reads as
    ``expired`` — before GC has swept it as well as after. So is one rendered
    before the job recorded the initiatives it holds. GC drops the artifact
    and moves the row to ``expired`` with no file_ref, in a community that is
    not active as in any other; a storage backend that raises on delete
    reaches the same row state, with the failure logged, so the pass still
    completes."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    storage = get_guild_storage(a.guild.id)
    key = "exports/515151.pdf"
    storage.write(key, b"%PDF-fake", content_type="application/pdf")
    now = datetime.now(UTC)
    due = await create_export_job(
        session,
        a.guild,
        a.user,
        status=DataJobStatus.done,
        file_ref=key,
        expires_at=now - timedelta(minutes=1),
    )
    swept = await create_export_job(
        session,
        a.guild,
        a.user,
        status=DataJobStatus.expired,
        expires_at=now - timedelta(days=1),
    )
    unrecorded = await create_export_job(
        session,
        a.guild,
        a.user,
        status=DataJobStatus.done,
        file_ref=key,
        expires_at=now + timedelta(days=1),
    )
    for job in (due, swept, unrecorded):
        dl = await client.get(
            a.g(f"/exports/jobs/{job.id}/download"), headers=a.headers
        )
        assert dl.status_code == 410, job.status
        assert dl.json()["code"] == "EXPORT_EXPIRED"
    for job in (due, swept):
        assert (await _job(client, a, job.id))["status"] == (
            DataJobStatus.expired.value
        )

    guild = await session.get(Guild, a.guild.id)
    guild.status = CommunityStatus.suspended.value
    session.add(guild)
    await session.commit()
    sweep = [(Scope.PROVISIONED, data_jobs.expire_files)]
    raised_on = await create_export_job(
        session,
        a.guild,
        a.user,
        status=DataJobStatus.done,
        file_ref="exports/434343.pdf",
        expires_at=now - timedelta(hours=1),
    )
    with monkeypatch.context() as broken:
        broken.setattr(
            storage_module, "get_guild_storage", lambda gid: _BrokenStorage()
        )
        await each_guild(sweep, name="t")
    gc_key = "exports/424242.pdf"
    storage.write(gc_key, b"%PDF-fake", content_type="application/pdf")
    deleted = await create_export_job(
        session,
        a.guild,
        a.user,
        status=DataJobStatus.done,
        file_ref=gc_key,
        expires_at=now - timedelta(hours=1),
    )
    await each_guild(sweep, name="t")
    assert storage.open_readable(gc_key) is None

    session.expunge_all()
    await route_session_to_guild(session, a.guild.id)
    for job in (raised_on, deleted):
        refreshed = await session.get(DataJob, job.id)
        assert refreshed.status == DataJobStatus.expired.value, job.file_ref
        assert refreshed.file_ref is None


# ---------------------------------------------------------------------------
# Who may export a tool
# ---------------------------------------------------------------------------


async def test_exporting_a_tool_takes_the_rung_that_may_delete_it(
    client: AsyncClient, acting_user, session
):
    """Every tool, from the registry. The initiative gate first: a member of
    the same guild who is not in the initiative gets 404 (RLS hides the row),
    exactly like the rest of the initiative boundary. An export hands the
    whole thing over, so it is for whoever may delete it: its owner, and
    anyone with full access to it — the community's admin. Somebody it is
    shared with to edit may read and change it, and still may not take a copy
    away. An initiative that keeps its content in exports nothing on its own,
    for anyone; its backup still takes it."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    await enable_all_tools(session, a.initiative)
    editor = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    entities = {}
    for tool in Tool:
        entity = await create_tool_entity(session, tool, a.initiative, a.user)
        await create_resource_grant(
            session, entity, user=editor.user, level=ResourceAccessLevel.write
        )
        entities[tool] = entity

    offenders = []
    for tool, entity in entities.items():
        params = {"ids": [entity.id], "format": "json"}
        for who, status, detail in (
            (outsider, 404, None),
            (editor, 403, "EXPORT_OWNER_REQUIRED"),
            (a, 200, None),
            (admin, 200, None),
        ):
            resp = await _export(client, a, tool.value, headers=who.headers, **params)
            if resp.status_code != status or (
                detail is not None and resp.json()["code"] != detail
            ):
                offenders.append((tool.value, who.user.id, resp.status_code, resp.text))
    assert not offenders, offenders

    kept = await client.patch(
        a.g(f"/initiatives/{a.initiative.id}"),
        headers=a.headers,
        json={"keep_content_in": True},
    )
    assert kept.json()["keep_content_in"] is True, kept.text
    for tool, entity in entities.items():
        read = await client.get(
            a.g(f"/{tool.route_segment}/{entity.id}"), headers=a.headers
        )
        if read.json()["can"]["export"] is not False:
            offenders.append((tool.value, "can.export", read.text))
        params = {"ids": [entity.id], "format": "json"}
        for who in (a, admin):
            resp = await _export(client, a, tool.value, headers=who.headers, **params)
            if resp.json().get("code") != "INITIATIVE_CONTENT_KEPT_IN":
                offenders.append((tool.value, who.user.id, resp.text))
    assert not offenders, offenders
    backup = await _export(client, a, "initiative", initiative_id=a.initiative.id)
    await _run_worker()
    done = await _job(client, a, backup.json()["id"])
    assert done["status"] == DataJobStatus.done.value, done.get("error")


def _page_body(text: str) -> dict:
    return {
        "root": {
            "type": "root",
            "children": [
                {
                    "type": "paragraph",
                    "children": [{"type": "text", "text": text, "format": 0}],
                }
            ],
        }
    }


async def _wiki_with_filed_files(session, a, acting_user):
    """A wiki whose pages nest, one draft, and four files filed in it: a
    text document, a spreadsheet and an upload the exporter owns — the upload
    filed under the first page — and one they can only read."""

    await enable_all_tools(session, a.initiative)
    wiki = await create_wiki(session, a.initiative, a.user, name="Handbook")
    # Written child-first: the export must still put the parent above it.
    parent = await create_wiki_page(
        session, wiki, a.user, title="Rules", content=_page_body("Be kind"), position=0
    )
    await create_wiki_page(
        session,
        wiki,
        a.user,
        title="Combat",
        content=_page_body("Roll initiative"),
        parent_page_id=parent.id,
        position=0,
    )
    await create_wiki_page(
        session,
        wiki,
        a.user,
        title="Secret plans",
        content=_page_body("Not yet"),
        is_draft=True,
        position=1,
    )
    notes = await create_file(
        session, a.initiative, a.user, name="Session notes", content=_page_body("Hi")
    )
    sheet = await create_file(
        session,
        a.initiative,
        a.user,
        name="Loot",
        file_type=FileType.sheet,
        content={},
    )
    other = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    theirs = await create_file(
        session, a.initiative, other.user, name="Their map", content=_page_body("x")
    )
    await create_resource_grant(session, theirs, user=a.user)
    handout = await _uploaded_file(
        session,
        a,
        name="Handout",
        key="handout-key.pdf",
        filename="handout.pdf",
        payload=MINIMAL_PDF,
        content_type="application/pdf",
    )
    for file in (notes, sheet, theirs, handout):
        await create_relationship(
            session,
            a.guild,
            source=(SearchEntityType.file, file.id),
            target=(SearchEntityType.wiki, wiki.id),
            relationship_type=RelationshipType.part_of,
        )
    from app.models.tenant.wiki import Wiki
    from app.services.tenant.wikis import place_file

    await route_session_to_guild(session, a.guild.id)
    row = await session.get(Wiki, wiki.id)
    place_file(row, handout.id, parent_page_id=parent.id, position=3)
    session.add(row)
    await session.commit()
    return wiki


async def test_a_wiki_page_exports_on_its_own(
    client: AsyncClient, acting_user, session
):
    """One page of a wiki is a document: the file itself rather than a zip, on
    the paper its own text sets and in the wiki's theme, which the wiki's
    export is drawn in too. It is one of the wiki's own, and it has no
    importable file. Whoever may export the wiki may write it, drafts and all;
    a reader is refused a draft as any other page."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await enable_all_tools(session, a.initiative)
    theme = {
        "name": "Ours",
        "colors": {"primary": "#1e3a5f", "secondary": "#7f1d1d", "accent": "#a16207"},
        "fonts": {"heading": "Georgia", "body": "Georgia"},
    }
    wiki = await create_wiki(
        session, a.initiative, a.user, name="Handbook", theme=theme
    )
    body = _page_body("Be kind")
    body["root"]["$"] = {"pgSz": {"w": 8391, "h": 11906}}
    rules = await create_wiki_page(session, wiki, a.user, title="Rules", content=body)
    draft = await create_wiki_page(
        session, wiki, a.user, title="Secret plans", is_draft=True
    )
    other = await create_wiki(session, a.initiative, a.user, name="Other")

    def page(page_id: int) -> str:
        return json.dumps({"page": {"id": page_id}})

    resp = await _export(
        client, a, "wiki", ids=[wiki.id], format="pdf", filters=page(rules.id)
    )
    _assert_export(resp, "pdf", disposition=("rules-",))
    (sheet,) = PdfReader(io.BytesIO(resp.content)).pages
    assert "Be kind" in sheet.extract_text()
    assert round(float(sheet.mediabox.width)) == round(8391 / 20)

    whole = _zip(await _export(client, a, "wiki", ids=[wiki.id], format="docx"))
    alone = await _export(
        client, a, "wiki", ids=[wiki.id], format="docx", filters=page(rules.id)
    )
    for content in (whole.read(whole.namelist()[0]), alone.content):
        styles = docx.Document(io.BytesIO(content)).styles
        assert str(styles["Heading 1"].font.color.rgb) == "1E3A5F"

    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    for actor, wiki_id, page_id, fmt, status in (
        (a, wiki.id, draft.id, "md", 200),
        (reader, wiki.id, rules.id, "md", 403),
        (reader, wiki.id, draft.id, "md", 403),
        (a, other.id, rules.id, "md", 404),
        (a, wiki.id, rules.id, "json", 400),
    ):
        resp = await _export(
            client, actor, "wiki", ids=[wiki_id], format=fmt, filters=page(page_id)
        )
        assert resp.status_code == status, resp.text


#: The smallest file a file upload is recognised as a PDF from.
MINIMAL_PDF = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\n"
    b"trailer<</Root 1 0 R>>\n%%EOF\n"
)


async def test_a_wiki_exports_as_one_document_with_its_filed_files(
    client: AsyncClient, acting_user, session, monkeypatch, role_session
):
    """A wiki reads as one document — each published page under a heading at
    its depth, parents before children, drafts left out — and the files
    filed in it that the exporter could export on their own ride beside it
    under ``files/``, in the format their type allows. Its importable file
    carries them inside the wiki's envelope, each with where it is filed, and
    an upload's bytes beside it under ``assets/``; in a backup the upload
    crosses as ``attach_to`` naming the wiki's entry and the page it sits
    under, so a restore files it there again. A selection of wikis is one
    envelope each in a zip (a single contact stays a plain file), and over
    the inline threshold the worker renders and stores the zip, the download
    carrying the bundle name."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    wiki = await _wiki_with_filed_files(session, a, acting_user)

    resp = await _export(client, a, "wiki", ids=[wiki.id], format="md")
    assert resp.status_code == 200, resp.text
    archive = _zip(resp)
    names = sorted(archive.namelist())
    [page_file] = [n for n in names if not n.startswith("files/")]
    text = archive.read(page_file).decode()
    assert text.index("# Rules") < text.index("Be kind") < text.index("## Combat")
    assert "Roll initiative" in text
    assert "Secret plans" not in text
    filed = [n for n in names if n.startswith("files/")]
    assert any(n.startswith("files/session_notes") and n.endswith(".md") for n in filed)
    assert any(n.startswith("files/loot") and n.endswith(".xlsx") for n in filed)
    assert "files/handout.pdf" in filed
    assert not any("their_map" in n for n in filed)

    # Each page starts a page of its own: two published pages, one break.
    docx_zip = _zip(await _export(client, a, "wiki", ids=[wiki.id], format="docx"))
    [wiki_docx] = [
        n for n in docx_zip.namelist() if n.endswith(".docx") and "/" not in n
    ]
    with zipfile.ZipFile(io.BytesIO(docx_zip.read(wiki_docx))) as package:
        body = package.read("word/document.xml").decode()
    assert body.count('w:type="page"') == 1
    pdf_zip = _zip(await _export(client, a, "wiki", ids=[wiki.id], format="pdf"))
    [wiki_pdf] = [n for n in pdf_zip.namelist() if n.endswith(".pdf") and "/" not in n]
    pages = PdfReader(io.BytesIO(pdf_zip.read(wiki_pdf))).pages
    assert len(pages) >= 2
    assert "Combat" not in pages[0].extract_text()

    resp = await _export(client, a, "wiki", ids=[wiki.id], format="json")
    assert resp.status_code == 200, resp.text
    archive = _zip(resp)
    assert "assets/handout-key.pdf" in archive.namelist()
    [envelope_name] = [n for n in archive.namelist() if n.endswith(".json")]
    envelope = json.loads(archive.read(envelope_name))
    by_name = {
        (entry.get("envelope") or entry.get("upload"))["name"]: entry
        for entry in envelope["files"]
    }
    assert set(by_name) == {"Session notes", "Loot", "Handout"}
    assert by_name["Handout"]["page"] == "rules"
    assert by_name["Handout"]["upload"]["storage_key"] == "handout-key.pdf"
    assert by_name["Session notes"]["envelope"]["type"] == "initiative-file"

    resp = await _export(
        client, a, "initiative", initiative_id=a.initiative.id, include_uploads=True
    )
    archive = await _rendered_zip(client, a, monkeypatch, role_session, resp)
    manifest = json.loads(archive.read("manifest.json"))
    wiki_entry = next(e for e in manifest["entries"] if e["type"] == "initiative-wiki")
    (entry,) = [e for e in manifest["entries"] if e["type"] == "file"]
    assert entry["attach_to"] == {
        "kind": "wiki",
        "ref": wiki_entry["path"],
        "page": "rules",
    }

    w1 = await create_wiki(session, a.initiative, a.user, name="Alpha Lore")
    w2 = await create_wiki(session, a.initiative, a.user, name="Beta Lore")
    resp = await _export(client, a, "wiki", ids=[w1.id, w2.id], format="json")
    assert resp.status_code == 200
    names = _zip_names(resp)
    assert len(names) == 2
    assert all(n.endswith(".initiative-wiki.json") for n in names)
    assert {e["name"] for e in _zip_json(resp)} == {"Alpha Lore", "Beta Lore"}
    contact = await create_contact(session, a.initiative, a.user, name="Ada")
    single = await _export(client, a, "contact", ids=[contact.id], format="json")
    assert single.status_code == 200
    assert single.headers["content-type"] == "application/json"

    monkeypatch.setattr(export_limits, "EXPORT_INLINE_MAX_ROWS", 0)
    party = await create_wiki(session, a.initiative, a.user, name="Party")
    villains = await create_wiki(session, a.initiative, a.user, name="Villains")
    await create_wiki_page(session, party, a.user, title="HP")
    await create_wiki_page(session, villains, a.user, title="Minions")
    queued = await _export(client, a, "wiki", ids=[party.id, villains.id], format="pdf")
    assert queued.status_code == 202
    await _run_worker()
    dl = await _download(client, a, queued.json()["id"])
    _assert_export(dl, "zip", disposition=("wiki-",))
    archive = _zip(dl)
    assert len(archive.namelist()) == 2
    for name in archive.namelist():
        assert archive.read(name).startswith(b"%PDF")


# ---------------------------------------------------------------------------
# Calendar exports
# ---------------------------------------------------------------------------


async def _events_enabled(session, initiative):
    """Calendar events are a toggleable tool (off by default) — flip the
    initiative's master switch so the enumeration includes it."""
    await switch_tools(session, initiative, {Tool.calendar: True})


async def test_calendar_export_ics_and_json(client: AsyncClient, acting_user, session):
    """A calendar exports as one multi-event iCalendar file (the stored rules as
    they are, a picked one's start written on its picked day, all read back
    unchanged by the ics import) or one importable envelope carrying the
    calendar plus every event."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    await _events_enabled(session, a.initiative)
    calendar = await create_calendar(session, a.initiative, a.user, name="Raid Nights")
    # Mondays and Wednesdays at 00:30, picked in Berlin: Sundays and Tuesdays
    # in UTC.
    session_start = datetime(2026, 10, 4, 22, 30, tzinfo=UTC)
    weekly = "RRULE:FREQ=WEEKLY;BYDAY=MO,WE"
    recurring_event = await create_calendar_event(
        session,
        calendar,
        a.user,
        title="Session 13",
        start_at=session_start,
        end_at=session_start + timedelta(hours=3),
        description="Return to the castle",
        location="Roll20",
        recurrence=weekly,
        recurrence_shift=1440,
    )
    # All day on the second Monday until mid-December, November skipped.
    monthly = "RRULE:FREQ=MONTHLY;UNTIL=20261214;BYDAY=2MO\nEXDATE;VALUE=DATE:20261109"
    await create_calendar_event(
        session,
        calendar,
        a.user,
        title="Guild meeting",
        all_day=True,
        start_at=datetime(2026, 10, 12, tzinfo=UTC),
        end_at=datetime(2026, 10, 12, 23, 59, 59, tzinfo=UTC),
        recurrence=monthly,
    )
    table = await create_tag(
        session, a.guild, initiative=a.initiative, name="Table", type=PropertyType.text
    )
    await assign_tag(session, recurring_event, table, commit=True, value_text="Table 3")
    await create_calendar_event(session, calendar, a.user, title="One-shot night")
    # The first session, an hour late: its own row, in the series' UID.
    await create_calendar_event(
        session,
        calendar,
        a.user,
        title="Session 13 (late)",
        start_at=session_start + timedelta(hours=1),
        end_at=session_start + timedelta(hours=4),
        series_id=recurring_event.id,
        original_start=session_start,
    )

    body = _assert_export(
        await _export(client, a, "calendar", format="ics"),
        "ics",
        disposition=('filename="raid_nights-',),
        present=(
            "SUMMARY:Session 13",
            "DTSTART;TZID=Etc/GMT-2:20261005T003000",
            "RRULE:FREQ=WEEKLY;BYDAY=MO,WE",
            "DTSTART;VALUE=DATE:20261012",
            "DTEND;VALUE=DATE:20261013",
            "RRULE:FREQ=MONTHLY;UNTIL=20261214;BYDAY=2MO",
            "EXDATE;VALUE=DATE:20261109",
            "LOCATION:Roll20",
            "RECURRENCE-ID:20261004T223000Z",
        ),
    )
    assert body.count("BEGIN:VEVENT") == 4
    assert body.count(f"UID:event-{recurring_event.id}@initiative") == 2
    imported, errors, _ = ical_service.build_calendar_events(
        body, calendar.id, a.guild.id, tz="Europe/Berlin"
    )
    assert errors == []
    by_title = {event.title: event for event in imported}
    picked = by_title["Session 13"]
    assert (picked.start_at, picked.recurrence, picked.recurrence_shift) == (
        session_start,
        weekly,
        1440,
    )
    late = by_title["Session 13 (late)"]
    # It came without the series' description and place, so those are its own.
    assert (late.series, late.original_start, late.overridden_fields) == (
        picked,
        session_start,
        ["all_day", "description", "end_at", "location", "start_at", "title"],
    )
    meeting = by_title["Guild meeting"]
    assert (meeting.start_at, meeting.end_at, meeting.recurrence) == (
        datetime(2026, 10, 12, tzinfo=UTC),
        datetime(2026, 10, 12, 23, 59, 59, tzinfo=UTC),
        monthly,
    )
    # Another app's file: a rule in its own zone comes into UTC terms, a
    # floating time is read in the importer's zone, and a rule an event can't
    # repeat by leaves the event without its repeat.
    foreign, errors, _ = ical_service.build_calendar_events(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
        "BEGIN:VEVENT\r\nSUMMARY:Standup\r\n"
        "DTSTART;TZID=Europe/Berlin:20261005T003000\r\n"
        "RRULE:FREQ=WEEKLY;BYDAY=MO\r\nEND:VEVENT\r\n"
        "BEGIN:VEVENT\r\nSUMMARY:Month end\r\nDTSTART:20261031T090000\r\n"
        "RRULE:FREQ=MONTHLY;BYMONTHDAY=-1\r\nEND:VEVENT\r\n"
        "BEGIN:VEVENT\r\nSUMMARY:Ticker\r\nDTSTART:20261005T090000Z\r\n"
        "RRULE:FREQ=MINUTELY\r\nEND:VEVENT\r\n"
        "END:VCALENDAR\r\n",
        calendar.id,
        a.guild.id,
        tz="America/New_York",
    )
    assert errors == []
    assert {
        e.title: (e.start_at, e.recurrence, e.recurrence_shift) for e in foreign
    } == {
        "Standup": (session_start, "RRULE:FREQ=WEEKLY;BYDAY=MO", 1440),
        "Month end": (
            datetime(2026, 10, 31, 13, 0, tzinfo=UTC),
            "RRULE:FREQ=MONTHLY;BYMONTHDAY=-1",
            0,
        ),
        "Ticker": (datetime(2026, 10, 5, 9, 0, tzinfo=UTC), None, 0),
    }

    js = await _export(client, a, "calendar", format="json")
    envelope = json.loads(_assert_export(js, "json"))
    assert envelope["type"] == "initiative-calendar"
    assert envelope["schema_version"] == 1
    assert envelope["name"] == "Raid Nights"
    titles = {e["title"] for e in envelope["events"]}
    assert titles == {
        "Session 13",
        "Session 13 (late)",
        "Guild meeting",
        "One-shot night",
    }
    recurring = next(e for e in envelope["events"] if e["title"] == "Session 13")
    late = next(e for e in envelope["events"] if e["title"] == "Session 13 (late)")
    # The late one names its series the way the series answers to.
    assert (late["series_ref"], late["original_start"]) == (
        recurring["external_ref"],
        session_start.isoformat(),
    )
    assert recurring["recurrence"] == weekly
    assert recurring["description"] == "Return to the castle"
    # Custom properties ride flat and by NAME (project-envelope encoding).
    assert recurring["properties"] == [
        {"property_name": "Table", "property_type": "text", "value_text": "Table 3"}
    ]


async def test_calendar_export_applies_calendar_sharing(
    client: AsyncClient, acting_user, session
):
    """Calendar sharing holds for exports: export-all carries the calendars the
    exporter may export — the ones they own — and leaves out one they can only
    read as well as one not shared with them at all. Asking for either by id
    is refused, while a guild admin still reaches them by explicit selection.
    The events export takes read access instead, so it carries the readable
    calendar too, and still nothing unshared."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    await _events_enabled(session, a.initiative)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    own_cal = await create_calendar(session, a.initiative, b.user, name="Theirs")
    read_cal = await create_calendar(session, a.initiative, a.user, name="Readable")
    secret_cal = await create_calendar(session, a.initiative, a.user, name="Secret")
    await create_calendar_event(session, own_cal, b.user, title="Their session")
    readable = await create_calendar_event(session, read_cal, a.user, title="Read only")
    secret = await create_calendar_event(session, secret_cal, a.user, title="Hidden")
    # Strip every grant except the creator's own — b can no longer see it.
    # (is_distinct_from: role grants carry a NULL user_id, which a plain
    # ``!=`` would silently skip.)
    await session.exec(
        sa_delete(ResourceGrant).where(
            ResourceGrant.resource_type == "calendar",
            ResourceGrant.resource_id == secret_cal.id,
            ResourceGrant.user_id.is_distinct_from(a.user.id),
        )
    )
    await session.commit()
    assert secret.id

    resp = await _export(client, a, "calendar", headers=b.headers, format="json")
    envelope = json.loads(_assert_export(resp, "json"))
    assert envelope["name"] == "Theirs"
    assert {e["title"] for e in envelope["events"]} == {"Their session"}

    # Explicitly requesting one they may not export is refused outright.
    for calendar in (read_cal, secret_cal):
        denied = await _export(
            client,
            a,
            "calendar",
            headers=b.headers,
            format="ics",
            ids=[calendar.id],
        )
        assert denied.status_code == 403, calendar.name
    # A filter narrows a selection after it is authorized, never instead of it.
    filtered = await _export(
        client,
        a,
        "calendar",
        headers=b.headers,
        format="ics",
        ids=[own_cal.id, secret_cal.id],
        filters=json.dumps({"archived": False}),
    )
    assert filtered.status_code == 403

    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    admin_resp = await _export(
        client,
        a,
        "calendar",
        headers=admin.headers,
        format="json",
        ids=[secret_cal.id],
    )
    admin_env = json.loads(_assert_export(admin_resp, "json"))
    assert {e["title"] for e in admin_env["events"]} == {"Hidden"}

    # The events export is a formatted read: what b can see, and nothing more.
    body = _assert_export(
        await _export(client, a, "events", headers=b.headers, format="ics"),
        "ics",
        disposition=('filename="events.ics"',),
        present=("SUMMARY:Their session", "SUMMARY:Read only"),
        absent=("SUMMARY:Hidden",),
    )
    assert body.count("BEGIN:VEVENT") == 2
    named = await _export(
        client, a, "events", headers=b.headers, calendar_ids=[secret_cal.id]
    )
    assert _assert_export(named, "ics").count("BEGIN:VEVENT") == 0
    left_out = await _export(
        client, a, "events", headers=b.headers, exclude_calendar_ids=[read_cal.id]
    )
    assert "SUMMARY:Read only" not in _assert_export(left_out, "ics")
    # Part of a calendar that stays, it stays with it.
    await create_relationship(
        session,
        a.guild,
        source=("calendar_event", readable.id),
        target=("calendar", own_cal.id),
        relationship_type=RelationshipType.part_of,
    )
    kept = await _export(
        client, a, "events", headers=b.headers, exclude_calendar_ids=[read_cal.id]
    )
    assert "SUMMARY:Read only" in _assert_export(kept, "ics")


#: July to September 2026, as the wizard and the calendar page send a range.
_SUMMER = {
    "start_after": "2026-07-01T00:00:00+00:00",
    "start_before": "2026-09-30T23:59:59+00:00",
}


async def test_calendar_export_narrows_by_initiative_and_date_range(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """A calendar export narrows to one initiative, and to the events starting
    in a date range: a repeating one whole, with an occurrence moved out of the
    range, counted as what it carries. The calendar page's events export takes
    the same range."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    await _events_enabled(session, a.initiative)
    other = await create_initiative(
        session, a.guild, a.user, name="Side quests", tools={Tool.calendar: True}
    )
    main_cal = await create_calendar(session, a.initiative, a.user, name="Main Cal")
    side_cal = await create_calendar(session, other, a.user, name="Side Cal")
    await create_calendar_event(session, main_cal, a.user, title="Main event")
    await create_calendar_event(session, side_cal, a.user, title="Side event")

    resp = await _export(
        client, a, "calendar", format="json", initiative_id=a.initiative.id
    )
    envelope = json.loads(_assert_export(resp, "json"))
    assert envelope["name"] == "Main Cal"
    assert {e["title"] for e in envelope["events"]} == {"Main event"}

    def at(month: int, day: int = 10) -> dict:
        start = datetime(2026, month, day, 18, tzinfo=UTC)
        return {"start_at": start, "end_at": start + timedelta(hours=2)}

    await create_calendar_event(session, side_cal, a.user, title="Spring", **at(3))
    await create_calendar_event(session, side_cal, a.user, title="Summer", **at(7))
    weekly = await create_calendar_event(
        session,
        side_cal,
        a.user,
        title="Weekly",
        recurrence="RRULE:FREQ=WEEKLY",
        **at(6, 1),
    )
    await create_calendar_event(
        session,
        side_cal,
        a.user,
        title="Weekly, moved",
        series_id=weekly.id,
        original_start=at(6, 8)["start_at"],
        **at(12),
    )
    in_range = {"Summer", "Weekly", "Weekly, moved"}
    # Counted as the range leaves it, it is small enough to hand back inline.
    monkeypatch.setattr(export_limits, "EXPORT_INLINE_MAX_ROWS", len(in_range))
    resp = await _export(
        client,
        a,
        "calendar",
        format="json",
        ids=[side_cal.id],
        filters=json.dumps({"events": _SUMMER}),
    )
    envelope = json.loads(_assert_export(resp, "json"))
    assert {e["title"] for e in envelope["events"]} == in_range
    events = _assert_export(
        await _export(client, a, "events", calendar_ids=[side_cal.id], **_SUMMER),
        "ics",
        absent=("SUMMARY:Spring",),
    )
    assert events.count("BEGIN:VEVENT") == len(in_range)


# ---------------------------------------------------------------------------
# Aggregate exports: initiative & guild backup/report (the wizard backend)
# ---------------------------------------------------------------------------


async def _all_tools_enabled(session, initiative):
    """Every non-core tool is off by default — flip each initiative master
    switch so the aggregate enumeration includes them.

    Derived from the enum rather than listed, so a new tool is switched on
    here the day it exists instead of quietly sitting out the backup tests."""
    await switch_tools(session, initiative, dict.fromkeys(Tool, True))


async def _populate_initiative(session, a, initiative):
    """One entity per tool inside the given initiative."""
    await _all_tools_enabled(session, initiative)
    project = await create_project(session, initiative, a.user, name="Main Arc")
    await create_task(session, project, title="Fell the tower")
    await create_file(session, initiative, a.user, name="Campaign Notes")
    calendar = await create_calendar(session, initiative, a.user, name="Raid Nights")
    await create_calendar_event(session, calendar, a.user, title="Session Zero")
    await create_post(session, initiative, a.user, name="Session moved")


# Selectors the aggregate export refuses to guess at, and the code each one
# comes back with. Truthy-but-not-boolean include values ("yes") are rejected
# rather than read as true.
_INVALID_SELECTORS: list[tuple[dict[str, Any], str]] = [
    ({"include": "not json"}, "EXPORT_INVALID_PARAMS"),
    (
        {"mode": "report", "formats": '{"calendar": "wav"}'},
        "EXPORT_INVALID_FORMAT",
    ),
    (
        {"mode": "report", "formats": '{"file": {"lexical": "xlsx"}}'},
        "EXPORT_INVALID_FORMAT",
    ),
    ({"include": '{"wands": true}'}, "EXPORT_INVALID_PARAMS"),
    ({"include": '{"project": "yes"}'}, "EXPORT_INVALID_PARAMS"),
    ({"filters": '{"wands": {}}'}, "EXPORT_INVALID_PARAMS"),
    # Paging is the export's own business, not a filter.
    ({"filters": '{"wiki": {"page": 2}}'}, "EXPORT_INVALID_PARAMS"),
    (
        {"filters": '{"calendar": {"events": {"start_after": "soon"}}}'},
        "EXPORT_INVALID_PARAMS",
    ),
    (
        {"filters": '{"project": {"tasks": {"conditions": "[{]"}}}'},
        "EXPORT_INVALID_PARAMS",
    ),
    # More property filters than the task list compiles.
    (
        {
            "filters": json.dumps(
                {
                    "project": {
                        "tasks": {
                            "conditions": json.dumps(
                                [
                                    {
                                        "field": "property_values",
                                        "op": "eq",
                                        "value": {"property_id": i, "value": "x"},
                                    }
                                    for i in range(6)
                                ]
                            )
                        }
                    }
                }
            )
        },
        "EXPORT_INVALID_PARAMS",
    ),
]


async def test_an_initiative_backup_is_one_importable_zip(
    client: AsyncClient, acting_user, session, monkeypatch, role_session
):
    """The aggregate export refuses selectors it would have to guess at, and an
    initiative the caller can't reach is indistinguishable from absent.
    À-la-carte report: one job, one zip, each tool in its chosen format — a
    PDF beside a CSV beside an ICS — and no manifest/assets. A backup is one
    importable zip: per-tool JSON envelopes in per-tool folders under the
    initiative's own directory, indexed by a manifest whose entries match the
    archive exactly, beside the tag vocabulary its content uses; the
    community's roster, configuration and installed plug-ins belong to the
    community-scoped export. Rows not shared with the exporter are simply
    ABSENT — not listed under ``skipped`` either. The initiative's roles and
    members travel by name, or a restored initiative is a pile of work with
    nobody in it; property definitions travel whole, or a select arrives
    holding only the options somebody happened to use; and assignees and
    people a property names are among its people, whom the restore asks about
    before it writes anything. Where the operator has turned it on and the
    object store can sign a URL, the download redirects to it — only after
    the RLS-gated job lookup passed."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    await _populate_initiative(session, a, a.initiative)
    other = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await create_file(session, a.initiative, other.user, name="Their Secret")
    await create_file(session, a.initiative, a.user, name="My Notes")
    await create_tag(session, a.guild, name="npc")

    for params, detail in _INVALID_SELECTORS:
        resp = await _export(
            client, a, "initiative", initiative_id=a.initiative.id, **params
        )
        assert resp.status_code == 400, params
        assert resp.json()["code"] == detail, params
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    hidden = await _export(
        client, a, "initiative", headers=outsider.headers, initiative_id=a.initiative.id
    )
    assert hidden.status_code == 404

    resp = await _export(
        client,
        a,
        "initiative",
        initiative_id=a.initiative.id,
        mode="report",
        formats=json.dumps(
            {
                "project": "pdf",
                "calendar": "ics",
                "file": {"lexical": "md"},
            }
        ),
    )
    archive = await _rendered_zip(client, a, monkeypatch, role_session, resp)
    names = archive.namelist()
    assert "manifest.json" not in names
    assert {n.rsplit(".", 1)[-1] for n in names} == {"pdf", "ics", "md"}
    for name in names:
        if name.endswith(".pdf"):
            assert archive.read(name).startswith(b"%PDF"), name
        if name.endswith(".ics"):
            assert archive.read(name).startswith(b"BEGIN:VCALENDAR"), name
    (plan,) = [name for name in names if name.endswith("main_arc.pdf")]
    pages = PdfReader(io.BytesIO(archive.read(plan))).pages
    assert _pdf_has("".join(page.extract_text() for page in pages), "Fell the tower")
    assert any(
        "Campaign Notes" in archive.read(n).decode("utf-8")
        for n in names
        if n.endswith(".md")
    )

    resp = await _export(client, a, "initiative", initiative_id=a.initiative.id)
    archive = await _rendered_zip(client, a, monkeypatch, role_session, resp)
    names = set(archive.namelist())
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["type"] == "initiative-backup"
    assert manifest["schema_version"] == 2
    assert manifest["guild"]["id"] == a.guild.id
    assert [i["id"] for i in manifest["initiatives"]] == [a.initiative.id]
    # Every tool is on, and one holding nothing is in the backup whether or not
    # anybody has written in it yet.
    assert manifest["initiatives"][0]["tools"] == {
        tool.value: "included" for tool in Tool
    }
    # Every file in the archive is accounted for by the manifest, and vice
    # versa: tool envelopes and the initiative's own shape as entries, the
    # community's own files as guild_sections.
    entry_paths = {e["path"] for e in manifest["entries"]}
    section_paths = {s["path"] for s in manifest["guild_sections"]}
    assert entry_paths | section_paths == names - {"manifest.json"}
    assert manifest["assets"] == [] and manifest["skipped"] == []
    assert "guild/tags.json" in names
    assert "guild/members.json" not in names
    assert "guild/settings.json" not in names
    assert not [name for name in names if name.endswith("/install.json")]

    folder = next(n for n in names if n.startswith("initiatives/")).split("/")[1]
    assert folder.startswith(f"{a.initiative.id}-")
    entries = {(e["type"], e["title"]): e for e in manifest["entries"]}
    assert {kind for kind, _ in entries} == {
        "initiative-project",
        "initiative-file",
        "initiative-calendar",
        "initiative-post",
        # The initiative's own shape rides as an entry too: it is applied by
        # the same loop, ahead of the content that refers to it.
        "initiative-structure",
        # And what its items carry beyond their envelopes: who they are shared
        # with, and their history, threads and edges, applied after them.
        "initiative-sharing",
        "initiative-activity",
    }
    titles = {title for _, title in entries}
    assert {"My Notes", a.project.name} <= titles
    assert "Their Secret" not in titles
    assert "Their Secret" not in json.dumps(manifest)

    # Spot-check envelopes round-trip through the archive paths.
    def envelope(kind: str, title: str) -> dict:
        return json.loads(archive.read(entries[kind, title]["path"]))

    project_env = envelope("initiative-project", "Main Arc")
    assert project_env["type"] == "initiative-project"
    assert project_env["project"]["name"] == "Main Arc"
    assert [t["title"] for t in project_env["tasks"]] == ["Fell the tower"]
    doc_env = envelope("initiative-file", "Campaign Notes")
    assert doc_env["type"] == "initiative-file"
    assert doc_env["name"] == "Campaign Notes"
    calendar_path = entries["initiative-calendar", "Raid Nights"]["path"]
    assert calendar_path.endswith(".initiative-calendar.json")
    assert "/calendars/" in calendar_path
    calendar_env = envelope("initiative-calendar", "Raid Nights")
    assert [e["title"] for e in calendar_env["events"]] == ["Session Zero"]

    (structure_path,) = [
        e["path"] for e in manifest["entries"] if e["type"] == "initiative-structure"
    ]
    structure = json.loads(archive.read(structure_path))
    assert structure["type"] == "initiative-structure"
    assert structure["initiative_id"] == a.initiative.id
    assert a.user.id in {m["user_id"] for m in structure["members"]}
    assert [m["name"] for m in structure["members"] if m["user_id"] == a.user.id] == [
        None
    ]
    role_names = {r["name"] for r in structure["roles"]}
    assert role_names
    assert {m["role"] for m in structure["members"]} <= role_names | {None}

    await create_tag(
        session,
        a.guild,
        initiative=a.initiative,
        name="Region",
        type=PropertyType.select,
        options=[
            {"value": "n", "label": "North", "color": "#112233"},
            {"value": "s", "label": "South", "color": "#445566"},
        ],
    )
    task = await create_task(
        session, a.project, title="Carry the torch", assignees=[a.user]
    )
    reporter = await create_tag(
        session,
        a.guild,
        initiative=a.initiative,
        name="Reporter",
        type=PropertyType.user_reference,
    )
    await assign_tag(session, task, reporter, commit=True, value_user_id=other.user.id)
    resp = await _export(client, a, "initiative", initiative_id=a.initiative.id)
    archive = await _rendered_zip(client, a, monkeypatch, role_session, resp)
    manifest = json.loads(archive.read("manifest.json"))
    path = next(
        e["path"] for e in manifest["entries"] if e["type"] == "initiative-properties"
    )
    region = next(
        p for p in json.loads(archive.read(path))["properties"] if p["name"] == "Region"
    )
    assert region["type"] == PropertyType.select.value
    assert [o["label"] for o in region["options"]] == ["North", "South"]
    people = manifest["people"]
    assert {
        "handle": handle_of(a.user),
        "name": None,
        "comment_count": 0,
    } in people
    assert handle_of(other.user) in [p["handle"] for p in people]

    job_id = resp.json()["id"]
    import app.api.v1.tenant_endpoints.exports as exports_module

    real_storage = exports_module.get_guild_storage

    class Signing:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def presign_get(self, key, *, ttl, filename=None):
            return f"https://objects.example/{key}?sig=x"

    monkeypatch.setattr(
        exports_module, "get_guild_storage", lambda gid: Signing(real_storage(gid))
    )

    async def download() -> Response:
        return await client.get(
            a.g(f"/exports/jobs/{job_id}/download"),
            headers=a.headers,
            follow_redirects=False,
        )

    # Opt-in: a deployment that has not allowed this app's origin on its
    # bucket keeps the proxied response.
    monkeypatch.setattr(settings, "EXPORT_PRESIGNED_DOWNLOADS", False)
    proxied = await download()
    assert proxied.status_code == 200
    assert proxied.headers["content-type"] == "application/zip"
    monkeypatch.setattr(settings, "EXPORT_PRESIGNED_DOWNLOADS", True)
    dl = await download()
    assert dl.status_code == 307
    assert dl.headers["location"].startswith("https://objects.example/")


async def test_initiative_backup_includes_read_only_projects(
    client: AsyncClient, acting_user, session, monkeypatch, role_session
):
    """An initiative's export is for those who manage it, as its settings page
    is. Within it, the aggregate-export relaxation: a project the exporter can
    only READ is still in their backup (standalone per-project export would
    403)."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    exporter, member = [
        await acting_user(
            guild_role=CommunityRole.member,
            guild=owner.guild,
            initiative=owner.initiative,
            initiative_role=role,
        )
        for role in ("project_manager", "member")
    ]
    theirs = await create_project(session, owner.initiative, owner.user, name="Theirs")
    await create_resource_grant(session, theirs, user=exporter.user)

    refused = await _export(
        client, member, "initiative", initiative_id=owner.initiative.id
    )
    assert refused.json()["code"] == "INITIATIVE_MANAGER_REQUIRED", refused.text
    # Standalone export of the same project: still write-gated.
    denied = await _export(client, exporter, "project", ids=[theirs.id], format="json")
    assert denied.status_code == 403

    resp = await _export(
        client, exporter, "initiative", initiative_id=owner.initiative.id
    )
    archive = await _rendered_zip(client, exporter, monkeypatch, role_session, resp)
    manifest = json.loads(archive.read("manifest.json"))
    project_entries = [e for e in manifest["entries"] if e["tool"] == "project"]
    assert {e["title"] for e in project_entries} == {"Theirs"}

    # No longer managing it, the exporter is not served the file either.
    roles = await client.get(
        owner.g(f"/initiatives/{owner.initiative.id}/roles"), headers=owner.headers
    )
    member_role = next(r["id"] for r in roles.json()["items"] if r["name"] == "member")
    demoted = await client.patch(
        owner.g(f"/initiatives/{owner.initiative.id}/members/{exporter.user.id}"),
        headers=owner.headers,
        json={"role_id": member_role},
    )
    assert demoted.status_code == 200, demoted.text
    dl = await client.get(
        exporter.g(f"/exports/jobs/{resp.json()['id']}/download"),
        headers=exporter.headers,
    )
    assert dl.json()["code"] == "INITIATIVE_MANAGER_REQUIRED", dl.text


async def test_backup_uploads_toggle_and_asset_bundling(
    client: AsyncClient, acting_user, session, monkeypatch, role_session
):
    """include_uploads=true bundles the uploaded file's blob AND native docs'
    embedded images under assets/ (embedded ones at their real stored size,
    from their uploads row); =false records the file doc under ``skipped``
    with reason uploads_excluded instead of silently dropping it."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    payload = b"%PDF-handout-bytes"
    file_doc = await _uploaded_file(
        session,
        a,
        name="Player Handout",
        key="handout-xyz.pdf",
        filename="Player Handout.pdf",
        payload=payload,
        content_type="application/pdf",
    )
    image_bytes = b"embedded-image-bytes"
    get_guild_storage(a.guild.id).write(
        "inline-img.png", image_bytes, content_type="image/png"
    )
    await create_upload(
        session,
        a.guild,
        a.user,
        filename="inline-img.png",
        size_bytes=len(image_bytes),
        content_type="image/png",
    )
    await _image_file(session, a, name="Illustrated Notes", key="inline-img.png")

    with_uploads = await _export(
        client, a, "initiative", initiative_id=a.initiative.id, include_uploads=True
    )
    archive = await _rendered_zip(client, a, monkeypatch, role_session, with_uploads)
    assert archive.read("assets/handout-xyz.pdf") == payload
    assert archive.read("assets/inline-img.png") == image_bytes
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["include_uploads"] is True
    assets = {rec["storage_key"]: rec for rec in manifest["assets"]}
    handout = assets["handout-xyz.pdf"]
    assert handout["path"] == "assets/handout-xyz.pdf"
    assert handout["original_filename"] == "Player Handout.pdf"
    assert handout["size_bytes"] == len(payload)
    inline = assets["inline-img.png"]
    assert inline["size_bytes"] == len(image_bytes)  # real size, not 0
    assert inline["content_type"] == "image/png"
    assert inline["referenced_by"] == [
        next(
            e["path"] for e in manifest["entries"] if e["title"] == "Illustrated Notes"
        )
    ]
    (entry,) = [e for e in manifest["entries"] if e["type"] == "file"]
    assert entry["entity_id"] == file_doc.id
    assert entry["asset"] == "assets/handout-xyz.pdf"

    without = await _export(
        client, a, "initiative", initiative_id=a.initiative.id, include_uploads=False
    )
    archive2 = await _rendered_zip(client, a, monkeypatch, role_session, without)
    names = set(archive2.namelist())
    assert not any(n.startswith("assets/") for n in names)
    manifest2 = json.loads(archive2.read("manifest.json"))
    assert manifest2["include_uploads"] is False
    assert manifest2["assets"] == []
    (skip,) = manifest2["skipped"]
    assert skip["entity_id"] == file_doc.id
    assert skip["reason"] == "uploads_excluded"
    assert not any(e["type"] == "file" for e in manifest2["entries"])


async def test_the_backup_upload_byte_cap_holds_at_build_and_at_request(
    client: AsyncClient, acting_user, session, monkeypatch, role_session
):
    """Embedded document images aren't visible to the pre-flight count (it
    only sizes uploaded files), so the cap catches them at build time: the
    job fails closed instead of assembling an over-cap archive. An uploaded
    file over the cap rejects the backup at request time, before a job row
    exists; excluding uploads lifts the cap, the file skipped, not shipped."""
    monkeypatch.setattr(export_limits, "EXPORT_MAX_BACKUP_UPLOAD_BYTES", 4)
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    await create_upload(
        session, a.guild, a.user, filename="huge.png", size_bytes=1_000_000
    )
    await _image_file(session, a, name="Illustrated", key="huge.png")
    resp = await _export(client, a, "initiative", initiative_id=a.initiative.id)
    assert resp.status_code == 202  # pre-flight can't see embedded bytes
    job_id = resp.json()["id"]
    await _run_worker()
    body = await _job(client, a, job_id)
    assert body["status"] == DataJobStatus.failed.value
    assert body["error"] == "EXPORT_TOO_LARGE"

    await _uploaded_file(
        session,
        a,
        name="Big Map",
        key="big-map.png",
        filename="big-map.png",
        size=1_000_000,
    )
    resp = await _export(client, a, "initiative", initiative_id=a.initiative.id)
    assert resp.status_code == 400
    assert resp.json()["code"] == "EXPORT_TOO_LARGE"
    ok = await _export(
        client, a, "initiative", initiative_id=a.initiative.id, include_uploads=False
    )
    assert ok.status_code == 202


async def test_estimate_reports_counts_uploads_and_ceilings(
    client: AsyncClient, acting_user, session
):
    """The wizard's pre-flight numbers — and the route stays reachable (a
    parametric /{job_id} route declared first would 422 on 'estimate')."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    await _populate_initiative(session, a, a.initiative)
    payload = b"12345678"
    await _uploaded_file(
        session,
        a,
        name="Attached file",
        key="est-blob.bin",
        filename="est-blob.bin",
        payload=payload,
    )

    resp = await _export(
        client, a, "estimate", scope="initiative", initiative_id=a.initiative.id
    )
    assert resp.status_code == 200
    body = resp.json()
    counts = {tool: t["count"] for tool, t in body["tools"].items()}
    # Every tool is on; the ones nobody has made anything in count none.
    assert counts == {tool.value: 0 for tool in Tool} | {
        "project": 2,  # the actor fixture's project + Main Arc
        "file": 2,  # Campaign Notes + the file doc
        "calendar": 1,
        "post": 1,
    }
    assert not any(t["disabled"] for t in body["tools"].values())
    assert body["uploads_count"] == 1
    assert body["uploads_bytes"] == len(payload)
    assert body["uploads_approximate"] is True
    # entities (6) + tasks (1) + uploads MiB (0)
    assert body["estimated_rows"] == 7
    assert body["max_rows"] == export_limits.EXPORT_MAX_BACKUP_ROWS
    assert body["max_upload_bytes"] == export_limits.EXPORT_MAX_BACKUP_UPLOAD_BYTES

    without_uploads = await _export(
        client,
        a,
        "estimate",
        scope="initiative",
        initiative_id=a.initiative.id,
        include_uploads=False,
    )
    assert without_uploads.json()["uploads_bytes"] == 0


async def test_backup_filters_narrow_each_tool_and_are_not_kept(
    client: AsyncClient, acting_user, session, monkeypatch, role_session
):
    """Each tool's filters are its list's: a tag keeps the wikis
    carrying it, archived ones too unless the archive is asked about, templates
    too unless templates are asked about, a calendar keeps the events in its
    range, and a project the tasks its task list would show. The estimate
    counts what the filters leave, and the finished job keeps no filters."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    await enable_all_tools(session, a.initiative)
    tag = await create_tag(session, a.guild, name="raid")
    tagged = await create_wiki(session, a.initiative, a.user, name="Tagged")
    shelved = await create_wiki(
        session,
        a.initiative,
        a.user,
        name="Shelved",
        archived_at=datetime.now(UTC),
    )
    await create_wiki(session, a.initiative, a.user, name="Plain")
    for wiki in (tagged, shelved):
        await assign_tag(session, wiki, tag)
    calendar = await create_calendar(session, a.initiative, a.user, name="Raids")
    for title, month in (("Spring", 3), ("Summer", 7)):
        start = datetime(2026, month, 10, 18, tzinfo=UTC)
        await create_calendar_event(
            session, calendar, a.user, title=title, start_at=start, end_at=start
        )

    blueprint = await create_project(
        session, a.initiative, a.user, name="Blueprint", is_template=True
    )
    await create_task(session, blueprint, title="Template step")
    open_task = await create_task(session, a.project, title="Open")
    shipped = await create_task(
        session, a.project, title="Shipped", status_category=TaskStatusCategory.done
    )
    await create_task(
        session, a.project, title="Put away", archived_at=datetime.now(UTC)
    )
    await create_relationship(
        session,
        a.guild,
        source=(SearchEntityType.task, open_task.id),
        target=(SearchEntityType.task, shipped.id),
        relationship_type=RelationshipType.depends_on,
    )
    open_tasks = {
        "tasks": {
            "conditions": json.dumps(
                [{"field": "status_category", "op": "in_", "value": ["todo"]}]
            )
        }
    }

    def filters(**group: Any) -> str:
        return json.dumps(
            {
                "wiki": {"tag_ids": [tag.id], **group},
                "calendar": {"events": _SUMMER},
                "project": {"archived": False, **open_tasks},
            }
        )

    async def groups(**group: Any) -> int:
        resp = await _export(
            client,
            a,
            "estimate",
            scope="initiative",
            initiative_id=a.initiative.id,
            filters=filters(**group),
        )
        assert resp.status_code == 200, resp.text
        return resp.json()["tools"]["wiki"]["count"]

    assert (await groups(), await groups(archived=False)) == (2, 1)

    resp = await _export(
        client, a, "initiative", initiative_id=a.initiative.id, filters=filters()
    )
    archive = await _rendered_zip(client, a, monkeypatch, role_session, resp)
    manifest = json.loads(archive.read("manifest.json"))

    def envelopes(kind: str) -> list[dict]:
        return [
            json.loads(archive.read(e["path"]))
            for e in manifest["entries"]
            if e["type"] == kind
        ]

    assert {g["name"] for g in envelopes("initiative-wiki")} == {
        "Tagged",
        "Shelved",
    }
    [raids] = envelopes("initiative-calendar")
    assert [e["title"] for e in raids["events"]] == ["Summer"]
    projects = {p["project"]["name"]: p for p in envelopes("initiative-project")}
    assert set(projects) == {a.project.name, "Blueprint"}
    assert [t["title"] for t in projects[a.project.name]["tasks"]] == ["Open"]
    assert "filters" not in (await _job(client, a, resp.json()["id"]))["params"]

    # A project's own export takes the same task filter, read by the rule for
    # that project: a guild admin with no grant on it gets the same tasks. A
    # link to a task the filter left out has nothing to land on, so it goes.
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    # Counted as the filters leave it — the template set aside, one open task —
    # it is handed back inline.
    monkeypatch.setattr(export_limits, "EXPORT_INLINE_MAX_ROWS", 1)
    own = await _export(
        client,
        a,
        "project",
        headers=admin.headers,
        ids=[a.project.id, blueprint.id],
        format="json",
        filters=json.dumps({"is_template": False, **open_tasks}),
    )
    [kept] = json.loads(_assert_export(own, "json"))["tasks"]
    assert (kept["title"], kept["links"]) == ("Open", [])
    monkeypatch.setattr(export_limits, "EXPORT_INLINE_MAX_ROWS", 200)
    # A report shows what its filter asks for, archived tasks included, in
    # the order its sort asks for.
    report = _assert_export(
        await _export(
            client,
            a,
            "project",
            ids=[a.project.id],
            format="csv",
            filters=json.dumps(
                {
                    "tasks": {
                        "include_archived": True,
                        "sort": "-title",
                    }
                }
            ),
        ),
        "csv",
        present=("Open", "Shipped", "Put away"),
    )
    assert report.index("Shipped") < report.index("Put away") < report.index("Open")


async def test_empty_initiative_backup_is_manifest_only_zip(
    client: AsyncClient, acting_user, session, monkeypatch, role_session
):
    """Zero CONTENT still yields an importable zip, with switched-off tools
    marked disabled in the inventory and their rows left out.

    "Empty" is the content, not the initiative: it has roles and a creator
    from the moment it exists, so its ``structure.json`` rides along. An
    archive that dropped it would restore a pile of nothing with nobody in
    it."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await create_project(session, a.initiative, a.user, name="Switched off")
    # The factory switches every tool on; turn some off so the inventory has
    # deliberately disabled ones to report, one of them holding a project.
    await switch_tools(
        session,
        a.initiative,
        {Tool.wiki: False, Tool.calendar: False, Tool.project: False},
    )

    resp = await _export(client, a, "initiative", initiative_id=a.initiative.id)
    archive = await _rendered_zip(client, a, monkeypatch, role_session, resp)
    names = archive.namelist()
    assert "manifest.json" in names
    manifest = json.loads(archive.read("manifest.json"))
    # No CONTENT, so every entry is the initiative's own shape.
    assert {e["type"] for e in manifest["entries"]} == {"initiative-structure"}
    tools = manifest["initiatives"][0]["tools"]
    assert (tools["project"], tools["wiki"], tools["calendar"]) == ("disabled",) * 3
    assert tools["file"] == "included"


# ---------------------------------------------------------------------------
# The community's own export: the seat's, and what it carries
# ---------------------------------------------------------------------------


async def test_the_community_export_is_the_seats_and_waits_between_runs(
    client: AsyncClient, acting_user, session, monkeypatch, role_session, capfd
):
    """Running a community is an admin's job; taking every initiative it has
    in one file, or reading when it was last taken, is the seat's. An ordinary
    admin is refused, as a member is, and a refusal records no export.

    The status is what the community settings page asks before anybody opens
    the wizard, and the cooldown it counts down: a community's entire content
    is not a thing to re-read on a loop, and nobody should learn that a
    colleague already exported it by being refused. Only work that was really
    done counts against the wait — and a failure is still the thing the page
    has to report, or the next person tries the same export and it fails the
    same way."""
    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    capfd.readouterr()
    for caller in (admin, member):
        for source, params in (
            ("community", {}),
            ("estimate", {"scope": "community"}),
            ("community/status", {}),
        ):
            resp = await _export(
                client, caller, source, headers=caller.headers, **params
            )
            assert resp.status_code == 403, (caller.membership.role, source)
            assert resp.json()["code"] == "EXPORT_SUPERADMIN_REQUIRED"
    assert emitted(capfd, AuditEventType.GUILD_EXPORTED) == []

    quiet = await client.get(a.g("/exports/community/status"), headers=a.headers)
    assert quiet.status_code == 200, quiet.text
    body = quiet.json()
    assert body["latest"] is None
    assert body["latest_started_by"] is None
    assert body["next_available_at"] is None
    assert (
        body["cooldown_hours"]
        == PLATFORM_RULES["community_export_cooldown_hours"].default
    )

    # Over the download bound with nowhere to deliver it, the code names what
    # the operator can do about it.
    monkeypatch.setattr(settings, "EXPORT_MAX_DOWNLOAD_BYTES", 1)
    monkeypatch.setattr(settings, "EXPORT_DESTINATION_DIR", None)
    failed_id = (await _export(client, a, "community")).json()["id"]
    await _run_worker()
    assert (await _job(client, a, failed_id))["error"] == "EXPORT_DESTINATION_REQUIRED"
    body = (
        await client.get(a.g("/exports/community/status"), headers=a.headers)
    ).json()
    assert body["latest"]["id"] == failed_id
    assert body["latest"]["status"] == DataJobStatus.failed.value
    assert body["next_available_at"] is None

    started = await _export(client, a, "community")
    assert started.status_code == 202, started.text
    job_id = started.json()["id"]
    body = (
        await client.get(a.g("/exports/community/status"), headers=a.headers)
    ).json()
    assert body["latest"]["id"] == job_id
    assert body["latest"]["status"] == DataJobStatus.queued.value
    assert body["latest_started_by"] == f"{a.user.username}#{a.user.discriminator:04d}"
    # The countdown the page shows and the door the create route shuts are the
    # same number, read from the same job.
    created_at = datetime.fromisoformat(body["latest"]["created_at"])
    available_at = datetime.fromisoformat(body["next_available_at"])
    assert available_at == created_at + timedelta(
        hours=PLATFORM_RULES["community_export_cooldown_hours"].default
    )
    refused = await _export(client, a, "community")
    assert refused.status_code == 429
    assert refused.json()["code"] == "EXPORT_COOLDOWN_ACTIVE"
    left = (available_at - datetime.now(UTC)).total_seconds()
    assert abs(int(refused.headers["Retry-After"]) - left) <= 5
    # The wait is the community's: a second holder of the seat shares it.
    b = await acting_user(guild_role=CommunityRole.superadmin, guild=a.guild)
    assert (await _export(client, b, "community")).status_code == 429


async def test_a_community_backup_carries_the_community_and_every_initiative(
    client: AsyncClient, acting_user, session, monkeypatch, role_session, tmp_path
):
    """With the cooldown switched off, exports start back to back. A guild
    backup is the initiative backup repeated per initiative, in one zip — the
    builder re-validating the creator's access per chunk (the staleness rule
    for long builds) — and it covers the community, not only the work done
    inside it: its configuration, its tag vocabulary, its roster, its roles
    and who holds them, and the uploads nothing points at. One plug-in-derived
    dashboard does not fail it, and the archive states that it existed rather
    than quietly omitting it.

    Past the download bound the app neither holds the archive nor serves it:
    it goes to the operator's destination and the job says so, which the
    estimate tells the wizard beforehand. And if the seat is left between
    request and render, the worker's re-check fails the job instead of
    shipping a community dump to whoever used to hold it — stepping down to
    ordinary admin is enough."""
    from app.models.tenant.custom_role import CustomRole, CustomRoleMember

    await rules.put(session, "community_export_cooldown_hours", 0)
    await session.commit()
    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    await _populate_initiative(session, a, a.initiative)
    second = await create_initiative(session, a.guild, a.user, name="Second Front")
    await _populate_initiative(session, a, second)
    await create_tag(session, a.guild, name="worldbuilding", color="#ff0000")
    # The guests' requirement, which leaves the member exporting unasked.
    await create_guild_auth_policy(
        session, a.guild, guest=True, methods=[LoginMethod.sso]
    )
    orphan_key = "orphan-upload-xyz.bin"
    get_guild_storage(a.guild.id).write(orphan_key, b"orphan-bytes")
    await create_upload(
        session,
        a.guild,
        a.user,
        filename=orphan_key,
        size_bytes=len(b"orphan-bytes"),
        content_type="application/octet-stream",
    )
    mine = await create_dashboard(session, a.initiative, a.user, name="Mine")
    theirs = await create_dashboard(session, a.initiative, a.user, name="Theirs")
    theirs.listing_uid = "notbuiltin123"
    theirs.listing_version = "1.0.0"
    session.add(theirs)
    await session.commit()
    await route_session_to_guild(session, a.guild.id)
    doors = CustomRole(name="Doors", base_rung="member", surfaces=["invites"])
    session.add(doors)
    await session.flush()
    session.add(CustomRoleMember(user_id=member.user.id, role_id=doors.id))
    await session.commit()

    real_establish = api_deps.establish_guild_access
    calls = {"n": 0}

    async def counting_establish(*args, **kwargs):
        calls["n"] += 1
        return await real_establish(*args, **kwargs)

    monkeypatch.setattr(api_deps, "establish_guild_access", counting_establish)
    resp = await _export(client, a, "community", include_uploads=True)
    archive = await _rendered_zip(client, a, monkeypatch, role_session, resp)
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["type"] == "guild-backup"
    assert {i["name"] for i in manifest["initiatives"]} >= {
        a.initiative.name,
        "Second Front",
    }
    names = set(archive.namelist())
    folders = {n.split("/")[1] for n in names if n.startswith("initiatives/")}
    assert any(f.startswith(f"{a.initiative.id}-") for f in folders)
    assert any(f.startswith(f"{second.id}-") for f in folders)
    # Worker routing (1) + one forced refresh per initiative in the build.
    assert calls["n"] >= 1 + len(manifest["initiatives"])

    assert {"guild/settings.json", "guild/tags.json", "guild/members.json"} <= names
    assert {s["key"] for s in manifest["guild_sections"]} >= {
        "settings",
        "tags",
        "members",
    }
    assert archive.read(f"assets/{orphan_key}") == b"orphan-bytes"
    (role,) = json.loads(archive.read("guild/roles.json"))["roles"]
    assert (role["name"], role["base_rung"], role["surfaces"]) == (
        "Doors",
        "member",
        ["invites"],
    )
    assert len(role["holders"]) == 1
    settings_payload = json.loads(archive.read("guild/settings.json"))
    assert settings_payload["type"] == "guild-settings"
    assert settings_payload["name"] == a.guild.name
    assert settings_payload["guest_auth_policy"] == {
        "policy": "required",
        "provider_id": None,
        "require_methods": ["sso"],
    }
    assert settings_payload["auth_policy"]["policy"] == "open"
    tags = json.loads(archive.read("guild/tags.json"))["tags"]
    # The colour is the point: envelopes reference tags by name alone, so the
    # definition is what a round trip would otherwise lose.
    assert next(t for t in tags if t["name"] == "worldbuilding")["color"] == "#ff0000"
    members = json.loads(archive.read("guild/members.json"))["members"]
    assert a.user.id in {m["user_id"] for m in members}
    # Named the way the rest of the app names people: handles and display
    # names, the same shape a byline or a mention renders.
    assert all(m.get("handle") for m in members)
    assert not any("@" in json.dumps(m) for m in members)
    # A name is exported only where one was set, never the handle in its place.
    assert [m["name"] for m in members if m["user_id"] == a.user.id] == [None]
    # Whose personal API keys reach the community travels with each member.
    assert {m["api_keys_allowed"] for m in members} == {True}
    exported = {e["entity_id"] for e in manifest["entries"] if e["tool"] == "dashboard"}
    assert mine.id in exported
    assert theirs.id not in exported
    skipped = {
        s["entity_id"]: s["reason"]
        for s in manifest["skipped"]
        if s["tool"] == "dashboard"
    }
    assert skipped.get(theirs.id) == "third_party_plugin"

    destination = tmp_path / "delivered"
    estimate = await _export(client, a, "estimate", scope="community")
    assert estimate.status_code == 200, estimate.text
    assert estimate.json()["max_download_bytes"] == settings.EXPORT_MAX_DOWNLOAD_BYTES
    assert estimate.json()["delivery_available"] is False
    monkeypatch.setattr(settings, "EXPORT_DESTINATION_DIR", str(destination))
    estimate = await _export(client, a, "estimate", scope="community")
    assert estimate.json()["delivery_available"] is True
    monkeypatch.setattr(settings, "EXPORT_MAX_DOWNLOAD_BYTES", 1)
    resp = await _export(client, a, "community")
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["id"]
    await _run_worker()
    body = await _job(client, a, job_id)
    assert body["status"] == DataJobStatus.done.value, body.get("error")
    assert body["delivered"] is True
    # The path stays server-side; the client is told that it was delivered.
    assert "destination_ref" not in body
    # It lives under the operator's retention, so it carries no GC deadline.
    assert body["expires_at"] is None
    delivered = list((destination / f"guild_{a.guild.id}").iterdir())
    assert len(delivered) == 1 and delivered[0].suffix == ".zip"
    # Nothing to download, and the job says why rather than reading as unready.
    dl = await client.get(a.g(f"/exports/jobs/{job_id}/download"), headers=a.headers)
    assert dl.status_code == 409
    assert dl.json()["code"] == "EXPORT_DELIVERED"

    resp = await _export(client, a, "community")
    assert resp.status_code == 202
    job_id = resp.json()["id"]
    a.membership.role = CommunityRole.admin
    session.add(a.membership)
    await session.commit()
    await _run_worker()
    body = await _job(client, a, job_id)
    assert body["status"] == DataJobStatus.failed.value
    assert body["error"] == "EXPORT_SUPERADMIN_REQUIRED"
    dl = await client.get(a.g(f"/exports/jobs/{job_id}/download"), headers=a.headers)
    assert dl.status_code == 409


async def test_a_dashboard_exports_unless_a_third_party_plugin_made_it(
    client: AsyncClient, acting_user, session
):
    """A dashboard somebody built here is ordinary content. One from a
    third-party plug-in is refused: its definition belongs to its publisher,
    and the way to have it elsewhere is to install that plug-in there."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    dashboard = await create_dashboard(
        session, a.initiative, a.user, name="Campaign Health"
    )
    resp = await _export(client, a, "dashboard", ids=[dashboard.id])
    assert resp.status_code == 200, resp.text
    envelope = json.loads(resp.content)
    assert envelope["type"] == "initiative-dashboard"
    assert envelope["name"] == "Campaign Health"
    assert envelope["listing_uid"] is None
    assert "definition" in envelope

    dashboard.listing_uid = "notbuiltin123"
    dashboard.listing_version = "1.0.0"
    session.add(dashboard)
    await session.commit()
    resp = await _export(client, a, "dashboard", ids=[dashboard.id])
    assert resp.status_code == 400
    assert resp.json()["code"] == "EXPORT_THIRD_PARTY_PLUGIN"


async def test_a_tool_plugins_tool_exports_and_backs_up_from_its_declaration(
    client: AsyncClient, acting_user, session, monkeypatch, role_session
):
    """An installed tool plug-in's row exports from what the plug-in
    declared: as its envelope with its items under their key, and as a table
    of its items in the formats a tool with one item table offers, a mention
    in its text read as the person's name. An initiative's backup and report
    carry it beside the built-in tools."""
    import sqlalchemy as sa

    from app.db.plugin_tools import provisioned_tools
    from app.testing.tool_plugins import counters_tool_manifest, install_tool_plugin

    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    seat = await acting_user(guild=a.guild, guild_role=CommunityRole.superadmin)
    definition = counters_tool_manifest()
    definition["tool"]["items"][0]["fields"].append(
        {"key": "note", "name": {"en": "Note"}, "kind": "text"}
    )
    await install_tool_plugin(client, session, seat, definition=definition)
    tool = (await provisioned_tools(a.guild.id)).installed[0]
    (counters,) = tool.items
    await route_session_to_guild(session, a.guild.id)
    group_id = (
        await session.exec(
            sa.insert(tool.table)
            .values(
                initiative_id=a.initiative.id,
                name="Party Gold",
                description="Coins",
                created_by=a.user.id,
                created_by_kind="member",
            )
            .returning(tool.table.c.id)
        )
    ).scalar_one()
    for position, (name, count) in enumerate((("Gold", 12), ("Silver", 3.5))):
        await session.exec(
            sa.insert(counters).values(
                counter_group_id=group_id,
                name=name,
                count=count,
                note=f"For @[]({a.user.id})",
                view_mode="bar",
                position=position,
                created_by=a.user.id,
                created_by_kind="member",
            )
        )
    session.add(
        ResourceGrant(
            resource_type=tool.kind,
            resource_id=group_id,
            user_id=a.user.id,
            level=ResourceAccessLevel.owner,
            initiative_id=a.initiative.id,
        )
    )
    await session.commit()

    envelope = json.loads(
        _assert_export(
            await _export(client, a, tool.kind, ids=[group_id], format="json"),
            "json",
        )
    )
    assert envelope["type"] == f"initiative-{tool.kind}"
    assert envelope["name"] == "Party Gold"
    assert envelope["fields"] == {"description": "Coins"}
    assert [
        (c["name"], c["fields"]["count"], c["fields"]["step"])
        for c in envelope["items"]["counter"]
    ] == [
        ("Gold", 12, 1),
        ("Silver", 3.5, 1),
    ]
    table = _assert_export(
        await _export(client, a, tool.kind, ids=[group_id], format="csv"), "csv"
    )
    assert table.splitlines()[0].startswith("\ufeffCounter,Count,Min,Max")
    assert "Gold,12" in table and "Progress bar" in table
    # A mention reads as ``@Name``, as a task's description does.
    assert "For @" in table and "@[" not in table, table
    sheet = await _export(client, a, tool.kind, ids=[group_id], format="xlsx")
    assert sheet.status_code == 200, sheet.text
    resp = await _export(client, a, tool.kind, ids=[group_id], format="pdf")
    assert resp.status_code == 400, resp.text

    # Shared to read, a member is refused the export in its own words.
    reader = await acting_user(
        guild=a.guild, initiative=a.initiative, initiative_role="member"
    )
    session.add(
        ResourceGrant(
            resource_type=tool.kind,
            resource_id=group_id,
            user_id=reader.user.id,
            level=ResourceAccessLevel.read,
            initiative_id=a.initiative.id,
        )
    )
    await session.commit()
    resp = await _export(client, reader, tool.kind, ids=[group_id], format="json")
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "EXPORT_OWNER_REQUIRED"

    resp = await _export(client, a, "initiative", initiative_id=a.initiative.id)
    archive = await _rendered_zip(client, a, monkeypatch, role_session, resp)
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["initiatives"][0]["tools"][tool.kind] == "included"
    (entry,) = (e for e in manifest["entries"] if e["tool"] == tool.kind)
    assert entry["type"] == f"initiative-{tool.kind}"
    assert f"/{tool.kind}/" in entry["path"]
    carried = json.loads(archive.read(entry["path"]))
    assert carried["items"]["counter"][0]["name"] == "Gold"

    resp = await _export(
        client,
        a,
        "initiative",
        initiative_id=a.initiative.id,
        mode="report",
        formats=json.dumps({tool.kind: "csv"}),
    )
    archive = await _rendered_zip(client, a, monkeypatch, role_session, resp)
    (report,) = (n for n in archive.namelist() if f"/{tool.kind}/" in n)
    assert report.endswith(".csv")
    assert "Silver" in archive.read(report).decode()
