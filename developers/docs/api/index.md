---
icon: lucide/terminal
---

# Using the API

The web, phone and desktop apps are clients of this API, so most things a person does in a community, a script can do as that person. It sees what they see and changes what they may change, which is a comfort the first time it runs unattended at three in the morning.

Every server is its own. There is no central host: a request goes to the server the community is on, at its own address.

```text
https://initiative.example.com/api/v1
```

## Authenticate with an API key

Make a key under **My Settings › Security › API keys**. [API keys & integrations](https://beyonders-studio.github.io/initiative/en/account/api-keys-and-integrations/) in the help center walks through it. Send the key on every request:

```bash
curl https://initiative.example.com/api/v1/communities/ \
  -H "Authorization: Bearer ppk_your_key_here"
```

A key acts as the person who made it, within the limits they set on it:

| Set when it's made | What it does |
|---|---|
| **Read-only** | Only `GET`, `HEAD` and `OPTIONS` are accepted |
| **Community access** | Only that community answers; every other one refuses |
| **Expiration** | The key stops working at that time |

Keys are made and deleted from a signed-in browser or app, never with another key.

| Status | `detail` | When |
|---|---|---|
| `401` | `NOT_AUTHENTICATED` | No key was sent |
| `401` | `COULD_NOT_VALIDATE_CREDENTIALS` | The key is unknown, expired or disabled |
| `403` | `USER_API_KEY_READ_ONLY` | A read-only key sent a write |
| `403` | `USER_API_KEY_RESOURCE_ONLY` | A key made for one thing, like a calendar's subscription link, was used for another |
| `403` | `COMMUNITY_ACCESS_DENIED` | The key is limited to another community, or its owner isn't in this one |
| `403` | `COMMUNITY_API_KEYS_REFUSED` | The community has switched off API access for the key's owner |

A key also stops working while its owner's account is suspended, or while the server asks for a second factor its owner hasn't set up. The help center lists [every case](https://beyonders-studio.github.io/initiative/en/account/api-keys-and-integrations/#why-a-key-says-disabled).

## Address a community

A community's content lives under its id:

| Path | What's there |
|---|---|
| `/api/v1/communities/` | The communities the key's owner is in, each with its `id` |
| `/api/v1/c/{community_id}/…` | That community's initiatives, projects, tasks, files and everything else in it |
| `/api/v1/me/…` | The owner's own things across communities, like `/api/v1/me/tasks` |

Content in an initiative the key's owner isn't in answers `404`, exactly as if it didn't exist.

## Lists come in pages

A list takes `page` (from 1) and `page_size`, and answers with the page beside the items:

```json
{
  "items": [],
  "total_count": 57,
  "page": 2,
  "page_size": 20,
  "has_next": true,
  "has_prev": true
}
```

Each list sets its own default and largest `page_size`; 20 and 100 are the usual pair. The [API reference](../reference/rest-api.md) gives each one.

## Errors

A refusal's `detail` is a code, not a sentence, so match on the code:

```json
{ "detail": "USER_API_KEY_READ_ONLY" }
```

The codes are listed in [`backend/app/core/messages.py`](https://github.com/beyonders-studio/initiative/blob/main/backend/app/core/messages.py). A body the route can't accept answers `422`, with `detail` listing each problem's `loc`, `msg` and `type`.

## Rate limits

A server allows 100 requests a minute by default, and its operator can change that (`RATE_LIMIT_DEFAULT`). Requests made with an API key are counted against the address they come from. A few routes have tighter limits of their own; a calendar feed allows 30 a minute. Past the limit, the answer is `429`:

```json
{ "error": "Rate limit exceeded: 100 per 1 minute" }
```

## Versions

Every route is under `/api/v1`. `GET /api/v1/version` answers the release a server runs, with no key:

```json
{ "version": "0.80.2" }
```

Each [release on GitHub](https://github.com/beyonders-studio/initiative/releases) carries its `openapi.json`. An operation is named after the route's handler (`list_projects`, `create_task`), so a client generated from it gets readable names.

Every change to the API is checked against the last release's `openapi.json`. A change that would break a client written for that release is made only on purpose, and listed in [`backend/api-breaking-changes.md`](https://github.com/beyonders-studio/initiative/blob/dev/backend/api-breaking-changes.md) until the release carrying it ships, so that file is where to watch for what the next release breaks.
