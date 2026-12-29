import { HttpResponse, http } from "msw";

import { buildPage, buildUser } from "@/__tests__/factories";

import { communityHttp } from "../communityHttp";

export const userHandlers = [
  http.get("/api/v1/me", () => {
    return HttpResponse.json(buildUser());
  }),
  // The settings pages ask whether a change is waiting; usually none is.
  http.get("/api/v1/me/held-change", () => HttpResponse.json(null)),
  // View preference writes are debounced, and flushed again on unmount — which
  // lands during cleanup, after a test's own handlers are gone. Answering the
  // write here keeps that flush from surfacing as an unhandled rejection in
  // whichever test happens to be running at the time. The map they are read
  // from starts empty.
  http.get("/api/v1/user-view-preferences", () => HttpResponse.json({ items: {} })),
  http.put("/api/v1/user-view-preferences/:scopeKey", () => {
    return HttpResponse.json({ items: {} });
  }),
  // The same for a community's map, which keeps the views of the lists inside
  // it; it starts empty.
  communityHttp.get("/view-preferences", () => HttpResponse.json({ items: {} })),
  communityHttp.put("/view-preferences/:scopeKey", () => HttpResponse.json({})),
  // Nobody matching a mention or a people picker, unless a test says otherwise.
  communityHttp.get("/users/search", () => HttpResponse.json(buildPage([]))),
  // No help desk is open, so no help link draws, and nothing has been filed.
  http.get("/api/v1/me/tickets/availability", () => {
    const closed = {
      mode: "none",
      contact: null,
      types: [],
      evidence: { max_files: 0, max_bytes: 0, types: [] },
    };
    return HttpResponse.json({
      security: closed,
      moderation: closed,
      support: closed,
      feedback: closed,
    });
  }),
  http.get("/api/v1/me/tickets", () => HttpResponse.json({ items: [] })),
  // No keys made, no announcement waiting, and nothing a departed member left.
  http.get("/api/v1/me/api-keys", () => HttpResponse.json({ keys: [] })),
  http.get("/api/v1/announcements", () => HttpResponse.json({ items: [] })),
  communityHttp.get("/users/unowned-content", () =>
    HttpResponse.json({ items: [], counts: {}, total: 0, eligible_plugins: [] })
  ),
];
