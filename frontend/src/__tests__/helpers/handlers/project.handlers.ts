import { HttpResponse } from "msw";

import { buildPage, buildProject } from "@/__tests__/factories";

import { communityHttp } from "../communityHttp";

export const projectHandlers = [
  communityHttp.get("/projects", () => {
    return HttpResponse.json(buildPage([buildProject()]));
  }),

  communityHttp.post("/projects", () => {
    return HttpResponse.json(buildProject());
  }),

  communityHttp.post("/projects/reorder", () => {
    return HttpResponse.json({ ok: true });
  }),

  // A project by id; a literal route under /projects is not one.
  communityHttp.get("/projects/:id", ({ params }) => {
    const id = Number(params.id);
    return Number.isFinite(id) ? HttpResponse.json(buildProject({ id })) : undefined;
  }),
];
