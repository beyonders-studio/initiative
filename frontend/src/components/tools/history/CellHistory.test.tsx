import { screen, within } from "@testing-library/react";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";

import { CellHistoryDialog } from "./CellHistory";

describe("a cell's history", () => {
  it("lists each change to the cell, newest first, an emptied one as empty", async () => {
    const asked: string[] = [];
    server.use(
      communityHttp.get("/history/file/7/cell", ({ request }) => {
        asked.push(new URL(request.url).search);
        return HttpResponse.json({
          items: [
            {
              id: 3,
              occurred_at: "2026-11-02T09:00:00Z",
              editors: [],
              install_id: null,
              value: null,
            },
            {
              id: 2,
              occurred_at: "2026-11-01T09:00:00Z",
              editors: [],
              install_id: null,
              value: 42,
            },
          ],
        });
      })
    );
    renderWithProviders(
      <CellHistoryDialog
        kind="file"
        itemId={7}
        cell={{ sheet: "s1", cell: "1:1", label: "B2", show: String }}
        onClose={() => {}}
      />
    );

    const dialog = await screen.findByRole("dialog", { name: "History of B2" });
    const changes = await within(dialog).findAllByRole("listitem");
    expect(changes.map((change) => change.lastChild?.textContent)).toEqual(["Empty", "42"]);
    expect(asked).toEqual(["?sheet=s1&cell=1%3A1"]);
  });
});
