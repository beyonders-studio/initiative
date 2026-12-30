---
icon: lucide/scale
---

# Data & compliance

What Initiative keeps, where it lives, what leaves the server, and how people export or erase it. It's the same software whoever runs it. For the server we run, see [Initiative Cloud](initiative-cloud.md).

## Who owns what

- **A community's content belongs to the community.** Its admins decide who may see what, what gets exported, and what gets deleted.
- **Your account is yours**, across every community you're in, and yours to take with you or delete.
- **Your messages belong to the people in the conversation**, and to nobody else. See [Private messages](private-messages.md).

## Where your data lives

In the server's PostgreSQL database and its file storage, which is a local disk or an S3-compatible store. Whoever runs the server chooses where those are. [Encryption](how-your-data-is-kept-separate.md#encryption) lists what's encrypted there.

## What is kept in your browser

### Essential

| What | Where | Why |
|---|---|---|
| Your sign-in session | A cookie, `session_token`, the page's own scripts can't read. It lasts 15 minutes by default and is renewed while you use the app. | Keeps you signed in between page loads. |
| A renewal token | A cookie, `refresh_token`, sent only to the sign-in routes. It lasts 30 days without use by default. | Renews your session without asking you to sign in again. |
| A single sign-on in progress | Two cookies, `oidc_flow` and `oidc_next`, that last 10 minutes. | Finishes a sign-in through a provider. |
| Your preferences, open tabs, unsent drafts and answer to the cookie question | Local storage | So a reload doesn't lose them. |
| Your direct messages and their keys | The browser's database (IndexedDB) | The only copy of your conversations on this device. |
| Content you've read, in the phone and desktop apps | The app's own database | So the app has something to show with no signal. Kept for a day, and erased when you sign out. |

Signing out clears the session cookies and, in a browser, your messages. Clearing the browser's site data clears the rest.

### Optional

There's one optional category, **Analytics**: which pages get used, the errors people run into and how fast pages load, with the browser and device, grouped by a random ID for each visit and never by account. It runs only when the server has [set up browser measurement](../running-a-server/configuration.md#measuring-the-app-in-the-browser), asks visitors the cookie question, and you said yes.

The question is off until a platform owner turns on **Ask arriving visitors about cookies**, under **Platform Settings → Branding**. **Reject optional** and **Accept all** sit side by side at the same size.

To change your answer, select **Cookies** in the landing page's footer, or go to **My Settings → Privacy** and select **Change** under **Cookies**. Once you're signed in, your answer is saved to your account and reaches your other browsers: the categories you allowed, the date, and which version of the question you answered.

A server that collects metrics (`METRICS_TOKEN`) also counts page opens by route pattern, such as `/c/$communityId/…`. That count keeps nothing in the browser and doesn't record who opened the page.

### Other sites a page contacts

| What | From | When |
|---|---|---|
| A sign-up spam check | hCaptcha, Cloudflare Turnstile or Google reCAPTCHA, whichever the server set up | On the forms that create an account or email a sign-in code. The vendor's script sets a cookie of its own. |
| The spell-check dictionary | `cdn.jsdelivr.net` | When you use spell-check in the editor. |
| Help search | The Initiative help center | When you search the help. |
| Whiteboard fonts | `esm.sh` | When a whiteboard opens. |
| An embedded video, design or document | The site it comes from, which may set cookies of its own | Where somebody embedded one. |
| The API reference page | `cdn.jsdelivr.net` | When somebody opens `/api/v1/docs`. |

A proxy or CDN in front of your server may add cookies of its own, which are yours to document.

## What Initiative keeps about use

Both records are kept inside the community's own schema.

| What | Kept for | Used for |
|---|---|---|
| **Personal items.** For each person and item: their latest open (when, and whether it came from search or the activity feed), bookmark, subscription, task reminder, and a project's place in their list. | Opens last 7 days, or as long as a project, file or other tool is among the person's recent items. The rest lasts until they remove it. All of it goes when the item is purged, or when the person leaves the community or their account is erased. | Recent tabs, bookmarks, notifications and the order of their own lists. Each person sees only their own. |
| **Engagement levels.** A rough level for each item that at least three people opened or changed in the last 7 days. No person and no count. | Worked out again every hour. | Ordering search, the command palette and pickers. Shown to nobody. |

Anyone can leave their own activity out with **Count my activity toward search ranking**, under **My Settings → Privacy**. A community or a whole server can turn levels off. See [Ranking search by engagement](community-security.md#ranking-search-by-engagement).

## What leaves the server

| What | Where it goes | What it carries |
|---|---|---|
| An AI feature someone uses | The AI provider the community or server set up | What they asked it about. |
| Email notifications | The server's email provider | The notification's text, which names the person and the item unless [notification details are hidden](community-security.md#what-notifications-carry). |
| Push notifications | Apple or Google, through the project's [push relay](../running-a-server/push-notifications.md), except Android pushes on a server with its own Firebase project | The notification's title and text, as above. |
| Webhooks | Addresses a community set up | Which item changed and the names of the fields that changed, by ID. No content. |
| Plug-in services | The plug-in's vendor | What the community allowed the plug-in to reach when it added it. See [Plug-ins & marketplace](../guides/plugins-and-marketplace.md). |
| Feedback | The Initiative team, unless whoever runs the server turned it off | What a person writes and chooses to send. |

The server also makes these requests, which carry none of your content:

- **The password breach check** sends the first 5 characters of a new password's SHA-1 hash.
- **The plug-in registry** is checked every 15 minutes for the signed list of plug-ins.
- **The update check** asks GitHub for the latest release, at most every 6 hours.
- **Sign-in providers and the spam check** confirm a sign-in or sign-up they took part in.

Whoever runs the server can turn the first two off. See [Configuration](../running-a-server/configuration.md).

### AI

Nothing goes to an AI provider until somebody uses an AI feature, and a community can turn AI off. The Initiative project never trains on your content. See [AI features](../account/ai-features.md).

## Your data rights

Exporting and erasing cover the two requests privacy laws ask for most often: a copy of the data held about somebody, and erasing it.

### Getting your data out

- **One item**, such as a project, file, wiki or calendar: **Send to…** › **Export as…** on its page, or its settings' **Advanced** tab, for whoever can delete it. An initiative can [block exports](../guides/initiatives.md#keep-an-initiatives-content-inside-it).
- **A whole initiative**, from its settings.
- **A whole community**, with **Export this community**, for its superadmin, once every 48 hours unless the server changes that.
- **The audit log's entries about a community**, with [**Export the audit log**](../guides/running-a-community.md#export-the-audit-log), for its superadmins, where the server offers it.
- **A member list**, with **Export all as CSV** in **Users**, for community admins.

Each export holds what the person exporting can see.

### Removing data

| What | What happens | When it's gone |
|---|---|---|
| Something in a community | It goes to the community's **Trash**, and can be restored from there. | After 90 days, unless community admins chose 1 to 3,650 days, or never. |
| Earlier versions of an item | They stay in its history, readable only to people who can edit it. | After 90 days by default, from 1 to 3,650, or at once when the item is purged from the trash. |
| Your account, **deactivated** | You can't sign in and you leave every community. Your name, email and content stay. | Never. Whoever runs the server can reactivate it. |
| Your account, **deleted** | It's hidden from everybody at once. Signing back in cancels the deletion. | After the server's window, 30 days by default. Your name, email and picture are erased. What you wrote stays, shown as a deleted user. |
| A community | It disappears at once. A platform operator can restore it. | After the server's window, 90 days by default. A hold, or a plug-in still erasing what it has, can delay it. |

Whoever runs the server sets both windows, and can set either to never (see [Configuration](../running-a-server/configuration.md#how-long-deleted-things-are-kept)). A platform operator or owner can also delete an account for good at once. History the platform has put on hold is kept until the hold ends.

**Plug-ins** know a community and its members only by random names, different for each plug-in, never by account or email. Those names are forgotten when the community removes the plug-in and erases its data, when the community is destroyed, and when the person's account is erased.

### Accountability

Initiative writes an audit entry for anything that changes who can reach what, how the server is configured, or where data goes. Each is one JSON line on the server's standard output, under the `audit` logger, kept for as long as the server keeps its logs.

Entries name accounts and communities by ID, never by name or email address, and never contain a password, a key or what somebody wrote. Those about signing in and privileged access also carry the network address and the browser or app.

| Recorded | Such as |
|---|---|
| Signing in | Sign-ins and failed attempts, password, two-factor and passkey changes, account locks, sessions ended |
| Privileged access | Each access grant: who, which community, the level and the case it's for. Every request made under it. |
| Membership and roles | Joining and leaving, role changes, guests, invitations, and every change to how an item is shared |
| Moderation | Platform role changes, suspensions, held content, removals, reports and the evidence opened on them |
| Configuration | Sign-in, security, email, storage and AI settings, plug-ins and what they were allowed, and rotating the secret key |
| Accounts and data | Created, deactivated, deleted, restored or exported accounts, communities and initiatives. Purges from the trash, signatures, API keys, webhooks, and each time content goes to an AI provider. |

A community's superadmins can [export the entries about it](../guides/running-a-community.md#export-the-audit-log) where the server offers that. Entries kept for platform safety or legal reasons aren't in the export.

Access for a support case is always emailed to the community's superadmins when it starts. For a security or moderation case, they may be told later or not at all.

### Age

While **Check members' age** is on, every account gives its date of birth once. The minimum for an account is 13 in most countries and up to 16 where local law says so, and an existing account that answers below it is closed and scheduled for erasure. Joining a listed community and sending direct messages take being 16. A plug-in can set its own minimum.

The date is encrypted, read only to check an age limit, never sent back in any response, and never logged. The country comes from the connection and isn't stored. See [Asking members their age](../running-a-server/configuration.md#asking-members-their-age).

## What could be handed over

If somebody with legal authority asks whoever runs a server for its data, this is what exists:

| Asked for | What exists |
|---|---|
| Projects, tasks, files and other community content | All of it, readable by whoever runs the server. |
| The content of direct messages | Only encrypted text still waiting to be collected, with no key to read it. |
| Who messages whom | Each conversation's members, when it started, and when each member joined and accepted it. Each device and when it last collected messages. The sender and count of unread message alerts. |
| Account details | Handle, email addresses, when the account was created and last active, and its settings. Sessions, with the network address, browser or app, and device name, until 30 days after each ends. Linked sign-in accounts, passkeys and devices registered for notifications. |
| The audit log | Wherever the server keeps its logs. |

A self-hosted server's data is between whoever runs it and whoever is asking.

## Compliance

A certification belongs to an organization and how it works, so software can't hold one.

| What | Who answers for it |
|---|---|
| Data protection law, such as the GDPR or the CCPA | The organization using Initiative, with the export and removal tools above. |
| Certifications, such as SOC 2 or ISO 27001 | Whoever runs the server. |
| Health information under HIPAA | Both. For Cloud, see [Health information and HIPAA](initiative-cloud.md#health-information-and-hipaa). |
| Backups, recovery, monitoring and updates | Whoever runs the server. See the [server guide](../running-a-server/index.md). |

!!! warning "No legal advice"
    This page describes what the software does, not a legal guarantee. For regulated data, review your obligations with a qualified professional.

## A checklist for whoever runs the server

- [ ] Serve Initiative over **HTTPS**, and set `APP_URL` to its `https` address.
- [ ] Set a **strong, unique `SECRET_KEY`**, and back it up. The encrypted fields, and stored files under `STORAGE_ENCRYPTION=local`, can't be read without it.
- [ ] Take **regular, tested backups** of the database and uploaded files.
- [ ] Run the **latest release**, which is the one that gets security fixes.
- [ ] Set **Keep accounts for (days)**, **Keep communities for (days)** and **Keep history for (days)** to match your retention policy.
- [ ] Prefer **single sign-on**, so accounts are managed in one place.
- [ ] Send the server's logs somewhere that keeps the audit entries as long as you need them.
- [ ] Review who holds the **operator** and **owner** platform roles and each community's admin and superadmin seats.
