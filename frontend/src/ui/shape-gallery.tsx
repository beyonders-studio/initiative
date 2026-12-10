/**
 * The preset shapes, in the groups and order of `@quirekit/drawing-geometry`'s
 * catalog, named from the locale files.
 */

import { drawingShapeCatalog } from "@quirekit/drawing-geometry";
import { useId } from "react";
import { useTranslation } from "react-i18next";

import { useRovingFocus } from "@/ui/lib/rovingFocus";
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

/** The gallery: every shape under its group's name, `value` marked. A
 *  picture is cut to a closed shape only, so it is offered the open ones (the
 *  lines, an arc, the brackets) with `withOpen` alone. */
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
  const roving = useRovingFocus<HTMLDivElement>();
  const id = useId();
  return (
    <div {...roving.props} className="grid gap-3">
      {drawingShapeCatalog.map(({ id: group, items }) => {
        const shapes = items
          .map(([shape]) => shape)
          .filter((shape) => withOpen || !isOpenPresetShape(shape));
        return shapes.length ? (
          <div key={group} role="group" aria-labelledby={`${id}-${group}`} className="grid gap-1">
            <p id={`${id}-${group}`} className="font-medium text-muted-foreground text-xs">
              {t(`presetShapes.groups.${group}`)}
            </p>
            <div className="flex flex-wrap gap-0.5">
              {shapes.map((shape) => (
                <button
                  key={shape}
                  type="button"
                  aria-label={t(`presetShapes.names.${shape}`)}
                  title={t(`presetShapes.names.${shape}`)}
                  aria-pressed={value === shape}
                  onClick={() => onPick(shape)}
                  className={cn(
                    "grid size-8 place-items-center rounded-sm text-foreground outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring",
                    value === shape && "bg-accent ring-2 ring-primary"
                  )}
                >
                  <ShapeIcon shape={shape} />
                </button>
              ))}
            </div>
          </div>
        ) : null;
      })}
    </div>
  );
};
