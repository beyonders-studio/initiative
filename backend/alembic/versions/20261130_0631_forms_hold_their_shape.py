"""Forms hold their shape

In ``guild_template`` and every ``guild_<id>``:

* a response answers a version of its own form: ``form_responses``
  (``form_version_id``, ``form_id``) references ``form_versions`` (``id``,
  ``form_id``), in place of the version alone;
* ``initiative_join_requests.response_id`` is indexed, as the policy that
  reads a request's answer looks it up by response;
* ``ix_form_responses_form_id`` and ``ix_form_versions_form_id`` go: the
  indexes that lead with ``form_id`` beside them serve the same lookups.

The policies and triggers that keep a published version, and a join
request's asker and answer, are rendered at start.

Revision ID: 20261130_0631
Revises: 20261130_0630
Create Date: 2026-11-30
"""

from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261130_0631"
down_revision = "20261130_0630"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.create_unique_constraint(
        "uq_form_versions_form", "form_versions", ["id", "form_id"]
    )
    op.drop_constraint(
        "form_responses_form_version_id_fkey", "form_responses", type_="foreignkey"
    )
    op.create_foreign_key(
        "form_responses_version_of_form_fkey",
        "form_responses",
        "form_versions",
        ["form_version_id", "form_id"],
        ["id", "form_id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_initiative_join_requests_response_id",
        "initiative_join_requests",
        ["response_id"],
    )
    op.drop_index("ix_form_responses_form_id", table_name="form_responses")
    op.drop_index("ix_form_versions_form_id", table_name="form_versions")


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _apply_downgrade() -> None:
    op.create_index("ix_form_versions_form_id", "form_versions", ["form_id"])
    op.create_index("ix_form_responses_form_id", "form_responses", ["form_id"])
    op.drop_index(
        "ix_initiative_join_requests_response_id",
        table_name="initiative_join_requests",
    )
    op.drop_constraint(
        "form_responses_version_of_form_fkey", "form_responses", type_="foreignkey"
    )
    op.create_foreign_key(
        "form_responses_form_version_id_fkey",
        "form_responses",
        "form_versions",
        ["form_version_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint("uq_form_versions_form", "form_versions", type_="unique")
