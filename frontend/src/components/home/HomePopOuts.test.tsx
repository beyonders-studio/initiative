import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/__tests__/helpers/msw-server";
import { createTestQueryClient, renderPage } from "@/__tests__/helpers/render";
import { keepViewPreferences } from "@/__tests__/helpers/viewPreferences";
import type { HomeLayout } from "@/lib/home/layout";
import { homeViewKey, MAIN_VIEW_ID } from "@/lib/home/views";
import { closePopOut, homePopOuts, popOut } from "@/lib/homePopOuts";

import { HomePopOuts } from "./HomePopOuts";

vi.mock("@/plugins/desktop", () => ({
  default: {
    allowPopOuts: async () => ({ pin: false }),
    pinPopOut: async () => undefined,
    showMain: async () => undefined,
  },
}));

/** The window a pop-out opens: a frame's, so it is a document with a window
 *  of its own, given the stand-ins the test setup gives the page's. */
let page: Document;

beforeEach(() => {
  const frame = document.createElement("iframe");
  document.body.appendChild(frame);
  const view = frame.contentWindow as Window & typeof globalThis;
  Object.assign(view, {
    matchMedia: window.matchMedia,
    ResizeObserver: window.ResizeObserver,
    IntersectionObserver: window.IntersectionObserver,
  });
  page = frame.contentDocument as Document;
  vi.spyOn(window, "open").mockImplementation(
    () =>
      ({
        document: page,
        addEventListener: () => undefined,
        close: () => undefined,
        screenX: 0,
        screenY: 0,
        innerWidth: 380,
        innerHeight: 460,
      }) as unknown as Window
  );
  for (const entry of homePopOuts()) closePopOut(entry.view, entry.id);
  server.use(
    http.get("/api/v1/me/tasks", () =>
      HttpResponse.json({ items: [], total_count: 0, page: 1, page_size: 20, has_next: false })
    )
  );
});

afterEach(() => {
  vi.restoreAllMocks();
  for (const frame of document.querySelectorAll("iframe")) frame.remove();
});

const layoutOf = (type: string): HomeLayout => ({
  version: 1,
  widgets: [{ id: type, type, grid: { x: 0, y: 0, w: 4, h: 4 } } as HomeLayout["widgets"][number]],
});

const renderPopOuts = () => renderPage(HomePopOuts, { queryClient: createTestQueryClient() });

describe("HomePopOuts", () => {
  it("keeps a pop-out through a failed read, and closes it once a read lacks its widget", async () => {
    let asked = false;
    server.use(
      http.get("/api/v1/user-view-preferences", () => {
        asked = true;
        return new HttpResponse(null, { status: 500 });
      })
    );
    popOut(MAIN_VIEW_ID, "clock");
    const { unmount } = renderPopOuts();

    await waitFor(() => expect(asked).toBe(true));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(homePopOuts()).toEqual([{ view: MAIN_VIEW_ID, id: "clock" }]);
    unmount();

    keepViewPreferences();
    renderPopOuts();
    await waitFor(() => expect(homePopOuts()).toEqual([]));
  });

  it("opens a widget's settings in its own window", async () => {
    keepViewPreferences()[homeViewKey(MAIN_VIEW_ID)] = layoutOf("clock");
    popOut(MAIN_VIEW_ID, "clock");
    renderPopOuts();

    fireEvent.click(
      await within(page.body).findByRole("button", { name: "Clock and timer settings" })
    );

    const dialog = await within(page.body).findByRole("dialog");
    expect(within(dialog).getByText("Clock and timer settings")).toBeTruthy();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("offers Getting started no Customize away from Home", async () => {
    keepViewPreferences()[homeViewKey(MAIN_VIEW_ID)] = layoutOf("gettingStarted");
    popOut(MAIN_VIEW_ID, "gettingStarted");
    renderPopOuts();

    await within(page.body).findByRole("heading", { name: "Getting started" });
    expect(within(page.body).queryByRole("button", { name: "Customize" })).toBeNull();
  });
});
