"""Email received at a community's addresses becomes its members' work."""

from __future__ import annotations

import base64
import functools
from datetime import UTC, datetime
from email.message import EmailMessage

import authheaders
import dkim
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.messages import EmailMessages
from app.db import cohorts
from app.db.request_context import SystemGuild
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityRole
from app.services import inbound_email
from app.services.tenant import plugin_hooks
from app.testing import create_calendar, create_guild_plugin, create_user
from app.testing.factories import SEEDED_ADDRESS_ATTR, guild_administration
from app.testing.schema_harness import route_session_to_guild

DOMAIN = "in.example.com"

#: The sender check itself, before the fixture below stands in for it.
DMARC_PASSES = inbound_email.dmarc_passes

INVITE = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Tests//EN
METHOD:{method}
BEGIN:VEVENT
UID:standup-1@example.com
DTSTART:20270105T150000Z
DTEND:20270105T153000Z
SUMMARY:{summary}
END:VEVENT
END:VCALENDAR
"""

WEEKLY = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Tests//EN
METHOD:REQUEST
BEGIN:VEVENT
UID:weekly-1@example.com
{dates}
SUMMARY:Weekly sync
END:VEVENT
END:VCALENDAR
"""


@pytest.fixture(autouse=True)
def receives_email(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "INBOUND_EMAIL_DOMAIN", DOMAIN)
    # DMARC is the sending domain's DNS; these messages come from nowhere.
    monkeypatch.setattr(inbound_email, "dmarc_passes", lambda *a, **k: True)


def _email(sender: str, to: str, subject: str, body: str, **headers: str) -> bytes:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    for name, value in headers.items():
        message[name.replace("_", "-")] = value
    message.set_content(body)
    return message.as_bytes()


def _invite(
    sender: str,
    to: str,
    *,
    method: str = "REQUEST",
    summary: str = "Weekly sync",
    calendar: str | None = None,
) -> bytes:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = summary
    message.set_content("You're invited.")
    message.add_attachment(
        (calendar or INVITE.format(method=method, summary=summary)).encode(),
        maintype="text",
        subtype="calendar",
        filename="invite.ics",
    )
    return message.as_bytes()


def _address(user) -> str:
    """The address the factory signed the account up with."""
    return getattr(user, SEEDED_ADDRESS_ATTR)


async def _deliver(raw: bytes, to: str) -> None:
    route = await inbound_email.find_route(to)
    await inbound_email.receive(raw, [route], mail_from="", ip=None, helo="mx")


async def _community(session: AsyncSession, client, acting_user, **actor):
    """A superadmin's community whose plan includes email, named ``acme``."""
    a = await acting_user(guild_role=CommunityRole.superadmin, **actor)
    await guild_administration(session, a.guild, email_enabled=True)
    response = await client.put(
        a.g("/email/"), json={"mail_name": "Acme"}, headers=a.headers
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"domain": DOMAIN, "enabled": True, "mail_name": "acme"}
    return a


async def test_a_members_email_becomes_a_task_and_a_reply_a_comment(
    session: AsyncSession, client, acting_user
):
    from app.models.tenant.comment import Comment
    from app.models.tenant.task import Task

    a = await _community(session, client, acting_user, initiative=True, project=True)
    response = await client.put(
        a.g("/email/addresses"),
        json={"name": "orders", "project_id": a.project.id},
        headers=a.headers,
    )
    assert response.status_code == 204, response.text
    to = f"orders@acme.{DOMAIN}"

    first = _email(
        _address(a.user),
        to,
        "Order #42 is late",
        "It ships Friday.",
        Message_ID="<m1@x>",
    )
    await _deliver(first, to)
    # A retry of the same email makes nothing new.
    await _deliver(first, to)
    await _deliver(
        _email(
            _address(a.user), to, "Re: Order #42", "Now Monday.", In_Reply_To="<m1@x>"
        ),
        to,
    )

    await route_session_to_guild(session, a.guild.id)
    [task] = (
        await session.exec(select(Task).where(Task.project_id == a.project.id))
    ).all()
    assert (task.title, task.email_message_id) == ("Order 42 is late", "m1@x")
    assert task.description == "It ships Friday."
    [comment] = (
        await session.exec(
            select(Comment).where(
                Comment.subject_type == "task", Comment.subject_id == task.id
            )
        )
    ).all()
    assert (comment.content, comment.created_by) == ("Now Monday.", a.user.id)


async def test_mail_from_anyone_but_a_member_is_refused(
    session: AsyncSession, client, acting_user
):
    a = await _community(session, client, acting_user, initiative=True, project=True)
    await client.put(
        a.g("/email/addresses"),
        json={"name": "orders", "project_id": a.project.id},
        headers=a.headers,
    )
    to = f"orders@acme.{DOMAIN}"
    stranger = await create_user(session)

    with pytest.raises(inbound_email.Refused) as refused:
        await _deliver(_email(_address(stranger), to, "Hi", "Hello"), to)
    assert refused.value.reply == inbound_email.NOT_ALLOWED
    with pytest.raises(inbound_email.Refused) as refused:
        await _deliver(_email("nobody@nowhere.example", to, "Hi", "Hello"), to)
    assert refused.value.reply == inbound_email.NOT_ALLOWED


def test_the_sender_check_passes_mail_signed_for_its_from_domain(
    monkeypatch: pytest.MonkeyPatch,
):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    records: dict[str, str | bytes] = {
        # DKIM reads its record as bytes, DMARC as text.
        "s1._domainkey.sender.example": b"v=DKIM1; k=rsa; p="
        + base64.b64encode(public),
        "_dmarc.sender.example": "v=DMARC1; p=reject",
    }

    def dns(name: str | bytes, timeout: int = 5) -> str | bytes | None:
        name = name.decode() if isinstance(name, bytes) else name
        return records.get(name.rstrip("."))

    monkeypatch.setattr(
        authheaders,
        "authenticate_message",
        functools.partial(authheaders.authenticate_message, dnsfunc=dns),
    )
    raw = _email("pat@sender.example", f"orders@acme.{DOMAIN}", "Hi", "Hello")
    signed = (
        dkim.sign(
            raw,
            b"s1",
            b"sender.example",
            private,
            include_headers=[b"from", b"to", b"subject"],
        )
        + raw
    )

    assert DMARC_PASSES(signed, ip=None, mail_from="", helo="mx")
    assert not DMARC_PASSES(raw, ip=None, mail_from="", helo="mx")


async def test_mail_failing_the_sender_check_is_refused(
    monkeypatch: pytest.MonkeyPatch,
):
    to = f"orders@acme.{DOMAIN}"
    two_senders = _email("pat@sender.example, sam@sender.example", to, "Hi", "Hello")
    with pytest.raises(inbound_email.Refused) as refused:
        await inbound_email.receive(two_senders, [], mail_from="", ip=None, helo="mx")
    assert refused.value.reply == inbound_email.UNVERIFIED

    monkeypatch.setattr(inbound_email, "dmarc_passes", lambda *a, **k: False)
    with pytest.raises(inbound_email.Refused) as refused:
        await inbound_email.receive(
            _email("pat@sender.example", to, "Hi", "Hello"),
            [],
            mail_from="",
            ip=None,
            helo="mx",
        )
    assert refused.value.reply == inbound_email.UNVERIFIED


def test_attachments_and_inline_images_are_found_however_deep():
    message = EmailMessage()
    message.set_content("See the picture.")
    message.add_alternative('<p><img src="cid:pic@x"></p>', subtype="html")
    html = message.get_payload()[1]
    html.add_related(b"\x89PNG\r\n", "image", "png", cid="<pic@x>")
    message.add_attachment(
        b"%PDF-1.4", maintype="application", subtype="pdf", filename="order.pdf"
    )

    assert [
        part.get_content_type() for part, _data in inbound_email._attachments(message)
    ] == ["image/png", "application/pdf"]


async def test_an_address_takes_mail_only_while_it_is_the_communitys(
    session: AsyncSession, client, acting_user
):
    a = await _community(session, client, acting_user, initiative=True, project=True)
    await client.put(
        a.g("/email/addresses"),
        json={"name": "orders", "project_id": a.project.id},
        headers=a.headers,
    )
    assert (await inbound_email.find_route(f"Orders@ACME.{DOMAIN}")).project_id == (
        a.project.id
    )
    for unknown in (f"nobody@acme.{DOMAIN}", f"orders@other.{DOMAIN}", "a@b.c"):
        with pytest.raises(inbound_email.Refused):
            await inbound_email.find_route(unknown)

    # The name it moves off is still its own, and takes no more mail.
    await client.put(a.g("/email/"), json={"mail_name": "acme-co"}, headers=a.headers)
    with pytest.raises(inbound_email.Refused):
        await inbound_email.find_route(f"orders@acme.{DOMAIN}")
    assert await inbound_email.find_route(f"orders@acme-co.{DOMAIN}")

    # Another community cannot take it.
    b = await acting_user(guild_role=CommunityRole.superadmin)
    await guild_administration(session, b.guild, email_enabled=True)
    response = await client.put(
        b.g("/email/"), json={"mail_name": "acme"}, headers=b.headers
    )
    assert response.status_code == 409
    assert response.json()["detail"] == EmailMessages.MAIL_NAME_TAKEN

    # Off the plan, it takes nothing.
    await guild_administration(session, a.guild, email_enabled=False)
    with pytest.raises(inbound_email.Refused):
        await inbound_email.find_route(f"orders@acme-co.{DOMAIN}")


async def test_a_mail_name_waits_for_a_plan_that_includes_email(client, acting_user):
    a = await acting_user(guild_role=CommunityRole.superadmin)
    response = await client.put(
        a.g("/email/"), json={"mail_name": "acme"}, headers=a.headers
    )
    assert response.status_code == 403
    assert response.json()["detail"] == EmailMessages.EMAIL_NOT_ENTITLED


async def test_invites_forwarded_to_a_calendar_make_change_and_remove_its_event(
    session: AsyncSession, client, acting_user
):
    from app.models.tenant.calendar_event import CalendarEvent

    a = await _community(session, client, acting_user, initiative=True)
    calendar = await create_calendar(session, a.initiative, a.user)
    response = await client.put(
        a.g("/email/addresses"),
        json={"name": "team", "calendar_id": calendar.id},
        headers=a.headers,
    )
    assert response.status_code == 204, response.text
    to = f"team@acme.{DOMAIN}"

    await _deliver(_invite(_address(a.user), to, summary="Standup"), to)
    await _deliver(_invite(_address(a.user), to, summary="Daily standup"), to)

    guild_id, calendar_id = a.guild.id, calendar.id

    async def events() -> list[CalendarEvent]:
        await route_session_to_guild(session, guild_id)
        return list(
            (
                await session.exec(
                    select(CalendarEvent)
                    .where(
                        CalendarEvent.calendar_id == calendar_id,
                        col(CalendarEvent.deleted_at).is_(None),
                    )
                    .execution_options(populate_existing=True)
                )
            ).all()
        )

    [event] = await events()
    assert (event.title, event.ical_uid) == ("Daily standup", "standup-1@example.com")

    await _deliver(
        _invite(_address(a.user), to, method="CANCEL", summary="Daily standup"), to
    )
    assert await events() == []

    with pytest.raises(inbound_email.Refused) as refused:
        await _deliver(_email(_address(a.user), to, "No invite", "Just words"), to)
    assert refused.value.reply == inbound_email.NO_INVITE


async def test_an_invite_for_one_date_of_a_series_changes_that_date(
    session: AsyncSession, client, acting_user
):
    from app.models.tenant.calendar_event import CalendarEvent

    a = await _community(session, client, acting_user, initiative=True)
    calendar = await create_calendar(session, a.initiative, a.user)
    await client.put(
        a.g("/email/addresses"),
        json={"name": "team", "calendar_id": calendar.id},
        headers=a.headers,
    )
    to = f"team@acme.{DOMAIN}"
    guild_id, calendar_id, sender = a.guild.id, calendar.id, _address(a.user)

    await _deliver(
        _invite(
            sender,
            to,
            calendar=WEEKLY.format(
                dates="DTSTART:20270105T150000Z\nDTEND:20270105T153000Z\n"
                "RRULE:FREQ=WEEKLY;COUNT=4"
            ),
        ),
        to,
    )
    # The second week moves, then moves again.
    for start in ("170000", "180000"):
        await _deliver(
            _invite(
                sender,
                to,
                calendar=WEEKLY.format(
                    dates="RECURRENCE-ID:20270112T150000Z\n"
                    f"DTSTART:20270112T{start}Z\nDTEND:20270112T{start[:2]}3000Z"
                ),
            ),
            to,
        )

    await route_session_to_guild(session, guild_id)
    events = (
        await session.exec(
            select(CalendarEvent)
            .where(
                CalendarEvent.calendar_id == calendar_id,
                col(CalendarEvent.deleted_at).is_(None),
            )
            .order_by(col(CalendarEvent.id))
        )
    ).all()
    [series, moved] = events
    assert series.recurrence and series.start_at == datetime(2027, 1, 5, 15, tzinfo=UTC)
    assert (moved.series_id, moved.original_start, moved.start_at) == (
        series.id,
        datetime(2027, 1, 12, 15, tzinfo=UTC),
        datetime(2027, 1, 12, 18, tzinfo=UTC),
    )


async def test_mail_to_a_plugins_address_waits_for_its_email_hook(
    session: AsyncSession, client, acting_user
):
    from app.models.tenant.plugin_hook_delivery import PluginHookDelivery

    a = await _community(session, client, acting_user)
    plugin = await create_guild_plugin(
        session,
        a.guild,
        a.user,
        definition={"plugin_kind": "service", "email": {}},
    )
    response = await client.put(
        a.g(f"/plugins/{plugin.id}/email-address"),
        json={"name": "shop"},
        headers=a.headers,
    )
    assert response.status_code == 204, response.text
    to = f"shop@acme.{DOMAIN}"
    raw = _email(_address(a.user), to, "Invoice", "Attached.")

    await _deliver(raw, to)
    await _deliver(raw, to)
    guild_id, install_id, member_id = a.guild.id, plugin.id, a.user.id

    async def queued() -> list[PluginHookDelivery]:
        await route_session_to_guild(session, guild_id)
        return list(
            (
                await session.exec(
                    select(PluginHookDelivery)
                    .where(PluginHookDelivery.install_id == install_id)
                    .execution_options(populate_existing=True)
                )
            ).all()
        )

    [waiting] = await queued()
    assert (waiting.member_id, waiting.body, waiting.attempts) == (member_id, raw, 0)

    # Its plug-in is not live here, so the sweep leaves it waiting.
    async with cohorts.system_session(guild_id) as worker:
        await set_rls_context(worker, SystemGuild(guild_id))
        await plugin_hooks.run_due(worker, guild_id)
    [waiting] = await queued()
    assert (waiting.body, waiting.attempts) == (raw, 1)
