---
icon: lucide/webhook
---

# Webhooks

A webhook tells your service when something changes in a community: a task moved, an event was added, a file went in the trash. Initiative posts a short note to your address after each change, and your service reads the details back through the API, where it sees exactly what its key may see.

- **A subscription belongs to the community**, not to whoever made it, and keeps running after that person leaves.
- **The note says what changed, never what it now says**: which item, and which fields.
- **A delivery your service doesn't accept is tried again** for a little under two hours, and later changes wait behind it so everything arrives in order.

There's no webhook screen in the app; subscriptions are made through the API, with a key that isn't read-only. A read-only key can list them.

## Subscribe

The endpoints are under `/api/v1/c/{community_id}/webhooks/subscriptions`:

| Request | Body | Answer |
|---|---|---|
| `POST /` | `target_url` (required), `event_types` (required, at least one), `fields` (optional, at least one if given), `initiative_id` (optional) | `201` with the subscription and `hmac_secret` |
| `GET /` | | Every subscription you can reach |
| `PATCH /{id}` | Any of `target_url`, `event_types`, `fields`, `active` | The subscription |
| `DELETE /{id}` | | `204` |

A subscription reads back as `id`, `community_ref`, `initiative_id`, `created_by_ref`, `target_url`, `event_types`, `fields`, `active`, `dead_letter_count`, `created_at` and `updated_at`. `hmac_secret` (64 characters) is returned once, on create. Lost it? Delete the subscription and make a new one.

`initiative_id` narrows a subscription to one initiative; any member of that initiative, or a community admin, can create, change and remove it, whoever made it. Left out, the subscription covers the community, and only holders of the **Webhooks** admin job see or change it. `PATCH` with `"active": false` pauses deliveries without deleting; `true` resumes them. A community may hold any number of subscriptions.

## Target URL

`https` only, a host name, no `user:password@`, at most 2048 characters. Every address the host resolves to must be public and routable. It's checked on create, on `PATCH`, and again before every delivery, and the connection goes to the address that passed.

## Event types

An event type is `<resource>.created`, `<resource>.updated` or `<resource>.deleted`, for each resource in the table below. Moving something to the trash sends `deleted`, and restoring it sends `created`. Posts send nothing until published, and wiki pages nothing while they're drafts.

Changes to parts of a resource arrive as an `updated` on it: task statuses and types as `projects` with `statuses` or `types`, initiative roles, their permissions and the initiative's tool switches as `initiatives` with `roles`, members as `initiatives` with `members`, poll votes as `posts` with `poll`.

A tool plug-in installed in the community adds the resources its tool keeps, named by their kind (`counter_group.tsjvtcm0s7gv2x.updated`); their fields are the plug-in's declared fields and the ones every tool's rows have. A plug-in can also declare events of its own, named `plugin.<plug-in public id>.<event>`.

`fields` narrows `updated` events to changes in those names; `created` and `deleted` always arrive. A name must belong to one of the subscription's resources:

--8<-- "webhook-fields.md"

## Errors

| Code | Status | When |
|---|---|---|
| `WEBHOOK_INVALID_TARGET_URL` | `400` | Not an `https` URL with a host, carries a user name or password, or the host doesn't resolve |
| `WEBHOOK_PRIVATE_TARGET_URL` | `400` | The host resolves to an address that isn't public |
| `WEBHOOK_UNKNOWN_EVENT_TYPE` | `400` | An event type that doesn't exist |
| `WEBHOOK_UNKNOWN_FIELD` | `400` | A field none of the chosen resources has |
| `WEBHOOK_SUBSCRIPTION_NOT_FOUND` | `404` | No subscription by that id that you can reach |
| `USER_API_KEY_READ_ONLY` | `403` | A write with a read-only key |

A malformed body (an empty `event_types`, say) gets `422`.

## What a delivery holds

A delivery is a `POST` of one JSON envelope for each transaction that touched the subscription:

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

The body is compact JSON (no spaces). `community_ref` and `actor_ref` are names for the community and the person made for this subscription, not account ids; `actor_ref` is `null` for a change the system made. `actor_plugin` is the public id of the plug-in that made the change, if one did. `parents` runs innermost first, and `changed` is empty for `created` and `deleted`. A plug-in's own event carries `event_type`, `initiative_id`, `plugin` and `payload`.

## Check the signature

| Header | Value |
|---|---|
| `Content-Type` | `application/json` |
| `User-Agent` | `initiative-webhooks/1` |
| `X-Initiative-Event-ID` | The envelope's `event_id`, the same on every retry. Skip one you've already handled. |
| `X-Initiative-Timestamp` | Unix seconds when this attempt was signed. |
| `X-Initiative-Signature` | `sha256=` and the lowercase hex HMAC-SHA256 of `<timestamp>.<raw body>`, keyed with `hmac_secret` as UTF-8. |

Check the signature over the body exactly as received, compare in constant time, and turn away a timestamp more than about 5 minutes old:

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

## Retries and order

Only a `2xx` answer counts; redirects aren't followed. Each attempt has 3 seconds to connect, 5 to read and 15 end to end, and at most 1 MiB of the answer is read.

After a failure the waits are 5 seconds, 30 seconds, 2 minutes, 10 minutes, 30 minutes and 1 hour. The seventh failed attempt sets the batch aside for good, adds it to `dead_letter_count`, and lets the deliveries behind it through. Nothing switches the subscription off or notifies anybody, so a `dead_letter_count` above zero means the receiving end wants a look.

Per subscription, transactions go out oldest first, up to 50 a pass, and a failing one holds back the rest until it's delivered or set aside. Changes are kept for 7 days, which also bounds what `dead_letter_count` can see.
