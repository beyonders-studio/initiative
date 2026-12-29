import { QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createTestQueryClient } from "@/__tests__/helpers/render";

const mocks = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn() }));

vi.mock("@/lib/mascotToast", () => ({
  toast: { error: mocks.error, success: mocks.success },
}));
vi.mock("@/hooks/useActiveCommunityId", () => ({ useActiveCommunityId: () => 1 }));
vi.mock("@/api/generated/tags/tags", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  deleteTag: () => Promise.reject(new Error("refused")),
}));
vi.mock("@/api/mutator", () => ({
  apiMutator: () =>
    Promise.resolve({
      items: [
        { id: 1, name: "Urgent", initiative_id: null },
        { id: 2, name: "Stage", initiative_id: 7 },
      ],
    }),
}));

import { useDeleteTag, useTags } from "./useTags";

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={createTestQueryClient()}>{children}</QueryClientProvider>
);

describe("useDeleteTag", () => {
  beforeEach(() => vi.clearAllMocks());

  it("says so when a delete fails", async () => {
    const { result } = renderHook(() => useDeleteTag(), { wrapper });

    result.current.mutate(5);

    await waitFor(() => expect(mocks.error).toHaveBeenCalledTimes(1));
  });
});

describe("useTags", () => {
  it("lists the community's tags alone for what is in no initiative", async () => {
    const { result } = renderHook(() => useTags({ initiativeId: null }), { wrapper });

    await waitFor(() => expect(result.current.data?.map((tag) => tag.id)).toEqual([1]));
  });
});
