import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { buildWiki, buildWikiPage, writerCan } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { emptyItemState } from "@/__tests__/helpers/handlers/personalItem.handlers";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";

import { WikiPage } from "./WikiPage";

describe("a new wiki page", () => {
  it("opens for writing, not reading", async () => {
    // Each mode kept, and for what.
    const kept: unknown[] = [];
    server.use(
      communityHttp.get("/wikis/:wikiId", () =>
        HttpResponse.json(buildWiki({ id: 3, can: writerCan() }))
      ),
      communityHttp.get("/wikis/:wikiId/pages", () => HttpResponse.json({ items: [] })),
      communityHttp.post("/wikis/:wikiId/pages", () =>
        HttpResponse.json(buildWikiPage({ id: 99, wiki_id: 3 }))
      ),
      communityHttp.put("/personal-items/mode/:kind/:entityId", async ({ params, request }) => {
        kept.push([`${params.kind}:${params.entityId}`, await request.json()]);
        return HttpResponse.json({
          ...emptyItemState(params.kind as string, Number(params.entityId)),
          mode: "editing",
        });
      })
    );
    const user = userEvent.setup();
    const { router } = renderPage(WikiPage, {
      initialRoute: "/c/$communityId/i/$initiativeId/wikis/$wikiId",
      routeParams: { communityId: "1", initiativeId: "1", wikiId: "3" },
    });

    await user.click(await screen.findByRole("button", { name: "Write the first page" }));

    await waitFor(() => expect(router.state.location.pathname).toBe("/c/1/i/1/wikis/3/pages/99"));
    expect(kept).toEqual([["wiki_page:99", { mode: "editing" }]]);
  });
});
