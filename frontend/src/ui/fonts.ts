import { BRAND_FONT_ROLES, type BrandFontRole, brandFamily, host } from "@/ui/host";

/** The font text is set in where it names none: the app's own. */
export const DEFAULT_FONT_NAME = "Outfit";

/** A typeface text can be set in: the name it goes by, and the CSS
 *  `font-family` that draws it. */
export interface Font {
  name: string;
  family: string;
}

/** The font a `font-family` value names first, unquoted: `Arial` for
 *  `Arial, sans-serif`, and a bare name for itself. */
export const fontName = (family: string): string =>
  family
    .split(",")[0]
    .trim()
    .replace(/^["']|["']$/g, "");

/** The offered font a `font-family` value or a font's name stands for. */
export const fontOf = (family: string): Font | undefined => {
  const name = fontName(family);
  return host.fonts.find((font) => font.name === name);
};

/** The `font-family` that draws a font by its name. */
export const fontFamily = (name: string): string => fontOf(name)?.family ?? `"${name}", sans-serif`;

export const brandRoleOf = (family: string): BrandFontRole | undefined =>
  BRAND_FONT_ROLES.find((role) => brandFamily(role) === family);
