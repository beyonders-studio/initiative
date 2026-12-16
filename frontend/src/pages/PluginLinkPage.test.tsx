/**
 * A vendor's link to connect a plug-in, opened outside any community: it
 * offers the communities the person runs and starts none.
 */
import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { buildCommunity, buildUser } from "@/__tests__/factories";
import { renderPage } from "@/__tests__/helpers/render";

import { PluginLinkPage } from "./PluginLinkPage";

const PAGE = {
  initialRoute: "/plugins/connect/$publicId/$connectionId",
  routeParams: { publicId: "beyonders-studio.shopify", connectionId: "store" },
  routerSearch: { "settings.shop": "hillside-pottery" },
  auth: { user: buildUser(), loading: false },
};

describe("PluginLinkPage", () => {
  it("offers the communities the person runs, and no way to start one", async () => {
    const runs = buildCommunity({ role: "superadmin", name: "Hillside Pottery" });
    renderPage(PluginLinkPage, {
      ...PAGE,
      communities: { communities: [runs], canCreateCommunities: true },
    });

    expect(
      await screen.findByRole("button", { name: "Connect it to Hillside Pottery" })
    ).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByText("Start a community for it")).not.toBeInTheDocument();
  });

  it("asks somebody who runs no community to ask one who does", async () => {
    const member = buildCommunity({ role: "member", name: "Hillside Pottery" });
    renderPage(PluginLinkPage, {
      ...PAGE,
      communities: { communities: [member], canCreateCommunities: true },
    });

    expect(
      await screen.findByText(
        "You aren't a superadmin of a community here yet. Ask one to connect it."
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
