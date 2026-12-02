"""Filing a ticket: who may ask for help, where it lands, what each stream
offers, and what happens when nobody is set up to receive it.

Reports are filed through the same route; what becomes of them is
``tenant_endpoints/moderation_test.py``'s."""

from __future__ import annotations

import json

import pytest
from sqlmodel import select

from app.core.intake import IntakeStream, meta
from app.core.messages import SupportMessages, TicketMessages
from app.core.rules import SetBy
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.platform.app_setting import AppSetting
from app.models.platform.guild import CommunityRole
from app.models.tenant.comment import Comment, CommentAudience, said_on
from app.models.tenant.intake import IntakeBinding, IntakeCase
from app.models.tenant.task import Task, TaskStatus, TaskStatusCategory
from app.services.platform import rules
from app.testing import (
    create_guild,
    create_initiative,
    create_project,
    create_user,
    make_operations_community,
)

TICKETS = "/api/v1/me/tickets"

#: The device and page a filing was sent from, as a client sends it.
DEVICE = {
    "app_version": "0.70.0",
    "platform": "web",
    "locale": "en-GB",
    "theme": "dark",
    "route": "/c/$communityId/i/$initiativeId",
    "viewport": "md",
}


async def _ask(client, actor, guild_id, **body):
    payload = {
        "stream": "support",
        "community_id": guild_id,
        "subject": "Cannot open a project",
        "body": "It spins forever.",
    }
    payload.update(body)
    return await client.post(
        TICKETS, data={"payload": json.dumps(payload)}, headers=actor.headers
    )


async def _offered(client, actor, guild_id=None) -> dict:
    """What every stream offers ``actor``, standing in ``guild_id``."""
    params = {} if guild_id is None else {"community_id": guild_id}
    response = await client.get(
        f"{TICKETS}/availability", params=params, headers=actor.headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _offer(answer: dict) -> dict:
    """What a stream offers, less what it takes as attachments and the topics
    its form lists."""
    return {
        key: value for key, value in answer.items() if key not in {"evidence", "types"}
    }


async def _set_contacts(session, *, general=None, **streams) -> None:
    """Who to contact, the way the Intake page's contacts card writes it."""
    await set_rls_context(session, Unattributed())
    row = (await session.exec(select(AppSetting).where(AppSetting.id == 1))).first()
    if row is None:
        row = AppSetting(id=1)
    row.intake_general_contact = general
    row.intake_contacts = streams
    session.add(row)
    await session.commit()


async def _set_support(session, guild_id: int, enabled: bool) -> None:
    """Grant the entitlement, the way the operator's Guilds tab does."""
    await set_rls_context(session, Unattributed())
    await rules.put(
        session, "help_requests", enabled, guild_id=guild_id, set_by=SetBy.deployment
    )
    await session.commit()


@pytest.fixture
async def operations(session):
    """A deployment with somewhere for support cases to go."""
    staff = await create_user(session)
    ops_guild = await create_guild(session, creator=staff)
    ops_initiative = await create_initiative(session, ops_guild, staff)
    ops_project = await create_project(session, ops_initiative, staff)

    await make_operations_community(session, ops_guild.id)

    await set_rls_context(session, SystemGuild(ops_guild.id))
    session.add(IntakeBinding(stream=IntakeStream.support, project_id=ops_project.id))
    await session.commit()
    await set_rls_context(session, Unattributed())
    return {
        "guild": ops_guild,
        "initiative": ops_initiative,
        "project": ops_project,
        "staff": staff,
    }


async def test_with_nothing_bound_a_member_is_pointed_at_an_address(
    client, session, acting_user
):
    """Support is off until the operator turns it on: the deployment that
    would receive the requests decides it is staffing them, not a community
    admin. Where nothing is set up to receive a stream, its address is the way
    to reach the people who run the deployment — the stream's own, else the
    general one, never another stream's; feedback goes to Initiative Cloud
    instead, from any other server. A report is always a form, since a
    community's own content goes to its own moderators, with the address
    beside it for a report the platform would have to take. Support that is
    on with nothing bound says so when asked, rather than thanking the asker
    for a request that reached nobody, and offers no form that would refuse."""
    member = await acting_user(guild_role=CommunityRole.member)
    response = await _ask(client, member, member.guild.id)
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == SupportMessages.NOT_AVAILABLE

    await _set_contacts(
        session, general="ops@example.org", security="security@example.org"
    )
    offered = await _offered(client, member, member.guild.id)
    assert _offer(offered["security"]) == {
        "mode": "email",
        "contact": "security@example.org",
    }
    assert _offer(offered["support"]) == {"mode": "email", "contact": "ops@example.org"}
    assert _offer(offered["feedback"]) == {"mode": "cloud", "contact": None}

    await _set_contacts(session, moderation="trust@example.org")
    offered = await _offered(client, member)
    assert _offer(offered["moderation"]) == {
        "mode": "form",
        "contact": "trust@example.org",
    }

    await _set_contacts(session)
    await _set_support(session, member.guild.id, True)
    response = await _ask(client, member, member.guild.id)
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == SupportMessages.NOWHERE_TO_SEND
    offered = await _offered(client, member, member.guild.id)
    assert _offer(offered["support"]) == {"mode": "none", "contact": None}


async def test_who_may_ask_about_what_and_from_where(
    client, session, acting_user, operations
):
    """Their own account is a member's to ask about wherever support is taken;
    the community, only once the operator takes help requests from it too, and
    only from a community they are in, asked as them. A request must be more
    than blank, and a question about a community must name it. A copy of a
    community's data, or its erasure, is asked for by whoever holds its seat —
    not by any admin, and not by its members — once the community takes help
    requests."""
    member = await acting_user(guild_role=CommunityRole.member)
    outsider = await acting_user(guild_role=CommunityRole.member)
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=seat.guild)

    offered = (await _offered(client, member, member.guild.id))["support"]
    assert offered["mode"] == "form"
    assert offered["types"] == ["account", "billing", "other"]
    await _set_support(session, member.guild.id, True)
    offered = (await _offered(client, member, member.guild.id))["support"]
    assert offered["types"] == ["account", "community", "billing", "other"]

    # The guild gate, which is not this endpoint's to re-decide.
    offered = await _offered(client, outsider, member.guild.id)
    assert "community" not in offered["support"]["types"]
    response = await _ask(client, outsider, member.guild.id)
    assert response.status_code == 403, response.text

    # Whitespace is characters, so the length bound alone would admit a case
    # whose title and description are blank on the board.
    response = await _ask(client, member, member.guild.id, subject="   ", body="\t\n ")
    assert response.status_code == 422, response.text
    response = await _ask(client, member, None, type="community")
    assert response.status_code == 422, response.text

    response = await _ask(client, seat, seat.guild.id, type="data_request")
    assert response.status_code == 403, response.text
    await _set_support(session, seat.guild.id, True)

    offered = (await _offered(client, admin, seat.guild.id))["support"]
    assert "data_request" not in offered["types"]
    refused = await _ask(client, admin, seat.guild.id, type="data_request")
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == SupportMessages.NOT_AVAILABLE

    offered = (await _offered(client, seat, seat.guild.id))["support"]
    assert "data_request" in offered["types"]
    taken = await _ask(client, seat, seat.guild.id, type="data_request")
    assert taken.status_code == 202, taken.text

    await set_rls_context(session, SystemGuild(operations["guild"].id))
    case = (await session.exec(select(IntakeCase))).one()
    assert case.topic == "data_request"
    assert case.filer_user_id == seat.user.id


async def test_the_case_is_connected_to_who_asked_and_opens_with_their_words(
    client, session, acting_user, operations
):
    """Every member may ask, not only an admin: the person who needs help is
    rarely the person who administers anything. The asker is recorded as the
    case's filer, with their subject, trimmed on the way in, and the case
    names who asked and where from, so whoever picks it up can reach them.
    What they wrote opens the case under their name, said to them — the start
    of the conversation with them rather than a description somebody
    rewrites. The device they asked from goes to the team, in the description.
    A question about their own account needs no community and records none,
    even when one is named beside it. One account holds only so many open
    cases, read from the cases themselves, so closing one makes room at
    once."""
    from app.models.tenant.metadata import MetadataDefinition, MetadataValue

    member = await acting_user(guild_role=CommunityRole.member)
    await _set_support(session, member.guild.id, True)
    response = await _ask(
        client,
        member,
        member.guild.id,
        subject="Lost my phone",
        body="Help.",
        context=DEVICE,
    )
    assert response.status_code == 202, response.text
    assert response.json()["accepted"] is True
    response = await _ask(client, member, member.guild.id, subject="  Padded  ")
    assert response.status_code == 202, response.text

    asker = await acting_user(guild_role=CommunityRole.member)
    for guild_id, topic in ((None, "account"), (asker.guild.id, "billing")):
        response = await _ask(client, asker, guild_id, type=topic)
        assert response.status_code == 202, response.text

    await set_rls_context(session, SystemGuild(operations["guild"].id))
    connected, padded, account, billing = (
        await session.exec(select(IntakeCase).order_by(IntakeCase.id))
    ).all()
    assert connected.stream == IntakeStream.support.value
    assert connected.filer_user_id == member.user.id
    assert connected.filer_subject == "Lost my phone"
    task = (await session.exec(select(Task).where(Task.id == connected.task_id))).one()
    assert task.title == "Lost my phone"
    assert task.project_id == operations["project"].id
    values = (
        await session.exec(
            select(MetadataValue).where(
                MetadataValue.entity_type == "task",
                MetadataValue.entity_id == connected.task_id,
            )
        )
    ).all()
    held = {int(v.value_number) for v in values if v.value_number is not None}
    assert {member.user.id, member.guild.id} <= held
    for value in DEVICE.values():
        assert f"`{value}`" in task.description
    (opening,) = (
        await session.exec(select(Comment).where(said_on("task", connected.task_id)))
    ).all()
    assert opening.content == "Help."
    assert opening.created_by == member.user.id
    assert opening.audience == CommentAudience.filer
    assert opening.system_kind is None

    task = (await session.exec(select(Task).where(Task.id == padded.task_id))).one()
    assert task.title == "Padded"

    assert account.topic == "account"
    task = (await session.exec(select(Task).where(Task.id == account.task_id))).one()
    assert "community" not in (task.description or "")

    named = dict(
        (
            await session.exec(
                select(MetadataDefinition.name, MetadataValue.value_number)
                .join(
                    MetadataDefinition,
                    MetadataDefinition.id == MetadataValue.property_id,
                )
                .where(
                    MetadataValue.entity_type == "task",
                    MetadataValue.entity_id == billing.task_id,
                )
            )
        ).all()
    )
    assert named["subject_user"] == asker.user.id
    assert "subject_guild" not in named

    cap = meta(IntakeStream.support).max_open_per_filer
    assert cap is not None
    await set_rls_context(session, Unattributed())
    # Two of the member's cases are open already.
    for _ in range(cap - 2):
        assert (await _ask(client, member, member.guild.id)).status_code == 202
    refused = await _ask(client, member, member.guild.id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == TicketMessages.TOO_MANY_OPEN

    await set_rls_context(session, SystemGuild(operations["guild"].id))
    done = (
        await session.exec(
            select(TaskStatus).where(
                TaskStatus.project_id == operations["project"].id,
                TaskStatus.category == TaskStatusCategory.done,
            )
        )
    ).first()
    task = (await session.exec(select(Task).where(Task.id == padded.task_id))).one()
    task.task_status_id = done.id
    session.add(task)
    await session.commit()
    await set_rls_context(session, Unattributed())

    assert (await _ask(client, member, member.guild.id)).status_code == 202


async def test_one_account_can_only_file_so_often(
    client, session, acting_user, operations, monkeypatch
):
    """Every filing is a case somebody works by hand, so one account's run of
    them is held to the stream's declared pace."""
    from dataclasses import replace

    from app.core import intake
    from app.core.rate_limit import limiter

    member = await acting_user(guild_role=CommunityRole.member)
    await _set_support(session, member.guild.id, True)
    monkeypatch.setitem(
        intake.STREAMS,
        IntakeStream.support,
        replace(
            intake.STREAMS[IntakeStream.support],
            filing_rate="2/hour",
            max_open_per_filer=None,
        ),
    )
    monkeypatch.setattr(limiter, "enabled", True)
    limiter.reset()
    try:
        for _ in range(2):
            assert (await _ask(client, member, member.guild.id)).status_code == 202
        refused = await _ask(client, member, member.guild.id)
    finally:
        limiter.reset()

    assert refused.status_code == 429, refused.text
    assert refused.json()["detail"] == TicketMessages.FILING_TOO_FAST
