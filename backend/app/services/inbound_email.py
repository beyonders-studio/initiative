"""Email received at a community's addresses.

A community whose plan includes email (the ``email`` rule) has a mail name,
and its projects, calendars and plug-in installs addresses under it:
``<address>@<mail name>.<INBOUND_EMAIL_DOMAIN>``. An SMTP listener in the app
process takes the mail, on ``INBOUND_SMTP_PORT``, while ``INBOUND_EMAIL_DOMAIN``
is set (:func:`start`).

Every refusal is an SMTP reply, given while the sending server is connected;
nothing is sent back afterwards:

* an address no community has, or one whose community may not receive email
  now, is refused at ``RCPT``;
* an address past :data:`RATE`, counted in its members' messages, is told to
  try later;
* a message whose sender is not a member of the community, proven by DMARC
  passing for its From address, and allowed to do what the address does, is
  refused once it has arrived;
* a failure while saving is told to try later, and the sending server does.

A project's address makes a task from each email, and a comment on the task
from a reply to the email that made it. A calendar's makes events from the
invite an email carries, changes one from a later invite for it, and removes
one an invite cancels. A plug-in install's queues the email for the install
(``plugin_hook_deliveries``), which the community's delivery sweep posts to
its ``email`` hook.

The listener reads the mail names and addresses on the system engine, since it
does not know the sender yet, and does everything else as the sender, routed
into the community through the seam: what an email may make is what that
member may make.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import ssl
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses
from typing import Any

import icalendar
from fastapi import HTTPException
from limits import parse
from pydantic import ValidationError
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.errors import CodedError
from app.core.rate_limit import allowance_left, take_allowance
from app.core.tools import Tool
from app.core.user_input_validators import validate_mail_label
from app.db import cohorts
from app.db.advisory_locks import LockNamespace, advisory_lock
from app.db.query import ids_in
from app.db.request_context import SystemGuild
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityStatus, Guild
from app.models.platform.mail_name import MailName
from app.models.platform.user import User, UserStatus
from app.models.tenant.calendar import Calendar
from app.models.tenant.calendar_event import CalendarEvent
from app.models.tenant.email_address import EmailAddress
from app.models.tenant.guild_setting import GuildSetting
from app.models.tenant.plugin_hook_delivery import (
    DELIVERY_ID_MAX_LENGTH,
    PluginHookDelivery,
)
from app.models.tenant.task import Task
from app.schemas.base import MAX_TITLE_LENGTH, RESERVED_SIGILS
from app.schemas.tenant.task import TaskCreate
from app.services.platform import rules
from app.services.tenant.plugin_hooks import EMAIL_DELIVERY_TTL

logger = logging.getLogger(__name__)

#: The largest message taken.
MAX_MESSAGE_BYTES = 25 * 1024 * 1024

#: The most recipients one message names.
MAX_RECIPIENTS = 20

#: How much mail one address takes.
RATE = parse("100/hour")

UNKNOWN = "550 5.1.1 No such address"
NOT_ALLOWED = "550 5.7.1 The sender may not send to this address"
UNVERIFIED = "550 5.7.1 The sender's address could not be verified"
NO_INVITE = "550 5.6.0 This address takes calendar invites only"
FULL = "552 5.2.2 The community's storage is full"
RATE_REPLY = "451 4.7.1 Too much mail for this address, try again later"
TRY_LATER = "451 4.3.0 Could not take the message now, try again later"
TOO_MANY = "452 4.5.3 Too many recipients"


class Refused(Exception):
    """A message or a recipient refused, with the SMTP reply that says so."""

    def __init__(self, reply: str) -> None:
        super().__init__(reply)
        self.reply = reply


@dataclass(frozen=True)
class Route:
    """Where one recipient's mail goes: an address and what it names."""

    guild_id: int
    name: str
    project_id: int | None
    calendar_id: int | None
    install_id: int | None


def parse_recipient(address: str) -> tuple[str, str] | None:
    """The mail name and the address name of ``address``, when it is one of
    this deployment's addresses."""
    local, at, domain = address.strip().rpartition("@")
    suffix = "." + settings.INBOUND_EMAIL_DOMAIN.lower()
    domain = domain.lower().rstrip(".")
    if not at or not domain.endswith(suffix):
        return None
    mail_name, name = domain.removesuffix(suffix), local.lower()
    try:
        validate_mail_label(mail_name)
        validate_mail_label(name)
    except ValueError:
        return None
    return mail_name, name


async def find_route(recipient: str) -> Route:
    """Where mail to ``recipient`` goes, or :class:`Refused`, which includes
    an address past its rate. Counts nothing: a member's message does
    (:func:`_deliver`)."""
    parsed = parse_recipient(recipient)
    if parsed is None:
        raise Refused(UNKNOWN)
    mail_name, name = parsed
    async with cohorts.system_session(None) as session:
        found = (
            await session.exec(
                select(MailName.guild_id, Guild.status)
                .join(Guild, col(Guild.id) == MailName.guild_id)
                .where(MailName.name == mail_name)
            )
        ).first()
    if found is None or found[1] != CommunityStatus.active:
        raise Refused(UNKNOWN)
    guild_id = found[0]
    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, SystemGuild(guild_id, read_only=True))
        current = (await session.exec(select(GuildSetting.mail_name))).first()
        address = (
            await session.exec(select(EmailAddress).where(EmailAddress.name == name))
        ).first()
        receives = await rules.community_value(session, guild_id, "email")
    # A name the community has moved off, like one it never had, is nobody's.
    if current != mail_name or address is None or not receives:
        raise Refused(UNKNOWN)
    if not await allowance_left(RATE, "inbound_email", f"{guild_id}:{name}"):
        raise Refused(RATE_REPLY)
    return Route(
        guild_id=guild_id,
        name=name,
        project_id=address.project_id,
        calendar_id=address.calendar_id,
        install_id=address.install_id,
    )


# --- The sender -------------------------------------------------------------------


def dmarc_passes(raw: bytes, *, ip: str | None, mail_from: str, helo: str) -> bool:
    """Whether DMARC passes for the message's From address: its DKIM or SPF
    result passes for a domain aligned with it. Blocks on DNS."""
    import authres
    from authheaders import authenticate_message

    header = authenticate_message(
        raw,
        settings.INBOUND_EMAIL_DOMAIN,
        spf=ip is not None,
        dkim=True,
        dmarc=True,
        ip=ip,
        mail_from=mail_from,
        helo=helo,
    )
    results = authres.AuthenticationResultsHeader.parse(header).results
    return any(r.method == "dmarc" and r.result == "pass" for r in results)


def from_address(message: EmailMessage) -> str | None:
    """The message's one From address, lowercased; ``None`` unless it names
    exactly one."""
    headers = [str(value) for value in message.get_all("From") or []]
    addresses = [address for _name, address in getaddresses(headers)]
    if len(addresses) != 1 or "@" not in addresses[0]:
        return None
    return addresses[0].strip().lower()


async def _member_sender(email: str) -> User | None:
    """The active account that signs in with ``email``, read on the system
    engine before anybody is routed."""
    from app.services.auth.addresses import find_user_by_address

    async with cohorts.system_session(None) as session:
        user = await find_user_by_address(session, email)
    return user if user is not None and user.status == UserStatus.active else None


# --- What an email says -------------------------------------------------------------


def _ids(value: str) -> list[str]:
    return re.findall(r"<([^<>\s]+)>", value)


def message_id(message: EmailMessage) -> str | None:
    """The message's own Message-ID, without its angle brackets."""
    ids = _ids(str(message.get("Message-ID") or ""))
    return ids[0] if ids else None


def referenced_ids(message: EmailMessage) -> list[str]:
    """The Message-IDs a reply names: In-Reply-To's, then References'."""
    seen: dict[str, None] = {}
    for header in ("In-Reply-To", "References"):
        for value in _ids(str(message.get(header) or "")):
            seen.setdefault(value, None)
    return list(seen)


def text_of(message: EmailMessage) -> str:
    """The message's words as markdown: its text part, or its HTML reduced to
    text where it has only that."""
    from app.services.import_engine.vikunja_mapping import html_to_markdown

    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    content = part.get_content()
    if part.get_content_subtype() == "html":
        content = html_to_markdown(
            re.sub(
                r"<(head|style|script)\b[^>]*>.*?</\1\s*>",
                "",
                content,
                flags=re.DOTALL | re.IGNORECASE,
            )
        )
    return content.replace("\r\n", "\n").strip()


def title_of(message: EmailMessage, text: str, sender: str) -> str:
    """A task's title: the subject, or the first line of the text, or the
    sender, without the characters a name may not hold."""
    subject = " ".join(str(message.get("Subject") or "").split())
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    for candidate in (subject, first_line, sender):
        kept = "".join(c for c in candidate if c not in RESERVED_SIGILS).strip()
        if kept:
            return kept[:MAX_TITLE_LENGTH]
    return sender


def _attachments(message: EmailMessage) -> Iterator[tuple[EmailMessage, bytes]]:
    """Every attachment and inline image the message carries, however deep
    in its parts: each part but its text and HTML bodies."""
    for part in message.walk():
        if part.is_multipart() or (
            part.get_content_type() in ("text/plain", "text/html")
            and not part.is_attachment()
        ):
            continue
        data = part.get_payload(decode=True)
        if isinstance(data, bytes) and data:
            yield part, data


async def _store_attachments(
    session: AsyncSession, guild_id: int, message: EmailMessage, stored: list[str]
) -> tuple[list[str], dict[str, str]]:
    """Store the message's attachments and inline images as uploads, adding
    each URL to ``stored``. Returns a markdown link to each attachment, and
    each inline image's URL by its Content-ID. A type Initiative refuses is
    left out."""
    from app.services import storage_config
    from app.services.tenant.attachments import (
        StorageQuotaExceededError,
        display_filename,
        enforce_storage_quota,
        new_upload_filename,
        store_upload,
        validate_file,
    )

    kept: list[tuple[EmailMessage, bytes, str, str, str]] = []
    for part, data in _attachments(message):
        name = display_filename(part.get_filename()) or "attachment"
        try:
            content_type, extension = validate_file(data, name)
        except ValueError:
            continue
        kept.append((part, data, name, content_type, extension))
    links: list[str] = []
    inline: dict[str, str] = {}
    if not kept:
        return links, inline
    await storage_config.ensure_storage_config_fresh(session)
    for part, data, name, content_type, extension in kept:
        url = await store_upload(
            session,
            guild_id=guild_id,
            filename=new_upload_filename(extension),
            data=data,
            content_type=content_type,
        )
        stored.append(url)
        content_id = _ids(str(part.get("Content-ID") or ""))
        if content_id:
            inline[content_id[0]] = url
        else:
            shown = name.replace("[", "(").replace("]", ")")
            image = "!" if content_type.startswith("image/") else ""
            links.append(f"{image}[{shown}]({url})")
    try:
        await enforce_storage_quota(
            session,
            guild_id=guild_id,
            incoming_bytes=sum(len(data) for _part, data, *_rest in kept),
        )
    except StorageQuotaExceededError:
        raise Refused(FULL)
    return links, inline


async def _markdown(
    session: AsyncSession,
    guild_id: int,
    message: EmailMessage,
    text: str,
    stored: list[str],
) -> str:
    """The message's words with its attachments stored and linked at the end,
    and its inline images pointed at their uploads."""
    links, inline = await _store_attachments(session, guild_id, message, stored)
    for content_id, url in inline.items():
        text = text.replace(f"cid:{content_id}", url)
    return "\n\n".join(piece for piece in (text, "\n".join(links)) if piece)


# --- Where it goes ------------------------------------------------------------------


async def _into_project(
    session: AsyncSession,
    context: Any,
    sender: User,
    address: str,
    route: Route,
    message: EmailMessage,
    stored: list[str],
) -> None:
    """A task from a new email; a comment on the task from a reply to it.
    ``address`` is the sender's, from its From header; each file stored is
    added to ``stored``."""
    from app.services.tenant import comments, required_fields, task_creation

    assert route.project_id is not None
    text = text_of(message)
    if refs := referenced_ids(message):
        task = (
            await session.exec(
                select(Task)
                .where(
                    Task.project_id == route.project_id,
                    ids_in(col(Task.email_message_id), refs),
                )
                .order_by(col(Task.id))
                .limit(1)
            )
        ).first()
        if task is not None:
            assert task.id is not None
            content = await _markdown(session, route.guild_id, message, text, stored)
            await comments.create_comment(
                session,
                author=sender,
                guild_id=route.guild_id,
                content=content or title_of(message, text, address),
                subject=("task", task.id),
            )
            return
    own_id = message_id(message)
    if own_id is not None:
        made = (
            await session.exec(
                select(Task.id).where(
                    Task.project_id == route.project_id,
                    Task.email_message_id == own_id,
                )
            )
        ).first()
        if made is not None:
            return  # a retry of an email already taken
    try:
        task_in = TaskCreate(
            project_id=route.project_id,
            title=title_of(message, text, address),
            description=(
                await _markdown(session, route.guild_id, message, text, stored) or None
            ),
        )
    except ValidationError:
        raise Refused(NOT_ALLOWED)
    task = await task_creation.insert_task(session, task_in, sender, context)
    task.email_message_id = own_id
    session.add(task)
    await required_fields.refuse_missing(session, context, task)


def _invites(message: EmailMessage) -> list[str]:
    """The iCalendar objects the message carries: its ``text/calendar`` parts
    and ``.ics`` attachments."""
    found: list[str] = []
    for part in message.walk():
        if part.is_multipart():
            continue
        name = (part.get_filename() or "").lower()
        if part.get_content_type() != "text/calendar" and not name.endswith(".ics"):
            continue
        data = part.get_payload(decode=True)
        if isinstance(data, bytes) and data:
            found.append(data.decode(part.get_content_charset() or "utf-8", "replace"))
    return found


async def _into_calendar(
    session: AsyncSession,
    context: Any,
    sender: User,
    route: Route,
    message: EmailMessage,
) -> None:
    """Events from the invites the email carries. An invite for an event the
    calendar has (by UID) changes it, and a cancellation removes it or the
    occurrence it names."""
    from app.api import resource_access
    from app.services.permissions import Action

    assert route.calendar_id is not None
    invites = _invites(message)
    if not invites:
        raise Refused(NO_INVITE)
    calendar: Calendar = await resource_access.load_authorized(
        session,
        Tool.calendar,
        route.calendar_id,
        sender,
        context,
        action=Action.contribute,
    )
    for content in invites:
        try:
            parsed = icalendar.Calendar.from_ical(content)
        except ValueError:
            raise Refused(NO_INVITE)
        if str(parsed.get("method") or "").upper() == "CANCEL":
            await _cancel(session, calendar, parsed, sender)
        else:
            await _keep(session, calendar, content, parsed, sender, route.guild_id)
    await session.flush()


async def _existing(
    session: AsyncSession, calendar: Calendar, uid: str
) -> CalendarEvent | None:
    """The calendar's event read from the invite ``uid``: its series, where it
    repeats."""
    return (
        await session.exec(
            select(CalendarEvent).where(
                CalendarEvent.calendar_id == calendar.id,
                CalendarEvent.ical_uid == uid,
                col(CalendarEvent.series_id).is_(None),
            )
        )
    ).first()


#: What a later invite for an event changes on it.
_INVITE_FIELDS = (
    "title",
    "description",
    "location",
    "start_at",
    "end_at",
    "all_day",
    "recurrence",
    "recurrence_shift",
)


async def _keep(
    session: AsyncSession,
    calendar: Calendar,
    content: str,
    parsed: icalendar.Calendar,
    sender: User,
    guild_id: int,
) -> None:
    """Add the invite's events, or change the ones the calendar has from the
    same invite, whose own changed occurrences the invite's replace. An
    occurrence sent without its series, of a series the calendar has, changes
    that occurrence."""
    from app.api import resource_access
    from app.services.permissions import Action
    from app.services.tenant import calendar_occurrences, ical_service
    from app.services.tenant.soft_delete import trash

    components = parsed.walk("VEVENT")
    series_uids = {
        str(c.get("uid")) for c in components if c.get("recurrence-id") is None
    }
    lone_uids = {
        str(c.get("uid")) for c in components if c.get("recurrence-id") is not None
    } - series_uids
    known: dict[str, CalendarEvent] = {}
    for uid in lone_uids:
        existing = await _existing(session, calendar, uid)
        if existing is not None and existing.recurrence:
            assert existing.id is not None
            known[uid] = await resource_access.load_child(
                session, CalendarEvent, existing.id, action=Action.contribute
            )
    try:
        events, _errors, _skipped = ical_service.build_calendar_events(
            content, calendar.id, guild_id, known=known
        )
    except ValueError:
        raise Refused(NO_INVITE)
    changed: dict[str, CalendarEvent] = {}
    # Each series comes before its occurrences.
    for event in events:
        uid = event.ical_uid
        if uid is None:
            session.add(event)
            continue
        if event.original_start is not None:
            if uid in known:
                await _change_occurrence(session, known[uid], event)
                continue
            if (series := changed.get(uid)) is not None:
                event.series = series
            session.add(event)
            continue
        existing = await _existing(session, calendar, uid)
        if existing is None:
            session.add(event)
            continue
        assert existing.id is not None
        series = await resource_access.load_child(
            session, CalendarEvent, existing.id, action=Action.contribute
        )
        for field in _INVITE_FIELDS:
            setattr(series, field, getattr(event, field))
        series.updated_at = datetime.now(UTC)
        session.add(series)
        for override in await calendar_occurrences.overrides(session, series):
            await trash(session, override, deleted_by_user_id=sender.id)
        changed[uid] = series


async def _change_occurrence(
    session: AsyncSession, series: CalendarEvent, event: CalendarEvent
) -> None:
    """Give the series' occurrence ``event`` names (its ``original_start``)
    what the invite says for it. One that is not among the series' starts is
    passed over."""
    from app.services.tenant import calendar_occurrences

    try:
        override = await calendar_occurrences.occurrence(
            session, series, event.original_start
        )
    except HTTPException:
        return
    for field in ("title", "description", "location", "start_at", "end_at", "all_day"):
        setattr(override, field, getattr(event, field))
    override.updated_at = datetime.now(UTC)
    calendar_occurrences.mark(override, event.overridden_fields)
    session.add(override)


async def _cancel(
    session: AsyncSession,
    calendar: Calendar,
    parsed: icalendar.Calendar,
    sender: User,
) -> None:
    """Remove the events a cancellation names, or the occurrences."""
    from app.api import resource_access
    from app.services.permissions import Action
    from app.services.tenant import calendar_occurrences
    from app.services.tenant.soft_delete import trash

    for component in parsed.walk("VEVENT"):
        uid = str(component.get("uid") or "")
        existing = await _existing(session, calendar, uid) if uid else None
        if existing is None:
            continue
        assert existing.id is not None
        series = await resource_access.load_child(
            session, CalendarEvent, existing.id, action=Action.contribute
        )
        if (occurrence := component.get("recurrence-id")) is None:
            await trash(session, series, deleted_by_user_id=sender.id)
            continue
        at = occurrence.dt
        if not isinstance(at, datetime):
            at = datetime.combine(at, series.start_at.timetz())
        elif at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        try:
            await calendar_occurrences.skip(session, series, at, deleted_by=sender.id)
        except HTTPException:
            continue  # not one of the series' occurrences


async def _to_plugin(sender: User, route: Route, raw: bytes) -> None:
    """Queue the email for its install, as received, naming who sent it. The
    same message again is not queued twice. Written as a vendor's delivery is,
    on a system session routed into the community, whose write arms the
    delivery sweep."""
    from sqlalchemy.dialects.postgresql import insert

    assert route.install_id is not None
    digest = hashlib.sha256(raw).digest()
    async with cohorts.system_session(route.guild_id) as session:
        await set_rls_context(session, SystemGuild(route.guild_id))
        await session.exec(
            insert(PluginHookDelivery)
            .values(
                install_id=route.install_id,
                delivery_id=f"email:{digest.hex()}"[:DELIVERY_ID_MAX_LENGTH],
                body=raw,
                body_digest=digest,
                member_id=sender.id,
                expires_at=datetime.now(UTC) + EMAIL_DELIVERY_TTL,
            )
            .on_conflict_do_nothing()
        )
        await session.commit()


# --- Receiving ----------------------------------------------------------------------


async def _deliver(
    route: Route, sender: User, address: str, message: EmailMessage, raw: bytes
) -> None:
    """Do what ``route``'s address does with the message, as ``sender``,
    whose From address is ``address``."""
    from app.api.deps import GuildAccessError, establish_guild_access
    from app.services.tenant import attachments, file_versions

    async with cohorts.request_sessionmaker(route.guild_id)() as session:
        account = await session.merge(sender, load=False)
        try:
            # An email answers no sign-in rule: a community that sets one
            # takes no mail from its members.
            context = await establish_guild_access(
                session, account, route.guild_id, satisfied_providers=frozenset()
            )
        except GuildAccessError:
            raise Refused(NOT_ALLOWED)
        if context.membership is None or context.routes_as_guest:
            raise Refused(NOT_ALLOWED)
        # Spent here, once the sender is a member; RCPT only reads it.
        if not await take_allowance(
            RATE, "inbound_email", f"{route.guild_id}:{route.name}"
        ):
            raise Refused(RATE_REPLY)
        if route.install_id is not None:
            await _to_plugin(account, route, raw)
            return
        stored: list[str] = []
        try:
            try:
                if (own_id := message_id(message)) is not None:
                    await advisory_lock(
                        session,
                        LockNamespace.INBOUND_EMAIL,
                        f"{route.guild_id}:{route.name}:{own_id}",
                    )
                if route.project_id is not None:
                    await _into_project(
                        session, context, account, address, route, message, stored
                    )
                else:
                    await _into_calendar(session, context, account, route, message)
            except BaseException:
                # Nothing has committed, so the files stored so far are nobody's.
                attachments.delete_blobs(
                    route.guild_id, attachments.upload_names(stored)
                )
                raise
            try:
                await session.commit()
            except BaseException as failed:
                file_versions.discard_orphans(route.guild_id, list(stored), failed)
                raise
        except (HTTPException, CodedError) as exc:
            if exc.status_code >= 500:
                raise
            raise Refused(NOT_ALLOWED) from exc


async def receive(
    raw: bytes, routes: list[Route], *, mail_from: str, ip: str | None, helo: str
) -> None:
    """Take one message for ``routes``, or raise :class:`Refused`.

    Each route is its own transaction. A message refused for one route and
    taken by another is taken: the reply covers the whole message. A route
    asking for it later asks for the whole message again, and a route that
    took it finds it taken when it comes back.
    """
    message = BytesParser(policy=policy.default).parsebytes(raw)
    assert isinstance(message, EmailMessage)
    email = from_address(message)
    if email is None or not await asyncio.to_thread(
        dmarc_passes, raw, ip=ip, mail_from=mail_from, helo=helo
    ):
        raise Refused(UNVERIFIED)
    sender = await _member_sender(email)
    if sender is None:
        raise Refused(NOT_ALLOWED)
    refused: list[Refused] = []
    for route in routes:
        try:
            await _deliver(route, sender, email, message, raw)
        except Refused as exc:
            refused.append(exc)
    if later := next((r for r in refused if r.reply.startswith("4")), None):
        raise later
    if refused and len(refused) == len(routes):
        raise refused[-1]


class Handler:
    """The listener's answer at each step of a delivery (aiosmtpd's handler)."""

    async def handle_RCPT(
        self, server: Any, session: Any, envelope: Any, address: str, options: Any
    ) -> str:
        routes: list[Route] = envelope.__dict__.setdefault("routes", [])
        if len(routes) >= MAX_RECIPIENTS:
            return TOO_MANY
        try:
            route = await find_route(address)
        except Refused as exc:
            return exc.reply
        except Exception:
            logger.warning(
                "inbound email: could not look up a recipient", exc_info=True
            )
            return TRY_LATER
        if route not in routes:
            routes.append(route)
            envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server: Any, session: Any, envelope: Any) -> str:
        try:
            await receive(
                envelope.original_content or b"",
                envelope.__dict__.get("routes", []),
                mail_from=envelope.mail_from or "",
                ip=session.peer[0] if session.peer else None,
                helo=session.host_name or "",
            )
        except Refused as exc:
            return exc.reply
        except Exception:
            logger.warning("inbound email: could not take a message", exc_info=True)
            return TRY_LATER
        return "250 OK"


def _tls_context() -> ssl.SSLContext | None:
    if not (settings.INBOUND_SMTP_TLS_CERT and settings.INBOUND_SMTP_TLS_KEY):
        return None
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(
        settings.INBOUND_SMTP_TLS_CERT, settings.INBOUND_SMTP_TLS_KEY
    )
    return context


async def start() -> asyncio.Server | None:
    """Listen for mail on ``INBOUND_SMTP_PORT``, in this event loop, while
    ``INBOUND_EMAIL_DOMAIN`` is set. The caller closes the server."""
    if not settings.INBOUND_EMAIL_DOMAIN:
        return None
    from aiosmtpd.smtp import SMTP

    handler = Handler()
    tls = _tls_context()
    server = await asyncio.get_running_loop().create_server(
        lambda: SMTP(
            handler,
            hostname=settings.INBOUND_EMAIL_DOMAIN,
            data_size_limit=MAX_MESSAGE_BYTES,
            enable_SMTPUTF8=True,
            tls_context=tls,
            decode_data=False,
        ),
        port=settings.INBOUND_SMTP_PORT,
    )
    logger.info("inbound email: listening on port %s", settings.INBOUND_SMTP_PORT)
    return server
