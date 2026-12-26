import { fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { readerCan } from "@/__tests__/factories/can";
import { buildFileSummary } from "@/__tests__/factories/file.factory";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";
import type { FileSummary } from "@/api/generated/initiativeAPI.schemas";
import { ContextMenuArea } from "@/ui/context-menu";

import { ToolItemContextMenu } from "./ToolItemMenu";

/** A list holding one file, as a tool list marks its rows. */
const List = ({ file }: { file: FileSummary }) => (
  <ContextMenuArea
    menu={() => <ToolItemContextMenu tool="file" item={file} to={`/i/1/files/${file.id}`} />}
  >
    <ul>
      <li data-menu-item={file.id}>{file.name}</li>
    </ul>
  </ContextMenuArea>
);

const entries = async () =>
  (await screen.findAllByRole("menuitem")).map((entry) => entry.textContent);

describe("a tool item's menu", () => {
  it("offers its owner everything, and asks before deleting", async () => {
    const user = userEvent.setup();
    const deleted: unknown[] = [];
    server.use(
      http.post("/api/v1/c/3/delete/file/bulk", async ({ request }) => {
        deleted.push(await request.json());
        return HttpResponse.json({ updated_count: 1 });
      })
    );
    renderWithProviders(<List file={buildFileSummary({ id: 5, name: "Budget" })} />, {
      communities: { activeCommunityId: 3 },
    });

    fireEvent.contextMenu(screen.getByText("Budget"));
    expect(await entries()).toEqual([
      "Open",
      "Open in new tab",
      "Settings",
      "Duplicate",
      "Version history",
      "Bookmark",
      "Subscribe",
      "Send to…",
      "Copy link",
      "Export as",
      "Archive",
      "Delete",
    ]);

    await user.click(screen.getByRole("menuitem", { name: "Delete" }));
    expect(deleted).toEqual([]);
    await user.click(await screen.findByRole("button", { name: "Delete" }));
    expect(deleted).toEqual([{ entity_ids: [5] }]);
  });

  it("offers a reader only what reading allows", async () => {
    renderWithProviders(
      <List file={buildFileSummary({ id: 6, name: "Minutes", can: readerCan() })} />,
      { communities: { activeCommunityId: 3 } }
    );

    fireEvent.contextMenu(screen.getByText("Minutes"));
    expect(await entries()).toEqual([
      "Open",
      "Open in new tab",
      "Bookmark",
      "Subscribe",
      "Send to…",
      "Copy link",
    ]);
  });
});
