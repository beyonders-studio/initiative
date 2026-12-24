# Repository Guidelines

This file is what every change follows. What only one side needs is in
[`backend/CLAUDE.md`](backend/CLAUDE.md) and [`frontend/CLAUDE.md`](frontend/CLAUDE.md):
read the one for the folder you change (Claude Code loads it on its own once it
works there). Long procedures are skills in [`.claude/skills/`](.claude/skills):
`add-or-change-tables`, `announcements`, `changelog`, `create-pr` and `write-docs`.

## Planning and design documents

Keep AI-generated planning and design documents (PLAN.md, DESIGN.md and the like) in
`history/` at the repository root, which is gitignored, so the root holds only permanent
project files. Read `history/` only when asked to review past planning.

## Project Structure & Module Organization

`backend/` hosts the FastAPI service; routers sit in `app/api`, config in `core`, persistence helpers in `db`, domain models in `models`, payloads in `schemas`, and business logic in `services`, with `main.py` as the uvicorn entry point. `frontend/src` holds `pages` (laid out as the app's navigation), `components` (the app's chrome and what several pages share), `ui` (the UI kit), `routes` (the URLs), `hooks`, `lib`, `api` and `types`; rule 8 in `frontend/CLAUDE.md` says what goes where. The root `Dockerfile` builds the one image, whose uvicorn serves both the API and the built SPA; `docker-compose.example.yml` runs it beside Postgres. User-facing documentation is a Zensical static site under `docs/en/` (build/preview with `zensical build`/`serve`; see `docs/en/running-a-server/maintaining-these-docs.md`), and the developer site (the API, webhooks, MCP and the plug-in guide pulled from the SDK) a second one under `developers/`, built with `developers/build.sh`.

Tenancy is enforced in Postgres: a schema per guild, a role assumed per request, and row-level security. `backend/CLAUDE.md` holds the model and the rules every backend path follows.

## Commands

- `scripts/ci/check` — the fast checks CI runs (ruff, ruff format, ty, no merged migration edited, one Alembic head, biome, tsc, and generated-types / `env-contract.json` drift), for what the branch changed against `origin/dev`. CI calls the same script for those steps, and the husky pre-push hook runs it (`git push --no-verify` skips it once). No tests and no database. `scripts/ci/check all` runs everything; `scripts/ci/check codegen` regenerates drifted files for you to review and commit.
- `scripts/ci/api-compat` — whether the API still takes what the last release's did (oasdiff against the `openapi.json` that release's GitHub release carries; needs Docker and `gh`). CI runs it on pull requests. A break made on purpose is listed in `backend/api-breaking-changes.md`, under the release it ships in.
- **Dev ports are per checkout.** The main working tree keeps `8000`/`5173`; each linked worktree gets the lowest free offset (`8001`/`5174`, `8002`/`5175`, …) and keeps it while it exists, so several checkouts can run a dev environment at once. `scripts/dev-ports.sh` is the single source of truth — every dev script sources it, and it exports `DEV_BACKEND_PORT`, `DEV_FRONTEND_PORT`, `VITE_API_URL`, `VITE_DEV_PROXY_TARGET` and per-checkout log paths. Pin a checkout by setting `DEV_BACKEND_PORT`/`DEV_FRONTEND_PORT` yourself. The VSCode "Dev Environment" debug config works in any worktree.
- **A linked worktree needs nothing copied in.** It reads the main checkout's `backend/.env`, tests included, then its own `backend/.env` on top if it has one, for whatever it is trying out (an OIDC provider, say; `app/core/config.py`). `dev-ports.sh` points it at the main checkout's compose file and Postgres. It shares the main checkout's dev database unless its branch changes migrations, committed or not: then it runs on a dev database of its own (`initiative_dev_<id>`, its roles prefixed `dev_<id>_`), which `dev-migrate` creates, migrates and the launch seeds, and `python scripts/drop_test_dbs.py --orphaned --yes` drops once the worktree is gone.
- `.mcp.json` gives agents a `browser` MCP server: `@playwright/mcp`, running headless on the Chromium `pnpm exec playwright install chromium` downloads (no Google Chrome needed).
- Run the test files for the code you changed, by path, and leave the rest to CI; each folder's `CLAUDE.md` has its test commands.

## Rules

- **pnpm and uv.** The frontend installs and runs with pnpm, the backend with [uv](https://docs.astral.sh/uv/) (`backend/pyproject.toml` is the single source of truth; `uv.lock` pins exact versions).
- **Extend before adding.** Before adding a strategy, enum value, column or service, find the mechanism that already does most of it and extend that: a task that repeats "after completion" is the existing `rolling` strategy, not a new one. A request or issue that names a shape (a stored timezone, a new mode) describes the need, not the design; when the existing mechanism covers it differently, say so instead of building the shape as written. A new kind of thing needs a maintainer's agreement on an issue first.
- **Every user-visible string comes from a locale file.** The frontend's through `t()` from `frontend/public/locales/en/<namespace>.json`; the API's as an error code constant in `backend/app/core/messages.py`, mapped to text in `errors.json`. Each folder's `CLAUDE.md` has the rules.
- **The generated API files are regenerated, never typed.** `frontend/src/api/generated/` holds the TypeScript types and React Query hooks Orval generates from the backend's OpenAPI spec, committed so the frontend builds without a backend, and `tools.json`, the backend's tool records (`app/core/tools.py` `TOOL_SPECS`: default switches, export formats, the kinds inside each tool) written by `scripts/build_tool_records.py` in the same run. After changing `backend/app/schemas/` or a tool's record, run `scripts/ci/check codegen` (or `cd frontend && pnpm generate:api`, which exports the spec itself when no backend is running) and commit the output; CI's `check-generated-types` job fails while it differs. Import types from `@/api/generated/initiativeAPI.schemas` (there is no re-export barrel), and read a tool's backend facts through `frontend/src/lib/tools.ts`, which derives from `tools.json`.
- **Changelog.** A feature, fix or breaking change gets an entry under `## [Unreleased]` in `CHANGELOG.md`, in the commit with the work and before the PR; the `changelog` skill writes it. Refactors and internal changes get none. One people must act on may also need an announcement: the `announcements` skill.
- **Versioning.** Semver, with the `VERSION` file at the root as the single source of truth. Code owners release with `scripts/promote.sh` or **Actions → Release** (CONTRIBUTING.md, "Releases (Maintainers)"). The native apps' floors, `MIN_NATIVE_VERSION` and `MIN_DESKTOP_VERSION`, are in `frontend/CLAUDE.md`.
- **Tests build their data with the test factories**, and a flaky test is quarantined, not retried (`backend/CLAUDE.md`).
- **Commits and pull requests.** The first line is imperative and at most 50 characters, with detail on the lines after it. Separate backend, frontend and infra changes when practical. Pull requests target `dev`; they describe the problem, list notable changes, call out schema or env updates, and attach screenshots or GIFs for UI changes plus the exact commands you ran for testing. Ruff and Biome pass before a PR (`scripts/ci/check`). Work is finished when its branch is pushed and its pull request is open. Request a maintainer's review only once the pull request is done (checks green, review threads answered); nothing requests one automatically.
