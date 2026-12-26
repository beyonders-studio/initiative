import { HttpResponse } from "msw";

import type { TagRead } from "@/api/generated/initiativeAPI.schemas";

import { communityHttp } from "../communityHttp";

/** The tags list as the server answers it: `tags`, whichever place is asked. */
export const tagsHandler = (tags: TagRead[]) =>
  communityHttp.get("/tags", () => HttpResponse.json({ items: tags }));

export const tagHandlers = [tagsHandler([])];
