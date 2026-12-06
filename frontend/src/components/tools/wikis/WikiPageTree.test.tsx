/**
 * The wiki's page list, in the column the navigation drills into.
 *
 * What is worth asserting here is the disclosure: this column is a list of
 * PAGES, and a page's headings are what you ask for. So it starts closed, and
 * asking twice puts it back.
 */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { buildWikiPage } from "@/__tests__/factories";
import { renderPage } from "@/__tests__/helpers/render";
import {
  WikiPageKind,
  WikiPageOrder,
  type WikiPageSummary,
} from "@/api/generated/initiativeAPI.schemas";
import { SidebarProvider } from "@/components/sidebar/sidebar";

import { placesFor, type RowBox, useWikiTreeExpansion, WikiPageTree } from "./WikiPageTree";

const page = buildWikiPage({
  id: 11,
  wiki_id: 3,
  title: "Step 1",
  slug: "step-1",
  headings: [{ text: "What to bring", level: 2, anchor: "what-to-bring" }],
});

const child = buildWikiPage({
  id: 12,
  wiki_id: 3,
  parent_page_id: 11,
  title: "What it costs",
  slug: "what-it-costs",
});

const setup = (pages = [page], activePageId = 11) =>
  renderPage(
    () => (
      <SidebarProvider>
        <WikiPageTree
          pages={pages}
          activePageId={activePageId}
          homePageId={null}
          hrefOf={() => "/page"}
        />
      </SidebarProvider>
    ),
    { initialRoute: "/wiki" }
  );

describe("the page list's disclosure", () => {
  it("starts closed, opens when asked, and closes again", async () => {
    const user = userEvent.setup();
    setup();

    await screen.findByText("Step 1");
    expect(screen.queryByText("What to bring")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Expand" }));
    expect(await screen.findByText("What to bring")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Collapse" }));
    expect(screen.queryByText("What to bring")).not.toBeInTheDocument();
  });
});

describe("pages filed under pages", () => {
  it("draws a sub-page inside the page it is filed under, once that is opened", async () => {
    const user = userEvent.setup();
    setup([page, child]);

    await screen.findByText("Step 1");
    // Closed to start with, like everything else in this column.
    expect(screen.queryByText("What it costs")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Expand" }));

    // What is ON the page, and then what is filed UNDER it.
    expect(await screen.findByText("What to bring")).toBeInTheDocument();
    expect(screen.getByText("What it costs")).toBeInTheDocument();
  });
});

describe("opening and closing the whole tree at once", () => {
  /** A tree driven by the caller's expansion, the way the sidebar drives it. */
  const Driven = ({ pages }: { pages: WikiPageSummary[] }) => {
    const expansion = useWikiTreeExpansion(pages);
    return (
      <SidebarProvider>
        <button type="button" onClick={expansion.toggleAll}>
          {expansion.allOpen ? "close all" : "open all"}
        </button>
        <WikiPageTree
          pages={pages}
          activePageId={null}
          homePageId={null}
          hrefOf={() => "/page"}
          expansion={expansion}
        />
      </SidebarProvider>
    );
  };

  it("opens every row that has something inside it, and closes them again", async () => {
    const user = userEvent.setup();
    renderPage(() => <Driven pages={[page, child]} />, { initialRoute: "/wiki" });

    await screen.findByText("Step 1");
    expect(screen.queryByText("What it costs")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "open all" }));
    // Both of what a disclosure opens: the headings on the page, and what is
    // filed under it.
    expect(await screen.findByText("What to bring")).toBeInTheDocument();
    expect(screen.getByText("What it costs")).toBeInTheDocument();

    // Now everything is open, so the control offers the other direction.
    await user.click(screen.getByRole("button", { name: "close all" }));
    expect(screen.queryByText("What it costs")).not.toBeInTheDocument();
    expect(screen.queryByText("What to bring")).not.toBeInTheDocument();
  });

  it("reports nothing to act on when no page holds anything", async () => {
    // What the sidebar reads to leave the control out rather than offering a
    // button that would do nothing.
    const flat = buildWikiPage({ id: 20, wiki_id: 3, title: "Just this", headings: [] });
    const Probe = () => {
      const expansion = useWikiTreeExpansion([flat]);
      return <p>{expansion.isEmpty ? "nothing to open" : "something to open"}</p>;
    };
    renderPage(() => <Probe />, { initialRoute: "/wiki" });

    expect(await screen.findByText("nothing to open")).toBeInTheDocument();
  });
});

describe("arriving at a page that is filed inside something", () => {
  it("opens what it is filed inside, so the column shows where you are", async () => {
    setup([page, child], 12);

    // The branch was closed; landing in it is what opened it.
    expect(await screen.findByText("What it costs")).toBeInTheDocument();
  });

  it("leaves a page at the top of the wiki closed", async () => {
    setup([page, child], 11);

    await screen.findByText("Step 1");
    expect(screen.queryByText("What it costs")).not.toBeInTheDocument();
  });
});

describe("files filed under pages", () => {
  it("draws a file inside the page it is filed under", async () => {
    const user = userEvent.setup();
    const filed = buildWikiPage({
      id: 30,
      wiki_id: 3,
      kind: WikiPageKind.file,
      parent_page_id: 11,
      title: "Rulebook.pdf",
      file_type: "pdf",
      file_content_type: "application/pdf",
      original_filename: "Rulebook.pdf",
    });
    setup([page, filed]);

    await screen.findByText("Step 1");
    expect(screen.queryByText("Rulebook.pdf")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Expand" }));
    expect(await screen.findByText("Rulebook.pdf")).toBeInTheDocument();
  });

  it("does not draw a page's children under a file that shares its number", async () => {
    const sameNumber = buildWikiPage({
      id: 11,
      wiki_id: 3,
      kind: WikiPageKind.file,
      title: "Borrowed",
    });
    setup([page, child, sameNumber], 99);
    const user = userEvent.setup();

    await screen.findByText("Borrowed");
    await user.click(screen.getByRole("button", { name: "Expand" }));
    // Page 11's child belongs to page 11 alone.
    expect(await screen.findAllByText("What it costs")).toHaveLength(1);
  });
});

describe("where a drag may file a row", () => {
  // Page 1 is open on page 2; page 3 and a file numbered 2 sit beside it.
  const opened = buildWikiPage({ id: 1, title: "Opened" });
  const inside = buildWikiPage({ id: 2, parent_page_id: 1, title: "Inside" });
  const closed = buildWikiPage({ id: 3, title: "Closed" });
  const file = buildWikiPage({ id: 2, kind: WikiPageKind.file, title: "File" });
  const filed = new Map<number | null, WikiPageSummary[]>([
    [null, [opened, closed, file]],
    [1, [inside]],
  ]);
  const boxes = new Map<string, RowBox>([
    ["page:1", { top: 0, bottom: 28, end: 60, left: 0 }],
    ["page:2", { top: 30, bottom: 58, end: 58, left: 13 }],
    ["page:3", { top: 62, bottom: 90, end: 90, left: 0 }],
    ["file:2", { top: 92, bottom: 120, end: 120, left: 0 }],
  ]);
  const spot = (parent: number | null, index: number, x: number, y: number) => ({
    parent,
    index,
    x,
    y,
  });

  it("offers every gap of an open page, the end of a closed one, and nothing in a file", () => {
    expect(placesFor(closed, filed, boxes, 13)).toEqual([
      spot(null, 0, 0, 0),
      spot(1, 0, 13, 30),
      spot(2, 0, 26, 58),
      spot(1, 1, 13, 60),
      // Where it is now: the rows below it close up by its height.
      spot(null, 1, 0, 64),
      spot(null, 2, 0, 92),
    ]);
  });

  it("offers a page nothing inside itself, and a file of the same number all the same", () => {
    expect(placesFor(opened, filed, boxes, 13)).toEqual([
      spot(null, 0, 0, 2),
      spot(3, 0, 13, 30),
      spot(null, 1, 0, 32),
      spot(null, 2, 0, 60),
    ]);
  });

  it("offers one place under each page in a sorted wiki, where the sort puts it", () => {
    expect(placesFor(file, filed, boxes, 13, WikiPageOrder.title)).toEqual([
      spot(1, 0, 13, 30),
      spot(2, 0, 26, 58),
      spot(null, 1, 0, 62),
      spot(3, 0, 13, 90),
    ]);
  });
});
