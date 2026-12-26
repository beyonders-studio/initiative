import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { buildPropertyDefinition, ownerCan, readerCan } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { definitionsHandler } from "@/__tests__/helpers/handlers/property.handlers";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import {
  type PropertyDefinitionCreate,
  type PropertyDefinitionRead,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";

import { PropertiesPage } from "./PropertiesPage";
import { type ToolSettingsEntity, ToolSettingsProvider } from "./ToolSettingsContext";

const noopMutation = () => ({ mutate: vi.fn(), isPending: false });

/** The Properties section of `tool` 3's settings, holding `properties`. */
const open = (
  tool: Tool,
  properties: PropertyDefinitionRead[],
  can: ToolSettingsEntity["can"] = ownerCan()
) => {
  server.use(
    definitionsHandler([buildPropertyDefinition({ id: 90, name: "Someone else's" })], {
      [tool]: properties,
    })
  );
  renderPage(() => (
    <ToolSettingsProvider
      value={{
        tool,
        entity: {
          id: 3,
          name: "Spring",
          initiative_id: 1,
          can,
          tags: [],
          grants: [],
          comments_enabled: true,
          archived_at: null,
        },
        setGrants: noopMutation(),
        remove: noopMutation(),
      }}
    >
      <PropertiesPage />
    </ToolSettingsProvider>
  ));
  return userEvent.setup();
};

describe("PropertiesPage", () => {
  it("lists a calendar's properties, said as its events', and makes more", async () => {
    let created: PropertyDefinitionCreate | null = null;
    server.use(
      communityHttp.post("/property-definitions", async ({ request }) => {
        created = (await request.json()) as PropertyDefinitionCreate;
        return HttpResponse.json(
          buildPropertyDefinition({ id: 12, name: created.name, owner: "calendar", owner_id: 3 }),
          { status: 201 }
        );
      })
    );
    const user = open(Tool.calendar, [
      buildPropertyDefinition({ id: 11, name: "Room", owner: "calendar", owner_id: 3 }),
    ]);

    expect(await screen.findByRole("cell", { name: "Room" })).toBeInTheDocument();
    expect(screen.queryByText("Someone else's")).not.toBeInTheDocument();
    expect(
      screen.getByText("What the events in this calendar can hold beside their tags.")
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "New property" }));
    const dialog = await screen.findByRole("dialog", { name: "New property" });
    await user.type(within(dialog).getByLabelText("Name"), "Capacity");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(created).toEqual(
        expect.objectContaining({
          name: "Capacity",
          type: "text",
          owner: "calendar",
          owner_id: 3,
          // A new one goes last.
          position: 1,
        })
      )
    );
    expect(created).not.toHaveProperty("initiative_id");
  });

  it("only lists the properties to someone who may not change the tool", async () => {
    open(
      Tool.project,
      [buildPropertyDefinition({ id: 11, name: "Sprint", owner: "project", owner_id: 3 })],
      readerCan()
    );

    expect(await screen.findByRole("cell", { name: "Sprint" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New property" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit property" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete property" })).not.toBeInTheDocument();
  });
});
