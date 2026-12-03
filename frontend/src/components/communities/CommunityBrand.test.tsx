import { waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";
import { useBrand } from "@/ui/host";

import { CommunityBrand } from "./CommunityBrand";

let seen: ReturnType<typeof useBrand> = null;
const Reader = () => {
  seen = useBrand();
  return null;
};

describe("CommunityBrand", () => {
  it("puts the brand on the page while the community is open, and takes it away after", async () => {
    server.use(
      http.get("*/api/v1/c/:communityId/brand/", () =>
        HttpResponse.json({
          colors: { accent: "#c8a24a", primary: "#1f6f43" },
          fonts: { body: { name: "Georgia" } },
        })
      )
    );
    const root = document.documentElement.style;

    renderWithProviders(<Reader />);
    const { unmount } = renderWithProviders(<CommunityBrand communityId={1} />);

    await waitFor(() => expect(root.getPropertyValue("--brand-body")).toMatch(/^Georgia, /));
    expect(seen).toEqual({
      colors: [
        { role: "primary", value: "#1f6f43" },
        { role: "accent", value: "#c8a24a" },
      ],
      fonts: [{ role: "body", name: "Georgia" }],
    });

    unmount();
    expect(root.getPropertyValue("--brand-body")).toBe("");
    await waitFor(() => expect(seen).toBeNull());
  });
});
