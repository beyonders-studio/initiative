# Backend guidelines

The root `AGENTS.md` holds what every change follows; this file adds what only
`backend/` needs. Adding or changing a table is the `add-or-change-tables`
skill, and a built-in announcement the `announcements` skill.

## Commands

- `cd backend && uv sync` — create the `.venv` and install all runtime + dev deps from `uv.lock` ([uv](https://docs.astral.sh/uv/); `pyproject.toml` is the single source of truth, the lockfile pins exact versions).
- `cd backend && source .venv/bin/activate` — activate the synced env so bare `pytest`/`alembic`/`uvicorn`/`ruff` work, or prefix one-offs with `uv run` (e.g. `uv run pytest`).
- `cd backend && uvicorn app.main:app --reload` — run the API on http://localhost:8000.
- `cd backend && alembic upgrade head` — apply the latest database migrations (or run `python -m app.db.init_db` to migrate plus seed defaults).
- `cd backend && alembic revision --autogenerate -m "desc"` — a migration for a **shared/`public` table**; a **guild-content** table takes `python scripts/gen_guild_migration.py "desc"` instead (the `add-or-change-tables` skill).
- `cd frontend && pnpm build:editor-server` — build the document editor the backend runs (`frontend/dist-editor/editor.js`, read by `app/services/editor_engine.py`). The image and CI build it; locally, the backend tests that use it fail until it is built.

## Coding style

Python uses 4-space indentation, full type hints, `snake_case` modules/functions, and `PascalCase` SQLModel or schema classes; keep routing thin and push validation to `schemas` and `services`.

## Errors

Every refusal is answered with the standard body (RFC 9457), which `app/core/errors.py` builds: `code` is for programs, `detail` its English wording.

1. Raise `HTTPException(status_code=…, detail=AuthMessages.INCORRECT_CREDENTIALS)`, or a `CodedError` from a service. The code is a constant in `backend/app/core/messages.py`; a class there holds one area's.
2. Word each code in `errors.json`, in every locale.
3. Declare it on the route: `responses=refuses({409: [TaskMessages.STATUS_AT_LIMIT]})`, with every code under its status. A code has one status wherever it is answered; a second status is a second code. A long run of codes several routes share is a list in [`app/api/refusals.py`](app/api/refusals.py), and a dependency's codes are declared on the dependency (`@refusing`). A test fails when a route answers a code it doesn't declare.
4. Tests read the code: `assert response.json()["code"] == "EMAIL_ALREADY_REGISTERED"`.

## API conventions

`app/api/openapi_test.py` reads the OpenAPI document and fails on most of these.

1. **A list answers an object.** `ItemList[T]` when it comes whole, a subclass of `PageMeta` when it comes in pages (`app/schemas/query.py`).
2. **One filter and one sort.** A list takes `conditions` (the JSON filter) and `sort` (`due_date,-priority`), read by `parse_conditions` and `parse_sort`.
3. **No path ends in a slash.** `PATCH` keeps what a body leaves out, `PUT` replaces the whole thing, and making something answers 201.
4. **What people read is public.** A field's description is the docstring under it and an operation's is its handler's, so both say what it is for a caller. What only we need to know goes in a comment. `app/api/openapi.py` describes the names that mean the same everywhere (`id`, `created_at`), and the plug-in API describes every field.

## Logging

A line's level says what it asks of whoever reads the log, and an alert reads nothing else:

- **CRITICAL**: the service can't do its job and won't recover by itself (the database unreachable, boot refused, a required secret missing).
- **ERROR**: something failed that someone has to look at (an unhandled exception, a job that failed, work or data lost or not saved).
- **WARNING**: something went wrong and was handled: retried, fell back, or refused on purpose (a plug-in or outside service not answering, a refusal at a signed boundary, a rate limit, a setting ignored).
- **INFO**: an expected change of state worth a line (started, a job ran, something swept).
- **DEBUG**: detail for tracing.

A `logger.exception` lowered to WARNING keeps its traceback with `exc_info=True` (`logger.exception` itself writes ERROR). A refusal needs no line of its own: the request's line carries its message code as `code`. A `CodedError` answered with a 5xx is written at WARNING with its `detail`, so say there what failed. Name things in a message by id rather than by what somebody typed, and change a message's level without rewording it: log pipelines match on the text.

## Tests

Tests sit beside their source with a `_test.py` suffix (`app/services/guilds_test.py` tests `app/services/guilds.py`); the root `conftest.py` provides session, client and auth fixtures. Locally, run the test files for the code you changed, by path, and leave the whole suite to CI: it runs the tests a change reaches on each pull request and every test on each push to `dev` (see "Which backend tests a pull request runs").

Every test run gets its own Postgres database and its own set of cluster-global
roles, keyed on **(checkout, xdist worker)** — `initiative_test_<checkout>_<worker>`
and `test_<checkout>_<worker>_*` (see `backend/conftest.py`). Concurrent runs from
different worktrees therefore don't share a database or drop each other's roles.
Those databases persist so warm runs skip the migration; reclaim them with
`cd backend && python scripts/drop_test_dbs.py` (add `--yes` to actually drop,
`--orphaned` for those of checkouts that no longer exist — safe while others
test — or `--all` for every checkout's).

Parallelism is per invocation: pass `-n auto` for a big run; a single file runs
serially by default (`pytest.ini` says why). `-n auto` is capped by memory as
well as cores (`conftest.py`); `PYTEST_XDIST_AUTO_NUM_WORKERS` overrides it.

**Guild schemas are pooled per worker** (`app/testing/guild_pool.py`): a
finished test's guild schema is emptied and reused rather than dropped, and one
a test changed is rebuilt. A test *about* provisioning takes
`@pytest.mark.fresh_guild_schema`; `PYTEST_GUILD_POOL=0` turns the pool off
for a whole run, to rule it in or out when a failure looks order-dependent.
A test that leaves `guild_template` changed fails at teardown, because the
worker renders provisioning from the template once.

**Which backend tests a pull request runs.** The always-run core, then the
tests the change reaches ([pytest-testmon](https://testmon.org), from dev's
last full run). A change selection cannot see (migrations, `app/db/`, test
infrastructure, dependencies, CI) runs every test, as does every push to
`main` and `dev`; the run's summary page says which. CI runs the backend tests
in two halves on separate runners (`--shard=1/2`, `--shard=2/2`, from
`app/testing/run_options.py`), each half keeping its own selection data.

The **always-run core** is every test marked `always` (a file's
`pytestmark = pytest.mark.always`, or `@pytest.mark.always` on one test). Mark
a test `always` when it checks something across *every* table, route,
registry, capability or migration, scans the source tree for a pattern, or
reads a file outside `backend/`: selection only knows code a test has already
run, so a new file (a model, a route, a revision) or a frontend file reaches no
test until one of these catches it. Keep the core cheap: it runs on every pull
request.

**The nightly run** (`.github/workflows/nightly.yml`) varies what the gates
hold fixed: Postgres 16 and 18, `TZ=Pacific/Auckland` for both suites and a
German locale for the backend's (the frontend tests pin English in
`vitest.config.ts`, because the app formats in the browser's locale), and a
shuffled order (`pytest --shuffle=SEED`, the seed in the
run's header; `vitest --sequence.shuffle --sequence.seed=SEED`). A failed
night opens an issue labelled `nightly`. **A flaky test is quarantined, not
retried**: mark it `@pytest.mark.quarantine(issue=<number>, since="YYYY-MM-DD")`
and open the issue. Every run leaves it out except `pytest --quarantined`,
which the nightly runs and which fails once a quarantine is two weeks old: by
then the test is fixed or deleted (`app/testing/run_options.py`). It also
holds **what a community costs the database** (`pytest -m budget`,
`app/db/budgets_test.py`, deselected otherwise): its parsed policies' memory
per connection, the gates that read the standing staying `plpgsql`, and the
standing being read once a statement. Each is a count Postgres reports rather
than a time; when a change lowers one, lower its budget with it.

Coverage is **opt-in** (`pytest.ini` says why):

```bash
cd backend && pytest --cov=app --cov-config=.coveragerc --cov-report=term-missing --cov-branch
```

```bash
# Run tests for a specific module
cd backend && pytest app/services/guilds_test.py

# Single process — for a clean traceback or a debugger
cd backend && pytest -n 0 app/services/guilds_test.py

# Run tests for a whole directory
cd backend && pytest app/api/v1/tenant_endpoints/

# Run tests for files you've changed (vs dev); every test, with -n auto, when
# app/testing, app/models, app/core, app/db or a conftest.py changed
cd backend && ./scripts/test-changed.sh

# Run tests for staged files only
cd backend && ./scripts/test-changed.sh --staged

# Every backend test, as CI runs it on dev
cd backend && pytest -n auto

# The request-context seam's conformance suite (deselected by default; CI runs
# it on integration pushes and on pull requests that touch the seam)
cd backend && pytest -m seam app/db/seam_conformance_test.py
```

### Test factories

Build test data with the factories, which give every field a sensible default.

**Backend factories** live in `app/testing/factories.py` and are re-exported from `app/testing/__init__.py`. They are async functions that persist models to the test database and accept keyword overrides for any field.

They are **schema-per-guild native**: tenant models (initiatives, projects, tasks, documents, counters, events, tags, uploads, …) exist only in per-guild Postgres schemas (`guild_<id>`), never in `public`. Every tenant factory routes the session to the right guild schema automatically (derived from its parent argument). Raw `session.add(<tenant model>)` in a test works when the row carries a `guild_id` or the session is already routed; an unroutable tenant write **raises** (fail-closed — see `app/testing/schema_harness.py`). For raw tenant *reads* on a fresh session, call `await route_session_to_guild(session, guild_id)` first.

The full set, with the auth helpers (`get_auth_headers`, …), is exported from `app/testing/__init__.py`.

**The role seam — `acting_user`** (fixture in `conftest.py`, backed by `app.testing.Actor`/`make_actor`): every endpoint test states its actor's platform and guild roles through this one seam and gets an `Actor` dataclass back. With the real-role `client` fixture the request then executes as the real `app_user` → `platform_<tier>`/`guild_<id>` roles — RLS enforced, like production.

```python
from app.models.platform.guild import CommunityRole


async def test_something(client, acting_user):
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    # a.user / a.headers / a.guild / a.membership / a.initiative / a.project
    response = await client.get(a.g("/initiatives"), headers=a.headers)
    assert response.status_code == 200

    # Second actor joining the same workspace at lower privilege:
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
```

Platform role defaults: `owner` for public-path actors (`await acting_user()`), but `member` when `guild_role` is given — guild access depends on the guild role alone, and defaulting low keeps the suite proving that. Pass a platform tier explicitly (`await acting_user("support")`) to test platform ceilings. The superuser-backed `session` fixture is for setup/assertions only; `role_session` exercises the raw `app_user`/`app_admin` privilege boundary.

## Database logins

The app serves on **three Postgres logins**, all on one database (see "Three engines" below), and takes its daily dump on a fourth, `app_backup`. The operator normally sets **one** URL: `DATABASE_URL` as the database **owner**, with `DATABASE_URL_APP`/`_ADMIN` unset. `Settings._resolve_database_logins` then derives every login (canonical names, passwords from `SECRET_KEY` via `derive_database_password`) and rewrites the settings into the explicit shape (`DATABASE_URL` = provisioner, `_APP`, `_ADMIN`, `_BOOTSTRAP` = owner), so code reading them never branches on the mode; `settings.database_logins_derived` says which was given. Setting `DATABASE_URL_APP` + `DATABASE_URL_ADMIN` selects the explicit shape instead (`DATABASE_URL` = `app_provisioner`, optional `DATABASE_URL_BOOTSTRAP` = owner): existing installs, poolers, out-of-band provisioning, and the test suite/CI. Either way the owner connection **creates** the logins at startup — see [`app/db/bootstrap.py`](app/db/bootstrap.py); it is opened and disposed before migrations, and with no owner connection the app verifies rather than applies.

## Tenancy, Database Architecture & RLS

Tenancy is enforced in Postgres by **which role a request assumes** (`SET ROLE`) and by **what the request's standing says**, not by app-layer checks alone. There are two orthogonal dimensions — the per-guild schema/role, and the platform privilege ladder — both backed by real Postgres roles.

### The authorization gates (security standard)

This is the canonical access-control model. Every path that reads or writes tooling data — REST, WebSocket, background job, realtime push — must honor all of it, and it must be enforced **at the database layer** (RLS preferred), not in app code alone. "Tools" = every kind in `app/core/tools.py` `Tool` (projects, files, calendars, …) and their content (tasks, comments, …).

Four nested gates, outermost → innermost:

1. **Guild** — no tooling data exists outside its `guild_<id>` schema. Enforced by schema-per-guild + `SET ROLE`.
2. **Initiative** — a user must **not** reach content of an initiative they are not in. This is the **hard isolation boundary** (it keeps sensitive data away from non-cleared members of the *same guild*). Enforced by RLS via the schema's own `initiative_access(initiative_id, user_id, need_write, standing)`.
3. **Initiative role** — within an initiative, a member's role dictates which tools they may engage and how.
4. **Tool sharing (DAC)** — per-resource `resource_grants` are the **final** privilege gate: the schema's `resource_access()` in every content policy, and its sibling `resource_level()` — the rung the request holds on a row, mapped on every shareable model as `access_level` and read by `permissions.level_of` — for what a serializer reports and a route compares against.

Two cross-cutting overrides sit above all four:

- **PAM** — platform roles may be **temporarily** granted scoped access via the DB tooling (time-bound, audited `access_grants`; `pam_read`/`pam_write` RLS legs). Never a standing bypass.
- **Guild admin** — **always** has read/write to **every** aspect of their guild, regardless of initiative membership or sharing (`GuildContext.is_admin` / the `app.guild_admin` RLS leg, computed from the membership row by the standing statement). **The one exception is held content**: a row the platform holds (`held_at` set, [`app/db/holds.py`](app/db/holds.py)) reads as absent to the whole community, guild admins included, and nobody in it can change or delete it. A RESTRICTIVE `held_restrict` policy on every holdable table (derived from `HoldMixin`) admits a held row only to the system engine and a `moderate` content grantee (`app.pam_moderate`), and `held_guard` refuses its deletion outright. Only the platform releases a hold ([`app/services/platform/holds.py`](app/services/platform/holds.py)).

Two rules follow from this being a **DB-layer** standard: authorization is a property of the *current moment*, not of a connection or a cached snapshot (re-derive it when grant/role/membership/PAM change); and a non-DB-enforced channel (e.g. an out-of-band realtime push) must carry **no content it hasn't continuously authorized** — prefer a content-free signal + an RLS-gated refetch so the gates above are the only decision point.

### Three engines (Postgres logins) — [`session.py`](app/db/session.py)

- **`app_user`** (`DATABASE_URL_APP`, `LOGIN NOINHERIT`, **RLS-enforced**) — the request path. Holds *no* standing access to any guild schema; every request `SET ROLE`s into a scoped role first.
- **`app_admin`** (`DATABASE_URL_ADMIN`, `LOGIN BYPASSRLS`) — the system engine: startup seeding, background jobs, and bootstrapping/lifecycle endpoints that can't run under a scoped role. Its boundary is **enumerated per-table GRANTs** — a new shared table gives it nothing until a decision is recorded. That decision lives in the shared-table registry: each table's `Grants(app_admin=…)` in [`app/db/public_rls.py`](app/db/public_rls.py) `SHARED_TABLE_REGISTRY` (a verb set, or `None`) is the current truth; `SHARED_TABLES` is derived from it, every platform model must have a record (`models/layout_test.py`), and the registry is held against the live catalog for drift ([`security_invariants_test.py`](app/db/security_invariants_test.py)); migrations still run the actual `GRANT`/`REVOKE` (the immutable record of *when* access changed). Guild schemas require `SET ROLE guild_<id>` (which **drops** the bypass), with `guild_role='admin'` for full-authority maintenance. Every *user-facing* role is bound by RLS.
- **`app_provisioner`** (`DATABASE_URL`, `provisioning_engine`) — DDL only: migrations, `CREATE SCHEMA`/`CREATE ROLE`, guild provisioning. A least-privilege `NOSUPERUSER CREATEROLE` role that owns the app's objects — created at startup by [`app/db/bootstrap.py`](app/db/bootstrap.py) over the owner connection; `FORCE ROW LEVEL SECURITY` keeps even the owner policy-bound for DML. The app serves only on non-superuser logins: boot refuses a superuser/BYPASSRLS provisioning login.
- **`app_backup`** (`DATABASE_URL_BACKUP`, `LOGIN INHERIT BYPASSRLS`, a member of `pg_read_all_data`) — not an engine: only the daily dump's `pg_dumpall --roles-only` and `pg_dump` connect as it, as child processes ([`database_backups.py`](app/services/platform/database_backups.py)). It reads everything and writes nothing, and the provisioner holds no ADMIN on it. Derived with one URL; with named logins it is optional, and without it there is no daily dump.

### Schema-per-guild

Guild **content** (projects, tasks, documents, initiatives, counters, calendar, tags, comments, …) lives in a **per-guild schema `guild_<id>`** — one schema per guild. Shared **identity/config** tables (`users`, `guilds`, `guild_memberships`, `guild_invites`, `app_settings`, `access_grants`, `oidc_*`) live in `public`.

- The canonical structure of a guild schema is the Alembic-maintained **`guild_template`** schema. There is **no committed schema artifact** — provisioning reflects the live template at runtime ([`app/db/guild_ddl.py`](app/db/guild_ddl.py) `render_guild_schema_ddl`) so new guilds match by construction. `guild_template` is seeded on fresh installs from the frozen baseline snapshot [`alembic/baseline/schema_0468.sql`](alembic/baseline/schema_0468.sql) (a write-once seed, never edited) and evolved by ordinary guild migrations thereafter.
- Provisioning + per-guild roles live in [`schema_provisioning.py`](app/db/schema_provisioning.py); the DDL it applies is rendered once per process by `get_provisioning_bundle()` (structure from the live template, RLS from the registry, stamp over both + grants). `backfill_guild_schemas()` re-provisions on boot only guilds whose stamp is stale, so a guild migration reaches existing guilds automatically; `FORCE_GUILD_BACKFILL=true` forces a full sweep.
- **Guild isolation** is the schema boundary + `SET ROLE` (the request login role cannot reach any guild schema). On top of that, the guild **content** tables (projects, tasks, documents, counters, calendar + children, property defs, and the polymorphic `resource_grants`) carry **initiative-member RLS**: per-command PERMISSIVE policies that defer to one function, `initiative_access(initiative_id, user_id, need_write, standing)` (initiative member OR guild admin OR PAM OR the system engine, all read from the request's standing rather than walked per row — see rule 6 below). Every gate takes the standing as its last argument: a policy passes `(SELECT current_standing())`, a sub-select naming no row, so the standing is read once per statement rather than once per row, and a leg a policy reads inline is its own once-per-statement sub-select (`app.db.authorization.Legs`). `public.standing` is the shared type; `current_standing()` is rendered into each schema with the gates, so a schema's policies still call only that schema's functions. A child table's **read** policy is one `EXISTS` into its parent and nothing more: that scan runs the parent's own `SELECT` policy, which asks the same question, so the child restates only the write standing (`app/db/child_read_shortcut_test.py` holds the assumption that makes it the same answer). The **structural** initiative tables (`initiatives`, `initiative_members`, `initiative_roles`, `initiative_role_permissions`) are **read** within the schema boundary and not initiative-scoped for reading (co-members read their roster, and the standing statement reads the membership table before any standing exists), except that a private initiative's own row reads as absent to anybody not in it (`private_initiative_read`, which asks `reader_initiatives()`); they are **written** by the initiative's managers — `managed_*` policies rendered from `MANAGED_TABLES` in [`tenancy.py`](app/db/tenancy.py) that admit a manager of that initiative by the standing (`app.manager_initiatives`, a value the seam computed, so the membership table is gated by no read of itself), the community's admin, a settings rung beside a `read_write` grant, or the system engine; a member's own row into an initiative whose join policy is `open` is the one further way in. The app layer uses the **same** function — [`membership.py`](app/services/membership.py)'s `initiative_scope_clause` emits `func.initiative_access(...)`, so there's no parallel re-implementation. Policies are **rendered at runtime** by [`app/db/guild_ddl.py`](app/db/guild_ddl.py) `render_guild_rls_ddl()` from the per-table `INITIATIVE_PATHS` registry in [`app/db/initiative_rls.py`](app/db/initiative_rls.py) (the single source of truth — `INITIATIVE_SCOPED_TABLES`, and in turn `GUILD_SCOPED_TABLES`, derive from it) — applied by `apply_guild_rls` during provisioning (+ boot backfill); the function is rendered into each guild schema by the same provisioning run, ahead of the policies that call it (the guild-logic functions live in the schema, see [`app/db/authorization.py`](app/db/authorization.py); the ones that read shared tables stay in `public`; none pins a `SET search_path` and none is `SECURITY DEFINER`; the gates are `plpgsql`). The tables whose row names its subject as a `(kind, id)` pair — `comments`, `reactions`, `batched_notices`, `personal_items`, `relationships` — defer to one of those, `entity_access(kind, id, need_write, need_share_write, standing)`: one `CASE` arm per kind, derived from the comment parents, reaction targets, recentable tools and edge kinds, so a policy there is one call rather than one `EXISTS` per kind. One consequence: a guild member who isn't in an initiative gets **404** (RLS hides the row), not 403, for that initiative's content.

### Roles assumed per request (`set_rls_context`)

- **Per-guild roles** `guild_<id>` (read/write its schema), `guild_<id>_ro` (SELECT-only, for PAM *read* grants), `guild_<id>_support` (a scoped `read_write` grant), `guild_<id>_q` (the query surface, over the **`query_base`** floor, which holds nothing and names the role in the query surface's own policies), `guild_<id>_superadmin` (the seat, below) and `guild_<id>_plugin` (a plug-in acting as its community: grants rendered from `app/db/plugin_rls.py` `PLUGIN_TABLE_ACCESS` only, over the **`plugin_install_base`** floor). The rest inherit shared/`public` access from **`app_guild_base`** or its read-only twin **`app_guild_base_ro`**. The login roles are granted membership in every guild role **`WITH INHERIT FALSE`** — they can `SET ROLE` in but hold no standing access (fail-closed).
- **The seat's role and its floor.** A community's own sign-in configuration is written by `guild_<id>_superadmin`, which inherits `guild_<id>` (the full guild role, composed rather than granted afresh) and **`app_superadmin`** (the one shared floor holding `guild_auth_policies` writable). A request assumes it by **asking for it** — `SeatSessionDep`, which the configuration routes take — **and holding it**: the membership row says `superadmin`, or a live `superadmin` settings grant does. Holding the seat is not using it, so an ordinary content request by a seat holder routes as `guild_<id>` and carries none of those grants. `app_superadmin` takes **no** default privileges: a new shared table reaches it only through its registry record's `app_superadmin` grant and a migration.
- **Platform-tier roles** `platform_<tier>` (member/moderator/support/operator/owner, `NOLOGIN`) + a shared **`platform_base`** floor; the public/platform path assumes `platform_<users.role>`. A **suspended** account assumes **`platform_suspended`** instead, whatever its tier: it inherits only **`platform_base_ro`**, the read half of `platform_base` (its `SELECT`s, and the `SELECT` side of every policy granted to `platform_base`, derived in `public_rls.py`), so it reads its own rows and writes nothing.
- **Routing:** a **guild request** (`/c/{community_id}/…`) → `SET ROLE guild_<id>` (or `_ro`), `search_path = guild_<id>, public`; a **public/platform request** → `SET ROLE platform_<tier>`, `search_path = public`. Each request resets to the login role (`SET ROLE none`) first, and the connection is reset on return to the pool.
- **Users reach another guild only by grant.** The only BYPASSRLS holders are the system engine (`app_admin`) and the backup login, which only reads. A platform operator reaches a guild's data only via an explicit **break-glass** grant (below).

### Session Types (choose the right one)

| Session Dep | Engine / role assumed | When to use |
|---|---|---|
| `RLSSessionDep` (`get_guild_session`) | `app_user` → `SET ROLE guild_<id>`/`_ro` | Guild-scoped data under `/c/{community_id}/…` (projects, tasks, documents, initiatives, tags, comments, task statuses, collaboration, imports). Pair with `GuildContextDep`. |
| `UserSessionDep` (`get_user_session`) | `app_user` → `SET ROLE platform_<tier>` | Authenticated public/platform path with no guild: list/reorder/leave guilds, cross-guild "my" (`/me/*`) reads, platform reads governed by `platform_<tier>` policies. |
| `SystemSessionDep` (`get_system_session`) | `app_admin` (system engine: BYPASSRLS, grant-bounded) | Bootstrapping where the entity doesn't exist yet (create guild, accept invite), platform user management + `access_grants` endpoints (capability-gated), background jobs, startup seeding. Guild schemas only via `set_rls_context(guild_id=…)` — SET ROLE drops the bypass. |
| `SettingsRLSSessionDep` (`get_guild_settings_session`) | `app_user` → `SET ROLE guild_<id>` for a member; `guild_<id>_ro` for a settings-only grant, `guild_<id>_support` beside a `read_write` grant | The community's own configuration and roster — the surface an administrator keeps while its content is frozen (`read_only`), and the only session a settings-only grant may serve. Routed by `SettingsContextDep` (`get_guild_settings_context`, the seam established `for_settings`: the sign-in step-up, the `read_only` freeze and age gate govern the work, not the settings). A `suspended` community is in time out: its members, admins included, reach no surface at all, settings included; only a platform grant does. Gate by rung with `SettingsAdminContextDep`; a route that changes something takes `SettingsAdminWriteContextDep` / `SettingsSeatWriteContextDep`, which also ask a grantee for the `read_write` grant beside the rung. |
| `SeatSessionDep` (`get_guild_seat_session`) | `app_user` → `SET ROLE guild_<id>_superadmin` | The seat's configuration routes (sign-in settings and policy, provider connections and their claim rules, the billing handoff). Refuses anyone the standing says does not hold the seat. A route that changes something takes `SeatWriteSessionDep` / `SeatWriteContextDep`: a lent seat writes only beside a `read_write` content grant. |
| `SessionDep` (`get_session`) | `app_user`, login role (no `SET ROLE`) | Unauthenticated endpoints, or handlers that call `set_rls_context()` themselves after validating. |

### Path-based guild tenancy

The active guild is **addressed in the URL** (`/c/{community_id}/…`), never server-held. `get_guild_membership` (`GuildContextDep`) resolves the guild from the `Path` param and re-validates real membership **or** a live PAM/break-glass grant on every request (403 otherwise); the path is a selector, not a trust boundary. Cross-guild "my" views are dedicated `/api/v1/me/*` endpoints.

### Platform privilege ladder & capabilities

The 5-rung ladder (`member → moderator → support → operator → owner`, stored in `users.role`) maps to a capability set in [`capabilities.py`](app/core/capabilities.py). Gate platform endpoints on a **capability** via `require_capability(...)`, never a role name; the frontend mirrors the capability strings in [`permissions.ts`](../frontend/src/lib/permissions.ts) (reads backend-computed `UserRead.capabilities`). `config.manage` (owner-only) gates app config (OIDC, SMTP, branding, role labels, platform AI) under `/settings/platform`. The first/bootstrap user becomes `owner`; keep at least one `config.manage` holder on the platform (`is_last_capability_holder`).

### Break-glass & PAM (cross-guild access without a standing bypass)

A user reaches a guild they don't belong to only through a **time-bound, per-guild, audited grant** (`access_grants` table, `/api/v1/access-grants`), routed through that guild's own `guild_<id>_ro`/`guild_<id>` roles + `pam_*` GUCs — never BYPASSRLS:

- **moderator / support** (`access.request`): request → an approver (`access.approve`) grants/denies → auto-expires. Read-only by default; a `read_write` grant edits *existing* content only (no authoring or member/permission management). A `moderate` grant reads everything including held content and edits nothing; only a `content.moderate` holder may request it, and it is never self-issued. Every other grant needs `access.request_any`, which a moderator does not hold: the moderator rung is moderation only.
- **operator / owner** (`data.bypass`): self-issue a **break-glass** grant (`POST /access-grants/break-glass`) — created **and** self-approved in one step (the row is the audit trail), short TTL. Break-glass is **a pair of grants, not an admin**: a content grant (`read` for full read-only of the guild, `read_write` to edit *existing* content) and, beside it, a `superadmin` settings grant for the community's own configuration. Neither makes the holder a guild admin — `app.guild_admin` is computed from the membership row and no grant sets it — so authoring, member management and permission changes stay closed. `data.bypass` is the *right to break glass*, not a standing bypass; with it removed, an operator reaches a guild only after clicking through.

**How a grant reaches a request.** The establishment seam is the only reader of `access_grants`: it looks the live rows up, routes into `guild_<id>_ro` (a read grant) or the restricted `guild_<id>_support` role (`read_write`), and its standing statement recomputes `app.pam_read` / `app.pam_write` from those same rows, in the database, so what the ~200 PAM policy legs read was written from a row rather than from a variable. Revoking or expiring a grant changes the next request's standing with no other write. A grant also counts only while its holder's platform rung may hold it (`may_hold_grant` in `capabilities.py`): the lookup and the standing statement both read the rung as it stands, so a demotion ends what the new rung cannot hold.

### Rules for writing backend endpoints

1. **Guild-scoped data takes `RLSSessionDep`**, with `GuildContextDep` in the same signature (the guild comes from the `/c/{community_id}` path). `SessionDep` has no `SET ROLE`, so it cannot see a guild schema, and its shared-table reads run as the bare login role.
2. **RLS context is transaction-local and replays automatically.** `set_rls_context()` applies `SET LOCAL`-scoped state and an `after_begin` hook re-applies it on every new transaction, so post-commit queries need no manual re-apply. Set role/GUC/search_path state transaction-local only (`is_local=true`) on a pooled connection, and re-validate through `establish_guild_access` before holding a routed session past `RLS_CONTEXT_MAX_AGE_SECONDS` (user-derived snapshots fail closed after the bound).
3. **Use `UserSessionDep`** for authenticated cross-guild/platform reads so the request is `platform_<tier>`-scoped; reserve `SystemSessionDep` (the system engine) for bootstrapping/lifecycle/jobs that genuinely can't run under a scoped role — and remember a new shared table needs an explicit `GRANT … TO app_admin` before the system engine can touch it, recorded in its [`public_rls.py`](app/db/public_rls.py) `SHARED_TABLE_REGISTRY` record (CI fails until it has one).
4. **Gate platform endpoints on `require_capability(...)`**.
5. **`set_rls_context()` uses `set_config()`** (not `SET` commands) so the assumed role and GUCs land on the same pooled connection as subsequent queries.
6. **Route a person into a community only through the seam.** `establish_guild_access` (REST reaches it through `GuildContextDep`/`RLSSessionDep`) looks up the membership or grant, routes the session, and runs one statement that computes the reader's **standing** — membership, initiative roles, the admin fact, the tool switches — in the routed schema. That `GuildContext` is what endpoints and services read: it is **passed down** by whoever holds the session (`permissions.require_access`, `resource_access.authorize` and every serializer that reports a level take it as an argument), and an async helper that was handed only the session reads it back with `app.db.session.require_guild_context(session)`. It is stored as the session's replay parameters, so what Python believes and what the policies evaluate are the same values. `for_settings=True` is the community's own configuration and membership surface, which its administrator keeps while its content is closed. `set_rls_context` refuses a `user_id` and a `guild_id` together without one, and `app/api/context_seam_guard_test.py` fails on the shapes that would skip it. A routing carries **no role**: guild admin is a lookup (`app.guild_admin`, computed from the membership row), and trusted maintenance is admitted by the connection's own login (`app_admin`), not by anything a call says.
7. **A sweep, a poller or a lifecycle job routes with `guild_id` alone** — no user, no role. It runs on the system engine, and the policies' system leg names that login.

## Guild Architecture Notes

- Guild membership has two roles (`admin`, `member`). Guild admins own memberships, invites, initiative/project configuration, and can delete their guild; they cannot delete users from the entire app. Keep server-side checks scoped to guild roles, not platform roles.
- The platform rule `community_creation_enabled` (Settings → Platform → Community; seeded once from `DISABLE_GUILD_CREATION`) governs community creation. Off, POST `/communities` returns 403 for anyone without `communities.manage` and the frontend hides “Create community” affordances (`UserRead.can_create_communities`). It has no say in sign-up: `public_registration_enabled` (**Let anyone sign up**) alone decides Initiative's own sign-up, each provider's `allow_jit` decides whether it makes accounts, and an invite gets through either way.
- Every new guild automatically **provisions its `guild_<id>` schema + per-guild roles** (`provision_guild_schema`), seeds its settings row + mandatory plug-ins, and makes the creator a guild admin. It gets **no initiative** — naming the first one is the owner's decision, and the guild home's empty state is where they make it (`scripts/seed_dev_data.py` provisions its own through the same sequence the create endpoint uses). Be mindful when writing migrations or services so this invariant holds — guild deletion must drop the schema + roles (`deprovision_guild`) *and* clean up the shared rows (memberships, invites, OIDC mappings, access grants) that cascade off `public.guilds`.

