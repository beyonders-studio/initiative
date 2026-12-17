/**
 * A document's or a spreadsheet's theme: three colors and two fonts under the
 * brand's roles, and a name.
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
  BRAND_COLOR_ROLES,
  type Brand,
  type BrandColorRole,
  type BrandFontRole,
  brandFamily,
  useBrand,
} from "@/ui/host";
import { THEME_STEPS, themeColor, themeHex } from "@/ui/lib/theme-colors";

export type { Theme };

/** What a font is drawn with when it is the app's own or one of the menu's. */
const APP_FAMILY = '"Outfit Variable", system-ui, sans-serif';
const familyOf = (name: string): string =>
  name === DEFAULT_FONT_NAME ? APP_FAMILY : `${fontOf(name)?.family ?? `"${name}"`}, ${APP_FAMILY}`;

/**
 * The themes the Design tab offers beside Brand. Picking one copies it into
 * the file, so a file never names one, and the server and the exports never
 * need this list.
 */
export const BUILT_IN_THEMES: readonly Theme[] = [
  {
    name: "Classic",
    colors: { primary: "#1e3a5f", secondary: "#7f1d1d", accent: "#a16207" },
    fonts: { heading: "Georgia", body: "Times New Roman" },
  },
  {
    name: "Modern",
    colors: { primary: "#0e7490", secondary: "#475569", accent: "#f97316" },
    fonts: { heading: "Arial", body: "Arial" },
  },
  {
    name: "Friendly",
    colors: { primary: "#7c3aed", secondary: "#0d9488", accent: "#f59e0b" },
    fonts: { heading: "Trebuchet MS", body: "Verdana" },
  },
  {
    name: "Typewriter",
    colors: { primary: "#1c1917", secondary: "#57534e", accent: "#b91c1c" },
    fonts: { heading: "Courier New", body: "Courier New" },
  },
];

export const sameColors = (a: Theme, b: Theme): boolean =>
  BRAND_COLOR_ROLES.every((role) => a.colors[role].toLowerCase() === b.colors[role].toLowerCase());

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
    colors: { primary, secondary, accent },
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
  for (const role of BRAND_COLOR_ROLES) {
    variables[`--theme-${role}`] = theme.colors[role];
    for (const { step } of THEME_STEPS) {
      variables[`--theme-${role}-${step}`] = themeHex(themeColor(role, step), theme) ?? "";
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
