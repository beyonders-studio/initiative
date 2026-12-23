---
icon: lucide/terminal
---

# Using the API

Base URL: `https://<server>/api/v1`. A request runs as the key's owner, under the same access checks as the app.

## Authentication

```http
Authorization: Bearer ppk_…
```

Keys are created under **My Settings › Security › API keys** ([help](https://beyonders-studio.github.io/initiative/en/account/api-keys-and-integrations/)). A key cannot create or delete keys.

| Key option | Effect |
|---|---|
| Read-only | `GET`, `HEAD`, `OPTIONS` only |
| Community access | One community; others return `403` |
| Expiration | Rejected after this time |

| Status | `code` | Cause |
|---|---|---|
| `401` | `NOT_AUTHENTICATED` | No credential |
| `401` | `COULD_NOT_VALIDATE_CREDENTIALS` | Unknown, expired or disabled key |
| `403` | `USER_API_KEY_READ_ONLY` | Write with a read-only key |
| `403` | `USER_API_KEY_RESOURCE_ONLY` | Single-resource key (calendar feed) used elsewhere |
| `403` | `COMMUNITY_ACCESS_DENIED` | Key limited to another community, or owner not a member |
| `403` | `COMMUNITY_API_KEYS_REFUSED` | Community disabled API access for the owner |

Keys also fail while the owner is suspended or lacks a second factor the server requires ([all cases](https://beyonders-studio.github.io/initiative/en/account/api-keys-and-integrations/#why-a-key-says-disabled)).

## Paths

| Path | Scope |
|---|---|
| `/communities` | Communities the owner belongs to, with `id` |
| `/c/{community_id}/…` | That community's content |
| `/me/…` | The owner's items across communities |

Content in an initiative the owner cannot access returns `404`.

## Lists

A list is always in `items`. One that comes in pages also says which page it is:

```json
{"items": [], "total_count": 57, "page": 2, "page_size": 20, "has_next": true, "has_prev": true}
```

| Query | |
|---|---|
| `page`, `page_size` | Pages count from 1. Default and maximum size vary by route, usually 20 and 100 |
| `sort` | Field names separated by commas, first to last; `-` for descending: `due_date,-priority` |
| `conditions` | JSON array of conditions. Every one has to match |

```json
[
  {"field": "due_date", "op": "lt", "value": {"relative": 7}},
  {"logic": "or", "conditions": [
    {"field": "priority", "op": "in_", "value": ["high", "urgent"]},
    {"field": "property_values", "op": "eq", "value": {"property_id": 12, "value": "blocked"}}
  ]}
]
```

| `op` | Matches |
|---|---|
| `eq`, `lt`, `lte`, `gt`, `gte` | Compared with `value` |
| `in_` | One of the list in `value` |
| `ilike` | Text holding `value`, in any case |
| `is_null` | Empty when `value` is `true`, not empty when `false` |

`"negate": true` turns a condition or a group around. `{"relative": 7}` is a date, in whole days from now. `GET /c/{community_id}/fields/{dataset}` lists the fields a list takes, and an unknown field or sort is a `400`. Each list's own parameters are in the [reference](../reference/rest-api.md).

## Writes

| Method | |
|---|---|
| `POST` | Makes something (`201`), or runs an action (`200`) |
| `PATCH` | Changes what the body names and keeps the rest |
| `PUT` | Replaces the whole thing |

No path ends in a slash.

## Errors

`application/problem+json`. Read `code`; `detail` is for people. Fields and all codes: [Errors](../reference/errors.md).

```json
{"title": "Forbidden", "status": 403, "detail": "This API key is read-only and can't make changes.", "code": "USER_API_KEY_READ_ONLY"}
```

## Rate limits

| | |
|---|---|
| Default | 100/minute, set by `RATE_LIMIT_DEFAULT` |
| Counted by | Client address, for API-key requests |
| Calendar feed | 30/minute |
| Exceeded | `429`, `RATE_LIMITED`; `Retry-After` has the seconds to wait |

Some other routes set their own limits.

## Versioning

- Prefix `/api/v1`.
- `GET /version` returns `{"version": "0.80.2"}`, no auth.
- Each [GitHub release](https://github.com/beyonders-studio/initiative/releases) attaches `openapi.json` and `initiative-plugin-api.json`.
- `operationId` is the handler name (`list_projects`).
- Every change is diffed against the last release's spec. Intentional breaks are listed in [`api-breaking-changes.md`](https://github.com/beyonders-studio/initiative/blob/dev/backend/api-breaking-changes.md) until they ship.
