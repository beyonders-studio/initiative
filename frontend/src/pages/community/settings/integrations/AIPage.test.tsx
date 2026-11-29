import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { buildCommunity } from "@/__tests__/factories";
import { renderWithProviders } from "@/__tests__/helpers/render";
import type { CommunityAuthSettingsRead } from "@/api/generated/initiativeAPI.schemas";
import type { CommunityEntry } from "@/hooks/useCommunities";

import { AIPage } from "./AIPage";

// What the server says about this community. Flipped per test.
let closedSurfaces: string[] = [];
let settings: Partial<CommunityAuthSettingsRead> = {};
const save = vi.fn();

// Partial: the render helper reaches for ``CommunityContext`` from this module.
vi.mock(import("@/hooks/useCommunities"), async (importOriginal) => ({
  ...(await importOriginal()),
  useCommunities: () => {
    const activeCommunity: CommunityEntry = buildCommunity({
      id: 4,
      role: "superadmin",
      closed_surfaces: closedSurfaces,
    });
    return {
      communities: [activeCommunity],
      activeCommunity,
      activeCommunityId: 4,
      activeCommunityReadOnly: false,
      loading: false,
      error: null,
      refreshCommunities: vi.fn(),
      switchCommunity: vi.fn(),
      syncCommunityFromUrl: vi.fn(),
      createCommunity: vi.fn(),
      updateCommunityInState: vi.fn(),
      reorderCommunities: vi.fn(),
      canCreateCommunities: false,
    };
  },
}));

vi.mock("@/hooks/useCommunityAuthPolicy", () => ({
  useCommunityAuthSettings: () => ({ data: settings, isLoading: false, isError: false }),
  useUpdateCommunityAuthSettings: () => ({ mutate: save, isPending: false }),
}));

vi.mock("@/hooks/useAISettings", () => {
  const idle = () => ({ mutate: vi.fn(), mutateAsync: vi.fn(), isPending: false });
  return {
    useCommunityConnections: () => ({ data: [], isLoading: false, isError: false }),
    useCreateCommunityConnection: idle,
    useUpdateCommunityConnection: idle,
    useDeleteCommunityConnection: idle,
    useTestCommunityConnection: idle,
    useFetchCommunityConnectionModels: idle,
  };
});

const offered = (patch: Partial<CommunityAuthSettingsRead> = {}) => {
  settings = {
    auth_options: [],
    allow_ai: true,
    ai_offered_by_platform: true,
    use_platform_ai: true,
    set_by_deployment: [],
    ...patch,
  };
};

describe("the seat's AI page", () => {
  beforeEach(() => {
    closedSurfaces = ["ai_connections"];
    save.mockReset();
    offered();
  });

  it("turns the platform's AI off for the community", async () => {
    renderWithProviders(<AIPage />);

    const toggle = await screen.findByRole("switch", { name: "Use the platform's AI" });
    expect(toggle).toBeChecked();
    expect(screen.queryByRole("button", { name: /add connection/i })).toBeNull();

    await userEvent.click(toggle);
    expect(save).toHaveBeenCalledWith({ use_platform_ai: false }, expect.anything());
  });

  it("shows the community's own connections without the switch while only they are offered", async () => {
    closedSurfaces = ["platform_ai"];
    renderWithProviders(<AIPage />);

    expect(await screen.findByRole("button", { name: /add connection/i })).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Use the platform's AI" })).toBeNull();
  });

  it("shows the server's answer where it set the switch for the community", async () => {
    offered({ use_platform_ai: false, set_by_deployment: ["use_platform_ai"] });
    renderWithProviders(<AIPage />);

    expect(await screen.findByText("Set by your server")).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Use the platform's AI" })).toBeNull();
  });

  it("says AI isn't offered when the server offers neither", async () => {
    offered({ ai_offered_by_platform: false });
    renderWithProviders(<AIPage />);

    expect(
      await screen.findByText("Whoever runs this server hasn't offered AI to this community.")
    ).toBeInTheDocument();
  });
});
