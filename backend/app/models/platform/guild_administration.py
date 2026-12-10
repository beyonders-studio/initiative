from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from pydantic import ConfigDict
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKey,
    Integer,
    Numeric,
    String,
)
from sqlmodel import Field, Relationship, SQLModel

if TYPE_CHECKING:  # pragma: no cover
    from app.models.platform.guild import Guild


class GuildAdministration(SQLModel, table=True):
    """Billing's half of a guild, kept off the guild row itself.

    ``public.guilds`` is a guild's **identity** — id, name, description, icon.
    Those are not private: an invite preview shows them before sign-in, every
    member's sidebar renders them, and a public directory listing will read them
    without any membership at all. This table holds the plan label a billing
    service writes and its bookkeeping. What the plan gives — the caps and the
    entitlements — is the community's paid rules (``app.core.rules``), written
    only by the deployment.

    One row per guild, created with the guild and dropped with it. No request
    path writes it: the operator endpoints run on the system engine and the
    verified billing path holds its own column-scoped grant. A guild's own
    admins read it (their settings page shows usage against the caps) and can
    write none of it.

    ``status`` deliberately stays on ``guilds``: it is consulted on every single
    guild request, and paying for a join there is not worth it.

    The community's credits are billing's too: what its plan gives each month
    and the extras it has added. What it spent of them is in its own schema
    (``app.models.tenant.credits``).

    So is the pool it draws on. What it uses (``storage_bytes``,
    ``credits_period``, ``credits_used``) is kept here by its own tables'
    trigger alone (``app.db.community_usage``), so a pool can add it up.
    """

    __tablename__ = "guild_administration"
    __allow_unmapped__ = True
    model_config = ConfigDict(arbitrary_types_allowed=True)
    __table_args__ = (
        CheckConstraint(
            "credit_allowance >= 0 AND extra_credits >= 0",
            name="ck_guild_administration_credits",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    # The row is meaningless without its guild, and one guild has exactly one of
    # these — so NOT NULL, UNIQUE, and dropped with the guild.
    guild_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("guilds.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
            index=True,
        )
    )
    # Display/audit label of the paid tier (NULL = none). CONTRACT: never an
    # enforcement input — enforcement reads only the paid rules and
    # guilds.status, so the FOSS app enforces numbers, not plans. A test pins
    # tier_name to the billing surface (billing_foss_test.py).
    tier_name: str | None = Field(
        default=None, sa_column=Column(String(64), nullable=True)
    )
    #: The status billing last wrote, whether or not it landed on the guild.
    #: A suspended guild takes no status from billing; lifting the suspension
    #: on a billing-managed deployment returns it here (``active`` when
    #: billing never wrote one).
    billing_status: str | None = Field(
        default=None, sa_column=Column(String(16), nullable=True)
    )
    #: The version of billing's state this guild holds: a write at a version
    #: no newer than this is answered with it and changes nothing. 0 until
    #: billing first writes.
    billing_version: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    #: The credits the plan gives each month, as billing last wrote them:
    #: NULL is unlimited.
    credit_allowance: int | None = Field(
        default=None, sa_column=Column(BigInteger, nullable=True)
    )
    #: Every extra credit billing has added, net of removals and refunds.
    extra_credits: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )

    #: The pool the community draws on beside the deployment's, as billing
    #: last wrote it. NULL is none.
    pool_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("pools.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    #: What the community stores, in bytes.
    storage_bytes: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    #: The period ``credits_used`` is for (``YYYY-MM``), NULL before any spend.
    credits_period: str | None = Field(
        default=None, sa_column=Column(String(7), nullable=True)
    )
    #: What the community has drawn from its monthly allowance that period.
    credits_used: Decimal = Field(
        default=Decimal(0),
        sa_column=Column(
            Numeric(precision=20, scale=1), nullable=False, server_default="0"
        ),
    )

    guild: Optional["Guild"] = Relationship(
        back_populates="administration",
        sa_relationship_kwargs={"uselist": False},
    )
