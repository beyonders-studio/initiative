/**
 * The wall's scrolling.
 *
 * Facts about layout that jsdom cannot measure and that a person scrolling
 * would notice, asserted against the source the way the board's are.
 *
 * 1. **The list is fetched as it is read.** An infinite query with a
 *    sentinel at the bottom, not a page in the URL: a wall is scrolled.
 * 2. **Every view is virtualized from the first render.** The grid and the
 *    timeline through the shared row virtualizer, the table through the same
 *    one in the data table, the masonry through a window over placements it
 *    computes without measuring — none of them mounts the whole collection.
 *
 * How the shared row virtualizer measures itself is a shape every virtualized
 * list in the app keeps, proved once in
 * `src/__tests__/virtualizedListShape.test.ts`.
 */
import fs from "node:fs";
import path from "node:path";

import type { DragEndEvent } from "@dnd-kit/core";
import type { QueryClient } from "@tanstack/react-query";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, type RequestHandler } from "msw";
import { describe, expect, it, vi } from "vitest";

import {
  buildCollection,
  buildCollectionFile,
  buildFileSummary,
  buildPropertyDefinition,
  buildPropertySummary,
  buildToolLayoutSet,
} from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { layOutVirtualList } from "@/__tests__/helpers/layOutVirtualList";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { PropertyType } from "@/api/generated/initiativeAPI.schemas";
import { queryClient } from "@/lib/queryClient";
import { numberFormat } from "@/ui/lib/intl";

import { CollectionPage } from "./CollectionPage";

/** jsdom lays nothing out to drag over, so a drop is told to the list itself. */
const drag = vi.hoisted(() => ({ finish: (_event: DragEndEvent) => {} }));
vi.mock("@dnd-kit/core", async (importOriginal) => {
  const original = await importOriginal<typeof import("@dnd-kit/core")>();
  return {
    ...original,
    DndContext: (props: React.ComponentProps<typeof original.DndContext>) => {
      drag.finish = (event) => props.onDragEnd?.(event);
      return <original.DndContext {...props} />;
    },
  };
});

const read = (relative: string) => fs.readFileSync(path.resolve(__dirname, relative), "utf-8");

const PAGE = read("./CollectionPage.tsx");
const ROWS = read("../../../../../ui/virtual-rows.tsx");
const GRID = read("./CollectionGridView.tsx");
const TIMELINE = read("./CollectionTimelineView.tsx");
const MASONRY = read("./MasonryWall.tsx");

describe("a collection's wall", () => {
  it("fetches files as the reader scrolls rather than paging", () => {
    expect(PAGE).toContain("useCollectionFilesFeed");
    expect(PAGE).toMatch(/<LoadMore\s+auto/);
    expect(PAGE).toContain("fetchNextPage");
    expect(PAGE).not.toMatch(/PaginationBar/);
  });

  it("virtualizes every view from the first render", () => {
    expect(ROWS).toContain("useVirtualizer");
    expect(ROWS).not.toMatch(/enabled:\s*virtualize/);
    expect(GRID).toContain("<VirtualRows");
    expect(TIMELINE).toContain("<VirtualRows");
    // The wall windows its own placements: only the boxes crossing the
    // viewport are rendered.
    expect(MASONRY).toMatch(/placements\.filter/);
  });

  it("scrolls with the app's own scroller, not the window", () => {
    expect(ROWS).toContain("[data-app-scroll]");
    expect(MASONRY).toContain("[data-app-scroll]");
  });
});

/** The page inside the app's scroller, which its lists measure against;
 *  with the app's `queryClient`, what a write makes stale reaches it. */
const renderCollection = (queryClient?: QueryClient) =>
  renderPage(
    () => (
      <main data-app-scroll="">
        <CollectionPage />
      </main>
    ),
    {
      initialRoute: "/c/$communityId/i/$initiativeId/files/collections/$collectionId",
      routeParams: { communityId: "1", initiativeId: "1", collectionId: "5" },
      queryClient,
    }
  );

/** The collection, its files as one page, and its layouts, as the page reads
 *  them; `more` is served ahead of them. */
const serve = (collection: object, files: object[], layouts: object, ...more: RequestHandler[]) =>
  server.use(
    ...more,
    communityHttp.get("/collections/:id", () => HttpResponse.json(collection)),
    communityHttp.get("/collections/:id/files", () =>
      HttpResponse.json({
        items: files,
        total_count: files.length,
        page: 1,
        page_size: 60,
        has_next: false,
        has_prev: false,
      })
    ),
    communityHttp.get("/layouts", () => HttpResponse.json(layouts)),
    communityHttp.get("/relationships", () => HttpResponse.json({ items: [] }))
  );

/** Only the table, laid out with `columns`. */
const tableOf = (columns: string[]) =>
  buildToolLayoutSet({
    tool: "collection",
    hidden: ["masonry", "grid", "timeline"],
    layouts: [
      {
        kind: "table",
        is_default: true,
        hidden: false,
        definition: { columns },
        updated_at: "2026-10-01T12:00:00.000Z",
      },
    ],
  });

const scroller = () => document.querySelector<HTMLElement>("[data-app-scroll]");

/** How tall a table row is laid out. */
const ROW = 48;

describe("a collection's page", () => {
  layOutVirtualList((element) => element.hasAttribute("data-app-scroll"), {
    height: 10 * ROW,
    rowHeight: ROW,
  });

  it("offers the lists it shows, and takes files out of it", async () => {
    let removed: string[] | null = null;
    serve(
      buildCollection({ id: 5, name: "Round 4", file_count: 2 }),
      [buildFileSummary({ id: 4, name: "Hero" }), buildFileSummary({ id: 6, name: "Footer" })],
      // As a new collection is made: its grid and its table, opening on the grid.
      buildToolLayoutSet({ tool: "collection", hidden: ["masonry", "timeline"] }),
      communityHttp.delete("/collections/:id/files", ({ request }) => {
        removed = new URL(request.url).searchParams.getAll("file_ids");
        return new HttpResponse(null, { status: 204 });
      })
    );
    const user = userEvent.setup();
    renderCollection();

    expect(await screen.findByRole("heading", { name: "Round 4" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "View" }));
    expect((await screen.findAllByRole("menuitemradio")).map((item) => item.textContent)).toEqual([
      "Grid",
      "Table",
    ]);
    // Grouping by tag is in the same menu, for the grid.
    expect(screen.getByRole("menuitemcheckbox", { name: "Group by tag" })).toBeInTheDocument();

    await user.click(screen.getByRole("menuitemradio", { name: "Table" }));
    await screen.findByRole("link", { name: "Hero" });

    await user.click(screen.getByRole("button", { name: "More actions" }));
    await user.click(await screen.findByRole("menuitem", { name: "Select items" }));
    await user.click((await screen.findAllByRole("checkbox", { name: "Select row" }))[0]);
    // A right click on a picked file: the selection's menu, taking it out
    // last but for Delete.
    fireEvent.contextMenu(screen.getByRole("link", { name: "Hero" }));
    const items = within(await screen.findByRole("menu")).getAllByRole("menuitem");
    expect(items.slice(-2).map((item) => item.textContent)).toEqual([
      "Remove from collection",
      "Delete",
    ]);
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Remove from collection" }));
    await waitFor(() => expect(removed).toEqual(["4"]));
  });

  it("reads its files again once one is deleted from its menu", async () => {
    const files = [buildFileSummary({ id: 4, name: "Hero" })];
    let reads = 0;
    serve(
      buildCollection({ id: 5, name: "Round 4", file_count: 1 }),
      files,
      tableOf(["name"]),
      communityHttp.post("/delete/:kind/bulk", () => HttpResponse.json({ updated_count: 1 })),
      communityHttp.get("/collections/:id/files", () => {
        reads += 1;
        return HttpResponse.json({ items: files, total_count: 1, page: 1, page_size: 60 });
      })
    );
    const user = userEvent.setup();
    renderCollection(queryClient);

    fireEvent.contextMenu(await screen.findByRole("link", { name: "Hero" }));
    await user.click(await screen.findByRole("menuitem", { name: "Delete" }));
    const before = reads;
    await user.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Delete" })
    );
    await waitFor(() => expect(reads).toBeGreaterThan(before));
    queryClient.clear();
  });

  it("moves a file in its own order, and only in that order", async () => {
    const moved: unknown[] = [];
    let answer = () => {};
    const sorts: (string | null)[] = [];
    const files = ["Hero", "Footer", "Logo"].map((name, index) =>
      buildCollectionFile({ id: index + 4, name })
    );
    serve(
      buildCollection({ id: 5, file_count: 3 }),
      files,
      tableOf(["name", "size"]),
      communityHttp.get("/collections/:id/files", ({ request }) => {
        sorts.push(new URL(request.url).searchParams.get("sort"));
        return HttpResponse.json({
          items: files,
          total_count: files.length,
          page: 1,
          page_size: 60,
          has_next: false,
          has_prev: false,
        });
      }),
      communityHttp.post("/collections/:id/files/:file/move", async ({ request, params }) => {
        moved.push({ file: params.file, ...((await request.json()) as object) });
        await new Promise<void>((resolve) => {
          answer = resolve;
        });
        return new HttpResponse(null, { status: 204 });
      })
    );
    const user = userEvent.setup();
    renderCollection();

    expect(await screen.findAllByRole("button", { name: "Reorder" })).toHaveLength(3);
    const drop = (id: string, over: string) =>
      act(() => drag.finish({ active: { id }, over: { id: over } } as unknown as DragEndEvent));
    const shown = () =>
      screen.getAllByRole("link", { name: /^(Hero|Footer|Logo)$/ }).map((row) => row.textContent);
    drop("4", "5");
    // It is where it was let go at once, not back where it came from first.
    expect(shown()).toEqual(["Footer", "Hero", "Logo"]);
    await waitFor(() => expect(moved).toEqual([{ file: "4", after_file_id: 5 }]));
    // Moved again before that is saved, it waits its turn.
    drop("4", "6");
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(moved).toHaveLength(1);
    expect(shown()).toEqual(["Footer", "Logo", "Hero"]);
    answer();
    await waitFor(() => expect(moved[1]).toEqual({ file: "4", after_file_id: 6 }));
    expect(sorts[0]).toBe("position");

    // Sorted by a column, there is no order to drag a file into, and a move
    // still being saved changes nothing in it.
    await user.click(screen.getByRole("button", { name: "Name" }));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Reorder" })).not.toBeInTheDocument()
    );
    await waitFor(() => expect(shown()).toEqual(["Hero", "Footer", "Logo"]));
    answer();
  });

  it("draws its table's columns as its layout names them, its own fields among them", async () => {
    const price = buildPropertyDefinition({
      id: 22,
      name: "Price",
      type: PropertyType.currency,
      currency: "EUR",
      owner: "collection",
      owner_id: 5,
    });
    serve(
      buildCollection({ id: 5, file_properties: [price] }),
      [
        buildCollectionFile({
          id: 4,
          name: "Lamp",
          file_size: 2048,
          collection_properties: [
            buildPropertySummary({
              property_id: 22,
              name: "Price",
              type: PropertyType.currency,
              currency: "EUR",
              value: 12.5,
            }),
          ],
        }),
      ],
      tableOf(["name", "property:22", "size"]),
      communityHttp.get("/property-definitions", () => HttpResponse.json({ items: [] }))
    );
    renderCollection();

    await waitFor(() =>
      expect(screen.getAllByRole("columnheader").map((header) => header.textContent)).toEqual([
        // The handles' column, which has no name.
        "",
        "Name",
        "Price",
        "Size",
      ])
    );
    expect(screen.getByRole("link", { name: "Lamp" })).toBeInTheDocument();
    const euros = numberFormat(undefined, { style: "currency", currency: "EUR" }).format(12.5);
    expect(screen.getByText(euros)).toBeInTheDocument();
  });

  it("mounts only the files near the view in its table, as the page scrolls", async () => {
    const files = Array.from({ length: 60 }, (_, index) =>
      buildFileSummary({ id: index + 1, name: `Scan ${index + 1}` })
    );
    serve(
      buildCollection({ id: 5 }),
      files,
      buildToolLayoutSet({ tool: "collection", hidden: ["masonry", "grid", "timeline"] })
    );
    // As in a browser, what the page holds moves up as it scrolls.
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (
      this: Element
    ) {
      const page = scroller();
      const top = page && page !== this && page.contains(this) ? -page.scrollTop : 0;
      return { top, bottom: top, left: 0, right: 0, width: 0, height: 0, x: 0, y: top } as DOMRect;
    });
    renderCollection();

    await screen.findByRole("link", { name: "Scan 1" });
    expect(screen.getAllByRole("link", { name: /^Scan \d+$/ }).length).toBeLessThan(files.length);
    expect(screen.queryByRole("link", { name: "Scan 60" })).not.toBeInTheDocument();

    act(() => scroller()?.scrollTo({ top: 50 * ROW }));
    await screen.findByRole("link", { name: "Scan 60" });
    expect(screen.queryByRole("link", { name: "Scan 1" })).not.toBeInTheDocument();
  });

  it("opens a file that is not a picture beside its table, with its values there", async () => {
    let propertiesServed = false;
    const caption = buildPropertyDefinition({
      id: 21,
      name: "Caption",
      owner: "collection",
      owner_id: 5,
    });
    serve(
      buildCollection({ id: 5, file_properties: [caption] }),
      [
        buildCollectionFile({
          id: 4,
          name: "Price list",
          collection_properties: [
            buildPropertySummary({ property_id: 21, name: "Caption", value: "Spring" }),
          ],
        }),
      ],
      tableOf(["name", "property:21"]),
      communityHttp.get("/property-definitions", () => {
        propertiesServed = true;
        return HttpResponse.json({ items: [] });
      })
    );
    const user = userEvent.setup();
    renderCollection();

    // The table is drawn again as the initiative's properties arrive; the name
    // is clicked once they have.
    await waitFor(() => expect(propertiesServed).toBe(true));
    await screen.findByRole("columnheader", { name: "Caption" });
    await user.click(screen.getByRole("link", { name: "Price list" }));

    const beside = await screen.findByRole("dialog", { name: "Price list" });
    expect(within(beside).getByDisplayValue("Spring")).toBeInTheDocument();
    expect(within(beside).getByRole("link", { name: "Open file" })).toBeInTheDocument();
  });

  it("lists its layouts for whoever may lay it out, and leads into the editor", async () => {
    serve(
      buildCollection({ id: 5, initiative_id: 1 }),
      [buildCollectionFile({ id: 4 })],
      buildToolLayoutSet({ tool: "collection" })
    );
    const user = userEvent.setup();
    const { router } = renderCollection();

    await screen.findByRole("heading", { name: "Collection 1" });
    await user.click(screen.getByRole("button", { name: "More actions" }));
    expect(await screen.findByRole("menuitem", { name: "Layouts" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Fields" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("menuitem", { name: "Layouts" }));

    // Its views, and the page a file opens on, each a way into the editor.
    const layouts = await screen.findByRole("dialog", { name: "Layouts" });
    expect(within(layouts).getByRole("link", { name: "Edit File page" })).toBeInTheDocument();
    await user.click(within(layouts).getByRole("link", { name: "Edit layouts" }));
    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/c/1/i/1/files/collections/5/layouts")
    );
  });

  it("offers to take an archived collection out of the archive when the reader may", async () => {
    serve(
      buildCollection({
        id: 5,
        name: "Round 4",
        archived_at: "2026-02-01T00:00:00.000Z",
        can: { edit: false, unarchive: true },
      }),
      [],
      buildToolLayoutSet({ tool: "collection" })
    );
    renderCollection();

    expect(await screen.findByRole("combobox", { name: "Status" })).toHaveTextContent("Archived");
  });

  it("jumps the timeline to a month the rail offers", async () => {
    const files = [{ ...buildFileSummary({ id: 4 }), added_at: "2026-03-20T12:00:00.000Z" }];
    const anchors: (string | null)[] = [];
    serve(
      buildCollection({ id: 5, file_count: 2 }),
      files,
      buildToolLayoutSet({ tool: "collection", hidden: ["masonry", "grid", "table"] }),
      communityHttp.get("/collections/:id/files/timeline", () =>
        HttpResponse.json({
          buckets: [
            {
              period: "2026-03",
              count: 1,
              anchor: "2026-03-20T12:00:00Z",
              anchor_oldest: "2026-03-20T12:00:00Z",
            },
            {
              period: "2026-01",
              count: 1,
              anchor: "2026-01-12T09:00:00Z",
              anchor_oldest: "2026-01-02T09:00:00Z",
            },
          ],
        })
      ),
      communityHttp.get("/collections/:id/files", ({ request }) => {
        anchors.push(new URL(request.url).searchParams.get("until"));
        return HttpResponse.json({
          items: files,
          total_count: files.length,
          page: 1,
          page_size: 60,
          has_next: false,
          has_prev: false,
        });
      })
    );
    const user = userEvent.setup();
    renderCollection();

    await user.click(await screen.findByRole("button", { name: /January 2026/ }));
    await waitFor(() => expect(anchors).toContain("2026-01-12T09:00:00Z"));
    expect(screen.getByText(/Showing from January 2026/)).toBeInTheDocument();
  });
});
