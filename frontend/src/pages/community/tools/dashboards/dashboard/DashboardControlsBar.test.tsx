/**
 * The Date range's comparison follows what the server answered: dates that
 * reach past today are set beside nothing, so the bar says so in place of the
 * comparison picker, and the picker is back for dates that don't.
 */
import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/__tests__/helpers/render";
import type { DashboardControlsRead, DashboardRead } from "@/api/generated/initiativeAPI.schemas";

const answered = vi.hoisted(() => ({ current: null as DashboardControlsRead | null }));

vi.mock("@tanstack/react-router", async (actual) => ({
  ...(await actual<typeof import("@tanstack/react-router")>()),
  useNavigate: () => vi.fn(),
}));

vi.mock("@/hooks/useSqlQuery", () => ({
  useCanvasData: () => ({ data: answered.current, isPlaceholderData: false, isFetching: false }),
}));

import { DashboardControlsBar } from "./DashboardControlsBar";

const mount = () =>
  renderWithProviders(
    <DashboardControlsBar
      dashboard={{ id: 3, initiative_id: 1, view_mode: "individual" } as DashboardRead}
      controls={[
        { id: "c1", type: "date_range", options: { range: "next-30-days", compare: "none" } },
      ]}
      picks={{}}
      canEdit={false}
      onSettings={() => {}}
    />
  );

describe("the Date range's comparison", () => {
  it("says the dates aren't compared when they reach past today", () => {
    answered.current = {
      range: "next-30-days",
      first: "2026-12-07",
      last: "2027-01-06",
      compare: "none",
      comparable: false,
    };
    mount();

    expect(screen.getByText(/not compared: these dates reach past today/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/compare with/i)).not.toBeInTheDocument();
  });

  it("offers the comparison again for dates that don't", () => {
    answered.current = {
      range: "last-30-days",
      first: "2026-11-07",
      last: "2026-12-07",
      compare: "previous-period",
      compare_first: "2026-10-08",
      compare_last: "2026-11-06",
      comparable: true,
    };
    mount();

    expect(screen.getByLabelText(/compare with/i)).toBeInTheDocument();
    expect(screen.queryByText(/not compared/i)).not.toBeInTheDocument();
  });
});
