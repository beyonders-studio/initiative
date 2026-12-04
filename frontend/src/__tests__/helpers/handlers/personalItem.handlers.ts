import { HttpResponse } from "msw";

import type { ItemModeSet, PersonalItemState } from "@/api/generated/initiativeAPI.schemas";

import { communityHttp } from "../communityHttp";

/** What the reader keeps about an item where they keep nothing yet. */
export const emptyItemState = (kind: string, id: number): PersonalItemState => ({
  entity_type: kind,
  entity_id: id,
  viewed_at: null,
  view_source: null,
  bookmarked_at: null,
  subscribed_at: null,
  subscribed: false,
  remind_at: null,
  reminded_at: null,
  mode: null,
});

export const personalItemHandlers = [
  communityHttp.get("/personal-items/:kind/:entityId", ({ params }) =>
    HttpResponse.json(emptyItemState(params.kind as string, Number(params.entityId)))
  ),
  communityHttp.put("/personal-items/mode/:kind/:entityId", async ({ params, request }) => {
    const { mode } = (await request.json()) as ItemModeSet;
    return HttpResponse.json({
      ...emptyItemState(params.kind as string, Number(params.entityId)),
      mode,
    });
  }),
];
