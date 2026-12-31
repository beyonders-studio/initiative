import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  buildInitiative,
  buildPropertySummary,
  buildWiki,
  buildWikiPage,
  initiativeCan,
  ownerCan,
  writerCan,
} from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { emptyItemState } from "@/__tests__/helpers/handlers/personalItem.handlers";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { toast } from "@/lib/mascotToast";
import { queryClient } from "@/lib/queryClient";
import type { Find } from "@/ui/find-bar";
import type { PageMenus } from "@/ui/ribbon";
import { TooltipProvider } from "@/ui/tooltip";

const room = vi.hoisted(() => ({ live: false, save: vi.fn(async () => {}) }));
vi.mock("@/hooks/useCollaboration", () => ({
  useCollaboration: () => ({
    hasSynced: room.live,
    save: room.save,
    providerFactory: null,
    connectionStatus: "disconnected",
    isSynced: false,
    collaborators: [],
    collaboratorsReady: false,
    isCollaborating: room.live,
    isReady: true,
    connect: vi.fn(),
    resume: vi.fn(),
    disconnect: vi.fn(),
  }),
}));

const editedBody = { root: { children: [{ type: "text", text: "just typed" }] } };

// Stands in for Lexical, exposing what these tests drive: a body edit,
// reported back the way the real editor reports one, leaving it, the menus the
// page adds to the editor's own, and — as the real one does — the state it was
// BUILT with, read once and never again.
vi.mock("@/components/editor/editor", async () => {
  const { Ribbon } = await import("@/ui/ribbon");
  const find = { toggles: [], query: "", focusKey: 0 } as unknown as Find;
  return {
    Editor: ({
      onSerializedChange,
      editorSerializedState,
      suggestable,
      menus,
    }: {
      onSerializedChange: (state: unknown) => void;
      editorSerializedState?: unknown;
      suggestable: { onModeChange: (mode: string) => void };
      menus?: PageMenus;
    }) => {
      // Read ONCE, at mount, as Lexical reads it — so a test can tell an editor
      // that was rebuilt for a new body from one that was merely re-rendered.
      const [built] = useState(() => editorSerializedState ?? null);
      return (
        <div>
          {menus ? (
            <Ribbon
              find={find}
              menus={{ file: menus.file }}
              tabs={[{ id: "design", label: "Design", groups: menus.design ?? [] }]}
            />
          ) : null}
          <output aria-label="built with">{JSON.stringify(built)}</output>
          <button type="button" onClick={() => onSerializedChange(editedBody)}>
            edit the body
          </button>
          <button type="button" onClick={() => suggestable.onModeChange("viewing")}>
            stop writing
          </button>
        </div>
      );
    },
  };
});

const wiki = buildWiki({ id: 3, name: "Handbook", can: writerCan() });

/** Every PATCH the page made, and which page it was aimed at. */
const patches: { pageId: string; body: Record<string, unknown> }[] = [];
let pages: Record<string, ReturnType<typeof buildWikiPage>> = {};
/** The mode the reader left every page in: none, and a page opens in Viewing. */
let leftIn: "editing" | null = "editing";

beforeEach(() => {
  queryClient.clear();
  patches.length = 0;
  leftIn = "editing";
  room.live = false;
  room.save.mockClear();
  pages = {
    "11": buildWikiPage({ id: 11, wiki_id: 3, title: "Step 1", slug: "step-1" }),
    "12": buildWikiPage({ id: 12, wiki_id: 3, title: "", slug: "page-12" }),
  };
  server.use(
    communityHttp.get("/wikis/:wikiId", () => HttpResponse.json(wiki)),
    communityHttp.get("/wikis/:wikiId/pages", () =>
      HttpResponse.json({ items: Object.values(pages) })
    ),
    communityHttp.get("/wiki-pages/:pageId", ({ params }) =>
      HttpResponse.json(pages[params.pageId as string])
    ),
    communityHttp.get("/relationships", () => HttpResponse.json({ items: [] })),
    communityHttp.get("/personal-items/wiki_page/:pageId", ({ params }) =>
      HttpResponse.json({ ...emptyItemState("wiki_page", Number(params.pageId)), mode: leftIn })
    ),
    communityHttp.patch("/wiki-pages/:pageId", async ({ request, params }) => {
      const pageId = params.pageId as string;
      const body = (await request.json()) as Record<string, unknown>;
      patches.push({ pageId, body });
      pages[pageId] = { ...pages[pageId], ...body };
      return HttpResponse.json(pages[pageId]);
    })
  );
});

const { PageView } = await import("./PageView");

// The chrome's controls wear tooltips, which need their provider — the app
// mounts one around the whole shell.
const PageUnderTest = () => (
  <TooltipProvider>
    <PageView />
  </TooltipProvider>
);

afterEach(() => {
  vi.useRealTimers();
});

const ROUTE = "/g/$communityId/i/$initiativeId/wikis/$wikiId/pages/$pageId";

const PARAMS = { communityId: "1", initiativeId: "1", wikiId: "3", pageId: "11" };

/** The address of a page under ROUTE. */
const addressOf = (params: typeof PARAMS): string =>
  Object.entries(params).reduce((path, [name, value]) => path.replaceAll(`$${name}`, value), ROUTE);

/** A page the reader has not switched, which opens in Viewing. */
const reading = () => {
  leftIn = null;
};

/** What the editor on screen was built with. */
const shownBody = () => screen.getByRole("status", { name: "built with" }).textContent ?? "";

// The app's own query client, because a mutation invalidates through that one
// by name — a client made just for the test is never told anything.
const renderPageView = () =>
  renderPage(PageUnderTest, { initialRoute: ROUTE, routeParams: PARAMS, queryClient });

describe("naming a wiki page", () => {
  it("does not carry the name of the page you came from onto the next one", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { router } = renderPageView();

    await screen.findByDisplayValue("Step 1");
    // Well past the rename debounce, so what is held is settled.
    await act(() => vi.advanceTimersByTimeAsync(3000));

    await act(() => router.navigate({ href: addressOf({ ...PARAMS, pageId: "12" }) }));

    await waitFor(() => expect(screen.getByLabelText("Title").getAttribute("value")).toBe(""));
    await act(() => vi.advanceTimersByTimeAsync(3000));

    expect(patches).toEqual([]);
    expect(pages["12"].title).toBe("");
  });

  it("saves a rename against the page it was typed into", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderPageView();

    const input = await screen.findByDisplayValue("Step 1");
    await user.clear(input);
    await user.type(input, "Step one");
    await act(() => vi.advanceTimersByTimeAsync(3000));

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toEqual({ pageId: "11", body: { title: "Step one" } });
  });

  it("does not write the words of one page into another", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const { router } = renderPageView();

    await screen.findByDisplayValue("Step 1");
    await user.click(await screen.findByRole("button", { name: "edit the body" }));
    // Away before the body's own pause is out.
    await act(() => router.navigate({ href: addressOf({ ...PARAMS, pageId: "12" }) }));
    await act(() => vi.advanceTimersByTimeAsync(5000));

    expect(patches.filter((patch) => patch.pageId === "12")).toEqual([]);
  });
});

describe("putting the eye back on", () => {
  it("reads back the words just typed, and sends what the pause had not sent", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderPageView();

    await screen.findByDisplayValue("Step 1");
    await user.click(screen.getByRole("button", { name: "edit the body" }));

    // Straight back to Viewing, well inside the pause that would have saved it.
    await user.click(screen.getByRole("button", { name: "stop writing" }));

    await waitFor(() => expect(shownBody()).toContain("just typed"));
    // Before the pause that would have sent it anyway, rather than dropping it.
    await waitFor(() => expect(patches).toHaveLength(1), { timeout: 1500 });
    expect(patches[0].pageId).toBe("11");
    expect(patches[0].body).toHaveProperty("content");
  });

  it("takes up a body that arrives after it was first drawn", async () => {
    // Reading, not writing: an editor somebody is typing in is never rebuilt
    // under them, whatever arrives.
    reading();
    const { queryClient } = renderPageView();
    await screen.findByText("Step 1");

    // Somebody else's edit, fetched the way an invalidation fetches one.
    pages["11"] = {
      ...pages["11"],
      content: { root: { children: [{ type: "text", text: "written elsewhere" }] } },
      updated_at: "2026-02-01T00:00:00.000Z",
    };
    await act(() => queryClient.invalidateQueries());

    await waitFor(() => expect(shownBody()).toContain("written elsewhere"));
  });
});

describe("a page that has not been published", () => {
  it("offers publishing from the header, and stops once it is published", async () => {
    pages["11"] = { ...pages["11"], is_draft: true };
    const published = vi.spyOn(toast, "success");
    const user = userEvent.setup();
    reading();
    renderPageView();

    await user.click(await screen.findByRole("button", { name: "Publish" }));

    await waitFor(() =>
      expect(patches).toContainEqual({ pageId: "11", body: { is_draft: false } })
    );
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Publish" })).not.toBeInTheDocument()
    );
    expect(published).toHaveBeenCalledTimes(1);
  });
});

describe("a wiki's look and its pages' exports", () => {
  it("puts every page of the wiki on a theme from the Design tab", async () => {
    const saved: unknown[] = [];
    server.use(
      communityHttp.patch("/wikis/:wikiId", async ({ request }) => {
        const body = await request.json();
        saved.push(body);
        return HttpResponse.json({ ...wiki, ...(body as object) });
      })
    );
    const user = userEvent.setup();
    renderPageView();

    await user.click(await screen.findByRole("button", { name: "Themes" }));
    await user.click(await screen.findByRole("button", { name: "Classic" }));

    await waitFor(() => expect(saved).toMatchObject([{ theme: { name: "Classic" } }]));
  });

  it("exports the page being read on its own", async () => {
    const asked: URL[] = [];
    server.use(
      communityHttp.get("/wikis/:wikiId", () => HttpResponse.json({ ...wiki, can: ownerCan() })),
      communityHttp.get("/exports/wiki", ({ request }) => {
        asked.push(new URL(request.url));
        return new HttpResponse("%PDF", {
          headers: { "content-type": "application/pdf" },
        });
      })
    );
    const user = userEvent.setup();
    reading();
    renderPageView();

    await user.click(await screen.findByRole("button", { name: "More actions" }));
    const exportAs = await screen.findByRole("menuitem", { name: "Export as" });
    act(() => exportAs.focus());
    await user.keyboard("{ArrowRight}");
    await user.click(await screen.findByRole("menuitem", { name: "PDF document" }));

    await waitFor(() => expect(asked).toHaveLength(1));
    expect(asked[0].searchParams.get("ids")).toBe("3");
    expect(asked[0].searchParams.get("format")).toBe("pdf");
    expect(JSON.parse(asked[0].searchParams.get("filters") ?? "")).toMatchObject({
      page: { id: 11 },
    });
  });
});

describe("exporting a page just edited", () => {
  const editAndExport = async () => {
    const made: { patches: number; roomSaves: number }[] = [];
    server.use(
      communityHttp.get("/wikis/:wikiId", () => HttpResponse.json({ ...wiki, can: ownerCan() })),
      communityHttp.get("/exports/wiki", () => {
        made.push({ patches: patches.length, roomSaves: room.save.mock.calls.length });
        return new HttpResponse("%PDF");
      })
    );
    const user = userEvent.setup();
    renderPageView();
    await user.click(await screen.findByRole("button", { name: "edit the body" }));
    await user.click(screen.getByRole("menuitem", { name: "File" }));
    const exportAs = await screen.findByRole("menuitem", { name: "Export as" });
    act(() => exportAs.focus());
    await user.keyboard("{ArrowRight}");
    await user.click(await screen.findByRole("menuitem", { name: "PDF document" }));
    await waitFor(() => expect(made).toHaveLength(1));
    return made[0];
  };

  it("saves the body first, without waiting out its pause", async () => {
    expect(await editAndExport()).toEqual({ patches: 1, roomSaves: 0 });
    expect(patches[0]).toEqual({ pageId: "11", body: { content: editedBody } });
  });

  it("has a live room store it first", async () => {
    room.live = true;
    expect(await editAndExport()).toEqual({ patches: 0, roomSaves: 1 });
  });
});

describe("moderating a page", () => {
  /** Serves the wiki's initiative with this reader's standing in it, and says
   *  once it has been asked for. */
  const serveInitiative = (moderate: boolean) => {
    const served = { done: false };
    server.use(
      communityHttp.get("/initiatives/:id", ({ params }) => {
        served.done = true;
        return HttpResponse.json(
          buildInitiative({ id: Number(params.id), can: initiativeCan({ moderate }) })
        );
      })
    );
    return served;
  };

  it("offers nothing to moderate to a member of the initiative", async () => {
    const served = serveInitiative(false);
    reading();
    renderPageView();

    await screen.findByText("Step 1");
    await waitFor(() => expect(served.done).toBe(true));
    await waitFor(() => expect(queryClient.isFetching()).toBe(0));
    expect(screen.queryByRole("button", { name: "Moderate" })).not.toBeInTheDocument();
  });

  it("offers the moderation menu to the initiative's moderators", async () => {
    serveInitiative(true);
    const user = userEvent.setup();
    reading();
    renderPageView();

    await user.click(await screen.findByRole("button", { name: "Moderate" }));
    // Nobody reacts to a page, and its lock is on its thread, not here.
    expect(await screen.findByRole("menuitem", { name: "Warn…" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Clear reactions" })).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Lock comments" })).not.toBeInTheDocument();
  });
});

describe("a wiki page's properties", () => {
  it("are read under its title, not in the drawer its tags open in", async () => {
    reading();
    pages["11"] = {
      ...pages["11"],
      properties: [
        buildPropertySummary({ name: "Reviewed by", value: "Ada", owner: "wiki", owner_id: 3 }),
      ],
    };
    renderPageView();

    expect(await screen.findByText("Ada")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Properties" })).toHaveTextContent("Reviewed by");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
