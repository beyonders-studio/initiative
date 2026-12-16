import { QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { server } from "@/__tests__/helpers/msw-server";
import { createTestQueryClient } from "@/__tests__/helpers/render";
import { removeItem } from "@/lib/storage";

import { EventThemeProvider, useEventTheme } from "./useEventTheme";

const renderEventTheme = () => {
  const client = createTestQueryClient();
  const rendered = renderHook(() => useEventTheme(), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>
        <EventThemeProvider>{children}</EventThemeProvider>
      </QueryClientProvider>
    ),
  });
  return { client, ...rendered };
};

const onDate = (iso: string) => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(iso));
};

afterEach(() => {
  vi.useRealTimers();
  delete document.documentElement.dataset.eventTheme;
  removeItem("initiative-event-themes");
});

describe("useEventTheme", () => {
  it.each([
    ["2026-06-15T12:00:00", "pride"],
    ["2026-12-01T12:00:00", "christmas"],
    ["2026-12-25T12:00:00", "christmas"],
    ["2026-12-26T12:00:00", "newYear"],
    ["2027-01-01T12:00:00", "newYear"],
    ["2027-01-02T12:00:00", null],
    ["2026-03-15T12:00:00", null],
  ])("on %s shows %s", async (iso, expected) => {
    onDate(iso);

    const { result } = renderEventTheme();

    await waitFor(() => expect(result.current.allowed).toBe(true));
    expect(result.current.active?.id ?? null).toBe(expected);
    expect(document.documentElement.dataset.eventTheme).toBe(expected ?? undefined);
  });

  it("turning it off hides the running event, and stays off across mounts", async () => {
    onDate("2026-06-15T12:00:00");
    const { result, unmount } = renderEventTheme();

    await waitFor(() => expect(result.current.active?.id).toBe("pride"));
    act(() => result.current.setAllowed(false));
    expect(result.current.active).toBeNull();
    expect(document.documentElement.dataset.eventTheme).toBeUndefined();
    unmount();

    const { result: remounted } = renderEventTheme();
    expect(remounted.current.allowed).toBe(false);
    expect(remounted.current.active).toBeNull();
  });

  it("stays off on the demo until the device turns it on", async () => {
    onDate("2026-12-01T12:00:00");
    server.use(
      http.get("/api/v1/auth/bootstrap", () =>
        HttpResponse.json({ has_users: true, public_registration_enabled: true, demo: true })
      )
    );
    const { client, result } = renderEventTheme();

    await waitFor(() =>
      expect(client.getQueryState(["/api/v1/auth/bootstrap"])?.status).toBe("success")
    );
    expect(result.current.allowed).toBe(false);
    expect(document.documentElement.dataset.eventTheme).toBeUndefined();

    act(() => result.current.setAllowed(true));
    expect(result.current.active?.id).toBe("christmas");
  });

  it("falls back to no event without a provider", () => {
    const { result } = renderHook(() => useEventTheme());
    expect(result.current.active).toBeNull();
    expect(() => result.current.setAllowed(false)).not.toThrow();
  });
});
