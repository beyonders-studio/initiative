/**
 * A file theme's colors as text and cells keep them: `theme:<role>`, or one of
 * Office's lighter and darker steps of it, `theme:<role>-lighter-80`. Kept as
 * role and step, they follow the theme; the file sets each as a variable,
 * `--theme-<role>-<step>`, which is what draws them.
 */

import type { Theme } from "@/api/generated/initiativeAPI.schemas";
import { BRAND_COLOR_ROLES, type BrandColorRole } from "@/ui/host";

/** Office's steps of a theme color, lightest first: the share of the way its
 *  lightness moves toward white, or toward black where it is negative. */
export const THEME_STEPS = [
  { step: "lighter-80", share: 0.8 },
  { step: "lighter-60", share: 0.6 },
  { step: "lighter-40", share: 0.4 },
  { step: "darker-25", share: -0.25 },
  { step: "darker-50", share: -0.5 },
] as const;
export type ThemeStep = (typeof THEME_STEPS)[number]["step"];

/** The classes that set text in a theme's color. A theme is picked with white
 *  paper in mind, so a dark page draws it no darker than it can be read. */
export const PRIMARY_TEXT =
  "[color:var(--theme-primary)] dark:[color:oklch(from_var(--theme-primary)_max(l,0.7)_c_h)]";
export const SECONDARY_TEXT =
  "[color:var(--theme-secondary)] dark:[color:oklch(from_var(--theme-secondary)_max(l,0.7)_c_h)]";

const PREFIX = "theme:";

/** A theme color as text and cells keep it: `theme:primary`, or a step of it,
 *  `theme:primary-lighter-80`. */
export const themeColor = (role: BrandColorRole, step?: ThemeStep): string =>
  `${PREFIX}${role}${step ? `-${step}` : ""}`;

const parse = (value: string): { role: BrandColorRole; step?: ThemeStep } | undefined => {
  if (!value.startsWith(PREFIX)) return undefined;
  const [role, ...rest] = value.slice(PREFIX.length).split("-");
  const step = rest.join("-");
  if (!BRAND_COLOR_ROLES.includes(role as BrandColorRole)) return undefined;
  if (step && !THEME_STEPS.some((each) => each.step === step)) return undefined;
  return { role: role as BrandColorRole, step: (step || undefined) as ThemeStep | undefined };
};

/** Whether `value` is a theme color. */
export const isThemeColor = (value: string | null | undefined): boolean =>
  !!value && parse(value) !== undefined;

/** The variable a theme color draws from. */
export const themeVariable = (value: string): string | undefined => {
  const color = parse(value);
  return color && `var(--theme-${color.role}${color.step ? `-${color.step}` : ""})`;
};

// Lightness, hue and saturation as Python's `colorsys` works them out, so the
// server's exports draw the same steps.
const toHls = (r: number, g: number, b: number): [number, number, number] => {
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const lightness = (max + min) / 2;
  if (max === min) return [0, lightness, 0];
  const range = max - min;
  const saturation = lightness <= 0.5 ? range / (max + min) : range / (2 - max - min);
  const [rc, gc, bc] = [(max - r) / range, (max - g) / range, (max - b) / range];
  const hue = r === max ? bc - gc : g === max ? 2 + rc - bc : 4 + gc - rc;
  return [(((hue / 6) % 1) + 1) % 1, lightness, saturation];
};

const fromHls = (hue: number, lightness: number, saturation: number): number[] => {
  if (saturation === 0) return [lightness, lightness, lightness];
  const m2 =
    lightness <= 0.5
      ? lightness * (1 + saturation)
      : lightness + saturation - lightness * saturation;
  const m1 = 2 * lightness - m2;
  const channel = (at: number) => {
    const h = ((at % 1) + 1) % 1;
    if (h < 1 / 6) return m1 + (m2 - m1) * h * 6;
    if (h < 0.5) return m2;
    if (h < 2 / 3) return m1 + (m2 - m1) * (2 / 3 - h) * 6;
    return m1;
  };
  return [channel(hue + 1 / 3), channel(hue), channel(hue - 1 / 3)];
};

/** A theme color as a hex, worked out as Office works out its steps: the
 *  lightness moved toward white or black. */
export const themeHex = (value: string, theme: Theme): string | undefined => {
  const color = parse(value);
  if (!color) return undefined;
  const base = theme.colors[color.role].toLowerCase();
  const share = THEME_STEPS.find((each) => each.step === color.step)?.share;
  if (share === undefined) return base;
  const [r, g, b] = [1, 3, 5].map((at) => Number.parseInt(base.slice(at, at + 2), 16) / 255);
  const [hue, lightness, saturation] = toHls(r, g, b);
  const moved = share > 0 ? lightness + (1 - lightness) * share : lightness * (1 + share);
  return `#${fromHls(hue, moved, saturation)
    .map((channel) =>
      Math.round(channel * 255)
        .toString(16)
        .padStart(2, "0")
    )
    .join("")}`;
};
