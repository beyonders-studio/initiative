"""The security rules, as declared: what they watch exists, their numbers are
sane, and nothing high-volume is counted without a key."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.core.audit_events import AuditEventType
from app.core.security_rules import (
    BY_NAME,
    BY_WATCHED,
    RULES,
    Signal,
    signal_envelope,
)

pytestmark = pytest.mark.always


def test_every_rule_is_well_formed_and_every_signal_watched_and_keyed():
    """Names are unique and fit the column; windows are fixed and aligned to
    the epoch, so they divide a day; the lookup covers exactly what is watched.
    A signal nothing counts would be a rejection still nobody sees, and a
    high-volume event counted without a key would be one bucket for
    everybody: one noisy address would trip it for all of them."""
    assert len(BY_NAME) == len(RULES)
    offenders = []
    for rule in RULES:
        if not (
            0 < len(rule.name) <= 64
            and rule.watches
            and all(isinstance(w, (AuditEventType, Signal)) for w in rule.watches)
            and rule.threshold >= 1
            and rule.window > timedelta(0)
            and timedelta(days=1).total_seconds() % rule.window.total_seconds() == 0
            and rule.title.strip()
        ):
            offenders.append(rule.name)

    watched = {w for rule in RULES for w in rule.watches}
    assert set(Signal) <= watched
    assert set(BY_WATCHED) == {w.value for w in watched}

    for signal in Signal:
        envelope = signal_envelope(signal, source_ip="203.0.113.7")
        for rule in BY_WATCHED[signal.value]:
            if rule.key(envelope) != "203.0.113.7" or (
                rule.key(signal_envelope(signal, source_ip=None)) is not None
            ):
                offenders.append((rule.name, signal))
    assert not offenders, offenders


def test_only_a_promotion_to_operator_trips_the_role_rule():
    rule = BY_NAME["privileged_role_granted"]
    assert rule.when is not None
    assert rule.when({"detail": {"from": "member", "to": "owner"}})
    assert rule.when({"detail": {"from": "member", "to": "operator"}})
    assert not rule.when({"detail": {"from": "member", "to": "moderator"}})
