"""Backup jobs made by the shared service, with a bundle exported from a
factory-made community: dates move from an anchor, and an initiative keeps its
join policy and its pins."""

import json
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlmodel import select

from app.core.config import settings
from app.core.file_types import FileType
from app.core.tool_set import BUILTIN_TOOLS
from app.models.platform.guild import CommunityRole
from app.models.platform.user import User
from app.models.tenant.calendar import Calendar
from app.models.tenant.data_job import DataJob, DataJobStatus
from app.models.tenant.file import File
from app.models.tenant.initiative import Initiative, InitiativeJoinPolicy
from app.models.tenant.initiative_pin import InitiativePin
from app.models.tenant.project import Project
from app.models.tenant.property import PropertyDefinition, PropertyType, PropertyValue
from app.models.tenant.tag import Tag
from app.models.tenant.task import Task
from app.models.tenant.wiki import Wiki
from app.services.export import worker as export_worker
from app.services.import_engine import worker as import_worker
from app.services.import_engine.backup import stage_backup_job
from app.services.tenant import pins as pins_service
from app.testing import (
    create_calendar,
    create_calendar_event,
    create_file,
    create_property_definition,
    create_property_value,
    create_task,
    create_wiki,
    create_wiki_page,
    route_session_to_guild,
)

DUE_IN = timedelta(days=2)
#: The tools the exported initiative pins, by kind and name; its project is
#: not one of them.
PINNED = {("wiki", "Recipes"), ("calendar", "Bake days"), ("file", "Supplier")}
SEASONS = [
    {"value": "spring", "label": "Spring"},
    {"value": "autumn", "label": "Autumn"},
]
OVENS = [{"value": "deck", "label": "Deck"}, {"value": "stone", "label": "Stone"}]
#: "Oven" in Greek: its final sigma lowers one way in Python and another in the
#: database, which matches names as its unique index does.
OVEN = "ΦΟΥΡΝΟΣ"
_MODELS = {"project": Project, "wiki": Wiki, "calendar": Calendar, "file": File}


@pytest.fixture(autouse=True)
def _tmp_uploads(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "UPLOADS_DIR", str(tmp_path))


@pytest.fixture
async def exported(client, acting_user, session, tmp_path):
    """A community whose initiative takes requests to join, holds a task due
    ``DUE_IN`` from now, pins the tools ``PINNED`` names and pins a new wiki
    as it is made, exported as a backup zip. Its calendar and its wiki each
    hold a property of their own, the wiki's a select holding nothing yet,
    and give their events and pages one each, which two events and a page
    hold a value of."""
    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    a.initiative.join_policy = InitiativeJoinPolicy.request.value
    session.add(a.initiative)
    due = datetime.now(UTC).replace(microsecond=0) + DUE_IN
    await create_task(session, a.project, title="Proof the dough", due_date=due)
    wiki = await create_wiki(session, a.initiative, a.user, name="Recipes")
    calendar = await create_calendar(session, a.initiative, a.user, name="Bake days")
    venue = await create_property_definition(
        session, a.initiative, tool=("calendar", calendar.id), name="Venue", own=True
    )
    await create_property_value(session, calendar, venue, value_text="Back kitchen")
    season = await create_property_definition(
        session,
        a.initiative,
        tool=("wiki", wiki.id),
        name="Season",
        type=PropertyType.select,
        options=SEASONS,
        own=True,
    )
    await create_property_value(session, wiki, season)
    oven = await create_property_definition(
        session,
        a.initiative,
        tool=("calendar", calendar.id),
        name=OVEN,
        type=PropertyType.select,
        options=OVENS,
    )
    for title, value in (("Rye bake", "stone"), ("Brioche bake", "deck")):
        event = await create_calendar_event(session, calendar, a.user, title=title)
        await create_property_value(session, event, oven, value_text=value)
    hydration = await create_property_definition(
        session,
        a.initiative,
        tool=("wiki", wiki.id),
        name="Hydration",
        type=PropertyType.number,
    )
    page = await create_wiki_page(session, wiki, a.user, title="Sourdough")
    await create_property_value(session, page, hydration, value_number=78)
    link = await create_file(
        session,
        a.initiative,
        a.user,
        name="Supplier",
        file_type=FileType.url,
        content={"url": "https://example.com/flour"},
    )
    await pins_service.set_pins(
        session,
        initiative_id=a.initiative.id,
        pins=[("wiki", wiki.id), ("calendar", calendar.id), ("file", link.id)],
    )
    await pins_service.write_auto_pins(
        session, a.initiative.id, {BUILTIN_TOOLS.by_kind["wiki"]: True}
    )
    await session.commit()

    queued = await client.get(a.g("/exports/community"), headers=a.headers)
    assert queued.status_code == 202, queued.text
    await export_worker.jobs.process()
    job_id = queued.json()["id"]
    job = await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)
    assert job.json()["status"] == DataJobStatus.done.value
    download = await client.get(
        a.g(f"/exports/jobs/{job_id}/download"), headers=a.headers
    )
    bundle = tmp_path / "bakery.zip"
    bundle.write_bytes(download.content)
    return a, due, bundle


async def _restore(
    session,
    guild_id: int,
    user_id: int,
    bundle: Path,
    anchor: datetime | None,
    include: dict[str, bool] | None = None,
) -> Initiative:
    """The bundle restored by a queued job, of the tools ``include`` leaves
    in, and the initiative it made."""
    await route_session_to_guild(session, guild_id)
    job = await stage_backup_job(
        session,
        guild_id=guild_id,
        user=await session.get(User, user_id),
        payload=bundle,
        status=DataJobStatus.queued,
        anchor=anchor,
    )
    if include is not None:
        job.params = {**job.params, "include": include}
    await session.commit()
    job_id = job.id
    await import_worker.jobs.process()

    session.expire_all()
    await route_session_to_guild(session, guild_id)
    job = await session.get(DataJob, job_id)
    assert job is not None and job.status == DataJobStatus.done, job.error
    (restored,) = job.result["initiatives"]
    initiative = await session.get(Initiative, restored["initiative_id"])
    assert initiative is not None
    return initiative


async def _restored_due_date(session, initiative: Initiative) -> datetime:
    (due,) = await session.exec(
        select(Task.due_date)
        .join(Project, Project.id == Task.project_id)
        .where(Project.initiative_id == initiative.id)
    )
    return due


async def test_a_backup_restores_its_dates_as_they_were_or_from_an_anchor(
    exported, session
):
    """Restored as it is, a backup keeps its dates and its initiative's join
    policy; restored from an anchor, its dates are as far from now as they
    were from the anchor."""
    a, due, bundle = exported
    guild_id, user_id = a.guild.id, a.user.id

    initiative = await _restore(session, guild_id, user_id, bundle, anchor=None)
    assert await _restored_due_date(session, initiative) == due
    assert initiative.join_policy == InitiativeJoinPolicy.request.value

    initiative = await _restore(
        session,
        guild_id,
        user_id,
        bundle,
        anchor=datetime.now(UTC) - timedelta(days=30),
    )
    # Due two days after the anchor, so two days from now.
    assert (await _restored_due_date(session, initiative)).date() == (
        due + timedelta(days=30)
    ).date()


async def _pins(session, initiative: Initiative) -> set[tuple[str, str]]:
    """What ``initiative`` pins, by kind and name."""
    pinned = await session.exec(
        select(InitiativePin.entity_type, InitiativePin.entity_id).where(
            InitiativePin.initiative_id == initiative.id
        )
    )
    return {
        (kind, (await session.get(_MODELS[kind], entity_id)).name)
        for kind, entity_id in pinned.all()
    }


async def test_a_backup_restores_its_initiatives_pins(exported, session, tmp_path):
    """The archive names each pinned tool by its entry. Restored, the
    initiative pins those tools and no others, and pins new tools as it did;
    a pin whose tool the restore leaves out is dropped. An archive written
    before pins were carried restores a new initiative's own."""
    a, _due, bundle = exported
    guild_id, user_id, project = a.guild.id, a.user.id, a.project.name
    with zipfile.ZipFile(bundle) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    tools = {entry["path"]: entry["tool"] for entry in manifest["entries"]}
    (carried,) = manifest["initiatives"]
    assert sorted(tools[path] for path in carried["pins"]) == [
        "calendar",
        "file",
        "wiki",
    ]

    initiative = await _restore(session, guild_id, user_id, bundle, anchor=None)
    assert await _pins(session, initiative) == PINNED
    auto = pins_service.auto_pins(initiative, BUILTIN_TOOLS.records)
    assert (auto["wiki"], auto["project"]) == (True, False)

    initiative = await _restore(
        session, guild_id, user_id, bundle, anchor=None, include={"wiki": False}
    )
    assert await _pins(session, initiative) == PINNED - {("wiki", "Recipes")}

    for each in manifest["initiatives"]:
        del each["pins"], each["auto_pins"]
    older = tmp_path / "older.zip"
    with zipfile.ZipFile(bundle) as archive, zipfile.ZipFile(older, "w") as copy:
        for name in archive.namelist():
            copy.writestr(
                name,
                json.dumps(manifest) if name == "manifest.json" else archive.read(name),
            )
    initiative = await _restore(session, guild_id, user_id, older, anchor=None)
    assert await _pins(session, initiative) == {("project", project)}


async def test_a_backup_restores_its_tools_properties(exported, session):
    """A tool's properties come back on the tool the restore makes, its own
    and those of the things inside it alike, with their settings and holding
    what they held: an empty select stays a select, and two events share
    their calendar's property. None of them becomes a tag."""
    a, _due, bundle = exported
    initiative = await _restore(session, a.guild.id, a.user.id, bundle, anchor=None)
    owned = {}
    for kind in ("calendar", "wiki"):
        model = _MODELS[kind]
        (tool_id,) = await session.exec(
            select(model.id).where(model.initiative_id == initiative.id)
        )
        for defn in await session.exec(
            select(PropertyDefinition).where(
                PropertyDefinition.owner == kind, PropertyDefinition.owner_id == tool_id
            )
        ):
            held = await session.exec(
                select(PropertyValue.value_text, PropertyValue.value_number).where(
                    PropertyValue.property_id == defn.id
                )
            )
            owned[(kind, defn.name)] = (
                defn.own,
                defn.options,
                {(text, None if n is None else float(n)) for text, n in held.all()},
            )
    assert owned == {
        ("calendar", "Venue"): (True, None, {("Back kitchen", None)}),
        ("calendar", OVEN): (False, OVENS, {("stone", None), ("deck", None)}),
        ("wiki", "Season"): (True, SEASONS, {(None, None)}),
        ("wiki", "Hydration"): (False, None, {(None, 78.0)}),
    }
    tags = await session.exec(
        select(Tag.name).where(Tag.initiative_id == initiative.id)
    )
    assert not {OVEN, "Hydration"} & set(tags.all())
