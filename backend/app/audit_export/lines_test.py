"""What a community's export holds of the audit log."""

import subprocess
import sys

import pytest

from app.audit_export.lines import FORMER_MEMBER, STAFF, entry, readable
from app.core.audit_events import AuditEventType

GUILD = 9
MEMBER, STAFFER, LEFT = 1, 2, 3


def _line(
    event=AuditEventType.GUILD_MEMBER_ADDED, *, detail=None, context=None, **over
):
    return {
        "service": "initiative",
        "event_uuid": "u",
        "event_type": event.value,
        "occurred_at": "2026-12-30T00:00:00+00:00",
        "actor_user_id": MEMBER,
        "target_user_id": None,
        "guild_id": GUILD,
        "target": None,
        "category": event.category.value,
        "is_write": event.is_write,
        "context": {"request_id": "r", **(context or {})},
        "detail": detail or {},
        **over,
    }


def _grant(**facts):
    """A grant line's detail, an approved content grant unless told."""
    return {"purpose": "content", "level": "read", "break_glass": False, **facts}


def _under(level="read", break_glass=False):
    return {"access_level": level, "settings_level": None, "break_glass": break_glass}


ENDED = AuditEventType.ACCESS_GRANT_DECIDED
SETTINGS = AuditEventType.GUILD_SETTINGS_CHANGED


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        (_line(), True),
        (_line(guild_id=GUILD + 1), False),
        (_line(guild_id=None), False),
        (_line(service="billing"), False),
        (_line(event_type="something.new"), False),
        (_line(AuditEventType.HOLD_PLACED), False),
        (_line(AuditEventType.MODERATION_CONTENT_REMOVED), False),
        (_line(AuditEventType.SECURITY_THRESHOLD_CROSSED), False),
        # Grants: an approved one and a billing visit, not break glass.
        (_line(ENDED, detail=_grant()), True),
        (_line(ENDED, detail=_grant(break_glass=True)), False),
        (_line(ENDED, detail=_grant(purpose="billing", break_glass=True)), True),
        (_line(ENDED, detail=_grant(level="moderate")), False),
        (_line(ENDED, detail=_grant(replacement="break_glass")), False),
        # Written before the line said which kind it was.
        (_line(ENDED, detail={"purpose": "content", "level": "read"}), False),
        # What was done under one.
        (_line(AuditEventType.PAM_REQUEST, context=_under()), True),
        (_line(AuditEventType.PAM_REQUEST, context=_under("moderate")), False),
        (_line(SETTINGS, context=_under(break_glass=True)), False),
        (_line(SETTINGS, context=_under(break_glass=None)), False),
        (_line(AuditEventType.GUILD_STATUS_CHANGED, detail={"grant_id": 4}), False),
        (_line(AuditEventType.GUILD_STATUS_CHANGED, detail={"grant_id": None}), True),
    ],
)
def test_which_lines_a_community_reads(line, shown):
    assert readable(line, guild_id=GUILD) is shown


def test_an_entry_names_members_and_not_staff():
    def read(line):
        return entry(line, handles={MEMBER: "ann#0001"}, staff={STAFFER})

    ip = {"source_ip": "203.0.113.9"}
    own = read(
        _line(context=ip, target_user_id=LEFT, detail={"via": "x", "hold_id": 1})
    )
    assert (own["actor_id"], own["actor"], own["source_ip"]) == (
        MEMBER,
        "ann#0001",
        "203.0.113.9",
    )
    assert (own["person_id"], own["person"]) == (LEFT, FORMER_MEMBER)
    assert own["detail"] == {"via": "x"}

    for line in (
        _line(actor_user_id=STAFFER, context=ip),
        # Under a grant, whoever it was.
        _line(AuditEventType.PAM_REQUEST, context={**ip, **_under()}),
    ):
        staff = read(line)
        assert (staff["actor_id"], staff["actor"], staff["source_ip"]) == (
            None,
            STAFF,
            None,
        )


def test_the_exporter_loads_without_the_apps_settings():
    """It is given no ``SECRET_KEY``, so nothing it imports may ask for one."""
    code = "import sys, app.audit_export.__main__, app.audit_export.server;sys.exit('app.core.config' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
