/**
 * The desktop app's title bar. It draws only where the window leaves the page a
 * title bar to draw, so each test lends the navigator a window controls overlay,
 * and the window the Navigation API that Chromium, the only place it draws, has.
 */
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";

import { DesktopTitleBar } from "./DesktopTitleBar";

vi.mock("@/plugins/desktop", () => ({
  default: { setTitleBarColors: vi.fn().mockResolvedValue(undefined) },
}));

const lendOverlay = () => {
  const overlay = Object.assign(new EventTarget(), {
    visible: true,
    getTitlebarAreaRect: () => new DOMRect(0, 0, 800, 32),
  });
  Object.defineProperty(navigator, "windowControlsOverlay", {
    value: overlay,
    configurable: true,
  });
};

const windowNavigation = Object.assign(new EventTarget(), {
  canGoBack: false,
  canGoForward: false,
});

describe("DesktopTitleBar", () => {
  beforeEach(() => {
    lendOverlay();
    Object.assign(windowNavigation, { canGoBack: false, canGoForward: false });
    vi.stubGlobal("navigation", windowNavigation);
  });
  afterEach(() => {
    Reflect.deleteProperty(navigator, "windowControlsOverlay");
  });

  it("goes back and forward only while there is a page that way", async () => {
    const user = userEvent.setup();
    windowNavigation.canGoBack = true;
    const { router } = renderPage(DesktopTitleBar, { initialRoute: "/" });
    act(() => router.history.push("/?page=2"));

    const back = await screen.findByRole("button", { name: "Back" });
    const forward = screen.getByRole("button", { name: "Forward" });
    expect(forward).toBeDisabled();
    await user.click(back);
    await waitFor(() => expect(router.state.location.href).toBe("/"));

    act(() => {
      Object.assign(windowNavigation, { canGoBack: false, canGoForward: true });
      windowNavigation.dispatchEvent(new Event("currententrychange"));
    });

    expect(back).toBeDisabled();
    await user.click(forward);
    await waitFor(() => expect(router.state.location.href).toBe("/?page=2"));
  });

  it("copies the page's address on the server the app is signed in to", async () => {
    const user = userEvent.setup();
    renderPage(DesktopTitleBar, {
      initialRoute: "/c/$communityId/projects",
      routeParams: { communityId: "7" },
      routerSearch: { view: "board" },
      server: { getServerOrigin: () => "https://initiative.example.com" },
    });

    await user.click(await screen.findByRole("button", { name: "Copy link to this page" }));

    await waitFor(async () =>
      expect(await navigator.clipboard.readText()).toBe(
        "https://initiative.example.com/c/7/projects?view=board"
      )
    );
  });
});
