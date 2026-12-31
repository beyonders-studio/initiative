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
  const grid = pageNear(grids, y);
  if (!grid) return { x, y };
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

/** What there is on a page to line up with: the lines down (`x`) and across
 *  (`y`) it, and the pictures and shapes to be spaced evenly with. */
interface Targets {
  top: number;
  bottom: number;
  x: Line[];
  y: Line[];
  others: Box[];
}

/** What a picture or shape snaps to as it is moved or resized, in the
 *  screen's px. */
export interface Snaps {
  grids: readonly Grid[];
  /** Each page's; one for all of it off pages. */
  pages: readonly Targets[];
  /** The text's column, which nothing goes past the sides of. */
  column: Pick<Box, "left" | "right">;
}

/** Of `pages`, the one nearest a height; null with none. */
const pageNear = <T extends { top: number; bottom: number }>(
  pages: readonly T[],
  y: number
): T | null => {
  const away = ({ top, bottom }: T) => Math.max(top - y, y - bottom, 0);
  return pages.reduce<T | null>(
    (near, each) => (near && away(near) <= away(each) ? near : each),
    null
  );
};

/** The pages under the text in `root`, from the top; none off pages. */
export const sheetsOf = (root: HTMLElement | null) => [
  ...(root?.closest("[data-pages]")?.querySelectorAll<HTMLElement>("[data-page-sheet]") ?? []),
];

/** A page's margins from its top round to its left, in the screen's px. */
export const marginsOf = (sheet: HTMLElement, zoom: number) =>
  (sheet.dataset.margins ?? "").split(" ").map((margin) => Number(margin) * zoom);

/** What there is to snap to in the text in `root`, whose column is `column`,
 *  among `others`: the pages' grids and guides, and where the reader has not
 *  turned that off, each page's edges, middle and margins and the edges and
 *  middles of the others on it. Read once, as a drag starts. */
export function snapsUnder(
  root: HTMLElement,
  column: Snaps["column"],
  others: readonly Box[]
): Snaps {
  const zoom = calculateZoomLevel(root, true);
  const paged = root.closest("[data-pages]");
  const sheets = sheetsOf(root);
  const objects = root.closest("[data-snap-objects]") !== null;
  const lineDown = (at: number, { top, bottom }: Box): Line => ({ at, from: top, to: bottom });
  const lineAcross = (at: number, { left, right }: Box): Line => ({ at, from: left, to: right });
  const grids: Grid[] = [];
  const pages = sheets.map((sheet): Targets => {
    const at = sheet.getBoundingClientRect();
    const grid = sheet.querySelector<SVGElement>(":scope > [data-snap-step]");
    if (grid) {
      const { left, top, bottom } = grid.getBoundingClientRect();
      grids.push({ left, top, bottom, step: Number(grid.dataset.snapStep) * zoom });
    }
    const page: Targets = { top: at.top, bottom: at.bottom, x: [], y: [], others: [] };
    if (!objects) return page;
    const [top, right, bottom, left] = marginsOf(sheet, zoom);
    page.x = [left, at.width / 2, at.width - right].map((each) => lineDown(at.left + each, at));
    page.y = [0, top, at.height / 2, at.height - bottom, at.height].map((each) =>
      lineAcross(at.top + each, at)
    );
    return page;
  });
  for (const guide of paged?.querySelectorAll<HTMLElement>(":scope > [data-guide]") ?? []) {
    const index = Number(guide.dataset.page);
    const line = guide.getBoundingClientRect();
    if (!pages[index]) continue;
    if (guide.dataset.guide === "vert") pages[index].x.push(lineDown(line.left, line));
    else pages[index].y.push(lineAcross(line.top, line));
  }
  if (!pages.length) {
    pages.push({ top: -Infinity, bottom: Infinity, x: [], y: [], others: [] });
  }
  for (const other of objects ? others : []) {
    const page = pageNear(pages, (other.top + other.bottom) / 2);
    if (!page) continue;
    page.others.push(other);
    for (const each of [other.left, (other.left + other.right) / 2, other.right]) {
      page.x.push(lineDown(each, other));
    }
    for (const each of [other.top, (other.top + other.bottom) / 2, other.bottom]) {
      page.y.push(lineAcross(each, other));
    }
  }
  return { grids, pages, column };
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
 *  it, as they are from each other, after them, before them or between them;
 *  and all of it from `least` to `most`. */
function along(
  start: number,
  size: number,
  lines: readonly Line[],
  row: Span[],
  least = -Infinity,
  most = Infinity
): Met | null {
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
  // A hair over is how a browser rounds.
  return nearest(
    offers.filter(({ by }) => start + by >= least - 1 && start + by + size <= most + 1)
  );
}

/** A line to draw over the screen for what a drag met. */
type Mark = Pick<DOMRect, "left" | "top" | "width" | "height">;

/** The box around `box` once it is turned `rotation` degrees about its
 *  middle. */
export function turnedBox({ left, top, width, height }: Mark, rotation: number): DOMRect {
  const turn = (rotation * Math.PI) / 180;
  const [cos, sin] = [Math.abs(Math.cos(turn)), Math.abs(Math.sin(turn))];
  const [wide, high] = [width * cos + height * sin, width * sin + height * cos];
  return new DOMRect(left + (width - wide) / 2, top + (height - high) / 2, wide, high);
}

/** Where a box being dragged goes: to a line or an even gap within reach, each
 *  way on its own, and failing that to the grid. A point is a box of no size.
 *  With no `snaps`, as with Alt held, it stays where the pointer has it. */
export function snapBox(
  snaps: Snaps | null,
  box: Mark
): { left: number; top: number; marks: Mark[] } {
  const page = snaps && pageNear(snaps.pages, box.top + box.height / 2);
  if (!page) return { left: box.left, top: box.top, marks: [] };
  const grid = snapToGrid(snaps.grids, box.left, box.top);
  const [right, bottom] = [box.left + box.width, box.top + box.height];
  const beside = page.others.filter((other) => other.bottom > box.top && other.top < bottom);
  const above = page.others.filter((other) => other.right > box.left && other.left < right);
  const x = along(
    box.left,
    box.width,
    page.x,
    beside.map((other) => [other.left, other.right]),
    snaps.column.left,
    snaps.column.right
  );
  const y = along(
    box.top,
    box.height,
    page.y,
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

/** Whether one of `marks` runs down the page, or with `across`, across it. */
export const hasMark = (marks: readonly Mark[], across = false) =>
  marks.some(({ width }) => (width !== 0) === across);

/** Where a corner resized in proportion goes: along the side it is dragged by
 *  most (`wide`, its width), unless only the other side meets something. */
export function snapCorner(
  snaps: Snaps | null,
  corner: { left: number; top: number },
  wide: boolean
): { left: number; top: number; wide: boolean } {
  const { left, top, marks } = snapBox(snaps, { ...corner, width: 0, height: 0 });
  const byWidth = hasMark(marks) === hasMark(marks, true) ? wide : hasMark(marks);
  showMarks(marks.filter(({ width }) => (width === 0) === byWidth));
  return { left, top, wide: byWidth };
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
