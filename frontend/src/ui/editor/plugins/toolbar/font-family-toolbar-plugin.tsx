import { $getSelectionStyleValueForProperty } from "@lexical/selection";
import { $isRangeSelection, type BaseSelection } from "lexical";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { TOOLBAR_SELECT, useApplyStyle } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { brandRoleOf, DEFAULT_FONT_NAME, FONTS, fontName } from "@/ui/fonts";
import { BRAND_FONT_ROLES, brandFamily, useBrand } from "@/ui/host";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/ui/select";
import { themeFamily, useFileTheme } from "@/ui/theme";

/** The menu's value for the font text falls back to, which sets none. */
const DEFAULT = "default";

/** Where text falls back to the Heading font rather than the Body font. */
const HEADINGS = new Set(["title", "h1", "h2", "h3", "h4", "h5", "h6"]);

/**
 * The font the selection is set in, and the fonts it can be set in: the
 * community's first, then the editor's own. In a document they are its
 * theme's, by role, and Default names the theme's font the text falls back
 * to: Heading in a title or heading, Body elsewhere.
 */
export function FontFamilyToolbarPlugin() {
  const { t } = useTranslation(["editor", "ui"]);
  const brand = useBrand();
  const fileTheme = useFileTheme();
  const { blockType } = useToolbarContext();
  const applyStyle = useApplyStyle();
  const [family, setFamily] = useState("");

  const $updateToolbar = (selection: BaseSelection) => {
    if ($isRangeSelection(selection)) {
      setFamily($getSelectionStyleValueForProperty(selection, "font-family", ""));
    }
  };

  useUpdateToolbarHandler($updateToolbar);

  const role = brandRoleOf(family);
  const roleFonts = fileTheme
    ? BRAND_FONT_ROLES.map((each) => ({
        role: each,
        name: fileTheme.theme.fonts[each],
        family: themeFamily(fileTheme, each),
      }))
    : brand
      ? BRAND_FONT_ROLES.map((each) => ({
          role: each,
          // A role the community set no font for is the app's own.
          name: brand.fonts.find((font) => font.role === each)?.name ?? DEFAULT_FONT_NAME,
          family: brandFamily(each),
        }))
      : [];
  const fallback = fileTheme
    ? fileTheme.theme.fonts[HEADINGS.has(blockType) ? "heading" : "body"]
    : DEFAULT_FONT_NAME;
  const defaultLabel = t("fontDefault", { font: fallback });

  return (
    <Select
      value={family || DEFAULT}
      onValueChange={(value) => applyStyle("font-family", value === DEFAULT ? "" : value)}
    >
      <SelectTrigger className={`${TOOLBAR_SELECT} w-36`} aria-label={t("font")}>
        {/* Named by the font it names first, so text pasted in a font the
            menu does not offer still says which. A role's font goes by its
            name, or by its role where the community set none. */}
        <span className="truncate" style={{ fontFamily: family || undefined }}>
          {role
            ? (roleFonts.find((font) => font.role === role)?.name ?? t(`ui:brandRole.${role}`))
            : family
              ? fontName(family)
              : defaultLabel}
        </span>
      </SelectTrigger>
      <SelectContent>
        {roleFonts.map((font) => (
          <SelectItem key={font.role} value={brandFamily(font.role)}>
            <span style={{ fontFamily: font.family }}>
              {t("ui:roleFont", { role: t(`ui:brandRole.${font.role}`), font: font.name })}
            </span>
          </SelectItem>
        ))}
        <SelectItem value={DEFAULT}>{defaultLabel}</SelectItem>
        {FONTS.map((font) => (
          <SelectItem key={font.name} value={font.family} style={{ fontFamily: font.family }}>
            {font.name}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
