"""Notifications: who hears about what, and how.

:func:`notify` is the one way a notice reaches people — a bell line each, then
email and push — and it decides who may hear it from what the notice is about.
Below it: the reaction and assignment notices (their bell line is written at
once, email and push wait for a batch), the batches, the digests, and the
time-driven sweeps (overdue tasks, hold summaries, event and task reminders), each of
which starts from what is waiting in each community and claims its work before
sending it.

The people a notification names are named as the community it is about names
them (``user_display.name_here``), on the session that community is routed
into: the bell is read away from that community, but what happened, happened
there.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import quote, urlencode

from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy import update as sa_update
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import recurrence
from app.core.config import settings as app_config
from app.core.email_i18n import email_t, translate
from app.core.notification_categories import (
    Channel,
    NotificationCategory,
    category_of,
    sample_type,
)
from app.core.tool_set import ToolRecord
from app.core.tools import KINDS, Tool
from app.core.user_display import name_here
from app.core.user_input_validators import resolve_zone
from app.db import cohorts
from app.db.advisory_locks import LockNamespace, advisory_lock
from app.db.guild_standing import ActorContext, InstallContext
from app.db.query import ids_in
from app.db.request_context import Platform, Unattributed
from app.db.session import (
    SystemSessionLocal,
    guild_context,
    install_context,
    require_guild_context,
    routed_guild_id,
    session_tools,
    set_rls_context,
)
from app.models.platform.notice_outbox import NoticeOutboxItem
from app.models.platform.notification import Notification, NotificationType
from app.models.platform.user import User
from app.models.platform.user_notification_prefs import UserNotificationPrefs
from app.models.tenant._mixins import ActorKind, CreatedByMixin
from app.models.tenant.batched_notice import BatchedNotice, BatchedNoticeKind
from app.models.tenant.calendar import Calendar
from app.models.tenant.calendar_event import (
    CalendarEvent,
    CalendarEventAnswer,
    CalendarEventAttendee,
    RSVPStatus,
)
from app.models.tenant.event_reminder_dispatch import EventReminderDispatch
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.initiative import Initiative
from app.models.tenant.personal_item import PersonalItem
from app.models.tenant.project import Project
from app.models.tenant.task import Task, TaskAssignee, TaskStatus, TaskStatusCategory
from app.services import email as email_service
from app.services import permissions as permissions_service
from app.services.cross_guild import gather_across_guilds, member_guild_ids
from app.services.guild_sweeps import Scan, Scope
from app.services.platform import accounts as accounts_service
from app.services.platform import (
    email_outbox,
    notice_outbox,
    notification_policy,
    notification_prefs,
    notification_stream,
    push_notifications,
    user_notifications,
)
from app.services.tenant.named_people import (
    Governing,
    governing_of,
    readers_of,
    roster_session,
)

if TYPE_CHECKING:
    from app.services.tenant.expiry import Expiring

logger = logging.getLogger(__name__)


# ── who acted, what it is about, and one way to tell people ──────────────────


@dataclass(frozen=True)
class PluginAuthor:
    """An installed plug-in, as a notification names what it did.

    By its name in the community, and by no account: ``id`` is ``None``, so a
    recipient is never mistaken for the one who acted, and the ``*_id`` a
    notification records beside the name is empty.
    """

    name: str
    id: None = None


async def actor_name(session: AsyncSession, actor: User | PluginAuthor) -> str:
    """What a notification calls whoever caused it: a person's name in the
    community ``session`` is routed into, or an installed plug-in's name."""
    if isinstance(actor, PluginAuthor):
        return actor.name
    return await name_here(session, actor)


async def recorded_author(
    session: AsyncSession, row: CreatedByMixin
) -> User | PluginAuthor | None:
    """Who made ``row``, as a notification names them: the member, or the
    installed plug-in. ``None`` for Initiative's, or when that account or
    install is gone."""
    if row.created_by is None:
        return None
    if row.created_by_kind == ActorKind.member:
        return await accounts_service.load_one(row.created_by)
    name = (
        await session.exec(
            select(GuildPlugin.name).where(GuildPlugin.id == row.created_by)
        )
    ).scalar_one_or_none()
    return PluginAuthor(name=name) if name is not None else None


async def author_of(
    session: AsyncSession, actor: ActorContext, user: User | None
) -> User | PluginAuthor:
    """Who a request's notifications say acted: the person, or — for an
    installed plug-in — the install's name in its community, read from its own
    row on the request's session."""
    if user is not None:
        return user
    if not isinstance(actor, InstallContext):
        raise RuntimeError("a request with no person is an installed plug-in's")
    name = (
        await session.exec(
            select(GuildPlugin.name).where(GuildPlugin.id == actor.install_id)
        )
    ).scalar_one()
    return PluginAuthor(name=name)


# My Tasks is the app root: the cross-guild list of everything assigned to you.
# Cross-guild notifications point here instead of at one guild's copy.
MY_TASKS_TARGET_PATH = "/"


@dataclass(frozen=True)
class Channels:
    """Which ways this notification may reach one recipient.

    ``in_app`` is applied by ``user_notifications.create_notification`` — the
    single place every notification is written — so notifiers read it only when
    they need to know whether a line exists. Email and push are the caller's to
    apply, because only the caller knows what it would say.
    """

    in_app: bool
    email: bool
    push: bool
    #: The desktop app announces the bell line itself, so this applies only
    #: where one is written.
    desktop: bool
    #: The document the answers above came from. Every notifier needs it
    #: twice — once to pick channels, once to decide when the email may go —
    #: so resolving it here saves loading the same row again.
    prefs: Mapping[str, Any]


async def _channels(
    session: AsyncSession,
    recipient: User,
    *,
    category: NotificationCategory,
    guild_id: int | None = None,
    prefs: Mapping[str, Any] | None = None,
) -> Channels:
    """How this recipient wants to hear about this, on each channel.

    ``prefs`` lets a caller fanning out to an audience resolve the whole set
    from one batch load rather than a query per recipient.
    """
    if prefs is None:
        prefs = await notification_prefs.load_prefs_for_delivery(recipient.id)
    # Holds are folded in here rather than left to each caller to remember,
    # through the one resolver the other two fan-out paths also use. Email is
    # the exception it makes for itself: a held email is deferred rather than
    # refused, so this asks only whether the account wants it and lets
    # ``email_due_at`` decide when it goes.
    allowed = {
        channel: notification_prefs.reachable(
            prefs,
            category=category,
            channel=channel,
            guild_id=guild_id,
            tz_name=recipient.timezone,
            last_active_at=recipient.last_active_at,
        )
        for channel in (Channel.in_app, Channel.push, Channel.desktop)
    }
    allowed[Channel.email] = notification_prefs.wants(
        prefs,
        category=category,
        channel=Channel.email,
        guild_id=guild_id,
    )
    return Channels(
        in_app=allowed[Channel.in_app],
        email=allowed[Channel.email],
        push=allowed[Channel.push],
        desktop=allowed[Channel.desktop],
        prefs=prefs,
    )


#: A thing a notice names: a kind from ``initiative_rls.entity_tables`` and its
#: id — ``("task", 7)``, ``("calendar_event", 3)``, ``("wiki_page", 12)``.
Ref = tuple[str, int]

#: The kind the client opens by its own address (``/go/{kind}/{id}``) beside
#: every kind that takes comments. Mirrors the client resolver in
#: ``lib/entityResolver.ts``. Any other kind opens the tool that governs it.
_ADDRESSED = "calendar_event"

#: ``recipients`` for news about a thing nobody asked for — it was shared with
#: you: everybody its sharing reaches, taken from the thing itself.
SHARED_WITH = "shared_with"


@dataclass(frozen=True)
class Subject:
    """What a notice is about, resolved through the registries the policies
    are rendered from: the tool row whose sharing governs it, who that sharing
    reaches, and where the notice opens."""

    #: What the notice names, as it was asked about.
    about: Ref
    #: A built-in tool by its ``Tool``, an installed one by its record.
    tool: Tool | ToolRecord
    initiative_id: int | None
    #: The row of ``tool`` that governs it: the project a task is in. None for
    #: a thing no sharing governs (a collection).
    resource_id: int | None
    #: Who the thing is shared with, against the roster as it stands.
    shared_with: frozenset[int]
    #: Everybody who can open it now (``named_people.readers_of``): those it
    #: is shared with, and the community's admins and "Full access" roles,
    #: who reach everything in it.
    readers: frozenset[int]
    target_path: str


def _place_of(subject: Subject) -> dict[str, Any]:
    """Where a line about ``subject`` sits, all the way down: its initiative,
    its tool and that tool's row, and the thing itself."""
    return {
        "initiative_id": subject.initiative_id,
        "tool": subject.tool.value,
        "resource_id": subject.resource_id,
        "subject_type": subject.about[0],
        "subject_id": subject.about[1],
    }


async def resolve_subject(
    session: AsyncSession, ref: Ref, *, only: int | None = None
) -> Subject | None:
    """Resolve ``ref`` on the caller's routed session, or ``None`` when the
    session cannot reach it.

    The governing tool and the hops to it come from the community's tool set
    (``named_people.governing_of``) — a task reaches its project by
    ``project_id``, an event its calendar by ``calendar_id``, a tool plug-in's
    item its tool's row — so no notifier names its tool. Who can open it is
    ``named_people.readers_of``, the rule naming somebody on it uses, and who
    it is shared with is ``permissions.audience``, the rule the post audience
    uses.

    ``only`` is the person the session is routed as, for a notice to them
    alone: the session reaching it is their own policies' answer, so neither
    rule is asked.
    """
    kind, entity_id = ref
    tools = await session_tools(session)
    if kind not in tools.content_kinds:
        return None
    spec = KINDS.get(kind)
    if spec is not None and spec.standalone:
        # No sharing of its own: it is opened by whoever can open one of the
        # files in it.
        from app.db.base import MODELS_BY_TABLE

        model = MODELS_BY_TABLE[spec.table]
        row = (
            await session.exec(select(model).where(model.id == entity_id))  # type: ignore[attr-defined]
        ).scalar_one_or_none()
        if row is None:
            return None
        tool: Tool | ToolRecord = spec.tool
        resource_id = None
        governing = Governing.of_collection(row)
    else:
        governed = await governing_of(session, ref)
        if governed is None:
            return None
        tool, row = governed
        resource_id = row.id
        governing = Governing.of(tool, row)
    if kind not in KINDS:
        # A tool plug-in's row opens on the page every tool plug-in's rows
        # share, its tool's or an item's, in its initiative.
        target_path = f"/i/{row.initiative_id}/t/{kind}/{entity_id}"
    elif kind in tools.comment_targets or kind == _ADDRESSED:
        target_path = reference_path(kind, entity_id)
    else:
        target_path = reference_path(tool, row.id)
    if only is not None:
        return Subject(
            about=ref,
            tool=tool,
            initiative_id=row.initiative_id,
            resource_id=resource_id,
            shared_with=frozenset(),
            readers=frozenset({only}),
            target_path=target_path,
        )
    async with roster_session(session, whole=True) as reader:
        readers = set(
            (
                await reader.exec(
                    readers_of(governing, cast(int, routed_guild_id(reader)))
                )
            ).scalars()
        )
        shared = (
            (await permissions_service.audience(reader, tool, [row])).get(row.id, set())
            if resource_id is not None
            else set()
        )
    return Subject(
        about=ref,
        tool=tool,
        initiative_id=row.initiative_id,
        resource_id=resource_id,
        shared_with=frozenset(shared),
        readers=frozenset(readers),
        target_path=target_path,
    )


async def notify(
    session: AsyncSession,
    notification_type: NotificationType,
    recipients: Iterable[int | None] | str,
    *,
    about: Ref | Subject | None,
    key: str,
    values: Mapping[str, str | Callable[[User], str]] | None = None,
    data: Mapping[str, Any] | None = None,
    actor: User | PluginAuthor | None = None,
    rollup_key: str | None = None,
    email: Callable[[User], email_service.EmailPieces] | None = None,
    email_names_line: bool = True,
    present: Collection[int] = (),
) -> None:
    """Tell ``recipients`` one thing: a bell line each, then email and push.

    Every notice in the app goes through here, and it never commits — the
    caller's transaction is what it rides on. What it decides and words is
    written down here, one row per recipient (``notice_outbox``); the worker
    delivers it, in :func:`deliver_notices`, once the caller commits.

    ``about`` is what the notice names. It decides who may hear it (only people
    who can open it), where it opens and where it sits in the navigation;
    ``None`` is news about the community itself, which every recipient already
    belongs to. The community is the session's routing. A caller telling
    several groups about one thing passes the :class:`Subject` it resolved, so
    the thing is looked up once.

    ``key`` is the prefix the email (``email`` namespace: ``subject``, ``title``,
    ``body``) and the push (``notifications``: ``title``, ``body``) share, filled
    from ``values``; a callable value is asked per recipient. ``email`` builds
    the letter instead, for the notices whose mail is written elsewhere.

    With a ``rollup_key`` the notice joins the recipient's unread line for that
    thread, naming ``actor``, and email and push go only when it opened a new
    one. ``email_names_line=False`` leaves the mail standing when the line is
    read — for a notice waiting on somebody's decision.

    ``present`` is for a send alone (``item_sent``): recipients the sender
    named who can't open ``about`` but are in its initiative, so may know it is
    there and ask for it. They are told though they can't open it; the line
    names the thing only to whoever can, when it is read.
    """
    if present and (
        notification_type is not NotificationType.item_sent
        or recipients == SHARED_WITH
        or about is None
    ):
        raise ValueError("only a send names people who can't open its subject")
    if recipients != SHARED_WITH:
        recipients = [
            user_id
            for user_id in cast(Iterable[int | None], recipients)
            if user_id is not None and user_id != actor_id(actor)
        ]
        if not recipients:
            # Nobody to tell, so nothing to look up about what it would say.
            return
    guild_id = routed_guild_id(session)
    payload: dict[str, Any] = {**(data or {}), "community_id": guild_id}
    allowed: frozenset[int] = frozenset()
    if about is not None:
        # A notice to the person the session is routed as alone: their own
        # policies answer whether they reach it.
        reader = guild_context(session)
        only = (
            reader.user_id
            if reader is not None
            and install_context(session) is None
            and recipients != SHARED_WITH
            and list(cast(Iterable[int], recipients)) == [reader.user_id]
            else None
        )
        subject = (
            about
            if isinstance(about, Subject)
            else await resolve_subject(session, about, only=only)
        )
        if subject is None:
            return
        allowed = subject.readers
        if recipients == SHARED_WITH:
            recipients = sorted(subject.shared_with)
        payload.update(_place_of(subject))
        payload.setdefault("target_path", subject.target_path)
    elif recipients == SHARED_WITH:
        raise ValueError("SHARED_WITH needs something to be shared")
    payload.setdefault("target_path", "/")
    payload["smart_link"] = _build_smart_link(
        target_path=payload["target_path"], guild_id=guild_id
    )
    wanted = [
        user_id
        for user_id in dict.fromkeys(cast(Iterable[int | None], recipients))
        if user_id is not None
        and user_id != actor_id(actor)
        and (about is None or user_id in allowed or user_id in present)
    ]
    if not wanted:
        return
    if rollup_key is not None and actor is None:
        raise ValueError("a rolled-up notice names who acted")
    # On the system engine: an account's address is not a guild's to read.
    # Anybody who ignores the actor drops out here.
    accounts = await accounts_service.load(
        wanted, excluding_ignorers_of=actor_id(actor)
    )
    push_data = {
        "type": notification_type.value,
        **{
            name: str(value)
            for name, value in payload.items()
            if name.endswith("_id") and name != "community_id" and value is not None
        },
        "community_id": str(guild_id),
        "target_path": payload["target_path"],
    }
    # A channel the deployment or the community has switched off is not worded
    # at all; ``notice`` applies the same answer again to what is.
    policy = await notification_policy.for_send(session, guild_id)
    named = await actor_name(session, actor) if actor is not None else None
    rows: list[dict[str, Any]] = []
    for user_id in wanted:
        recipient = accounts.get(user_id)
        if recipient is None:
            continue
        locale = _recipient_locale(recipient)
        filled = {
            name: value if isinstance(value, str) else value(recipient)
            for name, value in (values or {}).items()
        }
        pieces: email_service.EmailPieces | None = None
        if policy.email:
            pieces = (
                email(recipient)
                if email is not None
                else email_service.EmailPieces(
                    subject=email_t(f"{key}.subject", locale, escape=False, **filled),
                    headline=email_t(f"{key}.title", locale, **filled),
                    body=email_t(f"{key}.body", locale, **filled),
                )
            )
            if pieces.link is None:
                pieces = replace(pieces, link=payload["smart_link"])
        rows.append(
            await notice_outbox.notice(
                session,
                recipient,
                notification_type,
                payload,
                guild_id=guild_id,
                push=(
                    (
                        _nt(f"{key}.title", locale, **filled),
                        _nt(f"{key}.body", locale, **filled),
                    )
                    if policy.push
                    else None
                ),
                push_data=push_data,
                email=pieces,
                rollup_key=rollup_key,
                actor_id=actor_id(actor),
                actor_name=named,
                email_names_line=email_names_line,
            )
        )
    await notice_outbox.enqueue(session, rows)


async def deliver_notices(
    session: AsyncSession,
    recipient: User,
    notices: Sequence[NoticeOutboxItem],
    prefs: Mapping[str, Any],
) -> set[int]:
    """The worker's half of :func:`notify`: one recipient's bell lines and
    email, as their settings say now.

    Each notice is a line of its own, or joins the recipient's unread line for
    its thread; a notice that joins one sends no email and no push, so a
    flurry is one interruption. A reaction rolls into the line for what was
    reacted to, and one taken back comes out of it. A record is a line written
    read, with no email or push. A push of its own (a
    digest, a hold summary) writes nothing, and a notice whose line is already
    written is back only for its push; both are asked whether the push is
    still wanted. Returns the notices whose push should go — the worker sends
    them together once this is committed. Never commits.
    """
    push: set[int] = set()
    for notice in notices:
        if notice.kind == "reaction":
            await _roll_up_reaction(session, recipient, notice, prefs)
            continue
        if notice.kind == "withdraw":
            await _take_back_reaction(session, recipient, notice)
            continue
        notification_type = NotificationType(notice.type)
        if notice.kind == "record":
            # A record of something the recipient was already shown: a line
            # written read, and no email, push or desktop notification.
            await user_notifications.create_notification(
                session,
                user_id=recipient.id,
                notification_type=notification_type,
                data=notice.data,
                prefs=prefs,
                read_at=notice.created_at,
            )
            continue
        channels = await _channels(
            session,
            recipient,
            category=category_of(notification_type),
            guild_id=notice.guild_id,
            prefs=prefs,
        )
        if notice.kind == "push" or notice.bell_written_at is not None:
            if channels.push and notice.id is not None:
                push.add(notice.id)
            continue
        if notice.rollup_key is None:
            opened = True
            line = await user_notifications.create_notification(
                session,
                user_id=recipient.id,
                notification_type=notification_type,
                data=notice.data,
                prefs=prefs,
            )
        else:
            opened, line = await _roll_up_comment(
                session,
                recipient=recipient,
                notification_type=notification_type,
                rollup_key=notice.rollup_key,
                data=dict(notice.data),
                commenter_name=notice.actor_name or "",
                commenter_id=notice.actor_id,
                prefs=prefs,
            )
        if not opened:
            continue
        if channels.desktop and line is not None:
            await user_notifications.announce_on_desktop(session, line)
        if channels.email and notice.email_subject is not None:
            where = user_notifications.place(notice.data)
            await email_outbox.enqueue(
                session,
                recipient,
                category=category_of(notification_type),
                guild_id=notice.guild_id,
                initiative_id=cast(int | None, where["initiative_id"]),
                tool=cast(str | None, where["tool"]),
                notification_id=(
                    line.id if line is not None and notice.email_names_line else None
                ),
                prefs=prefs,
                pieces=email_service.EmailPieces(
                    subject=notice.email_subject,
                    headline=notice.email_headline or "",
                    body=notice.email_body or "",
                    link=notice.email_link,
                    link_label=notice.email_link_label,
                ),
            )
        if channels.push and notice.push_title is not None and notice.id is not None:
            push.add(notice.id)
    return push


def actor_id(actor: User | PluginAuthor | None) -> int | None:
    """The account behind whoever acted, or ``None`` for an installed plug-in."""
    return actor.id if actor is not None else None


def event_when(
    event: CalendarEvent, recipient: User, start: datetime | None = None
) -> str:
    """An event's start as its reader reads it: the date for an all-day event,
    otherwise the time in their own zone (``Wed, Jul 1, 2026 at 2:30 PM PDT``).
    ``start`` names one occurrence of a repeating event."""
    return _when(start or event.start_at, recipient.timezone, all_day=event.all_day)


def _when(at: datetime, zone: str | None, *, all_day: bool = False) -> str:
    """A moment as its reader reads it: the date alone for an all-day one,
    otherwise the time in their own zone."""
    if all_day:
        return at.strftime("%a, %b %-d, %Y")
    return at.astimezone(resolve_zone(zone)).strftime("%a, %b %-d, %Y at %-I:%M %p %Z")


def _normalize_target_path(target_path: str) -> str:
    if not target_path:
        return "/"
    return target_path if target_path.startswith("/") else f"/{target_path}"


def _build_smart_link(*, target_path: str, guild_id: int | None) -> str | None:
    if guild_id is None:
        return None
    normalized = _normalize_target_path(target_path)
    encoded = quote(normalized, safe="")
    base = app_config.APP_URL.rstrip("/") or "http://localhost:5173"
    return f"{base}/navigate?community_id={guild_id}&target={encoded}"


# A tool entity's URL names its initiative (/i/{initiative}/projects/{id}), and
# a notifier holds only the entity id — reaching the initiative here would mean
# an extra load at every call site, and a stored target_path would go stale the
# moment an entity moved. So these emit an entity REFERENCE and let the client's
# /go resolver turn it into the canonical address on the way in.
def reference_path(kind: Tool | ToolRecord | str, entity_id: int | None) -> str:
    """One entity's reference path, the same for every notifier and for any
    other service that addresses the entity.

    ``kind`` is a tool (a ``Tool``, or an installed tool's record), or the
    name of a kind that lives inside one (``task``, ``event``, a tool
    plug-in's item's), spelled the way the client's resolver speaks it —
    kebab singular. Without an id there is no entity to resolve, so the guild
    home is the landing spot.
    """
    if entity_id is None:
        return "/"
    name = kind.value if isinstance(kind, (Tool, ToolRecord)) else kind
    return f"/go/{name.replace('_', '-')}/{entity_id}"


def _task_target_path(task_id: int | None, project_id: int | None) -> str:
    """Where a notice about a task opens — the task, or the project holding it
    when the notice names no one task."""
    if task_id:
        return reference_path("task", task_id)
    if project_id:
        return reference_path(Tool.project, project_id)
    # No entity to resolve — the guild home is the only honest landing spot now
    # that there is no guild-wide project list.
    return "/"


def _recipient_locale(user: User) -> str:
    return getattr(user, "locale", None) or "en"


def _nt(key: str, locale: str, **kwargs: str | int) -> str:
    """Translate a push string from the ``notifications`` namespace.

    Push notifications carry only a ``title`` and ``body``. Email copy for the
    same events lives in the ``email`` namespace (``email_t``); the two are kept
    separate because their wording differs (push is terse, email is richer).
    """
    return translate(key, locale, namespace="notifications", **kwargs)


# ── a flurry of comments is one line ─────────────────────────────────────────

#: How many commenters one rolled-up line remembers by name. ``comment_count``
#: above it stays the whole truth; this only bounds how much the payload
#: carries so a busy thread cannot grow it without limit.
MAX_ROLLED_UP_COMMENTERS = 10


def _same_commenter(
    entry: Mapping[str, Any], commenter_id: int | None, commenter_name: str
) -> bool:
    """Whether a roster entry is this commenter: a person by id, an installed
    plug-in (no id) by its name."""
    if commenter_id is None:
        return entry.get("id") is None and entry.get("name") == commenter_name
    return entry.get("id") == commenter_id


def _rolled_up_comment(
    previous: Mapping[str, Any] | None,
    *,
    commenter_name: str,
    commenter_id: int | None,
) -> dict[str, Any]:
    """Fold one more comment into a line's payload.

    The roster of distinct commenters is what the sentence names, and the count
    is every comment the line stands for. An installed plug-in is on it by name,
    with no id. ``opened_at`` is when the line's first comment arrived and does
    not move as it rolls: every comment since then is one it stands for.
    """
    previous = previous or {}
    # One roster of pairs rather than parallel id and name lists: those have to
    # stay aligned, and nothing keeps them that way once a repeat commenter is
    # moved to the end.
    roster: list[dict[str, Any]] = [
        entry
        for entry in (previous.get("commenters") or [])
        if isinstance(entry, Mapping)
        and (
            isinstance(entry.get("id"), int)
            or (entry.get("id") is None and isinstance(entry.get("name"), str))
        )
    ]
    # Same person again: they move to the end rather than being listed twice,
    # and the comment count still moves.
    roster = [
        entry
        for entry in roster
        if not _same_commenter(entry, commenter_id, commenter_name)
    ]
    roster.append({"id": commenter_id, "name": commenter_name})
    raw_count = previous.get("comment_count")
    count = (raw_count if isinstance(raw_count, int) else 0) + 1
    # ``commenter_count`` is the whole crowd; the roster is only as much of it
    # as the line carries, so a busy thread does not grow the payload without
    # limit. Counting the roster would understate it.
    raw_people = previous.get("commenter_count")
    people = raw_people if isinstance(raw_people, int) else 0
    seen_before = any(
        _same_commenter(entry, commenter_id, commenter_name)
        for entry in (previous.get("commenters") or [])
        if isinstance(entry, Mapping)
    )
    return {
        "opened_at": previous.get("opened_at") or datetime.now(UTC).isoformat(),
        "comment_count": count,
        "commenters": roster[-MAX_ROLLED_UP_COMMENTERS:],
        "commenter_count": people if seen_before else people + 1,
    }


async def _roll_up_comment(
    session: AsyncSession,
    *,
    recipient: User,
    notification_type: NotificationType,
    rollup_key: str,
    data: dict[str, Any],
    commenter_name: str,
    commenter_id: int | None,
    prefs: Mapping[str, Any] | None = None,
) -> tuple[bool, Notification | None]:
    """Write or extend the one unread line for this thread.

    Returns whether this comment opened a new window — which is when the
    reaching channels fire — and the line it wrote, so the email can ride on it
    and be withdrawn if the thread is read before the mail goes out. A second comment updates the line instead and sends
    nothing: the flurry is one interruption, not twenty. Once the line has been
    read, the next comment starts a fresh one and they fire again.

    The unread line IS the window, so an account that has switched the bell off
    for this category has no window to roll into and hears about each comment
    on whichever reaching channel it left on. That is the honest reading of
    "no bell, but do email me": there is nothing to collect them into.
    """
    match = {"rollup_key": rollup_key}
    # Two comments landing on the same thread at once would otherwise both find
    # no line to join and write one each, or both read the same count and lose
    # one. Transaction-scoped and keyed per (recipient, thread), so only
    # comments aimed at the same line ever wait — the same lock the reaction
    # and direct-message rollups take.
    await advisory_lock(
        session,
        LockNamespace.NOTIFICATION_LINE,
        f"comment-line:{rollup_key}:{recipient.id}",
    )
    existing = await user_notifications.find_unread_by_data(
        session,
        user_id=recipient.id,
        notification_type=notification_type,
        match=match,
    )
    rolled = _rolled_up_comment(
        existing.data if existing else None,
        commenter_name=commenter_name,
        commenter_id=commenter_id,
    )
    line = {**data, "rollup_key": rollup_key, **rolled}
    if existing is None:
        written = await user_notifications.create_notification(
            session,
            user_id=recipient.id,
            notification_type=notification_type,
            data=line,
            prefs=prefs,
        )
        return True, written
    await user_notifications.refresh_notification(session, existing, data=line)
    return False, None


# ── batches: assignment and reaction email and push, and the machinery ───────

# A batch waits for the flurry to end rather than firing on the first item: it
# ships once nothing new has arrived for QUIET_PERIOD, so a lone assignment
# still lands promptly while a burst collapses into one notification.
# MAX_WINDOW bounds how long a steady trickle can hold it back.
BATCH_QUIET_PERIOD = timedelta(minutes=5)


BATCH_MAX_WINDOW = timedelta(minutes=30)


async def notify_project_added(
    session: AsyncSession, project: Project, actor: User
) -> None:
    """Tell everyone ``project`` is shared with that it now exists, whether it
    was made from nothing, from a template or as a copy. ``project.initiative``
    is loaded."""
    await notify(
        session,
        NotificationType.project_added,
        SHARED_WITH,
        about=(Tool.project.value, project.id),
        key="project.added",
        values={"project": project.name, "initiative": project.initiative.name},
        data={"project_id": project.id},
        actor=actor,
        email=lambda reader: email_service.project_added_pieces(
            reader,
            initiative_name=project.initiative.name,
            project_name=project.name,
            project_id=project.id,
        ),
    )


# How long a sent batch's items are kept before the GC sweep drops them. They
# are only bookkeeping once delivered; the notification itself lives in the
# bell. Unsent items are dropped at the same age — anything that old is either
# orphaned or long past being worth sending.
BATCH_RETENTION = timedelta(days=7)


async def notify_assigned(
    session: AsyncSession,
    task: Task,
    assignee_ids: Iterable[int | None],
    *,
    assigned_by: User | PluginAuthor,
    project_name: str,
) -> None:
    """Tell the people just assigned to ``task``, among those who can open it.

    The bell line is written by the notice worker once the caller commits;
    email and push wait for the assignment batch, which is queued when either
    channel is on for the community and re-reads both when it sends.
    """
    candidates = [
        user_id
        for user_id in dict.fromkeys(assignee_ids)
        if user_id is not None and user_id != assigned_by.id
    ]
    if not candidates:
        return
    subject = await resolve_subject(session, ("task", cast(int, task.id)))
    if subject is None:
        return
    guild_id = routed_guild_id(session)
    wanted = [user_id for user_id in candidates if user_id in subject.readers]
    if not wanted:
        return
    accounts = await accounts_service.load(wanted, excluding_ignorers_of=assigned_by.id)
    all_prefs = await notification_prefs.load_prefs_for_delivery_many(list(accounts))
    smart_link = _build_smart_link(target_path=subject.target_path, guild_id=guild_id)
    assigned_by_name = await actor_name(session, assigned_by)
    line = {
        "task_id": task.id,
        "project_id": task.project_id,
        "assigned_by_name": assigned_by_name,
        "community_id": guild_id,
        **_place_of(subject),
        "target_path": subject.target_path,
        "smart_link": smart_link,
    }
    await notice_outbox.enqueue(
        session,
        [
            notice_outbox.row(user_id, guild_id, NotificationType.task_assignment, line)
            for user_id in accounts
        ],
    )
    for user_id in accounts:
        prefs = all_prefs.get(user_id, {})
        if wants_assignment_batch(prefs, guild_id=guild_id):
            session.add(
                BatchedNotice(
                    user_id=user_id,
                    kind=BatchedNoticeKind.task_assignment,
                    actor_id=assigned_by.id,
                    actor_name=assigned_by_name,
                    target_type="task",
                    target_id=task.id,
                    target_path=subject.target_path,
                    title=task.title,
                    project_id=task.project_id,
                    project_name=project_name,
                    initiative_id=subject.initiative_id,
                    tool=subject.tool.value,
                )
            )


def wants_assignment_batch(
    prefs: Mapping[str, Any] | None, *, guild_id: int | None = None
) -> bool:
    """Whether a user still wants the assignment batch on either channel."""
    return wants_digest(prefs, NotificationCategory.assignments, guild_id=guild_id)


async def dequeue_task_assignment_events(
    session: AsyncSession, *, task_id: int, user_ids: list[int]
) -> None:
    """Drop pending batched lines for users just unassigned from ``task_id``.

    A batch that has not gone out yet should not announce an assignment that
    no longer holds. Operates on the CURRENTLY ROUTED guild schema, which is
    the task's own. Already-sent items are left alone — that mail is gone.
    """
    if not user_ids:
        return
    await session.exec(
        delete(BatchedNotice).where(
            col(BatchedNotice.kind) == BatchedNoticeKind.task_assignment,
            col(BatchedNotice.target_id) == task_id,
            ids_in(col(BatchedNotice.user_id), user_ids),
            col(BatchedNotice.processed_at).is_(None),
        )
    )


async def clear_batches_for_user(
    session: AsyncSession, user_id: int, kinds: Sequence[BatchedNoticeKind]
) -> None:
    """Clear the user's pending lines of ``kinds`` in the CURRENTLY ROUTED
    guild schema. Callers on the platform path (no guild route) must use
    :func:`clear_batches_across_guilds` instead."""
    await session.exec(
        delete(BatchedNotice).where(
            col(BatchedNotice.user_id) == user_id,
            ids_in(col(BatchedNotice.kind), kinds),
            col(BatchedNotice.processed_at).is_(None),
        )
    )


async def clear_batches_across_guilds(
    session: AsyncSession, user_id: int, kinds: Sequence[BatchedNoticeKind]
) -> None:
    """Platform-path variant: a batch is guild-scoped, so visit each
    of the user's guild schemas. Each community is visited on a session of its
    own (``gather_across_guilds``), and its deletes are committed there, not in
    the caller's transaction."""
    from app.services import cross_guild

    guild_ids = await cross_guild.member_guild_ids(session, user_id)

    async def _clear(routed: AsyncSession, _gid: int) -> list:
        # A community whose content is on hold takes no writes; its items go
        # with the batch GC.
        if not require_guild_context(routed).content_read_only:
            await clear_batches_for_user(routed, user_id, kinds)
        return []

    # Membership-based hygiene, not content access: must reach every guild
    # the user belongs to, including auth-policy-gated ones.
    await cross_guild.gather_across_guilds(
        session,
        {user_id: guild_ids},
        _clear,
        on_behalf=True,
        writes=True,
    )


def _assignment_push(user: User, assignments: list[dict]) -> push_notifications.Push:
    """A task-assignment digest as a push.

    A digest of one names its task and deep-links to it; a larger one spans
    guilds, so it points at My Tasks the way the overdue digest does.
    """
    locale = _recipient_locale(user)
    first = assignments[0]
    title = _nt("task.assignment.title", locale)
    body = _nt(
        "task.assignment.body",
        locale,
        count=len(assignments),
        title=first.get("task_title") or "",
        project=first.get("project_name") or "",
    )
    data: dict[str, str] = {
        "type": NotificationType.task_assignment.value,
        "count": str(len(assignments)),
        "target_path": MY_TASKS_TARGET_PATH,
    }
    if len(assignments) == 1 and first.get("community_id") is not None:
        data["target_path"] = _task_target_path(
            first.get("task_id"), first.get("project_id")
        )
        data["community_id"] = str(first["community_id"])
    return push_notifications.Push(
        cast(int, user.id), NotificationType.task_assignment, title, body, data
    )


def _batch_is_due(
    timestamps: list[datetime],
    *,
    now: datetime,
    quiet_period: timedelta = BATCH_QUIET_PERIOD,
    max_window: timedelta = BATCH_MAX_WINDOW,
) -> bool:
    """Whether a user's queued items have settled enough to send.

    The digest ships once nothing new has arrived for ``quiet_period`` — so a
    lone item goes out promptly and a burst arrives as one — or once the oldest
    item hits ``max_window``, which stops a steady trickle from deferring it
    indefinitely.
    """
    if not timestamps:
        return False
    return now - max(timestamps) >= quiet_period or now - min(timestamps) >= max_window


@dataclass(frozen=True)
class BatchSpec:
    """One batched notification stream, described once.

    Every batch works the same way — queue a line per (recipient, event) in the
    guild the event happened in, wait for the flurry to settle, then send email
    and push together off one drain and mark the lines processed. What differs
    between two of them is only what is stated here, so the machinery below is
    written once and a new batch is a spec, not a copy.
    """

    #: The lines this batch sends.
    kind: BatchedNoticeKind
    #: The category gating both channels. One queue backs them, so the spec
    #: names the thing being batched rather than two column names.
    category: NotificationCategory
    #: What one queued row looks like to the senders, given the guild schema it
    #: was found in (which IS the row's guild).
    row: Callable[[object, int], dict]
    #: The batch as an email, for the outbox to time and send. Pieces rather
    #: than a message: under a digest cadence this becomes one section of a
    #: larger one.
    pieces: Callable[[User, list[dict]], email_service.EmailPieces]
    #: The batch as a push, for the notice worker to send.
    push: Callable[[User, list[dict]], push_notifications.Push]
    quiet_period: timedelta = BATCH_QUIET_PERIOD
    max_window: timedelta = BATCH_MAX_WINDOW

    @property
    def name(self) -> str:
        """Its sweep's kind, and its label in the log."""
        return f"{self.kind.value}_batch"


def wants_digest(
    prefs: Mapping[str, Any] | None,
    category: NotificationCategory,
    *,
    guild_id: int | None = None,
) -> bool:
    """Whether a user still wants a digest on either reaching channel.

    One queue backs both, so it may only be discarded once neither is on —
    clearing it because the email was switched off would silently take the
    push with it.
    """
    return any(
        notification_prefs.wants(
            prefs, category=category, channel=channel, guild_id=guild_id
        )
        for channel in (Channel.email, Channel.push)
    )


async def _digest_batch(
    session: AsyncSession, batch: list[dict]
) -> tuple[list[dict], list[dict]]:
    """The items of a digest each channel may still carry, per community.

    A digest gathers from every community an account is in, so what may leave
    with it is answered one community at a time: items from one that declines a
    channel are left out of it. An email item its community redacts where it
    happened is marked, so the composer writes that line as the kind of thing
    that happened; a push is one line, sent under the switches of every place
    its items come from (:func:`places`).

    Returns ``(for_email, for_push)`` — the items each channel carries.
    """
    policies = await notification_policy.for_send_many(
        session, {item.get("community_id") for item in batch}
    )
    for_email = [
        {**item, "redacted": True}
        if policy.at(item.get("initiative_id"), item.get("tool")).redact
        else item
        for item in batch
        if (policy := policies[item.get("community_id")]).email
    ]
    for_push = [item for item in batch if policies[item.get("community_id")].push]
    return for_email, for_push


def places(items: list[dict]) -> list[notice_outbox.Place]:
    """Where a digest's items happened, for the push that gathers them."""
    return [
        (item.get("community_id"), item.get("initiative_id"), item.get("tool"))
        for item in items
    ]


def batch_scan(spec: BatchSpec, *, now: datetime) -> Scan:
    """Send ``spec``'s batch to opted-in users as of ``now``.

    Starts from what is waiting: each live community is asked once which
    accounts have unsent items and when they came, and only accounts whose
    items have settled go further (see :func:`_batch_is_due`). Their items are
    then taken in each community under their own membership context — marked
    processed by the statement that reads them, so a batch goes out once
    however many processes sweep at the same moment — and email and push ship
    together, so the two channels tell the same story.
    """
    pending: dict[int, dict[int, list[datetime]]] = {}

    async def _waiting(routed: AsyncSession, guild_id: int) -> None:
        rows = await routed.exec(
            select(
                BatchedNotice.user_id,
                func.min(BatchedNotice.created_at),
                func.max(BatchedNotice.created_at),
            )
            .where(
                col(BatchedNotice.kind) == spec.kind,
                col(BatchedNotice.processed_at).is_(None),
            )
            .group_by(BatchedNotice.user_id)
        )
        for user_id, first, last in rows.all():
            pending.setdefault(user_id, {})[guild_id] = [first, last]

    async def _finish() -> dict[int, datetime]:
        if not pending:
            return {}
        async with cohorts.system_session(None) as session:
            await set_rls_context(session, Unattributed())
            return await _send_batches(session, spec, pending, now=now)

    return Scan(Scope.LIVE, _waiting, _finish)


async def _waiting_stamps(
    kind: BatchedNoticeKind, routed: AsyncSession, _guild_id: int
) -> list[tuple[int, datetime]]:
    """When the reader's oldest and newest unsent lines of ``kind`` in the
    routed community came, beside who they are."""
    user_id = require_guild_context(routed).user_id
    row = (
        await routed.exec(
            select(
                func.min(BatchedNotice.created_at), func.max(BatchedNotice.created_at)
            ).where(
                col(BatchedNotice.user_id) == user_id,
                col(BatchedNotice.kind) == kind,
                col(BatchedNotice.processed_at).is_(None),
            )
        )
    ).one()
    return [(user_id, stamp) for stamp in row if stamp is not None]


async def _send_batches(
    session: AsyncSession,
    spec: BatchSpec,
    pending: dict[int, dict[int, list[datetime]]],
    *,
    now: datetime,
) -> dict[int, datetime]:
    """Send the batches of the accounts ``pending`` names, whose items have
    settled. Returns when each community holding items not yet due is next
    due."""
    later: dict[int, datetime] = {}
    # Settings are sparse and default to on, so the opted-in set is "everyone
    # who has not said otherwise". Filtered here rather than in the SELECT: the
    # resolution order lives in one function, and re-expressing it as a JSON
    # predicate would be a second copy of it that could drift. The channel
    # preferences are read again at delivery time.
    all_prefs = await notification_prefs.load_prefs_for(session, list(pending))
    settled = partial(
        _batch_is_due,
        now=now,
        quiet_period=spec.quiet_period,
        max_window=spec.max_window,
    )
    held = {
        user_id: by_guild
        for user_id, by_guild in pending.items()
        if wants_digest(all_prefs.get(user_id), spec.category)
    }
    stamps = {
        user_id: [stamp for pair in by_guild.values() for stamp in pair]
        for user_id, by_guild in held.items()
    }
    # Every community they still belong to, not only those this pass visited:
    # items elsewhere join the same digest, and one still arriving there holds
    # it back.
    members = {
        user_id: await member_guild_ids(session, user_id)
        for user_id in held
        if settled(stamps[user_id])
    }
    for user_id, stamp in await gather_across_guilds(
        session,
        {
            user_id: [
                guild_id for guild_id in guild_ids if guild_id not in held[user_id]
            ]
            for user_id, guild_ids in members.items()
        },
        partial(_waiting_stamps, spec.kind),
        on_behalf=True,
    ):
        stamps[user_id].append(stamp)
    ready = {
        user_id: guild_ids
        for user_id, guild_ids in members.items()
        if settled(stamps[user_id])
    }
    for user_id, by_guild in held.items():
        if user_id not in ready:
            due = min(
                max(stamps[user_id]) + spec.quiet_period,
                min(stamps[user_id]) + spec.max_window,
            )
            for guild_id in by_guild:
                later[guild_id] = min(later.get(guild_id, due), due)

    batches: dict[int, list[dict]] = {}

    async def _take(routed: AsyncSession, gid: int) -> list:
        reader = require_guild_context(routed)
        # A community whose content is on hold takes no writes: its items wait
        # for the hold to lift.
        if reader.content_read_only:
            return []
        user_id = reader.user_id
        taken = (
            sa_update(BatchedNotice)
            .where(
                col(BatchedNotice.user_id) == user_id,
                col(BatchedNotice.kind) == spec.kind,
                col(BatchedNotice.processed_at).is_(None),
            )
            .values(processed_at=now)
        )
        # A community set to say less is filtered here, where the guild is
        # known — a batch spans guilds, so this cannot be decided once for
        # the whole batch. Its items are taken all the same, so they stop
        # counting as waiting rather than sitting until the GC drops them.
        if not wants_digest(all_prefs.get(user_id), spec.category, guild_id=gid):
            await routed.exec(taken)
            return []
        items = sorted(
            (await routed.exec(taken.returning(BatchedNotice))).scalars(),
            key=lambda item: item.created_at,
        )
        if items:
            batches.setdefault(user_id, []).extend(
                spec.row(item, gid) for item in items
            )
        return []

    # Batches act on membership (no live session exists here) — the
    # system sentinel clears the guild auth-policy gate.
    try:
        await gather_across_guilds(session, ready, _take, on_behalf=True, writes=True)
    finally:
        # What was taken is sent, even when a later reader's take fails: a
        # taken item is not taken again.
        for user_id, batch in batches.items():
            # Send: re-load the user, fresh, in a shared-table context.
            session.expunge_all()
            await set_rls_context(session, Platform(user_id=user_id))
            user = (
                await session.exec(select(User).where(User.id == user_id))
            ).scalar_one_or_none()
            if user is None:  # deleted since the scan — skip, don't abort the pass
                continue
            # Re-read the preferences off the row just reloaded, not the snapshot
            # taken before the cross-guild gather: a channel switched off while the
            # gather was running must not still be delivered to.
            channels = await _channels(session, user, category=spec.category)
            email_batch, push_batch = await _digest_batch(session, batch)
            # Each channel is handed to its outbox, which tries a failed send again
            # itself, so the items never go back to waiting.
            if channels.email and email_batch:
                # No community: a digest gathers from every guild the account is
                # in, so there is no one of them it happened in. Each item carries
                # its own community's answer instead.
                queued = await email_outbox.enqueue(
                    session,
                    user,
                    category=spec.category,
                    prefs=channels.prefs,
                    pieces=spec.pieces(user, email_batch),
                )
                if not queued:
                    logger.warning(
                        "SMTP not configured; %s for %s goes without email",
                        spec.name,
                        user_id,
                    )
            if channels.push and push_batch:
                await notice_outbox.queue_push(
                    session,
                    user,
                    spec.push(user, push_batch),
                    places=places(push_batch),
                )
            await session.commit()

    return later


async def expire_batched_notices(
    routed: AsyncSession, _guild_id: int, *, now: datetime | None = None
) -> None:
    """Drop one community's batched lines older than the retention window.

    Sent items are bookkeeping once the mail is gone. Unsent items of the same
    age are dropped too: they are either orphaned (the user turned the channel
    off in a guild an admin could not reach) or so stale that announcing them
    would be noise.
    """
    cutoff = (now or datetime.now(UTC)) - BATCH_RETENTION
    await routed.exec(
        delete(BatchedNotice).where(col(BatchedNotice.created_at) < cutoff)
    )


async def drop_spent_notifications(*, now: datetime) -> None:
    """Drop the settled mail and the read notifications past their keeping."""
    async with cohorts.system_session(None) as session:
        await set_rls_context(session, Unattributed())
        # Mail that has gone out, or run out of attempts, is bookkeeping on
        # the same terms as a spent digest row.
        dropped = await email_outbox.sweep_settled(session, now=now)
        if dropped:
            logger.info("digest-gc: dropped %d settled email row(s)", dropped)
        await session.commit()
        # Read notifications past their retention go on the same sweep.
        pruned = await user_notifications.prune_read(session, now=now)
        if pruned:
            logger.info("digest-gc: deleted %d read notification(s)", pruned)


def _assignment_row(item, guild_id: int) -> dict:
    return {
        "task_title": item.title,
        "project_name": item.project_name,
        "assigned_by_name": item.actor_name,
        "link": _build_smart_link(
            target_path=item.target_path,
            guild_id=guild_id,  # the item's guild IS the routed schema
        ),
        # The push carries one deep link rather than a list; these let a batch
        # of one point at its task. Ignored by the email, which renders
        # ``link`` per row.
        "task_id": item.target_id,
        "project_id": item.project_id,
        "community_id": guild_id,
        "initiative_id": item.initiative_id,
        "tool": item.tool,
    }


ASSIGNMENT_BATCH = BatchSpec(
    kind=BatchedNoticeKind.task_assignment,
    category=NotificationCategory.assignments,
    row=_assignment_row,
    pieces=email_service.task_assignment_batch_pieces,
    push=_assignment_push,
)


# ── reactions ────────────────────────────────────────────────────────────────

#: How many individual reactions one rolled-up bell line remembers in detail.
#: ``count`` above it stays the whole truth; this only bounds how much of the
#: payload the line carries so a popular comment cannot grow it without limit.
MAX_ROLLED_UP_REACTIONS = 20


# The roster of distinct reactors is deliberately NOT capped. It is what the
# sentence counts ("and 12 others"), so a bound on it is a bound on the truth:
# capping it would freeze the count and understate the crowd on exactly the
# comment where the number matters most. Unlike the detail above it costs one
# integer per person, it can only grow to the number of people who can see the
# comment, and the whole line goes the moment the recipient reads it.


def _rolled_up_reactions(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The individual reactions a bell line is already carrying."""
    return list(data.get("reactions") or [])


def _rolled_up_reactor_ids(data: Mapping[str, Any]) -> list[int]:
    """The distinct people a bell line has rostered, oldest first."""
    return list(data.get("reactor_ids") or [])


def _rolled_up_count(data: Mapping[str, Any]) -> int:
    """How many reactions the line stands for, including any that have rolled
    past :data:`MAX_ROLLED_UP_REACTIONS`."""
    try:
        return int(data.get("count") or 0)
    except TypeError, ValueError:
        return 0


#: What a reaction line carries about where it sits, kept as a line rolls and
#: read back when a gesture is withdrawn.
_REACTION_PLACE = (
    "initiative_id",
    "tool",
    "resource_id",
    "subject_type",
    "subject_id",
    "target_path",
    "smart_link",
)


def _reaction_line(
    entries: Sequence[dict[str, Any]],
    *,
    count: int,
    reactor_ids: Sequence[int],
    target_type: str,
    target_id: int,
    guild_id: int,
    place: Mapping[str, Any],
) -> dict[str, Any]:
    """One bell payload for every reaction rolled up so far.

    ``emoji`` / ``reactor_name`` / ``reactor_id`` keep naming the most recent
    one: a client that predates the rollup still renders a true sentence, and
    the newer client uses them as the reactor it names first. ``reactor_ids``
    is what the sentence counts, so it outlives the detail entries — a line
    whose oldest reactions have rolled off still knows how many people are in
    it. ``place`` is where the line sits and opens (:data:`_REACTION_PLACE`).
    """
    latest = entries[-1] if entries else {}
    return {
        "target_type": target_type,
        "target_id": target_id,
        "community_id": guild_id,
        **{key: place.get(key) for key in _REACTION_PLACE},
        "emoji": latest.get("emoji"),
        "reactor_name": latest.get("reactor_name"),
        "reactor_id": latest.get("reactor_id"),
        "count": count,
        "reactor_count": len(reactor_ids),
        "reactor_ids": list(reactor_ids),
        "reactions": list(entries[-MAX_ROLLED_UP_REACTIONS:]),
    }


async def enqueue_reaction_event(
    session: AsyncSession,
    *,
    author: User,
    reactor: User,
    reaction,
    context_title: str,
    subject: Subject,
    guild_id: int,
) -> None:
    """Record that someone reacted to something ``author`` wrote, on the thread
    or post ``subject`` names.

    Reactions are the lightest signal in the app and they arrive in flurries,
    so every channel digests them — including the bell, which rolls them up per
    thing-reacted-to rather than listing one entry per tap. An unread line
    absorbs the next reaction to the same comment and returns to the top of the
    inbox; once read, the next reaction starts a fresh line. The line is the
    notice worker's to write (:func:`_roll_up_reaction`), once the caller
    commits; email and push wait for the digest worker.
    """
    if author.id == reactor.id:
        return
    target_path = subject.target_path
    reactor_name = await name_here(session, reactor)
    await notice_outbox.enqueue(
        session,
        [
            notice_outbox.row(
                cast(int, author.id),
                guild_id,
                NotificationType.comment_reaction,
                {
                    **_place_of(subject),
                    "target_path": target_path,
                    "smart_link": _build_smart_link(
                        target_path=target_path, guild_id=guild_id
                    ),
                    "target_type": reaction.target_type,
                    "target_id": reaction.target_id,
                    "entry": {
                        "id": reaction.id,
                        "emoji": reaction.emoji,
                        "reactor_id": reactor.id,
                        "reactor_name": reactor_name,
                    },
                },
                kind="reaction",
            )
        ],
    )
    prefs = await notification_prefs.load_prefs_for_delivery(author.id)
    if wants_digest(prefs, NotificationCategory.mentions, guild_id=guild_id):
        session.add(
            BatchedNotice(
                user_id=author.id,
                kind=BatchedNoticeKind.reaction,
                actor_id=reactor.id,
                actor_name=reactor_name,
                target_type=reaction.target_type,
                target_id=reaction.target_id,
                target_path=target_path,
                title=context_title,
                reaction_id=reaction.id,
                emoji=reaction.emoji,
                initiative_id=subject.initiative_id,
                tool=subject.tool.value,
            )
        )


async def withdraw_reaction_event(
    session: AsyncSession,
    *,
    author_id: int,
    reaction_id: int,
    reactor_id: int,
    emoji: str,
    target_type: str,
    target_id: int,
    guild_id: int,
) -> None:
    """Take an un-reacted gesture back out of the unread bell line.

    Written down for the notice worker (:func:`_take_back_reaction`), which
    applies one recipient's rows in order: a reaction taken back before its
    line was written is taken back after it, not lost.
    """
    await notice_outbox.enqueue(
        session,
        [
            notice_outbox.row(
                author_id,
                guild_id,
                NotificationType.comment_reaction,
                {
                    "reaction_id": reaction_id,
                    "reactor_id": reactor_id,
                    "emoji": emoji,
                    "target_type": target_type,
                    "target_id": target_id,
                },
                kind="withdraw",
            )
        ],
    )


async def _roll_up_reaction(
    session: AsyncSession,
    recipient: User,
    notice: NoticeOutboxItem,
    prefs: Mapping[str, Any],
) -> None:
    """Roll one reaction into the recipient's unread line for what was reacted
    to, or start one."""
    data = notice.data
    guild_id = cast(int, notice.guild_id)
    await advisory_lock(
        session,
        LockNamespace.NOTIFICATION_LINE,
        f"reaction-bell:{guild_id}:{data['target_type']}:{data['target_id']}:"
        f"{recipient.id}",
    )
    existing = await user_notifications.find_unread_by_data(
        session,
        user_id=recipient.id,
        notification_type=NotificationType.comment_reaction,
        match={
            "community_id": guild_id,
            "target_type": data["target_type"],
            "target_id": data["target_id"],
        },
    )
    previous: Mapping[str, Any] = (existing.data if existing else None) or {}
    entry = data["entry"]
    roster = _rolled_up_reactor_ids(previous)
    if entry["reactor_id"] not in roster:
        roster.append(entry["reactor_id"])
    line = _reaction_line(
        _rolled_up_reactions(previous) + [entry],
        count=_rolled_up_count(previous) + 1,
        reactor_ids=roster,
        target_type=data["target_type"],
        target_id=data["target_id"],
        guild_id=guild_id,
        place=data,
    )
    if existing is not None:
        await user_notifications.refresh_notification(session, existing, data=line)
        return
    opened = await user_notifications.create_notification(
        session,
        user_id=recipient.id,
        notification_type=NotificationType.comment_reaction,
        data=line,
        prefs=prefs,
    )
    # Phones hear about reactions in a digest; the desktop is told when the
    # line opens, as for a comment thread, so a flurry is one alert.
    if opened is not None and notification_prefs.reachable(
        prefs,
        category=NotificationCategory.mentions,
        channel=Channel.desktop,
        guild_id=guild_id,
        tz_name=recipient.timezone,
    ):
        await user_notifications.announce_on_desktop(session, opened)


async def _take_back_reaction(
    session: AsyncSession, recipient: User, notice: NoticeOutboxItem
) -> None:
    """Take one gesture back out of the recipient's unread line.

    Un-reacting should leave no trace where the recipient has not looked yet,
    the same rule the queued digest line follows. Only a line still holding
    this exact gesture is touched: one the recipient has already read is
    history, and one that has rolled the gesture past the payload cap can no
    longer prove it was ever there, so both are left alone rather than
    decremented on a guess.
    """
    data = notice.data
    # A reaction whose own row is still backing off is taken back there: the
    # line never held it, and must not when that row comes round again.
    guild_id = cast(int, notice.guild_id)
    if await notice_outbox.cancel_pending_reaction(
        session,
        user_id=cast(int, recipient.id),
        guild_id=guild_id,
        reaction_id=data["reaction_id"],
    ):
        return
    target_type, target_id = data["target_type"], data["target_id"]
    reactor_id = data["reactor_id"]
    await advisory_lock(
        session,
        LockNamespace.NOTIFICATION_LINE,
        f"reaction-bell:{guild_id}:{target_type}:{target_id}:{recipient.id}",
    )
    existing = await user_notifications.find_unread_by_data(
        session,
        user_id=recipient.id,
        notification_type=NotificationType.comment_reaction,
        match={
            "community_id": guild_id,
            "target_type": target_type,
            "target_id": target_id,
        },
    )
    if existing is None:
        return
    previous: Mapping[str, Any] = existing.data or {}
    entries = _rolled_up_reactions(previous)
    remaining = [entry for entry in entries if entry.get("id") != data["reaction_id"]]
    if len(remaining) == len(entries):
        return
    count = _rolled_up_count(previous) - 1
    if count <= 0 or not remaining:
        await user_notifications.delete_notification(session, existing)
        return
    # The reactor leaves the roster only once the line remembers nothing else
    # of theirs — a second emoji of theirs still counts them as present. That
    # question can only be answered off the detail, so it is only asked when
    # the detail is complete: past the cap an older gesture of theirs may have
    # rolled off, and dropping them on its absence would undercount a crowd
    # they are still part of.
    roster = _rolled_up_reactor_ids(previous)
    line_remembers_every_gesture = len(entries) == _rolled_up_count(previous)
    if line_remembers_every_gesture and all(
        entry.get("reactor_id") != reactor_id for entry in remaining
    ):
        roster = [rostered for rostered in roster if rostered != reactor_id]
    await user_notifications.refresh_notification(
        session,
        existing,
        data=_reaction_line(
            remaining,
            count=count,
            reactor_ids=roster,
            target_type=target_type,
            target_id=target_id,
            guild_id=guild_id,
            place=previous,
        ),
        bump=False,
    )


def _reaction_push(user: User, reactions: list[dict]) -> push_notifications.Push:
    """A reaction digest as a push.

    A digest of one names its emoji and deep-links to what was reacted to; a
    larger one spans guilds, so it points at My Tasks the way the other
    cross-guild digests do.
    """
    locale = _recipient_locale(user)
    first = reactions[0]
    title = _nt("comment.reaction.title", locale)
    body = _nt(
        "comment.reaction.body",
        locale,
        count=len(reactions),
        actor=first.get("reactor_name") or "",
        emoji=first.get("emoji") or "",
        context=first.get("context_title") or "",
    )
    data: dict[str, str] = {
        "type": NotificationType.comment_reaction.value,
        "count": str(len(reactions)),
        "target_path": MY_TASKS_TARGET_PATH,
    }
    if len(reactions) == 1 and first.get("community_id") is not None:
        data["target_path"] = first["target_path"]
        data["community_id"] = str(first["community_id"])
    return push_notifications.Push(
        cast(int, user.id), NotificationType.comment_reaction, title, body, data
    )


def _reaction_row(item, guild_id: int) -> dict:
    return {
        "emoji": item.emoji,
        "reactor_name": item.actor_name,
        "context_title": item.title,
        "target_path": item.target_path,
        "link": _build_smart_link(target_path=item.target_path, guild_id=guild_id),
        "community_id": guild_id,
        "initiative_id": item.initiative_id,
        "tool": item.tool,
    }


REACTION_BATCH = BatchSpec(
    kind=BatchedNoticeKind.reaction,
    category=NotificationCategory.mentions,
    row=_reaction_row,
    pieces=email_service.reaction_batch_pieces,
    push=_reaction_push,
)

#: Every batch, each sending its own kind of line.
BATCHES: tuple[BatchSpec, ...] = (ASSIGNMENT_BATCH, REACTION_BATCH)


# ── time-driven notices: overdue tasks, hold summaries, reminders ────────────

# A summary goes out when a hold lifts, so the poll only has to be finer than
# the grace period it is bounded by.
HOLD_SUMMARY_POLL_SECONDS = 600


# Events that started within this window are still eligible, so a 0-minute
# ("at start") reminder fires on the next poll rather than being missed.
EVENT_REMINDER_GRACE = timedelta(minutes=5)

# How long past its start a reminder's dispatch row is kept. The scan reads
# none that started before the grace window, so a day is a wide margin.
EVENT_REMINDER_DISPATCH_RETENTION = timedelta(days=1)


async def expire_reminder_dispatches(session: AsyncSession, expiring: Expiring) -> None:
    """Drop dispatch rows past :data:`EVENT_REMINDER_DISPATCH_RETENTION`."""
    cutoff = expiring.now - EVENT_REMINDER_DISPATCH_RETENTION
    await session.exec(
        delete(EventReminderDispatch).where(
            EventReminderDispatch.event_start_at < cutoff
        )
    )


def _starting(lower: datetime, upper: datetime | None = None) -> Any:
    """Events with a start in ``(lower, upper]``, or after ``lower`` with no
    ``upper``: their own, or, repeating, possibly an occurrence's
    (``_starts``)."""
    bounded = () if upper is None else (CalendarEvent.start_at <= upper,)
    return or_(
        and_(
            CalendarEvent.recurrence.is_(None),
            CalendarEvent.start_at > lower,
            *bounded,
        ),
        and_(
            CalendarEvent.recurrence.isnot(None),
            *bounded,
            or_(
                CalendarEvent.recurrence_until.is_(None),
                CalendarEvent.recurrence_until > lower,
            ),
        ),
    )


def _starts(
    start_at: datetime,
    repeat: str | None,
    shift: int,
    lower: datetime,
    upper: datetime,
) -> list[datetime]:
    """An event's starts in ``(lower, upper]``: its own, or each occurrence's."""
    if not repeat:
        return [start_at] if lower < start_at <= upper else []
    try:
        starts = recurrence.between(repeat, start_at, shift, lower, upper)
    except ValueError:
        return []
    return [start for start in starts if start > lower]


async def _left_out(
    session: AsyncSession, event_ids: Iterable[int]
) -> tuple[dict[int, set[datetime]], set[tuple[int, int, datetime]]]:
    """Occurrences of repeating events a reminder leaves out: those with a row
    of their own, which is reminded of as itself, and (by attendee) those
    declined alone."""
    from app.services.tenant import calendar_occurrences

    ids = sorted(set(event_ids))
    if not ids:
        return {}, set()
    declined = (
        await session.exec(
            select(
                CalendarEventAnswer.calendar_event_id,
                CalendarEventAnswer.user_id,
                CalendarEventAnswer.occurrence_start,
            ).where(
                ids_in(CalendarEventAnswer.calendar_event_id, ids),
                CalendarEventAnswer.occurrence_start.is_not(None),  # type: ignore[union-attr]
                CalendarEventAnswer.rsvp_status == RSVPStatus.declined,
            )
        )
    ).all()
    return (
        await calendar_occurrences.changed_starts(session, ids),
        {(event_id, user_id, start) for event_id, user_id, start in declined},
    )


def _overdue_assignments(*columns: Any, overdue: bool = True) -> Any:
    """Assigned, unfinished, past-due tasks in the routed guild schema.

    Template projects are excluded: their tasks are blueprints, not work, so a
    due date on one is never actually overdue. Archived projects and archived
    tasks are excluded for the same reason — archiving is how a user says the
    work is off their plate, so a past due date on one is not a deadline the
    digest should still be chasing. This matches the filters the cross-guild My
    Tasks list already applies. ``overdue=False`` takes the due date as it
    stands, past or not.
    """
    statement = (
        select(*columns)
        .select_from(Task)
        .join(Project, Task.project_id == Project.id)
        .join(Initiative, Project.initiative_id == Initiative.id)
        .join(TaskAssignee, TaskAssignee.task_id == Task.id)
        .join(TaskStatus, Task.task_status_id == TaskStatus.id)
        .where(
            Project.is_template.is_(False),
            Project.archived_at.is_(None),
            Task.archived_at.is_(None),
            Task.due_date.is_not(None),
            TaskStatus.category != TaskStatusCategory.done,
        )
    )
    if overdue:
        statement = statement.where(Task.due_date < datetime.now(UTC))
    return statement


def next_overdue(after: datetime | None = None) -> Any:
    """When an assigned, unfinished task in the routed community first is (or
    was) overdue; with ``after``, the first deadline from then on."""
    statement = _overdue_assignments(func.min(Task.due_date), overdue=False)
    if after is not None:
        statement = statement.where(Task.due_date >= after)
    return statement


async def _overdue_tasks_for_reader(
    session: AsyncSession, guild_id: int, _until: datetime, _zone: str | None
) -> list[dict]:
    """Overdue tasks assigned to the reader the session is routed as, *in the
    routed guild schema*."""
    user_id = require_guild_context(session).user_id
    rows = (
        await session.exec(
            _overdue_assignments(
                Task, Project.name, Project.id, Project.initiative_id
            ).where(TaskAssignee.user_id == user_id)
        )
    ).all()
    return [
        {
            "title": task.title,
            "at": task.due_date,
            "project_name": project_name,
            "due_date": task.due_date.strftime("%Y-%m-%d %H:%M UTC")
            if task.due_date
            else "N/A",
            "link": _build_smart_link(
                target_path=_task_target_path(task.id, project_id), guild_id=guild_id
            ),
            "community_id": guild_id,
            "initiative_id": initiative_id,
            "tool": Tool.project.value,
        }
        for task, project_name, project_id, initiative_id in rows
    ]


def _overdue_push(user: User, tasks: list[dict]) -> push_notifications.Push:
    """The overdue digest as a push.

    The digest spans every guild the user belongs to, so the tap lands on My
    Tasks — the cross-guild list — rather than on any one task. It carries no
    ``guild_id`` for that reason; the mobile tap handler treats a bare
    ``target_path`` as an app-level route.
    """
    locale = _recipient_locale(user)
    title = _nt("task.overdue.title", locale)
    body = _nt("task.overdue.body", locale, count=len(tasks), title=tasks[0]["title"])
    data = {
        "type": NotificationType.overdue_tasks.value,
        "count": str(len(tasks)),
        "target_path": MY_TASKS_TARGET_PATH,
    }
    return push_notifications.Push(
        cast(int, user.id), NotificationType.overdue_tasks, title, body, data
    )


#: How far ahead a visit looks for what may be coming up: a weekly digest's
#: week, and a day beside it.
COMING_UP_REACH = timedelta(days=8)


def coming_up_tasks(*columns: Any, after: datetime, until: datetime | None) -> Any:
    """Assigned, unfinished tasks due in ``(after, until]``, or after ``after``
    with no ``until``."""
    statement = _overdue_assignments(*columns, overdue=False).where(
        Task.due_date > after
    )
    return statement if until is None else statement.where(Task.due_date <= until)


def attending(*columns: Any, after: datetime, until: datetime | None) -> Any:
    """Attendance of events with a start in ``(after, until]`` (or after
    ``after``), less those declined whole."""
    from app.services.tenant import calendar_occurrences

    return (
        select(*columns)
        .select_from(CalendarEventAttendee)
        .join(
            CalendarEvent, CalendarEventAttendee.calendar_event_id == CalendarEvent.id
        )
        .where(
            ~calendar_occurrences.answered(
                CalendarEventAttendee.user_id, RSVPStatus.declined
            ),
            CalendarEvent.deleted_at.is_(None),
            _starting(after, until),
        )
    )


async def _coming_up_for_reader(
    session: AsyncSession, guild_id: int, until: datetime, zone: str | None
) -> list[dict]:
    """What the reader the session is routed as has due or starting before
    ``until``, in the routed community."""
    user_id = require_guild_context(session).user_id
    now = datetime.now(UTC)
    tasks = (
        await session.exec(
            coming_up_tasks(
                Task,
                Project.name,
                Project.id,
                Project.initiative_id,
                after=now,
                until=until,
            ).where(TaskAssignee.user_id == user_id)
        )
    ).all()
    items = [
        {
            "kind": "task",
            "title": task.title,
            "project_name": project_name,
            "at": task.due_date,
            "when": _when(task.due_date, zone),
            "link": _build_smart_link(
                target_path=_task_target_path(task.id, project_id), guild_id=guild_id
            ),
            "community_id": guild_id,
            "initiative_id": initiative_id,
            "tool": Tool.project.value,
        }
        for task, project_name, project_id, initiative_id in tasks
    ]
    events = (
        await session.exec(
            attending(CalendarEvent, Calendar.initiative_id, after=now, until=until)
            .join(Calendar, Calendar.id == CalendarEvent.calendar_id)
            .where(CalendarEventAttendee.user_id == user_id)
        )
    ).all()
    changed, declined = await _left_out(
        session, {event.id for event, _ in events if event.recurrence}
    )
    items += [
        {
            "kind": "event",
            "title": event.title,
            "at": start,
            "when": _when(start, zone, all_day=event.all_day),
            "link": _build_smart_link(
                target_path=reference_path("calendar_event", event.id),
                guild_id=guild_id,
            ),
            "community_id": guild_id,
            "initiative_id": initiative_id,
            "tool": Tool.calendar.value,
        }
        for event, initiative_id in events
        for start in _starts(
            event.start_at, event.recurrence, event.recurrence_shift, now, until
        )
        if (event.id, user_id, start) not in declined
        and start not in changed.get(event.id, ())
    ]
    return items


def _coming_up_push(user: User, items: list[dict]) -> push_notifications.Push:
    """The coming-up digest as a push, landing on the app's home."""
    locale = _recipient_locale(user)
    title = _nt("comingUp.title", locale)
    body = _nt("comingUp.body", locale, count=len(items), title=items[0]["title"])
    data = {
        "type": NotificationType.coming_up.value,
        "count": str(len(items)),
        "target_path": MY_TASKS_TARGET_PATH,
    }
    return push_notifications.Push(
        cast(int, user.id), NotificationType.coming_up, title, body, data
    )


@dataclass(frozen=True)
class ScheduledDigest:
    """A digest that goes out at the time each account chose for it."""

    category: NotificationCategory
    #: The ``users`` column each day's is claimed on.
    stamp: Any
    #: What the reader the session is routed as has in it, in the routed
    #: community, up to the next one; given that and the reader's zone. Each
    #: item's ``at`` orders the list, soonest first, across communities.
    read: Callable[[AsyncSession, int, datetime, str | None], Awaitable[list[dict]]]
    pieces: Callable[[User, Sequence[dict]], email_service.EmailPieces]
    push: Callable[[User, list[dict]], push_notifications.Push]


OVERDUE_DIGEST = ScheduledDigest(
    category=NotificationCategory.overdue,
    stamp=User.last_overdue_notification_at,
    read=_overdue_tasks_for_reader,
    pieces=email_service.overdue_tasks_pieces,
    push=_overdue_push,
)

COMING_UP_DIGEST = ScheduledDigest(
    category=NotificationCategory.coming_up,
    stamp=User.last_coming_up_digest_at,
    read=_coming_up_for_reader,
    pieces=email_service.coming_up_pieces,
    push=_coming_up_push,
)


def _scheduled_scan(
    digest: ScheduledDigest,
    *,
    now: datetime,
    people_here: Callable[[AsyncSession], Awaitable[Iterable[int]]],
    next_here: Callable[[AsyncSession], Awaitable[datetime | None]],
) -> Scan:
    """Send ``digest`` to the accounts that want it as of ``now``.

    Starts from the work: each live community is asked once who has something
    for it (``people_here``) and when it next will (``next_here``), and only
    those accounts are read. Their items are then gathered from their own
    communities with their membership context — no all-guild access.
    """
    # Who has something for it anywhere, and in which communities.
    people: dict[int, list[int]] = {}
    # Each community's next change still to come.
    ahead: dict[int, datetime] = {}

    async def _visit(routed: AsyncSession, guild_id: int) -> None:
        for user_id in await people_here(routed):
            people.setdefault(user_id, []).append(guild_id)
        upcoming = await next_here(routed)
        if upcoming is not None:
            ahead[guild_id] = upcoming

    async def _finish() -> dict[int, datetime]:
        later: dict[int, datetime] = {}
        if people:
            async with cohorts.system_session(None) as session:
                await set_rls_context(session, Unattributed())
                later = await _send_scheduled(session, digest, people, now=now)
        for guild_id, upcoming in ahead.items():
            later[guild_id] = min(later.get(guild_id, upcoming), upcoming)
        return later

    return Scan(Scope.LIVE, _visit, _finish)


def overdue_scan(*, now: datetime) -> Scan:
    """Send overdue-task digests as of ``now``."""

    async def _people(routed: AsyncSession) -> Iterable[int]:
        return (
            await routed.exec(_overdue_assignments(TaskAssignee.user_id).distinct())
        ).scalars()

    async def _next(routed: AsyncSession) -> datetime | None:
        return (await routed.exec(next_overdue(after=now))).scalar()

    return _scheduled_scan(
        OVERDUE_DIGEST, now=now, people_here=_people, next_here=_next
    )


def coming_up_scan(*, now: datetime) -> Scan:
    """Send coming-up digests as of ``now``."""
    reach = now + COMING_UP_REACH

    async def _people(routed: AsyncSession) -> Iterable[int]:
        tasks = await routed.exec(
            coming_up_tasks(TaskAssignee.user_id, after=now, until=reach).distinct()
        )
        events = await routed.exec(
            attending(CalendarEventAttendee.user_id, after=now, until=reach).distinct()
        )
        return {*tasks.scalars(), *events.scalars()}

    async def _next(routed: AsyncSession) -> datetime | None:
        # Work past the reach comes into it within a day.
        further = await routed.exec(
            select(
                or_(
                    exists(coming_up_tasks(Task.id, after=reach, until=None)),
                    exists(attending(CalendarEvent.id, after=reach, until=None)),
                )
            )
        )
        return now + timedelta(days=1) if further.scalar() else None

    return _scheduled_scan(
        COMING_UP_DIGEST, now=now, people_here=_people, next_here=_next
    )


async def _send_scheduled(
    session: AsyncSession,
    digest: ScheduledDigest,
    people: dict[int, list[int]],
    *,
    now: datetime,
) -> dict[int, datetime]:
    """Send ``digest`` to the accounts ``people`` names that want it and are
    due. Returns when each of those communities is next due: the soonest
    digest time among its people."""
    later: dict[int, datetime] = {}

    def _next(user_id: int, at: datetime) -> None:
        for guild_id in people[user_id]:
            later[guild_id] = min(later.get(guild_id, at), at)

    users = (
        (await session.exec(select(User).where(ids_in(User.id, people))))
        .scalars()
        .all()
    )
    # Settings are sparse and default per category, so filtering happens here
    # through the same resolution the live path uses rather than as a second
    # copy of it expressed in SQL.
    all_prefs = await notification_prefs.load_prefs_for(session, [u.id for u in users])
    # Capture plain fields up front: gathering routes per guild and expunges the
    # identity map, which would detach these ORM rows. The channel preferences
    # are deliberately NOT snapshotted here; they are read off the freshly
    # reloaded row at delivery time.
    candidates = [
        (
            u.id,
            u.timezone,
            notification_prefs.digest_schedule(all_prefs.get(u.id), digest.category),
            getattr(u, digest.stamp.key),
        )
        for u in users
        if wants_digest(all_prefs.get(u.id), digest.category)
    ]
    # Who is due now, at which of their days, and in which zone.
    due: dict[int, tuple[notification_prefs.DigestSlot, str | None]] = {}
    for user_id, user_tz, schedule, last_at in candidates:
        slot = notification_prefs.digest_slot(schedule, tz_name=user_tz, now=now)
        if now < slot.today:
            _next(user_id, slot.today if slot.on_today else slot.following)
        elif not slot.on_today or (last_at and last_at >= slot.day_start):
            _next(user_id, slot.following)
        else:
            due[user_id] = (slot, user_tz)

    async def _read(routed: AsyncSession, guild_id: int) -> list[tuple[int, dict]]:
        user_id = require_guild_context(routed).user_id
        slot, zone = due[user_id]
        return [
            (user_id, item)
            for item in await digest.read(routed, guild_id, slot.following, zone)
        ]

    # Each one's items, read in each of their communities as them. Every
    # community they belong to, not only those this pass visited: today's is
    # claimed once, so it has to hold them all.
    found: dict[int, list[dict]] = {user_id: [] for user_id in due}
    for user_id, item in await gather_across_guilds(
        session,
        {user_id: await member_guild_ids(session, user_id) for user_id in due},
        _read,
        on_behalf=True,
    ):
        found[user_id].append(item)
    for user_id, items in found.items():
        slot, _zone = due[user_id]
        if not items:
            _next(user_id, slot.following)
            continue
        items.sort(key=lambda item: item["at"])
        # Re-load the user, fresh, to send + stamp it. The
        # email/stamp touch only shared tables, so the user-only context is fine.
        session.expunge_all()
        await set_rls_context(session, Platform(user_id=user_id))
        user = (
            await session.exec(select(User).where(User.id == user_id))
        ).scalar_one_or_none()
        if (
            user is None
        ):  # deleted between the snapshot and now — skip, don't abort the pass
            continue
        # Today's is claimed by stamping it in the transaction that queues it,
        # so it goes out once however many processes sweep at the same moment:
        # another waits on the row, then finds the day taken.
        claimed = await session.exec(
            sa_update(User)
            .where(
                User.id == user_id,
                or_(digest.stamp.is_(None), digest.stamp < slot.day_start),
            )
            .values({digest.stamp: now})
        )
        if not claimed.rowcount:
            await session.rollback()
            _next(user_id, slot.following)
            continue
        # A channel that is merely unconfigured (no SMTP, no FCM) hands the day
        # back below, so the next poll tries again instead of the user's one
        # digest being burnt. Preferences are re-read off the row just
        # reloaded, not the snapshot taken before the cross-guild gather, so a
        # channel switched off meanwhile stays quiet.
        delivered = False
        channels = await _channels(session, user, category=digest.category)
        email_items, push_items = await _digest_batch(session, items)
        if channels.email and email_items:
            delivered = await email_outbox.enqueue(
                session,
                user,
                category=digest.category,
                prefs=channels.prefs,
                pieces=digest.pieces(user, email_items),
            )
            if delivered:
                logger.info(
                    "%s digest: queued %d item(s) for user %s",
                    digest.category.value,
                    len(email_items),
                    user_id,
                )
            else:
                logger.warning(
                    "SMTP not configured; skipping %s digest for %s",
                    digest.category.value,
                    user_id,
                )
        if channels.push and push_items:
            delivered = (
                await notice_outbox.queue_push(
                    session,
                    user,
                    digest.push(user, push_items),
                    places=places(push_items),
                )
                or delivered
            )
        if delivered:
            await session.commit()
            _next(user_id, slot.following)
        else:
            # Handed back: tried again on the next look.
            await session.rollback()
            _next(user_id, now)
    return later


# Holds: one summary when a hold lifts
#
# Two of the three holds end with somebody coming back to news they have not
# seen: a pause, and the nightly quiet-hours window. Both say the same thing
# when they lift, so they say it through one pass.
#
# What arrives is split by channel, and deliberately so. The **email** is the
# content itself — the held rows drain out of the outbox as one digest, which
# is what they were waiting for, and nothing here composes it. The **push** is
# a count, because a push is a thing you glance at and a fortnight of headlines
# is not glanceable. The bell needs neither: it has been collecting all along.
#
# The third hold, being at the keyboard, has nothing to summarise. They were
# here; the bell told them.


async def _hold_summary_rows(
    session: AsyncSession, *, user_id: int, since: datetime, until: datetime
) -> list[tuple[NotificationCategory, int | None, int]]:
    """What was held back, grouped by category and community.

    A query, not a queue. Everything suppressed while the hold was on is
    already sitting in the inbox unread and stamped inside the stretch, so
    there is nothing else to record and nothing to drain.
    """
    stmt = (
        select(
            Notification.type,
            Notification.guild_id,
            func.count().label("total"),
        )
        .where(
            Notification.user_id == user_id,
            Notification.read_at.is_(None),
            Notification.created_at >= since,
            Notification.created_at < until,
        )
        .group_by(Notification.type, Notification.guild_id)
    )
    rows = (await session.exec(stmt)).all()
    grouped: dict[tuple[NotificationCategory, int | None], int] = {}
    for notification_type, guild_id, total in rows:
        key = (category_of(NotificationType(notification_type)), guild_id)
        grouped[key] = grouped.get(key, 0) + int(total)
    return [
        (category, guild_id, total) for (category, guild_id), total in grouped.items()
    ]


def _rows_for(
    channel: Channel,
    rows: list[tuple[NotificationCategory, int | None, int]],
    *,
    prefs: Mapping[str, Any],
) -> list[tuple[NotificationCategory, int | None, int]]:
    """The part of a summary ``channel`` may carry.

    Resolved per (category, community) exactly as the live path resolves it, so
    a summary never counts something the account has switched off, and a
    summary with nothing left to say is not sent at all.
    """
    return [
        (category, guild_id, count)
        for category, guild_id, count in rows
        if notification_prefs.wants(
            prefs,
            category=category,
            channel=channel,
            guild_id=guild_id,
        )
    ]


def _section_of(prefs: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = prefs.get(key)
    return value if isinstance(value, Mapping) else {}


def _lift_stamps(prefs: Mapping[str, Any]) -> dict[str, str]:
    """When each kind of hold was last summarised.

    Per kind, because a pause and a quiet-hours window end independently and
    one covering the other's stretch would strand a summary that never went.
    """
    raw = _section_of(_section_of(prefs, "holds"), "last_summary_at")
    return {k: v for k, v in raw.items() if isinstance(v, str)}


def _covered(
    stamps: Mapping[str, str],
    kind: notification_prefs.HoldKind,
    closed: datetime,
) -> bool:
    raw = stamps.get(kind.value)
    if not isinstance(raw, str):
        return False
    try:
        return datetime.fromisoformat(raw) >= closed
    except ValueError:
        return False


async def _record_lift(
    session: AsyncSession,
    *,
    user_id: int,
    prefs: dict[str, Any],
    lift: notification_prefs.Lift,
    summarised: bool,
) -> None:
    """Write down that this hold has been dealt with, in ``prefs`` — the
    document as the pass locked it, so nothing saved meanwhile is lost.

    A lapsed pause is cleared whether or not a push could go, and only the
    push is at stake: the content itself left through the outbox when the hold
    lifted, so a deployment without push costs the count, never the news. A
    quiet-hours window keeps a stamp instead, because the window comes round
    again.
    """
    fresh = dict(prefs)
    if lift.kind is notification_prefs.HoldKind.pause:
        fresh.pop("pause", None)
    elif summarised:
        holds = dict(_section_of(fresh, "holds"))
        stamps = dict(_lift_stamps(fresh))
        stamps[lift.kind.value] = lift.closed.isoformat()
        holds["last_summary_at"] = stamps
        fresh["holds"] = holds
    else:
        return
    await notification_prefs.save_prefs(session, user_id, fresh)
    await session.commit()


async def _run_hold_summary_pass(session: AsyncSession, *, now: datetime) -> None:
    """Tell each account what it missed, once, when a hold lifts.

    Only accounts that have set a hold can have one lift, so only they are
    read: a pause or a quiet-hours window is a key in the settings document,
    and an account without either has nothing to summarise.
    """
    holders = select(UserNotificationPrefs.user_id).where(
        UserNotificationPrefs.prefs.has_any(  # type: ignore[union-attr]
            postgresql.array(
                [
                    notification_prefs.HoldKind.pause.value,
                    notification_prefs.HoldKind.quiet_hours.value,
                ]
            )
        )
    )
    users = (
        (await session.exec(select(User).where(User.id.in_(holders)))).scalars().all()
    )
    all_prefs = await notification_prefs.load_prefs_for(
        session, [user.id for user in users]
    )
    for user in users:
        prefs = all_prefs.get(user.id)
        if not prefs:
            continue
        lift = notification_prefs.last_lift(prefs, tz_name=user.timezone, now=now)
        if lift is None:
            continue
        if _covered(_lift_stamps(prefs), lift.kind, lift.closed):
            continue
        # The account's settings row is held until its summary is recorded, and
        # the question asked again of what it holds now: a summary goes out
        # once however many processes sweep at the same moment.
        held = (
            await session.exec(
                select(UserNotificationPrefs)
                .where(UserNotificationPrefs.user_id == user.id)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        locked = dict(held.prefs or {}) if held is not None else None
        lift = (
            notification_prefs.last_lift(locked, tz_name=user.timezone, now=now)
            if locked is not None
            else None
        )
        if (
            locked is None
            or lift is None
            or _covered(_lift_stamps(locked), lift.kind, lift.closed)
        ):
            await session.commit()
            continue
        prefs = locked

        held_rows = await _hold_summary_rows(
            session, user_id=user.id, since=lift.opened, until=lift.closed
        )
        # Only what each community still lets leave the app is counted.
        policies = await notification_policy.for_send_many(
            session, {guild_id for _, guild_id, _ in held_rows}
        )
        held_rows = [row for row in held_rows if policies[row[1]].push]
        if _rows_for(Channel.desktop, held_rows, prefs=prefs):
            # The desktop app says so from the bell, which already holds it all.
            notification_stream.queue_summary_alert(session, cast(int, user.id))
        rows = _rows_for(Channel.push, held_rows, prefs=prefs)
        if not rows:
            # Nothing the push may carry is a covered summary, not one to
            # reconsider on every poll.
            await _record_lift(
                session, user_id=user.id, prefs=prefs, lift=lift, summarised=True
            )
            continue

        locale = _recipient_locale(user)
        key = (
            "holds.pause"
            if lift.kind is notification_prefs.HoldKind.pause
            else "quietHours.summary"
        )
        summarised = await notice_outbox.queue_push(
            session,
            user,
            push_notifications.Push(
                cast(int, user.id),
                sample_type(rows[0][0]),
                _nt(f"{key}.title", locale),
                _nt(f"{key}.body", locale, count=sum(count for _, _, count in rows)),
                {"type": f"{lift.kind.value}_summary", "target_path": "/notifications"},
            ),
            {guild_id for _, guild_id, _ in rows},
        )
        await _record_lift(
            session, user_id=user.id, prefs=prefs, lift=lift, summarised=summarised
        )
        await session.commit()


async def process_hold_summaries() -> None:
    async with SystemSessionLocal() as session:
        await _run_hold_summary_pass(session, now=datetime.now(UTC))


async def reminder_scan(*, now: datetime) -> Scan:
    """Dispatch lead-time reminders for upcoming calendar events, as of
    ``now``.

    Considers events starting within the next day (the widest lead preset)
    whose attendees opted into reminders, and fires once per (event, user,
    start time) — keyed on the start so a reschedule re-arms the reminder, and
    each occurrence of a repeating event has its own.
    Attendees who RSVP'd ``declined`` are skipped.

    Starts from what is due: each community visited is asked once which
    attendees have a reminder due and unsent, and only those attendees' leads
    are read. Only those accounts are then
    routed into only those communities, with their own membership context, to
    dispatch reminders for the events they attend there.
    """
    from app.services.tenant import calendar_occurrences

    horizon = now + timedelta(days=1)
    # Allow events that started within the grace window so a 0-minute
    # ("at the time of the event") reminder still fires on the next poll.
    lower = now - EVENT_REMINDER_GRACE
    # Each attendee's lead, read as the visits find them; absent for one who
    # asked not to be reminded.
    lead: dict[int, timedelta] = {}
    asked: set[int] = set()
    # Each community is asked once which of those accounts have a reminder due
    # and not yet sent; only they are routed into it below.
    due_in: dict[int, set[int]] = {}

    # Read a day past the horizon: the longest lead is a day, so every
    # reminder that comes due before the next look falls inside it.
    ahead = horizon + timedelta(days=1)
    attending = (
        ~calendar_occurrences.answered(
            CalendarEventAttendee.user_id, RSVPStatus.declined
        ),
        CalendarEvent.deleted_at.is_(None),
    )

    async def _visit(routed: AsyncSession, guild_id: int) -> datetime | None:
        """Note who has a reminder due here, and answer when the next one is."""
        rows = (
            await routed.exec(
                select(
                    CalendarEventAttendee.user_id,
                    CalendarEvent.id,
                    CalendarEvent.start_at,
                    CalendarEvent.recurrence,
                    CalendarEvent.recurrence_shift,
                )
                .join(
                    CalendarEvent,
                    CalendarEventAttendee.calendar_event_id == CalendarEvent.id,
                )
                .where(*attending, _starting(lower, ahead))
            )
        ).all()
        upcoming: list[datetime] = []
        unread = {row[0] for row in rows} - asked
        if unread:
            # The read ends first, so the lookup never waits on this visit's
            # own connection.
            await routed.commit()
            lead.update(await accounts_service.load_event_reminder_leads(unread))
            asked.update(unread)
        rows = [row for row in rows if row[0] in lead]
        if rows:
            sent = set(
                (
                    await routed.exec(
                        select(
                            EventReminderDispatch.event_id,
                            EventReminderDispatch.user_id,
                            EventReminderDispatch.event_start_at,
                        ).where(
                            ids_in(
                                EventReminderDispatch.event_id,
                                {row[1] for row in rows},
                            ),
                            EventReminderDispatch.event_start_at > lower,
                        )
                    )
                ).all()
            )
            changed, declined = await _left_out(
                routed, {row[1] for row in rows if row[3]}
            )
            for user_id, event_id, start_at, repeat, shift in rows:
                for start in _starts(start_at, repeat, shift, lower, ahead):
                    if (
                        (event_id, user_id, start) in sent
                        or (event_id, user_id, start) in declined
                        or start in changed.get(event_id, ())
                    ):
                        continue
                    if start - lead[user_id] <= now:
                        due_in.setdefault(user_id, set()).add(guild_id)
                    else:
                        upcoming.append(start - lead[user_id])
        # Anything starting past what was read is looked at again in a day.
        if (
            await routed.exec(
                select(
                    exists()
                    .where(
                        CalendarEventAttendee.calendar_event_id == CalendarEvent.id,
                        *attending,
                    )
                    .where(
                        or_(
                            and_(
                                CalendarEvent.recurrence.is_(None),
                                CalendarEvent.start_at > ahead,
                            ),
                            and_(
                                CalendarEvent.recurrence.isnot(None),
                                or_(
                                    CalendarEvent.recurrence_until.is_(None),
                                    CalendarEvent.recurrence_until > ahead,
                                ),
                            ),
                        )
                    )
                )
            )
        ).scalar_one():
            upcoming.append(now + timedelta(days=1))
        return min(upcoming, default=None)

    async def _dispatch(session: AsyncSession, guild_id: int) -> list:
        reader = require_guild_context(session)
        # A community whose content is on hold records nothing, so it reminds
        # of nothing until the hold lifts.
        if reader.content_read_only:
            return []
        user_id = reader.user_id
        events = (
            (
                await session.exec(
                    select(CalendarEvent)
                    .join(
                        CalendarEventAttendee,
                        CalendarEventAttendee.calendar_event_id == CalendarEvent.id,
                    )
                    .where(
                        CalendarEventAttendee.user_id == user_id,
                        ~calendar_occurrences.answered(
                            CalendarEventAttendee.user_id, RSVPStatus.declined
                        ),
                        CalendarEvent.deleted_at.is_(None),
                        _starting(lower, horizon),
                    )
                )
            )
            .scalars()
            .all()
        )
        # Capture before the per-reminder commits expire/detach the rows.
        changed, declined = await _left_out(
            session, {event.id for event in events if event.recurrence}
        )
        due = [
            (event.id, start)
            for event in events
            for start in _starts(
                event.start_at,
                event.recurrence,
                event.recurrence_shift,
                lower,
                horizon,
            )
            if start - lead[user_id] <= now
            and (event.id, user_id, start) not in declined
            and start not in changed.get(event.id, ())
        ]
        # A repeat's reminder opens the occurrence it is about.
        repeating = {event.id for event in events if event.recurrence}
        for event_id, start_at in due:
            # Reserve the dedup row before dispatching (reserve-then-send).
            # The reservation is the claim: a row already there — this pass's
            # earlier run, or another process sweeping now — means it is
            # somebody else's to send.
            reserved = await session.exec(
                pg_insert(EventReminderDispatch)
                .values(
                    event_id=event_id,
                    user_id=user_id,
                    event_start_at=start_at,
                    sent_at=datetime.now(UTC),
                )
                .on_conflict_do_nothing()
            )
            await session.commit()
            if not reserved.rowcount:
                continue
            event = (
                await session.exec(
                    select(CalendarEvent).where(CalendarEvent.id == event_id)
                )
            ).scalar_one_or_none()
            if event is None:
                continue  # deleted mid-run; dedup row stays so we don't retry
            await notify(
                session,
                NotificationType.event_reminder,
                [user_id],
                about=("calendar_event", event_id),
                key="event.reminder",
                values={
                    "event": event.title,
                    "when": lambda reader, _event=event, _start=start_at: event_when(
                        _event, reader, _start
                    ),
                },
                data={
                    "event_id": event_id,
                    "start_at": start_at.isoformat(),
                    **(
                        {
                            "target_path": reference_path("calendar_event", event_id)
                            + "?"
                            # In Z form: a "+" in a link reads back as a space.
                            + urlencode(
                                {"occurrence": f"{start_at:%Y-%m-%dT%H:%M:%SZ}"}
                            )
                        }
                        if event_id in repeating
                        else {}
                    ),
                },
            )
            await session.commit()
        return []

    async def _finish() -> None:
        async with cohorts.system_session(None) as session:
            # Through the seam, as each account whose reminders these are: what
            # the sweep may see of a community is what that account may see.
            await gather_across_guilds(
                session,
                {user_id: sorted(guild_ids) for user_id, guild_ids in due_in.items()},
                _dispatch,
                on_behalf=True,
                writes=True,
            )

    return Scan(Scope.LIVE, _visit, _finish)


def task_reminder_scan(*, now: datetime) -> Scan:
    """Send each member the reminders they set on tasks, as of ``now``.

    Each community visited is asked who has a reminder due and not yet sent;
    only they are routed into only those communities, as themselves, to send
    them. A reminder is claimed by marking it sent in the transaction that
    records its notice, so it goes once whoever else is sweeping, and a sweep
    that fails before the notice is saved leaves it for the next. A task finished, archived or trashed by then,
    or one the member can no longer open, reminds of nothing. A reminder is
    told as subscription news, so it is switched off where they are.
    """
    due_in: dict[int, set[int]] = {}
    due = and_(
        col(PersonalItem.remind_at).is_not(None),
        col(PersonalItem.reminded_at).is_(None),
    )

    async def _visit(routed: AsyncSession, guild_id: int) -> datetime | None:
        """Note who has a reminder due here, and answer when the next one is."""
        people = (
            await routed.exec(
                select(PersonalItem.user_id)
                .where(due, col(PersonalItem.remind_at) <= now)
                .distinct()
            )
        ).all()
        for (user_id,) in people:
            due_in.setdefault(user_id, set()).add(guild_id)
        return (
            await routed.exec(
                select(func.min(PersonalItem.remind_at)).where(
                    due, col(PersonalItem.remind_at) > now
                )
            )
        ).scalar_one()

    async def _dispatch(session: AsyncSession, guild_id: int) -> list:
        reader = require_guild_context(session)
        # A community whose content is on hold records nothing, so it reminds
        # of nothing until the hold lifts.
        if reader.content_read_only:
            return []
        user_id = reader.user_id
        claimed = (
            await session.exec(
                sa_update(PersonalItem)
                .where(
                    due,
                    col(PersonalItem.user_id) == user_id,
                    col(PersonalItem.remind_at) <= now,
                )
                .values(reminded_at=datetime.now(UTC))
                .returning(PersonalItem.entity_id)
            )
        ).all()
        task_ids = [task_id for (task_id,) in claimed]
        if not task_ids:
            return []
        tasks = (
            (
                await session.exec(
                    select(Task)
                    .join(TaskStatus, TaskStatus.id == Task.task_status_id)
                    .where(
                        ids_in(col(Task.id), task_ids),
                        col(Task.archived_at).is_(None),
                        TaskStatus.category != TaskStatusCategory.done,
                    )
                )
            )
            .scalars()
            .all()
        )
        for task in tasks:
            await notify(
                session,
                NotificationType.task_reminder,
                [user_id],
                about=("task", task.id),
                key="task.reminder",
                values={"task": task.title},
                data={"task_id": task.id},
            )
        await session.commit()
        return []

    async def _finish() -> None:
        async with cohorts.system_session(None) as session:
            # Through the seam, as each account whose reminders these are: what
            # the sweep may see of a community is what that account may see.
            await gather_across_guilds(
                session,
                {user_id: sorted(guild_ids) for user_id, guild_ids in due_in.items()},
                _dispatch,
                on_behalf=True,
                writes=True,
            )

    return Scan(Scope.LIVE, _visit, _finish)


# ── notices about your own account ───────────────────────────────────────────


async def queue_avatar_removed(session: AsyncSession, *, user: User) -> None:
    """Tell a user their profile picture was taken down.

    In-app only. There is no preference to consult and no email or push: this
    is not something a user opts out of being told, and it is not urgent enough
    to interrupt them on a device.

    Queues rather than sends: the caller commits, so the removal and the notice
    of it land together or not at all. A picture that vanished with no
    explanation is a support ticket.
    """
    await notice_outbox.enqueue(
        session,
        [
            notice_outbox.row(
                cast(int, user.id),
                None,
                NotificationType.avatar_removed,
                {"target_path": "/profile"},
            )
        ],
    )


async def queue_profile_field_cleared(
    session: AsyncSession, *, user: User, field: str
) -> None:
    """Tell a user staff cleared part of their profile: their names in
    communities, their status line or their decorations, by ``field``.

    In-app only, and queued rather than sent, for the same reasons as
    :func:`queue_avatar_removed`.
    """
    await notice_outbox.enqueue(
        session,
        [
            notice_outbox.row(
                cast(int, user.id),
                None,
                NotificationType.profile_field_cleared,
                {"field": field, "target_path": "/profile"},
            )
        ],
    )


async def queue_username_changed(
    session: AsyncSession, *, user: User, previous_handle: str
) -> None:
    """Tell a user a moderator changed their username.

    Carries the handle they had, because the one they have is already on
    screen and the one they lost is what they will look for.

    In-app only, and queued rather than sent, for the same reasons as
    :func:`queue_avatar_removed`: not something to opt out of, not urgent
    enough to interrupt, and it lands with the change or not at all.
    """
    await notice_outbox.enqueue(
        session,
        [
            notice_outbox.row(
                cast(int, user.id),
                None,
                NotificationType.username_changed,
                {
                    "previous_handle": previous_handle,
                    "target_path": "/profile/account",
                },
            )
        ],
    )


async def queue_account_suspended(
    session: AsyncSession, *, user: User, reason: str | None = None
) -> None:
    """Tell a user their account was suspended, and why if a reason was given.

    They can still sign in, which is the only reason telling them works: a
    suspension nobody could read would present as the app quietly breaking.
    """
    await notice_outbox.enqueue(
        session,
        [
            notice_outbox.row(
                cast(int, user.id),
                None,
                NotificationType.account_suspended,
                {"reason": reason, "target_path": "/profile/account"},
            )
        ],
    )


async def queue_account_unsuspended(session: AsyncSession, *, user: User) -> None:
    """Tell a user their account is theirs again."""
    await notice_outbox.enqueue(
        session,
        [
            notice_outbox.row(
                cast(int, user.id),
                None,
                NotificationType.account_unsuspended,
                {"target_path": "/"},
            )
        ],
    )
