import { HttpResponse } from "msw";

import { buildForm } from "@/__tests__/factories";

import { communityHttp } from "../communityHttp";

const EMPTY_PAGE = {
  items: [],
  total_count: 0,
  page: 1,
  page_size: 20,
  has_next: false,
  has_prev: false,
};

export const formHandlers = [
  communityHttp.get("/forms/", () => HttpResponse.json(EMPTY_PAGE)),
  communityHttp.get("/forms/:formId", ({ params }) =>
    HttpResponse.json(buildForm({ id: Number(params.formId) }))
  ),
  communityHttp.get("/forms/:formId/responses", () => HttpResponse.json(EMPTY_PAGE)),
  communityHttp.get("/forms/:formId/versions", () => HttpResponse.json({ items: [] })),
  // A community with no entry form, which asks nobody anything.
  communityHttp.get("/entry-form/", () =>
    HttpResponse.json({ form_id: null, window_hours: 24, set_at: null, owed: null })
  ),
];
