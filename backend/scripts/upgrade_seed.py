"""Fill a database with one community's worth of content, using the checkout's
own test factories.

Run from the ``backend/`` directory of *any* release checkout, with that
release's environment: ``python <path>/upgrade_seed.py``. Every name it imports
is resolved in that release, so the rows are the ones that release writes —
which is what an upgrade from it has to carry. It is kept to the factories
every supported release has; ``upgrade_from_release.py`` runs it against the
release an upgrade starts from, and against the current tree.

The connection is the database owner, as the test suite's is:
``DATABASE_URL_BOOTSTRAP`` where the logins are given explicitly, and
``DATABASE_URL`` where one owner URL is all the app is given: the factories write shared and guild tables directly, the way
fixtures do, rather than through a request.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

import app.models.platform.guild as guild_models
from app import testing
from app.testing import (
    TOOL_FACTORIES,
    checklist_items,
    create_calendar_event,
    create_comment,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_initiative_member,
    create_project,
    create_property_definition,
    create_reaction,
    create_tag,
    create_task,
    create_upload,
    create_user,
    create_wiki_page,
    enable_all_tools,
)
from app.testing.schema_harness import install_guild_routing

CommunityRole = guild_models.CommunityRole


async def plans_set_by_billing(session: AsyncSession) -> bool:
    """Whether the database holds this deployment's plans to its billing
    service (``public.billing_managed()``), as the last boot rendered it."""
    connection = await session.connection()
    if not (
        await connection.exec_driver_sql(
            "SELECT to_regprocedure('public.billing_managed()') IS NOT NULL"
        )
    ).scalar():
        return False
    return bool(
        (await connection.exec_driver_sql("SELECT public.billing_managed()")).scalar()
    )


async def seed(session: AsyncSession) -> None:
    owner = await create_user(session)
    member = await create_user(session)
    # The factory grants a community every sign-in option as the deployment.
    # Where billing sets plans, those are billing's to grant, and the database
    # refuses the deployment's rows, so the community is made holding none, as
    # a new one there is.
    by_billing = {"auth_options": []} if await plans_set_by_billing(session) else {}
    guild = await create_guild(session, creator=owner, **by_billing)
    await create_guild_membership(session, user=member, guild=guild)
    await create_guild_membership(
        session, user=await create_user(session), guild=guild, role=CommunityRole.admin
    )

    initiative = await create_initiative(session, guild, owner)
    await create_initiative_member(session, initiative, member)
    initiative = await enable_all_tools(session, initiative)

    # One of every tool, from the registry, so a tool added later is seeded
    # without an edit here.
    tools = {
        tool: await factory(session, initiative, owner)
        for tool, factory in TOOL_FACTORIES.items()
    }
    by_name = {tool.value: entity for tool, entity in tools.items()}

    project = await create_project(session, initiative, owner)
    task = await create_task(
        session,
        project,
        assignees=[member],
        checklist=checklist_items("first", "second"),
    )
    # Where tags hold values an initiative's own field is a tag, so the task's
    # property is its project's; a release before them seeds the initiative's
    # field, which the upgrade makes a tag.
    tags_hold_values = "initiative" in inspect.signature(create_tag).parameters
    definition = await create_property_definition(
        session, initiative, project=project if tags_hold_values else None
    )
    await testing.create_property_value(session, task, definition, value_text="seeded")

    file = await testing.create_file(session, initiative, member)
    comment = await create_comment(session, member, task=task)
    await create_comment(session, owner, file=file)
    await create_reaction(session, owner, comment=comment)

    await create_tag(session, guild)
    await create_upload(session, guild, owner)
    if "queue" in by_name:
        # A release with queues gives the upgrade an item to make a task of.
        await testing.create_queue_item(session, by_name["queue"])
    if "counter_group" in by_name:
        # A release with built-in counters gives the upgrade a counter to
        # carry into the Counters plug-in.
        await testing.create_counter(session, by_name["counter_group"])
    else:
        # Where Counters is a plug-in, the community installs it, so every
        # community holds the tool an upgraded one's counters became.
        await testing.install_counters(session, guild.id, owner.id, {initiative.id})
        await testing.add_counter(session, guild.id, initiative.id)
    await create_calendar_event(session, by_name["calendar"], owner)
    await create_wiki_page(session, by_name["wiki"], owner)

    # Repeats and an all-day event, so an upgrade has them to carry.
    monday = datetime(2026, 10, 4, 22, 30, tzinfo=UTC)
    task_repeat = event_repeat = "RRULE:FREQ=WEEKLY;BYDAY=SU"
    await create_task(session, project, due_date=monday, recurrence=task_repeat)
    await create_calendar_event(
        session,
        by_name["calendar"],
        owner,
        start_at=monday,
        end_at=monday + timedelta(hours=1),
        recurrence=event_repeat,
    )
    await create_calendar_event(
        session,
        by_name["calendar"],
        owner,
        all_day=True,
        start_at=monday,
        end_at=monday + timedelta(hours=23, minutes=59, seconds=59),
    )


async def hand_ai_to_the_communities(session: AsyncSession) -> None:
    """Where the release still has a deployment-wide AI mode, set it to
    ``community``, the mode whose upgrade has the most to carry: every
    community keeps its own connections, and the operator's are turned off
    ("AI is a switch", 20261129_0623). A release from before 20261029_0559
    keeps the mode on ``app_settings``; one from then until 0623 keeps it as a
    platform rule; from 0623 on there is no mode, and nothing to set."""
    connection = await session.connection()
    column = (
        await connection.exec_driver_sql(
            "SELECT 1 FROM information_schema.columns"
            " WHERE table_schema = 'public' AND table_name = 'app_settings'"
            " AND column_name = 'ai_config_mode'"
        )
    ).scalar()
    if column:
        updated = await connection.exec_driver_sql(
            "UPDATE public.app_settings SET ai_config_mode = 'community' WHERE id = 1"
        )
        if updated.rowcount != 1:
            raise RuntimeError("app_settings has no row 1 to hand AI to communities")
    elif (
        await connection.exec_driver_sql(
            "SELECT to_regclass('public.rule_choices') IS NOT NULL"
        )
    ).scalar() and (
        await connection.exec_driver_sql(
            "SELECT 1 FROM public.rule_choices"
            " WHERE key = 'ai_config_mode' AND value = 'community'"
        )
    ).scalar():
        await connection.exec_driver_sql(
            "DELETE FROM public.platform_rules WHERE key = 'ai_config_mode'"
        )
        await connection.exec_driver_sql(
            "INSERT INTO public.platform_rules (key, choice, updated_at)"
            " VALUES ('ai_config_mode', 'community', now())"
        )
    await session.commit()


async def main() -> None:
    install_guild_routing()
    engine = create_async_engine(
        os.environ.get("DATABASE_URL_BOOTSTRAP") or os.environ["DATABASE_URL"]
    )
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await seed(session)
            await hand_ai_to_the_communities(session)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
