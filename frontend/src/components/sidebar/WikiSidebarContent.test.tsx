import { screen } from "@testing-library/react";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { buildTagSummary, buildWiki } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { SidebarProvider } from "@/components/sidebar/sidebar";

import { WikiSidebarContent } from "./WikiSidebarContent";

describe("a wiki's column", () => {
  it("carries the wiki's status and tags under its name, one to a row", async () => {
    const wiki = buildWiki({
      id: 3,
      name: "Handbook",
      initiative_id: 1,
      tags: [buildTagSummary({ id: 8, name: "Onboarding" })],
    });
    server.use(
      communityHttp.get("/wikis/:wikiId", () => HttpResponse.json(wiki)),
      communityHttp.get("/wikis/:wikiId/pages", () => HttpResponse.json({ items: [] }))
    );
    renderPage(
      () => (
        <SidebarProvider>
          <WikiSidebarContent wikiId={3} initiativeId={1} activePageId={null} onBack={() => {}} />
        </SidebarProvider>
      ),
      { initialRoute: "/wiki" }
    );

    expect(await screen.findByRole("heading", { name: "Handbook" })).toBeInTheDocument();
    expect(await screen.findByRole("combobox", { name: "Status" })).toHaveTextContent("Active");
    expect(screen.getByText("Onboarding")).toBeInTheDocument();
  });
});
