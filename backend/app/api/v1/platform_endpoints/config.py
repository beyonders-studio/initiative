"""Runtime configuration endpoint.

The SPA fetches this on boot to learn deployment-specific settings that
can't be baked into the static build (Vite vars are compile-time). The
response is intentionally narrow — only public-safe values that affect
UI surfacing.

Unauthenticated: the SPA needs this before any user is logged in.
"""

import json
import secrets
from string import Template

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import HTMLResponse

from app.api.deps import SessionDep
from app.core.config import (
    CAPACITOR_NATIVE_ORIGINS,
    captcha_frame_content_security_policy,
    settings,
)
from app.core.cookie_categories import active_cookie_categories
from app.core.version import get_min_desktop_version, get_min_native_version
from app.schemas.base import DocumentedModel
from app.services import captcha as captcha_service
from app.services import email as email_service
from app.services.platform import app_settings as app_settings_service
from app.services.platform import auth_posture, rules
from app.services.tenant.attachments import MAX_FILE_SIZE

router = APIRouter()


class CaptchaConfig(DocumentedModel):
    """Public-safe captcha settings the SPA needs to render a widget.

    Only the provider name and the (public) site key are exposed —
    the secret key stays server-side. ``None`` (i.e. the surrounding
    ``AppConfig.captcha`` field is null) means the deployment has no
    captcha configured and the SPA shouldn't render a widget at all.
    Mirrors the silent-disable behaviour of the verifier in
    ``app.services.captcha``.
    """

    provider: str  # "hcaptcha" | "turnstile" | "recaptcha"
    """``hcaptcha``, ``turnstile`` or ``recaptcha``."""
    site_key: str


class BillingConfig(DocumentedModel):
    """Public link-out to an external billing portal.

    When ``BILLING_URL`` is unset on the backend (the default) this whole
    field is ``None`` and the SPA shows no tier label, upgrade, or
    manage-billing UI. The usage panel (caps + usage, all operator-set
    numbers) renders regardless. Only the base URL crosses.
    """

    url: str


class AppConfig(DocumentedModel):
    """Public, runtime-injected configuration consumed by the SPA at boot."""

    captcha: CaptchaConfig | None = None
    """The captcha sign-up asks for; ``null`` when there is none."""
    billing: BillingConfig | None = None
    """The billing portal; ``null`` when the server has none."""
    faro_collector_url: str | None = None
    """Where the web app sends page views, errors and Web Vitals, once a browser allowed
    the ``analytics`` category. ``null`` sends nothing."""
    count_page_views: bool = False
    """Whether the web app reports each page it opens to ``/page-views``."""
    max_upload_bytes: int
    """The most a file sent with one request may be, in bytes. A file sent in pieces has
    no limit but the community's storage."""
    community_directory_enabled: bool
    """Whether the server has a community directory."""
    community_age_gate_enabled: bool
    """Whether an account has to confirm it is 16 or older before it joins a listed
    community."""
    direct_messages_enabled: bool
    """Whether the server offers direct messages."""
    guests_enabled: bool
    """Whether communities may have guests."""
    engagement_ranking_enabled: bool
    """Whether search is ordered by engagement."""
    cookie_consent_enabled: bool
    """Whether a visitor is asked what the server may keep in their browser."""
    light_accent_color: str
    """The server's accent color in the light theme."""
    dark_accent_color: str
    """The server's accent color in the dark theme."""
    cookie_categories: list[str]
    """The optional cookie categories the server uses."""
    login_methods: list[str]
    """The ways to sign in the server allows."""
    mail: bool
    """Whether the server sends email, which a password reset takes."""
    min_native_version: str
    """The newest phone app release this server's web app runs on."""
    min_desktop_version: str
    """The newest desktop app release this server's web app runs on."""


@router.get("/config", response_model=AppConfig)
async def get_app_config(session: SessionDep) -> AppConfig:
    """What the app reads before anybody signs in: what this server offers and
    how people sign in to it."""
    # Captcha: exposed only when provider, site key and secret are all
    # present and the provider is one we recognise. The SPA treats a missing
    # ``captcha`` field as "no captcha for this deployment" and skips the
    # widget.
    #
    # Asked of ``app.services.captcha`` rather than answered again here. The
    # predicate used to be duplicated in this endpoint, which is how the
    # config half and the verifier half could disagree -- a widget rendered
    # against a secret that no longer verifies, or none rendered while
    # registration demands one. One function, one answer, and it reads the
    # settings row rather than the environment.
    captcha: CaptchaConfig | None = None
    public_captcha = await captcha_service.public_config()
    if public_captcha is not None:
        captcha = CaptchaConfig(provider=public_captcha[0], site_key=public_captcha[1])

    # Billing portal link-out: exposed only when the operator configured a
    # billing URL. Absent ⇒ the SPA hides every tier/upgrade/manage surface.
    billing = BillingConfig(url=settings.BILLING_URL) if settings.BILLING_URL else None

    app_settings = await app_settings_service.get_app_settings(session)
    stored = await rules.platform_values(session)

    return AppConfig(
        captcha=captcha,
        billing=billing,
        faro_collector_url=settings.FARO_COLLECTOR_URL,
        count_page_views=settings.METRICS_TOKEN is not None,
        max_upload_bytes=MAX_FILE_SIZE,
        community_directory_enabled=stored["community_directory_enabled"],
        community_age_gate_enabled=stored["community_age_gate_enabled"],
        direct_messages_enabled=stored["direct_messages_enabled"],
        guests_enabled=stored["guests_enabled"],
        engagement_ranking_enabled=stored["engagement_ranking_enabled"],
        cookie_consent_enabled=stored["cookie_consent_enabled"],
        light_accent_color=app_settings.light_accent_color,
        dark_accent_color=app_settings.dark_accent_color,
        cookie_categories=[c.value for c in active_cookie_categories(settings)],
        login_methods=sorted(
            m.value for m in await auth_posture.resolve_login_methods(session)
        ),
        mail=await email_service.email_configured(session),
        min_native_version=get_min_native_version(),
        min_desktop_version=get_min_desktop_version(),
    )


#: The page the phone and desktop apps frame to show the captcha. Their own
#: pages are served from the device, which no provider's site key names, so
#: the widget is drawn here, on this server's own address, and hands its token
#: up to the app.
_CAPTCHA_FRAME = Template("""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>html, body { margin: 0; background: transparent; }</style>
</head>
<body>
<div id="widget"></div>
<script type="application/json" id="captcha">$config</script>
<script nonce="$nonce">
(function () {
  var config = JSON.parse(document.getElementById("captcha").textContent);
  var send = function (message) {
    message.type = "initiative-captcha";
    config.parents.forEach(function (origin) {
      window.parent.postMessage(message, origin);
    });
  };
  var height = 0;
  // The lowest edge of what the page holds, so the frame shrinks again once
  // a challenge closes. A provider hides a closed one above the page.
  var measure = function () {
    var next = 0;
    Array.prototype.forEach.call(document.body.children, function (element) {
      next = Math.max(next, Math.ceil(element.getBoundingClientRect().bottom));
    });
    if (next !== height) {
      height = next;
      send({ height: height });
    }
  };
  var token = function (value) {
    send({ token: value });
  };
  var render = function () {
    var api = {
      hcaptcha: window.hcaptcha,
      turnstile: window.turnstile,
      recaptcha: window.grecaptcha
    }[config.provider];
    if (!api || typeof api.render !== "function") {
      window.setTimeout(render, 50);
      return;
    }
    api.render(document.getElementById("widget"), {
      sitekey: config.siteKey,
      callback: token,
      "expired-callback": function () { token(""); },
      "error-callback": function () { token(""); }
    });
    new MutationObserver(measure).observe(document.body, {
      childList: true,
      subtree: true,
      attributes: true
    });
    measure();
  };
  render();
})();
</script>
<script src="$script" async nonce="$nonce"></script>
</body>
</html>
""")


@router.get("/config/captcha", include_in_schema=False)
async def get_captcha_frame() -> HTMLResponse:
    public_captcha = await captcha_service.public_config()
    if public_captcha is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    provider, site_key = public_captcha
    nonce = secrets.token_urlsafe(16)
    config = json.dumps(
        {"provider": provider, "siteKey": site_key, "parents": CAPACITOR_NATIVE_ORIGINS}
    ).replace("<", "\\u003c")
    page = _CAPTCHA_FRAME.substitute(
        config=config, nonce=nonce, script=captcha_service.SCRIPT_URLS[provider]
    )
    return HTMLResponse(
        page,
        headers={
            "Content-Security-Policy": captcha_frame_content_security_policy(
                provider, nonce
            ),
            "Cache-Control": "no-store",
        },
    )
