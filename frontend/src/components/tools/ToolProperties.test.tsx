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

  it("draws nothing for a tool in no initiative", () => {
    const { container } = renderWithProviders(
      <ToolProperties tool={ContentKind.calendar} entity={{ ...project, initiative_id: null }} />
    );
    expect(container).toBeEmptyDOMElement();
  });
});
