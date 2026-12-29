/**
 * A wiki page's menu, from a right click or a long press on its row in the
 * tree: what a writer manages there, and what anyone may do with a page.
 */
import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { buildWiki, buildWikiPage } from "@/__tests__/factories";
import { renderPage } from "@/__tests__/helpers/render";
import { SidebarProvider } from "@/components/sidebar/sidebar";

import { WikiPageActions } from "./WikiPageActions";
import { WikiPageTree } from "./WikiPageTree";

const wiki = buildWiki({ id: 3, initiative_id: 1, home_page_id: null, template_page_id: null });
const page = buildWikiPage({ id: 11, wiki_id: 3, title: "Step 1", is_draft: false });
// Part of this wiki, written in another.
const borrowed = buildWikiPage({ id: 12, wiki_id: 4, title: "Elsewhere" });

const tree = (canWrite: boolean) =>
  renderPage(
    () => (
      <SidebarProvider>
        <WikiPageTree
          pages={[page, borrowed]}
          hrefOf={() => "/page"}
          renderRowMenu={(row) => (
            <WikiPageActions wiki={wiki} page={row} canWrite={canWrite} initiativeId={1} />
          )}
        />
      </SidebarProvider>
    ),
    { initialRoute: "/wiki", communities: { activeCommunityId: 3 } }
  );

const entries = async () =>
  (await screen.findAllByRole("menuitem")).map((entry) => entry.textContent);

const SHARED = ["Open", "Open in new tab", "Subscribe", "Send to…", "Copy link"];

describe("a wiki page's menu", () => {
  it("offers a writer everything a page's row manages, and Delete last", async () => {
    tree(true);

    fireEvent.contextMenu(await screen.findByText("Step 1"));
    expect(await entries()).toEqual([
      "Open",
      "Open in new tab",
      "Edit this page",
      "Set as home page",
      "Use as the template for new pages",
      "Mark as draft",
      "Duplicate",
      "Version history",
      "Subscribe",
      "Send to…",
      "Copy link",
      "Delete page",
    ]);
  });

  it("leaves another wiki's page to that wiki", async () => {
    tree(true);

    fireEvent.contextMenu(await screen.findByText("Elsewhere"));
    expect(await entries()).toEqual(SHARED);
  });

  it("offers a reader only opening and sharing it", async () => {
    tree(false);

    fireEvent.contextMenu(await screen.findByText("Step 1"));
    expect(await entries()).toEqual(SHARED);
  });
});
