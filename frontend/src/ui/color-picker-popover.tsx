import { CheckIcon, PlusIcon } from "lucide-react";
import {
  type KeyboardEvent,
  lazy,
  type ReactNode,
  Suspense,
  useCallback,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { useFieldControl } from "@/ui/field";
import { host, useBrand } from "@/ui/host";
import { fieldClass } from "@/ui/input";
import { colorCss, colorHex, colorInk, isPresetColor } from "@/ui/lib/colors";
import { RECENT_PLACES, readRecent, remember } from "@/ui/lib/recent";
import {
  ACCENT_ROLES,
  isThemeColor,
  parseThemeColor,
  themeColor,
  themeHex,
} from "@/ui/lib/theme-colors";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/ui/tabs";
import { type FileTheme, themeVariables, useFileTheme } from "@/ui/theme";

// The Custom tab's field and sliders load when it first opens.
const ColorPickerPanel = lazy(() =>
  import("@/ui/shadcn-io/color-picker").then((module) => ({ default: module.ColorPickerPanel }))
);

/** The Colors grid: two full rows of eight, No color first. */
const GRID_PLACES = 16;
const RECENT_KEY = "initiative.recentColors";

/** One color a picker offers, as it is kept, and what it is called. */
export interface ColorSwatch {
  value: string;
  label: string;
}

const sameColor = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

/** What the pickers call a kept color: No color, a preset's name, a theme
 *  color by its role and step, the brand color it is, or its hex. */
const useColorLabel = () => {
  const { t } = useTranslation("ui");
  const brand = useBrand();
  return useCallback(
    (value: string): string => {
      if (!value) return t("colorPicker.none");
      if (isPresetColor(value)) {
        return t(`colorPicker.presets.${value}` as never, { defaultValue: value }) as string;
      }
      const themed = parseThemeColor(value);
      if (themed) {
        const name = t(`themeRole.${themed.role}`);
        const percent = Math.round(Math.abs(themed.share) * 100);
        if (!percent) return name;
        return t(themed.share > 0 ? "colorPicker.lighter" : "colorPicker.darker", {
          role: name,
          percent,
        });
      }
      const role = brand?.colors.find((color) => sameColor(color.value, value))?.role;
      return role
        ? t("colorPicker.brandColor", { role: t(`brandRole.${role}`), color: value.toUpperCase() })
        : value.toUpperCase();
    },
    [t, brand]
  );
};

/** A stored color as a hex: a theme color from the file's theme. */
const hexOf = (value: string, fileTheme: FileTheme | null): string | undefined =>
  (fileTheme && themeHex(value, fileTheme.theme)) ?? colorHex(value);

/**
 * The colors every picker offers, in its order: No color (unless the color
 * is `required`), the community's brand colors, then as many presets as fill
 * two rows of eight. The presets
 * the brand leaves room for are the most wanted (`host.presets.colors` is in
 * that order), shown in `host.presets.order`. In a document or a spreadsheet
 * the brand's colors are in the Theme block instead.
 */
export const useColorSwatches = (required = false): ColorSwatch[] => {
  const { t } = useTranslation("ui");
  const brand = useBrand();
  const inFile = useFileTheme() !== null;
  const label = useColorLabel();
  return useMemo(() => {
    const brandColors = inFile ? [] : (brand?.colors ?? []);
    const { colors, order } = host.presets;
    const none = required ? [] : [{ value: "", label: label("") }];
    const presets = colors
      .slice(0, Math.max(0, GRID_PLACES - none.length - brandColors.length))
      .map((preset) => preset.name)
      .sort((a, b) => order.indexOf(a) - order.indexOf(b));
    return [
      ...none,
      // Each by its own role, though two roles share a color.
      ...brandColors.map(({ role, value }) => ({
        value,
        label: t("colorPicker.brandColor", {
          role: t(`brandRole.${role}`),
          color: value.toUpperCase(),
        }),
      })),
      ...presets.map((name) => ({ value: name, label: label(name) })),
    ];
  }, [t, brand, inFile, label, required]);
};

/** The file theme's colors as Office's picker lays them out: the colors
 *  across, and under each its five steps. */
const useThemeSwatches = (fileTheme: FileTheme | null): ColorSwatch[] => {
  const label = useColorLabel();
  return useMemo(() => {
    if (!fileTheme) return [];
    const columns = host.themeSlots
      .map(({ role, steps }) => ({ role, steps: Object.keys(steps) }))
      .filter(({ steps }) => steps.length);
    const rows = [undefined, ...(columns[0]?.steps.keys() ?? [])];
    return rows
      .flatMap((row) =>
        columns.map(({ role, steps }) =>
          themeColor(role, row === undefined ? undefined : steps[row])
        )
      )
      .map((value) => ({ value, label: label(value) }));
  }, [fileTheme, label]);
};

/** A kept color as a swatch draws it; No color is a square crossed through. */
const ColorChip = ({ value, className }: { value: string; className?: string }) => (
  <span
    aria-hidden="true"
    className={cn(
      "relative inline-block shrink-0 overflow-hidden rounded-md border border-foreground/15",
      !value && "bg-background",
      className
    )}
    style={{ backgroundColor: colorCss(value) }}
  >
    {value ? null : (
      <span className="absolute -inset-y-1 left-1/2 w-0.5 -translate-x-1/2 rotate-45 bg-destructive" />
    )}
  </span>
);

/** The arrow keys move through a set of swatches, round from either end: left
 *  and right by one, up and down by a row. */
const nextSwatch = (key: string, index: number, count: number, columns: number) => {
  if (key === "ArrowRight") return (index + 1) % count;
  if (key === "ArrowLeft") return (index - 1 + count) % count;
  const column = index % columns;
  if (key === "ArrowDown") return index + columns < count ? index + columns : column;
  if (key !== "ArrowUp") return undefined;
  if (index >= columns) return index - columns;
  const last = column + columns * Math.floor((count - 1) / columns);
  return last < count ? last : last - columns;
};

/**
 * A set of swatches as a radio group: one Tab stop, the arrow keys moving
 * through it and choosing as they go, a check on the current one. A click
 * picks a color and closes the picker.
 */
const SwatchGroup = ({
  label,
  swatches,
  current,
  onChoose,
  onPick,
  ink,
  columns = 8,
  hideLabel = false,
}: {
  label: string;
  swatches: ColorSwatch[];
  current: string;
  onChoose: (value: string) => void;
  onPick: (value: string) => void;
  /** What draws over a swatch and stays legible: its check. */
  ink: (value: string) => string | undefined;
  /** Swatches a row: a theme's ten, or eight in the Colors grid. */
  columns?: 7 | 8 | 10;
  /** Its label is over it already. */
  hideLabel?: boolean;
}) => {
  const labelId = useId();
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  const checked = swatches.findIndex((swatch) => sameColor(swatch.value, current));
  const tabStop = Math.max(0, checked);

  const handleKeyDown = (event: KeyboardEvent, index: number) => {
    const next = nextSwatch(event.key, index, swatches.length, columns);
    if (next === undefined) return;
    event.preventDefault();
    buttons.current[next]?.focus();
    onChoose(swatches[next].value);
  };

  return (
    <div className="space-y-1.5">
      <div
        id={labelId}
        className={hideLabel ? "sr-only" : "font-medium text-muted-foreground text-xs"}
      >
        {label}
      </div>
      <div
        role="radiogroup"
        aria-labelledby={labelId}
        className={cn(
          "grid",
          { 7: "grid-cols-7 gap-1.5", 8: "grid-cols-8 gap-1.5", 10: "grid-cols-10 gap-1" }[columns]
        )}
      >
        {swatches.map((swatch, index) => (
          <button
            key={swatch.label}
            ref={(button) => {
              buttons.current[index] = button;
            }}
            type="button"
            role="radio"
            aria-checked={index === checked}
            aria-label={swatch.label}
            title={swatch.label}
            tabIndex={index === tabStop ? 0 : -1}
            className="relative grid aspect-square w-full place-items-center rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-popover"
            onClick={() => onPick(swatch.value)}
            onKeyDown={(event) => handleKeyDown(event, index)}
          >
            <ColorChip value={swatch.value} className="absolute inset-0" />
            {index === checked ? (
              <CheckIcon
                aria-hidden="true"
                className="relative size-4"
                strokeWidth={3}
                style={{ color: ink(swatch.value) ?? "var(--foreground)" }}
              />
            ) : null}
          </button>
        ))}
      </div>
    </div>
  );
};

interface ColorPickerPopoverProps {
  id?: string;
  /** The color, as it is kept: empty for none, a preset's name, or a hex. */
  value: string;
  /** Each color as the person moves through them, as it is kept, for a live
   *  preview. */
  onChange?: (value: string) => void;
  /** The color they settled on, once, when the picker closes. */
  onChangeComplete?: (value: string) => void;
  disabled?: boolean;
  /** What the control that opens the picker is called. In a `Field`, its
   *  label names the picker's own control without this. */
  triggerLabel?: string;
  className?: string;
  /** A control of the caller's own that opens the picker, such as a toolbar
   *  button, in place of the swatch and its name; it is named by `triggerLabel`. */
  children?: ReactNode;
  /** Told when the picker opens and closes, after the color is committed. */
  onOpenChange?: (open: boolean) => void;
  /** Keeps the rest of the page inert while the picker is open. */
  modal?: boolean;
  /** With transparency: an opacity slider, and `#RRGGBBAA` where it is used. */
  alpha?: boolean;
  /** For a thing that always has a color: No color is not offered. */
  required?: boolean;
}

/**
 * The app's one color picker: a swatch and its name, or a control of the
 * caller's own, opening two tabs. Swatches offers No color, the community's
 * brand colors and the presets, then the colors picked recently; Custom, the
 * field, the hue and the value in HEX, RGB or HSL. A preset is kept as its
 * name, a brand color and a custom one as their hex.
 *
 * In a document or a spreadsheet (`useFileTheme`), a Theme block above the
 * Colors grid offers the file theme's colors and their steps, each kept as
 * its role and step so it follows the theme; the brand's colors leave the
 * grid for it.
 */
export const ColorPickerPopover = ({
  id,
  value,
  onChange,
  onChangeComplete,
  disabled,
  triggerLabel,
  className,
  children,
  onOpenChange,
  modal,
  alpha = false,
  required = false,
}: ColorPickerPopoverProps) => {
  const { t } = useTranslation("ui");
  const field = useFieldControl({ id });
  const valueId = useId();
  const label = useColorLabel();
  const swatches = useColorSwatches(required);
  const fileTheme = useFileTheme();
  const themeSwatches = useThemeSwatches(fileTheme);
  const hex = useCallback((kept: string) => hexOf(kept, fileTheme), [fileTheme]);
  const ink = useCallback((kept: string) => colorInk(isThemeColor(kept) ? hex(kept) : kept), [hex]);
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(value);
  const [recent, setRecent] = useState<string[]>([]);
  // What the picker opened on: the color a commit is measured against. Not
  // `value` at closing time, because a caller previewing live has moved its
  // own value with every change by then.
  const opened = useRef(value);

  const handleOpenChange = (nextOpen: boolean, committed = draft) => {
    if (nextOpen) {
      opened.current = value;
      setDraft(value);
      setRecent(readRecent(RECENT_KEY));
    } else if (committed !== opened.current) {
      opened.current = committed;
      remember(RECENT_KEY, committed, sameColor);
      onChangeComplete?.(committed);
    }
    setOpen(nextOpen);
    onOpenChange?.(nextOpen);
  };

  // A color moved to: shown, and previewed by a caller that previews.
  const choose = (next: string) => {
    if (next === draft) return;
    setDraft(next);
    onChange?.(next);
  };

  // A swatch clicked is a finished pick: previewed, committed and closed.
  const pick = (next: string) => {
    choose(next);
    handleOpenChange(false, next);
  };

  const recentSwatches = recent
    // A theme color means something only in a file.
    .filter((kept) => colorCss(kept) && (alpha || kept.length !== 9))
    .filter((kept) => fileTheme || !isThemeColor(kept))
    .slice(0, RECENT_PLACES)
    .map((kept) => ({ value: kept, label: label(kept) }));

  // Closed, it shows the caller's color; open, the one being chosen.
  const shown = open ? draft : value;
  const shownLabel = label(shown);
  // In a field, its label names the control; elsewhere, this does.
  const name = triggerLabel ?? (children || !field.id ? t("colorPicker.pick") : undefined);

  return (
    <Popover open={open} onOpenChange={handleOpenChange} modal={modal}>
      <PopoverTrigger asChild aria-label={name}>
        {children ?? (
          <button
            type="button"
            {...field}
            aria-describedby={[field["aria-describedby"], valueId].filter(Boolean).join(" ")}
            className={cn(fieldClass, "items-center gap-2", className)}
            disabled={disabled}
          >
            <ColorChip value={shown} className="size-6" />
            <span
              id={valueId}
              className={cn("truncate", shownLabel.startsWith("#") && "font-mono")}
            >
              {shownLabel}
            </span>
          </button>
        )}
      </PopoverTrigger>
      {/* Opened over the page, outside the file, so it draws the theme's
          colors from variables of its own. */}
      <PopoverContent
        className="w-80"
        align="start"
        style={fileTheme ? themeVariables(fileTheme) : undefined}
      >
        <Tabs defaultValue="swatches">
          <TabsList className="grid w-full grid-cols-2">
            <TabsTrigger value="swatches">{t("colorPicker.swatches")}</TabsTrigger>
            <TabsTrigger value="custom">{t("colorPicker.custom")}</TabsTrigger>
          </TabsList>
          <TabsContent value="swatches" className="mt-3 space-y-3">
            {themeSwatches.length ? (
              <SwatchGroup
                label={t("colorPicker.theme")}
                swatches={themeSwatches}
                current={draft}
                onChoose={choose}
                onPick={pick}
                ink={ink}
                columns={10}
              />
            ) : null}
            <SwatchGroup
              label={t("colorPicker.colors")}
              swatches={swatches}
              current={draft}
              onChoose={choose}
              onPick={pick}
              ink={ink}
            />
            {recentSwatches.length ? (
              <SwatchGroup
                label={t("colorPicker.recent")}
                swatches={recentSwatches}
                current={draft}
                onChoose={choose}
                onPick={pick}
                ink={ink}
              />
            ) : null}
          </TabsContent>
          <TabsContent value="custom" className="mt-3">
            <Suspense fallback={<div className="h-64 w-full" />}>
              <ColorPickerPanel value={hex(draft) ?? ""} alpha={alpha} onChange={choose} />
            </Suspense>
          </TabsContent>
        </Tabs>
      </PopoverContent>
    </Popover>
  );
};

/** The colors picked most, in a row to pick from at once, and the picker for
 *  every other: No color, a file theme's accents or the brand's, then the
 *  presets. The color in use is among them, or in the picker's button. */
export const ColorSwatches = ({
  label,
  value,
  onPick,
}: {
  label: string;
  value: string;
  onPick: (value: string) => void;
}) => {
  const fileTheme = useFileTheme();
  const nameOf = useColorLabel();
  const theme = fileTheme
    ? ACCENT_ROLES.map((role) => ({ value: themeColor(role), label: nameOf(themeColor(role)) }))
    : [];
  const [none, ...rest] = useColorSwatches();
  const shown = [none, ...theme, ...rest].slice(0, 7);
  const listed = shown.some((swatch) => sameColor(swatch.value, value));
  const ink = (kept: string) => colorInk(isThemeColor(kept) ? hexOf(kept, fileTheme) : kept);
  return (
    <div
      className="grid grid-cols-8 gap-1.5"
      style={fileTheme ? themeVariables(fileTheme) : undefined}
    >
      <div className="col-span-7">
        <SwatchGroup
          label={label}
          hideLabel
          swatches={shown}
          current={value}
          onChoose={onPick}
          onPick={onPick}
          ink={ink}
          columns={7}
        />
      </div>
      <ColorPickerPopover value={value} triggerLabel={label} onChangeComplete={onPick}>
        <button
          type="button"
          title={label}
          className="relative grid aspect-square w-full place-items-center overflow-hidden rounded-md border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {listed ? (
            <PlusIcon aria-hidden="true" className="size-4 text-muted-foreground" />
          ) : (
            <>
              <ColorChip value={value} className="absolute inset-0" />
              <CheckIcon
                aria-hidden="true"
                className="relative size-4"
                strokeWidth={3}
                style={{ color: ink(value) ?? "var(--foreground)" }}
              />
            </>
          )}
        </button>
      </ColorPickerPopover>
    </div>
  );
};
