import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";

import { ConnectLinkPage } from "./ConnectLinkPage";

const state = vi.hoisted(() => ({
  seat: true,
  installed: true,
  held: null as string | null,
  calls: [] as string[],
  open: null as unknown as ReturnType<typeof vi.fn>,
}));

vi.mock("@/hooks/useCommunities", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useCommunities")>()),
  useCommunities: () => ({ activeCommunity: { id: 3, name: "Acme", can: { seat: state.seat } } }),
}));
vi.mock("@/hooks/useMarketplace", () => ({
  useMarketplaceListing: () => ({ data: { uid: "U1", name: "Shopify" }, isError: false }),
}));
vi.mock("@/hooks/useCommunityPlugins", () => ({
  useCommunityPlugins: () => ({
    data: { items: state.installed ? [{ id: 9, listing_uid: "U1" }] : [] },
    isError: false,
  }),
}));
vi.mock("@/hooks/useCommunityPluginDetail", () => ({
  useCommunityPluginDetail: () => ({
    data: {
      settings: [{ key: "shop", label: { en: "Store" }, value: state.held }],
      connections: [{ id: "store", scope: "static", satisfied: false }],
    },
    isError: false,
  }),
  useUpdatePluginSetting: () => ({
    mutateAsync: async ({ key, value }: { key: string; value: string }) => {
      state.calls.push(`set ${key}=${value}`);
    },
  }),
  useConnectPlugin: () => ({
    mutateAsync: async (connection: string) => {
      state.calls.push(`connect ${connection}`);
      return { connect_url: "https://acme.shop.test/admin/oauth/authorize" };
    },
  }),
}));
vi.mock("@/hooks/useConnectFlow", () => ({ useConnectFlow: () => ({ open: state.open }) }));
vi.mock("@/lib/appConnect", () => ({ connectingApp: () => "desktop" }));

const ROUTE = "/c/$communityId/plugins/connect/$publicId/$connectionId";

const open = (search: Record<string, unknown> = { settings: { shop: "acme" } }) =>
  renderPage(ConnectLinkPage, {
    initialRoute: ROUTE,
    routeParams: { communityId: "3", publicId: "initiative.shopify", connectionId: "store" },
    routerSearch: search,
  });

describe("ConnectLinkPage", () => {
  beforeEach(() => {
    state.seat = true;
    state.installed = true;
    state.held = null;
    state.calls = [];
    state.open = vi.fn();
  });

  it("shows what the link fills in, writes it, then starts the flow", async () => {
    state.held = "older";
    open();

    expect(await screen.findByText("acme")).toBeInTheDocument();
    expect(screen.getByText("Replaces older")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Connect" }));

    await waitFor(() =>
      expect(state.open).toHaveBeenCalledWith("https://acme.shop.test/admin/oauth/authorize")
    );
    expect(state.calls).toEqual(["set shop=acme", "connect store"]);
  });

  it("connects nothing for a setting the plug-in doesn't declare", async () => {
    open({ settings: { shop: "acme", other: "x" } });

    expect(
      await screen.findByText(/asks Shopify for something it doesn't have/)
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Connect" })).toBeNull();
  });

  it("sends the seat to add the plug-in first, and anybody else nowhere", async () => {
    state.installed = false;
    const { unmount } = open();
    expect(await screen.findByRole("button", { name: "Add Shopify" })).toBeInTheDocument();
    unmount();

    state.seat = false;
    open();
    expect(
      await screen.findByText("Only whoever holds Acme's seat can connect this.")
    ).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });
});
