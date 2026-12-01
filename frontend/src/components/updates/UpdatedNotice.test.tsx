import { render } from "@testing-library/react";
import { StrictMode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { getItem, removeItem, setItem } from "@/lib/storage";

import { takeVersionChange, UpdatedNotice } from "./UpdatedNotice";

type Shown = { message: string; options: { id?: string; duration?: number } };

const toasts = vi.hoisted(() => ({ shown: [] as Shown[], dismiss: vi.fn() }));
vi.mock("@/lib/mascotToast", () => ({
  toast: {
    success: (message: string, options: Shown["options"]) =>
      toasts.shown.push({ message, options }),
    dismiss: toasts.dismiss,
  },
}));
vi.mock("@/hooks/useLatestVersion", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useLatestVersion")>()),
  useLatestVersion: () => ({ data: undefined, isLoading: false }),
}));
vi.mock("./VersionDialog", () => ({ VersionDialog: () => null }));

const KEY = "initiative-last-run-version";

describe("takeVersionChange", () => {
  beforeEach(() => removeItem(KEY));

  it("says nothing on a first run, and remembers the version", () => {
    expect(takeVersionChange("1.0.0")).toBe(false);
    expect(getItem(KEY)).toBe("1.0.0");
  });

  it("says so once after moving to a newer version", () => {
    takeVersionChange("1.0.0");
    expect(takeVersionChange("1.1.0")).toBe(true);
    expect(takeVersionChange("1.1.0")).toBe(false);
  });

  it("says nothing after moving back to an older version", () => {
    takeVersionChange("1.1.0");
    expect(takeVersionChange("1.0.0")).toBe(false);
    expect(getItem(KEY)).toBe("1.0.0");
  });
});

describe("UpdatedNotice", () => {
  beforeEach(() => {
    toasts.shown = [];
    toasts.dismiss.mockClear();
    setItem(KEY, "0.0.0-a");
  });

  it("stays until closed, and goes when the notice unmounts", () => {
    const { unmount } = render(<UpdatedNotice />);
    expect(toasts.shown).toHaveLength(1);
    const { id, duration } = toasts.shown[0].options;
    expect(duration).toBe(Number.POSITIVE_INFINITY);
    unmount();
    expect(toasts.dismiss).toHaveBeenCalledWith(id);
  });

  it("still shows after a strict-mode remount", () => {
    render(
      <StrictMode>
        <UpdatedNotice />
      </StrictMode>
    );
    expect(toasts.shown.length).toBeGreaterThan(0);
    expect(toasts.dismiss.mock.calls.length).toBeLessThan(toasts.shown.length);
  });
});
