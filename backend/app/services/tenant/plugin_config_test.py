"""Holding what a guild typed into a plug-in's connection form.

The load-bearing property is custody: a secret goes in, is stored encrypted, and
the only thing that ever comes back out through a read is *whether* it is there.
So the tests assert on both halves — that the value round-trips for the one
caller entitled to it, and that the presence map carries no trace of it.

The rest is validation against the *pinned* definition. Types are checked
exactly rather than coerced, because a form that turns ``true`` into ``1`` for
an int field has silently accepted something the plug-in never declared it would
receive.
"""

import pytest

from app.core.encryption import SALT_PLUGIN_CONFIG, decrypt_field
from app.core.messages import GuildPluginMessages
from app.services.tenant.plugin_config import (
    GRANT,
    MAX_SECRET_VALUE_LENGTH,
    PluginConfigError,
    apply_connection_values,
    connection_id_for_ref,
    decrypt_connection_secrets,
    guild_connection_ref,
    has_value_map,
    is_satisfied,
    needs_configuration,
    prune_to_definition,
    runs_vendor_flow,
)


def _field(key: str, field_type: str, **extra) -> dict:
    return {"key": key, "type": field_type, "label": {"en": key}, **extra}


ADMIN_CONNECTION = {
    "id": "admin",
    "scope": "static",
    "label": {"en": "Admin API"},
    "fields": [
        _field("shop_domain", "string", required=True),
        _field("admin_token", "secret", required=True),
        _field("base_url", "url"),
        _field("page_size", "int"),
        _field("sandbox", "bool"),
        _field("region", "select", options=["eu", "us"]),
    ],
}

MEMBER_CONNECTION = {
    "id": "github",
    "scope": "interactive",
    "label": {"en": "GitHub"},
    "flow": {
        "type": "oauth2",
        "authorize_url": "https://github.test/login/oauth/authorize",
        "token_url": "https://github.test/login/oauth/access_token",
        "client_id": "{vendor.client_id}",
        "after_connect": True,
    },
    "fields": [_field("login", "string", managed=True)],
}

#: A guild-wide credential obtained rather than typed.
#:
#: The vendor authorizes an organization through a page of its own, so an admin
#: is sent there and the plug-in writes down what came back. Same scope as
#: ``ADMIN_CONNECTION`` — one credential for everybody — and a different way of
#: arriving at one.
WORKSPACE_CONNECTION = {
    "id": "workspace",
    "scope": "static",
    "label": {"en": "Organization"},
    "flow": {
        "type": "oauth2",
        "authorize_url": "https://github.test/login/oauth/authorize",
        "token_url": "https://github.test/login/oauth/access_token",
        "client_id": "{vendor.client_id}",
        "install_url": "https://github.test/apps/x/installations/new",
        "after_connect": True,
    },
    "fields": [_field("owner", "string", required=True, managed=True)],
}

DEFINITION = {
    "plugin_kind": "service",
    "connections": [ADMIN_CONNECTION, MEMBER_CONNECTION],
}


class _Install:
    """Just enough of a ``GuildPlugin`` row for the handle helpers."""

    def __init__(self, refs=None):
        self.connection_refs = refs if refs is not None else {}


def _apply(submitted: dict, *, current=None, secrets=None, **kwargs):
    return apply_connection_values(
        ADMIN_CONNECTION,
        submitted,
        current=current or {},
        current_secrets=secrets or {},
        **kwargs,
    )


VALID = {"shop_domain": "example.test", "admin_token": "shpat_abc"}


def test_a_lent_connection_is_given_a_new_grant_at_each_save():
    """Its borrowers tell a connection saved again from the one they checked,
    whatever values it holds; a connection that lends nothing has no grant."""
    lent = {**ADMIN_CONNECTION, "lend": True}
    first, _ = apply_connection_values(lent, VALID, current={}, current_secrets={})
    again, _ = apply_connection_values(lent, VALID, current=first, current_secrets={})
    assert first[GRANT] and again[GRANT] and first[GRANT] != again[GRANT]
    assert GRANT not in _apply(VALID)[0]

    # A save that takes all of it back leaves nothing, the grant with it; a
    # connect brings a grant however few values it holds.
    _, sealed = apply_connection_values(lent, VALID, current={}, current_secrets={})
    cleared = {"shop_domain": None, "admin_token": None}
    assert apply_connection_values(
        lent, cleared, current=again, current_secrets=sealed
    ) == ({}, {})
    connected, _ = apply_connection_values(
        {**lent, "fields": []}, {}, current={}, current_secrets={}, allow_managed=True
    )
    assert connected[GRANT]

    # A version that still lends keeps the grant; one that stops drops it.
    stored = {"admin": {"shop_domain": "example.test", GRANT: "g", "expires_at": 1}}
    kept, _, _ = prune_to_definition({"connections": [lent]}, stored, {})
    assert kept == {"admin": {"shop_domain": "example.test", GRANT: "g"}}
    dropped, _, _ = prune_to_definition({"connections": [ADMIN_CONNECTION]}, stored, {})
    assert dropped == {"admin": {"shop_domain": "example.test"}}


def test_a_secret_is_held_encrypted_and_its_presence_is_all_a_read_shows():
    """Fernet carries a random IV, so the same value stored twice is not the
    same bytes, which is why a stored secret cannot be compared for equality
    from outside."""
    config, secrets = _apply(VALID)
    assert "shpat_abc" not in secrets["admin_token"]
    assert decrypt_field(secrets["admin_token"], SALT_PLUGIN_CONFIG) == "shpat_abc"
    assert decrypt_connection_secrets(secrets) == {"admin_token": "shpat_abc"}
    assert _apply(VALID)[1]["admin_token"] != secrets["admin_token"]

    # A form that renders part of a connection must not wipe the rest.
    config, secrets = _apply(
        {"base_url": "https://example.test"}, current=config, secrets=secrets
    )
    assert config["shop_domain"] == "example.test"
    assert "admin_token" in secrets

    # Clearing a secret removes the ciphertext, and no capability outlives its
    # credential: the same read on the next fetch, rather than a cached yes.
    config, secrets = _apply({"admin_token": None}, current=config, secrets=secrets)
    assert secrets == {}
    assert has_value_map(ADMIN_CONNECTION, config, secrets)["admin_token"] is False
    assert (
        needs_configuration(DEFINITION, {"admin": config}, {"admin": secrets}) is True
    )

    # PEM private keys are legitimate credentials for several vendors, so the
    # secret cap is not the plain-field cap; past it a secret is refused
    # rather than cut.
    pem = "-" * 3_000
    _, secrets = _apply({**VALID, "admin_token": pem})
    assert decrypt_field(secrets["admin_token"], SALT_PLUGIN_CONFIG) == pem
    with pytest.raises(PluginConfigError) as exc:
        _apply({**VALID, "admin_token": "x" * (MAX_SECRET_VALUE_LENGTH + 1)})
    assert exc.value.code == GuildPluginMessages.CONFIG_VALUE_TOO_LONG


def test_a_value_is_checked_against_what_its_field_declared():
    # A managed field is written by a flow and not a form.
    with pytest.raises(PluginConfigError) as exc:
        apply_connection_values(
            MEMBER_CONNECTION,
            {"login": "alice"},
            current={},
            current_secrets={},
        )
    assert exc.value.code == GuildPluginMessages.CONFIG_MANAGED_FIELD
    config, _ = apply_connection_values(
        MEMBER_CONNECTION,
        {"login": "alice"},
        current={},
        current_secrets={},
        allow_managed=True,
    )
    assert config["login"] == "alice"

    # The reserved keys a flow keeps its tokens under are no field of the
    # connection, and nothing writes them through a form.
    with pytest.raises(PluginConfigError) as exc:
        apply_connection_values(
            MEMBER_CONNECTION,
            {"access_token": "gho_x"},
            current={},
            current_secrets={},
            allow_managed=True,
        )
    assert exc.value.code == GuildPluginMessages.CONFIG_UNKNOWN_FIELD

    for submitted in [
        {"page_size": True},  # a bool is not a whole number
        {"page_size": "10"},  # nor is a string that looks like one
        {"sandbox": "true"},
        {"sandbox": 1},
        {"region": "apac"},
        {"base_url": "ftp://example.test"},
        {"base_url": "example.test"},
        {"shop_domain": "   "},
        {"shop_domain": 5},
    ]:
        with pytest.raises(PluginConfigError) as exc:
            _apply({**VALID, **submitted})
        assert exc.value.code == GuildPluginMessages.CONFIG_INVALID_VALUE, submitted

    # Values are trimmed.
    config, _ = _apply({**VALID, "shop_domain": "  example.test  "})
    assert config["shop_domain"] == "example.test"


def test_a_connection_is_satisfied_by_presence_wherever_its_values_came_from():
    """Nobody types anything into a flow-filled connection, and it is still
    unfinished until the flow has run: the settings page says an admin still
    has something to do, and what they have to do is press Connect."""
    connection = {
        "id": "x",
        "scope": "interactive",
        "fields": [_field("token", "secret")],
    }
    assert is_satisfied(connection, {}, {}) is False
    assert is_satisfied(connection, {}, {"token": "ct"}) is True

    bare = {**MEMBER_CONNECTION, "fields": []}
    assert is_satisfied(bare, {}, {}) is False
    assert is_satisfied(bare, {}, {"access_token": "sealed"}) is True

    definition = {"plugin_kind": "service", "connections": [WORKSPACE_CONNECTION]}
    assert needs_configuration(definition, {}, {}) is True
    assert (
        needs_configuration(definition, {"workspace": {"owner": "acme"}}, {}) is False
    )


def test_an_upgrade_keeps_only_what_the_new_definition_declares():
    """A value cannot outlive the field it was typed into, and that has to
    reach fields rather than stopping at connections — a version that keeps a
    connection but drops one of its fields would otherwise leave the value
    stored, and a non-secret one would keep appearing in the install's detail.
    """
    narrowed = {
        "plugin_kind": "service",
        "connections": [
            {**ADMIN_CONNECTION, "fields": [_field("shop_domain", "string")]}
        ],
    }
    config, secrets, dropped = prune_to_definition(
        narrowed,
        {"admin": {"shop_domain": "example.test", "page_size": 50}},
        {"admin": {"admin_token": "ciphertext"}},
    )
    assert config == {"admin": {"shop_domain": "example.test"}}
    assert secrets == {}
    assert dropped == set()

    # A dropped connection is reported for revocation.
    config, _secrets, dropped = prune_to_definition(
        {"plugin_kind": "service", "connections": [ADMIN_CONNECTION]},
        {"admin": {"shop_domain": "example.test"}, "gone": {"key": "value"}},
        {},
    )
    assert config == {"admin": {"shop_domain": "example.test"}}
    assert dropped == {"gone"}

    # A connection that keeps everything is untouched.
    stored = {"admin": {"shop_domain": "example.test", "page_size": 50}}
    config, _, dropped = prune_to_definition(DEFINITION, stored, {})
    assert config == stored
    assert dropped == set()

    # The reserved keys are no declared field, and pruning must not take a
    # flow's tokens with it.
    config, secrets, dropped = prune_to_definition(
        {"connections": [MEMBER_CONNECTION, WORKSPACE_CONNECTION]},
        {"workspace": {"owner": "acme", "expires_at": 1, "stray": "x"}},
        {"workspace": {"access_token": "sealed", "refresh_token": "sealed"}},
    )
    assert config == {"workspace": {"owner": "acme", "expires_at": 1}}
    assert secrets == {
        "workspace": {"access_token": "sealed", "refresh_token": "sealed"}
    }
    assert dropped == set()


def test_a_declared_flow_runs_and_a_guild_flow_is_joined_by_its_handle():
    """The scope says whose credential comes back; the ``flow`` says whether a
    vendor is involved in getting it. A guild-wide connection may have one, and
    an admin running an organization-wide install is the case it exists for."""
    assert runs_vendor_flow(MEMBER_CONNECTION) is True
    assert runs_vendor_flow(WORKSPACE_CONNECTION) is True
    assert runs_vendor_flow(ADMIN_CONNECTION) is False
    assert runs_vendor_flow(None) is False

    # A handle is minted once per connection and kept: reconnecting writes over
    # one connection rather than making a second, and the JSONB column is
    # reassigned rather than changed in place, since SQLAlchemy tracks it by
    # identity.
    held = {}
    install = _Install(held)
    first = guild_connection_ref(install, "workspace")
    other = guild_connection_ref(install, "billing")
    assert first and first != other
    assert install.connection_refs == {"workspace": first, "billing": other}
    assert guild_connection_ref(install, "workspace") == first
    assert held == {}

    # A handle resolves only to the connection it names. ``None`` is also the
    # ordinary answer for a member's handle, which lives on a row of its own.
    assert connection_id_for_ref(install, first) == "workspace"
    assert connection_id_for_ref(install, "gcr_invented") is None
    assert connection_id_for_ref(install, "") is None
    assert connection_id_for_ref(_Install(), first) is None
