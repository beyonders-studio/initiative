"""a plug-in service runs a version

- ``plugin_service_registrations.running_version``: the release a container
  plug-in's service last said it is, in the document it serves at
  ``/.well-known/initiative-plugin.json`` on its ``base_url``
  (``app.services.marketplace.running_versions``).
- ``plugin_service_registrations.running_version_id``: that release among its
  listing's versions, while this deployment holds it and can run it; null
  otherwise, and when the version is removed. A container registration is live
  only while it is set, and the manifest the service is held to is that
  version's, not its listing's latest. Nothing to backfill: each service is
  read as the deployment starts, and is not live until it says which release
  it is. An installed plug-in's standing reads it, so its role may.
- A registration's running version moving is announced on ``plugin_states``
  at commit, as its suspension is, so every process's snapshot follows.

Revision ID: 20261211_0662
Revises: 20261210_0661
Create Date: 2026-12-11
"""

import sqlalchemy as sa
from alembic import op

revision = "20261211_0662"
down_revision = "20261210_0661"
branch_labels = None
depends_on = None

REGISTRATIONS = "plugin_service_registrations"
FOREIGN_KEY = "fk_plugin_service_registrations_running_version"

_REGISTRATION_MOVED = (
    "AFTER UPDATE OF suspended_at, availability, platform_connections,"
    f" running_version_id ON public.{REGISTRATIONS} FOR EACH ROW"
    " WHEN (OLD.suspended_at IS DISTINCT FROM NEW.suspended_at"
    " OR OLD.availability IS DISTINCT FROM NEW.availability"
    " OR OLD.platform_connections IS DISTINCT FROM NEW.platform_connections"
    " OR OLD.running_version_id IS DISTINCT FROM NEW.running_version_id)"
)

#: As 20261119_0618 left it.
_REGISTRATION_MOVED_BEFORE = (
    "AFTER UPDATE OF suspended_at, availability, platform_connections"
    f" ON public.{REGISTRATIONS} FOR EACH ROW"
    " WHEN (OLD.suspended_at IS DISTINCT FROM NEW.suspended_at"
    " OR OLD.availability IS DISTINCT FROM NEW.availability"
    " OR OLD.platform_connections IS DISTINCT FROM NEW.platform_connections)"
)


def _registration_trigger(when: str) -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS plugin_registration_state_notify"
        f" ON public.{REGISTRATIONS}"
    )
    op.execute(
        f"CREATE TRIGGER plugin_registration_state_notify {when}"
        " EXECUTE FUNCTION public.plugin_state_notify()"
    )


def upgrade() -> None:
    op.add_column(
        REGISTRATIONS, sa.Column("running_version", sa.String(32), nullable=True)
    )
    op.add_column(
        REGISTRATIONS, sa.Column("running_version_id", sa.Integer(), nullable=True)
    )
    op.create_foreign_key(
        FOREIGN_KEY,
        REGISTRATIONS,
        "marketplace_listing_versions",
        ["running_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute(
        f"GRANT SELECT (running_version_id) ON public.{REGISTRATIONS}"
        " TO plugin_install_base"
    )
    _registration_trigger(_REGISTRATION_MOVED)


def downgrade() -> None:
    _registration_trigger(_REGISTRATION_MOVED_BEFORE)
    # Their column grants go with them.
    op.drop_constraint(FOREIGN_KEY, REGISTRATIONS, type_="foreignkey")
    op.drop_column(REGISTRATIONS, "running_version_id")
    op.drop_column(REGISTRATIONS, "running_version")
