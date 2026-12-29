# Frontend guidelines

The root `AGENTS.md` holds what every change follows; this file adds what only
`frontend/` needs.

## Commands

- `cd frontend && pnpm install && pnpm dev` — launch the Vite dev server (uses `VITE_API_URL`, defaults to `http://localhost:8000/api/v1`).

## Coding style

React components are `PascalCase` files, hooks follow the `useThing` convention, and shared helpers live in `src/lib` or `src/api`.

## Rules for writing frontend code

1. **React Query cache keys for the same data must match across components.** If the sidebar uses `["initiatives", communityId]` and a page uses `["initiatives", { communityId }]`, invalidation from one won't reach the other. Use prefix invalidation (`queryKey: ["initiatives"]`) when mutations should refresh all consumers.
2. **Guild context is in the URL path, not server-held.** Every guild-scoped request addresses its guild as `/api/v1/c/{communityId}/…`. Guild pages live under the `/c/$communityId` route tree; `useActiveCommunityId()` derives the current guild from the route. Cross-guild "my" views call the dedicated `/api/v1/me/*` endpoints.
3. **Widths are Tailwind's `sm:` … `xl:`, at device widths, and nothing else.** `src/ui/styles.css` sets them to 600 (unfolded foldable, portrait tablet), 840 (landscape tablet; the sidebar docks), 1200 (laptop) and 1600 (big desktop), in rem. Chrome (sidebar, navigation, header, page padding, type size) uses `sm:` … `xl:`, and `useWidthClass()` in code. Grids, forms and rows take no width at all: `grid-cols-fill-<spacing>/<columns>` for tiles (the minimum width, and the most columns a big screen gets), `grid-cols-pair` for form fields, `flex-wrap` for a title-and-actions row. Only where one piece swaps for another (a side panel for a row of chips, a rail for a drawer) does a page measure itself: `canvas-sm:` … against the page area, or `useRegionWidthClass(element)` in code. Tailwind's `@sm:`/`@md:` container variants are not these widths (they share `max-w-*`'s sizes), so they are refused. The `no-other-widths` Biome rule (`frontend/biome-plugins/`) refuses any other breakpoint, container size, arbitrary width variant or width query.
4. **Build each formatter once.** Dates, numbers, lists and sorting format through `src/ui/lib/intl.ts` (`dateTimeFormat`, `numberFormat`, `listFormat`, `collator`), which builds each `Intl` formatter once per locale and options. The `one-formatter` Biome rule refuses `new Intl.…`, `toLocaleString`, `toLocaleDateString`, `toLocaleTimeString` and `localeCompare` with a locale or options anywhere else.
5. **A control's gap spaces its icon from its label.** `Button`, the dropdown menu and command items, `Toggle`, the sidebar buttons and the alert dialog's actions set a gap on their root, so an icon or label inside one takes no `ml-*`/`mr-*`: the margin would add to the gap. The `no-gap-margins` Biome rule refuses it on their direct children (and on a slotted child's, under `asChild`); `ml-auto` and negative margins are allowed. `SelectItem` sets no gap, so its children still space themselves. A right-click menu draws the dropdown's items (`ui/context-menu.tsx`).
6. **Storage goes through `@/lib/storage`** (`getItem`, `setItem`, `removeItem`), not `localStorage`. The storage module uses an in-memory cache backed by Capacitor Preferences on native (preventing data loss when the OS clears localStorage) and delegates to localStorage on web. `initStorage()` hydrates the cache before React renders, so all reads are synchronous.
7. **`src/ui` is the UI kit our plug-ins copy,** with the rich-text editor's core in `ui/editor`, the field components in `ui/properties`, the layout core and its editor in `ui/layouts` and the repeat editor in `ui/recurrence`. It imports only its own files, npm packages and the generated API's types (`api/generated/initiativeAPI.schemas`). What it needs from the app comes through `ui/host.ts`, which `lib/kitHost.ts` fills at boot, and its words are the `ui`, `editor`, `properties` and `layouts` namespaces. The `ui-imports-only-ui` Biome rule refuses anything else in `src/ui` outside its tests. A component that needs Initiative's data, routes or hooks belongs outside it (rule 8). Plug-ins take the kit with `src/ui/refresh.mjs`, which copies it from an Initiative tag, writes Initiative's versions of the packages it imports into the plug-in's `package.json` (and their names into its Dependabot ignore list, between the lines the script names), and whose `--check` fails when a copy has drifted. Initiative owns those versions: a plug-in moves them by refreshing the kit.
8. **`pages/` is laid out as the app's navigation, and `components/` holds only what several pages share.** A page sits in the folder named for its place in the navigation: `site` (signed out), `signIn`, `my` (Home and the "My …" pages, `my/settings` for My Settings), `people`, `communities`, `community` (its home, members, search, tags, marketplace and plug-ins, with `settings`, `initiatives` and `tools/<tool>` inside), `operator` and `platform`; the few nothing in the navigation leads to (the share sheet's page, the link resolver, the licence notices) sit at the top. A page with parts of its own is a folder holding them, and a file is named for what it is there (`community/settings/security/SecurityPage.tsx`). `components/` keeps the app's chrome (the sidebar, navigation, banners and app-wide dialogs) and the pieces more than one folder of pages uses, grouped by feature, with a tool's in `components/tools/<tool>` under the tool's namespace name. A component the pages of only one folder use lives in that folder; `__tests__/componentsAreShared.test.ts` fails until it does.

## Internationalization (react-i18next)

Translation files live in `frontend/public/locales/en/<namespace>.json`. The app uses `i18next-http-backend` to lazy-load namespaces on first use.

Each tool owns the namespace named after its camel plural (`projects`, `files`, `counterGroups`, `calendars`, `dashboards`) — `lib/tools.test.ts` fails if one is missing. `communityHome` is the community front page, which is not a tool. `home` is the signed-in home page at `/` — its canvas, its starting layouts and its widgets. `comments` is the cross-tool comment surface (composer, thread, mention help); it is not owned by `files`. `editor` is the words of the kit's rich-text editor (`frontend/src/ui/editor`), which the plug-ins copy with the kit; it is not owned by `files` either. `layouts` is the words of the kit's layouts and their editor (`frontend/src/ui/layouts`), which lay out every tool's lists and item pages and which the plug-ins copy with the kit; it is not owned by `projects`. `ui` is the UI kit's own words (`frontend/src/ui`), which the plug-ins copy with the kit.

**Rules:**

1. **Use `useTranslation` in components** — call `const { t } = useTranslation("<namespace>")` and replace all hardcoded strings with `t("key")`.
2. **Cross-namespace references** use the `namespace:key` syntax — e.g., `t("common:loading")` from within a component using the `auth` namespace.
3. **Interpolation** uses `{{variable}}` syntax in JSON — `t("register.joiningGuild", { guildName })` maps to `"You're joining {{guildName}}."`.
4. **Plurals** use `_one`/`_other` suffixes in JSON — `{ "tasksArchived_one": "{{count}} task archived", "tasksArchived_other": "{{count}} tasks archived" }`.
5. **API error handling** — use `getErrorMessage(error, "namespace:fallbackKey")` from `@/lib/errorMessage` instead of displaying raw `detail` strings. This maps backend error codes to localized messages via `errors.json`.
6. **Utility functions outside React** — pass the `t` function as a parameter: `export const getLabel = (value: string, t: TFunction) => t(\`dates:status.${value}\`)`.
7. **Add new keys** to the appropriate namespace JSON file when adding new UI text. Keep keys organized with dot-notation grouping (e.g., `login.title`, `login.subtitle`).

```tsx
// Component pattern
const { t } = useTranslation("projects");
<CardTitle>{t("createProject.title")}</CardTitle>
<Input placeholder={t("createProject.namePlaceholder")} />
<Button>{submitting ? t("common:submitting") : t("common:save")}</Button>

// Error handling pattern
import { getErrorMessage } from "@/lib/errorMessage";
setError(getErrorMessage(err, "projects:createProject.error"));

// Toast pattern
toast.success(t("projects:projectCreated"));
```

## Tests

For new UI logic, add Vitest + Testing Library specs under the relevant feature folder (or `src/__tests__`); prioritize coverage for auth, project CRUD, and optimistic updates.

**Frontend factories** live in `src/__tests__/factories/` and are pure functions that return typed API response objects. They use auto-incrementing IDs and accept partial overrides via a spread pattern.

The full set is exported from `src/__tests__/factories/index.ts`; `resetFactories()` runs before every test.

```typescript
import { buildUser, buildCommunity, buildProject, buildTask } from "@/__tests__/factories";

const user = buildUser({ full_name: "Alice" });
const community = buildCommunity({ role: "admin" });
const project = buildProject({ owner_id: user.id, name: "My Project" });
const task = buildTask({ project_id: project.id, priority: "high" });
```

Frontend tests also use MSW (Mock Service Worker) handlers in `src/__tests__/helpers/handlers/` to mock API responses, and custom render helpers (`renderWithProviders`, `renderPage`) from `src/__tests__/helpers/render.tsx`.

The nightly run (`backend/CLAUDE.md`) shuffles these too (`vitest --sequence.shuffle --sequence.seed=SEED`) under
`TZ=Pacific/Auckland`; they pin English in `vitest.config.ts`, because the app formats in the browser's locale.

**The browser journeys** (`frontend/e2e/*.journey.ts`, Playwright, Chromium)
walk the paths a person takes through an image started from
`docker-compose.example.yml` as shipped: the first owner building a community
through to a task, and an invited member seeing only what they were let into.
`.github/workflows/journeys.yml` runs them on every push to `dev`, nightly, and
on a pull request labelled `journeys`. They need an empty database: the first
journey registers the first owner. No retries, as for every other test.

```bash
# Run one frontend test file
cd frontend && pnpm vitest run src/lib/backupPeek.test.ts

# Every frontend test, a worker per core
cd frontend && pnpm test:run

# Run frontend tests in watch mode
cd frontend && pnpm test

# Run frontend tests for files you've changed (vs dev); every test when
# src/lib, src/types, src/api or the shared test helpers changed
cd frontend && ./scripts/test-changed.sh

# Run frontend tests for staged files only
cd frontend && ./scripts/test-changed.sh --staged

# The browser journeys (e2e/*.journey.ts) against a fresh install:
# start docker-compose.example.yml with the image to check, then
cd frontend && pnpm exec playwright install chromium && JOURNEYS_URL=http://localhost:8173 pnpm test:journeys
```

## Native apps: `MIN_NATIVE_VERSION` (OTA native-compatibility floor)

The native (Capacitor) app receives web-bundle updates over the air: each Docker image ships the matching Capacitor bundle under `/app/ota`, served via `/api/v1/native/bundle/{manifest,download}`, and the app downloads it when the served version differs (see `useNativeUpdate`). The `MIN_NATIVE_VERSION` file at the project root is the **minimum native app (APK/IPA) version** the current web bundle requires — an OTA can only swap web assets, never native code.

- `scripts/release/prepare`, which the release runs, bumps `MIN_NATIVE_VERSION` to the release version automatically when it detects a native change between `main` and the release branch (a `frontend/capacitor.config.ts` change, a committed change under `frontend/android`/`frontend/ios`, or an added/removed/bumped `@capacitor*`/`@capgo`/`@capawesome` plugin in `frontend/package.json`, other than the desktop app's `@capawesome/capacitor-electron`). Web-only releases leave it untouched.
- The app refuses a bundle whose `minNativeVersion` exceeds the installed native app version and prompts the user to update from the store/APK instead.
- **The desktop app has a floor of its own, `MIN_DESKTOP_VERSION`**, so a change to one app never makes the other's users reinstall (Obtainium and similar updaters install every new APK). `scripts/release/prepare` bumps it on a change under `frontend/electron` or to `@capawesome/capacitor-electron`. The signed statement carries it as `minDesktopVersion`, which the desktop app holds itself to; a statement without it falls back to `minNativeVersion`.
- **Every update the app installs is signed.** The image build signs a statement of the bundle (version, sha256, `minNativeVersion`) with the ECDSA P-256 key in the `ota-release` environment secret `OTA_SIGNING_KEY` (`frontend/scripts/sign-ota.mjs`, passed as the BuildKit secret `ota_signing_key`), and `/native/bundle/manifest` serves it. The app verifies it against the public keys in `frontend/src/lib/otaTrust.ts` (the release key, then an offline backup) and ignores an unsigned bundle, so local images never update the app.
  - **Dev images are signed with a separate dev key** (public half in `.github/ota-dev-key.pub`, baked in as `VITE_OTA_DEV_PUBLIC_KEY`). Only the dev app trusts it: `dev-app.yml` builds it as `studio.beyonders.initiative.dev` ("Initiative Dev"). See CONTRIBUTING.md.
  - **This key is the project's, not an operator's.** Unlike `SECRET_KEY`, which each deployment owns because it protects that deployment's own data, the update key vouches for code the project publishes to one app that talks to every server; a key held by each server would only prove what the server already sent.
- Edge case the detector can't see: a native-affecting change that lands **only** via `pnpm-lock.yaml` (no `package.json` range change). Release it with **force-native** ticked on **Actions → Release**.
