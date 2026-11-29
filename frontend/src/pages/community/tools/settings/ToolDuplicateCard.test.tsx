import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { ownerCan } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { AdminSurface, Tool } from "@/api/generated/initiativeAPI.schemas";

import { ToolDuplicateCard } from "./ToolDuplicateCard";
import { type ToolSettingsEntity, ToolSettingsProvider } from "./ToolSettingsContext";

const noopMutation = () => ({ mutate: vi.fn(), isPending: false });

const communityCalendar: ToolSettingsEntity = {
  id: 7,
  name: "Holidays",
  description: null,
  initiative_id: null,
  can: ownerCan(),
  tags: [],
  grants: [],
  comments_enabled: true,
  archived_at: null,
};

describe("ToolDuplicateCard", () => {
  it("keeps a copy of the community's calendar in the community", async () => {
    const sent: unknown[] = [];
    server.use(
      communityHttp.get("/custom-roles/held", () =>
        HttpResponse.json({ surfaces: [AdminSurface.community_calendars] })
      ),
      communityHttp.post("/calendars/7/duplicate", async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({ id: 8, initiative_id: null }, { status: 201 });
      })
    );
    const user = userEvent.setup();
    renderPage(() => (
      <ToolSettingsProvider
        value={{
          tool: Tool.calendar,
          entity: communityCalendar,
          setGrants: noopMutation(),
          remove: noopMutation(),
        }}
      >
        <ToolDuplicateCard />
      </ToolSettingsProvider>
    ));

    await user.click(await screen.findByRole("button", { name: "Duplicate" }));
    const dialog = await screen.findByRole("dialog");
    // Beside itself, in the community, under the copy's name.
    expect(within(dialog).getByRole("combobox")).toHaveTextContent("The whole community");
    expect(within(dialog).getByRole("textbox")).toHaveValue("Holidays (Copy)");
    await user.click(within(dialog).getByRole("button", { name: "Duplicate" }));

    await waitFor(() => expect(sent).toEqual([{ name: "Holidays (Copy)" }]));
  });
});
