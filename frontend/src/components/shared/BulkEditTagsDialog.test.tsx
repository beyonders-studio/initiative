import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { buildTagSummary } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import i18n from "@/__tests__/helpers/i18n-test";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";
import type { TagBulkEditRequest } from "@/api/generated/initiativeAPI.schemas";

import { BulkEditTagsDialog } from "./BulkEditTagsDialog";

vi.mock("@/lib/mascotToast", () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

const LABELS = {
  tabRemove: i18n.t("bulkTags.tabRemove", { ns: "common" }),
  apply: i18n.t("bulkTags.apply", { ns: "common" }),
};

const alpha = buildTagSummary({ id: 1, name: "alpha", color: "#6366F1" });
const beta = buildTagSummary({ id: 2, name: "beta", color: "#22C55E" });

describe("BulkEditTagsDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    server.use(
      communityHttp.get("/tags", () =>
        HttpResponse.json({
          items: [
            { ...alpha, community_id: 1, created_at: "", updated_at: "" },
            { ...beta, community_id: 1, created_at: "", updated_at: "" },
          ],
        })
      )
    );
  });

  it("adds tags with ONE bulk call carrying every selected item", async () => {
    const bodies: TagBulkEditRequest[] = [];
    server.use(
      communityHttp.post("/tags/bulk", async ({ request }) => {
        bodies.push((await request.json()) as TagBulkEditRequest);
        return HttpResponse.json({ updated_count: 2 });
      })
    );
    const onSuccess = vi.fn();
    const onInvalidate = vi.fn();

    renderWithProviders(
      <BulkEditTagsDialog
        open
        onOpenChange={vi.fn()}
        onSuccess={onSuccess}
        items={[
          { id: 11, tags: [] },
          { id: 12, tags: [beta] },
        ]}
        targetType="task"
        communityId={1}
        onInvalidate={onInvalidate}
      />
    );

    await userEvent.click(screen.getByRole("combobox"));
    await userEvent.click(await screen.findByText("alpha"));
    await userEvent.click(screen.getByRole("button", { name: LABELS.apply }));

    await waitFor(() => expect(onSuccess).toHaveBeenCalled());
    // The whole batch is one server-side call — no per-item fan-out, no
    // client-side merge of possibly-stale cached tags.
    expect(bodies).toEqual([
      {
        target_type: "task",
        target_ids: [11, 12],
        add_tags: [{ tag_id: alpha.id }],
        options: [],
      },
    ]);
    expect(onInvalidate).toHaveBeenCalledTimes(1);
  });

  it("removes tags via the remove tab with a remove-only payload", async () => {
    const bodies: TagBulkEditRequest[] = [];
    server.use(
      communityHttp.post("/tags/bulk", async ({ request }) => {
        bodies.push((await request.json()) as TagBulkEditRequest);
        return HttpResponse.json({ updated_count: 2 });
      })
    );

    renderWithProviders(
      <BulkEditTagsDialog
        open
        onOpenChange={vi.fn()}
        onSuccess={vi.fn()}
        items={[
          { id: 11, tags: [beta] },
          { id: 12, tags: [beta] },
        ]}
        targetType="file"
        communityId={1}
        onInvalidate={vi.fn()}
      />
    );

    await userEvent.click(screen.getByRole("tab", { name: LABELS.tabRemove }));
    await userEvent.click(screen.getByRole("combobox"));
    await userEvent.click(await screen.findByText("beta"));
    await userEvent.click(screen.getByRole("button", { name: LABELS.apply }));

    await waitFor(() =>
      expect(bodies).toEqual([
        {
          target_type: "file",
          target_ids: [11, 12],
          remove_tag_ids: [beta.id],
        },
      ])
    );
  });

  it("surfaces a failed bulk call and leaves the dialog open", async () => {
    server.use(
      communityHttp.post("/tags/bulk", () =>
        HttpResponse.json({ code: "INVALID_TAG_IDS" }, { status: 400 })
      )
    );
    const onSuccess = vi.fn();
    const onOpenChange = vi.fn();

    renderWithProviders(
      <BulkEditTagsDialog
        open
        onOpenChange={onOpenChange}
        onSuccess={onSuccess}
        items={[{ id: 11, tags: [] }]}
        targetType="task"
        communityId={1}
        onInvalidate={vi.fn()}
      />
    );

    await userEvent.click(screen.getByRole("combobox"));
    await userEvent.click(await screen.findByText("alpha"));
    await userEvent.click(screen.getByRole("button", { name: LABELS.apply }));

    const { toast } = await import("@/lib/mascotToast");
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(onSuccess).not.toHaveBeenCalled();
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
  });
});
