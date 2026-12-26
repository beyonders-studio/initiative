---
icon: lucide/circle-alert
---

# Errors

A refused request answers `application/problem+json`, the body [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457.html) defines. The OAuth endpoints answer RFC 6749's `error` and `error_description` instead.

```json
{
  "type": "https://beyonders-studio.github.io/initiative/developers/reference/errors/#NOT_FOUND",
  "title": "Not Found",
  "status": 404,
  "detail": "Project not found",
  "code": "NOT_FOUND",
  "params": {"kind": "project"}
}
```

| Field | |
|---|---|
| `type` | Link to the code in the table below. Absent without a code |
| `title` | The status in words |
| `status` | The HTTP status |
| `detail` | What happened, in English. The wording may change |
| `code` | What happened, for programs. Absent on a few, such as a path that doesn't exist |
| `params` | The values `detail` was filled in with |
| `errors` | On `422`, each field at fault |

An error may add fields of its own. Each route in the API reference lists the codes it can answer, by status. A code answers with the same status on every route, except `MARKETPLACE_REGISTRY_METADATA_REJECTED`: `422` for an uploaded bundle, `502` for a fetched one.

## Invalid requests

`422`, `REQUEST_INVALID` unless a field has a code of its own:

```json
{
  "code": "REQUEST_INVALID",
  "errors": [
    {"detail": "Field required", "pointer": "#/title"},
    {"detail": "Input should be greater than or equal to 1", "parameter": "page"}
  ]
}
```

| Field | |
|---|---|
| `detail` | What is wrong |
| `pointer` | The field in the body, as a JSON pointer |
| `parameter` | The query parameter, path parameter or header |
| `code` | A code, where there is one |

## Codes

--8<-- "errors.md"
