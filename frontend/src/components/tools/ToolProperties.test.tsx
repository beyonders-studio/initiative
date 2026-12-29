import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { buildProject } from "@/__tests__/factories";
import { buildPropertyDefinition } from "@/__tests__/factories/properties";
import { buildTag } from "@/__tests__/factories/tag.factory";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";
import { ContentKind, PropertyType } from "@/api/generated/initiativeAPI.schemas";

import { ToolProperties } from "./ToolProperties";

const project = buildProject({ id: 4, initiative_id: 1, properties: [] });

describe("ToolProperties", () => {
  it("offers an editor the tool's own properties, not its tags, and puts one on it", async () => {
    const listed: string[] = [];
    const sent: string[] = [];
    server.use(
      communityHttp.get("/property-definitions", ({ request }) => {
        listed.push(new URL(request.url).search);
        return HttpResponse.json({
          items: [buildPropertyDefinition({ id: 3, name: "Health", own: true })],
        });
      }),
      // A tag that holds a value goes in the tool's strip, not here.
      communityHttp.get("/tags", () =>
        HttpResponse.json({ items: [buildTag({ name: "Deadline", type: PropertyType.date })] })
      ),
      communityHttp.put("/properties/:target/:entityId", ({ params }) => {
        sent.push(`${params.target}/${params.entityId}`);
        return HttpResponse.json({ items: [] });
      })
    );
    renderWithProviders(<ToolProperties tool={ContentKind.project} entity={project} />);

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /add property/i }));
    const health = await screen.findByRole("option", { name: /health/i });
    expect(screen.queryByRole("option", { name: /deadline/i })).not.toBeInTheDocument();
    await user.click(health);

    expect(new URLSearchParams(listed[0]).get("own")).toBe("true");
    expect(new URLSearchParams(listed[0]).get("owner")).toBe("project");
    await waitFor(() => expect(sent).toEqual(["project/4"]));
  });

  it("makes a new property the tool's own and puts it on the tool", async () => {
    const made: Record<string, unknown>[] = [];
    const sent: unknown[] = [];
    server.use(
      communityHttp.get("/property-definitions", () => HttpResponse.json({ items: [] })),
      communityHttp.get("/tags", () => HttpResponse.json({ items: [] })),
      communityHttp.post("/property-definitions", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        made.push(body);
        return HttpResponse.json(
          buildPropertyDefinition({ id: 9, name: String(body.name), own: true })
        );
      }),
      communityHttp.put("/properties/:target/:entityId", async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({ items: [] });
      })
    );
    renderWithProviders(<ToolProperties tool={ContentKind.project} entity={project} />);

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /add property/i }));
    await user.click(await screen.findByText(/new property/i));
    await user.type(await screen.findByLabelText(/^Name$/), "Budget owner");
    await user.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(made).toEqual([
      expect.objectContaining({ name: "Budget owner", owner: "project", owner_id: 4, own: true }),
    ]);
    expect(made[0]).not.toHaveProperty("initiative_id");
    expect(sent[0]).toMatchObject({ values: [{ property_id: 9, value: null }] });
  });

  it("draws nothing for a tool in no initiative", () => {
    const { container } = renderWithProviders(
      <ToolProperties tool={ContentKind.calendar} entity={{ ...project, initiative_id: null }} />
    );
    expect(container).toBeEmptyDOMElement();
  });
});
