import { $isHeadingNode } from "@lexical/rich-text";
import { calculateZoomLevel } from "@lexical/utils";
import {
  $getState,
  $isParagraphNode,
  $isRootNode,
  $setState,
  createState,
  type LexicalEditor,
  type LexicalNode,
  type StateConfig,
} from "lexical";

/**
 * How a shape or a picture is formatted beyond its own fields: its outline,
 * how it is turned, how see-through it is, its shadow, its alt text, how text
 * wraps around it and its place among the layers. Kept as node state, so a
 * setting left at its default is not written at all and a document that never
 * formats anything reads and saves as it did.
 */

export const DASHES = ["solid", "dash", "dot", "dash-dot"] as const;
export type Dash = (typeof DASHES)[number];

/** Dashes as DrawingML draws them, in lengths of the line's width: on, off. */
const DASH_PATTERNS: Record<Dash, number[]> = {
  solid: [],
  dash: [4, 3],
  dot: [1, 3],
  "dash-dot": [4, 3, 1, 3],
};

/** An SVG `stroke-dasharray` for `dash` on a line `width` px wide. */
export const dashArray = (dash: Dash, width: number) =>
  DASH_PATTERNS[dash].map((length) => length * width).join(" ") || undefined;

export const LINE_END_TYPES = ["triangle", "stealth", "diamond", "oval", "arrow"] as const;
const LINE_END_SIZES = ["sm", "med", "lg"] as const;
type LineEndSize = (typeof LINE_END_SIZES)[number];

/** An arrowhead at one end of a line, as DrawingML names them. */
export interface LineEnd {
  type: (typeof LINE_END_TYPES)[number];
  width: LineEndSize;
  length: LineEndSize;
}

/** The outline widths offered, in points as a word processor lists them. */
export const OUTLINE_POINTS = [0.75, 1, 1.5, 2.25, 3, 4.5, 6];

/** The one drop shadow: down and to the right, softly blurred, in px. The
 *  exports draw the same. */
export const SHADOW = { x: 3, y: 3, blur: 4, opacity: 0.4 };

const sizeOf = (value: unknown): LineEndSize =>
  LINE_END_SIZES.find((size) => size === value) ?? "med";

const readLineEnd = (value: unknown): LineEnd | null => {
  if (typeof value !== "object" || value === null) return null;
  const { type, width, length } = value as Record<string, unknown>;
  const kind = LINE_END_TYPES.find((each) => each === type);
  return kind ? { type: kind, width: sizeOf(width), length: sizeOf(length) } : null;
};

/** A shape's form, as the values of its preset's guides; which guides a
 *  preset has is checked where it is drawn. */
const readAdjustments = (value: unknown): Record<string, number> =>
  typeof value === "object" && value !== null && !Array.isArray(value)
    ? Object.fromEntries(
        Object.entries(value).filter(
          ([, number]) => Number.isInteger(number) && Math.abs(number as number) < 2 ** 31
        )
      )
    : {};

const isNumber = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);

/** How text treats a picture or a shape, as its menus list them. */
export const WRAP_MODES = ["inline", "left", "right", "topAndBottom", "behind", "front"] as const;
export type WrapMode = (typeof WRAP_MODES)[number];

/** The space kept between it and the text on each side, in px, by the names
 *  Word's files have for them, and what each is until it is set. */
export const DISTANCES = { distT: 0, distR: 16, distB: 16, distL: 16 };
export type Distances = Partial<typeof DISTANCES>;
/** The most space kept on a side, as a paragraph's most. */
export const DISTANCE_LIMIT = 400;

/** Beside the text at the left or right edge, the text flowing around it; on
 *  a line of its own, `x` px from the column's left edge; or behind or in
 *  front of the text, `x` px from there and `y` px from the top of the line
 *  that holds it. In line keeps nothing. */
export type Wrap =
  | ({ mode: "left" | "right" } & Distances)
  | ({ mode: "topAndBottom"; x: number } & Distances)
  | { mode: "behind" | "front"; x: number; y: number };

const whole = (value: unknown, low: number, high: number): value is number =>
  Number.isInteger(value) && (value as number) >= low && (value as number) <= high;

const readDistances = (value: object | null): Distances =>
  Object.fromEntries(
    Object.keys(DISTANCES)
      .map((side) => [side, (value as Record<string, unknown> | null)?.[side]])
      .filter(([, distance]) => whole(distance, 0, DISTANCE_LIMIT))
  );

/** One value, so one person's layout never meets another's position. The
 *  exports read it again (`lexical.py`, `_wrap`). */
const readWrap = (value: unknown): Wrap | null => {
  if (typeof value !== "object" || value === null) return null;
  const { mode, x, y } = value as Record<string, unknown>;
  if (mode === "left" || mode === "right") return { mode, ...readDistances(value) };
  if (mode === "topAndBottom") {
    return whole(x, 0, 10_000) ? { mode, x, ...readDistances(value) } : null;
  }
  return (mode === "behind" || mode === "front") && whole(x, 0, 10_000) && whole(y, -10_000, 10_000)
    ? { mode, x, y }
    : null;
};

/** The farthest a layer's place goes either way from 0. */
export const ORDER_LIMIT = 1_000_000_000;

/** The group it is in: the same for each of its parts. */
export interface Group {
  id: string;
  name: string;
}

const readName = (value: unknown) => (typeof value === "string" ? value.slice(0, 100) : "");

const readGroup = (value: unknown): Group | null => {
  if (typeof value !== "object" || value === null) return null;
  const { id, name } = value as Record<string, unknown>;
  return typeof id === "string" && id && id.length <= 64 ? { id, name: readName(name) } : null;
};

const FORMAT = {
  /** A kept color, as the color picker keeps it; empty for none. */
  outline: (value: unknown) => (typeof value === "string" ? value : ""),
  /** In px. */
  outlineWidth: (value: unknown) => (isNumber(value) && value > 0 && value <= 100 ? value : 1.5),
  dash: (value: unknown): Dash => DASHES.find((dash) => dash === value) ?? "solid",
  /** Arrowheads, on a line or a connector only. */
  headEnd: readLineEnd,
  tailEnd: readLineEnd,
  adjustments: readAdjustments,
  /** Clockwise, in degrees from 0 up to 360. */
  rotation: (value: unknown) => (isNumber(value) ? ((value % 360) + 360) % 360 : 0),
  flipHorizontal: (value: unknown) => value === true,
  flipVertical: (value: unknown) => value === true,
  /** From 0, clear, to 1, solid. */
  fillOpacity: (value: unknown) => (isNumber(value) && value >= 0 && value <= 1 ? value : 1),
  shadow: (value: unknown) => value === true,
  /** What it shows, for someone who cannot see it. */
  altText: (value: unknown) => (typeof value === "string" ? value : ""),
  /** Resizing keeps its proportions. Left unset, a shape's are free and a
   *  picture's kept, so only a change from that is written. */
  lockAspect: (value: unknown) => (typeof value === "boolean" ? value : null),
  /** How text wraps around it, where it can ({@link $canWrap}). */
  wrap: readWrap,
  /** Its place among what is behind or in front of the text with it: a higher
   *  one is over a lower one, and of two the same, the later in the document
   *  is over the other. Places are left between them (`layers.ts`), so moving
   *  one changes that one alone. */
  order: (value: unknown) => (whole(value, -ORDER_LIMIT, ORDER_LIMIT) ? value : 0),
  /** What the list of layers calls it, where it was named there. */
  name: readName,
  /** Left out of the page and the exports, and kept in the list of layers. */
  hidden: (value: unknown) => value === true,
  /** Not moved, resized or changed on the page: a click goes through it. */
  locked: (value: unknown) => value === true,
  group: readGroup,
};

export type Format = { [Key in keyof typeof FORMAT]: ReturnType<(typeof FORMAT)[Key]> };
type FormatKey = keyof Format;

/** Every setting read from what may have been stored, a default for each one
 *  missing or unusable. */
export const readFormat = (value: unknown): Format => {
  const stored = (typeof value === "object" && value !== null ? value : {}) as Record<
    string,
    unknown
  >;
  return Object.fromEntries(
    Object.entries(FORMAT).map(([key, read]) => [key, read(stored[key])])
  ) as Format;
};

const STATES = new Map(
  Object.entries(FORMAT).map(([key, parse]) => [
    key as FormatKey,
    createState(key, {
      parse,
      isEqual: (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b),
    }) as StateConfig<FormatKey, unknown>,
  ])
);

/** `node`'s format; `direct` reads the node as it is, as `decorate` must. */
export const $getFormat = (node: LexicalNode, version: "latest" | "direct" = "latest"): Format =>
  Object.fromEntries(
    [...STATES].map(([key, state]) => [key, $getState(node, state, version)])
  ) as Format;

/** Change some of `node`'s format. */
export const $setFormat = (node: LexicalNode, patch: Partial<Format>): void => {
  for (const [key, value] of Object.entries(patch)) {
    const state = STATES.get(key as FormatKey);
    if (state) $setState(node, state, value);
  }
};

/** Whether text can wrap around `node`: it sits in a paragraph or a heading
 *  at the top level of the document. Anywhere else it stays in line, as the
 *  page's CSS and the exports draw it. */
export const $canWrap = (node: LexicalNode): boolean => {
  const block = node.getParent();
  return ($isParagraphNode(block) || $isHeadingNode(block)) && $isRootNode(block.getParent());
};

/** How far a place on the screen is from where the text column starts, inside
 *  the editor's padding, in px of the page whatever it is zoomed to. */
export const fromColumn = (root: HTMLElement, x: number): number =>
  (x - root.getBoundingClientRect().left) / calculateZoomLevel(root, true) -
  root.clientLeft -
  Number.parseFloat(getComputedStyle(root).paddingLeft);

/** The `x` that puts something's left edge at `left` on the screen. */
export const acrossAt = (root: HTMLElement, left: number): number =>
  Math.min(Math.max(Math.round(fromColumn(root, left)), 0), 10_000);

/** Lay `node` out as `mode`, where it is now: one with a place across the
 *  column keeps its left edge, and at an edge or on a line of its own, its
 *  distances from the text. */
export function $setWrap(editor: LexicalEditor, node: LexicalNode, mode: WrapMode): void {
  const now = $getFormat(node).wrap;
  let wrap: Wrap | null = null;
  if (mode === "left" || mode === "right") {
    wrap = { mode, ...readDistances(now) };
  } else if (mode !== "inline") {
    const own = editor.getElementByKey(node.getKey());
    const root = editor.getRootElement();
    const x = own && root ? acrossAt(root, own.getBoundingClientRect().left) : 0;
    if (mode === "topAndBottom") wrap = { mode, x, ...readDistances(now) };
    else wrap = now && "y" in now ? { ...now, mode } : { mode, x, y: 0 };
  }
  $setFormat(node, { wrap });
}

/** Mark a picture's or a shape's own element with how text wraps around it
 *  and its place among the layers, for the page's CSS (`editor-theme.css`):
 *  one with a place across the column where it was put, kept inside the
 *  column by its `width`, and any other its distances from the text. */
export function drawPlace(
  dom: HTMLElement,
  { wrap, order, hidden, locked }: Format,
  width: number
): void {
  if (wrap) dom.dataset.wrap = wrap.mode;
  else delete dom.dataset.wrap;
  dom.toggleAttribute("data-left-out", hidden);
  dom.toggleAttribute("data-locked", locked);
  const at = wrap && "x" in wrap ? wrap : null;
  const set = (name: string, px: number | undefined) =>
    px === undefined ? dom.style.removeProperty(name) : dom.style.setProperty(name, `${px}px`);
  if (at && "y" in at && order) dom.style.setProperty("--order", String(order));
  else dom.style.removeProperty("--order");
  set("--wrap-x", at?.x);
  set("--wrap-y", at && "y" in at ? at.y : undefined);
  set("--wrap-width", at ? width : undefined);
  const distances = wrap && !("y" in wrap) ? { ...DISTANCES, ...wrap } : null;
  for (const side of ["distT", "distR", "distB", "distL"] as const) {
    set(`--wrap-${side}`, distances?.[side]);
  }
}

/** The CSS filter that draws the shadow, where there is one. */
export const shadowCss = (shadow: boolean) =>
  shadow
    ? `drop-shadow(${SHADOW.x}px ${SHADOW.y}px ${SHADOW.blur}px rgb(0 0 0 / ${SHADOW.opacity}))`
    : undefined;

/** The CSS transform that turns something `rotation` degrees about its
 *  middle and mirrors it as flipped, its box left where it is. */
export const turnCss = (rotation: number, flipHorizontal = false, flipVertical = false) =>
  [
    rotation ? `rotate(${rotation}deg)` : "",
    flipHorizontal ? "scaleX(-1)" : "",
    flipVertical ? "scaleY(-1)" : "",
  ]
    .filter(Boolean)
    .join(" ") || undefined;
