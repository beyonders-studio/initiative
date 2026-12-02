"""a phone's widget key, on every database

Two revisions were merged as 20261202_0638: a_phone_keeps_a_key_for_its_widgets
and billing_reads_the_reference_that_stands, which is 20261202_0639 now. A
database that ran the billing one under that id is stamped 0638 and never ran
the widget key's. It converges here: ``user_api_keys.install_id``, its check and
its index are made where they are missing. Each step is a no-op on a database
that ran 0638 as it stands now.

The downgrade leaves them: 0638's downgrade removes them.

Revision ID: 20261202_0640
Revises: 20261202_0639
Create Date: 2026-12-02
"""

from alembic import op

revision = "20261202_0640"
down_revision = "20261202_0639"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE public.user_api_keys ADD COLUMN IF NOT EXISTS install_id uuid"
    )
    op.execute(
        """
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
         WHERE conname = 'user_api_keys_install_scope'
           AND conrelid = 'public.user_api_keys'::regclass
    ) THEN
        ALTER TABLE public.user_api_keys ADD CONSTRAINT user_api_keys_install_scope
            CHECK (install_id IS NULL OR
                   (read_only AND guild_id IS NULL AND resource_type IS NULL));
    END IF;
END $$;
"""
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_user_api_keys_one_per_install"
        " ON public.user_api_keys (user_id, install_id)"
        " WHERE install_id IS NOT NULL"
    )


def downgrade() -> None:
    pass
