"""Tests for the plug-in service registration service.

A registration is stated, not discovered: nothing here calls a plug-in. Its plug-in
facts come from its listing, whatever the source; its deployment facts from
the operator.
"""

import json

import httpx2
import pytest
from fastapi import HTTPException
from sqlmodel import select

from app.core.config import settings
from app.core.messages import PluginServiceMessages
from app.models.platform.plugin_service_registration import (
    LISTING_STATED_FIELDS,
    PluginServiceRegistration,
)
from app.models.platform.publisher import Publisher
from app.services.marketplace import registrations as service
from app.services.marketplace.catalog import CatalogError, upsert_listing
from app.services.marketplace.registration_lookup import load_registrations
from app.services.marketplace.vendor_values import load_vendor_values
from app.testing import (
    create_guild,
    create_plugin_service_registration,
    create_user,
    run_release,
    sample_plugin_jwks,
    set_beta_communities,
)
from app.testing.fake_vendor import declarative_plugin
from app.testing.tool_plugins import counters_tool_manifest
from app.testing.tuf_repository import service_plugin_definition

#: Where the deployment calls the plug-in.
BASE_URL = "http://127.0.0.1:9100"
#: A plug-in served over https, for the key set address.
HTTPS_BASE_URL = "https://widgets.example.com"
#: A public address for the same plug-in, standing in for what a reverse proxy
#: publishes while ``BASE_URL`` stays the address the deployment itself calls.
PAGE_ORIGIN = "https://widgets.example.com"
#: The catalog listing the plug-in speaks for.
LISTING_UID = "K7M2QX8N4TVB9C"


@pytest.fixture(autouse=True)
def _signing_key(monkeypatch):
    """The plug-in platform requires its own keypair; these tests are about the
    registry rather than the fail-closed path, so give it one."""
    monkeypatch.setattr(
        settings,
        "PLUGIN_PLATFORM_SIGNING_PRIVATE_KEY_PEM",
        "-----BEGIN PRIVATE KEY-----",
    )


def _ed25519_jwk(kid: str) -> dict:
    """A usable public JWK, generated rather than pasted so the test asserts on
    the parser rather than on one frozen key."""
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from jwt.algorithms import OKPAlgorithm

    key = ed25519.Ed25519PrivateKey.generate()
    jwk = json.loads(OKPAlgorithm.to_jwk(key.public_key()))
    jwk["kid"] = kid
    return jwk


def _keyless() -> dict:
    jwk = _ed25519_jwk("dropped")
    del jwk["kid"]
    return jwk


def _private_jwk() -> dict:
    """The column is served in full to the owner's settings, so it holds the
    half that is meant to be read."""
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from jwt.algorithms import OKPAlgorithm

    jwk = json.loads(OKPAlgorithm.to_jwk(ed25519.Ed25519PrivateKey.generate()))
    jwk["kid"] = "pasted-the-whole-key"
    return jwk


def _other_curve_jwk(kind: str) -> dict:
    """A plug-in signs with Ed25519; any other key is refused when registered,
    not when it first fails to authenticate."""
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    from jwt.algorithms import ECAlgorithm, RSAAlgorithm

    if kind == "rsa":
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    else:
        key = ec.generate_private_key(ec.SECP256R1())
        jwk = json.loads(ECAlgorithm.to_jwk(key.public_key()))
    jwk["kid"] = "not-ed25519"
    return jwk


def test_what_an_operator_states_is_held_to_its_shape():
    accepted = []
    for case, value in {
        "no-kid": {"keys": [_keyless()]},
        "shared-kid": {"keys": [_ed25519_jwk("same"), _ed25519_jwk("same")]},
        "private": {"keys": [_private_jwk()]},
        "rsa": {"keys": [_other_curve_jwk("rsa")]},
        "p-256": {"keys": [_other_curve_jwk("p-256")]},
        "symmetric": {
            "keys": [{"kid": "shared", "kty": "oct", "k": "c2hhcmVkLXNlY3JldA"}]
        },
        "empty": {"keys": []},
        "not-a-list": {"keys": "not-a-list"},
        "unknown-kty": {"keys": [{"kid": "k", "kty": "banana"}]},
        "not-an-object": {"keys": ["not-an-object"]},
        "no-keys": {"no_keys_member": True},
    }.items():
        try:
            service.normalize_jwks(value)
        except HTTPException as error:
            if (error.status_code, error.detail) == (
                400,
                PluginServiceMessages.INVALID_JWKS,
            ):
                continue
        accepted.append(case)
    assert not accepted, accepted

    assert service.normalize_base_url("http://127.0.0.1:9100/") == (
        "http://127.0.0.1:9100"
    )
    assert service.normalize_origin("https://app.example.com/") == (
        "https://app.example.com"
    )
    for bad in ("ftp://x", "http://", "http://h?a=b", "not-a-url"):
        with pytest.raises(HTTPException):
            service.normalize_base_url(bad)
    for bad in ("https://app.example.com/path", "*", "https://"):
        with pytest.raises(HTTPException):
            service.normalize_origin(bad)

    # The origin list holds browser origins, so it is derived from the address
    # a browser uses — the wire surface only when the plug-in answers on one.
    assert service.normalize_origins(None, browser_base=BASE_URL) == [BASE_URL]
    assert service.normalize_origins(None, browser_base=f"{PAGE_ORIGIN}/plugins/x") == [
        PAGE_ORIGIN
    ]

    # The page origin is held to base_url's shape, since it stands in for it —
    # a deployment publishing a plug-in under a path prefix says so here too.
    assert service.normalize_page_origin(f"{PAGE_ORIGIN}/auto/") == (
        f"{PAGE_ORIGIN}/auto"
    )
    for bad in ("ftp://x", "http://", "https://h#frag", "not-a-url"):
        with pytest.raises(HTTPException) as excinfo:
            service.normalize_page_origin(bad)
        assert excinfo.value.detail == PluginServiceMessages.INVALID_PAGE_ORIGIN


async def _create(session, **overrides):
    fields = {"public_id": "acme.widgets", "base_url": BASE_URL, **overrides}
    return await service.create_registration(session, **fields)


async def test_a_registration_is_created_once_under_its_publisher(session):
    await _create(session)
    with pytest.raises(HTTPException) as excinfo:
        await _create(session)
    assert excinfo.value.status_code == 409
    assert excinfo.value.detail == PluginServiceMessages.DUPLICATE_PUBLIC_ID

    # A new prefix gets an unverified publisher.
    row = await _create(session, public_id="newpub.widgets")
    publisher = await session.get(Publisher, row.publisher_id)
    assert publisher is not None
    assert publisher.prefix == "newpub"
    assert publisher.verified is False
    assert publisher.enabled is True

    # A registration under a switched-off publisher joins it switched off.
    session.add(Publisher(prefix="offpub", display_name="Off", enabled=False))
    await session.commit()
    row = await _create(session, public_id="offpub.widgets")
    publisher = await session.get(Publisher, row.publisher_id)
    assert publisher.enabled is False
    snapshot = (await load_registrations(force=True))["offpub.widgets"]
    assert snapshot.suspended is False
    assert snapshot.live is False


async def test_a_registration_is_live_with_a_key_set_from_its_own_origin(session):
    await _create(session, public_id="acme.keyless")
    await _create(
        session,
        public_id="acme.keyed",
        jwks={"keys": [_ed25519_jwk("acme.keyed-1")]},
    )
    await _create(
        session,
        public_id="acme.published",
        base_url=HTTPS_BASE_URL,
        jwks_uri=f"{HTTPS_BASE_URL}/.well-known/jwks.json",
    )
    # Each one's service says which release it runs.
    for public_id in ("acme.keyless", "acme.keyed", "acme.published"):
        await run_release(session, public_id)
    snapshots = await load_registrations(force=True)
    assert snapshots["acme.keyless"].live is False
    assert snapshots["acme.keyed"].live is True
    assert snapshots["acme.published"].live is True

    # A key set address is https on the plug-in's own origin.
    for jwks_uri in (
        # Not https.
        "http://widgets.example.com/jwks.json",
        # Another host.
        "https://keys.example.net/jwks.json",
        # Another port.
        "https://widgets.example.com:8443/jwks.json",
        # A query.
        "https://widgets.example.com/jwks.json?v=1",
    ):
        with pytest.raises(HTTPException) as excinfo:
            await _create(
                session,
                public_id="acme.refused",
                base_url=HTTPS_BASE_URL,
                jwks_uri=jwks_uri,
            )
        assert excinfo.value.detail == PluginServiceMessages.INVALID_JWKS_URI, jwks_uri

    # Moving the base address rechecks the key set address.
    row = await _create(
        session,
        public_id="acme.moving",
        base_url=HTTPS_BASE_URL,
        jwks_uri=f"{HTTPS_BASE_URL}/jwks.json",
    )
    with pytest.raises(HTTPException) as excinfo:
        await service.update_registration(
            session, row.id, base_url="https://elsewhere.example.com"
        )
    assert excinfo.value.detail == PluginServiceMessages.INVALID_JWKS_URI
    cleared = await service.update_registration(session, row.id, jwks_uri="")
    assert cleared.jwks_uri is None

    # Keys are provisioned, rotated and cleared.
    key_set = {"keys": [_ed25519_jwk("acme.shopify-1")]}
    row = await _create(session, public_id="acme.rotating", jwks=key_set)
    assert row.jwks == key_set
    rotated = {"keys": [_ed25519_jwk("acme.shopify-2")]}
    updated = await service.update_registration(session, row.id, jwks=rotated)
    assert updated.jwks == rotated
    cleared = await service.update_registration(session, row.id, jwks={})
    assert cleared.jwks is None

    # An operator's own origin list survives a move.
    row = await _create(
        session,
        public_id="acme.chosen",
        allowed_origins=["https://chosen.example.com"],
    )
    updated = await service.update_registration(
        session, row.id, page_origin=PAGE_ORIGIN
    )
    assert updated.allowed_origins == ["https://chosen.example.com"]


def _serving(*documents: dict):
    """A transport answering each fetch with the next document, the last one
    from then on."""
    fetched: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        fetched.append(str(request.url))
        return httpx2.Response(
            200, json=documents[min(len(fetched), len(documents)) - 1]
        )

    return fetched, httpx2.MockTransport(handler)


def _renamed(key_set: dict, kid: str) -> dict:
    return {"keys": [{**key_set["keys"][0], "kid": kid}]}


async def test_connect_pins_only_the_key_set_it_showed(session, monkeypatch):
    base_url = "https://127.0.0.1:9443"
    key_set = {"keys": [_ed25519_jwk("acme.pinned-1")]}
    _fetched, transport = _serving(key_set)
    row = await _create(
        session,
        public_id="acme.pinned",
        base_url=base_url,
        jwks_uri=f"{base_url}/.well-known/jwks.json",
    )
    (shown,) = await service.published_keys(session, row.id, transport=transport)
    connected = await service.connect_registration(
        session, row.id, keys=[shown], transport=transport
    )
    assert connected.jwks == key_set
    # Verified against the pinned set alone, with nothing fetched for a kid
    # it does not hold.
    assert connected.jwks_uri is None

    # A key renamed since it was shown is refused, and the old set kept.
    shown_set = {"keys": [_ed25519_jwk("acme.renamed-1")]}
    _fetched, transport = _serving(shown_set, _renamed(shown_set, "acme.renamed-2"))
    row = await _create(
        session,
        public_id="acme.renamed",
        jwks={"keys": [_ed25519_jwk("acme.renamed-0")]},
    )
    confirmed = await service.published_keys(session, row.id, transport=transport)
    with pytest.raises(HTTPException) as excinfo:
        await service.connect_registration(
            session, row.id, keys=confirmed, transport=transport
        )
    assert excinfo.value.status_code == 409
    assert excinfo.value.detail == PluginServiceMessages.KEYS_CHANGED
    await session.refresh(row)
    assert row.jwks["keys"][0]["kid"] == "acme.renamed-0"

    # What is not a key set is refused.
    row = await _create(session, public_id="acme.unreadable")
    for answer, status, code in [
        (httpx2.Response(404), 502, PluginServiceMessages.KEYS_UNREADABLE),
        (
            httpx2.Response(200, content=b"<html>"),
            502,
            PluginServiceMessages.KEYS_UNREADABLE,
        ),
        (
            httpx2.Response(200, json={"keys": []}),
            400,
            PluginServiceMessages.INVALID_JWKS,
        ),
    ]:
        with pytest.raises(HTTPException) as excinfo:
            await service.published_keys(
                session,
                row.id,
                transport=httpx2.MockTransport(lambda request, answer=answer: answer),
            )
        assert (excinfo.value.status_code, excinfo.value.detail) == (status, code)

    # Connecting needs a base address.
    row = await create_plugin_service_registration(
        session, public_id="acme.waiting", base_url=None
    )
    with pytest.raises(HTTPException) as excinfo:
        await service.published_keys(session, row.id)
    assert excinfo.value.detail == PluginServiceMessages.CONNECT_NEEDS_BASE_URL

    # A base address moved during the read refuses the connect.
    key_set = {"keys": [_ed25519_jwk("acme.widgets-1")]}
    row = await _create(session)
    registration_id = row.id
    (shown,) = await service.published_keys(
        session, registration_id, transport=_serving(key_set)[1]
    )

    async def read_while_the_operator_repoints_it(url, *, transport=None):
        await service.update_registration(
            session, registration_id, base_url="http://127.0.0.2:9100"
        )
        return key_set

    monkeypatch.setattr(service, "read_key_set", read_while_the_operator_repoints_it)
    with pytest.raises(HTTPException) as excinfo:
        await service.connect_registration(session, registration_id, keys=[shown])
    assert excinfo.value.detail == PluginServiceMessages.KEYS_CHANGED
    stored = await service.get_registration(session, registration_id)
    assert (stored.base_url, stored.jwks) == ("http://127.0.0.2:9100", None)


# --- plug-in facts, from a listing ------------------------------------------------


def _plugin_listing(registration, *, uid=LISTING_UID, public_id="acme.widgets") -> dict:
    return {
        "uid": uid,
        "public_id": public_id,
        "kind": "plugin",
        "name": "Widgets",
        "publisher": "Acme",
        "description": "Widgets for tests.",
        "version": "1.0.0",
        "definition": service_plugin_definition(public_id),
        "registration": registration,
    }


CONTAINER = {"kind": "container", "scope_ceiling": ["projects:write", "comments:read"]}
IMAGE = "ghcr.io/acme/widgets@sha256:" + "0" * 64
COMPOSE = {
    "service": "widgets:\n  image: ${IMAGE}\n  environment:\n"
    "    INITIATIVE_URL: ${INITIATIVE_URL}\n    PRICE: $$5\n",
    "base_url": "http://widgets:8080",
}
DECLARATIVE = {"kind": "declarative", "scope_ceiling": []}
TOOL = {"kind": "tool", "scope_ceiling": []}


async def _registration(session, public_id="acme.widgets") -> PluginServiceRegistration:
    session.expire_all()
    return (
        await session.exec(
            select(PluginServiceRegistration).where(
                PluginServiceRegistration.public_id == public_id
            )
        )
    ).one()


def _declarative_listing(registration, **identity) -> dict:
    listing = _plugin_listing(registration, **identity)
    return {**listing, "definition": declarative_plugin(listing["public_id"])}


def _tool_listing(registration, **identity) -> dict:
    return {
        **_plugin_listing(registration, **identity),
        "definition": counters_tool_manifest(),
    }


async def test_a_listing_states_the_plugin_facts(session):
    """From any source, and only the facts it can state."""
    accepted = []
    for case, listing in {
        **{
            case: _plugin_listing(block)
            for case, block in {
                "hosted": {**CONTAINER, "kind": "hosted"},
                "location": {**CONTAINER, "base_url": BASE_URL},
                "keys": {**CONTAINER, "jwks": {"keys": []}},
                "unpinned-image": {**CONTAINER, "image": "ghcr.io/acme/widgets:latest"},
                **{
                    case: {
                        **CONTAINER,
                        "image": IMAGE,
                        "compose": {**COMPOSE, **change},
                    }
                    for case, change in {
                        "unknown-placeholder": {
                            "service": "widgets:\n  image: ${IMAGES}\n"
                        },
                        "unclosed-placeholder": {
                            "service": "widgets:\n  image: ${IMAGE\n"
                        },
                        "long-service": {"service": "x" * 4097},
                        "not-http": {"base_url": "ftp://widgets"},
                        "space": {"base_url": "http://widgets:8080/a b"},
                        "long-url": {"base_url": f"http://{'w' * 506}"},
                        "malformed-authority": {"base_url": "http://["},
                        "unknown-term": {"ports": []},
                    }.items()
                },
                "image-placeholder-without-image": {**CONTAINER, "compose": COMPOSE},
            }.items()
        },
        # A registration block says the plug-in's own kind.
        "declarative-plugin-container-block": _declarative_listing(CONTAINER),
        "container-plugin-declarative-block": _plugin_listing(DECLARATIVE),
        "declarative-image": _declarative_listing({**DECLARATIVE, "image": IMAGE}),
        # A tool's says it is a tool and nothing more.
        "tool-plugin-container-block": _tool_listing(CONTAINER),
        "tool-plugin-declarative-block": _tool_listing(DECLARATIVE),
        "tool-image": _tool_listing({**TOOL, "image": IMAGE}),
        "tool-scopes": _tool_listing({**TOOL, "scope_ceiling": ["projects:read"]}),
        "container-plugin-tool-block": _plugin_listing(TOOL),
    }.items():
        try:
            await upsert_listing(session, listing, source="local")
        except CatalogError:
            continue
        accepted.append(case)
    assert not accepted, accepted

    for source, uid in {
        "builtin": "K7M2QX8N4TVB9D",
        "operator": "K7M2QX8N4TVB9E",
        "local": "K7M2QX8N4TVB9F",
    }.items():
        public_id = f"acme.{source}"
        await upsert_listing(
            session,
            _plugin_listing(
                {**CONTAINER, "image": IMAGE}, uid=uid, public_id=public_id
            ),
            source=source,
        )
        await session.commit()

        row = await _registration(session, public_id)
        assert row.listing_uid == uid
        assert row.scope_ceiling == ["comments:read", "projects:write"]
        assert row.image_digest == IMAGE
        assert row.source == "operator"
        # Where it runs and its keys are the deployment's to give.
        assert (row.base_url, row.jwks) == (None, None)
        assert (await load_registrations(force=True))[public_id].live is False

    # A listing carries the compose service its publisher wrote.
    await upsert_listing(
        session,
        _plugin_listing(
            {**CONTAINER, "image": IMAGE, "compose": COMPOSE},
            uid="K7M2QX8N4TVB9G",
            public_id="acme.composed",
        ),
        source="local",
    )
    await session.commit()
    row = await _registration(session, "acme.composed")
    assert row.compose == COMPOSE
    assert service.filled_compose(row) == (
        f"widgets:\n  image: {IMAGE}\n  environment:\n"
        f"    INITIATIVE_URL: {settings.APP_URL.rstrip('/')}\n    PRICE: $$5\n"
    )

    # Its latest version's manifest decides: republished without a scope, the
    # scope is taken away; a release that stays beta keeps the owner's list and
    # its opening to every community, and one that leaves it drops both.
    uid = "K7M2QX8N4TVB9E"
    beta = {**service_plugin_definition("acme.operator"), "availability": "beta"}

    async def publish(version: str, definition: dict | None = None) -> None:
        listing = _plugin_listing(
            {**CONTAINER, "image": IMAGE, "scope_ceiling": ["comments:read"]},
            uid=uid,
            public_id="acme.operator",
        )
        await upsert_listing(
            session,
            {
                **listing,
                "version": version,
                "definition": definition or listing["definition"],
            },
            source="operator",
        )
        await session.commit()

    await publish("1.1.0")
    assert (await _registration(session, "acme.operator")).scope_ceiling == [
        "comments:read"
    ]

    await publish("1.2.0", beta)
    assert (await _registration(session, "acme.operator")).availability == "beta"
    owner = await create_user(session)
    picked = (await create_guild(session, creator=owner)).id
    await set_beta_communities(session, uid, picked)
    row = await _registration(session, "acme.operator")
    await service.update_registration(session, row.id, beta_everywhere=True)

    await publish("1.3.0", beta)
    assert await service._beta_list(session, uid) == {picked}
    assert (await _registration(session, "acme.operator")).beta_everywhere

    await publish("1.4.0")
    row = await _registration(session, "acme.operator")
    assert (row.availability, row.beta_everywhere) == ("none", False)
    assert await service._beta_list(session, uid) == set()


async def test_a_registration_takes_its_plugins_kind(session):
    # A container republished as declarative leaves its location, in the same
    # write as the kind.
    await _create(session, jwks=sample_plugin_jwks())
    await upsert_listing(session, _plugin_listing(CONTAINER), source="local")
    await upsert_listing(
        session,
        {**_declarative_listing(DECLARATIVE), "version": "2.0.0"},
        source="local",
    )
    await session.commit()
    row = await _registration(session)
    assert row.kind == "declarative"
    assert (row.base_url, row.page_origin, row.jwks, row.jwks_uri) == (None,) * 4
    assert row.allowed_origins == []

    # A declarative plug-in runs nowhere and signs nothing: its registration is
    # live once it is on and its vendor values are set, and takes no address
    # or keys.
    identity = {"uid": "K7M2QX8N4TVB9H", "public_id": "acme.declarative"}
    await upsert_listing(
        session, _declarative_listing(DECLARATIVE, **identity), source="local"
    )
    await session.commit()
    row = await _registration(session, "acme.declarative")
    assert (row.kind, row.base_url, row.jwks) == ("declarative", None, None)
    assert (await load_registrations(force=True))["acme.declarative"].live is False
    await service.update_registration(
        session, row.id, vendor_values={"client_id": "abc"}
    )
    snapshot = (await load_registrations(force=True))["acme.declarative"]
    assert (snapshot.live, snapshot.declarative) == (True, True)
    with pytest.raises(HTTPException) as refused:
        await service.update_registration(session, row.id, base_url=BASE_URL)
    assert refused.value.detail == PluginServiceMessages.DECLARATIVE_NOT_PLACED

    # A tool plug-in runs no code, so its registration is a tool's: no image,
    # no address, no keys and no scopes, named by its listing as a declarative
    # plug-in is.
    identity = {"uid": "K7M2QX8N4TVB9J", "public_id": "acme.tool"}
    await upsert_listing(session, _tool_listing(TOOL, **identity), source="local")
    await session.commit()
    row = await _registration(session, "acme.tool")
    assert (row.public_id, row.kind) == ("acme.tool", "tool")
    assert (row.base_url, row.jwks, row.image_digest, row.scope_ceiling) == (
        None,
        None,
        None,
        [],
    )
    # It can never take an address or keys, so it is live without them: a
    # registration that is not live is not offered in the marketplace, and a
    # tool plug-in's was never live (Counters, 26 Nov 2026).
    assert (await load_registrations(force=True))["acme.tool"].live is True
    with pytest.raises(HTTPException) as refused:
        await service.update_registration(session, row.id, base_url=BASE_URL)
    assert refused.value.detail == PluginServiceMessages.DECLARATIVE_NOT_PLACED


# --- boot reconciliation -----------------------------------------------------


async def _listed(session, public_id: str) -> PluginServiceRegistration:
    """A registration as its listing leaves it: plug-in facts, no placement."""
    return await create_plugin_service_registration(
        session,
        public_id=public_id,
        listing_uid=LISTING_UID,
        base_url=None,
        allowed_origins=[],
        jwks={},
    )


async def test_reconcile_applies_the_deployment_facts_the_mounted_file_states(
    session, tmp_path, monkeypatch
):
    def mount(config: str | list | None) -> None:
        if isinstance(config, list):
            path = tmp_path / "plugin-services.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            config = str(path)
        monkeypatch.setattr(settings, "PLUGIN_SERVICES_CONFIG", config)

    # A malformed file costs the file, never the boot.
    mount(None)
    assert (await service.reconcile_from_config(session)).total == 0
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    mount(str(broken))
    assert (await service.reconcile_from_config(session)).total == 0

    # An entry naming what the listing states (``operations_only`` among it, as
    # its ``availability`` was once named), or the suspension, which is the
    # owner's, is refused.
    await _listed(session, "acme.widgets")
    for stated in [*LISTING_STATED_FIELDS, "operations_only", "enabled"]:
        entry = {"public_id": "acme.widgets", "base_url": BASE_URL, stated: True}
        with pytest.raises(HTTPException) as refused:
            service._deployment_facts(entry)
        assert refused.value.detail == (
            PluginServiceMessages.SUSPENSION_IS_OWNERS
            if stated == "enabled"
            else PluginServiceMessages.STATED_BY_LISTING
        ), stated
        mount([entry])
        result = await service.reconcile_from_config(session)
        assert (result.updated, result.skipped) == (0, 1), stated
        assert service.configured_facts("acme.widgets") is None
        assert (await _registration(session)).base_url is None

    await _listed(session, "acme.declared")
    mount(
        [
            {
                "public_id": "acme.declared",
                "base_url": HTTPS_BASE_URL,
                "jwks_uri": f"{HTTPS_BASE_URL}/jwks.json",
                "allowed_origins": ["https://app.example.com"],
                "mandatory": True,
            }
        ]
    )
    result = await service.reconcile_from_config(session)
    assert (result.updated, result.skipped) == (1, 0)
    row = await _registration(session, "acme.declared")
    assert row.base_url == HTTPS_BASE_URL
    assert row.jwks_uri == f"{HTTPS_BASE_URL}/jwks.json"
    assert row.allowed_origins == ["https://app.example.com"]
    assert row.mandatory is True
    assert row.listing_uid == LISTING_UID
    again = await service.reconcile_from_config(session)
    assert (again.updated, again.unchanged) == (0, 1)

    # ``vendor_env`` names environment variables; their values are sealed into
    # the registration on every pass, so rotating one is changing the variable
    # and restarting.
    await _listed(session, "acme.vendored")
    monkeypatch.setenv("TEST_VENDOR_SECRET", "first-secret")
    mount(
        [
            {
                "public_id": "acme.vendored",
                "base_url": BASE_URL,
                "vendor_env": {
                    "client_secret": "TEST_VENDOR_SECRET",
                    "absent": "NOT_SET_X",
                },
            }
        ]
    )
    await service.reconcile_from_config(session)
    assert await load_vendor_values("acme.vendored") == {
        "client_secret": "first-secret"
    }
    monkeypatch.setenv("TEST_VENDOR_SECRET", "rotated-secret")
    result = await service.reconcile_from_config(session)
    assert result.updated == 1
    assert await load_vendor_values("acme.vendored") == {
        "client_secret": "rotated-secret"
    }
    row = await _registration(session, "acme.vendored")
    # Sealed, never stored as the variable held it.
    assert "rotated-secret" not in str(row.vendor_values)

    # A chart states both addresses, so the two-address case is wired with no
    # owner clicks — and adding one later is an update.
    await _listed(session, "acme.two-addresses")
    entry = {"public_id": "acme.two-addresses", "base_url": BASE_URL}
    mount([entry])
    await service.reconcile_from_config(session)
    mount([{**entry, "page_origin": PAGE_ORIGIN}])
    result = await service.reconcile_from_config(session)
    assert (result.updated, result.unchanged) == (1, 0)
    row = await _registration(session, "acme.two-addresses")
    assert row.page_origin == PAGE_ORIGIN
    assert row.allowed_origins == [PAGE_ORIGIN]

    # Suspending a plug-in is the owner's, so a restart must not quietly
    # reverse it — the file still governs everything else.
    row = await _listed(session, "acme.killswitch")
    entry = {"public_id": "acme.killswitch", "base_url": BASE_URL, "mandatory": False}
    mount([entry])
    await service.reconcile_from_config(session)
    await service.update_registration(session, row.id, suspended=True)
    mount([{**entry, "mandatory": True}])
    result = await service.reconcile_from_config(session)
    assert result.updated == 1
    stored = await _registration(session, "acme.killswitch")
    assert stored.suspended_at is not None
    assert stored.mandatory is True

    # A duplicate in the file is one operator mistake, not a failed boot: the
    # later entry is skipped, and the first one applies.
    await _listed(session, "acme.twice")
    await _listed(session, "acme.innocent")
    mount(
        [
            {"public_id": "acme.twice", "base_url": BASE_URL},
            {"public_id": "acme.twice", "base_url": "https://other.example.com"},
            {"public_id": "acme.innocent", "base_url": BASE_URL},
        ]
    )
    result = await service.reconcile_from_config(session)
    assert (result.updated, result.skipped) == (2, 1)
    # The first entry won, so the duplicate did not quietly retarget the plug-in.
    assert (await _registration(session, "acme.twice")).base_url == BASE_URL
