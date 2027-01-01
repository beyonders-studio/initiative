"""Every field the contract declares is one this build reads.

The vocabulary now arrives from the plugin-kit rather than being declared here, and
a kit release can reach an author before it reaches a deployment. That makes one
failure possible that could not happen while this build owned both sides: the
contract declares a field, the normalizer does not read it, and the field is
dropped on publish.

It matters because several of them are not descriptions — they are restrictions
an author is asking this build to enforce. ``permission``, ``requires``,
``actors`` and ``connection.scope`` all narrow who or what reaches something,
and a narrowing that is dropped does not fail loudly at the moment it is lost.

So the inventory is checked in both directions:

* every field the contract declares survives a publish, and
* every key a published definition carries is one the contract declares —
  otherwise this build stores a term no author can discover.

The manifests below are deliberately maximal: they exist to populate every
field once, not to be realistic plug-ins. A plug-in is a container or declarative and
never both, so there are two, and each object is measured across both. A field
added to the contract and to nothing else fails here.
"""

from typing import get_args

import pytest

from app.core.collection_shapes import FieldDisplay
from app.schemas.tenant import tool_layout
from app.services.marketplace import contract, service_plugins, tool_plugins
from app.services.marketplace.definitions import normalize_listing_definition
from app.services.marketplace.manifest_values import ListingDefinitionError
from app.services.tenant import properties as properties_service

pytestmark = pytest.mark.always

#: The endpoint a widget binds and a sample is keyed by, written once.
READ_ENDPOINT = "plugin.acme.tracker.read"
EDIT_ENDPOINT = "plugin.acme.tracker.edit"
OPENED_ENDPOINT = "plugin.acme.tracker.opened"
#: The declarative plug-in's listing, which names it.
DECLARATIVE_ID = "acme.issues"


def _said(words: str) -> dict[str, str]:
    """Words in every language an automation step is written in."""
    return dict.fromkeys(sorted(service_plugins.STEP_LANGUAGES), words)


def maximal_manifest() -> dict:
    """One manifest carrying every field the contract declares.

    Two fields cannot appear beside their neighbours and are covered elsewhere in
    the document: a ``requires`` names exactly one operator, so ``all_of`` and
    ``any_of`` are used in different places; and an emitting endpoint carries
    none of the caller-side fields, so those sit on the read endpoint.
    """
    return {
        "plugin_kind": "service",
        "service": {
            "public_id": "acme.tracker",
            "protocol": 1,
            "scopes": ["projects:write", "comments:read", "plugins:acme.github"],
            "calls_plugins": True,
        },
        "features": [
            "endpoints",
            "widgets",
            "pages",
            "dashboards",
            "fields",
            "parts",
            "actions",
            "automations",
        ],
        "default_name": "Acme Tracker",
        "minimum_age": {"default": 16, "US": 13},
        "help": {"en": "Link the tracker's issues to tasks."},
        "settings": [
            {
                "key": "prefix",
                "type": "string",
                "label": {"en": "Prefix"},
                "description": {"en": "What references start with"},
                "suffix": {"en": "-1"},
                "unique": True,
                "assigned": "community_name",
            }
        ],
        "min_plugin_api": "4.2",
        "availability": "beta",
        "vendor": {
            "label": {"en": "Acme client"},
            "fields": [
                {
                    "key": "client_id",
                    "type": "string",
                    "required": True,
                    "label": {"en": "Client id"},
                },
                {"key": "private_key", "type": "secret", "label": {"en": "Key"}},
            ],
            "setup": {
                "kind": "github_app_manifest",
                "app": {
                    "name": "Acme Tracker",
                    "url": "https://acme.test",
                    "public": True,
                    "default_permissions": {"issues": "write"},
                    "default_events": ["issues"],
                },
                "values": {"client_id": "client_id", "private_key": "pem"},
            },
            "check": {
                "sign": {
                    "iss": "{vendor.client_id}",
                    "key": "{vendor.private_key}",
                    "alg": "ES256",
                    "lifetime": 30,
                },
                "auth": {"header": "X-Acme-Token", "prefix": "Token"},
                "request": {
                    "method": "POST",
                    "url": "'https://api.acme.test/client'",
                    "query": {"client": "vendor.client_id"},
                    "headers": {"Accept": "'application/json'"},
                    "body": "{'id': vendor.client_id}",
                },
                "expect": [
                    {
                        "status": "4xx",
                        "holds": "false",
                        "fields": ["client_id", "private_key"],
                        "message": {"en": "Acme knows no client by this id and key."},
                    },
                    {
                        "holds": "response.body.id = vendor.client_id",
                        "fields": ["client_id"],
                        "message": {"en": "The key belongs to another client."},
                        "shows": "response.body.id",
                    },
                ],
            },
        },
        "connections": [
            {
                "id": "vendor",
                "scope": "static",
                "label": {"en": "Vendor"},
                "fields": [
                    {
                        "key": "choice",
                        "type": "select",
                        "label": {"en": "Choice"},
                        "description": {"en": "The installation to use"},
                        "required": True,
                        "options": ["a", "b"],
                        "managed": True,
                    }
                ],
                "flow": {
                    "type": "oauth2",
                    "authorize_url": "https://acme.test/oauth/authorize",
                    "token_url": "https://acme.test/oauth/token",
                    "client_id": "{vendor.client_id}",
                    "client_secret": "{vendor.private_key}",
                    "scopes": ["read"],
                    "pkce": True,
                    "authorize_params": {"prompt": "consent"},
                    "install_url": "https://acme.test/install",
                    "after_connect": True,
                    "revoke": "rfc7009",
                    "revoke_url": "https://acme.test/oauth/revoke",
                },
                "token": {
                    "type": "jwt_bearer",
                    "exchange_url": "https://acme.test/installs/{choice}/token",
                    "iss": "{vendor.client_id}",
                    "key": "{vendor.private_key}",
                    "alg": "RS256",
                    "lifetime": 300,
                    "exchange_body": {
                        "repositories": ["{choice}"],
                        "permissions": {"issues": "read"},
                    },
                },
                "access_hint": {"api": "Acme API", "scopes": ["read"]},
                "lend": True,
            },
            {
                "id": "other",
                "scope": "static",
                "label": {"en": "Other"},
                "fields": [
                    {"key": "token", "type": "secret", "label": {"en": "Token"}}
                ],
                "after_connect": True,
                # What follows connecting it: a setup, and how it stands.
                "setup": {"label": {"en": "Set it up"}},
                "summary": READ_ENDPOINT,
            },
            {
                "id": "repos",
                "scope": "static",
                "label": {"en": "Repositories"},
                "fields": [
                    {
                        "key": "owner",
                        "type": "string",
                        "label": {"en": "Owner"},
                        "managed": True,
                    }
                ],
                "after_connect": True,
                "borrow": {"plugin": "acme.github", "connection": "app"},
            },
        ],
        "webhooks": {
            "verify": {
                "scheme": "hmac_sha256",
                "header": "X-Acme-Signature",
                "prefix": "sha256=",
                "encoding": "hex",
                "secret": "{vendor.private_key}",
            },
            "dedup": "X-Acme-Delivery",
            "route": {"path": "install.id", "connection": "vendor", "field": "choice"},
        },
        "email": {},
        "schedules": [{"id": "sync", "every": "15m"}],
        "endpoints": [
            {
                "id": READ_ENDPOINT,
                "direction": "read",
                "label": {"en": "Read"},
                "description": {"en": "Reads something"},
                "returns": [
                    {
                        "key": "count",
                        "type": "int",
                        "label": {"en": "Count"},
                        "list": True,
                    },
                    {
                        "key": "labels",
                        "type": "string",
                        "label": {"en": "Labels"},
                        "list": True,
                    },
                    # A figure counted against its ceiling, so a summary can
                    # draw the two as one measure.
                    {"key": "used", "type": "int", "of": "allowed"},
                    {"key": "allowed", "type": "int"},
                ],
                "group": "reports",
                "needs_subject": "tasks",
                "params": [
                    {
                        "key": "choice",
                        "type": "select",
                        "label": {"en": "Choice"},
                        "required": False,
                        "options": ["a", "b"],
                        "list": True,
                        "clearable": True,
                        # Values only the plug-in can enumerate, and the sibling
                        # answer it has to be told to enumerate them.
                        "options_from": {
                            "endpoint": READ_ENDPOINT,
                            "key": "count",
                            "label_key": "labels",
                            "needs": {"scope": "scope"},
                            "with": {"kind": "issue"},
                        },
                    },
                    {"key": "kind", "type": "string", "label": {"en": "Kind"}},
                    {
                        "key": "scope",
                        "type": "string",
                        "label": {"en": "Scope"},
                    },
                    # The days a dashboard's Date range fills, by a tile's
                    # dates.
                    {"key": "from", "type": "date", "label": {"en": "From"}},
                    {"key": "to", "type": "date", "label": {"en": "To"}},
                ],
                "actors": ["member", "installation"],
                "requires": {"all_of": ["vendor"]},
                "cache_ttl_seconds": 60,
                "permission": "prices",
                "public": True,
            },
            {
                "id": "plugin.acme.tracker.written",
                "direction": "write",
                "label": {"en": "Written"},
                "params": [{"key": "note", "type": "string", "label": {"en": "Note"}}],
                "returns": [{"key": "number", "type": "int"}],
                # The same kind and key the emission about it declares, so a
                # consumer resolves both to one address.
                "identity": {"kind": "issue", "key": ["number"]},
            },
            {
                "id": "plugin.acme.tracker.emitted",
                "direction": "emit",
                "label": {"en": "Emitted"},
                "returns": [{"key": "number", "type": "int"}],
                "identity": {"kind": "issue", "key": ["number"]},
            },
            {
                "id": EDIT_ENDPOINT,
                "direction": "write",
                "public": True,
                "actors": ["installation"],
                "params": [
                    {
                        "key": "number",
                        "type": "int",
                        "required": True,
                        "label": _said("Issue"),
                    },
                    {"key": "kind", "type": "string", "label": _said("Kind")},
                    {"key": "body", "type": "string", "label": _said("Text")},
                    {
                        "key": "field_keys",
                        "type": "string",
                        "label": _said("Fields"),
                        "list": True,
                    },
                    {
                        "key": "field_values",
                        "type": "string",
                        "label": _said("Values"),
                        "list": True,
                    },
                ],
                "returns": [
                    {"key": "number", "type": "int", "label": _said("Issue")},
                    # Says why there is no answer, and is no result of the step.
                    {"key": "unavailable", "type": "string"},
                ],
            },
            {
                "id": OPENED_ENDPOINT,
                "direction": "emit",
                "returns": [
                    {"key": "state", "type": "string", "label": _said("State")},
                    {"key": "author", "type": "string", "label": _said("Author")},
                ],
            },
        ],
        "automations": {
            "steps": [
                {
                    "endpoint": OPENED_ENDPOINT,
                    "label": _said("An issue is opened"),
                    "fields": [
                        {
                            "key": "state",
                            "label": _said("Only in this state"),
                            "options": [{"value": "new", "label": _said("New")}],
                        },
                        {
                            "key": "author",
                            "hint": _said("Anybody"),
                            "required": True,
                            "list": True,
                            "options_from": {
                                "endpoint": READ_ENDPOINT,
                                "key": "labels",
                            },
                        },
                    ],
                },
                {
                    "endpoint": EDIT_ENDPOINT,
                    "label": _said("Edit an issue"),
                    "description": _said("Changes what you turn on"),
                    "at_least_one": ["body", "field_keys"],
                    "fields": [
                        {
                            "key": "number",
                            "min": 1,
                            "max": 9,
                            "from_above": [
                                {"output": "number", "with": {"kind": "issue"}}
                            ],
                        },
                        {"key": "body", "multiline": True},
                        {"key": "field_keys", "paired_with": "field_values"},
                        {"key": "field_values"},
                    ],
                },
            ]
        },
        "community_summary": READ_ENDPOINT,
        "widgets": [
            {
                "id": "tile",
                "meta": {"name": {"en": "Tile"}},
                "module_source": "export default () => null;",
                "endpoints": [READ_ENDPOINT],
                # Keyed by the endpoints the widget declared; anything else is
                # dropped, so this is the only key that survives.
                "sample_data": {READ_ENDPOINT: {"count": [1], "labels": ["one"]}},
                "requires": {"any_of": ["vendor"]},
            }
        ],
        "pages": [
            {
                "id": "panel",
                "path": "/panel",
                "name": {"en": "Panel"},
                "scopes": ["community", "initiative"],
                "permission": "settings",
                "capabilities": ["camera"],
                "requires": {"all_of": ["other"]},
            }
        ],
        "sign_in": {"page": "panel", "return_path": "/signed-in"},
        "permissions": [
            {
                "id": "prices",
                "name": {"en": "Prices"},
                "level": "initiative",
                "members": True,
            },
            {"id": "settings", "name": {"en": "Settings"}, "level": "initiative"},
            {"id": "settings", "name": {"en": "Settings"}, "level": "community"},
        ],
        "fields": [
            {
                "key": "demo.link",
                "name": {"en": "Demo"},
                "kind": "badge",
                "list": True,
                "on": ["task", "post"],
                "description": {"en": "The item's demo"},
                "tone": "accent",
                "states": {
                    "status": {
                        "name": {"en": "Status"},
                        "values": {
                            "open": {"label": {"en": "Open"}, "tone": "positive"}
                        },
                    }
                },
                "permission": "prices",
                "requires": {"all_of": ["vendor"]},
            },
            {
                "key": "demo.stage",
                "name": {"en": "Stage"},
                "kind": "select",
                "on": ["task"],
                "options": [
                    {"value": "won", "label": {"en": "Won"}, "color": "#22aa55"}
                ],
            },
            {
                "key": "demo.price",
                "name": {"en": "Price"},
                "kind": "currency",
                "on": ["task"],
                "currency": "EUR",
            },
        ],
        "actions": [
            {
                "id": "new-link",
                "name": {"en": "New link"},
                "endpoint": "plugin.acme.tracker.written",
                "params": ["note"],
                "on": ["task"],
                "confirm": {"en": "Make a new link?"},
                "menu": True,
                "permission": "prices",
                "requires": {"any_of": ["vendor"]},
            }
        ],
        # Every component once, each with every prop it takes.
        "parts": [
            {
                "id": "demo",
                "name": {"en": "Demo"},
                "on": ["task"],
                "description": {"en": "The task's demo"},
                "permission": "use",
                "requires": {"all_of": ["other"]},
                "tree": {
                    "type": "section",
                    "props": {"title": {"en": "Demo"}, "collapsed": True},
                    "children": [
                        {"type": "field", "props": {"field": "demo.link"}},
                        {
                            "type": "stack",
                            "props": {"direction": "row", "gap": "small", "wrap": True},
                            "children": [
                                {"type": "value", "props": {"field": "demo.link"}},
                                {
                                    "type": "text",
                                    "props": {
                                        "text": {"en": "opened"},
                                        "tone": "muted",
                                    },
                                },
                            ],
                        },
                        {
                            "type": "button",
                            "props": {"action": "new-link", "variant": "primary"},
                        },
                    ],
                },
            }
        ],
        "dashboards": [
            {
                "uid": "0123456789ABCD",
                "public_id": "acme.board",
                "name": "Board",
                "description": "A ready-made arrangement",
                "layout": {"columns": 6},
                "controls": [
                    {
                        "id": "c1",
                        "type": "date_range",
                        "options": {"range": "next-30-days", "compare": "none"},
                    }
                ],
                "widgets": [
                    {
                        "id": "w1",
                        "type": "tile",
                        "title": "Tile",
                        "grid": {"x": 0, "y": 0, "w": 3, "h": 2},
                        "binding": {
                            "endpoint_id": READ_ENDPOINT,
                            "params": {"choice": "a"},
                            "dates": {"first": "from", "last": "to"},
                        },
                    }
                ],
            }
        ],
    }


def maximal_tool_manifest() -> dict:
    """One tool manifest carrying every tool term. A field takes a currency,
    options or a counter by its kind, and an item one open condition, so those
    are spread over several and measured together (:func:`_open_conditions`
    gives the other conditions)."""
    return {
        "plugin_kind": "tool",
        "features": ["dashboards", "tool"],
        "dashboards": [
            {
                "uid": "8V57MMR212TEY5",
                "public_id": "acme.tally-board",
                "name": "Tally board",
                "widgets": [
                    {
                        "id": "all",
                        "type": "chart",
                        "title": "Every tally",
                        "grid": {"x": 0, "y": 0, "w": 12, "h": 4},
                        "options": {"mark": "bar"},
                        "binding": {"source": "query", "sql": "SELECT 1"},
                    }
                ],
            }
        ],
        "default_name": "Tallies",
        "minimum_age": {"default": 13},
        "min_plugin_api": "4.2",
        "availability": "beta",
        "help": {"en": "Count things."},
        "tool": {
            "key": "tally_group",
            "name": {"en": "Tallies"},
            "instance_name": {"en": "Tally group"},
            "icon": "gauge",
            "fields": [
                {
                    "key": "price",
                    "name": {"en": "Price"},
                    "kind": "currency",
                    "currency": "EUR",
                    "default": 2.5,
                    "required": True,
                },
                {"key": "budget", "name": {"en": "Budget"}, "kind": "number"},
                {"key": "shade", "name": {"en": "Shade"}, "kind": "color"},
                {
                    "key": "look",
                    "name": {"en": "Look"},
                    "kind": "select",
                    "options": [{"value": "plain", "label": {"en": "Plain"}}],
                    "default": "plain",
                },
            ],
            "checks": [{"field": "budget", "at_least": 0}],
            "layouts": {
                "lists": [
                    {"kind": "table", "columns": ["name", "price"]},
                    {
                        "kind": "masonry",
                        "card": {
                            "type": "card",
                            "props": {"tint": "shade"},
                            "children": [
                                {
                                    "type": "items",
                                    "props": {
                                        "item": "tally",
                                        "fields": ["count", "name"],
                                        "limit": 3,
                                        "tint": "hue",
                                    },
                                }
                            ],
                        },
                    },
                ],
                "detail": {"main": [{"type": "field", "props": {"field": "look"}}]},
            },
            "items": [
                {
                    "key": "tally",
                    "name": {"en": "Tally"},
                    "fields": [
                        {
                            "key": "count",
                            "name": {"en": "Count"},
                            "kind": "counter",
                            "counter": {
                                "min": 0,
                                "max": "ceiling",
                                "step": 1,
                                "initial": "start",
                            },
                        },
                        {"key": "ceiling", "name": {"en": "Ceiling"}, "kind": "number"},
                        {"key": "start", "name": {"en": "Start"}, "kind": "number"},
                        {
                            "key": "hue",
                            "name": {"en": "Hue"},
                            "kind": "color",
                            "default": "random",
                        },
                        {
                            "key": "mode",
                            "name": {"en": "Mode"},
                            "kind": "select",
                            "options": [
                                {"value": "bar", "label": {"en": "Bar"}},
                                {"value": "clock", "label": {"en": "Clock"}},
                            ],
                        },
                    ],
                    "checks": [{"field": "start", "at_most": {"field": "ceiling"}}],
                    "layouts": {
                        "lists": [
                            {
                                "kind": "grid",
                                "card": {
                                    "type": "card",
                                    "children": [
                                        {
                                            "type": "stack",
                                            "props": {
                                                "direction": "row",
                                                "gap": "xs",
                                                "wrap": True,
                                                "align": "start",
                                                "tone": "muted",
                                            },
                                            "children": [
                                                {
                                                    "type": "field",
                                                    "props": {"field": "count"},
                                                },
                                                {"type": "properties"},
                                            ],
                                        }
                                    ],
                                },
                                "displays": {"count": "clock"},
                                "presets": [
                                    {
                                        "slug": "by-count",
                                        "name": {"en": "By count"},
                                        "sort": [
                                            {"field": "count", "dir": "desc"},
                                            {"field": "updated_at"},
                                        ],
                                    }
                                ],
                            },
                            {
                                "kind": "table",
                                "columns": ["name", "count"],
                                "displays": {"count": {"from": "mode"}},
                            },
                        ],
                        "detail": {
                            "header": [
                                {
                                    "type": "stack",
                                    "props": {"direction": "row"},
                                    "children": [{"type": "byline"}],
                                }
                            ],
                            "main": [
                                {
                                    "type": "section",
                                    "props": {"title": "Bounds", "collapsed": True},
                                    "children": [
                                        {
                                            "type": "field",
                                            "props": {
                                                "field": "ceiling",
                                                "required": True,
                                            },
                                        }
                                    ],
                                }
                            ],
                            "side": [{"type": "properties"}],
                        },
                    },
                    "open_while": {"field": "count", "below": {"field": "ceiling"}},
                },
                {
                    "key": "mark",
                    "name": {"en": "Mark"},
                    "parent": "tally",
                    "fields": [
                        {"key": "done", "name": {"en": "Done"}, "kind": "checkbox"}
                    ],
                    "layouts": {
                        # Every row's fields alone, as its fields change below.
                        "lists": [{"kind": "table", "columns": ["name"]}],
                        "detail": {
                            "main": [{"type": "field", "props": {"field": "name"}}]
                        },
                    },
                },
            ],
            "actions": [
                {
                    "id": "reset",
                    "name": {"en": "Reset"},
                    "on": "tally",
                    "params": ["start"],
                    "write": '{"set": {"count": params.start}}',
                    "confirm": {"en": "Reset it?"},
                    "icon": "rotate-ccw",
                }
            ],
        },
    }


def _open_conditions() -> dict:
    """Every open condition, each on the field kind it reads, as stored."""
    conditions: dict = {}
    for field, condition in (
        ({"kind": "number"}, {"below": 1}),
        ({"kind": "number"}, {"at_most": 1}),
        ({"kind": "number"}, {"above": 1}),
        ({"kind": "number"}, {"at_least": 1}),
        ({"kind": "number"}, {"equals": 1}),
        ({"kind": "number"}, {"not_equals": 1}),
        ({"kind": "checkbox"}, {"is": True}),
        (
            {"kind": "select", "options": [{"value": "a", "label": {"en": "A"}}]},
            {"in": ["a"]},
        ),
        ({"kind": "date"}, {"not_passed": True}),
    ):
        body = maximal_tool_manifest()
        body["tool"]["items"][1]["fields"] = [
            {"key": "state", "name": {"en": "State"}, **field}
        ]
        body["tool"]["items"][1]["open_while"] = {"field": "state", **condition}
        stored = normalize_listing_definition("plugin", body)
        conditions.update(stored["tool"]["items"][1]["open_while"])
    return conditions


def _checks() -> dict:
    """Every comparison a check makes, as stored."""
    checks: dict = {}
    for term in tool_plugins.COMPARISONS:
        body = maximal_tool_manifest()
        body["tool"]["checks"] = [{"field": "budget", term: 1}]
        stored = normalize_listing_definition("plugin", body)
        checks.update(stored["tool"]["checks"][0])
    return checks


def maximal_declarative_manifest() -> dict:
    """One declarative manifest carrying every declarative term.

    A request sends a body or a GraphQL query, a cursor goes in a parameter or
    a variable, and a route reads a body path or a header, so those are spread
    over several requests.
    """
    api = '"https://api.tracker.example/issues"'
    paged = {
        "kind": "page_number",
        "page_param": "page",
        "per_page_param": "per_page",
        "per_page": 50,
        "items": "response.body",
        "max_pages": 5,
        "on_limit": "truncate",
    }
    return {
        "plugin_kind": "service",
        "features": ["endpoints", "fields", "parts", "actions"],
        "hosts": ["api.tracker.example", "*.tracker.example"],
        "auth": {"header": "X-Tracker-Token", "prefix": ""},
        "scopes": ["projects:read", "comments:read"],
        "vendor": {
            "fields": [
                {"key": "client_id", "type": "string", "label": {"en": "Client"}},
                {"key": "secret", "type": "secret", "label": {"en": "Secret"}},
            ]
        },
        "connections": [
            {
                "id": "workspace",
                "scope": "static",
                "label": {"en": "Workspace"},
                "fields": [
                    {
                        "key": "owner",
                        "type": "string",
                        "label": {"en": "Owner"},
                        "managed": True,
                    }
                ],
                "flow": {
                    "type": "oauth2",
                    "authorize_url": "https://tracker.example/authorize",
                    "token_url": "https://tracker.example/token",
                    "client_id": "{vendor.client_id}",
                    "after_connect": {
                        "request": {
                            "method": "GET",
                            "url": '"https://api.tracker.example/user"',
                            "paging": {
                                "kind": "link_header",
                                "items": "response.body",
                                "max_pages": 3,
                                "on_limit": "truncate",
                            },
                        },
                        "map": '{"values": {"owner": response.body[0].login}}',
                        "refuse_when": "$not($exists(result.values.owner))",
                        "code": "not-installed",
                    },
                },
                "health": {
                    "request": {
                        "method": "GET",
                        "url": '"https://api.tracker.example/" & connection.owner',
                    },
                    "every": "15m",
                    "states": [
                        {
                            "status": "4xx",
                            "when": 'response.body.reason = "gone"',
                            "state": "removed",
                        }
                    ],
                },
            },
            {
                "id": "profile",
                "scope": "interactive",
                "label": {"en": "Your profile"},
                "fields": [],
                "flow": {
                    "type": "oauth2",
                    "authorize_url": "https://tracker.example/authorize",
                    "token_url": "https://tracker.example/token",
                    "client_id": "{vendor.client_id}",
                    "after_connect": {
                        "steps": [
                            {
                                "name": "me",
                                "request": {
                                    "method": "GET",
                                    "url": '"https://api.tracker.example/user"',
                                },
                            },
                            {
                                "name": "home",
                                "request": {
                                    "method": "GET",
                                    "url": '"https://api.tracker.example/users/"'
                                    " & steps.me.body.login",
                                },
                            },
                        ],
                        "map": '{"account_label": steps.home.body.name}',
                    },
                },
            },
        ],
        "webhooks": {
            "verify": {
                "scheme": "hmac_sha256",
                "header": "X-Signature",
                "encoding": "hex",
                "secret": "{vendor.secret}",
            },
            "dedup": "X-Delivery",
            "route": {"header": "X-Owner", "connection": "workspace", "field": "owner"},
            "events": [
                {
                    "when": 'headers."x-event" = "opened"',
                    "emit": "plugin.acme.issues.opened",
                    "map": '{"number": payload.number}',
                    "write": (
                        '[{"target": {"holding": {"key": "issue", "value":'
                        ' $string(payload.number)}}, "set": {"state": "open"}}]'
                    ),
                },
                # A row may change the plug-in's values and emit nothing.
                {
                    "when": 'headers."x-event" = "closed"',
                    "write": (
                        '[{"target": {"kind": "task", "id": payload.task},'
                        ' "set": {"state": null}}]'
                    ),
                },
            ],
            "status": [
                {
                    "when": 'headers."x-event" = "suspend"',
                    "connection": "workspace",
                    "state": "suspended",
                }
            ],
        },
        "schedules": [
            {
                "id": "sync",
                "every": "15m",
                "endpoint": "plugin.acme.issues.list",
                "params": '{"since": since}',
                "write": '[{"target": {"install": true}, "set": {"synced": now}}]',
            }
        ],
        "endpoints": [
            {
                "id": "plugin.acme.issues.list",
                "direction": "read",
                "actors": ["installation"],
                "returns": [{"key": "titles", "type": "string", "list": True}],
                "unavailable": ["archived"],
                "request": {
                    "method": "GET",
                    "url": api,
                    "query": {"state": '"open"'},
                    "headers": {"Accept": '"application/json"'},
                    "connection": "workspace",
                    "paging": paged,
                },
                "map": '{"titles": response.body.title[]}',
                "errors": [
                    {"status": 410, "when": "response.status = 410", "code": "archived"}
                ],
            },
            {
                "id": "plugin.acme.issues.search",
                "direction": "read",
                "returns": [{"key": "ids", "type": "string", "list": True}],
                "request": {
                    "method": "POST",
                    "url": api,
                    "graphql": {
                        "query": "query($after: String) { ids(after: $after) }",
                        "variables": "{}",
                    },
                    "connection": "workspace",
                    "paging": {
                        "kind": "cursor",
                        "next": "response.body.cursor",
                        "more": "response.body.more",
                        "variable": "after",
                        "items": "response.body.ids",
                        "max_pages": 2,
                        "on_limit": "refuse",
                    },
                },
                "map": '{"ids": response.body[]}',
            },
            {
                "id": "plugin.acme.issues.label",
                "direction": "write",
                "actors": ["member", "installation"],
                "requires": {"all_of": ["workspace"]},
                "returns": [{"key": "number", "type": "int"}],
                "identity": {"kind": "issue", "key": ["number"]},
                "steps": [
                    {
                        "name": "current",
                        "request": {
                            "method": "GET",
                            "url": api,
                            "connection": "workspace",
                            "paging": {
                                "kind": "cursor",
                                "next": "response.body.next",
                                "more": "$exists(response.body.next)",
                                "param": "cursor",
                                "max_pages": 2,
                                "on_limit": "truncate",
                            },
                        },
                    },
                    {
                        "name": "set",
                        "request": {
                            "method": "PUT",
                            "url": api,
                            "body": '{"labels": steps.current.body.name}',
                            "connection": {
                                "member": "profile",
                                "installation": "workspace",
                            },
                        },
                    },
                ],
                "map": '{"number": steps.set.body.number}',
            },
            {
                "id": "plugin.acme.issues.opened",
                "direction": "emit",
                "returns": [{"key": "number", "type": "int"}],
            },
        ],
        "fields": [
            {
                "key": "issue",
                "name": {"en": "Issue"},
                "kind": "number",
                "list": True,
                "on": ["task"],
                "actions": ["refresh"],
            }
        ],
        "actions": [
            {
                "id": "label",
                "name": {"en": "Label"},
                "endpoint": "plugin.acme.issues.label",
                "write": '{"set": {"labelled": result.number}}',
                "on": ["task"],
            },
            # A read fetches what the action's write keeps.
            {
                "id": "refresh",
                "name": {"en": "Refresh"},
                "endpoint": "plugin.acme.issues.list",
                "write": '{"set": {"titles": result.titles}}',
                "on": ["task"],
            },
        ],
        "parts": [
            {
                "id": "issue",
                "name": {"en": "Issue"},
                "on": ["task"],
                "tree": {
                    "type": "stack",
                    "children": [
                        {"type": "field", "props": {"field": "issue"}},
                        {"type": "button", "props": {"action": "label"}},
                    ],
                },
            }
        ],
    }


@pytest.fixture(scope="module")
def published() -> dict:
    """The maximal manifest as this build would store it."""
    return normalize_listing_definition("plugin", maximal_manifest())


@pytest.fixture(scope="module")
def declarative() -> dict:
    """The maximal declarative manifest as this build would store it."""
    return normalize_listing_definition(
        "plugin", maximal_declarative_manifest(), public_id=DECLARATIVE_ID
    )


@pytest.fixture(scope="module")
def tool() -> dict:
    """The maximal tool manifest as this build would store it."""
    return normalize_listing_definition("plugin", maximal_tool_manifest())


@pytest.fixture(scope="module")
def nodes(published, declarative, tool) -> list[tuple[str, dict]]:
    return _nodes(published, declarative, tool)


def _nodes(published: dict, declarative: dict, tool: dict) -> list[tuple[str, dict]]:
    """Each contract object beside the published node that should carry it,
    measured across the manifests where no one alone carries every field."""
    connection, other, borrowed = published["connections"]
    read, written, _emitted, _edit, _opened_event = published["endpoints"]
    opened_step, edit_step = published["automations"]["steps"]
    widget = published["widgets"][0]
    dashboard = published["dashboards"][0]
    workspace, profile = declarative["connections"]
    after = workspace["flow"]["after_connect"]
    listed, searched, labelled, _opened = declarative["endpoints"]
    current, setting = labelled["steps"]
    hooks = declarative["webhooks"]
    part = published["parts"][0]
    section = part["tree"]
    field_node, stack, button = section["children"]
    value_node, text = stack["children"]
    declared = tool["tool"]
    price, _budget, _shade, look = declared["fields"]
    tally, mark = declared["items"]
    count = tally["fields"][0]
    (grid, table), page = tally["layouts"]["lists"], tally["layouts"]["detail"]
    masonry = declared["layouts"]["lists"][1]
    preview = masonry["card"]["children"][0]
    preset = grid["presets"][0]
    card_stack = grid["card"]["children"][0]
    card_field, properties = card_stack["children"]
    page_stack, section = page["header"][0], page["main"][0]
    page_field = section["children"][0]
    return [
        ("manifest", {**published, **declarative, **tool}),
        ("tool", declared),
        ("toolField", {**price, **look, **count}),
        ("toolCounter", count["counter"]),
        ("toolItem", {**tally, **mark}),
        ("toolOpenWhile", _open_conditions()),
        ("toolCheck", _checks()),
        ("toolAction", declared["actions"][0]),
        ("toolLayouts", tally["layouts"]),
        # A table lists by its columns, a grid by its card.
        ("toolListLayout", {**table, **grid}),
        ("toolDisplayFrom", table["displays"]["count"]),
        ("layoutPreset", preset),
        ("layoutPresetSort", preset["sort"][0]),
        ("layoutCardProps", masonry["card"]["props"]),
        ("layoutItems", preview),
        ("layoutItemsProps", preview["props"]),
        ("toolDetailLayout", page),
        ("layoutCard", masonry["card"]),
        ("layoutCardStack", card_stack),
        ("layoutStackProps", card_stack["props"]),
        ("layoutCardField", card_field),
        ("layoutFieldProps", card_field["props"]),
        ("layoutProperties", properties),
        ("layoutDetailStack", page_stack),
        ("layoutSection", section),
        ("layoutSectionProps", section["props"]),
        ("layoutDetailField", page_field),
        ("layoutDetailFieldProps", page_field["props"]),
        ("layoutOwnPart", page_stack["children"][0]),
        ("connection", {**connection, **other, **borrowed, **workspace}),
        ("connectionBorrow", borrowed["borrow"]),
        ("connectionField", connection["fields"][0]),
        ("connectionFlow", connection["flow"]),
        ("connectionToken", connection["token"]),
        ("vendor", published["vendor"]),
        ("vendorField", published["vendor"]["fields"][0]),
        ("githubAppManifestSetup", published["vendor"]["setup"]),
        ("githubAppManifest", published["vendor"]["setup"]["app"]),
        ("vendorCheck", published["vendor"]["check"]),
        ("vendorCheckSigning", published["vendor"]["check"]["sign"]),
        ("vendorCheckRequest", published["vendor"]["check"]["request"]),
        # A row that names a status refuses outright, so the two rows are
        # measured together for 'shows'.
        (
            "vendorCheckRule",
            {
                **published["vendor"]["check"]["expect"][0],
                **published["vendor"]["check"]["expect"][1],
            },
        ),
        ("webhooks", {**published["webhooks"], **hooks}),
        ("webhookVerify", published["webhooks"]["verify"]),
        ("webhookRoute", {**published["webhooks"]["route"], **hooks["route"]}),
        # A container's schedule names its interval, a declarative plug-in's
        # the read it makes and what it writes from the answer.
        ("schedule", {**published["schedules"][0], **declarative["schedules"][0]}),
        ("accessHint", connection["access_hint"]),
        # A read carries the caller-side fields and a write carries the
        # identity; no single direction carries every field, so the two are
        # measured together.
        ("endpoint", {**read, **written, **listed, **labelled}),
        ("endpointParam", read["params"][0]),
        # `list` and `of` never share a return: a list has no one figure to
        # count against anything.
        ("endpointReturn", {**read["returns"][0], **read["returns"][2]}),
        ("widget", widget),
        ("page", published["pages"][0]),
        ("bundledDashboard", dashboard),
        ("bundledDashboardControl", dashboard["controls"][0]),
        # A service plug-in's tile names an endpoint, a tool plug-in's is a
        # built-in widget with options, drawing a query.
        (
            "bundledDashboardWidget",
            {**dashboard["widgets"][0], **tool["dashboards"][0]["widgets"][0]},
        ),
        # `requires` names one operator at a time, so the two are covered from
        # the two places that use them.
        ("requires", {**read["requires"], **widget["requires"]}),
        ("endpointIdentity", written["identity"]),
        ("vendorAuth", declarative["auth"]),
        (
            "vendorRequest",
            {**listed["request"], **searched["request"], **setting["request"]},
        ),
        ("actorConnections", setting["request"]["connection"]),
        ("graphqlRequest", searched["request"]["graphql"]),
        ("requestStep", current),
        ("pageNumberPaging", listed["request"]["paging"]),
        ("linkHeaderPaging", after["request"]["paging"]),
        (
            "cursorPaging",
            {**searched["request"]["paging"], **current["request"]["paging"]},
        ),
        ("errorRule", listed["errors"][0]),
        # A call is one request or its steps, so the two after_connects are
        # measured together.
        ("afterConnect", {**after, **profile["flow"]["after_connect"]}),
        ("connectionHealth", workspace["health"]),
        ("healthState", workspace["health"]["states"][0]),
        ("webhookEvent", hooks["events"][0]),
        ("webhookStatus", hooks["status"][0]),
        # Only a declarative plug-in's list field offers its elements actions.
        # A select's options and money's currency are terms of those kinds.
        (
            "field",
            {
                **published["fields"][0],
                **declarative["fields"][0],
                **published["fields"][1],
                **published["fields"][2],
            },
        ),
        ("fieldOption", published["fields"][1]["options"][0]),
        ("stateFacet", published["fields"][0]["states"]["status"]),
        ("stateValue", published["fields"][0]["states"]["status"]["values"]["open"]),
        ("setting", published["settings"][0]),
        # Members start with an initiative permission or not; a community one
        # says nothing of it.
        ("permission", published["permissions"][0]),
        # Only a declarative plug-in's action carries a write.
        ("action", {**published["actions"][0], **declarative["actions"][0]}),
        ("automations", published["automations"]),
        ("automationStep", edit_step),
        # A trigger's fields and an action's each have terms of their own.
        (
            "automationField",
            {
                term: value
                for field in (*opened_step["fields"], *edit_step["fields"])
                for term, value in field.items()
            },
        ),
        ("automationOption", opened_step["fields"][0]["options"][0]),
        ("stepSource", edit_step["fields"][0]["from_above"][0]),
        ("optionsSource", read["params"][0]["options_from"]),
        ("part", part),
        ("sectionNode", section),
        ("stackNode", stack),
        ("fieldNode", field_node),
        ("valueNode", value_node),
        ("textNode", text),
        ("buttonNode", button),
        ("other", other),
    ]


def test_every_declared_field_survives_a_publish_and_nothing_else_is_stored(
    nodes,
):
    """A field the contract declares that nothing here reads is a restriction an
    author asked for and this build would discard without saying so. The other
    direction: a key this build writes but the contract does not name is one no
    author can discover, and no schema describes."""
    lost, undeclared = {}, {}
    for owner, node in nodes:
        if owner == "other":
            continue
        missing = [field for field in contract.fields(owner) if field not in node]
        if missing:
            lost[owner] = missing
        extra = set(node) - set(contract.fields(owner))
        if owner != "requires" and extra:
            undeclared[owner] = sorted(extra)
    assert not lost, lost
    assert not undeclared, undeclared

    # Both pass trivially if the fixtures stopped covering something, so the
    # fixtures themselves are checked: every object the contract defines with
    # fields is one these manifests reach. A change, and a list's element, is
    # what a ``write`` answers rather than a term a manifest stores, and the
    # changes engine holds an answer to it (``properties.apply_changes``), an
    # element's every term. A tool action's change is an answer too, read once
    # tool actions run.
    reached = {owner for owner, _ in nodes} - {"other"}
    with_fields = {name for name in contract.objects() if contract.fields(name)}
    assert with_fields - reached == {
        "change",
        "targetedChange",
        "listElement",
        "toolChange",
        "toolItemChange",
    }
    assert set(properties_service._ELEMENT_TERMS) == set(contract.fields("listElement"))


def test_every_inline_term_survives_a_publish(published):
    """``service``, ``sign_in``, a connection's ``setup`` and a node's props are
    written inline rather than as named objects, so the inventory above does not
    reach them; their fields are measured here, for every component the contract
    offers."""
    properties = contract.manifest_schema()["properties"]
    assert set(properties["service"]["properties"]) == set(published["service"])
    assert set(properties["sign_in"]["properties"]) == set(published["sign_in"])
    connection_setup = contract.objects()["connection"]["properties"]["setup"]
    assert set(connection_setup["properties"]) == set(
        published["connections"][1]["setup"]
    )
    assert published["service"]["scopes"] == [
        "comments:read",
        "plugins:acme.github",
        "projects:write",
    ]

    section = published["parts"][0]["tree"]
    stack = section["children"][1]
    stored = {
        node["type"]: node.get("props", {})
        for node in (section, *section["children"], *stack["children"])
    }
    assert set(stored) == set(service_plugins.PART_NODES)
    for node_type, props in stored.items():
        name = service_plugins.PART_NODES[node_type]
        declared = contract.objects()[name]["properties"]["props"]["properties"]
        assert set(props) == set(declared), node_type

    # An emission is the one endpoint chosen without ever being called, so the
    # fields that describe it survive even though the caller-side ones are
    # refused on it.
    emitted = published["endpoints"][2]
    assert emitted["label"] == {"en": "Emitted"}
    assert emitted["direction"] == "emit"
    for caller_side in (
        "params",
        "requires",
        "cache_ttl_seconds",
        "actors",
        "permission",
        "public",
    ):
        assert caller_side not in emitted


def test_a_tool_s_layouts_are_the_kit_s_grammar():
    """A tool plug-in declares its layouts in the grammar ``tool_layouts``
    stores, so each layout object the contract mirrors has the kit model's
    terms and values (``app.schemas.tenant.tool_layout``), and what a tool
    plug-in may use of it is a part of what the kit draws."""
    for name, model in (
        ("layoutStackProps", tool_layout.StackProps),
        ("layoutFieldProps", tool_layout.FieldProps),
        ("layoutDetailFieldProps", tool_layout.DetailFieldProps),
        ("layoutSectionProps", tool_layout.SectionProps),
        ("toolDetailLayout", tool_layout.DetailLayoutDefinition),
        ("layoutCardProps", tool_layout.CardProps),
        ("layoutItemsProps", tool_layout.ItemsProps),
        ("layoutPresetSort", tool_layout.PresetSort),
        ("toolDisplayFrom", tool_layout.DisplayFrom),
    ):
        terms = {field.alias or key for key, field in model.model_fields.items()}
        assert set(contract.fields(name)) == terms, name
    # A tool's preset sorts; the filters beside it are a built-in tool's.
    assert set(contract.fields("layoutPreset")) <= set(
        tool_layout.LayoutPreset.model_fields
    )
    assert contract.enum("toolSortField") == tool_plugins.TOOL_SORT_FIELDS
    stack = contract.objects()["layoutStackProps"]["properties"]
    for prop, field in tool_layout.StackProps.model_fields.items():
        if prop != "wrap":
            assert set(stack[prop]["enum"]) == set(
                get_args(get_args(field.annotation)[0])
            )
    assert set(contract.enum("fieldDisplay")) == set(get_args(FieldDisplay))
    assert contract.enum("toolListKind") == set(tool_plugins.TOOL_LIST_LAYOUTS)
    assert contract.enum("toolListKind") <= set(get_args(tool_layout.ListLayoutKind))
    assert contract.enum("toolDetailPart") <= set(get_args(tool_layout.OwnPartType))


# --- values a stored column depends on --------------------------------------


def test_the_stored_columns_match_the_contract():
    """The uid's length and alphabet are the contract's, and they are also a
    column width.

    Deliberately checked rather than read: `models.platform.marketplace` sizes a
    Postgres column with `UID_LENGTH`, so adopting a new value automatically
    would change a stored column without a migration. A cap that reaches the
    database has to break the build and be moved by hand.
    """
    from app.models.platform.marketplace import UID_ALPHABET, UID_LENGTH

    assert UID_LENGTH == contract.cap("uidLength")
    assert frozenset(UID_ALPHABET) == contract.charset("uid")

    # A plug-in's property key and an element's ref are column widths, and the
    # items it keeps values on are the table's CHECK. So are a setting's key
    # and a unique setting's value, which an install claims.
    from app.core.tools import ITEM_KINDS
    from app.models.platform.plugin_install import (
        SETTING_KEY_LENGTH,
        SETTING_VALUE_LENGTH,
    )
    from app.models.tenant.property import REF_LENGTH, PropertyDefinition

    assert PropertyDefinition.__table__.c.key.type.length == contract.cap(
        "propertyKeyLength"
    )
    assert REF_LENGTH == contract.cap("propertyLookupLength")
    assert frozenset(ITEM_KINDS) == contract.enum("itemKind")
    assert SETTING_KEY_LENGTH == contract.cap("identifierLength")
    assert SETTING_VALUE_LENGTH == contract.cap("uniqueSettingValueLength")


# --- what the registrar reports -------------------------------------------


def test_a_term_the_contract_does_not_name_is_reported():
    """A newer plug-in's extra terms are named, at the top and inside the
    objects written inline rather than as named definitions (`service`,
    `layout`, `grid`, `binding`). This is walked from the contract's own
    structure rather than from a list of where things nest: that list was a
    second copy of the contract, and it missed all four of these."""
    served = maximal_manifest()
    served["rate_limit"] = 5
    served["endpoints"][0]["retries"] = 3
    served["service"]["region"] = "eu"
    served["dashboards"][0]["layout"]["gutter"] = 4
    served["dashboards"][0]["widgets"][0]["grid"]["z"] = 9
    served["dashboards"][0]["widgets"][0]["binding"]["timeout"] = 30

    assert contract.discarded_terms(served) == [
        "dashboards.0.layout.gutter",
        "dashboards.0.widgets.0.binding.timeout",
        "dashboards.0.widgets.0.grid.z",
        "endpoints.0.retries",
        "rate_limit",
        "service.region",
    ]

    # A report on a plug-in written against this contract would be a false
    # alarm on every verification. A widget's `meta` and `sample_data` are
    # opaque to the contract, and a binding's `params` are named by the author,
    # so keys inside them are nobody's to declare.
    assert contract.discarded_terms(maximal_manifest()) == []
    assert contract.discarded_terms(maximal_tool_manifest()) == []
    assert contract.discarded_terms(maximal_declarative_manifest()) == []
    served = maximal_manifest()
    served["widgets"][0]["meta"]["whatever"] = 1
    served["widgets"][0]["sample_data"][READ_ENDPOINT] = {"anything": 2}
    served["dashboards"][0]["widgets"][0]["binding"]["params"]["choice"] = "b"
    assert contract.discarded_terms(served) == []


# --- container or declarative ----------------------------------------------


def _member_request_not_required(body: dict) -> None:
    """A request on a member's connection the endpoint does not require."""
    body["connections"].append(
        {
            "id": "account",
            "scope": "interactive",
            "label": {"en": "Your account"},
            "fields": [],
            "flow": {
                "type": "oauth2",
                "authorize_url": "https://tracker.example/authorize",
                "token_url": "https://tracker.example/token",
                "client_id": "{vendor.client_id}",
            },
        }
    )
    body["endpoints"][0]["request"]["connection"] = "account"


def _with(build, change):
    body = build()
    change(body)
    return body


def _labelled_on(connection) -> dict:
    """The maximal declarative manifest, its write's second request naming
    ``connection``."""
    body = maximal_declarative_manifest()
    body["endpoints"][2]["steps"][1]["request"]["connection"] = connection
    return body


#: What a plug-in of one kind may not say, by what is wrong with it.
ONE_KIND_REFUSALS = {
    case: body
    for body, case in zip(
        [
            _with(maximal_manifest, lambda b: b.update(hosts=["api.acme.test"])),
            _with(
                maximal_manifest,
                lambda b: b["endpoints"][0].update(map='{"count": [1]}'),
            ),
            _with(
                maximal_manifest,
                lambda b: b["connections"][0]["flow"].update(
                    after_connect=maximal_declarative_manifest()["connections"][0][
                        "flow"
                    ]["after_connect"]
                ),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b.update(schedules=[{"id": "sync", "every": "15m"}]),
            ),
            # Declared as a feature too, so the kind is the only thing wrong.
            _with(
                maximal_declarative_manifest,
                lambda b: b.update(
                    pages=[{"id": "panel", "path": "/panel", "name": {"en": "Panel"}}],
                    features=[*b["features"], "pages"],
                ),
            ),
            *(
                _with(
                    maximal_declarative_manifest,
                    lambda b, scope=scope: b.update(scopes=[scope]),
                )
                for scope in (
                    "projects:write",
                    "initiatives:moderate",
                    "community:admin",
                    "plugins:acme.github",
                )
            ),
            _with(maximal_manifest, lambda b: b.update(scopes=["projects:read"])),
            _with(maximal_manifest, lambda b: b["actions"][0].pop("endpoint")),
            _with(
                maximal_manifest, lambda b: b["actions"][0].update(write='{"set": {}}')
            ),
            _with(maximal_manifest, lambda b: b["schedules"][0].update(write="[]")),
            _with(
                maximal_declarative_manifest,
                lambda b: (
                    b["actions"][0].pop("endpoint"),
                    b["actions"][0].pop("write"),
                ),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["actions"][0].update(endpoint="plugin.acme.issues.opened"),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["actions"][0].update(write='{"set": '),
            ),
            _with(
                maximal_declarative_manifest, lambda b: b["schedules"][0].pop("write")
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["schedules"][0].update(endpoint="plugin.acme.issues.label"),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["endpoints"][0].update(actors=["member"]),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["schedules"][0].update(id="workspace"),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["webhooks"]["events"][1].pop("write"),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["webhooks"]["events"][0].pop("map"),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["webhooks"]["events"][0].pop("emit"),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["webhooks"]["events"][1].update(write="["),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["connections"][0]["flow"].update(after_connect=True),
            ),
            _with(maximal_declarative_manifest, lambda b: b.pop("hosts")),
            _with(
                maximal_declarative_manifest, lambda b: b["endpoints"][0].pop("request")
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["endpoints"][0].update(map="steps.later.body"),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["connections"][1]["flow"]["after_connect"].update(
                    request={"method": "GET", "url": '"https://api.tracker.example/"'}
                ),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["connections"][1]["flow"]["after_connect"].update(
                    map="steps.later.body"
                ),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["endpoints"][0].update(map='{"titles": ['),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["endpoints"][0]["request"].update(url='"https://x" &'),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["endpoints"][0]["request"]["headers"].update(
                    {"x-tracker-token": '"mine"'}
                ),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["endpoints"][0].update(retries=3),
            ),
            _with(maximal_declarative_manifest, _member_request_not_required),
            _with(
                maximal_declarative_manifest,
                lambda b: (
                    b["endpoints"][2].update(
                        requires={"all_of": ["workspace", "profile"]}
                    ),
                    b["endpoints"][2]["steps"][1]["request"].update(
                        connection="profile"
                    ),
                ),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["endpoints"][0]["request"].update(
                    connection={"member": "profile", "installation": "workspace"}
                ),
            ),
            _labelled_on({"member": "profile"}),
            _labelled_on(
                {"member": "profile", "installation": "workspace", "owner": "x"}
            ),
            _labelled_on({"member": "workspace", "installation": "workspace"}),
            _labelled_on({"member": "profile", "installation": "profile"}),
            _with(
                maximal_manifest, lambda b: b["fields"][0].update(actions=["new-link"])
            ),
            _with(maximal_declarative_manifest, lambda b: b["fields"][0].pop("list")),
            _with(
                maximal_declarative_manifest,
                lambda b: b["fields"][0].update(actions=["gone"]),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: b["fields"][0].update(on=["post", "task"]),
            ),
            _with(
                maximal_declarative_manifest,
                lambda b: (
                    b["actions"][0].pop("endpoint"),
                    b["actions"][0].update(params=["number"]),
                ),
            ),
            # An identity is refused here, at the one moment somebody can still fix
            # it: downstream, a bad address resolves to nothing and a fire somebody
            # was waiting on is dropped without a word.
            _with(
                maximal_manifest,
                lambda b: b["endpoints"][1].update(
                    identity={"kind": "issue", "key": ["nothing_returned"]}
                ),
            ),
            _with(
                maximal_manifest,
                lambda b: b["endpoints"][1].update(
                    returns=[{"key": "numbers", "type": "int", "list": True}],
                    identity={"kind": "issue", "key": ["numbers"]},
                ),
            ),
            _with(
                maximal_manifest,
                lambda b: b["endpoints"][0].update(
                    identity={"kind": "issue", "key": ["count"]}
                ),
            ),
            # A vendor setup writes each answer once, and a secret only to a secret
            # field, which the settings form would otherwise show.
            *(
                _with(
                    maximal_manifest,
                    lambda b, values=values: b["vendor"]["setup"].update(values=values),
                )
                for values in (
                    {"client_id": "pem"},
                    {"client_id": "client_id", "private_key": "client_id"},
                    {"nothing": "id"},
                    {"client_id": "token"},
                    {},
                )
            ),
        ],
        [
            "container-hosts",
            "container-map",
            "container-after-connect-request",
            "declarative-schedule-calls-no-hook",
            "declarative-pages",
            "declarative-write-scope",
            "declarative-moderator-scope",
            "declarative-admin-scope",
            "declarative-plugin-scope",
            "container-top-level-scopes",
            "container-action-without-endpoint",
            "container-action-write",
            "container-schedule-write",
            "declarative-action-names-nothing",
            "declarative-action-names-an-emission",
            "declarative-action-write-does-not-parse",
            "declarative-schedule-without-write",
            "declarative-schedule-names-a-write",
            "declarative-schedule-read-not-by-the-installation",
            "declarative-schedule-a-connections-id",
            "event-row-emits-and-writes-nothing",
            "event-row-emit-without-map",
            "event-row-map-without-emit",
            "event-row-write-does-not-parse",
            "declarative-after-connect-hook",
            "declarative-no-hosts",
            "declarative-no-request",
            "declarative-reads-a-later-step",
            "after-connect-request-and-steps",
            "after-connect-reads-a-later-step",
            "declarative-map-does-not-parse",
            "declarative-url-does-not-parse",
            "declarative-sets-the-credential",
            "unknown-endpoint-term",
            "member-connection-not-in-requires",
            "member-connection-the-installation-may-make",
            "connection-per-actor-on-a-read",
            "connection-per-actor-not-for-each-actor",
            "connection-per-actor-not-an-actor",
            "connection-per-actor-community-for-the-member",
            "connection-per-actor-members-for-the-installation",
            "container-element-actions",
            "element-actions-on-a-field-not-a-list",
            "element-action-not-declared",
            "element-action-not-where-the-field-is",
            "action-params-without-an-endpoint",
            "identity-names-nothing-returned",
            "identity-names-a-list",
            "identity-on-a-read",
            "setup-secret-to-plain",
            "setup-twice",
            "setup-undeclared",
            "setup-unknown",
            "setup-empty",
        ],
        strict=True,
    )
}


def test_an_automation_step_says_only_what_its_endpoint_has():
    """Each of these would reach the automation editor as a step that can't be
    read in somebody's language, filled in or called."""

    def refuses(change, match: str) -> None:
        body = maximal_manifest()
        trigger, edit = body["automations"]["steps"]
        endpoints = {endpoint["id"]: endpoint for endpoint in body["endpoints"]}
        change(edit, trigger, endpoints)
        with pytest.raises(ListingDefinitionError, match=match):
            normalize_listing_definition("plugin", body)

    def field(step, position: int, **terms) -> None:
        step["fields"][position].update(terms)

    refuses(lambda e, t, d: e["label"].pop("de"), "no words in de")
    refuses(
        lambda e, t, d: d[EDIT_ENDPOINT]["params"][2]["label"].pop("fr"),
        "no words in fr",
    )
    refuses(
        lambda e, t, d: d[EDIT_ENDPOINT]["returns"][0].pop("label"),
        "result 'number'",
    )
    refuses(lambda e, t, d: e.update(endpoint="plugin.acme.tracker.no"), "declared")
    refuses(lambda e, t, d: (e.clear(), e.update(t)), "share an endpoint")
    refuses(lambda e, t, d: d[EDIT_ENDPOINT].pop("public"), "not public")
    refuses(lambda e, t, d: e["fields"].pop(0), "requires 'number'")
    refuses(lambda e, t, d: e["fields"].append({"key": "no"}), "no such value")
    refuses(lambda e, t, d: field(e, 1, max=3), "max does not fit")
    refuses(lambda e, t, d: field(e, 0, min=10), "min is greater")
    refuses(lambda e, t, d: field(t, 0, from_above=[{"output": "x"}]), "from_above")
    refuses(lambda e, t, d: field(e, 2, paired_with="body"), "both are lists")
    refuses(
        lambda e, t, d: field(
            e, 1, from_above=[{"output": "x", "with": {"number": "1"}}]
        ),
        "not a value that parameter takes",
    )
    refuses(lambda e, t, d: e["at_least_one"].append("number"), "at_least_one")
    refuses(
        lambda e, t, d: t["fields"][1]["options_from"].update(endpoint=EDIT_ENDPOINT),
        "does not read",
    )
    refuses(
        lambda e, t, d: d[READ_ENDPOINT].pop("public"),
        "menu comes from an endpoint that is not public",
    )
    refuses(
        lambda e, t, d: d[READ_ENDPOINT]["params"][0]["options_from"].update(
            {"with": {"scope": "x"}}
        ),
        "twice",
    )
    refuses(
        lambda e, t, d: d[EDIT_ENDPOINT]["params"][0].update(clearable=True),
        "never cleared",
    )


def test_one_plugin_is_one_kind_and_says_only_what_its_kind_says():
    """A plug-in is a container or declarative, never both, and a declarative
    plug-in's expressions parse and read only the steps before them. A
    declarative plug-in asks only for read scopes and has no pages; its actions
    name a write, a change, or both; its schedules make a read as the
    installation; and an event row emits, writes, or both. Only a declarative
    plug-in's list field offers actions on its elements, each declared and
    offered wherever the field is, and an action asks for the params of an
    endpoint it names. A request on a member's connection is one its endpoint
    requires and the installation does not make; a request naming a
    connection per actor names one for each of its actors, the member's own
    for the member and the community's for the installation. An endpoint is
    closed: a misspelt term is refused, not dropped."""
    accepted = []
    for case, body in ONE_KIND_REFUSALS.items():
        try:
            normalize_listing_definition("plugin", body, public_id=DECLARATIVE_ID)
        except ListingDefinitionError:
            continue
        accepted.append(case)
    assert not accepted, accepted

    # A declarative manifest's endpoints are namespaced under the listing's
    # public id, since there is no service block to name it.
    with pytest.raises(ListingDefinitionError):
        normalize_listing_definition("plugin", maximal_declarative_manifest())
    with pytest.raises(ListingDefinitionError):
        normalize_listing_definition(
            "plugin", maximal_declarative_manifest(), public_id="acme.other"
        )

    # A read made as the member carries the member's own credential, and one
    # made as the installation the community's, as a write's does.
    body = maximal_declarative_manifest()
    body["endpoints"][0]["actors"] = ["member", "installation"]
    per_actor = {"member": "profile", "installation": "workspace"}
    body["endpoints"][0]["request"]["connection"] = per_actor
    normalized = normalize_listing_definition("plugin", body, public_id=DECLARATIVE_ID)
    assert normalized["endpoints"][0]["request"]["connection"] == per_actor
