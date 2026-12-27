import { calculateZoomLevel } from "@lexical/utils";

import { useMetric } from "@/ui/host";
import { useLengthUnit } from "@/ui/lib/length";

/** How far apart a page grid's lines can be, in the reader's unit. */
const SPACINGS = {
  inches: [
    [1 / 8, "⅛"],
    [1 / 4, "¼"],
    [1 / 2, "½"],
    [1, "1"],
  ],
  metric: [[0.25], [0.5], [1], [2]],
} as const;

export const GRID_CHOICES = SPACINGS.inches.length;

/** The spacings a page grid can have, narrowest first: each in the editor's
 *  px and in words. */
export function useGridSpacings(): { px: number; label: string }[] {
  const unit = useLengthUnit();
  return SPACINGS[useMetric() ? "metric" : "inches"].map(([size, fraction]) => ({
    px: size * unit.px,
    label: fraction ? unit.format(1).replace("1", fraction) : unit.format(size),
  }));
}

/** The lines over a page's text, from its margins. What is moved or resized
 *  over them snaps to them where `snap` says so (`gridsUnder`). */
export function PageGrid({
  step,
  width,
  height,
  snap,
}: {
  step: number;
  width: number;
  height: number;
  snap: boolean;
}) {
  const places = (length: number) =>
    Array.from({ length: Math.floor(length / step) + 1 }, (_, index) => index * step);
  return (
    <svg
      aria-hidden
      data-snap-step={snap ? step : undefined}
      width={width}
      height={height}
      className="pointer-events-none absolute overflow-visible stroke-border"
      shapeRendering="crispEdges"
    >
      <path
        vectorEffect="non-scaling-stroke"
        d={[
          ...places(width).map((x) => `M${x} 0V${height}`),
          ...places(height).map((y) => `M0 ${y}H${width}`),
        ].join("")}
      />
    </svg>
  );
}

/** A page's grid as it is on the screen, in the screen's px. */
export interface Grid {
  left: number;
  top: number;
  bottom: number;
  step: number;
}

/** The grids shown under the text in `root` that things snap to, a page's
 *  each; none where there are none. */
export const gridsUnder = (root: HTMLElement): Grid[] =>
  [
    ...(root
      .closest("[data-pages]")
      ?.querySelectorAll<SVGElement>("[data-page-sheet] > [data-snap-step]") ?? []),
  ].map((grid) => {
    const { left, top, bottom } = grid.getBoundingClientRect();
    return {
      left,
      top,
      bottom,
      step: Number(grid.dataset.snapStep) * calculateZoomLevel(root, true),
    };
  });

/** Where the lines nearest a point cross, on the page nearest it; the point
 *  itself with no grid. The spacing carries on past the lines drawn, so what is
 *  in a margin lines up too. */
export function snapToGrid(grids: readonly Grid[], x: number, y: number): { x: number; y: number } {
  const away = ({ top, bottom }: Grid) => Math.max(top - y, y - bottom, 0);
  const [first, ...rest] = grids;
  if (!first) return { x, y };
  const grid = rest.reduce((near, each) => (away(each) < away(near) ? each : near), first);
  const nearest = (at: number, from: number) =>
    from + Math.round((at - from) / grid.step) * grid.step;
  return { x: nearest(x, grid.left), y: nearest(y, grid.top) };
}
