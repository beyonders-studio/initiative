---
icon: lucide/bot
---

# MCP

Initiative is a Model Context Protocol server, so an AI assistant can list your projects or add a task with one of your API keys. Each tool call is an in-process request to the API route it's named after, with your key forwarded, so the route's own checks apply and the assistant reaches what you could reach.

## Turn it on

The server mounts MCP only when `ENABLE_MCP=true` (default `false`), which is the [operator's call](https://beyonders-studio.github.io/initiative/en/running-a-server/configuration/). The endpoint is `<APP_URL>/api/v1/mcp/` (`/api/v1/mcp` works too, without a redirect), over streamable HTTP. With MCP off, the path answers like any other unknown API path.

## Connect a client

Send `Authorization: Bearer <ppk_ key>` on every request; there is no OAuth flow. A tool call without a key gets `401`. With Claude Code, for example:

```bash
claude mcp add --transport http initiative \
  https://initiative.example.com/api/v1/mcp/ \
  --header "Authorization: Bearer ppk_your_key_here"
```

A read-only key limited to one community suits most assistants. [Using the API](index.md#authenticate-with-an-api-key) has what each limit on a key does.

## Tools

Every tool is listed whatever the key. A read-only key may call the reads, and its write calls are refused with `403 USER_API_KEY_READ_ONLY`. Tools carry no `readOnlyHint` or `destructiveHint` annotations, so confirming writes is the client's job. Each is filed under its route's tag, as in the [API reference](../reference/rest-api.md).

--8<-- "mcp-tools.md"

Lists page at 20 items by default, 50 at most. `list_my_tasks` with no `conditions` returns open tasks only.
