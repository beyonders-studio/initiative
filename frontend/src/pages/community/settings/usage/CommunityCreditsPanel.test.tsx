import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/__tests__/helpers/render";
import type { CommunityCreditsRead } from "@/api/generated/initiativeAPI.schemas";

const state = vi.hoisted(() => ({
  data: undefined as CommunityCreditsRead | undefined,
  isError: false,
}));

vi.mock("@/api/generated/credits/credits", () => ({
  useReadCredits: () => ({ data: state.data, isError: state.isError }),
}));

import { CommunityCreditsPanel } from "./CommunityCreditsPanel";

const pool = (over: Partial<CommunityCreditsRead> = {}): CommunityCreditsRead => ({
  metered: true,
  allowance: 200,
  used: 50.5,
  extras_left: 29.5,
  remaining: 179,
  spenders: [
    { spender: "platform", name: null, credits: 40 },
    { spender: "LISTING0000001", name: "Tracker", credits: 1 },
    { spender: "LISTING0000002", name: null, credits: 9.5 },
  ],
  ...over,
});

describe("CommunityCreditsPanel", () => {
  beforeEach(() => {
    state.data = pool();
    state.isError = false;
  });

  it("draws the month against the allowance, the extras and each spender", () => {
    renderWithProviders(<CommunityCreditsPanel />);
    expect(screen.getByText("Credits")).toBeInTheDocument();
    expect(screen.getByText("50.5 of 200")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toBeInTheDocument();
    expect(screen.getByText("29.5 left")).toBeInTheDocument();
    expect(screen.getByText("AI")).toBeInTheDocument();
    expect(screen.getByText("40 credits")).toBeInTheDocument();
    expect(screen.getByText("Tracker")).toBeInTheDocument();
    expect(screen.getByText("1 credit")).toBeInTheDocument();
    expect(screen.getByText("A plug-in no longer listed")).toBeInTheDocument();
    expect(screen.getByText("9.5 credits")).toBeInTheDocument();
  });

  it("draws an unlimited allowance without a bar", () => {
    state.data = pool({ allowance: null, remaining: null, spenders: [] });
    renderWithProviders(<CommunityCreditsPanel />);
    expect(screen.getByText("50.5 used · Unlimited")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(screen.queryByText("Used this month by")).not.toBeInTheDocument();
  });

  it("shows nothing where there is no pool", () => {
    state.data = pool({ metered: false });
    const { container } = renderWithProviders(<CommunityCreditsPanel />);
    expect(container).toBeEmptyDOMElement();
  });

  it("says the figures are unavailable when they cannot be read", () => {
    state.data = undefined;
    state.isError = true;
    renderWithProviders(<CommunityCreditsPanel />);
    expect(screen.getByText("Unavailable right now")).toBeInTheDocument();
  });
});
