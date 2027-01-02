/**
 * How a table cell looks: one description for a spreadsheet's cells and a
 * document's table cells, and the inline CSS that draws it.
 *
 * The spreadsheet stores it per row, column and cell (row, then column, then
 * cell, later winning per property); a document's table cell keeps it on the
 * cell. Picking a cell style copies its look in and names the style, as
 * Excel's cells keep theirs, so the cell's formatting then changes on its own.
 * Both write it into the HTML they copy with {@link styleToCss} and
 * read it back with {@link styleFromCss}, so a table copied from one to the
 * other keeps its look.
 *
 * A saved spreadsheet's are checked here, by the server too. For a document's
 * table cells the server has the same rules in Python (``_normalize_style`` in
 * ``backend/app/services/tenant/files_spreadsheet.py``): keep the two in step.
 */

import type { CSSProperties } from "react";

import type { Theme } from "@/api/generated/initiativeAPI.schemas";
import { fontFamily, fontName } from "@/ui/fonts";
import { BRAND_FONT_ROLES, type BrandFontRole, brandFamily, host } from "@/ui/host";
import { colorCss, colorHex, colorInk, isPresetColor } from "@/ui/lib/colors";
import { isLongerThan } from "@/ui/lib/cut";
import { isThemeColor, themeHex } from "@/ui/lib/theme-colors";

export type CellAlign = "left" | "center" | "right";
export type CellVAlign = "top" | "middle" | "bottom";

/** ``none`` is a side with its line taken off, where an absent one shows the
 *  surface's default grid. */
export type BorderLineStyle = "thin" | "medium" | "thick" | "dashed" | "dotted" | "double" | "none";

/** The line styles a border can be drawn in, in the order a menu offers them. */
export const BORDER_LINE_STYLES: readonly Exclude<BorderLineStyle, "none">[] = [
  "thin",
  "medium",
  "thick",
  "dashed",
  "dotted",
  "double",
];

export interface BorderEdge {
  style: BorderLineStyle;
  /** A preset's name or ``#rrggbb`` (lowercase, validated). */
  color: string;
}

/** A side with its line taken off. */
export const NO_LINE: BorderEdge = { style: "none", color: "#000000" };

export type BorderSide = "top" | "right" | "bottom" | "left";

const BORDER_SIDES: readonly BorderSide[] = ["top", "right", "bottom", "left"];

/** Per-edge borders; an absent edge means "no custom border" (the
 *  default grid line shows through). */
export type CellBorder = Partial<Record<BorderSide, BorderEdge>>;

export interface CellStyle {
  bold?: boolean;
  italic?: boolean;
  underline?: boolean;
  strike?: boolean;
  /** A preset's name or ``#rrggbb`` (lowercase, validated). */
  color?: string;
  /** A preset's name, ``#rrggbb`` or ``#rrggbbaa`` (lowercase, validated). */
  fill?: string;
  align?: CellAlign;
  /** Vertical alignment; absent is the surface's own default. */
  valign?: CellVAlign;
  /** Font size in px (the unit of widths and heights too); converted
   *  to and from points on an xlsx round trip. */
  fontSize?: number;
  /** A font by name: one the app offers (``host.fonts``), the community's font
   *  for a role (``brand:<role>``), or any other a workbook or a paste
   *  brought in, drawn where the device has it. */
  fontFamily?: string;
  border?: CellBorder;
  /** A cell style's name (`host.cellStyles`): its look, which the rest of
   *  this draws over. */
  style?: string;
}

/** A cell style: its name, the gallery group it is in, and what it sets. */
export interface CellStyleSpec {
  name: string;
  group: string;
  look: CellStyle;
}

const MIN_FONT_SIZE = 6;
const MAX_FONT_SIZE = 96;
const MAX_FONT_NAME = 64;

const HEX_COLOR_RE = /^#[0-9a-fA-F]{6}$/;
const HEX_ALPHA_COLOR_RE = /^#[0-9a-fA-F]{8}$/;
const SHORT_HEX_COLOR_RE = /^#[0-9a-fA-F]{3}$/;
const ALIGN_VALUES: ReadonlySet<string> = new Set(["left", "center", "right"]);
const VALIGN_VALUES: ReadonlySet<string> = new Set(["top", "middle", "bottom"]);

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const cellStyleOf = (name: string | undefined): CellStyleSpec | undefined =>
  name ? host.cellStyles.find((spec) => spec.name === name) : undefined;

/**
 * What picking a cell style changes: the selection's formatting becomes the
 * style's look, under the style's name, as Excel sets it. Normal clears to
 * plain. A number format is not part of the look, so it stays.
 */
export const pickCellStyle = (name: string): Partial<CellStyle> => {
  const cleared: Record<keyof CellStyle, undefined> = {
    bold: undefined,
    italic: undefined,
    underline: undefined,
    strike: undefined,
    color: undefined,
    fill: undefined,
    align: undefined,
    valign: undefined,
    fontSize: undefined,
    fontFamily: undefined,
    border: undefined,
    style: undefined,
  };
  return { ...cleared, ...cellStyleOf(name)?.look, style: name };
};

/** A color as it is kept, in lower case: a preset's name, a theme color or
 *  ``#rrggbb``, and with ``alpha`` (a fill) also ``#rrggbbaa``; undefined for
 *  anything else. */
const styleColor = (value: unknown, alpha = false): string | undefined => {
  if (typeof value !== "string") return undefined;
  const color = value.trim().toLowerCase();
  if (isPresetColor(color) || isThemeColor(color) || HEX_COLOR_RE.test(color)) return color;
  return alpha && HEX_ALPHA_COLOR_RE.test(color) ? color : undefined;
};

/** Sanitize a {@link CellStyle}. Unknown keys stripped; bad values drop
 *  their key. Explicit booleans (``false`` included) are kept so a cell can
 *  turn off what its row or column turns on. */
export const sanitizeStyle = (value: unknown): CellStyle | undefined => {
  if (!isRecord(value)) return undefined;
  const out: CellStyle = {};
  if (typeof value.bold === "boolean") out.bold = value.bold;
  if (typeof value.italic === "boolean") out.italic = value.italic;
  if (typeof value.underline === "boolean") out.underline = value.underline;
  if (typeof value.strike === "boolean") out.strike = value.strike;
  const color = styleColor(value.color);
  if (color) out.color = color;
  const fill = styleColor(value.fill, true);
  if (fill) out.fill = fill;
  if (typeof value.align === "string" && ALIGN_VALUES.has(value.align))
    out.align = value.align as CellAlign;
  if (typeof value.valign === "string" && VALIGN_VALUES.has(value.valign))
    out.valign = value.valign as CellVAlign;
  if (typeof value.fontSize === "number" && Number.isInteger(value.fontSize))
    out.fontSize = Math.max(MIN_FONT_SIZE, Math.min(value.fontSize, MAX_FONT_SIZE));
  const font = value.fontFamily;
  if (
    typeof font === "string" &&
    font.trim() &&
    !isLongerThan(font, MAX_FONT_NAME) &&
    // Nothing that would end the name where CSS quotes it.
    ![...font].some((ch) => ch < " " || ch === '"' || ch === "\\" || ch === "\u007f")
  )
    out.fontFamily = font;
  const border = sanitizeBorder(value.border);
  if (border) out.border = border;
  if (typeof value.style === "string" && cellStyleOf(value.style)) out.style = value.style;
  return Object.keys(out).length > 0 ? out : undefined;
};

const sanitizeBorderEdge = (value: unknown): BorderEdge | undefined => {
  if (!isRecord(value)) return undefined;
  if (typeof value.style !== "string" || !Object.hasOwn(BORDER_CSS, value.style)) return undefined;
  const color = styleColor(value.color);
  return color ? { style: value.style as BorderLineStyle, color } : undefined;
};

/** Sanitize a {@link CellBorder}. Each edge is independent — a bad edge
 *  is dropped, not the whole border; no valid edge → ``undefined``. */
const sanitizeBorder = (value: unknown): CellBorder | undefined => {
  if (!isRecord(value)) return undefined;
  const out: CellBorder = {};
  for (const side of BORDER_SIDES) {
    const edge = sanitizeBorderEdge(value[side]);
    if (edge) out[side] = edge;
  }
  return Object.keys(out).length > 0 ? out : undefined;
};

// Custom edges set an inline border, which overrides the surface's default
// grid line on that side; absent edges fall through to it.
const BORDER_CSS: Record<BorderLineStyle, string> = {
  thin: "1px solid",
  medium: "2px solid",
  thick: "3px solid",
  dashed: "1px dashed",
  dotted: "1px dotted",
  // ``double`` needs >=3px to actually render two lines.
  double: "3px double",
  none: "0 none",
};

/** The CSS that draws one line. */
export const borderCss = ({ style, color }: BorderEdge): string =>
  `${BORDER_CSS[style]} ${colorCss(color)}`;

const BORDER_CSS_PROPERTY = {
  top: "borderTop",
  right: "borderRight",
  bottom: "borderBottom",
  left: "borderLeft",
} as const;

const VALIGN_FLEX: Record<CellVAlign, string> = {
  top: "flex-start",
  middle: "center",
  bottom: "flex-end",
};

/** The brand role a cell's font names as ``brand:<role>``. */
export const cellBrandRole = (fontFamily: string): BrandFontRole | undefined =>
  BRAND_FONT_ROLES.find((role) => fontFamily === `brand:${role}`);

/** Inline CSS for a {@link CellStyle}, carrying only the keys it sets so it
 *  can be spread over a cell's own positioning. Vertical alignment is written
 *  for a table cell and for a flex box alike, so the same CSS draws a grid's
 *  cell and an HTML table's. */
export const styleToCss = (style: CellStyle): CSSProperties => {
  const css: CSSProperties = {};
  if (style.bold) css.fontWeight = 600;
  if (style.italic) css.fontStyle = "italic";
  if (style.underline || style.strike) {
    css.textDecorationLine = [
      style.underline ? "underline" : null,
      style.strike ? "line-through" : null,
    ]
      .filter(Boolean)
      .join(" ");
  }
  if (style.color) css.color = colorCss(style.color);
  if (style.fill) css.backgroundColor = colorCss(style.fill);
  if (style.align) css.textAlign = style.align;
  if (style.valign) {
    css.verticalAlign = style.valign;
    css.alignItems = VALIGN_FLEX[style.valign];
  }
  if (style.fontSize) css.fontSize = `${style.fontSize}px`;
  if (style.fontFamily) {
    const role = cellBrandRole(style.fontFamily);
    css.fontFamily = role ? brandFamily(role) : fontFamily(style.fontFamily);
  }
  for (const side of BORDER_SIDES) {
    const edge = style.border?.[side];
    if (edge) css[BORDER_CSS_PROPERTY[side]] = borderCss(edge);
  }
  return css;
};

/** The text that reads on a cell's fill, for text with no color of its own.
 *  On a see-through one it is worked out as it is drawn, from the fill over the
 *  page. It is for drawing alone: it is not in {@link styleToCss}, so a copied
 *  cell does not carry it as if somebody had picked it. */
export const cellInk = ({ fill }: CellStyle): string | undefined => {
  if (!fill?.startsWith("#") || fill.length !== 9) return colorInk(fill);
  const opacity = Math.round((Number.parseInt(fill.slice(7), 16) / 255) * 100);
  const shown = `color-mix(in srgb, ${fill.slice(0, 7)} ${opacity}%, var(--background))`;
  return `oklch(from ${shown} clamp(0.2, (0.6 - l) * 1000000, 1) 0 0)`;
};

/** ``style`` for HTML that leaves the app, which has no theme to draw it in:
 *  each color as the hex it draws on a light page or in the file's `theme`,
 *  and a theme's font by its name. */
export const portableStyle = (style: CellStyle, theme?: Theme | null): CellStyle => {
  const hex = (color: string | undefined) =>
    (color && theme && themeHex(color, theme)) || colorHex(color);
  const role = style.fontFamily ? cellBrandRole(style.fontFamily) : undefined;
  const out: CellStyle = {
    ...style,
    color: hex(style.color),
    fill: hex(style.fill),
    fontFamily: role && theme ? theme.fonts[role] : style.fontFamily,
    style: undefined,
  };
  if (style.border) {
    out.border = Object.fromEntries(
      Object.entries(style.border).map(([side, edge]) => [
        side,
        { ...edge, color: hex(edge.color) ?? edge.color },
      ])
    );
  }
  return sanitizeStyle(out) ?? {};
};

/** A CSS colour as ``#rrggbb``: hex, or the ``rgb()`` form a browser reads
 *  inline colours back as. A transparent or named colour reads as none. */
export const cssColorToHex = (value: string): string | undefined => {
  const color = value.trim().toLowerCase();
  if (HEX_COLOR_RE.test(color)) return color;
  if (SHORT_HEX_COLOR_RE.test(color))
    return `#${[...color.slice(1)].map((digit) => digit + digit).join("")}`;
  const open = color.indexOf("(");
  const name = color.slice(0, open);
  if ((name !== "rgb" && name !== "rgba") || !color.endsWith(")")) return undefined;
  const parts = color
    .slice(open + 1, -1)
    .split(/[\s,/]+/)
    .filter(Boolean);
  const channels = parts.slice(0, 3).map(Number);
  if (channels.length !== 3 || channels.some((n) => !Number.isFinite(n))) return undefined;
  if (parts[3] !== undefined && Number.parseFloat(parts[3]) === 0) return undefined;
  return `#${channels
    .map((n) =>
      Math.max(0, Math.min(255, Math.round(n)))
        .toString(16)
        .padStart(2, "0")
    )
    .join("")}`;
};

/** A CSS length in px, from ``px`` or the ``pt`` office suites copy. */
const cssPx = (value: string): number | undefined => {
  const number = Number.parseFloat(value);
  if (!Number.isFinite(number)) return undefined;
  return value.endsWith("pt") ? (number * 4) / 3 : number;
};

const BORDER_WIDTH_KEYWORDS: Record<string, number> = { thin: 1, medium: 3, thick: 5 };

const borderFromCss = (css: CSSStyleDeclaration, side: BorderSide): BorderEdge | undefined => {
  const line = css.getPropertyValue(`border-${side}-style`);
  if (!line) return undefined;
  const widthCss = css.getPropertyValue(`border-${side}-width`);
  const width = BORDER_WIDTH_KEYWORDS[widthCss] ?? cssPx(widthCss) ?? 1;
  // Google Docs takes a line off by making it 0pt wide.
  if (line === "none" || line === "hidden" || width === 0) return NO_LINE;
  const style: BorderLineStyle =
    line === "dashed" || line === "dotted" || line === "double"
      ? line
      : width < 1.5
        ? "thin"
        : width < 2.5
          ? "medium"
          : "thick";
  const color = cssColorToHex(css.getPropertyValue(`border-${side}-color`)) ?? "#000000";
  return { style, color };
};

/** The {@link CellStyle} an element's inline CSS describes: the inverse of
 *  {@link styleToCss}, reading what other apps write as well (``bold``,
 *  points, ``rgb()``), for a cell pasted in. */
export const styleFromCss = (css: CSSStyleDeclaration): CellStyle | undefined => {
  const weight = css.fontWeight;
  const decoration = css.textDecorationLine || css.textDecoration || "";
  const size = cssPx(css.fontSize);
  const border: CellBorder = {};
  for (const side of BORDER_SIDES) {
    const edge = borderFromCss(css, side);
    if (edge) border[side] = edge;
  }
  // Other apps write their default black text and white fill on every cell;
  // kept, they would hold each cell to them whatever the theme.
  const color = cssColorToHex(css.color);
  const fill = cssColorToHex(css.backgroundColor);
  return sanitizeStyle({
    bold: weight === "bold" || weight === "bolder" || Number(weight) >= 600 || undefined,
    italic: css.fontStyle === "italic" || css.fontStyle === "oblique" || undefined,
    underline: decoration.includes("underline") || undefined,
    strike: decoration.includes("line-through") || undefined,
    color: color === "#000000" ? undefined : color,
    fill: fill === "#ffffff" ? undefined : fill,
    align: css.textAlign,
    valign: css.verticalAlign,
    fontSize: size === undefined ? undefined : Math.round(size),
    fontFamily: css.fontFamily ? fontName(css.fontFamily) : undefined,
    border,
  });
};

/** Whether a cell sets a line of its own on `side`. */
export const hasLine = (border: CellBorder | undefined, side: BorderSide): boolean =>
  (border?.[side] ?? NO_LINE).style !== "none";

/** What a border choice draws over a block of cells: every side, the box round
 *  the block, the lines inside it (or only those across, or down), one edge of
 *  the block, or none. */
export type BorderPreset =
  | "all"
  | "outer"
  | "inside"
  | "insideHorizontal"
  | "insideVertical"
  | "none"
  | BorderSide;

/** The sides of one cell a preset is drawn on, the cell lying on the block's
 *  edges `onEdge`. */
const presetSides = (preset: BorderPreset, onEdge: Record<BorderSide, boolean>): BorderSide[] =>
  BORDER_SIDES.filter((side) => {
    const across = side === "top" || side === "bottom";
    switch (preset) {
      case "all":
      case "none":
        return true;
      case "outer":
        return onEdge[side];
      case "inside":
        return !onEdge[side];
      case "insideHorizontal":
        return across && !onEdge[side];
      case "insideVertical":
        return !across && !onEdge[side];
      default:
        return side === preset && onEdge[side];
    }
  });

/** One cell of a block: its border, and which of the block's edges it is on. */
export interface BlockCell {
  border: CellBorder | undefined;
  onEdge: Record<BorderSide, boolean>;
}

/**
 * Whether choosing `preset` draws its lines or takes them off, decided once
 * for the whole block. Every side and the box always draw; the others turn
 * off where the first cell they touch has them already.
 */
export const presetDraws = (preset: BorderPreset, cells: Iterable<BlockCell>): boolean => {
  if (preset === "all" || preset === "outer") return true;
  if (preset === "none") return false;
  for (const { border, onEdge } of cells) {
    const [side] = presetSides(preset, onEdge);
    if (side) return !hasLine(border, side);
  }
  return true;
};

/**
 * The border one cell of a block takes when `preset` is drawn in `edge`, or
 * taken off (`draws`, from {@link presetDraws}). The sides it is not about are
 * kept, but for the box round the block, which clears the lines inside it. A
 * side taken off is left as `off`: absent on a spreadsheet, whose grid shows
 * there, and {@link NO_LINE} in a document, whose grid is the table's lines.
 */
export const borderAfterPreset = (
  preset: BorderPreset,
  edge: BorderEdge,
  { border, onEdge }: BlockCell,
  draws: boolean,
  off?: BorderEdge
): CellBorder | undefined => {
  const next: CellBorder = { ...border };
  for (const side of presetSides(preset, onEdge)) {
    if (draws) next[side] = edge;
    else if (off) next[side] = off;
    else delete next[side];
  }
  if (preset === "outer") {
    for (const side of BORDER_SIDES) {
      if (!onEdge[side] && hasLine(border, side)) delete next[side];
    }
  }
  return Object.keys(next).length > 0 ? next : undefined;
};

/** The sides of one cell a preset takes lines off. */
export const clearedSides = (
  preset: BorderPreset,
  onEdge: Record<BorderSide, boolean>,
  draws: boolean
): BorderSide[] => (draws ? [] : presetSides(preset, onEdge));
