---
icon: lucide/bot
---

# MCP

Streamable HTTP. Each tool call is an in-process request to the matching API route with the caller's key; the route's auth and row-level security apply.

| | |
|---|---|
| Enable | `ENABLE_MCP=true` (default `false`), [server config](https://beyonders-studio.github.io/initiative/en/running-a-server/configuration/) |
| Endpoint | `<APP_URL>/api/v1/mcp/`, or `/api/v1/mcp` without redirect |
| Auth | `Authorization: Bearer ppk_…`; no OAuth. Missing key: `401` |
| Disabled | Unknown-path response |
| Lists | `page_size` default 20, max 50 |

```bash
claude mcp add --transport http initiative \
  https://initiative.example.com/api/v1/mcp/ \
  --header "Authorization: Bearer ppk_your_key_here"
```

## Tools

- All tools are listed for every key. Read-only keys may call reads; writes return `403 USER_API_KEY_READ_ONLY`.
- `title` and `annotations` from the route: `readOnlyHint` on `GET`; `destructiveHint` on `PATCH` and on `…/move` and `…/step` actions; `openWorldHint` `false`.
- Tool name is the route's `operationId`, grouped by OpenAPI tag.
- `list_my_tasks` without `conditions` returns open tasks.

--8<-- "mcp-tools.md"
