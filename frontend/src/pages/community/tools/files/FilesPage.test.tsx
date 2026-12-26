import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { buildCollection, buildFileSummary } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";

import { FilesView } from "./FilesPage";

describe("FilesView", () => {
  it("starts a new collection from a file picked, before there is any", async () => {
    let created: unknown = null;
    const brief = buildFileSummary({ name: "Brief" });
    server.use(
      communityHttp.get("/files", () =>
        HttpResponse.json({
          items: [brief],
          total_count: 1,
          page: 1,
          page_size: 20,
          has_next: false,
        })
      ),
      communityHttp.get("/collections/shapes", () => HttpResponse.json({ items: [] })),
      communityHttp.post("/collections", async ({ request }) => {
        created = await request.json();
        return HttpResponse.json(buildCollection({ id: 9, name: "Round 4" }), { status: 201 });
      })
    );
    const user = userEvent.setup();
    renderPage(() => <FilesView fixedInitiativeId={1} canCreate />, { initialRoute: "/c/1" });

    await user.click(await screen.findByRole("button", { name: "New collection" }));
    const choosing = await screen.findByRole("dialog", { name: "New collection" });
    await user.click(await within(choosing).findByRole("button", { name: "Brief" }));

    // Picked, it asks for the name straight away.
    const naming = await screen.findByRole("dialog", { name: "New collection" });
    await user.type(within(naming).getByRole("textbox", { name: "Name" }), "Round 4");
    await user.click(within(naming).getByRole("button", { name: "Create collection" }));
    await waitFor(() =>
      expect(created).toEqual({ initiative_id: 1, name: "Round 4", file_ids: [brief.id] })
    );
  });

  it("moves a collection to the trash from a right click on its card", async () => {
    let trashed = false;
    server.use(
      communityHttp.get("/collections", () =>
        HttpResponse.json({
          items: [buildCollection({ id: 5, name: "Round 4" })],
        })
      ),
      communityHttp.delete("/collections/:id", () => {
        trashed = true;
        return new HttpResponse(null, { status: 204 });
      })
    );
    const user = userEvent.setup();
    renderPage(() => <FilesView fixedInitiativeId={1} canCreate />, { initialRoute: "/c/1" });

    fireEvent.contextMenu(await screen.findByText("Round 4"));
    const menu = await screen.findByRole("menu");
    expect(within(menu).getAllByRole("menuitem").at(-1)).toHaveTextContent("Move to trash");
    await user.click(within(menu).getByRole("menuitem", { name: "Move to trash" }));
    const confirm = await screen.findByRole("alertdialog");
    await user.click(within(confirm).getByRole("button", { name: "Move to trash" }));
    await waitFor(() => expect(trashed).toBe(true));
  });

  it("shows nothing of collections to a reader who cannot make one, until there is one", async () => {
    renderPage(() => <FilesView fixedInitiativeId={1} canCreate={false} />, {
      initialRoute: "/c/1",
    });

    await screen.findByText("No files yet");
    expect(screen.queryByRole("heading", { name: "Collections" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New collection" })).not.toBeInTheDocument();
  });
});
