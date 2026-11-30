"""A community backup, exported and restored whole: who may open each item,
who wrote it and when, what was said and reacted on it, how its tools are
laid out, how its items are related, and the community's own settings, come
back as they were — and never wider."""

import json
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from sqlmodel import col, select

from app.core.config import settings
from app.core.messages import ImportEngineMessages
from app.core.relationships import RelationshipType
from app.core.tools import Tool
from app.core.user_display import handle_of
from app.models.platform.guild import CommunityRole, Guild
from app.models.platform.guild_image import GuildImage, GuildImageVariant
from app.models.platform.user import User
from app.models.tenant._mixins import ActorKind
from app.models.tenant.calendar import Calendar
from app.models.tenant.calendar_event import (
    CalendarEvent,
    CalendarEventAnswer,
    CalendarEventAttendee,
    RSVPStatus,
)
from app.models.tenant.comment import Comment
from app.models.tenant.contact import Contact
from app.models.tenant.dashboard import Dashboard
from app.models.tenant.data_job import DataJob, DataJobStatus
from app.models.tenant.file import File
from app.models.tenant.form import Form, FormResponse, FormVersion
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.initiative import (
    Initiative,
    InitiativeMember,
    InitiativeRoleModel,
    InitiativeRule,
)
from app.models.tenant.metadata import MetadataDefinition, MetadataType
from app.models.tenant.post import Post
from app.models.tenant.project import Project
from app.models.tenant.reaction import Reaction
from app.models.tenant.relationship import EntityRelationship
from app.models.tenant.resource_grant import ResourceAccessLevel, ResourceGrant
from app.models.tenant.tag import Tag
from app.models.tenant.task import Task
from app.models.tenant.tool_layout import ToolLayout
from app.models.tenant.wiki import Wiki, WikiPage
from app.services.export import worker as export_worker
from app.services.import_engine import worker as import_worker
from app.services.import_engine.backup import stage_backup_job
from app.services.tenant import metadata as metadata_service
from app.services.tenant import named_people
from app.services.tenant.dashboard_definition import normalize_dashboard_definition
from app.testing import route_session_to_guild, route_system, switch_tools
from app.testing.factories import (
    assign_tag,
    create_calendar,
    create_calendar_event,
    create_comment,
    create_contact,
    create_file,
    create_form_response,
    create_form_version,
    create_guild,
    create_guild_calendar,
    create_guild_membership,
    create_guild_plugin,
    create_initiative_member,
    create_post,
    create_project,
    create_property_definition,
    create_reaction,
    create_relationship,
    create_resource_grant,
    create_tag,
    create_task,
    create_user,
    create_wiki,
    create_wiki_page,
    grant_role_permission,
    png_bytes,
)

_COMMUNITY_TOOLS = {
    "calendar": {
        "plugin_kind": "tool_instance",
        "tool": "calendar",
        "default_name": "Community calendar",
    },
    "contact": {
        "plugin_kind": "tool_instance",
        "tool": "contact",
        "default_name": "Community contacts",
    },
    "dashboard": {
        "plugin_kind": "tool_instance",
        "tool": "dashboard",
        "default_name": "Community dashboards",
    },
    "form": {
        "plugin_kind": "tool_instance",
        "tool": "form",
        "default_name": "Community forms",
    },
}


@pytest.fixture(autouse=True)
def _tmp_uploads(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "UPLOADS_DIR", str(tmp_path))


async def _install_community_tools(session, guild, creator) -> dict[str, int]:
    """The plug-ins that hold a community's own calendars, contacts,
    dashboards and forms."""
    return {
        tool: cast(
            int,
            (
                await create_guild_plugin(
                    session,
                    guild,
                    creator,
                    definition=definition,
                    name=definition["default_name"],
                    plugin_kind="tool_instance",
                    listing_uid=f"TESTCOMMUNITY{index}",
                )
            ).id,
        )
        for index, (tool, definition) in enumerate(_COMMUNITY_TOOLS.items())
    }


@pytest.fixture
async def kitchen(client, acting_user, session, tmp_path):
    """A community whose initiative holds one of everything worth restoring,
    exported as a backup zip.

    ``a`` holds the seat and runs the initiative. ``planner`` holds a custom
    role the restricted project is shared with; ``cook`` is a plain member,
    who reads the open project only."""
    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    guild, initiative = a.guild, a.initiative
    planner = await create_user(session, username="planner")
    cook = await create_user(session, username="cook")
    for user in (planner, cook):
        await create_guild_membership(session, user=user, guild=guild)
    ids = {
        "a": a.user.id,
        "guild": guild.id,
        "planner": planner.id,
        "cook": cook.id,
        "cook_handle": handle_of(cook),
    }
    await switch_tools(
        session,
        initiative,
        {tool: True for tool in Tool},
    )
    plugins = await _install_community_tools(session, guild, a.user)

    await route_session_to_guild(session, guild.id)
    role = InitiativeRoleModel(
        initiative_id=initiative.id,
        name="planner",
        display_name="Planner",
        position=5,
    )
    session.add(role)
    await session.commit()
    await session.refresh(role)
    planner_joined = datetime(2025, 3, 4, 5, 6, tzinfo=UTC)
    session.add(
        InitiativeMember(
            initiative_id=initiative.id,
            user_id=planner.id,
            role_id=role.id,
            joined_at=planner_joined,
        )
    )
    await session.commit()
    await create_initiative_member(session, initiative, cook)
    # The built-in member role was given a permission it is shipped without.
    await grant_role_permission(session, initiative, "create_projects")

    bread = await create_tag(session, guild, name="Bread", color="#ff0000")
    await create_tag(session, guild, name="Unused", color="#00ff00")

    # A restricted project: the planners write it, nobody else opens it.
    secret = await create_project(session, initiative, a.user, name="Secret plan")
    await create_resource_grant(
        session, secret, level=ResourceAccessLevel.write, role_id=role.id
    )
    await create_resource_grant(
        session, secret, level=ResourceAccessLevel.read, user=planner
    )
    secret_task = await create_task(session, secret, title="Hide the recipe")
    # An open one, read by every member, laid out by a tag and a person.
    open_plan = a.project
    open_plan.name = "Open plan"
    session.add(open_plan)
    await session.commit()
    await create_resource_grant(session, open_plan, all_initiative_members=True)
    open_task = await create_task(session, open_plan, title="Knead")
    await assign_tag(session, open_task, bread, commit=True)
    await route_session_to_guild(session, guild.id)
    session.add(
        ToolLayout(
            initiative_id=initiative.id,
            tool="project",
            tool_id=open_plan.id,
            kind="table",
            definition={
                "columns": ["title", "tags"],
                "presets": [
                    {
                        "slug": "bread",
                        "filters": {
                            "tag_ids": [bread.id],
                            "assignees": [str(cook.id)],
                        },
                    }
                ],
            },
        )
    )
    await session.commit()
    # The initiative's calendar, laid out once for it, with a saved filter on
    # one of its properties.
    station = await create_property_definition(
        session, initiative, name="Station", type=MetadataType.text
    )
    await route_session_to_guild(session, guild.id)
    session.add(
        ToolLayout(
            initiative_id=initiative.id,
            tool="calendar",
            tool_id=None,
            kind="calendar",
            definition={
                "presets": [
                    {
                        "name": "Ovens",
                        "slug": "ovens",
                        "filters": {
                            "properties": [
                                {"property_id": station.id, "op": "eq", "value": "oven"}
                            ]
                        },
                    }
                ]
            },
        )
    )
    await session.commit()

    # A notice the cook wrote ten days ago, said on and reacted to.
    published = datetime.now(UTC).replace(microsecond=0) - timedelta(days=10)
    post = await create_post(
        session,
        initiative,
        cook,
        name="Oven is fixed",
        published_at=published,
        created_at=published,
    )
    # The seat holder, who restores it, may edit the cook's notice.
    await create_resource_grant(
        session, post, level=ResourceAccessLevel.write, user=a.user
    )
    said = await create_comment(
        session, planner, post=post, content="Finally", created_at=published
    )
    await create_comment(
        session,
        a.user,
        post=post,
        content="Agreed",
        parent_comment_id=said.id,
        created_at=published + timedelta(hours=1),
    )
    await route_session_to_guild(session, guild.id)
    session.add(
        Reaction(
            target_type="post",
            target_id=post.id,
            emoji="\N{FIRE}",
            created_by=planner.id,
            created_by_kind="member",
        )
    )
    await session.commit()
    await create_reaction(session, cook, comment=said)

    # A wiki the planner wrote a page of, with a text document filed in it,
    # and an archived notice.
    wiki = await create_wiki(session, initiative, a.user, name="Recipes")
    await create_wiki_page(session, wiki, planner, title="Sourdough")
    doc = await create_file(session, initiative, a.user, name="Starter notes")
    await create_resource_grant(session, doc, all_initiative_members=True)
    await create_relationship(
        session,
        guild,
        source=("file", doc.id),
        target=("wiki", wiki.id),
        relationship_type=RelationshipType.part_of,
    )
    archived_at = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
    await create_post(
        session, initiative, a.user, name="Old notice", archived_at=archived_at
    )

    # A file attached to the open project, stored from the file's end.
    handout = await create_file(session, initiative, a.user, name="Handout")
    await create_resource_grant(session, handout, all_initiative_members=True)
    await create_relationship(
        session,
        guild,
        source=("file", handout.id),
        target=("project", open_plan.id),
        relationship_type=RelationshipType.attached,
    )

    # An event the cook said yes to, closed to anyone else, related to a task.
    calendar = await create_calendar(session, initiative, a.user, name="Shifts")
    event = await create_calendar_event(
        session, calendar, a.user, title="Bake day", attendees=[cook], rsvp_open=False
    )
    await route_session_to_guild(session, guild.id)
    session.add(
        CalendarEventAnswer(
            calendar_event_id=event.id,
            user_id=cook.id,
            occurrence_start=None,
            rsvp_status=RSVPStatus.accepted,
        )
    )
    await session.commit()
    await create_relationship(
        session,
        guild,
        source=("calendar_event", event.id),
        target=("task", open_task.id),
        relationship_type=RelationshipType.related_to,
    )

    # A person of an organisation.
    org = await create_contact(
        session, initiative, a.user, name="Mill Co", is_organization=True
    )
    miller = await create_contact(session, initiative, a.user, name="Miller")
    await create_relationship(
        session,
        guild,
        source=("contact", miller.id),
        target=("contact", org.id),
        relationship_type=RelationshipType.part_of,
    )

    # The community's own calendar, and its settings and pictures.
    await route_session_to_guild(session, guild.id)
    await create_guild_calendar(
        session,
        guild,
        a.user,
        name="Market days",
        plugin=await session.get(GuildPlugin, plugins["calendar"]),
    )
    # And its own address book's: held by its plug-in, read by everyone in it.
    await route_session_to_guild(session, guild.id)
    supplier = Contact(
        initiative_id=None,
        name="Flour supplier",
        created_by=a.user.id,
        created_by_kind=ActorKind.member,
    )
    session.add(supplier)
    await session.commit()
    await session.refresh(supplier)
    session.add_all(
        [
            ResourceGrant(
                resource_type="contact",
                resource_id=supplier.id,
                plugin_install_id=plugins["contact"],
                level=ResourceAccessLevel.owner,
            ),
            ResourceGrant(
                resource_type="contact",
                resource_id=supplier.id,
                all_initiative_members=True,
                level=ResourceAccessLevel.read,
            ),
        ]
    )
    await session.commit()
    # And a dashboard of its own, read across every initiative its viewer
    # reaches: held by its plug-in, read by everyone in it.
    await route_session_to_guild(session, guild.id)
    overview = Dashboard(
        initiative_id=None,
        name="Across the kitchen",
        created_by=a.user.id,
        created_by_kind=ActorKind.member,
        definition=normalize_dashboard_definition(
            {
                "widgets": [
                    {
                        "id": "w1",
                        "type": "stat",
                        "binding": {
                            "source": "query",
                            "sql": "SELECT count(*) AS n FROM tasks",
                        },
                    }
                ]
            }
        ),
        config={"widgets": {}},
    )
    session.add(overview)
    await session.commit()
    await session.refresh(overview)
    session.add_all(
        [
            ResourceGrant(
                resource_type="dashboard",
                resource_id=overview.id,
                plugin_install_id=plugins["dashboard"],
                level=ResourceAccessLevel.owner,
            ),
            ResourceGrant(
                resource_type="dashboard",
                resource_id=overview.id,
                all_initiative_members=True,
                level=ResourceAccessLevel.read,
            ),
        ]
    )
    await session.commit()
    # And a form of its own, which the cook answered to join the kitchen.
    await route_session_to_guild(session, guild.id)
    intake = Form(
        initiative_id=None,
        name="Supplier intake",
        created_by=a.user.id,
        created_by_kind=ActorKind.member,
    )
    session.add(intake)
    await session.commit()
    await session.refresh(intake)
    session.add(
        ResourceGrant(
            resource_type="form",
            resource_id=intake.id,
            plugin_install_id=plugins["form"],
            level=ResourceAccessLevel.owner,
        )
    )
    await session.commit()
    asked = await create_form_version(session, intake, a.user)
    (question,) = asked.questions[0]["questions"]
    await create_form_response(
        session,
        intake,
        cook,
        version=asked,
        answers={question["property_id"]: "Rye"},
        subject_kind="initiative",
        subject_id=initiative.id,
    )
    # Which the kitchen asks before anyone joins it, and its notices' readers
    # fill in.
    await route_session_to_guild(session, guild.id)
    kitchen_initiative = await session.get(Initiative, a.initiative.id)
    kitchen_initiative.join_form_id = intake.id
    session.add(kitchen_initiative)
    session.add(
        ToolLayout(
            initiative_id=initiative.id,
            tool="post",
            tool_id=None,
            kind="post",
            definition={"side": [{"type": "form", "props": {"form": intake.id}}]},
        )
    )
    await session.commit()
    await route_session_to_guild(session, guild.id)
    source = await session.get(Guild, guild.id)
    source.description = "We bake"
    session.add(source)
    await session.commit()
    from app.core.image_headers import validate_image
    from app.models.platform.guild_image import IMAGE_SPECS
    from app.services.platform import guild_images

    await guild_images.set_images(
        session,
        guild_id=guild.id,
        renditions={
            GuildImageVariant.icon: validate_image(
                IMAGE_SPECS[GuildImageVariant.icon], png_bytes(64, 64)
            )
        },
    )
    await session.commit()

    bundle = await _export(client, a, tmp_path)
    return {
        **ids,
        "acting": a,
        "bundle": bundle,
        "secret_task": secret_task.title,
        "published": published,
        "archived_at": archived_at,
        "planner_joined": planner_joined,
        "plugins": plugins,
    }


async def _export(client, a, tmp_path) -> Path:
    queued = await client.get(a.g("/exports/community"), headers=a.headers)
    assert queued.status_code == 202, queued.text
    await export_worker.jobs.process()
    job_id = queued.json()["id"]
    job = await client.get(a.g(f"/data-jobs/{job_id}"), headers=a.headers)
    assert job.json()["status"] == DataJobStatus.done.value, job.json()
    download = await client.get(
        a.g(f"/exports/jobs/{job_id}/download"), headers=a.headers
    )
    bundle = tmp_path / f"kitchen-{job_id}.zip"
    bundle.write_bytes(download.content)
    return bundle


async def _restore(
    session,
    guild_id: int,
    user_id: int,
    bundle: Path,
    *,
    refused: tuple[tuple[str, str], ...] = (),
    **params,
) -> tuple[Initiative, dict]:
    """The bundle restored by a queued job, the initiative it made, and the
    job's result. The entries ``refused`` names, as ``(tool, error)``, fail;
    no other does."""
    await route_session_to_guild(session, guild_id)
    job = await stage_backup_job(
        session,
        guild_id=guild_id,
        user=await session.get(User, user_id),
        payload=bundle,
        status=DataJobStatus.queued,
        **params,
    )
    await session.commit()
    job_id = job.id
    await import_worker.jobs.process()

    session.expire_all()
    await route_session_to_guild(session, guild_id)
    job = await session.get(DataJob, job_id)
    assert job is not None and job.status == DataJobStatus.done, job.error
    failed = [e for e in job.result["entries"] if e["status"] == "failed"]
    assert [(e["tool"], e["error"]) for e in failed] == list(refused), failed
    (restored,) = job.result["initiatives"]
    initiative = await session.get(Initiative, restored["initiative_id"])
    assert initiative is not None
    return initiative, job.result


async def _second_community(session, kitchen) -> int:
    """Another community the seat holder runs, which the cook is in and the
    planner is not."""
    seat = await session.get(User, kitchen["a"])
    cook = await session.get(User, kitchen["cook"])
    guild = await create_guild(session, creator=seat)
    await create_guild_membership(
        session, user=seat, guild=guild, role=CommunityRole.superadmin
    )
    await create_guild_membership(session, user=cook, guild=guild)
    return cast(int, guild.id)


async def _visitor(session, guild_id: int) -> int:
    visitor = await create_user(session, username="visitor")
    await create_guild_membership(
        session, user=visitor, guild=await session.get(Guild, guild_id)
    )
    return cast(int, visitor.id)


async def _one(session, model, *where):
    return (await session.exec(select(model).where(*where))).one()


async def _grants(session, kind: str, resource_id: int) -> set[tuple]:
    rows = await session.exec(
        select(ResourceGrant).where(
            ResourceGrant.resource_type == kind,
            ResourceGrant.resource_id == resource_id,
        )
    )
    return {
        (
            getattr(row.level, "value", row.level),
            row.user_id,
            row.role_id,
            row.all_initiative_members,
        )
        for row in rows.all()
    }


async def _readers(session, guild_id: int, kind: Tool, row, user_ids) -> set[int]:
    """Who of ``user_ids`` can open ``row``, as the database answers it."""
    governing = named_people.Governing(kind, row.id, row.initiative_id)
    await route_system(session, guild_id=guild_id)
    return await named_people.readers(session, governing, set(user_ids))


async def test_a_restored_item_is_shared_as_it_was(kitchen, session):
    """Restored into its own community, the restricted project is still the
    planners' and its owner's alone, and the open one is read by every
    member: nobody gains a way in that they did not have."""
    a, planner, cook = kitchen["a"], kitchen["planner"], kitchen["cook"]
    initiative, _ = await _restore(session, kitchen["guild"], a, kitchen["bundle"])

    roles = {
        role.name: role.id
        for role in await session.exec(
            select(InitiativeRoleModel).where(
                InitiativeRoleModel.initiative_id == initiative.id
            )
        )
    }
    secret = await _one(
        session,
        Project,
        Project.initiative_id == initiative.id,
        Project.name == "Secret plan",
    )
    assert await _grants(session, "project", secret.id) == {
        ("owner", a, None, False),
        ("write", None, roles["planner"], False),
        ("read", planner, None, False),
    }
    assert await _readers(
        session, kitchen["guild"], Tool.project, secret, [planner, cook]
    ) == {planner}
    open_plan = await _one(
        session,
        Project,
        Project.initiative_id == initiative.id,
        Project.name == "Open plan",
    )
    assert await _grants(session, "project", open_plan.id) == {
        ("owner", a, None, False),
        ("read", None, None, True),
    }
    assert await _readers(
        session, kitchen["guild"], Tool.project, open_plan, [planner, cook]
    ) == {
        planner,
        cook,
    }


async def test_sharing_nobody_here_holds_is_dropped_never_widened(kitchen, session):
    """Restored into a community the planner is not in, the grant naming
    them is left off rather than given to anybody else, and the project
    shared with a role stays shared with that role alone."""
    a, cook = kitchen["a"], kitchen["cook"]
    guild = await _second_community(session, kitchen)
    initiative, _ = await _restore(session, guild, a, kitchen["bundle"])

    planners = await _one(
        session,
        InitiativeRoleModel,
        InitiativeRoleModel.initiative_id == initiative.id,
        InitiativeRoleModel.name == "planner",
    )
    secret = await _one(
        session,
        Project,
        Project.initiative_id == initiative.id,
        Project.name == "Secret plan",
    )
    assert await _grants(session, "project", secret.id) == {
        ("owner", a, None, False),
        ("write", None, planners.id, False),
    }
    assert await _readers(session, guild, Tool.project, secret, [cook]) == set()
    # Nobody but the cook was seated: the planner has no account here.
    seated = set(
        await session.exec(
            select(InitiativeMember.user_id).where(
                InitiativeMember.initiative_id == initiative.id
            )
        )
    )
    assert seated == {a, cook}


async def test_a_copy_for_a_visitor_opens_no_more_than_the_source(kitchen, session):
    """A demo-style copy seats its visitor as a plain member of every
    initiative. Each item keeps its own sharing: the visitor reads the open
    project, cannot open the restricted one, and edits neither."""
    a = kitchen["a"]
    guild = await _second_community(session, kitchen)
    visitor = await _visitor(session, guild)
    initiative, _ = await _restore(session, guild, a, kitchen["bundle"], join=[visitor])

    projects = {
        project.name: project
        for project in await session.exec(
            select(Project).where(Project.initiative_id == initiative.id)
        )
    }
    assert (
        await _readers(session, guild, Tool.project, projects["Secret plan"], [visitor])
        == set()
    )
    assert await _readers(
        session, guild, Tool.project, projects["Open plan"], [visitor]
    ) == {visitor}
    widened = await session.exec(
        select(ResourceGrant).where(
            ResourceGrant.initiative_id == initiative.id,
            ResourceGrant.all_initiative_members.is_(True),
            ResourceGrant.level == ResourceAccessLevel.write,
        )
    )
    assert widened.all() == []


async def test_an_archive_without_sharing_shares_with_who_joins(
    kitchen, session, tmp_path
):
    """An archive written before sharing was carried restores as it always
    has: everything it made is shared with the members who join, to edit."""
    a = kitchen["a"]
    old = tmp_path / "old.zip"
    with (
        zipfile.ZipFile(kitchen["bundle"]) as source,
        zipfile.ZipFile(old, "w") as target,
    ):
        manifest = json.loads(source.read("manifest.json"))
        manifest["entries"] = [
            entry
            for entry in manifest["entries"]
            if entry["type"] != "initiative-sharing"
        ]
        manifest.pop("carries_sharing")
        for info in source.infolist():
            if info.filename == "manifest.json" or info.filename.endswith(
                "sharing.json"
            ):
                continue
            target.writestr(info, source.read(info))
        target.writestr("manifest.json", json.dumps(manifest))
    guild = await _second_community(session, kitchen)
    visitor = await _visitor(session, guild)
    initiative, _ = await _restore(session, guild, a, old, join=[visitor])

    secret = await _one(
        session,
        Project,
        Project.initiative_id == initiative.id,
        Project.name == "Secret plan",
    )
    assert ("write", None, None, True) in await _grants(session, "project", secret.id)


async def test_who_wrote_what_and_what_was_said_comes_back(kitchen, session):
    """Each notice and page keeps its author and its dates, its thread with
    who said what in reply to whom, its reactions, and whether it was
    archived; the event its attendees, their answers and whether it is open
    to more; the initiative its members, their roles and when they joined,
    and what its member role was allowed."""
    a, planner, cook = kitchen["a"], kitchen["planner"], kitchen["cook"]
    initiative, _ = await _restore(
        session,
        kitchen["guild"],
        a,
        kitchen["bundle"],
        people_map={kitchen["cook_handle"]: cook},
    )

    post = await _one(
        session, Post, Post.initiative_id == initiative.id, Post.name == "Oven is fixed"
    )
    assert post.created_by == cook
    assert post.published_at == kitchen["published"]
    # The cook owns it again, and the seat holder who restored it keeps the
    # edit they were given, beside the owner row they held while it was
    # written.
    assert await _grants(session, "post", post.id) == {
        ("owner", cook, None, False),
        ("write", a, None, False),
        ("read", None, None, True),
    }
    thread = list(
        await session.exec(
            select(Comment)
            .where(Comment.subject_type == "post", Comment.subject_id == post.id)
            .order_by(col(Comment.created_at))
        )
    )
    assert [(c.content, c.created_by) for c in thread] == [
        ("Finally", planner),
        ("Agreed", a),
    ]
    assert thread[1].parent_comment_id == thread[0].id
    reactions = {
        (r.target_type, r.target_id, r.created_by, r.emoji)
        for r in await session.exec(
            select(Reaction).where(col(Reaction.target_id).in_([post.id, thread[0].id]))
        )
    }
    assert reactions == {
        ("post", post.id, planner, "\N{FIRE}"),
        ("comment", thread[0].id, cook, "\N{THUMBS UP SIGN}"),
    }
    old = await _one(
        session, Post, Post.initiative_id == initiative.id, Post.name == "Old notice"
    )
    assert old.archived_at == kitchen["archived_at"]

    wiki = await _one(session, Wiki, Wiki.initiative_id == initiative.id)
    page = await _one(session, WikiPage, WikiPage.wiki_id == wiki.id)
    assert page.created_by == planner

    calendar = await _one(session, Calendar, Calendar.initiative_id == initiative.id)
    event = await _one(session, CalendarEvent, CalendarEvent.calendar_id == calendar.id)
    assert event.rsvp_open is False
    attendees = list(
        await session.exec(
            select(CalendarEventAttendee.user_id).where(
                CalendarEventAttendee.calendar_event_id == event.id
            )
        )
    )
    assert attendees == [cook]
    answer = await _one(
        session,
        CalendarEventAnswer,
        CalendarEventAnswer.calendar_event_id == event.id,
    )
    assert (answer.user_id, answer.rsvp_status) == (cook, RSVPStatus.accepted)

    members = {
        member.user_id: member
        for member in await session.exec(
            select(InitiativeMember).where(
                InitiativeMember.initiative_id == initiative.id
            )
        )
    }
    assert members[planner].joined_at == kitchen["planner_joined"]
    roles = {
        role.id: role
        for role in await session.exec(
            select(InitiativeRoleModel).where(
                InitiativeRoleModel.initiative_id == initiative.id
            )
        )
    }
    assert roles[members[planner].role_id].name == "planner"
    member_role = next(r for r in roles.values() if r.name == "member")
    rule = await _one(
        session,
        InitiativeRule,
        InitiativeRule.initiative_role_id == member_role.id,
        InitiativeRule.key == "create_projects",
    )
    assert rule.enabled is True


async def test_the_edges_between_items_come_back_from_either_end(kitchen, session):
    """An edge stored at the far end from a task — an event's, a file's —
    comes back, and so do one between two contacts and a document's place in
    its wiki."""
    a = kitchen["a"]
    initiative, _ = await _restore(session, kitchen["guild"], a, kitchen["bundle"])

    def named(model, name_field, value):
        return _one(
            session,
            model,
            model.initiative_id == initiative.id,
            getattr(model, name_field) == value,
        )

    open_plan = await named(Project, "name", "Open plan")
    task = await _one(
        session, Task, Task.project_id == open_plan.id, Task.title == "Knead"
    )
    calendar = await _one(session, Calendar, Calendar.initiative_id == initiative.id)
    event = await _one(session, CalendarEvent, CalendarEvent.calendar_id == calendar.id)
    handout = await named(File, "name", "Handout")
    doc = await named(File, "name", "Starter notes")
    wiki = await _one(session, Wiki, Wiki.initiative_id == initiative.id)
    org = await named(Contact, "name", "Mill Co")
    miller = await named(Contact, "name", "Miller")

    edges = {
        (e.source_type, e.source_id, e.relationship_type, e.target_type, e.target_id)
        for e in await session.exec(
            select(EntityRelationship).where(
                col(EntityRelationship.removed_at).is_(None)
            )
        )
    }
    expected = [
        ("file", handout.id, "attached", "project", open_plan.id),
        ("contact", miller.id, "part_of", "contact", org.id),
        ("file", doc.id, "part_of", "wiki", wiki.id),
    ]
    for edge in expected:
        assert edge in edges, edge
    assert any(
        {(e[0], e[1]), (e[3], e[4])}
        == {("calendar_event", event.id), ("task", task.id)}
        for e in edges
        if e[2] == "related_to"
    )


async def test_a_layout_keeps_the_tags_and_people_it_names(kitchen, session):
    """A project's saved filter on a tag and a person names them here, by
    their names, in a community where both have other ids."""
    a, cook = kitchen["a"], kitchen["cook"]
    guild = await _second_community(session, kitchen)
    initiative, _ = await _restore(session, guild, a, kitchen["bundle"])

    open_plan = await _one(
        session,
        Project,
        Project.initiative_id == initiative.id,
        Project.name == "Open plan",
    )
    layout = await _one(
        session,
        ToolLayout,
        ToolLayout.tool_id == open_plan.id,
        ToolLayout.kind == "table",
    )
    bread = await _one(session, Tag, Tag.name == "Bread")
    assert layout.definition["presets"][0]["filters"] == {
        "tag_ids": [bread.id],
        "assignees": [str(cook)],
    }
    # The calendar, laid out once for the initiative, names the property
    # its filter was saved on as it is here.
    station = await _one(
        session,
        MetadataDefinition,
        MetadataDefinition.initiative_id == initiative.id,
        MetadataDefinition.name == "Station",
    )
    shared = await _one(
        session,
        ToolLayout,
        ToolLayout.initiative_id == initiative.id,
        ToolLayout.tool == "calendar",
        col(ToolLayout.tool_id).is_(None),
    )
    assert shared.definition["presets"][0]["filters"]["properties"] == [
        {"property_id": station.id, "op": "eq", "value": "oven"}
    ]


async def test_community_settings_apply_only_when_asked(kitchen, session):
    """Into a community with settings of its own, a restore adds the tags it
    lacks in their colours and leaves the rest alone; asked to fill it, it
    takes the archive's description and pictures too."""
    a = kitchen["a"]
    guild = await _second_community(session, kitchen)
    target = await session.get(Guild, guild)
    target.description = "Our own"
    session.add(target)
    await session.commit()

    await _restore(session, guild, a, kitchen["bundle"])
    await route_session_to_guild(session, guild)
    unused = await _one(session, Tag, Tag.name == "Unused")
    assert unused.color == "#00ff00"
    session.expire_all()
    assert (await session.get(Guild, guild)).description == "Our own"
    assert (
        await session.exec(select(GuildImage).where(GuildImage.guild_id == guild))
    ).all() == []

    await _restore(session, guild, a, kitchen["bundle"], restore_community=True)
    session.expire_all()
    assert (await session.get(Guild, guild)).description == "We bake"
    icon = await _one(
        session,
        GuildImage,
        GuildImage.guild_id == guild,
        GuildImage.variant == GuildImageVariant.icon.value,
    )
    assert icon.byte_size > 0


async def test_the_communitys_own_calendar_and_contacts_come_back(kitchen, session):
    """A calendar, a contact, a dashboard and a form of the community's own,
    outside every initiative, come back as what they were, into the plug-ins
    that hold them here, shared as they were; the form with its version and
    the cook's answers, about the initiative they asked to join, and asked by
    that initiative and on its notices."""
    a = kitchen["a"]
    guild = await _second_community(session, kitchen)
    plugins = await _install_community_tools(
        session, await session.get(Guild, guild), await session.get(User, a)
    )
    restored, _ = await _restore(session, guild, a, kitchen["bundle"])

    await route_session_to_guild(session, guild)
    calendar = await _one(
        session,
        Calendar,
        col(Calendar.initiative_id).is_(None),
        Calendar.name == "Market days",
    )
    grants = await _grants(session, "calendar", calendar.id)
    owner = await _one(
        session,
        ResourceGrant,
        ResourceGrant.resource_type == "calendar",
        ResourceGrant.resource_id == calendar.id,
        ResourceGrant.level == ResourceAccessLevel.owner,
    )
    assert owner.plugin_install_id == plugins["calendar"]
    assert ("read", None, None, True) in grants
    supplier = await _one(
        session,
        Contact,
        col(Contact.initiative_id).is_(None),
        Contact.name == "Flour supplier",
    )
    assert await _grants(session, "contact", supplier.id) == {
        ("owner", None, None, False),
        ("read", None, None, True),
    }
    overview = await _one(
        session,
        Dashboard,
        col(Dashboard.initiative_id).is_(None),
        Dashboard.name == "Across the kitchen",
    )
    assert overview.view_mode == "individual"
    assert [w["id"] for w in overview.definition["widgets"]] == ["w1"]
    dashboard_owner = await _one(
        session,
        ResourceGrant,
        ResourceGrant.resource_type == "dashboard",
        ResourceGrant.resource_id == overview.id,
        ResourceGrant.level == ResourceAccessLevel.owner,
    )
    assert dashboard_owner.plugin_install_id == plugins["dashboard"]
    assert ("read", None, None, True) in await _grants(
        session, "dashboard", overview.id
    )
    intake = await _one(
        session, Form, col(Form.initiative_id).is_(None), Form.name == "Supplier intake"
    )
    assert await _grants(session, "form", intake.id) == {("owner", None, None, False)}
    asked = await _one(session, FormVersion, FormVersion.form_id == intake.id)
    assert asked.version_number == 1 and asked.published_at is not None
    answered = await _one(session, FormResponse, FormResponse.form_id == intake.id)
    assert answered.respondent_id == kitchen["cook"]
    assert (answered.subject_kind, answered.subject_id) == ("initiative", restored.id)
    assert restored.join_form_id == intake.id
    notices = await _one(
        session,
        ToolLayout,
        ToolLayout.initiative_id == restored.id,
        ToolLayout.tool == "post",
    )
    assert notices.definition["side"] == [
        {"type": "form", "props": {"form": intake.id}}
    ]
    assert [
        (summary.name, summary.value)
        for summary in (
            await metadata_service.summaries_by_id(
                session, "form_response", [answered.id], answers=True
            )
        )[answered.id]
    ] == [("Your answer", "Rye")]
    # Never written as another tool's row.
    assert not (
        await session.exec(
            select(Calendar).where(Calendar.name == "Across the kitchen")
        )
    ).first()


async def test_a_community_form_asking_for_a_file_is_refused(
    kitchen, session, tmp_path
):
    """A community form has no initiative to keep a file in, so the builder
    asks it for none, and a backup whose community form asks for one fails
    that form, as a malformed one does; the rest comes back."""
    a = kitchen["a"]
    guild = await _second_community(session, kitchen)
    await _install_community_tools(
        session, await session.get(Guild, guild), await session.get(User, a)
    )
    bundle = tmp_path / "asks-for-a-file.zip"
    with (
        zipfile.ZipFile(kitchen["bundle"]) as source,
        zipfile.ZipFile(bundle, "w") as copy,
    ):
        (form_path,) = [
            entry["path"]
            for entry in json.loads(source.read("manifest.json"))["entries"]
            if entry["tool"] == "form" and entry.get("initiative_id") is None
        ]
        for member in source.infolist():
            data = source.read(member)
            if member.filename == form_path:
                envelope = json.loads(data)
                envelope["versions"][0]["sections"][0]["questions"].append(
                    {"key": "menu", "definition": {"name": "Menu", "type": "file"}}
                )
                data = json.dumps(envelope).encode()
            copy.writestr(member, data)

    restored, _ = await _restore(
        session,
        guild,
        a,
        bundle,
        refused=(("form", ImportEngineMessages.IMPORT_INVALID_ENVELOPE),),
    )

    assert restored.join_form_id is None
    assert not (await session.exec(select(Form))).all()


async def test_archived_work_comes_back_archived_with_what_is_in_it(
    client, acting_user, session, tmp_path
):
    """An archived initiative, and an archived project in it, come back
    archived — with their tasks and what was said on them, which are written
    before the stamps go on."""
    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    guild_id, user_id = a.guild.id, a.user.id
    await create_task(session, a.project, title="Retire the old oven")
    await create_comment(session, a.user, project=a.project, content="Done with it")
    archived_at = datetime(2026, 2, 3, 4, 5, tzinfo=UTC)
    await route_session_to_guild(session, guild_id)
    for row in (a.project, a.initiative):
        row.archived_at = archived_at
        session.add(row)
    await session.commit()
    bundle = await _export(client, a, tmp_path)

    initiative, _ = await _restore(session, guild_id, user_id, bundle)
    assert initiative.archived_at == archived_at
    project = await _one(session, Project, Project.initiative_id == initiative.id)
    assert project.archived_at == archived_at
    assert [
        t.title
        for t in await session.exec(select(Task).where(Task.project_id == project.id))
    ] == ["Retire the old oven"]
    said = await _one(
        session,
        Comment,
        Comment.subject_type == "project",
        Comment.subject_id == project.id,
    )
    assert (said.content, said.created_by) == ("Done with it", user_id)


async def test_an_archive_with_nothing_shared_shares_nothing_on_join(
    client, acting_user, session, tmp_path
):
    """A new archive whose items hold no sharing at all says it carries
    sharing anyway, so a restore that seats members shares nothing with them:
    it is not read as an archive from before sharing was carried."""
    from sqlalchemy import delete as sa_delete

    a = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    guild_id, user_id = a.guild.id, a.user.id
    await create_task(session, a.project, title="Nobody's job")
    # Its owner left: the project is shared with nobody.
    await route_session_to_guild(session, guild_id)
    await session.exec(
        sa_delete(ResourceGrant).where(
            ResourceGrant.resource_type == "project",
            ResourceGrant.resource_id == a.project.id,
        )
    )
    await session.commit()
    bundle = await _export(client, a, tmp_path)
    with zipfile.ZipFile(bundle) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert not any(name.endswith("sharing.json") for name in archive.namelist())
    assert manifest["carries_sharing"] is True

    visitor = await _visitor(session, guild_id)
    initiative, _ = await _restore(session, guild_id, user_id, bundle, join=[visitor])
    project = await _one(session, Project, Project.initiative_id == initiative.id)
    assert await _grants(session, "project", project.id) == {
        ("owner", user_id, None, False)
    }
    assert await _readers(session, guild_id, Tool.project, project, [visitor]) == set()


async def test_the_communitys_own_rows_keep_the_job_alive(
    kitchen, session, monkeypatch
):
    """Every entry an apply writes beats the job's heartbeat — the
    community's own rows as well as each initiative's — so a long restore is
    not taken for one that stopped."""
    beats: list[None] = []

    def counting(beat):
        async def tick() -> None:
            beats.append(None)

        return tick

    monkeypatch.setattr(import_worker, "throttled", counting)
    a = kitchen["a"]
    guild = await _second_community(session, kitchen)
    await _install_community_tools(
        session, await session.get(Guild, guild), await session.get(User, a)
    )
    _, result = await _restore(session, guild, a, kitchen["bundle"])

    with zipfile.ZipFile(kitchen["bundle"]) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["assets"] == []
    community = [e for e in result["entries"] if e["path"].startswith("guild/")]
    assert community and all(e["status"] == "created" for e in community)
    assert len(beats) == len(manifest["entries"])


async def test_activity_too_big_for_one_file_comes_back_from_its_parts(
    kitchen, client, session, tmp_path, monkeypatch
):
    """A scope's activity bigger than one part is written in parts an import
    reads whole, every part the same entry type, and comes back as one file
    would: a reply finds the comment it answers in an earlier part, and a
    reaction read before its comment is written waits for the end of the job.
    """
    from app.services.export import backup_extras as export_extras
    from app.services.platform import rules

    # The fixture exported this community a moment ago.
    await rules.put(session, "community_export_cooldown_hours", 0)
    await session.commit()
    monkeypatch.setattr(export_extras, "PART_BUDGET_BYTES", 300)
    bundle = await _export(client, kitchen["acting"], tmp_path)
    with zipfile.ZipFile(bundle) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        parts = [
            entry["path"]
            for entry in manifest["entries"]
            if entry["type"] == "initiative-activity"
            and entry.get("initiative_id") is not None
        ]
        bodies = {path: archive.read(path).decode() for path in parts}
    assert len(parts) > 2
    assert len(set(parts)) == len(parts)
    # The thread is cut between the comment and its reply, and the reaction
    # to the comment is read apart from it.
    holding = {
        text: next(path for path, body in bodies.items() if text in body)
        for text in ('"Finally"', '"Agreed"', "\N{THUMBS UP SIGN}")
    }
    assert holding['"Finally"'] != holding['"Agreed"']
    assert holding['"Finally"'] != holding["\N{THUMBS UP SIGN}"]

    a, planner, cook = kitchen["a"], kitchen["planner"], kitchen["cook"]
    initiative, result = await _restore(
        session,
        kitchen["guild"],
        a,
        bundle,
        people_map={kitchen["cook_handle"]: cook},
    )
    assert not [e for e in result["entries"] if e["status"] == "failed"]
    post = await _one(
        session, Post, Post.initiative_id == initiative.id, Post.name == "Oven is fixed"
    )
    assert post.created_by == cook
    assert post.published_at == kitchen["published"]
    thread = list(
        await session.exec(
            select(Comment)
            .where(Comment.subject_type == "post", Comment.subject_id == post.id)
            .order_by(col(Comment.created_at))
        )
    )
    assert [(c.content, c.created_by) for c in thread] == [
        ("Finally", planner),
        ("Agreed", a),
    ]
    assert thread[1].parent_comment_id == thread[0].id
    reactions = {
        (r.target_type, r.target_id, r.created_by, r.emoji)
        for r in await session.exec(
            select(Reaction).where(col(Reaction.target_id).in_([post.id, thread[0].id]))
        )
    }
    assert reactions == {
        ("post", post.id, planner, "\N{FIRE}"),
        ("comment", thread[0].id, cook, "\N{THUMBS UP SIGN}"),
    }
