"""Export the OpenAPI spec to a JSON file without starting the server.

``--plugin`` exports the plug-in API's spec instead: what an installed plug-in may call.
``--mcp``, ``--webhooks`` and ``--errors`` write markdown tables for the developer
site: the MCP server's tools, the resources a webhook may name with the fields each
reports, and the error codes.
"""

import asyncio
import gc
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

# Add backend to path so imports work
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Set required env vars with dummy values so Settings() validates
# without a .env file (no DB connection or crypto needed for schema export)
# 64-hex dummy satisfying the startup validator; schema export does no crypto.
os.environ.setdefault(
    "SECRET_KEY", "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0"
)
# Importing the app builds the MCP server where it is on, which takes seconds.
os.environ["ENABLE_MCP"] = "false"
# Building the app and its spec keeps nearly all it makes: collecting only slows it.
gc.disable()

from app.core import webhook_events
from app.core.errors import english


def mcp_tools() -> str:
    """The MCP server's tools, each filed under its route's tag: the reads
    (``GET`` routes, which a read-only key may call), then the writes."""
    from app.main import app
    from app.mcp_server import build_mcp_server

    operations = {
        op["operationId"]: (method, op["tags"][0])
        for ops in app.openapi()["paths"].values()
        for method, op in ops.items()
    }
    groups: dict[str, defaultdict[str, list[str]]] = {
        "Reads": defaultdict(list),
        "Writes": defaultdict(list),
    }
    for tool in asyncio.run(build_mcp_server(app).list_tools()):
        method, tag = operations[tool.name]
        groups["Reads" if method == "get" else "Writes"][tag].append(tool.name)
    lines = []
    for title, by_tag in groups.items():
        count = sum(map(len, by_tag.values()))
        lines += [f"### {title} ({count})", "", "| Tag | Tools |", "|---|---|"]
        lines += [
            f"| `{tag}` | {', '.join(f'`{name}`' for name in sorted(names))} |"
            for tag, names in sorted(by_tag.items())
        ]
        lines.append("")
    return "\n".join(lines)


def webhook_fields() -> str:
    """Each resource the built-in tools' webhooks name, and the fields an
    update to it may report."""
    lines = ["| Resource | Fields |", "|---|---|"]
    for resource in sorted(webhook_events.resources()):
        fields = sorted(webhook_events.fields_for(resource))
        lines.append(f"| `{resource}` | {', '.join(f'`{f}`' for f in fields)} |")
    return "\n".join(lines) + "\n"


def error_codes() -> str:
    """Each error code with its wording, under an anchor of its own: where an
    error's ``type`` points. A value the wording is filled in with stands as
    its name."""
    lines = ["| `code` | `detail` |", "|---|---|"]
    for code, text in sorted(english("errors").items()):
        if code.isupper():
            words = re.sub(r"{{(\w+)}}", r"`\1`", text)
            lines.append(f'| <span id="{code}"></span>`{code}` | {words} |')
    return "\n".join(lines) + "\n"


MARKDOWN = {
    "--mcp": mcp_tools,
    "--webhooks": webhook_fields,
    "--errors": error_codes,
}


def main():
    args = sys.argv[1:]
    table = next((MARKDOWN[arg] for arg in args if arg in MARKDOWN), None)
    if table is not None:
        content = table()
    else:
        from app.main import app, plugin_openapi

        spec = plugin_openapi() if "--plugin" in args else app.openapi()
        content = json.dumps(spec, indent=2)
    paths = [arg for arg in args if not arg.startswith("--")]
    output = paths[0] if paths else "-"
    if output == "-":
        print(content)
    else:
        Path(output).write_text(content)


if __name__ == "__main__":
    main()
