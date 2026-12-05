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

const widgets = [
  { id: "top", grid: { x: 0, y: 0, w: 12, h: 4 }, folded: true },
  { id: "below", grid: { x: 0, y: 4, w: 12, h: 2 }, folded: false },
];

/** Where the widget under the folded one is drawn. */
const placeOfBelow = (arranging: boolean) => {
  const { unmount } = render(
    <WidgetCanvas
      widgets={widgets}
      arranging={arranging}
      minimum={() => ({ minW: 1, minH: 1 })}
      folded={(widget) => widget.folded}
      onArrange={vi.fn()}
      renderWidget={(widget) => <span>{widget.id}</span>}
    />
  );
  const place = screen.getByText("below").parentElement?.style.transform;
  unmount();
  return place;
};

describe("WidgetCanvas", () => {
  it("closes the space under a folded widget, and shows it at full size while arranging", () => {
    // One row and its gap is 72px.
    expect(placeOfBelow(false)).toContain("72px");
    expect(placeOfBelow(true)).toContain("288px");
  });
});
