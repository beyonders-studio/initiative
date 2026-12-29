import { HttpResponse, http } from "msw";

import { buildUser } from "@/__tests__/factories";
import type { AppConfig } from "@/api/generated/initiativeAPI.schemas";

export const authHandlers = [
  http.post("/api/v1/auth/token", () => {
    return HttpResponse.json({ access_token: "test-token" });
  }),

  http.post("/api/v1/auth/register", () => {
    return HttpResponse.json(buildUser({ status: "active", email_verified: true }));
  }),

  http.get("/api/v1/auth/bootstrap", () => {
    return HttpResponse.json({
      has_users: true,
      public_registration_enabled: true,
      demo: false,
    });
  }),

  http.post("/api/v1/demo/redeem", () => {
    return HttpResponse.json({ access_token: "demo-token", community_id: 7, import_job_id: 1 });
  }),

  http.get("/api/v1/demo/copy", () => {
    return HttpResponse.json({ community_id: 7, ready: true, expires_at: null });
  }),

  http.get("/api/v1/auth/providers", () => {
    return HttpResponse.json({ providers: [] });
  }),

  // No passkeys held yet, and no terms of the deployment's own to agree to.
  http.get("/api/v1/auth/passkeys", () => HttpResponse.json({ passkeys: [], limit: 20 })),
  http.get("/api/v1/legal", () => HttpResponse.json({ documents: [], required: [] })),

  // The deployment as useAppConfig assumes it before its config arrives, so a
  // suite that is not about the config sees what it saw while it was loading.
  http.get("/api/v1/config", () =>
    HttpResponse.json({
      captcha: null,
      billing: null,
      max_upload_bytes: 50 * 1024 * 1024,
      community_directory_enabled: false,
      community_age_gate_enabled: true,
      cookie_consent_enabled: false,
      cookie_categories: [],
      direct_messages_enabled: true,
      guests_enabled: false,
      engagement_ranking_enabled: true,
      login_methods: ["password", "sso"],
      mail: true,
      light_accent_color: "#2563eb",
      dark_accent_color: "#60a5fa",
      min_native_version: "0.0.0",
      min_desktop_version: "0.0.0",
    } satisfies AppConfig)
  ),
];
