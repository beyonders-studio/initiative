/**
 * The preset shapes, in the groups and order of `@quirekit/drawing-geometry`'s
 * catalog, named from the locale files.
 */

import { drawingShapeCatalog } from "@quirekit/drawing-geometry";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { Input } from "@/ui/input";
import { commandFilter } from "@/ui/lib/fuzzyMatch";
import { RECENT_PLACES, readRecent, remember } from "@/ui/lib/recent";
import { useRovingFocus } from "@/ui/lib/rovingFocus";
import { cn } from "@/ui/lib/utils";
import { drawPreset, isOpenPresetShape, isPresetShape, type PresetShape } from "@/ui/preset-shapes";

const RECENT_KEY = "initiative.recentShapes";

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

/**
 * The gallery: a search over the shapes' names, the shapes picked here last
 * while nothing is searched for, then every shape under its group's name,
 * `value` marked. The search and the Recent row stay in view while the groups
 * scroll. A picture is cut to any shape but the lines and connectors, which
 * `isOpenPresetShape` marks open, so those are offered with `withOpen` alone.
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
  const roving = useRovingFocus<HTMLDivElement>();
  const id = useId();
  const [search, setSearch] = useState("");
  const offered = (shape: PresetShape) => withOpen || !isOpenPresetShape(shape);
  const name = (shape: PresetShape) => t(`presetShapes.names.${shape}`);
  const [recent] = useState(() =>
    readRecent(RECENT_KEY).filter(isPresetShape).filter(offered).slice(0, RECENT_PLACES)
  );
  const query = search.trim();
  const groups = drawingShapeCatalog
    .map(({ id: group, items }) => ({
      group,
      shapes: items
        .map(([shape]) => shape)
        .filter((shape) => offered(shape) && (!query || commandFilter(name(shape), query) > 0)),
    }))
    .filter(({ shapes }) => shapes.length > 0);

  const cell = (shape: PresetShape) => (
    <button
      key={shape}
      type="button"
      aria-label={name(shape)}
      title={name(shape)}
      aria-pressed={value === shape}
      onClick={() => {
        remember(RECENT_KEY, shape);
        onPick(shape);
      }}
      className={cn(
        "grid size-7 place-items-center rounded-sm text-foreground outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
        value === shape && "bg-accent ring-2 ring-primary ring-inset"
      )}
    >
      <ShapeIcon shape={shape} width={18} height={14} />
    </button>
  );
  const section = (key: string, heading: string, shapes: PresetShape[]) => (
    <div key={key} role="group" aria-labelledby={`${id}-${key}`} className="grid gap-1">
      <p id={`${id}-${key}`} className="font-medium text-muted-foreground text-xs">
        {heading}
      </p>
      <div className="flex flex-wrap">{shapes.map(cell)}</div>
    </div>
  );

  return (
    <div className="flex max-h-96 w-72 flex-col gap-2">
      <Input
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        placeholder={t("presetShapes.find")}
        aria-label={t("presetShapes.find")}
        autoFocus
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") {
            event.preventDefault();
            roving.root?.querySelector<HTMLElement>('[tabindex="0"]')?.focus();
          }
          // A menu it sits in would take typed letters to jump between its
          // entries; Escape still closes it.
          if (event.key !== "Escape") event.stopPropagation();
        }}
      />
      <div {...roving.props} className="flex min-h-0 flex-col gap-2">
        {/* Searching, only what matches shows, so ArrowDown reaches a match. */}
        {recent.length && !query ? section("recent", t("presetShapes.recent"), recent) : null}
        <div className="grid min-h-0 gap-2 overflow-y-auto">
          {groups.length ? (
            groups.map(({ group, shapes }) =>
              section(group, t(`presetShapes.groups.${group}`), shapes)
            )
          ) : (
            <p className="py-4 text-center text-muted-foreground text-sm">
              {t("presetShapes.noMatch")}
            </p>
          )}
        </div>
      </div>
    </div>
  );
};
