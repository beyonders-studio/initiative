"""A task asks for approval

In ``guild_template`` and every ``guild_<id>``, ``task_approvals``: one person
asked to approve a task, by whom (``created_by``), and what they answered and
when, nothing until they do. A task cannot move to a done status while any of
its approvals is not approved. The approver is emptied when they leave, and
the task stays held until somebody asks another. Its row security and the
guard that keeps an answer its approver's are rendered at start from the
registries.

The downgrade drops the table.

Revision ID: 20261223_0671
Revises: 20261218_0670
Create Date: 2026-12-23
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261223_0671"
down_revision = "20261218_0670"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.create_table(
        "task_approvals",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("answer", sa.String(length=20), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_by_kind", sa.String(length=16), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_id", "user_id", name="uq_task_approvals_approver"),
    )
    op.create_index("ix_task_approvals_user_id", "task_approvals", ["user_id"])
    op.create_check_constraint(
        "ck_task_approvals_created_by",
        "task_approvals",
        "(created_by_kind = 'system') = (created_by IS NULL)",
    )
    op.create_check_constraint(
        "ck_task_approvals_created_by_kind",
        "task_approvals",
        "created_by_kind IN ('member', 'plugin', 'system')",
    )
    op.execute(
        "CREATE TRIGGER tr_task_approvals_set_created_by BEFORE INSERT"
        " ON task_approvals FOR EACH ROW EXECUTE FUNCTION public.fn_set_author()"
    )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), lambda: op.drop_table("task_approvals"))
