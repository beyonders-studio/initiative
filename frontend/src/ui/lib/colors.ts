/**
 * A color the app keeps, drawn.
 *
 * Every stored color is one string: empty for none, a hex, or the name of one
 * of the presets the color pickers offer (`host.presets`). A preset draws from
 * its theme's `--preset-<name>`, so it suits whatever theme its reader has;
 * anything that needs numbers takes its light value.
 */

import { host } from "@/ui/host";
import { getContrastingTextColor } from "@/ui/lib/contrast";

/** A color the app keeps: nothing, a hex, or a preset's name. */
export type StoredColor = string | null | undefined;

const presetOf = (value: StoredColor) =>
  value ? host.presets.colors.find((preset) => preset.name === value) : undefined;

/** Whether `value` names a preset. */
export const isPresetColor = (value: StoredColor): boolean => presetOf(value) !== undefined;

/** The CSS a stored color draws with, or nothing for no color. */
export const colorCss = (value: StoredColor): string | undefined => {
  if (!value) return undefined;
  return presetOf(value) ? `var(--preset-${value})` : value;
};

/** A stored color as a hex, a preset by its light value: for math on it. */
export const colorHex = (value: StoredColor): string | undefined =>
  presetOf(value)?.light ?? (value || undefined);

/** `percent`% of a stored color over what is behind it, for washes and tints. */
export const colorTint = (value: StoredColor, percent: number): string | undefined => {
  const css = colorCss(value);
  return css && `color-mix(in oklab, ${css} ${percent}%, transparent)`;
};

/** Text that stays legible on a stored color: a preset's from its theme's
 *  `--preset-<name>-ink`. */
export const colorInk = (value: StoredColor): string | undefined =>
  presetOf(value) ? `var(--preset-${value}-ink)` : getContrastingTextColor(value);
