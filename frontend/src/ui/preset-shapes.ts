/**
 * DrawingML's preset shapes (ECMA-376), drawn at a size: each path as SVG
 * path data, which an SVG `<path>` and a canvas `Path2D` both draw, and where
 * the shape's text goes. `@quirekit/drawing-geometry` works out the
 * standard's formulas; a path written in its own units is scaled to the size.
 */

import {
  type DrawingGeometryPoint,
  type DrawingPathFill,
  type DrawingPresetName,
  resolveDrawingPreset,
} from "@quirekit/drawing-geometry";

export {
  type DrawingPresetName as PresetShape,
  isDrawingPreset as isPresetShape,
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
  /** Where text goes, in the shape's own pixels. */
  text: { left: number; top: number; right: number; bottom: number };
}

const n = (value: number) => Math.round(value * 100) / 100;

/** `shape` drawn `width` by `height` px. */
export const drawPreset = (shape: DrawingPresetName, width: number, height: number): DrawnShape => {
  const { paths, textRect } = resolveDrawingPreset(shape, width, height);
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
  return {
    paths: paths.map((path) => {
      const at = ({ x, y }: DrawingGeometryPoint) =>
        `${n((x * width) / path.width)} ${n((y * height) / path.height)}`;
      return {
        d: path.segments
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
          .join(""),
        fill: path.fillMode,
        stroke: path.stroke,
      };
    }),
    text,
  };
};
