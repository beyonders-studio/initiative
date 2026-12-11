/**
 * How a community's own credential is drawn, now that not all of them are typed.
 *
 * The panel has always split connections by who supplies them. The newer split
 * is inside the community half: some are a form an admin fills in, and some are
 * granted at the vendor — an organization-wide install on the vendor's own
 * page, which no text box can express. A connection that runs a flow gets
 * a button instead of inputs, and what came back is shown rather than reduced
 * to "Set", because an admin who just chose an account needs to be able to see
 * which one they chose.
 */
import { Capacitor } from "@capacitor/core";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { AxiosError, type AxiosResponse } from "axios";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import type {
  CommunityPluginConnectionRead,
  CommunityPluginSetupRead,
} from "@/api/generated/initiativeAPI.schemas";
import { beginConnect, HANDBACK_PATH } from "@/lib/appConnect";
import { toast } from "@/lib/mascotToast";
import Desktop from "@/plugins/desktop";

import { PluginConnectionsPanel } from "./PluginConnectionsPanel";

const connect = vi.fn();
const save = vi.fn();
const disconnect = vi.fn();
const borrowConnection = vi.fn();
const setScopes = vi.fn();
/** How the last save went. */
let saved: { isError: boolean; error: unknown } = { isError: false, error: null };

vi.mock("@/hooks/useCommunityPluginDetail", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useCommunityPluginDetail")>()),
  useConnectPlugin: () => ({ mutate: connect, isPending: false }),
  useUpdatePluginConfig: () => ({ mutate: save, isPending: false, ...saved }),
  useDisconnectPlugin: () => ({ mutate: disconnect, isPending: false }),
  useBorrowConnection: () => ({ mutate: borrowConnection, isPending: false, isError: false }),
  useCommunityPluginDetail: () => ({ data: { granted_scopes: ["projects:read"] } }),
}));

vi.mock("@/hooks/useCommunityPlugins", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useCommunityPlugins")>()),
  useSetPluginScopes: () => ({ mutate: setScopes, isPending: false }),
}));

const opened = vi.fn();

vi.mock("@/plugins/desktop", () => ({ default: { openVendorPage: vi.fn() } }));

const base: CommunityPluginConnectionRead = {
  id: "workspace",
  scope: "static",
  label: { en: "GitHub organization" },
  fields: [],
  access_hint: null,
  values: {},
  has_value: {},
  satisfied: false,
  runs_flow: false,
  status: null,
  account_label: null,
  blocked: false,
  platform: false,
  setup: null,
  summary_returns: [],
  borrow: null,
};

/** The community's own credential, granted at the vendor rather than typed. */
const vendorFlow: CommunityPluginConnectionRead = {
  ...base,
  runs_flow: true,
  fields: [{ key: "owner", type: "string", label: { en: "Owner" }, required: true, managed: true }],
};

/** The other kind: a form an admin fills in. */
const typed: CommunityPluginConnectionRead = {
  ...base,
  id: "admin",
  label: { en: "Admin API" },
  fields: [{ key: "shop_domain", type: "string", label: { en: "Shop domain" }, required: true }],
};

const render = (connection: CommunityPluginConnectionRead, canManage = true) =>
  renderPage(() => (
    <PluginConnectionsPanel pluginId={3} connections={[connection]} canManage={canManage} />
  ));

beforeEach(() => {
  borrowConnection.mockReset();
  setScopes.mockReset();
  connect.mockReset();
  save.mockReset();
  saved = { isError: false, error: null };
  disconnect.mockReset();
  opened.mockReset();
  vi.stubGlobal("open", opened);
});

describe("a community credential granted at the vendor", () => {
  it("offers a button rather than a form, sending the admin to the address the server built", async () => {
    connect.mockImplementation((_id, options) =>
      options.onSuccess({ connect_url: "https://github-app.test/install/github?x=1" })
    );
    render(vendorFlow);

    // A button rather than a form: every field is filled when the flow
    // finishes, so there is nothing to type and nothing to save.
    const button = await screen.findByRole("button", { name: "Connect" });
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
    fireEvent.click(button);

    await waitFor(() => expect(connect).toHaveBeenCalledWith("workspace", expect.anything()));
    // A new tab, and one that cannot reach back into this page.
    expect(opened).toHaveBeenCalledWith(
      "https://github-app.test/install/github?x=1",
      "_blank",
      "noopener,noreferrer"
    );
  });

  it("shows what the flow recorded, not just that something is set", async () => {
    render({
      ...vendorFlow,
      satisfied: true,
      has_value: { owner: true },
      values: { owner: "beyonders-studio" },
    });

    expect(await screen.findByText("beyonders-studio")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reconnect" })).toBeInTheDocument();
  });

  it("shows one the server connected for every community, with nothing to change", async () => {
    render({
      ...vendorFlow,
      platform: true,
      satisfied: true,
      has_value: { owner: true },
      values: { owner: "beyonders-studio" },
    });

    expect(await screen.findByText("beyonders-studio")).toBeInTheDocument();
    expect(screen.getByText(/connected this for every community/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reconnect" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Clear" })).not.toBeInTheDocument();
  });

  it("tells a member who cannot manage it what they are waiting on", async () => {
    render(vendorFlow, false);

    expect(
      await screen.findByText(/community admin still has to set this up/i)
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Connect" })).not.toBeInTheDocument();
  });
});

describe("a community credential that is typed", () => {
  it("still draws its form, and no vendor button", async () => {
    render(typed);

    expect(await screen.findByLabelText(/Shop domain/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Connect" })).not.toBeInTheDocument();
  });

  it("names the account the plug-in checked it against", async () => {
    render({ ...typed, satisfied: true, account_label: "Acme shop" });

    expect(await screen.findByText("Connected as Acme shop")).toBeInTheDocument();
  });

  it("says what to grant the credential and what each field is", async () => {
    render({
      ...typed,
      access_hint: { api: "Shopify Admin API", scopes: ["read_orders", "write_inventory"] },
      fields: [
        {
          ...typed.fields[0],
          description: { en: "The address ending in .myshopify.com." },
        },
      ],
    });

    expect(await screen.findByText("Shopify Admin API")).toBeInTheDocument();
    expect(screen.getByText("read_orders")).toBeInTheDocument();
    expect(screen.getByText("write_inventory")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy all" })).toBeInTheDocument();
    expect(screen.getByLabelText(/Shop domain/)).toHaveAccessibleDescription(
      "The address ending in .myshopify.com."
    );
  });

  it("keeps what the plug-in said to fix in view when it turns the values down", async () => {
    saved = {
      isError: true,
      error: new AxiosError("refused", "ERR_BAD_REQUEST", undefined, undefined, {
        status: 422,
        data: {
          detail: "COMMUNITY_PLUGIN_CONNECTION_REFUSED",
          params: { message: JSON.stringify({ en: "Your app hasn't been granted read_orders." }) },
        },
      } as AxiosResponse),
    };
    render(typed);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Your app hasn't been granted read_orders."
    );
  });
});

describe("a member's own account", () => {
  const personal: CommunityPluginConnectionRead = {
    ...base,
    id: "account",
    scope: "interactive",
    label: { en: "GitHub account" },
    runs_flow: true,
    fields: [{ key: "login", type: "string", label: { en: "Login" }, managed: true }],
  };

  it("says an expired connection has to be made again, and offers to", async () => {
    render({ ...personal, status: "expired", account_label: "@alice" });

    expect(await screen.findByText(/connect again/i)).toBeInTheDocument();
    expect(screen.queryByText(/@alice/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reconnect" })).toBeInTheDocument();
  });

  it("names the account a working connection is for", async () => {
    render({ ...personal, status: "connected", account_label: "@alice" });

    expect(await screen.findByText(/@alice/)).toBeInTheDocument();
  });
});

describe("in the desktop app", () => {
  it("opens the vendor in a window of the app's own and finishes what it hands back", async () => {
    vi.spyOn(Capacitor, "getPlatform").mockReturnValue("electron");
    const connected = vi.spyOn(toast, "success");
    const finished: unknown[] = [];
    server.use(
      http.post("*/plugin-connections/finish", async ({ request }) => {
        finished.push(await request.json());
        return HttpResponse.json({ outcome: "connected" });
      })
    );
    let challenge: string | undefined;
    vi.mocked(Desktop.openVendorPage).mockImplementation(async () => ({
      returned: `https://server.test${HANDBACK_PATH}?code=h&challenge=${challenge}`,
    }));
    connect.mockImplementation(async (_id, options) => {
      challenge = (await beginConnect())?.code_challenge;
      options.onSuccess({ connect_url: "https://github-app.test/install/github?x=1" });
    });
    render(vendorFlow);

    fireEvent.click(await screen.findByRole("button", { name: "Connect" }));

    await waitFor(() => expect(finished).toHaveLength(1));
    expect(Desktop.openVendorPage).toHaveBeenCalledWith({
      url: "https://github-app.test/install/github?x=1",
      returnPath: HANDBACK_PATH,
    });
    expect(finished[0]).toMatchObject({ code: "h" });
    expect(opened).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(connected).toHaveBeenCalledWith("Connected", expect.objectContaining({}))
    );
  });
});

describe("what follows a community connection", () => {
  /** The store, typed in, with a setup once it is made and a read of how it stands. */
  const store: CommunityPluginConnectionRead = {
    ...typed,
    setup: { label: { en: "Sync the store" } },
  };
  const made: CommunityPluginConnectionRead = {
    ...store,
    satisfied: true,
    has_value: { shop_domain: true },
    values: { shop_domain: "acme.example" },
  };

  /** What the plug-in asks while the store has not synced. */
  const wizard: CommunityPluginSetupRead = {
    steps: [
      {
        title: { en: "What syncing does" },
        text: { en: "Your stock follows the store." },
        questions: [],
      },
      {
        title: { en: "Locations" },
        text: null,
        questions: [
          {
            key: "main",
            label: { en: "Main Street" },
            options: [
              { value: "new", label: { en: "A new location: Main Street" } },
              { value: "none", label: { en: "Nothing" } },
            ],
            value: "new",
          },
        ],
      },
    ],
    submit: { en: "Sync now" },
  };

  /** What the plug-in is sent, and how it answers the setup's answers. */
  let sent: unknown[] = [];
  const answer = (response: () => Response) =>
    server.use(
      http.get("*/plugins/3/connections/admin/setup", () => HttpResponse.json(wizard)),
      http.post("*/plugins/3/connections/admin/setup", async ({ request }) => {
        sent.push(await request.json());
        return response();
      })
    );

  beforeEach(() => {
    sent = [];
    answer(() => new HttpResponse(null, { status: 204 }));
  });

  it("opens the setup once the connection is made, on the suggested choices", async () => {
    save.mockImplementation((_values, options) => options.onSuccess({ connections: [made] }));
    render(store);

    fireEvent.change(await screen.findByLabelText(/Shop domain/), {
      target: { value: "acme.example" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("What syncing does")).toBeInTheDocument();
    expect(within(dialog).getByText("Your stock follows the store.")).toBeInTheDocument();
    expect(within(dialog).getByText("Step 1 of 2")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));

    expect(await within(dialog).findByText("Locations")).toBeInTheDocument();
    expect(within(dialog).getByRole("combobox")).toHaveTextContent("A new location: Main Street");
    expect(within(dialog).getByRole("button", { name: "Back" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Sync now" })).toBeEnabled();
  });

  it("offers the setup again while there is something to set up, and sends the answers", async () => {
    render(made);

    fireEvent.click(await screen.findByRole("button", { name: "Sync the store" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    fireEvent.click(await within(dialog).findByRole("button", { name: "Sync now" }));

    await waitFor(() => expect(sent).toEqual([{ answers: { main: "new" } }]));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("keeps the wizard open with what the plug-in said when it refuses", async () => {
    answer(() =>
      HttpResponse.json(
        {
          detail: "COMMUNITY_PLUGIN_SETUP_REFUSED",
          params: { message: JSON.stringify({ en: "Choose where the stock goes." }) },
        },
        { status: 422 }
      )
    );
    render(made);

    fireEvent.click(await screen.findByRole("button", { name: "Sync the store" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    fireEvent.click(await within(dialog).findByRole("button", { name: "Sync now" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Choose where the stock goes."
    );
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("offers nothing once the plug-in has nothing left to set up", async () => {
    let asked = 0;
    server.use(
      http.get("*/plugins/3/connections/admin/setup", () => {
        asked += 1;
        return HttpResponse.json({ steps: [], submit: null });
      })
    );
    render(made);

    await waitFor(() => expect(asked).toBe(1));
    expect(await screen.findByRole("button", { name: "Clear" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sync the store" })).not.toBeInTheDocument();
  });

  it("draws how the connection stands, under its labels", async () => {
    server.use(
      http.get("*/plugins/3/connections/admin/summary", () =>
        HttpResponse.json({
          rows: [],
          values: { synced: true, orders: 1200 },
          fetched_at: "2026-12-02T12:00:00Z",
          cached: false,
        })
      )
    );
    render({
      ...made,
      summary_returns: [
        { key: "synced", type: "bool", label: { en: "Synced" }, list: false, of: null },
        { key: "orders", type: "int", label: { en: "Orders" }, list: false, of: null },
      ],
    });

    expect(await screen.findByText("Synced")).toBeInTheDocument();
    expect(screen.getByText("Yes")).toBeInTheDocument();
    expect(screen.getByText("Orders")).toBeInTheDocument();
    expect(screen.getByText("1,200")).toBeInTheDocument();
  });

  it("shows neither to somebody who does not manage the connection", async () => {
    render(
      {
        ...made,
        summary_returns: [
          { key: "synced", type: "bool", label: { en: "Synced" }, list: false, of: null },
        ],
      },
      false
    );

    expect(await screen.findByText(/set this up/i)).toBeInTheDocument();
    expect(screen.queryByText("Synced")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sync the store" })).not.toBeInTheDocument();
  });
});

describe("a connection borrowed from another plug-in", () => {
  /** Uses the store's own plug-in's connection: nothing typed, nothing run. */
  const borrowed = (state: string): CommunityPluginConnectionRead => ({
    ...base,
    id: "store",
    label: { en: "Store" },
    fields: [{ key: "shop", type: "string", label: { en: "Shop" }, managed: true }],
    borrow: {
      plugin: "acme.shop",
      name: "Shop",
      connection: "store",
      install_id: 8,
      listing_uid: "TESTAPP0000031",
      state,
    },
  });

  it("sends the admin to add the other plug-in when the community has none", async () => {
    render(borrowed("not_installed"));

    expect(
      await screen.findByText("Add Shop to this community and connect it first.")
    ).toBeVisible();
    expect(screen.getByRole("link", { name: "Add Shop" })).toHaveAttribute(
      "href",
      expect.stringContaining("/marketplace/acme.shop")
    );
    expect(screen.queryByRole("button", { name: "Connect" })).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("allows the plug-in to use the other one, keeping what it was granted", async () => {
    render(borrowed("not_allowed"));

    fireEvent.click(await screen.findByRole("button", { name: "Allow" }));

    expect(setScopes).toHaveBeenCalledWith(["projects:read", "plugins:acme.shop"]);
  });

  it("opens the other plug-in to connect it there first", async () => {
    render(borrowed("not_connected"));

    expect(await screen.findByRole("link", { name: "Open Shop" })).toHaveAttribute(
      "href",
      expect.stringContaining("plugin=8")
    );
  });

  it("connects with one button once the other plug-in lends, and again once it changed", async () => {
    borrowConnection.mockImplementation((_id, options) =>
      options.onSuccess({ connections: [{ ...borrowed("ready"), satisfied: true }] })
    );
    const success = vi.spyOn(toast, "success");
    const { unmount } = render(borrowed("ready"));

    fireEvent.click(await screen.findByRole("button", { name: "Connect" }));

    expect(borrowConnection).toHaveBeenCalledWith("store", expect.anything());
    expect(success).toHaveBeenCalledWith("Connected through Shop.");
    unmount();

    render({ ...borrowed("changed"), satisfied: true });
    expect(
      await screen.findByText(
        "Shop is connected to another account now. Connect again to keep using it."
      )
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "Reconnect" })).toBeVisible();
  });
});
