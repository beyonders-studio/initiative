/**
 * What the callback says when a sign-in came back as a code.
 *
 * The backend redirects here with a machine-readable code in the query string.
 * The page used to print whatever it was handed, so a person met
 * `OIDC_ACCOUNT_INACTIVE` rather than a sentence. It reads the code through the
 * error messages now, and falls back to the code only where no sentence exists.
 */
import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { PROVIDER_PROOF_CHANNEL } from "@/api/client";
import { toast } from "@/lib/mascotToast";
import { beginNativeSignIn } from "@/lib/nativeSignIn";
import { PROVIDER_PROOF_RETURN } from "@/lib/returnPath";

vi.mock("@/lib/mascotToast", () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

import { OidcCallbackPage } from "./OidcCallbackPage";

const renderWithError = (error: string) =>
  renderPage(OidcCallbackPage, { initialRoute: "/oidc/callback", routerSearch: { error } });

describe("OidcCallbackPage", () => {
  it("says what a code it has a sentence for means", async () => {
    renderWithError("OIDC_ACCOUNT_INACTIVE");

    await waitFor(() => {
      expect(screen.getByText(/deactivated/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/OIDC_ACCOUNT_INACTIVE/)).not.toBeInTheDocument();
  });

  it("falls back to the code itself when there is no sentence for it", async () => {
    renderWithError("SOMETHING_NOBODY_WROTE_A_MESSAGE_FOR");

    await waitFor(() => {
      expect(screen.getByText(/SOMETHING_NOBODY_WROTE_A_MESSAGE_FOR/)).toBeInTheDocument();
    });
  });

  it("reports a proof made in a window of its own to the page that asked, rather than signing in", async () => {
    const close = vi.spyOn(window, "close").mockImplementation(() => {});
    const completeOidcLogin = vi.fn();
    const channel = new BroadcastChannel(PROVIDER_PROOF_CHANNEL);
    const reported = new Promise((resolve) => {
      channel.onmessage = (event) => resolve(event.data);
    });

    renderPage(OidcCallbackPage, {
      initialRoute: "/oidc/callback",
      routerSearch: { next: PROVIDER_PROOF_RETURN },
      auth: { completeOidcLogin },
    });

    await expect(reported).resolves.toEqual({ proved: true });
    await waitFor(() => {
      expect(close).toHaveBeenCalled();
    });
    expect(completeOidcLogin).not.toHaveBeenCalled();
    channel.close();
    close.mockRestore();
  });

  describe("a provider connected from My Settings", () => {
    /** Answers the link, recording what it was sent. */
    const serveLink = () => {
      const sent: unknown[] = [];
      server.use(
        http.post("/api/v1/me/sign-in-providers/link", async ({ request }) => {
          sent.push(await request.json());
          return HttpResponse.json({ linked: [], available: [] });
        })
      );
      return sent;
    };

    it("redeems the code with the verifier this browser kept, and goes back to Security", async () => {
      const sent = serveLink();
      const completeOidcLogin = vi.fn();
      await beginNativeSignIn("http://localhost", null, { link: true });

      const { router } = renderPage(OidcCallbackPage, {
        initialRoute: "/oidc/callback",
        routerSearch: { link_code: "link-1" },
        auth: { completeOidcLogin },
      });

      await waitFor(() => expect(router.state.location.pathname).toBe("/profile/security"));
      expect(sent).toEqual([
        { code: "link-1", code_verifier: expect.stringMatching(/^[A-Za-z0-9_-]{43}$/) },
      ]);
      expect(toast.success).toHaveBeenCalled();
      // A Connect makes no session.
      expect(completeOidcLogin).not.toHaveBeenCalled();
    });

    it("redeems nothing this browser did not begin", async () => {
      const sent = serveLink();

      const { router } = renderPage(OidcCallbackPage, {
        initialRoute: "/oidc/callback",
        routerSearch: { link_code: "link-1" },
      });

      await waitFor(() => expect(router.state.location.pathname).toBe("/profile/security"));
      expect(sent).toEqual([]);
      expect(toast.error).toHaveBeenCalled();
    });
  });
});
