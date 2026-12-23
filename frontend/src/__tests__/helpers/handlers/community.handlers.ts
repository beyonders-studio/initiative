import { HttpResponse, http } from "msw";

import { buildCommunity, buildCommunityInviteStatus } from "@/__tests__/factories";

import { communityHttp } from "../communityHttp";

export const communityHandlers = [
  http.get("/api/v1/communities", () => {
    return HttpResponse.json({ items: [buildCommunity()] });
  }),

  http.post("/api/v1/communities", () => {
    return HttpResponse.json(buildCommunity());
  }),

  http.get("/api/v1/communities/invite/:code", () => {
    return HttpResponse.json(buildCommunityInviteStatus({ is_valid: true }));
  }),

  // A community with no brand, so every picker and menu offers its own list.
  communityHttp.get("/brand", () => HttpResponse.json({ colors: {}, fonts: {} })),

  // A server that receives no email, so no address field or panel shows.
  communityHttp.get("/email", () =>
    HttpResponse.json({ domain: null, enabled: false, mail_name: null })
  ),

  // AI off, so nothing offers to write or summarise.
  communityHttp.get("/settings/ai/resolved", () =>
    HttpResponse.json({
      enabled: false,
      provider: null,
      has_api_key: false,
      base_url: null,
      model: null,
      source: "disabled",
    })
  ),
];
