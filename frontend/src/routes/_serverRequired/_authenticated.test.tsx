import { Capacitor } from "@capacitor/core";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, describe, expect, it, vi } from "vitest";

import { buildCommunity, buildTask } from "@/__tests__/factories";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { keepViewPreferences } from "@/__tests__/helpers/viewPreferences";
import { homeViewKey, MAIN_VIEW_ID } from "@/lib/home/views";
import { closePopOut, popOut } from "@/lib/homePopOuts";

import { Route } from "./_authenticated";

// The route's own component, loaded the way the route loads it.
const AuthenticatedLayout = Route.options.component as React.ComponentType & {
  preload?: () => Promise<unknown>;
};
beforeAll(async () => {
  await AuthenticatedLayout.preload?.();
});

// The layout is mounted directly, as `$communityId.test.tsx` mounts its own:
// what is under test is which screen it picks for a given community list, so
// the app-wide side effects it starts are stubbed out, and so is the start
// flow, which only has to be recognisable.
vi.mock("@/components/start/StartFlow", () => ({
  StartFlow: () => <div data-testid="start-flow" />,
}));
vi.mock("@/hooks/useFinishPendingStart", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useFinishPendingStart")>()),
  useFinishPendingStart: () => undefined,
}));
vi.mock("@/hooks/useVersionCheck", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useVersionCheck")>()),
  useVersionCheck: () => ({ updateAvailable: { show: false, version: "" }, closeDialog: vi.fn() }),
}));
vi.mock("@/hooks/useRealtimeUpdates", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useRealtimeUpdates")>()),
  useRealtimeUpdates: () => undefined,
}));
vi.mock("@/hooks/useNotificationStream", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useNotificationStream")>()),
  useNotificationStream: () => undefined,
}));
vi.mock("@/hooks/usePushNotifications", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/usePushNotifications")>()),
  usePushNotifications: () => ({
    permissionStatus: "granted",
    requestPermission: vi.fn(),
    isSupported: false,
  }),
  usePushTray: () => undefined,
}));
vi.mock("@/hooks/useDesktopApp", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useDesktopApp")>()),
  useDesktopApp: () => undefined,
}));
vi.mock("@/plugins/desktop", () => ({
  default: {
    allowPopOuts: async () => ({ pin: false }),
    pinPopOut: async () => undefined,
    showMain: async () => undefined,
    setTitleBarColors: async () => undefined,
  },
}));
vi.mock("@/hooks/useBackButton", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useBackButton")>()),
  useBackButton: () => undefined,
}));
vi.mock("@/hooks/useShareTarget", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useShareTarget")>()),
  useResumePendingShare: () => undefined,
}));
vi.mock("@/hooks/useMyMessages", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useMyMessages")>()),
  useCollectMessagesWhereRegistered: () => undefined,
}));
vi.mock("@/hooks/usePersonalItems", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/usePersonalItems")>()),
  useRecents: () => ({ data: [], isLoading: false }),
  useClearRecentView: () => ({ mutate: vi.fn() }),
  useClearRecentViews: () => ({ mutate: vi.fn() }),
}));

const deferred = <T,>() => {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
};

const show = ({
  error = null as string | null,
  communities = [] as ReturnType<typeof buildCommunity>[],
  refreshCommunities = vi.fn().mockResolvedValue([]),
} = {}) => {
  renderPage(AuthenticatedLayout, {
    communities: {
      communities,
      activeCommunityId: null,
      activeCommunity: null,
      loading: false,
      error,
      refreshCommunities,
    },
  });
  return refreshCommunities;
};

describe("signing in when the community list could not be read", () => {
  it("does not greet the account as a new one", async () => {
    show({ error: "Unable to load communities." });

    expect(await screen.findByText("Couldn't load your communities")).toBeInTheDocument();
    expect(screen.queryByTestId("start-flow")).not.toBeInTheDocument();
  });

  it("asks again on Try again, and stays put if that fails too", async () => {
    const pending = deferred<never[]>();
    const refresh = show({
      error: "Unable to load communities.",
      refreshCommunities: vi.fn().mockReturnValue(pending.promise),
    });

    const retry = await screen.findByRole("button", { name: "Try again" });
    await userEvent.click(retry);

    expect(refresh).toHaveBeenCalledTimes(1);
    expect(retry).toBeDisabled();

    // The second read failed as well: the list is still unknown, so the same
    // screen stays, ready to be asked again.
    pending.resolve([]);
    await waitFor(() => expect(retry).toBeEnabled());
    expect(screen.getByText("Couldn't load your communities")).toBeInTheDocument();
    expect(screen.queryByTestId("start-flow")).not.toBeInTheDocument();
  });
});

describe("signing in with no communities", () => {
  it("shows the start flow when the server said there are none", async () => {
    show();

    expect(await screen.findByTestId("start-flow")).toBeInTheDocument();
    expect(screen.queryByText("Couldn't load your communities")).not.toBeInTheDocument();
  });
});

describe("a Home widget popped out of the desktop app", () => {
  it("draws My tasks, whose dates carry tooltips, in its own window", async () => {
    vi.spyOn(Capacitor, "getPlatform").mockReturnValue("electron");
    // The window it opens: a frame's document, with a window of its own.
    const frame = document.createElement("iframe");
    document.body.appendChild(frame);
    const page = frame.contentDocument as Document;
    vi.spyOn(window, "open").mockReturnValue({
      document: page,
      addEventListener: () => undefined,
      close: () => undefined,
    } as unknown as Window);
    const task = buildTask({ title: "Order more tea", due_date: "2026-12-05T00:00:00Z" });
    server.use(
      http.get("/api/v1/me/tasks", () =>
        HttpResponse.json({
          items: [task],
          total_count: 1,
          page: 1,
          page_size: 20,
          has_next: false,
        })
      )
    );
    keepViewPreferences()[homeViewKey(MAIN_VIEW_ID)] = {
      version: 1,
      widgets: [{ id: "tasks", type: "tasks", grid: { x: 0, y: 0, w: 4, h: 4 } }],
    };
    popOut(MAIN_VIEW_ID, "tasks");
    show({ communities: [buildCommunity()] });

    expect(await within(page.body).findByText("Order more tea")).toBeInTheDocument();
    act(() => closePopOut(MAIN_VIEW_ID, "tasks"));
    frame.remove();
  });
});
