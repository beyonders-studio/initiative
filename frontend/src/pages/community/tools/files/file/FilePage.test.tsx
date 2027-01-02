import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { buildFileSummary, ownerCan } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { createTestQueryClient, renderPage } from "@/__tests__/helpers/render";
import { getReadFileQueryKey } from "@/api/generated/files/files";
import { queryClient as appQueryClient } from "@/lib/queryClient";
import { CollaborationError } from "@/lib/yjs/CollaborationProvider";
import type { Find } from "@/ui/find-bar";
import { themeColorsOf } from "@/ui/lib/theme-colors";
import type { PageMenus } from "@/ui/ribbon";

const collaborating = { value: false };
const network = { online: true };
const collaboration: { onError?: (error: Error) => void } = {};
const toasts = vi.hoisted(() => ({ warning: vi.fn(), error: vi.fn() }));

vi.mock("@/lib/mascotToast", () => ({
  toast: Object.assign(vi.fn(), {
    success: vi.fn(),
    info: vi.fn(),
    error: toasts.error,
    warning: toasts.warning,
    dismiss: vi.fn(),
  }),
}));

const printPdf = vi.hoisted(() => vi.fn(async () => {}));
vi.mock("@/lib/printing", () => ({ canPrint: () => true, printPdf, printPicture: vi.fn() }));

vi.mock("@/hooks/useNetworkStatus", () => ({
  useNetworkStatus: () => ({ isOnline: network.online }),
}));

vi.mock("@/hooks/useCollaboration", () => ({
  useCollaboration: (options: { onError?: (error: Error) => void }) => {
    collaboration.onError = options.onError;
    return {
      providerFactory: null,
      connectionStatus: collaborating.value ? "connected" : "disconnected",
      isSynced: collaborating.value,
      hasSynced: collaborating.value,
      save: roomSave,
      collaborators: [],
      collaboratorsReady: collaborating.value,
      isCollaborating: collaborating.value,
      isReady: true,
      connect: vi.fn(),
      resume: vi.fn(),
      disconnect: vi.fn(),
    };
  },
}));

vi.mock("@/components/tools/files/WhiteboardFileEditor", () => ({
  WhiteboardFileEditor: () => <div>whiteboard canvas</div>,
}));

// A workbook as the editor writes it, and as Postgres gives it back: the same
// values, their keys in another order.
const cellsOf = (cells: Record<string, unknown>) => ({
  schema_version: 3,
  kind: "spreadsheet",
  sheets: [{ id: "s1", name: "Sheet1", cells }],
});
const workbook = cellsOf({ "10:2": 1, "0:0": "a" });
const savedWorkbook = {
  kind: "spreadsheet",
  sheets: [{ id: "s1", name: "Sheet1", cells: { "0:0": "a", "10:2": 1 } }],
  schema_version: 3,
};
const editedWorkbook = cellsOf({ "10:2": 2, "0:0": "a" });
vi.mock("@/components/tools/files/SpreadsheetFileEditor", () => ({
  SpreadsheetFileEditor: ({ onContentChange }: { onContentChange: (c: unknown) => void }) => (
    <>
      <button type="button" onClick={() => onContentChange(workbook)}>
        report the workbook
      </button>
      <button type="button" onClick={() => onContentChange(editedWorkbook)}>
        edit a cell
      </button>
    </>
  ),
}));

const roomSave = vi.fn(async () => {});
const editedBody = {
  root: { children: [{ type: "edited" }, { type: "mention", mentionUserId: 5 }] },
};

// Stands in for Lexical, exposing the two things these tests drive: a body
// edit, reported back the way the real editor reports one, and the menus the
// page adds to the editor's own.
vi.mock("@/components/editor/editor", async () => {
  const { Ribbon } = await import("@/ui/ribbon");
  const find = { toggles: [], query: "", focusKey: 0 } as unknown as Find;
  return {
    Editor: ({
      onSerializedChange,
      menus,
    }: {
      onSerializedChange: (state: unknown) => void;
      menus?: PageMenus;
    }) => (
      <>
        {menus ? (
          <Ribbon
            find={find}
            menus={{ file: menus.file, view: menus.view }}
            tabs={[{ id: "design", label: "Design", groups: menus.design ?? [] }]}
          />
        ) : null}
        <button type="button" onClick={() => onSerializedChange(editedBody)}>
          edit the body
        </button>
      </>
    ),
  };
});

const seed = {
  ...buildFileSummary({ id: 7, name: "Original", initiative_id: 1 }),
  collection_ids: [],
};

const patches: Record<string, unknown>[] = [];
/** What the server holds — a PATCH keeps what it was given, as the real one does. */
let stored: Record<string, unknown> = { ...seed };

beforeEach(() => {
  patches.length = 0;
  stored = { ...seed };
  collaborating.value = false;
  network.online = true;
  toasts.warning.mockClear();
  toasts.error.mockClear();
  printPdf.mockClear();
  server.use(
    communityHttp.get("/files/:fileId", () => HttpResponse.json(stored)),
    communityHttp.patch("/files/:fileId", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      patches.push(body);
      stored = { ...stored, ...body };
      return HttpResponse.json(stored);
    }),
    communityHttp.put("/personal-items/view/:kind/:id", () => HttpResponse.json({})),
    communityHttp.get("/relationships", () => HttpResponse.json({ items: [] })),
    communityHttp.get("/properties/definitions", () => HttpResponse.json([]))
  );
});

const { FilePage } = await import("./FilePage");

// Restored here rather than at the end of each test so a failed assertion
// cannot leave fake timers behind for the next one.
afterEach(() => {
  vi.useRealTimers();
});

const renderDoc = (options: Parameters<typeof renderPage>[1] = {}) =>
  renderPage(FilePage, {
    initialRoute: "/g/$communityId/i/$initiativeId/files/$fileId",
    routeParams: { communityId: "1", initiativeId: "1", fileId: "7" },
    ...options,
  });

describe("renaming a file", () => {
  it("keeps the Save button beside the field while the name is being typed", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderDoc();

    const input = await screen.findByDisplayValue("Original");
    await user.clear(input);
    await user.type(input, "Renamed");

    // Well past the autosave debounce, with the field still held.
    await act(() => vi.advanceTimersByTimeAsync(6000));

    expect(patches).toEqual([]);
    expect(screen.getByRole("button", { name: "Save" })).not.toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({ name: "Renamed" });
  });

  it.each([
    [false, 3000],
    [true, 11_000],
  ])("autosaves the name once the field is let go (collaborating: %s)", async (live, wait) => {
    collaborating.value = live;
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderDoc();

    const input = await screen.findByDisplayValue("Original");
    await user.clear(input);
    await user.type(input, "Renamed");
    await user.tab();

    await act(() => vi.advanceTimersByTimeAsync(wait));

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({ name: "Renamed" });
  });

  it("keeps saving the body while the name field is held", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderDoc();

    const input = await screen.findByDisplayValue("Original");
    await user.click(await screen.findByRole("button", { name: "edit the body" }));
    await user.clear(input);
    await user.type(input, "Renamed");

    await act(() => vi.advanceTimersByTimeAsync(6000));

    // The body went; the half-typed name stayed behind with its Save button.
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toHaveProperty("content");
    expect(patches[0]).not.toHaveProperty("name");
    expect(screen.getByRole("button", { name: "Save" })).not.toBeDisabled();
  });

  it("leaves the body to the room while the name field is held", async () => {
    collaborating.value = true;
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const { unmount } = renderDoc();

    const input = await screen.findByDisplayValue("Original");
    await user.click(await screen.findByRole("button", { name: "edit the body" }));
    await user.clear(input);
    await user.type(input, "Renamed");

    await act(() => vi.advanceTimersByTimeAsync(11_000));

    expect(patches).toEqual([]);

    // Leaving still saves the name.
    unmount();
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({ name: "Renamed" });
  });

  it("does not PATCH on a loop while collaborating with nothing edited", async () => {
    collaborating.value = true;
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderDoc();
    await screen.findByDisplayValue("Original");

    await act(() => vi.advanceTimersByTimeAsync(45_000));

    expect(patches).toEqual([]);
  });

  // The room owns the body while it is live and refuses one sent by PATCH, so
  // a save sends only the name; the room renders the body.
  it.each(["the Save button", "Ctrl+S"])(
    "saves a rename with %s while collaborating",
    async (how) => {
      collaborating.value = true;
      const user = userEvent.setup();
      renderDoc();

      const input = await screen.findByDisplayValue("Original");
      await user.click(await screen.findByRole("button", { name: "edit the body" }));
      await user.clear(input);
      await user.type(input, "Renamed");
      if (how === "Ctrl+S") await user.keyboard("{Control>}s{/Control}");
      else await user.click(screen.getByRole("button", { name: "Save" }));

      await waitFor(() => expect(patches).toHaveLength(1));
      expect(patches[0]).toMatchObject({ name: "Renamed" });
      expect(patches[0]).not.toHaveProperty("content");
    }
  );

  it("saves a rename with Ctrl+S when not collaborating", async () => {
    const user = userEvent.setup();
    renderDoc();

    const input = await screen.findByDisplayValue("Original");
    await user.click(await screen.findByRole("button", { name: "edit the body" }));
    await user.clear(input);
    await user.type(input, "Renamed");
    await user.keyboard("{Control>}s{/Control}");

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({ name: "Renamed", content: editedBody });
  });
});

describe("an open spreadsheet", () => {
  beforeEach(() => {
    stored = { ...stored, file_type: "sheet", content: savedWorkbook, can: ownerCan() };
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  const press = async (name: string) => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await user.click(await screen.findByRole("button", { name }));
  };

  it.each([false, true])(
    "sends no save for the saved values in another key order (collaborating: %s)",
    async (live) => {
      collaborating.value = live;
      const { unmount } = renderDoc();
      await press("report the workbook");

      await act(() => vi.advanceTimersByTimeAsync(10_000));
      unmount();
      await act(() => vi.advanceTimersByTimeAsync(100));

      expect(patches).toEqual([]);
    }
  );

  it("saves an edited cell", async () => {
    renderDoc();
    await press("edit a cell");
    await act(() => vi.advanceTimersByTimeAsync(3000));

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({ content: editedWorkbook });
  });

  it("saves an edited cell on the way out", async () => {
    const { unmount } = renderDoc();
    await press("edit a cell");
    unmount();

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({ content: editedWorkbook });
  });
});

describe("editing in a live room", () => {
  it("reads the body back once, and tells who it newly mentions", async () => {
    collaborating.value = true;
    const mentioned: unknown[] = [];
    let reads = 0;
    server.use(
      communityHttp.get("/files/:fileId", () => {
        reads += 1;
        return HttpResponse.json(stored);
      }),
      communityHttp.post("/files/:fileId/mentions", async ({ request }) => {
        mentioned.push(await request.json());
        return new HttpResponse(null, { status: 204 });
      })
    );
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderDoc();
    await user.click(await screen.findByRole("button", { name: "edit the body" }));
    const before = reads;

    // The room's copy still reads otherwise, as a document with suggestions does.
    await act(() => vi.advanceTimersByTimeAsync(45_000));

    expect(reads - before).toBe(1);
    expect(mentioned).toEqual([{ mentioned_user_ids: [5] }]);
    expect(patches).toEqual([]);
  });
});

describe("switching files", () => {
  it("shows the next file loading rather than the last one's body", async () => {
    let arrive = () => {};
    const arrived = new Promise<void>((resolve) => {
      arrive = resolve;
    });
    server.use(
      communityHttp.get("/files/:fileId", async ({ params }) => {
        if (params.fileId !== "8") return HttpResponse.json(stored);
        await arrived;
        return HttpResponse.json({
          ...buildFileSummary({ id: 8, name: "Second", initiative_id: 1 }),
          collection_ids: [],
        });
      })
    );
    // The app's own client keeps the last answer while the next one loads.
    const queryClient = createTestQueryClient();
    queryClient.setDefaultOptions({
      queries: {
        ...queryClient.getDefaultOptions().queries,
        placeholderData: appQueryClient.getDefaultOptions().queries?.placeholderData,
      },
    });
    const { router } = renderDoc({ queryClient });
    await screen.findByRole("button", { name: "edit the body" });

    await act(() => router.navigate({ href: "/g/1/i/1/files/8" }));

    // The page stays mounted across the switch: an editor still open on the
    // last file would report its body as the next one's edit.
    expect(await screen.findByText("Loading…")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "edit the body" })).not.toBeInTheDocument();

    arrive();
    expect(await screen.findByDisplayValue("Second")).toBeInTheDocument();
    expect(patches).toEqual([]);
  });
});

describe("opening a whiteboard", () => {
  it("draws the canvas from the read the route made on the way in", async () => {
    // The route's loader fetches the file before the page mounts. Still fresh,
    // it is not fetched again on mount, and the canvas must not wait for a
    // fetch that never comes.
    const whiteboard = {
      ...seed,
      file_type: "excalidraw",
      content: { elements: [], appState: {}, files: {} },
    };
    stored = whiteboard;
    const queryClient = createTestQueryClient();
    queryClient.setDefaultOptions({
      queries: { ...queryClient.getDefaultOptions().queries, staleTime: 30_000, gcTime: 60_000 },
    });
    queryClient.setQueryData(getReadFileQueryKey(1, 7), whiteboard);

    renderDoc({ queryClient });

    expect(await screen.findByText("whiteboard canvas")).toBeInTheDocument();
  });
});

describe("losing the connection to a room", () => {
  it("tells an offline reader their edits will sync, and leaves a lost room to that", async () => {
    network.online = false;
    renderDoc();
    await screen.findByRole("button", { name: "edit the body" });

    expect(toasts.warning).toHaveBeenCalledWith(
      "You're offline — edits will sync when you reconnect.",
      expect.objectContaining({ id: "editor-offline" })
    );

    act(() => collaboration.onError?.(new CollaborationError("Connection lost.", true)));

    expect(toasts.error).not.toHaveBeenCalled();
  });

  it("says so when the room is lost while the device is online", async () => {
    renderDoc();
    await screen.findByRole("button", { name: "edit the body" });

    act(() => collaboration.onError?.(new CollaborationError("Connection lost.", true)));

    expect(toasts.error).toHaveBeenCalledTimes(1);
  });
});

describe("the Design tab", () => {
  // Once the kit has its host, which it hasn't while the tests are listed.
  const sharedTheme = () => ({
    name: "Shared",
    colors: themeColorsOf({ primary: "#112233", secondary: "#445566", accent: "#778899" }),
    fonts: { heading: "Georgia", body: "Verdana" },
  });

  it("puts the document on a built-in theme, copied into it", async () => {
    const user = userEvent.setup();
    renderDoc();

    await user.click(await screen.findByRole("button", { name: "Themes" }));
    await user.click(await screen.findByRole("button", { name: "Scholar" }));

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({
      theme: { name: "Scholar", fonts: { heading: "Georgia", body: "Times New Roman" } },
    });
  });

  it("offers to keep a theme the reader does not have", async () => {
    const shared = sharedTheme();
    stored = { ...seed, theme: shared };
    const kept: unknown[] = [];
    server.use(
      http.patch("*/api/v1/me", async ({ request }) => {
        const body = (await request.json()) as { custom_themes: unknown[] };
        kept.push(body.custom_themes);
        return HttpResponse.json(body);
      })
    );
    const user = userEvent.setup();
    renderDoc();

    const themes = await screen.findByRole("button", { name: "Themes" });
    expect(themes).toHaveTextContent("Shared");
    await user.click(screen.getByRole("button", { name: "Save to my themes" }));

    await waitFor(() => expect(kept).toEqual([[shared]]));
  });
});

describe("printing or exporting a document just edited", () => {
  const order: string[] = [];
  beforeEach(() => {
    order.length = 0;
    roomSave.mockReset().mockImplementation(async () => {
      order.push("room saved");
    });
    stored = { ...stored, file_type: "lexical", can: ownerCan() };
    server.use(
      communityHttp.get("/exports/file", () => {
        order.push(`made after ${patches.length} PATCH`);
        return new HttpResponse("%PDF");
      })
    );
  });
  const editAndPrint = async () => {
    const user = userEvent.setup();
    renderDoc();
    await user.click(await screen.findByRole("button", { name: "edit the body" }));
    await user.click(screen.getByRole("menuitem", { name: "File" }));
    await user.click(await screen.findByRole("menuitem", { name: "Print" }));
    await waitFor(() => expect(printPdf).toHaveBeenCalled());
  };

  it("saves the body first, without waiting for the autosave", async () => {
    await editAndPrint();
    expect(patches[0]).toMatchObject({ content: editedBody });
    expect(order).toEqual(["made after 1 PATCH"]);
  });

  it("has the room store it first while collaborating", async () => {
    collaborating.value = true;
    await editAndPrint();
    expect(order).toEqual(["room saved", "made after 0 PATCH"]);
  });

  it.each([
    ["the ribbon", "menuitem", "File"],
    ["the page's menu", "button", "More actions"],
  ])("saves it before Export as from %s", async (_where, role, menu) => {
    const user = userEvent.setup();
    renderDoc();
    await user.click(await screen.findByRole("button", { name: "edit the body" }));
    await user.click(screen.getByRole(role, { name: menu }));
    const exportAs = await screen.findByRole("menuitem", { name: "Export as" });
    act(() => exportAs.focus());
    await user.keyboard("{ArrowRight}");
    await user.click(await screen.findByRole("menuitem", { name: "PDF document" }));

    await waitFor(() => expect(order).toEqual(["made after 1 PATCH"]));
    expect(patches[0]).toMatchObject({ content: editedBody });
  });

  it("exports no older copy when the room can't store it", async () => {
    collaborating.value = true;
    roomSave.mockRejectedValueOnce(new Error("offline"));
    const user = userEvent.setup();
    renderDoc();
    await user.click(await screen.findByRole("menuitem", { name: "File" }));
    const exportAs = await screen.findByRole("menuitem", { name: "Export as" });
    act(() => exportAs.focus());
    await user.keyboard("{ArrowRight}");
    await user.click(await screen.findByRole("menuitem", { name: "PDF document" }));

    await waitFor(() => expect(toasts.error).toHaveBeenCalledTimes(1));
    expect(order).toEqual([]);
  });
});
