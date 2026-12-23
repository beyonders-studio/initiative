import { HttpResponse, http } from "msw";

import { buildPage } from "@/__tests__/factories";
import { TOOLS, toolRouteSegment } from "@/lib/tools";

import { communityHttp } from "../communityHttp";

const NO_ENTRIES = { events: [], tasks: [], task_occurrences: [], projects: [], polls: [] };

/**
 * What the lists, calendars, pickers, links and chips around any item read.
 * Nothing by default: no suggestions before anything is typed, no links, no
 * live chip state, nothing on a calendar, and nothing in a tool's list unless
 * its own handlers, declared before these, or a test say otherwise.
 */
export const itemHandlers = [
  communityHttp.get("/search/recent", () => HttpResponse.json({ items: [] })),
  communityHttp.get("/relationships", () => HttpResponse.json({ items: [] })),
  communityHttp.post("/smart-chips", () => HttpResponse.json({ items: [] })),
  communityHttp.get("/calendar-entries", () => HttpResponse.json(NO_ENTRIES)),
  http.get("/api/v1/me/calendar-entries", () => HttpResponse.json(NO_ENTRIES)),
  communityHttp.get("/dashboards/widget-catalog", () =>
    HttpResponse.json({ widgets: [], presets: [] })
  ),
  communityHttp.get("/query/vocabulary", () => HttpResponse.json({ datasets: [], functions: [] })),
  ...TOOLS.map((tool) =>
    communityHttp.get(`/${toolRouteSegment(tool)}`, () => HttpResponse.json(buildPage([])))
  ),
];
