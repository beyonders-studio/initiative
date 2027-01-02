/**
 * A file theme's colors as text and cells keep them: `theme:<role>`, or one of
 * Office's lighter and darker steps of it, `theme:<role>-lighter-80`. Kept as
 * role and step, they follow the theme; the file sets each as a variable,
 * `--theme-<role>-<step>`, which is what draws them.
 */

import type { ThemeColors } from "@/api/generated/initiativeAPI.schemas";
import { type BrandColorRole, host } from "@/ui/host";

/** What a theme keeps a color under. */
export type ThemeRole = keyof ThemeColors;

/** One of a theme's colors (`host.themeSlots`): what it is in the brand, a hex
 *  or a step of one of the brand's own three, which are `null`; and its
 *  steps, in the order Office's picker lists them, each the share of the way
 *  its lightness moves toward white, or toward black where it is negative.
 *  The link colors have none, and the pickers leave them out. */
export interface ThemeSlot {
  role: ThemeRole;
  brand: string | null;
  steps: Readonly<Record<string, number>>;
}

/** The six accents, the first three of them the brand's colors. */
export const ACCENT_ROLES = [
  "primary",
  "secondary",
  "accent",
  "accent4",
  "accent5",
  "accent6",
] as const satisfies readonly ThemeRole[];
/** A theme's other colors, as Customize lists them. */
export const OTHER_ROLES = [
  "dark1",
  "light1",
  "dark2",
  "light2",
  "hyperlink",
  "followed",
] as const satisfies readonly ThemeRole[];

/** The classes that set text in a theme's color. A theme is picked with white
 *  paper in mind, so a dark page draws it no darker than it can be read. In a
 *  filled cell it is toned toward the text that reads there: on a light page
 *  only where that text is light (`--cell-light-ink`), on a dark one always
 *  (`--cell-ink`). */
export const PRIMARY_TEXT =
  "[color:oklch(from_color-mix(in_oklab,var(--theme-primary)_40%,var(--cell-light-ink,transparent))_l_c_h_/_1)] dark:[color:color-mix(in_oklab,oklch(from_var(--theme-primary)_max(l,0.7)_c_h)_60%,var(--cell-ink,oklch(from_var(--theme-primary)_max(l,0.7)_c_h)))]";
export const SECONDARY_TEXT =
  "[color:oklch(from_color-mix(in_oklab,var(--theme-secondary)_40%,var(--cell-light-ink,transparent))_l_c_h_/_1)] dark:[color:color-mix(in_oklab,oklch(from_var(--theme-secondary)_max(l,0.7)_c_h)_60%,var(--cell-ink,oklch(from_var(--theme-secondary)_max(l,0.7)_c_h)))]";
/** The same for a link, blue where no theme is set. */
export const LINK_TEXT =
  "[color:oklch(from_color-mix(in_oklab,var(--theme-hyperlink,var(--color-blue-600))_40%,var(--cell-light-ink,transparent))_l_c_h_/_1)] dark:[color:color-mix(in_oklab,oklch(from_var(--theme-hyperlink,var(--color-blue-600))_max(l,0.7)_c_h)_60%,var(--cell-ink,oklch(from_var(--theme-hyperlink,var(--color-blue-600))_max(l,0.7)_c_h)))]";

const PREFIX = "theme:";

/** A theme color as text and cells keep it: `theme:primary`, or a step of it,
 *  `theme:primary-lighter-80`. */
export const themeColor = (role: ThemeRole, step?: string): string =>
  `${PREFIX}${role}${step ? `-${step}` : ""}`;

/** A theme color's role, its step, and the share that moves its lightness. */
export const parseThemeColor = (
  value: string
): { role: ThemeRole; step?: string; share: number } | undefined => {
  if (!value.startsWith(PREFIX)) return undefined;
  const [role, ...rest] = value.slice(PREFIX.length).split("-");
  const step = rest.join("-");
  const slot = host.themeSlots.find((each) => each.role === role);
  if (!slot || (rest.length > 0 && !Object.hasOwn(slot.steps, step))) return undefined;
  return step ? { role: slot.role, step, share: slot.steps[step] } : { role: slot.role, share: 0 };
};

/** Whether `value` is a theme color. */
export const isThemeColor = (value: string | null | undefined): boolean =>
  !!value && parseThemeColor(value) !== undefined;

/** The variable a theme color draws from. */
export const themeVariable = (value: string): string | undefined => {
  const color = parseThemeColor(value);
  return color && `var(--theme-${color.role}${color.step ? `-${color.step}` : ""})`;
};

/** The variable of the text that reads on a theme color. */
export const themeInk = (value: string | null | undefined): string | undefined =>
  value ? themeVariable(value)?.replace(/\)$/, "-ink)") : undefined;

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
export const themeHex = (
  value: string,
  theme: { colors: Partial<ThemeColors> }
): string | undefined => {
  const color = parseThemeColor(value);
  const base = color && theme.colors[color.role]?.toLowerCase();
  if (!base || !color.share) return base;
  const { share } = color;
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

/** A whole theme's colors from the brand's three, the rest as the server
 *  works them out. */
export const themeColorsOf = (brand: Record<BrandColorRole, string>): ThemeColors =>
  Object.fromEntries(
    host.themeSlots.map(({ role, brand: own }) => [
      role,
      own === null ? brand[role as BrandColorRole] : (themeHex(own, { colors: brand }) ?? own),
    ])
  ) as unknown as ThemeColors;
