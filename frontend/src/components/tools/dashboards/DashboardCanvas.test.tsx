/**
 * Canvas behaviour that only shows up in a render.
 *
 * The load-bearing one is the read-only case: arranging a dashboard is
 * authoring, so a viewer without DAC write must get a static grid and no
 * authoring affordances at all — not a disabled-looking one that still emits
 * layout changes.
 */
import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

// jsdom measures every element at zero, which would stack the canvas and make
// most assertions below pass for the wrong reason. A desktop width is what they
// are about; the narrow test sets its own.
const canvas = vi.hoisted(() => ({ width: 1200 }));
vi.mock("react-grid-layout", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-grid-layout")>()),
  useContainerWidth: () => ({
    width: canvas.width,
    mounted: true,
    containerRef: { current: null },
    measureWidth: () => {},
  }),
}));

import { renderWithProviders } from "@/__tests__/helpers/render";
import type { WidgetCatalog } from "@/api/generated/initiativeAPI.schemas";
import {
  addWidget,
  applyLayout,
  type DashboardDefinition,
  EMPTY_DEFINITION,
  readConfig,
} from "@/lib/widgets/definition";

import { DashboardCanvas } from "./DashboardCanvas";

const catalog = {
  widgets: [
    {
      type: "stat",
      min_w: 2,
      min_h: 2,
      default_w: 3,
      default_h: 2,
      sources: ["query"],
      options: [],
    },
  ],
  presets: [],
} as unknown as WidgetCatalog;

const withStat = (): DashboardDefinition => addWidget(EMPTY_DEFINITION, catalog, "stat", "query");

const render = (
  definition: DashboardDefinition,
  canEdit: boolean,
  onLayoutChange = vi.fn(),
  isLoading = false
) => {
  const { container } = renderWithProviders(
    <DashboardCanvas
      definition={definition}
      config={readConfig({})}
      catalog={catalog}
      initiativeId={undefined}
      canEdit={canEdit}
      isLoading={isLoading}
      onLayoutChange={onLayoutChange}
    />
  );
  return Object.assign(onLayoutChange, { container });
};

/** The dot grid is a background on the canvas surface, so it is read off the
 *  style rather than found as an element. */
const surface = (container: HTMLElement) => container.querySelector("[style*='radial-gradient']");

describe("DashboardCanvas", () => {
  it.each([
    [true, "Add a widget to start showing your data."],
    [false, "Someone with edit access can add widgets to it."],
  ])("says who can fill an empty canvas (may edit: %s)", (canEdit, invitation) => {
    render(EMPTY_DEFINITION, canEdit);
    expect(screen.getByText("This dashboard has no widgets yet.")).toBeInTheDocument();
    expect(screen.getByText(invitation)).toBeInTheDocument();
  });

  it("offers no authoring affordances without write access, and never reports a layout change", () => {
    const onLayoutChange = render(withStat(), false);
    // The per-widget menu is the entry point to configure and remove; without
    // write there is nothing to open.
    expect(screen.queryByRole("button", { name: /options for/i })).toBeNull();
    expect(onLayoutChange.container.querySelector(".react-resizable-hide")).not.toBeNull();
    // Dots promise that things snap into place; without write access they don't.
    expect(surface(onLayoutChange.container)).toBeNull();
    // A static canvas must never write the dashboard's row on someone else's
    // behalf, whatever the grid reports.
    expect(onLayoutChange).not.toHaveBeenCalled();
  });

  it("gives an author the widget menu, a resize handle and the grid, and does not write on open", () => {
    const onLayoutChange = render(withStat(), true);
    const { container } = onLayoutChange;
    expect(screen.getByRole("button", { name: /options for/i })).toBeInTheDocument();
    expect(container.querySelector(".react-resizable-handle")).not.toBeNull();
    expect(container.querySelector(".react-resizable-hide")).toBeNull();
    expect(surface(container)).not.toBeNull();
    // Pinned as an end-to-end guarantee rather than a test of one guard: today
    // the grid does not report a change on mount at this width, and the
    // definition comparison in the handler covers the widths where it does.
    // Either way, viewing a dashboard must never bump its updated_at.
    expect(onLayoutChange).not.toHaveBeenCalled();
  });

  it("shows the wait inside the canvas, not in place of it", () => {
    // The page around the canvas is already correct while the row loads;
    // swapping the whole page for a spinner is what made an ordinary load look
    // like a reload.
    const onLayoutChange = render(withStat(), true, vi.fn(), true);
    expect(screen.getByText("Loading…")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /options for/i })).toBeNull();
    expect(onLayoutChange).not.toHaveBeenCalled();
  });

  it("stacks a narrow canvas in reading order, each widget at the height it was placed at", () => {
    canvas.width = 600;
    try {
      const stat = withStat().widgets[0];
      const placed = (title: string, grid: DashboardDefinition["widgets"][number]["grid"]) => ({
        ...stat,
        id: title,
        title,
        grid,
      });
      // Three across the top and one under them, listed out of order.
      const { container } = render(
        {
          ...withStat(),
          widgets: [
            placed("Opened and closed", { x: 0, y: 3, w: 12, h: 4 }),
            placed("Open issues", { x: 0, y: 0, w: 3, h: 3 }),
            placed("Review queue", { x: 3, y: 0, w: 6, h: 3 }),
            placed("Alerts", { x: 9, y: 0, w: 3, h: 3 }),
          ],
        },
        true
      );
      const items = screen.getAllByRole("listitem");
      expect(items.map((item) => within(item).getByRole("heading").textContent)).toEqual([
        "Open issues",
        "Review queue",
        "Alerts",
        "Opened and closed",
      ]);
      // Rows of 56px with 16px between them.
      expect(items[0]).toHaveStyle({ height: "200px" });
      expect(items[3]).toHaveStyle({ height: "272px" });
      expect(container.querySelector(".react-grid-layout")).toBeNull();
      expect(surface(container)).toBeNull();
    } finally {
      canvas.width = 1200;
    }
  });

  it("stops a resize at each widget's catalog size floor", () => {
    // A Gantt squeezed to two columns is unreadable, so a resize lands on the
    // floor rather than being refused. The grid enforces it live from each
    // item's minW/minH; this pins the value that gets saved.
    const shrunk = applyLayout(withStat(), catalog, [{ i: "w1", x: 0, y: 0, w: 1, h: 1 }]);
    expect(shrunk.widgets[0].grid).toMatchObject({ w: 2, h: 2 });
  });
});
