/**
 * Table styles: one look for a whole table, in a document or a spreadsheet.
 *
 * A table keeps a style's name and which of its parts are on. What that draws
 * on a cell is worked out here from where the cell is, never written to it, so
 * stripes follow the rows and a cell's own formatting draws over them.
 *
 * Mirrors `table_cell_look` in `backend/app/core/table_styles.py`, which the
 * exports use; `table-style.fixture.json` holds the two to the same cases.
 */
import type { BorderEdge, BorderSide, CellStyle } from "@/ui/cell-format";
import { host } from "@/ui/host";

/** A table's parts in the order they draw, later ones over earlier. */
const TABLE_PARTS = [
  "whole",
  "columnStripe",
  "rowStripe",
  "headerRow",
  "totalRow",
  "firstColumn",
  "lastColumn",
] as const;
type TablePart = (typeof TABLE_PARTS)[number];

/** A part's look. Its border has the sides of the block the part covers, and
 *  the lines between its cells. */
type PartLook = Omit<CellStyle, "border"> & {
  border?: Partial<Record<BorderSide | "insideH" | "insideV", BorderEdge>>;
};

export interface TableStyleSpec {
  name: string;
  /** The look, and the color it is in: `gray` or a theme accent's role. */
  look: string;
  role: string;
  parts: Partial<Record<TablePart, PartLook>>;
}

/** The parts a table turns on or off, in the order the ribbon stacks them. */
export const TABLE_SWITCHES = [
  "headerRow",
  "totalRow",
  "rowStripes",
  "firstColumn",
  "lastColumn",
  "columnStripes",
] as const;
export type TableSwitch = (typeof TABLE_SWITCHES)[number];

/** What a table says of its look: a style's name, and the parts that are on. */
export type TableFormat = Partial<Record<TableSwitch, boolean>> & { style?: string };

/** A table as its style sees it. A document's can have more than one header
 *  row. */
export interface TableShape extends Omit<TableFormat, "style" | "headerRow"> {
  rows: number;
  cols: number;
  headerRows: number;
}

/** A cell by the rows and columns it covers, a merged one all of its own. */
export interface TableSpot {
  top: number;
  left: number;
  bottom: number;
  right: number;
}

export const tableStyleOf = (name: string | undefined): TableStyleSpec | undefined =>
  name ? host.tableStyles.find((spec) => spec.name === name) : undefined;

/** The parts a cell is in, in the order they draw, each with the block the
 *  part covers. */
const partsAt = (
  shape: TableShape,
  at: TableSpot,
  stripe: number
): { part: TablePart; block: TableSpot }[] => {
  const all = { top: 0, left: 0, bottom: shape.rows - 1, right: shape.cols - 1 };
  const header = at.top < shape.headerRows;
  const total = Boolean(shape.totalRow) && !header && at.bottom === all.bottom;
  const body = !header && !total;
  const first = Boolean(shape.firstColumn) && at.left === 0;
  const column = at.left - (shape.firstColumn ? 1 : 0);
  const found: [TablePart, boolean | undefined, TableSpot][] = [
    ["whole", true, all],
    ["columnStripe", shape.columnStripes && body && !first && column % 2 === 0, at],
    ["rowStripe", shape.rowStripes && body && stripe % 2 === 0, at],
    ["headerRow", header, { ...all, bottom: shape.headerRows - 1 }],
    ["totalRow", total, { ...all, top: at.top }],
    ["firstColumn", first, { ...all, right: at.right }],
    ["lastColumn", shape.lastColumn && at.right === all.right, { ...all, left: at.left }],
  ];
  return found.filter(([, on]) => on).map(([part, , block]) => ({ part, block }));
};

type Edges = Partial<Record<BorderSide, { rank: number; edge: BorderEdge }>>;

/** Each side's line as the parts the cell is in draw it, with the rank of the
 *  part it came from. Stripes draw none. */
const edgesAt = (spec: TableStyleSpec, shape: TableShape, at: TableSpot): Edges => {
  const edges: Edges = {};
  for (const { part, block } of partsAt(shape, at, 1)) {
    const border = spec.parts[part]?.border;
    if (!border) continue;
    for (const side of ["top", "right", "bottom", "left"] as const) {
      const inside = side === "top" || side === "bottom" ? "insideH" : "insideV";
      const edge = border[at[side] === block[side] ? side : inside];
      if (edge) edges[side] = { rank: TABLE_PARTS.indexOf(part), edge };
    }
  }
  return edges;
};

/**
 * What a table's style draws on one of its cells. `stripe` is its row's place
 * among the rows shown under the header, where some are hidden. The line
 * between two cells is one line: each has it as the later of their parts
 * draws it.
 */
export const tableCellLook = (
  spec: TableStyleSpec,
  shape: TableShape,
  at: TableSpot,
  stripe = at.top - shape.headerRows
): CellStyle => {
  const look: CellStyle = {};
  for (const { part } of partsAt(shape, at, stripe)) {
    const { border: _, ...rest } = spec.parts[part] ?? {};
    Object.assign(look, rest);
  }
  const edges = edgesAt(spec, shape, at);
  const across: [BorderSide, BorderSide, boolean, TableSpot][] = [
    ["top", "bottom", at.top > 0, { ...at, top: at.top - 1, bottom: at.top - 1 }],
    [
      "right",
      "left",
      at.right < shape.cols - 1,
      { ...at, left: at.right + 1, right: at.right + 1 },
    ],
    [
      "bottom",
      "top",
      at.bottom < shape.rows - 1,
      { ...at, top: at.bottom + 1, bottom: at.bottom + 1 },
    ],
    ["left", "right", at.left > 0, { ...at, left: at.left - 1, right: at.left - 1 }],
  ];
  for (const [side, facing, inside, spot] of across) {
    const other = inside ? edgesAt(spec, shape, spot)[facing] : undefined;
    if (other && other.rank > (edges[side]?.rank ?? -1)) edges[side] = other;
  }
  const sides = Object.entries(edges).map(([side, { edge }]) => [side, edge]);
  return sides.length ? { ...look, border: Object.fromEntries(sides) } : look;
};

/** What `patch` sets; a key it has with nothing in it sets nothing. */
const setIn = <T extends object>(patch: T): Partial<T> =>
  Object.fromEntries(
    Object.entries(patch).filter(([, value]) => value !== undefined)
  ) as Partial<T>;

/** A cell's own formatting over its table's look: each of its sides, and
 *  everything else it sets, wins. */
export const overTable = (table: CellStyle | undefined, own: CellStyle): CellStyle => {
  if (!table) return own;
  const border = { ...table.border, ...setIn(own.border ?? {}) };
  return { ...table, ...setIn(own), ...(Object.keys(border).length ? { border } : {}) };
};
