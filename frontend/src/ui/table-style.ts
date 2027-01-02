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
import { type BorderEdge, type BorderSide, type CellStyle, sanitizeStyle } from "@/ui/cell-format";
import { host } from "@/ui/host";
import { isLongerThan } from "@/ui/lib/cut";

/** A table's parts in the order they draw, later ones over earlier. */
const TABLE_PARTS = [
  "whole",
  "columnStripe",
  "columnStripe2",
  "rowStripe",
  "rowStripe2",
  "headerRow",
  "totalRow",
  "firstColumn",
  "lastColumn",
] as const;
type TablePart = (typeof TABLE_PARTS)[number];
const PART_SIDES = ["top", "right", "bottom", "left", "insideH", "insideV"] as const;

/** A part's look. Its border has the sides of the block the part covers, and
 *  the lines between its cells. */
type PartLook = Omit<CellStyle, "border"> & {
  border?: Partial<Record<(typeof PART_SIDES)[number], BorderEdge>>;
  /** How many rows or columns a stripe takes, where that is more than one. */
  size?: number;
};
type TableParts = Partial<Record<TablePart, PartLook>>;

export interface TableStyleSpec {
  name: string;
  /** The look, and the color it is in: `gray` or a theme accent's role. */
  look: string;
  role: string;
  parts: TableParts;
}

/** The styles a workbook has of its own, by name: each what its parts look
 *  like. */
export type OwnTableStyles = Record<string, TableParts>;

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

/** A table style by name, one of ours or one of the workbook's `own`. */
export const tableStyleOf = (
  name: string | undefined,
  own: OwnTableStyles = {}
): TableStyleSpec | undefined => {
  if (!name) return undefined;
  const known = host.tableStyles.find((spec) => spec.name === name);
  if (known || !Object.hasOwn(own, name)) return known;
  return { name, look: "own", role: "own", parts: own[name] };
};

/** At most this many of its own in a workbook. */
export const MAX_TABLE_STYLES = 200;
const MAX_STYLE_NAME = 255;
const MAX_STRIPE = 9;

/** A workbook's own styles as they are drawn from. */
export const sanitizeTableStyles = (raw: unknown): OwnTableStyles => {
  const isRecord = (value: unknown): value is Record<string, unknown> =>
    typeof value === "object" && value !== null && !Array.isArray(value);
  const record = (value: unknown) => (isRecord(value) ? value : {});
  const out: [string, TableParts][] = [];
  for (const [name, given] of Object.entries(record(raw))) {
    if (out.length >= MAX_TABLE_STYLES) break;
    if (isLongerThan(name, MAX_STYLE_NAME) || !name.trim()) continue;
    if (!isRecord(given)) continue;
    const parts: TableParts = {};
    for (const part of TABLE_PARTS) {
      const look = record(given[part]);
      const { border: _, ...rest }: CellStyle = sanitizeStyle(look) ?? {};
      const lines = record(look.border);
      const border = Object.fromEntries(
        PART_SIDES.flatMap((side) => {
          const edge = sanitizeStyle({ border: { top: lines[side] } })?.border?.top;
          return edge ? [[side, edge]] : [];
        })
      );
      const size = Number.isInteger(look.size) ? Math.min(look.size as number, MAX_STRIPE) : 1;
      const kept: PartLook = {
        ...rest,
        ...(Object.keys(border).length > 0 ? { border } : {}),
        ...(part.includes("Stripe") && size > 1 ? { size } : {}),
      };
      if (Object.keys(kept).length > 0) parts[part] = kept;
    }
    out.push([name, parts]);
  }
  return Object.fromEntries(out);
};

/** Which of two stripes, taking turns, a row or column is in, and how many
 *  more of it come before and after. */
const stripeAt = (parts: TableParts, kind: "columnStripe" | "rowStripe", at: number) => {
  const first = parts[kind]?.size ?? 1;
  const second = parts[`${kind}2`]?.size ?? 1;
  const into = (((at % (first + second)) + first + second) % (first + second)) - first;
  return into < 0
    ? { part: kind, before: into + first, after: -into - 1 }
    : { part: `${kind}2` as const, before: into, after: second - into - 1 };
};

/** The parts a cell is in, in the order they draw, each with the block the
 *  part covers. */
const partsAt = (
  parts: TableParts,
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
  const across = stripeAt(parts, "columnStripe", column);
  const down = stripeAt(parts, "rowStripe", stripe);
  const found: [TablePart, boolean | undefined, TableSpot][] = [
    ["whole", true, all],
    [
      across.part,
      shape.columnStripes && body && !first,
      { ...all, left: at.left - across.before, right: at.right + across.after },
    ],
    [
      down.part,
      shape.rowStripes && body,
      { ...all, top: at.top - down.before, bottom: at.bottom + down.after },
    ],
    ["headerRow", header, { ...all, bottom: shape.headerRows - 1 }],
    ["totalRow", total, { ...all, top: at.top }],
    ["firstColumn", first, { ...all, right: at.right }],
    ["lastColumn", shape.lastColumn && at.right === all.right, { ...all, left: at.left }],
  ];
  return found.filter(([, on]) => on).map(([part, , block]) => ({ part, block }));
};

type Edges = Partial<Record<BorderSide, { rank: number; edge: BorderEdge }>>;

/** Each side's line as the parts the cell is in draw it, with the rank of the
 *  part it came from. */
const edgesAt = (spec: TableStyleSpec, shape: TableShape, at: TableSpot, stripe: number): Edges => {
  const edges: Edges = {};
  for (const { part, block } of partsAt(spec.parts, shape, at, stripe)) {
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
  for (const { part } of partsAt(spec.parts, shape, at, stripe)) {
    const { border: _, size: _size, ...rest } = spec.parts[part] ?? {};
    Object.assign(look, rest);
  }
  const edges = edgesAt(spec, shape, at, stripe);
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
    const next = stripe + (side === "top" ? -1 : side === "bottom" ? 1 : 0);
    const other = inside ? edgesAt(spec, shape, spot, next)[facing] : undefined;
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
