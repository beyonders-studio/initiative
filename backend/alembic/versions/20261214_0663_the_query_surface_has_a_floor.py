"""the query surface has a floor

- ``query_base``: a floor every community's query role (``guild_<id>_q``)
  inherits. It holds nothing. It is the role the query surface's own policies
  (``query_excludes_trash``) name, so Postgres plans them for that surface
  alone. Each community's query role is granted it, and the policies are
  rendered, as the schema is provisioned at boot (``app.db.schema_provisioning``,
  ``app.db.guild_ddl``).

Revision ID: 20261214_0663
Revises: 20261211_0662
Create Date: 2026-12-14
"""

from alembic import op

revision = "20261214_0663"
down_revision = "20261211_0662"
branch_labels = None
depends_on = None

FLOOR = "query_base"


def upgrade() -> None:
    # One role for the whole cluster, which every database shares.
    op.execute(
        f"""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{FLOOR}') THEN
                CREATE ROLE "{FLOOR}" NOLOGIN;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    provisioner = op.get_bind().exec_driver_sql("SELECT current_user").scalar()
    op.execute(f'GRANT "{FLOOR}" TO "{provisioner}"')
    # This database's grants and policies naming the floor; the role itself
    # goes once no other database holds anything through it.
    op.execute(f'DROP OWNED BY "{FLOOR}"')
    op.execute(f'REVOKE "{FLOOR}" FROM "{provisioner}"')
    op.execute(
        f"""
        DO $$ BEGIN
            BEGIN
                DROP ROLE "{FLOOR}";
            EXCEPTION WHEN dependent_objects_still_exist THEN
                NULL;
            END;
        END $$;
        """
    )
