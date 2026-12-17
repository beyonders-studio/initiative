import { App } from "@capacitor/app";
import { Capacitor } from "@capacitor/core";
import { act, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/__tests__/helpers/render";

import { LocalNetworkNotice } from "./LocalNetworkDialog";

const localNetwork = vi.hoisted(() => vi.fn());

vi.mock("@/plugins/appEnvironment", () => ({ default: { localNetwork } }));

const open = (answers: boolean) => {
  const testServerConnection = vi.fn().mockResolvedValue({ valid: answers });
  renderWithProviders(<LocalNetworkNotice />, {
    server: {
      isNativePlatform: true,
      serverUrl: "https://home.example.com/api/v1",
      testServerConnection,
    },
  });
  return testServerConnection;
};

describe("LocalNetworkNotice", () => {
  beforeEach(() => {
    vi.spyOn(Capacitor, "getPlatform").mockReturnValue("android");
    localNetwork.mockReset().mockResolvedValue({ blocked: true });
  });

  it("stays quiet while the server answers", async () => {
    const testServerConnection = open(true);

    await waitFor(() => expect(testServerConnection).toHaveBeenCalled());
    expect(localNetwork).toHaveBeenCalledWith({ host: "home.example.com", ask: false });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("starts the app over once the network is allowed in the phone's settings", async () => {
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    const testServerConnection = open(false);
    expect(await screen.findByRole("dialog")).toBeInTheDocument();

    localNetwork.mockResolvedValue({ blocked: false });
    testServerConnection.mockResolvedValue({ valid: true });
    const calls: unknown[][] = vi.mocked(App.addListener).mock.calls;
    const resume = calls.find(([name]) => name === "resume")?.[1] as () => void;
    act(resume);

    await waitFor(() => expect(reload).toHaveBeenCalled());
    vi.unstubAllGlobals();
  });
});
