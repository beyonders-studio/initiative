import { waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";
import { host, setHost, useBrand } from "@/ui/host";

import { CommunityBrand } from "./CommunityBrand";

let seen: ReturnType<typeof useBrand> = null;
const Reader = () => {
  seen = useBrand();
  return null;
};

describe("CommunityBrand", () => {
  it("puts the brand on the page while the community is open, and takes it away after", async () => {
    server.use(
      http.get("*/api/v1/c/:communityId/brand", () =>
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

  describe("an uploaded font", () => {
    // Read once the setup has connected the kit, not while tests are collected.
    let fonts: typeof host.fonts;
    beforeEach(() => {
      fonts = host.fonts;
    });
    afterEach(() => {
      setHost({ fonts });
      vi.unstubAllGlobals();
      Reflect.deleteProperty(document, "fonts");
    });

    it("goes by its own name too, unless the menus offer a font by that name", async () => {
      const added: string[] = [];
      vi.stubGlobal(
        "FontFace",
        class {
          constructor(readonly family: string) {}
          load = async () => this;
        }
      );
      Object.defineProperty(document, "fonts", {
        configurable: true,
        value: { add: (face: FontFace) => added.push(face.family), delete: () => true },
      });
      setHost({ fonts: [{ name: "Arial", family: "Arial, sans-serif" }] });
      server.use(
        http.get("*/api/v1/c/:communityId/brand", () =>
          HttpResponse.json({
            colors: {},
            fonts: {
              heading: { name: "Acme Grotesk", url: "/uploads/1/acme.woff2" },
              body: { name: "Arial", url: "/uploads/1/arial.woff2" },
            },
          })
        ),
        http.get("*/uploads/1/:file", () => HttpResponse.arrayBuffer(new ArrayBuffer(8)))
      );

      const { unmount } = renderWithProviders(<CommunityBrand communityId={1} />);
      await waitFor(() =>
        expect([...added].sort()).toEqual(["Acme Grotesk", "brand-acme.woff2", "brand-arial.woff2"])
      );
      unmount();
    });
  });
});
