import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { buildCommunity, buildInitiative, buildTag } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import type { CommunityRole } from "@/api/generated/initiativeAPI.schemas";

import { TagSettingsTree } from "./TagSettingsTree";

const launch = buildInitiative({ id: 7, name: "Launch" });

const renderTree = (role: CommunityRole) =>
  renderPage(
    () => (
      <TagSettingsTree
        tags={[
          buildTag({ id: 1, name: "Urgent", uses: 3 }),
          buildTag({ id: 2, name: "Budget", initiative_id: 7, type: "number" }),
        ]}
        initiatives={[launch]}
        empty="None"
      />
    ),
    { communities: { activeCommunity: buildCommunity({ role }) } }
  );

describe("TagSettingsTree", () => {
  it("moves a tag into an initiative once told what it comes off", async () => {
    const moved: unknown[] = [];
    server.use(
      communityHttp.get("/tags/:tagId/move-preview", () => HttpResponse.json({ leaving: 2 })),
      communityHttp.patch("/tags/:tagId", async ({ request }) => {
        moved.push(await request.json());
        return HttpResponse.json(buildTag({ id: 1, name: "Urgent", initiative_id: 7 }));
      })
    );
    const user = userEvent.setup();
    renderTree("admin");

    const community = await screen.findByRole("region", { name: "Community" });
    const row = within(community).getByRole("cell", { name: "Urgent" }).closest("tr");
    expect(within(row as HTMLElement).getByRole("cell", { name: "3" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Launch" })).toBeInTheDocument();

    await user.click(
      within(row as HTMLElement).getByRole("button", { name: "Actions for Urgent" })
    );
    await user.click(await screen.findByRole("menuitem", { name: "Move…" }));
    const dialog = await screen.findByRole("dialog", { name: "Move Urgent" });
    expect(within(dialog).getByRole("button", { name: "Move" })).toBeDisabled();
    await user.click(within(dialog).getByRole("combobox"));
    await user.click(await screen.findByRole("option", { name: "Launch" }));
    expect(
      await within(dialog).findByText("2 items outside Launch carry it and will lose it.")
    ).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(moved).toEqual([{ initiative_id: 7 }]));
  });

  it("offers a member nothing to change", async () => {
    renderTree("member");

    expect(await screen.findByRole("cell", { name: "Urgent" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Actions for/ })).toBeNull();
  });
});
