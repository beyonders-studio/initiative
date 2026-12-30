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
 *  over them snaps to them where `snap` says so (`snapsUnder`). */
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

type Box = Pick<DOMRect, "left" | "top" | "right" | "bottom">;

/** A line something lines up with, and how far what it belongs to runs
 *  along it. */
interface Line {
  at: number;
  from: number;
  to: number;
}

/** What a picture or shape snaps to as it is moved or resized, in the
 *  screen's px: the grids, the lines down (`x`) and across (`y`) its page, and
 *  the other pictures and shapes it can be spaced evenly with. */
export interface Snaps {
  grids: readonly Grid[];
  x: readonly Line[];
  y: readonly Line[];
  others: readonly Box[];
}

/** What there is to snap to for what is in `box` in the text in `root`, among
 *  `others`: its page's grid and guides, and where the reader has not turned
 *  that off, the page's edges, middle and margins and the edges and middles of
 *  the others on that page. Read once, as a drag starts. */
export function snapsUnder(root: HTMLElement, box: Box, others: readonly Box[]): Snaps {
  const zoom = calculateZoomLevel(root, true);
  const sheets = [
    ...(root.closest("[data-pages]")?.querySelectorAll<HTMLElement>("[data-page-sheet]") ?? []),
  ].map((sheet) => ({ sheet, at: sheet.getBoundingClientRect() }));
  const middle = (box.top + box.bottom) / 2;
  const away = ({ at }: (typeof sheets)[number]) => Math.max(at.top - middle, middle - at.bottom);
  const page = sheets.length
    ? sheets.reduce((near, each) => (away(each) < away(near) ? each : near))
    : null;
  const objects = root.closest("[data-snap-objects]") !== null;
  const x: Line[] = [];
  const y: Line[] = [];
  const down = (at: number, of: Box) => x.push({ at, from: of.top, to: of.bottom });
  const across = (at: number, of: Box) => y.push({ at, from: of.left, to: of.right });
  let near = objects ? others : [];
  if (page) {
    const { sheet, at } = page;
    const guides = sheet.parentElement?.querySelectorAll<HTMLElement>(
      `:scope > [data-guide][data-page="${sheets.indexOf(page)}"]`
    );
    for (const guide of guides ?? []) {
      const line = guide.getBoundingClientRect();
      if (guide.dataset.guide === "vert") down(line.left, at);
      else across(line.top, at);
    }
    if (objects) {
      const [top, right, bottom, left] = (sheet.dataset.margins ?? "")
        .split(" ")
        .map((margin) => Number(margin) * zoom);
      for (const each of [0, left, at.width / 2, at.width - right, at.width]) {
        down(at.left + each, at);
      }
      for (const each of [0, top, at.height / 2, at.height - bottom, at.height]) {
        across(at.top + each, at);
      }
    }
    near = near.filter((other) => other.bottom > at.top && other.top < at.bottom);
  }
  for (const other of near) {
    for (const each of [other.left, (other.left + other.right) / 2, other.right]) down(each, other);
    for (const each of [other.top, (other.top + other.bottom) / 2, other.bottom]) {
      across(each, other);
    }
  }
  return {
    grids: sheets.flatMap(({ sheet }) => {
      const grid = sheet.querySelector<SVGElement>(":scope > [data-snap-step]");
      if (!grid) return [];
      const { left, top, bottom } = grid.getBoundingClientRect();
      return { left, top, bottom, step: Number(grid.dataset.snapStep) * zoom };
    }),
    x,
    y,
    others: near,
  };
}

/** How near a line something is, in the screen's px, before it snaps to it. */
const REACH = 6;

type Span = readonly [number, number];

interface Met {
  /** How far it goes to get there. */
  by: number;
  line?: Line;
  /** The gaps that are then as wide as each other. */
  gaps?: Span[];
}

/** The nearest of `offers` within reach. */
const nearest = (offers: readonly Met[]): Met | null =>
  offers.reduce<Met | null>(
    (met, offer) =>
      Math.abs(offer.by) <= REACH && (!met || Math.abs(offer.by) < Math.abs(met.by)) ? offer : met,
    null
  );

/** Where something `size` long from `start` would lie: with its start, middle
 *  or end on one of `lines`, or as far from two of `row`, the others beside
 *  it, as they are from each other, after them, before them or between them. */
function along(start: number, size: number, lines: readonly Line[], row: Span[]): Met | null {
  const offers: Met[] = lines.flatMap((line) =>
    [start, start + size / 2, start + size].map((point) => ({ by: line.at - point, line }))
  );
  row.sort((a, b) => a[0] - b[0]);
  row.forEach((first, index) => {
    const second = row[index + 1];
    const gap = second ? second[0] - first[1] : 0;
    if (!size || gap <= 0) return;
    const between = (gap - size) / 2;
    offers.push(
      {
        by: second[1] + gap - start,
        gaps: [
          [first[1], second[0]],
          [second[1], second[1] + gap],
        ],
      },
      {
        by: first[0] - gap - size - start,
        gaps: [
          [first[0] - gap, first[0]],
          [first[1], second[0]],
        ],
      }
    );
    if (between > 0) {
      offers.push({
        by: first[1] + between - start,
        gaps: [
          [first[1], first[1] + between],
          [second[0] - between, second[0]],
        ],
      });
    }
  });
  return nearest(offers);
}

/** A line to draw over the screen for what a drag met. */
type Mark = Pick<DOMRect, "left" | "top" | "width" | "height">;

/** Where a box being dragged goes: to a line or an even gap within reach, each
 *  way on its own, and failing that to the grid. A point is a box of no size.
 *  With no `snaps`, as with Alt held, it stays where the pointer has it. */
export function snapBox(
  snaps: Snaps | null,
  box: Mark
): { left: number; top: number; marks: Mark[] } {
  if (!snaps) return { left: box.left, top: box.top, marks: [] };
  const grid = snapToGrid(snaps.grids, box.left, box.top);
  const [right, bottom] = [box.left + box.width, box.top + box.height];
  const beside = snaps.others.filter((other) => other.bottom > box.top && other.top < bottom);
  const above = snaps.others.filter((other) => other.right > box.left && other.left < right);
  const x = along(
    box.left,
    box.width,
    snaps.x,
    beside.map((other) => [other.left, other.right])
  );
  const y = along(
    box.top,
    box.height,
    snaps.y,
    above.map((other) => [other.top, other.bottom])
  );
  const left = x ? box.left + x.by : grid.x;
  const top = y ? box.top + y.by : grid.y;
  const reach = (line: Line, from: number, size: number) => {
    const start = Math.min(line.from, from);
    return [start, Math.max(line.to, from + size) - start];
  };
  const marks: Mark[] = [];
  if (x?.line) {
    const [from, height] = reach(x.line, top, box.height);
    marks.push({ left: x.line.at, top: from, width: 0, height });
  }
  if (y?.line) {
    const [from, width] = reach(y.line, left, box.width);
    marks.push({ left: from, top: y.line.at, width, height: 0 });
  }
  for (const [from, to] of x?.gaps ?? []) {
    marks.push({ left: from, top: top + box.height / 2, width: to - from, height: 0 });
  }
  for (const [from, to] of y?.gaps ?? []) {
    marks.push({ left: left + box.width / 2, top: from, width: 0, height: to - from });
  }
  return { left, top, marks };
}

/** Draw the lines a drag met over the screen, in place of those it drew
 *  before; none takes them away. */
export function showMarks(marks: readonly Mark[]) {
  for (const drawn of document.querySelectorAll("[data-snap-mark]")) drawn.remove();
  for (const { left, top, width, height } of marks) {
    const line = document.createElement("div");
    line.dataset.snapMark = "";
    line.className = "pointer-events-none fixed z-50 bg-primary";
    Object.assign(line.style, {
      left: `${left}px`,
      top: `${top}px`,
      width: `${Math.max(width, 1)}px`,
      height: `${Math.max(height, 1)}px`,
    });
    document.body.append(line);
  }
}
