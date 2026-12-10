/**
 * Connecting and disconnecting a sign-in provider.
 *
 * Connect is a trip: the server's ticket has to reach the provider's sign-in,
 * and only for a provider the account has not linked already. Disconnect is
 * confirmed first, and a refusal says why rather than that something failed.
 */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";
import type {
  LoginProviderEntry,
  SignInProvidersRead,
} from "@/api/generated/initiativeAPI.schemas";
import { toast } from "@/lib/mascotToast";

const mocks = vi.hoisted(() => ({ providerSignIn: vi.fn() }));

vi.mock("@/lib/mascotToast", () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

vi.mock("@/hooks/useProviderSignIn", () => ({
  useProviderSignIn: () => mocks.providerSignIn,
}));

import { SignInProvidersSection } from "./SignInProvidersSection";

const provider = (id: number, display_name: string): LoginProviderEntry => ({
  id,
  slug: display_name.toLowerCase(),
  display_name,
  kind: "oidc",
  login_url: `/api/v1/auth/${display_name.toLowerCase()}/login`,
  icon: null,
  button_style: null,
});

const okta = provider(1, "Okta");
const google = provider(2, "Google");

/** Serves the listing and answers each write, recording its path. */
const serve = (
  listing: SignInProvidersRead,
  disconnect: Response = new HttpResponse(null, { status: 204 })
) => {
  const sent: string[] = [];
  server.use(
    http.get("/api/v1/me/sign-in-providers", () => HttpResponse.json(listing)),
    http.post("/api/v1/me/sign-in-providers/:id/connect", ({ request }) => {
      sent.push(new URL(request.url).pathname);
      return HttpResponse.json({ ticket: "ticket-1" });
    }),
    http.post("/api/v1/me/sign-in-providers/:id/disconnect", ({ request }) => {
      sent.push(new URL(request.url).pathname);
      return disconnect;
    })
  );
  return sent;
};

const linkedOkta: SignInProvidersRead = {
  linked: [{ id: 7, provider: okta, last_used_at: null }],
  available: [okta, google],
};

describe("SignInProvidersSection", () => {
  beforeEach(() => vi.clearAllMocks());

  it("lists what is linked, and offers Connect only for the rest", async () => {
    serve(linkedOkta);
    renderWithProviders(<SignInProvidersSection />);

    expect(await screen.findByText("Okta")).toBeInTheDocument();
    expect(screen.getByText("Not used yet.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Disconnect Okta" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Connect Google" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Connect Okta" })).toBeNull();
  });

  it("takes the server's ticket to the provider's sign-in", async () => {
    const user = userEvent.setup();
    const sent = serve(linkedOkta);
    renderWithProviders(<SignInProvidersSection />);

    await user.click(await screen.findByRole("button", { name: "Connect Google" }));

    await waitFor(() =>
      expect(mocks.providerSignIn).toHaveBeenCalledWith(google.login_url, { link: "ticket-1" })
    );
    expect(sent).toEqual(["/api/v1/me/sign-in-providers/2/connect"]);
  });

  it("confirms a disconnect, and says so when it is the only way in", async () => {
    const user = userEvent.setup();
    const sent = serve(
      linkedOkta,
      HttpResponse.json({ detail: "OIDC_IDENTITY_IS_LAST_METHOD" }, { status: 409 })
    );
    renderWithProviders(<SignInProvidersSection />);

    await user.click(await screen.findByRole("button", { name: "Disconnect Okta" }));
    expect(sent).toEqual([]);
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Disconnect" }));

    await waitFor(() => expect(sent).toEqual(["/api/v1/me/sign-in-providers/7/disconnect"]));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(expect.stringMatching(/only way into this account/))
    );
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("stays off the page where there is nothing to show", async () => {
    serve({ linked: [], available: [] });
    const { container } = renderWithProviders(<SignInProvidersSection />);

    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});
