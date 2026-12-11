/**
 * DrawingML's preset shapes (ECMA-376), drawn at a size: each path as SVG
 * path data, which an SVG `<path>` and a canvas `Path2D` both draw, and where
 * the shape's text goes. `@quirekit/drawing-geometry` works out the
 * standard's formulas; a path written in its own units is scaled to the size.
 */

import {
  type DrawingLineEnd,
  type DrawingPathFill,
  type DrawingPresetName,
  type DrawingShapeSegment,
  isLineDrawingPreset,
  readDrawingAdjustments,
  resolveDrawingAdjustmentHandles,
  resolveDrawingLinePath,
  resolveDrawingPreset,
  solveDrawingAdjustment,
} from "@quirekit/drawing-geometry";

export {
  type DrawingPresetName as PresetShape,
  isDrawingPreset as isPresetShape,
  isLineDrawingPreset as isLinePresetShape,
  isOpenDrawingPreset as isOpenPresetShape,
} from "@quirekit/drawing-geometry";

export interface DrawnPath {
  /** SVG path data. */
  d: string;
  /** How it is filled: as the shape's fill, not at all, or the fill made
   *  lighter or darker (a cube's sides, a folded corner). */
  fill: DrawingPathFill;
  stroke: boolean;
}

export interface DrawnShape {
  paths: DrawnPath[];
  /** A line's arrowheads, in the outline's color: filled, or drawn as lines
   *  of the outline's width. */
  markers: { d: string; paint: "fill" | "stroke" }[];
  /** Where text goes, in the shape's own pixels. */
  text: { left: number; top: number; right: number; bottom: number };
  /** All it draws, its outline and arrowheads with it, from its corner. */
  bounds: { x: number; y: number; width: number; height: number };
}

export interface DrawOptions {
  /** Its form: the values of its preset's guides; those it has not, or not
   *  as numbers it can use, are left out. */
  adjustments?: Readonly<Record<string, number>>;
  /** A line's or a connector's arrowheads, at its start and its end. */
  headEnd?: DrawingLineEnd | null;
  tailEnd?: DrawingLineEnd | null;
  /** The outline's width, in px. */
  strokeWidth?: number;
  flipHorizontal?: boolean;
  flipVertical?: boolean;
}

const n = (value: number) => Math.round(value * 100) / 100;

/** The guides of `shape`'s form that are its preset's, as numbers it can use;
 *  none if any is not. */
export const formOf = (shape: DrawingPresetName, adjustments: unknown = {}) =>
  readDrawingAdjustments(shape, adjustments) ?? {};

const pathData = (
  segments: readonly DrawingShapeSegment[],
  place: (point: { x: number; y: number }) => { x: number; y: number },
  points: { x: number; y: number }[]
) => {
  const at = (point: { x: number; y: number }) => {
    const placed = place(point);
    points.push(placed);
    return `${n(placed.x)} ${n(placed.y)}`;
  };
  return segments
    .map((segment) => {
      switch (segment.kind) {
        case "move-to":
          return `M${at(segment.point)}`;
        case "line-to":
          return `L${at(segment.point)}`;
        case "quadratic-curve-to":
          return `Q${at(segment.control)} ${at(segment.point)}`;
        case "bezier-curve-to":
          return `C${at(segment.control1)} ${at(segment.control2)} ${at(segment.point)}`;
        default:
          return "Z";
      }
    })
    .join("");
};

/** `shape` drawn `width` by `height` px, formed, outlined and flipped as
 *  `options` say. */
export const drawPreset = (
  shape: DrawingPresetName,
  width: number,
  height: number,
  options: DrawOptions = {}
): DrawnShape => {
  const { strokeWidth = 1.5, flipHorizontal = false, flipVertical = false } = options;
  const adjustments = formOf(shape, options.adjustments);
  const { paths, textRect } = resolveDrawingPreset(shape, width, height, adjustments);
  const flipX = (x: number) => (flipHorizontal ? width - x : x);
  const flipY = (y: number) => (flipVertical ? height - y : y);
  const text = {
    left: textRect.left * width,
    top: textRect.top * height,
    right: textRect.right * width,
    bottom: textRect.bottom * height,
  };
  if (shape === "pie") {
    // The standard names the pie's text top and right the wrong way round.
    [text.top, text.right] = [textRect.right * width, textRect.top * height];
  }
  [text.left, text.right] = [flipX(text.left), flipX(text.right)].sort((a, b) => a - b);
  [text.top, text.bottom] = [flipY(text.top), flipY(text.bottom)].sort((a, b) => a - b);
  const points: { x: number; y: number }[] = [
    { x: 0, y: 0 },
    { x: width, y: height },
  ];
  const ink = (x: number, y: number, right: number, bottom: number) => ({
    x,
    y,
    width: right - x,
    height: bottom - y,
  });
  if (isLineDrawingPreset(shape)) {
    // A line is drawn by its ends: flipped, it runs the other way, and its
    // arrowheads go where its ends now are.
    const line = resolveDrawingLinePath(shape, width, height, {
      strokeWidth,
      adjustments,
      flipHorizontal,
      flipVertical,
      headEnd: options.headEnd ?? undefined,
      tailEnd: options.tailEnd ?? undefined,
    });
    const own = ({ x, y }: { x: number; y: number }) => ({ x, y });
    const { x, y, width: across, height: down } = line.bounds;
    return {
      paths: [{ d: pathData(line.segments, own, points), fill: "none", stroke: true }],
      markers: line.markers.map((marker) => ({
        d: pathData(marker.segments, own, []),
        paint: marker.paint,
      })),
      text,
      bounds: ink(
        Math.min(x, 0),
        Math.min(y, 0),
        Math.max(x + across, width),
        Math.max(y + down, height)
      ),
    };
  }
  const drawn = paths.map((path) => ({
    d: pathData(
      path.segments,
      ({ x, y }) => ({ x: flipX((x * width) / path.width), y: flipY((y * height) / path.height) }),
      points
    ),
    fill: path.fillMode,
    stroke: path.stroke,
  }));
  // Every point, curves' control points with them, which hold the curves.
  const xs = points.map(({ x }) => x);
  const ys = points.map(({ y }) => y);
  const pad = strokeWidth / 2;
  return {
    paths: drawn,
    markers: [],
    text,
    bounds: ink(
      Math.min(...xs) - pad,
      Math.min(...ys) - pad,
      Math.max(...xs) + pad,
      Math.max(...ys) + pad
    ),
  };
};

type Point = { x: number; y: number };

/** Where the handles that change `shape`'s form are, flipped as it is. */
export const formHandles = (
  shape: DrawingPresetName,
  width: number,
  height: number,
  options: DrawOptions = {}
): Point[] =>
  resolveDrawingAdjustmentHandles(shape, width, height, formOf(shape, options.adjustments)).map(
    ({ position: { x, y } }) => ({
      x: options.flipHorizontal ? width - x : x,
      y: options.flipVertical ? height - y : y,
    })
  );

/** `shape`'s form with its handle `index` moved as near `point` as the form
 *  goes, in the whole numbers DrawingML keeps. */
export const formTo = (
  shape: DrawingPresetName,
  width: number,
  height: number,
  options: DrawOptions,
  index: number,
  point: Point
): Record<string, number> => {
  const solved = solveDrawingAdjustment({
    preset: shape,
    width,
    height,
    adjustments: formOf(shape, options.adjustments),
    handle: index,
    point: {
      x: options.flipHorizontal ? width - point.x : point.x,
      y: options.flipVertical ? height - point.y : point.y,
    },
  });
  return Object.fromEntries(
    Object.entries(solved).map(([guide, value]) => [guide, Math.round(value)])
  );
};
