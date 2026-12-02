"""The pure decision behind a plug-in's installation calls.

Everything else in this module reaches a database, and the endpoint tests hold
that. What is worth pinning separately is the predicate that decides whether an
install belongs to the calling plug-in — it is the whole of the isolation between
one plug-in's credentials and another's.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

from app.services.tenant.plugin_channels import owns_install, set_connection_state

SHOP_UID = "TESTAPP0000001"


def _registration(public_id: str = "tests.shop", listing_uid: str | None = SHOP_UID):
    return SimpleNamespace(public_id=public_id, listing_uid=listing_uid)


def _plugin(
    *,
    listing_uid: str = SHOP_UID,
    service_id: str = "tests.shop",
    plugin_kind: str = "service",
):
    return SimpleNamespace(
        id=1,
        guild_id=2,
        listing_uid=listing_uid,
        listing_version="1.0.0",
        name="Shop",
        enabled=True,
        plugin_kind=plugin_kind,
        definition={
            "plugin_kind": plugin_kind,
            "service": {"public_id": service_id},
            "connections": [],
        },
        config={},
        secret_fields={},
        config_state="unverified",
        config_state_detail=None,
        updated_at=datetime.now(UTC),
    )


def test_an_install_is_ours_only_by_its_listing_and_service():
    """A registration re-pointed at a listing still cannot reach installs whose
    pinned definition names a different plug-in; an embed or a tool instance
    has no service behind it, so no registration speaks for it; a definition
    with no service block is a declarative plug-in, named by its listing."""
    declarative = {"plugin_kind": "service", "hosts": ["api.test"]}
    ours = _plugin()
    ours.definition = declarative
    theirs = _plugin(listing_uid="TESTAPP0000002")
    theirs.definition = declarative
    cases = {
        "matching uid and service": (_plugin(), _registration(), True),
        "another listing's": (
            _plugin(listing_uid="TESTAPP0000002"),
            _registration(),
            False,
        ),
        "pinning another service": (
            _plugin(service_id="tests.other"),
            _registration(),
            False,
        ),
        "registration naming no listing": (
            _plugin(),
            _registration(listing_uid=None),
            False,
        ),
        "not a service": (_plugin(plugin_kind="embed"), _registration(), False),
        "declarative, its listing's": (ours, _registration(), True),
        "declarative, another listing's": (theirs, _registration(), False),
    }
    for case, (plugin, registration, want) in cases.items():
        assert owns_install(plugin, registration) is want, case


def test_a_connections_recovery_clears_only_its_own_verdict():
    """``foo`` working again says nothing about ``foo_bar``, whose name it
    begins."""
    plugin = SimpleNamespace(
        config={}, config_state="unverified", config_state_detail=None, updated_at=None
    )

    assert set_connection_state(plugin, "foo_bar", "removed")
    assert not set_connection_state(plugin, "foo", "ok")
    assert (plugin.config_state, plugin.config_state_detail) == (
        "invalid",
        "foo_bar_removed",
    )

    assert set_connection_state(plugin, "foo_bar", "ok")
    assert (plugin.config_state, plugin.config_state_detail) == ("ok", None)
