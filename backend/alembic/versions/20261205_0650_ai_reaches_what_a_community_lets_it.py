"""AI reaches what a community lets it

* ``community_rules`` rows of ``allow_ai`` may name an initiative
  (``ck_community_rules_per_initiative``): short of every initiative, the
  ones AI reaches. The downgrade deletes them.
* ``public.standing`` gains ``ai``, whether the request serves AI (a personal
  API key, or one of the app's AI features), and ``ai_reach``, ``ai_open`` and
  ``ai_closed``: where the community lets AI reach, while it holds the rules
  for it. ``current_standing()`` in every guild schema that has one is
  restated to build the longer value. The gates and policies that read them
  are rendered at start, as always.

Revision ID: 20261205_0650
Revises: 20261205_0649
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import guild_schema_names

revision = "20261205_0650"
down_revision = "20261205_0649"
branch_labels = None
depends_on = None

#: Which rules' rows may name an initiative, before and after.
PER_INITIATIVE_BEFORE = (
    "initiative_id IS NULL OR (user_id IS NULL AND set_by = 'community'"
    " AND key IN ('redact_notification_content'))"
)
PER_INITIATIVE_AFTER = (
    "initiative_id IS NULL OR (user_id IS NULL AND set_by = 'community'"
    " AND key IN ('redact_notification_content', 'allow_ai'))"
)

#: The attributes appended, in order.
FIELDS = (
    "ai boolean",
    "ai_reach text",
    "ai_open integer[]",
    "ai_closed integer[]",
)

#: ``current_standing()`` as revision 20261112_0608 built it.
CURRENT_STANDING_BEFORE = """\
CREATE OR REPLACE FUNCTION current_standing()
 RETURNS standing
 LANGUAGE plpgsql
 STABLE
AS $function$
BEGIN
    RETURN ROW(
        (EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = session_user AND r.rolbypassrls) AND NULLIF(current_setting('app.current_user_id'::text, true), ''::text) IS NULL AND NULLIF(current_setting('app.current_install_id'::text, true), ''::text) IS NULL),
        NULLIF(current_setting('app.standing_guild_id'::text, true), ''::text) IS NOT DISTINCT FROM COALESCE(NULLIF(current_setting('app.current_guild_id'::text, true), ''::text), NULLIF(current_setting('app.pam_guild_id'::text, true), ''::text), NULLIF(current_setting('app.settings_guild_id'::text, true), ''::text)),
        (NULLIF(current_setting('app.standing_guild_id'::text, true), ''::text) IS NOT DISTINCT FROM COALESCE(NULLIF(current_setting('app.current_guild_id'::text, true), ''::text), NULLIF(current_setting('app.pam_guild_id'::text, true), ''::text), NULLIF(current_setting('app.settings_guild_id'::text, true), ''::text)) AND current_setting('app.guild_admin'::text, true) = 'true'::text),
        current_setting('app.guild_auth_ok'::text, true) = 'true'::text,
        NULLIF(current_setting('app.scope_initiative_id'::text, true), ''::text)::integer,
        current_setting('app.pam_read'::text, true) = 'true'::text,
        current_setting('app.pam_write'::text, true) = 'true'::text,
        COALESCE(string_to_array(NULLIF(current_setting('app.member_initiatives'::text, true), ''::text), ','::text)::integer[], ARRAY[]::integer[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.manager_initiatives'::text, true), ''::text), ','::text)::integer[], ARRAY[]::integer[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.override_initiatives'::text, true), ''::text), ','::text)::integer[], ARRAY[]::integer[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.member_role_ids'::text, true), ''::text), ','::text)::integer[], ARRAY[]::integer[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.role_grants'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.role_denies'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.enabled_tools'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        NULLIF(current_setting('app.current_install_id'::text, true), ''::text)::integer,
        COALESCE(string_to_array(NULLIF(current_setting('app.install_read'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.install_write'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        current_setting('app.content_hold'::text, true) = 'true'::text,
        current_setting('app.pam_moderate'::text, true) = 'true'::text,
        current_setting('app.guest'::text, true) = 'true'::text,
        COALESCE(string_to_array(NULLIF(current_setting('app.guest_item_initiatives'::text, true), ''::text), ','::text)::integer[], ARRAY[]::integer[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.closed_surfaces'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.community_tools'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        (CASE WHEN NULLIF(current_setting('app.standing_guild_id'::text, true), ''::text) IS NOT DISTINCT FROM COALESCE(NULLIF(current_setting('app.current_guild_id'::text, true), ''::text), NULLIF(current_setting('app.pam_guild_id'::text, true), ''::text), NULLIF(current_setting('app.settings_guild_id'::text, true), ''::text)) THEN COALESCE(string_to_array(NULLIF(current_setting('app.held_surfaces'::text, true), ''::text), ','::text), ARRAY[]::text[]) ELSE ARRAY[]::text[] END),
        (CASE WHEN NULLIF(current_setting('app.current_user_id'::text, true), ''::text) IS NULL THEN NULL::text[] ELSE COALESCE(string_to_array(NULLIF(current_setting('app.member_surfaces'::text, true), ''::text), ','::text), ARRAY[]::text[]) END)
    )::public.standing;
END
$function$

"""

#: ``current_standing()`` with the AI fields last.
CURRENT_STANDING_AFTER = """\
CREATE OR REPLACE FUNCTION current_standing()
 RETURNS standing
 LANGUAGE plpgsql
 STABLE
AS $function$
BEGIN
    RETURN ROW(
        (EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = session_user AND r.rolbypassrls) AND NULLIF(current_setting('app.current_user_id'::text, true), ''::text) IS NULL AND NULLIF(current_setting('app.current_install_id'::text, true), ''::text) IS NULL),
        NULLIF(current_setting('app.standing_guild_id'::text, true), ''::text) IS NOT DISTINCT FROM COALESCE(NULLIF(current_setting('app.current_guild_id'::text, true), ''::text), NULLIF(current_setting('app.pam_guild_id'::text, true), ''::text), NULLIF(current_setting('app.settings_guild_id'::text, true), ''::text)),
        (NULLIF(current_setting('app.standing_guild_id'::text, true), ''::text) IS NOT DISTINCT FROM COALESCE(NULLIF(current_setting('app.current_guild_id'::text, true), ''::text), NULLIF(current_setting('app.pam_guild_id'::text, true), ''::text), NULLIF(current_setting('app.settings_guild_id'::text, true), ''::text)) AND current_setting('app.guild_admin'::text, true) = 'true'::text),
        current_setting('app.guild_auth_ok'::text, true) = 'true'::text,
        NULLIF(current_setting('app.scope_initiative_id'::text, true), ''::text)::integer,
        current_setting('app.pam_read'::text, true) = 'true'::text,
        current_setting('app.pam_write'::text, true) = 'true'::text,
        COALESCE(string_to_array(NULLIF(current_setting('app.member_initiatives'::text, true), ''::text), ','::text)::integer[], ARRAY[]::integer[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.manager_initiatives'::text, true), ''::text), ','::text)::integer[], ARRAY[]::integer[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.override_initiatives'::text, true), ''::text), ','::text)::integer[], ARRAY[]::integer[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.member_role_ids'::text, true), ''::text), ','::text)::integer[], ARRAY[]::integer[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.role_grants'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.role_denies'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.enabled_tools'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        NULLIF(current_setting('app.current_install_id'::text, true), ''::text)::integer,
        COALESCE(string_to_array(NULLIF(current_setting('app.install_read'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.install_write'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        current_setting('app.content_hold'::text, true) = 'true'::text,
        current_setting('app.pam_moderate'::text, true) = 'true'::text,
        current_setting('app.guest'::text, true) = 'true'::text,
        COALESCE(string_to_array(NULLIF(current_setting('app.guest_item_initiatives'::text, true), ''::text), ','::text)::integer[], ARRAY[]::integer[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.closed_surfaces'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.community_tools'::text, true), ''::text), ','::text), ARRAY[]::text[]),
        (CASE WHEN NULLIF(current_setting('app.standing_guild_id'::text, true), ''::text) IS NOT DISTINCT FROM COALESCE(NULLIF(current_setting('app.current_guild_id'::text, true), ''::text), NULLIF(current_setting('app.pam_guild_id'::text, true), ''::text), NULLIF(current_setting('app.settings_guild_id'::text, true), ''::text)) THEN COALESCE(string_to_array(NULLIF(current_setting('app.held_surfaces'::text, true), ''::text), ','::text), ARRAY[]::text[]) ELSE ARRAY[]::text[] END),
        (CASE WHEN NULLIF(current_setting('app.current_user_id'::text, true), ''::text) IS NULL THEN NULL::text[] ELSE COALESCE(string_to_array(NULLIF(current_setting('app.member_surfaces'::text, true), ''::text), ','::text), ARRAY[]::text[]) END),
        current_setting('app.ai'::text, true) = 'true'::text,
        NULLIF(current_setting('app.ai_reach'::text, true), ''::text),
        COALESCE(string_to_array(NULLIF(current_setting('app.ai_open'::text, true), ''::text), ','::text)::integer[], ARRAY[]::integer[]),
        COALESCE(string_to_array(NULLIF(current_setting('app.ai_closed'::text, true), ''::text), ','::text)::integer[], ARRAY[]::integer[])
    )::public.standing;
END
$function$

"""


def _restate(bind, body: str) -> None:
    """``body`` in every guild schema that carries ``current_standing()``."""
    for schema in guild_schema_names(bind):
        if not bind.execute(
            sa.text("SELECT to_regprocedure(CAST(:sig AS text)) IS NOT NULL"),
            {"sig": f"{schema}.current_standing()"},
        ).scalar():
            continue
        bind.execute(
            sa.text("SELECT set_config('search_path', :sp, true)"),
            {"sp": f"{schema}, public"},
        )
        bind.exec_driver_sql(body)
    bind.execute(sa.text("SELECT set_config('search_path', 'public', true)"))


def _per_initiative(check: str) -> None:
    op.drop_constraint(
        "ck_community_rules_per_initiative", "community_rules", schema="public"
    )
    op.create_check_constraint(
        "ck_community_rules_per_initiative", "community_rules", check, schema="public"
    )


def upgrade() -> None:
    _per_initiative(PER_INITIATIVE_AFTER)
    for field in FIELDS:
        op.execute(f"ALTER TYPE public.standing ADD ATTRIBUTE {field}")
    _restate(op.get_bind(), CURRENT_STANDING_AFTER)


def downgrade() -> None:
    bind = op.get_bind()
    names = [field.split()[0] for field in FIELDS]
    # The policies that read the fields go with their readers; the old build
    # renders them again at boot.
    for schema in guild_schema_names(bind):
        for name in names:
            op.execute(f'DROP FUNCTION IF EXISTS "{schema}".standing_{name}() CASCADE')
    for name in reversed(names):
        op.execute(f"ALTER TYPE public.standing DROP ATTRIBUTE {name}")
    _restate(bind, CURRENT_STANDING_BEFORE)
    bind.exec_driver_sql(
        "ALTER TABLE public.community_rules NO FORCE ROW LEVEL SECURITY"
    )
    try:
        bind.exec_driver_sql(
            "DELETE FROM public.community_rules"
            " WHERE key = 'allow_ai' AND initiative_id IS NOT NULL"
        )
    finally:
        bind.exec_driver_sql(
            "ALTER TABLE public.community_rules FORCE ROW LEVEL SECURITY"
        )
    _per_initiative(PER_INITIATIVE_BEFORE)
