/**
 * The preset shapes, in the groups and order of `@quirekit/drawing-geometry`'s
 * catalog, named from the locale files.
 */

import { drawingShapeCatalog } from "@quirekit/drawing-geometry";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { Gallery } from "@/ui/gallery";
import { cn } from "@/ui/lib/utils";
import { drawPreset, isOpenPresetShape, type PresetShape } from "@/ui/preset-shapes";

/** A shape drawn small, in the text's color. */
export const ShapeIcon = ({
  shape,
  width = 22,
  height = 18,
  className,
}: {
  shape: PresetShape;
  width?: number;
  height?: number;
  className?: string;
}) => (
  <svg
    viewBox={`-1 -1 ${width + 2} ${height + 2}`}
    width={width + 2}
    height={height + 2}
    aria-hidden
    className={cn("overflow-visible", className)}
  >
    {drawPreset(shape, width, height).paths.map((path, index) => (
      <path
        key={index}
        d={path.d}
        fill={path.fill === "none" ? "none" : "currentColor"}
        fillOpacity={path.fill.startsWith("darken") ? 0.35 : 0.15}
        stroke={path.stroke ? "currentColor" : "none"}
        strokeWidth={1}
        strokeLinejoin="round"
      />
    ))}
  </svg>
);

/** What a group's button shows where its first shape looks like another's. */
const SIGNS: Partial<Record<string, PresetShape>> = {
  flowchart: "flowChartDecision",
  stars: "star5",
  callouts: "wedgeEllipseCallout",
  buttons: "actionButtonHome",
};

/**
 * Every shape in a `Gallery`, `value` marked. A picture is cut to any shape but
 * the lines and connectors, which `isOpenPresetShape` marks open, so those are
 * offered with `withOpen` alone.
 */
export const ShapeGallery = ({
  value,
  onPick,
  withOpen = false,
}: {
  value: PresetShape | null;
  onPick: (shape: PresetShape) => void;
  withOpen?: boolean;
}) => {
  const { t } = useTranslation("ui");
  const groups = useMemo(
    () =>
      drawingShapeCatalog
        .map(({ id, items }) => ({
          id,
          label: t(`presetShapes.groups.${id}`),
          items: items
            .map(([shape]) => shape)
            .filter((shape) => withOpen || !isOpenPresetShape(shape)),
          sign: SIGNS[id],
        }))
        .filter(({ items }) => items.length > 0),
    [t, withOpen]
  );
  return (
    <Gallery
      groups={groups}
      value={value}
      recentKey="initiative.recentShapes"
      words={{
        find: t("presetShapes.find"),
        noMatch: t("presetShapes.noMatch"),
        recent: t("gallery.recent"),
        all: t("presetShapes.all"),
        jump: t("gallery.jump"),
      }}
      nameOf={(shape) => t(`presetShapes.names.${shape}`)}
      draw={(shape) => <ShapeIcon shape={shape} width={18} height={14} />}
      onPick={onPick}
    />
  );
};
