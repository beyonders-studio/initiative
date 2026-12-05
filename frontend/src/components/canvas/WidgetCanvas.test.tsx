import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

// jsdom measures every element at zero, which would stack the canvas.
vi.mock("react-grid-layout", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-grid-layout")>()),
  useContainerWidth: () => ({
    width: 1200,
    mounted: true,
    containerRef: { current: null },
    measureWidth: () => {},
  }),
}));

import { WidgetCanvas } from "./WidgetCanvas";

const onArrange = vi.fn();

/** A four-row widget, folded or not, with a widget under it. */
const canvas = (folded: boolean, arranging: boolean) => (
  <WidgetCanvas
    widgets={[
      { id: "top", grid: { x: 0, y: 0, w: 12, h: 4 }, folded },
      { id: "below", grid: { x: 0, y: 4, w: 12, h: 2 }, folded: false },
    ]}
    arranging={arranging}
    minimum={() => ({ minW: 3, minH: 3 })}
    folded={(widget) => widget.folded}
    onArrange={onArrange}
    renderWidget={(widget) => <span>{widget.id}</span>}
  />
);

const style = (id: string) => screen.getByText(id).parentElement?.style;

describe("WidgetCanvas", () => {
  it("folds a widget to one row and back, moving the one under it, and arranges nothing", () => {
    // A row is 56px and the gap under it 16px.
    const { rerender } = render(canvas(false, false));
    expect(style("below")?.transform).toContain("288px");

    rerender(canvas(true, false));
    expect(style("top")?.height).toBe("56px");
    expect(style("below")?.transform).toContain("72px");

    // Arranging, it shows at the size it is being given.
    rerender(canvas(true, true));
    expect(style("top")?.height).toBe("272px");
    expect(style("below")?.transform).toContain("288px");

    rerender(canvas(true, false));
    expect(style("below")?.transform).toContain("72px");

    rerender(canvas(false, false));
    expect(style("top")?.height).toBe("272px");
    expect(style("below")?.transform).toContain("288px");
    expect(onArrange).not.toHaveBeenCalled();
  });
});
