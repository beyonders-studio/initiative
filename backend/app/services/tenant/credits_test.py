"""Units become credits in one place: at the rates, exact to a tenth."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.tenant.credits import credits_for

RATES = {"step": Decimal(1), "call": Decimal("2.5"), "free": Decimal(0)}


@pytest.mark.parametrize(
    ("units", "per", "expected"),
    [
        ({}, 1, Decimal(0)),
        ({"step": 3}, 1, Decimal(3)),
        ({"call": 1}, 1, Decimal("2.5")),
        ({"step": 1, "call": 1}, 1, Decimal("3.5")),
        ({"call": 2, "free": 100}, 1, Decimal(5)),
        # Rated per million: anything past a tenth is one more tenth.
        ({"step": 1}, 1_000_000, Decimal("0.1")),
        ({"step": 150_000}, 1_000_000, Decimal("0.2")),
        ({"step": 2_000_000, "call": 1}, 1_000_000, Decimal("2.1")),
        ({"call": 400_000}, 1_000_000, Decimal(1)),
        ({"free": 10**9}, 1_000_000, Decimal(0)),
    ],
)
def test_units_at_the_rates_exact_to_a_tenth(units, per, expected):
    assert credits_for(units, RATES, per=per) == expected
