"""A version says whether it was read whole

``marketplace_listing_versions.read_whole`` says whether the build that stored
a version could run it. One that could not kept only what it knew of the
definition, and is read again from its source instead of being compared with
it. Which build stored an existing version is not recorded, so each is read
again once: the column is added false, and true is the default from then on.

Revision ID: 20261208_0655
Revises: 20261207_0654
Create Date: 2026-12-08
"""

import sqlalchemy as sa
from alembic import op

revision = "20261208_0655"
down_revision = "20261207_0654"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "marketplace_listing_versions",
        sa.Column("read_whole", sa.Boolean(), nullable=False, server_default="false"),
        schema="public",
    )
    op.alter_column(
        "marketplace_listing_versions",
        "read_whole",
        server_default="true",
        schema="public",
    )


def downgrade() -> None:
    op.drop_column("marketplace_listing_versions", "read_whole", schema="public")
