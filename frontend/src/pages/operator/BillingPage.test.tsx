import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { buildUser } from "@/__tests__/factories";
import { renderWithProviders } from "@/__tests__/helpers/render";

let billingConfig = { url: "https://billing.example.com" };

// Whether the server says this account can open the billing service's pages.
let canOpenBilling = true;

vi.mock("@/hooks/useAppConfig", () => ({
  useAppConfig: () => ({ billing: billingConfig }),
}));

const mintHandoff = vi.fn();
vi.mock("@/api/generated/users/users", () => ({
  createBillingHandoff: () => mintHandoff(),
}));

import { BillingPage } from "./BillingPage";

const renderPage = (role: "owner" | "operator" | "moderator" = "operator") =>
  renderWithProviders(<BillingPage />, {
    auth: { user: buildUser({ role, can_open_billing: canOpenBilling }) },
  });

const openTab = () => {
  const tab = { opener: {} as unknown, location: { href: "" }, close: vi.fn() };
  const spy = vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
  return { tab, spy };
};

describe("BillingPage", () => {
  beforeEach(() => {
    mintHandoff.mockReset();
    billingConfig = { url: "https://billing.example.com" };
    canOpenBilling = true;
  });

  it("opens billing with one handoff in the fragment", async () => {
    const { tab, spy } = openTab();
    mintHandoff.mockResolvedValue({ handoff_token: "tok-o", expires_in_seconds: 60 });

    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /open billing/i }));

    const [path, fragment] = tab.location.href.split("#");
    expect(path).toBe("https://billing.example.com/control?lang=en");
    expect(fragment).toBe("billing_handoff=tok-o");
    expect(tab.opener).toBeNull();
    spy.mockRestore();
  });

  it("lists only the pages the role holds", async () => {
    renderPage();
    await screen.findByText(/^Contracts:/);
    expect(screen.queryByText(/^Directory:/)).toBeNull();
    expect(screen.queryByText(/^Control:/)).toBeNull();
  });

  it("does not double the slash when the billing URL ends in one", async () => {
    billingConfig = { url: "https://example.com/billing/" };
    const { tab, spy } = openTab();
    mintHandoff.mockResolvedValue({ handoff_token: "tok-9", expires_in_seconds: 60 });

    renderPage("owner");
    await userEvent.click(await screen.findByRole("button", { name: /open billing/i }));

    expect(tab.location.href.split("#")[0]).toBe("https://example.com/billing/control?lang=en");
    spy.mockRestore();
  });

  it("closes the blank tab when minting fails", async () => {
    const { tab, spy } = openTab();
    mintHandoff.mockRejectedValue(new Error("nope"));

    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /open billing/i }));

    expect(tab.close).toHaveBeenCalled();
    spy.mockRestore();
  });

  it("offers no button when the deployment cannot open billing", async () => {
    canOpenBilling = false;
    renderPage();

    expect(await screen.findByText(/no billing service to open/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /open billing/i })).toBeNull();
  });

  it("is closed to a tier without a billing capability", async () => {
    renderPage("moderator");

    expect(await screen.findByText(/for platform operators and owners/i)).toBeInTheDocument();
    expect(mintHandoff).not.toHaveBeenCalled();
  });
});
