/**
 * The invite page's ways in for somebody signed out: the deployment's
 * providers and the inviting community's own, each once, each carrying the
 * invite so the sign-in can make the account it is for.
 */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import type { LoginProviderEntry } from "@/api/generated/initiativeAPI.schemas";

const mocks = vi.hoisted(() => ({ providerSignIn: vi.fn() }));

vi.mock("@/hooks/useProviderSignIn", () => ({
  useProviderSignIn: () => mocks.providerSignIn,
}));

import { InvitePage } from "./InvitePage";

const provider = (id: number, display_name: string): LoginProviderEntry => ({
  id,
  slug: display_name.toLowerCase(),
  display_name,
  kind: "oidc",
  login_url: `/api/v1/auth/${display_name.toLowerCase()}/login`,
  icon: null,
  button_style: null,
});

describe("InvitePage", () => {
  it("offers each provider once, signed out, and carries the invite through it", async () => {
    const user = userEvent.setup();
    server.use(
      http.get("/api/v1/communities/invite/:code", () =>
        HttpResponse.json({
          code: "abc123",
          community_id: 4,
          community_name: "Riverside",
          is_valid: true,
          reason: null,
          expires_at: null,
          max_uses: null,
          uses: null,
          guest_days: null,
        })
      ),
      http.get("/api/v1/auth/providers", () =>
        HttpResponse.json({ providers: [provider(1, "Okta")], community_name: null })
      ),
      http.get("/api/v1/auth/c/4/providers", () =>
        HttpResponse.json({
          providers: [provider(1, "Okta"), provider(2, "Corp")],
          community_name: "Riverside",
        })
      )
    );

    renderPage(InvitePage, {
      initialRoute: "/invite/$code",
      routeParams: { code: "abc123" },
      auth: { user: null },
    });

    await user.click(await screen.findByRole("button", { name: /continue with corp/i }));
    expect(screen.getAllByRole("button", { name: /continue with okta/i })).toHaveLength(1);
    await waitFor(() =>
      expect(mocks.providerSignIn).toHaveBeenCalledWith("/api/v1/auth/corp/login", {
        next: "/invite/abc123",
        invite: "abc123",
      })
    );
  });
});
