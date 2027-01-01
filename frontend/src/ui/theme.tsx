/**
 * A document's or a spreadsheet's theme: the twelve colors an Office theme
 * has, the brand's three among them, two fonts under the brand's roles, and a
 * name.
 *
 * A file on Brand has none of its own and is drawn in the community's brand;
 * any other theme is copied into the file, a built-in one below or one a
 * person made. The file sets its theme on the page as variables:
 * `--theme-<role>` and each of Office's steps of it
 * (`--theme-primary-lighter-80`), and `--brand-<role>` for its fonts, so text
 * set in a theme color or a role's font follows the theme.
 */

import { type CSSProperties, createContext, type ReactNode, useContext, useMemo } from "react";

import type { Theme } from "@/api/generated/initiativeAPI.schemas";
import { DEFAULT_FONT_NAME, fontOf } from "@/ui/fonts";
import {
  type Brand,
  type BrandColorRole,
  type BrandFontRole,
  brandFamily,
  host,
  useBrand,
} from "@/ui/host";
import { getContrastingTextColor } from "@/ui/lib/contrast";
import { themeColor, themeColorsOf, themeHex } from "@/ui/lib/theme-colors";

export type { Theme };

/** What a font is drawn with when it is the app's own or one of the menu's. */
const APP_FAMILY = '"Outfit Variable", system-ui, sans-serif';
const familyOf = (name: string): string =>
  name === DEFAULT_FONT_NAME ? APP_FAMILY : `${fontOf(name)?.family ?? `"${name}"`}, ${APP_FAMILY}`;

/**
 * The themes the Design tab offers beside Brand. Picking one copies it into
 * the file, so a file never names one, and the server and the exports never
 * need this list. Each accent and link color reads on white paper and on a
 * dark page alike, at 3:1 or better.
 */
export const BUILT_IN_THEMES: readonly Theme[] = [
  {
    name: "Scholar",
    colors: {
      dark1: "#1f1f1f",
      light1: "#ffffff",
      dark2: "#1e3a5f",
      light2: "#f3ede0",
      primary: "#3a6ea5",
      secondary: "#b23b3b",
      accent: "#a16207",
      accent4: "#4d7c5a",
      accent5: "#7d5ba6",
      accent6: "#2f8189",
      hyperlink: "#2f6fbd",
      followed: "#8a5a9e",
    },
    fonts: { heading: "Georgia", body: "Times New Roman" },
  },
  {
    name: "Beacon",
    colors: {
      dark1: "#0f172a",
      light1: "#ffffff",
      dark2: "#164e63",
      light2: "#e8eff3",
      primary: "#0e7490",
      secondary: "#64748b",
      accent: "#ea580c",
      accent4: "#7c5cd6",
      accent5: "#15803d",
      accent6: "#db2777",
      hyperlink: "#0284c7",
      followed: "#8b5cf6",
    },
    fonts: { heading: "Arial", body: "Arial" },
  },
  {
    name: "Carnival",
    colors: {
      dark1: "#2b2140",
      light1: "#ffffff",
      dark2: "#4c1d95",
      light2: "#f3edff",
      primary: "#7c3aed",
      secondary: "#0d9488",
      accent: "#d97706",
      accent4: "#e0487f",
      accent5: "#2f7de1",
      accent6: "#4d8f2b",
      hyperlink: "#6d5ae6",
      followed: "#c2417c",
    },
    fonts: { heading: "Trebuchet MS", body: "Verdana" },
  },
  {
    name: "Dispatch",
    colors: {
      dark1: "#1c1917",
      light1: "#ffffff",
      dark2: "#44403c",
      light2: "#f0ebe1",
      primary: "#736b63",
      secondary: "#8a7a5c",
      accent: "#c2281f",
      accent4: "#4f7396",
      accent5: "#6f7d3c",
      accent6: "#a66a2c",
      hyperlink: "#3d6fa8",
      followed: "#8b5a83",
    },
    fonts: { heading: "Courier New", body: "Courier New" },
  },
  {
    name: "Common",
    colors: {
      dark1: "#1f1f1f",
      light1: "#ffffff",
      dark2: "#44546a",
      light2: "#e7e6e6",
      primary: "#4472c4",
      secondary: "#eb711e",
      accent: "#949494",
      accent4: "#ba8c00",
      accent5: "#5899d4",
      accent6: "#69a343",
      hyperlink: "#0563c1",
      followed: "#954f72",
    },
    fonts: { heading: "Calibri", body: "Calibri" },
  },
  {
    name: "Ledger",
    colors: {
      dark1: "#1b2430",
      light1: "#ffffff",
      dark2: "#1f3352",
      light2: "#eef1f5",
      primary: "#3f6899",
      secondary: "#64748b",
      accent: "#a47a1e",
      accent4: "#2f7f79",
      accent5: "#a65252",
      accent6: "#6b6fa8",
      hyperlink: "#2f6fbd",
      followed: "#7d5f9e",
    },
    fonts: { heading: "Cambria", body: "Calibri" },
  },
  {
    name: "Chronicle",
    colors: {
      dark1: "#1d1b1a",
      light1: "#ffffff",
      dark2: "#3b3230",
      light2: "#f4efe9",
      primary: "#b5382a",
      secondary: "#7a6f68",
      accent: "#3f6f8f",
      accent4: "#a0702a",
      accent5: "#5f7a4b",
      accent6: "#8a5575",
      hyperlink: "#33709e",
      followed: "#86608a",
    },
    fonts: { heading: "Merriweather", body: "Open Sans" },
  },
  {
    name: "Masquerade",
    colors: {
      dark1: "#2a1a2b",
      light1: "#ffffff",
      dark2: "#4a1d4a",
      light2: "#faf0f3",
      primary: "#a0468f",
      secondary: "#c9507a",
      accent: "#a8802f",
      accent4: "#5f6fc0",
      accent5: "#3a8a80",
      accent6: "#b0593a",
      hyperlink: "#8a5fc4",
      followed: "#b0557f",
    },
    fonts: { heading: "Century Gothic", body: "Century Gothic" },
  },
  {
    name: "Grove",
    colors: {
      dark1: "#1d2620",
      light1: "#ffffff",
      dark2: "#23452f",
      light2: "#eff3e6",
      primary: "#3f7d4a",
      secondary: "#7c7f35",
      accent: "#b0623a",
      accent4: "#3c80a8",
      accent5: "#9a7a2a",
      accent6: "#7a6a9a",
      hyperlink: "#2c7a8c",
      followed: "#8a6a55",
    },
    fonts: { heading: "Lora", body: "Open Sans" },
  },
  {
    name: "Inkwell",
    colors: {
      dark1: "#1a1a1a",
      light1: "#ffffff",
      dark2: "#3a3f47",
      light2: "#f0f1f2",
      primary: "#5c636e",
      secondary: "#8a9099",
      accent: "#2f6fc4",
      accent4: "#737373",
      accent5: "#7c8a99",
      accent6: "#66707f",
      hyperlink: "#2f6fc4",
      followed: "#6f6a94",
    },
    fonts: { heading: "Roboto", body: "Roboto" },
  },
  {
    name: "Grimoire",
    colors: {
      dark1: "#2b1d14",
      light1: "#ffffff",
      dark2: "#4a1f1a",
      light2: "#f3e6c8",
      primary: "#a63d33",
      secondary: "#8a6b3d",
      accent: "#5d7a45",
      accent4: "#4d6f96",
      accent5: "#7f5a93",
      accent6: "#b5672a",
      hyperlink: "#3f74a0",
      followed: "#86577d",
    },
    fonts: { heading: "IM Fell English", body: "EB Garamond" },
  },
];

export const sameColors = (a: Theme, b: Theme): boolean =>
  host.themeSlots.every(
    ({ role }) => a.colors[role].toLowerCase() === b.colors[role].toLowerCase()
  );

export const sameFonts = (a: Theme, b: Theme): boolean =>
  a.fonts.heading === b.fonts.heading && a.fonts.body === b.fonts.body;

/** Whether two themes are the same colors and fonts under the same name. */
export const sameTheme = (a: Theme, b: Theme): boolean =>
  a.name === b.name && sameColors(a, b) && sameFonts(a, b);

/** The community's brand as a theme, under `name`: each font it set, or the
 *  app's own. Without a brand, outside a community, there is none. */
export const brandTheme = (brand: Brand | null, name: string): Theme | null => {
  if (!brand) return null;
  const color = (role: BrandColorRole) => brand.colors.find((each) => each.role === role)?.value;
  const primary = color("primary");
  const secondary = color("secondary");
  const accent = color("accent");
  if (!primary || !secondary || !accent) return null;
  const font = (role: BrandFontRole) =>
    brand.fonts.find((each) => each.role === role)?.name ?? DEFAULT_FONT_NAME;
  return {
    name,
    colors: themeColorsOf({ primary, secondary, accent }),
    fonts: { heading: font("heading"), body: font("body") },
  };
};

/** The theme a file is drawn in, and whether it is the brand's. */
export interface FileTheme {
  theme: Theme;
  /** The file has no theme of its own: it is on Brand. */
  brand: boolean;
}

/** The file's theme, for what is inside it; `null` outside a file, and in
 *  the fields that set a theme's own colors, which are hexes. */
export const FileThemeContext = createContext<FileTheme | null>(null);

/** The theme of the file being edited, or `null` outside one. The color
 *  picker and the font menus offer its colors and fonts first. */
export const useFileTheme = (): FileTheme | null => useContext(FileThemeContext);

/**
 * The variables that draw `theme`: each color and its steps, and
 * `--theme-heading` and `--theme-body`, the fonts a heading and body text are
 * set in when they name none (the editor's text and the spreadsheet's cells
 * take them; the toolbars keep the app's font). A file on its own theme also
 * sets the page's
 * `--brand-<role>`, so text set in a role's font follows the theme; a file on
 * Brand leaves those to the page's, which may be uploaded fonts. What a
 * picker opens over the page sets them too, to draw the theme's colors.
 */
export const themeVariables = ({ theme, brand }: FileTheme): CSSProperties => {
  const variables: Record<string, string> = {};
  for (const { role, steps } of host.themeSlots) {
    for (const step of [undefined, ...Object.keys(steps)]) {
      const name = `--theme-${role}${step ? `-${step}` : ""}`;
      const hex = themeHex(themeColor(role, step), theme);
      variables[name] = hex ?? "";
      variables[`${name}-ink`] = getContrastingTextColor(hex) ?? "";
    }
  }
  for (const role of ["heading", "body"] as const) {
    const family = familyOf(theme.fonts[role]);
    variables[`--theme-${role}`] = brand ? `var(--brand-${role}, ${APP_FAMILY})` : family;
    if (!brand) variables[`--brand-${role}`] = family;
  }
  return variables as CSSProperties;
};

/** The `font-family` that draws the theme's font for a role, over the page
 *  as well as in the file: a menu opened over it shows its fonts in
 *  themselves. */
export const themeFamily = ({ theme, brand }: FileTheme, role: BrandFontRole): string =>
  brand ? brandFamily(role) : familyOf(theme.fonts[role]);

/**
 * Holds a file drawn in its theme, and hands the theme to what is inside it:
 * its own `theme`, or the community's brand when it has none.
 */
export const FileThemeProvider = ({
  theme,
  brandName,
  className,
  children,
}: {
  theme: Theme | null | undefined;
  /** What Brand is called, in the reader's words. */
  brandName: string;
  className?: string;
  children: ReactNode;
}) => {
  const brand = useBrand();
  const value = useMemo<FileTheme | null>(() => {
    if (theme) return { theme, brand: false };
    const fromBrand = brandTheme(brand, brandName);
    return fromBrand && { theme: fromBrand, brand: true };
  }, [theme, brand, brandName]);
  return (
    <FileThemeContext.Provider value={value}>
      <div className={className} style={value ? themeVariables(value) : undefined}>
        {children}
      </div>
    </FileThemeContext.Provider>
  );
};
