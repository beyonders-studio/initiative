---
name: add-or-change-tables
description: Add, change, rename or drop a database table or column in the backend — guild-content vs shared `public` tables, the migration command for each, the initiative RLS registry, the shared-table registry and its grants, backfill order under FORCE row security, session variables, and verifying as app_user — and repair a merged revision that was edited. Use before writing a migration or changing a SQLModel model.
---

# Adding or changing tables

The path depends on **where the table lives**:

1. **Guild-scoped (content) table** — add/modify the SQLModel, then run **`python scripts/gen_guild_migration.py "desc"`**. It autogenerates a guild-scoped migration (`alembic -x guild revision --autogenerate` — reflects `guild_template`, filters to guild-content tables only, wraps the ops in the per-schema loop via `script.py.mako`) and applies it to `guild_template` + every `guild_<id>`. There is **no artifact to regenerate or commit** — provisioning reflects the live template, so new guilds match by construction.
   - **Classify it for initiative-member RLS — in ONE place.** Decide initiative-scoped vs guild-level:
     - *Initiative-scoped* (almost all content): add one entry to `INITIATIVE_PATHS` in [`app/db/initiative_rls.py`](../../../backend/app/db/initiative_rls.py) describing how a row resolves its initiative (`direct()`, `via(parent, fk)`, a 2-hop helper, or a custom builder). `INITIATIVE_SCOPED_TABLES` and `GUILD_SCOPED_TABLES` **derive** from that registry, so you don't edit a second list; the rendered RLS (`app/db/guild_ddl.py`) then gives the table the four PERMISSIVE `initiative_member_*` policies deferring to `initiative_access` (applied on next boot — the registry edit bumps the provisioning stamp).
     - *Guild-level* (guild-wide config, the structural initiative tables, own-row-only): add it to `GUILD_LEVEL_TABLES` in [`tenancy.py`](../../../backend/app/db/tenancy.py) — exempt, protected only by the schema boundary. (`uploads` is the canonical example: no FK to any initiative.)
     - *The operations community's alone* (a table only it fills, like `intake_cases`): classify it as above **and** add it to `OPERATIONS_TABLES` in [`tenancy.py`](../../../backend/app/db/tenancy.py). Provisioning leaves it out of every other community and choosing the operations community creates it ([`operations_schema.py`](../../../backend/app/db/operations_schema.py)), so it costs the other communities nothing. `gen_guild_migration.py` runs a change to it only where it is and refuses a diff that mixes it with other tables, and nothing every community has may name it: the render refuses a statement on another table that does (`guild_ddl.split_operations`).

   Enforcement is automatic: `tenancy_test.py` fails CI if the new table is in neither bucket; `guild_rls_test.py` fails if an initiative-scoped table lacks its policies in a freshly provisioned schema.

2. **Shared/platform table in `public`** (identity/config) — add it via Alembic migration with `ENABLE` + `FORCE ROW LEVEL SECURITY` and the table `GRANT`s/`REVOKE`s (e.g. config tables owner-only to write). **Declare it once, in the registry:** one `SharedTable` record in [`app/db/public_rls.py`](../../../backend/app/db/public_rls.py) `SHARED_TABLE_REGISTRY`, holding its row security, its grants and its tier grants. Its policies (`rls=TableRls(...)`) go there, not in the migration, built from the predicate builders there (`own_row`, `guild_scoped`, `routed_admin`, `pam_read`, …, or literal SQL), rendered and applied at boot by `ensure_public_rls` and held to the catalog by `public_rls_test`. A policy for the platform tiers names the capability it guards (`Capability.USERS_READ`) in place of the tiers, and the render spells the tiers holding it from [`capabilities.py`](../../../backend/app/core/capabilities.py) — which tier holds what is decided there alone. The registry holds them rather than the migration for the reason guild policies are rendered too: a migration would freeze what the registry said that day. A table nothing on the request path may read is registered as `FORCED_NO_POLICY`, which states the strictest state rather than implying it by absence. `SHARED_TABLES` in [`tenancy.py`](../../../backend/app/db/tenancy.py) is derived from the registry, so the record is the one place to add it; give it its `grants=Grants(...)`: one verb set per role, `None` (the default) for no access — the system engine (`app_admin`), the bare login (`app_user`), the guild floor (`app_guild_base`, what every routed `guild_<id>` role inherits), the platform floor (`platform_base`), the seat floor (`app_superadmin`) and the install floor (`plugin_install_base`, what an installed plug-in's `guild_<id>_plugin` role inherits). `layout_test` and `tenancy_test` fail until every shared model has a record, [`system_grants.py`](../../../backend/app/db/system_grants.py) reads the record per role, and `security_invariants_test` fails until the migration's `GRANT`/`REVOKE` match it. The two floors are granted the other way round from the login roles: the schema default gives each full DML on a new table, so a `None` there means the migration must `REVOKE ALL … FROM app_guild_base, platform_base`. `app_superadmin` and `plugin_install_base` take no default privileges at all, so their entries are `None` unless a migration grants them. The read floors take no default privileges either: a new table `platform_base` may read is granted `SELECT` to `platform_base_ro` in the same migration (`platform_base_ro_parity_test` fails until it is), as one `app_guild_base` may read is to `app_guild_base_ro`. A grant to a `platform_<tier>` role itself rather than its floor goes in the record's `tiers`, keyed by the capability that earns it like a policy; `security_invariants_test` holds every tier's direct grants to it. Gate the endpoints on the matching capability.

   **A policy opens access; it does not close it.** Postgres policies are PERMISSIVE by default, so `ENABLE` + `FORCE` with **zero** policies denies every role that is not BYPASSRLS — a grant alone reads nothing. That is the strictest state a table has, so an `app_admin`-only table — one whose migration `REVOKE`s the schema-default DML from `app_guild_base` and `platform_base` — is correct with no policies at all, and adding a `TO platform_<tier>` one would open a door rather than shut it. Write the policy at the moment a request-path role is actually granted something, and write it as a real lookup rather than a tier name. (`users` carries policies because the request path reads it; `auth_sessions`, `auth_providers`, `auth_provider_secrets`, `user_api_keys`, `user_tokens`, `user_emails` and `user_email_assertions` carry none because it cannot.)

3. **`access_grants`** is platform-scoped (managed cross-guild) like `users`: its endpoints use `SystemSessionDep` with explicit capability + ownership checks, with `platform_<tier>` policies for the access-request queue and an own-row policy for requesters.

4. **Backfill a new table BEFORE you lock it down.** `FORCE ROW LEVEL SECURITY` binds the table's *owner* — which is `app_provisioner`, the role every migration runs as. Once FORCE is on, the migration's own `INSERT` must satisfy a policy, and those policies key on request GUCs (`app.current_user_id`, `app.current_guild_id`) that a migration has no value for: nothing matches and the write is rejected with `new row violates row-level security policy`. Order the `upgrade()` as **create table → move the rows in → `ENABLE`/`FORCE` RLS + policies + grants** (migration `0179` is the reference). A fresh install has nothing to backfill, so only `app/db/migration_backfill_order_test.py` catches the wrong order. Writing to a table that *already* existed is the other way round: lift `NO FORCE ROW LEVEL SECURITY`, write, and restore `FORCE` in the same transaction (`try`/`finally`).

5. **Renaming / dropping** — `DROP POLICY IF EXISTS …` and `DISABLE ROW LEVEL SECURITY` before the DDL; always provide a clean downgrade. Item history is read against today's columns (`app/models/tenant/revision.py`), so a guild migration that renames a column also rewrites that key in `revisions.changes` and `revisions.source_row`, one that renames a table rewrites `revisions.source`, and one that rebuilds a table into another deletes that table's revisions. A dropped column needs nothing.

6. **Session variables** — `app/db/gucs.py` declares each request variable (`app.current_user_id`, `app.pam_read`, …) once and renders its read; import it rather than spelling `current_setting(...)` yourself. SQL a migration freezes spells the read the way that module renders it: NULLIF-guarded, since an unset variable reads as `''` and a bare `''::int` fails the whole query for every policy on the table. `app.pam_guild_id` stays separate from `app.current_guild_id`: a matching `current_guild_id` counts as proof of membership, which a grantee does not have.

7. **Verify after migration** as `app_user` (not the superuser): for a shared/platform table, confirm each tier hits its ceiling (a missing policy silently returns zero rows; a wrong one leaks). For guild content, `SET ROLE guild_<id>` and confirm only that guild's schema is reachable.

8. **Every line of a revision you add runs in a test.** `scripts/ci/migration-lines` (CI's `Every line of an added revision runs in a test`) measures each revision the branch adds while `alembic/migrations_test.py` walks the chain and each `_test.py` naming the revision runs, and fails on a line none ran. The walk starts from an empty database, so a step that acts only on rows a database already holds (an `UPDATE`, a backfill, a rewrite of saved views) needs a test that loads the revision with `load_revision` from [`app/testing/later_revisions.py`](../../../backend/app/testing/later_revisions.py), downgrades, inserts such a row, and upgrades again: [`tags_fields_migration_test.py`](../../../backend/app/db/tags_fields_migration_test.py) is the reference. A line no test can reach says why beside `# pragma: no cover`.

## When a merged revision was edited

A revision runs **once** per database and is then stamped, so an edit in place
reaches only fresh databases. To change what a merged revision did, add a new
revision after it; a revision your branch adds is yours to change until it
merges.

When a merged revision was edited anyway, the fix is a new revision that
converges **both** histories — the databases that ran the old shape and the
fresh installs that got the new one — so its DDL has to be conditional
(`ADD COLUMN IF NOT EXISTS`, `DROP CONSTRAINT IF EXISTS`).
[`20261109_0593`](../../../backend/alembic/versions/20261109_0593_the_author_stamp_is_its_own.py)
is the reference.

`scripts/ci/check migrations` (CI's `No merged migration edited`) fails on a
modified, renamed or deleted revision already on the base branch, docstring and
comment edits included: it reads the file list. An edit the owner rules, for a
revision that was wrong from the start, names each merged file it edits in a
commit trailer, `Edits-merged-migration: 20261109_0591_who_made_it.py`, and the
check lists the file instead of failing. Pair it with a converging revision, as
above.

Collapsing the chain at a release replaces every revision up to it with one
baseline, built from what they built: `backend/scripts/collapse_migrations.py
--release vX.Y.Z` writes it, deletes them, and proves the new chain builds the
same database. The check passes those deletions, and a database from before
that release is told at boot to start it first.
