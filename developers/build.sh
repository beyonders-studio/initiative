#!/usr/bin/env bash
# Builds the developer site into developers/site, or previews it.
#
#   developers/build.sh            # build
#   developers/build.sh serve      # preview at http://127.0.0.1:8081
#
# Two things on it come from elsewhere, and are fetched first:
#
#   plugins/      the SDK's docs/ at the release this build serves
#                 (backend/vendor/plugin-kit/KIT_REVISION). SDK_DOCS=<a docs
#                 folder> previews an SDK checkout's pages instead.
#   reference/    openapi.json and plugin-api.json, exported from this
#                 checkout's backend (backend/scripts/export_openapi.py),
#                 and from the same script the MCP server's tools, the
#                 webhook fields and the error codes, which the pages
#                 include from generated/.
#
# Needs zensical (see maintaining-these-docs.md), git, and uv with the
# backend's dependencies.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
site="$root/developers"

rm -rf "$site/docs/plugins"
if [[ -n "${SDK_DOCS:-}" ]]; then
  cp -R "$SDK_DOCS" "$site/docs/plugins"
else
  ref="$(cat "$root/backend/vendor/plugin-kit/KIT_REVISION")"
  sdk="$(mktemp -d)"
  trap 'rm -rf "$sdk"' EXIT
  git clone --quiet --depth 1 --branch "$ref" \
    https://github.com/beyonders-studio/initiative-plugin-sdk "$sdk"
  if [[ ! -d "$sdk/docs" ]]; then
    echo "initiative-plugin-sdk $ref has no docs/ folder" >&2
    exit 1
  fi
  cp -R "$sdk/docs" "$site/docs/plugins"
fi

(
  cd "$root/backend"
  uv run --locked python scripts/export_openapi.py "$site/docs/reference/openapi.json"
  uv run --locked python scripts/export_openapi.py --plugin "$site/docs/reference/plugin-api.json"
  mkdir -p "$site/generated"
  uv run --locked python scripts/export_openapi.py --mcp "$site/generated/mcp-tools.md"
  uv run --locked python scripts/export_openapi.py --webhooks "$site/generated/webhook-fields.md"
  uv run --locked python scripts/export_openapi.py --errors "$site/generated/errors.md"
)

cd "$site"
if [[ "${1:-}" == "serve" ]]; then
  zensical serve -a 127.0.0.1:8081
else
  zensical build --clean
fi
