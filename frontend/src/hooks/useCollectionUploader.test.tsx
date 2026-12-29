/**
 * The queue files and dropped folders go up in: each folder found or made
 * once, its parent first, before its files; then every file put in its
 * collection and linked in one request each, whichever page is open.
 */
import { QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { HttpResponse } from "msw";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { buildFolder } from "@/__tests__/factories/file.factory";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { createTestQueryClient } from "@/__tests__/helpers/render";
import type {
  CollectionFilesAdd,
  FolderCreate,
  RelationshipBulkCreate,
} from "@/api/generated/initiativeAPI.schemas";

const mocks = vi.hoisted(() => ({
  community: 1,
  uploads: [] as { name: string; folder_id?: number; grants?: unknown }[],
}));

vi.mock("@/hooks/useActiveCommunityId", () => ({
  useActiveCommunityId: () => mocks.community,
}));
vi.mock("@/hooks/useAppConfig", () => ({ useAppConfig: () => ({ maxUploadBytes: null }) }));
vi.mock("@/api/files", () => ({
  uploadOne: async (_community: number, sent: (typeof mocks.uploads)[number]) => {
    mocks.uploads.push({ name: sent.name, folder_id: sent.folder_id, grants: sent.grants });
    return { id: 100 + mocks.uploads.length };
  },
}));

import { folderName, forgetUploads } from "@/lib/uploadQueue";

import { useCollectionUploader } from "./useCollectionUploader";

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={createTestQueryClient()}>{children}</QueryClientProvider>
);

const file = (name: string) => new File(["x"], name);

describe("useCollectionUploader", () => {
  beforeEach(() => {
    forgetUploads();
    mocks.community = 1;
  });

  it("makes each folder once, adds to one already there, links every file at once, and outlives its page", async () => {
    const made: FolderCreate[] = [];
    let release!: () => void;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const added: CollectionFilesAdd[] = [];
    const linked: RelationshipBulkCreate[] = [];
    server.use(
      communityHttp.get("/folders", () =>
        HttpResponse.json({ items: [buildFolder({ id: 5, name: "trip" })] })
      ),
      communityHttp.post("/folders", async ({ request }) => {
        const body = (await request.json()) as FolderCreate;
        made.push(body);
        return HttpResponse.json(buildFolder({ id: 6, ...body }), { status: 201 });
      }),
      communityHttp.post("/collections/:id/files", async ({ request }) => {
        added.push((await request.json()) as CollectionFilesAdd);
        return HttpResponse.json({});
      }),
      communityHttp.post("/relationships/bulk", async ({ request }) => {
        linked.push((await request.json()) as RelationshipBulkCreate);
        await held;
        return HttpResponse.json({ updated_count: 4 });
      })
    );
    const page = renderHook(() => useCollectionUploader(), { wrapper });

    act(() =>
      page.result.current.enqueue({
        initiativeId: 1,
        files: [
          { file: file("notes.pdf"), folders: [] },
          { file: file("beach.jpg"), folders: ["Trip", "Day #1"] },
          { file: file("dinner.jpg"), folders: ["Trip", "Day #1"] },
          { file: file("map.png"), folders: ["Trip", "@#"] },
        ],
        folderId: null,
        grants: [],
        links: [{ type: "project", id: 3, title: "Launch" }],
        collection: { id: 9, properties: [] },
      })
    );

    // Opening a file leaves the page; the drop goes on, and the next page shows it.
    page.unmount();
    const { result } = renderHook(() => useCollectionUploader(), { wrapper });

    await waitFor(() => expect(linked).toHaveLength(1));
    // Every file is up, but the drop is under way until they are linked.
    expect(result.current.done).toBe(4);
    expect(result.current.active).toBe(true);
    release();
    await waitFor(() => expect(result.current.active).toBe(false));
    // "Trip" is the "trip" already there; "Day 1" is made inside it, once.
    expect(made).toEqual([{ initiative_id: 1, tool: "file", name: "Day 1", parent_id: 5 }]);
    const where = Object.fromEntries(mocks.uploads.map((sent) => [sent.name, sent.folder_id]));
    expect(where).toEqual({ notes: undefined, beach: 6, dinner: 6, map: 5 });
    expect(mocks.uploads.every((sent) => Array.isArray(sent.grants))).toBe(true);
    expect(added).toHaveLength(1);
    expect(added[0].file_ids).toHaveLength(4);
    expect(linked[0]).toMatchObject({
      source_type: "file",
      relationship_type: "attached",
      targets: [{ type: "project", id: 3 }],
    });
    expect(linked[0].source_ids).toEqual(added[0].file_ids);
  });

  it("shows a community only its own drops, and forgets every one at sign-out", async () => {
    const here = renderHook(() => useCollectionUploader(), { wrapper });
    act(() =>
      here.result.current.enqueue({
        initiativeId: 1,
        files: [{ file: file("notes.pdf"), folders: [] }],
        folderId: null,
        grants: [],
        links: [],
      })
    );
    expect(here.result.current.total).toBe(1);

    mocks.community = 2;
    const elsewhere = renderHook(() => useCollectionUploader(), { wrapper });
    expect(elsewhere.result.current.total).toBe(0);

    act(() => forgetUploads());
    expect(here.result.current.total).toBe(0);
  });

  it("names a folder as a folder can be named", () => {
    expect(folderName("Invoices #3")).toBe("Invoices 3");
    expect(folderName(" @# ")).toBe("");
    expect(folderName("x".repeat(300))).toHaveLength(255);
  });
});
