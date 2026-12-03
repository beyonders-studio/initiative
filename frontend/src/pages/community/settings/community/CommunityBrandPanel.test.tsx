import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { buildCommunity } from "@/__tests__/factories";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";

import { CommunityBrandPanel } from "./CommunityBrandPanel";

const brand = {
  colors: { primary: "#1f6f43", accent: "#c8a24a" },
  fonts: { heading: { name: "Acme Grotesk", url: "/uploads/1/abc.woff2" } },
};

const serve = (brandingEnabled: boolean) => {
  const saved: unknown[] = [];
  server.use(
    http.get("*/api/v1/communities/:communityId/entitlements", () =>
      HttpResponse.json({ community_id: 1, branding_enabled: brandingEnabled })
    ),
    http.get("*/api/v1/c/:communityId/brand/", () => HttpResponse.json(brand)),
    http.put("*/api/v1/c/:communityId/brand/", async ({ request }) => {
      const body = await request.json();
      saved.push(body);
      return HttpResponse.json(body);
    })
  );
  return saved;
};

describe("CommunityBrandPanel", () => {
  it("saves the whole brand with a color picked, kept as its hex", async () => {
    const saved = serve(true);
    renderWithProviders(<CommunityBrandPanel community={buildCommunity({ id: 1 })} />);

    // A brand color always has one: its picker offers no No color.
    await userEvent.click(await screen.findByRole("button", { name: "Accent" }));
    expect(screen.queryByRole("radio", { name: "No color" })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("radio", { name: "Teal" }));

    await waitFor(() =>
      expect(saved).toEqual([
        { colors: { primary: "#1f6f43", accent: "#009689" }, fonts: brand.fonts },
      ])
    );
  });

  it("without branding on the plan, shows the brand and lets only its fonts go", async () => {
    serve(false);
    renderWithProviders(<CommunityBrandPanel community={buildCommunity({ id: 1 })} />);

    expect(await screen.findByText(/isn't included on this community's plan/)).toBeInTheDocument();
    expect(screen.getByText("#1f6f43")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove Primary" })).not.toBeInTheDocument();
    expect(screen.getByText("Acme Grotesk")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove Heading" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upload a font" })).not.toBeInTheDocument();
  });
});
