"""Integration tests for the runtime config endpoint.

The SPA fetches /api/v1/config at boot to learn deployment-specific
settings (e.g. the optional captcha or billing portal). The endpoint is
unauthenticated, so the relevant invariants are about *what* it returns
under each operator config, not about access control.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

from httpx2 import AsyncClient

from app.core.config import CAPACITOR_NATIVE_ORIGINS, settings
from app.core.version import get_min_desktop_version, get_min_native_version
from app.services import captcha_config
from app.services.captcha_config import ResolvedCaptchaConfig
from app.services.tenant.attachments import MAX_FILE_SIZE


async def test_config_is_unauthenticated_and_says_what_a_self_host_offers(
    client: AsyncClient, monkeypatch, handoff_signing_key
):
    """The SPA reads this before anyone signs in. It carries the
    server-enforced upload cap, so the limit has one source of truth, and the
    native and desktop floors the landing page builds its download links from.
    A self-host default configures nothing optional: no billing (the SPA hides
    every tier surface), no cookie notice, no guests, and no cookie category
    to ask about. A collector named asks about analytics; page views are asked
    for only where metrics are read. With a billing URL configured, signing
    key or not, the SPA gets the base URL to build its link-out buttons and
    nothing else about billing: what the operator dashboard can open there is
    told to the accounts that may open it (``can_open_billing`` on ``/me``)."""
    monkeypatch.setattr(settings, "BILLING_URL", None)
    monkeypatch.setattr(settings, "FARO_COLLECTOR_URL", None)

    response = await client.get("/api/v1/config")

    assert response.status_code == 200
    body = response.json()
    assert body["max_upload_bytes"] == MAX_FILE_SIZE
    assert body["min_native_version"] == get_min_native_version()
    assert body["min_desktop_version"] == get_min_desktop_version()
    assert body["billing"] is None
    assert body["cookie_consent_enabled"] is False
    assert body["guests_enabled"] is False
    assert body["cookie_categories"] == []
    assert body["faro_collector_url"] is None

    monkeypatch.setattr(settings, "FARO_COLLECTOR_URL", "/collect")
    response = await client.get("/api/v1/config")
    assert response.json()["faro_collector_url"] == "/collect"
    assert response.json()["cookie_categories"] == ["analytics"]

    monkeypatch.setattr(settings, "METRICS_TOKEN", None)
    assert (await client.get("/api/v1/config")).json()["count_page_views"] is False
    monkeypatch.setattr(settings, "METRICS_TOKEN", "s3cret-token")
    assert (await client.get("/api/v1/config")).json()["count_page_views"] is True

    monkeypatch.setattr(settings, "BILLING_URL", "https://billing.example.com")
    for signing in (True, False):
        if not signing:
            monkeypatch.setattr(settings, "HANDOFF_SIGNING_PRIVATE_KEY_PEM", None)
        response = await client.get("/api/v1/config")
        assert response.status_code == 200
        assert response.json()["billing"] == {
            "url": "https://billing.example.com",
            "sales_paused": False,
            "takes_plan_requests": False,
        }, signing


async def test_config_reports_a_captcha_only_when_it_is_fully_configured(
    client: AsyncClient, monkeypatch
):
    """Without a provider, without a secret (half-configured: nothing could
    validate the tokens the widget would produce), or with a provider name
    that is a typo, the SPA gets ``captcha: null`` and skips the widget,
    matching the verifier's own silent-disable behaviour. All three supported
    providers round-trip with their public site key, and the secret key never
    appears in the response."""
    monkeypatch.setattr(settings, "CAPTCHA_SITE_KEY", "site-key")
    for provider, secret in (
        (None, "secret-key"),
        ("hcaptcha", None),
        ("definitely-not-real", "secret-key"),
    ):
        monkeypatch.setattr(settings, "CAPTCHA_PROVIDER", provider)
        monkeypatch.setattr(settings, "CAPTCHA_SECRET_KEY", secret)
        response = await client.get("/api/v1/config")
        assert response.status_code == 200
        assert response.json()["captcha"] is None, (provider, secret)

    for provider in ("hcaptcha", "turnstile", "recaptcha"):
        # The captcha configuration moved onto the settings row in 0368, so the
        # endpoint resolves it rather than reading these env vars -- which are
        # now only the first-boot seed. Patched to match anyway, so a failure
        # here cannot be ambiguous about which source the endpoint read.
        monkeypatch.setattr(settings, "CAPTCHA_PROVIDER", provider)
        monkeypatch.setattr(settings, "CAPTCHA_SITE_KEY", "public-site-key")
        monkeypatch.setattr(settings, "CAPTCHA_SECRET_KEY", "very-private-secret")
        monkeypatch.setattr(
            captcha_config,
            "ensure_captcha_config_fresh",
            AsyncMock(
                return_value=ResolvedCaptchaConfig(
                    provider=provider,
                    site_key="public-site-key",
                    secret_key="very-private-secret",
                )
            ),
        )

        response = await client.get("/api/v1/config")

        assert response.status_code == 200
        body = response.json()
        assert body["captcha"] == {"provider": provider, "site_key": "public-site-key"}
        assert "very-private-secret" not in response.text


async def test_captcha_frame_draws_the_widget_for_the_apps(
    client: AsyncClient, monkeypatch
):
    """Absent without a captcha. The apps frame this page, so it carries the
    site key and the provider's script, may be framed by the apps alone, and
    never names the secret."""
    response = await client.get("/api/v1/config/captcha")
    assert response.status_code == 404

    async def _resolved() -> ResolvedCaptchaConfig:
        return ResolvedCaptchaConfig(
            provider="turnstile",
            site_key="public-site-key",
            secret_key="very-private-secret",
        )

    monkeypatch.setattr(captcha_config, "ensure_captcha_config_fresh", _resolved)

    response = await client.get("/api/v1/config/captcha")

    assert response.status_code == 200
    assert "public-site-key" in response.text
    assert "https://challenges.cloudflare.com/turnstile/v0/api.js" in response.text
    assert "very-private-secret" not in response.text
    policy = response.headers["content-security-policy"]
    assert "frame-ancestors " + " ".join(CAPACITOR_NATIVE_ORIGINS) in policy
    assert "x-frame-options" not in response.headers
