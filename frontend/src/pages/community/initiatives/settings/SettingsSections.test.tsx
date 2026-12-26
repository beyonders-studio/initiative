/**
 * Each settings section is its own route, so each one is asked to render on its
 * own — with nothing in front of it — and to refuse a reader who arrives at the
 * address without the standing the section needs.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import {
  buildCommunity,
  buildInitiative,
  buildInitiativeRole,
  buildPropertyDefinition,
  buildPropertyGroup,
  buildTag,
  buildToolLayoutSet,
  buildToolPlugin,
  initiativeCan,
  shelfDefinition,
  TOOL_PLUGIN_UID,
} from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import type { InitiativeRead } from "@/api/generated/initiativeAPI.schemas";

import { DangerPage } from "./DangerPage";
import { ExportPage } from "./ExportPage";
import { LayoutsPage } from "./LayoutsPage";
import { MembersPage } from "./members/MembersPage";
import { PropertiesPage } from "./PropertiesPage";
import { RolesPage } from "./roles/RolesPage";

const INITIATIVE_ID = 7;

/** The initiative, saying whether this reader may run it. */
function stubInitiative({
  manage = true,
  ...overrides
}: Partial<InitiativeRead> & { manage?: boolean } = {}) {
  const initiative = buildInitiative({
    id: INITIATIVE_ID,
    name: "Apollo",
    can: initiativeCan({ manage }),
    ...overrides,
  });
  server.use(
    communityHttp.get("/initiatives", () => HttpResponse.json({ items: [initiative] })),
    communityHttp.get("/initiatives/:id", () => HttpResponse.json(initiative)),
    communityHttp.get("/initiatives/:id/roles", () => HttpResponse.json({ items: [] }))
  );
}

const renderSection = (
  Section: React.ComponentType,
  path: string,
  role: "admin" | "member" = "admin"
) =>
  renderPage(Section, {
    communities: { activeCommunityId: 1, activeCommunity: buildCommunity({ id: 1, role }) },
    initialRoute: `/c/$communityId/i/$initiativeId/settings/${path}`,
    routeParams: { communityId: "1", initiativeId: String(INITIATIVE_ID) },
  });

describe("initiative settings sections", () => {
  /**
   * Moderator holds every permission by construction, so its card says what the
   * role is instead of offering a set of switches with nothing to change.
   */
  it("serves role permissions at /settings/roles, the moderator's card with no tool switches", async () => {
    stubInitiative();
    server.use(
      communityHttp.get("/initiatives/:id/roles", () =>
        HttpResponse.json({
          items: [
            buildInitiativeRole({
              name: "moderator",
              display_name: "Moderator",
              is_builtin: true,
              is_manager: true,
              override_share_restrictions: true,
              position: 0,
            }),
            buildInitiativeRole({
              name: "member",
              display_name: "Member",
              is_builtin: true,
              position: 1,
            }),
          ],
        })
      )
    );

    renderSection(RolesPage, "roles");

    expect(await screen.findByText("Role permissions")).toBeInTheDocument();
    expect(await screen.findByText("Moderator")).toBeInTheDocument();
    expect(screen.getByText("Full access")).toBeInTheDocument();
    expect(screen.getByText(/Moderators can use every tool/)).toBeInTheDocument();

    // The member card carries the permission switches; this one carries none.
    const moderatorCard = screen.getByText("Moderator").closest("div.rounded-xl");
    expect(moderatorCard).not.toBeNull();
    expect(within(moderatorCard as HTMLElement).queryByRole("switch")).toBeNull();
    expect(screen.getAllByRole("switch").length).toBeGreaterThan(0);
  });

  it("gives the project manager a card with no tool switches either", async () => {
    stubInitiative();
    server.use(
      communityHttp.get("/initiatives/:id/roles", () =>
        HttpResponse.json({
          items: [
            buildInitiativeRole({
              name: "project_manager",
              display_name: "Project Manager",
              is_builtin: true,
              is_manager: true,
              position: 1,
            }),
          ],
        })
      )
    );

    renderSection(RolesPage, "roles");

    // It holds every permission by construction, like the moderator. It used
    // to render sixteen switches pinned on and refused — controls whose only
    // job was to say no.
    expect(await screen.findByText("Project Manager")).toBeInTheDocument();
    expect(screen.queryByRole("switch")).toBeNull();
    // Every tool permission, but not the share override — so it is a manager,
    // and "Full access" belongs to the moderator alone.
    expect(screen.getByText("Manager")).toBeInTheDocument();
    expect(screen.queryByText("Full access")).not.toBeInTheDocument();
  });

  it("keeps Delete on a custom manager role", async () => {
    stubInitiative();
    server.use(
      communityHttp.get("/initiatives/:id/roles", () =>
        HttpResponse.json({
          items: [
            buildInitiativeRole({
              name: "producer",
              display_name: "Producer",
              is_builtin: false,
              is_manager: true,
              member_count: 0,
            }),
          ],
        })
      )
    );

    renderSection(RolesPage, "roles");

    // It gets the manager summary like the built-in ones, but it is still a
    // role somebody made and can unmake — only the built-ins are permanent, so
    // its card carries rename AND delete, not rename alone.
    const card = (await screen.findByText("Producer")).closest("div.rounded-xl");
    expect(card).not.toBeNull();
    expect(within(card as HTMLElement).getAllByRole("button")).toHaveLength(2);
  });

  it("grants view along with create, and takes create away with view", async () => {
    const patches: Record<string, unknown>[] = [];
    stubInitiative();
    server.use(
      communityHttp.get("/initiatives/:id/roles", () =>
        HttpResponse.json({
          items: [
            buildInitiativeRole({
              id: 2,
              name: "member",
              display_name: "Member",
              is_builtin: true,
              permissions: { projects_enabled: true, create_projects: false },
            }),
          ],
        })
      ),
      communityHttp.patch("/initiatives/:id/roles/:roleId", async ({ request }) => {
        patches.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ id: 2 });
      })
    );

    renderSection(RolesPage, "roles");

    // Making something you cannot see is not a state worth being able to
    // express, so the pair moves together — in one write, never via a moment
    // where the role can create a project it cannot open.
    await userEvent.click(await screen.findByRole("switch", { name: "Create Projects" }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({
      permissions: { projects_enabled: true, create_projects: true },
    });

    await userEvent.click(screen.getByRole("switch", { name: "View Projects" }));
    await waitFor(() => expect(patches).toHaveLength(2));
    expect(patches[1]).toMatchObject({
      permissions: { projects_enabled: false, create_projects: false },
    });
  });

  it("holds a switch whose partner the community set", async () => {
    stubInitiative();
    server.use(
      communityHttp.get("/initiatives/:id/roles", () =>
        HttpResponse.json({
          items: [
            buildInitiativeRole({
              id: 2,
              name: "member",
              display_name: "Member",
              is_builtin: true,
              permissions: { projects_enabled: true, create_projects: true },
            }),
          ],
        })
      ),
      communityHttp.get("/initiatives/defaults", () =>
        HttpResponse.json({
          tools: {},
          member_permissions: { create_projects: true },
          custom_roles: true,
        })
      )
    );

    renderSection(RolesPage, "roles");

    // Create is the community's, shown as its value rather than a switch;
    // turning view off would take create with it, so view is held too.
    const view = await screen.findByRole("switch", { name: "View Projects" });
    await waitFor(() => expect(view).toBeDisabled());
    expect(screen.queryByRole("switch", { name: "Create Projects" })).not.toBeInTheDocument();
    expect(screen.getByText(/sets this for every initiative/)).toBeInTheDocument();
  });

  it("lists each placed plug-in's permissions on a role, and saves the one changed", async () => {
    const patches: Record<string, unknown>[] = [];
    stubInitiative();
    server.use(
      communityHttp.get("/plugins", () =>
        HttpResponse.json({
          items: [
            {
              id: 3,
              name: "CI",
              definition: {},
              permissions: [
                { id: "use", level: "initiative", name: null, members: false },
                { id: "export", level: "initiative", name: { en: "Export builds" }, members: true },
                { id: "use", level: "community", name: null, members: false },
              ],
            },
          ],
        })
      ),
      communityHttp.get("/initiatives/:id/roles", () =>
        HttpResponse.json({
          items: [
            buildInitiativeRole({
              id: 2,
              name: "member",
              display_name: "Member",
              is_builtin: true,
              plugin_permissions: [
                { install_id: 3, permission: "use", enabled: false },
                { install_id: 3, permission: "export", enabled: true },
              ],
            }),
          ],
        })
      ),
      communityHttp.get("/initiatives/defaults", () =>
        HttpResponse.json({
          tools: {},
          member_permissions: {},
          plugin_member_permissions: [{ install_id: 3, permission: "export", enabled: true }],
          custom_roles: true,
        })
      ),
      communityHttp.patch("/initiatives/:id/roles/:roleId", async ({ request }) => {
        patches.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ id: 2 });
      })
    );

    renderSection(RolesPage, "roles");

    // Export is the community's for members, shown as its value; use is the
    // role's own, and only the one changed is sent.
    const use = await screen.findByRole("switch", { name: "CI: Use" });
    await waitFor(() =>
      expect(screen.queryByRole("switch", { name: "CI: Export builds" })).not.toBeInTheDocument()
    );
    expect(screen.getByText("Export builds")).toBeInTheDocument();
    await userEvent.click(use);
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toEqual({
      plugin_permissions: [{ install_id: 3, permission: "use", enabled: true }],
    });
  });

  it("gives a tool plug-in placed here the view and create a built-in tool has, and none placed elsewhere", async () => {
    const shelf = `shelf.${TOOL_PLUGIN_UID.toLowerCase()}`;
    const patches: Record<string, unknown>[] = [];
    stubInitiative({ tools: { [shelf]: true } });
    server.use(
      communityHttp.get("/plugins", () =>
        HttpResponse.json({
          items: [
            buildToolPlugin({
              placed_initiative_ids: [INITIATIVE_ID],
              permissions: [{ id: "use", level: "initiative", name: null, members: false }],
            }),
            buildToolPlugin({
              listing_uid: "ELSEWHERE00001",
              definition: {
                ...shelfDefinition(),
                tool: { ...shelfDefinition().tool, name: { en: "Elsewhere" } },
              },
              placed_initiative_ids: [INITIATIVE_ID + 1],
            }),
          ],
        })
      ),
      communityHttp.get("/initiatives/:id/roles", () =>
        HttpResponse.json({
          items: [
            buildInitiativeRole({
              id: 2,
              name: "member",
              display_name: "Member",
              is_builtin: true,
              permissions: { [`${shelf}:enabled`]: true, [`${shelf}:create`]: false },
            }),
          ],
        })
      ),
      communityHttp.patch("/initiatives/:id/roles/:roleId", async ({ request }) => {
        patches.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ id: 2 });
      })
    );

    renderSection(RolesPage, "roles");

    expect(await screen.findByRole("switch", { name: "View Reading" })).toBeChecked();
    expect(screen.queryByText("Elsewhere")).not.toBeInTheDocument();
    // Its tool's keys are the role's answer; its install has no switch beside them.
    expect(screen.queryByRole("switch", { name: "Reading: Use" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("switch", { name: "Create in Reading" }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({
      permissions: { [`${shelf}:enabled`]: true, [`${shelf}:create`]: true },
    });
  });

  /**
   * A permission for a tool the initiative has switched off grants nothing —
   * the mirror of the details screen never mentioning roles. The roles screen
   * has to say so, or the two halves of the gate stay invisible to each other.
   */
  it("says on /settings/roles when a tool's permissions grant nothing yet", async () => {
    stubInitiative({ tools: { post: false } });
    server.use(
      communityHttp.get("/initiatives/:id/roles", () =>
        HttpResponse.json({ items: [buildInitiativeRole({ display_name: "Member" })] })
      )
    );

    renderSection(RolesPage, "roles");

    // The tools the initiative has switched off are gathered below a line,
    // under ONE explanation — not eight copies of the same sentence.
    expect(await screen.findByText("Turned off for this initiative")).toBeInTheDocument();
    expect(screen.getAllByText(/grant nothing until the tool is turned back on/)).toHaveLength(1);
  });

  it("serves the initiative's own tags, then each tool's properties, at /settings/properties", async () => {
    stubInitiative();
    server.use(
      communityHttp.get("/tags", () =>
        HttpResponse.json({
          items: [
            buildTag({ id: 1, name: "Shared" }),
            buildTag({
              id: 2,
              name: "Budget",
              initiative_id: INITIATIVE_ID,
              type: "number",
              uses: 4,
            }),
          ],
        })
      ),
      communityHttp.get("/property-definitions/by-owner", () =>
        HttpResponse.json({
          groups: [
            buildPropertyGroup({
              owner: "project",
              owner_id: 3,
              name: "Launch",
              definitions: [
                buildPropertyDefinition({ id: 2, name: "Sprint", owner: "project", owner_id: 3 }),
              ],
            }),
            buildPropertyGroup({
              owner: "collection",
              owner_id: 5,
              name: "Moodboard",
              definitions: [
                buildPropertyDefinition({
                  id: 3,
                  name: "Caption",
                  owner: "collection",
                  owner_id: 5,
                }),
              ],
            }),
          ],
        })
      )
    );

    renderSection(PropertiesPage, "properties");

    const budget = (await screen.findByRole("cell", { name: "Budget" })).closest("tr");
    expect(within(budget as HTMLElement).getByRole("cell", { name: "4" })).toBeInTheDocument();
    // The community's tags are set up in its own settings.
    expect(screen.queryByText("Shared")).toBeNull();
    const launch = screen.getByRole("region", { name: "Launch" });
    expect(within(launch).getByText("Project")).toBeInTheDocument();
    expect(within(launch).getByRole("cell", { name: "Sprint" })).toBeInTheDocument();
    const moodboard = screen.getByRole("region", { name: "Moodboard" });
    expect(within(moodboard).getByText("Collection")).toBeInTheDocument();
    expect(within(moodboard).getByRole("cell", { name: "Caption" })).toBeInTheDocument();
  });

  it("deletes the fields selected, and makes properties of one type a tag", async () => {
    stubInitiative();
    const deleted: unknown[] = [];
    const promoted: unknown[] = [];
    server.use(
      communityHttp.get("/tags", () =>
        HttpResponse.json({
          items: [
            buildTag({ id: 1, name: "Points", initiative_id: INITIATIVE_ID, type: "number" }),
          ],
        })
      ),
      communityHttp.get("/property-definitions/by-owner", () =>
        HttpResponse.json({
          groups: [
            buildPropertyGroup({
              owner: "project",
              owner_id: 3,
              name: "Launch",
              definitions: [
                buildPropertyDefinition({
                  id: 2,
                  name: "Effort",
                  type: "number",
                  owner: "project",
                  owner_id: 3,
                }),
                buildPropertyDefinition({ id: 4, name: "Notes", owner: "project", owner_id: 3 }),
              ],
            }),
            buildPropertyGroup({
              owner: "collection",
              owner_id: 5,
              name: "Moodboard",
              definitions: [
                buildPropertyDefinition({
                  id: 3,
                  name: "Score",
                  type: "number",
                  owner: "collection",
                  owner_id: 5,
                }),
              ],
            }),
          ],
        })
      ),
      communityHttp.post("/property-definitions/bulk-delete", async ({ request }) => {
        deleted.push(await request.json());
        return new HttpResponse(null, { status: 204 });
      }),
      communityHttp.post("/property-definitions/promote", async ({ request }) => {
        promoted.push(await request.json());
        return HttpResponse.json(buildTag({ id: 1, name: "Points" }));
      })
    );
    const user = userEvent.setup();

    renderSection(PropertiesPage, "properties");

    await user.click(await screen.findByRole("checkbox", { name: "Select Effort" }));
    await user.click(screen.getByRole("checkbox", { name: "Select Notes" }));
    const toolbar = screen.getByRole("toolbar", { name: "2 selected" });
    // Of two types, they can't be one tag.
    expect(within(toolbar).getByRole("button", { name: "Make it a tag" })).toBeDisabled();
    await user.click(within(toolbar).getByRole("button", { name: "Delete" }));
    await user.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Delete" })
    );
    await waitFor(() => expect(deleted).toEqual([{ initiative_id: INITIATIVE_ID, ids: [2, 4] }]));

    await user.click(screen.getByRole("checkbox", { name: "Select Effort" }));
    await user.click(screen.getByRole("checkbox", { name: "Select Score" }));
    await user.click(screen.getByRole("button", { name: "Make it a tag" }));
    const dialog = await screen.findByRole("dialog", { name: "Make it a tag" });
    const name = within(dialog).getByRole("textbox", { name: "Name" });
    expect(name).toHaveValue("Effort");
    await user.clear(name);
    await user.type(name, "points");
    // One of the initiative's tags already has the name, and the type.
    expect(within(dialog).getByText(/Merges into the tag “Points”/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Make it a tag" }));
    await waitFor(() =>
      expect(promoted).toEqual([{ initiative_id: INITIATIVE_ID, ids: [2, 3], name: "points" }])
    );
  });

  it("says how many saved views filter on what a delete takes, before it is confirmed", async () => {
    stubInitiative();
    const asked: number[][] = [];
    const deleted: string[] = [];
    server.use(
      communityHttp.get("/property-definitions/by-owner", () =>
        HttpResponse.json({
          groups: [
            buildPropertyGroup({
              owner: "project",
              owner_id: 3,
              name: "Launch",
              definitions: [
                buildPropertyDefinition({
                  id: 1,
                  name: "Next service",
                  type: "date",
                  owner: "project",
                  owner_id: 3,
                }),
                buildPropertyDefinition({
                  id: 2,
                  name: "Device type",
                  owner: "project",
                  owner_id: 3,
                }),
              ],
            }),
          ],
        })
      ),
      communityHttp.get("/property-definitions/delete-preview", ({ request }) => {
        const ids = new URL(request.url).searchParams.getAll("ids").map(Number);
        asked.push(ids);
        return HttpResponse.json({ saved_views: ids.length === 1 ? 3 : 1 });
      }),
      communityHttp.delete("/property-definitions/:definitionId", ({ params }) => {
        deleted.push(String(params.definitionId));
        return new HttpResponse(null, { status: 204 });
      })
    );
    const user = userEvent.setup();

    renderSection(PropertiesPage, "properties");

    const row = (await screen.findByRole("cell", { name: "Next service" })).closest("tr");
    await user.click(within(row as HTMLElement).getByRole("button", { name: "Delete property" }));
    const single = await screen.findByRole("alertdialog");
    expect(
      await within(single).findByText(
        /3 saved views filter on this field; their filters on it will be removed\./
      )
    ).toBeInTheDocument();
    expect(asked).toEqual([[1]]);
    await user.click(within(single).getByRole("button", { name: "Delete property" }));
    await waitFor(() => expect(deleted).toEqual(["1"]));

    await user.click(screen.getByRole("checkbox", { name: "Select Next service" }));
    await user.click(screen.getByRole("checkbox", { name: "Select Device type" }));
    const toolbar = screen.getByRole("toolbar", { name: "2 selected" });
    await user.click(within(toolbar).getByRole("button", { name: "Delete" }));
    expect(
      await within(await screen.findByRole("alertdialog")).findByText(
        /1 saved view filters on these fields; its filters on them will be removed\./
      )
    ).toBeInTheDocument();
    expect(asked.at(-1)).toEqual([1, 2]);
  });

  it("holds a delete while the saved-view count is missing, and asks again on request", async () => {
    stubInitiative();
    let failing = true;
    server.use(
      communityHttp.get("/property-definitions/by-owner", () =>
        HttpResponse.json({
          groups: [
            buildPropertyGroup({
              owner: "project",
              owner_id: 3,
              name: "Launch",
              definitions: [
                buildPropertyDefinition({
                  id: 1,
                  name: "Next service",
                  type: "date",
                  owner: "project",
                  owner_id: 3,
                }),
              ],
            }),
          ],
        })
      ),
      communityHttp.get("/property-definitions/delete-preview", () =>
        failing ? new HttpResponse(null, { status: 503 }) : HttpResponse.json({ saved_views: 2 })
      )
    );
    const user = userEvent.setup();

    renderSection(PropertiesPage, "properties");

    const row = (await screen.findByRole("cell", { name: "Next service" })).closest("tr");
    await user.click(within(row as HTMLElement).getByRole("button", { name: "Delete property" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(
      await within(dialog).findByText(/We couldn't check which saved views filter on this\./)
    ).toBeInTheDocument();
    // No count, so no delete: nobody deletes without being told what changes.
    expect(within(dialog).getByRole("button", { name: "Delete property" })).toBeDisabled();

    failing = false;
    await user.click(within(dialog).getByRole("button", { name: "Try again" }));
    expect(
      await within(dialog).findByText(
        /2 saved views filter on this field; their filters on it will be removed\./
      )
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: "Delete property" })).toBeEnabled()
    );
  });

  it("serves the export wizard at /settings/export", async () => {
    stubInitiative();

    renderSection(ExportPage, "export");

    expect(await screen.findByRole("button", { name: /Export/ })).toBeInTheDocument();
  });

  it("serves archiving and deletion at /settings/danger", async () => {
    stubInitiative();

    renderSection(DangerPage, "danger");

    expect(
      await screen.findByText(/Deleting an initiative removes all of its projects/)
    ).toBeInTheDocument();
  });

  it("lists the calendar's and each project's layouts at /settings/layouts", async () => {
    stubInitiative({ tools: { calendar: true } });
    server.use(
      communityHttp.get("/layouts", () =>
        HttpResponse.json(buildToolLayoutSet({ tool: "calendar" }))
      ),
      communityHttp.get("/layouts/initiative", () =>
        HttpResponse.json({
          items: [
            {
              tool: "project",
              tool_id: 3,
              name: "Launch",
              ...buildToolLayoutSet({
                layouts: [
                  {
                    kind: "table",
                    is_default: false,
                    hidden: false,
                    definition: {},
                    updated_at: null,
                  },
                  {
                    kind: "board",
                    is_default: true,
                    hidden: false,
                    definition: {},
                    updated_at: "2026-10-01T12:00:00.000Z",
                  },
                ],
              }),
            },
            {
              tool: "project",
              tool_id: 4,
              name: "Archive digs",
              ...buildToolLayoutSet({ can_configure: false }),
            },
          ],
        })
      )
    );

    renderSection(LayoutsPage, "layouts");

    // In the sidebar's order: the calendar before the projects.
    const calendar = await screen.findByRole("region", { name: "Calendar" });
    expect(within(calendar).getByText("Event detail")).toBeInTheDocument();
    expect(within(calendar).getByRole("link", { name: /edit layouts/i })).toHaveAttribute(
      "href",
      `/c/1/i/${INITIATIVE_ID}/calendars/layouts`
    );
    const launch = await screen.findByRole("region", { name: "Launch" });
    expect(
      calendar.compareDocumentPosition(launch) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
    const board = within(launch).getByText("Board").closest("li");
    expect(board).not.toBeNull();
    expect(
      within(board as HTMLElement).getByRole("img", { name: "Opens first" })
    ).toBeInTheDocument();
    expect(within(board as HTMLElement).getByRole("time")).toBeInTheDocument();
    const table = within(launch).getByText("Table").closest("li");
    expect(within(table as HTMLElement).getByLabelText("As shipped")).toBeInTheDocument();
    expect(within(launch).getByRole("link", { name: /edit layouts/i })).toHaveAttribute(
      "href",
      expect.stringContaining("/projects/3/layouts")
    );
    const digs = screen.getByRole("region", { name: "Archive digs" });
    expect(within(digs).queryByRole("link", { name: /edit layouts/i })).not.toBeInTheDocument();
  });

  it.each([
    ["members", MembersPage],
    ["roles", RolesPage],
    ["properties", PropertiesPage],
    ["layouts", LayoutsPage],
    ["export", ExportPage],
    ["danger", DangerPage],
  ])(
    "refuses /settings/%s to a reader who may not configure the initiative",
    async (path, Section) => {
      stubInitiative({ manage: false });

      // The address is typeable, so the section — not the tab bar — is what says no.
      renderSection(Section as React.ComponentType, path as string, "member");

      expect(await screen.findByText("Permission required")).toBeInTheDocument();
    }
  );
});
