"""What a community has spent of its credits.

Two tables in the community's own schema, read and written by the system
engine alone (``app.db.tenancy.LEDGER_TABLES``):

* ``credits`` — one row: the period (``YYYY-MM``, UTC), what this period has
  drawn from the allowance, what has ever been drawn from the extras, and this
  period's totals by spender.
* ``credit_spends`` — one row for each spend: a spender's key, the units it
  used by meter and the credits they came to, and what the allowance, the
  extras and nothing covered.

Every amount of credits is exact to a tenth (:data:`CREDIT_AMOUNT`). The
allowance and the extras billing gives are whole credits.

What billing gave, the allowance and the extras, is on
``public.guild_administration``. ``credits`` changes only in the trigger on
``credit_spends`` (``app.db.credits``), which applies the spending rules.
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.models.platform.marketplace import UID_LENGTH

__all__ = [
    "KEY_MAX_LENGTH",
    "MAX_METERS",
    "METER_PATTERN",
    "PERIOD_PATTERN",
    "PLATFORM_SPENDER",
    "CreditSpend",
    "Credits",
]

#: A meter's name: what a package's terms rate and a spend counts.
METER_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
#: The most meters one spender may have.
MAX_METERS = 32
#: A period: one calendar month, ``YYYY-MM``, UTC.
PERIOD_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"
#: The longest key a spender may give a spend.
KEY_MAX_LENGTH = 128
#: The spender that is Initiative itself: its AI.
PLATFORM_SPENDER = "platform"
#: An amount of credits: exact to a tenth.
CREDIT_AMOUNT = Numeric(20, 1)


class Credits(SQLModel, table=True):
    """The community's credits as spent this period: one row."""

    __tablename__ = "credits"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_credits_one"),
        CheckConstraint(f"period ~ '{PERIOD_PATTERN}'", name="ck_credits_period"),
        CheckConstraint(
            "allowance_used >= 0 AND extras_used >= 0", name="ck_credits_used"
        ),
        CheckConstraint("jsonb_typeof(spent) = 'object'", name="ck_credits_spent"),
    )

    #: Always 1: there is one row.
    id: int = Field(default=1, sa_column=Column(Integer, primary_key=True))
    period: str = Field(sa_column=Column(String(7), nullable=False))
    #: What this period has drawn from the allowance.
    allowance_used: Decimal = Field(
        default=Decimal(0),
        sa_column=Column(CREDIT_AMOUNT, nullable=False, server_default="0"),
    )
    #: What has ever been drawn from the extras, net of what was put back.
    extras_used: Decimal = Field(
        default=Decimal(0),
        sa_column=Column(CREDIT_AMOUNT, nullable=False, server_default="0"),
    )
    #: This period's totals by spender: ``{spender: {"credits": n, "units":
    #: {meter: n}}}``.
    spent: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )


class CreditSpend(SQLModel, table=True):
    """One spend: inserted settled after the work, or unsettled as a
    reservation and settled once, down to what was used."""

    __tablename__ = "credit_spends"
    __table_args__ = (
        UniqueConstraint("spender", "key", name="uq_credit_spends_spender_key"),
        Index("ix_credit_spends_period_spender", "period", "spender"),
        CheckConstraint(
            "credits >= 0 AND from_allowance >= 0 AND from_extras >= 0"
            " AND uncovered >= 0",
            name="ck_credit_spends_credits",
        ),
        CheckConstraint(
            "jsonb_typeof(units) = 'object'", name="ck_credit_spends_units"
        ),
        CheckConstraint(f"period ~ '{PERIOD_PATTERN}'", name="ck_credit_spends_period"),
    )

    id: int | None = Field(default=None, sa_column=Column(BigInteger, primary_key=True))
    #: The spender's own key for the spend: a spend sent again under it is the
    #: same spend.
    key: str = Field(sa_column=Column(String(KEY_MAX_LENGTH), nullable=False))
    #: The listing that spent, by uid, or ``platform``.
    spender: str = Field(sa_column=Column(String(UID_LENGTH), nullable=False))
    units: dict[str, int] = Field(sa_column=Column(JSONB, nullable=False))
    credits: Decimal = Field(sa_column=Column(CREDIT_AMOUNT, nullable=False))
    #: What the allowance, the extras and nothing covered: set by the trigger.
    from_allowance: Decimal = Field(
        default=Decimal(0),
        sa_column=Column(CREDIT_AMOUNT, nullable=False, server_default="0"),
    )
    from_extras: Decimal = Field(
        default=Decimal(0),
        sa_column=Column(CREDIT_AMOUNT, nullable=False, server_default="0"),
    )
    uncovered: Decimal = Field(
        default=Decimal(0),
        sa_column=Column(CREDIT_AMOUNT, nullable=False, server_default="0"),
    )
    #: The month it was spent in, set by the trigger.
    period: str | None = Field(
        default=None, sa_column=Column(String(7), nullable=False)
    )
    #: When it was settled: at once for a spend after the work, later for a
    #: reservation.
    settled_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(
            DateTime(timezone=True), nullable=False, server_default=text("now()")
        ),
    )
