"""What a listing may declare, and what it is refused for.

These are pure-function tests: no database, no session, nothing to seed. The
validator is the whole boundary between a manifest someone wrote and a document
this build stores and later hands to a guild, so most of what matters is
expressed as "this is refused, by name" and "what is stored is canonical".

Three properties get the most attention, because they are the ones an
implementation could quietly lose:

* a definition never carries an address — only paths, joined later to a base URL
  the deployment supplies;
* what a manifest *declares* and what it *ships* cannot disagree;
* content this build assigns no meaning to (widget modules, sample rows, the
  automation block) is bounded and stored verbatim, never interpreted.
"""

import copy
import re
from collections.abc import Callable, Iterable
from typing import Any

from app.services.marketplace import service_plugins
from app.services.marketplace.definitions import (
    LISTING_SOURCES,
    ListingDefinitionError,
    PluginTag,
    normalize_listing_definition,
    normalize_publisher,
    plugin_tag,
    plugin_widget_type,
    published_by_us,
    reserved_prefix_problem,
)


def _label(text: str = "A label") -> dict[str, str]:
    return {"en": text}


#: What an operator supplies for the vendor client, as a manifest declares it.
VENDOR = {
    "label": {"en": "Widget vendor"},
    "fields": [
        {"key": "client_id", "type": "string", "required": True, "label": {"en": "Id"}},
        {"key": "client_secret", "type": "secret", "label": {"en": "Secret"}},
        {"key": "app_slug", "type": "string", "label": {"en": "Slug"}},
    ],
}

#: A flow Initiative runs, naming the vendor's client.
FLOW = {
    "type": "oauth2",
    "authorize_url": "https://vendor.test/oauth/authorize",
    "token_url": "https://vendor.test/oauth/token",
    "client_id": "{vendor.client_id}",
    "client_secret": "{vendor.client_secret}",
    "after_connect": True,
}


def _managed(key: str = "owner") -> dict:
    return {"key": key, "type": "string", "label": _label(), "managed": True}


def _service(**overrides) -> dict:
    """A minimal service plug-in: declares nothing, ships nothing, and is valid.

    A plug-in with no local features is a legitimate install — an integration that
    exists to give an external system a foothold in a guild has nothing to
    render — so the smallest valid manifest is the right starting point.
    """
    definition = {
        "plugin_kind": "service",
        "service": {"public_id": "tests.widget-co", "protocol": 1},
        "features": [],
    }
    definition.update(overrides)
    return definition


def _normalize(**overrides) -> dict:
    return normalize_listing_definition("plugin", _service(**overrides))


def _overrides(overrides: dict) -> dict:
    return _normalize(**overrides)


def _not_refused(
    build: Callable[[Any], object], cases: Iterable[tuple[Any, str]]
) -> list:
    """Each case ``build`` does not refuse for the problem beside it, and what it did."""
    missed = []
    for case, problem in cases:
        try:
            build(case)
        except ListingDefinitionError as error:
            if re.search(problem, str(error)) is None:
                missed.append((case, problem, str(error)))
        else:
            missed.append((case, problem, "accepted"))
    return missed


def test_a_publisher_is_one_name_kept_as_written():
    assert normalize_publisher("  Widget Co  ") == "Widget Co"
    assert not _not_refused(
        normalize_publisher,
        [
            (None, "publisher is required"),
            ("   ", "publisher"),
            # It is rendered on one line beside the listing; a value carrying
            # its own line breaks is refused rather than displayed however it
            # lands.
            ("Widget Co\nby someone else", "single line"),
            ("W" * 500, "publisher"),
        ],
    )


def test_only_a_built_in_may_use_the_reserved_namespace():
    """``core.*`` names listings shipped in this repository."""
    assert reserved_prefix_problem("core.project-health", source="builtin") is None
    for source in sorted(LISTING_SOURCES - {"builtin"}):
        problem = reserved_prefix_problem("core.impostor", source=source)
        assert problem is not None and "reserved" in problem, source
    # 'coreutils.x' is somebody else's publisher, not the reserved one.
    for source in sorted(LISTING_SOURCES):
        assert reserved_prefix_problem("widgetco.thing", source=source) is None
        assert reserved_prefix_problem("coreutils.x", source=source) is None


def test_who_publishes_it():
    """Built-ins, and the registry's listings under this project's prefix."""
    for source, public_id, expected in [
        ("builtin", "core.project-health", True),
        ("registry", "beyonders-studio.github", True),
        ("registry", "acme.github", False),
        ("registry", "beyonders-studioco.github", False),
        ("operator", "beyonders-studio.github", False),
        ("local", "beyonders-studio.github", False),
    ]:
        assert published_by_us(source, public_id) is expected, (source, public_id)


def test_a_plugin_says_what_it_is():
    assert not _not_refused(
        lambda definition: normalize_listing_definition("plugin", definition),
        [
            ({"plugin_kind": "daemon"}, "unknown plug-in kind"),
            (_service(service={}), "service.public_id"),
            (_service(service={"public_id": "noslug"}), "publisher"),
            (
                _service(service={"public_id": "tests.widget-co", "protocol": 99}),
                "protocol",
            ),
        ],
    )
    # The protocol defaults to the one this build speaks.
    definition = normalize_listing_definition(
        "plugin",
        {
            "plugin_kind": "service",
            "service": {"public_id": "tests.widget-co"},
            "features": [],
        },
    )
    assert definition["service"]["protocol"] == 1


def test_a_declaration_and_a_manifest_body_cannot_disagree():
    """In either direction, and an empty block is not a block.

    A block that is present but empty describes nothing. Storing it would be a
    second shape meaning "none" — and one the feature cross-check could read
    differently from the way it was stored.
    """
    emission = {"id": "plugin.tests.widget-co.thing-happened", "direction": "emit"}
    assert not _not_refused(
        _overrides,
        [
            ({"features": ["widgets"]}, "is declared but"),
            ({"features": ["telemetry"]}, "unknown feature"),
            ({"endpoints": [emission]}, "is not declared"),
            ({"features": ["endpoints"], "endpoints": []}, "is declared but"),
        ],
    )
    assert "endpoints" not in _normalize(endpoints=[])

    # A plug-in may offer no local features.
    definition = _normalize()
    assert definition["features"] == []
    assert "widgets" not in definition

    # Features are stored in a stable order.
    definition = _normalize(
        features=["endpoints", "pages", "endpoints"],
        endpoints=[emission],
        pages=[{"id": "main", "path": "/page", "name": _label()}],
    )
    assert definition["features"] == ["endpoints", "pages"]


def test_a_connection_that_cannot_work_is_refused():
    shop = {
        "id": "shop",
        "scope": "static",
        "label": _label(),
        "fields": [{"key": "token", "type": "secret", "label": _label()}],
    }
    assert not _not_refused(
        lambda connections: _normalize(vendor=VENDOR, connections=connections),
        [
            *(
                ([{"id": "account", "label": _label(), **connection}], problem)
                for connection, problem in [
                    ({"scope": "static", "fields": []}, "at least one field"),
                    ({"scope": "global"}, "unknown scope"),
                    ({"scope": "interactive"}, "declares a flow"),
                    # The plug-in no longer runs a flow of its own: a connection
                    # naming only where the plug-in's page was has no flow.
                    (
                        {"scope": "interactive", "connect_path": "/connect"},
                        "declares a flow",
                    ),
                    # A flow's values come from the plug-in's after_connect
                    # hook; a typed field would be one nobody fills in.
                    (
                        {
                            "scope": "static",
                            "flow": FLOW,
                            "fields": [
                                {"key": "token", "type": "secret", "label": _label()}
                            ],
                        },
                        "only managed values",
                    ),
                    (
                        {
                            "scope": "interactive",
                            "flow": {**FLOW, "after_connect": False},
                            "fields": [_managed("login")],
                        },
                        "after_connect",
                    ),
                    # An install page belongs on the guild's connection only.
                    (
                        {
                            "scope": "interactive",
                            "flow": {**FLOW, "install_url": "https://vendor.test/i"},
                            "fields": [_managed("login")],
                        },
                        "install page",
                    ),
                    (
                        {
                            "scope": "static",
                            "fields": [
                                {
                                    "key": "token",
                                    "type": "certificate",
                                    "label": _label(),
                                }
                            ],
                        },
                        "unknown field type",
                    ),
                    (
                        {
                            "scope": "static",
                            "fields": [
                                {"key": "region", "type": "select", "label": _label()}
                            ],
                        },
                        "at least one option",
                    ),
                    *(
                        (
                            {
                                "scope": "interactive",
                                "flow": FLOW,
                                "fields": [_managed(key)],
                            },
                            "is reserved for",
                        )
                        for key in ("access_token", "removed_at", "account_label")
                    ),
                ]
            ),
            ([shop, dict(shop)], "share the id"),
        ],
    )


def test_a_flow_is_kept_as_declared_unless_it_cannot_run():
    def connect(flow: dict, scope: str = "interactive", field: str = "login") -> dict:
        [connection] = _normalize(
            vendor=VENDOR,
            connections=[
                {
                    "id": "account",
                    "scope": scope,
                    "label": _label(),
                    "flow": flow,
                    "fields": [_managed(field)],
                }
            ],
        )["connections"]
        return connection

    connection = connect({**FLOW, "revoke": "hook", "scopes": ["read"]})
    assert connection["flow"] == {
        **FLOW,
        "revoke": "hook",
        "scopes": ["read"],
        "pkce": True,
        "authorize_params": {},
    }
    assert "connect_path" not in connection

    # An admin runs the vendor's install once, for the whole guild: nothing
    # about it is per-member, so the scope stays static and the flow is how
    # the value arrives.
    connection = connect(
        {**FLOW, "install_url": "https://vendor.test/apps/{vendor.app_slug}/install"},
        scope="static",
        field="owner",
    )
    assert connection["flow"]["install_url"].endswith("/{vendor.app_slug}/install")
    assert connection["fields"][0]["managed"] is True

    # A value in the query of an address with no path is not in its host.
    connection = connect({**FLOW, "authorize_url": "https://vendor.test?as={login}"})
    assert connection["flow"]["authorize_url"] == "https://vendor.test?as={login}"

    assert not _not_refused(
        lambda change: connect({**FLOW, **change}),
        [
            ({"authorize_url": "http://vendor.test/oauth"}, "https address"),
            ({"client_id": "{vendor.nope}"}, "vendor block does not declare"),
            (
                {"token_url": "https://vendor.test/{tenant}/token"},
                "not a field of this connection",
            ),
            ({"token_url": "https://{login}.vendor.test/token"}, "into its host"),
            (
                {"authorize_url": "https://{vendor.app_slug}.vendor.test/oauth"},
                "into its host",
            ),
            ({"revoke": "rfc7009"}, "revoke_url"),
            ({"revoke": "github_grant"}, "revoke_url"),
            ({"revoke": "telegram"}, "unknown revoke"),
            ({"type": "saml"}, "unknown type"),
        ],
    )


def test_a_flow_fills_a_store_host_from_a_setting():
    """A vendor that gives each customer an address of their own: the flow
    names the store's setting, filled into one of the plug-in's ``*.``
    hosts."""

    def connect(flow: dict, scope: str = "static") -> dict:
        [connection] = normalize_listing_definition(
            "plugin",
            {
                "plugin_kind": "service",
                "features": [],
                "hosts": ["*.shop.test", "api.vendor.test"],
                "vendor": VENDOR,
                "settings": [{"key": "shop", "type": "string", "label": _label()}],
                "connections": [
                    {
                        "id": "store",
                        "scope": scope,
                        "label": _label(),
                        "flow": {**FLOW, **flow},
                        "fields": [_managed()],
                    }
                ],
            },
            public_id="tests.widget-co",
        )["connections"]
        return connection["flow"]

    store = {
        "after_connect": {
            "request": {"method": "GET", "url": '"https://api.vendor.test/shop"'},
            "map": '{"values": {"owner": response.body.name}}',
        },
        "authorize_url": "https://{settings.shop}.shop.test/a?grant_options[]=per-user",
        "token_url": "https://{settings.shop}.shop.test/oauth/token?expiring=1",
        "authorize_params": {"as": "{settings.shop}"},
        "install_url": "https://apps.vendor.test/{settings.shop}",
    }
    flow = connect(store)
    assert {key: flow[key] for key in store} == store
    assert not _not_refused(
        lambda change: connect({**store, **change}),
        [
            ({"token_url": "https://{settings.shop}.vendor.test/t"}, "into its host"),
            ({"token_url": "https://a{settings.shop}.shop.test/t"}, "into its host"),
            ({"token_url": "https://{settings.shop}.{owner}.shop.test/t"}, "host"),
            ({"authorize_url": "https://{settings.nope}.shop.test/a"}, "not one of"),
            ({"client_id": "{settings.shop}"}, "only a flow.s authorization"),
            (
                {
                    "revoke": "rfc7009",
                    "revoke_url": "https://{settings.shop}.shop.test",
                },
                "only a flow.s authorization",
            ),
        ],
    )


def test_a_connection_is_borrowed_from_a_plugin_of_the_same_publisher():
    """A borrowed connection holds only what its after_connect answers, and
    names another plug-in of the same publisher, which the plug-in asks to
    call."""

    def borrow(change: dict | None = None, *, scopes=("plugins:tests.store",)):
        connection = {
            "id": "store",
            "scope": "static",
            "label": _label(),
            "fields": [_managed("domain")],
            "after_connect": True,
            "borrow": {"plugin": "tests.store", "connection": "store"},
            **(change or {}),
        }
        service = {
            "public_id": "tests.widget-co",
            "protocol": 1,
            "scopes": list(scopes),
        }
        [cleaned] = _normalize(
            service=service, vendor=VENDOR, connections=[connection]
        )["connections"]
        return cleaned

    assert borrow()["borrow"] == {"plugin": "tests.store", "connection": "store"}
    assert borrow({"fields": []})["fields"] == []
    assert not _not_refused(
        borrow,
        [
            (
                {"scope": "interactive", "flow": FLOW, "after_connect": False},
                "borrowed connection is static",
            ),
            ({"flow": FLOW, "after_connect": False}, "no flow of its own"),
            (
                {
                    "token": {
                        "type": "jwt_bearer",
                        "exchange_url": "https://vendor.test/token",
                        "iss": "{vendor.client_id}",
                        "key": "{vendor.client_secret}",
                    }
                },
                "no token of its own",
            ),
            (
                {"fields": [{"key": "k", "type": "secret", "label": _label()}]},
                "only the managed values",
            ),
            ({"fields": [], "after_connect": False}, "sets after_connect"),
            ({"lend": True}, "not lent again"),
            ({"borrow": {"plugin": "tests.widget-co", "connection": "x"}}, "not one"),
            (
                {"borrow": {"plugin": "other.store", "connection": "x"}},
                "same publisher",
            ),
            ({"borrow": {"plugin": "tests.store"}}, "borrow.connection"),
        ],
    )
    assert not _not_refused(
        lambda scopes: borrow(scopes=scopes), [((), "plugins:tests.store")]
    )


def test_only_a_static_connection_is_lent():
    def lend(scope: str) -> dict:
        [connection] = _normalize(
            vendor=VENDOR,
            connections=[
                {
                    "id": "store",
                    "scope": scope,
                    "label": _label(),
                    "flow": FLOW,
                    "fields": [_managed()],
                    "lend": True,
                }
            ],
        )["connections"]
        return connection

    assert lend("static")["lend"] is True
    assert not _not_refused(lend, [("interactive", "lent connection is static")])


def test_a_minted_token_belongs_to_a_guild_connection():
    def mint(scope: str = "static", **change) -> dict:
        token = {
            "type": "jwt_bearer",
            "exchange_url": "https://vendor.test/{owner}/token",
            "iss": "{vendor.client_id}",
            "key": "{vendor.client_secret}",
            **change,
        }
        [connection] = _normalize(
            vendor=VENDOR,
            connections=[
                {
                    "id": "workspace",
                    "scope": scope,
                    "label": _label(),
                    "flow": FLOW,
                    "fields": [_managed()],
                    "token": token,
                }
            ],
        )["connections"]
        return connection["token"]

    assert mint() == {
        "type": "jwt_bearer",
        "exchange_url": "https://vendor.test/{owner}/token",
        "iss": "{vendor.client_id}",
        "key": "{vendor.client_secret}",
        "alg": "RS256",
        "lifetime": 540,
    }

    # Its exchange body is an object or an expression.
    for body in (
        {"permissions": {"issues": "write"}, "repositories": ["{owner}"]},
        '{"permissions": connection.owner = "acme" ? {"members": "read"}}',
    ):
        assert mint(exchange_body=body)["exchange_body"] == body
    assert not _not_refused(
        lambda change: mint(**change),
        [
            ({"scope": "interactive"}, "static connection"),
            (
                {"exchange_body": {"repositories": ["{repo}"]}},
                "not a field of this connection",
            ),
            (
                {"exchange_body": {"app": "{vendor.nope}"}},
                "vendor block does not declare",
            ),
            (
                {"exchange_body": '{"permissions": {"issues": "write"}'},
                "does not parse",
            ),
            ({"exchange_body": ["{owner}"]}, "must be an object"),
        ],
    )


def _shop() -> tuple[list[dict], dict]:
    """A shop an admin types in, which the plug-in checks, signing its webhooks
    with a secret of its own."""
    connections = [
        {
            "id": "shop",
            "scope": "static",
            "label": _label(),
            "fields": [
                {"key": "url", "type": "url", "label": _label(), "required": True},
                {"key": "key", "type": "secret", "label": _label()},
                _managed("store_id"),
                {**_managed("hook_secret"), "type": "secret"},
            ],
            "after_connect": True,
        },
        {
            "id": "workspace",
            "scope": "static",
            "label": _label(),
            "flow": FLOW,
            "fields": [_managed()],
        },
    ]
    webhooks = {
        "verify": {
            "scheme": "hmac_sha256",
            "header": "X-Shop-Signature",
            "encoding": "base64",
            "secret": "{hook_secret}",
        },
        "dedup": "X-Shop-Delivery",
        "route": {
            "header": "x-shop-store",
            "connection": "shop",
            "field": "store_id",
        },
    }
    return connections, webhooks


def test_a_community_connection_says_what_follows_it():
    """A setup the plug-in's hook walks the seat through, and a read drawn
    under the connection: both kept on a community connection of a container
    plug-in, and refused where nothing could act on them."""
    read = "plugin.tests.widget-co.sync-state"
    endpoints = [
        {
            "id": read,
            "direction": "read",
            "returns": [{"key": "synced", "type": "bool"}],
        },
        {"id": "plugin.tests.widget-co.sync", "direction": "write"},
    ]

    def connection(**extra) -> dict:
        return {
            "id": "store",
            "scope": "static",
            "label": _label(),
            "fields": [{"key": "token", "type": "secret", "label": _label()}],
            **extra,
        }

    [stored] = _normalize(
        vendor=VENDOR,
        features=["endpoints"],
        endpoints=endpoints,
        connections=[
            connection(setup={"label": _label("Sync the store")}, summary=read)
        ],
    )["connections"]
    assert stored["setup"] == {"label": {"en": "Sync the store"}}
    assert stored["summary"] == read

    assert not _not_refused(
        lambda extra: _normalize(
            vendor=VENDOR,
            features=["endpoints"],
            endpoints=endpoints,
            connections=[connection(**extra)],
        ),
        [
            ({"setup": {}}, "label"),
            ({"summary": "plugin.tests.widget-co.sync"}, "answers reads on"),
            ({"summary": "plugin.tests.other.sync-state"}, "must start with"),
            (
                {
                    "scope": "interactive",
                    "flow": FLOW,
                    "fields": [_managed("login")],
                    "setup": {"label": _label()},
                },
                "static connection",
            ),
        ],
    )
    # A declarative plug-in has no hook to ask.
    assert not _not_refused(
        lambda extra: normalize_listing_definition(
            "plugin",
            {
                "plugin_kind": "service",
                "features": [],
                "hosts": ["api.vendor.test"],
                "connections": [connection(**extra)],
            },
            public_id="tests.widget-co",
        ),
        [({"setup": {"label": _label()}}, "no setup hook")],
    )


def test_webhooks_route_by_a_static_field_under_a_secret_it_can_hold():
    webhooks = {
        "verify": {
            "scheme": "hmac_sha256",
            "header": "X-Hub-Signature-256",
            "prefix": "sha256=",
            "encoding": "hex",
            "secret": "{vendor.client_secret}",
        },
        "dedup": "X-GitHub-Delivery",
        "route": {
            "path": "installation.id",
            "connection": "workspace",
            "field": "owner",
        },
    }
    connections = [
        {
            "id": "workspace",
            "scope": "static",
            "label": _label(),
            "flow": FLOW,
            "fields": [_managed()],
        },
        {
            "id": "account",
            "scope": "interactive",
            "label": _label(),
            "flow": FLOW,
            "fields": [_managed("login")],
        },
    ]
    kept = _normalize(vendor=VENDOR, connections=connections, webhooks=webhooks)
    assert kept["webhooks"] == webhooks

    def changed(change: tuple[dict, dict]) -> dict:
        verify, route = change
        hooks = copy.deepcopy(webhooks)
        hooks["verify"].update(verify)
        hooks["route"].update(route)
        return _normalize(vendor=VENDOR, connections=connections, webhooks=hooks)

    assert not _not_refused(
        changed,
        [
            (({"secret": "{vendor.nope}"}, {}), "verify.secret"),
            (({"secret": "x{vendor.client_secret}"}, {}), "verify.secret"),
            (({}, {"connection": "account"}), "not a static connection"),
            (({}, {"field": "login"}), "not a field of the connection"),
            (({"header": "X-Sig nature"}, {}), "not allowed"),
        ],
    )

    # A typed connection the plug-in checks signs its own webhooks, with a
    # secret its after_connect returns.
    connections, webhooks = _shop()
    kept = _normalize(vendor=VENDOR, connections=connections, webhooks=webhooks)
    assert kept["connections"][0]["after_connect"] is True
    assert "after_connect" not in kept["connections"][1]
    assert kept["webhooks"]["verify"]["secret"] == "{hook_secret}"

    def shop(change: Callable[[list, dict], object]) -> dict:
        connections, webhooks = _shop()
        change(connections, webhooks)
        return _normalize(vendor=VENDOR, connections=connections, webhooks=webhooks)

    assert not _not_refused(
        shop,
        [
            # A typed secret.
            (lambda c, w: w["verify"].update(secret="{key}"), "verify.secret"),
            # A managed value that is not a secret.
            (lambda c, w: w["verify"].update(secret="{store_id}"), "verify.secret"),
            # Another connection's field.
            (lambda c, w: w["verify"].update(secret="{owner}"), "verify.secret"),
            (lambda c, w: c[0].pop("after_connect"), "which it does not call"),
            (lambda c, w: c[1].update(after_connect=True), "a flow names its own"),
            (lambda c, w: c[0].update(after_connect="yes"), "true or false"),
        ],
    )


def test_a_connection_and_its_vendor_are_stored_canonically():
    definition = _normalize(vendor=VENDOR)
    assert definition["vendor"] == {
        "fields": [
            {**field, "required": field.get("required") is True}
            for field in VENDOR["fields"]
        ],
        "label": VENDOR["label"],
    }
    assert not _not_refused(
        lambda vendor: _normalize(vendor=vendor),
        [
            (
                {"fields": [{"key": "n", "type": "int", "label": _label()}]},
                "vendor field",
            )
        ],
    )

    definition = _normalize(
        connections=[
            {
                "id": "shop",
                "scope": "static",
                "label": _label("Storefront"),
                "access_hint": {"api": "Storefront API", "scopes": ["read_items"]},
                "fields": [
                    {
                        "key": "token",
                        "type": "secret",
                        "required": True,
                        "managed": True,
                        "label": _label("Token"),
                        # An admin types a credential once; there is no list.
                        "list": True,
                    }
                ],
                "after_connect": True,
                "unexpected": "dropped",
            }
        ]
    )
    assert definition["connections"] == [
        {
            "id": "shop",
            "scope": "static",
            "label": {"en": "Storefront"},
            "fields": [
                {
                    "key": "token",
                    "type": "secret",
                    "required": True,
                    "label": {"en": "Token"},
                    "managed": True,
                }
            ],
            "after_connect": True,
            "access_hint": {"api": "Storefront API", "scopes": ["read_items"]},
        }
    ]


#: The id the fixtures below read, spelled once. Namespaced under the fixture
#: plug-in's own service id, which is what every endpoint id has to be.
READ_ID = "plugin.tests.widget-co.orders"

#: An emission's id.
EMIT_ID = "plugin.tests.widget-co.order-created"


def _with_source(**endpoint_overrides) -> dict:
    """A service plug-in with one connection and one read endpoint that needs it."""
    endpoint = {
        "id": READ_ID,
        "direction": "read",
        "requires": {"all_of": ["shop"]},
    }
    endpoint.update(endpoint_overrides)
    return _normalize(
        features=["endpoints"],
        connections=[
            {
                "id": "shop",
                "scope": "static",
                "label": _label(),
                "fields": [{"key": "token", "type": "secret", "label": _label()}],
            }
        ],
        endpoints=[endpoint],
    )


def test_a_schedule_runs_every_five_minutes_to_a_day():
    schedules = [
        {"id": "fast", "every": "5m"},
        {"id": "daily", "every": "24h"},
        {"id": "minutes", "every": "1440m"},
    ]
    assert _normalize(schedules=schedules)["schedules"] == schedules
    assert not _not_refused(
        lambda schedules: _normalize(schedules=schedules),
        [
            *(
                ([{"id": "sync", "every": every}], problem)
                for every, problem in [
                    ("4m", "at least 5m"),
                    ("25h", "at most 24h"),
                    ("15", "whole number"),
                    ("1.5h", "whole number"),
                    ("١٥m", "whole number"),
                ]
            ),
            (
                [{"id": "sync", "every": "5m"}, {"id": "sync", "every": "1h"}],
                "share the id",
            ),
        ],
    )


def test_an_endpoint_nobody_could_call_is_refused():
    assert not _not_refused(
        lambda change: _with_source(**change),
        [
            # An id is namespaced under the plug-in: two plug-ins offering
            # `create-issue` would be two different things under one name.
            ({"id": "orders"}, "must start with"),
            ({"id": "plugin.someone.else.orders"}, "must start with"),
            ({"id": "plugin.tests.widget-co."}, "must start with"),
            ({"direction": None}, "direction"),
            ({"direction": "sideways"}, "direction"),
            # A write answers once, so a cache window means nothing on one.
            ({"direction": "write", "cache_ttl_seconds": 60}, "only a read"),
            # Nobody calls an emission, so it carries nothing a caller sends.
            ({"direction": "emit"}, "has no requires"),
            ({"actors": ["nobody"]}, "actors"),
            ({"actors": []}, "no actor"),
            # A credential is held in custody, never restated as a parameter.
            (
                {"params": [{"key": "token", "type": "secret", "label": _label()}]},
                "unknown field type",
            ),
            ({"returns": [{"key": "k", "type": "select"}]}, "unknown type"),
            ({"returns": [{"key": "k", "type": "secret"}]}, "unknown type"),
            (
                {
                    "returns": [
                        {"key": "k", "type": "int"},
                        {"key": "k", "type": "string"},
                    ]
                },
                "share the key",
            ),
            ({"returns": [{"key": "Not An Id", "type": "int"}]}, "key"),
            ({"requires": {"all_of": ["nope"]}}, "unknown connection"),
            ({"requires": {"all_of": ["shop"], "any_of": ["shop"]}}, "exactly one"),
            ({"requires": {"any_of": []}}, "names no connection"),
        ],
    )
    assert not _not_refused(
        lambda endpoints: _normalize(features=["endpoints"], endpoints=endpoints),
        [
            # An emission still has no caller side, labelled or not.
            (
                [
                    {
                        "id": EMIT_ID,
                        "direction": "emit",
                        "label": _label("An order is placed"),
                        "params": [{"key": "x", "type": "string", "label": _label()}],
                    }
                ],
                "no params",
            ),
            # One id, two answers, and which one a caller reaches would depend
            # on iteration order.
            (
                [
                    {"id": EMIT_ID, "direction": "emit"},
                    {"id": EMIT_ID, "direction": "read"},
                ],
                "share the id",
            ),
        ],
    )


def test_an_endpoint_is_stored_canonically():
    """What a consumer reads before it ever makes a call: bounded and stored,
    never interpreted by this build."""
    endpoint = _with_source()["endpoints"][0]
    # A read stores no audience, and an absent label is absent, not empty.
    for key in (
        "visibility",
        "permission",
        "label",
        "description",
        "returns",
        "group",
        "needs_subject",
    ):
        assert key not in endpoint, key

    # Omitting a requirement means always available.
    assert "requires" not in _with_source(requires=None)["endpoints"][0]
    [endpoint] = _with_source(requires={"any_of": ["shop", "shop"]})["endpoints"]
    assert endpoint["requires"] == {"any_of": ["shop"]}
    # A cache window is clamped rather than refused.
    [endpoint] = _with_source(cache_ttl_seconds=10_000_000)["endpoints"]
    assert endpoint["cache_ttl_seconds"] == service_plugins.MAX_CACHE_TTL_SECONDS
    [endpoint] = _with_source(actors=["member", "member"])["endpoints"]
    assert endpoint["actors"] == ["member"]

    [endpoint] = _with_source(
        label=_label("Open issues"), description=_label("Everything still open")
    )["endpoints"]
    assert endpoint["label"] == _label("Open issues")
    assert endpoint["description"] == _label("Everything still open")

    # A return carries a key, a type and optionally a label; several values
    # are flagged rather than typed apart.
    returns = [
        {"key": "count", "type": "int", "label": _label("How many")},
        {"key": "url", "type": "url"},
        {"key": "labels", "type": "string", "list": True},
    ]
    assert _with_source(returns=returns)["endpoints"][0]["returns"] == returns

    # A parameter says whether to send one value or an array; one is the
    # default.
    [endpoint] = _with_source(
        params=[
            {"key": "ids", "type": "int", "label": _label(), "list": True},
            {"key": "id", "type": "int", "label": _label()},
        ]
    )["endpoints"]
    assert endpoint["params"][0]["list"] is True
    assert "list" not in endpoint["params"][1]

    # An emission is kept as declared, and may be labelled: it is the one
    # endpoint chosen from a list without ever being called.
    emission = {"id": EMIT_ID, "direction": "emit"}
    assert _normalize(features=["endpoints"], endpoints=[emission])["endpoints"] == [
        emission
    ]
    [endpoint] = _normalize(
        features=["endpoints"],
        endpoints=[
            {
                **emission,
                "label": _label("An order is placed"),
                "returns": [{"key": "order_id", "type": "int"}],
                "group": "orders",
            }
        ],
    )["endpoints"]
    assert endpoint["label"] == _label("An order is placed")
    assert endpoint["returns"] == [{"key": "order_id", "type": "int"}]
    assert endpoint["group"] == "orders"


#: A widget with nothing bound.
WIDGET = {
    "id": "summary",
    "meta": {"name": {"en": "Sales summary"}},
    "module_source": "export const render = () => ({});",
}


def _bound(direction: str = "read", **change) -> dict:
    """The manifest of a widget bound to one endpoint."""
    return {
        "features": ["endpoints", "widgets"],
        "endpoints": [{"id": READ_ID, "direction": direction}],
        "widgets": [{**WIDGET, "endpoints": [READ_ID], **change}],
    }


def test_a_widget_that_cannot_render_is_refused():
    assert not _not_refused(
        lambda change: _normalize(features=["widgets"], widgets=[{**WIDGET, **change}]),
        [
            ({"meta": {"description": {"en": "no name"}}}, "meta must name"),
            ({"module_source": ""}, "module_source is required"),
            (
                {"module_source": "x" * (service_plugins.MAX_MODULE_SOURCE_BYTES + 1)},
                "larger than",
            ),
            ({"endpoints": [READ_ID]}, "not a declared read endpoint"),
        ],
    )
    assert not _not_refused(
        _overrides,
        [
            # A write and an emission are both real endpoints and neither fills
            # a tile: one changes something and returns, the other is posted
            # somewhere else entirely.
            (_bound("write"), "not a declared read endpoint"),
            (_bound("emit"), "not a declared read endpoint"),
            # An endpoint answers with its declared returns, so a sample is
            # written in them too.
            (_bound(sample_data={READ_ID: [{"n": 1}]}), "sample_data for"),
            (
                _bound(
                    sample_data={
                        READ_ID: {"blob": "x" * service_plugins.MAX_SAMPLE_DATA_BYTES}
                    }
                ),
                "sample_data",
            ),
            (
                {"features": ["widgets"], "widgets": [WIDGET, dict(WIDGET)]},
                "share the id",
            ),
        ],
    )


def test_a_widget_is_stored_as_published():
    """Byte-for-byte: this build measures the module and stores it. What it
    contains is the browser sandbox's business, not this validator's."""
    source = "const render = (d) => ({ kind: 'metric', value: d.length });\n"
    definition = _normalize(
        features=["widgets"], widgets=[{**WIDGET, "module_source": source}]
    )
    assert definition["widgets"][0]["module_source"] == source

    # Sample rows are kept only for declared endpoints.
    definition = _overrides(
        _bound(sample_data={READ_ID: {"n": [1]}, "elsewhere": {"n": [2]}})
    )
    assert definition["widgets"][0]["sample_data"] == {READ_ID: {"n": [1]}}

    # Its type carries its listing, cannot collide with a built-in one, and
    # its id is checked before it is composed.
    from app.services.tenant.dashboard_definition import WIDGET_TYPES

    assert plugin_widget_type("K7M2QX8N4TVB9C", "summary") == (
        "plugin:K7M2QX8N4TVB9C:summary"
    )
    assert plugin_widget_type("K7M2QX8N4TVB9C", "stat") not in WIDGET_TYPES
    assert not _not_refused(
        lambda widget_id: plugin_widget_type("K7M2QX8N4TVB9C", widget_id),
        [("sum:mary", "widget id")],
    )


def _page(**overrides) -> dict:
    page = {
        "id": "orders",
        "path": "/page/orders",
        "permission": "use",
        "name": _label("Orders"),
    }
    page.update(overrides)
    return _normalize(features=["pages"], pages=[page])


def test_a_page_that_cannot_be_drawn_is_refused():
    assert not _not_refused(
        lambda change: _page(**change),
        [
            ({"name": None}, "label"),
            ({"path": "https://widget.test/page/orders"}, "path"),
            ({"capabilities": ["midi"]}, "not a capability"),
            # The platform takes payment on its own screens.
            ({"capabilities": ["payment"]}, "not a capability"),
            # Typed before it is looked up: membership needs a hashable value.
            *(
                ({"capabilities": [value]}, "not a capability")
                for value in ({"camera": True}, ["camera"], 7, None, True)
            ),
            ({"scopes": ["project"]}, "unknown scope"),
            ({"scopes": []}, "nowhere to render"),
            *(
                ({"permission": value}, "permission")
                for value in (True, 1, [], "Not Id")
            ),
        ],
    )


def test_a_page_is_stored_canonically():
    assert _page()["pages"] == [
        {
            "id": "orders",
            "path": "/page/orders",
            "scopes": ["community"],
            "name": {"en": "Orders"},
            "permission": "use",
        }
    ]
    for change, key, stored in [
        ({}, "capabilities", None),
        ({"capabilities": ["clipboard-write"]}, "capabilities", ["clipboard-write"]),
        # Sorted and de-duplicated, so re-publishing produces the same document.
        (
            {"capabilities": ["fullscreen", "clipboard-write", "fullscreen"]},
            "capabilities",
            ["clipboard-write", "fullscreen"],
        ),
        # ``scopes`` is a list: the guild-wide entry, one in each initiative,
        # or both — one page reached from two places.
        ({}, "scopes", ["community"]),
        (
            {"scopes": ["initiative", "community"]},
            "scopes",
            ["community", "initiative"],
        ),
        ({"scopes": ["initiative"]}, "scopes", ["initiative"]),
        ({"scopes": ["community", "community"]}, "scopes", ["community"]),
    ]:
        got = _page(**change)["pages"][0].get(key)
        assert got == stored, (change, got)


#: The write an action runs, spelled once.
WRITE_ID = "plugin.tests.widget-co.create-link"


def _nested(depth: int) -> dict:
    """A field node inside sections, ``depth`` nodes deep."""
    node: dict = {"type": "field", "props": {"field": "demo.link"}}
    for _ in range(depth - 1):
        node = {"type": "section", "children": [node]}
    return node


#: A field's state facet, with one key.
FACET = {"name": _label("Status"), "values": {"open": {"label": _label("Open")}}}


def _items(change=None) -> dict:
    """A plug-in with a field, an action and a part on tasks, and the write the
    action runs. ``change`` edits the manifest before it is published."""
    body = _service(
        features=["endpoints", "fields", "parts", "actions"],
        endpoints=[
            {"id": WRITE_ID, "direction": "write"},
            {"id": READ_ID, "direction": "read"},
        ],
        fields=[
            {"key": "demo.link", "name": _label("Demo"), "kind": "link", "on": ["task"]}
        ],
        actions=[
            {
                "id": "new-link",
                "name": _label("New link"),
                "endpoint": WRITE_ID,
                "on": ["task"],
            }
        ],
        parts=[
            {
                "id": "demo",
                "name": _label("Demo"),
                "on": ["task"],
                "tree": {
                    "type": "section",
                    "children": [
                        {"type": "field", "props": {"field": "demo.link"}},
                        {"type": "button", "props": {"action": "new-link"}},
                    ],
                },
            }
        ],
    )
    if change is not None:
        change(body)
    return normalize_listing_definition("plugin", body)


def test_fields_parts_and_actions_are_stored_canonically():
    """What a plug-in adds to items: each declared once, every part a tree
    Initiative can draw on every kind it is offered on, every action a write."""
    definition = _items(
        lambda b: b["fields"][0].update(
            on=["task", "post"],
            list=True,
            states={
                "status": {
                    **FACET,
                    "values": {
                        "open": {"label": _label("Open"), "tone": "positive"},
                        "shut": {"label": _label("Shut"), "colour": "red"},
                    },
                }
            },
        )
    )
    assert definition["fields"] == [
        {
            "key": "demo.link",
            "name": {"en": "Demo"},
            "kind": "link",
            "on": ["post", "task"],
            "list": True,
            "states": {
                "status": {
                    "name": {"en": "Status"},
                    "values": {
                        "open": {"label": {"en": "Open"}, "tone": "positive"},
                        "shut": {"label": {"en": "Shut"}},
                    },
                }
            },
        }
    ]
    # Stored only when it is a list.
    assert (
        "list" not in _items(lambda b: b["fields"][0].update(list=False))["fields"][0]
    )
    assert definition["actions"] == [
        {
            "id": "new-link",
            "name": {"en": "New link"},
            "endpoint": WRITE_ID,
            "on": ["task"],
            "menu": False,
        }
    ]
    assert definition["parts"] == [
        {
            "id": "demo",
            "name": {"en": "Demo"},
            "on": ["task"],
            "tree": {
                "type": "section",
                "children": [
                    {"type": "field", "props": {"field": "demo.link"}},
                    {"type": "button", "props": {"action": "new-link"}},
                ],
            },
        }
    ]

    # A parameter the endpoint requires is sent once the action asks the
    # reader for it.
    def asking(body: dict) -> None:
        body["endpoints"][0]["params"] = [
            {"key": "x", "type": "string", "label": _label(), "required": True},
            {"key": "y", "type": "int", "label": _label()},
        ]
        body["actions"][0]["params"] = ["y", "x"]

    assert _items(asking)["actions"][0]["params"] == ["y", "x"]

    # A tree at its bounds is kept.
    widest = {
        "type": "section",
        "children": [
            {"type": "value", "props": {"field": "demo.link"}}
            for _ in range(service_plugins.MAX_PART_NODES - 1)
        ],
    }
    for tree in (widest, _nested(service_plugins.MAX_PART_DEPTH)):
        items = _items(lambda b, tree=tree: b["parts"][0].update(tree=tree))
        assert items["parts"][0]["tree"] == tree


def test_what_the_sdk_refuses_is_refused_here():
    """Fields, parts and actions, re-checked as the SDK's validator checks them."""
    assert not _not_refused(
        _items,
        [
            (lambda b: b["fields"].append(b["fields"][0]), "two fields share the key"),
            (lambda b: b["parts"].append(b["parts"][0]), "two parts share the id"),
            (
                lambda b: b["actions"].append(b["actions"][0]),
                "two actions share the id",
            ),
            (lambda b: b["fields"][0].update(key="Demo"), "lowercase letter"),
            (lambda b: b["fields"][0].update(key="1demo"), "lowercase letter"),
            (lambda b: b["fields"][0].update(kind="colour"), "kind must be one of"),
            (lambda b: b["fields"][0].update(on=["wiki_page"]), "not an item kind"),
            (lambda b: b["fields"][0].update(on=[]), "names no item kind"),
            (lambda b: b["fields"][0].update(list="yes"), "true or false"),
            (
                lambda b: b["fields"][0].update(
                    states={
                        f"f{index}": FACET
                        for index in range(service_plugins.MAX_FACETS + 1)
                    }
                ),
                f"more than {service_plugins.MAX_FACETS} facets",
            ),
            (
                lambda b: b["fields"][0].update(
                    states={
                        "status": {
                            **FACET,
                            "values": {
                                f"k{index}": {"label": _label()}
                                for index in range(service_plugins.MAX_FACET_VALUES + 1)
                            },
                        }
                    }
                ),
                f"more than {service_plugins.MAX_FACET_VALUES} keys",
            ),
            (
                lambda b: b["fields"][0].update(
                    states={"status": {**FACET, "values": {"open": {}}}}
                ),
                "must carry a label",
            ),
            (
                lambda b: b["fields"][0].update(
                    states={
                        "status": {
                            **FACET,
                            "values": {"open": {"label": _label(), "tone": "loud"}},
                        }
                    }
                ),
                "tone must be one of",
            ),
            (lambda b: b["actions"][0].update(on=["task", "task"]), "twice"),
            (lambda b: b["actions"][0].update(endpoint=READ_ID), "a read endpoint"),
            (
                lambda b: b["endpoints"][0].update(
                    params=[
                        {
                            "key": "x",
                            "type": "string",
                            "label": _label(),
                            "required": True,
                        }
                    ]
                ),
                "requires 'x', which the action does not ask the reader for",
            ),
            (
                lambda b: b["actions"][0].update(
                    endpoint="plugin.tests.widget-co.missing"
                ),
                "does not declare",
            ),
            (lambda b: b["actions"][0].update(menu="yes"), "true or false"),
            (
                lambda b: b["actions"][0].update(params=["colour"]),
                "'colour' is not a parameter of",
            ),
            (
                lambda b: b.update(
                    settings=[
                        {
                            "key": "prefix",
                            "type": "string",
                            "label": _label(),
                            "assigned": "community_name",
                        }
                    ]
                ),
                "only a unique setting's value is assigned",
            ),
            (
                lambda b: b.update(
                    help={"en": "x" * (service_plugins.MAX_HELP_LENGTH + 1)}
                ),
                "help in 'en' is longer than",
            ),
            (
                lambda b: b["parts"][0].update(tree={"type": "image"}),
                "type must be one of",
            ),
            (
                lambda b: b["parts"][0]["tree"].update(style="bold"),
                "not a term of the contract",
            ),
            (
                lambda b: b["parts"][0]["tree"].update(props={"colour": "red"}),
                "not a prop of a section",
            ),
            (
                lambda b: b["parts"][0].update(
                    tree={"type": "stack", "props": {"direction": "diagonal"}}
                ),
                "direction must be one of",
            ),
            (
                lambda b: b["parts"][0].update(
                    tree={"type": "text", "props": {"text": _label(), "tone": "loud"}}
                ),
                "tone must be one of",
            ),
            (
                lambda b: b["parts"][0].update(
                    tree={"type": "value", "props": {"field": "demo.other"}}
                ),
                "not one of this manifest's fields",
            ),
            (
                lambda b: b["parts"][0].update(
                    tree={"type": "button", "props": {"action": "other"}}
                ),
                "not one of this manifest's actions",
            ),
            (
                lambda b: b["parts"][0].update(on=["post", "task"]),
                "'demo.link' is not offered on post",
            ),
            (
                lambda b: (
                    b["fields"][0].update(on=["post", "task"]),
                    b["parts"][0].update(on=["post", "task"]),
                ),
                "'new-link' is not offered on post",
            ),
            (
                lambda b: b["parts"][0].update(
                    tree=_nested(service_plugins.MAX_PART_DEPTH + 1)
                ),
                "nested deeper than",
            ),
            (
                lambda b: b["parts"][0]["tree"].update(
                    children=[
                        {"type": "value", "props": {"field": "demo.link"}}
                        for _ in range(service_plugins.MAX_PART_NODES)
                    ]
                ),
                f"more than {service_plugins.MAX_PART_NODES} nodes",
            ),
            (
                lambda b: b.update(
                    fields=[
                        {
                            "key": f"k{index}",
                            "name": _label(),
                            "kind": "text",
                            "on": ["task"],
                        }
                        for index in range(service_plugins.MAX_FIELDS + 1)
                    ]
                ),
                "holds more than",
            ),
            (
                lambda b: b.update(features=["endpoints", "fields", "actions"]),
                "parts is present",
            ),
        ],
    )


def test_a_definition_keeps_only_its_terms_and_holds_no_address():
    """A plug-in says which route, and the deployment's registration says where.
    The one kind of address it may hold is its vendor's, in a flow Initiative
    runs."""
    definition = _normalize(
        default_name="Widget Co",
        surprise="dropped",
        base_url="https://widget.test",
    )
    assert set(definition) == {"plugin_kind", "service", "features", "default_name"}

    definition = _normalize(
        features=["endpoints", "pages"],
        service={
            "public_id": "tests.widget-co",
            "protocol": 1,
            "default_url": "http://widget.test:8100",
        },
        connections=[
            {
                "id": "shop",
                "scope": "interactive",
                "label": _label(),
                "flow": {**FLOW, "after_connect": False},
            }
        ],
        vendor=VENDOR,
        endpoints=[{"id": READ_ID, "direction": "read"}],
        pages=[
            {
                "id": "orders",
                "path": "/page/orders",
                "name": _label(),
                "url": "https://widget.test/page/orders",
            }
        ],
    )
    rendered = repr(definition)
    assert "http://" not in rendered
    assert "widget.test" not in rendered
    assert "default_url" not in definition["service"]


def test_a_definition_over_its_caps_is_refused_not_truncated():
    # Each widget is under the per-module cap; together they are not.
    module = "x" * (service_plugins.MAX_MODULE_SOURCE_BYTES - 1)
    widgets = [
        {
            "id": f"w{index}",
            "meta": {"name": {"en": f"Widget {index}"}},
            "module_source": module,
        }
        for index in range(service_plugins.MAX_WIDGETS)
    ]
    pages = [
        {"id": f"e{index}", "path": f"/page/{index}", "name": _label()}
        for index in range(service_plugins.MAX_PAGES + 1)
    ]
    assert not _not_refused(
        _overrides,
        [
            (
                {"features": ["widgets"], "widgets": widgets},
                "service plug-in definition",
            ),
            ({"features": ["pages"], "pages": pages}, "more than"),
        ],
    )


LOOKUP_ID = "plugin.tests.widget-co.boards"


def _with_option_source(source: dict, *, siblings: list | None = None) -> dict:
    """A read whose parameter draws its values from a second read."""
    return _normalize(
        features=["endpoints"],
        endpoints=[
            {
                "id": LOOKUP_ID,
                "direction": "read",
                "returns": [
                    {"key": "ids", "type": "string", "list": True},
                    {"key": "names", "type": "string", "list": True},
                    {"key": "total", "type": "int"},
                ],
                "params": [{"key": "owner", "type": "string", "label": _label()}],
            },
            {
                "id": READ_ID,
                "direction": "read",
                "params": (siblings or [])
                + [
                    {
                        "key": "board",
                        "type": "string",
                        "label": _label(),
                        "options_from": source,
                    }
                ],
            },
        ],
    )


def test_a_parameter_draws_its_values_from_a_read_that_resolves():
    """A repository, a channel, a board: the set differs per install, so a
    parameter names the read that answers. A source that resolves to nothing
    would fail silently at the far end, in a form that draws an empty menu."""
    org = [{"key": "org", "type": "string", "label": _label()}]
    source = {
        "endpoint": LOOKUP_ID,
        "key": "ids",
        "label_key": "names",
        "needs": {"owner": "org"},
    }
    cleaned = _with_option_source(source, siblings=org)
    assert cleaned["endpoints"][1]["params"][1]["options_from"] == source

    # It may name a source it sends nothing to.
    cleaned = _with_option_source({"endpoint": LOOKUP_ID, "key": "ids"})
    assert "needs" not in cleaned["endpoints"][1]["params"][0]["options_from"]

    assert not _not_refused(
        lambda case: _with_option_source(case[0], siblings=case[1]),
        [
            (
                ({"endpoint": "plugin.other.co.boards", "key": "ids"}, None),
                "not declared",
            ),
            (({"endpoint": LOOKUP_ID, "key": "nope"}, None), "is not returned by"),
            (({"endpoint": LOOKUP_ID, "key": "total"}, None), "is a single value"),
            (
                ({"endpoint": LOOKUP_ID, "key": "ids", "needs": {"nope": "org"}}, org),
                "does not take",
            ),
            (
                (
                    {"endpoint": LOOKUP_ID, "key": "ids", "needs": {"owner": "board"}},
                    None,
                ),
                "being filled in",
            ),
            (
                (
                    {"endpoint": LOOKUP_ID, "key": "ids", "needs": {"owner": "org"}},
                    None,
                ),
                "does not declare",
            ),
        ],
    )

    # A write cannot fill in a form.
    assert not _not_refused(
        lambda endpoints: _normalize(features=["endpoints"], endpoints=endpoints),
        [
            (
                [
                    {"id": LOOKUP_ID, "direction": "write"},
                    {
                        "id": READ_ID,
                        "direction": "read",
                        "params": [
                            {
                                "key": "board",
                                "type": "string",
                                "label": _label(),
                                "options_from": {"endpoint": LOOKUP_ID, "key": "ids"},
                            }
                        ],
                    },
                ],
                "does not read",
            )
        ],
    )


def test_a_pack_names_its_art_in_the_marketplace():
    from app.services.marketplace.media import media_path

    def pack(**decoration) -> dict:
        return normalize_listing_definition(
            "profile_pack",
            {
                "schema_version": 1,
                "kind": "profile_pack",
                "decorations": [
                    {"id": "acme.star", "slot": "banner", "name": "Star", **decoration}
                ],
            },
        )

    image = media_path("b" * 64)
    assert pack(image=image)["decorations"][0]["image"] == image
    # A pack without art keeps the shape it was published in.
    assert "image" not in pack()["decorations"][0]
    assert not _not_refused(
        lambda image: pack(image=image),
        [("https://example.invalid/star.png", "image")],
    )


def test_plugin_tag_is_what_a_reader_meets_first():
    for definition, tag in [
        ({"plugin_kind": "tool"}, PluginTag.tool),
        (
            {"plugin_kind": "tool_instance", "tool": "calendar"},
            PluginTag.community_tool,
        ),
        (
            {"plugin_kind": "service", "pages": [{"id": "p"}], "connections": [{}]},
            PluginTag.page,
        ),
        (
            {"plugin_kind": "service", "connections": [{}], "widgets": [{}]},
            PluginTag.connection,
        ),
        ({"plugin_kind": "service", "fields": [{}]}, PluginTag.add_on),
        ({"plugin_kind": "service"}, PluginTag.add_on),
    ]:
        assert plugin_tag(definition) is tag, definition
