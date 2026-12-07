"""An invite names where it leads

In ``guild_template`` and every ``guild_<id>``, ``guest_invite_grants`` becomes
``invite_grants``: a member invite now names initiatives too. Its sequence,
constraints, indexes and triggers take the new name with it, those the
registries render included, so the next boot's render finds them under the
names it gives and adds no second copy. ``role_id`` is the initiative role a
member invite joins with; NULL is the built-in member role, as before.

Revision ID: 20261207_0654
Revises: 20261207_0653
Create Date: 2026-12-07
"""

from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261207_0654"
down_revision = "20261207_0653"
branch_labels = None
depends_on = None


def _rename(old: str, new: str) -> str:
    """The table ``old`` as ``new``, and every object named after it."""
    return f"""
    DO $$
    DECLARE r record;
    BEGIN
      IF to_regclass('{old}') IS NULL THEN
        RETURN;
      END IF;
      ALTER TABLE {old} RENAME TO {new};
      ALTER SEQUENCE {old}_id_seq RENAME TO {new}_id_seq;
      FOR r IN SELECT conname FROM pg_constraint
               WHERE conrelid = '{new}'::regclass AND strpos(conname, '{old}') > 0 LOOP
        EXECUTE format('ALTER TABLE {new} RENAME CONSTRAINT %I TO %I',
                       r.conname, replace(r.conname, '{old}', '{new}'));
      END LOOP;
      FOR r IN SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
               WHERE i.indrelid = '{new}'::regclass AND strpos(c.relname, '{old}') > 0 LOOP
        EXECUTE format('ALTER INDEX %I RENAME TO %I',
                       r.relname, replace(r.relname, '{old}', '{new}'));
      END LOOP;
      FOR r IN SELECT tgname FROM pg_trigger
               WHERE tgrelid = '{new}'::regclass AND NOT tgisinternal
                 AND strpos(tgname, '{old}') > 0 LOOP
        EXECUTE format('ALTER TRIGGER %I ON {new} RENAME TO %I',
                       r.tgname, replace(r.tgname, '{old}', '{new}'));
      END LOOP;
    END $$;
    """


def _upgrade() -> None:
    op.execute(_rename("guest_invite_grants", "invite_grants"))
    op.execute(
        "ALTER TABLE invite_grants ADD COLUMN IF NOT EXISTS role_id integer"
        " REFERENCES initiative_roles(id) ON DELETE SET NULL"
    )


def _downgrade() -> None:
    op.execute("ALTER TABLE invite_grants DROP COLUMN IF EXISTS role_id")
    op.execute(_rename("invite_grants", "guest_invite_grants"))


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _upgrade)


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _downgrade)
