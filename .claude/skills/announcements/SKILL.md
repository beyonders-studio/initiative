---
name: announcements
description: Decide whether a change deserves an announcement (the dialog shown to people who did not ask for it) and add a built-in one to backend/app/core/builtin_announcements.py — the bar for interrupting people, authored vs compiled-in, the conditions that narrow the audience, and seeing one locally. Use when adding or changing a built-in announcement, or when asked whether a change should be announced.
---

# Announcements

The changelog is the record; an **announcement** is the interruption. It is a
dialog in front of somebody who did not ask for it, so the bar is "they have to
act, or they will be confused" — a breaking change, a setting that moved, a
feature nobody would find. Everything else belongs in the changelog only.

Two sources, one surface:

- **Authored** — written by an operator under Operator dashboard › Announcements
  (`announcements.manage`, operator and above). Use these for anything specific
  to one deployment ("we are upgrading on Sunday").
- **Compiled in** — declared in
  [`backend/app/core/builtin_announcements.py`](../../../backend/app/core/builtin_announcements.py)
  and shipped with the release. Use these when *every* deployment needs to hear
  it and no operator would know to type it.

**Adding a built-in.** One entry in `BUILTIN_ANNOUNCEMENTS`, and nothing else.
The module's docstring has an example and the rules for its slug (permanent:
dismissals are recorded against it) and its pictures (static files in
`frontend/public/announcement-images/`, with alt text; `builtin_announcements_test`
checks both).

- `published_at` must be **at or before the release date**, or nobody sees it:
  a future date reads as scheduled.

**Choosing conditions.** Every one of these narrows the audience; the default
is "everybody, immediately", which is usually wrong for a notice worth shipping.

| Field | Use it when |
|---|---|
| `audience_accounts` | The notice is about a transition. `existing` for a change people lived through; `new` for an onboarding tip; `everyone` (default) for news that stands on its own. |
| `only_upgrading_from_below` | Built-ins only. Names the release the notice is about, so a fresh install — which was never on the old behaviour — is not told. Read from the deployment's recorded previous version. |
| `min_platform_role` | The thing that changed is behind a platform rung. (A capability would be more precise; that is not built yet.) |
| `guild_admins_only` | Only people who administer a community can act on it. |
| `trigger_route` | It explains a screen. The notice waits for a matching path (`*` one segment, `**` the rest) instead of queueing at sign-in. |
| `dismissals_required` | Missing it would cost somebody real work. Two or three, never more; it comes back until acknowledged that many times. |
| `expires_at` | It stops being true on a date. An end date retires it from the queue, and its bell line no longer opens it. |

**Announcement text is not translated.** Sections are markdown written once and
shown as-is — only the dialog's own chrome goes through i18n. Write in English
and keep it short.

**Seeing one locally.** The registry is read at import, so a new entry needs the
backend to reload. It then has to survive its own conditions: a built-in with
`only_upgrading_from_below` shows nothing on a dev database that has only ever
run one version, and one for `existing` accounts shows nothing to an account
created after its `published_at`.
