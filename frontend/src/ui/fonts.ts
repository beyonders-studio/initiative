// The open fonts drawn where a device lacks the one a font names. Each file
// downloads only when text set in it is drawn.
import "@fontsource-variable/arimo/wght.css";
import "@fontsource-variable/arimo/wght-italic.css";
import "@fontsource/caladea/400.css";
import "@fontsource/caladea/400-italic.css";
import "@fontsource/caladea/700.css";
import "@fontsource/caladea/700-italic.css";
import "@fontsource/carlito/400.css";
import "@fontsource/carlito/400-italic.css";
import "@fontsource/carlito/700.css";
import "@fontsource/carlito/700-italic.css";
import "@fontsource/cousine/400.css";
import "@fontsource/cousine/400-italic.css";
import "@fontsource/cousine/700.css";
import "@fontsource/cousine/700-italic.css";
import "@fontsource/dejavu-sans/400.css";
import "@fontsource/dejavu-sans/400-italic.css";
import "@fontsource/dejavu-sans/700.css";
import "@fontsource/dejavu-sans/700-italic.css";
import "@fontsource/fira-sans/400.css";
import "@fontsource/fira-sans/400-italic.css";
import "@fontsource/fira-sans/700.css";
import "@fontsource/fira-sans/700-italic.css";
import "@fontsource-variable/gelasio/wght.css";
import "@fontsource-variable/gelasio/wght-italic.css";
import "@fontsource/tinos/400.css";
import "@fontsource/tinos/400-italic.css";
import "@fontsource/tinos/700.css";
import "@fontsource/tinos/700-italic.css";

import { BRAND_FONT_ROLES, type BrandFontRole, brandFamily } from "@/ui/host";

/** The font text is set in where it names none: the app's own. */
export const DEFAULT_FONT_NAME = "Outfit";

/** A typeface text can be set in: the name it goes by, and the CSS
 *  `font-family` that draws it. */
export interface Font {
  name: string;
  family: string;
}

/**
 * The typefaces documents and spreadsheets offer besides the app's own.
 *
 * Each is drawn by the device's own copy where it has one, as Windows, macOS
 * and iOS do. Elsewhere an open font the app ships draws it, with the same
 * letter widths, so a line breaks in the same place on every device: for
 * Trebuchet MS and Verdana, which have no such font, the nearest (a line of
 * Fira Sans or DejaVu Sans is within 1% of theirs). PDF exports draw the
 * same ones (backend/app/services/export/fonts/README.md).
 */
export const FONTS: readonly Font[] = [
  { name: "Arial", family: 'Arial, "Arimo Variable", sans-serif' },
  { name: "Calibri", family: "Calibri, Carlito, sans-serif" },
  { name: "Cambria", family: "Cambria, Caladea, serif" },
  { name: "Courier New", family: '"Courier New", Cousine, monospace' },
  { name: "Georgia", family: 'Georgia, "Gelasio Variable", serif' },
  { name: "Times New Roman", family: '"Times New Roman", Tinos, serif' },
  { name: "Trebuchet MS", family: '"Trebuchet MS", "Fira Sans", sans-serif' },
  { name: "Verdana", family: 'Verdana, "DejaVu Sans", sans-serif' },
];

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
  return FONTS.find((font) => font.name === name);
};

export const brandRoleOf = (family: string): BrandFontRole | undefined =>
  BRAND_FONT_ROLES.find((role) => brandFamily(role) === family);
