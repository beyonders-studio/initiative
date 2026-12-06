---
icon: lucide/bot
---

# MCP

Streamable HTTP. Each tool call is an in-process request to the matching API route with the caller's credential; the route's auth and row-level security apply.

| | |
|---|---|
| Enable | `ENABLE_MCP=true` (default `false`), [server config](https://beyonders-studio.github.io/initiative/en/running-a-server/configuration/) |
| Endpoint | `<APP_URL>/api/v1/mcp/`, or `/api/v1/mcp` without redirect |
| Auth | OAuth 2.1, or `Authorization: Bearer ppk_…` |
| Missing or refused credential | `401`, `WWW-Authenticate: Bearer resource_metadata="<APP_URL>/.well-known/oauth-protected-resource/api/v1/mcp"` (`error="invalid_token"` when refused) |
| Disabled | Unknown-path response |
| Lists | `page_size` default 20, max 50 |

```bash
claude mcp add --transport http initiative https://initiative.example.com/api/v1/mcp
```

## OAuth

| | |
|---|---|
| Resource metadata (RFC 9728) | `/.well-known/oauth-protected-resource/api/v1/mcp` |
| Server metadata (RFC 8414) | `/.well-known/oauth-authorization-server`, same document as `/.well-known/openid-configuration` |
| Registration (RFC 7591) | `POST /api/v1/oauth/register`. Public clients only: `token_endpoint_auth_method` `none`, grants `authorization_code` and `refresh_token`. `redirect_uris`: up to 8, each `https`, or `http` on `127.0.0.1`, `::1` or `localhost` (any port at authorization). Nothing stored; the `client_id` is the sealed registration. |
| Authorize | `GET /oauth/authorize`, PKCE `S256` required. `resource`, when sent, must be the MCP endpoint. `scope` ignored. |
| Token | `POST /api/v1/plugin-platform/oauth/token`, form-encoded, no client authentication. Code lifetime 1 minute, single use. |
| Refresh | Rotating; a spent refresh token ends the sign-in. |
| Revocation (RFC 7009) | `POST /api/v1/oauth/revoke` with `token` (refresh or access) and `client_id`. Always `200`. |

A sign-in reaches every community the person is in, with a full-access key's reach: a community that turns off the person's API access refuses it, and it never reaches account settings, sockets or feeds. It is listed under **AI assistants** in the person's signed-in sessions, where it can be signed out. It lasts as long as an app's sign-in, and never past the end the browser's sign-in that allowed it has.

## API key

```bash
claude mcp add --transport http initiative \
  https://initiative.example.com/api/v1/mcp/ \
  --header "Authorization: Bearer ppk_your_key_here"
```

## Tools

- All tools are listed for every caller. A read-only key may call reads; writes return `403 USER_API_KEY_READ_ONLY`.
- `title` and `annotations` from the route: `readOnlyHint` on `GET`; `destructiveHint` on `PATCH` and on `…/move` and `…/step` actions; `openWorldHint` `false`.
- Tool name is the route's `operationId`, grouped by OpenAPI tag.
- `list_my_tasks` without `conditions` returns open tasks.

--8<-- "mcp-tools.md"
