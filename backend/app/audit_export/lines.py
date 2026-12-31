"""Which of the log's lines a community reads in its own export, and what of
each.

The log keeps every line. A community's file leaves out holds, and what was
done under a break-glass or ``moderate`` grant: either may belong to a legal
case. An event it does read may still name such a case or grant in its detail,
and those keys go.
"""

from __future__ import annotations

from collections.abc import Container, Mapping
from typing import Any

from app.core.audit_events import SERVICE, AuditEventType

#: How a file names platform staff, and somebody who has left the community.
STAFF = "Initiative staff"
FORMER_MEMBER = "Former member"

_GRANT_EVENTS = frozenset(
    event.value
    for event in (
        AuditEventType.ACCESS_GRANT_REQUESTED,
        AuditEventType.ACCESS_GRANT_DECIDED,
        AuditEventType.ACCESS_GRANT_SELF_ISSUED,
        AuditEventType.ACCESS_GRANT_CASE_LINKED,
    )
)

#: Detail keys that name the grant a line was written under. They do not say
#: which kind it was, so a line holding one is left out.
_GRANT_KEYS = ("grant_id", "via_grant_id")

#: Detail keys that point at a hold, a staff case or a grant.
_WITHHELD_DETAIL = frozenset(
    {"hold_id", "case_task_id", "platform_case_task_id", *_GRANT_KEYS}
)


def _withheld_grant(facts: Mapping[str, Any], level: Any) -> bool:
    """Whether a grant is one the file leaves out. A billing visit is
    self-issued too, and is shown."""
    if facts.get("purpose") == "billing":
        return False
    return level == "moderate" or facts.get("break_glass") is not False


def readable(line: Mapping[str, Any], *, guild_id: int) -> bool:
    """Whether the community ``guild_id`` reads ``line`` in its file. A line
    that does not say enough to tell is left out."""
    if line.get("service") != SERVICE or line.get("guild_id") != guild_id:
        return False
    try:
        event = AuditEventType(line.get("event_type"))
    except ValueError:
        return False
    if not event.community:
        return False
    detail = line.get("detail") or {}
    if event.value in _GRANT_EVENTS:
        # A request that breaking glass settled says what replaced it.
        return "replacement" not in detail and not _withheld_grant(
            detail, detail.get("level")
        )
    if any(detail.get(key) is not None for key in _GRANT_KEYS):
        return False
    context = line.get("context") or {}
    levels = (context.get("access_level"), context.get("settings_level"))
    if any(level is not None for level in levels):
        return "moderate" not in levels and context.get("break_glass") is False
    return True


def _privileged(line: Mapping[str, Any]) -> bool:
    context = line.get("context") or {}
    return line["event_type"] in _GRANT_EVENTS or "access_level" in context


def entry(
    line: Mapping[str, Any], *, handles: Mapping[int, str], staff: Container[int]
) -> dict[str, Any]:
    """``line`` as the file holds it. ``handles`` are the community's members'
    and ``staff`` the accounts on a platform rung."""

    def named(user_id: int | None, *, as_staff: bool) -> tuple[int | None, str | None]:
        if user_id is None:
            return None, None
        if not as_staff and user_id in handles:
            return user_id, handles[user_id]
        if as_staff or user_id in staff:
            return None, STAFF
        return user_id, FORMER_MEMBER

    context = line.get("context") or {}
    actor_id, actor = named(line.get("actor_user_id"), as_staff=_privileged(line))
    person_id, person = named(line.get("target_user_id"), as_staff=False)
    target = line.get("target") or {}
    return {
        "id": line["event_uuid"],
        "occurred_at": line["occurred_at"],
        "event": line["event_type"],
        "category": line["category"],
        "is_write": line["is_write"],
        "actor_id": actor_id,
        "actor": actor,
        "person_id": person_id,
        "person": person,
        "target_type": target.get("type"),
        "target_id": target.get("id"),
        # Kept for anybody but staff.
        "source_ip": None if actor_id is None else context.get("source_ip"),
        "detail": {
            key: value
            for key, value in (line.get("detail") or {}).items()
            if key not in _WITHHELD_DETAIL
        },
    }
