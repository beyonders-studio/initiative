"""Colors may be empty

In ``guild_template`` and every ``guild_<id>``, the color of a tag, a task
status, a task type and a calendar may be NULL: every color picker offers no
color first. A row made without a color still takes the default it took.

Downgrading gives each row without a color that default back, as the column
is rewritten rather than by an update.

Revision ID: 20261202_0642
Revises: 20261202_0641
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261202_0642"
down_revision = "20261202_0641"
branch_labels = None
depends_on = None

#: Each table's color column: its length, and the color a row took by default.
COLUMNS = {
    "tags": (9, "#6366F1"),
    "task_statuses": (9, "#94A3B8"),
    "task_types": (9, "#94A3B8"),
    "calendars": (32, "#6366f1"),
}


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    for table, (length, _default) in COLUMNS.items():
        op.alter_column(
            table, "color", existing_type=sa.String(length=length), nullable=True
        )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _apply_downgrade() -> None:
    for table, (length, default) in COLUMNS.items():
        op.alter_column(
            table,
            "color",
            existing_type=sa.String(length=length),
            type_=sa.String(length=length),
            postgresql_using=f"COALESCE(color, '{default}')",
            nullable=False,
        )
