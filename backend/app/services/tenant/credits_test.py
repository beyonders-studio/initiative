"""Units become credits in one place: at the rates, rounded up."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.tenant.credits import credits_for

RATES = {"step": Decimal(1), "call": Decimal("2.5"), "free": Decimal(0)}


@pytest.mark.parametrize(
    ("units", "per", "expected"),
    [
        ({}, 1, 0),
        ({"step": 3}, 1, 3),
        ({"call": 1}, 1, 3),
        ({"step": 1, "call": 1}, 1, 4),
        ({"call": 2, "free": 100}, 1, 5),
        # Rated per million: anything past a whole credit is one more.
        ({"step": 1}, 1_000_000, 1),
        ({"step": 2_000_000, "call": 1}, 1_000_000, 3),
        ({"free": 10**9}, 1_000_000, 0),
    ],
)
def test_units_at_the_rates_rounded_up(units, per, expected):
    assert credits_for(units, RATES, per=per) == expected
