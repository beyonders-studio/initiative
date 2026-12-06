import { QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { HttpResponse } from "msw";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { createTestQueryClient } from "@/__tests__/helpers/render";
import type { BulkEditRequest } from "@/api/generated/initiativeAPI.schemas";

const mocks = vi.hoisted(() => ({ error: vi.fn() }));

vi.mock("@/lib/mascotToast", () => ({ toast: { error: mocks.error, success: vi.fn() } }));
vi.mock("@/hooks/useActiveCommunityId", () => ({ useActiveCommunityId: () => 1 }));

import { getErrorMessage, StoppedPartway } from "@/lib/errorMessage";

import { doneBefore, useDeleteMany, useEditMany } from "./useBulk";

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={createTestQueryClient()}>{children}</QueryClientProvider>
);

describe("useEditMany", () => {
  it("sends one change for every task named, in one request", async () => {
    const sent: { kind: unknown; body: BulkEditRequest }[] = [];
    server.use(
      communityHttp.post("/edit/:kind/bulk", async ({ params, request }) => {
        const body = (await request.json()) as BulkEditRequest;
        sent.push({ kind: params.kind, body });
        return HttpResponse.json({ updated_count: body.entity_ids.length });
      })
    );
    const { result } = renderHook(() => useEditMany("task"), { wrapper });

    const answer = await result.current.mutateAsync({
      ids: [4, 5],
      changes: { priority: "high" },
    });

    expect(sent).toEqual([
      { kind: "task", body: { entity_ids: [4, 5], changes: { priority: "high" } } },
    ]);
    expect(answer.updated_count).toBe(2);
  });
});

describe("useDeleteMany", () => {
  it("sends a selection larger than one request takes in turns", async () => {
    const batches: number[][] = [];
    server.use(
      communityHttp.post("/delete/:kind/bulk", async ({ request }) => {
        const { entity_ids } = (await request.json()) as { entity_ids: number[] };
        batches.push(entity_ids);
        return HttpResponse.json({ updated_count: entity_ids.length });
      })
    );
    const ids = Array.from({ length: 501 }, (_, i) => i + 1);
    const { result } = renderHook(() => useDeleteMany("project"), { wrapper });

    const answer = await result.current.mutateAsync(ids);

    expect(batches.map((batch) => batch.length)).toEqual([500, 1]);
    expect(answer.updated_count).toBe(501);
  });

  it("names the turns that went through when a later one is refused", async () => {
    server.use(
      communityHttp.post("/delete/:kind/bulk", async ({ request }) => {
        const { entity_ids } = (await request.json()) as { entity_ids: number[] };
        if (entity_ids[0] > 500) {
          return HttpResponse.json({ detail: "OWNER_REQUIRED" }, { status: 403 });
        }
        return HttpResponse.json({ updated_count: entity_ids.length });
      })
    );
    const ids = Array.from({ length: 501 }, (_, i) => i + 1);
    const { result } = renderHook(() => useDeleteMany("project"), { wrapper });

    const error = await result.current.mutateAsync(ids).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(StoppedPartway);
    expect(doneBefore(error)).toEqual(new Set(ids.slice(0, 500)));
    expect(getErrorMessage(error)).toContain("500");
    expect(doneBefore(new Error("first turn"))).toEqual(new Set());
  });

  it("says so when the server refuses", async () => {
    server.use(
      communityHttp.post("/delete/:kind/bulk", () =>
        HttpResponse.json({ detail: "OWNER_REQUIRED" }, { status: 403 })
      )
    );
    const { result } = renderHook(() => useDeleteMany("tag"), { wrapper });

    result.current.mutate([1, 2]);

    await waitFor(() => expect(mocks.error).toHaveBeenCalledTimes(1));
  });
});
