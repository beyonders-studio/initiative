import { HttpResponse } from "msw";

import { communityHttp } from "../communityHttp";

export const commentHandlers = [
  // The community home's activity strip asks for this on every render; tests that
  // care about the feed override it with their own entries.
  communityHttp.get("/comments/recent", () => {
    return HttpResponse.json({ items: [] });
  }),
  // Every item page reads its thread; it starts empty.
  communityHttp.get("/comments", () =>
    HttpResponse.json({ comments: [], next_cursor: null, locked: false, can_moderate: false })
  ),
];
