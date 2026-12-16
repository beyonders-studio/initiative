---
icon: lucide/webhook
---

# Webhooks

Initiative `POST`s a signed notice to your URL after each transaction. A notice names what changed, never the new values; read current state through the API.

## Subscriptions

`/api/v1/c/{community_id}/webhooks/subscriptions`. API only; writes need a key that is not read-only.

| Request | Body | Response |
|---|---|---|
| `POST` | `target_url`\*, `event_types`\* (≥ 1), `fields` (≥ 1 if set), `initiative_id` | `201`, subscription + `hmac_secret` |
| `GET` | | `items`: subscriptions the caller can reach |
| `PATCH …/{id}` | Any of `target_url`, `event_types`, `fields`, `active` | Subscription |
| `DELETE …/{id}` | | `204` |

Subscription fields: `id`, `community_ref`, `initiative_id`, `created_by_ref`, `target_url`, `event_types`, `fields`, `active`, `dead_letter_count`, `created_at`, `updated_at`. `hmac_secret` (64 chars) is returned on create only.

| Scope | Managed by |
|---|---|
| `initiative_id` set | Members of that initiative, community admins |
| `initiative_id` omitted | Holders of the **Webhooks** admin job |

- `"active": false` pauses; `true` resumes.
- Owned by the community; outlives its creator's membership.
- No limit per community.

## Target URL

- `https`, host name, no userinfo, ≤ 2048 chars.
- Every resolved address must be public. Checked on create, `PATCH` and each delivery; the connection uses the checked address.

## Events

`<resource>.created`, `<resource>.updated`, `<resource>.deleted`.

- Trash: `deleted`. Restore: `created`.
- Posts: nothing until published. Wiki pages: nothing while draft.
- Tool plug-in rows: `<kind>.<action>`, e.g. `counter_group.tsjvtcm0s7gv2x.updated`. Fields: the plug-in's declared fields plus those every row has.
- Plug-in events: `plugin.<public id>.<event>`.

| Change | Event | `changed` |
|---|---|---|
| Task statuses, types | `projects.updated` | `statuses`, `types` |
| Initiative roles, permissions, tool switches | `initiatives.updated` | `roles` |
| Initiative members | `initiatives.updated` | `members`, plus `member_added` or `member_removed` when someone joins or leaves |
| Community members | `communities.updated` | `members`, plus `member_added` or `member_removed`. Members only: a guest arriving or leaving sends nothing, and a guest made a member is `member_added` |
| Poll votes | `posts.updated` | `poll` |

`fields` filters `updated` events to those names; `created` and `deleted` always arrive. Valid names:

--8<-- "webhook-fields.md"

## Errors

| Code | Status | Cause |
|---|---|---|
| `WEBHOOK_INVALID_TARGET_URL` | `400` | Not `https` with a host, has userinfo, or does not resolve |
| `WEBHOOK_PRIVATE_TARGET_URL` | `400` | Resolves to a non-public address |
| `WEBHOOK_UNKNOWN_EVENT_TYPE` | `400` | Unknown event type |
| `WEBHOOK_UNKNOWN_FIELD` | `400` | Field on none of the chosen resources |
| `WEBHOOK_SUBSCRIPTION_NOT_FOUND` | `404` | No reachable subscription with that id |
| `USER_API_KEY_READ_ONLY` | `403` | Write with a read-only key |

Malformed body: `422`.

## Delivery

One compact-JSON envelope per transaction:

```json
{
  "event_id": "5f0c3c1e-8a7b-5f43-9a0e-2a8f6d1b9c41",
  "subscription_id": 4,
  "community_ref": "…",
  "actor_ref": "…",
  "actor_plugin": null,
  "occurred_at": "2026-10-16T09:12:44.120931+00:00",
  "changes": [
    {
      "event_type": "tasks.updated",
      "initiative_id": 2,
      "resource": {"type": "tasks", "id": 381},
      "parents": [{"type": "projects", "id": 17}],
      "action": "updated",
      "changed": ["task_status_id", "tags"]
    }
  ]
}
```

| Field | |
|---|---|
| `community_ref`, `actor_ref` | Per-subscription pseudonyms, not ids. `actor_ref` is `null` for system changes |
| `actor_plugin` | Public id of the acting plug-in, or `null` |
| `parents` | Innermost first |
| `changed` | Empty for `created`, `deleted` |
| `resource` | A community's own change names it by `community_ref`: `{"type": "communities", "id": "<community_ref>"}`, with `initiative_id` `null` |
| `person_ref` | On a members change, the member it is about, as a per-subscription pseudonym. Only for a plug-in holding `members:read` |

A plug-in event's change carries `event_type`, `initiative_id`, `plugin`, `payload`.

## Headers

| Header | Value |
|---|---|
| `Content-Type` | `application/json` |
| `User-Agent` | `initiative-webhooks/1` |
| `X-Initiative-Event-ID` | `event_id`; same on retries, use for dedup |
| `X-Initiative-Timestamp` | Unix seconds at signing |
| `X-Initiative-Signature` | `sha256=` + hex HMAC-SHA256 of `<timestamp>.<raw body>`, key `hmac_secret` (UTF-8) |

Verify against the raw body, compare in constant time, reject timestamps older than 300 s:

```python
import hashlib
import hmac
import time

def verify(secret: str, timestamp: str, signature: str, body: bytes) -> bool:
    if abs(time.time() - int(timestamp)) > 300:
        return False
    mac = hmac.new(secret.encode("utf-8"), digestmod=hashlib.sha256)
    mac.update(timestamp.encode("utf-8") + b"." + body)
    return hmac.compare_digest("sha256=" + mac.hexdigest(), signature)
```

## Retries

| | |
|---|---|
| Success | `2xx`; redirects not followed |
| Timeouts | Connect 3 s, read 5 s, total 15 s |
| Response read | ≤ 1 MiB |
| Backoff | 5 s, 30 s, 2 min, 10 min, 30 min, 1 h |
| 7th failure | Batch dead-lettered, `dead_letter_count` + 1, queue resumes |
| Order | Per subscription, oldest first, ≤ 50 per pass; a failing batch blocks later ones |
| Retention | 7 days. `dead_letter_count` counts dead-lettered batches still retained, not all-time failures |

Subscriptions are never disabled automatically, and failures send no alert.
