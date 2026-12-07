/**
 * The pill a phone navigates by.
 *
 * My Messages is the one destination here that can be waiting on you, so what
 * is worth asserting is that the count reaches somebody who cannot see a badge:
 * an `aria-label` wins over whatever is inside the button, so a number rendered
 * beside the icon is a number only some people get.
 */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { SidebarProvider } from "@/components/sidebar/sidebar";

const mocks = vi.hoisted(() => ({
  waiting: vi.fn(),
  mobile: vi.fn(),
  notifications: vi.fn(),
  globalCreate: vi.fn(),
  staticData: vi.fn(),
}));

// The route's declared flags, as the shell's matches carry them: a plug-in's
// route says so in its `staticData`, which the test router has no way to set.
vi.mock("@tanstack/react-router", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-router")>()),
  useMatches: ({ select }: { select: (matches: { staticData: object }[]) => unknown }) =>
    select([{ staticData: mocks.staticData() }]),
}));

vi.mock("@/hooks/useMyMessages", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useMessagesWaiting: () => mocks.waiting(),
}));
vi.mock("@/ui/lib/useWidthClass", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/ui/lib/useWidthClass")>()),
  useWidthClass: () => (mocks.mobile() ? "base" : "lg"),
}));
vi.mock("@/hooks/useNotifications", () => ({ useNotifications: () => mocks.notifications() }));
// Whether the create button is drawn at all is a permissions question with its
// own tests; here it is only the thing the messages button sits beside.
vi.mock("@/hooks/useInitiativeAccess", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useGlobalCreateAccess: () => mocks.globalCreate(),
}));

import { BottomNav } from "./BottomNav";

const setup = (initialRoute = "/") =>
  renderPage(
    () => (
      <SidebarProvider>
        <BottomNav />
      </SidebarProvider>
    ),
    { initialRoute }
  );

beforeEach(() => {
  vi.clearAllMocks();
  mocks.waiting.mockReturnValue(0);
  mocks.mobile.mockReturnValue(true);
  mocks.notifications.mockReturnValue({ data: { unread_count: 0 } });
  mocks.globalCreate.mockReturnValue({ tool: true, task: true });
  mocks.staticData.mockReturnValue({});
});

describe("the bottom bar", () => {
  it("goes to My Messages, carrying no mark when nothing is waiting", async () => {
    const { router } = setup();

    const messages = await screen.findByRole("button", { name: "My Messages" });
    expect(messages).toHaveTextContent("");
    await userEvent.click(messages);

    expect(router.state.location.pathname).toBe("/messages");
  });

  it("says how much is waiting, in the name rather than only the badge", async () => {
    mocks.waiting.mockReturnValue(3);
    setup();

    expect(
      await screen.findByRole("button", { name: /My Messages, 3 waiting/ })
    ).toBeInTheDocument();
  });

  it("stands beside the create button where the pill is not drawn", async () => {
    // The pill is the phone's navigation. A wide screen does without it, but
    // not without the one destination that can be waiting on you -- so this
    // moves out of the pill rather than disappearing with it.
    mocks.mobile.mockReturnValue(false);
    mocks.waiting.mockReturnValue(2);
    setup();

    const messages = await screen.findByRole("button", { name: /My Messages, 2 waiting/ });
    expect(screen.queryByRole("button", { name: "Open menu" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Home" })).toBeNull();

    // To the left of it: the quieter of the two, so the primary action stays
    // where it has always been.
    const create = screen.getByRole("button", { name: "Create" });
    expect(
      messages.compareDocumentPosition(create) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  });

  it.each([true, false])("leaves itself out on My Messages (phone: %s)", async (mobile) => {
    mocks.mobile.mockReturnValue(mobile);
    setup("/messages");

    await screen.findByRole("button", { name: "Create" });
    expect(screen.queryByRole("button", { name: /My Messages/ })).toBeNull();
  });

  it.each([true, false])(
    "keeps the floating buttons off a plug-in's frame (phone: %s)",
    async (mobile) => {
      mocks.mobile.mockReturnValue(mobile);
      mocks.staticData.mockReturnValue({ fullBleed: true, hideFloatingActions: true });
      setup();

      // On a phone the pill stays: it is the way back out of the page.
      if (mobile) {
        await screen.findByRole("button", { name: "Open menu" });
      } else {
        expect(screen.queryByRole("button", { name: "Open menu" })).toBeNull();
        expect(screen.queryByRole("button", { name: /My Messages/ })).toBeNull();
      }
      expect(screen.queryByRole("button", { name: "Create" })).toBeNull();
    }
  );
});
