---
icon: lucide/puzzle
hide:
  - navigation
  - toc
---

# Plug-in API

The routes an installed plug-in may call with its installation's token, read from this release's [`plugin-api.json`](plugin-api.json). A server describes the release it runs at `/api/v1/plugin-platform/docs`. A plug-in is checked against the copy its SDK carries; [the plug-in API contract](../plugins/contracts.md#the-plug-in-api-contract) says how the two meet.

<iframe class="api-reference" src="swagger.html?spec=plugin" title="Plug-in API reference"></iframe>
