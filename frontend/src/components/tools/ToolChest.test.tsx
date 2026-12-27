import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { buildProject, buildTag, buildTagSummary } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { tagsHandler } from "@/__tests__/helpers/handlers/tag.handlers";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { PropertyType, Tool } from "@/api/generated/initiativeAPI.schemas";

import { ToolChest } from "./ToolChest";

describe("ToolChest tags", () => {
  it("keeps a tag's value when another is picked, saves a value by itself, and offers no tag it has", async () => {
    const budget = buildTagSummary({
      id: 12,
      name: "Budget",
      type: PropertyType.text,
      initiative_id: 1,
      value: "Small",
    });
    const news = buildTagSummary({ id: 7, name: "News" });
    const sent: unknown[] = [];
    server.use(
      tagsHandler([
        buildTag({ id: 7, name: "News" }),
        buildTag({ id: 12, name: "Budget", type: PropertyType.text, initiative_id: 1 }),
        buildTag({
          id: 9,
          name: "Stage",
          type: PropertyType.select,
          initiative_id: 1,
          options: [{ value: "draft", label: "Draft" }],
        }),
      ]),
      communityHttp.put("/tags/values/:target/:entityId", async ({ request, params }) => {
        sent.push({
          at: `${params.target}/${params.entityId}`,
          ...((await request.json()) as object),
        });
        return HttpResponse.json({ items: [news, budget] });
      }),
      communityHttp.post("/tags/bulk", async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({ updated_count: 1 });
      })
    );
    const project = buildProject({ id: 5, name: "Launch", initiative_id: 1, tags: [budget] });
    renderPage(() => <ToolChest tool={Tool.project} entity={project} />);
    const user = userEvent.setup();

    await user.click(await screen.findByText("Add tags..."));
    // A choice tag's name, typed, is a tag already: nothing offers to make it.
    const search = await screen.findByPlaceholderText("Search or create tags...");
    await user.type(search, "stage");
    expect(await screen.findByRole("option", { name: "Stage: Draft" })).toBeInTheDocument();
    expect(screen.queryByText('Create "stage"')).not.toBeInTheDocument();
    await user.clear(search);
    await user.click(await screen.findByRole("option", { name: "News" }));
    await waitFor(() =>
      expect(sent).toEqual([
        { at: "project/5", tags: [{ tag_id: 7 }, { tag_id: 12, value: "Small" }] },
      ])
    );
    await user.keyboard("{Escape}");

    const value = within(screen.getByRole("group", { name: "Budget" })).getByRole("textbox");
    await user.clear(value);
    await user.type(value, "Large");
    await user.tab();
    await waitFor(() =>
      expect(sent[1]).toEqual({
        target_type: "project",
        target_ids: [5],
        add_tags: [{ tag_id: 12, value: "Large" }],
      })
    );
  });
});
