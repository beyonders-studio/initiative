/**
 * Where a person lands when a connection's vendor flow ends: one word in the
 * address, one sentence on the page, or the accounts to pick from.
 */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";

import { ConnectedPage } from "./ConnectedPage";

describe("ConnectedPage", () => {
  it.each([
    [
      "sign_in_required",
      "Finish connecting in the browser where you're signed in to Initiative, as the person who started it.",
    ],
    [
      "app_only",
      "This connection was started in the Initiative app, so only the app can finish it. Connect again from the app.",
    ],
    // An ending it does not know reads as expired, as does a list it was not
    // given.
    ["whatever", "That link has expired"],
    ["choose", "That link has expired"],
  ])("says what the %s ending means", async (outcome, text) => {
    renderPage(ConnectedPage, { routerSearch: { outcome } });
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it("lists the accounts to pick from, and connects the one picked", async () => {
    const picks: unknown[] = [];
    server.use(
      http.get("*/plugin-connections/choices", ({ request }) =>
        HttpResponse.json({
          outcome: "choose",
          choice: new URL(request.url).searchParams.get("choice"),
          labels: ["other", "acme"],
          connect_url: null,
        })
      ),
      http.post("*/plugin-connections/choose", async ({ request }) => {
        picks.push(await request.json());
        return HttpResponse.json({
          outcome: "connected",
          choice: null,
          labels: [],
          connect_url: null,
        });
      })
    );
    renderPage(ConnectedPage, { routerSearch: { outcome: "choose", choice: "sealed" } });

    await userEvent.click(await screen.findByRole("button", { name: "acme" }));

    expect(await screen.findByText("Connected")).toBeInTheDocument();
    expect(picks).toEqual([{ choice: "sealed", position: 1 }]);
  });
});
